/* BALM home — tile grid from GET /api/home/cards (CONTRACT §6).
 * TileData: {kind, title, href, rows:[{label,value,hint?}] <=6, badge?:{text,tone},
 * source, as_of (ISO), stale: bool, error: null|"unavailable"}.
 * Edit mode: add from GET /api/home/catalog, remove, move up/down, save via
 * PUT /api/home/layout {kinds}. All controls are real buttons (keyboard reachable). */
import {directory, groups as patientGroups} from './full.mjs';
import {brief,workbench} from './workspace.js';
import { h, el, ui, icon } from '../kit/balm.js';

export const MAX_CARDS = 24; // == balm.core.home.MAX_LAYOUT (P2: every offered lane fits)
export const MAX_ROWS = 6;

/* ---------------- shelves (P2, 2026-11-09; renamed for the W1/W2 nav redesign) ---------------- */

/** The home and the rail group lanes by what the person is doing, not by which
 * engine exists — the four working shelves of the redesigned navigation (My
 * Health, Intelligence, Care, Trust; Today is the home guide itself).
 * Membership is a static map; the server's §8 order still decides
 * order inside a shelf. Non-card routes (lit-team, admin) live here too so the
 * rail can place them; unknown future lanes fall into "More". */
export const SHELVES = Object.freeze([
  Object.freeze({ id: 'records', title: 'My Health', lede: 'What you have on this server',
    kinds: Object.freeze(['records', 'imaging', 'labs', 'genomics', 'visit', 'meds']) }),
  Object.freeze({ id: 'understanding', title: 'Intelligence', lede: 'What your records mean',
    kinds: Object.freeze(['swarm', 'ask', 'lit-team', 'library', 'insights', 'interview']) }),
  Object.freeze({ id: 'care', title: 'Care', lede: 'What to do next, and who is with you',
    kinds: Object.freeze(['case', 'careteam', 'watch', 'advocacy', 'trials', 'timeline']) }),
  Object.freeze({ id: 'trust', title: 'Trust', lede: 'Your account, and proof of who touched your data',
    kinds: Object.freeze(['proof', 'account', 'admin']) }),
]);
export const MORE_SHELF = Object.freeze({ id: 'more', title: 'More', lede: 'Cards this server added', kinds: Object.freeze([]) });

export function shelfFor(kind) {
  return SHELVES.find((s) => s.kinds.includes(kind)) || MORE_SHELF;
}

/** Group items (anything with .kind) into [{shelf, items}] in shelf order, keeping
 * the items' own order inside each shelf; empty shelves are omitted. */
export function groupByShelf(items) {
  const list = Array.isArray(items) ? items.filter((c) => c && typeof c.kind === 'string') : [];
  const out = [];
  for (const shelf of [...SHELVES, MORE_SHELF]) {
    const mine = list.filter((c) => shelfFor(c.kind) === shelf);
    if (mine.length) out.push({ shelf, items: mine });
  }
  return out;
}

/* ---------------- arrange sheet (pure, tested) ---------------- */

/** Rows for the Arrange sheet: every offered kind, grouped by shelf. Shown kinds
 * come first in layout order, hidden ones follow in catalog order. */
export function arrangement(catalog, layout, titles = {}) {
  const offered = Array.isArray(catalog) ? catalog : [];
  const shown = (Array.isArray(layout) ? layout : []).filter((k, i, a) => offered.includes(k) && a.indexOf(k) === i);
  const rows = [
    ...shown.map((kind) => ({ kind, title: titles[kind] || kind, shown: true })),
    ...offered.filter((k) => !shown.includes(k)).map((kind) => ({ kind, title: titles[kind] || kind, shown: false })),
  ];
  return groupByShelf(rows);
}

export function arrangementToLayout(groups) {
  return (groups || []).flatMap((g) => g.items.filter((i) => i.shown).map((i) => i.kind));
}

function cloneGroups(groups) {
  return groups.map((g) => ({ shelf: g.shelf, items: g.items.map((i) => ({ ...i })) }));
}

/** Swap an item with its neighbour inside its shelf; out of range = unchanged copy. */
export function moveItem(groups, shelfId, index, dir) {
  const out = cloneGroups(groups);
  const g = out.find((x) => x.shelf.id === shelfId);
  if (!g) return out;
  const j = index + (dir === 'up' ? -1 : 1);
  if (index < 0 || index >= g.items.length || j < 0 || j >= g.items.length) return out;
  const tmp = g.items[index]; g.items[index] = g.items[j]; g.items[j] = tmp;
  return out;
}

/** Show/hide an item. Refuses to hide the last shown card (the server needs a
 * non-empty layout) and to show a 25th. Returns [groups, ok]. */
export function toggleItem(groups, shelfId, index) {
  const out = cloneGroups(groups);
  const g = out.find((x) => x.shelf.id === shelfId);
  if (!g || index < 0 || index >= g.items.length) return [out, false];
  const item = g.items[index];
  const shownCount = arrangementToLayout(out).length;
  if (item.shown && shownCount <= 1) return [out, false];
  if (!item.shown && shownCount >= MAX_CARDS) return [out, false];
  item.shown = !item.shown;
  return [out, true];
}

/** Canonical catalog: offered kind strings, not invented lane descriptors.
 * Keep server order and future lane IDs; reject paths/markup before navigation. */
export function catalogKinds(payload) {
  if (!payload || !Array.isArray(payload.offered)) throw new TypeError('Card catalog unavailable.');
  return [...new Set(payload.offered.filter((kind) => typeof kind === 'string' && /^[a-z][a-z0-9-]*$/.test(kind)))];
}

/** Human titles from GET /api/home/catalog `titles` ({kind: title}); older
 * servers without the field yield {} and callers fall back to the kind id. */
export function catalogTitles(payload) {
  const out = {};
  const titles = payload && payload.titles;
  if (!titles || typeof titles !== 'object') return out;
  for (const [kind, title] of Object.entries(titles)) {
    if (/^[a-z][a-z0-9-]*$/.test(kind) && typeof title === 'string' && title.trim()) out[kind] = title.trim().slice(0, 60);
  }
  return out;
}

/* ---------------- card state (pure, tested) ---------------- */

/** Values that mean "nothing here": a quiet card is one where every row says so. */
const EMPTY_VALUE = /^(|0|—|–|-|none|never|n\/a|nothing)$/i;

/** A card with nothing to say (no badge, no error, not stale, every row empty)
 * renders as a one-line row instead of a full tile; in edit mode every card is
 * a full tile so the controls are uniform. Nothing is hidden: once a row has a
 * value the card promotes itself back to the full tile with all its rows. */
export function isQuiet(card) {
  const c = card || {};
  if (c.skeleton || c.error || c.stale) return false;
  if (c.badge && c.badge.text) return false;
  const rows = Array.isArray(c.rows) ? c.rows : [];
  return rows.every((r) => EMPTY_VALUE.test(String(r && r.value != null ? r.value : '').trim()));
}

/** One-line state + first action for a quiet card. Unknown lanes get neutral copy. */
export const QUIET_COPY = Object.freeze({
  imaging: Object.freeze(['No scans yet', 'Add scans']),
  labs: Object.freeze(['No lab results yet', 'Upload a result']),
  genomics: Object.freeze(['No DNA files yet', 'Open']), // the card says what it can take on this server
  swarm: Object.freeze(['No runs yet', 'Ask a question']),
  ask: Object.freeze(['No questions asked yet', 'Ask about your records']),
  timeline: Object.freeze(['No events yet', 'Open']),
  account: Object.freeze(['Nothing to review', 'Open']),
  meds: Object.freeze(['No medications listed', 'Add']),
  library: Object.freeze(['Nothing saved yet', 'Search']),
  case: Object.freeze(['No cases yet', 'Open']),
  visit: Object.freeze(['No visits logged', 'Add a visit']),
  interview: Object.freeze(['No sessions yet', 'Start']),
  records: Object.freeze(['No items yet', 'Add or import']),
  trials: Object.freeze(['Nothing on your list', 'Explore']),
  watch: Object.freeze(['Nothing tracked', 'Track something']),
  proof: Object.freeze(['No events to prove yet', 'Open']),
  insights: Object.freeze(['Nothing to show yet', 'Open']),
  careteam: Object.freeze(['No one added yet', 'Add a person']),
  advocacy: Object.freeze(['No records requests yet', 'See what is missing']),
});
const QUIET_DEFAULT = Object.freeze(['Nothing new.', 'Open']);
export function quietCopy(kind) {
  return typeof kind === 'string' && Object.hasOwn(QUIET_COPY, kind) ? QUIET_COPY[kind] : QUIET_DEFAULT;
}

/** "balm.lanes.labs" / "balm/lanes/swarm" / "case db" / "imaging lane" -> "Labs", "Swarm", "Case", "Imaging".
 * The raw string is kept in a title attribute; the contract's source line stays, just in words. */
export function humanSource(source) {
  const raw = String(source == null ? '' : source).trim();
  if (!raw) return '';
  const s = raw.replace(/^balm[./ ]lanes[./]/i, '').replace(/^balm[./ ]/i, '')
    .replace(/\b(lane|db)\b/gi, '').replace(/\s{2,}/g, ' ').replace(/\s+([+·,])/g, ' $1').trim();
  if (!s || s === raw) return raw; // not a module path: leave the lane's own wording alone
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Where each card's numbers come from, in plain words (CONTRACT §6: every tile
 * shows its source). Used when a lane's `source` is an internal name ("balm
 * careteam db", "balm.lanes.labs", "Library + litsearch"); a lane that sends
 * words of its own is shown as written. The raw string stays on the element
 * as a tooltip either way. */
export const SOURCE_COPY = Object.freeze({
  records: 'From your records list',
  imaging: 'From your scans',
  labs: 'From your lab results',
  genomics: 'From your DNA files',
  visit: 'From your visit notes',
  meds: 'From your medication list',
  swarm: 'From your review runs',
  ask: 'From your questions',
  library: 'From your saved papers',
  insights: 'From your lab trends',
  interview: 'From your interviews',
  case: 'From your cases',
  careteam: 'From your care team list',
  watch: 'From your care schedule',
  advocacy: 'From your records requests',
  trials: 'From public trial listings',
  timeline: 'From your timeline',
  proof: 'From your activity log',
  account: 'From your account',
});
const INTERNAL_SOURCE = /^balm\b|[./]|\b(lane|db|engine|ledger|catalog|chain|litsearch)\b/i;
export function sourceLabel(card) {
  const c = card || {};
  const raw = String(c.source == null ? '' : c.source).trim();
  const known = typeof c.kind === 'string' && Object.hasOwn(SOURCE_COPY, c.kind);
  if (known && (!raw || INTERNAL_SOURCE.test(raw))) return SOURCE_COPY[c.kind];
  return humanSource(raw);
}

/** "as of" on every tile, full or one-line: the time alone when it is today,
 * else the kit date. (Full tiles used to print the long form and one-line
 * rows the short one.) */
export function fmtAsOfShort(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return ui.fmtDate(iso);
  const now = new Date();
  const today = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return today ? d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : ui.fmtDate(iso);
}

/** Row values/hints that are dates read as dates, not machine strings:
 *  - a full ISO timestamp: date and time in the reader's own time zone;
 *  - "YYYY-MM-DD HH:MM", a server timestamp a lane cut short (the server
 *    clock is UTC): read as UTC, shown in the reader's own time zone;
 *  - a bare "YYYY-MM-DD": that calendar day, never shifted.
 * Anything else is returned untouched. */
export function fmtMaybeDate(value) {
  const raw = String(value == null ? '' : value);
  const s = raw.trim();
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(s)) return ui.fmtDate(s);
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$/.test(s)) return ui.fmtDate(`${s.replace(' ', 'T')}Z`);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return ui.fmtDate(s);
  return raw;
}

/** At most this many "worth a look" lines; the rest are summed up in one. */
export const GUIDE_MAX_ITEMS = 6;

/** What the guide says today, composed only from the TileData already on the page:
 * badges, held swarm results, consents not all allowed, the next follow-up,
 * cards that could not refresh, and whether the record cards are all empty.
 * Returns {lead, items:[{label, detail, href}], note, text, hint, actions:[{label,
 * href, primary}] (<= 3)}. `items` is one short line per thing worth a look
 * (drawn as a list, each a link to its card); `text` is the same in one string. */
export function todayGuide(cards) {
  const list = Array.isArray(cards) ? cards.filter((c) => c && typeof c === 'object') : [];
  const by = new Map(list.map((c) => [c.kind, c]));
  const row = (c, re) => (c && Array.isArray(c.rows) ? c.rows.find((r) => r && re.test(String(r.label))) : null);
  const needs = [];
  const need = (label, detail, card) => needs.push({ label: String(label), detail: String(detail), href: card && card.href ? String(card.href) : null });
  const actions = [];
  const add = (label, card, primary) => {
    if (!card || !card.href || actions.some((a) => a.href === card.href)) return;
    actions.push({ label, href: String(card.href), primary: !!primary });
  };
  // A reassuring badge ("2FA on", tone pass) is not something to look at; hold/fail/run are.
  for (const c of list) if (c.badge && c.badge.text && !c.error && c.badge.tone !== 'pass') need(c.title || c.kind, c.badge.text, c);
  const swarm = by.get('swarm');
  const held = row(swarm, /^held$/i);
  if (held && Number(held.value) > 0) {
    const n = Number(held.value);
    need((swarm && swarm.title) || 'Swarm review', `${held.value} result${n === 1 ? '' : 's'} waiting for you to release`, swarm);
    add('Release results', swarm);
  }
  const account = by.get('account');
  const consents = row(account, /consent/i);
  const m = consents && /(\d+)\s+of\s+(\d+)/.exec(String(consents.value));
  if (m && m[1] !== m[2]) { need('Consents', `${m[1]} of ${m[2]} allowed`, account); add('Review consents', account); }
  const fu = row(by.get('timeline'), /follow-up/i);
  if (fu && !EMPTY_VALUE.test(String(fu.value).trim())) {
    // The timeline tile carries the follow-up's title as the value and its date as the hint.
    const when = fu.hint && fmtMaybeDate(fu.hint) !== String(fu.hint) ? fmtMaybeDate(fu.hint) : '';
    need('Next follow-up', `${fmtMaybeDate(fu.value)}${when ? ` (${when})` : ''}`, by.get('timeline'));
  }
  const unavailable = list.filter((c) => c.error === 'unavailable').map((c) => c.title || c.kind);
  if (unavailable.length) need(unavailable.join(', '), 'could not be refreshed', null);
  const recordCards = ['records', 'imaging', 'labs', 'genomics', 'visit', 'meds'].map((k) => by.get(k)).filter(Boolean);
  const recordsEmpty = recordCards.length > 0 && recordCards.every(isQuiet);
  let items = needs;
  if (needs.length > GUIDE_MAX_ITEMS) {
    const rest = needs.length - (GUIDE_MAX_ITEMS - 1);
    items = needs.slice(0, GUIDE_MAX_ITEMS - 1).concat([{ label: `${rest} more`, detail: 'on the cards below', href: null }]);
  }
  const lead = needs.length ? 'Worth a look today' : 'Nothing needs you right now.';
  let note = null;
  if (recordsEmpty) {
    note = 'Your records are empty — start by adding what you have: portal downloads, PDFs, even phone photos.';
    add('Add records', recordCards.find((c) => c.href), true);
  }
  add('Ask your records', by.get('ask') || by.get('swarm'));
  const allQuiet = list.length > 0 && list.every(isQuiet);
  const sentences = [needs.length ? `${lead}: ${items.map((i) => `${i.label} — ${i.detail}`).join('; ')}.` : lead];
  if (note) sentences.push(note);
  return {
    lead,
    items,
    note,
    text: sentences.join(' '),
    hint: allQuiet ? 'Every card shows its source and as-of time. Open one to work in it.' : null,
    actions: actions.slice(0, 3),
  };
}

/* ---------------- pure layout ops (tested) ---------------- */

export function moveKind(kinds, i, dir) {
  const out = kinds.slice();
  const j = i + (dir === 'up' ? -1 : 1);
  if (i < 0 || i >= out.length || j < 0 || j >= out.length) return out;
  const tmp = out[i]; out[i] = out[j]; out[j] = tmp;
  return out;
}

export function removeKind(kinds, i) {
  if (i < 0 || i >= kinds.length) return kinds.slice();
  return kinds.slice(0, i).concat(kinds.slice(i + 1));
}

/** Add a kind to the end: no duplicates, cap at MAX_CARDS. Returns [kinds, ok]. */
export function addKind(kinds, kind) {
  if (!kind || kinds.includes(kind) || kinds.length >= MAX_CARDS) return [kinds.slice(), false];
  return [kinds.concat([kind]), true];
}

/** Order for saving = visual order of the layout the user has arranged. */
export function layoutFromCards(cards) {
  return cards.map((c) => c && c.kind).filter(Boolean);
}

export function capRows(rows) {
  if (!Array.isArray(rows)) return [];
  return rows.slice(0, MAX_ROWS);
}

/** Skeleton placeholders while loading. */
export function skeletonCards(n = 6) {
  const out = [];
  for (let i = 0; i < n; i++) out.push({ kind: `skeleton-${i}`, title: '…', skeleton: true });
  return out;
}

/* ---------------- brand glyphs / motion policy (pure, tested) ---------------- */

/* Hand-drawn 24px line glyphs, not markup. Lane ids are allowlisted; visit is
 * the real lane id, visits is a display alias. Unknown future lanes get a leaf. */
const VISIT_GLYPH = Object.freeze([
  'M7 3V7M17 3V7M4 9H20M5 5H19Q21 5 21 7V19Q21 21 19 21H5Q3 21 3 19V7Q3 5 5 5Z',
  'M8 15L11 18L17 12',
]);
export const CARD_GLYPHS = Object.freeze({
  labs: Object.freeze(['M9 3H15M10 3V10L5 18Q4 21 7 21H17Q20 21 19 18L14 10V3', 'M8 15H16M10 18H11']),
  imaging: Object.freeze(['M7 3H4Q3 3 3 4V7M17 3H20Q21 3 21 4V7M3 17V20Q3 21 4 21H7M17 21H20Q21 21 21 20V17', 'M6 12C8 6 16 6 18 12C16 18 8 18 6 12ZM12 9V15M9 12H15']),
  genomics: Object.freeze(['M7 3C7 10 17 14 17 21M17 3C17 10 7 14 7 21', 'M8 5H16M10 9H14M10 15H14M8 19H16']),
  visit: VISIT_GLYPH,
  visits: VISIT_GLYPH,
  records: Object.freeze(['M6 3H14L19 8V21H6Z', 'M14 3V8H19M9 13H16M9 17H16']),
  swarm: Object.freeze(['M12 9.5A2.5 2.5 0 1 0 12 14.5A2.5 2.5 0 1 0 12 9.5Z', 'M4 5H6V7H4ZM18 5H20V7H18ZM4 17H6V19H4ZM18 17H20V19H18ZM6 7L10 10.5M18 7L14 10.5M6 17L10 13.5M18 17L14 13.5']),
  ask: Object.freeze(['M4 5H20V16H12L7 20V16H4Z', 'M10 9A2 2 0 1 1 12.6 10.8Q12 11.3 12 12M12 13.9V14']),
  timeline: Object.freeze(['M3 12H21', 'M7 8V16M12 9V15M17 7V17']),
  account: Object.freeze(['M12 12A4 4 0 1 0 12 4A4 4 0 1 0 12 12Z', 'M4 21C4 17 8 15 12 15S20 17 20 21']),
  meds: Object.freeze(['M4 10H20V18Q20 21 17 21H7Q4 21 4 18Z', 'M4 14H20M9 10V7Q9 5 11 5H13Q15 5 15 7V10']),
  library: Object.freeze(['M4 4H8V20H4ZM9 4H13V20H9Z', 'M14 6L18 5L21 20L17 21Z']),
  case: Object.freeze(['M3 8H21V20H3Z', 'M8 8V5H16V8M3 13H21']),
  interview: Object.freeze(['M4 5H20V15H10L5 19V15H4Z', 'M8 10H16']),
  trials: Object.freeze(['M4 6H20M4 12H14M4 18H9', 'M16 16L18 18L22 13']),
  watch: Object.freeze(['M12 21A9 9 0 1 0 12 3A9 9 0 1 0 12 21Z', 'M12 7V12L15 14']),
  proof: Object.freeze(['M12 3L19 6V12C19 16 16 19 12 21C8 19 5 16 5 12V6Z', 'M9 12L11 14L15 10']),
  insights: Object.freeze(['M3 18L9 11L13 15L21 6', 'M16 6H21V11']),
  careteam: Object.freeze(['M9 11A3 3 0 1 0 9 5A3 3 0 1 0 9 11ZM17 12A2.5 2.5 0 1 0 17 7A2.5 2.5 0 1 0 17 12Z', 'M3 20C3 16 6 14 9 14S15 16 15 20M15 15C18 15 21 17 21 20']),
  advocacy: Object.freeze(['M3 6H21V18H3Z', 'M3 7L12 13L21 7M7 22H17']),
  'lit-team': Object.freeze(['M4 5H11V19H4ZM13 5H20V19H13Z', 'M7 9H8M7 12H8M16 9H17M16 12H17']),
  admin: Object.freeze(['M12 15A3 3 0 1 0 12 9A3 3 0 1 0 12 15Z', 'M12 2V5M12 19V22M2 12H5M19 12H22M4.9 4.9L7 7M17 17L19.1 19.1M4.9 19.1L7 17M17 7L19.1 4.9']),
  leaf: Object.freeze(['M5 19C3 9 11 4 20 4C20 14 15 21 5 19Z', 'M4 21L15 10M8 17L8 12M12 13H17']),
});

export function cardGlyph(kind) {
  const key = typeof kind === 'string' && Object.hasOwn(CARD_GLYPHS, kind) ? kind : 'leaf';
  return h('svg', {
    class: 'card-glyph', 'data-glyph': key, viewBox: '0 0 24 24', width: 22, height: 22,
    fill: 'none', stroke: 'currentColor', 'stroke-width': 1.6, 'stroke-linecap': 'round',
    'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false',
  }, CARD_GLYPHS[key].map((d) => h('path', { d })));
}

/** Reduce render inputs to a bounded CSS entrance slot and interaction policy.
 * Media-query reduction is also enforced live in CSS (including skeletons).
 * No sorting: the slot is the existing payload/visual index, never card kind. */
/** The entrance stagger stays bounded to 12 slots (396 ms) however many cards a
 * home holds: cards past the twelfth share the last slot. */
export const MOTION_SLOTS = 12;
export function reduceCardMotion({ index = 0, editing = false, skeleton = false,
  reduced = false, unavailable = false, linked = true } = {}) {
  const slot = Number.isFinite(index) ? Math.max(0, Math.min(MOTION_SLOTS - 1, Math.floor(index))) : 0;
  const instant = reduced || editing || skeleton;
  return {
    slot: instant ? null : String(slot),
    duration: instant ? 0 : 220,
    delay: instant ? 0 : slot * 16,
    interactive: !instant && !unavailable && !!linked,
  };
}

function leafVeins() {
  return h('svg', {
    class: 'card-veins', viewBox: '0 0 140 88', width: 140, height: 88,
    fill: 'none', stroke: 'currentColor', 'stroke-width': 1, 'stroke-linecap': 'round',
    'aria-hidden': 'true', focusable: 'false', 'pointer-events': 'none',
  }, h('path', { d: 'M30 84C58 65 83 40 127 10M53 68L50 48M53 68L78 71M74 50L73 29M74 50L101 53M96 32L97 14M96 32L119 33' }));
}

/* ---------------- tile rendering (tested with a DOM stub) ---------------- */

function rowEl(r) {
  const value = h('span', { class: 'value' }, fmtMaybeDate(r.value));
  const label = h('span', { class: 'label' }, String(r.label));
  const hint = r.hint ? h('span', { class: 'hint' }, fmtMaybeDate(r.hint)) : null;
  return h('div', { class: 'r' }, h('span', null, label, hint), value);
}

/** A quiet card: glyph · title · one-line state · first action, still an
 * article.tile[data-kind] with source + as-of, still one link to the lane. */
function quietTileEl(c, opts) {
  const copy = quietCopy(c.kind);
  const motion = reduceCardMotion({ ...opts, linked: !!c.href });
  const cls = ['tile', 'tile-quiet'];
  if (motion.interactive) cls.push('card-interactive');
  const tile = h('article', { class: cls, 'data-kind': String(c.kind || ''), 'data-card-enter': motion.slot },
    cardGlyph(c.kind),
    h('div', { class: 'quiet-main' },
      h('h3', null, String(c.title || c.kind || '')),
      h('span', { class: 'quiet-state' }, copy[0])),
    h('span', { class: 'quiet-go', 'aria-hidden': 'true' }, `${copy[1]} →`),
    // Under the text, across the whole row, so it is never cut beside the action.
    h('div', { class: 'tile-foot' },
      h('span', { title: String(c.source || '') }, sourceLabel(c)),
      h('span', { class: 'num', title: `as of ${ui.fmtDate(c.as_of)}` }, `as of ${fmtAsOfShort(c.as_of)}`)));
  if (c.href) tile.appendChild(h('a', { class: 'tile-link', href: String(c.href), 'data-nav': '1', 'aria-label': `Open ${c.title || c.kind}` }));
  return tile;
}

/** tileEl(card, {editing, index, count, onMove, onRemove}) -> .tile element. */
export function tileEl(card, opts = {}) {
  const c = card || {};
  if (!opts.editing && !c.skeleton && isQuiet(c)) return quietTileEl(c, opts);
  const motion = reduceCardMotion({ ...opts, skeleton: !!c.skeleton, unavailable: c.error === 'unavailable', linked: !!c.href });
  const cls = ['tile'];
  if (motion.interactive) cls.push('card-interactive');
  if (c.skeleton) cls.push('skeleton');
  if (c.error === 'unavailable') cls.push('unavailable');
  else if (c.stale) cls.push('stale');
  if (opts.editing) cls.push('is-editing');

  const head = h('div', { class: 'cluster' }, c.skeleton ? null : cardGlyph(c.kind), h('h3', null, String(c.title || c.kind || '')));
  if (c.badge && c.badge.text) head.appendChild(ui.badge(c.badge.text, c.badge.tone));
  if (c.stale && c.error !== 'unavailable') head.appendChild(h('span', { class: 'chip' }, 'stale'));

  const tile = h('article', {
    class: cls, 'data-kind': String(c.kind || ''), 'data-card-enter': motion.slot,
    'aria-busy': c.skeleton ? 'true' : null,
  }, head);
  if (motion.interactive) tile.appendChild(leafVeins());

  if (c.error === 'unavailable') {
    tile.appendChild(h('p', { class: 'muted' }, 'Unavailable right now. This card could not be refreshed; nothing about your records is implied.'));
  } else if (c.skeleton) {
    tile.appendChild(h('div', { class: 'skeleton', 'aria-hidden': 'true' }, 'loading'));
    tile.appendChild(h('div', { class: 'skeleton', 'aria-hidden': 'true' }, 'loading'));
  } else {
    const rows = h('div', { class: 'rows' });
    for (const r of capRows(c.rows)) rows.appendChild(rowEl(r));
    if (capRows(c.rows).length === 0) rows.appendChild(h('span', { class: 'muted' }, 'Nothing new.'));
    tile.appendChild(rows);
  }

  const foot = h('div', { class: 'tile-foot' },
    h('span', { title: String(c.source || '') }, sourceLabel(c)),
    h('span', { class: 'num', title: `as of ${ui.fmtDate(c.as_of)}` }, `as of ${fmtAsOfShort(c.as_of)}`));
  tile.appendChild(foot);

  if (!c.skeleton && c.href && !opts.editing && c.error !== 'unavailable') {
    tile.appendChild(h('a', { class: 'tile-link', href: String(c.href), 'data-nav': '1', 'aria-label': `Open ${c.title || c.kind}` }));
  }
  return tile;
}

/* ---------------- page module ---------------- */

/** The Arrange sheet (P2): every offered card under its shelf, a show/hide
 * checkbox and move up/down inside the shelf. Keyboard-first, no drag. */
function arrangeSheetEl(groups, { onToggle, onMove, onSave, onCancel, dirty, saving }) {
  const sheet = h('div', { class: 'arrange', role: 'group', 'aria-label': 'Arrange your cards' });
  sheet.appendChild(h('p', { class: 'muted' }, 'Tick the cards you want on your home and order them inside each shelf. Save when you are done.'));
  for (const g of groups) {
    const list = h('div', { class: 'arrange-group' }, h('h3', null, g.shelf.title));
    g.items.forEach((item, i) => {
      const title = item.title || item.kind;
      const box = h('input', { type: 'checkbox', id: `arr-${item.kind}`, checked: item.shown ? true : null, 'aria-label': `Show ${title} on home` });
      box.addEventListener('change', () => onToggle(g.shelf.id, i));
      const mk = (label, ic, disabled, fn) => {
        const b = h('button', { class: 'btn btn-quiet small icon', type: 'button', 'aria-label': label, title: label, disabled: disabled ? true : null }, icon(ic));
        b.addEventListener('click', fn);
        return b;
      };
      list.appendChild(h('div', { class: ['arrange-row', item.shown ? null : 'is-hidden'], 'data-kind': item.kind },
        box,
        h('label', { for: `arr-${item.kind}`, class: 'arrange-title' }, cardGlyph(item.kind), h('span', null, title)),
        mk(`Move ${title} up`, 'arrow-up', i === 0, () => onMove(g.shelf.id, i, 'up')),
        mk(`Move ${title} down`, 'arrow-down', i === g.items.length - 1, () => onMove(g.shelf.id, i, 'down'))));
    });
    sheet.appendChild(list);
  }
  const save = h('button', { class: 'btn btn-primary', type: 'button', disabled: dirty && !saving ? null : true }, 'Save layout');
  save.addEventListener('click', onSave);
  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', onCancel);
  sheet.appendChild(h('div', { class: 'arrange-bar' }, h('span', { class: 'muted grow' }, `${arrangementToLayout(groups).length} on your home`), cancel, save));
  return sheet;
}

export default {
  async mount(view, ctx) {
    const api = ctx.api;
    let cards = [];
    const removedCards = new Map(); // Preserve actual server TileData during this edit session.
    let catalog = null;
    let titles = {};
    let editing = false;
    let dirty = false;
    let aborted = false;
    this._abort = () => { aborted = true; };

    /* ERRATA E10: home reads as a V4 stage — eyebrow, serif stage-title
     * greeting, the guide's voice (mark avatar + serif line in its speech
     * panel), then a section of card tiles. Component styling is v4.css's.
     * P1 (2026-11-09): the guide says what matters today, full tiles sit in
     * .home-cards and quiet cards as one-line rows in .home-quiet below. */
    const who = (ctx.user && (ctx.user.display_name || ctx.user.email)) || '';
    const first = who.trim().split(/\s+/)[0] || 'there';
    const hour = new Date().getHours();
    const greet = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
    const editLabel = h('span', null, 'Edit cards');
    const editBtn = h('button', { class: 'btn', type: 'button', 'aria-pressed': 'false' }, icon('settings'), editLabel);
    const count = h('span', { class: 'count' }, '');
    const head = h('div', { class: 'page-head' },
      h('p', { class: 'eyebrow' }, h('span', { class: 'num' }, 'Today'), h('span', { class: 'op' }, new Intl.DateTimeFormat(undefined,{weekday:'long',month:'long',day:'numeric'}).format(new Date()))),
      h('h1', { class: 'stage-title' }, `${greet}, ${first}.`));
    const gbody = h('div', { class: 'gbody' },
      h('span', { class: 'gwho' }, 'BALM · today'),
      h('p', { class: 'gtext' }, 'Looking at your cards…'));
    const guide=h('section',{class:'guide full-guide','aria-label':'Today overview'},gbody);
    const bench=h('div',{class:'bench-host'});
    const section = h('section', { class: 'section', 'aria-label': 'Your cards' },
      h('h2', null, 'Your cards ', count, editBtn));
    const grid = h('div', { class: 'grid home-cards' }); // skeletons, load errors, notices
    const shelves = h('div', { class: 'shelves' });
    section.appendChild(grid);
    section.appendChild(shelves);
    const page = h('div', { class: 'page home' }, head, guide, bench, section);
    view.appendChild(page);

    function renderGuide() {
      if(!available)return;
      const entries=directory({catalog,titles,isAdmin:ctx.user?.role==='admin'});
      el.clear(gbody);brief(gbody,cards,catalog,entries);
      bench.hidden=editing;
      if(!bench.firstChild){const tools=workbench(entries);if(tools)bench.appendChild(tools);}
    }
    let available=false;
    const skeleton = () => { el.clear(grid); el.clear(shelves); for (const s of skeletonCards()) grid.appendChild(tileEl(s, { editing: false })); };

    async function load() {
      available=false;el.clear(gbody);gbody.appendChild(h('p',{class:'gtext',role:'status'},'Checking for updates…'));
      skeleton();
      try {
        const data = await api('/api/home/cards');
        if (aborted) return;
        if(!Array.isArray(data?.cards))throw new Error('No card list');
        available=true;cards = data.cards;render();return true;
      } catch (e) {
        if (aborted) return;
        el.clear(grid);
        available=false;el.clear(gbody);cards=[];count.textContent='';
        const retry=h('button',{class:'btn btn-primary',type:'button'},'Retry');
        retry.addEventListener('click',async()=>{retry.disabled=true;await loadCatalog();if(!aborted)await load();});
        gbody.appendChild(h('div',{class:'focus-copy',role:'status'},h('h2',{class:'gtext'},'Could not check your updates'),h('p',null,'No current status is available.'),retry));
        return false;
      }
    }

    /* P2: cards sit under shelves — full tiles first, then quiet rows, both in
     * layout order inside the shelf. Empty shelves are not drawn. */
    let shelfChoice=null;
    function renderShelves() {
      el.clear(grid);
      el.clear(shelves);
      if (cards.length === 0) {
        grid.appendChild(ui.emptyState('No cards yet', 'Your operator decides which cards this server offers; none are on your home right now.'));
        return;
      }
      let index = 0;
      const shelvesHere=patientGroups(cards);
      const bar=h('div',{class:'shelf-filter',role:'group','aria-label':'Filter card previews'});
      const panels=new Map(),filters=new Map();
      const reveal=id=>{shelfChoice=id;
        for(const [key,sec] of panels)sec.hidden=id!=='all'&&id!==key;
        for(const [key,b]of filters)b.setAttribute('aria-pressed',String(id===key));
      };
      const filter=(key,title)=>{const b=h('button',{type:'button','data-group':key},title);b.addEventListener('click',()=>reveal(key));filters.set(key,b);bar.appendChild(b);};
      filter('all','All cards');shelves.appendChild(bar);
      for (const { shelf, items } of shelvesHere) {
        filter(shelf.id,shelf.title+' · '+items.length);
        const sec = h('section', { class: 'shelf-section', 'aria-labelledby': `shelf-${shelf.id}` },
          h('header', { class: 'shelf-head' }, h('h3', { id: `shelf-${shelf.id}` }, shelf.title), h('p', { class: 'muted' }, shelf.lede)));
        const loud = items.filter((c) => !isQuiet(c));
        const hushed = items.filter((c) => isQuiet(c));
        const full = h('div', { class: 'grid home-cards' });
        // Quiet rows live inside the shelf grid and fill the cells a short row of
        // full tiles leaves empty (3-up: 1 tile -> rows span 2, 2 tiles -> span 1).
        const rem = loud.length % 3;
        const quiet = h('div', { class: 'home-quiet', role: 'group', 'aria-label': `${shelf.title}: cards with nothing new`,
          'data-span': rem === 0 ? '3' : String(3 - rem) });
        for (const c of loud) full.appendChild(tileEl(c, { editing: false, index: index++ }));
        for (const c of hushed) quiet.appendChild(tileEl(c, { editing: false, index: index++ }));
        if (hushed.length) full.appendChild(quiet);
        sec.appendChild(full);
        shelves.appendChild(sec);panels.set(shelf.id,sec);
      }
      // Every card remains mounted. A viewing preference cannot change coverage or the saved layout.
      reveal(filters.has(shelfChoice)?shelfChoice:(panels.has('records')?'records':shelvesHere[0]?.shelf.id||'all'));
    }

    /* Edit mode = the Arrange sheet over the offered catalog; `cards` is not
     * touched until the layout is saved and read back. */
    let groups = null;
    let saving = false;

    async function save() {
      if(saving||aborted||!groups)return;
      const kinds = arrangementToLayout(groups);
      if (!kinds.length) { ui.toast('Keep at least one card on your home.', 'hold'); return; }
      saving = true;
      rerender();
      try {
        await api('/api/home/layout', { method: 'PUT', body: { kinds } });
        dirty = false; editing = false; groups = null;
        if(aborted)return;
        const refreshed=await load();
        if(aborted)return;
        const ok=refreshed&&JSON.stringify(kinds)===JSON.stringify(layoutFromCards(cards));
        ui.toast(ok?'Home layout saved.':'Could not verify the saved layout. Refresh to check.',ok?'pass':'hold');
      } catch (e) {
        ui.toast('Your layout could not be saved. Please try again.', 'fail');
      } finally { saving = false; }
      rerender();
    }

    function renderSheet() {
      el.clear(grid);
      el.clear(shelves);
      if (catalog === null) {
        // Honest outage: the current cards stay visible; nothing can be arranged.
        renderShelves();
        const cell = h('div', null);
        cell.appendChild(ui.degraded('Card catalog unavailable. Close and reopen Edit cards to retry.'));
        grid.appendChild(cell);
        return;
      }
      if (groups === null) {
        const visible=layoutFromCards(cards).filter(k=>catalog.includes(k));
        const all=[...new Set([...visible,...catalog])];
        groups=patientGroups(all.map(kind=>({kind,title:titles[kind]||kind,shown:visible.includes(kind)})));
      }
      if (groups.length === 0) {
        shelves.appendChild(h('p', { class: 'muted' }, 'This server offers no cards to arrange.'));
        return;
      }
      shelves.appendChild(arrangeSheetEl(groups, {
        dirty, saving,
        onToggle: (shelfId, i) => {
          const [next, ok] = toggleItem(groups, shelfId, i);
          if (!ok) ui.toast(arrangementToLayout(groups).length <= 1 ? 'Keep at least one card on your home.' : `Your home holds at most ${MAX_CARDS} cards.`, 'hold');
          else dirty = true;
          groups = next;
          rerender();
        },
        onMove: (shelfId, i, dir) => { groups = moveItem(groups, shelfId, i, dir); dirty = true; rerender(); },
        onSave: save,
        onCancel: async () => { editing = false; dirty = false; groups = null; rerender(); },
      }));
    }

    function render() {
      count.textContent = String(cards.length);
      renderGuide();
      guide.hidden=editing;bench.hidden=editing;
      if(!available&&!editing)return;
      if (editing) renderSheet();
      else renderShelves();
    }

    function rerender() {
      render();
      editBtn.setAttribute('aria-pressed', editing ? 'true' : 'false');
      editLabel.textContent = editing ? 'Done' : 'Edit cards';
    }

    async function loadCatalog() {
      try {
        const payload = await api('/api/home/catalog');
        catalog = catalogKinds(payload);
        titles = catalogTitles(payload);
      } catch { catalog = null; }
    }

    editBtn.addEventListener('click', async () => {
      if (!editing && catalog === null) await loadCatalog();
      if(saving||aborted)return;
      editing = !editing;
      if (!editing && dirty) ui.toast('Layout changes were not saved.', 'hold');
      dirty = false;
      groups = null; // the sheet always starts from the saved layout
      rerender();
    });

    await loadCatalog();
    await load();
  },

  unmount() { if (this._abort) this._abort(); },
};