/* node --test for static/shell/onboard_mic.js and onboard_mic_worklet.js: the microphone that
 * puts spoken words into an answer box. Fake Web Audio / getUserMedia and a fake server on
 * the browser-strict kit domstub: no network, no real microphone, synthetic words only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom, StubNode } from './kit/domstub.mjs';
import { ApiError } from '../../static/kit/balm.js';
import {
  COPY, SAMPLE_RATE, MIN_CLIP_MS, QUIET_RMS, NO_SPEECH_MS, SLOW_MS, GIVE_UP_MS, STOP_MARGIN_MS, WORKLET_URL,
  VOICE_URL, TRANSCRIBE_URL, rms, downsample, encodeWav, toBase64, concatFrames, clipToWav, micSupport,
  micErrorReason, voiceReasonFromError, reasonText, probeSpeech, createMic, mountMic,
} from '../../static/shell/onboard_mic.js';

const path = (name) => fileURLToPath(new URL(`../../static/shell/${name}`, import.meta.url));
const SRC = readFileSync(path('onboard_mic.js'), 'utf8');
const WORKLET_SRC = readFileSync(path('onboard_mic_worklet.js'), 'utf8');
const flush = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };
const WORDS = 'kingfisher9026 twice a day';

/* ------------------------------------------------------------------ fakes */

function fakeNode(log, name) {
  const listeners = {};
  return {
    name, listeners,
    connect() { log.push(`${name}.connect`); }, disconnect() { log.push(`${name}.disconnect`); },
    addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); },
    removeEventListener(t, f) { listeners[t] = (listeners[t] || []).filter((x) => x !== f); },
    emit(t, ev) { for (const f of (listeners[t] || []).slice()) f(ev); },
  };
}

/** A browser as far as the microphone can tell. `worklet`: 'yes' | 'none' | 'broken'. */
function makeEnv({ policyAllows = true, gumError = null, rate = 48000, noMicApi = false, insecure = false, worklet = 'yes', fixedRate = true } = {}) {
  const log = [];
  const tracks = [{ stopped: false, stop() { this.stopped = true; log.push('track.stop'); } }];
  const timers = [];
  const env = { log, tracks, timers, ctx: null, tap: null, lastConstraints: null, modules: [] };
  class Ctx {
    constructor(options) {
      if (options && options.sampleRate && !fixedRate) throw new Error('this browser picks its own rate');
      this.sampleRate = options && options.sampleRate ? options.sampleRate : rate;
      this.destination = {}; this.closed = false; env.ctx = this; log.push(`ctx.new:${this.sampleRate}`);
      if (worklet !== 'none') {
        this.audioWorklet = { addModule: (url) => { env.modules.push(url); return worklet === 'broken' ? Promise.reject(new Error('no worklets here')) : Promise.resolve(); } };
      }
    }
    resume() { log.push('ctx.resume'); return Promise.resolve(); }
    close() { this.closed = true; log.push('ctx.close'); return Promise.resolve(); }
    createMediaStreamSource() { return fakeNode(log, 'src'); }
    createScriptProcessor(n) { const p = fakeNode(log, 'script'); p.bufferSize = n; env.tap = p; env.kind = 'script'; return p; }
    createGain() { const g = fakeNode(log, 'gain'); g.gain = { value: 1 }; env.gain = g; return g; }
  }
  class WorkletNode {
    constructor(ctx, name) {
      const node = fakeNode(log, 'worklet');
      node.processor = name;
      node.port = fakeNode(log, 'port');
      node.port.start = () => log.push('port.start');
      env.tap = node; env.kind = 'worklet';
      return node;
    }
  }
  Object.assign(env, {
    isSecureContext: !insecure,
    navigator: noMicApi ? {} : {
      mediaDevices: {
        getUserMedia(c) { log.push('gum'); env.lastConstraints = c; return gumError ? Promise.reject(gumError) : Promise.resolve({ getTracks: () => tracks }); },
      },
    },
    document: { featurePolicy: { allowsFeature: (f) => (f === 'microphone' ? policyAllows : true) } },
    AudioContext: Ctx,
    AudioWorkletNode: worklet === 'none' ? undefined : WorkletNode,
    setTimeout(fn, ms) { const t = { fn, ms, off: false }; timers.push(t); return t; },
    clearTimeout(t) { if (t) t.off = true; },
    /** run every pending timer that is due within `ms` */
    tick(ms) { for (const t of timers.slice()) if (!t.off && t.ms <= ms) { t.off = true; t.fn(); } },
    /** hand the recorder one block of samples at `level`, the way this browser would */
    block(level, n = 2048) {
      const a = new Float32Array(n).fill(level);
      if (env.kind === 'worklet') env.tap.port.emit('message', { data: a });
      else env.tap.emit('audioprocess', { inputBuffer: { getChannelData: () => a } });
    },
    blocks(level, ms) { const r = env.ctx.sampleRate; const per = (2048 / r) * 1000; for (let t = 0; t < ms; t += per) env.block(level); },
  });
  return env;
}

function makeApi(over = {}) {
  const calls = [];
  async function api(p, opts = {}) {
    const body = opts.body === undefined ? undefined : JSON.parse(JSON.stringify(opts.body));
    calls.push({ path: p, method: (opts.method || 'GET').toUpperCase(), body });
    if (over[p]) { const r = await over[p](body, calls); if (r !== undefined) return r; }
    if (p === VOICE_URL) return { asr: { available: true, reason: null }, tts: { available: false, reason: 'not_configured' }, retention: { default: false, allowed: false }, limits: { max_audio_s: 20, sample_rate: 16000 } };
    if (p === TRANSCRIBE_URL) return { outcome: 'ok', text: WORDS, kept: false };
    throw new ApiError('not_found', 404, 'no route');
  }
  api.calls = calls;
  api.clips = () => calls.filter((c) => c.path === TRANSCRIBE_URL);
  return api;
}

function box(value = '', max = '2000') {
  const input = new StubNode('textarea');
  input.setAttribute('maxlength', max);
  input.value = value;
  return input;
}

function setup(envOpts = {}, apiOver = {}, micOpts = {}) {
  installDom();
  const env = makeEnv(envOpts);
  const api = makeApi(apiOver);
  const input = box(micOpts.value || '', micOpts.max || '2000');
  const inserted = [];
  const mic = createMic({ api, env, input, limits: { max_audio_s: 20 }, retention: { allowed: false }, onInsert: (t) => inserted.push(t), ...micOpts });
  return { env, api, input, mic, el: mic.elements, inserted };
}

async function record(t, ms = 1200, level = 0.2) {
  t.el.btn.click(); await flush();
  assert.equal(t.mic.state, 'recording');
  t.env.blocks(level, ms);
  t.el.btn.click(); await flush();
}

function wavOf(call) {
  const bytes = Buffer.from(call.body.audio_b64, 'base64');
  return { riff: bytes.subarray(0, 4).toString('latin1'), wave: bytes.subarray(8, 12).toString('latin1'),
    channels: bytes.readUInt16LE(22), rate: bytes.readUInt32LE(24), bits: bytes.readUInt16LE(34),
    seconds: (bytes.length - 44) / 2 / bytes.readUInt32LE(24), bytes: bytes.length };
}

/* ------------------------------------------------------------------ 1. pure audio */

test('encodeWav: 16-bit mono PCM header the server parse_wav accepts', () => {
  const wav = encodeWav(new Float32Array([0, 1, -1, 0.5]), 16000);
  const v = new DataView(wav.buffer);
  assert.equal(String.fromCharCode(...wav.subarray(0, 4)), 'RIFF');
  assert.equal(String.fromCharCode(...wav.subarray(8, 12)), 'WAVE');
  assert.equal(v.getUint16(20, true), 1); // PCM
  assert.equal(v.getUint16(22, true), 1); // mono
  assert.equal(v.getUint32(24, true), 16000);
  assert.equal(v.getUint16(34, true), 16);
  assert.equal(v.getUint32(40, true), 8);
  assert.deepEqual([v.getInt16(44, true), v.getInt16(46, true), v.getInt16(48, true)], [0, 32767, -32768]);
});

test('downsample, rms, base64 and clipToWav', () => {
  const up = new Float32Array(48000).fill(0.5);
  const down = downsample(up, 48000, 16000);
  assert.equal(down.length, 16000);
  assert.ok(Math.abs(down[100] - 0.5) < 1e-6);
  assert.throws(() => downsample(up, 8000, 16000), RangeError);
  assert.ok(Math.abs(rms(new Float32Array(100).fill(0.25)) - 0.25) < 1e-6);
  assert.equal(rms([]), 0);
  assert.equal(Buffer.from(toBase64(new Uint8Array([1, 2, 3, 250])), 'base64').length, 4);
  assert.equal(concatFrames([new Float32Array(3), new Float32Array(5)]).length, 8);
  // a 48 kHz microphone is sent as 16 kHz; one that already runs at 16 kHz is sent as it is;
  // a slower one is sent at its own rate, and the server is told which
  assert.equal(clipToWav([new Float32Array(48000)], 48000).rate, 16000);
  assert.equal(clipToWav([new Float32Array(48000)], 48000).wav.length, 44 + 2 * 16000);
  assert.equal(clipToWav([new Float32Array(16000)], 16000).wav.length, 44 + 2 * 16000);
  assert.equal(clipToWav([new Float32Array(8000)], 8000).rate, 8000);
});

test('micSupport fails closed with a reason for every blocked case', () => {
  assert.deepEqual(micSupport(makeEnv()), { ok: true, reason: null });
  assert.equal(micSupport(makeEnv({ insecure: true })).reason, 'insecure');
  assert.equal(micSupport(makeEnv({ noMicApi: true })).reason, 'no_mic_api');
  assert.equal(micSupport(makeEnv({ policyAllows: false })).reason, 'policy_blocked');
  const noAudio = makeEnv(); noAudio.AudioContext = undefined;
  assert.equal(micSupport(noAudio).reason, 'no_audio');
});

test('browser and server errors map to plain reasons, and every reason says typing works', () => {
  assert.equal(micErrorReason({ name: 'NotAllowedError' }), 'denied');
  assert.equal(micErrorReason({ name: 'NotAllowedError', message: 'Permissions policy violation' }), 'policy_blocked');
  assert.equal(micErrorReason({ name: 'NotFoundError' }), 'no_device');
  assert.equal(micErrorReason({ name: 'NotReadableError' }), 'busy');
  assert.equal(micErrorReason({ name: 'Weird' }), 'error');
  assert.equal(voiceReasonFromError(new ApiError('ai_unavailable', 503, 'voice_unavailable:engine_busy')), 'engine_busy');
  assert.equal(voiceReasonFromError(new ApiError('ai_unavailable', 503, 'voice_unavailable:unreachable')), 'unreachable');
  assert.equal(voiceReasonFromError(new ApiError('ai_unavailable', 503, 'AI temporarily unavailable')), 'unreachable');
  assert.equal(voiceReasonFromError(new ApiError('consent_required', 409, 'ai_processing')), 'consent_required');
  assert.equal(voiceReasonFromError(new ApiError('rate_limited', 429, 'x')), 'rate_limited');
  assert.equal(voiceReasonFromError(new ApiError('too_large', 413, 'x')), 'too_large');
  assert.equal(voiceReasonFromError(new ApiError('network', 0, 'x')), 'network');
  assert.equal(voiceReasonFromError(new ApiError('bad_request', 400, 'x')), null);
  for (const r of ['not_configured', 'not_local', 'not_allowlisted', 'unreachable', 'consent_required', 'rate_limited',
    'bad_reply', 'engine_busy', 'policy_blocked', 'denied', 'no_device', 'busy', 'no_mic_api', 'insecure', 'no_audio',
    'too_large', 'network', 'slow', 'error']) {
    assert.ok(COPY.reasons[r], `copy for ${r}`);
    assert.match(reasonText(r), /type/i, `${r} must say typing works`);
  }
  assert.equal(reasonText('zzz'), COPY.reasons.error);
});

/* ------------------------------------------------------------------ 2. copy + source guards */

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

test('microphone copy reads at a 4th-grade level (every line, and as one passage)', () => {
  const lines = [];
  const walk = (v) => { if (typeof v === 'string') lines.push(v); else if (v && typeof v === 'object') Object.values(v).forEach(walk); };
  walk(COPY);
  const sentences = lines.filter((l) => l.split(/\s+/).length >= 4);
  assert.ok(sentences.length >= 25, `only ${sentences.length} lines checked`);
  const over = sentences.map((l) => [l, Math.round(fkGrade(l) * 10) / 10]).filter(([, g]) => g > 5);
  assert.deepEqual(over, []);
  assert.ok(fkGrade(sentences.join(' ')) <= 4, `passage grade ${fkGrade(sentences.join(' '))}`);
});

test('the page says where the recording goes and whether it is kept', () => {
  for (const line of [COPY.privacy, COPY.privacyKeepOff, COPY.privacyKeepOn]) {
    assert.match(line, /goes to this BALM server/);
    assert.match(line, /no place else/);
  }
  assert.match(COPY.privacy, /It is not kept\./);
  assert.match(COPY.privacyKeepOff, /not kept if you leave the box clear/);
  assert.match(COPY.privacyKeepOn, /will be kept in your BALM/);
});

test('source guards: no browser speech recognition, no storage, no direct network, no inline style or markup', () => {
  for (const [name, src] of [['onboard_mic.js', SRC], ['onboard_mic_worklet.js', WORKLET_SRC]]) {
    const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    for (const bad of [/innerHTML/, /outerHTML/, /insertAdjacentHTML/, /SpeechRecognition/i, /speechSynthesis/, /localStorage/,
      /sessionStorage/, /indexedDB/, /\bfetch\(/, /XMLHttpRequest/, /WebSocket/, /EventSource/, /sendBeacon/, /https?:\/\//,
      /\.style\b/, /setAttribute\(\s*['"]style/, /new Audio\(/, /createObjectURL/, /MediaRecorder/, /\beval\(/, /new Function/]) {
      assert.ok(!bad.test(code), `${name}: forbidden pattern ${bad}`);
    }
  }
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '');
  assert.match(code, /echoCancellation: true/);
  assert.match(code, /audioWorklet\.addModule\(WORKLET_URL\)/);
  assert.match(code, /createScriptProcessor/); // the fallback
  // exactly two addresses, both this server's own
  assert.deepEqual([VOICE_URL, TRANSCRIBE_URL, WORKLET_URL], ['/api/onboard/voice', '/api/onboard/transcribe', '/static/shell/onboard_mic_worklet.js']);
});

/* ------------------------------------------------------------------ 3. is speech usable here */

test('probe: not set up -> nothing about a microphone; set up but not usable -> one quiet line; never a button', async () => {
  const voice = (asr) => makeApi({ [VOICE_URL]: () => ({ asr, retention: { allowed: false }, limits: {} }) });
  assert.deepEqual(await probeSpeech(voice({ available: false, reason: 'not_configured' }), makeEnv()),
    { show: false, line: null, reason: 'not_configured' });
  const consent = await probeSpeech(voice({ available: false, reason: 'consent_required' }), makeEnv());
  assert.deepEqual([consent.show, consent.line], [false, COPY.reasons.consent_required]);
  for (const reason of ['unreachable', 'not_local', 'not_allowlisted']) {
    const down = await probeSpeech(voice({ available: false, reason }), makeEnv());
    assert.deepEqual([down.show, down.line], [false, COPY.quietDown], reason);
    assert.match(down.line, /type/);
  }
  const ok = await probeSpeech(makeApi(), makeEnv());
  assert.equal(ok.show, true);
  assert.equal(ok.line, null);
  assert.deepEqual(ok.retention, { default: false, allowed: false });
  // a server that cannot be asked, or answers oddly: say nothing
  const broken = makeApi({ [VOICE_URL]: () => { throw new ApiError('network', 0, 'x'); } });
  assert.deepEqual(await probeSpeech(broken, makeEnv()), { show: false, line: null, reason: 'error' });
  assert.equal((await probeSpeech(makeApi({ [VOICE_URL]: () => ({}) }), makeEnv())).show, false);
});

test('probe: a browser that cannot record here is never asked about, and the server is not even called', async () => {
  for (const opts of [{ noMicApi: true }, { insecure: true }, { policyAllows: false }]) {
    const api = makeApi();
    const got = await probeSpeech(api, makeEnv(opts));
    assert.deepEqual([got.show, got.line], [false, null]);
    assert.equal(api.calls.length, 0);
  }
});

test('mountMic puts the button, one quiet line, or nothing into the slot', async () => {
  installDom();
  const slot = new StubNode('div');
  const ok = mountMic(slot, { api: makeApi(), env: makeEnv(), input: box() });
  await ok.ready;
  assert.ok(slot.querySelector('.onb-mic-btn'));
  assert.equal(slot.querySelector('.onb-mic-btn').textContent, COPY.speak);
  assert.equal(slot.querySelector('.onb-mic').getAttribute('role'), 'group');
  ok.destroy();
  assert.equal(slot.childNodes.length, 0);

  const quiet = new StubNode('div');
  const off = mountMic(quiet, { api: makeApi({ [VOICE_URL]: () => ({ asr: { available: false, reason: 'consent_required' } }) }), env: makeEnv(), input: box() });
  await off.ready;
  assert.equal(quiet.querySelector('.onb-mic-btn'), null);
  assert.equal(quiet.textContent, COPY.reasons.consent_required);
  assert.equal(quiet.querySelectorAll('button').length, 0);

  const none = new StubNode('div');
  const unset = mountMic(none, { api: makeApi({ [VOICE_URL]: () => ({ asr: { available: false, reason: 'not_configured' } }) }), env: makeEnv(), input: box() });
  await unset.ready;
  assert.equal(none.childNodes.length, 0);
  assert.equal(none.textContent, '');

  // destroyed before the server answered: nothing appears afterwards
  let release;
  const late = new StubNode('div');
  const slow = mountMic(late, { api: makeApi({ [VOICE_URL]: () => new Promise((r) => { release = r; }) }), env: makeEnv(), input: box() });
  slow.destroy(); release({ asr: { available: true } }); await slow.ready;
  assert.equal(late.childNodes.length, 0);
});

/* ------------------------------------------------------------------ 4. one recording */

test('press, talk, press: one 16 kHz mono WAV goes to BALM, the words land in the box, nothing is sent as an answer', async () => {
  const t = setup();
  assert.equal(t.env.log.includes('gum'), false, 'no microphone prompt before the person presses');
  assert.equal(t.el.btn.getAttribute('aria-pressed'), 'false');
  assert.equal(t.el.privacy.textContent, COPY.privacy);
  t.el.btn.click(); await flush();
  assert.equal(t.mic.state, 'recording');
  assert.equal(t.el.btn.textContent, COPY.stop);
  assert.equal(t.el.btn.getAttribute('aria-pressed'), 'true');
  assert.equal(t.el.status.textContent, COPY.listening);
  assert.equal(t.el.status.getAttribute('role'), 'status');
  assert.equal(t.el.cancelBtn.hasAttribute('hidden'), false);
  assert.deepEqual(t.env.lastConstraints, { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  // the browser was asked for a 16 kHz context, and the tap is an AudioWorklet from BALM's own file
  assert.ok(t.env.log.includes('ctx.new:16000'));
  assert.deepEqual(t.env.modules, [WORKLET_URL]);
  assert.equal(t.env.kind, 'worklet');
  assert.equal(t.env.gain.gain.value, 0, 'the microphone is never played back');
  t.env.blocks(0.2, 1500);
  assert.match(t.el.clock.textContent, /^0:01$/);
  t.el.btn.click();
  assert.equal(t.mic.state, 'working');
  assert.equal(t.el.status.textContent, COPY.working);
  // "not now" is said with aria-disabled: the button is never disabled, so it keeps keyboard focus
  assert.equal(t.el.btn.getAttribute('aria-disabled'), 'true');
  assert.equal(t.el.btn.hasAttribute('disabled'), false);
  t.el.btn.click(); // a press while the words are on their way does nothing
  assert.equal(t.mic.state, 'working');
  await flush();
  // exactly one request, to BALM's own route
  assert.deepEqual(t.api.calls.map((c) => `${c.method} ${c.path}`), [`POST ${TRANSCRIBE_URL}`]);
  const sent = t.api.clips()[0];
  assert.deepEqual(Object.keys(sent.body).sort(), ['audio_b64', 'sample_rate']);
  assert.equal(sent.body.sample_rate, SAMPLE_RATE);
  const wav = wavOf(sent);
  assert.deepEqual([wav.riff, wav.wave, wav.channels, wav.rate, wav.bits], ['RIFF', 'WAVE', 1, 16000, 16]);
  assert.ok(wav.seconds > 1.4 && wav.seconds < 1.7, `clip of ${wav.seconds} s`);
  // the words are in the box for the person to change; the box has focus; nothing else happened
  assert.equal(t.input.value, WORDS);
  assert.equal(t.input.focused, true);
  assert.deepEqual(t.inserted, [WORDS]);
  assert.equal(t.el.status.textContent, COPY.added);
  assert.equal(t.mic.state, 'idle');
  assert.equal(t.el.btn.textContent, COPY.speak);
  assert.equal(t.el.btn.hasAttribute('aria-disabled'), false);
  // the microphone was let go: tracks stopped, graph taken down, context closed
  assert.equal(t.env.tracks[0].stopped, true);
  assert.ok(t.env.log.includes('ctx.close') && t.env.log.includes('worklet.disconnect'));
});

test('older browsers: no AudioWorklet (or one that will not load) falls back to the ScriptProcessor', async () => {
  for (const worklet of ['none', 'broken']) {
    const t = setup({ worklet });
    await record(t, 1000);
    assert.equal(t.env.kind, 'script', worklet);
    assert.equal(t.input.value, WORDS, worklet);
    assert.equal(wavOf(t.api.clips()[0]).rate, 16000);
  }
});

test('a browser that will not give a 16 kHz context: the clip is brought down to 16 kHz in the page', async () => {
  const t = setup({ fixedRate: false, rate: 48000 });
  await record(t, 1000);
  assert.ok(t.env.log.includes('ctx.new:48000'));
  const wav = wavOf(t.api.clips()[0]);
  assert.equal(wav.rate, 16000);
  assert.ok(wav.seconds > 0.9 && wav.seconds < 1.2);
});

test('typing and speaking mix: words are added after what is in the box, and typing during the recording is kept', async () => {
  const t = setup({}, {}, { value: 'metformin 500 mg' });
  t.el.btn.click(); await flush();
  t.env.blocks(0.2, 800);
  t.input.value = 'metformin 500 mg, and'; // typed while the microphone was open
  t.el.btn.click(); await flush();
  assert.equal(t.input.value, `metformin 500 mg, and ${WORDS}`);
  // a second recording adds more; a trailing space is not doubled
  t.input.value += ' ';
  await record(t, 800);
  assert.equal(t.input.value, `metformin 500 mg, and ${WORDS} ${WORDS}`);
});

test('a full box keeps what fits and says the rest was left out', async () => {
  const t = setup({}, {}, { value: 'x'.repeat(30), max: '40' });
  await record(t, 800);
  assert.equal(t.input.value.length, 40);
  assert.ok(t.input.value.startsWith('x'.repeat(30) + ' king'));
  assert.equal(t.el.status.textContent, COPY.full);
});

/* ------------------------------------------------------------------ 5. things that go wrong */

test('permission refused: a plain line, the button stays for another try, nothing is left running', async () => {
  const t = setup({ gumError: { name: 'NotAllowedError', message: 'denied by user' } });
  t.el.btn.click(); await flush();
  assert.equal(t.mic.state, 'idle');
  assert.equal(t.el.status.textContent, COPY.reasons.denied);
  assert.match(t.el.status.textContent, /You can type/);
  assert.equal(t.el.btn.hasAttribute('hidden'), false);
  assert.equal(t.el.btn.hasAttribute('disabled'), false);
  assert.equal(t.el.btn.hasAttribute('aria-disabled'), false);
  assert.ok(t.env.log.includes('ctx.close'));
  assert.equal(t.api.calls.length, 0);
  assert.equal(t.input.focused, true);
});

test('no microphone, or one that another app holds: a plain line and typing', async () => {
  const none = setup({ gumError: { name: 'NotFoundError' } });
  none.el.btn.click(); await flush();
  assert.equal(none.el.status.textContent, COPY.reasons.no_device);
  assert.equal(none.el.btn.hasAttribute('hidden'), false);
  const held = setup({ gumError: { name: 'NotReadableError' } });
  held.el.btn.click(); await flush();
  assert.equal(held.el.status.textContent, COPY.reasons.busy);
  assert.equal(held.api.calls.length, 0);
});

test('silence is never sent: the page says it did not hear anything', async () => {
  const t = setup();
  await record(t, 1500, QUIET_RMS / 4);
  assert.equal(t.api.calls.length, 0);
  assert.equal(t.el.status.textContent, COPY.nothing);
  assert.equal(t.input.value, '');
  assert.equal(t.env.tracks[0].stopped, true);
});

test('nothing heard at all for a while: it stops listening by itself', async () => {
  const t = setup();
  t.el.btn.click(); await flush();
  t.env.blocks(0, NO_SPEECH_MS + 200);
  await flush();
  assert.equal(t.mic.state, 'idle');
  assert.equal(t.el.status.textContent, COPY.nothing);
  assert.equal(t.api.calls.length, 0);
  assert.equal(t.env.tracks[0].stopped, true);
});

test('a slip of the finger is not sent', async () => {
  const t = setup();
  await record(t, MIN_CLIP_MS / 3);
  assert.equal(t.api.calls.length, 0);
  assert.equal(t.el.status.textContent, COPY.tooShort);
});

test('a long answer stops by itself before the server limit, is still turned into words, and can be added to', async () => {
  const t = setup({}, {}, { limits: { max_audio_s: 3 } });
  t.el.btn.click(); await flush();
  t.env.blocks(0.2, 5000); // the person keeps talking past the limit
  await flush();
  assert.equal(t.mic.state, 'idle');
  const wav = wavOf(t.api.clips()[0]);
  assert.ok(wav.seconds <= 3, `clip of ${wav.seconds} s must be within the 3 s limit`);
  assert.ok(wav.seconds >= (3000 - STOP_MARGIN_MS) / 1000 - 0.1);
  assert.equal(t.input.value, WORDS);
  assert.equal(t.el.status.textContent, COPY.addedAtLimit);
  // with the real limit (20 s) the clip stays under the server's 700,000-byte and 1 MB request caps
  const real = setup();
  real.el.btn.click(); await flush();
  real.env.blocks(0.2, 30000);
  await flush();
  const big = wavOf(real.api.clips()[0]);
  assert.ok(big.seconds <= 20 && big.bytes <= 700000, `${big.seconds} s, ${big.bytes} bytes`);
  assert.ok(real.api.clips()[0].body.audio_b64.length < 1000000);
});

test('words the engine could not make out: a line, nothing put in the box', async () => {
  const t = setup({}, { [TRANSCRIBE_URL]: () => ({ outcome: 'unclear', text: '', kept: false }) });
  await record(t);
  assert.equal(t.input.value, '');
  assert.equal(t.el.status.textContent, COPY.unclear);
  assert.equal(t.el.btn.hasAttribute('hidden'), false);
});

test('a slow engine: "still working" after a while, then the page gives up and a late answer is dropped', async () => {
  let release;
  const t = setup({}, { [TRANSCRIBE_URL]: () => new Promise((r) => { release = r; }) });
  await record(t);
  assert.equal(t.mic.state, 'working');
  assert.equal(t.el.status.textContent, COPY.working);
  t.env.tick(SLOW_MS);
  assert.equal(t.el.status.textContent, COPY.slow);
  assert.equal(t.el.cancelBtn.hasAttribute('hidden'), false, 'the person can stop waiting');
  t.env.tick(GIVE_UP_MS);
  assert.equal(t.mic.state, 'idle');
  assert.equal(t.el.status.textContent, COPY.reasons.slow);
  assert.match(t.el.status.textContent, /type/);
  release({ outcome: 'ok', text: WORDS }); await flush();
  assert.equal(t.input.value, '', 'words that arrive after the page gave up are not put in the box');
});

test('engine down: a plain line, the button goes away so it cannot fail again, typing is untouched', async () => {
  const t = setup({}, { [TRANSCRIBE_URL]: () => { throw new ApiError('ai_unavailable', 503, 'voice_unavailable:unreachable'); } }, { value: 'typed so far' });
  await record(t);
  assert.equal(t.el.status.textContent, COPY.reasons.unreachable);
  assert.equal(t.el.btn.hasAttribute('hidden'), true);
  assert.equal(t.el.privacy.hasAttribute('hidden'), true);
  assert.equal(t.mic.gone, true);
  assert.equal(t.input.value, 'typed so far');
  assert.equal(t.input.focused, true);
  assert.equal(await t.mic.start(), false);
});

test('engine busy, too long, rate limit, network: a plain line and the button stays', async () => {
  for (const [err, reason] of [
    [new ApiError('ai_unavailable', 503, 'voice_unavailable:engine_busy'), 'engine_busy'],
    [new ApiError('too_large', 413, 'audio clip too long (max 20 seconds)'), 'too_large'],
    [new ApiError('rate_limited', 429, 'voice needs a short rest'), 'rate_limited'],
    [new ApiError('network', 0, 'network error'), 'network'],
  ]) {
    const t = setup({}, { [TRANSCRIBE_URL]: () => { throw err; } });
    await record(t);
    assert.equal(t.el.status.textContent, COPY.reasons[reason], reason);
    assert.equal(t.el.btn.hasAttribute('hidden'), false, reason);
    assert.equal(t.mic.state, 'idle');
  }
});

test('consent withdrawn mid-way: the line says where to give it, and the button goes', async () => {
  const t = setup({}, { [TRANSCRIBE_URL]: () => { throw new ApiError('consent_required', 409, 'ai_processing'); } });
  await record(t);
  assert.equal(t.el.status.textContent, COPY.reasons.consent_required);
  assert.match(t.el.status.textContent, /Account, under Consents/);
  assert.equal(t.el.btn.hasAttribute('hidden'), true);
});

test('Cancel and Escape: recording or waiting, nothing is sent or added, and the microphone is let go', async () => {
  const t = setup();
  t.el.btn.click(); await flush();
  t.env.blocks(0.2, 900);
  t.el.cancelBtn.click();
  assert.equal(t.mic.state, 'idle');
  assert.equal(t.el.status.textContent, COPY.cancelled);
  assert.equal(t.api.calls.length, 0);
  assert.equal(t.env.tracks[0].stopped, true);
  // Escape while the words are on their way: the answer that arrives is dropped
  let release;
  const u = setup({}, { [TRANSCRIBE_URL]: () => new Promise((r) => { release = r; }) });
  await record(u);
  assert.equal(u.mic.state, 'working');
  u.el.node.dispatch('keydown', { key: 'Escape' });
  assert.equal(u.mic.state, 'idle');
  // the clip had already been sent by then, so the line does not claim otherwise
  assert.equal(u.el.status.textContent, COPY.dropped);
  assert.doesNotMatch(COPY.dropped, /sent/);
  release({ outcome: 'ok', text: WORDS }); await flush();
  assert.equal(u.input.value, '');
  // a blocks arriving after the stop are ignored
  u.env.block(0.2);
  assert.equal(u.mic.state, 'idle');
});

test('keyboard and screen reader: a real button with a name, a pressed state, a live status, a described purpose', () => {
  const t = setup();
  assert.equal(t.el.btn.tagName, 'BUTTON');
  assert.equal(t.el.btn.getAttribute('type'), 'button');
  assert.equal(t.el.btn.textContent, COPY.speak);
  assert.equal(t.el.cancelBtn.tagName, 'BUTTON');
  assert.equal(t.el.status.getAttribute('aria-live'), 'polite');
  const described = t.el.btn.getAttribute('aria-describedby').split(' ');
  assert.deepEqual(described, [t.el.privacy.getAttribute('id'), t.el.status.getAttribute('id')]);
  assert.equal(t.el.clock.getAttribute('aria-hidden'), 'true');
  assert.equal(t.el.node.getAttribute('aria-label'), COPY.group);
});

/* ------------------------------------------------------------------ 6. is the recording kept */

test('recordings are not kept: no tick box, no keep flag, and the page says so', async () => {
  const t = setup();
  assert.equal(t.el.keep, null);
  assert.equal(t.el.privacy.textContent, COPY.privacy);
  await record(t);
  assert.equal('retain_audio' in t.api.clips()[0].body, false);
});

test('operator allows keeping: off unless ticked; the page tells the truth either way', async () => {
  const kept = (body) => ({ outcome: 'ok', text: WORDS, kept: body.retain_audio === true });
  const t = setup({}, { [TRANSCRIBE_URL]: kept }, { retention: { allowed: true } });
  assert.ok(t.el.keepBox);
  assert.equal(!!t.el.keepBox.checked, false, 'off by default');
  assert.equal(t.el.privacy.textContent, COPY.privacyKeepOff);
  await record(t);
  assert.equal('retain_audio' in t.api.clips()[0].body, false);
  assert.equal(t.el.status.textContent, COPY.added);
  t.el.keepBox.checked = true; t.el.keepBox.dispatch('change');
  assert.equal(t.el.privacy.textContent, COPY.privacyKeepOn);
  await record(t);
  assert.equal(t.api.clips()[1].body.retain_audio, true);
  assert.equal(t.el.status.textContent, `${COPY.added} ${COPY.wasKept}`);
});

test('destroy lets the microphone go and removes the control', async () => {
  const t = setup();
  const host = new StubNode('div'); host.appendChild(t.el.node);
  t.el.btn.click(); await flush();
  t.mic.destroy();
  assert.equal(t.env.tracks[0].stopped, true);
  assert.equal(host.childNodes.length, 0);
  t.env.block(0.2); // a late block does nothing
  assert.equal(t.api.calls.length, 0);
});

/* ------------------------------------------------------------------ 7. the worklet file */

test('worklet: registers "balm-mic" and posts 2048-sample blocks from the 128-sample render quanta', async () => {
  const registered = {};
  const posted = [];
  globalThis.AudioWorkletProcessor = class { constructor() { this.port = { postMessage: (m) => posted.push(m) }; } };
  globalThis.registerProcessor = (name, cls) => { registered[name] = cls; };
  await import(`../../static/shell/onboard_mic_worklet.js?${Date.now()}`);
  assert.deepEqual(Object.keys(registered), ['balm-mic']);
  const tap = new registered['balm-mic']();
  let keep = true;
  for (let i = 0; i < 40; i++) keep = keep && tap.process([[new Float32Array(128).fill(i / 100)]]);
  assert.equal(keep, true, 'the processor stays alive');
  assert.equal(posted.length, 2); // 40 * 128 = 5120 samples = two full blocks, the rest waits
  assert.ok(posted.every((b) => b instanceof Float32Array && b.length === 2048));
  assert.ok(Math.abs(posted[0][0]) < 1e-6 && Math.abs(posted[0][2047] - 0.15) < 1e-6);
  assert.notEqual(posted[0], posted[1], 'each block is its own buffer');
  assert.equal(tap.process([[]]), true);
  assert.equal(tap.process([]), true);
  delete globalThis.AudioWorkletProcessor; delete globalThis.registerProcessor;
});

/* ------------------------------------------------------------------ 8. the Interview card */

test('Interview card: the same microphone sits under its answer box when speech is available, and is absent when not', async () => {
  const SESS = { id: 's1', status: 'open', topic: 'symptom timeline', case_ref: null, max_turns: 6, asked: 1, answered: 0,
    finish_reason: null, created: '2026-11-07T09:00:00+00:00', updated: '2026-11-07T09:00:00+00:00' };
  const Q = { id: 't1', session_id: 's1', idx: 0, question: 'What is the main symptom you want to track?', answer: null,
    source: 'ai', model: 'synthetic', asked_at: '2026-11-07T09:00:00+00:00', answered_at: null };
  const mountWith = async (speech) => {
    installDom();
    const env = makeEnv();
    const saved = { navigator: globalThis.navigator, AudioContext: globalThis.AudioContext, AudioWorkletNode: globalThis.AudioWorkletNode, isSecureContext: globalThis.isSecureContext };
    // the page uses the browser's own globals; give it this fake browser for the mount
    if (speech !== 'no-browser') {
      Object.defineProperty(globalThis, 'navigator', { value: env.navigator, configurable: true, writable: true });
      globalThis.AudioContext = env.AudioContext; globalThis.AudioWorkletNode = env.AudioWorkletNode; globalThis.isSecureContext = true;
    }
    const calls = [];
    const api = async (p, opts = {}) => {
      calls.push(p);
      if (p === '/api/interview/summary') return { sessions: 1, open: 1, in_progress: 0, awaiting_review: 0, closed: 0, questions_answered: 0 };
      if (p === '/api/interview/sessions') return { sessions: [{ id: 's1', status: 'open', topic: 'symptom timeline', answered: 0, updated: SESS.updated }], count: 1 };
      if (p === '/api/interview/sessions/s1') return { session: SESS, turns: [Q], pending: Q, reviews: [] };
      if (p === '/api/case/cases') return { cases: [] };
      if (p === VOICE_URL) return { asr: speech === 'on' ? { available: true, reason: null } : { available: false, reason: 'not_configured' }, retention: { allowed: false }, limits: { max_audio_s: 20 } };
      if (p === TRANSCRIBE_URL) return { outcome: 'ok', text: WORDS, kept: false };
      throw new Error(`unexpected ${p} ${opts.method || ''}`);
    };
    const page = (await import('../../static/lanes/interview/page.js')).default;
    const target = new StubNode('div');
    await page.mount(target, { api, nav: () => {}, user: { role: 'member', display_name: 'Syn Tester' }, route: 'lane', params: {} });
    await flush();
    const restore = () => {
      page.unmount();
      Object.defineProperty(globalThis, 'navigator', { value: saved.navigator, configurable: true, writable: true });
      globalThis.AudioContext = saved.AudioContext; globalThis.AudioWorkletNode = saved.AudioWorkletNode; globalThis.isSecureContext = saved.isSecureContext;
    };
    return { target, calls, env, restore };
  };

  const on = await mountWith('on');
  try {
    const answer = on.target.querySelector('.iv-answer');
    const btn = on.target.querySelector('.iv-mic .onb-mic-btn');
    assert.ok(answer && btn, 'a microphone under the answer box');
    assert.equal(on.target.querySelector('.iv-mic .onb-mic-privacy').textContent, COPY.privacy);
    btn.click(); await flush();
    on.env.blocks(0.2, 900);
    btn.click(); await flush();
    assert.equal(answer.value, WORDS, 'the words are in the Interview answer box, not sent');
    assert.equal(on.calls.filter((p) => p.endsWith('/turn')).length, 0);
    assert.equal(on.target.querySelector('.iv-question .btn-primary').disabled, false, 'Send answer is enabled once there are words');
  } finally { on.restore(); }
  assert.equal(on.env.tracks[0].stopped, true, 'leaving the card lets the microphone go');

  const off = await mountWith('off');
  try {
    assert.ok(off.target.querySelector('.iv-answer'));
    assert.equal(off.target.querySelector('.onb-mic-btn'), null);
    assert.doesNotMatch(off.target.textContent, /mic|voice|speech/i);
  } finally { off.restore(); }

  const none = await mountWith('no-browser');
  try {
    assert.equal(none.target.querySelector('.onb-mic-btn'), null);
    assert.equal(none.calls.includes(VOICE_URL), false, 'a browser that cannot record is not asked about');
  } finally { none.restore(); }
});
