/* The files hospitals actually hand out: colour pictures (ultrasound clips)
 * in the viewer, an upload sent in as many requests as it needs, and refusals
 * that say what to do. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import zlib from 'node:zlib';
import { installDom } from '../kit/domstub.mjs';

installDom();
const lut = await import('../../../static/lanes/imaging/lut.js');
const core = await import('../../../static/lanes/imaging/viewer-core.js');
const { Pane } = await import('../../../static/lanes/imaging/pane.js');
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const { h, ui } = kit;
const {
  decodeFrameBytes, presetsFor, normalizeSeries, uploadBatches, mergeIngestResults,
  uploadSummary, plainError, compressionName, IDENTITY_8BIT_WL,
  UPLOAD_MAX_FILES, UPLOAD_MAX_BYTES, ZIP_MAX_FILES,
} = core;

// ---------------------------------------------------------------- helpers
function png({ width, height, rgb, gray16, text = {} }) {
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(lut.crc32(td));
    return Buffer.concat([len, td, crc]);
  };
  const bpp = rgb ? 3 : 2;
  const raw = Buffer.alloc((width * bpp + 1) * height);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const at = y * (width * bpp + 1) + 1 + x * bpp;
      if (rgb) { const p = rgb[y * width + x]; raw[at] = p[0]; raw[at + 1] = p[1]; raw[at + 2] = p[2]; }
      else { const v = gray16[y * width + x]; raw[at] = v >> 8; raw[at + 1] = v & 0xff; }
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0); ihdr.writeUInt32BE(height, 4);
  ihdr[8] = rgb ? 8 : 16; ihdr[9] = rgb ? 2 : 0;
  return new Uint8Array(Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    ...Object.entries(text).map(([k, v]) => chunk('tEXt', Buffer.from(`${k}\0${v}`, 'latin1'))),
    chunk('IDAT', zlib.deflateSync(raw)),
    chunk('IEND', Buffer.alloc(0)),
  ]));
}

// a dark-red picture with one green and one bright blue pixel: the red channel
// alone never goes above 90, the other channels do
const COLOURS = [[90, 10, 10], [20, 200, 30], [15, 25, 250], [0, 0, 0]];
const RGB_PNG = png({ width: 2, height: 2, rgb: COLOURS,
  text: { 'balm:photometric': 'RGB', 'balm:wl': '128,256', 'balm:pixel_spacing': '0.4,0.5' } });
const RGB_HEADERS = { 'x-rescale-slope': '1.0', 'x-rescale-intercept': '0.0', 'x-photometric': 'RGB' };

function drawn(frame, wl, invert = false) {
  const table = lut.buildLUT({ minStored: frame.range.min, maxStored: frame.range.max,
    slope: frame.slope, intercept: frame.intercept, center: wl.center, width: wl.width, invert });
  const out = new Uint8ClampedArray(frame.width * frame.height * 4);
  lut.applyLUT(frame.samples, frame.channels, table, out);
  const px = [];
  for (let i = 0; i < out.length; i += 4) px.push([out[i], out[i + 1], out[i + 2]]);
  return px;
}

// ---------------------------------------------------------------- colour in the viewer
test('a colour frame decodes as colour and opens in exactly its own colours', async () => {
  const fr = await decodeFrameBytes(RGB_PNG, RGB_HEADERS);
  assert.equal(fr.color, true);
  assert.equal(fr.channels, 3);
  assert.equal(fr.raw, false);
  assert.equal(fr.photometric, 'RGB');
  assert.equal(fr.invert, false);
  assert.deepEqual([fr.slope, fr.intercept], [1, 0]);
  assert.deepEqual(fr.pixelSpacing, [0.4, 0.5]);
  // the contrast table spans every channel's whole range, not the red channel's 0..90
  assert.deepEqual(fr.range, { min: 0, max: 255 });
  assert.deepEqual(fr.baseWL, IDENTITY_8BIT_WL);
  assert.deepEqual(drawn(fr, fr.baseWL), COLOURS, 'green and blue are not clipped to the red range');
});

test('a colour frame without a stored window still opens as stored, and is never treated as MONOCHROME1', async () => {
  const bare = png({ width: 2, height: 2, rgb: COLOURS });
  const fr = await decodeFrameBytes(bare, { 'x-photometric': 'RGB' });
  assert.deepEqual(fr.baseWL, IDENTITY_8BIT_WL);
  assert.equal(fr.invert, false);
  assert.deepEqual(drawn(fr, fr.baseWL), COLOURS);
});

test('a grey frame is decoded as before: its own sample range, rescale from the headers', async () => {
  const grey = png({ width: 2, height: 2, gray16: [100, 1000, 2000, 3000] });
  const fr = await decodeFrameBytes(grey, { 'x-rescale-slope': '1.0', 'x-rescale-intercept': '-1024.0',
    'x-photometric': 'MONOCHROME1' });
  assert.equal(fr.color, false);
  assert.equal(fr.raw, true);
  assert.deepEqual(fr.range, { min: 100, max: 3000 });
  assert.equal(fr.intercept, -1024);
  assert.equal(fr.invert, true);
  assert.equal(fr.huKnown, true);
});

test('colour contrast choices: the original colours first, then plain display contrast; no grey-scale presets', async () => {
  const fr = await decodeFrameBytes(RGB_PNG, RGB_HEADERS);
  const series = normalizeSeries({ id: 'se-us', modality: 'US', frame_count: 3, window: [128, 256],
    photometric: 'RGB', presets: [{ id: 'ct-lung', label: 'Lung -600/1500', center: -600, width: 1500 }],
    instances: [{ id: 'in-us', frames: 3 }] }, 'st-1');
  const list = presetsFor(series, fr);
  assert.deepEqual(list.map(p => p.id), ['stored', 'contrast-high', 'contrast-soft']);
  assert.equal(list[0].label, 'Original colours');
  assert.deepEqual(list[0].wl, IDENTITY_8BIT_WL);
  // a grey picture of the same series keeps the full grey list, modality presets included
  assert.deepEqual(presetsFor(series, { raw: false }).map(p => p.id),
    ['stored', 'auto', 'full', 'contrast-high', 'contrast-soft', 'ct-lung']);
});

test('a colour clip in the pane: true colours on open, contrast changes are local, Reset comes back, every frame is reachable', async () => {
  const fetched = [];
  const source = { async frame(seriesId, instanceId, frame) {
    fetched.push(frame);
    // every frame its own picture: the last pixel's green carries the frame number
    const colours = COLOURS.map((c, i) => (i === 3 ? [0, frame, 0] : c));
    return decodeFrameBytes(png({ width: 2, height: 2, rgb: colours }), RGB_HEADERS);
  } };
  const pane = new Pane({ canvas: null, source });
  const se = normalizeSeries({ id: 'se-us', modality: 'US', frame_count: 180, window: [128, 256],
    photometric: 'RGB', frame_time_ms: 33.333, instances: [{ id: 'in-us', frames: 180 }] }, 'st-1');
  assert.equal(se.frames, 180);
  assert.equal(se.fps, 30);
  assert.equal(core.canCine(se), true);
  await pane.setSeries(se);
  assert.deepEqual(pane.wl, IDENTITY_8BIT_WL);
  assert.equal(pane.presentationInvert(pane.frame), false);
  assert.deepEqual(drawn(pane.frame, pane.wl), COLOURS);
  assert.equal(pane.range(), 255, 'drag sensitivity is that of an 8-bit picture');

  const presets = presetsFor(pane.series, pane.frame);
  await pane.resetWL(presets.find(p => p.id === 'contrast-soft'));
  assert.ok(Math.abs(pane.wl.width - 256 * 1.6) < 1e-6 && pane.wl.center === 128);
  await pane.resetWL(presets.find(p => p.id === 'contrast-high'));
  assert.ok(pane.wl.width < 256, 'More contrast narrows the window');
  for (let i = 0; i < 20; i++) pane.setWL({ center: 100 + i, width: 200 }, { interactive: true });
  assert.deepEqual(fetched, [0], 'contrast changes never refetch');
  await pane.resetWL(presets[0]);
  assert.deepEqual(pane.wl, IDENTITY_8BIT_WL);
  assert.deepEqual(drawn(pane.frame, pane.wl), COLOURS, 'Reset shows the original colours again');

  await pane.load(179);
  assert.equal(pane.index, 179);
  assert.deepEqual(fetched, [0, 179]);
  assert.deepEqual(drawn(pane.frame, pane.wl)[3], [0, 179, 0], 'the last frame of the clip is its own picture');
  await pane.load(500);
  assert.equal(pane.index, 179, 'cannot step past the end');
});

// ---------------------------------------------------------------- upload in parts
const file = (name, size = 1000, type = '') => ({ name, size, type });

test('358 loose files go up in four requests of at most 100 files, in order', () => {
  const files = Array.from({ length: 358 }, (_, i) => file(`IM${String(i).padStart(5, '0')}`, 131072));
  const batches = uploadBatches(files);
  assert.equal(UPLOAD_MAX_FILES, 100);
  assert.deepEqual(batches.map(b => b.length), [100, 100, 100, 58]);
  assert.deepEqual(batches.flat(), files, 'every file once, order kept');
  assert.deepEqual(uploadBatches([]), []);
  assert.deepEqual(uploadBatches(null), []);
  assert.deepEqual(uploadBatches(files.slice(0, 100)).map(b => b.length), [100]);
});

test('a request stays inside the byte allowance; a zip always travels alone', () => {
  const big = Array.from({ length: 6 }, (_, i) => file(`CT${i}`, 100 * 1024 * 1024));
  assert.equal(UPLOAD_MAX_BYTES, 256 * 1024 * 1024);
  assert.deepEqual(uploadBatches(big).map(b => b.length), [2, 2, 2]);
  const huge = [file('a', 10), file('tomo', 400 * 1024 * 1024), file('b', 10)];
  assert.deepEqual(uploadBatches(huge).map(b => b.map(f => f.name)), [['a'], ['tomo'], ['b']]);
  const mixed = [file('IM1'), file('study.zip', 5e6), file('IM2'), file('IM3'),
    file('second', 5e6, 'application/zip'), file('other.ZIP', 9)];
  assert.deepEqual(uploadBatches(mixed).map(b => b.map(f => f.name)),
    [['IM1'], ['study.zip'], ['IM2', 'IM3'], ['second'], ['other.ZIP']]);
});

test('results of several requests read as one upload; a study fed by two requests is one study', () => {
  const merged = mergeIngestResults([
    { ok: 100, errors: [], studies: [{ study_id: 'st-1', frames: 100, instances: 100, modalities: ['MR'] }] },
    { ok: 99, errors: [{ name: 'DICOMDIR', code: 'missing_uids', message: 'x' }],
      studies: [{ study_id: 'st-1', frames: 99, instances: 99 }, { study_id: 'st-2', frames: 180, instances: 1 }] },
    null,
  ]);
  assert.equal(merged.ok, 199);
  assert.equal(merged.errors.length, 1);
  assert.deepEqual(merged.studies.map(s => [s.study_id, s.frames, s.instances]),
    [['st-1', 199, 199], ['st-2', 180, 1]]);
  const sum = uploadSummary({ rejected: [], result: merged });
  assert.equal(sum.tone, 'pass');
  assert.equal(sum.headline, 'Added 379 images from 199 files to 2 studies.');
  assert.deepEqual(mergeIngestResults([]), { ok: 0, errors: [], studies: [] });
});

test('a part that failed is counted and said in the same result as the parts that went in', () => {
  const sum = uploadSummary({ rejected: [],
    result: { ok: 200, errors: [], studies: [{ study_id: 'st-1', frames: 200 }] },
    failed: [{ files: 100, text: 'Could not reach BALM. Check your connection and try again.' }] });
  assert.equal(sum.tone, 'hold');
  assert.equal(sum.problems, 100);
  assert.equal(sum.headline, 'Added 200 images to 1 study.');
  assert.match(sum.notes[0], /^100 files could not be added\. Could not reach BALM\./);
  const none = uploadSummary({ failed: [{ files: 3, text: 'Your session has ended. Sign in again to continue.' }] });
  assert.equal(none.tone, 'fail');
  assert.equal(none.headline, 'Nothing was added.');
});

// ---------------------------------------------------------------- refusals say what to do
test('a zip with too many files: the real server message gives the count and the limit', () => {
  const message = '5200 files in this zip is more than the 5000 one zip can hold; split it into smaller zips '
    + '(for example one study, or one series folder, per zip) and upload them one after another: '
    + 'pictures of the same study are joined automatically';
  const sum = uploadSummary({ rejected: [{ name: 'whole-disc.zip', code: 'zip_too_many_entries', message }] });
  const text = sum.notes.join('\n');
  assert.match(text, /“whole-disc\.zip” was not added: it holds 5,200 files and one zip can hold up to 5,000\./);
  assert.match(text, /smaller zips/);
  assert.match(text, /one study or one series folder per zip/);
  assert.match(text, /joined into the same study automatically/);
  // a message without numbers falls back to the limit the page knows
  assert.equal(ZIP_MAX_FILES, 5000);
  const bare = uploadSummary({ rejected: [{ name: 'x.zip', code: 'zip_too_many_entries', message: '' }] });
  assert.match(bare.notes[0], /it holds too many files and one zip can hold up to 5,000/);
});

test('the other zip refusals say what is wrong (naming the file inside when it is one file) and what to do', () => {
  // the server's message since the ratio is tested on the whole zip (engine/zipsafe.py)
  const ratio = uploadSummary({ rejected: [{ name: 'ct.zip', code: 'zip_ratio',
    message: "this zip unpacks to 846 times its own size (limit 200), which is refused for safety; the file 'IM00412' "
      + 'inside this zip is the most tightly packed: take it out of the zip and upload it on its own, or upload the '
      + 'folder\'s files without zipping them' }] });
  assert.equal(ratio.notes[0], '“ct.zip” was not added: it unpacks to far more data than its size suggests, '
    + 'which BALM refuses for safety. Upload the folder’s files without zipping them.');
  assert.doesNotMatch(ratio.notes[0], /one file inside it|IM00412|on its own/, 'the refusal is about the whole zip');
  assert.doesNotMatch(ratio.notes[0], /Zip the scan folder again/, 'zipping it again would be refused again');

  const entry = uploadSummary({ rejected: [{ name: 'angio.zip', code: 'zip_entry_too_large',
    message: "the file 'XA0001' inside this zip is 180 MB, more than the 64 MB one zipped file may be; "
      + 'take it out of the zip and upload it on its own, then upload the rest' }] });
  assert.match(entry.notes[0], /one file inside it \(XA0001\) is too large to unpack safely \(over 64 MB\)/);
  assert.match(entry.notes[0], /upload it on its own, then upload the rest/);

  const total = uploadSummary({ rejected: [{ name: 'all.zip', code: 'zip_too_large',
    message: 'this zip unpacks to more than 512 MB, the most one upload can hold; upload the study in parts' }] });
  assert.match(total.notes[0], /it unpacks to more than 512 MB/);
  assert.match(total.notes[0], /in parts, for example one series folder per zip/);

  const unnamed = uploadSummary({ rejected: [{ name: 'q.zip', code: 'zip_ratio', message: 'x' }] });
  assert.match(unnamed.notes[0], /“q\.zip” was not added: it unpacks to far more data than its size suggests/);
  for (const s of [ratio, entry, total, unnamed]) {
    assert.equal(s.tone, 'fail');
    assert.equal(s.problems, 1);
  }
});

test('an upload that is too big, or has too many files, says the limit and what to do', () => {
  const big = plainError(413, 'upload_too_large',
    'this upload unpacks to more than 512 MB, the most one upload can hold; upload the study in parts, '
    + 'for example one series folder at a time');
  assert.match(big, /too big to take in one go: BALM takes up to 512 MB of pictures at a time/);
  assert.match(big, /in parts, for example one series folder at a time/);
  assert.match(big, /joined into the same study automatically/);
  assert.match(plainError(413, 'network', ''), /too big to take in one go\. Upload the study in parts/);
  const many = plainError(400, 'bad_request',
    '7400 files is more than the per-upload limit of 5000; upload the study in parts, for example one series folder at a time');
  assert.match(many, /too many files for one upload \(up to 5,000\)/);
  assert.match(many, /in parts/);
});

test('a picture that cannot be read from its file is said for that picture', () => {
  const text = plainError(422, 'frame_unreadable', 'this picture could not be read from its file');
  assert.match(text, /This picture could not be read from its file/);
  assert.match(text, /other pictures are not affected/);
});

test('formats that stay unsupported keep their plain explanation', () => {
  const msg = (name, ts) => `the image is saved in a compressed format (${name}) that BALM cannot open yet; `
    + `ask the imaging centre for an uncompressed copy (transfer syntax ${ts})`;
  assert.equal(compressionName(msg('lossless JPEG', '1.2.840.10008.1.2.4.70')), 'lossless JPEG');
  assert.equal(compressionName(msg('JPEG-LS', '1.2.840.10008.1.2.4.80')), 'JPEG-LS');
  assert.equal(compressionName(msg('12-bit JPEG', '1.2.840.10008.1.2.4.51')), '12-bit JPEG');
  const sum = uploadSummary({ result: { ok: 1, studies: [{ frames: 1 }], errors: [
    { name: 'a.dcm', code: 'unsupported_transfer_syntax', message: msg('lossless JPEG', '1.2.840.10008.1.2.4.70') },
    { name: 'b.dcm', code: 'unsupported_transfer_syntax', message: msg('JPEG-LS', '1.2.840.10008.1.2.4.81') },
    { name: 'c.dcm', code: 'unsupported_photometric', message: 'the picture uses a colour format BALM cannot show (ARGB)' },
    { name: 'd.dcm', code: 'picture_too_large', message: 'the picture in this file is larger than BALM can open' },
  ] } });
  const text = sum.notes.join('\n');
  assert.match(text, /2 files could not be opened \(a\.dcm, b\.dcm\)/);
  assert.match(text, /compressed format \(lossless JPEG or JPEG-LS\) that BALM cannot read yet/);
  assert.match(text, /uncompressed copy/);
  assert.match(text, /1 file could not be opened \(c\.dcm\)\. It holds a picture in a colour format that BALM cannot show/);
  assert.match(text, /1 file could not be opened \(d\.dcm\)\. It holds a picture larger than BALM can open/);
  assert.equal(sum.problems, 4);
  assert.doesNotMatch(text, /transfer syntax|1\.2\.840/);
});

// ---------------------------------------------------------------- the page
const LIST = { studies: [] };

async function mountPage(over) {
  const root = h('div');
  const ctx = {
    api: over.api, upload: over.upload, h, ui,
    user: { id: 'u1', role: 'member' }, route: 'imaging', params: {}, nav: () => {},
  };
  const handle = page.mount(root, ctx);
  await new Promise(r => setTimeout(r, 5));
  return { root, handle };
}

test('choosing 250 files sends three requests and shows one result for all of them', async () => {
  const sent = [];
  const upload = async (path, files) => {
    sent.push(files.map(f => f.name));
    return { job_id: `j-${sent.length}`, accepted: files.length, rejected: [] };
  };
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    const m = /\/api\/imaging\/jobs\/j-(\d+)$/.exec(path);
    if (m) {
      const n = sent[Number(m[1]) - 1].length;
      return { status: 'done', result: { ok: n, errors: [], studies: [{ study_id: 'st-1', frames: n, instances: n }] } };
    }
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage({ api, upload });
  const input = root.querySelector('#im-file');
  input.files = Array.from({ length: 250 }, (_, i) => file(`IM${i}`));
  input.dispatch('change');
  await new Promise(r => setTimeout(r, 40));
  assert.deepEqual(sent.map(b => b.length), [100, 100, 50]);
  assert.equal(sent[0][0], 'IM0');
  assert.equal(sent[2][49], 'IM249');
  const text = root.querySelector('#im-upload-result').textContent;
  assert.match(text, /Added 250 images to 1 study\./);
  assert.equal(root.querySelector('#im-upload-btn').disabled, false);
  handle.unmount();
});

test('one part failing does not lose the others: the result says how many went in and how many did not', async () => {
  let calls = 0;
  const upload = async (path, files) => {
    calls += 1;
    if (calls === 2) { const e = new Error('network'); e.status = 0; e.code = 'network'; throw e; }
    return { job_id: `j-${calls}`, accepted: files.length, rejected: [] };
  };
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/jobs/')) {
      return { status: 'done', result: { ok: 100, errors: [], studies: [{ study_id: 'st-1', frames: 100 }] } };
    }
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage({ api, upload });
  const input = root.querySelector('#im-file');
  input.files = Array.from({ length: 300 }, (_, i) => file(`IM${i}`));
  input.dispatch('change');
  await new Promise(r => setTimeout(r, 40));
  assert.equal(calls, 3, 'the third part is still sent after the second failed');
  const text = root.querySelector('#im-upload-result').textContent;
  assert.match(text, /Partly added/);
  assert.match(text, /Added 200 images to 1 study\./);
  assert.match(text, /100 files could not be added\. Could not reach BALM\./);
  handle.unmount();
});

test('a session that has ended stops the upload instead of failing every remaining part', async () => {
  let calls = 0;
  const upload = async () => {
    calls += 1;
    const e = new Error('auth'); e.status = 401; e.code = 'auth_required'; throw e;
  };
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage({ api, upload });
  const input = root.querySelector('#im-file');
  input.files = Array.from({ length: 250 }, (_, i) => file(`IM${i}`));
  input.dispatch('change');
  await new Promise(r => setTimeout(r, 30));
  assert.equal(calls, 1);
  const text = root.querySelector('#im-upload-result').textContent;
  assert.match(text, /Nothing was added\./);
  assert.match(text, /100 files could not be added\. Your session has ended\./);
  assert.match(text, /150 files could not be added\. These were not sent\./);
  handle.unmount();
});

// ---------------------------------------------------------------- grey and colour in one series
test('windowForKind: colour opens as stored; grey takes the series window, or an automatic one', () => {
  const { windowForKind } = core;
  const colour = { color: true, raw: false, slope: 1, intercept: 0, range: { min: 0, max: 255 } };
  assert.deepEqual(windowForKind(colour, { wl: { center: 2000, width: 4000 } }), IDENTITY_8BIT_WL);
  const samples = new Uint16Array(100);
  for (let i = 0; i < 100; i++) samples[i] = 1000 + i * 10;
  const grey16 = { color: false, raw: true, samples, channels: 1, slope: 1, intercept: 0, range: { min: 1000, max: 1990 } };
  assert.deepEqual(windowForKind(grey16, { wl: { center: 1500, width: 900 } }), { center: 1500, width: 900 });
  const auto = windowForKind(grey16, { wl: { ...IDENTITY_8BIT_WL } });
  assert.ok(auto.center > 1000 && auto.center < 2000 && auto.width > 500,
    'a 16-bit grey picture is not shown through the colour window');
  assert.ok(windowForKind(grey16, { wl: null }).width > 500);
  const grey8 = { ...grey16, raw: false };
  assert.deepEqual(windowForKind(grey8, { wl: { ...IDENTITY_8BIT_WL } }), IDENTITY_8BIT_WL);
  assert.equal(windowForKind(null, {}), null);
});

test('a series that mixes a grey still and a colour picture shows each through its own window', async () => {
  const grey = png({ width: 2, height: 2, gray16: [1000, 2000, 3000, 4000] });
  const detail = {
    id: 'st-us', study_uid: '2.25.9', study_date: '2026-05-05', modalities: ['US'], series_count: 1,
    instance_count: 2, frame_count: 2, desc: 'Synthetic ultrasound', body_part: 'ABDOMEN',
    series: [{ id: 'se-mix', series_uid: '2.25.10', series_number: 1, modality: 'US', desc: 'Synthetic mixed',
      frame_count: 2, instance_count: 2, rows: 2, cols: 2, fps: null, frame_time_ms: null,
      photometric: 'MONOCHROME2', pixel_spacing: null, window: [2500, 3000], presets: [],
      instances: [{ id: 'in-grey', frames: 1 }, { id: 'in-colour', frames: 1 }] }],
    notes: [], ai_drafts: [], concordances: [],
  };
  const api = async (path) => {
    if (path === '/api/imaging/studies') {
      return { studies: [{ id: 'st-us', study_date: '2026-05-05', modalities: ['US'], body_part: 'ABDOMEN',
        series_count: 1, instance_count: 2, frame_count: 2, pending_drafts: 0 }] };
    }
    if (path.startsWith('/api/imaging/studies/st-us')) return detail;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage({ api, upload: async () => ({}) });
  const S = handle.state;
  S.source.frame = async (seriesId, instanceId) => (instanceId === 'in-colour'
    ? decodeFrameBytes(RGB_PNG, RGB_HEADERS)
    : decodeFrameBytes(grey, { 'x-rescale-slope': '1.0', 'x-rescale-intercept': '0.0', 'x-photometric': 'MONOCHROME2' }));
  const open = [...root.querySelectorAll('button')].find(b => b.textContent === 'Open');
  open.click();
  // Decode is asynchronous, and the next frame is checked explicitly below.
  const until = Date.now() + 2000;
  while (!S.pane?.frame && Date.now() < until) await new Promise(r => setTimeout(r, 5));
  assert.ok(S.pane?.frame, 'the first grey frame finished loading');
  const pane = S.pane;
  const presetIds = () => S.presets.map(p => p.id);
  assert.equal(pane.frame.color, false);
  assert.deepEqual(pane.wl, { center: 2500, width: 3000 }, 'the grey still opens with the series window');
  assert.ok(presetIds().includes('auto'));

  await pane.load(1);
  assert.equal(pane.frame.color, true);
  assert.deepEqual(pane.wl, IDENTITY_8BIT_WL, 'the colour picture is not shown through the grey window');
  assert.deepEqual(drawn(pane.frame, pane.wl), COLOURS);
  assert.deepEqual(presetIds(), ['stored', 'contrast-high', 'contrast-soft']);
  assert.match(root.querySelector('#im-a-wl').textContent, /Contrast 256 · Brightness 128/);

  pane.setWL({ center: 100, width: 150 }, { interactive: true });
  await pane.load(1);
  assert.deepEqual(pane.wl, { center: 100, width: 150 }, 'within one kind the person’s own contrast is kept');

  await pane.load(0);
  assert.deepEqual(pane.wl, { center: 2500, width: 3000 }, 'back on the grey still, its window returns');
  assert.ok(presetIds().includes('auto'));
  handle.unmount();
});
