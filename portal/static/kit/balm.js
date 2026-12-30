/* BALM kit — balm.js. Exports the CONTRACT §7 surface.
 * Safety rules baked in: DOM built with h() uses textContent for text (never innerHTML),
 * refuses `on*` handler attributes and javascript:/vbscript: URLs; no inline handlers
 * anywhere (CSP script-src 'self' with no 'unsafe-inline'). No external URLs. */

export class ApiError extends Error {
  constructor(code, status, message) {
    super(message || code || 'request failed');
    this.name = 'ApiError';
    this.code = code || 'internal';
    this.status = status || 0;
  }
}

/* ------------------------------------------------------------------ DOM builder */

const SVG_TAGS = new Set(['svg', 'path', 'g', 'circle', 'rect', 'line', 'polyline', 'polygon', 'text', 'title', 'use', 'defs', 'symbol', 'stop', 'linearGradient', 'tspan']);
const SVG_NS = 'http://www.w3.org/2000/svg';
const URL_ATTRS = new Set(['href', 'src', 'action', 'formaction', 'xlink:href', 'background', 'poster']);

function dangerousUrl(v) {
  const s = String(v).trim().toLowerCase().replace(/[\x00-\x1f\x7f\s]+/g, '');
  return s.startsWith('javascript:') || s.startsWith('vbscript:') || s.startsWith('data:text/html');
}

function setAttr(el, name, v) {
  const lname = name.toLowerCase();
  if (/^on/.test(lname)) throw new TypeError(`h(): refusing event handler attribute "${name}" (use addEventListener)`);
  if (lname === 'innerhtml' || lname === 'outerhtml' || lname === 'srcdoc' || lname === 'src') {
    // src/srcdoc only refused when the URL is dangerous; src itself is allowed for same-origin use
    if (lname === 'innerhtml' || lname === 'outerhtml' || lname === 'srcdoc') throw new TypeError(`h(): refusing raw-HTML attribute "${name}"`);
  }
  if (URL_ATTRS.has(lname) && dangerousUrl(v)) throw new TypeError(`h(): refusing dangerous URL in "${name}": ${String(v).slice(0, 40)}`);
  if (!/^[a-zA-Z_:][-a-zA-Z0-9_:.]*$/.test(name)) throw new TypeError(`h(): invalid attribute name "${name}"`);
  if (lname === 'class') {
    el.setAttribute('class', Array.isArray(v) ? v.filter(Boolean).join(' ') : v);
  } else if (name === 'dataset' && v && typeof v === 'object') {
    for (const [dk, dv] of Object.entries(v)) el.setAttribute('data-' + dk.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()), dv);
  } else if (v === true) {
    el.setAttribute(name, '');
  } else {
    el.setAttribute(name, v);
  }
}

function appendChild(el, c) {
  if (c === null || c === undefined || c === false || c === true) return;
  if (Array.isArray(c)) { for (const g of c) appendChild(el, g); return; }
  if (c instanceof Node) { el.appendChild(c); return; }
  el.appendChild(document.createTextNode(String(c)));
}

/** h(tag, attrs|null, ...children) — safe DOM builder. Text goes through textContent
 *  (via text nodes) ONLY; `on*` attrs and javascript: URLs throw. */
export function h(tag, attrs, ...children) {
  if (typeof tag !== 'string' || !/^[a-zA-Z][a-zA-Z0-9-]*$/.test(tag)) throw new TypeError(`h(): invalid tag "${tag}"`);
  const el = SVG_TAGS.has(tag) ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  if (attrs) {
    if (typeof attrs !== 'object') throw new TypeError('h(): attrs must be an object or null');
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      setAttr(el, k, v);
    }
  }
  for (const c of children) appendChild(el, c);
  return el;
}

export const el = {
  /** Remove all children of a node. */
  clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; },
};

/** Inline icon: <svg class="ic"><use href="#i-name"/></svg> (sprite loaded by loadIcons). */
export function icon(name, cls) {
  return h('svg', { class: cls ? `ic ${cls}` : 'ic', 'aria-hidden': 'true' },
    h('use', { href: `#i-${name}` }));
}

/** Fetch /static/kit/icons.svg and mount the sprite once (DOMParser — never innerHTML). */
export async function loadIcons(href = '/static/kit/icons.svg') {
  if (typeof document === 'undefined') return;
  if (document.getElementById('balm-icons')) return;
  const res = await fetch(href);
  if (!res.ok) return;
  const doc = new DOMParser().parseFromString(await res.text(), 'image/svg+xml');
  const sprite = doc.documentElement;
  sprite.setAttribute('id', 'balm-icons');
  sprite.setAttribute('aria-hidden', 'true');
  sprite.setAttribute('hidden', '');
  document.body.appendChild(document.adoptNode(sprite));
}

/* ------------------------------------------------------------------ api */

let csrfPromise = null;

function ensureCsrf() {
  if (!csrfPromise) {
    csrfPromise = fetch('/api/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((body) => {
        const tok = body && body.ok && body.data && body.data.csrf ? body.data.csrf : null;
        if (!tok) csrfPromise = null; // retry next time
        return tok;
      })
      .catch(() => { csrfPromise = null; return null; });
  }
  return csrfPromise;
}

function shouldRedirect401() {
  try {
    if (typeof location === 'undefined') return false;
    const p = location.pathname || '/';
    return !(p.startsWith('/login') || p.startsWith('/invite'));
  } catch { return false; }
}

/** Where a signed-out browser goes: /login, carrying the card it was on as
 *  ?next= so sign-in returns there (login.js checks it again with safeNext).
 *  Only in-app card paths are carried; home is the default and needs nothing. */
export function loginUrl(loc) {
  try {
    const l = loc || (typeof location !== 'undefined' ? location : null);
    const path = l && typeof l.pathname === 'string' ? l.pathname : '';
    if (!/^\/(app\/[a-z][a-z0-9-]*|admin)\/?$/.test(path)) return '/login';
    const search = typeof l.search === 'string' && /^\?[\x21-\x7e]{1,400}$/.test(l.search) ? l.search : '';
    return `/login?next=${encodeURIComponent(path + search)}`;
  } catch { return '/login'; }
}

function redirectLogin() {
  try {
    if (typeof location !== 'undefined') location.assign(loginUrl(location));
  } catch { /* non-browser */ }
}

/** Leave for /login only when the session itself is gone. A 401 does that —
 *  except `reauth_failed` (a signed-in person typed a wrong current password
 *  or code: the server answers 403, and even a 401 with that code must keep
 *  the form on screen), `reauth_locked` (too many wrong tries: the server
 *  answers 429 and the person is still signed in; same rule) and calls that
 *  opt out with {authRedirect: false}. The caller gets the ApiError with the
 *  server's sentence in `message` and shows it. */
function leaveOn401(status, err, opts) {
  if (status !== 401) return false;
  if (err && err.code === 'reauth_failed') return false;
  if (err && err.code === 'reauth_locked') return false;
  if (opts && opts.authRedirect === false) return false;
  return shouldRedirect401();
}

/** The browser's IANA time zone ("America/New_York"), '' when unknown. Sent as
 *  X-BALM-TZ so the server's "today" is the person's calendar day, not UTC's. */
export function browserTimeZone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof tz === 'string' && /^[A-Za-z][A-Za-z0-9_+\-/]{0,63}$/.test(tz) ? tz : '';
  } catch { return ''; }
}

function mapErrorBody(body, status, fallbackText) {
  if (body && body.ok === false && body.error && typeof body.error === 'object') {
    return new ApiError(body.error.code, status, body.error.message || '');
  }
  return new ApiError(status >= 500 ? 'internal' : 'bad_request', status, fallbackText || '');
}

/** api(path, {method='GET', body, signal, authRedirect=true}) -> parsed `data` of the
 *  {ok,data} envelope. Adds X-BALM-CSRF (from GET /api/auth/session) on non-GET/HEAD and
 *  X-BALM-TZ (the browser's time zone); throws ApiError; 401 -> redirect to /login
 *  (skipped on /login and /invite pages, for `reauth_failed` / `reauth_locked`, and with
 *  authRedirect:false). */
export async function api(path, opts = {}) {
  const method = (opts.method || 'GET').toUpperCase();
  const tz = browserTimeZone();
  const headers = { Accept: 'application/json', ...(tz ? { 'X-BALM-TZ': tz } : {}), ...(opts.headers || {}) };
  const init = { method, credentials: 'same-origin', headers, signal: opts.signal || undefined };
  if (method !== 'GET' && method !== 'HEAD') {
    const tok = await ensureCsrf();
    if (tok) headers['X-BALM-CSRF'] = tok;
    if (opts.body !== undefined && opts.body !== null) {
      init.body = JSON.stringify(opts.body);
      headers['Content-Type'] = 'application/json';
    }
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError('network', 0, 'network error');
  }
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  if (!res.ok) {
    const err = body ? mapErrorBody(body, res.status, res.statusText) : new ApiError('network', res.status, res.statusText || '');
    if (leaveOn401(res.status, err, opts)) redirectLogin();
    throw err;
  }
  if (body && body.ok === true) return body.data !== undefined ? body.data : body;
  if (body && body.ok === false) throw mapErrorBody(body, res.status, '');
  return body;
}

/** apiStream(path, {method='POST', body, onEvent(event), signal}) -> the final event's data.
 *  For a route that answers one JSON object per line (application/x-ndjson, ERRATA E40):
 *  every line but the last is handed to onEvent as it arrives; a line {"type": "done", ...}
 *  resolves with it, {"type": "error", code, message} rejects with an ApiError. A refusal
 *  before the stream starts (400, 401, 409, 429 ...) is the usual ApiError, as api() gives. */
export async function apiStream(path, opts = {}) {
  const method = (opts.method || 'POST').toUpperCase();
  const tz = browserTimeZone();
  const headers = { Accept: 'application/x-ndjson', ...(tz ? { 'X-BALM-TZ': tz } : {}) };
  const init = { method, credentials: 'same-origin', headers, signal: opts.signal || undefined };
  const tok = await ensureCsrf();
  if (tok) headers['X-BALM-CSRF'] = tok;
  if (opts.body !== undefined && opts.body !== null) {
    init.body = JSON.stringify(opts.body);
    headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError('network', 0, 'network error');
  }
  const type = (res.headers && typeof res.headers.get === 'function' && res.headers.get('content-type')) || '';
  if (!res.ok || !type.includes('application/x-ndjson')) {
    let body = null;
    try { body = await res.json(); } catch { body = null; }
    if (!res.ok) {
      const err = body ? mapErrorBody(body, res.status, res.statusText) : new ApiError('network', res.status, res.statusText || '');
      if (leaveOn401(res.status, err, opts)) redirectLogin();
      throw err;
    }
    if (body && body.ok === false) throw mapErrorBody(body, res.status, '');
    return body && body.ok === true ? body.data : body; // a server that answered all at once
  }
  let done = null;
  const take = (line) => {
    const text = line.trim();
    if (!text) return;
    let event;
    try { event = JSON.parse(text); } catch { return; }
    if (event && event.type === 'done') { done = event; return; }
    if (event && event.type === 'error') throw new ApiError(event.code || 'internal', 503, event.message || '');
    if (typeof opts.onEvent === 'function') { try { opts.onEvent(event); } catch { /* a page's own bug */ } }
  };
  if (res.body && typeof res.body.getReader === 'function') {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    for (;;) {
      let part;
      try { part = await reader.read(); } catch {
        if (done) break; // the whole answer had arrived before the connection dropped (ERRATA E41)
        throw new ApiError('network', 0, 'the answer was cut off');
      }
      if (part.done) break;
      buf += decoder.decode(part.value, { stream: true });
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) { take(buf.slice(0, nl)); buf = buf.slice(nl + 1); }
    }
    take(buf + decoder.decode());
  } else {
    for (const line of String(await res.text()).split('\n')) take(line);
  }
  if (!done) throw new ApiError('network', 0, 'the answer was cut off');
  return done;
}

/** Test hook: reset the cached CSRF token. */
export function _resetCsrf() { csrfPromise = null; }

/* ------------------------------------------------------------------ upload (XHR for progress) */

/** upload(path, files, {onProgress(loaded,total,pct), field='file', signal}) -> parsed data.
 *  files: File | Blob | FileList | Array<File|Blob>. Anything else (strings,
 *  [name, file] pairs, plain objects) is refused with an ApiError before a
 *  request is made, instead of failing inside FormData. */
export function upload(path, files, opts = {}) {
  return new Promise((resolve, reject) => {
    let list;
    try {
      // A lone File/Blob, or anything that is not a list at all, is one entry.
      list = files == null ? [] : (files instanceof Blob || typeof files !== 'object' ? [files] : Array.from(files));
    } catch { list = [null]; }
    const form = new FormData();
    const field = opts.field || 'file';
    if (list.length === 0) { reject(new ApiError('bad_request', 0, 'no files')); return; }
    if (list.some((f) => !(f instanceof Blob))) {
      reject(new ApiError('bad_request', 0, 'Only files can be uploaded. Choose the file again.'));
      return;
    }
    list.forEach((f, i) => {
      const name = f && f.name ? f.name : `blob-${i}`;
      form.append(field, f, name);
    });
    // ERRATA E38: a server busy taking in other uploads (503 upload_busy) is
    // asked again, twice, before its message is shown.
    const waits = Array.isArray(opts.busyRetryMs) ? opts.busyRetryMs : UPLOAD_BUSY_RETRY_MS;
    let attempt = 0;
    const send = () => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', path);
      xhr.responseType = 'text';
      xhr.setRequestHeader('Accept', 'application/json');
      const tz = browserTimeZone();
      if (tz) xhr.setRequestHeader('X-BALM-TZ', tz);
      ensureCsrf().then((tok) => {
        if (tok) xhr.setRequestHeader('X-BALM-CSRF', tok);
        if (opts.signal) {
          if (opts.signal.aborted) { xhr.abort(); return; }
          opts.signal.addEventListener('abort', () => xhr.abort(), { once: true });
        }
        xhr.send(form);
      });
      if (xhr.upload && typeof xhr.upload.addEventListener === 'function') {
        xhr.upload.addEventListener('progress', (ev) => {
          if (ev && ev.lengthComputable && typeof opts.onProgress === 'function') {
            opts.onProgress(ev.loaded, ev.total, Math.round((ev.loaded / ev.total) * 100));
          }
        });
      }
      xhr.addEventListener('load', () => {
        let body = null;
        try { body = JSON.parse(xhr.responseText); } catch { body = null; }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(body && body.ok === true && body.data !== undefined ? body.data : body);
          return;
        }
        const err = body ? mapErrorBody(body, xhr.status, xhr.statusText) : new ApiError('network', xhr.status, xhr.statusText || '');
        if (err.code === 'upload_busy' && attempt < waits.length && !(opts.signal && opts.signal.aborted)) {
          const wait = Number(waits[attempt]) || 0;
          attempt += 1;
          setTimeout(() => {
            if (opts.signal && opts.signal.aborted) { reject(new ApiError('aborted', 0, 'upload aborted')); return; }
            send();
          }, wait);
          return;
        }
        if (leaveOn401(xhr.status, err, opts)) redirectLogin();
        reject(err);
      });
      xhr.addEventListener('error', () => reject(new ApiError('network', 0, 'upload failed')));
      xhr.addEventListener('abort', () => reject(new ApiError('aborted', 0, 'upload aborted')));
    };
    send();
  });
}

/** How long upload() waits before asking a busy server again (ERRATA E38). */
export const UPLOAD_BUSY_RETRY_MS = Object.freeze([5000, 15000]);

/* ------------------------------------------------------------------ format */

const dateFmt = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
const dateFmtUtc = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
const monthFmtUtc = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', timeZone: 'UTC' });
const dateTimeFmt = new Intl.DateTimeFormat(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });

/** fmtDate(iso) -> "Mar 4, 2026" or "Mar 4, 2026, 14:03"; '—' for null/invalid.
 *  Date-only ISO (no time zone) is formatted in UTC so medical as-of dates never shift.
 *  A partial date shows only what it has: "2026", "May 2026" (ERRATA E41). */
export function fmtDate(iso) {
  if (iso === null || iso === undefined || iso === '') return '—';
  const s = String(iso);
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return '—';
  if (/^\d{4}$/.test(s.trim())) return s.trim();
  if (/^\d{4}-\d{2}$/.test(s.trim())) return monthFmtUtc.format(d);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s.trim())) return dateFmtUtc.format(d);
  const hasTime = /[T ]\d{1,2}:\d{2}/.test(s);
  return hasTime ? dateTimeFmt.format(d) : dateFmt.format(d);
}

/** fmtNumber(n, {digits}) -> locale number; '—' for null/NaN. */
export function fmtNumber(n, opts = {}) {
  if (n === null || n === undefined || n === '') return '—';
  const v = typeof n === 'number' ? n : Number(n);
  if (Number.isNaN(v)) return '—';
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: opts.digits !== undefined ? opts.digits : 2 }).format(v);
}

/* ------------------------------------------------------------------ components */

const TONES = new Set(['pass', 'hold', 'fail', 'run']);

/** badge(text, tone?) -> span.badge[.tone] */
export function badge(text, tone) {
  const cls = tone && TONES.has(tone) ? ['badge', tone] : 'badge';
  return h('span', { class: cls }, String(text));
}

/** sparkline(values, {w=96, h=24, stroke, fill}) -> SVGElement polyline spark. */
export function sparkline(values, opts = {}) {
  const w = opts.w || 96, hgt = opts.h || 24, pad = 2;
  const svg = h('svg', { class: 'spark', viewBox: `0 0 ${w} ${hgt}`, width: String(w), height: String(hgt), role: 'img', 'aria-label': 'trend' });
  const vals = Array.isArray(values) ? values.map(Number).filter((v) => !Number.isNaN(v)) : [];
  let pts = '';
  if (vals.length === 1) {
    const y = hgt / 2;
    pts = `${pad},${y} ${w - pad},${y}`;
  } else if (vals.length >= 2) {
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = max - min || 1;
    const dx = (w - pad * 2) / (vals.length - 1);
    pts = vals.map((v, i) => {
      const x = pad + i * dx;
      const y = pad + (hgt - pad * 2) * (1 - (v - min) / span);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  }
  if (pts) {
    if (opts.fill !== false) {
      const area = `M ${pad},${hgt - pad} L ` + pts.replace(/ /g, ' L ') + ` L ${w - pad},${hgt - pad} Z`;
      svg.appendChild(h('path', { d: area, fill: 'currentColor', opacity: '0.12', stroke: 'none' }));
    }
    svg.appendChild(h('polyline', { points: pts, fill: 'none', stroke: opts.stroke || 'currentColor', 'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));
  }
  return svg;
}

/** emptyState(title, body?, action?) -> div.empty */
export function emptyState(title, body, action) {
  const kids = [h('h3', null, String(title))];
  if (body) kids.push(h('p', null, String(body)));
  const node = h('div', { class: 'empty' }, kids);
  if (action) node.appendChild(action);
  return node;
}

/** degraded(text) -> banner div.degraded (AI/service unavailable — never a silent failure). */
export function degraded(text) {
  return h('div', { class: 'degraded', role: 'alert' },
    icon('alert'),
    h('span', null, String(text)));
}

/** aiDraft(node, {model, sources}) -> div.ai-draft; labels content "AI draft — review before acting". */
export function aiDraft(node, meta = {}) {
  const wrap = h('div', { class: 'ai-draft' },
    h('p', { class: 'ai-flag' }, icon('spark'), 'AI draft — review before acting'),
    node);
  if (meta.model || meta.sources) {
    const foot = h('div', { class: 'ai-meta' });
    if (meta.model) foot.appendChild(h('span', null, `Model: ${meta.model}`));
    if (Array.isArray(meta.sources) && meta.sources.length) {
      foot.appendChild(h('span', null, `Sources: ${meta.sources.join(', ')}`));
    }
    wrap.appendChild(foot);
  }
  return wrap;
}

/* ------------------------------------------------------------------ toast + dialog */

let toastRegion = null;
/** At most this many toasts are on screen; a new one pushes out the oldest,
 *  and repeating a message replaces its earlier copy instead of stacking. */
export const MAX_TOASTS = 3;
let liveToasts = [];

function reducedMotion() {
  try { return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; }
}

/** toast(text, tone='hold') — transient status message; returns {close()}. */
export function toast(text, tone) {
  if (typeof document === 'undefined') return { close() {} };
  if (!toastRegion || !document.body.contains(toastRegion)) {
    toastRegion = h('div', { class: 'toast-region', role: 'status', 'aria-live': 'polite' });
    document.body.appendChild(toastRegion);
  }
  const cls = tone && TONES.has(tone) ? ['toast', tone] : 'toast';
  let timer = null;
  const t = h('div', { class: cls }, h('span', null, String(text)));
  const entry = { key: `${tone || ''}\u0000${String(text)}`, close: null };
  const close = () => {
    if (timer) clearTimeout(timer);
    liveToasts = liveToasts.filter((e) => e !== entry);
    if (t.parentNode) t.parentNode.removeChild(t);
  };
  entry.close = close;
  const x = h('button', { class: 'toast-x', type: 'button', 'aria-label': 'Dismiss' }, '\u00d7');
  x.addEventListener('click', close);
  t.appendChild(x);
  liveToasts = liveToasts.filter((e) => toastRegion.contains(e.node));
  for (const e of liveToasts.filter((e) => e.key === entry.key)) e.close();
  while (liveToasts.length >= MAX_TOASTS) liveToasts[0].close();
  entry.node = t;
  liveToasts.push(entry);
  toastRegion.appendChild(t);
  timer = setTimeout(close, reducedMotion() ? 10000 : 6000);
  return { close };
}

/** confirmDialog({title, body, confirmText='Confirm', cancelText='Cancel', danger=false})
 *  -> Promise<boolean> using a native <dialog>. */
export function confirmDialog(opts = {}) {
  if (typeof document === 'undefined') return Promise.resolve(false);
  return new Promise((resolve) => {
    const dlg = h('dialog', { class: 'dialog', 'aria-labelledby': 'dlg-t' });
    const body = h('div', { class: 'dialog-body' },
      h('h2', { id: 'dlg-t' }, String(opts.title || 'Are you sure?')),
      opts.body ? h('p', null, String(opts.body)) : null);
    const confirmBtn = h('button', { class: opts.danger ? 'btn btn-danger' : 'btn btn-primary', type: 'button', value: 'confirm' },
      String(opts.confirmText || 'Confirm'));
    const cancelBtn = h('button', { class: 'btn btn-quiet', type: 'button', value: 'cancel' },
      String(opts.cancelText || 'Cancel'));
    const actions = h('div', { class: 'dialog-actions' }, cancelBtn, confirmBtn);
    dlg.appendChild(body);
    dlg.appendChild(actions);
    const done = (val) => {
      resolve(val);
      try { if (dlg.open && typeof dlg.close === 'function') dlg.close(); } catch { /* stub */ }
      if (dlg.parentNode) dlg.parentNode.removeChild(dlg);
    };
    confirmBtn.addEventListener('click', () => done(true));
    cancelBtn.addEventListener('click', () => done(false));
    dlg.addEventListener('cancel', (ev) => { if (ev && typeof ev.preventDefault === 'function') ev.preventDefault(); done(false); });
    document.body.appendChild(dlg);
    if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
    (opts.danger ? cancelBtn : confirmBtn).focus();
  });
}

/* ------------------------------------------------------------------ ui bundle */

export const ui = { toast, confirmDialog, fmtDate, fmtNumber, sparkline, badge, emptyState, degraded, aiDraft, icon, loadIcons };

export default { api, upload, h, el, ui, icon, loadIcons, ApiError, loginUrl, browserTimeZone, toast, confirmDialog, fmtDate, fmtNumber, sparkline, badge, emptyState, degraded, aiDraft };
