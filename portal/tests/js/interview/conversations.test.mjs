/* BALM Conversations panel tests (synthetic only — no real people, codes, portals, creds or audio).
 * Run from the BALM app root: node --test tests/js/interview/conversations.test.mjs
 * Wire shapes are asserted as SUBMITTED, never assumed from canned replies.
 * Browser-strict kit DOM stub (F-LOOK-1 lesson), same as the Interview page tests. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const { mountConversations, makeHearApi } = await import('../../../static/lanes/interview/conversations.js');

const HEX64 = 'a'.repeat(63) + 'f';
const HEX64B = 'b'.repeat(64);
const CALL = 'c'.repeat(64);
const STARTER = 'd'.repeat(64);
const PORTAL = 'https://commons.example.test';
const T0 = Math.floor(Date.parse('2026-12-20T14:00:00Z') / 1000);

function slotRow(over = {}) {
  return {
    slot: HEX64, mode: 'checkin', rev: 1, series: null,
    start: T0, end: T0 + 900, zone: 'America/New_York', open: true, ...over,
  };
}
function statusOk(over = {}) {
  return { enabled: true, linked: true, portal: PORTAL, slots: [slotRow()], ...over };
}
function talkView(over = {}) {
  return {
    call: CALL, phase: 'talk', q: 'goal', prompt: 'How are you feeling since we last spoke?',
    rev: 0, deadline: T0 + 3600, mode: 'checkin', prior: null, ...over,
  };
}

/* api stub: records every call; scripted replies per op. What the panel SENDS is what tests assert. */
function makeFx({ status = statusOk(), replies = {}, failStatus = null, rawStatus, env = null } = {}) {
  const scripted = Object.assign({
    pair_start: { starter: STARTER },
    voice: { enabled: true },
    speak: { outcome: 'ok', audio_b64: 'AAEC', mime: 'audio/wav' },
  }, replies);
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts: opts || {} });
    if (path === '/api/interview/conversations') {
      if (failStatus) throw failStatus;
      if (rawStatus !== undefined) return rawStatus;
      return JSON.parse(JSON.stringify(status));
    }
    if (path === '/api/interview/step') {
      const op = opts.body && opts.body.op;
      const r = scripted[op];
      if (r instanceof Error) throw r;
      if (typeof r === 'function') return r(opts.body);
      if (r === undefined) throw new Error('unexpected op ' + op);
      return JSON.parse(JSON.stringify(r));
    }
    throw new Error('unexpected path ' + path);
  };
  const ctx = { api, nav: () => {}, user: { role: 'member', display_name: 'Syn Tester' } };
  if (env) ctx.env = env;
  return { ctx, calls };
}

async function mounted(opts) {
  const fx = makeFx(opts);
  const target = new StubNode('section');
  const cleanup = await mountConversations(target, fx.ctx);
  return { target, cleanup, ...fx };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const stepPosts = (calls) => calls.filter((c) => c.path === '/api/interview/step').map((c) => c.opts.body);

/* ------------------------------------------------------------------ */
test('GET conversations on the page.js lane; disabled says so plainly and offers nothing', async () => {
  const { target, calls } = await mounted({ status: { enabled: false, linked: false, portal: '', slots: [] } });
  assert.equal(calls[0].path, '/api/interview/conversations');
  assert.equal(calls[0].opts.method, undefined);
  assert.match(target.textContent, /not turned on/i);
  assert.equal(q(target, '.ivc-pair-start'), null);
  assert.equal(q(target, '.ivc-join'), null);
  assert.equal(stepPosts(calls).length, 0);
});

test('status load failure shows a degraded banner and a retry, never a silent blank', async () => {
  const err = Object.assign(new Error('upstream'), { code: 'internal', status: 500 });
  const { target } = await mounted({ failStatus: err });
  const banner = q(target, '.ivc-degraded');
  assert.ok(banner);
  assert.match(banner.textContent, /could not be loaded/i);
  assert.ok(q(target, '.ivc-retry'));
});

test('unlinked: pairing guide, starter is text-only after pair_start, 64-hex shown', async () => {
  const { target, calls } = await mounted({ status: { enabled: true, linked: false, portal: PORTAL, slots: [] } });
  assert.match(target.textContent, /not linked/i);
  assert.equal(q(target, '.ivc-starter'), null, 'no starter before asking for one');
  q(target, '.ivc-pair-start').dispatch('click', {});
  await tick();
  const post = stepPosts(calls).find((b) => b.op === 'pair_start');
  assert.deepEqual(post, { op: 'pair_start' });
  const box = q(target, '.ivc-starter');
  assert.ok(box);
  assert.equal(box.textContent, STARTER);
  assert.match(target.textContent, /scheduling service/i);
  assert.match(target.textContent, /never.*link|never.*url/i);
});

test('pair finish: code + password + confirm; password cleared immediately and never shown', async () => {
  const { target, calls } = await mounted({
    status: { enabled: true, linked: false, portal: PORTAL, slots: [] },
    replies: { pair_finish: { linked: true } },
  });
  q(target, '.ivc-pair-start').dispatch('click', {});
  await tick();
  q(target, '.ivc-code').value = HEX64B;
  q(target, '.ivc-pw').value = 'synthetic-current-password';
  q(target, '.ivc-pair-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(calls).some((b) => b.op === 'pair_finish'), false, 'no pairing without the confirm tick');
  q(target, '.ivc-pw').value = 'synthetic-current-password';
  q(target, '.ivc-confirm').checked = true;
  q(target, '.ivc-pair-form').dispatch('submit', { preventDefault() {} });
  assert.equal(q(target, '.ivc-pw').value, '', 'password input cleared synchronously, mid-flight');
  await tick();
  const fin = stepPosts(calls).find((b) => b.op === 'pair_finish');
  assert.deepEqual(fin, { op: 'pair_finish', code: HEX64B, password: 'synthetic-current-password', confirm: true });
  assert.doesNotMatch(target.textContent, /synthetic-current-password/, 'the password is never drawn');
  assert.doesNotMatch(target.textContent, new RegExp(HEX64B), 'the return code is not left on the page');
  assert.match(target.textContent, /linked/i, 'says linked after pairing');
});

test('a wrong code is refused: the panel says so and keeps the code typed', async () => {
  const err = Object.assign(new Error('That return code is not yours or has expired.'),
    { code: 'bad_request', status: 400 });
  const { target } = await mounted({
    status: { enabled: true, linked: false, portal: PORTAL, slots: [] },
    replies: { pair_finish: err },
  });
  q(target, '.ivc-pair-start').dispatch('click', {});
  await tick();
  q(target, '.ivc-code').value = HEX64B;
  q(target, '.ivc-pw').value = 'pw';
  q(target, '.ivc-confirm').checked = true;
  q(target, '.ivc-pair-form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  assert.match(target.textContent, /not yours or has expired/i);
  assert.equal(q(target, '.ivc-code').value, HEX64B, 'what was typed is kept for a fix');
  assert.equal(q(target, '.ivc-pw').value, '', 'the password stays cleared');
});

test('Commons calendar link: portal + /my/calendar, noopener noreferrer, no query, https only', async () => {
  const { target } = await mounted({});
  const link = q(target, '.ivc-calendar');
  assert.ok(link);
  assert.equal(link.getAttribute('href'), PORTAL + '/my/calendar');
  assert.equal(link.getAttribute('rel'), 'noopener noreferrer');
  assert.doesNotMatch(link.getAttribute('href'), /\?|#/);
});

test('a portal that is not a bare https origin gets no calendar link', async () => {
  const { target } = await mounted({ status: statusOk({ portal: 'https://evil.example.test/x?token=1' }) });
  assert.equal(q(target, '.ivc-calendar'), null);
});

test('linked home: slot rows show mode, time and zone — never the raw slot hex', async () => {
  const { target } = await mounted({});
  const rows = qa(target, '.ivc-slot');
  assert.equal(rows.length, 1);
  assert.match(rows[0].textContent, /Check-in/);
  assert.match(rows[0].textContent, /America\/New_York/);
  assert.doesNotMatch(target.textContent, new RegExp(HEX64), 'opaque ids stay off the page');
  assert.ok(q(target, '.ivc-unlink'));
  assert.ok(q(target, '.ivc-receipt'), 'each slot offers its saved outcome');
});

test('receipt: op receipt posts the slot id only, never a binding or call, and reads back saved lines', async () => {
  const { target, calls } = await mounted({
    replies: { receipt: { entries: [{ label: 'Medication', value: 'Magnesium (self-report)' }] } },
  });
  q(target, '.ivc-receipt').dispatch('click', {});
  await tick();
  assert.deepEqual(stepPosts(calls).find((b) => b.op === 'receipt'), { op: 'receipt', slot: HEX64 });
  assert.match(target.textContent, /Magnesium \(self-report\)/);
  assert.match(target.textContent, /what BALM kept/i);
});

test('unlink goes through a dialog and posts unlink confirm', async () => {
  const { target, calls } = await mounted({ replies: { unlink: { linked: false } } });
  q(target, '.ivc-unlink').dispatch('click', {});
  await tick();
  const dlg = qa(document.body, '.dialog').pop();
  assert.ok(dlg, 'confirm dialog opened');
  assert.match(dlg.textContent, /unlink/i);
  qa(dlg, 'button').find((b) => b.getAttribute('value') === 'cancel').dispatch('click', {});
  await tick();
  assert.equal(stepPosts(calls).some((b) => b.op === 'unlink'), false);
  q(target, '.ivc-unlink').dispatch('click', {});
  await tick();
  const dlg2 = qa(document.body, '.dialog').pop();
  qa(dlg2, 'button').find((b) => b.getAttribute('value') === 'confirm').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(calls).find((b) => b.op === 'unlink'), { op: 'unlink', confirm: true });
  assert.match(target.textContent, /not linked/i);
});

/* ------------------------------------------------------------- join + talk */
async function joined(over = {}) {
  const replies = Object.assign({ join: talkView(over.view || {}) }, over.replies || {});
  const fx = await mounted({ status: over.status || statusOk({ slots: [] }), replies, env: over.env });
  const { target } = fx;
  q(target, '.ivc-join-code').value = HEX64B;
  q(target, '.ivc-join').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'join'), false, 'no join without consent');
  q(target, '.ivc-agree').checked = true;
  q(target, '.ivc-join').dispatch('submit', { preventDefault() {} });
  await tick(60);
  return fx;
}

test('join: consent gates it; a non-64-hex code is stopped locally; wire is exact', async () => {
  const fx = await mounted({ status: statusOk({ slots: [] }), replies: { join: talkView() } });
  q(fx.target, '.ivc-join-code').value = 'abc';
  q(fx.target, '.ivc-agree').checked = true;
  q(fx.target, '.ivc-join').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'join'), false, 'malformed code never reaches the server');
  assert.match(fx.target.textContent, /does not look like/i);
  const ok = await joined({});
  assert.deepEqual(stepPosts(ok.calls).find((b) => b.op === 'join'), { op: 'join', code: HEX64B, agree: true });
  assert.match(ok.target.textContent, /How are you feeling/);
});

test('the join and call codes never appear in any href or text on the page', async () => {
  const fx = await joined({});
  assert.doesNotMatch(fx.target.textContent, new RegExp(CALL), 'call id not rendered');
  assert.doesNotMatch(fx.target.textContent, new RegExp(HEX64B), 'join code not left rendered');
  for (const a of qa(fx.target, 'a')) {
    assert.doesNotMatch(a.getAttribute('href') || '', new RegExp(`${CALL}|${HEX64B}|code=`));
  }
});

test('talk phase: typing is the default; turn wire is exactly {op,call,rev,words}; blank never sent', async () => {
  const fx = await joined({ replies: { turn: talkView({ prompt: 'Anything else we should note?', rev: 1 }) } });
  const box = q(fx.target, '.ivc-answer');
  assert.ok(box, 'a typing box is there without any voice step');
  box.value = '   ';
  box.closest('form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'turn'), false, 'blank is not sent');
  box.value = 'Steady, sleeping better.';
  box.closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'turn'),
    { op: 'turn', call: CALL, rev: 0, words: 'Steady, sleeping better.' });
  assert.match(fx.target.textContent, /Anything else we should note\?/);
});

test('the prompt shows only the server-approved prior line, and none when there is none', async () => {
  const withPrior = await joined({ view: { prior: 'You kept the magnesium goal.' } });
  assert.match(withPrior.target.textContent, /Last time: You kept the magnesium goal\./);
  const noPrior = await joined({});
  assert.doesNotMatch(noPrior.target.textContent, /Last time:/, 'no prior invented client-side');
});

/* ------------------------------------------------------------------ voice */
/* CSP media: speech playback rides AudioContext only — never data: or blob: URLs. */
function installAudio(hold = false) {
  const made = { started: 0, stopped: 0, closed: 0, decoded: 0, resumed: 0 };
  class FakeCtx {
    constructor() { this.state = 'suspended'; this.destination = {}; }
    async resume() { this.state = 'running'; made.resumed += 1; }
    decodeAudioData(buf, ok) {
      assert.ok(buf instanceof ArrayBuffer, 'decodeAudioData gets an ArrayBuffer');
      made.decoded += 1; ok({ duration: 1 });
    }
    createBufferSource() {
      const s = {
        buffer: null, onended: null,
        connect() {}, stop() { made.stopped += 1; },
        start() { made.started += 1; if (!hold) setTimeout(() => { if (s.onended) s.onended(); }, 0); },
      };
      return s;
    }
    async close() { this.state = 'closed'; made.closed += 1; }
  }
  globalThis.AudioContext = FakeCtx;
  return made;
}

test('voice per turn: gate, then speak, gesture playback, mic mounted — never auto-played', async () => {
  const made = installAudio();
  try {
    const fx = await joined({ env: micHarness().env });
    assert.equal(stepPosts(fx.calls).some((b) => b.op === 'speak'), false, 'nothing spoken before the person asks');
    assert.equal(stepPosts(fx.calls).some((b) => b.op === 'voice'), false);
    q(fx.target, '.ivc-voice').dispatch('click', {});
    await tick(60);
    const voices = stepPosts(fx.calls).filter((b) => b.op === 'voice');
    assert.deepEqual(voices[0], { op: 'voice', call: CALL, allow: true, rev: 0 });
    assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'speak'), { op: 'speak', call: CALL, rev: 0 });
    assert.equal(made.resumed, 1, 'AudioContext resumed under the person gesture');
    assert.equal(made.decoded, 1, 'prompt decoded from bytes, not a media URL');
    assert.equal(made.started, 1, 'the question was read aloud once');
    assert.ok(q(fx.target, '.ivc-mic .onb-mic'), 'native mic control mounted under the answer box');
    assert.ok(q(fx.target, '.ivc-interrupt'));
  } finally { delete globalThis.AudioContext; }
});

test('gate says no: {enabled:false} stops the chain — no speak, no mic', async () => {
  const fx = await joined({ replies: { voice: { enabled: false } } });
  q(fx.target, '.ivc-voice').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'voice'), { op: 'voice', call: CALL, allow: true, rev: 0 });
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'speak'), false, 'no speech attempt once the gate says no');
  assert.equal(q(fx.target, '.ivc-mic .onb-mic'), null);
  assert.match(fx.target.textContent, /still type/i);
});

test('a failed speak turns the gate back off and offers no mic', async () => {
  const fx = await joined({ replies: { speak: { outcome: 'unavailable', mime: null } } });
  q(fx.target, '.ivc-voice').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).filter((b) => b.op === 'voice')[1],
    { op: 'voice', call: CALL, allow: false, rev: 0 });
  assert.equal(q(fx.target, '.ivc-mic .onb-mic'), null);
  assert.match(fx.target.textContent, /type instead/i);
});

/* the microphone itself, driven through the createMic seam with a synthetic env */
function micHarness() {
  const track = { stopped: 0, stop() { track.stopped += 1; } };
  let openGum;
  class FakeAC {
    constructor() { this.state = 'running'; this.sampleRate = 16000; this.destination = {}; }
    async resume() {}
    createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
    createGain() { return { gain: { value: 0 }, connect() {}, disconnect() {} }; }
    createScriptProcessor() {
      return { addEventListener() {}, removeEventListener() {}, connect() {}, disconnect() {}, port: null };
    }
    async close() {}
  }
  const env = {
    navigator: { mediaDevices: { getUserMedia: () => new Promise((res) => { openGum = () => res({ getTracks: () => [track] }); }) } },
    AudioContext: FakeAC,
  };
  return {
    env,
    track,
    async open() {
      for (let i = 0; i < 50 && !openGum; i += 1) await new Promise((r) => setTimeout(r, 2));
      if (openGum) openGum();
    },
  };
}

async function voiceOn(fx) {
  q(fx.target, '.ivc-voice').dispatch('click', {});
  await tick(60);
  const mic = q(fx.target, '.ivc-mic').__ivcMic;
  assert.ok(mic, 'the mic controller is reachable on its slot');
  return mic;
}

test('SOCII: the protected processor is disclosed before opt-in and at capture', async () => {
  const fxh = micHarness();
  const fx = await joined({env:fxh.env,view:{speech_scope:'socii-v1'}});
  const disclosure = q(fx.target,'.ivc-voice-privacy');
  assert.ok(disclosure);
  assert.match(disclosure.textContent,/SOCII/);
  assert.match(disclosure.textContent,/the voice host/);
  assert.match(disclosure.textContent,/type/i);
  assert.equal(stepPosts(fx.calls).filter(b=>b.op==='voice').length,0);
  assert.equal(q(fx.target,'.onb-mic-btn'),null);
  await voiceOn(fx);
  const allow=stepPosts(fx.calls).find(b=>b.op==='voice');
  assert.equal(allow.speech_scope,'socii-v1');
  assert.match(q(fx.target,'.onb-mic-privacy').textContent,/the voice host/);
  assert.doesNotMatch(fx.target.textContent,/goes no place else|nothing is sent by itself/i);
  assert.equal(q(fx.target,'.onb-mic-keep-box'),null);
  assert.equal(stepPosts(fx.calls).filter(b=>b.op==='hear').length,0);
  fx.cleanup();
});

test('SOCII: unknown speech scope offers typing only',async()=>{
  const fx=await joined({view:{speech_scope:'unrecognized'}});
  assert.ok(q(fx.target,'.ivc-answer'));
  assert.equal(q(fx.target,'.ivc-voice'),null);
  assert.equal(q(fx.target,'.onb-mic-btn'),null);
  fx.cleanup();
});

async function startRecording(fxh, mic) {
  mic.elements.btn.dispatch('click', {});
  await fxh.open();
  await tick(30);
}

test('heard words: hear wire is {op,call,rev,audio_b64,sample_rate}; text lands for review, NEVER auto-sent', async () => {
  const fxh = micHarness();
  const fx = await joined({
    env: fxh.env,
    replies: { hear: { outcome: 'ok', text: 'I feel steadier today.', kept: false } },
  });
  const mic = await voiceOn(fx);
  await startRecording(fxh, mic);
  assert.equal(mic.state, 'recording');
  mic.feed(new Float32Array(4000).fill(0.2)); // 250 ms of loud audio at 16 kHz
  mic.stop();
  await tick(60);
  const hear = stepPosts(fx.calls).find((b) => b.op === 'hear');
  assert.equal(hear.op, 'hear');
  assert.equal(hear.call, CALL, 'the call id rides every request except the five named');
  assert.equal(hear.rev, 0);
  assert.equal(hear.sample_rate, 16000);
  assert.equal(typeof hear.audio_b64, 'string');
  assert.match(hear.audio_b64, /^[A-Za-z0-9+/=]+$/, 'base64 WAV bytes');
  assert.equal(hear.retain_audio, undefined, 'retention is not allowed, so never asked for');
  assert.equal(q(fx.target, '.ivc-answer').value, 'I feel steadier today.', 'words land in the review box');
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'turn'), false, 'the recipient answer is NEVER auto-submitted');
});

test('a spoken emergency notice replaces the form, not an unclear clip message', async () => {
  const h = micHarness();
  const fx = await joined({env:h.env,replies:{hear:{phase:'closed',notice:{level:'now',headline:'Stop and get help now',lines:['Urgent notice from the server.']}}}});
  const mic = await voiceOn(fx);
  await startRecording(h, mic);
  mic.feed(new Float32Array(4800).fill(0.2));
  await mic.stop();
  assert.match(q(fx.target,'.ivc-notice')?.textContent || '', /Urgent notice from the server/);
  assert.equal(q(fx.target,'.ivc-send'),null);
  assert.equal(q(fx.target,'.ivc-mic'),null);
  assert.equal(h.track.stopped,1);
  assert.equal(stepPosts(fx.calls).some(b=>b.op==='turn'),false);
  fx.cleanup();
});

test('interrupt is available during actual prompt playback and frees typing', async () => {
  const made = installAudio(true);
  const fx = await joined({env:micHarness().env});
  try {
    q(fx.target,'.ivc-voice').dispatch('click',{});
    await tick(60);
    assert.equal(made.started,1);
    const stop = q(fx.target,'.ivc-interrupt');
    assert.equal(stop.hasAttribute('hidden'),false);
    stop.dispatch('click',{});
    await tick();
    assert.equal(made.stopped,1);
    assert.equal(made.closed,1);
    assert.equal(q(fx.target,'.ivc-mic .onb-mic'),null);
    assert.equal(stepPosts(fx.calls).filter(b=>b.op==='voice').at(-1).allow,false);
    const box=q(fx.target,'.ivc-answer');box.value='Typed instead';
    box.closest('form').dispatch('submit',{preventDefault(){}});
    await tick();
    assert.equal(stepPosts(fx.calls).at(-1).op,'turn');
  } finally { fx.cleanup(); delete globalThis.AudioContext; }
});

test('interrupt while recording: gate posts allow:false and the mic track is stopped', async () => {
  const fxh = micHarness();
  const fx = await joined({ env: fxh.env, replies: { hear: { outcome: 'ok', text: 'x' } } });
  const mic = await voiceOn(fx);
  await startRecording(fxh, mic);
  q(fx.target, '.ivc-interrupt').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).filter((b) => b.op === 'voice')[1],
    { op: 'voice', call: CALL, allow: false, rev: 0 });
  assert.equal(fxh.track.stopped, 1, 'the microphone is released on interrupt');
  assert.match(fx.target.textContent, /voice off/i);
});

test('teardown stops a late microphone: a track allowed after cleanup is still stopped', async () => {
  const fxh = micHarness();
  const fx = await joined({ env: fxh.env, replies: { hear: { outcome: 'ok', text: 'x' } } });
  const mic = await voiceOn(fx);
  mic.elements.btn.dispatch('click', {}); // getUserMedia still pending
  fx.cleanup();
  await fxh.open(); // the allow lands AFTER teardown
  await tick(60);
  assert.equal(fxh.track.stopped, 1, 'a late-allowed mic is stopped even after cleanup');
});

/* ------------------------------------------------------------------ review */
const ITEMS = [
  { id: '3:a', kind: 'medicine', source: 'I started taking magnesium', value: 'magnesium' },
  { id: '4:b', kind: 'goal', source: 'I want to sleep through the night', value: 'sleep through the night' },
];

async function reviewing(over = {}) {
  return joined({
    view: { phase: 'review', prompt: 'Here is what I understood.', items: ITEMS },
    status: over.status,
    replies: Object.assign({
      preview: { ticket: 'tk-1', before: { tone: 'plain', cards: ['records'] },
        after: { tone: 'clinical', cards: ['records'] }, keep: [{ kind: 'medicine', value: 'Magnesium glycinate' }] },
      apply: { phase: 'applied', note: 'kept', settings_changed: true },
      readback: { report: [{ kind: 'medicine', value: 'Magnesium glycinate' }], cards: ['records', 'meds'], tone: 'clinical' },
      undo: { phase: 'undone' },
    }, over.replies || {}),
  });
}

test('review: decisions with NO preselection; preview wire exact; untouched items are not sent', async () => {
  const fx = await reviewing();
  const sels = qa(fx.target, '.ivc-decision');
  assert.equal(sels.length, 2);
  assert.ok(sels.every((s) => !s.value), 'nothing is preselected');
  assert.deepEqual(qa(sels[0], 'option').map((o) => o.getAttribute('value')), ['', 'defer', 'keep', 'edit', 'reject']);
  sels[0].value = 'edit';
  sels[0].dispatch('change', {});
  const fix = qa(fx.target, '.ivc-fix')[0];
  assert.equal(fix.disabled, false, 'the correction field opens for Correct');
  fix.value = 'Magnesium glycinate';
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'preview'),
    { op: 'preview', call: CALL, choices: { '3:a': ['edit', 'Magnesium glycinate'] } });
  assert.match(fx.target.textContent, /Only these changes will be saved/);
  assert.match(fx.target.textContent, /Magnesium glycinate/);
  assert.match(fx.target.textContent, /tone: plain → clinical/, 'the settings delta is shown');
  assert.doesNotMatch(fx.target.textContent, /cards: records → records/, 'unchanged settings are not shown');
});

test('review: apply needs a ticket and a tick; wires for apply, readback, undo are exact', async () => {
  const fx = await reviewing();
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'apply'), false, 'no save before the confirm tick');
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'apply'), false, 'no save before a preview produced a ticket');
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  assert.equal(q(fx.target, '.ivc-confirm').checked,false,'a tick before preview cannot authorize a later change');
  q(fx.target, '.ivc-confirm').checked=true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'apply'),
    { op: 'apply', call: CALL, ticket: 'tk-1', confirm: true },
    'apply carries the ticket, never the choices');
  assert.equal(stepPosts(fx.calls).find((b) => b.op === 'apply').choices, undefined);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'readback'), { op: 'readback', call: CALL });
  assert.match(fx.target.textContent, /What BALM kept/i);
  assert.equal(q(fx.target,'.ivc-readback').focused,true);
  assert.match(fx.target.textContent, /Magnesium glycinate/);
  assert.match(fx.target.textContent, /Cards: records → meds · Language: clinical/);
  q(fx.target, '.ivc-undo').dispatch('click', {});
  await tick(120);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'undo'), { op: 'undo', call: CALL, confirm: true });
  assert.match(fx.target.textContent, /Settings restored/i);
});

test('review: a changed choice cannot be approved with a late preview',async()=>{
  let resolve;
  const fx=await reviewing({replies:{preview:()=>new Promise(r=>{resolve=r;})}});
  const choice=q(fx.target,'.ivc-decision');
  choice.value='keep';choice.dispatch('change',{});
  q(fx.target,'.ivc-preview').dispatch('click',{});
  await tick();
  choice.value='reject';choice.dispatch('change',{});
  resolve({ticket:'late',keep:[{kind:'goal',value:'late-choice-canary-419'}]});
  await tick();
  assert.equal(q(fx.target,'.ivc-applyrow').hasAttribute('hidden'),true);
  assert.doesNotMatch(fx.target.textContent,/late-choice-canary-419/);
  assert.equal(q(fx.target,'.ivc-diff').textContent,'');
  assert.ok(stepPosts(fx.calls).some(b=>b.op==='unpreview' && b.ticket==='late'));
  fx.cleanup();
});

test('review: editing after a preview invalidates the ticket (unpreview) and blocks saving', async () => {
  const fx = await reviewing();
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  sels[1].value = 'defer';
  sels[1].dispatch('change', {}); // an edit after previewing
  await tick();
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'unpreview'),
    { op: 'unpreview', call: CALL, ticket: 'tk-1' });
  assert.equal(q(fx.target,'.ivc-confirm').checked,false);
  q(fx.target,'.ivc-confirm').checked=true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'apply'), false,
    'the stale ticket is refused; a fresh preview is required');
  assert.match(fx.target.textContent, /preview the changes first/i);
});

/* ------------------------------------------------------------------ notice */
test('an emergency notice ends the call before any continuation and is never skipped', async () => {
  const fx = await joined({
    replies: { turn: { phase: 'closed', notice: { headline: 'Please get help now', lines: ['Call your local emergency number.'] } } },
  });
  q(fx.target, '.ivc-answer').value = 'I feel very unwell.';
  q(fx.target, '.ivc-answer').closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  const note = q(fx.target, '.ivc-notice');
  assert.ok(note, 'the notice screen replaces the conversation');
  assert.match(note.textContent, /Please get help now/);
  assert.match(note.textContent, /Call your local emergency number\./);
  assert.equal(q(fx.target, '.ivc-send'), null, 'no continuation controls offered past the notice');
});

/* ------------------------------------------------------------ plain paths */
test('waiting phase reads gracefully and keeps the stop path', async () => {
  const fx = await joined({ view: { phase: 'waiting', prompt: 'Hold on a moment — checking your last answers.' } });
  assert.match(fx.target.textContent, /Hold on a moment/);
  assert.match(fx.target.textContent, /stop at any time/i);
  assert.equal(q(fx.target, '.ivc-send'), null, 'no send box while waiting');
});

test('stop leaves the call in plain language and posts stop once', async () => {
  const fx = await joined({ replies: { stop: { ok: true } } });
  q(fx.target, '.ivc-answer').value = 'Something half said.';
  q(fx.target, '.ivc-stop').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'stop'), { op: 'stop', call: CALL });
  assert.doesNotMatch(fx.target.textContent, /Something half said\./, 'unapproved words are dropped from the page');
  assert.match(fx.target.textContent, /left/i);
});

test('expiry: a past appointment window is said plainly', async () => {
  // fixture corrected 2026-12-12: T0-7200/T0-3600 are in the FUTURE now;
  // the assertion (an ended window says so) is unchanged.
  const now = Math.floor(Date.now() / 1000);
  const past = slotRow({ open: false, start: now - 7200, end: now - 3600 });
  const fx = await mounted({ status: statusOk({ slots: [past] }) });
  assert.match(q(fx.target, '.ivc-slot').textContent, /ended/i);
});

/* --------------------------------------- upcoming / unavailable / cancellation */
const NOW = () => Math.floor(Date.now() / 1000);

test('a future slot with open=false reads Upcoming, never Ended, and offers Refresh', async () => {
  const future = slotRow({ open: false, start: NOW() + 3600, end: NOW() + 4200 });
  const { target } = await mounted({ status: statusOk({ slots: [future] }) });
  const row = q(target, '.ivc-slot');
  assert.match(row.textContent, /Upcoming/);
  assert.doesNotMatch(row.textContent, /ended/i);
  assert.doesNotMatch(row.textContent, /join/i, 'no premature join offer on a future slot');
  assert.ok(q(row, '.ivc-refresh'), 'upcoming row offers a refresh');
});

test('Refresh re-reads the status', async () => {
  const future = slotRow({ open: false, start: NOW() + 3600, end: NOW() + 4200 });
  const { target, calls } = await mounted({ status: statusOk({ slots: [future] }) });
  q(target, '.ivc-refresh').dispatch('click', {});
  await tick(60);
  assert.equal(calls.filter((c) => c.path === '/api/interview/conversations').length, 2);
});

test('status.unavailable is distinct from having no bookings', async () => {
  const { target } = await mounted({ status: statusOk({ unavailable: true, slots: [] }) });
  assert.match(target.textContent, /could not be reached/i);
  assert.doesNotMatch(target.textContent, /No upcoming appointments/i);
  assert.ok(q(target, '.ivc-retry'));
});

test('a 404 receipt reads as no saved outcome, not an error', async () => {
  const err = Object.assign(new Error('gone'), { code: 'not_found', status: 404 });
  const { target } = await mounted({ replies: { receipt: err } });
  q(target, '.ivc-receipt').dispatch('click', {});
  await tick(60);
  assert.match(target.textContent, /Nothing was approved for saving/i);
  assert.doesNotMatch(target.textContent, /could not be read/i);
});

test('a null receipt reply reads as no saved outcome', async () => {
  const { target } = await mounted({ replies: { receipt: null } });
  q(target, '.ivc-receipt').dispatch('click', {});
  await tick(60);
  assert.match(target.textContent, /Nothing was approved for saving/i);
});

test('stop mid-voice-gate: the late gate reply mounts no mic and posts no speak', async () => {
  let releaseGate;
  const gate = new Promise((res) => { releaseGate = res; });
  const fx = await joined({ replies: { voice: () => gate.then(() => ({ enabled: true })) } });
  q(fx.target, '.ivc-voice').dispatch('click', {});
  await tick(10);
  q(fx.target, '.ivc-stop').dispatch('click', {});
  await tick(10);
  releaseGate();
  await tick(60);
  assert.equal(stepPosts(fx.calls).some((b) => b.op === 'speak'), false, 'no speak after a stop');
  assert.equal(q(fx.target, '.ivc-mic .onb-mic'), null, 'no late mic after a stop');
});

test('stop mid-turn: a late turn reply never reaches the stopped view', async () => {
  let releaseTurn;
  const turn = new Promise((res) => { releaseTurn = res; });
  const fx = await joined({ replies: { turn: () => turn.then(() => talkView({ prompt: 'LATE PROMPT' })) } });
  q(fx.target, '.ivc-answer').value = 'words';
  q(fx.target, '.ivc-answer').closest('form').dispatch('submit', { preventDefault() {} });
  await tick(10);
  q(fx.target, '.ivc-stop').dispatch('click', {});
  await tick(10);
  releaseTurn();
  await tick(60);
  assert.match(fx.target.textContent, /left/i, 'the leave note survives the late reply');
  assert.doesNotMatch(fx.target.textContent, /LATE PROMPT/);
  assert.equal(q(fx.target, '.ivc-send'), null);
});

test('heard words append to what was typed; the draft is kept', async () => {
  const fxh = micHarness();
  const fx = await joined({
    env: fxh.env,
    replies: { hear: { outcome: 'ok', text: 'and sleeping better.', kept: false } },
  });
  const box = q(fx.target, '.ivc-answer');
  box.value = 'Steady,';
  box.dispatch('input', {});
  const mic = await voiceOn(fx);
  await startRecording(fxh, mic);
  mic.feed(new Float32Array(4000).fill(0.2));
  mic.stop();
  await tick(60);
  assert.equal(q(fx.target, '.ivc-answer').value, 'Steady, and sleeping better.');
});

/* ------------------------------------------------- save: lost ack / readback */
test('a lost apply ack keeps the ticket: retry posts the SAME ticket, never a failed save', async () => {
  let n = 0;
  const fx = await reviewing({ replies: {
    apply: () => {
      n += 1;
      if (n === 1) throw Object.assign(new Error('connection reset'), { code: 'network', status: 0 });
      return { phase: 'applied', settings_changed: true };
    },
  } });
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  assert.equal(q(fx.target, '.ivc-applyrow').hasAttribute('hidden'), false,
    'apply stays offered for a same-ticket retry after a lost ack');
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  const applies = stepPosts(fx.calls).filter((b) => b.op === 'apply');
  assert.equal(applies.length, 2);
  assert.deepEqual(applies[1], { op: 'apply', call: CALL, ticket: 'tk-1', confirm: true },
    'the retry carries the same ticket');
  assert.match(fx.target.textContent, /Saved/i);
});

test('a failed readback after a successful apply is not a failed save', async () => {
  const fx = await reviewing({ replies: {
    readback: Object.assign(new Error('x'), { code: 'internal', status: 500 }),
  } });
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  assert.match(fx.target.textContent, /Saved/i, 'the done phase still shows');
  assert.doesNotMatch(fx.target.textContent, /Save not confirmed/i);
  assert.match(fx.target.textContent, /read-back could not be loaded/i);
});

/* ------------------------------------------------------------------ lost ack */
test('lost apply ack: preserves exact preview, freezes edits/repreview, allows same-ticket retry', async () => {
  let n = 0;
  const fx = await reviewing({ replies: {
    apply: () => {
      n += 1;
      if (n === 1) throw Object.assign(new Error('connection reset'), { code: 'network', status: 0 });
      return { phase: 'applied', settings_changed: true };
    },
  } });
  const sels = qa(fx.target, '.ivc-decision');
  const fix0 = qa(fx.target, '.ivc-fix')[0];
  sels[0].value = 'edit';
  sels[0].dispatch('change', {});
  assert.equal(fix0.disabled, false, 'the correction field is live before the save');
  fix0.value = 'Magnesium glycinate';
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  // capture the exact preview before apply
  const diffBefore = q(fx.target, '.ivc-diff').textContent;
  assert.ok(diffBefore.includes('Only these changes will be saved'));
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  // after lost ack: apply row stays visible, ticket preserved, preview intact
  assert.equal(q(fx.target, '.ivc-applyrow').hasAttribute('hidden'), false, 'apply stays offered for retry');
  assert.equal(q(fx.target, '.ivc-diff').textContent, diffBefore, 'exact preview preserved');
  assert.match(fx.target.textContent, /save was not confirmed/i, 'says save not confirmed');
  assert.match(fx.target.textContent, /press Apply again/i, 'offers retry with same ticket');
  assert.match(fx.target.textContent, /What BALM kept/i, 'points at the leave-and-check-receipt way out');
  // edits and re-preview are FROZEN while the save is unacknowledged:
  // the server may already have committed, so nothing half-reviewed moves
  assert.equal(sels[0].disabled, true, 'decisions are frozen');
  assert.equal(fix0.disabled, true, 'correction fields are frozen');
  assert.equal(q(fx.target, '.ivc-preview').disabled, true, 're-preview is frozen');
  // the explicit retry posts the SAME ticket and succeeds
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  const applies = stepPosts(fx.calls).filter((b) => b.op === 'apply');
  assert.equal(applies.length, 2, 'two apply posts');
  assert.deepEqual(applies[1], { op: 'apply', call: CALL, ticket: 'tk-1', confirm: true }, 'retry carries same ticket');
  assert.match(fx.target.textContent, /Saved\./, 'saved only after the acknowledged retry');
});

test('lost apply ack: leaving the conversation stops the call and checks fresh receipt', async () => {
  const fx = await reviewing({
    status: statusOk(), // the booked slot is in the refreshed list
    replies: {
    apply: () => { throw Object.assign(new Error('timeout'), { code: 'network', status: 0 }); },
    stop: { ok: true },
    receipt: { entries: [{ label: 'Medication', value: 'Magnesium glycinate' }] },
  } });
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  // after lost ack, user can leave to check receipt
  q(fx.target, '.ivc-stop').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'stop'), { op: 'stop', call: CALL });
  assert.match(fx.target.textContent, /left the conversation/i, 'says left the conversation');
  assert.equal(q(fx.target, '.ivc-call'), null, 'call view gone');
  // the slot list is refreshed from the server, not the stale pre-call copy
  assert.ok(fx.calls.filter((c) => c.path === '/api/interview/conversations').length >= 2,
    'slots are refreshed on stop');
  assert.ok(q(fx.target, '.ivc-slot'), 'the booked slot is visible after stop');
  // click the slot's receipt button to check what was saved
  q(fx.target, '.ivc-receipt').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'receipt'), { op: 'receipt', slot: HEX64 });
  assert.match(fx.target.textContent, /Magnesium glycinate/, 'receipt shows saved outcome');
});

test('malformed apply success (non-object reply) never shows false Saved', async () => {
  const fx = await reviewing({ replies: {
    apply: 'garbage-string-reply',
  } });
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  // malformed reply: not an object, so treat as unconfirmed, never show false Saved
  assert.doesNotMatch(fx.target.textContent, /Saved\./, 'never shows false Saved for a malformed success');
  assert.equal(q(fx.target, '.ivc-applyrow').hasAttribute('hidden'), false, 'apply stays offered');
  assert.match(fx.target.textContent, /not confirmed/i, 'says something went wrong');
  assert.notEqual(q(fx.target, '.ivc-diff').textContent, '', 'the exact preview stays visible');
});

async function sendingApproval(apply) {
  const fx = await reviewing({ replies: { apply } });
  const decision = q(fx.target, '.ivc-decision');
  decision.value = 'keep'; decision.dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(50);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(40);
  return fx;
}

test('save boundary: pending Apply locks choices and Stop clears the preview synchronously', async () => {
  let complete;
  const answer = new Promise(resolve => { complete = resolve; });
  const fx = await sendingApproval(() => answer);
  assert.equal(q(fx.target, '.ivc-decision').disabled, true);
  assert.equal(q(fx.target, '.ivc-preview').disabled, true);
  assert.equal(q(fx.target, '.ivc-confirm').disabled, true);
  q(fx.target, '.ivc-stop').dispatch('click', {});
  assert.equal(q(fx.target, '.ivc-review-form'), null);
  complete({phase:'applied', settings_changed:true}); await tick(60);
  assert.doesNotMatch(fx.target.textContent, /Saved\./);
  assert.equal(stepPosts(fx.calls).some(x => x.op === 'readback'), false);
});

test('save boundary: a closed room directs to the receipt, not a dead retry', async () => {
  const fx = await sendingApproval(Object.assign(new Error('closed'), {code:'closed',status:409}));
  const note = q(fx.target, '.ivc-formnote').textContent;
  assert.match(note, /What BALM kept/);
  assert.doesNotMatch(note, /retry|Apply again|nothing was saved/i);
  assert.equal(q(fx.target, '.ivc-confirm').disabled, true);
  assert.equal(q(fx.target, '.ivc-applyrow').hasAttribute('hidden'), true);
});

test('save boundary: partial success envelope cannot be reported as a saved decision', async () => {
  const fx = await sendingApproval({phase:'applied',settings_changed:'false'});
  assert.doesNotMatch(fx.target.textContent, /Saved\./);
  assert.match(fx.target.textContent, /not confirmed/i);
  assert.equal(stepPosts(fx.calls).some(x => x.op === 'readback'), false);
});

/* ------------------------------------------------------------------ stale stop */
test('stop refreshes slots without losing exit note; late replies do not act on wrong call', async () => {
  let releaseTurn;
  const turn = new Promise((res) => { releaseTurn = res; });
  const fx = await joined({ replies: {
    turn: () => turn.then(() => talkView({ prompt: 'LATE PROMPT AFTER STOP' })),
    stop: { ok: true },
  } });

  // start a turn, then immediately stop
  q(fx.target, '.ivc-answer').value = 'words before stop';
  q(fx.target, '.ivc-answer').closest('form').dispatch('submit', { preventDefault() {} });
  await tick(10);
  q(fx.target, '.ivc-stop').dispatch('click', {});
  await tick(10);

  // release the late turn reply
  releaseTurn(talkView({ prompt: 'LATE PROMPT AFTER STOP' }));
  await tick(60);

  // the late reply must not reach the stopped view
  assert.match(fx.target.textContent, /left/i, 'exit note survives');
  assert.doesNotMatch(fx.target.textContent, /LATE PROMPT AFTER STOP/, 'late reply does not draw');
  assert.equal(q(fx.target, '.ivc-send'), null, 'no send box after stop');
  assert.equal(q(fx.target, '.ivc-stop'), null, 'no stop button once stopped');
  // slots are refreshed on stop (home re-reads status)
  const gets = fx.calls.filter((c) => c.path === '/api/interview/conversations');
  assert.ok(gets.length >= 2, 'status re-read after stop');
});

test('cancel/closed error does not tell user to retry a dead room', async () => {
  const err = Object.assign(new Error('The appointment window has ended.'), { code: 'closed', status: 409 });
  const fx = await joined({ replies: {
    turn: err,
  } });
  q(fx.target, '.ivc-answer').value = 'test words';
  q(fx.target, '.ivc-answer').closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  // closed room: says it ended, offers no retry, points to leave
  assert.match(fx.target.textContent, /ended|closed/i, 'says room is closed');
  assert.doesNotMatch(fx.target.textContent, /try again|press.*again/i, 'does not offer retry for dead room');
  assert.ok(q(fx.target, '.ivc-stop'), 'still offers stop/leave');
});

async function savedForUndo(replies) {
  const fx = await reviewing({replies});
  const sel = q(fx.target,'.ivc-decision');
  sel.value='keep'; sel.dispatch('change',{});
  q(fx.target,'.ivc-preview').dispatch('click',{});
  await tick();
  q(fx.target,'.ivc-confirm').checked=true;
  q(fx.target,'.ivc-review-form').dispatch('submit',{preventDefault(){}});
  await tick();
  assert.ok(q(fx.target,'.ivc-undo'));
  return fx;
}

test('Undo cannot issue a readback from a call the member left',async()=>{
  let finish;
  const fx=await savedForUndo({undo:()=>new Promise(r=>{finish=r;}),stop:{phase:'closed'}});
  q(fx.target,'.ivc-undo').dispatch('click',{});
  q(fx.target,'.ivc-home').dispatch('click',{});
  finish({phase:'undone'});
  await tick();
  assert.equal(stepPosts(fx.calls).filter(x=>x.op==='readback').length,1);
  assert.equal(q(fx.target,'.ivc-call'),null);
  assert.doesNotMatch(fx.target.textContent,/Settings restored/);
  fx.cleanup();
});

test('Undo acknowledged but readback unavailable never shows old settings as current',async()=>{
  let reads=0;
  const fx=await savedForUndo({undo:{phase:'undone'},readback:()=>{
    if (++reads===1) return {tone:'clinical',cards:['meds'],report:[]};
    throw new Error('readback offline');
  }});
  q(fx.target,'.ivc-undo').dispatch('click',{});
  await tick();
  assert.match(fx.target.textContent,/Settings restored/);
  assert.match(fx.target.textContent,/read-back could not be loaded/i);
  assert.doesNotMatch(fx.target.textContent,/Language: clinical/);
  assert.equal(q(fx.target,'.ivc-undo'),null);
  fx.cleanup();
});

test('Done: Back to appointments explicitly stops the call', async () => {
  const fx = await reviewing({ replies: { stop: { ok: true } } });
  const sels = qa(fx.target, '.ivc-decision');
  sels[0].value = 'keep';
  sels[0].dispatch('change', {});
  q(fx.target, '.ivc-preview').dispatch('click', {});
  await tick(60);
  q(fx.target, '.ivc-confirm').checked = true;
  q(fx.target, '.ivc-review-form').dispatch('submit', { preventDefault() {} });
  await tick(120);
  q(fx.target, '.ivc-home').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).find((b) => b.op === 'stop'), { op: 'stop', call: CALL });
  assert.equal(stepPosts(fx.calls).filter((b) => b.op === 'stop').length, 1, 'stopped exactly once');
  assert.match(fx.target.textContent, /Linked with the scheduling service/i, 'home is re-read');
});

/* ------------------------------------------------------- terminal-shape checks */
test('a join reply whose call is not 64-hex is refused, not opened', async () => {
  const fx = await mounted({
    status: statusOk({ slots: [] }),
    replies: { join: { call: 'nope', phase: 'talk', prompt: 'x', rev: 0 } },
  });
  q(fx.target, '.ivc-join-code').value = HEX64B;
  q(fx.target, '.ivc-agree').checked = true;
  q(fx.target, '.ivc-join').dispatch('submit', { preventDefault() {} });
  await tick(60);
  assert.match(fx.target.textContent, /could not be opened/i);
  assert.equal(q(fx.target, '.ivc-answer'), null);
});

test('a non-object status reply is treated as a load failure, not rendered', async () => {
  const { target } = await mounted({ rawStatus: 'garbage' });
  assert.ok(q(target, '.ivc-degraded'));
  assert.match(target.textContent, /could not be loaded/i);
});

test('speak text_only (no speech pair configured) turns the gate off and offers no mic', async () => {
  // conversation.py audio(): with no asr/tts base BOTH speak and hear reply
  // {outcome:'text_only'} — a mic could never insert words, so the chain must
  // stop cleanly instead of offering a dead microphone.
  const fx = await joined({
    env: micHarness().env,
    replies: { speak: { outcome: 'text_only' } },
  });
  q(fx.target, '.ivc-voice').dispatch('click', {});
  await tick(60);
  assert.deepEqual(stepPosts(fx.calls).filter((b) => b.op === 'voice')[1],
    { op: 'voice', call: CALL, allow: false, rev: 0 }, 'the gate is turned back off');
  assert.equal(q(fx.target, '.ivc-mic .onb-mic'), null);
  assert.match(fx.target.textContent, /type instead/i);
});

/* ------------------------------------------------------------- abort seam */
test('an abort during the pending status GET tears the panel down; a late reply draws nothing', async () => {
  let releaseGet;
  const pending = new Promise((res) => { releaseGet = res; });
  const ctx = {
    api: async (path) => {
      if (path === '/api/interview/conversations') return pending;
      throw new Error('unexpected ' + path);
    },
    nav: () => {}, user: { role: 'member' },
  };
  const target = new StubNode('section');
  const ac = new AbortController();
  const mounting = mountConversations(target, ctx, { signal: ac.signal });
  ac.abort();
  releaseGet(statusOk());
  const cleanup = await mounting;
  await tick(60);
  assert.equal(target.childNodes.length, 0, 'nothing is drawn after an aborted mount');
  assert.equal(typeof cleanup, 'function');
  cleanup(); // inert, never throws
});

test('the panel always says it is not a clinical or emergency service', async () => {
  const fx = await joined({});
  assert.match(fx.target.textContent, /not.*clinical|not.*emergency/i);
});

/* ---------------------------------------------------------------- hygiene */
test('no lab globals, no on* attributes, no inline styles anywhere', async () => {
  const fx = await joined({});
  assert.equal(typeof globalThis.lab, 'undefined');
  const walk = (n) => {
    for (const c of n.childNodes) {
      if (c.nodeType === 1) {
        for (const k of c.attributes.keys()) {
          assert.doesNotMatch(k, /^on/i, `handler attribute ${k}`);
          assert.notEqual(k, 'style', 'no inline style attribute');
        }
        walk(c);
      }
    }
  };
  walk(fx.target);
  const src = readFileSync('static/lanes/interview/conversations.js', 'utf8');
  assert.doesNotMatch(src, /innerHTML|outerHTML|document\.write|window\.lab/);
  assert.doesNotMatch(src, /\.style\./);
  assert.doesNotMatch(src, /new Audio\b|HTMLAudioElement|URL\.createObjectURL|data:audio|blob:/,
    'media only ever rides AudioContext (CSP default-src self)');
});

test('the hear api factory submits the exact step wire for a mic clip', async () => {
  const sent = [];
  const hearApi = makeHearApi(
    (path, opts) => { sent.push({ path, body: opts.body }); return { outcome: 'ok', text: 'a', kept: false }; },
    CALL, 3);
  const d = await hearApi('/whatever', { method: 'POST', body: { audio_b64: 'QUJD', sample_rate: 16000 } });
  assert.equal(sent[0].path, '/api/interview/step', 'the lane path, never the transcribe path');
  assert.deepEqual(sent[0].body, { op: 'hear', call: CALL, rev: 3, audio_b64: 'QUJD', sample_rate: 16000 });
  assert.equal(d.text, 'a', 'the reply passes through for createMic to insert');
});

test('every step call rides the page.js lane and carries no query string', async () => {
  const fx = await joined({ replies: { turn: talkView({ rev: 1 }) } });
  q(fx.target, '.ivc-answer').value = 'ok';
  q(fx.target, '.ivc-answer').closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  for (const c of fx.calls) {
    assert.ok(c.path === '/api/interview/conversations' || c.path === '/api/interview/step', c.path);
    assert.doesNotMatch(c.path, /\?/, 'no query strings (no secrets in URLs)');
  }
});

test('cleanup is a synchronous closure: stops an open call once, then is inert', async () => {
  const fx = await joined({ replies: { stop: { ok: true } } });
  assert.equal(typeof fx.cleanup, 'function');
  fx.cleanup();
  fx.cleanup(); // idempotent
  await tick(60);
  const stops = stepPosts(fx.calls).filter((b) => b.op === 'stop');
  assert.equal(stops.length, 1, 'stop fired exactly once across double cleanup');
});

test('cleanup with no open call posts nothing and never throws', async () => {
  const fx = await mounted({});
  fx.cleanup();
  await tick();
  assert.equal(stepPosts(fx.calls).length, 0);
});

test('stylesheet: scoped under the panel class, light/dark, holds at 320px', () => {
  const css = readFileSync('static/lanes/interview/conversations.css', 'utf8');
  assert.match(css, /\.lane-conversations/);
  assert.match(css, /prefers-color-scheme:\s*dark/);
  assert.match(css, /max-width:\s*320px/);
});
