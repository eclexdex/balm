/* Advocacy page tests on the browser-strict kit DOM stub (no lane-local
 * stub: tests/js/kit/domstub.mjs). Synthetic data only.
 * Run: node --test tests/js/advocacy/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/advocacy/page.js')).default;

const K1 = 'visit_note:' + 'a'.repeat(24);
const K2 = 'lab_results:' + 'b'.repeat(24);
const K3 = 'imaging_report:' + 'c'.repeat(24);
const gap = (key, what, over = {}) => ({ key, kind: key.split(':')[0], origin: 'auto', what, line: `${what}.`,
  holder: 'Example Valley Clinic', holder_key: 'example valley clinic', date: '2026-03-03',
  why: 'Nothing is attached.', status: 'missing', item_id: null, request_id: null, drafted: false,
  received_on: '', link: null, note: '', source: { card: 'visit', id: 'v1' }, ...over });
const GAPS = [gap(K1, 'Visit note and after-visit summary'), gap(K2, 'Lab results from this visit'),
  gap(K3, 'Radiologist\'s report: CT scan (chest)', { holder: '', holder_key: '' })];
const item = (id, what, over = {}) => ({ id, key: `x:${id}`, what, date: '2026-03-03', received: false,
  received_on: '', link: null, origin: 'auto', ...over });
const request = (over = {}) => ({ id: 'r1', kind: 'access', status: 'requested', title: 'Records request',
  sent_on: '2026-03-10', sent_how: 'mail', delivered_on: '', extended: false, due_on: '2026-04-09', closed_on: '',
  response_days: 30, extension_days: 30, days_left: 12, overdue: false,
  holder: { name: 'Example Valley Clinic', address: '1 Sample Road' }, delivery: 'email', amendment: null,
  extension: null, refusal: null, items: [item('i1', 'Visit note and after-visit summary'), item('i2', 'Lab results from this visit')],
  n_items: 2, n_received: 0, letters: [], history: [], created: '', updated: '', ...over });
const LETTER = { id: 'l1', request_id: 'r1', kind: 'request', title: 'Records request', letter_date: '2026-03-10',
  text: 'Sam Q. Example\n[Your date of birth]\n\nI am asking for copies of my own health records.\n', to_fill: ['[Your date of birth]'] };

function overviewOf(over = {}) {
  return { today: '2026-03-28', gaps: GAPS,
    groups: [{ holder: 'Example Valley Clinic', holder_key: 'example valley clinic', keys: [K1, K2] },
      { holder: '', holder_key: '', keys: [K3] }],
    dismissed: [], received: [], requests: [],
    summary: { requests: 0, overdue: 0, waiting: 0, drafts: 0, received: 0, refused: 0 },
    sources: { visit: 'ok', imaging: 'ok', labs: 'ok', records: 'ok', meds: 'ok', careteam: 'ok' },
    holders: [{ name: 'Example Valley Clinic', address: '1 Sample Road\nExampletown, ST 00000' }],
    profile: { full_name: 'Sam Q. Example', date_of_birth: '', address: '', phone: '', email: '', record_number: '', saved: true },
    note: '"Missing" means BALM could not find it here. It never means a test was not done, or that anything is wrong.',
    law: 'x', not_advice: 'y', ...over };
}

const err = (code, status, message = '') => { const e = new Error(message || code); e.code = code; e.status = status; e.message = message; return e; };

/** A small stand-in for /api/advocacy: answers from `world`, records every call. */
function makeCtx(world = {}) {
  const w = { overview: overviewOf(), request: request(), fail: {}, ...world };
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    const key = `${opts.method || 'GET'} ${path}`;
    if (w.fail[key]) throw w.fail[key];
    if (key === 'GET /api/advocacy/overview') return w.overview;
    if (key === 'GET /api/advocacy/history') return { entries: w.history || [] };
    if (key === 'GET /api/advocacy/linkable') return { items: [{ card: 'records', id: 'doc1', label: 'Visit note scan', date: '2026-03-25' }] };
    if (key === 'POST /api/advocacy/gaps') return { gap: { id: 'g9', ...opts.body } };
    if (key === 'POST /api/advocacy/gaps/dismiss' || key === 'POST /api/advocacy/gaps/restore') return { gap: { key: opts.body.key } };
    if (key === 'POST /api/advocacy/requests') {
      w.request = request({ status: 'draft', kind: opts.body.kind, sent_on: '', due_on: '', days_left: null,
        holder: opts.body.holder, amendment: opts.body.amendment || null,
        items: opts.body.kind === 'amendment' ? [] : w.request.items });
      return { request: w.request };
    }
    if (key === 'GET /api/advocacy/requests/r1') return { request: w.request };
    if (key === 'PATCH /api/advocacy/requests/r1') { w.request = { ...w.request, ...opts.body }; return { request: w.request }; }
    if (key === 'DELETE /api/advocacy/requests/r1') return { deleted: 'r1', letters_deleted: 0, timeline_removed: 2 };
    if (key === 'POST /api/advocacy/requests/r1/sent') {
      w.request = { ...w.request, status: 'requested', ...opts.body, due_on: '2026-04-09', days_left: 12 };
      return { request: w.request };
    }
    if (key === 'POST /api/advocacy/requests/r1/extension') {
      w.request = { ...w.request, extended: opts.body.extended !== false, due_on: '2026-05-09' };
      return { request: w.request };
    }
    if (key === 'POST /api/advocacy/requests/r1/status') { w.request = { ...w.request, status: opts.body.status }; return { request: w.request }; }
    if (key.startsWith('POST /api/advocacy/requests/r1/items/')) return { request: w.request };
    if (key === 'POST /api/advocacy/requests/r1/notes') return { request: w.request };
    if (key === 'POST /api/advocacy/requests/r1/letters') {
      const lt = { ...LETTER, kind: opts.body.kind };
      w.request = { ...w.request, letters: [lt] };
      return { letter: lt, request: w.request };
    }
    if (key === 'PATCH /api/advocacy/letters/l1') return { letter: { ...LETTER, text: opts.body.text, to_fill: [] } };
    throw new Error(`unexpected ${key}`);
  };
  return { ctx: { api, upload: async () => ({}), nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls, w };
}

async function mounted(world) {
  const made = makeCtx(world);
  const target = new StubNode('div');
  await page.mount(target, made.ctx);
  return { target, ...made };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function press(root, text) {
  const b = btn(root, text);
  assert.ok(b, `button "${text}" is on the page`);
  b.click();
  await tick();
  await tick();
}
function fieldOf(root, label) {
  const f = qa(root, '.field').find((x) => q(x, 'label').textContent === label);
  assert.ok(f, `field "${label}" is on the page`);
  return f;
}
function type(root, label, value) {
  const f = fieldOf(root, label);
  const input = q(f, 'input') || q(f, 'textarea') || q(f, 'select');
  input.value = value;
  input.dispatch(input.tagName === 'SELECT' ? 'change' : 'input');
  return input;
}
const writes = (calls) => calls.filter((c) => c.method !== 'GET');
async function openRequest(world) {
  const m = await mounted({ ...world, overview: overviewOf({ requests: [world.request || request()],
    summary: { requests: 1, overdue: 0, waiting: 1, drafts: 0, received: 0, refused: 0 }, ...(world.ov || {}) }) });
  qa(m.target, '.adv-req')[0].dispatch('keydown', { key: 'Enter' });
  await tick();
  return m;
}

/* ------------------------------------------------------------- the top */
test('the top says what the card is for, what to do first, and where the rules come from', async () => {
  const { target, calls } = await mounted();
  assert.equal(q(target, 'h1').textContent, 'Advocacy');
  assert.match(q(target, '.adv-intro').textContent, /^Get your own records, and put things on the record\./);
  assert.match(q(target, '.adv-start').textContent, /^Start here: 3 records look missing\. Tick what you want/);
  assert.equal(q(target, '.adv-law').textContent,
    'This uses United States federal rules; your state may give you more. This is not legal advice.');
  assert.deepEqual(calls.map((c) => c.path), ['/api/advocacy/overview']);
  assert.equal(qa(target, '.badge.fail').length, 0);
  assert.ok(q(target, '.lane-advocacy'), 'styles are scoped under the lane class');
  assert.ok(target.textContent.includes('never means a test was not done'));
  for (const jargon of ['covered entity', 'PHI', 'designated record set', 'gap_key', 'undefined', 'null']) {
    assert.equal(target.textContent.includes(jargon), false, jargon);
  }
});

test('what is missing is grouped by who holds it, each record with its date, reason and status', async () => {
  const { target } = await mounted();
  const groups = qa(target, '.adv-group');
  assert.equal(groups.length, 2);
  assert.equal(q(groups[0], 'h3').textContent, 'Example Valley Clinic');
  assert.equal(q(groups[1], 'h3').textContent, 'Holder not named yet');
  assert.ok(groups[1].textContent.includes('You name the holder when you start the request'));
  const rows = qa(groups[0], '.adv-gap');
  assert.equal(rows.length, 2);
  assert.equal(q(rows[0], '.adv-gap-what').textContent, 'Visit note and after-visit summary');
  assert.ok(rows[0].textContent.includes('Mar 3, 2026') && rows[0].textContent.includes('Nothing is attached.'));
  assert.equal(q(rows[0], '.badge').textContent, 'Missing');
  const box = q(rows[0], 'input');
  assert.equal(box.getAttribute('type'), 'checkbox');
  assert.equal(q(rows[0], 'label').getAttribute('for'), box.getAttribute('id'), 'the words are the label of the tick box');
  assert.equal(qa(target, 'button').filter((b) => b.textContent === 'Write the request letter').length, 2);
});

test('an empty account gets one clear first step and no row of zeros', async () => {
  const { target } = await mounted({ overview: overviewOf({ gaps: [], groups: [] }) });
  assert.ok(target.textContent.includes('Nothing looks missing'));
  assert.equal(qa(target, '.badge').length, 0);
  assert.match(q(target, '.adv-start').textContent, /if you know a record is missing, add it/);
  assert.ok(btn(target, 'Add something that is missing') && btn(target, 'Ask for a correction'));
  assert.equal(qa(target, '.adv-req').length, 0);
});

test('a card that could not be read is named; a failed load is said plainly', async () => {
  const a = await mounted({ overview: overviewOf({ sources: { visit: 'ok', imaging: 'unavailable', labs: 'off' } }) });
  assert.match(q(a.target, '.degraded').textContent, /Could not read Imaging just now, so the list of what is missing may be short/);
  const b = await mounted({ fail: { 'GET /api/advocacy/overview': err('internal', 500) } });
  assert.match(q(b.target, '.degraded').textContent, /^That did not work/);
  assert.equal(qa(b.target, '.adv-group').length, 0);
  assert.equal(q(b.target, '.adv-start').textContent, '');
});

/* --------------------------------------------------------- start a request */
test('writing the letter: the holder is confirmed first, the ticked records are sent by key, and the letter form opens', async () => {
  const { target, calls } = await mounted();
  qa(target, '.adv-gap input')[1].dispatch('change'); // tick the lab results only
  await press(target, 'Write the request letter');
  const form = q(target, '.adv-startform');
  assert.ok(form, 'the start form is open in that group');
  assert.equal(q(fieldOf(form, 'Clinic, hospital or office that holds these records'), 'input').value, 'Example Valley Clinic');
  assert.equal(q(fieldOf(form, 'Address of its medical records office'), 'textarea').value,
    '1 Sample Road\nExampletown, ST 00000', 'the address typed last time, never a looked-up one');
  assert.equal(writes(calls).length, 0, 'nothing is saved until the person says so');
  await press(target, 'Start the request');
  assert.deepEqual(writes(calls)[0], { path: '/api/advocacy/requests', method: 'POST', body: {
    kind: 'access', holder: { name: 'Example Valley Clinic', address: '1 Sample Road\nExampletown, ST 00000' },
    gap_keys: [K2], item_ids: [] } });
  assert.ok(q(target, '.adv-write'), 'the request opens on "write the letter"');
  assert.ok(target.textContent.includes('Records request: Example Valley Clinic'));
  assert.ok(target.textContent.includes('The letter has not been sent, so no clock is running.'));
});

test('a holder with no name must be named before a request is started', async () => {
  const { target, calls } = await mounted();
  qa(target, 'button').filter((b) => b.textContent === 'Write the request letter')[1].click();
  await tick();
  await press(target, 'Start the request');
  assert.equal(writes(calls).length, 0);
  assert.equal(q(target, '.adv-err').textContent, 'Name the clinic, hospital or office that holds the records.');
  type(target, 'Clinic, hospital or office that holds these records', 'Example Imaging Center');
  await press(target, 'Start the request');
  assert.deepEqual(writes(calls)[0].body, { kind: 'access', holder: { name: 'Example Imaging Center', address: '' },
    gap_keys: [K3], item_ids: [] });
});

test('"I already have this" sends the key, reloads, and the record can be put back', async () => {
  const { target, calls, w } = await mounted();
  w.overview = overviewOf({ gaps: GAPS.slice(1), groups: [{ holder: 'Example Valley Clinic', holder_key: 'example valley clinic', keys: [K2] }, { holder: '', holder_key: '', keys: [K3] }],
    dismissed: [{ ...GAPS[0], status: 'dismissed', item_id: 'i7' }] });
  const mine = qa(target, 'button').find((b) => b.getAttribute('aria-label') === 'I already have this: Visit note and after-visit summary');
  mine.click(); await tick(); await tick();
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/gaps/dismiss', method: 'POST', body: { key: K1 } }]);
  assert.equal(calls.filter((c) => c.path === '/api/advocacy/overview').length, 2);
  assert.equal(qa(target, '.adv-group .adv-gap').length, 2);
  assert.ok(target.textContent.includes('Marked as already held (1)'));
  await press(target, 'Put back on the list');
  assert.deepEqual(writes(calls)[1], { path: '/api/advocacy/gaps/restore', method: 'POST', body: { key: K1 } });
});

test('adding something by hand: an empty entry is stopped before the network, a real one is sent as typed', async () => {
  const { target, calls } = await mounted();
  await press(target, 'Add something that is missing');
  await press(target, 'Add to the list');
  assert.equal(writes(calls).length, 0);
  assert.equal(q(target, '.adv-err').textContent, 'Say what is missing.');
  type(target, 'What is missing', 'Ultrasound from the emergency room');
  type(target, 'Who holds it', 'Example General Hospital');
  type(target, 'Date, if you know it', '2026-02-02');
  await press(target, 'Add to the list');
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/gaps', method: 'POST', body: {
    what: 'Ultrasound from the emergency room', holder: 'Example General Hospital', date: '2026-02-02', note: '' } }]);
  assert.equal(q(target, '.adv-gapform'), null, 'the form closes after a save');
});

test('a refused save stays next to the form, in plain words, with what was typed', async () => {
  const { target } = await mounted({ fail: { 'POST /api/advocacy/gaps': err('consent_required', 409, 'store') } });
  await press(target, 'Add something that is missing');
  type(target, 'What is missing', 'Discharge summary');
  await press(target, 'Add to the list');
  assert.match(q(target, '.adv-formerr').textContent, /^Storing is switched off in your account/);
  assert.equal(q(fieldOf(target, 'What is missing'), 'input').value, 'Discharge summary');
});

/* ------------------------------------------------------------ one request */
test('requests are listed with their clock; an overdue one says so and leads the top of the page', async () => {
  const late = request({ days_left: -23, overdue: true });
  const { target } = await mounted({ overview: overviewOf({ requests: [late, request({ id: 'r2', status: 'received', closed_on: '2026-03-20', days_left: null })],
    summary: { requests: 2, overdue: 1, waiting: 0, drafts: 0, received: 1, refused: 0 } }) });
  assert.match(q(target, '.adv-start').textContent, /^Start here: 1 request is past the time limit/);
  assert.deepEqual(qa(target, '.cluster .badge').slice(0, 2).map((b) => b.textContent), ['Overdue: 1', 'Received: 1']);
  const row = qa(target, '.adv-req')[0];
  assert.ok(row.textContent.includes('23 days overdue. The records were due by Apr 9, 2026.'));
  assert.equal(q(row, '.badge').textContent, 'Overdue');
  assert.ok(q(row, '.badge').classList.contains('fail'));
  assert.equal(row.getAttribute('role'), 'button');
  assert.equal(row.getAttribute('tabindex'), '0');
  assert.ok(target.textContent.includes('Finished (1)'));
});

test('a request shows how the due date was counted and what can be done next', async () => {
  const { target } = await openRequest({});
  assert.ok(target.textContent.includes('The records are due by Apr 9, 2026: 12 days left.'));
  assert.ok(target.textContent.includes('30 days from the day you sent it (Mar 10, 2026). The rule counts from the day they receive it'));
  for (const label of ['Write a second request', 'Draft a complaint', 'Correct the sent date', 'They asked for more time',
    'Everything arrived', 'They refused', 'Delete this request']) assert.ok(btn(target, label), label);
  assert.equal(btn(target, 'Reopen'), null);
  assert.equal(qa(target, '.adv-gap-plain').length, 2);
});

test('mark as sent: the date and the way it went are checked, sent, and the due date is said back', async () => {
  const draft = request({ status: 'draft', sent_on: '', due_on: '', days_left: null, letters: [LETTER] });
  const { target, calls } = await openRequest({ request: draft });
  await press(target, 'Mark as sent');
  assert.equal(q(fieldOf(target, 'Day you sent it'), 'input').value, '2026-03-28', 'today, as the server counts it');
  assert.ok(target.textContent.includes('They have 30 days from the day they receive it.'));
  type(target, 'Day you sent it', '2026-04-30');
  await press(target, 'Save');
  assert.equal(writes(calls).length, 0);
  assert.equal(q(target, '.adv-err').textContent, 'That day has not come yet.');
  type(target, 'Day you sent it', '2026-03-10');
  type(target, 'How you sent it', 'certified_mail');
  await press(target, 'Save');
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/requests/r1/sent', method: 'POST',
    body: { sent_on: '2026-03-10', sent_how: 'certified_mail' } }]);
  assert.ok(document.body.textContent.includes('An answer is due by Apr 9, 2026; it also shows on your Timeline.'));
});

test('the one extension, a refusal, and everything arriving each go to their own route', async () => {
  const { target, calls } = await openRequest({});
  await press(target, 'They asked for more time');
  assert.ok(target.textContent.includes('one extension of up to 30 days') && target.textContent.includes('There is no second extension.'));
  type(target, 'What they said', 'Records are off site');
  await press(target, 'Count the extension');
  assert.deepEqual(writes(calls)[0], { path: '/api/advocacy/requests/r1/extension', method: 'POST',
    body: { extended: true, noted_on: '2026-03-28', note: 'Records are off site' } });
  assert.ok(btn(target, 'Remove the extension'), 'no second extension is offered');
  assert.equal(btn(target, 'They asked for more time'), null);
  await press(target, 'They refused');
  assert.ok(target.textContent.includes('A refusal must be in writing and say why. Where you have a right to have it reviewed, it must say how.'));
  await press(target, 'Save');
  assert.deepEqual(writes(calls)[1], { path: '/api/advocacy/requests/r1/status', method: 'POST',
    body: { status: 'refused', on: '2026-03-28', note: '' } });
  assert.ok(btn(target, 'Reopen'));
  await press(target, 'Reopen');
  assert.deepEqual(writes(calls)[2].body, { status: 'requested' });
});

test('a record that arrives is marked received and can be linked to what was uploaded', async () => {
  const { target, calls } = await openRequest({});
  const mark = qa(target, 'button').find((b) => b.getAttribute('aria-label') === 'Mark received: Visit note and after-visit summary');
  mark.click(); await tick(); await tick();
  assert.ok(calls.some((c) => c.path === '/api/advocacy/linkable'), 'choices are loaded when first needed');
  const options = qa(fieldOf(target, 'Link it to something you uploaded'), 'option').map((o) => o.textContent);
  assert.deepEqual(options, ['Do not link it', 'Records: Visit note scan (Mar 25, 2026)']);
  type(target, 'Day it arrived', '2026-03-26');
  type(target, 'Link it to something you uploaded', '0');
  await press(target, 'Save');
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/requests/r1/items/i1/received', method: 'POST',
    body: { received: true, received_on: '2026-03-26', link: { card: 'records', id: 'doc1', label: 'Visit note scan' } } }]);
});

test('a note is dated and sent; an empty one is not', async () => {
  const { target, calls } = await openRequest({ request: request({ history: [
    { id: 'h1', kind: 'sent', day: '2026-03-10', text: 'Marked as sent: March 10, 2026, by mail.' }] }) });
  assert.ok(q(target, '.adv-history').textContent.includes('Marked as sent: March 10, 2026, by mail.'));
  await press(target, 'Add note');
  assert.equal(writes(calls).length, 0);
  type(target, 'Note', 'Spoke to the records office, they said two weeks');
  await press(target, 'Add note');
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/requests/r1/notes', method: 'POST',
    body: { text: 'Spoke to the records office, they said two weeks', on: '2026-03-28' } }]);
});

test('deleting a request asks first, with a danger dialog that says what goes', async () => {
  const { target, calls } = await openRequest({});
  const asked = [];
  const real = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return asked.length > 1; };
  try {
    await press(target, 'Delete this request');
    assert.equal(writes(calls).length, 0, 'saying no deletes nothing');
    await press(target, 'Delete this request');
  } finally { ui.confirmDialog = real; }
  assert.ok(asked[0].danger && /letters and its notes are deleted for good.*Timeline/.test(asked[0].body));
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/requests/r1', method: 'DELETE', body: undefined }]);
});

/* ---------------------------------------------------------------- letters */
test('writing a letter: your details and their address go in, and the letter opens ready to edit', async () => {
  const draft = request({ status: 'draft', sent_on: '', due_on: '', days_left: null });
  const { target, calls } = await openRequest({ request: draft });
  await press(target, 'Write the request letter');
  const panel = q(target, '.adv-write');
  assert.equal(q(fieldOf(panel, 'Your full name'), 'input').value, 'Sam Q. Example', 'filled from the saved details');
  assert.ok(panel.textContent.includes('BALM never looks up or guesses an address') === false, 'placeholder text is not page text');
  assert.equal(q(fieldOf(panel, 'Address of its medical records office'), 'textarea').getAttribute('placeholder').includes('never looks up or guesses'), true);
  type(panel, 'Your date of birth', '1970-01-02');
  type(panel, 'Address of its medical records office', '2 New Road');
  type(panel, 'How should they send the records?', 'paper');
  await press(target, 'Write the letter');
  assert.deepEqual(writes(calls), [
    { path: '/api/advocacy/requests/r1', method: 'PATCH', body: { holder: { name: 'Example Valley Clinic', address: '2 New Road' }, delivery: 'paper' } },
    { path: '/api/advocacy/requests/r1/letters', method: 'POST', body: { kind: 'request', remember: true, disagree: '',
      sender: { full_name: 'Sam Q. Example', date_of_birth: '1970-01-02', address: '', phone: '', email: '', record_number: '' } } },
  ]);
  const editor = q(target, '.adv-editor');
  assert.ok(editor, 'the letter is open');
  assert.equal(q(editor, 'textarea').value, LETTER.text);
  assert.equal(q(editor, '.adv-tofill').textContent, 'Still to fill in before you send it: [Your date of birth]');
  assert.ok(editor.textContent.includes('no AI wrote it'));
  assert.ok(editor.textContent.includes('This is not legal advice.'));
});

test('a saved letter downloads as a printable page or as text; edits must be saved first', async () => {
  const { target, calls } = await openRequest({ request: request({ letters: [LETTER] }) });
  await press(target, 'Open');
  const editor = q(target, '.adv-editor');
  const links = qa(editor, 'a');
  assert.deepEqual(links.map((a) => [a.textContent, a.getAttribute('href'), a.hasAttribute('download')]), [
    ['Download to print', '/api/advocacy/letters/l1/file?format=html', true],
    ['Download as text', '/api/advocacy/letters/l1/file?format=txt', true]]);
  assert.ok(btn(editor, 'Print'));
  const ta = q(editor, 'textarea');
  ta.value = LETTER.text.replace('[Your date of birth]', 'January 2, 1970');
  ta.dispatch('input');
  assert.equal(qa(editor, 'a').length, 0, 'no download of text that is not saved');
  assert.equal(btn(editor, 'Print'), null);
  assert.equal(q(editor, '.adv-tofill'), null, 'nothing left to fill in');
  assert.ok(editor.textContent.includes('Save your changes to download or print them.'));
  await press(target, 'Save changes');
  assert.deepEqual(writes(calls), [{ path: '/api/advocacy/letters/l1', method: 'PATCH', body: { text: ta.value } }]);
  assert.equal(qa(q(target, '.adv-editor'), 'a').length, 2, 'downloads are back for the saved text');
});

test('print puts only the letter text in the printout and cleans up after', async () => {
  const { target } = await openRequest({ request: request({ letters: [LETTER] }) });
  await press(target, 'Open');
  const seen = [];
  globalThis.window = { print() { seen.push(document.body.classList.contains('adv-printing')); },
    addEventListener(type, fn) { this.after = fn; } };
  try {
    await press(target, 'Print');
    assert.deepEqual(seen, [true], 'the page is in print mode while the dialog is open');
    assert.equal(q(target, '.adv-printout').textContent, LETTER.text);
    globalThis.window.after();
    assert.equal(document.body.classList.contains('adv-printing'), false);
  } finally { delete globalThis.window; }
});

test('second request and complaint are offered once the letter is sent, with what each is for', async () => {
  const late = request({ days_left: -5, overdue: true });
  const { target, calls } = await openRequest({ request: late });
  assert.ok(btn(target, 'Write a second request').classList.contains('btn-primary'), 'the next step when overdue');
  await press(target, 'Draft a complaint');
  const panel = q(target, '.adv-write');
  assert.ok(panel.textContent.includes('HHS Office for Civil Rights') && panel.textContent.includes('within 180 days'));
  assert.equal(qa(panel, '.field').some((f) => q(f, 'label').textContent === 'How should they send the records?'), false);
  await press(target, 'Write the letter');
  assert.deepEqual(writes(calls).map((c) => [c.path, c.body.kind]), [['/api/advocacy/requests/r1/letters', 'complaint']]);
});

/* ------------------------------------------------- put it on the record */
test('asking for a correction: the form is checked, sent as an amendment request, and opens on its letter', async () => {
  const { target, calls } = await mounted();
  await press(target, 'Ask for a correction');
  assert.ok(target.textContent.includes('They have 60 days to answer.'));
  await press(target, 'Start this request');
  assert.equal(writes(calls).length, 0);
  assert.ok(qa(target, '.adv-err').length >= 3);
  type(target, 'Clinic, hospital or office that keeps the record', 'Example Valley Clinic');
  type(target, 'Which record', 'Problem list');
  type(target, 'What it says now', 'Allergy to examplicillin');
  type(target, 'What it should say', 'No known drug allergies');
  type(target, 'Why', 'I have taken it without a reaction.');
  await press(target, 'Start this request');
  assert.deepEqual(writes(calls)[0], { path: '/api/advocacy/requests', method: 'POST', body: {
    kind: 'amendment', holder: { name: 'Example Valley Clinic', address: '' },
    amendment: { mode: 'correction', record: 'Problem list', record_date: '', current: 'Allergy to examplicillin',
      proposed: 'No known drug allergies', reason: 'I have taken it without a reaction.', tell: '' } } });
  assert.ok(target.textContent.includes('Correction request: Example Valley Clinic'));
  assert.ok(target.textContent.includes('The correction you asked for'));
  assert.ok(q(target, '.adv-write'), 'its letter form is open');
});

test('adding a statement asks for the statement, not for "what it says now"', async () => {
  const { target } = await mounted();
  await press(target, 'Add my statement to the record');
  assert.ok(qa(target, '.field').some((f) => q(f, 'label').textContent === 'The statement you want added'));
  assert.equal(qa(target, '.field').some((f) => q(f, 'label').textContent === 'What it says now'), false);
  await press(target, '← Back');
  assert.ok(btn(target, 'Ask for a correction'), 'back on the overview');
});

/* ---------------------------------------------------------------- history */
test('the history is loaded when asked for and lists each step with its date', async () => {
  const { target, calls } = await mounted({ history: [
    { id: 'h2', kind: 'letter', day: '2026-03-11', text: 'Letter written: Records request' },
    { id: 'h1', kind: 'request_created', day: '2026-03-10', text: 'Records request started for Example Valley Clinic (2 records)' }] });
  assert.equal(calls.some((c) => c.path === '/api/advocacy/history'), false);
  await press(target, 'Show the history');
  const rows = qa(target, '.adv-history li');
  assert.deepEqual(rows.map((r) => r.textContent), ['Mar 11, 2026Letter written: Records request',
    'Mar 10, 2026Records request started for Example Valley Clinic (2 records)']);
});

/* ------------------------------------------------------------- lifecycle */
test('unmount stops the page: no render after it, print mode cleared', async () => {
  const { ctx } = makeCtx();
  const target = new StubNode('div');
  const pending = page.mount(target, ctx);
  page.unmount();
  await pending;
  assert.equal(target.textContent.includes('Example Valley Clinic'), false, 'the late answer is not drawn');
  assert.equal(document.body.classList.contains('adv-printing'), false);
});

test('the stylesheet is layout only, scoped to the lane, with print rules behind the print flag', () => {
  const css = readFileSync(new URL('../../../static/lanes/advocacy/page.css', import.meta.url), 'utf8');
  const body = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const print = body.slice(body.indexOf('@media print'));
  const screen = body.slice(0, body.indexOf('@media print'));
  for (const sel of screen.match(/^[^@{}\n][^{}]*(?=\{)/gm) || []) {
    for (const part of sel.split(',')) assert.match(part.trim(), /^\.lane-advocacy\b/, part);
  }
  for (const sel of print.match(/^\s+[^@{}\n][^{}]*(?=\{)/gm) || []) {
    for (const part of sel.split(',')) assert.match(part.trim(), /^body\.adv-printing\b/, part);
  }
  assert.equal(/(^|[^-])color\s*:|background|box-shadow|border-radius/.test(screen), false, 'no colours or chrome of its own');
  assert.equal(/#[0-9a-fA-F]{3,8}\b|rgb\(|oklch\(/.test(screen), false);
  assert.match(screen, /@media \(max-width: 560px\)/);
});
