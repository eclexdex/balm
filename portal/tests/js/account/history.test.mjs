/* Access-history rendering: groups, filters, actor labels, proof states. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './dom.mjs';

installDom();
const page = await import('../../../static/lanes/account/page.js');
const { historyListEl, historyEventEl, proofResultEl, actorLabel, shortHash, ANCHOR_EXPLAINER } = page;

function ev(seq, over = {}) {
  return {
    type: 'event', seq, ts: '2026-11-07T02:03:04', action: 'imaging.view',
    label: 'Imaging · view', category: 'imaging',
    actor: { kind: 'clinician', display: 'Dr. Synthetic', role: 'clinician' },
    target_type: 'study', target_id: 'st_' + 'a1'.repeat(8), meta: {},
    hash: 'f'.repeat(64), proof_href: `/api/account/history/${seq}/proof`,
    ...over,
  };
}

test('event rows show who, what, when, seq and a proof button', () => {
  const el = historyEventEl(ev(42));
  assert.equal(el.getAttribute('data-seq'), '42');
  assert.equal(el.textContent.includes('Dr. Synthetic (clinician)'), true);
  assert.equal(el.textContent.includes('Imaging · view'), true);
  assert.equal(el.textContent.includes('#42'), true);
  const btn = el.querySelector('[data-proof]');
  assert.equal(btn.getAttribute('data-proof'), '42');
});

test('own actions render muted — others stand out', () => {
  const own = historyEventEl(ev(1, { actor: { kind: 'self', display: 'You', role: 'self' } }));
  const who = own.querySelector('.ev-head span');
  assert.equal(who.getAttribute('class'), 'muted');
  assert.equal(who.textContent, 'You');
});

test('hostile strings stay inert (textContent only)', () => {
  const el = historyEventEl(ev(7, { label: '<script>alert(1)</script>', target_id: '<b>x</b>' }));
  assert.equal(el.querySelectorAll('script,b').length, 0);
  assert.equal(el.textContent.includes('<script>alert(1)</script>'), true);
});

test('collapsed groups keep their items behind a summary', () => {
  const group = {
    type: 'group', count: 4, from_ts: '2026-11-07T01:00:00', to_ts: '2026-11-07T02:00:00',
    items: [ev(1), ev(2), ev(3), ev(4)],
  };
  const el = historyListEl({ events: [group], page: {}, own_actions_collapsed: 4 });
  const details = el.querySelector('.ev-group');
  assert.ok(details);
  assert.equal(details.querySelectorAll('.ev').length, 4);
  assert.ok(details.textContent.includes('4 actions by you'));
});

test('mixed views render groups and singles side by side', () => {
  const group = { type: 'group', count: 3, from_ts: 'a', to_ts: 'b', items: [ev(1), ev(2), ev(3)] };
  const el = historyListEl({ events: [ev(9), group], page: { has_more: true, next_before_seq: 9 } });
  assert.equal(el.querySelectorAll('.ev').length, 4);
  assert.ok(el.textContent.includes('Older'));
});

test('empty view renders a friendly empty state', () => {
  const el = historyListEl({ events: [], page: {} });
  assert.ok(el.textContent.includes('Nothing to show'));
});

test('proof result: available proof shows root, steps, anchor and download link', () => {
  const el = proofResultEl({
    seq: 12, available: true, audit_hash: 'ab'.repeat(32), root: 'cd'.repeat(32),
    path: ['e'.repeat(32), '0f'.repeat(32)],
    anchor: { id: 3, txid: 'ff'.repeat(32), mode: 'testnet', status: 'broadcast' },
  });
  assert.ok(el.textContent.includes('Inclusion proof'));
  assert.ok(el.textContent.includes('path steps  2'));
  const dl = Array.from(el.querySelectorAll('a'))
    .find((a) => a.getAttribute('href') === '/api/account/history/12/proof?download=1');
  assert.ok(dl, 'download link present');
});

test('proof result: not-anchored and not-installed are distinct visible states', () => {
  const notAnchored = proofResultEl({ available: false, reason: 'not_anchored_yet' });
  assert.ok(notAnchored.textContent.includes('not been folded into an anchor yet'));
  const noLane = proofResultEl({ available: false, reason: 'anchor_lane_not_installed' });
  assert.ok(noLane.textContent.includes('not installed'));
  assert.equal(noLane.querySelector('a'), null);
});

test('actor labels are human (system, deleted, roles)', () => {
  assert.equal(actorLabel({ kind: 'self', display: 'You', role: 'self' }), 'You');
  assert.equal(actorLabel({ kind: 'system', display: 'BALM system', role: 'system' }), 'BALM system');
  assert.equal(actorLabel({ kind: 'deleted', display: 'Deleted account', role: 'unknown' }), 'Deleted account');
  assert.equal(actorLabel({ kind: 'admin', display: 'Ops', role: 'admin' }), 'Ops (administrator)');
  assert.equal(actorLabel(null), 'Unknown');
});

test('hashes are shortened but recognisable', () => {
  assert.equal(shortHash('a'.repeat(64)), 'aaaaaaaa…aaaa');
  assert.equal(shortHash('short'), 'short');
  assert.equal(shortHash(''), '—');
});

test('the anchor explainer says what a proof does and does not prove', () => {
  const text = ANCHOR_EXPLAINER.join(' ').toLowerCase();
  assert.ok(text.includes('merkle'));
  assert.ok(text.includes('does not prove'));
  assert.ok(ANCHOR_EXPLAINER.length >= 3);
});

/* ---------------------------------------------- what an entry touched */
const RAW_TYPE = /\b[a-z]+_[a-z_]+\b|\blane\b|\bstudy\b|\bblob\b/;

test('an entry says what it touched in the server\'s plain words, never the type word or an id', () => {
  const cases = [
    [{ target_type: 'records_item', target_id: 'aa11bb22cc33dd44', target_words: 'a record' }, 'a record'],
    [{ target_type: 'advocacy_gap', target_id: 'ag_0123456789abcdef', target_words: 'a missing-record entry' }, 'a missing-record entry'],
    [{ target_type: 'lane', target_id: 'labs', target_words: 'the Labs card' }, 'the Labs card'],
    [{ target_type: 'study', target_id: 'st_' + 'a1'.repeat(8), target_words: 'a scan' }, 'a scan'],
  ];
  for (const [over, words] of cases) {
    const el = historyEventEl(ev(7, over));
    const touched = el.querySelector('.ev-touched');
    assert.equal(touched.textContent, words);
    assert.equal(touched.getAttribute('title'), 'What this action touched');
    const meta = el.querySelector('.ev-meta');
    // the small line under the entry: its number, what it touched, its fingerprint
    const said = meta.querySelectorAll('span').filter((s) => s !== touched && !s.getAttribute('class')?.includes('mono'));
    assert.deepEqual(said, []);
    const text = [meta.textContent, ...meta.querySelectorAll('span').map((s) => s.getAttribute('title') || '')].join(' ')
      .replace(String(ev(7).hash), '').replace(shortHash(ev(7).hash), '');
    assert.doesNotMatch(text, RAW_TYPE, `a type word under the entry: ${text}`);
    assert.ok(!text.includes(over.target_id) && !text.includes(shortHash(over.target_id)), 'no id of what it touched');
  }
});

test('an entry the server has no words for shows nothing about what it touched', () => {
  for (const over of [
    { target_type: 'brand_new_type', target_id: 'bn_0123456789abcdef', target_words: '' },
    { target_type: 'records_item', target_id: 'aa11bb22cc33dd44' },            // an older reply: no words sent
    { target_type: 'records_item', target_id: 'aa11bb22cc33dd44', target_words: '   ' },
    { target_type: 'records_item', target_id: 'aa11bb22cc33dd44', target_words: 42 },
    { target_type: null, target_id: null, target_words: '' },
  ]) {
    const el = historyEventEl(ev(8, over));
    assert.equal(el.querySelector('.ev-touched'), null);
    const meta = el.querySelector('.ev-meta').textContent;
    assert.ok(!meta.includes('records_item') && !meta.includes('brand_new_type'));
    assert.ok(!meta.includes('aa11bb22') && !meta.includes('bn_01234'));
    assert.match(meta, /^#8/, 'the entry number and the fingerprint are still there');
  }
});

test('what an entry touched is text, never markup', () => {
  const el = historyEventEl(ev(9, { target_words: '<img src=x onerror=alert(1)>' }));
  assert.equal(el.querySelectorAll('img').length, 0);
  assert.equal(el.querySelector('.ev-touched').textContent, '<img src=x onerror=alert(1)>');
});
