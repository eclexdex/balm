/* BALM onboarding interview: the questions, with a typed and a spoken way to answer.
 *
 * Mount: `export default { mount(el, ctx), unmount() }` (CONTRACT §7 page shape), or
 * `createConsult(rootEl, opts)` for a host (app.js createOnboarding). Talks ONLY to this
 * BALM server:
 *   POST /api/onboard/turn      one turn (balm/core/onboard_voice.py h_turn). A turn with no
 *                               session picks the saved consult up where it stopped.
 *   GET  /api/onboard/progress  the person's own words and the draft entries built from them
 *   POST /api/onboard/drafts    {claim} before saving ticked entries (only what the server
 *                               hands back is saved, so two windows never save one twice),
 *                               {release} when a card save failed, {decisions} for the rest
 *   and, for each claimed draft, that card's OWN route:
 *   POST /api/meds/meds · POST /api/records/items (problem, allergy) · POST /api/visit/visits
 *   (the microphone, onboard_mic.js: GET /api/onboard/voice, POST /api/onboard/transcribe)
 *
 * Rules this file keeps (pinned by tests/js/onboard_consult.test.js):
 *  - Typing always works. The microphone is offered only when the server says speech is
 *    available; spoken words land in the answer box and are sent only when the person
 *    presses Send. The browser's own speech recognition is never used.
 *  - What the person typed is never dropped silently and never saved silently: at the end
 *    every medicine, health problem and past event they named is listed in their own words,
 *    and only the ones they leave ticked are saved, each through its card's own route.
 *  - The page says what really happens to an answer: it is sent to this BALM server and
 *    saved with the account until getting started is finished. When the server reports that
 *    it is NOT saving (reply.saved false), the page says that instead.
 *  - Leaving and coming back resumes: the server returns the question the person was on.
 *  - An emergency notice the server sends for an answer (Ask's fixed rules) is shown first, as an
 *    alert with the numbers to call, in the questions and again at the top of the review.
 *  - No innerHTML, no inline styles/handlers, no storage APIs, no direct fetch: all network
 *    goes through the kit api() (same-origin, CSRF).
 */
import { api as kitApi, h as kitH } from '../kit/balm.js';
import { mountMic } from './onboard_mic.js';

/* ------------------------------------------------------------------ copy (4th grade) */

export const COPY = Object.freeze({
  title: 'A few short questions',
  intro: 'Answer in your own words. You can skip any one.',
  skipAll: 'Skip all of this',
  skipAllTitle: 'Skip these questions?',
  skipAllBody: 'BALM will use its normal setup. You can change things later in your account.',
  skipAllYes: 'Yes, skip',
  skipAllNo: 'Stay here',
  progress: (i, n) => `Question ${i} of ${n}`,
  progressDone: 'All questions done',
  answerLabel: 'Your answer',
  placeholder: 'Type here',
  send: 'Send',
  skip: 'Skip this one',
  back: 'Go back',
  startOver: 'Start over',
  startOverTitle: 'Start the questions over?',
  startOverBody: 'This clears what you have typed so far.',
  startOverYes: 'Yes, start over',
  startOverNo: 'Keep my answers',
  hint: 'Type your answer in the box. Then press Send.',
  hintPick: 'Pick one. Or type your answer in the box.',
  hintDate: 'Pick a day. Or type the date in the box.',
  hintEmpty: 'Type an answer first. Or press Skip this one.',
  datePick: 'Or pick a day',
  thinking: 'Thinking. Please wait.',
  noted: 'I wrote down: ',
  notSaved: 'BALM is not saving these answers. If you close this page, you will start again. To save them, turn on storage in your Account.',
  expired: 'This chat timed out. Let us pick it up again.',
  network: 'We can not reach BALM right now. Please try again.',
  tooLong: 'That is too long. Try a shorter answer.',
  retry: 'Try again',
  doneTitle: 'Here is what you told me',
  doneNone: 'You did not add any notes. That is okay.',
  keepTitle: 'Keep these in your BALM?',
  keepBody: 'Tick the ones to keep. Each one is saved to the card named next to it. You can change it there at any time. The rest is thrown out when you finish getting started.',
  keepBtn: 'Save the ticked ones and go on',
  goOn: 'Looks good, go on',
  keepSaving: 'Saving the ones you chose.',
  keepFailed: 'Some of these could not be saved. Fix them or clear the tick. Then try again.',
  keepNeedsDate: 'Pick the day for this visit. Or clear the tick.',
  keepNeedsText: 'Type a name here. Or clear the tick.',
  keepError: 'This one could not be saved. Try again, or clear the tick.',
  keepStale: 'This list changed in another window. Load this page again.',
  keepElsewhere: 'This one is saved. It was saved in a second tab.',
  reading: 'BALM is reading your answers. One moment.',
  readFailed: 'BALM could not read your answers. Please try again.',
  readByRules: 'BALM split your answers where you put a comma or a new line. Check each one, fix the words if you need to, and tick the ones to keep.',
  readNoAi: 'BALM can do this better with its own AI. It runs on BALM\'s own computers, and nothing is sent anywhere else. To use it, turn on AI processing in your Account, under Consents. Then open this page again.',
  keepTick: 'Keep this one',
  keepText: 'What to save',
  saving: 'One moment.',
  saved: 'All set.',
  saveFailed: 'We could not go on yet. Your answers are still here. Please try again.',
  visitDate: 'Day of this visit',
  visitYear: (y) => `You said ${y}. Pick the day.`,
  where: Object.freeze({ medicine: 'This one goes to your Medications card', problem: 'This one goes to your Records card', allergy: 'This allergy goes to your Records card', visit: 'This one goes to your Visits card' }),
  savedTo: Object.freeze({ medicine: 'It is now in your Medications card.', problem: 'It is now in your Records card.', allergy: 'It is now in your Records card, as an allergy.', visit: 'It is now in your Visits card.' }),
  fields: Object.freeze({
    conditions: 'Health problems', medications: 'Medicines', history: 'Past events', history_date: 'When that was',
    worries: 'What weighs on you', comfort: 'How BALM talks to you',
  }),
  tone: Object.freeze({ plain: 'Plain words', clinical: 'Medical words are OK' }),
  call911: 'Call 911',
  call988: 'Call or text 988',
  callPoison: 'Poison Control 1-800-222-1222',
});
/* What an emergency notice says first when the server sends no headline (it always does). */
const EMERGENCY_HEAD = 'If this is happening now, call 911 right away.';

/* The questions whose answers are the person's own words (shown back at the end). */
const SAID_ORDER = Object.freeze(['conditions', 'medications', 'history', 'history_date', 'worries']);
/* A kept draft goes to its card through that card's own route. */
const DRAFT_ROUTE = Object.freeze({ medicine: '/api/meds/meds', problem: '/api/records/items', allergy: '/api/records/items', visit: '/api/visit/visits' });
const DRAFT_MAX = Object.freeze({ medicine: 200, problem: 512, allergy: 512, visit: 300 });
/* A typed answer is kept whole up to this (the server's ANSWER_MAX). */
const ANSWER_MAX = 20000;
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/* A strength as people write one: "5 mg", "1,000 mg", ".5 mg", "2 puffs", "2,000 IU", "2.5-5 mg",
 * "1/2 tablet", "5/325 mg". It never starts after a "/": "5/325 mg" is not "325 mg". */
const STRENGTH = /(?<![\p{L}\p{N}.,/])(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:\s*(?:-|–|to|\/)\s*(?:\d+(?:[.,]\d+)*|[.,]\d+))?\s*(?:mcg|mg|µg|μg|ug|g|kg|ml|l|iu|units?|meq|%|puffs?|drops?|sprays?|tablets?|tabs?|capsules?|caps?|pills?)(?:\s*\/\s*(?:\d+(?:[.,]\d+)?\s*)?(?:mcg|mg|g|kg|ml|l|hr|hour|h|day|dose|actuation|spray|tablet))?(?![\p{L}\p{N}])/iu;
/* A number of its own in the words before a strength: "1 1/2 tablets", "1 000 mg", "2 x 500 mg",
 * "1 or 2 tablets", "half a 10 mg tablet". It may be part of the dose, so those words are not
 * split. A number written into a name ("B12", "Omega-3") is not one. */
const NUMBER_BEFORE = /(?:^|[\s(])(?:[\d.,/]*[\d\p{No}]|(?:half|quarter|one|two|three|four|five|six)(?![\p{L}\p{N}]))/iu;
/* Where a reason starts: "for my sugar". */
const REASON = /(^|\s)for\s/iu;
const tidyName = (s) => s.replace(/[\s,;:(\-–—]+$/u, '').trim();
const tidyRest = (s) => s.replace(/^[\s,;:)\-–—]+/u, '').replace(/[\s,;:.]+$/u, '').trim();

/** A kept medicine in the card's own fields (ERRATA E41): the words before its strength or
 *  reason are the name, the strength the dose, what follows how often, and "for ..." the
 *  notes. Every word is kept. With no clear name, two strengths (a combination), or a number
 *  of its own before the strength ("1 1/2 tablets"), all the words stay the name. Never a
 *  start day: nobody was asked when they started it. */
export function medicineBody(words) {
  const whole = { name: words };
  const m = STRENGTH.exec(words);
  if (m && (STRENGTH.test(words.slice(m.index + m[0].length)) || NUMBER_BEFORE.test(words.slice(0, m.index)))) return whole;
  const r = REASON.exec(words);
  const why = r ? r.index + r[1].length : -1;
  const cut = Math.min(m ? m.index : Infinity, why >= 0 ? why : Infinity);
  if (cut === Infinity) return whole;
  const name = tidyName(words.slice(0, cut));
  if (!name) return whole;
  const body = { name };
  if (m && m.index === cut) {
    body.dose = m[0];
    const after = words.slice(cut + m[0].length);
    const r2 = REASON.exec(after);
    const at = r2 ? r2.index + r2[1].length : after.length;
    const schedule = tidyRest(after.slice(0, at));
    const notes = tidyRest(after.slice(at));
    if (schedule) body.schedule = schedule;
    if (notes) body.notes = notes;
  } else {
    body.notes = tidyRest(words.slice(cut));
  }
  return body;
}

/** The body a card's own create route takes for one kept draft (null = not ready to save). */
export function draftBody(kind, text, date) {
  const words = String(text || '').trim();
  if (!words) return null;
  if (kind === 'medicine') return medicineBody(words);
  if (kind === 'problem') return { kind: 'problem', display: words };
  if (kind === 'allergy') return { kind: 'allergy', display: words };
  if (kind === 'visit') return ISO_DAY.test(String(date || '')) ? { visit_date: date, reason: words } : null;
  return null;
}

/* ------------------------------------------------------------------ consult controller */

/** createConsult(root, {api, h, ui, nav, onDone(profile), onSkip(), env, hideSkipAll}) -> controller.
 *  env defaults to globalThis (navigator, document, AudioContext, ...). */
export function createConsult(root, opts = {}) {
  const api = opts.api || kitApi;
  const h = opts.h || kitH;
  const env = opts.env || globalThis;
  const ui = opts.ui || null;

  const s = {
    session: null, question: null, progress: null, profile: {}, done: false,
    busy: false, destroyed: false, saved: true, said: {}, drafts: [], rows: [], history: [],
    keepsLoading: false, keepsFailed: false, keepsGen: 0, keeping: false,
    aiOff: false, emergency: null,
  };

  /* ---------- DOM ---------- */
  const uid = Math.random().toString(36).slice(2, 8);
  const titleId = `onb-consult-title-${uid}`;
  const inputId = `${titleId}-answer`;
  const hintId = `${titleId}-hint`;
  const dateId = `${titleId}-date`;
  const dots = h('span', { class: 'onb-dots', 'aria-hidden': 'true' });
  const count = h('span', { class: 'onb-count' });
  const status = h('p', { class: 'onb-status', role: 'status', 'aria-live': 'polite' });
  const saveNote = h('p', { class: 'callout honest onb-save-note', role: 'status', hidden: true });
  const log = h('div', { class: 'ask-log onb-log', role: 'log', 'aria-live': 'polite', 'aria-label': 'Questions and answers' });
  const options = h('div', { class: 'qopts onb-options', role: 'group', 'aria-label': 'Choices' });
  const hint = h('p', { class: 'onb-hint', id: hintId }, COPY.hint);
  const input = h('textarea', { id: inputId, class: 'textarea onb-input', rows: '2', autocomplete: 'off', maxlength: String(ANSWER_MAX), placeholder: COPY.placeholder, 'aria-describedby': hintId });
  const sendBtn = h('button', { class: 'btn primary onb-send', type: 'submit' }, COPY.send);
  const form = h('form', { class: 'onb-form' },
    h('label', { class: 'sr-only', for: inputId }, COPY.answerLabel), input, sendBtn);
  const dateInput = h('input', { id: dateId, class: 'input onb-date', type: 'date' });
  const dateRow = h('p', { class: 'onb-date-row', hidden: true }, h('label', { for: dateId }, COPY.datePick), dateInput);
  const micSlot = h('div', { class: 'onb-mic-slot' });
  const skipBtn = h('button', { class: 'btn quiet onb-skip', type: 'button' }, COPY.skip);
  const backBtn = h('button', { class: 'btn quiet onb-back', type: 'button' }, COPY.back);
  const overBtn = h('button', { class: 'linkbtn onb-start-over', type: 'button', hidden: true }, COPY.startOver);
  const skipAllBtn = h('button', { class: 'linkbtn onb-skip-all', type: 'button' }, COPY.skipAll);
  const actions = h('div', { class: 'cluster onb-actions' }, backBtn, skipBtn, overBtn);
  const doneBox = h('div', { class: 'panel onb-done', hidden: true });
  const panel = h('section', { class: 'stage-inner onb-consult', 'aria-labelledby': titleId },
    opts.hideSkipAll ? null : h('p', { class: 'cluster onb-own-skip' }, skipAllBtn),
    h('h1', { class: 'stage-title', id: titleId }, COPY.title),
    h('p', { class: 'muted onb-intro' }, COPY.intro),
    h('p', { class: 'cluster onb-progress' }, dots, count),
    saveNote,
    log,
    options,
    hint,
    form,
    dateRow,
    micSlot,
    actions,
    status,
    doneBox);

  const mic = mountMic(micSlot, { api, h, env, input });

  function setHidden(node, hidden) { if (hidden) node.setAttribute('hidden', ''); else node.removeAttribute('hidden'); }
  function setDisabled(node, off) { if (off) node.setAttribute('disabled', ''); else node.removeAttribute('disabled'); }
  function setText(node, text) { node.textContent = String(text); }

  function addMsg(who, text, cls) {
    const node = h('div', { class: cls || `msg ${who}` }, h('p', null, text));
    log.appendChild(node);
    s.history.push({ who, text: String(text) });
    if (typeof node.scrollIntoView === 'function') { try { node.scrollIntoView({ block: 'nearest' }); } catch { /* old engines */ } }
    return node;
  }

  /* An emergency notice (ERRATA E41): the server checks every answer with Ask's fixed rules and
   * sends its notice when a sign is happening now. It is shown first, as an alert, with the
   * numbers to call; the reply text starts with the same words, so they are not shown twice. */
  function nowNotice(e) { return e && typeof e === 'object' && e.level === 'now' ? e : null; }

  function emergencyEl(notice) {
    const cats = Array.isArray(notice.categories) ? notice.categories : [];
    const calls = [[COPY.call911, 'tel:911']];
    if (cats.includes('self_harm')) calls.push([COPY.call988, 'tel:988']);
    if (cats.includes('overdose')) calls.push([COPY.callPoison, 'tel:18002221222']);
    return h('div', { class: 'onb-emergency', role: 'alert', 'data-level': 'now' },
      h('p', { class: 'onb-emergency-head' }, String(notice.headline || EMERGENCY_HEAD)),
      h('p', { class: 'cluster onb-emergency-calls' }, calls.map(([label, href]) => h('a', { class: 'btn btn-danger onb-call', href }, label))),
      (Array.isArray(notice.lines) ? notice.lines : []).map((line) => h('p', { class: 'onb-emergency-line' }, String(line))));
  }

  function noticeWords(notice) { return [notice.headline, ...(Array.isArray(notice.lines) ? notice.lines : [])].filter(Boolean).join(' '); }

  function addNotice(notice) {
    const node = emergencyEl(notice);
    log.appendChild(node);
    s.history.push({ who: 'bot', text: noticeWords(notice) });
    if (typeof node.scrollIntoView === 'function') { try { node.scrollIntoView({ block: 'nearest' }); } catch { /* old engines */ } }
  }

  function isPick(q) { return !!(q && Array.isArray(q.options) && q.options.length && !q.multi); }

  function setHint(text, tone) {
    setText(hint, text);
    if (tone) hint.setAttribute('data-tone', tone); else hint.removeAttribute('data-tone');
  }

  function renderForm() {
    const q = s.question;
    const off = s.busy || s.done;
    const asking = !!q && !s.done;
    for (const node of [hint, form, actions]) setHidden(node, !asking);
    setHidden(dateRow, !asking || q.input !== 'date');
    // Speaking suits an answer in words; a date or a one-tap choice has its own control.
    const speak = asking && q.input !== 'date' && !isPick(q);
    setHidden(micSlot, !speak);
    if (!speak) mic.cancel();
    for (const b of [sendBtn, skipBtn]) setDisabled(b, off);
    setDisabled(input, off);
    setDisabled(dateInput, off);
    const p = s.progress;
    setDisabled(backBtn, off || !p || !(p.index > 1));
    setHidden(overBtn, !p || !((p.answered || []).length + (p.skipped || []).length));
    setDisabled(overBtn, s.busy);
    for (const b of options.querySelectorAll('button')) setDisabled(b, off);
    setText(status, s.busy ? COPY.thinking : '');
    root.setAttribute('data-state', s.busy ? 'thinking' : (s.done ? 'done' : 'idle'));
    if (s.saved) { setHidden(saveNote, true); setText(saveNote, ''); } else { setText(saveNote, COPY.notSaved); setHidden(saveNote, false); }
  }

  function renderQuestion() {
    const q = s.question;
    if (!q || s.done) return;
    setHint(q.input === 'date' ? COPY.hintDate : (isPick(q) ? COPY.hintPick : COPY.hint));
    dateInput.value = '';
    if (q.min) dateInput.setAttribute('min', String(q.min)); else dateInput.removeAttribute('min');
  }

  function renderProgress() {
    const p = s.progress;
    if (!p || !p.total) { setText(dots, ''); setText(count, ''); return; }
    const doneIds = (p.answered || []).length + (p.skipped || []).length;
    let marks = '';
    for (let i = 1; i <= p.total; i++) {
      if (s.done || i < p.index || (i === p.index && doneIds >= p.total)) marks += '●';
      else if (i === p.index) marks += '◉';
      else marks += '○';
    }
    setText(dots, marks);
    setText(count, s.done ? COPY.progressDone : COPY.progress(p.index, p.total));
  }

  function renderOptions() {
    options.replaceChildren();
    const q = s.question;
    if (!q || !Array.isArray(q.options) || !q.options.length || s.done) { setHidden(options, true); return; }
    setHidden(options, false);
    for (const opt of q.options) {
      const b = h('button', { class: 'opt', type: 'button', 'aria-pressed': q.multi ? 'false' : null }, String(opt.label));
      b.addEventListener('click', () => {
        if (q.multi) { // a typing helper: adds the pick to the answer box
          const cur = String(input.value || '').trim();
          const parts = cur ? cur.split(/\s*,\s*/) : [];
          if (!parts.includes(opt.label)) parts.push(opt.label);
          input.value = parts.join(', ');
          b.setAttribute('aria-pressed', 'true');
          input.focus();
        } else {
          answer({ choice: opt.value }, String(opt.label));
        }
      });
      options.appendChild(b);
    }
  }

  /* ---------- the end: what you told me, and what to keep ---------- */
  function summaryRows() {
    const rows = [];
    for (const key of SAID_ORDER) {
      const words = s.said[key];
      if (typeof words === 'string' && words.trim()) rows.push([COPY.fields[key], words.trim()]);
    }
    const c = s.profile && s.profile.comfort;
    if (c && c.tone) rows.push([COPY.fields.comfort, COPY.tone[c.tone] || String(c.tone)]);
    return rows;
  }

  function draftRow(draft) {
    const kept = draft.decision === 'kept';
    const tickId = `${titleId}-${draft.id}`;
    const tick = h('input', { type: 'checkbox', id: tickId, class: 'onb-draft-tick', 'aria-label': `${COPY.keepTick}: ${draft.text}` });
    // A rules read starts unticked (it cannot tell one name with a comma from a list).
    tick.checked = kept || (draft.decision !== 'left' && draft.ticked !== false);
    const text = h('input', { type: 'text', class: 'input onb-draft-text', maxlength: String(DRAFT_MAX[draft.kind] || 200), 'aria-label': COPY.keepText });
    text.value = String(draft.text);
    const note = h('p', { class: 'onb-draft-note', role: 'status' });
    const kids = [tick, text, h('span', { class: 'onb-draft-where' }, COPY.where[draft.kind] || '')];
    let date = null;
    if (draft.kind === 'visit') {
      const id = `${tickId}-day`;
      date = h('input', { type: 'date', class: 'input onb-draft-day', id });
      if (draft.date) date.value = String(draft.date);
      kids.push(h('p', { class: 'onb-draft-date' }, h('label', { for: id }, COPY.visitDate), date,
        !draft.date && draft.year ? h('span', null, COPY.visitYear(draft.year)) : null));
    }
    kids.push(note);
    const node = h('li', { class: 'onb-draft', 'data-kind': draft.kind, 'data-decision': kept ? 'kept' : null }, kids);
    const row = { draft, node, tick, text, date, note };
    if (kept) lockRow(row);
    return row;
  }

  function lockRow(row) {
    row.node.setAttribute('data-decision', 'kept');
    row.tick.checked = true;
    for (const n of [row.tick, row.text, row.date]) if (n) setDisabled(n, true);
    setText(row.note, COPY.savedTo[row.draft.kind] || COPY.saved);
  }

  function renderDone() {
    doneBox.replaceChildren();
    s.rows = [];
    if (!s.done) { setHidden(doneBox, true); return; }
    setHidden(doneBox, false);
    const rows = summaryRows();
    const list = rows.length
      ? h('dl', { class: 'onb-summary' }, rows.map(([k, v]) => [h('dt', null, k), h('dd', null, v)]))
      : h('p', { class: 'muted' }, COPY.doneNone);
    const heading = h('h2', { tabindex: '-1', class: 'onb-done-title' }, COPY.doneTitle);
    const parts = [heading, list];
    if (s.emergency) parts.unshift(emergencyEl(s.emergency)); // first, above what was said
    if (s.keepsLoading) parts.push(h('p', { class: 'onb-reading', role: 'status' }, COPY.reading));
    if (s.drafts.length) {
      s.rows = s.drafts.map(draftRow);
      parts.push(h('h3', null, COPY.keepTitle), h('p', { class: 'muted onb-keep-says' }, COPY.keepBody));
      if (s.drafts.some((d) => d.read_by === 'rules' && d.decision !== 'kept')) {
        parts.push(h('p', { class: 'callout honest onb-read-rules' }, COPY.readByRules));
        if (s.aiOff) parts.push(h('p', { class: 'muted onb-read-noai' }, COPY.readNoAi));
      }
      parts.push(h('ul', { class: 'onb-drafts' }, s.rows.map((r) => r.node)));
    }
    const okBtn = h('button', { class: 'btn primary onb-finish', type: 'button' }, s.drafts.length ? COPY.keepBtn : COPY.goOn);
    const fixBtn = h('button', { class: 'btn quiet onb-fix', type: 'button' }, COPY.back);
    const note = h('p', { class: 'onb-finish-note', role: 'status', 'aria-live': 'polite' });
    // Until the server has said what there is to keep, there is no going on past it;
    // and a read that failed or came back malformed is NOT an empty review (J3): the
    // way on stays shut until a good read, and the retry gets the focus.
    if (s.keepsLoading || s.keepsFailed) setDisabled(okBtn, true);
    okBtn.addEventListener('click', () => keepAndFinish(okBtn, note));
    fixBtn.addEventListener('click', () => {
      if (s.busy || s.keeping || s.destroyed) return; // J2: no stepping back mid-save
      s.done = false; renderAll(); act({ action: 'back' });
    });
    const tail = [fixBtn, okBtn];
    let retryBtn = null;
    if (s.keepsFailed) {
      parts.push(h('p', { class: 'callout honest onb-read-failed', role: 'status' }, COPY.readFailed));
      retryBtn = h('button', { class: 'btn quiet onb-retry-keeps', type: 'button' }, COPY.retry);
      retryBtn.addEventListener('click', () => { loadKeepsakes(); });
      tail.push(retryBtn);
    }
    doneBox.append(...parts, h('div', { class: 'cluster' }, tail), note);
    // The review sits under a long chat: bring it into view and put focus on its heading,
    // so nobody (and no screen reader) is left at the last question. On a failed read the
    // focus goes to the way to try again instead.
    if (typeof doneBox.scrollIntoView === 'function') { try { doneBox.scrollIntoView({ block: 'start' }); } catch { /* old engines */ } }
    if (retryBtn && typeof retryBtn.focus === 'function') { try { retryBtn.focus({ preventScroll: true }); } catch { /* old engines */ } }
    else if (typeof heading.focus === 'function') { try { heading.focus({ preventScroll: true }); } catch { /* old engines */ } }
  }

  function renderAll() { renderForm(); renderQuestion(); renderProgress(); renderOptions(); renderDone(); }

  /** The person's own words and the drafts, from the server's saved copy. A read that
   *  fails or comes back malformed is NOT an empty review (J3): the way on stays shut,
   *  the review offers a retry, and a late answer from an abandoned read is dropped. */
  async function loadKeepsakes() {
    const gen = ++s.keepsGen;
    s.keepsLoading = true;
    s.keepsFailed = false;
    s.drafts = [];
    renderDone();
    let got = null;
    let ok = false;
    try {
      got = await api('/api/onboard/progress');
      ok = Array.isArray(got?.drafts) && got.drafts.every((d) =>
        d && typeof d.id === 'string' && d.id && typeof d.text === 'string'
        && Object.hasOwn(DRAFT_ROUTE, d.kind));
    } catch { ok = false; }
    if (s.destroyed || !s.done || gen !== s.keepsGen) return; // gone, moot, or stale
    s.keepsLoading = false;
    if (!ok) { s.keepsFailed = true; renderDone(); return; }
    if (got.said && typeof got.said === 'object') s.said = { ...s.said, ...got.said };
    s.drafts = got.drafts;
    s.aiOff = got.ai === false;
    s.emergency = nowNotice(got.emergency);
    renderDone();
  }

  /* ---------- server turns ---------- */
  function applyReply(d, { echo, said } = {}) {
    const asked = s.question;
    if (echo) addMsg('me', echo);
    if (asked && said !== undefined && (d.outcome === 'answered' || d.outcome === 'skipped')) {
      // a date is shown back the way the server read it
      if (d.outcome === 'answered' && Array.isArray(d.noted)) s.said[asked.id] = asked.input === 'date' && d.noted.length ? d.noted.join(', ') : said;
      else delete s.said[asked.id];
    }
    s.session = d.session;
    s.question = d.question || null;
    s.progress = d.progress || s.progress;
    s.done = !!d.done;
    s.saved = d.saved !== false;
    s.profile = { ...s.profile, ...(d.profile_delta || {}) };
    if (d.done && d.profile) s.profile = d.profile;
    const notice = nowNotice(d.emergency);
    let replyText = d.reply_text;
    if (notice) {
      addNotice(notice);
      const lead = noticeWords(notice);
      const said = String(replyText == null ? '' : replyText);
      if (lead && said.startsWith(lead)) replyText = said.slice(lead.length).trim();
    }
    if (Array.isArray(d.noted) && d.noted.length) addMsg('bot', COPY.noted + d.noted.join('; ') + '.', 'onb-noted');
    addMsg('bot', replyText);
    s.keepsLoading = s.done;
    renderAll();
    if (s.done) loadKeepsakes();
  }

  async function post(body) {
    return api('/api/onboard/turn', { method: 'POST', body });
  }

  async function act(body, echo, said) {
    if (s.busy || s.destroyed) return null;
    s.busy = true;
    mic.cancel();
    renderForm();
    let d = null;
    try {
      const req = { ...body };
      if (s.session) req.session = s.session;
      d = await post(req);
    } catch (e) {
      s.busy = false;
      handleTurnError(e);
      return null;
    }
    s.busy = false;
    if (s.destroyed) return null;
    applyReply(d, { echo, said });
    if (!s.done) input.focus();
    return d;
  }

  function answer(fields, echo) { return act(fields, echo, echo); }

  function handleTurnError(e) {
    const code = e && e.code;
    if (code === 'not_found') { // the token is stale; the server still has the consult
      addMsg('bot', COPY.expired);
      s.session = null; s.done = false;
      renderAll();
      start();
      return;
    }
    addMsg('bot', code === 'too_large' ? COPY.tooLong : COPY.network);
    renderAll();
    input.focus();
  }

  /** Begin, or pick up where the saved consult stopped. `over`: clear it and begin again. */
  async function start(over = false) {
    if (s.destroyed) return null;
    s.busy = true;
    renderForm();
    let d;
    try {
      d = await post(over ? { action: 'start' } : {});
    } catch {
      s.busy = false;
      addMsg('bot', COPY.network);
      const retry = h('button', { class: 'btn quiet onb-retry', type: 'button' }, COPY.retry);
      retry.addEventListener('click', () => { retry.remove(); start(over); });
      log.appendChild(retry);
      renderAll();
      return null;
    }
    s.busy = false;
    if (s.destroyed) return null;
    if (over) { s.said = {}; s.drafts = []; s.profile = {}; s.emergency = null; }
    applyReply(d);
    if (!s.done) input.focus();
    return d;
  }

  async function startOver() {
    let yes = true;
    if (ui && typeof ui.confirmDialog === 'function') {
      yes = await ui.confirmDialog({ title: COPY.startOverTitle, body: COPY.startOverBody, confirmText: COPY.startOverYes, cancelText: COPY.startOverNo });
    }
    if (!yes || s.busy || s.destroyed) return null;
    log.replaceChildren();
    s.history = [];
    s.session = null; s.done = false;
    return start(true);
  }

  /* ---------- finish / skip ---------- */
  async function advanceTo(target) {
    // ONB-FLOW: GET /api/onboard/state -> {state, next, steps}; POST advance {to: next}
    let st = await api('/api/onboard/state');
    const steps = st && Array.isArray(st.steps) ? st.steps : ['art', 'consult', 'tune', 'done'];
    for (let guard = 0; st && st.state !== target && st.next && guard < steps.length; guard++) {
      if (steps.indexOf(st.state) > steps.indexOf(target)) return st; // already past it
      st = await api('/api/onboard/advance', { method: 'POST', body: { to: st.next } });
    }
    return st;
  }

  async function defaultFinish(profile) {
    await advanceTo('tune');
    await api('/api/onboard/apply', { method: 'POST', body: profile }); // ONB-TUNE: body = Profile JSON
    await advanceTo('done');
  }

  function goHome() {
    if (typeof opts.nav === 'function') opts.nav('/home');
    else if (env.location && typeof env.location.assign === 'function') env.location.assign('/home');
  }

  async function finish(btn, note) {
    setDisabled(btn, true);
    setText(note, COPY.saving);
    try {
      if (typeof opts.onDone === 'function') await opts.onDone(s.profile);
      else { await defaultFinish(s.profile); }
      setText(note, COPY.saved);
      if (typeof opts.onDone !== 'function') goHome();
    } catch {
      restoreRows();
      setText(note, COPY.saveFailed);
      setDisabled(btn, false);
    }
  }

  async function noteDecisions(decisions) {
    if (!Object.keys(decisions).length) return;
    // Only the "do not offer this again" note: the card already has what was kept.
    try { await api('/api/onboard/drafts', { method: 'POST', body: { decisions } }); } catch { /* offered again on a reload */ }
  }

  /** J2: undo the freeze on every row that is not kept, so a failed or unfinished row
   *  can be fixed and tried again (saved rows stay kept and locked). */
  function restoreRows() {
    for (const row of s.rows) {
      if (row.draft.decision === 'kept') continue;
      for (const n of [row.tick, row.text, row.date]) if (n) setDisabled(n, false);
    }
  }

  /** Save every ticked draft through its card's own route, then go on. Nothing unticked is
   *  saved; a row that cannot be saved says why and stops the step. Every row is frozen
   *  (J2) before anything goes on the wire: the values sent are the values the rows show,
   *  no second press claims or posts twice, and no failed row is left stuck. */
  async function keepAndFinish(btn, note) {
    if (s.busy || s.keeping || s.keepsLoading || s.keepsFailed || !s.done || s.destroyed) return;
    s.keeping = true;
    setDisabled(btn, true);
    try {
      await saveSelection(btn, note);
    } finally {
      s.keeping = false;
    }
  }

  async function saveSelection(btn, note) {
    if (!s.rows.length) { await finish(btn, note); return; }
    setText(note, COPY.keepSaving);
    const left = {};
    const want = [];
    let failed = 0;
    for (const row of s.rows) {
      const { draft } = row;
      if (draft.decision === 'kept') continue;
      // J2: freeze the row BEFORE reading it, so no tick, word or day can change while
      // the save is on the wire (a failed row is restored below for a fix).
      for (const n of [row.tick, row.text, row.date]) if (n) setDisabled(n, true);
      setText(row.note, '');
      if (!row.tick.checked) { left[draft.id] = 'left'; draft.decision = 'left'; continue; }
      const body = draftBody(draft.kind, row.text.value, row.date ? row.date.value : null);
      if (!body) {
        setText(row.note, String(row.text.value || '').trim() ? COPY.keepNeedsDate : COPY.keepNeedsText);
        failed++;
        continue;
      }
      want.push({ row, body });
    }
    if (want.length) {
      // Ask the server first: an entry another window has already saved is not saved twice.
      let claim = null;
      try {
        claim = await api('/api/onboard/drafts', { method: 'POST', body: { claim: want.map((w) => w.row.draft.id) } });
      } catch { claim = null; }
      if (s.destroyed) return;
      const claimed = new Set(claim && Array.isArray(claim.claimed) ? claim.claimed : []);
      const already = new Set(claim && Array.isArray(claim.already) ? claim.already : []);
      const release = [];
      for (const { row, body } of want) {
        const { draft } = row;
        if (already.has(draft.id)) {
          draft.decision = 'kept';
          lockRow(row);
          setText(row.note, COPY.keepElsewhere);
          continue;
        }
        if (!claimed.has(draft.id)) {
          setText(row.note, claim ? COPY.keepStale : COPY.keepError);
          failed++;
          continue;
        }
        try {
          await api(DRAFT_ROUTE[draft.kind], { method: 'POST', body });
        } catch {
          setText(row.note, COPY.keepError);
          release.push(draft.id); // offered again on a reload
          failed++;
          continue;
        }
        if (s.destroyed) return;
        draft.decision = 'kept';
        lockRow(row);
      }
      if (release.length) {
        try { await api('/api/onboard/drafts', { method: 'POST', body: { release } }); } catch { /* the claim stays; the card has nothing */ }
      }
    }
    await noteDecisions(left);
    if (s.destroyed) return;
    if (failed) {
      restoreRows();
      setText(note, COPY.keepFailed);
      setDisabled(btn, false);
      return;
    }
    await finish(btn, note);
  }

  async function skipAll() {
    let yes = true;
    if (ui && typeof ui.confirmDialog === 'function') {
      yes = await ui.confirmDialog({ title: COPY.skipAllTitle, body: COPY.skipAllBody, confirmText: COPY.skipAllYes, cancelText: COPY.skipAllNo });
    }
    if (!yes) return;
    mic.cancel();
    if (typeof opts.onSkip === 'function') { await opts.onSkip(); return; }
    try { await api('/api/onboard/skip', { method: 'POST', body: {} }); } catch { /* still leave: home works */ }
    goHome();
  }

  /* ---------- wiring ---------- */
  function submit() {
    const text = String(input.value || '').trim();
    if (s.busy || s.done) return;
    if (!text) { // never a silent nothing
      setHint(COPY.hintEmpty, 'warn');
      input.focus();
      return;
    }
    input.value = '';
    answer({ text }, text);
  }
  form.addEventListener('submit', (e) => {
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    submit();
  });
  input.addEventListener('keydown', (e) => {
    if (!e || e.key !== 'Enter' || e.shiftKey || e.isComposing) return;
    if (typeof e.preventDefault === 'function') e.preventDefault();
    submit();
  });
  dateInput.addEventListener('change', () => { if (dateInput.value) { input.value = dateInput.value; input.focus(); } });
  skipBtn.addEventListener('click', () => { input.value = ''; act({ action: 'skip' }, COPY.skip, null); });
  backBtn.addEventListener('click', () => act({ action: 'back' }, COPY.back));
  overBtn.addEventListener('click', () => { startOver(); });
  skipAllBtn.addEventListener('click', () => { skipAll(); });

  root.replaceChildren(panel);
  renderAll();

  function destroy() {
    s.destroyed = true;
    mic.destroy();
    if (panel.parentNode) panel.parentNode.removeChild(panel);
  }

  return {
    start, destroy, startOver,
    sendText: (text) => answer({ text: String(text) }, String(text)),
    choose: (value, label) => answer({ choice: value }, label === undefined ? String(value) : label),
    skip: () => act({ action: 'skip' }, COPY.skip, null),
    back: () => act({ action: 'back' }, COPY.back),
    mic,
    get busy() { return s.busy; },
    get session() { return s.session; },
    get profile() { return { ...s.profile }; },
    get done() { return s.done; },
    get saved() { return s.saved; },
    get said() { return { ...s.said }; },
    get drafts() { return s.drafts.slice(); },
    get question() { return s.question; },
    get history() { return s.history.slice(); },
    get elements() {
      return { panel, log, status, saveNote, hint, input, form, sendBtn, skipBtn, backBtn, overBtn, options, dots, count,
        doneBox, skipAllBtn, dateRow, dateInput, micSlot };
    },
  };
}

/* ------------------------------------------------------------------ page module */

let current = null;

export default {
  async mount(el, ctx = {}) {
    if (current) current.destroy();
    const hooks = ctx.onboard || {};
    current = createConsult(el, {
      api: ctx.api, h: ctx.h, ui: ctx.ui, nav: ctx.nav, onDone: hooks.onDone, onSkip: hooks.onSkip,
    });
    await current.start();
    return current;
  },
  unmount() {
    if (current) current.destroy();
    current = null;
  },
};
