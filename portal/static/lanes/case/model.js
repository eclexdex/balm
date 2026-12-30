/* BALM Case model (pure helpers — no DOM, no fetch).
 * Mirrors balm/lanes/case/engine.py so bad input never leaves the browser
 * and honest state labels match the server word for word. The nine steps
 * are the V4 spine (reference/design/V4-merged.html STEPS), generic copy. */

export const STEPS = Object.freeze([
  { n: 1, key: 'gather', title: 'Add your records', short: 'Add records' },
  { n: 2, key: 'plan', title: 'Approve the reading plan', short: 'Approve the plan' },
  { n: 3, key: 'swarm', title: 'Agents read every record', short: 'Agents read' },
  { n: 4, key: 'standardize', title: 'Check a few translations', short: 'Check translations' },
  { n: 5, key: 'observe', title: 'What the records show', short: 'What records show' },
  { n: 6, key: 'research', title: 'What studies say', short: 'What studies say' },
  { n: 7, key: 'infer', title: 'How the pieces fit', short: 'How it fits' },
  { n: 8, key: 'prepare', title: 'Get ready for the doctor', short: 'Doctor visit prep' },
  { n: 9, key: 'watch', title: 'Keep watching', short: 'Keep watching' },
]);

export const STATUSES = Object.freeze(['active', 'gate', 'halted', 'closed']);
export const STEP_STATES = Object.freeze(['todo', 'active', 'done', 'needs']);
export const LINK_KINDS = Object.freeze(['blob', 'imaging', 'labs', 'genomics', 'swarm', 'library', 'records', 'visit']);

/** Plain names for the kinds of record a step can point at (the ids stay on
 * the wire; people never have to read "blob"). */
export const LINK_KIND_LABELS = Object.freeze({
  blob: 'A stored file',
  imaging: 'Imaging study',
  labs: 'Lab result',
  genomics: 'DNA/RNA file',
  swarm: 'Swarm review',
  library: 'Library reference',
  records: 'Records document or entry',
  visit: 'Visit',
});
export function linkKindLabel(kind) {
  return LINK_KIND_LABELS[kind] || String(kind || 'Record');
}

/** One linked record as a person reads it: {title, kind, date, linked, found,
 * href}. Its title, its kind and its day in plain words; never the id of what
 * it points at, and never a field or a code. The server says these with the
 * case (`runtime.links`, by link id). Without it (an older reply, or a
 * runtime that could not be worked out) the page has only the name the person
 * gave the link, its kind and the day it was linked.
 * `date` is the record's own day, `linked` the day it was linked (ISO days). */
export function linkView(link, runtime) {
  const l = link || {};
  const seen = (runtime && runtime.links && runtime.links[l.id]) || null;
  const kind = (seen && seen.kind_words) || LINK_KIND_LABELS[l.kind] || 'Record';
  const refId = String(l.ref_id ?? '');
  let title = String((seen && seen.title) || l.label || '').replace(/\s+/g, ' ').trim();
  if (!title || (refId && title === refId)) title = '';
  return {
    title: title && title !== kind ? title : 'No name given',
    kind,
    date: (seen && seen.date) || '',
    linked: (seen && seen.linked_on) || String(l.created || '').slice(0, 10),
    found: seen ? seen.found !== false : null,
    href: (seen && seen.href) || '',
  };
}

/** Where each step is done when the server sent no runtime with the case (an
 * older reply): the work happens in the other cards. With a runtime, each
 * step carries its own `where`. Step 8 is the sheet on this page. */
export const STEP_WHERE = Object.freeze({
  1: [['Records', '/app/records'], ['Imaging', '/app/imaging'], ['Labs', '/app/labs']],
  2: [['Swarm review', '/app/swarm']],
  3: [['Swarm review', '/app/swarm']],
  4: [['Labs', '/app/labs'], ['Records', '/app/records']],
  5: [['Insights', '/app/insights']],
  6: [['Library', '/app/library']],
  7: [['Swarm review', '/app/swarm']],
  8: [],
  9: [['Care watch', '/app/watch']],
});
export function stepWhere(n) {
  return (STEP_WHERE[n] || []).map(([label, href]) => ({ label, href }));
}

/* ------------------------------------------------------------ the runtime
 * Since 2026-11-10 the server checks every step against what is in the
 * person's cards and sends the result with the case (`runtime`). These
 * helpers turn it into what the page shows, and fall back to the steps as
 * the person last marked them when a reply carries no runtime. */

export const RT_WORDS = Object.freeze({
  done: 'done', in_progress: 'in progress', not_started: 'not started',
});
const MARK_TO_STATUS = { done: 'done', active: 'in_progress', needs: 'in_progress', todo: 'not_started' };

/** One step as the page shows it: {n, status, by ('balm'|'you'), marked,
 * waiting, needs[], evidence[], stale[], where[], balm, checked}. `checked`
 * is false when the server sent no runtime: the status is then the person's
 * own last mark and nothing was checked. */
export function stepView(detail, n) {
  const rt = detail && detail.runtime;
  const hit = rt && Array.isArray(rt.steps) ? rt.steps.find((s) => s.n === n) : null;
  if (hit) {
    return {
      n, status: hit.status, by: hit.by, marked: hit.marked || null,
      waiting: Boolean(hit.waiting_on_you), needs: hit.needs || [], evidence: hit.evidence || [],
      stale: hit.stale || [], where: hit.where || [], balm: hit.balm || null, checked: true,
    };
  }
  const row = ((detail && detail.steps) || []).find((s) => s.n === n) || { state: 'todo' };
  return {
    n, status: MARK_TO_STATUS[row.state] || 'not_started', by: row.state === 'todo' ? 'balm' : 'you',
    marked: row.state === 'todo' ? null : row.state, waiting: row.state === 'needs',
    needs: [], evidence: [], stale: [], where: stepWhere(n), balm: null, checked: false,
  };
}

/** The first step that is not done (9 when all are). */
export function currentStep(detail) {
  const rt = detail && detail.runtime;
  if (rt && rt.current_step) return rt.current_step;
  return deriveCurrentStep((detail && detail.steps) || []);
}

/** Rail class for a step view: done | needs (waiting on the person, or
 * something changed since it was done) | running | ''. */
export function railClassOf(view) {
  if (view.status === 'done') return 'done';
  if (view.waiting || view.stale.length) return 'needs';
  if (view.status === 'in_progress') return 'running';
  return '';
}

/** Stepbar segment class: done | cur | run | ''. */
export function segClassOf(view, isCurrent) {
  if (view.status === 'done') return 'done';
  if (isCurrent) return 'cur';
  if (view.status === 'in_progress') return 'run';
  return '';
}

/** The small line under a step's title on the rail. */
export function stepLine(view) {
  if (view.by === 'you' && view.checked) {
    const word = { done: 'done', active: 'in progress', needs: 'needs a person', todo: 'not started' }[view.marked]
      || RT_WORDS[view.status];
    return `${word} · marked by you`;
  }
  if (!view.checked) {
    return { done: 'done', active: 'in progress', needs: 'needs a person' }[view.marked] || 'not started';
  }
  if (view.stale.length) return 'needs another look';
  if (view.status === 'in_progress') {
    const left = view.needs.length;
    return left ? `in progress · ${left} thing${left === 1 ? '' : 's'} left` : 'in progress';
  }
  return RT_WORDS[view.status] || String(view.status || '');
}

/** Whose words a sheet line is, as the page prints it. */
export function originWords(line) {
  if (line && line.edited) return 'edited by you';
  const base = { you: 'your own words', record: 'from your records', ai: 'drafted by AI' }[line && line.origin]
    || 'from your records';
  return line && line.tightened ? `${base}, wording shortened by AI` : base;
}

/** The sections of a self-written sheet, in print order. */
export const SHEET_SECTIONS = Object.freeze([
  ['question', 'The question'],
  ['happened', 'What happened'],
  ['medicines', 'Current medicines'],
  ['results', 'Key results and images'],
  ['review', 'What the AI review concluded'],
  ['missing', 'What is still missing'],
  ['own', 'In your own words'],
]);

/** "9 lines: 2 from your records, 7 in your own words, 0 drafted by AI · 4
 * sources · reading level: grade 5.7 (estimate)". */
export function sheetFootLine2(m) {
  const c = (m && m.counts) || {};
  const grade = m && m.reading_grade != null ? `grade ${m.reading_grade} (estimate)` : 'not enough text yet';
  const n = c.lines || 0;
  const src = c.sources || 0;
  return `${n} line${n === 1 ? '' : 's'}: ${c.records || 0} from your records, ${c.yours || 0} in your own words, `
    + `${c.ai || 0} drafted by AI · ${src} source${src === 1 ? '' : 's'} · reading level: ${grade}`;
}

/** Consent switch names as the Account card shows them (scope id -> title). */
export const CONSENT_NAMES = Object.freeze({
  store: 'Keep my records in BALM',
  ai_processing: 'Let the built-in AI help read my records',
  literature: 'Search medical literature for my questions',
  swarm: 'Run a Swarm review of my records',
  share_clinician: 'Let a clinician see my shared records',
});

/** How a line on the sheet is backed, in words a doctor and a patient can
 * both read (the raw ids stay available as a tooltip). */
export function citeLabel(f) {
  const refs = Array.isArray(f && f.refs) ? f.refs : [];
  const conf = f && f.confidence;
  if (conf === 'patient-verified') return 'from your own note';
  if (conf === 'records-backed') {
    return `backed by ${refs.length} linked record${refs.length === 1 ? '' : 's'}`;
  }
  if (conf === 'no-evidence') return 'no linked record yet';
  return String(conf || '');
}

/** "1 finding · 2 sources · reading level: grade 6.4 (estimate)". */
export function sheetFootLine(m) {
  const counts = (m && m.counts) || {};
  const f = counts.findings != null ? counts.findings : 0;
  const src = counts.sources != null ? counts.sources : 0;
  const grade = m && m.reading_grade != null ? `grade ${m.reading_grade} (estimate)` : 'not enough text yet';
  return `${f} finding${f === 1 ? '' : 's'} · ${src} source${src === 1 ? '' : 's'} · reading level: ${grade}`;
}

export const TITLE_MAX = 200;
export const CONDITION_MAX = 300;
export const NOTE_MAX = 20000;
export const QUESTION_MAX = 500;
export const RELEASE_PHRASE = 'SHARE';

/** Plain-language step copy, mirroring engine.STEPS[*].plain (4th-grade
 * reading level; used when the API payload is not at hand). */
export const PLAIN = Object.freeze({
  1: 'Put your scans, lab reports and notes into BALM. Everything stays in your own locked account.',
  2: 'BALM lists which records it will read and in what order. You say yes or change the plan first.',
  3: 'A team of reading agents goes through the records you picked. Each one must point to the exact record it used.',
  4: 'Medical words are turned into standard codes. BALM shows you the tricky ones to check. You have the final word.',
  5: 'The facts from your records, written in plain words. Nothing is added that is not in a record.',
  6: 'What published studies say about these findings, from the local library search. Studies do not decide your care.',
  7: 'How the facts fit together, with how sure BALM is about each part. Unsured parts are marked, not hidden.',
  8: 'Build a one-page visit sheet: what was found, what is still unknown, and your questions. You choose what goes on it.',
  9: 'BALM keeps an eye on new results for this case and tells you when something new shows up.',
});

/** Honest status label (server word-for-word mirror). */
export function statusLabel(s) {
  return { active: 'active', gate: 'waiting on you', halted: 'halted', closed: 'closed' }[s] || String(s || '');
}

/** Badge tone for a case status — honest, never celebratory. */
export function statusTone(s) {
  return { active: 'run', gate: 'hold', halted: 'fail', closed: 'pass' }[s] || '';
}

/** Can the person change this case at all? (server MUTABLE_STATUSES) */
export function mutable(s) {
  return s === 'active' || s === 'gate';
}

/** First step not done; 9 when everything is done (frontier, V4 spirit). */
export function deriveCurrentStep(stepStates) {
  const by = {};
  for (const s of Array.isArray(stepStates) ? stepStates : []) by[s.n] = s.state;
  for (let n = 1; n <= 9; n += 1) if (by[n] !== 'done') return n;
  return 9;
}

/** V4 .stepbar segments: one <i> class per step (done/cur/run — V4 has no
 * needs segment, so a needs-step renders as the current one). */
export function segClass(stepStates, n) {
  const st = {};
  for (const s of Array.isArray(stepStates) ? stepStates : []) st[s.n] = s.state;
  const cur = deriveCurrentStep(stepStates);
  const state = st[n] || 'todo';
  if (state === 'done') return 'done';
  if (n === cur) return 'cur';
  if (state === 'active') return 'run';
  return '';
}

/** Rail item class: 'done' | 'needs' | 'running' | '' (V4 li states). */
export function railClass(stepStates, n) {
  const st = {};
  for (const s of Array.isArray(stepStates) ? stepStates : []) st[s.n] = s.state;
  const state = st[n] || 'todo';
  if (state === 'done') return 'done';
  if (state === 'needs') return 'needs';
  if (state === 'active') return 'running';
  return '';
}

/** Plain-language honest line for a whole case status (halted showpiece). */
export function statusLine(c) {
  if (!c) return '';
  if (c.status === 'halted') {
    const why = c.halt_reason ? ` Reason given: “${c.halt_reason}”.` : '';
    return `This case is halted. Nothing can be added, changed or shared until you resume it.${why}`;
  }
  if (c.status === 'gate') return 'This case is waiting on you. One of the steps needs a person.';
  if (c.status === 'closed') return 'This case is closed. It stays as an honest record; nothing in it can change.';
  return 'This case is active.';
}

/** Validate inputs client-side (mirror engine.check_*). */
export function okTitle(t) {
  const s = String(t || '').trim();
  return s.length >= 1 && s.length <= TITLE_MAX;
}
export function okCondition(c) {
  return c == null || String(c).trim().length <= CONDITION_MAX;
}
export function okNote(b) {
  const s = String(b || '').trim();
  return s.length >= 1 && s.length <= NOTE_MAX;
}
export function okRefId(r) {
  return /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(String(r || '').trim());
}
export function okStepN(n) {
  return Number.isInteger(Number(n)) && Number(n) >= 1 && Number(n) <= 9;
}

/** Parse the questions / next-steps editor textarea -> lines (deduped,
 * non-empty, capped). Returns {lines, bad} so the page shows rejects. */
export function parseLines(text, cap, perMax) {
  const out = [];
  const bad = [];
  let long = 0;   // lines over perMax characters
  let over = 0;   // lines past the first `cap`
  for (const raw of String(text || '').split('\n')) {
    const s = raw.trim();
    if (!s) continue;
    if (s.length > perMax) { bad.push(s.slice(0, 40)); long += 1; continue; }
    if (out.includes(s)) continue;          // the same line twice is one line, nothing is lost
    if (out.length >= cap) { bad.push(s.slice(0, 40)); over += 1; continue; }
    out.push(s);
  }
  return { lines: out, bad, long, over };
}

/** Why the typed lines cannot all go on the sheet, in words, or '' when
 * they can (ERRATA E41: the 13th question was dropped without a word, and
 * 13 short ones were blamed on a long line). `what` names them ("questions"). */
export function linesProblem(parsed, what, cap, perMax) {
  if (parsed.over) {
    return `At most ${cap} ${what} fit on the sheet. Take some out, or join two into one; nothing was saved.`;
  }
  if (parsed.long) {
    return `One of your ${what} is longer than ${perMax} characters — short lines read better on a printed page. Nothing was saved.`;
  }
  return '';
}

/** Flesch–Kincaid grade estimate (spine-shell doctor-sheet.js port, same
 * as the server's engine.reading_grade) — for the editor's live preview. */
export function countSyllables(word) {
  let w = String(word || '').toLowerCase().replace(/[^a-z]/g, '');
  if (!w) return 0;
  if (w.length <= 3) return 1;
  w = w.replace(/(?:[^laeiouy]es|ed|[^laeiouy]e)$/, '').replace(/^y/, '');
  const m = w.match(/[aeiouy]{1,2}/g);
  return Math.max(1, m ? m.length : 1);
}

export function readingGrade(text) {
  const s = String(text || '').trim();
  if (!s) return null;
  const clean = s.replace(/\d+(\.\d+)?/g, 'num').replace(/[()“”"]/g, ' ');
  const sentences = Math.max(1, (clean.match(/[.!?](\s|$)/g) || []).length);
  const words = clean.split(/\s+/).filter((w) => /[a-z]/i.test(w));
  if (!words.length) return null;
  let syl = 0;
  for (const w of words) syl += countSyllables(w);
  const g = 0.39 * (words.length / sentences) + 11.8 * (syl / words.length) - 15.59;
  return Math.round(Math.min(20, Math.max(-3, g)) * 10) / 10;
}

/** Live sheet preview from case state + editor inputs (server remains the
 * source of truth once the draft is built). Mirrors engine.build_sheet. */
export function previewSheet(c, steps, links, notes, questions, nextSteps) {
  const st = {};
  for (const s of Array.isArray(steps) ? steps : []) st[s.n] = s;
  const lk = {};
  for (const l of Array.isArray(links) ? links : []) {
    (lk[l.step_n] = lk[l.step_n] || []).push(l);
  }
  const cited = [];
  const uncited = [];
  for (const spec of STEPS) {
    const s = st[spec.n];
    if (!s || s.state !== 'done') continue;
    if (spec.key !== 'observe' && spec.key !== 'infer') continue;
    const refs = (lk[spec.n] || []).map((l) => `${l.kind}:${l.ref_id}`);
    const text = (s.note || '').trim() || `Step ${spec.n} (${spec.short}) is complete.`;
    const entry = { text, refs, confidence: refs.length ? 'records-backed' : 'no-evidence' };
    (refs.length ? cited : uncited).push(entry);
  }
  for (const nt of Array.isArray(notes) ? notes : []) {
    if (!nt.on_sheet) continue;
    cited.push({ text: nt.body, refs: [`note:${nt.id}`], confidence: 'patient-verified' });
  }
  const missing = [];
  for (const spec of STEPS) {
    const s = st[spec.n] || { state: 'todo' };
    if (s.state === 'needs') missing.push(`Step ${spec.n} is waiting on you: ${spec.title}.`);
    else if (s.state !== 'done' && (spec.key === 'gather' || spec.key === 'observe')) {
      missing.push(`Step ${spec.n} is not finished: ${spec.title}.`);
    }
  }
  const corpus = [c && c.condition ? `Condition tracked: ${c.condition}.` : '']
    .concat(cited.map((f) => f.text), uncited.map((f) => f.text), questions, nextSteps)
    .filter(Boolean).join(' ');
  const srcRefs = new Set();
  for (const f of cited) for (const r of f.refs) srcRefs.add(r);
  return {
    title: (c && c.title) || 'Visit sheet',
    cited, uncited, missing,
    questions: questions.slice(),
    nextSteps: nextSteps.slice(),
    reading_grade: readingGrade(corpus),
    counts: {
      findings: cited.length + uncited.length,
      cited: cited.length,
      uncited: uncited.length,
      sources: srcRefs.size,
    },
  };
}

/** Consent-409 detector so the page can explain the gate in plain words. */
export function isConsentBlock(err) {
  return Boolean(err) && err.code === 'consent_required';
}

/** Honest degrade copy for a failed API call (never raw machine text). Each
 * kind of failure says what actually happened: a missing consent, a refused
 * change, something that was not found, an entry that was not accepted — and
 * only a real outage says the service could not be reached. */
export function degradeMessage(err) {
  if (isConsentBlock(err)) {
    const name = CONSENT_NAMES[err.message] || 'the consent this needs';
    return `This needs your OK first. Open Account, then Consents, and turn on “${name}”.`;
  }
  const code = err && err.code;
  if (code === 'conflict') return err.message || 'That change is not allowed for this case right now.';
  if (code === 'not_found') {
    return 'BALM could not find that. If you entered a record ID, check it and try again. Nothing was changed.';
  }
  if (code === 'bad_request') {
    return 'That was not accepted. Check what you entered and try again. Nothing was changed.';
  }
  if (code === 'rate_limited') return 'Too many tries in a short time. Wait a moment and try again.';
  if (code === 'ai_timeout') return 'The AI took too long to answer. Nothing was changed. You can try again.';
  if (code === 'ai_truncated') return 'The AI’s answer was cut off. Nothing was changed. You can try again.';
  if (code === 'ai_unavailable') return 'The AI could not be reached just now. Nothing was changed.';
  if (code === 'run_state') return err.message || 'That review cannot be changed right now.';
  return 'The case service could not be reached. What is shown is what was saved — nothing is guessed.';
}
