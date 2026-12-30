/* Timeline model tests: grouping, crowding layout math, keyboard model,
 * jump-to-date, compare links, chips, query building. Run:
 *   node --test tests/js/timeline/
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';

const M = await import('../../../static/lanes/timeline/model.js');
const {
  measureLabel, wrapTitle, groupByDate, monthBoundaries, monthLabel,
  layoutRows, rowsDisjoint, keyNav, initialNav, jumpIndex, compareHref,
  focusHref, chipClass, buildQuery, sortEventsDesc, rowMetrics,
  localDay, hasClock, timeLabel, dayLabel, cardLabel, kindLabel, openHref, meaningfulPairs,
  todayKey, splitUpcoming, displayOrder, jumpDisplayIndex, isFollowup,
} = M;

function ev(id, ts, title = 't', card = 'labs', kind = 'panel') {
  return { id, occurred_at: ts, title, card, kind, ref_type: 'study', ref_id: `r${id}` };
}

const LONG120 = 'Comprehensive follow-up recommendations from synthetic '
  + 'multidisciplinary review board including imaging, laboratory and '
  + 'genomic correlation findings 120chars';

/* ---------------- measure + wrap ---------------- */

test('measureLabel is conservative and monotone', () => {
  assert.ok(measureLabel('') >= 6);
  assert.ok(measureLabel('MMMM') > measureLabel('nnnn'));
  assert.ok(measureLabel('iiii') < measureLabel('oooo'));
  assert.ok(measureLabel('abc ') > measureLabel('abc'));
});

test('wrapTitle: short text stays one line, untruncated', () => {
  const r = wrapTitle('CBC panel', 400);
  assert.deepEqual(r.lines, ['CBC panel']);
  assert.equal(r.truncated, false);
});

test('wrapTitle: 120-char title wraps into multiple lines, never dropped', () => {
  for (const width of [240, 360, 640, 1440]) {
    const r = wrapTitle(LONG120, width, 8);
    assert.ok(r.lines.length >= 1, `width ${width}`);
    assert.ok(r.lines.every((l) => measureLabel(l) <= width),
      `every line fits width ${width}`);
    assert.equal(r.lines.join(' ').replace(/\s+/g, ' ').trim().replace(/…$/, '').length,
      LONG120.length, `no characters lost at width ${width}`);
  }
});

test('wrapTitle: unbreakable long word is split by characters', () => {
  const word = 'N^terminal^pro^brain^natriuretic^peptide^measured^by^assay^'.replace(/\^/g, '');
  const r = wrapTitle(word, 100, 50);
  assert.ok(r.lines.length > 1);
  assert.ok(r.lines.every((l) => measureLabel(l) <= 100));
});

test('wrapTitle: maxLines caps with an ellipsis on the last line', () => {
  const r = wrapTitle(LONG120, 200, 2);
  assert.equal(r.lines.length, 2);
  assert.ok(r.lines[1].endsWith('…'));
  assert.ok(measureLabel(r.lines[1]) <= 200);
  assert.equal(r.truncated, true);
});

test('wrapTitle: whitespace collapses; empty is a single empty line', () => {
  assert.deepEqual(wrapTitle('   ', 100).lines, ['']);
  const r = wrapTitle('a   b', 400);
  assert.deepEqual(r.lines, ['a b']);
});

/* ---------------- grouping ---------------- */

test('groupByDate: newest day first, same-day events stay together newest-first', () => {
  const groups = groupByDate([
    ev(1, '2026-10-01', 'oct'),
    ev(3, '2026-11-05T08:00:00', 'nov b'),
    ev(2, '2026-11-05T09:30:00', 'nov a'),
  ]);
  assert.deepEqual(groups.map((g) => g.key), ['2026-11-05', '2026-10-01']);
  assert.deepEqual(groups[0].events.map((e) => e.id), [2, 3]);
  assert.equal(groups[0].month, '2026-11');
  assert.equal(groups[0].year, '2026');
});

test('groupByDate: defensively re-sorts unsorted input', () => {
  const groups = groupByDate([ev(2, '2026-11-02'), ev(1, '2026-11-05')]);
  assert.deepEqual(groups.map((g) => g.key), ['2026-11-05', '2026-11-02']);
});

test('groupByDate: id breaks same-timestamp ties', () => {
  const groups = groupByDate([ev(1, '2026-11-05T08:00:00'), ev(2, '2026-11-05T08:00:00')]);
  assert.deepEqual(groups[0].events.map((e) => e.id), [2, 1]);
});

test('monthLabel maps YYYY-MM to a human label', () => {
  assert.equal(monthLabel('2026-11'), 'November 2026');
  assert.equal(monthLabel('2026-01'), 'January 2026');
  assert.equal(monthLabel('junk'), 'junk');
});

test('monthBoundaries emits one boundary per month change', () => {
  const groups = groupByDate([
    ev(1, '2026-09-30'), ev(2, '2026-10-01'), ev(3, '2026-10-02'), ev(4, '2026-11-01'),
  ]);
  const b = monthBoundaries(groups);
  assert.deepEqual(b.map((x) => x.month), ['2026-11', '2026-10', '2026-09']);
});

/* ---------------- crowding layout math ---------------- */

test('layoutRows: rows have disjoint y-spans (no crowding) with 120-char titles', () => {
  const events = Array.from({ length: 12 }, (_, i) => ev(i + 1, '2026-11-05', LONG120));
  for (const width of [240, 360, 640, 1440]) {
    const layout = layoutRows(events, { density: 'comfy', width });
    assert.ok(rowsDisjoint(layout.rows), `disjoint at width ${width}`);
    assert.equal(layout.rows.length, 12);
    for (const r of layout.rows) assert.ok(r.lines.length >= 1);
  }
});

test('layoutRows: totalHeight is the exact stack (sum of heights + gaps)', () => {
  const events = [ev(1, '2026-11-05', LONG120), ev(2, '2026-11-06', 'short')];
  const { rows, totalHeight, metrics } = layoutRows(events, { density: 'comfy', width: 360 });
  const sum = rows.reduce((a, r) => a + r.height, 0) + metrics.gap * (rows.length - 1);
  assert.equal(totalHeight, sum);
  assert.equal(rows[1].y, rows[0].bottom + metrics.gap);
});

test('layoutRows: longer titles mean taller rows (wrapping, not overlap)', () => {
  const wide = layoutRows([ev(1, '2026-11-05', LONG120)], { width: 360, density: 'comfy' });
  const narrow = layoutRows([ev(1, '2026-11-05', 'short title')], { width: 360, density: 'comfy' });
  assert.ok(wide.rows[0].height > narrow.rows[0].height);
  assert.ok(wide.rows[0].lines.length > 1);
  assert.equal(narrow.rows[0].lines.length, 1);
});

test('layoutRows: compact density packs tighter but stays disjoint', () => {
  const events = Array.from({ length: 8 }, (_, i) => ev(i + 1, '2026-11-05', LONG120));
  const comfy = layoutRows(events, { density: 'comfy', width: 360 });
  const compact = layoutRows(events, { density: 'compact', width: 360 });
  assert.ok(compact.totalHeight < comfy.totalHeight);
  assert.ok(rowsDisjoint(compact.rows));
  assert.ok(rowMetrics('compact').maxLines < rowMetrics('comfy').maxLines);
});

test('layoutRows: unknown density falls back to comfy', () => {
  const layout = layoutRows([ev(1, '2026-11-05')], { density: 'nope', width: 360 });
  assert.equal(layout.density, 'comfy');
});

test('layoutRows: full title always preserved on the row', () => {
  const layout = layoutRows([ev(1, '2026-11-05', LONG120)], { width: 200, density: 'compact' });
  assert.equal(layout.rows[0].fullTitle, LONG120);
});

/* ---------------- keyboard model ---------------- */

test('keyNav: j/k move with wrap-around at both ends', () => {
  let s = initialNav(4);
  assert.equal(s.index, 0);
  s = keyNav(s, 'j', 4); assert.equal(s.index, 1);
  s = keyNav(s, 'j', 4); assert.equal(s.index, 2);
  s = keyNav(s, 'k', 4); assert.equal(s.index, 1);
  s = { index: 3 };
  s = keyNav(s, 'j', 4); assert.equal(s.index, 0); // wrap down->top
  s = { index: 0 };
  s = keyNav(s, 'k', 4); assert.equal(s.index, 3); // wrap top->down
});

test('keyNav: arrows, Home, End work; other keys are ignored', () => {
  assert.equal(keyNav({ index: 0 }, 'ArrowDown', 3).index, 1);
  assert.equal(keyNav({ index: 2 }, 'ArrowUp', 3).index, 1);
  assert.equal(keyNav({ index: 2 }, 'Home', 3).index, 0);
  assert.equal(keyNav({ index: 0 }, 'End', 3).index, 2);
  assert.deepEqual(keyNav({ index: 1 }, 'x', 3), { index: 1, action: null });
  assert.deepEqual(keyNav({ index: 1 }, 'a', 3), { index: 1, action: null });
});

test('keyNav: Enter reports open at the current index', () => {
  const r = keyNav({ index: 2 }, 'Enter', 4);
  assert.deepEqual(r, { index: 2, action: 'open' });
});

test('keyNav: empty list is inert; out-of-range index is clamped', () => {
  assert.deepEqual(keyNav({ index: 0 }, 'j', 0), { index: -1, action: null });
  assert.deepEqual(keyNav(initialNav(0), 'Enter', 0), { index: -1, action: null });
  assert.equal(keyNav({ index: 99 }, 'j', 3).index, 0);
});

/* ---------------- jump-to-date ---------------- */

test('jumpIndex: exact day, newer-than-all, older-than-all', () => {
  const events = [ev(1, '2026-10-01'), ev(2, '2026-11-05'), ev(3, '2026-11-20')];
  assert.deepEqual(jumpIndex(events, '2026-11-05'), { index: 1, matched: true });
  assert.deepEqual(jumpIndex(events, '2026-12-25'), { index: 0, matched: false });
  assert.deepEqual(jumpIndex(events, '2025-01-01'), { index: 2, matched: false });
  // between events -> nearest at-or-before
  assert.deepEqual(jumpIndex(events, '2026-11-10'), { index: 1, matched: false });
});

test('jumpIndex: empty events', () => {
  assert.deepEqual(jumpIndex([], '2026-11-05'), { index: -1, matched: false });
});

/* ---------------- compare links + chips + query ---------------- */

test('compareHref: imaging / labs / generic matrix', () => {
  assert.equal(compareHref('imaging', 'a 1', 'b/2', 'x'), '/app/imaging?compare=a%201,b%2F2');
  assert.equal(compareHref('labs', 'x', 'y', 'Lipid panel'), '/app/labs?analyte=Lipid%20panel');
  assert.equal(compareHref('genomics', 'x', 'y', 'report'), '/app/genomics?then=x&now=y');
  assert.equal(compareHref('', 'x', 'y', 'k'), '/app/timeline?then=x&now=y');
});

test('focusHref builds per-card deep links', () => {
  assert.equal(focusHref('labs', 'L/1'), '/app/labs?focus=L%2F1');
});

test('chipClass: known cards get their colour, unknown falls back', () => {
  assert.equal(chipClass('imaging'), 'chip-imaging');
  assert.equal(chipClass('Labs'), 'chip-labs');
  assert.equal(chipClass('swarm'), 'chip-swarm');
  assert.equal(chipClass('mystery'), 'chip-other');
  assert.equal(chipClass(''), 'chip-other');
});

test('buildQuery: empty, subsets, encoding', () => {
  assert.equal(buildQuery({}), '');
  assert.equal(buildQuery({ cards: ['labs', 'imaging'] }), '?cards=labs,imaging');
  const all = buildQuery({ cards: ['labs'], kinds: ['cbc'], since: '2026-11-01',
    until: '2026-11-30', q: 'lip id', cursor: 'ab/cd+', limit: 50 });
  assert.ok(all.includes('q=lip%20id'));
  assert.ok(all.includes('cursor=ab%2Fcd%2B'));
  assert.ok(all.includes('since=2026-11-01'));
  assert.ok(all.includes('limit=50'));
  assert.equal(all.split('&').length, 7);
});

test('sortEventsDesc orders by ts then id', () => {
  const out = sortEventsDesc([ev(5, '2026-11-01'), ev(9, '2026-11-01'), ev(2, '2026-11-02')]);
  assert.deepEqual(out.map((e) => e.id), [2, 9, 5]);
});

/* ---------------- local dates, names and pairs (2026-11-09 QA pass) ---------------- */
const localKey = (iso) => {
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
};

test('localDay: a date-only value never shifts; a UTC timestamp lands on the local day', () => {
  assert.equal(localDay('2026-11-09'), '2026-11-09');
  assert.equal(localDay(''), '');
  assert.equal(localDay(null), '');
  // 00:02 UTC on the 10th is still the evening of the 9th west of Greenwich:
  // whatever zone the test runs in, the answer is that zone's calendar day
  assert.equal(localDay('2026-11-10T00:02:11+00:00'), localKey('2026-11-10T00:02:11+00:00'));
  assert.equal(localDay('2026-11-05T09:30:00'), '2026-11-05');
  assert.equal(localDay('not-a-date-at-all'), 'not-a-date');
});

test('groupByDate files a UTC evening entry under the reader\'s own day', () => {
  const ts = '2026-11-10T00:02:11+00:00';
  const g = groupByDate([ev(1, ts), ev(2, localKey(ts))]);
  assert.equal(g.length, 1, 'timed and date-only entries of one local day share a group');
  assert.equal(g[0].key, localKey(ts));
  assert.deepEqual(g[0].events.map((e) => e.id), [1, 2], 'timed first, date-only below');
});

test('hasClock / timeLabel: real times are shown locally, date-only and bare midnight are not', () => {
  assert.equal(hasClock('2026-11-09'), false);
  assert.equal(hasClock('2026-11-09T00:00:00'), false);
  assert.equal(hasClock('2026-11-09T00:00:00+00:00'), true);
  assert.equal(hasClock('2026-11-09T09:30:00'), true);
  assert.equal(timeLabel('2026-11-09'), '');
  assert.equal(timeLabel('2026-11-09T00:00:00'), '');
  assert.match(timeLabel('2026-11-09T09:30:00'), /9:30/);
  assert.equal(timeLabel('garbage T99:99'), '');
});

test('dayLabel: readable header for a day key, key passthrough otherwise', () => {
  const label = dayLabel('2026-11-09');
  assert.match(label, /2026/);
  assert.match(label, /9/);
  assert.notEqual(label, '2026-11-09');
  assert.equal(dayLabel('unknown'), 'unknown');
  assert.equal(dayLabel(''), 'No date');
});

test('cardLabel / kindLabel: plain names, catalog titles first', () => {
  assert.equal(cardLabel('swarm'), 'Swarm review');
  assert.equal(cardLabel('careteam'), 'Care team');
  assert.equal(cardLabel('imaging', { imaging: 'Imaging Review' }), 'Imaging Review');
  assert.equal(cardLabel('new-thing'), 'New thing');
  assert.equal(cardLabel(''), 'Other');
  assert.equal(kindLabel('account.created'), 'Account created');
  assert.equal(kindLabel('file_ingested'), 'File ingested');
  assert.equal(kindLabel('run'), 'Run');
  assert.equal(kindLabel(null), '');
});

test('openHref: card page with focus; anchor entries open Proof; bad ids open nothing', () => {
  assert.equal(openHref('meds', 'abc'), '/app/meds?focus=abc');
  assert.equal(openHref('anchor', '7'), '/app/proof?focus=7');
  assert.equal(openHref('../evil', 'x'), null);
  assert.equal(openHref('', 'x'), null);
});

test('meaningfulPairs keeps different-day pairs and drops same-day or broken ones', () => {
  const pair = (a, b) => ({ card: 'imaging', kind: 'study', then: { occurred_at: a }, now: { occurred_at: b } });
  const out = meaningfulPairs([
    pair('2026-03-01', '2026-05-05'),
    pair('2026-11-09', '2026-11-09'),
    pair('2026-11-09T10:00:00', '2026-11-09T15:00:00'),
    { card: 'labs', kind: 'x', then: null, now: { occurred_at: '2026-01-01' } },
    null,
  ]);
  assert.equal(out.length, 1);
  assert.equal(out[0].then.occurred_at, '2026-03-01');
  assert.deepEqual(meaningfulPairs(null), []);
});

test('todayKey is the local calendar day', () => {
  assert.match(todayKey(), /^\d{4}-\d{2}-\d{2}$/);
  assert.equal(todayKey(new Date(2026, 10, 9, 23, 30)), '2026-11-09');
  assert.equal(todayKey(new Date(2026, 0, 1, 0, 5)), '2026-01-01');
});

const fu = (id, ts) => ({ ...ev(id, ts), kind: 'followup' });

test('splitUpcoming: only follow-ups dated after today are "coming up", soonest first', () => {
  const evs = [
    ev(1, '2026-11-01'), ev(2, '2026-11-09'), fu(3, '2026-12-01'), fu(4, '2027-02-08'),
    ev(5, '2026-11-09T10:00:00'),
    ev(6, '2026-11-10'),            // a finished action stamped with tomorrow's (UTC) date
    fu(7, '2026-11-09'),            // a follow-up due today has arrived: not "coming up"
    { ...ev(8, '2026-11-20'), ref_type: 'followup' },
  ];
  const { upcoming, past } = splitUpcoming(evs, '2026-11-09');
  assert.deepEqual(upcoming.map((g) => g.key), ['2026-11-20', '2026-12-01', '2027-02-08']);
  assert.deepEqual(past.map((g) => g.key), ['2026-11-10', '2026-11-09', '2026-11-01']);
  assert.ok(past[0].events.every((e) => e.id === 6), 'the done-today entry is never announced as coming up');
  assert.deepEqual(splitUpcoming(evs, '2030-01-01').upcoming, []);
  assert.deepEqual(splitUpcoming(null, '2026-11-09'), { upcoming: [], past: [] });
});

test('displayOrder is the drawn order: coming up soonest first, then newest to oldest', () => {
  const evs = [ev(1, '2026-11-01'), ev(2, '2026-11-09'), fu(3, '2026-12-01'), fu(4, '2027-02-08')];
  assert.deepEqual(displayOrder(evs, '2026-11-09').map((e) => e.id), [3, 4, 2, 1]);
  assert.deepEqual(displayOrder(evs, '2030-01-01').map((e) => e.id), [4, 3, 2, 1]);
  assert.deepEqual(displayOrder([], '2026-11-09'), []);
});

test('jumpDisplayIndex: exact day, nearest earlier, older than all, empty', () => {
  const ordered = displayOrder([
    ev(1, '2026-10-01'), ev(2, '2026-11-05'), ev(3, '2026-11-09'), fu(4, '2027-02-08'),
  ], '2026-11-09'); // drawn: 4 (coming up), 3, 2, 1
  assert.equal(jumpDisplayIndex(ordered, '2026-11-05', '2026-11-09'), 2);
  assert.equal(jumpDisplayIndex(ordered, '2027-02-08', '2026-11-09'), 0, 'an upcoming day can be jumped to');
  assert.equal(jumpDisplayIndex(ordered, '2026-10-20', '2026-11-09'), 3, 'nearest earlier entry');
  assert.equal(jumpDisplayIndex(ordered, '2026-12-25', '2026-11-09'), 1, 'never lands on a later upcoming entry');
  assert.equal(jumpDisplayIndex(ordered, '2020-01-01', '2026-11-09'), 3, 'older than everything -> oldest');
  assert.equal(jumpDisplayIndex([], '2026-11-05', '2026-11-09'), -1);
  assert.equal(jumpDisplayIndex(ordered, '', '2026-11-09'), 0);
});

test('kindLabel names a follow-up properly', () => {
  assert.equal(kindLabel('followup'), 'Follow-up');
});

test('isFollowup follows the timeline convention (kind or ref_type "followup")', () => {
  assert.equal(isFollowup({ kind: 'followup' }), true);
  assert.equal(isFollowup({ kind: 'Followup' }), true);
  assert.equal(isFollowup({ kind: 'status', ref_type: 'followup' }), true);
  assert.equal(isFollowup({ kind: 'done' }), false);
  assert.equal(isFollowup(null), false);
});
