/* Fix round E41, the Ask page: every earlier conversation can be reached, page by page.
 * Browser-strict kit DOM stub; synthetic data only.
 * Run: node --test tests/js/ask/e41_ask.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/ask/page.js')).default;
const { COPY } = await import('../../../static/lanes/ask/model.js');

const overviewOf = (over = {}) => ({ ready: true, consents: { store: true, ai_processing: true, swarm: true }, needs: [],
  sources: [], records: 0, threads: [], threads_next: null, examples: [], limits: { question_max: 600, thread_turns: 12 },
  notes: { ai: '', not_in_records: 'Your records here do not say.' }, today: '2026-11-10', ...over });
const thread = (n) => ({ thread_id: n.toString(16).padStart(16, '0'), question: `Synthetic question ${n}?`, turns: 1,
  last_asked: `2026-11-${String(1 + (n % 28)).padStart(2, '0')}T10:00:00+00:00`, last_outcome: 'not_in_records' });

function makeCtx(pages) {
  const calls = [];
  const api = async (path, opts = {}) => {
    const key = `${opts.method || 'GET'} ${path}`;
    calls.push(key);
    if (Object.hasOwn(pages, key)) {
      const v = pages[key];
      if (v instanceof Error) throw v;
      return v;
    }
    throw new Error(`unexpected ${key}`);
  };
  return { ctx: { api, upload: async () => ({}), nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls };
}
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const listed = (root) => qa(root, '.ask-thread-open').map((b) => b.textContent);

test('the history shows a button for older conversations and lists them after the ones shown', async () => {
  const first = [thread(40), thread(39)];
  const older = [thread(38), thread(37)];
  const oldest = [thread(1)];
  const { ctx, calls } = makeCtx({
    'GET /api/ask/overview': overviewOf({ threads: first, threads_next: first[1].thread_id }),
    [`GET /api/ask/threads?before=${first[1].thread_id}`]: { threads: older, count: 2, next: older[1].thread_id },
    [`GET /api/ask/threads?before=${older[1].thread_id}`]: { threads: oldest, count: 1 },
  });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  assert.deepEqual(listed(target), ['Synthetic question 40?', 'Synthetic question 39?']);
  btn(target, COPY.older).click();
  await settle();
  assert.deepEqual(listed(target), ['Synthetic question 40?', 'Synthetic question 39?', 'Synthetic question 38?',
    'Synthetic question 37?']);
  btn(target, COPY.older).click();
  await settle();
  assert.equal(listed(target).at(-1), 'Synthetic question 1?');
  assert.equal(btn(target, COPY.older), null, 'no button once the oldest is listed');
  assert.deepEqual(calls.filter((c) => c.includes('before=')), [
    `GET /api/ask/threads?before=${first[1].thread_id}`, `GET /api/ask/threads?before=${older[1].thread_id}`]);
  page.unmount();
});

test('no button when every conversation is already listed', async () => {
  const { ctx } = makeCtx({ 'GET /api/ask/overview': overviewOf({ threads: [thread(2), thread(1)] }) });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  assert.equal(listed(target).length, 2);
  assert.equal(btn(target, COPY.older), null);
  page.unmount();
});

test('a conversation deleted meanwhile refreshes the list instead of failing', async () => {
  const first = [thread(5)];
  const gone = new Error('not found'); gone.code = 'not_found'; gone.status = 404;
  const { ctx, calls } = makeCtx({
    'GET /api/ask/overview': overviewOf({ threads: first, threads_next: first[0].thread_id }),
    [`GET /api/ask/threads?before=${first[0].thread_id}`]: gone,
    'GET /api/ask/threads': { threads: [thread(4)], count: 1 },
  });
  const target = new StubNode('div');
  await page.mount(target, ctx);
  btn(target, COPY.older).click();
  await settle();
  assert.ok(calls.includes('GET /api/ask/threads'));
  assert.deepEqual(listed(target), ['Synthetic question 4?']);
  page.unmount();
});
