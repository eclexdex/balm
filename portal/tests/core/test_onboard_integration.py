"""Offline synthetic onboarding integration gates; real stores, no live engines."""
from __future__ import annotations

import dataclasses

from balm.core import onboard_tune
from balm.lanes.insights import LANE as INSIGHTS
from balm.lanes.labs import LANE as LABS
from balm.testing import make_harness


def test_insights_actual_chat_uses_owner_tuned_vocabulary_only():
    h = make_harness(lanes=[INSIGHTS, LABS])
    try:
        owner, other = h.login(), h.login()
        for user in (owner, other):
            for day, value in [('2026-01-01', '13.5'), ('2026-02-01', '13.6')]:
                response = user.post('/api/labs/manual', json={
                    'collected_at': day,
                    'rows': [{'name': 'Hemoglobin', 'value': value, 'unit': 'g/dL', 'range': '13.0-17.0'}]})
                assert response.status_code == 201
        response = owner.post('/api/onboard/apply', json={
            'version': 1, 'comfort': {'tone': 'clinical', 'reading_level': 10}})
        assert response.status_code == 200
        response = owner.post('/api/insights/explain', json={'group': 'hgb'})
        assert response.status_code == 200
        messages = h.fake_ai.calls[-1]['messages']
        assert h.fake_ai.calls[-1]['user_id'] == owner.user['id']
        assert 'standard clinical terminology' in messages[0]['content']
        assert 'grade-10' in messages[0]['content']
        assert 'never' in messages[0]['content']  # original safety rules retained
        response = other.post('/api/insights/explain', json={'group': 'hgb'})
        assert response.status_code == 200
        assert 'Reader preference' not in h.fake_ai.calls[-1]['messages'][0]['content']
        assert onboard_tune.style_for(other.user['id']) is None
    finally:
        h.close()


def test_production_medication_interactions_are_honest_without_the_web_lookup():
    """A production server that was not given the web-lookup settings says so:
    the check state names the reason, a web check is refused in plain words,
    and no result exists until a check has really run."""
    import pytest

    from balm.core import weblookup
    from balm.core.web import ApiError
    from balm.lanes.meds import LANE as MEDS
    from balm.lanes.meds.routes import interactions_check, interactions_state
    from types import SimpleNamespace

    h = make_harness(lanes=[MEDS])
    try:
        user = h.login()
        settings = dataclasses.replace(h.settings, env='prod')
        assert (settings.weblookup_base, settings.weblookup_allowlist) == ('', ())
        assert weblookup.WebLookup(settings).state() == {
            'available': False, 'reason': 'web lookup is not set up on this server'}
        # Exercise the actual routes with production settings, real consent/store/audit.
        from balm.core import crypto, db, consent, audit
        uid = user.user['id']
        rc = SimpleNamespace(
            settings=settings, user=SimpleNamespace(id=uid, display_name='', email=''),
            db=db.get_db(), ukey=crypto.keyring.for_user(uid),
            json=lambda: {'mode': 'web'},
            consent=SimpleNamespace(require=lambda scope: consent.require(rc, scope),
                                    allowed=lambda scope: consent.is_allowed(uid, scope)),
            audit=lambda action, **kw: audit.record(uid, action, subject_user_id=uid, **kw))
        state = interactions_state(rc)
        assert state['web']['set_up'] is False
        assert state['web']['reason'] == 'web lookup is not set up on this server'
        assert state['last'] is None and state['running'] is None and state['failed'] is None
        assert 'not medical advice' in state['disclaimer']
        with pytest.raises(ApiError) as refused:
            interactions_check(rc)
        assert (refused.value.code, refused.value.status) == ('lookup_unavailable', 503)
        assert refused.value.message == 'web lookup is not set up on this server'
        assert interactions_state(rc)['last'] is None
    finally:
        h.close()
