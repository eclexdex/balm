/* Atlas deep-link tests (FULL BALM ENHANCED): "#open=atlas:<mode>" must open
 * the real control for every projection — the eight modes plus Echo and
 * semantic Meaning — through the shared native handlers (switchMode/trace/
 * meaningPanel). Opening a control never submits, uploads, indexes, searches
 * or calls AI on its own. Synthetic rows only; no service, no real data. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

const doc = installDom();
/* Mirror the browser: isConnected is true only under the mounted root, and
 * fresh input/textarea elements carry value ''. */
let mountedRoot = null;
Object.defineProperty(StubNode.prototype, 'isConnected', {
  configurable: true,
  get() { return !!mountedRoot && mountedRoot.contains(this); },
});
const rawCreate = doc.createElement.bind(doc);
doc.createElement = (tag) => {
  const node = rawCreate(tag);
  if (tag === 'input' || tag === 'textarea') node.value = '';
  return node;
};

const { mountAtlas } = await import('../../../static/lanes/records/atlas.js');

const baseRow = (id, title, over = {}) => ({
  id, title, kind: 'pdf', category: 'Labs', categoryOrigin: 'auto',
  date: '2025-01-02', received: '2025-01-03', tags: ['ankle'],
  collections: ['Claims'], note: 'plain synthetic note', favorite: false,
  review: false, links: [], pos: null, source: true, sourceLinks: [], ...over,
});
const ROWS = [
  baseRow('a', 'Alpha'),
  baseRow('b', 'Beta', { pos: [10, 20], note: 'see [[Alpha]]' }),
];

function makeCtx(open) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    if (path === '/api/records/atlas' && !opts.method) {
      return { rows: ROWS, saved: [], rev: '9' };
    }
    if (path === '/api/records/atlas/semantic' && opts.body?.op === 'status') {
      return { indexed: 2, pending: 0, total: 2, mode: 'reranked', hits: [] };
    }
    const err = new Error('unexpected call ' + (opts.method || 'GET') + ' ' + path);
    err.code = 'network';
    throw err;
  };
  return { api, demo: false, open, calls };
}

async function open(link, over = {}) {
  const target = doc.createElement('div');
  mountedRoot = target;
  const ctx = makeCtx(link);
  const page = mountAtlas(target, { ...ctx, ...over });
  await page.ready;
  return { target, ctx, page };
}

const stage = (t) => t.querySelector('.ax-stage');
const dialog = (t) => t.querySelector('dialog.ax-dialog');
const side = (t) => t.querySelector('.ax-side');
const buttonWith = (root, label) =>
  root ? root.querySelectorAll('button').find((b) => b.textContent.includes(label)) || null : null;
const modeButtons = (t) => t.querySelectorAll('button.ax-mode');

const MODES = [
  ['list', 'List'], ['cards', 'Cards'], ['graph', 'Graph'], ['3d', '3D'],
  ['river', 'River'], ['calendar', 'Calendar'], ['chord', 'Chord'],
  ['canvas', 'Canvas'],
];

/* ------------------------------------------------------ projection links */
for (const [link, mode] of MODES) {
  test(`atlas:${link} opens the ${mode} projection via the shared handler`, async () => {
    const { target, ctx } = await open({ type: 'atlas', id: link });
    assert.equal(stage(target).getAttribute('data-view'), mode.toLowerCase(),
      `stage should render ${mode}`);
    const pressed = modeButtons(target).find((b) => b.textContent.trim() === mode);
    assert.ok(pressed, `${mode} mode button exists`);
    assert.equal(pressed.getAttribute('aria-pressed'), 'true');
    assert.ok(!dialog(target), 'no modal for plain projections');
    assert.deepEqual(ctx.calls.map((c) => c.path), ['/api/records/atlas'],
      'deep link alone fetches nothing beyond the library');
  });
}

test('atlas:vault opens Atlas with the library shelves visible', async () => {
  const { target, ctx } = await open({ type: 'atlas', id: 'vault' });
  assert.equal(side(target).getAttribute('data-open'), 'true');
  assert.equal(stage(target).getAttribute('data-view'), 'list');
  assert.ok(buttonWith(side(target), 'Claims'), 'collection shelf shown');
  assert.ok(!dialog(target));
  assert.deepEqual(ctx.calls.map((c) => c.path), ['/api/records/atlas']);
});

test('deep links are case-insensitive and ignore surrounding space', async () => {
  const { target } = await open({ type: 'atlas', id: ' Graph ' });
  assert.equal(stage(target).getAttribute('data-view'), 'graph');
});

/* ------------------------------------------------------------ Echo + Meaning */
test('atlas:echo opens the Trace control without submitting anything', async () => {
  const { target, ctx } = await open({ type: 'atlas', id: 'echo' });
  const d = dialog(target);
  assert.ok(d, 'trace dialog is open');
  assert.equal(d.open, true);
  assert.ok(buttonWith(d, 'Trace wording'), 'the real submit control is present, untouched');
  const term = d.querySelectorAll('input')
    .find((i) => i.getAttribute('aria-label') === 'Trace term');
  assert.ok(term, 'the term field is present, empty and unfired');
  assert.equal(term.value, '');
  assert.deepEqual(ctx.calls.map((c) => c.path), ['/api/records/atlas'],
    'no /api/ask/context dispatch on open');
});

test('atlas:meaning opens Search by meaning without searching, indexing or AI', async () => {
  const { target, ctx } = await open({ type: 'atlas', id: 'meaning' });
  const d = dialog(target);
  assert.ok(d, 'meaning dialog is open');
  assert.ok(buttonWith(d, 'Find matches'), 'the real submit control is present, untouched');
  assert.ok(buttonWith(d, 'index'), 'index control offered, not pressed');
  const ops = ctx.calls.filter((c) => c.path === '/api/records/atlas/semantic')
    .map((c) => c.body.op);
  assert.deepEqual([...new Set(ops)], ['status'],
    'only the read-only status probe runs; no search/index/clear/related');
  assert.deepEqual(ctx.calls.filter((c) => !['/api/records/atlas', '/api/records/atlas/semantic'].includes(c.path)), [],
    'no other endpoints touched');
});

/* ----------------------------------------------------------- safety nets */
test('an unknown atlas id falls back to the plain library, not a modal', async () => {
  const { target, ctx } = await open({ type: 'atlas', id: 'not-a-view' });
  assert.ok(!dialog(target));
  assert.equal(stage(target).getAttribute('data-view'), 'list');
  assert.equal(side(target).getAttribute('data-open'), 'false');
  assert.deepEqual(ctx.calls.map((c) => c.path), ['/api/records/atlas']);
});

test('opening Atlas without a deep link keeps the original landing', async () => {
  const { target } = await open(undefined);
  assert.ok(!dialog(target));
  assert.equal(stage(target).getAttribute('data-view'), 'list');
  assert.equal(side(target).getAttribute('data-open'), 'false');
});

test('regression: the mode bar and its eight buttons still switch views', async () => {
  const { target } = await open(undefined);
  assert.deepEqual(modeButtons(target).map((b) => b.textContent.trim()),
    ['List', 'Cards', 'Graph', '3D', 'River', 'Calendar', 'Chord', 'Canvas']);
  modeButtons(target).find((b) => b.textContent.trim() === 'Canvas').click();
  assert.equal(stage(target).getAttribute('data-view'), 'canvas');
  modeButtons(target).find((b) => b.textContent.trim() === 'Graph').click();
  assert.equal(stage(target).getAttribute('data-view'), 'graph');
});

test('regression: deep link then close leaves no listeners or dialogs behind', async () => {
  const { target, page } = await open({ type: 'atlas', id: 'echo' });
  assert.ok(dialog(target));
  page.close();
  assert.ok(!target.querySelector('.ax-root'));
  assert.ok(!target.querySelector('dialog.ax-dialog'));
});
