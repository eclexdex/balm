/* BALM shell router — pure route resolution (CONTRACT §7), testable without a DOM.
 * /home -> /static/shell/home.js
 * /app/<id> -> /static/lanes/<id>/page.js
 * /admin -> /static/lanes/account/admin.js
 * /login, /invite/<token> -> full login.html page (not modules)
 */

const LANE_ID = /^[a-z][a-z0-9-]*$/;
const INVITE_TOKEN = /^[A-Za-z0-9_-]{8,128}$/;

/** Session payloads carry this at the top level. Unknown/old builds keep home usable. */
export function onboardingPath(state) {
  return ['art', 'consult', 'tune'].includes(state) ? '/onboard' : '/home';
}

export function normalizePath(pathname) {
  let p = String(pathname || '/');
  const q = p.indexOf('?'); if (q >= 0) p = p.slice(0, q);
  const h = p.indexOf('#'); if (h >= 0) p = p.slice(0, h);
  if (p.length > 1 && p.endsWith('/')) p = p.slice(0, -1);
  if (!p.startsWith('/')) p = '/' + p;
  return p;
}

/** resolveRoute(pathname) -> {route, id, token, module, redirect}
 *  route: 'home' | 'onboard' | 'lane' | 'admin' | 'login' | 'invite' | 'unknown' */
export function resolveRoute(pathname) {
  const p = normalizePath(pathname);
  if (p === '/' ) return { route: 'home', id: null, token: null, module: '/static/shell/home.js', redirect: '/home' };
  if (p === '/home') return { route: 'home', id: null, token: null, module: '/static/shell/home.js', redirect: null };
  if (p === '/onboard') return { route: 'onboard', id: null, token: null, module: '/static/shell/app.js', redirect: null };
  if (p === '/login') return { route: 'login', id: null, token: null, module: null, redirect: null };
  if (p.startsWith('/invite/')) {
    const token = p.slice('/invite/'.length);
    if (!INVITE_TOKEN.test(token)) return { route: 'unknown', id: null, token: null, module: null, redirect: null };
    return { route: 'invite', id: null, token, module: null, redirect: null };
  }
  if (p === '/admin') return { route: 'admin', id: 'account', token: null, module: '/static/lanes/account/admin.js', redirect: null };
  if (p === '/app/lit-team') return { route: 'lane', id: 'lit-team', token: null, module: '/static/shell/lit_team.js', redirect: null };
  if (p.startsWith('/app/')) {
    const id = p.slice('/app/'.length);
    if (!LANE_ID.test(id)) return { route: 'unknown', id: null, token: null, module: null, redirect: null };
    return { route: 'lane', id, token: null, module: `/static/lanes/${id}/page.js`, redirect: null };
  }
  if (p.startsWith('/static/') || p.startsWith('/api/')) return { route: 'unknown', id: null, token: null, module: null, redirect: null };
  return { route: 'unknown', id: null, token: null, module: null, redirect: null };
}

/** The record a link asks a card to show: "/app/visit#open=visit:<id>" (the
 *  links Ask puts under an answer and the Cases card puts beside a record).
 *  openTarget(hash or whole path) -> {type, id}, or null when there is none or
 *  it is not in that shape. The card page gets it as `ctx.open` and opens or
 *  scrolls to that record once it has loaded; a type it does not know, or a
 *  record that is gone, leaves the card as it normally opens. */
export function openTarget(hashOrPath) {
  const s = String(hashOrPath == null ? '' : hashOrPath);
  const at = s.indexOf('#');
  const m = /^open=([a-z][a-z0-9_-]{0,31}):([A-Za-z0-9][A-Za-z0-9_.:-]{0,79})$/.exec(at >= 0 ? s.slice(at + 1) : s);
  return m ? { type: m[1], id: m[2] } : null;
}

/** Where the browser should go for a given route (for links). */
export function pathFor(route, id) {
  if (route === 'home') return '/home';
  if (route === 'onboard') return '/onboard';
  if (route === 'admin') return '/admin';
  if (route === 'lane' || route === 'card') return `/app/${id}`;
  if (route === 'login') return '/login';
  return '/home';
}

/** A page to return to after sign-in (the ?next= the kit adds when a session
 *  ends on a card), or null. Only this site's own pages qualify — /home, /admin
 *  and /app/<card>, with an optional query — never a scheme, a host, a
 *  protocol-relative "//" path or a backslash. */
export function safeNext(raw) {
  if (typeof raw !== 'string' || raw.length > 512) return null;
  if (!/^\/[\x21-\x7e]*$/.test(raw) || raw.startsWith('//') || raw.includes('\\')) return null;
  const hash = raw.indexOf('#');
  const clean = hash >= 0 ? raw.slice(0, hash) : raw;
  const q = clean.indexOf('?');
  const res = resolveRoute(q >= 0 ? clean.slice(0, q) : clean);
  if (!['home', 'lane', 'admin'].includes(res.route)) return null;
  return (res.redirect || normalizePath(clean)) + (q >= 0 ? clean.slice(q) : '');
}

/** The name of the page a route shows, in the words the rail uses: the catalog
 *  title for a card, never its internal id. `titles` is {kind: title} from
 *  GET /api/home/catalog; an unlisted card falls back to a neutral name. */
export function pageName(res, titles) {
  const r = res || {};
  if (r.route === 'home') return 'Home';
  if (r.route === 'onboard') return 'Getting started';
  if (r.route === 'admin') return 'Admin';
  if (r.route === 'lane') {
    if (r.id === 'lit-team') return 'Literature team';
    const t = titles && typeof r.id === 'string' && Object.hasOwn(titles, r.id) ? titles[r.id] : '';
    return typeof t === 'string' && t.trim() ? t.trim() : 'Card';
  }
  return 'Page not found';
}

/** Browser tab title, in the same shape as the sign-in page's ("BALM — Sign in"). */
export function pageTitle(res, titles) {
  return `BALM — ${pageName(res, titles)}`;
}
