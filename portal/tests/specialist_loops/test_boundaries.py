"""Counterexamples for actual prod workers/stores. Synthetic canaries, never live-model proof."""
from __future__ import annotations
import copy
import json

import httpx
import pytest
from balm.core import audit, consent, db, jobs, lit_team
from balm.lanes.litteam import engine, store
from balm.lanes.swarm.engine import claims, store as swarm_store
from .conftest import (Account, HITS, QUESTION, SWARM_CALLS, SWARM_CRITICS, SWARM_READERS,
                       SWARM_READ_CALLS, SWARM_RESPONDERS, SWARM_SEATED, swarm_plan, swarm_referee,
                       team_replies)


def start_team(p, replies=None):
    p.transport.replies = team_replies() if replies is None else replies
    r = p.owner.post(lit_team.PREFIX, {'question': QUESTION})
    assert r.status_code == 202, r.text
    return r.json()['data']['id']


def test_swarm_valid_held_release_and_foreign_404(production):
    p = production
    rid = p.swarm()
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'held' and run['claims'] and run['synthesis']['text']
    # the scripted run is the real flow (ERRATA E13-E16): the planner chose the
    # team, every seat answered, and the four rounds ran in order
    assert run['plan']['source'] == 'planner' and run['plan']['error'] is None
    assert [e['role'] for e in run['roster']] == list(SWARM_SEATED)
    assert {e['stage'] for e in run['roster']} == {'done'} and run['seats_failed'] == 0
    # ERRATA E26: read, deliberation (table, three responses and the advocate, update), check and
    # grade, one write-up
    assert [(r['id'], r['status'], r['calls']) for r in run['rounds']] == [
        ('read', 'done', 2), ('respond', 'done', 6), ('critique', 'done', 3), ('referee', 'done', 1)]
    assert [c['round'] for c in run['claims']] == ['read'] * 2 + ['respond'] * 3 + ['advocate', 'critique']
    assert {c['grade'] for c in run['claims']} == {'low'}
    assert {c['check'] for c in run['claims'][:-1]} == {'supported'}, 'the skeptic checked every claim it was shown'
    assert [(r['id'], r['standing']) for r in run['differential']['rows']] == [('D1', 'leading'), ('D2', 'possible')]
    assert [(i['id'], i['status']) for i in run['issues']] == [('I1', 'left_open')]
    assert run['synthesis']['leading']['id'] == 'D1' and run['synthesis']['urgency'] == 'routine'
    assert run['synthesis']['text'].endswith('When to seek care: Raise it at your next planned appointment.')
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == SWARM_CALLS and p.transport.replies == []
    assert p.owner.get(f'/api/swarm/runs/{rid}/export').status_code == 409
    other = Account(p)
    assert other.get(f'/api/swarm/runs/{rid}').status_code == 404
    assert other.post(f'/api/swarm/runs/{rid}/release').status_code == 404
    assert other.post(f'/api/swarm/runs/{rid}/discard').status_code == 404
    assert other.get(f'/api/swarm/runs/{rid}/export').status_code == 404
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 200
    assert p.owner.get(f'/api/swarm/runs/{rid}/export').status_code == 200
    assert audit.verify_chain().ok


@pytest.mark.parametrize('final', ['', 'not json', {'synthesis': '', 'points': [], 'open_questions': []}, {'synthesis': 7}, '[]'])
def test_swarm_partial_referee_cannot_be_released(production, final):
    p = production
    jobs.stop()
    rid = p.swarm()
    p.transport.replies[-1] = final
    jobs.start(p.app)
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed'
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
    assert p.owner.get(f'/api/swarm/runs/{rid}/export').status_code == 409


def test_swarm_fabricated_citation_cannot_create_releasable_synthesis(production):
    p = production
    forged = {'claims': [{'text': 'The variant definitely causes the outcome.', 'cites': ['pmid:99999999'], 'confidence': 1, 'stance': 'support'}]}
    # planner, then every reader of the read round forges its citation; a referee
    # reply is on offer and must never be asked for (ERRATA E15: no kept claims
    # after the read round ends the run as no_evidence)
    rid = p.swarm([swarm_plan()] + [copy.deepcopy(forged) for _ in SWARM_READERS] + [swarm_referee('Definitely resolved.')])
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed' and run['synthesis'] is None
    assert run['error'] == 'no_evidence' and run['claims'] == []
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == SWARM_READ_CALLS
    assert p.transport.replies == [swarm_referee('Definitely resolved.')], 'the referee was never called'


@pytest.mark.parametrize('scope', ['store', 'swarm', 'ai_processing'])
def test_swarm_revoke_inflight_refuses_final_release(production, scope):
    p = production
    def revoke(url, body):
        if '/chat/' in str(url):
            consent.set_consent(p.owner.uid, scope, False, actor_id=p.owner.uid)
    p.transport.after = revoke
    rid = p.swarm()
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed'
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == 1


def test_swarm_worker_replay_cannot_overwrite_discarded(production):
    p = production
    rid = p.swarm()
    p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert p.owner.post(f'/api/swarm/runs/{rid}/discard').status_code == 200
    original = swarm_store.get(p.owner.uid, rid)
    with pytest.raises(swarm_store.RunStateError):
        swarm_store.update_payload(p.owner.uid, rid, {'claims': [], 'synthesis': {'text': 'stale completion'}})
    assert swarm_store.get(p.owner.uid, rid) == original
    with pytest.raises(swarm_store.RunStateError):
        swarm_store.set_status(p.owner.uid, rid, 'held')
    assert swarm_store.get(p.owner.uid, rid)['status'] == 'discarded'


@pytest.mark.parametrize('cite', ['record: source', 'record:source ', 'record:source\n', 'pmid:91000001\n'])
def test_exact_citation_tokens_are_not_repaired(cite):
    result = claims.guard_claims([claims.Claim('Synthetic statement', [cite])], {'source'}, {'91000001'})
    assert result.kept == []
    valid = claims.guard_claims([claims.Claim('Synthetic statement', ['record:source'])], {'source'}, set())
    assert len(valid.kept) == 1


def test_agent_parse_does_not_normalize_citation_identifier():
    parsed = claims.parse_agent_output(json.dumps({'claims': [{'text': 'Synthetic', 'cites': ['record:source ']}]}), 'labs')
    assert parsed[0].cites == ['record:source ']
    assert claims.guard_claims(parsed, {'source'}, set()).kept == []


@pytest.mark.parametrize('false_input', [False, True])
def test_correlated_votes_never_resolve_source_truth(production, false_input):
    p = production
    p.transport.hits = HITS * 4
    rid = start_team(p, team_replies(false_input=false_input))
    run = p.wait(f'{lit_team.PREFIX}/{rid}', store.ACTIVE)
    # Technical completion and reviewer votes are recorded honestly; neither
    # the true nor planted-false fixture is claimed to be clinically resolved.
    assert run['status'] == 'complete' and run['consensus'] is True
    assert run['final']['confidence'] == 'moderate'
    assert run['final']['clinical_status'] == 'not_resolved'
    assert run['final']['verification'] == 'source_ids_only_not_claim_truth'
    assert len(run['evidence']) == 1 and len(run['transcript']) == engine.MAX_TURNS
    assert all(e['cite_href'] == f'{lit_team.PREFIX}/{rid}/cite/{e["id"]}' for e in run['evidence'])


def test_team_fabricated_citation_refuses(production):
    """A reply citing a paper the team was never given is refused, never kept.
    Since 2026-11-10 the member is asked once more, and one of the three
    readers may be lost; when the first two readers fabricate on both attempts
    the review ends with no answer."""
    p = production
    fabricated = dict(team_replies()[0], citations=['E8'])
    rid = start_team(p, [copy.deepcopy(fabricated) for _ in range(4)] + team_replies())
    run = p.wait(f'{lit_team.PREFIX}/{rid}', store.ACTIVE)
    assert run['status'] == 'draft' and run['final'] is None and not run['consensus']
    assert run['reason'] == 'invalid_agent_output'
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == 4, 'two readers, two attempts each'
    assert run['transcript'] == [] and 'E8' not in json.dumps(run)
    assert [a['status'] for a in run['roster']][:3] == ['failed', 'failed', 'waiting']


def test_team_fabricated_citation_is_dropped_and_the_member_asked_again(production):
    p = production
    fabricated = dict(team_replies()[0], citations=['E8'])
    rid = start_team(p, [fabricated] + team_replies())
    run = p.wait(f'{lit_team.PREFIX}/{rid}', store.ACTIVE)
    assert run['status'] == 'complete' and len(run['transcript']) == engine.MAX_TURNS
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == engine.MAX_TURNS + 1
    assert 'E8' not in json.dumps(run), 'nothing of the refused reply is kept'
    assert run['roster'][0]['status'] == 'done' and run['roster'][0]['retries'] == 1


def test_team_stale_revision_cannot_win(production):
    jobs.stop()
    p = production
    rid = start_team(p)
    first = store.get(p.owner.uid, rid)
    stale = copy.deepcopy(first)
    store.save(p.owner.uid, rid, first)
    before = store.get(p.owner.uid, rid)
    with pytest.raises(store.StaleRun):
        store.save(p.owner.uid, rid, stale)
    assert store.get(p.owner.uid, rid) == before


@pytest.mark.parametrize('fault', ['model', 'timeout', 'no_evidence'])
def test_production_client_failures_are_drafts(production, fault):
    p = production
    if fault == 'model':
        p.transport.model = 'unapproved-model'
    elif fault == 'timeout':
        p.transport.replies = [httpx.ReadTimeout('synthetic transport timeout')]
    else:
        p.transport.hits = []
    replies = p.transport.replies if fault == 'timeout' else team_replies()
    rid = start_team(p, replies)
    run = p.wait(f'{lit_team.PREFIX}/{rid}', store.ACTIVE)
    assert run['status'] == 'draft' and run['final'] is None and not run['consensus']


def test_swarm_lost_worker_is_reconciled(production):
    p = production
    jobs.stop()
    rid = p.swarm()
    jid = swarm_store.get(p.owner.uid, rid)['job_id']
    with db.tx() as con:
        con.execute("UPDATE jobs SET status='failed' WHERE id=?", (jid,))
    run = p.owner.get(f'/api/swarm/runs/{rid}').json()['data']
    assert run['status'] == 'failed'
    assert p.owner.post(f'/api/swarm/runs/{rid}/release').status_code == 409
