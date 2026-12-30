// The threaded AI read on the page (ERRATA E19): words for a draft whose
// verdict was given from the pictures alone and frozen before the AI saw the
// person's record. Pure functions over the stored draft; the page builds the
// DOM. No percentages anywhere: the model's own confidence tracked nothing.
//
// A threaded draft has `pictures_only` (the frozen verdict), `reconciliation`
// (what the AI said once shown the record, plus what BALM itself compared),
// `orientation` (which way the pictures face, from the scan file or not at
// all), `turns` (what was looked at) and `cost`. Drafts stored by the two-read
// version (ERRATA E18) and older have none of these and are drawn as before.
//
// One read of the same pictures varies from run to run, so the verdict is
// built by the server from several independent reads: `pictures_only.fields`
// holds, for each fixed point, the value most reads gave and how many gave it.
// The page leads with what at least two reads agreed on and sets apart what
// varied between reads.
import { findingWhere, seriesName } from './viewer-core.js';

const str = (v) => (v == null ? '' : String(v));
const list = (v) => (Array.isArray(v) ? v : []);
const count = (v) => { const n = Number(v); return Number.isFinite(n) && n >= 0 ? Math.floor(n) : 0; };
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function isThreaded(draft) {
  return !!draft && typeof draft.pictures_only === 'object' && draft.pictures_only !== null;
}

/* ---------------------------------------------------------------- agreement between reads */
const NUMBER_WORDS = ['no', 'one', 'two', 'three', 'four', 'five'];
const numberWord = (n) => NUMBER_WORDS[n] || String(n);
const UNSETTLED = Object.freeze({
  'cannot tell': 'the AI could not tell',
  'not shown': 'no pictures that could show it were looked at',
  'not comparable': 'before and after contrast could not be compared like-for-like',
});
// What each fixed point is about, and each of its values as a plain sentence.
const FIELD_WORDS = Object.freeze({
  abnormal: ['Whether anything is abnormal', {
    yes: 'Something abnormal is visible.', no: 'Nothing abnormal is visible in the pictures looked at.' }],
  contents: ['What it is made of', {
    'fluid-like': 'It looks fluid-like.', solid: 'It looks solid.', mixed: 'It looks part fluid and part solid.' }],
  fluid_bright: ['Whether it is bright on the fluid-sensitive pictures', {
    yes: 'It is bright on the fluid-sensitive pictures.', no: 'It is not bright on the fluid-sensitive pictures.' }],
  enhancement: ['What happens after contrast', {
    none: 'It does not brighten after contrast.',
    'thin rim only': 'After contrast only a thin rim brightens; the centre does not.',
    'solid or centre': 'After contrast its centre, or a solid part of it, brightens.' }],
  margins: ['Its edges', { 'well defined': 'Its edges are well defined.', 'ill defined': 'Its edges are ill defined.' }],
  surrounding: ['Swelling or fluid in the tissue around it', {
    yes: 'There is swelling or fluid in the tissue around it.',
    no: 'The tissue around it looked unaffected in the pictures looked at.' }],
  leading_kind: ['What kind of thing it most looks like', {
    'cyst-like': 'It looks most like a cyst (a fluid-filled sac).',
    'infection or abscess': 'It looks most like an infection or an abscess.',
    'solid mass': 'It looks most like a solid mass.',
    other: 'It looks most like something else; the AI’s own words are below.' }],
});
export const MEASURED_FIELD_NOTE = 'BALM measured this on the lined-up pictures; it is not the AI’s judgement.';
export const MEASURED_TITLE = 'Measured by BALM, not the AI';

/** The draft's measured section for the page -> {show, answer, lines[], rule,
 *  caveats[], types[], seriesId}. `show` is false for a draft made before the
 *  measuring layer, and for a study with no MRI volumes (nothing to measure). `seriesId`: the derived subtraction series, when one was stored. */
export function measuredView(draft) {
  const m = draft && typeof draft.measured === 'object' && draft.measured !== null ? draft.measured : null;
  if (!m) return { show: false, answer: '', lines: [], rule: '', caveats: [], types: [], seriesId: '' };
  const types = list(m.types).filter((t) => t && typeof t === 'object')
    .map((t) => `Series ${count(t.number)} (${str(t.name) || 'no description'}): ${str(t.what) || 'not determined'}`
      + `${t.sibling ? `; one scan with series ${count(t.sibling)}` : ''}.`);
  // A study with nothing BALM could ever measure (no MRI volumes) shows no section at all.
  if (m.status === 'not_run' && !types.length) return { show: false, answer: '', lines: [], rule: '', caveats: [], types: [], seriesId: '' };
  return {
    show: true, answer: m.status === 'measured' ? str(m.answer) : '',
    lines: list(m.lines).map(str).filter(Boolean), rule: m.pair ? str(m.rule) : '',
    caveats: list(m.caveats).map(str).filter(Boolean), types,
    seriesId: str(m.subtraction && m.subtraction.series),
  };
}

export const VARIED_NOTE = 'The reads did not agree on these points. Disagreement between reads means the pictures '
  + 'were hard for the AI to read here, so treat them as open.';

const topicOf = (f) => (FIELD_WORDS[str(f.name)] || [str(f.label) || 'Another point'])[0];
const sentenceOf = (f, value) => {
  const words = (FIELD_WORDS[str(f.name)] || [null, {}])[1][str(value)];
  if (words) return words;
  if (UNSETTLED[str(value)]) return `${topicOf(f)}: ${UNSETTLED[str(value)]}.`;
  return `${topicOf(f)}: ${str(value)}.`;
};
const readsWord = (n) => `${n} read${n === 1 ? '' : 's'}`;

/** What the reads agreed on and what varied, in plain words.
 *  -> {counted, reads, readsOk, agreed[], unsettled[], varied[], failed[]}.
 *  `counted` is false for a draft whose verdict carries no fixed points (the
 *  first threaded drafts, from one read): the page then shows the AI's words alone.
 *  `agreed`: points at least two reads gave the same definite answer to.
 *  `unsettled`: points at least two reads agreed the pictures did not settle.
 *  `varied`: points without two reads in agreement, with what each read gave.
 *  With one successful read nothing is agreed: its answers are in `varied`. */
export function agreement(verdict) {
  const v = verdict && typeof verdict === 'object' ? verdict : {};
  const fields = list(v.fields).filter((f) => f && typeof f === 'object' && str(f.name));
  const out = { counted: fields.length > 0, reads: count(v.reads) || 1, readsOk: count(v.reads_ok) || (fields.length ? 1 : 0),
    agreed: [], unsettled: [], varied: [], failed: [], measured: [] };
  for (const r of list(v.failed_reads)) {
    if (r && typeof r === 'object') out.failed.push(`Read ${count(r.read)} gave no verdict: ${str(r.reason) || 'no reason recorded'}.`);
  }
  const whether = fields.find((f) => f.name === 'abnormal');
  // Agreed that nothing is abnormal: there is no "it" for the other points to be about.
  const nothing = !!whether && whether.agreed === true && whether.value === 'no';
  for (const f of fields) {
    if (nothing && f !== whether) continue;
    const of = count(f.of);
    if (f.source === 'measured') {
      // BALM measured this point itself: its answer leads, what the reads said is kept apart.
      const votes = list(f.votes).map((x) => `${str(x.value)} (${readsWord(count(x.count))})`);
      out.measured.push(`${sentenceOf(f, f.value)} ${MEASURED_FIELD_NOTE} What the reads said: ${votes.join(', ') || 'nothing'}.`);
    } else if (f.agreed === true) {
      const line = `${sentenceOf(f, f.value)} (${count(f.count)} of ${readsWord(of)})`;
      (UNSETTLED[str(f.value)] ? out.unsettled : out.agreed).push(line);
    } else if (of === 1) {
      out.varied.push(sentenceOf(f, f.value));
    } else {
      const votes = list(f.votes).map((x) => `${str(x.value)} (${readsWord(count(x.count))})`);
      out.varied.push(`${topicOf(f)}: ${votes.join(', ')}.`);
    }
  }
  return out;
}

/** The sentence under "What the pictures show": how the verdict was made. */
export function verdictNote(verdict) {
  const a = agreement(verdict);
  const frozen = 'It was stored before the AI was told anything about you, and nothing after that changed it.';
  if (!a.counted || a.reads <= 1) return `This is the AI’s verdict from the pictures alone. ${frozen}`;
  const made = `The AI read the pictures ${numberWord(a.reads)} times, each time from scratch, because one read of `
    + 'the same pictures can come out differently from the next.';
  if (a.readsOk <= 1) {
    return `${made} Only one of the ${numberWord(a.reads)} reads gave a verdict, so nothing below was confirmed by a `
      + `second read. ${frozen}`;
  }
  const short = a.readsOk < a.reads ? ` Only ${numberWord(a.readsOk)} of the ${numberWord(a.reads)} reads gave a verdict.` : '';
  return `${made} BALM counted where the reads agree; it did not ask the AI to choose between them.${short} ${frozen}`;
}

/** Whose words the free text is: "" for a draft from one read. */
export function ownWordsNote(verdict) {
  const a = agreement(verdict);
  if (!a.counted || a.reads <= 1) return '';
  const n = count(verdict.chosen_read);
  return a.readsOk <= 1 ? `These are the words of read ${n}, the one read that gave a verdict.`
    : `These are the words of read ${n}, the read that matched the others on the most points.`;
}

/* ---------------------------------------------------------------- the verdict */
export const VERDICT_NOTE = 'This is the AI’s verdict from the pictures alone. It was stored before the AI was told '
  + 'anything about you, and nothing after that changed it.';
export const ABSENT_NOTE = 'The AI saw only part of each series, so treat these with care: it has said a structure '
  + 'was absent when it had not been shown it.';

export function abnormalText(verdict) {
  const v = str(verdict && verdict.abnormal).toLowerCase();
  if (v === 'yes') return 'The AI saw something abnormal.';
  if (v === 'no') return 'The AI saw nothing abnormal in the pictures it looked at.';
  return 'The AI could not tell whether anything is abnormal.';
}

/** A thing the verdict is sure it saw -> {text, where, ref}. `where` names the
 *  series and the pictures the server showed the AI; `ref` opens the picture. */
export function featureLine(study, feature) {
  const f = feature && typeof feature === 'object' ? feature : {};
  const names = list(f.series_names).map(str).filter(Boolean);
  const at = findingWhere(study, {
    frame_ref: f.frame_ref, slices: f.pictures, series: list(f.series)[0], series_name: names[0],
  });
  let where = at.ref ? at.text : (names.length ? names.join(', ') : '');
  if (at.ref && names.length > 1) where += `; also ${names.slice(1).join(', ')}`;
  return { text: str(f.feature).trim() || 'Not stated', where, ref: at.ref || null };
}

/** Lines about sides: the file's note, and the side of the body when the file gives it. */
export function sideLines(draft) {
  const o = draft && draft.orientation;
  if (!o || typeof o !== 'object') return [];
  const out = [];
  if (str(o.note).trim()) out.push(str(o.note).trim());
  if (str(o.laterality).trim()) out.push(`Side of the body examined, from the scan file: ${str(o.laterality).trim()}.`);
  return out;
}

export function directionWordsText(verdict) {
  const words = list(verdict && verdict.direction_words).map(str).filter(Boolean);
  if (!words.length) return '';
  return `The AI still used ${words.length === 1 ? 'this side word' : 'these side words'}, which the pictures cannot `
    + `support: ${words.join(', ')}. Do not rely on ${words.length === 1 ? 'it' : 'them'}.`;
}

/* ---------------------------------------------------------------- the record */
export const RECORD_NOTE = 'After its verdict was stored, the AI was shown your own record and asked what fits, what '
  + 'conflicts and how soon you should be seen. This part can repeat your record back. It does not change what the '
  + 'pictures showed.';

/** Why there is no reconciliation, in plain words; '' when there is one. */
export function recordMissingText(draft) {
  const rec = (draft && draft.reconciliation) || {};
  if (rec.status === 'ok') return '';
  const why = str(rec.reason).trim() || str(draft && draft.history && draft.history.note).trim();
  if (draft && draft.history && draft.history.why_not === 'consent') {
    return `${why || 'Your record was not compared with the pictures.'} To allow it, turn on “Run a Swarm review `
      + 'of my records” under Account → Consents, then ask for a new draft.';
  }
  return why || 'Your record was not compared with the pictures.';
}

/** What BALM itself compared: where the record puts the problem against the frozen verdict. */
export function locationNotices(draft) {
  const check = draft && draft.reconciliation && draft.reconciliation.location_check;
  return list(check && check.notices).map(str).filter(Boolean);
}

const HOW_SOON = Object.freeze({
  'emergency today': 'today, as an emergency',
  'within days': 'within days',
  'within 1-2 weeks': 'within one to two weeks',
  'routine, weeks to months': 'routinely, in weeks to months',
  'no follow-up needed': 'no follow-up needed',
});
export function howSoonText(rec) {
  const said = HOW_SOON[str(rec && rec.how_soon)];
  // what the AI said about it is shown either way (ERRATA E41)
  const why = str(rec && rec.why_that_soon).trim();
  if (!said) return `The AI could not say how soon you should be seen.${why ? ` ${why}` : ''}`;
  return `How soon the AI suggests being seen: ${said}.${why ? ` ${why}` : ''}`;
}

/* ---------------------------------------------------------------- what was looked at */
function picturesText(numbers, total) {
  const nums = [...new Set(list(numbers).map(Number).filter((n) => Number.isInteger(n) && n > 0))].sort((a, b) => a - b);
  const t = count(total);
  if (!nums.length) return '';
  if (nums.length === 1) return `picture ${nums[0]} of ${t}`;
  if (t && nums.length === t) return `all ${t} pictures`;
  const run = nums[nums.length - 1] - nums[0] + 1 === nums.length;
  return run ? `pictures ${nums[0]} to ${nums[nums.length - 1]} of ${t}`
    : `${nums.length} pictures spread from ${nums[0]} to ${nums[nums.length - 1]} of ${t}`;
}

const CHOSEN_BY = Object.freeze({
  plan: 'BALM started here',
  ai: 'chosen by the AI',
  pairing: 'shown by BALM so that before and after contrast can be compared',
});

/** One entry per picture turn: {title, lines, failed}. */
export function turnLines(study, draft) {
  const series = study && Array.isArray(study.series) ? study.series : [];
  const nameOf = (id, fallback) => {
    const pos = series.findIndex((s) => s.id === str(id));
    return pos >= 0 ? seriesName(series[pos], pos) : (str(fallback) || 'A series');
  };
  const out = [];
  for (const t of list(draft && draft.turns)) {
    if (!t || typeof t !== 'object') continue;
    const views = list(t.views);
    const name = views.length ? views.map((v) => nameOf(v.series, v.name)).join(', ') : nameOf(t.series, t.name);
    const lines = [];
    if (views.length) {
      lines.push(`Every picture, shown together: ${plural(count(list(t.pictures).length), 'picture')}.`);
    } else {
      const which = picturesText(t.pictures, t.pictures_total);
      const how = str(t.localisation).trim();
      if (which) lines.push(`Looked at ${which}${how ? `, ${how}` : ''}.`);
    }
    const by = CHOSEN_BY[str(t.chosen_by)];
    const why = str(t.why).trim();
    if (by) lines.push(`${by[0].toUpperCase()}${by.slice(1)}${t.chosen_by === 'ai' && why ? `: ${why}` : ''}.`);
    const directions = [str(t.directions).trim(), ...views.map((v) => str(v.directions).trim())].filter(Boolean);
    if (directions.length) lines.push(`Directions, from the scan file: ${directions.join('; ')}.`);
    if (str(t.question).trim()) lines.push(`Asked: ${str(t.question).trim()}`);
    const failed = t.status !== 'answered';
    if (failed) lines.push(`Not answered: ${str(t.reason).trim() || 'the AI did not answer'}.`);
    if (str(t.pairing).trim()) lines.push(str(t.pairing).trim());
    out.push({ title: name, lines, failed, read: count(t.read) || 1, answer: failed ? '' : str(t.answer).trim() });
  }
  return out;
}

/** The picture turns grouped by read: [{read, summary, turns[]}]. `summary` says
 *  what that read concluded, or why it gave no verdict. One group for a draft from one read. */
export function readGroups(study, draft) {
  const turns = turnLines(study, draft);
  const reads = list(draft && draft.reads).filter((r) => r && typeof r === 'object');
  const numbers = [...new Set([...reads.map((r) => count(r.read)), ...turns.map((t) => t.read)])]
    .filter((n) => n > 0).sort((a, b) => a - b);
  return numbers.map((n) => {
    const r = reads.find((x) => count(x.read) === n);
    let summary = '';
    if (r && r.status === 'ok') summary = str(r.most_likely).trim() ? `Its verdict: ${str(r.most_likely).trim()}.` : 'It gave a verdict.';
    else if (r) summary = `It gave no verdict: ${str(r.reason).trim() || 'no reason recorded'}.`;
    return { read: n, summary, turns: turns.filter((t) => t.read === n) };
  });
}

/** Series of the study no turn looked at, by name ("COR T1 POST (after contrast)"). */
export function notLookedAt(study, draft) {
  const series = study && Array.isArray(study.series) ? study.series : [];
  const out = [];
  for (const s of list(draft && draft.series)) {
    if (!s || (s.status !== 'not_looked' && s.status !== 'skipped')) continue;
    const pos = series.findIndex((x) => x.id === str(s.series));
    const name = pos >= 0 ? seriesName(series[pos], pos) : (str(s.name) || 'A series');
    out.push(s.status === 'skipped' && str(s.reason).trim() ? `${name} (${str(s.reason).trim()})` : name);
  }
  return out;
}

/** "Looked at 2 of 4 series: 17 of 44 pictures, in 2 picture turns." */
export function threadCoverageText(draft) {
  const c = draft && draft.coverage;
  if (!c || !Number.isFinite(Number(c.series_total))) return '';
  const turns = count(list(draft.turns).length);
  const reads = count(c.reads);
  if (!count(c.series_read)) return `The AI could not look at any of the ${plural(count(c.series_total), 'series', 'series')} in this study.`;
  const who = reads > 1 ? `Between them the ${numberWord(reads)} reads looked` : 'Looked';
  return `${who} at ${count(c.series_read)} of ${plural(count(c.series_total), 'series', 'series')}: `
    + `${count(c.pictures_read)} of ${plural(count(c.pictures_total), 'picture')}, in ${plural(turns, 'picture turn')}. `
    + 'The AI sees a batch of pictures from each series it looks at, not every picture.';
}

function duration(seconds) {
  const s = Math.round(Number(seconds) || 0);
  if (s < 60) return plural(s, 'second');
  return `${Math.floor(s / 60)} min ${s % 60} s`;
}

/** "This read took 8 calls to the AI and 2 min 41 s (380,000 tokens read, 9,000 written)." */
export function costText(draft) {
  const c = draft && draft.cost;
  if (!c || !Number.isFinite(Number(c.calls))) return '';
  const failed = count(c.calls_failed);
  const tokens = count(c.tokens_in) || count(c.tokens_out)
    ? ` (${count(c.tokens_in).toLocaleString('en-US')} tokens read, ${count(c.tokens_out).toLocaleString('en-US')} written)` : '';
  return `This read took ${plural(count(c.calls), 'call')} to the AI`
    + `${failed ? `, ${failed} of which failed,` : ''} and ${duration(c.seconds)}${tokens}.`;
}

/* ---------------------------------------------------------------- a running or finished read */
/** A running read's stage in plain words; '' when the stage is not the threaded read's. */
export function threadStageText(job, study) {
  const stage = str(job && job.stage);
  const series = study && Array.isArray(study.series) ? study.series : [];
  const m = /^(?:read(\d+)\/(\d+):)?(?:(locate|look|choose):(\d+):(\d+)(?::(\d+))?|(verdict|measure))$/.exec(stage);
  if (m) {
    const [, r, total, what, k, max, number, verdict] = m;
    // Several reads run one after another: say which one this is.
    const lead = Number(total) > 1 ? `Read ${r} of ${total}: ` : '';
    const say = (text) => (lead ? `${lead}${text[0].toLowerCase()}${text.slice(1)}` : text);
    if (verdict === 'measure') return `${lead}BALM is measuring the area before and after contrast…`;
    if (verdict) return say('The AI is giving its verdict from the pictures alone…');
    const pos = number ? Number(number) - 1 : -1;
    const name = pos >= 0 && series[pos] ? seriesName(series[pos], pos) : (number ? `series ${number}` : 'the pictures');
    const turn = Number(max) > 1 ? ` (picture turn ${k} of up to ${max})` : '';
    if (what === 'locate') return say(`Finding the area of concern in ${name}${turn}…`);
    if (what === 'look') return say(`The AI is looking at ${name}${turn}…`);
    return say('The AI is choosing which series to look at next…');
  }
  if (stage === 'plan') return 'Working out what to look at…';
  if (stage === 'record') return 'The verdict is stored. Now comparing it with your record…';
  if (stage === 'save') return 'Saving the draft…';
  return '';
}

/** The line under the button when a threaded read has finished. */
export function threadReadyText(draft) {
  const verdict = (draft && draft.pictures_only) || {};
  if (verdict.status !== 'ok') return 'The AI looked at the pictures but did not give a verdict. The draft below says why.';
  const sure = list(verdict.features_sure).length;
  const fit = draft.reconciliation && draft.reconciliation.status === 'ok'
    ? ' It was then compared with your record.' : '';
  const a = agreement(verdict);
  if (a.counted && a.reads > 1) {
    if (a.readsOk <= 1) {
      return `The draft is ready, but only one of the ${numberWord(a.reads)} reads gave a verdict, so nothing in it was `
        + `confirmed by a second read.${fit}`;
    }
    const settled = a.agreed.length + a.unsettled.length;
    return `The draft is ready: at least two of the ${numberWord(a.reads)} reads agreed on ${plural(settled, 'point')}`
      + `${a.varied.length ? `, and ${plural(a.varied.length, 'point')} varied between reads` : ''}.${fit}`;
  }
  return `The draft is ready: a verdict from the pictures alone, with ${plural(sure, 'thing')} the AI is sure it saw.${fit}`;
}
