/* LOOK mutation kit (CONTRACT §11): >= 3 mutants on the security-relevant guards of the
 * kit, applied on a PRIVATE COPY under tmp/LOOK (never in place); each must be killed.
 * Run: node --test tests/js/kit/mutants.mjs   (or with the suite). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { join } from 'node:path';
import { installDom } from './domstub.mjs';

const KIT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..', 'static', 'kit', 'balm.js');
const TMP = join(fileURLToPath(import.meta.url), '..', '..', '..', '..', 'tmp', 'LOOK', 'mutants');

function writeMutant(id, src, find, replace) {
  const dir = join(TMP, id);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const mutated = src.replace(find, replace);
  if (mutated === src) throw new Error(`mutant ${id}: pattern not found — guard moved?`);
  writeFileSync(join(dir, 'balm.js'), mutated);
  return pathToFileURL(join(dir, 'balm.js')).href;
}

function freshDom() { installDom(); }

function stubFetchJson(handler) {
  const calls = [];
  globalThis.location = Object.assign(globalThis.location || { pathname: '/home' }, { assigns: [], assign(u) { this.assigns.push(u); } });
  globalThis.fetch = async (path, init) => {
    calls.push({ path, init });
    const r = await handler(path, init);
    return { ok: r.status >= 200 && r.status < 300, status: r.status, statusText: '', json: async () => r.body };
  };
  return calls;
}

async function importKit() { return import(KIT); }

test('baseline: guards present in the pristine kit (sanity for the mutation kit)', async () => {
  const src = readFileSync(KIT, 'utf8');
  assert.ok(src.includes('refusing event handler attribute'), 'on* guard present');
  assert.ok(src.includes('dangerous URL'), 'URL guard present');
  assert.ok(src.includes('createTextNode(String(c))'), 'textContent-only builder present');
  assert.ok(src.includes("headers['X-BALM-CSRF'] = tok"), 'CSRF header present');
});

const MUTANTS = [
  {
    id: 'M1-drop-on-attr-refusal',
    find: "if (/^on/.test(lname)) throw new TypeError(`h(): refusing event handler attribute \"${name}\" (use addEventListener)`);",
    replace: '/* mutant: on* attrs allowed */',
    async probe(m) {
      freshDom();
      // ORIGINAL behavior: h() must throw on onclick strings. If the mutant lets it
      // through, this probe fails => mutant is detected/killed.
      assert.throws(() => m.h('button', { onclick: 'alert(1)' }, 'x'), /refusing event handler/);
    },
  },
  {
    id: 'M2-drop-javascript-url-refusal',
    find: 'if (URL_ATTRS.has(lname) && dangerousUrl(v)) throw new TypeError(`h(): refusing dangerous URL in "${name}": ${String(v).slice(0, 40)}`);',
    replace: '/* mutant: any URL allowed */',
    async probe(m) {
      freshDom();
      assert.throws(() => m.h('a', { href: 'javascript:alert(1)' }, 'x'), /dangerous URL/);
      assert.throws(() => m.h('a', { href: ' jAvAsCrIpT:alert(1)' }, 'x'), /dangerous URL/);
    },
  },
  {
    id: 'M3-textnode-to-innerhtml',
    find: 'el.appendChild(document.createTextNode(String(c)));',
    replace: "el.innerHTML = String(c);",
    async probe(m) {
      freshDom();
      const el = m.h('div', null, '<img src=x onerror=alert(1)>');
      // ORIGINAL: hostile markup becomes inert text — no img element is created.
      assert.equal(el.querySelectorAll('img').length, 0);
      assert.equal(el.textContent, '<img src=x onerror=alert(1)>');
    },
  },
  {
    id: 'M4-drop-csrf-header',
    find: "if (tok) headers['X-BALM-CSRF'] = tok;",
    replace: '/* mutant: no csrf header */',
    async probe(m) {
      freshDom();
      m._resetCsrf();
      const calls = stubFetchJson((p) => (p === '/api/auth/session' ? { status: 200, body: { ok: true, data: { csrf: 'tok-1' } } } : { status: 200, body: { ok: true, data: {} } }));
      await m.api('/api/x', { method: 'POST', body: {} });
      const post = calls.find((c) => c.path === '/api/x');
      assert.equal(post.init.headers['X-BALM-CSRF'], 'tok-1', 'POST must carry X-BALM-CSRF');
    },
  },
  {
    id: 'M5-drop-401-redirect',
    find: 'if (leaveOn401(res.status, err, opts)) redirectLogin();',
    replace: '/* mutant: no 401 redirect */',
    async probe(m) {
      freshDom();
      m._resetCsrf();
      stubFetchJson(() => ({ status: 401, body: { ok: false, error: { code: 'auth_required', message: '' } } }));
      await assert.rejects(() => m.api('/api/home/cards'), (e) => e.code === 'auth_required');
      assert.deepEqual(globalThis.location.assigns, ['/login'], '401 must redirect to /login');
    },
  },
  {
    id: 'M6-drop-innerhtml-attr-refusal',
    find: "if (lname === 'innerhtml' || lname === 'outerhtml' || lname === 'srcdoc') throw new TypeError(`h(): refusing raw-HTML attribute \"${name}\"`);",
    replace: '/* mutant: innerHTML attr allowed */',
    async probe(m) {
      freshDom();
      assert.throws(() => m.h('div', { innerHTML: '<b>x</b>' }), /raw-HTML/);
    },
  },
  {
    id: 'M7-reauth-failure-redirects',
    find: "if (err && err.code === 'reauth_failed') return false;",
    replace: '/* mutant: a wrong current password leaves the page */',
    async probe(m) {
      freshDom();
      m._resetCsrf();
      globalThis.location = { pathname: '/app/account', search: '' };
      stubFetchJson((p) => (p === '/api/auth/session'
        ? { status: 200, body: { ok: true, data: { csrf: 'tok-1' } } }
        : { status: 401, body: { ok: false, error: { code: 'reauth_failed', message: 'That password is not right.' } } }));
      await assert.rejects(() => m.api('/api/account/password', { method: 'POST', body: {} }), (e) => e.code === 'reauth_failed');
      assert.deepEqual(globalThis.location.assigns, [], 'a failed re-check of a signed-in person stays on the page');
    },
  },
  {
    id: 'M10-reauth-lock-redirects',
    find: "if (err && err.code === 'reauth_locked') return false;",
    replace: '/* mutant: too many wrong tries leaves the page */',
    async probe(m) {
      freshDom();
      m._resetCsrf();
      globalThis.location = { pathname: '/app/account', search: '' };
      stubFetchJson((p) => (p === '/api/auth/session'
        ? { status: 200, body: { ok: true, data: { csrf: 'tok-1' } } }
        : { status: 401, body: { ok: false, error: { code: 'reauth_locked', message: 'Too many wrong tries.' } } }));
      await assert.rejects(() => m.api('/api/account/password', { method: 'POST', body: {} }), (e) => e.code === 'reauth_locked');
      assert.deepEqual(globalThis.location.assigns, [], 'a paused re-check of a signed-in person stays on the page');
    },
  },
  {
    id: 'M8-upload-accepts-non-files',
    find: 'if (list.some((f) => !(f instanceof Blob))) {',
    replace: 'if (false) {',
    async probe(m) {
      freshDom();
      m._resetCsrf();
      stubFetchJson(() => ({ status: 200, body: { ok: true, data: { csrf: 'tok-1' } } }));
      await assert.rejects(m.upload('/api/x', [['files', new Blob(['x'])]]), (e) => e instanceof m.ApiError && e.code === 'bad_request');
    },
  },
  {
    id: 'M9-toasts-stack-without-limit',
    find: 'while (liveToasts.length >= MAX_TOASTS) liveToasts[0].close();',
    replace: '/* mutant: no toast limit */',
    async probe(m) {
      freshDom();
      const made = [];
      for (let i = 0; i < m.MAX_TOASTS + 2; i++) made.push(m.toast(`Saved ${i}`, 'pass'));
      const shown = globalThis.document.querySelectorAll('.toast').length;
      for (const t of made) t.close();
      assert.equal(shown, m.MAX_TOASTS, 'never more than MAX_TOASTS on screen');
    },
  },
];

for (const mu of MUTANTS) {
  test(`mutant ${mu.id} is killed (guard is load-bearing)`, async () => {
    const src = readFileSync(KIT, 'utf8');
    const url = writeMutant(mu.id, src, mu.find, mu.replace);
    const mutated = await import(url + `?v=${mu.id}`);
    let killed = false;
    try {
      await mu.probe(mutated);
    } catch {
      killed = true; // the probe FAILED on the mutant => mutation detected
    }
    assert.ok(killed, `mutant ${mu.id} SURVIVED — probe passed on mutated code; add a killing test`);
    // and the pristine kit passes the same probe (probe is a real suite assertion)
    const pristine = await importKit();
    await mu.probe(pristine);
  });
}

test('mutation workspace is a private copy; kit file untouched', () => {
  const src = readFileSync(KIT, 'utf8');
  assert.ok(src.includes('refusing event handler attribute'));
  assert.ok(!src.includes('/* mutant:'));
});
