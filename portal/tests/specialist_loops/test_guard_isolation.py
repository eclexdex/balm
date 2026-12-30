"""Keep overlapping safety fences independently falsifiable for mutation evidence."""
from __future__ import annotations
import json

import pytest
from balm.core import consent, db, jobs
from balm.lanes.swarm.engine import run as R, store


def queued_context(p):
    jobs.stop()
    rid = p.swarm()
    row = store.get(p.owner.uid, rid)
    return rid, row['records'][0]['id']


def test_runner_consent_guard_without_store_callback(production):
    p = production
    rid, record = queued_context(p)
    def revoke(url, body):
        if '/chat/' in str(url):
            consent.set_consent(p.owner.uid, 'swarm', False, actor_id=p.owner.uid)
    p.transport.after = revoke
    runner = R.SwarmRunner(ai=p.app.state.ai, lit=p.app.state.lit, is_allowed=consent.is_allowed)
    with pytest.raises(R.SwarmRunError, match='consent_revoked'):
        runner.run(p.owner.uid, rid, 'Synthetic question?', [record])
    assert len([c for c in p.transport.calls if '/chat/' in c['url']]) == 1


def test_job_final_consent_guard_after_actual_runner(production, monkeypatch):
    p = production
    original = R.SwarmRunner.run
    def at_return(runner, *args, **kwargs):
        value = original(runner, *args, **kwargs)
        consent.set_consent(p.owner.uid, 'swarm', False, actor_id=p.owner.uid)
        return value
    monkeypatch.setattr(R.SwarmRunner, 'run', at_return)
    rid = p.swarm()
    run = p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert run['status'] == 'failed' and run['error'] == 'consent_revoked'


@pytest.mark.parametrize('invalid', [{'synthesis': 7}, []])
def test_referee_type_guard_has_typed_failure_and_valid_control(production, invalid):
    p = production
    p.transport.replies = [invalid, {'synthesis': 'Synthetic source only', 'points': [], 'open_questions': []}]
    runner = R.SwarmRunner(ai=p.app.state.ai, lit=p.app.state.lit)

    counted = []

    def referee():
        # ERRATA E26: one write-up is the messages, the readers that may be asked a follow-up, the
        # ids of the table's rows and a counter for the tokens of every call that reached the model
        return runner._referee(p.owner.uid, [{'role': 'user', 'content': 'Synthetic?'}], [], set(),
                               lambda t_in, t_out: counted.append((t_in, t_out)), purpose='swarm.referee')
    with pytest.raises(R.RefereeFailed, match='referee_invalid_output'):
        referee()
    draft = referee()
    assert draft['synthesis'] == 'Synthetic source only' and (draft['leading'], draft['urgency']) == ('', '')
    assert counted == [(80, 40), (80, 40)], 'the unreadable reply still spent its tokens'
    assert p.transport.replies == []


def test_status_transition_guard_is_independently_exercised(production):
    p = production
    rid = p.swarm()
    p.wait(f'/api/swarm/runs/{rid}', {'running'})
    assert p.owner.post(f'/api/swarm/runs/{rid}/discard').status_code == 200
    with pytest.raises(store.RunStateError):
        store.set_status(p.owner.uid, rid, 'held')
    assert store.get(p.owner.uid, rid)['status'] == 'discarded'


def test_done_job_without_run_close_is_reconciled(production):
    p = production
    rid, _ = queued_context(p)
    jid = store.get(p.owner.uid, rid)['job_id']
    with db.tx() as con:
        con.execute("UPDATE jobs SET status='done' WHERE id=?", (jid,))
    assert p.owner.get(f'/api/swarm/runs/{rid}').json()['data']['status'] == 'failed'
