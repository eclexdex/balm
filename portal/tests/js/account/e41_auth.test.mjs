/* ERRATA E41 (bug hunt of 24 November 2026), Account page, Security tab.
 * - New recovery codes need the code from the app (or one of the recovery
 *   codes) as well as the password: the form asks for it and sends it.
 * - A new authenticator changes nothing until a code from it is confirmed:
 *   the page no longer says the old entry stops working at once. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

function installWithHead() {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  return doc;
}

installWithHead();
const account = await import('../../../static/lanes/account/page.js');
const { page } = account;

const flush = () => new Promise((resolve) => setImmediate(resolve));
const SUMMARY = {
  profile: { email: 'pat@example.test', display_name: 'Test Patient', role: 'member' },
  sessions_active: 1, last_export: { state: 'never' },
};

function mount(t, api) {
  const doc = installWithHead();
  const root = page({ api, user: { id: 'u1', role: 'member', email: 'pat@example.test' } });
  doc.body.appendChild(root);
  t.after(() => {
    for (const close of doc.body.querySelectorAll('.toast-x')) close.click();
    for (const dialog of doc.body.querySelectorAll('dialog')) {
      const cancel = dialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel');
      if (cancel) cancel.click();
    }
    account.default.unmount();
    root.remove();
  });
  const tab = async (id) => {
    await emit(root.querySelectorAll('button').find((b) => b.dataset.tab === id), 'click');
    await flush();
    await flush();
  };
  return { doc, root, tab };
}

async function security(t, regenerate) {
  const calls = [];
  const { doc, root, tab } = mount(t, async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/sessions') return { sessions: [] };
    if (path === '/api/account/recovery/regenerate') return regenerate(opts);
    throw new Error(`unexpected ${path}`);
  });
  await tab('security');
  const form = root.querySelectorAll('form')
    .find((f) => f.querySelectorAll('button').some((b) => b.textContent === 'Make new recovery codes'));
  const input = (type) => form.querySelectorAll('input').find((i) => i.getAttribute('type') === type);
  const sent = () => calls.filter((c) => c.path === '/api/account/recovery/regenerate');
  return { doc, root, form, input, sent };
}

async function submitAndConfirm(doc, form) {
  const done = emit(form, 'submit');
  await flush();
  const dialog = doc.body.querySelector('dialog');
  assert.ok(dialog, 'the page asks first');
  dialog.querySelectorAll('button').find((b) => b.textContent === 'Make new codes').click();
  await done;
  await flush();
}

test('new recovery codes: the form asks for the code as well and sends it with the password', async (t) => {
  const { doc, form, input, sent } = await security(t, () => ({ recovery_codes: ['aaaa2222-bbbb3333'] }));
  const code = input('text');
  assert.ok(code, 'there is a field for the code');
  assert.match(form.textContent, /code from your app, or one of your recovery codes/);
  // the password alone: nothing is sent, and the page says what is missing
  input('password').value = 'correct-horse-battery-9';
  await emit(form, 'submit');
  await flush();
  assert.equal(sent().length, 0);
  assert.match(form.querySelector('.acct-msg').textContent, /code/);
  assert.equal(doc.body.querySelector('dialog'), null, 'not asked to confirm an incomplete form');
  // with the code (apps show it as "123 456"): both go to the server
  code.value = '123 456';
  await submitAndConfirm(doc, form);
  assert.equal(sent().length, 1);
  assert.deepEqual(sent()[0].body, { password: 'correct-horse-battery-9', code: '123456' });
});

test('new recovery codes: a recovery code the server refuses is said as a recovery code', async (t) => {
  const refusal = Object.assign(new Error('That recovery code was not accepted. Each code works once.'
    + ' Check it and try again. Nothing was changed.'), { code: 'reauth_failed', status: 403 });
  const { doc, form, input } = await security(t, () => { throw refusal; });
  input('password').value = 'correct-horse-battery-9';
  input('text').value = 'aaaa2222-bbbb3333';
  await submitAndConfirm(doc, form);
  const said = form.querySelector('.acct-msg').textContent;
  assert.match(said, /That recovery code was not accepted/);
  assert.doesNotMatch(said, /six-digit/);
});

test('a new authenticator: the page no longer says the old entry stops working at once', async (t) => {
  const { root } = await security(t, () => ({}));
  const text = root.textContent;
  assert.doesNotMatch(text, /stops working the moment you press the button/);
  assert.match(text, /old app entry keeps working until/);
});
