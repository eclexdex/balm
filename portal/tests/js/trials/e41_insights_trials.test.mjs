/* E41 fixes on the Trials page (bug hunt of 24 November 2026), on the
 * browser-strict kit DOM stub. Every trial is synthetic.
 * Run: node --test tests/js/trials/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/trials/page.js')).default;

const A = { nct_id: 'NCT00000011', title: 'Synthetic study A of drug alpha', status: 'RECRUITING',
  phase: 'PHASE1', conditions: 'Synthetic tumour A', interventions: 'Drug: alpha' };
const B = { nct_id: 'NCT00000022', title: 'Synthetic study B of drug beta', status: 'RECRUITING',
  phase: 'PHASE3', conditions: 'Synthetic tumour B', interventions: 'Drug: beta' };

function deferred() { let resolve; let reject; const p = new Promise((a, b) => { resolve = a; reject = b; }); return { p, resolve, reject }; }
const tick = async (n = 6) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };

function makeCtx({ saved = [], gist, save, patch } = {}) {
  const calls = [];
  const state = { saved: saved.map((s) => ({ ...s })) };
  const api = async (path, o = {}) => {
    calls.push({ path, o });
    if (path === '/api/trials/meta') return { meta: { source: 'synthetic', as_of: '2026-11-20T08:00:00+00:00', count: 2, loaded: true }, stale: false };
    if (path === '/api/trials/facets') return { facets: { phase: [], status: [], conditions: [] } };
    if (path === '/api/case/cases') return { cases: [{ id: 'c-1', title: 'Synthetic case one' }] };
    if (path.startsWith('/api/trials/search')) return { trials: [A, B], total: 2, limit: 20, offset: 0, as_of: 'x', stale: false };
    if (path.startsWith('/api/trials/trial/')) {
      const nct = path.split('/').pop();
      const t = [A, B].find((x) => x.nct_id === nct);
      return { trial: t, gist: ['Conditions: ' + t.conditions], saved: state.saved.find((s) => s.nct_id === nct) || null, cases: [], as_of: 'x' };
    }
    if (path === '/api/trials/gist') return gist(o.body.nct_id);
    if (path === '/api/trials/saved' && o.method === 'POST') {
      if (save) return save(o.body, state);
      const s = { id: `s_${o.body.nct_id.slice(-2)}`, nct_id: o.body.nct_id, note: o.body.note, created: 'now', updated: 'now' };
      state.saved.unshift(s);
      return { saved: s };
    }
    if (path === '/api/trials/saved' && (!o.method || o.method === 'GET')) {
      return { saved: state.saved.map((s) => ({ ...s, trial: [A, B].find((x) => x.nct_id === s.nct_id), cases: s.cases || [], in_catalog: true })), count: state.saved.length };
    }
    if (path.startsWith('/api/trials/saved/') && path.endsWith('/case') && o.method === 'POST') {
      const id = path.split('/')[4];
      const s = state.saved.find((x) => x.id === id);
      s.cases = [...(s.cases || []), { id: 'l1', saved_id: id, case_id: o.body.case_id, label: o.body.label, created: 'now' }];
      return { case_link: s.cases[s.cases.length - 1] };
    }
    if (path.startsWith('/api/trials/saved/') && o.method === 'PATCH') {
      if (patch) return patch(path, o, state);
      const id = path.split('/').pop();
      const s = state.saved.find((x) => x.id === id);
      if (!s) { const e = new Error('no such saved trial'); e.status = 404; e.code = 'not_found'; throw e; }
      s.note = o.body.note;
      return { saved: s };
    }
    if (path.startsWith('/api/trials/saved/') && o.method === 'DELETE') {
      const id = path.split('/').pop();
      state.saved = state.saved.filter((x) => x.id !== id);
      return { deleted: id };
    }
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls, state };
}

async function mount(opts) {
  const made = makeCtx(opts);
  const target = new StubNode('div');
  const view = await page.mount(target, made.ctx);
  await tick();
  return { ...made, target, view };
}

const buttons = (root, text) => root.querySelectorAll('button').filter((b) => b.textContent.includes(text));
const typeInto = (ta, text) => { ta.value = text; ta.dispatch('input'); };

// ---------------------------------------------- 5. gist shown under another trial
test("trial A's AI summary never shows under trial B; the button is busy and sends one call", async () => {
  const pending = {};
  const posts = [];
  const { view } = await mount({ gist: (nct) => { posts.push(nct); pending[nct] = deferred(); return pending[nct].p; } });
  view.results.childNodes[0].click();                 // open A
  await tick();
  const ask = buttons(view.detailPanel, 'Ask the AI for a plain-language summary')[0];
  ask.click();
  await tick();
  const busy = buttons(view.detailPanel, 'Asking the AI')[0];
  assert.ok(busy && busy.hasAttribute('disabled'), 'the button says it is working');
  busy.click();
  ask.click();
  await tick();
  assert.deepEqual(posts, [A.nct_id], 'a second click sends no second AI call');
  view.results.childNodes[1].click();                 // open B while A's summary is coming
  await tick();
  const askB = buttons(view.detailPanel, 'Ask the AI for a plain-language summary')[0];
  assert.ok(askB && !askB.hasAttribute('disabled'), "B's own button is ready");
  pending[A.nct_id].resolve({ gist: 'GIST-OF-A', model: 'chat-model', nct_id: A.nct_id });
  await tick();
  assert.equal(view.detailPanel.querySelector('h2').textContent, B.title);
  assert.doesNotMatch(view.detailPanel.textContent, /GIST-OF-A/);
  // back on A, the summary that came for A is not lost: asking again is possible
  view.results.childNodes[0].click();
  await tick();
  assert.ok(buttons(view.detailPanel, 'Ask the AI for a plain-language summary')[0]);
  page.unmount();
});

// ---------------------------------------------- 9. double save
test('Save to my shortlist is busy while it saves: a double click saves once', async () => {
  const pend = deferred();
  const posts = [];
  const { view } = await mount({
    gist: () => ({}),
    save: (body, state) => { posts.push(body); return pend.p.then(() => {
      const s = { id: 's_11', nct_id: body.nct_id, note: body.note, created: 'now', updated: 'now' };
      state.saved.unshift(s); return { saved: s }; }); },
  });
  view.results.childNodes[0].click();
  await tick();
  const btn = buttons(view.detailPanel, 'Save to my shortlist')[0];
  btn.click();
  await tick();
  assert.ok(btn.hasAttribute('disabled'));
  btn.click();
  await tick();
  assert.equal(posts.length, 1);
  pend.resolve();
  await tick();
  assert.match(view.detailPanel.textContent, /On my shortlist/);
  page.unmount();
});

// ---------------------------------------------- 12. typed notes wiped
test('My shortlist: saving one row keeps what was typed in another, and says "Note saved."', async () => {
  const saved = [
    { id: 's_a', nct_id: A.nct_id, note: 'old note A', created: '2026-11-20T10:00:00+00:00', updated: 'x' },
    { id: 's_b', nct_id: B.nct_id, note: 'old note B', created: '2026-11-19T10:00:00+00:00', updated: 'x' },
  ];
  const { view, state } = await mount({ saved, gist: () => ({}) });
  view.tabMine.click();
  await tick();
  let tas = view.mineView.querySelectorAll('textarea');
  typeInto(tas[0], 'new note A');
  typeInto(tas[1], 'new note B, typed but not yet saved');
  buttons(view.mineView, 'Save note')[0].click();
  await tick();
  tas = view.mineView.querySelectorAll('textarea');
  assert.equal(state.saved.find((s) => s.id === 's_a').note, 'new note A');
  assert.equal(tas[0].value, 'new note A');
  assert.equal(tas[1].value, 'new note B, typed but not yet saved');
  const rowA = view.mineView.querySelectorAll('.savedrow')[0];
  assert.match(rowA.textContent, /Note saved\./);
  page.unmount();
});

test('a note typed while the AI summary is written, or while a case is attached, is kept', async () => {
  let pend;
  const saved = [{ id: 's_b', nct_id: B.nct_id, note: '', created: '2026-11-19T10:00:00+00:00', updated: 'x' }];
  const { view } = await mount({ saved, gist: () => { pend = deferred(); return pend.p; } });
  view.results.childNodes[0].click();               // A, not saved yet
  await tick();
  buttons(view.detailPanel, 'Ask the AI for a plain-language summary')[0].click();
  await tick();
  typeInto(view.detailPanel.querySelector('textarea'), 'Synthetic question about drug alpha');
  pend.resolve({ gist: 'Synthetic gist.', model: 'chat-model', nct_id: A.nct_id });
  await tick();
  assert.match(view.detailPanel.textContent, /Synthetic gist\./);
  assert.equal(view.detailPanel.querySelector('textarea').value, 'Synthetic question about drug alpha');

  view.results.childNodes[1].click();               // B, on the shortlist
  await tick();
  typeInto(view.detailPanel.querySelector('textarea'), 'Synthetic note on B, not saved yet');
  view.detailPanel.querySelector('.casepick').value = 'c-1';
  buttons(view.detailPanel, 'Attach to this case')[0].click();
  await tick();
  assert.match(view.detailPanel.textContent, /Synthetic case one/);
  assert.equal(view.detailPanel.querySelector('textarea').value, 'Synthetic note on B, not saved yet');
  page.unmount();
});

// ---------------------------------------------- 13. detail stale after remove
test('Remove on My shortlist redraws the open trial; a vanished entry is worded as such', async () => {
  const saved = [{ id: 's_a', nct_id: A.nct_id, note: 'old note A', created: '2026-11-20T10:00:00+00:00', updated: 'x' }];
  const { view, state } = await mount({ saved, gist: () => ({}) });
  view.results.childNodes[0].click();
  await tick();
  assert.match(view.detailPanel.textContent, /On my shortlist/);
  view.tabMine.click();
  await tick();
  buttons(view.mineView, 'Remove')[0].click();
  await tick();
  const dlg = document.body.querySelector('dialog');
  dlg.querySelectorAll('button').find((b) => b.textContent === 'Remove').click();
  await tick();
  view.tabExplore.click();
  await tick();
  assert.doesNotMatch(view.detailPanel.textContent, /On my shortlist/);
  assert.ok(buttons(view.detailPanel, 'Save to my shortlist')[0], 'it can be saved again');

  // removed elsewhere (another tab): the note save says the trial left the shortlist
  state.saved = [{ id: 's_b', nct_id: B.nct_id, note: '', created: 'x', updated: 'x' }];
  view.tabMine.click();
  await tick();
  state.saved = [];
  typeInto(view.mineView.querySelector('textarea'), 'Synthetic follow-up');
  buttons(view.mineView, 'Save note')[0].click();
  await tick();
  assert.match(view.mineView.textContent, /This trial is no longer on your shortlist, so nothing was changed\./);
  assert.doesNotMatch(view.mineView.textContent, /no longer in the list on this server/);
  page.unmount();
});
