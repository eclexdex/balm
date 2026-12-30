/* node --test for static/shell/onboard_consult.js: the onboarding interview page.
 * The typed path end to end, saved progress (a reload resumes), the person's own words kept
 * as draft entries that are saved only when ticked and only through each card's own route,
 * truthful wording, dates, and the microphone slot. Browser-strict kit domstub with a fake
 * server (no network, no real microphone). Synthetic words only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom } from './kit/domstub.mjs';
import { ApiError } from '../../static/kit/balm.js';
import consultPage, { COPY, createConsult, draftBody } from '../../static/shell/onboard_consult.js';
import { COPY as MIC_COPY, TRANSCRIBE_URL, VOICE_URL } from '../../static/shell/onboard_mic.js';

const SRC = readFileSync(fileURLToPath(new URL('../../static/shell/onboard_consult.js', import.meta.url)), 'utf8');
const flush = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };

/* ------------------------------------------------------------------ fakes */

const QUESTIONS = [
  { id: 'conditions', text: 'What health problems would you like to note?', options: [], multi: true, input: 'text' },
  { id: 'medications', text: 'What meds do you take?', options: [], multi: true, input: 'text' },
  { id: 'history', text: 'What past health event would you like to note?', options: [], multi: true, input: 'text' },
  { id: 'history_date', text: 'When did that happen?', options: [], multi: false, input: 'date', year_ok: true },
  { id: 'worries', text: 'What weighs on you most?', options: [{ label: 'Pain', value: 'pain' }, { label: 'Sleep', value: 'sleep' }], multi: true, input: 'text' },
  { id: 'tone', text: 'What kind of words feel best?', options: [{ label: 'Plain words', value: 'plain' }, { label: 'Health terms are okay', value: 'clinical' }], multi: false, input: 'text' },
  { id: 'reminder_date', text: 'What day would you like a nudge?', options: [], multi: false, input: 'date', year_ok: false, min: '2026-11-10' },
];
const N = QUESTIONS.length;
const LIST = { conditions: 'conditions', medications: 'medications', history: 'history_notes', worries: 'worries' };
const DRAFT_KIND = { medications: ['medicine', 'meds'], conditions: ['problem', 'records'], history: ['visit', 'visit'] };
const split = (text) => String(text).split(/\s*[,;]\s*|\s+and\s+/).map((x) => x.trim()).filter(Boolean);

/** A server double that behaves like balm/core/onboard_voice.py for the page's purposes:
 *  one consult per "account", saved on the server, resumed by a turn with no session. */
function makeServer(over = {}) {
  const calls = [];
  const tokens = new Map();
  const db = { saved: null, raw: {}, decided: {}, meds: [], problems: [], visits: [] }; // what the server keeps
  let seq = 0;
  let flow = { state: 'consult', next: 'tune', steps: ['art', 'consult', 'tune', 'done'] };
  const nextFlow = { art: 'consult', consult: 'tune', tune: 'done', done: null };
  const blank = () => ({ version: 1, conditions: [], medications: [], worries: [], history_notes: [], comfort: { tone: 'plain', reading_level: 6 }, focus_cards: [], reminders: [] });
  const copy = (o) => JSON.parse(JSON.stringify(o));
  const reply = (st, extra = {}) => {
    const id = `S${++seq}`;
    tokens.set(id, copy(st));
    if (over.store !== false) db.saved = copy(st);
    const q = st.i < N ? { ...QUESTIONS[st.i], index: st.i + 1, total: N } : null;
    return {
      session: id, reply_text: (extra.ack ? extra.ack + ' ' : '') + (q ? q.text : 'Thank you for sharing what feels right.'),
      reply_audio_b64: null, reply_audio_mime: null, heard: null, outcome: extra.outcome, question: q,
      progress: { index: q ? q.index : N, total: N, answered: st.ans.slice(), skipped: st.skp.slice() },
      profile_delta: extra.delta || {}, done: !q, profile: q ? null : st.p, voice: { asr: 'off', tts: 'off', reason: null },
      script: 'onboard_profile_v1', saved: over.store !== false, noted: extra.noted === undefined ? null : extra.noted,
    };
  };
  const drafts = () => {
    const out = [];
    for (const [qid, [kind, card]] of Object.entries(DRAFT_KIND)) {
      if (!db.saved || !db.saved.ans.includes(qid) || typeof db.raw[qid] !== 'string') continue;
      for (const text of split(db.raw[qid])) {
        const id = `${kind}-${Buffer.from(text.toLowerCase()).toString('hex').padEnd(12, '0').slice(0, 12)}`;
        const d = { id, kind, card, text, decision: db.decided[id] || null };
        if (kind === 'visit') { const when = db.saved.ans.includes('history_date') ? db.raw.history_date : null; d.date = when && when.length === 10 ? when : null; d.year = when ? when.slice(0, 4) : null; }
        out.push(d);
      }
    }
    return out;
  };
  async function api(path, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const body = opts.body === undefined ? undefined : copy(opts.body);
    calls.push({ path, method, body });
    if (over[path]) { const r = await over[path](body, calls, db); if (r !== undefined) return r; }
    if (path === VOICE_URL) return over.voice || { asr: { available: false, reason: 'not_configured' } };
    if (path === TRANSCRIBE_URL) return { outcome: 'ok', text: 'spoken words here', kept: false };
    if (path === '/api/onboard/state') return { ...flow };
    if (path === '/api/onboard/advance') { flow = { ...flow, state: body.to, next: nextFlow[body.to] }; return { ...flow, changed: true }; }
    if (path === '/api/onboard/skip') { flow = { ...flow, state: 'done', next: null }; return { ...flow, changed: true }; }
    if (path === '/api/onboard/apply') return { changed: true };
    if (path === '/api/onboard/progress') {
      const st = db.saved;
      const said = {};
      if (st) for (const k of st.ans) if (typeof db.raw[k] === 'string') said[k] = db.raw[k];
      return { consult: { saved: !!st, answered: st ? st.ans.length : 0, done: !!st && st.i >= N, index: st ? Math.min(st.i + 1, N) : 0, total: N, profile: st && st.i >= N ? st.p : null },
        said, drafts: drafts(), targets: { meds: true, records: true, visit: true }, store: over.store !== false };
    }
    if (path === '/api/onboard/drafts') {
      if (body.claim) { // ERRATA E37: an entry is saved only when the server hands it out
        const claimed = []; const already = [];
        for (const id of body.claim) { if (db.decided[id] === 'kept') already.push(id); else { db.decided[id] = 'kept'; claimed.push(id); } }
        return { claimed, already, stale: [], released: [] };
      }
      if (body.release) {
        const released = body.release.filter((id) => db.decided[id] === 'kept');
        for (const id of released) delete db.decided[id];
        return { claimed: [], already: [], stale: [], released };
      }
      Object.assign(db.decided, body.decisions); return { saved: true };
    }
    if (path === '/api/meds/meds') { db.meds.push(body); return { med: { id: `m${db.meds.length}`, ...body } }; }
    if (path === '/api/records/items') { db.problems.push(body); return { item: { id: `p${db.problems.length}`, ...body } }; }
    if (path === '/api/visit/visits') { db.visits.push(body); return { visit: { id: `v${db.visits.length}`, ...body } }; }
    if (path !== '/api/onboard/turn') throw new ApiError('not_found', 404, 'no route');
    if (!body.session) {
      if (body.action !== 'start' && db.saved && db.saved.ans.length + db.saved.skp.length > 0) {
        return reply(db.saved, { outcome: 'resumed', ack: 'Welcome back. Here is where you left off.', delta: db.saved.p });
      }
      db.raw = {}; db.decided = {};
      return reply({ i: 0, p: blank(), ans: [], skp: [], hist: [] }, { outcome: 'started', ack: 'I will ask a few short questions to set up your home page.', delta: blank() });
    }
    const st = tokens.get(body.session);
    if (!st) throw new ApiError('not_found', 404, 'consult not found; start again');
    const q = QUESTIONS[st.i];
    const push = () => st.hist.push(copy({ i: st.i, p: st.p, ans: st.ans, skp: st.skp }));
    if (body.action === 'skip') { push(); st.skp.push(q.id); delete db.raw[q.id]; st.i++; return reply(st, { outcome: 'skipped', ack: 'That is okay.' }); }
    if (body.action === 'back') {
      const prev = st.hist.pop();
      if (!prev) return reply(st, { outcome: 'back_none', ack: 'This is the first question.' });
      Object.assign(st, prev);
      return reply(st, { outcome: 'back', ack: 'Okay, let us go back.' });
    }
    if (!q) return reply(st, { outcome: 'done' });
    let noted = null;
    const delta = {};
    if (LIST[q.id]) {
      const items = split(body.text);
      st.p[LIST[q.id]] = items.map(() => 'Other note'); delta[LIST[q.id]] = st.p[LIST[q.id]];
      db.raw[q.id] = body.text; noted = items;
    } else if (q.input === 'date') {
      if (!/^\d{4}(-\d{2}-\d{2})?$/.test(String(body.text))) return reply(st, { outcome: 'unclear', ack: 'I could not read that as a date.' });
      db.raw[q.id] = body.text; noted = [body.text];
    } else if (q.id === 'tone') { st.p.comfort.tone = body.choice; delta.comfort = { ...st.p.comfort }; }
    push();
    st.ans.push(q.id);
    st.i++;
    return reply(st, { outcome: 'answered', ack: 'Thank you.', delta, noted });
  }
  api.calls = calls;
  api.db = db;
  api.turns = () => calls.filter((c) => c.path === '/api/onboard/turn');
  api.writes = () => calls.filter((c) => c.method !== 'GET' && c.path !== '/api/onboard/turn');
  return api;
}

function setup(apiOver = {}, opts = {}, api = null) {
  const doc = installDom();
  const root = doc.createElement('div');
  doc.body.appendChild(root);
  const server = api || makeServer(apiOver);
  const navs = [];
  const c = createConsult(root, { api: server, env: opts.env || {}, nav: (p) => navs.push(p), ...opts });
  return { doc, root, api: server, c, navs, el: c.elements };
}

const texts = (log) => log.children.map((n) => n.textContent);
const lastBot = (el) => { const bots = el.log.children.filter((n) => n.getAttribute('class') === 'msg bot'); return bots.length ? bots[bots.length - 1].textContent : ''; };
const isHidden = (n) => n.hasAttribute('hidden');
const isDisabled = (n) => n.hasAttribute('disabled');
async function submit(t, text) { t.el.input.value = text; t.el.form.dispatch('submit'); await flush(); }
async function pick(t, i) { t.el.options.querySelectorAll('button')[i].click(); await flush(); }
/** answer every question the usual way, ending on the review */
async function walk(t, answers = {}) {
  const a = { conditions: 'asthma; a sore ankle', medications: 'metformin 500 mg, aspirin', history: 'knee surgery', history_date: '2019-03-12', worries: 'sleep', reminder_date: '2027-03-12', ...answers };
  for (const q of QUESTIONS) {
    if (a[q.id] === null) { t.el.skipBtn.click(); await flush(); } else if (q.id === 'tone') await pick(t, 0);
    else await submit(t, a[q.id]);
  }
  await flush();
}

/* ------------------------------------------------------------------ 1. copy + source guards */

function syllables(w) {
  const s = w.toLowerCase();
  let n = (s.match(/[aeiouy]+/g) || []).length;
  if (s.endsWith('e') && !s.endsWith('le') && !s.endsWith('ee') && n > 1) n -= 1;
  return Math.max(1, n);
}
function fkGrade(text) {
  const words = text.match(/[A-Za-z']+/g) || [];
  const sentences = Math.max(1, (text.match(/[.!?]+/g) || []).length);
  const syl = words.reduce((a, w) => a + syllables(w), 0);
  return 0.39 * (words.length / sentences) + 11.8 * (syl / words.length) - 15.59;
}

test('UI copy reads at a 4th-grade level (every sentence line, and as one passage)', () => {
  const lines = [];
  const walkCopy = (v) => { if (typeof v === 'string') lines.push(v); else if (v && typeof v === 'object') Object.values(v).forEach(walkCopy); };
  walkCopy(COPY);
  lines.push(COPY.progress(2, 6), COPY.visitYear(2019));
  const sentences = lines.filter((l) => l.split(/\s+/).length >= 4);
  assert.ok(sentences.length >= 30, `only ${sentences.length} lines checked`);
  const over = sentences.map((l) => [l, Math.round(fkGrade(l) * 10) / 10]).filter(([, g]) => g > 5);
  assert.deepEqual(over, []);
  assert.ok(fkGrade(sentences.join(' ')) <= 4, `passage grade ${fkGrade(sentences.join(' '))}`);
});

test('the wording never claims what does not happen', () => {
  const all = JSON.stringify(COPY);
  for (const falseClaim of ['this device', 'this machine', 'private space', 'kept on']) assert.equal(all.includes(falseClaim), false, falseClaim);
  assert.match(COPY.keepBody, /saved to the card named next to it/);
  assert.match(COPY.keepBody, /The rest is thrown out when you finish getting started/);
  assert.match(COPY.notSaved, /BALM is not saving these answers/);
});

test('source guards: no innerHTML, no browser speech, no storage, no direct network, no inline style', () => {
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  for (const bad of [/innerHTML/, /outerHTML/, /insertAdjacentHTML/, /SpeechRecognition/i, /speechSynthesis/, /localStorage/, /sessionStorage/,
    /indexedDB/, /\bfetch\(/, /XMLHttpRequest/, /WebSocket/, /EventSource/, /sendBeacon/, /https?:\/\//, /\.style\b/,
    /setAttribute\(\s*['"]style/, /new Audio\(/, /createObjectURL/, /\beval\(/, /new Function/, /audio_b64/, /want_audio/]) {
    assert.ok(!bad.test(code), `forbidden pattern ${bad}`);
  }
  // a kept draft goes to its card through that card's own route, and nowhere else
  assert.match(code, /medicine: '\/api\/meds\/meds', problem: '\/api\/records\/items', allergy: '\/api\/records\/items', visit: '\/api\/visit\/visits'/);
});

/* ------------------------------------------------------------------ 2. the typed path */

test('mount: first question as text, hint above the box, Go back off, no microphone and no talk about one', async () => {
  const t = setup();
  await t.c.start();
  assert.deepEqual(t.api.turns()[0].body, {});
  assert.match(lastBot(t.el), /I will ask a few short questions.*What health problems would you like to note\?/);
  assert.equal(t.el.count.textContent, `Question 1 of ${N}`);
  assert.equal(t.el.dots.textContent, '◉' + '○'.repeat(N - 1));
  assert.equal(t.el.log.getAttribute('role'), 'log');
  assert.equal(t.el.status.getAttribute('role'), 'status');
  // the answer box is a multi-line box with a label, described by the hint that sits above it
  assert.equal(t.el.input.tagName, 'TEXTAREA');
  assert.equal(t.el.input.getAttribute('aria-describedby'), t.el.hint.getAttribute('id'));
  assert.equal(t.el.hint.textContent, COPY.hint);
  const kids = t.el.panel.children;
  assert.ok(kids.indexOf(t.el.hint) < kids.indexOf(t.el.form), 'the hint comes before the box');
  assert.equal(t.el.panel.querySelector('label').getAttribute('for'), t.el.input.getAttribute('id'));
  assert.equal(isDisabled(t.el.backBtn), true, 'there is nothing to go back to on question 1');
  assert.equal(isHidden(t.el.overBtn), true);
  assert.equal(isHidden(t.el.saveNote), true);
  // speech is not set up in this environment: nothing at all about a microphone
  assert.equal(t.el.micSlot.childNodes.length, 0);
  assert.doesNotMatch(t.el.panel.textContent, /mic|voice|speech|speak/i);
  assert.equal(t.api.calls.some((c) => c.path === VOICE_URL), false);
  // one heading, not two
  assert.equal(t.el.panel.querySelectorAll('h1').length, 1);
  assert.doesNotMatch(t.el.panel.textContent, /Getting started/);
  t.c.destroy();
});

test('typed consult end to end: own words said back, review in own words, onDone(profile)', async () => {
  let got = null;
  const t = setup({}, { onDone: (p) => { got = p; } });
  await t.c.start();
  await submit(t, 'asthma; a sore ankle');
  assert.equal(t.el.count.textContent, `Question 2 of ${N}`);
  assert.equal(t.el.dots.textContent, '●◉' + '○'.repeat(N - 2));
  // the page says back what it took down, in the person's words
  assert.ok(texts(t.el.log).includes(`${COPY.noted}asthma; a sore ankle.`));
  assert.equal(isDisabled(t.el.backBtn), false);
  assert.equal(isHidden(t.el.overBtn), false);
  await submit(t, 'metformin 500 mg');
  t.el.skipBtn.click(); await flush(); // history skipped -> history_date is still asked by this double
  assert.equal(t.api.turns().at(-1).body.action, 'skip');
  await submit(t, '2019');
  // multi-pick chips are typing helpers: they fill the box, Send sends
  const chips = t.el.options.querySelectorAll('button');
  assert.deepEqual(chips.map((b) => b.textContent), ['Pain', 'Sleep']);
  chips[0].click(); chips[1].click();
  assert.equal(t.el.input.value, 'Pain, Sleep');
  assert.equal(chips[0].getAttribute('aria-pressed'), 'true');
  t.el.form.dispatch('submit'); await flush();
  assert.equal(t.api.turns().at(-1).body.text, 'Pain, Sleep');
  // single-choice chips answer at once with the option VALUE
  assert.equal(t.el.hint.textContent, COPY.hintPick);
  await pick(t, 1);
  assert.equal(t.api.turns().at(-1).body.choice, 'clinical');
  await submit(t, '2027-03-12');
  assert.equal(t.c.done, true);
  assert.equal(t.el.count.textContent, COPY.progressDone);
  assert.equal(t.el.dots.textContent, '●'.repeat(N));
  // the review shows what the person said, never a label they did not say
  const summary = t.el.doneBox.querySelector('.onb-summary').textContent;
  assert.match(summary, /Health problems.*asthma; a sore ankle/);
  assert.match(summary, /Medicines.*metformin 500 mg/);
  assert.match(summary, /What weighs on you.*Pain, Sleep/);
  assert.match(summary, /How BALM talks to you.*Medical words are OK/);
  assert.doesNotMatch(t.el.doneBox.textContent, /Other note|Cancer worry|kept on/);
  // the answer box and its buttons are gone from the review (they used to sit above it, disabled)
  for (const node of [t.el.form, t.el.hint, t.el.options, t.el.dateRow, t.el.micSlot]) assert.equal(isHidden(node), true);
  assert.equal(isHidden(t.el.backBtn.parentNode), true);
  assert.equal(t.el.doneBox.querySelectorAll('.onb-fix').length, 1);
  // every turn carried only the sealed session + one answer field
  for (const c of t.api.turns().slice(1)) {
    assert.ok(c.body.session && c.body.session.startsWith('S'));
    assert.deepEqual(Object.keys(c.body).filter((k) => k !== 'session').length, 1, JSON.stringify(c.body));
    assert.ok(['text', 'choice', 'action'].includes(Object.keys(c.body).find((k) => k !== 'session')));
  }
  t.c.destroy();
  assert.equal(got, null, 'nothing is finished until the person presses the button');
});

test('an empty Send says what to do instead of doing nothing; Enter sends, Shift+Enter is a new line', async () => {
  const t = setup();
  await t.c.start();
  const before = t.api.turns().length;
  t.el.form.dispatch('submit'); await flush();
  assert.equal(t.api.turns().length, before);
  assert.equal(t.el.hint.textContent, COPY.hintEmpty);
  assert.equal(t.el.hint.getAttribute('data-tone'), 'warn');
  assert.equal(t.el.input.focused, true);
  t.el.input.value = '   '; t.el.form.dispatch('submit'); await flush();
  assert.equal(t.api.turns().length, before);
  t.el.input.value = 'asthma';
  t.el.input.dispatch('keydown', { key: 'Enter', shiftKey: true }); await flush();
  assert.equal(t.api.turns().length, before, 'Shift+Enter does not send');
  let prevented = false;
  t.el.input.dispatch('keydown', { key: 'Enter', preventDefault() { prevented = true; } }); await flush();
  assert.equal(prevented, true);
  assert.equal(t.api.turns().at(-1).body.text, 'asthma');
  assert.equal(t.el.hint.textContent, COPY.hint, 'the hint is back to normal on the next question');
  assert.equal(t.el.hint.hasAttribute('data-tone'), false);
});

test('a date question offers a day picker that fills the box; a typed date still works', async () => {
  const t = setup();
  await t.c.start();
  assert.equal(isHidden(t.el.dateRow), true);
  for (const a of ['asthma', 'aspirin', 'a fall']) await submit(t, a);
  assert.equal(t.c.question.id, 'history_date');
  assert.equal(isHidden(t.el.dateRow), false);
  assert.equal(t.el.hint.textContent, COPY.hintDate);
  assert.equal(t.el.dateInput.getAttribute('type'), 'date');
  assert.equal(t.el.dateInput.hasAttribute('min'), false);
  assert.equal(t.el.dateRow.querySelector('label').getAttribute('for'), t.el.dateInput.getAttribute('id'));
  t.el.dateInput.value = '2019-03-12'; t.el.dateInput.dispatch('change');
  assert.equal(t.el.input.value, '2019-03-12');
  t.el.form.dispatch('submit'); await flush();
  assert.equal(t.api.turns().at(-1).body.text, '2019-03-12');
  assert.equal(isHidden(t.el.dateRow), true);
  await submit(t, 'sleep'); await pick(t, 0);
  // the reminder day cannot be before the day the server names
  assert.equal(t.c.question.id, 'reminder_date');
  assert.equal(t.el.dateInput.getAttribute('min'), '2026-11-10');
  assert.equal(t.el.dateInput.value, '');
  // an answer the server could not read keeps the question and shows the server's words
  await submit(t, 'next spring');
  assert.equal(t.c.question.id, 'reminder_date');
  assert.match(lastBot(t.el), /could not read that as a date/);
});

/* ------------------------------------------------------------------ 3. saved progress */

test('leaving and coming back resumes on the same question, with nothing asked twice', async () => {
  const server = makeServer();
  const first = setup({}, {}, server);
  await first.c.start();
  await submit(first, 'asthma'); await submit(first, 'metformin');
  first.c.destroy(); // the tab is closed: the page keeps nothing
  const again = setup({}, {}, server);
  await again.c.start();
  assert.deepEqual(server.turns().at(-1).body, {}, 'the page sends no token it could not have');
  assert.equal(again.c.question.id, 'history');
  assert.equal(again.el.count.textContent, `Question 3 of ${N}`);
  assert.match(lastBot(again.el), /Welcome back.*What past health event/);
  assert.equal(isDisabled(again.el.backBtn), false);
  assert.equal(isHidden(again.el.overBtn), false);
  await submit(again, 'knee surgery');
  assert.equal(again.c.question.id, 'history_date');
});

test('coming back after the last question lands on the review, with the words and drafts from the server', async () => {
  const server = makeServer();
  const first = setup({}, {}, server);
  await first.c.start(); await walk(first);
  first.c.destroy();
  const again = setup({}, {}, server);
  await again.c.start(); await flush();
  assert.equal(again.c.done, true);
  assert.match(again.el.doneBox.querySelector('.onb-summary').textContent, /Medicines.*metformin 500 mg, aspirin/);
  assert.equal(again.el.doneBox.querySelectorAll('.onb-draft').length, 5);
});

test('Start over asks first; No keeps everything, Yes clears the saved answers', async () => {
  const asked = [];
  let yes = false;
  const t = setup({}, { ui: { confirmDialog: (o) => { asked.push(o.title); return Promise.resolve(yes); } } });
  await t.c.start(); await submit(t, 'asthma');
  t.el.overBtn.click(); await flush();
  assert.deepEqual(asked, [COPY.startOverTitle]);
  assert.equal(t.c.question.id, 'medications');
  assert.equal(t.api.turns().some((c) => c.body.action === 'start'), false);
  yes = true;
  t.el.overBtn.click(); await flush();
  assert.deepEqual(t.api.turns().at(-1).body, { action: 'start' });
  assert.equal(t.c.question.id, 'conditions');
  assert.equal(t.el.count.textContent, `Question 1 of ${N}`);
  assert.equal(texts(t.el.log).some((x) => x.includes('asthma')), false, 'the old answers are off the page');
  assert.deepEqual(t.c.said, {});
});

test('when the server is not saving, the page says so instead of promising a resume', async () => {
  const t = setup({ store: false });
  await t.c.start();
  assert.equal(t.c.saved, false);
  assert.equal(isHidden(t.el.saveNote), false);
  assert.equal(t.el.saveNote.textContent, COPY.notSaved);
  // the review still shows what was said in this visit (from the page's memory of this visit)
  await walk(t);
  assert.match(t.el.doneBox.querySelector('.onb-summary').textContent, /Medicines.*metformin 500 mg, aspirin/);
});

test('expired token (404): the page picks the consult up from the server copy, with a visible line', async () => {
  let dropped = false;
  const server = makeServer({ '/api/onboard/turn': (body) => { if (!dropped && body.session === 'S2') { dropped = true; throw new ApiError('not_found', 404, 'consult expired; start again'); } } });
  const t = setup({}, {}, server);
  await t.c.start(); await submit(t, 'asthma'); // S2 now
  await submit(t, 'metformin'); // the server refuses S2
  assert.ok(texts(t.el.log).some((x) => x === COPY.expired));
  assert.deepEqual(server.turns().at(-1).body, {});
  assert.equal(t.c.question.id, 'medications', 'back on the question that was being answered');
});

/* ------------------------------------------------------------------ 4. keep what the person typed */

test('draftBody: the exact body each card route takes; a visit needs a real day; empty words save nothing', () => {
  // ERRATA E41: a medicine's dose goes in the card's dose field, not in its name
  assert.deepEqual(draftBody('medicine', '  metformin 500 mg '), { name: 'metformin', dose: '500 mg' });
  assert.deepEqual(draftBody('problem', 'a sore ankle'), { kind: 'problem', display: 'a sore ankle' });
  assert.deepEqual(draftBody('visit', 'knee surgery', '2019-03-12'), { visit_date: '2019-03-12', reason: 'knee surgery' });
  assert.equal(draftBody('visit', 'knee surgery', ''), null);
  assert.equal(draftBody('visit', 'knee surgery', '2019'), null);
  assert.equal(draftBody('medicine', '   '), null);
  assert.equal(draftBody('note', 'x'), null);
});

test('every medicine, problem and past event typed is offered back in the person\'s own words, with where it would go', async () => {
  const t = setup();
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.deepEqual(rows.map((r) => [r.getAttribute('data-kind'), r.querySelector('.onb-draft-text').value, r.querySelector('.onb-draft-where').textContent]), [
    ['medicine', 'metformin 500 mg', COPY.where.medicine], ['medicine', 'aspirin', COPY.where.medicine],
    ['problem', 'asthma', COPY.where.problem], ['problem', 'a sore ankle', COPY.where.problem],
    ['visit', 'knee surgery', COPY.where.visit],
  ]);
  assert.match(t.el.doneBox.textContent, new RegExp(COPY.keepTitle.replace('?', '\\?')));
  assert.equal(t.el.doneBox.querySelector('.onb-keep-says').textContent, COPY.keepBody);
  assert.equal(t.el.doneBox.querySelector('.onb-finish').textContent, COPY.keepBtn);
  // each row: a labelled tick, an editable box, and for a visit the day (filled from the answer)
  for (const r of rows) {
    assert.match(r.querySelector('.onb-draft-tick').getAttribute('aria-label'), /^Keep this one: /);
    assert.equal(r.querySelector('.onb-draft-tick').checked, true);
    assert.equal(r.querySelector('.onb-draft-text').getAttribute('aria-label'), COPY.keepText);
  }
  assert.equal(rows[4].querySelector('.onb-draft-day').value, '2019-03-12');
  // nothing has been saved anywhere yet: listing is not saving
  assert.deepEqual(t.api.writes(), []);
  assert.deepEqual([t.api.db.meds, t.api.db.problems, t.api.db.visits], [[], [], []]);
});

test('only what stays ticked is saved, each through its card\'s own route, in the words on the row; then the step goes on', async () => {
  let got = null;
  const t = setup({}, { onDone: (p) => { got = p; } });
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  rows[1].querySelector('.onb-draft-tick').checked = false; // not the aspirin
  rows[3].querySelector('.onb-draft-text').value = 'sprained left ankle'; // the person fixed the wording
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.deepEqual(t.api.db.meds, [{ name: 'metformin', dose: '500 mg' }]);
  assert.deepEqual(t.api.db.problems, [{ kind: 'problem', display: 'asthma' }, { kind: 'problem', display: 'sprained left ankle' }]);
  assert.deepEqual(t.api.db.visits, [{ visit_date: '2019-03-12', reason: 'knee surgery' }]);
  // the only writes: the card routes, and the note of what was decided
  assert.deepEqual([...new Set(t.api.writes().map((c) => `${c.method} ${c.path}`))].sort(), [
    'POST /api/meds/meds', 'POST /api/onboard/drafts', 'POST /api/records/items', 'POST /api/visit/visits']);
  const decided = Object.values(t.api.db.decided);
  assert.equal(decided.filter((d) => d === 'kept').length, 4);
  assert.equal(decided.filter((d) => d === 'left').length, 1);
  // saved rows say where they went and can no longer be changed
  assert.equal(rows[0].getAttribute('data-decision'), 'kept');
  assert.equal(rows[0].querySelector('.onb-draft-note').textContent, COPY.savedTo.medicine);
  assert.equal(isDisabled(rows[0].querySelector('.onb-draft-text')), true);
  assert.equal(rows[1].hasAttribute('data-decision'), false);
  assert.equal(got.version, 1, 'the step went on, with the server profile');
});

test('a draft that cannot be saved says why and stops the step; what was saved is not sent twice on the retry', async () => {
  let got = 0;
  let fail = true;
  const t = setup({ '/api/records/items': () => { if (fail) throw new ApiError('bad_request', 400, 'display must be 1..512 chars'); } }, { onDone: () => { got++; } });
  await t.c.start(); await walk(t, { history_date: '2019' }); // a year only: the visit has no day yet
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.equal(rows[4].querySelector('.onb-draft-day').value || '', '');
  assert.match(rows[4].textContent, /You said 2019\. Pick the day\./);
  rows[1].querySelector('.onb-draft-text').value = '  ';
  const btn = t.el.doneBox.querySelector('.onb-finish');
  btn.click(); await flush(20);
  assert.equal(got, 0, 'the step does not go on while something ticked is unsaved');
  assert.equal(t.el.doneBox.querySelector('.onb-finish-note').textContent, COPY.keepFailed);
  assert.equal(isDisabled(btn), false);
  assert.equal(rows[1].querySelector('.onb-draft-note').textContent, COPY.keepNeedsText);
  assert.equal(rows[2].querySelector('.onb-draft-note').textContent, COPY.keepError);
  assert.equal(rows[4].querySelector('.onb-draft-note').textContent, COPY.keepNeedsDate);
  assert.deepEqual(t.api.db.meds, [{ name: 'metformin', dose: '500 mg' }]);
  assert.deepEqual(t.api.db.visits, []);
  // fix them: untick one, type the other, pick the day; the saved medicine is not posted again
  fail = false;
  rows[1].querySelector('.onb-draft-tick').checked = false;
  rows[4].querySelector('.onb-draft-day').value = '2019-06-01';
  btn.click(); await flush(20);
  assert.equal(got, 1);
  assert.deepEqual(t.api.db.meds, [{ name: 'metformin', dose: '500 mg' }]);
  assert.deepEqual(t.api.db.problems.map((p) => p.display), ['asthma', 'a sore ankle']);
  assert.deepEqual(t.api.db.visits, [{ visit_date: '2019-06-01', reason: 'knee surgery' }]);
});

test('a reload after saving does not offer or save the same entry again', async () => {
  const server = makeServer();
  const first = setup({}, { onDone: () => { throw new Error('the next step failed'); } }, server);
  await first.c.start(); await walk(first);
  first.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.equal(first.el.doneBox.querySelector('.onb-finish-note').textContent, COPY.saveFailed);
  assert.equal(server.db.meds.length, 2);
  first.c.destroy();
  const again = setup({}, { onDone: () => {} }, server);
  await again.c.start(); await flush();
  const rows = again.el.doneBox.querySelectorAll('.onb-draft');
  assert.equal(rows.length, 5);
  assert.ok(rows.every((r) => r.getAttribute('data-decision') === 'kept' && isDisabled(r.querySelector('.onb-draft-tick'))));
  again.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.equal(server.db.meds.length, 2, 'nothing is saved a second time');
  assert.equal(server.db.problems.length, 2);
  assert.equal(server.db.visits.length, 1);
});

test('two tabs: an entry the other tab saved is not saved again (ERRATA E37)', async () => {
  const server = makeServer();
  const one = setup({}, { onDone: () => {} }, server);
  const two = setup({}, { onDone: () => {} }, server);
  await one.c.start(); await walk(one);
  await two.c.start(); await flush();
  assert.equal(two.el.doneBox.querySelectorAll('.onb-draft').length, 5);
  one.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.equal(server.db.meds.length, 2);
  // the second tab still shows them unsaved; its click saves nothing twice
  two.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.equal(server.db.meds.length, 2);
  assert.equal(server.db.problems.length, 2);
  assert.equal(server.db.visits.length, 1);
  const rows = two.el.doneBox.querySelectorAll('.onb-draft');
  assert.ok(rows.every((r) => r.getAttribute('data-decision') === 'kept'));
  assert.equal(rows[0].querySelector('.onb-draft-note').textContent, COPY.keepElsewhere);
});

test('entries the rules split start unticked and the page says why (ERRATA E37)', async () => {
  const t = setup({
    '/api/onboard/progress': (_b, _c, db) => {
      if (!db.saved || db.saved.i < N) return undefined;
      return { consult: { saved: true, answered: 1, done: true, index: N, total: N, profile: db.saved.p },
        said: { medications: 'Metformin 1,000 mg, penicillin allergy' }, targets: { meds: true, records: true, visit: true }, store: true, ai: false,
        drafts: [{ id: 'medicine-aaaaaaaaaaaa', kind: 'medicine', card: 'meds', text: 'Metformin 1,000 mg', decision: null, ticked: false, read_by: 'rules' },
          { id: 'allergy-bbbbbbbbbbbb', kind: 'allergy', card: 'records', text: 'penicillin', decision: null, ticked: false, read_by: 'rules' }] };
    },
  });
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.deepEqual(rows.map((r) => r.querySelector('.onb-draft-tick').checked), [false, false]);
  assert.equal(rows[1].querySelector('.onb-draft-where').textContent, COPY.where.allergy);
  assert.equal(t.el.doneBox.querySelector('.onb-read-rules').textContent, COPY.readByRules);
  assert.equal(t.el.doneBox.querySelector('.onb-read-noai').textContent, COPY.readNoAi);
  rows[1].querySelector('.onb-draft-tick').checked = true;
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.deepEqual(t.api.db.problems, [{ kind: 'allergy', display: 'penicillin' }]);
  assert.deepEqual(t.api.db.meds, []);
});

test('the review cannot be passed before the server has said what there is to keep', async () => {
  let release;
  let got = 0;
  const t = setup({ '/api/onboard/progress': () => new Promise((r) => { release = r; }) }, { onDone: () => { got++; } });
  await t.c.start();
  for (let i = 0; i < N; i++) { t.el.skipBtn.click(); await flush(); }
  assert.equal(t.c.done, true);
  const early = t.el.doneBox.querySelector('.onb-finish');
  assert.equal(isDisabled(early), true, 'no going on while the drafts are still being fetched');
  release({ consult: { saved: true, done: true }, said: {}, drafts: [{ id: 'medicine-000000000001', kind: 'medicine', card: 'meds', text: 'synthetic-med', decision: null }] });
  await flush();
  const btn = t.el.doneBox.querySelector('.onb-finish');
  assert.equal(isDisabled(btn), false);
  assert.equal(t.el.doneBox.querySelectorAll('.onb-draft').length, 1);
  assert.equal(got, 0);
});

test('nothing named, nothing to keep: the review says so and one button goes on', async () => {
  let got = null;
  const t = setup({}, { onDone: (p) => { got = p; } });
  await t.c.start();
  await walk(t, { conditions: null, medications: null, history: null, history_date: null, worries: null, reminder_date: null });
  assert.equal(t.el.doneBox.querySelectorAll('.onb-draft').length, 0);
  assert.equal(t.el.doneBox.querySelector('.onb-finish').textContent, COPY.goOn);
  assert.doesNotMatch(t.el.doneBox.textContent, /Keep these in your BALM/);
  t.el.doneBox.querySelector('.onb-finish').click(); await flush();
  assert.equal(got.version, 1);
  assert.deepEqual(t.api.writes(), []);
});

/* ------------------------------------------------------------------ 5. finish, back, skip */

test('default finish walks ONB-FLOW to tune, applies via ONB-TUNE, walks to done, goes home', async () => {
  const t = setup();
  await t.c.start();
  await walk(t, { conditions: null, medications: null, history: null, history_date: null, worries: null });
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(12);
  const seq = t.api.calls.filter((c) => c.path.startsWith('/api/onboard/') && !['/api/onboard/turn', '/api/onboard/progress'].includes(c.path))
    .map((c) => `${c.method} ${c.path}${c.body && c.body.to ? ' ' + c.body.to : ''}`);
  assert.deepEqual(seq, ['GET /api/onboard/state', 'POST /api/onboard/advance tune', 'POST /api/onboard/apply',
    'GET /api/onboard/state', 'POST /api/onboard/advance done']);
  assert.equal(t.api.calls.find((c) => c.path === '/api/onboard/apply').body.version, 1);
  assert.deepEqual(t.navs, ['/home']);
});

test('finish failure is visible and keeps the answers for a retry', async () => {
  let fail = true;
  const t = setup({ '/api/onboard/apply': () => { if (fail) throw new ApiError('internal', 500, 'boom'); } });
  await t.c.start();
  for (let i = 0; i < N; i++) { t.el.skipBtn.click(); await flush(); }
  const btn = t.el.doneBox.querySelector('.onb-finish');
  btn.click(); await flush(12);
  assert.equal(t.el.doneBox.querySelector('.onb-finish-note').textContent, COPY.saveFailed);
  assert.equal(isDisabled(btn), false);
  assert.deepEqual(t.navs, []);
  fail = false;
  btn.click(); await flush(12);
  assert.deepEqual(t.navs, ['/home']);
});

test('Go back from the review reopens the last question', async () => {
  const t = setup();
  await t.c.start();
  for (let i = 0; i < N; i++) { t.el.skipBtn.click(); await flush(); }
  assert.equal(t.c.done, true);
  t.el.doneBox.querySelector('.onb-fix').click(); await flush();
  assert.equal(t.c.done, false);
  assert.equal(t.c.question.id, 'reminder_date');
  assert.equal(isHidden(t.el.doneBox), true);
  assert.equal(isHidden(t.el.form), false);
});

test('a server that cannot be reached: a visible line and a retry, no fake progress', async () => {
  let down = true;
  const t = setup({ '/api/onboard/turn': () => { if (down) throw new ApiError('network', 0, 'network error'); } });
  await t.c.start();
  assert.ok(texts(t.el.log).includes(COPY.network));
  assert.equal(t.c.question, null);
  down = false;
  t.el.log.querySelector('.onb-retry').click(); await flush();
  assert.equal(t.c.question.id, 'conditions');
});

test('skip all: standalone it asks, then skips and goes home; hosted, the page has no second skip control', async () => {
  const asked = [];
  const t = setup({}, { ui: { confirmDialog: (o) => { asked.push(o.title); return Promise.resolve(true); } } });
  await t.c.start();
  t.el.skipAllBtn.click(); await flush();
  assert.deepEqual(asked, [COPY.skipAllTitle]);
  assert.ok(t.api.calls.some((c) => c.path === '/api/onboard/skip' && c.method === 'POST'));
  assert.deepEqual(t.navs, ['/home']);
  const hosted = setup({}, { hideSkipAll: true });
  await hosted.c.start();
  assert.equal(hosted.el.panel.querySelector('.onb-skip-all'), null);
});

/* ------------------------------------------------------------------ 6. the microphone slot */

function micEnv() {
  const tracks = [{ stopped: false, stop() { this.stopped = true; } }];
  const env = { tracks, tap: null };
  const node = () => { const l = {}; return { connect() {}, disconnect() {}, addEventListener(t, f) { (l[t] = l[t] || []).push(f); }, removeEventListener() {}, emit(t, e) { for (const f of l[t] || []) f(e); } }; };
  class Ctx {
    constructor() { this.sampleRate = 16000; this.destination = {}; }
    resume() { return Promise.resolve(); }
    close() { return Promise.resolve(); }
    createMediaStreamSource() { return node(); }
    createScriptProcessor() { env.tap = node(); return env.tap; }
    createGain() { const g = node(); g.gain = { value: 1 }; return g; }
  }
  return Object.assign(env, {
    isSecureContext: true, AudioContext: Ctx, setTimeout: () => 0, clearTimeout: () => {},
    navigator: { mediaDevices: { getUserMedia: () => Promise.resolve({ getTracks: () => tracks }) } },
    document: { featurePolicy: { allowsFeature: () => true } },
    talk(ms) { for (let t = 0; t < ms; t += 128) env.tap.emit('audioprocess', { inputBuffer: { getChannelData: () => new Float32Array(2048).fill(0.2) } }); },
  });
}
const VOICE_ON = { asr: { available: true, reason: null }, retention: { default: false, allowed: false }, limits: { max_audio_s: 20 } };

test('speech available: a microphone on each question in words; spoken words go into the box and wait for Send', async () => {
  const env = micEnv();
  const t = setup({ voice: VOICE_ON }, { env });
  await t.c.start(); await t.c.mic.ready; await flush();
  const btn = () => t.el.micSlot.querySelector('.onb-mic-btn');
  assert.ok(btn(), 'a microphone button under the answer box');
  assert.equal(isHidden(t.el.micSlot), false);
  assert.equal(t.el.micSlot.querySelector('.onb-mic-privacy').textContent, MIC_COPY.privacy);
  const turnsBefore = t.api.turns().length;
  t.el.input.value = 'asthma and';
  btn().click(); await flush();
  env.talk(1200);
  btn().click(); await flush();
  // the words are in the box after what was typed, and NOTHING was sent as an answer
  assert.equal(t.el.input.value, 'asthma and spoken words here');
  assert.equal(t.api.turns().length, turnsBefore);
  assert.equal(t.c.question.id, 'conditions');
  // the person changes them, then sends: one ordinary typed turn
  t.el.input.value = 'asthma and a sore ankle';
  t.el.form.dispatch('submit'); await flush();
  assert.deepEqual(Object.keys(t.api.turns().at(-1).body).sort(), ['session', 'text']);
  assert.equal(t.api.turns().at(-1).body.text, 'asthma and a sore ankle');
  assert.equal(t.c.question.id, 'medications');
  assert.ok(btn(), 'still there on the next question');
});

test('sending, skipping or going back while the microphone is open stops it: nothing spoken is added afterwards', async () => {
  const env = micEnv();
  const t = setup({ voice: VOICE_ON }, { env });
  await t.c.start(); await t.c.mic.ready; await flush();
  t.el.micSlot.querySelector('.onb-mic-btn').click(); await flush();
  assert.equal(t.c.mic.recording, true);
  await submit(t, 'typed instead');
  assert.equal(t.c.mic.recording, false);
  assert.equal(env.tracks[0].stopped, true);
  assert.equal(t.api.calls.some((c) => c.path === TRANSCRIBE_URL), false);
  assert.equal(t.el.input.value, '');
  t.el.micSlot.querySelector('.onb-mic-btn').click(); await flush();
  t.el.skipBtn.click(); await flush();
  assert.equal(t.c.mic.recording, false);
});

test('the microphone is offered for answers in words, not for a date or a one-tap choice, and is gone on the review', async () => {
  const env = micEnv();
  const t = setup({ voice: VOICE_ON }, { env });
  await t.c.start(); await t.c.mic.ready; await flush();
  const seen = {};
  for (const q of QUESTIONS) {
    seen[t.c.question.id] = !isHidden(t.el.micSlot);
    if (q.id === 'tone') await pick(t, 0); else await submit(t, { history_date: '2019', reminder_date: '2027-03-12' }[q.id] || 'something');
  }
  assert.deepEqual(seen, { conditions: true, medications: true, history: true, history_date: false, worries: true, tone: false, reminder_date: false });
  assert.equal(t.c.done, true);
  assert.equal(isHidden(t.el.micSlot), true);
});

test('speech set up but not for this person yet: one quiet line that typing works, never a button', async () => {
  const t = setup({ voice: { asr: { available: false, reason: 'consent_required' } } }, { env: micEnv() });
  await t.c.start(); await t.c.mic.ready; await flush();
  assert.equal(t.el.micSlot.querySelectorAll('button').length, 0);
  assert.equal(t.el.micSlot.textContent, MIC_COPY.reasons.consent_required);
  assert.match(t.el.micSlot.textContent, /You can type/);
  const none = setup({ voice: { asr: { available: false, reason: 'not_configured' } } }, { env: micEnv() });
  await none.c.start(); await none.c.mic.ready; await flush();
  assert.equal(none.el.micSlot.childNodes.length, 0);
});

/* ------------------------------------------------------------------ 7. page module */

test('page module shape: default export mount/unmount over ctx.api', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const api = makeServer();
  const c = await consultPage.mount(root, { api, nav: () => {} });
  assert.equal(c.question.id, 'conditions');
  assert.ok(root.querySelector('.onb-consult'));
  consultPage.unmount();
  assert.equal(root.querySelector('.onb-consult'), null);
});

/* S12 (2026-11-22): a medicine named while joining is posted with no start day. Nobody was asked
 * when they started it, so no day goes with it, even when a date is at hand for another draft.
 * (ERRATA E41: its words go in the card's name and dose fields.) */
test('a kept medicine carries no date: not one that is at hand, and no start day in the source', () => {
  for (const day of [undefined, '', '2019-03-12', '2026-11-22']) {
    assert.deepEqual(draftBody('medicine', 'metformin 500 mg', day), { name: 'metformin', dose: '500 mg' });
  }
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  assert.equal(/start_day|startDay|start_date/.test(code), false);
});

/* ------------------------------------------------------------------ 8. J2 / J3 regressions
 * (independent review eee1476f5db0, findings J2 and J3) J2: the keep rows must be frozen
 * before anything goes on the wire, a save can not be claimed twice or left mid-flight,
 * and a failed row comes back editable showing the words that were really sent. J3: a
 * draft read that fails or comes back malformed is never an empty review, a late answer
 * from an old read is dropped, and a valid empty read still goes on. Synthetic words only. */

test('J2: the keep rows are frozen before the claim leaves; one claim, no way back, and what was sent is what the row shows', async () => {
  let releaseClaim = null;
  let doneCalls = 0;
  const t = setup({
    '/api/onboard/drafts': (body) => (body.claim ? new Promise((r) => { releaseClaim = r; }) : undefined),
  }, { onDone: () => { doneCalls++; } });
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.equal(rows.length, 5);
  const btn = t.el.doneBox.querySelector('.onb-finish');
  btn.click(); await flush();
  assert.ok(releaseClaim, 'the claim was asked for');
  // the claim is on the wire: every editable control in every row is frozen (tick, words, day)
  for (const r of rows) {
    assert.equal(isDisabled(r.querySelector('.onb-draft-tick')), true, 'the tick is frozen before the claim resolves');
    assert.equal(isDisabled(r.querySelector('.onb-draft-text')), true, 'the words are frozen before the claim resolves');
  }
  assert.equal(isDisabled(rows[4].querySelector('.onb-draft-day')), true, 'the day is frozen before the claim resolves');
  // pressing the button again while the save is on the wire claims nothing twice
  btn.click(); btn.click(); await flush();
  const claimCalls = () => t.api.calls.filter((c) => c.path === '/api/onboard/drafts' && c.body && c.body.claim);
  assert.equal(claimCalls().length, 1, 'one claim, never two');
  // and the way back from the review is shut while the save is on the wire
  const turnsBefore = t.api.turns().length;
  t.el.doneBox.querySelector('.onb-fix').click(); await flush();
  assert.equal(t.api.turns().length, turnsBefore, 'no back turn while a save is on the wire');
  assert.equal(t.c.done, true, 'the review is still the review');
  releaseClaim({ claimed: t.c.drafts.map((d) => d.id), already: [], stale: [], released: [] });
  await flush(20);
  // one save of each, through the card route, in the very words the row still shows
  assert.equal(doneCalls, 1);
  assert.deepEqual(t.api.db.meds, [{ name: 'metformin', dose: '500 mg' }, { name: 'aspirin' }]);
  assert.deepEqual(t.api.db.problems, [{ kind: 'problem', display: 'asthma' }, { kind: 'problem', display: 'a sore ankle' }]);
  assert.deepEqual(t.api.db.visits, [{ visit_date: '2019-03-12', reason: 'knee surgery' }]);
  assert.equal(rows[4].querySelector('.onb-draft-text').value, 'knee surgery', 'the row shows the words that were sent');
  assert.equal(rows[4].querySelector('.onb-draft-day').value, '2019-03-12', 'the row shows the day that was sent');
  assert.equal(rows[0].querySelector('.onb-draft-note').textContent, COPY.savedTo.medicine);
  t.c.destroy();
});

test('J2: rows stay frozen while a card save is on the wire; a failed row comes back editable and its claim is released', async () => {
  let failAsthma = true;
  let releaseVisit = null;
  let doneCalls = 0;
  const t = setup({
    '/api/visit/visits': () => new Promise((r) => { releaseVisit = r; }),
    '/api/records/items': (body) => { if (body.display === 'asthma' && failAsthma) throw new ApiError('bad_request', 400, 'no'); },
  }, { onDone: () => { doneCalls++; } });
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  const btn = t.el.doneBox.querySelector('.onb-finish');
  btn.click(); await flush(20);
  // the visit POST is on the wire: its row is frozen end to end while it waits
  assert.ok(releaseVisit, 'the visit is being saved');
  assert.equal(isDisabled(rows[4].querySelector('.onb-draft-tick')), true, 'the pending row is frozen while its card route is on the wire');
  assert.equal(isDisabled(rows[4].querySelector('.onb-draft-day')), true, 'the pending day can not be changed mid-save');
  btn.click(); await flush(); // pressing on again changes nothing
  releaseVisit({ visit: { id: 'v1', visit_date: '2019-03-12', reason: 'knee surgery' } });
  await flush(20);
  assert.equal(doneCalls, 0, 'the step does not go on while one row failed');
  assert.equal(t.el.doneBox.querySelector('.onb-finish-note').textContent, COPY.keepFailed);
  assert.equal(isDisabled(btn), false);
  assert.deepEqual(t.api.db.problems.map((p) => p.display), ['a sore ankle'], 'the failed entry was not saved');
  assert.equal(rows[2].querySelector('.onb-draft-note').textContent, COPY.keepError);
  // the failed row is editable again for a fix; the saved rows stay kept and locked
  assert.equal(isDisabled(rows[2].querySelector('.onb-draft-tick')), false, 'the failed tick is editable again');
  assert.equal(isDisabled(rows[2].querySelector('.onb-draft-text')), false, 'the failed words are editable again');
  assert.equal(isDisabled(rows[0].querySelector('.onb-draft-text')), true);
  assert.equal(rows[0].getAttribute('data-decision'), 'kept');
  // fix it and try again: the claim was released, so the entry is offered and saved once
  failAsthma = false;
  btn.click(); await flush(20);
  assert.equal(doneCalls, 1);
  assert.deepEqual(t.api.db.problems.map((p) => p.display).sort(), ['a sore ankle', 'asthma']);
  assert.equal(t.api.calls.filter((c) => c.path === '/api/visit/visits').length, 1, 'the saved visit is not posted again');
  const claims = t.api.calls.filter((c) => c.path === '/api/onboard/drafts' && c.body && c.body.claim);
  assert.equal(claims.length, 2, 'one claim per save attempt, not one per press');
  assert.equal(rows[2].getAttribute('data-decision'), 'kept');
  assert.equal(isDisabled(rows[2].querySelector('.onb-draft-text')), true);
  t.c.destroy();
});

test('J3: a draft read that fails is not an empty review: the way on stays shut, a retry is offered with the focus, and the retry brings the list back', async () => {
  let down = true;
  let doneCalls = 0;
  const t = setup({ '/api/onboard/progress': () => { if (down) throw new ApiError('network', 0, 'network error'); } }, { onDone: () => { doneCalls++; } });
  await t.c.start(); await walk(t);
  assert.equal(t.c.done, true);
  const btn = () => t.el.doneBox.querySelector('.onb-finish');
  const retry = () => t.el.doneBox.querySelector('.onb-retry-keeps');
  assert.equal(isDisabled(btn()), true, 'a failed read never opens the way on');
  assert.ok(retry(), 'the review offers a way to try again');
  assert.equal(retry().focused, true, 'the focus is put on trying again');
  assert.match(t.el.doneBox.querySelector('.onb-read-failed').textContent, /could not read/i);
  btn().click(); await flush(12);
  assert.equal(doneCalls, 0, 'a failed read can not finish the step');
  assert.deepEqual([t.api.db.meds.length, t.api.db.problems.length, t.api.db.visits.length], [0, 0, 0], 'nothing was saved behind the failed read');
  down = false;
  retry().click(); await flush(12);
  assert.equal(t.el.doneBox.querySelectorAll('.onb-draft').length, 5, 'the retry brought the pending list back');
  assert.equal(isDisabled(btn()), false);
  btn().click(); await flush(20);
  assert.equal(doneCalls, 1);
  assert.equal(t.api.db.meds.length, 2);
  t.c.destroy();
});

test('J3: a draft list that is not a list is treated as a failed read, never as an empty review', async () => {
  let good = false;
  let doneCalls = 0;
  const t = setup({ '/api/onboard/progress': () => (good ? undefined : { consult: { saved: true, done: true }, said: {} }) }, { onDone: () => { doneCalls++; } });
  await t.c.start(); await walk(t);
  const btn = () => t.el.doneBox.querySelector('.onb-finish');
  assert.equal(isDisabled(btn()), true, 'a malformed read never opens the way on');
  btn().click(); await flush(12);
  assert.equal(doneCalls, 0, 'a malformed read can not finish the step');
  good = true;
  t.el.doneBox.querySelector('.onb-retry-keeps').click(); await flush(12);
  assert.equal(t.el.doneBox.querySelectorAll('.onb-draft').length, 5, 'a good read after the bad one shows what there is to keep');
  assert.equal(isDisabled(btn()), false);
  btn().click(); await flush(20);
  assert.equal(doneCalls, 1);
  t.c.destroy();
});

test('J2: a failed advance unlocks unkept edits but cannot repeat a saved row', async () => {
  let rejectAdvance;
  const t = setup({}, { onDone: () => new Promise((_, reject) => { rejectAdvance = reject; }) });
  await t.c.start(); await walk(t);
  const rows = t.el.doneBox.querySelectorAll('.onb-draft');
  const left = rows[4].querySelector('.onb-draft-tick');
  left.checked = false;
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.ok(rejectAdvance);
  const before = t.api.turns().length;
  t.el.doneBox.querySelector('.onb-fix').click(); await flush();
  assert.equal(t.api.turns().length, before);
  rejectAdvance(new Error('synthetic interruption')); await flush();
  assert.equal(isDisabled(left), false);
  assert.equal(isDisabled(rows[0].querySelector('.onb-draft-tick')), true);
  t.c.destroy();
});

test('J3: invalid draft entries cannot silently collapse into a valid empty review', async () => {
  const t = setup({ '/api/onboard/progress': () => ({ drafts: [null] }) });
  await t.c.start(); await walk(t);
  assert.ok(t.el.doneBox.querySelector('.onb-retry-keeps'));
  assert.equal(isDisabled(t.el.doneBox.querySelector('.onb-finish')), true);
  t.c.destroy();
});

test('J3: a late answer from an old read can not repaint a newer review', async () => {
  const waiters = [];
  let doneCalls = 0;
  const t = setup({ '/api/onboard/progress': () => new Promise((r) => { waiters.push(r); }) }, { onDone: () => { doneCalls++; } });
  await t.c.start();
  for (let i = 0; i < N; i++) { t.el.skipBtn.click(); await flush(); }
  assert.equal(t.c.done, true);
  assert.equal(waiters.length, 1);
  t.el.doneBox.querySelector('.onb-fix').click(); await flush(); // go back over the last question
  assert.equal(t.c.done, false);
  await submit(t, '2027-03-12'); // answered again: a second read is on the wire
  assert.equal(t.c.done, true);
  assert.equal(waiters.length, 2, 'the newer review asked the server again');
  waiters[1]({ consult: { saved: true, done: true }, said: {}, drafts: [{ id: 'medicine-111111111111', kind: 'medicine', card: 'meds', text: 'fresh note', decision: null }] });
  await flush();
  let rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.deepEqual(rows.map((r) => r.querySelector('.onb-draft-text').value), ['fresh note']);
  assert.equal(isDisabled(t.el.doneBox.querySelector('.onb-finish')), false);
  waiters[0]({ consult: { saved: true, done: true }, said: {}, drafts: [{ id: 'problem-222222222222', kind: 'problem', card: 'records', text: 'stale note', decision: null }] });
  await flush();
  rows = t.el.doneBox.querySelectorAll('.onb-draft');
  assert.deepEqual(rows.map((r) => r.querySelector('.onb-draft-text').value), ['fresh note'], 'the late old answer was dropped, not painted over the review');
  t.el.doneBox.querySelector('.onb-finish').click(); await flush(20);
  assert.equal(doneCalls, 1, 'the review that was actually read is the one that goes on');
  t.c.destroy();
});
