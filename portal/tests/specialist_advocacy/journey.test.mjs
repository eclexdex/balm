import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../js/kit/domstub.mjs';
import casePage from '../../static/lanes/case/page.js';
import visitPage from '../../static/lanes/visit/page.js';
import teamPage from '../../static/lanes/careteam/page.js';

const flush = async () => { for (let i = 0; i < 8; i += 1) await new Promise(resolve => setImmediate(resolve)); };
const button = (root, label) => root.querySelectorAll('button').find(b => b.textContent === label);
const c = { id: 'synthetic-case', title: 'Synthetic Rowan agenda', status: 'active', created: '2026-11-01', updated: '2026-11-01' };
const sheet = { id: 'synthetic-sheet', version: 1, payload: { title: c.title, cited: [], uncited: [], missing: [], questions: [], next_steps: ['Ask whether the supplied source date needs correction.'], counts: {} } };
let mounted;
afterEach(() => { if (mounted) mounted.unmount(); mounted = null; });

async function openCase() {
  installDom();
  const writes = [];
  const target = new StubNode('div');
  const detail = { case: c, steps: [], notes: [], links: [], sheet, current_step: 8 };
  const ctx = { api: async (path, opts = {}) => {
    if (opts.method) { writes.push({ path, opts }); return {}; }
    if (path === '/api/case/cases') return { cases: [c] };
    if (path === '/api/case/cases/synthetic-case') return detail;
    throw new Error('unexpected API path');
  } };
  mounted = casePage;
  await casePage.mount(target, ctx);
  button(target, 'Open this case').click();
  await flush();
  return { target, writes };
}

for (const phrase of ['', 'share', ' SHARE ', 'I want help']) {
  test(`typed release gate rejects exact counterexample ${JSON.stringify(phrase)}`, async () => {
    const { target, writes } = await openCase();
    button(target, 'Release this sheet to share it').click();
    const input = target.querySelector('.release-phrase');
    input.value = phrase;
    input.dispatch('input');
    button(target, 'I am sharing this — release it').click();
    await flush();
    assert.equal(writes.length, 0, 'unconfirmed typing must never submit confirm:true');
    assert.ok(target.querySelector('.case-release-confirm'));
  });
}

test('exact SHARE human confirmation still submits once', async () => {
  const { target, writes } = await openCase();
  button(target, 'Release this sheet to share it').click();
  const input = target.querySelector('.release-phrase');
  input.value = 'SHARE'; input.dispatch('input');
  button(target, 'I am sharing this — release it').click();
  await flush();
  assert.equal(writes.length, 1);
  assert.deepEqual(writes[0].opts.body, { confirm: true });
});

test('saved canonical next_steps remain visible outside the editable preview', async () => {
  const { target } = await openCase();
  const saved = target.querySelectorAll('.case-sheet-art').find(a => !a.hasAttribute('data-preview'));
  assert.ok(saved);
  assert.ok(saved.textContent.includes(sheet.payload.next_steps[0]), 'server next_steps are not the JS preview alias');
});

test('visit edit opens populated editor rather than rerendering the detail panel', async () => {
  installDom();
  const v = { id: 'synthetic-visit', visit_date: '2026-11-01', facility: 'Synthetic clinic', summary: 'DRAFT request for supplied records' };
  const target = new StubNode('div');
  const ctx = { api: async path => {
    if (path === '/api/visit/visits') return { visits: [v], years: ['2026'] };
    if (path === '/api/visit/summary') return { visits: 1 };
    if (path === '/api/visit/visits/synthetic-visit') return { visit: v, followups: [], attachments: [] };
    throw new Error('unexpected visit API');
  } };
  mounted = visitPage;
  await visitPage.mount(target, ctx);
  target.querySelector('.v-row').click(); await flush();
  button(target, 'Edit').click(); await flush();
  assert.ok(button(target, 'Save changes'), 'editor must be reachable from existing visit');
  assert.ok(target.querySelector('.v-summary-in'));
});

// The page used to show the server's hint word for word, and before that a
// made-up "proof lane not connected". Since the 2026-11-09 wording pass the
// hint (written for engineers) stays off the screen and the page says the one
// thing that is true for every pack BALM cannot build: hand it over yourself.
test('unsupported scoped pack says in plain words that you hand it over, instead of pretending Proof is disconnected', async () => {
  installDom();
  const target = new StubNode('div');
  const person = { id: 'synthetic-person', name: 'Synthetic contact', role: 'other' };
  const allow = { id: 'synthetic-allow', person_id: person.id, scope: { kind: 'class', cls: 'meds' }, status: 'active', allowed_on: '2026-01-01', expires_on: '2099-12-31' };
  const posts = [];
  const ctx = { api: async (path, opts = {}) => {
    if (opts.method === 'POST') {
      posts.push(path);
      return { proof_lane: false, hint: 'This scope needs manual preparation; no job was started.' };
    }
    if (path === '/api/careteam/people') return { people: [person] };
    if (path === '/api/careteam/allows') return { allows: [allow] };
    if (path === '/api/careteam/packs') return { packs: [] };
    if (path === '/api/careteam/summary') return { people: 1 };
    throw new Error('unexpected careteam read');
  } };
  mounted = teamPage;
  await teamPage.mount(target, ctx);
  button(target, 'Prepare a records pack').click(); await flush();
  assert.deepEqual(posts, ['/api/careteam/allows/synthetic-allow/packs'], 'one request, for this permission');
  const said = document.body.textContent;
  assert.ok(said.includes('BALM cannot put this pack together automatically yet, so hand the records over yourself and record it here.'));
  assert.ok(!said.includes('The pack is being put together.'), 'never claims a pack is being built when no job was started');
  assert.ok(!/proof lane|not connected|no job was started/i.test(said), 'no engineering wording, and no claim that Proof is disconnected');
});
