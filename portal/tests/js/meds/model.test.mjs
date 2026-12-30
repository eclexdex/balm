/* Meds model tests — pure helpers, no DOM. Run: node --test tests/js/meds/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  KINDS, KIND_HEADING, LOOKUP_SCOPE, ROUTES, ROUTE_LABEL, adherenceMap,
  checkError, checkPlan, cleanExtra, courseDays, courseEnd, dayLabel,
  degradeMessage, doseLine, isCurrent, isFinished, localToday, lookedLine,
  medicineLine, modeLine, okCode, okDay, outOfDateLine, pairList,
  prescriberName, recentDays, resultGroups, routeLabel, safeUrl, savePayload,
  spanLine, stageLine, takenCount, takenLine, webNote,
} from '../../../static/lanes/meds/model.js';

test('okCode mirrors the RxCui shape rule', () => {
  for (const ok of ['', '1', '104969', '12345678']) {
    assert.equal(okCode(ok), true, ok);
  }
  for (const bad of ['abc', 'RxNorm:1', '123456789', '12.5', ' 1', null,
    7, undefined]) {
    assert.equal(okCode(bad), false, bad);
  }
});

test('okDay accepts real calendar days only', () => {
  assert.equal(okDay('2026-11-07'), true);
  assert.equal(okDay('2026-02-29'), false); // 2026 is not a leap year
  assert.equal(okDay('2024-02-29'), true);
  for (const bad of ['2026-13-01', '20260101', 'not-a-day', '', 7,
    '2026-11-07T10:00']) {
    assert.equal(okDay(bad), false, bad);
  }
});

test('every route has an everyday label', () => {
  for (const r of ROUTES) {
    assert.ok(ROUTE_LABEL[r], r);
    assert.match(routeLabel(r), /^[A-Z]/, r);
  }
  assert.equal(routeLabel('oral'), 'By mouth');
  assert.equal(routeLabel('subcutaneous'), 'Injection under the skin');
  assert.equal(routeLabel(''), '');
});

test('localToday is the calendar day on the person\'s own clock', () => {
  // 23:30 local on Nov 9 is still Nov 9 for a check-in, whatever UTC says
  assert.equal(localToday(new Date(2026, 10, 9, 23, 30)), '2026-11-09');
  assert.equal(localToday(new Date(2026, 0, 5, 0, 5)), '2026-01-05');
  assert.match(localToday(), /^\d{4}-\d{2}-\d{2}$/);
});

test('courseEnd / courseDays count the first day', () => {
  assert.equal(courseEnd('2026-11-01', 7), '2026-11-07');
  assert.equal(courseEnd('2026-11-01', 1), '2026-11-01');
  assert.equal(courseEnd('2026-12-28', 10), '2027-01-06');
  assert.equal(courseEnd('2026-11-01', 0), '');
  assert.equal(courseEnd('2026-11-01', 2.5), '');
  assert.equal(courseEnd('nope', 7), '');
  assert.equal(courseDays('2026-11-01', '2026-11-07'), 7);
  assert.equal(courseDays('2026-11-01', '2026-11-01'), 1);
  assert.equal(courseDays('2026-11-07', '2026-11-01'), null);
  assert.equal(courseDays('2026-11-01', ''), null);
});

test('isCurrent / isFinished: a course past its last day is over', () => {
  const today = '2026-11-09';
  const ongoing = { active: true, end_day: null };
  const lastDay = { active: true, end_day: '2026-11-09' };
  const lapsed = { active: true, end_day: '2026-11-08' };
  const stopped = { active: false, end_day: '2026-03-01' };
  assert.equal(isCurrent(ongoing, today), true);
  assert.equal(isCurrent(lastDay, today), true, 'the last day still counts');
  assert.equal(isCurrent(lapsed, today), false);
  assert.equal(isCurrent(stopped, today), false);
  assert.equal(isFinished(lapsed, today), true);
  assert.equal(isFinished(lastDay, today), false);
  assert.equal(isFinished(stopped, today), false, 'stopped by hand, not finished');
  assert.equal(isFinished(ongoing, today), false);
});

test('doseLine and spanLine summarize a med in words', () => {
  assert.equal(doseLine({ dose: '10 mg', route: 'oral',
    schedule: 'mornings' }), '10 mg · By mouth · mornings');
  assert.equal(doseLine({}), 'No dose recorded');
  const today = '2026-11-09';
  assert.equal(spanLine({ start_day: '2026-01-05', active: true,
    end_day: null }, today), 'Since 2026-01-05, ongoing');
  assert.equal(spanLine({ start_day: '2026-11-05', active: true,
    end_day: '2026-11-11' }, today),
  'Since 2026-11-05, until 2026-11-11 (7-day course)');
  // a year-old short course no longer reads "ongoing"
  assert.equal(spanLine({ start_day: '2025-11-01', active: true,
    end_day: '2025-11-07' }, today),
  'Course finished 2025-11-07 (7-day course), started 2025-11-01');
  assert.equal(spanLine({ start_day: '2026-01-05', active: false,
    end_day: '2026-03-01' }, today), 'Taken from 2026-01-05 to 2026-03-01');
  assert.equal(spanLine({ start_day: '2026-01-05', active: true,
    end_day: null }, today, (d) => `<${d}>`), 'Since <2026-01-05>, ongoing');
  assert.equal(spanLine(null, today), '');
});

test('savePayload validates like the server', () => {
  const good = savePayload({
    name: 'Zytoquixinamine', code: '111111', dose: '10 mg',
    route: 'oral', schedule: '1 tab  mornings', start_day: '2026-01-05',
    prescriber_id: 'dr-1', notes: 'with food',
  });
  assert.ok(good.body);
  assert.equal(good.body.schedule, '1 tab mornings'); // whitespace folded
  assert.equal(good.body.end_day, undefined);

  const badCode = savePayload({ name: 'X', code: 'abc',
    start_day: '2026-01-05' });
  assert.ok(badCode.bad[0][0] === 'code');
  const noName = savePayload({ code: '1', start_day: '2026-01-05' });
  assert.ok(noName.bad[0][0] === 'name');
  const badSpan = savePayload({ name: 'X', start_day: '2026-06-01',
    end_day: '2026-05-01' });
  assert.ok(badSpan.bad[0][0] === 'end_day');
  const badDay = savePayload({ name: 'X', start_day: '2026-02-30' });
  assert.ok(badDay.bad[0][0] === 'start_day');
  const badRoute = savePayload({ name: 'X', route: 'pill',
    start_day: '2026-01-05' });
  assert.ok(badRoute.bad[0][0] === 'route');
  // optional route validated against the same set the server uses
  assert.ok(ROUTES.includes('oral') && ROUTES.includes('other'));
  // every problem is a sentence, never a field name or a code-system word
  for (const r of [badCode, noName, badSpan, badDay, badRoute]) {
    assert.match(r.bad[0][1], /^[A-Z].*\.$/, r.bad[0][1]);
    assert.ok(!/RxCui|start_day|end_day|must be/.test(r.bad[0][1]), r.bad[0][1]);
  }
});

test('savePayload: how long the course is decides the last day', () => {
  const base = { name: 'Amoxicillin', start_day: '2026-11-03' };
  assert.equal(savePayload({ ...base, course: 'ongoing' }).body.end_day,
    undefined);
  // "ongoing" ignores a stale date left in the hidden box
  assert.equal(savePayload({ ...base, course: 'ongoing',
    end_day: '2026-11-09' }).body.end_day, undefined);
  assert.equal(savePayload({ ...base, course: 'days',
    course_days: '7' }).body.end_day, '2026-11-09');
  assert.equal(savePayload({ ...base, course: 'until',
    end_day: '2026-11-20' }).body.end_day, '2026-11-20');
  for (const bad of ['', '0', '-3', '2.5', 'a week', '99999']) {
    const r = savePayload({ ...base, course: 'days', course_days: bad });
    assert.equal(r.bad[0][0], 'course_days', bad);
    assert.match(r.bad[0][1], /how many days the course lasts/);
  }
  assert.equal(savePayload({ ...base, course: 'until' }).bad[0][0], 'end_day');
  assert.match(savePayload({ ...base, course: 'until',
    end_day: '2026-11-01' }).bad[0][1], /before the start date/);
  // editing a course back to ongoing clears the stored last day
  assert.equal(savePayload({ ...base, course: 'ongoing',
    clear_end: true }).body.end_day, null);
});

test('adherenceMap + takenCount + recentDays + dayLabel', () => {
  const days = [
    { med_id: 'm1', day: '2026-11-06' },
    { med_id: 'm2', day: '2026-11-06' },
    { med_id: 'm1', day: '2026-11-07' },
  ];
  const map = adherenceMap(days);
  assert.equal(map.get('m1').has('2026-11-07'), true);
  assert.equal(map.get('m2').has('2026-11-07'), false);
  const meds = [{ id: 'm1' }, { id: 'm2' }, { id: 'm3' }];
  assert.equal(takenCount(map, meds, '2026-11-06'), 2);
  assert.equal(takenCount(map, meds, '2026-11-07'), 1);
  const week = recentDays('2026-11-07', 7);
  assert.equal(week.length, 7);
  assert.equal(week[0], '2026-11-01');
  assert.equal(week[6], '2026-11-07');
  assert.equal(dayLabel('2026-11-07'), 'Sat 7'); // 2026-11-07 is a Saturday
});

test('takenLine reads as a sentence', () => {
  assert.equal(takenLine(1, 4, '2026-11-09', '2026-11-09'), '1 of 4 taken today');
  assert.equal(takenLine(0, 2, '2026-11-08', '2026-11-09', (d) => `<${d}>`),
    '0 of 2 taken on <2026-11-08>');
});

test('prescriberName resolves the care-team contact by name', () => {
  const people = [{ id: 'p1', name: 'Dr. Example Person' }];
  assert.equal(prescriberName({ prescriber_id: 'p1' }, people),
    'Dr. Example Person');
  assert.equal(prescriberName({ prescriber_id: '' }, people), '');
  assert.equal(prescriberName({ prescriber_id: 'gone' }, people),
    'someone no longer in your care team');
  assert.equal(prescriberName({ prescriber_id: 'gone' }, people).includes('gone'),
    false, 'an internal id is never shown');
});

test('degradeMessage restates refusals; raw server text never shows', () => {
  const bad = (message, status = 400) => degradeMessage(
    { code: 'bad_request', status, message });
  assert.match(bad('check-in day is in the future'), /has not happened yet/);
  assert.match(bad('end_day must be >= start_day'), /before the start date/);
  assert.match(bad('code must be an RxNorm-shaped RxCui (1-8 digits) or empty'),
    /drug code is a number of up to 8 digits/);
  assert.match(bad('prescriber id charset is [A-Za-z0-9._:/-], 1..64'),
    /Choose them from the list again/);
  assert.match(bad('no such medication', 404), /no longer in your list/);
  assert.match(bad('boom', 500), /problem on our side/);
  assert.match(degradeMessage({ code: 'network', status: 0 }),
    /cannot be reached/);
  assert.match(degradeMessage({ code: 'consent_required', status: 409 }),
    /permission to store data/);
  const unknown = bad('KeyError: zzz_internal');
  assert.match(unknown, /did not work and nothing was changed/);
  for (const t of [unknown, bad('code must be an RxNorm-shaped RxCui'),
    bad('prescriber id charset is [A-Za-z0-9._:/-], 1..64')]) {
    assert.ok(!/KeyError|zzz|RxCui|charset/.test(t), t);
  }
});

/* ------------------------------------------------ interaction check */
const ST = {
  medicines: [{ id: 'a', name: 'Zytoquixinamine' }, { id: 'b', name: 'Secobine' }],
  web: { set_up: true, offered: true, consent: true },
  library: { set_up: true, consent: true },
  ai: { consent: true },
};

test('checkPlan: what can start, in which mode, and why not', () => {
  assert.deepEqual(checkPlan(ST),
    { can: true, mode: 'web', needsConsent: false, localToo: true, why: '' });
  // the web lookup is there but not allowed yet: ask, never start
  const ask = checkPlan({ ...ST, web: { set_up: true, offered: true, consent: false } });
  assert.deepEqual([ask.can, ask.needsConsent, ask.localToo], [false, true, true]);
  // not set up, or a permission the server cannot record: the library alone
  for (const web of [{ set_up: false, offered: true, consent: true },
    { set_up: true, offered: false, consent: false }]) {
    const p = checkPlan({ ...ST, web });
    assert.deepEqual([p.can, p.mode, p.needsConsent], [true, 'local', false]);
  }
  assert.match(webNote({ ...ST, web: { set_up: false, offered: true } }),
    /^Web lookup is not set up on this server/);
  assert.equal(webNote(ST), '');
  // one medicine is not a pair; one medicine and one typed-in item is
  const one = { ...ST, medicines: [ST.medicines[0]] };
  assert.equal(checkPlan(one).can, false);
  assert.match(checkPlan(one).why, /Add at least two medicines/);
  assert.equal(checkPlan(one, ['Moonleaf']).can, true);
  assert.match(checkPlan({ ...ST, ai: { consent: false } }).why, /built-in AI/);
  const none = checkPlan({ ...ST, web: { set_up: false },
    library: { set_up: true, consent: false } });
  assert.equal(none.can, false);
  assert.match(none.why, /Search medical literature for my questions/);
  assert.match(checkPlan({ ...ST, web: {}, library: {} }).why,
    /Neither the web lookup nor the medical library is set up/);
  assert.equal(checkPlan(null).can, false);
});

test('stageLine turns a stage code into what is being looked up', () => {
  const job = (stage, mode = 'web') => ({ stage, mode,
    medicines: ['Brandolex', 'Zytoquixinamine', 'Moonleaf'] });
  assert.equal(stageLine(job('')), 'Waiting to start…');
  assert.equal(stageLine(job('identify:2:3')),
    'Looking up what Zytoquixinamine contains (2 of 3)…');
  assert.equal(stageLine(job('identify:2:3', 'local')), 'Reading your list (2 of 3)…');
  assert.equal(stageLine(job('label:1:4')), 'Reading the official labels (1 of 4)…');
  assert.deepEqual(pairList(['a', 'b', 'c']), [['a', 'b'], ['a', 'c'], ['b', 'c']]);
  assert.equal(stageLine(job('web:2:3')),
    'Searching the web for Brandolex with Moonleaf (2 of 3)…');
  assert.equal(stageLine(job('library:3:3')),
    'Searching the medical library for Zytoquixinamine with Moonleaf (3 of 3)…');
  // a name left out changes the count: no wrong pair is named
  assert.equal(stageLine(job('web:1:1')),
    'Searching the web for your medicines together (1 of 1)…');
  assert.match(stageLine(job('write:1:1')),
    /^The AI is writing the summary from the sources that were found\. This can take a few minutes…$/);
  assert.match(stageLine(job('write:2:3')), /\(part 2 of 3\)/);
  assert.equal(stageLine(job('save')), 'Saving the result…');
  assert.equal(stageLine(null), 'Waiting to start…');
});

test('result wording: mode, out-of-date, how a name was identified', () => {
  assert.match(modeLine({ mode: 'web' }), /Only the names of the medicines were sent outside BALM\./);
  assert.match(modeLine({ mode: 'local' }), /Nothing was sent outside BALM\./);
  assert.equal(outOfDateLine({ out_of_date: false }), '');
  assert.equal(outOfDateLine({ out_of_date: true, added: ['Calmora'], removed: [] }),
    'Your list has changed since this check: Calmora was added. The result below is out of date.');
  assert.equal(outOfDateLine({ out_of_date: true, added: ['A', 'B'], removed: ['C'] }),
    'Your list has changed since this check: A and B were added; C is no longer on it. '
    + 'The result below is out of date.');
  assert.equal(medicineLine({ typed: 'Brandolex', identified: true, ingredients: ['fictamine'] }),
    'Brandolex: contains fictamine');
  assert.equal(medicineLine({ typed: 'Duoflex PM', identified: true,
    ingredients: ['fictamine', 'somnarol'] }), 'Duoflex PM: contains fictamine and somnarol');
  assert.equal(medicineLine({ typed: 'Fictamine', identified: true, ingredients: ['fictamine'] }),
    'Fictamine: found by the name lookup');
  assert.equal(medicineLine({ typed: 'Megavit', identified: true, many_ingredients: 6,
    ingredients: ['Megavit'] }),
  'Megavit: a product with 6 ingredients, checked under its own name');
  assert.equal(medicineLine({ typed: 'Nosuch', identified: false, how: 'not_identified' }),
    'Nosuch: not identified by the name lookup; used as typed');
  assert.equal(medicineLine({ typed: 'blue pills', identified: false, how: 'not_sent' }),
    'blue pills: does not look like a medicine name; left out');
  assert.equal(medicineLine({ typed: 'X', identified: false, how: 'as_typed' }), 'X: used as typed');
});

test('lookedLine says what was searched and what was not', () => {
  assert.equal(lookedLine({ looked: { labels: 'found', web: 'none', library: 'none' } }),
    'Searched: official labels, the web and the medical library.');
  assert.equal(lookedLine({ looked: { labels: 'not_used', web: 'not_used', library: 'found' } }),
    'Searched: the medical library.');
  assert.equal(lookedLine({ looked: { labels: 'not_read', web: 'not_identified', library: 'failed' } }),
    'Not searched: official labels (no label could be read), the web (a name could not be '
    + 'identified) and the medical library (the lookup failed).');
  assert.equal(lookedLine({}), '');
});

test('resultGroups: what to show, what found nothing, what was not checked', () => {
  const g = resultGroups({ pairs: [
    { id: 'P1', state: 'written' }, { id: 'P2', state: 'nothing_found' },
    { id: 'P3', state: 'sources_only' }, { id: 'P4', state: 'not_checked' },
    { id: 'P5', state: 'nothing_found', shared: ['fictamine'] }] });
  assert.deepEqual(g.shown.map((p) => p.id), ['P1', 'P3', 'P5']);
  assert.deepEqual(g.nothing.map((p) => p.id), ['P2']);
  assert.deepEqual(g.unchecked.map((p) => p.id), ['P4']);
  assert.deepEqual(resultGroups(null), { shown: [], nothing: [], unchecked: [] });
  // four kinds, each with a heading a patient can read; none is a score
  assert.deepEqual(KINDS, ['what', 'seriousness', 'watch', 'ask']);
  assert.deepEqual(Object.keys(KIND_HEADING), KINDS);
  assert.equal(KIND_HEADING.seriousness, 'How serious the sources say it is');
});

test('safeUrl and cleanExtra keep bad input out', () => {
  assert.equal(safeUrl('https://example.test/a?b=1'), 'https://example.test/a?b=1');
  assert.equal(safeUrl('http://example.test'), 'http://example.test');
  for (const bad of ['javascript:alert(1)', 'data:text/html,x', '/relative',
    'https://a b', '', null, 7]) assert.equal(safeUrl(bad), '');
  assert.equal(cleanExtra('  Moon   leaf \n tea '), 'Moon leaf tea');
  assert.equal(cleanExtra('x'.repeat(200)).length, 80);
  assert.equal(cleanExtra(null), '');
});

test('checkError restates why a check could not start', () => {
  const err = (code, message, status = 409) => Object.assign(new Error(message), { code, status });
  assert.equal(LOOKUP_SCOPE, 'meds_web_lookup');
  assert.equal(checkError(err('consent_required', 'meds_web_lookup')),
    'The web lookup needs your permission first.');
  assert.match(checkError(err('consent_required', 'literature')), /Search medical literature/);
  assert.match(checkError(err('consent_required', 'ai_processing')), /built-in AI/);
  assert.equal(checkError(err('lookup_unavailable', 'web lookup is not set up on this server', 503)),
    'Web lookup is not set up on this server.');
  assert.equal(checkError(err('lookup_unavailable', 'the medical library is not set up on this server', 503)),
    'The medical library is not set up on this server.');
  assert.equal(checkError(err('bad_request', 'add at least two medicines to check them together', 400)),
    'Add at least two medicines to check them together.');
  assert.match(checkError(err('bad_request', 'at most 5 extra items can be checked at once', 400)),
    /five at most/);
  assert.match(checkError(err('network', 'x', 0)), /Check your connection/);
  const raw = checkError(err('internal', 'Traceback: secret detail', 500));
  assert.ok(!raw.includes('secret detail'));
});

/* ---- S12 (2026-11-22): a start date is only ever one the person gave ---- */

test('spanLine: a medicine with no start date says so and never names a day for it', () => {
  const today = '2026-11-09';
  const fmt = (d) => `<${d}>`;
  const cases = [
    [{ active: true, end_day: null }, 'Ongoing, no start date recorded'],
    [{ active: true, end_day: '2026-12-24' }, 'Until <2026-12-24>, no start date recorded'],
    [{ active: true, end_day: '2025-11-07' }, 'Course finished <2025-11-07>, no start date recorded'],
    [{ active: false, end_day: '2026-03-01' }, 'Taken until <2026-03-01>, no start date recorded'],
    [{ active: false, end_day: null }, 'Stopped, no start date recorded'],
  ];
  for (const start of [null, undefined, '']) {
    for (const [m, want] of cases) {
      const line = spanLine({ ...m, start_day: start, created_day: '2026-11-08' }, today, fmt);
      assert.equal(line, want);
      // nothing stands in for the start: not today, not the day it was added, no "unknown date"
      assert.ok(!/Since|Started|started|from|unknown/.test(line), line);
      assert.ok(!line.includes(today) && !line.includes('2026-11-08'), line);
    }
  }
});

test('savePayload: no start date is sent as null, never as a day', () => {
  for (const start of [undefined, null, '', '   ']) {
    const r = savePayload({ name: 'Metformin', start_day: start });
    assert.ok(r.body, JSON.stringify(r.bad));
    assert.equal(r.body.start_day, null);
    assert.equal(r.body.end_day, undefined);
  }
  // a last day needs no start date
  const until = savePayload({ name: 'Metformin', course: 'until', end_day: '2026-12-01' });
  assert.equal(until.body.start_day, null);
  assert.equal(until.body.end_day, '2026-12-01');
  // a number of days cannot be counted from a start that is not known
  const days = savePayload({ name: 'Metformin', course: 'days', course_days: '7' });
  assert.equal(days.bad[0][0], 'start_day');
  assert.match(days.bad[0][1], /^To count the days, enter the start date\./);
  // a date that is typed and wrong is still refused, in a sentence
  const wrong = savePayload({ name: 'Metformin', start_day: '2026-02-30' });
  assert.equal(wrong.bad[0][0], 'start_day');
  assert.match(wrong.bad[0][1], /real date, or leave it empty/);
});
