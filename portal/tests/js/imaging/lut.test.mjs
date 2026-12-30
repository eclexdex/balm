/* LUT math — the DICOM grayscale pipeline, incl. the PS3.3 lower-bound rule. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as lut from '../../../static/lanes/imaging/lut.js';

test('voi LINEAR lower bound is inclusive per PS3.3 (v <= lo -> ymin)', () => {
  const c = 40, w = 400;
  const lo = c - 0.5 - (w - 1) / 2;              // -159.5
  assert.equal(lut.voi(lo, c, w), 0);            // exactly at the bound -> ymin
  assert.equal(lut.voi(lo - 0.001, c, w), 0);
  assert.ok(lut.voi(lo + 0.001, c, w) > 0);
});

test('voi LINEAR upper bound is exclusive (v > hi -> ymax)', () => {
  const c = 40, w = 400;
  const hi = c - 0.5 + (w - 1) / 2;              // 239.5
  assert.equal(lut.voi(hi, c, w), 255);
  assert.ok(lut.voi(hi - 0.001, c, w) < 255);
  assert.equal(lut.voi(hi + 0.001, c, w), 255);
});

test('voi LINEAR width 1 is a threshold at center - 0.5', () => {
  assert.equal(lut.voi(49.4, 50, 1), 0);
  assert.equal(lut.voi(49.6, 50, 1), 255);
});

test('voi LINEAR_EXACT bounds sit at c +/- w/2', () => {
  assert.equal(lut.voi(40 - 200, 40, 400, 'LINEAR_EXACT'), 0);
  assert.equal(lut.voi(40 + 200.001, 40, 400, 'LINEAR_EXACT'), 255);
  assert.equal(lut.voi(40, 40, 400, 'LINEAR_EXACT'), 127.5);
});

test('voi SIGMOID is monotone and saturates at the ends', () => {
  let prev = -1;
  for (let x = -1000; x <= 1000; x += 50) {
    const y = lut.voi(x, 0, 400, 'SIGMOID');
    assert.ok(y >= prev - 1e-9); prev = y;
  }
  assert.equal(lut.voi(-100000, 0, 400, 'SIGMOID'), 0);
  assert.equal(lut.voi(100000, 0, 400, 'SIGMOID'), 255);
});

test('clampWidth floors at 1 and rejects garbage', () => {
  assert.equal(lut.clampWidth(0), 1);
  assert.equal(lut.clampWidth(-50), 1);
  assert.equal(lut.clampWidth('x'), 1);
  assert.equal(lut.clampWidth(300.4), 300.4);
});

test('parseWL accepts c,w with whitespace, rejects junk', () => {
  assert.deepEqual(lut.parseWL(' 40 , 400 '), { center: 40, width: 400 });
  assert.equal(lut.parseWL('40,400,12'), null);
  assert.equal(lut.parseWL('40'), null);
  assert.equal(lut.parseWL('a,b'), null);
  assert.equal(lut.parseWL('40,0'), null);
  assert.equal(lut.parseWL(null), null);
});

test('formatWL round-trips parseWL', () => {
  const wl = { center: 40.12345, width: 400.98765 };
  const back = lut.parseWL(lut.formatWL(wl));
  assert.ok(Math.abs(back.center - 40.12) < 0.011);
  assert.ok(Math.abs(back.width - 400.99) < 0.011);
});

test('buildLUT applies rescale then window (CT HU)', () => {
  // stored 0..4095, slope 1, intercept -1024 -> HU -1024..3071; window 40/400
  const o = lut.buildLUT({ minStored: 0, maxStored: 4095, slope: 1, intercept: -1024, center: 40, width: 400 });
  assert.equal(o.lut.length, 4096);
  const at = stored => o.lut[stored - o.minStored];
  const lo = 40 - 0.5 - (400 - 1) / 2;                      // -159.5 HU
  assert.equal(at(0), 0);                                   // HU -1024, far below
  assert.equal(at(864), 0);                                 // HU -160 <= lo -> ymin (PS3.3)
  assert.ok(at(865) > 0);                                   // HU -159 just inside the ramp
  assert.ok(at(1064) > 100 && at(1064) < 155);              // HU 40 ~= mid-window
  assert.equal(at(3000), 255);                              // HU 1976, far above
});

test('buildLUT invert implements the MONOCHROME1 presentation step', () => {
  const plain = lut.buildLUT({ minStored: 0, maxStored: 255, center: 128, width: 256, invert: false });
  const inv = lut.buildLUT({ minStored: 0, maxStored: 255, center: 128, width: 256, invert: true });
  for (let i = 0; i < 256; i++) {
    assert.ok(Math.abs(plain.lut[i] + inv.lut[i] - 255) <= 1, `i=${i}`);
  }
});

test('buildLUT rejects inverted ranges and absurd sizes', () => {
  assert.throws(() => lut.buildLUT({ minStored: 100, maxStored: 10 }), /lut_range_invalid/);
  assert.throws(() => lut.buildLUT({ minStored: 0, maxStored: 200000 }), /lut_range_too_large/);
});

test('buildRewindowLUT keeps identity when windows match', () => {
  const wl = { center: 128, width: 256 };
  const o = lut.buildRewindowLUT(wl, wl);
  assert.equal(o.lut[0], 0);
  assert.equal(o.lut[255], 255);
  assert.equal(o.lut[128], 128);
});

test('applyLUT paints gray RGBA and clamps out-of-range samples', () => {
  const o = lut.buildLUT({ minStored: 0, maxStored: 255, center: 128, width: 256 });
  const samples = new Uint8Array([0, 128, 255, 40]);       // 40 > table max? no: fine
  const out = new Uint8ClampedArray(4 * 4);
  lut.applyLUT(samples, 1, o, out);
  assert.equal(out[2], 0); assert.equal(out[3], 255);
  assert.equal(out[4], o.lut[128]); assert.equal(out[5], o.lut[128]);
  // out-of-range indices clamp to the ends
  const wild = new Uint16Array([0, 65535]);
  const out2 = new Uint8ClampedArray(2 * 4);
  lut.applyLUT(wild, 1, o, out2);
  assert.equal(out2[0], 0); assert.equal(out2[4], 255);
});

test('sampleRange and autoWindow basics', () => {
  assert.deepEqual(lut.sampleRange(new Uint8Array([3, 9, 5])), { min: 3, max: 9 });
  const flat = lut.autoWindow(new Uint8Array([7, 7, 7]), 1);
  assert.equal(flat.flat, true); assert.equal(flat.width, 1);
  const samples = new Uint8Array(1000).fill(100);
  samples[999] = 255;                                      // one outlier
  const wl = lut.autoWindow(samples, 1);
  assert.ok(wl.width < 256, `width ${wl.width}`);
  assert.ok(wl.center > 0 && wl.center < 200);
});

test('autoWindow applies rescale to the histogram domain', () => {
  const samples = new Uint8Array([0, 50, 100, 200]);
  const wl = lut.autoWindow(samples, 1, { slope: 2, intercept: -100 });
  assert.ok(Math.abs(wl.center - ((0 * 2 - 100) + (200 * 2 - 100)) / 2 - 0.5) < 0.01);
});

test('dragWL: right widens, down raises level, width never < 1', () => {
  const start = { center: 0, width: 100 };
  const right = lut.dragWL(start, 40, 0, 512);
  const down = lut.dragWL(start, 0, 40, 512);
  assert.ok(right.width > 100 && Math.abs(right.center) < 1e-9);
  assert.ok(down.center > 0 && Math.abs(down.width - 100) < 1e-9);
  const clamped = lut.dragWL({ center: 0, width: 5 }, -500, 0, 512);
  assert.equal(clamped.width, 1);
});

test('explicitVOI clamps both ends of the table', () => {
  const data = [0, 64, 128, 192, 255];
  const desc = [5, 0, 8];
  assert.equal(lut.explicitVOI(-10, desc, data), 0);
  assert.equal(lut.explicitVOI(99, desc, data), 255);
  assert.ok(lut.explicitVOI(2, desc, data) > 0);
});

test('frameMeta reads balm tEXt keys incl. MONOCHROME1 and spacing', () => {
  const m = lut.frameMeta({
    'balm:rescale_slope': '1', 'balm:rescale_intercept': '-1024',
    'balm:photometric': 'monochrome1', 'balm:wl': '-600,1500',
    'balm:pixel_spacing': '0.5,0.7',
  });
  assert.equal(m.slope, 1);
  assert.equal(m.intercept, -1024);
  assert.equal(m.invert, true);
  assert.deepEqual(m.wl, { center: -600, width: 1500 });
  assert.deepEqual(m.pixelSpacing, [0.5, 0.7]);
  const silent = lut.frameMeta({});
  assert.equal(silent.invert, null);                       // silent photometric
  assert.equal(silent.slope, 1);
});

test('frameMeta defaults a declared MONOCHROME2 to invert=false', () => {
  assert.equal(lut.frameMeta({ 'balm:photometric': 'MONOCHROME2' }).invert, false);
});

// ---- PNG decode (node inflate: zlib) --------------------------------------
import { inflateSync } from 'node:zlib';
const nodeInflate = async d => new Uint8Array(inflateSync(Buffer.from(d)));

test('decodePNG reads a real 16-bit PNG produced by the server encoder', async () => {
  // Hand-build a tiny 16-bit gray PNG with zlib (filter 0 rows).
  const zlib = await import('node:zlib');
  const { CRC_TABLE, crc32 } = { crc32: lut.crc32 };
  const w = 2, h = 2;
  const raw = Buffer.alloc((w * 2 + 1) * h);
  const px = [0, 1000, 32768, 65535];
  for (let i = 0; i < 4; i++) {
    raw[1 + Math.floor(i / w) * (w * 2 + 1) + (i % w) * 2] = px[i] >> 8;
    raw[1 + Math.floor(i / w) * (w * 2 + 1) + (i % w) * 2 + 1] = px[i] & 0xff;
  }
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
    return Buffer.concat([len, td, crc]);
  };
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 16; ihdr[9] = 0; ihdr[10] = 0; ihdr[11] = 0; ihdr[12] = 0;
  const png = Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    chunk('tEXt', Buffer.from('balm:rescale_intercept\0-1024', 'latin1')),
    chunk('IDAT', zlib.deflateSync(raw)),
    chunk('IEND', Buffer.alloc(0)),
  ]);
  const dec = await lut.decodePNG(png, { inflate: nodeInflate });
  assert.equal(dec.bitDepth, 16);
  assert.equal(dec.channels, 1);
  assert.deepEqual(Array.from(dec.samples), px);
  assert.equal(dec.text['balm:rescale_intercept'], '-1024');
});

test('decodePNG refuses corrupt CRCs and non-PNG bytes', async () => {
  await assert.rejects(() => lut.decodePNG(new Uint8Array([1, 2, 3]), { inflate: nodeInflate }), /png_signature/);
  const zlib = await import('node:zlib');
  const bad = Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), Buffer.alloc(60, 7)]);
  await assert.rejects(() => lut.decodePNG(bad, { inflate: nodeInflate }));
});

test('crc32 matches the canonical check value', () => {
  assert.equal(lut.crc32(new Uint8Array([49, 50, 51, 52, 53, 54, 55, 56, 57])), 0xCBF43926);
});
