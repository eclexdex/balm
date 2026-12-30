/* Home tiles: rendering from fixture TileData (incl. error/stale) + edit-mode layout logic. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const home = await import('../../../static/shell/home.js');
const { tileEl, moveKind, removeKind, addKind, layoutFromCards, capRows, skeletonCards,
  isQuiet, quietCopy, humanSource, sourceLabel, SOURCE_COPY, GUIDE_MAX_ITEMS, fmtMaybeDate, fmtAsOfShort, todayGuide, catalogTitles, CARD_GLYPHS,
  SHELVES, MORE_SHELF, shelfFor, groupByShelf, arrangement, arrangementToLayout, moveItem, toggleItem, MAX_CARDS } = home;

const FIXTURE = {
  kind: 'labs', title: 'Labs', href: '/app/labs',
  rows: [
    { label: 'Panels', value: '12' },
    { label: 'Out of range', value: '2', hint: 'LDL high' },
  ],
  badge: { text: '2 flagged', tone: 'hold' },
  source: 'balm labs lane', as_of: '2026-11-06T22:04:00Z', stale: false, error: null,
};

test('tile renders title, rows with hints, badge and source footer', () => {
  const t = tileEl(FIXTURE);
  assert.equal(t.getAttribute('data-kind'), 'labs');
  assert.equal(t.querySelector('h3').textContent, 'Labs');
  assert.equal(t.querySelectorAll('.rows .r').length, 2);
  assert.ok(t.textContent.includes('Panels'));
  assert.ok(t.textContent.includes('LDL high'));
  const b = t.querySelector('.badge');
  assert.equal(b.getAttribute('class'), 'badge hold');
  // P1: the source reads in words; the raw lane string stays on the element for the curious.
  assert.ok(t.querySelector('.tile-foot').textContent.includes(SOURCE_COPY.labs));
  assert.equal(t.querySelector('.tile-foot span').getAttribute('title'), 'balm labs lane');
  assert.ok(t.querySelector('.tile-foot').textContent.includes('as of'));
});

test('tile is wrapped in a link overlay when not editing', () => {
  const a = tileEl(FIXTURE).querySelector('a.tile-link');
  assert.equal(a.getAttribute('href'), '/app/labs');
  assert.equal(a.getAttribute('aria-label'), 'Open Labs');
});

test('error tile shows unavailable state and no link', () => {
  const t = tileEl({ ...FIXTURE, error: 'unavailable' });
  assert.ok(t.matches('.tile.unavailable'));
  assert.ok(t.textContent.includes('Unavailable right now'));
  assert.equal(t.querySelector('a.tile-link'), null);
});

test('stale tile gets the stale class and chip', () => {
  const t = tileEl({ ...FIXTURE, stale: true });
  assert.ok(t.matches('.tile.stale'));
  assert.equal(t.querySelector('.chip').textContent, 'stale');
});

test('rows are capped at 6', () => {
  const many = { ...FIXTURE, rows: Array.from({ length: 9 }, (_, i) => ({ label: `l${i}`, value: String(i) })) };
  assert.equal(tileEl(many).querySelectorAll('.rows .r').length, 6);
  assert.equal(capRows(many.rows).length, 6);
});

test('skeleton tile is aria-busy with no link', () => {
  const t = tileEl({ kind: 's', title: '…', skeleton: true });
  assert.equal(t.getAttribute('aria-busy'), 'true');
  assert.ok(t.matches('.tile.skeleton'));
  assert.equal(t.querySelector('a'), null);
});

test('empty rows show a friendly placeholder', () => {
  const t = tileEl({ ...FIXTURE, rows: [] });
  assert.ok(t.textContent.includes('Nothing new.'));
});

test('hostile TileData text stays inert', () => {
  const evil = { ...FIXTURE, title: '<script>alert(1)</script>', rows: [{ label: '<img src=x>', value: '<b>no</b>' }] };
  const t = tileEl(evil);
  assert.equal(t.querySelectorAll('script,img,b').length, 0);
  assert.ok(t.textContent.includes('<script>alert(1)</script>'));
});



test('moveKind swaps neighbors and refuses out-of-range', () => {
  const k = ['imaging', 'labs', 'genomics'];
  assert.deepEqual(moveKind(k, 0, 'down'), ['labs', 'imaging', 'genomics']);
  assert.deepEqual(moveKind(k, 1, 'up'), ['labs', 'imaging', 'genomics']);
  assert.deepEqual(moveKind(k, 0, 'up'), k);
  assert.deepEqual(moveKind(k, 2, 'down'), k);
  assert.deepEqual(moveKind(k, -1, 'down'), k);
  assert.deepEqual(k, ['imaging', 'labs', 'genomics'], 'input not mutated');
});

test('removeKind removes by index safely; addKind dedupes and caps at MAX_CARDS (24)', () => {
  assert.deepEqual(removeKind(['a', 'b', 'c'], 1), ['a', 'c']);
  assert.deepEqual(removeKind(['a'], 5), ['a']);
  assert.deepEqual(addKind(['a'], 'b'), [['a', 'b'], true]);
  assert.deepEqual(addKind(['a'], 'a'), [['a'], false]);
  assert.equal(MAX_CARDS, 24);
  const full = Array.from({ length: 24 }, (_, i) => `k${i}`);
  assert.deepEqual(addKind(full, 'new'), [full, false]);
});

test('layoutFromCards derives the save order', () => {
  const cards = [{ kind: 'b' }, { kind: 'a' }, { kind: 'c' }];
  assert.deepEqual(layoutFromCards(cards), ['b', 'a', 'c']);
  assert.deepEqual(layoutFromCards([{ kind: 'x' }, {}, { kind: 'y' }]), ['x', 'y']);
});

test('skeletonCards builds distinct skeleton tiles', () => {
  const sk = skeletonCards(6);
  assert.equal(sk.length, 6);
  assert.ok(sk.every((s) => s.skeleton));
});

/* ---------------- P1 (2026-11-09): quiet cards, today guide, titles ---------------- */

const EMPTY = { kind: 'imaging', title: 'Imaging Review', href: '/app/imaging',
  rows: [{ label: 'Studies', value: '0' }, { label: 'Last study', value: '—' }, { label: 'Pending AI drafts', value: 0 }],
  source: 'imaging lane', as_of: '2026-11-09T16:49:00Z', stale: false, error: null };

test('isQuiet: all-empty rows without badge/error/stale are quiet; anything with a value is not', () => {
  assert.equal(isQuiet(EMPTY), true);
  assert.equal(isQuiet({ ...EMPTY, rows: [] }), true);
  assert.equal(isQuiet({ ...EMPTY, rows: [{ label: 'Two-factor', value: 'On' }] }), false);
  assert.equal(isQuiet({ ...EMPTY, rows: [{ label: 'Events', value: '1' }] }), false);
  assert.equal(isQuiet({ ...EMPTY, badge: { text: 'engine slow', tone: 'hold' } }), false);
  assert.equal(isQuiet({ ...EMPTY, stale: true }), false);
  assert.equal(isQuiet({ ...EMPTY, error: 'unavailable' }), false);
  assert.equal(isQuiet({ kind: 's', skeleton: true }), false);
  assert.equal(isQuiet(null), true, 'a missing card has nothing to say');
});

test('quiet card renders as a one-line row that is still a linked article.tile with source + as-of', () => {
  const t = tileEl(EMPTY);
  assert.ok(t.matches('article.tile.tile-quiet'));
  assert.equal(t.getAttribute('data-kind'), 'imaging');
  assert.equal(t.querySelector('h3').textContent, 'Imaging Review');
  assert.equal(t.querySelector('.quiet-state').textContent, quietCopy('imaging')[0]);
  assert.ok(t.querySelector('.tile-foot').textContent.includes(SOURCE_COPY.imaging));
  assert.ok(t.querySelector('.tile-foot').textContent.includes('as of'));
  assert.equal(t.querySelector('.tile-foot span').getAttribute('title'), 'imaging lane');
  // The source + as-of line sits under the text across the whole row (it was
  // cut to "Imagi…" when it shared a column with the action).
  assert.equal(t.querySelector('.tile-foot').parentNode, t);
  assert.equal(t.querySelector('.quiet-main .tile-foot'), null);
  assert.equal(t.querySelectorAll('.rows .r').length, 0, 'empty rows are not drawn');
  const a = t.querySelector('a.tile-link');
  assert.equal(a.getAttribute('href'), '/app/imaging');
  assert.equal(a.getAttribute('aria-label'), 'Open Imaging Review');
  assert.equal(t.querySelector('.quiet-go').textContent, 'Add scans →');
  assert.equal(t.querySelector('svg.card-glyph').getAttribute('data-glyph'), 'imaging');
});

test('quiet card promotes back to the full tile when a row gets a value, and in edit mode', () => {
  const live = tileEl({ ...EMPTY, rows: [{ label: 'Studies', value: '3' }] });
  assert.equal(live.matches('.tile-quiet'), false);
  assert.equal(live.querySelectorAll('.rows .r').length, 1);
  const editing = tileEl(EMPTY, { editing: true, index: 0, count: 1 });
  assert.equal(editing.matches('.tile-quiet'), false);
  assert.equal(editing.querySelector('a.tile-link'), null, 'editing tiles carry no link');
});

test('quietCopy falls back to neutral copy for unknown/hostile kinds', () => {
  assert.deepEqual(quietCopy('future-lane'), ['Nothing new.', 'Open']);
  assert.deepEqual(quietCopy('__proto__'), ['Nothing new.', 'Open']);
  for (const kind of ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account', 'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam', 'advocacy', 'ask']) {
    assert.equal(quietCopy(kind).length, 2);
  }
});

test('every installed lane has its own glyph; only unknown kinds fall to the leaf', () => {
  const lanes = ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account', 'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam', 'advocacy', 'ask'];
  for (const kind of lanes) assert.ok(Object.hasOwn(CARD_GLYPHS, kind), `glyph for ${kind}`);
  assert.equal(new Set(lanes.map((k) => CARD_GLYPHS[k].join())).size, lanes.length, 'glyphs are distinct');
});

test('humanSource turns module paths into words and keeps unknown strings', () => {
  assert.equal(humanSource('balm.lanes.labs'), 'Labs');
  assert.equal(humanSource('balm/lanes/swarm'), 'Swarm');
  assert.equal(humanSource('imaging lane'), 'Imaging');
  assert.equal(humanSource('case db'), 'Case');
  assert.equal(humanSource('balm medications db'), 'Medications');
  assert.equal(humanSource('balm library db + litsearch'), 'Library + litsearch');
  assert.equal(humanSource('balm timeline'), 'Timeline');
  assert.equal(humanSource('Synthetic fixture'), 'Synthetic fixture');
  assert.equal(humanSource(''), '');
  assert.equal(humanSource(null), '');
});

test('ISO timestamps in row values/hints render as dates; other text is untouched', () => {
  assert.notEqual(fmtMaybeDate('2026-11-09T16:43:42+00:00'), '2026-11-09T16:43:42+00:00');
  assert.ok(/2026/.test(fmtMaybeDate('2026-11-09T16:43:42+00:00')));
  assert.equal(fmtMaybeDate('1 of 5 allowed'), '1 of 5 allowed');
  assert.equal(fmtMaybeDate(0), '0');
  const t = tileEl({ ...EMPTY, rows: [{ label: 'Last event', value: 'Account created', hint: '2026-11-09T16:43:42+00:00' }] });
  assert.equal(t.textContent.includes('2026-11-09T16:43:42+00:00'), false);
});

test('unavailable tile has no link overlay (regression)', () => {
  const t = tileEl({ ...EMPTY, error: 'unavailable' });
  assert.ok(t.matches('.tile.unavailable'));
  assert.equal(t.querySelector('a.tile-link'), null);
});

test('todayGuide: fresh account = nothing needs you + add records, with the one-time hint', () => {
  const cards = [EMPTY, { kind: 'swarm', title: 'Swarm review', href: '/app/swarm', rows: [{ label: 'Runs', value: '0' }, { label: 'Held', value: '0' }], source: 'x', as_of: null, error: null }];
  const g = todayGuide(cards);
  assert.ok(g.text.startsWith('Nothing needs you right now.'));
  assert.ok(g.text.includes('Your records are empty'));
  assert.ok(g.hint);
  assert.deepEqual(g.actions, [{ label: 'Add records', href: '/app/imaging', primary: true }, { label: 'Ask your records', href: '/app/swarm', primary: false }]);
});

test('todayGuide: badges, held results, consents and follow-ups are called out from TileData only', () => {
  const cards = [
    { kind: 'library', title: 'Library', href: '/app/library', badge: { text: 'engine slow', tone: 'hold' }, rows: [], error: null },
    { kind: 'swarm', title: 'Swarm review', href: '/app/swarm', rows: [{ label: 'Held', value: '2' }], error: null },
    { kind: 'account', title: 'Account', href: '/app/account', rows: [{ label: 'Consents', value: '1 of 5 allowed' }], error: null },
    { kind: 'timeline', title: 'Timeline', href: '/app/timeline', rows: [{ label: 'Next follow-up', value: 'Oncology visit' }], error: null },
    { kind: 'labs', title: 'Labs', href: '/app/labs', rows: [{ label: 'Panels', value: '4' }], error: null },
    { kind: 'records', title: 'Records', href: '/app/records', rows: [], error: 'unavailable' },
  ];
  const g = todayGuide(cards);
  assert.equal(g.lead, 'Worth a look today');
  assert.deepEqual(g.items, [
    { label: 'Library', detail: 'engine slow', href: '/app/library' },
    { label: 'Swarm review', detail: '2 results waiting for you to release', href: '/app/swarm' },
    { label: 'Consents', detail: '1 of 5 allowed', href: '/app/account' },
    { label: 'Next follow-up', detail: 'Oncology visit', href: '/app/timeline' },
    { label: 'Records', detail: 'could not be refreshed', href: null },
  ]);
  assert.ok(g.text.startsWith('Worth a look today: Library — engine slow; '));
  assert.equal((g.text.match(/:/g) || []).length, 1, 'one colon, not a run of "Card: state; Card: state"');
  assert.equal(g.note, null);
  assert.equal(g.text.includes('Your records are empty'), false, 'labs has data');
  assert.equal(g.hint, null);
  assert.deepEqual(g.actions.map((a) => a.label), ['Release results', 'Review consents'], 'one action per destination: swarm is already offered as Release results');
  assert.ok(g.actions.every((a) => a.href.startsWith('/app/')));
});

test('todayGuide tolerates garbage and never invents actions without an href', () => {
  assert.equal(todayGuide(null).text, 'Nothing needs you right now.');
  assert.deepEqual(todayGuide([null, 1, 'x', { kind: 'swarm', rows: [{ label: 'Held', value: '3' }] }]).actions, []);
});

test('catalogTitles accepts only valid kinds with non-empty string titles', () => {
  assert.deepEqual(catalogTitles({ offered: ['labs'], titles: { labs: ' Labs ', meds: 'Medications', __proto__: 'x', 'Bad Kind': 'y', trials: '', watch: 7 } }), { labs: 'Labs', meds: 'Medications' });
  assert.deepEqual(catalogTitles({ offered: ['labs'] }), {});
  assert.deepEqual(catalogTitles(null), {});
  assert.deepEqual(catalogTitles({ titles: 'nope' }), {});
});

test('todayGuide ignores reassuring (pass) badges but keeps the card a full tile', () => {
  const account = { kind: 'account', title: 'Account', href: '/app/account', badge: { text: '2FA on', tone: 'pass' }, rows: [{ label: 'Two-factor', value: 'On' }], error: null };
  const g = todayGuide([account]);
  assert.equal(g.text.includes('2FA on'), false);
  assert.ok(g.text.startsWith('Nothing needs you right now.'));
  assert.equal(isQuiet(account), false);
});

test('fmtAsOfShort: time only for today, kit date otherwise, dash for garbage', () => {
  const today = new Date(); today.setHours(9, 5, 0, 0);
  assert.match(fmtAsOfShort(today.toISOString()), /9:05/);
  assert.equal(fmtAsOfShort('2025-03-04T10:00:00Z').includes('2025'), true);
  assert.equal(fmtAsOfShort(null), '—');
});

/* ---------------- P2 (2026-11-09): shelves + arrange sheet ---------------- */

const OFFERED = ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account', 'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam', 'advocacy', 'ask'];

test('shelves: every installed lane has a shelf; unknown lanes fall under More; lit-team/admin are placed too', () => {
  for (const kind of OFFERED) assert.notEqual(shelfFor(kind), MORE_SHELF, kind);
  assert.equal(shelfFor('future-lane'), MORE_SHELF);
  assert.equal(shelfFor('lit-team').id, 'understanding');
  assert.equal(shelfFor('admin').id, 'trust');
  assert.deepEqual(SHELVES.map((s) => s.id), ['records', 'understanding', 'care', 'trust']);
  assert.ok(Object.isFrozen(SHELVES) && SHELVES.every(Object.isFrozen));
});

test('groupByShelf keeps shelf order, keeps item order inside a shelf, omits empty shelves', () => {
  const cards = OFFERED.slice(0, 12).map((kind) => ({ kind }));
  const groups = groupByShelf(cards);
  assert.deepEqual(groups.map((g) => g.shelf.id), ['records', 'understanding', 'care', 'trust']);
  assert.deepEqual(groups[0].items.map((c) => c.kind), ['imaging', 'labs', 'genomics', 'meds', 'visit', 'records']);
  assert.deepEqual(groups[1].items.map((c) => c.kind), ['swarm', 'library', 'interview']);
  assert.deepEqual(groups[2].items.map((c) => c.kind), ['timeline', 'case']);
  assert.deepEqual(groups[3].items.map((c) => c.kind), ['account']);
  assert.deepEqual(groupByShelf([{ kind: 'future-lane' }]).map((g) => g.shelf.id), ['more']);
  assert.deepEqual(groupByShelf([null, 1, { nokind: true }]), []);
});

test('arrangement lists shown kinds first in layout order, then hidden kinds in catalog order, with titles', () => {
  const groups = arrangement(OFFERED, ['labs', 'imaging', 'account', 'nonsense'], { labs: 'Labs', trials: 'Trials' });
  const records = groups.find((g) => g.shelf.id === 'records');
  assert.deepEqual(records.items.map((i) => [i.kind, i.shown]), [['labs', true], ['imaging', true], ['genomics', false], ['meds', false], ['visit', false], ['records', false]]);
  assert.equal(records.items[0].title, 'Labs');
  assert.equal(records.items[1].title, 'imaging');
  assert.deepEqual(arrangementToLayout(groups), ['labs', 'imaging', 'account']);
  assert.deepEqual(arrangementToLayout(arrangement([], [], {})), []);
  assert.deepEqual(arrangement(OFFERED, ['labs', 'labs'], {}).find((g) => g.shelf.id === 'records').items.filter((i) => i.kind === 'labs').length, 1);
});

test('moveItem swaps inside a shelf only; out of range or unknown shelf is a no-op copy', () => {
  const groups = arrangement(OFFERED, ['labs', 'imaging', 'swarm'], {});
  const moved = moveItem(groups, 'records', 1, 'up');
  assert.deepEqual(arrangementToLayout(moved), ['imaging', 'labs', 'swarm']);
  assert.deepEqual(arrangementToLayout(groups), ['labs', 'imaging', 'swarm'], 'input not mutated');
  assert.deepEqual(arrangementToLayout(moveItem(groups, 'records', 0, 'up')), ['labs', 'imaging', 'swarm']);
  assert.deepEqual(arrangementToLayout(moveItem(groups, 'nope', 0, 'down')), ['labs', 'imaging', 'swarm']);
});

test('toggleItem shows/hides, refuses to hide the last card and to show a 25th', () => {
  const groups = arrangement(OFFERED, ['labs'], {});
  let [next, ok] = toggleItem(groups, 'records', 0);
  assert.equal(ok, false, 'last shown card stays');
  assert.deepEqual(arrangementToLayout(next), ['labs']);
  [next, ok] = toggleItem(groups, 'records', 1);
  assert.equal(ok, true);
  assert.deepEqual(arrangementToLayout(next), ['labs', 'imaging']);
  const many = Array.from({ length: 25 }, (_, i) => `lane${i}`);
  const full = arrangement(many, many.slice(0, 24), {});
  const [same, refused] = toggleItem(full, 'more', 24);
  assert.equal(refused, false);
  assert.equal(arrangementToLayout(same).length, 24);
  assert.deepEqual(toggleItem(groups, 'records', 99)[1], false);
});

/* ---------------- QA pass (2026-11-09): dates, source words, the guide list ---------------- */

test('row dates: a cut-short server stamp is read as UTC, a bare day is never shifted', () => {
  // "YYYY-MM-DD HH:MM" is what a lane sends when it cuts a UTC timestamp short.
  assert.equal(fmtMaybeDate('2026-11-10 00:31'), fmtMaybeDate('2026-11-10T00:31:00Z'));
  assert.notEqual(fmtMaybeDate('2026-11-10 00:31'), '2026-11-10 00:31');
  // A calendar day (a visit, a due date) prints as that day in every time zone.
  assert.equal(fmtMaybeDate('2027-02-08'), 'Feb 8, 2027');
  assert.equal(fmtMaybeDate(' 2027-02-08 '), 'Feb 8, 2027');
  for (const text of ['2027-02-08 soon', '12', 'On', '2026-13', '—']) assert.equal(fmtMaybeDate(text), text);
  const t = tileEl({ ...EMPTY, rows: [{ label: 'Next follow-up', value: 'Clinic visit', hint: '2027-02-08' }, { label: 'Last run', value: '2026-11-09 20:45' }] });
  assert.equal(t.textContent.includes('2027-02-08'), false);
  assert.equal(t.textContent.includes('2026-11-09 20:45'), false);
  assert.ok(t.textContent.includes('Feb 8, 2027'));
});

test('full tiles and one-line rows print "as of" the same way', () => {
  const stamp = '2025-03-04T10:00:00Z';
  const full = tileEl({ ...FIXTURE, as_of: stamp }).querySelector('.tile-foot .num');
  const quiet = tileEl({ ...EMPTY, as_of: stamp }).querySelector('.tile-foot .num');
  assert.equal(full.textContent, quiet.textContent);
  assert.equal(full.textContent, `as of ${fmtAsOfShort(stamp)}`);
  assert.equal(full.getAttribute('title'), quiet.getAttribute('title'));
});

test('source line: internal names become plain words; a lane\'s own words are kept', () => {
  for (const [kind, source] of [['library', 'balm library db + litsearch'], ['careteam', 'balm careteam db'], ['labs', 'balm.lanes.labs'],
    ['swarm', 'balm/lanes/swarm'], ['insights', 'balm insights engine'], ['proof', 'balm audit chain + anchors'],
    ['trials', 'trials catalog — public ClinicalTrials.gov sample'], ['imaging', 'imaging lane'], ['case', 'case db'], ['meds', '']]) {
    assert.equal(sourceLabel({ kind, source }), SOURCE_COPY[kind], `${kind}: ${source}`);
  }
  assert.equal(sourceLabel({ kind: 'labs', source: 'Your clinic portal' }), 'Your clinic portal');
  assert.equal(sourceLabel({ kind: 'future-lane', source: 'balm future db' }), 'Future');
  assert.equal(sourceLabel({ kind: '__proto__', source: 'x lane' }), 'X');
  assert.equal(sourceLabel(null), '');
  for (const words of Object.values(SOURCE_COPY)) assert.equal(/\b(db|lane|engine|ledger|litsearch|catalog)\b/i.test(words), false, words);
});

test('quiet copy names no file format and offers no upload the DNA card would refuse', () => {
  for (const kind of Object.keys(home.QUIET_COPY)) assert.equal(/dicom|vcf|fhir/i.test(quietCopy(kind).join(' ')), false, kind);
  assert.equal(/upload/i.test(quietCopy('genomics').join(' ')), false);
});

test('todayGuide: a dated follow-up reads title then day; long lists are capped with a count', () => {
  const tl = { kind: 'timeline', title: 'Timeline', href: '/app/timeline', rows: [{ label: 'Next follow-up', value: 'Case review due: knee', hint: '2027-02-08' }], error: null };
  assert.deepEqual(todayGuide([tl]).items, [{ label: 'Next follow-up', detail: 'Case review due: knee (Feb 8, 2027)', href: '/app/timeline' }]);
  const none = { ...tl, rows: [{ label: 'Next follow-up', value: '—', hint: 'none scheduled' }] };
  assert.deepEqual(todayGuide([none]).items, []);
  const many = Array.from({ length: GUIDE_MAX_ITEMS + 3 }, (_, i) => ({ kind: `k${i}`, title: `Card ${i}`, href: `/app/k${i}`, badge: { text: 'review needed', tone: 'hold' }, rows: [], error: null }));
  const g = todayGuide(many);
  assert.equal(g.items.length, GUIDE_MAX_ITEMS);
  assert.deepEqual(g.items[GUIDE_MAX_ITEMS - 1], { label: '4 more', detail: 'on the cards below', href: null });
});
