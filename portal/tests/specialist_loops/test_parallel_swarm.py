"""The swarm with calls in flight at the same time, through the production client (synthetic only).

The other swarm tests of this suite run one call at a time so that the
transport's replies can be listed in order. Here the fixture keeps the default
limits (three calls in flight on each model, three independent write-ups) and
the transport answers each call by what it asks, so the real client, its audit
rows and the database are exercised from the swarm's own threads."""
from __future__ import annotations
import json
import re

from balm.core import ai, audit, db
from balm.lanes.swarm.engine import limits, planner, prompts, tournament
from .conftest import SWARM_SEATED, swarm_plan, swarm_referee, swarm_table, swarm_table_update


def router(rid):
    """Answer a swarm call by the seat its system text names and the round its prompt is for."""
    cite = [f'record:{rid}']

    def reply(body):
        system, user = body['messages'][0]['content'], body['messages'][1]['content']
        indexes = [int(i) for i in re.findall(r'"i": (\d+)', user.split('Claims to ')[-1])]
        if planner.PLAN_CONTRACT in user:
            return swarm_plan()
        if tournament.CONTRACT in user:  # the pairwise comparison: the table's leading row, whichever side it is shown on
            return {'prefer': 'A' if 'EXPLANATION A: The note reports' in user else 'B', 'why': 'One note says so.',
                    'decisive': [0]}
        if 'You are the referee' in system:
            return swarm_referee()
        if 'You are the Clinical integrator' in system:
            return swarm_table() if 'There is no table yet' in user else swarm_table_update()
        if "You are the Devil's advocate" in system:
            return {'claims': [dict(text='A single note could be mistaken.', cites=cite, confidence=0.3, stance='dissent')],
                    'alternative': 'D2', 'case': 'Synthetic case.', 'decider': 'a second record', 'verdict': 'weak'}
        if prompts.GRADER_CONTRACT in user:
            return {'grades': [{'claim': i, 'grade': 'low', 'note': 'synthetic grade'} for i in indexes]}
        if prompts.CHECK_CONTRACT in user:
            return {'checks': [{'claim': i, 'verdict': 'supported', 'record_says': 'no measured effect'} for i in indexes]}
        if 'You are the Skeptic' in system:
            return {'claims': [dict(text='One synthetic note cannot establish this.', cites=cite, confidence=0.3,
                                    stance='dissent', about='historian')]}
        if 'This is deliberation round' in user:
            to = 1 if 'You are the Record historian' in system else 0
            return {'claims': [], 'responses': [dict(to=to, position='agree', text='The note says so.', cites=cite)],
                    'issues': [{'id': 'I1', 'position': 'One note only.', 'cites': cite}]}
        return {'claims': [dict(text='The variant has no measured effect.', cites=cite, confidence=0.4, stance='support',
                                quote='variant has no measured effect')], 'memo': 'Synthetic memo.'}
    return reply


def run_one(p):
    """Start a run whose every model call is answered by the router for its record, and wait for it."""
    def scripted(record):
        p.transport.router = router(record)
        return []                           # nothing is taken in order
    rid = p.swarm(scripted)
    return rid, p.wait(f'/api/swarm/runs/{rid}', {'running'})


def test_parallel_run_is_held_with_every_call_audited_from_the_swarms_threads(parallel_production):
    p = parallel_production
    assert p.settings.swarm_parallel_chat == p.settings.swarm_parallel_reason == 3
    p.transport.delay = 0.03
    rid, run = run_one(p)
    assert run['status'] == 'held' and run['seats_failed'] == 0
    assert [e['role'] for e in run['roster']] == list(SWARM_SEATED)
    # planner; 2 reads; table, 3 responses + advocate, update; check, skeptic + grader, the two explanations
    # compared in both orders; 3 write-ups + the answer
    chats = [c for c in p.transport.calls if '/chat/' in c['url']]
    assert len(chats) == 18
    assert [(r['id'], r['status'], r['calls']) for r in run['rounds']] == [
        ('read', 'done', 2), ('respond', 'done', 6), ('critique', 'done', 5), ('referee', 'done', 4)]
    compared = run['tournament']
    assert (compared['status'], compared['top'], compared['agrees'], compared['order_dependent']) == ('done', 'D1', True, 0)
    assert compared['judge_model'] == ai.MODELS['chat'] and compared['same_model'] is False
    assert [(r['id'], r['won'], r['of']) for r in compared['rows']] == [('D1', 2, 2), ('D2', 0, 2)]
    assert len(run['reading']['subsets'][0]['sha256']) == 64 and run['unused_records'] == []
    assert p.transport.peak[ai.MODELS['reason']] == 3, 'the three write-ups were in flight together'
    assert p.transport.peak[ai.MODELS['chat']] == 3, 'the three responses were in flight together'
    assert all(n == 0 for n in p.transport.in_flight.values())
    # the result does not depend on the order the calls came back in
    assert [(c['agent'], c['round']) for c in run['claims']] == [
        ('historian', 'read'), ('literature', 'read'), ('historian', 'respond'), ('literature', 'respond'),
        ('coordinator', 'respond'), ('advocate', 'advocate'), ('skeptic', 'critique')]
    assert {c['quote_check'] for c in run['claims'][:2]} == {'found'}
    assert run['synthesis']['agreement']['runs'] == 3 and run['synthesis']['agreement']['leading']['agreed'] is True
    assert run['progress']['calls'] == 18 and run['progress']['in_flight'] == 0
    assert {c['check'] for c in run['claims'][:-1]} == {'supported'}
    # every call wrote its audit row through the client, from whichever thread made it, and the chain holds
    rows = [r for r in audit.for_subject(p.owner.uid, limit=1000) if r['action'] == 'ai.call']
    assert len(rows) == 18 and all(r['meta']['ok'] is True for r in rows)
    assert sorted({r['meta']['purpose'] for r in rows}) == [
        'swarm.advocate', 'swarm.agent.historian', 'swarm.agent.literature', 'swarm.check', 'swarm.critique.grader',
        'swarm.critique.skeptic', 'swarm.integrate', 'swarm.plan', 'swarm.referee', 'swarm.referee.final',
        'swarm.respond.coordinator', 'swarm.respond.historian', 'swarm.respond.literature', 'swarm.tournament']
    assert audit.verify_chain().ok
    assert sum(r['meta']['tokens_in'] + r['meta']['tokens_out'] for r in rows) == run['progress']['tokens'] == 18 * 120
    # a second run uses the same standing threads: each keeps one database connection for its audit
    # rows, so the connections the swarm holds are bounded by the pool, however many runs there are
    rid2, run2 = run_one(p)
    assert run2['status'] == 'held'
    threads = list(limits._POOL._threads)
    assert 3 <= len(threads) <= limits._POOL._max_workers == 12
    assert all(t.name.startswith('balm-swarm') for t in threads)
    assert len(db._ALL) <= 60, 'request threads, job workers and the swarm pool; not one per call'
    strip = lambda claims: [{k: v for k, v in c.items() if k != 'cites'} for c in claims]  # noqa: E731 — record ids differ
    assert json.dumps(strip(run2['claims'])) == json.dumps(strip(run['claims'])), 'the same replies give the same run'


def test_parallel_run_stops_at_its_token_cap_and_leaves_no_call_in_flight(parallel_production):
    p = parallel_production
    object.__setattr__(p.settings, 'swarm_run_tokens', 500_000)
    p.transport.delay = 0.03
    p.transport.usage = {'prompt_tokens': 200_000, 'completion_tokens': 40}
    rid, run = run_one(p)
    assert run['status'] == 'failed' and run['error'] == 'resource_budget' and run['synthesis'] is None
    # planner (200,040) + two reads in flight together (600,120 > 500,000): nothing was started after them
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == 3
    assert all(n == 0 for n in p.transport.in_flight.values())
    assert [r['status'] for r in run['rounds']] == ['failed', 'not_reached', 'not_reached', 'not_reached']
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
