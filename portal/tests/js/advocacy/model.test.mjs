/* Advocacy page model: pure functions. Synthetic data only.
 * Run: node --test tests/js/advocacy/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as m from '../../../static/lanes/advocacy/model.js';

const gap = (over = {}) => ({ key: 'visit_note:' + 'a'.repeat(24), kind: 'visit_note', origin: 'auto',
  what: 'Visit note and after-visit summary', holder: 'Example Valley Clinic', holder_key: 'example valley clinic',
  date: '2026-03-03', why: 'No file.', status: 'missing', item_id: null, request_id: null, drafted: false, ...over });
const req = (over = {}) => ({ id: 'r1', kind: 'access', status: 'requested', sent_on: '2026-03-10',
  sent_how: 'mail', delivered_on: '', extended: false, due_on: '2026-04-09', closed_on: '', days_left: 12,
  overdue: false, response_days: 30, holder: { name: 'Example Valley Clinic', address: '' }, letters: [], ...over });
const fmt = (d) => `<${d}>`;

test('dates: real calendar days, the person\'s own today, and day arithmetic', () => {
  assert.equal(m.isIsoDate('2026-02-28'), true);
  for (const bad of ['2026-02-30', '03/10/2026', '', null, 20260310]) assert.equal(m.isIsoDate(bad), false, String(bad));
  assert.equal(m.today(new Date(2026, 10, 9, 23, 30)), '2026-11-09', 'local day, not the UTC day');
  assert.equal(m.addDays('2026-01-31', 30), '2026-03-02');
  assert.equal(m.addDays('2028-01-31', 30), '2028-03-01');
  assert.equal(m.addDays('nope', 1), '');
  assert.equal(m.daysBetween('2026-03-10', '2026-04-09'), 30);
  assert.equal(m.daysBetween('2026-04-10', '2026-04-09'), -1);
  assert.equal(m.daysBetween('x', '2026-04-09'), null);
});

test('due date mirrors the server: 30 days for copies, 60 for a correction, one 30-day extension', () => {
  assert.equal(m.dueDate('access', '2026-03-10'), '2026-04-09');
  assert.equal(m.dueDate('access', '2026-03-10', '2026-03-14'), '2026-04-13');
  assert.equal(m.dueDate('access', '2026-03-10', '', true), '2026-05-09');
  assert.equal(m.dueDate('amendment', '2026-03-10'), '2026-05-09');
  assert.equal(m.dueDate('amendment', '2026-03-10', '', true), '2026-06-08');
  assert.deepEqual(m.RESPONSE_DAYS, { access: 30, amendment: 60 });
  assert.equal(m.EXTENSION_DAYS, 30);
});

test('the clock sentence says what is due, when, and how far off', () => {
  assert.equal(m.clockText(req(), fmt), 'The records are due by <2026-04-09>: 12 days left.');
  assert.equal(m.clockText(req({ days_left: 1 }), fmt), 'The records are due by <2026-04-09>: 1 day left.');
  assert.equal(m.clockText(req({ days_left: 0 }), fmt), 'The records are due today (<2026-04-09>).');
  assert.equal(m.clockText(req({ days_left: -23, overdue: true }), fmt), '23 days overdue. The records were due by <2026-04-09>.');
  assert.equal(m.clockText(req({ days_left: -1, overdue: true }), fmt), '1 day overdue. The records were due by <2026-04-09>.');
  assert.equal(m.clockText(req({ status: 'draft', due_on: '', days_left: null }), fmt), 'The letter has not been sent, so no clock is running.');
  assert.equal(m.clockText(req({ status: 'received', closed_on: '2026-03-30' }), fmt), 'Received <2026-03-30>.');
  assert.equal(m.clockText(req({ status: 'refused', closed_on: '2026-03-30' }), fmt), 'Refused <2026-03-30>.');
  const am = { kind: 'amendment' };
  assert.equal(m.clockText(req({ ...am, days_left: 40 }), fmt), 'An answer is due by <2026-04-09>: 40 days left.');
  assert.equal(m.clockText(req({ ...am, days_left: -2 }), fmt), '2 days overdue. An answer was due by <2026-04-09>.');
  assert.equal(m.clockText(req({ ...am, status: 'received', closed_on: '2026-03-30' }), fmt), 'Accepted <2026-03-30>.');
  assert.equal(m.clockText(req({ ...am, status: 'refused', closed_on: '' }), fmt), 'Denied.');
  assert.equal(m.clockText(null), '');
});

test('the clock basis says where the count starts, and warns about mail', () => {
  assert.equal(m.clockBasis(req(), fmt),
    '30 days from the day you sent it (<2026-03-10>). The rule counts from the day they receive it, so allow a few days for mail.');
  assert.equal(m.clockBasis(req({ delivered_on: '2026-03-14', extended: true }), fmt),
    '30 days from the day they got it (<2026-03-14>), plus the one 30-day extension they asked for.');
  assert.equal(m.clockBasis(req({ kind: 'amendment', response_days: 60 }), fmt).startsWith('60 days from'), true);
  assert.equal(m.clockBasis(req({ sent_on: '' })), '');
});

test('status words and tones for requests and for gaps', () => {
  assert.deepEqual(['draft', 'requested', 'partial', 'received', 'refused'].map((status) => m.requestStatusLabel(req({ status }))),
    ['Letter not sent', 'Requested', 'Partly received', 'Received', 'Refused']);
  assert.deepEqual(['draft', 'requested', 'partial', 'received', 'refused'].map((status) => m.requestStatusLabel(req({ kind: 'amendment', status }))),
    ['Letter not sent', 'Sent', 'Partly accepted', 'Accepted', 'Denied']);
  assert.equal(m.requestTone(req({ overdue: true })), 'fail');
  assert.equal(m.requestTone(req({ status: 'received' })), 'pass');
  assert.equal(m.requestTone(req({ status: 'refused' })), 'fail');
  assert.equal(m.requestTone(req({ status: 'draft' })), 'hold');
  assert.equal(m.requestTone(req()), 'run');
  assert.equal(m.gapStatusLabel(gap()), 'Missing');
  assert.equal(m.gapStatusLabel(gap({ drafted: true, request_id: 'r1' })), 'Letter not sent');
  assert.deepEqual(['requested', 'received', 'refused', 'dismissed'].map((status) => m.gapStatusLabel(gap({ status }))),
    ['Requested', 'Received', 'Refused', 'Already held']);
  assert.deepEqual(['missing', 'requested', 'received', 'refused'].map((status) => m.gapTone(gap({ status }))),
    ['hold', 'run', 'pass', 'fail']);
  assert.equal(m.canRequest(gap()), true);
  assert.equal(m.canRequest(gap({ request_id: 'r1', drafted: true })), false, 'already on a letter');
  assert.equal(m.canRequest(gap({ status: 'requested', request_id: 'r1' })), false);
  assert.equal(m.canRequest(null), false);
});

test('gaps group by holder in the server\'s order; unnamed holders are titled plainly', () => {
  const a = gap(); const b = gap({ key: 'lab_results:' + 'b'.repeat(24), what: 'Lab results' });
  const c = gap({ key: 'manual:' + 'c'.repeat(24), holder: '', holder_key: '', origin: 'manual', item_id: 'i9' });
  const ov = { gaps: [a, b, c], groups: [
    { holder: 'Example Valley Clinic', holder_key: 'example valley clinic', keys: [a.key, b.key, 'gone:' + '0'.repeat(24)] },
    { holder: '', holder_key: '', keys: [c.key] }, { holder: 'Empty', holder_key: 'empty', keys: [] }] };
  const groups = m.groupGaps(ov);
  assert.deepEqual(groups.map((g) => [m.groupTitle(g), g.gaps.length]), [['Example Valley Clinic', 2], ['Holder not named yet', 1]]);
  assert.deepEqual(m.groupGaps(null), []);
});

test('request payload: ticked gaps, or every open one; tracked items go by id', () => {
  const a = gap(); const b = gap({ key: 'lab_results:' + 'b'.repeat(24) });
  const c = gap({ key: 'manual:' + 'c'.repeat(24), origin: 'manual', item_id: 'i9' });
  const d = gap({ key: 'referral:' + 'd'.repeat(24), status: 'requested', request_id: 'r1' });
  const group = { holder: 'Example Valley Clinic', gaps: [a, b, c, d] };
  assert.deepEqual(m.requestPayload(group, new Set(), { name: ' Example Valley Clinic ', address: ' 1 Sample Road ' }), {
    kind: 'access', holder: { name: 'Example Valley Clinic', address: '1 Sample Road' },
    gap_keys: [a.key, b.key], item_ids: ['i9'] });
  assert.deepEqual(m.requestPayload(group, new Set([b.key, d.key]), { name: 'X' }).gap_keys, [b.key], 'a requested gap is never re-sent');
  assert.deepEqual(m.requestPayload(group, new Set([c.key]), { name: 'X' }), {
    kind: 'access', holder: { name: 'X', address: '' }, gap_keys: [], item_ids: ['i9'] });
  assert.equal(m.knownAddress([{ name: 'Example Valley Clinic', address: '1 Sample Road' }], ' example  valley clinic.'), '1 Sample Road');
  assert.equal(m.knownAddress([{ name: 'Other', address: 'x' }], 'Example'), '');
  assert.equal(m.knownAddress(null, ''), '');
});

test('the top of the page says what to do first', () => {
  const ov = (summary, gaps = []) => ({ summary, gaps });
  assert.match(m.startHere(ov({ overdue: 2, drafts: 1 })), /^Start here: 2 requests are past the time limit\. Open it below to write a second request\./);
  assert.match(m.startHere(ov({ overdue: 1 })), /1 request is past the time limit/);
  assert.match(m.startHere(ov({ drafts: 1 })), /1 letter is written but not sent\. Print it, sign it, send it, then mark it as sent\./);
  assert.match(m.startHere(ov({}, [gap(), gap({ status: 'requested', request_id: 'r' })])), /1 record looks missing\. Tick what you want/);
  assert.match(m.startHere(ov({}, [gap(), gap()])), /2 records look missing/);
  assert.match(m.startHere(ov({ waiting: 1 })), /^Nothing to do right now\. BALM is counting the days/);
  assert.match(m.startHere(ov({})), /if you know a record is missing, add it.*Put it on the record/);
  assert.match(m.startHere(null), /^Start here/);
});

test('summary chips: none before the first request, then only what is non-zero', () => {
  assert.deepEqual(m.summaryChips(null), []);
  assert.deepEqual(m.summaryChips({ requests: 0, overdue: 0 }), []);
  assert.deepEqual(m.summaryChips({ requests: 4, overdue: 1, waiting: 2, drafts: 0, received: 1, refused: 0 }), [
    { label: 'Overdue', value: '1', tone: 'fail' }, { label: 'Waiting for an answer', value: '2', tone: 'run' },
    { label: 'Received', value: '1', tone: 'pass' }]);
});

test('cards the report could not read are named in plain words', () => {
  assert.deepEqual(m.sourceProblems({ visit: 'ok', imaging: 'unavailable', labs: 'off', meds: 'unavailable' }), ['Imaging', 'Medications']);
  assert.deepEqual(m.sourceProblems(null), []);
});

test('letter choices follow the request: first letter, then second request and complaint', () => {
  const kinds = (r) => m.letterChoices(r).map((c) => `${c.kind}${c.primary ? '*' : ''}`);
  assert.deepEqual(kinds(req({ status: 'draft' })), ['request*']);
  assert.deepEqual(kinds(req()), ['request', 'second', 'complaint']);
  assert.deepEqual(kinds(req({ overdue: true })), ['request', 'second*', 'complaint']);
  assert.deepEqual(kinds(req({ kind: 'amendment', status: 'draft' })), ['amendment*']);
  assert.deepEqual(kinds(req({ kind: 'amendment', status: 'refused' })), ['amendment', 'second', 'disagreement*', 'complaint']);
  assert.deepEqual(m.letterChoices(null), []);
  for (const kind of Object.keys(m.LETTER_LABELS)) assert.ok(m.letterHint(kind, req()).length > 20, kind);
  assert.match(m.letterHint('complaint', req()), /Office for Civil Rights.*within 180 days/);
  assert.match(m.letterHint('second', req({ overdue: true })), /^The time limit has passed/);
  assert.equal(m.fileUrl('ab12', 'html'), '/api/advocacy/letters/ab12/file?format=html');
  assert.equal(m.fileUrl('a/b', 'exe'), '/api/advocacy/letters/a%2Fb/file?format=txt');
  assert.deepEqual(m.openPrompts('Dear [Your full name],\n[Your full name] [date] [x]'), ['[Your full name]', '[date]']);
  assert.deepEqual(m.openPrompts(''), []);
});

test('validators mirror the server and keep what was typed', () => {
  assert.deepEqual(m.validateManualGap({ what: ' Ultrasound ', holder: '', date: '', note: '' }),
    { ok: true, errors: {}, payload: { what: 'Ultrasound', holder: '', date: '', note: '' } });
  assert.equal(m.validateManualGap({ what: '' }).errors.what, 'Say what is missing.');
  assert.ok(m.validateManualGap({ what: 'x', date: '2026-02-30' }).errors.date);
  assert.ok(m.validateManualGap({ what: 'x'.repeat(301) }).errors.what);
  assert.equal(m.validateHolder({ name: '' }).errors.name, 'Name the clinic, hospital or office that holds the records.');
  assert.deepEqual(m.validateHolder({ name: ' A ', address: ' B ' }).payload, { name: 'A', address: 'B' });

  const am = m.validateAmendment({ mode: 'correction', holder_name: 'Example Clinic', holder_address: '', record: 'Problem list',
    record_date: '2026-03-03', current: 'Wrong', proposed: 'Right', reason: 'Because', tell: '' });
  assert.equal(am.ok, true);
  assert.deepEqual(am.payload, { kind: 'amendment', holder: { name: 'Example Clinic', address: '' },
    amendment: { mode: 'correction', record: 'Problem list', record_date: '2026-03-03', current: 'Wrong', proposed: 'Right', reason: 'Because', tell: '' } });
  const st = m.validateAmendment({ mode: 'statement', holder_name: 'X', record: 'Note', current: 'ignored', proposed: 'My statement' });
  assert.equal(st.payload.amendment.current, '', 'a statement has no "what it says now"');
  const bad = m.validateAmendment({ mode: 'statement', holder_name: '', record: '', proposed: '', record_date: 'soon' });
  assert.deepEqual(Object.keys(bad.errors).sort(), ['holder_name', 'proposed', 'record', 'record_date']);
  assert.equal(bad.errors.proposed, 'Write the statement you want added.');
  assert.equal(m.validateAmendment({ holder_name: 'X', record: 'r', proposed: '' }).errors.proposed, 'Write what the record should say.');

  assert.deepEqual(m.validateSent({ sent_on: '2026-03-10', sent_how: 'certified_mail', delivered_on: '2026-03-14' }, '2026-03-20').payload,
    { sent_on: '2026-03-10', sent_how: 'certified_mail', delivered_on: '2026-03-14' });
  assert.deepEqual(m.validateSent({ sent_on: '2026-03-10' }, '2026-03-20').payload, { sent_on: '2026-03-10', sent_how: 'mail' });
  assert.ok(m.validateSent({ sent_on: '2026-03-25' }, '2026-03-20').errors.sent_on, 'not in the future');
  assert.equal(m.validateSent({ sent_on: '2026-03-21' }, '2026-03-20').ok, true, 'one day of slack for time zones');
  assert.ok(m.validateSent({ sent_on: '' }, '2026-03-20').errors.sent_on);
  assert.ok(m.validateSent({ sent_on: '2026-03-10', delivered_on: '2026-03-01' }, '2026-03-20').errors.delivered_on);
  assert.ok(m.validateSent({ sent_on: '2026-03-10', sent_how: 'pigeon' }, '2026-03-20').errors.sent_how);

  assert.deepEqual(Object.keys(m.senderPayload({ full_name: ' Sam ', extra: 'x' })),
    ['full_name', 'date_of_birth', 'address', 'phone', 'email', 'record_number']);
  assert.equal(m.senderPayload({ full_name: ' Sam ' }).full_name, 'Sam');
  assert.deepEqual(m.validateNote('  '), { ok: false, error: 'Write the note first.' });
  assert.deepEqual(m.validateNote(' called '), { ok: true, text: 'called' });
});

test('refusals are said in plain words', () => {
  assert.match(m.degradeMessage({ code: 'consent_required' }), /Storing is switched off.*Consents/);
  assert.equal(m.degradeMessage({ code: 'bad_request', message: 'the rule allows only one extension, and it is already counted' }),
    'The rule allows only one extension, and it is already counted.');
  assert.equal(m.degradeMessage({ code: 'not_found' }), 'That is no longer here. Reload the page.');
  assert.match(m.degradeMessage(new Error('boom')), /^That did not work\. Nothing was changed/);
  for (const text of [m.INTRO, m.LAW_NOTE, m.NOT_ADVICE, m.MISSING_NOTE]) assert.equal(/\bHIPAA\b.*\bcovered entity\b|PHI|designated record set/.test(text), false);
  assert.equal(m.LAW_NOTE, 'This uses United States federal rules; your state may give you more.');
  assert.equal(m.NOT_ADVICE, 'This is not legal advice.');
  assert.deepEqual(m.SENT_HOW.map(([k]) => k), ['mail', 'certified_mail', 'portal', 'email', 'fax', 'in_person', 'other']);
  assert.deepEqual(m.DELIVERY.map(([k]) => k), ['email', 'portal', 'media', 'paper']);
});
