/* BALM Visit page model (pure functions, no DOM).
 * Mirrors the server validators in balm/lanes/visit/engine.py so bad input
 * is caught before the network, and provides the list/detail view logic. */

export const LIMITS = {
  facility: 200, provider: 200, contact: 64, reason: 300, summary: 20000,
  followup: 300, q: 200,
};

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const CONTACT_RE = /^[A-Za-z0-9_-]{1,64}$/;

/* -------------------------------------------------------------- dates */
export function isIsoDate(v) {
  if (typeof v !== 'string' || !DATE_RE.test(v)) return false;
  const d = new Date(v + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return false;
  return d.toISOString().slice(0, 10) === v;
}

/* Today on the person's own calendar. (toISOString() is UTC, which is
 * already tomorrow in the evening west of Greenwich: a follow-up due today
 * would read "1 day overdue".) */
export function today(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function daysUntil(iso, from) {
  if (!isIsoDate(iso) || !isIsoDate(from)) return null;
  const a = Date.parse(iso + 'T00:00:00Z');
  const b = Date.parse(from + 'T00:00:00Z');
  return Math.round((a - b) / 86400000);
}

/* ----------------------------------------------------------- grouping */
export function groupByYear(visits) {
  const list = Array.isArray(visits) ? visits.slice() : [];
  list.sort((a, b) => String(b.visit_date).localeCompare(String(a.visit_date)));
  const years = [];
  const byYear = new Map();
  for (const v of list) {
    const y = String(v.visit_date || '').slice(0, 4) || '—';
    if (!byYear.has(y)) { byYear.set(y, []); years.push(y); }
    byYear.get(y).push(v);
  }
  years.sort((a, b) => b.localeCompare(a));
  return years.map((y) => ({ year: y, visits: byYear.get(y) }));
}

export function yearOptions(visits) {
  return groupByYear(visits).map((g) => g.year);
}

export function filterVisits(visits, { q = '', year = '' } = {}) {
  const needle = String(q || '').trim().toLowerCase();
  const list = Array.isArray(visits) ? visits : [];
  return list.filter((v) => {
    if (year && String(v.visit_date || '').slice(0, 4) !== String(year)) return false;
    if (!needle) return true;
    const hay = [v.visit_date, v.facility, v.provider, v.reason, v.summary]
      .map((x) => String(x || '').toLowerCase()).join(' ');
    return hay.includes(needle);
  });
}

/* -------------------------------------------------------------- chips */
export function dueStatus(fup, now) {
  const d = daysUntil(fup.due, now);
  if (fup.done) return 'done';
  if (d === null) return 'unknown';
  if (d < 0) return 'overdue';
  if (d === 0) return 'today';
  return 'upcoming';
}

export function rowChips(v, now) {
  const chips = [];
  if (!now) now = today();
  if (String(v.visit_date) > now) {
    chips.push({ text: 'Upcoming', tone: 'run' });
  } else if (String(v.visit_date) === now) {
    chips.push({ text: 'Today', tone: 'run' });
  }
  if (v.n_followups_open > 0) {
    chips.push({ text: `${v.n_followups_open} follow-up${v.n_followups_open === 1 ? '' : 's'} open`, tone: '' });
  }
  if (v.n_attachments > 0) {
    chips.push({ text: `${v.n_attachments} file${v.n_attachments === 1 ? '' : 's'}`, tone: '' });
  }
  return chips;
}

export function summaryChips(s) {
  if (!s || !(s.visits > 0)) return []; // nothing logged: no row of zeros
  const out = [];
  if (s.next_upcoming) {
    const kind = s.next_upcoming.kind === 'visit' ? 'Next visit' : 'Next follow-up';
    out.push({ label: kind, value: s.next_upcoming.date, tone: 'run' });
  }
  if (s.last_visit) {
    out.push({ label: 'Last visit', value: s.last_visit.date, tone: '' });
  }
  out.push({ label: 'Visits', value: String(s.visits ?? 0), tone: '' });
  if (s.followups_open > 0) {
    out.push({
      label: 'Open follow-ups',
      value: String(s.followups_open),
      tone: s.followups_overdue > 0 ? 'hold' : '',
    });
  }
  if (s.attachments > 0) out.push({ label: 'Files', value: String(s.attachments), tone: '' });
  return out;
}

export function visitLabel(v) {
  return (v && (v.facility || v.provider)) || 'Visit';
}

export function visitAria(v) {
  const bits = [visitLabel(v), v.visit_date];
  if (v.reason) bits.push(v.reason);
  return bits.filter(Boolean).join(', ');
}

export function fmtBytes(n) {
  const x = Number(n);
  if (!Number.isFinite(x) || x < 0) return '';
  if (x < 1024) return `${x} B`;
  if (x < 1024 * 1024) return `${(x / 1024).toFixed(1)} KB`;
  return `${(x / (1024 * 1024)).toFixed(1)} MB`;
}

/* --------------------------------------------------------- validation */
export function validateVisit(form) {
  const errors = {};
  const f = form || {};
  const visitDate = String(f.visit_date || '').trim();
  if (!visitDate) errors.visit_date = 'Please choose the date of the visit.';
  else if (!isIsoDate(visitDate)) errors.visit_date = 'Please enter a real date.';

  const facility = String(f.facility || '').trim();
  if (facility.length > LIMITS.facility) errors.facility = `At most ${LIMITS.facility} characters.`;
  const provider = String(f.provider || '').trim();
  if (provider.length > LIMITS.provider) errors.provider = `At most ${LIMITS.provider} characters.`;

  const contact = String(f.provider_contact_id || '').trim();
  if (contact && !CONTACT_RE.test(contact)) {
    errors.provider_contact_id = 'Choose the person from the list again.';
  }
  const reason = String(f.reason || '').trim();
  if (reason.length > LIMITS.reason) errors.reason = `At most ${LIMITS.reason} characters.`;
  const summary = String(f.summary || '').trim();
  if (summary.length > LIMITS.summary) errors.summary = `At most ${LIMITS.summary} characters.`;

  return {
    ok: Object.keys(errors).length === 0,
    errors,
    payload: {
      visit_date: visitDate, facility, provider,
      provider_contact_id: contact || null,
      reason, summary,
    },
  };
}

export function validateFollowup(text, due) {
  const errors = {};
  const t = String(text || '').trim();
  if (!t) errors.text = 'Write what needs to happen, for example “Book a blood test”.';
  else if (t.length > LIMITS.followup) errors.text = `At most ${LIMITS.followup} characters.`;
  const d = String(due || '').trim();
  if (!d) errors.due = 'Choose the date it is due by.';
  else if (!isIsoDate(d)) errors.due = 'Please enter a real due date.';
  return {
    ok: Object.keys(errors).length === 0,
    errors,
    payload: { text: t, due: d },
  };
}

/* ------------------------------------------------------- care team */
/** The care-team contact a visit is linked to, by NAME ("Dr. A (Clinic)").
 * '' when no link; a plain sentence when the person is no longer listed —
 * the stored id itself never shows. */
export function contactLabel(id, people) {
  if (!id) return '';
  const hit = (Array.isArray(people) ? people : []).find((p) => p.id === id);
  if (!hit) return 'Someone no longer in your care team';
  return hit.org ? `${hit.name} (${hit.org})` : hit.name;
}

/** "Due Dec 1, 2026" + how far away, for a follow-up row. */
export function dueText(fup, now) {
  const st = dueStatus(fup, now);
  const left = daysUntil(fup.due, now);
  if (st === 'done') return 'Done';
  if (left === null) return '';
  if (left < 0) return `${-left} day${left === -1 ? '' : 's'} overdue`;
  if (left === 0) return 'Due today';
  return `In ${left} day${left === 1 ? '' : 's'}`;
}

/* ----------------------------------------------------------- errors */
export function isConsentBlock(err) {
  return Boolean(err) && err.code === 'consent_required';
}

export function consentMessage() {
  return 'Saving visits needs your permission to store data. Turn it on under Account, then Consents.';
}

/** Known server refusals, restated; '' when unrecognised. */
function plainRefusal(msg) {
  const m = String(msg || '');
  if (/visit_date/.test(m)) return 'Please enter a real date for the visit.';
  if (/^due /.test(m)) return 'Please enter a real due date.';
  if (/^text /.test(m)) return 'Write what needs to happen (300 characters at most).';
  if (/provider_contact_id/.test(m)) return 'Choose the care-team person from the list again.';
  if (/must be at most \d+ chars/.test(m)) return 'One of the boxes has too much text. Please shorten it.';
  if (/attachment|no files/.test(m)) {
    return /no files/.test(m) ? 'Choose a file first.'
      : 'This visit already has the most files it can hold (20). Remove one to add another.';
  }
  return '';
}

/** What went wrong, in words a patient can act on. Only a real outage is
 * called an outage; a refused entry says what to fix. Raw server text never
 * reaches the page. */
export function degradeMessage(err) {
  if (isConsentBlock(err)) return consentMessage();
  if (err && err.code === 'auth_required') return 'Please sign in again.';
  // ERRATA E38: the server was taking in other uploads
  if (err && err.code === 'upload_busy') return err.message || 'BALM is taking in other uploads right now. Nothing was saved. Wait a minute and try again.';
  if (!err || err.code === 'network' || !err.status || err.status >= 500) {
    return 'Visits cannot be reached right now, so nothing is shown rather than an out-of-date list. Please try again shortly.';
  }
  if (err.status === 404) return 'That is no longer there. Reload the page to see the current list.';
  if (err.status === 413) return 'That file is too large to attach.';
  return plainRefusal(err.message)
    || 'That did not work and nothing was changed. Please check what you entered and try again.';
}
