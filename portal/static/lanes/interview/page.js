/* BALM Interview page (CONTRACT §8 addendum E11) — the AI intake interview
 * over /api/interview: adaptive one-question-at-a-time with a visible
 * static fallback, encrypted transcript, and sharing one interview with one
 * named clinician (the Sharing tab, sharing.js). Notes and closing belong to
 * the person an interview was shared with, where its owner allowed them.
 *
 * Behavior ported from the approved spine prototype's interview panel
 * (reference/spine-shell/onboarding.js): create -> question -> turn ->
 * stop conditions, resume-from-refresh (GET returns the pending question).
 * Kit-only classes (E10: V4 via v4.css + balm.css); page.css adds layout
 * scoped under .lane-interview. Kit imported with a RELATIVE specifier so
 * node --test can resolve it (LOOK note on the BOARD). */
import { h, el, ui } from '../../kit/balm.js';
import { mountMic, probeSpeech } from '../../shell/onboard_mic.js';
import {
  INTRO, EMERGENCY_LINE, NO_STANDARD_LEFT, TOPIC_PRESETS, MAX_TURNS_CHOICES, apiErrorText, canAnswer, canClose,
  canExportShared, canReview, caseChoices, caseRefValid, caseTitle, degradeText, emergencyCalls, exportUrl,
  failedSendText, finishLabel, isConsentBlock, normalizeTopic, progressText, refusalOf, sharedBanner, sharedWithLine,
  sourceChip, statusFor, statusLabel, statusTone, summaryBadges, turnRow, wantsSendKey,
} from './model.js';
import { loadSharing, renderNotice, renderSharing } from './sharing.js';

const CSS_HREF = '/static/lanes/interview/page.css';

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

export default { mount, unmount };

let alive = false;
let controller = null;
/* The microphone under the answer box (2026-11-10): the one the onboarding interview uses.
 * It is there only when this server has speech set up and this person may use it; the
 * words go into the answer box and are sent only when the person presses Send answer. */
let activeMic = null;

function dropMic() {
  if (activeMic) { try { activeMic.destroy(); } catch { /* already gone */ } }
  activeMic = null;
}

/* ---------------------------------------------------------------- mount */
async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = {
    sessions: [], counts: null, session: null, turns: [], pending: null,
    reviews: [], degraded: null, notice: null, busy: false, sending: false,
    cases: [],
    // ERRATA E41: the server's emergency notice (level now) or quiet line (level past)
    // for the latest thing the person wrote; what is typed for the question waiting
    // ({turnId, text}); a "carry on" in flight
    emergency: null, draft: null, asking: false,
    // `shared` is set while the open interview is someone else's, shared with
    // this account; `sharing` is the person's own sharing (sharing.js)
    shared: null, sharing: null, sharingFailed: false, inbox: [], myCode: null,
    shareForm: null, shareSaid: '',
  };
  const view = build(target, state, ctx);
  const thisMount = controller;
  void import('./conversations.js').then(async ({ mountConversations }) => {
    if (!alive || thisMount !== controller) return;
    // hand the page's abort signal to the panel: an unmount during the first
    // status GET (or this import) must tear it down at once, and a late
    // reply must draw nothing into a section that is already gone
    const release = await mountConversations(view.conversations, ctx,
      controller ? { signal: controller.signal } : undefined);
    if (!alive || thisMount !== controller) { release?.(); return; }
    unmountConversations = release;
  }).catch(() => {
    // A disabled or unavailable appointments service must not replace Intake.
    if (alive && thisMount === controller) el.clear(view.conversations);
  });
  await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view),
    loadCases(state, ctx), loadSharing(state, (path, opts) => call(state, ctx, path, opts))]);
  view.renderShare();
  renderList(state, view, ctx); // its status words need the sharing (ERRATA E41)
  await openFirstOrShowEmpty(state, ctx, view);
  return view;
}

let unmountConversations = null;
function unmount() {
  alive = false;
  unmountConversations?.();
  unmountConversations = null;
  dropMic();
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
}

async function call(state, ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

/* ------------------------------------------------------------------ view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-interview stack' });

  const head = h('div', { class: 'page-head' },
    h('h1', null, 'Interview'),
    h('p', { class: 'sub' }, INTRO),
    h('p', { class: 'sub iv-911' }, EMERGENCY_LINE));
  root.appendChild(head);

  // ERRATA E41: an emergency notice comes before everything else on the page
  view.emergencyBox = h('div', { class: 'iv-emergencybox' });
  root.appendChild(view.emergencyBox);

  view.conversations = h('section', { class: 'iv-private', 'aria-label': 'Private appointments' });
  root.appendChild(view.conversations);

  view.statsBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.statsBox);

  view.noticeBox = h('div', { role: 'status' });
  root.appendChild(view.noticeBox);
  // the one-time message for people whose interviews were open under the old sharing rule
  view.shareNoticeBox = h('div', { class: 'iv-share-noticebox' });
  root.appendChild(view.shareNoticeBox);
  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);

  const tabLive = h('button', { class: 'tab', type: 'button', role: 'tab', 'aria-selected': 'true' }, 'Interview');
  const tabList = h('button', { class: 'tab', type: 'button', role: 'tab', 'aria-selected': 'false' }, 'All my interviews');
  const tabShare = h('button', { class: 'tab iv-tab-share', type: 'button', role: 'tab', 'aria-selected': 'false' }, 'Sharing');
  const tabs = h('div', { class: 'tabs', role: 'tablist' }, tabLive, tabList, tabShare);
  root.appendChild(tabs);

  view.livePanel = h('div', { class: 'stack', role: 'tabpanel' });
  view.listPanel = h('div', { class: 'stack', role: 'tabpanel', hidden: '' });
  view.sharePanel = h('div', { class: 'stack iv-share', role: 'tabpanel', hidden: '' });
  root.appendChild(view.livePanel);
  root.appendChild(view.listPanel);
  root.appendChild(view.sharePanel);

  const panels = [['live', tabLive, view.livePanel], ['list', tabList, view.listPanel],
    ['share', tabShare, view.sharePanel]];
  const setTab = (which) => {
    for (const [name, tab, panel] of panels) {
      tab.setAttribute('aria-selected', which === name ? 'true' : 'false');
      if (which === name) panel.removeAttribute('hidden');
      else panel.setAttribute('hidden', '');
    }
  };
  tabLive.addEventListener('click', () => setTab('live'));
  tabList.addEventListener('click', () => setTab('list'));
  tabShare.addEventListener('click', () => setTab('share'));
  view.setTab = setTab;

  const shareHooks = {
    call: (path, opts) => call(state, ctx, path, opts),
    setTab,
    // someone else's interview, shared with this account: opens in the Interview tab
    openShared: (sid) => { setTab('live'); openSession(state, ctx, view, sid); },
    // sharing changed: the notice, the "who can read this" line and what is
    // waiting for a clinician follow
    changed: () => {
      renderNotice(view.shareNoticeBox, state, shareHooks); renderLive(state, view, ctx);
      renderList(state, view, ctx); loadSummary(state, ctx, view);
    },
  };
  view.renderShare = () => {
    renderNotice(view.shareNoticeBox, state, shareHooks);
    renderSharing(view.sharePanel, state, shareHooks);
  };
  view.shareThis = (sid) => {
    state.shareForm = { sessionId: sid, code: '', person: null, error: '', busy: false };
    state.shareSaid = '';
    view.renderShare();
    setTab('share');
  };

  buildLive(view.livePanel, state, ctx, view);
  buildList(view.listPanel, state, ctx, view);
  target.appendChild(root);
  return view;
}

/* ------------------------------------------------------- interview panel */
function buildLive(panel, state, ctx, view) {
  el.clear(panel);

  view.newForm = h('form', { class: 'card iv-new', 'aria-label': 'Start an interview' },
    h('div', { class: 'card-head' }, h('h2', null, 'Start a new interview')),
    h('div', { class: 'card-body stack' },
      h('label', { class: 'field' },
        h('span', null, 'What is it about?'),
        h('input', {
          class: 'input iv-topic', type: 'text', list: 'iv-topics',
          placeholder: 'For example: new patient history', autocomplete: 'off',
          'aria-label': 'What the interview is about',
        }),
        h('datalist', { id: 'iv-topics' },
          ...TOPIC_PRESETS.map((t) => h('option', { value: t }, t)))),
      h('label', { class: 'field' },
        h('span', null, 'How many questions at most?'),
        h('select', { class: 'select iv-maxturns', 'aria-label': 'Most questions to ask' },
          ...MAX_TURNS_CHOICES.map((v) => h('option', { value: v },
            v === '6' ? 'Up to 6 (short)' : v === '12' ? 'Up to 12 (usual)' : `Up to ${v} (thorough)`)))),
      h('p', { class: 'iv-new-error', role: 'alert', hidden: '' }),
      h('div', { class: 'cluster' },
        h('button', { class: 'btn btn-primary', type: 'submit' }, 'Start interview')),
      h('p', { class: 'muted' },
        'You get one question at a time and can stop whenever you like. BALM’s built-in AI chooses the questions; '
        + 'if it is not available, a standard written question set is used instead and you are told.')));
  view.newForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const topic = view.newForm.querySelector('.iv-topic').value;
    const max = parseInt(view.newForm.querySelector('.iv-maxturns').value, 10) || 12;
    startSession(state, ctx, view, topic, max);
  });
  // While an interview is being answered the current question comes first and
  // "start another" is folded away below it; otherwise the form leads the page.
  view.formTop = h('div', { class: 'iv-formtop' });
  view.formLater = h('details', { class: 'iv-formlater', hidden: '' },
    h('summary', null, 'Start another interview'));
  view.formTop.appendChild(view.newForm);

  view.liveWrap = h('div', { class: 'stack iv-live' });
  panel.appendChild(view.formTop);
  panel.appendChild(view.liveWrap);
  panel.appendChild(view.formLater);
  renderLive(state, view, ctx);
}

function placeForm(state, view) {
  // folded below while a question is being answered, and while reading an
  // interview someone else shared (their interview leads the page)
  const answering = !!state.shared || canAnswer(state.session);
  const home = answering ? view.formLater : view.formTop;
  if (view.newForm.parentNode !== home) home.appendChild(view.newForm);
  if (answering) view.formLater.removeAttribute('hidden');
  else view.formLater.setAttribute('hidden', '');
}

function renderLive(state, view, ctx) {
  el.clear(view.liveWrap);
  renderEmergency(state, view);
  renderDegraded(state, view);
  placeForm(state, view);
  const sess = state.session;
  if (!sess) {
    view.liveWrap.appendChild(ui.emptyState('No interview open yet',
      'Start one above. You can also reopen an earlier one under “All my interviews”.'));
    return;
  }
  const mine = !state.shared;

  if (!mine) {
    // someone else's interview: say whose, until when, and that looking is recorded
    const back = h('button', { class: 'btn btn-quiet iv-shared-back', type: 'button' }, 'Back to my interviews');
    back.addEventListener('click', () => {
      state.shared = null; state.session = null; state.turns = []; state.pending = null; state.reviews = [];
      state.emergency = null;
      openFirstOrShowEmpty(state, ctx, view);
    });
    view.liveWrap.appendChild(h('div', { class: 'callout human iv-shared-banner stack', role: 'note' },
      h('p', null, sharedBanner(state.shared, ui.fmtDate)),
      h('div', { class: 'cluster' }, back)));
  }

  // "Awaiting review" only while someone can read it (ERRATA E41); an interview
  // shared with this account is, by definition, shared
  const st = mine ? statusFor(sess, state.sharing ? state.sharing.allows : null)
    : { label: statusLabel(sess.status), tone: statusTone(sess.status) };
  view.liveWrap.appendChild(h('div', { class: 'iv-title' },
    h('h2', null, sess.topic || 'Interview'),
    h('div', { class: 'cluster' },
      ui.badge(st.label, st.tone),
      mine && canAnswer(sess) && state.pending ? null
        : h('span', { class: 'muted' }, progressText(sess, null)))));

  if (mine) {
    renderSafety(state, view);
    if (canAnswer(sess) && state.pending) renderQuestion(state, view, ctx);
    else if (canAnswer(sess)) renderWaiting(state, view, ctx);
    else renderFinished(state, view, ctx);
  }

  renderTranscript(state, view);
  renderAbout(state, view, ctx, sess);
  renderReviews(state, view, ctx);
}

/* Where this interview stands, the case it belongs to, and a copy to keep. */
function renderAbout(state, view, ctx, sess) {
  const facts = h('dl', { class: 'iv-facts' });
  const fact = (k, v) => facts.appendChild(h('div', { class: 'iv-fact' },
    h('dt', { class: 'muted' }, k), h('dd', null, v)));
  if (sess.created) fact('Started', ui.fmtDate(sess.created));
  fact('Answers saved', String(sess.answered ?? 0));
  if (sess.finish_reason) fact('How it ended', finishLabel(sess.finish_reason, !!state.shared));
  if (state.shared) {
    // shared with this account: a copy only where its owner allowed one
    view.liveWrap.appendChild(h('div', { class: 'card iv-session' },
      h('div', { class: 'card-head' }, h('h2', null, 'About this interview')),
      h('div', { class: 'card-body stack' },
        facts,
        canExportShared(state.shared)
          ? h('div', { class: 'cluster' },
            h('a', { class: 'btn btn-quiet iv-export', href: exportUrl(sess.id, 'txt') }, 'Download a copy'),
            h('span', { class: 'muted' }, 'A text file of every question and answer. Downloading it is recorded.'))
          : h('p', { class: 'muted iv-noexport' }, 'The person who shared this did not allow copies to be downloaded.'))));
    return;
  }
  const share = h('button', { class: 'btn btn-quiet iv-share-this', type: 'button' }, 'Share this interview');
  share.addEventListener('click', () => view.shareThis(sess.id));
  view.liveWrap.appendChild(h('div', { class: 'card iv-session' },
    h('div', { class: 'card-head' }, h('h2', null, 'About this interview')),
    h('div', { class: 'card-body stack' },
      facts,
      caseRow(state, ctx, view, sess),
      h('div', { class: 'cluster' },
        h('a', { class: 'btn btn-quiet iv-export', href: exportUrl(sess.id, 'txt') }, 'Download the transcript'),
        h('span', { class: 'muted' }, 'A text file of every question and answer, to keep or hand to your care team.')),
      h('div', { class: 'cluster iv-sharedwith' },
        h('span', { class: 'muted iv-sharedwith-line' },
          sharedWithLine(state.sharing && state.sharing.allows, sess.id, ui.fmtDate)),
        share))));
}

/* the ONE pending question + the answer box (the applicant's human act) */
function renderQuestion(state, view, ctx) {
  const pend = state.pending;
  if (!pend) return;
  const chip = sourceChip(pend);
  const badge = ui.badge(chip.text, chip.tone);
  if (chip.title) badge.setAttribute('title', chip.title);
  const cap = state.session && state.session.max_turns;
  const card = h('div', { class: 'card iv-question' },
    h('div', { class: 'card-head' },
      h('p', { class: 'eyebrow' }, `Question ${pend.idx + 1}${cap ? ` of up to ${cap}` : ''}`),
      h('h2', null, pend.question)),
    h('div', { class: 'card-body stack' },
      h('div', { class: 'cluster' }, badge,
        chip.model ? h('span', { class: 'muted iv-model' }, `Model: ${chip.model}`) : null),
      answerForm(state, ctx, view)));
  view.liveWrap.appendChild(card);
}

function answerForm(state, ctx, view) {
  const pend = state.pending;
  const box = h('textarea', {
    class: 'textarea iv-answer', rows: '4', maxlength: '4000', id: 'iv-answer-box',
    placeholder: 'Type your answer in your own words.',
    'aria-label': 'Your answer',
  });
  // ERRATA E41: what was typed for this question comes back whenever the box is
  // drawn again (a failed send, a redraw), and never into another question's box
  if (pend && state.draft && state.draft.turnId === pend.id) box.value = state.draft.text;
  box.addEventListener('keydown', (ev) => {
    if (wantsSendKey(ev)) { ev.preventDefault(); sendAnswer(state, ctx, view, box.value); }
  });
  const send = h('button', { class: 'btn btn-primary', type: 'submit', disabled: '' }, 'Send answer');
  const done = h('button', { class: 'btn btn-quiet', type: 'button' }, 'I’m done, finish the interview');
  const counter = h('span', { class: 'muted iv-counter', role: 'status' }, '0 of 4000 characters');
  const syncCounter = () => {
    const len = (box.value || '').length;
    counter.textContent = `${len} of 4000 characters`;
    send.disabled = state.sending || len === 0;
    if (pend) state.draft = { turnId: pend.id, text: box.value || '' };
  };
  box.addEventListener('input', syncCounter);
  // One question to the server per page, however many questions are answered.
  if (!state.speech) state.speech = probeSpeech(ctx.api);
  const micSlot = h('div', { class: 'iv-mic' });
  dropMic();
  activeMic = mountMic(micSlot, { api: ctx.api, h, input: box, found: state.speech, onInsert: syncCounter });
  const form = h('form', { class: 'stack' },
    h('label', { class: 'field', for: 'iv-answer-box' }, h('span', null, 'Your answer')),
    box,
    micSlot,
    h('p', { class: 'muted iv-hint' }, 'Press Enter to send. Hold Shift and press Enter for a new line.'),
    h('div', { class: 'cluster' }, send, done, counter));
  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    sendAnswer(state, ctx, view, box.value);
  });
  done.addEventListener('click', () => finishSession(state, ctx, view, 'manual'));
  view.answerBox = box;
  view.sendBtn = send;
  syncCounter();
  return form;
}

/* ERRATA E41: an interview that can still be answered but has no question
 * waiting — paused by an emergency notice, a question call that never finished,
 * or a model that did not answer once every standard question was asked. The
 * person carries on (one question is asked) or finishes it. */
function renderWaiting(state, view, ctx) {
  const sess = state.session;
  const started = (sess.asked ?? 0) > 0;
  const go = h('button', { class: 'btn btn-primary iv-next', type: 'button' },
    started ? 'Carry on with the interview' : 'Start the questions');
  const fin = h('button', { class: 'btn btn-quiet iv-finish', type: 'button' }, 'Finish the interview');
  if (state.asking) { go.disabled = true; fin.disabled = true; }
  go.addEventListener('click', () => {
    go.disabled = true; fin.disabled = true;
    askNext(state, ctx, view);
  });
  fin.addEventListener('click', () => {
    if (state.asking) return;
    go.disabled = true; fin.disabled = true;
    finishSession(state, ctx, view, 'manual');
  });
  view.liveWrap.appendChild(h('div', { class: 'card iv-waiting' },
    h('div', { class: 'card-head' },
      h('p', { class: 'eyebrow' }, 'Paused'),
      h('h2', null, started ? 'The interview is paused' : 'The questions have not started')),
    h('div', { class: 'card-body stack' },
      h('p', null, started ? 'Your answers so far are saved. Nothing more is asked until you carry on.'
        : 'Nothing has been asked yet.'),
      h('p', { class: 'muted' }, 'When you are ready, carry on and the next question is asked. Or finish the interview here.'),
      h('div', { class: 'cluster' }, go, fin))));
}

/* completion state: honest stop reason + what happens next (human review) */
function renderFinished(state, view, ctx) {
  const sess = state.session;
  // a finished interview waits for a clinician only once it is shared with one
  const allows = state.sharing && state.sharing.allows;
  const sharedNow = (allows || []).some((g) => g.session_id === sess.id && g.status === 'active');
  const next = sess.status === 'reviewed'
    ? `Your answers are saved. ${sharedWithLine(allows, sess.id, ui.fmtDate)} You can still read everything below, and download a copy.`
    : 'A clinician has read this interview and closed it. The transcript stays in your record.';
  const head = sess.status !== 'reviewed' ? 'Closed'
    : sharedNow ? 'Waiting for clinician review' : 'Finished. Not shared with anyone';
  view.liveWrap.appendChild(h('div', { class: 'card iv-finished' },
    h('div', { class: 'card-head' },
      h('p', { class: 'eyebrow' }, 'Interview finished'),
      h('h2', null, head)),
    h('div', { class: 'card-body stack' },
      h('p', null, `${finishLabel(sess.finish_reason) || 'The interview was finished'}.`),
      h('p', { class: 'muted' }, next))));
}

function renderTranscript(state, view) {
  // the question being answered right now is shown above, not repeated here
  const pend = state.pending;
  const turns = state.turns.filter((t) => !(pend && !state.shared && canAnswer(state.session) && !t.answer
    && t.idx !== undefined && t.idx === pend.idx));
  if (!turns.length) return;
  const rows = turns.map((t) => {
    const r = turnRow(t, state.turns.indexOf(t));
    return h('div', { class: 'row iv-turn' },
      h('div', { class: 'cluster' },
        h('span', { class: 'muted iv-qn' }, `Question ${r.n}`),
        ui.badge(r.source, r.tone === 'pass' ? '' : 'hold')),
      h('p', { class: 'iv-q-text' }, r.question),
      h('p', { class: 'iv-answer-text' },
        r.answer ? r.answer : h('span', { class: 'muted' }, '(not answered)')));
  });
  view.liveWrap.appendChild(h('div', { class: 'card' },
    h('div', { class: 'card-head' }, h('h2', null, state.shared ? 'Questions and answers' : 'Your answers so far')),
    h('div', { class: 'card-body stack iv-transcript' }, ...rows)));
}

/* notes + close — the D15 human acts of the person an interview was shared
 * with, each only where its owner ticked it */
function renderReviews(state, view, ctx) {
  const sess = state.session;
  const mayNote = canReview(sess, state.shared);
  const mayClose = canClose(sess, state.shared);
  const wrap = h('div', { class: 'stack iv-reviewwrap' });
  if (state.reviews.length) {
    wrap.appendChild(h('div', { class: 'card' },
      h('div', { class: 'card-head' }, h('h2', null, 'Clinician review notes')),
      h('div', { class: 'card-body stack' },
        ...state.reviews.map((r) => h('div', { class: 'row' },
          h('p', null, r.note),
          h('p', { class: 'muted' }, `${r.author_name || 'Clinician'} · ${ui.fmtDate(r.created)}`))))));
  }
  if (mayNote || mayClose) {
    const note = mayNote ? h('textarea', {
      class: 'textarea iv-note', rows: '3', maxlength: '2000',
      placeholder: 'Review note for this transcript (kept with the record)', 'aria-label': 'Review note',
    }) : null;
    const addNote = mayNote ? h('button', { class: 'btn btn-primary', type: 'submit' }, 'Add review note') : null;
    const closeBtn = mayClose ? h('button', { class: 'btn btn-danger', type: 'button' }, 'Close interview') : null;
    const form = h('form', { class: 'card iv-acts' },
      h('div', { class: 'card-head' },
        h('p', { class: 'eyebrow' }, 'Clinician'),
        h('h2', null, mayNote && mayClose ? 'Review and close' : mayNote ? 'Add a note' : 'Close')),
      h('div', { class: 'card-body stack' }, note,
        h('p', { class: 'muted' }, 'What you do here is recorded, and the person who shared this interview can see it.'),
        h('div', { class: 'cluster' }, addNote, closeBtn)));
    form.addEventListener('submit', (ev) => {
      ev.preventDefault();
      if (note) addReview(state, ctx, view, note.value);
    });
    if (closeBtn) {
      closeBtn.addEventListener('click', async () => {
        const okGo = await ui.confirmDialog({
          title: 'Close this interview?',
          body: 'Closing records the clinician review as complete. The transcript stays readable but no more answers can be added.',
          confirmText: 'Close interview', danger: true,
        });
        if (okGo) closeSession(state, ctx, view);
      });
    }
    wrap.appendChild(form);
  }
  view.liveWrap.appendChild(wrap);
}

/* Link to one of the person's own cases, picked by name (never a pasted id). */
function caseRow(state, ctx, view, sess) {
  const choices = caseChoices(state.cases, sess.case_ref);
  const msg = h('p', { class: 'muted iv-case-msg', role: 'status' },
    sess.case_ref ? `Linked to ${caseTitle(state.cases, sess.case_ref)}.` : '');
  if (choices.length < 2) {
    // no cases to choose from: say so instead of asking for an id
    msg.textContent = 'This interview is not linked to a case. When you have a case in Cases, you can link it here.';
    return h('div', { class: 'iv-caserow' }, msg);
  }
  const select = h('select', { class: 'select iv-case', id: 'iv-case-select' },
    ...choices.map((c) => {
      const o = h('option', { value: c.value }, c.label);
      if (c.value === (sess.case_ref || '')) o.setAttribute('selected', '');
      return o;
    }));
  select.value = sess.case_ref || '';
  const setBtn = h('button', { class: 'btn btn-quiet', type: 'submit' }, 'Save link');
  const form = h('form', { class: 'stack iv-caserow' },
    h('label', { class: 'field', for: 'iv-case-select' },
      h('span', null, 'Case this interview belongs to')),
    h('div', { class: 'cluster' }, select, setBtn),
    msg);
  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    linkCase(state, ctx, view, select.value);
  });
  return form;
}

/* ----------------------------------------------------------- list panel */
function buildList(panel, state, ctx, view) {
  el.clear(panel);
  view.listWrap = h('div', { class: 'stack iv-list' });
  panel.appendChild(view.listWrap);
  renderList(state, view, ctx);
}

function renderList(state, view, ctx) {
  el.clear(view.listWrap);
  const allows = state.sharing ? state.sharing.allows : null;
  const rows = state.sessions.map((s) => {
    const st = statusFor(s, allows);
    const btn = h('button', { class: 'btn btn-quiet iv-open', type: 'button',
      'aria-label': `Open the interview “${s.topic}”` }, 'Open');
    btn.addEventListener('click', () => {
      view.setTab('live');
      openSession(state, ctx, view, s.id);
    });
    return h('div', { class: 'card iv-listrow' },
      h('div', { class: 'card-body cluster' },
        h('div', { class: 'stack' },
          h('strong', null, s.topic),
          h('span', { class: 'muted' },
            `${s.answered} answer${s.answered === 1 ? '' : 's'} · last changed ${ui.fmtDate(s.updated)}`
            + `${s.case_ref ? ` · linked to ${caseTitle(state.cases, s.case_ref)}` : ''}`)),
        ui.badge(st.label, st.tone),
        btn));
  });
  if (!rows.length) {
    view.listWrap.appendChild(ui.emptyState('No interviews yet',
      'Every interview you start is kept here, so you can reopen it or download its transcript.'));
    return;
  }
  for (const r of rows) view.listWrap.appendChild(r);
}

/* ---------------------------------------------------------------- data */
async function loadSummary(state, ctx, view) {
  try {
    state.counts = await call(state, ctx, '/api/interview/summary');
  } catch { state.counts = null; }
  renderStats(state, view);
}

function renderStats(state, view) {
  el.clear(view.statsBox);
  for (const b of summaryBadges(state.counts)) {
    view.statsBox.appendChild(ui.badge(b.text, b.tone));
  }
}

/* The person's own cases, for the "belongs to" picker. Best effort: without
 * the Cases card the picker is simply not offered. */
async function loadCases(state, ctx) {
  try {
    const d = await call(state, ctx, '/api/case/cases');
    state.cases = Array.isArray(d && d.cases) ? d.cases : [];
  } catch { state.cases = []; }
}

async function loadSessions(state, ctx, view) {
  try {
    const d = await call(state, ctx, '/api/interview/sessions');
    state.sessions = d.sessions || [];
  } catch (err) {
    state.sessions = [];
    setNotice(state, view, apiErrorText(err, 'Your interviews could not be loaded. Reload the page to try again.'), true);
  }
  renderList(state, view, ctx);
  if (view.renderShare && state.sharing) view.renderShare(); // the picker lists the same interviews
}

async function openFirstOrShowEmpty(state, ctx, view) {
  const active = state.sessions.find((s) => s.status === 'open' || s.status === 'in_progress')
    || state.sessions[0];
  if (active) await openSession(state, ctx, view, active.id, true);
  else renderLive(state, view, ctx);
}

async function openSession(state, ctx, view, sid, quiet) {
  state.busy = true;
  try {
    const d = await call(state, ctx, `/api/interview/sessions/${encodeURIComponent(sid)}`);
    state.session = d.session;
    state.turns = d.turns || [];
    state.pending = d.pending || null;
    state.reviews = d.reviews || [];
    state.shared = d.shared || null; // set only for an interview shared with this account
    state.degraded = !state.shared && state.pending && state.pending.source === 'static'
      ? degradeText('gate') : null;
    state.emergency = state.shared ? null : (d.emergency || null);
    if (!quiet) setNotice(state, view, null);
  } catch (err) {
    if (!isConsentBlock(err)) {
      setNotice(state, view, apiErrorText(err, 'Could not open that interview.'), true);
      return;
    }
    state.session = null; state.turns = []; state.pending = null; state.reviews = [];
    state.shared = null; state.emergency = null;
    setNotice(state, view, apiErrorText(err), true);
  } finally {
    state.busy = false;
  }
  renderLive(state, view, ctx);
}

async function startSession(state, ctx, view, topicRaw, maxTurns) {
  if (state.busy) return; // one press, one interview, however many clicks (ERRATA E41)
  const t = normalizeTopic(topicRaw);
  const errEl = view.newForm.querySelector('.iv-new-error');
  errEl.setAttribute('hidden', '');
  if (!t.ok) {
    errEl.textContent = t.error;
    errEl.removeAttribute('hidden');
    return;
  }
  state.busy = true;
  const startBtn = view.newForm.querySelector('.btn-primary');
  if (startBtn) startBtn.disabled = true;
  try {
    const d = await call(state, ctx, '/api/interview/sessions', {
      method: 'POST', body: { topic: t.value, max_turns: maxTurns },
    });
    const refused = refusalOf(d); // nothing was started, but the topic reads as an emergency
    if (refused) throw refused;
    takeReply(state, d);
    state.shared = null;
    state.turns = d.question ? [d.question] : [];
    state.reviews = [];
    view.newForm.querySelector('.iv-topic').value = '';
    setNotice(state, view, null);
    await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } catch (err) {
    errEl.textContent = apiErrorText(err, 'Could not start the interview.');
    errEl.removeAttribute('hidden');
    // refused, but the notice is never withheld: it is drawn first, the reason stays here
    if (err && err.emergency) state.emergency = err.emergency;
  } finally {
    state.busy = false;
    if (startBtn) startBtn.disabled = false;
  }
  renderLive(state, view, ctx);
}

/* A reply that moves the interview on (create, turn, next): where it stands now. */
function takeReply(state, d) {
  state.session = withReason(d);
  state.pending = d.done ? null : (d.question || null);
  state.degraded = d.degraded ? (d.question ? degradeText(d.degraded_reason) : NO_STANDARD_LEFT) : null;
  state.emergency = d.emergency || null;
}

async function sendAnswer(state, ctx, view, value) {
  const text = String(value ?? '').trim();
  if (!text || state.sending) return;
  const sentId = state.pending ? state.pending.id : null;
  state.sending = true;
  if (activeMic) activeMic.cancel(); // sending what is in the box ends any recording
  if (view.sendBtn) view.sendBtn.disabled = true;
  try {
    // the question this answers goes with it: a page still showing an earlier
    // question is refused, never filed under the one waiting now (ERRATA E41)
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/turn`,
      { method: 'POST', body: sentId ? { answer: text, turn_id: sentId } : { answer: text } });
    const refused = refusalOf(d); // not saved, but the answer reads as an emergency
    if (refused) throw refused;
    state.draft = null;
    takeReply(state, d);
    state.turns = await refreshTurns(state, ctx);
    setNotice(state, view, null);
    await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } catch (err) {
    // the answer may be saved and only the reply lost: look again before saying
    // anything; the typed answer stays only while its own question still waits
    const fresh = await reloadSession(state, ctx);
    const said = failedSendText(err, sentId, fresh ? state : null);
    if (!said.keep) state.draft = null;
    // refused, but the notice is never withheld: it is drawn first, beside "not saved"
    if (err && err.emergency) state.emergency = err.emergency;
    setNotice(state, view, said.text, said.error);
    if (fresh) await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } finally {
    state.sending = false;
  }
  renderLive(state, view, ctx);
}

/* ERRATA E41: carry on an interview with no question waiting (POST .../next). */
async function askNext(state, ctx, view) {
  if (state.asking || !state.session) return;
  state.asking = true;
  try {
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/next`,
      { method: 'POST', body: {} });
    takeReply(state, d);
    state.turns = await refreshTurns(state, ctx);
    setNotice(state, view, null);
    await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } catch (err) {
    setNotice(state, view, apiErrorText(err, 'The next question could not be asked. Please try again.'), true);
    await reloadSession(state, ctx);
  } finally {
    state.asking = false;
  }
  renderLive(state, view, ctx);
}

/* The open interview read again from the server; false when it could not be. */
async function reloadSession(state, ctx) {
  if (!state.session) return false;
  try {
    const d = await call(state, ctx, `/api/interview/sessions/${encodeURIComponent(state.session.id)}`);
    state.session = d.session;
    state.turns = d.turns || [];
    state.pending = d.pending || null;
    state.reviews = d.reviews || [];
    state.degraded = state.pending && state.pending.source === 'static' ? degradeText('gate') : null;
    state.emergency = d.emergency || null;
    return true;
  } catch { return false; }
}

/* A finished reply names why it ended beside the session, not always in it. */
function withReason(d) {
  const sess = d && d.session;
  if (!sess || sess.finish_reason || !d.finish_reason) return sess;
  return { ...sess, finish_reason: d.finish_reason };
}

async function refreshTurns(state, ctx) {
  try {
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}`);
    return d.turns || [];
  } catch { return state.turns; }
}

async function finishSession(state, ctx, view, reason) {
  try {
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/finish`,
      { method: 'POST', body: {} });
    state.session = withReason(d);
    state.turns = await refreshTurns(state, ctx);
    state.pending = null;
    state.degraded = null;
    state.emergency = null;
    await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } catch (err) {
    setNotice(state, view, apiErrorText(err, 'Could not finish the interview.'), true);
  }
  renderLive(state, view, ctx);
}

async function linkCase(state, ctx, view, value) {
  const v = String(value ?? '').trim();
  const msg = view.liveWrap.querySelector('.iv-case-msg');
  if (v && !caseRefValid(v)) {
    msg.textContent = 'That case cannot be linked. Pick another from the list.';
    return;
  }
  try {
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/case`,
      { method: 'POST', body: { case_ref: v } });
    state.session = d.session;
    await loadSessions(state, ctx, view);
    renderLive(state, view, ctx);
    const now = view.liveWrap.querySelector('.iv-case-msg');
    if (now) now.textContent = v ? `Saved. Linked to ${caseTitle(state.cases, v)}.` : 'Saved. This interview is no longer linked to a case.';
  } catch (err) {
    msg.textContent = apiErrorText(err, 'The link could not be saved. Please try again.');
  }
}

async function addReview(state, ctx, view, noteRaw) {
  const note = String(noteRaw ?? '').trim();
  if (!note) return;
  try {
    await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/review`,
      { method: 'POST', body: { note } });
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}`);
    state.reviews = d.reviews || [];
    setNotice(state, view, 'Review note saved.');
  } catch (err) {
    setNotice(state, view, apiErrorText(err, 'Could not save the review note.'), true);
  }
  renderLive(state, view, ctx);
}

async function closeSession(state, ctx, view) {
  try {
    const d = await call(state, ctx,
      `/api/interview/sessions/${encodeURIComponent(state.session.id)}/close`,
      { method: 'POST', body: {} });
    state.session = d.session;
    setNotice(state, view, 'Interview closed.');
    await Promise.all([loadSessions(state, ctx, view), loadSummary(state, ctx, view)]);
  } catch (err) {
    setNotice(state, view, apiErrorText(err, 'Could not close the interview.'), true);
  }
  renderLive(state, view, ctx);
}

/* -------------------------------------------------------------- notices */
function setNotice(state, view, text, isError) {
  el.clear(view.noticeBox);
  if (!text) return;
  const node = h('p', { class: isError ? 'iv-error' : 'iv-ok', role: isError ? 'alert' : 'status' }, text);
  view.noticeBox.appendChild(node);
}

function renderDegraded(state, view) {
  el.clear(view.degradedBox);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));
}

/* ERRATA E41: the latest thing the person wrote names an emergency sign for an
 * earlier time (level past): Ask's quiet line, drawn with the question as Ask draws
 * it with an answer. Nothing is paused. */
function renderSafety(state, view) {
  const e = state.emergency;
  const lines = e && e.level === 'past' && Array.isArray(e.lines) ? e.lines : [];
  if (!lines.length) return;
  view.liveWrap.appendChild(h('div', { class: 'callout iv-safety', role: 'note' },
    lines.map((line) => h('p', null, String(line)))));
}

/* ERRATA E41: Ask's emergency notice, first on the page, while the latest thing
 * the person wrote reads as an emergency happening now. The server decides; the
 * page only draws what it was sent. */
function renderEmergency(state, view) {
  el.clear(view.emergencyBox);
  const e = state.emergency;
  if (!e || e.level !== 'now') return;
  view.emergencyBox.appendChild(h('div', { class: 'iv-emergency', role: 'alert' },
    h('p', { class: 'iv-emergency-flag' }, 'Emergency'),
    h('p', { class: 'iv-emergency-head' }, String(e.headline || 'If this is happening now, call 911 right away.')),
    h('div', { class: 'cluster iv-emergency-calls' }, emergencyCalls(e).map((c) =>
      h('a', { class: 'btn btn-danger iv-call', href: c.href }, c.label))),
    (Array.isArray(e.lines) ? e.lines : []).map((line) => h('p', { class: 'iv-emergency-line' }, String(line)))));
}
