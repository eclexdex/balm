/* BALM Library model (pure helpers — no DOM, no fetch).
 * Mirrors the server's validators so bad input never leaves the browser, and
 * owns every sentence the page shows, so the wording is one place and the
 * page never prints a raw server message, id or status code. */

export const DOC_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$/;
export const TAG_RE = /^[a-z0-9][a-z0-9._-]{0,23}$/;
export const TAGS_MAX = 12;
export const QUERY_MIN = 2;
export const QUERY_MAX = 300;
export const NOTE_MAX = 20000; // characters a note may hold (engine.NOTE_MAX)

/* How long the browser waits before giving up on a call (ms). Each is the
 * server's own deadline for that call (lit.py DEADLINES) plus headroom, so
 * the server's plain answer normally arrives first. Measured on the live
 * index: a search takes 9-20 s, similar papers ~8 s, the index size ~10 s. */
export const DEADLINES = Object.freeze({
  search: 60000, similar: 40000, stats: 30000, doc: 20000, cite: 20000, write: 20000,
});
/* After this long a search is still normal, but worth saying so. */
export const SLOW_AFTER_MS = 25000;

/* ------------------------------------------------------------------ copy */

export const COPY = Object.freeze({
  title: 'Library',
  lead: 'A searchable index of published medical papers, kept on BALM’s own servers.',
  private: 'Your searches stay inside BALM. They are not sent to outside companies.',
  notAdvice: 'Papers are background reading. They describe research in general, not your own case, so talk to your care team before acting on anything you read here.',
  notAdviceShort: 'Background reading, not advice about your own case.',
  howTitle: 'How to use it',
  steps: Object.freeze([
    Object.freeze(['Search', 'Type a condition, a test or a treatment in plain words.']),
    Object.freeze(['Open a paper', 'Read its summary, find similar papers and copy a citation.']),
    Object.freeze(['Save it to your shelf', 'Keep the papers you want, add your own notes and export the list.']),
  ]),
  searchLabel: 'Search the papers',
  searchPlaceholder: 'For example: carpal tunnel treatment',
  searchHint: 'Use plain words. A search can take up to half a minute.',
  searching: 'Searching the papers. This can take up to half a minute.',
  searchingSlow: 'Still searching. The index is slower than usual, please wait.',
  examplesLabel: 'Try an example',
  shelfTitle: 'Your shelf',
  shelfLead: 'Papers you saved, with your own notes. Notes are stored encrypted.',
  shelfEmptyTitle: 'Your shelf is empty',
  shelfEmptyBody: 'Search for a topic, then choose “Save to shelf” on any paper you want to keep.',
  noSummary: 'The Library does not hold a summary for this paper.',
  summaryPartial: 'Only the start of the summary could be loaded.',
  noteTooLong: 'That note is too long to save. A note can hold up to 20,000 characters: shorten it, or split it into two notes.',
});

/* Neutral, everyday topics the index covers. Run against the live index
 * 2026-11-09 (the first as "carpal tunnel syndrome splinting"): the top
 * results were on topic each time. */
export const EXAMPLE_SEARCHES = Object.freeze([
  'carpal tunnel syndrome treatment',
  'type 2 diabetes and kidney disease',
  'exercise for depression',
  'high blood pressure in older adults',
]);

/** The one-sentence description, with the size of the index when known. */
export function leadText(documents) {
  const n = Number(documents);
  if (!Number.isFinite(n) || n <= 0) return COPY.lead;
  return `A searchable index of ${n.toLocaleString('en-US')} published medical papers, kept on BALM’s own servers.`;
}

/** Paper count from GET /api/library/stats ({corpus:{documents}} or older
 *  shapes); null when unknown. A missing count is never an error. */
export function corpusCount(stats) {
  const c = stats && stats.corpus;
  if (!c || typeof c !== 'object') return null;
  for (const src of [c, c.totals]) {
    if (!src || typeof src !== 'object') continue;
    for (const key of ['documents', 'docs', 'total']) {
      if (typeof src[key] === 'number' && Number.isFinite(src[key]) && src[key] > 0) return src[key];
    }
  }
  return null;
}

/* ------------------------------------------------------------ validation */

/** Validate a doc id client-side (mirrors engine.check_doc_id). */
export function okDocId(d) {
  return typeof d === 'string' && DOC_ID_RE.test(d.trim()) && d.trim() === d;
}

/** The id the API needs for a hit, a paper or a saved item. The server sends
 *  `doc_id`; a bare PubMed number (older payloads) gets its prefix back. */
export function docIdOf(x) {
  if (!x) return '';
  const d = String(x.doc_id || '').trim();
  if (d) return d;
  const p = String(x.pmid || '').trim();
  if (!p) return '';
  return /^\d+$/.test(p) ? `pubmed:${p}` : p;
}

/** Check a search before it is sent (mirrors engine.check_query).
 *  -> {ok, query, message}; message is ready to show under the box. */
export function checkQuery(value) {
  const query = String(value == null ? '' : value).trim().replace(/\s+/g, ' ');
  if (query.length < QUERY_MIN) {
    return { ok: false, query, message: query ? 'Type at least two letters to search.' : 'Type what you want to read about, then press Search.' };
  }
  if (query.length > QUERY_MAX) {
    return { ok: false, query, message: `That search is too long. Keep it under ${QUERY_MAX} characters.` };
  }
  return { ok: true, query, message: '' };
}

/** "Published since" -> a year the server accepts, or null to leave it out. */
export function checkYear(value) {
  const s = String(value == null ? '' : value).trim();
  if (!s) return { ok: true, year: null, message: '' };
  const y = Number(s);
  if (!Number.isInteger(y) || y < 1900 || y > 2100) {
    return { ok: false, year: null, message: 'Enter a four-digit year, such as 2018, or leave it empty.' };
  }
  return { ok: true, year: y, message: '' };
}

/** Parse a free-text tag input "Cardio, renal-2" -> ['cardio','renal-2'];
 *  lowercases, dedupes, drops empties, validates charset. Returns
 *  {tags, bad} so the page can show which token was rejected. */
export function parseTags(str) {
  const out = [];
  const bad = [];
  const parts = String(str || '').split(/[,\s]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);
  for (const p of parts) {
    if (!TAG_RE.test(p)) { bad.push(p); continue; }
    if (!out.includes(p)) out.push(p);
  }
  return { tags: out.slice(0, TAGS_MAX), bad };
}

/* --------------------------------------------------------------- display */

/** "Smith J, Lee K, Park S, et al." from a list or a "A; B" string; '' when
 *  the index holds no authors for the paper (it often does not). */
export function shortAuthors(authors, max = 3) {
  let list = authors;
  if (typeof list === 'string') list = list.split(/;|\n/);
  if (!Array.isArray(list)) return '';
  const names = list.map((a) => String(a || '').trim()).filter(Boolean);
  if (!names.length) return '';
  if (names.length <= max) return names.join(', ');
  return `${names.slice(0, max).join(', ')}, et al.`;
}

/** "Journal · 2022" for a hit, a paper or a saved item. Never an id. */
export function metaLine(x) {
  const bits = [];
  const journal = x && String(x.journal || '').trim();
  if (journal) bits.push(journal);
  const y = x && Number(x.year);
  if (Number.isInteger(y) && y > 0) bits.push(String(y));
  return bits.join(' · ');
}

/** A short passage for a result card: whitespace collapsed, cut at a word
 *  boundary with an ellipsis. */
export function excerpt(text, max = 260) {
  const s = String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  if (s.length <= max) return s;
  const cut = s.slice(0, max + 1);
  const at = cut.lastIndexOf(' ');
  return `${(at > max * 0.6 ? cut.slice(0, at) : s.slice(0, max)).replace(/[\s,;:.]+$/, '')}…`;
}

/** "8 papers for “query”" — the line above the results. */
export function resultsSummary(n, query) {
  const q = String(query || '').trim();
  const what = n === 1 ? '1 paper' : `${n} papers`;
  return q ? `${what} for “${q}”, closest match first` : `${what}, closest match first`;
}

/** "2 notes" / "1 note" / "Notes" (count unknown or zero). */
export function notesLabel(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return 'Notes';
  return v === 1 ? 'Notes (1)' : `Notes (${v})`;
}

/** Is this paper already on the shelf? -> the saved item, or null. */
export function shelfItem(items, docId) {
  if (!docId) return null;
  return (items || []).find((it) => it && it.doc_id === docId) || null;
}

/* ------------------------------------------------------------------ data */

/** Build the POST /api/library/items body from a search hit or a paper. */
export function savePayload(hit, extraTags) {
  const authors = Array.isArray(hit.authors) ? hit.authors.join('; ') : String(hit.authors || '');
  const body = {
    doc_id: docIdOf(hit),
    title: hit.title || '',
    journal: hit.journal || '',
    year: hit.year || null,
    snippet: hit.snippet || hit.abstract || '',
    score: typeof hit.score === 'number' ? hit.score : null,
    tags: Array.isArray(extraTags) ? extraTags : [],
  };
  if (authors) body.authors = authors;
  return body;
}

/** Filter saved items locally (server filters too; this is for instant UI). */
export function filterItems(items, { q = '', tag = '' } = {}) {
  const needle = String(q || '').trim().toLowerCase();
  const t = String(tag || '').trim().toLowerCase();
  return (items || []).filter((it) => {
    if (t && !(Array.isArray(it.tags) && it.tags.includes(t))) return false;
    if (!needle) return true;
    const hay = [it.title, it.journal, it.authors, (it.tags || []).join(' ')]
      .join(' ').toLowerCase();
    return hay.includes(needle);
  });
}

/** Distinct tags with counts, sorted by count then name (chips bar). */
export function tagCloud(items) {
  const m = new Map();
  for (const it of items || []) {
    for (const t of it.tags || []) m.set(t, (m.get(t) || 0) + 1);
  }
  return [...m.entries()].map(([tag, n]) => ({ tag, n }))
    .sort((a, b) => (b.n - a.n) || a.tag.localeCompare(b.tag));
}

/** Which citation key belongs to a format. */
export function citeKey(fmt) { return fmt === 'ama' ? 'citation_ama' : 'citation_bibtex'; }

/** Link + filename for an export format. */
export function exportMeta(fmt) {
  return fmt === 'ama'
    ? { href: '/api/library/export?format=ama', name: 'balm-library.txt' }
    : { href: '/api/library/export?format=bibtex', name: 'balm-library.bib' };
}

/* ---------------------------------------------------------------- errors */

/** Classify any failure (kit ApiError, AbortError, our own deadline) into
 *  one of a few plain kinds. The page words each kind itself and never shows
 *  err.message, which can be a validator string or a status text. */
export function errorKind(err) {
  if (!err) return 'other';
  const code = err.code;
  const status = Number(err.status) || 0;
  if (code === 'client_timeout' || code === 'ai_timeout' || status === 504 || status === 408) return 'timeout';
  if (err.name === 'AbortError' || code === 'aborted') return 'aborted';
  if (code === 'consent_required') return String(err.message || '').trim() === 'store' ? 'consent-store' : 'consent-literature';
  if (code === 'ai_unavailable' || status === 503 || status === 502) return 'unavailable';
  if (code === 'rate_limited' || status === 429) return 'busy';
  if (code === 'auth_required' || status === 401) return 'signed-out';
  if (code === 'network' || status === 0) return 'network';
  if (code === 'not_found' || status === 404) return 'missing';
  if (code === 'bad_request' || status === 400) return 'invalid';
  return 'other';
}

/** Is this a consent wall (which one is in errorKind)? */
export function isConsentBlock(err) {
  return errorKind(err).startsWith('consent-');
}

const SEARCH_ERRORS = Object.freeze({
  timeout: 'The literature search is taking too long. Try again.',
  unavailable: 'The literature search is not available right now. Try again in a few minutes.',
  network: 'BALM could not be reached. Check your connection, then try again.',
  busy: 'Too many searches at once. Wait a moment, then try again.',
  'signed-out': 'You have been signed out. Sign in again to keep searching.',
  invalid: 'That search could not be run. Try different words.',
  other: 'Something went wrong with that search. Try again.',
});

/** What to show when a search fails: {kind, text, retry}. Consent walls are
 *  not errors — the page shows consentCopy() for those. */
export function searchError(err) {
  const kind = errorKind(err);
  const text = SEARCH_ERRORS[kind] || SEARCH_ERRORS.other;
  return { kind, text, retry: kind !== 'invalid' && kind !== 'signed-out' };
}

const ACTION_ERRORS = Object.freeze({
  timeout: 'That took too long. Try again.',
  unavailable: 'The Library cannot do that right now. Try again in a few minutes.',
  network: 'BALM could not be reached. Check your connection, then try again.',
  busy: 'Too much at once. Wait a moment, then try again.',
  'signed-out': 'You have been signed out. Sign in again to continue.',
  missing: 'That item is no longer on your shelf.',
  'consent-store': 'Saving is switched off. Turn on “Keep my records in BALM” in Account, under Consents.',
  'consent-literature': 'Literature search is switched off. Turn on “Search medical literature” in Account, under Consents.',
});

/** One plain sentence for a failed save, note, tag change or removal.
 *  `what` names the action: "save that paper". */
export function actionError(err, what) {
  const kind = errorKind(err);
  if (ACTION_ERRORS[kind]) return ACTION_ERRORS[kind];
  return what ? `BALM could not ${what}. Try again.` : 'That did not work. Try again.';
}

/** Is a note longer than the server keeps? Counted as the server counts it
 *  (characters, after trimming), not in UTF-16 units. */
export function isNoteTooLong(text) {
  return [...String(text == null ? '' : text).trim()].length > NOTE_MAX;
}

/** One plain sentence for a note that could not be saved. "Too long" only
 *  when the server says the note's length is what it refused (its message
 *  for that is "note must be 1..20000 chars"; the page stops an empty note
 *  itself). Any other refusal keeps the plain words: it was every 400. */
export function noteError(err) {
  const lengthRefused = errorKind(err) === 'invalid' && /^note must be\b/.test(String((err && err.message) || ''));
  return lengthRefused ? COPY.noteTooLong : actionError(err, 'save that note');
}

/** Plain words for a consent wall: {title, body, action}. `scope` is
 *  'literature' (searching, opening papers) or 'store' (saving, notes). */
export function consentCopy(scope) {
  if (scope === 'store') {
    return {
      title: 'Saving is switched off for your account',
      body: 'BALM only keeps papers and notes for you when you allow it to store your records. To turn saving on, open Account, choose Consents and turn on “Keep my records in BALM”. You can still search and read papers.',
      action: 'Open Account',
    };
  }
  return {
    title: 'Literature search is switched off for your account',
    body: 'BALM only searches the paper index when you allow it. To turn searching on, open Account, choose Consents and turn on “Search medical literature”. You can switch it off again at any time. The papers on your shelf and your notes stay where they are.',
    action: 'Open Account',
  };
}

/* -------------------------------------------------------------- deadline */

/** Settle with `promise`, or reject with a `client_timeout` error once `ms`
 *  have passed (calling onTimeout so the caller can abort the request). The
 *  timer never outlives the call. */
export function withDeadline(promise, ms, onTimeout) {
  return new Promise((resolve, reject) => {
    let done = false;
    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      const err = new Error('deadline passed');
      err.code = 'client_timeout';
      err.status = 0;
      try { if (typeof onTimeout === 'function') onTimeout(); } catch { /* best effort */ }
      reject(err);
    }, ms);
    Promise.resolve(promise).then(
      (v) => { if (done) return; done = true; clearTimeout(timer); resolve(v); },
      (e) => { if (done) return; done = true; clearTimeout(timer); reject(e); },
    );
  });
}
