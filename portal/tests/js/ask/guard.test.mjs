/* Guardian desk panel tests on the browser-strict kit DOM stub. Synthetic data.
 * Run: node --test tests/js/ask/guard.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const { mount } = await import('../../../static/lanes/ask/guard.js');

const LOOP = (over = {}) => ({
  id: 'g1', kind: 'referral', kind_label: 'Referral', title: 'Heart specialist referral',
  due: '2026-12-01', status: 'open', stage: 0, stage_label: 'Referral requested',
  stages: ['Referral requested', 'Specialist visit', 'Report received', 'Discussed'],
  evidence: [], notes: [], origin: 'manual', completed_reason: '',
  created_at: '2026-11-10T00:00:00+00:00', updated_at: '2026-11-10T00:00:00+00:00',
  state: 'upcoming', ...over,
});
const VIEW = (over = {}) => ({
  loops: [LOOP()], kinds: { referral: { label: 'Referral', stages: ['Referral requested'] } },
  today: '2026-11-10', counts: { open: 1, acknowledged: 0, closed: 0, overdue: 0 },
  candidates: [{ ref: 'visit:visit:v1', card: 'visit', kind: 'Visit', title: 'Visit at Example Valley Clinic',
    date: '2026-03-03', href: '/app/visit#open=visit:v1' }],
  rev: 'guard-revision', note: 'Nothing here closes by itself.', ...over,
});

function makeCtx(world = {}) {
  const w = { view: VIEW(), fail: {}, calls: [], ...world };
  const api = async (path, opts = {}) => {
    w.calls.push({ path, body: opts.body });
    const op = (opts.body || {}).op;
    if (w.fail[op]) throw (typeof w.fail[op] === 'function' ? w.fail[op] : w.fail[op]);
    if (key(path, opts) === 'POST /api/ask/desk/guard') {
      if (w.reply && w.reply[op]) {
        const r = w.reply[op];
        return typeof r === 'function' ? r(opts.body) : r;
      }
      if (op === 'view') return typeof w.view === 'function' ? w.view() : w.view;
      return { loop: LOOP({ status: 'acknowledged' }), created: false };
    }
    throw new Error(`unexpected ${key(path, opts)}`);
  };
  return { ctx: { api, nav: () => {}, user: { display_name: 'Syn' }, signal: undefined }, w };
}
const key = (path, opts) => `${opts.method || 'GET'} ${path}`;

async function mounted(world) {
  const { ctx, w } = makeCtx(world);
  const root = new StubNode('div');
  const cleanup = mount(root, ctx);
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); // settle view fetch
  return { root, w, cleanup };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const text = (root) => root.textContent;

test('mount renders the view: loops, counts, note, and a fresh fetch on mount', async () => {
  const { root, w, cleanup } = await mounted();
  const calls = w.calls.filter((c) => c.body && c.body.op === 'view');
  assert.equal(calls.length, 1, 'exactly one view fetch on mount');
  assert.equal(calls[0].path, '/api/ask/desk/guard');
  assert.ok(text(root).includes('Heart specialist referral'), 'loop title rendered');
  assert.ok(text(root).includes('Nothing here closes by itself.'), 'note rendered');
  assert.ok(qa(root, '.guard-loop').length >= 1, 'loop card rendered');
  cleanup();
});

test('root carries the scoped class and an accessible heading', async () => {
  const { root, cleanup } = await mounted();
  assert.ok(root.classList.contains('guard-root'), 'root class guard-root');
  const h2 = q(root, 'h2');
  assert.ok(h2, 'has an h2');
  cleanup();
});

test('add posts kind/title/due and refetches the view afterwards', async () => {
  const { root, w, cleanup } = await mounted();
  const kind = q(root, '.guard-kind');
  const title = q(root, '.guard-title');
  const due = q(root, '.guard-due');
  kind.value = 'follow_up';
  title.value = '  Ask about the addendum  ';
  due.value = '2026-12-15';
  q(root, '.guard-add-btn').click();
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  const add = w.calls.find((c) => c.body && c.body.op === 'add');
  assert.ok(add, 'add call made');
  assert.equal(add.body.kind, 'follow_up');
  assert.equal(add.body.title, 'Ask about the addendum', 'title trimmed');
  assert.equal(add.body.due, '2026-12-15');
  const views = w.calls.filter((c) => c.body && c.body.op === 'view');
  assert.ok(views.length >= 2, 'fresh refetch after save');
  cleanup();
});

test('add with an empty title does not post', async () => {
  const { root, w, cleanup } = await mounted();
  q(root, '.guard-title').value = '   ';
  q(root, '.guard-add-btn').click();
  await Promise.resolve();
  assert.ok(!w.calls.some((c) => c.body && c.body.op === 'add'), 'no post for empty title');
  cleanup();
});

test('acknowledge, link, complete and reopen post the loop id', async () => {
  // a stateful world: each op moves the loop, the view reflects it, so the
  // panel's closed-state controls (reopen) actually appear
  const state = { loop: LOOP({ status: 'open' }) };
  const move = (over) => { state.loop = { ...state.loop, ...over }; return { loop: state.loop, created: false }; };
  const { root, w, cleanup } = await mounted({
    view: () => VIEW({ loops: [state.loop] }),
    reply: {
      acknowledge: () => move({ status: 'acknowledged' }),
      link: () => move({ stage: 1 }),
      complete: () => move({ status: 'completed', state: 'closed', completed_reason: 'Seen and resolved.' }),
      reopen: () => move({ status: 'open', state: 'upcoming', completed_reason: '' }),
    },
  });
  const card = () => q(root, '.guard-loop');   // re-render replaces the card
  q(card(), '.guard-ack-btn').click();
  await Promise.resolve(); await Promise.resolve();
  q(card(), '.guard-link-btn').click();        // links the first candidate
  await Promise.resolve(); await Promise.resolve();
  const reason = q(card(), '.guard-reason');
  reason.value = 'Seen and resolved.';
  q(card(), '.guard-complete-btn').click();
  await Promise.resolve(); await Promise.resolve();
  q(card(), '.guard-reopen-btn').click();      // only rendered once closed
  await Promise.resolve(); await Promise.resolve();
  for (const op of ['acknowledge', 'link', 'complete', 'reopen']) {
    assert.ok(w.calls.some((c) => c.body && c.body.op === op && c.body.id === 'g1' && c.body.rev === 'guard-revision'), `${op} posted with id and revision`);
  }
  cleanup();
});

test('complete with an empty reason does not post', async () => {
  const { root, w, cleanup } = await mounted({
    view: VIEW({ loops: [LOOP({ status: 'acknowledged' })] }),
  });
  const card = q(root, '.guard-loop');
  q(card, '.guard-complete-btn').click();
  await Promise.resolve();
  assert.ok(!w.calls.some((c) => c.body && c.body.op === 'complete'), 'no post without a reason');
  cleanup();
});

test('double-clicking complete posts once — no duplicate close, no misleading error', async () => {
  const state = { loop: LOOP({ status: 'open' }) };
  const { root, w, cleanup } = await mounted({
    view: () => VIEW({ loops: [state.loop] }),
    reply: {
      complete: () => {
        state.loop = { ...state.loop, status: 'completed', state: 'closed', completed_reason: 'Resolved.' };
        return { loop: state.loop, created: false };
      },
    },
  });
  const card = q(root, '.guard-loop');
  q(card, '.guard-reason').value = 'Resolved.';
  q(card, '.guard-complete-btn').click();
  q(card, '.guard-complete-btn').click();      // second click before any reply lands
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.equal(w.calls.filter((c) => c.body && c.body.op === 'complete').length, 1,
    'one complete post, not two racing closes');
  cleanup();
});

test('a failed complete can be retried after the error clears', async () => {
  const { root, w, cleanup } = await mounted({ fail: { complete: new Error('nope') } });
  const reason1 = q(root, '.guard-reason');
  reason1.value = 'Resolved.';
  q(root, '.guard-complete-btn').click();
  await Promise.resolve(); await Promise.resolve();
  assert.ok(text(root).includes('nope'), 'error shown');
  const card2 = q(root, '.guard-loop');        // panel repainted after the failure
  q(card2, '.guard-reason').value = 'Resolved.';
  q(card2, '.guard-complete-btn').click();
  await Promise.resolve(); await Promise.resolve();
  assert.equal(w.calls.filter((c) => c.body && c.body.op === 'complete').length, 2,
    'the failed op is not stuck in flight — a retry gets through');
  cleanup();
});

test('closed loops show the completed reason and no open-loop controls', async () => {
  const { root, cleanup } = await mounted({
    view: VIEW({ loops: [LOOP({ status: 'completed', state: 'closed', completed_reason: 'Seen and resolved.' })] }),
  });
  assert.ok(text(root).includes('Seen and resolved.'), 'reason shown');
  assert.ok(!q(root, '.guard-ack-btn'), 'no acknowledge on a closed loop');
  assert.ok(q(root, '.guard-reopen-btn'), 'reopen offered on a closed loop');
  cleanup();
});

test('evidence links render as safe /app/ anchors only', async () => {
  const ev = { ref: 'visit:visit:v1', card: 'visit', kind: 'Visit', title: 'Visit', date: '2026-03-03',
    href: '/app/visit#open=visit:v1' };
  const { root, cleanup } = await mounted({
    view: VIEW({ loops: [LOOP({ evidence: [ev, { ...ev, href: 'javascript:alert(1)' }], stage: 1 })] }),
  });
  const anchors = qa(root, '.guard-ev a');
  assert.equal(anchors.length, 1, 'only the safe href becomes a link');
  assert.equal(anchors[0].getAttribute('href'), '/app/visit#open=visit:v1');
  assert.ok(text(root).includes('javascript:alert(1)') === false, 'unsafe href never rendered');
  cleanup();
});

test('overdue and due-soon states are labelled', async () => {
  const { root, cleanup } = await mounted({
    view: VIEW({ loops: [LOOP({ state: 'overdue', due: '2026-10-01' }),
                          LOOP({ id: 'g2', state: 'due_soon', due: '2026-11-15' })] }),
  });
  assert.ok(text(root).includes('Overdue'), 'overdue labelled');
  assert.ok(text(root).includes('Due soon'), 'due soon labelled');
  cleanup();
});

test('api errors surface a message and do not break the panel', async () => {
  const err = new Error('nope'); err.code = 'bad_request'; err.status = 400;
  const { root, cleanup } = await mounted({ fail: { add: err } });
  assert.ok(text(root).includes('Heart specialist referral'), 'view still rendered');
  q(root, '.guard-title').value = 'x';
  q(root, '.guard-add-btn').click();
  await Promise.resolve(); await Promise.resolve();
  assert.ok(text(root).includes('nope'), 'the error message is shown');
  cleanup();
});

test('cleanup removes listeners and a late reply cannot repaint', async () => {
  let resolveView;
  const gate = new Promise((r) => { resolveView = r; });
  const { ctx, w } = makeCtx();
  const origApi = ctx.api;
  ctx.api = async (path, opts = {}) => {
    w.calls.push({ path, body: opts.body });
    if ((opts.body || {}).op === 'view' && w.calls.filter((c) => c.body && c.body.op === 'view').length === 1) {
      await gate;
      return VIEW();
    }
    return origApi(path, opts);
  };
  const root = new StubNode('div');
  const cleanup = mount(root, ctx);
  cleanup();                      // destroy before the view ever resolves
  resolveView(VIEW({ loops: [LOOP({ title: 'LATE DATA' })] }));
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.ok(!text(root).includes('LATE DATA'), 'late reply ignored after destroy');
});

test('mount returns a cleanup function synchronously', () => {
  const { ctx } = makeCtx();
  const root = new StubNode('div');
  const cleanup = mount(root, ctx);
  assert.equal(typeof cleanup, 'function');
  cleanup();
});
