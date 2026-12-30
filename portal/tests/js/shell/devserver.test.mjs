/* Dev preview server smoke test: serves static/ and the mock APIs on 127.0.0.1:18802. */
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { startServer } from './devserver.mjs';

let server;
test('devserver starts on 127.0.0.1:18802', async () => {
  server = await startServer();
  const a = server.address();
  assert.equal(a.address, '127.0.0.1');
  assert.equal(a.port, 18802);
});

test('serves app.html at /home and login.html at /login (no inline script/style)', async () => {
  const home = await fetch('http://127.0.0.1:18802/home');
  assert.equal(home.status, 200);
  assert.ok((await home.text()).includes('/static/shell/app.js'));
  const login = await fetch('http://127.0.0.1:18802/login');
  assert.ok((await login.text()).includes('/static/shell/login.js'));
});

test('serves the kit files', async () => {
  for (const p of ['/static/kit/balm.css', '/static/kit/balm.js', '/static/kit/icons.svg']) {
    const r = await fetch(`http://127.0.0.1:18802${p}`);
    assert.equal(r.status, 200, p);
  }
});

test('mock home cards include an unavailable and a stale tile', async () => {
  const r = await fetch('http://127.0.0.1:18802/api/home/cards');
  const body = await r.json();
  assert.equal(body.ok, true);
  const kinds = body.data.cards.map((c) => c.kind);
  assert.deepEqual(kinds.slice(0, 6), ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account']);
  assert.ok(body.data.cards.some((c) => c.error === 'unavailable'));
  assert.ok(body.data.cards.some((c) => c.stale === true));
});

test('mock catalog uses the canonical offered kind-string contract', async () => {
  const r = await fetch('http://127.0.0.1:18802/api/home/catalog');
  assert.equal(r.status, 200);
  const body = await r.json();
  assert.equal(body.ok, true);
  assert.deepEqual(body.data, { offered: ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account'] });
});

test('mock login -> totp -> session flow works', async () => {
  const l = await fetch('http://127.0.0.1:18802/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: 'ava@example.test', password: 'synthetic-pass-1' }) });
  const lb = await l.json();
  assert.equal(lb.data.step, 'totp');
  const t = await fetch('http://127.0.0.1:18802/api/auth/totp', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ challenge: lb.data.challenge, code: '123456' }) });
  const tb = await t.json();
  assert.equal(tb.ok, true);
  const s = await fetch('http://127.0.0.1:18802/api/auth/session');
  const sb = await s.json();
  assert.equal(sb.data.user.email, 'ava.synthetic@example.test');
});

test('mock layout PUT round-trips and enforces the 12 cap', async () => {
  const okPut = await fetch('http://127.0.0.1:18802/api/home/layout', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kinds: ['labs', 'imaging'] }) });
  const okBody = await okPut.json();
  assert.equal(okPut.status, 200);
  assert.deepEqual(okBody.data.kinds, ['labs', 'imaging']);
  const cards = await (await fetch('http://127.0.0.1:18802/api/home/cards')).json();
  assert.deepEqual(cards.data.cards.map((c) => c.kind), ['labs', 'imaging']);
  const tooMany = Array.from({ length: 13 }, (_, i) => `k${i}`);
  const bad = await fetch('http://127.0.0.1:18802/api/home/layout', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kinds: tooMany }) });
  assert.equal(bad.status, 400);
  const badBody = await bad.json();
  assert.equal(badBody.error.code, 'bad_request');
});

test('unknown page -> 404 envelope', async () => {
  const r = await fetch('http://127.0.0.1:18802/nope');
  const b = await r.json();
  assert.equal(r.status, 404);
  assert.equal(b.error.code, 'not_found');
});

after(() => new Promise((res) => {
  if (!server) return res();
  if (typeof server.closeIdleConnections === 'function') server.closeIdleConnections();
  server.close(() => res());
  setTimeout(() => { try { server.closeAllConnections?.(); } catch {} res(); }, 2000).unref?.();
}));
