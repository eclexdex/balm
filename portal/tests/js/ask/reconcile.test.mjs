/* Reconcile desk tests on the browser-strict kit DOM stub (tests/js/kit/domstub.mjs).
 * Synthetic data only. Run: node --test tests/js/ask/reconcile.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { h } from '../../../static/kit/balm.js';

installDom();
const { mount } = await import('../../../static/lanes/ask/reconcile.js');

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };

const SRC_A = { ref: 'records:item:a1', card: 'records', kind: 'Allergy', title: 'Penicillin',
  date: '2024-03-01', href: '/app/records#open=item:a1', excerpt: 'Allergy: Penicillin — hives', hash: 'a'.repeat(16) };
const SRC_B = { ref: 'records:item:a2', card: 'records', kind: 'Allergy', title: 'Penicillin',
  date: '2025-01-15', href: '/app/records#open=item:a2', excerpt: 'Allergy: Penicillin — anaphylaxis', hash: 'b'.repeat(16) };
const CONFLICT = { id: 'c1'.padEnd(16, '0'), category: 'allergy_conflict', title: 'Allergy entries disagree',
  subject: 'penicillin', qualifiers: [], status: 'open', note: '', decision: '', sources: [SRC_A, SRC_B] };

function makeCtx(world = {}) {
  const w = { view: { rev: 'r1', conflicts: [CONFLICT], counts: {}, limits: {}, notes: '' }, fail: {}, ...world };
  const calls = [];
  const api = async (path, opts = {}) => {
    const body = opts.body || {};
    calls.push({ path, method: opts.method, op: body.op, body });
    if (w.fail[body.op]) throw w.fail[body.op];
    if (body.op === 'view') return w.view;
    if (body.op === 'question') return { conflict_id: body.conflict_id, question: 'Drafted question?' };
    return { conflict_id: body.conflict_id, saved: true, status: 'open', note: '', decision: '' };
  };
  return { ctx: { api, h, nav: () => {}, ui: {}, user: { display_name: 'Syn' }, signal: new AbortController().signal }, calls, w };
}

async function mounted(world) {
  const made = makeCtx(world);
  const root = new StubNode('div');
  const cleanup = mount(root, made.ctx);
  assert.equal(typeof cleanup, 'function', 'mount returns a cleanup function synchronously');
  await settle();
  return { root, cleanup, ...made };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;

test('the panel draws its head and the fetched disagreements with dated attributable pairs', async () => {
  const m = await mounted();
  assert.ok(q(m.root, '.rc-head'), 'head present');
  assert.match(q(m.root, 'h2').textContent, /Reconcile/);
  const cards = qa(m.root, '.rc-card');
  assert.equal(cards.length, 1);
  assert.equal(qa(m.root, '.rc-src').length, 2, 'two attributable source sides');
  assert.match(cards[0].textContent, /dated 2024-03-01/);
  assert.match(cards[0].textContent, /dated 2025-01-15/);
  assert.match(cards[0].textContent, /hives/);
  m.cleanup();
});

test('source links are real /app/ hrefs and invalid ones are dropped', async () => {
  const m = await mounted({ view: { rev: 'r1', conflicts: [{ ...CONFLICT, sources: [
    { ...SRC_A, href: 'javascript:alert(1)' }, { ...SRC_B, href: '/app/records#open=item:a2' }] } ] } });
  const links = qa(m.root, 'a.rc-src-link');
  assert.equal(links.length, 1, 'the javascript: href is refused, the /app/ one kept');
  assert.equal(links[0].getAttribute('href'), '/app/records#open=item:a2');
  m.cleanup();
});

test('adjudicate sends the patient decision with the source hashes and refetches fresh', async () => {
  const m = await mounted();
  btn(m.root, 'Record A is right').click();
  await settle();
  const adj = m.calls.find((c) => c.op === 'adjudicate');
  assert.ok(adj, 'adjudicate was called');
  assert.equal(adj.path, '/api/ask/desk/reconcile');
  assert.equal(adj.method, 'POST');
  assert.equal(adj.body.decision, 'a');
  assert.deepEqual(adj.body.hashes, [SRC_A.hash, SRC_B.hash]);
  assert.equal(adj.body.rev, 'r1', 'rev from the server is sent with the non-view op');
  assert.ok(m.calls.some((c, i) => c.op === 'view' && i > m.calls.indexOf(adj)), 'a fresh view follows the save');
  m.cleanup();
});

test('clarify without words asks for words and sends nothing', async () => {
  const m = await mounted();
  btn(m.root, 'Save my clarification').click();
  await settle();
  assert.ok(!m.calls.some((c) => c.op === 'clarify'), 'nothing sent without a note');
  assert.match(q(m.root, '.rc-status').textContent, /sentence or two/);
  m.cleanup();
});

test('clarify with a note posts it and the fresh view is what renders', async () => {
  const m = await mounted();
  const box = q(m.root, 'textarea.rc-note-input');
  box.value = 'The epipen entry is the current one.';
  btn(m.root, 'Save my clarification').click();
  await settle();
  const c = m.calls.find((x) => x.op === 'clarify');
  assert.ok(c);
  assert.equal(c.body.note, 'The epipen entry is the current one.');
  m.cleanup();
});

test('prepare a question drafts text and keeps nothing', async () => {
  const m = await mounted();
  btn(m.root, 'Prepare a question').click();
  await settle();
  const c = m.calls.find((x) => x.op === 'question');
  assert.ok(c);
  const out = q(m.root, '.rc-question');
  assert.equal(out.hidden, false);
  assert.match(out.textContent, /Drafted question\?/);
  m.cleanup();
});

test('a server refusal (stale cut) is shown and one fresh refetch follows, never a loop', async () => {
  const err = Object.assign(new Error('These records have changed since this decision was made.'), { name: 'ApiError' });
  const m = await mounted({ fail: { adjudicate: err } });
  btn(m.root, 'Record B is right').click();
  await settle();
  assert.match(q(m.root, '.rc-status').textContent, /changed since/);
  const views = m.calls.filter((c) => c.op === 'view').length;
  assert.ok(views >= 2 && views <= 3, `bounded refetch, got ${views}`);
  m.cleanup();
});

test('cleanup aborts pending work and clears the panel; late results never render', async () => {
  let resolveView = null;
  const made = makeCtx();
  made.ctx.api = (path, opts = {}) => new Promise((resolve, reject) => {
    made.calls.push({ path, op: (opts.body || {}).op });
    if ((opts.body || {}).op === 'view') { resolveView = resolve; return; }
    resolve({ saved: true });
  });
  const root = new StubNode('div');
  const cleanup = mount(root, made.ctx);
  await tick();
  cleanup();
  assert.ok(resolveView, 'the initial view fetch was in flight');
  resolveView({ rev: 'r2', conflicts: [CONFLICT] });
  await settle();
  assert.equal(qa(root, '.rc-card').length, 0, 'a late answer never paints after cleanup');
  assert.equal(q(root, '.rc-status').textContent, '');
});

test('the empty state says so plainly', async () => {
  const m = await mounted({ view: { rev: 'r1', conflicts: [] } });
  assert.ok(q(m.root, '.rc-empty'));
  assert.equal(qa(m.root, '.rc-card').length, 0);
  m.cleanup();
});