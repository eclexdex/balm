import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom, StubNode } from '../js/kit/domstub.mjs';
import casePage from '../../static/lanes/case/page.js';
import visitPage from '../../static/lanes/visit/page.js';
import teamPage from '../../static/lanes/careteam/page.js';

// The supplied file must come from test_journey_api against the real prod/full18 app.
// This is shape/escaping replay into actual UI modules, NOT native-browser evidence.
//
// How it is run: tests/specialist_advocacy/test_journey_api.py
// (replay_payload_in_ui, at the end of the owned journey test) writes what the
// real API returned for its synthetic journey to a file, starts
//   node --test tests/specialist_advocacy/api_payload.test.mjs
// with ADVOCACY_UI_PAYLOAD naming that file, and requires that nothing was
// skipped. A plain `node --test` has no such file. There is still no fabricated
// fallback: without it every test here is skipped with the reason below.
const payloadPath = process.env.ADVOCACY_UI_PAYLOAD;
const skip = payloadPath ? false
  : 'needs ADVOCACY_UI_PAYLOAD (a real synthetic API payload): run tests/specialist_advocacy/test_journey_api.py';
const payload = payloadPath ? JSON.parse(readFileSync(payloadPath, 'utf8')) : null;
const flush = async () => { for (let n = 0; n < 8; n += 1) await new Promise(resolve => setImmediate(resolve)); };
const button = (root, label) => root.querySelectorAll('button').find(b => b.textContent === label);
let page;
afterEach(() => { if (page) page.unmount(); page = null; });
const noWrites = async () => { throw new Error('read-only API payload replay cannot acknowledge a write'); };
function strictDom() {
  installDom();
  const target = new StubNode('div');
  document.body.appendChild(target);
  const original = document.createElement.bind(document);
  document.createElement = tag => {
    const node = original(tag);
    Object.defineProperty(node, 'innerHTML', { set() { throw new Error('unsafe innerHTML write'); } });
    return node;
  };
  return target;
}

test('real prod case payload: saved source-backed question/next action and hostile title stay text', { skip }, async () => {
  const target = strictDom();
  page = casePage;
  await page.mount(target, { api: async (path, opts = {}) => {
    if (opts.method) return noWrites();
    if (path === '/api/case/cases') return payload.caseList;
    if (path === `/api/case/cases/${payload.caseDetail.case.id}`) return payload.caseDetail;
    throw new Error('unexpected API read');
  } });
  button(target, 'Open this case').click(); await flush();
  assert.ok(target.textContent.includes('<script>alert("SYNTHETIC-ADVOCACY-ONLY")</script>'));
  assert.equal(target.querySelectorAll('script').length, 0);
  const saved = target.querySelectorAll('.case-sheet-art').find(node => !node.hasAttribute('data-preview'));
  for (const line of [...payload.caseDetail.sheet.payload.questions, ...payload.caseDetail.sheet.payload.next_steps]) assert.ok(saved.textContent.includes(line));
  assert.ok(target.textContent.includes('released'));
});

test('real prod visit payload: edit/save affordance and persisted follow-up render without inventing reminders', { skip }, async () => {
  const target = strictDom();
  page = visitPage;
  await page.mount(target, { api: async (path, opts = {}) => {
    if (opts.method) return noWrites();
    if (path === '/api/visit/visits') return payload.visitList;
    if (path === '/api/visit/summary') return payload.visitSummary;
    if (path === `/api/visit/visits/${payload.visitDetail.visit.id}`) return payload.visitDetail;
    throw new Error('unexpected API read');
  } });
  target.querySelector('.v-row').click(); await flush();
  assert.ok(target.textContent.includes(payload.visitDetail.followups[0].text));
  button(target, 'Edit').click(); await flush();
  assert.ok(button(target, 'Save changes'));
  assert.ok(target.querySelector('.v-summary-in').textContent.includes('DRAFT'));
});

test('real prod careteam ledger: revoked allow/delivery history and hostile contact notes remain text', { skip }, async () => {
  const target = strictDom();
  page = teamPage;
  await page.mount(target, { api: async (path, opts = {}) => {
    if (opts.method) return noWrites();
    const reads = { '/api/careteam/people': payload.people, '/api/careteam/allows': payload.allows,
      '/api/careteam/packs': payload.packs, '/api/careteam/summary': payload.teamSummary };
    assert.ok(Object.hasOwn(reads, path));
    return reads[path];
  } });
  // a revoked permission reads "Withdrawn" since the 2026-11-09 wording pass (it read "revoked")
  assert.equal(payload.allows.allows.filter(g => g.status === 'revoked').length, 1, 'the journey revoked its one allow');
  assert.ok(target.textContent.includes('Withdrawn on '));
  assert.ok(!target.textContent.includes('revoked'), 'no raw status word on screen');
  assert.ok(target.textContent.includes('Synthetic human recorded a handover'));
  assert.ok(target.textContent.includes('<script>alert("SYNTHETIC-ADVOCACY-ONLY")</script>'));
  assert.equal(target.querySelectorAll('script').length, 0);
  // nothing more can be shared under a withdrawn permission (the button was "Prepare share pack")
  const offers = target.querySelectorAll('button').map(b => b.textContent);
  assert.equal(offers.filter(text => /prepare/i.test(text)).length, 0);
  assert.equal(offers.filter(text => text === 'Withdraw').length, 0);
});
