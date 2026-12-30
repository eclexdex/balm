/* ERRATA E41, literature group: the Literature team page. Each test here
 * failed on a2a8009. The reader is in New York (set before the page loads), so
 * a question asked on a US evening is stored on the next UTC day.
 * Every question, paper and reply below is synthetic. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

process.env.TZ = 'America/New_York';
const { installDom } = await import('../kit/domstub.mjs');
installDom();
const { mountLitTeam, exportText, refTokens, plainRefs, TEAM_API, COPY } = await import('../../../static/shell/lit_team.js');

const tick = async () => { for (let i = 0; i < 4; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
const idOf = (n) => `lt_${n.toString(16).padStart(24, '0')}`;
const listed = (from, count) => Array.from({ length: count }, (_, i) => ({ id: idOf(from + i), status: 'complete',
  reason: 'none', consensus: true, created: '2026-11-20T15:00:00+00:00', question: `SYNTHETIC question ${from + i}` }));
const rows = (root) => {
  const list = root.querySelector('[data-history]');
  return list ? list.querySelectorAll('li') : [];
};
const buttonIn = (node, label) => node.querySelectorAll('button').find((b) => b.textContent === label);
function review(id, question, patch = {}) {
  return { id, revision: 4, status: 'complete', consensus: true, question, created: '2026-11-20T15:00:00+00:00',
    roster: [], transcript: [], evidence: [], final: { text: 'A made-up finding.', confidence: 'low', dissent: [], citations: [] }, ...patch };
}
function mount(api, extra = {}) {
  const doc = installDom();
  const root = doc.createElement('div');
  return { root, panel: mountLitTeam(root, { updateHistory: false, history: true, api, ...extra }) };
}

/* 1. litteam-reviews-undeletable-list-capped ------------------------------- */

test('every earlier review can be reached: a whole page is listed and older ones come on request', async () => {
  const calls = [];
  const { root, panel } = mount(async (path) => {
    calls.push(path);
    if (path === TEAM_API) return { active: null, runs: listed(0, 20), more: true };
    if (path === `${TEAM_API}?before=${idOf(19)}`) return { active: null, runs: listed(20, 3), more: false };
    throw new Error(`unexpected ${path}`);
  });
  await tick();
  assert.equal(rows(root).length, 20, 'all twenty the server sent');
  const older = buttonIn(root.querySelector('[data-history]'), COPY.older);
  assert.ok(older, 'a way to the older reviews');
  older.click(); await tick();
  assert.deepEqual(calls, [TEAM_API, `${TEAM_API}?before=${idOf(19)}`]);
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent),
    Array.from({ length: 23 }, (_, n) => `SYNTHETIC question ${n}`));
  assert.equal(buttonIn(root.querySelector('[data-history]'), COPY.older), undefined, 'no more to load');
  panel.destroy();
});

test('older reviews that cannot be loaded are said so, and the list stays', async () => {
  const { root, panel } = mount(async (path) => {
    if (path === TEAM_API) return { active: null, runs: listed(0, 20), more: true };
    throw Object.assign(new Error('offline'), { code: 'network', status: 0 });
  });
  await tick();
  buttonIn(root.querySelector('[data-history]'), COPY.older).click(); await tick();
  assert.equal(rows(root).length, 20);
  assert.ok(root.querySelector('[data-history]').textContent.includes(COPY.olderFailed));
  assert.ok(buttonIn(root.querySelector('[data-history]'), COPY.older), 'it can be tried again');
  panel.destroy();
});

test('a review can be deleted from the list once the person confirms; saying no keeps it', async () => {
  const calls = [];
  const asked = [];
  let answer = false;
  const { root, panel } = mount(async (path, options = {}) => {
    calls.push([options.method || 'GET', path]);
    if (path === TEAM_API) return { active: null, runs: listed(0, 3), more: false };
    if (options.method === 'DELETE') return { deleted: path.split('/').pop() };
    throw new Error(`unexpected ${path}`);
  }, { confirm: async (o) => { asked.push(o); return answer; } });
  await tick();
  const second = rows(root)[1];
  const del = buttonIn(second, COPY.deleteReview);
  assert.ok(del, 'each earlier review has a Delete button');
  assert.ok(del.getAttribute('aria-label').includes('SYNTHETIC question 1'), 'it says which review it deletes');
  del.click(); await tick();
  assert.equal(asked.length, 1);
  assert.deepEqual([asked[0].title, asked[0].confirmText, asked[0].danger], [COPY.deleteTitle, COPY.deleteYes, true]);
  assert.ok(asked[0].body.includes('cannot be undone'));
  assert.equal(calls.filter(([m]) => m === 'DELETE').length, 0, 'nothing is deleted without a yes');
  assert.equal(rows(root).length, 3);
  answer = true;
  buttonIn(rows(root)[1], COPY.deleteReview).click(); await tick();
  assert.deepEqual(calls.at(-1), ['DELETE', `${TEAM_API}/${idOf(1)}`]);
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent), ['SYNTHETIC question 0', 'SYNTHETIC question 2']);
  panel.destroy();
});

test('a delete that fails says so and keeps the review; one already gone leaves the list', async () => {
  let fail = { code: 'network', status: 0 };
  const { root, panel } = mount(async (path, options = {}) => {
    if (path === TEAM_API) return { active: null, runs: listed(0, 2), more: false };
    if (options.method === 'DELETE') throw Object.assign(new Error('x'), fail);
    throw new Error(`unexpected ${path}`);
  }, { confirm: async () => true });
  await tick();
  buttonIn(rows(root)[0], COPY.deleteReview).click(); await tick();
  assert.equal(rows(root).length, 2);
  assert.ok(root.querySelector('[data-history]').textContent.includes(COPY.deleteFailed));
  fail = { code: 'not_found', status: 404 };   // deleted already, in another tab
  buttonIn(rows(root)[0], COPY.deleteReview).click(); await tick();
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent), ['SYNTHETIC question 1']);
  assert.ok(!root.querySelector('[data-history]').textContent.includes(COPY.deleteFailed));
  panel.destroy();
});

test('deleting every review on the first page brings the next page in', async () => {
  const calls = [];
  let gone = 0;
  const { root, panel } = mount(async (path, options = {}) => {
    calls.push(path);
    if (options.method === 'DELETE') { gone += 1; return { deleted: path.split('/').pop() }; }
    if (path === TEAM_API) return gone ? { active: null, runs: listed(1, 1), more: false } : { active: null, runs: listed(0, 1), more: true };
    throw new Error(`unexpected ${path}`);
  }, { confirm: async () => true });
  await tick();
  buttonIn(rows(root)[0], COPY.deleteReview).click(); await tick();
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent), ['SYNTHETIC question 1']);
  assert.equal(calls.filter((p) => p === TEAM_API).length, 2);
  panel.destroy();
});

/* 9. litteam-hormone-abbrev-as-evidence-key -------------------------------- */

test('a hormone or a gene variant written as an E-number is not drawn as a paper (the engine\'s own table)', () => {
  const table = JSON.parse(readFileSync(new URL('../../fixtures/e41_not_a_paper.json', import.meta.url), 'utf8'));
  for (const [text, papers] of table.cases) {
    assert.deepEqual(refTokens(text).filter((t) => t.ref).map((t) => t.ref), papers, text);
  }
  assert.equal(plainRefs('Higher estradiol (E2) and estrone (E1) levels were seen [E3].'),
    'Higher estradiol (E2) and estrone (E1) levels were seen [3].');
  assert.equal(plainRefs('E4 has no data, unlike E2. Carriers of APOE E4 fared worse.'),
    'Paper 4 has no data, unlike paper 2. Carriers of APOE E4 fared worse.');
});

/* 11. litteam-utc-day ------------------------------------------------------ */

test('a review is dated with the reader\'s own day, in the file and in the list', async () => {
  const created = '2026-11-25T01:30:00+00:00';   // 24 November, 20:30 in New York
  const text = exportText({ id: idOf(1), question: 'SYNTHETIC question', created, consensus: true,
    final: { text: 'A made-up finding [E1].', confidence: 'low', dissent: [] }, evidence: [] });
  assert.ok(text.split('\n').includes('Asked: 2026-11-24'), text);
  assert.ok(exportText({ id: idOf(1), created: '2026-11-25', final: {}, evidence: [] }).split('\n').includes('Asked: 2026-11-25'),
    'a bare date is kept as it is');
  const { root, panel } = mount(async () => ({ active: null, runs: [{ id: idOf(2), status: 'complete', created, question: 'SYNTHETIC question' }] }));
  await tick();
  const row = rows(root)[0].textContent;
  assert.ok(row.includes('Nov 24, 2026') && !row.includes('Nov 25'), row);
  panel.destroy();
});

/* 12. litteam-typed-question-lost ------------------------------------------ */

test('a question being typed is kept when an earlier review is opened; an empty box takes the review\'s question', async () => {
  const older = review(idOf(3), 'SYNTHETIC earlier question');
  const api = async (path) => (path === TEAM_API
    ? { active: null, runs: [{ id: older.id, status: 'complete', created: older.created, question: older.question }], more: false }
    : older);
  const typing = mount(api);
  await tick();
  const box = typing.root.querySelector('textarea');
  box.value = 'SYNTHETIC new question I was still typing about statins';
  rows(typing.root)[0].querySelector('button').click(); await tick();
  assert.equal(typing.panel.getState().run.id, older.id, 'the earlier review is on screen');
  assert.equal(box.value, 'SYNTHETIC new question I was still typing about statins');
  typing.panel.destroy();

  const empty = mount(api);
  await tick();
  rows(empty.root)[0].querySelector('button').click(); await tick();
  assert.equal(empty.root.querySelector('textarea').value, 'SYNTHETIC earlier question');
  empty.panel.destroy();
});

test('a question the page itself put in the box gives way to the next review opened', async () => {
  const first = review(idOf(4), 'SYNTHETIC first question');
  const second = review(idOf(5), 'SYNTHETIC second question');
  const { root, panel } = mount(async (path) => (path.endsWith(second.id) ? second : first), { history: false });
  await panel.open(first.id);
  assert.equal(root.querySelector('textarea').value, 'SYNTHETIC first question');
  await panel.open(second.id);
  assert.equal(root.querySelector('textarea').value, 'SYNTHETIC second question');
  panel.destroy();
});

/* Second review, non-blocking: two tabs ------------------------------------ */

const gone = () => Object.assign(new Error('not found'), { code: 'not_found', status: 404 });

test('older reviews still load after the last one shown was deleted in another tab', async () => {
  const calls = [];
  const { root, panel } = mount(async (path) => {
    calls.push(path);
    if (path === TEAM_API) return { active: null, runs: listed(0, 20), more: true };
    if (path === `${TEAM_API}?before=${idOf(19)}` || path === `${TEAM_API}?before=${idOf(18)}`) throw gone();
    if (path === `${TEAM_API}?before=${idOf(17)}`) return { active: null, runs: listed(20, 3), more: false };
    throw new Error(`unexpected ${path}`);
  });
  await tick();
  buttonIn(root.querySelector('[data-history]'), COPY.older).click(); await tick(); await tick();
  assert.deepEqual(calls, [TEAM_API, `${TEAM_API}?before=${idOf(19)}`, `${TEAM_API}?before=${idOf(18)}`,
    `${TEAM_API}?before=${idOf(17)}`]);
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent),
    [...Array.from({ length: 18 }, (_, n) => `SYNTHETIC question ${n}`), ...[20, 21, 22].map((n) => `SYNTHETIC question ${n}`)],
    'the two deleted elsewhere have left the list and the older ones are in');
  assert.ok(!root.querySelector('[data-history]').textContent.includes(COPY.olderFailed));
  assert.equal(buttonIn(root.querySelector('[data-history]'), COPY.older), undefined, 'no more to load');
  panel.destroy();
});

test('when every review shown was deleted in another tab, the list is read afresh', async () => {
  const calls = [];
  let fresh = false;
  const { root, panel } = mount(async (path) => {
    calls.push(path);
    if (path === TEAM_API) return fresh ? { active: null, runs: listed(5, 2), more: false } : { active: null, runs: listed(0, 2), more: true };
    if (path.startsWith(`${TEAM_API}?before=`)) { fresh = true; throw gone(); }
    throw new Error(`unexpected ${path}`);
  });
  await tick();
  buttonIn(root.querySelector('[data-history]'), COPY.older).click(); await tick(); await tick();
  assert.deepEqual(calls, [TEAM_API, `${TEAM_API}?before=${idOf(1)}`, `${TEAM_API}?before=${idOf(0)}`, TEAM_API]);
  assert.deepEqual(rows(root).map((li) => li.querySelector('button').textContent), ['SYNTHETIC question 5', 'SYNTHETIC question 6']);
  assert.ok(!root.querySelector('[data-history]').textContent.includes(COPY.olderFailed));
  panel.destroy();
});
