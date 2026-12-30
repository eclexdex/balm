/* BALM Literature team page (shell page at /app/lit-team, API /api/lit/team-chat).
 *
 * The person asks a health question. A small team of AI reviewers searches
 * BALM's index of published papers, reads a passage from each paper it finds,
 * argues about it, and writes up what the papers say. This page shows, in
 * this order:
 *   - what the card is, how it differs from the Library and the Swarm review,
 *     and a question box with examples;
 *   - while a review runs: who is working now, the step it is on and how long
 *     a review usually takes;
 *   - when it ends: the summary as short points with numbered links to the
 *     papers, how strong the evidence is, what the two checkers questioned
 *     (always on screen, never collapsed), the papers (title, journal, year,
 *     the passage the team read, a citation), what the review did not cover,
 *     and the discussion behind a "Show" button;
 *   - when it stops early: one plain sentence saying why and what to do next.
 *
 * Rules this file keeps:
 *  - Server truth only: snapshots replace each other by revision; a late
 *    answer for another review can never overwrite the one on screen.
 *  - No role codes, evidence keys, internal ids or service names on screen:
 *    "[E3]" is drawn as a link "3" to paper 3, a role as what the member does.
 *  - A link to a citation is built only from the review's id and an evidence
 *    key; nothing a model or a paper record wrote becomes an address.
 *  - Text goes in through text nodes only. The question is never kept in the
 *    browser; the id of the review on screen is remembered in memory only.
 * Kit classes (V4 via balm.css, ERRATA E10); lit_team.css adds layout scoped
 * under .lane-litteam. */
import { api as kitApi, confirmDialog, fmtDate, h } from '../kit/balm.js';

export const TEAM_API = '/api/lit/team-chat';
export const FOOTER = 'BALM organizes records and literature evidence. This is not medical advice; discuss decisions with a qualified clinician.';
export const ACTIVE = new Set(['queued', 'running']);
const CSS_HREF = '/static/shell/lit_team.css';
const RUN_ID = /^lt_[a-f0-9]{24}$/;
const REF_ID = /^E[1-8]$/;
const NOTE_MAX = 20000; // the Cases card accepts a note of at most this many characters

/* Questions the team can answer today (each names topics on its list). */
export const EXAMPLES = Object.freeze([
  'Does metformin lower the risk of heart disease in people with diabetes?',
  'How well does MRI screening find breast cancer?',
  'Are statins safe for people with kidney disease?',
]);

export const COPY = Object.freeze({
  title: 'Literature team',
  lead: 'Ask a health question in plain words. A small team of AI reviewers searches BALM’s index of published medical papers, reads what it finds, checks its own work and writes up what the papers say, with the papers it used.',
  caution: 'The answer is background reading about research in general. It is not advice about your own case, so talk to your care team before acting on it.',
  label: 'Your question',
  placeholder: 'For example: Does metformin lower the risk of heart disease?',
  privacy: 'Leave out names, dates and record numbers. BALM searches only for the medical topics it recognises in your question, and the team never sees your records.',
  ask: 'Ask the team',
  retry: 'Retry this question',
  askSaved: 'Ask this question now',
  save: 'Save question for later',
  reconnect: 'Reconnect',
  stop: 'Stop this review',
  stopFailed: 'The review could not be stopped just now. Try again.',
  fresh: 'Ask a new question',
  earlier: 'Your earlier reviews',
  older: 'Show older reviews',
  olderFailed: 'Older reviews could not be loaded just now. Try again.',
  deleteReview: 'Delete',
  deleteTitle: 'Delete this review?',
  deleteBody: 'Your question, the papers and everything the team wrote are removed from BALM. This cannot be undone. A copy you downloaded or added to a case stays where you put it.',
  deleteYes: 'Delete review',
  deleteNo: 'Keep it',
  deleteFailed: 'The review could not be deleted just now. Try again.',
  wholePassage: 'Show the whole passage',
  lessPassage: 'Show less',
  needQuestion: 'Type your question first.',
  examples: 'Not sure what to ask? Try one of these:',
  howTitle: 'How it works',
  usual: 'A review usually takes one to three minutes. Keep this page open: the answer appears here when the team has finished.',
  sending: 'Sending your question…',
  lostContact: 'Lost contact with BALM. This page shows the last update that arrived. Check your connection, then use Reconnect.',
  notFound: 'That review could not be found. It may have been removed, or it belongs to another account.',
  notSaved: 'Your question is still in the box above; it has not been saved.',
  stoppedTitle: 'Saved draft — no final answer',
  stoppedNext: 'Your question is still in the box above. Change it if you like, then ask again.',
  savedNext: 'Nothing was searched. This page’s address now leads back to your question: bookmark it, or ask the question now.',
  aiNote: 'Written by AI reviewers from one short passage of each paper, not from the full papers.',
  votesNote: 'The reviewers are AI roles that may all run on the same model. When they agree, that is not independent confirmation that the papers are right.',
  labelNote: 'This label says how well the papers back the summary. It is not a probability.',
  questioned: 'What the two checkers questioned',
  questionedLede: 'Before the final summary was written, one reviewer looked for what was wrong with the first version and another graded the evidence. Their points are listed in full. The final summary was written after them; the team does not record which of them it settled.',
  noneQuestioned: 'Neither checker raised a problem with the first summary. That is not proof that the evidence is complete or correct.',
  papers: 'Papers the team read',
  papersLede: 'One short passage from each paper, as BALM’s paper index returned it. The team did not read the full papers.',
  noPapers: 'No papers were retrieved.',
  passage: 'Passage the team read',
  titleOnly: 'The paper index returned only this paper’s title, so the team could not read what it found.',
  showCite: 'Show citation',
  hideCite: 'Hide citation',
  citeLoading: 'Fetching the citation…',
  citeFailed: 'The citation could not be fetched just now. Try again in a minute.',
  limits: 'What this review did not cover',
  talk: 'How the team got there',
  talkSoFar: 'What the team has said so far',
  talkStopped: 'What the team said before it stopped',
  showTalk: 'Show the discussion',
  hideTalk: 'Hide the discussion',
  download: 'Download as text',
  copy: 'Copy summary',
  copied: 'Copied.',
  copyFailed: 'Copying is not available in this browser. Use Download as text instead.',
  toCase: 'Add to a case',
  casesLoading: 'Loading your cases…',
  casesNone: 'You have no open case to add this to. Start one in Cases, then come back.',
  casesOff: 'Cases are not available on this server.',
  casesFailed: 'Your cases could not be loaded. Try again in a minute.',
  caseAddFailed: 'The note could not be added. Try again in a minute.',
});

const HOW = Object.freeze([
  ['Ask', 'Type one question about a condition, a test or a treatment.'],
  ['The team reads', 'BALM finds up to eight papers. Two specialists and a methods reviewer read them, one member writes a summary, and two checkers try to fault it.'],
  ['Read the answer', 'You get the summary, how strong the evidence is, what the checkers questioned, and every paper behind it.'],
]);

/* Why a review stopped, in plain words: the engine's own sentences
 * (balm/lanes/litteam/engine.py REASONS; tests/core/test_lit_team_audit.py
 * holds the two together), so a review stored by an older server reads the
 * same. One adds a hint the page is better placed to give. A slow or cut-off
 * AI reply is shown as the server sends it. */
const REASONS = Object.freeze({
  saved_by_user: 'Your question is saved. Nothing was searched and no AI was used.',
  redaction_empty: 'BALM did not find a medical topic it knows in your question, so nothing was searched. Name the condition, test or treatment in other words and try again. For example: “treatments for carpal tunnel syndrome” or “are statins safe with kidney disease”.',
  litsearch_unavailable: 'The literature service is unavailable right now, so the team had no papers to read. No answer was produced. Please try again in a few minutes.',
  litsearch_timeout: 'The paper search took too long, so the team had no papers to read. No answer was produced. Please try again.',
  litsearch_refused: 'This server is not set up to reach the paper index, so the team had no papers to read. No answer was produced. The person who runs this server can fix this.',
  no_evidence: 'The paper index returned nothing the team could use for this question. No answer was produced. Try other words for the condition, test or treatment.',
  gate_unavailable: 'The AI service that runs the review team is not available right now. No answer was produced. Please try again in a few minutes.',
  gate_refused: 'This server is not set up to reach the AI service that runs the review team. No answer was produced. The person who runs this server can fix this.',
  invalid_agent_output: 'A team member returned an invalid or unsupported answer. It was asked again and its second answer did not pass BALM’s checks either, so the team stopped rather than show it. No answer was produced. Please try again.',
  consent_revoked: 'A permission the Literature team needs was switched off while it was working, so it stopped. No answer was produced.',
  worker_failed: 'The review stopped because of a problem on the server. No answer was produced. Please try again.',
  resource_budget: 'The review needed more AI time than one question is allowed, so it stopped. No answer was produced. Try a narrower question.',
  cancelled_by_user: 'You stopped this review. No answer was produced.',
});
/* What went wrong with one member's turn (the engine's MEMBER_ERRORS). */
const MEMBER_ERRORS = Object.freeze({
  invalid_agent_output: 'gave an answer that did not pass BALM’s checks, twice',
  ai_timeout: 'did not answer in time, twice',
  ai_truncated: 'was cut off before finishing, twice',
});

/* The permissions a review needs, by the title each has under Account,
 * Consents. The Swarm review permission is not one of them: the team reads
 * published papers and never a person's records. */
const CONSENTS = Object.freeze({
  store: 'Keep my records in BALM',
  literature: 'Search medical literature for my questions',
  ai_processing: 'Let the built-in AI help read my records',
});

/* What a member reads with an eye on, by the role the server names. */
const AREAS = Object.freeze({
  endocrinology: 'hormones and diabetes', pharmacology: 'medicines', cardiology: 'the heart and circulation',
  outcomes: 'what happened to the people studied', oncology: 'cancer', genomics: 'genes', imaging: 'scans',
  diagnostic_accuracy: 'how accurate tests are', infectious_disease: 'infections', public_health: 'public health',
  neuroscience: 'the brain and nerves', general_medicine: 'general medicine',
});
const TASKS = Object.freeze({
  methods: 'checks how the studies were done',
  draft: 'writes a first summary',
  refuter: 'looks for what is wrong with the first summary',
  grader: 'grades how strong the evidence is',
  revision: 'rewrites the summary after the two checks',
});
const TITLES = Object.freeze({ adversarial_refuter: 'challenger', evidence_grader: 'evidence grader' });
const STRENGTH = Object.freeze({
  moderate: ['some evidence', 2],
  low: ['limited', 1],
  very_low: ['very limited', 0],
});
const GRADES = Object.freeze({ moderate: 'some evidence', low: 'limited', very_low: 'very limited' });

/* ------------------------------------------------------------------ state */

export function initialTranscript() {
  return { id: null, revision: -1, run: null, error: null };
}

/** Replace by monotonically versioned server truth; never append duplicates.
 * A selected run cannot be overwritten by a late response from another run. */
export function reduceTranscript(state, event) {
  if (event.type === 'reset') return initialTranscript();
  if (event.type === 'open') return { ...initialTranscript(), id: event.id };
  if (event.type === 'error') return { ...state, error: event.message };
  if (event.type !== 'snapshot') return state;
  const run = event.run;
  if (!run || !RUN_ID.test(run.id || '') || !Number.isInteger(run.revision) || run.revision < 0) return state;
  if (state.id && run.id !== state.id) return state;
  if (run.revision < state.revision) return state;
  if (run.revision === state.revision) return state.error ? { ...state, error: null } : state;
  return { id: run.id, revision: run.revision, run, error: null };
}

export function citationHref(runId, refId) {
  if (!RUN_ID.test(runId || '') || !REF_ID.test(refId || '')) return null;
  return `${TEAM_API}/${runId}/cite/${refId}`;
}

/* ------------------------------------------------------------------ words */

/** What a team member does, in plain words. Never the role code. */
export function memberTask(agent) {
  const id = String((agent && agent.id) || '');
  if (Object.hasOwn(TASKS, id)) return TASKS[id];
  const role = String((agent && agent.role) || '');
  return Object.hasOwn(AREAS, role) ? `reads the papers with an eye on ${AREAS[role]}` : 'reads the papers';
}

/** The words for one member's state. `live` is false once the review ended. */
export function memberState(agent, live) {
  const status = String((agent && agent.status) || '');
  if (status === 'done') return ['Done', 'pass'];
  if (status === 'reading') return live ? ['Working now', 'run'] : ['Stopped here', 'fail'];
  // A reader the review carried on without (the engine says why) is not where it stopped.
  if (status === 'failed') return [agent.error_code ? 'Could not answer' : 'Stopped here', 'fail'];
  return live ? ['Waiting', ''] : ['Did not get a turn', ''];
}

/** One sentence for a review that is still running. */
export function statusLine(run) {
  const roster = Array.isArray(run && run.roster) ? run.roster : [];
  if (!run || run.stage === 'queued' || run.status === 'queued') return 'Waiting to start.';
  if (run.stage === 'retrieval') return 'Searching the paper index. This step usually takes 10 to 30 seconds.';
  const at = roster.findIndex((a) => a && a.status === 'reading');
  if (at < 0) return 'The team is working.';
  return `${roster[at].speaker} ${memberTask(roster[at])}. Step ${at + 2} of ${roster.length + 1}.`;
}

/** Why a review stopped, in plain words. */
export function reasonText(run) {
  const code = String((run && run.reason) || '');
  if (Object.hasOwn(REASONS, code)) return REASONS[code];
  const sent = run && typeof run.reason_message === 'string' ? run.reason_message.trim() : '';
  return sent || 'The team could not finish this review. No answer was produced. Please try again.';
}

/** "Rowan did not answer in time, twice." for each reader the review carried
 * on without. */
export function lostMembers(run) {
  const lost = Array.isArray(run && run.members_failed) ? run.members_failed : [];
  return lost.filter((m) => m && m.speaker).map((m) => {
    const why = Object.hasOwn(MEMBER_ERRORS, m.error_code) ? MEMBER_ERRORS[m.error_code] : 'could not answer';
    return `${m.speaker} ${why}.`;
  });
}

/** How one earlier review reads in the list: [words, badge tone]. */
export function historyState(item) {
  const status = String((item && item.status) || '');
  if (ACTIVE.has(status)) return ['Running now', 'run'];
  if (status === 'complete') return ['Answered', 'pass'];
  if (status === 'no_consensus') return ['Answered, reviewers did not agree', 'hold'];
  if (item && item.reason === 'saved_by_user') return ['Saved, not asked yet', ''];
  return ['Stopped without an answer', ''];
}

/** [words, pips lit of 3] for the answer's strength label. */
export function strengthOf(final) {
  const key = String((final && final.confidence) || '');
  return Object.hasOwn(STRENGTH, key) ? STRENGTH[key] : ['not graded', 0];
}

/** The search terms as the person should read them. */
export function searchTerms(run) {
  return String((run && run.safe_query) || '').split(';').map((t) => t.trim()).filter(Boolean).join(', ');
}

/** Why a question could not be sent: {text, link?: {href, label}}. */
export function submitError(error) {
  const code = String((error && error.code) || '');
  const status = Number((error && error.status) || 0);
  if (code === 'consent_required') {
    const scope = String((error && error.message) || '').trim();
    const name = Object.hasOwn(CONSENTS, scope) ? `“${CONSENTS[scope]}”` : 'a permission the Literature team needs';
    return { text: `The Literature team is switched off for your account: ${name} is not turned on. Open Account, choose Consents and turn it on. ${COPY.notSaved}`,
      link: { href: '/app/account', label: 'Open Account' } };
  }
  if (code === 'team_busy') return { text: 'A review you started earlier is still running. Wait for it to finish (usually one to three minutes), then ask again.' };
  if (code === 'rate_limited' || status === 429) return { text: `Too much at once. Wait a moment, then ask again. ${COPY.notSaved}` };
  if (code === 'network' || status === 0) return { text: `BALM could not be reached. Check your connection, then ask again. ${COPY.notSaved}` };
  if (status === 400) return { text: `That question could not be accepted. It needs to be between 1 and 4,000 characters. ${COPY.notSaved}` };
  return { text: `The review could not be started. Try again in a few minutes. ${COPY.notSaved}` };
}

/* ------------------------------------------------------- evidence markers */

const KEYS_ONLY = /^\s*E[1-9]\d?(?:\s*(?:,\s*and\b|,|;|&|\band\b|[-–])\s*E[1-9]\d?)*\s*$/;
const MARKER = /\[([^[\]]{1,80})\]|\bE([1-9]\d?)\b(\s*[-–]\s*E([1-9]\d?)\b)?/g;
/* "E" and a number is also how hormones and gene variants are written:
 * estradiol (E2), estrone (E1), APOE E4, the E4 allele, the E3/E4 genotype.
 * Outside square brackets such a word is not a paper (ERRATA E41); the engine
 * reads the same words the same way (balm/lanes/litteam/engine.py _bare_keys,
 * one table of cases: tests/fixtures/e41_not_a_paper.json). */
const HORMONE = 'o?estradiol|o?estrone|o?estriol|o?estetrol';
const NOT_A_PAPER_BEFORE = new RegExp(`(?:\\b(?:${HORMONE}|apo-?e|apolipoprotein)\\s*[-(]?\\s*|\\bE\\d+/)$`, 'i');
const NOT_A_PAPER_AFTER = new RegExp(
  `^(?:\\s*\\(\\s*(?:${HORMONE})\\b|/E\\d|[\\s-]*(?:alleles?|carriers?|homozygo\\w*|heterozygo\\w*|genotypes?|isoforms?)\\b)`, 'i');

function notAPaper(src, start, end) {
  return NOT_A_PAPER_BEFORE.test(src.slice(Math.max(0, start - 24), start)) || NOT_A_PAPER_AFTER.test(src.slice(end));
}

/** A reviewer's text as pieces: {text} or {ref: 'E3'}. "[E1, E5]" keeps its
 * brackets and separators; a key outside brackets ("E4 has no data") reads
 * "paper 4", unless it names a hormone or a gene variant ("estradiol (E2)",
 * "APOE E4"). A bracket holding anything but keys is left exactly as written. */
export function refTokens(text) {
  const src = String(text ?? '');
  const out = [];
  let last = 0;
  for (const m of src.matchAll(MARKER)) {
    if (m[1] !== undefined && !KEYS_ONLY.test(m[1])) continue;
    if (m[1] === undefined && notAPaper(src, m.index, m.index + m[0].length)) continue;
    if (m.index > last) out.push({ text: src.slice(last, m.index) });
    if (m[1] !== undefined) {
      out.push({ text: '[' });
      let at = 0;
      for (const k of m[1].matchAll(/E([1-9]\d?)/g)) {
        if (k.index > at) out.push({ text: m[1].slice(at, k.index).replace(/\s+/g, ' ') });
        out.push({ ref: `E${k[1]}` });
        at = k.index + k[0].length;
      }
      out.push({ text: ']' });
    } else {
      const starts = m.index === 0 || /[.!?:]["')\]]*\s+$/.test(src.slice(0, m.index));
      const word = m[3] ? 'papers ' : 'paper ';
      out.push({ text: starts ? word[0].toUpperCase() + word.slice(1) : word });
      out.push({ ref: `E${m[2]}` });
      if (m[3]) out.push({ text: '–' }, { ref: `E${m[4]}` });
    }
    last = m.index + m[0].length;
  }
  if (last < src.length) out.push({ text: src.slice(last) });
  return out;
}

/** The same text for a file or a note: "[E1, E5]" -> "[1, 5]". */
export function plainRefs(text) {
  return refTokens(text).map((t) => (t.ref ? t.ref.slice(1) : t.text)).join('');
}

const ABBREVIATION = /(?:\b(?:e\.g|i\.e|vs|cf|al|approx|etc|Dr|Fig|No|St|Prof)|\b[A-Z])$/;
/** A summary paragraph as its sentences, so it can be read as short points.
 * A stop after an abbreviation or an initial does not end a point; a scrap
 * shorter than 30 characters stays with the point before it. */
export function splitPoints(text) {
  const src = String(text ?? '').trim();
  if (!src) return [];
  const parts = [];
  let start = 0;
  for (const m of src.matchAll(/[.!?]["')\]]*\s+(?=["'([]?[A-Z0-9])/g)) {
    if (ABBREVIATION.test(src.slice(start, m.index))) continue;
    parts.push(src.slice(start, m.index + m[0].trimEnd().length).trim());
    start = m.index + m[0].length;
  }
  parts.push(src.slice(start).trim());
  const out = [];
  for (const part of parts) {
    if (!part) continue;
    if (out.length && part.length < 30) out[out.length - 1] += ` ${part}`;
    else out.push(part);
  }
  return out;
}

/** A citation as the literature service sends it (BibTeX) -> lines a person
 * can read. Anything that does not parse is returned as one raw block. */
export function parseCitation(text) {
  const src = String(text ?? '').trim();
  const fields = {};
  for (const m of src.matchAll(/^\s*([a-z]+)\s*=\s*\{(.*)\}\s*,?\s*$/gim)) fields[m[1].toLowerCase()] = m[2].trim();
  if (!fields.title) return { raw: src, lines: [] };
  const first = [fields.author, fields.title.replace(/\.+$/, ''), fields.journal, fields.year]
    .filter(Boolean).join('. ');
  const lines = [`${first}.`];
  if (fields.doi) lines.push(`DOI: ${fields.doi}`);
  if (fields.pmid) lines.push(`PubMed ID: ${fields.pmid}`);
  return { raw: src, lines };
}

function pubmedId(evidence) {
  const m = /^(?:pubmed:)?(\d{4,9})$/.exec(String((evidence && evidence.doc_id) || ''));
  return m ? m[1] : '';
}

function isTitleOnly(evidence) {
  if (evidence && evidence.scope === 'title_only') return true;
  const flat = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const snippet = flat(evidence && evidence.snippet);
  return !snippet || snippet === flat(evidence && evidence.title);
}

/** What the checkers raised, with a point the second checker repeated folded
 * into the first: [{issue, who: ['Thorn (challenger)', 'Flint (evidence grader)']}].
 * Nothing is dropped: a repeat only adds its author to the point it repeats. */
export function issueGroups(dissent) {
  const list = Array.isArray(dissent) ? dissent : [];
  const name = (issue) => `${issue.speaker} (${TITLES[issue.role] || 'reviewer'})`;
  const groups = [];
  const byNumber = new Map();
  for (const issue of list) {
    const first = Number.isInteger(issue.same_as) ? byNumber.get(issue.same_as) : null;
    if (first) {
      if (!first.who.includes(name(issue))) first.who.push(name(issue));
      continue;
    }
    const group = { issue, who: [name(issue)] };
    groups.push(group);
    if (Number.isInteger(issue.n)) byNumber.set(issue.n, group);
  }
  return groups;
}

/** The reader's own day of a server timestamp, as YYYY-MM-DD. The server
 * keeps UTC, so the first ten characters of a question asked on a US evening
 * are the next day. A bare date is kept as it is; '' when there is none. */
export function localDay(iso) {
  const s = String(iso ?? '').trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const d = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(s) ? new Date(s) : null;
  if (!d || Number.isNaN(d.getTime())) return '';
  const two = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

/** Everything a person needs to keep a finished review, as plain text. */
export function exportText(run) {
  const final = (run && run.final) || {};
  const evidence = Array.isArray(run && run.evidence) ? run.evidence : [];
  const lines = ['BALM Literature team review', ''];
  lines.push(`Question: ${String((run && run.question) || '').trim()}`);
  const day = localDay(run && run.created);
  if (day) lines.push(`Asked: ${day}`);
  const terms = searchTerms(run);
  if (terms) lines.push(`BALM searched its paper index for: ${terms}`);
  lines.push('', run && run.consensus ? 'SUMMARY (the reviewers agreed)' : 'PROVISIONAL SUMMARY (the reviewers did not agree)');
  lines.push(`Strength of evidence: ${strengthOf(final)[0]}. ${COPY.labelNote}`, '');
  for (const point of splitPoints(plainRefs(final.text))) lines.push(`- ${point}`);
  lines.push('', COPY.questioned.toUpperCase());
  const dissent = Array.isArray(final.dissent) ? final.dissent : [];
  if (!dissent.length) lines.push(COPY.noneQuestioned);
  for (const group of issueGroups(dissent)) {
    lines.push(`- ${group.who.join(' and ')}: ${plainRefs(group.issue.message)}`);
  }
  if (final.not_shown) lines.push('', 'WHAT THE PAPERS DO NOT SHOW', plainRefs(final.not_shown));
  lines.push('', COPY.papers.toUpperCase());
  for (const e of evidence) {
    const n = String(e.id || '').slice(1);
    const pm = pubmedId(e);
    lines.push(`[${n}] ${[String(e.title || 'Untitled paper').replace(/\.+$/, ''), e.journal, e.year].filter(Boolean).join('. ')}.${pm ? ` PubMed ID ${pm}.` : ''}`);
  }
  const lost = lostMembers(run);
  if (lost.length) lines.push('', `${lost.join(' ')} The summary rests on the other readers.`);
  lines.push('', `${COPY.aiNote} ${COPY.votesNote}`, FOOTER);
  return lines.join('\n');
}

/* ------------------------------------------------------------------- view */

function ensureCss() {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === CSS_HREF) return;
  }
  document.head.appendChild(h('link', { rel: 'stylesheet', href: CSS_HREF }));
}

function show(node, on) {
  if (on) node.removeAttribute('hidden'); else node.setAttribute('hidden', '');
}

function goToPaper(id) {
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const card = document.getElementById(`lt-paper-${id.slice(1)}`);
  if (!card) return;
  if (typeof card.scrollIntoView === 'function') card.scrollIntoView({ block: 'center' });
  if (typeof card.focus === 'function') card.focus({ preventScroll: true });
}

function refNode(id, known) {
  const n = id.slice(1);
  const paper = known.get(id);
  if (!paper) return n;
  const link = h('a', { class: 'lt-ref', href: `#lt-paper-${n}`, 'data-ref': id,
    title: paper.title || null, 'aria-label': `Paper ${n}${paper.title ? `: ${paper.title}` : ''}` }, n);
  link.addEventListener('click', (ev) => { ev.preventDefault(); goToPaper(id); });
  return link;
}

const byId = (evidence) => new Map((Array.isArray(evidence) ? evidence : []).map((e) => [e.id, e]));

/** A reviewer's text as nodes: each evidence key becomes a numbered link to
 * that paper's card further down the page. */
export function citedNodes(text, evidence) {
  const known = byId(evidence);
  return refTokens(text).map((t) => (t.ref ? refNode(t.ref, known) : t.text));
}

/** "About papers 1, 3." under a statement that lists papers without naming
 * them in its text. */
function aboutPapers(ids, text, evidence) {
  const list = (Array.isArray(ids) ? ids : []).filter((id) => REF_ID.test(id));
  if (!list.length || refTokens(text).some((t) => t.ref)) return null;
  const known = byId(evidence);
  const nodes = [];
  list.forEach((id, i) => { if (i) nodes.push(', '); nodes.push(refNode(id, known)); });
  return h('p', { class: 'lt-fine' }, list.length === 1 ? 'About paper ' : 'About papers ', nodes, '.');
}

async function defaultFetchText(href) {
  const res = await fetch(href, { credentials: 'same-origin', headers: { Accept: 'text/plain' } });
  if (!res.ok) throw Object.assign(new Error('citation'), { status: res.status });
  return res.text();
}

async function defaultCopy(text) {
  if (typeof navigator === 'undefined' || !navigator.clipboard) throw new Error('clipboard');
  await navigator.clipboard.writeText(text);
}

function defaultDownload(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const link = h('a', { href: url, download: name, hidden: true });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const PASSAGE_SHOWN = 600; // characters of a passage on screen before "Show the whole passage"

/** A passage, whole when short; a long one shows its opening and a button
 * that opens the rest in place. */
function passageNodes(text) {
  if (text.length <= PASSAGE_SHOWN + 120) return h('blockquote', null, text);
  const cut = text.lastIndexOf(' ', PASSAGE_SHOWN);
  const head = text.slice(0, cut > PASSAGE_SHOWN / 2 ? cut : PASSAGE_SHOWN);
  const rest = h('span', { hidden: true }, text.slice(head.length));
  const dots = h('span', null, ' …');
  const more = h('button', { class: 'linkbtn lt-more', type: 'button', 'aria-expanded': 'false' }, COPY.wholePassage);
  more.addEventListener('click', () => {
    const opening = rest.hasAttribute('hidden');
    show(rest, opening);
    show(dots, !opening);
    more.setAttribute('aria-expanded', String(opening));
    more.textContent = opening ? COPY.lessPassage : COPY.wholePassage;
  });
  return [h('blockquote', null, head, dots, rest), more];
}

/** One paper: number, title, journal and year, the passage the team read and
 * a citation that opens in place. `view` may carry fetchText and copy. */
export function evidenceCard(evidence, runId, view = {}) {
  const n = String(evidence.id || '').slice(1);
  const href = citationHref(runId, evidence.id);
  const pm = pubmedId(evidence);
  const meta = [[evidence.journal, evidence.year].filter(Boolean).join(' · '), pm ? `PubMed ID ${pm}` : ''].filter(Boolean);
  const card = h('article', { class: 'cite lt-paper', 'data-evidence': evidence.id, id: n ? `lt-paper-${n}` : null, tabindex: '-1' },
    h('div', { class: 'lt-paper-head' },
      h('span', { class: 'lt-paper-n', 'aria-hidden': 'true' }, n),
      h('div', { class: 'stack' },
        h('h3', { class: 'ct' }, n ? h('span', { class: 'sr-only' }, `Paper ${n}: `) : null, evidence.title || 'Untitled paper'),
        meta.length ? h('p', { class: 'cm' }, meta.map((m) => h('span', null, m))) : null)),
    isTitleOnly(evidence)
      ? h('p', { class: 'lt-title-only' }, COPY.titleOnly)
      : [h('p', { class: 'lt-passage-label' }, COPY.passage), passageNodes(String(evidence.snippet || ''))]);
  if (!href) return card;
  const open = h('a', { class: 'btn btn-quiet small', href, target: '_blank', rel: 'noopener noreferrer', 'aria-expanded': 'false' }, COPY.showCite);
  const box = h('div', { class: 'lt-cite', hidden: true, role: 'status', 'aria-live': 'polite' });
  let loaded = false;
  open.addEventListener('click', async (ev) => {
    ev.preventDefault();
    const opening = box.hasAttribute('hidden');
    show(box, opening);
    open.setAttribute('aria-expanded', String(opening));
    open.textContent = opening ? COPY.hideCite : COPY.showCite;
    if (!opening || loaded) return;
    box.replaceChildren(h('p', { class: 'muted' }, COPY.citeLoading));
    try {
      const cite = parseCitation(await (view.fetchText || defaultFetchText)(href));
      loaded = true;
      box.replaceChildren(...(cite.lines.length ? cite.lines.map((line) => h('p', null, line)) : [h('pre', { class: 'lt-cite-raw' }, cite.raw)]));
    } catch {
      box.replaceChildren(h('p', null, COPY.citeFailed));
    }
  });
  card.appendChild(h('div', { class: 'cluster lt-paper-actions' }, open));
  card.appendChild(box);
  return card;
}

function teamSteps(run, live) {
  const evidence = Array.isArray(run.evidence) ? run.evidence : [];
  const searching = live && run.stage === 'retrieval';
  const search = evidence.length ? [`Done: ${evidence.length} ${evidence.length === 1 ? 'paper' : 'papers'}`, 'pass']
    : searching ? ['Working now', 'run'] : live ? ['Waiting', ''] : ['Stopped here', 'fail'];
  const row = (who, what, state, id) => h('li', { class: ['lt-step', state[1] === 'run' && 'is-now', state[1] === 'fail' && 'is-failed'], 'data-agent': id },
    h('span', { class: 'lt-step-who' }, h('b', null, who), h('span', null, what)),
    h('span', { class: state[1] ? ['badge', state[1]] : 'badge' }, state[0]));
  const list = h('ol', { class: 'lt-steps', 'aria-label': 'Review team' },
    row('Paper search', 'finds papers on the topics in your question', search, 'search'));
  for (const agent of run.roster || []) list.appendChild(row(agent.speaker, memberTask(agent), memberState(agent, live), agent.id));
  return list;
}

function turnCard(message, evidence) {
  const card = h('article', { class: 'panel lt-turn', 'data-message': message.id },
    h('h3', null, message.speaker, h('span', null, ` — ${memberTask(message)}`)));
  if (typeof message.approve === 'boolean') {
    const grade = Object.hasOwn(GRADES, message.grade) ? ` Evidence grade: ${GRADES[message.grade]}.` : '';
    card.appendChild(h('p', { class: 'lt-verdict' }, (message.approve
      ? 'Verdict: the first summary can stand, with the points raised.'
      : 'Verdict: the first summary should not stand as written.') + grade));
  }
  card.appendChild(h('p', { class: 'lt-prose' }, citedNodes(message.message, evidence)));
  const about = aboutPapers(message.citations, message.message, evidence);
  if (about) card.appendChild(about);
  if (message.challenge) {
    card.appendChild(h('p', { class: 'lt-turn-label' }, 'Strongest objection'));
    card.appendChild(h('p', { class: 'lt-prose' }, citedNodes(message.challenge, evidence)));
  }
  return card;
}

function answerSection(run, view) {
  const final = run.final;
  const evidence = run.evidence || [];
  const agreed = run.consensus === true;
  const [words, lit] = strengthOf(final);
  const text = String(final.text || '').replace(/^Provisional evidence summary — the team did not reach consensus\.\s*/, '');
  const points = splitPoints(text);
  const body = points.length >= 3
    ? h('ul', { class: 'lt-points' }, points.map((p) => h('li', null, citedNodes(p, evidence))))
    : h('p', { class: 'lt-points-one lt-prose' }, citedNodes(text, evidence));
  const note = h('p', { class: 'lt-keep-note', role: 'status', 'aria-live': 'polite' });
  const caseBox = h('div', { class: 'lt-case', hidden: true });
  const download = h('button', { class: 'btn btn-quiet', type: 'button' }, COPY.download);
  const copy = h('button', { class: 'btn btn-quiet', type: 'button' }, COPY.copy);
  const toCase = h('button', { class: 'btn btn-quiet', type: 'button' }, COPY.toCase);
  download.addEventListener('click', () => {
    try { (view.download || defaultDownload)(`balm-literature-review-${String(run.id).slice(3, 11)}.txt`, exportText(run)); note.textContent = ''; }
    catch { note.textContent = 'The file could not be made in this browser. Use Copy summary instead.'; }
  });
  copy.addEventListener('click', async () => {
    try { await (view.copy || defaultCopy)(exportText(run)); note.textContent = COPY.copied; }
    catch { note.textContent = COPY.copyFailed; }
  });
  toCase.addEventListener('click', () => { if (view.openCases) void view.openCases(run, caseBox, note, toCase); });
  if (!view.openCases) show(toCase, false);
  return h('section', { class: 'ai-draft lt-answer', 'aria-label': 'What the papers say', 'data-final': '1' },
    h('h2', null, agreed ? 'What the papers say' : 'The reviewers did not agree: a provisional summary'),
    h('div', { class: 'lt-answer-meta' },
      h('span', { class: 'strength', 'data-strength': String(final.confidence || '') },
        h('span', { class: 'pips', 'aria-hidden': 'true' }, [1, 2, 3].map((i) => h('i', { class: i <= lit ? 'on' : null }))),
        `Strength of evidence: ${words}`),
      h('span', { class: 'badge' }, 'AI-written summary')),
    h('p', { class: 'lt-strength-note' }, COPY.labelNote),
    body,
    lostMembers(run).length
      ? h('p', { class: 'callout honest lt-lost', 'data-lost': '1' }, `${lostMembers(run).join(' ')} The summary rests on the other readers.`)
      : null,
    h('p', { class: 'lt-fine' }, `${COPY.aiNote} ${COPY.caution}`),
    h('p', { class: 'lt-fine' }, COPY.votesNote),
    h('div', { class: 'lt-keep' },
      h('div', { class: 'cluster lt-keep-row' }, download, copy, toCase),
      note, caseBox));
}

function questionedSection(run) {
  const groups = issueGroups(run.final.dissent);
  // Deliberately not a collapsed element. What the checkers questioned is
  // always on screen, even when the team says it agreed.
  const section = h('section', { class: 'lt-section', 'aria-label': COPY.questioned, 'data-dissent': '1' },
    h('h2', null, COPY.questioned, groups.length ? h('span', { class: 'lt-count' }, String(groups.length)) : null));
  if (!groups.length) {
    section.appendChild(h('p', { class: 'lt-lede' }, COPY.noneQuestioned));
    return section;
  }
  section.appendChild(h('p', { class: 'lt-lede' }, COPY.questionedLede));
  section.appendChild(h('ul', { class: 'lt-issues' }, groups.map(({ issue, who }) => h('li', { class: 'lt-issue', 'data-issue': String(issue.n || '') },
    h('p', { class: 'lt-issue-who' }, who.map((w) => w.replace(' (', ' · ').replace(/\)$/, '')).join(' and ')),
    h('p', { class: 'lt-prose' }, citedNodes(issue.message, run.evidence)),
    aboutPapers(issue.citations, issue.message, run.evidence)))));
  return section;
}

function papersSection(run, view) {
  const evidence = Array.isArray(run.evidence) ? run.evidence : [];
  const section = h('section', { class: 'lt-section', 'aria-label': COPY.papers, 'data-evidence-board': '1' },
    h('h2', null, COPY.papers, evidence.length ? h('span', { class: 'lt-count' }, String(evidence.length)) : null));
  if (!evidence.length) {
    section.appendChild(h('p', { class: 'muted' }, COPY.noPapers));
    return section;
  }
  section.appendChild(h('p', { class: 'lt-lede' }, COPY.papersLede));
  section.appendChild(h('div', { class: 'cites' }, evidence.map((item) => evidenceCard(item, run.id, view))));
  return section;
}

function limitsSection(run) {
  const terms = searchTerms(run);
  const n = (run.evidence || []).length;
  return h('section', { class: 'lt-section', 'aria-label': COPY.limits, 'data-limits': '1' },
    h('h2', null, COPY.limits),
    h('ul', { class: 'lt-limits' },
      run.final && run.final.not_shown
        ? h('li', { 'data-not-shown': '1' }, h('b', null, 'What the papers do not show, in the team’s words: '), citedNodes(run.final.not_shown, run.evidence))
        : null,
      terms ? h('li', null, 'BALM searched its paper index for: ', h('span', { class: 'lt-terms', 'data-safe-query': '1' }, terms),
        '. Words in your question that are not on its list of medical topics were left out of the search.') : null,
      h('li', null, `The team read one short passage from each of ${n} ${n === 1 ? 'paper' : 'papers'}. It did not read the full papers, and it did not search outside BALM’s index.`),
      h('li', null, 'It did not look at your records. For a review of your own records, use ',
        h('a', { class: 'lt-link', href: '/app/swarm', 'data-nav': '1' }, 'Swarm review'), '.')));
}

function talkSection(run, live, collapsed) {
  const turns = Array.isArray(run.transcript) ? run.transcript : [];
  const body = h('div', { class: 'lt-talk', id: 'lt-talk-body' });
  if (collapsed && (run.roster || []).length) body.appendChild(teamSteps(run, live));
  for (const message of turns) body.appendChild(turnCard(message, run.evidence));
  const section = h('section', { class: 'lt-section', 'aria-label': 'Discussion', 'data-transcript': '1' },
    h('h2', null, live ? COPY.talkSoFar : run.final ? COPY.talk : COPY.talkStopped, turns.length ? h('span', { class: 'lt-count' }, `${turns.length} ${turns.length === 1 ? 'statement' : 'statements'}`) : null));
  if (collapsed) {
    const toggle = h('button', { class: 'btn btn-quiet', type: 'button', 'aria-expanded': 'false', 'aria-controls': 'lt-talk-body' }, COPY.showTalk);
    show(body, false);
    toggle.addEventListener('click', () => {
      const opening = body.hasAttribute('hidden');
      show(body, opening);
      toggle.setAttribute('aria-expanded', String(opening));
      toggle.textContent = opening ? COPY.hideTalk : COPY.showTalk;
    });
    section.appendChild(h('p', { class: 'lt-lede' }, 'Each member’s statement in the order it was made, and the verdicts of the two checkers.'));
    section.appendChild(h('div', { class: 'cluster' }, toggle));
  }
  section.appendChild(body);
  return section;
}

function introPanel() {
  return h('section', { class: 'panel lt-intro', 'aria-label': COPY.howTitle, 'data-intro': '1' },
    h('h2', null, COPY.howTitle),
    h('ol', { class: 'lt-how' }, HOW.map(([title, text]) => h('li', null, h('strong', null, title), h('span', null, text)))),
    h('p', { class: 'lt-hint' }, 'A review usually takes one to three minutes.'));
}

function stopButton(view) {
  const stop = h('button', { class: 'btn btn-quiet small', type: 'button' }, COPY.stop);
  stop.addEventListener('click', () => { stop.setAttribute('disabled', ''); view.onStop(); });
  return h('div', { class: 'cluster lt-stop' }, stop,
    h('span', { class: 'lt-hint' }, 'Stopping takes effect when the member working now has answered.'));
}

/** The person's earlier reviews, newest first: each opens on a click and can
 * be deleted. They come a page at a time; older ones load on request. */
function historySection(items, view) {
  const section = h('section', { class: 'lt-section', 'aria-label': COPY.earlier, 'data-history': '1' },
    h('h2', null, COPY.earlier, h('span', { class: 'lt-count' }, String(items.length))),
    h('ul', { class: 'lt-history' }, items.map((item) => {
      const [words, tone] = historyState(item);
      const question = String(item.question || '').trim() || 'A question without words';
      const open = h('button', { class: 'lt-history-open', type: 'button', 'data-run': item.id }, question);
      open.addEventListener('click', () => { if (view.onOpen) view.onOpen(item.id); });
      const day = localDay(item.created);
      let remove = null;
      if (view.onDelete) {
        remove = h('button', { class: 'linkbtn lt-history-delete', type: 'button', 'data-delete': item.id,
          'aria-label': `${COPY.deleteReview}: ${question}` }, COPY.deleteReview);
        remove.addEventListener('click', () => view.onDelete(item.id));
      }
      return h('li', { class: 'lt-history-item' }, open,
        h('span', { class: 'lt-history-meta' }, h('span', { class: tone ? ['badge', tone] : 'badge' }, words),
          day ? h('span', { class: 'muted' }, fmtDate(day)) : null, remove));
    })));
  if (view.historyNote) section.appendChild(h('p', { class: 'lt-hint', role: 'status' }, view.historyNote));
  if (view.historyMore && view.onMore) {
    const older = h('button', { class: 'btn btn-quiet small', type: 'button', 'data-older': '1' }, COPY.older);
    older.addEventListener('click', () => { older.setAttribute('disabled', ''); view.onMore(); });
    section.appendChild(h('div', { class: 'cluster' }, older));
  }
  return section;
}

/** Draw one state of the page's output area. `view` (all optional): pending,
 * errorLink {href,label}, errorAction {label, run()}, fetchText, copy,
 * download, openCases, history [{id, question, status, reason, created}],
 * historyMore, historyNote, onOpen(id), onDelete(id), onMore(), onNew(),
 * onStop(). */
export function renderRun(root, state, view = {}) {
  root.replaceChildren();
  if (state.error) {
    const notice = h('div', { class: 'degraded lt-notice', role: 'alert' }, h('span', null, state.error));
    if (view.errorLink) notice.appendChild(h('a', { class: 'lt-link', href: view.errorLink.href, 'data-nav': '1' }, view.errorLink.label));
    if (view.errorAction) {
      const act = h('button', { class: 'btn btn-quiet small', type: 'button' }, view.errorAction.label);
      act.addEventListener('click', () => view.errorAction.run());
      notice.appendChild(act);
    }
    root.appendChild(notice);
  }
  const run = state.run;
  if (!run) {
    if (view.pending || state.id) {
      root.appendChild(h('section', { class: 'panel lt-live', 'aria-label': 'Team status' },
        h('p', { class: 'working-line', role: 'status', 'aria-live': 'polite' },
          h('span', { class: 'bars3', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')), view.pending ? COPY.sending : 'Opening the review…')));
    } else {
      if (!state.error) root.appendChild(introPanel());
      const earlier = (Array.isArray(view.history) ? view.history : []).filter((item) => item && RUN_ID.test(item.id || ''));
      if (earlier.length) root.appendChild(historySection(earlier, view));
    }
    return;
  }
  const live = ACTIVE.has(run.status);
  const roster = Array.isArray(run.roster) ? run.roster : [];
  const turns = Array.isArray(run.transcript) ? run.transcript : [];
  const asked = h('div', { class: 'lt-asked-row' },
    run.question ? h('p', { class: 'lt-asked' }, h('b', null, 'Question: '), run.question) : null);
  if (!live && view.onNew) {
    const fresh = h('button', { class: 'btn btn-quiet small', type: 'button' }, COPY.fresh);
    fresh.addEventListener('click', () => view.onNew());
    asked.appendChild(fresh);
  }
  if (asked.firstChild) root.appendChild(asked);
  const lost = lostMembers(run);

  if (live) {
    const terms = searchTerms(run);
    root.appendChild(h('section', { class: 'panel lt-live', 'aria-label': 'Team status' },
      h('p', { class: 'working-line', role: 'status', 'aria-live': 'polite' },
        h('span', { class: 'bars3', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')), statusLine(run)),
      h('p', { class: 'lt-hint' }, COPY.usual),
      terms ? h('p', { class: 'lt-hint' }, 'Searching for: ', h('span', { class: 'lt-terms', 'data-safe-query': '1' }, terms)) : null,
      lost.length ? h('p', { class: 'lt-hint', 'data-lost': '1' }, `${lost.join(' ')} The review carries on with the other readers.`) : null,
      teamSteps(run, true),
      view.onStop ? stopButton(view) : null));
    if (turns.length) root.appendChild(talkSection(run, true, false));
    if ((run.evidence || []).length) root.appendChild(papersSection(run, view));
    return;
  }

  if (run.status === 'draft' || !run.final) {
    const saved = run.reason === 'saved_by_user';
    root.appendChild(h('div', { class: 'degraded lt-stopped', role: 'alert', 'data-draft': '1' },
      h('div', { class: 'stack' },
        h('strong', null, COPY.stoppedTitle),
        h('p', null, reasonText(run)),
        h('p', null, saved ? COPY.savedNext : COPY.stoppedNext))));
    if (roster.length) {
      root.appendChild(h('section', { class: 'lt-section', 'aria-label': 'Named review team' },
        h('h2', null, 'How far the team got'), teamSteps(run, false)));
    }
    if (turns.length) root.appendChild(talkSection(run, false, false));
    // Nothing was searched for a question that was only saved, or that named no known topic.
    if (!saved && run.reason !== 'redaction_empty') root.appendChild(papersSection(run, view));
    return;
  }

  root.appendChild(answerSection(run, view));
  root.appendChild(questionedSection(run));
  root.appendChild(papersSection(run, view));
  root.appendChild(limitsSection(run));
  root.appendChild(talkSection(run, false, true));
}

/* ------------------------------------------------------------------ mount */

let lastRunId = null; // the review last on screen, in memory only (never the question)

export function mountLitTeam(root, options = {}) {
  const api = options.api || kitApi;
  const schedule = options.schedule || ((fn, ms) => setTimeout(fn, ms));
  const cancel = options.cancelSchedule || ((id) => clearTimeout(id));
  let state = initialTranscript(), disposed = false, timer = null, generation = 0, pending = false;
  let aborter = null, errorLink = null, errorAction = null, earlier = [];
  let earlierMore = false, historyNote = '';
  let filled = ''; // the question this page last put in the box (an earlier review's), never one being typed
  ensureCss();
  // The heading is the name the rail and the breadcrumb use for this page.
  const title = h('div', { class: 'page-head lt-head' },
    h('h1', null, COPY.title),
    h('p', { class: 'lt-lead' }, COPY.lead),
    h('ul', { class: 'lt-differs' },
      h('li', null, h('b', null, 'Not the same as the '), h('a', { href: '/app/library', 'data-nav': '1' }, 'Library'),
        ': there you search the papers and read them yourself. Here a team reads them for you and answers one question.'),
      h('li', null, h('b', null, 'Not the same as a '), h('a', { href: '/app/swarm', 'data-nav': '1' }, 'Swarm review'),
        ': that one reads your own records. The Literature team reads published research only and never sees your records.')),
    h('p', { class: 'lt-caution' }, COPY.caution));
  const input = h('textarea', { id: 'lit-team-question', class: 'textarea', rows: '4', maxlength: '4000', required: true,
    placeholder: COPY.placeholder, 'aria-describedby': 'lit-team-privacy lit-team-note' });
  const ask = h('button', { class: 'btn btn-primary', type: 'submit' }, COPY.ask);
  const save = h('button', { class: 'btn btn-quiet', type: 'button' }, COPY.save);
  const resume = h('button', { class: 'btn btn-quiet', type: 'button', hidden: true }, COPY.reconnect);
  const formNote = h('p', { id: 'lit-team-note', class: 'lt-form-note', role: 'alert' });
  const examples = h('div', { class: 'lt-examples' }, h('p', { class: 'lt-examples-label' }, COPY.examples),
    h('div', { class: 'lt-example-row' }, EXAMPLES.map((text) => {
      const pick = h('button', { class: 'btn btn-quiet small lt-example', type: 'button' }, text);
      pick.addEventListener('click', () => { input.value = text; formNote.textContent = ''; if (typeof input.focus === 'function') input.focus(); });
      return pick;
    })));
  const form = h('form', { class: 'panel stack lt-form' },
    h('label', { for: 'lit-team-question', class: 'lt-label' }, COPY.label), input,
    h('p', { id: 'lit-team-privacy', class: 'lt-hint' }, COPY.privacy),
    formNote,
    h('div', { class: 'cluster lt-actions' }, ask, save, resume),
    examples);
  const output = h('div', { class: 'stack lt-out', 'data-team-output': '1' });
  const footer = h('footer', { class: 'panel lt-foot' }, h('p', null, FOOTER));
  root.replaceChildren(h('div', { class: 'lane-litteam stack' }, title, form, output, footer));

  /* "Add to a case": the finished review goes into one of the person's open
   * cases as a note, through the Cases card's own routes. */
  async function openCases(run, box, note, button) {
    if (!box.hasAttribute('hidden')) { show(box, false); return; }
    note.textContent = COPY.casesLoading;
    button.setAttribute('disabled', '');
    let cases = [];
    try {
      const data = await api('/api/case/cases');
      cases = (Array.isArray(data && data.cases) ? data.cases : [])
        .filter((c) => c && /^[A-Za-z0-9_-]{1,64}$/.test(String(c.id || '')) && (c.status === 'active' || c.status === 'gate'));
    } catch (error) {
      if (disposed) return;
      button.removeAttribute('disabled');
      note.textContent = error && error.status === 404 ? COPY.casesOff : COPY.casesFailed;
      return;
    }
    if (disposed) return;
    button.removeAttribute('disabled');
    if (!cases.length) {
      note.replaceChildren(COPY.casesNone, ' ', h('a', { class: 'lt-link', href: '/app/case', 'data-nav': '1' }, 'Open Cases'));
      return;
    }
    note.textContent = '';
    const select = h('select', { class: 'select', id: 'lt-case-pick' },
      cases.map((c) => h('option', { value: c.id }, String(c.title || 'Untitled case'))));
    const add = h('button', { class: 'btn', type: 'button' }, 'Add as a note');
    add.addEventListener('click', async () => {
      const chosen = cases.find((c) => c.id === select.value) || cases[0];
      add.setAttribute('disabled', '');
      try {
        await api(`/api/case/cases/${chosen.id}/notes`, { method: 'POST', body: { body: exportText(run).slice(0, NOTE_MAX), on_sheet: false } });
        if (disposed) return;
        show(box, false);
        note.replaceChildren(`Added to “${String(chosen.title || 'your case')}” as a note. `, h('a', { class: 'lt-link', href: '/app/case', 'data-nav': '1' }, 'Open Cases'));
      } catch (error) {
        if (disposed) return;
        add.removeAttribute('disabled');
        note.textContent = error && error.code === 'consent_required'
          ? 'Saving is switched off for your account. Open Account, choose Consents and turn on “Keep my records in BALM”.'
          : COPY.caseAddFailed;
      }
    });
    box.replaceChildren(h('label', { for: 'lt-case-pick', class: 'lt-label' }, 'Which case?'),
      h('div', { class: 'lt-case-row' }, select, add));
    show(box, true);
  }

  function draw() {
    if (disposed) return;
    const active = pending || ACTIVE.has(state.run?.status);
    for (const button of [ask, save]) active ? button.setAttribute('disabled', '') : button.removeAttribute('disabled');
    ask.textContent = state.run?.status !== 'draft' ? COPY.ask : state.run.reason === 'saved_by_user' ? COPY.askSaved : COPY.retry;
    show(resume, Boolean(state.error && state.id));
    renderRun(output, state, { pending, errorLink, errorAction, openCases, history: earlier,
      historyMore: earlierMore, historyNote,
      onOpen: (id) => { void open(id); }, onDelete: (id) => { void deleteRun(id); }, onMore: () => { void loadOlder(); },
      onNew: startOver, onStop: () => { void stopRun(); },
      fetchText: options.fetchText, copy: options.copy, download: options.download });
    if (options.onState) options.onState(state);
  }

  function fail(message, link = null, action = null) {
    errorLink = link;
    errorAction = action;
    state = reduceTranscript(state, { type: 'error', message });
    draw();
  }

  function apply(run) {
    const next = reduceTranscript(state, { type: 'snapshot', run });
    if (next === state) return;
    state = next;
    errorLink = null;
    errorAction = null;
    if (state.id) lastRunId = state.id;
    draw();
  }

  function keepAddress() {
    if (!state.id || options.updateHistory === false) return;
    if (typeof location === 'undefined' || typeof history === 'undefined' || typeof history.replaceState !== 'function') return;
    history.replaceState(null, '', `${location.pathname}#${state.id}`);
  }

  /* The person's earlier reviews. One still running is opened at once: it is
   * the only one that can be running, and the next question would be refused
   * until it ends. A server without this list changes nothing on the page. */
  async function loadHistory() {
    const epoch = generation;
    let data = null;
    try { data = await api(TEAM_API); } catch { return; }
    if (disposed || epoch !== generation || state.id || pending) return;
    if (data && RUN_ID.test(data.active || '')) { void open(data.active); return; }
    earlier = Array.isArray(data && data.runs) ? data.runs : [];
    earlierMore = Boolean(data && data.more === true);
    historyNote = '';
    draw();
  }

  /* The next page of the list: the reviews older than the last one shown.
   * When that one is gone (deleted in another tab) the server does not know
   * it (404): it leaves the list and the one before it is asked from. With
   * none left, the list is read afresh. */
  async function loadOlder() {
    const epoch = generation;
    let data = null;
    for (;;) {
      const shown = earlier.filter((item) => item && RUN_ID.test(item.id || ''));
      const last = shown[shown.length - 1];
      if (disposed) return;
      if (!last) { historyNote = ''; draw(); void loadHistory(); return; }
      try { data = await api(`${TEAM_API}?before=${last.id}`); break; } catch (error) {
        if (disposed || epoch !== generation) return;
        if (error && error.status === 404) {
          earlier = earlier.filter((item) => item && item.id !== last.id);
          if (lastRunId === last.id) lastRunId = null;
          continue;
        }
        historyNote = COPY.olderFailed;
        draw();
        return;
      }
    }
    if (disposed || epoch !== generation) return;
    const seen = new Set(earlier.map((item) => item && item.id));
    earlier = earlier.concat((Array.isArray(data && data.runs) ? data.runs : []).filter((item) => item && !seen.has(item.id)));
    earlierMore = Boolean(data && data.more === true);
    historyNote = '';
    draw();
  }

  /* Delete one earlier review once the person says yes. One that is gone
   * already (another tab) just leaves the list. */
  async function deleteRun(id) {
    if (!RUN_ID.test(id || '') || disposed) return;
    let yes = false;
    try {
      yes = await (options.confirm || confirmDialog)({ title: COPY.deleteTitle, body: COPY.deleteBody,
        confirmText: COPY.deleteYes, cancelText: COPY.deleteNo, danger: true });
    } catch { yes = false; }
    if (!yes || disposed) return;
    try {
      await api(`${TEAM_API}/${id}`, { method: 'DELETE' });
    } catch (error) {
      if (disposed) return;
      if (!(error && error.status === 404)) { historyNote = COPY.deleteFailed; draw(); return; }
    }
    if (disposed) return;
    earlier = earlier.filter((item) => item && item.id !== id);
    if (lastRunId === id) lastRunId = null;
    historyNote = '';
    draw();
    if (!earlier.length && earlierMore) void loadHistory();
  }

  /* Back to an empty box: the review stays stored and is in the list. */
  function startOver() {
    if (pending || ACTIVE.has(state.run?.status) || disposed) return;
    generation += 1;
    if (timer !== null) cancel(timer);
    if (aborter) aborter.abort();
    errorLink = null;
    errorAction = null;
    lastRunId = null;
    state = initialTranscript();
    input.value = '';
    filled = '';
    formNote.textContent = '';
    if (options.updateHistory !== false && typeof location !== 'undefined' && typeof history !== 'undefined'
      && typeof history.replaceState === 'function') {
      history.replaceState(null, '', location.pathname);
    }
    draw();
    if (typeof input.focus === 'function') input.focus();
    void loadHistory();
  }

  async function stopRun() {
    const id = state.id;
    if (!id || !ACTIVE.has(state.run?.status) || disposed) return;
    try {
      const run = await api(`${TEAM_API}/${id}/cancel`, { method: 'POST' });
      if (disposed || state.id !== id) return;
      apply(run);
    } catch {
      if (disposed || state.id !== id) return;
      fail(COPY.stopFailed);
    }
  }

  async function poll(epoch) {
    if (disposed || epoch !== generation || !state.id) return;
    aborter = new AbortController();
    try {
      const run = await api(`${TEAM_API}/${state.id}`, { signal: aborter.signal });
      if (disposed || epoch !== generation) return;
      apply(run);
      if (ACTIVE.has(state.run?.status)) timer = schedule(() => poll(epoch), options.pollMs ?? 700);
    } catch (error) {
      if (disposed || epoch !== generation || error.name === 'AbortError') return;
      if (error.status === 404 && !state.run) {
        if (lastRunId === state.id) lastRunId = null;
        state = initialTranscript();
        fail(COPY.notFound);
        return;
      }
      fail(COPY.lostContact);
    }
  }

  async function submit(draftOnly) {
    const question = input.value?.trim() || '';
    if (pending || ACTIVE.has(state.run?.status) || disposed) return;
    if (!question) {
      formNote.textContent = COPY.needQuestion;
      if (typeof input.focus === 'function') input.focus();
      return;
    }
    formNote.textContent = '';
    generation += 1;
    const epoch = generation;
    if (timer !== null) cancel(timer);
    if (aborter) aborter.abort();
    pending = true;
    errorLink = null;
    errorAction = null;
    state = initialTranscript();
    draw();
    aborter = new AbortController();
    try {
      const run = await api(TEAM_API, { method: 'POST', body: { question, draft_only: draftOnly }, signal: aborter.signal });
      if (disposed || epoch !== generation) return;
      pending = false;
      apply(run);
      keepAddress();
      if (ACTIVE.has(state.run?.status)) timer = schedule(() => poll(epoch), options.pollMs ?? 700);
    } catch (error) {
      if (disposed || epoch !== generation) return;
      pending = false;
      const problem = submitError(error);
      const running = error && error.code === 'team_busy' && lastRunId;
      fail(problem.text, problem.link || null, running ? { label: 'Show the running review', run: () => { void open(lastRunId, { keepQuestion: true }); } } : null);
    }
  }

  async function open(runId, { keepQuestion = false } = {}) {
    if (!RUN_ID.test(runId || '') || disposed) return;
    generation += 1;
    if (timer !== null) cancel(timer);
    if (aborter) aborter.abort();
    errorLink = null;
    errorAction = null;
    state = reduceTranscript(state, { type: 'open', id: runId });
    pending = false;
    draw();
    await poll(generation);
    if (disposed || state.run?.id !== runId) return;
    // The box takes the review's question when it is empty or still holds the
    // one this page put there: a question being typed is never overwritten.
    const typed = String(input.value ?? '').trim();
    if (!keepQuestion && (!typed || typed === filled)) {
      input.value = state.run.question;
      filled = String(state.run.question ?? '').trim();
    }
    keepAddress();
  }

  form.addEventListener('submit', (event) => { event.preventDefault(); void submit(false); });
  save.addEventListener('click', () => { void submit(true); });
  resume.addEventListener('click', () => { void poll(generation); });
  draw();
  if (options.resumeId) void open(options.resumeId);
  else if (options.history) void loadHistory();
  return { open, getState: () => state, submit, startOver, stop: stopRun,
    destroy() { disposed = true; generation += 1; if (timer !== null) cancel(timer); if (aborter) aborter.abort(); root.replaceChildren(); } };
}

/** What to open with the page: the review its address names, else the one
 * last on screen in this visit, else the list of earlier reviews (which opens
 * a review that is still running). An address that names something else
 * opens nothing. */
function startOptions() {
  const hash = typeof location !== 'undefined' && location.hash ? location.hash.slice(1) : '';
  return { resumeId: hash || lastRunId, history: !hash };
}

let mounted = null;
export default {
  mount(root, ctx = {}) {
    mounted?.destroy();
    mounted = mountLitTeam(root, { api: ctx.api || kitApi, ...startOptions() });
    return mounted;
  },
  unmount() { mounted?.destroy(); mounted = null; },
};

// Standalone authenticated panel, also importable without automatic mounting.
if (typeof document !== 'undefined') {
  const root = document.getElementById('lit-team-root');
  if (root) {
    mounted = mountLitTeam(root, startOptions());
    if (typeof window !== 'undefined') window.addEventListener('pagehide', () => mounted?.destroy(), { once: true });
  }
}
