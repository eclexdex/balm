/* Browser pass 2026-11-10: the button that confirmed withdrawing an invite
 * said "Do it". A confirm button says what it does. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

installNativeDom();
const admin = await import('../../../static/lanes/account/admin.js');
const flush = () => new Promise((resolve) => setImmediate(resolve));
const VAGUE = /^(do it|ok|okay|yes|confirm|continue|go|sure|proceed|submit)$/i;

async function mountInvites(t, { fail = false } = {}) {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  const calls = [];
  const invites = [
    { id: 'inv_open', email: 'pat@example.test', role: 'member', created: '2026-11-09T10:00:00Z', expires: '2099-01-01T00:00:00Z', used: false, revoked: false },
    { id: 'inv_gone', email: 'sam@example.test', role: 'member', created: '2026-11-08T10:00:00Z', expires: '2099-01-01T00:00:00Z', used: false, revoked: true },
  ];
  const api = async (path, opts = {}) => {
    calls.push(`${opts.method || 'GET'} ${path}`);
    if (path === '/api/admin/users') return { users: [{ id: 'a1', email: 'admin@example.test', display_name: 'Test Admin', role: 'admin', disabled: false }] };
    if (path === '/api/admin/invites') return { invites };
    if (path === '/api/admin/invites/inv_open' && opts.method === 'DELETE') {
      if (fail) throw new Error('');
      invites[0].revoked = true;
      return { revoked: 'inv_open' };
    }
    throw new Error(`unexpected request: ${path}`);
  };
  const root = admin.page({ api, user: { id: 'a1', role: 'admin' } });
  doc.body.appendChild(root);
  t.after(() => { for (const close of doc.body.querySelectorAll('.toast-x')) close.click(); root.remove(); });
  await flush();
  await emit(root.querySelectorAll('button').find((b) => b.getAttribute('data-tab') === 'invites'), 'click');
  await flush(); await flush();
  const table = () => root.querySelectorAll('table').find((x) => x.getAttribute('data-role') === 'invites-table');
  const row = (email) => table().querySelectorAll('tr').find((tr) => tr.textContent.includes(email));
  return { doc, root, calls, row };
}

test('withdrawing an invite: the row, the question and the button that confirms all say what happens', async (t) => {
  const f = await mountInvites(t);
  const button = f.row('pat@example.test').querySelectorAll('button');
  assert.deepEqual(button.map((b) => b.textContent), ['Withdraw']);
  assert.equal(f.row('sam@example.test').querySelectorAll('button').length, 0, 'an invite already withdrawn has no button');
  assert.match(f.row('sam@example.test').textContent, /withdrawn/);
  assert.doesNotMatch(f.row('sam@example.test').textContent, /revoked/);

  const pressed = emit(button[0], 'click');     // its handler waits for the dialog's answer
  await flush();
  const dialog = f.doc.body.querySelectorAll('dialog').at(-1);
  assert.match(dialog.textContent, /Withdraw this invite\?/);
  assert.match(dialog.textContent, /The link for pat@example\.test stops working immediately\./);
  const choices = dialog.querySelectorAll('button').map((b) => b.textContent);
  assert.deepEqual(choices, ['Cancel', 'Withdraw invite']);
  for (const text of choices) assert.doesNotMatch(text, VAGUE);
  assert.ok(!f.calls.some((c) => c.startsWith('DELETE')), 'nothing happens before the person confirms');

  await emit(dialog.querySelectorAll('button').find((b) => b.textContent === 'Withdraw invite'), 'click');
  await pressed;
  await flush(); await flush(); await flush();
  assert.ok(f.calls.includes('DELETE /api/admin/invites/inv_open'));
  assert.match(f.doc.body.textContent, /Invite withdrawn/);
  assert.equal(f.row('pat@example.test').querySelectorAll('button').length, 0, 'the list is drawn again');
});

test('cancelling leaves the invite as it was; a failure says so in plain words', async (t) => {
  const f = await mountInvites(t, { fail: true });
  let pressed = emit(f.row('pat@example.test').querySelectorAll('button')[0], 'click');
  await flush();
  let dialog = f.doc.body.querySelectorAll('dialog').at(-1);
  await emit(dialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel'), 'click');
  await pressed;
  await flush();
  assert.ok(!f.calls.some((c) => c.startsWith('DELETE')));
  pressed = emit(f.row('pat@example.test').querySelectorAll('button')[0], 'click');
  await flush();
  dialog = f.doc.body.querySelectorAll('dialog').at(-1);
  await emit(dialog.querySelectorAll('button').find((b) => b.textContent === 'Withdraw invite'), 'click');
  await pressed;
  await flush(); await flush(); await flush();
  assert.match(f.doc.body.textContent, /The invite could not be withdrawn/);
});

test('no confirm button of the admin page is a vague word', async () => {
  /* Structure: every dialog the page opens names its confirm button, and none
   * of the names is "Do it", "OK", "Confirm" or the like. */
  const src = await readFile(new URL('../../../static/lanes/account/admin.js', import.meta.url), 'utf8');
  const dialogs = [...src.matchAll(/confirmDialog\(\{[\s\S]*?\}\)/g)].map((m) => m[0]);
  assert.ok(dialogs.length >= 2);
  for (const d of dialogs) assert.match(d, /confirmText:/, `a dialog with the kit's default button: ${d}`);
  const literals = [...src.matchAll(/confirmText:\s*'([^']*)'/g)].map((m) => m[1]);
  for (const text of literals) assert.doesNotMatch(text, VAGUE);
  const said = [...src.matchAll(/confirmDanger\([^;]*?,\s*'([^']+)'\);/gs)].map((m) => m[1]);
  assert.deepEqual(said, ['Withdraw invite']);
  for (const a of admin.userRowActions({ id: 'u2', disabled: false }, 'a1')) assert.doesNotMatch(a.label, VAGUE);
  assert.ok(!/'Do it'/.test(src));
});
