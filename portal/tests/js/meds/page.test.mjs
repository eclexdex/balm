/* Meds page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson:
 * no lane-local lenient stub). Run: node --test tests/js/meds/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/meds/page.js')).default;

const TODAY = '2026-11-07';
const NOW = () => new Date(2026, 10, 7, 21, 30); // evening: UTC is already the 8th
const MEDS = [
  { id: 'm1', name: 'Zytoquixinamine', code: '111111', dose: '10 mg',
    route: 'oral', schedule: '1 tab mornings', prescriber_id: 'p1',
    notes: 'with food', active: true, start_day: '2026-01-05',
    end_day: null },
  { id: 'm2', name: 'Secobine', code: '222222', dose: '25 mg',
    route: 'topical', schedule: '', prescriber_id: '', notes: '',
    active: true, start_day: '2026-10-01', end_day: '2026-12-24' },
  { id: 'm3', name: 'Oldamine', code: '333333', dose: '5 mg', route: '',
    schedule: '', prescriber_id: '', notes: '', active: false,
    start_day: '2025-03-01', end_day: '2026-02-28' },
];
/* a 7-day course from a year ago that nobody ever pressed Stop on */
const LAPSED = { id: 'm4', name: 'Shortcoursin', code: '', dose: '500 mg',
  route: 'oral', schedule: '3 times a day', prescriber_id: 'gone-id',
  notes: '', active: true, start_day: '2025-11-01', end_day: '2025-11-07' };
const PEOPLE = [
  { id: 'p1', name: 'Dr. Example Person', role: 'physician',
    org: 'Example Clinic' },
  { id: 'p2', name: 'Example Pharmacy', role: 'pharmacy', org: '' },
];
const DAYS = [
  { med_id: 'm1', day: '2026-11-06' },
  { med_id: 'm1', day: '2026-11-07' },
];

const DISCLAIMER = 'This is an AI-assembled summary of public sources. It is '
  + 'not medical advice, and it can be wrong or incomplete. Do not start, stop '
  + 'or change a medicine because of it. Talk to a pharmacist or your '
  + 'prescriber. In an emergency, call emergency services.';
const CONSENT_TEXT = { scope: 'meds_web_lookup',
  title: 'Look up my medicines in public drug-information sources',
  plain: 'Only the names of medicines are sent. Those outside services '
    + 'receive the medicine names and may keep them.',
  allows: 'Looking up medicine names when you run an interaction check.',
  stops: 'Medicine names stay on this server.', default: false };

/* GET /api/meds/interactions for a list of current medicines. */
function interState(meds, over = {}) {
  return {
    scope: 'meds_web_lookup',
    web: { set_up: true, reason: '', offered: true, consent: true },
    library: { set_up: true, consent: true },
    ai: { consent: true },
    medicines: meds.filter((m) => m.active && !(m.end_day && m.end_day < TODAY))
      .map((m) => ({ id: m.id, name: m.name })),
    limits: { medicines: 10, extras: 5 },
    running: null, failed: null, last: null, disclaimer: DISCLAIMER,
    ...over,
  };
}

/* A saved check of Zytoquixinamine + Secobine + one typed-in item. */
const RESULT = {
  id: 'c1', day: '2026-11-07', mode: 'web', status: 'partial',
  medicines: [
    { typed: 'Zytoquixinamine', identified: true, how: 'rxnorm',
      ingredients: ['zytoquixinamine'], many_ingredients: 0, label: [] },
    { typed: 'Secobine', identified: true, how: 'rxnorm',
      ingredients: ['fictamine'], many_ingredients: 0, label: [] },
    { typed: 'Moonleaf', identified: false, how: 'not_identified',
      ingredients: [], many_ingredients: 0, label: [], extra: true },
  ],
  pairs: [
    { id: 'P1', a: 0, b: 1, label: 'Zytoquixinamine with Secobine (fictamine)',
      shared: [], state: 'written',
      statements: [
        { kind: 'what', text: 'The label says the two raise each other.', sources: ['S1', 'S2'] },
        { kind: 'seriousness', text: 'The page lists it as major.', sources: ['S2'] },
        { kind: 'ask', text: 'Ask whether you need a blood test.', sources: ['S1'] },
      ],
      sources: ['S1', 'S2', 'S3'],
      looked: { labels: 'found', web: 'found', library: 'failed' },
      writeup: 'ok', dropped: {} },
    { id: 'P2', a: 0, b: 2, label: 'Zytoquixinamine with Moonleaf', shared: [],
      state: 'nothing_found', statements: [], sources: [],
      looked: { labels: 'none', web: 'not_identified', library: 'none' } },
    { id: 'P3', a: 1, b: 2, label: 'Secobine (fictamine) with Moonleaf',
      shared: [], state: 'sources_only', statements: [], sources: ['S4'],
      looked: { labels: 'found', web: 'not_identified', library: 'none' },
      writeup: 'ai_timeout' },
  ],
  sources: {
    S1: { id: 'S1', kind: 'label', title: 'Fictamine sodium label (FDA): Drug interactions',
      url: 'https://dailymed.example.test/label', retrieved: '2026-11-07',
      text: 'Excerpt one.' },
    S2: { id: 'S2', kind: 'web', title: 'A page about the pair',
      url: 'https://pages.example.test/pair', retrieved: '2026-11-07',
      text: 'Excerpt two.' },
    S3: { id: 'S3', kind: 'web', title: 'A page with a bad address',
      url: 'javascript:alert(1)', retrieved: '2026-11-07', text: '' },
    S4: { id: 'S4', kind: 'paper', title: 'An invented paper', url: '',
      retrieved: '2026-11-07', text: 'Excerpt four.' },
  },
  problems: ['The medical library search did not work for Zytoquixinamine with Secobine (fictamine).'],
  notes: ['"Moonleaf" could not be identified by the name lookup.'],
  extras: ['Moonleaf'],
  nothing_found_text: 'Nothing found in the sources searched. This is not the same as safe.',
  disclaimer: DISCLAIMER, out_of_date: false, added: [], removed: [],
};

function makeCtx({
  meds = MEDS, days = DAYS, people = PEOPLE, failMeds = false,
  failPeople = false, inter = {}, failInter = false, checkError = null,
  jobs = [], consentTexts = [CONSENT_TEXT], failConsentTexts = false,
  failAllow = false, postError = null, pollMs = 0,
} = {}) {
  const calls = [];
  let state = interState(meds, inter);
  const queue = [...jobs];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/meds/interactions') {
      if (failInter) {
        const e = new Error('down'); e.code = 'internal'; e.status = 500;
        throw e;
      }
      return state;
    }
    if (path === '/api/meds/interactions/check') {
      if (checkError) throw checkError;
      return { job_id: 'j1', status: 'queued', progress: 0, stage: '',
        mode: opts.body.mode, already_running: false,
        medicines: [...state.medicines.map((m) => m.name), ...opts.body.extras] };
    }
    if (path.startsWith('/api/meds/interactions/jobs/')) {
      const next = queue.length > 1 ? queue.shift() : queue[0];
      if (next && next.then) { state = interState(meds, next.then); }
      return { job_id: 'j1', mode: 'web', medicines: [], ...(next || { status: 'done' }) };
    }
    if (path === '/api/account/consent-texts') {
      if (failConsentTexts) {
        const e = new Error('down'); e.code = 'internal'; e.status = 500;
        throw e;
      }
      return { version: 5, texts: consentTexts, allows: {} };
    }
    if (path === '/api/account/consents') {
      if (failAllow) {
        const e = new Error('down'); e.code = 'internal'; e.status = 500;
        throw e;
      }
      return { consents: opts.body.consents };
    }
    if (path === '/api/careteam/people') {
      if (failPeople) {
        const e = new Error('nope'); e.code = 'not_found'; e.status = 404;
        throw e;
      }
      return { people, count: people.length };
    }
    if (path.startsWith('/api/meds/meds?') || path === '/api/meds/meds') {
      if (opts.method === 'POST') {
        if (postError) throw postError;
        return { med: { ...MEDS[0], ...opts.body, id: 'm9' } };
      }
      if (failMeds) {
        const e = new Error('down'); e.code = 'internal';
        e.status = 500; throw e;
      }
      return { meds, count: meds.length, today: '2026-11-08' };
    }
    if (/^\/api\/meds\/meds\/[a-z0-9]+$/.test(path)) {
      return { med: { ...MEDS[0], ...opts.body }, transition: null };
    }
    if (path.includes('/checkin')) return { taken: opts.method !== 'DELETE' };
    if (path.startsWith('/api/meds/adherence')) return { days, count: days.length };
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, now: NOW, pollMs,
    user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls };
}

async function mounted(opts) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, ctx, calls };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
function btn(root, re) {
  return qa(root, 'button').find((b) => re.test(b.textContent));
}
function fieldOf(form, label) {
  return qa(form, '.meds-field').find(
    (f) => q(f, 'label').textContent === label);
}
async function confirmDialog(re) {
  await tick(5);
  const dlg = document.querySelector('dialog');
  assert.ok(dlg, 'a confirmation dialog is open');
  btn(dlg, re).click();
  await tick();
  return dlg;
}

/* ------------------------------------------------------------------ */

test('mount: plain intro, tabs, check-in strip, cards, interaction panel',
  async () => {
    const { target } = await mounted();
    assert.equal(q(target, 'h1').textContent, 'Medications');
    assert.match(q(target, '.meds-intro').textContent,
      /daily check-in.*Start by adding a medication/);
    assert.deepEqual(qa(target, '.tab').map((t) => t.textContent),
      ['Taking now', 'Past (1)']);
    assert.ok(q(target, '.meds-strip'), 'check-in strip present');
    assert.ok(q(target, '.meds-inter'), 'interaction panel present');
    assert.equal(qa(target, '.meds-med').length, 3);
    assert.ok(target.textContent.includes('Zytoquixinamine'));
    assert.equal(qa(target, '.meds-taken').length, 2);
    assert.equal(qa(target, '.meds-dot').length, 14, '7 days x 2 current meds');
    // the 7 days are named, not bare numbers
    assert.equal(q(target, '.meds-dot').textContent, 'Sun 1');
  });

test('the page never shows internal words, ids or roadmap codes', async () => {
  const { target } = await mounted({ meds: [...MEDS, LAPSED] });
  q(target, '.meds-addtoggle').dispatch('click');
  qa(target, '.tab')[1].dispatch('click');
  const text = target.textContent;
  for (const word of ['synthetic', 'RxCui', 'careteam', 'stub', 'W4',
    'gone-id', 'p1', 'oral', 'topical', 'entry id', 'ongoing →',
    'planned stop', 'adherence']) {
    assert.ok(!text.includes(word), `page says "${word}"`);
  }
  for (const n of [...qa(target, 'input'), ...qa(target, 'textarea')]) {
    const ph = n.getAttribute('placeholder') || '';
    assert.ok(!/synthetic|RxCui|careteam|entry id|Zytoqu/i.test(ph), ph);
  }
});

test('"today" is the person\'s own day, not the server\'s UTC day', async () => {
  // local time is 21:30 on the 7th; the server already says the 8th
  const { target, calls } = await mounted();
  assert.equal(q(target, '#meds-day').value, TODAY);
  const badges = qa(target, '.badge').map((b) => b.textContent);
  assert.ok(badges.includes('2 medications'), badges.join('|'));
  assert.ok(badges.includes('1 of 2 taken today'), badges.join('|'));
  const adh = calls.find((c) => c.path.startsWith('/api/meds/adherence'));
  assert.equal(adh.path, '/api/meds/adherence?from=2026-11-01&to=2026-11-07');
});

test('taken toggle posts a check-in for the selected day', async () => {
  const { target, calls } = await mounted();
  const b = qa(target, '.meds-taken')
    .find((x) => x.textContent.includes('Secobine'));
  assert.equal(b.textContent, 'Mark Secobine as taken');
  assert.equal(b.getAttribute('aria-pressed'), 'false');
  b.dispatch('click');
  await tick(30);
  const post = calls.find((c) => c.path.endsWith('/checkin')
    && c.opts.method === 'POST');
  assert.ok(post, 'checkin POST sent');
  assert.deepEqual(post.opts.body, { day: TODAY });
});

test('taken toggle on a taken med deletes the mark (undo)', async () => {
  const { target, calls } = await mounted();
  const b = qa(target, '.meds-taken')
    .find((x) => x.textContent.includes('Zytoquixinamine'));
  assert.equal(b.textContent, '✓ Zytoquixinamine taken');
  assert.equal(b.getAttribute('aria-pressed'), 'true');
  b.dispatch('click');
  await tick(30);
  const del = calls.find((c) => c.opts.method === 'DELETE'
    && c.path.includes('/checkin/'));
  assert.ok(del, 'undo DELETE sent');
  assert.ok(del.path.endsWith(`/checkin/${TODAY}`));
});

test('a future check-in day is refused before any request', async () => {
  const { target, calls } = await mounted();
  const day = q(target, '#meds-day');
  assert.equal(day.getAttribute('max'), TODAY);
  day.value = '2026-11-20';
  day.dispatch('change');
  await tick();
  assert.equal(q(target, '#meds-day').value, TODAY, 'day put back');
  assert.ok(!calls.some((c) => c.path.includes('to=2026-11-20')));
});

test('med card shows dose in words, prescriber by name, notes and dates',
  async () => {
    const { target } = await mounted();
    const card = qa(target, '.meds-med')[0];
    assert.match(card.textContent, /10 mg · By mouth · 1 tab mornings/);
    assert.match(card.textContent, /Since Jan 5, 2026, ongoing/);
    assert.match(card.textContent, /Prescribed by Dr\. Example Person/);
    assert.match(card.textContent, /with food/);
    assert.match(card.textContent, /Drug code \(RxNorm\) 111111/);
    const second = qa(target, '.meds-med')[1];
    assert.match(second.textContent,
      /Since Oct 1, 2026, until Dec 24, 2026 \(85-day course\)/);
    assert.deepEqual(qa(card, 'button').map((b) => b.textContent),
      ['Edit', 'Stop taking']);
  });

test('add form: one "Add medication" button, plain labels, course question',
  async () => {
    const { target } = await mounted();
    assert.equal(qa(target, 'button').filter(
      (b) => b.textContent === 'Add medication').length, 1);
    q(target, '.meds-addtoggle').dispatch('click');
    const form = q(target, '.meds-form');
    assert.ok(form, 'form opens');
    // the opener is gone while the form is open: no two buttons that say
    // the same thing
    assert.equal(qa(target, 'button').filter(
      (b) => /^Add medication$/.test(b.textContent)).length, 0);
    assert.deepEqual(qa(form, 'label').map((l) => l.textContent), [
      'Name', 'Dose', 'How you take it', 'How often',
      'Start date (if you know it)',
      'How long will you take it?', 'How many days?', 'Last day',
      'Prescribed by (optional)', 'Notes (optional)', 'RxNorm code']);
    // every label is bound to its control
    for (const l of qa(form, 'label')) {
      assert.ok(q(form, '#' + l.getAttribute('for')), l.textContent);
    }
    assert.equal(q(form, '.meds-name-input').getAttribute('placeholder'),
      'e.g. Amoxicillin');
    assert.deepEqual(qa(q(form, '.meds-course'), 'option')
      .map((o) => o.textContent), ['Ongoing, no end date',
      'A set number of days', 'Until a date I choose']);
    assert.deepEqual(qa(q(form, '.meds-prescriber'), 'option')
      .map((o) => o.textContent), ['Not recorded',
      'Dr. Example Person (Example Clinic)', 'Example Pharmacy']);
    assert.equal(q(form, '.meds-route').value, '');
    assert.equal(qa(q(form, '.meds-route'), 'option')[1].textContent,
      'By mouth');
    // S12: the form offers no day as the start; the person gives one or none
    assert.equal(q(form, '.meds-start').value, '');
    assert.match(fieldOf(form, 'Start date (if you know it)').textContent,
      /Leave it empty if you are not sure/);
    // only the box that fits the answer is shown
    assert.equal(fieldOf(form, 'How many days?').hidden, true);
    assert.equal(fieldOf(form, 'Last day').hidden, true);
    q(form, '.meds-course').value = 'days';
    q(form, '.meds-course').dispatch('change');
    assert.equal(fieldOf(form, 'How many days?').hidden, false);
    assert.equal(fieldOf(form, 'Last day').hidden, true);
    assert.ok(!q(form, 'details').hasAttribute('open'), 'drug code tucked away');
  });

test('add form: a 7-day course is saved with its last day', async () => {
  const { target, calls } = await mounted();
  q(target, '.meds-addtoggle').dispatch('click');
  const form = q(target, '.meds-form');
  q(form, '.meds-name-input').value = 'Amoxicillin';
  q(form, '.meds-dose').value = '500 mg';
  q(form, '.meds-route').value = 'oral';
  q(form, '.meds-start').value = '2026-11-03';
  q(form, '.meds-course').value = 'days';
  q(form, '.meds-course').dispatch('change');
  q(form, '.meds-course-days').value = '7';
  q(form, '.meds-prescriber').value = 'p1';
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  const post = calls.find((c) => c.path === '/api/meds/meds'
    && c.opts.method === 'POST');
  assert.ok(post);
  assert.deepEqual(post.opts.body, { name: 'Amoxicillin', code: '',
    dose: '500 mg', route: 'oral', schedule: '', prescriber_id: 'p1',
    notes: '', start_day: '2026-11-03', end_day: '2026-11-09' });
});

test('add form validates client-side, in sentences, before any POST',
  async () => {
    const { target, calls } = await mounted();
    q(target, '.meds-addtoggle').dispatch('click');
    const form = q(target, '.meds-form');
    form.dispatch('submit', { preventDefault() {} });
    await tick(10);
    assert.equal(q(form, '.meds-formerr').textContent,
      'Please enter the name of the medication.');
    assert.equal(q(form, '.meds-formerr').hidden, false);
    q(form, '.meds-name-input').value = 'Testamine';
    q(form, '.meds-code').value = 'abc';
    form.dispatch('submit', { preventDefault() {} });
    await tick(10);
    assert.match(q(form, '.meds-formerr').textContent,
      /drug code is a number of up to 8 digits/);
    assert.ok(q(form, 'details').hasAttribute('open'),
      'the code section opens so the problem is visible');
    assert.ok(!calls.some((c) => c.path === '/api/meds/meds'
      && c.opts.method === 'POST'));
    // fixed -> POST with normalized body
    q(form, '.meds-code').value = '104969';
    q(form, '.meds-start').value = '2026-11-01';
    form.dispatch('submit', { preventDefault() {} });
    await tick();
    const post = calls.find((c) => c.path === '/api/meds/meds'
      && c.opts.method === 'POST');
    assert.ok(post);
    assert.equal(post.opts.body.name, 'Testamine');
    assert.equal(post.opts.body.code, '104969');
    assert.ok(!('end_day' in post.opts.body), 'ongoing: no last day sent');
  });

test('add form: a server refusal is restated and the form stays filled',
  async () => {
    const err = new Error('prescriber id charset is [A-Za-z0-9._:/-], 1..64');
    err.code = 'bad_request'; err.status = 400;
    const { target } = await mounted({ postError: err });
    q(target, '.meds-addtoggle').dispatch('click');
    const form = q(target, '.meds-form');
    q(form, '.meds-name-input').value = 'Testamine';
    form.dispatch('submit', { preventDefault() {} });
    await tick();
    const shown = q(form, '.meds-formerr').textContent;
    assert.match(shown, /Choose them from the list again/);
    assert.ok(!/charset|A-Za-z/.test(shown), shown);
    assert.equal(q(form, '.meds-name-input').value, 'Testamine');
  });

test('the form still works when the care team cannot be loaded', async () => {
  const { target } = await mounted({ failPeople: true });
  q(target, '.meds-addtoggle').dispatch('click');
  const form = q(target, '.meds-form');
  assert.deepEqual(qa(q(form, '.meds-prescriber'), 'option')
    .map((o) => o.textContent), ['Not recorded']);
  assert.match(fieldOf(form, 'Prescribed by (optional)').textContent,
    /People you add on the Care team card appear in this list/);
  // a stored prescriber that can no longer be named is described, not dumped
  const card = qa(target, '.meds-med')[0];
  assert.match(card.textContent, /Prescribed by someone no longer in your care team/);
});

test('edit: course length is prefilled and "ongoing" clears the last day',
  async () => {
    const { target, calls } = await mounted();
    btn(qa(target, '.meds-med')[1], /^Edit$/).dispatch('click');
    const form = q(target, '.meds-editbox form');
    assert.ok(form, 'edit form open on that card');
    assert.equal(q(form, '.meds-course').value, 'until');
    assert.equal(q(form, '.meds-end').value, '2026-12-24');
    assert.equal(fieldOf(form, 'Last day').hidden, false);
    q(form, '.meds-course').value = 'ongoing';
    q(form, '.meds-course').dispatch('change');
    form.dispatch('submit', { preventDefault() {} });
    await tick();
    const patch = calls.find((c) => c.path === '/api/meds/meds/m2'
      && c.opts.method === 'PATCH');
    assert.equal(patch.opts.body.end_day, null);
    assert.equal(patch.opts.body.name, 'Secobine');
  });

test('stop asks first, then PATCHes active:false with today as the last day',
  async () => {
    const { target, calls } = await mounted();
    qa(target, '.meds-stop')[0].dispatch('click');
    await tick(10);
    // nothing is sent until the dialog is confirmed
    assert.ok(!calls.some((c) => c.opts.method === 'PATCH'));
    const dlg = await confirmDialog(/^Stop taking$/);
    assert.match(dlg.textContent, /Stop taking Zytoquixinamine\?/);
    assert.match(dlg.textContent, /moves to Past with today as its last day/);
    const patch = calls.find((c) => c.opts.method === 'PATCH');
    assert.equal(patch.path, '/api/meds/meds/m1');
    assert.deepEqual(patch.opts.body, { active: false, end_day: TODAY });
  });

test('past tab lists stopped meds with restart + delete', async () => {
  const { target, calls } = await mounted();
  assert.match(qa(target, '.tab')[1].textContent, /Past \(1\)/);
  qa(target, '.tab')[1].dispatch('click');
  const card = qa(target, '.meds-med').find(
    (c) => c.textContent.includes('Oldamine'));
  assert.match(card.textContent, /Stopped/);
  assert.match(card.textContent, /Taken from Mar 1, 2025 to Feb 28, 2026/);
  q(card, '.meds-restart').dispatch('click');
  await tick();
  const patch = calls.find((c) => c.path === '/api/meds/meds/m3'
    && c.opts.method === 'PATCH');
  assert.deepEqual(patch.opts.body, { active: true });
  assert.ok(q(card, '.meds-delete'));
});

test('a link from another card shows that medication on the tab it is on', async () => {
  const { ui } = await import('../../../static/kit/balm.js');
  const said = [];
  const realToast = ui.toast;
  ui.toast = (text, tone) => { said.push([text, tone]); };
  const open = async (target) => {
    const made = makeCtx();
    made.ctx.open = target;
    const root = new StubNode('div');
    const view = await page.mount(root, made.ctx);
    return { target: root, view };
  };
  const marked = (root) => qa(root, '.meds-med').filter((c) => c.classList.contains('meds-linked'))
    .map((c) => q(c, '.meds-name').textContent);
  try {
    // one being taken now: Taking now stays open and its card is marked
    const now = await open({ type: 'med', id: 'm2' });
    assert.equal(qa(now.target, '.tab')[0].getAttribute('aria-selected'), 'true');
    assert.deepEqual(marked(now.target), ['Secobine']);
    assert.equal(now.view.medCards.m2.getAttribute('aria-current'), 'true');
    // a stopped one: the Past tab is opened for it
    const past = await open({ type: 'med', id: 'm3' });
    assert.equal(qa(past.target, '.tab')[1].getAttribute('aria-selected'), 'true');
    assert.equal(past.view.historyPanel.hasAttribute('hidden'), false);
    assert.equal(past.view.activePanel.hasAttribute('hidden'), true);
    assert.deepEqual(marked(past.target), ['Oldamine']);
    // the mark survives the page redrawing its cards
    btn(past.target, /^Add medication$/)?.dispatch('click');
    assert.deepEqual(marked(past.target), ['Oldamine']);
    assert.deepEqual(said, []);
    // one that is gone says so; another card's record or no link changes nothing
    const gone = await open({ type: 'med', id: 'nope' });
    assert.deepEqual(marked(gone.target), []);
    assert.equal(qa(gone.target, '.tab')[0].getAttribute('aria-selected'), 'true');
    assert.deepEqual(said, [['That medication could not be opened. It may have been deleted.', 'hold']]);
    for (const target of [{ type: 'visit', id: 'm1' }, null, 'med:m1']) {
      assert.deepEqual(marked((await open(target)).target), []);
    }
    assert.equal(said.length, 1);
  } finally { ui.toast = realToast; }
});

test('a short course from a year ago is finished: no daily tick, not "ongoing"',
  async () => {
    const { target, calls } = await mounted({ meds: [...MEDS, LAPSED] });
    // not in the check-in strip and not counted as being taken now
    assert.equal(qa(target, '.meds-taken').length, 2);
    assert.ok(!qa(target, '.meds-taken').some(
      (b) => b.textContent.includes('Shortcoursin')));
    assert.ok(qa(target, '.badge').some((b) => b.textContent === '2 medications'));
    assert.match(qa(target, '.tab')[1].textContent, /Past \(2\)/);
    qa(target, '.tab')[1].dispatch('click');
    const card = qa(target, '.meds-med').find(
      (c) => c.textContent.includes('Shortcoursin'));
    assert.match(card.textContent, /Course finished/);
    assert.match(card.textContent,
      /Course finished Nov 7, 2025 \(7-day course\), started Nov 1, 2025/);
    assert.ok(!/ongoing/.test(card.textContent));
    // still being taken after all? one press clears the last day
    assert.equal(q(card, '.meds-restart').textContent, 'I am still taking it');
    q(card, '.meds-restart').dispatch('click');
    await tick();
    const patch = calls.find((c) => c.path === '/api/meds/meds/m4'
      && c.opts.method === 'PATCH');
    assert.deepEqual(patch.opts.body, { end_day: null });
  });

/* ------------------------------------------------ interaction check */
const posted = (calls) => calls.filter(
  (c) => c.path === '/api/meds/interactions/check');

test('check panel: a clear action, and the disclaimer is always on screen',
  async () => {
    const { target, calls } = await mounted();
    const panel = q(target, '.meds-inter');
    assert.equal(q(panel, 'h2').textContent, 'Check my medicines together');
    assert.equal(q(panel, '.meds-check').textContent, 'Check my medicines together');
    assert.ok(qa(panel, '.badge').some((b) => b.textContent === 'Not checked yet'));
    const note = q(panel, '.meds-disclaimer');
    assert.equal(note.textContent, DISCLAIMER);
    assert.match(note.textContent, /not medical advice/);
    assert.match(note.textContent, /Do not start, stop or change a medicine/);
    assert.match(note.textContent, /pharmacist or your prescriber/);
    assert.match(note.textContent, /emergency services/);
    assert.equal(posted(calls).length, 0, 'nothing runs until the person asks');
    assert.equal(q(panel, '.meds-result'), null);
  });

test('a check: asks the server, shows what is being looked up, then the result',
  async () => {
    const jobs = [
      { status: 'running', progress: 8, stage: 'identify:2:2', mode: 'web',
        medicines: ['Zytoquixinamine', 'Secobine'] },
      { status: 'running', progress: 40, stage: 'web:1:1', mode: 'web',
        medicines: ['Zytoquixinamine', 'Secobine'] },
      { status: 'done', progress: 100, stage: 'save', then: { last: RESULT } },
    ];
    // polls land at about 200, 400 and 600 ms; each look is taken mid-way
    const { target, calls } = await mounted({ jobs, pollMs: 200 });
    q(target, '.meds-check').dispatch('click');
    await tick(100);
    assert.deepEqual(posted(calls)[0].opts.body, { mode: 'web', extras: [] });
    const running = q(target, '.meds-running');
    assert.match(running.textContent, /Checking Zytoquixinamine, Secobine/);
    assert.match(running.textContent, /Waiting to start/);
    assert.match(running.textContent,
      /Only the names of these medicines are being looked up outside BALM/);
    assert.equal(q(target, '.meds-check'), null, 'no second start while it runs');
    await tick(200);
    assert.match(q(target, '.meds-stage').textContent,
      /Looking up what Secobine contains \(2 of 2\)/);
    await tick(200);
    assert.match(q(target, '.meds-stage').textContent,
      /Searching the web for Zytoquixinamine with Secobine \(1 of 1\)/);
    await tick(300);
    assert.equal(q(target, '.meds-running'), null);
    assert.ok(q(target, '.meds-result'), 'the saved result is shown');
    assert.equal(q(target, '.meds-check').textContent, 'Check again');
    assert.equal(q(target, '.meds-disclaimer').textContent, DISCLAIMER);
  });

test('a check that is already running when the page opens is picked up',
  async () => {
    const jobs = [{ status: 'running', progress: 85, stage: 'write:1:2',
      mode: 'local', medicines: ['Zytoquixinamine', 'Secobine'] }];
    const { target, calls } = await mounted({
      jobs,
      inter: { running: { job_id: 'j1', status: 'running', progress: 60,
        stage: 'library:1:1', mode: 'local',
        medicines: ['Zytoquixinamine', 'Secobine'] } },
    });
    assert.match(q(target, '.meds-stage').textContent,
      /Searching the medical library for Zytoquixinamine with Secobine \(1 of 1\)/);
    assert.match(q(target, '.meds-running').textContent,
      /Only BALM’s own medical library is being searched/);
    await tick(30);
    assert.ok(calls.some((c) => c.path === '/api/meds/interactions/jobs/j1'));
    assert.match(q(target, '.meds-stage').textContent,
      /The AI is writing the summary from the sources that were found \(part 1 of 2\)/);
    page.unmount();
  });

test('the web lookup asks for permission first, with the full text', async () => {
  const { target, calls } = await mounted({
    inter: { web: { set_up: true, reason: '', offered: true, consent: false } },
  });
  assert.match(q(target, '.meds-webnote').textContent,
    /sends their names, and nothing else about you, outside BALM/);
  q(target, '.meds-check').dispatch('click');
  await tick();
  assert.equal(posted(calls).length, 0, 'nothing is sent before the answer');
  const box = q(target, '.meds-consent');
  assert.equal(q(box, 'h3').textContent, CONSENT_TEXT.title);
  assert.ok(box.textContent.includes(CONSENT_TEXT.plain));
  assert.ok(box.textContent.includes(`If you allow it: ${CONSENT_TEXT.allows}`));
  assert.ok(box.textContent.includes(`If you do not: ${CONSENT_TEXT.stops}`));
  q(box, '.meds-consent-yes').dispatch('click');
  await tick();
  const allow = calls.find((c) => c.path === '/api/account/consents');
  assert.equal(allow.opts.method, 'PUT');
  assert.deepEqual(allow.opts.body, { consents: { meds_web_lookup: true } });
  assert.deepEqual(posted(calls).map((c) => c.opts.body.mode), ['web']);
  assert.ok(calls.indexOf(allow) < calls.indexOf(posted(calls)[0]));
  page.unmount();
});

test('declining the web lookup: a library-only check, or nothing', async () => {
  const consent = { web: { set_up: true, reason: '', offered: true, consent: false } };
  const a = await mounted({ inter: consent });
  q(a.target, '.meds-check').dispatch('click');
  await tick();
  q(a.target, '.meds-consent-local').dispatch('click');
  await tick();
  assert.deepEqual(posted(a.calls).map((c) => c.opts.body.mode), ['local']);
  assert.ok(!a.calls.some((c) => c.path === '/api/account/consents'),
    'the permission was not allowed on the way');
  page.unmount();

  const b = await mounted({ inter: consent });
  q(b.target, '.meds-check').dispatch('click');
  await tick();
  q(b.target, '.meds-consent-no').dispatch('click');
  assert.equal(q(b.target, '.meds-consent'), null);
  assert.equal(posted(b.calls).length, 0);

  // without the library permission there is no local alternative to offer
  const c = await mounted({ inter: { ...consent,
    library: { set_up: true, consent: false } } });
  q(c.target, '.meds-check').dispatch('click');
  await tick();
  assert.equal(q(c.target, '.meds-consent-local'), null);
  assert.match(q(c.target, '.meds-consent').textContent,
    /can only use BALM’s own medical library/);
});

test('permission that cannot be shown or saved sends nothing', async () => {
  const consent = { web: { set_up: true, reason: '', offered: true, consent: false } };
  const a = await mounted({ inter: consent, failConsentTexts: true });
  q(a.target, '.meds-check').dispatch('click');
  await tick();
  assert.equal(q(a.target, '.meds-consent-yes'), null,
    'no "allow" without the text to read');
  assert.match(q(a.target, '.meds-consent').textContent,
    /permission text could not be loaded/);

  const b = await mounted({ inter: consent, failAllow: true });
  q(b.target, '.meds-check').dispatch('click');
  await tick();
  q(b.target, '.meds-consent-yes').dispatch('click');
  await tick();
  assert.equal(posted(b.calls).length, 0);
  assert.match(q(b.target, '.meds-inter').textContent,
    /Your permission could not be saved, so nothing was sent/);
});

test('a server without the web lookup says so and checks with the library',
  async () => {
    const { target, calls } = await mounted({
      inter: { web: { set_up: false, offered: true, consent: false,
        reason: 'web lookup is not set up on this server' } },
    });
    assert.match(q(target, '.meds-webnote').textContent,
      /Web lookup is not set up on this server, so the check uses only BALM’s own medical library\. Nothing is sent outside BALM\./);
    q(target, '.meds-check').dispatch('click');
    await tick();
    assert.deepEqual(posted(calls).map((c) => c.opts.body.mode), ['local']);
    assert.equal(q(target, '.meds-consent'), null);
    page.unmount();
  });

test('when a check cannot start the panel says why, in a sentence', async () => {
  const one = await mounted({ meds: [MEDS[0]] });
  assert.equal(q(one.target, '.meds-check'), null);
  assert.match(q(one.target, '.meds-cannot').textContent,
    /Add at least two medicines, or type in something you are thinking of taking/);

  const noAi = await mounted({ inter: { ai: { consent: false } } });
  assert.match(q(noAi.target, '.meds-cannot').textContent,
    /needs the built-in AI.*under Account, then Consents/);

  const nothing = await mounted({ inter: {
    web: { set_up: false, offered: true, consent: false, reason: 'x' },
    library: { set_up: false, consent: true } } });
  assert.match(q(nothing.target, '.meds-cannot').textContent,
    /Neither the web lookup nor the medical library is set up/);

  const e = new Error('web lookup is not set up on this server');
  e.code = 'lookup_unavailable'; e.status = 503;
  const refused = await mounted({ checkError: e });
  q(refused.target, '.meds-check').dispatch('click');
  await tick();
  assert.match(q(refused.target, '.meds-interlive .degraded').textContent,
    /^Web lookup is not set up on this server\.$/);
  assert.ok(q(refused.target, '.meds-check'), 'the button is back');
});

test('typed-in items are sent with the check and can be taken off again',
  async () => {
    const { target, calls } = await mounted({ meds: [MEDS[0]] });
    const input = q(target, '.meds-extra-input');
    input.value = '  Moonleaf   tea ';
    q(target, '.meds-extra-add').dispatch('click');
    assert.equal(q(target, '.meds-extra-remove').textContent, 'Moonleaf tea ×');
    // one medicine + one typed-in item is enough to check
    q(target, '.meds-extra-input').value = 'moonleaf tea';
    q(target, '.meds-extra-add').dispatch('click');
    q(target, '.meds-extra-input').value = 'Second item';
    q(target, '.meds-extra-add').dispatch('click');
    assert.equal(qa(target, '.meds-extra-remove').length, 2, 'no duplicates');
    qa(target, '.meds-extra-remove')[1].dispatch('click');
    q(target, '.meds-check').dispatch('click');
    await tick();
    assert.deepEqual(posted(calls)[0].opts.body,
      { mode: 'web', extras: ['Moonleaf tea'] });
    page.unmount();
  });

test('result: statements under plain headings, each with its sources',
  async () => {
    const { target } = await mounted({ inter: { last: RESULT } });
    const result = q(target, '.meds-result');
    assert.match(result.textContent, /Checked on /);
    assert.ok(qa(result, '.badge').some(
      (b) => b.textContent === 'Some lookups did not work'));
    assert.match(result.textContent,
      /Only the names of the medicines were sent outside BALM\./);
    // what failed is said
    assert.match(q(result, '.meds-problems').textContent,
      /Not everything could be looked up.*The medical library search did not work for Zytoquixinamine with Secobine/);
    // how each name was identified
    const ids = qa(q(result, '.meds-identified'), 'li').map((li) => li.textContent);
    assert.deepEqual(ids, [
      'Zytoquixinamine: found by the name lookup',
      'Secobine: contains fictamine',
      'Moonleaf: not identified by the name lookup; used as typed']);

    const [first, third] = qa(result, '.meds-pair');
    assert.equal(q(first, 'h3').textContent,
      'Zytoquixinamine with Secobine (fictamine)');
    assert.deepEqual(qa(first, 'h4').map((n) => n.textContent), [
      'What the sources say', 'How serious the sources say it is',
      'What to ask your pharmacist or doctor', 'Sources']);
    const lines = qa(first, '.meds-statements li').map((li) => li.textContent);
    assert.deepEqual(lines, [
      'The label says the two raise each other. [1] [2]',
      'The page lists it as major. [2]',
      'Ask whether you need a blood test. [1]']);
    // sources open in a new tab; a bad address is shown as text, never linked
    const links = qa(first, '.meds-source a');
    assert.deepEqual(links.map((a) => a.getAttribute('href')), [
      'https://dailymed.example.test/label', 'https://pages.example.test/pair']);
    for (const a of links) {
      assert.equal(a.getAttribute('target'), '_blank');
      assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
    }
    const sources = qa(first, '.meds-source').map((li) => li.textContent);
    assert.match(sources[0], /^\[1\] Official label: Fictamine sodium label \(FDA\): Drug interactions \(retrieved /);
    assert.match(sources[0], /What it says.*Excerpt one\./);
    assert.match(sources[2], /^\[3\] Web page: A page with a bad address/);
    assert.match(q(first, '.meds-looked').textContent,
      /^Searched: official labels and the web\. Not searched: the medical library \(the lookup failed\)\.$/);
    assert.equal(qa(first, '.badge').length, 0, 'no rating badge on a pair');

    // sources without a summary are still listed, and said to be just that
    assert.match(third.textContent, /The AI did not write a summary for this combination/);
    assert.match(q(third, '.meds-source').textContent, /Research paper: An invented paper/);
    assert.equal(qa(third, '.meds-source a').length, 0);
  });

test('nothing found is never worded as safe', async () => {
  const { target } = await mounted({ inter: { last: RESULT } });
  const box = q(target, '.meds-nothing');
  assert.equal(q(box, 'h3').textContent, 'Nothing found for these combinations');
  assert.deepEqual(qa(box, 'li').map((li) => li.textContent),
    ['Zytoquixinamine with Moonleaf']);
  assert.match(box.textContent,
    /Nothing found in the sources searched\. This is not the same as safe\./);
  const text = q(target, '.meds-result').textContent;
  assert.ok(!/No interactions found|safe to take|are safe|all clear/i.test(text), text);
  assert.equal(qa(target, '.meds-result .empty').length, 0,
    'no reassuring headline box');
});

test('a changed list marks the result out of date and offers a new check',
  async () => {
    const { target } = await mounted({ inter: { last: { ...RESULT,
      out_of_date: true, added: ['Calmora'], removed: ['Oldamine', 'Secobine'] } } });
    const result = q(target, '.meds-result');
    assert.ok(qa(result, '.badge').some((b) => b.textContent === 'Out of date'));
    assert.match(q(result, '.degraded').textContent,
      /^Your list has changed since this check: Calmora was added; Oldamine and Secobine are no longer on it\. The result below is out of date\.$/);
    assert.equal(q(target, '.meds-check').textContent, 'Check again');
    assert.ok(q(result, '.meds-pair'), 'the old result is still readable');
  });

test('a check that failed says why and can be tried again', async () => {
  const { target, calls } = await mounted({ inter: { failed: {
    job_id: 'j0', status: 'failed', error_code: 'lookups_failed',
    error: 'None of the lookups worked, so nothing was checked. Please try again in a few minutes.' } } });
  assert.match(q(target, '.meds-interlive .degraded').textContent,
    /^The last check did not finish\. None of the lookups worked, so nothing was checked\./);
  const again = q(target, '.meds-check');
  assert.equal(again.textContent, 'Try again');
  again.dispatch('click');
  await tick();
  assert.equal(posted(calls).length, 1);
  page.unmount();

  const jobs = [{ status: 'failed', then: { failed: { job_id: 'j1',
    status: 'failed', error: 'The AI took too long to answer. Please try again.' } } }];
  const b = await mounted({ jobs });
  q(b.target, '.meds-check').dispatch('click');
  await tick(40);
  assert.match(q(b.target, '.meds-interlive .degraded').textContent,
    /The AI took too long to answer/);
  assert.equal(q(b.target, '.meds-check').textContent, 'Try again');
});

test('the check panel failing to load leaves the rest of the page working',
  async () => {
    const { target } = await mounted({ failInter: true });
    assert.equal(qa(target, '.meds-med').length, 3);
    const panel = q(target, '.meds-inter');
    assert.match(q(panel, '.degraded').textContent,
      /The interaction check could not be loaded/);
    assert.match(q(panel, '.meds-disclaimer').textContent, /not medical advice/);
    assert.equal(q(panel, '.meds-check'), null);
  });

test('med load failure shows a plain banner, never fake meds', async () => {
  const { target } = await mounted({ failMeds: true });
  assert.match(q(target, '.degraded').textContent, /problem on our side/);
  assert.equal(qa(target, '.meds-med').length, 0);
  assert.ok(qa(target, '.badge').some((b) => b.textContent === 'Could not load'));
});

test('empty state when no meds exist: a first step, no "0 of 0" strip', async () => {
  const { target } = await mounted({ meds: [], days: [] });
  assert.ok(target.textContent.includes('No medications yet'));
  assert.ok(target.textContent.includes('Add what you take'));
  assert.equal(q(target, '.meds-strip'), null, 'no check-in strip to fill');
  assert.equal(qa(target, '.badge').filter(
    (b) => /taken|medication/.test(b.textContent)).length, 0);
  assert.equal(qa(target, '.tab')[1].textContent, 'Past');
});

test('unmount aborts without throwing', async () => {
  await mounted();
  page.unmount();
  assert.ok(true);
});

/* ------------------------------------------------- check-in log download */
/* Stand-ins for the browser's fetch and object URLs; `made` collects the
 * links the page builds to hand the file to the browser. */
async function withDownload(reply, run) {
  const { ui } = await import('../../../static/kit/balm.js');
  const fetched = [];
  const made = [];
  const said = [];
  const real = { fetch: globalThis.fetch, create: globalThis.URL.createObjectURL,
    revoke: globalThis.URL.revokeObjectURL, element: document.createElement, toast: ui.toast };
  globalThis.fetch = async (url, init) => { fetched.push({ url, init }); return reply(); };
  globalThis.URL.createObjectURL = () => 'blob:mock-meds';
  globalThis.URL.revokeObjectURL = () => {};
  document.createElement = function createElement(tag) {
    const node = real.element.call(this, tag);
    if (tag === 'a') {
      node.clicked = 0;
      node.addEventListener('click', () => { node.clicked += 1; });
      made.push(node);
    }
    return node;
  };
  ui.toast = (text, tone) => { said.push([text, tone]); };
  try {
    await run({ fetched, made, said });
  } finally {
    globalThis.fetch = real.fetch;
    globalThis.URL.createObjectURL = real.create;
    globalThis.URL.revokeObjectURL = real.revoke;
    document.createElement = real.element;
    ui.toast = real.toast;
  }
}

test('the page head offers the check-in log as a spreadsheet, in the kit\'s quiet button', async () => {
  await withDownload(() => ({ ok: true, status: 200, blob: async () => ({ size: 24 }) }),
    async ({ fetched, made, said }) => {
      const { target, calls } = await mounted();
      const row = q(target, '.page-head .meds-downloads');
      assert.ok(row, 'the download sits in the page head');
      assert.equal(row.hasAttribute('hidden'), false);
      const b = q(row, 'button.meds-export-csv');
      assert.equal(b.textContent, 'Download check-in log (CSV)');
      assert.equal(b.getAttribute('type'), 'button');
      assert.ok(b.classList.contains('btn') && b.classList.contains('btn-quiet'));
      assert.match(b.getAttribute('title'), /every day you ticked a medicine as taken/);
      assert.equal(fetched.length, 0, 'nothing is downloaded until it is asked for');

      const before = made.length;
      b.click();
      await tick();
      assert.equal(fetched.length, 1);
      assert.equal(fetched[0].url, '/api/meds/export?format=csv', 'the audited export route');
      assert.equal(fetched[0].init.credentials, 'same-origin');
      const link = made[made.length - 1];
      assert.equal(made.length, before + 1);
      assert.equal(link.getAttribute('href'), 'blob:mock-meds');
      assert.equal(link.getAttribute('download'), 'balm-med-adherence.csv');
      assert.equal(link.clicked, 1, 'the file is handed to the browser');
      assert.deepEqual(said, []);
      assert.equal(calls.some((c) => c.path.startsWith('/api/meds/export')), false,
        'the file does not go through the JSON api helper');
    });
});

test('a check-in log download that fails says so and saves nothing', async () => {
  await withDownload(() => ({ ok: false, status: 403, blob: async () => ({}) }),
    async ({ fetched, made, said }) => {
      const { target } = await mounted();
      const before = made.length;
      q(target, '.meds-export-csv').click();
      await tick();
      assert.equal(fetched.length, 1);
      assert.equal(made.length, before, 'no file is handed over');
      assert.deepEqual(said, [['The download did not start. Please try again in a moment.', 'fail']]);
    });
});

test('the download is offered for past medications too, and not for an empty or unloaded list', async () => {
  const past = await mounted({ meds: [MEDS[2]], days: [] });
  assert.equal(q(past.target, '.meds-downloads').hasAttribute('hidden'), false,
    'a stopped medicine still has a log');
  const empty = await mounted({ meds: [], days: [] });
  assert.equal(q(empty.target, '.meds-downloads').hasAttribute('hidden'), true);
  const down = await mounted({ failMeds: true });
  assert.equal(q(down.target, '.meds-downloads').hasAttribute('hidden'), true);
});

/* ---- S12 (2026-11-22): a start date is only ever one the person gave ---- */

const UNDATED = { id: 'm7', name: 'Metformin', code: '', dose: '500 mg', route: '',
  schedule: '', prescriber_id: '', notes: '', active: true, start_day: null,
  end_day: null, created_day: '2026-11-06', updated_day: '2026-11-06' };

test('add form: saving with the start date left empty sends no day for it', async () => {
  const { target, calls } = await mounted();
  q(target, '.meds-addtoggle').dispatch('click');
  const form = q(target, '.meds-form');
  q(form, '.meds-name-input').value = 'Metformin';
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  const post = calls.find((c) => c.path === '/api/meds/meds' && c.opts.method === 'POST');
  assert.ok(post, 'only the name is needed');
  assert.equal(post.opts.body.start_day, null);
  assert.ok(!JSON.stringify(post.opts.body).includes(TODAY), 'today is not sent as any date');
});

test('a medicine with no start date: the card says so, and Edit can add the date or leave it', async () => {
  const { target, calls } = await mounted({ meds: [UNDATED], days: [] });
  const card = q(target, '.meds-med');
  assert.match(card.textContent, /Ongoing, no start date recorded/);
  assert.ok(!/Since|Started|unknown date|Nov 6, 2026/.test(card.textContent), card.textContent);
  btn(card, /^Edit$/).dispatch('click');
  let form = q(target, '.meds-editbox form');
  assert.equal(q(form, '.meds-start').value, '', 'no day is offered for it');
  // saved untouched, the start stays "not known"
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  let patch = calls.filter((c) => c.path === '/api/meds/meds/m7' && c.opts.method === 'PATCH').pop();
  assert.equal(patch.opts.body.start_day, null);
  // the person adds the date later
  btn(q(target, '.meds-med'), /^Edit$/).dispatch('click');
  form = q(target, '.meds-editbox form');
  q(form, '.meds-start').value = '2019-03-04';
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  patch = calls.filter((c) => c.path === '/api/meds/meds/m7' && c.opts.method === 'PATCH').pop();
  assert.equal(patch.opts.body.start_day, '2019-03-04');
});

test('edit: emptying a start date takes it back (sent as null)', async () => {
  const { target, calls } = await mounted();
  btn(qa(target, '.meds-med')[0], /^Edit$/).dispatch('click');
  const form = q(target, '.meds-editbox form');
  assert.equal(q(form, '.meds-start').value, '2026-01-05');
  q(form, '.meds-start').value = '';
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  const patch = calls.find((c) => c.path === '/api/meds/meds/m1' && c.opts.method === 'PATCH');
  assert.equal(patch.opts.body.start_day, null);
});

test('a half-typed start date is not saved as "no start date"', async () => {
  const { target, calls } = await mounted();
  q(target, '.meds-addtoggle').dispatch('click');
  const form = q(target, '.meds-form');
  q(form, '.meds-name-input').value = 'Metformin';
  q(form, '.meds-start').validity = { badInput: true };   // what a browser reports for "11/dd/yyyy"
  form.dispatch('submit', { preventDefault() {} });
  await tick();
  assert.match(q(form, '.meds-formerr').textContent, /finish the start date, or clear it/);
  assert.ok(!calls.some((c) => c.path === '/api/meds/meds' && c.opts.method === 'POST'));
});

test('stopping a medicine with no start date sends today as its last day', async () => {
  const { target, calls } = await mounted({ meds: [UNDATED], days: [] });
  q(target, '.meds-stop').dispatch('click');
  await confirmDialog(/^Stop taking$/);
  const patch = calls.find((c) => c.opts.method === 'PATCH');
  assert.deepEqual(patch.opts.body, { active: false, end_day: TODAY });
});

test('a stopped medicine with no start date is listed under Past without one', async () => {
  const { target } = await mounted({ meds: [{ ...UNDATED, active: false, end_day: '2026-11-01' }], days: [] });
  const card = q(target, '.meds-med');
  assert.match(card.textContent, /Taken until Nov 1, 2026, no start date recorded/);
  assert.ok(!/Taken from|Started/.test(card.textContent), card.textContent);
});
