/* Login state machine + live password rules. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
globalThis.window = { location: { pathname: '/login', assign() {} } };
const { loginMachine, initialState, passwordRules, passwordOk, loginMessage, codeAttemptSpent, landingPath, CODE_PAUSED } = await import('../../../static/shell/login.js');

test('initial state is credentials (or invite on the invite page)', () => {
  assert.equal(initialState('login').state, 'credentials');
  assert.equal(initialState('invite').state, 'invite');
});

test('credentials + password -> totp challenge', () => {
  const s = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'ch-1' } });
  assert.equal(s.state, 'totp');
  assert.equal(s.challenge, 'ch-1');
  assert.equal(s.error, null);
});

test('first login -> enroll step carries challenge, QR and secret', () => {
  const s = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'enroll', challenge: 'ch-e', qr_svg: '<svg/>', secret: 'JBSWY3DP' } });
  assert.equal(s.state, 'enroll');
  assert.equal(s.challenge, 'ch-e');
  assert.equal(s.qrSvg, '<svg/>');
  assert.equal(s.secret, 'JBSWY3DP');
});

test('invite accept -> enroll step', () => {
  const s = loginMachine(initialState('invite'), { tag: 'INVITE_OK', data: { challenge: 'ch-2', qr_svg: '<svg/>', secret: 'KEY' } });
  assert.equal(s.state, 'enroll');
  assert.equal(s.challenge, 'ch-2');
});

test('bad code -> stays in totp with the error shown', () => {
  let s = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c' } });
  s = loginMachine(s, { tag: 'SUBMIT_FAIL', message: 'That code did not match.' });
  assert.equal(s.state, 'totp');
  assert.equal(s.challenge, 'c');
  assert.equal(s.error, 'That code did not match.');
});

test('code OK without recovery codes -> done', () => {
  const s = loginMachine({ state: 'totp', challenge: 'c' }, { tag: 'SUBMIT_CODE_OK', data: { user: { id: 'u1' } } });
  assert.equal(s.state, 'done');
});

test('enrollment confirm returns recovery codes -> shown-once step, then continue -> done', () => {
  let s = { state: 'enroll', challenge: 'c' };
  s = loginMachine(s, { tag: 'SUBMIT_CODE_OK', data: { recovery_codes: ['A-1', 'B-2'] } });
  assert.equal(s.state, 'recovery');
  assert.deepEqual(s.recoveryCodes, ['A-1', 'B-2']);
  s = loginMachine(s, { tag: 'CONTINUE' });
  assert.equal(s.state, 'done');
});

test('SUBMIT_FAIL keeps the current state and never loses the challenge', () => {
  let s = { state: 'enroll', challenge: 'ch-9' };
  s = loginMachine(s, { tag: 'SUBMIT_FAIL' });
  assert.equal(s.state, 'enroll');
  assert.equal(s.challenge, 'ch-9');
  assert.ok(s.error.length > 0);
});

test('unknown events and null state are no-ops', () => {
  assert.equal(loginMachine(null, { tag: 'X' }), null);
  const s = { state: 'totp' };
  assert.equal(loginMachine(s, { tag: 'NOPE' }), s);
});

test('password rules: length, letters+numbers, common list (live feedback)', () => {
  assert.deepEqual(passwordRules('').map((r) => r.ok), [false, false, false]);
  assert.deepEqual(passwordRules('short1').map((r) => r.ok), [false, true, true]);
  assert.deepEqual(passwordRules('longenoughbutallletters').map((r) => r.ok), [true, false, true]);
  assert.deepEqual(passwordRules('password1212').map((r) => r.ok), [true, true, false]);
  assert.deepEqual(passwordRules('correcthorse').map((r) => r.ok), [true, false, false]);
  assert.deepEqual(passwordRules('synthetic-records-2026').map((r) => r.ok), [true, true, true]);
  assert.equal(passwordOk('synthetic-records-2026'), true);
  assert.equal(passwordOk('password1212'), false);
});

test('real signup DOM mounts canonical hero and a correctly namespaced visible compact emblem', async () => {
  const doc = installDom();
  const root = doc.createElement('div'); root.setAttribute('id', 'login-root'); doc.body.appendChild(root);
  globalThis.window = { location: { pathname: '/invite/synthetic-brand-fixture', assign() {} } };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (path) => path === '/static/kit/icons.svg' ? { ok: false }
    : { ok: true, json: async () => ({ ok: true, data: { email: 'synthetic-brand@fixture.test' } }) };
  try {
    await import('../../../static/shell/login.js?brand-dom=signup');
    await new Promise((resolve) => setImmediate(resolve));
    const hero = root.querySelector('.balm-logo-hero img');
    assert.ok(hero, 'full original hero is visible on invite');
    assert.equal(hero.getAttribute('src'), '/static/brand/brand-hero.png');
    assert.equal(hero.getAttribute('width'), '1024'); assert.equal(hero.getAttribute('height'), '1024');
    assert.equal(root.querySelector('.balm-logo-caption')?.textContent, 'GENOMICS • EVIDENCE • BALM', 'small original tagline is also readable outside the raster');
    const image = root.querySelector('.login-brand image');
    assert.ok(image, 'compact mark is actually in the login DOM');
    assert.equal(image.namespaceURI, 'http://www.w3.org/2000/svg', 'HTML image inside SVG is INVISIBLE in real Chrome');
    assert.equal(image.getAttribute('href'), '/static/kit/mark.svg');
    assert.match(root.querySelector('.who').textContent, /This invite is for synthetic-brand@fixture.test/);
    assert.equal(root.querySelector('button').textContent, 'Create account');
  } finally { globalThis.fetch = originalFetch; }
});

/* ---------------- QA pass (2026-11-09): plain messages, recovery codes, deep link ---------------- */

const E = (status, code, message) => ({ status, code, message });

test('sign-in messages are plain words; the server\'s own text never shows', () => {
  const raw = ['invalid email or password', 'invalid or expired challenge', 'invalid code', 'account locked; try again in 15 minutes',
    'too many attempts from this address', 'email and password required', 'confirm enrollment with a TOTP code first',
    'invalid, expired, or already-used invite', 'password is too common', 'network error', 'request rejected'];
  const cases = [
    [E(401, 'auth_required', raw[0]), 'credentials', /email and password do not match/],
    [E(400, 'bad_request', raw[5]), 'credentials', /Type your email address and your password/],
    [E(429, 'rate_limited', raw[3]), 'credentials', /locked for 15 minutes/],
    [E(429, 'rate_limited', raw[4]), 'credentials', /from this network/],
    // a wrong code can be typed again on the same screen (the server keeps the challenge)
    [E(401, 'code_rejected', raw[2]), 'code', /^That code was not accepted\. Type the newest code from your app, or a recovery code, and try again\.$/],
    [E(401, 'code_rejected', raw[2]), 'enroll', /^That code did not match\. Type the newest code your app shows and try again\.$/],
    [E(400, 'bad_request', raw[6]), 'enroll', /not a recovery code\. Type that code and try again\.$/],
    // the challenge is gone, or any other 401: start again at the password step
    [E(401, 'auth_required', raw[1]), 'code', /took too long, so sign-in was stopped\. Sign in again with your password/],
    [E(401, 'auth_required', raw[1]), 'enroll', /took too long, so sign-in was stopped\. Sign in again with your password/],
    [E(401, 'auth_required', raw[0]), 'code', /code was not accepted\. Sign in again/],
    [E(401, 'auth_required', raw[0]), 'enroll', /code did not match\. Sign in again/],
    // a 429 that is not the code pause (the web server's own throttle answers without JSON)
    [E(429, 'internal', 'Sign-in failed (429).'), 'code', /locked for 15 minutes/],
    [E(400, 'bad_request', raw[7]), 'invite', /invite link has expired or was already used/],
    [E(400, 'bad_request', raw[8]), 'invite', /too easy to guess/],
    [E(400, 'bad_request', 'password must be at least 12 characters'), 'invite', /at least 12 characters/],
    [E(400, 'bad_request', 'password must not contain your email name'), 'invite', /must not contain your email/],
    [E(0, 'network', raw[9]), 'credentials', /could not be reached/],
    [new TypeError('Failed to fetch'), 'code', /could not be reached/],
    [E(403, 'csrf', 'csrf'), 'credentials', /out of date\. Reload/],
    [E(500, 'internal', 'unexpected error'), 'code', /having trouble right now/],
    [E(404, 'not_found', 'not found'), 'elsewhere', /did not work/],
  ];
  for (const [err, step, want] of cases) {
    const said = loginMessage(err, step);
    assert.match(said, want, `${step}: ${err.message}`);
    for (const r of raw) assert.equal(said.includes(r), false, `raw "${r}" leaked into "${said}"`);
    assert.equal(/challenge|totp|\(\d{3}\)/i.test(said), false, said);
  }
});

/* ---------------- the code step: a wrong code is typed again; five wrong codes pause sign-in ---------------- */

const PAUSED = 'Too many wrong codes. To keep your account safe, sign-in is paused. Try again in 12 minutes.';

test('a wrong code stays on the code step: the server keeps the challenge, so the person types it again', () => {
  let s = loginMachine(initialState('login'), { tag: 'SET_EMAIL', email: 'pat@example.test' });
  s = loginMachine(s, { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c-1' } });
  s = loginMachine(s, { tag: 'TOGGLE_RECOVERY' });
  const wrong = E(401, 'code_rejected', 'invalid code');
  assert.equal(codeAttemptSpent(wrong), false);
  s = loginMachine(s, { tag: 'SUBMIT_FAIL', message: loginMessage(wrong, 'code') });
  assert.equal(s.state, 'totp');
  assert.equal(s.challenge, 'c-1', 'the same challenge takes the next try');
  assert.equal(s.email, 'pat@example.test');
  assert.equal(s.useRecovery, true, 'the field stays on the kind of code the person chose');
  assert.match(s.error, /was not accepted\. Type the newest code/);
  assert.equal(/sign in again/i.test(s.error), false, 'nobody is sent back to the password for a typing slip');
  // first set-up: the QR and the key stay on the screen for the next try
  let e = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'enroll', challenge: 'c-2', qr_svg: '<svg/>', secret: 'KEY' } });
  e = loginMachine(e, { tag: 'SUBMIT_FAIL', message: loginMessage(wrong, 'enroll') });
  assert.deepEqual([e.state, e.challenge, e.qrSvg, e.secret], ['enroll', 'c-2', '<svg/>', 'KEY']);
  assert.match(e.error, /did not match\. Type the newest code/);
  // the wrong kind of code during set-up is not the end either
  assert.equal(codeAttemptSpent(E(400, 'bad_request', 'confirm enrollment with a TOTP code first')), false);
});

test('the code step ends, back at the password step, when the challenge is gone or sign-in is paused', () => {
  let s = loginMachine(initialState('login'), { tag: 'SET_EMAIL', email: 'pat@example.test' });
  s = loginMachine(s, { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c-1' } });
  s = loginMachine(s, { tag: 'TOGGLE_RECOVERY' });
  s = loginMachine(s, { tag: 'CODE_REJECTED', message: 'That took too long. Sign in again.' });
  assert.equal(s.state, 'credentials');
  assert.equal(s.challenge, null, 'the dead challenge is dropped');
  assert.equal(s.email, 'pat@example.test', 'the email is kept');
  assert.equal(s.error, 'That took too long. Sign in again.');
  assert.equal(s.useRecovery, false);
  // first enrolment: same rule, and the QR is not kept on a screen that cannot use it
  let e = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'enroll', challenge: 'c-2', qr_svg: '<svg/>', secret: 'KEY' } });
  e = loginMachine(e, { tag: 'CODE_REJECTED' });
  assert.equal(e.state, 'credentials');
  assert.equal(e.qrSvg, null); assert.equal(e.secret, null);
  assert.ok(e.error.length > 0);
  // not a code step: ignored
  const c = initialState('login');
  assert.equal(loginMachine(c, { tag: 'CODE_REJECTED', message: 'x' }), c);
  // which failures end the code step ...
  for (const over of [
    E(401, 'auth_required', 'invalid or expired challenge'),   // ran out, or used already
    E(401, 'auth_required', 'invalid email or password'),      // the account was closed meanwhile
    E(401, 'auth_required', 'invalid code'),                   // a 401 this page does not know: start again, the safe side
    E(429, 'code_locked', PAUSED),                             // five wrong codes
  ]) assert.equal(codeAttemptSpent(over), true, over.message);
  // ... and which do not: the person tries again where they are
  for (const stay of [E(401, 'code_rejected', 'invalid code'), E(429, 'rate_limited', 'x'), E(429, 'internal', 'Sign-in failed (429).'),
    E(0, 'network', ''), E(500, 'internal', ''), E(403, 'csrf', ''), new TypeError('x'), null]) assert.equal(codeAttemptSpent(stay), false);
});

test('the pause after too many wrong codes says how long to wait, at the code step and at the password step', () => {
  for (const step of ['code', 'enroll', 'credentials']) {
    assert.equal(loginMessage(E(429, 'code_locked', PAUSED), step), PAUSED, step);
    // no sentence from the server: the page has its own, and never shows a bare status
    assert.equal(loginMessage(E(429, 'code_locked', ''), step), CODE_PAUSED, step);
  }
  assert.match(CODE_PAUSED, /^Too many wrong codes\..*Try again in 15 minutes\.$/);
  for (const said of [PAUSED, CODE_PAUSED]) assert.equal(/lock|rate|limit|totp|429|invalid|challenge/i.test(said), false, said);
  // it is not mistaken for the password lock or the network throttle, which keep their own words
  assert.match(loginMessage(E(429, 'rate_limited', 'account locked; try again in 15 minutes'), 'credentials'), /locked for 15 minutes/);
  assert.match(loginMessage(E(429, 'rate_limited', 'too many attempts from this address'), 'credentials'), /from this network/);
});

test('the code step can switch between an authenticator code and a recovery code', () => {
  let s = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c' } });
  assert.equal(s.useRecovery, false);
  s = loginMachine({ ...s, error: 'old' }, { tag: 'TOGGLE_RECOVERY' });
  assert.equal(s.useRecovery, true); assert.equal(s.error, null); assert.equal(s.challenge, 'c');
  s = loginMachine(s, { tag: 'TOGGLE_RECOVERY' });
  assert.equal(s.useRecovery, false);
  const enroll = { state: 'enroll', challenge: 'c', useRecovery: false };
  assert.equal(loginMachine(enroll, { tag: 'TOGGLE_RECOVERY' }), enroll, 'set-up takes an authenticator code only');
  // a fresh password step always starts on the authenticator code
  const again = loginMachine({ ...initialState('login'), useRecovery: true }, { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'n' } });
  assert.equal(again.useRecovery, false);
});

test('after sign-in: onboarding first, else the card the session ended on, else home', () => {
  assert.equal(landingPath('done', '?next=%2Fapp%2Flabs%3Fanalyte%3Dldl'), '/app/labs?analyte=ldl');
  assert.equal(landingPath('done', ''), '/home');
  assert.equal(landingPath(undefined, undefined), '/home');
  assert.equal(landingPath('consult', '?next=%2Fapp%2Flabs'), '/onboard', 'onboarding is never skipped by a link');
  for (const bad of ['?next=https%3A%2F%2Fevil.example%2F', '?next=%2F%2Fevil.example', '?next=%2Flogin', '?next=javascript%3Aalert(1)', '?other=1', '?next=']) {
    assert.equal(landingPath('done', bad), '/home', bad);
  }
});

const codeLabel = (root) => root.querySelectorAll('label').find((n) => n.getAttribute('for') === 'in-code').textContent;

async function mountLogin(tag, path = '/login', search = '') {
  const doc = installDom();
  const root = doc.createElement('div'); root.setAttribute('id', 'login-root'); doc.body.appendChild(root);
  const assigns = [];
  globalThis.window = { location: { pathname: path, search, assign(u) { assigns.push(u); } } };
  const calls = [];
  const replies = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    calls.push({ url, body: init && init.body ? JSON.parse(init.body) : null });
    const r = replies.shift() || { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } };
    if (r.throws) throw new TypeError('Failed to fetch');
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  };
  await import(`../../../static/shell/login.js?qa=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  const submit = async () => {
    const form = root.querySelector('form');
    for (const fn of form.listeners.get('submit') || []) await fn.call(form, { preventDefault() {} });
    await new Promise((resolve) => setImmediate(resolve));
  };
  const click = async (node) => { for (const fn of node.listeners.get('click') || []) await fn.call(node, {}); };
  return { root, calls, replies, assigns, submit, click, restore() { globalThis.fetch = originalFetch; } };
}

test('sign-in page DOM: empty form, wrong password, recovery switch, refused code, deep link', async () => {
  const f = await mountLogin('flow', '/login', '?next=%2Fapp%2Fvisit');
  try {
    // empty form: said on the page, nothing sent (the stub has no default
    // .value; a browser input starts as the empty string)
    f.root.querySelector('#in-email').value = '';
    f.root.querySelector('#in-pw').value = '';
    await f.submit();
    assert.equal(f.calls.length, 0);
    assert.match(f.root.querySelector('.form-error').textContent, /Type your email address and your password/);
    // wrong password: plain words
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'wrong-password-1';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'auth_required', message: 'invalid email or password' } } });
    await f.submit();
    assert.match(f.root.querySelector('.form-error').textContent, /do not match/);
    assert.equal(f.root.textContent.includes('invalid email or password'), false);
    // right password -> code step, authenticator code first
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    let code = f.root.querySelector('#in-code');
    assert.equal(code.getAttribute('inputmode'), 'numeric');
    assert.equal(code.getAttribute('autocomplete'), 'one-time-code');
    assert.equal(codeLabel(f.root), 'Authenticator code');
    // switch to a recovery code: letters and a dash can be typed
    await f.click(f.root.querySelector('.login-switch'));
    code = f.root.querySelector('#in-code');
    assert.equal(code.getAttribute('inputmode'), 'text');
    assert.equal(code.getAttribute('autocapitalize'), 'none');
    assert.equal(codeLabel(f.root), 'Recovery code');
    assert.match(f.root.querySelector('#code-help').textContent, /recovery codes you saved/);
    assert.equal(f.root.querySelector('.login-switch').textContent, 'Use my authenticator app instead');
    // an empty code is caught on the page
    const before = f.calls.length;
    f.root.querySelector('#in-code').value = '   ';
    await f.submit();
    assert.equal(f.calls.length, before);
    assert.match(f.root.querySelector('.form-error').textContent, /Type one of your recovery codes/);
    // a wrong code: still on the code step, plain reason, ready for the next try
    f.root.querySelector('#in-code').value = 'abcd2345-efgh6789';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'code_rejected', message: 'invalid code' } } });
    await f.submit();
    assert.equal(f.calls.at(-1).url, '/api/auth/totp');
    assert.deepEqual(f.calls.at(-1).body, { challenge: 'ch-1', code: 'abcd2345-efgh6789' });
    assert.equal(f.root.querySelector('#in-pw'), null, 'not sent back to the password step');
    code = f.root.querySelector('#in-code');
    assert.ok(code, 'still on the code step');
    assert.equal(code.focused, true, 'the cursor is back in the code field');
    assert.equal(codeLabel(f.root), 'Recovery code', 'still on the kind of code the person chose');
    assert.match(f.root.querySelector('.form-error').textContent, /was not accepted\. Type the newest code from your app, or a recovery code, and try again/);
    assert.equal(f.root.textContent.includes('invalid code'), false);
    assert.match(f.root.querySelector('.who').textContent, /Signing in as pat@example\.test/);
    // the next try goes out on the SAME challenge, with no second password step
    code.value = 'abcd2345-efgh6780';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'code_rejected', message: 'invalid code' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { challenge: 'ch-1', code: 'abcd2345-efgh6780' });
    assert.equal(f.calls.filter((c) => c.url === '/api/auth/login').length, 2, 'no second password step: one wrong and one right password so far');
    // the challenge has run out: back to the password step, email kept, plain reason
    f.root.querySelector('#in-code').value = 'abcd2345-efgh6789';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'auth_required', message: 'invalid or expired challenge' } } });
    await f.submit();
    assert.ok(f.root.querySelector('#in-pw'), 'back on the password step');
    assert.equal(f.root.querySelector('#in-code'), null);
    assert.equal(f.root.querySelector('#in-email').getAttribute('value'), 'pat@example.test');
    assert.match(f.root.querySelector('.form-error').textContent, /took too long, so sign-in was stopped\. Sign in again with your password/);
    assert.equal(f.root.textContent.includes('challenge'), false);
    // sign in again; spaces in "123 456" are dropped; success returns to the card
    // (a browser reflects the value attribute into .value; the stub does not)
    f.root.querySelector('#in-email').value = f.root.querySelector('#in-email').getAttribute('value');
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-2' } } });
    await f.submit();
    f.root.querySelector('#in-code').value = ' 123 456 ';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, onboarding_state: 'done' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { challenge: 'ch-2', code: '123456' });
    assert.deepEqual(f.assigns, ['/app/visit']);
  } finally { f.restore(); }
});

test('sign-in page DOM: a dropped connection on the code step can be retried in place', async () => {
  const f = await mountLogin('net');
  try {
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    f.root.querySelector('#in-code').value = '123456';
    f.replies.push({ throws: true });
    await f.submit();
    assert.ok(f.root.querySelector('#in-code'), 'still on the code step');
    assert.match(f.root.querySelector('.form-error').textContent, /could not be reached/);
    assert.equal(f.root.textContent.includes('Failed to fetch'), false);
    f.root.querySelector('#in-code').value = '123456';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, onboarding_state: 'done' } } });
    await f.submit();
    assert.deepEqual(f.assigns, ['/home']);
  } finally { f.restore(); }
});

test('sign-in page DOM: five wrong codes pause sign-in; the wait is said at the code step and at the password step', async () => {
  const f = await mountLogin('pause');
  try {
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    // the wrong code that reaches the limit: the server answers with the pause
    f.root.querySelector('#in-code').value = '000000';
    f.replies.push({ status: 429, body: { ok: false, error: { code: 'code_locked', message: PAUSED } } });
    await f.submit();
    assert.ok(f.root.querySelector('#in-pw'), 'back on the password step: there is nothing to type a code into until the wait is over');
    assert.equal(f.root.querySelector('#in-code'), null);
    assert.equal(f.root.querySelector('.form-error').textContent, PAUSED);
    assert.equal(f.root.querySelector('.form-error').getAttribute('role'), 'alert');
    assert.equal(f.root.querySelector('#in-email').getAttribute('value'), 'pat@example.test');
    // trying the password again during the wait: the same plain sentence, with the minutes left
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 429, body: { ok: false, error: { code: 'code_locked', message: PAUSED.replace('12 minutes', '9 minutes') } } });
    await f.submit();
    assert.ok(f.root.querySelector('#in-pw'));
    assert.match(f.root.querySelector('.form-error').textContent, /sign-in is paused\. Try again in 9 minutes\.$/);
    assert.equal(/locked|429/.test(f.root.textContent), false);
  } finally { f.restore(); }
});

test('sign-in page DOM: a wrong code during set-up keeps the key on the screen for the next try', async () => {
  const f = await mountLogin('enroll-retry');
  try {
    f.root.querySelector('#in-email').value = 'new@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'enroll', challenge: 'ch-e', qr_svg: '', secret: 'SYNTHETICKEY234' } } });
    await f.submit();
    assert.equal(f.root.querySelector('#in-secret').textContent, 'SYNTHETICKEY234');
    f.root.querySelector('#in-code').value = '111111';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'code_rejected', message: 'invalid code' } } });
    await f.submit();
    assert.equal(f.root.querySelector('#in-pw'), null);
    assert.equal(f.root.querySelector('#in-secret').textContent, 'SYNTHETICKEY234', 'the key is still there');
    assert.equal(f.root.querySelector('#in-code').focused, true);
    assert.match(f.root.querySelector('.form-error').textContent, /did not match\. Type the newest code your app shows and try again/);
    // a recovery code typed here is the wrong kind of code, not the end of set-up
    f.root.querySelector('#in-code').value = 'abcd2345-efgh6789';
    f.replies.push({ status: 400, body: { ok: false, error: { code: 'bad_request', message: 'confirm enrollment with a TOTP code first' } } });
    await f.submit();
    assert.ok(f.root.querySelector('#in-secret'));
    assert.match(f.root.querySelector('.form-error').textContent, /not a recovery code\. Type that code and try again/);
    // the right code, on the same challenge: recovery codes are shown once
    f.root.querySelector('#in-code').value = '222222';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, recovery_codes: ['abcd2345-efgh6789'], onboarding_state: 'done' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { challenge: 'ch-e', code: '222222' });
    assert.equal(f.root.querySelector('h1').textContent, 'Recovery codes');
    assert.equal(f.calls.filter((c) => c.url === '/api/auth/login').length, 1);
  } finally { f.restore(); }
});
