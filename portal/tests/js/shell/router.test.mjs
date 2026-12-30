/* Router resolution per CONTRACT §7. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resolveRoute, pathFor, normalizePath, safeNext, pageName, pageTitle, openTarget } from '../../../static/shell/router.mjs';

test('/home resolves to the shell home module', () => {
  const r = resolveRoute('/home');
  assert.equal(r.route, 'home');
  assert.equal(r.module, '/static/shell/home.js');
});

test('/ redirects to /home', () => {
  const r = resolveRoute('/');
  assert.equal(r.route, 'home');
  assert.equal(r.redirect, '/home');
});

test('/app/imaging resolves to the imaging lane module', () => {
  const r = resolveRoute('/app/imaging');
  assert.equal(r.route, 'lane');
  assert.equal(r.id, 'imaging');
  assert.equal(r.module, '/static/lanes/imaging/page.js');
});

test('/app/account resolves to the account lane module', () => {
  const r = resolveRoute('/app/account');
  assert.equal(r.module, '/static/lanes/account/page.js');
});

test('/admin resolves to the account admin module', () => {
  const r = resolveRoute('/admin');
  assert.equal(r.route, 'admin');
  assert.equal(r.module, '/static/lanes/account/admin.js');
});

test('every §8 card kind resolves', () => {
  for (const id of ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account', 'anchor']) {
    assert.equal(resolveRoute(`/app/${id}`).id, id);
  }
});

test('path traversal and bad lane ids are unknown, never a module path', () => {
  for (const bad of ['/app/../kit/balm.js', '/app/foo/bar', '/app/.hidden', '/app/UPPER', '/app/a_b', '/app/']) {
    const r = resolveRoute(bad);
    assert.equal(r.route, 'unknown', bad);
    assert.equal(r.module, null, bad);
  }
});

test('/login and valid /invite/<token> resolve as full-page routes', () => {
  assert.equal(resolveRoute('/login').route, 'login');
  const inv = resolveRoute('/invite/AbC123xyZ_9');
  assert.equal(inv.route, 'invite');
  assert.equal(inv.token, 'AbC123xyZ_9');
  assert.equal(inv.module, null);
  assert.equal(resolveRoute('/invite/short').route, 'unknown');
});

test('query strings and hashes are stripped; trailing slash normalized', () => {
  assert.equal(resolveRoute('/home?x=1#y').module, '/static/shell/home.js');
  assert.equal(resolveRoute('/app/labs/').module, '/static/lanes/labs/page.js');
  assert.equal(normalizePath('/a/b/'), '/a/b');
  assert.equal(normalizePath('/a?b=c'), '/a');
});

test('pathFor builds the canonical URLs', () => {
  assert.equal(pathFor('home'), '/home');
  assert.equal(pathFor('lane', 'imaging'), '/app/imaging');
  assert.equal(pathFor('card', 'labs'), '/app/labs');
  assert.equal(pathFor('admin'), '/admin');
  assert.equal(pathFor('login'), '/login');
});

test('/static/... and /api/... paths are not page routes', () => {
  assert.equal(resolveRoute('/static/kit/balm.css').route, 'unknown');
  assert.equal(resolveRoute('/api/home/cards').route, 'unknown');
});

/* ---------------- QA pass (2026-11-09): deep link through sign-in, page names ---------------- */

test('safeNext: only this site\'s own pages come back after sign-in', () => {
  assert.equal(safeNext('/app/labs'), '/app/labs');
  assert.equal(safeNext('/app/labs?analyte=ldl&then=2026'), '/app/labs?analyte=ldl&then=2026');
  assert.equal(safeNext('/app/labs/'), '/app/labs');
  assert.equal(safeNext('/app/lit-team'), '/app/lit-team');
  assert.equal(safeNext('/admin'), '/admin');
  assert.equal(safeNext('/home'), '/home');
  assert.equal(safeNext('/'), '/home');
  assert.equal(safeNext('/app/labs#frag'), '/app/labs');
  for (const bad of [null, undefined, 7, '', 'app/labs', 'https://evil.example/app/labs', '//evil.example/app/labs', '/\\evil.example',
    '/app/labs\\x', 'javascript:alert(1)', '/login', '/invite/abcdefgh', '/onboard', '/static/kit/balm.js', '/api/auth/session',
    '/app/Labs', '/app/../admin', '/app/labs x', '/app/labs\n', `/app/labs?${'x'.repeat(600)}`, '/nowhere']) {
    assert.equal(safeNext(bad), null, String(bad));
  }
});

test('page names come from the catalog titles, never from lane ids', () => {
  const titles = { visit: 'Visits', meds: 'Medications', trials: 'Trials', account: 'Account' };
  assert.equal(pageTitle(resolveRoute('/app/visit'), titles), 'BALM — Visits');
  assert.equal(pageTitle(resolveRoute('/app/meds'), titles), 'BALM — Medications');
  assert.equal(pageTitle(resolveRoute('/app/lit-team'), titles), 'BALM — Literature team');
  assert.equal(pageTitle(resolveRoute('/admin'), titles), 'BALM — Admin', '/admin is not "account"');
  assert.equal(pageTitle(resolveRoute('/home'), titles), 'BALM — Home');
  assert.equal(pageTitle(resolveRoute('/onboard'), titles), 'BALM — Getting started');
  assert.equal(pageTitle(resolveRoute('/nowhere'), titles), 'BALM — Page not found');
  // A card the catalog does not name gets a neutral word, not its id.
  assert.equal(pageName(resolveRoute('/app/future-lane'), titles), 'Card');
  assert.equal(pageName(resolveRoute('/app/visit'), null), 'Card');
  assert.equal(pageName(resolveRoute('/app/constructor'), titles), 'Card', 'prototype keys are not titles');
  assert.equal(pageName({ route: 'lane', id: 'visit' }, { visit: '  ' }), 'Card');
  assert.equal(pageName(null, titles), 'Page not found');
  for (const path of ['/app/visit', '/app/meds', '/app/trials', '/app/account']) {
    assert.equal(pageTitle(resolveRoute(path), titles).includes(resolveRoute(path).id), false, path);
  }
});

test('openTarget: the record a link asks a card to show', () => {
  // from the address bar's hash, from a whole link, or from the bare fragment
  assert.deepEqual(openTarget('#open=visit:v1'), { type: 'visit', id: 'v1' });
  assert.deepEqual(openTarget('/app/records#open=document:0a1b2c3d4e5f6a7b'), { type: 'document', id: '0a1b2c3d4e5f6a7b' });
  assert.deepEqual(openTarget('open=study:st_9f.2:x-1'), { type: 'study', id: 'st_9f.2:x-1' });
  // every kind the Ask card and the Cases card link to
  for (const [card, type] of [['visit', 'visit'], ['records', 'item'], ['records', 'document'], ['labs', 'report'],
    ['meds', 'med'], ['imaging', 'study'], ['case', 'case'], ['swarm', 'run']]) {
    const link = `/app/${card}#open=${type}:abc123`;
    assert.deepEqual(openTarget(link), { type, id: 'abc123' }, link);
    assert.equal(resolveRoute(link).module, `/static/lanes/${card}/page.js`, 'the link still resolves to the card');
  }
  // nothing, or not in that shape: no target (the card opens as usual)
  for (const none of ['', '#', null, undefined, '/app/visit', '#open=', '#open=visit', '#open=visit:', '#open=:v1',
    '#open=Visit:v1', '#open=visit:../x', '#open=visit:.', '#open=visit:..', '#open=visit:a/b', '#open=visit:a b',
    '#open=visit:<script>', '#other=visit:v1', '#open=visit:v1&x=1', `#open=visit:${'a'.repeat(81)}`,
    `#open=${'t'.repeat(33)}:v1`, '#open=1visit:v1']) {
    assert.equal(openTarget(none), null, String(none));
  }
  assert.deepEqual(openTarget(`#open=visit:${'a'.repeat(80)}`), { type: 'visit', id: 'a'.repeat(80) });
});
