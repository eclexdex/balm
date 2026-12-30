/* BALM app shell — builds the top bar (mark, card switcher, user menu, session expiry
 * warning) and routes page modules per CONTRACT §7. No inline handlers, no innerHTML. */
import { api, upload, h, el, ui, icon, loadIcons, ApiError, loginUrl } from '../kit/balm.js';
import { mountHelper } from './helper.js';
import { resolveRoute, pathFor, normalizePath, onboardingPath, pageTitle, openTarget } from './router.mjs';
import { catalogKinds, catalogTitles, SHELVES, MORE_SHELF, shelfFor, cardGlyph } from './home.js';
import { createCommandPalette, installPaletteHotkey } from './navigator.js';
import { directory, allGroups, owner, bridge, findTools } from './full.mjs';
import { bars, railGroups, markBars, contextLinks } from './workspace.js';
import { mountWelcomeOpening } from './welcome_opening.js';
import { createConsult } from './onboard_consult.js';
import { createConsentStep, createRecordStep, createSetupStep } from './onboard_steps.js';

const view = document.getElementById('view');
const topbar = document.getElementById('topbar');
const sessionSlot = document.getElementById('session-slot');
const rail = document.getElementById('rail');
const scrim = document.getElementById('rail-scrim');
if (document.head && !document.getElementById('balm-logo-css')) {
  document.head.appendChild(h('link', { id: 'balm-logo-css', rel: 'stylesheet', href: '/static/kit/balm-logo.css' }));
}

const state = { user: null, catalog: [], titles: {}, currentModule: null, sessionTimer: null, warnBar: null,
  palette: null, chrome: null, searchBtn: null, paletteOff: null };

/* ---------------- top bar ---------------- */

/** Close every open menu. With {restoreFocus: true} (Escape), focus that was
 * inside a menu goes back to the button that opened it instead of being
 * dropped on <body> when the menu is removed. */
function closeAllMenus(except, { restoreFocus = false } = {}) {
  let back = null;
  for (const pop of document.querySelectorAll('.menu-pop')) {
    if (except && pop.dataset.owner && pop.dataset.owner === except.id) continue;
    const active = document.activeElement;
    if (restoreFocus && active && pop.contains(active) && pop.parentNode) {
      back = pop.parentNode.querySelector('[aria-haspopup="true"]');
    }
    pop.remove();
  }
  for (const b of document.querySelectorAll('[aria-haspopup="true"]')) {
    if (b !== except) b.setAttribute('aria-expanded', 'false');
  }
  if (back && typeof back.focus === 'function') back.focus();
}

function openMenu(anchor, pop) {
  closeAllMenus(null);
  anchor.parentNode.appendChild(pop);
  anchor.setAttribute('aria-expanded', 'true');
  const first = pop.querySelector('a,button');
  if (first) first.focus();
}

/* ---------------- command palette + redesigned nav (W1/W2) ---------------- */

/** Palette entries for right now: the five sections, the server's own cards
 * (catalog titles), Admin for admins — and the Ask desk shortcuts only when
 * this server offers Ask. Nothing else can ever be searched or opened. */
function shellEntries() {
  return directory({catalog:state.catalog,titles:state.titles||{},isAdmin:state.user?.role==='admin'});
}

/** The visible Search control beside Cards: the palette is keyboard-first but
 * never keyboard-only — mobile and desktop both get a real button. */
function searchTrigger() {
  const btn = h('button', { class: 'btn ghost cmdk-open', type: 'button', 'aria-haspopup': 'dialog',
    'aria-expanded': 'false', 'aria-label': 'Search BALM (Ctrl or Cmd + K)' },
    icon('search'), h('span', null, 'Search'), h('kbd', { class: 'cmdk-kbd', 'aria-hidden': 'true' }, '⌘ K'));
  btn.addEventListener('click', () => openPalette(btn));
  state.searchBtn = btn;
  return btn;
}

function openPalette(opener) {
  if (!state.palette) return;
  if (['art', 'consult', 'tune'].includes(state.onboardingState)) return; // getting started keeps its one way out
  state.palette.setEntries(shellEntries());
  const from = opener || (typeof document !== 'undefined' ? document.activeElement : null) || state.searchBtn;
  state.palette.open({ opener: from });
  if (state.searchBtn) state.searchBtn.setAttribute('aria-expanded', 'true');
}

function closePalette() {
  if (state.palette && state.palette.isOpen()) state.palette.close();
  if (state.searchBtn) state.searchBtn.setAttribute('aria-expanded', 'false');
}

/* ---------------- the rail (P2, 2026-11-09) ---------------- */

/** "Cards" opens the rail as a drawer below 1100px; above, the rail is a
 * column beside the stage and this button is hidden by CSS. */
function railToggle() {
  const btn = h('button', { class: 'btn ghost rail-toggle', type: 'button', 'aria-controls': 'rail', 'aria-expanded': 'false', 'aria-label': 'Switch card' },
    icon('cards'), h('span', null, 'Cards'));
  btn.addEventListener('click', () => (rail && rail.classList.contains('open') ? closeRail() : openRail()));
  if (state.cardsOffered === false) btn.setAttribute('hidden', '');
  state.railToggle = btn;
  return btn;
}

/** The cards list is offered on every page except the Getting started screens. There the
 * screen's own "Skip getting started" is the one way out, and it asks first; a card
 * picked from the list would leave without a word. offerCards(false) takes the list and
 * its "Cards" button away (hidden, and out of reach of the keyboard); offerCards(true)
 * brings them back. */
export function offerCards(on) {
  state.cardsOffered = Boolean(on);
  if (rail) {
    if (on) { rail.removeAttribute('hidden'); rail.removeAttribute('inert'); }
    else { closeRail(); rail.setAttribute('hidden', ''); rail.setAttribute('inert', ''); }
  }
  if (state.railToggle) {
    if (on) state.railToggle.removeAttribute('hidden');
    else state.railToggle.setAttribute('hidden', '');
  }
  const portal = document.getElementById('app-root');
  if (portal) {   // the stage takes the list's column (balm.css)
    if (on) portal.classList.remove('no-cards'); else portal.classList.add('no-cards');
  }
  // The redesigned nav follows the same rule as the list: on the getting-started
  // screens the screen's own "Skip getting started" is the one way out.
  for (const n of [state.chrome && state.chrome.topNav, state.chrome && state.chrome.bottomNav, state.searchBtn]) {
    if (!n) continue;
    if (on) { n.removeAttribute('hidden'); n.removeAttribute('inert'); }
    else { n.setAttribute('hidden', ''); n.setAttribute('inert', ''); }
  }
  if (!on) closePalette();
}

let drawerOrigin=null;
export function openRail(from) {
  if (!rail||state.cardsOffered===false) return;
  drawerOrigin=from||state.railToggle;
  state.chrome?.more?.setAttribute('aria-expanded','true');
  rail.classList.add('open');
  if (scrim) scrim.removeAttribute('hidden');
  if (state.railToggle) state.railToggle.setAttribute('aria-expanded', 'true');
  // Land on the card the person is on (else the first link), not the close button.
  const first = rail.querySelector('a[aria-current="page"]') || rail.querySelector('a, button');
  if (first) first.focus();
}

/** What Tab can reach inside the rail, in order. */
export function railFocusables() {
  return rail ? [...rail.querySelectorAll('a, button')].filter((n) => !n.hasAttribute('disabled')) : [];
}

/** While the rail is open as a drawer it covers the page, so Tab must stay
 * inside it: Tab on the last item wraps to the first, Shift+Tab on the first
 * wraps to the last, and focus that escaped is pulled back in. Returns the
 * node to focus, or null when the browser's own Tab order is right. */
export function railTabTarget(items, active, shiftKey) {
  if (!Array.isArray(items) || !items.length) return null;
  const at = items.indexOf(active);
  if (at < 0) return shiftKey ? items[items.length - 1] : items[0];
  if (shiftKey && at === 0) return items[items.length - 1];
  if (!shiftKey && at === items.length - 1) return items[0];
  return null;
}

function trapRailTab(e) {
  if (e.key !== 'Tab' || !rail || !rail.classList.contains('open')) return;
  const target = railTabTarget(railFocusables(), document.activeElement, e.shiftKey);
  if (target) { e.preventDefault(); target.focus(); }
}

export function closeRail() {
  if (!rail) return;
  const wasOpen = rail.classList.contains('open');
  rail.classList.remove('open');
  if (scrim) scrim.setAttribute('hidden', '');
  if (state.railToggle) {
    state.railToggle.setAttribute('aria-expanded', 'false');
    state.chrome?.more?.setAttribute('aria-expanded','false');
    if(wasOpen)(drawerOrigin||state.railToggle).focus();
    drawerOrigin=null;
  }
}

function link(label, path, kind) {
  const glyph = kind ? cardGlyph(kind) : icon(path === '/home' ? 'home' : 'cards');
  return h('a', { class: 'rail-item', href: path, 'data-nav': '1', 'data-kind': kind || null }, glyph, h('span', { class: 'rail-label' }, label));
}

/** Home, then every offered lane under its shelf (catalog titles, server order
 * inside a shelf), plus the non-card routes the shelves place: Literature team,
 * and Admin for admins. Unknown lanes fall under More. */
export function buildRail() {
  if (!rail) return;
  el.clear(rail);
  const isAdmin = !!(state.user && state.user.role === 'admin');
  const close = h('button', { class: 'btn ghost icon sw-close', type: 'button', 'aria-label': 'Close the cards list' }, icon('x'));
  close.addEventListener('click', closeRail);
  const n = Array.isArray(state.catalog) ? state.catalog.length : 0;
  rail.appendChild(h('div', { class: 'rail-head' },
    h('div', null, h('h2', null, 'All tools'), h('p', null, state.catalog === null
      ? 'Catalog unavailable'
      : `${n} ${n === 1 ? 'card' : 'cards'}, grouped by purpose`)),
    close));
  railGroups(rail,shellEntries(),(label,href,kind)=>href==='/app/lit-team'
    ? link('Literature team', '/app/lit-team', 'lit-team') : link(label,href,kind));
  if(state.catalog===null)rail.appendChild(ui.degraded('Tool list unavailable. Reload to retry.'));
  markRailCurrent(location.pathname+(location.hash||''));
}

export function markRailCurrent(path){
  if(!rail)return;
  const exact=String(path||location.pathname).split('?')[0];
  const links=[...rail.querySelectorAll('a.rail-item')];
  const match=links.find(e=>e.getAttribute('href')===exact)||links.find(e=>e.getAttribute('href')===normalizePath(exact));
  for(const e of links){if(e===match)e.setAttribute('aria-current','page');else e.removeAttribute('aria-current');}
}

if (scrim) scrim.addEventListener('click', closeRail);

function userMenu() {
  const wrap = h('div', { class: 'menu' });
  const name = state.user && state.user.display_name ? state.user.display_name : (state.user ? state.user.email : '');
  const initials = (name || '?').trim().split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase();
  const btn = h('button', { class: 'btn ghost', type: 'button', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-label': `${initials} · Account menu for ${name}` },
    h('span', { class: 'avatar', 'aria-hidden': 'true' }, initials), icon('chevron'));
  const pop = h('div', { class: 'menu-pop', role: 'menu', 'aria-label': 'Account' },
    h('p', { class: 'menu-title' }, name));
  const acct = h('a', { href: '/app/account', 'data-nav': '1', role: 'menuitem' }, icon('account'), h('span', null, 'Account'));
  acct.addEventListener('click', () => closeAllMenus(null));
  pop.appendChild(acct);
  if (state.user && state.user.role === 'admin') {
    const adm = h('a', { href: '/admin', 'data-nav': '1', role: 'menuitem' }, icon('shield'), h('span', null, 'Admin'));
    adm.addEventListener('click', () => closeAllMenus(null));
    pop.appendChild(adm);
  }
  pop.appendChild(h('div', { class: 'sep' }));
  const out = h('button', { type: 'button', role: 'menuitem' }, icon('logout'), h('span', null, 'Sign out'));
  out.addEventListener('click', async () => {
    closeAllMenus(null);
    leaving=true;forgetPrivate();
    try { await api('/api/auth/logout', { method: 'POST' }); } catch { /* session may already be gone */ }
    window.location.assign('/login');
  });
  pop.appendChild(out);
  btn.addEventListener('click', () => {
    if (btn.getAttribute('aria-expanded') === 'true') closeAllMenus(null);
    else openMenu(btn, pop);
  });
  wrap.appendChild(btn);
  return wrap;
}

function buildTopbar() {
  el.clear(topbar);
  /* ERRATA E10: the header is V4-merged.html's .top — brand lockup (mark 30px,
   * serif wordmark, the person's name in .case like "Dana Whitfield") + ghost
   * action buttons in .top-actions. All styling comes from v4.css. */
  const name = state.user && state.user.display_name ? state.user.display_name : (state.user ? state.user.email : '');
  const isAdmin = !!(state.user && state.user.role === 'admin');
  const brandImage = document.createElementNS('http://www.w3.org/2000/svg', 'image');
  for (const [key, value] of Object.entries({ href: '/static/kit/mark.svg', width: '32', height: '32' })) {
    brandImage.setAttribute(key, value);
  }
  const brand = h('a', { class: 'brand', href: '/home', 'data-nav': '1', 'aria-label': `BALM home${name?' · '+name:''}${isAdmin?' admin':''}` },
    h('svg', { class: 'mark', viewBox: '0 0 32 32', 'aria-hidden': 'true' },
      brandImage),
    h('span', { class: 'word' }, 'BALM'),
    name ? h('span', { class: 'case' }, h('b', null, name), isAdmin ? h('span', { class: 'fict' }, 'admin') : null) : null);
  topbar.appendChild(brand);
  // W1/W2: the redesigned navigation sits between the brand and the actions.
  state.chrome = bars(shellEntries(),openRail);
  topbar.appendChild(state.chrome.topNav);
  topbar.appendChild(h('div', { class: 'top-actions' }, searchTrigger(), railToggle(), userMenu()));
}

/* ---------------- session expiry warning ---------------- */

function parseExpires(v) {
  if (!v) return null;
  if (typeof v === 'number') return v * 1000;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d.getTime();
}

function fmtRemaining(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

async function keepAlive() {
  try {
    const s = await api('/api/auth/session');
    const exp = parseExpires(s && s.expires);
    if (exp) state.sessionExpires = exp;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return; // api() already redirects
  }
  updateSessionWarn();
}

function updateSessionWarn() {
  if (!state.sessionExpires) return;
  const left = state.sessionExpires - Date.now();
  if (left <= 0) {
    leaving=true;forgetPrivate();window.location.assign(loginUrl()); // sign-in returns to this card
    return;
  }
  if (left > 120000) { // more than the 2-minute window: hide
    if (state.warnBar) { state.warnBar.remove(); state.warnBar = null; }
    return;
  }
  if (!state.warnBar) {
    const stay = h('button', { class: 'btn btn-primary small', type: 'button' }, 'Stay signed in');
    stay.addEventListener('click', () => { stay.setAttribute('disabled', ''); keepAlive().then(() => stay.removeAttribute('disabled')); });
    state.warnBar = h('div', { class: 'session-warn', role: 'alert' },
      icon('clock'), h('span', { class: 'grow' }, 'Your session is about to end. '), stay);
    sessionSlot.appendChild(state.warnBar);
  }
  const span = state.warnBar.querySelector('.grow');
  if (span) { el.clear(span); span.appendChild(document.createTextNode(`Your session ends in ${fmtRemaining(left)}. `)); }
}

async function watchSession() {
  try {
    const s = await api('/api/auth/session');
    state.sessionExpires = parseExpires(s && s.expires);
    updateSessionWarn();
  } catch { /* api() handles 401 redirect */ }
  if (state.sessionTimer) clearInterval(state.sessionTimer);
  state.sessionTimer = setInterval(updateSessionWarn, 15000);
}

/* ---------------- first-login orchestration ---------------- */

/** The screens of getting started, in order. The server names the stage and the screen
 * inside it (GET /api/onboard/state: state, step, flow); a server that names no screen is
 * read as the stage's main one. */
export const ONBOARD_FLOW = Object.freeze([
  Object.freeze({ stage: 'art', steps: Object.freeze(['welcome']) }),
  Object.freeze({ stage: 'consult', steps: Object.freeze(['consent', 'questions']) }),
  Object.freeze({ stage: 'tune', steps: Object.freeze(['record', 'setup']) }),
]);
const MAIN_SCREEN = Object.freeze({ art: 'welcome', consult: 'questions', tune: 'setup' });
export const ONBOARD_COPY = Object.freeze({
  leave: 'Skip getting started',
  leaveTitle: 'Skip getting started?',
  leaveBody: 'BALM will use its normal home page. Anything you typed here that you did not keep is deleted. '
    + 'You can add records from any card, and switch the AI features on in Account, under Consents.',
  leaveYes: 'Yes, skip',
  leaveNo: 'Stay here',
  where: (i, n) => `Step ${i} of ${n}`,
  saving: 'Saving. Please wait.',
  failed: 'We could not finish that step. Please try again. Your place has not been skipped.',
  noAnswers: 'There are no answers to set up from. Answer the questions to choose your cards, or skip getting started and use the normal home page.',
  answer: 'Answer the questions',
  savedSetup: 'Your setup was saved. Continue to your home page.',
  home: 'Continue home',
});

/** "Step 2 of 5" for a screen, from the server's flow (or the built-in one). */
export function onboardPosition(flow, screen) {
  const all = (Array.isArray(flow) && flow.length ? flow : ONBOARD_FLOW)
    .flatMap((part) => (part && Array.isArray(part.steps) ? part.steps : []));
  const at = all.indexOf(screen);
  return at < 0 ? '' : ONBOARD_COPY.where(at + 1, all.length);
}

/** Host the onboarding screens; only the server chooses the stage and the screen, so
 * leaving and coming back resumes. Profiles stay in memory, unchanged, or come back from
 * the server's saved copy. No answer/token storage in the browser. */
export function createOnboarding(root, ctx, engines = {}) {
  const request = ctx.api;
  const art = engines.art || mountWelcomeOpening;
  const consult = engines.consult || createConsult;
  const consent = engines.consent || createConsentStep;
  const record = engines.record || createRecordStep;
  const setup = engines.setup || createSetupStep;
  let stage = null, screen = null, shown = null, child = null, profile = null, dead = false, epoch = 0, busy = false;
  const note = h('p', { class: 'onb-glue-status', role: 'status', 'aria-live': 'polite' });
  const fallback = h('p', { class: 'callout honest', hidden: true });
  const content = h('div', { class: 'onb-stage' });
  const where = h('span', { class: 'op onb-where' });
  // One way out on every screen, and it asks first (it used to be a bare button, and
  // Escape on the welcome animation skipped all of onboarding without a word).
  const skip = h('button', { class: 'btn quiet onb-leave', type: 'button' }, ONBOARD_COPY.leave);
  const page = h('section', { class: 'page onb-glue', 'aria-label': 'Getting started' },
    h('div', { class: 'cluster onb-bar' }, h('p', { class: 'eyebrow' }, h('span', { class: 'num' }, 'Getting started'), where), skip),
    fallback, note, content);
  root.replaceChildren(page);
  const doc = root.ownerDocument || document;
  if (doc.head && !doc.getElementById('onboard-css')) {
    doc.head.appendChild(h('link', { id: 'onboard-css', rel: 'stylesheet', href: '/static/shell/onboard.css' }));
  }

  function disposeChild() {
    const old = child;
    child = null;
    if (old) old.destroy();
  }

  function remember(st) {
    if (!st || !['art', 'consult', 'tune', 'done'].includes(st.state)) throw new Error('Unknown onboarding state');
    if (!dead && ctx.onboardState) ctx.onboardState(st.state);
    return st;
  }

  async function readState() { return remember(await request('/api/onboard/state')); }

  // Serialize mutations, re-read after every write (also after a lost response).
  // Failure never becomes a client-side skip or a successful completion.
  async function run(fn, propagate = false) {
    if (dead) return;
    if (busy) {
      if (propagate) throw new Error('Another step is still saving');
      return;
    }
    busy = true;
    skip.setAttribute('disabled', '');
    note.textContent = ONBOARD_COPY.saving;
    try { await fn(); }
    catch (e) {
      if (!dead) {
        try {
          const st = await readState();
          if (keyOf(st) !== shown) await show(st);
        } catch { /* keep this page and its answers for retry */ }
        if (!dead) note.textContent = ONBOARD_COPY.failed;
      }
      if (propagate) throw e;
    } finally {
      busy = false;
      skip.removeAttribute('disabled');
    }
  }

  function screenOf(st) {
    const mine = (ONBOARD_FLOW.find((part) => part.stage === st.state) || { steps: [] }).steps;
    return mine.includes(st.step) ? st.step : (MAIN_SCREEN[st.state] || null);
  }
  function keyOf(st) { return `${st.state}:${screenOf(st) || ''}`; }

  async function advance(from, to) {
    const st = await readState();
    if (dead) return;
    if (st.state === from) {
      await request('/api/onboard/advance', { method: 'POST', body: { to } });
      if (dead) return;
      await show(await readState());
    } else await show(st);
  }

  /** Move to another screen of the same stage; the server keeps the place. */
  async function goScreen(to) {
    const st = await readState();
    if (dead) return;
    if (screenOf(st) !== to) {
      await request('/api/onboard/step', { method: 'POST', body: { to } });
      if (dead) return;
      await show(await readState());
    } else await show(st);
  }

  function skipAll() {
    return run(async () => {
      await request('/api/onboard/skip', { method: 'POST', body: {} });
      if (!dead) await show(await readState());
    });
  }
  async function askSkip() {
    if (busy || dead) return;
    if (ctx.ui && typeof ctx.ui.confirmDialog === 'function') {
      const yes = await ctx.ui.confirmDialog({ title: ONBOARD_COPY.leaveTitle, body: ONBOARD_COPY.leaveBody,
        confirmText: ONBOARD_COPY.leaveYes, cancelText: ONBOARD_COPY.leaveNo });
      if (!yes || dead) return;
    }
    await skipAll();
  }
  skip.addEventListener('click', askSkip);

  async function finishConsult(p) {
    return run(async () => {
      profile = p; // canonical server output, never a client-built substitute
      const st = await readState();
      if (dead) return;
      if (st.state === 'consult') await advance('consult', 'tune');
      else await show(st, st.state === 'tune');
    }, true);
  }

  async function mountConsult() {
    const generation = epoch;
    const consultApi = async (path, opts) => {
      const data = await request(path, opts);
      if (!dead && generation === epoch && path === '/api/onboard/turn') {
        fallback.textContent = data.script === 'fallback'
          ? 'BALM is using its basic six-question setup. The full question script is not available. You can still type your answers.' : '';
        if (data.script === 'fallback') fallback.removeAttribute('hidden');
        else fallback.setAttribute('hidden', '');
      }
      return data;
    };
    child = consult(content, { api: consultApi, h, ui: ctx.ui, nav: ctx.nav, hideSkipAll: true,
      onDone: (p) => !dead && generation === epoch ? finishConsult(p) : undefined,
      onSkip: () => !dead && generation === epoch ? skipAll() : undefined });
    await child.start();
  }

  async function applyTuning() {
    return run(async () => {
      const st = await readState();
      if (dead) return;
      if (st.state !== 'tune') { await show(st); return; }
      if (profile) {
        const report = await request('/api/onboard/apply', { method: 'POST', body: profile });
        if (dead) return;
        // Read back the target rather than treating a successful POST as proof.
        const saved = await request('/api/onboard/tuning');
        if (report.state_hash && saved.state_hash !== report.state_hash) throw new Error('Setup could not be confirmed');
        if (report.reminders && !['ok', 'none'].includes(report.reminders.status) && ctx.ui) {
          ctx.ui.toast(report.reminders.status === 'watch_unavailable'
            ? 'Your cards are set up. Reminders are not available on this server.'
            : 'Your cards are set up. Some reminders could not be added; check your account permissions.', 'hold');
        }
      } else {
        const saved = await request('/api/onboard/tuning');
        if (!saved.tuned) throw new Error('Answers are needed before applying');
      }
      if (!dead) await advance('tune', 'done');
    });
  }

  /** The finished answers the server kept for this person, when this page has none
   * (a reload, another device): the profile comes back exactly as the server made it. */
  async function savedProfile() {
    try {
      const got = await request('/api/onboard/progress');
      const p = got && got.consult && got.consult.done ? got.consult.profile : null;
      return p && typeof p === 'object' ? p : null;
    } catch { return null; }
  }

  /** A new screen has replaced the old one: put it at the top and say so to a screen
   * reader by moving focus to its heading (the questions put focus in the answer box). */
  function announce() {
    const heading = content.querySelector('h1');
    if (!heading || typeof heading.focus !== 'function') return;
    heading.setAttribute('tabindex', '-1');
    try { heading.focus(); } catch { /* not focusable here */ }
  }

  async function show(st, force = false) {
    remember(st);
    if (dead) return;
    const key = keyOf(st);
    if (key === shown && !force) { note.textContent = ''; return; }
    const moved = shown !== null && key !== shown; // not the first draw of the page
    stage = st.state;
    screen = screenOf(st);
    shown = key;
    const generation = ++epoch;
    disposeChild(); // increment epoch BEFORE destroy: ART resolves done on destroy
    content.replaceChildren();
    note.textContent = '';
    fallback.setAttribute('hidden', '');
    page.setAttribute('data-onboard-stage', stage);
    page.setAttribute('data-onboard-step', screen || '');
    where.textContent = onboardPosition(st.flow, screen);
    if (stage === 'done') {
      profile = null;
      ctx.nav('/home', { replace: true });
      return;
    }
    if (stage === 'art') {
      const scene = h('div', { class: 'onb-welcome' });
      // Usable from the first moment: nobody has to sit through the opening.
      const next = h('button', { class: 'btn primary onb-art-next', type: 'button' }, 'Continue');
      next.addEventListener('click', () => run(() => advance('art', 'consult')));
      content.append(h('h1', { class: 'stage-title' }, 'Welcome to BALM'), scene, h('div', { class: 'cluster onb-step-actions' }, next));
      // The welcome opening (welcome_opening.js) plays once and then rests: it never moves
      // on by itself. This page keeps its own heading and Continue, so the scene draws
      // neither. It reads the OS motion setting and <html data-motion> itself.
      child = art(scene, { heading: false, actions: false });
      child.done.then((result) => {
        if (dead || generation !== epoch || (result && result.destroyed)) return;
        // Escape cut the opening short: the next screen, never a skip of everything
        // that follows.
        run(() => advance('art', 'consult'));
      });
    } else if (stage === 'consult' && screen === 'consent') {
      child = consent(content, { api: request, h, ui: ctx.ui,
        onContinue: () => (!dead && generation === epoch ? run(() => goScreen('questions')) : undefined) });
      if (moved) announce();
      if (child && child.ready) await child.ready;
    } else if (stage === 'consult') {
      await mountConsult();
    } else if (screen === 'record') {
      child = record(content, { api: request, upload: ctx.upload, h, ui: ctx.ui,
        onContinue: () => (!dead && generation === epoch ? run(() => goScreen('setup')) : undefined) });
      if (moved) announce();
      if (child && child.ready) await child.ready;
    } else {
      if (!profile) profile = await savedProfile();
      if (dead || generation !== epoch) return;
      if (profile) {
        child = setup(content, { api: request, h, ui: ctx.ui, profile, onApply: applyTuning,
          onBack: () => (!dead && generation === epoch ? run(() => goScreen('record')) : undefined) });
        if (moved) announce();
        if (child && child.ready) await child.ready;
        return;
      }
      const saved = await request('/api/onboard/tuning');
      if (dead || generation !== epoch) return;
      content.append(h('h1', { class: 'stage-title' }, 'Make BALM yours'));
      if (saved && saved.tuned) {
        content.append(h('p', { class: 'lede' }, ONBOARD_COPY.savedSetup));
        const apply = h('button', { class: 'btn primary onb-tune-apply', type: 'button' }, ONBOARD_COPY.home);
        apply.addEventListener('click', applyTuning);
        content.appendChild(apply);
      } else {
        content.append(h('p', { class: 'callout honest' }, ONBOARD_COPY.noAnswers));
        const again = h('button', { class: 'btn primary onb-tune-again', type: 'button' }, ONBOARD_COPY.answer);
        again.addEventListener('click', () => { again.setAttribute('disabled', ''); mountConsult(); });
        content.appendChild(again);
      }
    }
  }

  async function start() {
    try { await show(await readState(), true); }
    catch {
      if (dead) return;
      note.textContent = 'We could not load your place. Try again, or skip getting started.';
      const retry = h('button', { class: 'btn quiet onb-glue-retry', type: 'button' }, 'Try again');
      retry.addEventListener('click', () => { retry.remove(); start(); });
      content.appendChild(retry);
    }
  }

  return {
    start,
    get stage() { return stage; },
    get screen() { return screen; },
    destroy() { dead = true; epoch++; disposeChild(); profile = null; page.remove(); },
  };
}

export const onboardPage = {
  mount(root, ctx) { this.current = createOnboarding(root, ctx); return this.current.start(); },
  unmount() { if (this.current) this.current.destroy(); this.current = null; },
};

/* ---------------- lane frame (P3, 2026-11-09) ---------------- */

/** Lanes that work in tables, viewers and grids get the wide frame (1100px);
 * the rest read at the kit's 820px. */
export const WIDE_LANES = Object.freeze(new Set(['imaging', 'genomics', 'records', 'labs', 'proof', 'timeline',
  'trials', 'swarm', 'insights', 'library', 'interview', 'admin']));

/** The name the rail gives a lane page (catalog title; the two non-card
 * routes by their rail labels), or '' when this server does not list it. */
export function laneName(res, titles) {
  if (res && res.route === 'admin') return 'Admin';
  const id = String((res && res.id) || '');
  if (id === 'lit-team') return 'Literature team';
  const t = titles && Object.hasOwn(titles, id) ? titles[id] : '';
  return typeof t === 'string' ? t.trim() : '';
}

/** One frame for every lane page: .page (+ .page-wide), a breadcrumb eyebrow
 * (Home › shelf › this page, named as the rail names it) and a body the lane
 * mounts into. Lanes keep their own titles, tabs and actions; balm.css
 * normalises their type inside .lane-page. */
export function laneFrameEl(res, titles = state.titles) {
  const id = res && res.route === 'admin' ? 'admin' : String((res && res.id) || '');
  const shelf = shelfFor(id);
  const cls = ['page', 'lane-page', `lane-page-${/^[a-z][a-z0-9-]*$/.test(id) ? id : 'unknown'}`];
  if (WIDE_LANES.has(id)) cls.push('page-wide');
  const name = laneName(res, titles);
  const crumbs = h('nav', { class: 'eyebrow lane-crumbs', 'aria-label': 'Where you are' },
    h('a', { class: 'num', href: '/home', 'data-nav': '1' }, 'Home'),
    h('span', { class: 'op' }, shelf.title),
    name ? h('span', { class: 'op lane-here', 'aria-current': 'page' }, name) : null);
  const body = h('div', { class: 'lane-body' });
  const frame = h('div', { class: cls, 'data-lane': /^[a-z][a-z0-9-]*$/.test(id) ? id : null }, crumbs, body);
  return { frame, body };
}

/* ---------------- pages that could not be shown ---------------- */

/** Plain words and a way back for a page the shell could not show. `kind`:
 * 'missing' (no card or page at this address), 'load' (a real card whose page
 * did not arrive) or 'crash' (the page started, then failed). Module paths and
 * exception text never reach the person; they go to the console. */
export function problemPageEl(kind, name, onRetry) {
  const what = name || 'This card';
  const copy = kind === 'missing'
    ? ['We could not find that page', 'There is no card at this address. It may have been mistyped, or this server may not offer that card.']
    : kind === 'load'
      ? [`${what} could not be opened`, 'The page did not load. Check your connection, then try again.']
      : [`${what} ran into a problem`, 'Something went wrong while opening this card. Try again. If it keeps happening, tell the person who runs this server.'];
  const actions = h('div', { class: 'cluster' });
  if (onRetry && kind !== 'missing') {
    const again = h('button', { class: 'btn btn-primary', type: 'button' }, 'Try again');
    again.addEventListener('click', onRetry);
    actions.appendChild(again);
  }
  actions.appendChild(h('a', { class: actions.firstChild ? 'btn btn-quiet' : 'btn btn-primary', href: '/home', 'data-nav': '1' }, 'Back to home'));
  return h('div', { class: 'page problem-page', 'data-problem': kind },
    h('div', { class: 'page-head' }, h('h1', null, copy[0])),
    h('p', { class: 'muted' }, `${copy[1]} Nothing has happened to your records.`),
    actions);
}

/* ---------------- router ---------------- */

// Never put a draft, query, source identifier or account name in the history payload.
let volatileDrafts=new Map(),scopeKey=null,leaving=false,activeKey=0,keyCounter=0;
const anchors=new Map();
function forgetPrivate(){volatileDrafts.clear();volatileDrafts=new Map();scopeKey=null;anchors.clear();}
function saveAnchor(){
  if(!view||!activeKey)return;
  const active=document.activeElement;
  const action=active&&view.contains(active)?active.closest?.('a[data-nav]'):null;
  const href=action?.getAttribute('href');
  const matches=href?[...view.querySelectorAll('a[data-nav]')].filter(e=>e.getAttribute('href')===href):[];
  const chosen=view.querySelector?.('.work-tab[aria-pressed="true"]');
  const filter=view.querySelector?.('.shelf-filter [aria-pressed="true"]');
  anchors.set(activeKey,{scroll:view.scrollTop,href,which:matches.indexOf(action),tab:chosen?.getAttribute('data-tab'),filter:filter?.getAttribute('data-group')});
  if(anchors.size>64)anchors.delete(anchors.keys().next().value);
}
async function bindDrafts(generation){
  // Only supply a reusable Map after checking the exact session and allow revision.
  try{
    const [s,c]=await Promise.all([api('/api/auth/session'),api('/api/account/consents')]);
    if(generation!==renderEpoch||leaving)return null;
    if(!s?.user?.id||s.user.id!==state.user?.id||!state.csrf||s.csrf!==state.csrf){
      forgetPrivate();if(state.csrf){leaving=true;window.location.reload();}return null;
    }
    if(!Array.isArray(c?.events)||!c.consents){forgetPrivate();return null;}
    const next=JSON.stringify([s.user.id,c.events[0]?.id??null,c.consents]);
    if(scopeKey!==null&&scopeKey!==next)forgetPrivate();
    scopeKey=next;return volatileDrafts;
  }catch{if(generation===renderEpoch)forgetPrivate();return null;}
}
window.addEventListener('pagehide',forgetPrivate);
function restoreAnchor(saved){
  if(!saved)return;
  if(saved.filter)view.querySelectorAll('.shelf-filter button').forEach(b=>{if(b.getAttribute('data-group')===saved.filter)b.click();});
  if(saved.tab)view.querySelectorAll('.work-tab').forEach(b=>{if(b.getAttribute('data-tab')===saved.tab)b.click();});
  const candidate=saved.href?[...view.querySelectorAll('a[data-nav]')].filter(e=>e.getAttribute('href')===saved.href)[saved.which]:null;
  if(candidate&&candidate.getClientRects().length)candidate.focus({preventScroll:true});
  view.scrollTop=saved.scroll;
  if(candidate&&candidate.getClientRects().length){const rect=candidate.getBoundingClientRect(),stage=view.getBoundingClientRect();if(rect.bottom>stage.bottom||rect.top<stage.top)candidate.scrollIntoView({block:'nearest'});}
}

function makeCtx(res) {
  return {
    api, upload, h, ui,
    directory:shellEntries(),
    user: state.user,
    route: res.route,
    params: res.id ? { id: res.id } : {},
    // "#open=<type>:<id>" on the address: the record this card is asked to show
    open: res.route === 'lane' ? openTarget(location.hash) : null,
    nav,
    onboardState: (value) => { state.onboardingState = value; },
  };
}

let renderEpoch = 0;
async function render(path, { push = true, replace = false } = {}) {
  path=bridge(path);
  if(leaving)return;
  saveAnchor();
  const generation = ++renderEpoch;
  let res = resolveRoute(path);
  if (res.route === 'home' && onboardingPath(state.onboardingState) === '/onboard') {
    path = '/onboard';
    res = resolveRoute(path);
    replace = true;
  }
  if (res.redirect && normalizePath(location.pathname) !== res.redirect) {
    history.replaceState({}, '', res.redirect);
    return render(res.redirect, { push: false });
  }
  if (res.route === 'login' || res.route === 'invite') { window.location.assign('/login'); return; }
  closeAllMenus(null);
  closeRail();
  closePalette();
  state.helper?.clearArea?.();
  offerCards(res.route !== 'onboard');
  if (state.currentModule && typeof state.currentModule.unmount === 'function') {
    try { state.currentModule.unmount(); } catch { /* page bug, not ours */ }
  }
  state.currentModule = null;
  el.clear(view);
  view.appendChild(h('div', { class: 'view-loading', 'aria-busy': 'true' },
    h('div', { class: 'skeleton', 'aria-hidden': 'true' }, 'loading'), h('div', { class: 'skeleton' }, 'loading'), h('div', { class: 'skeleton' }, 'loading')));
  if(push||replace||!history.state?.balmKey){
    activeKey=++keyCounter;
    if(replace||!push)history.replaceState({balmKey:activeKey},'',path);
    else history.pushState({balmKey:activeKey},'',path);
  }else activeKey=history.state.balmKey;
  const saved=anchors.get(activeKey);
  view.scrollTop=0;
  const retry = () => render(path, { push: false });
  const name = res.route === 'lane' || res.route === 'admin' ? laneName(res, state.titles) : '';
  const problem = (kind) => {
    el.clear(view);
    view.appendChild(problemPageEl(kind, name, retry));
    document.title = pageTitle(kind === 'missing' ? { route: 'unknown' } : res, state.titles);
    markRailCurrent(location.pathname+(location.hash||''));
    markBars(state.chrome,location.pathname+(location.hash||''));
    view.focus({ preventScroll: true });
  };
  if (res.route === 'unknown' || !res.module) { problem('missing'); return; }
  let mod;
  try {
    mod = res.route === 'onboard' ? { default: onboardPage } : await import(res.module);
  } catch (e) {
    if (generation !== renderEpoch) return;
    console.error('BALM: page module did not load', res.module, e);
    // A card this server lists (or cannot list right now) failed to arrive;
    // anything else at /app/<id> is simply not a card here.
    const listed = res.route !== 'lane' || state.catalog === null || !!name
      || (Array.isArray(state.catalog) && state.catalog.includes(res.id));
    problem(listed ? 'load' : 'missing');
    return;
  }
  if (generation !== renderEpoch) return;
  el.clear(view);
  const page = mod.default || mod;
  const ctx = makeCtx(res);
  if(res.route==='lane'&&res.id==='ask'){
    const bag=await bindDrafts(generation);if(generation!==renderEpoch||leaving)return;
    if(bag)ctx.drafts=bag;
  }
  state.currentModule = page; // navigation during mount must still unmount this page
  let host = view;
  if (res.route === 'lane' || res.route === 'admin') {
    const framed = laneFrameEl(res);
    const actualPath=location.pathname+(location.hash||'');
    const group=allGroups.find(x=>x.id===owner(actualPath));
    const crumb=framed.frame.querySelector('.lane-crumbs .op');if(crumb&&group)crumb.textContent=group.label;
    const related=contextLinks(ctx.directory,actualPath);if(related)framed.frame.insertBefore(related,framed.body);
    view.appendChild(framed.frame);
    host = framed.body;
  }
  try {
    await page.mount(host, ctx);
  } catch (e) {
    if (generation !== renderEpoch) return;
    console.error('BALM: page failed while opening', res.module, e);
    try { if (typeof page.unmount === 'function') page.unmount(); } catch { /* already broken */ }
    state.currentModule = null;
    problem('crash');
    return;
  }
  if (generation !== renderEpoch) return;
  document.title = pageTitle(res, state.titles);
  state.helper?.refreshArea?.();
  markRailCurrent(location.pathname+(location.hash||''));
  markBars(state.chrome,location.pathname+(location.hash||''));
  if(!view.contains(document.activeElement))view.focus({ preventScroll: true });
  if(anchors.has(activeKey))restoreAnchor(saved);
}

/** Whether a link leads anywhere new from the page at (pathname, hash). A link
 *  to the page already showing does nothing, unless it names a record on it
 *  ("#open=<type>:<id>") other than the one the address already names. */
export function leadsElsewhere(path, pathname, hash) {
  if (normalizePath(path) !== normalizePath(pathname)) return true;
  const want = openTarget(path);
  const have = openTarget(hash);
  if (!want && ['atlas','atlas-upload','desk','history','lens'].includes(have?.type)) return true;
  return Boolean(want) && !(have && have.type === want.type && have.id === want.id);
}

export function nav(path, { replace = false } = {}) {
  path=bridge(path);
  if (!leadsElsewhere(path, location.pathname, location.hash)){closeRail();if(path==='/home')view.scrollTop=0;return;}
  return render(path, { replace });
}

document.addEventListener('click', (e) => {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const a = e.target instanceof Element ? e.target.closest('a[data-nav]') : null;
  if (!a) return;
  const href = a.getAttribute('href');
  if (!href || !href.startsWith('/')) return;
  e.preventDefault();
  nav(href);
});

document.addEventListener('keydown', (e) => {
  if (state.palette && state.palette.isOpen()) return; // the palette owns its own keys while it is open
  if (e.key === 'Escape') { closeAllMenus(null, { restoreFocus: true }); closeRail(); }
  else trapRailTab(e);
});
window.addEventListener('popstate', () => render(location.pathname+(location.search||'')+(location.hash||''), { push: false }));

/** A page restored from the browser's back/forward cache is shown without asking the server,
 * so after sign-out the Back button would show the last card again. Hide the whole page (the
 * top bar and the card menu carry the person's name and their cards, so the card area alone
 * is not enough) and ask. The page is shown again only when the answer is the SAME sign-in
 * the page was built for: the same account and the same session token. Another account on
 * this browser (one person signed out, the next signed in), or the same person signed in
 * afresh, gets a reload, so the page is built for whoever is signed in now and never shows
 * the last person's card. 401 leaves it hidden while api() sends the person to sign-in; any
 * other failure reloads, so nothing stale stays on screen.
 * -> null (not a restore) | Promise<'shown' | 'signin' | 'reload'>. */
export function recheckOnRestore(e, {
  viewEl = (typeof document !== 'undefined' && document.body) || view,
  ask = () => api('/api/auth/session'),
  reload = () => window.location.reload(),
  built = { userId: state.user ? state.user.id : null, csrf: state.csrf || null },
} = {}) {
  if (!e || !e.persisted || !viewEl) return null;
  viewEl.hidden = true;
  return ask().then(
    (session) => {
      const now = session && session.user ? session.user.id : null;
      const same = !!(built && built.userId && now === built.userId
        && built.csrf && session.csrf === built.csrf);
      if (!same) { reload(); return 'reload'; } // stays hidden until the fresh page replaces it
      viewEl.hidden = false;
      return 'shown';
    },
    (err) => {
      if (err instanceof ApiError && err.status === 401) return 'signin';
      reload();
      return 'reload';
    },
  );
}
window.addEventListener('pageshow', (e) => { recheckOnRestore(e); });
document.addEventListener('click', (e) => { if (e.target instanceof Element && !e.target.closest('.menu')) closeAllMenus(null); });

/* ---------------- boot ---------------- */

(async function boot() {
  if (!view) return; // controller imports in node --test do not boot the shell
  try { await loadIcons(); } catch { /* icons optional */ }
  try {
    const session = await api('/api/auth/session');
    state.user = session && session.user ? session.user : null;
    state.csrf = session && session.csrf ? session.csrf : null; // which sign-in this page was built for
    state.onboardingState = session && session.onboarding_state;
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 401)) {
      view.appendChild(h('div', { class: 'page' }, ui.degraded('Cannot reach the BALM server. Retry in a moment.')));
    }
    return; // 401 already redirected to /login
  }
  try {
    const cat = await api('/api/home/catalog');
    state.catalog = catalogKinds(cat);
    state.titles = catalogTitles(cat);
  } catch { state.catalog = null; state.titles = {}; }
  buildTopbar();
  buildRail();
  // W1/W2: the command palette (Ctrl/Cmd-K) and the compact mobile bottom bar.
  try {
    const portal = document.getElementById('app-root');
    if(!state.chrome)state.chrome=bars(shellEntries(),openRail);
    if (portal) portal.appendChild(state.chrome.bottomNav);
    state.palette = createCommandPalette({ nav: (href) => nav(href), search:findTools });
    document.body.appendChild(state.palette.root);
    state.paletteOff = installPaletteHotkey({ doc: document, onOpen: () => {if(!view.querySelector('.ax-modes')&&!document.querySelector('dialog[open]'))openPalette();} });
    markBars(state.chrome,location.pathname+(location.hash||''));
  } catch (e) { console.error('BALM: the navigator did not start', e); }
  watchSession();
  // ERRATA E39: the chat helper, on every page from here on
  try {
    state.helper = mountHelper({ api, h, nav, getPage: () => ({ path: location.pathname, title: document.title }),
      confirm: (o) => ui.confirmDialog(o) });
  }
  catch (e) { console.error('BALM: the chat helper did not start', e); }
  const pending = onboardingPath(state.onboardingState) === '/onboard';
  const start=location.pathname+(location.search||'')+(location.hash||'');
  render(pending ? '/onboard' : start, { push:false,replace:true });
})();