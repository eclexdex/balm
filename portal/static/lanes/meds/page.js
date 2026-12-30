/* BALM Medications page (CONTRACT §8 addendum E11) — encrypted meds list,
 * a one-tick-per-day "taken" check-in, current/past views and the
 * interaction check, over /api/meds.
 *
 * Privacy posture mirrored client-side: the page only ever shows DAY
 * buckets (no times). The interaction check shows what looked-up sources
 * say, each statement with the sources it came from; the disclaimer is
 * always on screen with it, "nothing found" is never worded as "safe", and
 * medicine names leave BALM only after the person has allowed it here.
 * Kit-only classes (E10: V4 brand); page.css adds layout scoped under
 * .lane-meds. Kit imported with a RELATIVE specifier for node --test. */
import { h, el, ui } from '../../kit/balm.js';
import {
  COURSE_DAYS_MAX, KINDS, KIND_HEADING, LOOKUP_SCOPE, ROUTES, SOURCE_KIND,
  adherenceMap, checkError, checkPlan, cleanExtra, courseDays, dayLabel,
  degradeMessage, doseLine, isConsentBlock, isCurrent, isFinished,
  localToday, lookedLine, medicineLine, modeLine, okDay, outOfDateLine,
  prescriberName, recentDays, resultGroups, routeLabel, safeUrl, savePayload,
  spanLine, stageLine, takenCount, takenLine, uncheckedWhy, webNote,
} from './model.js';

const CSS_HREF = '/static/lanes/meds/page.css';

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

/* ---------------------------------------------------------------- state */
function initialState(today) {
  return {
    meds: [],              // all meds (client splits current/past)
    people: [],            // care-team contacts (prescriber names)
    adh: new Map(),        // med_id -> Set(day)
    today,                 // the person's own calendar day
    day: today,            // selected check-in day
    tab: 'active',         // 'active' | 'history'
    adding: false,
    editing: null,         // med id with its edit form open
    draft: null,           // what was typed in the open form: {key, values}
    inter: null,           // GET /api/meds/interactions (null until loaded)
    interError: '',        // why the check panel could not load / start
    extras: [],            // typed-in items to check with the list
    consentText: null,     // the web-lookup consent text, once asked for
    asking: false,         // the consent prompt is open
    job: null,             // the running check (job view)
    degraded: null,        // banner text when a load fails
    linked: null,          // med id a link from another card asked for
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController()
    : null;
  ensureCss();
  // ctx.now is a test seam; the shell never sets it.
  const now = ctx && typeof ctx.now === 'function' ? ctx.now() : new Date();
  const state = initialState(localToday(now));
  const view = build(target, state, ctx);
  await Promise.all([loadMeds(state, ctx), loadPeople(state, ctx)]);
  await loadAdherence(state, ctx);
  await loadInter(state, ctx);
  if (alive) renderAll(state, view, ctx);
  if (alive) openFromLink(state, view, ctx);
  if (alive && state.job) watchJob(state, ctx, view);
  return view;
}

/* A link from another card ("/app/meds#open=med:<id>") shows that medication:
 * the tab it is on (Taking now or Past), its card marked and brought into
 * view. One that is gone leaves the card as it opens, and says so. */
function openFromLink(state, view, ctx) {
  const open = ctx && ctx.open;
  if (!open || open.type !== 'med' || typeof open.id !== 'string') return;
  const med = state.meds.find((m) => m.id === open.id);
  if (!med) {
    ui.toast('That medication could not be opened. It may have been deleted.', 'hold');
    return;
  }
  state.linked = med.id;
  view.setTab(isCurrent(med, state.today) ? 'active' : 'history');
  renderActive(state, view, ctx);
  renderHistory(state, view, ctx);
  const card = view.medCards && view.medCards[med.id];
  if (card && typeof card.scrollIntoView === 'function') card.scrollIntoView({ block: 'center' });
}

/** Remember a medication's card, and mark the one a link asked for. */
function keepCard(state, view, m, card) {
  if (!view.medCards) view.medCards = {};
  view.medCards[m.id] = card;
  if (state.linked === m.id) {
    card.classList.add('meds-linked');
    card.setAttribute('aria-current', 'true');
  }
  return card;
}

function unmount() {
  alive = false;
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
}

async function call(ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

const fmtDay = (d) => ui.fmtDate(d);

/* ----------------------------------------------------------------- loads */
async function loadMeds(state, ctx) {
  try {
    const d = await call(ctx, '/api/meds/meds?view=all');
    state.meds = d.meds || [];
    state.degraded = null;
  } catch (err) {
    state.meds = [];
    state.degraded = isConsentBlock(err)
      ? null : degradeMessage(err);
  }
}

/* Care-team contacts, so a prescriber is picked and shown by NAME. The
 * card works without them (the picker just offers "Not recorded"). */
async function loadPeople(state, ctx) {
  try {
    const d = await call(ctx, '/api/careteam/people');
    state.people = (d && d.people) || [];
  } catch {
    state.people = [];
  }
}

async function loadAdherence(state, ctx) {
  const to = state.day && state.day > state.today ? state.day : state.today;
  const from = recentDays(state.day && state.day < state.today
    ? state.day : state.today, 7)[0];
  try {
    const d = await call(ctx,
      `/api/meds/adherence?from=${from}&to=${to}`);
    state.adh = adherenceMap(d.days || []);
  } catch (err) {
    state.adh = new Map();
  }
}

/* The check panel's state: what may be used, a running check, the last
 * saved result and whether the list has changed since. */
async function loadInter(state, ctx) {
  try {
    const d = await call(ctx, '/api/meds/interactions');
    state.inter = d;
    state.job = d.running || null;
    state.interError = '';
  } catch (err) {
    state.inter = null;
    state.job = null;
    state.interError = 'The interaction check could not be loaded. Reload '
      + 'the page to try again.';
  }
}

async function refresh(state, ctx, view) {
  await loadMeds(state, ctx);
  await loadAdherence(state, ctx);
  await loadInter(state, ctx); // a changed list can make the last check out of date
  if (alive) renderAll(state, view, ctx);
}

/* ------------------------------------------------------------------ view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-meds stack' });

  // Shown once there is a medication (renderDownloads): the check-in log
  // as a spreadsheet file.
  const csvBtn = h('button', {
    class: 'btn btn-quiet meds-export-csv', type: 'button',
    title: 'A spreadsheet file of every day you ticked a medicine as taken',
  }, 'Download check-in log (CSV)');
  csvBtn.addEventListener('click', () => downloadCsv());
  view.downloads = h('div', { class: 'cluster meds-downloads', hidden: '' }, csvBtn);
  root.appendChild(h('div', { class: 'page-head' },
    h('h1', null, 'Medications'), view.downloads));
  root.appendChild(h('p', { class: 'muted meds-intro' },
    'The medicines you take, with a simple daily check-in so you can see '
    + 'what you have taken. Start by adding a medication.'));

  view.badges = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.badges);

  const tabActive = h('button', {
    class: 'tab', type: 'button', role: 'tab', 'aria-selected': 'true',
  }, 'Taking now');
  const tabHistory = h('button', {
    class: 'tab', type: 'button', role: 'tab', 'aria-selected': 'false',
  }, 'Past');
  const tabs = h('div', { class: 'tabs', role: 'tablist' },
    tabActive, tabHistory);
  root.appendChild(tabs);

  view.activePanel = h('div', { class: 'stack', role: 'tabpanel' });
  view.historyPanel = h('div', { class: 'stack', role: 'tabpanel',
                                 hidden: '' });
  root.appendChild(view.activePanel);
  root.appendChild(view.historyPanel);

  const setTab = (which) => {
    state.tab = which;
    tabActive.setAttribute('aria-selected', which === 'active'
      ? 'true' : 'false');
    tabHistory.setAttribute('aria-selected', which === 'history'
      ? 'true' : 'false');
    if (which === 'active') {
      view.activePanel.removeAttribute('hidden');
      view.historyPanel.setAttribute('hidden', '');
    } else {
      view.historyPanel.removeAttribute('hidden');
      view.activePanel.setAttribute('hidden', '');
    }
  };
  tabActive.addEventListener('click', () => setTab('active'));
  tabHistory.addEventListener('click', () => setTab('history'));
  view.tabHistory = tabHistory;
  view.setTab = setTab;

  view.interPanel = h('div', { class: 'card meds-inter' });
  root.appendChild(view.interPanel);

  target.appendChild(root);
  return view;
}

function renderAll(state, view, ctx) {
  renderBadges(state, view);
  renderDownloads(state, view);
  renderActive(state, view, ctx);
  renderHistory(state, view, ctx);
  renderInter(state, view, ctx);
}

/* The download is offered once the list holds a medication, current or
 * past; an empty or unloaded list has nothing to download. */
function renderDownloads(state, view) {
  if (state.meds.length && !state.degraded) view.downloads.removeAttribute('hidden');
  else view.downloads.setAttribute('hidden', '');
}

/* The check-in log as a spreadsheet file (GET /api/meds/export?format=csv):
 * every day a medicine was ticked as taken, not only the days on screen.
 * The server names the file and records the download. */
const CSV_HREF = '/api/meds/export?format=csv';
const CSV_NAME = 'balm-med-adherence.csv';

async function downloadCsv() {
  try {
    const res = await fetch(CSV_HREF, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`export failed (${res.status})`);
    const blob = await res.blob();
    if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.setAttribute('href', url);
    a.setAttribute('download', CSV_NAME);
    if (typeof a.click === 'function') a.click();
    const timer = setTimeout(() => URL.revokeObjectURL(url), 5000);
    if (timer && typeof timer.unref === 'function') timer.unref(); // node --test
  } catch {
    ui.toast('The download did not start. Please try again in a moment.', 'fail');
  }
}

function currentMeds(state) {
  return state.meds.filter((m) => isCurrent(m, state.today));
}

function pastMeds(state) {
  return state.meds.filter((m) => !isCurrent(m, state.today));
}

function renderBadges(state, view) {
  el.clear(view.badges);
  if (state.degraded) {
    view.badges.appendChild(ui.badge('Could not load', 'fail'));
    return;
  }
  const current = currentMeds(state);
  if (!current.length) return; // an empty list needs no "0 of 0" strip
  const taken = takenCount(state.adh, current, state.day);
  view.badges.appendChild(ui.badge(
    current.length === 1 ? '1 medication' : `${current.length} medications`,
    'pass'));
  view.badges.appendChild(ui.badge(
    takenLine(taken, current.length, state.day, state.today, fmtDay),
    taken === current.length ? 'pass' : (taken ? 'hold' : '')));
}

/* --------------------------------------------------------- active panel */
/* What the person typed in the open Add or Edit form is read before the
 * panel is drawn again (a check-in, another day), so the form comes back as
 * they left it. A form that was closed, or another one opened, starts afresh. */
function keepDraft(state, view) {
  const open = state.adding ? 'add' : state.editing;
  state.draft = open && view.openForm && view.openForm.key === open
    ? { key: open, values: view.openForm.read() } : null;
  view.openForm = null;
}

function renderActive(state, view, ctx) {
  keepDraft(state, view);
  const panel = view.activePanel;
  el.clear(panel);
  const current = currentMeds(state);
  const past = pastMeds(state);
  view.tabHistory.textContent = past.length ? `Past (${past.length})` : 'Past';

  panel.appendChild(buildAddForm(state, ctx, view));
  if (state.degraded) panel.appendChild(ui.degraded(state.degraded));

  if (!current.length) {
    if (!state.adding) {
      panel.appendChild(ui.emptyState(
        state.degraded ? 'Your medications could not be loaded'
          : 'No medications yet',
        state.degraded ? 'Nothing is shown rather than an out-of-date list.'
          : (past.length
            ? 'Nothing you are taking right now. Medications you stopped '
              + 'or finished are under Past.'
            : 'Add what you take, with the dose and how often. Then tick '
              + 'it off each day you take it.')));
    }
    return;
  }
  panel.appendChild(buildStrip(state, ctx, view, current));
  for (const m of current) panel.appendChild(medCard(state, ctx, view, m));
}

function buildStrip(state, ctx, view, current) {
  const wrap = h('div', { class: 'card meds-strip' });
  const body = h('div', { class: 'card-body stack' });
  wrap.appendChild(body);

  const dayInput = h('input', {
    class: 'input meds-day', type: 'date', id: 'meds-day',
    max: state.today,
  });
  dayInput.value = state.day || '';
  dayInput.addEventListener('change', async () => {
    if (!okDay(dayInput.value)) return;
    if (dayInput.value > state.today) {
      ui.toast('That day has not happened yet. Pick today or an earlier '
        + 'day.', 'hold');
      dayInput.value = state.day;
      return;
    }
    state.day = dayInput.value;
    await loadAdherence(state, ctx);
    if (alive) renderAll(state, view, ctx);
  });
  body.appendChild(h('div', { class: 'cluster meds-striphead' },
    h('div', { class: 'stack meds-striptitle' },
      h('h2', null, 'Daily check-in'),
      h('p', { class: 'muted' },
        'Tick each medicine once you have taken it. One tick per day; '
        + 'the time is not recorded.')),
    h('div', { class: 'field meds-dayfield' },
      h('label', { class: 'muted', for: 'meds-day' }, 'Day'), dayInput)));

  const days = recentDays(state.day || state.today, 7);
  for (const m of current) {
    const taken = state.adh.get(m.id)?.has(state.day) || false;
    const btn = h('button', {
      class: 'btn meds-taken', type: 'button',
      'aria-pressed': taken ? 'true' : 'false',
    }, taken ? `✓ ${m.name} taken` : `Mark ${m.name} as taken`);
    btn.addEventListener('click', () => toggleTaken(state, ctx, view, m, btn));
    const dots = h('div', { class: 'cluster meds-dots',
      'aria-label': `The 7 days up to this one for ${m.name}` },
      h('span', { class: 'muted meds-dotlabel' }, 'Last 7 days'),
      ...days.map((d) => {
        const hit = state.adh.get(m.id)?.has(d);
        return h('span', {
          class: 'meds-dot' + (hit ? ' is-taken' : ''),
          title: `${fmtDay(d)}: ${hit ? 'taken' : 'not marked'}`,
        }, dayLabel(d));
      }));
    body.appendChild(h('div', { class: 'stack meds-striprow' }, btn, dots));
  }
  return wrap;
}

async function toggleTaken(state, ctx, view, med, btn) {
  const day = state.day;
  if (!okDay(day)) { ui.toast('Pick a day first', 'hold'); return; }
  const taken = state.adh.get(med.id)?.has(day) || false;
  btn.setAttribute('disabled', '');
  try {
    if (taken) {
      await call(ctx, `/api/meds/meds/${med.id}/checkin/${day}`,
        { method: 'DELETE' });
    } else {
      await call(ctx, `/api/meds/meds/${med.id}/checkin`,
        { method: 'POST', body: { day } });
    }
    await refresh(state, ctx, view);
  } catch (err) {
    btn.removeAttribute('disabled');
    ui.toast(degradeMessage(err), 'fail');
  }
}

/* ------------------------------------------------------------ med cards */
function medFacts(state, m) {
  const who = prescriberName(m, state.people);
  return h('div', { class: 'stack meds-facts' },
    h('p', { class: 'muted meds-doseline' }, doseLine(m)),
    h('p', { class: 'muted' }, spanLine(m, state.today, fmtDay)),
    who ? h('p', { class: 'muted' }, `Prescribed by ${who}`) : null,
    m.notes ? h('p', { class: 'meds-notes-text' }, m.notes) : null,
    m.code ? h('p', { class: 'muted meds-codeline' },
      `Drug code (RxNorm) ${m.code}`) : null);
}

function medCard(state, ctx, view, m) {
  const actions = h('div', { class: 'cluster' });
  const card = keepCard(state, view, m, h('div', { class: 'card meds-med' },
    h('div', { class: 'card-body stack' },
      h('h2', { class: 'meds-name' }, m.name),
      medFacts(state, m),
      actions)));

  if (state.editing === m.id) {
    card.appendChild(editForm(state, ctx, view, m));
    return card;
  }

  const editBtn = h('button', { class: 'btn', type: 'button' }, 'Edit');
  editBtn.addEventListener('click', () => {
    state.editing = m.id;
    state.adding = false;
    renderAll(state, view, ctx);
  });
  const stopBtn = h('button', {
    class: 'btn btn-danger meds-stop', type: 'button',
  }, 'Stop taking');
  stopBtn.addEventListener('click', async () => {
    const okGo = await ui.confirmDialog({
      title: `Stop taking ${m.name}?`,
      body: 'It moves to Past with today as its last day. Your check-in '
        + 'ticks are kept, and you can restart it later.',
      confirmText: 'Stop taking', danger: true,
    });
    if (!okGo) return;
    try {
      // last day = today on the person's calendar (never before a start
      // day the person gave; one that is not known is not compared)
      const last = m.start_day && m.start_day > state.today
        ? m.start_day : state.today;
      await call(ctx, `/api/meds/meds/${m.id}`,
        { method: 'PATCH', body: { active: false, end_day: last } });
      ui.toast(`${m.name} moved to Past`, 'pass');
      await refresh(state, ctx, view);
    } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
  });
  actions.appendChild(editBtn);
  actions.appendChild(stopBtn);
  return card;
}

/* ------------------------------------------------------------ add / edit */
let fieldSeq = 0;

/** A labelled control: the label is bound to the control by id. */
function field(labelText, input, help) {
  fieldSeq += 1;
  const id = input.getAttribute('id') || `meds-f${fieldSeq}`;
  input.setAttribute('id', id);
  return h('div', { class: 'field meds-field' },
    h('label', { class: 'muted', for: id }, labelText), input,
    help ? h('p', { class: 'help' }, help) : null);
}

function routeSelect(value) {
  const sel = h('select', { class: 'select meds-route' },
    h('option', { value: '' }, 'Choose…'),
    ...ROUTES.map((r) => h('option', { value: r }, routeLabel(r))));
  sel.value = value && ROUTES.includes(value) ? value : '';
  return sel;
}

/** Kit h() sets the value ATTRIBUTE; make the property track it too (real
 * browsers expose the attribute as the default .value; keep the stub and
 * the browser on the same page). */
function inp(attrs) {
  const n = h('input', attrs);
  if (attrs && attrs.value !== undefined) n.value = attrs.value;
  return n;
}

function buildAddForm(state, ctx, view) {
  const wrap = h('div', { class: 'meds-add' });
  if (!state.adding) {
    const toggle = h('button', {
      class: 'btn btn-primary meds-addtoggle', type: 'button',
    }, 'Add medication');
    toggle.addEventListener('click', () => {
      state.adding = true;
      state.editing = null;
      renderActive(state, view, ctx);
    });
    wrap.appendChild(toggle);
    return wrap;
  }
  wrap.classList.add('panel');
  wrap.classList.add('stack');
  wrap.appendChild(h('h2', null, 'Add a medication'));
  wrap.appendChild(h('p', { class: 'muted' },
    'Only the name is needed. Everything except the dates is stored '
    + 'encrypted.'));
  wrap.appendChild(medForm(state, ctx, view, null));
  return wrap;
}

function medForm(state, ctx, view, m) {
  const editing = Boolean(m);
  const key = m ? m.id : 'add';
  const draft = state.draft && state.draft.key === key ? state.draft.values : null;
  const was = (field, value) => (draft && draft[field] !== undefined ? draft[field] : value);
  const name = inp({
    class: 'input meds-name-input', type: 'text', maxlength: '200',
    value: was('name', m ? m.name : ''), placeholder: 'e.g. Amoxicillin',
  });
  const dose = inp({
    class: 'input meds-dose', type: 'text', maxlength: '100',
    value: was('dose', m ? m.dose : ''), placeholder: 'e.g. 500 mg',
  });
  const route = routeSelect(was('route', m ? m.route : ''));
  const schedule = inp({
    class: 'input meds-schedule', type: 'text', maxlength: '200',
    value: was('schedule', m ? m.schedule : ''),
    placeholder: 'e.g. 1 capsule three times a day',
  });
  /* Empty unless the person gave a start date: the form never offers
   * today (or any day) as the day a medicine was started. */
  const startDay = inp({
    class: 'input meds-start', type: 'date',
    value: was('start_day', m ? (m.start_day || '') : ''),
  });

  /* How long is it for? A short course gets an end date up front, so it
   * stops asking for a daily tick once the course is over. */
  const hadEnd = Boolean(m && m.end_day);
  const course = h('select', { class: 'select meds-course' },
    h('option', { value: 'ongoing' }, 'Ongoing, no end date'),
    h('option', { value: 'days' }, 'A set number of days'),
    h('option', { value: 'until' }, 'Until a date I choose'));
  course.value = was('course', hadEnd ? 'until' : 'ongoing');
  const courseDaysIn = inp({
    class: 'input meds-course-days', type: 'number', inputmode: 'numeric',
    min: '1', max: String(COURSE_DAYS_MAX), step: '1', placeholder: 'e.g. 7',
    value: was('course_days', hadEnd ? String(courseDays(m.start_day, m.end_day) || '') : ''),
  });
  const endDay = inp({
    class: 'input meds-end', type: 'date', value: was('end_day', hadEnd ? m.end_day : ''),
  });
  const daysField = field('How many days?', courseDaysIn,
    'The first day counts: a 7-day course started on the 1st ends on the '
    + '7th.');
  const untilField = field('Last day', endDay);
  const showCourse = () => {
    daysField.hidden = course.value !== 'days';
    untilField.hidden = course.value !== 'until';
  };
  showCourse();
  course.addEventListener('change', showCourse);

  /* Prescriber: picked by name from the Care team card. */
  const prescriber = h('select', { class: 'select meds-prescriber' },
    h('option', { value: '' }, 'Not recorded'),
    ...state.people.map((p) => h('option', { value: p.id },
      p.org ? `${p.name} (${p.org})` : p.name)));
  const curPresc = m ? (m.prescriber_id || '') : '';
  if (curPresc && !state.people.some((p) => p.id === curPresc)) {
    prescriber.appendChild(h('option', { value: curPresc },
      'Someone no longer in your care team'));
  }
  prescriber.value = was('prescriber_id', curPresc);

  const notes = h('textarea', {
    class: 'textarea meds-notes', rows: '2', maxlength: '20000',
    placeholder: 'e.g. take with food',
  }, was('notes', m ? m.notes : ''));
  notes.value = was('notes', m ? m.notes : ''); // property mirrors default text content

  const code = inp({
    class: 'input meds-code', type: 'text', inputmode: 'numeric',
    maxlength: '8', value: was('code', m ? m.code : ''), placeholder: 'e.g. 723',
  });
  const codeBox = h('details', { class: 'meds-codebox' },
    h('summary', null, 'Drug code (optional)'),
    field('RxNorm code', code,
      'A number that identifies the exact drug. A pharmacy printout or a '
      + 'records download may list it as “RxNorm” or “RxCUI”. Most people '
      + 'leave this empty.'));
  if (was('code_open', Boolean(m && m.code))) codeBox.setAttribute('open', '');
  view.openForm = { key, read: () => ({
    name: name.value, dose: dose.value, route: route.value, schedule: schedule.value,
    start_day: startDay.value, course: course.value, course_days: courseDaysIn.value,
    end_day: endDay.value, prescriber_id: prescriber.value, notes: notes.value,
    code: code.value, code_open: codeBox.hasAttribute('open'),
  }) };

  const err = h('p', { class: 'form-error meds-formerr', role: 'alert' });
  err.hidden = true;
  const showErr = (text) => {
    err.textContent = text || '';
    err.hidden = !text;
  };
  const submit = h('button', {
    class: 'btn btn-primary', type: 'submit',
  }, editing ? 'Save changes' : 'Save medication');
  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' },
    'Cancel');
  cancel.addEventListener('click', () => {
    state.adding = false;
    state.editing = null;
    renderAll(state, view, ctx);
  });

  const form = h('form', { class: 'stack meds-form', novalidate: '' },
    field('Name', name),
    h('div', { class: 'cluster meds-fields' },
      field('Dose', dose), field('How you take it', route)),
    field('How often', schedule),
    h('div', { class: 'cluster meds-fields' },
      field('Start date (if you know it)', startDay,
        'Leave it empty if you are not sure. You can add it later with Edit.'),
      field('How long will you take it?', course),
      daysField, untilField),
    field('Prescribed by (optional)', prescriber, state.people.length ? null
      : 'People you add on the Care team card appear in this list.'),
    field('Notes (optional)', notes),
    codeBox,
    err,
    h('div', { class: 'cluster' }, submit, cancel));

  // a message about what was wrong goes away once the person starts fixing it
  form.addEventListener('input', () => showErr(''));
  form.addEventListener('submit', async (ev) => {
    if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
    showErr('');
    // A half-typed date reads as empty; it must not be saved as "no start
    // date" behind the person's back.
    if (startDay.validity && startDay.validity.badInput) {
      showErr('Please finish the start date, or clear it if you are not sure.');
      return;
    }
    const { body, bad } = savePayload({
      name: name.value, code: code.value, dose: dose.value,
      route: route.value, schedule: schedule.value,
      start_day: startDay.value, course: course.value,
      course_days: courseDaysIn.value, end_day: endDay.value,
      clear_end: editing && hadEnd,
      prescriber_id: prescriber.value, notes: notes.value,
    });
    if (bad) {
      if (bad[0][0] === 'code') codeBox.setAttribute('open', '');
      showErr(bad[0][1]);
      return;
    }
    submit.setAttribute('disabled', '');
    try {
      if (editing) {
        await call(ctx, `/api/meds/meds/${m.id}`,
          { method: 'PATCH', body });
        ui.toast('Changes saved', 'pass');
      } else {
        await call(ctx, '/api/meds/meds', { method: 'POST', body });
        ui.toast(`${body.name} added`, 'pass');
      }
      state.adding = false;
      state.editing = null;
      await refresh(state, ctx, view);
    } catch (e) {
      submit.removeAttribute('disabled');
      showErr(degradeMessage(e));
    }
  });
  return form;
}

function editForm(state, ctx, view, m) {
  const wrap = h('div', { class: 'stack meds-editbox' });
  wrap.appendChild(h('h3', null, `Edit ${m.name}`));
  wrap.appendChild(medForm(state, ctx, view, m));
  return wrap;
}

/* ---------------------------------------------------------- history panel */
function renderHistory(state, view, ctx) {
  const panel = view.historyPanel;
  el.clear(panel);
  const past = pastMeds(state);
  if (!past.length) {
    panel.appendChild(ui.emptyState('Nothing here yet',
      'Medications you stop, and short courses once they finish, move '
      + 'here with their dates.'));
    return;
  }
  for (const m of past) {
    const finished = isFinished(m, state.today);
    const restart = h('button', {
      class: 'btn meds-restart', type: 'button',
    }, finished ? 'I am still taking it' : 'Restart');
    restart.addEventListener('click', async () => {
      try {
        // a finished course is still "active" on the server; clearing its
        // last day makes it current again. A stopped one is restarted.
        await call(ctx, `/api/meds/meds/${m.id}`, { method: 'PATCH',
          body: finished ? { end_day: null } : { active: true } });
        ui.toast(`${m.name} is back under Taking now`, 'pass');
        await refresh(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    const del = h('button', {
      class: 'btn btn-danger meds-delete', type: 'button',
    }, 'Delete');
    del.addEventListener('click', async () => {
      const okGo = await ui.confirmDialog({
        title: `Delete ${m.name}?`,
        body: 'The medication and all of its check-in ticks are deleted '
          + 'for good.',
        confirmText: 'Delete', danger: true,
      });
      if (!okGo) return;
      try {
        await call(ctx, `/api/meds/meds/${m.id}`, { method: 'DELETE' });
        ui.toast('Deleted', 'pass');
        await refresh(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    panel.appendChild(keepCard(state, view, m, h('div', { class: 'card meds-med' },
      h('div', { class: 'card-body stack' },
        h('div', { class: 'cluster' },
          h('h2', { class: 'meds-name' }, m.name),
          ui.badge(finished ? 'Course finished' : 'Stopped', '')),
        medFacts(state, m),
        h('div', { class: 'cluster' }, restart, del)))));
  }
}

/* ------------------------------------------------- interaction check */
let pollTimer = null;

/** Poll a running check; when it ends, load the saved result (or the reason
 * it failed). ctx.pollMs is a test seam; the shell never sets it. */
function watchJob(state, ctx, view) {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  const every = ctx && Number(ctx.pollMs) >= 0 ? Number(ctx.pollMs) : 2000;
  const tick = async () => {
    pollTimer = null;
    if (!alive || !state.job) return;
    try {
      const j = await call(ctx, `/api/meds/interactions/jobs/${state.job.job_id}`);
      if (!alive) return;
      state.job = { ...state.job, ...j };
      if (j.status === 'done' || j.status === 'failed') {
        await loadInter(state, ctx);
        if (alive) renderInter(state, view, ctx);
        return;
      }
    } catch (err) {
      if (!alive) return;
      state.job = null;
      state.interError = 'The check is still running, but its progress could '
        + 'not be read. Reload the page in a minute to see the result.';
    }
    if (!alive) return;
    renderInter(state, view, ctx);
    if (state.job) pollTimer = setTimeout(tick, every);
  };
  pollTimer = setTimeout(tick, every);
}

async function startCheck(state, ctx, view, mode) {
  state.interError = '';
  try {
    const job = await call(ctx, '/api/meds/interactions/check',
      { method: 'POST', body: { mode, extras: state.extras } });
    state.job = job;
    state.asking = false;
    if (state.inter) state.inter.failed = null;
    renderInter(state, view, ctx);
    watchJob(state, ctx, view);
  } catch (err) {
    state.interError = checkError(err);
    if (alive) renderInter(state, view, ctx);
  }
}

/** Show the consent text before anything is sent; the person allows it
 * here (the same switch as under Account, then Consents) or declines. */
async function openConsent(state, ctx, view) {
  state.asking = true;
  state.interError = '';
  if (!state.consentText) {
    try {
      const d = await call(ctx, '/api/account/consent-texts');
      state.consentText = ((d && d.texts) || [])
        .find((t) => t.scope === LOOKUP_SCOPE) || null;
    } catch { state.consentText = null; }
  }
  if (alive) renderInter(state, view, ctx);
}

async function allowAndCheck(state, ctx, view) {
  try {
    await call(ctx, '/api/account/consents',
      { method: 'PUT', body: { consents: { [LOOKUP_SCOPE]: true } } });
    if (state.inter && state.inter.web) state.inter.web.consent = true;
  } catch (err) {
    state.interError = 'Your permission could not be saved, so nothing was '
      + 'sent. Please try again.';
    if (alive) renderInter(state, view, ctx);
    return;
  }
  await startCheck(state, ctx, view, 'web');
}

function extrasBox(state, ctx, view) {
  const max = (state.inter && state.inter.limits && state.inter.limits.extras) || 5;
  const input = inp({
    class: 'input meds-extra-input', type: 'text', maxlength: '80',
    placeholder: 'e.g. a pain reliever, a vitamin or a herbal product',
  });
  const add = h('button', { class: 'btn meds-extra-add', type: 'button' }, 'Add');
  view.extraInput = input;
  const push = () => {
    const name = cleanExtra(input.value);
    if (!name) return;
    if (state.extras.length >= max) {
      ui.toast(`You can add up to ${max} extra items to one check.`, 'hold');
      return;
    }
    if (!state.extras.some((x) => x.toLowerCase() === name.toLowerCase())) {
      state.extras.push(name);
    }
    renderInter(state, view, ctx);
  };
  add.addEventListener('click', push);
  input.addEventListener('keydown', (ev) => {
    if (ev && ev.key === 'Enter') {
      if (typeof ev.preventDefault === 'function') ev.preventDefault();
      push();
    }
  });
  const chips = h('div', { class: 'cluster meds-extras' },
    ...state.extras.map((name) => {
      const x = h('button', {
        class: 'btn btn-quiet meds-extra-remove', type: 'button',
        'aria-label': `Remove ${name} from the check`,
      }, `${name} ×`);
      x.addEventListener('click', () => {
        state.extras = state.extras.filter((e) => e !== name);
        renderInter(state, view, ctx);
      });
      return x;
    }));
  return h('div', { class: 'stack meds-extrabox' },
    field('Also check (optional)', input,
      'Something you are thinking of taking, or things you take without a '
      + 'prescription. They are checked with your list but not added to it.'),
    h('div', { class: 'cluster' }, add),
    state.extras.length ? chips : null);
}

/** A name still in the "Also check" box when the check starts is checked
 * too: the person need not press its small Add button first. False when it
 * cannot be (the limit of typed-in items is reached): nothing is sent then. */
function takeTyped(state, view) {
  const name = cleanExtra(view.extraInput && view.extraInput.value);
  if (!name || state.extras.some((x) => x.toLowerCase() === name.toLowerCase())) return true;
  const max = (state.inter && state.inter.limits && state.inter.limits.extras) || 5;
  if (state.extras.length >= max) {
    ui.toast(`You can add up to ${max} extra items to one check. Take one off to check `
      + `“${name}” too.`, 'hold');
    return false;
  }
  state.extras.push(name);
  return true;
}

function consentPrompt(state, ctx, view, plan) {
  const t = state.consentText;
  const box = h('div', { class: 'panel stack meds-consent', role: 'group',
    'aria-label': 'Permission to look up medicine names' });
  if (!t) {
    box.appendChild(h('p', null, 'The permission text could not be loaded, '
      + 'so the web lookup cannot be turned on from here right now. You can '
      + 'turn it on under Account, then Consents.'));
  } else {
    box.appendChild(h('h3', null, t.title));
    box.appendChild(h('p', null, t.plain));
    box.appendChild(h('p', { class: 'muted' }, `If you allow it: ${t.allows}`));
    box.appendChild(h('p', { class: 'muted' }, `If you do not: ${t.stops}`));
  }
  const row = h('div', { class: 'cluster' });
  if (t) {
    const yes = h('button', { class: 'btn btn-primary meds-consent-yes',
      type: 'button' }, 'Allow and check');
    yes.addEventListener('click', () => {
      yes.setAttribute('disabled', '');
      allowAndCheck(state, ctx, view);
    });
    row.appendChild(yes);
  }
  if (plan.localToo) {
    const local = h('button', { class: 'btn meds-consent-local',
      type: 'button' }, 'Check with the medical library only');
    local.addEventListener('click', () => startCheck(state, ctx, view, 'local'));
    row.appendChild(local);
  }
  const no = h('button', { class: 'btn btn-quiet meds-consent-no',
    type: 'button' }, 'Not now');
  no.addEventListener('click', () => {
    state.asking = false;
    renderInter(state, view, ctx);
  });
  row.appendChild(no);
  box.appendChild(row);
  if (!plan.localToo) {
    box.appendChild(h('p', { class: 'muted' }, 'Without this permission the '
      + 'check can only use BALM’s own medical library, which needs “Search '
      + 'medical literature for my questions” turned on under Account, then '
      + 'Consents.'));
  }
  return box;
}

function sourceItem(src, n) {
  const url = safeUrl(src.url);
  const title = src.title || url || 'Source';
  return h('li', { class: 'meds-source' },
    h('span', { class: 'muted' }, `[${n}] ${SOURCE_KIND[src.kind] || 'Source'}: `),
    url ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer',
      referrerpolicy: 'no-referrer' }, title) : h('span', null, title),
    h('span', { class: 'muted' }, ` (retrieved ${fmtDay(src.retrieved)})`),
    src.text ? h('details', { class: 'meds-excerpt' },
      h('summary', null, 'What it says'),
      h('p', null, src.text)) : null);
}

function pairCard(last, pair) {
  const sources = last.sources || {};
  const order = (pair.sources || []).filter((id) => sources[id]);
  const num = (id) => order.indexOf(id) + 1;
  const card = h('div', { class: 'panel stack meds-pair' },
    h('h3', null, pair.label));
  if ((pair.shared || []).length) {
    card.appendChild(h('p', { class: 'meds-shared' }, last.mode === 'local'
      // no name lookup: one name is inside the other ("Lisinopril/HCTZ" and "Lisinopril")
      ? `Both names include ${pair.shared.join(' and ')}, so this may be one medicine listed `
        + 'twice. Taking both could mean too much of it: ask your pharmacist.'
      : `Both contain ${pair.shared.join(' and ')} (from the name lookup). `
        + 'Ask your pharmacist whether taking both gives you too much of it.'));
  }
  if (pair.state === 'written') {
    for (const kind of KINDS) {
      const items = (pair.statements || []).filter((st) => st.kind === kind);
      if (!items.length) continue;
      card.appendChild(h('h4', null, KIND_HEADING[kind]));
      card.appendChild(h('ul', { class: 'meds-statements' },
        ...items.map((st) => h('li', null, st.text, ' ',
          h('span', { class: 'muted meds-cites' },
            (st.sources || []).map((id) => `[${num(id)}]`).join(' '))))));
    }
  } else if (pair.state === 'sources_only') {
    card.appendChild(h('p', null, 'The AI did not write a summary for this '
      + 'combination. The sources that were found are listed below; please '
      + 'read them with your pharmacist.'));
  } else if (pair.state === 'nothing_found') {
    card.appendChild(h('p', null, last.nothing_found_text
      || 'Nothing found in the sources searched. This is not the same as safe.'));
  }
  if (order.length) {
    card.appendChild(h('h4', null, order.length === 1 ? 'Source' : 'Sources'));
    card.appendChild(h('ol', { class: 'meds-sources' },
      ...order.map((id, i) => sourceItem(sources[id], i + 1))));
  }
  const looked = lookedLine(pair);
  if (looked) card.appendChild(h('p', { class: 'muted meds-looked' }, looked));
  return card;
}

function resultView(state, ctx, view) {
  const last = state.inter.last;
  const out = h('div', { class: 'stack meds-result' });
  const stale = outOfDateLine(last);
  out.appendChild(h('div', { class: 'cluster' },
    h('strong', null, `Checked on ${fmtDay(last.day)}`),
    stale ? ui.badge('Out of date', 'hold') : null,
    last.status === 'partial'
      ? ui.badge('Some lookups did not work', 'hold') : null));
  if (stale) out.appendChild(ui.degraded(stale));
  out.appendChild(h('p', { class: 'muted' }, modeLine(last)));
  if ((last.problems || []).length) {
    out.appendChild(h('div', { class: 'panel stack meds-problems' },
      h('strong', null, 'Not everything could be looked up'),
      h('ul', null, ...last.problems.map((t) => h('li', null, t)))));
  }
  out.appendChild(h('details', { class: 'meds-identified' },
    h('summary', null, 'How each medicine was identified'),
    h('ul', null, ...(last.medicines || []).map(
      (m) => h('li', null, medicineLine(m))))));

  const groups = resultGroups(last);
  for (const pair of groups.shown) out.appendChild(pairCard(last, pair));
  if (groups.nothing.length) {
    out.appendChild(h('div', { class: 'panel stack meds-nothing' },
      h('h3', null, 'Nothing found for these combinations'),
      h('ul', null, ...groups.nothing.map((p) => h('li', null, p.label))),
      h('p', null, last.nothing_found_text
        || 'Nothing found in the sources searched. This is not the same as safe.')));
  }
  if (groups.unchecked.length) {
    const limit = (state.inter.limits && state.inter.limits.searches) || 12;
    out.appendChild(h('div', { class: 'panel stack meds-unchecked' },
      h('h3', null, 'These combinations could not be checked'),
      h('ul', null, ...groups.unchecked.map((p) => h('li', null, p.label, ' ',
        h('span', { class: 'muted meds-why' }, uncheckedWhy(p, limit))))),
      h('p', null, 'Please ask your pharmacist about these.')));
  }
  if ((last.notes || []).length) {
    out.appendChild(h('ul', { class: 'muted meds-notes-list' },
      ...last.notes.map((t) => h('li', null, t))));
  }
  out.appendChild(h('p', { class: 'muted meds-caveat' }, 'When a source '
    + 'says it found no interaction, that is not proof the combination is '
    + 'safe for you. A source link opens that site in a new tab.'));
  return out;
}

function renderInter(state, view, ctx) {
  const wrap = view.interPanel;
  el.clear(wrap);
  const body = h('div', { class: 'card-body stack' });
  wrap.appendChild(body);
  const st = state.inter;
  const last = st && st.last;
  body.appendChild(h('div', { class: 'cluster' },
    h('h2', null, 'Check my medicines together'),
    last ? null : ui.badge('Not checked yet', '')));
  body.appendChild(h('p', { class: 'muted' },
    'BALM looks up each medicine, reads what official drug labels and other '
    + 'public sources say about taking them together, and an AI writes a '
    + 'short summary that names the source of every statement.'));
  // the disclaimer is on screen whenever this panel is
  body.appendChild(h('p', { class: 'panel meds-disclaimer', role: 'note' },
    (st && st.disclaimer) || 'This is an AI-assembled summary of public '
    + 'sources. It is not medical advice, and it can be wrong or incomplete. '
    + 'Do not start, stop or change a medicine because of it. Talk to a '
    + 'pharmacist or your prescriber. In an emergency, call emergency '
    + 'services.'));
  if (!st) {
    body.appendChild(ui.degraded(state.interError
      || 'The interaction check could not be loaded.'));
    return;
  }

  const live = h('div', { class: 'stack meds-interlive', 'aria-live': 'polite' });
  body.appendChild(live);
  const job = state.job;
  if (job && job.status !== 'done' && job.status !== 'failed') {
    const names = (job.medicines || []).join(', ');
    live.appendChild(h('div', { class: 'panel stack meds-running' },
      h('strong', null, 'Checking ' + (names || 'your medicines')),
      h('p', { class: 'meds-stage' }, stageLine(job)),
      h('p', { class: 'muted' }, job.mode === 'web'
        ? 'Only the names of these medicines are being looked up outside '
          + 'BALM. You can leave this page; the result is saved when it is '
          + 'ready.'
        : 'Only BALM’s own medical library is being searched. You can leave '
          + 'this page; the result is saved when it is ready.')));
  } else {
    const plan = checkPlan(st, state.extras);
    body.insertBefore(extrasBox(state, ctx, view), live);
    if (st.failed) {
      live.appendChild(ui.degraded(`The last check did not finish. ${st.failed.error
        || 'Please try again.'}`));
    }
    if (state.interError) live.appendChild(ui.degraded(state.interError));
    if (state.asking && plan.needsConsent) {
      live.appendChild(consentPrompt(state, ctx, view, plan));
    } else if (plan.can || plan.needsConsent) {
      const label = st.failed ? 'Try again'
        : (last ? 'Check again' : 'Check my medicines together');
      const go = h('button', {
        class: 'btn btn-primary meds-check', type: 'button',
      }, label);
      go.addEventListener('click', () => {
        if (!takeTyped(state, view)) return;
        if (plan.needsConsent) { openConsent(state, ctx, view); return; }
        go.setAttribute('disabled', '');
        startCheck(state, ctx, view, plan.mode);
      });
      live.appendChild(h('div', { class: 'cluster' }, go));
      const note = plan.needsConsent
        ? 'Looking medicines up sends their names, and nothing else about '
          + 'you, outside BALM. You will be asked before anything is sent.'
        : webNote(st);
      if (note) live.appendChild(h('p', { class: 'muted meds-webnote' }, note));
    } else {
      live.appendChild(h('p', { class: 'meds-cannot' }, plan.why));
    }
  }
  if (last) body.appendChild(resultView(state, ctx, view));
}
