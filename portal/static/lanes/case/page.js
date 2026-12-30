/* BALM Cases page (CONTRACT §8 addendum E11) — the nine-step case
 * workspace over /api/case: stepbar segments + a fully navigable nine-step
 * rail, honest halted/gate/closed states (the halted gate is the showpiece),
 * encrypted notes, links to records, and the printable doctor sheet released
 * only through a deliberate typed confirm (D15).
 *
 * Since 2026-11-10 the case moves itself. The server checks every step
 * against what is in the person's cards each time the case is read and sends
 * the result with it (`runtime`): where the case stands, the one next thing
 * to do, each step with its evidence and what is still needed, what is new,
 * and what BALM offers to do next. The page leads with that. Nothing an
 * offer names happens until the person presses its button, and the sheet is
 * written by BALM from the case; the person adds questions and may edit or
 * take off any line.
 *
 * Kit-only classes (E10: V4 via v4.css/balm.css); page.css adds layout
 * scoped under .lane-case. Kit imported with a RELATIVE specifier so
 * node --test can resolve it. */
import { h, el, ui } from '../../kit/balm.js';
import {
  CONSENT_NAMES, LINK_KINDS, PLAIN, QUESTION_MAX, RELEASE_PHRASE, RT_WORDS, SHEET_SECTIONS, STEPS,
  citeLabel, currentStep, degradeMessage, linkKindLabel, linkView, mutable,
  linesProblem, okNote, okRefId, okStepN, okTitle, originWords, parseLines, railClassOf,
  segClassOf, sheetFootLine, sheetFootLine2, statusLabel, statusLine, statusTone,
  stepLine, stepView,
} from './model.js';

const STEP_NOTE_MAX = 300; // engine REASON_MAX: the cap the server applies to a step note
const CASE_QUESTION_MAX = 1000;
const LINE_TEXT_MAX = 800;
const OTHERS_SHOWN = 12;   // records offered in the picker before "show all"

const CSS_HREF = '/static/lanes/case/page.css';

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
let mountTarget = null;
let onVisible = null;

/* ---------------------------------------------------------------- state */
function initialState() {
  return {
    view: 'list',            // 'list' | 'case'
    cases: [], counts: null,
    caseId: null,
    detail: null,            // {case, steps, links, notes, sheet, current_step, runtime, history}
    step: 1,                 // selected step on the rail
    glance: false,
    degraded: null,          // banner text
    haltOpen: false, haltReason: '',
    release: null,           // {sheetId, phrase, err} while the confirm screen shows
    sheetQ: '', sheetN: '',  // editor textareas
    busy: false,
    // What the person has typed but not saved yet. A failed save re-renders
    // the page; these keep every keystroke so nothing has to be typed twice.
    stepNotes: {},           // step n -> unsaved working note
    linkDraft: { kind: LINK_KINDS[0], ref: '', label: '' },
    noteDraft: { body: '', onSheet: false },
    actionError: null,       // {where, text}: shown beside the action that failed
    lineEdit: null,          // {id, text}: a sheet line being rewritten
    lineTools: false,        // the per-line Edit / Take off tools are showing
    questionEdit: null,      // {question, from}: the case's question / first day being edited
    showOthers: false,       // the whole list of records not in the case
    showHistory: false,
    wording: null,           // the last wording pass's report, until the next change
    viewSheet: null,         // an earlier sheet version being looked at (read-only), or null
  };
}

/* ---------------------------------------------------------------- mount */
async function mount(target, ctx) {
  alive = true;
  mountTarget = target;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  render(target, state, ctx);
  await refreshList(target, state, ctx);
  // A link from another card ("/app/case#open=case:<id>") opens that case.
  // One that is gone leaves the list as it is, and says so.
  const open = ctx && ctx.open;
  if (alive && open && open.type === 'case' && typeof open.id === 'string') {
    if (state.cases.some((c) => c.id === open.id)) {
      state.caseId = open.id; state.view = 'case'; state.glance = false;
      await refreshCase(target, state, ctx, false);
    } else if (!state.degraded) {
      ui.toast('That case could not be opened. It may have been deleted.', 'hold');
    }
  }
  // Work on a step happens in other cards. Coming back to this tab reads the
  // case again, so a value confirmed in Labs or a read looked at in Imaging
  // shows without a reload. Never while something is being typed.
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    onVisible = () => {
      if (!alive || document.visibilityState !== 'visible') return;
      if (state.view !== 'case' || !state.caseId || state.busy) return;
      const at = document.activeElement;
      const tag = at && at.tagName ? String(at.tagName).toLowerCase() : '';
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      refreshCase(mountTarget, state, ctx, true);
    };
    document.addEventListener('visibilitychange', onVisible);
  }
  return state;
}

function unmount() {
  alive = false;
  if (onVisible && typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
    document.removeEventListener('visibilitychange', onVisible);
  }
  onVisible = null;
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
}

async function call(state, ctx, path, opts) {
  /* No method merged: GETs stay default (kit api() defaults to GET), so a
   * plain read is observable as such (pinned by page.test.mjs). */
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

/* ---------------------------------------------------------------- loads */
async function refreshList(target, state, ctx) {
  try {
    const d = await call(state, ctx, '/api/case/cases');
    state.cases = d.cases || [];
    state.degraded = null;
  } catch (err) {
    state.cases = [];
    state.degraded = degradeMessage(err);
  }
  if (alive && state.view === 'list') render(target, state, ctx);
}

async function refreshCase(target, state, ctx, keepStep) {
  try {
    const d = await call(state, ctx, `/api/case/cases/${state.caseId}`);
    state.detail = d;
    state.degraded = null;
    if (!keepStep) state.step = d.current_step || 1;
    const sheet = d.sheet;
    if (sheet && sheet.payload) {
      state.sheetQ = (sheet.payload.questions || []).join('\n');
      state.sheetN = (sheet.payload.next_steps || []).join('\n');
    }
  } catch (err) {
    state.detail = null;
    state.degraded = degradeMessage(err);
    if (err && err.status === 404) { state.view = 'list'; state.caseId = null; }
  }
  if (alive) render(target, state, ctx);
}

/* ---------------------------------------------------------------- view */
function render(target, state, ctx) {
  el.clear(target);
  const root = h('div', { class: 'lane-case stack' });
  target.appendChild(root);
  if (state.degraded) {
    root.appendChild(ui.degraded(state.degraded));
  }
  const topErr = actionErrorEl(state, 'top');
  if (topErr) root.appendChild(topErr);
  if (state.view === 'list' || !state.detail) renderList(root, state, ctx);
  else renderCase(root, state, ctx);
}

/** The failed action's message, shown inside the panel the person was using
 * (role=alert) instead of a banner at the top of a long page. */
function actionErrorEl(state, where) {
  const e = state.actionError;
  if (!e || e.where !== where) return null;
  return h('div', { class: 'case-action-err', 'data-where': where }, ui.degraded(e.text));
}

function field(label, control, help) {
  return h('label', { class: 'field' }, h('span', null, label), control,
    help ? h('span', { class: 'help' }, help) : null);
}

function renderList(root, state, ctx) {
  const head = h('div', { class: 'page-head cluster' },
    h('h1', null, 'Cases'),
    h('p', { class: 'muted' },
      'A case keeps one health question in one place: nine steps that BALM checks against your records, your notes, links to your records, and a one-page sheet to take to your doctor.'));
  root.appendChild(head);

  const form = h('form', { class: 'panel stack case-new' });
  const title = h('input', { class: 'input case-title', type: 'text', maxlength: '200',
    'aria-label': 'What is this case about?', placeholder: 'For example: knee pain after a fall' });
  const cond = h('input', { class: 'input case-condition', type: 'text', maxlength: '300',
    'aria-label': 'Condition (optional)', placeholder: 'The diagnosis, if you have one' });
  const create = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Open a new case');
  form.appendChild(h('h2', { class: 'case-new-h' }, 'Start a new case'));
  form.appendChild(field('What is this case about?', title));
  form.appendChild(field('Condition (optional)', cond));
  form.appendChild(create);
  const errBox = h('p', { class: 'muted case-new-err', role: 'alert' });
  form.appendChild(errBox);
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    errBox.textContent = '';
    if (!okTitle(title.value)) { errBox.textContent = 'Give the case a title (up to 200 characters).'; return; }
    try {
      state.busy = true; create.setAttribute('disabled', '');
      const d = await call(state, ctx, '/api/case/cases', {
        method: 'POST',
        body: { title: (title.value || '').trim(),
                condition: (cond.value || '').trim() },
      });
      state.caseId = d.case.id;
      state.view = 'case';
      state.glance = false;
      state.busy = false;
      await refreshCase(mountTarget, state, ctx, false);
    } catch (err) {
      errBox.textContent = degradeMessage(err);
      create.removeAttribute('disabled');
      state.busy = false;
    }
  });
  root.appendChild(form);

  if (!state.cases.length) {
    root.appendChild(ui.emptyState('No cases yet',
      'Give your first case a short title above. You can open as many cases as you have questions.'));
    return;
  }
  root.appendChild(h('h2', { class: 'case-list-h' }, 'Your cases'));
  const grid = h('div', { class: 'grid' });
  for (const c of state.cases) {
    grid.appendChild(caseCard(c, () => {
      state.caseId = c.id; state.view = 'case'; state.glance = false;
      state.sheetQ = ''; state.sheetN = '';
      resetDrafts(state);
      refreshCase(mountTarget, state, ctx, false);
    }));
  }
  root.appendChild(grid);
}

function caseCard(c, open) {
  const card = h('div', { class: 'card' },
    h('div', { class: 'card-head cluster' },
      h('h2', { class: 'case-title-line' }, c.title),
      ui.badge(statusLabel(c.status), statusTone(c.status))));
  const body = h('div', { class: 'card-body stack' });
  if (c.condition) body.appendChild(h('p', { class: 'muted' }, c.condition));
  const standing = caseStanding(c);
  if (standing) body.appendChild(standing);
  body.appendChild(h('p', { class: 'muted case-dates' },
    `Opened ${ui.fmtDate(c.created)} · last changed ${ui.fmtDate(c.updated)}`));
  const btn = h('button', { class: 'btn', type: 'button' }, 'Open this case');
  btn.addEventListener('click', open);
  body.appendChild(btn);
  card.appendChild(body);
  return card;
}

/** Where a listed case stands (the list's `standing`: the server's own reading
 * of the case): the step it is at, or its fixed state, and the one next thing.
 * Null when the server sent none; the card then shows the case as before. */
function caseStanding(c) {
  const st = c && c.standing;
  if (!st || typeof st !== 'object') return null;
  const box = h('div', { class: 'case-standing stack' });
  const at = Number.isInteger(st.step) && st.step_title
    ? `Step ${st.step} of 9: ${st.step_title}`
    : String(st.headline || '').trim();
  if (at) box.appendChild(h('p', { class: 'case-standing-at' }, at));
  const changed = Number.isInteger(st.step) && /^Something changed/.test(String(st.headline || ''));
  if (changed) box.appendChild(h('p', { class: 'muted case-standing-note' }, 'Something changed since your last sheet.'));
  if (!Number.isInteger(st.step) && st.detail) box.appendChild(h('p', { class: 'muted case-standing-note' }, String(st.detail)));
  if (st.next) box.appendChild(h('p', { class: 'case-standing-next' }, h('b', null, 'Next: '), String(st.next)));
  return box.childNodes.length ? box : null;
}

function resetDrafts(state) {
  state.stepNotes = {};
  state.linkDraft = { kind: LINK_KINDS[0], ref: '', label: '' };
  state.noteDraft = { body: '', onSheet: false };
  state.actionError = null;
  state.haltOpen = false; state.haltReason = '';
  state.release = null;
  state.lineEdit = null;
  state.lineTools = false;
  state.questionEdit = null;
  state.showOthers = false;
  state.showHistory = false;
  state.wording = null;
  state.viewSheet = null;
}

/* ------------------------------------------------------------ case view */
function renderCase(root, state, ctx) {
  const d = state.detail;
  const c = d.case;
  const rt = d.runtime || null;
  const canEdit = mutable(c.status);

  const back = h('button', { class: 'btn btn-quiet', type: 'button' }, '← All cases');
  back.addEventListener('click', () => {
    state.view = 'list'; state.caseId = null;
    resetDrafts(state);
    refreshList(mountTarget, state, ctx);
  });
  const glanceBtn = h('button', { class: 'btn', type: 'button',
    'aria-pressed': state.glance ? 'true' : 'false' }, 'Case at a glance');
  glanceBtn.addEventListener('click', () => {
    state.glance = !state.glance;
    render(mountTarget, state, ctx);
  });
  root.appendChild(h('div', { class: 'page-head cluster' },
    back, glanceBtn,
    h('div', { class: 'cluster' },
      h('h1', null, c.title),
      ui.badge(statusLabel(c.status), statusTone(c.status)))));

  // where the case stands, the one next thing to do, and the status actions
  const statusPanel = h('div', { class: 'panel stack case-status' });
  if (rt && rt.standing) {
    statusPanel.appendChild(h('h2', { class: 'case-standing-h' }, rt.standing.headline));
    statusPanel.appendChild(h('p', { class: 'case-standing-detail' }, rt.standing.detail));
  }
  statusPanel.appendChild(h('p', { class: rt ? 'muted case-status-line' : 'case-status-line' }, statusLine(c)));
  if (rt && rt.next && canEdit) statusPanel.appendChild(nextBlock(root, state, ctx, rt));
  if (canEdit) {
    statusPanel.appendChild(h('p', { class: 'muted case-how' }, rt
      ? 'BALM checks every step against what is in your cards each time you open this case, and moves the steps for you. You can still mark any step yourself; your mark is shown as yours.'
      : 'The steps are shown as you last marked them. Do each step in the card it belongs to.'));
  }
  if (d.runtime === null) {
    statusPanel.appendChild(h('p', { class: 'muted case-unchecked' },
      'BALM could not check the steps against your cards just now. They are shown as you last marked them.'));
  }
  const actions = h('div', { class: 'cluster' });
  if (canEdit) {
    const halt = h('button', { class: 'btn btn-danger', type: 'button' }, 'Halt this case');
    halt.addEventListener('click', () => { state.haltOpen = true; render(mountTarget, state, ctx); });
    const close = h('button', { class: 'btn', type: 'button' }, 'Close this case');
    close.addEventListener('click', async () => {
      const yes = await ui.confirmDialog({
        title: 'Close this case?',
        body: 'A closed case stays as an honest record. Nothing in it can change after that.',
        confirmText: 'Close the case', danger: true,
      });
      if (!yes) return;
      await post(mountTarget, state, ctx,
        `/api/case/cases/${c.id}/status`, { method: 'POST', body: { status: 'closed' } }, 'status');
    });
    actions.appendChild(halt); actions.appendChild(close);
    if (state.haltOpen) {
      const reason = h('input', { class: 'input halt-reason', type: 'text', maxlength: '300',
        'aria-label': 'Why are you halting this case? (optional)',
        placeholder: 'For example: waiting for a new scan' });
      reason.value = state.haltReason || '';
      reason.addEventListener('input', () => { state.haltReason = reason.value; });
      const doHalt = h('button', { class: 'btn btn-danger', type: 'button' }, 'Halt it now');
      doHalt.addEventListener('click', async () => {
        await post(mountTarget, state, ctx,
          `/api/case/cases/${c.id}/status`,
          { method: 'POST', body: { status: 'halted', reason: state.haltReason } }, 'status',
          () => { state.haltOpen = false; state.haltReason = ''; });
      });
      const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Keep it running');
      cancel.addEventListener('click', () => {
        state.haltOpen = false; state.haltReason = '';
        render(mountTarget, state, ctx);
      });
      statusPanel.appendChild(actions);
      statusPanel.appendChild(h('div', { class: 'stack case-halt-form' },
        h('p', { class: 'muted' },
          'Halting freezes the case: nothing in it can be added, changed or shared until you resume it.'),
        field('Why are you halting it? (optional — shown on the case)', reason),
        h('div', { class: 'cluster' }, doHalt, cancel)));
    }
  } else if (c.status === 'halted') {
    const resume = h('button', { class: 'btn btn-primary', type: 'button' }, 'Resume this case');
    resume.addEventListener('click', async () => {
      const yes = await ui.confirmDialog({
        title: 'Resume this case?',
        body: 'Work on this case can continue: steps, notes and sheets open again.',
        confirmText: 'Resume',
      });
      if (!yes) return;
      await post(mountTarget, state, ctx,
        `/api/case/cases/${c.id}/status`, { method: 'POST', body: { status: 'active' } }, 'status');
    });
    actions.appendChild(resume);
  }
  // the case and everything in it, the sheets released too (ERRATA E41), in
  // any status: deleting needs no consent and resuming does, so a halted
  // case is not resumed first
  const del = h('button', { class: 'btn btn-danger case-delete', type: 'button' }, 'Delete this case');
  del.addEventListener('click', async () => {
    const yes = await ui.confirmDialog({
      title: 'Delete this case?',
      body: 'The case and everything in it are deleted for good: its steps, notes, links and every version of its doctor sheet, the released ones too. Your records in the other cards stay as they are.',
      confirmText: 'Delete the case', danger: true,
    });
    if (!yes || state.busy) return;
    lock(mountTarget);
    state.busy = true;
    try {
      await call(state, ctx, `/api/case/cases/${c.id}`, { method: 'DELETE' });
      state.busy = false;
      state.view = 'list'; state.caseId = null; state.detail = null;
      resetDrafts(state);
      ui.toast('The case was deleted.', 'pass');
      await refreshList(mountTarget, state, ctx);
    } catch (err) {
      state.busy = false;
      if (err && err.name === 'AbortError') return;
      state.actionError = { where: 'status', text: degradeMessage(err) };
      render(mountTarget, state, ctx);
    }
  });
  actions.appendChild(del);
  if (!actions.parentNode) statusPanel.appendChild(actions);
  const statusErr = actionErrorEl(state, 'status');
  if (statusErr) statusPanel.appendChild(statusErr);
  root.appendChild(statusPanel);

  if (rt && canEdit) {
    const changed = changesPanel(root, state, ctx, rt);
    if (changed) root.appendChild(changed);
  }

  // stepbar (V4 segments)
  const cur = currentStep(d);
  const segs = h('div', { class: 'segs', 'aria-hidden': 'true' });
  for (let n = 1; n <= 9; n += 1) {
    const cls = segClassOf(stepView(d, n), n === cur);
    const i = h('i', cls ? { class: cls } : {});
    segs.appendChild(i);
  }
  const barBtn = h('button', { type: 'button', class: 'case-stepbar-btn' },
    h('span', { class: 'sbn' }, `Step ${state.step} of 9`),
    h('span', { class: 'sbt' }, STEPS[state.step - 1].title),
    segs);
  barBtn.addEventListener('click', () => {
    state.step = cur;
    render(mountTarget, state, ctx);
  });
  root.appendChild(h('div', { class: 'stepbar' }, barBtn));

  if (state.glance) {
    root.appendChild(renderGlance(d));
    root.appendChild(renderSheet(root, state, ctx, canEdit));
    return;
  }

  // rail + step panel: the living checklist
  const grid = h('div', { class: 'case-grid' });
  const rail = h('ol', { class: 'case-rail', 'aria-label': 'The nine steps' });
  for (let n = 1; n <= 9; n += 1) {
    const spec = STEPS[n - 1];
    const view = stepView(d, n);
    const cls = railClassOf(view);
    const li = h('li', cls ? { class: cls } : {});
    const btn = h('button', {
      class: 'pstep', type: 'button',
      'aria-current': n === state.step ? 'step' : null,
    },
      h('span', { class: 'n' }, String(n)),
      h('span', null,
        h('span', { class: 't' }, spec.title),
        h('span', { class: 's' }, stepLine(view))));
    btn.addEventListener('click', () => {
      state.step = n;
      render(mountTarget, state, ctx);
    });
    li.appendChild(btn);
    rail.appendChild(li);
  }
  grid.appendChild(rail);
  grid.appendChild(stepPanel(root, state, ctx, canEdit));
  root.appendChild(grid);

  if (rt) root.appendChild(recordsPanel(root, state, ctx, canEdit, rt));
  root.appendChild(notesPanel(root, state, ctx, canEdit));
  root.appendChild(renderSheet(root, state, ctx, canEdit));
  root.appendChild(historyPanel(state, ctx));
}

function stepStateLabel(st) {
  return { todo: 'not started', active: 'in progress', done: 'done',
    needs: 'needs a person' }[st] || st;
}

function navLink(href, label) {
  return h('a', { href, 'data-nav': '1' }, label);
}

/** A sheet source is a link only when it points at a card page of this app. */
function sourceHref(href) {
  return typeof href === 'string' && /^\/app\/[a-z-]+(#open=[a-z]+:[A-Za-z0-9_.:-]{1,80})?$/.test(href);
}

/* -------------------------------------------------- the one next thing */
function findOffer(rt, id) {
  return (rt.offers || []).find((o) => o.id === id) || null;
}

function nextBlock(root, state, ctx, rt) {
  const next = rt.next;
  const box = h('div', { class: 'stack case-next' });
  box.appendChild(h('h3', { class: 'case-next-h' }, 'The next thing to do'));
  box.appendChild(h('p', { class: 'case-next-text' }, next.text));
  const row = h('div', { class: 'cluster' });
  const offer = next.offer ? findOffer(rt, next.offer) : null;
  if (offer) {
    offerButtons(row, root, state, ctx, offer);
  } else if (next.href) {
    row.appendChild(h('a', { class: 'btn btn-primary', href: next.href, 'data-nav': '1' }, next.label || 'Open'));
  }
  const go = h('button', { class: 'btn btn-quiet case-next-step', type: 'button' }, `Show step ${next.step}`);
  go.addEventListener('click', () => { state.step = next.step; render(mountTarget, state, ctx); });
  row.appendChild(go);
  box.appendChild(row);
  if (offer) appendConsentNote(box, offer);
  const err = actionErrorEl(state, 'offer');
  if (err) box.appendChild(err);
  return box;
}

function appendConsentNote(box, offer) {
  const missing = (offer.consents || []).filter((x) => !x.allowed);
  if (!missing.length) return;
  box.appendChild(h('p', { class: 'muted case-consent-note' },
    'This needs your OK first. Open Account, then Consents, and turn on '
    + missing.map((x) => `“${x.name || CONSENT_NAMES[x.scope] || 'the consent this needs'}”`).join(' and ')
    + '. BALM starts nothing without it.'));
}

const OFFER_VERB = {
  add_records: 'Add to this case',
  approve_plan: 'Approve the plan',
  start_review: 'Start the review',
  refresh_sheet: 'Write the sheet',
};

function sheetBody(state) {
  return {
    questions: parseLines(state.sheetQ, 12, QUESTION_MAX).lines,
    next_steps: parseLines(state.sheetN, 12, QUESTION_MAX).lines,
  };
}

/** Why the typed questions and next steps cannot all be saved, or ''. Both
 * buttons that write the sheet ask this first, and send nothing when it
 * answers: the typed text stays in the boxes (ERRATA E41). */
function sheetProblem(state) {
  return linesProblem(parseLines(state.sheetQ, 12, QUESTION_MAX), 'questions', 12, QUESTION_MAX)
    || linesProblem(parseLines(state.sheetN, 12, QUESTION_MAX), 'next steps', 12, QUESTION_MAX);
}

/** An offer becomes real only here, on the person's press. */
async function approveOffer(root, state, ctx, offer) {
  const c = state.detail.case;
  const a = offer.action || {};
  if (a.type === 'add_records') {
    return post(root, state, ctx, `/api/case/cases/${c.id}/records`,
      { method: 'POST', body: { add: a.refs } }, 'offer');
  }
  if (a.type === 'approve_plan') {
    return post(root, state, ctx, `/api/case/cases/${c.id}/plan`,
      { method: 'POST', body: { refs: a.refs } }, 'offer');
  }
  if (a.type === 'refresh_sheet') {
    const problem = sheetProblem(state);
    if (problem) {
      state.actionError = { where: 'offer', text: problem };
      render(mountTarget, state, ctx);
      return false;
    }
    return post(root, state, ctx, `/api/case/cases/${c.id}/sheet`,
      { method: 'POST', body: sheetBody(state) }, 'offer');
  }
  if (a.type === 'start_review') {
    // The Swarm card starts its own review (and asks for its own consents);
    // the case is then told which run it was.
    lock(root);
    state.busy = true;
    try {
      const run = await call(state, ctx, '/api/swarm/runs',
        { method: 'POST', body: { question: a.question, records: a.records } });
      await call(state, ctx, `/api/case/cases/${c.id}/reviews`,
        { method: 'POST', body: { run_id: run.run_id } });
      state.actionError = null;
      state.busy = false;
      await refreshCase(mountTarget, state, ctx, true);
      return true;
    } catch (err) {
      state.busy = false;
      if (err && err.name === 'AbortError') return false;
      state.actionError = { where: 'offer', text: degradeMessage(err) };
      render(mountTarget, state, ctx);
      return false;
    }
  }
  return false;
}

function offerButtons(row, root, state, ctx, offer) {
  const go = h('button', { class: 'btn btn-primary case-offer-go', type: 'button' },
    OFFER_VERB[offer.kind] || 'Do it');
  if (!offer.ready) go.setAttribute('disabled', '');
  go.addEventListener('click', () => approveOffer(root, state, ctx, offer));
  row.appendChild(go);
  if (offer.kind === 'add_records') {
    const no = h('button', { class: 'btn case-offer-no', type: 'button' }, 'Not part of this case');
    no.addEventListener('click', () => post(root, state, ctx,
      `/api/case/cases/${state.detail.case.id}/records`,
      { method: 'POST', body: { set_aside: offer.action.refs } }, 'offer'));
    row.appendChild(no);
  }
}

/* -------------------------------------------- what changed, and offers */
function changesPanel(root, state, ctx, rt) {
  const changes = rt.changes || [];
  const offers = (rt.offers || []).filter((o) => !(rt.next && rt.next.offer === o.id));
  if (!changes.length && !offers.length) return null;
  const panel = h('section', { class: 'panel stack case-changes', 'aria-labelledby': 'case-changes-h' });
  panel.appendChild(h('h2', { id: 'case-changes-h' },
    changes.length ? 'New since this case was last brought up to date' : 'What BALM can do next'));
  if (changes.length) {
    const ul = h('ul', { class: 'stack case-change-list' });
    for (const ch of changes) {
      ul.appendChild(h('li', null,
        h('span', null, ch.text),
        h('span', { class: 'muted case-change-steps' },
          ` Affects step${ch.steps.length === 1 ? '' : 's'} ${ch.steps.join(', ')}.`
          + (ch.at ? ` Arrived ${ui.fmtDate(ch.at)}.` : ''))));
    }
    panel.appendChild(ul);
    panel.appendChild(h('p', { class: 'muted' },
      'Only the steps named are affected. Nothing is re-run until you say so.'));
  }
  for (const offer of offers) {
    const box = h('div', { class: 'stack case-offer', 'data-kind': offer.kind });
    box.appendChild(h('h3', null, offer.title));
    box.appendChild(h('p', null, offer.body));
    const row = h('div', { class: 'cluster' });
    offerButtons(row, root, state, ctx, offer);
    box.appendChild(row);
    appendConsentNote(box, offer);
    panel.appendChild(box);
  }
  if (!(rt.next && rt.next.offer)) {
    const err = actionErrorEl(state, 'offer');
    if (err) panel.appendChild(err);
  }
  return panel;
}

/* ------------------------------------------------------- the step panel */
function statusBadge(view) {
  if (view.by === 'you' && view.checked) {
    return ui.badge(`${stepStateLabel(view.marked)} · marked by you`,
      view.marked === 'done' ? 'pass' : view.marked === 'needs' ? 'hold' : 'run');
  }
  if (!view.checked) {
    return ui.badge(stepStateLabel(view.marked || 'todo'),
      view.marked === 'done' ? 'pass' : view.marked === 'needs' ? 'hold' : 'run');
  }
  if (view.stale.length) return ui.badge('needs another look', 'hold');
  return ui.badge(RT_WORDS[view.status] || view.status, view.status === 'done' ? 'pass' : 'run');
}

function itemsList(items, cls, root, state, ctx, canEdit) {
  const ul = h('ul', { class: `stack ${cls}` });
  for (const it of items) {
    const li = h('li', null, h('span', null, it.text));
    if (it.href) { li.appendChild(document.createTextNode(' ')); li.appendChild(navLink(it.href, it.label || 'Open')); }
    ul.appendChild(li);
  }
  return ul;
}

function stepPanel(root, state, ctx, canEdit) {
  const d = state.detail;
  const rt = d.runtime || null;
  const spec = STEPS[state.step - 1];
  const st = d.steps.find((s) => s.n === state.step) || { state: 'todo', note: '' };
  const view = stepView(d, spec.n);
  const panel = h('section', { class: 'panel stack case-step',
    'aria-labelledby': 'case-step-h' });
  panel.appendChild(h('h2', { id: 'case-step-h' },
    `Step ${spec.n} · ${spec.title}`));
  panel.appendChild(h('p', { class: 'muted' },
    (PLAIN && PLAIN[spec.n]) || spec.title));
  const where = view.where || [];
  if (where.length) {
    const line = h('p', { class: 'case-where' }, h('span', { class: 'muted' }, 'Where to do this: '));
    where.forEach((w, i) => {
      if (i) line.appendChild(document.createTextNode(' · '));
      line.appendChild(navLink(w.href, w.label));
    });
    panel.appendChild(line);
  } else if (spec.n === 8) {
    panel.appendChild(h('p', { class: 'case-where muted' },
      'Where to do this: the “Doctor visit sheet” section further down this page.'));
  } else if (spec.n === 2) {
    panel.appendChild(h('p', { class: 'case-where muted' },
      'Where to do this: here. The plan lists the records this case links.'));
  }
  panel.appendChild(h('p', null, statusBadge(view), ' ',
    h('span', { class: 'muted case-dates' },
      view.checked && view.by === 'balm' ? 'checked against your cards just now'
        : `last changed ${ui.fmtDate(st.updated)}`)));

  // what BALM found: why it changed, what is still needed, the evidence
  const seen = view.by === 'you' && view.balm ? view.balm : view;
  if (view.by === 'you' && view.balm) {
    panel.appendChild(h('p', { class: 'case-yours' },
      `You marked this step as ${stepStateLabel(view.marked)} yourself, so BALM is not moving it. `
      + `BALM itself sees it as ${RT_WORDS[view.balm.status] || view.balm.status}.`));
  }
  if (seen.stale && seen.stale.length) {
    panel.appendChild(h('div', { class: 'stack case-stale' },
      h('h3', null, 'Changed since this step was done'),
      itemsList(seen.stale.map((text) => ({ text })), 'case-stale-list')));
  }
  if (seen.needs && seen.needs.length) {
    panel.appendChild(h('h3', null, seen.status === 'not_started' ? 'To start' : 'Still needed'));
    panel.appendChild(itemsList(seen.needs, 'case-needs'));
    if (rt && canEdit && view.by === 'balm') {
      const offer = (rt.offers || []).find((o) => o.step === spec.n);
      if (offer) {
        const row = h('div', { class: 'cluster case-step-offer' });
        offerButtons(row, root, state, ctx, offer);
        panel.appendChild(row);
        appendConsentNote(panel, offer);
      }
    }
  }
  if (seen.evidence && seen.evidence.length) {
    panel.appendChild(h('h3', null, 'What BALM found'));
    panel.appendChild(itemsList(seen.evidence, 'case-evidence'));
  }

  // the person's own mark: an override, shown as theirs
  const row = h('div', { class: 'cluster case-step-marks' });
  const stepPath = `/api/case/cases/${d.case.id}/steps/${spec.n}`;
  const saveStep = (val, manual) => {
    const body = { state: val, note: (noteBox.value || '') };
    if (manual) body.manual = true;
    return post(root, state, ctx, stepPath, { method: 'POST', body }, 'step',
      () => { delete state.stepNotes[spec.n]; });
  };
  const mk = (label, val, cls) => {
    const b = h('button', { class: cls, type: 'button' }, label);
    b.addEventListener('click', () => saveStep(val, true));
    return b;
  };
  const noteBox = h('textarea', { class: 'textarea case-stepnote',
    'aria-label': `Your note for step ${spec.n}`, maxlength: String(STEP_NOTE_MAX),
    rows: '2', placeholder: 'A sentence or two about this step, in your own words.' });
  noteBox.value = state.stepNotes[spec.n] != null ? state.stepNotes[spec.n] : (st.note || '');
  noteBox.addEventListener('input', () => { state.stepNotes[spec.n] = noteBox.value; });
  if (canEdit) {
    panel.appendChild(h('h3', null, 'Mark this step yourself'));
    panel.appendChild(h('p', { class: 'muted' }, rt
      ? 'Use this when you know something BALM cannot see. Your mark replaces what BALM found until you hand the step back.'
      : 'Mark the step when you have done it in its card.'));
    row.appendChild(mk('Mark done myself', 'done', 'btn'));
    row.appendChild(mk('Mark in progress', 'active', 'btn'));
    row.appendChild(mk('Needs a person', 'needs', 'btn'));
    if (rt && view.by === 'you') {
      const auto = h('button', { class: 'btn btn-primary case-step-auto', type: 'button' },
        'Hand this step back to BALM');
      auto.addEventListener('click', () => post(root, state, ctx, `${stepPath}/auto`,
        { method: 'POST', body: {} }, 'step'));
      row.appendChild(auto);
    }
  } else {
    row.appendChild(h('span', { class: 'muted' },
      'This case is read-only right now.'));
  }
  panel.appendChild(row);
  const stepErr = actionErrorEl(state, 'step');
  if (stepErr) panel.appendChild(stepErr);
  if (canEdit) {
    const saveNote = h('button', { class: 'btn btn-quiet case-stepnote-save', type: 'button' }, 'Save note');
    saveNote.addEventListener('click', () => saveStep(st.state || 'todo', false));
    panel.appendChild(h('div', { class: 'stack case-stepnote-wrap' },
      field(`Your note for this step (stored encrypted, up to ${STEP_NOTE_MAX} characters)`, noteBox,
        spec.key === 'observe' || spec.key === 'infer'
          ? 'This note goes on your doctor sheet, marked as your own words.'
          : 'Saved with the step. Only you can read it.'),
      h('div', { class: 'cluster' }, saveNote)));
  } else if (st.note) {
    panel.appendChild(h('p', { class: 'case-stepnote-read' }, st.note));
  }

  // links attached to this step
  const links = d.links.filter((l) => l.step_n === state.step);
  panel.appendChild(h('h3', null, `Linked records (${links.length})`));
  if (!links.length) {
    panel.appendChild(h('p', { class: 'muted' },
      'Nothing from other cards is linked to this step yet.'));
  }
  const linkList = h('ul', { class: 'stack case-links' });
  for (const l of links) {
    const del = canEdit ? h('button', { class: 'btn btn-quiet', type: 'button' }, 'Unlink') : null;
    if (del) {
      del.addEventListener('click', () => post(root, state, ctx,
        `/api/case/links/${l.id}`, { method: 'DELETE' }, 'link'));
    }
    // a title, a kind and a day in plain words: never the record's id
    const v = linkView(l, rt);
    linkList.appendChild(h('li', { class: 'case-link' },
      h('span', { class: 'chip' }, v.kind),
      h('span', { class: 'grow case-link-name' }, v.title,
        v.date ? h('span', { class: 'muted case-dates' }, ` · ${ui.fmtDate(v.date)}`)
          : (v.linked ? h('span', { class: 'muted case-dates' }, ` · linked ${ui.fmtDate(v.linked)}`) : null),
        v.found === false ? h('span', { class: 'muted' }, ' · could not be opened') : null),
      v.href ? navLink(v.href, 'Open') : null,
      del));
  }
  panel.appendChild(linkList);

  if (canEdit) {
    const draft = state.linkDraft;
    const kind = h('select', { class: 'select link-kind', 'aria-label': 'What kind of record is it?' });
    for (const k of LINK_KINDS) {
      const o = h('option', { value: k }, linkKindLabel(k));
      if (k === draft.kind) o.setAttribute('selected', '');
      kind.appendChild(o);
    }
    kind.value = draft.kind;
    kind.addEventListener('change', () => { draft.kind = kind.value; });
    const ref = h('input', { class: 'input link-ref', type: 'text', maxlength: '128',
      'aria-label': 'Record ID', placeholder: 'Paste the record ID here',
      autocomplete: 'off', spellcheck: 'false' });
    ref.value = draft.ref;
    ref.addEventListener('input', () => { draft.ref = ref.value; });
    const label = h('input', { class: 'input link-label', type: 'text', maxlength: '200',
      'aria-label': 'Name to show (optional)', placeholder: 'For example: knee MRI, March' });
    label.value = draft.label;
    label.addEventListener('input', () => { draft.label = label.value; });
    const add = h('button', { class: 'btn', type: 'button' }, 'Link it');
    const lerr = h('span', { class: 'muted link-err', role: 'alert' });
    add.addEventListener('click', async () => {
      lerr.textContent = '';
      if (!okRefId(ref.value)) {
        lerr.textContent = 'That does not look like a record ID. An ID is one run of letters and numbers with no spaces.';
        return;
      }
      if (!okStepN(state.step)) { lerr.textContent = 'Pick a step first.'; return; }
      const chosen = kind.value;
      await post(root, state, ctx, `/api/case/cases/${d.case.id}/links`, {
        method: 'POST',
        body: { step_n: state.step, kind: chosen, ref_id: ref.value.trim(),
                label: (label.value || '').trim() },
      }, 'link', () => { state.linkDraft = { kind: chosen, ref: '', label: '' }; });
    });
    panel.appendChild(h('div', { class: 'stack case-link-form' },
      h('h4', null, 'Link a record to this step by its ID'),
      h('p', { class: 'muted' }, rt
        ? 'Most records are easier to add from “Records in this case” below. Use this for a file, a DNA/RNA file, a Library reference or a Swarm review: copy its ID from its own card and paste it here.'
        : 'Open the record in its own card, copy its ID, and paste it here. The record itself stays where it is.'),
      h('div', { class: 'case-link-fields' },
        field('What kind of record is it?', kind),
        field('Record ID', ref),
        field('Name to show (optional)', label)),
      h('div', { class: 'cluster' }, add, lerr)));
  }
  const linkErr = actionErrorEl(state, 'link');
  if (linkErr) panel.appendChild(linkErr);
  return panel;
}

/* -------------------------------------------- the records of this case */
function recordRow(rec, buttons) {
  return h('li', { class: 'case-rec' },
    h('span', { class: 'chip' }, rec.kind_words || linkKindLabel(rec.kind)),
    h('span', { class: 'grow case-rec-name' }, rec.label || 'No name given',
      rec.date ? h('span', { class: 'muted case-dates' }, ` · ${ui.fmtDate(rec.date)}`) : null,
      rec.found === false ? h('span', { class: 'muted' }, ' · could not be opened') : null),
    rec.href ? navLink(rec.href, 'Open') : null,
    ...buttons);
}

function recordsPanel(root, state, ctx, canEdit, rt) {
  const d = state.detail;
  const recs = rt.records || { linked: [], new: [], others: [] };
  const panel = h('section', { class: 'panel stack case-records', 'aria-labelledby': 'case-records-h' });
  panel.appendChild(h('h2', { id: 'case-records-h' }, `Records in this case (${recs.linked.length})`));

  // the question and the stretch of time the case covers
  const about = h('div', { class: 'stack case-about' });
  const from = rt.period && rt.period.from ? ui.fmtDate(rt.period.from) : '';
  about.appendChild(h('p', null, h('span', { class: 'muted' }, 'The question: '), rt.question || d.case.title));
  about.appendChild(h('p', { class: 'muted' },
    from ? `This case covers records from ${from} on (${rt.period.set_by === 'you'
      ? 'the day you set' : 'worked out from its records'}).` : ''));
  if (canEdit) {
    if (state.questionEdit) {
      const q = h('textarea', { class: 'textarea case-question-input', rows: '2',
        maxlength: String(CASE_QUESTION_MAX), 'aria-label': 'What do you want answered?' });
      q.value = state.questionEdit.question;
      q.addEventListener('input', () => { state.questionEdit.question = q.value; });
      const day = h('input', { class: 'input case-period-input', type: 'date',
        'aria-label': 'First day this case covers (optional)' });
      day.value = state.questionEdit.from;
      day.addEventListener('input', () => { state.questionEdit.from = day.value; });
      const save = h('button', { class: 'btn btn-primary', type: 'button' }, 'Save');
      save.addEventListener('click', () => post(root, state, ctx, `/api/case/cases/${d.case.id}`,
        { method: 'PATCH', body: { question: state.questionEdit.question.trim(),
                                   period_from: state.questionEdit.from || '' } }, 'records',
        () => { state.questionEdit = null; }));
      const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
      cancel.addEventListener('click', () => { state.questionEdit = null; render(mountTarget, state, ctx); });
      about.appendChild(h('div', { class: 'stack case-question-form' },
        field('What do you want answered? (empty: the case title)', q,
          'This is the question the plan, the review and the sheet are about.'),
        field('First day this case covers (optional)', day,
          'Records dated before this day are not offered for the case. Empty: BALM uses the earliest record you linked.'),
        h('div', { class: 'cluster' }, save, cancel)));
    } else {
      const edit = h('button', { class: 'btn btn-quiet case-question-edit', type: 'button' },
        'Change the question or the dates');
      edit.addEventListener('click', () => {
        state.questionEdit = { question: (d.state && d.state.question) || '',
                               from: (d.state && d.state.period_from) || '' };
        render(mountTarget, state, ctx);
      });
      about.appendChild(h('div', { class: 'cluster' }, edit));
    }
  }
  panel.appendChild(about);

  if (!recs.linked.length) {
    panel.appendChild(h('p', { class: 'muted' }, 'No record is in this case yet. Add the ones it is about from the list below.'));
  }
  const linked = h('ul', { class: 'stack case-rec-list' });
  for (const rec of recs.linked) linked.appendChild(recordRow(rec, []));
  panel.appendChild(linked);

  const addOne = (rec, where) => {
    const add = h('button', { class: 'btn case-rec-add', type: 'button' }, 'Add to this case');
    add.addEventListener('click', () => post(root, state, ctx, `/api/case/cases/${d.case.id}/records`,
      { method: 'POST', body: { add: [rec.ref] } }, 'records'));
    const no = h('button', { class: 'btn btn-quiet case-rec-no', type: 'button' }, 'Not part of this case');
    no.addEventListener('click', () => post(root, state, ctx, `/api/case/cases/${d.case.id}/records`,
      { method: 'POST', body: { set_aside: [rec.ref] } }, 'records'));
    return where === 'new' ? [add, no] : [add, no];
  };
  if (canEdit && recs.new.length) {
    panel.appendChild(h('h3', null, `New since you last looked (${recs.new.length})`));
    const ul = h('ul', { class: 'stack case-rec-list case-rec-new' });
    for (const rec of recs.new) ul.appendChild(recordRow(rec, addOne(rec, 'new')));
    panel.appendChild(ul);
  }
  if (canEdit && recs.others.length) {
    panel.appendChild(h('h3', null, `Other records in BALM (${recs.others.length})`));
    panel.appendChild(h('p', { class: 'muted' },
      'Add the ones this case is about. A record stays in its own card; the case only points at it.'));
    const shown = state.showOthers ? recs.others : recs.others.slice(0, OTHERS_SHOWN);
    const ul = h('ul', { class: 'stack case-rec-list case-rec-others' });
    for (const rec of shown) ul.appendChild(recordRow(rec, addOne(rec, 'others')));
    panel.appendChild(ul);
    if (recs.others.length > shown.length) {
      const more = h('button', { class: 'btn btn-quiet', type: 'button' },
        `Show all ${recs.others.length}`);
      more.addEventListener('click', () => { state.showOthers = true; render(mountTarget, state, ctx); });
      panel.appendChild(h('div', { class: 'cluster' }, more));
    }
  }
  const off = Object.entries(rt.cards || {}).filter(([, v]) => v === 'unavailable').map(([k]) => k);
  if (off.length) {
    panel.appendChild(h('p', { class: 'muted case-cards-note' },
      `BALM could not read ${off.length === 1 ? 'this card' : 'these cards'} just now: ${off.join(', ')}. What they hold is not counted above.`));
  }
  const err = actionErrorEl(state, 'records');
  if (err) panel.appendChild(err);
  // Released reviews of the person's own that this case does not hold yet: picked by question and date,
  // never by an id (a review started from the Swarm card was invisible here until its id was pasted).
  const reviews = Array.isArray(rt.reviews) ? rt.reviews.filter((r) => r && r.run_id) : [];
  if (canEdit && reviews.length) {
    const pick = h('select', { class: 'select case-review-pick', 'aria-label': 'A review you have released' },
      reviews.map((r) => h('option', { value: r.run_id },
        `${r.question || 'A review'}${r.released ? ` — released ${ui.fmtDate(r.released)}` : ''}`)));
    const add = h('button', { class: 'btn', type: 'button', id: 'case-review-add' }, 'Add this review to the case');
    add.addEventListener('click', () => post(root, state, ctx, `/api/case/cases/${d.case.id}/reviews`,
      { method: 'POST', body: { run_id: pick.value } }, 'review'));
    panel.appendChild(h('div', { class: 'stack case-reviews', id: 'case-reviews' },
      h('h3', null, 'Add a review you have already released'),
      h('p', { class: 'muted' }, 'These are Swarm reviews you released that are not in this case yet.'),
      h('div', { class: 'cluster' }, pick, add)));
    const reviewErr = actionErrorEl(state, 'review');
    if (reviewErr) panel.appendChild(reviewErr);
  }
  return panel;
}

function notesPanel(root, state, ctx, canEdit) {
  const d = state.detail;
  const panel = h('section', { class: 'panel stack case-notes',
    'aria-labelledby': 'case-notes-h' });
  panel.appendChild(h('h2', { id: 'case-notes-h' }, `Your notes (${d.notes.length})`));
  panel.appendChild(h('p', { class: 'muted' },
    'Notes are stored encrypted; only you can read them. Tick “On the visit sheet” to put a note on the page for your doctor.'));
  const list = h('ul', { class: 'stack' });
  if (!d.notes.length) list.appendChild(h('li', { class: 'muted' }, 'No notes yet.'));
  for (const nt of d.notes) {
    const li = h('li', { class: 'stack case-note' },
      h('div', null,
        h('span', { class: 'muted case-dates' }, ui.fmtDate(nt.created)),
        nt.on_sheet ? h('span', { class: 'chip case-onsheet' }, 'on the visit sheet') : null),
      h('p', null, nt.body));
    if (canEdit) {
      const toggle = h('input', { class: 'case-note-onsheet', type: 'checkbox' });
      toggle.checked = Boolean(nt.on_sheet);
      toggle.addEventListener('change', () => post(root, state, ctx,
        `/api/case/notes/${nt.id}`,
        { method: 'PATCH', body: { on_sheet: toggle.checked } }, 'note'));
      const del = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Delete');
      del.addEventListener('click', async () => {
        const yes = await ui.confirmDialog({
          title: 'Delete this note?',
          body: 'The note is removed from this case. A sheet you already built keeps what it had.',
          confirmText: 'Delete note', danger: true,
        });
        if (!yes) return;
        await post(root, state, ctx, `/api/case/notes/${nt.id}`, { method: 'DELETE' }, 'note');
      });
      li.appendChild(h('label', { class: 'cluster' }, toggle,
        h('span', { class: 'muted' }, 'On the visit sheet'), del));
    }
    list.appendChild(li);
  }
  panel.appendChild(list);
  if (canEdit) {
    const draft = state.noteDraft;
    const body = h('textarea', { class: 'textarea note-input', rows: '3',
      'aria-label': 'New note', placeholder: 'What you noticed, in your own words…' });
    body.value = draft.body;
    body.addEventListener('input', () => { draft.body = body.value; });
    const onSheet = h('input', { class: 'note-onsheet', type: 'checkbox' });
    onSheet.checked = Boolean(draft.onSheet);
    onSheet.addEventListener('change', () => { draft.onSheet = onSheet.checked; });
    const add = h('button', { class: 'btn btn-primary', type: 'button' }, 'Add note');
    const nerr = h('span', { class: 'muted note-err', role: 'alert' });
    add.addEventListener('click', async () => {
      nerr.textContent = '';
      if (!okNote(body.value)) { nerr.textContent = 'Write something first (up to 20,000 characters).'; return; }
      await post(root, state, ctx, `/api/case/cases/${d.case.id}/notes`, {
        method: 'POST',
        body: { body: (body.value || '').trim(), on_sheet: onSheet.checked },
      }, 'note', () => { state.noteDraft = { body: '', onSheet: false }; });
    });
    panel.appendChild(h('div', { class: 'stack' },
      field('Add a note', body), h('label', { class: 'cluster' }, onSheet,
        h('span', { class: 'muted' }, 'On the visit sheet')),
      h('div', { class: 'cluster' }, add, nerr)));
  }
  const noteErr = actionErrorEl(state, 'note');
  if (noteErr) panel.appendChild(noteErr);
  return panel;
}

/* ------------------------------------------------------------ the sheet */
function isWritten(sheet) {
  return Boolean(sheet && sheet.payload && sheet.payload.schema === 2);
}

function renderSheet(root, state, ctx, canEdit) {
  const d = state.detail;
  const rt = d.runtime || null;
  const panel = h('section', { class: 'panel stack case-sheet',
    'aria-labelledby': 'case-sheet-h' });
  panel.appendChild(h('h2', { id: 'case-sheet-h' }, 'Doctor visit sheet'));
  panel.appendChild(h('p', { class: 'muted' },
    'One page to print and take to your appointment. BALM writes it from this case: the question, what happened, your medicines, key results, what is still missing. You add your questions, and you can change or take off any line. BALM never sends it to anyone; sharing it is always your own act.'));

  const sheet = d.sheet;
  if (canEdit) {
    const q = h('textarea', { class: 'textarea sheet-questions', rows: '3',
      'aria-label': 'Questions for the doctor (one per line)',
      placeholder: 'For example: Do I need another scan?' });
    q.value = state.sheetQ;
    const n = h('textarea', { class: 'textarea sheet-next', rows: '3',
      'aria-label': 'What to do next (one per line)',
      placeholder: 'For example: Book a follow-up in two weeks' });
    n.value = state.sheetN;
    // the preview follows the typing (it used to wait for the next save)
    const previewSlot = h('div', { class: 'case-sheet-preview' });
    const paintPreview = () => {
      const pq = parseLines(state.sheetQ, 12, QUESTION_MAX).lines;
      const pn = parseLines(state.sheetN, 12, QUESTION_MAX).lines;
      el.clear(previewSlot);
      previewSlot.appendChild(previewArticle(d.case, pq, pn));
    };
    q.addEventListener('input', () => { state.sheetQ = q.value; paintPreview(); });
    n.addEventListener('input', () => { state.sheetN = n.value; paintPreview(); });
    const build = h('button', { class: 'btn btn-primary', type: 'button' },
    'Build a new sheet version');
    const berr = h('span', { class: 'muted sheet-err', role: 'alert' });
    build.addEventListener('click', async () => {
      berr.textContent = '';
      const qs = parseLines(state.sheetQ, 12, QUESTION_MAX);
      const ns = parseLines(state.sheetN, 12, QUESTION_MAX);
      const problem = sheetProblem(state);
      if (problem) {
        berr.textContent = problem;
        return;
      }
      state.wording = null;
      await post(root, state, ctx, `/api/case/cases/${d.case.id}/sheet`, {
        method: 'POST',
        body: { questions: qs.lines, next_steps: ns.lines },
      }, 'sheet');
    });
    const editor = h('div', { class: 'stack case-sheet-editor' },
      field('Questions for the doctor (one per line, up to 12)', q),
      field('What to do next (one per line, up to 12)', n));
    const suggested = sheet && sheet.payload ? (sheet.payload.suggested_questions || []) : [];
    const open = suggested.filter((s) => !state.sheetQ.split('\n').map((x) => x.trim()).includes(s.text));
    if (open.length) {
      const box = h('div', { class: 'stack case-suggested' },
        h('p', { class: 'muted' },
          'Questions the AI review you released suggests asking. They are AI-drafted; add only the ones you want to ask.'));
      for (const s of open) {
        const add = h('button', { class: 'btn btn-quiet case-suggested-add', type: 'button' }, 'Add this question');
        add.addEventListener('click', () => {
          state.sheetQ = (state.sheetQ ? `${state.sheetQ.replace(/\s+$/, '')}\n` : '') + s.text;
          render(mountTarget, state, ctx);
        });
        box.appendChild(h('div', { class: 'case-suggested-row' }, h('span', null, s.text), add));
      }
      editor.appendChild(box);
    }
    editor.appendChild(h('div', { class: 'cluster' }, build, berr));
    panel.appendChild(editor);
    panel.appendChild(h('h3', null, 'Preview'));
    panel.appendChild(h('p', { class: 'muted' },
      'Your part of the page, as you type it. “Build a new sheet version” writes the whole sheet from the case and saves it.'));
    paintPreview();
    panel.appendChild(previewSlot);
  }
  const sheetErr = actionErrorEl(state, 'sheet');
  if (sheetErr) panel.appendChild(sheetErr);

  const versions = Array.isArray(d.versions) ? d.versions : [];
  const viewing = state.viewSheet && sheet && state.viewSheet.case_id === d.case.id
    && state.viewSheet.id !== sheet.id ? state.viewSheet : null;
  if (viewing) {
    panel.appendChild(versionView(state, ctx, viewing));
  } else if (sheet && sheet.payload) {
    panel.appendChild(h('h3', null,
      `Saved sheet — version ${sheet.version} · ${sheet.released_at
        ? `released ${ui.fmtDate(sheet.released_at)}`
        : 'draft, not shared yet'}`));
    const step8 = rt ? stepView(d, 8) : null;
    const stale = step8 && step8.balm ? step8.balm.stale : [];
    if (stale.length) {
      panel.appendChild(h('div', { class: 'stack case-sheet-stale' },
        h('strong', null, 'The case has changed since this sheet was written.'),
        itemsList(stale.map((text) => ({ text })), 'case-stale-list'),
        h('p', { class: 'muted' }, '“Build a new sheet version” writes it again from the case as it is now. Your questions and the lines you edited are kept.')));
    }
    const lineTools = canEdit && !sheet.released_at && isWritten(sheet);
    if (lineTools) {
      // The sheet reads as a page first. Its lines become editable on request.
      const toggle = h('button', { class: 'btn case-lines-toggle', type: 'button',
        'aria-pressed': state.lineTools ? 'true' : 'false' },
        state.lineTools ? 'Done changing lines' : 'Change or take off lines');
      toggle.addEventListener('click', () => {
        state.lineTools = !state.lineTools;
        state.lineEdit = null;
        render(mountTarget, state, ctx);
      });
      panel.appendChild(h('div', { class: 'cluster case-lines-bar' }, toggle,
        h('span', { class: 'muted' }, state.lineTools
          ? 'Every line has its own tools below it. A line you rewrite is marked as edited by you.'
          : 'You can rewrite any line, take it off the sheet, or put it back.')));
    }
    panel.appendChild(isWritten(sheet)
      ? writtenArticle(root, state, ctx, sheet, lineTools && state.lineTools)
      : sheetArticle(sheet.payload, sheet, false));
    const row = h('div', { class: 'cluster case-sheet-actions' });
    if (!sheet.released_at) {
      if (canEdit) {
        const rel = h('button', { class: 'btn btn-danger', type: 'button' },
          'Release this sheet to share it');
        rel.addEventListener('click', () => {
          state.release = { sheetId: sheet.id, phrase: '', err: '' };
          state.actionError = null;
          render(mountTarget, state, ctx);
        });
        row.appendChild(rel);
        // a draft built by mistake, or one still showing what was deleted elsewhere (ERRATA E41)
        const drop = h('button', { class: 'btn btn-quiet case-sheet-delete', type: 'button' }, 'Delete this draft');
        drop.addEventListener('click', async () => {
          const yes = await ui.confirmDialog({
            title: `Delete draft version ${sheet.version}?`,
            body: 'This draft is deleted for good. The versions you released stay as they are.',
            confirmText: 'Delete the draft', danger: true,
          });
          if (!yes) return;
          await post(mountTarget, state, ctx, `/api/case/sheets/${sheet.id}`, { method: 'DELETE' }, 'sheet');
        });
        row.appendChild(drop);
      } else if (d.case.status === 'halted') {
        row.appendChild(h('span', { class: 'muted' },
          'A halted case cannot share its sheet. Resume the case first.'));
      }
    }
    if (state.release && state.release.sheetId === sheet.id) {
      const phrase = h('input', { class: 'input release-phrase', type: 'text',
        'aria-label': `Type ${RELEASE_PHRASE} to confirm`,
        placeholder: `Type ${RELEASE_PHRASE} to confirm` });
      phrase.value = state.release.phrase || '';
      const perr = h('span', { class: 'case-release-err', role: 'alert' }, state.release.err || '');
      phrase.addEventListener('input', () => {
        state.release.phrase = phrase.value;
        state.release.err = ''; perr.textContent = '';
      });
      const go = h('button', { class: 'btn btn-danger', type: 'button' },
        'I am sharing this — release it');
      go.addEventListener('click', () => {
        if (state.release.phrase !== RELEASE_PHRASE) {
          // say why nothing happened instead of silently refusing
          state.release.err = `Type the word ${RELEASE_PHRASE} in capital letters, exactly, to confirm.`;
          perr.textContent = state.release.err;
          phrase.focus();
          return;
        }
        return post(root, state, ctx,
          `/api/case/sheets/${sheet.id}/release`,
          { method: 'POST', body: { confirm: true } }, 'sheet');
      });
      const no = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Not now');
      no.addEventListener('click', () => {
        state.release = null;
        render(mountTarget, state, ctx);
      });
      row.appendChild(h('div', { class: 'panel stack case-release-confirm' },
        h('strong', null, 'This is the human gate.'),
        h('span', { class: 'muted' },
          `Releasing marks this version as the one you are sharing. It leaves BALM only when you print it or hand it over yourself. Type ${RELEASE_PHRASE} to confirm you mean it.`),
        h('div', { class: 'cluster' }, phrase, go, no),
        perr));
    }
    if (typeof window !== 'undefined' && typeof window.print === 'function') {
      const printBtn = h('button', { class: 'btn case-print', type: 'button' }, 'Print this sheet');
      printBtn.addEventListener('click', () => window.print());
      row.appendChild(printBtn);
    }
    // the server sends this as a file download (plain text), not a page
    const print = h('a', { class: 'btn btn-quiet',
      href: `/api/case/sheets/${sheet.id}/print`, download: '' },
      'Download a plain-text copy to print');
    row.appendChild(print);
    panel.appendChild(row);
    if (lineTools) panel.appendChild(wordingBlock(root, state, ctx, sheet));
  } else if (!canEdit && d.case.status === 'closed') {
    panel.appendChild(h('p', { class: 'muted' },
      'No sheet was built while this case was open.'));
  }
  if (versions.length > 1) {
    panel.appendChild(versionsList(state, ctx, versions, sheet, viewing ? viewing.id : sheet && sheet.id));
  }
  return panel;
}

/** Every version of the sheet, newest first, the released ones marked. Any
 * of them can be looked at again and downloaded (ERRATA E41: once a newer
 * version was built, the one released to the doctor could not be opened). */
function versionsList(state, ctx, versions, newest, shownId) {
  const box = h('div', { class: 'stack case-sheet-versions no-print' });
  box.appendChild(h('h3', null, 'Every version of this sheet'));
  const ul = h('ul', { class: 'stack case-version-list' });
  for (const v of versions) {
    const li = h('li', { class: 'cluster case-version' },
      h('span', null, `Version ${v.version} · ${v.released_at
        ? `released ${ui.fmtDate(v.released_at)}` : `draft from ${ui.fmtDate(v.created)}`}`
        + (newest && v.id === newest.id ? ' · the newest' : '')));
    if (v.id === shownId) {
      li.appendChild(h('span', { class: 'muted' }, '(shown above)'));
    } else {
      const show = h('button', { class: 'btn btn-quiet case-version-show', type: 'button' }, 'Show this version');
      show.addEventListener('click', async () => {
        if (newest && v.id === newest.id) {
          state.viewSheet = null;
          render(mountTarget, state, ctx);
          return;
        }
        try {
          const out = await call(state, ctx, `/api/case/sheets/${v.id}`);
          state.viewSheet = out.sheet || null;
          state.actionError = null;
        } catch (err) {
          if (err && err.name === 'AbortError') return;
          state.actionError = { where: 'versions', text: degradeMessage(err) };
        }
        render(mountTarget, state, ctx);
      });
      li.appendChild(show);
    }
    li.appendChild(h('a', { class: 'btn btn-quiet case-version-print',
      href: `/api/case/sheets/${v.id}/print`, download: '' }, 'Download a plain-text copy'));
    ul.appendChild(li);
  }
  box.appendChild(ul);
  const err = actionErrorEl(state, 'versions');
  if (err) box.appendChild(err);
  return box;
}

/** An earlier version, read-only, as it was saved. */
function versionView(state, ctx, v) {
  const box = h('div', { class: 'stack case-sheet-version' });
  box.appendChild(h('h3', null, `Sheet version ${v.version} · ${v.released_at
    ? `released ${ui.fmtDate(v.released_at)}` : 'draft, not shared'}`));
  box.appendChild(h('p', { class: 'muted' },
    'An earlier version, exactly as it was saved. It does not change; the newest version is the one you work on.'));
  box.appendChild(isWritten(v) ? writtenArticle(mountTarget, state, ctx, v, false)
    : sheetArticle(v.payload, v, false));
  const back = h('button', { class: 'btn case-version-back', type: 'button' }, 'Back to the newest version');
  back.addEventListener('click', () => { state.viewSheet = null; render(mountTarget, state, ctx); });
  box.appendChild(h('div', { class: 'cluster case-sheet-actions' }, back,
    h('a', { class: 'btn btn-quiet', href: `/api/case/sheets/${v.id}/print`, download: '' },
      'Download a plain-text copy to print')));
  return box;
}

/** The optional model pass: asked for by the person, and only on a draft. */
function wordingBlock(root, state, ctx, sheet) {
  const box = h('div', { class: 'stack case-wording' });
  box.appendChild(h('h3', null, 'Shorter wording (optional, uses AI)'));
  box.appendChild(h('p', { class: 'muted' },
    'BALM can ask its built-in AI to shorten the lines that come from your records. It may only use words and numbers already in each line, and it may not leave out anything that carries meaning; a rewrite that does either is dropped and the line stays as it was. Your own words are never sent. You can put any line back.'));
  const go = h('button', { class: 'btn case-wording-go', type: 'button' }, 'Shorten the wording with AI');
  go.addEventListener('click', async () => {
    if (state.busy) return;          // one pass, or one write, at a time
    lock(root);
    // the pass can take minutes: a tab switch meanwhile neither redraws the
    // page with every button working nor lets a second pass start (ERRATA E41)
    state.busy = true;
    try {
      const out = await call(state, ctx, `/api/case/sheets/${sheet.id}/tighten`, { method: 'POST', body: {} });
      state.wording = out.wording || null;
      state.actionError = null;
      state.busy = false;
      await refreshCase(mountTarget, state, ctx, true);
    } catch (err) {
      state.busy = false;
      if (err && err.name === 'AbortError') return;
      state.actionError = { where: 'wording', text: degradeMessage(err) };
      render(mountTarget, state, ctx);
    }
  });
  box.appendChild(h('div', { class: 'cluster' }, go));
  const w = state.wording;
  if (w) {
    const said = {
      tightened: `AI shortened ${w.tightened} line${w.tightened === 1 ? '' : 's'}.`
        + (w.kept_original ? ` ${w.kept_original} rewrite${w.kept_original === 1 ? '' : 's'} added or lost something, so ${w.kept_original === 1 ? 'that line' : 'those lines'} kept the wording from your records.` : ''),
      unchanged: 'The AI answered, and nothing it wrote could be kept. Your sheet is unchanged.',
      unreadable: 'The AI’s answer could not be read. Your sheet is unchanged.',
      nothing_to_do: 'There is no line from your records to shorten on this sheet.',
    }[w.status] || '';
    if (said) box.appendChild(h('p', { class: 'case-wording-report', role: 'status' }, said));
  }
  const err = actionErrorEl(state, 'wording');
  if (err) box.appendChild(err);
  return box;
}

/** The person's own part of the sheet, live while they type. */
function previewArticle(c, questions, nextSteps) {
  const art = h('article', { class: 'dsheet case-sheet-art', 'aria-label': 'Preview of your questions',
    'data-preview': '1' });
  art.appendChild(h('h1', null, (c && c.title) || 'Visit sheet'));
  art.appendChild(h('p', { class: 'dsub' }, 'Preview · your questions and next steps, in your own words'));
  art.appendChild(h('h2', null, 'Questions to ask'));
  if (questions.length) {
    const ol = h('ol', { class: 'case-questions' });
    for (const q of questions) {
      ol.appendChild(h('li', null, h('span', { class: 'chk', 'aria-hidden': 'true' }),
        h('span', { class: 'txt' }, q)));
    }
    art.appendChild(ol);
  } else {
    art.appendChild(h('p', { class: 'muted' }, 'No questions listed yet.'));
  }
  art.appendChild(h('h2', null, 'What to do next'));
  if (nextSteps.length) {
    const ul = h('ul', null);
    for (const x of nextSteps) ul.appendChild(h('li', null, h('span', { class: 'txt' }, x)));
    art.appendChild(ul);
  } else {
    art.appendChild(h('p', { class: 'muted' }, 'No next steps listed yet.'));
  }
  return art;
}

/** One line of a sheet BALM wrote: its text, whose words it is, its status,
 * its source, and (on a draft) the person's tools for it. */
function sheetLine(root, state, ctx, sheet, line, tools) {
  const li = h('li', { class: `case-line origin-${line.origin}${line.edited ? ' is-edited' : ''}`,
    'data-line': line.id });
  const linePath = `/api/case/sheets/${sheet.id}/lines/${line.id}`;
  if (tools && state.lineEdit && state.lineEdit.id === line.id) {
    const box = h('textarea', { class: 'textarea case-line-input', rows: '3',
      maxlength: String(LINE_TEXT_MAX), 'aria-label': 'Rewrite this line' });
    box.value = state.lineEdit.text;
    box.addEventListener('input', () => { state.lineEdit.text = box.value; });
    const save = h('button', { class: 'btn btn-primary case-line-save', type: 'button' }, 'Save my wording');
    save.addEventListener('click', () => {
      if (!(state.lineEdit.text || '').trim()) return;
      post(root, state, ctx, linePath, { method: 'PATCH', body: { text: state.lineEdit.text } }, 'line',
        () => { state.lineEdit = null; });
    });
    const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
    cancel.addEventListener('click', () => { state.lineEdit = null; render(mountTarget, state, ctx); });
    li.appendChild(h('div', { class: 'stack case-line-form no-print' }, box,
      h('span', { class: 'muted' }, 'The line will be marked as edited by you, and BALM keeps what it replaced.'),
      h('div', { class: 'cluster' }, save, cancel)));
    return li;
  }
  if (line.date && (line.section === 'happened' || line.section === 'results')) {
    li.appendChild(h('span', { class: 'case-line-date' }, ui.fmtDate(line.date)));
    li.appendChild(document.createTextNode(' '));
  }
  li.appendChild(h('span', { class: 'txt' }, line.text));
  const refs = (line.sources || []).map((s) => s.ref).join(', ');
  const named = (line.sources || []).filter((s) => s && s.label);
  const cite = h('span', { class: 'src case-cite', title: refs }, ' (',
    h('span', { class: `case-origin case-origin-${line.edited ? 'you' : line.origin}` }, originWords(line)),
    line.status ? ` · ${line.status}` : '');
  if (named.length) {
    // A source that has a place in another card is a link to it (the server
    // sends "/app/<card>#open=<type>:<id>"); the words stay the same in print.
    cite.appendChild(document.createTextNode(' · source: '));
    named.forEach((s, i) => {
      if (i) cite.appendChild(document.createTextNode('; '));
      cite.appendChild(sourceHref(s.href)
        ? h('a', { class: 'case-src-link', href: s.href, 'data-nav': '1' }, s.label)
        : document.createTextNode(s.label));
    });
  }
  cite.appendChild(document.createTextNode(')'));
  li.appendChild(cite);
  if (line.record_changed) {
    li.appendChild(h('span', { class: 'src case-line-changed no-print' },
      ' The record this line came from has changed since you edited it.'));
  }
  if (tools) {
    const bar = h('div', { class: 'case-line-tools no-print' });
    const edit = h('button', { class: 'btn btn-quiet case-line-edit', type: 'button' }, 'Edit');
    edit.addEventListener('click', () => {
      state.lineEdit = { id: line.id, text: line.text };
      render(mountTarget, state, ctx);
    });
    bar.appendChild(edit);
    if (line.edited || line.tightened) {
      const back = h('button', { class: 'btn btn-quiet case-line-restore', type: 'button' },
        'Put the original back');
      back.addEventListener('click', () => post(root, state, ctx, linePath,
        { method: 'PATCH', body: { restore: true } }, 'line'));
      bar.appendChild(back);
    }
    const off = h('button', { class: 'btn btn-quiet case-line-remove', type: 'button' }, 'Take off');
    off.addEventListener('click', () => post(root, state, ctx, linePath,
      { method: 'PATCH', body: { removed: true } }, 'line'));
    bar.appendChild(off);
    li.appendChild(bar);
  }
  return li;
}

function writtenArticle(root, state, ctx, sheet, tools) {
  const m = sheet.payload;
  const art = h('article', { class: 'dsheet case-sheet-art case-sheet-written',
    'aria-label': 'Doctor visit sheet' });
  art.appendChild(h('h1', null, m.title));
  art.appendChild(h('p', { class: 'dsub' },
    `Version ${sheet.version} · ${sheet.released_at ? `released ${ui.fmtDate(sheet.released_at)}` : 'draft'}`
    + ` · written by BALM from your case${m.reading_grade != null
      ? ` · reading level: grade ${m.reading_grade} (estimate)` : ''}`));
  art.appendChild(h('p', { class: 'nma' }, m.not_medical_advice
    || 'This sheet is not medical advice. BALM does not diagnose or recommend treatment. You and your care team make every decision.'));
  art.appendChild(h('p', { class: 'case-legend' },
    h('span', { class: 'case-origin-you' }, 'Your own words'), ' are things you wrote. ',
    h('span', { class: 'case-origin-record' }, 'From your records'), ' was read from a record you keep in BALM. ',
    h('span', { class: 'case-origin-ai' }, 'Drafted by AI'), ' was written by a model and is not a clinician’s finding.'));
  const lines = (m.lines || []);
  const notes = m.section_notes || {};
  for (const [key, title] of SHEET_SECTIONS) {
    const rows = lines.filter((l) => l.section === key && !l.removed);
    if (!rows.length && !notes[key] && (key === 'review' || key === 'own')) continue;
    art.appendChild(h('h2', null, title));
    if (rows.length) {
      const ul = h('ul', { class: `case-lines case-lines-${key}` });
      for (const line of rows) ul.appendChild(sheetLine(root, state, ctx, sheet, line, tools));
      art.appendChild(ul);
    }
    if (notes[key]) art.appendChild(h('p', { class: 'muted case-section-note' }, notes[key]));
    else if (!rows.length) art.appendChild(h('p', { class: 'muted' }, 'Nothing is listed.'));
  }
  art.appendChild(h('h2', null, 'Questions to ask'));
  const origins = m.question_origins || [];
  if (m.questions && m.questions.length) {
    const ol = h('ol', { class: 'case-questions' });
    m.questions.forEach((q, i) => {
      // the note sits inside the text so a long question wraps as one paragraph
      ol.appendChild(h('li', null, h('span', { class: 'chk', 'aria-hidden': 'true' }),
        h('span', { class: 'txt' }, q,
          h('span', { class: 'src case-cite' }, origins[i] === 'ai'
            ? ' (suggested by the AI review; you chose to ask it)' : ' (your own words)'))));
    });
    art.appendChild(ol);
  } else {
    art.appendChild(h('p', { class: 'muted' }, 'No questions listed yet.'));
  }
  art.appendChild(h('h2', null, 'What to do next'));
  if (m.next_steps && m.next_steps.length) {
    const ul = h('ul', null);
    for (const x of m.next_steps) {
      ul.appendChild(h('li', null, h('span', { class: 'txt' }, x),
        h('span', { class: 'src case-cite' }, ' (your own words)')));
    }
    art.appendChild(ul);
  } else {
    art.appendChild(h('p', { class: 'muted' }, 'No next steps listed yet.'));
  }
  art.appendChild(h('p', { class: 'dfoot case-sheet-foot' }, sheetFootLine2(m)));
  const removed = lines.filter((l) => l.removed);
  if (removed.length) {
    const box = h('div', { class: 'stack case-removed no-print' },
      h('h2', null, `Taken off this sheet by you (${removed.length})`));
    const ul = h('ul', null);
    for (const line of removed) {
      const li = h('li', null, h('span', { class: 'txt' }, line.text));
      if (tools) {
        const back = h('button', { class: 'btn btn-quiet case-line-back', type: 'button' }, 'Put back');
        back.addEventListener('click', () => post(root, state, ctx,
          `/api/case/sheets/${sheet.id}/lines/${line.id}`,
          { method: 'PATCH', body: { removed: false } }, 'line'));
        li.appendChild(back);
      }
      ul.appendChild(li);
    }
    box.appendChild(ul);
    art.appendChild(box);
  }
  const lineErr = actionErrorEl(state, 'line');
  if (lineErr) art.appendChild(lineErr);
  return art;
}

/** A sheet from before BALM wrote them (typed by hand): shown as it was saved. */
function sheetArticle(m, sheet, preview) {
  const art = h('article', { class: 'dsheet case-sheet-art',
    'aria-label': 'Doctor visit sheet' });
  if (preview) art.setAttribute('data-preview', '1');
  art.appendChild(h('h1', null, m.title));
  art.appendChild(h('p', { class: 'dsub' },
    `${preview ? 'Preview · ' : (sheet && sheet.version ? `Version ${sheet.version} · ` : '')}` +
    `prepared for you and your care team${m.reading_grade != null
      ? ` · reading level: grade ${m.reading_grade} (estimate)` : ''}`));
  if (m.summary) art.appendChild(h('p', null, m.summary));
  const nma = m.not_medical_advice
    || 'This sheet is not medical advice. It lists what BALM found and the questions to ask. BALM does not diagnose or recommend treatment. You and your care team make every decision.';
  art.appendChild(h('p', { class: 'nma' }, nma));
  const cols = h('div', { class: 'cols' });
  const left = h('div', null);
  const right = h('div', null);
  left.appendChild(h('h2', null, 'What we know'));
  if (m.cited && m.cited.length) {
    const ul = h('ul', null);
    for (const f of m.cited) {
      const li = h('li', null, h('span', { class: 'txt' }, f.text));
      // plain words on the page; the exact record ids stay one hover away
      li.appendChild(h('span', { class: 'src case-cite', title: (f.refs || []).join(', ') },
        ` (${citeLabel(f)})`));
      ul.appendChild(li);
    }
    left.appendChild(ul);
  } else {
    left.appendChild(h('p', { class: 'muted' }, 'No confirmed findings yet.'));
  }
  left.appendChild(h('h2', null, "What we don't know yet"));
  if (m.missing && m.missing.length) {
    const ul = h('ul', null);
    for (const x of m.missing) ul.appendChild(h('li', null, h('span', { class: 'txt' }, x)));
    left.appendChild(ul);
  } else {
    left.appendChild(h('p', { class: 'muted' }, 'Nothing missing is listed yet.'));
  }
  if (m.uncited && m.uncited.length) {
    left.appendChild(h('h2', null, 'Not yet confirmed'));
    const ul = h('ul', { class: 'case-uncited' });
    for (const f of m.uncited) ul.appendChild(h('li', null, h('span', { class: 'txt' }, f.text)));
    left.appendChild(ul);
    left.appendChild(h('p', { class: 'muted' },
      'These points need a linked record before they are treated as facts.'));
  }
  right.appendChild(h('h2', null, 'Questions to ask'));
  if (m.questions && m.questions.length) {
    const ol = h('ol', { class: 'case-questions' });
    for (const q of m.questions) {
      // .chk is drawn as an empty tick box by the sheet stylesheet
      ol.appendChild(h('li', null, h('span', { class: 'chk', 'aria-hidden': 'true' }),
        h('span', { class: 'txt' }, q)));
    }
    right.appendChild(ol);
  } else {
    right.appendChild(h('p', { class: 'muted' }, 'No questions listed yet.'));
  }
  right.appendChild(h('h2', null, 'What to do next'));
  const nextSteps = m.next_steps || m.nextSteps || [];
  if (nextSteps.length) {
    const ul = h('ul', null);
    for (const x of nextSteps) ul.appendChild(h('li', null, h('span', { class: 'txt' }, x)));
    right.appendChild(ul);
  } else {
    right.appendChild(h('p', { class: 'muted' }, 'No next steps listed yet.'));
  }
  cols.appendChild(left);
  cols.appendChild(right);
  art.appendChild(cols);
  art.appendChild(h('p', { class: 'dfoot case-sheet-foot' }, sheetFootLine(m)));
  return art;
}

/* ------------------------------------------------------------ the glance */
function renderGlance(d) {
  const c = d.case;
  const wrap = h('div', { class: 'glance case-glance' });
  const left = h('div', { class: 'panel stack' });
  left.appendChild(h('h3', null, 'This case'));
  left.appendChild(h('p', null,
    ui.badge(statusLabel(c.status), statusTone(c.status))));
  const views = STEPS.map((spec) => stepView(d, spec.n));
  const doneN = views.filter((v) => v.status === 'done').length;
  const facts = [
    ['Condition', c.condition || '—'],
    ['Opened', ui.fmtDate(c.created)],
    ['Updated', ui.fmtDate(c.updated)],
    ['Steps done', `${doneN} of 9`],
    ['Linked records', String(d.links.length)],
    ['Notes', String(d.notes.length)],
    ['Sheets', d.sheet ? `v${d.sheet.version}${d.sheet.released_at ? ' · released' : ' · draft'}` : 'none'],
  ];
  if (c.status === 'halted' && c.halt_reason) facts.push(['Halted because', c.halt_reason]);
  const table = h('dl', { class: 'case-glance-facts' });
  for (const [k, v] of facts) {
    table.appendChild(h('dt', null, k));
    table.appendChild(h('dd', null, v));
  }
  left.appendChild(table);
  const right = h('div', { class: 'panel stack' });
  right.appendChild(h('h3', null, 'The path so far'));
  const ol = h('ol', { class: 'case-glance-path' });
  for (const spec of STEPS) {
    const view = views[spec.n - 1];
    if (view.status === 'not_started') continue;
    const s = d.steps.find((x) => x.n === spec.n) || { updated: null };
    ol.appendChild(h('li', null,
      h('span', { class: 'muted case-dates' }, view.by === 'you' || !view.checked ? (ui.fmtDate(s.updated) || '') : 'checked now'),
      h('span', null, `${spec.short} — ${stepLine(view)}`)));
  }
  if (!ol.childNodes.length) ol.appendChild(h('li', { class: 'muted' }, 'Nothing has started yet.'));
  right.appendChild(ol);
  if (d.notes.length) {
    right.appendChild(h('h3', null, 'Latest note'));
    right.appendChild(h('p', null, d.notes[0].body.slice(0, 200)));
  }
  wrap.appendChild(left);
  wrap.appendChild(right);
  return wrap;
}

/* ----------------------------------------------------------- the history */
function historyPanel(state, ctx) {
  const d = state.detail;
  const events = d.history || [];
  const panel = h('section', { class: 'panel stack case-history', 'aria-labelledby': 'case-history-h' });
  panel.appendChild(h('h2', { id: 'case-history-h' }, `What changed in this case (${events.length})`));
  if (!events.length) {
    panel.appendChild(h('p', { class: 'muted' },
      'Nothing yet. Records you add, plans you approve, reviews you start and sheets BALM writes are listed here with the time.'));
    return panel;
  }
  const shown = state.showHistory ? events : events.slice(0, 6);
  const ol = h('ol', { class: 'stack case-history-list' });
  for (const ev of shown) {
    const li = h('li', null,
      h('span', { class: 'muted case-dates' }, ui.fmtDate(ev.created)),
      h('span', { class: 'case-history-text' }, ` ${ev.text}`));
    if (ev.steps && ev.steps.length) {
      li.appendChild(h('span', { class: 'muted' }, ` Step${ev.steps.length === 1 ? '' : 's'} ${ev.steps.join(', ')}.`));
    }
    if (ev.detail && ev.detail.length) {
      const ul = h('ul', { class: 'case-history-detail' });
      for (const line of ev.detail) ul.appendChild(h('li', null, line));
      li.appendChild(ul);
    }
    ol.appendChild(li);
  }
  panel.appendChild(ol);
  if (events.length > shown.length) {
    const more = h('button', { class: 'btn btn-quiet', type: 'button' }, `Show all ${events.length}`);
    more.addEventListener('click', () => { state.showHistory = true; render(mountTarget, state, ctx); });
    panel.appendChild(h('div', { class: 'cluster' }, more));
  }
  return panel;
}

/* ------------------------------------------------------------- actions */
function lock(root) {
  const btns = root.querySelectorAll('button');
  for (const b of btns) b.setAttribute('disabled', '');
}

/** One write, then a fresh read. Returns true when it was saved; `onSaved`
 * runs right after the write lands (before the redraw) so a saved draft is
 * cleared. A failure is explained once, beside the action that failed
 * (`where`), and whatever the person had typed stays in the form. */
async function post(root, state, ctx, path, opts, where, onSaved) {
  if (state.busy) return false;      // one write at a time
  lock(root);
  // while the write is out, coming back to the tab does not redraw the page
  // with every button working again (ERRATA E41)
  state.busy = true;
  try {
    await call(state, ctx, path, opts);
    if (typeof onSaved === 'function') onSaved(); // drop the saved draft before the page redraws
    state.degraded = null;
    state.actionError = null;
    state.release = null;
    state.viewSheet = null;
    state.busy = false;
    await refreshCase(mountTarget, state, ctx, true);
    return true;
  } catch (err) {
    state.busy = false;
    if (err && err.name === 'AbortError') return false;
    state.actionError = { where: where || 'top', text: degradeMessage(err) };
    state.release = null;
    render(mountTarget, state, ctx);
    return false;
  }
}
