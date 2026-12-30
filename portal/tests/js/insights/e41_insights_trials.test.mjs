/* E41 fixes on the Insights page (bug hunt of 24 November 2026), on the
 * browser-strict kit DOM stub. Every value is synthetic.
 * Run: node --test tests/js/insights/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/insights/page.js')).default;
const { chartPoints, markView, statsRows } = await import('../../../static/lanes/insights/model.js');
const { computeScene } = await import('../../../static/lanes/insights/chart.js');

const tick = async (n = 6) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };
function deferred() { let resolve; let reject; const p = new Promise((a, b) => { resolve = a; reject = b; }); return { p, resolve, reject }; }
const BANNER = 'AI-generated — verify with your clinician';

const OVERVIEW = {
  sources: { labs: { available: true, facts: 4 }, meds: { available: true, meds: 0 },
             records: { available: true, problems: 0 } },
  sources_missing: [],
  analytes: [
    { group: 'hgb', name: 'Hemoglobin', unit: 'g/dL', n: 2, latest: { date: '2026-09-01', value: 9.1, flag: 'L' },
      range: [13, 17], z: null, open_flags: 0, flags: [], to_check: 0 },
    { group: 'glu_serum', name: 'Glucose', unit: 'mg/dL', n: 2, latest: { date: '2026-09-01', value: 92, flag: null },
      range: [70, 99], z: null, open_flags: 0, flags: [], to_check: 0 },
  ],
  open_flags: 0, latest_run: null, current_input_hash: 'a'.repeat(64), stale: false,
  as_of: '2026-11-24T08:30:00+00:00',
};

function pt(date, value, extra = {}) {
  return { date, value, unit: 'g/dL', range_low: 13, range_high: 17, flag: null, panel: '', needs_confirm: false, ...extra };
}

function detailOf(group, points, stats = {}) {
  const a = OVERVIEW.analytes.find((x) => x.group === group) || { name: 'Potassium', unit: 'mmol/L' };
  return { group, name: a.name, unit: a.unit, points,
    stats: { n: points.length, to_check: 0, latest: null, range: [13, 17], ranges_differ: false,
             baseline_mean: null, baseline_sd: null, z: null, ...stats },
    flags: [], banner: BANNER };
}

function mountWith(api) {
  const target = new StubNode('div');
  return page.mount(target, { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} })
    .then((view) => ({ target, view }));
}

const cards = (view) => view.trendsPanel.querySelectorAll('button').filter((b) => b.className.includes('v-analyte'));
const button = (root, text) => root.querySelectorAll('button').find((b) => b.textContent === text);
const tableRows = (view) => view.trendsPanel.querySelectorAll('.v-points tbody tr');

// ------------------------------------------------ 4. critical mark shown as High
test('the trend table words and colours each mark as Labs does', async () => {
  const det = detailOf('k', [
    pt('2026-05-01', 4.2, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1 }),
    pt('2026-06-01', 6.9, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1, flag: 'HH' }),
    pt('2026-07-01', 3.3, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1, flag: 'L' }),
    pt('2026-08-01', 5.0, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1, flag: 'A' }),
    pt('2026-09-01', 2.4, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1, flag: 'LL' }),
    pt('2026-10-01', 5.4, { unit: 'mmol/L', range_low: 3.5, range_high: 5.1, flag: 'H' }),
  ], { range: [3.5, 5.1] });
  const ov = { ...OVERVIEW, analytes: [{ group: 'k', name: 'Potassium', unit: 'mmol/L', n: 6,
    latest: { date: '2026-10-01', value: 5.4, flag: 'H' }, range: [3.5, 5.1], z: null, open_flags: 0, flags: [], to_check: 0 }] };
  const { view } = await mountWith(async (path) => {
    if (path === '/api/insights/overview') return ov;
    if (path.startsWith('/api/insights/analytes/')) return det;
    if (path.startsWith('/api/insights/explains/')) return { explains: [] };
    throw new Error('unexpected ' + path);
  });
  await tick();
  cards(view)[0].click();
  await tick();
  const marks = tableRows(view).map((tr) => {
    const b = tr.querySelector('.badge');
    return b ? [b.textContent, b.className.replace('badge', '').trim()] : ['(none)', ''];
  });
  assert.deepEqual(marks, [
    ['(none)', ''], ['Very high', 'fail'], ['Low', 'hold'], ['Abnormal', 'hold'],
    ['Very low', 'fail'], ['High', 'hold'],
  ]);
  page.unmount();
});

test('markView: the Labs words, and a value to check says so (a critical one stays red)', () => {
  assert.deepEqual(markView('HH', false), { text: 'Very high', tone: 'fail' });
  assert.deepEqual(markView('LL', false), { text: 'Very low', tone: 'fail' });
  assert.deepEqual(markView('H', false), { text: 'High', tone: 'hold' });
  assert.deepEqual(markView('L', false), { text: 'Low', tone: 'hold' });
  assert.deepEqual(markView('A', false), { text: 'Abnormal', tone: 'hold' });
  assert.deepEqual(markView(null, true), { text: 'To check', tone: 'hold' });
  assert.deepEqual(markView('L', true), { text: 'Low, to check', tone: 'hold' });
  assert.deepEqual(markView('HH', true), { text: 'Very high, to check', tone: 'fail' });
  assert.equal(markView(null, false), null);
  assert.equal(markView('', false), null);
});

// ------------------------------------------------ 2. unchecked values as fact
test('a value Labs holds to check is listed with its own unit, marked, and kept off the chart', async () => {
  const det = detailOf('hgb', [
    pt('2026-05-01', 13.5), pt('2026-06-01', 13.6), pt('2026-07-01', 13.4), pt('2026-08-01', 13.5),
    pt('2026-09-01', 8.4, { unit: 'mg/dL', flag: 'L', needs_confirm: true }),
  ], { n: 5, to_check: 1, latest: { date: '2026-08-01', value: 13.5, flag: null } });
  const ov = { ...OVERVIEW, analytes: [{ ...OVERVIEW.analytes[0], n: 5, to_check: 1,
    latest: { date: '2026-08-01', value: 13.5, flag: null } }, OVERVIEW.analytes[1]] };
  const { view } = await mountWith(async (path) => {
    if (path === '/api/insights/overview') return ov;
    if (path.startsWith('/api/insights/analytes/')) return det;
    if (path.startsWith('/api/insights/explains/')) return { explains: [] };
    throw new Error('unexpected ' + path);
  });
  await tick();
  assert.match(cards(view)[0].textContent, /1 to check in Labs/);
  cards(view)[0].click();
  await tick();
  const rows = tableRows(view);
  assert.equal(rows.length, 5, 'the table lists every result');
  assert.ok(rows[4].textContent.includes('8.4 mg/dL'), rows[4].textContent);
  assert.ok(rows[0].textContent.includes('13.5 g/dL'));
  const b = rows[4].querySelector('.badge');
  assert.equal(b.textContent, 'Low, to check');
  const canvas = view.trendsPanel.querySelector('canvas');
  assert.match(canvas.getAttribute('aria-label'), /^Hemoglobin trend chart, 4 results;/);
  assert.match(view.trendsPanel.textContent,
    /Waiting to be checked in Labs1 result, left out of the chart, the flags and the AI note until you check it/);
  page.unmount();
});

test('chartPoints draws checked results only; statsRows says how many wait', () => {
  const pts = [pt('2026-05-01', 13.5), pt('2026-09-01', 7.9, { needs_confirm: true })];
  assert.deepEqual(chartPoints(pts).map((p) => p.value), [13.5]);
  assert.deepEqual(chartPoints([{ date: 'x', value: 1 }]).map((p) => p.value), [1]);
  const rows = statsRows({ n: 2, to_check: 1, latest: { date: '2026-05-01', value: 13.5 }, range: [13, 17] }, 'g/dL');
  const waiting = rows.find((r) => r[0] === 'Waiting to be checked in Labs');
  assert.ok(waiting, JSON.stringify(rows));
  assert.match(waiting[1], /^1 result, left out of the chart, the flags and the AI note until you check it$/);
});

// ------------------------------------------------ 1. merged range
test('results given different ranges: no merged range, each row shows its own, no band', async () => {
  const det = detailOf('hgb', [
    pt('2026-02-01', 5.5, { unit: '%', range_low: 4, range_high: 6 }),
    pt('2026-06-01', 5.8, { unit: '%', range_low: 4, range_high: 5.6, flag: 'H' }),
  ], { range: null, ranges_differ: true, latest: { date: '2026-06-01', value: 5.8, flag: 'H' } });
  const { view } = await mountWith(async (path) => {
    if (path === '/api/insights/overview') return OVERVIEW;
    if (path.startsWith('/api/insights/analytes/')) return det;
    if (path.startsWith('/api/insights/explains/')) return { explains: [] };
    throw new Error('unexpected ' + path);
  });
  await tick();
  cards(view)[0].click();
  await tick();
  const txt = view.trendsPanel.textContent;
  assert.match(txt, /Reference range \(from the lab\)Differs between your results; each result’s range is in the table/);
  assert.doesNotMatch(txt, /4 to 6 %/);
  const head = view.trendsPanel.querySelectorAll('.v-points th').map((th) => th.textContent);
  assert.deepEqual(head, ['Date', 'Value', 'Reference range', 'Lab’s mark']);
  const rows = tableRows(view).map((tr) => tr.querySelectorAll('td').map((td) => td.textContent));
  assert.equal(rows[0][2], '4 to 6');
  assert.equal(rows[1][2], '4 to 5.6');
  page.unmount();
});

test('the chart draws a band only for one shared range', () => {
  const two = computeScene([
    { date: '2026-02-01', value: 5.5, range_low: 4, range_high: 6 },
    { date: '2026-06-01', value: 5.8, range_low: 4, range_high: 5.6, flag: 'H' },
  ]);
  assert.equal(two.band, null);
  const one = computeScene([
    { date: '2026-02-01', value: 5.5, range_low: 4, range_high: 5.6 },
    { date: '2026-06-01', value: 5.8, range_low: 4, range_high: 5.6, flag: 'H' },
  ]);
  assert.deepEqual([one.band.lo, one.band.hi], [4, 5.6]);
  // second review: a result with no range of its own is not drawn inside another's
  // (it was skipped, and the band of the others drawn behind it)
  const bare = computeScene([
    { date: '2026-02-01', value: 5.5, range_low: 4, range_high: 5.6 },
    { date: '2026-06-01', value: 5.8, range_low: 4, range_high: 5.6, flag: 'H' },
    { date: '2026-07-01', value: 5.2, range_low: null, range_high: null },
  ]);
  assert.equal(bare.band, null);
});

// ------------------------------------------------ 3. notes outlive their data
test('an out-of-date AI note says so, and the person can delete a note', async () => {
  const calls = [];
  const notes = [
    { id: 'x_old', group: 'hgb', model: 'chat-model', created: '2026-10-01T10:00:00+00:00',
      text: 'NOTE-OLD: rose sharply to 17.9 g/dL.', banner: BANNER, n_points: 5, stale: true },
    { id: 'x_new', group: 'hgb', model: 'chat-model', created: '2026-11-01T10:00:00+00:00',
      text: 'NOTE-NEW: steady.', banner: BANNER, n_points: 4, stale: false },
  ];
  const det = detailOf('hgb', [pt('2026-05-01', 13.5), pt('2026-08-01', 13.5)]);
  const { view } = await mountWith(async (path, o = {}) => {
    calls.push({ path, o });
    if (path === '/api/insights/overview') return OVERVIEW;
    if (path.startsWith('/api/insights/analytes/')) return det;
    if (path.startsWith('/api/insights/explains/')) return { explains: notes };
    if (path.startsWith('/api/insights/explain/') && o.method === 'DELETE') return { deleted: path.split('/').pop() };
    throw new Error('unexpected ' + path);
  });
  await tick();
  cards(view)[0].click();
  await tick();
  const noteCards = () => view.trendsPanel.querySelectorAll('.v-note');
  assert.equal(noteCards().length, 2);
  assert.match(noteCards()[0].textContent, /Out of date/);
  assert.match(noteCards()[0].textContent, /results for this test have changed since this note was written/);
  assert.doesNotMatch(noteCards()[1].textContent, /Out of date/);
  button(noteCards()[0], 'Delete this note').click();
  await tick();
  const dlg = document.body.querySelector('dialog');
  assert.ok(dlg, 'asks first');
  dlg.querySelectorAll('button').find((b) => b.textContent === 'Delete').click();
  await tick();
  const del = calls.filter((c) => c.o.method === 'DELETE');
  assert.deepEqual(del.map((c) => c.path), ['/api/insights/explain/x_old']);
  assert.equal(noteCards().length, 1);
  assert.match(noteCards()[0].textContent, /NOTE-NEW/);
  page.unmount();
});

// ------------------------------------------------ 11. note listed under another test
test('a note asked for Hemoglobin is not listed under Glucose; one click, one AI call', async () => {
  const posts = [];
  let pend;
  const { view } = await mountWith(async (path, o = {}) => {
    if (path === '/api/insights/overview') return OVERVIEW;
    if (path.startsWith('/api/insights/analytes/')) {
      const g = decodeURIComponent(path.split('/').pop());
      return detailOf(g, [pt('2026-08-01', 10), pt('2026-09-01', 9.1)]);
    }
    if (path.startsWith('/api/insights/explains/')) return { explains: [] };
    if (path === '/api/insights/explain') { posts.push(o.body); pend = deferred(); return pend.p; }
    throw new Error('unexpected ' + path);
  });
  await tick();
  cards(view)[0].click();                                   // Hemoglobin
  await tick();
  const ask = button(view.trendsPanel, 'Ask the AI to describe this trend');
  ask.click();
  await tick();
  const busy = view.trendsPanel.querySelectorAll('button').find((b) => /Asking the AI/.test(b.textContent));
  assert.ok(busy && busy.hasAttribute('disabled'), 'the button shows it is working');
  busy.click();
  ask.click();
  await tick();
  assert.equal(posts.length, 1, 'a second click sends no second AI call');
  view.backBtn.click();
  await tick();
  cards(view)[1].click();                                   // Glucose
  await tick();
  pend.resolve({ explain: { id: 'x1', group: 'hgb', model: 'chat-model', created: '2026-11-24T15:00:00+00:00',
    text: 'NOTE-FOR-HEMOGLOBIN', banner: BANNER, stale: false }, banner: BANNER, series: [], stats: {} });
  await tick();
  assert.equal(view.trendsPanel.querySelector('h2').textContent, 'Glucose (mg/dL)');
  assert.doesNotMatch(view.trendsPanel.textContent, /NOTE-FOR-HEMOGLOBIN/);
  assert.ok(button(view.trendsPanel, 'Ask the AI to describe this trend'), "Glucose's own button is ready");
  // back on Hemoglobin, its note is there (the list is read again when the test opens)
  page.unmount();
});
