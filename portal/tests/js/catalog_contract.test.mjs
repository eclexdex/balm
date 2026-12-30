/* Canonical GET /api/home/catalog offered strings through the actual imported UI.
 * P2 (2026-11-09, ERRATA E12): the home is sectioned into shelves, Edit cards is an
 * Arrange sheet over the offered catalog, and the shell lists lanes in a grouped rail. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installCatalogDom, emitClick, button, shownKinds, flush, response } from './shell/catalog_dom.mjs';

installCatalogDom();
const home = await import('../../static/shell/home.js');
const kit = await import('../../static/kit/balm.js');
const snapshot = process.env.CATALOG_SNAPSHOT ? JSON.parse(readFileSync(process.env.CATALOG_SNAPSHOT, 'utf8')) : null;
const offered = snapshot?.catalog.offered || ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account', 'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam', 'advocacy', 'ask'];
const initial = snapshot?.cards.cards || offered.slice(0, 12).map((kind) => ({ kind, title: kind, href: `/app/${kind}`, rows: [], source: 'Synthetic fixture', as_of: null, error: null }));
const clone = (value) => structuredClone(value);

// Independent expectations: stable sections; visible cards lead within each section.
const patientOrder=[['My Story','timeline','case','insights'],['Records','records','visit','labs','imaging','meds','genomics'],['Explore','ask','swarm'],['Care','watch','interview','careteam','advocacy'],['Research','library','lit-team','trials'],['Account & privacy','account','proof','admin']];
const shelved=kinds=>patientOrder.flatMap(([, ...keys])=>kinds.filter(k=>keys.includes(k)));
const checkbox = (root, title) => root.querySelectorAll('input').find((node) => node.getAttribute('aria-label') === `Show ${title} on home`) || null;
const labelledBtn = (root, label) => root.querySelectorAll('button').find((node) => node.getAttribute('aria-label') === label) || null;
async function emitChange(node) {
  assert.ok(node, 'required real UI control is present');
  for (const listener of node.listeners.get('change') || []) await listener.call(node, { target: node });
}

function fixture({ catalog = { offered }, cards = initial } = {}) {
  const doc = installCatalogDom();
  const root = doc.createElement('main');
  doc.body.appendChild(root);
  let saved = clone(cards);
  let failure = null;
  const requests = [];
  const api = async (path, options = {}) => {
    requests.push({ path, ...clone(options) });
    if (path === '/api/home/catalog') {
      if (failure) throw failure;
      return clone(catalog);
    }
    if (path === '/api/home/cards') return { cards: clone(saved) };
    if (path === '/api/home/layout' && options.method === 'PUT') {
      const kinds = options.body.kinds;
      assert.ok(kinds.length > 0 && kinds.length <= 24);
      assert.ok(kinds.every((kind) => offered.includes(kind)));
      saved = kinds.map((kind) => clone(cards.find((card) => card.kind === kind) || { kind, title: kind, href: `/app/${kind}`, rows: [], source: 'Synthetic fixture', as_of: null, error: null }));
      return { kinds: clone(kinds) };
    }
    throw new Error(`Unexpected fixture request ${path}`);
  };
  return { root, api, requests, saved: () => clone(saved), fail: (error) => { failure = error; } };
}

async function mounted(options) {
  const f = fixture(options);
  const page = Object.create(home.default);
  await page.mount(f.root, { api: f.api, user: { display_name: 'Synthetic catalog member' } });
  return { ...f, page };
}

async function shell(catalog, { fail = false, role = 'member' } = {}) {
  const doc = installCatalogDom();
  for (const id of ['view', 'topbar', 'session-slot', 'rail', 'rail-scrim', 'balm-icons']) {
    const node = doc.createElement(id === 'rail' ? 'nav' : 'div'); node.setAttribute('id', id); doc.body.appendChild(node);
  }
  const requests = [];
  globalThis.fetch = async (path) => {
    requests.push(path);
    if (path === '/api/auth/session') return response({ user: { display_name: 'Synthetic catalog member', role }, onboarding_state: 'done' });
    if (path === '/api/home/catalog') { if (fail) throw new Error('Synthetic catalog unavailable'); return response(catalog); }
    if (path === '/api/home/cards') return response({ cards: clone(initial) });
    throw new Error(`Unexpected shell fetch ${path}`);
  };
  const oldInterval = globalThis.setInterval;
  globalThis.setInterval = () => ({ unref() {} });
  try {
    await import(`../../static/shell/app.js?catalog-contract=${shell.serial++}`);
    await flush();
  } finally { globalThis.setInterval = oldInterval; }
  assert.equal(doc.body.textContent.includes('Page unavailable'), false);
  assert.deepEqual(shownKinds(doc.body), shelved(initial.map((card) => card.kind)), 'real routed Home also mounts, shelved');
  const rail = doc.getElementById('rail');
  return { root: doc.body, rail, requests, links: () => rail.querySelectorAll('a'), toggle: labelledBtn(doc.body, 'Switch card') };
}
shell.serial = 0;

test('home shows every layout card under its shelf, in layout order inside the shelf', async () => {
  const f = await mounted();
  assert.deepEqual(shownKinds(f.root), shelved(initial.map((card) => card.kind)));
  const heads = f.root.querySelectorAll('.shelf-head h3').map((node) => node.textContent);
  assert.deepEqual(heads, patientOrder.filter(([, ...keys])=>initial.some(c=>keys.includes(c.kind))).map(g=>g[0]));
  f.page.unmount();
});

test('arrange sheet lists every offered card once under its shelf; layout cards ticked, in layout order', async () => {
  const f = await mounted();
  await emitClick(button(f.root, 'Edit cards'));
  const rows = f.root.querySelectorAll('.arrange-row').map((node) => node.getAttribute('data-kind'));
  assert.deepEqual(rows, shelved([...initial.map(c=>c.kind),...offered.filter(k=>!initial.some(c=>c.kind===k))]));
  assert.equal(new Set(rows).size, offered.length);
  for (const card of initial) assert.equal(checkbox(f.root, card.title).hasAttribute('checked'), true, card.kind);
  for (const kind of offered.filter((k) => !initial.some((card) => card.kind === k))) assert.equal(checkbox(f.root, kind).hasAttribute('checked'), false, kind);
  assert.equal(shownKinds(f.root).length, 0, 'the sheet replaces the tiles while editing');
  f.page.unmount();
});

test('unticking saves the layout without that card; re-ticking adds it back at the end of its shelf', async () => {
  const f = await mounted();
  const before = initial.map((card) => card.kind);
  const removed = initial[0];
  await emitClick(button(f.root, 'Edit cards'));
  assert.equal(button(f.root, 'Save layout').hasAttribute('disabled'), true, 'nothing to save yet');
  await emitChange(checkbox(f.root, removed.title));
  await emitClick(button(f.root, 'Save layout'));
  // The sheet saves in shelf order (order inside a shelf is what the person arranged).
  const first = shelved(before.slice(1));
  assert.deepEqual(f.saved().map((card) => card.kind), first);
  assert.deepEqual([...first].sort(), [...before.slice(1)].sort(), 'same cards minus the unticked one');
  assert.deepEqual(shownKinds(f.root), shelved(first), 'tiles are read back from the server after save');
  await emitClick(button(f.root, 'Edit cards'));
  await emitChange(checkbox(f.root, removed.title));
  await emitClick(button(f.root, 'Save layout'));
  const expected = shelved([...first, removed.kind]);
  assert.deepEqual(f.saved().map((card) => card.kind), expected);
  assert.ok(expected.includes(removed.kind));
  const shelfMates = patientOrder.find(g=>g.includes(removed.kind)).slice(1).filter((k) => expected.includes(k));
  assert.equal(expected.indexOf(removed.kind), Math.max(...shelfMates.map((k) => expected.indexOf(k))), 're-ticked card lands at the end of its shelf');
  const puts = f.requests.filter((request) => request.path === '/api/home/layout');
  assert.deepEqual(puts.map((request) => request.body.kinds), [first, expected]);
  assert.ok(puts.every((request) => request.method === 'PUT'));
  f.page.unmount();
});

test('move up/down reorders inside a shelf and persists that order', async () => {
  const f = await mounted();
  await emitClick(button(f.root, 'Edit cards'));
  const second = initial[1];
  await emitClick(labelledBtn(f.root, `Move ${second.title} up`));
  await emitClick(button(f.root, 'Save layout'));
  const saved = f.saved().map((card) => card.kind);
  assert.equal(saved.indexOf(second.kind) < saved.indexOf(initial[0].kind), true);
  assert.deepEqual([...saved].sort(), [...initial.map((card) => card.kind)].sort(), 'same cards, new order');
  f.page.unmount();
});

test('the last shown card cannot be unticked, and nothing is written', async () => {
  const f = await mounted({ cards: [initial[0]] });
  await emitClick(button(f.root, 'Edit cards'));
  await emitChange(checkbox(f.root, initial[0].title));
  assert.equal(checkbox(f.root, initial[0].title).hasAttribute('checked'), true);
  assert.equal(f.requests.some((request) => request.method === 'PUT'), false);
  assert.ok(document.body.textContent.includes('Keep at least one card'));
  f.page.unmount();
});

test('Done without saving discards the draft and says so', async () => {
  const f = await mounted();
  await emitClick(button(f.root, 'Edit cards'));
  await emitChange(checkbox(f.root, initial[0].title));
  await emitClick(button(f.root, 'Done'));
  assert.deepEqual(shownKinds(f.root), shelved(initial.map((card) => card.kind)));
  assert.equal(f.requests.some((request) => request.method === 'PUT'), false);
  assert.ok(document.body.textContent.includes('not saved'));
  f.page.unmount();
});

test('catalog outage is honest while current home cards remain available', async () => {
  const f = fixture(); f.fail(new Error('Synthetic offline'));
  const page = Object.create(home.default);
  await page.mount(f.root, { api: f.api });
  await emitClick(button(f.root, 'Edit cards'));
  assert.deepEqual(shownKinds(f.root), shelved(initial.map((card) => card.kind)));
  assert.match(f.root.textContent, /catalog.*unavailable/i);
  assert.equal(f.root.querySelectorAll('.arrange-row').length, 0);
  page.unmount();
});

test('catalog retry uses offered and can arrange after an initial outage', async () => {
  const f = fixture(); f.fail(new Error('Synthetic offline'));
  const page = Object.create(home.default);
  await page.mount(f.root, { api: f.api });
  f.fail(null);
  await emitClick(button(f.root, 'Edit cards'));
  assert.equal(f.root.querySelectorAll('.arrange-row').length, offered.length);
  assert.equal(f.requests.filter((request) => request.path === '/api/home/catalog').length, 2);
  page.unmount();
});

test('rail boots from the actual offered shape: Home, Atlas shortcut, then every lane under its shelf in server order, plus Literature team', async () => {
  const f = await shell({ offered });
  const links=f.links().filter(a=>a.classList.contains('rail-item'));
  const lanes=links.filter(a=>a.getAttribute('data-tool')?.startsWith('lane-'));
  assert.deepEqual(lanes.map(a=>a.getAttribute('href')),shelved(offered).map(k=>'/app/'+k));
  assert.deepEqual(lanes.map(a=>a.textContent),shelved(offered),'without catalog names use the original ids');
  assert.equal(links[0].getAttribute('href'),'/home');
  assert.equal(links.find(a=>a.getAttribute('href')==='/app/records#open=atlas:vault').textContent,'Atlas');
  for(const href of ['/app/lit-team','/app/genomics','/app/ask#open=desk:constellation','/app/records#open=atlas:echo','/app/labs#open=lens:compare'])assert.equal(links.filter(a=>a.getAttribute('href')===href).length,1,href);
  assert.deepEqual(f.rail.querySelectorAll('.rail-group h3').map(node=>node.textContent),patientOrder.map(g=>g[0]));
  // (the DOM stub has no attribute-value selectors; filter by attribute instead)
  assert.deepEqual(f.links().filter((a) => a.getAttribute('aria-current') === 'page').map((a) => a.getAttribute('href')), ['/home']);
  assert.equal(f.links().filter((a) => a.getAttribute('href') === '/admin').length, 0, 'members see no Admin entry');
});

test('rail uses catalog titles when the server sends them, and admins get the Admin entry under Account & privacy', async () => {
  const f = await shell({ offered, titles: { labs: 'Labs', meds: 'Medications' } }, { role: 'admin' });
  const byHref = new Map(f.links().map((link) => [link.getAttribute('href'), link.textContent]));
  assert.equal(byHref.get('/app/labs'), 'Labs');
  assert.equal(byHref.get('/app/meds'), 'Medications');
  assert.equal(byHref.get('/app/imaging'), 'imaging');
  assert.equal(byHref.get('/admin'), 'Admin');
});

test('Cards button opens the rail as a drawer; Escape and the scrim close it', async () => {
  const f = await shell({ offered });
  assert.ok(f.toggle);
  assert.equal(f.toggle.getAttribute('aria-expanded'), 'false');
  await emitClick(f.toggle);
  assert.ok(f.rail.classList.contains('open'));
  assert.equal(f.toggle.getAttribute('aria-expanded'), 'true');
  assert.equal(document.getElementById('rail-scrim').hasAttribute('hidden'), false);
  await emitClick(f.toggle);
  assert.equal(f.rail.classList.contains('open'), false);
  assert.equal(document.getElementById('rail-scrim').hasAttribute('hidden'), true);
});

test('the cards list is not offered on the Getting started screens, and comes back afterwards', async () => {
  const doc = installCatalogDom();
  for (const id of ['app-root', 'view', 'topbar', 'session-slot', 'rail', 'rail-scrim', 'balm-icons']) {
    const node = doc.createElement(id === 'rail' ? 'nav' : 'div'); node.setAttribute('id', id); doc.body.appendChild(node);
  }
  const requests = [];
  globalThis.fetch = async (path) => {
    requests.push(path);
    if (path === '/api/auth/session') return response({ user: { display_name: 'Synthetic catalog member', role: 'member' }, onboarding_state: 'consult' });
    if (path === '/api/home/catalog') return response({ offered });
    throw new Error(`Unexpected shell fetch ${path}`);   // the onboarding screens themselves are not under test here
  };
  const oldInterval = globalThis.setInterval;
  globalThis.setInterval = () => ({ unref() {} });
  let app;
  try {
    app = await import(`../../static/shell/app.js?catalog-contract=${shell.serial++}`);
    await flush();
  } finally { globalThis.setInterval = oldInterval; }
  const rail = doc.getElementById('rail');
  const portal = doc.getElementById('app-root');
  const toggle = labelledBtn(doc.body, 'Switch card');
  // onboarding is pending, so the shell opened it: the list and its button are out of reach
  assert.ok(doc.body.querySelector('.onb-glue'), 'the Getting started page is what is on screen');
  assert.ok(rail.querySelectorAll('a').length > 1, 'the list is built, ready for afterwards');
  assert.equal(rail.hasAttribute('hidden'), true);
  assert.equal(rail.hasAttribute('inert'), true);
  assert.equal(rail.classList.contains('open'), false);
  assert.equal(toggle.hasAttribute('hidden'), true);
  assert.equal(portal.classList.contains('no-cards'), true);
  assert.ok(doc.body.querySelector('.onb-leave'), 'the screen keeps its own way out, which asks first');
  // every other page offers the list again; the calls are idempotent
  for (const on of [true, true, false, false, true]) {
    app.offerCards(on);
    assert.equal(rail.hasAttribute('hidden'), !on);
    assert.equal(rail.hasAttribute('inert'), !on);
    assert.equal(toggle.hasAttribute('hidden'), !on);
    assert.equal(portal.classList.contains('no-cards'), !on);
  }
  // an open drawer is closed before it is taken away
  app.openRail();
  assert.equal(rail.classList.contains('open'), true);
  app.offerCards(false);
  assert.equal(rail.classList.contains('open'), false);
  assert.equal(doc.getElementById('rail-scrim').hasAttribute('hidden'), true);
  app.offerCards(true);
  const css = (await import('node:fs')).readFileSync(new URL('../../static/kit/balm.css', import.meta.url), 'utf8');
  assert.match(css, /\.portal\.no-cards \{ grid-template-columns: minmax\(0, 1fr\); grid-template-areas: "top" "session" "stage"; \}/);
  const src = (await import('node:fs')).readFileSync(new URL('../../static/shell/app.js', import.meta.url), 'utf8');
  assert.match(src, /offerCards\(res\.route !== 'onboard'\);/);
});

test('unavailable catalog shows failure in the rail rather than a false empty offering', async () => {
  const f = await shell(null, { fail: true });
  assert.match(f.rail.textContent, /catalog.*unavailable/i);
  assert.deepEqual(f.links().map((link) => link.getAttribute('href')), ['/home']);
});

test('malformed and kinds-only payloads fail honestly, never invent descriptors', async () => {
  for (const payload of [null, [], {}, { offered: 'labs' }, { kinds: [{ kind: 'labs', title: 'Invented availability' }] }]) {
    const f = await mounted({ catalog: payload });
    await emitClick(button(f.root, 'Edit cards'));
    assert.match(f.root.textContent, /catalog.*unavailable/i);
    assert.doesNotMatch(f.root.textContent, /Invented availability/);
    f.page.unmount();
    const app = await shell(payload);
    assert.match(app.rail.textContent, /catalog.*unavailable/i);
  }
});

test('unknown safe IDs are inert labels; duplicate and hostile IDs cannot inject navigation', async () => {
  const hostile = ['javascript:alert(1)', '../account', '//outside.fixture.test', 'labs?next=/admin', 'labs#x', 'lab\\s', '<img src=x onerror=alert(1)>', { kind: 'labs', title: '<script>1</script>' }, null, 42];
  const payload = { offered: ['labs', 'future-lane', 'labs', ...hostile, 'genomics'] };
  const f = await mounted({ catalog: payload, cards: [initial.find((card) => card.kind === 'labs')] });
  await emitClick(button(f.root, 'Edit cards'));
  assert.deepEqual(f.root.querySelectorAll('.arrange-row').map((node) => node.getAttribute('data-kind')), ['labs', 'genomics', 'future-lane']);
  assert.equal(f.root.querySelectorAll('script').length, 0);
  const app = await shell(payload);
  assert.deepEqual(app.links().map((link) => link.getAttribute('href')), ['/home', '/app/labs', '/app/genomics', '/app/labs#open=lens:compare', '/app/lit-team', '/app/future-lane']);
  assert.equal(app.root.querySelectorAll('script').length, 0);
  assert.doesNotMatch(app.root.textContent, /onerror|<script>|javascript:/);
  f.page.unmount();
});

test('empty canonical offering is valid and is not confused with an outage', async () => {
  const f = await mounted({ catalog: { offered: [] } });
  await emitClick(button(f.root, 'Edit cards'));
  assert.match(f.root.textContent, /offers no cards to arrange/);
  assert.doesNotMatch(f.root.textContent, /catalog.*unavailable/i);
  f.page.unmount();
});

test('a re-ticked future card shows its last server availability after save, never an invented ready card', async () => {
  const cards = clone(initial);
  const genomics = cards.find((card) => card.kind === 'genomics');
  // Explicit server-shaped future-card fixture, never runtime availability copy.
  genomics.badge = { text: 'Coming soon', tone: 'hold' };
  genomics.rows = [{ label: 'DNA models', value: 'Cataloged, not serving' }];
  const f = await mounted({ cards });
  await emitClick(button(f.root, 'Edit cards'));
  await emitChange(checkbox(f.root, genomics.title));
  await emitClick(button(f.root, 'Save layout'));
  assert.equal(shownKinds(f.root).includes('genomics'), false);
  await emitClick(button(f.root, 'Edit cards'));
  await emitChange(checkbox(f.root, genomics.title));
  await emitClick(button(f.root, 'Save layout'));
  const tile = f.root.querySelectorAll('article.tile').find((node) => node.getAttribute('data-kind') === 'genomics');
  assert.ok(tile.textContent.includes('Coming soon'), 'server availability is read back, not replaced');
  assert.ok(tile.textContent.includes('Cataloged, not serving'));
  assert.equal(tile.querySelector('h3').textContent, genomics.title);
  f.page.unmount();
});

// The production kit is retained, including actual toasts; don't leave timers
// pending after this isolated test file completes.
test.after(() => {
  for (const close of document.body.querySelectorAll('.toast-x')) close.click();
  kit._resetCsrf();
});