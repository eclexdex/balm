// BALM imaging viewer core — pure helpers ported from
// reference/spine-shell/imaging-viewer.js, adapted to the alpha imaging API.
// No DOM, no network (except through the injected source object). Node-testable.
//
// Known reference-viewer defects fixed here and unit-tested:
//   F1 cache keys carry series+instance (a cross-series swap can never serve
//      the previous series' anatomy under the new label)
//   F2 keyboard actions are ignored until a series is loaded (and W/L keys
//      until a window exists)
//   F3 VOI LINEAR lower bound per PS3.3 C.11.2.1.2.1 (v <= lo -> ymin)
//   F4 cine is gated on a loaded series with >1 frame
//   F5 MONOCHROME1 presentation is real (per-frame tEXt beats the manifest;
//      the user Invert toggle XORs on top)
//   F6 window/level changes never refetch — samples are cached client-side
//      and re-windowed locally through the same DICOM VOI math the server used
import {
  buildLUT, applyLUT, autoWindow, sampleRange, dragWL, formatWL, parseWL,
  clampWidth, decodePNG, frameMeta, isPNG,
} from './lut.js';

export { dragWL, formatWL, parseWL, clampWidth, autoWindow, sampleRange };

export const FPS_MIN = 4, FPS_MAX = 60, FPS_DEFAULT = 12;
export const IDENTITY_8BIT_WL = Object.freeze({ center: 128, width: 256 });
export const ZOOM_MIN = 0.25, ZOOM_MAX = 16;

const str = v => (v == null ? '' : String(v));
const finiteInt = (v, d = 0) => { const n = Number(v); return Number.isFinite(n) && n >= 0 ? Math.floor(n) : d; };

// ---------------------------------------------------------------- fps / cine
export function clampFps(f) {
  const n = Math.round(Number(f));
  return Number.isFinite(n) ? Math.min(FPS_MAX, Math.max(FPS_MIN, n)) : FPS_DEFAULT;
}

export function seriesFps(s = {}) {
  if (Number(s.fps) > 0) return clampFps(s.fps);
  if (Number(s.frame_time_ms) > 0) return clampFps(1000 / Number(s.frame_time_ms));
  return FPS_DEFAULT;
}

// F4: cine only makes sense for a LOADED series with more than one frame.
export function canCine(series) {
  return !!(series && Number.isFinite(Number(series.frames)) && series.frames > 1);
}

// ---------------------------------------------------------------- series shape
function wlFrom(o) {
  if (o == null) return null;
  if (typeof o === 'string') return parseWL(o);
  if (Array.isArray(o)) {
    const center = Number(o[0]), width = Number(o[1]);
    return Number.isFinite(center) && Number.isFinite(width) && width >= 1 ? { center, width } : null;
  }
  if (typeof o !== 'object') return null;
  if (o.wl) return wlFrom(o.wl);
  const c = o.center ?? o.window_center ?? o.wc, w = o.width ?? o.window_width ?? o.ww;
  if (c == null || w == null) return null;
  const center = Number(Array.isArray(c) ? c[0] : c), width = Number(Array.isArray(w) ? w[0] : w);
  return Number.isFinite(center) && Number.isFinite(width) && width >= 1 ? { center, width } : null;
}

// Lane API series -> viewer series. Strict about identity, tolerant of extras;
// an entry without an id is dropped (counted), never invented.
export function normalizeSeries(se, studyId) {
  const id = se && str(se.id ?? se.series_id);
  if (!id) return null;
  const instances = (Array.isArray(se.instances) ? se.instances : [])
    .map(i => ({ id: str(i.id), frames: Math.max(1, finiteInt(i.frames ?? i.frame_count, 1)) }))
    .filter(i => i.id);
  const frames = Math.max(1, finiteInt(se.frame_count ?? se.frames, instances.reduce((a, i) => a + i.frames, 0) || 1));
  let spacing = null;
  if (Array.isArray(se.pixel_spacing) && se.pixel_spacing.length >= 2) {
    const r = Number(se.pixel_spacing[0]), c = Number(se.pixel_spacing[1]);
    if (r > 0 && c > 0) spacing = [r, c];
  }
  return {
    id, study: str(studyId),
    modality: str(se.modality).toUpperCase() || 'OT',
    desc: str(se.desc ?? se.description ?? se.series_desc),
    seriesNumber: se.series_number == null ? null : Number(se.series_number),
    frames,
    instances: instances.length ? instances : [{ id, frames }],
    wl: wlFrom(se.window ?? se.wl ?? null),
    fps: seriesFps(se), fpsStored: Number(se.fps) > 0 || Number(se.frame_time_ms) > 0,
    photometric: str(se.photometric).toUpperCase() || null,
    pixelSpacing: spacing,
    rows: finiteInt(se.rows, 0), cols: finiteInt(se.cols, 0),
    presets: Array.isArray(se.presets) ? se.presets.filter(p => p && p.id) : [],
  };
}

export function normalizeStudies(list) {
  const out = { studies: [], dropped: 0 };
  for (const st of Array.isArray(list) ? list : []) {
    if (!st || typeof st !== 'object' || !str(st.id)) { out.dropped++; continue; }
    const series = [];
    for (const se of Array.isArray(st.series) ? st.series : []) {
      const n = normalizeSeries(se, st.id);
      if (n) series.push(n); else out.dropped++;
    }
    // The list endpoint carries modalities and counts but no series; the detail
    // endpoint carries the series. Take what the server reported, never zeros.
    const fromSeries = [...new Set(series.map(s => s.modality))];
    const listed = (Array.isArray(st.modalities) ? st.modalities : [])
      .map(m => str(m).toUpperCase()).filter(Boolean);
    const modalities = fromSeries.length ? fromSeries : [...new Set(listed)];
    const desc = str(st.desc ?? st.description).trim();
    const bodyPart = str(st.body_part).trim();
    const seriesFrameSum = series.reduce((a, s) => a + s.frames, 0);
    out.studies.push({
      id: str(st.id), studyUid: str(st.study_uid), desc, bodyPart,
      label: studyTitle({ modalities, bodyPart }),
      date: str(st.study_date), modalities,
      seriesCount: finiteInt(st.series_count, series.length),
      frameCount: finiteInt(st.frame_count, seriesFrameSum),
      pendingDrafts: finiteInt(st.pending_drafts, 0), series,
    });
  }
  return out;
}

// ---------------------------------------------------------------- plain words
// Everything a patient reads is built here from the DICOM codes, so the page
// never shows a UID tail, a row id or a two-letter modality code on its own.
const MODALITY_WORDS = Object.freeze({
  CR: 'X-ray', DX: 'X-ray', RG: 'X-ray', CT: 'CT scan', MR: 'MRI', US: 'Ultrasound',
  PT: 'PET scan', NM: 'Nuclear medicine scan', MG: 'Mammogram', XA: 'Angiogram',
  RF: 'Fluoroscopy', IO: 'Dental X-ray', PX: 'Dental X-ray', ES: 'Endoscopy',
  OP: 'Eye photo', SC: 'Saved picture', OT: 'Other images',
});
const BODY_PART_WORDS = Object.freeze({
  LSPINE: 'Lumbar spine', TSPINE: 'Thoracic spine', CSPINE: 'Cervical spine',
  SSPINE: 'Sacral spine', ABDOMENPELVIS: 'Abdomen and pelvis', CHESTABDOMEN: 'Chest and abdomen',
  CHESTABDPELVIS: 'Chest, abdomen and pelvis', HEADNECK: 'Head and neck', WHOLEBODY: 'Whole body',
  EXTREMITY: 'Arm or leg', TMJ: 'Jaw joint', UNKNOWN: '',
});

export function modalityName(code) {
  const c = str(code).trim().toUpperCase();
  if (!c) return 'Other images';
  return MODALITY_WORDS[c] || `Scan (${c})`;
}

export function bodyPartName(raw) {
  const text = str(raw).trim();
  const key = text.toUpperCase().replace(/[\s_-]+/g, '');
  if (!key) return '';
  if (key in BODY_PART_WORDS) return BODY_PART_WORDS[key];
  const words = text.toLowerCase().replace(/_+/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// "Chest X-ray", "Head MRI", "Abdomen ultrasound"; never a UID or a row id.
export function studyTitle({ modalities, bodyPart } = {}) {
  const kinds = [...new Set((Array.isArray(modalities) ? modalities : []).map(modalityName))];
  const part = bodyPartName(bodyPart);
  if (!kinds.length) return part ? `${part} images` : 'Imaging study';
  const kind = kinds.join(' and ');
  if (!part) return kind;
  if (kind === 'Other images') return `${part} images`;
  return `${part} ${/^(X-ray|CT|MRI|PET)\b/.test(kind) ? kind : kind.charAt(0).toLowerCase() + kind.slice(1)}`;
}

// A series is named by its description; without one it is "Series 2", never "se_…".
export function seriesName(se, position = 0) {
  const d = str(se && (se.desc ?? se.description)).trim();
  if (d) return d;
  const n = se && se.seriesNumber != null && Number.isFinite(Number(se.seriesNumber))
    ? Number(se.seriesNumber) : position + 1;
  return `Series ${n}`;
}

export function imagesLabel(n) {
  const k = finiteInt(n, 0);
  return `${k.toLocaleString('en-US')} image${k === 1 ? '' : 's'}`;
}

// ---------------------------------------------------------------- errors in plain words
const CONSENT_NAMES = Object.freeze({
  store: 'Keep my records in BALM',
  ai_processing: 'Let the built-in AI help read my records',
});
export const UPLOAD_BUSY_TEXT = 'BALM is taking in other uploads right now, so these pictures were not saved. '
  + 'Wait a minute and upload them again.';
export const AI_DOWN_TEXT = 'The AI helper is not available right now, so nothing was written. '
  + 'Your scans are untouched. Please try again later.';
// ERRATA E17: a slow or cut-off answer is said as such, not blamed on reachability.
export const AI_SLOW_TEXT = 'The AI took too long to answer and was stopped, so nothing was written. '
  + 'Your scans are untouched. Please try again.';
export const AI_CUT_TEXT = 'The AI’s answer was cut off before it finished, so nothing was saved. '
  + 'Your scans are untouched. Please try again.';
function aiText(codeOrError) {
  const t = str(codeOrError);
  if (/ai_timeout|AITimeout/i.test(t)) return AI_SLOW_TEXT;
  if (/ai_truncated|AITruncated/i.test(t)) return AI_CUT_TEXT;
  return AI_DOWN_TEXT;
}

export function consentText(scope) {
  const name = CONSENT_NAMES[str(scope)] || '';
  return name
    ? `This needs your permission first. Turn on “${name}” under Account → Consents, then try again.`
    : 'This needs your permission first. Check Account → Consents, then try again.';
}

// API failure -> one plain sentence. Never a status number, code or exception name.
export function plainError(status, code, message) {
  const c = str(code), m = str(message);
  if (status === 401 || c === 'auth_required') return 'Your session has ended. Sign in again to continue.';
  if (c === 'consent_required' || status === 409) return consentText(m);
  // ERRATA E38: a busy upload slot is not the AI being down
  if (c === 'upload_busy') return UPLOAD_BUSY_TEXT;
  if (status === 503 || /^ai_/.test(c)) return aiText(c);
  if (status === 404 || c === 'not_found') return 'This scan is no longer here. It may have been deleted.';
  if (c === 'frame_unreadable') {
    return 'This picture could not be read from its file, which may be damaged. The other pictures are not affected.';
  }
  if (status === 413 || c === 'upload_too_large') {
    const mb = /(\d+)\s*MB/.exec(m);
    return `That upload is too big to take in one go${mb ? `: BALM takes up to ${count(mb[1])} MB of pictures at a time` : ''}. `
      + 'Upload the study in parts, for example one series folder at a time. The parts are joined into the same study automatically.';
  }
  if (status === 429) return 'Too many requests at once. Wait a moment and try again.';
  if (status === 0 || status == null || c === 'network' || c === 'aborted') {
    return 'Could not reach BALM. Check your connection and try again.';
  }
  if (status === 400) {
    if (/no AI draft/i.test(m)) return 'There is no AI draft to compare with yet. Run the AI draft first.';
    // ERRATA E41: drafts there are, but none has a verdict to compare with
    if (/verdict to compare/i.test(m)) {
      return 'None of the AI drafts of this study has a verdict to compare with. Run the AI draft again first.';
    }
    if (/report_text/i.test(m)) return 'Paste the report text first.';
    if (/per-upload limit/i.test(m)) {
      const lim = /limit of (\d+)/i.exec(m);
      return `That is too many files for one upload${lim ? ` (up to ${count(lim[1])})` : ''}. `
        + 'Upload the study in parts, for example one series folder at a time.';
    }
    if (/no files|nothing to ingest/i.test(m)) return 'No files arrived. Choose the files again and retry.';
    return 'BALM could not use that. Check it and try again.';
  }
  return 'Something went wrong on our side and nothing was changed. Please try again.';
}

// Background job failure (job.error is "ExceptionName: detail") -> plain sentence.
export function jobErrorText(error) {
  const e = str(error);
  // ERRATA E41: GateStatusError (an HTTP error from the gate, ERRATA E35) is an AIUnavailable
  if (/AIUnavailable|GateStatusError|EgressRefused|DeploymentRefused|AITimeout|AITruncated|ai_unavailable|ai_timeout|ai_truncated/i.test(e)) {
    return aiText(e);
  }
  if (/no key frames|no pictures to read/i.test(e)) return 'This study has no pictures the AI could look at.';
  if (/ConsentRequired/i.test(e)) return consentText(e.split(':').pop().trim());
  if (/NotFound/i.test(e)) return 'This scan is no longer here. It may have been deleted.';
  return 'Something went wrong while working on this, and nothing was changed. Please try again.';
}

// ERRATA E41: the report check takes out a quote that is not in the text it
// names (`not_found` on the entry lists the fields taken out) and says so.
export function quoteNotFoundText(fields) {
  const f = Array.isArray(fields) ? fields : [];
  const where = [f.includes('report_quote') ? 'the report' : '', f.includes('draft_quote') ? 'the AI draft' : '']
    .filter(Boolean).join(' or ');
  return where ? `The AI quoted words that are not in ${where}, so the quote is not shown.` : '';
}

const TS_FAMILIES = [
  [/^1\.2\.840\.10008\.1\.2\.4\.5[01]$/, 'JPEG'],
  [/^1\.2\.840\.10008\.1\.2\.4\.(57|70)$/, 'lossless JPEG'],
  [/^1\.2\.840\.10008\.1\.2\.4\.8[01]$/, 'JPEG-LS'],
  [/^1\.2\.840\.10008\.1\.2\.4\.9\d$/, 'JPEG 2000'],
  [/^1\.2\.840\.10008\.1\.2\.4\.1\d\d$/, 'video'],
  [/^1\.2\.840\.10008\.1\.2\.5$/, 'RLE'],
];
// Name of the compression family in a server message carrying a transfer-syntax UID.
export function compressionName(text) {
  const m = /1\.2\.840\.10008\.[0-9.]*[0-9]/.exec(str(text));
  if (!m) return '';
  if (/12-bit JPEG/i.test(str(text))) return '12-bit JPEG';
  for (const [re, name] of TS_FAMILIES) if (re.test(m[0])) return name;
  return '';
}

const count = (n) => Number(n).toLocaleString('en-US');
const fileWord = (n) => `${count(n)} file${n === 1 ? '' : 's'}`;

// ---------------------------------------------------------------- upload in parts
// One request may carry at most 100 files (the server's multipart limit), and
// a CT or MRI folder holds hundreds to thousands. So the page sends the chosen
// files in several requests; the server joins pictures of the same study.
export const UPLOAD_MAX_FILES = 100;
export const UPLOAD_MAX_BYTES = 256 * 1024 * 1024;   // per request, well inside the server's upload limit
export const ZIP_MAX_FILES = 5000;                   // files one zip may hold (engine/zipsafe.py MAX_ENTRIES)

const isZipFile = (f) => /\.zip$/i.test(str(f && f.name)) || /zip/i.test(str(f && f.type));

// Chosen files -> the requests to send, in order. A zip always travels alone:
// the server's size limit counts what a request unpacks to, so two zips in one
// request would share one allowance. A single file larger than `maxBytes`
// still goes (alone); the server decides whether it is too big.
export function uploadBatches(files, { maxFiles = UPLOAD_MAX_FILES, maxBytes = UPLOAD_MAX_BYTES } = {}) {
  const out = [];
  let cur = [], bytes = 0;
  const flush = () => { if (cur.length) out.push(cur); cur = []; bytes = 0; };
  for (const f of Array.from(files || [])) {
    const size = Math.max(0, Number(f && f.size) || 0);
    if (isZipFile(f)) { flush(); out.push([f]); continue; }
    if (cur.length && (cur.length >= maxFiles || bytes + size > maxBytes)) flush();
    cur.push(f); bytes += size;
  }
  flush();
  return out;
}

// The ingest results of several requests as one result (the shape of one job's
// result): files and errors add up, and a study that received pictures from
// more than one request is one study.
export function mergeIngestResults(results) {
  const studies = new Map();
  const out = { ok: 0, errors: [], studies: [] };
  for (const r of Array.isArray(results) ? results : []) {
    if (!r || typeof r !== 'object') continue;
    out.ok += finiteInt(r.ok, 0);
    if (Array.isArray(r.errors)) out.errors.push(...r.errors);
    for (const st of Array.isArray(r.studies) ? r.studies : []) {
      const id = str(st && st.study_id);
      const seen = id ? studies.get(id) : null;
      if (!seen) {
        const copy = { ...st, frames: finiteInt(st && st.frames, 0), instances: finiteInt(st && st.instances, 0) };
        if (id) studies.set(id, copy);
        out.studies.push(copy);
      } else {
        seen.frames += finiteInt(st.frames, 0);
        seen.instances += finiteInt(st.instances, 0);
      }
    }
  }
  return out;
}

function nameList(names, max = 5) {
  const uniq = [...new Set(names.map(str).filter(Boolean))];
  if (!uniq.length) return '';
  const shown = uniq.slice(0, max).join(', ');
  return uniq.length > max ? `${shown} and ${uniq.length - max} more` : shown;
}

// What happened to an upload, for a person. Input: the upload response
// ({rejected:[{name,code,message}]}) and the ingest job result
// ({ok, errors:[{name,code,message}], studies:[{frames}]}). Every failed file
// is counted and named by reason; nothing is reduced to "the first error".
export function uploadSummary({ rejected, result, failed } = {}) {
  const res = result && typeof result === 'object' ? result : {};
  const ok = finiteInt(res.ok, 0);
  const errors = Array.isArray(res.errors) ? res.errors : [];
  const zips = Array.isArray(rejected) ? rejected : [];
  const studies = Array.isArray(res.studies) ? res.studies : [];
  const images = studies.reduce((a, s) => a + finiteInt(s && s.frames, 0), 0) || ok;
  const notes = [];
  let problems = 0;

  const by = new Map();
  for (const e of errors) {
    const code = str(e && e.code) || 'unknown';
    const group = ['missing_uids', 'missing_geometry', 'no_pixel_data'].includes(code) ? 'no_picture'
      : ['decode_failed', 'parse_failed', 'bad_frame_count'].includes(code) ? 'damaged' : code;
    if (!by.has(group)) by.set(group, []);
    by.get(group).push(e || {});
  }
  for (const [group, list] of by) {
    const n = list.length;
    const names = nameList(list.map(e => e.name));
    const which = names ? ` (${names})` : '';
    if (group === 'not_dicom') {
      notes.push(`${fileWord(n)} ${n === 1 ? 'is not a medical image and was' : 'are not medical images and were'} skipped${which}. `
        + 'Discs often carry viewer programs and index files next to the scans. That is normal.');
    } else if (group === 'no_picture') {
      notes.push(`${fileWord(n)} ${n === 1 ? 'holds' : 'hold'} no picture, such as a disc index or a text report, and ${n === 1 ? 'was' : 'were'} skipped${which}.`);
    } else if (group === 'unsupported_transfer_syntax') {
      problems += n;
      const fam = [...new Set(list.map(e => compressionName(e.message)).filter(Boolean))].join(' or ');
      notes.push(`${fileWord(n)} could not be opened${which}. ${n === 1 ? 'It is' : 'They are'} saved in a compressed format`
        + `${fam ? ` (${fam})` : ''} that BALM cannot read yet. Ask the imaging centre for an uncompressed copy `
        + '(“uncompressed DICOM”), then upload again.');
    } else if (group === 'unsupported_photometric') {
      problems += n;
      notes.push(`${fileWord(n)} could not be opened${which}. ${n === 1 ? 'It holds a picture' : 'They hold pictures'} in a colour format that BALM cannot show.`);
    } else if (group === 'picture_too_large') {
      problems += n;
      notes.push(`${fileWord(n)} could not be opened${which}. ${n === 1 ? 'It holds a picture' : 'They hold pictures'} larger than BALM can open.`);
    } else if (group === 'damaged') {
      problems += n;
      notes.push(`${fileWord(n)} could not be read${which}. ${n === 1 ? 'It looks' : 'They look'} damaged or incomplete. Copy ${n === 1 ? 'it' : 'them'} from the disc again and retry.`);
    } else {
      problems += n;
      notes.push(`${fileWord(n)} could not be added${which}. Try uploading ${n === 1 ? 'it' : 'them'} again.`);
    }
  }
  for (const z of zips) {
    problems += 1;
    const name = str(z && z.name) || 'The zip';
    const code = str(z && z.code);
    const message = str(z && z.message);
    const nums = (message.match(/\d+/g) || []).map(Number);
    // the file inside the zip that the server's message names, if it names one
    const inner = (/the file (['"])(.+?)\1 inside this zip/.exec(message) || [])[2] || '';
    const which = inner ? `one file inside it (${inner})` : 'one file inside it';
    if (code === 'zip_too_many_entries') {
      const held = nums[0], limit = nums[1] || ZIP_MAX_FILES;
      notes.push(`“${name}” was not added: it holds ${held ? `${count(held)} files` : 'too many files'} and one zip can hold up to ${count(limit)}. `
        + 'Split it into smaller zips, for example one study or one series folder per zip, and upload them one after another. '
        + 'They are joined into the same study automatically.');
    } else if (code === 'zip_entry_too_large') {
      const mb = (/more than the (\d+) MB/.exec(message) || [])[1];
      notes.push(`“${name}” was not added: ${which} is too large to unpack safely${mb ? ` (over ${count(mb)} MB)` : ''}. `
        + 'Take that file out of the zip and upload it on its own, then upload the rest.');
    } else if (code === 'zip_too_large') {
      const mb = (/more than (\d+) MB/.exec(message) || [])[1];
      notes.push(`“${name}” was not added: it is too large to unpack safely${mb ? ` (it unpacks to more than ${count(mb)} MB)` : ''}. `
        + 'Upload the study in parts, for example one series folder per zip.');
    } else if (code === 'zip_ratio') {
      // the server tests the whole zip against its own size (engine/zipsafe.py), so this is about the zip, not one file
      notes.push(`“${name}” was not added: it unpacks to far more data than its size suggests, which BALM refuses for safety. `
        + 'Upload the folder’s files without zipping them.');
    } else if (code === 'zip_unsafe_name') {
      notes.push(`“${name}” was not added: it contains a file path BALM refuses for safety. Zip the scan folder again and retry.`);
    } else {
      notes.push(`“${name}” was not added: the zip could not be opened. It may be damaged or password-protected. Zip the scan folder again and retry.`);
    }
  }

  // A big upload goes up in several requests (uploadBatches). A request that
  // failed outright, or whose files could not be read in, is said with the
  // number of files it carried.
  for (const f of Array.isArray(failed) ? failed : []) {
    const n = finiteInt(f && f.files, 0);
    problems += Math.max(1, n);
    notes.push(`${n ? fileWord(n) : 'Some files'} could not be added. ${str(f && f.text) || 'Please try again.'}`);
  }

  let headline;
  if (ok > 0) {
    headline = `Added ${imagesLabel(images)}${images !== ok ? ` from ${fileWord(ok)}` : ''}`
      + `${studies.length ? ` to ${studies.length} stud${studies.length === 1 ? 'y' : 'ies'}` : ''}.`;
  } else {
    headline = problems || notes.length ? 'Nothing was added.' : 'Nothing was added. No files arrived.';
  }
  return { tone: ok > 0 ? (problems ? 'hold' : 'pass') : 'fail', headline, notes, added: ok, problems };
}

// Which picture an AI finding was written about: the server's own record of
// the key frame it sent (frame_ref), never the frame numbers the model typed.
export function findingImageRef(study, finding) {
  const ref = finding && finding.frame_ref;
  const list = study && Array.isArray(study.series) ? study.series : [];
  if (!ref || typeof ref !== 'object') return null;
  const pos = list.findIndex(s => s.id === str(ref.series));
  if (pos < 0) return null;
  const se = list[pos];
  let at = 0;
  for (const inst of se.instances || []) {
    if (inst.id === str(ref.instance)) {
      const index = at + Math.min(Math.max(0, finiteInt(ref.frame, 0)), Math.max(1, inst.frames) - 1);
      return { seriesId: se.id, seriesName: seriesName(se, pos), index, total: se.frames };
    }
    at += Math.max(1, finiteInt(inst.frames, 1));
  }
  return null;
}

// ---------------------------------------------------------------- the connected AI read (ERRATA E18)
// Every series is read twice by the same model: from the pictures alone, and
// with the person's own record attached. The server compares the two reads and
// stores on each finding which read reported it. There are no percentages: the
// model's own "confidence" tracked nothing. A draft stored before E18 carries
// no basis; that is "Not recorded", never a guess.
const BASIS_TEXT = Object.freeze({
  both: 'Seen with and without your history',
  history_only: 'Only seen when your history was attached',
  pictures_only: 'Only seen without your history',
  not_compared: 'Read from the pictures alone; no second read to compare with',
});
export function basisText(basis) {
  return BASIS_TEXT[str(basis)] || 'Not recorded';
}

// Lines under a finding: what the other read wrote about it or about the same place.
export function basisDetail(finding) {
  const f = finding || {};
  const out = [];
  const withHistory = str(f.with_history).trim();
  const other = str(f.other_read_said).trim();
  if (f.basis === 'both' && withHistory) out.push(`With your history attached, the AI wrote: ${withHistory}`);
  if (f.basis === 'history_only' && other) out.push(`Without your history, the AI wrote about the same place: ${other}`);
  if (f.basis === 'pictures_only' && other) out.push(`With your history attached, the AI wrote about the same place: ${other}`);
  const names = (Array.isArray(f.also_without_history) ? f.also_without_history : []).map(str).filter(Boolean);
  if (f.basis === 'history_only' && names.length) {
    out.push(`Without your history, the AI flagged the same area in: ${names.join(', ')}.`);
  }
  return out;
}

const picturesWord = (n) => `${n} picture${n === 1 ? '' : 's'}`;

// "Read 13 series, 358 pictures." / "Read 9 of 13 series (240 pictures)."
// Takes a draft (its `coverage`) or a finished job's result (same field names).
export function coverageText(draft) {
  const c = draft && (draft.coverage || draft);
  if (!c || !Number.isFinite(Number(c.series_total)) || !Number.isFinite(Number(c.series_read))) return '';
  const st = finiteInt(c.series_total), sr = finiteInt(c.series_read);
  const pt = finiteInt(c.pictures_total), pr = finiteInt(c.pictures_read);
  if (!sr) return `The AI could not read any of the ${st} series in this study.`;
  if (sr < st) return `Read ${sr} of ${st} series (${picturesWord(pr)}).`;
  if (pr < pt) return `Read ${st} series, ${pr} of ${pt} pictures. A long series is sampled evenly along its length.`;
  return `Read ${st} series, ${picturesWord(pr)}.`;
}

// How the draft was made: two reads, or the pictures alone and why.
export function historyText(draft) {
  const hst = draft && draft.history;
  if (!hst || typeof hst !== 'object') return '';
  if (hst.attached) {
    const c = draft.coverage || {};
    const missed = finiteInt(c.series_read) - finiteInt(c.series_compared, finiteInt(c.series_read));
    return 'Each series was read twice: once from the pictures alone, and once with your own record attached. '
      + 'Each finding says which read it came from.'
      + (missed > 0 ? ` For ${missed} series the second read did not finish, so ${missed === 1 ? 'its' : 'their'} findings could not be compared.` : '');
  }
  if (hst.why_not === 'consent') {
    return 'This draft was read from the pictures alone. Your record was not attached, because that means reading across your cards. '
      + 'To allow it, turn on “Run a Swarm review of my records” under Account → Consents, then ask for a new draft.';
  }
  if (hst.why_not === 'nothing') return 'This draft was read from the pictures alone: there was nothing in your record to attach.';
  return 'This draft was read from the pictures alone.';
}

// One line per series of a draft: what was read, and what was not and why.
export function seriesReadLines(study, draft) {
  const list = study && Array.isArray(study.series) ? study.series : [];
  const out = [];
  for (const s of (draft && Array.isArray(draft.series) ? draft.series : [])) {
    if (!s || typeof s !== 'object') continue;
    const pos = list.findIndex(x => x.id === str(s.series));
    const name = pos >= 0 ? seriesName(list[pos], pos) : (str(s.name) || 'A series');
    const total = finiteInt(s.pictures_total), read = finiteInt(s.pictures_read);
    const reason = str(s.reason).trim();
    if (s.status !== 'read' && s.status !== 'read_without_history') {
      out.push({ name, read: false, text: `Not read${reason ? `: ${reason}` : ''}.` });
      continue;
    }
    const parts = [read < total ? `${read} of ${total} pictures read` : `${picturesWord(read)} read`];
    const n = finiteInt(s.findings);
    if (n) parts.push(`${n} finding${n === 1 ? '' : 's'}`);
    else parts.push(s.normal_without_history === true ? 'looked normal to the AI' : 'no findings reported');
    if (s.status === 'read_without_history' && reason) parts.push(`not compared: ${reason}`);
    const limits = [str(s.limits).trim(), str(s.limits_with_history).trim()].filter(Boolean);
    if (limits.length) parts.push(`the AI could not judge: ${[...new Set(limits)].join(' ')}`);
    out.push({ name, read: true, text: `${parts.join('; ')}.` });
  }
  return out;
}

function pictureNumbers(finding) {
  const raw = finding && Array.isArray(finding.slices) ? finding.slices : [];
  return [...new Set(raw.map(Number).filter(n => Number.isInteger(n) && n > 0))].sort((a, b) => a - b);
}

// Where a finding is: the series and the pictures the SERVER showed the AI
// (`slices` are checked against what was sent; `frame_ref` is the one to open).
export function findingWhere(study, finding) {
  const ref = findingImageRef(study, finding);
  const nums = pictureNumbers(finding);
  if (ref) {
    let which = `picture ${ref.index + 1} of ${ref.total}`;
    if (nums.length > 1) {
      const span = nums.length <= 4 ? `${nums.slice(0, -1).join(', ')} and ${nums[nums.length - 1]}`
        : `${nums[0]} to ${nums[nums.length - 1]}`;
      which = `pictures ${span} of ${ref.total}`;
    }
    return { ref, text: `${ref.seriesName}, ${which}` };
  }
  const list = study && Array.isArray(study.series) ? study.series : [];
  const pos = list.findIndex(s => s.id === str(finding && finding.series));
  const name = pos >= 0 ? seriesName(list[pos], pos) : str(finding && finding.series_name).trim();
  return { ref: null, text: name ? `${name} (the AI did not say which pictures)` : 'Not recorded' };
}

// A running read's stage ("read:4:13:history") in plain words.
export function readStageText(job) {
  const stage = str(job && job.stage);
  const m = /^read:(\d+):(\d+):(pictures|history)$/.exec(stage);
  if (m) {
    return `Reading series ${m[1]} of ${m[2]}, ${m[3] === 'history' ? 'with your history attached' : 'from the pictures alone'}…`;
  }
  if (stage === 'context') return 'Gathering your record for the second read…';
  if (stage === 'save') return 'Saving the draft…';
  return `The AI is looking at the pictures… ${finiteInt(job && job.progress)}%`;
}

// ---------------------------------------------------------------- frame mapping
// Global frame index within a series -> {instanceId, frame} across multi-frame
// instances (a 2-instance series with 5+1 frames has 6 scroll positions).
export function frameIndexMap(instances, index) {
  const list = Array.isArray(instances) && instances.length ? instances : null;
  if (!list) return { instanceId: null, frame: Math.max(0, finiteInt(index, 0)) };
  let i = Math.max(0, finiteInt(index, 0));
  for (const inst of list) {
    const n = Math.max(1, finiteInt(inst.frames, 1));
    if (i < n) return { instanceId: inst.id, frame: i };
    i -= n;
  }
  const last = list[list.length - 1];
  return { instanceId: last.id, frame: Math.max(1, finiteInt(last.frames, 1)) - 1 };
}

export function seriesFrames(instances) {
  return (Array.isArray(instances) ? instances : [])
    .reduce((a, i) => a + Math.max(1, finiteInt(i.frames, 1)), 0);
}

// F1: the per-pane cache key binds the frame to BOTH its series and instance —
// a fetch that lands after a series switch is remembered under the OLD series'
// key and can never be picked under the new label.
export function frameCacheKey(seriesId, instanceId, frame) {
  return `${str(seriesId)}|${str(instanceId)}|${finiteInt(frame, 0)}`;
}

// ---------------------------------------------------------------- geometry
export function viewTransform(imgW, imgH, viewW, viewH, zoom = 1, panX = 0, panY = 0) {
  const fit = Math.min(viewW / Math.max(imgW, 1), viewH / Math.max(imgH, 1));
  const scale = fit * zoom;
  return { scale, fit, ox: (viewW - imgW * scale) / 2 + panX, oy: (viewH - imgH * scale) / 2 + panY };
}
export const imageToScreen = (t, ix, iy) => [t.ox + ix * t.scale, t.oy + iy * t.scale];
export const screenToImage = (t, sx, sy) => [(sx - t.ox) / t.scale, (sy - t.oy) / t.scale];

export function zoomAt(state, img, view, newZoom, sx, sy) {
  const z = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, newZoom));
  const t = viewTransform(img.w, img.h, view.w, view.h, state.zoom, state.panX, state.panY);
  const [ix, iy] = screenToImage(t, sx, sy);
  const s2 = t.fit * z;
  return { zoom: z, panX: sx - (view.w - img.w * s2) / 2 - ix * s2, panY: sy - (view.h - img.h * s2) / 2 - iy * s2 };
}

// Proportional index mapping between series of different lengths (compare sync).
export function syncIndex(i, nFrom, nTo) {
  if (nTo <= 1) return 0; if (nFrom <= 1) return 0;
  return Math.min(nTo - 1, Math.max(0, Math.round(i * (nTo - 1) / (nFrom - 1))));
}

// ---------------------------------------------------------------- measurements
// DICOM PixelSpacing = [row spacing (between rows: y), column spacing (x)], mm.
export function lengthMm(a, b, pixelSpacing) {
  if (!a || !b) return null;
  const sp = Array.isArray(pixelSpacing) && pixelSpacing.length >= 2 ? pixelSpacing : null;
  const dy = Number(b[1]) - Number(a[1]), dx = Number(b[0]) - Number(a[0]);
  if (!Number.isFinite(dx) || !Number.isFinite(dy)) return null;
  if (!sp) return null;                       // no spacing -> no invented millimetres
  const [row, col] = [Number(sp[0]), Number(sp[1])];
  if (!(row > 0 && col > 0)) return null;
  return Math.hypot(dx * col, dy * row);
}

export function formatMm(mm) {
  if (mm == null || !Number.isFinite(mm)) return '';
  return `${mm.toFixed(1)} mm`;
}

// ---------------------------------------------------------------- keyboard
// Keyboard map for a focused pane. Returns an action or null.
export function keyAction(e) {
  const k = e && e.key;
  if (!k || e.ctrlKey || e.metaKey || e.altKey) return null;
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
    case 'm': case 'M': return { type: 'measure' };
    default: return null;
  }
}

// F2: which keyboard actions are legal in a given pane state. Actions on an
// unloaded pane are refused; W/L keys are refused until a window exists.
export function allowedAction(action, pane) {
  if (!action) return null;
  const loaded = !!(pane && pane.series);
  const hasWL = !!(pane && pane.wl);
  if (!loaded) return null;
  if ((action.type === 'level' || action.type === 'width') && !hasWL) return null;
  if (action.type === 'play' && !canCine(pane.series) && !pane.playing) return null;
  return action;
}

// ---------------------------------------------------------------- presets
// Engine presets + stored/auto/full. CT HU presets are offered only when the
// frame carries its rescale (huKnown), matching the reference behaviour.
export function presetsFor(series, frame) {
  if (frame && frame.color) {
    // Colour: the picture opens in its own colours, and the choices are plain
    // display contrast applied to all three channels alike. "Automatic", the
    // scanner's window and the CT / MRI presets are grey-scale ideas (they are
    // defined on one channel of measured values) and would only tint a colour
    // picture, so they are not offered. Reset returns to the first entry.
    return [
      { id: 'stored', label: 'Original colours', wl: fullWindow(frame) },
      { id: 'contrast-high', label: 'More contrast', wl: null, pct: [0.10, 0.90] },
      { id: 'contrast-soft', label: 'Softer contrast', wl: null, widen: 1.6 },
    ];
  }
  const list = [];
  if (series?.wl) list.push({ id: 'stored', label: 'As saved by the scanner', wl: { ...series.wl } });
  list.push({ id: 'auto', label: 'Automatic', wl: null });
  list.push({ id: 'full', label: 'Everything visible (full range)', wl: null });
  // Relative to THIS picture's own values, so they work on any X-ray, scan or
  // ultrasound whatever numbers the machine stored.
  list.push({ id: 'contrast-high', label: 'More contrast', wl: null, pct: [0.10, 0.90] });
  list.push({ id: 'contrast-soft', label: 'Softer contrast', wl: null, widen: 1.6 });
  const huKnown = !!(frame && frame.raw && Number.isFinite(Number(frame.slope)) && Number.isFinite(Number(frame.intercept)));
  for (const p of series?.presets ?? []) {
    if (String(series?.modality) === 'CT' && !huKnown) continue;
    if (p.wl || Number.isFinite(p.center)) {
      list.push({ id: str(p.id), label: presetLabel(p.label),
        wl: p.wl ? { ...p.wl } : { center: Number(p.center), width: Number(p.width) } });
    }
  }
  return list;
}

// "Chest 350/1500" -> "Chest": the numbers are shown next to the picture anyway.
export function presetLabel(label) {
  const t = str(label).replace(/\s+-?\d+(\.\d+)?\s*\/\s*\d+(\.\d+)?\s*$/, '').trim();
  return t || str(label);
}

export function fullWindow(fr) {
  if (!fr) return { ...IDENTITY_8BIT_WL };
  const s = fr.slope || 1, b = fr.intercept || 0;
  const lo = Math.min(fr.range.min * s + b, fr.range.max * s + b), hi = Math.max(fr.range.min * s + b, fr.range.max * s + b);
  return { center: (lo + hi) / 2 + 0.5, width: Math.max(1, hi - lo + 1) };
}

// The window a picture of this kind should open with. A series can mix grey
// and colour pictures (ultrasound: grey stills beside colour Doppler) while a
// pane keeps ONE window for the series, taken from whichever picture was
// stored first. The page calls this when the kind of picture under a pane
// changes, so a colour picture is never shown through a grey picture's window
// (tinted, washed out) nor a 16-bit grey one through the colour window (blank).
export function windowForKind(frame, series) {
  if (!frame) return null;
  if (frame.color) return fullWindow(frame);                    // colour: exactly as stored
  const stored = series && series.wl;
  const colourWindowOn16Bit = !!stored && !!frame.raw
    && stored.center === IDENTITY_8BIT_WL.center && stored.width === IDENTITY_8BIT_WL.width;
  if (stored && !colourWindowOn16Bit) return { ...stored };
  return autoWindow(frame.samples, frame.channels, { slope: frame.slope, intercept: frame.intercept });
}

// ---------------------------------------------------------------- debouncer
// Trailing debounce with a max-wait (used to coalesce bridge refresh bursts).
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

// ---------------------------------------------------------------- frames
export async function decodeFrameBytes(bytes, headers = {}) {
  if (!isPNG(bytes)) throw new Error('frame_format_unsupported');
  const dec = await decodePNG(bytes);
  const meta = frameMeta(dec.text || {});
  if (headers['x-rescale-slope'] && Number(headers['x-rescale-slope'])) meta.slope = Number(headers['x-rescale-slope']);
  if (headers['x-rescale-intercept'] && Number.isFinite(Number(headers['x-rescale-intercept']))) meta.intercept = Number(headers['x-rescale-intercept']);
  const photometric = headers['x-photometric'];
  if (photometric) { meta.photometric = photometric.toUpperCase(); meta.invert = meta.photometric === 'MONOCHROME1'; }
  const color = dec.channels >= 3;
  let range;
  if (color) {
    // A colour picture (ultrasound, endoscopy, a saved screen) arrives as RGB.
    // Its samples are the colours themselves: no rescale, never a MONOCHROME1
    // inversion, and the contrast table has to span the WHOLE sample range of
    // every channel (the range of the red channel alone would clip green and
    // blue). Centre 128 / width 256 then shows the colours exactly as stored.
    meta.slope = 1; meta.intercept = 0; meta.invert = false;
    range = { min: 0, max: dec.bitDepth === 16 ? 65535 : 255 };
    if (!meta.wl) meta.wl = fullWindow({ slope: 1, intercept: 0, range });
  } else {
    range = sampleRange(dec.samples, dec.channels);
  }
  return {
    width: dec.width, height: dec.height, channels: dec.channels, bitDepth: dec.bitDepth,
    samples: dec.samples, raw: dec.bitDepth === 16, color,
    baseWL: meta.wl, huKnown: !color, range,
    slope: meta.slope, intercept: meta.intercept,
    invert: meta.invert, photometric: meta.photometric, fn: meta.fn,
    pixelSpacing: meta.pixelSpacing, bytes: bytes.length,
  };
}

// ---------------------------------------------------------------- compare
// Pair series across two studies honestly: same (modality, series number)
// first, then same modality; nothing is paired by guess. Returns {pairs, reason}.
export function pairSeries(studyA, studyB) {
  const pairs = [];
  const used = new Set();
  if (!studyA || !studyB || !studyA.series?.length || !studyB.series?.length) {
    return { pairs, reason: 'Both studies need at least one series.' };
  }
  for (const a of studyA.series) {
    let b = studyB.series.find(s => !used.has(s.id) && s.modality === a.modality
      && s.seriesNumber != null && s.seriesNumber === a.seriesNumber);
    if (!b) b = studyB.series.find(s => !used.has(s.id) && s.modality === a.modality);
    if (b) { used.add(b.id); pairs.push({ a, b, label: `${a.modality} · ${a.desc || a.id}`, modality: a.modality }); }
  }
  return { pairs, reason: pairs.length ? '' : 'No series with a matching modality between these studies.' };
}
