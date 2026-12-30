/* Canonical Profile v1 / consult reducer. Mirror of balm/core/onboard_profile.py.
 * Pure ES module: no DOM, IO, timers, model, clock, storage, or network.
 * All summaries AND raw answers must stay local. to_shareable means schema-only,
 * NOT permission to send a profile outside this machine. Raw stays in memory in
 * profile.local_only = {flag: 'LOCAL_ONLY', raw: {step: [original text]}}.
 * serialize() drops it unless include_local is explicitly true.
 * OPENING says what the live consult really does: answers go to this BALM server
 * and are saved with the account until setup ends (balm/core/onboard_voice.py).
 */
export const VERSION = 1;
export const MAX_ITEMS = 12;
export const MAX_ITEM = 80;
export const MAX_TEXT = 2000;
export const FIELDS = Object.freeze(['version', 'conditions', 'medications', 'worries', 'history_notes', 'comfort', 'focus_cards', 'reminders']);
export const LIST_FIELDS = Object.freeze(['conditions', 'medications', 'worries', 'history_notes']);
export const STEPS = Object.freeze(['conditions', 'medications', 'history', 'history_date', 'worries', 'tone', 'reading', 'focus', 'reminder_date', 'reminder_repeat']);
export const CARDS = Object.freeze(['imaging', 'labs', 'genomics', 'meds', 'records', 'timeline', 'visit', 'careteam', 'watch']);
const CADENCE_MAX = Object.freeze({ d: 3650, w: 520, m: 120 });
export const OPENING = 'I will ask a few short questions to set up your home page. '
  + 'What you type goes to this BALM server and no place else. '
  + 'It is saved with your account, so you can stop and come back. '
  + 'I do not give health advice. You can skip each question.';
export const CLOSING = 'Thank you for sharing what feels right. You can check these notes before you use them.';
export const SKIP_ACK = 'That is okay. We can leave that out.';
export const UNCLEAR = 'That is okay. Please try a short answer, pick a choice, or skip this one.';
const SKIP_WORDS = ['skip', 'skip it', 'skip this', 'skip this one', 'pass', 'prefer not to say', 'no thanks'];
const NONE_WORDS = ['none', 'no', 'nothing', 'not sure', "i don't know", 'i dont know', 'n/a'];
const CONDITIONS = [
  ['Cancer note', 'cancer|tumou?r|lymphoma|leukemia|melanoma', ['imaging', 'labs']],
  ['Diabetes note', 'diabetes|diabetic', ['labs', 'meds']],
  ['Blood pressure note', 'blood pressure|hypertension', ['labs', 'meds']],
  ['Heart note', 'heart|cardiac', ['labs', 'meds']],
  ['Lung note', 'asthma|copd|lung', ['meds', 'imaging']],
  ['Kidney note', 'kidney|renal', ['labs']],
  ['Gene note', 'gene|genetic|brca|lynch', ['genomics']],
  ['Pain note', 'pain|pains|painful|hurts|hurting|aches|aching|sore|arthritis|migraine', ['visit', 'meds']],
];
const WORRIES = [
  ['Cancer worry', 'cancer|tumou?r|chemo', ['imaging', 'labs']],
  ['Heart worry', 'heart|chest|blood pressure', ['labs', 'meds']],
  ['Memory worry', 'memory|forget|dementia', ['visit', 'careteam']],
  ['Pain worry', 'pain|pains|painful|hurt|hurts|hurting|ache|aches|aching|sore', ['visit', 'meds']],
  ['Sleep worry', 'sleep|insomnia|tired', ['visit']],
  ['Medicine worry', 'medicine|medicines|medication|medications|meds|pills|side effects', ['meds']],
  ['Records worry', 'records|lost notes|paperwork', ['records', 'timeline']],
];
const MEDICINES = ['metformin', 'insulin', 'lisinopril', 'losartan', 'amlodipine', 'atorvastatin', 'albuterol', 'salbutamol', 'aspirin', 'levothyroxine', 'ibuprofen', 'acetaminophen'].map((name) => [name, name, []]);
const HISTORY = [['Scan note', 'scan|mri|ct|x-ray|imaging', []], ['Surgery note', 'surgery|operation', []], ['Hospital stay note', 'hospital|admission', []], ['Test note', 'test|lab|biopsy', []]];
const FALLBACK = { conditions: 'Other health note', medications: 'Other medicine', worries: 'Other worry', history_notes: 'Other past event' };
const RULES = { conditions: CONDITIONS, medications: MEDICINES, worries: WORRIES, history_notes: HISTORY };
const opt = (label, value) => ({ label, value });
const QUESTIONS = [
  ['What health problems would you like to note?', []],
  ['What meds do you take?', []],
  ['What past health event would you like to note?', []],
  ['When did that happen? Use a year or a date like 2024-03-12.', []],
  ['What weighs on you most? Pick or type what feels right.', [opt('Fear of cancer', 'cancer'), opt('My heart', 'heart'), opt('My memory', 'memory'), opt('Pain', 'pain'), opt('Sleep', 'sleep'), opt('My meds', 'medicine'), opt('My records', 'records')]],
  ['What kind of words feel best?', [opt('Plain words', 'plain'), opt('Health terms are okay', 'clinical')]],
  ['Which line feels best to read?', [opt('Your scan notes are here.', 4), opt('You can view your scan report here.', 8), opt('Your imaging report is available for review.', 12)]],
  ['Does this order feel right?', [opt('Yes, use this order', 'yes'), opt('Not now', 'no')]],
  ['What day would you like a nudge to sort these notes? Use a date like 2027-03-12.', []],
  ['How often should that nudge repeat?', [opt('Each week', 'weekly'), opt('Each month', 'monthly'), opt('Each year', 'yearly')]],
];
const ACKS = {
  conditions: 'Thank you. I will treat these as your notes, not as facts I have checked.',
  medications: 'Thank you. This list is just to help sort your notes.',
  history: 'Thank you for sharing that part of your story.',
  history_date: 'Thank you. I will keep the year in your short notes.',
  worries: 'Thank you for telling me what weighs on you. We can take this at your pace.',
  tone: 'Okay. I will use words that feel right to you.',
  reading: 'Okay. I will use that style. This is not a test.',
  focus: 'Okay. You choose what comes first.',
  reminder_date: 'Okay. One more choice will set that nudge.',
  reminder_repeat: 'Okay. This nudge is to sort notes, not to book tests or care.',
};
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const object = (o) => o !== null && typeof o === 'object' && !Array.isArray(o);
const copy = (o) => JSON.parse(JSON.stringify(o));
// Match Python str.strip(), including U+0085 and excluding U+FEFF.
const trim = (s) => s.replace(/^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g, '');
const word = (s) => trim(s).toLowerCase().replace(/^[ .!?]+|[ .!?]+$/g, '');
const length = (s) => Array.from(s).length;
const loneSurrogate = (s) => /[\ud800-\udfff]/u.test(s);
const textOK = (s, cap) => typeof s === 'string' && length(s) > 0 && length(s) <= cap && s === trim(s) && !/[\x00-\x1f\x7f\ud800-\udfff]/u.test(s);
const keysEqual = (o, keys) => object(o) && Object.keys(o).length === keys.length && keys.every((k) => own(o, k));
function day(value, yearOnly = false) {
  if (typeof value !== 'string') return false;
  if (yearOnly && value.length === 4 && /^[0-9]{4}$/.test(value)) return +value >= 1900 && +value <= 9999;
  if (value.length !== 10 || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value)) return false;
  const [y, m, d] = value.split('-').map(Number);
  const days = [31, (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0)) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return y >= 1900 && m >= 1 && m <= 12 && d >= 1 && d <= days[m - 1];
}

export function blank_profile({ retain_raw = false } = {}) {
  const p = { version: VERSION, conditions: [], medications: [], worries: [], history_notes: [], comfort: { tone: 'plain', reading_level: 6 }, focus_cards: [], reminders: [] };
  if (retain_raw) p.local_only = { flag: 'LOCAL_ONLY', raw: {} };
  return p;
}

/** Structural validator; no input values in errors. Not a de-identification test. */
export function profile_errors(p, { allow_local = false } = {}) {
  if (typeof allow_local !== 'boolean') return ['allow_local'];
  if (!object(p)) return ['profile'];
  const errors = [];
  if (Object.keys(p).some((k) => !FIELDS.includes(k) && !(allow_local && k === 'local_only'))) errors.push('profile.keys');
  if (!Number.isInteger(p.version) || p.version !== VERSION) errors.push('version');
  for (const key of LIST_FIELDS) {
    const seq = p[key];
    if (!Array.isArray(seq) || seq.length > MAX_ITEMS || seq.some((x) => !textOK(x, MAX_ITEM))) errors.push(key);
  }
  const c = p.comfort;
  if (!keysEqual(c, ['tone', 'reading_level'])) errors.push('comfort');
  else {
    if (!['plain', 'clinical'].includes(c.tone)) errors.push('comfort.tone');
    if (!Number.isInteger(c.reading_level) || c.reading_level < 4 || c.reading_level > 12) errors.push('comfort.reading_level');
  }
  const focus = p.focus_cards;
  if (!Array.isArray(focus) || focus.length > 6 || focus.some((x) => typeof x !== 'string' || !CARDS.includes(x)) || new Set(focus).size !== focus.length) errors.push('focus_cards');
  const rems = p.reminders;
  if (!Array.isArray(rems) || rems.length > MAX_ITEMS) errors.push('reminders');
  else rems.forEach((r, i) => {
    const key = `reminders.${i}`;
    if (!keysEqual(r, ['title', 'due', 'every', 'category', 'card', 'worry'])) { errors.push(key); return; }
    for (const [name, cap] of [['title', 200], ['worry', MAX_ITEM]]) if (!textOK(r[name], cap)) errors.push(`${key}.${name}`);
    if (!day(r.due) || r.due < '1901-01-01') errors.push(`${key}.due`);
    const ev = r.every;
    if (!keysEqual(ev, ['n', 'unit']) || typeof ev.unit !== 'string' || !own(CADENCE_MAX, ev.unit) || !Number.isInteger(ev.n) || ev.n < 1 || ev.n > CADENCE_MAX[ev.unit]) errors.push(`${key}.every`);
    if (!['lab', 'imaging', 'visit', 'other'].includes(r.category)) errors.push(`${key}.category`);
    if (typeof r.card !== 'string' || !CARDS.includes(r.card)) errors.push(`${key}.card`);
  });
  if (allow_local && own(p, 'local_only')) {
    const loc = p.local_only;
    if (!keysEqual(loc, ['flag', 'raw']) || loc.flag !== 'LOCAL_ONLY' || !object(loc.raw)) errors.push('local_only');
    else for (const [key, seq] of Object.entries(loc.raw)) {
      if (!STEPS.includes(key) || !Array.isArray(seq) || seq.length > MAX_ITEMS || seq.some((x) => typeof x !== 'string' || length(x) > MAX_TEXT || loneSurrogate(x))) errors.push('local_only.raw');
    }
  }
  return errors;
}

export function to_shareable(p) {
  if (profile_errors(p, { allow_local: true }).length) throw new Error('invalid profile');
  return Object.fromEntries(FIELDS.map((k) => [k, copy(p[k])]));
}
function sorted(o) {
  if (Array.isArray(o)) return o.map(sorted);
  if (object(o)) return Object.fromEntries(Object.keys(o).sort().map((k) => [k, sorted(o[k])]));
  return o;
}
export function serialize(p, { include_local = false } = {}) {
  if (typeof include_local !== 'boolean') throw new Error('include_local must be boolean');
  const clean = to_shareable(p);
  if (include_local && own(p, 'local_only')) clean.local_only = copy(p.local_only);
  return JSON.stringify(sorted(clean));
}
export function deserialize(text, { allow_local = false } = {}) {
  if (typeof text !== 'string' || length(text) > 300000) throw new Error('invalid profile JSON');
  let p;
  try { p = JSON.parse(text); } catch { throw new Error('invalid profile JSON'); }
  if (profile_errors(p, { allow_local }).length) throw new Error('invalid profile');
  return p;
}

function topics(field, text) {
  const clauses = text.toLowerCase().split(/[,;.!?\n]|\bbut\b|\band\b/);
  const out = [];
  for (const [label, pattern] of RULES[field]) {
    for (const clause of clauses) {
      if (/\b(no|not|without|denies|never)\b/.test(clause)) continue;
      if (field === 'conditions' && /\b(mother|father|sister|brother|family|mom|dad)\b/.test(clause)) continue;
      if (new RegExp(`\\b(?:${pattern})\\b`).test(clause)) { out.push(label); break; }
    }
  }
  return out;
}
export function redact_free_text(field, text) {
  if (!LIST_FIELDS.includes(field) || typeof text !== 'string' || !trim(text) || length(text) > MAX_TEXT || loneSurrogate(text)) throw new Error('invalid answer');
  const tags = NONE_WORDS.includes(word(text)) ? [] : topics(field, text);
  const summary = NONE_WORDS.includes(word(text)) ? [] : (tags.length ? tags : [FALLBACK[field]]);
  return { summary: summary.slice(0, MAX_ITEMS), local_only: { flag: 'LOCAL_ONLY', raw: text } };
}
export function derive_focus(conditions, worries) {
  const out = [];
  for (const [seq, rules, field] of [[worries, WORRIES, 'worries'], [conditions, CONDITIONS, 'conditions']]) {
    if (!Array.isArray(seq)) continue;
    const text = seq.slice(0, MAX_ITEMS).filter((x) => typeof x === 'string' && length(x) <= MAX_TEXT).join(';');
    const labels = topics(field, text);
    for (const [label, , cards] of rules) if (labels.includes(label)) for (const c of cards) if (!out.includes(c)) out.push(c);
  }
  if ((Array.isArray(conditions) && conditions.length) || (Array.isArray(worries) && worries.length)) for (const c of ['records', 'timeline']) if (!out.includes(c)) out.push(c);
  return out.slice(0, 6);
}
export function start({ retain_raw = true } = {}) {
  return { version: VERSION, step: STEPS[0], profile: blank_profile({ retain_raw }), pending_due: null, ack: '', outcome: 'started' };
}
function checkState(st) {
  if (!keysEqual(st, ['version', 'step', 'profile', 'pending_due', 'ack', 'outcome']) || st.version !== VERSION || ![...STEPS, 'done'].includes(st.step) || profile_errors(st.profile, { allow_local: true }).length || (st.pending_due !== null && (!day(st.pending_due) || st.pending_due < '1901-01-01')) || typeof st.ack !== 'string' || !['started', 'answered', 'skipped', 'unclear', 'done'].includes(st.outcome)) throw new Error('invalid consult state');
  if ((st.step === 'history_date' && !st.profile.history_notes.length) || (st.step === 'reminder_repeat' && (st.pending_due === null || !st.profile.worries.length)) || (st.pending_due !== null && st.step !== 'reminder_repeat')) throw new Error('invalid consult state');
}
export function question(st) {
  checkState(st);
  if (st.step === 'done') return null;
  const i = STEPS.indexOf(st.step);
  let [text, opts] = QUESTIONS[i];
  if (st.step === 'focus') {
    const cards = derive_focus(st.profile.conditions, st.profile.worries);
    if (cards[0] === 'imaging' && cards[1] === 'labs') text = 'Your scan and test notes can come first. Does that feel right?';
    else if (cards.length) text = 'Notes tied to what you shared can come first. Does that feel right?';
    else text = 'We can keep the usual home page. Does that feel right?';
  }
  return { id: st.step, index: i + 1, total: STEPS.length, text: text + ' You can skip this.', options: copy(opts), multi: ['conditions', 'medications', 'history', 'worries'].includes(st.step), skippable: true };
}
export function validate_answer(step, answer) {
  const bad = { ok: false, value: null, raw: [], skip: false, error: 'answer' };
  if (!STEPS.includes(step) || !object(answer) || Object.keys(answer).length !== 1) return bad;
  let text = answer.text;
  const choice = answer.choice;
  let raw = [];
  if (own(answer, 'text')) {
    raw = Array.isArray(text) ? text : [text];
    if (!raw.length || raw.length > MAX_ITEMS || raw.some((x) => typeof x !== 'string' || !trim(x) || loneSurrogate(x)) || raw.reduce((n, x) => n + length(x), 0) + 2 * (raw.length - 1) > MAX_TEXT) return bad;
    text = raw.join('; ');
    if (SKIP_WORDS.includes(word(text))) return { ok: true, value: null, raw: [], skip: true, error: null };
  } else if (!own(answer, 'choice') || !['string', 'number'].includes(typeof choice)) return bad;
  const opts = QUESTIONS[STEPS.indexOf(step)][1];
  let value = null;
  if (['conditions', 'medications', 'history', 'worries'].includes(step)) {
    if (own(answer, 'choice')) {
      const match = opts.find((o) => String(o.value) === String(choice));
      if (!match) return bad;
      text = match.label;
    }
    value = redact_free_text(step === 'history' ? 'history_notes' : step, text).summary;
  } else if (['history_date', 'reminder_date'].includes(step)) {
    if (typeof text !== 'string' || !day(trim(text), step === 'history_date')) return bad;
    value = trim(text);
    if (step === 'reminder_date' && value < '1901-01-01') return bad;
  } else {
    const ordinals = [['1', 'one', 'first'], ['2', 'two', 'second'], ['3', 'three', 'third']];
    for (let i = 0; i < opts.length; i++) {
      const o = opts[i];
      const matches = own(answer, 'choice') ? (choice === o.value || (typeof choice === 'string' && choice === String(o.value))) : ([word(o.label), String(o.value)].includes(word(text)) || ordinals[i].includes(word(text)));
      if (matches) { value = o.value; break; }
    }
    if (value === null) return bad;
  }
  return { ok: true, value, raw: raw.slice(), skip: false, error: null };
}
function next(st) {
  let i = STEPS.indexOf(st.step) + 1;
  while (i < STEPS.length) {
    const step = STEPS[i];
    const p = st.profile;
    if ((step === 'history_date' && !p.history_notes.length) || (step === 'reminder_date' && !p.worries.length) || (step === 'reminder_repeat' && st.pending_due === null)) { i++; continue; }
    break;
  }
  st.step = i < STEPS.length ? STEPS[i] : 'done';
  return st;
}
export function transition(st, event) {
  checkState(st);
  const out = copy(st);
  const step = st.step;
  const p = out.profile;
  if (step === 'done') return out;
  if (!object(event) || !['answer', 'skip'].includes(event.type)) return { ...out, ack: UNCLEAR, outcome: 'unclear' };
  const skip = event.type === 'skip' && keysEqual(event, ['type']);
  const parsed = event.type === 'answer' ? validate_answer(step, Object.fromEntries(Object.entries(event).filter(([k]) => k !== 'type'))) : { ok: skip, skip };
  if (!parsed.ok) return { ...out, ack: UNCLEAR, outcome: 'unclear' };
  if (skip || parsed.skip) {
    if (step === 'focus') p.focus_cards = [];
    if (['reminder_date', 'reminder_repeat'].includes(step)) out.pending_due = null;
    out.ack = SKIP_ACK; out.outcome = 'skipped';
    return next(out);
  }
  const val = parsed.value;
  if (own(p, 'local_only') && parsed.raw.length) p.local_only.raw[step] = parsed.raw;
  if (['conditions', 'medications', 'history', 'worries'].includes(step)) p[step === 'history' ? 'history_notes' : step] = val;
  else if (step === 'history_date') p.history_notes = [...p.history_notes.slice(0, MAX_ITEMS - 1), `Event year: ${val.slice(0, 4)}`];
  else if (step === 'tone') p.comfort.tone = val;
  else if (step === 'reading') p.comfort.reading_level = val;
  else if (step === 'focus') p.focus_cards = val === 'yes' ? derive_focus(p.conditions, p.worries) : [];
  else if (step === 'reminder_date') out.pending_due = val;
  else if (step === 'reminder_repeat') {
    const focus = derive_focus(p.conditions, p.worries);
    const card = focus[0] || 'records';
    p.reminders = [{ title: 'Sort my health notes', due: out.pending_due, every: { n: val === 'yearly' ? 12 : 1, unit: val === 'weekly' ? 'w' : 'm' }, category: { labs: 'lab', imaging: 'imaging', visit: 'visit' }[card] || 'other', card, worry: p.worries[0] }];
    out.pending_due = null;
  }
  out.ack = ACKS[step]; out.outcome = 'answered';
  next(out);
  checkState(out);
  return out;
}
/** Same protocol as Python; array returns mirror its tuples. */
export function consult_script() {
  return {
    source: 'onboard_profile_v1',
    opening: () => OPENING, closing: () => CLOSING,
    start: () => start({ retain_raw: false }), question,
    answer(st, { text = null, choice = null } = {}) {
      const out = transition(st, { type: 'answer', ...(choice === null ? { text } : { choice }) });
      return [out, out.ack, out.outcome];
    },
    skip(st) { const out = transition(st, { type: 'skip' }); return [out, out.ack]; },
    profile(st) { checkState(st); return to_shareable(st.profile); },
  };
}
