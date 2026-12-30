/* BALM · the welcome opening — the first thing a person sees after their first sign-in.
 * A short, skippable scene that says what BALM is in a few words and then hands over to
 * onboarding. Self-contained: no imports, one stylesheet (/static/kit/signon.css, linked
 * here if the page has not linked it), the brand picture, nothing else.
 *
 * ONE CALL:
 *
 *     import { mountWelcomeOpening } from '/static/shell/welcome_opening.js';
 *     const opening = mountWelcomeOpening(host, { name: user.display_name, onDone: () => startOnboarding() });
 *
 *   host     an element; the scene is appended to it (the host's other children are left alone)
 *   name     optional: the person's display name, for "Welcome, <name>"
 *   heading  optional, default true: draw the scene's own <h1>. Pass false when the page
 *            around it already has a "Welcome to BALM" heading.
 *   actions  optional, default true: draw the scene's own Continue and "Skip intro". Pass
 *            false when the page around it has its own Continue button; the scene then
 *            plays and rests, and ends only by Escape while it plays, skip() or destroy().
 *   onDone   optional: called exactly once, with { skipped, reducedMotion }, when the person
 *            presses Continue, presses "Skip intro" or presses Escape while it plays.
 *            Either way the next thing is onboarding: `skipped` only says the scene was cut
 *            short. It does NOT mean "skip onboarding". Never called after destroy().
 *
 * Returns { done, skip(), destroy() }:
 *   done       a promise for the same { skipped, reducedMotion } (plus destroyed: true when
 *              the scene was removed before the person left it)
 *   skip()     leave now, as "Skip intro" does
 *   destroy()  remove the scene, its listeners and its timers; safe to call twice
 *
 * The scene (about 3.5 seconds, then it rests): the tree grows out of the dark from its
 * roots, the heading rises, "Your records, your keys, your proof." takes its ink phrase by
 * phrase, three plain lines arrive one after another, and Continue appears. Nothing
 * advances by itself: the words stay until the person moves on, and "Skip intro" is there
 * from the first frame.
 *
 * Reduced motion (the OS setting or <html data-motion="reduce">): the complete scene, still,
 * with Continue ready; no sheet, no timers, no animation classes. Where there is no browser
 * to ask (node --test) it behaves the same way. While the tab is hidden signon.css pauses
 * the scene (<html data-so-paused>). No inline style, no innerHTML. */

export const CSS_ID = 'signon-css';
export const CSS_HREF = '/static/kit/signon.css';
export const MASTER = '/static/brand/brand-hero.png';
export const MASTER_ALT = 'OPERATION / TREE OF LIFE / GENOMICS • EVIDENCE • BALM. Gold leafy tree, DNA double-helix trunk and sage roots.';
export const LEDE = Object.freeze(['Your records, ', 'your keys, ', 'your proof.']);
/** What BALM is, in the product's own words (the home shelves, the Account switches, the Proof card). */
export const LINES = Object.freeze([
  Object.freeze({ head: 'Your records', body: 'Scans, lab results, visits and medicines, kept together in one place.' }),
  Object.freeze({ head: 'Your keys', body: 'You decide what BALM may do with them, and you can change your mind at any time.' }),
  Object.freeze({ head: 'Your proof', body: 'A permanent record of everything done with your account.' }),
]);
/** The last line starts at 2600ms and takes 460ms (signon.css); this is the backstop if no animation event arrives. */
export const SETTLE_AFTER_MS = 4200;
/** How long the scene waits, hidden, for its stylesheet before showing itself as it is. */
export const CSS_WAIT_MS = 1500;
const MOTES = [1, 3, 5, 7, 9, 11, 13, 15, 17];

function reduced(doc, win) {
  try {
    if (doc && doc.documentElement && doc.documentElement.getAttribute('data-motion') === 'reduce') return true;
    if (!win || typeof win.matchMedia !== 'function') return true; // nobody to ask: stay still
    return win.matchMedia('(prefers-reduced-motion: reduce)').matches === true;
  } catch { return true; }
}

function cssApplied(doc, win) {
  try { return String(win.getComputedStyle(doc.documentElement).getPropertyValue('--so-ready')).trim() === '1'; }
  catch { return false; }
}

export function mountWelcomeOpening(host, opts = {}) {
  if (!host || typeof host.appendChild !== 'function') throw new TypeError('mountWelcomeOpening(host): host must be a DOM element');
  const doc = opts.document || host.ownerDocument || globalThis.document;
  const win = opts.window || (doc && doc.defaultView) || (typeof window !== 'undefined' ? window : null);
  const still = reduced(doc, win);
  const timers = new Set();
  const later = (fn, ms) => {
    const id = (opts.setTimeout || setTimeout)(() => { timers.delete(id); fn(); }, ms);
    if (id && typeof id.unref === 'function') id.unref();
    timers.add(id);
    return id;
  };
  const make = (tag, cls, text) => {
    const node = doc.createElement(tag);
    if (cls) node.setAttribute('class', cls);
    if (text !== undefined) node.textContent = text;
    return node;
  };

  /* ---- the scene: everything is in the page from the start, so nothing shifts later ---- */
  const root = make('section', 'so-welcome');
  root.setAttribute('data-theme', 'dark'); // the scene is the artwork's own forest in both themes
  root.setAttribute('aria-label', 'Welcome to BALM');
  root.setAttribute('data-so-w', 'settled');

  const field = make('div', 'so-w-field');
  field.setAttribute('aria-hidden', 'true');
  for (const n of MOTES) {
    const mote = make('i', 'so-mote');
    mote.setAttribute('data-n', String(n));
    field.appendChild(mote);
  }

  const art = make('figure', 'so-w-art');
  const img = make('img');
  for (const [k, v] of Object.entries({ src: MASTER, width: '1024', height: '1024', alt: MASTER_ALT, decoding: 'sync' })) img.setAttribute(k, v);
  art.appendChild(img);

  const copy = make('div', 'so-w-copy');
  if (opts.heading !== false) {
    const name = typeof opts.name === 'string' ? opts.name.trim().slice(0, 80) : '';
    copy.appendChild(make('h1', 'so-w-title', name ? `Welcome, ${name}` : 'Welcome to BALM'));
  }
  const lede = make('p', 'so-w-lede');
  LEDE.forEach((part, i) => {
    const span = make('span', 'so-ph', part);
    span.setAttribute('data-so-ph', String(i + 1));
    lede.appendChild(span);
  });
  copy.appendChild(lede);
  const lines = make('ul', 'so-w-lines');
  let lastLine = null;
  LINES.forEach((line, i) => {
    const li = make('li');
    li.setAttribute('data-so-i', String(i + 1));
    li.appendChild(make('b', null, line.head));
    li.appendChild(make('span', null, line.body));
    lines.appendChild(li);
    lastLine = li;
  });
  copy.appendChild(lines);
  let go = null, skipBtn = null;
  if (opts.actions !== false) {
    const actions = make('div', 'so-w-actions');
    go = make('button', 'btn primary so-w-go', 'Continue');
    go.setAttribute('type', 'button');
    skipBtn = make('button', 'btn ghost small so-w-skip', 'Skip intro');
    skipBtn.setAttribute('type', 'button');
    actions.appendChild(go);
    actions.appendChild(skipBtn);
    copy.appendChild(actions);
  }

  root.appendChild(field);
  root.appendChild(art);
  root.appendChild(copy);

  /* ---- life cycle ---- */
  let phase = 'settled'; // 'waiting' (for the stylesheet) | 'playing' | 'settled' | 'done'
  let veil = null;
  let resolveDone;
  const done = new Promise((resolve) => { resolveDone = resolve; });

  const onKey = (ev) => { if (ev && ev.key === 'Escape' && !ev.defaultPrevented && phase === 'playing') finish(true); };
  const onLineEnd = (ev) => { if (ev && ev.target === lastLine && phase === 'playing') settle(); };
  const onGrown = () => dropVeil();
  const onPicture = () => { if (veil) art.classList.add('so-grow'); };

  function dropVeil() {
    if (!veil) return;
    const v = veil;
    veil = null;
    img.removeEventListener('load', onPicture);
    img.removeEventListener('error', onGrown);
    if (v.parentNode) v.parentNode.removeChild(v);
  }

  function stopListening() {
    for (const id of timers) (opts.clearTimeout || clearTimeout)(id);
    timers.clear();
    if (doc && typeof doc.removeEventListener === 'function') doc.removeEventListener('keydown', onKey);
    if (typeof lines.removeEventListener === 'function') lines.removeEventListener('animationend', onLineEnd);
  }

  /** The scene rests: every word is on the page and Continue is the way on. */
  function settle() {
    if (phase === 'done' || phase === 'settled') return;
    const wasPlaying = phase === 'playing';
    phase = 'settled';
    stopListening();
    dropVeil();
    const hadFocus = !!skipBtn && !!doc && doc.activeElement === skipBtn;
    root.setAttribute('data-so-w', 'settled');
    if (go && wasPlaying && !reduced(doc, win)) go.classList.add('so-rise');
    // "Skip intro" has just left the page: a person who was on it is put on Continue
    if (hadFocus && typeof go.focus === 'function') go.focus({ preventScroll: true });
  }

  function play() {
    phase = 'playing';
    root.setAttribute('data-so-w', 'playing');
    if (typeof img.addEventListener === 'function') {
      veil = make('span', 'so-veil');
      veil.setAttribute('aria-hidden', 'true');
      const sheet = make('i');
      sheet.addEventListener('animationend', onGrown);
      veil.appendChild(sheet);
      art.appendChild(veil);
      if (img.complete === true && img.naturalWidth > 0) onPicture();
      else { img.addEventListener('load', onPicture); img.addEventListener('error', onGrown); }
    }
    lines.addEventListener('animationend', onLineEnd);
    doc.addEventListener('keydown', onKey);
    later(settle, SETTLE_AFTER_MS);
  }

  function finish(skipped, destroyed = false) {
    if (phase === 'done') return;
    phase = 'done';
    stopListening();
    dropVeil();
    root.setAttribute('data-so-w', 'settled');
    const result = { skipped: skipped === true, reducedMotion: still };
    if (destroyed) { resolveDone({ ...result, destroyed: true }); return; }
    resolveDone(result);
    if (typeof opts.onDone === 'function') opts.onDone(result); // last: the scene is already sound if the host throws
  }

  if (go) go.addEventListener('click', () => finish(false));
  if (skipBtn) skipBtn.addEventListener('click', () => finish(true));

  /* ---- start: at once when the stylesheet is already applied (or there is no browser to ask) ---- */
  const inBrowser = !!win && typeof win.getComputedStyle === 'function'
    && !!doc && typeof doc.addEventListener === 'function' && typeof lines.addEventListener === 'function';
  if (doc && doc.head && typeof doc.getElementById === 'function' && !doc.getElementById(CSS_ID)) {
    const link = make('link');
    link.setAttribute('id', CSS_ID);
    link.setAttribute('rel', 'stylesheet');
    link.setAttribute('href', CSS_HREF);
    doc.head.appendChild(link);
  }
  host.appendChild(root);
  if (inBrowser && cssApplied(doc, win)) {
    if (!still) play();
  } else if (inBrowser) {
    // the stylesheet is on its way: wait for it out of sight rather than flash unstyled words
    // (a still page waits too; it is the stylesheet that is awaited, not an animation)
    phase = 'waiting';
    root.setAttribute('hidden', '');
    const link = doc.getElementById(CSS_ID);
    const begin = () => {
      if (phase !== 'waiting') return;
      for (const id of timers) (opts.clearTimeout || clearTimeout)(id);
      timers.clear();
      root.removeAttribute('hidden');
      if (cssApplied(doc, win) && !reduced(doc, win)) play();
      else phase = 'settled';
    };
    if (link && typeof link.addEventListener === 'function') {
      link.addEventListener('load', begin, { once: true });
      link.addEventListener('error', begin, { once: true });
    }
    later(begin, CSS_WAIT_MS);
  }

  return {
    done,
    skip() { finish(true); },
    destroy() {
      finish(true, true);
      if (root.parentNode) root.parentNode.removeChild(root);
    },
  };
}
