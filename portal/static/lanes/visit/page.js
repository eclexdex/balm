/* BALM Visits page (CONTRACT §8 addendum E11) — the member's log of
 * appointments and hospital stays over /api/visit: year-grouped list, detail
 * view with attached files and follow-ups, add/edit form. One thing is on
 * screen at a time (list, one visit, or the form), so there is never a
 * second "Add visit" button behind an open form. Kit-only classes (E10: V4 via v4.css+balm.css);
 * page.css adds layout scoped under .lane-visit. Kit imported RELATIVE so
 * node --test resolves it (timeline/library page convention). */
import { h, el, ui } from '../../kit/balm.js';
import {
  contactLabel, degradeMessage, dueStatus, dueText, filterVisits, fmtBytes,
  groupByYear, rowChips, summaryChips, today, validateFollowup,
  validateVisit, visitAria, visitLabel,
} from './model.js';

const CSS_HREF = '/static/lanes/visit/page.css';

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
    visits: [],
    years: [],
    q: '',
    year: '',
    summary: null,
    detail: null,        // {visit, followups, attachments}
    formMode: null,      // null | 'add' | 'edit'
    form: null,
    errors: {},
    formError: '',       // a refused save, in plain words
    fupError: '',        // a refused follow-up, in plain words
    people: [],          // care-team contacts (linked by name, never by id)
    degraded: null,
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await Promise.all([refreshList(state, ctx, view),
                     refreshSummary(state, ctx, view),
                     loadPeople(state, ctx)]);
  // A link from another card ("/app/visit#open=visit:<id>") opens that visit.
  // One that is gone leaves the list as it is, and says so.
  const open = ctx && ctx.open;
  if (alive && open && open.type === 'visit' && typeof open.id === 'string') {
    try {
      state.detail = await call(ctx, `/api/visit/visits/${open.id}`);
      renderList(state, view, ctx);
    } catch {
      if (alive) ui.toast('That visit could not be opened. It may have been deleted.', 'hold');
    }
  }
  return view;
}

/* Care-team contacts, so a visit is linked to a person picked by name. The
 * page works without them (the picker is simply not offered). */
async function loadPeople(state, ctx) {
  try {
    const d = await call(ctx, '/api/careteam/people');
    state.people = (d && d.people) || [];
  } catch {
    state.people = [];
  }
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
async function refreshList(state, ctx, view) {
  try {
    const d = await call(ctx, '/api/visit/visits');
    state.visits = d.visits || [];
    state.years = d.years || [];
    state.degraded = null;
  } catch (err) {
    state.visits = [];
    state.degraded = degradeMessage(err);
  }
  renderList(state, view, ctx);
}

async function refreshSummary(state, ctx, view) {
  try {
    state.summary = await call(ctx, '/api/visit/summary');
  } catch (err) {
    state.summary = null; // head strip degrades to a hint, list stays honest
  }
  renderSummary(state, view);
}

async function openDetail(state, ctx, view, id) {
  try {
    state.detail = await call(ctx, `/api/visit/visits/${id}`);
    renderList(state, view, ctx);
    if (view.backBtn && typeof view.backBtn.focus === 'function') view.backBtn.focus();
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}

async function reloadAfterChange(state, ctx, view) {
  if (state.detail) {
    try {
      state.detail = await call(ctx, `/api/visit/visits/${state.detail.visit.id}`);
    } catch (err) { state.detail = null; }
  }
  await Promise.all([refreshList(state, ctx, view),
                     refreshSummary(state, ctx, view)]);
}

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-visit stack' });

  root.appendChild(h('div', { class: 'page-head' }, h('h1', null, 'Visits')));
  root.appendChild(h('p', { class: 'muted v-intro' },
    'A log of your appointments and hospital stays: who you saw, why, and '
    + 'what happened. Add a visit to keep its notes, files and follow-ups '
    + 'together.'));

  view.summaryBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.summaryBox);

  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);

  // List tools: shown with the list only (hidden while a visit or the form
  // is open, so nothing behind it competes for the same words).
  view.addBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Add visit');
  view.addBtn.addEventListener('click', () => startForm(state, view, ctx, 'add'));
  const qIn = h('input', {
    class: 'input v-q', type: 'search', placeholder: 'Search visits',
    'aria-label': 'Search visits', value: state.q, maxlength: '200',
  });
  qIn.addEventListener('input', () => { state.q = qIn.value; renderList(state, view, ctx); });
  const yearSel = h('select', { class: 'select v-year', 'aria-label': 'Show visits from' },
    h('option', { value: '' }, 'All years'));
  yearSel.addEventListener('change', () => { state.year = yearSel.value; renderList(state, view, ctx); });
  view.yearSel = yearSel;
  view.filters = h('div', { class: 'cluster v-filters' }, qIn, yearSel);
  view.toolbar = h('div', { class: 'cluster v-toolbar' }, view.addBtn, view.filters);
  root.appendChild(view.toolbar);

  view.detailPanel = h('section', { class: 'stack', hidden: '' });
  view.formPanel = h('section', { class: 'stack', hidden: '' });
  view.listPanel = h('section', { class: 'stack' });
  root.appendChild(view.listPanel);
  root.appendChild(view.detailPanel);
  root.appendChild(view.formPanel);

  target.appendChild(root);
  view.root = root;
  renderList(state, view, ctx);
  return view;
}

function renderSummary(state, view) {
  el.clear(view.summaryBox);
  for (const c of summaryChips(state.summary)) {
    const value = /^\d{4}-\d{2}-\d{2}$/.test(c.value) ? ui.fmtDate(c.value) : c.value;
    view.summaryBox.appendChild(ui.badge(`${c.label}: ${value}`, c.tone || undefined));
  }
}

function renderList(state, view, ctx) {
  el.clear(view.degradedBox);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));

  // year <select> options follow the data
  const years = state.years || [];
  const cur = state.year;
  el.clear(view.yearSel);
  view.yearSel.appendChild(h('option', { value: '' }, 'All years'));
  for (const y of years) {
    const o = h('option', { value: y }, y);
    if (y === cur) o.setAttribute('selected', '');
    view.yearSel.appendChild(o);
  }

  const showDetail = Boolean(state.detail) || Boolean(state.formMode);
  setHidden(view.toolbar, showDetail);
  setHidden(view.filters, !state.visits.length);
  setHidden(view.listPanel, showDetail);
  setHidden(view.detailPanel, !state.detail || Boolean(state.formMode));
  setHidden(view.formPanel, !state.formMode);
  if (state.formMode) { renderForm(state, view, ctx); return; }
  if (state.detail) { renderDetail(state, view, ctx); return; }

  el.clear(view.listPanel);
  const filtered = filterVisits(state.visits, { q: state.q, year: state.year });
  if (!filtered.length) {
    view.listPanel.appendChild(state.visits.length
      ? ui.emptyState('Nothing matches',
        'No visit fits that search or year. Clear them to see every visit.')
      : ui.emptyState('No visits yet',
        state.degraded ? 'Your visits could not be loaded just now.'
          : 'Add your first visit: the date, where you went and what '
            + 'happened. You can attach letters and set follow-ups to it.'));
    return;
  }
  for (const grp of groupByYear(filtered)) {
    const section = h('section', { class: 'stack' });
    section.appendChild(h('h2', { class: 'v-yearhead' },
      grp.year, ' ', h('span', { class: 'muted' }, `(${grp.visits.length})`)));
    for (const v of grp.visits) {
      section.appendChild(visitRow(state, view, ctx, v));
    }
    view.listPanel.appendChild(section);
  }
}

function visitRow(state, view, ctx, v) {
  const chips = rowChips(v).map((c) => ui.badge(c.text, c.tone || undefined));
  const row = h('div', {
    class: 'card v-row', tabindex: '0', role: 'button',
    'aria-label': visitAria(v),
  },
    h('div', { class: 'v-date' }, ui.fmtDate(v.visit_date)),
    h('div', { class: 'v-main stack' },
      h('strong', null, visitLabel(v)),
      v.provider ? h('span', { class: 'muted' }, v.provider) : null,
      v.reason ? h('span', null, v.reason) : null),
    chips.length ? h('div', { class: 'cluster' }, chips) : null,
  );
  const open = () => openDetail(state, ctx, view, v.id);
  row.addEventListener('click', open);
  row.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
  });
  return row;
}

/* --------------------------------------------------------------- detail */
function kv(label, value) {
  return h('div', { class: 'v-kv' },
    h('dt', { class: 'muted' }, label),
    h('dd', null, value));
}

function renderDetail(state, view, ctx) {
  el.clear(view.detailPanel);
  const { visit: v, followups, attachments } = state.detail;

  view.backBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, '← All visits');
  view.backBtn.addEventListener('click', () => {
    state.detail = null; renderList(state, view, ctx);
  });

  const editBtn = h('button', { class: 'btn', type: 'button' }, 'Edit');
  editBtn.addEventListener('click', () => startForm(state, view, ctx, 'edit'));
  const delBtn = h('button', { class: 'btn btn-danger', type: 'button' }, 'Delete visit');
  delBtn.addEventListener('click', () => deleteVisit(state, ctx, view, v));
  state.fupError = state.fupFor === v.id ? state.fupError : '';
  state.fupFor = v.id;

  const panel = h('div', { class: 'card stack' },
    h('div', { class: 'cluster' }, view.backBtn,
      h('h2', { class: 'grow' }, `${visitLabel(v)}, ${ui.fmtDate(v.visit_date)}`), editBtn, delBtn),
    h('dl', { class: 'v-kvs' },
      kv('Date', ui.fmtDate(v.visit_date)),
      kv('Clinic or hospital', v.facility || 'Not recorded'),
      kv('Who you saw', v.provider || 'Not recorded'),
      v.provider_contact_id
        ? kv('In your care team', contactLabel(v.provider_contact_id, state.people)) : null,
      kv('Reason for the visit', v.reason || 'Not recorded'),
    ),
    v.summary ? h('div', { class: 'panel stack' },
      h('h3', { class: 'v-sub' }, 'What happened'),
      h('p', { class: 'v-summary' }, v.summary)) : null,
  );
  view.detailPanel.appendChild(panel);

  // attachments
  const attList = h('div', { class: 'stack' });
  for (const a of attachments || []) {
    const dl = h('a', {
      class: 'btn btn-quiet', href: `/api/visit/visits/${v.id}/attachments/${a.id}/file`,
      download: a.name || 'attachment',
    }, `Download ${a.name || 'file'}${a.size != null ? ` (${fmtBytes(a.size)})` : ''}`);
    const rm = h('button', { class: 'btn btn-quiet', type: 'button',
      'aria-label': `Remove ${a.name || 'file'}` }, 'Remove');
    rm.addEventListener('click', async () => {
      const yes = await ui.confirmDialog({
        title: 'Remove this file?',
        body: `${a.name || 'This file'} will be deleted for good. The visit itself stays.`,
        confirmText: 'Remove', danger: true,
      });
      if (!yes) return;
      try {
        await call(ctx, `/api/visit/visits/${v.id}/attachments/${a.id}`, { method: 'DELETE' });
        ui.toast('File removed', 'pass');
        await reloadAfterChange(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    attList.appendChild(h('div', { class: 'cluster' },
      dl, a.missing ? ui.badge('File missing', 'hold') : null, rm));
  }
  if (!attachments || !attachments.length) {
    attList.appendChild(h('p', { class: 'muted' }, 'No files attached.'));
  }
  const fileIn = h('input', { class: 'input v-file-in', type: 'file', multiple: '',
    'aria-label': 'Files to attach' });
  const upBtn = h('button', { class: 'btn', type: 'button' }, 'Attach files');
  upBtn.addEventListener('click', async () => {
    const files = fileIn.files && fileIn.files.length
      ? Array.from(fileIn.files) : [];
    if (!files.length) { ui.toast('Choose one or more files first', 'hold'); return; }
    try {
      await ctx.upload(`/api/visit/visits/${v.id}/attachments`, files);
      ui.toast(files.length === 1 ? 'File attached' : `${files.length} files attached`, 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
  });
  view.detailPanel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'Files'),
    h('p', { class: 'muted' },
      'Letters, results or photos from this visit. Up to 20 files, stored encrypted.'),
    attList,
    h('div', { class: 'cluster v-filerow' }, fileIn, upBtn)));

  // follow-ups
  const fupList = h('div', { class: 'stack' });
  const now = today();
  for (const f of followups || []) {
    const st = dueStatus(f, now);
    const tone = st === 'overdue' ? 'hold' : st === 'done' ? 'pass' : '';
    const when = dueText(f, now);
    const cb = h('input', { type: 'checkbox', 'aria-label': `Mark done: ${f.text}` });
    if (f.done) cb.setAttribute('checked', '');
    cb.addEventListener('change', async () => {
      const next = !f.done; // authoritative from state (stub-safe)
      try {
        await call(ctx, `/api/visit/followups/${f.id}`,
          { method: 'PATCH', body: { done: next } });
        await reloadAfterChange(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    const rm = h('button', { class: 'btn btn-quiet', type: 'button',
      'aria-label': `Delete follow-up: ${f.text}` }, 'Delete');
    rm.addEventListener('click', async () => {
      try {
        await call(ctx, `/api/visit/followups/${f.id}`, { method: 'DELETE' });
        await reloadAfterChange(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    fupList.appendChild(h('div', { class: 'cluster v-fup' },
      cb,
      h('div', { class: 'stack grow' },
        h('span', { class: f.done ? 'muted' : '' }, f.text),
        h('span', { class: 'muted' }, `Due ${ui.fmtDate(f.due)}`)),
      when ? ui.badge(when, tone) : null, rm));
  }
  if (!followups || !followups.length) {
    fupList.appendChild(h('p', { class: 'muted' }, 'Nothing to follow up yet.'));
  }
  const fText = h('input', { class: 'input v-fup-text', type: 'text', id: 'v-fup-text',
    placeholder: 'e.g. Book a blood test', maxlength: '300' });
  const fDue = h('input', { class: 'input v-fup-due', type: 'date', id: 'v-fup-due' });
  const fErr = h('p', { class: 'form-error v-fup-err', role: 'alert' });
  const showFupErr = (text) => {
    state.fupError = text || '';
    fErr.textContent = state.fupError;
    setHidden(fErr, !state.fupError);
  };
  showFupErr(state.fupError);
  const fAdd = h('button', { class: 'btn', type: 'button' }, 'Add follow-up');
  fAdd.addEventListener('click', async () => {
    const v2 = validateFollowup(fText.value, fDue.value);
    if (!v2.ok) {
      showFupErr(Object.values(v2.errors)[0]);
      return;
    }
    showFupErr('');
    try {
      await call(ctx, `/api/visit/visits/${v.id}/followups`,
        { method: 'POST', body: v2.payload });
      ui.toast('Follow-up added. It also shows on your Timeline.', 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) { showFupErr(degradeMessage(err)); }
  });
  view.detailPanel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'Follow-ups'),
    h('p', { class: 'muted' },
      'Things to do after this visit, each with a date. Tick one off when it is done.'),
    fupList,
    h('div', { class: 'cluster v-fuprow' },
      h('div', { class: 'field v-fupfield-text' },
        h('label', { class: 'muted', for: 'v-fup-text' }, 'What needs to happen'), fText),
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: 'v-fup-due' }, 'Due by'), fDue),
      fAdd),
    fErr));
}

/* ----------------------------------------------------------------- form */
function startForm(state, view, ctx, mode) {
  state.formMode = mode;
  state.errors = {};
  state.formError = '';
  const v = mode === 'edit' && state.detail ? state.detail.visit : null;
  state.form = v ? {
    visit_date: v.visit_date || '', facility: v.facility || '',
    provider: v.provider || '', provider_contact_id: v.provider_contact_id || '',
    reason: v.reason || '', summary: v.summary || '',
  } : { visit_date: today(), facility: '', provider: '', provider_contact_id: '', reason: '', summary: '' };
  renderList(state, view, ctx);
}

function renderForm(state, view, ctx) {
  el.clear(view.formPanel);
  const editing = state.formMode === 'edit';
  const fields = [
    ['visit_date', 'Date of the visit', 'date', ''],
    ['facility', 'Clinic or hospital', 'text', 'e.g. Example Clinic'],
    ['provider', 'Who you saw', 'text', 'e.g. Dr. Example'],
    ['reason', 'Reason for the visit', 'text', 'e.g. Yearly check-up'],
  ];
  const inputs = {};
  const errLine = (key) => (state.errors[key]
    ? h('p', { class: 'form-error v-err', role: 'alert' }, state.errors[key]) : null);
  const box = h('div', { class: 'card stack' },
    h('h2', null, editing ? 'Edit visit' : 'Add a visit'),
    h('p', { class: 'muted' }, 'Only the date is needed. Fill in what you know; you can add the rest later.'));
  const grid = h('div', { class: 'stack' });
  for (const [key, label, type, hint] of fields) {
    const inp = h('input', { class: 'input', type, id: `v-f-${key}`,
      value: state.form[key] || '', placeholder: hint || null });
    inp.value = state.form[key] || '';
    inputs[key] = inp;
    inp.addEventListener('input', () => { state.form[key] = inp.value; });
    grid.appendChild(h('div', { class: 'field' },
      h('label', { class: 'muted', for: `v-f-${key}` }, label), inp, errLine(key)));
    if (key === 'provider') {
      const picker = contactField(state, inputs); // null: nobody to pick
      if (picker) grid.appendChild(picker);
    }
  }
  const ta = h('textarea', { class: 'textarea v-summary-in', rows: '6', id: 'v-f-summary',
    placeholder: 'What was discussed, any results, and what happens next' },
    state.form.summary || '');
  ta.value = state.form.summary || '';
  ta.addEventListener('input', () => { state.form.summary = ta.value; });
  grid.appendChild(h('div', { class: 'field' },
    h('label', { class: 'muted', for: 'v-f-summary' }, 'What happened'), ta, errLine('summary')));

  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', () => {
    state.formMode = null; state.errors = {}; state.formError = '';
    renderList(state, view, ctx);
  });
  const save = h('button', { class: 'btn btn-primary', type: 'button' },
    editing ? 'Save changes' : 'Save visit');
  save.addEventListener('click', async () => {
    const v = validateVisit(state.form);
    state.formError = '';
    if (!v.ok) { state.errors = v.errors; renderForm(state, view, ctx); return; }
    save.setAttribute('disabled', '');
    try {
      if (editing) {
        await call(ctx, `/api/visit/visits/${state.detail.visit.id}`,
          { method: 'PATCH', body: v.payload });
      } else {
        const d = await call(ctx, '/api/visit/visits', { method: 'POST', body: v.payload });
        state.detail = { visit: d.visit, followups: [], attachments: [] };
      }
      state.formMode = null; state.errors = {};
      ui.toast(editing ? 'Visit updated' : 'Visit saved', 'pass');
      await reloadAfterChange(state, ctx, view);
    } catch (err) {
      // the form stays open with everything typed; the reason sits above Save
      state.errors = {};
      state.formError = degradeMessage(err);
      renderForm(state, view, ctx);
    }
  });
  box.appendChild(grid);
  if (state.formError) {
    box.appendChild(h('p', { class: 'form-error v-formerr', role: 'alert' }, state.formError));
  }
  box.appendChild(h('div', { class: 'cluster' }, save, cancel));
  view.formPanel.appendChild(box);
}

/* "Link to someone in your care team": a picker by NAME. Choosing a person
 * fills in "Who you saw" and the clinic when those are still empty. Returns
 * null when there is nobody to pick and nothing already linked. */
function contactField(state, inputs) {
  const cur = state.form.provider_contact_id || '';
  if (!state.people.length && !cur) return null;
  const sel = h('select', { class: 'select v-contact', id: 'v-f-contact' },
    h('option', { value: '' }, 'Not linked'),
    ...state.people.map((p) => h('option', { value: p.id }, contactLabel(p.id, state.people))));
  if (cur && !state.people.some((p) => p.id === cur)) {
    sel.appendChild(h('option', { value: cur }, contactLabel(cur, state.people)));
  }
  sel.value = cur;
  sel.addEventListener('change', () => {
    state.form.provider_contact_id = sel.value;
    const person = state.people.find((p) => p.id === sel.value);
    if (!person) return;
    if (!state.form.provider) {
      state.form.provider = person.name;
      inputs.provider.value = person.name;
    }
    if (!state.form.facility && person.org) {
      state.form.facility = person.org;
      inputs.facility.value = person.org;
    }
  });
  return h('div', { class: 'field' },
    h('label', { class: 'muted', for: 'v-f-contact' }, 'Link to someone in your care team (optional)'),
    sel,
    state.errors.provider_contact_id
      ? h('p', { class: 'form-error v-err', role: 'alert' }, state.errors.provider_contact_id) : null);
}

async function deleteVisit(state, ctx, view, v) {
  const yes = await ui.confirmDialog({
    title: 'Delete this visit?',
    body: 'The visit, its follow-ups and its attached files are deleted for good. This cannot be undone.',
    confirmText: 'Delete visit', danger: true,
  });
  if (!yes) return;
  try {
    const d = await call(ctx, `/api/visit/visits/${v.id}`, { method: 'DELETE' });
    const n = Number(d && d.attachments_shredded) || 0;
    ui.toast(n ? `Visit deleted, with ${n} attached file${n === 1 ? '' : 's'}` : 'Visit deleted', 'pass');
    state.detail = null;
    await reloadAfterChange(state, ctx, view);
  } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
}
