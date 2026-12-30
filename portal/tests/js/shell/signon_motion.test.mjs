/* First sign-on motion (static/shell/signon_motion.js): presentation only.
 * What is pinned here: the module never changes what sign-in does (same requests, same
 * messages, same fields, same focus), it stays still when asked to, it never dresses a
 * secret, it cleans up after itself, and without a real browser it does nothing at all.
 * Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { browser, fakeTimers, mountLogin, soMarks, SYN, ok, refused } from './signon_env.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '../../..');
const M = await import('../../../static/shell/signon_motion.js');
const MOTION = ['so-rise', 'so-slide', 'so-live', 'so-ph', 'so-error', 'so-pop', 'so-ready', 'so-settle', 'so-arrive', 'so-grow', 'so-veil', 'so-busy'];
const has = (root, cls) => root.querySelectorAll(`.${cls}`).length;
const classesOf = (node) => new Set(`${node.getAttribute('class') || ''} ${node.classList.value}`.split(/\s+/).filter(Boolean));

/* ---------------------------------------------------------------- pure helpers */

test('the ribbon: two steps to sign in, three to set an account up, and the last screen keeps its ribbon', () => {
  assert.deepEqual(M.stepsFor('credentials'), { flow: 'signin', labels: M.FLOWS.signin, index: 0 });
  assert.deepEqual(M.stepsFor('totp', 'signin'), { flow: 'signin', labels: M.FLOWS.signin, index: 1 });
  assert.deepEqual(M.stepsFor('invite'), { flow: 'setup', labels: M.FLOWS.setup, index: 0 });
  assert.deepEqual(M.stepsFor('enroll', 'signin'), { flow: 'setup', labels: M.FLOWS.setup, index: 1 }, 'a first sign-in with no authenticator yet joins the set-up ribbon');
  assert.deepEqual(M.stepsFor('recovery', 'setup'), { flow: 'setup', labels: M.FLOWS.setup, index: 2 });
  assert.equal(M.stepsFor('done', 'signin').index, 2, 'every step done');
  assert.equal(M.stepsFor('done', 'setup').index, 3);
  assert.equal(M.stepsFor('done', 'setup').flow, 'setup');
  assert.equal(M.stepsFor('credentials', 'setup').flow, 'signin', 'sent back to the password step: the sign-in ribbon again');
  assert.equal(M.stepsFor('something-new').index, 0, 'an unknown screen never throws');
  assert.deepEqual([...M.FLOWS.signin], ['Password', 'Code']);
  assert.deepEqual([...M.FLOWS.setup], ['Password', 'Authenticator', 'Recovery codes']);
});

test('how one draw relates to the one before', () => {
  assert.equal(M.travelOf(null, 'credentials'), 'first');
  assert.equal(M.travelOf('credentials', 'credentials'), 'same');
  assert.equal(M.travelOf('totp', 'totp'), 'same');
  assert.equal(M.travelOf('credentials', 'totp'), 'forward');
  assert.equal(M.travelOf('credentials', 'enroll'), 'forward');
  assert.equal(M.travelOf('invite', 'enroll'), 'forward');
  assert.equal(M.travelOf('enroll', 'recovery'), 'forward');
  assert.equal(M.travelOf('recovery', 'done'), 'forward');
  assert.equal(M.travelOf('totp', 'done'), 'forward');
  assert.equal(M.travelOf('totp', 'credentials'), 'back');
  assert.equal(M.travelOf('enroll', 'credentials'), 'back');
});

test('reduced motion: the OS setting, the page switch, or nobody to ask all mean "be still"', () => {
  const html = (motion) => ({ documentElement: { getAttribute: (k) => (k === 'data-motion' ? motion : null) } });
  const win = (matches) => ({ matchMedia: () => ({ matches }) });
  assert.equal(M.motionReduced(html(null), win(false)), false);
  assert.equal(M.motionReduced(html(null), win(true)), true, 'the OS setting');
  assert.equal(M.motionReduced(html('reduce'), win(false)), true, 'the page switch (V4 "Calm motion")');
  assert.equal(M.motionReduced(html(null), {}), true, 'no matchMedia: stay still');
  assert.equal(M.motionReduced(html(null), null), true);
  assert.equal(M.motionReduced(html(null), { matchMedia() { throw new Error('blocked'); } }), true);
});

/* ---------------------------------------------------------------- login.js wiring */

test('login.js makes one call and keeps its promises: no animation loop, no timer loop, no welcome art', () => {
  const src = readFileSync(join(ROOT, 'static/shell/login.js'), 'utf8');
  assert.equal(src.split("import { signon } from './signon_motion.js';").length - 1, 1);
  assert.equal(src.split('signon.').length - 1, 1, 'exactly one use of the motion module');
  assert.equal(src.split('signon.present(root, machine);').length - 1, 1);
  assert.doesNotMatch(src, /requestAnimationFrame|setInterval|startOnboardArt|\.animate\(/);
  // the hook is the last statement of render(), after the cursor has been placed
  const hook = src.indexOf('signon.present(root, machine);');
  assert.ok(hook > src.indexOf("if (again) again.focus({ preventScroll: true });"), 'after focus is placed');
  assert.match(src.slice(hook, hook + 60), /^signon\.present\(root, machine\);\n\}\n/);
  // the module asks login.js for nothing but the state name
  const mod = readFileSync(join(ROOT, 'static/shell/signon_motion.js'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  assert.deepEqual([...new Set(mod.match(/machine\.[a-zA-Z]+/g))], ['machine.state']);
  assert.doesNotMatch(mod, /^import /m, 'self-contained: no imports');
  assert.doesNotMatch(mod, /innerHTML|\.style\b|setAttribute\('style'|fetch\(|XMLHttpRequest|localStorage|sessionStorage|requestAnimationFrame|setInterval/);
});

test('without a real browser the module does nothing at all (the existing sign-in tests see the page as it was)', async () => {
  const f = await mountLogin('plain-stub');
  try {
    assert.deepEqual(soMarks(f.doc.documentElement), [], 'no class, no attribute, no element of ours anywhere');
    assert.equal(f.root.querySelector('.so-steps'), null);
    assert.equal(f.doc.body.querySelector('.so-field'), null);
    assert.equal(f.root.querySelector('.balm-logo-hero'), null, 'the returning sign-in page is untouched');
    assert.equal(f.listening('visibilitychange'), 0);
    assert.equal(f.root.getAttribute('class'), 'login-wrap balm-logo-auth');
  } finally { f.restore(); }
});

/* ---------------------------------------------------------------- the first draw */

test('first draw of the sign-in page: field, artwork, ribbon and one bounded stagger; the form itself is untouched', async () => {
  const f = await mountLogin('first-draw', { capable: true });
  try {
    // the stylesheet is linked once, by the module
    const links = f.doc.head.querySelectorAll('link').filter((l) => l.getAttribute('id') === M.CSS_ID);
    assert.equal(links.length, 1);
    assert.equal(links[0].getAttribute('href'), '/static/kit/signon.css');
    assert.equal(links[0].getAttribute('rel'), 'stylesheet');
    // the ambient field sits behind the page, outside the root that login.js clears
    const field = f.doc.body.querySelector('.so-field');
    assert.ok(field);
    assert.equal(f.doc.body.childNodes[0], field, 'first in <body>, before the root');
    assert.equal(field.getAttribute('aria-hidden'), 'true');
    assert.equal(field.querySelectorAll('.so-mote').length, M.MOTES);
    assert.equal(field.querySelectorAll('.so-leaf').length, M.LEAVES);
    assert.equal(field.querySelectorAll('.so-glow').length, 2);
    assert.equal(field.querySelectorAll('.so-thin').length, M.MOTES / 2 + M.LEAVES / 2, 'a phone carries half');
    assert.equal(field.textContent, '', 'decoration only: no words');
    // the root is marked for the stylesheet
    assert.ok(f.root.classList.contains('so-on'));
    assert.ok(f.root.classList.contains('login-wrap'));
    assert.equal(f.root.getAttribute('data-so-state'), 'credentials');
    assert.equal(f.root.getAttribute('data-so-travel'), 'first');
    // the full original artwork, beside the form
    const layout = f.root.querySelector('.balm-logo-layout');
    const card = f.root.querySelector('.login-card');
    const fig = f.root.querySelector('.balm-logo-hero');
    assert.ok(layout.classList.contains('so-two'));
    assert.equal(layout.children[0], fig, 'before the card');
    assert.equal(layout.children[1], card);
    assert.ok(fig.classList.contains('so-hero') && fig.classList.contains('so-hero-m'));
    const img = fig.querySelector('img');
    assert.equal(img.getAttribute('src'), '/static/brand/brand-hero.png');
    assert.equal(img.getAttribute('width'), '1024'); assert.equal(img.getAttribute('height'), '1024');
    assert.match(img.getAttribute('alt'), /OPERATION \/ TREE OF LIFE \/ GENOMICS • EVIDENCE • BALM/);
    assert.equal(fig.querySelector('.balm-logo-caption').textContent, 'GENOMICS • EVIDENCE • BALM');
    assert.equal(soMarks(img).length, 0, 'the picture itself carries nothing of ours');
    // the ribbon: after the brand, before the heading
    const ribbon = card.querySelector('.so-steps');
    assert.equal(card.children[0], card.querySelector('.login-brand'));
    assert.equal(card.children[1], ribbon);
    assert.equal(card.children[2].tagName, 'H1');
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 1 of 2: Password');
    assert.equal(ribbon.getAttribute('data-so-n'), '2');
    const steps = ribbon.querySelectorAll('.so-step');
    assert.deepEqual(steps.map((s) => s.querySelector('.so-step-t').textContent), ['Password', 'Code']);
    assert.ok(steps[0].classList.contains('is-cur') && steps[1].classList.contains('is-next'));
    assert.equal(steps[0].getAttribute('aria-current'), 'step');
    assert.equal(steps[1].getAttribute('aria-current'), null);
    assert.deepEqual(steps.map((s) => s.querySelector('.so-bead').textContent), ['1', '2']);
    assert.equal(has(ribbon, 'so-settle') + has(ribbon, 'so-arrive'), 0, 'nothing has been finished yet');
    // one bounded stagger: consecutive slots, capped, rows with a control visible from frame one
    const rows = f.root.querySelectorAll('.so-rise');
    const slots = rows.map((r) => Number(r.getAttribute('data-so-i')));
    assert.deepEqual(slots, slots.map((_, i) => Math.min(i, M.SLOT_MAX)));
    assert.ok(rows.length >= 8 && Math.max(...slots) <= M.SLOT_MAX);
    for (const r of rows) {
      const control = r.tagName === 'BUTTON' || r.querySelector('input') || r.querySelector('button');
      assert.equal(r.classList.contains('so-live'), !!control, r.tagName);
    }
    assert.equal(f.root.querySelector('#who-slot').classList.contains('so-rise'), false, 'login.js rebuilds it on every keystroke');
    assert.equal(has(f.root, 'so-slide'), 0);
    // "Your records, your keys, your proof." keeps its words
    const line = card.querySelector('.login-alt');
    assert.equal(line.textContent, 'Your records, your keys, your proof.');
    assert.deepEqual(line.querySelectorAll('.so-ph').map((s) => s.textContent), ['Your records, ', 'your keys, ', 'your proof.']);
    // the form is exactly login.js's: same fields, same ids, same order, the cursor where it was put
    const form = card.querySelector('form');
    assert.equal(form.getAttribute('id'), 'f-cred');
    assert.equal(form.listeners.get('submit').length, 2, 'login.js handles the submit; ours only watches');
    const email = f.root.querySelector('#in-email'), pw = f.root.querySelector('#in-pw');
    assert.equal(email.parentNode.getAttribute('class'), 'field', 'the input was not moved or wrapped');
    assert.equal(pw.parentNode.getAttribute('class'), 'field');
    // the module never places the cursor: that is login.js's job (the stub's selector engine
    // does not resolve login.js's first-field query, so here nothing at all may be focused)
    const walk = (n, out = []) => { if (n.nodeType === 1) { out.push(n); for (const c of n.childNodes) walk(c, out); } return out; };
    assert.deepEqual(walk(f.doc.documentElement).filter((n) => n.focused === true), []);
    assert.equal(email.getAttribute('autocomplete'), 'username');
    assert.equal(pw.getAttribute('autocomplete'), 'current-password');
    assert.equal(f.root.querySelectorAll('input').length, 2);
    assert.equal(f.root.querySelectorAll('button').length, 1);
    assert.equal(f.root.querySelector('button').textContent, 'Continue');
    assert.equal(f.root.querySelectorAll('h1').length, 1);
    assert.equal(f.calls.length, 0, 'the module sends nothing');
  } finally { f.restore(); }
});

test('the tree grows once: the sheet waits for the picture, and is always taken away', async () => {
  const f = await mountLogin('veil', { capable: true });
  try {
    const fig = f.root.querySelector('.balm-logo-hero');
    const img = fig.querySelector('img');
    const veil = fig.querySelector('.so-veil');
    assert.ok(veil, 'covered while the picture loads');
    assert.equal(veil.getAttribute('aria-hidden'), 'true');
    assert.equal(fig.classList.contains('so-grow'), false, 'it does not start before the picture is there');
    img.dispatch('load');
    assert.equal(fig.classList.contains('so-grow'), true);
    veil.querySelector('i').dispatch('animationend');
    assert.equal(fig.querySelector('.so-veil'), null, 'removed when it has slid away');
    assert.equal(veil.parentNode, null);
    // a redraw of the same step (an error) never covers the picture again
    f.root.querySelector('#in-email').value = '';
    f.root.querySelector('#in-pw').value = '';
    await f.submit();
    const again = f.root.querySelector('.balm-logo-hero');
    assert.equal(again, fig, 'the same figure is kept, so the picture never reloads');
    assert.equal(again.querySelector('.so-veil'), null);
    assert.equal(again.classList.contains('so-grow'), false);
  } finally { f.restore(); }
});

test('the sheet never outlives its welcome: a failed picture, a slow picture and a change of step all remove it', async () => {
  // dressed by an instance of our own so the timer can be held
  const f = await mountLogin('veil-guards');
  try {
    for (const how of ['error', 'give-up', 'step', 'destroy']) {
      const timers = fakeTimers();
      const so = M.createSignon({ document: f.doc, window: f.win, strict: true, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout });
      so.present(f.root, { state: 'credentials' });
      const fig = f.root.querySelector('.balm-logo-hero');
      assert.ok(fig.querySelector('.so-veil'), how);
      assert.deepEqual(timers.delays(), [M.VEIL_GIVE_UP_MS], 'one backstop timer');
      if (how === 'error') fig.querySelector('img').dispatch('error');
      if (how === 'give-up') timers.runAll();
      if (how === 'step') so.present(f.root, { state: 'totp' });
      if (how === 'destroy') so.destroy();
      assert.equal(fig.querySelector('.so-veil'), null, how);
      if (how !== 'error') assert.equal(timers.size, 0, `${how}: no timer left behind`);
      // a late "load" after the sheet has gone starts nothing
      fig.querySelector('img').dispatch('load');
      assert.equal(fig.classList.contains('so-grow'), false, how);
      so.destroy();
      for (const n of [fig, f.root.querySelector('.so-steps')]) if (n && n.parentNode) n.parentNode.removeChild(n);
      f.root.querySelector('.balm-logo-layout').classList.remove('so-two');
    }
  } finally { f.restore(); }
});

/* ---------------------------------------------------------------- no interference */

test('the whole sign-in flow with motion on: same requests, same messages, same fields, same cursor', async () => {
  const f = await mountLogin('flow', { capable: true, search: '?next=%2Fapp%2Fvisit' });
  try {
    // an empty form: said on the page, nothing sent; the redraw adds no entrance, the error is marked
    f.root.querySelector('#in-email').value = '';
    f.root.querySelector('#in-pw').value = '';
    await f.submit();
    assert.equal(f.calls.length, 0);
    assert.match(f.root.querySelector('.form-error').textContent, /Type your email address and your password/);
    assert.ok(f.root.querySelector('.form-error').classList.contains('so-error'));
    assert.equal(f.root.getAttribute('data-so-travel'), 'same');
    assert.equal(has(f.root, 'so-rise') + has(f.root, 'so-slide') + has(f.root, 'so-ph') + has(f.root, 'so-veil'), 0, 'a redraw does not replay the entrance');
    assert.ok(f.root.querySelector('.so-steps'), 'the ribbon stays, so nothing shifts');
    assert.equal(f.root.querySelector('.login-alt').textContent, 'Your records, your keys, your proof.');
    assert.equal(f.root.querySelectorAll('.balm-logo-hero').length, 1);
    // a wrong password: plain words
    f.type('#in-email', SYN.email);
    assert.match(f.root.querySelector('#who-slot').textContent, /Signing in as pat@example\.test/);
    f.root.querySelector('#in-pw').value = 'wrong-password-1';
    f.replies.push(refused(401, 'auth_required', 'invalid email or password'));
    await f.submit();
    assert.match(f.root.querySelector('.form-error').textContent, /do not match/);
    assert.equal(f.root.textContent.includes('invalid email or password'), false);
    // the right password: the code step slides in from the side the flow is moving, step 1 settles
    f.root.querySelector('#in-email').value = SYN.email;
    f.root.querySelector('#in-pw').value = SYN.password;
    f.replies.push(ok({ step: 'totp', challenge: 'ch-1' }));
    await f.submit();
    assert.equal(f.root.getAttribute('data-so-state'), 'totp');
    assert.equal(f.root.getAttribute('data-so-travel'), 'forward');
    let code = f.root.querySelector('#in-code');
    assert.equal(code.getAttribute('inputmode'), 'numeric');
    assert.equal(code.getAttribute('autocomplete'), 'one-time-code');
    assert.ok(has(f.root, 'so-slide') >= 4);
    assert.equal(has(f.root, 'so-rise'), 0);
    let steps = f.root.querySelectorAll('.so-step');
    assert.ok(steps[0].classList.contains('is-done') && steps[0].classList.contains('so-settle'), 'the finished step settles');
    assert.ok(steps[0].querySelector('.so-check'), 'into a tick');
    assert.equal(steps[0].querySelector('.so-check').namespaceURI, 'http://www.w3.org/2000/svg');
    assert.ok(steps[1].classList.contains('is-cur') && steps[1].classList.contains('so-arrive'));
    assert.equal(f.root.querySelector('.so-steps').getAttribute('aria-label'), 'Step 2 of 2: Code');
    assert.equal(f.root.querySelectorAll('.balm-logo-hero').length, 1, 'the artwork is carried over');
    // switching to a recovery code is a redraw of the same step: nothing slides again
    await f.click(f.root.querySelector('.login-switch'));
    assert.equal(f.root.getAttribute('data-so-travel'), 'same');
    assert.equal(has(f.root, 'so-slide') + has(f.root, 'so-settle') + has(f.root, 'so-arrive'), 0);
    assert.equal(f.root.querySelector('#in-code').getAttribute('inputmode'), 'text');
    assert.match(f.root.querySelector('#code-help').textContent, /recovery codes you saved/);
    // a wrong code: same step, the reason, the cursor back in the field, the same challenge next time
    f.root.querySelector('#in-code').value = 'abcd2345-efgh6789';
    f.replies.push(refused(401, 'code_rejected', 'invalid code'));
    await f.submit();
    assert.deepEqual(f.calls.at(-1), { url: '/api/auth/totp', body: { challenge: 'ch-1', code: 'abcd2345-efgh6789' } });
    code = f.root.querySelector('#in-code');
    assert.equal(code.focused, true);
    assert.match(f.root.querySelector('.form-error').textContent, /was not accepted\. Type the newest code from your app, or a recovery code, and try again/);
    assert.ok(f.root.querySelector('.form-error').classList.contains('so-error'));
    assert.equal(f.root.textContent.includes('invalid code'), false);
    // the challenge has run out: back to the password step, from the other side
    f.root.querySelector('#in-code').value = 'abcd2345-efgh6789';
    f.replies.push(refused(401, 'auth_required', 'invalid or expired challenge'));
    await f.submit();
    assert.equal(f.root.getAttribute('data-so-state'), 'credentials');
    assert.equal(f.root.getAttribute('data-so-travel'), 'back');
    assert.ok(f.root.querySelector('#in-pw'));
    assert.equal(f.root.querySelector('#in-email').getAttribute('value'), SYN.email);
    assert.match(f.root.querySelector('.form-error').textContent, /took too long, so sign-in was stopped\. Sign in again with your password/);
    assert.equal(f.root.textContent.includes('challenge'), false);
    steps = f.root.querySelectorAll('.so-step');
    assert.ok(steps[0].classList.contains('is-cur') && steps[1].classList.contains('is-next'));
    assert.equal(has(f.root, 'so-settle'), 0, 'going back settles nothing');
    assert.equal(f.root.querySelector('.login-alt').querySelectorAll('.so-ph').length, 0, 'the tagline is only inked on the first draw');
    // sign in again; "123 456" loses its space; success goes where login.js says
    f.root.querySelector('#in-email').value = SYN.email;
    f.root.querySelector('#in-pw').value = SYN.password;
    f.replies.push(ok({ step: 'totp', challenge: 'ch-2' }));
    await f.submit();
    f.root.querySelector('#in-code').value = ' 123 456 ';
    f.replies.push(ok({ user: { id: 'u1' }, onboarding_state: 'done' }));
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { challenge: 'ch-2', code: '123456' });
    assert.deepEqual(f.assigns, ['/app/visit'], 'one navigation, at once, to the page login.js chose');
    assert.equal(f.root.querySelector('h1').textContent, 'Signed in');
    assert.equal(f.root.querySelector('.so-steps').getAttribute('aria-label'), 'All 2 steps done');
    assert.equal(f.root.querySelectorAll('.so-step.is-done').length, 2);
    assert.ok(f.root.querySelector('.so-go'), 'the way on is shown while the next page loads');
    assert.equal(f.root.querySelector('.so-go').getAttribute('aria-hidden'), 'true');
    // every request, in order: nothing added, nothing dropped
    assert.deepEqual(f.calls.map((c) => c.url), ['/api/auth/login', '/api/auth/login', '/api/auth/totp', '/api/auth/totp', '/api/auth/login', '/api/auth/totp']);
    assert.equal(/locked|429/.test(f.root.textContent), false);
  } finally { f.restore(); }
});

test('while the server checks, the card says so; the button is never disabled', async () => {
  const f = await mountLogin('busy', { capable: true });
  try {
    f.root.querySelector('#in-email').value = SYN.email;
    f.root.querySelector('#in-pw').value = SYN.password;
    const card = f.root.querySelector('.login-card');
    const button = card.querySelector('button');
    let release;
    const originalFetch = globalThis.fetch;
    globalThis.fetch = () => new Promise((resolve) => { release = () => resolve({ ok: true, status: 200, json: async () => ({ ok: true, data: { step: 'totp', challenge: 'c' } }) }); });
    const form = card.querySelector('form');
    const pending = form.listeners.get('submit').map((fn) => fn.call(form, { preventDefault() {} }));
    assert.ok(card.classList.contains('so-busy'), 'marked as soon as the request is on its way');
    assert.equal(button.hasAttribute('disabled'), false);
    assert.equal(button.getAttribute('type'), 'submit');
    release();
    await Promise.all(pending);
    await new Promise((resolve) => setImmediate(resolve));
    globalThis.fetch = originalFetch;
    assert.ok(f.root.querySelector('#in-code'), 'the answer draws the next step');
    assert.equal(has(f.root, 'so-busy'), 0, 'the mark went with the old card');
  } finally { f.restore(); }
});

/* ---------------------------------------------------------------- set-up screens and secrets */

test('invite, authenticator, recovery codes: steps settle, rules reward, and nothing that holds a secret is touched', async () => {
  const f = await mountLogin('setup', { capable: true, path: `/invite/${SYN.token}` });
  try {
    // invite: login.js's own artwork is dressed, not replaced
    assert.equal(f.root.getAttribute('data-so-state'), 'invite');
    assert.equal(f.root.querySelectorAll('.balm-logo-hero').length, 1);
    const fig = f.root.querySelector('.balm-logo-hero');
    assert.ok(fig.classList.contains('so-hero') && fig.classList.contains('so-hero-m'));
    assert.equal(f.root.querySelector('.balm-logo-layout').classList.contains('so-two'), false, 'login.js already gave this screen two columns');
    assert.ok(fig.querySelector('.so-veil'));
    let ribbon = f.root.querySelector('.so-steps');
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 1 of 3: Password');
    assert.equal(ribbon.getAttribute('data-so-n'), '3');
    assert.deepEqual(ribbon.querySelectorAll('.so-step-t').map((n) => n.textContent), ['Password', 'Authenticator', 'Recovery codes']);
    assert.equal(f.root.querySelector('button').textContent, 'Create account', 'still the first button on the page');
    assert.match(f.root.querySelector('.who').textContent, /This invite is for pat@example\.test/);
    // password rules: a rule pops at the moment it is met, and only then
    const rule = (id) => f.root.querySelector('#pw-rules').children.find((li) => li.getAttribute('data-rule') === id);
    const button = f.root.querySelector('.btn-primary');
    f.type('#in-pw', 'short1');
    assert.deepEqual(['len', 'mixed', 'common'].map((id) => rule(id).classList.contains('ok')), [false, true, true]);
    assert.deepEqual(['len', 'mixed', 'common'].map((id) => rule(id).classList.contains('so-pop')), [false, true, true]);
    assert.equal(button.classList.contains('so-ready'), false);
    f.type('#in-pw', 'short12');
    assert.deepEqual(['len', 'mixed', 'common'].map((id) => rule(id).classList.contains('so-pop')), [false, false, false], 'already met: no second pop on the next keystroke');
    f.type('#in-pw', 'synthetic-garden-2026');
    assert.equal(rule('len').classList.contains('so-pop'), true);
    assert.equal(button.classList.contains('so-ready'), true, 'every rule met: the button takes its pass of light');
    f.type('#in-pw', 'synthetic-garden-20267');
    assert.equal(button.classList.contains('so-ready'), true);
    assert.equal(has(f.root.querySelector('#pw-rules'), 'so-pop'), 0);
    f.type('#in-pw', 'short1');
    assert.equal(button.classList.contains('so-ready'), false, 'a rule lost: the mark goes');
    assert.equal(f.root.querySelector('#in-pw').value, 'short1', 'the field is never written to');
    // create the account -> authenticator set-up
    f.root.querySelector('#in-name').value = 'Pat Example';
    f.root.querySelector('#in-pw').value = 'synthetic-garden-2026';
    f.replies.push(ok({ step: 'enroll', challenge: 'ch-e', qr_svg: '', secret: SYN.secret }));
    await f.submit();
    assert.deepEqual(f.calls.at(-1), { url: '/api/auth/invite/accept', body: { token: SYN.token, password: 'synthetic-garden-2026', display_name: 'Pat Example' } });
    assert.equal(f.root.getAttribute('data-so-state'), 'enroll');
    assert.equal(f.root.getAttribute('data-so-travel'), 'forward');
    const enrollFig = f.root.querySelector('.balm-logo-hero');
    assert.ok(enrollFig.classList.contains('so-hero-s'), 'a phone keeps the picture small where there is work to do');
    assert.equal(enrollFig.querySelector('.so-veil'), null, 'the tree grows once per page view');
    ribbon = f.root.querySelector('.so-steps');
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 2 of 3: Authenticator');
    assert.ok(ribbon.querySelectorAll('.so-step')[0].classList.contains('so-settle'));
    // the secret: the QR box and the key row carry nothing of ours, inside or out
    const qr = f.root.querySelector('.qr-box');
    const key = f.root.querySelector('#in-secret');
    assert.equal(key.textContent, SYN.secret);
    const keyRow = key.closest('.field');
    assert.deepEqual(soMarks(qr), []);
    assert.deepEqual(soMarks(keyRow), []);
    assert.ok(has(f.root, 'so-slide') >= 4, 'the rows around the secret still arrive');
    for (const n of f.root.querySelectorAll('.so-slide')) {
      assert.equal(n.contains(qr) || n.contains(key), false, 'no moving row contains the secret');
    }
    assert.equal(f.root.querySelector('.login-card').classList.contains('so-slide'), false, 'the card itself never moves');
    // a wrong code keeps the key on the screen, still undressed
    f.root.querySelector('#in-code').value = '111111';
    f.replies.push(refused(401, 'code_rejected', 'invalid code'));
    await f.submit();
    assert.equal(f.root.querySelector('#in-secret').textContent, SYN.secret);
    assert.deepEqual(soMarks(f.root.querySelector('#in-secret').closest('.field')), []);
    assert.deepEqual(soMarks(f.root.querySelector('.qr-box')), []);
    assert.equal(f.root.querySelector('#in-code').focused, true);
    assert.ok(f.root.querySelector('.form-error').classList.contains('so-error'));
    // the right code -> recovery codes, shown once, never dressed
    f.root.querySelector('#in-code').value = '222222';
    f.replies.push(ok({ user: { id: 'u1' }, recovery_codes: [...SYN.codes], onboarding_state: 'art' }));
    await f.submit();
    assert.equal(f.root.querySelector('h1').textContent, 'Recovery codes');
    assert.equal(f.root.getAttribute('data-so-travel'), 'forward');
    const codes = f.root.querySelector('.rcodes');
    assert.deepEqual(codes.children.map((c) => c.textContent), [...SYN.codes]);
    assert.deepEqual(soMarks(codes), []);
    for (const n of f.root.querySelectorAll('.so-slide')) assert.equal(n.contains(codes), false);
    ribbon = f.root.querySelector('.so-steps');
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 3 of 3: Recovery codes');
    assert.equal(ribbon.querySelectorAll('.so-step.is-done').length, 2);
    assert.ok(ribbon.querySelectorAll('.so-step')[1].classList.contains('so-settle'), 'the authenticator step settles');
    assert.equal(ribbon.querySelectorAll('.so-step')[0].classList.contains('so-settle'), false, 'the password step settled a screen ago');
    // "I saved my codes" -> signed in, on to onboarding
    const saved = f.root.querySelectorAll('button').find((b) => b.textContent === 'I saved my codes');
    await f.click(saved);
    assert.deepEqual(f.assigns, ['/onboard']);
    assert.equal(f.root.querySelector('.so-steps').getAttribute('aria-label'), 'All 3 steps done');
    assert.equal(f.root.querySelectorAll('.so-step.is-done').length, 3);
  } finally { f.restore(); }
});

test('holdsSecret names exactly the three secrets and whatever contains them', async () => {
  const f = await mountLogin('secrets');
  try {
    const doc = f.doc;
    const mk = (cls, id) => { const n = doc.createElement('div'); if (cls) n.setAttribute('class', cls); if (id) n.setAttribute('id', id); return n; };
    assert.equal(M.holdsSecret(mk('qr-box')), true);
    assert.equal(M.holdsSecret(mk('rcodes')), true);
    assert.equal(M.holdsSecret(mk(null, 'in-secret')), true);
    for (const inner of [mk('qr-box'), mk('rcodes'), mk(null, 'in-secret')]) {
      const outer = mk('field'); const mid = mk('cluster'); mid.appendChild(inner); outer.appendChild(mid);
      assert.equal(M.holdsSecret(outer), true);
    }
    assert.equal(M.holdsSecret(mk('field')), false);
    assert.equal(M.holdsSecret(mk('login-brand')), false);
    assert.equal(M.holdsSecret(null), false);
    // stagger() leaves them out and keeps counting the rest
    const card = mk('login-card');
    const a = mk('login-brand'), s = mk('rcodes'), b = mk('cluster');
    card.append(a, s, b);
    assert.equal(M.stagger(card, 'so-rise'), 2);
    assert.deepEqual([a, s, b].map((n) => n.getAttribute('data-so-i')), ['0', null, '1']);
    assert.deepEqual(soMarks(s), []);
  } finally { f.restore(); }
});

/* ---------------------------------------------------------------- reduced motion */

for (const [name, opts, mark] of [['the OS setting', { reduce: true }, false], ['<html data-motion="reduce">', {}, true]]) {
  test(`reduced motion (${name}): a still, complete page — ribbon and artwork, no motion mark, no sheet, no timer`, async () => {
    const f = await mountLogin(`reduced-${mark ? 'attr' : 'os'}`, { path: `/invite/${SYN.token}`, ...opts });
    try {
      if (mark) f.doc.documentElement.setAttribute('data-motion', 'reduce');
      const timers = fakeTimers();
      const so = M.createSignon({ document: f.doc, window: f.win, strict: true, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout });
      const still = () => { for (const cls of MOTION) assert.equal(has(f.doc.documentElement, cls), 0, cls); assert.equal(timers.size, 0, 'no timer'); };
      so.present(f.root, { state: 'invite' });
      assert.ok(f.root.querySelector('.so-steps'), 'the ribbon is part of the complete page');
      assert.ok(f.root.querySelector('.so-hero'));
      assert.ok(f.doc.body.querySelector('.so-field'), 'the field is there; the stylesheet hides what would move');
      assert.equal(f.root.getAttribute('data-so-travel'), 'first');
      still();
      // rules met: no pop, no pass of light
      f.type('#in-pw', 'synthetic-garden-2026');
      still();
      // an error and a change of step: still nothing moves, and the ribbon is simply up to date
      const err = f.doc.createElement('div'); err.setAttribute('class', 'form-error');
      f.root.querySelector('form').appendChild(err);
      so.present(f.root, { state: 'invite' });
      still();
      for (const n of f.root.querySelectorAll('.so-steps')) n.parentNode.removeChild(n);
      so.present(f.root, { state: 'enroll' });
      still();
      assert.equal(f.root.querySelector('.so-steps').getAttribute('aria-label'), 'Step 2 of 3: Authenticator');
      assert.equal(f.root.querySelectorAll('.so-step.is-done').length, 1);
      so.destroy();
    } finally { f.restore(); }
  });
}

test('a live change to reduced motion stops new motion at the next draw', async () => {
  const f = await mountLogin('reduced-live');
  try {
    const so = M.createSignon({ document: f.doc, window: f.win, strict: true });
    so.present(f.root, { state: 'credentials' });
    assert.ok(has(f.root, 'so-rise') > 0);
    f.flags.reduce = true;
    for (const n of f.root.querySelectorAll('.so-steps')) n.parentNode.removeChild(n);
    const err = f.doc.createElement('div'); err.setAttribute('class', 'form-error');
    f.root.querySelector('form').appendChild(err);
    so.present(f.root, { state: 'totp' });
    assert.equal(has(f.root, 'so-slide') + has(f.root, 'so-settle') + has(f.root, 'so-arrive') + has(f.root, 'so-error'), 0);
    assert.equal(f.root.querySelector('.so-veil'), null, 'the sheet is dropped at once');
    so.destroy();
  } finally { f.restore(); }
});

/* ---------------------------------------------------------------- the stylesheet arrives late */

test('stylesheet not applied at the first draw: the page stays as it was, and nothing that takes room is added later', async () => {
  const f = await mountLogin('late-css', { css: false });
  try {
    const so = M.createSignon({ document: f.doc, window: f.win, strict: true });
    const shape = () => f.root.querySelector('.login-card').children.filter((c) => !c.classList.contains('so-steps')).map((c) => c.tagName + (c.getAttribute('class') || ''));
    const before = shape();
    so.present(f.root, { state: 'credentials' });
    assert.equal(so.mode, 'plain');
    assert.ok(f.root.classList.contains('so-on'), 'the stage rules shift nothing, so they may apply whenever they arrive');
    assert.ok(f.doc.body.querySelector('.so-field'));
    assert.equal(f.root.querySelector('.so-steps'), null);
    assert.equal(f.root.querySelector('.balm-logo-hero'), null);
    assert.equal(has(f.root, 'so-rise') + has(f.root, 'so-ph') + has(f.root, 'so-veil'), 0);
    assert.deepEqual(shape(), before);
    // the stylesheet lands; a redraw of the SAME step gets the ribbon (pinned in the corner, it
    // takes no room) and nothing else: no artwork beside the form, no entrance replayed
    f.flags.css = true;
    so.present(f.root, { state: 'credentials' });
    assert.equal(so.mode, 'plain');
    assert.ok(f.root.querySelector('.so-steps'));
    assert.equal(has(f.root, 'so-settle') + has(f.root, 'so-arrive'), 0);
    assert.equal(f.root.querySelector('.balm-logo-hero'), null);
    assert.equal(has(f.root, 'so-rise') + has(f.root, 'so-slide') + has(f.root, 'so-ph') + has(f.root, 'so-veil'), 0);
    assert.deepEqual(shape(), before, 'the rows of the card are exactly what login.js drew');
    // the stylesheet's own "loaded" report arrives after that redraw: still one ribbon
    f.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID).dispatch('load');
    assert.equal(f.root.querySelectorAll('.so-steps').length, 1);
    assert.equal(has(f.root, 'so-rise'), 0);
    // a NEW step is a new card: it is dressed, but the sign-in screens keep one column for this page view
    for (const n of f.root.querySelectorAll('.so-steps')) n.parentNode.removeChild(n);
    so.present(f.root, { state: 'totp' });
    assert.equal(so.mode, 'full');
    assert.ok(f.root.querySelector('.so-steps'));
    assert.ok(has(f.root, 'so-slide') > 0);
    assert.equal(f.root.querySelector('.balm-logo-hero'), null, 'no artwork appears beside a form that began alone');
    assert.equal(f.root.querySelector('.balm-logo-layout').classList.contains('so-two'), false);
    so.destroy();
  } finally { f.restore(); }
});

test('the moment a late stylesheet lands: the ribbon takes its corner; no row moves, no entrance plays', async () => {
  const f = await mountLogin('late-landing', { css: false });
  try {
    const so = M.createSignon({ document: f.doc, window: f.win, strict: true });
    so.present(f.root, { state: 'credentials' });
    const link = f.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID);
    assert.equal(link.listeners.get('load').length, 1, 'one waiter');
    so.present(f.root, { state: 'credentials' }); // an error redraw meanwhile
    assert.equal(link.listeners.get('load').length, 1, 'still one');
    const rows = f.root.querySelector('.login-card').children.slice();
    f.flags.css = true;
    link.dispatch('load');
    assert.equal(link.listeners.get('load').length, 0);
    const ribbon = f.root.querySelector('.so-steps');
    assert.ok(ribbon, 'added to the card that is on screen');
    assert.ok(ribbon.classList.contains('so-rise'), 'it fades in');
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 1 of 2: Password');
    assert.deepEqual(f.root.querySelector('.login-card').children.filter((c) => c !== ribbon), rows, 'every row login.js drew is where it was');
    for (const r of rows) assert.deepEqual(soMarks(r), [], 'and none was staggered: the form is already in use');
    assert.equal(f.root.querySelector('.balm-logo-hero'), null);
    assert.equal(so.mode, 'plain');
    link.dispatch('load'); // a second report changes nothing
    assert.equal(f.root.querySelectorAll('.so-steps').length, 1);
    so.destroy();

    // while the page must stay still the ribbon simply appears
    const g = await mountLogin('late-landing-still', { css: false, reduce: true });
    const quiet = M.createSignon({ document: g.doc, window: g.win, strict: true });
    quiet.present(g.root, { state: 'credentials' });
    g.flags.css = true;
    g.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID).dispatch('load');
    assert.ok(g.root.querySelector('.so-steps'));
    for (const cls of MOTION) assert.equal(has(g.doc.documentElement, cls), 0, cls);
    quiet.destroy();
    g.restore();

    // destroy takes the waiter away
    const h = await mountLogin('late-landing-destroy', { css: false });
    const gone = M.createSignon({ document: h.doc, window: h.win, strict: true });
    gone.present(h.root, { state: 'credentials' });
    const hl = h.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID);
    gone.destroy();
    assert.equal(hl.listeners.get('load').length, 0);
    h.flags.css = true;
    hl.dispatch('load');
    assert.equal(h.root.querySelector('.so-steps'), null);
    h.restore();
  } finally { f.restore(); }
});

test('a late stylesheet on the invite screen: the tree still grows if its picture has not arrived, and is never re-covered if it has', async () => {
  for (const arrived of [false, true]) {
    const f = await mountLogin(`late-invite-${arrived}`, { css: false, path: `/invite/${SYN.token}` });
    try {
      const timers = fakeTimers();
      const so = M.createSignon({ document: f.doc, window: f.win, strict: true, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout });
      so.present(f.root, { state: 'invite' });
      const fig = f.root.querySelector('.balm-logo-hero');
      const img = fig.querySelector('img');
      assert.deepEqual(soMarks(fig), [], 'untouched while the stylesheet is away');
      if (arrived) img.complete = true;
      f.flags.css = true;
      f.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID).dispatch('load');
      assert.ok(fig.classList.contains('so-hero'), 'the hairlines (no size change)');
      assert.equal(fig.classList.contains('so-hero-m') || fig.classList.contains('so-hero-s'), false, 'never resized late');
      assert.equal(!!fig.querySelector('.so-veil'), !arrived, arrived ? 'a picture already on screen is not covered again' : 'the sheet waits for the picture');
      if (!arrived) {
        img.dispatch('load');
        assert.ok(fig.classList.contains('so-grow'));
        fig.querySelector('.so-veil').querySelector('i').dispatch('animationend');
        assert.equal(fig.querySelector('.so-veil'), null);
      }
      assert.ok(f.root.querySelector('.so-steps'));
      assert.equal(f.root.querySelector('.so-steps').getAttribute('aria-label'), 'Step 1 of 3: Password');
      so.destroy();
      assert.equal(timers.size, 0);
    } finally { f.restore(); }
  }
});

/* ---------------------------------------------------------------- pause and clean-up */

test('a hidden tab pauses everything; destroy removes the field, the listener and the mark', async () => {
  const f = await mountLogin('lifecycle');
  try {
    const html = f.doc.documentElement;
    const so = M.createSignon({ document: f.doc, window: f.win, strict: true });
    so.present(f.root, { state: 'credentials' });
    assert.equal(f.listening('visibilitychange'), 1);
    assert.equal(html.hasAttribute('data-so-paused'), false);
    f.doc.hidden = true; f.doc.visibilityState = 'hidden';
    f.fire('visibilitychange');
    assert.equal(html.hasAttribute('data-so-paused'), true);
    f.doc.hidden = false; f.doc.visibilityState = 'visible';
    f.fire('visibilitychange');
    assert.equal(html.hasAttribute('data-so-paused'), false);
    // drawing again adds no second field and no second listener
    so.present(f.root, { state: 'credentials' });
    so.present(f.root, { state: 'totp' });
    assert.equal(f.doc.body.querySelectorAll('.so-field').length, 1);
    assert.equal(f.listening('visibilitychange'), 1);
    assert.equal(f.doc.head.querySelectorAll('link').filter((l) => l.getAttribute('id') === M.CSS_ID).length, 1);
    // a page that opens in a hidden tab starts paused
    f.doc.hidden = true;
    f.fire('visibilitychange');
    so.destroy();
    assert.equal(f.doc.body.querySelector('.so-field'), null);
    assert.equal(f.listening('visibilitychange'), 0);
    assert.equal(html.hasAttribute('data-so-paused'), false);
    assert.equal(so.mode, null);
    so.destroy(); // twice is fine
    // and it can start again
    so.present(f.root, { state: 'credentials' });
    assert.equal(f.doc.body.querySelectorAll('.so-field').length, 1);
    assert.equal(html.hasAttribute('data-so-paused'), true, 'still hidden: starts paused');
    so.destroy();
  } finally { f.restore(); }
});

test('the module never throws into sign-in', async () => {
  const f = await mountLogin('never-throws');
  try {
    const so = M.createSignon({ document: f.doc, window: f.win }); // as the page uses it: not strict
    assert.doesNotThrow(() => so.present(null, { state: 'credentials' }));
    assert.doesNotThrow(() => so.present(f.root, null));
    assert.doesNotThrow(() => so.present(f.root, {}));
    assert.doesNotThrow(() => so.present(f.doc.createElement('div'), { state: 'credentials' }), 'a root with no card');
    // a document that refuses our field: the fault stays inside
    const broken = browser();
    broken.doc.body.insertBefore = () => { throw new Error('refused'); };
    const root = broken.doc.createElement('div');
    broken.doc.body.appendChild(root);
    const quiet = M.createSignon({ document: broken.doc, window: broken.win });
    assert.doesNotThrow(() => quiet.present(root, { state: 'credentials' }));
    assert.doesNotThrow(() => quiet.prepare(root));
    assert.doesNotThrow(() => quiet.destroy());
    assert.throws(() => M.createSignon({ document: broken.doc, window: broken.win, strict: true }).present(root, { state: 'credentials' }), /refused/, 'tests can ask to see it');
    so.destroy();
  } finally { f.restore(); }
});
