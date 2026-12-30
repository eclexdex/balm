"""Real lane registration and member controls; no production accounts."""
import pytest
from balm.core import db

URL='/api/interview/step'
INFO='/api/interview/conversations'


def test_disabled_is_not_a_fixture(harness,member):
    assert member.get('/api/interview/sessions').status_code==200
    assert member.get(INFO).json()['data']=={'enabled':False}
    assert member.post(URL,json={'op':'pair_start'}).status_code==404
    assert harness.client.get(INFO).status_code==401


def test_owner_tables(harness,member):
    names={r[0] for r in db.get_db().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'interview_conversation_link','interview_conversation_receipts','interview_conversation_next'} <= names


class SyntheticTransport:
    tenant = 'unit-tenant'
    portal = 'https://commons.example.test'
    identity = 'unit-tenant-v1'
    def __init__(self):
        self.requests=[]
    def exchange(self, op, **fields):
        self.requests.append((op, sorted(fields)))
        if op=='pair': return {'binding':'b'*64}
        if op=='list': return {'slots':[]}
        if op=='unlink': return {'ok':True}
        raise AssertionError(op)


def test_scope_and_confirmation(harness, member, other):
    from balm.lanes.interview import appointments as a
    import secrets
    from balm.core.auth import hash_password
    transport=SyntheticTransport()
    harness.app.state.appointments=a.Coordinator(transport)
    password=secrets.token_urlsafe(24)
    with db.tx() as con:
        con.execute('UPDATE users SET password_hash=? WHERE id=?',(hash_password(password),member.user['id']))
    assert member.get(INFO).json()['data']['linked'] is False
    req=lambda who,op,**fields: who.post(URL,json=dict(op=op,**fields))
    assert req(member,'pair_start',user_id=other.user['id']).status_code==400
    r=req(member,'pair_start')
    assert r.status_code==200 and len(r.json()['data']['starter'])==64
    assert req(other,'pair_finish',code='a'*64,password=password,confirm=True).status_code!=200
    assert req(member,'pair_finish',code='a'*64,password='incorrect',confirm=True).status_code==403
    assert not transport.requests
    assert req(member,'pair_finish',code='a'*64,password=password,confirm=True).status_code==200
    assert transport.requests==[('pair',['code','starter'])]
    harness.app.state.appointments=a.Coordinator(transport)
    assert member.get(INFO).json()['data']['linked'] is True
    assert other.get(INFO).json()['data']['linked'] is False
    assert req(member,'pair_finish',code='a'*64,password=password,confirm=True).status_code==409
    assert req(member,'unlink',confirm=False).status_code==400
    assert req(member,'unlink',confirm=True).status_code==200
    assert not member.get(INFO).json()['data']['linked']


def test_absent_receipt_is_not_a_success(harness, member, other):
    from balm.lanes.interview.appointments import Coordinator
    harness.app.state.appointments = Coordinator(SyntheticTransport())
    for actor in (member, other):
        r = actor.post(URL, json={'op':'receipt','slot':'c'*64})
        assert r.status_code == 404


def test_private_pair_refuses_audio_retention_and_partial_voice(harness):
    from dataclasses import replace
    from balm.lanes.interview import conversation as c
    from balm.core.web import ApiError
    for args in ({'onboard_retain_audio':True}, {'asr_base':'http://127.0.0.1:8070'},
                 {'tts_base':'https://example.test'}):
        with pytest.raises((ApiError,ValueError)):
            c._voice_config(replace(harness.settings,**args))


@pytest.mark.parametrize('failure', ['ai_unavailable', 'calendar_unavailable', 'retention_violation'])
def test_speech_failure_preserves_typing_only_for_transient_asr(harness, member, other, monkeypatch, failure):
    import time
    from balm.core import sessions, onboard_voice
    from balm.core.web import ApiError
    from balm.lanes.interview import appointments as a, conversation as c
    coord = a.Coordinator(SyntheticTransport())
    harness.app.state.appointments = coord
    call, slot = 'c'*64, 'e'*64
    uid = member.user['id']
    sid = sessions.hash_sid(member.sid)
    end = int(time.time()) + 600
    def authorize(rc, fence=False):
        if failure == 'calendar_unavailable' and room.mic:
            raise ApiError('calendar_unavailable', 503)
        return end
    room = c.Room(uid, sid, 'b'*64, slot, 0, 'welcome', end, authorize)
    live = a.Live(uid, sid, slot, end, room)
    coord.calls[call] = live
    # Register the real joined state before driving the mounted coordinator.
    room.phase = 'talk'
    room.queue = c.F.agenda('welcome', None)
    def step(who, op, **kw):
        return who.post(URL, json=dict(op=op, call=call, **kw))
    def unavailable(*args):
        raise ApiError(failure, 503)
    monkeypatch.setattr(c, '_voice_config', lambda _: object())
    monkeypatch.setattr(onboard_voice, '_voice_clip', unavailable)
    try:
        assert step(member, 'voice', allow=True, rev=0).status_code == 200
        timer = live.timer
        failed = step(member, 'hear', rev=0, audio_b64='synthetic', sample_rate=16000)
        assert failed.status_code == 503 and failed.json()['error']['code'] == failure
        assert step(other, 'look').status_code == 404
        if failure == 'ai_unavailable':
            assert call in coord.calls and live.timer is timer
            assert step(member, 'look').json()['data']['q'] == 'goal'
            assert step(member, 'turn', rev=0, words='skip').json()['data']['q'] == 'conditions'
            assert not room.mic and room.rev == 1
        else:
            assert room.phase == 'closed' and call not in coord.calls
            assert step(member, 'look').status_code == 404
    finally:
        coord.expire(call)


def test_socii_uses_separate_interview_adapter(harness, monkeypatch):
    from dataclasses import replace
    from balm.core import onboard_voice as V
    from balm.core.config import ConfigError, Settings
    from balm.lanes.interview import conversation as c
    from balm.core.security import SecurityMiddleware
    base = 'http://127.0.0.1:18843/only-interview'
    assert getattr(harness.settings, 'interview_speech_base', None) == ''
    s = replace(harness.settings, interview_speech_base=base, conversations_config='synthetic',
                ai_allowlist=('127.0.0.1:18843',))
    s._check_voice_bases()
    assert SecurityMiddleware(None, s).local_mic
    assert not V.voice_config(s).asr_base and not V.voice_config(s).tts_base
    assert c._voice_config(s) == V.VoiceConfig(base, base, False)
    monkeypatch.setenv('BALM_INTERVIEW_SPEECH_BASE',base)
    monkeypatch.setenv('BALM_CONVERSATIONS_CONFIG','synthetic')
    monkeypatch.setenv('BALM_AI_ALLOWLIST','127.0.0.1:18843')
    assert Settings.from_env('test').interview_speech_base == base
    with pytest.raises(ConfigError):
        replace(s,interview_speech_base='http://127.0.0.1/voice',asr_base='http://localhost:80',
                ai_allowlist=('127.0.0.1:80','localhost:80'))._check_voice_bases()
    for kw in (dict(asr_base=base), dict(tts_base=base), dict(ai_allowlist=()),
               dict(onboard_retain_audio=True), dict(conversations_config=''),
               dict(interview_speech_base='https://other.invalid:18843/',ai_allowlist=('other.invalid:18843',))):
        with pytest.raises(ConfigError):
            replace(s, **kw)._check_voice_bases()


def test_no_ambient_transport(harness):
    from balm.lanes.interview.commons_client import Client
    for url in ['http://127.0.0.1:9999','https://public.invalid','https://127.0.0.1/?x=y']:
        with pytest.raises(ValueError):
            Client(dict(tenant='lab',origin='https://portal.example.test',endpoint=url,ca='',cert='',key='',peer_sha256='f'*64))
