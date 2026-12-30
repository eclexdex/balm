/* Form validation for the account page (live password rules, names, invites). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './dom.mjs';

installDom();
const page = await import('../../../static/lanes/account/page.js');
const {
  validatePassword, validatePasswordPair, passwordRules, PASSWORD_MIN,
  validateDisplayName, validateInvite, shortSid,
} = page;

test('password under 12 chars fails the length rule', () => {
  const v = validatePassword('Ab1!', {});
  assert.equal(v.ok, false);
  assert.equal(v.rules.find((r) => r.id === 'len').pass, false);
  assert.equal(PASSWORD_MIN, 12);
});

test('a decent 14-char password passes every rule', () => {
  const v = validatePassword('copper-kettle-77', { email: 'person@example.test' });
  assert.equal(v.ok, true);
  assert.equal(v.rules.every((r) => r.pass), true);
});

test('common passwords are rejected client-side too', () => {
  for (const bad of ['password123456', 'PASSWORD123456', 'qwerty123456']) {
    const v = validatePassword(bad, {});
    assert.equal(v.rules.find((r) => r.id === 'common').pass, false, bad);
    assert.equal(v.ok, false, bad);
  }
});

test('password equal to the email local part is rejected', () => {
  const v = validatePassword('balm.person123', { email: 'balm.person123@example.test' });
  assert.equal(v.rules.find((r) => r.id === 'email').pass, false);
  assert.equal(v.ok, false);
});

test('letters+number rule catches digit-free passwords', () => {
  const v = validatePassword('only-letters-here', {});
  assert.equal(v.rules.find((r) => r.id === 'letter+number').pass, false);
});

test('pair validation fails when confirmation differs', () => {
  const a = validatePasswordPair('copper-kettle-77', 'copper-kettle-78', {});
  assert.equal(a.match, false);
  assert.equal(a.ok, false);
  const b = validatePasswordPair('copper-kettle-77', 'copper-kettle-77', {});
  assert.equal(b.ok, true);
});

test('four live rules are always exposed for the checklist', () => {
  const rules = passwordRules('', {});
  assert.deepEqual(rules.map((r) => r.id), ['len', 'common', 'email', 'letter+number']);
  assert.ok(rules.every((r) => typeof r.label === 'string' && r.label.length > 0));
});

test('display name: required, <= 80 chars, trimmed', () => {
  assert.equal(validateDisplayName('').ok, false);
  assert.equal(validateDisplayName('   ').ok, false);
  assert.equal(validateDisplayName('x'.repeat(81)).ok, false);
  assert.deepEqual(validateDisplayName('  Syn Person '), { ok: true, msg: '' });
});

test('invite form: email, role and name rules', () => {
  assert.equal(validateInvite({ email: 'nope', role: 'member' }).ok, false);
  assert.equal(validateInvite({ email: 'a@b.co', role: 'member' }).ok, true);
  assert.equal(validateInvite({ email: 'a@b.co', role: 'wizard' }).ok, false);
  assert.equal(validateInvite({ email: 'a@b.co', role: 'clinician', display_name: 'y'.repeat(81) }).ok, false);
  assert.equal(validateInvite({ email: 'person@example.test', role: 'admin', display_name: 'Ops' }).ok, true);
});

test('shortSid strips the display ellipsis and keeps the prefix', () => {
  assert.equal(shortSid('s_abc123def45…'), 's_abc123def45');
  assert.equal(shortSid('s_abc'), 's_abc');
  assert.equal(shortSid(''), '');
});
