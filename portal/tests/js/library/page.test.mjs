/* Library page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson).
 * Run: node --test tests/js/library/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/library/page.js')).default;
const { COPY, EXAMPLE_SEARCHES } = await import('../../../static/lanes/library/model.js');

/* Hits as the server sends them (lit.py _hit): one per paper, cleaned text. */
const HITS = [
  { doc_id: 'pubmed:00000001', pmid: '00000001', title: 'Synthetic study of placeholder imaging', journal: 'Journal of Tests', year: 2026, authors: ['Ada Synthetic', 'Bo Fabricated', 'Cy Mock', 'Di Sample'], snippet: 'A wholly synthetic citation.', score: 1 },
  { doc_id: 'pubmed:00000002', pmid: '00000002', title: 'Fabricated labs reference ranges', journal: 'Mock Letters', year: 2025, authors: [], snippet: 'Another fake citation.', score: 1 },
];
const ITEMS = [
  { id: 'i1', doc_id: 'pubmed:00000001', title: 'Synthetic study of placeholder imaging', journal: 'Journal of Tests', year: 2026, authors: 'Ada Synthetic', tags: ['cardio', 'core'], created: '2026-11-05T10:00:00Z', note_count: 1 },
  { id: 'i2', doc_id: 'pubmed:00000002', title: 'Fabricated labs reference ranges', journal: 'Mock Letters', year: 2025, authors: 'Bo', tags: ['cardio'], created: '2026-11-06T10:00:00Z', note_count: 0 },
];
const DOC = { doc_id: 'pubmed:00000001', title: 'Synthetic study of placeholder imaging', journal: 'Journal of Tests', year: 2026, authors: ['Ada Synthetic'], abstract: 'Background: Abstract text.\n\nMethods: None.', abstract_partial: false, topics: ['Hand', 'Ankle'] };
const DOC2 = { doc_id: 'pubmed:00000002', title: 'Fabricated labs reference ranges', journal: 'Mock Letters', year: 2025, authors: [], abstract: 'Second abstract.', abstract_partial: false, topics: [] };

function apiError(code, status, message) {
  const e = new Error(message || code); e.code = code; e.status = status; return e;
}
const tick = (ms = 15) => new Promise((r) => setTimeout(r, ms));

/** A fake ctx.api. `on` overrides a route: on[path-or-prefix] = (opts, path) => value | promise | throw. */
function makeCtx({ hits = HITS, items = ITEMS, on = {}, deadlines } = {}) {
  const calls = [];
  const shelf = items.map((it) => ({ ...it }));
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    for (const key of Object.keys(on)) {
      if (path === key || (key.endsWith('*') && path.startsWith(key.slice(0, -1)))) return on[key](opts, path);
    }
    if (path === '/api/library/search') return { hits, count: hits.length, query: opts.body.query, as_of: '2026-11-07T10:00:00+00:00', degraded: false };
    if (path === '/api/library/items' && opts.method === 'POST') {
      const item = { id: `n${shelf.length}`, tags: [], note_count: 0, created: '2026-11-09T10:00:00Z', ...opts.body };
      shelf.push(item);
      return { item };
    }
    if (path === '/api/library/items') return { items: shelf.map((it) => ({ ...it })), count: shelf.length };
    if (path.startsWith('/api/library/items/i1/notes')) {
      if (opts.method === 'POST') return { note: { id: 'n2', body: opts.body.body } };
      return { notes: [{ id: 'n1', item_id: 'i1', body: 'first note', created: '2026-11-06T09:00:00Z', updated: '2026-11-06T09:00:00Z' }] };
    }
    if (path.startsWith('/api/library/items/') && opts.method === 'DELETE') {
      const id = path.split('/').pop();
      const at = shelf.findIndex((it) => it.id === id);
      if (at >= 0) shelf.splice(at, 1);
      return { deleted: id };
    }
    if (path.startsWith('/api/library/items/') && opts.method === 'PATCH') {
      const it = shelf.find((x) => x.id === path.split('/').pop());
      Object.assign(it, opts.body);
      return { item: it };
    }
    if (path === '/api/library/stats') return { library: { items: shelf.length }, corpus: { documents: 686663 }, degraded: false, stale: false };
    if (path.startsWith('/api/library/doc/')) return { doc: path.endsWith('00000002') ? DOC2 : DOC, as_of: 'x' };
    if (path === '/api/library/similar') return { hits: [opts.body.doc_id === 'pubmed:00000002' ? HITS[0] : HITS[1]], count: 1 };
    if (path.startsWith('/api/library/cite/')) {
      return path.endsWith('format=ama')
        ? { format: 'ama', citation: 'Synthetic A. Synthetic study. J Tests. 2026.' }
        : { format: 'bibtex', citation: '@article{synth2026,\n  title = {T}\n}' };
    }
    throw new Error('unexpected ' + path);
  };
  const ctx = { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} };
  if (deadlines) ctx.deadlines = deadlines;
  return { ctx, calls, shelf };
}

async function mounted(opts) {
  const made = makeCtx(opts);
  const target = new StubNode('div');
  const view = await page.mount(target, made.ctx);
  return { target, view, ...made };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
function visible(node) {
  for (let n = node; n; n = n.parentNode) if (n.hasAttribute && n.hasAttribute('hidden')) return false;
  return true;
}
/** Text a person can actually see (hidden panels left out). */
function shown(root) {
  if (root.nodeType === 3) return root.data;
  if (root.hasAttribute && root.hasAttribute('hidden')) return '';
  return root.childNodes.map(shown).join(' ');
}
async function search(target, text, wait = 15) {
  q(target, '.lib-q').value = text;
  q(target, 'form').dispatch('submit', { preventDefault() {} });
  await tick(wait);
}
const searchCalls = (calls) => calls.filter((c) => c.path === '/api/library/search');

/* ------------------------------------------------------------ first view */

test('the top of the page says what the Library is, that it is private, and that it is not advice', async () => {
  const { target, view } = await mounted();
  await view.stats;
  assert.equal(q(target, 'h1').textContent, 'Library');
  const lead = q(target, '.lib-lead').textContent;
  assert.match(lead, /searchable index of 686,663 published medical papers, kept on BALM’s own servers/);
  assert.match(lead, /Your searches stay inside BALM\. They are not sent to outside companies\./);
  assert.match(q(target, '.lib-caution').textContent, /background reading/);
  assert.match(q(target, '.lib-caution').textContent, /not your own case/);
  // three steps and clickable examples before any search
  const steps = qa(target, '.lib-steps li');
  assert.equal(steps.length, 3);
  assert.deepEqual(steps.map((li) => q(li, 'strong').textContent), ['Search', 'Open a paper', 'Save it to your shelf']);
  assert.deepEqual(qa(target, '.lib-example').map((b) => b.textContent), [...EXAMPLE_SEARCHES]);
  // nothing internal on screen
  assert.doesNotMatch(shown(target), /litsearch|engine|corpus|fleet|pubmed:|as of|degraded/i);
});

test('mount keeps every control: tabs, search box, options, shelf filter, exports', async () => {
  const { target } = await mounted();
  assert.deepEqual(qa(target, '.tab').map((t) => t.textContent), ['Search papers', 'Your shelf (2)']);
  for (const cls of ['lib-q', 'lib-go', 'lib-k', 'lib-minyear', 'lib-lq', 'lib-tags']) {
    assert.ok(q(target, '.' + cls), cls);
  }
  assert.equal(q(target, '.lib-search-label').getAttribute('for'), q(target, '.lib-q').getAttribute('id'));
  const exports = qa(target, '.lib-exports a').map((a) => a.getAttribute('href'));
  assert.deepEqual(exports, ['/api/library/export?format=ama', '/api/library/export?format=bibtex']);
  // the shelf is loaded but its panel is not the one on screen
  assert.equal(qa(target, '.lib-item').length, 2);
  assert.ok(visible(q(target, '.lib-q')));
  assert.ok(!visible(q(target, '.lib-item')));
});

/* ------------------------------------------- the index size never blocks */

test('the page is ready without the index size: a hung stats call blocks nothing', async () => {
  const { target, calls } = await mounted({
    on: { '/api/library/stats': () => new Promise(() => {}) },   // never answers
    deadlines: { stats: 40 },
  });
  // mount() has already returned; the page is complete and usable
  assert.equal(q(target, '.lib-lead-what').textContent, COPY.lead);
  assert.equal(qa(target, '.lib-item').length, 2);
  await search(target, 'synthetic');
  assert.equal(qa(target, '.lib-hit').length, 2);
  assert.ok(calls.some((c) => c.path === '/api/library/stats'));
  await tick(60);                                               // the stats deadline passes
  assert.equal(q(target, '.lib-lead-what').textContent, COPY.lead);
  assert.equal(qa(target, '.degraded').length, 0);
  assert.equal(qa(target, '.lib-hit').length, 2);
});

test('a slow index size arrives later and only adds the number', async () => {
  let answer;
  const { target, view } = await mounted({
    on: { '/api/library/stats': () => new Promise((r) => { answer = r; }) },
  });
  assert.equal(q(target, '.lib-lead-what').textContent, COPY.lead);
  answer({ corpus: { documents: 1234567 }, degraded: false });
  await view.stats;
  assert.match(q(target, '.lib-lead-what').textContent, /index of 1,234,567 published medical papers/);
});

test('a failed index size never looks like a broken Library', async () => {
  const failures = [
    () => { throw apiError('ai_unavailable', 503, 'AI temporarily unavailable'); },
    () => { throw apiError('ai_timeout', 503, 'x'); },
    () => { throw apiError('network', 504, 'Gateway Timeout'); },
    () => { throw apiError('network', 0, 'network error'); },
    () => { throw apiError('internal', 500, 'unexpected error'); },
    () => ({ library: { items: 2 }, corpus: null, degraded: true, stale: false }),
  ];
  for (const fail of failures) {
    const { target, view } = await mounted({ on: { '/api/library/stats': fail } });
    await view.stats;
    assert.equal(q(target, '.lib-lead-what').textContent, COPY.lead);
    assert.equal(qa(target, '.degraded').length, 0);
    assert.equal(qa(target, '.lib-consent').length, 0);
    assert.equal(qa(target, '.badge').length, 0);
    assert.doesNotMatch(shown(target), /engine|down|unavailable|unreachable|failed/i);
    assert.equal(qa(target, '.lib-steps li').length, 3);       // the how-to is still there
  }
});

/* ----------------------------------------------------------- the search */

test('an empty or one-letter search is stopped in the page with a plain hint', async () => {
  const { target, calls } = await mounted();
  for (const [typed, expect] of [['', /Type what you want to read about/], ['a', /at least two letters/]]) {
    await search(target, typed);
    assert.equal(searchCalls(calls).length, 0, 'no request leaves the browser');
    assert.match(q(target, '.lib-hint').textContent, expect);
    assert.equal(q(target, '.lib-q').getAttribute('aria-invalid'), 'true');
    assert.equal(qa(target, '.degraded').length, 0);
    assert.doesNotMatch(shown(target), /query must|could not be reached/);
  }
  await search(target, 'synthetic');
  assert.equal(searchCalls(calls).length, 1);
  assert.equal(q(target, '.lib-q').getAttribute('aria-invalid'), null);
  assert.equal(q(target, '.lib-hint').textContent, COPY.searchHint);
});

test('a bad year in the options is explained and nothing is sent', async () => {
  const { target, calls } = await mounted();
  q(target, '.lib-minyear').value = '18';
  await search(target, 'synthetic');
  assert.equal(searchCalls(calls).length, 0);
  assert.match(q(target, '.lib-hint').textContent, /four-digit year/);
  assert.ok(q(target, '.lib-options').hasAttribute('open'));
  q(target, '.lib-minyear').value = '2020';
  q(target, '.lib-k').value = '5';
  await search(target, 'synthetic');
  assert.deepEqual(searchCalls(calls)[0].opts.body, { query: 'synthetic', k: 5, min_year: 2020 });
});

test('results: one card per paper with title, journal and year, short authors, a passage and actions', async () => {
  const { target, calls } = await mounted({ items: [] });
  await search(target, '  synthetic   imaging ');
  assert.deepEqual(searchCalls(calls)[0].opts.body, { query: 'synthetic imaging', k: 10 });
  const cards = qa(target, '.lib-hit');
  assert.equal(cards.length, 2);
  assert.equal(q(cards[0], '.lib-hit-title').textContent, 'Synthetic study of placeholder imaging');
  assert.equal(q(cards[0], '.lib-meta').textContent, 'Ada Synthetic, Bo Fabricated, Cy Mock, et al. · Journal of Tests · 2026');
  assert.equal(q(cards[1], '.lib-meta').textContent, 'Mock Letters · 2025');   // no authors held: none invented
  assert.equal(q(cards[0], '.lib-snippet').textContent, 'A wholly synthetic citation.');
  assert.deepEqual(qa(cards[0], '.lib-actions button').map((b) => b.textContent), ['Open paper', 'Save to shelf']);
  assert.equal(q(target, '.lib-status').textContent, '2 papers for “synthetic imaging”, closest match first');
  assert.match(q(target, '.lib-results-note').textContent, /not advice about your own case/);
  // no ids, scores or timestamps on screen
  assert.equal(qa(target, '.badge').length, 0);
  assert.doesNotMatch(shown(target), /pubmed:|00000001|as of|1\.00|0\.9/);
  // the how-to made way for the results
  assert.equal(qa(target, '.lib-steps').length, 0);
});

test('a long passage is shortened on the card', async () => {
  const long = 'Ganglion cysts are the most common soft tissue tumor of the hand and ankle. '.repeat(10);
  const { target } = await mounted({ hits: [{ ...HITS[0], snippet: long }] });
  await search(target, 'synthetic');
  const text = q(target, '.lib-snippet').textContent;
  assert.ok(text.length <= 262, String(text.length));
  assert.ok(text.endsWith('…'));
});

test('no results is an honest empty state, not an error', async () => {
  const { target } = await mounted({ hits: [] });
  await search(target, 'zzzz');
  assert.match(q(target, '.empty').textContent, /No papers matched “zzzz”/);
  assert.match(q(target, '.empty').textContent, /does not hold every paper/);
  assert.equal(qa(target, '.degraded').length, 0);
  assert.equal(qa(target, '.lib-retry').length, 0);
});

test('while a search runs there is a visible status and placeholders', async () => {
  let answer;
  const { target } = await mounted({
    on: { '/api/library/search': (opts) => new Promise((r) => { answer = () => r({ hits: HITS, count: 2, query: opts.body.query }); }) },
  });
  await search(target, 'synthetic', 5);
  assert.equal(q(target, '.lib-status').textContent, COPY.searching);
  assert.equal(q(target, '.lib-status').getAttribute('role'), 'status');
  assert.equal(q(target, '.lib-results').getAttribute('aria-busy'), 'true');
  assert.equal(qa(target, '.lib-skel').length, 3);
  assert.equal(qa(target, '.lib-hit').length, 0);
  answer();
  await tick();
  assert.equal(qa(target, '.lib-skel').length, 0);
  assert.equal(q(target, '.lib-results').getAttribute('aria-busy'), null);
  assert.equal(qa(target, '.lib-hit').length, 2);
});

test('a search that outlives its patience says so while it keeps waiting', async () => {
  let answer;
  const { target } = await mounted({
    on: { '/api/library/search': () => new Promise((r) => { answer = () => r({ hits: HITS, count: 2 }); }) },
    deadlines: { slow: 20, search: 5000 },
  });
  await search(target, 'synthetic', 40);
  assert.equal(q(target, '.lib-status').textContent, COPY.searchingSlow);
  answer();
  await tick();
  assert.equal(qa(target, '.lib-hit').length, 2);
});

test('a search past its deadline: plain sentence, Try again, and the retry works', async () => {
  let hang = true;
  const { target, calls } = await mounted({
    on: {
      '/api/library/search': (opts) => (hang
        ? new Promise(() => {})
        : { hits: HITS, count: 2, query: opts.body.query }),
    },
    deadlines: { search: 30 },
  });
  await search(target, 'synthetic', 60);
  assert.equal(q(target, '.degraded').textContent.trim(), 'The literature search is taking too long. Try again.');
  assert.equal(qa(target, '.lib-hit').length, 0);
  assert.equal(qa(target, '.lib-skel').length, 0);
  assert.ok(searchCalls(calls)[0].opts.signal.aborted, 'the abandoned request was aborted');
  const retry = q(target, '.lib-retry');
  assert.equal(retry.textContent, 'Try again');
  hang = false;
  retry.dispatch('click');
  await tick();
  assert.equal(searchCalls(calls).length, 2);
  assert.deepEqual(searchCalls(calls)[1].opts.body, { query: 'synthetic', k: 10 });
  assert.equal(qa(target, '.lib-hit').length, 2);
  assert.equal(qa(target, '.degraded').length, 0);
});

test('server failures are worded plainly and never quoted', async () => {
  const cases = [
    [apiError('ai_timeout', 503, 'The AI took too long to answer. Please try again.'), /^The literature search is taking too long\. Try again\.$/, true],
    [apiError('network', 504, 'Gateway Timeout'), /^The literature search is taking too long\. Try again\.$/, true],
    [apiError('ai_unavailable', 503, 'AI temporarily unavailable'), /^The literature search is not available right now\. Try again in a few minutes\.$/, true],
    [apiError('network', 0, 'network error'), /^BALM could not be reached\. Check your connection, then try again\.$/, true],
    [apiError('bad_request', 400, 'query must be 2..300 chars'), /^That search could not be run\. Try different words\.$/, false],
    [apiError('internal', 500, 'unexpected error'), /^Something went wrong with that search\. Try again\.$/, true],
  ];
  for (const [err, expect, retry] of cases) {
    const { target } = await mounted({ on: { '/api/library/search': () => { throw err; } } });
    await search(target, 'synthetic');
    assert.match(q(target, '.degraded').textContent.trim(), expect);
    assert.equal(qa(target, '.lib-retry').length, retry ? 1 : 0, err.code);
    assert.equal(qa(target, '.lib-hit').length, 0);
    assert.equal(qa(target, '.empty').length, 0, 'a failure is not dressed up as "no results"');
    assert.doesNotMatch(shown(target), /engine|could not be reached\. Nothing|query must|AI temporarily|The AI took|Gateway|unexpected error/);
  }
});

test('a newer search replaces an older one; the same search is not sent twice', async () => {
  const waiting = [];
  const { target, calls } = await mounted({
    on: { '/api/library/search': (opts) => new Promise((r) => { waiting.push({ q: opts.body.query, r }); }) },
  });
  await search(target, 'first topic', 5);
  await search(target, 'first topic', 5);                      // impatient second press
  assert.equal(searchCalls(calls).length, 1);
  await search(target, 'second topic', 5);
  assert.equal(searchCalls(calls).length, 2);
  assert.ok(searchCalls(calls)[0].opts.signal.aborted);
  waiting[1].r({ hits: [HITS[1]], count: 1 });
  await tick();
  assert.equal(q(target, '.lib-status').textContent, '1 paper for “second topic”, closest match first');
  waiting[0].r({ hits: HITS, count: 2 });                      // the old answer arrives late
  await tick();
  assert.equal(qa(target, '.lib-hit').length, 1);
  assert.equal(q(target, '.lib-hit-title').textContent, 'Fabricated labs reference ranges');
});

test('an example search fills the box and runs', async () => {
  const { target, calls } = await mounted();
  qa(target, '.lib-example')[1].dispatch('click');
  await tick();
  assert.equal(q(target, '.lib-q').value, EXAMPLE_SEARCHES[1]);
  assert.equal(searchCalls(calls)[0].opts.body.query, EXAMPLE_SEARCHES[1]);
  assert.equal(qa(target, '.lib-hit').length, 2);
});

/* --------------------------------------------------------------- consent */

test('literature consent off: explained in plain words with the way to Account', async () => {
  const wall = () => { throw apiError('consent_required', 409, 'literature'); };
  // known at once from the (fast-failing) stats call, before any search
  const a = await mounted({ on: { '/api/library/stats': wall, '/api/library/search': wall } });
  await a.view.stats;
  let note = q(a.target, '.lib-consent');
  assert.match(note.textContent, /Literature search is switched off for your account/);
  assert.match(note.textContent, /open Account, choose Consents and turn on “Search medical literature”/);
  assert.equal(q(note, 'a').getAttribute('href'), '/app/account');
  assert.ok(q(note, 'a').hasAttribute('data-nav'));
  assert.equal(qa(a.target, '.degraded').length, 0);
  assert.equal(qa(a.target, '.lib-item').length, 2, 'the shelf stays readable');
  // and again when a search is refused
  const b = await mounted({ on: { '/api/library/search': wall } });
  await search(b.target, 'synthetic');
  note = q(b.target, '.lib-consent');
  assert.match(note.textContent, /Literature search is switched off/);
  assert.equal(qa(b.target, '.degraded').length, 0);
  assert.equal(qa(b.target, '.lib-retry').length, 0);
});

test('store consent off: saving explains itself and the button comes back', async () => {
  const { target } = await mounted({
    items: [],
    on: { '/api/library/items': (opts) => { if (opts.method === 'POST') throw apiError('consent_required', 409, 'store'); return { items: [], count: 0 }; } },
  });
  await search(target, 'synthetic');
  const save = qa(target, '.lib-save')[0];
  save.dispatch('click');
  await tick();
  assert.equal(save.textContent, 'Save to shelf');
  assert.ok(!save.hasAttribute('disabled'));
  const toasts = qa(document.body, '.toast').map((t) => t.textContent);
  assert.ok(toasts.some((t) => /Saving is switched off/.test(t)), toasts.join('|'));
});

/* ---------------------------------------------------------------- saving */

test('save posts a normalized payload, marks the card and fills the shelf', async () => {
  const { target, calls } = await mounted({ items: [] });
  assert.equal(qa(target, '.tab')[1].textContent, 'Your shelf');
  await search(target, 'synthetic');
  qa(target, '.lib-save')[0].dispatch('click');
  await tick(30);
  const saveCall = calls.find((c) => c.path === '/api/library/items' && c.opts.method === 'POST');
  assert.deepEqual(saveCall.opts.body, {
    doc_id: 'pubmed:00000001', title: 'Synthetic study of placeholder imaging', journal: 'Journal of Tests',
    year: 2026, snippet: 'A wholly synthetic citation.', score: 1, tags: [],
    authors: 'Ada Synthetic; Bo Fabricated; Cy Mock; Di Sample',
  });
  const save = qa(target, '.lib-save')[0];
  assert.equal(save.textContent, 'On your shelf');
  assert.ok(save.hasAttribute('disabled'));
  assert.equal(qa(target, '.tab')[1].textContent, 'Your shelf (1)');
  assert.equal(qa(target, '.lib-item').length, 1);
});

test('papers already on the shelf are marked in the results; a duplicate save is not an error', async () => {
  const a = await mounted();                                   // both hits are on the shelf
  await search(a.target, 'synthetic');
  assert.deepEqual(qa(a.target, '.lib-save').map((b) => b.textContent), ['On your shelf', 'On your shelf']);
  const b = await mounted({
    items: [],
    on: { '/api/library/items': (opts) => { if (opts.method === 'POST') throw apiError('bad_request', 400, 'already saved'); return { items: [], count: 0 }; } },
  });
  await search(b.target, 'synthetic');
  qa(b.target, '.lib-save')[0].dispatch('click');
  await tick();
  assert.equal(qa(b.target, '.lib-save')[0].textContent, 'On your shelf');
});

/* ------------------------------------------------------------ open paper */

test('opening a paper shows its summary, topics, a citation and similar papers; back returns to results', async () => {
  const { target, calls } = await mounted();
  await search(target, 'synthetic');
  qa(target, '.lib-hit-title')[0].dispatch('click');
  await tick(30);
  const paper = q(target, '.lib-paper');
  assert.ok(visible(paper));
  assert.ok(!visible(q(target, '.lib-q')), 'the paper replaces the tabs while it is open');
  assert.equal(q(paper, '.lib-paper-title').textContent, 'Synthetic study of placeholder imaging');
  assert.equal(q(paper, '.lib-meta').textContent, 'Ada Synthetic · Journal of Tests · 2026');
  assert.equal(q(paper, '.lib-abstract').textContent, 'Background: Abstract text.\n\nMethods: None.');
  assert.deepEqual(qa(paper, '.lib-topics .chip').map((c) => c.textContent), ['Hand', 'Ankle']);
  // plain-text citation first; BibTeX one click away
  assert.equal(q(paper, '.lib-cite').textContent, 'Synthetic A. Synthetic study. J Tests. 2026.');
  q(paper, '.lib-cite-format').dispatch('click');
  await tick();
  assert.ok(q(paper, '.lib-cite').textContent.includes('@article{synth2026'));
  q(paper, '.lib-cite-format').dispatch('click');              // cached: no third request
  assert.equal(q(paper, '.lib-cite').textContent, 'Synthetic A. Synthetic study. J Tests. 2026.');
  assert.equal(calls.filter((c) => c.path.startsWith('/api/library/cite/')).length, 2);
  // similar papers are cards too (the open paper itself is never listed)
  assert.deepEqual(qa(q(paper, '.lib-similar'), '.lib-hit-title').map((t) => t.textContent), ['Fabricated labs reference ranges']);
  assert.ok(calls.some((c) => c.path === '/api/library/doc/pubmed%3A00000001'));
  assert.deepEqual(calls.find((c) => c.path === '/api/library/similar').opts.body, { doc_id: 'pubmed:00000001', k: 5 });
  assert.doesNotMatch(shown(target), /pubmed:|cited engine data|0\.00/);
  assert.equal(q(paper, '.lib-back').textContent, '← Back to results');
  q(paper, '.lib-back').dispatch('click');
  assert.ok(visible(q(target, '.lib-q')));
  assert.equal(qa(q(target, '.lib-results'), '.lib-hit-title').length, 2);
  assert.equal(qa(q(target, '.lib-paper'), '.lib-hit-title').length, 0, 'the closed paper leaves nothing behind');
  assert.equal(q(target, '.lib-status').textContent, '2 papers for “synthetic”, closest match first');
});

test('slow similar papers never hold back the summary or the citation', async () => {
  let answer;
  const { target } = await mounted({
    on: { '/api/library/similar': () => new Promise((r) => { answer = r; }) },
  });
  await search(target, 'synthetic');
  qa(target, '.lib-open')[0].dispatch('click');
  await tick(30);
  const paper = q(target, '.lib-paper');
  assert.equal(q(paper, '.lib-abstract').textContent, 'Background: Abstract text.\n\nMethods: None.');
  assert.match(q(paper, '.lib-cite').textContent, /Synthetic A\./);
  assert.match(q(paper, '.lib-similar').textContent, /Finding similar papers/);
  assert.equal(q(paper, '.lib-similar').getAttribute('aria-busy'), 'true');
  answer({ hits: [], count: 0 });
  await tick();
  assert.match(q(paper, '.lib-similar').textContent, /No similar papers were found/);
});

test('a paper with no summary shows the passage that was found; a partial one says so', async () => {
  const bare = { ...DOC, abstract: '', abstract_partial: false, topics: [] };
  const a = await mounted({ on: { '/api/library/doc/*': () => ({ doc: bare }) } });
  await search(a.target, 'synthetic');
  qa(a.target, '.lib-open')[0].dispatch('click');
  await tick(30);
  const sum = q(a.target, '.lib-summary');
  assert.match(sum.textContent, /does not hold a summary for this paper/);
  assert.match(sum.textContent, /A passage from this paper/);
  assert.equal(q(sum, '.lib-abstract').textContent, 'A wholly synthetic citation.');
  assert.ok(q(a.target, '.lib-topics').hasAttribute('hidden'));

  const part = { ...DOC, abstract: 'Primary care physicians encounter…', abstract_partial: true };
  const b = await mounted({ on: { '/api/library/doc/*': () => ({ doc: part }) } });
  await search(b.target, 'synthetic');
  qa(b.target, '.lib-open')[0].dispatch('click');
  await tick(30);
  assert.match(q(b.target, '.lib-summary').textContent, /Only the start of the summary could be loaded/);
});

test('a paper whose details fail keeps what is known and offers a retry', async () => {
  let down = true;
  const { target } = await mounted({
    on: {
      '/api/library/doc/*': () => { if (down) throw apiError('ai_unavailable', 503, 'AI temporarily unavailable'); return { doc: DOC }; },
      '/api/library/cite/*': () => { throw apiError('ai_timeout', 503, 'x'); },
      '/api/library/similar': () => { throw apiError('ai_timeout', 503, 'x'); },
    },
  });
  await search(target, 'synthetic');
  qa(target, '.lib-open')[0].dispatch('click');
  await tick(30);
  const paper = q(target, '.lib-paper');
  assert.equal(q(paper, '.lib-paper-title').textContent, 'Synthetic study of placeholder imaging');
  assert.equal(q(paper, '.lib-meta').textContent, 'Ada Synthetic, Bo Fabricated, Cy Mock, Di Sample · Journal of Tests · 2026');
  assert.match(q(paper, '.lib-summary').textContent, /could not be loaded right now/);
  assert.match(q(paper, '.lib-summary').textContent, /A wholly synthetic citation\./);
  assert.match(q(paper, '.lib-cite').textContent, /could not be loaded/);
  assert.ok(q(paper, '.lib-copy').hasAttribute('disabled'));
  assert.match(q(paper, '.lib-similar').textContent, /taking too long/);
  assert.doesNotMatch(shown(target), /AI temporarily|engine/);
  down = false;
  qa(q(paper, '.lib-summary'), 'button')[0].dispatch('click');
  await tick(30);
  assert.equal(q(paper, '.lib-abstract').textContent, 'Background: Abstract text.\n\nMethods: None.');
});

test('a similar paper opens on top; back steps to the previous paper, then to the results', async () => {
  const { target } = await mounted();
  await search(target, 'synthetic');
  qa(target, '.lib-open')[0].dispatch('click');
  await tick(30);
  q(q(target, '.lib-similar'), '.lib-hit-title').dispatch('click');
  await tick(30);
  assert.equal(q(target, '.lib-paper-title').textContent, 'Fabricated labs reference ranges');
  assert.equal(q(target, '.lib-back').textContent, '← Back to the previous paper');
  q(target, '.lib-back').dispatch('click');
  await tick();
  assert.equal(q(target, '.lib-paper-title').textContent, 'Synthetic study of placeholder imaging');
  assert.equal(q(target, '.lib-back').textContent, '← Back to results');
  q(target, '.lib-back').dispatch('click');
  assert.ok(visible(q(target, '.lib-q')));
  assert.equal(qa(target, '.lib-paper-title').length, 0);
});

/* ------------------------------------------------------------- the shelf */

test('the shelf lists saved papers, tag chips filter, notes open and save', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[1].dispatch('click');
  assert.ok(visible(q(target, '.lib-lq')));
  const cards = qa(target, '.lib-item');
  assert.equal(cards.length, 2);
  assert.match(q(cards[0], '.lib-meta').textContent, /^Ada Synthetic · Journal of Tests · 2026 · Saved /);
  assert.doesNotMatch(shown(target), /pubmed:|no tags/);
  const barChips = qa(q(target, '.lib-tags'), '.chip');
  assert.deepEqual(barChips.map((c) => c.textContent), ['All', 'cardio (2)', 'core (1)']);
  barChips[2].dispatch('click');                               // core
  assert.equal(qa(target, '.lib-item').length, 1);
  assert.match(q(target, '.lib-shelf-count').textContent, /Showing 1 of 2 saved papers/);
  qa(q(target, '.lib-tags'), '.chip')[0].dispatch('click');    // All
  assert.equal(qa(target, '.lib-item').length, 2);
  // notes: the count is on the button before they are opened
  const buttons = qa(qa(target, '.lib-item')[0], '.lib-actions button').map((b) => b.textContent);
  assert.deepEqual(buttons, ['Open paper', 'Notes (1)', 'Edit tags', 'Remove']);
  const notesBtn = qa(qa(target, '.lib-item')[0], 'button').find((b) => b.textContent.startsWith('Notes'));
  notesBtn.dispatch('click');
  await tick();
  assert.ok(shown(target).includes('first note'));
  const input = q(target, '.lib-noteinput');
  input.value = 'second note';
  qa(q(target, '.lib-noteform'), 'button')[0].dispatch('click');
  await tick(30);
  const post = calls.find((c) => c.path === '/api/library/items/i1/notes' && c.opts.method === 'POST');
  assert.deepEqual(post.opts.body, { body: 'second note' });
  assert.ok(visible(q(target, '.lib-noteinput')), 'the notes stay open after saving one');
});

test('the shelf filter narrows the list', async () => {
  const { target } = await mounted();
  qa(target, '.tab')[1].dispatch('click');
  const lq = q(target, '.lib-lq');
  lq.value = 'labs';
  lq.dispatch('input', {});
  assert.equal(qa(target, '.lib-item').length, 1);
  assert.match(q(target, '.lib-shelf-count').textContent, /Showing 1 of 2 saved papers/);
  lq.value = 'nothing-like-this';
  lq.dispatch('input', {});
  assert.match(q(target, '.lib-items').textContent, /Nothing on your shelf matches/);
});

test('tags: bad input is explained, good input is saved', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[1].dispatch('click');
  const card = qa(target, '.lib-item')[0];
  const edit = qa(card, 'button').find((b) => b.textContent === 'Edit tags');
  assert.ok(q(card, '.lib-tagedit').hasAttribute('hidden'));
  edit.dispatch('click');
  assert.ok(!q(card, '.lib-tagedit').hasAttribute('hidden'));
  const input = q(card, '.lib-taginput');
  const save = qa(card, 'button').find((b) => b.textContent === 'Save tags');
  input.value = 'Follow Up!, heart';
  save.dispatch('click');
  await tick();
  assert.equal(calls.filter((c) => c.opts.method === 'PATCH').length, 0);
  input.value = 'Follow-up, heart';
  save.dispatch('click');
  await tick(30);
  const patch = calls.find((c) => c.opts.method === 'PATCH');
  assert.equal(patch.path, '/api/library/items/i1');
  assert.deepEqual(patch.opts.body, { tags: ['follow-up', 'heart'] });
  assert.deepEqual(qa(qa(target, '.lib-item')[0], '.lib-item-tags .chip').map((c) => c.textContent), ['follow-up', 'heart']);
});

test('removing a paper asks first, then updates the shelf', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[1].dispatch('click');
  const remove = qa(qa(target, '.lib-item')[0], 'button').find((b) => b.textContent === 'Remove');
  remove.dispatch('click');
  const dialog = qa(document.body, 'dialog').pop();
  assert.match(dialog.textContent, /Remove this paper from your shelf\?/);
  assert.match(dialog.textContent, /notes you wrote on it will be deleted/);
  qa(dialog, 'button').find((b) => b.textContent === 'Remove').dispatch('click');
  await tick(30);
  assert.ok(calls.some((c) => c.path === '/api/library/items/i1' && c.opts.method === 'DELETE'));
  assert.equal(qa(target, '.lib-item').length, 1);
  assert.equal(qa(target, '.tab')[1].textContent, 'Your shelf (1)');
});

test('an empty shelf says how to fill it and leads back to the search', async () => {
  const { target } = await mounted({ items: [] });
  qa(target, '.tab')[1].dispatch('click');
  const empty = q(q(target, '.lib-items'), '.empty');
  assert.match(empty.textContent, /Your shelf is empty/);
  assert.match(empty.textContent, /Save to shelf/);
  assert.ok(q(target, '.lib-shelf-bar').hasAttribute('hidden'), 'no filter or export for nothing');
  q(empty, 'button').dispatch('click');
  assert.ok(visible(q(target, '.lib-q')));
});

test('a shelf that cannot be loaded says so plainly and can be retried', async () => {
  let down = true;
  const { target } = await mounted({
    on: { '/api/library/items': () => { if (down) throw apiError('internal', 500, 'unexpected error'); return { items: ITEMS, count: 2 }; } },
  });
  qa(target, '.tab')[1].dispatch('click');
  assert.match(q(q(target, '.lib-items'), '.degraded').textContent, /Your shelf could not be loaded/);
  assert.doesNotMatch(shown(target), /unexpected error/);
  down = false;
  qa(q(target, '.lib-items'), 'button')[0].dispatch('click');
  await tick();
  assert.equal(qa(target, '.lib-item').length, 2);
});

test('with literature search off, an opened shelf paper explains it once and keeps the saved citation', async () => {
  const wall = () => { throw Object.assign(new Error('literature'), { code: 'consent_required', status: 409 }); };
  const { target } = await mounted({
    items: [{ ...ITEMS[0], snippet: 'Saved passage.', citation_ama: 'Saved A. Stored citation. 2026.' }],
    on: { '/api/library/stats': wall, '/api/library/doc/*': wall, '/api/library/cite/*': wall, '/api/library/similar': wall },
  });
  qa(target, '.tab')[1].dispatch('click');
  q(qa(target, '.lib-item')[0], '.lib-open').dispatch('click');
  await tick(30);
  const paper = q(target, '.lib-paper');
  assert.equal(qa(paper, '.lib-consent').length, 1);
  assert.match(q(paper, '.lib-summary').textContent, /Saved passage\./);
  assert.equal(q(paper, '.lib-cite').textContent, 'Saved A. Stored citation. 2026.');
  assert.ok(q(paper, '.lib-similar').hasAttribute('hidden'), 'no empty "Similar papers" heading');
  assert.equal(qa(paper, '.degraded').length, 0);
});

test('a paper opened from the shelf goes back to the shelf', async () => {
  const { target } = await mounted();
  qa(target, '.tab')[1].dispatch('click');
  q(qa(target, '.lib-item')[0], '.lib-hit-title').dispatch('click');
  await tick(30);
  assert.equal(q(target, '.lib-back').textContent, '← Back to your shelf');
  assert.equal(q(q(target, '.lib-paper'), '.lib-save').textContent, 'On your shelf');
  q(target, '.lib-back').dispatch('click');
  assert.ok(visible(q(target, '.lib-lq')));
  assert.ok(!visible(q(target, '.lib-q')));
});

test('the page also works on the answers of the previous server release', async () => {
  /* Static files can go live before the Python process restarts: hits with
   * only a pmid, the raw /stats body, a doc with no summary keys, no note
   * counts, and 503 ai_unavailable for everything. */
  const oldHits = [{ pmid: '41562834', title: 'Old shape paper', journal: 'NeuroSci', year: 2026, snippet: 'Passage.', score: 1 }];
  const { target, view, calls } = await mounted({
    hits: oldHits,
    items: [{ id: 'i1', doc_id: 'pubmed:1', title: 'Saved', journal: 'J', year: 2020, authors: '', tags: [], created: '2026-11-05T10:00:00Z' }],
    on: {
      '/api/library/stats': () => ({ library: { items: 1 }, corpus: { db: '/x.sqlite', totals: { documents: 686663 } }, degraded: false }),
      '/api/library/doc/*': () => ({ doc: { doc_id: 'pubmed:41562834', title: 'Old shape paper', journal: 'NeuroSci', year: null, authors: [], abstract: '' } }),
    },
  });
  await view.stats;
  assert.match(q(target, '.lib-lead-what').textContent, /686,663 published medical papers/);
  await search(target, 'old shape');
  assert.equal(q(q(target, '.lib-results'), '.lib-meta').textContent, 'NeuroSci · 2026');
  q(q(target, '.lib-results'), '.lib-open').dispatch('click');
  await tick(30);
  assert.ok(calls.some((c) => c.path === '/api/library/doc/pubmed%3A41562834'));
  assert.equal(q(q(target, '.lib-paper'), '.lib-meta').textContent, 'NeuroSci · 2026');   // the list's year survives a doc without one
  assert.match(q(target, '.lib-summary').textContent, /does not hold a summary/);
  assert.match(q(target, '.lib-summary').textContent, /Passage\./);
  q(target, '.lib-back').dispatch('click');
  qa(target, '.tab')[1].dispatch('click');
  assert.ok(qa(q(target, '.lib-item'), 'button').some((b) => b.textContent === 'Notes'));
  assert.doesNotMatch(shown(target), /undefined|null|NaN|\/x\.sqlite/);
});

/* ------------------------------------------------------------- lifecycle */

test('unmount aborts what is in flight and late answers are ignored', async () => {
  let answer;
  const { target, calls } = await mounted({
    on: { '/api/library/search': () => new Promise((r) => { answer = r; }) },
  });
  await search(target, 'synthetic', 5);
  page.unmount();
  assert.ok(searchCalls(calls)[0].opts.signal.aborted);
  answer({ hits: HITS, count: 2 });
  await tick();
  assert.equal(qa(target, '.lib-hit').length, 0);
  page.unmount();                                              // twice is harmless
});
