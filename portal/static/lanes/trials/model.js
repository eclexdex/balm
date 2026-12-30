/* BALM Trials model (pure helpers — no DOM, no fetch).
 * Mirrors the server's validators so bad input never leaves the browser,
 * keeps honest-degradation wording consistent, and derives display labels
 * from real fields only (zero invented values). */

export const NCT_RE = /^NCT[0-9]{8}$/;
export const CASE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$/;
export const INFO_LINE = 'Informational only — ask your oncology team';
export const INTRO = 'Look through cancer clinical trials from the public registry, read what each one is testing, '
  + 'and keep a shortlist to talk over with your care team.';

const DAY = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
/** '2026-11-07…' -> 'Nov 7, 2026'; '2026-11' -> 'Nov 2026'; other text is kept as the registry wrote it. */
export function fmtDay(v) {
  const t = String(v || '');
  let m = /^(\d{4})-(\d{2})-(\d{2})/.exec(t);
  if (m) {
    const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
    return Number.isNaN(d.getTime()) ? t : DAY.format(d);
  }
  m = /^(\d{4})-(\d{2})$/.exec(t);
  if (m) {
    const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, 1));
    return Number.isNaN(d.getTime()) ? t
      : new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', timeZone: 'UTC' }).format(d);
  }
  return t;
}

/** Validate an NCT id client-side (mirrors engine.check_nct). */
export function okNct(v) {
  return typeof v === 'string' && NCT_RE.test(v.trim().toUpperCase());
}

export function okCaseId(v) {
  return typeof v === 'string' && CASE_ID_RE.test(v.trim());
}

/** Status -> badge tone (mirrors engine.status_tone). */
export function statusTone(status) {
  const s = String(status || '').toUpperCase();
  if (s === 'RECRUITING') return 'pass';
  if (s === 'ACTIVE_NOT_RECRUITING' || s === 'ENROLLING_BY_INVITATION') return 'run';
  if (s === 'SUSPENDED' || s === 'TERMINATED' || s === 'WITHDRAWN') return 'fail';
  return 'hold';
}

const STATUS_WORDS = {
  RECRUITING: 'Recruiting',
  ACTIVE_NOT_RECRUITING: 'Active, not recruiting',
  NOT_YET_RECRUITING: 'Not yet recruiting',
  ENROLLING_BY_INVITATION: 'By invitation',
  SUSPENDED: 'Suspended',
  TERMINATED: 'Terminated',
  WITHDRAWN: 'Withdrawn',
  COMPLETED: 'Completed',
};

/** Source enum -> plain words; unknown values pass through verbatim
 * (never invented, never dropped). */
export function statusLabel(status) {
  const s = String(status || '');
  return STATUS_WORDS[s] || s || 'Status not listed';
}

/** PHASE3 -> "Phase 3"; NA -> "Not phase-based"; empty -> "Phase not listed". */
export function phaseLabel(phase) {
  const p = String(phase || '').toUpperCase();
  if (!p) return 'Phase not listed';
  if (p === 'NA') return 'Not phase-based';
  const m = /^PHASE([0-9])$/.exec(p);
  return m ? `Phase ${m[1]}` : p.replace(/_/g, ' ');
}

/** Build the /api/trials/search query string from filter state (empties
 * dropped, limit clamped server-side range 1..100). */
export function buildQuery(st) {
  const p = new URLSearchParams();
  const q = String(st.q || '').trim();
  if (q) p.set('q', q);
  for (const k of ['condition', 'phase', 'status', 'intervention']) {
    const v = String(st[k] || '').trim();
    if (v) p.set(k, v);
  }
  const lim = Math.max(1, Math.min(100, Number(st.limit) || 20));
  p.set('limit', String(lim));
  if (Number(st.offset) > 0) p.set('offset', String(st.offset));
  return p.toString();
}

export function hasFilters(st) {
  return ['q', 'condition', 'phase', 'status', 'intervention']
    .some((k) => String(st[k] || '').trim());
}

/** Honest result line: "23 of 60 trials match your filters" vs plain
 * catalog count when unfiltered. */
export function resultSummary(st, total, catalogCount) {
  const n = Number(total) || 0;
  if (hasFilters(st)) {
    const c = Number(catalogCount);
    return Number.isFinite(c) && c > 0
      ? `${n} of ${c} trials match what you chose`
      : `${n} ${n === 1 ? 'trial matches' : 'trials match'} what you chose`;
  }
  return `${n} ${n === 1 ? 'trial' : 'trials'} listed`;
}

/** Which honest empty state applies (null = results exist). */
export function emptyKind({ total, catalogCount, error }) {
  if (error) return 'error';
  if ((Number(total) || 0) > 0) return null;
  if ((Number(catalogCount) || 0) === 0) return 'catalog-empty';
  return 'no-match';
}

export const EMPTY_TEXT = {
  'catalog-empty': {
    title: 'The trial list has not been loaded yet',
    body: 'There are no trials to look through on this server for now. The person who runs this BALM server loads the list. '
      + 'Until then, your care team or the public registry at clinicaltrials.gov can tell you about open trials.',
  },
  'no-match': {
    title: 'No trials match these filters',
    body: 'Try widening the condition, phase or status, or press Reset to see every trial.',
  },
  error: { title: 'Could not load trials', body: '' },
};

/** "Data as of 2026-11-07" (date part only) or the not-loaded truth. */
export function asOfLine(asOf, stale) {
  if (!asOf) return 'The trial list has not been loaded yet.';
  const d = fmtDay(String(asOf).slice(0, 10));
  return stale
    ? `Trial list last updated ${d}. It may be out of date, so check details with the trial team.`
    : `Trial list last updated ${d}.`;
}

/** Display pairs for a trial card (source fields only). */
export function cardLines(t) {
  const out = [];
  if (t.conditions) out.push({ k: 'Conditions', v: firstTerms(t.conditions, 3) });
  if (t.interventions) out.push({ k: 'Being tested', v: firstTerms(t.interventions, 3) });
  if (t.sponsor) out.push({ k: 'Run by', v: t.sponsor });
  const bits = [];
  if (t.start_date) bits.push(`started ${fmtDay(t.start_date)}`);
  if (t.enrollment != null) bits.push(`aims to enrol ${Number(t.enrollment).toLocaleString()} people`);
  if (t.n_va_sites) bits.push(`${t.n_va_sites} VA site${t.n_va_sites === 1 ? '' : 's'}`);
  if (bits.length) out.push({ k: 'Study', v: bits.join(' · ') });
  return out;
}

export function firstTerms(semi, n) {
  const parts = String(semi || '').split(';').map((s) => s.trim()).filter(Boolean);
  const shown = parts.slice(0, n).join('; ');
  return parts.length > n ? `${shown} +${parts.length - n} more` : shown;
}

/** Full field list for the detail view: EVERY source field, missing ones
 * shown as "Not listed" (never omitted, never invented). */
export const DETAIL_FIELDS = [
  ['title', 'Title'],
  ['status', 'Status'],
  ['phase', 'Phase'],
  ['study_type', 'Kind of study'],
  ['purpose', 'Purpose'],
  ['conditions', 'Conditions'],
  ['interventions', 'What is being tested'],
  ['keywords', 'Keywords'],
  ['mesh', 'Medical subject terms'],
  ['primary_outcome', 'Main thing being measured'],
  ['enrollment', 'People it aims to enrol'],
  ['start_date', 'Start date'],
  ['completion_date', 'Expected to finish'],
  ['sponsor', 'Run by'],
  ['n_va_sites', 'Veterans Affairs (VA) sites'],
  ['va_cities', 'VA cities'],
];

export function detailValue(field, t) {
  const v = t[field];
  if (v === null || v === undefined || v === '') return 'Not listed';
  if (field === 'status') return statusLabel(v);
  if (field === 'phase') return phaseLabel(v);
  if (field === 'study_type' || field === 'purpose') {
    return String(v).replace(/_/g, ' ').toLowerCase();
  }
  if (field === 'enrollment') return Number(v).toLocaleString();
  if (field === 'start_date' || field === 'completion_date') return fmtDay(v);
  return String(v);
}

/** Saved-row lookup by nct id. */
export function isSavedBy(savedList, nct) {
  return (savedList || []).find((s) => s.nct_id === nct) || null;
}

/** Failure -> one plain sentence (never a raw server message, code or status). */
export function degradeMessage(err) {
  if (err && err.code === 'consent_required') {
    const scope = err.message || '';
    return scope === 'ai_processing'
      ? 'This needs your permission first. Turn on “Let the built-in AI help read my records” under Account → Consents, then ask again.'
      : 'This needs your permission first. Turn on “Keep my records in BALM” under Account → Consents, then you can save trials.';
  }
  // ERRATA E17: a slow or cut-off answer is said as such, not blamed on reachability
  if (err && err.code === 'ai_timeout') {
    return 'The AI took too long to answer, so there is no summary yet. Please try again. The facts listed here still come straight from the registry.';
  }
  if (err && err.code === 'ai_truncated') {
    return 'The AI’s summary was cut off before it finished, so it is not shown. Please try again. The facts listed here still come straight from the registry.';
  }
  if (err && (/^ai_/.test(String(err.code || '')) || err.status === 503)) {
    return 'The AI summary is not available right now. The facts listed here still come straight from the registry.';
  }
  if (err && err.status === 404) return 'That trial is no longer in the list on this server.';
  if (err && err.status === 401) return 'Your session has ended. Sign in again to continue.';
  if (err && (err.status === 0 || err.code === 'network')) return 'Could not reach BALM. Check your connection and try again.';
  return 'Something went wrong and nothing was changed. Please try again.';
}

/** An action on a saved entry that found it gone (404) says it left the
 *  shortlist, not that the trial left the server's list (E41). */
export function savedEntryMessage(err) {
  if (err && err.status === 404) return 'This trial is no longer on your shortlist, so nothing was changed.';
  return degradeMessage(err);
}

/** The person's cases as named choices (an id is never typed or shown). */
export function caseChoices(cases, linkedIds) {
  const taken = new Set((linkedIds || []).map(String));
  const out = [{ value: '', label: 'Choose a case…' }];
  for (const c of Array.isArray(cases) ? cases : []) {
    if (!c || !okCaseId(String(c.id || '')) || taken.has(String(c.id))) continue;
    out.push({ value: String(c.id), label: String(c.title || 'Untitled case') });
  }
  return out;
}

/** What to call a linked case: its own title, else the label saved with the link. */
export function caseName(cases, link) {
  const hit = (Array.isArray(cases) ? cases : []).find((c) => c && String(c.id) === String(link && link.case_id));
  if (hit) return String(hit.title || 'Untitled case');
  return (link && link.label) ? String(link.label) : 'A case that is no longer listed';
}

export function isConsentBlock(err) {
  return Boolean(err && (err.code === 'consent_required' || err.status === 409));
}

/** Export link per format (GET, audited server-side). */
export function exportHref(fmt) {
  return `/api/trials/export?format=${encodeURIComponent(fmt)}`;
}
