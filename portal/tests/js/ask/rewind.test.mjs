// Rewind desk panel: mounts, renders, posts per contract, cleans up.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';
import { h } from '../../../static/kit/balm.js';
import { mount } from '../../../static/lanes/ask/rewind.js';

installDom();

const VIEW = {
  ok: true, op: 'view', today: '2026-12-12', rev: 'r1',
  snapshots: [
    { id: 's1', captured_at: '2026-01-05T12:00:00+00:00', records: 2, earliest_event_date: '2024-03-01' },
    { id: 's2', captured_at: '2026-02-02T09:00:00+00:00', records: 3, earliest_event_date: '2024-03-01' },
  ],
  limits: { max_snapshots: 24, question_ttl_seconds: 900 },
  limitations: ['no resurrection'],
};

async function open(api) {
  const host = h('main', null);
  document.body.appendChild(host);
  const ctrl = new AbortController();
  const cleanup = mount(host, { api, h, signal: ctrl.signal });
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  return { host, cleanup, ctrl };
}

test('mount returns cleanup synchronously and renders snapshots', async () => {
  const calls = [];
  const api = async (p, opts) => { calls.push([p, opts.body.op]); return VIEW; };
  const { host, cleanup } = await open(api);
  assert.equal(typeof cleanup, 'function');
  const h2 = host.querySelector('h2');
  assert.ok(h2 && h2.textContent.includes('Rewind'));
  assert.equal(host.querySelectorAll('.rewind-snap').length, 2);
  const slider=host.querySelector('.rewind-slider');
  assert.ok(slider && slider.getAttribute('type')==='range');
  slider.value='0';slider.dispatch('input');
  assert.equal(host.querySelector('.rewind-date').value,'2026-01-05');
  assert.ok(host.textContent.includes('2026-01-05T12:00:00'));
  assert.deepEqual(calls, [['/api/ask/desk/rewind', 'view']]);
  cleanup();
  assert.equal(host.firstChild, null);
});

test('cleanup aborts in-flight fetches', async () => {
  let captured = null;
  const api = async (p, opts) => {
    captured = opts.signal;
    return new Promise(() => {}); // never settles
  };
  const { host, cleanup } = await open(api);
  assert.ok(captured && captured.aborted === false);
  cleanup();
  assert.equal(captured.aborted, true);
  assert.equal(host.firstChild, null);
});

test('capture posts op+rev; purge needs two taps then confirms', async () => {
  const bodies = [];
  const api = async (p, opts) => {
    bodies.push(opts.body);
    if (opts.body.op === 'purge') return { ok: true };
    return VIEW;
  };
  const { host, cleanup } = await open(api);
  const btns = host.querySelectorAll('button');
  const cap = [...btns].find((b) => b.textContent.includes('Seal'));
  cap.click();
  assert.ok([...btns].find(b => b.textContent.includes('Ask what')).disabled);
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const captureBody = bodies.find((b) => b.op === 'capture');
  assert.ok(captureBody && captureBody.rev === 'r1');
  const purge = [...btns].find((b) => b.textContent.includes('Clear'));
  purge.click();                       // arms only
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(!bodies.some((b) => b.op === 'purge'));
  purge.click();                       // confirms
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const purgeBody = bodies.find((b) => b.op === 'purge');
  assert.ok(purgeBody && purgeBody.confirm === true);
  cleanup();
});

test('historical ask renders why+link and hides nothing raw', async () => {
  const api = async (p, opts) => (opts.body.op === 'ask'
    ? {
      ok: true, op: 'ask', as_of: '2025-06-01T23:59:59+00:00',
      not_yet_known: 1, hidden_unavailable: 0, undated_excluded: 0,
      expires_in_seconds: 900,
      sources: [{ key: 'S1', ref: 'visit:v:1', kind: 'Visit', title: 'Visit note',
        date: '2024-03-01', href: '/app/visit', ai: false,
        why: 'first known to BALM 2026-01-05', excerpt: 'chest pain at rest' }],
    }
    : VIEW);
  const { host, cleanup } = await open(api);
  const q = host.querySelector('.rewind-q');
  q.value = 'chest pain';
  const askBtn = [...host.querySelectorAll('button')].find((b) => b.textContent.includes('Ask what'));
  askBtn.click();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const src = host.querySelector('.rewind-src');
  assert.ok(src);
  const link = src.querySelector('a');
  assert.equal(link.getAttribute('href'), '/app/visit');
  assert.ok(src.textContent.includes('first known to BALM'));
  cleanup();
});

test('api failure shows a visible message, never a crash', async () => {
  const api = async () => { throw new Error('offline'); };
  const { host, cleanup } = await open(api);
  assert.ok(host.querySelector('.rewind-status').textContent.includes('not be reached'));
  cleanup();
});
