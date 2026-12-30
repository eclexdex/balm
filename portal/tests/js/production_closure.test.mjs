/* Real exported UI callers; synthetic state, native property/selector contracts. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from './kit/domstub.mjs';

// Native browser witness: attributes are initial state; .checked is dirty state.
// Extend only this process's narrow DOM double, never the product or old tests.
const oldMatches = StubNode.prototype.matches;
StubNode.prototype.matches = function matches(selector) {
  const attr = String(selector).match(/^(.*)\[([a-zA-Z-]+)="([^"]*)"\]$/);
  return attr ? oldMatches.call(this, attr[1] || '*') && this.getAttribute(attr[2]) === attr[3]
              : oldMatches.call(this, selector);
};
function dom() {
  const doc = installDom(), create = doc.createElement.bind(doc);
  doc.createElement = (tag) => {
    const node = create(tag); let dirty;
    const dataName = key => 'data-' + String(key).replace(/[A-Z]/g, letter => '-' + letter.toLowerCase());
    Object.defineProperty(node, 'dataset', {value: new Proxy({}, {
      get: (_, key) => node.hasAttribute(dataName(key)) ? node.getAttribute(dataName(key)) : undefined,
      set: (_, key, value) => { node.setAttribute(dataName(key), String(value)); return true; },
    })});
    if (tag.toLowerCase() === 'input') {
      Object.defineProperty(node, 'checked', { get() { return dirty === undefined ? node.hasAttribute('checked') : dirty; }, set(v) { dirty = Boolean(v); } });
      Object.defineProperty(node, 'value', { get() { return node.getAttribute('value') || ''; }, set(v) { node.setAttribute('value', v); } });
    }
    return node;
  };
  return doc;
}
dom();
const admin = await import('../../static/lanes/account/admin.js');
const swarm = (await import('../../static/lanes/swarm/page.js')).default;
const lit = await import('../../static/shell/lit_team.js');
const account = await import('../../static/lanes/account/page.js');
const tick = () => new Promise(resolve => setImmediate(resolve));
const ALL = ['imaging','labs','genomics','swarm','timeline','account','meds','library','case','visit','interview','records','trials','watch','proof','insights','careteam','advocacy','ask'];

test('native admin offering preserves every other workflow across remove/save/readd', async () => {
  dom(); let offered = [...ALL];
  const api = async (path, options = {}) => {
    if (path === '/api/admin/cards' && options.method === 'PUT') offered = [...options.body.offered];
    return { offered: [...offered], users: [] };
  };
  const root = admin.page({api, user:{id:'synthetic-admin', role:'admin'}});
  root.querySelectorAll('button').find(b => b.getAttribute('data-tab') === 'cards').click();
  await tick();
  const inputs = root.querySelectorAll('input');
  assert.deepEqual(inputs.map(i => i.value), ALL);
  const imaging = inputs.find(i => i.value === 'imaging');
  imaging.checked = false; // original checked attribute deliberately stays true.
  root.querySelectorAll('button').find(b => b.textContent === 'Save offering').click();
  await tick(); assert.deepEqual(offered, ALL.filter(k => k !== 'imaging'));
  imaging.checked = true;
  root.querySelectorAll('button').find(b => b.textContent === 'Save offering').click();
  await tick(); assert.deepEqual(offered, ALL);
  assert.deepEqual(admin.KNOWN_CARDS, ALL.slice(0, 6), 'legacy exported API remains compatible');
});

for (const initial of ['stage-portal parent-theme', 'stage-portal page parent-theme']) {
  test(`swarm preserves shell classes through mount/unmount: ${initial}`, async () => {
    const doc = dom(), root = doc.createElement('main'); root.setAttribute('class', initial);
    swarm.mount(root, {api:async () => ({runs:[],events:[]}), nav:() => {}});
    try {
      await tick();
      for (const token of initial.split(' ')) assert.ok(root.classList.contains(token), token);
      assert.ok(root.classList.contains('lane-swarm'));
    } finally { swarm.unmount(); }
    for (const token of initial.split(' ')) assert.ok(root.classList.contains(token), token);
    assert.equal(root.classList.contains('lane-swarm'), false);
    if (!initial.split(' ').includes('page')) assert.equal(root.classList.contains('page'), false);
  });
}

for (const hash of [`#lt_${'a'.repeat(24)}`, '#../foreign']) {
  test(`shell literature mount validates hash and restores saved draft: ${hash}`, async () => {
    const doc = dom(), root = doc.createElement('main'), old = globalThis.location;
    globalThis.location = {hash, pathname:'/app/lit-team'}; const calls = [];
    const id = `lt_${'a'.repeat(24)}`;
    const api = async path => { calls.push(path); return {id, revision:1, status:'draft', stage:'draft', question:'SYNTHETIC public literature question', safe_query:'', roster:[],transcript:[],evidence:[],final:null,consensus:false}; };
    try {
      const controller = lit.default.mount(root, {api}); await tick();
      if (hash.includes('foreign')) assert.deepEqual(calls, []);
      else {
        assert.deepEqual(calls, [`${lit.TEAM_API}/${id}`]);
        assert.equal(controller.getState().run.status, 'draft');
        assert.equal(root.querySelector('#lit-team-question').value, 'SYNTHETIC public literature question');
        assert.ok(root.textContent.includes('Saved draft — no final answer'));
      }
    } finally { lit.default.unmount(); old === undefined ? delete globalThis.location : globalThis.location = old; }
  });
}


test('consent checkbox has an actual associated label hit target', async () => {
  dom();
  const api = async () => ({version:'synthetic-v1', texts:[{scope:'store', title:'SYNTHETIC permission', plain:'Generated fixture.', allows:'Storage.', stops:'Storage stops.'}], allows:{store:true}});
  const root = account.page({api, user:{id:'synthetic-member', role:'member'}, nav:() => {}});
  root.querySelectorAll('button').find(b => b.getAttribute('data-tab') === 'consents').click();
  await tick();
  const box = root.querySelector('#consent-store');
  assert.ok(box);
  assert.equal(box.parentNode.tagName, 'LABEL');
  assert.equal(box.parentNode.getAttribute('for'), box.getAttribute('id'));
  assert.ok(box.parentNode.classList.contains('consent-control'));
  assert.ok(box.parentNode.textContent.includes('SYNTHETIC permission'));
});
