/* F-UX-1/F-UX-2: login identity strip + invite-page copy, pinned and unit-tested. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';
import { checkUxfix, ROOT } from './uxfix.mjs';

installDom();
globalThis.window = { location: { pathname: '/login', assign() {} } };
const { loginMachine, initialState, whoLineEl } = await import('../../../static/shell/login.js');

test('source pins hold on the pristine tree (F-UX-1 + F-UX-2)', () => {
  assert.equal(checkUxfix(ROOT), true);
});

test('F-UX-1: whoLineEl renders the V4 .who strip with initial + email, null when empty', () => {
  const w = whoLineEl('alice@example.test');
  assert.ok(w);
  assert.equal(w.getAttribute('class'), 'who');
  const av = w.querySelector('.av');
  assert.equal(av.textContent, 'A');
  assert.ok(w.textContent.includes('Signing in as'));
  assert.ok(w.textContent.includes('alice@example.test'));
  assert.equal(whoLineEl('   '), null);
  assert.equal(whoLineEl(null), null);
});

test('F-UX-1: typing an email keeps it in the machine (SET_EMAIL carries identity onward)', () => {
  let s = initialState('login');
  s = loginMachine(s, { tag: 'SET_EMAIL', email: 'bob@example.test' });
  assert.equal(s.email, 'bob@example.test');
  s = loginMachine(s, { tag: 'SUBMIT_CREDENTIALS_OK', data: { step: 'totp', challenge: 'c1' } });
  assert.equal(s.state, 'totp');
  assert.equal(s.email, 'bob@example.test'); // the totp step still knows who is unlocking
});

test('F-UX-2: whoLineEl supports the invite lead line', () => {
  const w = whoLineEl('new.member@example.test', 'This invite is for');
  assert.ok(w.textContent.includes('This invite is for'));
  assert.ok(w.textContent.includes('new.member@example.test'));
});

test('F-UX-1 invite path: INVITE_OK carries the invited email into enroll/recovery (LOOK-FIX2-D)', () => {
  let s = initialState('invite');
  s = loginMachine(s, { tag: 'INVITE_OK', data: { challenge: 'c1', qr_svg: null, secret: null }, email: 'new.member@example.test' });
  assert.equal(s.state, 'enroll');
  assert.equal(s.email, 'new.member@example.test'); // enroll screen can now repeat the identity
  s = loginMachine(s, { tag: 'SUBMIT_CODE_OK', data: { recovery_codes: ['SYN-1', 'SYN-2'] } });
  assert.equal(s.state, 'recovery');
  assert.equal(s.email, 'new.member@example.test'); // recovery codes screen names the account too
});

test('F-UX-1 invite path: INVITE_OK without ev.email never clobbers a known identity', () => {
  let s = initialState('login');
  s = loginMachine(s, { tag: 'SET_EMAIL', email: 'alice@example.test' });
  s = loginMachine(s, { tag: 'INVITE_OK', data: { challenge: 'c1' } });
  assert.equal(s.email, 'alice@example.test'); // fall back to s.email, not to ''
});
