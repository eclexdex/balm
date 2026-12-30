/* BALM Watch page (CONTRACT §8 addendum E11) — recurring care schedule
 * over /api/watch: due board (overdue / due-7d / upcoming) with one-tap
 * done, snooze, done log with notes + undo, add/edit form, synthetic demo
 * seed. D11: no outbound notifications exist; the copy says so plainly.
 * Kit-only classes (E10: V4 via v4.css+balm.css); page.css adds layout
 * scoped under .lane-watch. Kit imported RELATIVE so node --test resolves
 * it (timeline/library/visit page convention). */
import { h, el, ui } from '../../kit/balm.js';
import {
  BOARD_SECTIONS, CATEGORIES, INTRO, NO_NOTIFY_LINE, SNOOZE_CHOICES, UNITS,
  addDays, boardRows, cadenceWord, categoryLabel, categoryTone, consentMessage, degradeMessage,
  dueText, dueTone, fmtDay, isConsentBlock, localToday, nextDuePreview, snoozedText, summaryChips, today,
  validateDone, validateItem, validateSnooze,
} from './model.js';

const CSS_HREF = '/static/lanes/watch/page.css';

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

function setHidden(node, flag) {
  if (flag) node.setAttribute('hidden', '');
  else node.removeAttribute('hidden');
}

let alive = false;
let controller = null;

function initialState() {
  return {
    board: null,
    summary: null,
    detail: null,        // {item, events}
    formMode: null,      // null | 'add' | 'edit'
    form: null,
    errors: {},
    showArchived: false,
    archived: [],        // items taken off the board (so they can be brought back)
    degraded: null,
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await Promise.all([refreshBoard(state, ctx, view),
                     refreshSummary(state, ctx, view)]);
  return view;
}

function unmount() {
  alive = false;
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
}

async function call(ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

/* ------------------------------------------------------------------ data */
async function refreshBoard(state, ctx, view) {
  try {
    state.board = await call(ctx, '/api/watch/board');
    state.degraded = null;
  } catch (err) {
    state.board = null;
    state.degraded = degradeMessage(err);
  }
  // Archived items are not on the board; list them so they are never lost.
  try {
    const d = state.board ? await call(ctx, '/api/watch/items') : null;
    state.archived = ((d && d.items) || []).filter((i) => i && i.archived);
  } catch { state.archived = []; }
  renderDemoControl(state, ctx, view);
  renderBoard(state, view, ctx);
}

async function refreshSummary(state, ctx, view) {
  try {
    state.summary = await call(ctx, '/api/watch/summary');
  } catch (err) {
    state.summary = null;
  }
  renderSummary(state, view);
}

async function openDetail(state, ctx, view, id) {
  try {
    state.detail = await call(ctx, `/api/watch/items/${id}`);
    renderBoard(state, view, ctx);
    if (view.backBtn && typeof view.backBtn.focus === 'function') view.backBtn.focus();
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}

async function reloadAfterChange(state, ctx, view) {
  if (state.detail) {
    try {
      state.detail = await call(ctx, `/api/watch/items/${state.detail.item.id}`);
    } catch (err) { state.detail = null; }
  }
  await Promise.all([refreshBoard(state, ctx, view),
                     refreshSummary(state, ctx, view)]);
}

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-watch stack' });

  const head = h('div', { class: 'page-head' },
    h('h1', null, 'Care watch'),
    h('p', { class: 'sub' }, INTRO));
  root.appendChild(head);

  // D11: the honest no-notifications statement, always visible
  root.appendChild(h('div', { class: 'panel w-nonotify', role: 'note' },
    h('strong', null, 'No notifications are sent.'),
    h('span', null, ` ${NO_NOTIFY_LINE}`)));

  view.summaryBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.summaryBox);

  view.addBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Add something to track');
  view.addBtn.addEventListener('click', () => startForm(state, view, ctx, 'add'));
  view.actions = h('div', { class: 'cluster' }, view.addBtn);
  root.appendChild(view.actions);

  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);

  view.boardPanel = h('section', { class: 'stack' });
  view.detailPanel = h('section', { class: 'stack', hidden: '' });
  view.formPanel = h('section', { class: 'stack', hidden: '' });
  root.appendChild(view.boardPanel);
  root.appendChild(view.detailPanel);
  root.appendChild(view.formPanel);

  target.appendChild(root);
  view.root = root;
  renderBoard(state, view, ctx);
  return view;
}

function renderSummary(state, view) {
  el.clear(view.summaryBox);
  const chips = summaryChips(state.summary);
  if (!chips.length) return;
  for (const c of chips) {
    view.summaryBox.appendChild(ui.badge(`${c.label}: ${c.value}`, c.tone || undefined));
  }
}

function renderDemoControl(state, ctx, view) {
  if (view.seedBtn) { view.seedBtn.remove(); view.seedBtn = null; }
  // No environment guesses: absent/failed/false capability is production-safe.
  if (state.board?.demo_enabled !== true) return;
  view.seedBtn = h('button', { class: 'btn', type: 'button' }, 'Load demo set');
  view.seedBtn.setAttribute('aria-label', 'Load synthetic dev/test demo set');
  view.seedBtn.addEventListener('click', () => seedDemo(state, ctx, view));
  view.actions.appendChild(view.seedBtn);
}

function renderBoard(state, view, ctx) {
  el.clear(view.degradedBox);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));

  const showOther = Boolean(state.detail) || state.formMode;
  setHidden(view.boardPanel, showOther);
  setHidden(view.detailPanel, !state.detail || Boolean(state.formMode));
  setHidden(view.formPanel, !state.formMode);
  setHidden(view.actions, showOther);       // the add button belongs to the board
  if (state.formMode) { renderForm(state, view, ctx); return; }
  if (state.detail) { renderDetail(state, view, ctx); return; }

  el.clear(view.boardPanel);
  if (!state.board) return; // degraded banner is already up

  const rows = boardRows(state.board);
  const total = rows.reduce((a, r) => a + r.items.length, 0);
  if (!total) {
    view.boardPanel.appendChild(ui.emptyState(
      'Nothing on the watch board',
      state.board.demo_enabled === true
        ? 'Press “Add something to track” for a blood test, scan or visit that comes round again — or load the synthetic dev/test demo set to see how the board works.'
        : 'Press “Add something to track” for a blood test, scan or visit that comes round again.',
    ));
    renderArchived(state, view, ctx);
    return;
  }
  for (const { section, items } of rows) {
    if (!items.length) continue;
    const sec = h('section', { class: 'stack w-section' },
      h('h2', { class: 'w-sechead' },
        h('span', null, section.title),
        ' ',
        ui.badge(String(items.length), section.tone)));
    for (const it of items) sec.appendChild(itemRow(state, view, ctx, it));
    view.boardPanel.appendChild(sec);
  }
  renderArchived(state, view, ctx);
}

/* Archived items: off the board but always reachable, so "Archive" is never a dead end. */
function renderArchived(state, view, ctx) {
  const list = state.archived || [];
  if (!list.length) return;
  const box = h('details', { class: 'w-archived' },
    h('summary', null, `Archived (${list.length})`),
    h('p', { class: 'muted' }, 'These are not being tracked right now. Open one to put it back on the board or delete it.'));
  for (const it of list) {
    const open = h('button', { class: 'btn btn-quiet', type: 'button',
      'aria-label': `Open archived item: ${it.title}` }, 'Open');
    open.addEventListener('click', () => openDetail(state, ctx, view, it.id));
    box.appendChild(h('div', { class: 'card w-archrow' },
      h('div', { class: 'w-main stack' },
        h('strong', null, it.title),
        h('span', { class: 'muted' }, `${categoryLabel(it.category)} · every ${cadenceWord(it.cadence_n, it.cadence_unit)}`)),
      open));
  }
  view.boardPanel.appendChild(box);
}

function itemRow(state, view, ctx, it) {
  const now = today();
  const doneBtn = h('button', {
    class: 'btn btn-primary', type: 'button',
    'aria-label': `Mark done: ${it.title}`,
  }, 'Done');
  doneBtn.addEventListener('click', () => oneTapDone(state, ctx, view, it));
  const snoozeBtn = h('button', {
    class: 'btn', type: 'button',
    'aria-label': `Snooze 7 days: ${it.title}`,
  }, 'Put off 1 week');
  snoozeBtn.addEventListener('click', () => quickSnooze(state, ctx, view, it, 7));

  const chips = [ui.badge(categoryLabel(it.category), categoryTone(it.category)),
                 ui.badge(dueText(it, now), dueTone(it))];
  const sn = snoozedText(it, now);
  if (sn) chips.push(ui.badge(sn, ''));

  const row = h('div', {
    class: 'card w-row', tabindex: '0', role: 'button',
    'aria-label': `${it.title}, ${categoryLabel(it.category)}, ${dueText(it, now)}. Open details.`,
  },
    h('div', { class: 'w-main stack' },
      h('strong', null, it.title),
      h('span', { class: 'muted' },
        `every ${cadenceWord(it.cadence_n, it.cadence_unit)} · next due ${fmtDay(it.next_due)}`)),
    h('div', { class: 'cluster w-chips' }, chips),
    h('div', { class: 'cluster w-actions' }, doneBtn, snoozeBtn),
  );
  const open = () => openDetail(state, ctx, view, it.id);
  row.addEventListener('click', (ev) => {
    if (ev.target && ev.target.closest && ev.target.closest('button')) return;
    open();
  });
  row.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
  });
  return row;
}

async function oneTapDone(state, ctx, view, it) {
  try {
    // the day on the person's own calendar, not the server's UTC day
    await call(ctx, `/api/watch/items/${it.id}/done`,
      { method: 'POST', body: { done_date: localToday() } });
    ui.toast(`Marked done today: ${it.title}. It is also on your timeline.`, 'pass');
    await reloadAfterChange(state, ctx, view);
  } catch (err) {
    if (isConsentBlock(err)) ui.toast(consentMessage(), 'hold');
    else ui.toast(degradeMessage(err), 'fail');
  }
}

async function quickSnooze(state, ctx, view, it, days) {
  const v = validateSnooze(days);
  if (!v.ok) { ui.toast(v.errors.days, 'hold'); return; }
  try {
    await call(ctx, `/api/watch/items/${it.id}/snooze`,
      { method: 'POST', body: v.payload });
    ui.toast(`Put off by ${days} day${days === 1 ? '' : 's'}`, 'pass');
    await reloadAfterChange(state, ctx, view);
  } catch (err) {
    if (isConsentBlock(err)) ui.toast(consentMessage(), 'hold');
    else ui.toast(degradeMessage(err), 'fail');
  }
}

async function seedDemo(state, ctx, view) {
  if (state.board?.demo_enabled !== true) return;
  try {
    const d = await call(ctx, '/api/watch/demo-seed',
      { method: 'POST', body: {} });
    if (d.seeded === 0) {
      ui.toast('Demo items are already on your board', 'hold');
    } else {
      ui.toast(`Seeded ${d.seeded} synthetic demo items`, 'pass');
    }
    await reloadAfterChange(state, ctx, view);
  } catch (err) {
    if (isConsentBlock(err)) ui.toast(consentMessage(), 'hold');
    else ui.toast(degradeMessage(err), 'fail');
  }
}

/* --------------------------------------------------------------- detail */
function kv(label, value) {
  return h('div', { class: 'w-kv' },
    h('dt', { class: 'muted' }, label),
    h('dd', null, value));
}

function renderDetail(state, view, ctx) {
  el.clear(view.detailPanel);
  const { item: it, events } = state.detail;
  const now = today();

  view.backBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, '← All tracked items');
  view.backBtn.addEventListener('click', () => {
    state.detail = null; renderBoard(state, view, ctx);
  });
  const editBtn = h('button', { class: 'btn', type: 'button' }, 'Edit');
  editBtn.addEventListener('click', () => startForm(state, view, ctx, 'edit'));
  const archBtn = h('button', { class: 'btn', type: 'button' },
    it.archived ? 'Put back on the board' : 'Archive');
  archBtn.addEventListener('click', async () => {
    try {
      await call(ctx, `/api/watch/items/${it.id}`,
        { method: 'PATCH', body: { archived: !it.archived } });
      ui.toast(it.archived ? 'Back on the board' : 'Archived. Find it under “Archived” at the bottom of the board.', 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
  });
  const delBtn = h('button', { class: 'btn btn-danger', type: 'button' }, 'Delete');
  delBtn.addEventListener('click', () => deleteItem(state, ctx, view, it));

  view.detailPanel.appendChild(h('div', { class: 'cluster' }, view.backBtn));
  const panel = h('div', { class: 'card stack' },
    h('h2', { class: 'w-title' }, it.title),
    h('div', { class: 'cluster' },
      ui.badge(categoryLabel(it.category), categoryTone(it.category)),
      ui.badge(dueText(it, now), dueTone(it)),
      snoozedText(it, now) ? ui.badge(snoozedText(it, now), '') : null),
    h('dl', { class: 'w-kvs' },
      kv('Repeats', `every ${cadenceWord(it.cadence_n, it.cadence_unit)}`),
      kv('Counted from', fmtDay(it.anchor_date)),
      kv('Next due', it.next_due ? fmtDay(it.next_due) : 'Not tracked while archived'),
      kv('Last done', it.last_done ? fmtDay(it.last_done) : 'Not yet'),
      it.artifact_ref ? kv('Reference', it.artifact_ref) : null,
    ),
    h('div', { class: 'cluster' }, editBtn, archBtn, delBtn),
    it.note ? h('div', { class: 'panel' }, h('p', { class: 'w-note' }, it.note)) : null,
  );
  view.detailPanel.appendChild(panel);

  // log done with note + date (the board's one-tap is the fast path)
  const dIn = h('input', { class: 'input w-done-date', type: 'date',
    'aria-label': 'Done on date', value: localToday() });
  const nIn = h('input', { class: 'input w-done-note', type: 'text',
    placeholder: 'For example: fasting blood test done',
    'aria-label': 'Note about this time (optional)', maxlength: '500' });
  const logBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Save as done');
  logBtn.addEventListener('click', async () => {
    const v = validateDone(dIn.value, nIn.value);
    if (!v.ok) { ui.toast(Object.values(v.errors)[0], 'hold'); return; }
    try {
      await call(ctx, `/api/watch/items/${it.id}/done`,
        { method: 'POST', body: v.payload });
      ui.toast('Saved. It is also on your timeline.', 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) {
      if (isConsentBlock(err)) ui.toast(consentMessage(), 'hold');
      else ui.toast(degradeMessage(err), 'fail');
    }
  });
  view.detailPanel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'Record that it was done'),
    h('div', { class: 'w-doneform' },
      h('label', { class: 'field' }, h('span', null, 'Date it was done'), dIn),
      h('label', { class: 'field w-grow' }, h('span', null, 'Note (optional)'), nIn),
      logBtn),
    h('p', { class: 'muted' },
      'The next due date is then counted from that day.')));

  // snooze controls
  const snoozeRow = h('div', { class: 'cluster' });
  for (const c of SNOOZE_CHOICES) {
    const b = h('button', { class: 'btn', type: 'button' }, c.label);
    b.addEventListener('click', () => quickSnooze(state, ctx, view, it, c.days));
    snoozeRow.appendChild(b);
  }
  view.detailPanel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'Put it off'),
    h('p', { class: 'muted' },
      'Moves the due date later by the time you pick. Recording it as done clears this.'),
    snoozeRow));

  // done log
  const logList = h('div', { class: 'stack' });
  for (const ev of events || []) {
    const rm = h('button', { class: 'btn btn-quiet', type: 'button',
      'aria-label': `Remove the entry for ${fmtDay(ev.done_date)}` }, 'Remove');
    rm.addEventListener('click', async () => {
      try {
        await call(ctx, `/api/watch/items/${it.id}/events/${ev.id}`,
          { method: 'DELETE' });
        ui.toast('Entry removed. The next due date was worked out again.', 'pass');
        await reloadAfterChange(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    logList.appendChild(h('div', { class: 'cluster w-ev' },
      h('span', { class: 'w-evdate' }, fmtDay(ev.done_date)),
      h('span', { class: 'grow' }, ev.note || ''),
      rm));
  }
  if (!events || !events.length) {
    logList.appendChild(h('p', { class: 'muted' }, 'Not recorded as done yet.'));
  }
  view.detailPanel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'Times it was done'), logList));
}

async function deleteItem(state, ctx, view, it) {
  const yes = await ui.confirmDialog({
    title: 'Stop tracking this?',
    body: `“${it.title}” and the record of when it was done are deleted. This cannot be undone.`,
    confirmText: 'Delete', danger: true,
  });
  if (!yes) return;
  try {
    await call(ctx, `/api/watch/items/${it.id}`, { method: 'DELETE' });
    ui.toast('Deleted', 'pass');
    state.detail = null;
    await reloadAfterChange(state, ctx, view);
  } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
}

/* ----------------------------------------------------------------- form */
function startForm(state, view, ctx, mode) {
  state.formMode = mode;
  state.errors = {};
  const it = mode === 'edit' && state.detail ? state.detail.item : null;
  state.form = it ? {
    title: it.title || '', category: it.category || 'other',
    cadence_n: String(it.cadence_n ?? 3), cadence_unit: it.cadence_unit || 'm',
    anchor_date: it.anchor_date || '', artifact_ref: it.artifact_ref || '',
    note: it.note || '',
  } : {
    title: '', category: 'lab', cadence_n: '3', cadence_unit: 'm',
    anchor_date: localToday(), artifact_ref: '', note: '',
  };
  renderBoard(state, view, ctx);
}

function renderForm(state, view, ctx) {
  el.clear(view.formPanel);
  const editing = state.formMode === 'edit';
  const inputs = {};
  const box = h('div', { class: 'card stack' },
    h('h2', null, editing ? 'Edit tracked item' : 'Add something to track'));
  const grid = h('div', { class: 'stack' });
  const errNodes = {};
  const errLine = (key) => {
    if (!state.errors[key]) return null;
    errNodes[key] = h('p', { class: 'w-err', role: 'alert' }, state.errors[key]);
    return errNodes[key];
  };
  // A message about a field goes away as soon as that field is changed.
  const fixed = (...keys) => {
    for (const key of keys) {
      delete state.errors[key];
      if (errNodes[key]) { errNodes[key].remove(); delete errNodes[key]; }
    }
  };

  const titleIn = h('input', { class: 'input', type: 'text', id: 'w-f-title',
    placeholder: 'For example: cholesterol blood test',
    value: state.form.title, maxlength: '200' });
  titleIn.addEventListener('input', () => { state.form.title = titleIn.value; fixed('title'); });
  inputs.title = titleIn;
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'w-f-title' }, 'What do you want to keep track of?'),
    titleIn, errLine('title')));

  const catSel = h('select', { class: 'select', id: 'w-f-cat' },
    ...CATEGORIES.map((c) => h('option', { value: c }, categoryLabel(c))));
  catSel.addEventListener('change', () => { state.form.category = catSel.value; });
  catSel.value = state.form.category;
  inputs.category = catSel;
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'w-f-cat' }, 'What kind of thing is it?'),
    catSel, errLine('category')));

  const preview = h('p', { class: 'muted w-preview', role: 'status' });
  const syncPreview = () => {
    const due = nextDuePreview(state.form);
    preview.textContent = due
      ? `It will next be due on ${fmtDay(due)}. BALM will not send a reminder: look here when you sign in.`
      : 'Fill in how often and the date above to see when it will next be due.';
  };

  const nIn = h('input', { class: 'input w-cadence-n', type: 'number', min: '1', id: 'w-f-n',
    max: '120', 'aria-label': 'How many', value: state.form.cadence_n });
  nIn.addEventListener('input', () => { state.form.cadence_n = nIn.value; fixed('cadence_n'); syncPreview(); });
  inputs.cadence_n = nIn;
  const unitSel = h('select', { class: 'select', 'aria-label': 'Days, weeks or months' },
    ...UNITS.map((u) => h('option', { value: u.value }, u.label)));
  unitSel.addEventListener('change', () => { state.form.cadence_unit = unitSel.value; syncPreview(); });
  unitSel.value = state.form.cadence_unit;
  inputs.cadence_unit = unitSel;
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'w-f-n' }, 'How often does it come round? Every'),
    h('div', { class: 'cluster w-every' }, nIn, unitSel),
    errLine('cadence_n'), errLine('cadence_unit')));

  const anchorIn = h('input', { class: 'input', type: 'date', id: 'w-f-anchor',
    value: state.form.anchor_date });
  anchorIn.addEventListener('input', () => { state.form.anchor_date = anchorIn.value; fixed('anchor_date'); syncPreview(); });
  inputs.anchor_date = anchorIn;
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'w-f-anchor' }, 'When was it last done? (If never, pick the day to start counting from.)'),
    anchorIn, errLine('anchor_date')));

  const noteIn = h('input', { class: 'input', type: 'text', id: 'w-f-note',
    placeholder: 'For example: needs fasting beforehand',
    value: state.form.note, maxlength: '2000' });
  noteIn.addEventListener('input', () => { state.form.note = noteIn.value; });
  inputs.note = noteIn;
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'w-f-note' }, 'Note to yourself (optional)'),
    noteIn, errLine('note')));

  // A reference to another record is rarely needed: it is kept, out of the way.
  const refIn = h('input', { class: 'input', type: 'text', id: 'w-f-ref',
    value: state.form.artifact_ref, maxlength: '64' });
  refIn.addEventListener('input', () => { state.form.artifact_ref = refIn.value; fixed('artifact_ref'); });
  inputs.artifact_ref = refIn;
  const more = h('details', { class: 'w-more' },
    h('summary', null, 'More options'),
    h('div', { class: 'field' },
      h('label', { for: 'w-f-ref' }, 'Reference to a related record (optional)'),
      refIn,
      h('p', { class: 'muted' }, 'Leave this empty unless you were given a reference to put here.'),
      errLine('artifact_ref')));
  if (state.form.artifact_ref || state.errors.artifact_ref) more.setAttribute('open', '');
  grid.appendChild(more);

  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', () => {
    state.formMode = null; state.errors = {};
    renderBoard(state, view, ctx);
  });
  const save = h('button', { class: 'btn btn-primary', type: 'button' },
    editing ? 'Save changes' : 'Start tracking');
  save.addEventListener('click', async () => {
    const v = validateItem(state.form);
    if (!v.ok) { state.errors = v.errors; renderForm(state, view, ctx); return; }
    try {
      if (editing) {
        await call(ctx, `/api/watch/items/${state.detail.item.id}`,
          { method: 'PATCH', body: v.payload });
      } else {
        const d = await call(ctx, '/api/watch/items', { method: 'POST', body: v.payload });
        state.detail = { item: d.item, events: [] };
      }
      state.formMode = null; state.errors = {};
      ui.toast(editing ? 'Changes saved' : 'Now on your board', 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) {
      if (isConsentBlock(err)) ui.toast(consentMessage(), 'hold');
      else ui.toast(degradeMessage(err), 'fail');
    }
  });

  syncPreview();
  box.appendChild(grid);
  box.appendChild(preview);
  box.appendChild(h('div', { class: 'cluster' }, save, cancel));
  view.formPanel.appendChild(box);
}
