/* api(): CSRF header, envelope unwrapping, ApiError mapping, 401 redirect. */
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const { api, ApiError, _resetCsrf, loginUrl, browserTimeZone } = await import('../../../static/kit/balm.js');

function stubLocation(pathname) {
  const loc = { pathname, href: pathname, assigns: [], assign(u) { this.href = u; this.assigns.push(u); } };
  try { globalThis.location = loc; } catch { /* ignore */ }
  globalThis.__loc = loc;
  return loc;
}

function stubFetch(handler) {
  const calls = [];
  globalThis.fetch = async (path, init) => {
    calls.push({ path, init });
    const r = await handler(path, init);
    return {
      ok: r.status >= 200 && r.status < 300,
      status: r.status,
      statusText: r.statusText || '',
      json: async () => r.body,
    };
  };
  return calls;
}

beforeEach(() => { _resetCsrf(); });

test('api GET unwraps the {ok,data} envelope', async () => {
  stubFetch(() => ({ status: 200, body: { ok: true, data: { cards: [1, 2] } } }));
  const data = await api('/api/home/cards');
  assert.deepEqual(data, { cards: [1, 2] });
});

test('api GET sends no CSRF header and no body', async () => {
  const calls = stubFetch(() => ({ status: 200, body: { ok: true, data: {} } }));
  await api('/api/x');
  assert.equal(calls[0].init.method, 'GET');
  assert.equal(calls[0].init.headers['X-BALM-CSRF'], undefined);
  assert.equal(calls[0].init.body, undefined);
});

test('api POST fetches CSRF from /api/auth/session and sends X-BALM-CSRF + JSON body', async () => {
  const calls = stubFetch((path) => {
    if (path === '/api/auth/session') return { status: 200, body: { ok: true, data: { csrf: 'tok-abc', user: { id: 'u1' } } } };
    return { status: 200, body: { ok: true, data: { saved: true } } };
  });
  const out = await api('/api/home/layout', { method: 'PUT', body: { kinds: ['labs'] } });
  assert.equal(out.saved, true);
  assert.equal(calls[0].path, '/api/auth/session');
  const put = calls[1];
  assert.equal(put.init.headers['X-BALM-CSRF'], 'tok-abc');
  assert.equal(put.init.headers['Content-Type'], 'application/json');
  assert.equal(put.init.body, JSON.stringify({ kinds: ['labs'] }));
  assert.equal(put.init.method, 'PUT');
});

test('api caches the CSRF token (one session fetch for two POSTs)', async () => {
  const calls = stubFetch((path) => {
    if (path === '/api/auth/session') return { status: 200, body: { ok: true, data: { csrf: 'tok-1' } } };
    return { status: 200, body: { ok: true, data: {} } };
  });
  await api('/api/a', { method: 'POST', body: {} });
  await api('/api/b', { method: 'POST', body: {} });
  assert.equal(calls.filter((c) => c.path === '/api/auth/session').length, 1);
});

test('api maps error envelope to ApiError{code,status,message}', async () => {
  stubFetch(() => ({ status: 409, body: { ok: false, error: { code: 'consent_required', message: 'swarm scope needed' } } }));
  await assert.rejects(api('/api/swarm/run', { method: 'POST', body: {} }), (e) => {
    assert.ok(e instanceof ApiError);
    assert.equal(e.code, 'consent_required');
    assert.equal(e.status, 409);
    assert.equal(e.message, 'swarm scope needed');
    return true;
  });
});

test('api maps every standard error code', async () => {
  const std = [[400, 'bad_request'], [403, 'forbidden'], [404, 'not_found'], [413, 'too_large'], [429, 'rate_limited'], [503, 'ai_unavailable'], [500, 'internal']];
  for (const [status, code] of std) {
    stubFetch(() => ({ status, body: { ok: false, error: { code, message: '' } } }));
    await assert.rejects(api('/api/x'), (e) => e instanceof ApiError && e.code === code && e.status === status);
  }
});

test('api 401 redirects to /login (away from /home) and throws', async () => {
  const loc = stubLocation('/home');
  stubFetch(() => ({ status: 401, body: { ok: false, error: { code: 'auth_required', message: 'sign in' } } }));
  await assert.rejects(api('/api/home/cards'), (e) => e.code === 'auth_required');
  assert.deepEqual(loc.assigns, ['/login']);
});

test('api 401 on /login does NOT redirect (keeps the form usable)', async () => {
  const loc = stubLocation('/login');
  stubFetch(() => ({ status: 401, body: { ok: false, error: { code: 'auth_required', message: 'bad password' } } }));
  await assert.rejects(api('/api/auth/login', { method: 'POST', body: { email: 'a@b.c', password: 'x' } }));
  assert.deepEqual(loc.assigns, []);
});

test('api network failure -> ApiError{code:network, status:0}', async () => {
  stubLocation('/home');
  globalThis.fetch = async () => { throw new TypeError('fetch failed'); };
  await assert.rejects(api('/api/x'), (e) => e instanceof ApiError && e.code === 'network' && e.status === 0);
});

test('api passes signal through and re-throws AbortError untouched', async () => {
  const ctl = new AbortController();
  stubLocation('/home');
  globalThis.fetch = async (path, init) => {
    if (init.signal && init.signal.aborted) {
      const e = new Error('aborted'); e.name = 'AbortError'; throw e;
    }
    return { ok: true, status: 200, statusText: '', json: async () => ({ ok: true, data: 1 }) };
  };
  ctl.abort();
  await assert.rejects(api('/api/x', { signal: ctl.signal }), (e) => e.name === 'AbortError');
});

/* ---------------- QA pass (2026-11-09): re-authentication, deep links, time zone ---------------- */

test('a wrong current password (403 reauth_failed) stays on the page with the message', async () => {
  const loc = stubLocation('/app/account');
  stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 403, body: { ok: false, error: { code: 'reauth_failed', message: 'That password is not right. Nothing was changed.' } } }));
  await assert.rejects(api('/api/account/password', { method: 'POST', body: {} }), (e) => {
    assert.equal(e.code, 'reauth_failed');
    assert.equal(e.status, 403);
    assert.equal(e.message, 'That password is not right. Nothing was changed.');
    return true;
  });
  assert.deepEqual(loc.assigns, [], 'no trip to /login');
});

test('reauth_failed never redirects, even from a server that still answers it with 401', async () => {
  const loc = stubLocation('/app/account');
  stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 401, body: { ok: false, error: { code: 'reauth_failed', message: 'no' } } }));
  await assert.rejects(api('/api/account/delete', { method: 'POST', body: {} }), (e) => e.code === 'reauth_failed' && e.status === 401);
  assert.deepEqual(loc.assigns, []);
});

const LOCKED = 'Too many wrong tries. To keep your account safe, changes that need your password or code are paused. '
  + 'Try again in 15 minutes. You are still signed in and nothing was changed.';

test('too many wrong tries (429 reauth_locked) stays on the page and hands the caller the sentence', async () => {
  const loc = stubLocation('/app/account');
  stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 429, body: { ok: false, error: { code: 'reauth_locked', message: LOCKED } } }));
  await assert.rejects(api('/api/account/password', { method: 'POST', body: {} }), (e) => {
    assert.ok(e instanceof ApiError);
    assert.equal(e.code, 'reauth_locked');
    assert.equal(e.status, 429);
    assert.equal(e.message, LOCKED, 'the server sentence reaches the page as it is');
    return true;
  });
  assert.deepEqual(loc.assigns, [], 'no trip to /login: the person is still signed in');
});

test('reauth_locked never redirects, even if it arrived with 401', async () => {
  const loc = stubLocation('/app/account');
  stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 401, body: { ok: false, error: { code: 'reauth_locked', message: LOCKED } } }));
  await assert.rejects(api('/api/account/recovery/regenerate', { method: 'POST', body: {} }),
    (e) => e.code === 'reauth_locked' && e.status === 401 && e.message === LOCKED);
  assert.deepEqual(loc.assigns, []);
});

test('a session that really ended (401 auth_required) on the same screen still goes to sign-in', async () => {
  const loc = stubLocation('/app/account');
  stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 401, body: { ok: false, error: { code: 'auth_required', message: 'sign in' } } }));
  await assert.rejects(api('/api/account/password', { method: 'POST', body: {} }), (e) => e.code === 'auth_required');
  assert.deepEqual(loc.assigns, ['/login?next=%2Fapp%2Faccount'], 'and sign-in knows which card to come back to');
});

test('authRedirect:false leaves a 401 to the caller', async () => {
  const loc = stubLocation('/app/labs');
  stubFetch(() => ({ status: 401, body: { ok: false, error: { code: 'auth_required', message: 'sign in' } } }));
  await assert.rejects(api('/api/x', { authRedirect: false }), (e) => e.status === 401);
  assert.deepEqual(loc.assigns, []);
});

test('loginUrl carries only in-app card addresses, with their query', () => {
  assert.equal(loginUrl({ pathname: '/home', search: '' }), '/login');
  assert.equal(loginUrl({ pathname: '/', search: '' }), '/login');
  assert.equal(loginUrl({ pathname: '/app/labs', search: '' }), '/login?next=%2Fapp%2Flabs');
  assert.equal(loginUrl({ pathname: '/app/labs', search: '?analyte=ldl' }), '/login?next=%2Fapp%2Flabs%3Fanalyte%3Dldl');
  assert.equal(loginUrl({ pathname: '/admin', search: '' }), '/login?next=%2Fadmin');
  for (const pathname of ['/login', '/invite/abc', '//evil.example/app/labs', '/app/Labs', '/app/labs/../x', '/static/kit/balm.js', 'app/labs']) {
    assert.equal(loginUrl({ pathname, search: '' }), '/login', pathname);
  }
  assert.equal(loginUrl({ pathname: '/app/labs', search: '?a=\nb' }), '/login?next=%2Fapp%2Flabs', 'a query with control characters is dropped');
  assert.equal(loginUrl({ pathname: '/app/labs', search: `?${'x'.repeat(500)}` }), '/login?next=%2Fapp%2Flabs', 'an oversized query is dropped');
  stubLocation('/home');
  assert.equal(loginUrl(null), '/login', 'no argument reads the page address');
  stubLocation('/app/meds');
  assert.equal(loginUrl(), '/login?next=%2Fapp%2Fmeds');
});

test('every request names the browser time zone (X-BALM-TZ) so the server knows the person\'s day', async () => {
  const tz = browserTimeZone();
  assert.match(tz, /^[A-Za-z][A-Za-z0-9_+\-/]*$/, 'node has a zone');
  const calls = stubFetch((path) => (path === '/api/auth/session'
    ? { status: 200, body: { ok: true, data: { csrf: 't' } } }
    : { status: 200, body: { ok: true, data: {} } }));
  await api('/api/home/cards');
  await api('/api/watch/items', { method: 'POST', body: {} });
  assert.equal(calls[0].init.headers['X-BALM-TZ'], tz);
  assert.equal(calls.at(-1).init.headers['X-BALM-TZ'], tz);
});

test('browserTimeZone refuses anything that is not a plain zone name', () => {
  const real = Intl.DateTimeFormat;
  const fake = (timeZone) => { Intl.DateTimeFormat = function DateTimeFormat() { return { resolvedOptions: () => ({ timeZone }) }; }; };
  try {
    fake('America/New_York'); assert.equal(browserTimeZone(), 'America/New_York');
    fake('Etc/GMT+5'); assert.equal(browserTimeZone(), 'Etc/GMT+5');
    for (const bad of ['', undefined, 'New York\r\nX-Evil: 1', 'a b', '<script>', 'x'.repeat(80)]) { fake(bad); assert.equal(browserTimeZone(), '', String(bad)); }
    Intl.DateTimeFormat = function DateTimeFormat() { throw new Error('no Intl'); };
    assert.equal(browserTimeZone(), '');
  } finally { Intl.DateTimeFormat = real; }
});
