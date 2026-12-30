/* BALM Timeline page (CONTRACT §8) — vertical timeline over /api/timeline.
 *
 * Grouped by month and day in the reader's own time zone, card chips, a
 * labelled filter bar (search, date range, entry type, cards), density
 * toggle, j/k + Enter keyboard model, jump-to-date, empty states, CSV/JSON
 * download and earlier/latest pairs. Titles wrap in the browser; the full
 * title always stays in the row.
 *
 * One state object lives for the whole mount. Filters, density and facets
 * re-render the parts they touch — nothing remounts, so a choice is never
 * lost to a fresh state.
 *
 * NOTE: the kit is imported with a RELATIVE specifier ('../../kit/balm.js').
 * It resolves to the same /static/kit/balm.js URL in the browser (this page
 * is served at /static/lanes/timeline/page.js) AND stays importable by
 * `node --test` (an absolute '/static/...' specifier cannot resolve outside
 * a browser). No inline styles anywhere (CSP style-src 'self'). */
import { h, el, ui } from '../../kit/balm.js';
import {
  buildQuery, cardLabel, chipClass, dayLabel, displayOrder, focusHref,
  initialNav, isFollowup, jumpDisplayIndex, keyNav, kindLabel, localDay, meaningfulPairs, monthLabel,
  openHref, sortEventsDesc, splitUpcoming, timeLabel, todayKey,
} from './model.js';

const PAGE_SIZE = 50;
const FACET_LIMIT = 200;
const FORM_TAGS = new Set(['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON', 'A']);
const CSS_HREF = '/static/lanes/timeline/page.css';
const INTRO = 'Everything that has happened across your cards, newest first. Pick an entry to open the card it came from.';

/* Lane stylesheet: the shell loads only balm.css; each page loads its own
 * scoped page.css (same-origin link; CSP style-src 'self' allows it). */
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

/* module-level lifecycle (one page instance at a time) */
let alive = false;
let controller = null;
let searchTimer = null;

function emptyFilters() {
  return { cards: new Set(), kinds: null, since: '', until: '', q: '' };
}

/* ------------------------------------------------------------------ view */
function field(label, control, cls) {
  return h('label', { class: `field tl-field${cls ? ` ${cls}` : ''}` },
    h('span', null, label), control);
}

function toolbar(state, hd) {
  const search = h('input', {
    class: 'input tl-q', type: 'search', placeholder: 'A word from the title',
    'aria-label': 'Search entry titles', value: state.filters.q || '',
    autocomplete: 'off',
  });
  search.addEventListener('input', () => hd.onSearch(search.value));

  const since = h('input', {
    class: 'input tl-since', type: 'date', 'aria-label': 'From date',
    value: state.filters.since || '',
  });
  since.addEventListener('change', () => hd.onSince(since.value));
  const until = h('input', {
    class: 'input tl-until', type: 'date', 'aria-label': 'To date',
    value: state.filters.until || '',
  });
  until.addEventListener('change', () => hd.onUntil(until.value));

  const jump = h('input', { class: 'input tl-jump', type: 'date', 'aria-label': 'Jump to a date' });
  jump.addEventListener('change', () => hd.onJump(jump.value));

  const kinds = h('select', { class: 'select tl-kinds', 'aria-label': 'Filter by type of entry' });
  kinds.addEventListener('change', () => hd.onKind(kinds.value));

  const density = h('button', {
    class: 'btn btn-quiet tl-density', type: 'button',
    'aria-pressed': String(state.density === 'compact'),
  }, densityText(state));
  density.addEventListener('click', () => hd.onDensity());

  const clearBtn = h('button', {
    class: 'btn btn-quiet tl-clear', type: 'button',
  }, 'Clear filters');
  clearBtn.addEventListener('click', () => hd.onClear());

  state.inputs = { search, since, until, jump, kinds, density };
  state.cardsHost = h('div', {
    class: 'cluster wrap tl-cards', role: 'group', 'aria-label': 'Show only these cards', hidden: '',
  });

  return h('div', { class: 'tl-toolbar' },
    h('div', { class: 'tl-filters' },
      field('Search', search, 'tl-f-search'),
      field('From', since),
      field('To', until),
      field('Type of entry', kinds)),
    state.cardsHost,
    h('div', { class: 'tl-actions' },
      field('Jump to a date', jump, 'tl-f-jump'),
      h('div', { class: 'cluster wrap tl-buttons' },
        density, clearBtn, exportBtn(hd, 'csv'), exportBtn(hd, 'json'))));
}

function densityText(state) {
  return state.density === 'compact' ? 'Roomier rows' : 'Compact rows';
}

function exportBtn(hd, fmt) {
  const label = fmt === 'csv' ? 'Download as spreadsheet (CSV)' : 'Download as data file (JSON)';
  const b = h('button', {
    class: `btn btn-quiet tl-export-${fmt}`, type: 'button',
    title: 'Downloads the entries that match the filters above',
  }, label);
  b.addEventListener('click', () => hd.onExport(fmt));
  return b;
}

/* Entry-type options and card chips come from the facet load, which lands
 * after the toolbar is on screen — both re-render in place when it does. */
function renderKindOptions(state) {
  const sel = state.inputs && state.inputs.kinds;
  if (!sel) return;
  el.clear(sel);
  sel.appendChild(h('option', { value: '' }, 'All types'));
  const chosen = (state.filters.kinds || []).join(',');
  const kinds = [...state.facetKinds];
  if (chosen && !kinds.includes(chosen)) kinds.push(chosen);
  for (const k of kinds) {
    const n = state.kindCounts.get(k);
    const o = h('option', { value: k }, n ? `${kindLabel(k)} (${n})` : kindLabel(k));
    if (k === chosen) o.setAttribute('selected', '');
    sel.appendChild(o);
  }
  sel.value = chosen;
}

function renderCards(state, hd) {
  const host = state.cardsHost;
  if (!host) return;
  el.clear(host);
  if (!state.facetCards.length) { host.setAttribute('hidden', ''); return; }
  host.removeAttribute('hidden');
  host.appendChild(h('span', { class: 'muted tl-cards-label' }, 'Show only:'));
  for (const card of state.facetCards) {
    const on = state.filters.cards.has(card);
    const name = cardLabel(card, state.titles);
    const b = h('button', {
      class: `chip tl-chip ${chipClass(card)}${on ? ' on' : ''}`,
      type: 'button', 'aria-pressed': String(on), 'data-card': card,
      'aria-label': `${on ? 'Stop showing only' : 'Show only'} ${name}`,
    }, h('span', { class: 'dot', 'aria-hidden': 'true' }),
      `${name} (${state.facetCounts.get(card) || 0})`);
    b.addEventListener('click', () => hd.onCard(card));
    host.appendChild(b);
  }
}

function thenNowHost() {
  return h('details', { class: 'panel tl-then-now', hidden: '' });
}

function renderThenNow(host, state) {
  el.clear(host);
  const chosen = state.filters.cards;
  const pairs = meaningfulPairs(state.pairs)
    .filter((p) => !chosen.size || chosen.has(String(p.card)));
  if (!pairs.length) { host.setAttribute('hidden', ''); return; }
  host.removeAttribute('hidden');
  host.appendChild(h('summary', { class: 'tl-tn-summary' },
    h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'),
    h('strong', null, `Earlier and latest (${pairs.length})`),
    h('span', { class: 'muted' }, 'the two most recent entries of the same type, side by side')));
  const list = h('div', { class: 'stack tl-tn-list' });
  for (const p of pairs) {
    const name = cardLabel(p.card, state.titles);
    const side = (cls, word, m) => h('a', { class: cls, href: m.href, 'data-nav': '1' },
      h('span', { class: 'tl-tn-word muted' }, word),
      h('span', { class: 'tl-tn-title' }, m.title),
      h('span', { class: 'tl-tn-date muted' }, dayLabel(dayOf(m.occurred_at))));
    list.appendChild(h('div', { class: 'tl-tn-pair' },
      h('span', { class: `chip ${chipClass(p.card)}` },
        h('span', { class: 'dot', 'aria-hidden': 'true' }), name),
      h('div', { class: 'tl-tn-sides' },
        side('tl-tn-then', 'Earlier', p.then),
        side('tl-tn-now', 'Latest', p.now)),
      h('a', { class: 'btn btn-quiet tl-tn-compare', href: p.compare_href, 'data-nav': '1' },
        `Open ${name}`)));
  }
  host.appendChild(list);
}

function dayOf(ts) {
  return localDay(ts);
}

function listHost() {
  return h('div', {
    class: 'tl-list', id: 'tl-list', tabindex: '0', role: 'listbox',
    'aria-label': 'Timeline entries. Use j or k (or the arrow keys) to move, Enter to open.',
  });
}

function renderList(host, state, hd) {
  el.clear(host);
  host.setAttribute('aria-activedescendant',
    state.events.length ? `tl-row-${state.nav.index}` : '');

  if (state.loading) {
    host.appendChild(h('div', { class: 'stack', 'aria-busy': 'true' },
      h('div', { class: 'skeleton' }, 'loading'),
      h('div', { class: 'skeleton' }, 'loading'),
      h('div', { class: 'skeleton' }, 'loading')));
    return;
  }
  if (state.error) {
    const retry = h('button', { class: 'btn btn-quiet tl-retry', type: 'button' }, 'Try again');
    retry.addEventListener('click', () => hd.onRetry());
    host.appendChild(h('div', { class: 'stack' },
      ui.degraded('We could not load your timeline just now. Nothing has been lost.'), retry));
    return;
  }
  if (!state.events.length) {
    const f = state.filters;
    const hasFilters = f.q || f.cards.size || f.kinds || f.since || f.until;
    if (hasFilters) {
      host.appendChild(ui.emptyState('No entries match',
        'Nothing matches the current filters. Clear them to see everything.',
        clearAction(hd)));
    } else {
      host.appendChild(ui.emptyState('Nothing on your timeline yet',
        'Entries appear here by themselves as you add scans, lab results, medications, visits and other records.'));
    }
    return;
  }

  // Follow-ups a card has scheduled for a later day come first under their
  // own heading, soonest first; then everything else, by month.
  const { upcoming, past } = splitUpcoming(state.events);
  if (upcoming.length) {
    host.appendChild(h('h2', { class: 'tl-month tl-upcoming' }, 'Coming up'));
    for (const g of upcoming) {
      host.appendChild(h('div', { class: 'tl-day muted', 'data-day': g.key }, dayLabel(g.day)));
      for (const e of g.events) host.appendChild(rowEl(e, state));
    }
  }
  let lastMonth = null;
  for (const g of past) {
    if (g.month !== lastMonth) {
      lastMonth = g.month;
      host.appendChild(h('h2', { class: 'tl-month' }, monthLabel(g.month)));
    }
    host.appendChild(h('div', { class: 'tl-day muted', 'data-day': g.key }, dayLabel(g.day)));
    for (const e of g.events) host.appendChild(rowEl(e, state));
  }
}

function clearAction(hd) {
  const b = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Clear filters');
  b.addEventListener('click', () => hd.onClear());
  return b;
}

function rowEl(e, state) {
  const idx = state.indexById.get(Number(e.id));
  const sel = idx === state.nav.index;
  const title = String(e.title || '').trim() || 'Untitled entry';
  const name = cardLabel(e.card, state.titles);
  const time = timeLabel(e.occurred_at);
  const kind = kindLabel(e.kind);
  const href = openHref(e.card, e.ref_id);
  const node = h('div', {
    class: `tl-row${sel ? ' sel' : ''}`, id: `tl-row-${idx}`,
    role: 'option', 'aria-selected': String(sel), 'data-idx': String(idx),
    title,
    'aria-label': `${name}: ${title} — ${dayLabel(dayOf(e.occurred_at))}${time ? `, ${time}` : ''}`,
  },
    h('span', { class: `chip ${chipClass(e.card)}` },
      h('span', { class: 'dot', 'aria-hidden': 'true' }), name),
    h('div', { class: 'tl-main' },
      h('div', { class: 'tl-title' }, h('span', { class: 'tl-line' }, title)),
      h('div', { class: 'tl-meta muted' },
        time ? h('span', { class: 'tl-time' }, time) : null,
        kind ? h('span', { class: 'tl-kind' }, kind) : null,
        href ? h('a', { class: 'tl-open', href, 'data-nav': '1' }, `Open ${name}`) : null)));
  node.addEventListener('click', () => state.select(idx));
  return node;
}

function renderPager(host, state, hd) {
  el.clear(host);
  if (!state.nextCursor) return;
  const b = h('button', { class: 'btn btn-quiet tl-more', type: 'button' }, 'Show earlier entries');
  b.addEventListener('click', () => hd.onMore());
  host.appendChild(b);
}

/* ------------------------------------------------------------------ data */
async function fetchPage(state, ctx, { cursor = null, append = false } = {}) {
  state.loading = !append;
  state.error = null;
  if (state.host && !append) renderList(state.host, state, state.handlers);
  if (controller) { try { controller.abort(); } catch { /* already gone */ } }
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  const mine = controller;
  const qs = buildQuery({
    cards: [...state.filters.cards],
    kinds: state.filters.kinds,
    since: state.filters.since,
    until: state.filters.until,
    q: state.filters.q,
    cursor,
    limit: PAGE_SIZE,
  });
  try {
    const data = await ctx.api(`/api/timeline/events${qs}`, mine ? { signal: mine.signal } : {});
    if (!alive || mine !== controller) return;
    const page = (data && data.events) || [];
    // one order for what is drawn and what the keyboard walks
    const events = displayOrder(append ? [...state.events, ...page] : page);
    state.events = events;
    state.indexById = new Map(events.map((e, i) => [Number(e.id), i]));
    if (!append || state.nav.index < 0 || state.nav.index >= events.length) {
      state.nav = initialNav(events.length);
    }
    state.nextCursor = (data && data.next_cursor) || null;
    state.loading = false;
    renderAll(state);
  } catch (err) {
    if (!alive || mine !== controller || (err && err.name === 'AbortError')) return;
    state.loading = false;
    state.error = String((err && err.message) || err);
    renderAll(state);
  }
}

async function fetchFacets(state, ctx) {
  try {
    const [allRes, pairsRes, catalog] = await Promise.all([
      ctx.api(`/api/timeline/events?limit=${FACET_LIMIT}`),
      ctx.api('/api/timeline/then-now'),
      // card titles are a nicety: without the catalog the built-in names are used
      Promise.resolve().then(() => ctx.api('/api/home/catalog')).catch(() => null),
    ]);
    if (!alive) return;
    const all = sortEventsDesc((allRes && allRes.events) || []);
    const cards = new Map();
    const kinds = new Map();
    for (const e of all) {
      if (e.card) cards.set(e.card, (cards.get(e.card) || 0) + 1);
      if (e.kind) kinds.set(e.kind, (kinds.get(e.kind) || 0) + 1);
    }
    const titles = catalog && catalog.titles && typeof catalog.titles === 'object' ? catalog.titles : {};
    state.titles = titles;
    state.facetCards = [...cards.keys()]
      .sort((a, b) => cardLabel(a, titles).localeCompare(cardLabel(b, titles)));
    // every type the person has: a cap here silently left the last ones in the
    // alphabet ("Value corrected", "Visit") out of the filter
    state.facetKinds = [...kinds.keys()]
      .sort((a, b) => kindLabel(a).localeCompare(kindLabel(b)));
    state.facetCounts = cards;
    state.kindCounts = kinds;
    state.pairs = (pairsRes && pairsRes.pairs) || [];
    state.countLine = countLineFor(all, Boolean(allRes && allRes.next_cursor));
    renderAll(state);
  } catch { /* facets are cosmetic; the list shows its own error */ }
}

export function countLineFor(all, more, today = todayKey()) {
  if (!all.length) return '';
  const done = all.filter((e) => !(isFollowup(e) && dayOf(e.occurred_at) > today));
  const coming = all.length - done.length;
  const n = more ? `More than ${done.length} entries` : `${done.length} ${done.length === 1 ? 'entry' : 'entries'}`;
  // a card may stamp today's action with tomorrow's (UTC) date: "latest" is never later than today
  const latest = done.length && dayOf(done[0].occurred_at) > today ? today : (done.length ? dayOf(done[0].occurred_at) : '');
  const parts = [done.length
    ? `${n} so far. The latest is from ${dayLabel(latest)}.`
    : 'Nothing has happened yet.'];
  if (coming) parts.push(`${coming} coming up.`);
  return parts.join(' ');
}

function renderAll(state) {
  if (!alive || !state.root) return;
  renderKindOptions(state);
  renderCards(state, state.handlers);
  renderList(state.host, state, state.handlers);
  renderPager(state.pagerHost, state, state.handlers);
  renderThenNow(state.tnHost, state);
  if (state.countEl) state.countEl.textContent = state.countLine || '';
}

/* ------------------------------------------------------------------ mount */
async function mount(target, ctx) {
  clearTimeout(searchTimer);
  alive = true;
  ensureCss();
  const state = {
    filters: emptyFilters(),
    density: 'comfy',
    events: [], indexById: new Map(), nextCursor: null,
    loading: true, error: null, pairs: [], titles: {},
    facetCards: [], facetKinds: [], facetCounts: new Map(), kindCounts: new Map(),
    countLine: '',
    nav: initialNav(0),
    root: null, host: null, tnHost: null, pagerHost: null, countEl: null,
    cardsHost: null, inputs: null,
  };

  const handlers = {
    onSearch(v) {
      // Downloads read this value immediately; debounce only the listing.
      state.filters.q = String(v || '').trim();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => fetchPage(state, ctx), 250);
    },
    onSince(v) { state.filters.since = v; fetchPage(state, ctx); },
    onUntil(v) { state.filters.until = v; fetchPage(state, ctx); },
    onKind(v) { state.filters.kinds = v ? [v] : null; fetchPage(state, ctx); },
    onCard(card) {
      if (state.filters.cards.has(card)) state.filters.cards.delete(card);
      else state.filters.cards.add(card);
      renderCards(state, handlers);
      renderThenNow(state.tnHost, state);
      fetchPage(state, ctx);
    },
    onDensity() {
      state.density = state.density === 'compact' ? 'comfy' : 'compact';
      state.root.classList.remove('density-comfy', 'density-compact');
      state.root.classList.add(`density-${state.density}`);
      const b = state.inputs.density;
      b.setAttribute('aria-pressed', String(state.density === 'compact'));
      b.textContent = densityText(state);
    },
    onClear() {
      clearTimeout(searchTimer);
      state.filters = emptyFilters();
      for (const k of ['search', 'since', 'until', 'jump']) state.inputs[k].value = '';
      renderKindOptions(state);
      renderCards(state, handlers);
      renderThenNow(state.tnHost, state);
      fetchPage(state, ctx);
    },
    onJump(date) {
      if (!date) return;
      state.select(jumpDisplayIndex(state.events, date));
    },
    onMore() { fetchPage(state, ctx, { cursor: state.nextCursor, append: true }); },
    onRetry() { fetchFacets(state, ctx); fetchPage(state, ctx); },
    async onExport(fmt) {
      try {
        await exportFile(state, fmt);
      } catch {
        ui.toast('The download did not start. Please try again in a moment.', 'fail');
      }
    },
    onKey(ev) {
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const t = ev.target;
      if (t && t.tagName && FORM_TAGS.has(String(t.tagName).toUpperCase())) return;
      const res = keyNav(state.nav, ev.key, state.events.length);
      if (res.action === null) return;
      ev.preventDefault();
      if (res.action === 'open') { openEvent(state.events[res.index], ctx); return; }
      state.select(res.index);
    },
  };
  state.handlers = handlers;

  state.select = (idx) => {
    if (idx < 0 || idx >= state.events.length) return;
    state.nav = { index: idx };
    if (!state.host) return;
    for (const r of state.host.childNodes || []) {
      const v = r.getAttribute ? r.getAttribute('data-idx') : null;
      if (v === null || v === undefined) continue;
      const on = Number(v) === idx;
      if (on) r.classList.add('sel');
      else r.classList.remove('sel');
      r.setAttribute('aria-selected', String(on));
    }
    state.host.setAttribute('aria-activedescendant', `tl-row-${idx}`);
    if (typeof state.host.querySelector === 'function') {
      const t = state.host.querySelector(`#tl-row-${idx}`);
      if (t && typeof t.scrollIntoView === 'function') t.scrollIntoView({ block: 'nearest' });
    }
  };

  const root = h('div', { class: `page lane-timeline density-${state.density}` },
    h('div', { class: 'page-head cluster' },
      h('h1', null, 'Timeline'),
      h('p', { class: 'muted', id: 'tl-head-sub' }, INTRO)),
    toolbar(state, handlers),
    (state.countEl = h('p', { class: 'muted tl-count', role: 'status' }, '')),
    (state.tnHost = thenNowHost()),
    (state.host = listHost()),
    (state.pagerHost = h('div', { class: 'tl-pager' })));
  // keyboard model lives on the focusable list itself (tabindex=0)
  state.host.addEventListener('keydown', handlers.onKey);
  state.root = root;

  el.clear(target);
  target.appendChild(root);
  renderKindOptions(state);
  renderList(state.host, state, handlers);

  await fetchFacets(state, ctx);
  await fetchPage(state, ctx);
  if (alive && state.host && typeof state.host.focus === 'function') {
    try { state.host.focus({ preventScroll: true }); } catch { /* stub */ }
  }
}

function openEvent(e, ctx) {
  if (!e) return;
  const href = openHref(e.card, e.ref_id) || focusHref(e.card, e.ref_id);
  if (ctx && typeof ctx.nav === 'function') ctx.nav(href);
}

async function exportFile(state, fmt) {
  const qs = buildQuery({
    cards: [...state.filters.cards],
    kinds: state.filters.kinds,
    since: state.filters.since,
    until: state.filters.until,
    q: state.filters.q,
  });
  const sep = qs ? '&' : '?';
  const res = await fetch(`/api/timeline/export${qs}${sep}format=${fmt}`, {
    credentials: 'same-origin',
  });
  if (!res.ok) throw new Error(`export failed (${res.status})`);
  const blob = await res.blob();
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.setAttribute('href', url);
  a.setAttribute('download', `balm-timeline.${fmt}`);
  if (typeof a.click === 'function') a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function unmount() {
  alive = false;
  clearTimeout(searchTimer);
  searchTimer = null;
  if (controller) {
    try { controller.abort(); } catch { /* already gone */ }
    controller = null;
  }
}
