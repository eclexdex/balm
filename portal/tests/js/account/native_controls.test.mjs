/* Read-only same-class sweep, generated/portable under candidate tmp/PROD8-CONSENT. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, nativeChange, emit } from './native_dom_fixture.mjs';
installNativeDom();

const rootURL = new URL('../../../', import.meta.url);
const admin = await import(new URL('static/lanes/account/admin.js', rootURL).href);
const { default: proof } = await import(new URL('static/lanes/proof/page.js', rootURL).href);
const { h } = await import(new URL('static/kit/balm.js', rootURL).href);

const flush = () => new Promise((resolve) => setImmediate(resolve));
const button = (root, text) => {
  const result = root.querySelectorAll('button').find((node) => node.textContent === text);
  assert.ok(result, `actual runtime button ${text}`);
  return result;
};
const cleanup = (t, doc) => t.after(() => {
  for (const close of doc.body.querySelectorAll('.toast-x')) close.click();
  proof.unmount();
});

async function adminCards(t, cards = { offered: ['imaging', 'labs'] }) {
  const doc = installNativeDom();
  cleanup(t, doc);
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/admin/users') return { users: [] };
    if (path === '/api/admin/cards' && opts.method === 'PUT') return { offered: opts.body.offered };
    if (path === '/api/admin/cards') return cards;
    throw new Error(`Unexpected synthetic class API request: ${path}`);
  };
  const root = admin.page({ api, user: { id: 'synthetic-admin', role: 'admin' } });
  doc.body.appendChild(root);
  await emit(button(root, 'Cards offered'), 'click');
  await flush();
  return { doc, root, calls, box: (name) => root.querySelector(`#card-${name}`),
    writes: () => calls.filter((call) => call.method === 'PUT') };
}

test('class admin: native removed and added offerings, not stale defaults, decide payload', async (t) => {
  const f = await adminCards(t);
  const removed = f.box('imaging');
  const added = f.box('genomics');
  assert.equal(removed.checked, true);
  assert.equal(added.checked, false);
  await nativeChange(removed, false);
  await nativeChange(added, true);
  assert.equal(removed.checked, false);
  assert.equal(removed.hasAttribute('checked'), true, 'native uncheck keeps original default');
  assert.equal(added.checked, true);
  assert.equal(added.hasAttribute('checked'), false, 'native allow has no initial default');
  await emit(button(f.root, 'Save offering'), 'click');
  assert.deepEqual(f.writes().map((call) => call.body), [{ offered: ['labs', 'genomics'] }]);
});

test('class admin: the sheet lists the cards the server says it has, so a card added later can be offered or switched off', async (t) => {
  // "freshcard" is a kind this page has never heard of: it is on the sheet
  // because the server lists it, ticked because the server offers it.
  const installed = ['imaging', 'labs', 'freshcard'];
  const f = await adminCards(t, { offered: ['imaging', 'freshcard'], installed });
  assert.deepEqual(f.root.querySelectorAll('input[type="checkbox"]').map((box) => box.value), installed,
    'exactly the installed cards, in the server\'s order');
  assert.equal(admin.OFFERABLE_CARDS.includes('freshcard'), false);
  assert.equal(f.box('freshcard').checked, true);
  assert.equal(f.box('labs').checked, false);
  await emit(button(f.root, 'Save offering'), 'click');
  assert.deepEqual(f.writes().map((call) => call.body), [{ offered: ['imaging', 'freshcard'] }],
    'saving a sheet that shows the new card keeps it offered');
  await nativeChange(f.box('freshcard'), false);
  await emit(button(f.root, 'Save offering'), 'click');
  assert.deepEqual(f.writes().map((call) => call.body).at(-1), { offered: ['imaging'] },
    'and unticking it is the admin switching it off');
});

test('class admin: a server that sends no usable list falls back to the built-in one', () => {
  assert.deepEqual(admin.offerableCards({ offered: ['labs'] }), admin.OFFERABLE_CARDS);
  assert.deepEqual(admin.offerableCards({ installed: [] }), admin.OFFERABLE_CARDS);
  assert.deepEqual(admin.offerableCards(null), admin.OFFERABLE_CARDS);
  assert.deepEqual(admin.offerableCards({ installed: ['labs', 'labs', 7, '../x', 'next-card'] }), ['labs', 'next-card'],
    'kind strings only, once each');
});

test('class admin: native clearing all offerings refuses without a write', async (t) => {
  const f = await adminCards(t);
  for (const name of ['imaging', 'labs']) await nativeChange(f.box(name), false);
  await emit(button(f.root, 'Save offering'), 'click');
  assert.equal(f.writes().length, 0, 'empty native selection must hit the existing validation gate');
  const toast = f.doc.body.querySelector('.toast');
  assert.ok(toast.classList.contains('fail'));
  assert.match(toast.textContent, /Offer at least one card/);
});

test('class proof: manual attribute toggle stays aligned with native state across changes and rerender', async (t) => {
  const doc = installNativeDom();
  cleanup(t, doc);
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path.startsWith('/api/proof/audit?')) return {
      events: [], chain: null, has_more: false, next_before: null,
    };
    if (path === '/api/proof/anchors') return { available: false, reason: 'synthetic prepare fixture', checkpoints: [] };
    if (path === '/api/proof/records') return { records: [{
      id: 'synthetic-blob', kind: 'labs', mime: 'text/plain', size: 8,
      sha256: 'a'.repeat(64), name: 'synthetic.txt',
    }] };
    if (path === '/api/proof/packs' && opts.method === 'POST') {
      // Stop before polling: the outgoing behavioral payload is the boundary.
      throw new Error('Synthetic build deliberately refused after payload capture');
    }
    if (path === '/api/proof/packs') return { packs: [] };
    throw new Error(`Unexpected synthetic proof API request: ${path}`);
  };
  const target = h('main');
  doc.body.appendChild(target);
  await proof.mount(target, { api, user: { id: 'synthetic-proof-member', role: 'member' } });
  await emit(button(target, 'Evidence pack'), 'click');
  await emit(button(target, 'Select all'), 'click');
  let box = target.querySelector('#p-audit');
  assert.equal(box.checked, true);
  await nativeChange(box, false);
  assert.equal(box.checked, false);
  assert.equal(box.hasAttribute('checked'), false, 'manual toggle removes default after native uncheck');
  await emit(button(target, 'Build evidence pack'), 'click');
  const writes = () => calls.filter((call) => call.path === '/api/proof/packs' && call.method === 'POST');
  assert.equal(writes().at(-1).body.include_audit, false, 'native uncheck is honored in payload');
  box = target.querySelector('#p-audit');
  assert.equal(box.checked, false, 'rerender defaults follow model, not stale original attribute');
  await nativeChange(box, true);
  assert.equal(box.checked, true);
  assert.equal(box.hasAttribute('checked'), true, 'manual toggle restores default after native recheck');
  await emit(button(target, 'Build evidence pack'), 'click');
  assert.equal(writes().at(-1).body.include_audit, true);
  box = target.querySelector('#p-audit');
  assert.equal(box.checked, true);
  await nativeChange(box, false);
  assert.equal(box.checked, false);
  assert.equal(box.hasAttribute('checked'), false);
  await emit(button(target, 'Build evidence pack'), 'click');
  assert.deepEqual(writes().map((call) => call.body.include_audit), [false, true, false]);
  assert.deepEqual(writes().map((call) => call.body.blob_ids), [
    ['synthetic-blob'], ['synthetic-blob'], ['synthetic-blob'],
  ]);
});
