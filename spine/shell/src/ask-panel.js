// CH4 — "Ask about this case" panel. Owns ONLY this file + its test.
// Vanilla ESM, no build step, no CDN, no npm. Synthetic data only.
//
// Frozen shapes (MOCKS.md "Ask-answer"): ask-answers are shell DISPLAY fixtures.
// /ask is NOT a published core endpoint; state.capabilities.ask === false means
// no live channel exists. When (and only when) capabilities.ask === true we POST
// `${ctx.apiBase}/interview/ask`. The interview turn endpoint is NEVER used as an
// invented evidence-answer channel (lead owns the session bridge).
//
// Honesty rail (V4-BASE-NOTES.md §Tests/CH4): an answer may render confidently
// only if confidence === "supported" AND it carries at least one evidence_ref.
// Anything else is downgraded to the standing refusal:
//   "I won't guess. There is not enough cited evidence."
// Refusal replacement text is the frozen MOCKS.md string, character for character.

export const REFUSAL_TEXT = 'I won\u2019t guess. There is not enough cited evidence.';

const CONFIDENCE_LABEL = {
  supported: 'Cited',
  insufficient: 'Not enough evidence',
  unsupported: 'Uncited',
  unknown: 'Unlabeled',
};

// ---------- pure: input gate ----------
export function validateQuestion(q) {
  const s = String(q ?? '').trim();
  if (!s) return { ok: false, reason: 'Type a question first.' };
  if (s.length > 280) return { ok: false, reason: 'Keep the question under 280 characters.' };
  return { ok: true, text: s };
}

// ---------- pure: the honesty gate ----------
// Never returns a confidently-styled answer that lacks a cited evidence_ref.
export function gateAnswer(raw) {
  const notes = [];
  if (!raw || typeof raw !== 'object') {
    return { posture: 'insufficient', answer: REFUSAL_TEXT, evidenceRefs: [], confidence: 'insufficient', mock: false, notes: ['Response was not a valid ask-answer object.'] };
  }
  const confidence = typeof raw.confidence === 'string' ? raw.confidence.toLowerCase() : 'unknown';
  const text = typeof raw.answer === 'string' ? raw.answer.trim() : '';
  // Identifiers are preserved verbatim. Whitespace-only / non-string refs are
  // dropped as empty, but a ref is NEVER trimmed into a valid-looking
  // identifier without validation — rewriting an ID is inventing a source.
  const refs = Array.isArray(raw.evidence_refs)
    ? raw.evidence_refs.filter((r) => typeof r === 'string' && r.trim() !== '')
    : [];
  if (Array.isArray(raw.evidence_refs) && refs.length !== raw.evidence_refs.length) {
    notes.push('Some evidence refs were empty or non-string and were dropped.');
  }
  if (confidence === 'unknown') notes.push('Answer carried no confidence label.');

  let posture;
  let answer = text;
  if (!text) {
    posture = 'insufficient';
    answer = REFUSAL_TEXT;
    notes.push('Answer was empty — showing the standing refusal instead of a blank.');
  } else if (confidence === 'supported') {
    if (refs.length) {
      posture = 'supported';
    } else {
      posture = 'insufficient';
      answer = REFUSAL_TEXT;
      notes.push('An answer claimed to be supported but cited no evidence. It was downgraded and is not shown.');
    }
  } else if (confidence === 'insufficient') {
    posture = 'insufficient';
    if (text !== REFUSAL_TEXT) {
      answer = REFUSAL_TEXT;
      notes.push('A low-confidence answer was replaced with the standing refusal so nothing half-known reads as fact.');
    }
  } else {
    posture = 'unsupported';
    answer = REFUSAL_TEXT;
    notes.push(`Confidence label "${raw.confidence}" is not recognized. Treated as uncited.`);
  }

  return {
    posture,
    answer,
    evidenceRefs: posture === 'supported' ? refs : [],
    confidence,
    mock: raw.mock === true,
    case_id: typeof raw.case_id === 'string' ? raw.case_id : null,
    question: typeof raw.question === 'string' ? raw.question : '',
    notes,
  };
}

export function confidenceLabel(posture) {
  return CONFIDENCE_LABEL[posture] || 'Unlabeled';
}

// D10 fix: a sample answer never borrows cited-answer chrome. "Cited" is
// reserved for an answer that actually came from the live channel; anything
// gated from a fixture (mock mode, live-mode fallback, or a mock-flagged
// record) wears "Sample" instead. Refusal chips are unchanged.
export function answerChip(gated) {
  if (!gated) return 'Unlabeled';
  if (gated.posture === 'supported' && (gated.mock === true || gated.mode !== 'live')) return 'Sample';
  return confidenceLabel(gated.posture);
}

// ---------- pure: where an answer may come from ----------
// mode: 'live' | 'sample' | 'sample-mismatch' | 'unavailable'
export function answerSourceLabel(mode) {
  if (mode === 'live') return 'Answer from the live question service';
  if (mode === 'sample' || mode === 'sample-mismatch') return 'Sample answer (mock fixture) — not about you';
  return 'Question endpoint unavailable';
}

// ---------- pure: mock answer resolver (fixture-only, SYN-only) ----------
// Deterministic: exact match against the fixture question returns the fixture
// answer; everything else returns the frozen uncited-refusal shape from MOCKS.md.
// No question is ever answered from imagination.
export function mockAnswerFor(question, state, mocks) {
  const q = String(question ?? '').trim();
  const caseId = (state && state.caseId) || (mocks && mocks.case && mocks.case.case_id) || null;
  const fx = mocks && mocks.askAnswer;
  if (fx && typeof fx.question === 'string' && q && q.toLowerCase() === fx.question.toLowerCase()) {
    return { record: { ...fx, case_id: caseId ?? fx.case_id }, mode: 'sample' };
  }
  return {
    record: {
      case_id: caseId,
      question: q,
      answer: REFUSAL_TEXT,
      evidence_refs: [],
      confidence: 'insufficient',
      mock: true,
    },
    mode: 'sample-mismatch',
  };
}

// ---------- pure: live ask channel ----------
// Used ONLY when state.capabilities.ask === true. Endpoint per CORE-REQUESTS:
// `${apiBase}/interview/ask`. Never /sessions/{id}/turn.
export async function askLive(question, state, ctx) {
  const caseId = state && state.caseId;
  if (!caseId) {
    return { error: 'No case is selected yet — there is nothing to ask about. (unverified)' };
  }
  const url = `${ctx.apiBase}/interview/ask`;
  let resp;
  try {
    resp = await ctx.api(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ case_id: caseId, question }),
    });
  } catch (e) {
    return { error: 'The live question endpoint could not be reached.' };
  }
  if (!resp || resp.ok !== true) {
    const status = resp && resp.status != null ? ` (HTTP ${resp.status})` : '';
    return { error: `The live question endpoint did not answer${status}.` };
  }
  let data;
  try {
    data = await resp.json();
  } catch (e) {
    return { error: 'The live question endpoint returned a response that was not readable.' };
  }
  // Strict identity: /ask is NOT a published contract yet, so an answer must
  // PROVE it belongs to this case and this question or it is refused outright.
  // An anonymous-but-supported record is the exact shape that could leak one
  // subject's cited answer onto another subject's screen.
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    return { error: 'The live question endpoint returned a malformed record — it was not shown.' };
  }
  if (typeof data.case_id !== 'string' || data.case_id === '') {
    return { error: 'The answer carried no case identity — it was not shown.' };
  }
  if (data.case_id !== caseId) {
    return { error: 'The answer came back for a different case — it was not shown.' };
  }
  if (typeof data.question !== 'string' || data.question.trim() === '') {
    return { error: 'The answer carried no question echo — it was not shown.' };
  }
  if (data.question.trim().toLowerCase() !== String(question).trim().toLowerCase()) {
    return { error: 'The answer came back for a different question — it was not shown.' };
  }
  return { record: data, mode: 'live' };
}

// ---------- orchestration: one full question -> gated answer ----------
export async function answerQuestion(question, state, ctx) {
  const v = validateQuestion(question);
  if (!v.ok) {
    return { posture: 'insufficient', answer: REFUSAL_TEXT, notes: [v.reason], mode: 'unavailable', label: answerSourceLabel('unavailable'), evidenceRefs: [], mock: false };
  }
  const live = !!(state && state.capabilities && state.capabilities.ask === true);
  // Explicit sample mode ALWAYS wins: mockMode=true must never reach a live POST,
  // even if capabilities.ask is advertised true. The operator opted out of network.
  const useLive = live && !(state && state.mockMode === true);
  let fetched;
  if (useLive) {
    fetched = await askLive(v.text, state, ctx);
    if (fetched.error) {
      const gated = gateAnswer(null);
      gated.notes.unshift(fetched.error + ' Nothing was invented in its place.');
      gated.mode = 'unavailable';
      gated.label = answerSourceLabel('unavailable');
      return gated;
    }
  } else {
    const m = mockAnswerFor(v.text, state, ctx.mocks);
    fetched = { record: m.record, mode: m.mode };
    // Live mode without the capability: the fixture fallback is still a labeled
    // sample; remember whether it was an exact sample hit or a mismatch.
    fetched.wasMismatch = m.mode === 'sample-mismatch';
  }
  const gated = gateAnswer(fetched.record);
  // A mock-flagged record never presents as live, no matter what capabilities say.
  if (gated.mock && fetched.mode === 'live') {
    gated.mode = 'sample';
    gated.notes.push('The live endpoint returned a record flagged as mock; it is shown labeled as sample.');
  } else {
    gated.mode = fetched.mode;
  }
  if (!useLive) {
    if (state && state.mockMode) {
      gated.notes.unshift('Sample mode: answers come from the built-in sample fixture.');
      if (live) {
        gated.notes.unshift('Sample mode is on: the live question service was NOT contacted, even though it is advertised.');
      }
    } else {
      gated.notes.unshift('The live question endpoint is not available. Any answer below is an explicitly-labeled sample, not this subject\u2019s data.');
    }
    if (fetched.wasMismatch) {
      gated.notes.unshift('No sample answer exists for this question.');
    }
  }
  gated.label = answerSourceLabel(gated.mock || gated.mode !== 'live' ? 'sample' : 'live');
  // Belt and braces: never let a "supported" render without refs through here.
  if (gated.posture === 'supported' && gated.evidenceRefs.length === 0) {
    gated.posture = 'insufficient';
    gated.answer = REFUSAL_TEXT;
    gated.notes.push('Final gate: supported claim without evidence refs was downgraded.');
  }
  return gated;
}

// ---------- tiny DOM helpers (safe: textContent only, never raw HTML) ----------
function el(doc, tag, cls, text) {
  const n = doc.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

export function renderAnswerNode(doc, gated, onOpenSource) {
  const div = el(doc, 'div', `msg bot ap-${gated.posture}`);
  const meta = el(doc, 'div', 'mt');
  meta.appendChild(el(doc, 'span', null, answerChip(gated)));
  meta.appendChild(el(doc, 'span', 'mono', '\u00b7 ' + gated.label));
  div.appendChild(meta);
  div.appendChild(el(doc, 'p', null, gated.answer));
  for (const note of gated.notes || []) {
    div.appendChild(el(doc, 'p', 'ap-note-line', note));
  }
  for (const ref of gated.evidenceRefs || []) {
    const btn = el(doc, 'button', 'btn quiet ap-ev', `Source: ${ref}`);
    btn.type = 'button';
    if (typeof onOpenSource === 'function') btn.onclick = () => onOpenSource(ref);
    div.appendChild(btn);
  }
  return div;
}

// ---------- module state ----------
// History/draft/pending belong to ONE case or subject. A generation counter is
// captured at question time so a stale in-flight response can never append to a
// different case's log, nor to a destroyed panel.
let history = []; // [{kind:'q',text}|{kind:'a',gated}] — display log only
let pending = false;
let inputDraft = '';
let currentCtx = null;
let generation = 0;
let scopeKey = null;
let destroyed = true;

function scopeFor(state) {
  if (!state) return '';
  const cid = typeof state.caseId === 'string' && state.caseId ? state.caseId : '';
  if (cid) return 'case:' + cid;
  const pref = state.case && typeof state.case.patient_ref === 'string' ? state.case.patient_ref : '';
  if (pref) return 'subj:' + pref;
  return 'view:mock=' + (state.mockMode ? 1 : 0) + ',src=' + String(state.source ?? '');
}

export function resetHistory() { history = []; pending = false; inputDraft = ''; scopeKey = null; generation += 1; }

// find the live ask input inside our mount (direct child form only)
function findAskInput(mount) {
  for (const c of mount.children) {
    if (c.tagName === 'FORM') {
      for (const cc of c.children) if (cc.tagName === 'INPUT') return cc;
    }
  }
  return null;
}

const module = {
  init(ctx) {
    currentCtx = ctx;
    destroyed = false;
    scopeKey = null; // first render adopts the current scope
    if (ctx.mount && ctx.document) {
      const st = el(ctx.document, 'style');
      st.textContent =
        '#ask-mount{min-height:0}' +
        '#ask-mount .ask-scroll{flex:1 1 auto;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:12px 12px 8px}' +
        '#ask-mount>.ap-intro,#ask-mount>.ask-input,#ask-mount>.ap-foot{flex:none}' +
        '#ask-mount .ap-note-line{font-size:12px;color:var(--muted);border-left:2px solid var(--line-subtle);padding-left:8px}' +
        '#ask-mount .ap-ev{margin-top:4px;font-size:12.5px}' +
        '#ask-mount .ap-intro{padding:10px 16px;font-size:12.5px;color:var(--muted);border-bottom:1px solid var(--line-subtle)}' +
        '#ask-mount .ap-insufficient{border-style:dashed}';
      ctx.mount.appendChild(st);
    }
  },
  render(state, ctx) {
    if (!ctx || !ctx.mount || !ctx.document) return;
    const doc = ctx.document;
    const m = ctx.mount;
    // Case/subject changed -> history, draft and pending belong to the OLD case:
    // wipe them and bump the generation so any in-flight answer is discarded.
    const sk = scopeFor(state);
    if (sk !== scopeKey) {
      history = [];
      inputDraft = '';
      pending = false;
      scopeKey = sk;
      generation += 1;
    }
    // A re-render on a runtime tick must not interrupt typing: keep focus and
    // caret on the ask input when it (not something else) held focus.
    const prevActive = doc.activeElement || null;
    const prevInput = findAskInput(m);
    let refocus = false;
    let selStart = 0;
    let selEnd = 0;
    if (prevInput && prevActive && prevActive === prevInput) {
      refocus = true;
      const pv = String(prevInput.value ?? '');
      selStart = Number.isFinite(prevInput.selectionStart) ? prevInput.selectionStart : pv.length;
      selEnd = Number.isFinite(prevInput.selectionEnd) ? prevInput.selectionEnd : pv.length;
    }
    // keep only our scoped style, rebuild the rest
    while (m.lastChild && m.lastChild.tagName !== 'STYLE') m.removeChild(m.lastChild);

    const intro = el(doc, 'div', 'ap-intro');
    intro.textContent = state && state.mockMode
      ? 'Sample mode: questions are answered only from the built-in sample fixture. Every answer is labeled.'
      : 'Ask about this case. Answers appear only with a cited source \u2014 otherwise the honest answer is \u201cI won\u2019t guess.\u201d';
    m.appendChild(intro);

    // V4 side-pane vocabulary: .ask-scroll owns the scrolling, .ask-log the rows.
    const sc = el(doc, 'div', 'ask-scroll');
    const log = el(doc, 'div', 'ask-log');
    log.setAttribute('role', 'log');
    log.setAttribute('aria-label', 'Your questions and answers');
    if (!history.length && !pending) {
      log.appendChild(el(doc, 'div', 'msg bot intro', 'Ask what the records actually show. If there is no cited evidence, we say so instead of guessing.'));
    }
    for (const h of history) {
      if (h.kind === 'q') log.appendChild(el(doc, 'div', 'msg me', h.text));
      else log.appendChild(renderAnswerNode(doc, h.gated, (ref) => ctx.openSource && ctx.openSource(ref)));
    }
    if (pending) log.appendChild(el(doc, 'div', 'msg think', 'Asking\u2026'));
    sc.appendChild(log);
    m.appendChild(sc);

    const form = el(doc, 'form', 'ask-input');
    form.setAttribute('aria-label', 'Ask a question about this case');
    const input = el(doc, 'input');
    input.type = 'text';
    input.maxLength = 280;
    input.placeholder = 'e.g. What do we know?';
    input.setAttribute('aria-label', 'Your question');
    input.value = inputDraft;
    input.oninput = () => { inputDraft = input.value; };
    const btn = el(doc, 'button', 'btn primary');
    btn.type = 'submit';
    btn.textContent = 'Ask';
    btn.disabled = !!pending;
    form.appendChild(input);
    form.appendChild(btn);
    form.onsubmit = async (ev) => {
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      if (pending) return;
      const question = (inputDraft || '').trim();
      const check = validateQuestion(question);
      if (!check.ok) {
        history.push({ kind: 'a', gated: { posture: 'insufficient', answer: REFUSAL_TEXT, notes: [check.reason], evidenceRefs: [], mock: false, label: answerSourceLabel('unavailable') } });
        renderNow();
        return;
      }
      // Capture context AT QUESTION TIME, not at response time.
      const myGen = generation;
      const reqState = { ...ctx.state };
      inputDraft = '';
      history.push({ kind: 'q', text: question });
      pending = true;
      renderNow();
      try {
        const gated = await answerQuestion(question, reqState, ctx);
        if (destroyed || generation !== myGen) return; // stale: case switched or panel destroyed
        history.push({ kind: 'a', gated });
        if (ctx.setState) ctx.setState({ askAnswer: toAskAnswerRecord(gated, question, reqState) });
      } catch (e) {
        if (destroyed || generation !== myGen) return;
        history.push({ kind: 'a', gated: { posture: 'insufficient', answer: REFUSAL_TEXT, notes: ['Something went wrong while asking. Nothing was invented in its place.'], evidenceRefs: [], mock: false, label: answerSourceLabel('unavailable') } });
      } finally {
        if (!destroyed && generation === myGen) {
          pending = false;
          renderNow();
        }
      }
    };
    m.appendChild(form);
    // IX-12 fix: mode-aware footer. In live spine mode the blanket "Sample data
    // only" read as a contradiction against the live header chrome. Both texts
    // still state that nothing here is medical advice.
    const footText = state && state.mockMode
      ? 'Sample data only. Synthesized questions and answers are not medical advice and are not about any real person.'
      : 'Answers below are examples, not this person\u0027s data. The live question service is not ready yet. This is not medical advice.';
    m.appendChild(el(doc, 'div', 'ap-note-line ap-foot', footText));

    // The log follows new content inside its own pane; the page never overflows.
    if (typeof sc.scrollTop === 'number') sc.scrollTop = sc.scrollHeight;

    if (refocus) {
      if (typeof input.focus === 'function') input.focus();
      const len = String(input.value ?? '').length;
      selStart = Math.max(0, Math.min(selStart, len));
      selEnd = Math.max(selStart, Math.min(selEnd, len));
      if (typeof input.setSelectionRange === 'function') {
        try { input.setSelectionRange(selStart, selEnd); } catch (e) { /* non-text input types */ }
      }
    }
  },
  destroy() {
    destroyed = true;
    resetHistory();
    if (currentCtx && currentCtx.mount) {
      while (currentCtx.mount.lastChild) currentCtx.mount.removeChild(currentCtx.mount.lastChild);
    }
    currentCtx = null;
  },
};

function renderNow() {
  if (currentCtx && typeof module.render === 'function') module.render(currentCtx.state, currentCtx);
}

// Convert a gated answer back into the frozen ask-answer display shape for
// state.askAnswer (MOCKS.md keys). Downgraded answers carry empty evidence_refs
// and insufficient confidence — the refusal, never the uncited claim.
export function toAskAnswerRecord(gated, question, state) {
  return {
    case_id: (state && state.caseId) || gated.case_id || null,
    question: question || gated.question || '',
    answer: gated.answer,
    evidence_refs: gated.evidenceRefs || [],
    confidence: gated.posture === 'supported' ? 'supported' : 'insufficient',
    mock: gated.mock === true || !!(state && state.mockMode) || gated.mode !== 'live',
  };
}

if (typeof window !== 'undefined' && window.BALMHooks) window.BALMHooks.register('ask-panel', module);
export default module;
