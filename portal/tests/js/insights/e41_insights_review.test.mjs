/* E41, second review of the Insights page (3 December 2026), on the
 * browser-strict kit DOM stub. Every value is synthetic.
 * Run: node --test tests/js/insights/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/insights/page.js')).default;
const { chartPoints, pointRows } = await import('../../../static/lanes/insights/model.js');
const { computeScene } = await import('../../../static/lanes/insights/chart.js');

const tick = async (n = 6) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };
const BANNER = 'AI-generated — verify with your clinician';

function pt(date, value, extra = {}) {
  return { date, value, unit: 'mg/dL', range_low: 70, range_high: 125, range_other_unit: false,
    flag: null, panel: '', needs_confirm: false, ...extra };
}

// Glucose 95, 101, 99 mg/dL (70 to 125), then 6.5 mmol/L (its lab: 3.9 to 6.1, High)
const TWO_UNITS = [
  pt('2026-01-10', 95), pt('2026-03-10', 101), pt('2026-05-10', 99),
  pt('2026-07-10', 117.104, { range_low: null, range_high: null, range_other_unit: true, flag: 'H' }),
];

function mountWith(api) {
  const target = new StubNode('div');
  return page.mount(target, { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} })
    .then((view) => ({ target, view }));
}

const cards = (view) => view.trendsPanel.querySelectorAll('button').filter((b) => b.className.includes('v-analyte'));
const tableRows = (view) => view.trendsPanel.querySelectorAll('.v-points tbody tr');

// ---------------------- a result whose own range is in another unit (blocking 2)
test('no band when a drawn result has no range of its own: another result’s range is not its range', () => {
  const s = computeScene(chartPoints(TWO_UNITS));
  assert.equal(s.band, null, 'the High result is not drawn inside 70 to 125');
  assert.deepEqual(s.points.map((p) => p.hi), [false, false, false, true]);
  // one result with a range, the rest with none: its range is not theirs either
  const one = computeScene([
    { date: '2026-01-10', value: 1.2, range_low: null, range_high: null },
    { date: '2026-03-10', value: 1.25, range_low: null, range_high: null },
    { date: '2026-07-10', value: 1.3, range_low: 0.6, range_high: 1.1, flag: 'H' },
  ]);
  assert.equal(one.band, null);
});

test('the band is still drawn when every drawn result was given the one range', () => {
  const s = computeScene(chartPoints([
    pt('2026-01-10', 95), pt('2026-03-10', 101),
    // not drawn (its number is still to be checked in Labs), so it has no say
    pt('2026-05-10', 9.9, { range_low: null, range_high: null, needs_confirm: true }),
  ]));
  assert.deepEqual([s.band.lo, s.band.hi], [70, 125]);
});

test('pointRows: a range printed in another unit says so, never a dash', () => {
  const rows = pointRows(TWO_UNITS);
  assert.deepEqual(rows.map((r) => r.range), ['70 to 125', '70 to 125', '70 to 125', 'In another unit; see Labs']);
  assert.equal(pointRows([pt('2026-01-10', 95, { range_low: null, range_high: null })])[0].range, '—');
});

test('the page gives no single range for results in two units, and the row says why', async () => {
  const det = { group: 'glu_serum', name: 'Glucose', unit: 'mg/dL', points: TWO_UNITS,
    stats: { n: 4, to_check: 0, latest: { date: '2026-07-10', value: 117.104, flag: 'H' }, range: null,
             ranges_differ: true, baseline_mean: 98.333333, baseline_sd: 3.05505, z: 6.1441 },
    flags: [], banner: BANNER };
  const ov = {
    sources: { labs: { available: true, facts: 4 }, meds: { available: true, meds: 0 },
               records: { available: true, problems: 0 } },
    sources_missing: [],
    analytes: [{ group: 'glu_serum', name: 'Glucose', unit: 'mg/dL', n: 4,
      latest: { date: '2026-07-10', value: 117.104, flag: 'H' }, range: null, z: 6.1441,
      open_flags: 0, flags: [], to_check: 0 }],
    open_flags: 0, latest_run: null, current_input_hash: 'a'.repeat(64), stale: false,
    as_of: '2026-12-03T08:30:00+00:00',
  };
  const { view } = await mountWith(async (path) => {
    if (path === '/api/insights/overview') return ov;
    if (path.startsWith('/api/insights/analytes/')) return det;
    if (path.startsWith('/api/insights/explains/')) return { explains: [] };
    throw new Error('unexpected ' + path);
  });
  await tick();
  cards(view)[0].click();
  await tick();
  const txt = view.trendsPanel.textContent;
  assert.match(txt, /Reference range \(from the lab\)Differs between your results; each result’s range is in the table/);
  assert.doesNotMatch(txt, /Reference range \(from the lab\)70 to 125/);
  const rows = tableRows(view).map((tr) => tr.querySelectorAll('td').map((td) => td.textContent));
  assert.equal(rows[0][2], '70 to 125');
  assert.equal(rows[3][1], '117.1 mg/dL');
  assert.equal(rows[3][2], 'In another unit; see Labs');
  assert.equal(rows[3][3], 'High');
  page.unmount();
});
