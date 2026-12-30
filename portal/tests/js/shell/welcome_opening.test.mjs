/* The welcome opening (static/shell/welcome_opening.js): one mount call, a short skippable
 * scene, a clean hand-over to onboarding, and nothing left behind. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { installDom } from '../kit/domstub.mjs';
import { browser, fakeTimers } from './signon_env.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '../../..');
const W = await import('../../../static/shell/welcome_opening.js');
const tick = () => new Promise((resolve) => setImmediate(resolve));
const button = (scene, text) => scene.querySelectorAll('button').find((b) => b.textContent === text);

function mount(opts = {}, env = browser()) {
  const host = env.doc.createElement('div');
  env.doc.body.appendChild(host);
  const timers = fakeTimers();
  const said = [];
  const ctl = W.mountWelcomeOpening(host, { document: env.doc, window: env.win, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout,
    onDone: (r) => said.push(r), ...opts });
  return { ...env, host, timers, said, ctl, scene: host.querySelector('.so-welcome') };
}

test('one call draws the whole scene: what BALM is, in the product\'s own words', () => {
  const m = mount();
  const s = m.scene;
  assert.ok(s, 'appended to the host');
  assert.equal(m.host.children.length, 1);
  assert.equal(s.tagName, 'SECTION');
  assert.equal(s.getAttribute('aria-label'), 'Welcome to BALM');
  assert.equal(s.getAttribute('data-theme'), 'dark', 'the scene is the artwork\'s own forest in both themes');
  assert.equal(s.querySelector('h1').textContent, 'Welcome to BALM');
  assert.equal(s.querySelector('.so-w-lede').textContent, 'Your records, your keys, your proof.');
  assert.deepEqual(s.querySelectorAll('.so-w-lines li').map((li) => li.querySelector('b').textContent), ['Your records', 'Your keys', 'Your proof']);
  assert.deepEqual(s.querySelectorAll('.so-w-lines li').map((li) => li.querySelector('span').textContent), W.LINES.map((l) => l.body));
  for (const line of W.LINES) {
    assert.ok(line.body.length <= 90, 'a few words each');
    assert.match(line.body, /\.$/);
  }
  // the three lines answer the three phrases of the tagline, in order
  assert.deepEqual(W.LINES.map((l) => l.head.toLowerCase() + (l.head === 'Your proof' ? '.' : ', ')), W.LEDE.map((p) => p.toLowerCase()));
  // the full original artwork, never a substitute
  const img = s.querySelector('.so-w-art img');
  assert.equal(img.getAttribute('src'), '/static/brand/brand-hero.png');
  assert.equal(img.getAttribute('width'), '1024'); assert.equal(img.getAttribute('height'), '1024');
  assert.match(img.getAttribute('alt'), /OPERATION \/ TREE OF LIFE \/ GENOMICS • EVIDENCE • BALM/);
  // two ways on, both real buttons
  assert.deepEqual(s.querySelectorAll('button').map((b) => [b.textContent, b.getAttribute('type')]), [['Continue', 'button'], ['Skip intro', 'button']]);
  assert.equal(s.querySelector('.so-w-field').getAttribute('aria-hidden'), 'true');
  assert.equal(s.querySelector('.so-w-field').textContent, '');
  m.ctl.destroy();
});

test('the name and the heading are the host\'s to choose', () => {
  const named = mount({ name: '  Pat Example  ' });
  assert.equal(named.scene.querySelector('h1').textContent, 'Welcome, Pat Example');
  named.ctl.destroy();
  const long = mount({ name: 'x'.repeat(300) });
  assert.equal(long.scene.querySelector('h1').textContent.length, 'Welcome, '.length + 80, 'a very long name is cut, not spilled');
  long.ctl.destroy();
  for (const odd of [null, 42, '', '   ', {}]) {
    const m = mount({ name: odd });
    assert.equal(m.scene.querySelector('h1').textContent, 'Welcome to BALM');
    m.ctl.destroy();
  }
  const bare = mount({ heading: false });
  assert.equal(bare.scene.querySelector('h1'), null, 'the page around it keeps its own heading');
  assert.equal(bare.scene.querySelector('.so-w-lede').textContent, 'Your records, your keys, your proof.');
  bare.ctl.destroy();
  assert.throws(() => W.mountWelcomeOpening(null), /host must be a DOM element/);
  assert.throws(() => W.mountWelcomeOpening({}), /host must be a DOM element/);
});

test('inside a page that has its own heading and Continue: the scene alone, which never ends by itself', async () => {
  const m = mount({ heading: false, actions: false });
  assert.equal(m.scene.querySelectorAll('button').length, 0);
  assert.equal(m.scene.querySelector('h1'), null);
  assert.equal(m.scene.querySelector('.so-w-actions'), null);
  assert.equal(m.scene.querySelectorAll('.so-w-lines li').length, 3);
  assert.equal(m.scene.getAttribute('data-so-w'), 'playing');
  m.timers.runAll(); // it settles ...
  assert.equal(m.scene.getAttribute('data-so-w'), 'settled');
  await tick();
  assert.deepEqual(m.said, [], '... and waits for the page\'s own button');
  m.ctl.destroy(); // the page moves on and removes it
  assert.deepEqual(m.said, []);
  assert.equal(m.host.children.length, 0);
  // Escape while it plays still cuts it short, for the page to move on
  const n = mount({ heading: false, actions: false });
  n.fire('keydown', { key: 'Escape' });
  assert.deepEqual(n.said, [{ skipped: true, reducedMotion: false }]);
  n.ctl.destroy();
  // and in reduced motion it is simply the still scene
  const still = mount({ heading: false, actions: false }, browser({ reduce: true }));
  assert.equal(still.scene.getAttribute('data-so-w'), 'settled');
  assert.equal(still.timers.size, 0);
  still.ctl.destroy();
});

test('it plays, then rests: nothing advances by itself, and Continue hands over once', async () => {
  const m = mount();
  assert.equal(m.scene.getAttribute('data-so-w'), 'playing');
  assert.equal(m.scene.hasAttribute('hidden'), false);
  assert.deepEqual(m.timers.delays(), [W.SETTLE_AFTER_MS], 'one backstop timer');
  assert.equal(m.listening('keydown'), 1);
  // the tree grows once the picture is there, and the sheet is then taken away
  const art = m.scene.querySelector('.so-w-art');
  const veil = art.querySelector('.so-veil');
  assert.ok(veil);
  assert.equal(art.classList.contains('so-grow'), false);
  art.querySelector('img').dispatch('load');
  assert.equal(art.classList.contains('so-grow'), true);
  veil.querySelector('i').dispatch('animationend');
  assert.equal(art.querySelector('.so-veil'), null);
  // the end of an earlier line does not end the scene; the end of the last one does
  const lines = m.scene.querySelector('.so-w-lines');
  lines.dispatch('animationend', { target: lines.children[0] });
  assert.equal(m.scene.getAttribute('data-so-w'), 'playing');
  lines.dispatch('animationend', { target: lines.children[2] });
  assert.equal(m.scene.getAttribute('data-so-w'), 'settled');
  assert.ok(button(m.scene, 'Continue').classList.contains('so-rise'), 'Continue arrives');
  assert.equal(m.timers.size, 0, 'the backstop is cancelled');
  assert.equal(m.listening('keydown'), 0);
  // resting: no hand-over has happened
  await tick();
  assert.deepEqual(m.said, []);
  let settled = false;
  m.ctl.done.then(() => { settled = true; });
  await tick();
  assert.equal(settled, false, 'done waits for the person');
  // Escape on a resting scene does nothing (it belongs to the page's menus)
  m.fire('keydown', { key: 'Escape' });
  assert.deepEqual(m.said, []);
  // Continue: once
  button(m.scene, 'Continue').click();
  button(m.scene, 'Continue').click();
  button(m.scene, 'Skip intro').click();
  m.ctl.skip();
  assert.deepEqual(m.said, [{ skipped: false, reducedMotion: false }]);
  assert.deepEqual(await m.ctl.done, { skipped: false, reducedMotion: false });
  m.ctl.destroy();
  assert.deepEqual(m.said.length, 1, 'destroy after the hand-over says nothing more');
});

test('skippable from the first frame: the button, Escape, or skip() — and a skip is still a hand-over to onboarding', async () => {
  for (const how of ['button', 'escape', 'call']) {
    const m = mount();
    assert.equal(m.scene.getAttribute('data-so-w'), 'playing');
    if (how === 'button') button(m.scene, 'Skip intro').click();
    if (how === 'escape') m.fire('keydown', { key: 'Escape' });
    if (how === 'call') m.ctl.skip();
    assert.deepEqual(m.said, [{ skipped: true, reducedMotion: false }], how);
    assert.deepEqual(await m.ctl.done, { skipped: true, reducedMotion: false });
    assert.equal(m.timers.size, 0, `${how}: no timer left`);
    assert.equal(m.listening('keydown'), 0, `${how}: no listener left`);
    assert.equal(m.scene.querySelector('.so-veil'), null, `${how}: the sheet is gone`);
    m.ctl.destroy();
  }
  // other keys, and an Escape something else already handled, are left alone
  const m = mount();
  m.fire('keydown', { key: 'Enter' });
  m.fire('keydown', { key: 'Escape', defaultPrevented: true });
  assert.deepEqual(m.said, []);
  assert.equal(m.scene.getAttribute('data-so-w'), 'playing');
  m.ctl.destroy();
});

test('the backstop settles a scene whose animations never report', () => {
  const m = mount();
  m.timers.runAll();
  assert.equal(m.scene.getAttribute('data-so-w'), 'settled');
  assert.equal(m.scene.querySelector('.so-veil'), null);
  assert.deepEqual(m.said, [], 'settling is not leaving');
  m.ctl.destroy();
});

test('a person who was on "Skip intro" when it left the page is put on Continue', () => {
  const m = mount();
  const skip = button(m.scene, 'Skip intro'), go = button(m.scene, 'Continue');
  m.doc.activeElement = skip;
  m.timers.runAll();
  assert.equal(go.focused, true);
  m.ctl.destroy();
  // otherwise the cursor is left where the person had it
  const n = mount();
  n.doc.activeElement = n.doc.body;
  n.timers.runAll();
  assert.notEqual(button(n.scene, 'Continue').focused, true);
  n.ctl.destroy();
});

for (const [name, make] of [
  ['the OS setting', () => browser({ reduce: true })],
  ['<html data-motion="reduce">', () => { const e = browser(); e.doc.documentElement.setAttribute('data-motion', 'reduce'); return e; }],
]) {
  test(`reduced motion (${name}): the complete scene, still, with Continue ready`, async () => {
    const m = mount({}, make());
    assert.equal(m.scene.getAttribute('data-so-w'), 'settled');
    assert.equal(m.scene.hasAttribute('hidden'), false);
    assert.equal(m.scene.querySelector('.so-veil'), null, 'no sheet');
    assert.equal(m.scene.querySelectorAll('.so-rise').length + m.scene.querySelectorAll('.so-grow').length, 0, 'no motion mark');
    assert.equal(m.timers.size, 0, 'no timer');
    assert.equal(m.listening('keydown'), 0, 'no listener');
    assert.equal(m.scene.querySelector('.so-w-lede').textContent, 'Your records, your keys, your proof.');
    assert.equal(m.scene.querySelectorAll('.so-w-lines li').length, 3);
    await tick();
    assert.deepEqual(m.said, [], 'still waits for the person');
    button(m.scene, 'Continue').click();
    assert.deepEqual(m.said, [{ skipped: false, reducedMotion: true }]);
    m.ctl.destroy();
  });
}

test('with no browser to ask (node --test, the plain stub) it is the still scene, and works', async () => {
  const doc = installDom();
  const host = doc.createElement('div');
  doc.body.appendChild(host);
  const said = [];
  const ctl = W.mountWelcomeOpening(host, { onDone: (r) => said.push(r) });
  const scene = host.querySelector('.so-welcome');
  assert.equal(scene.getAttribute('data-so-w'), 'settled');
  assert.equal(scene.querySelector('.so-veil'), null);
  button(scene, 'Continue').click();
  assert.deepEqual(said, [{ skipped: false, reducedMotion: true }]);
  assert.deepEqual(await ctl.done, { skipped: false, reducedMotion: true });
  ctl.destroy();
  assert.equal(host.children.length, 0);
});

test('the stylesheet: linked once; if it has not been applied yet the scene waits out of sight, never unstyled', () => {
  // already applied (the sign-in page linked it, or an earlier mount did)
  const ready = mount();
  assert.equal(ready.doc.head.querySelectorAll('link').length, 1);
  assert.equal(ready.doc.head.querySelector('link').getAttribute('href'), '/static/kit/signon.css');
  assert.equal(ready.doc.head.querySelector('link').getAttribute('id'), 'signon-css');
  const second = W.mountWelcomeOpening(ready.host, { document: ready.doc, window: ready.win });
  assert.equal(ready.doc.head.querySelectorAll('link').length, 1, 'never linked twice');
  second.destroy();
  ready.ctl.destroy();
  // not applied yet: hidden until the link reports
  const late = mount({}, browser({ css: false }));
  assert.equal(late.scene.hasAttribute('hidden'), true);
  assert.deepEqual(late.timers.delays(), [W.CSS_WAIT_MS]);
  late.flags.css = true;
  late.doc.head.querySelector('link').dispatch('load');
  assert.equal(late.scene.hasAttribute('hidden'), false);
  assert.equal(late.scene.getAttribute('data-so-w'), 'playing');
  late.ctl.destroy();
  // it never arrives: after the wait the words are shown as they are, with Continue
  const never = mount({}, browser({ css: false }));
  never.timers.runAll();
  assert.equal(never.scene.hasAttribute('hidden'), false);
  assert.equal(never.scene.getAttribute('data-so-w'), 'settled');
  assert.equal(never.scene.querySelector('.so-veil'), null);
  button(never.scene, 'Continue').click();
  assert.deepEqual(never.said, [{ skipped: false, reducedMotion: false }]);
  never.ctl.destroy();
  // a broken link: the same, and the wait is over (no timer left)
  const broken = mount({}, browser({ css: false }));
  broken.doc.head.querySelector('link').dispatch('error');
  assert.equal(broken.scene.hasAttribute('hidden'), false);
  assert.equal(broken.scene.getAttribute('data-so-w'), 'settled');
  assert.equal(broken.timers.size, 0);
  broken.ctl.destroy();
  // a still page waits for its stylesheet too (never unstyled words), then is simply complete
  const still = mount({}, browser({ css: false, reduce: true }));
  assert.equal(still.scene.hasAttribute('hidden'), true);
  still.flags.css = true;
  still.doc.head.querySelector('link').dispatch('load');
  assert.equal(still.scene.hasAttribute('hidden'), false);
  assert.equal(still.scene.getAttribute('data-so-w'), 'settled');
  assert.equal(still.scene.querySelector('.so-veil'), null);
  assert.equal(still.timers.size, 0);
  assert.equal(still.listening('keydown'), 0);
  still.ctl.destroy();
});

test('destroy removes the scene, its listeners and its timers; it never calls onDone', async () => {
  const m = mount();
  const sibling = m.doc.createElement('p');
  m.host.appendChild(sibling);
  m.ctl.destroy();
  assert.equal(m.host.querySelector('.so-welcome'), null);
  assert.deepEqual(m.host.children, [sibling], 'the host\'s other children are left alone');
  assert.equal(m.timers.size, 0);
  assert.equal(m.listening('keydown'), 0);
  assert.deepEqual(m.said, []);
  assert.deepEqual(await m.ctl.done, { skipped: true, reducedMotion: false, destroyed: true });
  m.ctl.destroy(); // twice is fine
  m.ctl.skip(); // and nothing can leave after it
  assert.deepEqual(m.said, []);
  // while waiting for the stylesheet
  const late = mount({}, browser({ css: false }));
  late.ctl.destroy();
  assert.equal(late.timers.size, 0);
  late.flags.css = true;
  late.doc.head.querySelector('link').dispatch('load');
  assert.equal(late.host.querySelector('.so-welcome'), null, 'a late stylesheet revives nothing');
  assert.deepEqual(late.said, []);
});

test('a host that throws from onDone does not break the scene', async () => {
  const env = browser();
  const host = env.doc.createElement('div');
  env.doc.body.appendChild(host);
  const timers = fakeTimers();
  let calls = 0;
  const ctl = W.mountWelcomeOpening(host, { document: env.doc, window: env.win, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout,
    onDone: () => { calls += 1; throw new Error('host fault'); } });
  assert.throws(() => ctl.skip(), /host fault/, 'the fault is the host\'s to see');
  assert.deepEqual(await ctl.done, { skipped: true, reducedMotion: false }, 'the promise had already resolved');
  assert.doesNotThrow(() => ctl.skip());
  assert.equal(calls, 1);
  assert.equal(timers.size, 0);
  assert.equal(env.listening('keydown'), 0);
  ctl.destroy();
});

test('self-contained: no imports, no requests, no storage, no inline style, no raw HTML', () => {
  const src = readFileSync(join(ROOT, 'static/shell/welcome_opening.js'), 'utf8');
  const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  assert.doesNotMatch(code, /^import /m);
  assert.doesNotMatch(code, /innerHTML|\.style\b|setAttribute\('style'|fetch\(|XMLHttpRequest|localStorage|sessionStorage|requestAnimationFrame|setInterval|https?:/);
  assert.match(src, /mountWelcomeOpening\(host, \{ name: user\.display_name, onDone: \(\) => startOnboarding\(\) \}\)/, 'the documented one-line mount');
  // nothing here belongs to the onboarding scripts another seat owns
  assert.doesNotMatch(code, /onboard_|\/api\//);
});
