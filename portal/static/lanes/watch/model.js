/* BALM Watch page model (pure functions, no DOM).
 * Mirrors the server validators in balm/lanes/watch/engine.py so bad input
 * is caught before the network, plus the board view logic.
 * D11: there is NO notification surface but this board — the copy helpers
 * below keep that statement consistent everywhere it appears. */

export const LIMITS = {
  title: 200, note: 2000, eventNote: 500, artifact: 64, q: 200,
};
export const CATEGORIES = ['lab', 'imaging', 'visit', 'other'];
export const UNITS = [
  { value: 'd', label: 'days' },
  { value: 'w', label: 'weeks' },
  { value: 'm', label: 'months' },
];
export const SNOOZE_CHOICES = [
  { days: 1, label: '1 day' },
  { days: 7, label: '1 week' },
  { days: 30, label: '1 month' },
  { days: 90, label: '3 months' },
];
export const NO_NOTIFY_LINE =
  'BALM never contacts you about these: no email, no push to your phone. ' +
  'This board is the only place they show, so check it when you sign in.';
export const INTRO =
  'Keep track of care that comes round again, such as a blood test every three months or a yearly scan. ' +
  'Add each one once, and this page shows what is overdue and what is coming up.';

export const CATEGORY_LABELS = {
  lab: 'Lab test', imaging: 'Scan or imaging', visit: 'Visit or appointment', other: 'Something else',
};
export function categoryLabel(cat) {
  return CATEGORY_LABELS[cat] || 'Something else';
}

const DAY = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
/** '2026-12-01' -> 'Dec 1, 2026' (dates here are calendar days, never shifted by time zone). */
export function fmtDay(iso) {
  if (!isIsoDate(String(iso || ''))) return iso ? String(iso) : '';
  return DAY.format(new Date(iso + 'T00:00:00Z'));
}

/** When the item will next be due, using the same calendar rule as the server
 *  (months keep the day of the month, clamped to the month's last day). */
export function nextDuePreview(form) {
  const f = form || {};
  const anchor = String(f.anchor_date || '').trim();
  const n = Number(f.cadence_n);
  if (!isIsoDate(anchor) || !Number.isInteger(n) || n < 1 || n > 120) return '';
  if (f.cadence_unit === 'd') return addDays(anchor, n);
  if (f.cadence_unit === 'w') return addDays(anchor, 7 * n);
  if (f.cadence_unit !== 'm') return '';
  const [y, m, d] = anchor.split('-').map(Number);
  const total = m - 1 + n;
  const year = y + Math.floor(total / 12), month = total % 12;          // month 0..11
  const last = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, month, Math.min(d, last))).toISOString().slice(0, 10);
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const ARTIFACT_RE = /^[A-Za-z0-9_.\-]{1,64}$/;

/* -------------------------------------------------------------- dates */
export function isIsoDate(v) {
  if (typeof v !== 'string' || !DATE_RE.test(v)) return false;
  const d = new Date(v + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return false;
  return d.toISOString().slice(0, 10) === v;
}

export function today() {
  return new Date().toISOString().slice(0, 10);
}

/** The person's own calendar day. today() above is the UTC day (it matches
 *  the server's due-date maths); a date someone RECORDS, such as "done today",
 *  must be the day on their own calendar, or an evening entry in the Americas
 *  is filed under tomorrow. */
export function localToday(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function daysUntil(iso, from) {
  if (!isIsoDate(iso) || !isIsoDate(from)) return null;
  const a = Date.parse(iso + 'T00:00:00Z');
  const b = Date.parse(from + 'T00:00:00Z');
  return Math.round((a - b) / 86400000);
}

export function addDays(iso, n) {
  if (!isIsoDate(iso)) return '';
  const d = new Date(Date.parse(iso + 'T00:00:00Z') + n * 86400000);
  return d.toISOString().slice(0, 10);
}

/* due text + tones (band comes from the server; text is client-side) */
export function dueText(item, now) {
  if (!now) now = today();
  if (item.archived) return 'archived';
  const d = item.days_off != null ? item.days_off : daysUntil(item.next_due, now);
  if (d === null || !item.next_due) return item.next_due || '—';
  if (d < 0) {
    const n = -d;
    return `${n} day${n === 1 ? '' : 's'} overdue`;
  }
  if (d === 0) return 'due today';
  return `in ${d} day${d === 1 ? '' : 's'}`;
}

export function dueTone(item) {
  if (item.band === 'overdue') return 'fail';
  if (item.band === 'due7') return 'hold';
  return 'run';
}

export function snoozedText(item, now) {
  if (!item.snoozed_until) return '';
  if (!now) now = today();
  if (item.snoozed_until >= now && item.next_due === item.snoozed_until) {
    return `put off until ${fmtDay(item.snoozed_until)}`;
  }
  return '';
}

/* ----------------------------------------------------------- grouping */
export const BOARD_SECTIONS = [
  { key: 'overdue', title: 'Overdue', tone: 'fail' },
  { key: 'due7', title: 'Due in the next 7 days', tone: 'hold' },
  { key: 'upcoming', title: 'Upcoming', tone: 'run' },
];

export function boardRows(board) {
  if (!board) return [];
  const out = [];
  for (const sec of BOARD_SECTIONS) {
    const items = Array.isArray(board[sec.key]) ? board[sec.key] : [];
    out.push({ section: sec, items });
  }
  return out;
}

export function summaryChips(s) {
  if (!s) return [];
  const out = [];
  out.push({
    label: 'Overdue', value: String(s.overdue ?? 0),
    tone: (s.overdue ?? 0) > 0 ? 'fail' : 'pass',
  });
  out.push({ label: 'Due in 7 days', value: String(s.due7 ?? 0), tone: 'hold' });
  out.push({ label: 'Tracked', value: String(s.items ?? 0), tone: '' });
  if (s.done_last30 > 0) {
    out.push({ label: 'Done (30 d)', value: String(s.done_last30), tone: 'pass' });
  }
  return out;
}

export function cadenceWord(n, unit) {
  const words = { d: 'day', w: 'week', m: 'month' };
  const w = words[unit] || unit;
  return `${n} ${w}${n === 1 ? '' : 's'}`;
}

export function categoryTone(cat) {
  return { lab: 'hold', imaging: 'run', visit: 'pass', other: '' }[cat] || '';
}

/* --------------------------------------------------------- validation */
export function validateItem(form) {
  const errors = {};
  const f = form || {};
  const title = String(f.title || '').trim();
  if (!title) errors.title = 'Say what you want to keep track of.';
  else if (title.length > LIMITS.title) errors.title = `Keep this under ${LIMITS.title} characters.`;

  if (!CATEGORIES.includes(f.category)) errors.category = 'Choose what kind of thing it is.';

  const n = Number(f.cadence_n);
  if (!Number.isInteger(n) || n < 1 || n > 120) {
    errors.cadence_n = 'Enter a whole number from 1 to 120.';
  }
  if (!UNITS.some((u) => u.value === f.cadence_unit)) {
    errors.cadence_unit = 'Pick days, weeks or months.';
  }

  const anchor = String(f.anchor_date || '').trim();
  if (!anchor) errors.anchor_date = 'Choose the date it was last done, or the date to count from.';
  else if (!isIsoDate(anchor)) errors.anchor_date = 'Choose a real date.';

  const ref = String(f.artifact_ref || '').trim();
  if (ref && !ARTIFACT_RE.test(ref)) {
    errors.artifact_ref = 'A reference can only hold letters, digits, _ . and - (up to 64).';
  }
  const note = String(f.note || '').trim();
  if (note.length > LIMITS.note) errors.note = `Keep the note under ${LIMITS.note} characters.`;

  return {
    ok: Object.keys(errors).length === 0,
    errors,
    payload: {
      title, category: f.category, cadence_n: n,
      cadence_unit: f.cadence_unit, anchor_date: anchor,
      artifact_ref: ref || null, note,
    },
  };
}

export function validateDone(dateStr, note) {
  const errors = {};
  const d = String(dateStr || '').trim();
  if (!d) errors.done_date = 'Choose the date it was done.';
  else if (!isIsoDate(d)) errors.done_date = 'Choose a real date.';
  const n = String(note || '').trim();
  if (n.length > LIMITS.eventNote) errors.note = `Keep the note under ${LIMITS.eventNote} characters.`;
  return { ok: Object.keys(errors).length === 0, errors, payload: { done_date: d, note: n } };
}

export function validateSnooze(days) {
  if (typeof days !== 'number' || !Number.isInteger(days) ||
      days < 1 || days > 180) {
    return { ok: false, errors: { days: 'Choose between 1 and 180 days.' }, payload: null };
  }
  return { ok: true, errors: {}, payload: { days } };
}

/* ----------------------------------------------------------- errors */
export function isConsentBlock(err) {
  return Boolean(err) && err.code === 'consent_required';
}

export function consentMessage() {
  return 'Nothing was saved. This needs your permission first: turn on “Keep my records in BALM” under Account → Consents, then try again.';
}

export function degradeMessage(err) {
  if (isConsentBlock(err)) return consentMessage();
  if (err && err.status === 404) return 'That item is no longer here. It may have been deleted.';
  if (err && err.status === 401) return 'Your session has ended. Sign in again to continue.';
  if (err && (err.status === 400 || err.status === 409)) {
    return 'That could not be saved. Check what you entered and try again.';
  }
  return 'Care watch is unavailable right now, so nothing is shown rather than out-of-date items. Try again in a moment.';
}
