// ERRATA E41 (platform): imaging page fixes from the 2026-11-24 bug hunt.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Pane } from '../../../static/lanes/imaging/pane.js';

// multiframe-first-look-oom: each first look at a frame of a clip opens the
// whole file on the server, so a pane keeps one frame request in flight and a
// load() superseded while it waits never sends its request.
function heldSource() {
  const s = { asked: [], inFlight: 0, most: 0, release: [] };
  s.frame = (seriesId, instanceId, frame) => {
    s.asked.push(frame); s.inFlight++; s.most = Math.max(s.most, s.inFlight);
    return new Promise((resolve) => s.release.push(() => {
      s.inFlight--;
      resolve({ width: 2, height: 2, channels: 1, samples: new Uint16Array(4).fill(frame), raw: true,
        color: false, range: { min: 0, max: 9 }, slope: 1, intercept: 0, frameNo: frame });
    }));
  };
  s.releaseAll = async () => {
    while (s.release.length || s.inFlight) {
      s.release.splice(0).forEach((f) => f());
      await new Promise((r) => setTimeout(r, 0));
    }
  };
  return s;
}

function clipPane(source) {
  const pane = new Pane({ canvas: null, source });
  pane.series = { id: 'se1', frames: 150, instances: [{ id: 'in1', frames: 150 }] };
  return pane;
}

test('a slider drag over 40 steps keeps one frame request in flight and shows where it ends', async () => {
  const source = heldSource();
  const pane = clipPane(source);
  const loads = [];
  for (let v = 1; v <= 40; v++) loads.push(pane.load(v));   // what the slider's input handler does
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(source.inFlight, 1);
  await source.releaseAll();
  await Promise.all(loads);
  assert.equal(source.most, 1);
  assert.deepEqual(source.asked, [1, 40], 'the steps in between were never asked for');
  assert.equal(pane.index, 40);
  assert.equal(pane.frame.frameNo, 40);
  assert.equal(pane.loading, false);
});

test('a held arrow key asks once for the picture it waits on', async () => {
  const source = heldSource();
  const pane = clipPane(source);
  const loads = [];
  for (let k = 0; k < 12; k++) loads.push(pane.load(pane.index + 1));   // index moves only once shown
  await source.releaseAll();
  await Promise.all(loads);
  assert.deepEqual(source.asked, [1]);
  assert.equal(pane.index, 1);
});

test('a superseded load never moves the picture; a cached picture needs no request', async () => {
  const source = heldSource();
  const pane = clipPane(source);
  const first = pane.load(5);
  const second = pane.load(6);
  const shown = [];
  pane.onChange = (p) => shown.push(p.frame?.frameNo);
  await source.releaseAll();
  await Promise.all([first, second]);
  assert.equal(pane.index, 6);
  assert.ok(!shown.includes(5), 'picture 5 was asked for first but never shown');
  const before = source.asked.length;
  await pane.load(6);
  assert.equal(source.asked.length, before, 'served from the pane cache');
});

test('a failed request does not stop the next load', async () => {
  let n = 0;
  const pane = clipPane({ frame: async (s, i, f) => {
    n++;
    if (f === 3) throw new Error('gone');
    return { width: 1, height: 1, channels: 1, samples: new Uint16Array(1), raw: true, color: false,
      range: { min: 0, max: 1 }, slope: 1, intercept: 0 };
  } });
  const a = pane.load(3);
  const b = pane.load(4);
  await Promise.all([a, b]);
  assert.equal(pane.index, 4);
  assert.equal(pane.error, null);
  assert.equal(n, 2);
});

// gate-status-job-wording: since ERRATA E35 an HTTP error from the gate is a
// GateStatusError (an AIUnavailable); a read job that failed on it is worded
// as the AI being unavailable, as before.
test('a read job that failed on a gate status error says the AI is not available', async () => {
  const { jobErrorText, AI_DOWN_TEXT } = await import('../../../static/lanes/imaging/viewer-core.js');
  for (const status of [429, 500, 502, 503, 504]) {
    assert.equal(jobErrorText(`GateStatusError: gate returned ${status}`), AI_DOWN_TEXT);
  }
  assert.equal(jobErrorText('AIUnavailable: gate returned 503'), AI_DOWN_TEXT);
});

// report-check-empty-newest-draft and report-check-quotes-unverified: the
// page's words for the server's refusal and for a quote BALM took out.
test('the report check words its refusal and the quotes that were not found', async () => {
  const { plainError, quoteNotFoundText } = await import('../../../static/lanes/imaging/viewer-core.js');
  const said = plainError(400, 'bad_request',
    "none of this study's AI drafts has a verdict to compare with yet; run the AI draft again first");
  assert.match(said, /verdict/);
  assert.doesNotMatch(said, /could not use that/);
  assert.equal(plainError(400, 'bad_request', 'no AI draft to compare with yet; run the AI draft first'),
    'There is no AI draft to compare with yet. Run the AI draft first.');
  assert.match(quoteNotFoundText(['report_quote']), /not in the report/);
  assert.match(quoteNotFoundText(['draft_quote']), /not in the AI draft/);
  assert.match(quoteNotFoundText(['report_quote', 'draft_quote']), /not in the report or the AI draft/);
  assert.equal(quoteNotFoundText([]), '');
  assert.equal(quoteNotFoundText(undefined), '');
});
