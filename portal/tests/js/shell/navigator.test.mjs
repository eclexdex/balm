/* W1/W2 shell lane: the integrated navigator — redesigned sections (Today, My Health,
 * Intelligence, Care, Trust), the keyboard-first command palette (Ctrl/Cmd-K), the
 * gated Ask desk shortcuts, and the compact mobile bottom navigation. Synthetic data. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const nav1 = await import('../../../static/shell/navigator.js');
const {
  NAV_SECTIONS, DESK_LINKS, ASKABLE, paletteEntries, paletteResults,
  isPaletteHotkey, createCommandPalette, installPaletteHotkey,
  buildShellNav, markNavCurrent, sectionForPath,
} = nav1;

const SRC = readFileSync(fileURLToPath(new URL('../../../static/shell/navigator.js', import.meta.url)), 'utf8');

/* ---------------- the redesigned sections ---------------- */

test('the redesigned navigation is Today, My Health, Intelligence, Care, Trust', () => {
  assert.deepEqual(NAV_SECTIONS.map((s) => s.id), ['today', 'health', 'intelligence', 'care', 'trust']);
  assert.deepEqual(NAV_SECTIONS.map((s) => s.label), ['Today', 'My Health', 'Intelligence', 'Care', 'Trust']);
  assert.equal(NAV_SECTIONS[0].href, '/home');
  assert.ok(NAV_SECTIONS.every((s) => Object.isFrozen(s)));
  // every section lands on a same-site path
  for (const s of NAV_SECTIONS) assert.match(s.href, /^\/[a-z0-9/-]+$/);
});

test('the Ask desk shortcuts are exactly the five desks, deep-linked to /app/ask', () => {
  assert.deepEqual(DESK_LINKS.map((d) => d.name), ['cortex', 'guard', 'reconcile', 'rewind', 'roundtable']);
  for (const d of DESK_LINKS) {
    assert.equal(d.href, `/app/ask#open=desk:${d.name}`);
    assert.ok(d.label && typeof d.label === 'string');
  }
  assert.ok(Object.isFrozen(DESK_LINKS) && DESK_LINKS.every(Object.isFrozen));
});

test('the helper may ask only the eligible evidence lanes', () => {
  for (const lane of ['visit', 'records', 'labs', 'meds', 'imaging', 'case', 'swarm']) {
    assert.ok(ASKABLE.has(lane), lane);
  }
  for (const lane of ['trials', 'account', 'admin', 'proof', 'watch']) assert.equal(ASKABLE.has(lane), false, lane);
});

/* ---------------- palette entries: allowed catalog only ---------------- */

function entries(over = {}) {
  return paletteEntries({ catalog: [], titles: {}, isAdmin: false, askOffered: false, ...over });
}

test('sections always lead the palette; lanes come from the server catalog with its titles', () => {
  const got = entries({ catalog: ['labs', 'meds', 'ask'], titles: { labs: 'Labs' } });
  const sections = got.filter((e) => e.kind === 'section');
  assert.deepEqual(sections.map((e) => e.label), ['Today', 'My Health', 'Intelligence', 'Care', 'Trust']);
  const lanes = got.filter((e) => e.kind === 'lane').map((e) => [e.label, e.href]);
  assert.deepEqual(lanes, [['Labs', '/app/labs'], ['meds', '/app/meds'], ['ask', '/app/ask']]);
});

test('a section links to the first offered lane of its shelf, else its allowed default', () => {
  const byId = (list) => Object.fromEntries(list.filter((e) => e.kind === 'section').map((e) => [e.id.replace('section-', ''), e.href]));
  assert.deepEqual(byId(entries({ catalog: ['meds', 'labs'] })), {
    today: '/home', health: '/app/meds', intelligence: '/app/ask', care: '/app/case', trust: '/app/account',
  });
  assert.equal(byId(entries({})).health, '/app/records', 'default when the shelf offers nothing');
});

test('desk shortcuts appear only when Ask is offered', () => {
  assert.equal(entries({ askOffered: false }).filter((e) => e.kind === 'desk').length, 0);
  const withAsk = entries({ askOffered: true }).filter((e) => e.kind === 'desk');
  assert.deepEqual(withAsk.map((e) => e.href), DESK_LINKS.map((d) => d.href));
});

test('Admin only for admins; hostile catalog kinds never become entries', () => {
  assert.equal(entries({ isAdmin: false }).some((e) => e.href === '/admin'), false);
  assert.equal(entries({ isAdmin: true }).some((e) => e.href === '/admin'), true);
  const bad = entries({ catalog: ['<img src=x>', 'Bad', '../etc', 'a b', 'ok-kind', 'ok-kind'] });
  const lanes = bad.filter((e) => e.kind === 'lane');
  assert.deepEqual(lanes.map((e) => e.href), ['/app/ok-kind'], 'validated and deduped');
  for (const e of bad) {
    assert.ok(e.href.startsWith('/') && !e.href.includes('..') && !/^\/\//.test(e.href), e.href);
  }
});

test('results match label and keywords, rank prefix first, cap the list, and say nothing off-list', () => {
  const list = entries({ catalog: ['labs', 'imaging', 'proof', 'ask'], titles: { labs: 'Labs', imaging: 'Imaging', proof: 'Proof' }, askOffered: true });
  assert.deepEqual(paletteResults(list, 'lab').map((e) => e.label), ['Labs']);
  assert.ok(paletteResults(list, 'PROOF').some((e) => e.label === 'Proof'), 'case-insensitive');
  assert.ok(paletteResults(list, 'audit').some((e) => e.label === 'Trust'), 'keywords reach Trust');
  assert.ok(paletteResults(list, 'round').some((e) => e.href === '/app/ask#open=desk:roundtable'), 'desks are searchable');
  const many = entries({ catalog: Array.from({ length: 30 }, (_, i) => `lane-${i}`) });
  assert.ok(paletteResults(many, 'lane-').length <= 12, 'capped');
  assert.deepEqual(paletteResults(list, 'zzz nothing'), [], 'nothing invented for a bad query');
  assert.equal(paletteResults(list, '').at(0).kind, 'section', 'sections first on an empty query');
});

/* ---------------- the hotkey ---------------- */

test('Ctrl/Cmd-K opens; shifted, alted, repeated or plain k does not', () => {
  assert.equal(isPaletteHotkey({ key: 'k', ctrlKey: true }), true);
  assert.equal(isPaletteHotkey({ key: 'K', metaKey: true }), true);
  for (const e of [{ key: 'k' }, { key: 'k', ctrlKey: true, shiftKey: true }, { key: 'k', metaKey: true, altKey: true },
    { key: 'k', ctrlKey: true, repeat: true }, { key: 'a', ctrlKey: true }]) {
    assert.equal(isPaletteHotkey(e), false, JSON.stringify(e));
  }
});

test('installPaletteHotkey wires document keydown and cleanup detaches it', () => {
  const doc = new StubNode('html');
  let opened = 0;
  let prevented = 0;
  const dispose = installPaletteHotkey({ doc, onOpen: () => { opened += 1; } });
  doc.dispatch('keydown', { key: 'k', ctrlKey: true, preventDefault: () => { prevented += 1; } });
  assert.equal(opened, 1);
  assert.equal(prevented, 1, 'the browser default is suppressed');
  dispose();
  doc.dispatch('keydown', { key: 'k', ctrlKey: true, preventDefault: () => {} });
  assert.equal(opened, 1, 'gone after cleanup');
});

/* ---------------- the palette itself ---------------- */

function setupPalette(opts = {}) {
  installDom();
  const navs = [];
  const palette = createCommandPalette({
    nav: (href) => navs.push(href),
    entries: entries({ catalog: ['labs', 'meds'], titles: { labs: 'Labs' }, askOffered: true }),
    ...opts,
  });
  document.body.appendChild(palette.root);
  return { palette, navs };
}

test('the palette opens focused on the search box, lists entries, and closes on Escape to the opener', () => {
  const { palette } = setupPalette();
  const opener = document.createElement('button');
  document.body.appendChild(opener);
  assert.equal(palette.root.hasAttribute('hidden'), true);
  palette.open({ opener });
  assert.equal(palette.isOpen(), true);
  assert.equal(palette.root.hasAttribute('hidden'), false);
  const input = palette.root.querySelector('.cmdk-input');
  assert.equal(input.focused, true, 'keyboard-first: the box takes focus');
  assert.equal(input.getAttribute('role'), 'combobox');
  assert.equal(input.getAttribute('aria-expanded'), 'true');
  assert.ok(input.getAttribute('aria-controls'));
  assert.ok(input.getAttribute('aria-activedescendant'), 'the first result is active');
  const roles = palette.root.querySelectorAll('[role]');
  assert.ok(roles.some((n) => n.getAttribute('role') === 'dialog'), 'a real dialog role');
  assert.equal(roles.filter((n) => n.getAttribute('role') === 'option').length, palette.root.querySelectorAll('li').length);
  palette.close();
  assert.equal(palette.isOpen(), false);
  assert.equal(opener.focused, true, 'Escape/close returns focus to what opened it');
});

test('Arrow keys move the active option and Enter navigates to exactly that href', () => {
  const { palette, navs } = setupPalette();
  palette.open({});
  const input = palette.root.querySelector('.cmdk-input');
  const active = () => palette.root.querySelectorAll('li').find((n) => n.getAttribute('id') === input.getAttribute('aria-activedescendant'));
  const first = active().getAttribute('data-href');
  palette.root.dispatch('keydown', { key: 'ArrowDown' });
  const second = active().getAttribute('data-href');
  assert.notEqual(second, first);
  palette.root.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(navs, [second]);
  assert.equal(palette.isOpen(), false);
});

test('typing filters the list; Enter follows the match; gibberish Enter navigates nowhere', () => {
  const { palette, navs } = setupPalette();
  palette.open({});
  const input = palette.root.querySelector('.cmdk-input');
  input.value = 'lab';
  input.dispatch('input');
  const items = palette.root.querySelectorAll('li');
  assert.deepEqual(items.map((n) => n.getAttribute('data-href')), ['/app/labs']);
  palette.root.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(navs, ['/app/labs']);
  palette.open({});
  input.value = 'zzz';
  input.dispatch('input');
  assert.equal(palette.root.querySelectorAll('li').length, 0);
  palette.root.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(navs, ['/app/labs'], 'nothing off the list can be activated');
});

test('the palette only ever navigates to allowed entries even if entries change under it', () => {
  const { palette, navs } = setupPalette();
  palette.setEntries(entries({ catalog: ['ask'], askOffered: true }));
  palette.open({});
  const input = palette.root.querySelector('.cmdk-input');
  input.value = 'guard';
  input.dispatch('input');
  palette.root.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(navs, ['/app/ask#open=desk:guard']);
});

test('destroy removes the palette and leaves no nodes behind', () => {
  const { palette } = setupPalette();
  palette.open({});
  palette.destroy();
  assert.equal(palette.root.parentNode, null);
  assert.equal(document.body.querySelector('.cmdk-root'), null);
});

/* ---------------- chrome: top nav + bottom nav ---------------- */

test('buildShellNav makes a five-stop top nav and bottom nav; aria-current follows the path', () => {
  installDom();
  const chrome = buildShellNav({});
  assert.equal(chrome.topNav.tagName, 'NAV');
  assert.equal(chrome.bottomNav.tagName, 'NAV');
  for (const nav of [chrome.topNav, chrome.bottomNav]) {
    const links = nav.querySelectorAll('a');
    assert.deepEqual(links.map((a) => a.textContent.replace(/\s+/g, ' ').trim()).slice(0, 5)
      .filter(Boolean), NAV_SECTIONS.map((s) => s.label), nav.getAttribute('aria-label'));
    for (const a of links) {
      assert.equal(a.getAttribute('data-nav'), '1', 'goes through the shell router');
      assert.ok(a.getAttribute('href').startsWith('/'));
    }
  }
  markNavCurrent(chrome, '/app/labs');
  const current = [...chrome.topNav.querySelectorAll('[aria-current]'), ...chrome.bottomNav.querySelectorAll('[aria-current]')]
    .filter((a) => a.getAttribute('aria-current') === 'page');
  assert.ok(current.length >= 2, 'the active section is marked in both bars');
  assert.ok(current.every((a) => /My Health/.test(a.textContent) || a.getAttribute('href').startsWith('/app/records')
    || a.getAttribute('href') === '/app/labs'), 'labs sits under My Health');
  markNavCurrent(chrome, '/home');
  assert.ok([...chrome.topNav.querySelectorAll('[aria-current]')]
    .some((a) => a.getAttribute('aria-current') === 'page' && a.getAttribute('href') === '/home'));
});

test('sectionForPath maps pages to sections; unknown lanes map to none', () => {
  assert.equal(sectionForPath('/home'), 'today');
  assert.equal(sectionForPath('/app/records'), 'health');
  assert.equal(sectionForPath('/app/swarm'), 'intelligence');
  assert.equal(sectionForPath('/app/case'), 'care');
  assert.equal(sectionForPath('/admin'), 'trust');
  assert.equal(sectionForPath('/app/proof'), 'trust');
  assert.equal(sectionForPath('/app/future-lane'), null);
  assert.equal(sectionForPath('/nonsense'), null);
});

/* ---------------- guards ---------------- */

test('source guards: no innerHTML, no storage, no network, no inline styles, no remote addresses', () => {
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  for (const bad of [/innerHTML/, /outerHTML/, /insertAdjacentHTML/, /localStorage/, /sessionStorage/, /indexedDB/,
    /\bfetch\(/, /XMLHttpRequest/, /WebSocket/, /https?:\/\//, /\.style\b/, /\beval\(/, /new Function/, /\son[a-z]+ *=/]) {
    assert.ok(!bad.test(code), `forbidden pattern ${bad}`);
  }
});

test('the navigator ships scoped CSS with 44px controls and a mobile media query', () => {
  const css = readFileSync(fileURLToPath(new URL('../../../static/shell/navigator.css', import.meta.url)), 'utf8');
  assert.match(css, /44px/);
  assert.match(css, /@media/);
  assert.match(css, /\.cmdk-|\.balm-topnav|\.bottom-nav/);
});
