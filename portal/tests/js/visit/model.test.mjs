/* Visit model tests (pure). Run: node --test tests/js/visit/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  contactLabel, daysUntil, degradeMessage, dueStatus, dueText, filterVisits,
  fmtBytes, groupByYear, isConsentBlock, isIsoDate, rowChips, summaryChips,
  today, validateFollowup, validateVisit, visitAria, visitLabel, yearOptions,
} from '../../../static/lanes/visit/model.js';

test('isIsoDate accepts real calendar dates only', () => {
  for (const ok of ['2026-11-07', '2024-02-29', '1900-01-01']) {
    assert.ok(isIsoDate(ok), ok);
  }
  for (const bad of ['2026-02-30', '2026-13-01', '2026-11-7', '07-11-2026',
                     '', null, 20261107, '2026-00-10']) {
    assert.ok(!isIsoDate(bad), String(bad));
  }
});

test('daysUntil and dueStatus bands', () => {
  assert.equal(daysUntil('2026-11-09', '2026-11-07'), 2);
  assert.equal(daysUntil('2026-11-05', '2026-11-07'), -2);
  assert.equal(daysUntil('nope', '2026-11-07'), null);
  assert.equal(dueStatus({ due: '2026-11-05', done: false }, '2026-11-07'), 'overdue');
  assert.equal(dueStatus({ due: '2026-11-07', done: false }, '2026-11-07'), 'today');
  assert.equal(dueStatus({ due: '2026-11-09', done: false }, '2026-11-07'), 'upcoming');
  assert.equal(dueStatus({ due: '2026-11-05', done: true }, '2026-11-07'), 'done');
  assert.equal(dueStatus({ due: 'x', done: false }, '2026-11-07'), 'unknown');
});

test('groupByYear sorts years + dates descending', () => {
  const groups = groupByYear([
    { visit_date: '2026-03-02' }, { visit_date: '2025-12-31' },
    { visit_date: '2026-11-07' }, { visit_date: '2026-01-01' },
  ]);
  assert.deepEqual(groups.map((g) => g.year), ['2026', '2025']);
  assert.deepEqual(groups[0].visits.map((v) => v.visit_date),
    ['2026-11-07', '2026-03-02', '2026-01-01']);
  assert.deepEqual(yearOptions([{ visit_date: '2026-01-01' }, {}]), ['2026', '—']);
  assert.deepEqual(groupByYear(null), []);
});

test('filterVisits matches q across fields and year exactly', () => {
  const visits = [
    { visit_date: '2026-03-02', facility: 'Alpha Clinic', provider: 'Dr. Bo', reason: 'check', summary: '' },
    { visit_date: '2025-12-31', facility: 'Beta', provider: '', reason: '', summary: 'renal panels discussed' },
  ];
  assert.equal(filterVisits(visits, {}).length, 2);
  assert.equal(filterVisits(visits, { q: 'ALPHA' }).length, 1);
  assert.equal(filterVisits(visits, { q: 'dr. bo' }).length, 1);
  assert.equal(filterVisits(visits, { q: 'renal' }).length, 1);   // summary
  assert.equal(filterVisits(visits, { year: '2025' }).length, 1);
  assert.equal(filterVisits(visits, { q: 'zzz' }).length, 0);
  assert.equal(filterVisits(null, {}).length, 0);
});

test('rowChips: upcoming + counts', () => {
  const now = '2026-11-07';
  assert.deepEqual(rowChips({ visit_date: '2026-12-01', n_followups_open: 2, n_attachments: 1 }, now), [
    { text: 'Upcoming', tone: 'run' },
    { text: '2 follow-ups open', tone: '' },
    { text: '1 file', tone: '' },
  ]);
  assert.deepEqual(rowChips({ visit_date: '2026-01-01', n_followups_open: 0, n_attachments: 0 }, now), []);
  // a visit dated today is "Today", not "Upcoming"
  assert.deepEqual(rowChips({ visit_date: now, n_followups_open: 0, n_attachments: 0 }, now),
    [{ text: 'Today', tone: 'run' }]);
  assert.deepEqual(rowChips({ visit_date: '2026-01-01', n_followups_open: 1, n_attachments: 2 }, now), [
    { text: '1 follow-up open', tone: '' },
    { text: '2 files', tone: '' },
  ]);
});

test('summaryChips shape and degradation', () => {
  const chips = summaryChips({
    next_upcoming: { kind: 'followup', date: '2026-12-01' },
    last_visit: { date: '2026-11-01' },
    visits: 3, followups_open: 2, followups_overdue: 1, attachments: 4,
  });
  assert.deepEqual(chips.map((c) => c.label),
    ['Next follow-up', 'Last visit', 'Visits', 'Open follow-ups', 'Files']);
  assert.equal(chips[3].tone, 'hold');
  assert.deepEqual(summaryChips(null), []);
  assert.deepEqual(summaryChips({ visits: 0 }), [], 'no row of zeros for an empty log');
  assert.deepEqual(summaryChips({ visits: 1 }), [{ label: 'Visits', value: '1', tone: '' }]);
});

test('validateVisit mirrors the server rules', () => {
  const ok = validateVisit({
    visit_date: '2026-11-07', facility: 'F', provider: 'P',
    provider_contact_id: 'careteam-a1', reason: 'r', summary: 's',
  });
  assert.ok(ok.ok);
  assert.deepEqual(ok.errors, {});
  assert.equal(ok.payload.provider_contact_id, 'careteam-a1');

  const bad = validateVisit({ visit_date: '2026-02-30', facility: 'x'.repeat(201),
    provider_contact_id: 'bad id', reason: 'y'.repeat(301) });
  assert.ok(!bad.ok);
  assert.deepEqual(Object.keys(bad.errors).sort(),
    ['facility', 'provider_contact_id', 'reason', 'visit_date']);
  assert.equal(validateVisit({}).errors.visit_date, 'Please choose the date of the visit.');
  const cleared = validateVisit({ visit_date: '2026-11-07', provider_contact_id: '  ' });
  assert.ok(cleared.ok);
  assert.equal(cleared.payload.provider_contact_id, null);
  const long = validateVisit({ visit_date: '2026-11-07', summary: 's'.repeat(20001) });
  assert.ok(long.errors.summary);
});

test('validateFollowup rules', () => {
  const ok = validateFollowup('  call clinic ', '2026-12-01');
  assert.ok(ok.ok);
  assert.deepEqual(ok.payload, { text: 'call clinic', due: '2026-12-01' });
  assert.ok(validateFollowup('', '').errors.text);
  assert.ok(validateFollowup('t', 'Dec 1').errors.due);
  assert.ok(validateFollowup('x'.repeat(301), '2026-12-01').errors.text);
});

test('labels, aria, bytes, consent', () => {
  assert.equal(visitLabel({ facility: 'F' }), 'F');
  assert.equal(visitLabel({ provider: 'P' }), 'P');
  assert.equal(visitLabel({}), 'Visit');
  assert.equal(visitAria({ visit_date: '2026-11-07', facility: 'F', reason: 'r' }),
    'F, 2026-11-07, r');
  assert.equal(fmtBytes(0), '0 B');
  assert.equal(fmtBytes(2048), '2.0 KB');
  assert.equal(fmtBytes(3 * 1024 * 1024), '3.0 MB');
  assert.equal(fmtBytes(-1), '');
  assert.ok(isConsentBlock({ code: 'consent_required' }));
  assert.ok(!isConsentBlock({ code: 'not_found' }));
});

test('today is the calendar day on the person\'s own clock', () => {
  // 21:30 local on Nov 9: UTC is already the 10th, the person's day is the 9th
  assert.equal(today(new Date(2026, 10, 9, 21, 30)), '2026-11-09');
  assert.equal(today(new Date(2026, 0, 1, 0, 1)), '2026-01-01');
  assert.match(today(), /^\d{4}-\d{2}-\d{2}$/);
});

test('dueText: a follow-up due today is "Due today", never "overdue"', () => {
  const now = '2026-11-09';
  assert.equal(dueText({ due: '2026-11-09', done: false }, now), 'Due today');
  assert.equal(dueText({ due: '2026-11-08', done: false }, now), '1 day overdue');
  assert.equal(dueText({ due: '2026-11-01', done: false }, now), '8 days overdue');
  assert.equal(dueText({ due: '2026-11-10', done: false }, now), 'In 1 day');
  assert.equal(dueText({ due: '2026-12-01', done: false }, now), 'In 22 days');
  assert.equal(dueText({ due: '2026-11-01', done: true }, now), 'Done');
  assert.equal(dueText({ due: 'soon', done: false }, now), '');
});

test('contactLabel names the linked person and never shows the id', () => {
  const people = [{ id: 'c1', name: 'Dr. Example', org: 'Example Clinic' },
    { id: 'c2', name: 'Example Pharmacy', org: '' }];
  assert.equal(contactLabel('c1', people), 'Dr. Example (Example Clinic)');
  assert.equal(contactLabel('c2', people), 'Example Pharmacy');
  assert.equal(contactLabel('', people), '');
  assert.equal(contactLabel('zz9', people), 'Someone no longer in your care team');
  assert.equal(contactLabel('zz9', null), 'Someone no longer in your care team');
});

test('degradeMessage: only an outage is called an outage', () => {
  const bad = (message, status = 400) => degradeMessage(
    { code: 'bad_request', status, message });
  assert.match(degradeMessage({ code: 'network', status: 0 }), /cannot be reached right now/);
  assert.match(bad('boom', 500), /cannot be reached right now/);
  assert.match(degradeMessage(null), /cannot be reached right now/);
  assert.match(degradeMessage({ code: 'consent_required', status: 409 }),
    /permission to store data/);
  assert.equal(bad('visit_date is not a real calendar date'),
    'Please enter a real date for the visit.');
  assert.equal(bad('due must be an ISO date YYYY-MM-DD'), 'Please enter a real due date.');
  assert.match(bad('text is required'), /Write what needs to happen/);
  assert.match(bad('provider_contact_id charset is [A-Za-z0-9_-], <=64'),
    /Choose the care-team person from the list again/);
  assert.match(bad('at most 20 attachments per visit'), /most files it can hold \(20\)/);
  assert.match(bad('summary must be at most 20000 chars'), /too much text/);
  assert.match(bad('no such visit', 404), /no longer there/);
  assert.match(bad('too big', 413), /too large/);
  const unknown = bad('KeyError: zzz_internal');
  assert.match(unknown, /did not work and nothing was changed/);
  for (const t of [unknown, bad('provider_contact_id charset is [A-Za-z0-9_-], <=64'),
    bad('visit_date must be an ISO date YYYY-MM-DD')]) {
    assert.ok(!/KeyError|zzz|charset|visit_date|ISO|unavailable/.test(t), t);
  }
});
