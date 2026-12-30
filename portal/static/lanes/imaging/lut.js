// BALM imaging LUT core — pure, isomorphic (browser + node), zero dependencies.
// Ported from reference/spine-shell/imaging-lut.js (VIEWER-UI seat) for the
// alpha imaging lane. No DOM, no network. Everything here is testable in node.
//
// Pipeline (DICOM PS3.3 C.11 / PS3.4 N.2 grayscale display pipeline):
//   stored value --Modality LUT (rescale slope/intercept)--> modality value
//                --VOI LUT (window/level: LINEAR | LINEAR_EXACT | SIGMOID | explicit table)--> VOI value
//                --Presentation LUT (MONOCHROME1 => INVERSE)--> 8-bit display value
// 16-bit sample decoding is done by a small PNG decoder (decodePNG) because browsers
// collapse 16-bit PNG to 8 bits in <img>/createImageBitmap; we need the real samples.

export const VOI_FUNCTIONS = Object.freeze(['LINEAR', 'LINEAR_EXACT', 'SIGMOID']);
export const MAX_LUT_ENTRIES = 1 << 17;      // 131072: covers signed or unsigned 16-bit ranges

// ---------------------------------------------------------------- window/level helpers
export function clampWidth(w) { const n = Number(w); return Number.isFinite(n) ? Math.max(1, n) : 1; }

export function parseWL(value) {
  if (value == null) return null;
  const s = String(value).trim();
  const m = s.match(/^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$/);
  if (!m) return null;
  const center = Number(m[1]), width = Number(m[2]);
  if (!Number.isFinite(center) || !Number.isFinite(width) || width < 1) return null;
  return { center, width };
}

export function formatWL(wl) {
  if (!wl) return '';
  const r = n => (Math.abs(n - Math.round(n)) < 1e-9 ? String(Math.round(n)) : String(Math.round(n * 100) / 100));
  return `${r(wl.center)},${r(clampWidth(wl.width))}`;
}

// One VOI evaluation for a single modality value x. Output in [ymin, ymax].
export function voi(x, center, width, fn = 'LINEAR', ymin = 0, ymax = 255) {
  const c = Number(center);
  const span = ymax - ymin;
  if (fn === 'LINEAR_EXACT') {
    const w = Math.max(Number(width), Number.EPSILON);
    if (x <= c - w / 2) return ymin;
    if (x > c + w / 2) return ymax;
    return ((x - c) / w + 0.5) * span + ymin;
  }
  if (fn === 'SIGMOID') {
    const w = Math.max(Number(width), Number.EPSILON);
    return span / (1 + Math.exp(-4 * (x - c) / w)) + ymin;
  }
  // LINEAR (default) — PS3.3 C.11.2.1.2.1, width >= 1
  const w = clampWidth(width);
  if (w === 1) return x <= c - 0.5 ? ymin : ymax;   // degenerate: threshold at center
  const lo = c - 0.5 - (w - 1) / 2, hi = c - 0.5 + (w - 1) / 2;
  if (x <= lo) return ymin;                          // lower bound INCLUSIVE (v <= lo)
  if (x > hi) return ymax;                           // upper bound EXCLUSIVE
  return (x - lo) * span / (w - 1) + ymin;
}

// Explicit VOI LUT table (VOI LUT Sequence): descriptor [entries, firstMapped, bitsPerEntry].
// entries==0 means 65536 per the standard.
export function explicitVOI(x, descriptor, data) {
  const n = descriptor[0] === 0 ? 65536 : descriptor[0];
  const first = descriptor[1];
  const bits = descriptor[2] || 16;
  const top = (2 ** bits) - 1;
  const i = Math.round(x) - first;
  const v = i <= 0 ? data[0] : (i >= n - 1 ? data[Math.min(n, data.length) - 1] : data[i]);
  return (v / top) * 255;
}

// Build a stored-value -> 8-bit display LUT. Index = stored - minStored.
export function buildLUT(opts = {}) {
  const minStored = Math.floor(opts.minStored ?? 0);
  const maxStored = Math.floor(opts.maxStored ?? 255);
  if (!(maxStored >= minStored)) throw new Error('lut_range_invalid');
  const size = maxStored - minStored + 1;
  if (size > MAX_LUT_ENTRIES) throw new Error('lut_range_too_large');
  const slope = Number.isFinite(Number(opts.slope)) && Number(opts.slope) !== 0 ? Number(opts.slope) : 1;
  const intercept = Number.isFinite(Number(opts.intercept)) ? Number(opts.intercept) : 0;
  const fn = VOI_FUNCTIONS.includes(opts.fn) ? opts.fn : 'LINEAR';
  const invert = !!opts.invert;
  const table = opts.voiTable && Array.isArray(opts.voiTable.descriptor) && opts.voiTable.data ? opts.voiTable : null;
  const center = Number(opts.center ?? 127.5), width = Number(opts.width ?? 256);
  const lut = new Uint8ClampedArray(size);
  for (let i = 0; i < size; i++) {
    const x = (i + minStored) * slope + intercept;
    let y = table ? explicitVOI(x, table.descriptor, table.data) : voi(x, center, width, fn);
    if (invert) y = 255 - y;
    lut[i] = y;                                     // Uint8ClampedArray rounds half-to-even + clamps
  }
  return { lut, minStored, maxStored, slope, intercept, fn, invert, center, width, explicit: !!table };
}

// Preview LUT for an 8-bit frame that the bridge ALREADY windowed at oldWL: invert the old
// LINEAR window back to modality space, then apply the new window. Information outside the
// old window is clipped (honest approximation until the bridge returns the authoritative frame).
export function buildRewindowLUT(oldWL, newWL, fn = 'LINEAR', invert = false) {
  const lut = new Uint8ClampedArray(256);
  const ow = clampWidth(oldWL.width), oc = Number(oldWL.center);
  for (let v = 0; v < 256; v++) {
    const x = (v / 255 - 0.5) * Math.max(ow - 1, 1) + oc - 0.5;
    let y = voi(x, newWL.center, newWL.width, fn);
    if (invert) y = 255 - y;
    lut[v] = y;
  }
  return { lut, minStored: 0, maxStored: 255, approximate: true };
}

// Apply LUT to decoded samples, write RGBA into out (Uint8ClampedArray, length = pixels*4).
// channels 1/2 = grayscale (+alpha ignored). channels 3/4 = color: LUT applied per channel
// as display contrast (VOI is defined for grayscale only — caller labels it).
export function applyLUT(samples, channels, lutObj, out) {
  const { lut, minStored } = lutObj;
  const n = lut.length - 1;
  const pixels = Math.floor(samples.length / channels);
  if (out.length < pixels * 4) throw new Error('lut_out_too_small');
  if (channels <= 2) {
    for (let p = 0, s = 0, o = 0; p < pixels; p++, s += channels, o += 4) {
      let i = samples[s] - minStored; i = i < 0 ? 0 : (i > n ? n : i);
      const g = lut[i]; out[o] = g; out[o + 1] = g; out[o + 2] = g; out[o + 3] = 255;
    }
  } else {
    for (let p = 0, s = 0, o = 0; p < pixels; p++, s += channels, o += 4) {
      for (let k = 0; k < 3; k++) {
        let i = samples[s + k] - minStored; i = i < 0 ? 0 : (i > n ? n : i);
        out[o + k] = lut[i];
      }
      out[o + 3] = 255;
    }
  }
  return out;
}

export function sampleRange(samples, channels = 1) {
  let lo = Infinity, hi = -Infinity;
  for (let s = 0; s < samples.length; s += channels) { const v = samples[s]; if (v < lo) lo = v; if (v > hi) hi = v; }
  if (lo === Infinity) return { min: 0, max: 0 };
  return { min: lo, max: hi };
}

// Auto window from the modality-value histogram (percentile clip, default 0.5%..99.5%).
export function autoWindow(samples, channels = 1, opts = {}) {
  const slope = Number(opts.slope) || 1, intercept = Number(opts.intercept) || 0;
  const lowP = opts.low ?? 0.005, highP = opts.high ?? 0.995;
  const { min, max } = sampleRange(samples, channels);
  if (min === max) { const v = min * slope + intercept; return { center: v, width: 1, flat: true }; }
  const size = max - min + 1;
  let lo = min, hi = max;
  if (size <= MAX_LUT_ENTRIES && Number.isInteger(min) && Number.isInteger(max)) {
    const hist = new Uint32Array(size); let total = 0;
    for (let s = 0; s < samples.length; s += channels) { hist[samples[s] - min]++; total++; }
    const tLo = total * lowP, tHi = total * highP; let acc = 0; lo = null; hi = null;
    for (let i = 0; i < size; i++) { acc += hist[i]; if (lo === null && acc > tLo) lo = i + min; if (hi === null && acc >= tHi) { hi = i + min; break; } }
    if (hi === null) hi = max; if (lo === null) lo = min;
    if (hi < lo) { lo = min; hi = max; }
  }
  const a = lo * slope + intercept, b = hi * slope + intercept;
  const low = Math.min(a, b), high = Math.max(a, b);
  return { center: (low + high) / 2 + 0.5, width: Math.max(1, high - low + 1), flat: false };
}

// Mouse-drag window/level: horizontal = width, vertical = center (radiology convention:
// drag right widens, drag down raises the level). Sensitivity scales with the data range.
export function dragWL(start, dx, dy, range = 256) {
  const k = Math.max(range / 512, 0.25);
  return { center: start.center + dy * k, width: clampWidth(start.width + dx * k) };
}

// ---------------------------------------------------------------- PNG decoder (8/16-bit)
const PNG_SIG = [137, 80, 78, 71, 13, 10, 26, 10];
let CRC_TABLE = null;
export function crc32(bytes, start = 0, end = bytes.length) {
  if (!CRC_TABLE) {
    CRC_TABLE = new Uint32Array(256);
    for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; CRC_TABLE[n] = c >>> 0; }
  }
  let c = 0xffffffff;
  for (let i = start; i < end; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export function isPNG(bytes) { return bytes && bytes.length >= 8 && PNG_SIG.every((b, i) => bytes[i] === b); }
export function isJPEG(bytes) { return bytes && bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff; }

export async function browserInflate(data) {
  if (typeof DecompressionStream !== 'function') throw new Error('inflate_unavailable');
  const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate'));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function paeth(a, b, c) { const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c); return pa <= pb && pa <= pc ? a : (pb <= pc ? b : c); }

// Returns {width,height,bitDepth,colorType,channels,samples,text}. samples: Uint16Array for
// 16-bit, Uint8Array otherwise (palette expanded to RGB; sub-byte gray unpacked).
export async function decodePNG(bytes, { inflate = browserInflate, verifyCRC = true } = {}) {
  const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  if (!isPNG(u8)) throw new Error('png_signature');
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  let off = 8, ihdr = null, palette = null; const idat = []; const text = {};
  while (off + 12 <= u8.length) {
    const len = dv.getUint32(off); const type = String.fromCharCode(u8[off + 4], u8[off + 5], u8[off + 6], u8[off + 7]);
    const ds = off + 8, de = ds + len;
    if (de + 4 > u8.length) throw new Error('png_truncated');
    if (verifyCRC && crc32(u8, off + 4, de) !== dv.getUint32(de)) throw new Error('png_crc');
    if (type === 'IHDR') {
      ihdr = { width: dv.getUint32(ds), height: dv.getUint32(ds + 4), bitDepth: u8[ds + 8], colorType: u8[ds + 9], interlace: u8[ds + 12] };
    } else if (type === 'PLTE') palette = u8.subarray(ds, de);
    else if (type === 'IDAT') idat.push(u8.subarray(ds, de));
    else if (type === 'tEXt') {
      const chunk = u8.subarray(ds, de); const z = chunk.indexOf(0);
      if (z > 0) text[String.fromCharCode(...chunk.subarray(0, z))] = String.fromCharCode(...chunk.subarray(z + 1));
    } else if (type === 'IEND') break;
    off = de + 4;
  }
  if (!ihdr) throw new Error('png_no_ihdr');
  const { width, height, bitDepth, colorType, interlace } = ihdr;
  if (interlace) throw new Error('png_interlaced_unsupported');
  const ch = { 0: 1, 2: 3, 3: 1, 4: 2, 6: 4 }[colorType];
  if (!ch) throw new Error('png_colortype');
  if (![1, 2, 4, 8, 16].includes(bitDepth)) throw new Error('png_bitdepth');
  if (!width || !height || width * height > 64e6) throw new Error('png_dimensions');
  let total = 0; for (const c of idat) total += c.length;
  const z = new Uint8Array(total); { let p = 0; for (const c of idat) { z.set(c, p); p += c.length; } }
  const raw = await inflate(z);
  const bpp = Math.max(1, Math.ceil(ch * bitDepth / 8));
  const stride = Math.ceil(width * ch * bitDepth / 8);
  if (raw.length < (stride + 1) * height) throw new Error('png_short_data');
  const img = new Uint8Array(stride * height);
  for (let y = 0; y < height; y++) {
    const f = raw[y * (stride + 1)], src = y * (stride + 1) + 1, dst = y * stride, up = dst - stride;
    for (let x = 0; x < stride; x++) {
      const r = raw[src + x];
      const a = x >= bpp ? img[dst + x - bpp] : 0, b = y ? img[up + x] : 0, c = (x >= bpp && y) ? img[up + x - bpp] : 0;
      let v;
      switch (f) {
        case 0: v = r; break;
        case 1: v = r + a; break;
        case 2: v = r + b; break;
        case 3: v = r + ((a + b) >> 1); break;
        case 4: v = r + paeth(a, b, c); break;
        default: throw new Error('png_filter');
      }
      img[dst + x] = v & 0xff;
    }
  }
  let samples, channels = ch;
  if (bitDepth === 16) {
    samples = new Uint16Array(width * height * ch);
    for (let i = 0, j = 0; i < samples.length; i++, j += 2) samples[i] = (img[j] << 8) | img[j + 1];
  } else if (bitDepth === 8 && colorType !== 3) {
    samples = img;
  } else {
    const per = width * ch; const vals = new Uint8Array(width * height * ch); const mask = (1 << bitDepth) - 1;
    for (let y = 0; y < height; y++) for (let i = 0; i < per; i++) {
      const bit = i * bitDepth; const byte = img[y * stride + (bit >> 3)];
      vals[y * per + i] = bitDepth === 8 ? byte : (byte >> (8 - bitDepth - (bit & 7))) & mask;
    }
    if (colorType === 3) {
      if (!palette) throw new Error('png_no_palette');
      samples = new Uint8Array(width * height * 3); channels = 3;
      for (let p = 0; p < width * height; p++) { const k = vals[p] * 3; samples[p * 3] = palette[k]; samples[p * 3 + 1] = palette[k + 1]; samples[p * 3 + 2] = palette[k + 2]; }
    } else if (colorType === 0 && bitDepth < 8) {
      // scale sub-byte gray to 0..255 so it windows like an 8-bit frame
      samples = new Uint8Array(vals.length); for (let i = 0; i < vals.length; i++) samples[i] = Math.round(vals[i] * 255 / mask);
    } else samples = vals;
  }
  return { width, height, bitDepth: colorType === 3 || (colorType === 0 && bitDepth < 8) ? 8 : bitDepth, colorType, channels, samples, text };
}

// Is a decoded RGB(A) frame actually gray (R==G==B everywhere)? Ultrasound exports often are.
export function isGrayRGB(dec) {
  if (dec.channels < 3) return true;
  const s = dec.samples, c = dec.channels;
  for (let i = 0; i < s.length; i += c) if (s[i] !== s[i + 1] || s[i] !== s[i + 2]) return false;
  return true;
}

export function toGray(dec) {
  if (dec.channels === 1) return dec;
  const n = dec.width * dec.height, out = new (dec.bitDepth === 16 ? Uint16Array : Uint8Array)(n);
  for (let p = 0; p < n; p++) out[p] = dec.samples[p * dec.channels];
  return { ...dec, channels: 1, samples: out };
}

// Metadata the bridge may put in PNG tEXt chunks (all optional; absent => identity defaults).
// invert: true/false when the frame DECLARES a photometric, null when silent — the viewer treats
// null as "no frame-level knowledge; fall back to the series manifest".
export function frameMeta(text = {}) {
  const num = k => (text[k] != null && text[k] !== '' && Number.isFinite(Number(text[k])) ? Number(text[k]) : null);
  const photometric = String(text['balm:photometric'] || text.photometric || '').toUpperCase();
  const fn = String(text['balm:voi_function'] || '').toUpperCase();
  const spacing = String(text['balm:pixel_spacing'] || '');
  const sp = spacing.match(/^(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)$/);
  return {
    slope: num('balm:rescale_slope') ?? 1,
    intercept: num('balm:rescale_intercept') ?? 0,
    windowed: /^(1|true|yes)$/i.test(String(text['balm:windowed'] ?? '')),
    wl: parseWL(text['balm:wl'] || ''),
    photometric: photometric || null,
    invert: photometric ? photometric === 'MONOCHROME1' : null,
    pixelSpacing: sp ? [Number(sp[1]), Number(sp[2])] : null,
    fn: VOI_FUNCTIONS.includes(fn) ? fn : 'LINEAR',
  };
}
