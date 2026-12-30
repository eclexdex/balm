/* Admin console logic: table actions with self-guards, invite states,
 * anchor badges, health rows. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './dom.mjs';

installDom();
const admin = await import('../../../static/lanes/account/admin.js');
const { userRowActions, inviteStatus, anchorBadges, healthRows, KNOWN_CARDS, validateInvite } = admin;

const ME = 'u_admin_1';
const other = (over = {}) => ({ id: 'u_other_2', display_name: 'Syn Member', email: 'syn@example.test', role: 'member', disabled: false, ...over });

test('an admin can disable another active user (danger, with confirm copy)', () => {
  const actions = userRowActions(other(), ME);
  const disable = actions.find((a) => a.id === 'disable');
  assert.ok(disable);
  assert.equal(disable.danger, true);
  assert.ok(disable.confirmBody && disable.confirmBody.length > 10);
  assert.equal(disable.blocked, false);
});

test('self-guards: the signed-in admin can never disable or re-role themselves', () => {
  const actions = userRowActions(other({ id: ME, role: 'admin' }), ME);
  const ids = actions.filter((a) => a.blocked).map((a) => a.id);
  assert.ok(ids.includes('disable'));
  assert.ok(ids.includes('role'));
  const offered = actions.filter((a) => !a.blocked).map((a) => a.id);
  assert.ok(!offered.includes('disable'));
  assert.ok(!offered.includes('enable'));
});

test('disable/enable are mutually exclusive by account state', () => {
  const active = userRowActions(other(), ME).map((a) => a.id);
  assert.ok(active.includes('disable'));
  assert.ok(!active.includes('enable'));
  const disabled = userRowActions(other({ disabled: true }), ME).map((a) => a.id);
  assert.ok(disabled.includes('enable'));
  assert.ok(!disabled.includes('disable'));
});

test('every destructive action carries danger + confirm text', () => {
  for (const a of userRowActions(other(), ME)) {
    if (a.danger) assert.ok(a.confirmBody, `${a.id} needs confirm copy`);
  }
});

test('an administrator is offered no way to replace somebody else\'s authenticator', () => {
  // Review 2026-11-10 (H1): the owner replaces it with a recovery code; the
  // server operator recovers an account that has lost everything.
  for (const user of [other(), other({ disabled: true }), other({ role: 'admin' }), other({ id: ME, role: 'admin' })]) {
    const ids = userRowActions(user, ME).map((a) => a.id);
    assert.equal(ids.some((id) => /totp|2fa|authenticator|factor/i.test(id)), false, ids.join(','));
    assert.deepEqual(ids.filter((id) => !['role', 'disable', 'enable', 'revoke-sessions', 'reset-link'].includes(id)), []);
  }
  const link = userRowActions(other(), ME).find((a) => a.id === 'reset-link');
  assert.match(link.confirmBody, /only works together with the person's own authenticator code or one of their recovery codes/);
  assert.match(link.confirmBody, /access history with your name/);
});

test('health rows say in words when something is sent to another machine unencrypted', () => {
  const quiet = healthRows({ db: 'ok', disk_free_mb: 20480, gate: 'ok', litsearch: 'ok', transport: { encrypted: true, warnings: [] } });
  const net = quiet.find((r) => r.label === 'Network encryption');
  assert.deepEqual([net.value, net.tone], ['encrypted', 'pass']);
  assert.equal(quiet.some((r) => r.label === 'Warning'), false);
  const sentence = 'The model gateway (BALM_AI_BASE) is reached over plain http at gate.example.test:4000: what BALM sends there is not encrypted on the network.';
  const loud = healthRows({ db: 'ok', disk_free_mb: 20480, gate: 'ok', litsearch: 'ok', transport: { encrypted: false, warnings: [sentence] } });
  const bad = loud.find((r) => r.label === 'Network encryption');
  assert.deepEqual([bad.value, bad.tone], ['NOT encrypted', 'fail']);
  assert.deepEqual(loud.filter((r) => r.label === 'Warning').map((r) => [r.value, r.tone]), [[sentence, null]]);
  // an older server that does not report it: no row, no guess
  assert.equal(healthRows({ db: 'ok', gate: 'ok', litsearch: 'ok' }).some((r) => r.label === 'Network encryption'), false);
});

test('invite status machine: open, used, revoked, expired (deterministic now)', () => {
  const now = '2026-11-07T12:00:00Z';
  assert.equal(inviteStatus({ used: false, revoked: false, expires: '2026-11-08T12:00:00Z' }, now), 'open');
  assert.equal(inviteStatus({ used: false, revoked: false, expires: '2026-11-06T12:00:00Z' }, now), 'expired');
  assert.equal(inviteStatus({ used: true, revoked: false, expires: '2026-11-08T12:00:00Z' }, now), 'used');
  assert.equal(inviteStatus({ used: false, revoked: true, expires: '2026-11-08T12:00:00Z' }, now), 'revoked');
  assert.equal(inviteStatus(null), 'unknown');
});

test('anchor mode/status badges get the right tones', () => {
  const tones = (a) => anchorBadges(a).map((b) => `${b.text}:${b.tone}`);
  assert.deepEqual(tones({ mode: 'prepare', status: 'prepared' }), ['prepare:hold', 'prepared:hold']);
  assert.deepEqual(tones({ mode: 'testnet', status: 'broadcast' }), ['testnet:run', 'broadcast:pass']);
  assert.deepEqual(tones({ mode: 'mainnet', status: 'failed' }), ['mainnet:pass', 'failed:fail']);
  assert.deepEqual(anchorBadges(null), []);
});

test('health rows map states to pass/hold/fail tones', () => {
  const rows = healthRows({
    db: 'ok', disk_free_mb: 20480, gate: 'ok', litsearch: 'down',
    anchor: { mode: 'testnet', latest: { id: 3, to_seq: 90, status: 'broadcast' } },
  });
  const by = Object.fromEntries(rows.map((r) => [r.label, r]));
  assert.equal(by['Database'].tone, 'pass');
  assert.equal(by['Disk free'].tone, 'pass');
  assert.equal(by['AI gate'].tone, 'pass');
  assert.equal(by['Literature'].tone, 'hold');
  assert.equal(by['Anchor mode'].tone, 'hold');
  assert.ok(by['Last anchor'].value.includes('#3'));
  assert.deepEqual(healthRows(null), []);
});

test('low disk is a hold, refused gate is a fail', () => {
  const by = Object.fromEntries(healthRows({ db: 'error', disk_free_mb: 100, gate: 'refused' }).map((r) => [r.label, r]));
  assert.equal(by['Database'].tone, 'fail');
  assert.equal(by['Disk free'].tone, 'hold');
  assert.equal(by['AI gate'].tone, 'fail');
});

test('card offering checkbox universe is the §8 set', () => {
  assert.deepEqual(KNOWN_CARDS, ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account']);
});

test('invite validation is shared with the account page module', () => {
  assert.equal(typeof validateInvite, 'function');
  assert.equal(validateInvite({ email: 'x@y.zz', role: 'member' }).ok, true);
  assert.equal(validateInvite({ email: 'bad', role: 'member' }).ok, false);
});
