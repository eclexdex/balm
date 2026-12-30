/* Security review 2026-11-10, the pages: which password rule failed (B5), the
 * notice after an operator recovery and the lost-authenticator steps (H1) on
 * the sign-in page, and the reset page behind /reset/<token> (B2). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
globalThis.window = { location: { pathname: '/login', search: '', assign() {} } };
const login = await import('../../../static/shell/login.js');
const { loginMachine, initialState, screenOf, passwordRules, passwordOk, unmetRule, ruleRow, ruleMessage, loginMessage, noticeText } = login;
const reset = await import('../../../static/shell/reset.js');
const { resetMachine, initialReset, resetOutcome, tokenFromPath, LINK_UNUSABLE, NO_SECOND_STEP } = reset;

const fail = (status, code, message, rule) => Object.assign(new Error(message), { status, code, rule });

/* ------------------------------------------------------------ pure parts */

test('password rules: the three rows are as before; the email rule appears when the email is known', () => {
  assert.deepEqual(passwordRules('correct-horse-9').map((r) => r.id), ['len', 'mixed', 'common']);
  const rows = passwordRules('patricia-synthetic-99', { email: 'patricia@example.test' });
  assert.deepEqual(rows.map((r) => [r.id, r.ok]), [['len', true], ['mixed', true], ['common', true], ['email', false]]);
  assert.equal(passwordOk('patricia-synthetic-99', { email: 'patricia@example.test' }), false);
  assert.equal(passwordOk('correct-horse-battery-9', { email: 'patricia@example.test' }), true);
  // short email names are not a rule on the server either
  assert.deepEqual(passwordRules('x', { email: 'pat@example.test' }).map((r) => r.id), ['len', 'mixed', 'common']);
});

test('the rule the server refused stays unmet on the page, whatever the page itself thinks', () => {
  // the page's own list of common passwords is short; the server's is long
  assert.equal(passwordOk('sunshine-sunshine-22'), true);
  const rows = passwordRules('sunshine-sunshine-22', { failed: ruleRow('password_common') });
  assert.deepEqual(rows.filter((r) => !r.ok).map((r) => r.id), ['common']);
  assert.equal(ruleRow('password_too_short'), 'len');
  assert.equal(ruleRow('password_has_email'), 'email');
  assert.equal(ruleRow('invite_expired'), null);
  assert.equal(ruleRow(undefined), null);
});

test('a password the page itself refuses: the first unmet rule is named, each with its own sentence', () => {
  const email = { email: 'patricia@example.test' };
  assert.deepEqual(unmetRule('short1', email), { id: 'len', message: 'The password must be at least 12 characters long.' });
  assert.equal(unmetRule('', email).id, 'len');
  assert.deepEqual([unmetRule('onlylettershere', email).id, unmetRule('1234567890123', email).id], ['mixed', 'mixed']);
  assert.match(unmetRule('onlylettershere', email).message, /letters and numbers/);
  assert.equal(unmetRule('password1234', email).id, 'common');
  assert.equal(unmetRule('patricia-synthetic-99', email).id, 'email');
  assert.match(unmetRule('patricia-synthetic-99', email).message, /email name/);
  assert.equal(unmetRule('patricia-synthetic-99'), null, 'no email known, no email rule');
  const said = ['short1', 'onlylettershere', 'password1234', 'patricia-synthetic-99'].map((pw) => unmetRule(pw, email).message);
  assert.equal(new Set(said).size, 4, 'each rule reads differently');
  // it agrees with passwordOk: something is named exactly when the password is not ok
  for (const pw of ['', 'short1', 'onlylettershere', 'password1234', 'patricia-synthetic-99', 'correct-horse-battery-9']) {
    assert.equal(unmetRule(pw, email) === null, passwordOk(pw, email), pw);
  }
  assert.equal(unmetRule('correct-horse-battery-9', email), null);
});

test('every reason the server names has its own plain sentence, and it wins over guessing from the text', () => {
  const rules = ['invite_unknown', 'invite_expired', 'invite_used', 'invite_revoked', 'password_too_short',
    'password_too_long', 'password_blank', 'password_common', 'password_has_email'];
  const said = rules.map((rule) => ruleMessage(rule));
  assert.equal(said.every((s) => typeof s === 'string' && s.length > 20), true);
  assert.equal(new Set(said).size, rules.length, 'each reason reads differently');
  assert.equal(ruleMessage('something_new'), null);
  assert.match(loginMessage(fail(400, 'bad_request', 'this invite was already used', 'invite_used'), 'invite'), /already used.*sign in instead/);
  assert.match(loginMessage(fail(400, 'bad_request', 'password is too common', 'password_common'), 'invite'), /list of common passwords/);
  // an older server sends no rule: the old wording still works
  assert.match(loginMessage(fail(400, 'bad_request', 'password is too common'), 'invite'), /too easy to guess/);
});

test('a notice from the server is shown before the page moves on, and only then', () => {
  const notices = [{ kind: 'operator_recovery', at: '2026-11-10T20:00:00+00:00' }];
  let s = loginMachine({ ...initialState('login'), state: 'totp', challenge: 'c' },
    { tag: 'SUBMIT_CODE_OK', data: { user: { id: 'u1' }, csrf: 'tok', onboarding_state: 'done', notices } });
  // a panel over the step the person was on: the step itself does not change
  assert.deepEqual([screenOf(s), s.state, s.panel], ['notice', 'totp', 'notice']);
  assert.equal(s.csrf, 'tok');
  assert.equal(loginMachine(s, { tag: 'TOGGLE_RECOVERY' }), s, 'nothing under a panel reacts');
  assert.equal(loginMachine(s, { tag: 'CODE_REJECTED', message: 'x' }), s);
  s = loginMachine(s, { tag: 'NOTICE_SEEN' });
  assert.deepEqual([screenOf(s), s.panel], ['done', null]);
  assert.equal(s.onboardingState, 'done');
  // after a set-up: recovery codes first, then the notice
  s = loginMachine({ ...initialState('login'), state: 'enroll', challenge: 'c' },
    { tag: 'SUBMIT_CODE_OK', data: { recovery_codes: ['a-1'], csrf: 'tok', notices } });
  assert.equal(screenOf(s), 'recovery');
  s = loginMachine(s, { tag: 'CONTINUE' });
  assert.deepEqual([screenOf(s), s.state], ['notice', 'recovery']);
  assert.equal(loginMachine(s, { tag: 'CONTINUE' }), s, 'the notice is not skipped by pressing on');
  // no notice: exactly the old path
  s = loginMachine({ ...initialState('login'), state: 'totp', challenge: 'c' }, { tag: 'SUBMIT_CODE_OK', data: { user: { id: 'u1' }, notices: [] } });
  assert.equal(s.state, 'done');
  assert.equal(loginMachine(s, { tag: 'NOTICE_SEEN' }), s);
});

test('what the notice says: who did what, what changed, and what to do if it was not asked for', () => {
  const text = noticeText({ kind: 'operator_recovery', at: '2026-11-10T20:00:00+00:00' });
  assert.match(text, /^On .*2026.* the operator of this BALM server recovered this account/);
  assert.match(text, /old password, authenticator and recovery codes were replaced and every device was signed out/);
  assert.match(text, /If you did not, tell your administrator now/);
  assert.match(text, /access history/);
  assert.match(noticeText({ kind: 'operator_recovery', at: 'not a date' }), /^The operator of this BALM server/);
  assert.match(noticeText({ kind: 'something_new', at: '2026-11-10T20:00:00+00:00' }), /access history/);
  assert.doesNotThrow(() => noticeText(null));
});

test('lost authenticator: asked for only with a recovery code, and only when ticked', () => {
  let s = loginMachine(initialState('login'), { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c' } });
  assert.equal(loginMachine(s, { tag: 'TOGGLE_NEWAPP' }), s, 'not offered with an authenticator code');
  s = loginMachine(s, { tag: 'TOGGLE_RECOVERY' });
  // not ticked: signing in with a recovery code ends where it always did
  assert.equal(loginMachine(s, { tag: 'SUBMIT_CODE_OK', data: { user: { id: 'u1' }, csrf: 'tok' } }).state, 'done');
  s = loginMachine(s, { tag: 'TOGGLE_NEWAPP' });
  assert.equal(s.newApp, true);
  // switching back to the authenticator code takes the request back
  assert.equal(loginMachine(s, { tag: 'TOGGLE_RECOVERY' }).newApp, false);
  s = loginMachine(s, { tag: 'SUBMIT_CODE_OK', data: { user: { id: 'u1' }, csrf: 'tok', onboarding_state: 'done' } });
  assert.deepEqual([screenOf(s), s.state], ['newapp', 'totp']);
  assert.equal(s.csrf, 'tok');
  // "Not now" goes on as a normal sign-in
  assert.equal(screenOf(loginMachine(s, { tag: 'NEWAPP_SKIP' })), 'done');
  // the server started a new authenticator: the ordinary set-up screen takes over
  s = loginMachine(s, { tag: 'NEWAPP_OK', data: { enroll_token: 'en-1', qr_svg: '<svg/>', secret: 'NEWKEY' } });
  assert.deepEqual([screenOf(s), s.panel, s.challenge, s.secret, s.qrSvg], ['enroll', null, 'en-1', 'NEWKEY', '<svg/>']);
  s = loginMachine(s, { tag: 'SUBMIT_CODE_OK', data: { recovery_codes: ['n-1', 'n-2'], csrf: 'tok2' } });
  assert.equal(s.state, 'recovery');
  assert.equal(loginMachine(s, { tag: 'CONTINUE' }).state, 'done');
});

test('lost authenticator: the server\'s two own sentences are shown, everything else in plain words', () => {
  assert.equal(loginMessage(fail(403, 'reauth_failed', 'That recovery code was not accepted. Each code works once.'), 'newapp'),
    'That recovery code was not accepted. Each code works once.');
  assert.equal(loginMessage(fail(429, 'reauth_locked', 'Too many wrong tries. Try again in 15 minutes.'), 'newapp'),
    'Too many wrong tries. Try again in 15 minutes.');
  assert.match(loginMessage(fail(401, 'auth_required', 'sign in'), 'newapp'), /You were signed out/);
  assert.match(loginMessage(fail(400, 'bad_request', 'internal words'), 'newapp'), /could not be started/);
});

/* ---------------------------------------------------------- reset: pure */

test('reset: the token is read from /reset/<token> and nowhere else', () => {
  assert.equal(tokenFromPath('/reset/abc_DEF-123'), 'abc_DEF-123');
  for (const path of ['/reset', '/reset/', '/reset/a/b', '/login', '/invite/abc', '', null]) assert.equal(tokenFromPath(path), null, String(path));
});

test('reset: an administrator\'s link goes password -> code -> done; nothing is saved before the code', () => {
  let s = resetMachine(initialReset(), { tag: 'PEEK_OK', data: { email: 'pat@example.test', kind: 'reset', needs_code: true } });
  assert.deepEqual([s.state, s.email, s.needsCode], ['password', 'pat@example.test', true]);
  s = resetMachine(s, { tag: 'PASSWORD_CHOSEN' });
  assert.equal(s.state, 'code');
  s = resetMachine(s, { tag: 'TOGGLE_RECOVERY' });
  assert.equal(s.useRecovery, true);
  s = resetMachine(s, { tag: 'SUBMIT_FAIL', message: 'That code was not accepted.' });
  assert.deepEqual([s.state, s.error, s.useRecovery], ['code', 'That code was not accepted.', true]);
  s = resetMachine(s, { tag: 'RESET_OK', data: { reset: true, enroll_next: false } });
  assert.deepEqual([s.state, s.enrollNext, s.error], ['done', false, null]);
  assert.equal(resetMachine(s, { tag: 'PASSWORD_CHOSEN' }), s, 'done is the end');
});

test('reset: the operator\'s link has no code step and says the authenticator is set up next', () => {
  let s = resetMachine(initialReset(), { tag: 'PEEK_OK', data: { email: 'pat@example.test', kind: 'recover', needs_code: false } });
  assert.equal(s.needsCode, false);
  assert.equal(resetMachine(s, { tag: 'PASSWORD_CHOSEN' }), s, 'there is no second step to go to');
  s = resetMachine(s, { tag: 'RESET_OK', data: { reset: true, enroll_next: true } });
  assert.deepEqual([s.state, s.enrollNext], ['done', true]);
});

test('reset: a password the server refuses goes back to the first step with the rule; a dead link ends the page', () => {
  let s = { ...initialReset(), state: 'code', email: 'pat@example.test' };
  s = resetMachine(s, resetOutcome(fail(400, 'bad_request', 'password is too common', 'password_common')));
  assert.deepEqual([s.state, s.failedRule], ['password', 'common']);
  assert.match(s.error, /list of common passwords/);
  s = resetMachine({ ...s, state: 'code' }, resetOutcome(fail(400, 'bad_request', 'invalid or expired reset link', 'link_invalid')));
  assert.deepEqual([s.state, s.error], ['invalid', LINK_UNUSABLE]);
  s = resetMachine({ ...initialReset(), state: 'code' }, resetOutcome(fail(400, 'bad_request', 'internal words', 'no_second_factor')));
  assert.deepEqual([s.state, s.error], ['invalid', NO_SECOND_STEP]);
  assert.equal(resetMachine(initialReset(), { tag: 'PEEK_FAIL' }).error, LINK_UNUSABLE);
});

test('reset: refusals in plain words; the server\'s wording shows only for the pause', () => {
  const cases = [
    [fail(401, 'code_rejected', 'invalid code'), /was not accepted.*Your link still works/],
    [fail(400, 'bad_request', 'type the code …', 'code_missing'), /Type the code from your authenticator app, or one of your recovery codes/],
    [fail(429, 'code_locked', 'Too many wrong codes. To keep your account safe, sign-in is paused. Try again in 9 minutes.'), /Try again in 9 minutes/],
    [fail(429, 'rate_limited', 'rate limited'), /Too many tries in a short time/],
    [fail(403, 'csrf', 'origin'), /Reload it/],
    [fail(500, 'internal', 'crypto failure'), /Nothing was changed/],
    [fail(0, 'network', 'network error'), /could not be reached/],
    [fail(400, 'bad_request', 'something unexpected'), /could not be changed/],
  ];
  for (const [err, expected] of cases) {
    const out = resetOutcome(err);
    assert.equal(out.tag, 'SUBMIT_FAIL', err.code);
    assert.match(out.message, expected);
  }
  for (const [err] of cases.filter(([e]) => e.code !== 'code_locked')) assert.equal(resetOutcome(err).message.includes(err.message), false);
});

/* ----------------------------------------------------------- reset: DOM */

async function mountReset(tag, path, replies) {
  const doc = installDom();
  const root = doc.createElement('div'); root.setAttribute('id', 'reset-root'); doc.body.appendChild(root);
  globalThis.window = { location: { pathname: path, search: '', assign() {} } };
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    calls.push({ url, method: (init && init.method) || 'GET', body: init && init.body ? JSON.parse(init.body) : null });
    const r = replies.shift() || { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } };
    if (r.throws) throw new TypeError('Failed to fetch');
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  };
  await import(`../../../static/shell/reset.js?qa=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
  const submit = async () => {
    const form = root.querySelector('form');
    for (const fn of form.listeners.get('submit') || []) await fn.call(form, { preventDefault() {} });
    await new Promise((resolve) => setImmediate(resolve));
  };
  const click = async (node) => { for (const fn of node.listeners.get('click') || []) await fn.call(node, {}); };
  const type = (selector, value) => {
    const node = root.querySelector(selector);
    node.value = value;
    for (const fn of node.listeners.get('input') || []) fn.call(node, {});
  };
  return { root, calls, replies, submit, click, type, restore() { globalThis.fetch = originalFetch; } };
}

const peekOk = (needs) => ({ status: 200, body: { ok: true, data: { email: 'pat@example.test', kind: needs ? 'reset' : 'recover', needs_code: needs } } });

test('reset page DOM: an administrator\'s link, walked from the link to "password changed"', async () => {
  const f = await mountReset('walk', '/reset/tok-123', [peekOk(true)]);
  try {
    assert.deepEqual(f.calls[0], { url: '/api/auth/reset/tok-123', method: 'GET', body: null });
    assert.match(f.root.querySelector('.who').textContent, /New password for pat@example\.test/);
    assert.equal(f.root.querySelector('h1').textContent, 'Choose a new password');
    // a password that breaks the page's own rules is not sent
    f.type('#in-pw', 'short');
    await f.submit();
    assert.equal(f.calls.length, 1);
    // ... and the page says which rule it was, in the sentence and in the list
    assert.match(f.root.querySelector('.form-error').textContent, /at least 12 characters/);
    const short = f.root.querySelectorAll('li').filter((li) => li.getAttribute('data-failed') === '1');
    assert.deepEqual(short.map((li) => li.getAttribute('data-rule')), ['len']);
    assert.match(short[0].textContent, /this is the rule that was not met/);
    assert.equal(f.root.querySelector('h1').textContent, 'Choose a new password', 'still on the first step');
    // a good one goes to the second step; still nothing sent
    f.type('#in-pw', 'sunshine-sunshine-22');
    await f.submit();
    assert.equal(f.calls.length, 1, 'the password is only sent together with the code');
    assert.equal(f.root.querySelector('h1').textContent, 'Confirm it is you');
    assert.equal(f.root.querySelector('#in-pw'), null);
    let code = f.root.querySelector('#in-code');
    assert.equal(code.getAttribute('inputmode'), 'numeric');
    // an empty code is caught on the page
    code.value = '  ';
    await f.submit();
    assert.equal(f.calls.length, 1);
    // a wrong code: said in plain words, same step, the link is still good
    f.root.querySelector('#in-code').value = '123 456';
    f.replies.push({ status: 401, body: { ok: false, error: { code: 'code_rejected', message: 'invalid code' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1), { url: '/api/auth/reset/accept', method: 'POST', body: { token: 'tok-123', password: 'sunshine-sunshine-22', code: '123456' } });
    assert.match(f.root.querySelector('.form-error').textContent, /was not accepted.*Your link still works/);
    assert.equal(f.root.textContent.includes('invalid code'), false);
    assert.ok(f.root.querySelector('#in-code'), 'still on the code step');
    // the server refuses the password itself: back to step one, the failed rule marked in the list
    f.root.querySelector('#in-code').value = '654321';
    f.replies.push({ status: 400, body: { ok: false, error: { code: 'bad_request', message: 'password is too common', rule: 'password_common' } } });
    await f.submit();
    assert.equal(f.root.querySelector('h1').textContent, 'Choose a new password');
    assert.match(f.root.querySelector('.form-error').textContent, /list of common passwords/);
    const marked = f.root.querySelectorAll('li').filter((li) => li.getAttribute('data-failed') === '1');
    assert.deepEqual(marked.map((li) => li.getAttribute('data-rule')), ['common']);
    assert.match(marked[0].textContent, /this is the rule that was not met/);
    assert.equal(marked[0].getAttribute('class'), null, 'not ticked');
    // typing a different password clears the mark
    f.type('#in-pw', 'correct-horse-battery-9');
    assert.equal(f.root.querySelectorAll('li').filter((li) => li.getAttribute('data-failed') === '1').length, 0);
    await f.submit();
    // lost phone: a recovery code can be typed instead
    await f.click(f.root.querySelectorAll('.login-switch')[0]);
    code = f.root.querySelector('#in-code');
    assert.equal(code.getAttribute('inputmode'), 'text');
    code.value = 'abcde-fghij';
    f.replies.push({ status: 200, body: { ok: true, data: { reset: true, enroll_next: false } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { token: 'tok-123', password: 'correct-horse-battery-9', code: 'abcde-fghij' });
    assert.equal(f.root.querySelector('h1').textContent, 'Your password was changed');
    assert.match(f.root.textContent, /Every device that was signed in to this account has been signed out/);
    assert.match(f.root.textContent, /Sign in with your new password and your authenticator code/);
    const go = f.root.querySelectorAll('a').find((a) => a.getAttribute('href') === '/login');
    assert.ok(go, 'a way to the sign-in page');
    assert.equal(f.root.querySelector('form'), null);
  } finally { f.restore(); }
});

test('reset page DOM: the operator\'s link saves the password in one step and says what comes next', async () => {
  const f = await mountReset('recover', '/reset/tok-op', [peekOk(false)]);
  try {
    assert.match(f.root.textContent, /After this you sign in and set up your authenticator app again/);
    f.type('#in-pw', 'correct-horse-battery-9');
    f.replies.push({ status: 200, body: { ok: true, data: { reset: true, enroll_next: true } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { token: 'tok-op', password: 'correct-horse-battery-9' });
    assert.equal(f.root.querySelector('#in-code'), null, 'no code was asked: there is none left');
    assert.match(f.root.textContent, /You will set up your authenticator app again and get new recovery codes/);
  } finally { f.restore(); }
});

test('reset page DOM: a link that cannot be used says so and changes nothing', async () => {
  for (const [tag, reply, expected] of [
    ['dead', { status: 404, body: { ok: false, error: { code: 'not_found', message: '' } } }, /cannot be used/],
    ['offline', { throws: true }, /could not be reached/],
  ]) {
    const f = await mountReset(tag, '/reset/tok-dead', [reply]);
    try {
      assert.equal(f.root.querySelector('h1').textContent, 'This link cannot be used');
      assert.match(f.root.textContent, expected);
      assert.match(f.root.textContent, /Nothing was changed/);
      // a link that was already used lands here too: the page must not say the old password is back
      assert.match(f.root.textContent, /If you already used this link, the password you set with it is your password/);
      assert.equal(f.root.textContent.includes('Nothing was changed. Your password is still the one you had.'), false);
      assert.equal(f.root.querySelector('form'), null);
      assert.equal(f.calls.length, 1);
    } finally { f.restore(); }
  }
});

/* ------------------------------------------------------ sign-in page: DOM */

async function mountLogin(tag, path, replies) {
  const doc = installDom();
  const root = doc.createElement('div'); root.setAttribute('id', 'login-root'); doc.body.appendChild(root);
  const assigns = [];
  globalThis.window = { location: { pathname: path, search: '', assign(u) { assigns.push(u); } } };
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    calls.push({ url, body: init && init.body ? JSON.parse(init.body) : null, csrf: (init && init.headers && init.headers['X-BALM-CSRF']) || null });
    const r = replies.shift() || { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } };
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  };
  await import(`../../../static/shell/login.js?secfix=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  const submit = async () => {
    const form = root.querySelector('form');
    for (const fn of form.listeners.get('submit') || []) await fn.call(form, { preventDefault() {} });
    await new Promise((resolve) => setImmediate(resolve));
  };
  const fire = async (node, kind) => {
    for (const fn of node.listeners.get(kind) || []) await fn.call(node, {});
    await new Promise((resolve) => setImmediate(resolve));
  };
  return { root, calls, replies, assigns, submit, fire, restore() { globalThis.fetch = originalFetch; } };
}

test('invite page DOM: the rule the server refused is marked in the list, and the invite can be tried again', async () => {
  const f = await mountLogin('invite-rule', '/invite/inv-tok', [{ status: 200, body: { ok: true, data: { email: 'patricia@example.test', role: 'member' } } }]);
  try {
    const rows = () => f.root.querySelectorAll('li').map((li) => [li.getAttribute('data-rule'), li.getAttribute('class'), li.getAttribute('data-failed')]);
    // the invite's email is known, so its rule is on the list from the start
    assert.deepEqual(rows().map((r) => r[0]), ['len', 'mixed', 'common', 'email']);
    // a password the page itself refuses is not sent; the page names the rule and keeps the typed name
    f.root.querySelector('#in-name').value = 'Pat';
    f.root.querySelector('#in-pw').value = 'short1';
    await f.submit();
    assert.equal(f.calls.length, 1, 'only the invite peek so far');
    assert.match(f.root.querySelector('.form-error').textContent, /at least 12 characters/);
    assert.deepEqual(rows().filter((r) => r[2] === '1'), [['len', null, '1']]);
    assert.equal(f.root.querySelector('#in-name').getAttribute('value'), 'Pat', 'the display name is not wiped');
    assert.equal(f.root.querySelector('#in-pw').focused, true, 'the cursor goes to the field that needs changing');
    assert.notEqual(f.root.querySelector('#in-name').focused, true);
    const pw = f.root.querySelector('#in-pw');
    f.root.querySelector('#in-name').value = 'Pat';
    pw.value = 'sunshine-sunshine-22';
    for (const fn of pw.listeners.get('input') || []) fn.call(pw, {});
    assert.equal(rows().every((r) => r[1] === 'ok'), true, 'the page itself sees nothing wrong');
    f.replies.push({ status: 400, body: { ok: false, error: { code: 'bad_request', message: 'password is too common', rule: 'password_common' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1).body, { token: 'inv-tok', password: 'sunshine-sunshine-22', display_name: 'Pat' });
    assert.match(f.root.querySelector('.form-error').textContent, /list of common passwords/);
    const marked = rows().filter((r) => r[2] === '1');
    assert.deepEqual(marked, [['common', null, '1']], 'that rule, shown as not met');
    assert.match(f.root.querySelectorAll('li').find((li) => li.getAttribute('data-failed') === '1').textContent, /this is the rule that was not met/);
    assert.equal(f.root.textContent.includes('password is too common'), false, 'the server\'s wording never shows');
    assert.equal(f.root.querySelector('#in-name').getAttribute('value'), 'Pat', 'a refusal by the server keeps the name too');
    // a link that was used already says so, with what to do
    const again = f.root.querySelector('#in-pw');
    f.root.querySelector('#in-name').value = 'Pat';
    again.value = 'correct-horse-battery-9';
    f.replies.push({ status: 400, body: { ok: false, error: { code: 'bad_request', message: 'this invite was already used', rule: 'invite_used' } } });
    await f.submit();
    assert.match(f.root.querySelector('.form-error').textContent, /already used.*sign in instead/);
  } finally { f.restore(); }
});

test('sign-in page DOM: a lost authenticator is replaced with recovery codes, then the notice is read', async () => {
  const f = await mountLogin('lost-app', '/login', []);
  try {
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    assert.equal(f.root.querySelector('#in-newapp'), null, 'not offered with an authenticator code');
    await f.fire(f.root.querySelector('.login-switch'), 'click');
    const box = f.root.querySelector('#in-newapp');
    assert.ok(box, 'offered with a recovery code');
    assert.equal(box.checked, false, 'off unless the person asks');
    await f.fire(box, 'change');
    f.root.querySelector('#in-code').value = 'aaaaa-bbbbb';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, csrf: 'csrf-1', onboarding_state: 'done' } } });
    await f.submit();
    assert.deepEqual(f.assigns, [], 'not sent home yet');
    assert.equal(f.root.querySelector('h1').textContent, 'You are signed in');
    assert.ok(f.root.querySelector('#f-newapp'));
    // both fields are needed
    f.root.querySelector('#in-pw').value = '';
    f.root.querySelector('#in-code').value = '';
    await f.submit();
    assert.equal(f.calls.length, 2);
    // a spent recovery code: the server's own sentence, still on the same screen
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.root.querySelector('#in-code').value = 'aaaaa-bbbbb';
    f.replies.push({ status: 403, body: { ok: false, error: { code: 'reauth_failed', message: 'That recovery code was not accepted. Each code works once. Check it and try again. Nothing was changed.' } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1), { url: '/api/account/totp/re-enroll', body: { password: 'correct-horse-battery-9', code: 'aaaaa-bbbbb' }, csrf: 'csrf-1' });
    assert.match(f.root.querySelector('.form-error').textContent, /Each code works once/);
    assert.ok(f.root.querySelector('#f-newapp'));
    // an unused one: the ordinary set-up screen, with the new key
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.root.querySelector('#in-code').value = 'ccccc-ddddd';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'enroll', enroll_token: 'en-1', secret: 'NEWKEYNEWKEY', qr_svg: '' } } });
    await f.submit();
    assert.ok(f.root.querySelector('#f-enroll'));
    assert.equal(f.root.querySelector('#in-secret').textContent, 'NEWKEYNEWKEY');
    f.root.querySelector('#in-code').value = '123456';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, csrf: 'csrf-2', onboarding_state: 'done',
      recovery_codes: ['n1111-22222', 'n3333-44444'], notices: [{ kind: 'operator_recovery', at: '2026-11-10T20:00:00+00:00' }] } } });
    await f.submit();
    assert.deepEqual(f.calls.at(-1), { url: '/api/auth/totp', body: { challenge: 'en-1', code: '123456' }, csrf: null });
    assert.equal(f.root.querySelectorAll('code').filter((c) => /^n\d/.test(c.textContent)).length, 2, 'new recovery codes shown');
    // "I saved my codes" -> the notice, which must be read before going on
    const saved = f.root.querySelectorAll('button').find((b) => b.textContent === 'I saved my codes');
    await f.fire(saved, 'click');
    assert.equal(f.root.querySelector('h1').textContent, 'Please read this first');
    assert.match(f.root.textContent, /operator of this BALM server recovered this account/);
    assert.deepEqual(f.assigns, []);
    f.replies.push({ status: 200, body: { ok: true, data: { seen: 1 } } });
    await f.fire(f.root.querySelectorAll('button').find((b) => b.textContent === 'I have read this'), 'click');
    assert.deepEqual(f.calls.at(-1), { url: '/api/auth/notices/seen', body: {}, csrf: 'csrf-2' });
    assert.deepEqual(f.assigns, ['/home']);
  } finally { f.restore(); }
});

test('sign-in page DOM: signing in with a recovery code without asking for help goes straight home, as before', async () => {
  const f = await mountLogin('plain-recovery', '/login', []);
  try {
    f.root.querySelector('#in-email').value = 'pat@example.test';
    f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
    f.replies.push({ status: 200, body: { ok: true, data: { step: 'totp', challenge: 'ch-1' } } });
    await f.submit();
    await f.fire(f.root.querySelector('.login-switch'), 'click');
    f.root.querySelector('#in-code').value = 'aaaaa-bbbbb';
    f.replies.push({ status: 200, body: { ok: true, data: { user: { id: 'u1' }, csrf: 'csrf-1', onboarding_state: 'done' } } });
    await f.submit();
    assert.deepEqual(f.assigns, ['/home']);
    assert.equal(f.calls.length, 2);
  } finally { f.restore(); }
});

/* ---------------------------------------- the invite link, as the page opens */

const { deadInviteText } = login;

test('a dead invite link: each reason has its own words and says what to do next', () => {
  const rules = ['invite_unknown', 'invite_expired', 'invite_used', 'invite_revoked'];
  const said = rules.map((rule) => deadInviteText(rule));
  assert.equal(new Set(said.map((d) => d.text)).size, rules.length, 'each reason reads differently');
  assert.match(deadInviteText('invite_unknown').text, /not recognised.*ask whoever invited you for a new link/);
  assert.match(deadInviteText('invite_expired').text, /run out of time.*Ask whoever invited you for a new link/);
  assert.match(deadInviteText('invite_revoked').text, /withdrawn\. Ask whoever invited you for a new link/);
  // an invite that was used: the way on is the sign-in page, not a new invite
  assert.match(deadInviteText('invite_used').text, /already used to create an account\. If that was you, sign in/);
  assert.deepEqual(said.map((d) => d.signIn), [false, false, true, false]);
  // a reason this page does not know, or none (an older server): the general words
  for (const rule of ['something_new', '', undefined, null]) {
    assert.deepEqual(deadInviteText(rule), { text: 'This invite link cannot be used. Ask whoever invited you for a new link.', signIn: false });
  }
});

test('a dead invite link ends the invite step in the machine; nothing else can end it that way', () => {
  const s = loginMachine(initialState('invite'), { tag: 'INVITE_DEAD', rule: 'invite_revoked' });
  assert.deepEqual([screenOf(s), s.deadRule, s.error], ['deadinvite', 'invite_revoked', null]);
  assert.equal(loginMachine(s, { tag: 'INVITE_OK', data: { challenge: 'c' } }).state, 'enroll', 'INVITE_OK is only sent from the form, which is not shown');
  const signIn = initialState('login');
  assert.equal(loginMachine(signIn, { tag: 'INVITE_DEAD', rule: 'invite_used' }), signIn, 'not on the sign-in page');
});

const dead = (rule) => ({ status: 404, body: { ok: false, error: rule ? { code: 'not_found', message: 'server words', rule } : { code: 'not_found', message: '' } } });

for (const [rule, expected, button] of [
  ['invite_unknown', /not recognised/, 'I already have an account: sign in'],
  ['invite_used', /already used to create an account/, 'Go to sign-in'],
  ['invite_expired', /run out of time/, 'I already have an account: sign in'],
  ['invite_revoked', /withdrawn/, 'I already have an account: sign in'],
  [null, /cannot be used\. Ask whoever invited you/, 'I already have an account: sign in'],
]) {
  test(`invite page DOM: a link that is ${rule || 'refused without a reason'} shows the reason instead of the form`, async () => {
    const f = await mountLogin(`dead-${rule || 'plain'}`, '/invite/inv-dead', [dead(rule)]);
    try {
      assert.deepEqual(f.calls, [{ url: '/api/auth/invite/inv-dead', body: null, csrf: null }], 'asked once, as the page opens');
      assert.equal(f.root.querySelector('h1').textContent, 'This invite link cannot be used');
      const reason = f.root.querySelectorAll('p').find((p) => p.getAttribute('role') === 'alert');
      assert.match(reason.textContent, expected);
      assert.equal(reason.getAttribute('data-dead'), rule || 'invite_dead');
      assert.match(f.root.textContent, /No account was created and nothing was changed/);
      // no form, no fields: nothing typed here could be accepted
      assert.equal(f.root.querySelector('form'), null);
      assert.equal(f.root.querySelector('#in-pw'), null);
      assert.equal(f.root.querySelector('#in-name'), null);
      assert.equal(f.root.textContent.includes('Create your BALM account'), false);
      assert.equal(f.root.textContent.includes('server words'), false, 'the server\'s wording never shows');
      const links = f.root.querySelectorAll('a').filter((a) => a.getAttribute('href') === '/login');
      assert.deepEqual(links.map((a) => a.textContent), [button]);
      assert.equal(links[0].getAttribute('class'), rule === 'invite_used' ? 'btn btn-primary' : 'btn btn-quiet');
      assert.equal(f.root.querySelector('.balm-logo-hero'), null, 'the welcome artwork is for people who are being let in');
      assert.equal(f.calls.length, 1, 'and nothing is sent afterwards');
    } finally { f.restore(); }
  });
}

test('invite page DOM: a usable link shows the form with the invited email, as before', async () => {
  const f = await mountLogin('live-invite', '/invite/inv-live', [{ status: 200, body: { ok: true, data: { email: 'pat@example.test', role: 'member' } } }]);
  try {
    assert.equal(f.root.querySelector('h1').textContent, 'Create your BALM account');
    assert.ok(f.root.querySelector('#f-invite'));
    assert.match(f.root.querySelector('.who').textContent, /This invite is for pat@example\.test/);
    assert.ok(f.root.querySelector('.balm-logo-hero'));
  } finally { f.restore(); }
});

for (const [tag, reply] of [['fault', { status: 500, body: { ok: false, error: { code: 'internal', message: 'unexpected error' } } }],
  ['busy', { status: 429, body: { ok: false, error: { code: 'rate_limited', message: 'rate limited' } } }]]) {
  test(`invite page DOM: when the question gets no answer (${tag}) the form is shown and the server decides at the end`, async () => {
    const f = await mountLogin(`unanswered-${tag}`, '/invite/inv-maybe', [reply]);
    try {
      assert.ok(f.root.querySelector('#f-invite'), 'not called dead on a guess');
      assert.equal(f.root.querySelector('.who'), null);
      // if the link is dead after all, the refusal at the end still says which it is
      f.root.querySelector('#in-name').value = 'Pat';
      f.root.querySelector('#in-pw').value = 'correct-horse-battery-9';
      f.replies.push({ status: 400, body: { ok: false, error: { code: 'bad_request', message: 'this invite was withdrawn', rule: 'invite_revoked' } } });
      await f.submit();
      assert.match(f.root.querySelector('.form-error').textContent, /withdrawn/);
    } finally { f.restore(); }
  });
}
