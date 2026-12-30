/* Insights chart tests: pure scene math + draw pass on a recording ctx
 * (no canvas in node). Run: node --test tests/js/insights/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { THEME_FALLBACK, computeScene, drawScene,
         themeFromDocument } from '../../../static/lanes/insights/chart.js';

const PTS = [
  { date: '2026-05-01', value: 13.5, range_low: 13, range_high: 17, flag: null },
  { date: '2026-06-01', value: 13.6, range_low: 13, range_high: 17, flag: null },
  { date: '2026-07-01', value: 13.4, range_low: 13, range_high: 17, flag: null },
  { date: '2026-08-01', value: 13.5, range_low: 13, range_high: 17, flag: null },
  { date: '2026-09-01', value: 17.9, range_low: 13, range_high: 17, flag: 'H' },
];

test('scene domain includes the reference band and pads it', () => {
  const s = computeScene(PTS);
  assert.ok(s.lo < 13 && s.hi > 17.9, 'band + extremes inside domain');
  assert.ok(s.band, 'band present');
  assert.ok(s.band.yHi < s.band.yLo, 'band y ordered');
  for (const p of s.points) {
    assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y));
    assert.ok(p.y >= s.padT - 1 && p.y <= s.h - s.padB + 1);
  }
});

test('scene marks out-of-band and flagged points as hi', () => {
  const s = computeScene(PTS);
  assert.deepEqual(s.points.map((p) => p.hi),
                   [false, false, false, false, true]);
  const flaggedOnly = computeScene([
    { date: '2026-01-01', value: 5, flag: 'L' },
    { date: '2026-02-01', value: 5, flag: null },
  ]);
  assert.deepEqual(flaggedOnly.points.map((p) => p.hi), [true, false]);
});

test('single point and empty inputs never produce NaN', () => {
  const one = computeScene([{ date: '2026-01-01', value: 13.5 }]);
  assert.equal(one.points.length, 1);
  assert.ok(Number.isFinite(one.points[0].x));
  assert.ok(one.points[0].y > 0 && one.points[0].y < one.h);
  const none = computeScene([]);
  assert.deepEqual(none.points, []);
  assert.ok(Number.isFinite(none.lo) && Number.isFinite(none.hi));
  const junk = computeScene([{ date: 'x', value: NaN }]);
  assert.deepEqual(junk.points, []);
});

test('no band when the report units were converted (honest absence)', () => {
  const s = computeScene([
    { date: '2026-01-01', value: 90.1, range_low: null, range_high: null },
    { date: '2026-02-01', value: 91.2, range_low: null, range_high: null },
  ]);
  assert.equal(s.band, null);
});

test('x ticks are first+last inclusive and labeled with dates', () => {
  const s = computeScene(PTS);
  const xs = s.ticksX.map((t) => t.i);
  assert.equal(xs[0], 0);
  assert.equal(xs[xs.length - 1], PTS.length - 1);
  assert.ok(s.ticksX.length <= 5);
  assert.equal(s.ticksX[0].label, '2026-05-01');
});

function recorder() {
  const ops = [];
  const ctx = new Proxy({}, {
    get(_t, prop) {
      if (prop === '_ops') return ops;
      return (...args) => { ops.push([prop, args]); };
    },
    set(_t, prop, value) { ops.push(['=' + prop, value]); return true; },
  });
  return ctx;
}

test('drawScene paints band first, then grid, line, points', () => {
  const s = computeScene(PTS);
  const ctx = recorder();
  drawScene(ctx, s, THEME_FALLBACK);
  const ops = ctx._ops;
  const bandAt = ops.findIndex((o) => o[0] === 'fillRect');
  const firstPoint = ops.findIndex((o) => o[0] === 'arc');
  const lineAt = ops.findIndex((o) => o[0] === 'lineTo');
  assert.ok(bandAt >= 0 && firstPoint > bandAt);
  assert.ok(lineAt > bandAt && lineAt < firstPoint);
  // exactly one point per data point
  assert.equal(ops.filter((o) => o[0] === 'arc').length, PTS.length);
  // colors come only from the theme (V4 tokens)
  assert.ok(ops.some((o) => o[0] === '=fillStyle' && o[1] === THEME_FALLBACK.band));
  assert.ok(ops.some((o) => o[0] === '=strokeStyle' && o[1] === THEME_FALLBACK.line));
  // flagged point uses the alert fill
  assert.ok(ops.some((o) => o[0] === '=fillStyle' && o[1] === THEME_FALLBACK.hi));
});

test('drawScene with a single point draws no trend line', () => {
  const s = computeScene([{ date: '2026-01-01', value: 13.5 }]);
  const ctx = recorder();
  drawScene(ctx, s, THEME_FALLBACK);
  // replay style state: a lineTo issued while strokeStyle is the TREND
  // color and width 2 is a trend segment (grid lines use the grid color)
  let style = null, width = null, trendLines = 0;
  for (const [op, args] of ctx._ops) {
    if (op === '=strokeStyle') style = args[0];
    else if (op === '=lineWidth') width = args[0];
    else if (op === 'lineTo' && style === THEME_FALLBACK.line && width === 2) {
      trendLines += 1;
    }
  }
  assert.equal(trendLines, 0);
  assert.equal(ctx._ops.filter((o) => o[0] === 'arc').length, 1);
});

test('themeFromDocument falls back to V4 values without styles', () => {
  const t = themeFromDocument(undefined);
  assert.equal(t.line, 'oklch(0.42 0.08 245)');
  assert.equal(t.band, 'oklch(0.93 0.03 155)');
});
