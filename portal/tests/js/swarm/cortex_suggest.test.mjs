/* Opt-in Cortex source suggestions in the Swarm picker (consumers, W12).
 * The person presses a visible button; a response can only suggest — Add by
 * the person, never automatic selection. Synthetic data only.
 * Run: node --test tests/js/swarm/cortex_suggest.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

installDom();
const page = await import('../../../static/lanes/swarm/page.js');
const { suggestVM, CORTEX_CARDS, QUESTION_MIN } = page;
const tick = async (n = 8) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };

const Q = 'What changed between my two synthetic nodule visits?';

const EVENTS = [
  { id: 1, card: 'visit', kind: 'visit', title: 'Synthetic clinic: nodule check', occurred_at: '2026-10-01' },
  { id: 2, card: 'visit', kind: 'visit', title: 'Synthetic clinic: nodule recheck', occurred_at: '2026-10-08' },
];

function suggestRow(id, over = {}) {
  return Object.assign({ id: String(id), title: `Synthetic clinic record ${id}`, card: 'visit',
    occurred_at: '2026-10-01', why: 'the size is measured here' }, over);
}

/* ---------------- pure: suggestVM ---------------- */

test('suggestVM keeps only entries the picker itself offers, in Cortex order', () => {
  const rows = suggestVM({ suggestions: [suggestRow(2), suggestRow(1), suggestRow(99)] }, new Set(['1', '2']));
  assert.deepEqual(rows.map((r) => r.id), ['2', '1']);
});

test('suggestVM never suggests an AI draft and never invents an id', () => {
  const rows = suggestVM({ suggestions: [suggestRow(1, { ai: true }), suggestRow(''), { id: 2 }] }, ['1', '2']);
  assert.deepEqual(rows.map((r) => r.id), ['2']);
});

test('suggestVM caps the list and reads the server shape and a bare sources list', () => {
  const many = { suggestions: Array.from({ length: 20 }, (_, i) => suggestRow(i)) };
  assert.equal(suggestVM(many, Array.from({ length: 20 }, (_, i) => String(i))).length, page.SUGGEST_MAX);
  assert.equal(suggestVM({ sources: [{ id: '1', title: 'T', excerpt: 'because' }] }, ['1'])[0].why, 'because');
  assert.deepEqual(suggestVM(null, []), []);
});

test('a suggestion row keeps the Cortex card:type:id ref it was matched on, and never lists an entry twice', () => {
  const rows = suggestVM({ suggestions: [
    suggestRow(1, { ref: 'visit:visit:v1' }),
    suggestRow(1, { ref: 'visit:visit:v1' }),                       // a repeat names one entry
    suggestRow(2, { ref: 'x'.repeat(300) }),
  ] }, ['1', '2']);
  assert.deepEqual(rows.map((r) => r.id), ['1', '2']);
  assert.equal(rows[0].ref, 'visit:visit:v1');
  assert.equal(rows[1].ref.length, 140, 'the ref is kept but bounded');
  assert.equal(suggestVM({ suggestions: [suggestRow(1)] }, ['1'])[0].ref, '', 'no ref is no provenance, shown as none');
});

test('the cards the person may scope a suggestion to are exactly the known record cards', () => {
  assert.deepEqual(CORTEX_CARDS, ['visit', 'records', 'labs', 'meds', 'imaging', 'case', 'swarm']);
});

/* ---------------- DOM: the button, the ask, the human choice ---------------- */

function mountCompose({ events = EVENTS, suggest } = {}) {
  const posts = [];
  const root = document.createElement('div');
  const ctx = {
    api: async (path, opts) => {
      if (opts && opts.method === 'POST') { posts.push({ path, body: opts.body }); return suggest ? suggest(opts.body) : { suggestions: [], unavailable: true }; }
      if (path === '/api/swarm/runs') return { runs: [] };
      if (path === '/api/swarm/records') return { events, not_offered: 0, unread: [], groups: [] };
      throw new Error(`unexpected ${path}`);
    },
    nav() {},
  };
  return { root, posts, mount: page.default.mount(root, ctx) };
}

function typeQuestion(root, q) {
  const ta = root.querySelector('#sw-question');
  ta.value = q;
  ta.dispatch('input');
}

test('the ask is a real visible control, gated on a written question, and POSTs the body (never the URL)', async () => {
  const { root, posts, mount } = mountCompose({
    suggest: () => ({ suggestions: [suggestRow(2)], unavailable: false }),
  });
  await mount; await tick();
  const btn = root.querySelector('#sw-suggest');
  assert.ok(btn, 'the picker shows a visible suggest control');
  assert.equal(btn.disabled, true, 'with no question written it is disabled');
  typeQuestion(root, 'short'); // below QUESTION_MIN: still nothing to ask about
  assert.equal(root.querySelector('#sw-suggest').disabled, true);
  root.querySelector('#sw-suggest').click();
  await tick();
  assert.deepEqual(posts, [], 'a disabled control is not a question waiting');
  typeQuestion(root, Q);
  assert.equal(root.querySelector('#sw-suggest').disabled, false, 'the written question opens the control');
  root.querySelector('#sw-suggest').click();
  await tick();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].path, '/api/swarm/records/suggest');
  assert.deepEqual(posts[0].body, { q: Q }, 'the question rides the body, never a URL');
  const rows = root.querySelectorAll('div[data-suggest]');
  assert.equal(rows.length, 1);
  assert.match(root.textContent, /nothing is chosen for you/);
  assert.equal(page.default.state.selected.size, 0, 'a suggestion selects nothing by itself');
  page.default.unmount();
});

test('Add by the person moves one entry into the selection; the run is theirs to start', async () => {
  const { root, mount } = mountCompose({
    suggest: () => ({ suggestions: [suggestRow(2), suggestRow(1)], unavailable: false }),
  });
  await mount; await tick();
  typeQuestion(root, Q);
  root.querySelector('#sw-suggest').click();
  await tick();
  const rows = root.querySelectorAll('div[data-suggest]');
  assert.equal(rows.length, 2);
  const addBtn = rows[0].children.find((c) => c.tagName === 'BUTTON');
  addBtn.click();
  assert.equal(page.default.state.selected.has('2'), true, 'the press chose it, not the suggestion');
  assert.equal(page.default.state.selected.has('1'), false);
  assert.equal(addBtn.textContent, 'Added');
  assert.equal(addBtn.disabled, true);
  page.default.unmount();
});

test('an unavailable Cortex says so and the picker still works by hand', async () => {
  const { root, posts, mount } = mountCompose({ suggest: () => ({ suggestions: [], unavailable: true }) });
  await mount; await tick();
  typeQuestion(root, Q);
  root.querySelector('#sw-suggest').click();
  await tick();
  assert.match(root.querySelector('#sw-suggest-state').textContent, /not available just now/i);
  assert.equal(root.querySelectorAll('div[data-suggest]').length, 0);
  const cb = root.querySelector('input[data-rec]');
  cb.checked = true;
  cb.dispatch('change');
  assert.equal(page.default.state.selected.has('1'), true, 'picking yourself never depended on Cortex');
  page.default.unmount();
});

test('a card filter the server knows rides along as card; unknown filters do not', async () => {
  const { root, posts, mount } = mountCompose({
    events: [{ id: 5, card: 'labs', kind: 'report', title: 'Synthetic lab report', occurred_at: '2026-10-02' }],
    suggest: () => ({ suggestions: [], unavailable: true }),
  });
  await mount; await tick();
  page.default.state.filter = 'labs';
  typeQuestion(root, Q);
  root.querySelector('#sw-suggest').click();
  await tick();
  assert.deepEqual(posts[0].body, { q: Q, card: 'labs' });
  page.default.state.filter = 'library'; // not a Cortex card: not sent, so not refused
  root.querySelector('#sw-suggest').click();
  await tick();
  assert.deepEqual(posts[1].body, { q: Q });
  page.default.unmount();
});

test('a late answer to an older ask is dropped: the newer ask wins', async () => {
  const gates = [];
  const root = document.createElement('div');
  const ctx = {
    api: async (path, opts) => {
      if (opts && opts.method === 'POST') {
        return await new Promise((resolve) => gates.push(() => resolve(
          gates.length === 1
            ? { suggestions: [suggestRow(1)], unavailable: false } // the old ask's late reply
            : { suggestions: [suggestRow(2)], unavailable: false })));
      }
      if (path === '/api/swarm/runs') return { runs: [] };
      if (path === '/api/swarm/records') return { events: EVENTS, not_offered: 0, unread: [], groups: [] };
      throw new Error(`unexpected ${path}`);
    },
    nav() {},
  };
  await page.default.mount(root, ctx);
  await tick();
  typeQuestion(root, Q);
  root.querySelector('#sw-suggest').click();
  await tick();
  root.querySelector('#sw-suggest').click(); // ask again while the first is out
  await tick();
  gates[1](); // the newer answer first
  await tick();
  gates[0](); // the older one arrives late
  await tick();
  const rows = root.querySelectorAll('div[data-suggest]');
  assert.deepEqual([...rows].map((r) => r.getAttribute('data-suggest')), ['2'], 'the stale answer changed nothing');
  page.default.unmount();
});
