/* Bug hunt of 24 November 2026, group careteam-proof (ERRATA E41): a Care team
 * pack says what it holds, an empty one is never offered for download, and
 * "nothing to put in a pack" is said in words. Each test failed on a2a8009.
 * Synthetic data only. Run: node --test tests/js/careteam/e41_careteam_proof.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';
import { packHint, packHolds } from '../../../static/lanes/careteam/model.js';

installDom();
const page = (await import('../../../static/lanes/careteam/page.js')).default;

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));

const PEOPLE = [{ id: 'p1', name: 'Dr. Synthetic Kidney', role: 'specialist', org: '',
  notes: '', n_allows: 1, n_active_allows: 1 }];
const ALLOWS = [{ id: 'g1', person_id: 'p1', scope: { kind: 'class', cls: 'labs' },
  allowed_on: '2026-11-01', expires_on: '2099-01-01', revoked: false, revoked_at: null,
  note: '', status: 'active', days_left: 9000 }];
const EMPTY = { id: 'k1', allow_id: 'g1', person_id: 'p1', status: 'ready', job_id: 'j1',
  created: '2026-11-24T10:00:00+00:00', delivered_at: null,
  download_href: '/api/proof/packs/j1?download=1', n_files: 0, total_bytes: 0,
  includes_activity_log: false };
const FULL = { id: 'k2', allow_id: 'g1', person_id: 'p1', status: 'ready', job_id: 'j2',
  created: '2026-11-23T10:00:00+00:00', delivered_at: null,
  download_href: '/api/proof/packs/j2?download=1', n_files: 2, total_bytes: 2048,
  includes_activity_log: false };

function ctxFor({ packs = [EMPTY, FULL], prepared = null } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/case/cases') return { cases: [], count: 0 };
    if (path === '/api/careteam/people') return { people: PEOPLE, count: 1 };
    if (path === '/api/careteam/allows') return { allows: ALLOWS, count: 1 };
    if (path === '/api/careteam/packs') return { packs, count: packs.length };
    if (path === '/api/careteam/summary') {
      return { people: 1, allows_active: 1, allows_expiring: 0, packs_pending: 0,
               packs_ready: packs.length, packs_delivered: 0 };
    }
    if (path === '/api/careteam/allows/g1/packs' && opts.method === 'POST') return prepared;
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, upload: () => {}, nav: () => {}, user: { display_name: 'Syn' },
                  route: 'lane', params: {} }, calls };
}

test('packHolds says what a built pack holds, and that typed-in results are not in it', () => {
  assert.equal(packHolds({ status: 'ready', n_files: 2, includes_activity_log: false }),
    'It holds 2 stored files. Only stored files go in a pack, not results or notes you typed in.');
  assert.equal(packHolds({ status: 'ready', n_files: 1, includes_activity_log: true }),
    'It holds 1 stored file and your activity log. Only stored files go in a pack, not results or notes you typed in.');
  assert.equal(packHolds({ status: 'ready', n_files: 0, includes_activity_log: true }),
    'It holds your activity log. Only stored files go in a pack, not results or notes you typed in.');
  assert.equal(packHolds({ status: 'ready', download_href: '/x' }), '', 'a pack built before BALM said');
  assert.equal(packHolds({ status: 'pending', job_id: 'j1' }), '');
  assert.equal(packHolds(EMPTY), '', 'an empty pack is said by its hint');
});

test('an empty pack is called empty and is not offered to hand over', () => {
  assert.match(packHint(EMPTY), /^This pack is empty: there was no stored file to put in it/);
  assert.ok(!/Download it/.test(packHint(EMPTY)));
  assert.match(packHint(FULL), /Download it \(the link works once\)/);
});

test('the pack rows say what each pack holds; an empty one has no download link', async () => {
  const { ctx } = ctxFor();
  const target = new StubNode('div');
  await page.mount(target, ctx);
  const rows = target.querySelectorAll('.ct-pack');
  assert.equal(rows.length, 2);
  const [empty, full] = rows;
  assert.ok(empty.textContent.includes('This pack is empty'));
  assert.equal(empty.querySelectorAll('a.ct-download').length, 0);
  assert.ok(full.textContent.includes('It holds 2 stored files.'));
  assert.equal(full.querySelectorAll('a.ct-download').length, 1);
  for (const word of ['pending', 'grant', 'allow_id', 'allow row', 'scope', 'proof lane', 'ledger']) {
    assert.ok(!target.textContent.includes(word), `page says "${word}"`);
  }
  page.unmount();
});

test('preparing a pack when there is no stored file says so', async () => {
  const prepared = {
    pack: { id: 'k9', allow_id: 'g1', status: 'pending', job_id: null,
            created: '2026-11-24T11:00:00+00:00', delivered_at: null },
    proof_lane: false, empty: true, hint: 'No stored file matches this permission.',
  };
  const { ctx } = ctxFor({ packs: [], prepared });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  const tones = [];
  const orig = ui.toast;
  ui.toast = (text, tone) => { tones.push({ text, tone }); };
  try {
    target.querySelectorAll('button').find((b) => b.textContent === 'Prepare a records pack')
      .dispatch('click');
    await tick();
  } finally { ui.toast = orig; }
  assert.equal(tones.length, 1);
  assert.equal(tones[0].tone, 'hold');
  assert.match(tones[0].text, /^Nothing to put in a pack: there is no stored file on that card/);
  assert.match(tones[0].text, /not results or notes you typed in/);
  page.unmount();
});
