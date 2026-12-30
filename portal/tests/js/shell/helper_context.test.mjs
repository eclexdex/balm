/* W1/W2 shell lane: the contextual Helper sidebar — the current lane, its allowed
 * actions, and the explicit "Ask about this area" button that retrieves evidence
 * from /api/ask/cortex. Synthetic data; the button is the only way a call happens. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom } from '../kit/domstub.mjs';
import { createHelper } from '../../../static/shell/helper.js';

const flush = async (n = 5) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };

const CORTEX_OK = {
  mode: 'records',
  sources: [
    { key: 'S1', ref: 'f1', card: 'labs', kind: 'record', title: 'Hemoglobin A1c', date: '2026-10-01',
      href: '/app/labs#open=fact:f1', excerpt: 'Hemoglobin A1c 7.4 %' },
  ],
};

function setup(path = '/app/labs', routes = {}, extra = {}) {
  const doc = installDom();
  const calls = [];
  const navs = [];
  const api = async (p, opts = {}) => {
    calls.push({ path: p, method: opts.method || 'GET', body: opts.body });
    const r = routes[`${opts.method || 'GET'} ${p}`];
    if (r instanceof Error) throw r;
    return typeof r === 'function' ? r(opts) : (r === undefined ? {} : r);
  };
  const helper = createHelper({
    api, nav: (x) => navs.push(x), getPage: () => ({ path, title: 'Labs' }), doc, ...extra,
  });
  doc.body.appendChild(helper.root);
  return { doc, helper, calls, navs };
}

test('opening the helper shows the current area and its relevant actions — and calls nothing new', async () => {
  const { helper, calls, navs } = setup('/app/labs');
  helper.open();
  const ctx = helper.panel.querySelector('.helper-context');
  assert.ok(ctx, 'the contextual sidebar is part of the panel');
  assert.match(ctx.textContent, /Labs/, 'names the current area');
  assert.equal(calls.filter((c) => c.path === '/api/ask/cortex').length, 0, 'no implicit retrieval');
  const acts = ctx.querySelectorAll('.helper-context-action');
  assert.ok(acts.length >= 1, 'relevant actions are real buttons');
  for (const b of acts) assert.equal(b.tagName, 'BUTTON');
  acts[0].click();
  assert.ok(navs.length === 1 && navs[0].startsWith('/'), 'an action navigates when pressed, through the shell router');
});

test('"Ask about this area" POSTs the question and card to /api/ask/cortex only when pressed', async () => {
  const { helper, calls } = setup('/app/labs', { 'POST /api/ask/cortex': CORTEX_OK });
  helper.open();
  const ctx = helper.panel.querySelector('.helper-context');
  const askBtn = ctx.querySelector('.helper-ask-area');
  assert.ok(askBtn, 'labs is an eligible evidence lane');
  assert.equal(calls.filter((c) => c.path === '/api/ask/cortex').length, 0, 'nothing before the press');
  ctx.querySelector('.helper-ask-text').value = 'What do my labs show?';
  askBtn.click();
  await flush();
  const sent = calls.find((c) => c.path === '/api/ask/cortex' && c.method === 'POST');
  assert.deepEqual(sent.body, { q: 'What do my labs show?', card: 'labs' });
  const list = helper.panel.querySelector('.helper-cortex-sources');
  assert.ok(list, 'inspectable sources render alongside the helper');
  assert.match(list.textContent, /Hemoglobin A1c/);
  assert.match(list.textContent, /7\.4 %/, 'the actual source words show');
  assert.match(list.textContent, /2026-10-01/);
});

test('a returned source link opens through the shell; foreign or absent hrefs are never links', async () => {
  const { helper, navs } = setup('/app/labs', { 'POST /api/ask/cortex': { mode: 'mixed', sources: [
    { key: 'S1', card: 'labs', kind: 'record', title: 'Internal', href: '/app/labs#open=fact:f1', excerpt: 'ok' },
    { key: 'S2', card: 'labs', kind: 'paper', title: 'Foreign', href: 'https://elsewhere.example/x', excerpt: 'no' },
    { key: 'S3', card: 'labs', kind: 'note', title: 'No link', excerpt: 'text' },
  ] } });
  helper.open();
  helper.panel.querySelector('.helper-context .helper-ask-text').value = 'what shows here?';
  helper.panel.querySelector('.helper-context .helper-ask-area').click();
  await flush();
  const list = helper.panel.querySelector('.helper-cortex-sources');
  const linkbtns = list.querySelectorAll('button');
  assert.ok([...linkbtns].some((b) => b.textContent.includes('Internal')));
  assert.ok(![...linkbtns].some((b) => b.textContent.includes('Foreign')), 'foreign hrefs are not links');
  assert.equal(list.querySelectorAll('[href]').length, 0, 'no raw href attributes at all');
  const internal = [...linkbtns].find((b) => b.textContent.includes('Internal'));
  internal.click();
  assert.deepEqual(navs, ['/app/labs#open=fact:f1']);
  assert.match(list.textContent, /No link/, 'a linkless source is still shown as text');
});

test('lanes that may not be asked do not offer the button, and nothing reaches the cortex route', async () => {
  for (const path of ['/app/trials', '/home', '/app/proof', '/app/account']) {
    const { helper, calls } = setup(path);
    helper.open();
    const ctx = helper.panel.querySelector('.helper-context');
    assert.ok(ctx, `${path} still shows the context area`);
    assert.equal(ctx.querySelector('.helper-ask-area'), null, path);
    const text = ctx.querySelector('.helper-ask-text');
    if (text) text.value = 'anything';
    for (const b of ctx.querySelectorAll('button')) b.click();
    await flush();
    assert.equal(calls.filter((c) => c.path === '/api/ask/cortex').length, 0, path);
  }
});

test('an empty question asks nothing; a failed retrieval says so honestly and the button works again', async () => {
  const { helper, calls } = setup('/app/labs', { 'POST /api/ask/cortex': new Error('down') });
  helper.open();
  const ctx = helper.panel.querySelector('.helper-context');
  ctx.querySelector('.helper-ask-area').click();
  await flush();
  assert.equal(calls.filter((c) => c.path === '/api/ask/cortex').length, 0, 'an empty question is not sent');
  ctx.querySelector('.helper-ask-text').value = 'Any news?';
  ctx.querySelector('.helper-ask-area').click();
  await flush();
  const status = ctx.querySelector('.helper-ask-status');
  assert.ok(status && /could not|try again/i.test(status.textContent), 'honest failure copy');
  const btn = ctx.querySelector('.helper-ask-area');
  assert.equal(btn.hasAttribute('disabled'), false, 'usable again');
});

test('the lane comes from the page path, not from anything typed; the card field always matches it', async () => {
  const { helper, calls } = setup('/app/imaging', { 'POST /api/ask/cortex': CORTEX_OK });
  helper.open();
  const ctx = helper.panel.querySelector('.helper-context');
  ctx.querySelector('.helper-ask-text').value = '  show my scans  ';
  ctx.querySelector('.helper-ask-area').click();
  await flush();
  const sent = calls.find((c) => c.path === '/api/ask/cortex');
  assert.equal(sent.body.card, 'imaging');
  assert.equal(sent.body.q, 'show my scans', 'trimmed, never empty-padded');
});

test('switching cards with sidebar open cancels and clears old evidence', async () => {
  let page={path:'/app/labs',title:'Labs'}, release, signal;
  const {helper} = setup(page.path, {'POST /api/ask/cortex': opts=>new Promise(done=>{release=done;signal=opts.signal;})}, {getPage:()=>page});
  helper.open();
  helper.panel.querySelector('.helper-ask-text').value='My labs';
  helper.panel.querySelector('.helper-ask-area').click();
  page={path:'/app/visit',title:'Visits'};
  helper.refreshArea();
  assert.ok(signal.aborted);
  release(CORTEX_OK); await flush();
  assert.ok(helper.panel.querySelector('.helper-context').textContent.includes('Visits'));
  assert.ok(!helper.panel.textContent.includes('Hemoglobin'));
  helper.close();helper.destroy();
});

test('destroy takes the helper and its context area away', () => {
  const { helper, doc } = setup('/app/labs');
  helper.open();
  assert.ok(doc.body.querySelector('#balm-helper') || doc.body.querySelector('.balm-helper'));
  helper.destroy();
  assert.equal(doc.body.querySelector('#balm-helper'), null);
});

test('CSS ships for the context sidebar with 44px controls', () => {
  const css = readFileSync(fileURLToPath(new URL('../../../static/shell/helper.css', import.meta.url)), 'utf8');
  assert.match(css, /\.helper-context/);
  assert.match(css, /\.helper-ask-area/);
  assert.match(css, /44px/);
});
