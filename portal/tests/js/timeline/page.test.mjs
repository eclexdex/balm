/* Timeline page tests: render smoke + interactions on a DOM stub.
 * Run: node --test tests/js/timeline/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubElement } from './domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/timeline/page.js')).default;

const LONG120 = 'Comprehensive follow-up recommendations from synthetic '
  + 'multidisciplinary review board including imaging, laboratory and '
  + 'genomic correlation findings 120chars';

const EVENTS = [
  { id: 5, occurred_at: '2026-11-05T09:30:00', title: 'Synthetic CBC with differential count', card: 'labs', kind: 'cbc', ref_type: 'study', ref_id: 'lab-5', created: '2026-11-05T10:00:00Z' },
  { id: 4, occurred_at: '2026-11-05T08:00:00', title: LONG120, card: 'imaging', kind: 'mri-brain', ref_type: 'study', ref_id: 'img-4', created: '2026-11-05T09:00:00Z' },
  { id: 3, occurred_at: '2026-11-04T00:00:00', title: 'Synthetic case question on lipids', card: 'swarm', kind: 'run', ref_type: 'job', ref_id: 'sw-3', created: '2026-11-04T01:00:00Z' },
  { id: 2, occurred_at: '2026-10-12T00:00:00', title: 'Brain MRI baseline (synthetic)', card: 'imaging', kind: 'mri-brain', ref_type: 'study', ref_id: 'img-2', created: '2026-10-12T02:00:00Z' },
  { id: 1, occurred_at: '2026-10-01T00:00:00', title: 'Synthetic metabolic panel', card: 'labs', kind: 'cmp', ref_type: 'study', ref_id: 'lab-1', created: '2026-10-01T02:00:00Z' },
];

const PAIRS = [{
  card: 'imaging', kind: 'mri-brain',
  then: { id: 2, title: 'Brain MRI baseline (synthetic)', occurred_at: '2026-10-12T00:00:00', ref_id: 'img-2', href: '/app/imaging?focus=img-2' },
  now: { id: 4, title: LONG120.slice(0, 60), occurred_at: '2026-11-05T08:00:00', ref_id: 'img-4', href: '/app/imaging?focus=img-4' },
  compare_href: '/app/imaging?compare=img-2,img-4',
}];

function makeCtx({ list = EVENTS, pairs = PAIRS, nextCursor = null, titles = null } = {}) {
  const calls = [];
  const api = async (path) => {
    calls.push(path);
    if (path === '/api/home/catalog') {
      if (!titles) throw new Error('catalog unavailable');
      return { offered: Object.keys(titles), titles };
    }
    if (path.startsWith('/api/timeline/then-now')) return { pairs, count: pairs.length };
    if (path.includes('limit=200')) return { events: list, next_cursor: null };
    return { events: list, next_cursor: nextCursor };
  };
  const navs = [];
  return { ctx: { api, nav: (p) => navs.push(p), user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls, navs };
}

async function mounted(opts) {
  const { ctx, calls, navs } = makeCtx(opts);
  const target = new StubElement('div');
  await page.mount(target, ctx);
  return { target, calls, navs, ctx };
}

function byClass(root, cls) { return root.querySelectorAll(`.${cls}`); }

/* ------------------------------------------------------------------ */

test('mount renders head, toolbar controls, export buttons and the listbox', async () => {
  const { target } = await mounted();
  assert.ok(target.querySelector('h1').textContent.includes('Timeline'));
  for (const cls of ['tl-q', 'tl-since', 'tl-until', 'tl-jump', 'tl-density',
    'tl-clear', 'tl-export-csv', 'tl-export-json', 'tl-kinds']) {
    assert.ok(byClass(target, cls).length >= 1, `has .${cls}`);
  }
  const list = target.querySelector('.tl-list');
  assert.equal(list.getAttribute('role'), 'listbox');
  assert.equal(list.getAttribute('tabindex'), '0');
});

test('mount loads its scoped stylesheet into document.head (CSP-safe link)', async () => {
  await mounted();
  const links = [...globalThis.document.head.childNodes]
    .filter((n) => n.tagName === 'LINK'
      && n.getAttribute('href') === '/static/lanes/timeline/page.css');
  assert.equal(links.length, 1);
  assert.equal(links[0].getAttribute('rel'), 'stylesheet');
});

test('events group by month and day, newest first', async () => {
  const { target } = await mounted();
  const months = byClass(target, 'tl-month').map((m) => m.textContent);
  assert.deepEqual(months, ['November 2026', 'October 2026']);
  const days = byClass(target, 'tl-day').map((d) => d.getAttribute('data-day'));
  assert.deepEqual(days, ['2026-11-05', '2026-11-04', '2026-10-12', '2026-10-01']);
  // the visible header is a readable date, never the raw ISO day
  for (const d of byClass(target, 'tl-day')) {
    assert.doesNotMatch(d.textContent, /^\d{4}-\d{2}-\d{2}$/);
    assert.match(d.textContent, /2026/);
  }
});

test('rows carry card chips, kind meta, times and stable data-idx', async () => {
  const { target } = await mounted();
  const rows = byClass(target, 'tl-row');
  assert.equal(rows.length, 5);
  assert.deepEqual(rows.map((r) => r.getAttribute('data-idx')), ['0', '1', '2', '3', '4']);
  assert.ok(rows[0].querySelector('.chip-labs'));
  assert.ok(rows[1].querySelector('.chip-imaging'));
  assert.ok(rows[0].textContent.includes('Cbc'));
  assert.match(rows[0].querySelector('.tl-time').textContent, /9:30/);
  assert.equal(rows[0].getAttribute('role'), 'option');
});

test('rows speak in card names and readable types, never raw ids', async () => {
  const { target } = await mounted({ titles: { swarm: 'Swarm review', imaging: 'Imaging Review' } });
  const rows = byClass(target, 'tl-row');
  assert.equal(rows[2].querySelector('.chip').textContent, 'Swarm review');
  assert.equal(rows[1].querySelector('.chip').textContent, 'Imaging Review'); // catalog title wins
  assert.equal(rows[0].querySelector('.chip').textContent, 'Labs');           // built-in name
  assert.equal(rows[1].querySelector('.tl-kind').textContent, 'Mri brain');
  // the internal ref_type ("study", "job") is not printed
  for (const r of rows) assert.equal(byClass(r, 'tl-ref').length, 0);
  // a zone-less midnight means "that day": no clock time is invented
  assert.equal(byClass(rows[2], 'tl-time').length, 0);
});

test('every row carries a visible link to its card (touch and mouse can open it)', async () => {
  const { target } = await mounted();
  const rows = byClass(target, 'tl-row');
  const open = rows[0].querySelector('.tl-open');
  assert.equal(open.getAttribute('href'), '/app/labs?focus=lab-5');
  assert.equal(open.getAttribute('data-nav'), '1');
  assert.equal(open.textContent, 'Open Labs');
});

test('card chips and entry types appear once the facets load', async () => {
  const { target } = await mounted();
  const chips = byClass(target, 'tl-chip');
  assert.deepEqual(chips.map((c) => c.getAttribute('data-card')), ['imaging', 'labs', 'swarm']);
  assert.equal(chips[0].textContent, 'Imaging (2)');
  assert.equal(target.querySelector('.tl-cards').getAttribute('hidden'), null);
  const opts = target.querySelector('.tl-kinds').querySelectorAll('option').map((o) => o.textContent);
  assert.deepEqual(opts, ['All types', 'Cbc (1)', 'Cmp (1)', 'Mri brain (2)', 'Run (1)']);
});

test('the type filter offers every type the person has, however many there are', async () => {
  // 26 types (a real account reached 26): the last in the alphabet used to be left out
  const list = Array.from({ length: 26 }, (_, i) => ({
    id: i + 1, occurred_at: '2026-11-05T09:30:00', title: `Synthetic entry ${i + 1}`, card: 'labs',
    kind: `type_${String.fromCharCode(97 + i)}`, ref_type: 'study', ref_id: `x-${i}`, created: '2026-11-05T10:00:00Z' }));
  const { target } = await mounted({ list });
  const opts = target.querySelector('.tl-kinds').querySelectorAll('option').map((o) => o.getAttribute('value'));
  assert.equal(opts.length, 27, 'All types, then one option for each of the 26');
  assert.equal(opts[0], '');
  assert.ok(opts.includes('type_y') && opts.includes('type_z'), 'the last two in the alphabet are offered');
});

test('a card chip filters the list and keeps its pressed state (no remount)', async () => {
  const { target, calls } = await mounted();
  const root = target.querySelector('.lane-timeline');
  byClass(target, 'tl-chip')[1].dispatch('click'); // Labs
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some((p) => p.startsWith('/api/timeline/events?cards=labs')), JSON.stringify(calls));
  assert.equal(byClass(target, 'tl-chip')[1].getAttribute('aria-pressed'), 'true');
  assert.ok(byClass(target, 'tl-chip')[1].classList.contains('on'));
  assert.equal(target.querySelector('.lane-timeline'), root, 'same page instance');
  byClass(target, 'tl-chip')[1].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(byClass(target, 'tl-chip')[1].getAttribute('aria-pressed'), 'false');
});

test('the density button really switches between roomy and compact rows', async () => {
  const { target } = await mounted();
  const root = target.querySelector('.lane-timeline');
  const btn = target.querySelector('.tl-density');
  assert.ok(root.classList.contains('density-comfy'));
  assert.equal(btn.textContent, 'Compact rows');
  btn.dispatch('click');
  assert.ok(root.classList.contains('density-compact'));
  assert.ok(!root.classList.contains('density-comfy'));
  assert.equal(btn.getAttribute('aria-pressed'), 'true');
  assert.equal(btn.textContent, 'Roomier rows');
  assert.equal(byClass(target, 'tl-row').length, 5, 'rows survive the switch');
  btn.dispatch('click');
  assert.ok(root.classList.contains('density-comfy'));
});

test('Clear filters empties every control and reloads the full list', async () => {
  const { target, calls } = await mounted();
  const search = target.querySelector('.tl-q');
  const since = target.querySelector('.tl-since');
  search.value = 'lipid';
  since.value = '2026-11-01';
  since.dispatch('change');
  byClass(target, 'tl-chip')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  calls.length = 0;
  target.querySelector('.tl-clear').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(search.value, '');
  assert.equal(since.value, '');
  assert.ok(byClass(target, 'tl-chip').every((c) => c.getAttribute('aria-pressed') === 'false'));
  assert.deepEqual(calls, ['/api/timeline/events?limit=50']);
});

test('a load failure is explained in plain words with a way to retry', async () => {
  const { ctx } = makeCtx();
  let fail = true;
  ctx.api = async (path) => {
    if (path === '/api/home/catalog') return { offered: [], titles: {} };
    if (path.startsWith('/api/timeline/then-now')) return { pairs: [], count: 0 };
    if (fail) throw new Error('TypeError: NetworkError when attempting to fetch resource.');
    return { events: EVENTS, next_cursor: null };
  };
  const target = new StubElement('div');
  await page.mount(target, ctx);
  const banner = target.querySelector('.degraded');
  assert.match(banner.textContent, /could not load your timeline/i);
  assert.doesNotMatch(target.textContent, /TypeError|NetworkError/);
  fail = false;
  target.querySelector('.tl-retry').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(byClass(target, 'tl-row').length, 5);
});

test('120-char title is rendered whole (the browser wraps it) and never loses text', async () => {
  const { target } = await mounted();
  const rows = byClass(target, 'tl-row');
  const long = rows[1];
  const lines = byClass(long, 'tl-line');
  // one flowing line the stylesheet wraps: no pre-cut fragments, no ellipsis
  assert.equal(lines.length, 1);
  assert.equal(lines[0].textContent, LONG120);
  assert.equal(long.getAttribute('title'), LONG120);
  assert.ok(long.getAttribute('aria-label').includes(LONG120));
});

test('then/now pairs render with per-card compare links', async () => {
  const { target } = await mounted();
  const cmp = target.querySelector('.tl-tn-compare');
  assert.equal(cmp.getAttribute('href'), '/app/imaging?compare=img-2,img-4');
  assert.equal(cmp.textContent, 'Open Imaging');
  assert.ok(target.querySelector('.tl-tn-then').getAttribute('href').startsWith('/app/imaging?focus=img-2'));
  assert.ok(target.querySelector('.tl-tn-now').getAttribute('href').startsWith('/app/imaging?focus=img-4'));
  assert.equal(target.querySelector('.tl-then-now').getAttribute('hidden'), null);
  assert.match(target.querySelector('.tl-tn-summary').textContent, /Earlier and latest \(1\)/);
});

test('same-day pairs are not offered as a comparison; no pairs hides the section', async () => {
  const sameDay = [{
    card: 'meds', kind: 'start',
    then: { id: 8, title: 'Started Examplamine 10 mg', occurred_at: '2026-11-09', ref_id: 'a', href: '/app/meds?focus=a' },
    now: { id: 10, title: 'Started Examplamine 10 mg', occurred_at: '2026-11-09', ref_id: 'b', href: '/app/meds?focus=b' },
    compare_href: '/app/meds?then=a&now=b',
  }];
  const { target } = await mounted({ pairs: sameDay });
  assert.equal(byClass(target, 'tl-tn-pair').length, 0);
  assert.equal(target.querySelector('.tl-then-now').getAttribute('hidden'), '');
});

test('entries dated after today sit under "Coming up", and the count line is about what happened', async () => {
  const future = { id: 9, occurred_at: '2999-02-08', title: 'Case review due: synthetic knee case', card: 'case', kind: 'followup', ref_type: 'case', ref_id: 'c-9', created: '2026-11-09T00:00:00Z' };
  const { target } = await mounted({ list: [future, ...EVENTS], pairs: [] });
  const heads = byClass(target, 'tl-month').map((m) => m.textContent);
  assert.deepEqual(heads, ['Coming up', 'November 2026', 'October 2026']);
  const rows = byClass(target, 'tl-row');
  assert.equal(rows.length, 6);
  assert.ok(rows[0].textContent.includes('Case review due'));
  assert.equal(rows[0].querySelector('.tl-kind').textContent, 'Follow-up');
  assert.equal(rows[0].getAttribute('data-idx'), '0', 'drawn order is the keyboard order');
  const count = target.querySelector('.tl-count').textContent;
  assert.match(count, /^5 entries so far\. The latest is from .*2026\. 1 coming up\.$/);
  assert.doesNotMatch(count, /2999/);
});

test('a finished action stamped with a later date is listed by its date, never as "Coming up"', async () => {
  const done = { id: 9, occurred_at: '2999-02-08', title: 'Done: synthetic blood test', card: 'watch', kind: 'done', ref_type: 'watch_item', ref_id: 'w-9', created: '2026-11-09T00:00:00Z' };
  const { target } = await mounted({ list: [done, ...EVENTS], pairs: [] });
  const heads = byClass(target, 'tl-month').map((m) => m.textContent);
  assert.ok(!heads.includes('Coming up'), JSON.stringify(heads));
  const count = target.querySelector('.tl-count').textContent;
  assert.match(count, /^6 entries so far\./);
  assert.doesNotMatch(count, /coming up|2999/);
});

test('empty timeline renders the no-events empty state', async () => {
  const { target } = await mounted({ list: [], pairs: [] });
  assert.ok(target.textContent.includes('Nothing on your timeline yet'));
  assert.doesNotMatch(target.textContent, /swarm run/i);
  assert.equal(target.querySelector('.tl-cards').getAttribute('hidden'), '');
});

test('filtered-to-nothing renders the no-match empty state with a clear action', async () => {
  const { ctx } = makeCtx();
  // facets call (limit=200) sees data; any filtered page call returns []
  ctx.api = async (path) => {
    if (path === '/api/home/catalog') throw new Error('catalog unavailable');
    if (path.startsWith('/api/timeline/then-now')) return { pairs: [], count: 0 };
    if (path.includes('limit=200')) return { events: EVENTS, next_cursor: null };
    return { events: [], next_cursor: null };
  };
  const target = new StubElement('div');
  await page.mount(target, ctx);
  const search = target.querySelector('.tl-q');
  search.value = 'zzz-no-such-thing';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 350));
  assert.ok(target.textContent.includes('No entries match'));
  assert.equal(byClass(target, 'empty').length, 1);
  const btns = byClass(target, 'empty')[0].querySelectorAll('button');
  assert.ok(btns.length >= 1 && btns[0].textContent.includes('Clear'));
});

test('j/k move the selection; Enter opens the focused card', async () => {
  const { target, navs } = await mounted();
  const list = target.querySelector('.tl-list');
  assert.equal(list.getAttribute('aria-activedescendant'), 'tl-row-0');
  list.dispatch('keydown', { key: 'j' });
  assert.equal(list.getAttribute('aria-activedescendant'), 'tl-row-1');
  assert.ok(byClass(target, 'tl-row')[1].classList.contains('sel'));
  assert.equal(byClass(target, 'tl-row')[1].getAttribute('aria-selected'), 'true');
  assert.equal(byClass(target, 'tl-row')[0].getAttribute('aria-selected'), 'false');
  list.dispatch('keydown', { key: 'k' });
  assert.equal(list.getAttribute('aria-activedescendant'), 'tl-row-0');
  list.dispatch('keydown', { key: 'Enter' });
  assert.deepEqual(navs, ['/app/labs?focus=lab-5']);
});

test('keydown from a form control never moves the selection', async () => {
  const { target } = await mounted();
  const list = target.querySelector('.tl-list');
  const search = target.querySelector('.tl-q');
  list.dispatch('keydown', { key: 'j', target: search });
  assert.equal(list.getAttribute('aria-activedescendant'), 'tl-row-0');
});

test('jump-to-date selects the nearest event on or before the target', async () => {
  const { target } = await mounted();
  const jump = target.querySelector('.tl-jump');
  jump.value = '2026-10-05';
  jump.dispatch('change');
  const list = target.querySelector('.tl-list');
  assert.equal(list.getAttribute('aria-activedescendant'), 'tl-row-4'); // 2026-10-01
});

test('search input triggers a server-side query (debounced)', async () => {
  const { target, calls } = await mounted();
  const search = target.querySelector('.tl-q');
  search.value = 'lipid';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 350));
  assert.ok(calls.some((p) => p.includes('q=lipid')), JSON.stringify(calls));
});

test('pager shows Load more when next_cursor exists and appends the next page', async () => {
  let page1 = true;
  const { ctx } = makeCtx();
  const calls = [];
  ctx.api = async (path) => {
    calls.push(path);
    if (path === '/api/home/catalog') throw new Error('catalog unavailable');
    if (path.startsWith('/api/timeline/then-now')) return { pairs: [], count: 0 };
    if (path.includes('limit=200')) return { events: EVENTS, next_cursor: null };
    if (page1) { page1 = false; return { events: EVENTS.slice(0, 2), next_cursor: 'cur-1' }; }
    return { events: EVENTS.slice(2), next_cursor: null };
  };
  const target = new StubElement('div');
  await page.mount(target, ctx);
  assert.equal(byClass(target, 'tl-row').length, 2);
  const more = target.querySelector('.tl-more');
  assert.ok(more, 'pager button rendered');
  more.dispatch('click');
  await new Promise((r) => setTimeout(r, 50));
  assert.equal(byClass(target, 'tl-row').length, 5);
  assert.ok(calls.some((p) => p.includes('cursor=cur-1')));
});

test('export buttons fetch the audited export endpoint with current filters', async () => {
  const fetched = [];
  globalThis.fetch = async (url, init) => {
    fetched.push({ url, init });
    return { ok: true, status: 200, blob: async () => new Blob(['x']) };
  };
  globalThis.URL.createObjectURL = () => 'blob:mock-1';
  globalThis.URL.revokeObjectURL = () => {};
  const { target } = await mounted();
  target.querySelector('.tl-export-csv').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fetched.length, 1);
  assert.ok(fetched[0].url.startsWith('/api/timeline/export?'), fetched[0].url);
  assert.ok(fetched[0].url.endsWith('format=csv'));
  target.querySelector('.tl-export-json').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetched[1].url.endsWith('format=json'));
});

test('module contract: default export has mount/unmount and is inert in node', () => {
  assert.equal(typeof page.mount, 'function');
  assert.equal(typeof page.unmount, 'function');
  assert.equal(typeof globalThis.window, 'undefined');
});

/* ------------------------------------------------- J1: search vs export */

function stubFetch() {
  const fetched = [];
  globalThis.fetch = async (url) => {
    fetched.push(url);
    return { ok: true, status: 200, blob: async () => new Blob(['x']) };
  };
  globalThis.URL.createObjectURL = () => 'blob:mock-1';
  globalThis.URL.revokeObjectURL = () => {};
  return fetched;
}

test('J1: a download right after typing carries the search term, both formats', async () => {
  const fetched = stubFetch();
  const { target, calls } = await mounted();
  const search = target.querySelector('.tl-q');
  search.value = 'lipid';
  search.dispatch('input');
  // export BEFORE the 250 ms list debounce has fired
  target.querySelector('.tl-export-csv').dispatch('click');
  target.querySelector('.tl-export-json').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetched.length >= 2, JSON.stringify(fetched));
  assert.ok(fetched[0].includes('q=lipid'), 'CSV export carries the typed term: ' + fetched[0]);
  assert.ok(fetched[1].includes('q=lipid'), 'JSON export carries the typed term: ' + fetched[1]);
  assert.ok(fetched[0].endsWith('format=csv') && fetched[1].endsWith('format=json'));
  // the list refresh is still debounced, and the delayed download matches
  await new Promise((r) => setTimeout(r, 350));
  assert.ok(calls.some((p) => p.includes('q=lipid')), 'list refreshed with the term');
  fetched.length = 0;
  target.querySelector('.tl-export-csv').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetched[0].includes('q=lipid'), 'delayed download matches the immediate one');
});

test('J1: editing the search and exporting right away uses the new term', async () => {
  const fetched = stubFetch();
  const { target } = await mounted();
  const search = target.querySelector('.tl-q');
  search.value = 'lipid';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 350)); // first term committed
  search.value = 'metabolic';
  search.dispatch('input');
  target.querySelector('.tl-export-csv').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(fetched[0].includes('q=metabolic'), 'new term in the export: ' + fetched[0]);
  assert.ok(!fetched[0].includes('lipid'), 'old term gone: ' + fetched[0]);
});

test('J1: clearing filters and exporting immediately has no stale term', async () => {
  const fetched = stubFetch();
  const { target, calls } = await mounted();
  const search = target.querySelector('.tl-q');
  search.value = 'lipid';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 350));
  target.querySelector('.tl-clear').dispatch('click');
  target.querySelector('.tl-export-csv').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(!fetched[0].includes('q='), 'no search term after clear: ' + fetched[0]);
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some((p) => p === '/api/timeline/events?limit=50'), JSON.stringify(calls));
});

test('J1: leaving Timeline cancels its pending search before a new mount', async () => {
  const first = await mounted();
  const input = first.target.querySelector('.tl-q');
  input.value = 'oldterm'; input.dispatch('input');
  page.unmount();
  await mounted();
  await new Promise((r) => setTimeout(r, 300));
  assert.equal(first.calls.some((p) => p.includes('oldterm')), false);
});

test('J1: a slow response for an older search never overwrites the newer list', async () => {
  const { ctx } = makeCtx();
  let releaseOld = null;
  ctx.api = async (path) => {
    if (path === '/api/home/catalog') return { offered: [], titles: {} };
    if (path.startsWith('/api/timeline/then-now')) return { pairs: [], count: 0 };
    if (path.includes('limit=200')) return { events: EVENTS, next_cursor: null };
    if (path.includes('q=lipid')) {
      return new Promise((res) => { releaseOld = () => res({ events: [EVENTS[0]], next_cursor: null }); });
    }
    return { events: EVENTS.slice(1), next_cursor: null };
  };
  const target = new StubElement('div');
  await page.mount(target, ctx);
  const search = target.querySelector('.tl-q');
  search.value = 'lipid';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 300)); // old fetch in flight
  search.value = 'metabolic';
  search.dispatch('input');
  await new Promise((r) => setTimeout(r, 300)); // new fetch applied
  assert.ok(releaseOld, 'the old fetch was made');
  releaseOld();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(byClass(target, 'tl-row').length, 4, 'the newer list stands');
  assert.ok(!byClass(target, 'tl-row').some((r) => r.textContent.includes('CBC with differential')),
    'the stale result was not applied');
});
