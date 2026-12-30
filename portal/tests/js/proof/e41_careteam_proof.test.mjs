/* Bug hunt of 24 November 2026, group careteam-proof (ERRATA E41): the Proof
 * page. Each test failed on a2a8009. Synthetic data only.
 * Run: node --test tests/js/proof/e41_careteam_proof.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { h, ui } from '../../../static/kit/balm.js';
import { anchorStatusChip, anchorsIntro } from '../../../static/lanes/proof/model.js';

installDom();
const page = (await import('../../../static/lanes/proof/page.js')).default;

const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

function findByText(root, re) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.nodeType === 3 && re.test(n.data)) out.push(n.parentNode);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(root);
  return out;
}
function buttons(root, label) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'BUTTON' && (n.textContent || '') === label) out.push(n);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(root);
  return out;
}

// the exact key set GET /api/proof/admin/chain returns
const ADMIN_CHAIN = {
  ok: true, checked: 30, first_bad_seq: null, last_seq: 30, mode: 'prepare',
  anchors: [
    { id: 2, from_seq: 11, to_seq: 29, root_hex: 'f'.repeat(64), status: 'prepared',
      txid: null, mode: 'prepare', created: '2026-11-24T10:00:00Z' },
    { id: 1, from_seq: 1, to_seq: 10, root_hex: 'e'.repeat(64), status: 'prepared',
      txid: null, mode: 'prepare', created: '2026-11-23T10:00:00Z' },
  ],
};
const FAILED_PACK = {
  job_id: 'j_failed1', status: 'failed', progress: 30, stage: 'collecting',
  created: '2026-11-20T10:00:00Z', updated: '2026-11-20T10:00:01Z',
  error: 'PackTooLarge', downloaded: false, available: null, result: null, download_href: null,
};
const prepareAnchors = (devMode) => ({
  available: true, mode: 'prepare', dev_mode: devMode, my_events: 3, covered: 2,
  pending: 1, last_anchored_to_seq: 10,
  checkpoints: [{ id: 1, from_seq: 1, to_seq: 10, root_hex: 'f'.repeat(64),
    payload_hex: 'ab'.repeat(45), mode: 'prepare', status: 'prepared', txid: null,
    created: '2026-11-07T02:00:00Z', my_events: 2, my_first_seq: 4, my_last_seq: 9,
    my_provable_seqs: [4, 9] }],
});

function ctxFor({ role = 'member', anchors = prepareAnchors(false), packs = [] } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path.startsWith('/api/proof/audit')) {
      return { events: [], has_more: false, next_before: null,
               chain: { ok: true, checked: 0, links: 0, gaps: 0, first_bad_seq: null }, total: 0 };
    }
    if (path === '/api/proof/anchors') return anchors;
    if (path === '/api/proof/records') return { records: [], count: 0 };
    if (path === '/api/proof/packs') return { packs, count: packs.length };
    if (path === '/api/proof/admin/chain') return ADMIN_CHAIN;
    const e = new Error('not_found'); e.code = 'not_found'; e.status = 404; throw e;
  };
  return { ctx: { api, h, ui, user: { id: 'u1', role }, route: '/app/proof', params: {}, nav() {} },
           calls };
}

/* ------------------------------------------------------ admin-strip-no-last-anchor */
test('the admin strip shows how far the latest anchor reaches', async () => {
  const { ctx } = ctxFor({ role: 'admin' });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  assert.equal(findByText(target, /All accounts: log intact/).length, 1);
  assert.equal(findByText(target, /latest anchor covers up to entry #29/).length, 1);
  assert.equal(findByText(target, /latest anchor covers up to entry #10/).length, 0);
  page.unmount();
});

/* ---------------------------------------------------- failed-packs-never-removable */
test('a pack that could not be built can be taken off the list', async () => {
  const { ctx, calls } = ctxFor({ packs: [FAILED_PACK] });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  buttons(target, 'Evidence pack')[0].click();
  await sleep(5);
  assert.equal(findByText(target, /could not be built/).length, 1);
  const remove = buttons(target, 'Remove');
  assert.equal(remove.length, 1);
  assert.equal(buttons(target, 'Delete this pack').length, 0, 'there is no zip to delete');
  remove[0].click();
  await sleep(5);
  assert.equal(findByText(target, /could not be built/).length, 0);
  assert.ok(!calls.some((c) => c.opts.method === 'DELETE'), 'nothing to erase on the server');
  page.unmount();
});

/* ------------------------------------------------ prepare-only-promises-publishing */
test('a server that only prepares anchors promises no publishing', async () => {
  for (const devMode of [false, true]) {
    const { ctx } = ctxFor({ anchors: prepareAnchors(devMode) });
    const target = new StubNode('div');
    await page.mount(target, ctx);
    buttons(target, 'Anchor proofs')[0].click();
    const text = target.textContent;
    assert.ok(!/publishes it/.test(text), 'the intro does not say BALM publishes anchors');
    assert.ok(!/including the people who run this server/.test(text));
    assert.ok(/prove nothing to someone outside BALM/.test(text));
    assert.ok(!/not published yet/.test(text), 'a prepared anchor is never published later');
    assert.ok(!/On a live server every anchor carries/.test(text));
    assert.equal(findByText(target, /^Kept on this server — not published$/).length, 1);
    page.unmount();
  }
});

test('a server that publishes its anchors still says so', async () => {
  const anchors = { ...prepareAnchors(false), mode: 'mainnet' };
  anchors.checkpoints = [{ ...anchors.checkpoints[0], mode: 'mainnet', status: 'broadcast',
    txid: 'a'.repeat(64) }];
  const { ctx } = ctxFor({ anchors });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  assert.ok(findByText(target, /An anchor is a public timestamp/).length);
  assert.ok(findByText(target, /^Published — transaction aaaaaaaaaa…$/).length);
  page.unmount();
});

test('the anchor words follow the mode', () => {
  assert.deepEqual(anchorStatusChip('prepared', null, 'prepare'),
    { text: 'Kept on this server — not published', tone: 'hold' });
  assert.equal(anchorStatusChip('prepared', null, 'mainnet').text, 'Made on this server — not published yet');
  assert.match(anchorsIntro({ mode: 'prepare' }), /prove nothing to someone outside BALM/);
  assert.match(anchorsIntro(null), /prove nothing to someone outside BALM/, 'unknown: promise nothing');
  assert.match(anchorsIntro({ mode: 'testnet' }), /public timestamp/);
  assert.match(anchorsIntro({ mode: 'mainnet' }), /public timestamp/);
});
