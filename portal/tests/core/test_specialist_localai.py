"""LOCALAI synthetic-transport counterexamples; actual adapters, no network/fakes."""
from __future__ import annotations

import json
import importlib
from dataclasses import replace

import httpx
import pytest

from balm.core import ai, web
from balm.core.config import ConfigError, Settings, host_port_of

# Synthetic wire fixture with the compatibility alias configured for both roles.
# pinned to the 512k alias (still accepted, ERRATA E17). The new default chat alias
# and the per-alias deployment map have their own tests at the end of this file.
PIN = 'chat-model-longctx'
DEPLOYMENT = 'demo-vision'
CHAT = 'chat-model'
CHAT_DEPLOYMENT = 'demo-chat-a'
small_local_model = 'a small local model'
# Independent expected deployment identities.
CHAT_DEPLOYMENTS = (CHAT_DEPLOYMENT, 'demo-chat-b', 'demo-chat-c')
DEPLOYMENTS_512K = (DEPLOYMENT,)


def completion(**updates):
    data = {'model': PIN, 'choices': [{'message': {'content': 'SYNTHETIC answer'}}],
            'usage': {'prompt_tokens': 3, 'completion_tokens': 2}}
    data.update(updates)
    return data


@pytest.fixture
def wire(monkeypatch):
    settings = Settings(env='prod', ai_base='http://gate.synthetic.test:8443',
                        lit_base='http://lit.synthetic.test:8443',
                        ai_chat_model=PIN, ai_vision_model=PIN,
                        ai_allowlist=('gate.synthetic.test:8443', 'lit.synthetic.test:8443'))
    monkeypatch.setattr(ai, '_SETTINGS', settings)
    events, calls, replies, options = [], [], [], []
    monkeypatch.setattr(ai.audit, 'record', lambda *args, **kwargs: events.append((args, kwargs)))
    def no_credentials():
        return {'Authorization': 'Bearer SYNTHETIC_NOT_A_CREDENTIAL'}
    monkeypatch.setattr(ai, '_auth_header', no_credentials)
    real = httpx.Client
    def handler(request):
        calls.append(request)
        if replies:
            reply = replies.pop(0)
            if isinstance(reply, BaseException):
                raise reply
            return reply
        model = json.loads(request.content).get('model') if request.content else None
        if model == 'embedding-model':
            data = {'model': model, 'data': [{'embedding': [0.1, 0.2]}]}
        else:
            data = completion(model=model)
        mid = CHAT_DEPLOYMENT if model == CHAT else DEPLOYMENT  # each alias has its own deployment
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': mid})
    def factory(*args, **kwargs):
        options.append(dict(kwargs))
        kwargs['transport'] = httpx.MockTransport(handler)
        return real(*args, **kwargs)
    monkeypatch.setattr(ai.httpx, 'Client', factory)
    return settings, ai.AIClient(settings), calls, replies, events, options


def reply(wire, data, headers=None):
    # Raw bytes intentionally permit malformed upstream NaN JSON; HTTPX's
    # json= encoder correctly refuses generating NaN and is not the subject.
    wire[3].append(httpx.Response(200, content=json.dumps(data).encode(),
                                 headers={'x-litellm-model-id': DEPLOYMENT} if headers is None else headers))


def chat(wire, **kwargs):
    return wire[1].chat([{'role': 'user', 'content': 'SYNTHETIC public fixture'}],
                        purpose='probe.localai', user_id='u_synthetic', **kwargs)


def test_model_identity_is_preserved_not_relabelled(wire):
    result = chat(wire)
    assert result.model == PIN
    assert result.model_id == DEPLOYMENT
    assert ai.MODELS['reason'] == 'reasoning-model'
    assert ai.MODELS['embed'] == 'embedding-model'
    # Reranking is provided by literature retrieval, not an invented AI API.


@pytest.mark.parametrize('headers', [{}, {'x-litellm-model-id': 'wrong-deployment'}], ids=['missing', 'wrong'])
@pytest.mark.parametrize('method', ['chat', 'vision'])
def test_production_deployment_identity_refused(wire, headers, method):
    # E17: a refused deployment is tried once more, then the call fails visibly.
    reply(wire, completion(), headers)
    reply(wire, completion(), headers)
    with pytest.raises(ai.DeploymentRefused):
        if method == 'chat':
            chat(wire)
        else:
            wire[1].vision(b'SYNTHETIC PNG', 'fixture', purpose='probe.localai', user_id='u_synthetic')
    assert len(wire[2]) == 2, 'exactly one retry'
    assert [event[1]['meta']['ok'] for event in wire[4]] == [False, False], 'every attempt is audited'


@pytest.mark.parametrize('method', ['chat', 'vision'])
def test_refused_deployment_is_retried_once_and_the_pinned_one_is_accepted(wire, method):
    reply(wire, completion(), {'x-litellm-model-id': small_local_model})
    if method == 'chat':
        result = chat(wire)  # the second attempt lands on the fixture's pinned deployment
    else:
        result = wire[1].vision(b'SYNTHETIC PNG', 'fixture', purpose='probe.localai', user_id='u_synthetic')
    assert result.model == PIN and result.model_id == DEPLOYMENT
    assert len(wire[2]) == 2
    assert json.loads(wire[2][0].content) == json.loads(wire[2][1].content), 'the retry repeats the same request'
    assert [event[1]['meta']['ok'] for event in wire[4]] == [False, True]


def test_wrong_model_name_is_not_retried(wire):
    reply(wire, completion(model=CHAT))  # the fixture asked for the 512k alias
    with pytest.raises(ai.AIUnavailable) as caught:
        chat(wire)
    assert not isinstance(caught.value, ai.DeploymentRefused)
    assert len(wire[2]) == 1


@pytest.mark.parametrize('method', ['chat', 'vision', 'embed'])
def test_cache_bypass_no_proxy_no_fallback_for_each_role(wire, method):
    if method == 'chat': chat(wire)
    elif method == 'vision': wire[1].vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
    else: wire[1].embed(['fixture'], purpose='probe', user_id='u_synthetic')
    request = wire[2][-1]
    assert request.headers['cache-control'] == 'no-cache'
    assert json.loads(request.content)['disable_fallbacks'] is True
    assert wire[5][-1]['trust_env'] is False
    assert wire[5][-1]['follow_redirects'] is False


@pytest.mark.parametrize('updates', [
    {'choices': 'bad'}, {'choices': [1]}, {'choices': [{'message': []}]},
    {'choices': []}, {'choices': [{'message': {'content': ['not text']}}]},
    {'usage': 'bad'},
    {'usage': {'prompt_tokens': 'bad'}}, {'usage': {'completion_tokens': -1}},
    {'usage': {'prompt_tokens': True}},
], ids=['choices-type', 'choice-type', 'message-type', 'empty', 'content-type',
        'usage-type', 'usage-value', 'usage-negative', 'usage-bool'])
@pytest.mark.parametrize('method', ['chat', 'vision'])
def test_bad_completion_is_honest_unavailable_not_500_or_success(wire, updates, method):
    reply(wire, completion(**updates))
    with pytest.raises(ai.AIUnavailable) as caught:
        if method == 'chat': chat(wire)
        else: wire[1].vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
    response = web._map_exception(caught.value)
    assert response.status_code == 503
    assert b'ai_unavailable' in response.body
    assert wire[4][-1][1]['meta']['ok'] is False


@pytest.mark.parametrize('choice', [
    {'message': {'content': ''}}, {'message': {'content': '   '}}, {'message': {'content': None}},
    {'message': {'content': None, 'reasoning': 'SYNTHETIC thinking that used the whole budget'}},
    {'finish_reason': 'length', 'message': {'content': '{"claims": [{"text": "cut mid-JSO'}},
    {'finish_reason': 'length', 'message': {'content': ''}},
], ids=['empty', 'blank', 'null', 'reasoning-only', 'cut-mid-json', 'length-empty'])
@pytest.mark.parametrize('method', ['chat', 'reason', 'vision'])
def test_cut_off_or_empty_reply_is_truncated_not_parsed_or_dropped(wire, choice, method):
    """E17: finish_reason "length" or empty content is its own honest failure."""
    model = 'reasoning-model' if method == 'reason' else PIN
    reply(wire, completion(model=model, choices=[choice], usage={'prompt_tokens': 40, 'completion_tokens': 32768}))
    with pytest.raises(ai.AITruncated) as caught:
        if method == 'vision': wire[1].vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
        else: chat(wire, role='reason' if method == 'reason' else 'chat')
    assert (caught.value.tokens_in, caught.value.tokens_out) == (40, 32768)
    response = web._map_exception(caught.value)
    assert response.status_code == 503
    body = json.loads(response.body)['error']
    assert body['code'] == 'ai_truncated' and 'cut off' in body['message']
    assert 'SYNTHETIC' not in body['message'] and 'claims' not in body['message']
    meta = wire[4][-1][1]['meta']
    assert meta['ok'] is False and meta['tokens_out'] == 32768, 'the spent budget is still audited'
    assert len(wire[2]) == 1, 'the client itself does not retry a cut-off reply'


@pytest.mark.parametrize('method', ['chat', 'reason', 'vision'])
def test_slow_model_is_a_timeout_not_unreachable(wire, method):
    wire[3].append(httpx.ReadTimeout('synthetic content must not leak'))
    with pytest.raises(ai.AITimeout) as caught:
        if method == 'vision': wire[1].vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
        else: chat(wire, role='reason' if method == 'reason' else 'chat')
    assert 'synthetic content must not leak' not in str(caught.value)
    response = web._map_exception(caught.value)
    body = json.loads(response.body)['error']
    assert response.status_code == 503 and body['code'] == 'ai_timeout'
    assert 'too long' in body['message'] and 'reachable' not in body['message']
    assert wire[4][-1][1]['meta']['ok'] is False


@pytest.mark.parametrize('error', [httpx.ConnectError('synthetic'), httpx.ConnectTimeout('synthetic')],
                         ids=['refused', 'connect-timeout'])
def test_a_gate_that_cannot_be_connected_to_stays_unavailable(wire, error):
    wire[3].append(error)
    with pytest.raises(ai.AIUnavailable) as caught: chat(wire)
    assert not isinstance(caught.value, ai.AITimeout)
    assert b'ai_unavailable' in web._map_exception(caught.value).body


@pytest.mark.parametrize('method', ['doc', 'stats'])
@pytest.mark.parametrize('data', [[], 'not an object', 1])
def test_literature_get_object_contract_survives_optimization(wire, method, data):
    reply(wire, data)
    client = ai.LitClient(wire[0])
    with pytest.raises(ai.AIUnavailable):
        if method == 'doc': client.doc('pubmed:123', user_id='u_synthetic', purpose='probe')
        else: client.stats(user_id='u_synthetic', purpose='probe')


def test_citation_json_scalar_is_not_a_citation(wire):
    reply(wire, ['not a citation'])
    with pytest.raises(ai.AIUnavailable):
        ai.LitClient(wire[0]).cite('pubmed:123', user_id='u_synthetic', purpose='probe')


@pytest.mark.parametrize('data', [
    [], [{'embedding': 'bad'}], [{'embedding': [float('nan')]}],
    [{'embedding': [True]}], [{'embedding': []}], [{'embedding': [0.1]}, {'embedding': [0.2]}],
])
def test_embedding_shape_count_and_finite_values(wire, data):
    reply(wire, {'model': 'embedding-model', 'data': data})
    with pytest.raises(ai.AIUnavailable):
        wire[1].embed(['synthetic'], purpose='probe', user_id='u_synthetic')


@pytest.mark.parametrize('url', ['http://gate.synthetic.test:0/x', 'http://gate.synthetic.test:/x'])
def test_invalid_explicit_ports_fail_before_transport(wire, url):
    with pytest.raises(ConfigError):
        host_port_of(url)
    with pytest.raises(ai.AIUnavailable):
        ai._http_post(url, json_body={})
    assert wire[2] == []


@pytest.mark.parametrize('name', ['ai_base', 'lit_base'])
def test_base_query_is_not_silently_retargeted(wire, name):
    settings = replace(wire[0], **{name: getattr(wire[0], name) + '?route=other'})
    with pytest.raises(ConfigError):
        settings._check_ai_bases()


@pytest.mark.parametrize('method', ['chat', 'vision', 'embed'])
def test_model_payload_never_replayed_to_allowlisted_literature_origin(wire, method):
    wire[3].append(httpx.Response(307, headers={'location': wire[0].lit_base + '/collect'}))
    with pytest.raises(ai.EgressRefused):
        if method == 'chat': chat(wire)
        elif method == 'vision': wire[1].vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
        else: wire[1].embed(['synthetic'], purpose='probe', user_id='u_synthetic')
    assert len(wire[2]) == 1


class Chunked(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.read = 0
        self.closed = False
    def __iter__(self):
        for chunk in self.chunks:
            self.read += 1
            yield chunk
    def close(self): self.closed = True


def test_streamed_response_bounded_before_full_buffer(wire, monkeypatch):
    monkeypatch.setattr(ai, 'MAX_RESPONSE_BYTES', 64, raising=False)
    stream = Chunked([b'x' * 65, b'NEVER READ'])
    wire[3].append(httpx.Response(200, stream=stream))
    with pytest.raises(ai.AIUnavailable):
        ai._http_get(wire[0].lit_base + '/stats', parse_json=False)
    assert stream.closed and stream.read == 1


def test_request_size_refused_before_transport(wire, monkeypatch):
    monkeypatch.setattr(ai, 'MAX_REQUEST_BYTES', 64, raising=False)
    with pytest.raises(ai.AIUnavailable): chat(wire)
    assert wire[2] == []


def test_timeout_during_stream_is_unavailable_and_closes(wire):
    class TimeoutStream(Chunked):
        def __iter__(self):
            yield b'{' 
            raise httpx.ReadTimeout('synthetic content must not leak')
    stream = TimeoutStream([])
    wire[3].append(httpx.Response(200, stream=stream))
    with pytest.raises(ai.AIUnavailable) as caught: chat(wire)
    assert stream.closed
    assert 'synthetic content must not leak' not in str(caught.value)


def test_two_tenant_calls_do_not_share_headers_or_results(wire):
    for uid in ['u_synthetic_a', 'u_synthetic_b']:
        wire[1].chat([{'role': 'user', 'content': uid}], purpose='probe', user_id=uid)
    assert [item[1]['subject_user_id'] for item in wire[4]] == ['u_synthetic_a', 'u_synthetic_b']
    assert all('u_synthetic_' not in str(item[1]['meta']) for item in wire[4])
    assert len(wire[2]) == 2


def test_inactive_client_never_reads_another_configuration_key(wire, monkeypatch):
    reads = []
    monkeypatch.setattr(ai, '_auth_header', lambda: reads.append(True) or {})
    other = ai.AIClient(replace(wire[0], ai_key_file='/synthetic/not-opened.key'))
    with pytest.raises(ai.AIUnavailable):
        other.chat([], purpose='probe', user_id='u_synthetic_b')
    assert reads == [] and wire[2] == []


def test_chat_does_not_substitute_hidden_reasoning(wire):
    reply(wire, completion(choices=[{'message': {'content': '', 'reasoning': 'not visible content'}}]))
    with pytest.raises(ai.AIUnavailable): chat(wire)


def test_reason_role_no_longer_substitutes_reasoning_for_a_missing_answer(wire):
    # E17 amends CONTRACT §3: thinking that used the whole budget is a cut-off
    # reply, never an answer to parse.
    reply(wire, completion(model='reasoning-model', choices=[{'message': {'content': '', 'reasoning': 'SYNTHETIC reason'}}]))
    with pytest.raises(ai.AITruncated):
        chat(wire, role='reason')
    reply(wire, completion(model='reasoning-model', choices=[{'message': {'content': 'SYNTHETIC answer', 'reasoning': 'SYNTHETIC reason'}}]))
    result = chat(wire, role='reason')
    assert result.text == 'SYNTHETIC answer' and result.model == 'reasoning-model'


# A reply whose SHAPE is wrong (hits not a list, a hit not an object, a score that
# is not a number) is unusable and degrades. An unreadable year is not in this
# list: see test_literature_year_is_best_effort_and_never_fails_a_search.
@pytest.mark.parametrize('data', [{'hits': 'bad'}, {'hits': [1]}, {'hits': [{'score': 'bad'}]},
                               {'hits': [{'pmid': '91000001', 'title': 'Synthetic', 'score': 'bad'}]}])
@pytest.mark.parametrize('method', ['search', 'similar'])
def test_literature_hit_parser_degrades_consistently(wire, data, method):
    reply(wire, data)
    client = ai.LitClient(wire[0])
    with pytest.raises(ai.AIUnavailable):
        getattr(client, method)('synthetic', user_id='u_synthetic', purpose='probe')
    assert wire[4][-1][1]['meta']['ok'] is False


@pytest.mark.parametrize('raw, year', [
    ({'year': 2026}, 2026), ({'year': '2019'}, 2019),
    ({'provenance': {'pub_date': '2019-05-01'}}, 2019),       # the engine's date string
    ({'provenance': {'pub_date': '1998 Dec-1999 Jan'}}, 1998),  # a MEDLINE date range
    ({'provenance': {'pub_date': '2021'}, 'year': 1990}, 2021),  # provenance wins over the old field
    ({'year': 'bad'}, 0), ({'provenance': {'pub_date': 'Spring issue'}}, 0),
    ({'year': None}, 0), ({}, 0),
])
@pytest.mark.parametrize('method', ['search', 'similar'])
def test_literature_year_is_best_effort_and_never_fails_a_search(wire, raw, year, method):
    """The parser reads the year as the leading four digits of the engine's date
    string (production hotpatch 2026-11-08: real hits carry provenance.pub_date,
    not an integer year). A year it cannot read is 0 = unknown, the hit is kept
    with its identity, and the search succeeds: a bibliographic detail is never a
    reason to answer 503. (This case used to be listed above as a failure, from
    the time the year was parsed with int().)"""
    hit = {'pmid': '91000001', 'title': 'Synthetic null-result canary', 'score': 0.5, **raw}
    reply(wire, {'hits': [hit, {'pmid': '91000002', 'title': 'Synthetic second hit', 'year': 2024}]})
    hits = getattr(ai.LitClient(wire[0]), method)('synthetic', user_id='u_synthetic', purpose='probe')
    assert [(h.pmid, h.title, h.year) for h in hits] == [
        ('91000001', 'Synthetic null-result canary', year), ('91000002', 'Synthetic second hit', 2024)]
    assert type(hits[0].year) is int
    meta = wire[4][-1][1]['meta']
    assert meta['ok'] is True and meta['hits'] == 2


def test_cancelled_consumer_closes_stream_without_swallowing_cancel(wire):
    class Cancelled(BaseException): pass
    class CancelStream(Chunked):
        def __iter__(self):
            yield b'{' 
            raise Cancelled()
    stream = CancelStream([])
    wire[3].append(httpx.Response(200, stream=stream))
    with pytest.raises(Cancelled): chat(wire)
    assert stream.closed


def test_embedding_dimensions_must_agree(wire):
    reply(wire, {'model': 'embedding-model', 'data': [{'embedding': [0.1]}, {'embedding': [0.2, 0.3]}]})
    with pytest.raises(ai.AIUnavailable):
        wire[1].embed(['one', 'two'], purpose='probe', user_id='u_synthetic')


def test_request_invalid_json_fails_cleanly_before_transport(wire):
    with pytest.raises(ai.AIUnavailable):
        ai._http_post(wire[0].ai_base + '/v1/embeddings', json_body={'input': float('nan')})
    assert wire[2] == []


def test_valid_literature_empty_hits_and_real_plain_citation(wire):
    reply(wire, {'hits': []})
    assert ai.LitClient(wire[0]).search('synthetic', user_id='u_synthetic', purpose='probe') == []
    wire[3].append(httpx.Response(200, text='PUBLIC synthetic citation.'))
    assert ai.LitClient(wire[0]).cite('pubmed:123', user_id='u_synthetic', purpose='probe') == 'PUBLIC synthetic citation.'


def test_slow_drip_cannot_reset_total_stream_budget(wire, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(ai.time, 'monotonic', lambda: now[0])
    class SlowStream(Chunked):
        def __iter__(self):
            now[0] = 2.0
            yield b'{}'
    stream = SlowStream([])
    wire[3].append(httpx.Response(200, stream=stream))
    with pytest.raises(ai.AIUnavailable):
        ai._http_get(wire[0].lit_base + '/stats', timeout=1)
    assert stream.closed


@pytest.mark.parametrize('timeout', [0, -1, None, True, float('inf'), float('nan')])
def test_timeout_must_be_a_finite_positive_budget(wire, timeout):
    with pytest.raises(ai.AIUnavailable):
        ai._http_get(wire[0].lit_base + '/stats', timeout=timeout)
    assert wire[2] == []
    assert wire[5] == []


def test_redirect_cannot_restart_exhausted_budget(wire, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(ai.time, 'monotonic', lambda: now[0])
    class Expired(Chunked):
        def close(self):
            super().close()
            now[0] = 2.0
    stream = Expired([])
    wire[3].append(httpx.Response(307, headers={'location': '/next'}, stream=stream))
    with pytest.raises(ai.AIUnavailable):
        ai._http_get(wire[0].lit_base + '/stats', timeout=1)
    assert len(wire[2]) == 1 and stream.closed


def test_parent_generated_probe_uses_actual_client_and_never_prints_answers(wire, monkeypatch, capsys):
    parent_probe = importlib.import_module('parent_probe')
    replies = []
    def handler(request):
        body = json.loads(request.content)
        assert body['disable_fallbacks'] is True
        assert request.headers['cache-control'] == 'no-cache'
        assert request.headers['authorization'] == 'Bearer SYNTHETIC_NOT_A_CREDENTIAL'
        model = body['model']
        if model == 'embedding-model':
            data = {'model': model, 'data': [{'embedding': [0.1, 0.2]}]}
            mid = 'synthetic-embedding-deployment'
        else:
            text = 'red square and blue circle, 731' if isinstance(body['messages'][0]['content'], list) else 'PUBLIC731'
            data = completion(choices=[{'message': {'content': text}}])
            mid = DEPLOYMENT
        replies.append(request)
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': mid,
                                                       'x-litellm-model-api-base': 'http://model.example.test:1234'})
    # Recover the installed Client class, not the fixture's nested factory.
    from httpx._client import Client
    monkeypatch.setattr(ai.httpx, 'Client', Client)
    result = parent_probe.run_generated_probe(wire[0], credential='SYNTHETIC_NOT_A_CREDENTIAL',
                                             transport=httpx.MockTransport(handler))
    assert result['status'] == 'PASS_GENERATED_PUBLIC_ONLY' and result['native'] is False
    assert result['counts']['requests'] == 3 and result['model_id'] == DEPLOYMENT
    assert result['rerank_serving'] == 'NOT_EXECUTED'
    encoded = json.dumps(result)
    assert 'red square' not in encoded and 'SYNTHETIC_NOT_A_CREDENTIAL' not in encoded
    assert capsys.readouterr().out == ''


@pytest.mark.parametrize('change', ['native', 'chat-model', 'model', 'hash', 'origin', 'origin-path', 'base-path', 'base-query', 'platform'])
def test_parent_preflight_refuses_before_key_read_or_http(wire, monkeypatch, change):
    parent_probe = importlib.import_module('parent_probe')
    monkeypatch.setattr(parent_probe.platform, 'system', lambda: 'Linux')
    args = dict(root=__import__('pathlib').Path(ai.__file__).resolve().parents[2],
                base=wire[0].ai_base, approved_origin=wire[0].ai_base, key_hash='a' * 64,
                chat_model=PIN, vision_model=PIN, native_authorized=True)
    if change == 'native': args['native_authorized'] = False
    elif change == 'chat-model': args['chat_model'] = 'reasoning-model'
    elif change == 'model': args['vision_model'] = 'reasoning-model'
    elif change == 'hash': args['key_hash'] = ''
    elif change == 'origin': args['approved_origin'] = wire[0].lit_base
    elif change == 'origin-path': args['approved_origin'] += '/not-a-gate'
    elif change == 'base-path': args['base'] += '/direct-gpu'
    elif change == 'base-query': args['base'] += '?credential=not-real'
    else: monkeypatch.setattr(parent_probe.platform, 'system', lambda: 'Darwin')
    with pytest.raises(parent_probe.ProbeRefused): parent_probe.preflight(**args)
    assert wire[2] == []


@pytest.mark.parametrize('case', ['empty', 'large', 'hash', 'mode', 'not-file', 'nonascii', 'whitespace'])
def test_parent_key_guards_use_in_memory_synthetic_marker_only(monkeypatch, case):
    import hashlib
    import io
    import os
    from pathlib import Path
    import stat
    from types import SimpleNamespace
    probe = importlib.import_module('parent_probe')
    raw = b'SYNTHETIC_NOT_A_CREDENTIAL\n'
    mode = stat.S_IFREG | 0o400
    if case == 'empty': raw = b''
    elif case == 'large': raw = b'X' * 8193
    elif case == 'mode': mode = stat.S_IFREG | 0o644
    elif case == 'not-file': mode = stat.S_IFDIR | 0o400
    elif case == 'nonascii': raw = b'\xff'
    elif case == 'whitespace': raw = b'SYNTHETIC INVALID'
    expected = hashlib.sha256(raw).hexdigest() if case != 'hash' else '0' * 64
    class MemoryOnly(io.BytesIO):
        def fileno(self): return 12345
    flags = []
    # os is process-global: restore before pytest's own capture checks fstat.
    with monkeypatch.context() as m:
        m.setattr(probe.os, 'open', lambda path, f: flags.append(f) or 12345)
        m.setattr(probe.os, 'fdopen', lambda fd, mode: MemoryOnly(raw))
        m.setattr(probe.os, 'fstat', lambda fd: SimpleNamespace(st_mode=mode))
        with pytest.raises(probe.ProbeRefused):
            probe.load_parent_key(Path('/never-opened-synthetic-path'), expected)
    assert flags == [os.O_RDONLY | os.O_NOFOLLOW]


@pytest.mark.parametrize('case', ['model-id', 'upstream', 'missing-upstream', 'chat-answer', 'vision-answer', 'vision-red', 'vision-blue', 'vision-number', 'vision-square', 'vision-circle', 'embedding-id'])
def test_parent_serving_and_known_answer_refusals(wire, monkeypatch, case):
    probe = importlib.import_module('parent_probe')
    from httpx._client import Client
    monkeypatch.setattr(ai.httpx, 'Client', Client)
    def handler(request):
        body = json.loads(request.content)
        model = body['model']
        mid = DEPLOYMENT
        upstream = 'http://model.example.test:1234'
        if model == 'embedding-model':
            data = {'model': model, 'data': [{'embedding': [0.1]}]}
            mid = 'synthetic-embed' if case != 'embedding-id' else ''
        else:
            vision = isinstance(body['messages'][0]['content'], list)
            text = 'red square blue circle 731' if vision else 'PUBLIC731'
            if case == 'chat-answer' and not vision: text = 'WRONG'
            if case == 'vision-answer' and vision: text = 'WRONG'
            if vision:
                for name, word in [('vision-red', 'red'), ('vision-blue', 'blue'), ('vision-number', '731'),
                                   ('vision-square', 'square'), ('vision-circle', 'circle')]:
                    if case == name: text = text.replace(word, 'absent')
            data = completion(choices=[{'message': {'content': text}}])
            if case == 'model-id': mid = 'wrong-deployment'
            elif case == 'upstream': upstream = 'http://unapproved.synthetic.test:1234'
            elif case == 'missing-upstream': upstream = ''
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': mid,
                                                       'x-litellm-model-api-base': upstream})
    with pytest.raises(probe.ProbeRefused):
        probe.run_generated_probe(wire[0], credential='SYNTHETIC_NOT_A_CREDENTIAL',
                                   transport=httpx.MockTransport(handler))


def test_valid_parent_preflight_and_synthetic_key_control(wire, monkeypatch):
    import hashlib
    import io
    from pathlib import Path
    import stat
    from types import SimpleNamespace
    probe = importlib.import_module('parent_probe')
    monkeypatch.setattr(probe.platform, 'system', lambda: 'Linux')
    raw = b'SYNTHETIC_NOT_A_CREDENTIAL\n'
    digest = hashlib.sha256(raw).hexdigest()
    assert probe.preflight(root=Path(ai.__file__).resolve().parents[2], base=wire[0].ai_base,
                           approved_origin=wire[0].ai_base, key_hash=digest,
                           chat_model=PIN, vision_model=PIN, native_authorized=True) == 'gate.synthetic.test:8443'
    class MemoryOnly(io.BytesIO):
        def fileno(self): return 12345
    with monkeypatch.context() as m:
        m.setattr(probe.os, 'open', lambda path, flags: 12345)
        m.setattr(probe.os, 'fdopen', lambda fd, mode: MemoryOnly(raw))
        m.setattr(probe.os, 'fstat', lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o400))
        assert probe.load_parent_key(Path('/never-opened-synthetic-path'), digest) == 'SYNTHETIC_NOT_A_CREDENTIAL'


@pytest.mark.parametrize('upstream', ['http://model.example.test:8004/v1', 'http://alternate.example.test:8004/v1'])
def test_parent_attribution_recognizes_canonical_rigA_name_and_ip(wire, monkeypatch, upstream):
    """Both approved synthetic hostnames must pass the same checks."""
    probe = importlib.import_module('parent_probe')
    from httpx._client import Client
    monkeypatch.setattr(ai.httpx, 'Client', Client)
    def handler(request):
        body = json.loads(request.content)
        model = body['model']
        if model == 'embedding-model':
            data = {'model': model, 'data': [{'embedding': [0.1, 0.2]}]}
            mid = 'synthetic-embed'
        else:
            vision = isinstance(body['messages'][0]['content'], list)
            text = 'red square blue circle 731' if vision else 'PUBLIC731'
            data = completion(choices=[{'message': {'content': text}}])
            mid = DEPLOYMENT
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': mid,
                                                       'x-litellm-model-api-base': upstream})
    result = probe.run_generated_probe(wire[0], credential='SYNTHETIC_NOT_A_CREDENTIAL',
                                       transport=httpx.MockTransport(handler))
    assert result['status'] == 'PASS_GENERATED_PUBLIC_ONLY'
    assert result['counts']['requests'] == 3
    assert result['native'] is False


def test_parent_probe_budget_covers_observed_reasoning_before_visible_answer(wire, monkeypatch):
    """Native 32-token truncation has no visible content; 128 permits the answer."""
    probe = importlib.import_module('parent_probe')
    from httpx._client import Client
    monkeypatch.setattr(ai.httpx, 'Client', Client)
    def handler(request):
        body = json.loads(request.content)
        model = body['model']
        mid = DEPLOYMENT
        if model == 'embedding-model':
            data = {'model': model, 'data': [{'embedding': [0.1, 0.2]}]}
            mid = 'synthetic-embed'
        else:
            vision = isinstance(body['messages'][0]['content'], list)
            text = 'red square blue circle 731' if vision else 'PUBLIC731'
            if not vision and body['max_tokens'] < 128:
                data = completion(choices=[{'finish_reason': 'length', 'message':
                    {'content': '', 'reasoning_content': 'SYNTHETIC reasoning only'}}])
            else:
                data = completion(choices=[{'finish_reason': 'stop', 'message': {'content': text}}])
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': mid,
                      'x-litellm-model-api-base': 'http://alternate.example.test:8004/v1'})
    result = probe.run_generated_probe(wire[0], credential='SYNTHETIC_NOT_A_CREDENTIAL',
                                       transport=httpx.MockTransport(handler))
    assert result['status'] == 'PASS_GENERATED_PUBLIC_ONLY'
    assert result['counts']['requests'] == 3


# ----------------------------------------------------------- E17: aliases, budgets, deadlines
@pytest.fixture
def default_wire(wire, monkeypatch):
    """A production Settings with NO model env overrides: the new defaults."""
    settings = Settings(env='prod', ai_base=wire[0].ai_base, lit_base=wire[0].lit_base,
                        ai_allowlist=wire[0].ai_allowlist)
    monkeypatch.setattr(ai, '_SETTINGS', settings)
    return (settings, ai.AIClient(settings)) + wire[2:]


def test_default_aliases_text_chat_moves_and_vision_and_reason_stay(default_wire):
    settings = default_wire[0]
    assert settings.ai_chat_model == CHAT == ai.MODELS['chat']
    assert settings.ai_vision_model == PIN == ai.MODELS['vision']
    assert ai.MODELS['reason'] == 'reasoning-model'
    assert ai.DEPLOYMENT_IDS == {CHAT: CHAT_DEPLOYMENTS, PIN: DEPLOYMENTS_512K}
    assert ai.CHAT_DEPLOYMENT_ID == CHAT_DEPLOYMENT


def test_every_listed_example_row_is_accepted_and_nothing_else(default_wire):
    """Reject unknown, retired and wrong-alias deployments after the retry."""
    client, calls, replies = default_wire[1], default_wire[2], default_wire[3]
    def answer(model, mid):
        replies.append(httpx.Response(200, json=completion(model=model), headers={'x-litellm-model-id': mid}))
    for mid in CHAT_DEPLOYMENTS:
        del calls[:]
        answer(CHAT, mid)
        result = client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
        assert result.model_id == mid and len(calls) == 1, mid
    for mid in DEPLOYMENTS_512K:
        del calls[:]
        answer(PIN, mid)
        result = client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
        assert result.model_id == mid and len(calls) == 1, mid
    for wrong in ('retired-a', 'retired-b', 'unknown', 'demo-reranking', 'demo-embedding', 'retired-c', 'unlisted', DEPLOYMENT, ''):
        del calls[:]
        answer(CHAT, wrong); answer(CHAT, wrong)
        with pytest.raises(ai.DeploymentRefused):
            client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
        assert len(calls) == 2, wrong
    for wrong in ('retired-d', 'unlisted', 'unlisted-vision', *CHAT_DEPLOYMENTS):
        del calls[:]
        answer(PIN, wrong); answer(PIN, wrong)
        with pytest.raises(ai.DeploymentRefused):
            client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
        assert len(calls) == 2, wrong


def test_default_chat_alias_accepts_only_its_own_deployment(default_wire):
    client, calls, replies, events = default_wire[1], default_wire[2], default_wire[3], default_wire[4]
    def answer(mid):
        replies.append(httpx.Response(200, json=completion(model=CHAT), headers={'x-litellm-model-id': mid}))
    answer(CHAT_DEPLOYMENT)
    result = client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    assert (result.model, result.model_id) == (CHAT, CHAT_DEPLOYMENT) and len(calls) == 1
    assert json.loads(calls[0].content)['model'] == CHAT
    # the weaker second deployment behind the same alias, then the 512k one: both refused
    for wrong in (small_local_model, DEPLOYMENT):
        del calls[:]
        answer(wrong); answer(wrong)
        with pytest.raises(ai.DeploymentRefused):
            client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
        assert len(calls) == 2
    # one refusal, then the pinned deployment: the call succeeds
    del calls[:]
    answer(small_local_model); answer(CHAT_DEPLOYMENT)
    result = client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    assert result.model_id == CHAT_DEPLOYMENT and len(calls) == 2
    assert events[-2][1]['meta']['ok'] is False and events[-1][1]['meta']['ok'] is True


def test_default_vision_alias_is_checked_against_the_512k_deployment(default_wire):
    client, calls, replies = default_wire[1], default_wire[2], default_wire[3]
    result = client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
    assert (result.model, result.model_id) == (PIN, DEPLOYMENT)
    for _ in range(2):
        replies.append(httpx.Response(200, json=completion(model=PIN), headers={'x-litellm-model-id': CHAT_DEPLOYMENT}))
    with pytest.raises(ai.DeploymentRefused):
        client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')


def test_reply_model_name_must_equal_the_requested_alias_per_call(default_wire):
    client, calls, replies = default_wire[1], default_wire[2], default_wire[3]
    replies.append(httpx.Response(200, json=completion(model=PIN), headers={'x-litellm-model-id': DEPLOYMENT}))
    with pytest.raises(ai.AIUnavailable):  # asked for chat-model, got the 512k alias
        client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    assert len(calls) == 1


@pytest.mark.parametrize('chat_model', [CHAT, PIN])
def test_config_accepts_both_chat_pins_and_nothing_else(chat_model):
    settings = Settings(env='test', ai_chat_model=chat_model)
    settings._check_ai_bases()
    for bad in ('reasoning-model', 'a small local model', '', 'http://cloud.synthetic.test/model'):
        with pytest.raises(ConfigError):
            replace(settings, ai_chat_model=bad)._check_ai_bases()
    with pytest.raises(ConfigError):  # vision never follows the chat alias
        replace(settings, ai_vision_model=CHAT)._check_ai_bases()


def test_output_budget_default_is_the_gate_ceiling_for_chat_reason_and_vision(default_wire):
    client, calls = default_wire[1], default_wire[2]
    assert ai.MAX_OUTPUT_TOKENS == 32768
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], role='reason', purpose='probe', user_id='u_synthetic')
    client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
    assert [json.loads(c.content)['max_tokens'] for c in calls] == [32768, 32768, 32768]
    assert all('reasoning_effort' not in json.loads(c.content) for c in calls), 'the gate drops it'
    # an explicit limit is respected, and never exceeds the gate's ceiling
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], max_tokens=128, purpose='probe', user_id='u_synthetic')
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], max_tokens=10 ** 6, purpose='probe', user_id='u_synthetic')
    assert [json.loads(c.content)['max_tokens'] for c in calls[3:]] == [128, 32768]


def test_model_calls_get_600_seconds_and_embeddings_and_literature_stay_short(default_wire):
    client, options, replies = default_wire[1], default_wire[5], default_wire[3]
    assert ai.MODEL_TIMEOUT_S == 600.0
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], role='reason', purpose='probe', user_id='u_synthetic')
    client.vision(b'PNG', 'fixture', purpose='probe', user_id='u_synthetic')
    assert all(599.0 < o['timeout'] <= 600.0 for o in options[-3:])
    client.embed(['SYNTHETIC'], purpose='probe', user_id='u_synthetic')
    assert options[-1]['timeout'] == 30.0
    replies.append(httpx.Response(200, json={'hits': []}))
    ai.LitClient(default_wire[0]).search('synthetic', user_id='u_synthetic', purpose='probe')
    assert options[-1]['timeout'] == ai.LIT_TIMEOUT_S == 45.0


def test_a_refused_deployment_retry_shares_the_one_deadline(default_wire, monkeypatch):
    client, calls, replies, options = default_wire[1], default_wire[2], default_wire[3], default_wire[5]
    now = [1000.0]
    monkeypatch.setattr(ai.time, 'monotonic', lambda: now[0])
    class Slow(httpx.SyncByteStream):
        def __iter__(self):
            now[0] += 450.0  # the refused deployment took 450 s to answer
            yield json.dumps(completion(model=CHAT)).encode()
    replies.append(httpx.Response(200, stream=Slow(), headers={'x-litellm-model-id': small_local_model}))
    replies.append(httpx.Response(200, json=completion(model=CHAT), headers={'x-litellm-model-id': CHAT_DEPLOYMENT}))
    result = client.chat([{'role': 'user', 'content': 'SYNTHETIC'}], purpose='probe', user_id='u_synthetic')
    assert result.model_id == CHAT_DEPLOYMENT and len(calls) == 2
    assert options[-2]['timeout'] == 600.0 and options[-1]['timeout'] == 150.0


# ------------------------------------------- the parent probe follows the E17 pins
def _probe_handler(seen, *, chat_mid=CHAT_DEPLOYMENT, vision_mid=DEPLOYMENT, upstream='http://model.example.test:8004/v1'):
    """A gate double for the probe: known answers, one deployment id per kind of call."""
    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        model = body['model']
        if model == 'embedding-model':
            return httpx.Response(200, json={'model': model, 'data': [{'embedding': [0.1, 0.2]}]},
                                  headers={'x-litellm-model-id': 'synthetic-embed', 'x-litellm-model-api-base': upstream})
        vision = isinstance(body['messages'][0]['content'], list)
        text = 'red square blue circle 731' if vision else 'PUBLIC731'
        return httpx.Response(200, json=completion(model=model, choices=[{'finish_reason': 'stop', 'message': {'content': text}}]),
                              headers={'x-litellm-model-id': vision_mid if vision else chat_mid,
                                       'x-litellm-model-api-base': upstream})
    return handler


def _run_probe(settings, monkeypatch, handler):
    probe = importlib.import_module('parent_probe')
    from httpx._client import Client
    monkeypatch.setattr(ai.httpx, 'Client', Client)
    return probe.run_generated_probe(settings, credential='SYNTHETIC_NOT_A_CREDENTIAL',
                                     transport=httpx.MockTransport(handler))


def test_parent_probe_pins_are_the_products_pins():
    """The probe keeps its own copy of the pins on purpose; it must not drift from the product's."""
    from balm.core import config
    probe = importlib.import_module('parent_probe')
    assert probe.CHAT_PIN == CHAT == config.CHAT_MODEL_PINS[0] == ai.MODELS['chat'] == Settings().ai_chat_model
    assert probe.VISION_PIN == PIN == config.VISION_MODEL_PIN == ai.MODELS['vision'] == Settings().ai_vision_model
    assert probe.CHAT_PINS == config.CHAT_MODEL_PINS
    assert probe.DEPLOYMENTS == ai.DEPLOYMENT_IDS == {CHAT: CHAT_DEPLOYMENTS, PIN: DEPLOYMENTS_512K}


def test_parent_probe_follows_the_default_chat_alias_and_keeps_vision_on_the_512k_alias(default_wire, monkeypatch):
    seen = []
    result = _run_probe(default_wire[0], monkeypatch, _probe_handler(seen))
    assert result['status'] == 'PASS_GENERATED_PUBLIC_ONLY' and result['counts']['requests'] == 3
    assert result['models']['chat'] == CHAT and result['models']['vision'] == PIN
    assert (result['model_id'], result['vision_model_id']) == (CHAT_DEPLOYMENT, DEPLOYMENT)
    assert [o['model_id'] for o in result['observations']] == [CHAT_DEPLOYMENT, DEPLOYMENT, 'synthetic-embed']
    assert [b['model'] for b in seen] == [CHAT, PIN, 'embedding-model']
    # the probe asks for what the product asks for: no small output limit of its own (ERRATA E17)
    assert [b['max_tokens'] for b in seen[:2]] == [ai.MAX_OUTPUT_TOKENS, ai.MAX_OUTPUT_TOKENS]
    assert all(b['disable_fallbacks'] is True for b in seen)


def test_parent_probe_still_passes_an_older_env_file_that_pins_chat_to_the_512k_alias(wire, monkeypatch):
    seen = []
    result = _run_probe(wire[0], monkeypatch, _probe_handler(seen, chat_mid=DEPLOYMENT))
    assert result['status'] == 'PASS_GENERATED_PUBLIC_ONLY'
    assert result['models'] == {'chat': PIN, 'vision': PIN, 'embed': 'embedding-model', 'rerank_alias': 'reranking-model'}
    assert [b['model'] for b in seen] == [PIN, PIN, 'embedding-model']


@pytest.mark.parametrize('wrong', [
    dict(chat_mid=DEPLOYMENT),                  # the default chat alias answered by the 512k deployment
    dict(chat_mid=small_local_model),           # ... or by the weaker deployment behind the same alias
    dict(vision_mid=CHAT_DEPLOYMENT),           # vision answered by the chat deployment
    dict(upstream='http://unapproved.synthetic.test:8004/v1'),
    dict(upstream=''),
])
def test_parent_probe_refuses_any_other_deployment_or_host_for_either_alias(default_wire, monkeypatch, wrong):
    probe = importlib.import_module('parent_probe')
    seen = []
    with pytest.raises(probe.ProbeRefused, match='serving_attribution_mismatch'):
        _run_probe(default_wire[0], monkeypatch, _probe_handler(seen, **wrong))
    assert len(seen) <= 2, 'refused at the first mis-attributed reply'


@pytest.mark.parametrize('chat_model, vision_model, ok', [
    (CHAT, PIN, True), (PIN, PIN, True),
    (CHAT, CHAT, False),                 # vision never follows the chat alias
    ('reasoning-model', PIN, False), ('a small local model', PIN, False), ('', PIN, False), (CHAT, '', False),
])
def test_parent_preflight_accepts_the_e17_pins_and_the_older_chat_pin_only(wire, monkeypatch, chat_model, vision_model, ok):
    probe = importlib.import_module('parent_probe')
    monkeypatch.setattr(probe.platform, 'system', lambda: 'Linux')
    args = dict(root=__import__('pathlib').Path(ai.__file__).resolve().parents[2],
                base=wire[0].ai_base, approved_origin=wire[0].ai_base, key_hash='a' * 64,
                chat_model=chat_model, vision_model=vision_model, native_authorized=True)
    if ok:
        assert probe.preflight(**args) == 'gate.synthetic.test:8443'
    else:
        with pytest.raises(probe.ProbeRefused, match='model_pin_mismatch'):
            probe.preflight(**args)
    assert wire[2] == []
