/* BALM Library page (CONTRACT §8 addendum E11) — a searchable index of
 * published medical papers plus the member's own shelf, over /api/library.
 *
 * Top of the page says what the Library is, that searches stay inside BALM,
 * and that papers are background reading, not advice. Two tabs:
 *   Search papers — search box, example searches, a three-step how-to until
 *     the first search, then one card per paper (title, journal and year,
 *     authors when the index has them, a short passage, Open / Save).
 *   Your shelf — saved papers with tags, encrypted notes and export.
 * Opening a paper shows its summary, topics, a citation to copy and similar
 * papers; each part loads on its own so a slow one never blocks the rest.
 *
 * Rules this file keeps:
 *  - The page draws at once. The index size (a ~10 s call) loads in the
 *    background and is decoration: if it fails, nothing on screen changes.
 *  - Every call has a deadline (model.DEADLINES). A slow or failed search
 *    shows one plain sentence and a Try again button; raw server messages,
 *    ids and status codes are never printed.
 *  - A consent wall is explained in plain words with a link to Account.
 * Kit classes only (E10: V4 via balm.css); page.css adds layout scoped
 * under .lane-library. Kit is imported with a RELATIVE specifier so
 * node --test can resolve it (see timeline page). */
import { h, el, ui } from '../../kit/balm.js';
import {
  COPY, DEADLINES, EXAMPLE_SEARCHES, SLOW_AFTER_MS,
  actionError, checkQuery, checkYear, consentCopy, corpusCount, docIdOf,
  errorKind, excerpt, exportMeta, filterItems, isNoteTooLong, leadText, metaLine,
  noteError, notesLabel, okDocId, parseTags, resultsSummary, savePayload,
  searchError, shelfItem, shortAuthors, tagCloud, withDeadline,
} from './model.js';

const CSS_HREF = '/static/lanes/library/page.css';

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

/* The live session of the mounted page (the shell mounts one at a time).
 * Everything a mount starts — requests, timers — hangs off its own session,
 * so a late answer for an old mount can never touch a new one. */
let current = null;

function stop(live) {
  live.on = false;
  for (const abort of [...live.aborts]) { try { abort(); } catch { /* gone */ } }
  live.aborts.clear();
  for (const t of live.timers) clearTimeout(t);
  live.timers.clear();
}

/* ---------------------------------------------------------------- state */
function initialState(live) {
  return {
    live,
    tab: 'search',            // 'search' | 'shelf'
    phase: 'intro',           // 'intro' | 'searching' | 'results' | 'error' | 'consent'
    hits: [], lastQuery: '',
    searchSeq: 0, pendingKey: null, searchAbort: null, slowTimer: null,
    items: [], shelfError: null, shelfLoaded: false,
    notes: {},                // notes[itemId] = [note, ...]
    openNotes: new Set(), openTags: new Set(),
    q: '', tag: '',
    corpus: null,             // papers in the index, when known
    literatureOff: false,     // the literature consent is known to be off
    saved: new Set(),         // doc ids saved during this visit
    paperStack: [],           // open papers: [{seed, docId}], last = showing
    paperSeq: 0, paperOrigin: 'search', paperTrigger: null, paperAborts: [],
    papers: new Map(),        // docId -> {doc, cites:{ama,bibtex}, similar}
  };
}

/* ---------------------------------------------------------------- mount */
async function mount(target, ctx) {
  if (current) stop(current);
  const live = { on: true, aborts: new Set(), timers: new Set() };
  current = live;
  ensureCss();
  const state = initialState(live);
  const view = build(target, state, ctx);
  // The index size is slow and optional: start it, never wait for it.
  view.stats = loadStats(state, ctx, view);
  // The shelf is the member's own rows in the local database (milliseconds).
  await loadShelf(state, ctx, view);
  return view;
}

function unmount() {
  if (current) stop(current);
  current = null;
}

/* ------------------------------------------------------------------ api */
/** Start one call with its deadline. -> {promise, abort}. The promise
 *  rejects with code 'client_timeout' when the deadline passes. */
function request(state, ctx, kind, path, opts) {
  const live = state.live;
  const own = typeof AbortController === 'function' ? new AbortController() : null;
  const abort = () => { if (own) { try { own.abort(); } catch { /* gone */ } } };
  const merged = Object.assign({}, opts);
  if (own) merged.signal = own.signal;
  live.aborts.add(abort);
  const ms = (ctx.deadlines && ctx.deadlines[kind]) || DEADLINES[kind];
  let started;
  try { started = ctx.api(path, merged); } catch (e) { started = Promise.reject(e); }
  const promise = withDeadline(started, ms, abort);
  const done = () => { live.aborts.delete(abort); };
  promise.then(done, done);
  return { promise, abort };
}

async function loadShelf(state, ctx, view) {
  try {
    const d = await request(state, ctx, 'write', '/api/library/items').promise;
    if (!state.live.on) return;
    state.items = d.items || [];
    state.shelfError = null;
  } catch (err) {
    if (!state.live.on || errorKind(err) === 'aborted') return;
    state.items = [];
    state.shelfError = err;
  }
  state.shelfLoaded = true;
  renderShelf(state, ctx, view);
}

function loadStats(state, ctx, view) {
  return request(state, ctx, 'stats', '/api/library/stats').promise.then((d) => {
    if (!state.live.on) return;
    const n = corpusCount(d);
    if (n) { state.corpus = n; view.lead.textContent = leadText(n); }
  }, (err) => {
    if (!state.live.on) return;
    // Only a consent wall matters here. Any other failure (slow service,
    // timeout, network) leaves the page exactly as it is: no count shown.
    if (errorKind(err) === 'consent-literature') {
      state.literatureOff = true;
      if (state.phase === 'intro') renderResultsArea(state, ctx, view);
    }
  });
}

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-library stack' });
  view.root = root;

  view.lead = h('span', { class: 'lib-lead-what' }, leadText(state.corpus));
  root.appendChild(h('div', { class: 'page-head lib-head' },
    h('h1', null, COPY.title),
    h('p', { class: 'lib-lead' }, view.lead, ' ', COPY.private),
    h('p', { class: 'lib-caution' }, COPY.notAdvice)));

  const tabSearch = h('button', {
    class: 'tab', type: 'button', role: 'tab', id: 'lib-tab-search',
    'aria-selected': 'true', 'aria-controls': 'lib-panel-search',
  }, 'Search papers');
  const tabShelf = h('button', {
    class: 'tab', type: 'button', role: 'tab', id: 'lib-tab-shelf',
    'aria-selected': 'false', 'aria-controls': 'lib-panel-shelf',
  }, COPY.shelfTitle);
  view.tabs = h('div', { class: 'tabs lib-tabs', role: 'tablist', 'aria-label': 'Library sections' },
    tabSearch, tabShelf);
  view.tabSearch = tabSearch;
  view.tabShelf = tabShelf;
  root.appendChild(view.tabs);

  view.searchPanel = h('section', {
    class: 'stack lib-panel', role: 'tabpanel', id: 'lib-panel-search', 'aria-labelledby': 'lib-tab-search',
  });
  view.shelfPanel = h('section', {
    class: 'stack lib-panel', role: 'tabpanel', id: 'lib-panel-shelf', 'aria-labelledby': 'lib-tab-shelf', hidden: true,
  });
  view.paperPanel = h('section', { class: 'stack lib-paper', 'aria-label': 'Paper', hidden: true });
  root.appendChild(view.searchPanel);
  root.appendChild(view.shelfPanel);
  root.appendChild(view.paperPanel);

  view.setTab = (which) => {
    state.tab = which === 'shelf' ? 'shelf' : 'search';
    if (state.tab === 'search' && state.phase === 'results') renderResultsArea(state, ctx, view);
    applyVisibility(state, view);
  };
  tabSearch.addEventListener('click', () => view.setTab('search'));
  tabShelf.addEventListener('click', () => view.setTab('shelf'));

  buildSearchPanel(state, ctx, view);
  buildShelfPanel(state, ctx, view);
  applyVisibility(state, view);

  target.appendChild(root);
  return view;
}

function setHidden(node, hidden) {
  if (hidden) node.setAttribute('hidden', ''); else node.removeAttribute('hidden');
}

/** One place decides what is on screen: an open paper replaces the tabs. */
function applyVisibility(state, view) {
  const paperOpen = state.paperStack.length > 0;
  view.tabSearch.setAttribute('aria-selected', state.tab === 'search' ? 'true' : 'false');
  view.tabShelf.setAttribute('aria-selected', state.tab === 'shelf' ? 'true' : 'false');
  setHidden(view.tabs, paperOpen);
  setHidden(view.searchPanel, paperOpen || state.tab !== 'search');
  setHidden(view.shelfPanel, paperOpen || state.tab !== 'shelf');
  setHidden(view.paperPanel, !paperOpen);
}

/* --------------------------------------------------------- search panel */
function buildSearchPanel(state, ctx, view) {
  const panel = view.searchPanel;
  el.clear(panel);

  view.input = h('input', {
    class: 'input lib-q', id: 'lib-q', type: 'search', autocomplete: 'off',
    maxlength: '300', placeholder: COPY.searchPlaceholder, 'aria-describedby': 'lib-q-hint',
  });
  view.go = h('button', { class: 'btn btn-primary lib-go', type: 'submit' }, 'Search');
  view.hint = h('p', { class: 'lib-hint muted', id: 'lib-q-hint' }, COPY.searchHint);

  view.year = h('input', {
    class: 'input lib-minyear', type: 'number', inputmode: 'numeric',
    min: '1900', max: '2100', placeholder: 'Any year',
  });
  view.k = h('select', { class: 'select lib-k' },
    h('option', { value: '5' }, '5'),
    h('option', { value: '10', selected: true }, '10'),
    h('option', { value: '25' }, '25'));
  view.options = h('details', { class: 'lib-options' },
    h('summary', null, 'Search options'),
    h('div', { class: 'lib-options-row' },
      h('label', { class: 'field' }, h('span', null, 'Published in or after (year)'), view.year),
      h('label', { class: 'field' }, h('span', null, 'Papers to show'), view.k)));

  const form = h('form', { class: 'lib-search', role: 'search', novalidate: true },
    h('label', { class: 'lib-search-label', for: 'lib-q' }, COPY.searchLabel),
    h('div', { class: 'lib-search-row' }, view.input, view.go),
    view.hint,
    view.options);
  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    runSearch(state, ctx, view, view.input.value);
  });
  view.form = form;
  panel.appendChild(form);

  const examples = h('div', { class: 'suggest lib-example-list' });
  for (const text of EXAMPLE_SEARCHES) {
    const b = h('button', { class: 'btn btn-quiet small lib-example', type: 'button' }, text);
    b.addEventListener('click', () => {
      view.input.value = text;
      runSearch(state, ctx, view, text);
    });
    examples.appendChild(b);
  }
  panel.appendChild(h('div', { class: 'lib-examples' },
    h('p', { class: 'lib-examples-label muted' }, COPY.examplesLabel), examples));

  view.status = h('p', { class: 'lib-status', role: 'status', 'aria-live': 'polite' });
  view.note = h('p', { class: 'lib-results-note muted' });
  view.results = h('div', { class: 'stack lib-results' });
  panel.appendChild(h('div', { class: 'lib-results-head' }, view.status, view.note));
  panel.appendChild(view.results);
  renderResultsArea(state, ctx, view);
}

function showHint(view, text, invalid) {
  view.hint.textContent = text;
  if (invalid) {
    view.hint.classList.add('lib-hint-bad');
    view.input.setAttribute('aria-invalid', 'true');
  } else {
    view.hint.classList.remove('lib-hint-bad');
    view.input.removeAttribute('aria-invalid');
  }
}

function clearSlowTimer(state) {
  if (state.slowTimer) {
    clearTimeout(state.slowTimer);
    state.live.timers.delete(state.slowTimer);
    state.slowTimer = null;
  }
}

async function runSearch(state, ctx, view, rawQuery) {
  const chk = checkQuery(rawQuery);
  if (!chk.ok) {
    // Caught here so an empty or one-letter search never becomes a request
    // (the server would answer 400 with a validator string).
    showHint(view, chk.message, true);
    view.input.focus();
    return;
  }
  const yr = checkYear(view.year.value);
  if (!yr.ok) {
    view.options.setAttribute('open', '');
    showHint(view, yr.message, true);
    view.year.focus();
    return;
  }
  showHint(view, COPY.searchHint, false);
  const k = Number(view.k.value) || 10;
  const key = `${chk.query}\n${k}\n${yr.year || ''}`;
  if (state.pendingKey === key) return; // this exact search is already running
  if (state.searchAbort) state.searchAbort(); // a new search replaces the old one

  const seq = ++state.searchSeq;
  const body = { query: chk.query, k };
  if (yr.year) body.min_year = yr.year;
  state.pendingKey = key;
  state.lastQuery = chk.query;
  state.phase = 'searching';
  renderResultsArea(state, ctx, view);
  clearSlowTimer(state);
  state.slowTimer = setTimeout(() => {
    if (state.live.on && seq === state.searchSeq && state.phase === 'searching') {
      view.status.textContent = COPY.searchingSlow;
    }
  }, (ctx.deadlines && ctx.deadlines.slow) || SLOW_AFTER_MS);
  state.live.timers.add(state.slowTimer);

  const req = request(state, ctx, 'search', '/api/library/search', { method: 'POST', body });
  state.searchAbort = req.abort;
  try {
    const d = await req.promise;
    if (!state.live.on || seq !== state.searchSeq) return;
    state.hits = (d && d.hits) || [];
    state.literatureOff = false;
    state.phase = 'results';
  } catch (err) {
    if (!state.live.on || seq !== state.searchSeq) return;
    const kind = errorKind(err);
    if (kind === 'aborted') { state.phase = 'intro'; }
    else if (kind === 'consent-literature') { state.literatureOff = true; state.phase = 'consent'; }
    else { state.phase = 'error'; state.searchFailure = searchError(err); }
    state.hits = [];
  } finally {
    if (seq === state.searchSeq) {
      state.pendingKey = null;
      state.searchAbort = null;
      clearSlowTimer(state);
    }
  }
  renderResultsArea(state, ctx, view);
}

/** Everything under the search box: intro, progress, results, or a notice. */
function renderResultsArea(state, ctx, view) {
  const box = view.results;
  el.clear(box);
  box.removeAttribute('aria-busy');
  view.status.textContent = '';
  view.note.textContent = '';

  if (state.phase === 'searching') {
    view.status.textContent = COPY.searching;
    box.setAttribute('aria-busy', 'true');
    for (let i = 0; i < 3; i++) {
      box.appendChild(h('div', { class: 'card skeleton lib-skel', 'aria-hidden': 'true' }, 'loading'));
    }
    return;
  }
  if (state.phase === 'consent' || (state.phase === 'intro' && state.literatureOff)) {
    box.appendChild(consentNotice('literature'));
    return;
  }
  if (state.phase === 'error') {
    const f = state.searchFailure || searchError(null);
    const node = h('div', { class: 'lib-error stack' }, ui.degraded(f.text));
    if (f.retry) {
      const again = h('button', { class: 'btn lib-retry', type: 'button' }, 'Try again');
      again.addEventListener('click', () => runSearch(state, ctx, view, state.lastQuery));
      node.appendChild(h('div', { class: 'cluster' }, again));
    }
    box.appendChild(node);
    return;
  }
  if (state.phase === 'results') {
    if (!state.hits.length) {
      box.appendChild(ui.emptyState(`No papers matched “${state.lastQuery}”`,
        'Try different or fewer words. The Library does not hold every paper, so some topics are not covered.'));
      return;
    }
    view.status.textContent = resultsSummary(state.hits.length, state.lastQuery);
    view.note.textContent = COPY.notAdviceShort;
    for (const hit of state.hits) box.appendChild(paperCard(state, ctx, view, hit));
    return;
  }
  box.appendChild(introPanel());
}

function introPanel() {
  const steps = h('ol', { class: 'lib-steps' });
  for (const [name, text] of COPY.steps) {
    steps.appendChild(h('li', null, h('strong', null, name), h('span', null, text)));
  }
  return h('section', { class: 'panel lib-intro' },
    h('h2', null, COPY.howTitle),
    steps);
}

function consentNotice(scope) {
  const c = consentCopy(scope);
  return h('div', { class: 'callout human lib-consent', role: 'note' },
    h('h3', null, c.title),
    h('p', null, c.body),
    h('div', { class: 'cluster' },
      h('a', { class: 'btn', href: '/app/account', 'data-nav': '1' }, c.action)));
}

/* ------------------------------------------------------------ paper card */
/** One paper in a list (search results, similar papers). */
function paperCard(state, ctx, view, hit, { push = false } = {}) {
  const docId = docIdOf(hit);
  const canOpen = okDocId(docId);
  const open = (trigger) => openPaper(state, ctx, view, hit, { trigger, push });

  const title = h('button', { class: 'lib-hit-title', type: 'button' }, hit.title || 'Untitled paper');
  if (canOpen) title.addEventListener('click', () => open(title));
  else title.setAttribute('disabled', '');

  const by = [shortAuthors(hit.authors), metaLine(hit)].filter(Boolean).join(' · ');
  const passage = excerpt(hit.snippet);
  const actions = h('div', { class: 'lib-actions cluster' });
  if (canOpen) {
    const openBtn = h('button', { class: 'btn small lib-open', type: 'button' }, 'Open paper');
    openBtn.addEventListener('click', () => open(openBtn));
    actions.appendChild(openBtn);
    actions.appendChild(saveButton(state, ctx, view, hit));
  }
  return h('article', { class: 'card lib-hit' },
    h('div', { class: 'card-body' },
      h('h3', { class: 'lib-hit-head' }, title),
      by ? h('p', { class: 'lib-meta muted' }, by) : null,
      passage ? h('p', { class: 'lib-snippet' }, passage) : null,
      actions));
}

function saveButton(state, ctx, view, paper) {
  const docId = docIdOf(paper);
  const b = h('button', { class: 'btn small lib-save', type: 'button' });
  const paint = () => {
    const on = state.saved.has(docId) || Boolean(shelfItem(state.items, docId));
    b.textContent = on ? 'On your shelf' : 'Save to shelf';
    if (on) b.setAttribute('disabled', ''); else b.removeAttribute('disabled');
  };
  paint();
  b.addEventListener('click', async () => {
    b.setAttribute('disabled', '');
    b.textContent = 'Saving…';
    try {
      await request(state, ctx, 'write', '/api/library/items', {
        method: 'POST', body: savePayload(paper),
      }).promise;
      if (!state.live.on) return;
      state.saved.add(docId);
      paint();
      ui.toast('Saved to your shelf', 'pass');
      await loadShelf(state, ctx, view);
    } catch (err) {
      if (!state.live.on || errorKind(err) === 'aborted') return;
      if (err && err.status === 400 && err.message === 'already saved') {
        state.saved.add(docId);
        paint();
        ui.toast('That paper is already on your shelf', 'hold');
        return;
      }
      paint();
      ui.toast(actionError(err, 'save that paper'), 'fail');
    }
  });
  return b;
}

/* ----------------------------------------------------------- open paper */
function openPaper(state, ctx, view, seed, { trigger = null, push = false } = {}) {
  const docId = docIdOf(seed);
  if (!okDocId(docId)) { ui.toast('That paper cannot be opened.', 'hold'); return; }
  if (push && state.paperStack.length) {
    state.paperStack.push({ seed, docId });
  } else {
    state.paperStack = [{ seed, docId }];
    state.paperOrigin = state.tab;
    state.paperTrigger = trigger;
    const scroller = scrollerOf(view);
    state.paperScroll = scroller ? scroller.scrollTop : null;
  }
  showPaper(state, ctx, view);
}

/** The shell's scrolling stage (absent in tests and bare mounts). */
function scrollerOf(view) {
  return typeof view.root.closest === 'function' ? view.root.closest('.stage-portal') : null;
}

function closePaper(state, ctx, view) {
  for (const abort of state.paperAborts) abort();
  state.paperAborts = [];
  state.paperSeq++;
  state.paperStack.pop();
  if (state.paperStack.length) { showPaper(state, ctx, view); return; }
  el.clear(view.paperPanel);
  view.setTab(state.paperOrigin);
  // Back where the reader was: same place in the list, focus on what they opened.
  const scroller = scrollerOf(view);
  if (scroller && typeof state.paperScroll === 'number') scroller.scrollTop = state.paperScroll;
  state.paperScroll = null;
  const t = state.paperTrigger;
  state.paperTrigger = null;
  if (t && typeof t.focus === 'function' && t.isConnected !== false) t.focus({ preventScroll: true });
}

function showPaper(state, ctx, view) {
  const top = state.paperStack[state.paperStack.length - 1];
  const { seed, docId } = top;
  for (const abort of state.paperAborts) abort();
  state.paperAborts = [];
  const seq = ++state.paperSeq;
  const fresh = () => state.live.on && seq === state.paperSeq;
  if (!state.papers.has(docId)) state.papers.set(docId, { doc: null, cites: {}, similar: null });
  const cache = state.papers.get(docId);
  const saved = shelfItem(state.items, docId);

  const backLabel = state.paperStack.length > 1 ? '← Back to the previous paper'
    : state.paperOrigin === 'shelf' ? '← Back to your shelf' : '← Back to results';
  const back = h('button', { class: 'btn btn-quiet lib-back', type: 'button' }, backLabel);
  back.addEventListener('click', () => closePaper(state, ctx, view));

  const titleEl = h('h2', { class: 'lib-paper-title' }, seed.title || 'Untitled paper');
  const metaEl = h('p', { class: 'lib-meta muted' });
  const topicsEl = h('div', { class: 'lib-topics cluster', hidden: true });
  const summaryEl = h('section', { class: 'lib-summary stack' });
  const citeEl = h('section', { class: 'panel lib-citebox stack' });
  const similarEl = h('section', { class: 'lib-similar stack' });

  /* ---- what we know: the list entry now, the full record when it lands */
  const paintDoc = () => {
    const doc = cache.doc;
    const src = {
      title: (doc && doc.title) || seed.title,
      journal: (doc && doc.journal) || seed.journal,
      year: (doc && doc.year) || seed.year,
      authors: (doc && doc.authors && doc.authors.length) ? doc.authors : seed.authors,
    };
    titleEl.textContent = src.title || 'Untitled paper';
    const by = [shortAuthors(src.authors, 6), metaLine(src)].filter(Boolean).join(' · ');
    metaEl.textContent = by;
    setHidden(metaEl, !by);
    el.clear(topicsEl);
    const topics = (doc && Array.isArray(doc.topics)) ? doc.topics : [];
    setHidden(topicsEl, !topics.length);
    if (topics.length) {
      topicsEl.appendChild(h('span', { class: 'lib-topics-label muted' }, 'Topics'));
      for (const t of topics) topicsEl.appendChild(h('span', { class: 'chip' }, t));
    }
  };

  const paintSummary = (problem) => {
    el.clear(summaryEl);
    summaryEl.appendChild(h('h3', null, 'Summary'));
    const doc = cache.doc;
    const passage = String(seed.snippet || '').trim();
    if (doc && doc.abstract) {
      summaryEl.appendChild(h('p', { class: 'lib-abstract' }, doc.abstract));
      if (doc.abstract_partial) summaryEl.appendChild(h('p', { class: 'muted' }, COPY.summaryPartial));
      return;
    }
    if (!doc && !problem) {
      summaryEl.appendChild(h('p', { class: 'muted', role: 'status' }, 'Loading the summary…'));
      return;
    }
    if (problem === 'consent-literature') {
      summaryEl.appendChild(consentNotice('literature'));
    } else if (problem) {
      const again = h('button', { class: 'btn small', type: 'button' }, 'Try again');
      again.addEventListener('click', () => { paintSummary(null); loadDoc(); });
      summaryEl.appendChild(h('p', { class: 'muted' },
        problem === 'timeout' ? 'The summary is taking too long to load.' : 'The summary could not be loaded right now.'));
      summaryEl.appendChild(h('div', { class: 'cluster' }, again));
    } else {
      summaryEl.appendChild(h('p', { class: 'muted' }, COPY.noSummary));
    }
    if (passage) {
      summaryEl.appendChild(h('h3', null, 'A passage from this paper'));
      summaryEl.appendChild(h('p', { class: 'lib-abstract' }, passage));
    }
  };

  /* ---- citation: plain text first; BibTeX one click away */
  let citeFmt = 'ama';
  const citePre = h('pre', { class: 'lib-cite' });
  const copyBtn = h('button', { class: 'btn small lib-copy', type: 'button' }, 'Copy citation');
  const fmtBtn = h('button', { class: 'btn btn-quiet small lib-cite-format', type: 'button' });
  const citeText = () => cache.cites[citeFmt]
    || (saved && saved[citeFmt === 'ama' ? 'citation_ama' : 'citation_bibtex']) || '';
  const paintCite = (state_) => {
    const text = citeText();
    fmtBtn.textContent = citeFmt === 'ama' ? 'Show as BibTeX' : 'Show as plain text';
    if (text) {
      citePre.textContent = text;
      copyBtn.removeAttribute('disabled');
    } else {
      citePre.textContent = state_ === 'loading' ? 'Loading the citation…'
        : state_ === 'consent' ? 'Citations need literature search to be switched on.'
          : 'The citation could not be loaded. Try again in a moment.';
      copyBtn.setAttribute('disabled', '');
    }
  };
  copyBtn.addEventListener('click', async () => {
    const text = citeText();
    if (!text) return;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        ui.toast('Citation copied', 'pass');
        return;
      }
    } catch { /* fall through to the manual hint */ }
    ui.toast('Copying is not available here. Select the citation text and copy it by hand.', 'hold');
  });
  fmtBtn.addEventListener('click', () => {
    citeFmt = citeFmt === 'ama' ? 'bibtex' : 'ama';
    if (citeText()) paintCite('ready'); else loadCite();
  });
  citeEl.appendChild(h('h3', null, 'Cite this paper'));
  citeEl.appendChild(citePre);
  citeEl.appendChild(h('div', { class: 'cluster' }, copyBtn, fmtBtn));

  /* ---- similar papers: the slow part, on its own */
  const paintSimilar = (problem) => {
    el.clear(similarEl);
    similarEl.removeAttribute('aria-busy');
    // With literature search off the summary already says why: no empty heading.
    setHidden(similarEl, problem === 'consent-literature');
    similarEl.appendChild(h('h3', null, 'Similar papers'));
    if (problem === 'loading') {
      similarEl.setAttribute('aria-busy', 'true');
      similarEl.appendChild(h('p', { class: 'muted', role: 'status' }, 'Finding similar papers. This can take a few seconds.'));
      similarEl.appendChild(h('div', { class: 'card skeleton lib-skel', 'aria-hidden': 'true' }, 'loading'));
      return;
    }
    if (problem === 'consent-literature') return; // the summary already explains it
    if (problem) {
      const again = h('button', { class: 'btn small', type: 'button' }, 'Try again');
      again.addEventListener('click', () => loadSimilar());
      similarEl.appendChild(h('p', { class: 'muted' },
        problem === 'timeout' ? 'Finding similar papers is taking too long.' : 'Similar papers could not be loaded right now.'));
      similarEl.appendChild(h('div', { class: 'cluster' }, again));
      return;
    }
    const list = (cache.similar || []).filter((s) => docIdOf(s) !== docId);
    if (!list.length) {
      similarEl.appendChild(h('p', { class: 'muted' }, 'No similar papers were found.'));
      return;
    }
    for (const s of list) similarEl.appendChild(paperCard(state, ctx, view, s, { push: true }));
  };

  /* ---- loaders (each guarded: a closed or replaced paper ignores them) */
  const start = (kind, path, opts) => {
    const req = request(state, ctx, kind, path, opts);
    state.paperAborts.push(req.abort);
    return req.promise;
  };
  const enc = encodeURIComponent(docId);
  const loadDoc = async () => {
    try {
      const d = await start('doc', `/api/library/doc/${enc}`);
      if (!fresh()) return;
      cache.doc = (d && d.doc) || {};
      paintDoc();
      paintSummary(null);
    } catch (err) {
      if (!fresh() || errorKind(err) === 'aborted') return;
      paintSummary(errorKind(err));
    }
  };
  const loadCite = async () => {
    const fmt = citeFmt;
    paintCite('loading');
    try {
      const d = await start('cite', `/api/library/cite/${enc}?format=${fmt}`);
      if (!fresh()) return;
      if (d && typeof d.citation === 'string') cache.cites[fmt] = d.citation;
      if (fmt === citeFmt) paintCite('ready');
    } catch (err) {
      if (!fresh() || errorKind(err) === 'aborted') return;
      if (fmt === citeFmt) paintCite(errorKind(err) === 'consent-literature' ? 'consent' : 'failed');
    }
  };
  const loadSimilar = async () => {
    paintSimilar('loading');
    try {
      const d = await start('similar', '/api/library/similar', { method: 'POST', body: { doc_id: docId, k: 5 } });
      if (!fresh()) return;
      cache.similar = (d && d.hits) || [];
      paintSimilar(null);
    } catch (err) {
      if (!fresh() || errorKind(err) === 'aborted') return;
      paintSimilar(errorKind(err));
    }
  };

  paintDoc();
  paintSummary(null);
  paintCite(citeText() ? 'ready' : 'loading');
  paintSimilar(cache.similar ? null : 'loading');

  el.clear(view.paperPanel);
  view.paperPanel.appendChild(h('div', { class: 'cluster' }, back));
  view.paperPanel.appendChild(h('article', { class: 'card lib-paper-card' },
    h('div', { class: 'card-body stack' },
      titleEl, metaEl,
      h('div', { class: 'lib-actions cluster' }, saveButton(state, ctx, view, {
        doc_id: docId, title: seed.title, journal: seed.journal, year: seed.year,
        authors: seed.authors, snippet: seed.snippet, score: seed.score,
      })),
      topicsEl, summaryEl, citeEl)));
  view.paperPanel.appendChild(similarEl);
  applyVisibility(state, view);
  if (typeof view.paperPanel.scrollIntoView === 'function') view.paperPanel.scrollIntoView({ block: 'start' });
  back.focus({ preventScroll: true });

  if (!cache.doc) loadDoc();
  if (!citeText()) loadCite();
  if (!cache.similar) loadSimilar();
}

/* ---------------------------------------------------------- shelf panel */
function buildShelfPanel(state, ctx, view) {
  const panel = view.shelfPanel;
  el.clear(panel);
  panel.appendChild(h('div', { class: 'lib-shelf-head' },
    h('h2', null, COPY.shelfTitle),
    h('p', { class: 'muted' }, COPY.shelfLead)));

  view.filter = h('input', {
    class: 'input lib-lq', type: 'search', autocomplete: 'off',
    placeholder: 'Filter by title, journal or tag', 'aria-label': 'Filter your shelf',
  });
  view.filter.addEventListener('input', () => {
    state.q = view.filter.value || '';
    renderShelfList(state, ctx, view);
  });
  view.exports = h('div', { class: 'cluster lib-exports' },
    h('span', { class: 'muted' }, 'Export your list'),
    h('a', { class: 'btn small', href: exportMeta('ama').href, download: exportMeta('ama').name }, 'As plain text'),
    h('a', { class: 'btn small', href: exportMeta('bibtex').href, download: exportMeta('bibtex').name }, 'As BibTeX'));
  view.shelfBar = h('div', { class: 'lib-shelf-bar' }, view.filter, view.exports);
  panel.appendChild(view.shelfBar);

  view.tagBar = h('div', { class: 'cluster lib-tags', role: 'group', 'aria-label': 'Filter by tag' });
  panel.appendChild(view.tagBar);
  view.shelfList = h('div', { class: 'stack lib-items' });
  panel.appendChild(view.shelfList);
  renderShelf(state, ctx, view);
}

function renderShelf(state, ctx, view) {
  if (!view.shelfList) return;
  const n = state.items.length;
  view.tabShelf.textContent = n ? `${COPY.shelfTitle} (${n})` : COPY.shelfTitle;
  setHidden(view.shelfBar, !n);

  el.clear(view.tagBar);
  const cloud = tagCloud(state.items);
  if (state.tag && !cloud.some((c) => c.tag === state.tag)) state.tag = '';
  setHidden(view.tagBar, !cloud.length);
  if (cloud.length) {
    const all = h('button', { class: 'chip', type: 'button', 'aria-pressed': state.tag ? 'false' : 'true' }, 'All');
    all.addEventListener('click', () => { state.tag = ''; renderShelf(state, ctx, view); });
    view.tagBar.appendChild(all);
    for (const { tag, n: count } of cloud) {
      const chip = h('button', {
        class: 'chip', type: 'button', 'aria-pressed': state.tag === tag ? 'true' : 'false',
      }, `${tag} (${count})`);
      chip.addEventListener('click', () => {
        state.tag = state.tag === tag ? '' : tag;
        renderShelf(state, ctx, view);
      });
      view.tagBar.appendChild(chip);
    }
  }
  renderShelfList(state, ctx, view);
}

function renderShelfList(state, ctx, view) {
  const list = view.shelfList;
  el.clear(list);
  if (state.shelfError) {
    if (errorKind(state.shelfError).startsWith('consent-')) {
      list.appendChild(consentNotice('store'));
      return;
    }
    const again = h('button', { class: 'btn', type: 'button' }, 'Try again');
    again.addEventListener('click', () => loadShelf(state, ctx, view));
    list.appendChild(h('div', { class: 'lib-error stack' },
      ui.degraded('Your shelf could not be loaded. ' + actionError(state.shelfError, 'load your shelf')),
      h('div', { class: 'cluster' }, again)));
    return;
  }
  if (!state.shelfLoaded) {
    list.appendChild(h('div', { class: 'card skeleton lib-skel', 'aria-hidden': 'true' }, 'loading'));
    return;
  }
  if (!state.items.length) {
    const go = h('button', { class: 'btn', type: 'button' }, 'Search papers');
    go.addEventListener('click', () => { view.setTab('search'); view.input.focus(); });
    list.appendChild(ui.emptyState(COPY.shelfEmptyTitle, COPY.shelfEmptyBody, go));
    return;
  }
  const items = filterItems(state.items, { q: state.q, tag: state.tag });
  if (!items.length) {
    list.appendChild(ui.emptyState('Nothing on your shelf matches',
      'Clear the filter or choose “All” to see every saved paper.'));
    return;
  }
  if (state.q || state.tag) {
    list.appendChild(h('p', { class: 'muted lib-shelf-count' },
      `Showing ${items.length} of ${state.items.length} saved papers`));
  }
  for (const it of items) list.appendChild(itemCard(state, ctx, view, it));
}

function itemCard(state, ctx, view, item) {
  const name = item.title || 'Untitled paper';
  const title = h('button', { class: 'lib-hit-title', type: 'button' }, name);
  const openIt = (trigger) => openPaper(state, ctx, view, item, { trigger });
  title.addEventListener('click', () => openIt(title));

  const by = [shortAuthors(item.authors), metaLine(item),
    item.created ? `Saved ${ui.fmtDate(String(item.created).slice(0, 10))}` : '']
    .filter(Boolean).join(' · ');
  const tags = (item.tags || []).length
    ? h('div', { class: 'cluster lib-item-tags' }, item.tags.map((t) => h('span', { class: 'chip' }, t)))
    : null;

  /* ---- tags editor (closed until asked for) */
  const tagInput = h('input', {
    class: 'input lib-taginput', type: 'text', value: (item.tags || []).join(', '),
    'aria-label': `Tags for ${name}`, placeholder: 'For example: follow-up, heart',
  });
  const tagSave = h('button', { class: 'btn small', type: 'button' }, 'Save tags');
  const tagCancel = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Cancel');
  const tagEdit = h('div', { class: 'lib-tagedit stack', hidden: !state.openTags.has(item.id) },
    h('div', { class: 'lib-tagedit-row' }, tagInput, tagSave, tagCancel),
    h('p', { class: 'muted lib-hint' }, 'Separate tags with commas. Use letters, numbers and dashes, with no spaces inside a tag.'));
  const tagsBtn = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Edit tags');
  tagsBtn.addEventListener('click', () => {
    const open = tagEdit.hasAttribute('hidden');
    setHidden(tagEdit, !open);
    if (open) { state.openTags.add(item.id); tagInput.focus(); } else state.openTags.delete(item.id);
  });
  tagCancel.addEventListener('click', () => { setHidden(tagEdit, true); state.openTags.delete(item.id); });
  tagSave.addEventListener('click', async () => {
    const { tags: parsed, bad } = parseTags(tagInput.value == null ? tagInput.getAttribute('value') : tagInput.value);
    if (bad.length) { ui.toast(`“${bad[0]}” cannot be used as a tag. Use letters, numbers and dashes.`, 'hold'); return; }
    try {
      await request(state, ctx, 'write', `/api/library/items/${item.id}`, {
        method: 'PATCH', body: { tags: parsed },
      }).promise;
      if (!state.live.on) return;
      state.openTags.delete(item.id);
      ui.toast('Tags saved', 'pass');
      await loadShelf(state, ctx, view);
    } catch (err) {
      if (!state.live.on || errorKind(err) === 'aborted') return;
      ui.toast(actionError(err, 'save those tags'), 'fail');
    }
  });

  /* ---- notes (closed until asked for; reopened after a reload) */
  const notesBox = h('div', { class: 'stack lib-notesbox', hidden: true });
  const notesBtn = h('button', { class: 'btn small', type: 'button' },
    notesLabel(state.notes[item.id] ? state.notes[item.id].length : item.note_count));
  const showNotes = async () => {
    setHidden(notesBox, false);
    state.openNotes.add(item.id);
    if (!state.notes[item.id]) {
      el.clear(notesBox);
      notesBox.appendChild(h('p', { class: 'muted', role: 'status' }, 'Loading your notes…'));
      await loadNotes(state, ctx, item.id);
      if (!state.live.on) return;
    }
    renderNotes(state, ctx, view, item, notesBox, notesBtn);
  };
  notesBtn.addEventListener('click', () => {
    if (notesBox.hasAttribute('hidden')) { showNotes(); return; }
    setHidden(notesBox, true);
    state.openNotes.delete(item.id);
  });
  if (state.openNotes.has(item.id)) showNotes();

  const openBtn = h('button', { class: 'btn small lib-open', type: 'button' }, 'Open paper');
  openBtn.addEventListener('click', () => openIt(openBtn));

  const del = h('button', { class: 'btn btn-danger small', type: 'button' }, 'Remove');
  del.addEventListener('click', async () => {
    const okGo = await ui.confirmDialog({
      title: 'Remove this paper from your shelf?',
      body: `“${name}” and the notes you wrote on it will be deleted. This cannot be undone.`,
      confirmText: 'Remove', danger: true,
    });
    if (!okGo) return;
    try {
      await request(state, ctx, 'write', `/api/library/items/${item.id}`, { method: 'DELETE' }).promise;
      if (!state.live.on) return;
      state.saved.delete(item.doc_id);
      state.openNotes.delete(item.id);
      state.openTags.delete(item.id);
      delete state.notes[item.id];
      ui.toast('Removed from your shelf', 'pass');
      await loadShelf(state, ctx, view);
    } catch (err) {
      if (!state.live.on || errorKind(err) === 'aborted') return;
      ui.toast(actionError(err, 'remove that paper'), 'fail');
    }
  });

  return h('article', { class: 'card lib-item' },
    h('div', { class: 'card-body' },
      h('h3', { class: 'lib-hit-head' }, title),
      by ? h('p', { class: 'lib-meta muted' }, by) : null,
      tags,
      h('div', { class: 'lib-actions cluster' }, openBtn, notesBtn, tagsBtn, del),
      tagEdit,
      notesBox));
}

async function loadNotes(state, ctx, itemId) {
  try {
    const d = await request(state, ctx, 'write', `/api/library/items/${itemId}/notes`).promise;
    state.notes[itemId] = d.notes || [];
  } catch (err) {
    if (!state.live.on || errorKind(err) === 'aborted') return;
    state.notes[itemId] = [];
    ui.toast(actionError(err, 'load your notes'), 'fail');
  }
}

function renderNotes(state, ctx, view, item, box, notesBtn) {
  el.clear(box);
  const list = state.notes[item.id] || [];
  const repaint = async () => {
    await loadNotes(state, ctx, item.id);
    if (!state.live.on) return;
    item.note_count = (state.notes[item.id] || []).length;
    renderNotes(state, ctx, view, item, box, notesBtn);
  };
  notesBtn.textContent = notesLabel(list.length);

  if (!list.length) box.appendChild(h('p', { class: 'muted' }, 'No notes on this paper yet.'));
  for (const n of list) box.appendChild(noteRow(state, ctx, item, n, repaint));

  // No maxlength on the note boxes (ERRATA E41): a browser cuts a paste at
  // maxlength without a word, and the first 20,000 characters of a longer
  // note were then saved with "Note saved". A note over the limit is stopped
  // below instead: nothing is sent, the text stays in the box, a sentence
  // says why.
  const input = h('textarea', {
    class: 'textarea lib-noteinput', rows: '3',
    'aria-label': `New note on ${item.title || 'this paper'}`,
    placeholder: 'Write a note about this paper. Only you can read it.',
  });
  const add = h('button', { class: 'btn small', type: 'button' }, 'Add note');
  add.addEventListener('click', async () => {
    const body = String(input.value || '').trim();
    if (!body) { ui.toast('Write something first, then choose Add note.', 'hold'); input.focus(); return; }
    if (isNoteTooLong(body)) { ui.toast(COPY.noteTooLong, 'hold'); input.focus(); return; }
    add.setAttribute('disabled', '');
    try {
      await request(state, ctx, 'write', `/api/library/items/${item.id}/notes`, {
        method: 'POST', body: { body },
      }).promise;
      if (!state.live.on) return;
      ui.toast('Note saved', 'pass');
      await repaint();
    } catch (err) {
      if (!state.live.on || errorKind(err) === 'aborted') return;
      add.removeAttribute('disabled');
      ui.toast(noteError(err), 'fail');
    }
  });
  box.appendChild(h('div', { class: 'stack lib-noteform' }, input, h('div', { class: 'cluster' }, add)));
}

function noteRow(state, ctx, item, n, repaint) {
  const body = h('div', { class: 'lib-notebody' }, h('p', null, n.body));
  const day = (iso) => ui.fmtDate(String(iso).slice(0, 10));
  const when = n.updated && n.updated !== n.created ? `Edited ${day(n.updated)}` : (n.created ? day(n.created) : '');
  const edit = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Edit');
  const del = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Delete');
  del.addEventListener('click', async () => {
    const okGo = await ui.confirmDialog({
      title: 'Delete this note?', body: 'The note will be deleted. This cannot be undone.',
      confirmText: 'Delete', danger: true,
    });
    if (!okGo) return;
    try {
      await request(state, ctx, 'write', `/api/library/notes/${n.id}`, { method: 'DELETE' }).promise;
      if (!state.live.on) return;
      ui.toast('Note deleted', 'pass');
      await repaint();
    } catch (err) {
      if (!state.live.on || errorKind(err) === 'aborted') return;
      ui.toast(actionError(err, 'delete that note'), 'fail');
    }
  });
  edit.addEventListener('click', () => {
    const ta = h('textarea', { class: 'textarea lib-noteedit', rows: '3', 'aria-label': 'Edit note' }, n.body);
    const save = h('button', { class: 'btn small', type: 'button' }, 'Save note');
    const cancel = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Cancel');
    cancel.addEventListener('click', () => body.replaceChildren(h('p', null, n.body)));
    save.addEventListener('click', async () => {
      const text = String(ta.value == null ? n.body : ta.value).trim();
      if (!text) { ui.toast('A note cannot be empty. Delete it instead.', 'hold'); return; }
      if (isNoteTooLong(text)) { ui.toast(COPY.noteTooLong, 'hold'); return; }
      try {
        await request(state, ctx, 'write', `/api/library/notes/${n.id}`, {
          method: 'PATCH', body: { body: text },
        }).promise;
        if (!state.live.on) return;
        ui.toast('Note saved', 'pass');
        await repaint();
      } catch (err) {
        if (!state.live.on || errorKind(err) === 'aborted') return;
        ui.toast(noteError(err), 'fail');
      }
    });
    body.replaceChildren(h('div', { class: 'stack' }, ta, h('div', { class: 'cluster' }, save, cancel)));
    ta.focus();
  });
  return h('div', { class: 'panel lib-note' },
    body,
    h('div', { class: 'cluster lib-note-meta' },
      h('span', { class: 'muted' }, when), edit, del));
}
