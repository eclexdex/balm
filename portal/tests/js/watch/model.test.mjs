/* Watch model tests (pure functions, no DOM).
 * Run: node --test tests/js/watch/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  CATEGORIES, NO_NOTIFY_LINE, addDays, boardRows, cadenceWord, categoryTone,
  daysUntil, dueText, dueTone, isIsoDate, snoozedText, summaryChips, today,
  validateDone, validateItem, validateSnooze,
} from '../../../static/lanes/watch/model.js';

const NOW = '2026-11-07';

/* -------------------------------------------------------------- dates */
test('isIsoDate accepts real dates, rejects impossible ones', () => {
  assert.equal(isIsoDate('2026-02-28'), true);
  assert.equal(isIsoDate('2024-02-29'), true);
  assert.equal(isIsoDate('2026-02-30'), false);   // not a real date
  assert.equal(isIsoDate('2026-13-01'), false);
  assert.equal(isIsoDate('07/11/2026'), false);
  assert.equal(isIsoDate(20261107), false);
  assert.equal(isIsoDate(''), false);
});

test('daysUntil and addDays round-trip across a month boundary', () => {
  assert.equal(daysUntil('2026-11-01', NOW), -6);
  assert.equal(daysUntil(NOW, NOW), 0);
  assert.equal(daysUntil('2026-12-07', NOW), 30);
  assert.equal(daysUntil('nope', NOW), null);
  assert.equal(addDays('2026-11-30', 1), '2026-12-01');
  assert.equal(addDays('2026-02-28', 1), '2026-03-01');
  assert.equal(addDays('bad', 1), '');
});

/* ---------------------------------------------------------- board view */
test('dueText speaks overdue/today/in-N honestly', () => {
  const mk = (daysOff, band) => ({ days_off: daysOff, band, next_due: 'x', archived: false });
  assert.equal(dueText(mk(-6, 'overdue'), NOW), '6 days overdue');
  assert.equal(dueText(mk(-1, 'overdue'), NOW), '1 day overdue');
  assert.equal(dueText(mk(0, 'due7'), NOW), 'due today');
  assert.equal(dueText(mk(3, 'due7'), NOW), 'in 3 days');
  assert.equal(dueText(mk(1, 'due7'), NOW), 'in 1 day');
  assert.equal(dueText({ archived: true }, NOW), 'archived');
  assert.equal(dueText({ days_off: null, next_due: '', band: 'done', archived: false }, NOW), '—');
});

test('dueTone maps bands to fail/hold/run', () => {
  assert.equal(dueTone({ band: 'overdue' }), 'fail');
  assert.equal(dueTone({ band: 'due7' }), 'hold');
  assert.equal(dueTone({ band: 'upcoming' }), 'run');
});

test('snoozedText only fires when snooze moved the due date', () => {
  assert.equal(snoozedText({ snoozed_until: '2026-11-14', next_due: '2026-11-14' }, NOW),
    'put off until Nov 14, 2026');
  assert.equal(snoozedText({ snoozed_until: '', next_due: '2026-11-10' }, NOW), '');
  // stale snooze in the past with a later computed due: not shown
  assert.equal(snoozedText({ snoozed_until: '2026-11-01', next_due: '2026-11-10' }, NOW), '');
});

test('boardRows keeps section order and tolerates junk', () => {
  const rows = boardRows({ overdue: [{ id: 'a' }], due7: [], upcoming: [{ id: 'b' }] });
  assert.deepEqual(rows.map((r) => r.section.key), ['overdue', 'due7', 'upcoming']);
  assert.equal(rows[0].items.length, 1);
  assert.equal(rows[2].items.length, 1);
  assert.deepEqual(boardRows(null), []);
  assert.deepEqual(boardRows({}), [
    { section: { key: 'overdue', title: 'Overdue', tone: 'fail' }, items: [] },
    { section: { key: 'due7', title: 'Due in the next 7 days', tone: 'hold' }, items: [] },
    { section: { key: 'upcoming', title: 'Upcoming', tone: 'run' }, items: [] },
  ]);
});

test('summaryChips: overdue tone flips with the count', () => {
  const zero = summaryChips({ overdue: 0, due7: 2, items: 4, done_last30: 0 });
  assert.deepEqual(zero.find((c) => c.label === 'Overdue'),
    { label: 'Overdue', value: '0', tone: 'pass' });
  const some = summaryChips({ overdue: 3, due7: 1, items: 4, done_last30: 5 });
  assert.deepEqual(some.find((c) => c.label === 'Overdue'),
    { label: 'Overdue', value: '3', tone: 'fail' });
  assert.ok(some.find((c) => c.label === 'Done (30 d)'));
  assert.deepEqual(summaryChips(null), []);
});

test('cadenceWord and categoryTone', () => {
  assert.equal(cadenceWord(3, 'm'), '3 months');
  assert.equal(cadenceWord(1, 'w'), '1 week');
  assert.equal(categoryTone('lab'), 'hold');
  assert.equal(categoryTone('other'), '');
  assert.equal(categoryTone('nonsense'), '');
});

test('D11 copy states the no-notification truth', () => {
  assert.ok(NO_NOTIFY_LINE.includes('no email'));
  assert.ok(NO_NOTIFY_LINE.includes('no push'));
  assert.ok(NO_NOTIFY_LINE.includes('board'));
});

/* --------------------------------------------------------- validation */
const GOOD = {
  title: 'quarterly labs', category: 'lab', cadence_n: '3',
  cadence_unit: 'm', anchor_date: '2026-08-10', artifact_ref: '',
  note: '',
};

test('validateItem accepts a good form and builds the payload', () => {
  const v = validateItem({ ...GOOD, artifact_ref: 'labs-0042.json' });
  assert.equal(v.ok, true);
  assert.deepEqual(v.payload, {
    title: 'quarterly labs', category: 'lab', cadence_n: 3,
    cadence_unit: 'm', anchor_date: '2026-08-10',
    artifact_ref: 'labs-0042.json', note: '',
  });
});

test('validateItem rejects bad forms with zero network', () => {
  assert.equal(validateItem({ ...GOOD, title: '   ' }).ok, false);
  assert.equal(validateItem({ ...GOOD, category: 'labs' }).ok, false);
  assert.equal(validateItem({ ...GOOD, cadence_n: '0' }).ok, false);
  assert.equal(validateItem({ ...GOOD, cadence_n: '121' }).ok, false);
  assert.equal(validateItem({ ...GOOD, cadence_n: '2.5' }).ok, false);
  assert.equal(validateItem({ ...GOOD, cadence_unit: 'fortnights' }).ok, false);
  assert.equal(validateItem({ ...GOOD, anchor_date: '2026-02-30' }).ok, false);
  assert.equal(validateItem({ ...GOOD, anchor_date: '' }).ok, false);
  assert.equal(validateItem({ ...GOOD, artifact_ref: 'has space' }).ok, false);
  assert.equal(validateItem({ ...GOOD, note: 'x'.repeat(2001) }).ok, false);
  const v = validateItem({ ...GOOD, title: '' });
  assert.ok(v.errors.title);
});

test('validateDone: real date + capped note', () => {
  assert.equal(validateDone('2026-11-09', 'felt fine').ok, true);
  assert.equal(validateDone('', '').ok, false);
  assert.equal(validateDone('2026-02-30', '').ok, false);
  assert.equal(validateDone('2026-11-09', 'x'.repeat(501)).ok, false);
});

test('validateSnooze bounds 1..180', () => {
  assert.equal(validateSnooze(7).ok, true);
  assert.equal(validateSnooze(1).payload.days, 1);
  assert.equal(validateSnooze(0).ok, false);
  assert.equal(validateSnooze(181).ok, false);
  assert.equal(validateSnooze('7').ok, false);
});

test('categories are exactly the server enum', () => {
  assert.deepEqual([...CATEGORIES].sort(), ['imaging', 'lab', 'other', 'visit']);
});

test('today() shape is YYYY-MM-DD', () => {
  assert.match(today(), /^\d{4}-\d{2}-\d{2}$/);
});


test('QA 2026-11-09: plain labels, dates and a next-due preview that mirrors the server calendar rule', async () => {
  const m = await import('../../../static/lanes/watch/model.js');
  assert.equal(m.categoryLabel('lab'), 'Lab test');
  assert.equal(m.categoryLabel('imaging'), 'Scan or imaging');
  assert.equal(m.categoryLabel('weird'), 'Something else');
  assert.equal(m.fmtDay('2026-12-01'), 'Dec 1, 2026');
  assert.equal(m.fmtDay('not a date'), 'not a date');
  assert.equal(m.fmtDay(''), '');
  const f = (anchor, n, unit) => m.nextDuePreview({ anchor_date: anchor, cadence_n: n, cadence_unit: unit });
  assert.equal(f('2026-01-31', '1', 'm'), '2026-02-28');   // clamped to the month's last day
  assert.equal(f('2026-10-31', 1, 'm'), '2026-11-30');
  assert.equal(f('2026-11-15', 3, 'm'), '2027-02-15');     // crosses the year
  assert.equal(f('2026-11-09', 2, 'w'), '2026-11-23');
  assert.equal(f('2026-11-09', 10, 'd'), '2026-11-19');
  assert.equal(f('2026-11-09', 0, 'm'), '');
  assert.equal(f('', 3, 'm'), '');
  // messages a person can act on: no "N", "1..120", "YYYY-MM-DD" or scope ids
  const v = m.validateItem({ title: '', category: 'x', cadence_n: '0', cadence_unit: 'q', anchor_date: '' });
  const text = Object.values(v.errors).join(' ');
  assert.doesNotMatch(text, /\bN\b|1\.\.120|YYYY|Anchor/);
  assert.match(v.errors.title, /Say what you want to keep track of/);
  assert.doesNotMatch(m.consentMessage(), /"store"/);
  assert.match(m.consentMessage(), /Keep my records in BALM/);
  assert.match(m.degradeMessage({ status: 500 }), /unavailable/);
  assert.match(m.degradeMessage({ status: 404 }), /no longer here/);
});


test('localToday is the calendar day where the person is, not the UTC day', async () => {
  const m = await import('../../../static/lanes/watch/model.js');
  // 7:40 pm on Nov 9 in a UTC-5 zone is already Nov 10 in UTC
  const evening = new Date(2026, 10, 9, 19, 40, 0);
  assert.equal(m.localToday(evening), '2026-11-09');
  assert.equal(m.localToday(new Date(2026, 0, 5, 0, 1, 0)), '2026-01-05');
  assert.match(m.localToday(), /^\d{4}-\d{2}-\d{2}$/);
});
