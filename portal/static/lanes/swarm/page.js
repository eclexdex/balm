/* BALM swarm lane page (CONTRACT §7/§8).
 * Compose (question + record picker from the timeline) -> run with a live
 * roster (agent cards: stage, tokens, claims), evidence board (claims grouped,
 * disagreement meter, citation chips), synthesis (aiDraft label),
 * release/discard (human gate), doctor-visit sheet print view.
 * Vanilla ESM; text via textContent only; relative kit import works both
 * served (/static/lanes/swarm/page.js) and under node --test. */
import { h, el, ui, browserTimeZone } from '../../kit/balm.js';
import { makeRoom } from './review.js';

export const ROLE_LABELS = {
  historian: 'Record historian',
  radiology: 'Radiology reviewer',
  labs: 'Labs reviewer',
  genetics: 'Genetics reviewer',
  literature: 'Literature reviewer',
  meds: 'Medication reviewer',
  visit: 'Visit-notes reader',
  integrator: 'Clinical integrator',
  coordinator: 'Care-visit coordinator',
  advocate: 'Devil\'s advocate',
  skeptic: 'Skeptic',
  grader: 'Evidence grader',
  judge: 'Comparison of the explanations', // not a seat: the model that compares the explanations two at a time
};

/** E16 plan: {source, note, gaps, error, model} from the run (empty when absent). */
export function planVM(run) {
  const p = run && run.plan && typeof run.plan === 'object' ? run.plan : null;
  if (!p || !p.source) return null;
  return {
    source: p.source === 'planner' ? 'planner' : 'rules',
    note: p.note ? String(p.note) : '',
    error: p.error ? String(p.error) : '',
    model: p.model ? String(p.model) : '',
    gaps: Array.isArray(p.gaps) ? p.gaps.filter((g) => typeof g === 'string' && g).map(String) : [],
    seats: Array.isArray(p.seats) ? p.seats.filter((x) => x && x.role).map((x) => ({ role: String(x.role), label: ROLE_LABELS[x.role] || String(x.role), why: String(x.why || '') })) : [],
  };
}

/** E15 rounds strip: [{id, label, status, calls, tokens, reason}] from the run. */
export function roundsVM(run) {
  const list = Array.isArray(run?.rounds) ? run.rounds : [];
  return list.filter((r) => r && typeof r === 'object').map((r) => ({
    id: String(r.id || ''), label: String(r.label || r.id || ''), status: String(r.status || 'waiting'),
    calls: Number(r.calls || 0), tokens: Number(r.tokens || 0), reason: r.reason ? String(r.reason) : '',
  }));
}

/* ---------------- the work behind the answer (ERRATA E26) ---------------- */

const URGENCY_TEXT = {
  emergency: 'today, as an emergency',
  urgent: 'within a day or a few days',
  soon: 'within about two weeks',
  routine: 'at your next planned appointment',
};
const URGENCY_TONE = { emergency: 'fail', urgent: 'fail', soon: 'hold', routine: 'pass' };
const STANDING_TEXT = { leading: 'fits best', possible: 'possible', unlikely: 'unlikely', excluded: 'ruled out' };
const ISSUE_TEXT = { resolved: 'settled', left_open: 'left open', open: 'still open' };
const CHECK_TEXT = {
  supported: 'the record says this',
  partly: 'the record says part of this',
  not_supported: 'not found in the record',
  contradicted: 'the record says otherwise',
};
const POSITION_TEXT = { agree: 'agrees with', disagree: 'disagrees with', refine: 'refines' };

const str = (v) => (typeof v === 'string' ? v : '');
const list = (v) => (Array.isArray(v) ? v : []);
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});

/** "4 min 20 s" / "45 s" for a number of seconds. */
export function durationText(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
}

/** Steps inside one round: [{id, label, status, calls, tokens, note}]. */
export function stepsVM(round) {
  return list(round?.steps).filter((x) => x && typeof x === 'object' && x.label).map((x) => ({
    id: String(x.id || ''), label: String(x.label), status: String(x.status || 'waiting'),
    calls: Number(x.calls || 0), tokens: Number(x.tokens || 0), note: str(x.note),
  }));
}

/** What is happening now: calls in flight, who is doing what, tokens and time so far.
 * `nowMs` lets a running page count the time since the run was created. */
export function progressVM(run, nowMs) {
  const p = obj(run?.progress);
  const now = list(p.now).filter((x) => x && typeof x === 'object' && x.role).map((x) => ({
    role: String(x.role), label: ROLE_LABELS[x.role] || (x.role === 'referee' ? 'Referee' : String(x.role)),
    doing: str(x.doing),
  }));
  let seconds = Number(p.seconds || 0);
  const created = Date.parse(str(run?.created));
  if (run?.status === 'running' && Number.isFinite(created) && Number.isFinite(nowMs) && nowMs > created) {
    seconds = (nowMs - created) / 1000;
  }
  const inFlight = Number.isInteger(p.in_flight) ? p.in_flight : now.length;
  return {
    known: Object.keys(p).length > 0, seconds, calls: Number(p.calls || 0), tokens: Number(p.tokens || 0),
    tokenCap: Number(p.token_cap || 0), inFlight, now,
    inFlightText: inFlight === 0 ? 'No call to a model is in flight' : `${inFlight} call${inFlight === 1 ? '' : 's'} to the models in flight`,
  };
}

/** The table of possible explanations: rows in plain words, and what changed. */
export function tableVM(run) {
  const t = obj(run?.differential);
  const rows = list(t.rows).filter((r) => r && typeof r === 'object' && r.explanation).map((r) => ({
    cells: { for: tableCell(r, 'for', run), against: tableCell(r, 'against', run) },
    id: String(r.id || ''), explanation: String(r.explanation),
    standing: Object.hasOwn(STANDING_TEXT, r.standing) ? r.standing : 'possible',
    standingText: STANDING_TEXT[r.standing] || STANDING_TEXT.possible,
    confirm: str(r.confirm_or_exclude),
    forClaims: list(r.for_claims).filter(Number.isInteger), againstClaims: list(r.against_claims).filter(Number.isInteger),
    urgency: Object.hasOwn(URGENCY_TEXT, r.urgency_if_true) ? r.urgency_if_true : '',
    urgencyText: URGENCY_TEXT[r.urgency_if_true] || 'not stated',
    changed: r.change === 'updated' || (r.change === 'new' && Number(r.added_pass) > 0), why: str(r.why),
  }));
  const references = new Set(['for_claims', 'against_claims']); // a row pointing at more claims says the same
  const told = (c) => !Array.isArray(c.fields) || c.fields.some((f) => !references.has(f));
  const changes = list(t.changes).filter((c) => c && typeof c === 'object' && Number(c.pass) > 0 && c.row && told(c)).map((c) => ({
    pass: Number(c.pass), row: String(c.row), change: c.change === 'new' ? 'added' : 'updated', why: str(c.why),
  }));
  for (const r of rows) { // the sentence of each cell, and what it rests on
    r.forText = r.cells.for.text; r.forRests = r.cells.for.rests;
    r.againstText = r.cells.against.text; r.againstRests = r.cells.against.rests;
    delete r.cells;
  }
  return { rows, changes, note: str(t.note) };
}

/** Named points of disagreement and how each was settled. */
export function issuesVM(run) {
  return list(run?.issues).filter((i) => i && typeof i === 'object' && i.title).map((i) => {
    const status = Object.hasOwn(ISSUE_TEXT, i.status) ? i.status : 'open';
    return {
      id: String(i.id || ''), title: String(i.title), question: str(i.question), status,
      statusText: ISSUE_TEXT[status], tone: status === 'resolved' ? 'pass' : 'hold', resolution: str(i.resolution),
      positions: list(i.positions).filter((x) => x && typeof x === 'object' && x.position).map((x) => ({
        seat: String(x.seat || ''), label: ROLE_LABELS[x.seat] || String(x.seat || 'reviewer'),
        position: String(x.position), cites: list(x.cites).map(String),
      })),
    };
  });
}

/** What each reviewer changed its mind about. */
export function mindsVM(run) {
  return list(run?.minds).filter((m) => m && typeof m === 'object' && m.now).map((m) => ({
    seat: String(m.seat || ''), label: ROLE_LABELS[m.seat] || String(m.seat || 'reviewer'),
    was: str(m.was), now: String(m.now), because: str(m.because), pass: Number(m.pass || 0),
  }));
}

/** Each reviewer's memo from its own first read, and what it could not determine. */
export function memosVM(run) {
  return list(run?.memos).filter((m) => m && typeof m === 'object' && m.round === 'read' && (m.memo || list(m.could_not_determine).length)).map((m) => ({
    role: String(m.role || ''), label: ROLE_LABELS[m.role] || String(m.role || 'reviewer'),
    memo: str(m.memo), cannot: list(m.could_not_determine).map(String),
  }));
}

/** The devil's advocate's case (null when there was none). */
export function advocateVM(run) {
  const a = obj(run?.advocate);
  if (!a.case) return null;
  const verdict = { stands: 'The alternative holds up and has to be ruled out', weak: 'The alternative is weak',
    nothing_for_it: 'The records hold nothing for the alternative' }[a.verdict] || '';
  return { alternative: str(a.alternative), text: String(a.case), unexplained: list(a.unexplained).map(String),
    decider: str(a.decider), verdict };
}

/** The answer's fixed points and what the independent write-ups agreed on. */
export function answerVM(run) {
  const syn = obj(run?.synthesis);
  const a = obj(syn.agreement);
  const point = (key, label) => {
    const got = obj(a[key]);
    const values = list(got.values).filter((v) => v && typeof v === 'object').map((v) => ({
      words: str(v.words) || 'not stated', count: Number(v.count || 0) }));
    return { label, agreed: got.agreed === true, values,
      text: values.map((v) => `${v.count} said ${v.words}`).join('; ') };
  };
  const runs = Number(a.runs || 0);
  const points = runs > 1 ? [point('leading', 'The most likely explanation'), point('urgency', 'How soon to be seen')] : [];
  return {
    urgency: Object.hasOwn(URGENCY_TEXT, syn.urgency) ? syn.urgency : '',
    urgencyText: URGENCY_TEXT[syn.urgency] || '',
    urgencyTone: URGENCY_TONE[syn.urgency] || 'hold',
    seekCare: str(syn.seek_care), leading: str(obj(syn.leading).explanation),
    // a warning sign that the record check found, tied to an explanation still open, set the time
    raisedBy: str(obj(syn.urgency_raised).explanation),
    removed: Number(syn.removed_directives || 0),
    runs, summary: str(a.summary), note: str(a.note), points,
    differ: points.some((x) => !x.agreed && x.values.length > 1),
    differences: list(a.differences).filter((d) => d && typeof d === 'object' && d.topic).map((d) => ({
      topic: String(d.topic), versions: list(d.versions).map(String) })),
    drafts: list(syn.drafts).filter((d) => d && typeof d === 'object' && d.text).map((d) => ({
      n: Number(d.n || 0), text: String(d.text), urgencyText: URGENCY_TEXT[d.urgency] || 'not stated' })),
  };
}

/** Chips for what the checks found about one claim: [{text, tone, title}]. `said` puts what the check noted
 * in words (the page passes firstRead: the note is the record's words as the check copied them, so a record
 * number in it becomes the record's title and nothing in it is taken for a label). */
export function claimChecks(c, said = (note) => note) {
  const out = [];
  if (c?.red_flag) out.push({ text: 'raised as urgent', tone: 'fail', title: 'a reviewer marked this as possibly urgent, whatever was asked' });
  if (Object.hasOwn(CHECK_TEXT, c?.check)) {
    out.push({ text: CHECK_TEXT[c.check], tone: c.check === 'supported' ? 'pass' : c.check === 'partly' ? 'hold' : 'fail',
      title: c.check_note ? `checked against the record: “${said(c.check_note)}”` : 'checked against the record text' });
  }
  if (c?.quote_check === 'not_found') {
    out.push({ text: 'its quoted words are not in the record', tone: 'fail', title: 'the words this reviewer said it copied were not found in the record it cites' });
  }
  if (Object.hasOwn(POSITION_TEXT, c?.position) && Number.isInteger(c?.to)) {
    out.push({ text: `${POSITION_TEXT[c.position]} another reviewer`, tone: c.position === 'disagree' ? 'fail' : '', title: 'a response to another reviewer\'s claim' });
  }
  return out;
}

export function roundTone(status) {
  return { done: 'pass', running: 'run', skipped: 'hold', waiting: 'hold', not_reached: 'hold', failed: 'fail' }[status] || 'hold';
}

/** What a round's badge says. Once a run has failed nothing is "running" or
 * "waiting" any more (ERRATA E17): the round under way stopped, the rest were
 * never reached — also for runs stored before the engine recorded that itself. */
export function roundStatus(status, runStatus) {
  let s = String(status || 'waiting');
  if (runStatus === 'failed') {
    if (s === 'running') s = 'failed';
    else if (s === 'waiting') s = 'not_reached';
  }
  const text = { done: 'done', running: 'running', waiting: 'waiting', skipped: 'skipped',
    not_reached: 'not reached', failed: 'stopped' }[s] || s.replace(/_/g, ' ');
  return { status: s, text, tone: roundTone(s) };
}

/* ---------------- plain words for failures (ERRATA E17) ---------------- */

const RUN_ERRORS = {
  referee_unavailable: 'The referee could not be reached, so no final answer was written.',
  referee_timeout: 'The referee took too long to answer, so no final answer was written.',
  referee_truncated: 'The referee\'s answer was cut off before it finished, so no final answer was written.',
  referee_invalid_output: 'The referee\'s answer could not be read, so no final answer was written.',
  referee_empty_output: 'The referee returned an empty answer, so no final answer was written.',
  no_evidence: 'No reviewer produced a claim that cites your records, so there was nothing to answer from.',
  consent_revoked: 'A consent this review needs was turned off while it was running, so it stopped.',
  resource_budget: 'This review used up its budget before it could finish.',
  worker_failed: 'The review stopped unexpectedly before it could finish.',
  records_gone: 'An entry you chose was changed or deleted before the review started, so it did not run. Choose the entries again and start a new review.',
};

const NOT_ENOUGH = 'not enough reviewers answered'; // engine: more than half the first round failed
const NOT_READABLE = 'record contents could not be read'; // engine: no chosen record yielded content

/* Why a record was read by its title only (run.content.title_only[].reason). */
const TITLE_ONLY_WHY = {
  lane_error: 'BALM hit a problem opening it',
  no_export: 'this kind of record cannot be opened for a review yet',
  no_match: 'nothing is stored behind this entry any more',
  empty: 'nothing readable is stored in it',
  not_reviewed: 'it is an AI image read that has not been reviewed, so it was not used',
  ai_output: 'it is an earlier AI review or answer, not a record, so it was not used',
  not_a_record: 'it is a filing or account entry, not a record: there is nothing in it to read',
  not_read: 'it is a stored document that has not been read yet: open it in Records and press Read',
  being_read: 'it is a stored document that was still being read when this review started',
  no_text: 'it is a stored document in which no text was found',
  could_not_read: 'it is a stored document that could not be read',
  no_report: 'it is an imaging study with no report, note or reviewed AI read stored with it',
};

/** How long a review takes (ERRATA E26: 25 to 37 minutes measured), said before
 * the person presses start and for as long as the review is running. */
export const HOW_LONG = {
  before: 'A review reads the records you pick in full and works through several rounds, so it takes about 20 to 45 minutes. You can leave this page and come back; it carries on.',
  running: 'A review takes about 20 to 45 minutes in all. You can leave this page and come back; it carries on.',
};

/* ---------------- no plumbing on the page ---------------- */

/** What kind of record an entry is, in a word (never the lane's code or the entry's kind code). */
export const CARD_LABELS = { imaging: 'Imaging', labs: 'Lab results', records: 'Records', visit: 'Visit', meds: 'Medicine',
  genomics: 'Genetics', interview: 'Interview', careteam: 'Care team', watch: 'Reminder', trials: 'Trial', library: 'Library' };
export function cardLabel(card) {
  if (Object.hasOwn(CARD_LABELS, card)) return CARD_LABELS[card];
  const word = String(card || 'record').replace(/[_-]+/g, ' ').trim();
  return word ? word[0].toUpperCase() + word.slice(1) : 'Record';
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
function plainDate(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ''));
  return m && MONTHS[Number(m[2]) - 1] ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : '';
}

/** The request that fetches a run's sheet: the same address as before, with the person's time zone in
 * the header every other request of the page carries. A plain link sends no zone, so the server dated
 * the sheet by the UTC day. {url, init, filename}. */
export function sheetRequest(runId, format, tz) {
  const fmt = format === 'html' ? 'html' : 'txt';
  const id = encodeURIComponent(String(runId));
  return { url: `/api/swarm/runs/${id}/export?format=${fmt}`,
    init: { method: 'GET', credentials: 'same-origin', headers: tz ? { 'X-BALM-TZ': tz } : {} },
    filename: `balm-swarm-${String(runId)}.${fmt}` };
}

/** "1 record", "3 records": a count never reads "1 records". */
export function countOf(n, one, many) {
  const v = Number.isFinite(Number(n)) ? Number(n) : 0;
  return `${v.toLocaleString('en-US')} ${v === 1 ? one : (many || `${one}s`)}`;
}

const ONE_OF = /(^|[—–:,(]\s?)1 (frames|pictures|images|results|values|records|documents|findings|files|pages|items|notes|agreements|disagreements|studies|entries)\b/g;
/** A count of one in a title another card built with the plural ("— 1 series, 1 frames"): "1 frame". Only a
 * count that opens the title or follows a dash, a colon, a comma or a bracket: words the person typed
 * ("Week 1 results") stay as they are. The server does the same for a new review (sources.one_count). */
export function oneOf(text) {
  return String(text ?? '').replace(ONE_OF, (m, lead, w) => `${lead}1 ${w === 'studies' ? 'study' : w === 'entries' ? 'entry' : w.slice(0, -1)}`);
}

/** The person's own day of a stored moment ("7 November 2026"): a UTC stamp from the evening is not
 * shown a day ahead. A bare day stays that day. `tz` is for tests; the browser's zone otherwise. */
export function localDay(value, tz) {
  const s = String(value ?? '').trim();
  if (!s) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return plainDate(s);
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return plainDate(s);
  try {
    const parts = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric', ...(tz ? { timeZone: tz } : {}) }).formatToParts(d);
    const get = (t) => (parts.find((x) => x.type === t) || {}).value;
    return `${get('day')} ${get('month')} ${get('year')}`;
  } catch { return plainDate(s); }
}

/** A stored moment as the person's own day and time ("10 November 2026, 16:03"); a bare day stays a day. */
export function localMoment(value, tz) {
  const s = String(value ?? '').trim();
  const day = localDay(s, tz);
  if (!day || /^\d{4}-\d{2}-\d{2}$/.test(s)) return day;
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return day;
  try {
    const parts = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...(tz ? { timeZone: tz } : {}) }).formatToParts(d);
    const get = (t) => (parts.find((x) => x.type === t) || {}).value;
    return `${day}, ${get('hour')}:${get('minute')}`;
  } catch { return day; }
}

const FIELD_WORDS = { quote_check: 'the check of the quoted words', not_found: 'not found', not_supported: 'not supported',
  left_open: 'left open', cannot_tell: 'cannot tell', urgency_if_true: 'how soon if true', for_claims: 'the claims for it',
  against_claims: 'the claims against it', red_flag: 'warning sign', could_not_determine: 'could not determine',
  would_change: 'what would change it', confirm_or_exclude: 'what would confirm or exclude it', very_low: 'very low' };

/* A list of claim numbers, as the reviewers write them: "claims 3, 7, and 12", "claims 46/54", "claims 49-55",
 * "claims (6,7,56)", "claim [20]", "claims i=0, i=10", "(claims 6, 17, 18)". A person cannot use the numbers;
 * each list is put in words by what it points to. The same rule as the doctor sheet (engine/sheet.py). */
const CLAIM_N = '(?:#\\s*|i\\s*=\\s*)?\\d{1,3}(?!\\d)';
const CLAIM_RANGE = `${CLAIM_N}(?:\\s*[-–]\\s*${CLAIM_N})?`;
const CLAIM_SEP = '(?:\\s*,\\s*(?:and\\s+|or\\s+)?|\\s*;\\s*|\\s*/\\s*|\\s+and\\s+|\\s*&\\s*|\\s+or\\s+)';
const CLAIM_LIST = `${CLAIM_RANGE}(?:${CLAIM_SEP}${CLAIM_RANGE})*`;
const CLAIM_WORD = 'claims?\\s*(?:nos?\\.?\\s*|numbers?\\s*|index(?:es)?\\s*|indices\\s*|ids?\\s*)?[:=]?\\s*';
const NOT_A_COUNT = '(?!\\s*(?:years?|months?|weeks?|days?|hours?|minutes?|mg|mcg|ml|mmol|kg|g|%|times|episodes|tablets?|doses?|of|out)\\b)(?![.:]\\d)'; // nor "every claim: 74 of 74 claims graded"
const CLAIM_BRACKET = new RegExp(`(\\s*)[\\(\\[]\\s*(?:see\\s+)?${CLAIM_WORD}(${CLAIM_LIST})\\s*[\\)\\]]`, 'gi');
const CLAIM_BARE = new RegExp(`(?:\\b([\\w’']+)\\s+)?\\b(${CLAIM_WORD})(?:[\\(\\[]\\s*(${CLAIM_LIST})\\s*[\\)\\]]|(?<=\\s)(${CLAIM_LIST})${NOT_A_COUNT})`, 'gi');
const BEFORE_A_COUNT = new Set('by in from of on see per with and or to as that which because since while where when added adds add citing cites cite cited using uses use via than but both is are were was'.split(' '));
const DETERMINERS = new Set('the a an this that these those its their his her my your our each every any no'.split(' '));
/* ---- the words that tell a label or a reference from the record's own words. One place: the same lists are in
 * balm/lanes/swarm/engine/sheet.py and in tests/lanes/swarm/fixtures/plain_words_cases.json ("words"), and the
 * tests of both hold the three equal.
 * A "D<number>" is a term of medicine and no row of the table (a vitamin, a vertebra, a part of the duodenum, a
 * dopamine receptor, a lymph-node dissection, a day of a cycle) when one of these stands directly before it ... */
export const MEDICAL_BEFORE = ['vitamin', 'vitamins', 'hydroxyvitamin', 'dihydroxyvitamin', 'vit', 'vit.', 'oh',
  'oh)', 'vertebra', 'vertebrae', 'vertebral', 'level', 'levels', 'dopamine', 'duodenal', 'duodenum', 'cycle', 'day',
  'days', 'at', 'fracture of', 'fractures of', 'fracture at', 'first part', 'second part', 'third part',
  'fourth part'];
/* ... or directly after it. "D2 says", "D2 and D3 disagree", "see D2" are rows. */
export const MEDICAL_AFTER = ['receptor', 'receptors', 'antagonist', 'antagonists', 'agonist', 'agonists', 'blocker',
  'blockers', 'blockade', 'gastrectomy', 'lymphadenectomy', 'dissection', 'resection', 'vertebra', 'vertebrae',
  'vertebral', 'fracture', 'fractures', 'compression', 'segment', 'segments', 'level', 'levels', 'biopsy',
  'biopsies', 'of the duodenum', 'of cycle'];
/* "claims" is also a verb: "she claims 10-15 cigarettes a day". Directly before "claim(s)", these say somebody is
 * claiming something ... */
export const PERSON_BEFORE = ['she', 'he', 'they', 'who', 'i', 'we', 'you', 'it', 'patient', 'patients', 'person',
  'pt', 'client', 'mother', 'father', 'mum', 'mom', 'dad', 'wife', 'husband', 'partner', 'son', 'daughter', 'sister',
  'brother', 'family', 'carer', 'caregiver', 'parent', 'parents', 'spouse', 'child', 'man', 'woman', 'informant',
  'relative', 'also', 'still', 'now', 'never', 'always', 'often', 'sometimes', 'further', 'then', 'only', 'again',
  'currently', 'repeatedly', 'reportedly', 'consistently'];
/* ... these, before "claim", that it is the verb in its base form ("to claim 20 cigarettes") ... */
export const VERB_MAKER_BEFORE = ['to', 'not', 'would', 'could', 'should', 'may', 'might', 'will', 'can', 'did',
  'do', 'does'];
/* ... and these that it is the noun ("by claims 3 and 7"). */
export const NOUN_BEFORE = ['by', 'in', 'from', 'of', 'on', 'per', 'with', 'via', 'after', 'before', 'under',
  'against', 'for', 'about', 'see', 'than', 'at', 'into', 'over', 'between', 'among', 'across', 'despite', 'unlike',
  'like', 'including', 'plus', 'versus', 'vs'];
/* What may follow the numbers of a reference: a linking word, or what reviewers say claims do ("claims 49-55
 * restate ..."). Any other word may be a thing being counted ("cigarettes"): then the text stays as written. */
export const SAID_OF_CLAIMS = ['that', 'which', 'are', 'were', 'is', 'was', 'do', 'does', 'did', 'have', 'has',
  'had', 'can', 'cannot', 'could', 'may', 'might', 'must', 'should', 'will', 'would', 'both', 'together', 'above',
  'below', 'confirm', 'restate', 'reaffirm', 'repeat', 'show', 'say', 'state', 'support', 'reinforce', 'strengthen',
  'weaken', 'clarify', 'argue', 'agree', 'disagree', 'contradict', 'conflict', 'establish', 'indicate', 'suggest',
  'address', 'describe', 'cite', 'rely', 'remain', 'fail', 'differ', 'overlap', 'imply', 'explain', 'settle',
  'resolve', 'raise', 'undermine', 'reflect', 'prove', 'demonstrate', 'corroborate', 'refute', 'mention', 'concern',
  'give', 'stand', 'said', 'gave', 'stood', 'relied', 'clarified', 'implied', 'overlapped'];
const anyOf = (words) => [...words].sort((a, b) => b.length - a.length)
  .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/ /g, '\\s+')).join('|');
const MEDICAL_BEFORE_RE = new RegExp(`\\b(?:${anyOf(MEDICAL_BEFORE)})(?:\\s+the)?(?:\\s+\\d+)?[\\s,(:\\-]*(?:D\\d+\\s*(?:,|and|or|to|&)\\s*)*$`, 'i'); // "at D4", "cycle 2, D8", "vitamin D2 and D3"
const MEDICAL_AFTER_RE = new RegExp(`^(?:\\s*(?:,|and|or|to|&)\\s*D\\d+)*[\\s-]+(?:${anyOf(MEDICAL_AFTER)})\\b`, 'i');
// the end, punctuation, "to for", "and gap claims (3)", or a word said of claims
const AFTER_A_REFERENCE = new RegExp(`^\\s*(?:$|[^\\sA-Za-z0-9]|to\\s+(?:for|against)\\b|(?:and|or)\\s+(?:[\\w-]+\\s+)?claims?\\b|(?:${anyOf(SAID_OF_CLAIMS)})(?:d|ed)?(?![\\w-]))`, 'i');
const PERSONS = new Set(PERSON_BEFORE); const VERB_MAKERS = new Set(VERB_MAKER_BEFORE); const NOUNS = new Set(NOUN_BEFORE);
const CARD_SOURCE = { visit: 'visit notes', labs: 'lab results', imaging: 'imaging', records: 'documents', meds: 'medicines',
  genomics: 'genetic results', interview: 'interview', careteam: 'care team entries', watch: 'reminders' };

/** The numbers of a written list ("3, 7, and 12", "49-55", "i=0, i=10"), ranges spelled out. */
export function claimIndexes(listed) {
  const out = [];
  for (const part of String(listed).split(/\s*(?:,|;|\/|&|\band\b|\bor\b)\s*/)) {
    let nums = (part.match(/\d{1,3}/g) || []).map(Number);
    if (nums.length === 2 && /\d\s*[-–]/.test(part) && nums[1] - nums[0] >= 0 && nums[1] - nums[0] <= 60) {
      nums = Array.from({ length: nums[1] - nums[0] + 1 }, (_, k) => nums[0] + k);
    }
    for (const n of nums) if (!out.includes(n)) out.push(n);
  }
  return out;
}

/** A list of claim numbers in words: "3 statements from your visit notes", "a statement from “Clinic visit”
 * (22 September 2026)". '' when none of the numbers is a claim of this review. */
export function claimWords(indexes, run, count = true, article = true) {
  const claims = Array.isArray(run?.claims) ? run.claims : [];
  const picked = [...new Set(indexes)].filter((i) => Number.isInteger(i) && i >= 0 && i < claims.length && claims[i] && typeof claims[i] === 'object').map((i) => claims[i]);
  if (!picked.length) return '';
  const byId = {};
  for (const rec of Array.isArray(run?.records) ? run.records : []) if (rec && typeof rec === 'object') byId[String(rec.id)] = rec;
  const records = []; let papers = false;
  for (const c of picked) {
    for (const cite of Array.isArray(c.cites) ? c.cites.map(String) : []) {
      const rid = cite.startsWith('record:') ? cite.slice(7) : '';
      if (rid && byId[rid] && !records.includes(rid)) records.push(rid);
      papers = papers || cite.startsWith('pmid:');
    }
  }
  const title = (rid) => {
    const when = localDay(byId[rid].occurred_at); // the person's own day, as the picker dates it
    return `“${oneOf(String(byId[rid].title || '').replace(/\s+/g, ' ').trim()).slice(0, 120) || 'an untitled record'}”${when ? ` (${when})` : ''}`;
  };
  let where = papers ? 'published papers' : '';
  if (records.length === 1 || records.length === 2) where = records.map(title).join(' and ');
  else if (records.length) {
    const kinds = [...new Set(records.map((rid) => CARD_SOURCE[byId[rid].card] || 'records'))];
    where = `your ${kinds.length === 1 ? kinds[0] : `${kinds.slice(0, -1).join(', ')} and ${kinds[kinds.length - 1]}`}`;
  }
  const n = picked.length;
  const head = n === 1 ? `${article ? 'a ' : ''}statement` : (count ? `${n} statements` : 'statements');
  return head + (where ? ` from ${where}` : '');
}

/* A list of numbers with no word before it ("(3, 7, 12)", "; 4, 6, 19", "14, 11, 9") is never taken for claims:
 * nothing in it says what the numbers are, and in a person's records they are values (2026-11-22: "ferritin
 * fell: 14, 11, 9" was shown as "3 statements from ..."). It stays as written, also at the end of a cell of the
 * table, which still ends on what the row's own claims rest on (tableCell). */
const BARE_ITEM = '#?\\d{1,3}(?!\\d)(?:\\s*[-–]\\s*#?\\d{1,3}(?!\\d))?';
const BARE_SEP = '(?:\\s*,\\s*(?:and\\s+)?|\\s*;\\s*|\\s+and\\s+|\\s*&\\s*)';
// "records 13 and 15", "the four records (13, 14, 15, 16)": this review's records by their numbers, where the
// list stands straight after the word
const RECORD_LIST = new RegExp(`\\b(records)\\s+(${BARE_ITEM}(?:${BARE_SEP}${BARE_ITEM})+)(?![\\w/%-]|[.:]\\d)`, 'gi');
const RECORD_BRACKET = new RegExp(`\\b(records\\s*)[\\(\\[]\\s*(${BARE_ITEM}(?:${BARE_SEP}${BARE_ITEM})+)\\s*[\\)\\]]`, 'gi');

function recordIndex(run) {
  const byId = {};
  for (const rec of Array.isArray(run?.records) ? run.records : []) if (rec && typeof rec === 'object') byId[String(rec.id)] = rec;
  return byId;
}

function recordTitle(rec) {
  const when = localDay(rec.occurred_at); // the person's own day, as the picker dates it
  return `“${oneOf(String(rec.title || '').replace(/\s+/g, ' ').trim()).slice(0, 120) || 'an untitled record'}”${when ? ` (${when})` : ''}`;
}

/** What a list of claims rests on, with how many come from each record: "4 statements from “Emergency visit”
 * (3 March 2026) and 2 from the AI read of “MR study uploaded” (20 September 2026)". A claim counts under the
 * first record it cites. '' when none of the numbers is a claim of this review. */
export function claimSources(indexes, run) {
  const claims = Array.isArray(run?.claims) ? run.claims : [];
  const picked = [...new Set(indexes)].filter((i) => Number.isInteger(i) && i >= 0 && i < claims.length && claims[i] && typeof claims[i] === 'object').map((i) => claims[i]);
  const byId = recordIndex(run);
  const aiReads = new Set((Array.isArray(run?.content?.reviewed_reads) ? run.content.reviewed_reads : []).filter((x) => x && typeof x === 'object').map((x) => String(x.id)));
  const counts = new Map();
  for (const c of picked) {
    const cites = Array.isArray(c.cites) ? c.cites.map(String) : [];
    const rec = cites.find((x) => x.startsWith('record:') && byId[x.slice(7)]);
    const key = rec ? rec.slice(7) : (cites.some((x) => x.startsWith('pmid:')) ? 'papers' : '');
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  const records = [...counts].filter(([k]) => k !== '' && k !== 'papers');
  let parts = records.map(([k, n]) => [(aiReads.has(k) ? 'the AI read of ' : '') + recordTitle(byId[k]), n]);
  if (records.length > 3) { // the two most drawn on by name, the others together
    const ranked = records.map((_, i) => i).sort((x, y) => records[y][1] - records[x][1] || x - y).slice(0, 2).sort((x, y) => x - y);
    const rest = records.filter((_, i) => !ranked.includes(i)).map(([, n]) => n);
    parts = [...ranked.map((i) => parts[i]), [`${rest.length} other records`, rest.reduce((x, y) => x + y, 0)]];
  }
  if (counts.get('papers')) parts.push(['published papers', counts.get('papers')]);
  if (!parts.length) return picked.length ? countOf(picked.length, 'statement') : '';
  const said = parts.map(([label, n], i) => (i === 0 ? `${countOf(n, 'statement')} from ${label}` : `${n} from ${label}`));
  return said.length === 1 ? said[0] : `${said.slice(0, -1).join(', ')} and ${said[said.length - 1]}`;
}

/* Only a list that follows the word "claim" and whose every number is a claim of this review is a list of
 * claims. `hint`: the claims a cell of the table points at (a Set, its row's own list); in such a cell a
 * bracketed "(claims 3, 7)" is taken out, since the cell ends on what its claims rest on. `gone` counts the
 * lists taken out so. The same rule as the doctor sheet (engine/sheet.py _claims_in_words). */
function claimsInWords(text, run, put, hint = null, gone = { n: 0 }) {
  const claims = Array.isArray(run?.claims) ? run.claims : [];
  const mark = (words) => { put.push(words); return `\u0000${put.length - 1}\u0000`; };
  const known = (indexes) => indexes.length > 0 && indexes.every((i) => i >= 0 && i < claims.length && claims[i] && typeof claims[i] === 'object');
  const t = text.replace(CLAIM_BRACKET, (m, lead, listed) => {
    const indexes = claimIndexes(listed);
    if (!known(indexes)) return m; // not claims of this review: left as written
    if (!hint) return `${lead}(${mark(claimWords(indexes, run))})`;
    gone.n += 1;
    return '';
  });
  return t.replace(CLAIM_BARE, (m, before, word, inBrackets, bare, at, whole) => {
    const listed = inBrackets || bare;
    const indexes = claimIndexes(listed);
    const low = (before || '').toLowerCase();
    const owned = DETERMINERS.has(low) || /(?:['’]s|s['’])$/.test(low);
    const said = word.trim().toLowerCase(); const after = whole.slice(at + m.length);
    // the noun for sure: "the claims 3, 7", "by claims 3, 7", "claims (3, 7)", "claims nos. 3, 7"
    let verb = !(owned || NOUNS.has(low) || inBrackets || (said !== 'claim' && said !== 'claims'));
    if (verb && !PERSONS.has(low)) { // "she claims", "he also claims": the verb
      if (said === 'claim') verb = VERB_MAKERS.has(low) && !AFTER_A_REFERENCE.test(after); // "to claim 20 cigarettes"; "responding to claim 20." is not
      else { // "claims 10-15 cigarettes", "claims 20 a day": a quantity
        verb = !AFTER_A_REFERENCE.test(after) || ((indexes.length === 1 || /\bor\b/.test(listed)) && /^\s+[A-Za-z]/.test(after));
      }
    }
    if (verb || !known(indexes)) return m; // when unsure, as written
    const free = !before || BEFORE_A_COUNT.has(low); // the start of a sentence, or after such a word
    let words = claimWords(indexes, run, free, !owned && free);
    if (/^[A-Z]/.test(word) && !before) words = words[0].toUpperCase() + words.slice(1);
    return (before ? `${before} ` : '') + mark(words);
  });
}

/* "records 13 and 15", "the four records (13, 14, 15, 16)": a list that stands straight after the word and whose
 * every number is a record of this review, by the records' titles and days. Any other list stays as written. */
function recordLists(text, run, mark) {
  const byId = recordIndex(run);
  const named = (m, word, listed, wrap) => {
    const nums = claimIndexes(listed);
    if (!nums.every((n) => byId[String(n)])) return m;
    const titles = [...new Set(nums)].map((n) => recordTitle(byId[String(n)]));
    return word + wrap(mark(titles.length === 1 ? titles[0] : `${titles.slice(0, -1).join(', ')} and ${titles[titles.length - 1]}`));
  };
  return text.replace(RECORD_LIST, (m, word, listed) => named(m, word, listed, (s) => ` ${s}`))
    .replace(RECORD_BRACKET, (m, word, listed) => named(m, word, listed, (s) => `(${s})`));
}

/* No space before a full stop or a comma; and where a list was taken out, no punctuation left hanging. */
function tidyText(text, gone) {
  let out = text.replace(/\s+([.,;:])/g, '$1');
  if (!gone) return out;
  out = out.replace(/\(\s*\)|\[\s*\]/g, '').replace(/\s+([.,;:])/g, '$1');
  out = out.replace(/[;:,]+(?=\s*(?:[.;]|$))/g, '').replace(/\.\s+\.(?!\.)/g, '.');
  return out.replace(/\s{2,}/g, ' ').trim();
}

/** A "for" or "against" cell of the table of explanations: {text, rests}. `text` is its sentence with no list
 * of numbers in it; `rests` says what its claims rest on, '' when the row lists none for that side or the
 * sentence already names every record they come from. */
export function tableCell(row, side, run) {
  const listed = (Array.isArray(row?.[`${side}_claims`]) ? row[`${side}_claims`] : []).filter(Number.isInteger);
  const text = plainText(row?.[side], run, listed);
  const rests = claimSources(listed, run);
  if (!rests) return { text, rests: '' };
  const claims = Array.isArray(run?.claims) ? run.claims : [];
  const cited = new Set();
  for (const i of listed) for (const c of (claims[i] && Array.isArray(claims[i].cites) ? claims[i].cites : [])) if (String(c).startsWith('record:')) cited.add(String(c).slice(7));
  const byId = recordIndex(run);
  const titles = [...cited].filter((rid) => byId[rid]).map((rid) => oneOf(String(byId[rid].title || '').replace(/\s+/g, ' ').trim()).slice(0, 100));
  if (/statement/.test(text) || (titles.length && titles.every((t) => t && text.includes(t)))) return { text, rests: '' };
  return { text, rests };
}

/* A label stands on its own. It is never followed by a number or "=" ("D50.9", "D3 2000 IU", "Q1 2027", "Q3 of
 * 2026", "I2 = 45%") and never joined to what stands beside it ("D4/5", "D4-D6", "D1/D2 biopsies", "Q1–Q3"). */
const JOINED = '(?<![A-Za-z0-9][\\-/–])';
const NOT_A_LABEL = '(?!\\.\\d|[\\-/–][A-Za-z0-9]|\\s*=|\\s+(?:of\\s+)?\\d)';
const ROW_ID = new RegExp(`${JOINED}\\bD\\d+\\b${NOT_A_LABEL}`, 'g');
const ISSUE_ID = new RegExp(`${JOINED}\\b(issue\\s+)?(I\\d+)\\b${NOT_A_LABEL}`, 'g');
const QUESTION_ID = new RegExp(`${JOINED}\\b(question\\s+)?(Q\\d+)\\b${NOT_A_LABEL}`, 'g');
/* I10 to I16 are also the codes for high blood pressure and Q10 is a supplement: on their own they stay as
 * written; "issue I10" and "question Q10" say what they are. */
const NEEDS_ITS_WORD = new Set(['I10', 'I11', 'I12', 'I13', 'I14', 'I15', 'I16', 'Q10']);
const LABEL_LIKE = /\b[DIQ]\d+/gi;
/* Words in quotation marks are somebody's own words (a record, a title): they stay as written. */
const QUOTED = /"[^"]{1,400}"|“[^”]{1,400}”|(?<![\w'’])['‘](?=\S)[\s\S]{0,400}?(?<=\S)['’](?!\w)/g;

/* Every text of a review that was written with no table, issue, question or numbered claim in view, or copied
 * from a record: the person's question, the titles, each claim's quoted words and what the check copied, each
 * first read. */
function firstHand(run) {
  const out = [str(run?.question)];
  for (const key of ['records', 'unused_records', 'lit_hits']) {
    for (const row of list(run?.[key])) if (row && typeof row === 'object') out.push(String(row.title ?? ''));
  }
  for (const c of list(run?.claims)) {
    if (!c || typeof c !== 'object') continue;
    out.push(String(c.quote ?? ''), String(c.check_note ?? ''));
    if ((c.round || 'read') === 'read') out.push(String(c.text ?? ''));
  }
  for (const m of list(run?.memos)) {
    if (!m || typeof m !== 'object' || (m.round || 'read') !== 'read') continue;
    out.push(String(m.memo ?? ''), ...list(m.could_not_determine).map(String));
  }
  return out;
}

/** What a label can name in THIS review: {rows: Map(row id -> its number in the table), ids: Set(the ids of its
 * issues and of the questions between its reviewers)}. An id that the review's own records also use ("vitamin
 * D3" in a title, the code "I10" in a quoted line) is left out: there the two cannot be told apart, and the text
 * stays as written. The same rule as the doctor sheet (engine/sheet.py known_labels()). */
export function knownLabels(run) {
  const used = new Set();
  for (const piece of firstHand(run)) for (const m of piece.match(LABEL_LIKE) || []) used.add(m.toUpperCase());
  const rows = new Map();
  list(run?.differential?.rows).filter((r) => r && typeof r === 'object').forEach((r, i) => {
    if (!used.has(String(r.id))) rows.set(String(r.id), i + 1);
  });
  const ids = new Set();
  for (const row of [...list(run?.issues), ...list(run?.seat_questions?.asked)]) {
    if (row && typeof row === 'object' && !used.has(String(row.id))) ids.add(String(row.id));
  }
  return { rows, ids };
}

/** Text a reviewer wrote, with the plumbing taken out: a record number becomes the record's title and date and a
 * field name becomes words; and, with `labelsToo`, a row id becomes the explanation's number in the table, an
 * issue or question id goes, and a list of claim numbers becomes what it points to.
 *
 * `labelsToo` is for text written with the table, the issues, the questions and the numbered claims in view (the
 * deliberation and the answer). It is false for what was written before they existed (a first read, the
 * planner's note) and for the name of an explanation: nothing there can be a label, so "D3" there is the
 * record's own word. Even where labels can stand, one is rewritten only when it names a row, issue or question
 * of this review that the records do not also use (knownLabels), and never inside quotation marks. The person's
 * question, a record's title and a quotation are never passed through here. The same rule as the doctor sheet
 * (engine/sheet.py plain()). */
export function plainText(text, run, hint = null, labelsToo = true) {
  let out = String(text ?? '');
  if (!/record|[DIQ]\d|claim|_/i.test(out)) return out;
  const put = [];
  const keep = (words) => { put.push(words); return `\u0000${put.length - 1}\u0000`; };
  const names = {};
  for (const rec of Array.isArray(run?.records) ? run.records : []) {
    if (!rec || typeof rec !== 'object') continue;
    const when = localDay(rec.occurred_at); // the person's own day, as the picker dates it
    names[String(rec.id)] = keep(`the record “${oneOf(String(rec.title || '').replace(/\s+/g, ' ').trim()).slice(0, 100)}”${when ? ` of ${when}` : ''}`); // a title in a name stays as it is
  }
  const gone = { n: 0 };
  out = out.replace(QUOTED, (m) => keep(m));
  if (labelsToo) out = claimsInWords(out, run, put, Array.isArray(hint) ? new Set(hint.filter(Number.isInteger)) : null, gone);
  out = recordLists(out, run, keep);
  const ref = 'records?\\s*[:#]?\\s*\\d+';
  out = out.replace(new RegExp(`\\s*[\\(\\[]\\s*(?:see\\s+)?${ref}(?:\\s*(?:,|;|and|&)\\s*(?:${ref}|\\d+))*\\s*[\\)\\]]`, 'gi'), '');
  out = out.replace(/\brecords?\s*[:#]\s*(\d+)\b|\brecord\s+(\d+)\b/gi, (m, a, b) => names[a || b] || (a ? 'a record' : m));
  if (labelsToo && /\b[DIQ]\d/.test(out)) {
    const { rows, ids } = knownLabels(run);
    const isRow = (m, at, whole) => rows.has(m) && !MEDICAL_BEFORE_RE.test(whole.slice(0, at)) && !MEDICAL_AFTER_RE.test(whole.slice(at + m.length));
    out = out.replace(ROW_ID, (m, at, whole) => (isRow(m, at, whole) ? `explanation ${rows.get(m)}` : m));
    const isLabel = (word, id) => ids.has(id) && (Boolean(word) || !NEEDS_ITS_WORD.has(id));
    out = out.replace(ISSUE_ID, (m, word, id) => (isLabel(word, id) ? 'an issue' : m));
    out = out.replace(QUESTION_ID, (m, word, id) => (isLabel(word, id) ? 'a question' : m));
  }
  out = out.replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (m) => FIELD_WORDS[m] || m.replace(/_/g, ' '));
  out = out.replace(/\u0000(\d+)\u0000/g, (m, n) => put[Number(n)]);
  return tidyText(out, gone.n > 0);
}

/** plainText for text written before the review had a table, issues, questions or numbered claims (a first
 * read, the planner's note), and for the name of an explanation: records are named and field names put in
 * words; no label is looked for. */
export function firstRead(text, run) {
  return plainText(text, run, null, false);
}

/** A claim as the page shows it. A claim of the first read was written with nothing but the records in view, so
 * it is not searched for labels; a claim of a later round (a response, the advocate's, the skeptic's) is. */
export function claimText(claim, run) {
  return plainText(claim?.text, run, null, (claim?.round || 'read') !== 'read');
}

/** "This review took about 20 minutes and made 54 reviewer calls." ('' while it runs or when not recorded). */
export function totalsText(run) {
  const p = run?.progress;
  if (!p || typeof p !== 'object' || run?.status === 'running') return '';
  if (!Number.isInteger(p.calls) || !(Number(p.seconds) > 0)) return '';
  const minutes = Math.max(1, Math.round(Number(p.seconds) / 60));
  return `This review took about ${minutes} minute${minutes === 1 ? '' : 's'} and made ${p.calls} reviewer call${p.calls === 1 ? '' : 's'}.`;
}

/* An entry the picker does not offer yet, and what would make it reviewable: [why, what to do]. */
const UNREAD_WORDS = {
  not_read: ['Not read yet', 'open it in Records and press Read'],
  being_read: ['Being read', 'try again in a minute'],
  no_text: ['No text was found in it', 'if it is a scan or a photo, read it again in Records with its pictures'],
  could_not_read: ['It could not be read', 'store it again as a PDF, a picture or plain text'],
  not_reviewed: ['Its AI image read has not been reviewed', 'review the read in Imaging, or add the report there as a note'],
  no_report: ['No report or note is stored with it', 'add the report text as a note in Imaging'],
};

/* What to do about an entry that is offered although nothing in it was read (its `note`). */
const NOTE_TODO = {
  no_report: 'add the radiologist\'s report as a note in Imaging to have it read',
  not_reviewed: 'review its AI read in Imaging, or add the radiologist\'s report there as a note, to have it read',
  no_text: 'if it is a scan or a photo, read it again in Records with its pictures',
  could_not_read: 'store it again in Records as a PDF, a picture or plain text',
  not_read: 'open it in Records and press Read',
  being_read: 'try again in a minute',
};
/** The note on an offered entry: what is known of it and what to do ('' for an entry that was read). */
export function noteText(note) {
  return Object.hasOwn(EXISTS_TEXT, note) ? `${EXISTS_TEXT[note]}: ${NOTE_TODO[note]}` : '';
}

/* The groups of entries the picker does not offer: [one, many, what to do about many, about one]. */
const GROUP_WORDS = {
  not_read: ['Document not read yet', 'Documents not read yet', 'open them in Records and press Read to include them',
    'open it in Records and press Read to include it'],
  being_read: ['Document still being read', 'Documents still being read', 'try again in a minute'],
  not_reviewed: ['AI image read you have not reviewed', 'AI image reads you have not reviewed', 'review them in Imaging to include them',
    'review it in Imaging to include it'],
  no_report: ['Imaging entry with no report or note', 'Imaging entries with no report or note', 'add the report text as a note in Imaging to include them',
    'add the report text as a note in Imaging to include it'],
  no_text: ['Document with no text found in it', 'Documents with no text found in them', 'if they are scans or photos, read them again in Records with their pictures',
    'if it is a scan or a photo, read it again in Records with its pictures'],
  could_not_read: ['Document that could not be read', 'Documents that could not be read', 'store them again as a PDF, a picture or plain text',
    'store it again as a PDF, a picture or plain text'],
  empty: ['Entry with nothing in it to read', 'Entries with nothing in them to read', 'they hold no text or values yet; fill them in on their own page to include them',
    'it holds no text or values yet; fill it in on its own page to include it'],
  lane_error: ['Entry BALM could not open just now', 'Entries BALM could not open just now', 'try again later'],
  no_export: ['Entry of a kind a review cannot open', 'Entries of a kind a review cannot open', 'nothing to do'],
  no_match: ['Entry with nothing stored behind it', 'Entries with nothing stored behind them',
    'the item was deleted or replaced, or the entry only notes that something was done; nothing to do'],
  ai_output: ['Earlier AI review or answer', 'Earlier AI reviews and answers', 'a review reads records, not earlier AI drafts'],
  not_a_record: ['Not a record', 'Not records', 'account and case activity; nothing to do'],
};

/* The groups the person can do something about (the others say "nothing to do"). */
const CAN_ACT = new Set(['not_read', 'being_read', 'not_reviewed', 'no_report', 'no_text', 'could_not_read', 'empty', 'lane_error']);

/** What the picker does not offer, grouped by why: {total, actionable, summary, groups: [{reason, count,
 * heading, todo, entries: [{id, title, when}], more}]}. Every entry is in a group: none disappears without
 * a word. The summary is the one line shown while the list is closed. */
export function notOfferedVM(groups, total) {
  const out = (Array.isArray(groups) ? groups : [])
    .filter((g) => g && typeof g === 'object' && Number.isInteger(g.count) && g.count > 0)
    .map((g) => {
      const [one, many, todoMany, todoOne] = GROUP_WORDS[g.reason] || ['Entry that is not offered', 'Entries that are not offered', 'nothing to do'];
      const todo = g.count === 1 ? (todoOne || todoMany) : todoMany;
      const entries = (Array.isArray(g.entries) ? g.entries : []).filter((e) => e && typeof e === 'object')
        .map((e) => ({ id: String(e.id), title: oneOf(String(e.title || '').trim()) || 'An untitled entry', when: localDay(e.occurred_at) }));
      return { reason: Object.hasOwn(GROUP_WORDS, g.reason) ? g.reason : 'other', count: g.count,
        heading: `${g.count === 1 ? one : many} (${g.count})`, todo, entries, more: Math.max(0, g.count - entries.length) };
    });
  const n = out.reduce((a, g) => a + g.count, 0) || (Number.isInteger(total) ? total : 0);
  const actionable = out.reduce((a, g) => a + (CAN_ACT.has(g.reason) ? g.count : 0), 0);
  const can = actionable ? `; you can do something about ${actionable === n ? (n === 1 ? 'it' : 'all of them') : `${actionable} of them`}` : '';
  return { total: n, actionable, summary: n ? `${countOf(n, 'other entry is', 'other entries are')} not offered${can}` : '', groups: out };
}

/** Entries that could be reviewed once something is done: [{id, title, kind, why, todo, text}]. */
export function unreadVM(events) {
  return (Array.isArray(events) ? events : [])
    .filter((e) => e && typeof e === 'object' && Object.hasOwn(UNREAD_WORDS, e.reason))
    .map((e) => {
      const [why, todo] = UNREAD_WORDS[e.reason];
      const title = String(e.title || '').trim() || 'An untitled entry';
      return { id: String(e.id), title, kind: cardLabel(e.card), why, todo, text: `${why}: ${todo}.` };
    });
}

/** What the compose page says when nothing can be reviewed yet. */
export const NOTHING_TO_REVIEW = {
  title: 'Nothing to review yet',
  text: 'A review reads your records: documents, lab reports, visit notes, scans, medicines. Add one in Records, then come back here.',
  button: 'Go to Records',
  nav: '/app/records',
};

/* An entry that exists though nothing in it was read (run.content.exists_only[].reason, and the note of a
 * picker entry): a study that was done with no reading on file, a stored document that was not read. */
export const EXISTS_TEXT = {
  no_report: 'done, but no reading on file', not_reviewed: 'done, but no reading on file',
  not_read: 'stored, but not read yet', being_read: 'stored, and still being read',
  no_text: 'stored, but no text was found in it', could_not_read: 'stored, but it could not be read',
};

/** Entries the reviewers did not read: [{id, title, card, reason, why, exists}]. First the ones that
 * exist with no reading (`exists`), then the ones read by title only. The run stores a reason code
 * per record, never an error's own text. */
export function titleOnlyVM(run) {
  const known = (Array.isArray(run?.content?.exists_only) ? run.content.exists_only : [])
    .filter((r) => r && typeof r === 'object' && Object.hasOwn(EXISTS_TEXT, r.reason)).map((r) => ({ ...r, exists: true }));
  const rows = known.concat(Array.isArray(run?.content?.title_only) ? run.content.title_only : []);
  const byId = {};
  for (const rec of Array.isArray(run?.records) ? run.records : []) {
    if (rec && typeof rec === 'object') byId[String(rec.id)] = rec;
  }
  return rows.filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null).map((r) => {
    const rec = byId[String(r.id)] || {};
    if (r.exists) {
      return { id: String(r.id), title: oneOf(rec.title) || 'An untitled entry', card: String(rec.card || ''),
        reason: r.reason, why: EXISTS_TEXT[r.reason], exists: true };
    }
    const reason = Object.hasOwn(TITLE_ONLY_WHY, r.reason) ? r.reason : 'no_match';
    return { id: String(r.id), title: oneOf(rec.title) || 'An untitled entry', card: String(rec.card || ''),
      reason, why: TITLE_ONLY_WHY[reason] };
  });
}

/** "2 of 5 records could only be read by title; this answer does not rest on what is
 * inside them." ('' when every record was read, or the failure banner already says it). */
export function titleOnlyNotice(run) {
  const rows = titleOnlyVM(run);
  const n = rows.length;
  if (!n || run?.error === NOT_READABLE) return '';
  if (rows.some((r) => r.exists)) {
    // some of them exist with no reading on file: say "not read", never "could not be read by title"
    const all = Number.isInteger(run?.content?.records) ? run.content.records : Math.max(n, (run?.records || []).length);
    const who = `${n} of the ${all} entr${all === 1 ? 'y' : 'ies'} you chose ${n === 1 ? 'was' : 'were'} not read`;
    if (run?.status === 'running') return `${who}; the reviewers know ${n === 1 ? 'it exists' : 'they exist'}, not what ${n === 1 ? 'it says' : 'they say'}.`;
    if (run?.status === 'failed' || !run?.synthesis) return `${who}.`;
    return `${who}; this answer does not rest on what ${n === 1 ? 'it shows' : 'they show'}.`;
  }
  const stored = run?.content?.records;
  const total = Number.isInteger(stored) && stored >= n ? stored : Math.max(n, (run?.records || []).length);
  const who = n >= total
    ? (total === 1 ? 'The record you chose could only be read by its title' : `None of the ${total} records you chose could be read beyond its title`)
    : `${n} of ${total} records could only be read by title`;
  if (run?.status === 'running') return `${who}; the reviewers cannot see what is inside ${n === 1 ? 'it' : 'them'}.`;
  if (run?.status === 'failed' || !run?.synthesis) return `${who}.`;
  return `${who}; this answer does not rest on what is inside ${n === 1 ? 'it' : 'them'}.`;
}

/** Records that were too long to read to their end (run.content.cut, absent when
 * every record was read whole): [{id, title, card, read, of, words}]. */
export function readInPartVM(run) {
  const rows = Array.isArray(run?.content?.cut) ? run.content.cut : [];
  const byId = {};
  for (const rec of Array.isArray(run?.records) ? run.records : []) {
    if (rec && typeof rec === 'object') byId[String(rec.id)] = rec;
  }
  return rows
    .filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null
      && Number.isInteger(r.read) && Number.isInteger(r.of) && r.read >= 0 && r.of > r.read)
    .map((r) => {
      const rec = byId[String(r.id)] || {};
      return { id: String(r.id), title: oneOf(rec.title) || 'An untitled entry', card: String(rec.card || ''),
        read: r.read, of: r.of,
        words: `the first ${r.read.toLocaleString('en-US')} of its ${r.of.toLocaleString('en-US')} characters were read` };
    });
}

/** "1 record was too long to read to its end; ..." ('' when every record was read whole). */
export function readInPartNotice(run) {
  const n = readInPartVM(run).length;
  if (!n) return '';
  const who = n === 1 ? '1 record was too long to read to its end' : `${n} records were too long to read to their end`;
  if (run?.status === 'running') return `${who}; the reviewers are reading the first part of ${n === 1 ? 'it' : 'each'}.`;
  if (run?.status === 'failed' || !run?.synthesis) return `${who}.`;
  return `${who}; this answer rests on the part that was read, and what the rest says is not known.`;
}

/* ---------------- questions, the comparison, the fingerprint, unused records (E26) ---------------- */

const QUESTION_WORDS = { answered: 'answered', cannot_tell: 'answered: the records cannot tell',
  left_open: 'not answered', open: 'waiting for an answer' };
const DROP_WORDS = { unknown_seat: 'named a reviewer that does not exist', not_answering: 'named a reviewer that was not taking part',
  self: 'were put by a reviewer to itself', over_limit: 'were over the limit of two a turn',
  repeat: 'repeated a question already asked', no_round: 'came when no round was left to answer them' };

/** Questions one reviewer put to another: {rows: [{id, from, to, question, status, statusText, tone, answer}], dropped: [str]}. */
export function questionsVM(run) {
  const ledger = run?.seat_questions && typeof run.seat_questions === 'object' ? run.seat_questions : {};
  const rows = (Array.isArray(ledger.asked) ? ledger.asked : [])
    .filter((q) => q && typeof q === 'object' && typeof q.question === 'string' && q.question)
    .map((q) => {
      const status = Object.hasOwn(QUESTION_WORDS, q.status) ? q.status : 'open';
      return { id: String(q.id || ''), from: ROLE_LABELS[q.from] || String(q.from || ''), to: ROLE_LABELS[q.to] || String(q.to || ''),
        question: q.question, status, statusText: QUESTION_WORDS[status],
        tone: status === 'answered' || status === 'cannot_tell' ? 'pass' : 'hold',
        answer: Number.isInteger(q.answer) ? q.answer : null };
    });
  const dropped = [];
  const counts = ledger.dropped && typeof ledger.dropped === 'object' ? ledger.dropped : {};
  for (const [reason, n] of Object.entries(counts)) {
    if (Number.isInteger(n) && n > 0 && Object.hasOwn(DROP_WORDS, reason)) {
      dropped.push(`${n} question${n === 1 ? '' : 's'} ${DROP_WORDS[reason]} and ${n === 1 ? 'was' : 'were'} not put to anyone.`);
    }
  }
  return { rows, dropped };
}

/** The comparison of the explanations two at a time: what each won, never a score.
 * {status, reason, rows: [{id, explanation, words, rank}], lines: [str], contested} or null. */
export function comparisonVM(run) {
  const t = run?.tournament;
  if (!t || typeof t !== 'object' || typeof t.status !== 'string') return null;
  if (t.status !== 'done') return { status: t.status, reason: String(t.reason || 'No comparison gave a usable verdict.'), rows: [], lines: [], contested: false };
  const rows = (Array.isArray(t.rows) ? t.rows : []).filter((r) => r && typeof r === 'object').map((r) => {
    const won = Number.isInteger(r.won) ? r.won : 0; const of = Number.isInteger(r.of) ? r.of : 0;
    const tied = Number.isInteger(r.tied) && r.tied > 0 ? `, ${r.tied} tied` : '';
    return { id: String(r.id || ''), explanation: String(r.explanation || r.id || ''),
      words: of ? `won ${won} of ${countOf(of, 'comparison')}${tied}` : 'no comparison gave a verdict', rank: Number.isInteger(r.rank) ? r.rank : null };
  });
  const n = (v) => (Number.isInteger(v) ? v : 0);
  const lines = [
    `Every pair was judged twice, in both orders, by ${t.same_model ? 'the same model that wrote the table (no other was available)' : 'a different model from the one that wrote the table'}.`,
    `${n(t.order_dependent)} of ${countOf(n(t.pairs), 'pair')} changed with the order they were shown in and count as ties; ${n(t.no_verdict)} of ${countOf(n(t.comparisons), 'comparison')} gave no verdict.`,
  ];
  if (t.contested) {
    lines.push(`The comparison did not single out one explanation: ${t.agrees === false ? 'its top row is not the one the table leads with' : 'its top two rows are within one win of each other'}. The answer gives both.`);
  } else if (t.agrees === true) lines.push('Its top row is the one the table leads with.');
  if (typeof t.note === 'string' && t.note) lines.push(t.note);
  return { status: 'done', reason: '', rows, lines, contested: t.contested === true };
}

/** One audit line about what the reviewers read ('' when the run recorded none). */
export function readingText(run) {
  const subsets = Array.isArray(run?.reading?.subsets) ? run.reading.subsets.filter((x) => x && typeof x === 'object') : [];
  if (!subsets.length) return '';
  const one = (x) => `${Number.isInteger(x.records) ? x.records : 0} record${x.records === 1 ? '' : 's'}, ${(Number.isInteger(x.chars) ? x.chars : 0).toLocaleString('en-US')} characters, fingerprint ${String(x.sha256 || '').slice(0, 12)}`;
  if (subsets.length === 1) return `Every reviewer read the same record text (${one(subsets[0])}).`;
  return 'The reviewers did not all read the same record text (a reviewer of one kind of record reads that kind only): '
    + subsets.map((x) => `${(Array.isArray(x.seats) ? x.seats : []).map((r) => ROLE_LABELS[r] || r).join(', ')} read ${one(x)}`).join('; ') + '.';
}

/** Records no kept claim cites: {rows: [{id, title, titleOnly}], sweep: str}. */
export function unusedVM(run) {
  const rows = (Array.isArray(run?.unused_records) ? run.unused_records : [])
    .filter((u) => u && typeof u === 'object' && u.id !== undefined && u.id !== null)
    .map((u) => ({ id: String(u.id), title: oneOf(u.title) || 'An untitled entry', titleOnly: u.content !== true }));
  const sw = run?.sweep;
  const sweep = rows.length && sw && typeof sw === 'object' && sw.read === true
    ? `One reviewer read ${Array.isArray(sw.records) ? sw.records.length : 0} of them again against the table: ${Number.isInteger(sw.claims) ? sw.claims : 0} claim${sw.claims === 1 ? '' : 's'} came of it.${typeof sw.note === 'string' && sw.note ? ` ${sw.note}` : ''}`
    : '';
  return { rows, sweep };
}

/** {seated, failed, answered} from the run (E17 counts, else the roster's stages). */
export function seatCounts(run) {
  const roster = Array.isArray(run?.roster) ? run.roster.filter((e) => e && typeof e === 'object') : [];
  const num = (v, fallback) => (Number.isInteger(v) && v >= 0 ? v : fallback);
  const seated = num(run?.seats_seated, roster.length);
  const failed = Math.min(seated, num(run?.seats_failed, roster.filter((e) => e.stage === 'failed').length));
  return { seated, failed, answered: seated - failed };
}

/** "2 of 7 reviewers could not answer; this answer rests on the other 5." ('' when all answered). */
export function seatNotice(run) {
  const { seated, failed, answered } = seatCounts(run);
  if (!failed || !seated) return '';
  if (run?.error === NOT_ENOUGH) return ''; // the run's own error already says it, with the counts
  const who = `${failed} of ${seated} reviewer${seated === 1 ? '' : 's'} could not answer`;
  if (run?.status === 'running') return `${who} so far.`;
  if (run?.status === 'failed' || !run?.synthesis) return `${who}.`;
  return `${who}; this answer rests on the other ${answered}.`;
}

/** The run's stored error as a sentence a person can read; never a raw code. */
export function runErrorText(run) {
  const raw = String(run?.error || '').trim();
  if (!raw) return '';
  if (raw === NOT_ENOUGH) {
    const { seated, failed } = seatCounts(run);
    return failed && seated
      ? `Not enough reviewers answered: ${failed} of ${seated} could not answer, so no answer is shown.`
      : 'Not enough reviewers answered, so no answer is shown.';
  }
  if (raw === NOT_READABLE) return 'BALM could not read the contents of the records you chose, so no answer is shown.';
  if (RUN_ERRORS[raw]) return RUN_ERRORS[raw];
  if (/^every reviewer agent failed/.test(raw)) {
    return 'None of the reviewers could answer. The AI service may be busy or unavailable.';
  }
  return 'The review stopped because of an unexpected problem.';
}

/** A seat's stored error in plain words. New runs store a sentence already;
 * older ones stored an exception class name ("AIUnavailable", "respond: AITimeout"). */
export function seatErrorText(error) {
  const raw = String(error || '').trim();
  if (!raw) return '';
  if (RUN_ERRORS[raw]) return RUN_ERRORS[raw];
  const second = /^respond:\s*/.test(raw);
  const body = raw.replace(/^respond:\s*/, '');
  let text = body;
  if (/^[A-Za-z_]+$/.test(body)) { // one bare token: a class name or a code, never a sentence
    if (/Timeout/i.test(body)) text = 'The model took too long to answer.';
    else if (/Truncated/i.test(body)) text = 'The model\'s answer was cut off before it finished.';
    else if (/AIUnavailable|EgressRefused|DeploymentRefused/.test(body)) text = 'The AI service did not give a usable answer.';
    else text = 'This reviewer stopped on an unexpected problem.';
  }
  return second ? `Second round: ${text}` : text;
}

/** Why the planner did not choose the team, in plain words. */
export function planErrorText(error) {
  const raw = String(error || '').trim();
  if (!raw) return '';
  let why = 'the planner did not give a usable answer';
  if (/^planner_unavailable/.test(raw)) {
    if (/Timeout/i.test(raw)) why = 'the planner took too long to answer';
    else if (/Truncated/i.test(raw)) why = 'the planner\'s answer was cut off';
    else why = 'the planner could not be reached';
  } else if (raw === 'planner_invalid_output') why = 'the planner\'s answer could not be read';
  else if (raw === 'planner_no_reader') why = 'the planner\'s team had nobody to read the records';
  else if (raw === 'planner_too_few') why = 'the planner\'s team was too small';
  return `Every eligible reviewer sat because ${why}.`;
}

/** Empty evidence board: say what is true for the run's state (E17). The
 * citation guard is only blamed when it actually dropped something. */
export function boardEmpty(run) {
  const status = run?.status;
  const d = run?.dropped || {};
  const droppedN = Number(d.uncited || 0) + Number(d.foreign || 0);
  if (status === 'running') {
    const read = (Array.isArray(run?.rounds) ? run.rounds : []).find((r) => r && r.id === 'read');
    return !read || read.status !== 'done'
      ? { title: 'Reviewers are still reading', body: 'Claims appear here as each reviewer finishes its first read.' }
      : { title: 'No cited claims yet', body: 'The first round has finished; nothing has been kept so far.' };
  }
  if (droppedN > 0) {
    return { title: 'No cited claims',
      body: `The citation guard dropped ${droppedN} claim${droppedN === 1 ? '' : 's'} that cited nothing or cited records outside this run.` };
  }
  if (status === 'failed') return { title: 'No cited claims', body: 'The review stopped before any reviewer produced a cited claim.' };
  return { title: 'No cited claims', body: 'No reviewer made a claim that cites your records.' };
}

export const QUESTION_MIN = 8;
export const QUESTION_MAX = 1000;
export const MAX_RECORDS = 20;
export const POLL_MS = 1500;

/* ---------------- pure helpers (tested in tests/js/swarm) ---------------- */

export function validateCompose(question, selectedIds) {
  const q = String(question ?? '').trim();
  const ids = Array.isArray(selectedIds) ? selectedIds : [];
  if (q.length < QUESTION_MIN) {
    return { ok: false, reason: `Type at least ${QUESTION_MIN} characters.` };
  }
  if (q.length > QUESTION_MAX) {
    return { ok: false, reason: `Keep the question under ${QUESTION_MAX} characters.` };
  }
  if (!ids.length) return { ok: false, reason: 'Pick at least one record from your timeline.' };
  if (ids.length > MAX_RECORDS) {
    return { ok: false, reason: `At most ${MAX_RECORDS} records per run.` };
  }
  return { ok: true, question: q, records: ids.map(String) };
}

/* ---- opt-in Cortex source suggestions for the picker (consumers, W12) ----
 * The person asks; the server answers with Cortex's ranking matched against
 * what the picker itself offers. The page re-guards it: only ids the picker
 * offers, never AI-draft sources, and nothing is ever selected by this — the
 * person presses Add on each row they want. */
export const CORTEX_CARDS = ['visit', 'records', 'labs', 'meds', 'imaging', 'case', 'swarm'];
export const SUGGEST_MAX = 8;

export function suggestVM(payload, offeredIds) {
  const offered = offeredIds instanceof Set
    ? offeredIds
    : new Set((Array.isArray(offeredIds) ? offeredIds : []).map(String));
  const out = [];
  const seen = new Set();
  const sources = payload && Array.isArray(payload.suggestions) ? payload.suggestions
    : (payload && Array.isArray(payload.sources) ? payload.sources : []);
  for (const s of sources) {
    if (!s || typeof s !== 'object' || s.ai) continue; // never an earlier AI draft
    const id = String(s.id ?? '');
    if (!id || !offered.has(id) || seen.has(id)) continue; // only what the picker itself offers, once each
    seen.add(id);
    out.push({
      id,
      ref: typeof s.ref === 'string' ? s.ref.slice(0, 140) : '', // card:type:id provenance the server matched on
      title: String(s.title || '(untitled)').slice(0, 160),
      card: String(s.card || '').slice(0, 40),
      when: String(s.occurred_at || s.date || '').slice(0, 10),
      why: String(s.why || s.excerpt || '').slice(0, 400),
    });
    if (out.length >= SUGGEST_MAX) break;
  }
  return out;
}

export function statusBadge(status) {
  const map = {
    running: { text: 'running', tone: 'run' },
    held: { text: 'held — review before release', tone: 'hold' },
    released: { text: 'released', tone: 'pass' },
    discarded: { text: 'discarded', tone: 'fail' },
    failed: { text: 'failed', tone: 'fail' },
  };
  return map[status] || { text: String(status || '—'), tone: 'hold' };
}

export function stageBadge(stage, runStatus) {
  const map = {
    queued: { text: 'waiting for a free model', tone: 'hold' },
    reading: { text: 'reading', tone: 'run' },
    responding: { text: 'responding', tone: 'run' },
    done: { text: 'done', tone: 'pass' },
    failed: { text: 'could not answer', tone: 'fail' },
    skipped_no_consent: { text: 'skipped (no literature consent)', tone: 'hold' },
  };
  // a failed run has nobody still reading or waiting for a turn (E17)
  if (runStatus === 'failed' && !['done', 'failed', 'skipped_no_consent'].includes(stage || 'waiting')) {
    return { text: 'did not get a turn', tone: 'hold' };
  }
  return map[stage] || { text: String(stage || 'waiting'), tone: 'hold' };
}

/* disagreement 0..1 -> meter width % + tone */
export function meterVM(d) {
  const v = Math.max(0, Math.min(1, Number(d) || 0));
  let tone = 'pass';
  if (v >= 0.5) tone = 'fail';
  else if (v >= 0.25) tone = 'hold';
  return { pct: Math.round(v * 100), tone, label: v.toFixed(2) };
}

export function citeChip(cite, recordsById) {
  /* record:<id> -> chip that opens the record's card; pmid:<n> -> static chip */
  if (typeof cite === 'string' && cite.startsWith('record:')) {
    const id = cite.slice('record:'.length);
    const rec = recordsById[id] || null;
    return {
      kind: 'record', id,
      label: rec ? `${rec.card} · ${oneOf(rec.title).slice(0, 40)}` : `record ${id}`,
      card: rec ? rec.card : null,
      nav: rec ? `/app/${rec.card}` : null,
    };
  }
  return { kind: 'pmid', id: String(cite), label: String(cite), card: null, nav: null };
}

export function rosterVM(entry) {
  return {
    role: String(entry?.role || ''),
    label: ROLE_LABELS[entry?.role] || String(entry?.role || 'agent'),
    stage: entry?.stage || 'waiting',
    model: entry?.model || '',
    tokensIn: Number(entry?.tokens_in || 0),
    tokensOut: Number(entry?.tokens_out || 0),
    claims: Number(entry?.claims || 0),
    dropped: Number(entry?.dropped_uncited || 0) + Number(entry?.dropped_foreign || 0),
    error: entry?.error || null,
    errorText: seatErrorText(entry?.error),
    retries: Number(entry?.retries || 0),
    reason: entry?.reason ? String(entry.reason) : '',
    engaged: Boolean(entry?.engaged),
    responded: Number(entry?.responded || 0),
    graded: Number(entry?.graded || 0),
    checked: Number(entry?.checked || 0),
    changedMind: Number(entry?.changed_mind || 0),
    pieces: Number(entry?.pieces || 0),
    calls: Number(entry?.calls || 0),
    doing: entry?.doing ? String(entry.doing) : '',
  };
}

/** Empty chairs for this run (adaptive roster, ERRATA E13): [{role, label, reason}]. */
export function sitsOutVM(run) {
  const list = Array.isArray(run?.sits_out) ? run.sits_out : [];
  return list.filter((s) => s && typeof s === 'object').map((s) => ({
    role: String(s.role || ''),
    label: ROLE_LABELS[s.role] || String(s.label || s.role || 'agent'),
    reason: String(s.reason || ''),
  }));
}

/** "Print this sheet": the sheet alone on paper. While it prints, the body carries `sw-printing`, and the
 * print rules (page.css) take off the shell's bar, rail, session line and helper button and every other
 * part of this page (bug hunt 2026-11-24: the run's head card, its rounds and its steps were printed
 * too). The class goes when printing ends, as on the Advocacy card. */
export const PRINTING = 'sw-printing';
export function printSheet(win = globalThis.window, doc = globalThis.document) {
  const body = doc && doc.body;
  if (body && body.classList) body.classList.add(PRINTING);
  const done = () => { if (body && body.classList) body.classList.remove(PRINTING); };
  if (win && typeof win.print === 'function') {
    if (typeof win.addEventListener === 'function') win.addEventListener('afterprint', done, { once: true });
    try { win.print(); } catch { done(); }
  } else {
    done();
  }
}

/* run -> printable doctor-sheet view model (mirrors engine/sheet.py):
 * claims are grouped by their own `group` key; groups metadata supplies the
 * disagreement score per group. */
export function sheetVM(run) {
  const claims = Array.isArray(run?.claims) ? run.claims : [];
  const meta = Array.isArray(run?.groups) ? run.groups : [];
  const syn = (run && run.synthesis) || {};
  const byGroup = new Map();
  for (const c of claims) {
    const gid = c.group ?? null;
    if (!byGroup.has(gid)) byGroup.set(gid, []);
    byGroup.get(gid).push({
      agent: ROLE_LABELS[c.agent] || c.agent,
      stance: c.stance, text: c.text, cites: c.cites || [],
      confidence: c.confidence,
      round: c.round || 'read', grade: c.grade || '', about: c.about ? (ROLE_LABELS[c.about] || c.about) : '',
    });
  }
  const known = meta.map((g) => g.id);
  const gids = [...byGroup.keys()].sort(
    (a, b) => (known.indexOf(a) < 0 ? 999 : known.indexOf(a))
      - (known.indexOf(b) < 0 ? 999 : known.indexOf(b)));
  return {
    question: String(run?.question || ''),
    releasedAt: String(run?.released_at || ''),
    reviewers: (run?.roster || []).map(rosterVM),
    groups: gids.map((gid) => ({
      id: gid,
      disagreement: (meta.find((m) => m.id === gid) || {}).disagreement ?? null,
      claims: byGroup.get(gid),
    })),
    claimsCount: claims.length,
    dropped: run?.dropped || { uncited: 0, foreign: 0, foreign_cites: 0 },
    synthesis: {
      text: String(syn.text || ''),
      points: syn.points || [],
      questions: syn.questions || [],
      gaps: syn.gaps || [],
      model: syn.model || '',
    },
  };
}

export function canExport(status) { return status === 'released'; }
export function pollDelayMs(status) { return status === 'running' ? POLL_MS : 0; }

export function shortQuestion(q, n = 70) {
  const s = String(q || '');
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

/* ---------------- rendering ---------------- */

function badgeEl(spec) { return ui.badge(spec.text, spec.tone); }

function meterEl(d) {
  const m = meterVM(d);
  const bar = h('span', { class: 'sw-meter-bar', role: 'img',
    'aria-label': `disagreement ${m.label}` },
    h('i', { class: `sw-meter-fill ${m.tone}` }));
  bar.firstChild.style.width = `${m.pct}%`;
  return h('span', { class: 'sw-meter' }, bar, h('span', { class: 'sw-meter-num num' }, m.label));
}

function citeChipsEl(claim, recordsById, nav) {
  const wrap = h('span', { class: 'sw-cites cluster' });
  for (const cite of claim.cites || []) {
    const chip = citeChip(cite, recordsById);
    if (chip.kind === 'record' && chip.nav) {
      const b = h('button', { type: 'button', class: 'chip sw-cite',
        title: chip.label }, chip.label);
      b.addEventListener('click', () => nav(chip.nav));
      wrap.appendChild(b);
    } else {
      wrap.appendChild(h('span', { class: 'chip sw-cite-pmid', title: 'literature citation' }, chip.label));
    }
  }
  return wrap;
}

/* ---------------- module ---------------- */

const CSS_HREF = '/static/lanes/swarm/page.css';

/** Load this lane's stylesheet once (it shipped but was never linked). */
function ensureCss() {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === CSS_HREF) return;
  }
  const link = document.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_HREF);
  document.head.appendChild(link);
}

const mod = {
  dropRoom() {
    this.conference?.dispose(); this.conference=null; this.conferenceId=null;
  },
  mount(root, ctx) {
    this.stopPoll(); this.dropRoom();
    ensureCss();
    this.ctx = ctx;
    this.root = root;
    this.state = { view: 'compose', runs: [], events: [], selected: new Set(),
      run: null, filter: 'all', poll: null, heldOnly: false, confirm: null };
    this.rootClassesAdded = ['lane-swarm', 'page'].filter(token => !root.classList.contains(token));
    root.classList.add(...this.rootClassesAdded);
    this.refresh().then(() => {
      if (this.ctx !== ctx || !this.root) return;
      const open = ctx && ctx.open;
      // A notice elsewhere in the app arrives as /app/swarm#open=history:held and the shell hands it
      // over as ctx.open {type:'history', id:'held'}. It lands on this person's REAL run history,
      // filtered to the reviews waiting for their decision. Nothing runs and nothing is decided from
      // the landing: it is a browse-only reading of the list — opening a row or deciding happens by
      // the person's own hand, and the default compose/history controls stay exactly as they were.
      if (open && open.type === 'history' && open.id === 'held') {
        this.stopPoll(); this.dropRoom();
        this.state.view = 'list'; this.state.run = null; this.state.heldOnly = true;
        this.render();
        return;
      }
      // A source link elsewhere in the app arrives as #open=run:<id> and the shell hands it over as
      // ctx.open. It opens only a run that is in this person's own list; anything else does nothing.
      if (!open || open.type !== 'run' || open.id === undefined || open.id === null) return;
      const id = String(open.id);
      if (this.state.runs.some((r) => r && String(r.id) === id)) this.openRun(id);
    });
  },

  unmount() {
    this.stopPoll(); this.dropRoom();
    if (globalThis.document && document.body && document.body.classList) document.body.classList.remove(PRINTING);
    if (this.root) {
      el.clear(this.root);
      this.root.classList.remove(...this.rootClassesAdded);
    }
    this.rootClassesAdded = null;
    if (this.state) { this.state.run = null; this.state.runs = []; this.state.events = []; }
    this.root = null; this.ctx = null;
  },

  stopPoll() {
    this.pendingRun?.abort(); this.pendingRun = null;
    if (this.state && this.state.poll) { clearInterval(this.state.poll); this.state.poll = null; }
  },

  async refresh() {
    const { api } = this.ctx;
    const lease = this.state;
    try {
      const [runs, events] = await Promise.all([
        api('/api/swarm/runs'), api('/api/swarm/records') ]);
      if(!this.root || lease !== this.state) return;
      if(!Array.isArray(runs?.runs))throw Error('Review history unavailable');
      this.state.error = null;
      this.state.runs = runs.runs;
      this.state.events = events.events || [];
      this.state.unread = unreadVM(events.unread);
      this.state.notOffered = notOfferedVM(events.groups, events.not_offered);
      // a record that is no longer offered (deleted since) cannot stay selected
      const offered = new Set(this.state.events.map((ev) => String(ev.id)));
      for (const id of [...this.state.selected]) if (!offered.has(id)) this.state.selected.delete(id);
    } catch (e) {
      if(!this.root || lease !== this.state) return;
      this.state.error = e;
    }
    this.render();
  },

  async openRun(id) {
    if (!this.ctx || !/^[A-Za-z0-9_-]{1,96}$/.test(String(id))) return;
    this.stopPoll(); this.dropRoom();
    const {api} = this.ctx, lease = this.state;
    const request = this.pendingRun = new AbortController();
    lease.view = 'run'; lease.runId = id; lease.run = null;
    lease.confirm = null; // a half-made decision never follows the person into another review
    this.render();
    try {
      const current = await api(`/api/swarm/runs/${id}`,{signal:request.signal});
      if(request.signal.aborted || this.state!==lease || !this.root) return;
      if(String(current.id)!==String(id)) throw Error('Review changed');
      lease.run = current;
    } catch (e) {
      if(request.signal.aborted || this.state!==lease || !this.root) return;
      ui.toast(`Could not load run: ${e.message}`, 'fail');
      lease.view = 'list';
      return this.render();
    }
    this.render();
    this.startPoll();
  },

  startPoll() {
    this.stopPoll();
    const st=this.state, ctx=this.ctx, delay = pollDelayMs(st.run?.status);
    if (!delay) return;
    const ctl = this.pendingRun = new AbortController();
    let inFlight=false;
    st.poll = setInterval(async () => {
      if (inFlight || ctl.signal.aborted) return;
      inFlight=true;
      try {
        const next = await ctx.api(`/api/swarm/runs/${st.runId}`,{signal:ctl.signal});
        if (ctl.signal.aborted || this.state!==st || !this.root || String(next.id)!==String(st.runId)) return;
        st.run=next;
        if (next.status !== 'running') { this.stopPoll(); this.render(); this.refresh(); return; }
        this.render();
      } catch(e) {
        if(!ctl.signal.aborted && [401,403,404,409].includes(e?.status)){
          this.stopPoll();this.dropRoom();st.run=null;st.runs=[];st.view='list';this.render();
        }
      } finally { inFlight=false; }
    }, delay);
  },

  async createRun() {
    const owner=this.state;
    if(owner.creating)return;
    const { api } = this.ctx;
    const q = this.state.question || '';
    const v = validateCompose(q, [...this.state.selected]);
    if (!v.ok) { ui.toast(v.reason, 'hold'); return; }
    owner.creating=true;
    try {
      const res = await api('/api/swarm/runs', { method: 'POST',
        body: { question: v.question, records: v.records } });
      if(!this.root || this.state!==owner || owner.view!=='compose')return;
      ui.toast('Swarm run started', 'pass');
      await this.openRun(res.run_id);
    } catch (e) {
      if(this.root&&this.state===owner)ui.toast(`Run failed to start: ${e.message} ${e.code === 'consent_required' ? `(consent ${e.message})` : ''}`, 'fail');
    } finally { owner.creating=false; }
  },

  async act(path) {
    const owner=this.state,id=owner.runId;
    if(owner.acting)return;
    owner.acting=true;
    try {
      await this.ctx.api(path, { method: 'POST' });
      if(this.root&&this.state===owner&&owner.view==='run'&&owner.runId===id)await this.openRun(id);
    } catch (e) {
      if(this.root&&this.state===owner&&owner.view==='run'&&owner.runId===id){
        ui.toast('Could not verify the decision. Checking the saved review before you try again.', 'hold');
        await this.openRun(id);
      }
    }
    finally { owner.acting=false; }
  },

  /* Opt-in Cortex suggestions (consumers, W12): the person asked for pointers
   * with a visible button; a response can only ever suggest — entries join
   * the selection when the person presses Add. An older answer that arrives
   * after a newer ask is dropped, and an unavailable Cortex says so plainly;
   * picking by hand always works. */
  async suggestSources() {
    const st = this.state;
    const q = String(st.question || '').trim();
    if (q.length < QUESTION_MIN) { ui.toast('Write your question first, then ask what to include.', 'hold'); return; }
    st.suggestToken = (st.suggestToken || 0) + 1;
    const token = st.suggestToken;
    st.suggest = { status: 'busy' };
    this.render();
    const body = { q };
    if (CORTEX_CARDS.includes(st.filter)) body.card = st.filter;
    try {
      const res = await this.ctx.api('/api/swarm/records/suggest', { method: 'POST', body });
      if (token !== st.suggestToken || this.state !== st) return; // a newer ask won, or the page is gone
      st.suggest = (res && res.unavailable)
        ? { status: 'off' }
        : { status: 'done', items: suggestVM(res, new Set(st.events.map((ev) => String(ev.id)))) };
    } catch {
      if (token !== st.suggestToken || this.state !== st) return;
      st.suggest = { status: 'off' };
    }
    this.render();
  },

  /* "Try again" on a failed run (E17): the same question over the same records,
   * as a new run. The failed run stays in the history as it was. */
  async retryRun(run) {
    const owner=this.state;
    const question = String(run?.question || '');
    const records = (run?.records || []).map((r) => String(r.id));
    const v = validateCompose(question, records);
    if (!v.ok) { // nothing usable to resend: hand the question back for editing
      this.stopPoll();
      this.state.question = question; this.state.view = 'compose';
      return this.refresh();
    }
    try {
      const res = await this.ctx.api('/api/swarm/runs', { method: 'POST',
        body: { question: v.question, records: v.records } });
      if(!this.root||this.state!==owner||owner.view!=='run'||owner.runId!==run.id)return;
      ui.toast('Trying again as a new run', 'pass');
      await this.openRun(res.run_id);
    } catch (e) {
      if(!this.root||this.state!==owner||owner.view!=='run'||owner.runId!==run.id)return;
      ui.toast('Could not start the review again. Check the question and records, then run it from here.', 'fail');
      this.stopPoll();
      this.state.question = question; this.state.selected = new Set(records); this.state.view = 'compose';
      await this.refresh();
    }
  },

  /* -------- views -------- */

  render() {
    const r = this.root; const st = this.state;
    if (!r) return;
    if(st.view!=='run'||!st.run||st.run.status==='discarded'||this.conferenceId!==st.run.id) this.dropRoom();
    el.clear(r);
    r.appendChild(h('div', { class: 'page-head cluster' },
      h('h1', null, 'Swarm review'),
      h('span', { class: 'muted' }, 'a question, your records, the reviewers it needs, a referee'),
      h('span', { class: 'sp' }),
      h('button', { type: 'button', class: 'btn', id: 'sw-nav-compose' }, 'New run'),
      h('button', { type: 'button', class: 'btn btn-quiet', id: 'sw-nav-list' }, 'Run history'),
    ));
    r.querySelector('#sw-nav-compose').addEventListener('click', () => {
      this.stopPoll(); st.view = 'compose'; this.render(); });
    r.querySelector('#sw-nav-list').addEventListener('click', () => {
      this.stopPoll(); this.dropRoom(); st.view = 'list'; st.run = null; st.heldOnly = false; this.render(); this.refresh(); });
    if (st.view === 'compose') this.renderCompose();
    else if (st.view === 'run') this.renderRun();
    else this.renderList();
  },

  renderCompose() {
    const st = this.state;
    const cards = new Set();
    for (const ev of st.events) cards.add(ev.card || 'other');
    const pick = h('div', { class: 'sw-picker stack' });
    const addEvents = (filter) => {
      el.clear(pick);
      const rows = st.events.filter((e) => filter === 'all' || e.card === filter);
      if (!st.events.length) {
        // nothing a reviewer can read: say so and point to where records are added
        const go = h('button', { type: 'button', class: 'btn', id: 'sw-go-records' }, NOTHING_TO_REVIEW.button);
        go.addEventListener('click', () => this.ctx.nav(NOTHING_TO_REVIEW.nav));
        pick.appendChild(h('div', { class: 'stack', id: 'sw-nothing' },
          ui.emptyState(NOTHING_TO_REVIEW.title, NOTHING_TO_REVIEW.text), go));
        return;
      }
      if (!rows.length) { pick.appendChild(h('p', { class: 'muted' }, 'No records of this kind.')); return; }
      for (const ev of rows) {
        const id = String(ev.id);
        const cb = h('input', { type: 'checkbox', id: `sw-rec-${id}`, 'data-rec': id });
        cb.checked = st.selected.has(id);
        cb.addEventListener('change', () => {
          if (cb.checked) st.selected.add(id); else st.selected.delete(id);
          this.renderCount();
        });
        pick.appendChild(h('label', { class: 'row sw-pick-row' }, cb,
          h('span', { class: 'sw-pick-title' }, oneOf(ev.title) || '(untitled)',
            noteText(ev.note)
              ? h('span', { class: 'muted sw-pick-note', 'data-note': '1' }, ` — ${noteText(ev.note)}`) : null),
          h('span', { class: 'chip' }, cardLabel(ev.card)),
          h('span', { class: 'muted num' }, localDay(ev.occurred_at) || String(ev.occurred_at || '').slice(0, 10))));
      }
    };
    const cardSel = h('select', { class: 'select', id: 'sw-card-filter', 'aria-label': 'Filter records by card' },
      h('option', { value: 'all' }, 'All cards'),
      [...cards].sort().map((c) => h('option', { value: c }, cardLabel(c))));
    // the list below is drawn by st.filter: the select says the same (after Run history -> New run it read
    // "All cards" over one card's records, and choosing "All cards" did nothing); a card with no entry
    // left is no filter at all
    if (st.filter !== 'all' && !cards.has(st.filter)) st.filter = 'all';
    cardSel.value = st.filter;
    cardSel.addEventListener('change', () => { st.filter = cardSel.value; addEvents(st.filter); });

    const ta = h('textarea', { class: 'textarea', id: 'sw-question', rows: 3,
      maxlength: String(QUESTION_MAX),
      placeholder: 'Ask a question about your records, e.g. “What changed between my last two visits, and what should I ask next time?”' });
    // the opt-in ask: a visible control, enabled only once a question is written
    const suggestBtn = h('button', { type: 'button', class: 'btn btn-quiet', id: 'sw-suggest' },
      'Suggest records for my question');
    suggestBtn.disabled = !(String(st.question || '').trim().length >= QUESTION_MIN);
    suggestBtn.addEventListener('click', () => this.suggestSources());
    ta.addEventListener('input', () => {
      st.question = ta.value;
      suggestBtn.disabled = !(String(st.question || '').trim().length >= QUESTION_MIN);
      this.renderCount();
    });
    if (st.question) ta.value = st.question;
    // the suggestions panel: names Cortex's pointer and why, and only the
    // person's own Add press moves an entry into the selection
    const sg = st.suggest || { status: 'idle' };
    let suggestPanel = null;
    if (sg.status === 'busy') {
      suggestPanel = h('p', { class: 'muted', id: 'sw-suggest-state' }, 'Looking through your records…');
    } else if (sg.status === 'off') {
      suggestPanel = h('p', { class: 'muted', id: 'sw-suggest-state' },
        'Suggested records are not available just now. Pick them yourself below.');
    } else if (sg.status === 'done') {
      const rows = (sg.items || []).map((it) => {
        const add = h('button', { type: 'button', class: 'btn btn-quiet' },
          st.selected.has(it.id) ? 'Added' : 'Add');
        add.disabled = st.selected.has(it.id);
        add.addEventListener('click', () => {
          st.selected.add(it.id);
          const cb = pick.querySelector(`input[data-rec="${it.id}"]`);
          if (cb) cb.checked = true;
          add.textContent = 'Added';
          add.disabled = true;
          this.renderCount();
        });
        return h('div', { class: 'row sw-pick-row', 'data-suggest': it.id },
          h('span', { class: 'sw-pick-title' }, it.title),
          h('span', { class: 'chip' }, cardLabel(it.card)),
          h('span', { class: 'muted num' }, it.when),
          it.why ? h('span', { class: 'muted' }, ` — ${it.why}`) : null,
          add);
      });
      suggestPanel = h('div', { class: 'stack', id: 'sw-suggest-state' },
        h('p', { class: 'muted' }, rows.length
          ? `Cortex suggests ${rows.length} record${rows.length === 1 ? '' : 's'} for your question. Add the ones you want — nothing is chosen for you.`
          : 'Cortex found nothing to suggest for it. Pick them yourself below.'),
        ...rows);
    }

    const countEl = h('p', { class: 'muted', id: 'sw-count' }, '');
    this._countEl = countEl;
    const btn = h('button', { type: 'button', class: 'btn btn-primary', id: 'sw-run' }, 'Run the swarm');
    btn.addEventListener('click', () => this.createRun());
    if (!st.events.length) { btn.disabled = true; btn.title = NOTHING_TO_REVIEW.title; }

    this.root.appendChild(h('div', { class: 'grid' },
      h('section', { class: 'card' },
        h('div', { class: 'card-head' }, h('h2', null, 'Ask your records')),
        h('div', { class: 'card-body stack' },
          ta, countEl, btn, suggestBtn,
          h('p', { class: 'muted' }, 'Consents used: swarm + AI processing. Results stay held until you release them.'),
          h('p', { class: 'muted', id: 'sw-how-long' }, HOW_LONG.before))),
      h('section', { class: 'card' },
        h('div', { class: 'card-head cluster' },
          h('h2', null, 'Records'), h('span', { class: 'sp' }), cardSel),
        h('div', { class: 'card-body stack' }, suggestPanel, pick,
          (st.notOffered && st.notOffered.total)
            ? h('details', { class: 'sw-not-offered', id: 'sw-not-offered' },
                h('summary', null, st.notOffered.summary),
                h('p', { class: 'muted' }, 'A review reads what is inside a record. These entries have nothing a reviewer can read, or are not records:'),
                st.notOffered.groups.map((g) => h('div', { class: 'stack sw-not-offered-group', 'data-reason': g.reason },
                  h('h3', null, `${g.heading}: ${g.todo}.`),
                  h('ul', null, g.entries.map((e) => h('li', { 'data-entry': e.id }, e.title, e.when ? h('span', { class: 'muted' }, ` · ${e.when}`) : null)),
                    g.more ? h('li', { class: 'muted' }, `and ${countOf(g.more, 'more entry', 'more entries')}`) : null))))
            : null))));
    addEvents(st.filter);
    this.renderCount();
  },

  /** Fetch a sheet with the person's time zone and hand it to the browser as a file. */
  async downloadSheet(runId, fmt) {
    const req = sheetRequest(runId, fmt, browserTimeZone());
    try {
      const res = await fetch(req.url, req.init);
      if (!res.ok) throw new Error(`export ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.setAttribute('href', url);
      a.setAttribute('download', req.filename);
      if (typeof a.click === 'function') a.click();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      return true;
    } catch {
      ui.toast('The download did not work. Please try again.', 'fail');
      return false;
    }
  },

  renderCount() {
    const st = this.state;
    if (this._countEl) {
      this._countEl.textContent =
        `${st.selected.size} record${st.selected.size === 1 ? '' : 's'} selected · ` +
        `${String(st.question || '').trim().length}/${QUESTION_MAX} chars`;
    }
  },

  renderList() {
    const st = this.state;
    // #open=history:held lands here: the person's real history, kept to the runs whose answer waits
    // on their decision. It is a reading of the list, not a decision: nothing here runs a review or
    // releases one. The plain "Run history" button reaches the same list with every run, held or not.
    const waiting = Boolean(st.heldOnly);
    if(st.error){
      const retry=h('button',{type:'button',class:'btn'},'Retry');
      retry.addEventListener('click',()=>{if(this.root&&this.state===st){retry.disabled=true;this.refresh();}});
      this.root.appendChild(h('section',{class:'card stack',role:'status'},h('h2',null,'Could not load the review list'),h('p',null,'No current status is available.'),retry));
      return;
    }
    const runs = waiting ? st.runs.filter((r) => r && (r.status === 'held'||r.status === 'running')) : st.runs;
    // A list, not a table: five columns with a question that does not wrap were 1,002 px wide on a
    // 390 px screen. Each review is its question (which wraps) and one line under it.
    const rows = runs.map((run) => {
      const open = h('button', { type: 'button', class: 'sw-history-open' }, shortQuestion(run.question, 160) || 'A review');
      open.addEventListener('click', () => this.openRun(run.id));
      const dropped = Number.isInteger(run.n_dropped) && run.n_dropped > 0;
      return h('li', { class: 'sw-history-row', 'data-run': String(run.id) },
        open,
        h('div', { class: 'cluster sw-history-meta' },
          badgeEl(statusBadge(run.status)),
          h('span', { class: 'muted' }, `${countOf(run.n_claims ?? 0, 'claim')} kept`),
          dropped ? h('span', { class: 'muted' }, `${countOf(run.n_dropped, 'claim')} dropped`) : null,
          h('span', { class: 'muted num' }, localMoment(run.created))));
    });
    this.root.appendChild(h('section', { class: waiting ? 'card sw-waiting' : 'card' },
      h('div', { class: 'card-head cluster' },
        h('h2', null, waiting ? 'Reviews waiting for your decision' : 'Run history'),
        waiting ? h('span', { class: 'muted' }, 'Includes reviews still in progress. Opening a review does not release it.') : null,
        waiting ? h('span', { class: 'sp' }) : null,
        waiting ? h('button', { type: 'button', class: 'btn btn-quiet', id: 'sw-history-all' }, 'Show recent runs') : null),
      h('div', { class: 'card-body' },
        st.runs.length>=50?h('p',{class:'muted'},'Showing the most recent 50 reviews. Older reviews may not appear here.'):null,
        rows.length
          ? h('ul', { class: 'sw-history', id: 'sw-history' }, rows)
          : ui.emptyState(waiting ? 'No pending reviews in this list' : 'No runs yet',
              waiting ? 'Use Run history to check the other recent reviews.'
                      : 'Ask your first case question above.'))));
    if (waiting) {
      const all = this.root.querySelector('#sw-history-all');
      if (all) all.addEventListener('click', () => { st.heldOnly = false; this.render(); });
    }
  },

  renderRun() {
    const st = this.state; const run = st.run;
    if (!run) return;
    const recordsById = {};
    for (const rec of run.records || []) recordsById[String(rec.id)] = rec;
    const nav = (p) => this.ctx.nav(p);
    // What is drawn is put in words field by field, by who wrote it and when: `first` for what was written
    // before the review had a table (the planner, a first read) and for what the code wrote; claimText for a
    // claim, by its round. The person's question, a record's title and a quotation are drawn as they are.
    const first = (t) => firstRead(t, run);
    const titleOnly = titleOnlyVM(run);
    const inPart = readInPartVM(run);

    const head = h('section', { class: 'card' },
      h('div', { class: 'card-head cluster' },
        h('h2', null, shortQuestion(run.question, 90) || 'A review'),
        badgeEl(statusBadge(run.status))),
      h('div', { class: 'card-body stack' },
        h('p', null, run.question || ''),
        h('p', { class: 'muted', 'data-evidence-policy': '1' }, 'Not resolved — AI draft. Review roles may share a model family; agreement and citation IDs do not verify claim truth. Scores are model reports, not calibrated probabilities. Release enables export; it is not a clinical conclusion.'),
        run.status === 'running' && run.job
          ? h('div', { class: 'meter' }, `${run.job.progress}% · ${run.job.status}`)
          : null,
        run.status === 'running' ? h('p', { class: 'muted', id: 'sw-running-how-long' }, HOW_LONG.running) : null,
        run.status === 'failed'
          ? h('div', { class: 'sw-run-error stack' },
              ui.degraded(runErrorText(run) || 'The review stopped before it could finish.'),
              h('div', { class: 'cluster' },
                h('button', { type: 'button', class: 'btn btn-primary', id: 'sw-retry' }, 'Try again'),
                h('span', { class: 'muted' }, 'Runs the same question over the same records as a new review.'),
                h('button', { type: 'button', class: 'btn', id: 'sw-discard-failed' }, 'Discard')))
          : null,
        seatNotice(run) ? h('div', { class: 'sw-seat-notice', role: 'status' }, ui.degraded(seatNotice(run))) : null,
        titleOnly.length
          ? h('div', { class: 'sw-title-only stack', role: 'status' },
              titleOnlyNotice(run) ? ui.degraded(titleOnlyNotice(run)) : null,
              h('ul', null, titleOnly.map((r) => h('li', { 'data-record': r.id },
                h('b', null, r.title), r.card ? ` (${cardLabel(r.card)})` : '', ' — ', r.why))))
          : null,
        inPart.length
          ? h('div', { class: 'sw-read-in-part stack', role: 'status' },
              ui.degraded(readInPartNotice(run)),
              h('ul', null, inPart.map((r) => h('li', { 'data-record': r.id },
                h('b', null, r.title), r.card ? ` (${cardLabel(r.card)})` : '', ' — ', r.words))))
          : null,
        totalsText(run) || readingText(run)
          ? h('p', { class: 'muted sw-totals', id: 'sw-totals' }, [totalsText(run), readingText(run)].filter(Boolean).join(' '))
          : null,
        h('div', { class: 'cluster' },
          h('span', { class: 'chip' }, countOf(run.n_records ?? run.records?.length ?? 0, 'record')),
          h('span', { class: 'chip' }, `${countOf(run.n_claims ?? 0, 'claim')} kept`),
          run.content && Number.isFinite(run.content.records) ? h('span', { class: 'chip', title: 'the entries whose content the reviewers could read' }, `${run.content.with_content ?? 0} of ${run.content.records} read`) : null,
          h('span', { class: 'chip' },
            `${countOf((run.dropped?.uncited ?? 0) + (run.dropped?.foreign ?? 0), 'claim')} dropped for lack of a source`)),
        run.status === 'held'
          ? h('p', { class: 'muted sw-held-note', id: 'sw-held-note' },
              'Held for your review. Read the answer and evidence first. Your options are at the end.')
          : null,
        canExport(run.status)
          ? h('div', { class: 'cluster' },
              ['txt', 'html'].map((fmt) => {
                const req = sheetRequest(run.id, fmt, '');
                const a = h('a', { class: 'btn', href: req.url, download: req.filename, 'data-sheet': fmt },
                  fmt === 'txt' ? 'Download text sheet' : 'Download HTML sheet');
                a.addEventListener('click', (ev) => {
                  if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
                  this.downloadSheet(run.id, fmt);
                });
                return a;
              }))
          : null));
    const rel = this.root.querySelector.bind(this.root);
    this.root.appendChild(head);
    if (run.status === 'failed') {
      rel('#sw-retry').addEventListener('click', () => this.retryRun(run));
      rel('#sw-discard-failed').addEventListener('click', () => this.act(`/api/swarm/runs/${run.id}/discard`));
    }

    if (run.id && run.status !== 'discarded') {
      const owner = this.state;
      if (!this.conference) {
        this.conferenceId=run.id;
        this.conference=makeRoom(run,{labels:ROLE_LABELS,api:this.ctx.api,nav,
          say:plainText,claim:claimText,first:firstRead,
          openRun:id=>{ if(this.state===owner && this.root && this.conferenceId===run.id) return this.openRun(id); }});
      } else this.conference.update(run);
      this.root.appendChild(this.conference.root);
    }
    /* Retain the original answer, urgency, evidence and release controls. */
    if (run.synthesis) this.renderAnswer(run);
    if (run.status === 'running') this.renderProgress(run);

    /* the team for this question (E16) */
    const plan = planVM(run);
    if (plan) {
      this.root.appendChild(h('section', { class: 'panel sw-plan' },
        h('div', { class: 'card-head cluster' }, h('h2', null, 'The team for this question'),
          badgeEl({ text: plan.source === 'planner' ? 'chosen by the planner' : 'rules (planner did not decide)', tone: plan.source === 'planner' ? 'pass' : 'hold' }),
          plan.model ? h('span', { class: 'chip mono' }, plan.model) : null),
        h('div', { class: 'card-body stack' },
          plan.note ? h('p', null, first(plan.note)) : null,
          plan.error ? h('p', { class: 'muted sw-plan-error' }, planErrorText(plan.error)) : null,
          plan.gaps.length ? h('div', { class: 'stack' }, h('h3', null, 'Gaps noted before the run'),
            h('ul', null, plan.gaps.map((g) => h('li', null, first(g))))) : null)));
    }

    /* rounds (E15) */
    const rounds = roundsVM(run);
    if (rounds.length) {
      this.root.appendChild(h('div', { class: 'sw-rounds cluster', role: 'list', 'aria-label': 'Rounds' },
        rounds.map((r) => {
          const shown = roundStatus(r.status, run.status);
          return h('span', { class: 'sw-round cluster', role: 'listitem', 'data-status': shown.status,
            title: first(r.reason) || `${countOf(r.calls, 'call')} · ${countOf(r.tokens, 'token')}` },
            h('span', null, r.label), badgeEl({ text: shown.text, tone: shown.tone }));
        })));
      const stepped = rounds.map((r, i) => ({ r, steps: stepsVM((run.rounds || [])[i]) })).filter((x) => x.steps.length);
      if (stepped.length) {
        this.root.appendChild(this.fold('steps', 'sw-steps', false,
          h('summary', null, 'What happened in each round'),
          stepped.map(({ r, steps }) => h('div', { class: 'stack', 'data-round': r.id },
            h('h3', null, r.label, r.reason ? h('span', { class: 'muted' }, ` — ${first(r.reason)}`) : null),
            h('ul', null, steps.map((x) => h('li', { 'data-step': x.id },
              x.label, ' ', badgeEl({ text: roundStatus(x.status, run.status).text, tone: roundStatus(x.status, run.status).tone }),
              x.note ? h('span', { class: 'muted' }, ` ${first(x.note)}`) : null,
              h('span', { class: 'muted num' }, ` · ${x.calls} call${x.calls === 1 ? '' : 's'}`))))))));
      }
    }

    /* roster */
    const roster = (run.roster || []).map((entry) => {
      const vm = rosterVM(entry);
      return h('div', { class: 'sw-agent card', 'data-role': vm.role },
        h('div', { class: 'card-head cluster' },
          h('h3', null, vm.label), badgeEl(stageBadge(vm.stage, run.status))),
        h('div', { class: 'card-body stack' },
          h('div', { class: 'cluster' },
            h('span', { class: 'chip num' }, countOf(vm.claims, 'claim')),
            h('span', { class: 'chip num' }, `${vm.dropped} dropped`),
            h('span', { class: 'chip num' }, `${vm.tokensIn}/${vm.tokensOut} tokens`),
            vm.engaged ? h('span', { class: 'chip pass' }, 'responded to others') : null,
            vm.graded ? h('span', { class: 'chip num' }, `${vm.graded} graded`) : null,
            vm.checked ? h('span', { class: 'chip num' }, `${vm.checked} checked against the records`) : null,
            vm.changedMind ? h('span', { class: 'chip hold' }, `changed its mind ${vm.changedMind === 1 ? 'once' : `${vm.changedMind} times`}`) : null,
            vm.pieces > 1 ? h('span', { class: 'chip num', title: 'its records were long, so it read them in pieces' }, `read in ${vm.pieces} pieces`) : null,
            vm.model ? h('span', { class: 'chip mono' }, vm.model) : null),
          run.status === 'running' && vm.doing ? h('p', { class: 'sw-doing' }, `Now: ${vm.doing}`) : null,
          vm.reason ? h('p', { class: 'muted sw-why' }, first(vm.reason)) : null,
          vm.errorText ? h('p', { class: 'muted sw-seat-error' }, vm.errorText) : null));
    });
    const satOut = sitsOutVM(run);
    this.root.appendChild(h('section', { class: 'panel' },
      h('div', { class: 'card-head' }, h('h2', null, 'Roster')),
      h('div', { class: 'card-body grid sw-roster' }, roster.length ? roster
        : [run.status === 'failed'
          ? ui.emptyState('No reviewers were seated', 'The review stopped before any reviewer started.')
          : ui.emptyState('Waiting for the swarm', 'Agents start when the job begins.')]),
      satOut.length ? h('div', { class: 'card-body sw-sits-out' },
        h('h3', null, 'Sat out'),
        h('ul', null, satOut.map((s) => h('li', { 'data-role': s.role },
          h('b', null, s.label), ' — ', first(s.reason))))) : null));
    if (run.status === 'running') this.root.appendChild(h('div', { class: 'skeleton', 'aria-hidden': 'true' }, '　'));

    this.renderDeliberation(run);

    /* evidence board: group the CLAIMS by their own group key (groups
     * metadata supplies the score; claims rows are authoritative) */
    const meta = run.groups && run.groups.length ? run.groups : [];
    const byGroup = new Map();
    for (const c of run.claims || []) {
      const gid = c.group ?? null;
      if (!byGroup.has(gid)) byGroup.set(gid, []);
      byGroup.get(gid).push(c);
    }
    const board = [...byGroup.entries()].map(([gid, claims]) => h('div', { class: 'sw-group stack' },
      h('div', { class: 'cluster' },
        h('h3', null, `Claim group ${Number(gid) + 1}`),
        (() => {
          const g = meta.find((m) => m.id === gid);
          return g && g.disagreement !== null && g.disagreement !== undefined
            ? h('span', { class: 'cluster' }, h('span', { class: 'muted' }, 'disagreement'), meterEl(g.disagreement))
            : null;
        })()),
      ...claims.map((c) => h('div', { class: 'sw-claim stack' },
        h('div', { class: 'cluster' },
          h('span', { class: 'chip' }, ROLE_LABELS[c.agent] || c.agent),
          h('span', { class: `chip ${c.stance === 'dissent' ? 'fail' : 'pass'}` }, c.stance || 'support'),
          c.round && c.round !== 'read' ? h('span', { class: 'chip sw-round-tag' }, c.round.replace('_', ' ')) : null,
          c.grade ? h('span', { class: `chip sw-grade ${c.grade === 'high' ? 'pass' : c.grade === 'moderate' ? '' : 'hold'}`, title: first(c.grade_note) || 'evidence grade' }, `grade ${c.grade.replace('_', ' ')}`) : null,
          c.about ? h('span', { class: 'muted' }, `↳ to ${ROLE_LABELS[c.about] || c.about}`) : null,
          ...claimChecks(c, first).map((x) => h('span', { class: `chip sw-check ${x.tone}`, title: x.title }, x.text)),
          h('span', { class: 'muted num' }, `model score ${Number(c.confidence ?? 0).toFixed(2)} (not a probability)`)),
        h('p', null, claimText(c, run)),
        citeChipsEl(c, recordsById, nav)))));
    this.root.appendChild(h('section', { class: 'panel' },
      h('div', { class: 'card-head' }, h('h2', null, 'Evidence board'),
        h('span', { class: 'muted' }, 'every claim keeps its citations')),
      h('div', { class: 'card-body stack' }, board.length ? board
        : [ui.emptyState(boardEmpty(run).title, boardEmpty(run).body)])));

    /* The consequential part comes last: release and discard only appear once
     * the person has passed the answer, the reviewers' work and the evidence,
     * and each asks once more, in plain words, before anything is sent. */
    if (run.status === 'held') this.renderHeldDecision(run);

    /* doctor sheet print view (released only) */
    if (canExport(run.status)) this.renderSheet(run);
  },

  /* Held gate (CONTRACT §7): two steps, always. The first offers the decision;
   * the second says exactly what it costs and asks for an explicit yes. No
   * POST leaves the page until that yes. The confirmation is tied to this run
   * id, so it never follows the person into another review, and every click
   * checks the page is still the live one before it acts. */
  renderHeldDecision(run) {
    const st = this.state;
    const current=()=>this.state===st && !!this.root && st.view==='run' && st.run===run && run.status==='held' && !st.acting;
    const pending = st.confirm && st.confirm.runId === String(run.id) ? st.confirm.action : null;
    if (!pending) {
      this.root.appendChild(h('section', { class: 'card sw-held-decision', id: 'sw-held-decision' },
        h('div', { class: 'card-head cluster' },
          h('h2', null, 'Your decision'), badgeEl(statusBadge('held'))),
        h('div', { class: 'card-body stack' },
          h('p', { class: 'muted' }, 'You can leave this review on hold. Release enables export. Discard marks it as set aside.'),
          h('div', { class: 'cluster' },
            h('button', { type: 'button', class: 'btn btn-primary', id: 'sw-release' }, 'Release this run'),
            h('button', { type: 'button', class: 'btn btn-danger', id: 'sw-discard' }, 'Discard')),
          h('p', { class: 'muted' }, 'Either option asks for confirmation first.'))));
      const ask = (action) => {
        if (!current() || st.confirm) return;
        st.confirm = { runId: String(run.id), action };
        this.render();
        this.root.querySelector('#sw-confirm-no')?.focus?.();
      };
      this.root.querySelector('#sw-release').addEventListener('click', () => ask('release'));
      this.root.querySelector('#sw-discard').addEventListener('click', () => ask('discard'));
      return;
    }
    const q = shortQuestion(run.question, 90) || 'this review';
    const words = pending === 'release'
      ? { title: 'Release this review?',
          body: `Releasing “${q}” makes this AI draft available for export and a visit sheet. BALM records the decision in the audit log and timeline. It does not send anything to another person. You cannot put this review back on hold.`,
          yes: 'Yes, release it', cls: 'btn btn-primary' }
      : { title: 'Discard this review?',
          body: `“${q}” stays in your history marked discarded. This does not delete the saved review. It cannot be released or exported afterward. BALM records this decision.`,
          yes: 'Yes, discard it', cls: 'btn btn-danger' };
    this.root.appendChild(h('section', { class: 'card sw-held-decision', id: 'sw-held-decision' },
      h('div', { class: 'card-head cluster' }, h('h2', null, 'Your decision'), badgeEl(statusBadge('held'))),
      h('div', { class: 'card-body stack' },
        h('div', { class: 'sw-confirm stack', id: 'sw-confirm', role: 'alertdialog', 'aria-label': words.title, 'aria-describedby':'sw-confirm-detail' },
          h('h3', null, words.title),
          h('p', {id:'sw-confirm-detail'}, words.body),
          h('div', { class: 'cluster' },
            h('button', { type: 'button', class: words.cls, id: 'sw-confirm-yes' }, words.yes),
            h('button', { type: 'button', class: 'btn', id: 'sw-confirm-no' }, 'Not yet')),
          h('p', { class: 'muted' }, 'Choose “Not yet” to keep this review on hold.')))));
    const owner = st;
    const ticket = st.confirm;
    const cancel=()=>{
      if(!current()||owner.confirm!==ticket)return;
      owner.confirm = null;
      this.render();
      this.root.querySelector('#sw-'+pending)?.focus?.();
    };
    this.root.querySelector('#sw-confirm-no').addEventListener('click',cancel);
    this.root.querySelector('#sw-confirm').addEventListener('keydown',e=>{
      if(e.key==='Escape'){e.preventDefault();cancel();}
    });
    this.root.querySelector('#sw-confirm-yes').addEventListener('click', () => {
      if (!current()||owner.confirm!==ticket||ticket.action!==pending) return;
      const path = pending === 'release'
        ? `/api/swarm/runs/${run.id}/release`
        : `/api/swarm/runs/${run.id}/discard`;
      owner.confirm = null;
      this.root.querySelector('#sw-confirm-yes').disabled=true;
      this.root.querySelector('#sw-confirm-no').disabled=true;
      this.act(path);
    });
  },

  /* A <details> that stays open or closed as the person left it: a running
   * review redraws the page every poll, which would otherwise shut it again. */
  fold(key, cls, defaultOpen, ...children) {
    const seen = this.state.folds || (this.state.folds = new Map());
    const k = `${this.state.runId || ''}:${key}`;
    const open = seen.has(k) ? seen.get(k) : Boolean(defaultOpen);
    const d = h('details', { class: cls, open: open ? 'open' : null }, ...children);
    d.addEventListener('toggle', () => seen.set(k, Boolean(d.open)));
    return d;
  },

  renderAnswer(run) {
    const syn = run.synthesis;
    const a = answerVM(run);
    const say = (t) => plainText(t, run);
    const draft = h('div', { class: 'stack' },
      h('p', { class: 'sw-answer-text' }, say(syn.text)),
      a.urgencyText ? h('p', { class: 'sw-urgency cluster' },
        h('b', null, 'How soon to be seen:'), badgeEl({ text: a.urgencyText, tone: a.urgencyTone }),
        a.raisedBy ? h('span', { class: 'muted sw-raised' }, `because a warning sign in your records has not been ruled out: ${firstRead(a.raisedBy, run)}`) : null) : null,
      syn.points?.length ? h('ul', null, syn.points.map((p) => h('li', null, say(p)))) : null,
      a.runs > 1 ? h('div', { class: `sw-agreement stack ${a.differ ? 'differ' : 'agree'}`, role: 'note' },
        h('p', null, a.summary || `${a.runs} independent write-ups of this review were compared.`),
        a.differ ? h('ul', null, a.points.filter((x) => !x.agreed && x.values.length > 1).map((x) => h('li', null,
          h('b', null, `${x.label}: `), x.text))) : null,
        a.differences.length ? h('ul', { class: 'sw-differences' }, a.differences.map((d) => h('li', null,
          h('b', null, `${say(d.topic)}: `), d.versions.map(say).join(' / ')))) : null,
        a.note ? h('p', { class: 'muted' }, a.note) : null,
        h('p', { class: 'muted' }, 'Agreement between write-ups shows the result did not vary by chance. It cannot show a mistake they all share; the check of each claim against your records does that.')) : null,
      a.removed ? h('p', { class: 'muted sw-removed' }, a.removed === 1
        ? 'One sentence that told you what to do about a medicine was taken out: that is for you and your prescriber.'
        : `${a.removed} sentences that told you what to do about a medicine were taken out: that is for you and your prescriber.`) : null,
      syn.questions?.length ? this.fold('questions', 'sw-questions', false,
        h('summary', null, `Open questions (${syn.questions.length})`),
        h('ul', null, syn.questions.map((q) => h('li', null, say(q))))) : null,
      syn.gaps?.length ? h('div', { class: 'sw-gaps stack' },
        h('h3', null, 'What would change this answer'),
        h('ul', null, syn.gaps.map((g) => h('li', null, say(g))))) : null,
      syn.follow_up && syn.follow_up.seat ? h('p', { class: 'muted sw-follow-up' },
        `The referee asked ${ROLE_LABELS[syn.follow_up.seat] || syn.follow_up.seat}: “${say(syn.follow_up.question)}” → ${syn.follow_up.claims || 0} cited claims${syn.follow_up.error ? ` (${seatErrorText(syn.follow_up.error)})` : ''}`) : null,
      a.drafts.length ? this.fold('drafts', 'sw-drafts', false,
        h('summary', null, `The ${a.drafts.length} independent write-ups this answer was made from`),
        a.drafts.map((d) => h('div', { class: 'stack', 'data-draft': String(d.n) },
          h('h3', null, `Write-up ${d.n}`, h('span', { class: 'muted' }, ` — to be seen ${d.urgencyText}`)),
          h('p', null, say(d.text))))) : null);
    this.root.appendChild(h('section', { class: 'panel sw-answer' },
      h('div', { class: 'card-head' }, h('h2', null, 'Answer')),
      h('div', { class: 'card-body stack' },
        ui.aiDraft(draft, { model: syn.model, sources: (run.records || []).length + ' records' }))));
  },

  /* a running review: how many calls are in flight, who is doing what, tokens and time so far */
  renderProgress(run) {
    const p = progressVM(run, Date.now());
    if (!p.known) return;
    this.root.appendChild(h('section', { class: 'panel sw-progress', role: 'status', 'aria-live': 'polite' },
      h('div', { class: 'card-head cluster' }, h('h2', null, 'Happening now'),
        badgeEl({ text: p.inFlightText, tone: p.inFlight ? 'run' : 'hold' })),
      h('div', { class: 'card-body stack' },
        p.now.length ? h('ul', { class: 'sw-now' }, p.now.map((n) => h('li', { 'data-role': n.role },
          // the engine's own words; its line for the comparison names two rows by their ids ("comparing D1 with D2")
          h('b', null, n.label), n.doing ? ` is ${plainText(n.doing, run)}` : ' is working'))) : null,
        h('div', { class: 'cluster' },
          h('span', { class: 'chip num' }, `${durationText(p.seconds)} so far`),
          h('span', { class: 'chip num' }, `${p.calls} call${p.calls === 1 ? '' : 's'} finished`),
          h('span', { class: 'chip num', title: p.tokenCap ? `this review stops at ${p.tokenCap.toLocaleString('en-US')} tokens` : '' },
            `${p.tokens.toLocaleString('en-US')} tokens used`)))));
  },

  /* the table of explanations, the points of disagreement, changes of mind, the
   * advocate's case and each reviewer's memo: closed until someone opens them */
  renderDeliberation(run) {
    const table = tableVM(run);
    const issues = issuesVM(run);
    const minds = mindsVM(run);
    const advocate = advocateVM(run);
    const memos = memosVM(run);
    const asked = questionsVM(run);
    const compared = comparisonVM(run);
    const unused = unusedVM(run);
    if (!table.rows.length && !issues.length && !minds.length && !advocate && !memos.length
      && !asked.rows.length && !compared && !unused.rows.length) return;
    const parts = [];
    // The integrator, the seats in deliberation and the advocate wrote with the table, the issues and the
    // numbered claims in view (`say`). The name of an explanation, a first read's memo and a question put in
    // the first read were written without them (`first`).
    const say = (t) => plainText(t, run);
    const first = (t) => firstRead(t, run);
    // what a reviewer first said is its own earlier claim (minds[n].claim), drawn as that claim is drawn
    const changed = list(run.minds).filter((m) => m && typeof m === 'object' && m.now); // the rows of mindsVM
    const earlier = (n) => obj(list(run.claims)[Number.isInteger(changed[n]?.claim) ? changed[n].claim : -1]);
    const askedLater = new Set(list(run.seat_questions?.asked).filter((q) => q && Number.isInteger(q.asked_pass) && q.asked_pass > 0).map((q) => String(q.id)));
    const rowName = (id) => first((table.rows.find((r) => r.id === id) || {}).explanation);
    if (table.rows.length) {
      parts.push(this.fold('table', 'sw-table', run.status === 'running',
        h('summary', null, `Possible explanations (${table.rows.length})`),
        table.note ? h('p', { class: 'muted' }, say(table.note)) : null,
        h('div', { class: 'sw-scroll' }, h('table', { class: 'table' },
          h('thead', null, h('tr', null,
            h('th', { scope: 'col' }, 'Explanation'), h('th', { scope: 'col' }, 'How it stands'),
            h('th', { scope: 'col' }, 'What speaks for it'), h('th', { scope: 'col' }, 'What speaks against it'),
            h('th', { scope: 'col' }, 'What would confirm or rule it out'),
            h('th', { scope: 'col' }, 'If true, to be seen'))),
          h('tbody', null, table.rows.map((r) => h('tr', { 'data-row': r.id, 'data-standing': r.standing },
            h('td', null, h('b', null, first(r.explanation)),
              r.changed ? h('span', { class: 'chip hold sw-changed', title: say(r.why) || 'changed during the review' }, 'changed during the review') : null),
            h('td', null, badgeEl({ text: r.standingText, tone: r.standing === 'leading' ? 'pass' : 'hold' })),
            ...[[r.forText, r.forRests, 'for'], [r.againstText, r.againstRests, 'against']].map(([said, rests, side]) =>
              h('td', { 'data-side': side }, said || (rests ? '' : '—'),
                rests ? h('div', { class: 'muted sw-rests' }, rests) : null)),
            h('td', null, say(r.confirm) || '—'), h('td', null, r.urgencyText))))),
        table.changes.length ? h('div', { class: 'stack sw-table-changes' },
          h('h3', null, 'How the table changed'),
          h('ul', null, table.changes.map((c) => h('li', null,
            `After round ${c.pass}, “${rowName(c.row) || 'an explanation'}” was ${c.change}`,
            c.why ? `: ${say(c.why)}` : '.')))) : null)));
    }
    if (issues.length) {
      const settled = issues.filter((i) => i.status === 'resolved').length;
      parts.push(this.fold('issues', 'sw-issues', false,
        h('summary', null, `Points the reviewers had to settle (${settled} of ${issues.length} settled)`),
        issues.map((i) => h('div', { class: 'sw-issue stack', 'data-issue': i.id, 'data-status': i.status },
          h('div', { class: 'cluster' }, h('h3', null, say(i.title)), badgeEl({ text: i.statusText, tone: i.tone })),
          i.question ? h('p', null, say(i.question)) : null,
          i.positions.length ? h('ul', null, i.positions.map((x) => h('li', null, h('b', null, `${x.label}: `), say(x.position)))) : null,
          i.resolution ? h('p', { class: 'sw-resolution' }, h('b', null, i.status === 'resolved' ? 'How it was settled: ' : 'Why it is left open: '), say(i.resolution)) : null))));
    }
    if (minds.length) {
      parts.push(this.fold('minds', 'sw-minds', false,
        h('summary', null, `What reviewers changed their mind about (${minds.length})`),
        h('ul', null, minds.map((m, n) => h('li', { 'data-seat': m.seat },
          h('b', null, m.label), ' first said: ', claimText({ ...earlier(n), text: m.was }, run) || '(its earlier claim)', ' ', h('b', null, 'Now: '), say(m.now),
          m.because ? h('span', { class: 'muted' }, ` Because: ${say(m.because)}`) : null)))));
    }
    if (advocate) {
      parts.push(this.fold('advocate', 'sw-advocate', false,
        h('summary', null, 'The case for the strongest other explanation'),
        advocate.alternative ? h('p', null, h('b', null, 'Argued for: '),
          rowName(advocate.alternative) || say(advocate.alternative)) : null,
        h('p', null, say(advocate.text)),
        advocate.unexplained.length ? h('div', { class: 'stack' }, h('h3', null, 'What the leading explanation does not account for'),
          h('ul', null, advocate.unexplained.map((u) => h('li', null, say(u))))) : null,
        advocate.decider ? h('p', null, h('b', null, 'What would decide it: '), say(advocate.decider)) : null,
        advocate.verdict ? h('p', { class: 'muted' }, advocate.verdict + '.') : null));
    }
    if (asked.rows.length || asked.dropped.length) {
      const closed = asked.rows.filter((q) => q.tone === 'pass').length;
      parts.push(this.fold('asked', 'sw-asked', false,
        h('summary', null, `Questions the reviewers put to each other (${closed} of ${asked.rows.length} answered)`),
        h('ul', null, asked.rows.map((q) => h('li', { 'data-question': q.id, 'data-status': q.status },
          h('b', null, `${q.from} asked ${q.to}: `), plainText(q.question, run, null, askedLater.has(q.id)), ' ', badgeEl({ text: q.statusText, tone: q.tone })))),
        asked.dropped.map((line) => h('p', { class: 'muted' }, line))));
    }
    if (compared) {
      parts.push(this.fold('compared', 'sw-compared', false,
        h('summary', null, compared.status === 'done'
          ? `The explanations compared two at a time (${compared.rows.length})` : 'The explanations compared two at a time (not made)'),
        compared.status === 'done'
          ? h('ol', null, compared.rows.map((r) => h('li', { 'data-row': r.id }, h('b', null, r.explanation === r.id ? say(r.id) : first(r.explanation)), ` — ${r.words}`)))
          : h('p', null, compared.reason),
        compared.lines.map((line) => h('p', { class: 'muted' }, line))));
    }
    if (unused.rows.length) {
      parts.push(this.fold('unused', 'sw-unused', false,
        h('summary', null, `Records no reviewer drew on (${unused.rows.length})`),
        h('ul', null, unused.rows.map((u) => h('li', { 'data-record': u.id }, u.title, u.titleOnly ? ' (read by title only)' : ''))),
        unused.sweep ? h('p', { class: 'muted' }, say(unused.sweep)) : null));
    }
    if (memos.length) {
      parts.push(this.fold('memos', 'sw-memos', false,
        h('summary', null, `Each reviewer's own reading (${memos.length})`),
        memos.map((m) => h('div', { class: 'stack', 'data-role': m.role },
          h('h3', null, m.label), m.memo ? h('p', null, first(m.memo)) : null,
          m.cannot.length ? h('div', { class: 'stack' }, h('p', { class: 'muted' }, 'Could not determine:'),
            h('ul', null, m.cannot.map((c) => h('li', null, first(c))))) : null))));
    }
    this.root.appendChild(h('section', { class: 'panel sw-deliberation' },
      h('div', { class: 'card-head' }, h('h2', null, 'How the reviewers worked it out'),
        h('span', { class: 'muted' }, 'open a section to see the work behind the answer')),
      h('div', { class: 'card-body stack' }, parts)));
  },

  renderSheet(run) {
    const vm = sheetVM(run);
    const say = (t) => plainText(t, run);
    const printBtn = h('button', { type: 'button', class: 'btn sw-print' }, 'Print this sheet');
    printBtn.addEventListener('click', () => printSheet());
    const sheet = h('article', { class: 'sw-sheet card', 'aria-label': 'Doctor visit sheet' },
      h('div', { class: 'card-head' },
        h('h2', null, 'Doctor-visit sheet'),
        h('span', { class: 'muted num' }, localMoment(vm.releasedAt) || '')), // the person's own day and time
      h('div', { class: 'card-body stack' },
        h('h3', null, 'Question'), h('p', null, vm.question),
        h('h3', null, 'Findings'),
        ...vm.groups.map((g) => h('div', { class: 'sw-group' },
          meterEl(g.disagreement),
          h('ul', null, g.claims.map((c) => h('li', null,
            `${c.agent} (${c.stance}, ${Number(c.confidence ?? 0).toFixed(2)}): ${claimText(c, run)} `,
            h('span', { class: 'mono' }, c.cites.map((x) => firstRead(x, run)).join(' '))))))), // a record by its title and day
        h('h3', null, 'Synthesis (AI draft)'),
        h('p', null, say(vm.synthesis.text)),
        vm.synthesis.points.length ? h('ul', null, vm.synthesis.points.map((p) => h('li', null, say(p)))) : null,
        vm.synthesis.questions.length
          ? h('ul', null, vm.synthesis.questions.map((q) => h('li', null, `? ${say(q)}`))) : null,
        vm.synthesis.gaps.length
          ? h('ul', null, vm.synthesis.gaps.map((g) => h('li', null, `gap: ${say(g)}`))) : null,
        h('p', { class: 'muted' },
          `${vm.claimsCount} cited claims · ${vm.dropped.uncited} uncited + ${vm.dropped.foreign} foreign dropped · AI draft — review before acting. Not medical advice.`)));
    this.root.appendChild(h('section', { class: 'panel sw-sheet-panel' },
      h('div', { class: 'card-head cluster' }, h('h2', null, 'Doctor sheet'), printBtn),
      h('div', { class: 'card-body' }, sheet)));
  },
};

export default mod;
