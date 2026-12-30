/* BALM Ask — page logic without a DOM (tested by tests/js/ask/model.test.mjs).
 *
 * The server decides everything that matters: the emergency rules, what Ask
 * declines, which records are retrieved and which sentences survive the
 * guard. This file only turns its answers into words and into the order the
 * page draws them in. One rule lives here on purpose: an emergency notice is
 * always the first block of a turn (`blocks`), whatever else the turn holds. */

export const COPY = Object.freeze({
  title: 'Ask',
  lead: 'Ask a plain question about your own records. BALM finds the parts of your records the question is about and answers in a few sentences, each tied to the record it came from, with its date.',
  caution: 'Ask reports what your records say. It does not diagnose, advise or predict, and it does not guess: when your records do not say, it tells you so. In an emergency, call 911.',
  label: 'Your question',
  followLabel: 'Ask a follow-up',
  placeholder: 'For example: What did my last MRI say?',
  hint: 'One thing at a time works best: a symptom, a test, a medicine, a visit.',
  followHint: 'The records from the answer above stay in view for your next question.',
  ask: 'Ask',
  askFollow: 'Ask follow-up',
  fresh: 'Start a new conversation',
  examples: 'Not sure what to ask? Try one of these:',
  needQuestion: 'Type your question first.',
  tooLong: (max) => `Keep the question under ${max} characters.`,
  checking: 'Checking your question…',
  reading: 'Reading your records. An answer usually takes a few seconds.',
  readingSlow: 'Still reading your records. This can take up to a minute.',
  youAsked: 'You asked',
  recordsSay: 'What your records say',
  notStated: 'Your records here do not say',
  belongs: 'Where this question belongs',
  sources: 'Records this answer came from',
  searchedTitle: 'What was searched',
  canRead: 'What Ask can read right now',
  canReadLede: 'Ask searches these cards each time you ask. Nothing else is read, and nothing leaves BALM.',
  history: 'Your earlier questions',
  historyLede: 'Kept in this card, sealed like the rest of your record text. Delete any of them at any time.',
  historyEmpty: 'You have not asked anything yet.',
  older: 'Show older conversations',
  open: 'Open',
  deleteTurn: 'Delete this question',
  deleteThread: 'Delete',
  deleteAll: 'Delete all questions',
  fullThread: 'This conversation is full. Start a new one to keep asking.',
  aiWritten: 'AI-written',
  emergencyLabel: 'Emergency',
});

export const EXAMPLES = Object.freeze([
  'When did my numbness start?',
  'What did my last MRI say?',
  'Which of my medicines were started this year?',
  'What was my most recent HbA1c result?',
]);

/* How Ask differs from its two neighbours on the Understanding shelf. */
export const DIFFERS = Object.freeze([
  Object.freeze({ lead: 'Not the same as a ', href: '/app/swarm', label: 'Swarm review',
    text: ': that is a team of AI reviewers that works through your records for about half an hour and weighs what they mean together. Ask is a quick look-up of what your records say.' }),
  Object.freeze({ lead: 'Not the same as the ', href: '/app/lit-team', label: 'Literature team',
    text: ': that one reads published research and never sees your records. Ask reads only your records and knows nothing else.' }),
]);

/* The permissions Ask needs, by the title each has under Account, Consents. */
export const CONSENTS = Object.freeze({
  store: 'Keep my records in BALM',
  ai_processing: 'Let the built-in AI help read my records',
  swarm: 'Run a Swarm review of my records',
});
const CONSENT_WHY = Object.freeze({
  store: 'so your questions and answers can be kept in this card',
  ai_processing: 'so the built-in AI may read record text to write the answer',
  swarm: 'this is the permission that lets BALM read across your cards at once; Ask uses it to search them',
});

export const QUESTION_MIN = 3;
export const QUESTION_MAX = 600;
export const SLOW_AFTER_MS = 20000;
export const DEADLINES = Object.freeze({ overview: 30000, screen: 15000, question: 630000, write: 20000 });

/** {ok, text} or {ok: false, message}. Same limits as the server. */
export function checkQuestion(raw, max = QUESTION_MAX) {
  const text = String(raw == null ? '' : raw).replace(/\s+/g, ' ').trim();
  if (text.length < QUESTION_MIN) return { ok: false, message: COPY.needQuestion };
  if (text.length > max) return { ok: false, message: COPY.tooLong(max) };
  return { ok: true, text };
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** "2026-02-03" (or an ISO time) -> "3 Feb 2026"; anything else -> "". No time zone maths: a record's day is a day. */
export function fmtDay(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso == null ? '' : iso));
  if (!m) return '';
  const month = Number(m[2]);
  if (month < 1 || month > 12) return '';
  return `${Number(m[3])} ${MONTHS[month - 1]} ${m[1]}`;
}

/** Only this site's own card pages, with an optional #fragment, are ever linked. */
export function safeHref(href) {
  const s = String(href == null ? '' : href);
  return /^\/app\/[a-z][a-z0-9-]*(?:#[A-Za-z0-9_.:=\-]{1,160})?$/.test(s) ? s : null;
}

/** The numbers to call for an emergency notice, 911 always first. United
 *  States numbers; the notice itself names the local emergency number. */
export function emergencyCalls(emergency) {
  const cats = Array.isArray(emergency && emergency.categories) ? emergency.categories : [];
  const out = [{ label: 'Call 911', href: 'tel:911' }];
  if (cats.includes('self_harm')) out.push({ label: 'Call or text 988', href: 'tel:988' });
  if (cats.includes('overdose')) out.push({ label: 'Poison Control 1-800-222-1222', href: 'tel:18002221222' });
  return out;
}

/** The chip under a sentence: "Visit · 3 Feb 2026". */
export function sourceLabel(source) {
  const s = source || {};
  const kind = String(s.kind || 'Record').replace(/\s*\(.*\)\s*$/, '');
  return `${kind} · ${fmtDay(s.date) || 'no date'}`;
}

/** One line per card on the "what Ask can read" list. */
export function sourceStateText(source) {
  const s = source || {};
  const n = Number(s.records) || 0;
  switch (s.state) {
    case 'searched': return `${n} ${n === 1 ? 'record' : 'records'}`;
    case 'empty': return 'nothing in this card yet';
    case 'consent_off': return 'not read: the permission to read across your cards is off';
    case 'unavailable': return 'could not be read just now';
    case 'not_installed': return 'not offered on this server';
    default: return 'not available';
  }
}

/** {searched: "Visits (3), Labs (2)", unavailable: "Imaging (nothing in this card yet)"} for one answer. */
export function searchedSummary(searched) {
  const list = Array.isArray(searched) ? searched : [];
  const yes = list.filter((s) => s && s.state === 'searched').map((s) => `${s.title} (${Number(s.records) || 0})`);
  const no = list.filter((s) => s && s.state !== 'searched').map((s) => `${s.title} (${sourceStateText(s)})`);
  return { searched: yes.join(', '), unavailable: no.join(', '), any: yes.length > 0 };
}

/** "2 sentences the AI wrote were left out…" or "" when nothing was dropped. */
export function droppedText(dropped) {
  const n = Number(dropped && dropped.count) || 0;
  if (n <= 0) return '';
  return n === 1
    ? 'One sentence the AI wrote was left out because your records did not back it.'
    : `${n} sentences the AI wrote were left out because your records did not back them.`;
}

/** What a turn shows, in order. The emergency notice is always first. */
export function blocks(turn) {
  const t = turn || {};
  const out = [];
  const emergency = t.emergency && typeof t.emergency === 'object' ? t.emergency : null;
  if (emergency && emergency.level === 'now') out.push({ type: 'emergency', emergency });
  if (t.refusal && t.refusal.text) out.push({ type: 'refusal', text: String(t.refusal.text) });
  const sentences = Array.isArray(t.sentences) ? t.sentences.filter((s) => s && s.text) : [];
  if (sentences.length) {
    out.push({ type: 'answer', sentences, heading: t.refusal ? COPY.recordsSay : null });
  } else if (t.outcome === 'emergency') {
    if (t.text) out.push({ type: 'plain', text: String(t.text) });
  } else {
    out.push({ type: 'none', text: String(t.text || 'Your records here do not say.') });
  }
  const missing = Array.isArray(t.missing) ? t.missing.filter((m) => typeof m === 'string' && m.trim()) : [];
  if (missing.length && sentences.length) out.push({ type: 'missing', items: missing });
  const dropped = droppedText(t.dropped);
  if (dropped) out.push({ type: 'dropped', text: dropped });
  if (emergency && emergency.level === 'past') out.push({ type: 'safety', lines: emergency.lines || [] });
  const pointers = Array.isArray(t.pointers) ? t.pointers.filter((p) => p && safeHref(p.href)) : [];
  if (pointers.length) out.push({ type: 'pointers', pointers });
  const sources = Array.isArray(t.sources) ? t.sources : [];
  if (sources.length) out.push({ type: 'sources', sources });
  if (Array.isArray(t.searched) && t.searched.length) out.push({ type: 'searched', summary: searchedSummary(t.searched) });
  if (t.note) out.push({ type: 'note', text: String(t.note) });
  return out;
}

/** The consent wall: which permissions are missing, in the words Account uses. */
export function consentWall(needs) {
  const list = (Array.isArray(needs) ? needs : []).filter((s) => Object.hasOwn(CONSENTS, s));
  if (!list.length) return null;
  return {
    title: list.length === 1 ? 'Ask needs one permission that is off' : `Ask needs ${list.length} permissions that are off`,
    items: list.map((scope) => ({ scope, title: CONSENTS[scope], why: CONSENT_WHY[scope] })),
    body: 'Switch them on under Account, Consents, then come back. Until then nothing is read and no AI is used.',
    action: 'Open Account',
    href: '/app/account',
  };
}

const OUTCOMES = Object.freeze({
  answered: 'Answered from your records',
  not_in_records: 'Not in your records',
  cannot_answer: 'A question Ask does not answer',
  emergency: 'Emergency notice',
});
export function outcomeLabel(outcome) {
  return Object.hasOwn(OUTCOMES, outcome) ? OUTCOMES[outcome] : '';
}

/** One line for a conversation in the history list. */
export function threadLine(thread) {
  const t = thread || {};
  const n = Number(t.turns) || 0;
  const when = fmtDay(t.last_asked);
  const parts = [when, n > 1 ? `${n} questions` : '', outcomeLabel(t.last_outcome)].filter(Boolean);
  return { title: String(t.question || 'A question'), meta: parts.join(' · ') };
}

/** A failed call in plain words. kind: 'consent' | 'busy' | 'full' | 'ai' | 'input' | 'gone' | 'offline'.
 *  Raw server messages are shown only where the server wrote them for people (400s it words itself). */
export function errorInfo(err) {
  const e = err || {};
  const code = String(e.code || '');
  const status = Number(e.status) || 0;
  if (code === 'aborted') return { kind: 'aborted', text: '', retry: false };
  if (code === 'consent_required') {
    const scope = Object.hasOwn(CONSENTS, e.message) ? e.message : null;
    return { kind: 'consent', scope, retry: false,
      text: scope ? `Ask needs the permission “${CONSENTS[scope]}”. Switch it on under Account, Consents.`
        : 'Ask needs a permission that is off. Check Account, Consents.' };
  }
  if (code === 'rate_limited' || status === 429) {
    return { kind: 'busy', retry: true, text: 'One question at a time. Wait for the answer, then ask again.' };
  }
  if (code === 'thread_full') return { kind: 'full', retry: false, text: COPY.fullThread };
  if (code === 'ai_timeout') return { kind: 'ai', retry: true, text: 'The AI took too long to answer. Nothing was saved. Please try again.' };
  if (code === 'ai_truncated') return { kind: 'ai', retry: true, text: 'The AI’s answer was cut off before it finished. Nothing was saved. Please try again.' };
  if (code === 'ai_unusable') return { kind: 'ai', retry: true, text: 'The AI’s answer could not be read. Nothing was saved. Please try again.' };
  if (code === 'ai_unavailable' || status === 503) {
    return { kind: 'ai', retry: true, text: 'The AI service is not available right now, so no answer was written. Nothing was saved. Please try again in a few minutes.' };
  }
  if (code === 'client_timeout') return { kind: 'offline', retry: true, text: 'BALM did not answer in time. Check your connection, then try again.' };
  if (status === 404 || code === 'not_found') return { kind: 'gone', retry: false, text: 'That conversation could not be found. It may have been deleted.' };
  if (status === 400 && typeof e.message === 'string' && e.message && e.message.length <= 200) {
    return { kind: 'input', retry: false, text: e.message };
  }
  return { kind: 'offline', retry: true, text: 'Something went wrong and no answer was written. Check your connection, then try again.' };
}

/** Race a promise against a deadline; rejects with code 'client_timeout' and calls abort(). */
export function withDeadline(promise, ms, abort) {
  let timer = null;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      try { if (abort) abort(); } catch { /* already gone */ }
      const e = new Error('timed out'); e.code = 'client_timeout'; reject(e);
    }, ms);
  });
  const done = () => { if (timer) clearTimeout(timer); };
  return Promise.race([Promise.resolve(promise), timeout]).then((v) => { done(); return v; }, (e) => { done(); throw e; });
}
