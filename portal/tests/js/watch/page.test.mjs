/* Watch page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson:
 * NO lane-local stub — import tests/js/kit/domstub.mjs).
 * Run: node --test tests/js/watch/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/watch/page.js')).default;

const BOARD = {
  today: '2026-11-07',
  overdue: [{
    id: 'i1', title: 'Quarterly lab panel', category: 'lab',
    cadence_n: 3, cadence_unit: 'm', cadence_label: 'every 3 months',
    anchor_date: '2026-04-01', next_due: '2026-07-01', band: 'overdue',
    days_off: -129, snoozed_until: '', archived: false, n_events: 0,
    last_done: null, artifact_ref: null, note: '',
  }],
  due7: [{
    id: 'i2', title: 'Weekly weight check', category: 'other',
    cadence_n: 1, cadence_unit: 'w', cadence_label: 'every 1 week',
    anchor_date: '2026-11-02', next_due: '2026-11-09', band: 'due7',
    days_off: 2, snoozed_until: '', archived: false, n_events: 1,
    last_done: '2026-11-02', artifact_ref: null, note: '',
  }],
  upcoming: [{
    id: 'i3', title: 'Annual imaging check', category: 'imaging',
    cadence_n: 12, cadence_unit: 'm', cadence_label: 'every 12 months',
    anchor_date: '2025-12-01', next_due: '2026-12-01', band: 'upcoming',
    days_off: 24, snoozed_until: '', archived: false, n_events: 1,
    last_done: '2025-12-01', artifact_ref: 'imaging-study-42', note: 'with contrast',
  }],
  counts: { overdue: 1, due7: 1, upcoming: 1 },
  done_last30: 2, notifications: 'none',
};
const SUMMARY = { overdue: 1, due7: 1, upcoming: 1, items: 3, archived: 0,
                  done_last30: 2, as_of: '2026-11-07T00:00:00Z' };
const DETAIL = {
  item: { ...BOARD.upcoming[0] },
  events: [{ id: 'e1', item_id: 'i3', done_date: '2025-12-01',
             note: 'clear scan', created: '2025-12-01T09:00:00Z' }],
};

function makeCtx({ board = BOARD, summary = SUMMARY, failBoard = false,
                   consent = false } = {}) {
  const calls = [];
  const err = (code, status) => {
    const e = new Error(code); e.code = code; e.status = status; return e;
  };
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/watch/board') {
      if (failBoard) throw err(consent ? 'consent_required' : 'internal',
                               consent ? 409 : 500);
      return board;
    }
    if (path === '/api/watch/summary') return summary;
    if (path === '/api/watch/items' && (!opts.method || opts.method === 'POST')) {
      if (opts.method === 'POST') {
        if (consent) throw err('consent_required', 409);
        return { item: { id: 'i9', ...opts.body, next_due: '2027-02-10',
                         band: 'upcoming', days_off: 95, n_events: 0,
                         last_done: null, snoozed_until: '',
                         archived: false,
                         cadence_label: `every ${opts.body.cadence_n} months` } };
      }
      return { items: board.overdue.concat(board.due7, board.upcoming), count: 3 };
    }
    if (path === '/api/watch/items/i3') {
      if (opts.method === 'PATCH') {
        return { item: { ...DETAIL.item, ...opts.body } };
      }
      if (opts.method === 'DELETE') return { deleted: 'i3', events_deleted: 1 };
      return DETAIL;
    }
    if (path === '/api/watch/items/i3/done' && opts.method === 'POST') {
      if (consent) throw err('consent_required', 409);
      return {
        event: { id: 'e2', item_id: 'i3', done_date: opts.body.done_date,
                 note: opts.body.note || '', created: 'x' },
        item: { ...DETAIL.item, next_due: '2027-12-01', days_off: 389,
                band: 'upcoming', n_events: 2, last_done: opts.body.done_date,
                snoozed_until: '' },
      };
    }
    if (path === '/api/watch/items/i1/done' && opts.method === 'POST') {
      return {
        event: { id: 'e9', item_id: 'i1', done_date: '2026-11-07', note: '', created: 'x' },
        item: { ...BOARD.overdue[0], next_due: '2027-02-07', days_off: 92,
                band: 'upcoming', n_events: 1 },
      };
    }
    if (path === '/api/watch/items/i3/snooze' && opts.method === 'POST') {
      return { item: { ...DETAIL.item, snoozed_until: '2026-12-08',
                       next_due: '2026-12-08', days_off: 31, band: 'upcoming' } };
    }
    if (path === '/api/watch/items/i1/snooze' && opts.method === 'POST') {
      return { item: { ...BOARD.overdue[0], snoozed_until: '2026-11-14',
                       next_due: '2026-11-14', days_off: 7, band: 'due7' } };
    }
    if (path === '/api/watch/items/i3/events/e1' && opts.method === 'DELETE') {
      return { deleted: 'e1', item: { ...DETAIL.item, n_events: 0, last_done: null } };
    }
    if (path === '/api/watch/demo-seed' && opts.method === 'POST') {
      if (consent) throw err('consent_required', 409);
      return { seeded: 5, ids: ['d1', 'd2', 'd3', 'd4', 'd5'] };
    }
    throw new Error('unexpected ' + path + ' ' + JSON.stringify(opts));
  };
  return {
    ctx: { api, upload: async () => ({}), nav: () => {},
           user: { display_name: 'Syn' }, route: 'lane', params: {} },
    calls,
  };
}

async function mounted(opts) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, ctx, calls };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
function btn(root, text) {
  return qa(root, 'button').find((b) => b.textContent === text) || null;
}
function lastCall(calls, path, method) {
  const c = [...calls].reverse().find(
    (x) => x.path === path && (x.opts.method || 'GET') === method);
  return c || null;
}

test('mount renders head, D11 note, summary chips, three board sections', async () => {
  const { target } = await mounted();
  assert.ok(q(target, 'h1').textContent.includes('Care watch'));
  // D11 stated plainly
  const note = q(target, '.w-nonotify');
  assert.ok(note, 'no-notification note present');
  assert.ok(note.textContent.includes('No notifications are sent.'));
  assert.ok(note.textContent.includes('no email'));
  assert.ok(note.textContent.includes('no push'));
  // chips
  assert.ok(target.textContent.includes('Overdue: 1'));
  assert.ok(target.textContent.includes('Due in 7 days: 1'));
  // sections in order
  const heads = qa(target, '.w-sechead').map((x) => x.textContent);
  assert.equal(heads.length, 3);
  assert.ok(heads[0].includes('Overdue'));
  assert.ok(heads[1].includes('next 7 days'));
  assert.ok(heads[2].includes('Upcoming'));
  // rows carry honest due text + category chip
  const rows = qa(target, '.w-row');
  assert.equal(rows.length, 3);
  assert.ok(rows[0].textContent.includes('129 days overdue'));
  assert.ok(rows[1].textContent.includes('in 2 days'));
  assert.ok(rows[2].textContent.includes('Annual imaging check'));
  assert.ok(rows[2].textContent.includes('every 12 months'));
});

test('explicit test-mode empty board: demo seed button works', async () => {
  const { target, calls } = await mounted({
    board: { today: '2026-11-07', overdue: [], due7: [], upcoming: [],
             counts: { overdue: 0, due7: 0, upcoming: 0 }, done_last30: 0,
             notifications: 'none', demo_enabled: true },
    summary: { overdue: 0, due7: 0, upcoming: 0, items: 0, archived: 0,
               done_last30: 0 },
  });
  assert.ok(target.textContent.includes('Nothing on the watch board'));
  const seed = btn(target, 'Load demo set');
  assert.ok(seed);
  seed.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/demo-seed', 'POST');
  assert.ok(c, 'demo-seed POST fired');
  // board refetched after seeding
  assert.ok(calls.filter((x) => x.path === '/api/watch/board').length >= 2);
});

test('one-tap Done fires POST, toasts, refetches board', async () => {
  const { target, calls } = await mounted();
  const row = qa(target, '.w-row')[0];
  const doneBtn = qa(row, 'button').find((b) => b.textContent === 'Done');
  assert.ok(doneBtn);
  await doneBtn.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items/i1/done', 'POST');
  assert.ok(c, 'done POST fired');
  // QA 2026-11-09: "done today" is the day on the person's own calendar
  const d = new Date();
  const local = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  assert.deepEqual(c.opts.body, { done_date: local });
  assert.ok(calls.filter((x) => x.path === '/api/watch/board').length >= 2);
});

test('Snooze 1w quick button posts days:7', async () => {
  const { target, calls } = await mounted();
  const row = qa(target, '.w-row')[0];
  const sn = qa(row, 'button').find((b) => b.textContent === 'Put off 1 week');
  assert.ok(sn);
  await sn.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items/i1/snooze', 'POST');
  assert.ok(c && c.opts.body.days === 7);
});

test('row click (and Enter key) opens detail with done log + undo', async () => {
  const { target, calls } = await mounted();
  const row = qa(target, '.w-row')[2];
  row.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(target.textContent.includes('Times it was done'));
  assert.ok(target.textContent.includes('clear scan'));
  assert.ok(target.textContent.includes('Dec 1, 2025'), 'dates read as dates');
  assert.ok(target.textContent.includes('Reference'));
  assert.ok(target.textContent.includes('imaging-study-42'));
  assert.doesNotMatch(target.textContent, /Cadence|Anchor date|Linked artifact/);
  const undo = btn(target, 'Remove');
  assert.ok(undo);
  await undo.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(lastCall(calls, '/api/watch/items/i3/events/e1', 'DELETE'));
  // keyboard path: back to board, Enter on a row also opens detail
  const back = btn(target, '← All tracked items');
  assert.ok(back);
  await back.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const row2 = qa(target, '.w-row')[2];
  row2.dispatch('keydown', { key: 'Enter', preventDefault: () => {} });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(target.textContent.includes('Times it was done'));
});

test('log-done form sends date + note payload', async () => {
  const { target, calls } = await mounted();
  qa(target, '.w-row')[2].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const d = q(target, '.w-done-date');
  const n = q(target, '.w-done-note');
  assert.ok(d && n);
  d.value = '2026-11-10';
  n.value = 'drawn at synthetic clinic';
  await btn(target, 'Save as done').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items/i3/done', 'POST');
  assert.deepEqual(c.opts.body,
    { done_date: '2026-11-10', note: 'drawn at synthetic clinic' });
});

test('detail snooze buttons post their day counts', async () => {
  const { target, calls } = await mounted();
  qa(target, '.w-row')[2].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  await btn(target, '1 month').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items/i3/snooze', 'POST');
  assert.equal(c.opts.body.days, 30);
});

test('add form: invalid input fires zero POSTs; valid posts clean payload', async () => {
  const { target, calls } = await mounted();
  await btn(target, 'Add something to track').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(target.textContent.includes('What do you want to keep track of?'));
  assert.ok(target.textContent.includes('Start tracking'));
  // clear the title -> validation error, no POST
  const title = qa(target, '.field input')[0];
  title.value = '';
  title.dispatch('input');
  await btn(target, 'Start tracking').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(lastCall(calls, '/api/watch/items', 'POST'), null);
  assert.ok(target.textContent.includes('Say what you want to keep track of.'));
  assert.equal(qa(target, '.w-err').length, 1);
  // fill it back in (the form was redrawn with the message: type into the field now on screen)
  const shown = q(target, '#w-f-title');
  shown.value = 'Synthetic new tracker';
  shown.dispatch('input');
  assert.equal(qa(target, '.w-err').length, 0, 'the message clears once the field is filled in');
  await btn(target, 'Start tracking').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items', 'POST');
  assert.ok(c);
  assert.equal(c.opts.body.title, 'Synthetic new tracker');
  assert.equal(c.opts.body.category, 'lab');
  assert.equal(c.opts.body.cadence_n, 3);
  assert.equal(c.opts.body.cadence_unit, 'm');
});

test('board failure degrades visibly, never shows stale rows', async () => {
  const { target } = await mounted({ failBoard: true });
  assert.equal(qa(target, '.w-row').length, 0);
  assert.ok(target.textContent.includes('unavailable'));
  assert.ok(q(target, '.w-nonotify'), 'D11 note still present when degraded');
});

test('consent block on add shows the consent message', async () => {
  const { target, calls } = await mounted({ consent: true });
  await btn(target, 'Add something to track').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  const title = qa(target, '.field input')[0];
  title.value = 'blocked tracker';
  title.dispatch('input');
  await btn(target, 'Start tracking').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(lastCall(calls, '/api/watch/items', 'POST'), 'POST did fire');
  // toasts render into document.body's toast region, not the mount target
  const body = (typeof document !== 'undefined' && document.body)
    ? document.body.textContent : '';
  assert.ok(body.toLowerCase().includes('consent'),
    'consent surfaced via toast');
});

test('archive + delete use confirm and the right verbs', async () => {
  const { target, calls } = await mounted();
  qa(target, '.w-row')[2].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  // archive: no confirm needed
  await btn(target, 'Archive').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  let c = lastCall(calls, '/api/watch/items/i3', 'PATCH');
  assert.ok(c && c.opts.body.archived === true);
  // delete: danger confirm then DELETE
  let asked = null;
  const orig = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked = opts; return true; };
  try {
    await btn(target, 'Delete').dispatch('click');
    await new Promise((r) => setTimeout(r, 20));
  } finally {
    ui.confirmDialog = orig;
  }
  assert.ok(asked && asked.danger === true, 'danger confirm dialog used');
  c = lastCall(calls, '/api/watch/items/i3', 'DELETE');
  assert.ok(c);
});

test('no inline style attributes anywhere (CSP §4)', async () => {
  const { target } = await mounted();
  const walk = (n, found) => {
    if (n.nodeType === 1 && n.hasAttribute && n.hasAttribute('style')) found.push(n);
    for (const c of n.childNodes || []) walk(c, found);
    return found;
  };
  const found = walk(target, []);
  assert.deepEqual(found, []);
});

test('every row is keyboard-operable (tabindex + role)', async () => {
  const { target } = await mounted();
  for (const row of qa(target, '.w-row')) {
    assert.equal(row.getAttribute('tabindex'), '0');
    assert.equal(row.getAttribute('role'), 'button');
    assert.ok(row.getAttribute('aria-label'));
  }
  for (const b of qa(target, 'button')) {
    assert.notEqual(b.getAttribute('aria-label'), undefined);
  }
});


// ---------------------------------------------------------------- QA 2026-11-09
test('the top of the page says what the card is for; rows speak in plain words and dates', async () => {
  const { target } = await mounted();
  assert.ok(target.textContent.includes('Keep track of care that comes round again'));
  const row = qa(target, '.w-row')[2];
  assert.match(row.textContent, /next due [A-Z][a-z]{2} \d{1,2}, \d{4}/);
  assert.doesNotMatch(row.textContent, /next \d{4}-\d{2}-\d{2}/);
  const badges = qa(target, '.w-row .badge').map((b) => b.textContent);
  assert.ok(badges.some((t) => ['Lab test', 'Scan or imaging', 'Visit or appointment', 'Something else'].includes(t)), badges.join('|'));
  assert.ok(!badges.includes('lab') && !badges.includes('imaging'));
});

test('Edit opens the form filled with the item (it used to show nothing) and saves with PATCH', async () => {
  const { target, calls } = await mounted();
  qa(target, '.w-row')[2].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  await btn(target, 'Edit').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(target.textContent.includes('Edit tracked item'));
  assert.equal(q(target, '#w-f-title').getAttribute('value'), 'Annual imaging check', 'title is pre-filled');
  assert.ok(q(target, '#w-f-note'), 'note field present');
  assert.equal(q(target, '#w-f-ref').getAttribute('value'), 'imaging-study-42', 'the reference is kept and shown');
  // the detail is hidden while editing, and Cancel brings it back
  await btn(target, 'Cancel').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(target.textContent.includes('Times it was done'));
  await btn(target, 'Edit').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  const title = q(target, '#w-f-title');
  title.value = 'Yearly scan';
  title.dispatch('input');
  await btn(target, 'Save changes').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const c = lastCall(calls, '/api/watch/items/i3', 'PATCH');
  assert.ok(c, 'PATCH fired');
  assert.equal(c.opts.body.title, 'Yearly scan');
  assert.equal(c.opts.body.artifact_ref, 'imaging-study-42');
});

test('the add form shows when the item will next be due, for the cadence actually chosen', async () => {
  const { target } = await mounted();
  await btn(target, 'Add something to track').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  const anchor = q(target, '#w-f-anchor');
  anchor.value = '2026-01-31';
  anchor.dispatch('input');
  assert.match(q(target, '.w-preview').textContent, /next be due on Apr 30, 2026/, '3 months from Jan 31, clamped');
  const n = q(target, '#w-f-n');
  n.value = '1';
  n.dispatch('input');
  assert.match(q(target, '.w-preview').textContent, /next be due on Feb 28, 2026/);
  assert.equal(q(target, '.w-more').hasAttribute('open'), false, 'the record reference is folded away');
});
