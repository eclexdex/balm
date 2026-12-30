/* BALM microphone: speak an answer, see the words in the answer box, change them, send.
 *
 * Used by the onboarding interview (onboard_consult.js) and the Interview card. The page
 * records in the browser, sends ONE uncompressed WAV (mono, 16 kHz, 16-bit) to BALM's own
 * route, and puts the words that come back into the answer box. It never sends the answer:
 * the person reads the words, changes them if they want, and presses Send.
 *
 *   GET  /api/onboard/voice       is speech set up on this server, and may this person use it
 *   POST /api/onboard/transcribe  {audio_b64, sample_rate, retain_audio?} -> {outcome, text, kept}
 *
 * Rules this file keeps (pinned by tests/js/onboard_mic.test.js):
 *  - No microphone button unless the server says speech is available AND this browser can
 *    record here. Not set up: nothing is shown. Set up but not usable for this person right
 *    now: one quiet line that typing works. Never a button that cannot work.
 *  - The recording goes to this BALM server and nowhere else. The browser's own speech
 *    recognition (which sends audio to the browser's vendor) is never used.
 *  - The page says whether the recording is kept, from the server's own retention setting.
 *  - The microphone is open only while a recording is being made, and is released after
 *    every one. A recording stops by itself before the server's length limit.
 *  - Typing keeps working the whole time: the words are added after what is in the box.
 *  - No innerHTML, no inline style, no storage, no direct network: all requests go through
 *    the kit api() (same origin, CSRF).
 */
import { api as kitApi, h as kitH } from '../kit/balm.js';

export const SAMPLE_RATE = 16000;
export const MIN_CLIP_MS = 250;        // shorter is a slip of the finger: never sent
export const DEFAULT_MAX_S = 20;       // the server's limit when it does not say
export const STOP_MARGIN_MS = 500;     // stop this long before the server's limit
export const QUIET_RMS = 0.008;        // a whole clip below this: nothing was heard
export const NO_SPEECH_MS = 8000;      // stop listening when nothing at all is heard this long
export const SLOW_MS = 6000;           // say "still working" after this long
export const GIVE_UP_MS = 45000;       // stop waiting for the words after this long
export const WORKLET_URL = '/static/shell/onboard_mic_worklet.js';
export const CSS_URL = '/static/shell/onboard.css';
export const VOICE_URL = '/api/onboard/voice';
export const TRANSCRIBE_URL = '/api/onboard/transcribe';

/* ------------------------------------------------------------------ audio helpers (pure) */

export function rms(samples) {
  if (!samples || !samples.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return Math.sqrt(sum / samples.length);
}

/** Box-filter downsample (speech-grade) from inRate to outRate. */
export function downsample(samples, inRate, outRate = SAMPLE_RATE) {
  if (inRate === outRate) return Float32Array.from(samples);
  if (!(inRate > outRate)) throw new RangeError('downsample: inRate must be above outRate');
  const ratio = inRate / outRate;
  const n = Math.floor(samples.length / ratio);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const a = Math.floor(i * ratio);
    const b = Math.min(samples.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = a; j < b; j++) sum += samples[j];
    out[i] = b > a ? sum / (b - a) : 0;
  }
  return out;
}

/** 16-bit mono PCM WAV bytes (what the server's parse_wav accepts). */
export function encodeWav(samples, sampleRate = SAMPLE_RATE) {
  const n = samples.length;
  const buf = new ArrayBuffer(44 + n * 2);
  const v = new DataView(buf);
  const tag = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
  tag(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); tag(8, 'WAVE');
  tag(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  tag(36, 'data'); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    const x = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return new Uint8Array(buf);
}

export function toBase64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return globalThis.btoa(s);
}

export function concatFrames(frames) {
  let n = 0;
  for (const f of frames) n += f.length;
  const out = new Float32Array(n);
  let o = 0;
  for (const f of frames) { out.set(f, o); o += f.length; }
  return out;
}

/** The recording as {wav, rate}: 16 kHz when the microphone ran at 16 kHz or above, else the
 *  microphone's own rate (the server takes 8 to 48 kHz and is told which). */
export function clipToWav(frames, rate) {
  const all = concatFrames(frames);
  const out = rate > SAMPLE_RATE ? SAMPLE_RATE : rate;
  return { wav: encodeWav(rate > SAMPLE_RATE ? downsample(all, rate, SAMPLE_RATE) : all, out), rate: out };
}

/* ------------------------------------------------------------------ capability checks */

/** Can THIS page use a mic at all? {ok, reason}. Never prompts the person. */
export function micSupport(env = globalThis) {
  if (env.isSecureContext === false) return { ok: false, reason: 'insecure' };
  const nav = env.navigator;
  if (!nav || !nav.mediaDevices || typeof nav.mediaDevices.getUserMedia !== 'function') return { ok: false, reason: 'no_mic_api' };
  const doc = env.document;
  const pol = doc && (doc.permissionsPolicy || doc.featurePolicy);
  if (pol && typeof pol.allowsFeature === 'function' && !pol.allowsFeature('microphone')) return { ok: false, reason: 'policy_blocked' };
  if (typeof (env.AudioContext || env.webkitAudioContext) !== 'function') return { ok: false, reason: 'no_audio' };
  return { ok: true, reason: null };
}

/** getUserMedia rejection -> reason code. */
export function micErrorReason(err) {
  const name = err && err.name ? String(err.name) : '';
  const msg = err && err.message ? String(err.message).toLowerCase() : '';
  if (msg.includes('policy')) return 'policy_blocked';
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') return 'denied';
  if (name === 'SecurityError') return 'policy_blocked';
  if (name === 'NotFoundError' || name === 'OverconstrainedError' || name === 'DevicesNotFoundError') return 'no_device';
  if (name === 'NotReadableError' || name === 'TrackStartError' || name === 'AbortError') return 'busy';
  return 'error';
}

/** A failed transcribe request -> reason code (see COPY.reasons). */
export function voiceReasonFromError(err) {
  if (!err) return null;
  if (err.code === 'consent_required') return 'consent_required';
  if (err.code === 'rate_limited') return 'rate_limited';
  if (err.code === 'too_large') return 'too_large';
  if (err.code === 'network') return 'network';
  const m = /^voice_unavailable:([a-z_]+)$/.exec(String(err.message || ''));
  return m ? m[1] : (err.code === 'ai_unavailable' ? 'unreachable' : null);
}

/* ------------------------------------------------------------------ copy (4th grade) */

export const COPY = Object.freeze({
  speak: 'Speak your answer',
  stop: 'I am done talking',
  cancel: 'Cancel',
  group: 'Speak your answer',
  starting: 'Getting your mic ready.',
  listening: 'Listening. Press the button again when you are done.',
  working: 'Turning your voice into words.',
  slow: 'Still working. This can take a little while.',
  added: 'Your words are in the box. You can change them. Then press Send.',
  addedAtLimit: 'I had to stop there. Your words so far are in the box. Press the mic to add more.',
  full: 'The box is full. I had to leave out the rest.',
  nothing: 'I did not hear you. Check your mic and try again. Or type.',
  unclear: 'I could not make out the words. Try again, or type.',
  tooShort: 'That was too short. Press the button, talk, then press it again.',
  cancelled: 'I stopped. Nothing was sent.',
  dropped: 'I stopped. No words were added.',
  wasKept: 'This clip was kept in your BALM.',
  privacy: 'Your voice goes to this BALM server. It goes no place else. It is not kept.',
  privacyKeepOff: 'Your voice goes to this BALM server. It goes no place else. It is not kept if you leave the box clear.',
  privacyKeepOn: 'Your voice goes to this BALM server. It goes no place else. Each clip will be kept in your BALM.',
  keepLabel: 'Keep my voice clips in my BALM',
  quietDown: 'Speech is not working right now. You can type.',
  reasons: Object.freeze({
    denied: 'The browser did not let BALM use the mic. You can type. To talk, say yes to the mic for this site, then press the button again.',
    no_device: 'We could not find a mic. You can type.',
    busy: 'Your mic is in use by another app. You can type.',
    policy_blocked: 'The mic is turned off on this page. You can type.',
    no_mic_api: 'This browser can not use a mic here. You can type.',
    insecure: 'This page is not safe for a mic. You can type.',
    no_audio: 'This browser can not record sound here. You can type.',
    consent_required: 'To speak your answers, BALM needs your OK. You can give it in Account, under Consents. You can type now.',
    not_configured: 'Speech is not set up on this BALM. You can type.',
    unreachable: 'Speech is not working right now. You can type.',
    not_local: 'Speech is turned off. You can type.',
    not_allowlisted: 'Speech is turned off. You can type.',
    bad_reply: 'Speech is not working right now. You can type.',
    engine_busy: 'Speech is busy right now. Try again in a bit, or type.',
    rate_limited: 'Speech needs a short rest. Please type for now.',
    too_large: 'That was too long. Try a shorter one, or type.',
    network: 'We can not reach BALM right now. You can type and try again.',
    slow: 'This is taking too long. Please type.',
    error: 'Speech stopped working. You can type.',
  }),
});

export function reasonText(reason) {
  return COPY.reasons[reason] || COPY.reasons.error;
}

/* Reasons after which the button would only fail again on this page: it is taken away and
 * the line stays. Anything else (busy engine, a slip, a long clip) can simply be tried again. */
const GONE = new Set(['consent_required', 'not_configured', 'unreachable', 'not_local', 'not_allowlisted',
  'bad_reply', 'policy_blocked', 'no_mic_api', 'insecure', 'no_audio', 'slow', 'error']);

/* ------------------------------------------------------------------ is speech usable here */

/** {show, line, reason, limits, retention}. `show`: offer the button. `line`: one quiet
 *  sentence to show instead (null = say nothing at all about a microphone). Never prompts. */
export async function probeSpeech(api = kitApi, env = globalThis) {
  const sup = micSupport(env);
  if (!sup.ok) return { show: false, line: null, reason: sup.reason };
  let cap;
  try { cap = await api(VOICE_URL); } catch { return { show: false, line: null, reason: 'error' }; }
  const asr = cap && cap.asr;
  if (asr && asr.available === true) {
    return { show: true, line: null, reason: null, limits: cap.limits || {}, retention: cap.retention || {} };
  }
  const reason = (asr && asr.reason) || 'error';
  if (reason === 'not_configured' || reason === 'error') return { show: false, line: null, reason };
  return { show: false, line: reason === 'consent_required' ? COPY.reasons.consent_required : COPY.quietDown, reason };
}

export function ensureCss(env = globalThis) {
  const doc = env.document;
  if (!doc || !doc.head || typeof doc.createElement !== 'function') return;
  if (typeof doc.getElementById === 'function' && doc.getElementById('onboard-css')) return;
  const link = doc.createElement('link');
  link.setAttribute('id', 'onboard-css');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_URL);
  doc.head.appendChild(link);
}

/* ------------------------------------------------------------------ the microphone */

/** createMic({api, h, env, input, limits, retention, onInsert}) -> controller.
 *  `input` is the answer box (textarea or input) the words go into. */
export function createMic(opts = {}) {
  const api = opts.api || kitApi;
  const h = opts.h || kitH;
  const env = opts.env || globalThis;
  const input = opts.input;
  const maxS = Number(opts.limits && opts.limits.max_audio_s) > 0 ? Number(opts.limits.max_audio_s) : DEFAULT_MAX_S;
  const maxMs = Math.max(1000, maxS * 1000 - STOP_MARGIN_MS);
  const privateZed = opts.interviewSpeech === 'socii-v1';
  const mayKeep = !privateZed && !!(opts.retention && opts.retention.allowed === true);
  const later = env.setTimeout ? env.setTimeout.bind(env) : setTimeout;
  const never = env.clearTimeout ? env.clearTimeout.bind(env) : clearTimeout;

  const s = { state: 'idle', dead: false, gone: false, run: 0, slowTimer: null, giveUpTimer: null, lastSecond: -1 };
  const media = { ctx: null, stream: null, nodes: [], tap: null, frames: [], ms: 0, peak: 0, rate: SAMPLE_RATE };

  const uid = Math.random().toString(36).slice(2, 8);
  const statusId = `onb-mic-status-${uid}`;
  const privacyId = `onb-mic-privacy-${uid}`;
  const keepId = `onb-mic-keep-${uid}`;
  const btn = h('button', { class: 'btn resin-o onb-mic-btn', type: 'button', 'aria-pressed': 'false', 'aria-describedby': `${privacyId} ${statusId}` }, COPY.speak);
  const cancelBtn = h('button', { class: 'btn quiet onb-mic-cancel', type: 'button', hidden: true }, COPY.cancel);
  const clock = h('span', { class: 'onb-mic-clock', 'aria-hidden': 'true' });
  const status = h('p', { class: 'onb-mic-status', id: statusId, role: 'status', 'aria-live': 'polite' });
  const privacy = h('p', { class: 'muted onb-mic-privacy', id: privacyId });
  const keepBox = mayKeep ? h('input', { type: 'checkbox', id: keepId, class: 'onb-mic-keep-box' }) : null;
  const keep = mayKeep ? h('label', { class: 'onb-mic-keep', for: keepId }, keepBox, h('span', null, COPY.keepLabel)) : null;
  const node = h('div', { class: 'onb-mic', role: 'group', 'aria-label': COPY.group, 'data-mic-state': 'idle' },
    h('div', { class: 'cluster onb-mic-row' }, btn, cancelBtn, clock), status, privacy, keep);

  function setHidden(n, hidden) { if (hidden) n.setAttribute('hidden', ''); else n.removeAttribute('hidden'); }
  function setDisabled(n, off) { if (off) n.setAttribute('disabled', ''); else n.removeAttribute('disabled'); }
  function say(text) { status.textContent = String(text || ''); }
  function keeping() { return !!(keepBox && keepBox.checked); }

  function render() {
    node.setAttribute('data-mic-state', s.state);
    btn.textContent = s.state === 'recording' ? COPY.stop : COPY.speak;
    btn.setAttribute('aria-pressed', s.state === 'recording' ? 'true' : 'false');
    // aria-disabled, never the disabled attribute: a disabled button drops keyboard focus,
    // and a person who started with Enter could then not press again to stop.
    if (s.state === 'starting' || s.state === 'working') btn.setAttribute('aria-disabled', 'true');
    else btn.removeAttribute('aria-disabled');
    setHidden(btn, s.gone);
    setHidden(cancelBtn, s.gone || !(s.state === 'recording' || s.state === 'working'));
    if (s.state !== 'recording') clock.textContent = '';
    privacy.textContent = privateZed
      ? 'When recording stops, BALM sends this clip to the voice host on the protected SOCII network for transcription. The voice host does not keep the audio or transcript. Review the words before sending your answer.'
      : !mayKeep ? COPY.privacy : (keeping() ? COPY.privacyKeepOn : COPY.privacyKeepOff);
    setHidden(privacy, s.gone);
    if (keep) { setHidden(keep, s.gone); setDisabled(keepBox, s.state !== 'idle'); }
  }

  function setState(state, text) {
    s.state = state;
    if (text !== undefined) say(text);
    render();
    if (typeof opts.onState === 'function') opts.onState(state);
  }

  /* ---------- the microphone itself: opened for one recording, then let go ---------- */
  function release() {
    if (media.tap) {
      try { media.tap.removeEventListener('audioprocess', onScript); } catch { /* not that kind */ }
      if (media.tap.port) { try { media.tap.port.removeEventListener('message', onPort); } catch { /* gone */ } }
    }
    for (const n of media.nodes) { try { n.disconnect(); } catch { /* already gone */ } }
    media.nodes = []; media.tap = null;
    if (media.stream) { for (const t of media.stream.getTracks()) { try { t.stop(); } catch { /* gone */ } } }
    media.stream = null;
    if (media.ctx && typeof media.ctx.close === 'function') { try { const p = media.ctx.close(); if (p && p.catch) p.catch(() => {}); } catch { /* gone */ } }
    media.ctx = null;
  }

  function onFrame(frame) {
    if (s.state !== 'recording' || !frame || !frame.length) return;
    media.frames.push(frame);
    media.ms += (frame.length / media.rate) * 1000;
    const level = rms(frame);
    if (level > media.peak) media.peak = level;
    const second = Math.floor(media.ms / 1000);
    if (second !== s.lastSecond) { s.lastSecond = second; clock.textContent = `0:${String(second).padStart(2, '0')}`; }
    if (media.ms >= maxMs) finish('limit');
    else if (media.peak < QUIET_RMS && media.ms >= NO_SPEECH_MS) finish('quiet');
  }
  function onScript(ev) { onFrame(Float32Array.from(ev.inputBuffer.getChannelData(0))); }
  function onPort(ev) { onFrame(ev.data instanceof Float32Array ? ev.data : Float32Array.from(ev.data || [])); }

  async function open() {
    const AC = env.AudioContext || env.webkitAudioContext;
    try { media.ctx = new AC({ sampleRate: SAMPLE_RATE }); } catch { media.ctx = new AC(); }
    if (typeof media.ctx.resume === 'function') await media.ctx.resume();
    media.stream = await env.navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    const ctx = media.ctx;
    media.rate = ctx.sampleRate || SAMPLE_RATE;
    const src = ctx.createMediaStreamSource(media.stream);
    const mute = ctx.createGain();
    mute.gain.value = 0;
    let tap = null;
    // AudioWorklet first (off the page's thread); the older ScriptProcessor where it is missing.
    if (ctx.audioWorklet && typeof ctx.audioWorklet.addModule === 'function' && typeof env.AudioWorkletNode === 'function') {
      try {
        await ctx.audioWorklet.addModule(WORKLET_URL);
        tap = new env.AudioWorkletNode(ctx, 'balm-mic');
        tap.port.addEventListener('message', onPort);
        if (typeof tap.port.start === 'function') tap.port.start();
      } catch { tap = null; }
    }
    if (!tap) {
      tap = ctx.createScriptProcessor(2048, 1, 1);
      tap.addEventListener('audioprocess', onScript);
    }
    src.connect(tap); tap.connect(mute); mute.connect(ctx.destination);
    media.nodes = [src, tap, mute];
    media.tap = tap;
  }

  /* ---------- one recording ---------- */
  async function start() {
    if (s.dead || s.gone || s.state !== 'idle') return false;
    const run = ++s.run;
    media.frames = []; media.ms = 0; media.peak = 0; s.lastSecond = -1;
    setState('starting', COPY.starting);
    try { await open(); } catch (e) {
      release();
      if (run !== s.run || s.dead) return false;
      // a rejection from getUserMedia has a name; anything else is this browser's audio
      fail(e && e.name ? micErrorReason(e) : 'no_audio');
      return false;
    }
    if (run !== s.run || s.dead) { release(); return false; }
    setState('recording', COPY.listening);
    return true;
  }

  function stopTimers() {
    if (s.slowTimer) never(s.slowTimer);
    if (s.giveUpTimer) never(s.giveUpTimer);
    s.slowTimer = null; s.giveUpTimer = null;
  }

  function fail(reason) {
    stopTimers();
    if (GONE.has(reason)) s.gone = true;
    setState('idle', reasonText(reason));
    if (input && typeof input.focus === 'function') input.focus();
  }

  function insert(text) {
    const current = String(input.value || '');
    const max = Number(input.getAttribute && input.getAttribute('maxlength')) || 0;
    let next = current && !/\s$/.test(current) ? `${current} ${text}` : current + text;
    const cut = max > 0 && next.length > max;
    if (cut) next = next.slice(0, max);
    input.value = next;
    if (typeof input.dispatchEvent === 'function' && typeof env.Event === 'function') {
      try { input.dispatchEvent(new env.Event('input', { bubbles: true })); } catch { /* old engines */ }
    }
    if (typeof opts.onInsert === 'function') opts.onInsert(text, next);
    if (typeof input.focus === 'function') input.focus();
    if (typeof input.setSelectionRange === 'function') { try { input.setSelectionRange(next.length, next.length); } catch { /* not a text box */ } }
    return cut;
  }

  async function finish(why) {
    if (s.state !== 'recording') return null;
    const { frames, ms, peak, rate } = media;
    media.frames = [];
    release();
    if (ms < MIN_CLIP_MS) { setState('idle', COPY.tooShort); return null; }
    if (peak < QUIET_RMS) { setState('idle', COPY.nothing); return null; }
    const run = ++s.run;
    const clip = clipToWav(frames, rate);
    setState('working', COPY.working);
    s.slowTimer = later(() => { if (run === s.run && s.state === 'working') say(COPY.slow); }, SLOW_MS);
    s.giveUpTimer = later(() => { if (run === s.run && s.state === 'working') { s.run++; fail('slow'); } }, GIVE_UP_MS);
    const body = { audio_b64: toBase64(clip.wav), sample_rate: clip.rate };
    if (keeping()) body.retain_audio = true;
    let d;
    try { d = await api(TRANSCRIBE_URL, { method: 'POST', body }); } catch (e) {
      if (run !== s.run || s.dead) return null; // cancelled or given up meanwhile
      fail(voiceReasonFromError(e) || 'error');
      return null;
    }
    if (run !== s.run || s.dead) return null;
    stopTimers();
    const text = d && d.outcome === 'ok' && typeof d.text === 'string' ? d.text.trim() : '';
    if (!text) { setState('idle', COPY.unclear); return null; }
    const cut = insert(text);
    setState('idle', [cut ? COPY.full : (why === 'limit' ? COPY.addedAtLimit : COPY.added), d.kept === true ? COPY.wasKept : ''].filter(Boolean).join(' '));
    return text;
  }

  /** Stop without sending anything (also drops words that are still on their way). */
  function cancel(quiet = false) {
    if (s.state === 'idle') return;
    // While it listens nothing has left the page. Once the clip is on its way it has been
    // sent: stopping then only keeps the words out of the box, and the line says so.
    const sent = s.state === 'working';
    s.run++;
    stopTimers();
    media.frames = [];
    release();
    setState('idle', quiet ? '' : (sent ? COPY.dropped : COPY.cancelled));
  }

  function toggle() {
    if (s.state === 'recording') return finish('manual');
    if (s.state === 'idle') return start();
    return null;
  }

  btn.addEventListener('click', () => { toggle(); });
  cancelBtn.addEventListener('click', () => { cancel(); if (!s.dead && typeof btn.focus === 'function') btn.focus(); });
  if (keepBox) keepBox.addEventListener('change', render);
  node.addEventListener('keydown', (e) => {
    if (e && e.key === 'Escape' && (s.state === 'recording' || s.state === 'working')) cancel();
  });
  render();

  return {
    node, start, toggle, cancel,
    stop: () => finish('manual'),
    destroy() { s.dead = true; s.run++; stopTimers(); media.frames = []; release(); if (node.parentNode) node.parentNode.removeChild(node); },
    feed: onFrame, // tests: hand the recorder a block of samples
    get state() { return s.state; },
    get gone() { return s.gone; },
    get recording() { return s.state === 'recording' || s.state === 'starting'; },
    get elements() { return { node, btn, cancelBtn, clock, status, privacy, keep, keepBox }; },
  };
}

/** mountMic(slot, {api, h, env, input, onInsert, found}) -> {ready, mic, cancel(), destroy()}.
 *  Asks the server once (or uses `found`, an earlier probeSpeech() result or promise), then
 *  puts the button, one quiet line, or nothing into `slot`. */
export function mountMic(slot, opts = {}) {
  const h = opts.h || kitH;
  const api = opts.api || kitApi;
  const env = opts.env || globalThis;
  let mic = null;
  let dead = false;
  const ready = Promise.resolve(opts.found || probeSpeech(api, env)).then((found) => {
    if (dead) return found;
    if (found.show) {
      ensureCss(env);
      mic = createMic({ ...opts, api, h, env, limits: found.limits, retention: found.retention });
      slot.replaceChildren(mic.node);
    } else if (found.line) {
      ensureCss(env);
      slot.replaceChildren(h('p', { class: 'muted onb-mic-quiet' }, found.line));
    } else slot.replaceChildren();
    return found;
  });
  return {
    ready,
    get mic() { return mic; },
    get recording() { return !!(mic && mic.recording); },
    cancel(quiet = true) { if (mic) mic.cancel(quiet); },
    destroy() { dead = true; if (mic) mic.destroy(); mic = null; slot.replaceChildren(); },
  };
}
