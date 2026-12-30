/* Advocacy page fixes from the 24 Nov 2026 bug hunt (ERRATA E41), on the
 * browser-strict kit DOM stub. Synthetic data only.
 * Run: node --test tests/js/advocacy/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';
import * as m from '../../../static/lanes/advocacy/model.js';

installDom();
const page = (await import('../../../static/lanes/advocacy/page.js')).default;

const K1 = 'visit_note:' + 'a'.repeat(24);
const K2 = 'procedure:' + 'b'.repeat(24);
const K3 = 'manual:' + 'c'.repeat(16);
const item = (id, what) => ({ id, key: `x:${id}`, what, date: '2026-03-03', received: false,
  received_on: '', link: null, origin: 'auto' });
const reqOf = (id, holder, over = {}) => ({ id, kind: 'access', status: 'requested', title: 'Records request',
  sent_on: '2026-03-10', sent_how: 'mail', delivered_on: '', extended: false, due_on: '2026-04-09', closed_on: '',
  response_days: 30, extension_days: 30, days_left: 12, overdue: false,
  holder: { name: holder, address: '' }, delivery: 'email', amendment: null, extension: null, refusal: null,
  items: [item(`${id}-i1`, 'Visit note and after-visit summary')], n_items: 1, n_received: 0,
  letters: [], history: [], created: '', updated: '', ...over });
const held = (key, what, over = {}) => ({ key, kind: key.split(':')[0], origin: 'auto', what, line: `${what}.`,
  holder: 'Example Valley Clinic', holder_key: 'example valley clinic', date: '2026-03-03', why: 'x',
  status: 'dismissed', item_id: `item-${key.slice(-3)}`, request_id: null, drafted: false, received_on: '',
  link: null, note: '', gone: false, source: { card: 'visit', id: 'v1' }, ...over });
const PROFILE = { full_name: 'Sam Q. Example', date_of_birth: '1970-01-02', address: '9 Test Lane',
  phone: '555-0100', email: 'sam@example.test', record_number: '', saved: true };

function world(over = {}) {
  const reqs = { r1: reqOf('r1', 'Example Valley Clinic'), r2: reqOf('r2', 'Example Harbor Hospital') };
  const w = { reqs, profile: PROFILE, dismissed: [], received: [], ...over };
  const overview = () => ({ today: '2026-03-28', gaps: [], groups: [], dismissed: w.dismissed, received: w.received,
    requests: [w.reqs.r1, w.reqs.r2],
    summary: { requests: 2, overdue: 0, waiting: 2, drafts: 0, received: 0, refused: 0 },
    sources: { visit: 'ok', imaging: 'ok', labs: 'ok', records: 'ok', meds: 'ok', careteam: 'ok' },
    holders: [], profile: w.profile, note: 'x', law: 'x', not_advice: 'y' });
  const calls = [];
  const api = async (path, opts = {}) => {
    const key = `${opts.method || 'GET'} ${path}`;
    calls.push({ key, body: opts.body });
    if (key === 'GET /api/advocacy/overview') return overview();
    if (key === 'GET /api/advocacy/history') return { entries: [] };
    if (key === 'DELETE /api/advocacy/profile') {
      w.profile = { ...PROFILE, full_name: '', date_of_birth: '', address: '', phone: '', email: '', saved: false };
      return { cleared: true, profile: w.profile };
    }
    if (key === 'POST /api/advocacy/gaps/restore') return { gap: { key: opts.body.key } };
    if (key.startsWith('DELETE /api/advocacy/gaps/')) return { deleted: path.split('/').pop() };
    if (key.startsWith('DELETE /api/advocacy/requests/')) return { deleted: 'r1', letters_deleted: 0, timeline_removed: 2 };
    const r = key.match(/^(GET|POST) \/api\/advocacy\/requests\/(r[12])(\/(notes|letters))?$/);
    if (r && r[1] === 'GET') return { request: w.reqs[r[2]] };
    if (r && r[4] === 'notes') return { request: w.reqs[r[2]] };
    if (r && r[4] === 'letters') {
      const lt = { id: 'l1', request_id: r[2], kind: opts.body.kind, title: 'Second request',
        letter_date: '2026-03-28', text: 'Sam Q. Example\n', to_fill: [] };
      return { letter: lt, request: w.reqs[r[2]] };
    }
    throw new Error(`unexpected ${key}`);
  };
  return { ctx: { api, upload: async () => ({}), nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} },
    calls, w };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;
const byLabel = (root, label) => qa(root, 'button').find((b) => b.getAttribute('aria-label') === label) || null;
const tick = () => new Promise((r) => setTimeout(r, 0));
async function press(root, text) {
  const b = btn(root, text);
  assert.ok(b, `button "${text}" is on the page`);
  b.click(); await tick(); await tick();
}
function fieldInput(root, label) {
  const f = qa(root, '.field').find((x) => q(x, 'label').textContent === label);
  assert.ok(f, `field "${label}" is on the page`);
  return q(f, 'input') || q(f, 'textarea') || q(f, 'select');
}
async function mounted(over) {
  const made = world(over);
  const target = new StubNode('div');
  await page.mount(target, made.ctx);
  return { target, ...made };
}
async function openNth(target, n) {
  qa(target, '.adv-req')[n].dispatch('keydown', { key: 'Enter' });
  await tick(); await tick();
}
const writes = (calls) => calls.filter((c) => !c.key.startsWith('GET '));

/* ------------------------------------------- saved-sender-details-never-forgotten */
test('saved sender details can be forgotten from the letter form, and the letter then saves nothing', async () => {
  const { target, calls } = await mounted();
  await openNth(target, 0);
  await press(target, 'Write a second request');
  const panel = q(target, '.adv-write');
  assert.ok(panel.textContent.includes('Your details are saved in your account.'));
  await press(target, 'Forget my saved details');
  assert.deepEqual(writes(calls).map((c) => c.key), ['DELETE /api/advocacy/profile']);
  const after = q(target, '.adv-write');
  assert.ok(after, 'the letter form stays open');
  assert.equal(btn(after, 'Forget my saved details'), null, 'nothing is saved any more');
  const box = qa(after, 'input').find((i) => i.getAttribute('type') === 'checkbox');
  assert.equal(box.hasAttribute('checked'), false, '"Remember my details" is unticked');
  assert.equal(fieldInput(after, 'Your full name').value, 'Sam Q. Example', 'this letter still has what was typed');
  await press(target, 'Write the letter');
  const post = calls.find((c) => c.key === 'POST /api/advocacy/requests/r1/letters');
  assert.equal(post.body.remember, false);
  assert.equal(post.body.sender.full_name, 'Sam Q. Example');
  page.unmount();
});

test('with no details saved there is nothing to forget', async () => {
  const { target } = await mounted({ profile: { ...PROFILE, full_name: '', saved: false } });
  await openNth(target, 0);
  await press(target, 'Write a second request');
  assert.equal(btn(q(target, '.adv-write'), 'Forget my saved details'), null);
  page.unmount();
});

/* --------------------------------------------------- note-carried-to-next-request */
test('a note typed on one request is not carried to the next request opened', async () => {
  const { target, calls } = await mounted();
  await openNth(target, 0);
  const inp = fieldInput(target, 'Note');
  inp.value = 'Called Example Valley Clinic records office, they said two weeks';
  inp.dispatch('input');
  await press(target, '← All requests');
  await openNth(target, 1);
  assert.equal(fieldInput(target, 'Note').value, '', 'a fresh note form on the other request');
  await press(target, 'Add note');
  assert.equal(writes(calls).length, 0, 'an empty note is not sent');
  page.unmount();
});

/* --------------------------- dismissed-gap-hidden-undeletable / received-record-stuck */
test('a held record BALM no longer finds says so and can be removed; one it still finds can be put back', async () => {
  const { target, calls } = await mounted({ dismissed: [
    held(K1, 'Visit note and after-visit summary', { gone: true }),
    held(K2, 'CT scan: the pictures and the report')] });
  assert.ok(target.textContent.includes('Marked as already held (2)'));
  assert.ok(target.textContent.includes('BALM no longer finds this missing.'));
  assert.equal(byLabel(target, 'Put back on the list: Visit note and after-visit summary'), null);
  byLabel(target, 'Remove: Visit note and after-visit summary').click(); await tick(); await tick();
  byLabel(target, 'Put back on the list: CT scan: the pictures and the report').click(); await tick(); await tick();
  assert.deepEqual(writes(calls).map((c) => [c.key, c.body]), [
    [`DELETE /api/advocacy/gaps/item-${K1.slice(-3)}`, undefined],
    ['POST /api/advocacy/gaps/restore', { key: K2 }]]);
  page.unmount();
});

test('a received record that is on no request can be put back on the list, or removed once BALM no longer finds it', async () => {
  const got = (key, what, over) => held(key, what, { status: 'received', received_on: '2026-03-20', ...over });
  const { target, calls } = await mounted({ received: [
    got(K1, 'Visit note and after-visit summary'),
    got(K2, 'CT scan: the pictures and the report', { gone: true }),
    got(K3, 'Synthetic discharge summary', { origin: 'manual' }),
    got('lab_results:' + 'd'.repeat(24), 'Lab results from this visit', { request_id: 'r1' })] });
  assert.ok(target.textContent.includes('Received (4)'));
  byLabel(target, 'Put back on the list: Visit note and after-visit summary').click(); await tick(); await tick();
  byLabel(target, 'Remove: CT scan: the pictures and the report').click(); await tick(); await tick();
  byLabel(target, 'Put back on the list: Synthetic discharge summary').click(); await tick(); await tick();
  assert.equal(byLabel(target, 'Put back on the list: Lab results from this visit'), null, 'changed on its request');
  assert.equal(byLabel(target, 'Remove: Lab results from this visit'), null);
  assert.deepEqual(writes(calls).map((c) => [c.key, c.body]), [
    ['POST /api/advocacy/gaps/restore', { key: K1 }],
    [`DELETE /api/advocacy/gaps/item-${K2.slice(-3)}`, undefined],
    ['POST /api/advocacy/gaps/restore', { key: K3 }]]);
  page.unmount();
});

test('the delete dialog says that records already received stay under Received', async () => {
  const { target } = await mounted();
  await openNth(target, 0);
  const asked = [];
  const real = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return false; };
  try { await press(target, 'Delete this request'); } finally { ui.confirmDialog = real; }
  assert.match(asked[0].body, /letters and its notes are deleted for good.*Timeline/);
  assert.match(asked[0].body, /Records it asked for that have not arrived go back on the “What is missing” list; ones marked received stay under Received\./);
  page.unmount();
});

/* ------------------- second request / disagreement / complaint / dates (model) */
const reqM = (over = {}) => reqOf('r1', 'Example Valley Clinic', over);
const kinds = (r) => m.letterChoices(r).map((c) => `${c.kind}${c.primary ? '*' : ''}`);

test('no second request is offered for a request that was answered', () => {
  assert.deepEqual(kinds(reqM({ status: 'received', closed_on: '2026-03-20' })), ['request', 'complaint']);
  assert.deepEqual(kinds(reqM({ status: 'refused' })), ['request', 'second', 'complaint']);
  assert.deepEqual(kinds(reqM({ status: 'partial' })), ['request', 'second', 'complaint']);
  assert.deepEqual(kinds(reqM({ kind: 'amendment', status: 'received' })), ['amendment', 'complaint']);
});

test('a statement of disagreement is offered only once the correction was denied', () => {
  assert.deepEqual(kinds(reqM({ kind: 'amendment', status: 'requested' })), ['amendment', 'second', 'complaint']);
  assert.deepEqual(kinds(reqM({ kind: 'amendment', status: 'requested', overdue: true })),
    ['amendment', 'second*', 'complaint']);
  assert.deepEqual(kinds(reqM({ kind: 'amendment', status: 'refused' })),
    ['amendment', 'second', 'disagreement*', 'complaint']);
});

test('the complaint form warns while the time limit has not passed', () => {
  const fmt = (d) => `<${d}>`;
  const early = m.letterHint('complaint', reqM({ due_on: '2026-04-09', days_left: 12 }), fmt);
  assert.match(early, /^The time limit has not passed yet: they have until <2026-04-09>\. /);
  assert.match(early, /The letter does not say they broke it/);
  assert.match(early, /Office for Civil Rights.*within 180 days/);
  for (const r of [reqM({ overdue: true, days_left: -3 }), reqM({ status: 'refused' }), reqM({ status: 'draft', due_on: '' })]) {
    assert.doesNotMatch(m.letterHint('complaint', r, fmt), /has not passed/, r.status);
  }
});

test('the day they got it cannot be a day still to come', () => {
  const v = m.validateSent({ sent_on: '2026-03-10', delivered_on: '2027-03-12' }, '2026-03-20');
  assert.equal(v.ok, false);
  assert.equal(v.errors.delivered_on, 'That day has not come yet.');
  assert.equal(m.validateSent({ sent_on: '2026-03-10', delivered_on: '2026-03-21' }, '2026-03-20').ok, true,
    'one day of slack for time zones, as for the day sent');
});

/* ------------------------------------------- review of 3 December 2026 (E41) */
test('the complaint form says an answered request alleges nothing until the person writes it in', () => {
  const fmt = (d) => `<${d}>`;
  for (const r of [reqM({ status: 'received', closed_on: '2026-03-20' }),
    reqM({ kind: 'amendment', status: 'received', closed_on: '2026-03-25' })]) {
    const hint = m.letterHint('complaint', r, fmt);
    assert.match(hint, /^This request was answered\. The letter says so and does not say they broke a rule; write in what they did wrong\. /);
    assert.match(hint, /Office for Civil Rights.*within 180 days/);
    assert.doesNotMatch(hint, /has not passed/);
  }
  for (const r of [reqM(), reqM({ status: 'refused' }), reqM({ status: 'partial' }), reqM({ overdue: true })]) {
    assert.doesNotMatch(m.letterHint('complaint', r, fmt), /was answered/, r.status);
  }
});

test('a record that cannot go back on the list says why, and nothing says "Back on the list"', async () => {
  const made = world({ received: [
    held(K1, 'Visit note and after-visit summary', { status: 'received', received_on: '2026-03-20' })] });
  const api = made.ctx.api;
  made.ctx.api = async (path, opts = {}) => {
    if (path !== '/api/advocacy/gaps/restore') return api(path, opts);
    made.calls.push({ key: 'POST /api/advocacy/gaps/restore', body: opts.body });
    throw Object.assign(new Error('BALM does not list this record as missing right now, so it cannot go back '
      + 'on the list; nothing was changed'), { code: 'bad_request' });
  };
  const target = new StubNode('div');
  await page.mount(target, made.ctx);
  const toasts = [];
  const real = ui.toast;
  ui.toast = (text, tone) => { toasts.push([text, tone]); return { close() {} }; };
  try {
    byLabel(target, 'Put back on the list: Visit note and after-visit summary').click();
    await tick(); await tick(); await tick();
  } finally { ui.toast = real; }
  assert.deepEqual(writes(made.calls).map((c) => c.key), ['POST /api/advocacy/gaps/restore']);
  assert.deepEqual(toasts, [['BALM does not list this record as missing right now, so it cannot go back on '
    + 'the list; nothing was changed.', 'fail']]);
  assert.ok(target.textContent.includes('Received (1)'), 'the record is still listed');
  assert.ok(!target.textContent.includes('Back on the list'));
  page.unmount();
});
