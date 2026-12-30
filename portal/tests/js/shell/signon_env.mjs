/* A browser-shaped environment for the sign-on motion tests, built on the kit's DOM stub.
 * The stub alone has no <head>, no document events, no matchMedia and no computed style,
 * which is exactly what "no real browser" looks like to signon_motion.js (it then does
 * nothing). This adds those pieces so the animated paths can be driven. Synthetic data only. */
import { installDom } from '../kit/domstub.mjs';

export const SYN = Object.freeze({
  email: 'pat@example.test',
  password: 'correct-horse-battery-9',
  secret: 'SYNTHETICKEY234',
  codes: Object.freeze(['abcd2345-efgh6789', 'jkmn2345-pqrs6789']),
  token: 'synthetic-invite-0001',
});

/** installDom() plus a head, document listeners and a window that answers the two questions
 *  the motion module asks: "reduce motion?" and "has signon.css been applied?". */
export function browser({ reduce = false, css = true } = {}) {
  const doc = installDom();
  doc.head = doc.createElement('head');
  doc.documentElement.insertBefore(doc.head, doc.body);
  const listeners = new Map();
  doc.addEventListener = (type, fn) => { if (!listeners.has(type)) listeners.set(type, []); listeners.get(type).push(fn); };
  doc.removeEventListener = (type, fn) => { const a = listeners.get(type) || []; const i = a.indexOf(fn); if (i >= 0) a.splice(i, 1); };
  doc.hidden = false;
  doc.visibilityState = 'visible';
  doc.activeElement = null;
  const flags = { reduce, css };
  const win = {
    matchMedia: (query) => ({ matches: flags.reduce && /prefers-reduced-motion:\s*reduce/.test(query) }),
    getComputedStyle: () => ({ getPropertyValue: (name) => (name === '--so-ready' && flags.css ? ' 1' : '') }),
  };
  return {
    doc, win, flags,
    listening: (type) => (listeners.get(type) || []).length,
    fire(type, ev = {}) { for (const fn of (listeners.get(type) || []).slice()) fn({ type, ...ev }); },
  };
}

/** Timers that never run by themselves: the test decides when (or whether) they fire. */
export function fakeTimers() {
  let seq = 0;
  const pending = new Map();
  return {
    setTimeout: (fn, ms) => { seq += 1; pending.set(seq, { fn, ms }); return seq; },
    clearTimeout: (id) => { pending.delete(id); },
    get size() { return pending.size; },
    delays: () => Array.from(pending.values()).map((t) => t.ms),
    runAll() { for (const [id, t] of Array.from(pending)) { pending.delete(id); t.fn(); } },
  };
}

/** Every class on a node and its descendants that this module could have put there. */
export function soMarks(node) {
  const out = [];
  const walk = (n) => {
    if (n.nodeType !== 1) return;
    const cls = (n.getAttribute('class') || '') + ' ' + n.classList.value;
    for (const c of new Set(cls.split(/\s+/).filter(Boolean))) if (c.startsWith('so-')) out.push(c);
    for (const a of n.attributes.keys()) if (a.startsWith('data-so-')) out.push(a);
    for (const c of n.childNodes) walk(c);
  };
  walk(node);
  return out;
}

/** Mount the real login.js on a fresh #login-root. With `capable` the page's own motion
 *  instance (the one login.js calls) is live; without it that instance is a no-op and the
 *  test dresses the card with an instance of its own. */
export async function mountLogin(tag, { path = '/login', search = '', capable = false, reduce = false, css = true } = {}) {
  const env = browser({ reduce, css });
  const root = env.doc.createElement('div');
  root.setAttribute('id', 'login-root');
  env.doc.body.appendChild(root);
  const assigns = [];
  const location = { pathname: path, search, assign(u) { assigns.push(u); } };
  globalThis.window = capable ? { location, matchMedia: env.win.matchMedia, getComputedStyle: env.win.getComputedStyle } : { location };
  const calls = [];
  const replies = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    if (String(url).startsWith('/api/auth/invite/') && (!init || !init.method)) return { ok: true, json: async () => ({ ok: true, data: { email: SYN.email } }) };
    calls.push({ url, body: init && init.body ? JSON.parse(init.body) : null });
    const r = replies.shift() || { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } };
    if (r.throws) throw new TypeError('Failed to fetch');
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  };
  await import(`../../../static/shell/login.js?so=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  const submit = async () => {
    const form = root.querySelector('form');
    for (const fn of (form.listeners.get('submit') || []).slice()) await fn.call(form, { preventDefault() {} });
    await new Promise((resolve) => setImmediate(resolve));
  };
  const click = async (node) => { for (const fn of (node.listeners.get('click') || []).slice()) await fn.call(node, {}); };
  const type = (sel, value) => { const n = root.querySelector(sel); n.value = value; n.dispatch('input'); return n; };
  return { ...env, root, calls, replies, assigns, submit, click, type, restore() { globalThis.fetch = originalFetch; } };
}

export const ok = (data) => ({ status: 200, body: { ok: true, data } });
export const refused = (status, code, message) => ({ status, body: { ok: false, error: { code, message } } });
