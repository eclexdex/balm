/* apiStream() (ERRATA E40): one JSON object per line, handed over as each arrives. */
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const { apiStream, ApiError, _resetCsrf } = await import('../../../static/kit/balm.js');
beforeEach(() => { _resetCsrf(); });

function serve(chunks, { status = 200, type = 'application/x-ndjson', json = null } = {}) {
  const sent = [];
  globalThis.location = { pathname: '/home', assign() {} };
  globalThis.fetch = async (path, init) => {
    if (path === '/api/auth/session') return { ok: true, status: 200, statusText: '', headers: { get: () => 'application/json' }, json: async () => ({ ok: true, data: { csrf: 'tok' } }) };
    sent.push({ path, init });
    const enc = new TextEncoder();
    let i = 0;
    return { ok: status < 400, status, statusText: '', headers: { get: (k) => (k === 'content-type' ? type : null) },
      json: async () => json,
      body: { getReader: () => ({ read: async () => (i < chunks.length ? { done: false, value: enc.encode(chunks[i++]) } : { done: true }) }) } };
  };
  return sent;
}

test('events arrive one by one, lines split across pieces included, and the last one is the answer', async () => {
  const sent = serve(['{"type":"step","state":"start","label":"Looking"}\n{"type":"st', 'ep","state":"done","summary":"looked"}\n',
    '{"type":"done","reply":"Hi","thread_id":"x"}\n']);
  const seen = [];
  const out = await apiStream('/api/helper/chat', { body: { a: 1 }, onEvent: (e) => seen.push(e.state) });
  assert.deepEqual(seen, ['start', 'done']);
  assert.equal(out.reply, 'Hi');
  assert.equal(sent[0].init.headers.Accept, 'application/x-ndjson');
  assert.equal(sent[0].init.headers['X-BALM-CSRF'], 'tok');
  assert.equal(sent[0].init.body, '{"a":1}');
});

test('an error line rejects with its code; a refusal before the stream is the usual ApiError', async () => {
  serve(['{"type":"error","code":"ai_unavailable","message":"down"}\n']);
  await assert.rejects(apiStream('/x', { body: {} }), (e) => e instanceof ApiError && e.code === 'ai_unavailable');
  serve([], { status: 409, type: 'application/json', json: { ok: false, error: { code: 'consent_required', message: 'ai_processing' } } });
  await assert.rejects(apiStream('/x', { body: {} }), (e) => e instanceof ApiError && e.code === 'consent_required' && e.status === 409);
});

test('a stream that stops before its answer is said to be cut off; an all-at-once answer still works', async () => {
  serve(['{"type":"step","state":"start"}\n']);
  await assert.rejects(apiStream('/x', { body: {} }), (e) => e.code === 'network');
  serve([], { type: 'application/json', json: { ok: true, data: { reply: 'whole' } } });
  assert.equal((await apiStream('/x', { body: {} })).reply, 'whole');
});
