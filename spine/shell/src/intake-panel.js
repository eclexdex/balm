// INTAKE-WIRE seat (2026-11-03): dynamic adaptive intake on the LOCAL interview lane.
// The browser talks to the SHELL only (relative /api routes; CSP connect-src 'self' in the shell
// enforces it). The shell proxies to spine-interview on loopback. No cloud URL exists in this file.
//
// Stopping rule (plan_version semantics): the finish state is shown ONLY when the LANE says so —
// type 'all_sections_complete' or status 'completed' on a lane response. This module never
// invents its own completion, never counts turns, and never stops on its own judgment.
// Degradation (B6 lesson): lane unreachable or 5xx -> VISIBLE banner "adaptive intake unavailable —
// static fallback" + classic static fields. Never a silent swap; recovery is also announced.

export const SEED_QUESTION_ID = 'bg_main_concern'; // the plan's own chief-complaint question

// ------------------------------------------------------------------ pure core (tested)
export function seedText(cc, site) {
  const c = String(cc ?? '').trim(), s = String(site ?? '').trim();
  return `Chief complaint: ${c}. Site: ${s}.`;
}

export function errorStatus(err) {
  return typeof err?.httpStatus === 'number' ? err.httpStatus : null;
}

export function isDegradedError(err) {
  // Degradation class = the LANE (or the shell→lane hop) cannot answer: transport failure (no HTTP
  // status), any 5xx, or an explicit 'unavailable' from the shell proxy. 4xx (consent, resume_required,
  // subject mismatch) and sample-mode guards are NOT lane-down.
  const st = errorStatus(err);
  if (st === null || st === 0) return !(err && err.sampleMode === true);
  if (st >= 500) return true;
  return typeof err?.message === 'string' && /unavailable/i.test(err.message);
}

export function isResumeRequired(err) {
  return (errorStatus(err) === 409) && /resume_required/.test(String(err?.message || ''));
}

export function viewFor(resp) {
  if (!resp || typeof resp !== 'object') return { view: 'answer', hint: 'waiting' };
  if (resp.type === 'all_sections_complete' || resp.status === 'completed') return { view: 'finish' };
  if (resp.type === 'crisis_notice' || resp.status === 'paused_crisis') return { view: 'answer', hint: 'crisis' };
  if (resp.status === 'paused' || resp.type === 'resume_required') return { view: 'resume' };
  if (resp.question || resp.pending_question) return { view: 'answer', hint: 'question' };
  return { view: 'answer', hint: 'waiting' }; // lane asked a question in prose (ack/waiting turn)
}

export function prefillFor(resp, seed, seedSent) {
  if (seedSent || !seed) return '';
  const q = resp?.question || null;
  return (q && q.id === SEED_QUESTION_ID) ? seed : '';
}

// ------------------------------------------------------------------ DOM mount (thin renderer)
const STATIC_FIELDS = [
  ['sb_name', 'Preferred name', 'text'],
  ['sb_birth_year', 'Birth year', 'text'],
  ['sb_sex_at_birth', 'Sex given at birth', 'text'],
  ['sb_main_concern', 'Main health concern (chief complaint + site)', 'textarea'],
  ['sb_language', 'Preferred language for health topics', 'text'],
];

export function mountIntake(deps) {
  // deps: { $, root, esc, mode():'synthetic'|'real', request(route,body), status(id,text,err),
  //         guard(fn,pending) -> runs fn under the panel's busy/status discipline (throws on error),
  //         ensureConsent(), planVersion(v), onResult(resp), afterComplete(), announce(text) }
  const { $, root, esc } = deps;
  let session = null, seed = null, seedSent = false, degraded = false;
  let sectionsDone = [], lastQuestionId = null, lanePlanVersion = '', pendingAnswerText = null;

  root.innerHTML = `
<div class="panel intake-panel">
  <p class="muted" id="intake-lane-badge" role="status">Checking the local interview engine…</p>
  <p id="intake-degraded" class="callout honest intake-degraded" role="alert" hidden>Adaptive intake unavailable — static fallback. <span id="intake-degraded-why"></span> <button type="button" class="btn quiet" id="intake-retry">Retry adaptive intake</button></p>
  <form id="intake-seed-form">
    <h2>Start your intake</h2>
    <p class="muted">Two questions to begin. The interview then adapts to each answer, on BALM's own local model — never a public cloud service.</p>
    <label class="field"><span>Chief complaint (in your own words)</span><textarea id="intake-cc" required maxlength="1000" placeholder="${deps.mode() === 'real' ? 'What brings you in?' : 'Make up a complaint for the sample subject'}" autocomplete="off"></textarea></label>
    <label class="field"><span>Site (where it is, in your own words)</span><input id="intake-site" required maxlength="200" placeholder="${deps.mode() === 'real' ? 'For example: lower back, left side' : 'Any made-up location'}" autocomplete="off"></label>
    <button class="btn primary" type="submit" id="intake-begin">Begin adaptive intake</button>
  </form>
  <div id="intake-static" hidden>
    <h2>Static intake (fallback)</h2>
    <p class="muted">These classic fields are held in this page only. The interview lane is down, so NOTHING has been recorded; nothing has been marked complete.</p>
    <form id="intake-static-form">${STATIC_FIELDS.map(([id, label, kind]) => kind === 'textarea'
      ? `<label class="field"><span>${esc(label)}</span><textarea id="${id}" maxlength="2000"></textarea></label>`
      : `<label class="field"><span>${esc(label)}</span><input id="${id}" maxlength="200" autocomplete="off"></label>`).join('')}
      <button class="btn primary" type="submit" id="intake-static-save">Save to this page only</button></form>
    <p id="intake-static-status" role="status" class="muted"></p>
  </div>
  <div id="intake-question" hidden>
    <div id="intake-question-region" aria-live="polite">
      <p id="interview-message" role="status"></p>
      <p class="muted" id="intake-question-meta"></p>
      <p class="intake-q" id="intake-question-text"></p>
    </div>
    <form id="interview-form" hidden>
      <label class="field"><span id="interview-answer-label">${deps.mode() === 'real' ? 'Your answer' : 'Made-up answer'}</span><textarea id="interview-answer" required maxlength="2000" placeholder="${deps.mode() === 'real' ? 'Answer as yourself, truthfully' : 'Use only synthetic details'}" autocomplete="off"></textarea></label>
      <button class="btn primary" type="submit" id="interview-send">Send ${deps.mode() === 'real' ? 'answer' : 'sample answer'}</button>
    </form>
    <button type="button" class="btn quiet" id="interview-resume" hidden>Continue where you left off</button>
  </div>
  <div id="intake-finish" hidden>
    <p id="intake-finish-text" role="status"></p>
    <button type="button" class="btn primary" id="interview-complete" hidden>Finish interview</button>
  </div>
  <p id="interview-status" role="status"></p>
</div>`;

  function setHidden(id, v) { const el = $(id); if (el) el.hidden = v; }
  function setText(id, t) { const el = $(id); if (el) el.textContent = t; }

  async function preflight() {
    try {
      const h = await deps.request('/interview/health');
      lanePlanVersion = h.plan_version || '';
      setText('intake-lane-badge', `Local interview engine: ${h.model || 'unknown model'} · plan ${h.plan_version || '?'} · prompts ${h.prompt_version || '?'}`);
      if (degraded) exitDegraded('The engine answered again — ');
    } catch (e) {
      setText('intake-lane-badge', 'The local interview engine could not be reached.');
      if (!session) enterDegraded('The interview engine did not answer its health check.');
    }
  }

  function enterDegraded(why) {
    if (degraded) return;
    degraded = true;
    setHidden('intake-degraded', false);
    setText('intake-degraded-why', why || 'The interview lane did not answer; nothing was lost that was already sent, and nothing was marked complete.');
    setHidden('intake-static', false);
    const mc = $('sb_main_concern');
    if (mc && !mc.value) mc.value = seed || '';
    setHidden('intake-question', session ? false : true);
    setHidden('interview-form', true);
    setHidden('interview-resume', !session);
    if (session) $('interview-resume').textContent = 'Retry adaptive interview';
    deps.announce('Adaptive intake unavailable. Static fallback is shown.');
    deps.status('interview-status', 'Adaptive intake unavailable — static fallback.', true);
  }

  function exitDegraded(prefix) {
    degraded = false;
    setHidden('intake-degraded', true);
    setHidden('intake-static', true);
    deps.status('interview-status', (prefix || '') + 'Adaptive intake restored.');
    deps.announce('Adaptive intake restored.');
  }

  async function retry() {
    try {
      if (session) { await deps.guard(async () => showResult(await deps.request(`/interview/sessions/${encodeURIComponent(session)}/resume`, {})), 'Reopening where you left off…'); }
      else { await deps.guard(async () => { await deps.ensureConsent(); showResult(await deps.request('/interview/sessions', { section: 'background' })); }, 'Starting the adaptive intake…'); }
      exitDegraded();
    } catch (e) { /* preflight/next attempt will re-show the banner; error text below */ deps.status('interview-status', e.message, true); }
  }

  async function beginSeed(e) {
    if (e && e.preventDefault) e.preventDefault();
    const cc = $('intake-cc').value, site = $('intake-site').value;
    seed = seedText(cc, site);
    try {
      await deps.guard(async () => {
        await deps.ensureConsent();
        const result = await deps.request('/interview/sessions', { section: 'background' });
        session = result.session_id || session;
        setHidden('intake-seed-form', true);
        showResult(result);
      }, 'Starting the adaptive intake…');
    } catch (err) {
      if (isDegradedError(err)) enterDegraded('The interview lane could not be reached: ' + err.message);
      else deps.status('interview-status', err.message, true);
    }
  }

  function showResult(result) {
    if (!result || typeof result !== 'object') return;
    if (result.session_id) session = result.session_id;
    for (const s of [...(result.sections_completed_now || []), ...((result.progress && result.progress.sections_completed) || [])]) {
      if (s && !sectionsDone.includes(s)) sectionsDone.push(s);
    }
    if (deps.onResult) deps.onResult(result);
    const v = viewFor(result);
    setHidden('intake-question', v.view === 'finish');
    setHidden('intake-finish', v.view !== 'finish');
    setHidden('intake-seed-form', true);
    setText('interview-message', result.message || (result.question && result.question.text) || (result.pending_question && result.pending_question.text) || 'No new question is available.');
    const q = result.question || null;
    lastQuestionId = q ? q.id : lastQuestionId;
    if (v.view === 'finish') {
      setHidden('interview-form', true); setHidden('interview-resume', true);
      const secs = (result.progress && result.progress.sections_completed) || sectionsDone;
      setText('intake-finish-text', (result.message || 'The interview plan is complete.') + ` Sections completed by the plan: ${secs.length ? secs.join(', ') : 'none recorded'}.`);
      setHidden('interview-complete', result.status === 'completed'); // lane already closed it -> no second finish
      deps.announce('The interview plan is complete.');
    } else if (v.view === 'resume') {
      setHidden('interview-form', true); setHidden('interview-resume', false);
      $('interview-resume').textContent = 'Continue where you left off';
    } else {
      setHidden('interview-resume', true);
      $('interview-form').hidden = false;
      const meta = q ? `${q.section_title || q.section || ''} · question ${q.position ? q.position.index + ' of ' + q.position.total : '?'} · plan v${lanePlanVersion || '?'}` : '';
      setText('intake-question-meta', meta);
      setText('intake-question-text', q ? q.text : '');
      setText('interview-answer-label', v.hint === 'crisis' ? 'Reply continue or stop'
        : v.hint === 'waiting' ? 'Your reply'
        : (deps.mode() === 'real' ? 'Your answer' : 'Made-up answer'));
      const pre = prefillFor(result, seed, seedSent);
      $('interview-answer').value = pre;
      if (pre) deps.announce('Your opening answers are prefilled here — edit or send as they are.');
    }
    const flags = Array.isArray(result.flags) && result.flags.length ? ` · flags: ${result.flags.join(',')}` : '';
    deps.status('interview-status', `Live session ${result.session_id || session || ''} · ${result.status || 'open'} · turn ${result.turn ?? ''}${flags}`);
  }

  async function sendAnswer(e) {
    if (e && e.preventDefault) e.preventDefault();
    const answer = $('interview-answer').value;
    const asked = lastQuestionId;
    try {
      await deps.guard(async () => {
        const result = await deps.request(`/interview/sessions/${encodeURIComponent(session)}/turn`, { answer });
        pendingAnswerText = null;
        if (asked === SEED_QUESTION_ID) seedSent = true;
        showResult(result);
      }, 'Sending your answer…');
    } catch (err) {
      if (isResumeRequired(err)) { setHidden('interview-resume', false); $('interview-resume').textContent = 'Continue where you left off'; deps.status('interview-status', 'The session paused mid-answer; press Continue to recover.', true); }
      else if (isDegradedError(err)) { pendingAnswerText = answer; enterDegraded('Your last answer could not be delivered — it was NOT recorded. The static fallback below is a place to keep it; nothing was marked complete.'); }
      else deps.status('interview-status', err.message, true);
    }
  }

  async function resume(e) {
    try {
      await deps.guard(async () => showResult(await deps.request(`/interview/sessions/${encodeURIComponent(session)}/resume`, {})), 'Opening where you left off…');
      if (degraded) exitDegraded();
    } catch (err) {
      if (isDegradedError(err)) enterDegraded('The interview lane could not be resumed: ' + err.message);
      else deps.status('interview-status', err.message, true);
    }
  }

  async function finish(e) {
    try {
      await deps.guard(async () => {
        const result = await deps.request(`/interview/sessions/${encodeURIComponent(session)}/complete`, {});
        showResult({ ...result, type: result.type || 'session_closed' });
        if (deps.afterComplete) deps.afterComplete();
      }, 'Finishing…');
    } catch (err) { deps.status('interview-status', err.message, true); }
  }

  function saveStatic(e) {
    if (e && e.preventDefault) e.preventDefault();
    const rec = {};
    for (const [id] of STATIC_FIELDS) { const el = $(id); rec[id.replace('sb_', '')] = el ? el.value : ''; }
    if (deps.onFallback) deps.onFallback(rec);
    setText('intake-static-status', 'Held in this page only. The interview lane is down; nothing has been recorded and nothing is marked complete.');
  }

  function resetForSubject() {
    session = null; seed = null; seedSent = false; sectionsDone = []; lastQuestionId = null; pendingAnswerText = null;
    setHidden('intake-seed-form', false); setHidden('intake-question', true); setHidden('intake-finish', true);
    const a = $('interview-answer'); if (a) a.value = '';
    const cc = $('intake-cc'); if (cc) cc.value = '';
    const site = $('intake-site'); if (site) site.value = '';
  }

  function onConsentChange(active) {
    if (active === false && !degraded) {
      setHidden('interview-form', true); setHidden('interview-resume', true); setHidden('interview-complete', true);
      setText('interview-message', 'You withdrew your consent, so the interview is stopped.');
    }
  }

  // wire
  $('intake-seed-form').onsubmit = beginSeed;
  $('interview-form').onsubmit = sendAnswer;
  $('interview-resume').onclick = resume;
  $('interview-complete').onclick = finish;
  $('intake-retry').onclick = () => { retry(); };
  $('intake-static-form').onsubmit = saveStatic;
  preflight();

  return { showResult, enterDegraded, exitDegraded, resetForSubject, onConsentChange, preflight, retry,
           debugState: () => ({ session, seed, seedSent, degraded, sectionsDone, lastQuestionId }) };
}
