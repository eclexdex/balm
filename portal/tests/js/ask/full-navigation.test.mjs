/* Full BALM navigation for the Ask lane, on the browser-strict kit DOM stub,
 * synthetic data only:
 *  1. native desk deep links ctx.open {type:'desk', id:'threads'|'constellation'}
 *     expose the trace input, never search by themselves, and reach proper map
 *     mode only after an explicit search;
 *  2. unsent Ask text survives desk side trips through the session-bound
 *     ctx.drafts Map and nowhere else (no URL, history or browser storage).
 * Run: node --test tests/js/ask/full-navigation.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

/* Traps: a draft must never reach URL, history or browser storage. */
const touched = [];
const trap = (name) => ({
  getItem() { touched.push(name); return null; },
  setItem() { touched.push(name); },
  removeItem() { touched.push(name); },
  clear() { touched.push(name); },
  pushState() { touched.push(name); },
  replaceState() { touched.push(name); },
});
const define = (key, value) => {
  try { Object.defineProperty(globalThis, key, { value, configurable: true, writable: true }); } catch { /* ignore */ }
};
define('localStorage', trap('localStorage'));
define('sessionStorage', trap('sessionStorage'));
define('history', trap('history'));
define('location', { href: '/app/ask', hash: '', assign() { touched.push('location.assign'); } });
globalThis.window = { addEventListener() {}, removeEventListener() {}, matchMedia: () => ({ matches: false }) };

installDom();
const page = (await import('../../../static/lanes/ask/page.js')).default;
const { tools, destination } = await import('../../../static/lanes/ask/desk.js');

const DRAFT_KEY = 'ask-question';

/* ---- synthetic world ---- */
const MENTION = (date, title, kind) => ({
  date, label: 'family', flags: ['possible'], kind, title,
  cut_left: false, cut_right: false, before: 'mother has ', match: 'asthma', after: ' since childhood.',
  cues: [], href: null,
});
const TRACE = {
  scanned: 3, total: 3, partial: false, limited: false,
  coverage: [{ title: 'Visits', state: 'searched', records: 3 }],
  mentions: [
    MENTION('2026-02-03', 'Dr. Sample visit', 'Visit note'),
    MENTION('2026-05-19', 'Home note', 'Atlas note'),
    MENTION('2026-08-30', 'Allergy review', 'Visit note'),
  ],
  echo: {
    groups: [{ kind: 'exact', members: [0, 2], documents: 2 }, { kind: 'single', members: [1], documents: 1 }],
    records: 3, repeated: 1, near: [{ a: 0, b: 1 }],
  },
};

function makeCtx(world = {}) {
  const w = {
    overview: { ready: true, needs: [], sources: [], threads: [], threads_next: null, examples: [], limits: { question_max: 600 } },
    screen: { emergency: null, refusal: null },
    answer: {
      turn: { id: 'a'.repeat(16), thread_id: 'b'.repeat(16), outcome: 'answered', asked_at: '2026-12-01T10:00:00+00:00', question: 'q', text: 'Synthetic answer.', sources: [], sentences: [] },
      thread_id: 'b'.repeat(16),
    },
    trace: TRACE, fail: {}, ...world,
  };
  const calls = [];
  const api = async (path, opts = {}) => {
    const key = `${opts.method || 'GET'} ${path}`;
    calls.push({ key, body: opts.body });
    if (w.fail[key]) throw w.fail[key];
    if (key === 'GET /api/ask/overview') return w.overview;
    if (key === 'POST /api/ask/screen') return w.screen;
    if (key === 'POST /api/ask/questions') return w.answer;
    if (key === 'POST /api/ask/context') return w.trace;
    if (key === 'GET /api/ask/threads') return { threads: [], count: 0 };
    throw new Error(`unexpected ${key}`);
  };
  return { ctx: { api, upload: async () => ({}), nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls, w };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const keys = (calls) => calls.map((c) => c.key);
const byText = (nodes, text) => nodes.find((n) => n.textContent === text) || null;

/* ---- 1. threads deep link ---- */
test('threads deep link: desk workspace with the trace input exposed, nothing searched until asked', async () => {
  const made = makeCtx();
  const target = new StubNode('div');
  await page.mount(target, { ...made.ctx, open: { type: 'desk', id: 'threads' } });
  assert.ok(q(target, '.bd-wrap'), 'desk chrome renders');
  assert.equal(q(target, '.bd-rail h1').textContent, 'Threads');
  const back = qa(target, 'a').find((x) => x.getAttribute('href') === '/app/ask');
  assert.ok(back, 'a way back to Ask stays visible');
  const term = q(target, '#bt-term');
  assert.ok(term, 'the matching trace input is exposed');
  assert.equal(term.getAttribute('aria-label'), 'Term to trace');
  assert.equal(term.value || '', '', 'the stub textarea starts value-less; a real one starts empty');
  assert.equal(term.focused, true, 'the trace input is ready for the person');
  assert.deepEqual(keys(made.calls), [], 'no automatic submission: opening searches nothing');
  assert.equal(q(target, '.bt-reader'), null, 'no results before an explicit search');

  term.value = 'asthma';
  q(target, '.bt-query').dispatch('submit');
  await settle();
  assert.deepEqual(keys(made.calls), ['POST /api/ask/context'], 'one search, only after the explicit submit');
  assert.deepEqual(made.calls[0].body, { term: 'asthma' });
  assert.ok(q(target, '.bt-reader'), 'the explicit search shows the timeline');
  assert.equal(q(target, '.bc-panel'), null, 'threads opens in timeline mode first');

  let modes = qa(target, '.bc-modes button');
  assert.equal(modes.length, 2);
  assert.equal(byText(modes, 'Constellation').getAttribute('aria-pressed'), 'false');
  byText(modes, 'Constellation').click();
  assert.ok(q(target, '.bc-panel'), 'the map is reachable after the search');
  assert.ok(q(target, '.bc-sky'), 'the constellation is drawn');
  modes = qa(target, '.bc-modes button');
  const pressed = modes.filter((b) => b.getAttribute('aria-pressed') === 'true');
  assert.equal(pressed.length, 1);
  assert.equal(pressed[0].textContent, 'Constellation');
  page.unmount();
});

/* ---- 2. constellation deep link ---- */
test('constellation deep link: no map before an explicit search, proper map mode after', async () => {
  const made = makeCtx();
  const target = new StubNode('div');
  await page.mount(target, { ...made.ctx, open: { type: 'desk', id: 'constellation' } });
  assert.equal(q(target, '.bd-rail h1').textContent, 'Constellation');
  assert.ok(q(target, '#bt-term'), 'the matching trace input is exposed');
  assert.deepEqual(keys(made.calls), [], 'a deep link never searches by itself');
  assert.equal(q(target, '.bc-panel'), null, 'no map mode before an explicit search');
  assert.equal(q(target, '.bc-sky'), null);

  const term = q(target, '#bt-term');
  term.value = 'asthma';
  q(target, '.bt-query').dispatch('submit');
  await settle();
  assert.deepEqual(keys(made.calls), ['POST /api/ask/context']);
  assert.ok(q(target, '.bc-panel'), 'map mode after the explicit search');
  assert.ok(q(target, '.bc-sky'));
  const pressed = qa(target, '.bc-modes button').filter((b) => b.getAttribute('aria-pressed') === 'true');
  assert.equal(pressed.length, 1);
  assert.equal(pressed[0].textContent, 'Constellation');

  byText(qa(target, '.bc-modes button'), 'Timeline').click();
  assert.ok(q(target, '.bt-reader'), 'the timeline stays reachable');
  assert.equal(q(target, '.bc-panel'), null);
  page.unmount();
});

/* ---- 3. drafts across a desk side trip ---- */
test('unsent Ask text survives a desk side trip in session drafts only', async () => {
  touched.length = 0;
  const made = makeCtx();
  const drafts = new Map();
  made.ctx.drafts = drafts;
  const home = new StubNode('div');
  await page.mount(home, made.ctx);
  const box = q(home, '.ask-q');
  box.value = 'Unsent: what do my labs say about cholesterol?';
  box.dispatch('input');
  assert.equal(drafts.get(DRAFT_KEY), box.value, 'the draft lives in the session Map');
  assert.equal(touched.length, 0, 'no URL, history or browser storage writes');
  assert.deepEqual(keys(made.calls), ['GET /api/ask/overview'], 'nothing is sent while it is only a draft');
  page.unmount();

  const trip = new StubNode('div');
  await page.mount(trip, { ...made.ctx, open: { type: 'desk', id: 'threads' } });
  assert.ok(q(trip, '#bt-term'), 'the side trip shows the trace input');
  assert.deepEqual(keys(made.calls), ['GET /api/ask/overview'], 'the side trip searches nothing');
  assert.ok(made.calls.every((c) => !JSON.stringify(c.body || {}).includes('cholesterol')),
    'the draft never rides in a request body');
  page.unmount();

  const back = new StubNode('div');
  await page.mount(back, made.ctx);
  assert.equal(q(back, '.ask-q').value, 'Unsent: what do my labs say about cholesterol?',
    'the unsent text is restored on return');
  assert.equal(touched.length, 0);
  page.unmount();
});

/* ---- 4. sending clears the draft; a failed send keeps it ---- */
test('a sent question clears the draft; a failed send keeps it', async () => {
  const made = makeCtx();
  const drafts = new Map();
  made.ctx.drafts = drafts;
  const t = new StubNode('div');
  await page.mount(t, made.ctx);
  const box = q(t, '.ask-q');
  box.value = 'When did my asthma start?';
  box.dispatch('input');
  q(t, '.ask-form').dispatch('submit');
  await settle();
  assert.equal(drafts.has(DRAFT_KEY), false, 'a sent question leaves no draft');
  assert.equal(box.value, '');

  box.value = 'And what about the follow-up?';
  box.dispatch('input');
  made.w.fail['POST /api/ask/questions'] = Object.assign(new Error('synthetic failure'), { code: 'boom', status: 500 });
  q(t, '.ask-form').dispatch('submit');
  await settle();
  assert.equal(box.value, 'And what about the follow-up?', 'a failed send keeps the text');
  assert.equal(drafts.get(DRAFT_KEY), 'And what about the follow-up?', 'and keeps the draft');
  page.unmount();
});

/* ---- 5. emptying and fresh sessions ---- */
test('an emptied box clears the draft and a fresh session starts empty', async () => {
  const made = makeCtx();
  const drafts = new Map([[DRAFT_KEY, 'Left over from before']]);
  made.ctx.drafts = drafts;
  const t = new StubNode('div');
  await page.mount(t, made.ctx);
  assert.equal(q(t, '.ask-q').value, 'Left over from before', 'a draft in the Map is restored');
  q(t, '.ask-q').value = '';
  q(t, '.ask-q').dispatch('input');
  assert.equal(drafts.has(DRAFT_KEY), false, 'emptying the box drops the draft');
  page.unmount();

  const fresh = makeCtx();
  fresh.ctx.drafts = new Map(); // the parent clears it on reload / sign-out
  const t2 = new StubNode('div');
  await page.mount(t2, fresh.ctx);
  assert.equal(q(t2, '.ask-q').value || '', '', 'a fresh session starts with an empty box');
  page.unmount();
});

/* ---- 6. examples are drafts too; destinations are allow-listed ---- */
test('an example click is remembered as a draft too', async () => {
  const made = makeCtx();
  const drafts = new Map();
  made.ctx.drafts = drafts;
  const t = new StubNode('div');
  await page.mount(t, made.ctx);
  qa(t, '.ask-example')[0].click();
  assert.ok(drafts.get(DRAFT_KEY));
  assert.equal(drafts.get(DRAFT_KEY), q(t, '.ask-q').value);
  page.unmount();
});

test('desk destinations: threads and constellation are native deep links; the switcher list is unchanged', () => {
  assert.deepEqual(tools.map((x) => x.id).sort(), ['cortex', 'guard', 'reconcile', 'rewind', 'roundtable']);
  assert.equal(destination('threads'), '/app/ask#open=desk:threads');
  assert.equal(destination('constellation'), '/app/ask#open=desk:constellation');
  assert.equal(destination('guard'), '/app/ask#open=desk:guard');
  assert.equal(destination('../bad'), null);
  assert.equal(destination('constructor'), null);
  assert.equal(destination('__proto__'), null);
});
