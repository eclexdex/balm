/* BALM timeline model — pure logic for the Timeline page (CONTRACT §8).
 * Ported from reference/spine-shell/timeline.js (layout/measure ideas) and
 * reworked for a VERTICAL timeline: instead of truncating long labels into a
 * crowded horizontal axis, titles WRAP into stacked lines and every row grows
 * downward with a fixed gap, so rows can never overlap (pairwise disjoint
 * y-spans by construction). No DOM, no imports — unit-testable under node. */

/* ---------------- conservative text measurement (ported) ----------------
 * Advance-width model for a 14px system font (Helvetica/Arial worst case).
 * The estimate must be >= the real rendered width, never under it. */
const WIDE_CHARS = new Set('MWmw@%&');
const NARROW_CHARS = new Set("iIljt1.,:;'|!");

export function measureLabel(text) {
  const s = String(text ?? '');
  let w = 6;
  for (const ch of s) {
    if (ch === ' ') w += 4;
    else if (WIDE_CHARS.has(ch)) w += 14.5;
    else if (ch >= 'A' && ch <= 'Z') w += 11.5;
    else if (NARROW_CHARS.has(ch)) w += 4.2;
    else w += 9;
  }
  return Math.ceil(w);
}

/* ---------------- word wrap with hard break + ellipsis ----------------
 * Greedy word wrap against a pixel budget. A single word wider than the
 * budget is broken by characters (medical labels do this: analyte names,
 * accession numbers). The final line is ellipsized only when maxLines is
 * hit; the FULL title always survives in the DOM via title/aria attributes
 * (page.js responsibility). Returns {lines, truncated}. */
export function wrapTitle(text, maxWidth, maxLines = 6) {
  const t = String(text ?? '').replace(/\s+/g, ' ').trim();
  if (!t) return { lines: [''], truncated: false };
  if (measureLabel(t) <= maxWidth) return { lines: [t], truncated: false };

  const words = t.split(' ');
  const lines = [];
  let cur = '';
  const pushCur = () => { if (cur) { lines.push(cur); cur = ''; } };

  for (const word of words) {
    const cand = cur ? cur + ' ' + word : word;
    if (measureLabel(cand) <= maxWidth) { cur = cand; continue; }
    if (cur) { pushCur(); }
    if (measureLabel(word) <= maxWidth) { cur = word; continue; }
    // hard-break the oversized word by characters
    let piece = '';
    for (const ch of word) {
      if (measureLabel(piece + ch) > maxWidth && piece) { lines.push(piece); piece = ch; }
      else piece += ch;
    }
    cur = piece;
  }
  pushCur();

  if (lines.length > maxLines) {
    const kept = lines.slice(0, maxLines);
    let last = kept[maxLines - 1];
    while (last.length > 1 && measureLabel(last + '…') > maxWidth) last = last.slice(0, -1);
    kept[maxLines - 1] = last + '…';
    return { lines: kept, truncated: true };
  }
  return { lines, truncated: true };
}

/* ---------------- dates in the reader's own time zone ----------------
 * The server stores timestamps in UTC ("2026-11-10T00:02:11+00:00"). Cutting
 * that string would file an evening event under tomorrow's date and print a
 * UTC clock time, so every day key and clock label below goes through the
 * reader's local calendar. A date-only value ("2026-11-09") is a calendar day
 * as written and never shifts. */
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const CLOCK = /[T ](\d{1,2}):(\d{2})(?::(\d{2}))?/;
const ZONE = /(Z|[+-]\d{2}:?\d{2})$/;
const pad2 = (n) => String(n).padStart(2, '0');

export function eventKey(e) {
  return String(e.occurred_at ?? '');
}

/** The local calendar day ("YYYY-MM-DD") a timestamp falls on. */
export function localDay(ts) {
  const s = String(ts ?? '').trim();
  if (!s) return '';
  if (DATE_ONLY.test(s)) return s;
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s.slice(0, 10);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** True when the value carries a real clock time (not just a date, and not a
 * zone-less midnight, which lanes use to mean "that day"). */
export function hasClock(ts) {
  const s = String(ts ?? '').trim();
  const m = CLOCK.exec(s);
  if (!m) return false;
  const midnight = Number(m[1]) === 0 && Number(m[2]) === 0 && Number(m[3] || 0) === 0;
  return !(midnight && !ZONE.test(s));
}

function clockMs(e) {
  if (!hasClock(eventKey(e))) return -Infinity; // date-only entries sit below timed ones
  const t = new Date(eventKey(e)).getTime();
  return Number.isNaN(t) ? -Infinity : t;
}

let timeFmt = null;
let dayFmt = null;

/** "3:45 PM" in the reader's time zone; '' for a date-only entry. */
export function timeLabel(ts) {
  if (!hasClock(ts)) return '';
  const d = new Date(String(ts).trim());
  if (Number.isNaN(d.getTime())) return '';
  if (!timeFmt) timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
  return timeFmt.format(d);
}

/** "Mon, Nov 9, 2026" for a day key; the key itself when it is not a date. */
export function dayLabel(key) {
  const k = String(key ?? '');
  if (!DATE_ONLY.test(k)) return k || 'No date';
  if (!dayFmt) {
    dayFmt = new Intl.DateTimeFormat(undefined, {
      weekday: 'short', year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC',
    });
  }
  return dayFmt.format(new Date(`${k}T00:00:00Z`));
}

/* ---------------- date grouping ----------------
 * events -> day groups, newest local day first; inside a day timed entries
 * come newest first, then date-only entries; id breaks ties. Every list the
 * page shows or navigates goes through this one order. */
export function sortEventsDesc(events) {
  return [...(Array.isArray(events) ? events : [])].sort((a, b) => {
    const da = dayKey(a);
    const db = dayKey(b);
    if (da !== db) return db.localeCompare(da);
    const ta = clockMs(a);
    const tb = clockMs(b);
    if (ta !== tb) return tb > ta ? 1 : -1;
    return Number(b.id) - Number(a.id);
  });
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
  'August', 'September', 'October', 'November', 'December'];

export function dayKey(e) { return localDay(eventKey(e)); }
export function monthLabel(ym) {
  const m = /^(\d{4})-(\d{2})$/.exec(String(ym));
  return m ? `${MONTHS[Number(m[2]) - 1]} ${m[1]}` : String(ym);
}

export function groupByDate(events) {
  const evs = sortEventsDesc(events);
  const groups = [];
  const byKey = new Map();
  for (const e of evs) {
    const k = dayKey(e) || 'unknown';
    let g = byKey.get(k);
    if (!g) {
      g = { key: k, year: k.slice(0, 4), month: k.slice(0, 7), day: k.slice(0, 10), events: [] };
      byKey.set(k, g);
      groups.push(g);
    }
    g.events.push(e);
  }
  return groups;
}

/* Month boundaries between groups (for rendered year/month headers). */
export function monthBoundaries(groups) {
  const out = [];
  for (const g of groups) {
    const last = out[out.length - 1];
    if (!last || last.month !== g.month) out.push({ month: g.month, beforeKey: g.key });
  }
  return out;
}

/* ---------------- row layout (the crowding fix) ----------------
 * Rows stack top-to-bottom: y[i+1] = y[i] + height[i] + GAP. Disjoint
 * y-spans are guaranteed by construction (monotone stack + positive gap).
 * density 'comfy': roomy rows, up to 6 title lines;
 * density 'compact': tight rows, up to 3 title lines. */
export const DENSITIES = ['comfy', 'compact'];

export function rowMetrics(density) {
  return density === 'compact'
    ? { gap: 6, padY: 6, lineH: 16, maxLines: 3, base: 18, minH: 30 }
    : { gap: 10, padY: 10, lineH: 20, maxLines: 6, base: 22, minH: 48 };
}

export function layoutRows(events, { density = 'comfy', width = 360, indent = 0 } = {}) {
  const m = rowMetrics(DENSITIES.includes(density) ? density : 'comfy');
  const textW = Math.max(80, width - indent);
  let y = 0;
  const rows = sortEventsDesc(events).map((e) => {
    const title = String(e.title ?? '');
    const { lines, truncated } = wrapTitle(title, textW, m.maxLines);
    const h = Math.max(m.minH, m.padY * 2 + m.base + (lines.length - 1) * m.lineH);
    const row = {
      event: e,
      y,
      height: h,
      bottom: y + h,
      lines,
      truncated,
      fullTitle: title,
    };
    y += h + m.gap;
    return row;
  });
  // no trailing gap: totalHeight = sum(heights) + gap*(n-1)
  return { rows, totalHeight: rows.length ? y - m.gap : 0,
    density: DENSITIES.includes(density) ? density : 'comfy', metrics: m };
}

/* Layout law used by tests (and a dev assert in the page): every pair of
 * rows has disjoint y-spans — [a.y, a.bottom) ∩ [b.y, b.bottom) = ∅. */
export function rowsDisjoint(rows) {
  for (let i = 1; i < rows.length; i++) {
    if (rows[i].y < rows[i - 1].bottom) return false; // gap >= 0 required
  }
  return rows.every((r) => r.height >= 1 && r.lines.length >= 1);
}

/* ---------------- keyboard model (j/k + Enter, phone-safe) ----------------
 * Pure reducer: (state, key, count) -> {index, action}
 * action: 'open' (Enter), 'moved' (selection changed), null (ignored). */
export function initialNav(count) {
  return { index: count > 0 ? 0 : -1 };
}

export function keyNav(state, key, count) {
  if (count <= 0) return { index: -1, action: null };
  const i = Math.max(0, Math.min(count - 1, state.index));
  switch (key) {
    case 'j': case 'J': case 'ArrowDown':
      return { index: (i + 1) % count, action: 'moved' };
    case 'k': case 'K': case 'ArrowUp':
      return { index: (i - 1 + count) % count, action: 'moved' };
    case 'Home': return { index: 0, action: 'moved' };
    case 'End': return { index: count - 1, action: 'moved' };
    case 'Enter': return { index: i, action: 'open' };
    default: return { index: i, action: null };
  }
}

/* ---------------- jump-to-date ----------------
 * Index of the first event (in desc order) on or before the target date;
 * 0 if the target is newer than everything, count-1 if older. */
export function jumpIndex(events, dateStr) {
  const target = String(dateStr || '').slice(0, 10);
  const evs = sortEventsDesc(events);
  if (!target || evs.length === 0) return { index: evs.length ? 0 : -1, matched: false };
  for (let i = 0; i < evs.length; i++) {
    if (dayKey(evs[i]) <= target) return { index: i, matched: dayKey(evs[i]) === target };
  }
  return { index: evs.length - 1, matched: false };
}

/* ---------------- then/now compare links (mirror of the Python engine) ---------------- */
function q(v) { return encodeURIComponent(String(v ?? '')); }

export function compareHref(card, thenRef, nowRef, kind) {
  const c = String(card || '').toLowerCase();
  if (c === 'imaging') return `/app/imaging?compare=${q(thenRef)},${q(nowRef)}`;
  if (c === 'labs') return `/app/labs?analyte=${q(kind)}`;
  return `/app/${c || 'timeline'}?then=${q(thenRef)}&now=${q(nowRef)}`;
}

export function focusHref(card, refId) {
  return `/app/${String(card || 'timeline')}?focus=${q(refId)}`;
}

/* ---------------- plain names for cards and entry types ----------------
 * Events carry internal ids ("swarm", "careteam", "account.created"). The
 * page shows the card's own title (from the catalog when it is at hand) and a
 * readable entry type; the ids stay in the data and the export. */
export const CARD_LABELS = Object.freeze({
  imaging: 'Imaging', labs: 'Labs', genomics: 'DNA/RNA', meds: 'Medications',
  visit: 'Visits', records: 'Records', swarm: 'Swarm review', library: 'Library',
  interview: 'Interview', insights: 'Insights', timeline: 'Timeline',
  case: 'Cases', trials: 'Trials', watch: 'Care watch', careteam: 'Care team',
  account: 'Account', proof: 'Proof & integrity', anchor: 'Proof & integrity',
});

function sentence(raw) {
  const s = String(raw ?? '').replace(/[._-]+/g, ' ').replace(/\s+/g, ' ').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

export function cardLabel(card, titles) {
  const c = String(card ?? '').toLowerCase();
  const fromCatalog = titles && typeof titles === 'object' ? titles[c] : null;
  return (typeof fromCatalog === 'string' && fromCatalog) || CARD_LABELS[c] || sentence(c) || 'Other';
}

const KIND_WORDS = Object.freeze({ followup: 'Follow-up' });

export function kindLabel(kind) {
  const k = String(kind ?? '').toLowerCase();
  return KIND_WORDS[k] || sentence(kind);
}

/** Today's calendar day in the reader's time zone ("YYYY-MM-DD"). */
export function todayKey(now = new Date()) {
  return localDay(now.toISOString());
}

/** A follow-up, by the timeline's own convention: a card schedules one by
 * emitting a future-dated event with kind (or ref_type) "followup". */
export function isFollowup(e) {
  return String(e && e.kind || '').toLowerCase() === 'followup'
    || String(e && e.ref_type || '').toLowerCase() === 'followup';
}

/** Split events into what is still to come and what has happened, each as
 * day groups. "Coming up" is a follow-up dated after today — nothing else:
 * some cards stamp a finished action with a date-only UTC day, which in the
 * evening is tomorrow's date here, and a thing already done must never be
 * announced as coming up. Upcoming days are soonest first. */
export function splitUpcoming(events, today = todayKey()) {
  const later = [];
  const rest = [];
  for (const e of Array.isArray(events) ? events : []) {
    (isFollowup(e) && dayKey(e) > today ? later : rest).push(e);
  }
  return { upcoming: groupByDate(later).reverse(), past: groupByDate(rest) };
}

/** Events in the exact order the page draws them (coming up soonest first,
 * then newest to oldest). The keyboard walks this same list, so j/k always
 * move to the row above or below. */
export function displayOrder(events, today = todayKey()) {
  const { upcoming, past } = splitUpcoming(events, today);
  return [...upcoming, ...past].flatMap((g) => g.events);
}

/** Jump-to-date over the drawn order: the first entry on that day; failing
 * that, the nearest earlier entry that has happened; -1 for an empty list. */
export function jumpDisplayIndex(ordered, dateStr, today = todayKey()) {
  const list = Array.isArray(ordered) ? ordered : [];
  const target = String(dateStr || '').slice(0, 10);
  if (!list.length) return -1;
  if (!target) return 0;
  const exact = list.findIndex((e) => dayKey(e) === target);
  if (exact >= 0) return exact;
  const coming = (e) => isFollowup(e) && dayKey(e) > today;
  const earlier = list.findIndex((e) => !coming(e) && dayKey(e) < target);
  if (earlier >= 0) return earlier;
  return list.length - 1; // older than everything: the oldest entry
}

/** Where a row opens. Cards without a page of their own map to the card that
 * shows them (anchor entries live under Proof & integrity). */
export function openHref(card, refId) {
  const c = String(card ?? '').toLowerCase();
  if (!/^[a-z][a-z0-9-]*$/.test(c)) return null;
  return focusHref(c === 'anchor' ? 'proof' : c, refId);
}

/** Earlier/latest pairs worth showing: both halves present and on different
 * days. The server pairs the two newest entries of one type, so two entries
 * from the same day (the same medicine saved twice, a case halted and resumed)
 * are not a comparison. */
export function meaningfulPairs(pairs) {
  return (Array.isArray(pairs) ? pairs : []).filter((p) => p && p.then && p.now
    && localDay(p.then.occurred_at) && localDay(p.then.occurred_at) !== localDay(p.now.occurred_at));
}

/* ---------------- card chips ---------------- */
export const CARD_CLASSES = {
  imaging: 'chip-imaging', labs: 'chip-labs', genomics: 'chip-genomics',
  swarm: 'chip-swarm', timeline: 'chip-timeline', account: 'chip-account',
  anchor: 'chip-anchor',
};
export function chipClass(card) {
  return CARD_CLASSES[String(card || '').toLowerCase()] || 'chip-other';
}

/* ---------------- query building (filters -> API query string) ---------- */
export function buildQuery(f = {}) {
  const parts = [];
  if (Array.isArray(f.cards) && f.cards.length) parts.push(`cards=${f.cards.map(q).join(',')}`);
  if (Array.isArray(f.kinds) && f.kinds.length) parts.push(`kinds=${f.kinds.map(q).join(',')}`);
  if (f.since) parts.push(`since=${q(f.since)}`);
  if (f.until) parts.push(`until=${q(f.until)}`);
  if (f.q) parts.push(`q=${q(f.q)}`);
  if (f.cursor) parts.push(`cursor=${q(f.cursor)}`);
  if (f.limit) parts.push(`limit=${q(f.limit)}`);
  return parts.length ? `?${parts.join('&')}` : '';
}
