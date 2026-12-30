/* Visit page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson:
 * NO lane-local stub — import tests/js/kit/domstub.mjs).
 * Run: node --test tests/js/visit/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/visit/page.js')).default;

const VISITS = [
  { id: 'v1', visit_date: '2026-11-01', facility: 'Alpha Clinic',
    provider: 'Dr. Ada Fake', reason: 'check-up', summary: 'fine',
    n_attachments: 1, n_followups_open: 1, n_followups: 2 },
  { id: 'v2', visit_date: '2026-03-02', facility: 'Beta Hospital',
    provider: '', reason: 'labs', summary: '', n_attachments: 0,
    n_followups_open: 0, n_followups: 0 },
  { id: 'v3', visit_date: '2025-12-31', facility: 'Gamma',
    provider: '', reason: '', summary: '', n_attachments: 0,
    n_followups_open: 0, n_followups: 0 },
];
const SUMMARY = {
  visits: 3, this_year: 2, attachments: 1, followups_open: 1,
  followups_overdue: 0,
  last_visit: { date: '2026-11-01', facility: 'Alpha Clinic' },
  next_upcoming: { kind: 'followup', date: '2026-12-01', label: 'book labs' },
};
const DETAIL = {
  visit: { ...VISITS[0], provider_contact_id: 'careteam-a1' },
  followups: [{ id: 'f1', due: '2026-12-01', done: false, text: 'book labs' }],
  attachments: [{ id: 'a1', blob_id: 'b1', name: 'note.txt', size: 9,
                  mime: 'text/plain' }],
};

const PEOPLE = [
  { id: 'careteam-a1', name: 'Dr. Ada Example', role: 'physician', org: 'Alpha Clinic' },
  { id: 'careteam-b2', name: 'Example Pharmacy', role: 'pharmacy', org: '' },
];

function makeCtx({ visits = VISITS, summary = SUMMARY, failList = false,
                   consent = false, people = PEOPLE, failPeople = false,
                   postError = null, fupError = null } = {}) {
  const calls = [];
  const err = (code, status) => { const e = new Error(code); e.code = code; e.status = status; return e; };
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/careteam/people') {
      if (failPeople) throw err('not_found', 404);
      return { people, count: people.length };
    }
    if (path === '/api/visit/visits' && !opts.method) {
      if (failList) throw err(consent ? 'consent_required' : 'internal', consent ? 409 : 500);
      return { visits, count: visits.length, years: [...new Set(visits.map((v) => v.visit_date.slice(0, 4)))].sort().reverse() };
    }
    if (path === '/api/visit/summary') {
      if (failList) throw err('internal', 500);
      return summary;
    }
    if (path === '/api/visit/visits/v1') return DETAIL;
    if (path === '/api/visit/visits/v1/followups' && opts.method === 'POST') {
      if (fupError) throw fupError;
      return { followup: { id: 'f2', due: opts.body.due, done: false, text: opts.body.text } };
    }
    if (path === '/api/visit/followups/f1' && opts.method === 'PATCH') {
      return { followup: { ...DETAIL.followups[0], done: opts.body.done } };
    }
    if (path === '/api/visit/followups/f1' && opts.method === 'DELETE') {
      return { deleted: 'f1' };
    }
    if (path === '/api/visit/visits/v1/attachments/a1' && opts.method === 'DELETE') {
      return { deleted: 'a1', blob_shredded: true };
    }
    if (path === '/api/visit/visits/v1' && opts.method === 'DELETE') {
      return { deleted: 'v1', attachments_shredded: 1, followups_deleted: 1 };
    }
    if (path === '/api/visit/visits' && opts.method === 'POST') {
      if (postError) throw postError;
      return { visit: { id: 'v9', ...opts.body, n_attachments: 0, n_followups_open: 0 } };
    }
    if (path === '/api/visit/visits/v1' && opts.method === 'PATCH') {
      return { visit: { ...DETAIL.visit, ...opts.body } };
    }
    throw new Error('unexpected ' + path + ' ' + JSON.stringify(opts));
  };
  const upload = async (path, files) => {
    calls.push({ path, opts: { upload: files.map((f) => f.name) } });
    return { attachments: [{ id: 'a2', blob_id: 'b2' }], count: files.length };
  };
  return { ctx: { api, upload, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls };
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

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function openFirst(target) {
  qa(target, '.v-row')[0].dispatch('keydown', { key: 'Enter' });
  await tick();
}
function fieldOf(root, label) {
  return qa(root, '.field').find((f) => q(f, 'label').textContent === label);
}

test('mount: plain intro, summary chips, year groups and rows', async () => {
  const { target } = await mounted();
  assert.equal(q(target, 'h1').textContent, 'Visits');
  assert.match(q(target, '.v-intro').textContent,
    /appointments and hospital stays.*Add a visit/);
  assert.ok(!/encounters|timeline first/.test(target.textContent));
  assert.ok(target.textContent.includes('Next follow-up: Dec 1, 2026'));
  assert.ok(target.textContent.includes('Last visit: Nov 1, 2026'));
  const years = qa(target, '.v-yearhead');
  assert.equal(years.length, 2);
  assert.ok(years[0].textContent.startsWith('2026'));
  assert.equal(qa(target, '.v-row').length, 3);
  assert.ok(qa(target, '.v-row')[0].textContent.includes('Alpha Clinic'));
  assert.equal(q(qa(target, '.v-row')[0], '.v-date').textContent, 'Nov 1, 2026');
  assert.ok(q(target, '.v-q'), 'search input present');
});

test('empty account: one clear first step, no row of zeros, no filters', async () => {
  const { target } = await mounted({ visits: [], summary: { visits: 0 } });
  assert.ok(target.textContent.includes('No visits yet'));
  assert.ok(target.textContent.includes('Add your first visit'));
  assert.equal(qa(target, '.badge').length, 0, 'no "Visits: 0" chip');
  assert.ok(q(target, '.v-filters').hasAttribute('hidden'),
    'nothing to search or filter yet');
  assert.equal(qa(target, 'button').filter(
    (b) => b.textContent === 'Add visit').length, 1);
});

test('search + year filter narrow the list client-side', async () => {
  const { target } = await mounted();
  const input = q(target, '.v-q');
  input.value = 'beta';
  input.dispatch('input');
  assert.equal(qa(target, '.v-row').length, 1);
  input.value = 'zzz';
  input.dispatch('input');
  assert.match(q(target, '.empty').textContent, /Nothing matches/);
  input.value = '';
  input.dispatch('input');
  const sel = q(target, '.v-year');
  sel.value = '2025';
  sel.dispatch('change');
  assert.equal(qa(target, '.v-row').length, 1);
  assert.ok(qa(target, '.v-row')[0].textContent.includes('Gamma'));
});

test('row Enter opens the visit; the care-team link shows a name, never an id',
  async () => {
    const { target } = await mounted();
    await openFirst(target);
    const detail = q(target, '.lane-visit');
    assert.ok(!detail.textContent.includes('careteam-a1'), 'no raw contact id');
    assert.match(detail.textContent, /In your care team/);
    assert.match(detail.textContent, /Dr\. Ada Example \(Alpha Clinic\)/);
    assert.match(detail.textContent, /Alpha Clinic, Nov 1, 2026/);
    assert.ok(detail.textContent.includes('book labs'));
    assert.ok(detail.textContent.includes('Due Dec 1, 2026'));
    assert.ok(detail.textContent.includes('Download note.txt (9 B)'));
    // the list tools are out of the way while one visit is open
    assert.ok(q(target, '.v-toolbar').hasAttribute('hidden'));
    const back = btn(target, '← All visits');
    back.click();
    assert.equal(qa(target, '.v-row').length, 3);
    assert.ok(!q(target, '.v-toolbar').hasAttribute('hidden'));
  });

test('a link from another card opens that visit; one that is gone leaves the list', async () => {
  const a = makeCtx();
  a.ctx.open = { type: 'visit', id: 'v1' };
  const target = new StubNode('div');
  await page.mount(target, a.ctx);
  assert.match(q(target, '.lane-visit').textContent, /Alpha Clinic, Nov 1, 2026/);
  assert.ok(q(target, '.v-toolbar').hasAttribute('hidden'), 'the visit is open, not the list');
  assert.equal(a.calls.filter((c) => c.path === '/api/visit/visits/v1').length, 1);
  btn(target, '← All visits').click();
  assert.equal(qa(target, '.v-row').length, 3);

  // a visit that is gone: the list stays, and the page says why nothing opened
  const gone = makeCtx();
  gone.ctx.open = { type: 'visit', id: 'gone' };
  const said = [];
  const realToast = ui.toast;
  ui.toast = (text, tone) => { said.push([text, tone]); };
  try {
    const t1 = new StubNode('div');
    await page.mount(t1, gone.ctx);
    assert.equal(qa(t1, '.v-row').length, 3);
    assert.ok(!q(t1, '.v-toolbar').hasAttribute('hidden'));
    assert.deepEqual(said, [['That visit could not be opened. It may have been deleted.', 'hold']]);
  } finally { ui.toast = realToast; }
  // another card's kind of record, no target, or a malformed one: the card opens as usual
  for (const open of [{ type: 'study', id: 'v1' }, null, 'visit:v1', { type: 'visit' }]) {
    const b = makeCtx();
    b.ctx.open = open;
    const t2 = new StubNode('div');
    await page.mount(t2, b.ctx);
    assert.equal(qa(t2, '.v-row').length, 3, JSON.stringify(open));
    assert.ok(!q(t2, '.v-toolbar').hasAttribute('hidden'));
    assert.ok(!b.calls.some((c) => /^\/api\/visit\/visits\/[^/]+$/.test(c.path)), 'nothing is fetched for it');
  }
});

test('a linked contact who is gone is described, not dumped', async () => {
  const { target } = await mounted({ failPeople: true });
  await openFirst(target);
  const text = q(target, '.lane-visit').textContent;
  assert.match(text, /Someone no longer in your care team/);
  assert.ok(!text.includes('careteam-a1'));
});

test('failed list shows a plain banner, never fake rows', async () => {
  const { target } = await mounted({ failList: true });
  assert.ok(q(target, '.degraded'), 'degraded banner present');
  assert.match(q(target, '.degraded').textContent,
    /Visits cannot be reached right now/);
  assert.equal(qa(target, '.v-row').length, 0);
  assert.match(q(target, '.empty').textContent, /could not be loaded/);
});

test('consent block says which permission and where to turn it on', async () => {
  const { target } = await mounted({ failList: true, consent: true });
  assert.match(target.textContent,
    /needs your permission to store data\. Turn it on under Account, then Consents\./);
});

test('add form: exactly one way to add on screen at a time', async () => {
  const { target, calls } = await mounted();
  btn(target, 'Add visit').click();
  // the opener is hidden with the list tools; the form saves with its own
  // words, so "Add visit" is never on screen twice
  assert.ok(q(target, '.v-toolbar').hasAttribute('hidden'));
  const form = qa(target, 'section').find((x) => !x.hasAttribute('hidden')
    && x.textContent.includes('Add a visit'));
  assert.ok(form, 'form shown');
  assert.equal(qa(form, 'button').filter(
    (b) => b.textContent === 'Add visit').length, 0);
  assert.deepEqual(qa(form, 'label').map((l) => l.textContent), [
    'Date of the visit', 'Clinic or hospital', 'Who you saw',
    'Link to someone in your care team (optional)', 'Reason for the visit',
    'What happened']);
  for (const l of qa(form, 'label')) {
    assert.ok(q(form, '#' + l.getAttribute('for')), l.textContent);
  }
  assert.ok(!/contact id|optional link|synthetic/i.test(form.textContent));
  // the date starts at today; clearing it is caught before any request
  const date = q(form, '#v-f-visit_date');
  assert.match(date.value, /^\d{4}-\d{2}-\d{2}$/);
  date.value = '';
  date.dispatch('input');
  btn(form, 'Save visit').click();
  await tick();
  assert.ok(target.textContent.includes('Please choose the date of the visit.'));
  assert.ok(!calls.some((c) => c.path === '/api/visit/visits' && c.opts.method === 'POST'));
});

test('add form: picking a care-team person fills in who and where', async () => {
  const { target, calls } = await mounted();
  btn(target, 'Add visit').click();
  const sel = q(target, '.v-contact');
  assert.deepEqual(qa(sel, 'option').map((o) => o.textContent),
    ['Not linked', 'Dr. Ada Example (Alpha Clinic)', 'Example Pharmacy']);
  sel.value = 'careteam-a1';
  sel.dispatch('change');
  assert.equal(q(target, '#v-f-provider').value, 'Dr. Ada Example');
  assert.equal(q(target, '#v-f-facility').value, 'Alpha Clinic');
  q(target, '#v-f-visit_date').value = '2026-11-05';
  q(target, '#v-f-visit_date').dispatch('input');
  btn(target, 'Save visit').click();
  await tick(5);
  const post = calls.find((c) => c.path === '/api/visit/visits' && c.opts.method === 'POST');
  assert.deepEqual(post.opts.body, { visit_date: '2026-11-05',
    facility: 'Alpha Clinic', provider: 'Dr. Ada Example',
    provider_contact_id: 'careteam-a1', reason: '', summary: '' });
  // saved: the form is put away
  assert.ok(q(target, '#v-f-visit_date').closest('section').hasAttribute('hidden'));
});

test('add form: no care team yet means no picker (and no id box)', async () => {
  const { target } = await mounted({ people: [] });
  btn(target, 'Add visit').click();
  assert.equal(q(target, '.v-contact'), null);
  assert.ok(!/care team/i.test(q(target, '.card').textContent));
});

test('add form: a refused save is explained and nothing typed is lost', async () => {
  const e = new Error('visit_date year must be 1900..9999');
  e.code = 'bad_request'; e.status = 400;
  const { target } = await mounted({ postError: e });
  btn(target, 'Add visit').click();
  q(target, '#v-f-facility').value = 'Example Clinic';
  q(target, '#v-f-facility').dispatch('input');
  btn(target, 'Save visit').click();
  await tick(5);
  const shown = q(target, '.v-formerr').textContent;
  assert.equal(shown, 'Please enter a real date for the visit.');
  assert.ok(!/unavailable|visit_date|1900/.test(shown));
  assert.equal(q(target, '#v-f-facility').value, 'Example Clinic');
});

test('follow-up toggle PATCHes the flipped state', async () => {
  const { target, calls } = await mounted();
  await openFirst(target);
  const cb = q(target, '.v-fup input');
  cb.dispatch('change');
  await tick();
  const patch = calls.find((c) => c.path === '/api/visit/followups/f1');
  assert.ok(patch, 'PATCH sent');
  assert.deepEqual(patch.opts.body, { done: true });
});

test('follow-up: bad input is explained next to the boxes, then it saves', async () => {
  const { target, calls } = await mounted();
  await openFirst(target);
  btn(target, 'Add follow-up').click();
  await tick();
  assert.ok(!calls.some((c) => c.path === '/api/visit/visits/v1/followups'));
  assert.match(q(target, '.v-fup-err').textContent, /Write what needs to happen/);
  assert.ok(!q(target, '.v-fup-err').hasAttribute('hidden'));
  assert.equal(q(target, '.v-fup-text').getAttribute('placeholder'),
    'e.g. Book a blood test');
  q(target, '.v-fup-text').value = 'Book a blood test';
  btn(target, 'Add follow-up').click();
  await tick();
  assert.match(q(target, '.v-fup-err').textContent, /Choose the date it is due by/);
  q(target, '.v-fup-due').value = '2026-12-10';
  btn(target, 'Add follow-up').click();
  await tick(5);
  const post = calls.find((c) => c.path === '/api/visit/visits/v1/followups');
  assert.deepEqual(post.opts.body, { text: 'Book a blood test', due: '2026-12-10' });
});

test('follow-up: a server refusal is not called an outage', async () => {
  const e = new Error('due must be an ISO date YYYY-MM-DD');
  e.code = 'bad_request'; e.status = 400;
  const { target } = await mounted({ fupError: e });
  await openFirst(target);
  q(target, '.v-fup-text').value = 'Book a blood test';
  q(target, '.v-fup-due').value = '2026-12-10';
  btn(target, 'Add follow-up').click();
  await tick(5);
  const shown = q(target, '.v-fup-err').textContent;
  assert.equal(shown, 'Please enter a real due date.');
  assert.ok(!/unavailable|ISO/.test(shown));
});

test('attachment upload goes through ctx.upload with chosen files', async () => {
  const { target, calls } = await mounted();
  await openFirst(target);
  const fileIn = q(target, '.v-file-in');
  fileIn.files = [{ name: 'lab.pdf' }, { name: 'img.png' }];
  btn(target, 'Attach files').click();
  await tick();
  const up = calls.find((c) => c.opts && c.opts.upload);
  assert.ok(up, 'upload called');
  assert.deepEqual(up.opts.upload, ['lab.pdf', 'img.png']);
});

test('removing a file and deleting a visit speak plainly (no "shredded")', async () => {
  const { target, calls } = await mounted();
  await openFirst(target);
  const asked = [];
  const real = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return true; };
  try {
    btn(target, 'Remove').click();
    await tick(5);
    btn(target, 'Delete visit').click();
    await tick(5);
  } finally { ui.confirmDialog = real; }
  assert.equal(asked.length, 2);
  assert.equal(asked[0].title, 'Remove this file?');
  assert.match(asked[0].body, /note\.txt will be deleted for good/);
  assert.ok(asked[1].danger, 'danger confirm dialog used');
  assert.match(asked[1].body, /follow-ups and its attached files are deleted for good/);
  for (const a of asked) assert.ok(!/shred/i.test(a.title + a.body));
  assert.ok(calls.find((c) => c.path === '/api/visit/visits/v1/attachments/a1'
    && c.opts.method === 'DELETE'), 'file DELETE sent');
  assert.ok(calls.find((c) => c.path === '/api/visit/visits/v1'
    && c.opts.method === 'DELETE'), 'visit DELETE sent');
  assert.ok(!/shred/i.test(document.body.textContent), 'no toast says shredded');
});

test('unmount aborts in-flight calls without errors', async () => {
  const { target } = await mounted();
  page.unmount();
  assert.equal(qa(target, '.v-row').length, 3); // DOM left intact
});
