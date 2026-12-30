/* BALM Care team page (CONTRACT §8 addendum E11) — the people involved in
 * the member's care and what the member allows each of them to see, over
 * /api/careteam: people grid, per-person sharing permissions, records packs
 * (prepare one, hand it over yourself, record that you did). The page
 * speaks in those words; "allow", "ledger", "scope" and lane ids stay in
 * the code.
 * Kit classes only (E10: V4 via v4.css+balm.css); page.css adds layout
 * scoped under .lane-careteam. Kit imported RELATIVE so node --test
 * resolves it (LOOK convention). */
import { h, el, ui } from '../../kit/balm.js';
import {
  ROLES, SCOPE_CLASSES, classLabel, daysLeftText, degradeMessage,
  filterPeople, allowsByPerson, localDay, packHint, packHolds, packIsEmpty, packStatusLabel,
  packTone, packsByAllow, roleLabel, scopeLabel, statusLabel, statusTone,
  summaryChips, today, validateDelivery, validateAllow, validatePerson,
  allowStatus,
} from './model.js';

const CSS_HREF = '/static/lanes/careteam/page.css';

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
    people: [],
    allows: [],
    packs: [],
    cases: null,        // the member's cases (null = not loaded / none)
    summary: null,
    q: '',
    role: '',
    personForm: null,   // null | {mode:'add'} | {mode:'edit', id}
    form: null,
    errors: {},
    allowFormFor: null, // person id whose allow form is open
    allowForm: null,
    extendFor: null,    // allow id whose extend row is open
    deliverFor: null,   // pack id whose deliver form is open
    deliverForm: { note: '', method: '' },
    degraded: null,
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await refresh(state, ctx, view);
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
async function refresh(state, ctx, view) {
  try {
    const [peopleD, allowsD, packsD, summaryD, casesD] = await Promise.all([
      call(ctx, '/api/careteam/people'),
      call(ctx, '/api/careteam/allows'),
      call(ctx, '/api/careteam/packs'),
      call(ctx, '/api/careteam/summary').catch(() => null),
      // cases are chosen and shown by title; the page works without them
      call(ctx, '/api/case/cases').catch(() => null),
    ]);
    state.people = peopleD.people || [];
    state.allows = allowsD.allows || [];
    state.packs = packsD.packs || [];
    state.summary = summaryD;
    state.cases = casesD && Array.isArray(casesD.cases) ? casesD.cases : null;
    state.degraded = null;
  } catch (err) {
    state.people = []; state.allows = []; state.packs = [];
    state.degraded = degradeMessage(err);
  }
  render(state, view, ctx);
}

async function afterChange(state, ctx, view, msg, tone) {
  if (msg) ui.toast(msg, tone || 'pass');
  await refresh(state, ctx, view);
}

const fmtDay = (d) => ui.fmtDate(d);

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-careteam stack' });

  root.appendChild(h('div', { class: 'page-head' }, h('h1', null, 'Care team')));
  root.appendChild(h('p', { class: 'muted ct-intro' },
    'The people involved in your care: doctors, a pharmacy, family. Add '
    + 'someone, then choose what you are willing to share with them and '
    + 'until when. BALM never sends anything itself: you hand records over, '
    + 'and this page keeps track of what you shared with whom.'));

  view.summaryBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.summaryBox);

  view.addBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Add person');
  view.addBtn.addEventListener('click', () => startPersonForm(state, view, ctx, 'add'));
  const qIn = h('input', {
    class: 'input ct-q', type: 'search', placeholder: 'Search people',
    'aria-label': 'Search people', value: state.q, maxlength: '200',
  });
  qIn.addEventListener('input', () => { state.q = qIn.value; renderGrid(state, view, ctx); });
  const roleSel = h('select', { class: 'select ct-role', 'aria-label': 'Show' },
    h('option', { value: '' }, 'Everyone'),
    ...ROLES.map((r) => h('option', { value: r }, roleLabel(r))));
  roleSel.addEventListener('change', () => { state.role = roleSel.value; renderGrid(state, view, ctx); });
  view.filters = h('div', { class: 'cluster ct-filters' }, qIn, roleSel);
  view.toolbar = h('div', { class: 'cluster ct-toolbar' }, view.addBtn, view.filters);
  root.appendChild(view.toolbar);

  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);

  view.formPanel = h('section', { class: 'stack', hidden: '' });
  view.gridPanel = h('section', { class: 'ct-grid stack' });
  root.appendChild(view.formPanel);
  root.appendChild(view.gridPanel);

  target.appendChild(root);
  view.root = root;
  render(state, view, ctx);
  return view;
}

function render(state, view, ctx) {
  renderSummary(state, view);
  el.clear(view.degradedBox);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));
  setHidden(view.formPanel, !state.personForm);
  // one way to add at a time; nothing to search until someone is listed
  setHidden(view.addBtn, Boolean(state.personForm));
  setHidden(view.filters, !state.people.length);
  if (state.personForm) renderPersonForm(state, view, ctx);
  else el.clear(view.formPanel); // a closed form leaves nothing behind
  renderGrid(state, view, ctx);
}

function renderSummary(state, view) {
  el.clear(view.summaryBox);
  for (const c of summaryChips(state.summary)) {
    view.summaryBox.appendChild(ui.badge(`${c.label}: ${c.value}`, c.tone || undefined));
  }
}

function renderGrid(state, view, ctx) {
  el.clear(view.gridPanel);
  const people = filterPeople(state.people, { q: state.q, role: state.role });
  if (!state.people.length) {
    view.gridPanel.appendChild(ui.emptyState(
      'No one here yet',
      state.degraded ? 'Your care team could not be loaded just now.'
        : 'Add the first person you might share records with, such as your '
          + 'doctor. They do not get a BALM account or any access by being '
          + 'listed here.'));
    return;
  }
  if (!people.length) {
    view.gridPanel.appendChild(ui.emptyState(
      'Nothing matches', 'No one fits that search or filter. Clear them to see everyone.'));
    return;
  }
  const gByP = allowsByPerson(state.allows);
  const pByG = packsByAllow(state.packs);
  for (const p of people) {
    view.gridPanel.appendChild(personCard(state, view, ctx, p,
      gByP.get(p.id) || [], pByG));
  }
}

/* ------------------------------------------------------------ person card */
function personCard(state, view, ctx, p, allows, pByG) {
  const card = h('article', { class: 'card stack ct-person' });
  card.appendChild(h('div', { class: 'cluster' },
    h('div', { class: 'stack grow' },
      h('strong', { class: 'ct-name' }, p.name),
      h('span', { class: 'muted' }, [roleLabel(p.role), p.org].filter(Boolean).join(', '))),
    p.n_active_allows > 0 ? ui.badge('Sharing allowed', 'pass') : ui.badge('Nothing shared', '')));

  if (p.notes) card.appendChild(h('p', { class: 'muted ct-notes' }, p.notes));

  const allowBtn = h('button', { class: 'btn', type: 'button' }, 'Allow sharing');
  allowBtn.addEventListener('click', () => startAllowForm(state, view, ctx, p.id));
  const editBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Edit');
  editBtn.addEventListener('click', () => startPersonForm(state, view, ctx, 'edit', p));
  const delBtn = h('button', {
    class: 'btn btn-danger', type: 'button',
    'aria-label': `Delete ${p.name}`,
  }, 'Delete');
  delBtn.addEventListener('click', () => deletePerson(state, ctx, view, p));
  card.appendChild(h('div', { class: 'cluster' }, allowBtn, editBtn, delBtn));

  if (state.allowFormFor === p.id) {
    card.appendChild(renderAllowForm(state, view, ctx, p));
  }

  const listBox = h('div', { class: 'stack' });
  if (!allows.length) {
    listBox.appendChild(h('p', { class: 'muted' },
      'You have not allowed any sharing with this person.'));
  } else {
    listBox.appendChild(h('h3', { class: 'ct-sub' }, 'What you allow them to see'));
    for (const g of allows) {
      listBox.appendChild(allowRow(state, view, ctx, p, g,
        pByG.get(g.id) || []));
    }
  }
  card.appendChild(listBox);
  return card;
}

function allowRow(state, view, ctx, p, g, packs) {
  const row = h('div', { class: 'panel stack ct-allow' });
  const status = g.status || allowStatus(g);
  row.appendChild(h('div', { class: 'cluster' },
    h('strong', null, scopeLabel(g.scope, state.cases)),
    ui.badge(statusLabel(status), statusTone(status))));
  row.appendChild(h('span', { class: 'muted' },
    `From ${fmtDay(g.allowed_on)} until ${fmtDay(g.expires_on)}`));
  row.appendChild(h('span', {
    class: status === 'expiring' ? '' : 'muted',
  }, daysLeftText(g, today(), fmtDay)));
  if (g.note) row.appendChild(h('p', { class: 'muted' }, g.note));

  const actions = h('div', { class: 'cluster' });
  if (status === 'active' || status === 'expiring') {
    const packBtn = h('button', {
      class: 'btn btn-primary', type: 'button',
      'aria-label': `Prepare a records pack for ${p.name}`,
    }, 'Prepare a records pack');
    packBtn.addEventListener('click', () => preparePack(state, ctx, view, g, p));
    actions.appendChild(packBtn);

    const revBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Withdraw');
    revBtn.addEventListener('click', () => revokeAllow(state, ctx, view, g, p));
    actions.appendChild(revBtn);
  }
  // a withdrawn permission cannot be brought back by moving its end date
  const extBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Change end date');
  setHidden(extBtn, status === 'revoked');
  extBtn.addEventListener('click', () => {
    state.extendFor = state.extendFor === g.id ? null : g.id;
    state.deliverFor = null;
    renderGrid(state, view, ctx);
  });
  actions.appendChild(extBtn);
  row.appendChild(actions);

  if (state.extendFor === g.id) row.appendChild(renderExtendForm(state, view, ctx, g));

  if (packs.length) {
    const packList = h('div', { class: 'stack' });
    packList.appendChild(h('h4', { class: 'ct-sub muted' }, 'Records packs'));
    for (const pack of packs) {
      packList.appendChild(packRow(state, view, ctx, pack,
        status === 'active' || status === 'expiring'));
    }
    row.appendChild(packList);
  }
  return row;
}

function packRow(state, view, ctx, pack, sharingAllowed = true) {
  const row = h('div', { class: 'ct-pack stack' });
  row.appendChild(h('div', { class: 'cluster' },
    h('span', null, `Prepared ${fmtDay(localDay(pack.created))}`),
    ui.badge(packStatusLabel(pack), packTone(pack))));
  // once sharing has ended or was withdrawn, a pack that was never handed
  // over must not be offered for download; a hand-over that already
  // happened can still be recorded
  const ended = !sharingAllowed && !pack.delivered_at;
  row.appendChild(h('span', { class: 'muted' }, ended
    ? 'Sharing has ended, so this pack should not be handed over now. If '
      + 'you gave it to them while sharing was allowed, you can still '
      + 'record that.'
    : packHint(pack)));
  const holds = packHolds(pack);
  if (holds) row.appendChild(h('span', { class: 'muted ct-holds' }, holds));
  if (pack.delivered_at) {
    row.appendChild(h('p', { class: 'ct-note' },
      `Handed over ${fmtDay(localDay(pack.delivered_at))}`
      + (pack.delivery_note ? `: ${pack.delivery_note}` : '')
      + (pack.delivered_by_method ? ` (${pack.delivered_by_method})` : '')));
  } else {
    const btn = h('button', {
      class: 'btn', type: 'button',
      'aria-label': 'Record that you handed this pack over',
    }, 'I have handed it over');
    btn.addEventListener('click', () => {
      state.deliverFor = state.deliverFor === pack.id ? null : pack.id;
      state.deliverForm = { note: '', method: '' };
      renderGrid(state, view, ctx);
    });
    const actions = [];
    if (pack.download_href && !ended && !packIsEmpty(pack)) {
      actions.push(h('a', {
        class: 'btn ct-download', href: pack.download_href,
        'aria-label': 'Download the records pack (the link works once)',
      }, 'Download the pack (works once)'));
    }
    actions.push(btn);
    row.appendChild(h('div', { class: 'cluster' }, ...actions));
    if (state.deliverFor === pack.id) {
      row.appendChild(renderDeliverForm(state, view, ctx, pack));
    }
  }
  return row;
}

/* ------------------------------------------------------------- inline forms */
function renderExtendForm(state, view, ctx, g) {
  const box = h('div', { class: 'cluster' });
  const inp = h('input', {
    class: 'input ct-extend-date', type: 'date',
    'aria-label': 'New end date', value: g.expires_on, min: g.expires_on,
  });
  inp.value = g.expires_on;
  const save = h('button', { class: 'btn', type: 'button' }, 'Save end date');
  save.addEventListener('click', async () => {
    try {
      await call(ctx, `/api/careteam/allows/${g.id}/extend`,
        { method: 'POST', body: { expires_on: inp.value } });
      state.extendFor = null;
      await afterChange(state, ctx, view, 'End date changed');
    } catch (err) {
      ui.toast(degradeMessage(err), 'fail');
    }
  });
  box.appendChild(inp);
  box.appendChild(save);
  return box;
}

function renderDeliverForm(state, view, ctx, pack) {
  const box = h('div', { class: 'stack' });
  box.appendChild(h('p', { class: 'muted' },
    'BALM did not send anything. Write down how and when you handed this ',
    'over, so you have a record of it.'));
  const note = h('input', {
    class: 'input ct-deliver-note', type: 'text',
    placeholder: 'e.g. Handed over at the appointment on Monday',
    'aria-label': 'How and when you handed it over', maxlength: '500',
  });
  note.addEventListener('input', () => { state.deliverForm.note = note.value; });
  const method = h('input', {
    class: 'input ct-deliver-method', type: 'text',
    placeholder: 'How (optional), e.g. email or in person',
    'aria-label': 'How it was handed over (optional)', maxlength: '64',
  });
  method.addEventListener('input', () => { state.deliverForm.method = method.value; });
  const save = h('button', { class: 'btn btn-primary', type: 'button' }, 'Save record');
  save.addEventListener('click', async () => {
    const v = validateDelivery(state.deliverForm.note, state.deliverForm.method);
    if (!v.ok) { ui.toast(v.errors.note || v.errors.method, 'hold'); return; }
    try {
      await call(ctx, `/api/careteam/packs/${pack.id}/deliver`,
        { method: 'POST', body: v.payload });
      state.deliverFor = null;
      await afterChange(state, ctx, view, 'Recorded as handed over');
    } catch (err) {
      ui.toast(degradeMessage(err), 'fail');
    }
  });
  box.appendChild(h('div', { class: 'cluster' }, note, method));
  box.appendChild(save);
  return box;
}

function startAllowForm(state, view, ctx, personId) {
  state.allowFormFor = state.allowFormFor === personId ? null : personId;
  state.allowForm = {
    scope_kind: 'class', scope_cls: 'imaging', scope_cases: '',
    allowed_on: '', expires_on: '', note: '',
  };
  state.errors = {};
  renderGrid(state, view, ctx);
}

function renderAllowForm(state, view, ctx, p) {
  const f = state.allowForm;
  const box = h('div', { class: 'panel stack' },
    h('h3', { class: 'ct-sub' }, `What may you share with ${p.name}?`),
    h('p', { class: 'muted' },
      'This records your decision. Nothing is sent: you hand records over '
      + 'yourself, and only while this is in force.'));

  const kindSel = h('select', { class: 'select ct-scope-kind', id: 'ct-scope-kind' },
    h('option', { value: 'class' }, 'Everything on one card'),
    h('option', { value: 'all' }, 'Everything in BALM'),
    h('option', { value: 'cases' }, 'Only certain cases'));
  kindSel.value = f.scope_kind;
  kindSel.addEventListener('change', () => {
    f.scope_kind = kindSel.value;
    renderGrid(state, view, ctx);
  });
  box.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-scope-kind' }, 'What may be shared'), kindSel));

  const scopeBox = h('div', { class: 'field' });
  if (f.scope_kind === 'class') {
    const clsSel = h('select', { class: 'select ct-scope-cls', id: 'ct-scope-cls' },
      ...SCOPE_CLASSES.map((c) => h('option', { value: c }, classLabel(c))));
    clsSel.value = f.scope_cls;
    clsSel.addEventListener('change', () => { f.scope_cls = clsSel.value; });
    scopeBox.appendChild(h('label', { for: 'ct-scope-cls' }, 'Which card'));
    scopeBox.appendChild(clsSel);
  } else if (f.scope_kind === 'cases') {
    // cases are ticked by title; the ids travel in f.scope_cases unseen
    const chosen = new Set(String(f.scope_cases || '').split(/[\s,]+/).filter(Boolean));
    const cases = state.cases || [];
    scopeBox.appendChild(h('span', { id: 'ct-cases-label' }, 'Which cases'));
    if (!cases.length) {
      scopeBox.appendChild(h('p', { class: 'muted ct-nocases' },
        'You have no cases yet. Start one on the Cases card, then come back to share it.'));
    } else {
      const list = h('div', { class: 'stack ct-caselist', role: 'group', 'aria-labelledby': 'ct-cases-label' });
      for (const c of cases) {
        const cb = h('input', { type: 'checkbox', class: 'ct-case', value: c.id });
        cb.checked = chosen.has(c.id);
        cb.addEventListener('change', () => {
          if (cb.checked) chosen.add(c.id); else chosen.delete(c.id);
          f.scope_cases = [...chosen].join(' ');
        });
        list.appendChild(h('label', { class: 'cluster ct-caserow' }, cb,
          h('span', null, c.title || 'Untitled case')));
      }
      scopeBox.appendChild(list);
    }
    if (state.errors.scope) {
      scopeBox.appendChild(h('p', { class: 'form-error', role: 'alert' }, state.errors.scope));
    }
  } else {
    scopeBox.appendChild(h('p', { class: 'muted' },
      'Everything: every card and every case, including what you add later.'));
  }
  box.appendChild(scopeBox);

  const grid = h('div', { class: 'cluster' });
  const gOn = h('input', {
    class: 'input ct-allowed-on', type: 'date', id: 'ct-allowed-on',
    value: f.allowed_on,
  });
  gOn.value = f.allowed_on;
  gOn.addEventListener('input', () => { f.allowed_on = gOn.value; });
  const exp = h('input', {
    class: 'input ct-expires-on', type: 'date', id: 'ct-expires-on',
    value: f.expires_on,
  });
  exp.value = f.expires_on;
  exp.addEventListener('input', () => { f.expires_on = exp.value; });
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-allowed-on' }, 'From'), gOn,
    h('p', { class: 'help' }, 'Leave empty to start today.')));
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-expires-on' }, 'Until'), exp,
    state.errors.expires_on
      ? h('p', { class: 'form-error', role: 'alert' }, state.errors.expires_on) : null));
  box.appendChild(grid);

  const note = h('input', {
    class: 'input ct-allow-note', type: 'text',
    placeholder: 'e.g. For the second opinion in March', id: 'ct-allow-note',
    maxlength: '500', value: f.note,
  });
  note.value = f.note;
  note.addEventListener('input', () => { f.note = note.value; });
  box.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-allow-note' }, 'Why (optional)'), note));

  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', () => {
    state.allowFormFor = null; state.errors = {};
    renderGrid(state, view, ctx);
  });
  const save = h('button', { class: 'btn btn-primary', type: 'button' }, 'Save');
  save.addEventListener('click', async () => {
    const v = validateAllow(f);
    if (!v.ok) {
      // each problem shows next to its box; one that has no box of its own
      // (which card) is said under the buttons
      state.errors = v.errors;
      renderGrid(state, view, ctx);
      return;
    }
    try {
      await call(ctx, `/api/careteam/people/${p.id}/allows`,
        { method: 'POST', body: v.payload });
      state.allowFormFor = null; state.errors = {};
      await afterChange(state, ctx, view, `Saved. Sharing with ${p.name} is now allowed.`);
    } catch (err) {
      state.errors = { form: degradeMessage(err) };
      renderGrid(state, view, ctx);
    }
  });
  const loose = state.errors.form
    || (f.scope_kind !== 'cases' && state.errors.scope) || state.errors.allowed_on
    || state.errors.note;
  if (loose) box.appendChild(h('p', { class: 'form-error ct-allowerr', role: 'alert' }, loose));
  box.appendChild(h('div', { class: 'cluster' }, save, cancel));
  return box;
}

/* ------------------------------------------------------------ person form */
function startPersonForm(state, view, ctx, mode, person = null) {
  state.personForm = mode === 'edit'
    ? { mode: 'edit', id: person.id } : { mode: 'add' };
  state.errors = {};
  state.form = person ? {
    name: person.name || '', role: person.role || 'physician',
    org: person.org || '', notes: person.notes || '',
  } : { name: '', role: 'physician', org: '', notes: '' };
  render(state, view, ctx);
}

function renderPersonForm(state, view, ctx) {
  el.clear(view.formPanel);
  const editing = state.personForm.mode === 'edit';
  const box = h('div', { class: 'card stack' },
    h('h2', null, editing ? 'Edit person' : 'Add a person'));

  const fields = [
    ['name', 'Name', 'text', 'e.g. Dr. Example'],
    ['org', 'Clinic, pharmacy or organisation (optional)', 'text', 'e.g. Example Clinic'],
  ];
  const grid = h('div', { class: 'stack' });
  const inputs = {};
  for (const [key, label, type, hint] of fields) {
    const inp = h('input', {
      class: `input ct-${key}`, type, id: `ct-f-${key}`,
      value: state.form[key] || '', placeholder: hint || '',
    });
    inp.value = state.form[key] || '';
    inputs[key] = inp;
    inp.addEventListener('input', () => { state.form[key] = inp.value; });
    grid.appendChild(h('div', { class: 'field' },
      h('label', { for: `ct-f-${key}` }, label), inp,
      state.errors[key] ? h('p', { class: 'form-error', role: 'alert' }, state.errors[key]) : null));
  }
  const roleSel = h('select', { class: 'select ct-role-input', id: 'ct-f-role' },
    ...ROLES.map((r) => h('option', { value: r }, roleLabel(r))));
  roleSel.value = state.form.role;
  roleSel.addEventListener('change', () => { state.form.role = roleSel.value; });
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-f-role' }, 'Who they are to you'), roleSel,
    state.errors.role ? h('p', { class: 'form-error', role: 'alert' }, state.errors.role) : null));
  const ta = h('textarea', {
    class: 'textarea ct-notes', rows: '3', id: 'ct-f-notes',
    placeholder: 'Phone, email or anything that helps you reach them',
  }, state.form.notes || '');
  ta.value = state.form.notes || '';
  ta.addEventListener('input', () => { state.form.notes = ta.value; });
  grid.appendChild(h('div', { class: 'field' },
    h('label', { for: 'ct-f-notes' }, 'How to reach them (optional)'), ta,
    state.errors.notes ? h('p', { class: 'form-error', role: 'alert' }, state.errors.notes) : null));

  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', () => {
    state.personForm = null; state.errors = {};
    render(state, view, ctx);
  });
  const save = h('button', { class: 'btn btn-primary', type: 'button' },
    editing ? 'Save changes' : 'Save person');
  save.addEventListener('click', async () => {
    const v = validatePerson(state.form);
    if (!v.ok) {
      state.errors = v.errors;
      renderPersonForm(state, view, ctx);
      return;
    }
    try {
      if (editing) {
        await call(ctx, `/api/careteam/people/${state.personForm.id}`,
          { method: 'PATCH', body: v.payload });
      } else {
        await call(ctx, '/api/careteam/people', { method: 'POST', body: v.payload });
      }
      state.personForm = null; state.errors = {};
      await afterChange(state, ctx, view, editing ? 'Changes saved' : 'Person added');
    } catch (err) {
      // the form stays open with everything typed; the reason sits above Save
      state.errors = { form: degradeMessage(err) };
      renderPersonForm(state, view, ctx);
    }
  });

  box.appendChild(grid);
  if (state.errors.form) {
    box.appendChild(h('p', { class: 'form-error ct-formerr', role: 'alert' }, state.errors.form));
  }
  box.appendChild(h('div', { class: 'cluster' }, save, cancel));
  view.formPanel.appendChild(box);
}

/* ------------------------------------------------------------- actions */
async function deletePerson(state, ctx, view, p) {
  // Deleting is never refused. Someone you shared with goes together with
  // what you allowed them to see and the packs prepared for them; what was
  // already handed over is out of BALM's reach, and the dialog says so.
  const shared = p.n_allows > 0;
  const yes = await ui.confirmDialog({
    title: `Delete ${p.name}?`,
    body: shared
      ? `${p.name} is removed from your care team, together with everything `
        + 'you allowed them to see and the packs prepared for them. Anything '
        + 'you already handed over stays with them and cannot be taken back. '
        + 'This cannot be undone.'
      : 'They are removed from your care team. You never shared anything '
        + 'with them through BALM, so nothing else changes.',
    confirmText: 'Delete person',
    danger: true,
  });
  if (!yes) return;
  try {
    await call(ctx, `/api/careteam/people/${p.id}`, { method: 'DELETE' });
    await afterChange(state, ctx, view, 'Person deleted');
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
    await refresh(state, ctx, view);
  }
}

async function revokeAllow(state, ctx, view, g, p) {
  const yes = await ui.confirmDialog({
    title: 'Withdraw this permission?',
    body: `You will no longer be sharing “${scopeLabel(g.scope, state.cases)}” with ${p.name}. `
      + 'What you already handed over stays with them, and the history stays on this page.',
    confirmText: 'Withdraw',
    danger: true,
  });
  if (!yes) return;
  try {
    await call(ctx, `/api/careteam/allows/${g.id}/revoke`, { method: 'POST' });
    await afterChange(state, ctx, view, 'Permission withdrawn');
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}

async function preparePack(state, ctx, view, g, p) {
  try {
    const d = await call(ctx, `/api/careteam/allows/${g.id}/packs`,
      { method: 'POST', body: {} });
    // the server's own hint is written for engineers; say it plainly here
    const msg = d.proof_lane
      ? 'The pack is being put together.'
      : d.empty
        ? 'Nothing to put in a pack: there is no stored file on that card (only stored files go in a pack, not results or notes you typed in). It is on your list, so hand them over yourself and record it here.'
        : 'Added to your list. BALM cannot put this pack together automatically yet, so hand the records over yourself and record it here.';
    await afterChange(state, ctx, view, msg, d.proof_lane ? 'pass' : 'hold');
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}
