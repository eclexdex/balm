/* Browser QA 2026-11-10: the administrator's one-time password-reset link was
 * drawn and wiped in the same breath (the user list is redrawn after every
 * action, and redrawing cleared the link with it), so nobody could read it.
 * The link must still be on screen, above the list, after the redraw. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

installNativeDom();
const admin = await import('../../../static/lanes/account/admin.js');
const flush = () => new Promise((resolve) => setImmediate(resolve));
const LINK = 'https://balm.example.com/reset/one-time-example';

async function mountAdmin(t) {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET' });
    if (path === '/api/admin/users') {
      return { users: [
        { id: 'a1', email: 'admin@example.test', display_name: 'Test Admin', role: 'admin', disabled: false },
        { id: 'u2', email: 'pat@example.test', display_name: 'Test Patient', role: 'member', disabled: false },
      ] };
    }
    if (path === '/api/admin/users/u2/reset-link' && opts.method === 'POST') return { link: LINK, expires_in_h: 24, needs_second_factor: true };
    if (path === '/api/admin/users/u2/revoke-sessions' && opts.method === 'POST') return { revoked: 1 };
    throw new Error(`unexpected request: ${path}`);
  };
  const root = admin.page({ api, user: { id: 'a1', role: 'admin' } });
  doc.body.appendChild(root);
  t.after(() => { for (const close of doc.body.querySelectorAll('.toast-x')) close.click(); root.remove(); });
  await flush();
  const rowButton = (label) => root.querySelectorAll('tr').find((tr) => tr.getAttribute('data-user') === 'u2')
    .querySelectorAll('button').find((b) => b.textContent === label);
  const press = async (label) => {
    await emit(rowButton(label), 'click');
    const dialog = doc.body.querySelectorAll('dialog').at(-1);
    await emit(dialog.querySelectorAll('button').find((b) => b.textContent === label), 'click');
    await flush(); await flush(); await flush();
  };
  return { doc, root, calls, press, rowButton };
}

test('admin: the one-time reset link stays on screen, above the redrawn user list', async (t) => {
  const f = await mountAdmin(t);
  await f.press('Reset-password link');
  assert.deepEqual(f.calls.map((c) => `${c.method} ${c.path}`),
    ['GET /api/admin/users', 'POST /api/admin/users/u2/reset-link', 'GET /api/admin/users'], 'issued once, list drawn again');
  const shown = f.root.querySelectorAll('p').filter((p) => p.textContent === LINK);
  assert.equal(shown.length, 1, 'the link is on the page after the redraw');
  const body = f.root.querySelectorAll('div').find((d) => d.getAttribute('data-role') === 'admin-body');
  const panel = body.childNodes[0];
  assert.match(panel.textContent, /Password-reset link for Test Patient/);
  assert.match(panel.textContent, /They also need their authenticator code or a recovery code/);
  assert.ok(panel.textContent.includes(LINK), 'the link is the first thing in the tab, above the list');
  assert.ok(f.rowButton('Reset-password link'), 'and the list is still there under it');
});

test('admin: an action with no link still redraws the list and shows no link panel', async (t) => {
  const f = await mountAdmin(t);
  await f.press('Revoke sessions');
  assert.deepEqual(f.calls.map((c) => `${c.method} ${c.path}`),
    ['GET /api/admin/users', 'POST /api/admin/users/u2/revoke-sessions', 'GET /api/admin/users']);
  assert.equal(f.root.textContent.includes('Password-reset link for'), false);
  assert.match(f.doc.body.textContent, /Revoke sessions — done/);
});
