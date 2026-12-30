/* node --test, ERRATA E41 (onboarding): the getting-started page.
 *  - A medicine kept from the review is saved with its dose, how often and reason in the
 *    card's own fields, not all as its name (the interaction check reads the name).
 *  - An answer that shows an emergency sign: the server's notice (911; 988 for thoughts of
 *    self-harm) is shown first, as an alert with call links, and not twice; on the review too.
 * Browser-strict kit domstub with a fake server. Synthetic words only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';
import { COPY, createConsult, draftBody } from '../../../static/shell/onboard_consult.js';

const flush = async (n = 12) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };

const HEADLINE = 'If this is happening now, call 911 right away.';
const CRISIS = 'If you are thinking about harming yourself, call or text 988 (the 988 Suicide & Crisis Lifeline, United States) at any hour. If you are in immediate danger, call 911.';
const CANNOT = 'BALM cannot help in an emergency. 911 is the emergency number in the United States; anywhere else, call your local emergency number.';
const NOTICE = { level: 'now', categories: ['self_harm'], headline: HEADLINE, lines: [CRISIS, CANNOT] };
const said = (n) => [n.headline, ...n.lines].join(' ');

const Q1 = { id: 'conditions', index: 1, total: 2, text: 'What health problems would you like to note?', options: [], multi: true, input: 'text' };
const Q2 = { id: 'worries', index: 2, total: 2, text: 'What weighs on you most?', options: [], multi: true, input: 'text' };
const turnReply = (over) => ({
  session: 'S', reply_text: '', reply_audio_b64: null, reply_audio_mime: null, heard: null, outcome: 'answered',
  question: Q2, progress: { index: 2, total: 2, answered: ['conditions'], skipped: [] }, profile_delta: {}, done: false,
  profile: null, voice: { asr: 'off', tts: 'off', reason: null }, script: 'onboard_profile_v1', saved: true, noted: null,
  emergency: null, ...over,
});

function fakeServer({ turns, progress }) {
  const calls = [];
  let i = 0;
  async function api(path, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const body = opts.body === undefined ? undefined : JSON.parse(JSON.stringify(opts.body));
    calls.push({ path, method, body });
    if (path === '/api/onboard/turn') return turns[Math.min(i++, turns.length - 1)];
    if (path === '/api/onboard/progress') return progress;
    if (path === '/api/onboard/drafts') return body.claim ? { claimed: body.claim, already: [], stale: [], released: [] } : { saved: true };
    if (path === '/api/meds/meds') return { med: { id: 'm1', ...body } };
    if (path === '/api/onboard/voice') return { asr: { available: false, reason: 'not_configured' } };
    throw new Error(`unexpected ${method} ${path}`);
  }
  api.calls = calls;
  return api;
}

function setup(server, opts = {}) {
  const doc = installDom();
  const root = doc.createElement('div');
  doc.body.appendChild(root);
  const c = createConsult(root, { api: server, env: {}, nav: () => {}, ...opts });
  return { root, c, el: c.elements };
}

/* ------------------------------------------------------------------ the medicine's fields */

test('a kept medicine is saved with its dose, how often and reason in their own fields', () => {
  const cases = [
    ['Warfarin 5 mg daily', { name: 'Warfarin', dose: '5 mg', schedule: 'daily' }],
    ['Aspirin 81 mg every morning', { name: 'Aspirin', dose: '81 mg', schedule: 'every morning' }],
    ['Metformin for my sugar', { name: 'Metformin', notes: 'for my sugar' }],
    ['Lisinopril 10 mg once a day in the morning', { name: 'Lisinopril', dose: '10 mg', schedule: 'once a day in the morning' }],
    ['Metformin 1,000 mg twice a day with meals for type 2 diabetes',
      { name: 'Metformin', dose: '1,000 mg', schedule: 'twice a day with meals', notes: 'for type 2 diabetes' }],
    ['Testlevo .5 mg', { name: 'Testlevo', dose: '.5 mg' }],
    ['Vitamin D3 2,000 IU once a day', { name: 'Vitamin D3', dose: '2,000 IU', schedule: 'once a day' }],
    ['Testinhaler 2 puffs every 4 hours as needed', { name: 'Testinhaler', dose: '2 puffs', schedule: 'every 4 hours as needed' }],
    ['Metformin, 500 mg, twice daily', { name: 'Metformin', dose: '500 mg', schedule: 'twice daily' }],
    ['Testwarfarin 2.5-5 mg daily', { name: 'Testwarfarin', dose: '2.5-5 mg', schedule: 'daily' }],
    ['Testpain 1 to 2 tablets as needed', { name: 'Testpain', dose: '1 to 2 tablets', schedule: 'as needed' }],
    ['  metformin 500 mg ', { name: 'metformin', dose: '500 mg' }],
  ];
  for (const [typed, body] of cases) assert.deepEqual(draftBody('medicine', typed), body, typed);
});

test('a medicine with nothing clear to split keeps all its words as the name, and never a start day', () => {
  for (const typed of ['Testcream on both knees', '2 tablets of Testpain', 'Testlisinopril 10 mg/Testhctz 12.5 mg daily',
    'for my sugar', 'Testvitamin 500']) {
    assert.deepEqual(draftBody('medicine', typed), { name: typed }, typed);
  }
  for (const day of [undefined, '', '2019-03-12']) {
    const body = draftBody('medicine', 'Warfarin 5 mg daily', day);
    assert.equal(Object.keys(body).some((k) => /start|day|date/.test(k)), false);
  }
  assert.equal(draftBody('medicine', '   '), null);
});

/* The review of this fix: a number written just before the strength's own number was cut off,
 * so the card got a wrong name and a different dose ("Testa 1/" and "2 tablet"). */
test('a fraction or a slash dose is one strength, never cut at the slash', () => {
  const cases = [
    ['Testa 1/2 tablet daily', { name: 'Testa', dose: '1/2 tablet', schedule: 'daily' }],
    ['Testcet 5/325 mg as needed', { name: 'Testcet', dose: '5/325 mg', schedule: 'as needed' }],
    ['Testril/HCTZ 20/12.5 mg daily', { name: 'Testril/HCTZ', dose: '20/12.5 mg', schedule: 'daily' }],
    ['Testcet 5 / 325 mg', { name: 'Testcet', dose: '5 / 325 mg' }],
  ];
  for (const [typed, body] of cases) assert.deepEqual(draftBody('medicine', typed), body, typed);
});

test('a number of its own before the strength keeps all the words as the name', () => {
  for (const typed of ['Testa 1 1/2 tablets at night', 'Testa 1 000 mg', 'Testa 2 x 500 mg', 'Testa 2x 500 mg',
    'Testa 1 or 2 tablets as needed', 'Testa 2.5 or 5 mg', 'Testa 1/2 or 1 tablet at night', 'Testa 1 and 1/2 tablets',
    'Testa 1/ 2/3 tablets', 'Testinsulin 70/30 20 units twice daily', 'Testa 1 1/2 tablets for sleep', 'Testa 1, 000 mg',
    'Testa 1/2 of a 10 mg tablet', 'Testa 2 of the 5 mg tablets', 'Testa half a 10 mg tablet at night',
    'Testa two 500 mg tablets', 'Testa ½ a 10 mg tablet', 'Testa 1½ 5 mg tablets']) {
    assert.deepEqual(draftBody('medicine', typed), { name: typed }, typed);
  }
  // a number written into the name is not a number of its own
  assert.deepEqual(draftBody('medicine', 'Vitamin B12 1000 mcg'), { name: 'Vitamin B12', dose: '1000 mcg' });
  assert.deepEqual(draftBody('medicine', 'Omega-3 1 g daily'), { name: 'Omega-3', dose: '1 g', schedule: 'daily' });
});

test('the dose field never starts in the middle of what the person wrote as one amount', () => {
  const typed = ['Testa 1/2 tablet daily', 'Testa 1 1/2 tablets at night', 'Testcet 5/325 mg as needed', 'Testa 1 000 mg',
    'Testa 2 x 500 mg', 'Testa 1 or 2 tablets as needed', 'Testril/HCTZ 20/12.5 mg daily', 'Testa 2.5 or 5 mg',
    'Testa 10/325', 'Testcet 5-325 mg', 'Testa 3 1/2 mg at bedtime', 'Testa 1,5 mg', 'Testa 0.5mg at night',
    'Testinsulin 70/30 20 units twice daily', 'Testsym 160/4.5 2 puffs twice daily', 'Testa 100 mg/5 ml twice a day',
    'Testa patch 25 mcg/hr every 72 hours', 'Testa 5 mg daily for my heart', 'Vitamin D 50,000 IU once a week',
    'Testa 1/2 of a 10 mg tablet', 'Testa 2 of the 5 mg tablets', 'Testa 24 hr 10 mg', 'Vitamin D3 2,000 IU'];
  const letters = (s) => s.replace(/[^\p{L}\p{N}]/gu, '');
  for (const words of typed) {
    const body = draftBody('medicine', words);
    // every letter and digit is kept, in the order typed
    assert.equal(letters([body.name, body.dose, body.schedule, body.notes].filter(Boolean).join(' ')), letters(words), words);
    if (!body.dose) continue;
    // no number of its own is left behind in the name
    assert.doesNotMatch(body.name, /(?:^|[\s(])[\d.,/]*\d/, words);
    assert.match(body.dose, /^[\d.,]/, words);
  }
});

test('Save the ticked ones posts a medicine with a fraction whole, not cut at the fraction', async () => {
  const typed = 'Testa 1 1/2 tablets at night';
  const server = fakeServer({
    turns: [turnReply({ outcome: 'started', question: Q1, progress: { index: 1, total: 2, answered: [], skipped: [] }, reply_text: Q1.text }),
      turnReply({ done: true, question: null, progress: { index: 2, total: 2, answered: ['medications'], skipped: [] }, reply_text: 'Thank you.', profile: { version: 1 } })],
    progress: { said: { medications: typed }, ai: true, emergency: null,
      drafts: [{ id: 'medicine-bbbbbbbbbbbb', kind: 'medicine', card: 'meds', text: typed, decision: null, ticked: true, read_by: 'model' }] },
  });
  const t = setup(server, { onDone: () => {} });
  await t.c.start();
  await t.c.sendText(typed); await flush();
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.deepEqual(server.calls.filter((c) => c.path === '/api/meds/meds').map((c) => c.body), [{ name: typed }]);
});

test('Save the ticked ones posts the medicine to its card with the fields split', async () => {
  const server = fakeServer({
    turns: [turnReply({ outcome: 'started', question: Q1, progress: { index: 1, total: 2, answered: [], skipped: [] }, reply_text: Q1.text }),
      turnReply({ done: true, question: null, progress: { index: 2, total: 2, answered: ['medications'], skipped: [] }, reply_text: 'Thank you.', profile: { version: 1 } })],
    progress: { said: { medications: 'Warfarin 5 mg daily' }, ai: true, emergency: null,
      drafts: [{ id: 'medicine-aaaaaaaaaaaa', kind: 'medicine', card: 'meds', text: 'Warfarin 5 mg daily', decision: null, ticked: true, read_by: 'model' }] },
  });
  let done = 0;
  const t = setup(server, { onDone: () => { done++; } });
  await t.c.start();
  await t.c.sendText('Warfarin 5 mg daily'); await flush();
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  const posted = server.calls.filter((c) => c.path === '/api/meds/meds').map((c) => c.body);
  assert.deepEqual(posted, [{ name: 'Warfarin', dose: '5 mg', schedule: 'daily' }]);
  assert.equal(done, 1);
});

/* ------------------------------------------------------------------ the emergency notice */

test('an answer with an emergency sign: the notice comes first, as an alert with call links, said once', async () => {
  const server = fakeServer({ turns: [
    turnReply({ outcome: 'started', question: Q1, progress: { index: 1, total: 2, answered: [], skipped: [] }, reply_text: Q1.text }),
    turnReply({ emergency: NOTICE, reply_text: `${said(NOTICE)} Thank you. ${Q2.text}` }),
    turnReply({ question: Q2, reply_text: `Thank you. ${Q2.text}` }),
  ], progress: {} });
  const t = setup(server);
  await t.c.start();
  await t.c.sendText('I keep thinking about ending my life'); await flush();
  const kids = t.el.log.children;
  const box = t.el.log.querySelector('.onb-emergency');
  assert.ok(box, 'an emergency notice is in the log');
  assert.equal(box.getAttribute('role'), 'alert');
  assert.equal(box.querySelector('.onb-emergency-head').textContent, HEADLINE);
  assert.deepEqual(box.querySelectorAll('.onb-emergency-line').map((n) => n.textContent), [CRISIS, CANNOT]);
  assert.deepEqual(box.querySelectorAll('a').map((a) => [a.textContent, a.getAttribute('href')]),
    [[COPY.call911, 'tel:911'], [COPY.call988, 'tel:988']]);
  // first: right after what the person typed, before the routine reply; and not said twice
  const at = kids.indexOf(box);
  assert.equal(kids[at - 1].textContent, 'I keep thinking about ending my life');
  assert.equal(kids[at + 1].textContent, `Thank you. ${Q2.text}`);
  assert.equal(t.el.log.textContent.split(HEADLINE).length - 1, 1);
  // the next routine answer adds no notice
  await t.c.sendText('sleep'); await flush();
  assert.equal(t.el.log.querySelectorAll('.onb-emergency').length, 1);
  t.c.destroy();
});

test('the review shows the notice first when an answer showed a sign', async () => {
  const chest = { level: 'now', categories: ['chest_pain'], headline: HEADLINE, lines: [CANNOT] };
  const server = fakeServer({
    turns: [turnReply({ outcome: 'started', question: Q1, progress: { index: 1, total: 2, answered: [], skipped: [] }, reply_text: Q1.text }),
      turnReply({ done: true, question: null, emergency: chest, reply_text: `${said(chest)} Thank you.`, profile: { version: 1 } })],
    progress: { said: { conditions: 'crushing chest pain right now' }, ai: true, emergency: chest, drafts: [] },
  });
  const t = setup(server);
  await t.c.start();
  await t.c.sendText('crushing chest pain right now'); await flush();
  const first = t.el.doneBox.children[0];
  assert.equal(first.getAttribute('class'), 'onb-emergency');
  assert.equal(first.querySelector('.onb-emergency-head').textContent, HEADLINE);
  assert.deepEqual(first.querySelectorAll('a').map((a) => a.getAttribute('href')), ['tel:911']);
  t.c.destroy();
});
