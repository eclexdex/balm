/* BALM Advocacy page — records requests and letters over /api/advocacy.
 * What is missing (rules over the other cards; no AI), a letter to ask for it
 * under the HIPAA right of access, tracking from Missing to Requested to
 * Received with the 30-day clock, a second request, a complaint draft, and a
 * request to correct the record. One thing is on screen at a time: the
 * overview, one request, or the correction form. Kit-only classes (E10: V4
 * via v4.css + balm.css); page.css adds layout scoped under .lane-advocacy.
 * Kit imported RELATIVE so node --test resolves it. */
import { h, el, ui } from '../../kit/balm.js';
import {
  DELIVERY, INTRO, LAW_NOTE, LETTER_LABELS, LINK_CARD_LABELS, MISSING_NOTE, NOT_ADVICE,
  SENDER_FIELDS, SENT_HOW, canRequest, clockBasis, clockText, degradeMessage, fileUrl,
  gapStatusLabel, gapTone, groupGaps, groupTitle, isAmendment, knownAddress, letterChoices,
  letterHint, openPrompts, requestPayload, requestStatusLabel, requestTone, senderPayload,
  sourceProblems, startHere, summaryChips, today, validateAmendment, validateHolder,
  validateManualGap, validateNote, validateSent,
} from './model.js';

const CSS_HREF = '/static/lanes/advocacy/page.css';
const HISTORY_SHORT = 8;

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
let serial = 0;

function initialState() {
  return {
    ov: null,
    degraded: null,
    view: 'home',          // home | request | amend
    req: null,             // the open request, with letters and history
    checked: new Set(),    // gap keys ticked on the overview
    startFor: null,        // holder group whose "start a request" form is open
    startForm: { name: '', address: '' },
    gapForm: null,
    amendForm: null,
    errors: {},
    error: '',             // why the open form was refused, in plain words
    sender: null,          // your details as typed this session
    remember: false,
    panel: null,           // the one inline form open on a request
    panelForm: {},
    letter: null,          // the letter open in the editor
    letterText: '',
    linkable: null,
    history: null,         // the card's own log, once asked for
    allHistory: false,
    noteForm: null,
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
  if (typeof document !== 'undefined' && document.body && document.body.classList) {
    document.body.classList.remove('adv-printing');
  }
}

async function call(ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

const fmt = (iso) => ui.fmtDate(iso);
const uid = (name) => `adv-${name}-${++serial}`;

/* ------------------------------------------------------------------ data */
async function refresh(state, ctx, view) {
  try {
    state.ov = await call(ctx, '/api/advocacy/overview');
    state.degraded = null;
    if (!state.sender) {
      state.sender = senderPayload(state.ov.profile || {});
      state.remember = Boolean(state.ov.profile && state.ov.profile.saved);
    }
  } catch (err) {
    state.ov = null;
    state.degraded = degradeMessage(err);
  }
  if (state.req) {
    try {
      state.req = (await call(ctx, `/api/advocacy/requests/${state.req.id}`)).request;
    } catch {
      state.req = null;
      state.view = 'home';
    }
  }
  if (state.history) {
    try {
      state.history = (await call(ctx, '/api/advocacy/history')).entries || [];
    } catch { state.history = null; }
  }
  if (alive) render(state, view, ctx);
}

/** Run one change, then show what the server now says. A refusal stays next
 * to the form that caused it, with everything typed still there. */
async function act(state, ctx, view, fn, done) {
  state.error = '';
  try {
    const out = await fn();
    if (done) done(out);
    await refresh(state, ctx, view);
    return true;
  } catch (err) {
    state.error = degradeMessage(err);
    render(state, view, ctx);
    return false;
  }
}

async function openRequest(state, ctx, view, id) {
  try {
    state.req = (await call(ctx, `/api/advocacy/requests/${id}`)).request;
    state.view = 'request';
    state.panel = null;
    state.letter = null;
    state.noteForm = null;      // a note typed on another request stays there
    state.error = '';
    render(state, view, ctx);
    if (view.backBtn && typeof view.backBtn.focus === 'function') view.backBtn.focus();
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}

/** Open the "write a letter" form on the open request, filled from it. */
function openWrite(state, kind) {
  const r = state.req;
  state.panel = `write:${kind}`;
  state.panelForm = { delivery: r.delivery, holder_name: r.holder.name,
    holder_address: r.holder.address || '', disagree: '' };
  state.errors = {};
  state.error = '';
}

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-advocacy stack' });
  root.appendChild(h('div', { class: 'page-head' }, h('h1', null, 'Advocacy')));
  root.appendChild(h('p', { class: 'muted adv-intro' }, INTRO));
  view.start = h('p', { class: 'adv-start', role: 'status' });
  root.appendChild(view.start);
  root.appendChild(h('p', { class: 'muted adv-law' }, `${LAW_NOTE} ${NOT_ADVICE}`));
  view.summaryBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.summaryBox);
  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);
  view.body = h('div', { class: 'stack adv-body' });
  root.appendChild(view.body);
  view.printout = h('pre', { class: 'adv-printout', 'aria-hidden': 'true' });
  root.appendChild(view.printout);
  target.appendChild(root);
  view.root = root;
  render(state, view, ctx);
  return view;
}

function render(state, view, ctx) {
  el.clear(view.degradedBox);
  el.clear(view.summaryBox);
  el.clear(view.body);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));
  const ov = state.ov;
  view.start.textContent = ov ? startHere(ov) : '';
  if (!ov) {
    if (!state.degraded) view.body.appendChild(h('p', { class: 'muted' }, 'Loading…'));
    return;
  }
  for (const c of summaryChips(ov.summary)) {
    view.summaryBox.appendChild(ui.badge(`${c.label}: ${c.value}`, c.tone || undefined));
  }
  const bad = sourceProblems(ov.sources);
  if (bad.length) {
    view.degradedBox.appendChild(ui.degraded(
      `Could not read ${bad.join(', ')} just now, so the list of what is missing may be short. Reload to try again.`));
  }
  if (state.view === 'request' && state.req) renderRequest(state, view, ctx);
  else if (state.view === 'amend') renderAmendForm(state, view, ctx);
  else renderHome(state, view, ctx);
}

function field(label, input, { error, hint } = {}) {
  const id = input.getAttribute('id') || uid('f');
  input.setAttribute('id', id);
  return h('div', { class: 'field' },
    h('label', { class: 'muted', for: id }, label),
    input,
    hint ? h('p', { class: 'help' }, hint) : null,
    error ? h('p', { class: 'form-error adv-err', role: 'alert' }, error) : null);
}

function textInput(obj, key, { type = 'text', placeholder = '', maxlength } = {}) {
  const inp = h('input', { class: 'input', type, placeholder: placeholder || null,
    maxlength: maxlength ? String(maxlength) : null, value: obj[key] || '' });
  inp.value = obj[key] || '';
  inp.addEventListener('input', () => { obj[key] = inp.value; });
  inp.addEventListener('change', () => { obj[key] = inp.value; });
  return inp;
}

function textArea(obj, key, { rows = 3, placeholder = '', cls = '' } = {}) {
  const ta = h('textarea', { class: `textarea ${cls}`.trim(), rows: String(rows),
    placeholder: placeholder || null }, obj[key] || '');
  ta.value = obj[key] || '';
  ta.addEventListener('input', () => { obj[key] = ta.value; });
  return ta;
}

function selectInput(obj, key, options) {
  const sel = h('select', { class: 'select' },
    options.map(([value, label]) => {
      const o = h('option', { value }, label);
      if (value === (obj[key] || '')) o.setAttribute('selected', '');
      return o;
    }));
  sel.value = obj[key] || (options[0] ? options[0][0] : '');
  sel.addEventListener('change', () => { obj[key] = sel.value; });
  return sel;
}

function button(label, cls, onClick, attrs) {
  const b = h('button', Object.assign({ class: `btn ${cls || ''}`.trim(), type: 'button' }, attrs || {}), label);
  b.addEventListener('click', onClick);
  return b;
}

function errorLine(state) {
  return state.error ? h('p', { class: 'form-error adv-formerr', role: 'alert' }, state.error) : null;
}

/* ------------------------------------------------------------- overview */
function renderHome(state, view, ctx) {
  const ov = state.ov;
  if (ov.requests && ov.requests.length) view.body.appendChild(requestsSection(state, view, ctx));
  view.body.appendChild(gapsSection(state, view, ctx));
  view.body.appendChild(recordSection(state, view, ctx));
  const held = heldSection(state, view, ctx);
  if (held) view.body.appendChild(held);
  view.body.appendChild(historySection(state, view, ctx));
}

function requestRow(state, view, ctx, r) {
  const what = isAmendment(r) ? 'Correction request' : `${r.n_items} record${r.n_items === 1 ? '' : 's'}`;
  const row = h('div', { class: 'card adv-req', tabindex: '0', role: 'button',
    'aria-label': `Open the request to ${r.holder.name}: ${requestStatusLabel(r)}` },
    h('div', { class: 'adv-req-main stack' },
      h('strong', null, r.holder.name || 'Holder not named'),
      h('span', { class: 'muted' }, what),
      h('span', { class: r.overdue ? 'adv-overdue' : '' }, clockText(r, fmt))),
    h('div', { class: 'cluster' },
      ui.badge(r.overdue ? 'Overdue' : requestStatusLabel(r), requestTone(r))));
  const open = () => openRequest(state, ctx, view, r.id);
  row.addEventListener('click', open);
  row.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
  });
  return row;
}

function requestsSection(state, view, ctx) {
  const sec = h('section', { class: 'stack', 'aria-label': 'Your requests' }, h('h2', null, 'Your requests'));
  const open = state.ov.requests.filter((r) => r.status !== 'received' && r.status !== 'refused');
  const closed = state.ov.requests.filter((r) => r.status === 'received' || r.status === 'refused');
  open.sort((a, b) => Number(b.overdue) - Number(a.overdue) || String(a.due_on || '9').localeCompare(String(b.due_on || '9')));
  for (const r of open) sec.appendChild(requestRow(state, view, ctx, r));
  if (closed.length) {
    const more = h('details', { class: 'adv-closed' },
      h('summary', null, `Finished (${closed.length})`));
    const box = h('div', { class: 'stack' });
    for (const r of closed) box.appendChild(requestRow(state, view, ctx, r));
    more.appendChild(box);
    sec.appendChild(more);
  }
  return sec;
}

function gapRow(state, view, ctx, g) {
  const id = uid('gap');
  const pick = canRequest(g);
  const cb = h('input', { type: 'checkbox', id, 'aria-label': `Ask for: ${g.what}` });
  if (state.checked.has(g.key)) cb.setAttribute('checked', '');
  if (!pick) cb.setAttribute('disabled', '');
  cb.addEventListener('change', () => {
    if (state.checked.has(g.key)) state.checked.delete(g.key); else state.checked.add(g.key);
  });
  const acts = [];
  if (g.request_id) {
    acts.push(button('Open the request', 'btn-quiet', () => openRequest(state, ctx, view, g.request_id)));
  } else {
    acts.push(button('I already have this', 'btn-quiet', () => act(state, ctx, view,
      () => call(ctx, '/api/advocacy/gaps/dismiss', { method: 'POST', body: { key: g.key } }),
      () => { state.checked.delete(g.key); ui.toast('Taken off the list. You can put it back below.', 'pass'); }),
    { 'aria-label': `I already have this: ${g.what}` }));
    if (g.origin === 'manual' && g.item_id) {
      acts.push(button('Remove', 'btn-quiet', () => act(state, ctx, view,
        () => call(ctx, `/api/advocacy/gaps/${g.item_id}`, { method: 'DELETE' }),
        () => ui.toast('Removed', 'pass')), { 'aria-label': `Remove: ${g.what}` }));
    }
  }
  return h('div', { class: 'adv-gap' },
    cb,
    h('div', { class: 'adv-gap-main stack' },
      h('label', { for: id, class: 'adv-gap-what' }, g.what),
      h('span', { class: 'muted' }, g.date ? fmt(g.date) : 'No date'),
      g.why ? h('span', { class: 'muted adv-why' }, g.why) : null,
      g.note ? h('span', { class: 'adv-why' }, g.note) : null),
    h('div', { class: 'cluster adv-gap-side' }, ui.badge(gapStatusLabel(g), gapTone(g)), acts));
}

function startForm(state, view, ctx, group) {
  const v = state.startForm;
  const go = button('Start the request', 'btn-primary', async () => {
    const hv = validateHolder(v);
    if (!hv.ok) { state.errors = hv.errors; render(state, view, ctx); return; }
    state.errors = {};
    let made = null;
    const ok = await act(state, ctx, view,
      () => call(ctx, '/api/advocacy/requests', { method: 'POST', body: requestPayload(group, state.checked, hv.payload) }),
      (d) => { made = d.request; state.startFor = null; state.checked = new Set(); });
    if (ok && made) {
      await openRequest(state, ctx, view, made.id);
      if (state.req) { openWrite(state, 'request'); render(state, view, ctx); }
    }
  });
  const cancel = button('Cancel', 'btn-quiet', () => {
    state.startFor = null; state.errors = {}; state.error = ''; render(state, view, ctx);
  });
  return h('div', { class: 'panel stack adv-startform' },
    h('h4', { class: 'adv-sub' }, 'Who should the letter go to?'),
    field('Clinic, hospital or office that holds these records',
      textInput(v, 'name', { maxlength: 200 }), { error: state.errors.name }),
    field('Address of its medical records office',
      textArea(v, 'address', { rows: 3, placeholder: 'Leave empty if you do not have it yet. BALM never looks up or guesses an address.' }),
      { error: state.errors.address }),
    errorLine(state),
    h('div', { class: 'cluster' }, go, cancel));
}

function gapsSection(state, view, ctx) {
  const ov = state.ov;
  const sec = h('section', { class: 'stack', 'aria-label': 'What is missing' },
    h('h2', null, 'What is missing'),
    h('p', { class: 'muted adv-lede' },
      'Records you would expect to hold and do not, worked out from your visits, scans, lab results, '
      + 'documents, medications and care team. Tick what you want, then write one letter per holder.'));
  const groups = groupGaps(ov);
  if (!groups.length) {
    sec.appendChild(ui.emptyState('Nothing looks missing',
      'BALM found no gaps in what you have added so far. If you know of a record that is missing, add it yourself.'));
  }
  for (const group of groups) {
    const card = h('div', { class: 'card stack adv-group' },
      h('div', { class: 'cluster adv-group-head' },
        h('h3', { class: 'grow' }, groupTitle(group)),
        h('span', { class: 'muted' }, `${group.gaps.length} record${group.gaps.length === 1 ? '' : 's'}`)));
    if (!group.holder) {
      card.appendChild(h('p', { class: 'muted' },
        'BALM could not tell who holds these. You name the holder when you start the request.'));
    }
    for (const g of group.gaps) card.appendChild(gapRow(state, view, ctx, g));
    if (group.gaps.some(canRequest)) {
      if (state.startFor === group.holderKey) {
        card.appendChild(startForm(state, view, ctx, group));
      } else {
        card.appendChild(h('div', { class: 'cluster' },
          button('Write the request letter', 'btn-primary', () => {
            state.startFor = group.holderKey;
            state.startForm = { name: group.holder, address: knownAddress(ov.holders, group.holder) };
            state.errors = {}; state.error = '';
            render(state, view, ctx);
          }, { 'aria-label': `Write the request letter to ${groupTitle(group)}` })));
      }
    }
    sec.appendChild(card);
  }
  sec.appendChild(h('p', { class: 'muted adv-note' }, ov.note || MISSING_NOTE));
  sec.appendChild(state.gapForm ? gapForm(state, view, ctx)
    : h('div', { class: 'cluster' }, button('Add something that is missing', '', () => {
      state.gapForm = { what: '', holder: '', date: '', note: '' };
      state.errors = {}; state.error = '';
      render(state, view, ctx);
    })));
  return sec;
}

function gapForm(state, view, ctx) {
  const f = state.gapForm;
  const save = button('Add to the list', 'btn-primary', async () => {
    const v = validateManualGap(f);
    if (!v.ok) { state.errors = v.errors; render(state, view, ctx); return; }
    state.errors = {};
    await act(state, ctx, view,
      () => call(ctx, '/api/advocacy/gaps', { method: 'POST', body: v.payload }),
      () => { state.gapForm = null; ui.toast('Added to the list', 'pass'); });
  });
  const cancel = button('Cancel', 'btn-quiet', () => {
    state.gapForm = null; state.errors = {}; state.error = ''; render(state, view, ctx);
  });
  return h('div', { class: 'card stack adv-gapform' },
    h('h3', null, 'Add something that is missing'),
    h('p', { class: 'muted' }, 'For a record you know exists, such as “the emergency room told me they did an ultrasound”.'),
    field('What is missing', textInput(f, 'what', { maxlength: 300, placeholder: 'e.g. Ultrasound pictures and report' }),
      { error: state.errors.what }),
    field('Who holds it', textInput(f, 'holder', { maxlength: 200, placeholder: 'e.g. Example General Hospital' }),
      { error: state.errors.holder, hint: 'Leave empty if you are not sure yet.' }),
    field('Date, if you know it', textInput(f, 'date', { type: 'date' }), { error: state.errors.date }),
    field('Note for yourself', textArea(f, 'note', { rows: 2 }), { error: state.errors.note }),
    errorLine(state),
    h('div', { class: 'cluster' }, save, cancel));
}

function recordSection(state, view, ctx) {
  return h('section', { class: 'stack', 'aria-label': 'Put it on the record' },
    h('h2', null, 'Put it on the record'),
    h('div', { class: 'card stack' },
      h('p', null, 'If something in your chart is wrong or incomplete, you can ask in writing for it to be corrected, '
        + 'or for your own statement to be added. They have 60 days to answer. If they say no, you may file a '
        + 'statement of disagreement, and they must attach it to the record.'),
      h('div', { class: 'cluster' },
        button('Ask for a correction', '', () => openAmend(state, view, ctx, 'correction')),
        button('Add my statement to the record', '', () => openAmend(state, view, ctx, 'statement')))));
}

function openAmend(state, view, ctx, mode) {
  state.view = 'amend';
  state.amendForm = { mode, holder_name: '', holder_address: '', record: '', record_date: '',
    current: '', proposed: '', reason: '', tell: '' };
  state.errors = {}; state.error = '';
  render(state, view, ctx);
}

function heldSection(state, view, ctx) {
  const ov = state.ov;
  const held = ov.dismissed || [];
  const got = ov.received || [];
  if (!held.length && !got.length) return null;
  const sec = h('section', { class: 'stack', 'aria-label': 'Already held or received' });
  if (got.length) {
    const d = h('details', null, h('summary', null, `Received (${got.length})`));
    const box = h('div', { class: 'stack' });
    for (const g of got) {
      box.appendChild(h('div', { class: 'adv-gap adv-gap-plain' },
        h('div', { class: 'adv-gap-main stack' },
          h('span', null, g.what),
          h('span', { class: 'muted' }, `${g.holder || 'Holder not named'}${g.received_on ? `, received ${fmt(g.received_on)}` : ''}`),
          g.link ? linkTo(g.link) : null,
          goneNote(g)),
        heldControl(state, view, ctx, g)));
    }
    d.appendChild(box);
    sec.appendChild(d);
  }
  if (held.length) {
    const d = h('details', null, h('summary', null, `Marked as already held (${held.length})`));
    const box = h('div', { class: 'stack' });
    for (const g of held) {
      box.appendChild(h('div', { class: 'adv-gap adv-gap-plain' },
        h('div', { class: 'adv-gap-main stack' },
          h('span', null, g.what),
          h('span', { class: 'muted' }, `${g.holder || 'Holder not named'}${g.date ? `, ${fmt(g.date)}` : ''}`),
          goneNote(g)),
        heldControl(state, view, ctx, g)));
    }
    d.appendChild(box);
    sec.appendChild(d);
  }
  return sec;
}

function goneNote(g) {
  return g.gone ? h('span', { class: 'muted adv-why' }, 'BALM no longer finds this missing.') : null;
}

/** A record off the list (held, or received on no request): put it back on the
 * list while BALM still finds it missing (or it was added by hand), else remove
 * it. A received record still on a request is changed on that request. */
function heldControl(state, view, ctx, g) {
  if (g.request_id) return null;
  if (g.gone && g.item_id) {
    return button('Remove', 'btn-quiet', () => act(state, ctx, view,
      () => call(ctx, `/api/advocacy/gaps/${g.item_id}`, { method: 'DELETE' }),
      () => ui.toast('Removed', 'pass')), { 'aria-label': `Remove: ${g.what}` });
  }
  return button('Put back on the list', 'btn-quiet', async () => {
    const ok = await act(state, ctx, view,
      () => call(ctx, '/api/advocacy/gaps/restore', { method: 'POST', body: { key: g.key } }),
      () => ui.toast('Back on the list', 'pass'));
    // refused (BALM does not list it as missing right now): say why; nothing changed
    if (!ok && state.error) { ui.toast(state.error, 'fail'); state.error = ''; }
  }, { 'aria-label': `Put back on the list: ${g.what}` });
}

function linkTo(link) {
  const card = LINK_CARD_LABELS[link.card] || 'BALM';
  return h('a', { href: `/app/${link.card}`, 'data-nav': '1' }, `Linked to ${link.label || 'a record'} in ${card}`);
}

function historyList(entries, all) {
  const list = h('ol', { class: 'adv-history' });
  for (const e of all ? entries : entries.slice(0, HISTORY_SHORT)) {
    list.appendChild(h('li', null,
      h('span', { class: 'muted adv-day' }, fmt(e.day)),
      h('span', null, e.text)));
  }
  return list;
}

function historySection(state, view, ctx) {
  const sec = h('section', { class: 'stack', 'aria-label': 'History' }, h('h2', null, 'History'));
  const box = h('div', { class: 'card stack' });
  sec.appendChild(box);
  if (!state.history) {
    box.appendChild(h('p', { class: 'muted' },
      'Every letter written and every change of status is kept here, and in your account’s activity log.'));
    box.appendChild(h('div', { class: 'cluster' }, button('Show the history', '', async () => {
      try {
        state.history = (await call(ctx, '/api/advocacy/history')).entries || [];
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); return; }
      render(state, view, ctx);
    })));
    return sec;
  }
  if (!state.history.length) {
    box.appendChild(h('p', { class: 'muted' }, 'Nothing yet. Letters and status changes will be listed here.'));
    return sec;
  }
  box.appendChild(historyList(state.history, state.allHistory));
  if (state.history.length > HISTORY_SHORT && !state.allHistory) {
    box.appendChild(h('div', { class: 'cluster' }, button(`Show all ${state.history.length}`, 'btn-quiet', () => {
      state.allHistory = true; render(state, view, ctx);
    })));
  }
  return sec;
}

/* ------------------------------------------------------ correction form */
function renderAmendForm(state, view, ctx) {
  const f = state.amendForm;
  const statement = f.mode === 'statement';
  const back = button('← Back', 'btn-quiet', () => {
    state.view = 'home'; state.amendForm = null; state.errors = {}; state.error = ''; render(state, view, ctx);
  });
  view.backBtn = back;
  const save = button('Start this request', 'btn-primary', async () => {
    const v = validateAmendment(f);
    if (!v.ok) { state.errors = v.errors; render(state, view, ctx); return; }
    state.errors = {};
    let made = null;
    const ok = await act(state, ctx, view,
      () => call(ctx, '/api/advocacy/requests', { method: 'POST', body: v.payload }),
      (d) => { made = d.request; state.amendForm = null; state.view = 'home'; });
    if (ok && made) {
      await openRequest(state, ctx, view, made.id);
      if (state.req) { openWrite(state, 'amendment'); render(state, view, ctx); }
    }
  });
  const holderNames = (state.ov.holders || []).map((x) => x.name);
  view.body.appendChild(h('div', { class: 'card stack' },
    h('div', { class: 'cluster' }, back,
      h('h2', { class: 'grow' }, statement ? 'Add my statement to the record' : 'Ask for a correction')),
    h('p', { class: 'muted' }, statement
      ? 'You are asking them to add your own statement to a record. They have 60 days to answer.'
      : 'You are asking them to correct a record that is wrong or incomplete. They have 60 days to answer.'),
    field('Clinic, hospital or office that keeps the record',
      textInput(f, 'holder_name', { maxlength: 200, placeholder: holderNames[0] ? `e.g. ${holderNames[0]}` : '' }),
      { error: state.errors.holder_name }),
    field('Address of its medical records office',
      textArea(f, 'holder_address', { rows: 3, placeholder: 'Leave empty if you do not have it yet.' }),
      { error: state.errors.holder_address }),
    field('Which record', textInput(f, 'record', { maxlength: 300, placeholder: 'e.g. Visit note, problem list, lab report' }),
      { error: state.errors.record }),
    field('Date of that record, if you know it', textInput(f, 'record_date', { type: 'date' }),
      { error: state.errors.record_date }),
    statement ? null : field('What it says now', textArea(f, 'current', { rows: 3 }), { error: state.errors.current }),
    field(statement ? 'The statement you want added' : 'What it should say',
      textArea(f, 'proposed', { rows: 4 }), { error: state.errors.proposed }),
    field('Why', textArea(f, 'reason', { rows: 3 }),
      { error: state.errors.reason, hint: 'A short reason helps. They may ask for one.' }),
    field('Who else should be told, if anyone', textInput(f, 'tell', { maxlength: 600 }),
      { hint: 'People or offices that were sent the wrong information. Optional.' }),
    errorLine(state),
    h('div', { class: 'cluster' }, save)));
}

/* --------------------------------------------------------- one request */
function renderRequest(state, view, ctx) {
  const r = state.req;
  const amend = isAmendment(r);
  const back = button('← All requests', 'btn-quiet', () => {
    state.view = 'home'; state.req = null; state.panel = null; state.letter = null; state.error = '';
    state.noteForm = null;
    render(state, view, ctx);
  });
  view.backBtn = back;
  const head = h('div', { class: 'card stack' },
    h('div', { class: 'cluster' }, back,
      h('h2', { class: 'grow' }, `${amend ? 'Correction request' : 'Records request'}: ${r.holder.name}`),
      ui.badge(r.overdue ? 'Overdue' : requestStatusLabel(r), requestTone(r))),
    h('p', { class: r.overdue ? 'adv-overdue adv-clock' : 'adv-clock' }, clockText(r, fmt)),
    r.sent_on ? h('p', { class: 'muted' }, clockBasis(r, fmt)) : null,
    r.holder.address ? h('p', { class: 'muted adv-pre' }, r.holder.address) : null);
  view.body.appendChild(head);

  if (state.letter) { view.body.appendChild(letterEditor(state, view, ctx)); return; }

  view.body.appendChild(nextSteps(state, view, ctx));
  if (amend) view.body.appendChild(amendmentCard(r));
  else view.body.appendChild(itemsCard(state, view, ctx));
  view.body.appendChild(lettersCard(state, view, ctx));
  view.body.appendChild(notesCard(state, view, ctx));
  view.body.appendChild(h('div', { class: 'cluster adv-danger' },
    button('Delete this request', 'btn-danger', () => deleteRequest(state, ctx, view, r))));
}

function panelToggle(state, view, ctx, name, form) {
  return () => {
    state.panel = state.panel === name ? null : name;
    state.panelForm = Object.assign({}, form || {});
    state.errors = {}; state.error = '';
    render(state, view, ctx);
  };
}

function nextSteps(state, view, ctx) {
  const r = state.req;
  const amend = isAmendment(r);
  const box = h('div', { class: 'card stack adv-steps' }, h('h3', null, 'What to do next'));
  const acts = h('div', { class: 'cluster' });
  box.appendChild(acts);
  const now = (state.ov && state.ov.today) || today();
  for (const c of letterChoices(r)) {
    acts.appendChild(button(c.label, c.primary ? 'btn-primary' : '', () => {
      if (state.panel === `write:${c.kind}`) state.panel = null; else openWrite(state, c.kind);
      render(state, view, ctx);
    }));
  }
  if (r.status === 'draft' || r.status === 'requested' || r.status === 'partial') {
    acts.appendChild(button(r.status === 'draft' ? 'Mark as sent' : 'Correct the sent date',
      r.status === 'draft' && r.letters.length ? 'btn-primary' : '',
      panelToggle(state, view, ctx, 'sent', { sent_on: r.sent_on || now, sent_how: r.sent_how || 'mail',
        delivered_on: r.delivered_on || '' })));
  }
  if (r.status === 'requested' || r.status === 'partial') {
    if (!r.extended) {
      acts.appendChild(button('They asked for more time', '', panelToggle(state, view, ctx, 'extension',
        { noted_on: now, note: '' })));
    } else {
      acts.appendChild(button('Remove the extension', 'btn-quiet', () => act(state, ctx, view,
        () => call(ctx, `/api/advocacy/requests/${r.id}/extension`, { method: 'POST', body: { extended: false } }))));
    }
    acts.appendChild(button(amend ? 'They accepted it' : 'Everything arrived', '',
      panelToggle(state, view, ctx, 'close:received', { on: now, note: '' })));
    acts.appendChild(button(amend ? 'They denied it' : 'They refused', '',
      panelToggle(state, view, ctx, 'close:refused', { on: now, note: '' })));
  }
  if (r.status === 'refused' || (r.status === 'received' && amend)) {
    acts.appendChild(button('Reopen', 'btn-quiet', () => act(state, ctx, view,
      () => call(ctx, `/api/advocacy/requests/${r.id}/status`, { method: 'POST', body: { status: 'requested' } }))));
  }
  if (state.panel && state.panel.startsWith('write:')) box.appendChild(writePanel(state, view, ctx));
  else if (state.panel === 'sent') box.appendChild(sentPanel(state, view, ctx));
  else if (state.panel === 'extension') box.appendChild(extensionPanel(state, view, ctx));
  else if (state.panel && state.panel.startsWith('close:')) box.appendChild(closePanel(state, view, ctx));
  else if (state.error) box.appendChild(errorLine(state));
  return box;
}

function writePanel(state, view, ctx) {
  const r = state.req;
  const kind = state.panel.slice('write:'.length);
  const f = state.panelForm;
  const first = kind === 'request' || kind === 'amendment';
  const box = h('div', { class: 'panel stack adv-write' },
    h('h4', { class: 'adv-sub' }, LETTER_LABELS[kind] || 'Letter'),
    h('p', { class: 'muted' }, letterHint(kind, r, fmt)));
  box.appendChild(h('h4', { class: 'adv-sub' }, 'Your details'));
  box.appendChild(h('p', { class: 'muted' },
    'These go at the top of the letter so the office can find your records. Anything you leave empty is left as a blank to fill in by hand.'));
  const grid = h('div', { class: 'adv-grid' });
  for (const [key, label, type, hint] of SENDER_FIELDS) {
    const input = type === 'textarea' ? textArea(state.sender, key, { rows: 3 })
      : textInput(state.sender, key, { type });
    grid.appendChild(field(label, input, { hint: hint || undefined }));
  }
  box.appendChild(grid);
  const rememberId = uid('remember');
  const cb = h('input', { type: 'checkbox', id: rememberId });
  if (state.remember) cb.setAttribute('checked', '');
  cb.addEventListener('change', () => { state.remember = !state.remember; });
  box.appendChild(h('div', { class: 'cluster adv-remember' }, cb,
    h('label', { for: rememberId }, 'Remember my details for the next letter (stored encrypted in your account)')));
  if (state.ov && state.ov.profile && state.ov.profile.saved) {
    // unticking the box only skips saving this letter's details: this deletes what is saved
    box.appendChild(h('div', { class: 'cluster' },
      h('span', { class: 'muted' }, 'Your details are saved in your account.'),
      button('Forget my saved details', 'btn-quiet', () => act(state, ctx, view,
        () => call(ctx, '/api/advocacy/profile', { method: 'DELETE' }),
        () => { state.remember = false; ui.toast('Your saved details are forgotten.', 'pass'); }))));
  }
  if (first) {
    box.appendChild(h('h4', { class: 'adv-sub' }, 'Where it goes'));
    box.appendChild(field('Clinic, hospital or office', textInput(f, 'holder_name', { maxlength: 200 }),
      { error: state.errors.name }));
    box.appendChild(field('Address of its medical records office',
      textArea(f, 'holder_address', { rows: 3, placeholder: 'BALM never looks up or guesses an address. Leave it empty to write it in by hand.' }),
      { error: state.errors.address }));
    if (kind === 'request') {
      box.appendChild(field('How should they send the records?', selectInput(f, 'delivery', DELIVERY)));
    }
  }
  if (kind === 'disagreement') {
    box.appendChild(field('Why you disagree with their decision', textArea(f, 'disagree', { rows: 4 })));
  }
  const go = button('Write the letter', 'btn-primary', async () => {
    const hv = validateHolder({ name: f.holder_name, address: f.holder_address });
    if (first && !hv.ok) { state.errors = hv.errors; render(state, view, ctx); return; }
    state.errors = {};
    let letter = null;
    const ok = await act(state, ctx, view, async () => {
      if (first && (hv.payload.name !== r.holder.name || hv.payload.address !== (r.holder.address || '')
          || (kind === 'request' && f.delivery !== r.delivery))) {
        const body = { holder: hv.payload };
        if (kind === 'request') body.delivery = f.delivery;
        await call(ctx, `/api/advocacy/requests/${r.id}`, { method: 'PATCH', body });
      }
      return call(ctx, `/api/advocacy/requests/${r.id}/letters`, { method: 'POST',
        body: { kind, sender: senderPayload(state.sender), remember: state.remember, disagree: f.disagree || '' } });
    }, (d) => { letter = d.letter; state.panel = null; });
    if (ok && letter) {
      state.letter = letter; state.letterText = letter.text;
      render(state, view, ctx);
    }
  });
  box.appendChild(errorLine(state) || h('span', { hidden: '' }));
  box.appendChild(h('div', { class: 'cluster' }, go,
    button('Cancel', 'btn-quiet', panelToggle(state, view, ctx, state.panel))));
  return box;
}

function sentPanel(state, view, ctx) {
  const r = state.req;
  const f = state.panelForm;
  const days = r.response_days;
  const go = button('Save', 'btn-primary', async () => {
    const v = validateSent(f, (state.ov && state.ov.today) || today());
    if (!v.ok) { state.errors = v.errors; render(state, view, ctx); return; }
    state.errors = {};
    await act(state, ctx, view,
      () => call(ctx, `/api/advocacy/requests/${r.id}/sent`, { method: 'POST', body: v.payload }),
      (d) => {
        state.panel = null;
        ui.toast(`Marked as sent. An answer is due by ${fmt(d.request.due_on)}; it also shows on your Timeline.`, 'pass');
      });
  });
  return h('div', { class: 'panel stack' },
    h('h4', { class: 'adv-sub' }, 'When and how did you send it?'),
    h('p', { class: 'muted' }, `They have ${days} days from the day they receive it. Keep a copy of what you sent, and proof of sending if you have it.`),
    h('div', { class: 'adv-grid' },
      field('Day you sent it', textInput(f, 'sent_on', { type: 'date' }), { error: state.errors.sent_on }),
      field('How you sent it', selectInput(f, 'sent_how', SENT_HOW), { error: state.errors.sent_how }),
      field('Day they got it, if you know', textInput(f, 'delivered_on', { type: 'date' }),
        { error: state.errors.delivered_on, hint: 'From a delivery receipt or a portal message. Optional.' })),
    errorLine(state),
    h('div', { class: 'cluster' }, go, button('Cancel', 'btn-quiet', panelToggle(state, view, ctx, 'sent'))));
}

function extensionPanel(state, view, ctx) {
  const r = state.req;
  const f = state.panelForm;
  const go = button('Count the extension', 'btn-primary', () => act(state, ctx, view,
    () => call(ctx, `/api/advocacy/requests/${r.id}/extension`, { method: 'POST',
      body: { extended: true, noted_on: f.noted_on, note: f.note || '' } }),
    (d) => { state.panel = null; ui.toast(`Extension counted. Now due by ${fmt(d.request.due_on)}.`, 'pass'); }));
  return h('div', { class: 'panel stack' },
    h('h4', { class: 'adv-sub' }, 'They asked for more time'),
    h('p', { class: 'muted' }, `The rule lets them take one extension of up to 30 days, and only if they tell you in writing, within the first ${r.response_days} days, why and by what date. There is no second extension.`),
    h('div', { class: 'adv-grid' },
      field('Date of their notice', textInput(f, 'noted_on', { type: 'date' })),
      field('What they said', textInput(f, 'note', { maxlength: 2000 }))),
    errorLine(state),
    h('div', { class: 'cluster' }, go, button('Cancel', 'btn-quiet', panelToggle(state, view, ctx, 'extension'))));
}

function closePanel(state, view, ctx) {
  const r = state.req;
  const f = state.panelForm;
  const status = state.panel.slice('close:'.length);
  const amend = isAmendment(r);
  const refused = status === 'refused';
  const title = refused ? (amend ? 'They denied it' : 'They refused')
    : (amend ? 'They accepted it' : 'Everything arrived');
  const go = button('Save', 'btn-primary', () => act(state, ctx, view,
    () => call(ctx, `/api/advocacy/requests/${r.id}/status`, { method: 'POST',
      body: { status, on: f.on, note: f.note || '' } }),
    () => { state.panel = null; ui.toast('Saved', 'pass'); }));
  return h('div', { class: 'panel stack' },
    h('h4', { class: 'adv-sub' }, title),
    refused ? h('p', { class: 'muted' }, amend
      ? 'A denial must be in writing and say why. You may then file a statement of disagreement.'
      : 'A refusal must be in writing and say why. Where you have a right to have it reviewed, it must say how. '
        + 'You can draft a complaint from here.') : null,
    h('div', { class: 'adv-grid' },
      field('Date', textInput(f, 'on', { type: 'date' })),
      field('Note', textInput(f, 'note', { maxlength: 2000 }))),
    errorLine(state),
    h('div', { class: 'cluster' }, go, button('Cancel', 'btn-quiet', panelToggle(state, view, ctx, state.panel))));
}

function amendmentCard(r) {
  const a = r.amendment || {};
  return h('div', { class: 'card stack' },
    h('h3', null, a.mode === 'statement' ? 'The statement you asked to add' : 'The correction you asked for'),
    h('dl', { class: 'adv-kvs' },
      h('div', { class: 'adv-kv' }, h('dt', { class: 'muted' }, 'Record'),
        h('dd', null, `${a.record || ''}${a.record_date ? `, ${fmt(a.record_date)}` : ''}`)),
      a.current ? h('div', { class: 'adv-kv' }, h('dt', { class: 'muted' }, 'What it says now'), h('dd', { class: 'adv-pre' }, a.current)) : null,
      h('div', { class: 'adv-kv' }, h('dt', { class: 'muted' }, a.mode === 'statement' ? 'Statement' : 'What it should say'),
        h('dd', { class: 'adv-pre' }, a.proposed || '')),
      a.reason ? h('div', { class: 'adv-kv' }, h('dt', { class: 'muted' }, 'Why'), h('dd', { class: 'adv-pre' }, a.reason)) : null));
}

async function loadLinkable(state, ctx) {
  if (state.linkable) return;
  try {
    state.linkable = (await call(ctx, '/api/advocacy/linkable')).items || [];
  } catch { state.linkable = []; }
}

function itemsCard(state, view, ctx) {
  const r = state.req;
  const box = h('div', { class: 'card stack' },
    h('h3', null, 'Records on this request'),
    r.status === 'draft' ? h('p', { class: 'muted' }, 'These are listed in the letter.')
      : h('p', { class: 'muted' }, 'Mark each one when it arrives. You can link it to the file you uploaded.'));
  for (const it of r.items) {
    const name = `receive:${it.id}`;
    const side = [ui.badge(it.received ? 'Received' : (r.status === 'draft' ? 'Missing' : 'Waiting'), it.received ? 'pass' : 'hold')];
    if (r.status !== 'draft') {
      if (it.received) {
        side.push(button('Not received after all', 'btn-quiet', () => act(state, ctx, view,
          () => call(ctx, `/api/advocacy/requests/${r.id}/items/${it.id}/received`, { method: 'POST', body: { received: false } })),
        { 'aria-label': `Not received after all: ${it.what}` }));
      } else {
        side.push(button('Mark received', '', async () => {
          await loadLinkable(state, ctx);
          panelToggle(state, view, ctx, name, { received_on: (state.ov && state.ov.today) || today(), link: '' })();
        }, { 'aria-label': `Mark received: ${it.what}` }));
      }
    }
    box.appendChild(h('div', { class: 'adv-gap adv-gap-plain' },
      h('div', { class: 'adv-gap-main stack' },
        h('span', { class: 'adv-gap-what' }, it.what),
        h('span', { class: 'muted' }, `${it.date ? fmt(it.date) : 'No date'}${it.received_on ? `, received ${fmt(it.received_on)}` : ''}`),
        it.link ? linkTo(it.link) : null),
      h('div', { class: 'cluster adv-gap-side' }, side)));
    if (state.panel === name) box.appendChild(receivePanel(state, view, ctx, it));
  }
  return box;
}

function receivePanel(state, view, ctx, it) {
  const r = state.req;
  const f = state.panelForm;
  const options = [['', 'Do not link it']].concat((state.linkable || []).map((x, i) => [String(i),
    `${LINK_CARD_LABELS[x.card] || x.card}: ${x.label}${x.date ? ` (${fmt(x.date)})` : ''}`]));
  const go = button('Save', 'btn-primary', () => {
    const picked = f.link === '' || f.link === undefined ? null : (state.linkable || [])[Number(f.link)];
    const body = { received: true, received_on: f.received_on };
    if (picked) body.link = { card: picked.card, id: picked.id, label: picked.label };
    return act(state, ctx, view,
      () => call(ctx, `/api/advocacy/requests/${r.id}/items/${it.id}/received`, { method: 'POST', body }),
      () => { state.panel = null; ui.toast('Marked as received', 'pass'); });
  });
  return h('div', { class: 'panel stack' },
    h('div', { class: 'adv-grid' },
      field('Day it arrived', textInput(f, 'received_on', { type: 'date' })),
      field('Link it to something you uploaded', selectInput(f, 'link', options),
        { hint: 'Upload the file in Records, Imaging or Labs first, then pick it here. Optional.' })),
    errorLine(state),
    h('div', { class: 'cluster' }, go, button('Cancel', 'btn-quiet', panelToggle(state, view, ctx, state.panel))));
}

function lettersCard(state, view, ctx) {
  const r = state.req;
  const box = h('div', { class: 'card stack' }, h('h3', null, 'Letters'));
  if (!r.letters.length) {
    box.appendChild(h('p', { class: 'muted' }, 'No letter written yet. Use “What to do next” above.'));
    return box;
  }
  for (const lt of r.letters) {
    box.appendChild(h('div', { class: 'cluster adv-letter' },
      h('div', { class: 'stack grow' },
        h('strong', null, lt.title),
        h('span', { class: 'muted' }, `Written ${fmt(lt.letter_date)}`)),
      button('Open', '', () => {
        state.letter = lt; state.letterText = lt.text || ''; state.error = '';
        render(state, view, ctx);
      }, { 'aria-label': `Open ${lt.title}, written ${fmt(lt.letter_date)}` })));
  }
  return box;
}

function letterEditor(state, view, ctx) {
  const lt = state.letter;
  const saved = lt.text || '';
  const ta = h('textarea', { class: 'textarea adv-letter-text', rows: '26', spellcheck: 'true',
    'aria-label': `${lt.title}: the text of the letter` }, state.letterText);
  ta.value = state.letterText;
  const actions = h('div', { class: 'cluster adv-letter-actions' });
  const prompts = h('div', { class: 'stack' });
  const paint = () => {
    el.clear(actions);
    el.clear(prompts);
    const dirty = state.letterText !== saved;
    const left = openPrompts(state.letterText);
    if (left.length) {
      prompts.appendChild(h('p', { class: 'adv-tofill', role: 'status' },
        `Still to fill in before you send it: ${left.join(' ')}`));
    }
    if (dirty) {
      actions.appendChild(button('Save changes', 'btn-primary', save));
      actions.appendChild(h('span', { class: 'muted' }, 'Save your changes to download or print them.'));
    } else {
      actions.appendChild(h('a', { class: 'btn btn-primary', href: fileUrl(lt.id, 'html'), download: '' }, 'Download to print'));
      actions.appendChild(h('a', { class: 'btn', href: fileUrl(lt.id, 'txt'), download: '' }, 'Download as text'));
      actions.appendChild(button('Print', '', () => printLetter(view, state.letterText)));
    }
    actions.appendChild(button('Close', 'btn-quiet', () => {
      state.letter = null; state.error = ''; render(state, view, ctx);
    }));
  };
  async function save() {
    const text = state.letterText;
    await act(state, ctx, view,
      () => call(ctx, `/api/advocacy/letters/${lt.id}`, { method: 'PATCH', body: { text } }),
      (d) => { state.letter = d.letter; state.letterText = d.letter.text; ui.toast('Letter saved', 'pass'); });
  }
  ta.addEventListener('input', () => { state.letterText = ta.value; paint(); });
  paint();
  return h('div', { class: 'card stack adv-editor' },
    h('h3', null, lt.title),
    h('p', { class: 'muted' }, 'Read it through and change anything you like. The text is fixed wording with your details filled in; no AI wrote it. Sign and date it by hand.'),
    ta, prompts, errorLine(state), actions,
    h('p', { class: 'muted' }, `${LAW_NOTE} ${NOT_ADVICE}`));
}

function printLetter(view, text) {
  view.printout.textContent = text;
  const body = typeof document !== 'undefined' ? document.body : null;
  if (body && body.classList) body.classList.add('adv-printing');
  const done = () => { if (body && body.classList) body.classList.remove('adv-printing'); };
  if (typeof window !== 'undefined' && typeof window.print === 'function') {
    if (typeof window.addEventListener === 'function') window.addEventListener('afterprint', done, { once: true });
    window.print();
  } else {
    done();
  }
}

function notesCard(state, view, ctx) {
  const r = state.req;
  const f = state.noteForm || (state.noteForm = { text: '', on: (state.ov && state.ov.today) || today() });
  const add = button('Add note', '', async () => {
    const v = validateNote(f.text);
    if (!v.ok) { state.error = v.error; render(state, view, ctx); return; }
    await act(state, ctx, view,
      () => call(ctx, `/api/advocacy/requests/${r.id}/notes`, { method: 'POST', body: { text: v.text, on: f.on } }),
      () => { state.noteForm = null; });
  });
  const box = h('div', { class: 'card stack' },
    h('h3', null, 'Notes and history'),
    h('p', { class: 'muted' }, 'Write down every call and message, with the date. A dated log is what a second request or a complaint rests on.'),
    h('div', { class: 'cluster adv-noterow' },
      field('Note', textInput(f, 'text', { maxlength: 2000, placeholder: 'e.g. Spoke to the records office, they said two weeks' })),
      field('Date', textInput(f, 'on', { type: 'date' })),
      add));
  if (r.history && r.history.length) box.appendChild(historyList(r.history, true));
  return box;
}

async function deleteRequest(state, ctx, view, r) {
  const yes = await ui.confirmDialog({
    title: 'Delete this request?',
    body: 'The request, its letters and its notes are deleted for good, and its dates leave your Timeline. '
      + 'Records it asked for that have not arrived go back on the “What is missing” list; ones marked received stay under Received.',
    confirmText: 'Delete request', danger: true,
  });
  if (!yes) return;
  await act(state, ctx, view,
    () => call(ctx, `/api/advocacy/requests/${r.id}`, { method: 'DELETE' }),
    () => { state.req = null; state.view = 'home'; state.panel = null; state.history = null; ui.toast('Request deleted', 'pass'); });
}
