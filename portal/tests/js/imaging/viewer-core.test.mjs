/* Viewer core: cache keys (F1), keyboard gating (F2), cine gate (F4),
 * measurement math, frame mapping, compare pairing, presets, debouncer. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  clampFps, seriesFps, canCine, normalizeSeries, normalizeStudies,
  frameIndexMap, seriesFrames, frameCacheKey, viewTransform, imageToScreen,
  screenToImage, zoomAt, syncIndex, lengthMm, formatMm, keyAction,
  allowedAction, presetsFor, fullWindow, makeDebouncer, pairSeries,
  IDENTITY_8BIT_WL,
  modalityName, bodyPartName, studyTitle, seriesName, imagesLabel, presetLabel,
  plainError, jobErrorText, consentText, compressionName, uploadSummary,
  findingImageRef, AI_DOWN_TEXT, AI_SLOW_TEXT, AI_CUT_TEXT,
} from '../../../static/lanes/imaging/viewer-core.js';

// ---------------------------------------------------------------- F4 cine gate
test('canCine: false for null, single frame, or unloaded series', () => {
  assert.equal(canCine(null), false);
  assert.equal(canCine({ frames: 1 }), false);
  assert.equal(canCine({ frames: 0 }), false);
  assert.equal(canCine({ frames: 'x' }), false);
  assert.equal(canCine({ frames: 2 }), true);
  assert.equal(canCine({ frames: 30 }), true);
});

test('clampFps bounds and defaults; seriesFps prefers fps then frame_time_ms', () => {
  assert.equal(clampFps(2), 4);
  assert.equal(clampFps(1000), 60);
  assert.equal(clampFps('junk'), 12);
  assert.equal(seriesFps({ fps: 25 }), 25);
  assert.equal(seriesFps({ frame_time_ms: 40 }), 25);
  assert.equal(seriesFps({}), 12);
});

// ---------------------------------------------------------------- F1 cache keys
test('frameCacheKey binds series AND instance AND frame', () => {
  const a = frameCacheKey('se-1', 'in-1', 0);
  const b = frameCacheKey('se-2', 'in-1', 0);
  const c = frameCacheKey('se-1', 'in-2', 0);
  const d = frameCacheKey('se-1', 'in-1', 1);
  assert.equal(new Set([a, b, c, d]).size, 4, 'every distinct tuple must be a distinct key');
  assert.equal(a, 'se-1|in-1|0');
});

test('a stale cross-series fetch can never satisfy a new series key (F1)', () => {
  const cache = new Map();
  const sidA = 'se-then', sidB = 'se-now';
  // fetch starts under series A but resolves after the switch to series B:
  const keyAtFetchTime = frameCacheKey(sidA, 'in-x', 3);
  cache.set(keyAtFetchTime, { anatomy: 'THEN' });
  // the new series only ever asks for keys under its own id:
  const wanted = frameCacheKey(sidB, 'in-x', 3);
  assert.equal(cache.has(wanted), false, 'cache must not contain the new key');
  assert.equal(cache.get(keyAtFetchTime).anatomy, 'THEN', 'old entry stays labelled THEN');
});

// ---------------------------------------------------------------- frame mapping
test('frameIndexMap walks multi-frame instances in order', () => {
  const insts = [{ id: 'i1', frames: 5 }, { id: 'i2', frames: 1 }, { id: 'i3', frames: 3 }];
  assert.deepEqual(frameIndexMap(insts, 0), { instanceId: 'i1', frame: 0 });
  assert.deepEqual(frameIndexMap(insts, 4), { instanceId: 'i1', frame: 4 });
  assert.deepEqual(frameIndexMap(insts, 5), { instanceId: 'i2', frame: 0 });
  assert.deepEqual(frameIndexMap(insts, 6), { instanceId: 'i3', frame: 0 });
  assert.deepEqual(frameIndexMap(insts, 99), { instanceId: 'i3', frame: 2 });
  assert.deepEqual(frameIndexMap(insts, -5), { instanceId: 'i1', frame: 0 });
});

test('seriesFrames totals the flattened scroll length', () => {
  assert.equal(seriesFrames([{ id: 'a', frames: 5 }, { id: 'b', frames: 3 }]), 8);
  assert.equal(seriesFrames([]), 0);
});

// ---------------------------------------------------------------- geometry
test('viewTransform fits, zooms and pans correctly', () => {
  const t = viewTransform(100, 50, 200, 100);               // min(200/100, 100/50) = 2
  assert.equal(t.scale, 2);
  const t2 = viewTransform(100, 50, 200, 100, 0.5);         // zoom half
  assert.equal(t2.scale, 1);
  const t3 = viewTransform(100, 100, 200, 100, 1, 10, -5);  // square in wide view
  assert.ok(Math.abs(t3.scale - 1) < 1e-9);
  assert.equal(t3.ox, 50 + 10); assert.equal(t3.oy, -5);
});

test('imageToScreen and screenToImage are inverses', () => {
  const t = viewTransform(64, 64, 320, 200, 1.7, 13, -9);
  const [sx, sy] = imageToScreen(t, 12, 34);
  const [ix, iy] = screenToImage(t, sx, sy);
  assert.ok(Math.abs(ix - 12) < 1e-9 && Math.abs(iy - 34) < 1e-9);
});

test('zoomAt anchors the point under the cursor', () => {
  const state = { zoom: 1, panX: 0, panY: 0 };
  const img = { w: 100, h: 100 }, view = { w: 200, h: 200 };
  const t0 = viewTransform(img.w, img.h, view.w, view.h, state.zoom, state.panX, state.panY);
  const [ix, iy] = screenToImage(t0, 130, 150);
  const z = zoomAt(state, img, view, 2.0, 130, 150);
  assert.equal(z.zoom, 2.0);
  const t1 = viewTransform(img.w, img.h, view.w, view.h, z.zoom, z.panX, z.panY);
  const [ix2, iy2] = screenToImage(t1, 130, 150);
  assert.ok(Math.abs(ix2 - ix) < 1e-6 && Math.abs(iy2 - iy) < 1e-6);
  assert.deepEqual(zoomAt({ zoom: 1 }, img, view, 99, 0, 0).zoom, 16, 'capped at max');
});

test('syncIndex maps proportionally between different lengths', () => {
  assert.equal(syncIndex(0, 12, 24), 0);
  assert.equal(syncIndex(11, 12, 24), 23);
  assert.equal(syncIndex(23, 24, 12), 11);
  assert.equal(syncIndex(3, 12, 1), 0);
  assert.equal(syncIndex(3, 1, 12), 0);
});

// ---------------------------------------------------------------- measurements
test('lengthMm uses PixelSpacing [row, col] in the right axes', () => {
  const spacing = [0.5, 2.0];                               // 0.5 mm between rows, 2.0 between cols
  // pure horizontal 3 px -> 6 mm
  assert.ok(Math.abs(lengthMm([10, 10], [13, 10], spacing) - 6.0) < 1e-9);
  // pure vertical 4 px -> 2 mm
  assert.ok(Math.abs(lengthMm([10, 10], [10, 14], spacing) - 2.0) < 1e-9);
  // 3-4-5 triangle: dx=3col*2=6, dy=4row*0.5=2 -> hypot(6,2)=sqrt(40)
  assert.ok(Math.abs(lengthMm([0, 0], [3, 4], spacing) - Math.sqrt(40)) < 1e-9);
});

test('lengthMm refuses to invent millimetres without spacing', () => {
  assert.equal(lengthMm([0, 0], [5, 5], null), null);
  assert.equal(lengthMm([0, 0], [5, 5], [0, 1]), null);
  assert.equal(lengthMm([0, 0], [5, 5], 'x'), null);
  assert.equal(lengthMm(null, [1, 1], [1, 1]), null);
  assert.equal(lengthMm([0, 0], [NaN, 1], [1, 1]), null);
});

test('formatMm renders one decimal and blanks unknown', () => {
  assert.equal(formatMm(12.34), '12.3 mm');
  assert.equal(formatMm(0.04), '0.0 mm');
  assert.equal(formatMm(null), '');
});

// ---------------------------------------------------------------- F2 keyboard
test('keyAction maps the full keyboard model', () => {
  assert.deepEqual(keyAction({ key: 'ArrowRight' }), { type: 'frame', delta: 1 });
  assert.deepEqual(keyAction({ key: 'ArrowLeft' }), { type: 'frame', delta: -1 });
  assert.deepEqual(keyAction({ key: 'PageDown' }), { type: 'frame', delta: 10 });
  assert.deepEqual(keyAction({ key: 'Home' }), { type: 'frameTo', index: 0 });
  assert.deepEqual(keyAction({ key: ' ' }), { type: 'play' });
  assert.deepEqual(keyAction({ key: 'ArrowUp' }), { type: 'level', delta: -1 });
  assert.deepEqual(keyAction({ key: ']' }), { type: 'width', delta: 1 });
  assert.deepEqual(keyAction({ key: '[' }), { type: 'width', delta: -1 });
  assert.deepEqual(keyAction({ key: '+' }), { type: 'zoom', factor: 1.25 });
  assert.deepEqual(keyAction({ key: 'i' }), { type: 'invert' });
  assert.deepEqual(keyAction({ key: '0' }), { type: 'fit' });
  assert.deepEqual(keyAction({ key: 'ArrowUp', shiftKey: true }), { type: 'pan', dx: 0, dy: -24 });
});

test('keyAction ignores modifier chords and unknown keys', () => {
  assert.equal(keyAction({ key: 'ArrowRight', ctrlKey: true }), null);
  assert.equal(keyAction({ key: 'ArrowRight', metaKey: true }), null);
  assert.equal(keyAction({ key: 'ArrowRight', altKey: true }), null);
  assert.equal(keyAction({ key: 'q' }), null);
  assert.equal(keyAction(null), null);
});

test('allowedAction: nothing before load; no W/L before a window exists (F2)', () => {
  const unloaded = { series: null, wl: null };
  assert.equal(allowedAction(keyAction({ key: 'ArrowRight' }), unloaded), null);
  assert.equal(allowedAction(keyAction({ key: ' ' }), unloaded), null);
  const loadedNoWl = { series: { frames: 4 }, wl: null };
  assert.equal(allowedAction(keyAction({ key: 'ArrowUp' }), loadedNoWl), null);
  assert.equal(allowedAction(keyAction({ key: ']' }), loadedNoWl), null);
  assert.deepEqual(allowedAction(keyAction({ key: 'ArrowRight' }), loadedNoWl), { type: 'frame', delta: 1 });
  const withWl = { series: { frames: 4 }, wl: { center: 40, width: 400 } };
  assert.deepEqual(allowedAction(keyAction({ key: 'ArrowUp' }), withWl), { type: 'level', delta: -1 });
});

test('allowedAction: play refused for a 1-frame series unless already playing (F4)', () => {
  const single = { series: { frames: 1 }, wl: null, playing: false };
  assert.equal(allowedAction(keyAction({ key: ' ' }), single), null);
  const multi = { series: { frames: 6 }, wl: null, playing: false };
  assert.deepEqual(allowedAction(keyAction({ key: ' ' }), multi), { type: 'play' });
});

// ---------------------------------------------------------------- presets
test('presetsFor: stored/auto/full always; CT HU presets only when rescale known', () => {
  const series = { modality: 'CT', wl: { center: 40, width: 400 },
    presets: [{ id: 'ct-lung', label: 'Lung', center: -600, width: 1500 }] };
  const noHu = presetsFor(series, { raw: false, baseWL: IDENTITY_8BIT_WL });
  assert.deepEqual(noHu.map(p => p.id), ['stored', 'auto', 'full', 'contrast-high', 'contrast-soft']);
  const withHu = presetsFor(series, { raw: true, slope: 1, intercept: -1024, range: { min: 0, max: 4095 } });
  assert.deepEqual(withHu.map(p => p.id), ['stored', 'auto', 'full', 'contrast-high', 'contrast-soft', 'ct-lung']);
  assert.deepEqual(withHu[5].wl, { center: -600, width: 1500 });
  const mr = presetsFor({ modality: 'MR', wl: null, presets: [{ id: 'mr-t1', label: 'T1', center: 400, width: 800 }] }, null);
  assert.deepEqual(mr.map(p => p.id), ['auto', 'full', 'contrast-high', 'contrast-soft', 'mr-t1']);
});

test('fullWindow spans the rescaled data range', () => {
  const wl = fullWindow({ slope: 1, intercept: -1024, range: { min: 0, max: 4095 } });
  assert.ok(Math.abs(wl.center - 1024) < 1);               // (-1024+3071)/2 + .5
  assert.equal(wl.width, 4096);
  assert.deepEqual(fullWindow(null), IDENTITY_8BIT_WL);
});

// ---------------------------------------------------------------- normalizing
test('normalizeStudies drops entries without ids and never invents frames', () => {
  const out = normalizeStudies([
    { id: 'st-1', study_date: '2026-03-01', series: [
      { id: 'se-1', modality: 'ct', frame_count: 3, window: [40, 400],
        instances: [{ id: 'in-1', frames: 1 }, { id: 'in-2', frames: 2 }],
        pixel_spacing: [0.5, 0.7] },
      { modality: 'MR' },                                   // no id -> dropped
    ] },
    { study_uid: 'no-row-id' },                             // dropped
  ]);
  assert.equal(out.dropped, 2);
  assert.equal(out.studies.length, 1);
  const se = out.studies[0].series[0];
  assert.equal(se.modality, 'CT');
  assert.equal(se.frames, 3);
  assert.deepEqual(se.wl, { center: 40, width: 400 });
  assert.deepEqual(se.pixelSpacing, [0.5, 0.7]);
  assert.deepEqual(se.instances, [{ id: 'in-1', frames: 1 }, { id: 'in-2', frames: 2 }]);
});

test('normalizeSeries defaults instances to itself and sanitises spacing', () => {
  const se = normalizeSeries({ id: 'x', modality: 'US', frames: 5 }, 'st');
  assert.deepEqual(se.instances, [{ id: 'x', frames: 5 }]);
  assert.equal(normalizeSeries({ id: 'y', pixel_spacing: [0, 3] }).pixelSpacing, null);
  assert.equal(normalizeSeries(null), null);
});

// ---------------------------------------------------------------- compare
test('pairSeries matches modality+number first, never invents pairs', () => {
  const mk = (id, modality, n, frames) => normalizeSeries(
    { id, modality, series_number: n, frame_count: frames }, 's');
  const a = { series: [mk('a1', 'CT', 2, 10), mk('a2', 'MR', 1, 8)] };
  const b = { series: [mk('b1', 'CT', 2, 12), mk('b2', 'US', 1, 5)] };
  const { pairs, reason } = pairSeries(a, b);
  assert.equal(pairs.length, 1);                            // only the CT pair matches
  assert.equal(pairs[0].a.id, 'a1'); assert.equal(pairs[0].b.id, 'b1');
  const none = pairSeries({ series: [mk('a1', 'CT', 1, 4)] }, { series: [mk('b1', 'MR', 1, 4)] });
  assert.equal(none.pairs.length, 0);
  assert.ok(none.reason.length > 0);
  const empty = pairSeries({ series: [] }, b);
  assert.equal(empty.pairs.length, 0);
});

// ---------------------------------------------------------------- debouncer
test('makeDebouncer coalesces bursts into one trailing call with max-wait', () => {
  let now = 0, fired = [];
  const timers = [];
  const clock = { now: () => now, setTimeout: (f, ms) => { timers.push({ f, at: now + ms, dead: false }); return timers.length - 1; },
    clearTimeout: id => { if (id !== null && timers[id]) timers[id].dead = true; } };
  const runDue = () => {
    for (;;) {
      const due = timers.filter(t => !t.dead && t.at <= now).sort((a, b) => a.at - b.at);
      if (!due.length) return;
      due[0].dead = true;
      due[0].f();
    }
  };
  const d = makeDebouncer(v => fired.push(v), { wait: 100, maxWait: 300, clock });
  d.call(1); now = 50; d.call(2); now = 120; d.call(3);   // burst
  assert.equal(fired.length, 0, 'nothing fires during the burst');
  now = 219; runDue();                                     // trailing timer (t=220) not yet due
  assert.equal(fired.length, 0);
  now = 221; runDue();                                     // trailing edge fires with the LAST value
  assert.deepEqual(fired, [3]);
  assert.equal(d.pending(), false);
  // max-wait: once the burst is older than maxWait, the next call fires it
  d.call(5); now = 522; d.call(6);                          // 522 - 221 >= 300
  assert.deepEqual(fired, [3, 6], 'max-wait fires the LAST pending value');
  d.call(7); d.cancel();
  now = 1000; runDue();
  assert.deepEqual(fired, [3, 6], 'cancel drops the pending call');
  d.call(8); d.flush();
  assert.deepEqual(fired, [3, 6, 8], 'flush fires immediately');
});

// ---------------------------------------------------------------- W/L no refetch (F6)
test('setWL during a drag burst issues zero frame fetches (F6)', async () => {
  const fetched = [];
  const source = {
    async frame(seriesId, instanceId, frame) {
      fetched.push(`${seriesId}/${instanceId}/${frame}`);
      const n = 8 * 8;
      const samples = new Uint16Array(n);
      for (let i = 0; i < n; i++) samples[i] = (i * 257) % 65536;
      return { width: 8, height: 8, channels: 1, bitDepth: 16, samples, raw: true,
        color: false, baseWL: null, huKnown: true, range: { min: 0, max: 65535 },
        slope: 1, intercept: 0, invert: null, photometric: 'MONOCHROME2', fn: 'LINEAR' };
    },
  };
  const { Pane } = await import('../../../static/lanes/imaging/pane.js');
  const pane = new Pane({ canvas: null, source });
  const se = normalizeSeries({ id: 'se-1', modality: 'CT', frames: 2, window: [40, 400],
    instances: [{ id: 'in-1', frames: 2 }] }, 'st-1');
  await pane.setSeries(se);
  assert.equal(fetched.length, 1, 'only the first frame is fetched on load');
  for (let i = 0; i < 25; i++) pane.setWL({ center: 40 + i, width: 400 - i * 2 }, { interactive: true });
  assert.equal(fetched.length, 1, 'W/L dragging never refetches (F6)');
  assert.notEqual(pane.wl.center, 40);
  await pane.load(1);
  assert.equal(fetched.length, 2);
});

// ---------------------------------------------------------------- MONOCHROME1 (F5)
test('Pane presentation invert: per-frame photometric XOR user toggle (F5)', async () => {
  const { Pane } = await import('../../../static/lanes/imaging/pane.js');
  const source = {
    async frame() {
      const samples = new Uint16Array(64);
      return { width: 8, height: 8, channels: 1, bitDepth: 16, samples, raw: true,
        color: false, baseWL: null, huKnown: true, range: { min: 0, max: 0 },
        slope: 1, intercept: 0, fn: 'LINEAR' };
    },
  };
  const pane = new Pane({ canvas: null, source });
  const mono1 = normalizeSeries({ id: 'se-cr', modality: 'CR', frames: 1, photometric: 'MONOCHROME1',
    instances: [{ id: 'in-cr', frames: 1 }] }, 'st');
  await pane.setSeries(mono1);
  pane.setWL({ center: 128, width: 256 });
  // frame silent about photometric -> manifest wins
  assert.equal(pane.presentationInvert(pane.frame), true);
  pane.invert = true;                                       // user toggles -> flips back
  assert.equal(pane.presentationInvert(pane.frame), false);
  // frame that DECLARES MONOCHROME2 beats the manifest
  const declared = { ...pane.frame, invert: false, photometric: 'MONOCHROME2' };
  assert.equal(pane.presentationInvert(declared), true);    // user toggle still XORs
});


// ---------------------------------------------------------------- QA 2026-11-09: plain words
test('list payload: modality, counts and body part come from the server, never zeros', () => {
  const out = normalizeStudies([{ id: 'st-9', study_date: '2026-01-20', modalities: ['CR'],
    body_part: 'CHEST', series_count: 2, instance_count: 2, frame_count: 2, pending_drafts: 0 }]);
  const st = out.studies[0];
  assert.deepEqual(st.modalities, ['CR']);
  assert.equal(st.seriesCount, 2);
  assert.equal(st.frameCount, 2);
  assert.equal(st.bodyPart, 'CHEST');
  assert.equal(st.label, 'Chest X-ray');
});

test('a study is never titled by a UID tail or the word "Study"', () => {
  const st = normalizeStudies([{ id: 'st-1', study_uid: '1.2.840.99999.123456789012' }]).studies[0];
  assert.equal(st.label, 'Imaging study');
  assert.doesNotMatch(st.label, /\d{6}/);
  assert.equal(studyTitle({ modalities: ['MR'], bodyPart: 'HEAD' }), 'Head MRI');
  assert.equal(studyTitle({ modalities: ['US'], bodyPart: 'ABDOMEN' }), 'Abdomen ultrasound');
  assert.equal(studyTitle({ modalities: ['CT'], bodyPart: '' }), 'CT scan');
  assert.equal(studyTitle({ modalities: ['PT', 'CT'], bodyPart: 'WHOLEBODY' }), 'Whole body PET scan and CT scan');
  assert.equal(studyTitle({ modalities: ['OT'], bodyPart: 'KNEE' }), 'Knee images');
});

test('modality and body-part codes become everyday words', () => {
  assert.equal(modalityName('cr'), 'X-ray');
  assert.equal(modalityName('DX'), 'X-ray');
  assert.equal(modalityName('MR'), 'MRI');
  assert.equal(modalityName('ZZ'), 'Scan (ZZ)');
  assert.equal(modalityName(''), 'Other images');
  assert.equal(bodyPartName('LSPINE'), 'Lumbar spine');
  assert.equal(bodyPartName('L SPINE'), 'Lumbar spine');
  assert.equal(bodyPartName('ABDOMEN'), 'Abdomen');
  assert.equal(bodyPartName('  '), '');
});

test('a series is named by its description or "Series n", never a row id', () => {
  assert.equal(seriesName({ id: 'se_036e33467e99b9c5', desc: 'PA' }, 0), 'PA');
  assert.equal(seriesName({ id: 'se_036e33467e99b9c5', desc: '', seriesNumber: 2 }, 0), 'Series 2');
  assert.equal(seriesName({ id: 'se_036e33467e99b9c5', desc: '', seriesNumber: null }, 3), 'Series 4');
  assert.equal(imagesLabel(1), '1 image');
  assert.equal(imagesLabel(6), '6 images');
  assert.equal(presetLabel('Chest 350/1500'), 'Chest');
  assert.equal(presetLabel('Lung -600/1500'), 'Lung');
  assert.equal(presetLabel('Uptake 0/5'), 'Uptake');
  assert.equal(presetLabel('T1'), 'T1');
});

test('relative contrast presets exist for every kind of picture', () => {
  const xray = presetsFor({ modality: 'CR', wl: null, presets: [
    { id: 'cr-chest', label: 'Chest 350/1500', center: 350, width: 1500 }] }, null);
  const high = xray.find(p => p.id === 'contrast-high');
  assert.deepEqual(high.pct, [0.10, 0.90]);
  assert.equal(xray.find(p => p.id === 'contrast-soft').widen, 1.6);
  assert.equal(xray.find(p => p.id === 'cr-chest').label, 'Chest');
});

test('API errors read as plain sentences with no status numbers, codes or exception names', () => {
  const cases = [
    plainError(400, 'bad_request', 'no AI draft to compare — run the AI read first'),
    plainError(400, 'bad_request', 'whatever'),
    plainError(503, 'ai_unavailable', 'AI temporarily unavailable'),
    plainError(409, 'consent_required', 'ai_processing'),
    plainError(404, 'not_found', 'st_123'),
    plainError(413, 'upload_too_large', 'expanded upload exceeds the aggregate limit'),
    plainError(0, 'network', 'network error'),
    plainError(500, 'internal', ''),
    jobErrorText('AIUnavailable: AI service not configured (BALM_AI_BASE empty)'),
    jobErrorText('ValueError: no key frames to review'),
    jobErrorText('KeyError: 0'),
  ];
  for (const text of cases) {
    assert.doesNotMatch(text, /\b[45]\d\d\b|bad_request|ai_unavailable|AIUnavailable|BALM_AI_BASE|Error|internal|st_123/, text);
    assert.ok(text.length > 20, text);
  }
  assert.match(plainError(409, 'consent_required', 'ai_processing'), /Let the built-in AI help read my records/);
  assert.match(plainError(409, 'consent_required', 'store'), /Keep my records in BALM/);
  assert.match(consentText('something_new'), /Account → Consents/);
  // ERRATA E17: slow and cut-off answers are named as such, not as "unavailable"
  assert.equal(jobErrorText('AITimeout: took too long'), AI_SLOW_TEXT);
  assert.equal(jobErrorText('AITruncated: reply cut off'), AI_CUT_TEXT);
  assert.equal(plainError(503, 'ai_timeout', 'The AI took too long to answer. Please try again.'), AI_SLOW_TEXT);
  assert.equal(plainError(503, 'ai_truncated', 'x'), AI_CUT_TEXT);
  assert.equal(plainError(503, 'ai_unavailable', 'x'), AI_DOWN_TEXT);
  assert.match(AI_SLOW_TEXT, /took too long/);
  assert.match(AI_CUT_TEXT, /cut off/);
  assert.match(plainError(400, 'bad_request', 'no AI draft to compare'), /Run the AI draft first/);
});

test('upload summary names every refused file by reason, in plain words', () => {
  const ts = 'transfer syntax 1.2.840.10008.1.2.4.50 is not supported (uncompressed Little/Big Endian and Deflated only)';
  const sum = uploadSummary({
    rejected: [{ name: 'big-300.zip', code: 'zip_too_many_entries', message: '300 entries exceeds the 256-entry limit' }],
    result: { ok: 0, studies: [], errors: [
      { name: 'jpeg-1.dcm', code: 'unsupported_transfer_syntax', message: ts },
      { name: 'jpeg-2.dcm', code: 'unsupported_transfer_syntax', message: ts },
      { name: 'jpeg-3.dcm', code: 'unsupported_transfer_syntax', message: ts },
      { name: 'holiday-photo.jpg', code: 'not_dicom', message: 'no DICM preamble and no parsable DICOM elements' },
    ] },
  });
  assert.equal(sum.tone, 'fail');
  assert.equal(sum.headline, 'Nothing was added.');
  const text = sum.notes.join('\n');
  for (const name of ['jpeg-1.dcm', 'jpeg-2.dcm', 'jpeg-3.dcm', 'holiday-photo.jpg', 'big-300.zip']) {
    assert.ok(text.includes(name), `${name} is named`);
  }
  assert.match(text, /3 files could not be opened/);
  assert.match(text, /compressed format \(JPEG\)/);
  assert.match(text, /uncompressed copy/);
  assert.match(text, /holds 300 files and one zip can hold up to 256/);
  assert.match(text, /smaller zips/);
  assert.doesNotMatch(text, /transfer syntax|1\.2\.840|DICM|preamble|entry limit/);
});

test('upload summary: success, partial success and skipped disc furniture', () => {
  const ok = uploadSummary({ rejected: [], result: { ok: 6, errors: [], studies: [{ frames: 6 }] } });
  assert.equal(ok.tone, 'pass');
  assert.equal(ok.headline, 'Added 6 images to 1 study.');
  assert.deepEqual(ok.notes, []);
  const cine = uploadSummary({ rejected: [], result: { ok: 1, errors: [], studies: [{ frames: 8 }] } });
  assert.equal(cine.headline, 'Added 8 images from 1 file to 1 study.');
  // index/text files on a disc are skipped without turning the result into a failure
  const disc = uploadSummary({ rejected: [], result: { ok: 6, studies: [{ frames: 6 }], errors: [
    { name: 'DICOMDIR', code: 'missing_uids', message: 'x' },
    { name: 'README.TXT', code: 'not_dicom', message: 'x' }] } });
  assert.equal(disc.tone, 'pass');
  assert.equal(disc.problems, 0);
  assert.equal(disc.notes.length, 2);
  const partial = uploadSummary({ rejected: [], result: { ok: 2, studies: [{ frames: 2 }], errors: [
    { name: 'broken.dcm', code: 'decode_failed', message: 'x' }] } });
  assert.equal(partial.tone, 'hold');
  assert.match(partial.notes[0], /broken\.dcm/);
  assert.match(partial.notes[0], /damaged or incomplete/);
  const many = uploadSummary({ result: { ok: 0, errors: Array.from({ length: 9 },
    (_, i) => ({ name: `f${i}.dcm`, code: 'unsupported_transfer_syntax', message: '1.2.840.10008.1.2.4.90' })) } });
  assert.match(many.notes[0], /f0\.dcm, f1\.dcm, f2\.dcm, f3\.dcm, f4\.dcm and 4 more/);
  assert.match(many.notes[0], /JPEG 2000/);
  assert.equal(uploadSummary({}).tone, 'fail');
  assert.equal(compressionName('nothing here'), '');
});

test('an AI finding points at the picture the server sent, not the numbers the model typed', () => {
  const study = normalizeStudies([{ id: 'st-1', series: [
    { id: 'se-1', modality: 'CT', desc: 'Axial', frame_count: 5,
      instances: [{ id: 'in-1', frames: 1 }, { id: 'in-2', frames: 4 }] },
    { id: 'se-2', modality: 'CT', desc: '', series_number: 7, frame_count: 1, instances: [{ id: 'in-3', frames: 1 }] },
  ] }]).studies[0];
  const made_up = { frames: [41, 42, 97], frame_ref: { series: 'se-1', instance: 'in-2', frame: 2 } };
  assert.deepEqual(findingImageRef(study, made_up),
    { seriesId: 'se-1', seriesName: 'Axial', index: 3, total: 5 });
  assert.deepEqual(findingImageRef(study, { frame_ref: { series: 'se-2', instance: 'in-3', frame: 0 } }),
    { seriesId: 'se-2', seriesName: 'Series 7', index: 0, total: 1 });
  assert.equal(findingImageRef(study, { frames: [3] }), null);
  assert.equal(findingImageRef(study, { frame_ref: { series: 'gone', instance: 'in-1', frame: 0 } }), null);
});


test('prefetch warms the cache without changing the picture on screen (cine shows every picture)', async () => {
  const fetched = [];
  const source = {
    async frame(seriesId, instanceId, frame) {
      fetched.push(frame);
      const samples = new Uint16Array(4).fill(frame);
      return { width: 2, height: 2, channels: 1, bitDepth: 16, samples, raw: true, color: false,
        baseWL: null, huKnown: true, range: { min: 0, max: 9 }, slope: 1, intercept: 0,
        invert: null, photometric: 'MONOCHROME2', fn: 'LINEAR' };
    },
  };
  const { Pane } = await import('../../../static/lanes/imaging/pane.js');
  const pane = new Pane({ canvas: null, source });
  await pane.setSeries(normalizeSeries({ id: 'se-1', modality: 'US', frames: 4, window: [5, 10],
    instances: [{ id: 'in-1', frames: 4 }] }, 'st-1'));
  // one cine tick, as the page does it: show the next picture, warm the one after
  const shown = [];
  for (let tick = 0; tick < 4; tick++) {
    await pane.load((pane.index + 1) % 4);
    shown.push(pane.index);
    await pane.prefetch((pane.index + 1) % 4);
    assert.equal(pane.index, shown[shown.length - 1], 'prefetch never moves the picture');
  }
  assert.deepEqual(shown, [1, 2, 3, 0], 'every picture is shown once per loop');
  assert.deepEqual(fetched, [0, 1, 2, 3], 'each frame fetched once; later ticks hit the cache');
  assert.equal(await pane.prefetch(-1), true, 'wraps and is already cached');
});

test('relative contrast presets compute their window from the picture itself', async () => {
  const samples = new Uint16Array(100);
  for (let i = 0; i < 100; i++) samples[i] = i * 10;            // 0..990
  const source = { async frame() {
    return { width: 10, height: 10, channels: 1, bitDepth: 16, samples, raw: true, color: false,
      baseWL: null, huKnown: true, range: { min: 0, max: 990 }, slope: 1, intercept: 0,
      invert: null, photometric: 'MONOCHROME2', fn: 'LINEAR' };
  } };
  const { Pane } = await import('../../../static/lanes/imaging/pane.js');
  const pane = new Pane({ canvas: null, source });
  const se = normalizeSeries({ id: 'se-1', modality: 'CR', frames: 1, instances: [{ id: 'in-1', frames: 1 }] }, 'st-1');
  await pane.setSeries(se);
  const list = presetsFor(pane.series, pane.frame);
  await pane.resetWL(list.find(p => p.id === 'full'));
  const full = pane.wl.width;
  await pane.resetWL(list.find(p => p.id === 'contrast-high'));
  assert.ok(pane.wl.width < full * 0.9, 'More contrast narrows the window');
  await pane.resetWL(list.find(p => p.id === 'contrast-soft'));
  assert.ok(Math.abs(pane.wl.width - full * 1.6) < 1, 'Softer contrast widens it');
});

test('a busy upload slot is said as such, not as the AI being down (ERRATA E38)', async () => {
  const core = await import('../../../static/lanes/imaging/viewer-core.js');
  assert.equal(core.plainError(503, 'upload_busy', 'BALM is taking in other uploads right now.'), core.UPLOAD_BUSY_TEXT);
  assert.equal(core.plainError(503, 'ai_unavailable', ''), core.AI_DOWN_TEXT);
});
