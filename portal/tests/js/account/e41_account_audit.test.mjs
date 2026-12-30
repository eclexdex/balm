/* ERRATA E41, group account-audit (bug hunt of 24 November 2026), the pages.
 * - Admin, Users: a deleted account is shown as deleted and offered nothing;
 *   a disabled account is not offered a reset link (the server refuses one).
 * - Admin, Health: "Last anchor" names the entry the newest anchor reaches,
 *   from the fields the server sends (to_seq, root_hex).
 * - Account, Profile: "Last copy of your data downloaded" is the date of a
 *   download, never the date an export was started.
 * - Account, Access history: a search written as no action is (quotation
 *   marks, "?", "&", an email address) shows that nothing matches and what
 *   the box takes, never "could not be loaded".
 * Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

function dom() { const d = installNativeDom(); if (!d.head) d.head = d.createElement('head'); return d; }
dom();
const admin = await import('../../../static/lanes/account/admin.js');
const account = await import('../../../static/lanes/account/page.js');
const flush = () => new Promise((resolve) => setImmediate(resolve));

const ME = 'u_admin_1';
const person = (over = {}) => ({ id: 'u_other_2', display_name: 'Test Member', email: 'member@synthetic.test',
  role: 'member', disabled: false, deleted: false, ...over });

test('a deleted account is offered no action at all', () => {
  assert.deepEqual(admin.userRowActions(person({ disabled: true, deleted: true }), ME), []);
});

test('a disabled account is offered Enable but not a reset link the server would refuse', () => {
  const ids = admin.userRowActions(person({ disabled: true }), ME).map((a) => a.id);
  assert.ok(ids.includes('enable'));
  assert.ok(!ids.includes('reset-link'));
  const active = admin.userRowActions(person(), ME).map((a) => a.id);
  assert.ok(active.includes('reset-link') && active.includes('disable'));
});

async function usersTab(t, users) {
  const doc = dom();
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push(`${opts.method || 'GET'} ${path}`);
    if (path === '/api/admin/users') return { users };
    throw new Error(`unexpected request: ${path}`);
  };
  const root = admin.page({ api, user: { id: ME, role: 'admin' } });
  doc.body.appendChild(root);
  t.after(() => root.remove());
  await flush(); await flush();
  const row = (id) => root.querySelectorAll('tr').find((tr) => tr.getAttribute('data-user') === id);
  return { root, calls, row };
}

test('the Users tab shows a deleted account as deleted, with no controls', async (t) => {
  const f = await usersTab(t, [
    { id: ME, email: 'admin@synthetic.test', display_name: 'Test Admin', role: 'admin', disabled: false, deleted: false },
    { id: 'u_gone_3', email: 'deleted+u_gone_3@balm.invalid', display_name: 'deleted account', role: 'member', disabled: true, deleted: true },
    { id: 'u_off_4', email: 'member4@synthetic.test', display_name: 'Test Member Four', role: 'member', disabled: true, deleted: false },
  ]);
  const gone = f.row('u_gone_3');
  assert.equal(gone.querySelectorAll('button').length, 0, 'no button for a deleted account');
  assert.equal(gone.querySelectorAll('select').length, 0, 'no role to change on a deleted account');
  assert.match(gone.textContent, /deleted/);
  assert.doesNotMatch(gone.textContent, /disabled/, 'it is not a disabled account that could be enabled');
  const off = f.row('u_off_4');
  const labels = off.querySelectorAll('button').map((b) => b.textContent);
  assert.ok(labels.includes('Enable'));
  assert.ok(!labels.includes('Reset-password link'));
  assert.equal(off.querySelectorAll('select').length, 1, 'a disabled account keeps its role control');
  assert.match(off.textContent, /disabled/);
});

test('Last anchor names the entry the newest anchor reaches, from the server\'s fields', () => {
  const rows = admin.healthRows({
    db: 'ok', disk_free_mb: 20480, gate: 'ok', litsearch: 'ok',
    anchor: { mode: 'prepare', table: 'anchor_anchors',
      latest: { id: 1, to_seq: 42, root_hex: 'ab'.repeat(32), status: 'prepared', txid: null, created: '2026-11-24T10:00:00+00:00' } },
  });
  const last = rows.find((r) => r.label === 'Last anchor');
  assert.equal(last.value, '#1 → seq 42 (prepared)');
});

async function profileSays(lastExport) {
  const doc = dom();
  const api = async (path) => {
    if (path === '/api/account/summary') {
      return { profile: { email: 'member1@synthetic.test', display_name: 'Test Member One', role: 'member' },
        sessions_active: 1, last_export: lastExport };
    }
    throw new Error(`unexpected request: ${path}`);
  };
  const root = account.page({ api, user: { id: 'u1', role: 'member', email: 'member1@synthetic.test' } });
  doc.body.appendChild(root);
  await flush(); await flush();
  const dt = root.querySelectorAll('dt').find((d) => d.textContent === 'Last copy of your data downloaded');
  const said = dt.parentNode.querySelectorAll('dd')[0].textContent;
  account.default.unmount();
  root.remove();
  return said;
}

test('Profile: an export that was started and never downloaded is not a download', async () => {
  for (const state of ['running', 'ready', 'cleared', 'failed']) {
    const said = await profileSays({ state, ts: '2026-11-24T10:00:00+00:00', job_id: 'j_x', downloaded_ts: null });
    assert.equal(said, 'Never', state);
  }
  assert.equal(await profileSays({ state: 'never', ts: null, job_id: null, downloaded_ts: null }), 'Never');
});

test('Profile: the date shown is the date of the last download', async () => {
  const said = await profileSays({ state: 'ready', ts: '2026-11-24T10:00:00+00:00', job_id: 'j_new',
    downloaded_ts: '2026-11-20T09:30:00+00:00' });
  assert.match(said, /Nov 20, 2026/);
});

/* What the server answers for a search no action could match (routes.py h_history). */
const noMatchView = (q) => ({ events: [], own_actions_collapsed: 0, categories: ['auth', 'consent'],
  page: { limit: 40, before_seq: null, has_more: false, next_before_seq: null },
  filters: { actor: 'all', category: null, q, q_can_match: false } });

test('Access history: an empty list says what the box takes only for a search nothing could match', () => {
  const cannot = account.historyListEl(noMatchView('"signed in"')).textContent;
  assert.ok(cannot.includes('Nothing to show'));
  assert.match(cannot, /Nothing matches that search\./);
  assert.match(cannot, /for example “signed in” or “export”/);
  assert.match(cannot, /It takes letters, numbers, spaces and plain punctuation/);
  assert.match(cannot, /not quotation marks, question marks, “&” or “@”/);
  assert.match(cannot, /does not search for a person or an email address/);
  assert.doesNotMatch(cannot, /No entries match these filters/);
  assert.ok(cannot.includes(account.SEARCH_TAKES));
  const view = noMatchView('allowed');
  view.filters.q_can_match = true;
  const plain = account.historyListEl(view).textContent;
  assert.ok(plain.includes('No entries match these filters.'));
  assert.doesNotMatch(plain, /It takes letters/);
  // an answer without the field (an older server) reads as before
  assert.ok(account.historyListEl({ events: [], page: {} }).textContent.includes('No entries match these filters.'));
});

test('Access history: a search in quotation marks is no match with what the box takes, not "could not be loaded"', async (t) => {
  const doc = dom();
  const asked = [];
  const api = async (path) => {
    if (path === '/api/account/summary') {
      return { profile: { email: 'member1@synthetic.test', display_name: 'Test Member One', role: 'member' },
        sessions_active: 1, last_export: { state: 'never', ts: null, job_id: null, downloaded_ts: null } };
    }
    if (!path.startsWith('/api/account/history?')) throw new Error(`unexpected request: ${path}`);
    const q = new URLSearchParams(path.split('?')[1]).get('q');
    asked.push(q);
    if (q) return noMatchView(q);
    return { events: [], own_actions_collapsed: 0, categories: ['auth', 'consent'],
      page: { limit: 40, before_seq: null, has_more: true, next_before_seq: 160 },
      filters: { actor: 'all', category: null, q: null, q_can_match: true } };
  };
  const root = account.page({ api, user: { id: 'u1', role: 'member', email: 'member1@synthetic.test' } });
  doc.body.appendChild(root);
  t.after(() => { account.default.unmount(); root.remove(); });
  await emit(root.querySelectorAll('button').find((b) => b.dataset.tab === 'history'), 'click');
  await flush(); await flush();
  const box = root.querySelectorAll('input').find((i) => i.getAttribute('aria-label') === 'Search actions');
  const older = root.querySelectorAll('button').find((b) => b.textContent === 'Show older entries');
  assert.equal(older.hasAttribute('hidden'), false, 'older entries are offered while nothing is searched');
  for (const typed of ['"signed in"', 'signed in?', 'sign-in & out', 'ann@example.test']) {
    box.value = typed;
    await emit(box, 'change');
    for (let i = 0; i < 4; i += 1) await flush();
    assert.equal(asked[asked.length - 1], typed, 'the search is sent as it was typed');
    const list = root.querySelectorAll('div').find((d) => d.getAttribute('data-role') === 'history-list');
    assert.match(list.textContent, /Nothing matches that search\. .* It takes letters, numbers, spaces/, typed);
    assert.doesNotMatch(root.textContent, /could not be loaded/, typed);
    assert.equal(older.hasAttribute('hidden'), true, 'nothing older could match: no "Show older entries"');
  }
  assert.equal(asked.length, 5, 'one request for each search: the page does not walk back through older pages');
});
