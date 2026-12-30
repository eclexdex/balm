/* BALM Trials page (CONTRACT §8 addendum E11) — oncology trials explorer
 * over /api/trials.
 *
 * Two tabs: Explore (filters + free text over the public catalog, detail
 * with source-verbatim fields, deterministic gist lines + optional AI
 * gist, save-to-my-list) and My list (sealed notes, case links, exports).
 * Honesty rails on every tab: the informational line, the catalog as-of
 * date and a stale badge; empty filters show an honest empty state (no
 * invented rows). Kit classes only (E10 V4 via v4.css+balm.css); page.css
 * adds layout scoped under .lane-trials. Kit imported RELATIVE so
 * node --test can resolve it (timeline/library page pattern). */
import { h, ui } from '../../kit/balm.js';
import {
  INFO_LINE, INTRO, DETAIL_FIELDS, EMPTY_TEXT, asOfLine, buildQuery, cardLines, caseChoices,
  caseName, degradeMessage, detailValue, emptyKind, exportHref, isConsentBlock, isSavedBy,
  okCaseId, okNct, phaseLabel, resultSummary, savedEntryMessage, statusLabel, statusTone,
} from './model.js';

const CSS_HREF = '/static/lanes/trials/page.css';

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
function initialState() {
  return {
    tab: 'explore',            // 'explore' | 'mine'
    q: '', condition: '', phase: '', status: '', intervention: '',
    limit: 20, offset: 0,
    searched: false,
    results: [], total: 0, searchError: null,
    facets: { phase: [], status: [], conditions: [] },
    meta: { as_of: null, count: 0, source: '', loaded: false },
    stale: false,
    detail: null,              // GET /trial/<nct> payload
    detailError: null, gistText: null, gistModel: null, gistError: null,
    saved: [], savedError: null,
    // E41: every block is redrawn from the server; what is being typed is
    // kept here (by saved entry, or 'new:<nct>' before a trial is saved) and
    // a confirmation is shown after the redraw that follows it
    noteDrafts: {}, caseDrafts: {}, noteMsg: null,
    saving: new Set(),         // trials being saved (one POST each)
    gistBusy: new Set(),       // trials whose AI summary is being written
    cases: [],                 // the person's own cases, for "attach to a case"
  };
}

/* A note field whose typing survives a redraw (E41). */
function noteField(state, key, initial, attrs) {
  const ta = h('textarea', attrs);
  ta.value = Object.prototype.hasOwnProperty.call(state.noteDrafts, key)
    ? state.noteDrafts[key] : (initial || '');
  ta.addEventListener('input', () => {
    state.noteDrafts[key] = ta.value;
    if (state.noteMsg && state.noteMsg.key === key) state.noteMsg = null;
  });
  return ta;
}

function noteMsgFor(state, key) {
  return state.noteMsg && state.noteMsg.key === key ? state.noteMsg.text : '';
}

/* A note was saved: its draft goes (unless more was typed meanwhile) and the
 * redraw that follows says so. */
function noteSaved(state, key, sent) {
  if (state.noteDrafts[key] === sent) delete state.noteDrafts[key];
  state.noteMsg = { key, text: 'Note saved.' };
}

/* ---------------------------------------------------------------- mount */
async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await Promise.all([loadMeta(state, view, ctx), loadFacets(state, view, ctx),
                     loadSaved(state, view, ctx), loadCases(state, ctx)]);
  await runSearch(state, view, ctx);
  return view;
}

function unmount() {
  alive = false;
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
}

/* ------------------------------------------------------------------ api */
async function call(ctx, path, opts = {}) {
  const merged = { ...opts };
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

function refreshMetaOn(err, state) {
  // a 503 with results still shown is the honest degrade; nothing invented
  state.searchError = err || null;
}

async function loadMeta(state, view, ctx) {
  try {
    const d = await call(ctx, '/api/trials/meta');
    state.meta = d.meta; state.stale = d.stale;
  } catch (err) {
    state.meta = { as_of: null, count: 0, source: '', loaded: false };
  }
  renderHonesty(state, view);
}

async function loadFacets(state, view, ctx) {
  try {
    const d = await call(ctx, '/api/trials/facets');
    state.facets = d.facets;
  } catch (err) {
    state.facets = { phase: [], status: [], conditions: [] };
  }
  renderFilterOptions(state, view);
}

/* Best effort: without the Cases card the "attach to a case" picker is not offered. */
async function loadCases(state, ctx) {
  try {
    const d = await call(ctx, '/api/case/cases');
    state.cases = Array.isArray(d && d.cases) ? d.cases : [];
  } catch { state.cases = []; }
}

async function runSearch(state, view, ctx, { more = false } = {}) {
  state.searched = true;
  state.searchError = null;
  if (!more) state.offset = 0;
  try {
    const d = await call(ctx, '/api/trials/search?' + buildQuery(state));
    // "Show more" adds the next page under the ones already on screen
    state.results = more ? state.results.concat(d.trials || []) : (d.trials || []);
    state.total = d.total || 0;
    if (d.as_of) state.meta.as_of = d.as_of;
    state.stale = Boolean(d.stale);
  } catch (err) {
    state.results = []; state.total = 0; state.searchError = err;
  }
  renderResults(state, view, ctx);
}

async function loadSaved(state, view, ctx) {
  try {
    const d = await call(ctx, '/api/trials/saved');
    state.saved = d.saved || [];
    state.savedError = null;
  } catch (err) {
    state.saved = []; state.savedError = err;
  }
  renderMine(state, view, ctx);
  // E41: the trial open on Find trials follows every shortlist change (a
  // Remove on My shortlist left it offering the deleted entry)
  renderDetail(state, view, ctx);
}

/* ---------------------------------------------------------------- build */
function build(target, state, ctx) {
  const root = h('div', { class: 'lane-trials page stack' });
  const honesty = h('div', { class: 'honesty', role: 'note' });
  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const tabExplore = h('button', { class: 'tab', type: 'button', role: 'tab' }, 'Find trials');
  const tabMine = h('button', { class: 'tab', type: 'button', role: 'tab' }, 'My shortlist');
  tabs.replaceChildren(tabExplore, tabMine);

  // ---- explore: filters + results + detail
  const inQ = h('input', { class: 'input', type: 'search',
                           placeholder: 'A word from the title, condition, drug or sponsor',
                           'aria-label': 'Search by word' });
  const selCondition = h('select', { class: 'select', 'aria-label': 'Condition' });
  const selPhase = h('select', { class: 'select', 'aria-label': 'Phase' });
  const selStatus = h('select', { class: 'select', 'aria-label': 'Status' });
  const inIntervention = h('input', { class: 'input', type: 'search',
                                      placeholder: 'For example: pembrolizumab',
                                      'aria-label': 'Treatment or drug being tested' });
  const applyBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Show matching trials');
  const resetBtn = h('button', { class: 'btn quiet', type: 'button' }, 'Reset');
  const form = h('form', { class: 'filters card card-body' },
    h('div', { class: 'field span2' }, h('span', null, 'Search'), inQ),
    h('div', { class: 'field' }, h('span', null, 'Condition'), selCondition),
    h('div', { class: 'field' }, h('span', null, 'Phase'), selPhase),
    h('div', { class: 'field' }, h('span', null, 'Status'), selStatus),
    h('div', { class: 'field' }, h('span', null, 'Treatment or drug'), inIntervention),
    h('div', { class: 'cluster' }, applyBtn, resetBtn),
  );
  const summary = h('p', { class: 'muted' });
  const results = h('div', { class: 'results' });
  const detailPanel = h('div', { class: 'detail', 'data-role': 'detail' });
  const exploreView = h('div', { class: 'stack' }, form, summary, results,
                        detailPanel);

  // ---- mine: saved list
  const mineView = h('div', { class: 'stack' });
  const exportRow = h('div', { class: 'cluster exportrow' },
    h('span', { class: 'muted' }, 'Download my list:'),
    h('a', { class: 'btn small', href: exportHref('txt') }, 'Text to print'),
    h('a', { class: 'btn small', href: exportHref('csv') }, 'Spreadsheet (CSV)'),
    h('a', { class: 'btn small', href: exportHref('json') }, 'Data file (JSON)'),
  );
  const moreBtn = h('button', { class: 'btn', type: 'button', hidden: '' }, 'Show more trials');
  exploreView.insertBefore(h('div', { class: 'cluster morerow' }, moreBtn), detailPanel);

  const page = h('div', { class: 'stack' },
    h('div', { class: 'page-head' },
      h('h1', null, 'Cancer trials'),
      h('p', { class: 'sub' }, INTRO)),
    honesty, tabs, exploreView, mineView);
  root.replaceChildren(page);

  const view = { root, honesty, tabs, tabExplore, tabMine, form,
                 inQ, selCondition, selPhase, selStatus, inIntervention,
                 applyBtn, resetBtn, summary, results, detailPanel,
                 exploreView, mineView, exportRow, moreBtn };
  moreBtn.addEventListener('click', () => {
    state.offset = state.results.length;
    runSearch(state, view, ctx, { more: true });
  });

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    state.q = inQ.value || ''; state.condition = selCondition.value || '';
    state.phase = selPhase.value || ''; state.status = selStatus.value || '';
    state.intervention = inIntervention.value || ''; state.offset = 0;
    runSearch(state, view, ctx);
  });
  resetBtn.addEventListener('click', () => {
    inQ.value = ''; selCondition.value = ''; selPhase.value = '';
    selStatus.value = ''; inIntervention.value = '';
    Object.assign(state, { q: '', condition: '', phase: '', status: '',
                           intervention: '', offset: 0 });
    runSearch(state, view, ctx);
  });
  const setTab = (which) => {
    state.tab = which;
    const on = which === 'explore';
    tabExplore.setAttribute('aria-selected', String(on));
    tabMine.setAttribute('aria-selected', String(!on));
    exploreView.style.display = on ? '' : 'none';
    mineView.style.display = on ? 'none' : '';
    if (!on) loadSaved(state, view, ctx);
  };
  tabExplore.addEventListener('click', () => setTab('explore'));
  tabMine.addEventListener('click', () => setTab('mine'));
  setTab('explore');

  target.appendChild ? target.appendChild(root) : null;
  return view;
}

/* --------------------------------------------------------------- render */
function renderHonesty(state, view) {
  const bits = [
    h('strong', { class: 'warn' }, INFO_LINE),
    h('span', null, asOfLine(state.meta.as_of, state.stale)),
  ];
  if (state.meta.source) bits.push(h('span', null, `Source: ${state.meta.source}`));
  if (state.stale) bits.push(ui.badge('May be out of date', 'hold'));
  view.honesty.replaceChildren(...bits);
  // With no trial list there is nothing to filter: the form would only mislead.
  if (state.meta.loaded) view.form.removeAttribute('hidden');
  else view.form.setAttribute('hidden', '');
}

function renderFilterOptions(state, view) {
  const opt = (v, label, count) =>
    h('option', { value: v }, label + (count != null ? ` (${count})` : ''));
  view.selCondition.replaceChildren(
    opt('', 'Any condition', null),
    ...state.facets.conditions.map((c) =>
      opt(c.value, c.value, c.count)));
  view.selPhase.replaceChildren(
    opt('', 'Any phase', null),
    ...state.facets.phase.map((p) =>
      opt(p.value, phaseLabel(p.value), p.count)));
  view.selStatus.replaceChildren(
    opt('', 'Any status', null),
    ...state.facets.status.map((s) =>
      opt(s.value, statusLabel(s.value), s.count)));
}

function renderResults(state, view, ctx) {
  view.summary.textContent = state.searchError
    ? degradeMessage(state.searchError)
    : resultSummary(state, state.total, state.meta.count);
  const kind = emptyKind({ total: state.total,
                           catalogCount: state.meta.count,
                           error: state.searchError });
  view.moreBtn.setAttribute('hidden', '');
  if (kind) {
    const text = kind === 'error'
      ? { title: EMPTY_TEXT.error.title, body: degradeMessage(state.searchError) }
      : EMPTY_TEXT[kind];
    if (kind === 'catalog-empty') view.summary.textContent = '';
    view.results.replaceChildren(
      h('div', { class: 'empty card card-body' },
        h('h3', null, text.title), h('p', { class: 'muted' }, text.body)));
    return;
  }
  const left = state.total - state.results.length;
  if (left > 0) {
    view.moreBtn.removeAttribute('hidden');
    view.moreBtn.textContent = `Show ${Math.min(left, state.limit)} more (${left} not shown yet)`;
  }
  const cards = state.results.map((t) => {
    const btn = h('button', { class: 'tcard card card-body', type: 'button' },
      h('div', { class: 'cluster' },
        ui.badge(statusLabel(t.status), statusTone(t.status)),
        h('span', { class: 'chip' }, phaseLabel(t.phase)),
        h('span', { class: 'muted' }, `Registry number ${t.nct_id}`)),
      h('div', { class: 'ttitle' }, t.title || 'Title not listed'),
      h('dl', { class: 'muted' },
        ...cardLines(t).flatMap((l) => [h('dt', null, l.k), h('dd', null, l.v)])));
    btn.addEventListener('click', () => openTrial(t.nct_id, state, view, ctx));
    return btn;
  });
  view.results.replaceChildren(...cards);
}

async function openTrial(nct, state, view, ctx) {
  if (!okNct(nct)) return;
  for (const b of view.results.childNodes) {
    if (b.setAttribute) b.setAttribute('aria-current',
      String(b.textContent.includes(nct)));
  }
  state.gistText = null; state.gistModel = null; state.gistError = null;
  try {
    state.detail = await call(ctx, '/api/trials/trial/' + nct);
    state.detailError = null;
  } catch (err) {
    state.detail = null; state.detailError = err;
  }
  renderDetail(state, view, ctx);
}

function renderDetail(state, view, ctx) {
  const panel = view.detailPanel;
  if (state.detailError) {
    panel.replaceChildren(ui.degraded(degradeMessage(state.detailError)));
    return;
  }
  const d = state.detail;
  if (!d) { panel.replaceChildren(); return; }
  const t = d.trial;
  const saved = isSavedBy(state.saved, t.nct_id);

  // deterministic gist (source fields only) — always shown, never AI
  const gistList = h('ul', { class: 'gist stack muted' },
    ...(d.gist || []).map((g) => h('li', null, g)));

  // one AI call at a time per trial, and the button says it is working (E41)
  const asking = state.gistBusy.has(t.nct_id);
  const aiBtn = h('button', { class: 'btn', type: 'button', disabled: asking,
    'aria-busy': asking ? 'true' : null },
  asking ? 'Asking the AI…' : 'Ask the AI for a plain-language summary');
  aiBtn.addEventListener('click', async () => {
    const nct = t.nct_id;
    if (state.gistBusy.has(nct)) return;
    state.gistBusy.add(nct);
    state.gistError = null;
    renderDetail(state, view, ctx);
    let r = null;
    let failed = null;
    try {
      r = await call(ctx, '/api/trials/gist',
                     { method: 'POST', body: { nct_id: nct } });
    } catch (err) {
      failed = err;
    }
    state.gistBusy.delete(nct);
    // E41: a summary (or a failure) for a trial that is no longer the one
    // open is not shown under the trial that is
    const open = state.detail && state.detail.trial ? state.detail.trial.nct_id : null;
    if (open !== nct || (r && r.nct_id && r.nct_id !== nct)) {
      renderDetail(state, view, ctx);
      return;
    }
    if (failed) { state.gistText = null; state.gistError = failed; }
    else { state.gistText = r.gist; state.gistModel = r.model; }
    renderDetail(state, view, ctx);
  });

  const aiBlock = h('div', { class: 'stack' },
    aiBtn,
    state.gistError ? ui.degraded(degradeMessage(state.gistError)) : null,
    state.gistText
      ? ui.aiDraft(h('p', null, state.gistText),
                   { model: state.gistModel || 'local model' })
      : h('p', { class: 'muted' },
          'BALM’s built-in AI can put the entry above into everyday words. It is a draft: ',
          h('strong', null, 'check it with your care team before acting'), '.'));

  // save / manage block
  const noteKey = t.nct_id;
  const manage = saved ? savedBlock(saved, state, view, ctx)
    : saveBlock(t, noteKey, state, view, ctx);

  panel.replaceChildren(
    h('div', { class: 'card' },
      h('div', { class: 'card-head cluster' },
        h('h2', { class: 'stage-title' },
          t.title || 'Title not listed'),
        ui.badge(statusLabel(t.status), statusTone(t.status)),
        h('span', { class: 'chip' }, phaseLabel(t.phase))),
      h('div', { class: 'card-body stack' },
        h('p', { class: 'muted' }, `Registry number ${t.nct_id}. Give this number to your care team or the trial site.`),
        h('h3', null, 'In short'),
        h('p', { class: 'muted' }, 'Taken word for word from the registry entry; nothing is added.'),
        gistList,
        h('h3', null, 'The full registry entry'),
        h('dl', { class: 'tfields' },
          ...DETAIL_FIELDS.flatMap(([f, label]) => [
            h('dt', null, label), h('dd', null, detailValue(f, t))])),
        aiBlock,
        h('hr', null),
        manage)));
}

function saveBlock(t, noteKey, state, view, ctx) {
  const draftKey = `new:${t.nct_id}`;
  const note = noteField(state, draftKey, '', { class: 'textarea',
                               placeholder: 'Optional note to yourself, for example a question for your doctor. Only you can read it.',
                               'aria-label': 'Private note for this trial' });
  // busy while it saves: a double click saves once (E41)
  const btn = h('button', { class: 'btn primary', type: 'button',
                            disabled: state.saving.has(t.nct_id) },
                'Save to my shortlist');
  const err = h('p', { class: 'muted', role: 'alert' });
  btn.addEventListener('click', async () => {
    if (state.saving.has(t.nct_id)) return;
    state.saving.add(t.nct_id);
    btn.setAttribute('disabled', '');
    err.textContent = '';
    const sent = note.value || '';
    try {
      await call(ctx, '/api/trials/saved',
                 { method: 'POST',
                   body: { nct_id: t.nct_id, note: sent } });
      if (state.noteDrafts[draftKey] === sent) delete state.noteDrafts[draftKey];
      state.saving.delete(t.nct_id);
      await loadSaved(state, view, ctx);
      renderDetail(state, view, ctx);
    } catch (e2) {
      err.textContent = degradeMessage(e2);
    } finally {
      state.saving.delete(t.nct_id);
      btn.removeAttribute('disabled');
    }
  });
  return h('div', { class: 'stack' },
    h('h3', null, 'Keep this trial'), note, h('div', { class: 'cluster' }, btn), err);
}

function savedBlock(saved, state, view, ctx) {
  const note = noteField(state, saved.id, saved.note, { class: 'textarea', 'aria-label': 'Note' });
  const noteBtn = h('button', { class: 'btn small', type: 'button' }, 'Save note');
  const noteErr = h('span', { class: 'muted', role: 'alert' }, noteMsgFor(state, saved.id));
  noteBtn.addEventListener('click', async () => {
    noteErr.textContent = '';
    const sent = note.value || '';
    try {
      await call(ctx, '/api/trials/saved/' + saved.id,
                 { method: 'PATCH', body: { note: sent } });
      noteSaved(state, saved.id, sent);
      await loadSaved(state, view, ctx);     // the redraw says "Note saved."
    } catch (e2) {
      noteErr.textContent = savedEntryMessage(e2);
    }
  });

  // Attach to one of the person's own cases, picked by name (never a typed id).
  const links = saved.cases || [];
  const choices = caseChoices(state.cases, links.map((c) => c.case_id));
  const caseSel = h('select', { class: 'select casepick', 'aria-label': 'Case to attach this trial to' },
    ...choices.map((c) => h('option', { value: c.value }, c.label)));
  const caseBtn = h('button', { class: 'btn small', type: 'button' },
                    'Attach to this case');
  const caseErr = h('span', { class: 'muted', role: 'alert' });
  const caseList = h('div', { class: 'caselist stack' },
    ...links.map((c) => {
      const rm = h('button', { class: 'btn small quiet', type: 'button' }, 'Detach');
      rm.addEventListener('click', async () => {
        try {
          await call(ctx, '/api/trials/cases/' + c.id, { method: 'DELETE' });
          await loadSaved(state, view, ctx);
          renderDetail(state, view, ctx);
        } catch (e2) { caseErr.textContent = degradeMessage(e2); }
      });
      return h('div', { class: 'cluster' },
        h('span', { class: 'chip' }, caseName(state.cases, c)), rm);
    }));
  if (!links.length) caseList.appendChild(h('span', { class: 'muted' }, 'Not attached to a case.'));
  caseBtn.addEventListener('click', async () => {
    caseErr.textContent = '';
    const picked = choices.find((c) => c.value && c.value === caseSel.value);
    if (!picked || !okCaseId(picked.value)) {
      caseErr.textContent = 'Choose a case from the list first.';
      return;
    }
    try {
      await call(ctx, '/api/trials/saved/' + saved.id + '/case',
                 { method: 'POST',
                   body: { case_id: picked.value, label: picked.label.slice(0, 120) } });
      await loadSaved(state, view, ctx);
      renderDetail(state, view, ctx);
    } catch (e2) { caseErr.textContent = savedEntryMessage(e2); }
  });
  const casePicker = choices.length > 1
    ? h('div', { class: 'caseform' },
        h('div', { class: 'field' }, h('span', null, 'Attach to one of my cases'), caseSel),
        caseBtn)
    : h('p', { class: 'muted' }, links.length
        ? 'All of your cases are already attached.'
        : 'When you have a case in Cases, you can attach this trial to it here.');

  const unsave = h('button', { class: 'btn quiet', type: 'button' },
                   'Remove from my shortlist');
  const unsaveErr = h('span', { class: 'muted', role: 'alert' });
  unsave.addEventListener('click', async () => {
    unsaveErr.textContent = '';
    if (!await ui.confirmDialog({ title: 'Remove this trial from your shortlist?',
      body: 'Your private note and its case links for this trial are deleted too.',
      confirmText: 'Remove', danger: true })) return;
    try {
      await call(ctx, '/api/trials/saved/' + saved.id, { method: 'DELETE' });
      await loadSaved(state, view, ctx);
      renderDetail(state, view, ctx);
    } catch (e2) { unsaveErr.textContent = savedEntryMessage(e2); }
  });

  return h('div', { class: 'stack' },
    h('div', { class: 'cluster' }, h('h3', null, 'On my shortlist'), ui.badge('Saved', 'pass')),
    h('div', { class: 'field' }, h('span', null, 'Private note (only you can read it)'),
      note),
    h('div', { class: 'cluster' }, noteBtn, noteErr),
    h('div', { class: 'field' }, h('span', null, 'Attached to'), caseList),
    casePicker,
    caseErr,
    h('div', { class: 'cluster' }, unsave, unsaveErr));
}

function renderMine(state, view, ctx) {
  if (state.savedError) {
    view.mineView.replaceChildren(
      h('div', { class: 'card card-body' },
        isConsentBlock(state.savedError)
          ? h('p', { class: 'muted' }, degradeMessage(state.savedError))
          : ui.degraded(degradeMessage(state.savedError))));
    return;
  }
  if (!state.saved.length) {
    // nothing saved: nothing to download either, so no export buttons yet
    view.mineView.replaceChildren(
      ui.emptyState('No saved trials yet',
        'Open a trial under “Find trials” and press “Save to my shortlist”. Your notes on it stay private to you.',
        null));
    return;
  }
  const rows = state.saved.map((it) => {
    const trial = it.trial || {};
    // what is typed in one row survives the redraw another row's save makes (E41)
    const note = noteField(state, it.id, it.note, { class: 'textarea',
                                                    'aria-label': 'Note' });
    const noteBtn = h('button', { class: 'btn small', type: 'button' },
                      'Save note');
    const msg = h('span', { class: 'muted', role: 'alert' }, noteMsgFor(state, it.id));
    noteBtn.addEventListener('click', async () => {
      msg.textContent = '';
      const sent = note.value || '';
      try {
        await call(ctx, '/api/trials/saved/' + it.id,
                   { method: 'PATCH', body: { note: sent } });
        noteSaved(state, it.id, sent);
        await loadSaved(state, view, ctx);   // the redraw says "Note saved."
      } catch (e2) { msg.textContent = savedEntryMessage(e2); }
    });
    const rm = h('button', { class: 'btn small quiet', type: 'button' },
                 'Remove');
    rm.addEventListener('click', async () => {
      msg.textContent = '';
      if (!await ui.confirmDialog({ title: 'Remove this trial from your shortlist?',
        body: 'Your private note and its case links for this trial are deleted too.',
        confirmText: 'Remove', danger: true })) return;
      try {
        await call(ctx, '/api/trials/saved/' + it.id, { method: 'DELETE' });
        await loadSaved(state, view, ctx);   // the open trial is redrawn too (E41)
      } catch (e2) { msg.textContent = savedEntryMessage(e2); }
    });
    return h('div', { class: 'savedrow card card-body' },
      h('div', { class: 'head' },
        h('div', { class: 'cluster' },
          ui.badge(statusLabel(trial.status), statusTone(trial.status)),
          h('span', { class: 'chip' }, phaseLabel(trial.phase)),
          h('span', { class: 'muted' }, `Registry number ${it.nct_id}`)),
        rm),
      h('strong', null, trial.title || (it.in_catalog
        ? 'Title not listed' : 'This trial is no longer in the list on this server')),
      h('div', { class: 'field' },
        h('span', null, 'Private note (only you can read it)'), note),
      h('div', { class: 'cluster' }, noteBtn, msg),
      it.cases && it.cases.length
        ? h('div', { class: 'caselist cluster' },
            h('span', { class: 'muted' }, 'Attached to:'),
            ...it.cases.map((c) => h('span', { class: 'chip' }, caseName(state.cases, c))))
        : h('span', { class: 'muted' }, 'Not attached to a case'));
  });
  view.mineView.replaceChildren(
    h('p', { class: 'muted' },
      `${state.saved.length} saved trial${state.saved.length === 1 ? '' : 's'}. Your notes are stored encrypted and only you can read them. ` +
      INFO_LINE),
    ...rows, view.exportRow);
}
