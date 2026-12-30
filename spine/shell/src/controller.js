// src/controller.js — CH1 · BALM shell studio
// Binds the V4 nine-step flow to the live spine runtime:
//  - window.BALM.go(step) state hook (normalizes phases/numbers, delegates to ctx.setStage)
//  - polls GET {apiBase}/runtime/cases/{id} + GET {apiBase}/runtime/status
//  - derives the current step from case.phase/status; auto-follows FORWARD only
//    (never drags the user back), and pauses during the manual navigation hold
//  - honest empty states; clearly-labeled mock fallback when the spine is unreachable
// Rules honored: vanilla ESM, no build/CDN/npm, safe to import in Node, owns nothing else.
// Never fetches GET /cases (no auto-selecting someone else's case); never writes mock
// clinical data into the canonical state.case slot.

export const CASE_ID_RE = /^BS-\d{8}-[0-9a-f]{4}$/;

export const ALLOWED_STATUS = Object.freeze([
  'intake', 'consent_pending', 'ready', 'running',
  'awaiting_human', 'halted_flagged', 'resolved', 'revoked',
]);

// V4 steps: 1 gather · 2 plan · 3 swarm · 4 standardize · 5 observe ·
// 6 research · 7 infer · 8 prepare · 9 watch.
// Phase names are the real FSM enum (read from runtime source 2026-11-03).
// 'P4_literature' also maps to 6: it is the MOCKS.md display-fixture variant of P4.
export const PHASE_TO_STEP = Object.freeze({
  P0_intake: 1, P1_omics: 3, P2_subtract: 4, P3_interpret: 5,
  P4_hypothesize: 6, P4_literature: 6, P5_wetlab: 6,
  P6_update: 7, P7_synthesize: 7,
});
// Positional fallback for an unlisted phase carrying a known P-number.
const PHASE_INDEX_STEP = [1, 3, 4, 5, 6, 6, 7, 7];

// Status-only anchors, used when no phase is set. Gates and terminal states map to
// null: the controller must never navigate the user out of a human gate or a revocation.
export const STATUS_TO_STEP = Object.freeze({
  intake: 1, consent_pending: 2, ready: 3, running: 3, resolved: 8,
});

const STATUS_LABEL = {
  intake: 'intake', consent_pending: 'waiting for consent', ready: 'ready to run',
  running: 'working', awaiting_human: 'waiting for a person',
  halted_flagged: 'flagged — needs a person', resolved: 'done', revoked: 'consent revoked',
};

const SOURCE_LABEL = {
  live: 'live spine', mock: 'sample data', empty: 'no case data yet',
  unavailable: 'spine unreachable',
};

// --- pure helpers (exported for tests) -------------------------------------

export function normalizeGo(input) {
  if (typeof input === 'number' && Number.isInteger(input)) {
    return input >= 1 && input <= 9 ? input : null;
  }
  if (typeof input === 'string') {
    const t = input.trim();
    if (/^\d+$/.test(t)) {
      const n = Number(t);
      return n >= 1 && n <= 9 ? n : null;
    }
    if (Object.prototype.hasOwnProperty.call(PHASE_TO_STEP, t)) return PHASE_TO_STEP[t];
    const m = /^P([0-7])(?:_|$)/i.exec(t);
    if (m) return PHASE_INDEX_STEP[Number(m[1])];
  }
  return null; // word aliases stay owned by ctx.setStage (single source of truth)
}

export function deriveStepForCase(c) {
  if (!c || typeof c !== 'object') return null;
  if (c.status === 'revoked' || c.status === 'awaiting_human' || c.status === 'halted_flagged') return null;
  if (typeof c.phase === 'string') {
    const byPhase = normalizeGo(c.phase);
    if (byPhase) return byPhase;
  }
  const byStatus = Object.prototype.hasOwnProperty.call(STATUS_TO_STEP, c.status)
    ? STATUS_TO_STEP[c.status] : null;
  return byStatus ?? null;
}

export function isRealCaseId(id, fixtureId) {
  return typeof id === 'string' && CASE_ID_RE.test(id) && (!fixtureId || id !== fixtureId);
}

// M4-CONTROLLER2 Y14: a Case whose patient_ref differs from the registered
// subject's patient_ref is not this subject's case. Only fires when BOTH refs
// are known — an unknown subject must not blank a legitimately opened case.
// (The scoped proxy already refuses such reads with 403; this is defence in depth.)
export function subjectMismatch(s) {
  const subjRef = s && s.subject && s.subject.patient_ref;
  const caseRef = s && s.case && s.case.patient_ref;
  return typeof subjRef === 'string' && subjRef.length > 0
    && typeof caseRef === 'string' && caseRef.length > 0 && subjRef !== caseRef;
}

// All twelve canonical Case keys from MOCKS.md are required — a partial record
// (id + status only) is NOT a Case. Extra keys from a newer runtime are tolerated.
const CASE_REQUIRED_KEYS = Object.freeze([
  'case_id', 'created_ts', 'status', 'patient_ref', 'consent_id', 'interview_id',
  'questionnaire_response_refs', 'observation_refs', 'document_refs',
  'phase', 'fsm_chain_head', 'updated_ts',
]);

// ISO-8601 datetime with minutes-precision or fractions and Z or ±hh:mm offset
// (Python isoformat emits both spellings). Regex-gated, then Date.parse-verified.
const ISO_TS_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/;

const isTimestamp = (v) => typeof v === 'string' && ISO_TS_RE.test(v) && Number.isFinite(Date.parse(v));
const isNullableString = (v) => v === null || (typeof v === 'string' && v.length > 0);
// FHIR refs are strings, never invented clinical objects (MOCKS.md).
const isRefArray = (v) => Array.isArray(v) && v.every((x) => typeof x === 'string' && x.length > 0);

export function validateCase(obj, expectedId) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return { error: 'case response is not an object' };
  // case_id is refused verbatim when malformed — never repaired (trimmed, cased,
  // or padded) into validity by this validator.
  if (typeof obj.case_id !== 'string' || !CASE_ID_RE.test(obj.case_id)) return { error: 'case_id malformed in response' };
  if (expectedId && obj.case_id !== expectedId) {
    return { error: `case_id mismatch: asked ${expectedId}, got ${obj.case_id} (response refused)` };
  }
  if (!ALLOWED_STATUS.includes(obj.status)) return { error: `case status not in contract enum: ${String(obj.status)}` };
  for (const k of CASE_REQUIRED_KEYS) {
    if (!Object.prototype.hasOwnProperty.call(obj, k)) return { error: `case response missing required key: ${k}` };
  }
  if (!isTimestamp(obj.created_ts)) return { error: 'case created_ts is not a valid ISO timestamp' };
  if (!isTimestamp(obj.updated_ts)) return { error: 'case updated_ts is not a valid ISO timestamp' };
  if (typeof obj.patient_ref !== 'string' || !/^Patient\/\S+$/.test(obj.patient_ref)) {
    return { error: 'case patient_ref must be a non-empty Patient/… reference string' };
  }
  if (!isNullableString(obj.consent_id)) return { error: 'case consent_id must be null or a non-empty string' };
  if (!isNullableString(obj.interview_id)) return { error: 'case interview_id must be null or a non-empty string' };
  if (!isRefArray(obj.questionnaire_response_refs)) return { error: 'case questionnaire_response_refs must be an array of reference strings' };
  if (!isRefArray(obj.observation_refs)) return { error: 'case observation_refs must be an array of reference strings' };
  if (!isRefArray(obj.document_refs)) return { error: 'case document_refs must be an array of reference strings' };
  // Contract allows any phase string or null — do not over-restrict beyond that.
  if (obj.phase !== null && typeof obj.phase !== 'string') return { error: 'case phase must be a string or null' };
  if (!isNullableString(obj.fsm_chain_head)) return { error: 'case fsm_chain_head must be null or a string' };
  return { case: obj };
}

export function validateStatus(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return { error: 'status response is not an object' };
  if (!obj.counts || typeof obj.counts !== 'object' || Array.isArray(obj.counts)) {
    return { error: 'status response missing counts block' };
  }
  // Every contract status must carry a non-negative integer count; malformed
  // counts (strings, fractions, negatives, missing keys) reject the snapshot.
  for (const k of ALLOWED_STATUS) {
    if (!Number.isInteger(obj.counts[k]) || obj.counts[k] < 0) {
      return { error: `status counts malformed: ${k}=${String(obj.counts[k])} is not a non-negative integer` };
    }
  }
  return { status: obj };
}

function errText(reason) {
  if (!reason) return 'request failed';
  if (reason.name === 'AbortError') return 'request timed out';
  return String(reason.message || reason);
}

export async function fetchJson(api, url, timeoutMs = 4000) {
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = setTimeout(() => ctrl && ctrl.abort(), Math.max(1, timeoutMs));
  try {
    const res = await api(url, ctrl ? { signal: ctrl.signal } : {});
    if (!res || typeof res.ok !== 'boolean') throw new Error('api did not return a Response-like object');
    if (!res.ok) { const e = new Error(`HTTP ${res.status}`); e.status = res.status; throw e; }
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

// Poll one snapshot pair. Pure w.r.t. ctx: never calls setState.
export async function collect({ api, apiBase, caseId, timeoutMs = 4000, fixtureId = null }) {
  if (!isRealCaseId(caseId, fixtureId)) return { ok: false, kind: 'empty', error: 'no real case selected' };
  if (typeof api !== 'function') return { ok: false, kind: 'network', error: 'no fetch api available' };
  const base = String(apiBase || '/api').replace(/\/+$/, '');
  const [caseR, statusR] = await Promise.allSettled([
    fetchJson(api, `${base}/runtime/cases/${encodeURIComponent(caseId)}`, timeoutMs),
    fetchJson(api, `${base}/runtime/status`, timeoutMs),
  ]);
  if (caseR.status === 'fulfilled') {
    const v = validateCase(caseR.value, caseId);
    if (!v.case) return { ok: false, kind: 'mismatch', error: v.error };
    let status = null;
    let statusError = null;
    if (statusR.status === 'fulfilled') {
      const sv = validateStatus(statusR.value);
      if (sv.status) status = sv.status; else statusError = sv.error;
    } else {
      statusError = errText(statusR.reason);
    }
    return { ok: true, case: v.case, status, statusError };
  }
  if (caseR.reason && caseR.reason.status === 404) {
    // The runtime is answering; this id is simply not there (yet). Empty, not error.
    return { ok: false, kind: 'notfound', error: `runtime is up but has no case ${caseId} (yet)` };
  }
  // TypeError rejections are browser/Node machine text ('Failed to fetch',
  // 'fetch failed') — mark them raw so the UI phrases them in plain words (M4 C10).
  return { ok: false, kind: 'network', error: errText(caseR.reason),
           raw: !!(caseR.reason && caseR.reason.name === 'TypeError') };
}

// window.BALM.go(step) install — normalize, delegate to ctx.setStage, then mark manual nav.
export function installGo(targetWindow, ctx, markManual) {
  const w = targetWindow;
  if (!w || typeof w !== 'object' || !w.BALM || typeof w.BALM !== 'object') return false;
  w.BALM.go = function go(step) {
    const n = normalizeGo(step);
    const r = ctx.setStage(n ?? step); // unknown inputs throw in setStage, unmarked
    markManual();
    return r;
  };
  return true;
}

// --- controller module ------------------------------------------------------

export function createController(opts = {}) {
  const pollMs = opts.pollMs ?? 5000;
  const timeoutMs = opts.timeoutMs ?? 4000;
  const holdMs = opts.holdMs ?? 60000;

  let ctx = null;
  let timer = null;
  let inFlight = false;
  let manualHoldUntil = 0;
  let autoMoving = false;
  let bootDone = false; // before the first live snapshot, stage changes are not "user nav"
  let follow = true;
  const subs = [];

  function shouldPoll() {
    if (!ctx) return false;
    const s = ctx.state;
    if (s.mockMode) return false; // explicit mock mode never touches the network
    return isRealCaseId(s.caseId, ctx.mocks && ctx.mocks.case && ctx.mocks.case.case_id);
  }

  function markManual() { manualHoldUntil = Date.now() + holdMs; }

  function stopTimer() { if (timer !== null) { clearInterval(timer); timer = null; } }

  function syncTimer() {
    if (shouldPoll()) {
      if (timer === null) {
        timer = setInterval(() => { void tick(); }, pollMs);
        if (timer && typeof timer.unref === 'function') timer.unref(); // never hold Node open
        void tick();
      }
    } else {
      stopTimer();
    }
  }

  async function tick() {
    if (inFlight || !shouldPoll()) return;
    inFlight = true;
    // Capture the selection and context this tick belongs to BEFORE awaiting.
    const tickCtx = ctx;
    const tickCaseId = tickCtx.state.caseId;
    try {
      const r = await collect({
        api: tickCtx.api, apiBase: tickCtx.apiBase,
        caseId: tickCaseId, timeoutMs,
        fixtureId: tickCtx.mocks && tickCtx.mocks.case && tickCtx.mocks.case.case_id,
      });
      // Lifecycle guard: if we were destroyed (or re-inited with a new ctx),
      // mock mode took over, or the user switched cases while this request was
      // in flight, the snapshot no longer describes what is selected — drop it
      // rather than attribute it to the new selection.
      if (!ctx || ctx !== tickCtx) return;
      if (ctx.state.mockMode) return;
      if (ctx.state.caseId !== tickCaseId) return;
      apply(r);
    } finally {
      inFlight = false;
    }
  }

  function apply(r) {
    if (r.ok) {
      const patch = { case: r.case, source: 'live', lastError: r.statusError || null,
                      lastErrorKind: null, lastErrorRaw: false };
      if (r.status) patch.runtimeStatus = r.status;
      ctx.setState(patch);
      bootDone = true;
      const step = deriveStepForCase(r.case);
      // M4 C37: follow must never move the user BACKWARD — an intake case that
      // maps to step 1 must not re-collect a user answering the interview at
      // step 3 once the manual hold expires. Auto-move only when the derived
      // step is ahead of the current stage (the suggestion line still tells the
      // truth about what the runtime suggests).
      if (follow && step && !subjectMismatch(ctx.state) && step > ctx.state.stage && Date.now() >= manualHoldUntil) {
        autoMoving = true;
        try { ctx.setStage(step); } finally { autoMoving = false; }
      }
    } else if (r.kind === 'notfound' || r.kind === 'empty') {
      // The selected snapshot is unavailable: clear held runtime state with it,
      // so old daemon/status numbers are never attributed to another selection.
      ctx.setState({
        source: 'empty', case: null, runtimeStatus: null,
        lastError: r.kind === 'notfound' ? r.error : null,
        lastErrorKind: null, lastErrorRaw: false,
      });
    } else {
      // network / mismatch: keep the last canonical live snapshot, label the failure.
      ctx.setState({
        source: 'unavailable', lastError: r.error,
        lastErrorKind: r.kind, lastErrorRaw: r.raw === true,
      });
    }
  }

  function el(doc, tag, cls, text) {
    const n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function renderBody(s, c, host) {
    const doc = c.document;
    const mode = s.mockMode ? 'mock' : (s.source || 'empty');
    host.appendChild(el(doc, 'span', 'ctl-chip', SOURCE_LABEL[mode] || mode));
    const step = deriveStepForCase(s.case);
    const stepLabel = (n) => `step ${n} · ${(c.steps && c.steps[n - 1]) || n}`;

    if (mode === 'mock') {
      host.appendChild(el(doc, 'span', 'ctl-line',
        'Sample fixture shown because mock mode is on. This is not a real subject and not clinical data.'));
      const cs = s.case || (c.mocks && c.mocks.case);
      if (cs) {
        host.appendChild(el(doc, 'span', 'ctl-line',
          `sample · ${cs.case_id} · ${STATUS_LABEL[cs.status] || cs.status}` +
          (cs.phase ? ` · phase ${cs.phase}` : '') +
          (step ? ` · suggests ${stepLabel(step)}` : '')));
      }
      return;
    }

    // M4-CONTROLLER2 Y14: when the subject and the case are both known and their
    // patient refs differ, no case detail, no derived step, no following — an
    // honest refusal only. (Covers the held view in 'unavailable' mode too.)
    if (mode !== 'empty' && subjectMismatch(s)) {
      host.appendChild(el(doc, 'span', 'ctl-warn',
        'Warning: this case belongs to someone else, so it is not shown.'));
      return;
    }

    if (mode === 'live') {
      const cs = s.case;
      if (!cs) {
        // M4-CONTROLLER2 Y26: source claims live but no case object is loaded —
        // render the honest empty view; render() must never throw.
        host.appendChild(el(doc, 'span', 'ctl-line', 'Live spine. No case is loaded yet.'));
        return;
      }
      host.appendChild(el(doc, 'span', 'ctl-line',
        `${cs.case_id} · ${STATUS_LABEL[cs.status] || cs.status}` +
        (cs.phase ? ` · phase ${cs.phase}` : '')));
      host.appendChild(el(doc, 'span', 'ctl-line', step
        ? `runtime suggests ${stepLabel(step)}`
        : 'runtime has no step suggestion right now'));
      if (s.runtimeStatus && s.runtimeStatus.daemon) {
        const d = s.runtimeStatus.daemon;
        host.appendChild(el(doc, 'span', 'ctl-line',
          `daemon ${d.active ? 'active' : 'idle'} · ${d.ticks} ticks · last ${d.last_tick_ts || 'unknown'}`));
      }
      host.appendChild(el(doc, 'span', 'ctl-line', `last update ${cs.updated_ts || 'unknown'}`));
      if (s.lastError) host.appendChild(el(doc, 'span', 'ctl-warn', `partial: ${s.lastError}`));
      return;
    }

    if (mode === 'empty') {
      host.appendChild(el(doc, 'span', 'ctl-line',
        'No case selected yet. This shell only reads the case you opened — it never browses other subjects\' cases.'));
      if (s.lastError) host.appendChild(el(doc, 'span', 'ctl-warn', s.lastError));
      return;
    }

    // unavailable — plain words only (M4 C10): never print raw fetch/TypeError
    // text ("Failed to fetch"); the machine text stays in state.lastError.
    const detail = (s.lastErrorKind === 'network' && s.lastErrorRaw === true) ? null : (s.lastError || null);
    let msg;
    if (s.lastErrorKind === 'mismatch') {
      // the runtime answered — this is a refusal of its data, not a dead line
      msg = 'The runtime answered, but its data for this case was refused'
        + (detail ? ` (${detail})` : '') + '.';
    } else {
      msg = 'We could not reach the runtime.'
        + (s.case ? ` Showing the last saved view of ${s.case.case_id}.`
                  : ' There is no saved view to show yet.')
        + (detail ? ` (${detail})` : '');
    }
    host.appendChild(el(doc, 'span', 'ctl-warn', msg));
    if (s.case) {
      host.appendChild(el(doc, 'span', 'ctl-line',
        `holding last live snapshot: ${s.case.case_id} · ${STATUS_LABEL[s.case.status] || s.case.status}` +
        (s.case.phase ? ` · phase ${s.case.phase}` : '')));
    } else {
      const m = c.mocks && c.mocks.case;
      host.appendChild(el(doc, 'span', 'ctl-line', m
        ? `layout sample only: ${m.case_id} · ${m.status} · ${m.phase || 'no phase'} — a fixture, NOT this subject's data`
        : 'no snapshot to hold and no sample fixture available'));
    }
  }

  return {
    name: 'controller',
    async init(c) {
      ctx = c;
      if (typeof window !== 'undefined') installGo(window, ctx, markManual);
      if (typeof ctx.on === 'function') {
        subs.push(ctx.on('stage', () => { if (!autoMoving && bootDone) markManual(); }));
      }
      syncTimer();
      if (typeof ctx.on === 'function') {
        subs.push(ctx.on('state', () => syncTimer()));
      }
    },
    render(s, c) {
      const mount = c.mount || ctx && ctx.mount;
      if (!mount || !c.document) return;
      mount.textContent = '';
      const doc = c.document;
      const wrap = el(doc, 'div', 'ctl-wrap');
      const style = doc.createElement('style');
      style.textContent =
        '#controller-mount .ctl-wrap{display:flex;flex-direction:column;gap:4px;' +
        'padding:8px 10px;border:1px solid var(--line);border-radius:var(--r-2);' +
        'background:var(--surface);font:var(--font-mono,monospace);font-size:12px;color:var(--ink)}' +
        '#controller-mount .ctl-chip{align-self:flex-start;padding:1px 8px;border-radius:var(--r-pill);' +
        'border:1px solid var(--line-strong);background:var(--raised)}' +
        '#controller-mount .ctl-line{color:var(--muted)}' +
        '#controller-mount .ctl-warn{color:var(--fail-fg,var(--ink-strong))}';
      mount.appendChild(style);
      mount.appendChild(wrap);
      renderBody(s, c, wrap);
      // M4 C02: the follow control only makes sense once a case is selected —
      // with no case there is no runtime to follow, so render nothing.
      if (s && s.caseId) {
        const label = el(doc, 'label', 'ctl-follow');
        const box = el(doc, 'input');
        box.type = 'checkbox';
        box.checked = follow;
        box.addEventListener('change', () => {
          follow = !!(box.checked !== undefined ? box.checked : true);
          if (follow) void tick();
          this.render(ctx ? ctx.state : s, ctx || c);
        });
        label.appendChild(box);
        label.appendChild(el(doc, 'span', null, ' follow runtime'));
        wrap.appendChild(label);
      }
    },
    destroy() {
      stopTimer();
      while (subs.length) { const u = subs.pop(); if (typeof u === 'function') u(); }
      ctx = null;
    },
    // test/inspection hooks (not part of the shared-state contract)
    _debug() {
      return { polling: timer !== null, follow, bootDone, manualHoldUntil, shouldPoll: shouldPoll() };
    },
  };
}

const controller = createController();
export default controller;

if (typeof window !== 'undefined' && window.BALMHooks) {
  window.BALMHooks.register('controller', controller);
}
