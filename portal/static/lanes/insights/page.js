/* BALM Insights page (CONTRACT §8 addendum E11) — deterministic views over
 * the owner's own data: analyte trend charts (vanilla canvas, D6 sketch),
 * >2σ flags, med/problem co-occurrence, and consent-gated AI trend notes
 * that are annotation ONLY (banner always visible; numbers never from AI).
 * Kit classes only (E10: V4 via v4.css+balm.css); page.css is layout-only
 * scoped under .lane-insights. Kit imported RELATIVE so node --test
 * resolves it (visit/library convention). */
import { h, el, ui } from '../../kit/balm.js';
import {
  AI_BANNER, NOT_DIAGNOSIS, INTRO, STALE_NOTE, analyteRow, chartPoints, cooccurTable, consentMessage,
  degradeMessage, explainView, flagSentence, flagView, fmtDay, fmtVal, isConsentBlock,
  markView, pointRows, sourceChips, stalenessChip, statsRows,
} from './model.js';
import { computeScene, drawScene, themeFromDocument } from './chart.js';

const CSS_HREF = '/static/lanes/insights/page.css';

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

function initialState() {
  return {
    tab: 'trends',          // trends | flags | cooccur
    overview: null,
    analyte: null,          // {detail, explains}
    flags: null,
    cooccur: null,
    degraded: null,
    aiNote: null,           // degraded AI message shown near the button
    busy: false,
    explaining: new Set(),  // tests whose AI note is being written (one call each)
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await refreshOverview(state, ctx, view);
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
async function refreshOverview(state, ctx, view) {
  try {
    state.overview = await call(ctx, '/api/insights/overview');
    state.degraded = null;
  } catch (err) {
    state.overview = null;
    state.degraded = degradeMessage(err);
  }
  render(state, view, ctx);
}

async function openAnalyte(state, ctx, view, group) {
  try {
    const [detail, ex] = await Promise.all([
      call(ctx, `/api/insights/analytes/${encodeURIComponent(group)}`),
      call(ctx, `/api/insights/explains/${encodeURIComponent(group)}`),
    ]);
    state.analyte = { detail, explains: ex.explains || [] };
    state.aiNote = null;
    render(state, view, ctx);
    if (view.backBtn && typeof view.backBtn.focus === 'function') view.backBtn.focus();
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
}

async function loadFlags(state, ctx, view) {
  try {
    state.flags = await call(ctx, '/api/insights/flags');
  } catch (err) {
    state.flags = null;
    state.degraded = degradeMessage(err);
  }
  render(state, view, ctx);
}

async function loadCooccur(state, ctx, view) {
  try {
    state.cooccur = await call(ctx, '/api/insights/cooccurrence');
  } catch (err) {
    state.cooccur = null;
    state.degraded = degradeMessage(err);
  }
  render(state, view, ctx);
}

/* ------------------------------------------------------------------ view */
function setHidden(node, flag) {
  if (flag) node.setAttribute('hidden', '');
  else node.removeAttribute('hidden');
}

function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-insights stack' });

  const runBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Run analysis');
  runBtn.addEventListener('click', () => runAnalysis(state, ctx, view));
  view.runBtn = runBtn;

  root.appendChild(h('div', { class: 'page-head' },
    h('h1', null, 'Insights'),
    h('p', { class: 'sub' }, INTRO)));
  root.appendChild(h('div', { class: 'cluster v-actions' }, runBtn));

  view.statusBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.statusBox);

  view.degradedBox = h('div');
  root.appendChild(view.degradedBox);

  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const mk = (id, label) => {
    const b = h('button', { class: 'tab', type: 'button', role: 'tab',
      'aria-selected': id === state.tab ? 'true' : 'false' }, label);
    b.addEventListener('click', () => {
      state.tab = id;
      if (id === 'flags' && state.flags === null) loadFlags(state, ctx, view);
      if (id === 'cooccur' && state.cooccur === null) loadCooccur(state, ctx, view);
      render(state, view, ctx);
    });
    return b;
  };
  view.tabBtns = { trends: mk('trends', 'Trends'), flags: mk('flags', 'Flags'),
                   cooccur: mk('cooccur', 'Medications and conditions') };
  for (const k of ['trends', 'flags', 'cooccur']) tabs.appendChild(view.tabBtns[k]);
  root.appendChild(tabs);

  view.trendsPanel = h('section', { class: 'stack', role: 'tabpanel' });
  view.flagsPanel = h('section', { class: 'stack', role: 'tabpanel', hidden: '' });
  view.cooccurPanel = h('section', { class: 'stack', role: 'tabpanel', hidden: '' });
  root.appendChild(view.trendsPanel);
  root.appendChild(view.flagsPanel);
  root.appendChild(view.cooccurPanel);

  target.appendChild(root);
  view.root = root;
  render(state, view, ctx);
  return view;
}

function render(state, view, ctx) {
  el.clear(view.statusBox);
  el.clear(view.degradedBox);
  if (state.degraded) view.degradedBox.appendChild(ui.degraded(state.degraded));

  const ov = state.overview;
  if (ov) {
    const chips = sourceChips(ov);
    const reads = chips.filter((c) => !c.tone).map((c) => c.text);
    const st = stalenessChip(ov);
    if (st) view.statusBox.appendChild(ui.badge(st.text, st.tone));
    else if ((ov.analytes || []).length) {
      view.statusBox.appendChild(ui.badge('Not analysed yet. Press Run analysis.', 'hold'));
    }
    if (ov.open_flags > 0) {
      view.statusBox.appendChild(ui.badge(
        `${ov.open_flags} flag${ov.open_flags === 1 ? '' : 's'} to look at`, 'hold'));
    }
    for (const c of chips.filter((x) => x.tone)) {
      view.statusBox.appendChild(ui.badge(c.text, c.tone));
    }
    view.statusBox.appendChild(h('span', { class: 'muted' },
      `${reads.length ? `Looks at your ${reads.join(', ')}. ` : ''}${NOT_DIAGNOSIS}`));
  }

  for (const [k, b] of Object.entries(view.tabBtns)) {
    b.setAttribute('aria-selected', k === state.tab ? 'true' : 'false');
  }
  setHidden(view.trendsPanel, state.tab !== 'trends');
  setHidden(view.flagsPanel, state.tab !== 'flags');
  setHidden(view.cooccurPanel, state.tab !== 'cooccur');
  if (state.tab === 'trends') renderTrends(state, view, ctx);
  else if (state.tab === 'flags') renderFlags(state, view, ctx);
  else renderCooccur(state, view, ctx);
}

/* ---------------------------------------------------------------- trends */
function renderTrends(state, view, ctx) {
  const panel = view.trendsPanel;
  el.clear(panel);
  if (state.analyte) { renderAnalyteDetail(state, view, ctx, panel); return; }
  const ov = state.overview;
  const analytes = (ov && ov.analytes) || [];
  if (!analytes.length) {
    if (!ov) return;                       // the load failed: the banner above says so
    const labsOn = ov.sources && ov.sources.labs && ov.sources.labs.available;
    const go = labsOn ? h('a', { class: 'btn', href: '/app/labs', 'data-nav': '1' }, 'Go to Labs') : null;
    panel.appendChild(ui.emptyState(
      'No lab results to chart yet',
      labsOn
        ? 'Add your lab results in Labs. Each test then gets a chart here, and Run analysis checks them against your own history.'
        : 'The Labs card is not available on this server, so there is nothing to chart.',
      go));
    return;
  }
  for (const a of analytes) panel.appendChild(analyteCard(state, view, ctx, a));
}

function analyteCard(state, view, ctx, a) {
  const row = analyteRow(a);
  const node = h('button', {
    class: 'card v-analyte', type: 'button',
    'aria-label': row.aria,
  },
    h('div', { class: 'v-a-main stack' },
      h('strong', null, row.label),
      h('span', { class: 'muted' }, row.count)),
    h('div', { class: 'v-a-latest stack' },
      h('span', { class: 'num' }, row.latest),
      h('span', { class: 'muted' }, row.when || '')),
    row.badges.length
      ? h('div', { class: 'cluster' },
        row.badges.map((b) => ui.badge(b.text, b.tone || undefined)))
      : null,
  );
  node.addEventListener('click', () => openAnalyte(state, ctx, view, a.group));
  return node;
}

function renderAnalyteDetail(state, view, ctx, panel) {
  const { detail, explains } = state.analyte;
  const back = h('button', { class: 'btn btn-quiet', type: 'button' }, '← All lab tests');
  back.addEventListener('click', () => {
    state.analyte = null; render(state, view, ctx);
  });
  view.backBtn = back;

  const card = h('div', { class: 'card stack' },
    h('div', { class: 'cluster' },
      h('h2', { class: 'grow' }, detail.unit ? `${detail.name} (${detail.unit})` : detail.name),
      back));

  // chart (canvas if the host paints one) + ALWAYS the accessible table; a
  // result Labs still holds "To check" is in the table only (E41)
  const shown = chartPoints(detail.points);
  const canvas = h('canvas', {
    class: 'v-chart', width: '640', height: '280', role: 'img',
    'aria-label': `${detail.name} trend chart, ${shown.length} results; ` +
      'exact values in the table below',
  });
  const scene = computeScene(shown);
  let painted = false;
  if (typeof canvas.getContext === 'function') {
    try {
      const c2d = canvas.getContext('2d');
      if (c2d) { drawScene(c2d, scene, themeFromDocument(document)); painted = true; }
    } catch { /* host canvas unavailable — table below is the source of truth */ }
  }
  card.appendChild(h('div', { class: 'v-chart-wrap' + (painted ? '' : ' v-chart-off') },
    canvas));

  // stats
  const dl = h('dl', { class: 'v-stats' });
  for (const [k, v] of statsRows(detail.stats, detail.unit)) {
    dl.appendChild(h('div', { class: 'v-kv' },
      h('dt', { class: 'muted' }, k), h('dd', { class: 'num' }, v)));
  }
  card.appendChild(dl);

  // accessible data table (also the no-canvas fallback)
  const rows = pointRows(detail.points);
  const table = h('table', { class: 'table v-points' },
    h('thead', null, h('tr', null,
      h('th', { scope: 'col' }, 'Date'),
      h('th', { scope: 'col' }, 'Value'),
      h('th', { scope: 'col' }, 'Reference range'),
      h('th', { scope: 'col' }, 'Lab’s mark'))),
    h('tbody', null, rows.map((r) => {
      // E41: the Labs words and colours (a critical HH is "Very high", red)
      const mark = markView(r.flag, r.needsConfirm);
      return h('tr', null,
        h('td', null, r.date),
        h('td', { class: 'num' }, `${r.value}${r.unit ? ` ${r.unit}` : ''}`),
        h('td', { class: 'num' }, r.range),
        h('td', null, mark ? ui.badge(mark.text, mark.tone) : 'In range or not marked'));
    })));
  card.appendChild(table);
  panel.appendChild(card);

  // deterministic flags for this analyte
  if (detail.flags && detail.flags.length) {
    const fl = h('div', { class: 'stack' });
    for (const f of detail.flags) {
      fl.appendChild(h('div', { class: 'panel stack' },
        h('strong', null, flagSentence({ ...f, name: f.name || detail.name })),
        f.opened_at ? h('span', { class: 'muted' }, `Flagged for the result of ${fmtDay(f.opened_at)}`) : null));
    }
    panel.appendChild(h('div', { class: 'card stack' },
      h('h3', null, 'Flags on this test'), fl));
  }

  // AI annotation section
  const noteBox = h('div', { class: 'stack' });
  if (state.aiNote) noteBox.appendChild(ui.degraded(state.aiNote));
  // one AI call at a time per test: the button says it is working (E41)
  const writing = state.explaining.has(detail.group);
  const explainBtn = h('button', { class: 'btn', type: 'button', disabled: writing,
    'aria-busy': writing ? 'true' : null },
  writing ? 'Asking the AI…' : 'Ask the AI to describe this trend');
  explainBtn.addEventListener('click', () => explainTrend(state, ctx, view));
  panel.appendChild(h('div', { class: 'card stack' },
    h('h3', null, 'AI note on this trend'),
    h('p', { class: 'muted' }, 'BALM’s built-in AI can describe this trend in words. Its note is something to check with your clinician, not advice. '
      + 'The chart and numbers above always come from your own results, never from the AI.'),
    h('div', { class: 'cluster' }, explainBtn),
    noteBox));

  const exList = h('div', { class: 'stack' });
  if (!explains.length) {
    exList.appendChild(h('p', { class: 'muted' }, 'No AI notes saved for this test yet.'));
  }
  for (const e of explains.map(explainView)) {
    exList.appendChild(aiNoteCard(e, () => deleteNote(state, ctx, view, e.id)));
  }
  panel.appendChild(h('div', { class: 'card stack' }, h('h3', null, 'Saved AI notes'), exList));
}

function aiNoteCard(e, onDelete) {
  // visible banner + kit aiDraft wrapper (labels AI content, shows model);
  // E41: a note about results that changed since says so, and can be deleted
  const body = h('div', { class: 'stack' },
    h('p', { class: 'v-banner', role: 'note' }, `⚠ ${e.banner}`),
    e.stale ? h('p', null, ui.badge('Out of date', 'hold'), ` ${STALE_NOTE}`) : null,
    h('p', null, e.text),
    h('span', { class: 'muted' }, `Written ${e.created}`));
  const del = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Delete this note');
  del.addEventListener('click', onDelete);
  return h('div', { class: 'panel v-note' },
    ui.aiDraft(body, { model: e.model }),
    h('div', { class: 'cluster' }, del));
}

/* ----------------------------------------------------------------- flags */
function renderFlags(state, view, ctx) {
  const panel = view.flagsPanel;
  el.clear(panel);
  const data = state.flags;
  if (!data) {
    panel.appendChild(h('p', { class: 'muted' }, 'Loading flags…'));
    return;
  }
  if (data.stale) {
    panel.appendChild(ui.degraded(
      'Your records changed since the last analysis. Press Run analysis for up-to-date flags.'));
  }
  const flags = data.flags || [];
  if (!flags.length) {
    panel.appendChild(ui.emptyState('No flags',
      data.latest_run
        ? 'Nothing stood out against your own history in the last analysis.'
        : 'No analysis has been run yet. Press Run analysis to check your lab results against your own history.'));
    return;
  }
  for (const f of flags.map(flagView)) {
    const isOwner = true;
    const btn = f.state === 'open'
      ? h('button', { class: 'btn btn-quiet', type: 'button' }, 'Mark as handled')
      : h('button', { class: 'btn btn-quiet', type: 'button' }, 'Put back on my list');
    btn.addEventListener('click', () => toggleFlag(state, ctx, view, f.id,
      f.state === 'open' ? 'resolve' : 'reopen'));
    panel.appendChild(h('div', { class: 'card stack' + (f.state === 'resolved' ? ' v-resolved' : '') },
      h('div', { class: 'cluster' },
        h('strong', { class: 'grow' }, f.title),
        ui.badge(f.stateLabel, f.state === 'open' ? 'hold' : 'pass')),
      h('span', null, f.detail),
      f.opened ? h('span', { class: 'muted' }, `Flagged for the result of ${f.opened}`) : null,
      isOwner ? h('div', { class: 'cluster' }, btn) : null));
  }
}

/* --------------------------------------------------------------- co-occur */
function renderCooccur(state, view, ctx) {
  const panel = view.cooccurPanel;
  el.clear(panel);
  const data = state.cooccur;
  if (!data) {
    panel.appendChild(h('p', { class: 'muted' }, 'Loading…'));
    return;
  }
  const t = cooccurTable(data);
  panel.appendChild(h('p', { class: 'muted' }, t.note || ''));
  if (!t.rows.length) {
    panel.appendChild(ui.emptyState('No overlaps found',
      'When a condition in Records has a date that falls while you were taking a medication from Medications, the pair is listed here.'));
    return;
  }
  panel.appendChild(h('div', { class: 'card v-table-wrap' },
    h('table', { class: 'table' },
      h('thead', null, h('tr', null, t.head.map((x) => h('th', { scope: 'col' }, x)))),
      h('tbody', null, t.rows.map((r) => h('tr', null,
        r.map((cell) => h('td', null, cell))))))));
}

/* --------------------------------------------------------------- actions */
async function runAnalysis(state, ctx, view) {
  if (state.busy) return;
  state.busy = true;
  view.runBtn.setAttribute('disabled', '');
  try {
    const d = await call(ctx, '/api/insights/run', { method: 'POST', body: {} });
    ui.toast(d.new_flags
      ? `Analysis done: ${d.new_flags} new flag${d.new_flags === 1 ? '' : 's'}. See the Flags tab.`
      : 'Analysis done: no new flags.', d.new_flags ? 'hold' : 'pass');
    state.flags = null;
    state.cooccur = null;
    await refreshOverview(state, ctx, view);
  } catch (err) {
    if (isConsentBlock(err)) ui.toast(consentMessage(err.message), 'hold');
    else ui.toast(degradeMessage(err), 'fail');
  } finally {
    state.busy = false;
    view.runBtn.removeAttribute('disabled');
  }
}

async function toggleFlag(state, ctx, view, id, action) {
  try {
    await call(ctx, `/api/insights/flags/${id}/${action}`, { method: 'POST', body: {} });
    await loadFlags(state, ctx, view);
  } catch (err) {
    if (isConsentBlock(err)) ui.toast(consentMessage(err.message), 'hold');
    else ui.toast(degradeMessage(err), 'fail');
  }
}

function openGroup(state) {
  return state.analyte && state.analyte.detail ? state.analyte.detail.group : null;
}

async function explainTrend(state, ctx, view) {
  const { group, name } = state.analyte.detail;
  if (state.explaining.has(group)) return;       // one AI call at a time per test (E41)
  state.explaining.add(group);
  state.aiNote = null;
  render(state, view, ctx);
  try {
    const d = await call(ctx, '/api/insights/explain',
      { method: 'POST', body: { group } });
    // E41: the note joins the list of the test it is about, and only while
    // that test is the one open (another may have been opened meanwhile)
    if (openGroup(state) === group && d.explain
        && !state.analyte.explains.some((e) => e.id === d.explain.id)) {
      state.analyte.explains = [d.explain, ...state.analyte.explains];
    }
    ui.toast(`AI note on ${name} saved. Check it with your clinician.`, 'pass');
  } catch (err) {
    const said = isConsentBlock(err) ? consentMessage(err.message) : degradeMessage(err);
    // every failure is explained next to the button, where the person is looking;
    // when they have moved to another test, in a message that names this one
    if (openGroup(state) === group) state.aiNote = said;
    else ui.toast(`${name}: ${said}`, 'fail');
  } finally {
    state.explaining.delete(group);
    render(state, view, ctx);
  }
}

async function deleteNote(state, ctx, view, id) {
  if (!await ui.confirmDialog({
    title: 'Delete this AI note?',
    body: 'It is removed from this test and from your Timeline. This cannot be undone.',
    confirmText: 'Delete', danger: true,
  })) return;
  const drop = () => {
    if (state.analyte) state.analyte.explains = state.analyte.explains.filter((e) => e.id !== id);
    render(state, view, ctx);
  };
  try {
    await call(ctx, `/api/insights/explain/${encodeURIComponent(id)}`, { method: 'DELETE' });
    drop();
    ui.toast('AI note deleted.', 'pass');
  } catch (err) {
    if (err && err.status === 404) {          // already gone (another tab, another device)
      drop();
      ui.toast('That AI note was already deleted.', 'pass');
    } else {
      ui.toast(degradeMessage(err), 'fail');
    }
  }
}
