/* Full-BALM landing + held-decision tests.
 * #open=history:held lands on the person's REAL run history, filtered to the
 * reviews waiting for their decision — nothing is run and nothing is decided
 * automatically, and the native compose/history controls stay.
 * The held release/discard buttons move after the meaningful content (answer,
 * deliberation, evidence board) and a separate explicit consequence
 * confirmation must be passed before any POST goes out.
 * Owns only this file plus static/lanes/swarm/page.js. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

installDom();
const page = await import('../../../static/lanes/swarm/page.js');

const HELD = {
  id: 'sr_held1', question: 'Is the synthetic nodule stable since the last CT?', status: 'held',
  created: '2026-11-10T10:00:00+00:00', n_records: 1, n_claims: 2,
  records: [{ id: '12', card: 'imaging', kind: 'study', title: 'CT chest' }],
  roster: [{ role: 'radiology', stage: 'done', claims: 1, tokens_in: 5, tokens_out: 5, reason: '1 imaging record in this run' }],
  rounds: [{ id: 'read', label: 'Independent reads', status: 'done', calls: 1, tokens: 10 }],
  claims: [{ agent: 'radiology', stance: 'support', text: 'nodule stable at 6 mm', cites: ['record:12'], confidence: 0.8, group: 0, round: 'read', grade: 'high' }],
  groups: [{ id: 0, disagreement: 0.1, claims: [], agents: ['radiology'], support_agents: ['radiology'], dissent_agents: [] }],
  dropped: { uncited: 1, foreign: 0 },
  synthesis: { text: 'Broadly stable.', points: ['size stable'], model: 'reasoning-model' },
};
const RELEASED = {
  id: 'sr_rel1', question: 'What did my last visit say about my back pain?', status: 'released',
  created: '2026-11-09T09:00:00+00:00', n_records: 1, n_claims: 1,
  released_at: '2026-11-09T10:00:00+00:00',
  records: [{ id: '14', card: 'visit', kind: 'note', title: 'Visit note' }],
  roster: [], rounds: [], claims: [], groups: [], dropped: {},
};

const snap = (r) => JSON.parse(JSON.stringify(r));

function landingCtx(over = {}) {
  const calls = [];
  return {
    calls,
    api: async (path, opts) => {
      calls.push({ path, method: (opts && opts.method) || 'GET' });
      if (opts && opts.method === 'POST') return { ok: true };
      if (path === '/api/swarm/runs') return { runs: [snap(HELD), snap(RELEASED)] };
      if (path === '/api/swarm/records') return { events: [] };
      if (path === `/api/swarm/runs/${HELD.id}`) return snap(HELD);
      if (path === `/api/swarm/runs/${RELEASED.id}`) return snap(RELEASED);
      throw new Error('unexpected api ' + path);
    },
    nav: () => {},
    ...over,
  };
}

async function settle(n = 6) {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
}

function sectionOf(node) {
  while (node && node.tagName !== 'SECTION') node = node.parentNode;
  return node;
}
const posts = (ctx) => ctx.calls.filter((c) => c.method === 'POST').map((c) => c.path);

/* ---------------- 1. #open=history:held lands on the real waiting list ---------------- */

test('#open=history:held lands on the real history filtered to runs waiting for the person', async () => {
  const root = document.createElement('div');
  const ctx = landingCtx({ open: { type: 'history', id: 'held' } });
  await page.default.mount(root, ctx);
  await settle();
  assert.equal(page.default.state.view, 'list', 'lands on the history view');
  assert.equal(page.default.state.run, null, 'no run was opened for them');
  assert.ok(root.textContent.includes(HELD.question), 'the held review is listed from real data');
  assert.ok(!root.textContent.includes(RELEASED.question), 'released runs are not waiting for a decision');
  assert.match(root.textContent, /waiting for your decision/i, 'the landing names itself');
  // native controls preserved
  assert.ok(root.querySelector('#sw-nav-compose'), 'New run control stays');
  assert.ok(root.querySelector('#sw-nav-list'), 'Run history control stays');
  // nothing runs and nothing is decided: no POST at all, and no run detail auto-opened
  assert.deepEqual(posts(ctx), [], 'no network mutation from the landing');
  assert.ok(!ctx.calls.some((c) => c.path === `/api/swarm/runs/${HELD.id}`), 'no run auto-opens');
  page.default.unmount();
});

test('the waiting list still lets the person browse: open a review, show all runs, start a new run', async () => {
  const root = document.createElement('div');
  const ctx = landingCtx({ open: { type: 'history', id: 'held' } });
  await page.default.mount(root, ctx);
  await settle();
  // browse into the held review itself (a read, not a decision)
  const row = root.querySelectorAll('.sw-history-row').find((r) => r.getAttribute('data-run') === 'sr_held1');
  const openBtn = row && row.querySelector('.sw-history-open');
  assert.ok(openBtn, 'the waiting row can be opened');
  openBtn.click();
  await settle();
  assert.equal(page.default.state.view, 'run');
  assert.deepEqual(posts(ctx), [], 'opening a review to read it sends nothing');
  // back to a waiting list that can widen to the full real history
  page.default.state.view = 'list'; page.default.state.heldOnly = true; page.default.render();
  const all = root.querySelector('#sw-history-all');
  assert.ok(all, 'a waiting list can widen to all runs');
  all.click();
  await settle();
  assert.ok(root.textContent.includes(RELEASED.question), 'the full history shows every real run');
  // and the direct New run control still composes
  root.querySelector('#sw-nav-compose').click();
  assert.ok(root.querySelector('#sw-question'), 'the default compose view is intact');
  page.default.unmount();
});

test('a history open with any other id, or junk, does nothing (compose stays default)', async () => {
  for (const open of [{ type: 'history' }, { type: 'history', id: 'all' }, { type: 'history', id: 'HELD' },
    { type: 'histories', id: 'held' }, 'history:held', null, undefined]) {
    const root = document.createElement('div');
    const ctx = landingCtx({ open });
    await page.default.mount(root, ctx);
    await settle();
    assert.equal(page.default.state.view, 'compose', JSON.stringify(open) + ': page stays where it was');
    assert.ok(root.querySelector('#sw-question'), 'the default compose landing is untouched');
    assert.deepEqual(posts(ctx), [], 'nothing is sent');
    page.default.unmount();
  }
});

test('the plain Run history button still lists every real run, held or not', async () => {
  const root = document.createElement('div');
  const ctx = landingCtx();
  await page.default.mount(root, ctx);
  await settle();
  root.querySelector('#sw-nav-list').click();
  await settle();
  assert.match(root.textContent, /Run history/);
  assert.ok(root.textContent.includes(HELD.question) && root.textContent.includes(RELEASED.question),
    'the native history control is unchanged');
  assert.deepEqual(posts(ctx), []);
  page.default.unmount();
});

/* ---------------- 2. held decisions sit after the meaningful content ---------------- */

test('held release/discard sit after the answer and the evidence board, not in the header', async () => {
  const root = document.createElement('div');
  const ctx = landingCtx();
  await page.default.mount(root, ctx);
  await settle();
  await page.default.openRun(HELD.id);
  await settle();
  const release = root.querySelector('#sw-release');
  const discard = root.querySelector('#sw-discard');
  assert.ok(release && discard, 'the held gate is still there');
  const answer = root.querySelector('.sw-answer');
  assert.ok(answer, 'the answer is rendered');
  const heldSec = sectionOf(release);
  assert.ok(heldSec, 'the decision lives in its own section');
  const idx = (n) => root.childNodes.indexOf(sectionOf(n));
  assert.ok(idx(answer) >= 0 && idx(heldSec) > idx(answer), 'the decision comes after the answer');
  // the head card (the first section, holding the question) must no longer carry the buttons
  const headCard = root.childNodes.find((c) => c.tagName === 'SECTION');
  assert.ok(headCard && !headCard.querySelector('#sw-release'), 'not in the header');
  // the evidence board is also meaningful content that comes first
  const sections = root.childNodes.filter((c) => c.nodeType === 1);
  const evidenceSec = sections.find((s) => /Evidence board/.test(s.textContent));
  assert.ok(evidenceSec, 'evidence board present');
  assert.ok(sections.indexOf(evidenceSec) < sections.indexOf(heldSec), 'the decision comes after the evidence board');
  page.default.unmount();
});

/* ---------------- 3. explicit consequence confirmation before any mutation ---------------- */

async function openHeld() {
  const root = document.createElement('div');
  const ctx = landingCtx();
  await page.default.mount(root, ctx);
  await settle();
  await page.default.openRun(HELD.id);
  await settle();
  return { root, ctx };
}

test('pressing Release asks once, in plain consequence words, and sends nothing yet', async () => {
  const { root, ctx } = await openHeld();
  root.querySelector('#sw-release').click();
  await settle();
  assert.deepEqual(posts(ctx), [], 'no mutation before the explicit yes');
  const panel = root.querySelector('#sw-confirm');
  assert.ok(panel, 'a separate confirmation step appears');
  assert.match(panel.textContent, /release/i);
  assert.match(panel.textContent, /export/i);
  assert.match(panel.textContent, /visit sheet/i);
  assert.match(panel.textContent, /does not send/i);
  assert.doesNotMatch(panel.textContent, /out of your account|sends “/i);
  assert.match(panel.textContent, /AI draft/i, 'keeps the AI-draft honesty');
  assert.ok(root.querySelector('#sw-confirm-no'), 'a way back without deciding');
  root.querySelector('#sw-confirm-no').click();
  await settle();
  assert.equal(root.querySelector('#sw-confirm'), null, 'cancel closes the step');
  assert.deepEqual(posts(ctx), [], 'cancel sends nothing');
  page.default.unmount();
});

test('confirming Release sends exactly the release POST, once', async () => {
  const { root, ctx } = await openHeld();
  root.querySelector('#sw-release').click();
  await settle();
  root.querySelector('#sw-confirm-yes').click();
  await settle();
  assert.deepEqual(posts(ctx), [`/api/swarm/runs/${HELD.id}/release`], 'exactly the release call');
  page.default.unmount();
});

test('pressing Discard asks once with its own consequence words, then sends exactly the discard POST', async () => {
  const { root, ctx } = await openHeld();
  root.querySelector('#sw-discard').click();
  await settle();
  assert.deepEqual(posts(ctx), [], 'no mutation before the explicit yes');
  const panel = root.querySelector('#sw-confirm');
  assert.ok(panel, 'a separate confirmation step appears');
  assert.match(panel.textContent, /discard/i);
  assert.match(panel.textContent, /undone|cannot be brought back|stays in your history/i, 'names the cost of discarding');
  assert.match(panel.textContent, /does not delete/i);
  root.querySelector('#sw-confirm-yes').click();
  await settle();
  assert.deepEqual(posts(ctx), [`/api/swarm/runs/${HELD.id}/discard`], 'exactly the discard call');
  page.default.unmount();
});

test('a confirmation left open does not follow into another run, and a dead page sends nothing', async () => {
  const { root, ctx } = await openHeld();
  root.querySelector('#sw-release').click();
  await settle();
  assert.ok(root.querySelector('#sw-confirm'), 'confirmation open on the held run');
  const oldYes = root.querySelector('#sw-confirm-yes');
  await page.default.openRun(RELEASED.id);
  oldYes.click();
  await settle();
  assert.equal(root.querySelector('#sw-confirm'), null, 'the other run inherits no open confirmation');
  assert.deepEqual(posts(ctx), []);
  // stale UI: open a confirmation, unmount underneath it, pressing the old button must not post
  await page.default.openRun(HELD.id);
  await settle();
  const yes = (root.querySelector('#sw-release').click(), await settle(), root.querySelector('#sw-confirm-yes'));
  assert.ok(yes, 'confirmation open again');
  page.default.unmount();
  yes.click();
  await settle();
  assert.deepEqual(posts(ctx), [], 'a click after the page is gone mutates nothing');
});

test('an outage or a running review must not become a false all-clear', async () => {
  for (const offline of [true,false]) {
    const root = document.createElement('div');
    const ctx=landingCtx({open:{type:'history',id:'held'},api:async path=>{
      if(offline)throw Error('offline');
      return path.endsWith('/runs')?{runs:[{...HELD,status:'running'}]}:{events:[]};
    }});
    await page.default.mount(root,ctx);await settle();
    assert.doesNotMatch(root.textContent,/Every review has been|Nothing is waiting/i);
    if(offline)assert.match(root.textContent,/could not load|unavailable/i);
    else assert.match(root.textContent,/in progress|running/i);
    page.default.unmount();
  }
});
