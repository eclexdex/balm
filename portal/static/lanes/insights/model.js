/* BALM Insights model — pure view-logic (no DOM, no fetch). */

export const AI_BANNER = 'AI-generated — verify with your clinician';
export const NOT_DIAGNOSIS = 'Worked out from your own stored results. It is not a diagnosis.';
export const INTRO = 'See how each of your lab results has moved over time, and get a flag when a result is far from your own usual. '
  + 'Add results in Labs first, then press Run analysis.';

const DAY = new Intl.DateTimeFormat('en', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
/** '2026-09-01' or an ISO timestamp -> 'Sep 1, 2026'; anything else is returned as given. */
export function fmtDay(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  if (!m) return iso ? String(iso) : '';
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return Number.isNaN(d.getTime()) ? String(iso) : DAY.format(d);
}

/** Failure -> one plain sentence. Never a raw server message, code or status. */
export function degradeMessage(err) {
  if (!err) return 'Something went wrong. Please try again.';
  if (err.code === 'consent_required') return consentMessage(err.message);
  // ERRATA E17: a slow or cut-off answer is said as such, not blamed on reachability
  if (err.code === 'ai_timeout') {
    return 'The AI took too long to answer and was stopped, so no note was written. Please try again. The chart and numbers are still your own results.';
  }
  if (err.code === 'ai_truncated') {
    return 'The AI’s answer was cut off before it finished, so no note was saved. Please try again. The chart and numbers are still your own results.';
  }
  if (err.code === 'ai_unavailable' || err.status === 503) {
    return 'The AI helper is not available right now, so no note was written. The chart and numbers are still your own results.';
  }
  if (err.status === 404) return 'There are no results for this test any more. Go back and pick another.';
  if (err.status === 401) return 'Your session has ended. Sign in again to continue.';
  if (err.status === 400 && /at least 2 results/i.test(String(err.message || ''))) {
    return 'A trend needs at least two results. Add another result for this test in Labs first.';
  }
  if (err.status === 400 && /labs source/i.test(String(err.message || ''))) {
    return 'The Labs card is not available on this server, so there is nothing to analyse.';
  }
  if (err.status === 0 || err.code === 'network') return 'Could not reach BALM. Check your connection and try again.';
  return 'Something went wrong on our side and nothing was changed. Please try again.';
}

export function isConsentBlock(err) {
  return Boolean(err && err.code === 'consent_required');
}

export function consentMessage(scope) {
  const name = scope === 'ai_processing' ? 'Let the built-in AI help read my records'
    : scope === 'store' ? 'Keep my records in BALM' : '';
  return name
    ? `This needs your permission first. Turn on “${name}” under Account → Consents, then try again.`
    : 'This needs your permission first. Check Account → Consents, then try again.';
}

export function fmtVal(v) {
  if (v === null || v === undefined) return '—';
  if (typeof v !== 'number') return String(v);
  return Number(v.toFixed(2)).toString();
}

export function stalenessChip(overview) {
  if (!overview || !overview.latest_run) return null;
  if (overview.stale) {
    return { text: 'Your records changed since the last analysis. Run it again.', tone: 'hold' };
  }
  return { text: 'Up to date', tone: 'pass' };
}

export function sourceChips(overview) {
  const out = [];
  for (const [key, s] of Object.entries((overview && overview.sources) || {})) {
    out.push({
      key,
      text: s.available ? sourceName(key) : `${sourceName(key)} is not available on this server`,
      tone: s.available ? '' : 'hold',
    });
  }
  return out;
}

const SOURCE_NAMES = { labs: 'Labs', meds: 'Medications', records: 'Records' };
export function sourceName(key) {
  const k = String(key || '');
  return SOURCE_NAMES[k] || (k.charAt(0).toUpperCase() + k.slice(1));
}

/** How far the latest result sits from the person's usual, in words (|z| > 2 only). */
export function usualWords(z) {
  if (z === null || z === undefined || !Number.isFinite(Number(z)) || Math.abs(z) <= 2) return '';
  return z > 0 ? 'well above your usual' : 'well below your usual';
}

export function resultsLabel(n) {
  const k = Number(n) || 0;
  return `${k} result${k === 1 ? '' : 's'}`;
}

export function analyteRow(a) {
  const badges = [];
  if (a.open_flags > 0) {
    badges.push({ text: `${a.open_flags} flag${a.open_flags === 1 ? '' : 's'}`, tone: 'hold' });
  }
  if (usualWords(a.z)) badges.push({ text: usualWords(a.z), tone: 'hold' });
  // E41: a result Labs still holds "To check" is not in the latest value or the analysis
  if (a.to_check > 0) badges.push({ text: `${a.to_check} to check in Labs`, tone: 'hold' });
  return {
    group: a.group,
    label: a.name || a.group,
    latest: a.latest ? `${fmtVal(a.latest.value)} ${a.unit || ''}`.trim() : '—',
    when: a.latest && a.latest.date ? fmtDay(a.latest.date) : '',
    n: a.n,
    count: resultsLabel(a.n),
    badges,
    aria: `${a.name || a.group}, latest ${fmtVal(a.latest && a.latest.value)} ` +
      `${a.unit || ''} on ${a.latest && a.latest.date ? fmtDay(a.latest.date) : 'unknown date'}, ` +
      `${resultsLabel(a.n)}${a.open_flags ? `, ${a.open_flags} open flag${a.open_flags === 1 ? '' : 's'}` : ''}. Open the trend.`,
  };
}

/** A flag in a sentence, built from the numbers the analysis stored (evidence).
 *  The stored message carries σ / z= / n= shorthand; that is only a fallback. */
export function flagSentence(f) {
  const ev = (f && f.evidence) || {};
  const name = (f && (f.name || f.group)) || 'This test';
  const unit = ev.unit ? ` ${ev.unit}` : '';
  const up = ev.direction === 'up' || ev.direction === 'H';
  if (f && f.kind === 'sigma' && ev.value !== undefined && ev.baseline_mean !== undefined) {
    const n = Number(ev.baseline_n) || 0;
    return `Your latest ${name} result, ${fmtVal(ev.value)}${unit}${ev.date ? ` on ${fmtDay(ev.date)}` : ''}, is `
      + `${up ? 'much higher' : 'much lower'} than your usual level of about ${fmtVal(ev.baseline_mean)}${unit}`
      + `${n ? `, worked out from your ${n} earlier result${n === 1 ? '' : 's'}` : ''}.`;
  }
  if (f && f.kind === 'range_persist' && ev.consecutive) {
    const lo = ev.range_low, hi = ev.range_high;
    const range = (lo !== null && lo !== undefined) || (hi !== null && hi !== undefined)
      ? ` (${lo ?? '—'} to ${hi ?? '—'}${unit})` : '';
    return `Your last ${ev.consecutive} ${name} results were all ${up ? 'above' : 'below'} the reference range${range}.`;
  }
  return (f && f.message) || '';
}

export function flagView(f) {
  const kindLabel = f.kind === 'sigma' ? 'far from your usual'
    : f.kind === 'range_persist' ? 'outside the reference range several times in a row'
    : 'worth a look';
  return {
    id: f.id,
    title: `${f.name || f.group}: ${kindLabel}`,
    detail: flagSentence(f),
    chips: [],
    opened: fmtDay(f.opened_at || (f.created || '').slice(0, 10)),
    state: f.state,
    stateLabel: f.state === 'open' ? 'To look at' : 'Handled',
    stale: Boolean(f.stale),
  };
}

const MARK_WORDS = { H: 'High', L: 'Low', HH: 'Very high', LL: 'Very low', A: 'Abnormal' };

/** The lab's mark in the words and colours the Labs page uses (labs viz.js
 *  flagWords / flagTone): a critical HH / LL is red, every other mark amber.
 *  A value Labs still holds "To check" says so, and a critical one stays red
 *  (E41). null: no mark. */
export function markView(flag, needsConfirm) {
  const f = String(flag || '');
  const words = MARK_WORDS[f] || f;
  const tone = f === 'HH' || f === 'LL' ? 'fail' : 'hold';
  if (needsConfirm) return { text: words ? `${words}, to check` : 'To check', tone };
  return words ? { text: words, tone } : null;
}

/** The results the chart draws: those Labs does not hold "To check" (E41;
 *  the table lists every result, each marked). */
export function chartPoints(points) {
  return (points || []).filter((p) => p && !p.needs_confirm);
}

function rangeText(lo, hi) {
  const has = (v) => v !== null && v !== undefined;
  return has(lo) || has(hi) ? `${fmtVal(lo)} to ${fmtVal(hi)}` : '—';
}

export function pointRows(points) {
  return (points || []).map((p) => ({
    date: fmtDay(p.date || ''),
    value: fmtVal(p.value),
    unit: p.unit || '',
    flag: p.flag || '',
    needsConfirm: Boolean(p.needs_confirm),
    // E41: its own range was printed in the unit the result was written in
    range: p.range_other_unit ? 'In another unit; see Labs' : rangeText(p.range_low, p.range_high),
  }));
}

export function statsRows(stats, unit) {
  const rows = [];
  if (!stats) return rows;
  const u = unit ? ` ${unit}` : '';
  rows.push(['Results on file', String(stats.n)]);
  const waiting = Number(stats.to_check) || 0;
  if (waiting > 0) {
    rows.push(['Waiting to be checked in Labs', `${waiting} result${waiting === 1 ? '' : 's'}, left out of the chart, `
      + `the flags and the AI note until you check ${waiting === 1 ? 'it' : 'them'}`]);
  }
  if (stats.latest) {
    rows.push(['Latest', `${fmtVal(stats.latest.value)}${u}` +
      (stats.latest.date ? ` (${fmtDay(stats.latest.date)})` : '')]);
  }
  if (stats.range && (stats.range[0] !== null || stats.range[1] !== null)) {
    rows.push(['Reference range (from the lab)',
      `${stats.range[0] ?? '—'} to ${stats.range[1] ?? '—'}${u}`]);
  } else if (stats.ranges_differ) {
    // E41: lowest low to highest high is a range no lab printed
    rows.push(['Reference range (from the lab)',
      'Differs between your results; each result’s range is in the table']);
  }
  if (stats.baseline_mean !== null && stats.baseline_mean !== undefined) {
    rows.push(['Your usual level (average of earlier results)', `${fmtVal(stats.baseline_mean)}${u}`]);
    rows.push(['How much it usually varies', `± ${fmtVal(stats.baseline_sd)}${u}`]);
    if (stats.z !== null && stats.z !== undefined) {
      rows.push(['Latest compared with your usual', usualWords(stats.z) || 'within your usual range']);
    }
  }
  return rows;
}

export const COOCCUR_NOTE = 'This lists conditions that were recorded while you were taking a medication. '
  + 'It only shows that the dates overlap. It does not mean the medication caused the condition or treats it.';

export function cooccurTable(data) {
  const head = ['Medication', 'Taken', 'Condition', 'Condition recorded', 'Condition now'];
  const rows = (data && data.rows ? data.rows : []).map((r) => [
    r.med + (r.active === false ? ' (stopped)' : ''),
    `${fmtDay(r.med_from) || 'start not recorded'} to ${r.med_to ? fmtDay(r.med_to) : 'now'}`,
    r.problem, fmtDay(r.problem_date), r.problem_status,
  ]);
  return { head, rows, note: COOCCUR_NOTE };
}

export function explainView(e) {
  return {
    id: e.id,
    model: e.model,
    created: fmtDay((e.created || '').slice(0, 10)),
    text: e.text || '',
    banner: e.banner || AI_BANNER,
    nPoints: e.n_points,
    stale: Boolean(e.stale),
  };
}

/** Said on a saved AI note written about results that have changed since (E41). */
export const STALE_NOTE = 'The results for this test have changed since this note was written (a result was added, '
  + 'corrected or removed), so it may quote a number that is no longer in your records.';
