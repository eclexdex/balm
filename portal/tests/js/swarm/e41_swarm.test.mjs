/* ERRATA E41, swarm group: the page defects the bug hunt of 24 November found. Invented data only.
 * Run: node --test tests/js/swarm/e41_swarm.test.mjs */
process.env.TZ = 'America/New_York'; // the person's zone in these cases (this file runs in its own process)

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './domstub.mjs';

installDom();
const page = await import('../../../static/lanes/swarm/page.js');
const CSS = readFileSync(new URL('../../../static/lanes/swarm/page.css', import.meta.url), 'utf8');
const tick = async (n = 6) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };

function releasedRun(over = {}) {
  return Object.assign({ id: 'sr_1', status: 'released', question: 'Why am I tired?', created: '2026-11-24T23:10:00+00:00',
    released_at: '2026-11-25T01:20:00+00:00', n_records: 1, n_claims: 1,
    // a Library note made at 20:05 on 24 November in New York is stored as the next UTC day
    records: [{ id: '7', card: 'library', kind: 'note', title: 'Library note on: synthetic paper', occurred_at: '2026-11-25T01:05:00+00:00' }],
    roster: [], claims: [{ text: 'record 7 says the dose was low', cites: ['record:7'], agent: 'historian', stance: 'support', confidence: 0.7, group: 0, round: 'read' }],
    groups: [{ id: 0, disagreement: 0 }], dropped: {}, rounds: [{ id: 'read', label: 'Read', status: 'done', steps: [{ id: 's', label: 'Each reviewer reads', status: 'done' }] }],
    synthesis: { text: 'Not resolved — AI draft. Synthetic answer. When to seek care: at your next appointment.', points: [], questions: [], gaps: [], model: 'm' } }, over);
}

async function mountRun(run, posts = []) {
  const root = document.createElement('div');
  const ctx = { api: async (path, opts) => {
    if (opts && opts.method === 'POST') { posts.push(path); return {}; }
    if (path === '/api/swarm/runs') return { runs: [{ id: run.id, question: run.question, status: run.status, created: run.created }] };
    if (path === '/api/swarm/records') return { events: [] };
    if (path === `/api/swarm/runs/${run.id}`) return JSON.parse(JSON.stringify(run));
    throw new Error(`unexpected ${path}`);
  }, nav() {}, open: { type: 'run', id: run.id } };
  await page.default.mount(root, ctx);
  await tick();
  return root;
}

/* 11. [LOW] chosen-entries-gone-at-start: the run's new reason is said in words */
test('a review whose chosen entries were gone at its start says so in plain words', () => {
  const text = page.runErrorText({ status: 'failed', error: 'records_gone' });
  assert.equal(text, 'An entry you chose was changed or deleted before the review started, so it did not run. '
    + 'Choose the entries again and start a new review.');
  assert.ok(!/records_gone/.test(text));
});

/* 14. [LOW] home-tile-red-forever: a failed review can be put away from its page */
test('a failed review offers Discard, which puts it away', async () => {
  const posts = [];
  const root = await mountRun(releasedRun({ status: 'failed', error: 'worker_failed', synthesis: null, released_at: null }), posts);
  const discard = root.querySelector('#sw-discard-failed');
  assert.ok(discard, 'Discard is offered');
  assert.equal(discard.textContent, 'Discard');
  discard.click();
  await tick();
  assert.deepEqual(posts, ['/api/swarm/runs/sr_1/discard']);
  page.default.unmount();
  const held = await mountRun(releasedRun({ status: 'held', released_at: null }));
  assert.equal(held.querySelector('#sw-discard-failed'), null, 'a held review keeps its own Release / Discard');
  page.default.unmount();
});

/* 15. [LOW] print-sheet-prints-page-chrome */
test('Print this sheet prints the sheet alone: the body is marked while it prints', async () => {
  const root = await mountRun(releasedRun());
  const calls = [];
  let after = null;
  globalThis.window = {
    print() { calls.push(document.body.classList.contains(page.PRINTING)); },
    addEventListener(type, fn) { if (type === 'afterprint') after = fn; },
  };
  try {
    root.querySelector('.sw-print').click();
    assert.deepEqual(calls, [true], 'the body carries sw-printing while the sheet prints');
    after();
    assert.equal(document.body.classList.contains(page.PRINTING), false, 'and not after it');
    document.body.classList.add(page.PRINTING);
    page.default.unmount();
    assert.equal(document.body.classList.contains(page.PRINTING), false, 'leaving the page takes it off too');
  } finally {
    delete globalThis.window;
  }
  // what the print rules take off the paper while it is set: the shell by name and the rest of this page
  const print = CSS.slice(CSS.indexOf('@media print'));
  for (const sel of ['body.sw-printing .top', 'body.sw-printing .rail', 'body.sw-printing #session-slot',
    'body.sw-printing .balm-helper', 'body.sw-printing .lane-swarm > :not(.sw-sheet-panel)',
    'body.sw-printing .portal { display: block; height: auto; }', 'body.sw-printing .stage-portal { overflow: visible']) {
    assert.ok(print.includes(sel), sel);
  }
  page.printSheet(null, document); // no browser to print with: nothing is left marked
  assert.equal(document.body.classList.contains(page.PRINTING), false);
});

/* 16. [LOW] record-day-utc-vs-picker */
test('a record is named by the person\'s own day, the day the picker shows', () => {
  const run = releasedRun();
  assert.equal(page.localDay(run.records[0].occurred_at), '24 November 2026', 'the picker\'s day');
  assert.equal(page.plainText('record 7 says the dose was low', run),
    'the record “Library note on: synthetic paper” of 24 November 2026 says the dose was low');
  assert.match(page.claimSources([0], run), /“Library note on: synthetic paper” \(24 November 2026\)/);
});

/* 17. [LOW] card-filter-select-desync */
test('after Run history and New run the card filter still shows the card the list is filtered by', async () => {
  const root = document.createElement('div');
  const ctx = { api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') return { events: [
      { id: 1, card: 'labs', kind: 'report', title: 'Lab report (synthetic)', occurred_at: '2026-10-01' },
      { id: 2, card: 'visit', kind: 'visit', title: 'Clinic visit (synthetic)', occurred_at: '2026-10-02' }] };
    throw new Error(`unexpected ${path}`);
  }, nav() {} };
  await page.default.mount(root, ctx);
  await tick();
  const sel = root.querySelector('#sw-card-filter');
  sel.value = 'labs';
  sel.dispatch('change');
  assert.equal(root.querySelectorAll('.sw-pick-row').length, 1);
  root.querySelector('#sw-nav-list').click();
  await tick();
  root.querySelector('#sw-nav-compose').click();
  await tick();
  const again = root.querySelector('#sw-card-filter');
  assert.equal(page.default.state.filter, 'labs');
  assert.equal(again.value, 'labs', 'the select says what the list shows');
  assert.equal(root.querySelectorAll('.sw-pick-row').length, 1);
  again.value = 'all';
  again.dispatch('change');
  assert.equal(root.querySelectorAll('.sw-pick-row').length, 2, 'All cards lists them all again');
  page.default.unmount();
});

/* 18. [LOW] page-sheet-raw-utc-release */
test('the doctor sheet on the page gives the release as the person\'s own day and time', async () => {
  const root = await mountRun(releasedRun());
  const head = root.querySelector('.sw-sheet').querySelector('.num').textContent;
  assert.equal(head, '24 November 2026, 20:20');
  assert.ok(!root.textContent.includes('2026-11-25T01:20:00+00:00'), 'no raw stamp');
  page.default.unmount();
});
