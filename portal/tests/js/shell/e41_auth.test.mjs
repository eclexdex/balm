/* ERRATA E41 (bug hunt of 24 November 2026), sign-in page: starting a new
 * authenticator after a recovery-code sign-in changes nothing until a code
 * from the new one is confirmed, so the panel no longer says the old one
 * stops working when Continue is pressed. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

async function mountLogin(tag, path, replies) {
  const doc = installDom();
  const root = doc.createElement('div'); root.setAttribute('id', 'login-root'); doc.body.appendChild(root);
  const assigns = [];
  globalThis.window = { location: { pathname: path, search: '', assign(u) { assigns.push(u); } } };
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    calls.push({ url, body: init && init.body ? JSON.parse(init.body) : null });
    const r = replies.shift() || { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } };
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  };
  await import(`../../../static/shell/login.js?e41=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  const submit = async () => {
    const form = root.querySelector('form');
    for (const fn of form.listeners.get('submit') || []) await fn.call(form, { preventDefault() {} });
    await new Promise((resolve) => setImmediate(resolve));
  };
  const fire = async (node, kind) => {
    for (const fn of node.listeners.get(kind) || []) await fn.call(node, {});
    await new Promise((resolve) => setImmediate(resolve));
  };
  return { root, calls, replies, assigns, submit, fire, restore() { globalThis.fetch = originalFetch; } };
}

test('sign-in page: the new-authenticator panel says the old one works until the new code is confirmed', async () => {
  const f = await mountLogin('newapp-copy', '/login', []);
  try {
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    await f.fire(f.root.querySelector('.login-switch'), 'click');
    await f.fire(f.root.querySelector('#in-newapp'), 'change');
    f.root.querySelector('#in-code').value = 'aaaaa-bbbbb';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, csrf: 'csrf-1', onboarding_state: 'done' } } });
    await f.submit();
    assert.ok(f.root.querySelector('#f-newapp'), 'the panel is up');
    const text = f.root.textContent;
    assert.doesNotMatch(text, /stops working when you press Continue/);
    assert.match(text, /stops working once you confirm a code from the new one/);
  } finally { f.restore(); }
});
