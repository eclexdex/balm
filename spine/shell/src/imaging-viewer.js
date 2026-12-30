// BALM imaging viewer — in-shell DICOM-derived frame viewer + then/now COMPARE.
// VIEWER-UI seat. Vanilla ESM, pure canvas, no third-party libraries, no CDN.
// Data comes ONLY from the first-party shell bridge (/api/imaging/*) or, in ?mock=1, from a
// deterministic synthetic phantom generated in this file (no API call, labelled sample).
// The viewer never computes clinical change: the compare delta strip shows STORED
// interval-change Observations only, and says so when there are none.
import {
  buildLUT, buildRewindowLUT, applyLUT, autoWindow, sampleRange, dragWL, formatWL, parseWL, clampWidth,
  decodePNG, isPNG, frameMeta, isGrayRGB, toGray, VOI_FUNCTIONS,
} from './imaging-lut.js';

export const FPS_MIN = 8, FPS_MAX = 15, FPS_DEFAULT = 10;
export const IDENTITY_8BIT_WL = Object.freeze({ center: 128, width: 256 });
const CACHE_MAX_BYTES = 96 * 1024 * 1024;

// ---------------------------------------------------------------- pure helpers (unit-tested)
export function clampFps(f) { const n = Math.round(Number(f)); return Number.isFinite(n) ? Math.min(FPS_MAX, Math.max(FPS_MIN, n)) : FPS_DEFAULT; }

export function seriesFps(s = {}) {
  if (Number(s.fps) > 0) return clampFps(s.fps);
  if (Number(s.frame_time_ms) > 0) return clampFps(1000 / Number(s.frame_time_ms));
  if (Number(s.cine_rate) > 0) return clampFps(s.cine_rate);
  return FPS_DEFAULT;
}

const str = v => (v == null ? '' : String(v));
const finiteInt = (v, d = 0) => { const n = Number(v); return Number.isFinite(n) && n >= 0 ? Math.floor(n) : d; };

function wlFrom(o) {
  if (!o || typeof o !== 'object') return parseWL(o);
  if (o.wl) return typeof o.wl === 'string' ? parseWL(o.wl) : wlFrom(o.wl);
  const c = o.center ?? o.window_center ?? o.wc, w = o.width ?? o.window_width ?? o.ww;
  if (c == null || w == null) return null;
  const center = Number(Array.isArray(c) ? c[0] : c), width = Number(Array.isArray(w) ? w[0] : w);
  return Number.isFinite(center) && Number.isFinite(width) && width >= 1 ? { center, width } : null;
}

// Contract: {studies:[{study, series:[{id, modality, frames, desc}]}]}. Tolerant of extra keys,
// strict about the ones we need: a series without an id is dropped (counted), never invented.
export function normalizeStudies(resp) {
  const out = { ok: false, studies: [], dropped: 0, error: null };
  if (!resp || typeof resp !== 'object' || !Array.isArray(resp.studies)) { out.error = 'bad_shape'; return out; }
  for (const st of resp.studies) {
    if (!st || typeof st !== 'object') { out.dropped++; continue; }
    const studyId = str(st.study ?? st.id ?? st.study_id);
    if (!studyId) { out.dropped++; continue; }
    const series = [];
    for (const se of Array.isArray(st.series) ? st.series : []) {
      const id = se && str(se.id ?? se.series_id);
      if (!id) { out.dropped++; continue; }
      series.push({
        id, study: studyId,
        modality: str(se.modality).toUpperCase() || 'OT',
        frames: Math.max(1, finiteInt(se.frames ?? se.frame_count ?? se.instances, 1)),
        desc: str(se.desc ?? se.description),
        wl: wlFrom(se.wl ?? se.window ?? (se.window_center != null ? se : null)),
        fps: seriesFps(se), fpsStored: Number(se.fps) > 0 || Number(se.frame_time_ms) > 0 || Number(se.cine_rate) > 0,
        photometric: str(se.photometric).toUpperCase() || null,
        observations: normalizeObservations(se.observations),
        thumb: se.thumb ?? se.thumb_frame ?? null,
      });
    }
    out.studies.push({ study: studyId, label: str(st.label ?? st.desc ?? st.description), date: fmtDate(st.date ?? st.study_date),
      patientId: st.patient && typeof st.patient === 'object' ? str(st.patient.patient_id) : str(st.patient_id ?? ''),
      modalities: [...new Set(series.map(s => s.modality))], series, observations: normalizeObservations(st.observations) });
  }
  out.ok = true;
  return out;
}

function fmtDate(v) { const d = str(v); return /^\d{8}$/.test(d) ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}` : d; }

// Tenant rail (defence in depth — NOT a security boundary; the bridge lists the whole machine store):
// a synthetic subject sees only synthetic fixtures (PatientID SYN*) or studies whose PatientID is
// exactly its own id; a real subject sees only studies whose PatientID exactly matches its own ids.
// Everything else is hidden and COUNTED, never silently dropped. Sample mode has no subject.
export function linkStudies(studies, subject) {
  const mode = subject?.subject_mode || (subject?.synthetic_only === false ? 'real' : 'synthetic');
  const ref = str(subject?.patient_ref);
  const ids = new Set([str(subject?.subject_id), ref, ref.replace(/^Patient\//, '')].filter(Boolean));
  const shown = [], hidden = [];
  for (const st of studies || []) {
    const pid = str(st.patientId);
    const linked = !!pid && (ids.has(pid) || (mode === 'synthetic' && /^SYN/i.test(pid)));
    (linked ? shown : hidden).push(st);
  }
  return { shown, hidden, mode };
}

// Observation -> {id,label,value,unit,frame,shape|null,interval}. Shapes (image pixel coords):
// POINT [[x,y]] | POLYLINE [[x,y],...] | CIRCLE [[cx,cy],[ex,ey]] | RECT [[x1,y1],[x2,y2]].
// Anything without usable coordinates gets shape=null and goes to the list panel.
export function normalizeObservations(list) {
  if (!Array.isArray(list)) return [];
  const out = [];
  list.forEach((o, i) => {
    if (!o || typeof o !== 'object') return;
    const vq = o.valueQuantity || {};
    const value = o.value ?? vq.value ?? o.valueString ?? o.valueNumber ?? null;
    const unit = str(o.unit ?? vq.unit ?? vq.code);
    const label = str(o.label ?? o.name ?? o.display ?? o.code?.text ?? o.code?.coding?.[0]?.display ?? o.code) || 'Observation';
    out.push({ id: str(o.id ?? o.observation_id) || `obs-${i + 1}`, label, value: value == null ? null : value, unit,
      frame: o.frame == null && o.frame_index == null ? null : finiteInt(o.frame ?? o.frame_index, 0),
      shape: obsShape(o), status: str(o.status), interval: o.interval ?? null, source: str(o.source ?? o.evidence_ref) });
  });
  return out;
}

function pt(p) {
  if (Array.isArray(p) && p.length >= 2 && p.slice(0, 2).every(v => Number.isFinite(Number(v)))) return [Number(p[0]), Number(p[1])];
  if (p && typeof p === 'object' && Number.isFinite(Number(p.x)) && Number.isFinite(Number(p.y))) return [Number(p.x), Number(p.y)];
  return null;
}

export function obsShape(o) {
  const src = o.coords ?? o.coordinates ?? o.points ?? o.scoord ?? o.region ?? null;
  if (src == null) return null;
  let type = str(o.graphic_type ?? o.shape ?? src.type ?? src.graphic_type).toUpperCase();
  let raw = Array.isArray(src) ? src : (src.points ?? src.coords ?? null);
  if (!raw && src && typeof src === 'object') {
    if ([src.x1, src.y1, src.x2, src.y2].every(v => Number.isFinite(Number(v)))) { raw = [[src.x1, src.y1], [src.x2, src.y2]]; type = type || 'POLYLINE'; }
    else if (Number.isFinite(Number(src.cx)) && Number.isFinite(Number(src.r))) { raw = [[src.cx, src.cy], [Number(src.cx) + Number(src.r), src.cy]]; type = 'CIRCLE'; }
    else if (pt(src)) { raw = [src]; type = type || 'POINT'; }
  }
  if (!Array.isArray(raw)) return null;
  // flat [x1,y1,x2,y2,...] (DICOM GraphicData style)
  if (raw.length >= 2 && raw.every(v => typeof v === 'number' || (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v))))) {
    const flat = raw.map(Number); raw = []; for (let i = 0; i + 1 < flat.length; i += 2) raw.push([flat[i], flat[i + 1]]);
  }
  const points = raw.map(pt);
  if (!points.length || points.some(p => !p)) return null;
  if (!type) type = points.length === 1 ? 'POINT' : 'POLYLINE';
  if (type === 'MULTIPOINT') type = 'POLYLINE';
  if (!['POINT', 'POLYLINE', 'CIRCLE', 'RECT', 'ELLIPSE'].includes(type)) return null;
  if (type !== 'POINT' && points.length < 2) return null;
  return { type, points };
}

export function overlaySplit(observations, frameIndex) {
  const drawn = [], listed = [];
  for (const o of observations || []) {
    if (o.shape && (o.frame == null || o.frame === frameIndex)) drawn.push(o);
    else if (o.shape) listed.push({ ...o, why: 'other_frame' });
    else listed.push({ ...o, why: 'no_coords' });
  }
  return { drawn, listed };
}

export function obsText(o) {
  const v = o.value == null || o.value === '' ? '' : String(o.value);
  return [o.label, [v, o.unit].filter(Boolean).join(' ')].filter(Boolean).join(': ');
}

// Compare contract (bridge): GET /api/imaging/compare/<studyA>/<studyB> -> {pairs:[...]} or an
// honest "no comparable" shape. Tolerant: pair.a/pair.b may be ids or objects.
export function normalizeCompare(resp) {
  const out = { ok: false, comparable: false, pairs: [], deltas: [], reason: '', error: null };
  if (!resp || typeof resp !== 'object') { out.error = 'bad_shape'; return out; }
  const sid = v => (v && typeof v === 'object' ? str(v.id ?? v.series ?? v.series_id) : str(v));
  const pairs = Array.isArray(resp.pairs) ? resp.pairs : [];
  for (const p of pairs) {
    if (!p || typeof p !== 'object') continue;
    const a = sid(p.a ?? p.then ?? p.prior ?? p.series_a), b = sid(p.b ?? p.now ?? p.current ?? p.series_b);
    if (!a || !b) continue;
    const deltas = normalizeDeltas(p.deltas ?? p.interval_changes ?? p.observations);
    out.pairs.push({ a, b, label: str(p.label ?? p.basis ?? p.alignment ?? p.match), modality: str(p.modality).toUpperCase(), deltas });
  }
  out.deltas = normalizeDeltas(resp.deltas ?? resp.interval_changes);
  out.reason = str(resp.note ?? resp.reason ?? resp.detail ?? resp.message);
  out.reasonCode = str(resp.reason ?? '');
  out.order = str(resp.order ?? '');
  out.comparable = resp.comparable === false ? false : out.pairs.length > 0;
  out.ok = true;
  return out;
}

export function normalizeDeltas(list) {
  if (!Array.isArray(list)) return [];
  return list.filter(d => d && typeof d === 'object').map((d, i) => ({
    id: str(d.id) || `delta-${i + 1}`,
    label: str(d.label ?? d.name ?? d.display ?? d.code?.text) || 'Interval change',
    then: d.then ?? d.a_value ?? d.prior ?? d.before ?? null,
    now: d.now ?? d.b_value ?? d.current ?? d.after ?? null,
    change: d.change ?? d.delta ?? d.value ?? d.valueString ?? null,
    unit: str(d.unit ?? d.valueQuantity?.unit),
    interval: str(d.interval ?? d.interval_text ?? ''),
    source: str(d.source ?? d.evidence_ref ?? d.observation_id ?? ''),
  }));
}

export function frameURL(base, seriesId, index, wl, format) {
  const params = [wl ? `wl=${encodeURIComponent(formatWL(wl))}` : '', format ? `format=${encodeURIComponent(format)}` : ''].filter(Boolean);
  const q = params.length ? `?${params.join('&')}` : '';
  return `${base}/imaging/series/${encodeURIComponent(seriesId)}/frames/${finiteInt(index)}${q}`;
}
export function compareURL(base, studyA, studyB) { return `${base}/imaging/compare/${encodeURIComponent(studyA)}/${encodeURIComponent(studyB)}`; }

// Map a frame index between series of different lengths (proportional, end-to-end).
export function syncIndex(i, nFrom, nTo) {
  if (nTo <= 1) return 0; if (nFrom <= 1) return 0;
  return Math.min(nTo - 1, Math.max(0, Math.round(i * (nTo - 1) / (nFrom - 1))));
}

// View transform: image fitted into view, then zoom about the centre, then pan (screen px).
export function viewTransform(imgW, imgH, viewW, viewH, zoom = 1, panX = 0, panY = 0) {
  const fit = Math.min(viewW / Math.max(imgW, 1), viewH / Math.max(imgH, 1));
  const scale = fit * zoom;
  return { scale, fit, ox: (viewW - imgW * scale) / 2 + panX, oy: (viewH - imgH * scale) / 2 + panY };
}
export const imageToScreen = (t, ix, iy) => [t.ox + ix * t.scale, t.oy + iy * t.scale];
export const screenToImage = (t, sx, sy) => [(sx - t.ox) / t.scale, (sy - t.oy) / t.scale];
export const ZOOM_MIN = 0.25, ZOOM_MAX = 16;
export function zoomAt(state, img, view, newZoom, sx, sy) {
  const z = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, newZoom));
  const t = viewTransform(img.w, img.h, view.w, view.h, state.zoom, state.panX, state.panY);
  const [ix, iy] = screenToImage(t, sx, sy);
  const s2 = t.fit * z;
  return { zoom: z, panX: sx - (view.w - img.w * s2) / 2 - ix * s2, panY: sy - (view.h - img.h * s2) / 2 - iy * s2 };
}

// Trailing debounce with a max-wait so a long drag still refreshes from the bridge.
export function makeDebouncer(fn, { wait = 150, maxWait = 600, clock } = {}) {
  const c = clock || { now: () => Date.now(), setTimeout: (f, ms) => setTimeout(f, ms), clearTimeout: id => clearTimeout(id) };
  let timer = null, first = 0, last;
  const fire = () => { if (timer !== null) c.clearTimeout(timer); timer = null; first = 0; const a = last; last = undefined; fn(a); };
  return {
    call(arg) {
      last = arg; const now = c.now();
      if (!first) first = now;
      if (timer !== null) c.clearTimeout(timer);
      if (now - first >= maxWait) { fire(); return; }
      timer = c.setTimeout(fire, Math.min(wait, maxWait - (now - first)));
    },
    flush() { if (timer !== null) fire(); },
    cancel() { if (timer !== null) c.clearTimeout(timer); timer = null; first = 0; last = undefined; },
    pending() { return timer !== null; },
  };
}

// Keyboard map for a focused pane. Returns an action or null (caller preventDefaults on non-null).
export function keyAction(e) {
  const k = e.key;
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  if (e.shiftKey && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(k)) {
    const d = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[k];
    return { type: 'pan', dx: d[0], dy: d[1] };
  }
  switch (k) {
    case 'ArrowRight': return { type: 'frame', delta: 1 };
    case 'ArrowLeft': return { type: 'frame', delta: -1 };
    case 'PageDown': return { type: 'frame', delta: 10 };
    case 'PageUp': return { type: 'frame', delta: -10 };
    case 'Home': return { type: 'frameTo', index: 0 };
    case 'End': return { type: 'frameTo', index: Infinity };
    case ' ': case 'Spacebar': return { type: 'play' };
    case 'ArrowUp': return { type: 'level', delta: -1 };
    case 'ArrowDown': return { type: 'level', delta: 1 };
    case '[': return { type: 'width', delta: -1 };
    case ']': return { type: 'width', delta: 1 };
    case '+': case '=': return { type: 'zoom', factor: 1.25 };
    case '-': case '_': return { type: 'zoom', factor: 0.8 };
    case '0': return { type: 'fit' };
    case 'r': case 'R': return { type: 'resetWL' };
    case 'i': case 'I': return { type: 'invert' };
    case 'o': case 'O': return { type: 'overlay' };
    default: return null;
  }
}

// CT presets are in Hounsfield units: offered ONLY when the frame carries its rescale (modality LUT).
// The deployed bridge serves stored values without rescale, so live CT gets Stored/Auto/Full only.
export function presetsFor(series, frame) {
  const list = [];
  if (series?.wl) list.push({ id: 'stored', label: 'Stored window', wl: series.wl });
  list.push({ id: 'auto', label: 'Auto (histogram)', wl: null });
  list.push({ id: 'full', label: 'Full range', wl: null });
  if (series?.modality === 'CT' && frame?.huKnown) list.push(
    { id: 'ct-soft', label: 'CT soft tissue 40/400', wl: { center: 40, width: 400 } },
    { id: 'ct-lung', label: 'CT lung -600/1500', wl: { center: -600, width: 1500 } },
    { id: 'ct-bone', label: 'CT bone 300/1500', wl: { center: 300, width: 1500 } });
  return list;
}

export function fullWindow(fr) {
  if (!fr) return { ...IDENTITY_8BIT_WL };
  if (!fr.raw) return { ...(fr.baseWL || IDENTITY_8BIT_WL) };
  const s = fr.slope || 1, b = fr.intercept || 0;
  const lo = Math.min(fr.range.min * s + b, fr.range.max * s + b), hi = Math.max(fr.range.min * s + b, fr.range.max * s + b);
  return { center: (lo + hi) / 2 + 0.5, width: Math.max(1, hi - lo + 1) };
}

export function errorText(status, code) {
  if (status === 401) return 'Register a subject first. Images load only for a signed-in subject.';
  if (status === 403) return 'Not allowed for this subject. Nothing is shown.';
  if (status === 404) return 'The imaging bridge is not available on this shell. No images are shown.';
  if (status === 409 || status === 412) return 'Consent does not cover images yet. Nothing is shown.';
  if (status === 503) return 'The image store is not reachable right now (503). We show nothing rather than a guess.';
  if (status === 0 || status == null) return 'Could not reach the shell. Check the connection and try again.';
  return `The imaging bridge answered ${status}${code ? ` (${code})` : ''}. Nothing is shown.`;
}

// ---------------------------------------------------------------- frame sources
class HttpError extends Error { constructor(status, code) { super(`http_${status}`); this.status = status; this.code = code || ''; } }

function headerWL(h) {
  if (!h) return null;
  const j = parseWL(h.get('x-balm-wl') || h.get('x-window') || '');
  if (j) return j;
  const c = h.get('x-window-center'), w = h.get('x-window-width');
  return c != null && w != null ? parseWL(`${c},${w}`) : null;
}

export async function decodeFrameBytes(bytes, contentType, headers, requestedWL, opts = {}) {
  let dec;
  if (isPNG(bytes)) {
    try { dec = await decodePNG(bytes, opts.inflate ? { inflate: opts.inflate } : {}); }
    catch (e) { if (!/interlaced/.test(e.message) || !opts.bitmap) throw e; dec = await opts.bitmap(bytes, contentType); }
  } else if (opts.bitmap) dec = await opts.bitmap(bytes, contentType);
  else throw new Error('frame_format_unsupported');
  const meta = frameMeta(dec.text || {});
  const hw = headerWL(headers);
  const hWindowed = headers?.get?.('x-balm-windowed');
  if (headers?.get?.('x-rescale-slope') && Number(headers.get('x-rescale-slope'))) meta.slope = Number(headers.get('x-rescale-slope'));
  if (headers?.get?.('x-rescale-intercept') && Number.isFinite(Number(headers.get('x-rescale-intercept')))) meta.intercept = Number(headers.get('x-rescale-intercept'));
  const photometric = headers?.get?.('x-photometric'); if (photometric) { meta.photometric = photometric.toUpperCase(); meta.invert = meta.photometric === 'MONOCHROME1'; }
  // Raw = we can window it ourselves: 16-bit samples, or the bridge says it did not window.
  let raw = dec.bitDepth === 16;
  if (hWindowed != null) raw = !/^(1|true|yes)$/i.test(hWindowed);
  else if (meta.windowed) raw = false;
  if (dec.channels >= 3 && isGrayRGB(dec)) dec = toGray(dec);
  const color = dec.channels >= 3;
  const baseWL = raw ? null : (hw || meta.wl || requestedWL || IDENTITY_8BIT_WL);
  const range = sampleRange(dec.samples, dec.channels);
  const huKnown = 'balm:rescale_intercept' in (dec.text || {}) || headers?.get?.('x-rescale-intercept') != null;
  return { width: dec.width, height: dec.height, channels: dec.channels, bitDepth: dec.bitDepth, samples: dec.samples,
    raw, color, baseWL, huKnown, baseKnown: !!(hw || meta.wl || requestedWL || dec.bitDepth === 8), range,
    slope: meta.slope, intercept: meta.intercept, invert: meta.invert, fn: meta.fn, bytes: bytes.length };
}

async function bitmapDecode(bytes, type) {
  if (typeof createImageBitmap !== 'function') throw new Error('frame_format_unsupported');
  const bmp = await createImageBitmap(new Blob([bytes], { type: type || 'application/octet-stream' }));
  const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
  const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(bmp, 0, 0);
  const d = g.getImageData(0, 0, bmp.width, bmp.height).data; bmp.close?.();
  return { width: c.width, height: c.height, channels: 4, bitDepth: 8, samples: new Uint8Array(d.buffer.slice(0)), text: {} };
}

export function makeBridgeSource(ctx, opts = {}) {
  const base = ctx.apiBase || '/api';
  const stats = { studies: 0, frames: 0, compare: 0, aborted: 0, errors: 0 };
  async function getJSON(url) {
    let r;
    try { r = await ctx.api(url, { headers: { Accept: 'application/json' } }); } catch (e) { stats.errors++; throw new HttpError(0, 'network'); }
    let body = null; try { body = await r.json(); } catch { body = null; }
    if (!r.ok) { stats.errors++; throw new HttpError(r.status, body?.error || body?.code || ''); }
    return body;
  }
  return {
    kind: 'bridge', stats, caps: { raw: null, wl: null },
    async studies() { stats.studies++; return normalizeStudies(await getJSON(`${base}/imaging/studies`)); },
    async compare(a, b) { stats.compare++; return normalizeCompare(await getJSON(compareURL(base, a, b))); },
    async frame(seriesId, index, wl, signal, fopts = {}) {
      stats.frames++;
      let r;
      try { r = await ctx.api(frameURL(base, seriesId, index, wl, fopts.format), { signal }); }
      catch (e) { if (e?.name === 'AbortError') { stats.aborted++; throw e; } stats.errors++; throw new HttpError(0, 'network'); }
      if (!r.ok) { let b = null; try { b = await r.json(); } catch { b = null; } stats.errors++; throw new HttpError(r.status, b?.error || ''); }
      const bytes = new Uint8Array(await r.arrayBuffer());
      return decodeFrameBytes(bytes, r.headers.get('content-type'), r.headers, wl, { bitmap: opts.bitmap || bitmapDecode, inflate: opts.inflate });
    },
  };
}

// Deterministic synthetic phantom (sample mode). Not a person; not derived from any record.
function mulberry32(a) { return () => { a |= 0; a = a + 0x6d2b79f5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

export function phantomFrame(kind, index, frames, variant = 0) {
  if (kind === 'ct') {
    const W = 192, H = 192, s = new Uint16Array(W * H), rnd = mulberry32(1000 + index * 7 + variant);
    const z = frames > 1 ? (index / (frames - 1)) * 2 - 1 : 0;                       // -1..1 through a sphere
    const lr = (variant ? 22 : 16) * Math.sqrt(Math.max(0, 1 - z * z));            // "lesion" slice radius
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const dx = (x - 96) / 78, dy = (y - 100) / 62, r = dx * dx + dy * dy;
      let hu = -1000;                                                              // air
      if (r < 1) hu = 40;                                                          // soft tissue
      if (r < 1 && r > 0.86) hu = 700;                                             // cortical ring
      if ((x - 70) ** 2 + (y - 92) ** 2 < 14 * 14) hu = -850;                      // "lung-like" pocket
      if ((x - 120) ** 2 + (y - 105) ** 2 < lr * lr) hu = 75;                      // phantom insert
      s[y * W + x] = Math.max(0, Math.round(hu + 1024 + (rnd() - 0.5) * 24));     // stored = HU + 1024
    }
    return { width: W, height: H, channels: 1, bitDepth: 16, samples: s, raw: true, color: false, baseWL: null, baseKnown: true, huKnown: true,
      range: sampleRange(s, 1), slope: 1, intercept: -1024, invert: false, fn: 'LINEAR', bytes: s.byteLength };
  }
  const W = 200, H = 150, s = new Uint8Array(W * H), rnd = mulberry32(77 + variant * 13);
  const ph = (index / Math.max(frames, 1)) * Math.PI * 2;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const dx = x - 100, dy = y + 10, ang = Math.atan2(dx, dy), rad = Math.hypot(dx, dy);
    let v = 0;
    if (Math.abs(ang) < 0.62 && rad > 18 && rad < 158) {                           // sector fan
      v = 38 + rnd() * 52 * (1 - rad / 220);                                       // speckle
      const ex = (x - 100) / (26 + 6 * Math.sin(ph)), ey = (y - 82) / (18 + 4 * Math.sin(ph));
      const e = ex * ex + ey * ey;
      if (e < 1) v *= 0.25; else if (e < 1.35) v = 150 + rnd() * 70;              // pulsing echo-free region + wall
    }
    s[y * W + x] = Math.min(255, Math.round(v));
  }
  return { width: W, height: H, channels: 1, bitDepth: 8, samples: s, raw: true, color: false, baseWL: null, baseKnown: true,
    range: sampleRange(s, 1), slope: 1, intercept: 0, invert: false, fn: 'LINEAR', bytes: s.byteLength };
}

export const PHANTOM_STUDIES = Object.freeze({ studies: [
  { study: 'SYN-PHANTOM-THEN', label: 'Synthetic phantom · then', date: '2026-01-15', series: [
    { id: 'syn-ct-then', modality: 'CT', frames: 12, desc: 'Synthetic CT phantom (16-bit)', wl: { center: 40, width: 400 },
      observations: [
        { id: 'syn-o1', label: 'Phantom insert diameter', value: 3.2, unit: 'cm', frame: 6, coords: [[104, 105], [136, 105]], graphic_type: 'POLYLINE' },
        { id: 'syn-o2', label: 'Phantom density note', valueString: 'uniform', frame: null },
      ] },
    { id: 'syn-us-then', modality: 'US', frames: 30, fps: 12, desc: 'Synthetic ultrasound cine (8-bit)',
      observations: [{ id: 'syn-o3', label: 'Echo-free region (sample)', value: 5.1, unit: 'cm', coords: { cx: 100, cy: 82, r: 26 } }] },
  ] },
  { study: 'SYN-PHANTOM-NOW', label: 'Synthetic phantom · now', date: '2026-07-15', series: [
    { id: 'syn-ct-now', modality: 'CT', frames: 12, desc: 'Synthetic CT phantom (16-bit)', wl: { center: 40, width: 400 },
      observations: [{ id: 'syn-o4', label: 'Phantom insert diameter', value: 4.4, unit: 'cm', frame: 6, coords: [[98, 105], [142, 105]], graphic_type: 'POLYLINE' }] },
    { id: 'syn-us-now', modality: 'US', frames: 24, fps: 12, desc: 'Synthetic ultrasound cine (8-bit)', observations: [] },
  ] },
] });

export const PHANTOM_COMPARE = Object.freeze({ comparable: true, pairs: [
  { a: 'syn-ct-then', b: 'syn-ct-now', label: 'Same modality and series description', modality: 'CT',
    deltas: [{ id: 'syn-d1', label: 'Phantom insert diameter', then: 3.2, now: 4.4, change: '+1.2', unit: 'cm', interval: '6 months', source: 'sample' }] },
  { a: 'syn-us-then', b: 'syn-us-now', label: 'Same modality', modality: 'US', deltas: [] },
] });

export function makeMockSource() {
  const stats = { studies: 0, frames: 0, compare: 0, aborted: 0, errors: 0 };
  const kinds = { 'syn-ct-then': ['ct', 12, 0], 'syn-ct-now': ['ct', 12, 1], 'syn-us-then': ['us', 30, 0], 'syn-us-now': ['us', 24, 1] };
  const cache = new Map();
  return {
    kind: 'mock', stats, caps: { raw: true, wl: false },
    async studies() { stats.studies++; return normalizeStudies(structuredClone(PHANTOM_STUDIES)); },
    async compare(a, b) {
      stats.compare++;
      if (a === 'SYN-PHANTOM-THEN' && b === 'SYN-PHANTOM-NOW') return normalizeCompare(structuredClone(PHANTOM_COMPARE));
      return normalizeCompare({ comparable: false, pairs: [], reason: 'No comparable series between these sample studies.' });
    },
    async frame(id, index) {
      stats.frames++;
      const k = kinds[id]; if (!k) throw new HttpError(404, 'series_not_found');
      const key = `${id}|${index}`;
      if (!cache.has(key)) cache.set(key, phantomFrame(k[0], Math.min(index, k[1] - 1), k[1], k[2]));
      return cache.get(key);
    },
  };
}

// ---------------------------------------------------------------- Pane (one canvas viewport)
// W/L policy — "bridge-authoritative, client-exact preview":
//  * at rest, the frame on screen is the BRIDGE-rendered frame for the current window (?wl=c,w);
//  * while the user drags or uses keys, the client renders instantly from that frame's 16-bit
//    samples (?format=uint16, fetched once per frame, cached) with the same DICOM linear VOI the
//    bridge applies (pixel-identical), and the bridge request is debounced (160 ms trailing,
//    600 ms max-wait so a long drag still refreshes);
//  * no 16-bit samples (colour/US, unsupported variant): approximate re-window of the last 8-bit
//    frame, labelled; if the bridge cannot window a series at all, the client windows the 8-bit
//    preview locally and says so. Sources without a bridge (sample mode) are local-exact.
const isAbort = e => e?.name === 'AbortError';
// errors that mean "stop and tell the person", not "this series cannot do that mode"
const isFatal = e => [0, 401, 403, 404, 409, 412, 429, 503].includes(e?.status) || e?.status == null;

export class Pane {
  constructor({ canvas, source, onChange, debounce = {}, doc }) {
    this.canvas = canvas; this.source = source; this.onChange = onChange || (() => {});
    this.doc = doc || (typeof document !== 'undefined' ? document : null);
    this.series = null; this.index = 0; this.wl = null; this.frame = null; this.kind = null; this.invert = false;
    this.zoom = 1; this.panX = 0; this.panY = 0; this.showOverlay = true; this.dragMode = 'wl';
    this.cache = new Map(); this.cacheBytes = 0; this.seq = 0; this.controller = null; this.lutKey = ''; this.lut = null;
    this.mode = 'empty'; this.preview = false; this.error = null; this.loading = false; this.lastDrawn = null;
    this.support = { raw: null, wl: null }; this.rawInflight = new Set();
    this.stats = { bridgeWL: 0, rawFetches: 0, previews: 0, draws: 0, cacheHits: 0, stale: 0 };
    this.wlDebounce = makeDebouncer(wl => this.fetchWL(wl), { wait: 160, maxWait: 600, ...debounce });
    this.off = this.doc?.createElement?.('canvas') || null;
  }
  frameKeyFor(sid, kind, i, wl) { return kind === 'wl' ? `${sid}|wl|${i}|${formatWL(wl)}` : `${sid}|${kind}|${i}`; }
  frameKey(kind, i, wl) { return this.frameKeyFor(this.series?.id ?? '-', kind, i, wl); }
  remember(key, fr) {
    if (this.cache.has(key)) return;
    this.cache.set(key, fr); this.cacheBytes += fr.samples?.byteLength || 0;
    while (this.cacheBytes > CACHE_MAX_BYTES && this.cache.size > 1) {
      const [k, v] = this.cache.entries().next().value; this.cache.delete(k); this.cacheBytes -= v.samples?.byteLength || 0;
    }
  }
  async fetchKind(kind, i, wl, signal) {
    // F-VQA-01: cache keys carry the series id CAPTURED AT FETCH TIME. A frame that arrives late
    // from the previous series is therefore remembered under the PREVIOUS series' key and can
    // never be picked under the current series' label (was: kind|index collisions poisoned the
    // new series' cache when a stale fetch won the race — wrong anatomy under a right label).
    const sid = this.series?.id ?? '-';
    const key = this.frameKeyFor(sid, kind, i, wl);
    if (this.cache.has(key)) { const fr = this.cache.get(key); this.cache.delete(key); this.cache.set(key, fr); this.stats.cacheHits++; return fr; }
    if (kind === 'raw') this.stats.rawFetches++;
    const fr = await this.source.frame(this.series.id, i, kind === 'wl' ? wl : null, signal, kind === 'raw' ? { format: 'uint16' } : {});
    if (kind === 'raw' && !fr.raw) { this.support.raw = false; this.remember(this.frameKeyFor(sid, 'prev', i), fr); return fr; }
    if (kind === 'wl' && fr.raw) {                       // bridge ignored wl and sent samples: window locally
      this.support.raw = true; this.support.wl = false; this.remember(this.frameKeyFor(sid, 'raw', i), fr); return fr;
    }
    this.remember(key, fr);
    return fr;
  }
  async setSeries(series) {
    this.wlDebounce.cancel(); this.controller?.abort();
    this.series = series ? { ...series } : null; this.index = 0; this.frame = null; this.kind = null; this.error = null;
    this.zoom = 1; this.panX = 0; this.panY = 0;
    this.invert = false;   // F-VQA-05: user toggle ONLY; MONOCHROME1 presentation comes per-frame
                           // (x-photometric / tEXt) or from series.photometric via presentationInvert()
    this.wl = series?.wl ? { ...series.wl } : null; this.cache.clear(); this.cacheBytes = 0; this.rawInflight.clear();
    this.support = { ...(this.source.caps || { raw: null, wl: null }) };
    this.mode = series ? 'loading' : 'empty';
    if (series) await this.load(0);
    else { this.draw(); this.onChange(this); }
  }
  // best cached frame for index i at the current window (series-scoped keys only — F-VQA-01)
  pick(i) {
    if (this.wl) { const b = this.cache.get(this.frameKey('wl', i, this.wl)); if (b) return { fr: b, kind: 'bridge' }; }
    const r = this.cache.get(this.frameKey('raw', i)); if (r) return { fr: r, kind: 'local' };
    let best = null; const p = `${this.series?.id ?? '-'}|`;
    for (const [k, v] of this.cache) if (k.startsWith(`${p}wl|${i}|`) || k === `${p}prev|${i}`) best = v;
    return best ? { fr: best, kind: 'approx' } : null;
  }
  show() {
    const p = this.series ? this.pick(this.index) : null;
    this.frame = p?.fr || null; this.kind = p?.kind || null;
    this.mode = !this.series ? 'empty' : this.error && !p ? 'error' : (this.kind || (this.loading ? 'loading' : 'empty'));
    this.preview = !!p && this.kind !== 'bridge' && this.support.wl !== false;
    this.draw(); this.onChange(this);
  }
  async load(index, { prefetch = false } = {}) {
    if (!this.series) return null;
    const n = this.series.frames; const i = Math.min(n - 1, Math.max(0, index));
    const seq = prefetch ? this.seq : ++this.seq;
    if (!prefetch) { this.loading = true; if (!this.frame) this.onChange(this); }
    try {
      let fr = null, done = false;
      if (!this.wl) {                                    // first window: stored > auto(16-bit) > 8-bit preview identity
        if (this.support.raw !== false) {
          try {
            fr = await this.fetchKind('raw', i, null);
            // stale-loader guard (F-VQA-01 class): a frame that lands after setSeries()/a newer
            // load must not set the window from the PREVIOUS series' samples (the seq gate below
            // only covered show(); the wl assignment was the open path).
            if (fr.raw && seq === this.seq) { this.support.raw = true; this.wl = autoWindow(fr.samples, fr.channels, fr); }
          }
          catch (e) { if (isAbort(e) || isFatal(e)) throw e; this.support.raw = false; }
        }
        if (!this.wl && seq === this.seq) { fr = await this.fetchKind('prev', i, null); if (seq !== this.seq) { this.stats.stale++; return fr; } this.wl = { ...(fr.baseWL || IDENTITY_8BIT_WL) }; this.support.wl = false; done = true; }
      }
      // one bail covers every staleness path above: a loader from a superseded series/frame never
      // touches wl, never fires further bridge traffic, and never shows (F-VQA-01 class).
      if (seq !== this.seq) { this.stats.stale++; return fr; }
      if (!done && this.support.wl !== false) {          // authoritative bridge frame at the current window
        try { fr = await this.fetchKind('wl', i, { ...this.wl }); if (this.support.wl !== false) this.support.wl = true; done = true; }
        catch (e) { if (isAbort(e) || isFatal(e)) throw e; this.support.wl = false; }
      }
      if (!done) {
        if (this.support.raw !== false) {
          try { fr = await this.fetchKind('raw', i, null); if (fr.raw) this.support.raw = true; }
          catch (e) { if (isAbort(e) || isFatal(e)) throw e; this.support.raw = false; }
        }
        if (this.support.raw === false && !this.cache.has(this.frameKey('prev', i))) fr = await this.fetchKind('prev', i, null);
      }
      if (prefetch) return fr;
      if (seq !== this.seq) { this.stats.stale++; return fr; }
      this.index = i; this.loading = false; this.error = null; this.show();
      return fr;
    } catch (e) {
      if (isAbort(e)) return null;
      if (!prefetch && seq === this.seq) { this.loading = false; this.error = e; this.index = i; this.show(); }
      return null;
    }
  }
  async ensureRaw(i) {
    if (!this.series || this.support.raw === false || this.cache.has(this.frameKey('raw', i)) || this.rawInflight.has(i)) return;
    this.rawInflight.add(i);
    try { const fr = await this.fetchKind('raw', i, null); if (fr.raw) { this.support.raw = true; if (i === this.index) this.show(); } }
    catch (e) { if (!isAbort(e) && !isFatal(e)) this.support.raw = false; }
    finally { this.rawInflight.delete(i); }
  }
  frames() { return this.series?.frames || 0; }
  rawFrame() { return this.cache.get(this.frameKey('raw', this.index)) || (this.frame?.raw ? this.frame : null); }
  range() {
    const raw = this.rawFrame();
    if (raw) return Math.max(1, (raw.range.max - raw.range.min) * Math.abs(raw.slope || 1));
    return Math.max(64, clampWidth(this.frame?.baseWL?.width || 256));
  }
  // interactive=true: instant local preview now, authoritative bridge frame after debounce.
  setWL(wl, { interactive = false } = {}) {
    if (!wl) return;
    this.wl = { center: Number(wl.center), width: clampWidth(wl.width) };
    if (this.series && interactive) this.ensureRaw(this.index);
    this.show();
    if (this.series && this.support.wl !== false) {
      if (interactive) this.wlDebounce.call({ ...this.wl }); else { this.wlDebounce.cancel(); this.fetchWL({ ...this.wl }); }
    }
  }
  async fetchWL(wl) {
    if (!this.series || this.support.wl === false) return;
    const index = this.index;
    if (this.cache.has(this.frameKey('wl', index, wl))) { this.show(); return; }
    this.controller?.abort();
    const ctl = typeof AbortController === 'function' ? new AbortController() : null; this.controller = ctl;
    const seq = ++this.seq; this.stats.bridgeWL++;
    try {
      await this.fetchKind('wl', index, wl, ctl?.signal); if (this.support.wl !== false) this.support.wl = true;
      if (seq !== this.seq || index !== this.index) { this.stats.stale++; return; }
      this.error = null; this.show();
    } catch (e) {
      if (isAbort(e)) return;
      if (!isFatal(e)) { this.support.wl = false; this.show(); return; }
      if (seq === this.seq) { this.error = e; this.onChange(this); }
    }
  }
  async resetWL(preset) {
    if (!this.series) return;
    let wl = preset?.wl || null;
    if (!wl && (preset?.id === 'auto' || preset?.id === 'full')) {
      await this.ensureRaw(this.index);
      const raw = this.rawFrame();
      if (raw) wl = preset.id === 'auto' ? autoWindow(raw.samples, raw.channels, raw) : fullWindow(raw);
      else wl = fullWindow(this.frame && !this.frame.raw ? { raw: false, baseWL: this.support.wl === false ? this.frame.baseWL : IDENTITY_8BIT_WL } : null);
    }
    if (!wl && this.series.wl) wl = this.series.wl;
    if (!wl) { await this.ensureRaw(this.index); const raw = this.rawFrame(); wl = raw ? autoWindow(raw.samples, raw.channels, raw) : { ...(this.support.wl === false && this.frame?.baseWL ? this.frame.baseWL : IDENTITY_8BIT_WL) }; }
    this.setWL(wl);
  }
  // Presentation LUT step (PS3.3 C.11.1): MONOCHROME1 is displayed with reversed polarity.
  // Per-frame byte declaration wins (x-photometric header / PNG tEXt balm:photometric), the
  // series manifest is the fallback, and the user Invert toggle STACKS once on top (XOR).
  // (F-VQA-05: before this, the parsed fr.invert was dead code on every render path.)
  presentationInvert(fr) {
    const base = fr && fr.invert != null ? !!fr.invert : this.series?.photometric === 'MONOCHROME1';
    return this.invert !== base;
  }
  currentLUT() {
    const fr = this.frame; if (!fr || !this.wl) return null;
    const inv = this.presentationInvert(fr);
    let key, make;
    if (this.kind === 'local' && fr.raw) {
      key = `raw|${fr.range.min}|${fr.range.max}|${fr.slope}|${fr.intercept}|${formatWL(this.wl)}|${fr.fn}|${inv}`;
      make = () => buildLUT({ minStored: fr.range.min, maxStored: fr.range.max, slope: fr.slope, intercept: fr.intercept, center: this.wl.center, width: this.wl.width, fn: fr.fn, invert: inv });
    } else if (this.kind === 'bridge' || formatWL(fr.baseWL) === formatWL(this.wl)) {
      key = `id|${inv}`; make = () => buildLUT({ minStored: 0, maxStored: 255, center: 128, width: 256, invert: inv });
    } else {
      key = `rw|${formatWL(fr.baseWL)}|${formatWL(this.wl)}|${inv}`; make = () => buildRewindowLUT(fr.baseWL || IDENTITY_8BIT_WL, this.wl, 'LINEAR', inv);
    }
    if (key !== this.lutKey) { this.lut = make(); this.lutKey = key; if (this.preview) this.stats.previews++; }
    return this.lut;
  }
  viewSize() {
    const c = this.canvas; if (!c) return { w: 0, h: 0, dpr: 1 };
    const dpr = (typeof devicePixelRatio === 'number' && devicePixelRatio) || 1;
    return { w: c.clientWidth || 0, h: c.clientHeight || 0, dpr };
  }
  transform() {
    const v = this.viewSize(); const fr = this.frame;
    return fr ? viewTransform(fr.width, fr.height, v.w, v.h, this.zoom, this.panX, this.panY) : null;
  }
  draw() {
    const c = this.canvas; if (!c || !c.getContext) return;
    const { w, h, dpr } = this.viewSize(); if (!w || !h) return;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = '#000'; g.fillRect(0, 0, w, h);
    const fr = this.frame; if (!fr) return;
    const lut = this.currentLUT(); if (!lut || !this.off) return;
    if (this.off.width !== fr.width || this.off.height !== fr.height) { this.off.width = fr.width; this.off.height = fr.height; }
    const og = this.off.getContext('2d'); const img = og.createImageData(fr.width, fr.height);
    applyLUT(fr.samples, fr.channels, lut, img.data); og.putImageData(img, 0, 0);
    const t = viewTransform(fr.width, fr.height, w, h, this.zoom, this.panX, this.panY);
    g.imageSmoothingEnabled = t.scale < 2; g.drawImage(this.off, t.ox, t.oy, fr.width * t.scale, fr.height * t.scale);
    this.stats.draws++;
    this.lastDrawn = { index: this.index, wl: formatWL(this.wl), mode: this.mode, preview: this.preview, sample: lut.lut[Math.floor(lut.lut.length / 2)] };
    if (this.showOverlay && this.series) drawOverlay(g, t, overlaySplit(this.series.observations, this.index).drawn);
  }
}

function drawOverlay(g, t, items) {
  g.save(); g.lineWidth = 2; g.font = '600 13px system-ui, -apple-system, sans-serif'; g.textBaseline = 'bottom';
  for (const o of items) {
    const P = o.shape.points.map(p => imageToScreen(t, p[0], p[1]));
    g.strokeStyle = '#ffd23f'; g.fillStyle = '#ffd23f'; g.beginPath();
    if (o.shape.type === 'POINT') { const [x, y] = P[0]; g.moveTo(x - 7, y); g.lineTo(x + 7, y); g.moveTo(x, y - 7); g.lineTo(x, y + 7); }
    else if (o.shape.type === 'CIRCLE') { const r = Math.hypot(P[1][0] - P[0][0], P[1][1] - P[0][1]); g.arc(P[0][0], P[0][1], r, 0, Math.PI * 2); }
    else if (o.shape.type === 'RECT') { g.rect(P[0][0], P[0][1], P[1][0] - P[0][0], P[1][1] - P[0][1]); }
    else if (o.shape.type === 'ELLIPSE' && P.length >= 4) {
      const cx = (P[0][0] + P[1][0]) / 2, cy = (P[0][1] + P[1][1]) / 2, rx = Math.hypot(P[1][0] - P[0][0], P[1][1] - P[0][1]) / 2, ry = Math.hypot(P[3][0] - P[2][0], P[3][1] - P[2][1]) / 2;
      g.ellipse(cx, cy, rx, ry, Math.atan2(P[1][1] - P[0][1], P[1][0] - P[0][0]), 0, Math.PI * 2);
    } else { g.moveTo(P[0][0], P[0][1]); for (const p of P.slice(1)) g.lineTo(p[0], p[1]); for (const p of [P[0], P[P.length - 1]]) { g.moveTo(p[0] + 4, p[1]); g.arc(p[0], p[1], 4, 0, Math.PI * 2); } }
    g.stroke();
    const label = obsText(o); const [lx, ly] = P[0];
    g.lineWidth = 3; g.strokeStyle = 'rgba(0,0,0,.85)'; g.strokeText(label, lx + 6, ly - 6); g.fillText(label, lx + 6, ly - 6); g.lineWidth = 2;
  }
  g.restore();
}

// ---------------------------------------------------------------- DOM surface
const H = (ctx, v) => ctx.escape(v);

export function modeText(p) {
  const fr = p.frame; if (!fr) return '';
  if (fr.color) return 'Colour frame: the window acts as display contrast';
  if (p.kind === 'bridge') return 'Window applied by the bridge';
  if (p.kind === 'local') return p.support.wl === false ? `Window applied here on ${fr.bitDepth}-bit samples` : `Exact preview on ${fr.bitDepth}-bit samples — bridge frame pending`;
  return p.support.wl === false ? 'Window applied here on the 8-bit preview (the bridge cannot window this series)' : 'Approximate preview — waiting for the bridge frame';
}

function paneMarkup(ctx, id, label) {
  return `<figure class="iv-pane" data-pane="${id}">
    <figcaption class="iv-cap"><span class="iv-cap-l" id="iv-${id}-cap">${H(ctx, label)}</span><span class="iv-wl mono" id="iv-${id}-wl" aria-live="off"></span></figcaption>
    <canvas id="iv-${id}-canvas" class="iv-canvas" tabindex="0" role="img" aria-roledescription="image viewport" aria-label="${H(ctx, label)}: no image loaded" aria-describedby="iv-keys"></canvas>
    <div class="iv-pane-foot"><span class="iv-mode" id="iv-${id}-mode"></span><span class="iv-frame-l mono" id="iv-${id}-fl"></span></div>
  </figure>`;
}

export async function mountImaging(ctx, opts = {}) {
  const doc = ctx.document || document;
  const mount = doc.getElementById(opts.mountId || 'imaging-mount'); if (!mount) return null;
  const mock = !!ctx.state?.mockMode;
  const source = opts.source || (mock ? makeMockSource() : makeBridgeSource(ctx));
  mount.innerHTML = `<section class="iv" aria-labelledby="iv-title">
  <div class="iv-head"><h2 id="iv-title" class="iv-title">Images</h2>
    <span class="chip iv-chip" id="iv-chip">${mock ? 'Sample · synthetic phantom' : 'Live · first-party bridge'}</span>
    <div class="seg iv-tabs" role="group" aria-label="Image view"><button type="button" id="iv-tab-view" aria-pressed="true">Viewer</button><button type="button" id="iv-tab-compare" aria-pressed="false">Compare then / now</button></div></div>
  <p class="iv-status" id="iv-status" role="status">${mock ? 'Sample images are a synthetic phantom made in this page. They are not a person.' : 'Images are not loaded yet.'}</p>
  <div class="iv-load-row"${mock ? ' hidden' : ''}><button type="button" class="btn quiet" id="iv-load">Show images</button></div>
  <div class="iv-body" id="iv-body" hidden>
   <div id="iv-view">
    <div class="iv-pickers"><label class="iv-field">Study <select id="iv-study"></select></label><label class="iv-field">Series <select id="iv-series"></select></label></div>
    ${paneMarkup(ctx, 'a', 'Image')}
    <div class="iv-controls" role="group" aria-label="Image controls">
      <div class="iv-frame-row"><button type="button" class="btn small quiet" id="iv-prev" aria-label="Previous frame">‹</button>
        <input type="range" id="iv-frame" min="0" max="0" value="0" step="1" aria-label="Frame">
        <button type="button" class="btn small quiet" id="iv-next" aria-label="Next frame">›</button>
        <button type="button" class="btn small quiet" id="iv-play" aria-pressed="false">Play</button>
        <label class="iv-field iv-fps">Speed <select id="iv-fps" aria-label="Cine speed, frames per second">${Array.from({ length: FPS_MAX - FPS_MIN + 1 }, (_, i) => `<option value="${FPS_MIN + i}">${FPS_MIN + i} fps</option>`).join('')}</select></label></div>
      <div class="iv-tool-row">
        <label class="iv-field">Window <select id="iv-preset" aria-label="Window preset"></select></label>
        <button type="button" class="btn small quiet" id="iv-reset">Reset window</button>
        <button type="button" class="btn small quiet" id="iv-invert" aria-pressed="false">Invert</button>
        <div class="seg iv-drag" role="group" aria-label="Drag on the image"><button type="button" id="iv-drag-wl" aria-pressed="true">Drag: window</button><button type="button" id="iv-drag-pan" aria-pressed="false">Drag: move</button></div>
        <button type="button" class="btn small quiet" id="iv-zoom-out" aria-label="Zoom out">−</button>
        <button type="button" class="btn small quiet" id="iv-fit">Fit</button>
        <button type="button" class="btn small quiet" id="iv-zoom-in" aria-label="Zoom in">+</button>
        <button type="button" class="btn small quiet" id="iv-overlay" aria-pressed="true">Measurements</button>
      </div>
    </div>
    <div class="iv-obs" id="iv-obs" aria-label="Stored measurements for this series"></div>
   </div>
   <div id="iv-compare" hidden>
    <div class="iv-pickers"><label class="iv-field">Then <select id="iv-cmp-study-a"></select></label><label class="iv-field">Now <select id="iv-cmp-study-b"></select></label>
      <label class="iv-field">Series pair <select id="iv-cmp-pair"></select></label></div>
    <p class="iv-status" id="iv-cmp-status" role="status"></p>
    <div class="iv-split">${paneMarkup(ctx, 'b', 'Then')}${paneMarkup(ctx, 'c', 'Now')}</div>
    <div class="iv-controls" role="group" aria-label="Compare controls">
      <div class="iv-frame-row"><label class="iv-field iv-sync"><input type="checkbox" id="iv-cmp-sync" checked> Link frames</label>
        <input type="range" id="iv-cmp-frame-b" min="0" max="0" value="0" aria-label="Then frame">
        <input type="range" id="iv-cmp-frame-c" min="0" max="0" value="0" aria-label="Now frame">
        <button type="button" class="btn small quiet" id="iv-cmp-play" aria-pressed="false">Play</button></div>
      <div class="iv-tool-row"><button type="button" class="btn small quiet" id="iv-cmp-reset-b">Reset then window</button>
        <button type="button" class="btn small quiet" id="iv-cmp-reset-c">Reset now window</button>
        <button type="button" class="btn small quiet" id="iv-cmp-copy">Use then window on now</button></div>
    </div>
    <div class="iv-delta" id="iv-delta" aria-label="Stored interval changes"></div>
   </div>
   <p class="iv-keys" id="iv-keys">Drag on the image to change brightness and contrast. Keys on a focused image: ← → frame, Page Up/Down ten frames, Space play, ↑ ↓ level, [ ] width, + − zoom, 0 fit, Shift+arrows move, R reset, I invert, O measurements.</p>
  </div>
</section>`;
  const $ = id => doc.getElementById(id);
  const S = { source, studies: [], tab: 'view', pane: null, panes: {}, compare: null, playing: { a: false, cmp: false }, timers: {}, loaded: false, sync: true };
  const status = (text, el = 'iv-status') => { const n = $(el); if (n) n.textContent = text; };
  const onChange = p => { renderPaneChrome(p); if (p === S.panes.a) renderObs(); };
  for (const id of ['a', 'b', 'c']) {
    const p = new Pane({ canvas: $(`iv-${id}-canvas`), source, onChange, doc });
    p.id = id; S.panes[id] = p; wirePane(p);
  }
  S.pane = S.panes.a;

  function renderPaneChrome(p) {
    const fr = p.frame, n = p.frames();
    const wlEl = $(`iv-${p.id}-wl`); if (wlEl) wlEl.textContent = p.wl ? `W ${Math.round(p.wl.width)} · L ${Math.round(p.wl.center)}` : '';
    const modeEl = $(`iv-${p.id}-mode`);
    if (modeEl) modeEl.textContent = p.error ? errorText(p.error.status, p.error.code)
      : p.loading && !fr ? 'Loading frame…'
      : !fr ? '' : modeText(p);
    const fl = $(`iv-${p.id}-fl`); if (fl) fl.textContent = n ? `Frame ${p.index + 1} / ${n}` : '';
    const c = p.canvas; if (c) c.setAttribute('aria-label', fr && p.series ? `${p.series.modality} ${p.series.desc || p.series.id}, frame ${p.index + 1} of ${n}${p.wl ? `, window ${Math.round(p.wl.width)} level ${Math.round(p.wl.center)}` : ''}` : 'No image loaded');
    c?.setAttribute('data-mode', p.mode); c?.setAttribute('data-preview', String(!!p.preview));
    if (p === S.panes.a) {
      const r = $('iv-frame'); r.max = String(Math.max(0, n - 1)); r.value = String(p.index); r.setAttribute('aria-valuetext', n ? `Frame ${p.index + 1} of ${n}` : 'No frames');
      for (const id of ['iv-frame', 'iv-prev', 'iv-next', 'iv-play', 'iv-fps']) $(id).disabled = n <= 1;
      $('iv-invert').setAttribute('aria-pressed', String(p.invert));
      $('iv-overlay').setAttribute('aria-pressed', String(p.showOverlay));
    } else {
      const r = $(`iv-cmp-frame-${p.id}`); if (r) { r.max = String(Math.max(0, n - 1)); r.value = String(p.index); r.disabled = n <= 1; r.setAttribute('aria-valuetext', n ? `Frame ${p.index + 1} of ${n}` : 'No frames'); }
      $('iv-cmp-play').disabled = Math.max(S.panes.b.frames(), S.panes.c.frames()) <= 1;
    }
  }

  function renderObs() {
    const p = S.panes.a; const el = $('iv-obs'); if (!el) return;
    const obs = p.series?.observations || [];
    if (!p.series) { el.innerHTML = ''; return; }
    const { drawn, listed } = overlaySplit(obs, p.index);
    const li = (o, tag) => `<li data-obs="${H(ctx, o.id)}"><span class="iv-obs-t">${H(ctx, obsText(o))}</span> <span class="iv-obs-k">${H(ctx, tag)}</span></li>`;
    el.innerHTML = !obs.length ? '<p class="iv-note">No stored measurements for this series. None are drawn.</p>'
      : `<h3 class="iv-h3">Stored measurements</h3><ul class="iv-obs-list">${drawn.map(o => li(o, p.showOverlay ? 'on the image' : 'hidden on the image')).join('')}${listed.map(o => li(o, o.why === 'no_coords' ? 'no image position stored — listed only' : `on frame ${o.frame + 1}`)).join('')}</ul>`;
  }

  function renderDelta() {
    const el = $('iv-delta'); const cmp = S.compare; if (!el) return;
    if (!cmp) { el.innerHTML = ''; return; }
    const pair = cmp.pairs[Number($('iv-cmp-pair').value) || 0];
    const list = [...(pair?.deltas || []), ...cmp.deltas];
    const v = x => (x == null || x === '' ? '—' : String(x));
    el.innerHTML = `<h3 class="iv-h3">Stored interval changes</h3>` + (list.length
      ? `<ul class="iv-delta-list">${list.map(d => `<li data-delta="${H(ctx, d.id)}"><span class="iv-d-l">${H(ctx, d.label)}</span><span class="iv-d-v mono">${H(ctx, v(d.then))} → ${H(ctx, v(d.now))}${d.unit ? ' ' + H(ctx, d.unit) : ''}</span><span class="iv-d-c mono">${H(ctx, d.change == null ? '' : `change ${d.change}${d.unit ? ' ' + d.unit : ''}`)}</span>${d.interval ? `<span class="iv-d-i">${H(ctx, d.interval)}</span>` : ''}</li>`).join('')}</ul><p class="iv-note">Shown as stored. This page does not measure or compute change.</p>`
      : '<p class="iv-note">No stored interval-change observations for this pair. Nothing is computed here.</p>');
  }

  function seriesById(id) { for (const st of S.studies) for (const se of st.series) if (se.id === id) return se; return null; }

  function fillStudies() {
    const opt = (v, t) => `<option value="${H(ctx, v)}">${H(ctx, t)}</option>`;
    const studyLabel = st => [st.label || st.study, st.date, st.modalities.join('/')].filter(Boolean).join(' · ');
    $('iv-study').innerHTML = S.studies.map(st => opt(st.study, studyLabel(st))).join('');
    $('iv-cmp-study-a').innerHTML = S.studies.map(st => opt(st.study, studyLabel(st))).join('');
    $('iv-cmp-study-b').innerHTML = S.studies.map(st => opt(st.study, studyLabel(st))).join('');
    // default pair: newest study = "now", the next older = "then" (dates as stored; undated sort last)
    const byDate = [...S.studies].sort((x, y) => (y.date || '').localeCompare(x.date || ''));
    if (byDate.length > 1) { $('iv-cmp-study-a').value = byDate[1].study; $('iv-cmp-study-b').value = byDate[0].study; }
    $('iv-tab-compare').disabled = S.studies.length < 2;
    if (S.studies.length < 2) $('iv-tab-compare').title = 'Compare needs two studies';
  }
  function fillSeries() {
    const st = S.studies.find(s => s.study === $('iv-study').value) || S.studies[0];
    $('iv-series').innerHTML = (st?.series || []).map(se => `<option value="${H(ctx, se.id)}">${H(ctx, [se.modality, se.desc || se.id, `${se.frames} frame${se.frames === 1 ? '' : 's'}`].join(' · '))}</option>`).join('');
    $('iv-series').disabled = !(st?.series.length);
  }
  function fillPresets() {
    const p = S.panes.a; const list = presetsFor(p.series, p.rawFrame() || p.frame);
    $('iv-preset').innerHTML = list.map(x => `<option value="${H(ctx, x.id)}">${H(ctx, x.label)}</option>`).join('');
    S.presets = list;
  }
  async function pickSeries() {
    stopCine('a');
    const se = seriesById($('iv-series').value);
    fillPresets(); $('iv-fps').value = String(se?.fps || FPS_DEFAULT);
    $('iv-a-cap').textContent = se ? `${se.modality} · ${se.desc || se.id}` : 'Image';
    await S.panes.a.setSeries(se); fillPresets();
    if (se && !se.observations.length && !S.panes.a.error) renderObs();
  }

  async function load() {
    if (S.loading) return; S.loading = true;
    $('iv-load') && ($('iv-load').disabled = true);
    status('Loading image list…');
    try {
      const res = await source.studies();
      if (!res.ok) throw Object.assign(new Error('bad_shape'), { status: 502, code: 'bad_shape' });
      let studies = res.studies.filter(st => st.series.length), hiddenNote = '';
      if (source.kind !== 'mock') {
        const link = linkStudies(studies, ctx.state?.subject);
        studies = link.shown; S.hidden = link.hidden.length;
        if (S.hidden) hiddenNote = ` ${S.hidden} stored stud${S.hidden === 1 ? 'y is' : 'ies are'} not linked to this ${link.mode} subject and ${S.hidden === 1 ? 'is' : 'are'} not shown.`;
      }
      S.studies = studies;
      if (!S.studies.length) { status(`No images are linked to this subject yet.${hiddenNote}`); S.loaded = true; return; }
      const nSeries = S.studies.reduce((a, st) => a + st.series.length, 0);
      status(`${S.studies.length} stud${S.studies.length === 1 ? 'y' : 'ies'}, ${nSeries} series.${res.dropped ? ` ${res.dropped} entr${res.dropped === 1 ? 'y was' : 'ies were'} incomplete and not shown.` : ''}${hiddenNote}${mock ? ' Synthetic phantom — not a person.' : ''}`);
      $('iv-body').hidden = false; $('iv-load').closest('.iv-load-row').hidden = true;
      fillStudies(); fillSeries(); await pickSeries(); S.loaded = true;
    } catch (e) {
      status(errorText(e.status ?? 0, e.code));
      $('iv-load').closest('.iv-load-row').hidden = false; $('iv-load').disabled = false; $('iv-load').textContent = 'Try again';
    } finally { S.loading = false; }
  }

  // ---- cine
  function stopCine(which) { clearTimeout(S.timers[which]); S.timers[which] = null; S.playing[which] = false; const b = $(which === 'a' ? 'iv-play' : 'iv-cmp-play'); if (b) { b.setAttribute('aria-pressed', 'false'); b.textContent = 'Play'; } }
  function startCine(which) {
    const b = $(which === 'a' ? 'iv-play' : 'iv-cmp-play');
    S.playing[which] = true; b.setAttribute('aria-pressed', 'true'); b.textContent = 'Pause';
    // fixed cadence (drift-free): the next frame is due one interval after the previous due time;
    // if decoding fell behind by more than one interval we re-anchor instead of bursting.
    const clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());
    let due = clock();
    const tick = async () => {
      if (!S.playing[which]) return;
      let fps;
      if (which === 'a') {
        const p = S.panes.a; const n = Math.max(1, p.frames()); fps = clampFps($('iv-fps').value);
        await p.load((p.index + 1) % n);
        for (let k = 1; k <= 3; k++) p.load((p.index + k) % n, { prefetch: true });
      } else {
        const lead = S.panes.b.frames() >= S.panes.c.frames() ? S.panes.b : S.panes.c;
        fps = clampFps(lead.series?.fps || FPS_DEFAULT);
        await setCmpFrame(lead, (lead.index + 1) % Math.max(1, lead.frames()));
      }
      S.cineTicks = (S.cineTicks || 0) + 1;
      if (!S.playing[which]) return;
      const step = 1000 / fps, now = clock(); due += step; if (now - due > step) due = now;
      S.timers[which] = setTimeout(tick, Math.max(0, due - now));
    };
    tick();
  }
  async function stepFrame(p, delta, absolute) {
    const n = p.frames(); if (!n) return;
    const i = absolute != null ? Math.min(n - 1, Math.max(0, absolute)) : Math.min(n - 1, Math.max(0, p.index + delta));
    if (p === S.panes.a) await p.load(i); else await setCmpFrame(p, i);
  }
  async function setCmpFrame(p, i) {
    const other = p === S.panes.b ? S.panes.c : S.panes.b;
    const jobs = [p.load(i)];
    if (S.sync && other.series) jobs.push(other.load(syncIndex(i, p.frames(), other.frames())));
    await Promise.all(jobs);
  }

  // ---- pane input
  function wirePane(p) {
    const c = p.canvas; if (!c) return;
    let drag = null;
    c.addEventListener('contextmenu', e => e.preventDefault());
    c.addEventListener('pointerdown', e => {
      if (!p.frame) return;
      c.focus({ preventScroll: true });
      const pan = p.dragMode === 'pan' || e.button === 1 || e.button === 2 || e.shiftKey;
      drag = { x: e.clientX, y: e.clientY, pan, wl: { ...p.wl }, panX: p.panX, panY: p.panY, range: p.range(), moved: false };
      try { c.setPointerCapture(e.pointerId); } catch { /* synthetic events */ }
      e.preventDefault();
    });
    c.addEventListener('pointermove', e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 0) drag.moved = true;
      if (drag.pan) { p.panX = drag.panX + dx; p.panY = drag.panY + dy; p.draw(); }
      else p.setWL(dragWL(drag.wl, dx, dy, drag.range), { interactive: true });
    });
    const end = e => { if (!drag) return; const wasWL = !drag.pan && drag.moved; drag = null; try { c.releasePointerCapture(e.pointerId); } catch { /* */ } if (wasWL) p.wlDebounce.flush(); };
    c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end);
    c.addEventListener('dblclick', () => { p.zoom = 1; p.panX = 0; p.panY = 0; p.draw(); });
    c.addEventListener('wheel', e => {
      if (!p.frame || !(e.ctrlKey || e.metaKey)) return;              // plain wheel keeps scrolling the page
      e.preventDefault(); const r = c.getBoundingClientRect(); const v = p.viewSize();
      Object.assign(p, zoomAt(p, { w: p.frame.width, h: p.frame.height }, { w: v.w, h: v.h }, p.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15), e.clientX - r.left, e.clientY - r.top)); p.draw();
    }, { passive: false });
    c.addEventListener('keydown', e => {
      const a = keyAction(e); if (!a || !p.series) return;
      e.preventDefault();
      const step = Math.max(1, p.range() / 64);
      switch (a.type) {
        case 'frame': stepFrame(p, a.delta); break;
        case 'frameTo': stepFrame(p, 0, a.index === Infinity ? p.frames() - 1 : a.index); break;
        case 'play': {
          // F-VQA-04: keyboard cine respects the SAME gate as the (disabled) Play button:
          // a 1-frame series must never start the loop (was: invisible same-frame loop with
          // aria-pressed=true on a disabled control). Stopping is always allowed.
          const w = p === S.panes.a ? 'a' : 'cmp';
          const n = w === 'a' ? S.panes.a.frames() : Math.max(S.panes.b.frames(), S.panes.c.frames());
          if (!S.playing[w] && n <= 1) break;
          S.playing[w] ? stopCine(w) : startCine(w); break;
        }
        case 'level': if (!p.wl) break; p.setWL({ center: p.wl.center + a.delta * step, width: p.wl.width }, { interactive: true }); break;   // F-VQA-02: inert until a window exists
        case 'width': if (!p.wl) break; p.setWL({ center: p.wl.center, width: p.wl.width + a.delta * step * 2 }, { interactive: true }); break;
        case 'zoom': { const v = p.viewSize(); if (p.frame) Object.assign(p, zoomAt(p, { w: p.frame.width, h: p.frame.height }, v, p.zoom * a.factor, v.w / 2, v.h / 2)); p.draw(); break; }
        case 'fit': p.zoom = 1; p.panX = 0; p.panY = 0; p.draw(); break;
        case 'pan': p.panX += a.dx; p.panY += a.dy; p.draw(); break;
        case 'resetWL': p.resetWL(); break;
        case 'invert': p.invert = !p.invert; p.draw(); p.onChange(p); break;
        case 'overlay': p.showOverlay = !p.showOverlay; p.draw(); p.onChange(p); break;
      }
    });
  }

  // ---- compare
  async function loadCompare() {
    stopCine('cmp');
    const a = $('iv-cmp-study-a').value, b = $('iv-cmp-study-b').value;
    if (!a || !b || a === b) { S.compare = null; $('iv-cmp-pair').innerHTML = ''; status(a === b ? 'Choose two different studies to compare.' : '', 'iv-cmp-status'); await Promise.all([S.panes.b.setSeries(null), S.panes.c.setSeries(null)]); renderDelta(); return; }
    status('Looking for comparable series…', 'iv-cmp-status');
    try { S.compare = await source.compare(a, b); }
    catch (e) { S.compare = null; status(errorText(e.status ?? 0, e.code), 'iv-cmp-status'); renderDelta(); return; }
    const cmp = S.compare;
    $('iv-cmp-pair').innerHTML = cmp.pairs.map((p, i) => { const sa = seriesById(p.a), sb = seriesById(p.b); return `<option value="${i}">${H(ctx, [p.modality || sa?.modality || '', sa?.desc || p.a, '↔', sb?.desc || p.b].filter(Boolean).join(' '))}</option>`; }).join('');
    $('iv-cmp-pair').disabled = !cmp.pairs.length;
    if (!cmp.comparable || !cmp.pairs.length) {
      status(cmp.reason ? `No comparable series: ${cmp.reason}` : 'No comparable series between these studies. Nothing is paired by guess.', 'iv-cmp-status');
      await Promise.all([S.panes.b.setSeries(null), S.panes.c.setSeries(null)]); renderDelta(); return;
    }
    await pickPair();
  }
  async function pickPair() {
    stopCine('cmp');
    const pair = S.compare?.pairs[Number($('iv-cmp-pair').value) || 0]; if (!pair) return;
    const sa = seriesById(pair.a), sb = seriesById(pair.b);
    const missing = [!sa && pair.a, !sb && pair.b].filter(Boolean);
    status(missing.length ? `A paired series is not in the image list (${missing.length}). It is not shown.` : (pair.label ? `Paired by: ${pair.label}` : 'Paired by the bridge.'), 'iv-cmp-status');
    $('iv-b-cap').textContent = sa ? `Then · ${sa.modality} · ${sa.desc || sa.id}` : 'Then';
    $('iv-c-cap').textContent = sb ? `Now · ${sb.modality} · ${sb.desc || sb.id}` : 'Now';
    await Promise.all([S.panes.b.setSeries(sa), S.panes.c.setSeries(sb)]);
    renderDelta();
  }
  function setTab(tab) {
    S.tab = tab; $('iv-view').hidden = tab !== 'view'; $('iv-compare').hidden = tab !== 'compare';
    $('iv-tab-view').setAttribute('aria-pressed', String(tab === 'view')); $('iv-tab-compare').setAttribute('aria-pressed', String(tab === 'compare'));
    stopCine('a'); stopCine('cmp');
    if (tab === 'compare' && !S.compare && S.studies.length > 1) loadCompare();
    requestRedraw();
  }
  function requestRedraw() { (typeof requestAnimationFrame === 'function' ? requestAnimationFrame : f => setTimeout(f, 0))(() => { for (const p of Object.values(S.panes)) { p.draw(); renderPaneChrome(p); } }); }

  // ---- wire controls
  $('iv-load').onclick = load;
  $('iv-tab-view').onclick = () => setTab('view');
  $('iv-tab-compare').onclick = () => setTab('compare');
  $('iv-study').onchange = async () => { fillSeries(); await pickSeries(); };
  $('iv-series').onchange = pickSeries;
  $('iv-frame').oninput = e => S.panes.a.load(Number(e.target.value));
  $('iv-prev').onclick = () => stepFrame(S.panes.a, -1);
  $('iv-next').onclick = () => stepFrame(S.panes.a, 1);
  $('iv-play').onclick = () => (S.playing.a ? stopCine('a') : startCine('a'));
  $('iv-fps').onchange = () => { $('iv-fps').value = String(clampFps($('iv-fps').value)); };
  $('iv-preset').onchange = () => S.panes.a.resetWL(S.presets.find(x => x.id === $('iv-preset').value));
  $('iv-reset').onclick = () => { $('iv-preset').value = S.presets[0]?.id || 'auto'; S.panes.a.resetWL(S.presets[0]); };
  $('iv-invert').onclick = () => { const p = S.panes.a; p.invert = !p.invert; p.draw(); p.onChange(p); };
  $('iv-overlay').onclick = () => { const p = S.panes.a; p.showOverlay = !p.showOverlay; p.draw(); p.onChange(p); };
  const dragMode = m => { for (const p of Object.values(S.panes)) p.dragMode = m; $('iv-drag-wl').setAttribute('aria-pressed', String(m === 'wl')); $('iv-drag-pan').setAttribute('aria-pressed', String(m === 'pan')); };
  $('iv-drag-wl').onclick = () => dragMode('wl'); $('iv-drag-pan').onclick = () => dragMode('pan');
  const zoomBy = f => { const p = S.panes.a; if (!p.frame) return; const v = p.viewSize(); Object.assign(p, zoomAt(p, { w: p.frame.width, h: p.frame.height }, v, p.zoom * f, v.w / 2, v.h / 2)); p.draw(); };
  $('iv-zoom-in').onclick = () => zoomBy(1.25); $('iv-zoom-out').onclick = () => zoomBy(0.8);
  $('iv-fit').onclick = () => { const p = S.panes.a; p.zoom = 1; p.panX = 0; p.panY = 0; p.draw(); };
  $('iv-cmp-study-a').onchange = loadCompare; $('iv-cmp-study-b').onchange = loadCompare; $('iv-cmp-pair').onchange = pickPair;
  $('iv-cmp-sync').onchange = e => { S.sync = e.target.checked; };
  $('iv-cmp-frame-b').oninput = e => setCmpFrame(S.panes.b, Number(e.target.value));
  $('iv-cmp-frame-c').oninput = e => setCmpFrame(S.panes.c, Number(e.target.value));
  $('iv-cmp-play').onclick = () => (S.playing.cmp ? stopCine('cmp') : startCine('cmp'));
  $('iv-cmp-reset-b').onclick = () => S.panes.b.resetWL(); $('iv-cmp-reset-c').onclick = () => S.panes.c.resetWL();
  $('iv-cmp-copy').onclick = () => { if (S.panes.b.wl && S.panes.c.series) S.panes.c.setWL({ ...S.panes.b.wl }); };
  if (typeof ResizeObserver === 'function') { const ro = new ResizeObserver(() => requestRedraw()); for (const p of Object.values(S.panes)) if (p.canvas) ro.observe(p.canvas); }
  // a different subject (register / sign-out) never inherits the previous subject's image list
  let lastSubject = ctx.state?.subject?.subject_id || null;
  function resetPanel() {
    stopCine('a'); stopCine('cmp'); S.studies = []; S.compare = null; S.loaded = false; S.hidden = 0;
    for (const p of Object.values(S.panes)) p.setSeries(null);
    $('iv-body').hidden = true; const row = $('iv-load').closest('.iv-load-row'); row.hidden = false;
    $('iv-load').disabled = false; $('iv-load').textContent = 'Show images'; status('Images are not loaded yet.'); setTab('view');
  }
  ctx.on?.('state', st => { if (mock) return; const id = st?.subject?.subject_id || null; if (id !== lastSubject) { lastSubject = id; if (S.loaded || S.studies.length) resetPanel(); } });
  ctx.on?.('stage', n => { if (n !== 5) { stopCine('a'); stopCine('cmp'); } else requestRedraw(); });

  const api = { S, load, setTab, loadCompare, panes: S.panes, source,
    snapshot: () => ({ tab: S.tab, loaded: S.loaded, studies: S.studies.length, hidden: S.hidden || 0, playing: { ...S.playing }, cineTicks: S.cineTicks || 0, sync: S.sync,
      compare: S.compare ? { comparable: S.compare.comparable, pairs: S.compare.pairs.length, deltas: S.compare.pairs.reduce((a, p) => a + p.deltas.length, S.compare.deltas.length) } : null,
      source: { kind: source.kind, ...source.stats },
      panes: Object.fromEntries(Object.entries(S.panes).map(([k, p]) => [k, { series: p.series?.id || null, index: p.index, frames: p.frames(), wl: p.wl ? formatWL(p.wl) : null, mode: p.mode, preview: p.preview, invert: p.invert, photometric: p.series?.photometric || null, frameInvert: p.frame ? (p.frame.invert == null ? null : !!p.frame.invert) : null, displayInvert: p.frame ? p.presentationInvert(p.frame) : null, zoom: Math.round(p.zoom * 1000) / 1000, panX: Math.round(p.panX), panY: Math.round(p.panY), overlay: p.showOverlay, dragMode: p.dragMode, error: p.error ? (p.error.status ?? p.error.message) : null, stats: { ...p.stats }, lastDrawn: p.lastDrawn, support: { ...p.support }, kind: p.kind }])) }) };
  if (typeof window !== 'undefined') window.BALM = Object.assign(window.BALM || {}, { imaging: api });
  mount.dataset.imagingReady = 'true';
  if (mock) await load();
  return api;
}

export default { mountImaging, VOI_FUNCTIONS };
