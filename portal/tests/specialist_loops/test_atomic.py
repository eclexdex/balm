"""Isolated final-close and guard-condition controls; no service access."""
from __future__ import annotations
import copy
import json
import threading

from balm.core import consent, db, jobs, lit_team
from balm.lanes.litteam import engine, store
from balm.lanes.swarm.engine import run as swarm_run, store as swarm_store
from .conftest import SWARM_CALLS
from .test_boundaries import start_team


def test_referee_aggregate_budget_is_enforced_after_reviewers(production):
    p = production
    def inflate_referee(url, body):
        chats = [c for c in p.transport.calls if '/chat/' in c['url']]
        # every call before the referee has answered (planner, read, respond,
        # critique - ERRATA E15/E16): the referee's own reply is the one that is
        # larger than the whole run budget (ERRATA E17 raised it to 4,000,000)
        if len(chats) == SWARM_CALLS - 1:
            p.transport.usage = {'prompt_tokens': swarm_run.MAX_RUN_TOKENS, 'completion_tokens': 40}
    p.transport.after = inflate_referee
    rid = p.swarm()
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed' and run['synthesis'] is None
    assert run['error'] == 'resource_budget'
    chats = [c for c in p.transport.calls if '/chat/' in c['url']]
    assert len(chats) == SWARM_CALLS and 'You are the referee' in chats[-1]['body']['messages'][0]['content']
    assert [r['status'] for r in run['rounds']] == ['done', 'done', 'done', 'failed']


def test_terminal_team_save_rechecks_consent_after_runner_returns(production, monkeypatch):
    p = production
    original = engine.TeamRunner.run
    def at_return(runner, *args, **kwargs):
        value = original(runner, *args, **kwargs)
        # Scheduling instrumentation only; all production turns executed above.
        # (A consent the team needs: it runs under store, literature and
        # ai_processing, and no longer under swarm.)
        consent.set_consent(p.owner.uid, 'literature', False, actor_id=p.owner.uid)
        return value
    monkeypatch.setattr(engine.TeamRunner, 'run', at_return)
    rid = start_team(p)
    run = p.wait(f'{lit_team.PREFIX}/{rid}', store.ACTIVE)
    assert run['status'] == 'draft' and run['final'] is None
    assert run['reason'] == 'consent_revoked'


def test_team_snapshot_race_has_one_revision_winner(production):
    p = production
    jobs.stop()
    rid = start_team(p)
    snapshot = store.get(p.owner.uid, rid)
    barrier = threading.Barrier(2)
    results = []
    def write():
        value = copy.deepcopy(snapshot)
        barrier.wait(timeout=3)
        try:
            store.save(p.owner.uid, rid, value)
            results.append('saved')
        except store.StaleRun:
            results.append('stale')
    threads = [threading.Thread(target=write) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=4)
        assert not t.is_alive()
    assert sorted(results) == ['saved', 'stale']
    assert store.get(p.owner.uid, rid)['revision'] == snapshot['revision'] + 1


def test_swarm_postcompletion_consent_revoked_cannot_release(production):
    p = production
    rid = p.swarm()
    p.wait(f'/api/swarm/runs/{rid}', {'running'})
    consent.set_consent(p.owner.uid, 'swarm', False, actor_id=p.owner.uid)
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
    assert swarm_store.get(p.owner.uid, rid)['status'] == 'held'


def test_swarm_release_race_has_one_human_transition(production):
    p = production
    rid = p.swarm()
    p.wait(f'/api/swarm/runs/{rid}', {'running'})
    barrier = threading.Barrier(2)
    results = []
    def release():
        barrier.wait(timeout=3)
        results.append(p.owner.post(f'/api/swarm/runs/{rid}/release').status_code)
    threads = [threading.Thread(target=release) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=4)
        assert not t.is_alive()
    assert sorted(results) == [200, 409]


def test_swarm_missing_job_is_a_visible_failure(production):
    p = production
    jobs.stop()
    rid = p.swarm()
    jid = swarm_store.get(p.owner.uid, rid)['job_id']
    with db.tx() as con:
        con.execute('DELETE FROM jobs WHERE id=?', (jid,))
    run = p.owner.get(f'/api/swarm/runs/{rid}').json()['data']
    assert run['status'] == 'failed' and run['error'] == 'worker_failed'


def test_swarm_referee_output_has_no_raw_provider_error(production):
    p = production
    def fail_referee(url, body):
        # the referee is no longer the only reason-model call (planner, skeptic and
        # grader think on it too - ERRATA E15/E16): fail exactly the referee's call
        if '/chat/' in str(url) and 'You are the referee' in body['messages'][0]['content']:
            raise RuntimeError('SYNTHETIC-PRIVATE-SENTINEL')
    p.transport.after = fail_referee
    rid = p.swarm()
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed' and run['error'] == 'referee_unavailable'
    assert 'SYNTHETIC-PRIVATE-SENTINEL' not in run['error']
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == SWARM_CALLS
    assert 'SYNTHETIC-PRIVATE-SENTINEL' not in json.dumps(p.owner.get(f'/api/swarm/runs/{rid}').json())
