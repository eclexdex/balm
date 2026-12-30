/* BALM navigator (W1/W2): the redesigned primary navigation (Today, My Health,
 * Intelligence, Care, Trust), the keyboard-first universal command palette
 * (Ctrl/Cmd-K, with a visible Search button the app shell puts in the top bar),
 * the gated Ask desk shortcuts, and the compact mobile bottom navigation.
 *
 * Rules: DOM is built with kit h() and textContent only (no innerHTML, no inline
 * handlers/styles), every destination comes from an allowed catalog — the five
 * frozen sections, the server's own card catalog (re-validated here), the frozen
 * Ask desk links and the admin route — and nothing is fetched, stored or read
 * from the URL for content. Styling lives in navigator.css. */
import { h, icon, el } from '../kit/balm.js';
import { shelfFor, SHELVES, MORE_SHELF } from './home.js';
import { normalizePath } from './router.mjs';

const LANE_ID = /^[a-z][a-z0-9-]*$/;

/** The five stops of the redesigned navigation. `shelf` is the existing shelf id
 * whose offered cards decide the section's link; `href` is the allowed default
 * when the shelf offers nothing (Today is always home). */
export const NAV_SECTIONS = Object.freeze([
  Object.freeze({ id: 'today', label: 'Today', shelf: null, href: '/home', icon: 'home',
    keywords: 'home guide start now' }),
  Object.freeze({ id: 'health', label: 'My Health', shelf: 'records', href: '/app/records', icon: 'cards',
    keywords: 'records imaging labs genomics visits meds files scans' }),
  Object.freeze({ id: 'intelligence', label: 'Intelligence', shelf: 'understanding', href: '/app/ask', icon: 'cards',
    keywords: 'ask swarm literature library insights interview understanding' }),
  Object.freeze({ id: 'care', label: 'Care', shelf: 'care', href: '/app/case', icon: 'cards',
    keywords: 'case care team watch advocacy trials timeline next steps' }),
  Object.freeze({ id: 'trust', label: 'Trust', shelf: 'trust', href: '/app/account', icon: 'shield',
    keywords: 'proof account admin security audit consents' }),
]);

/** The Ask desk deep links. Offered only when the catalog offers 'ask'; the Ask
 * page (parent-owned) mounts the desk from the #open=desk:<name> target. */
export const DESK_LINKS = Object.freeze([
  Object.freeze({ name: 'cortex', label: 'Ask Cortex', href: '/app/ask#open=desk:cortex' }),
  Object.freeze({ name: 'guard', label: 'Guardian', href: '/app/ask#open=desk:guard' }),
  Object.freeze({ name: 'reconcile', label: 'Reconcile', href: '/app/ask#open=desk:reconcile' }),
  Object.freeze({ name: 'rewind', label: 'Rewind', href: '/app/ask#open=desk:rewind' }),
  Object.freeze({ name: 'roundtable', label: 'Round Table', href: '/app/ask#open=desk:roundtable' }),
]);

/** Lanes whose evidence the Helper may be asked about on an explicit click. */
export const ASKABLE = Object.freeze(new Set(['visit', 'records', 'labs', 'meds', 'imaging', 'case', 'swarm']));

const SHELF_SECTION = Object.freeze({ records: 'health', understanding: 'intelligence', care: 'care', trust: 'trust' });
const KIND_SECTION = Object.freeze(
  Object.fromEntries([...SHELVES, MORE_SHELF].flatMap((s) => s.kinds.map((k) => [k, SHELF_SECTION[s.id] || null]))),
);

function safeHref(href) {
  return typeof href === 'string' && href.startsWith('/') && !href.startsWith('//') && !href.includes('..') && !/[\s"']/.test(href);
}

/** Section link: the first catalog kind of its shelf (server order), else the allowed default. */
function sectionHref(section, catalog) {
  if (!section.shelf) return section.href;
  const list = Array.isArray(catalog) ? catalog : [];
  for (const kind of list) {
    if (LANE_ID.test(kind) && shelfFor(kind).id === section.shelf) return `/app/${kind}`;
  }
  return section.href;
}

/** Every palette destination, allowed catalog only: five sections, server lanes
 * (re-validated ids, catalog titles), gated desk links, and Admin for admins. */
export function paletteEntries({ catalog = [], titles = {}, isAdmin = false, askOffered = false } = {}) {
  const out = [];
  for (const s of NAV_SECTIONS) {
    out.push({ id: `section-${s.id}`, kind: 'section', kindLabel: 'Section', label: s.label,
      href: sectionHref(s, catalog), keywords: s.keywords });
  }
  const list = Array.isArray(catalog) ? catalog : [];
  const seen = new Set();
  for (const kind of list) {
    if (!LANE_ID.test(kind) || seen.has(kind)) continue;
    seen.add(kind);
    const t = titles && typeof titles[kind] === 'string' && titles[kind].trim() ? titles[kind].trim().slice(0, 60) : kind;
    out.push({ id: `lane-${kind}`, kind: 'lane', kindLabel: 'Card', label: t, href: `/app/${kind}`, keywords: kind });
  }
  if (askOffered) {
    for (const d of DESK_LINKS) {
      out.push({ id: `desk-${d.name}`, kind: 'desk', kindLabel: 'Ask desk', label: d.label, href: d.href,
        keywords: `ask desk ${d.name}` });
    }
  }
  if (isAdmin) out.push({ id: 'admin', kind: 'account', kindLabel: 'Account', label: 'Admin', href: '/admin', keywords: 'admin settings server' });
  return out.filter((e) => safeHref(e.href));
}

const tokens = (s) => String(s || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);

/** Filter and rank palette entries for a query. Substring on the label, whole
 * words on the keywords; prefix matches first. An empty query lists everything
 * (sections first) up to the cap; a query nothing matches returns []. */
export function paletteResults(entries, query, limit = 12) {
  const list = Array.isArray(entries) ? entries.filter((e) => e && safeHref(e.href)) : [];
  const q = String(query == null ? '' : query).trim().toLowerCase();
  if (!q) return list.slice(0, limit);
  const scored = [];
  list.forEach((e, i) => {
    const label = String(e.label || '').toLowerCase();
    let score = -1;
    if (label.startsWith(q)) score = 0;
    else if (label.includes(q)) score = 1;
    else if (tokens(`${e.keywords || ''} ${e.label || ''}`).some((t) => t === q)) score = 2;
    if (score >= 0) scored.push({ e, score, i });
  });
  scored.sort((a, b) => (a.score - b.score) || (a.i - b.i));
  return scored.slice(0, limit).map((x) => x.e);
}

/** True only for a fresh Ctrl+K / Cmd+K press (not shifted, alted or repeated). */
export function isPaletteHotkey(e) {
  return !!e && !e.repeat && !e.shiftKey && !e.altKey && (e.ctrlKey === true || e.metaKey === true)
    && String(e.key || '').toLowerCase() === 'k';
}

/** Watch document keydown for the palette hotkey. Returns a dispose function. */
export function installPaletteHotkey({ doc, onOpen }) {
  if (!doc || typeof doc.addEventListener !== 'function') return () => {};
  const fn = (e) => {
    if (!isPaletteHotkey(e)) return;
    if (typeof e.preventDefault === 'function') e.preventDefault();
    onOpen(e);
  };
  doc.addEventListener('keydown', fn);
  return () => { if (typeof doc.removeEventListener === 'function') doc.removeEventListener('keydown', fn); };
}

/** Which redesigned section shows this page, or null. */
export function sectionForPath(pathname) {
  const p = normalizePath(pathname);
  if (p === '/home') return 'today';
  if (p === '/admin') return 'trust';
  const m = /^\/app\/([^/]+)$/.exec(p);
  if (!m || !LANE_ID.test(m[1])) return null;
  return KIND_SECTION[m[1]] ?? null;
}

let uidSeq = 0;

/** The command palette. createCommandPalette({nav, entries, doc}) -> controller
 * with open({opener}), close(), isOpen(), setEntries(list), destroy().
 * Keyboard-first: the search box takes focus on open; ArrowUp/Down/Home/End move
 * the active option (announced through aria-activedescendant), Enter follows it,
 * Escape closes and returns focus. Only listed, safe entries can ever activate. */
export function createCommandPalette({ nav, entries = [], doc, search = paletteResults } = {}) {
  const d = doc || (typeof document !== 'undefined' ? document : null);
  const h1 = (tag, attrs, ...kids) => h(tag, attrs, ...kids);
  const uid = `balm-cmdk-${++uidSeq}`;
  const listId = `${uid}-list`;
  const navigate = typeof nav === 'function' ? nav : () => {};

  const input = h1('input', { class: 'cmdk-input', type: 'search', autocomplete: 'off',
    placeholder: 'Find tools, cards and workspaces', 'aria-label': 'Search BALM',
    role: 'combobox', 'aria-expanded': 'false', 'aria-controls': listId, 'aria-autocomplete': 'list' });
  const list = h1('ul', { class: 'cmdk-list', id: listId, role: 'listbox', 'aria-label': 'Search results' });
  const empty = h1('p', { class: 'cmdk-empty', hidden: true }, 'Nothing here matches those words.');
  const hint = h1('p', { class: 'cmdk-hint muted' }, 'Up and down to choose, Enter to open, Escape to close.');
  const dialog = h1('div', { class: 'cmdk-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Search BALM' },
    h1('div', { class: 'cmdk-box' }, input), list, empty, hint);
  const overlay = h1('div', { class: 'cmdk-overlay' });
  const root = h1('div', { class: 'cmdk-mount', hidden: true }, h1('div', { class: 'cmdk-root' }, overlay, dialog));

  let entriesList = (Array.isArray(entries) ? entries : []).filter((e) => e && safeHref(e.href) && typeof e.label === 'string');
  let results = [];
  let active = -1;
  let opener = null;
  let destroyed = false;

  overlay.addEventListener('click', () => close());

  function draw() {
    el.clear(list);
    results.forEach((e, i) => {
      const li = h1('li', { class: 'cmdk-opt', role: 'option', id: `${uid}-opt-${i}`,
        'data-href': e.href, 'aria-selected': i === active ? 'true' : 'false' },
      h1('span', { class: 'cmdk-label' }, e.label),
      h1('span', { class: 'cmdk-here', 'aria-hidden': 'true' }, e.kindLabel || 'Open'));
      li.addEventListener('click', () => { setActive(i); activate(); });
      list.appendChild(li);
    });
    if (results.length) empty.setAttribute('hidden', '');
    else empty.removeAttribute('hidden');
  }

  function setActive(i) {
    if (!results.length) { active = -1; input.removeAttribute('aria-activedescendant'); draw(); return; }
    active = ((i % results.length) + results.length) % results.length;
    input.setAttribute('aria-activedescendant', `${uid}-opt-${active}`);
    draw();
    list.children?.[active]?.scrollIntoView?.({block:'nearest'});
  }

  function refresh(query) {
    results = search(entriesList, query);
    setActive(results.length ? 0 : -1);
  }

  function activate() {
    if (active < 0 || active >= results.length) return;
    const e = results[active];
    close();
    navigate(e.href);
  }

  function onKeydown(e) {
    if (destroyed || root.hasAttribute('hidden')) return;
    const k = e.key;
    if(k==='Tab'){e.preventDefault();input.focus();return;}
    if (k === 'Escape') { e.preventDefault && e.preventDefault(); close(); }
    else if (k === 'ArrowDown') { e.preventDefault && e.preventDefault(); setActive(active + 1); }
    else if (k === 'ArrowUp') { e.preventDefault && e.preventDefault(); setActive(active - 1); }
    else if (k === 'Home') { e.preventDefault && e.preventDefault(); setActive(0); }
    else if (k === 'End') { e.preventDefault && e.preventDefault(); setActive(results.length - 1); }
    else if (k === 'Enter') { e.preventDefault && e.preventDefault(); activate(); }
  }
  root.addEventListener('keydown', onKeydown);
  input.addEventListener('input', () => refresh(input.value));

  function open(opts = {}) {
    if (destroyed) return;
    opener = opts.opener || null;
    input.value = '';
    refresh('');
    root.removeAttribute('hidden');
    input.setAttribute('aria-expanded', 'true');
    try { if (typeof input.focus === 'function') input.focus(); } catch { /* not focusable yet */ }
  }

  function close() {
    if (destroyed) return;
    root.setAttribute('hidden', '');
    input.setAttribute('aria-expanded', 'false');
    if (opener && typeof opener.focus === 'function') { try { opener.focus(); } catch { /* gone */ } }
    opener = null;
  }

  return {
    root,
    open,
    close,
    isOpen: () => !root.hasAttribute('hidden'),
    setEntries(list2) {
      entriesList = (Array.isArray(list2) ? list2 : []).filter((e) => e && safeHref(e.href) && typeof e.label === 'string');
      if (!root.hasAttribute('hidden')) refresh(input.value);
    },
    destroy() { destroyed = true; close(); if (root.parentNode) root.parentNode.removeChild(root); },
  };
}

/* ---------------- the two bars ---------------- */

function navLink(section, cls, withIcon) {
  return h('a', { class: cls, href: section.href, 'data-nav': '1', 'data-section': section.id },
    withIcon ? icon(section.icon) : null, h('span', { class: 'nav-label' }, section.label));
}

/** The chrome: a desktop top nav and a compact mobile bottom nav, both the five
 * sections. The shell marks the current one with markNavCurrent after each route. */
export function buildShellNav({ sections = NAV_SECTIONS } = {}) {
  const topNav = h('nav', { class: 'balm-topnav', 'aria-label': 'Sections' },
    sections.map((s) => navLink(s, 'topnav-item', false)));
  const bottomNav = h('nav', { class: 'bottom-nav', 'aria-label': 'Main sections' },
    sections.map((s) => navLink(s, 'bottom-item', true)));
  return { topNav, bottomNav };
}

/** Mark the section that owns this path as current in both bars. */
export function markNavCurrent(chrome, path) {
  if (!chrome) return;
  const sid = sectionForPath(path);
  for (const nav of [chrome.topNav, chrome.bottomNav]) {
    if (!nav) continue;
    for (const a of nav.querySelectorAll('a')) {
      if (a.getAttribute('data-section') === sid && sid) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    }
  }
}