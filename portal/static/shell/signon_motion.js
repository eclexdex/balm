/* BALM · first sign-on motion ("the grove") — PRESENTATION ONLY.
 *
 * login.js owns the sign-in flow: its state machine, its messages, its field ids and its
 * error handling. It rebuilds the card on every render and then makes ONE call:
 *
 *     signon.present(root, machine);
 *
 * This module dresses what login.js has just drawn. It reads machine.state and nothing else
 * of the machine; it never submits, never moves or re-creates a field (a moved input loses
 * its focus), never changes a message, and never throws into the caller.
 *
 * What it adds (styles: /static/kit/signon.css, which this module links itself):
 *   - an ambient field behind the page: two slow pools of light, motes rising, a few
 *     leaves drifting (CSS only; one element each; transform + opacity);
 *   - the full original artwork on the returning sign-in screens too, and on the first
 *     draw of a page view the tree "grows": a sheet in the artwork's own background colour
 *     slides off it from the wording and roots up to the canopy, then is removed;
 *   - the form's rows rise in one bounded stagger (396ms for the whole form) on the first
 *     draw, and slide in from the side the flow is moving when the step changes;
 *   - a step ribbon (Password · Code, or Password · Authenticator · Recovery codes): a
 *     finished step settles into a gold tick and the line to the next step fills;
 *   - an error drops in and shakes once; while the server checks, a line runs along the
 *     foot of the button; a password rule pops when it is first met.
 *
 * What it guarantees:
 *   - nothing waits on an animation: every field is in the page and focusable at once;
 *   - no secret is animated: the QR code, the authenticator key and the recovery codes get
 *     no class from this module, and no moving thing passes over them;
 *   - reduced motion (the OS setting, or data-motion="reduce" on <html>) adds no motion
 *     classes, no sheet and no timers: the page is still and complete. signon.css also
 *     switches every animation off for a live change of the setting;
 *   - while the tab is hidden <html data-so-paused> pauses every animation;
 *   - nothing shifts under the cursor: what changes a card's layout or replays an entrance
 *     is decided when that card is first drawn (only if signon.css has been applied by
 *     then) and kept for every redraw of the step; the ribbon is pinned in the card's
 *     corner, takes no room, and may arrive when the stylesheet does;
 *   - where there is no real browser (node --test with the DOM stub) present() is a no-op.
 *
 * No imports, no requests of its own beyond the stylesheet and the brand picture, no inline
 * style, no innerHTML. */

const SVG_NS = 'http://www.w3.org/2000/svg';

export const CSS_ID = 'signon-css';
export const CSS_HREF = '/static/kit/signon.css';
export const MASTER = '/static/brand/brand-hero.png';
export const MASTER_ALT = 'OPERATION / TREE OF LIFE / GENOMICS • EVIDENCE • BALM. Gold leafy tree, DNA double-helix trunk and sage roots.';
export const CAPTION = 'GENOMICS • EVIDENCE • BALM';
export const MOTES = 18;
export const LEAVES = 6;
/** The stagger is capped here: slot 11 x 16ms + 220ms = 396ms for the whole form (signon.css). */
export const SLOT_MAX = 11;
/** If the picture has not arrived by then, the sheet is dropped and the picture shows when it comes. */
export const VEIL_GIVE_UP_MS = 6000;

const ORDER = Object.freeze({ invite: 0, credentials: 0, totp: 1, enroll: 1, recovery: 2, done: 3 });
export const FLOWS = Object.freeze({
  signin: Object.freeze(['Password', 'Code']),
  setup: Object.freeze(['Password', 'Authenticator', 'Recovery codes']),
});

/** Screens that are not a step of signing in or of setting up: they have no form, so they
 *  show no ribbon (the page that says an invite link cannot be used). */
const NOT_A_STEP = Object.freeze(['deadinvite']);
export function hasSteps(state) {
  return !NOT_A_STEP.includes(String(state || ''));
}

/** Which ribbon a screen belongs to and how far along it is. `prevFlow` carries the
 *  ribbon across the last screen ("Signed in"), which belongs to whichever came before. */
export function stepsFor(state, prevFlow) {
  let flow = prevFlow === 'setup' ? 'setup' : 'signin';
  if (state === 'invite' || state === 'enroll' || state === 'recovery') flow = 'setup';
  else if (state === 'credentials' || state === 'totp') flow = 'signin';
  const labels = FLOWS[flow];
  const index = state === 'done' ? labels.length : Math.min(ORDER[state] === undefined ? 0 : ORDER[state], labels.length - 1);
  return { flow, labels, index };
}

/** How this draw relates to the one before: 'first' | 'same' | 'forward' | 'back'. */
export function travelOf(prev, next) {
  if (!prev) return 'first';
  if (prev === next) return 'same';
  const a = ORDER[prev], b = ORDER[next];
  if (a === undefined || b === undefined) return 'forward';
  return b < a ? 'back' : 'forward';
}

/** True when the page must stay still: the OS asks for it, <html data-motion="reduce">
 *  asks for it, or there is no way to ask (then the safe answer is "be still"). */
export function motionReduced(doc, win) {
  try {
    if (doc && doc.documentElement && doc.documentElement.getAttribute('data-motion') === 'reduce') return true;
    if (!win || typeof win.matchMedia !== 'function') return true;
    return win.matchMedia('(prefers-reduced-motion: reduce)').matches === true;
  } catch { return true; }
}

/** A real browser: this module does nothing at all without one. */
function capable(doc, win) {
  return !!(doc && win && doc.body && doc.documentElement
    && typeof win.matchMedia === 'function' && typeof win.getComputedStyle === 'function'
    && typeof doc.addEventListener === 'function');
}

/** Has signon.css been applied? It sets --so-ready on :root. */
export function cssReady(doc, win) {
  try { return String(win.getComputedStyle(doc.documentElement).getPropertyValue('--so-ready')).trim() === '1'; }
  catch { return false; }
}

/** Link signon.css once (login.html does not have to carry the link). */
export function ensureCss(doc) {
  if (!doc || !doc.head || typeof doc.getElementById !== 'function' || doc.getElementById(CSS_ID)) return;
  const link = doc.createElement('link');
  link.setAttribute('id', CSS_ID);
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_HREF);
  doc.head.appendChild(link);
}

function make(doc, tag, cls) {
  const node = doc.createElement(tag);
  if (cls) node.setAttribute('class', cls);
  return node;
}

/** The secret itself is never animated: the QR code, the key to type, the recovery codes. */
export function holdsSecret(node) {
  if (!node || !node.classList) return false;
  if (node.classList.contains('qr-box') || node.classList.contains('rcodes')) return true;
  if (node.getAttribute && node.getAttribute('id') === 'in-secret') return true;
  return typeof node.querySelector === 'function'
    && !!(node.querySelector('#in-secret') || node.querySelector('.qr-box') || node.querySelector('.rcodes'));
}

function buildField(doc) {
  const field = make(doc, 'div', 'so-field');
  field.setAttribute('aria-hidden', 'true');
  field.appendChild(make(doc, 'i', 'so-glow so-glow-a'));
  field.appendChild(make(doc, 'i', 'so-glow so-glow-b'));
  for (let n = 1; n <= MOTES; n++) {
    const mote = make(doc, 'i', n % 2 === 0 ? 'so-mote so-thin' : 'so-mote'); // a phone keeps the odd half
    mote.setAttribute('data-n', String(n));
    field.appendChild(mote);
  }
  for (let n = 1; n <= LEAVES; n++) {
    const leaf = make(doc, 'i', n % 2 === 0 ? 'so-leaf so-thin' : 'so-leaf');
    leaf.setAttribute('data-n', String(n));
    field.appendChild(leaf);
  }
  return field;
}

function buildHero(doc) {
  const fig = make(doc, 'figure', 'balm-logo-hero');
  const img = make(doc, 'img');
  for (const [k, v] of Object.entries({ src: MASTER, width: '1024', height: '1024', alt: MASTER_ALT, decoding: 'sync' })) img.setAttribute(k, v);
  const cap = make(doc, 'figcaption', 'balm-logo-caption');
  cap.textContent = CAPTION;
  fig.appendChild(img);
  fig.appendChild(cap);
  return fig;
}

function buildRibbon(doc, plan, travel) {
  const ol = make(doc, 'ol', 'so-steps');
  const total = plan.labels.length;
  ol.setAttribute('data-so-n', String(total));
  ol.setAttribute('aria-label', plan.index >= total ? `All ${total} steps done` : `Step ${plan.index + 1} of ${total}: ${plan.labels[plan.index]}`);
  plan.labels.forEach((label, i) => {
    const done = i < plan.index;
    const li = make(doc, 'li', `so-step ${done ? 'is-done' : i === plan.index ? 'is-cur' : 'is-next'}`);
    if (i === plan.index) li.setAttribute('aria-current', 'step');
    if (i > 0) {
      const link = make(doc, 'i', 'so-link');
      link.setAttribute('aria-hidden', 'true');
      link.appendChild(make(doc, 'i'));
      li.appendChild(link);
    }
    const bead = make(doc, 'span', 'so-bead');
    if (done) {
      const svg = doc.createElementNS(SVG_NS, 'svg');
      svg.setAttribute('class', 'so-check');
      svg.setAttribute('viewBox', '0 0 16 16');
      svg.setAttribute('aria-hidden', 'true');
      const path = doc.createElementNS(SVG_NS, 'path');
      path.setAttribute('d', 'M3.4 8.6l3 3 6.2-7');
      svg.appendChild(path);
      bead.appendChild(svg);
    } else {
      bead.textContent = String(i + 1);
    }
    li.appendChild(bead);
    const name = make(doc, 'span', 'so-step-t');
    name.textContent = label;
    li.appendChild(name);
    if (travel === 'forward' && i === plan.index - 1) li.classList.add('so-settle'); // the step just finished
    if (travel === 'forward' && i === plan.index) li.classList.add('so-arrive');
    ol.appendChild(li);
  });
  return ol;
}

/** A row someone can type in or press. */
function holdsControl(node) {
  const tag = String(node.tagName).toUpperCase();
  if (tag === 'BUTTON' || tag === 'INPUT') return true;
  return typeof node.querySelector === 'function' && !!(node.querySelector('input') || node.querySelector('button'));
}

/** Give each row of the card its slot in the entrance. A <form> is opened up so its fields
 *  arrive one by one; the empty "signing in as" slot and anything holding a secret are left
 *  exactly as they are. Returns how many rows were given a slot. */
export function stagger(card, cls) {
  let i = 0;
  const mark = (node) => {
    if (!node.classList || holdsSecret(node)) return;
    if (node.getAttribute('id') === 'who-slot') return; // rebuilt on every keystroke by login.js
    node.classList.add(cls);
    if (holdsControl(node)) node.classList.add('so-live'); // visible from the first frame (signon.css)
    node.setAttribute('data-so-i', String(Math.min(i, SLOT_MAX)));
    i += 1;
  };
  for (const child of Array.from(card.children)) {
    if (String(child.tagName).toUpperCase() === 'FORM') for (const row of Array.from(child.children)) mark(row);
    else mark(child);
  }
  return i;
}

/** "Your records, your keys, your proof." -> three spans with the same words, so each
 *  phrase can take its ink in turn. The text of the line does not change. */
export function splitPhrases(doc, line) {
  const text = line.textContent;
  const parts = String(text).match(/[^,]+(?:,\s*|$)/g);
  if (!parts || parts.length !== 3 || parts.join('') !== text) return false;
  while (line.firstChild) line.removeChild(line.firstChild);
  parts.forEach((part, n) => {
    const span = make(doc, 'span', 'so-ph');
    span.setAttribute('data-so-ph', String(n + 1));
    span.textContent = part;
    line.appendChild(span);
  });
  return true;
}

export function createSignon(env = {}) {
  const strict = env.strict === true; // tests: let a fault surface instead of swallowing it
  let st = null; // per-document state; a new document (a test, never the real page) starts over

  const docOf = (root) => env.document || (root && root.ownerDocument) || (typeof document !== 'undefined' ? document : null);
  const winOf = (doc) => env.window || (doc && doc.defaultView) || (typeof window !== 'undefined' ? window : null);
  const later = (fn, ms) => {
    const set = env.setTimeout || setTimeout;
    const id = set(fn, ms);
    if (id && typeof id.unref === 'function') id.unref();
    return id;
  };
  const cancel = (id) => { if (id !== null && id !== undefined) (env.clearTimeout || clearTimeout)(id); };

  function stateFor(doc, win) {
    if (st && st.doc === doc) return st;
    if (st) teardown();
    st = { doc, win, field: null, onVis: null, dress: null, heroOk: null, last: null, flow: null, plan: null, root: null, firstStep: true,
      hero: null, veilTimer: null, veilDone: null, cssWait: null };
    return st;
  }

  function setPaused(doc, hidden) {
    if (hidden) doc.documentElement.setAttribute('data-so-paused', '');
    else doc.documentElement.removeAttribute('data-so-paused');
  }

  /** Once per page: the stylesheet, the ambient field behind the page, the tab-hidden pause. */
  function stage(s) {
    ensureCss(s.doc);
    if (!s.field) {
      s.field = buildField(s.doc);
      s.doc.body.insertBefore(s.field, s.doc.body.firstChild);
    }
    if (!s.onVis) {
      s.onVis = () => setPaused(s.doc, s.doc.hidden === true || s.doc.visibilityState === 'hidden');
      s.doc.addEventListener('visibilitychange', s.onVis);
      s.onVis();
    }
  }

  function dropVeil(s) {
    cancel(s.veilTimer);
    s.veilTimer = null;
    const done = s.veilDone;
    s.veilDone = null;
    if (done) done();
  }

  /** The tree grows: cover the picture with a sheet of its own background colour and let
   *  signon.css slide it off once the picture is there. The sheet is removed afterwards. */
  function unveil(s, fig) {
    const img = fig.querySelector('img');
    if (!img || typeof img.addEventListener !== 'function') return;
    const veil = make(s.doc, 'span', 'so-veil');
    veil.setAttribute('aria-hidden', 'true');
    const sheet = make(s.doc, 'i');
    veil.appendChild(sheet);
    fig.appendChild(veil);
    let over = false;
    const grow = () => { if (!over) fig.classList.add('so-grow'); };
    const end = () => {
      if (over) return;
      over = true;
      img.removeEventListener('load', grow);
      img.removeEventListener('error', end);
      sheet.removeEventListener('animationend', end);
      if (veil.parentNode) veil.parentNode.removeChild(veil);
    };
    s.veilDone = end;
    sheet.addEventListener('animationend', end);
    if (img.complete === true && img.naturalWidth > 0) grow();
    else { img.addEventListener('load', grow); img.addEventListener('error', end); }
    s.veilTimer = later(() => { s.veilTimer = null; s.veilDone = null; end(); }, VEIL_GIVE_UP_MS);
  }

  /** The artwork beside the form. Set-up screens already carry it (login.js draws it); the
   *  returning sign-in screens get the same figure, kept across draws so it never reloads. */
  function hero(s, layout, card, state, first, still) {
    dropVeil(s);
    let fig = layout.querySelector('.balm-logo-hero');
    if (!fig) {
      if (!s.heroOk) return; // this page view began plain: the form stays where it is
      if (!s.hero) s.hero = buildHero(s.doc);
      fig = s.hero;
      fig.classList.remove('so-grow');
      layout.insertBefore(fig, card);
      layout.classList.add('so-two');
    }
    fig.classList.add('so-hero');
    fig.classList.remove('so-hero-m', 'so-hero-s');
    // on a phone the screens with work to do (scan, copy codes) keep the picture small
    fig.classList.add(state === 'enroll' || state === 'recovery' ? 'so-hero-s' : 'so-hero-m');
    if (first && !still) unveil(s, fig);
  }

  /** A rule that has just been met pops once; when all are met the button takes one pass
   *  of light. login.js rebuilds the list on every keystroke, so "just met" is worked out
   *  here from the draw before. Nothing is added while the page must stay still. */
  function watchRules(s, card) {
    const pw = card.querySelector('#in-pw');
    const rules = card.querySelector('#pw-rules');
    if (!pw || !rules || typeof pw.addEventListener !== 'function') return;
    const button = card.querySelector('.btn-primary');
    const met = new Map();
    for (const li of Array.from(rules.children)) met.set(li.getAttribute('data-rule'), li.classList.contains('ok'));
    let all = met.size > 0 && Array.from(met.values()).every(Boolean);
    pw.addEventListener('input', () => {
      try {
        const still = motionReduced(s.doc, s.win);
        let every = true, count = 0;
        for (const li of Array.from(rules.children)) {
          const id = li.getAttribute('data-rule');
          const ok = li.classList.contains('ok');
          if (ok && met.get(id) === false && !still) li.classList.add('so-pop');
          met.set(id, ok);
          every = every && ok;
          count += 1;
        }
        every = every && count > 0;
        if (button) {
          if (every && !all && !still) button.classList.add('so-ready');
          else if (!every) button.classList.remove('so-ready');
        }
        all = every;
      } catch (e) { if (strict) throw e; }
    });
  }

  /** Between the press and the answer the button shows that something is happening. The
   *  button is not disabled and nothing about the submit changes. */
  function watchSubmit(card) {
    const form = card.querySelector('form');
    if (!form || typeof form.addEventListener !== 'function') return;
    form.addEventListener('submit', () => {
      const button = card.querySelector('.btn-primary');
      if (button) button.classList.remove('so-ready');
      card.classList.add('so-busy'); // gone with the card at the next draw
    });
  }

  /** Put the ribbon after the brand (it is pinned beside it by signon.css). */
  function ribbon(doc, card, plan, travel) {
    const brand = card.querySelector('.login-brand');
    if (!brand || brand.parentNode !== card || card.querySelector('.so-steps')) return null;
    const rows = Array.from(card.children);
    const ol = buildRibbon(doc, plan, travel);
    card.insertBefore(ol, rows[rows.indexOf(brand) + 1] || null);
    return ol;
  }

  /** The stylesheet was still on its way when a card was drawn. When it lands, add to the
   *  card that is on screen THEN only what cannot move anything: the ribbon in its corner,
   *  the gold hairlines of the artwork, and the growth of a picture that has not arrived
   *  yet. No row is staggered (the form is already in use) and nothing is resized. */
  function whenCss(s) {
    if (s.cssWait) return;
    const link = typeof s.doc.getElementById === 'function' ? s.doc.getElementById(CSS_ID) : null;
    if (!link || typeof link.addEventListener !== 'function') return;
    const landed = () => {
      link.removeEventListener('load', landed);
      s.cssWait = null;
      try {
        if (st !== s || !s.root || !s.plan || !cssReady(s.doc, s.win)) return;
        const card = s.root.querySelector('.login-card');
        if (!card) return;
        const still = motionReduced(s.doc, s.win);
        const ol = hasSteps(s.last) ? ribbon(s.doc, card, s.plan, 'same') : null;
        if (ol && !still) ol.classList.add('so-rise');
        const fig = s.root.querySelector('.balm-logo-hero');
        if (fig && !fig.classList.contains('so-hero')) {
          fig.classList.add('so-hero');
          const img = fig.querySelector('img');
          if (!still && s.firstStep && img && img.complete !== true && !s.veilDone) unveil(s, fig);
        }
      } catch (e) { if (strict) throw e; }
    };
    s.cssWait = { link, landed };
    link.addEventListener('load', landed);
  }

  function run(root, machine) {
    const doc = docOf(root);
    const win = winOf(doc);
    if (!root || !machine || !capable(doc, win)) return;
    const s = stateFor(doc, win);
    stage(s);
    const state = String(machine.state || '');
    const travel = travelOf(s.last, state);
    const plan = stepsFor(state, s.flow);
    const still = motionReduced(doc, win);
    /* Two kinds of dressing.
     *  - What changes the card's layout (the artwork beside a sign-in form, its size on a
     *    phone, the line under "Signed in") or replays an entrance is decided when a card
     *    is NEW (first draw, or a change of step) and kept for every redraw of that step,
     *    so nothing appears or moves under the person's cursor. If signon.css had not been
     *    applied at the first draw, the returning sign-in screens stay one column for this
     *    page view.
     *  - The ribbon is pinned in the card's corner and moves nothing, so it is drawn on any
     *    draw once the stylesheet is there, and added the moment the stylesheet lands. */
    const ready = cssReady(doc, win);
    if (travel !== 'same' || s.dress === null) s.dress = ready;
    if (s.heroOk === null) s.heroOk = s.dress;
    if (travel !== 'first' && travel !== 'same') s.firstStep = false;
    s.last = state;
    s.flow = plan.flow;
    s.plan = plan;
    s.root = root;

    root.classList.add('so-on');
    root.setAttribute('data-so-state', state);
    root.setAttribute('data-so-travel', travel);

    const layout = root.querySelector('.balm-logo-layout');
    const card = root.querySelector('.login-card');
    if (!layout || !card) return;

    watchSubmit(card);
    if (state === 'invite') watchRules(s, card);
    const error = card.querySelector('.form-error');
    if (error && !still) error.classList.add('so-error');
    // a screen with no form is not a step: it gets the stage and the artwork, no ribbon
    if (ready && hasSteps(state)) ribbon(doc, card, plan, still ? 'same' : travel);
    else if (!ready) whenCss(s);
    if (!s.dress) return;

    hero(s, layout, card, state, travel === 'first', still);

    if (state === 'done') {
      const go = make(doc, 'div', 'so-go');
      go.setAttribute('aria-hidden', 'true');
      go.appendChild(make(doc, 'i'));
      card.appendChild(go);
    }
    if (still) return;
    if (travel === 'first') {
      stagger(card, 'so-rise');
      const line = state === 'credentials' ? card.querySelector('.login-alt') : null;
      if (line) splitPhrases(doc, line);
    } else if (travel !== 'same') {
      stagger(card, 'so-slide');
    }
  }

  function teardown() {
    if (!st) return;
    const s = st;
    st = null;
    dropVeil(s);
    if (s.cssWait) { s.cssWait.link.removeEventListener('load', s.cssWait.landed); s.cssWait = null; }
    if (s.onVis) s.doc.removeEventListener('visibilitychange', s.onVis);
    if (s.field && s.field.parentNode) s.field.parentNode.removeChild(s.field);
    if (s.hero && s.hero.parentNode) s.hero.parentNode.removeChild(s.hero);
    s.doc.documentElement.removeAttribute('data-so-paused');
  }

  return {
    /** Dress the card login.js has just drawn. Never throws; never changes behaviour. */
    present(root, machine) {
      try { run(root, machine); } catch (e) { if (strict) throw e; }
    },
    /** Before the first card: link the stylesheet and start the ambient field behind the page. */
    prepare(root) {
      try {
        const doc = docOf(root);
        const win = winOf(doc);
        ensureCss(doc);
        if (!capable(doc, win)) return;
        stage(stateFor(doc, win));
        if (root && root.classList) root.classList.add('so-on');
      } catch (e) { if (strict) throw e; }
    },
    /** Remove everything this module added outside the card (field, listener, pause mark). */
    destroy() { try { teardown(); } catch (e) { if (strict) throw e; } },
    /** For tests: 'full' | 'plain' | null (no card drawn yet). */
    get mode() { return !st || st.dress === null ? null : st.dress ? 'full' : 'plain'; },
  };
}

/** The page's one instance (login.js calls signon.present after every draw). */
export const signon = createSignon();
if (typeof document !== 'undefined') signon.prepare(document.getElementById ? document.getElementById('login-root') : null);
