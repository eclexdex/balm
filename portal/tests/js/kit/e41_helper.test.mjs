/* The kit, fix round E41 (bug hunt of 24 November 2026): a stream reset after its
 * answer, and partial dates. Invented data only. */
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

// West of UTC, where a date parsed as UTC midnight used to show the day before.
process.env.TZ = 'America/New_York';
const { apiStream, fmtDate, _resetCsrf } = await import('../../../static/kit/balm.js');
beforeEach(() => { _resetCsrf(); });

function serve(chunks, { resetAfter = Infinity } = {}) {
  globalThis.location = { pathname: '/home', assign() {} };
  globalThis.fetch = async (path) => {
    if (path === '/api/auth/session') return { ok: true, status: 200, statusText: '', headers: { get: () => 'application/json' }, json: async () => ({ ok: true, data: { csrf: 'tok' } }) };
    const enc = new TextEncoder();
    let i = 0;
    return { ok: true, status: 200, statusText: '', headers: { get: (k) => (k === 'content-type' ? 'application/x-ndjson' : null) },
      body: { getReader: () => ({ read: async () => {
        if (i >= resetAfter) throw new TypeError('network connection was lost');
        return i < chunks.length ? { done: false, value: enc.encode(chunks[i++]) } : { done: true };
      } }) } };
  };
}

test('a connection reset after the complete answer line keeps the answer', async () => {
  serve(['{"type":"step","state":"start"}\n', '{"type":"done","reply":"Here it is.","thread_id":"t1"}\n'], { resetAfter: 2 });
  const out = await apiStream('/api/helper/chat', { body: {} });
  assert.equal(out.reply, 'Here it is.');
  assert.equal(out.thread_id, 't1');
});

test('a reset before the answer line is still said to be cut off', async () => {
  serve(['{"type":"step","state":"start"}\n', '{"type":"done","rep'], { resetAfter: 2 });
  await assert.rejects(apiStream('/api/helper/chat', { body: {} }), (e) => e.code === 'network' && /cut off/.test(e.message));
});

test('a year or a year and month is shown as just that, never the day, month or year before', () => {
  assert.equal(fmtDate('2026'), '2026');
  assert.equal(fmtDate('2026-05'), 'May 2026');
  assert.equal(fmtDate('2019-03'), 'Mar 2019');
  assert.equal(fmtDate('2026-05-01'), 'May 1, 2026');
  assert.equal(fmtDate('2026-13'), '—');
  assert.match(fmtDate('2026-05-01T00:00:00Z'), /Apr 30, 2026/, 'a time is still shown in the person\'s zone');
});
