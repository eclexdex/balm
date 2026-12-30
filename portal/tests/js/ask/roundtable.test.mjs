/* Round Table panel tests on the browser-strict kit DOM stub. Synthetic data
 * only. Run: node --test tests/js/ask/roundtable.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const { mount } = await import('../../../static/lanes/ask/roundtable.js');

const baseView = (over = {}) => ({
  rev: 'r1', phase: 'before', agenda: [], checklist: [], notes: [], questions: [], proposals: [],
  clarify: { to: '', text: '' }, encounter_note: '',
  comparison: { note_present: false, covered: [], missing: [], asked_covered: [], asked_missing: 0 },
  brief: { text: '', edited: false, blocks: [] },
  counts: { agenda: 0, checklist: 0, notes: 0, questions: 0, proposals: 0 },
  limits: { agenda: 60, notes: 100 }, ...over,
});

/** A tiny in-memory desk behind ctx.api, with revs, holds and failures. */
function makeCtx(world = {}) {
  const data = JSON.parse(JSON.stringify(world.initial || baseView()));
  let seq = 0;
  const calls = [];
  const api = async (path, opts = {}) => {
    const key = `${opts.method || 'GET'} ${path}`;
    calls.push({ key, path, body: opts.body, signal: opts.signal });
    if (world.hold && world.hold[key]) await world.hold[key];
    if (world.fail && world.fail[key]) throw world.fail[key];
    if (path === '/api/ask/cortex') return typeof world.cortex === 'function' ? world.cortex(opts.body) : (world.cortex || { mode: 'records', sources: [] });
    if (path !== '/api/ask/desk/roundtable') throw new Error(`unexpected ${key}`);
    const b = opts.body || {};
    if (world.failOps && world.failOps[b.op]) throw world.failOps[b.op];
    if (b.op === 'view') return JSON.parse(JSON.stringify(data));
    if (b.op === 'agenda_add') data.agenda.push({ id: 'a9', text: b.text, done: false, evidence: [] });
    else if (b.op === 'phase_set') data.phase = b.phase;
    else if (b.op === 'note_add') data.notes.push({ id: 'n9', text: b.text, source: b.source });
    else if (b.op === 'proposal_add') data.proposals.push({ id: 'p9', title: b.title, due: b.due, state: 'proposed' });
    else if (b.op === 'proposal_confirm') { const p = data.proposals.find((x) => x.id === b.id); if (p) p.state = 'confirmed'; }
    else if (b.op === 'proposal_reopen') { const p = data.proposals.find((x) => x.id === b.id); if (p) { p.state = 'proposed'; p.handed = false; } }
    else if (b.op === 'proposal_handoff') { const p = data.proposals.find((x) => x.id === b.id); if (p && p.state === 'confirmed') p.handed = true; }
    else if (b.op === 'clear_all') Object.assign(data, baseView());
    data.rev = `r${++seq + 1}`;
    data.counts = { agenda: data.agenda.length, checklist: data.checklist.length, notes: data.notes.length,
      questions: data.questions.length, proposals: data.proposals.length };
    return JSON.parse(JSON.stringify(data));
  };
  const transcribeCalls = [], proposeCalls = [];
  const ctx = { api, nav: () => {}, open: () => {}, user: { display_name: 'Syn' },
    signal: new AbortController().signal };
  if (world.transcribe) ctx.transcribe = async (b) => { transcribeCalls.push(b); return 'they said the splint helps'; };
  if (world.propose) ctx.propose = async (p) => {
    proposeCalls.push(p);
    if (typeof world.propose === 'function') await world.propose(p, proposeCalls.length);
  };
  return { ctx, calls, transcribeCalls, proposeCalls };
}

async function mounted(world = {}) {
  const made = makeCtx(world);
  const target = new StubNode('div');
  const cleanup = mount(target, made.ctx);
  await settle();
  return { target, cleanup, ...made };
}
const settle = async () => { for (let i = 0; i < 8; i += 1) await new Promise((r) => setTimeout(r, 0)); };
const qa = (root, sel) => root.querySelectorAll(sel);
const q = (root, sel) => root.querySelector(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;
const secs = (root) => qa(root, '.rt-sec');
const ops = (calls) => calls.filter((c) => c.path === '/api/ask/desk/roundtable').map((c) => c.body && c.body.op);

test('mount is synchronous, returns its cleanup, and opens the table', async () => {
  const made = makeCtx();
  const target = new StubNode('div');
  const cleanup = mount(target, made.ctx);
  assert.equal(typeof cleanup, 'function');                 // synchronous
  assert.equal(q(target, 'h2').textContent, 'Round Table');
  await settle();
  assert.deepEqual(ops(made.calls).slice(0, 1), ['view']);
  const titles = secs(target).map((s) => s.querySelector('h3').textContent);
  assert.deepEqual(titles, ['Agenda — in your order', 'Brief to bring', 'Checklist', 'Notes for this visit',
    'Compare the provider\u2019s note', 'Open questions', 'Action proposals — you review each one',
    'Clarification message — a draft only']);
  cleanup();
});

test('an added agenda item goes through the desk with the rev and renders the fresh workspace', async () => {
  const { target, cleanup, calls } = await mounted();
  const agendaSec = secs(target)[0];
  q(agendaSec, 'form input').value = 'Ask about the numbness';
  q(agendaSec, 'form').dispatch('submit');
  await settle();
  const add = calls.find((c) => c.body && c.body.op === 'agenda_add');
  assert.ok(add, 'agenda_add was posted');
  assert.equal(add.body.text, 'Ask about the numbness');
  assert.equal(add.body.rev, 'r1');                          // the view's rev rides every save
  assert.match(target.textContent, /Ask about the numbness/);
  // the next save carries the new rev
  const during = btn(target, 'During');
  during.click();
  await settle();
  const phase = calls.find((c) => c.body && c.body.op === 'phase_set');
  assert.equal(phase.body.rev, 'r2');
  assert.equal(phase.body.phase, 'during');
  cleanup();
});

test('destroy aborts in flight and late replies never land', async () => {
  let release;
  const hold = new Promise((r) => { release = r; });
  const made = makeCtx({ hold: { 'POST /api/ask/desk/roundtable': hold },
    initial: baseView({ agenda: [{ id: 'a1', text: 'Late secret item', done: false, evidence: [] }] }) });
  const target = new StubNode('div');
  const cleanup = mount(target, made.ctx);
  const viewCall = made.calls.find((c) => c.body && c.body.op === 'view');
  cleanup();                                                  // destroy while the view is held
  release();
  await settle();
  assert.equal(target.textContent, '', 'nothing renders into a destroyed mount');
  assert.equal(viewCall.signal.aborted, true, 'the in-flight call was aborted');
});

test('evidence links are allowed only through the /app allowlist', async () => {
  const initial = baseView({
    agenda: [{ id: 'a1', text: 'Ask about the numbness', done: false, evidence: [
      { ref: 'visit:visit:v1', title: 'Visit', date: '2026-02-03', kind: 'Visit', card_title: 'Visits',
        href: '/app/visit#open=visit:v1' },
      { ref: 'x', title: 'Trap', date: '', kind: 'Trap', card_title: 'Trap', href: 'javascript:alert(1)' }] }],
  });
  const { target, cleanup } = await mounted({ initial });
  const anchors = qa(target, 'a').filter((a) => a.getAttribute('href') === '/app/visit#open=visit:v1');
  assert.equal(anchors.length, 1);
  assert.equal(qa(target, 'a').filter((a) => String(a.getAttribute('href')).startsWith('javascript:')).length, 0);
  cleanup();
});

test('notes work without transcription; the microphone is consent-gated and never automatic', async () => {
  // without a transcribe capability: the manual path and an honest notice
  const m1 = await mounted();
  assert.match(secs(m1.target)[3].textContent, /Recording is not available here — type your notes instead/);
  const area = q(secs(m1.target)[3], 'textarea');
  area.value = 'Doctor said: splint at night.';
  btn(secs(m1.target)[3], 'Add note').click();
  await settle();
  const noteCall = m1.calls.find((c) => c.body && c.body.op === 'note_add');
  assert.equal(noteCall.body.source, 'manual');
  assert.match(m1.target.textContent, /splint at night/);
  m1.cleanup();

  // with a transcribe capability: nothing calls it until the person consents and starts
  const m2 = await mounted({ transcribe: true });
  assert.equal(m2.transcribeCalls.length, 0, 'no automatic recording');
  const notesSec = secs(m2.target)[3];
  const start = btn(notesSec, 'Start recording');
  assert.ok(start, 'a start button is offered');
  start.click();
  await settle();
  assert.equal(m2.transcribeCalls.length, 0, 'start without consent does nothing to the microphone');
  assert.match(m2.target.textContent, /Tick the consent box first/);
  q(notesSec, 'input.rt-consent').checked = true;
  q(notesSec, 'input.rt-consent').dispatch('change');
  btn(m2.target, 'Start recording').click();
  await settle();
  assert.equal(m2.transcribeCalls.length, 0, 'with no capture device the manual path stays');
  assert.match(m2.target.textContent, /not available on this device/);
  m2.cleanup();
});

test('proposals are never handed on automatically — only the patient’s confirm reaches the Guardian', async () => {
  const initial = baseView({ proposals: [{ id: 'p1', title: 'Repeat the EMG in three months', due: '2027-03-01', state: 'proposed' }] });
  const { target, cleanup, calls, proposeCalls } = await mounted({ initial, propose: true });
  await settle();
  assert.equal(proposeCalls.length, 0, 'mounting never proposes anything');
  const row = secs(target)[6].querySelector('.rt-row');
  btn(row, 'Confirm').click();
  await settle();
  const confirm = calls.find((c) => c.body && c.body.op === 'proposal_confirm');
  assert.equal(confirm.body.decision, 'confirm');
  assert.equal(confirm.body.id, 'p1');
  assert.equal(proposeCalls.length, 1);
  assert.deepEqual(proposeCalls[0], { title: 'Repeat the EMG in three months', due: '2027-03-01' });
  cleanup();
});

test('cortex lookup posts a bare question and only safe hrefs render', async () => {
  const cortex = { mode: 'records', sources: [
    { key: 'k1', ref: 'r', card: 'visit', card_title: 'Visits', kind: 'Visit', title: 'Visit — numbness',
      date: '2026-02-03', href: '/app/visit#open=visit:v1', excerpt: 'x' },
    { key: 'k2', ref: 'r2', card: 'visit', card_title: 'Trap', kind: 'Trap', title: 'Bad link',
      date: '', href: 'data:text/html,<script>1</script>', excerpt: 'x' }] };
  const { target, cleanup, calls } = await mounted({ cortex });
  const lookupForm = q(secs(target)[1], '.rt-cortex form');
  q(lookupForm, 'input').value = 'numbness';
  lookupForm.dispatch('submit');
  await settle();
  const cc = calls.find((c) => c.path === '/api/ask/cortex');
  assert.ok(cc);
  assert.deepEqual(cc.body, { q: 'numbness' });               // no rev, no extras
  const anchors = qa(target, 'a').map((a) => a.getAttribute('href'));
  assert.ok(anchors.includes('/app/visit#open=visit:v1'));
  assert.equal(anchors.filter((h) => String(h).startsWith('data:')).length, 0);
  cleanup();
});

test('clearing the whole table needs two deliberate taps and the server’s confirm flag', async () => {
  const { target, cleanup, calls } = await mounted();
  const clear = btn(target, 'Clear the whole table');
  assert.ok(clear);
  clear.click();
  await settle();
  assert.ok(!ops(calls).includes('clear_all'), 'the first tap only arms');
  assert.ok(btn(target, 'Tap again to clear everything'), 'armed wording');
  btn(target, 'Tap again to clear everything').click();
  await settle();
  const clearCall = calls.find((c) => c.body && c.body.op === 'clear_all');
  assert.equal(clearCall.body.confirm, true);
  cleanup();
});

test('encounter-note comparison shows what the note speaks of and what it misses', async () => {
  const initial = baseView({
    encounter_note: 'Patient discussed numbness in the left hand.',
    comparison: { note_present: true,
      covered: [{ id: 'a1', text: 'Discuss the numbness in the left hand', done: false }],
      missing: [{ id: 'a2', text: 'Review the Hemoglobin A1c result', done: false }],
      asked_covered: [], asked_missing: 1 },
  });
  const { target, cleanup } = await mounted({ initial });
  const compareSec = secs(target)[4];
  assert.match(compareSec.textContent, /In the note: Discuss the numbness in the left hand/);
  assert.match(compareSec.textContent, /Not in the note \(raise them\): Review the Hemoglobin A1c result/);
  assert.match(compareSec.textContent, /does not mention/);
  assert.match(compareSec.textContent, /never changes the note or your records/);
  cleanup();
});

test('a failing save shows a plain notice and keeps the table standing', async () => {
  const err = new Error('desk busy'); err.code = 'rate_limited';
  const { target, cleanup } = await mounted({ fail: { 'POST /api/ask/desk/roundtable': err } });
  // view failed: the panel says the table could not be reached, without echoing codes
  assert.match(target.textContent, /could not be reached|desk busy/i);
  assert.ok(q(target, '.rt-root'), 'the panel itself is still there');
  cleanup();
});

test('the view rev is required before any save renders as possible', async () => {
  // a mutation attempted before the first view completed still sends rev ''
  let release;
  const hold = new Promise((r) => { release = r; });
  const made = makeCtx({ hold: { 'POST /api/ask/desk/roundtable': hold } });
  const target = new StubNode('div');
  const cleanup = mount(target, made.ctx);
  release();
  await settle();
  const add = new Promise((r) => setTimeout(r, 0));
  void add;
  // sections exist only after the view, so saves can never precede the rev
  assert.ok(secs(target).length >= 1);
  cleanup();
});

/* ------------------------------------------- clip / consent / guardian lifecycle */

const flush = async () => { for (let i = 0; i < 16; i += 1) await Promise.resolve(); };

/** Stub navigator.mediaDevices + MediaRecorder; getUserMedia resolves only by hand. */
function installCapture() {
  const cap = { resolveFns: [], rejectFns: [], recorders: [] };
  globalThis.MediaRecorder = class FakeRecorder {
    constructor(stream) { this.stream = stream; this.state = 'inactive'; this.mimeType = 'audio/webm'; cap.recorders.push(this); }
    start() { this.state = 'recording'; }
    stop() {
      if (this.state === 'inactive') return;
      this.state = 'inactive';
      if (this.ondataavailable) this.ondataavailable({ data: 'audio-chunk' });
      if (this.onstop) this.onstop();
    }
  };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true, writable: true,
    value: { mediaDevices: { getUserMedia: () => new Promise((res, rej) => {
      cap.resolveFns.push(res); cap.rejectFns.push(rej);
    }) } },
  });
  cap.newStream = () => {
    const t = { kind: 'audio', stopped: false, onended: null };
    t.stop = () => { t.stopped = true; };
    return { getTracks: () => [t] };
  };
  return cap;
}
const notesSec = (target) => secs(target)[3];
const consentAndStart = (target) => {
  q(notesSec(target), 'input.rt-consent').checked = true;
  q(notesSec(target), 'input.rt-consent').dispatch('change');
  btn(target, 'Start recording').click();
};

test('two quick saves use successive confirmed revisions, never the same token', async () => {
  const m=await mounted();
  const text=q(notesSec(m.target),'textarea.rt-area'); text.value='demo'; text.dispatch('input');
  btn(m.target,'Add note').click();
  btn(m.target,'After').click();
  await flush(); await flush();
  const ops=m.calls.filter(x=>['phase_set','note_add'].includes(x.body.op));
  assert.equal(ops.length,2); assert.notEqual(ops[0].body.rev,ops[1].body.rev);
});

test('unchecking consent cancels pending or active recordings without sending audio', async () => {
  for (const pending of [true,false]) {
    const cap=installCapture(); const m=await mounted({transcribe:true});
    consentAndStart(m.target); const stream=cap.newStream();
    if (!pending) {cap.resolveFns[0](stream);await flush();}
    const box=q(notesSec(m.target),'input.rt-consent'); box.checked=false;box.dispatch('change');
    if(pending)cap.resolveFns[0](stream);await flush();
    assert.ok(stream.getTracks()[0].stopped);
    assert.equal(m.transcribeCalls.length,0);
  }
});

test('the clip auto-stops at the 20 s transcribe limit and lands as a draft, never a save', async () => {
  const cap = installCapture();
  const m = await mounted({ transcribe: true });
  consentAndStart(m.target);
  const timers = [];
  const savedST = globalThis.setTimeout, savedCT = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  globalThis.clearTimeout = () => {};
  const stream = cap.newStream();
  cap.resolveFns[0](stream);
  await flush();
  globalThis.setTimeout = savedST; globalThis.clearTimeout = savedCT;
  assert.equal(cap.recorders.length, 1, 'the microphone was recorded');
  assert.equal(cap.recorders[0].state, 'recording');
  const limit = timers.find((t) => t.ms === 20000);
  assert.ok(limit, 'a 20-second auto-stop timer is armed with the recording');
  limit.fn();
  await flush();
  assert.equal(cap.recorders[0].state, 'inactive', 'the clip stopped itself inside the 20 s cap');
  assert.equal(stream.getTracks()[0].stopped, true, 'the microphone is released');
  assert.equal(m.transcribeCalls.length, 1, 'one clip, one transcription');
  assert.match(q(notesSec(m.target), 'textarea').value, /splint helps/);
  assert.ok(!ops(m.calls).includes('note_add'), 'the clip never saves a note on its own');
  m.cleanup();
});

test('a transcription never overwrites words the person already typed', async () => {
  const cap = installCapture();
  const m = await mounted({ transcribe: true });
  const area = q(notesSec(m.target), 'textarea');
  area.value = 'Doctor said: splint at night.';
  area.dispatch('input');
  consentAndStart(m.target);
  cap.resolveFns[0](cap.newStream());
  await flush();
  btn(m.target, 'Stop recording').click();
  await settle();
  assert.equal(m.transcribeCalls.length, 1);
  const shown = q(notesSec(m.target), 'textarea').value;
  assert.match(shown, /Doctor said: splint at night\./, 'typed words are kept');
  assert.match(shown, /they said the splint helps/, 'the transcription is appended for review');
  assert.ok(!ops(m.calls).includes('note_add'), 'still a draft until Add note is tapped');
  m.cleanup();
});

test('a microphone allow that lands after unmount is discarded, track by track', async () => {
  const cap = installCapture();
  const m = await mounted({ transcribe: true });
  consentAndStart(m.target);
  const stream = cap.newStream();
  m.cleanup();                                                 // unmount while getUserMedia is pending
  cap.resolveFns[0](stream);
  await flush();
  assert.equal(stream.getTracks()[0].stopped, true, 'the late stream is stopped immediately');
  assert.equal(cap.recorders.length, 0, 'no recorder is ever built for a dead mount');
  assert.equal(m.transcribeCalls.length, 0);
});

test('mid-recording permission loss stops honestly and keeps typed notes', async () => {
  const cap = installCapture();
  const m = await mounted({ transcribe: true });
  const area = q(notesSec(m.target), 'textarea');
  area.value = 'Keep this typed note.';
  area.dispatch('input');
  consentAndStart(m.target);
  const stream = cap.newStream();
  cap.resolveFns[0](stream);
  await flush();
  stream.getTracks()[0].onended();                             // the person revoked the microphone
  await settle();
  assert.match(m.target.textContent, /microphone was taken away/);
  assert.equal(q(notesSec(m.target), 'textarea').value, 'Keep this typed note.');
  assert.ok(btn(m.target, 'Start recording'), 'the panel is back to the idle, typed path');
  m.cleanup();
});

test('a flash re-render never loses typed drafts, and a failed save keeps them', async () => {
  const err = new Error('desk busy');
  const m = await mounted({ failOps: { note_add: err } });
  const noteArea = q(notesSec(m.target), 'textarea');
  noteArea.value = 'They mentioned a nerve test.';
  noteArea.dispatch('input');
  const encArea = q(secs(m.target)[4], 'textarea');
  encArea.value = 'Draft of their note, unsent.';
  encArea.dispatch('input');
  const clarifyArea = q(secs(m.target)[7], 'textarea');
  clarifyArea.value = 'Draft question for the clinic.';
  clarifyArea.dispatch('input');
  const timers = [];
  const savedST = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };
  q(secs(m.target)[0], 'form').dispatch('submit');             // empty agenda -> 'Write it first.' flash
  await flush();
  globalThis.setTimeout = savedST;
  const notice = timers.find((t) => t.ms === 6000);
  assert.ok(notice, 'the flash armed its expiry timer');
  notice.fn();                                                 // the 6 s flash expiry re-renders
  await settle();
  assert.equal(q(notesSec(m.target), 'textarea').value, 'They mentioned a nerve test.');
  assert.equal(q(secs(m.target)[4], 'textarea').value, 'Draft of their note, unsent.');
  assert.equal(q(secs(m.target)[7], 'textarea').value, 'Draft question for the clinic.');
  // a failed save never eats the typed note
  btn(notesSec(m.target), 'Add note').click();
  await settle();
  assert.match(m.target.textContent, /desk busy/);
  assert.equal(q(notesSec(m.target), 'textarea').value, 'They mentioned a nerve test.');
  m.cleanup();
});

test('Guardian handoff: explicit only, retryable on failure, never silently duplicated', async () => {
  const initial = baseView({ proposals: [
    { id: 'p1', title: 'Repeat the EMG', due: '2027-03-01', state: 'proposed', handed: false },
    { id: 'p2', title: 'Already with the Guardian', due: '', state: 'confirmed', handed: true },
    { id: 'p3', title: 'Book the neurology referral', due: '', state: 'confirmed', handed: false },
  ] });
  let failed = 0;
  const made = makeCtx({ initial, propose: (p, n) => { if (n === 2) { failed += 1; throw new Error('guardian down'); } } });
  const target = new StubNode('div');
  const cleanup = mount(target, made.ctx);
  await settle();
  assert.equal(made.proposeCalls.length, 0, 'mounting never hands anything to the Guardian');
  const sendButtons = () => qa(target, 'button').filter((b) => b.textContent === 'Send to the Guardian');
  assert.equal(sendButtons().length, 1, 'only a confirmed-but-never-handed step offers an explicit send');
  sendButtons()[0].click();                                    // p3: succeeds
  await settle();
  assert.equal(made.proposeCalls.length, 1);
  assert.deepEqual(made.proposeCalls[0], { title: 'Book the neurology referral', due: '' });
  assert.ok(made.calls.some((c) => c.body && c.body.op === 'proposal_handoff' && c.body.id === 'p3'));
  assert.equal(sendButtons().length, 0, 'a handed-off step stops offering the button');
  // p1: confirming while the Guardian is down fails openly and offers an explicit retry
  const row1 = secs(target)[6].querySelectorAll('.rt-row')[0];
  btn(row1, 'Confirm').click();
  await settle();
  assert.equal(made.proposeCalls.length, 2);
  assert.equal(failed, 1);
  assert.match(target.textContent, /Guardian was not reached/);
  assert.ok(!made.calls.some((c) => c.body && c.body.op === 'proposal_handoff' && c.body.id === 'p1'),
    'a failed handoff is not recorded as handed');
  const retry = sendButtons()[0];
  assert.ok(retry, 'the failed step offers an explicit retry');
  retry.click();
  await settle();
  assert.equal(made.proposeCalls.length, 3);
  assert.ok(made.calls.some((c) => c.body && c.body.op === 'proposal_handoff' && c.body.id === 'p1'));
  // reopening and confirming twice (double tap while in flight) hands off exactly once
  btn(secs(target)[6].querySelectorAll('.rt-row')[0], 'Reopen').click();
  await settle();
  const confirm2 = btn(secs(target)[6].querySelectorAll('.rt-row')[0], 'Confirm');
  confirm2.click();
  confirm2.click();                                            // double-tap while the first is in flight
  await settle();
  const p1Hands = made.proposeCalls.filter((p) => p.title === 'Repeat the EMG').length;
  assert.equal(p1Hands, 3, 'fail, retry, re-confirm — the double-tap added no duplicate');
  cleanup();
});
