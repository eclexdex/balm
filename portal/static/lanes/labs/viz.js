// static/lanes/labs/viz.js — pure, DOM-free helpers for the Labs page.
// Imported by page.js AND by node --test (tests/js/labs). No window/document
// usage here; every function is data-in -> string/number-out.

export function scaleLinear(domain, range) {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const span = d1 - d0;
  if (span === 0) {
    return () => (r0 + r1) / 2;
  }
  return (v) => r0 + ((v - d0) / span) * (r1 - r0);
}

export function niceTicks(min, max, count = 5) {
  if (!isFinite(min) || !isFinite(max)) return [];
  if (min === max) return [min];
  const span = max - min;
  const step0 = span / Math.max(1, count - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const norm = step0 / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
  const start = Math.ceil(min / step) * step;
  const out = [];
  for (let v = start; v <= max + step * 1e-9; v += step) {
    out.push(Math.round(v * 1e6) / 1e6);
  }
  return out;
}

export function fmtValue(v) {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") {
    const r = Math.round(v * 100) / 100;
    return String(Number.isInteger(r) ? r : +r.toFixed(2));
  }
  return String(v);
}

export function fmtDate(iso) {
  if (!iso) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return `${m[1]}-${m[2]}-${m[3]}`;
}

/** Has the server said this value was compared, in one unit, with the range
 * shown beside it? (`fact.compared`.) Only then may a value with no flag be
 * worded or coloured as in range. Anything else, a missing answer included,
 * is "not compared": the page never works a comparison out for itself. */
export function wasCompared(compared) {
  return compared === "range";
}

/** The badge tone of a status. "" is the plain badge: nothing was compared,
 * so nothing is coloured as good or bad. */
export function flagTone(flag, needsConfirm, compared) {
  // a very high or very low value waiting to be checked keeps the fail tone: shown
  // only as amber "To check", a critical value looked like any other doubt
  if (flag === "HH" || flag === "LL") return "fail";
  if (needsConfirm) return "hold";
  if (flag === "H" || flag === "L" || flag === "A") return "hold";
  return wasCompared(compared) ? "pass" : "";
}

export function flagText(flag, needsConfirm) {
  if (needsConfirm) return "confirm?";
  return { H: "H", L: "L", HH: "crit H", LL: "crit L", A: "abn" }[flag] || "";
}

export function deltaArrow(delta) {
  if (!delta) return "";
  const icon = delta.direction === "up" ? "↑" : delta.direction === "down" ? "↓" : "→";
  const pct = delta.pct === null || delta.pct === undefined
    ? "" : ` ${delta.pct > 0 ? "+" : ""}${delta.pct}%`;
  return icon + pct;
}

export const PANEL_ORDER = [
  "Complete Blood Count", "Metabolic Panel", "Lipid Panel", "Thyroid",
  "Cardiac & Critical", "Coagulation", "Blood Gas", "Iron Studies",
  "Urinalysis", "Drug Levels", "Tumor Markers", "Endocrine", "Vitamins",
  "Vitals", "Other",
];

export function groupByPanel(facts) {
  const groups = new Map();
  for (const f of facts) {
    // one group per panel whatever its capitals: a report that prints
    // "METABOLIC PANEL" belongs with "Metabolic Panel", not beside it
    const raw = String(f.panel || "Other").trim() || "Other";
    const key = PANEL_ORDER.find((p) => p.toLowerCase() === raw.toLowerCase())
      || [...groups.keys()].find((k) => k.toLowerCase() === raw.toLowerCase()) || raw;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(f);
  }
  const sorted = [...groups.keys()].sort((a, b) => {
    const ia = PANEL_ORDER.indexOf(a);
    const ib = PANEL_ORDER.indexOf(b);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib) || a.localeCompare(b);
  });
  for (const k of sorted) {
    groups.get(k).sort((x, y) => (x.name || "").localeCompare(y.name || ""));
  }
  return sorted.map((k) => ({ panel: k, facts: groups.get(k) }));
}

// How a unit BALM keeps as a UCUM code is printed for a person, as reports print
// it. A ratio, an index or a pH has no unit to print. (These codes reached the
// page as they are: "{ratio}", "u[IU]/mL", "10*3/uL", "mL/min/{1.73_m2}".) The
// CSV keeps the codes.
const UNIT_WORDS = {
  "{ratio}": "", "{index}": "", "[pH]": "",
  "mL/min/{1.73_m2}": "mL/min/1.73 m²",
  "u[IU]/mL": "µIU/mL", "m[IU]/L": "mIU/L", "m[IU]/mL": "mIU/mL", "[IU]/L": "IU/L", "[IU]/mL": "IU/mL",
  "10*3/uL": "×10³/µL", "10*6/uL": "×10⁶/µL", "10*9/L": "×10⁹/L", "10*12/L": "×10¹²/L",
  "/[HPF]": "/HPF", "/[LPF]": "/LPF", "/100{WBCs}": "/100 WBC",
  "ug/mL{FEU}": "µg/mL FEU", "mg/L{FEU}": "mg/L FEU", "ng/mL{FEU}": "ng/mL FEU", "ng/mL{DDU}": "ng/mL DDU",
  "mg/g{creat}": "mg/g creatinine", "mg/mg{creat}": "mg/mg creatinine", "ug/mg{creat}": "µg/mg creatinine",
  "{EhrlichU}/dL": "EU/dL", "mm[Hg]": "mmHg", "Cel": "°C", "[degF]": "°F", "[lb_av]": "lb", "[in_i]": "in",
};

export function unitWords(code) {
  if (code === null || code === undefined) return "";
  const s = String(code);
  return Object.prototype.hasOwnProperty.call(UNIT_WORDS, s) ? UNIT_WORDS[s] : s;
}

/** A range as the page shows it: a range BALM converted ends with its UCUM
 * code ("4.5 - 11 10*3/uL"); that code is printed as a unit. */
export function rangeWords(fact) {
  const t = fact.range_text;
  const u = fact.range_unit;
  if (t && u && t.endsWith(` ${u}`)) {
    const w = unitWords(u);
    return (w ? `${t.slice(0, -u.length)}${w}` : t.slice(0, -u.length - 1)).trim();
  }
  return t || "";
}

/** The sign of a censored result ("<0.01", ">90"), for printing before its
 * number: the number alone reads as an exact value it is not. */
export function cmpWords(cmp) {
  return { "<": "<", ">": ">", "<=": "≤", ">=": "≥", "=<": "≤", "=>": "≥", "≤": "≤", "≥": "≥" }[cmp] || "";
}

/** The value as shown: the converted number with its sign, else the word or
 * what was printed. */
export function shownValue(fact) {
  return fact.canonical_value !== null && fact.canonical_value !== undefined
    ? `${cmpWords(fact.cmp)}${fmtValue(fact.canonical_value)}`
    : (fact.qual || fact.value_raw);
}

export function pointLabel(fact) {
  const v = shownValue(fact);
  const unit = fact.canonical_unit ? unitWords(fact.canonical_unit) : (fact.unit_raw || "");
  const flag = fact.flag ? ` (${flagText(fact.flag, fact.needs_confirm)})` : "";
  return `${fact.name}: ${v} ${unit} on ${fmtDate(fact.collected)}${flag}`.trim();
}

// ---------------------------------------------------------------- the chart
const unitOf = (f) => f.canonical_unit || "";

/** What of one test's results can share a chart: numbers in ONE unit. A
 * value BALM could not convert keeps its own unit (LDL typed in mmol/L beside
 * results in mg/dL); drawn on the same axis it would sit inside or outside a
 * band it has nothing to do with. The chart takes the unit most results are
 * in (a tie goes to the newer) and leaves the others to the table view.
 * Returns {unit, leftOut}: the chart's unit ("" or null when there is none)
 * and how many numeric results are in another unit. */
export function plotPlan(series) {
  const numeric = (series || []).filter((f) => typeof f.canonical_value === "number");
  const count = new Map();
  for (const f of numeric) count.set(unitOf(f), (count.get(unitOf(f)) || 0) + 1);
  let unit = null;
  let best = 0;
  for (const f of numeric) {
    const n = count.get(unitOf(f));
    if (n >= best) { best = n; unit = unitOf(f); }
  }
  return { unit, leftOut: numeric.filter((f) => unitOf(f) !== unit).length };
}

export function chart(series, opts = {}) {
  // series: chronological facts of ONE analyte group; drawn in one unit
  const plan = plotPlan(series);
  const pts = (series || []).filter((f) =>
    (typeof f.canonical_value !== "number" || unitOf(f) === plan.unit)
    && ((f.canonical_value !== null && f.canonical_value !== undefined)
      || f.value_kind === "qual"));
  if (pts.length === 0) return "";
  const W = opts.width || 560;
  const H = opts.height || 220;
  const pad = { l: 44, r: 12, t: 14, b: 26 };
  const numeric = pts.filter((f) => typeof f.canonical_value === "number");
  if (numeric.length === 0) return ""; // qualitative series: use the table
  const vals = numeric.map((f) => f.canonical_value);
  // the band comes only from ranges stated in the unit the points are drawn
  // in (range_unit); a range in another unit, or in none, is not drawn
  const ranged = numeric.filter((f) => f.range_unit && f.range_unit === plan.unit);
  const lows = ranged.map((f) => f.range_low).filter((v) => typeof v === "number");
  const highs = ranged.map((f) => f.range_high).filter((v) => typeof v === "number");
  let lo = Math.min(...vals, ...(lows.length ? lows : [Infinity]));
  let hi = Math.max(...vals, ...(highs.length ? highs : [-Infinity]));
  if (!isFinite(lo)) lo = Math.min(...vals);
  if (!isFinite(hi)) hi = Math.max(...vals);
  if (lo === hi) { lo -= 1; hi += 1; }
  const padSpan = (hi - lo) * 0.08;
  lo -= padSpan; hi += padSpan;
  const x = scaleLinear([0, Math.max(pts.length - 1, 1)], [pad.l, W - pad.r]);
  const y = scaleLinear([lo, hi], [H - pad.b, pad.t]);
  const bandTop = typeof lows[0] === "number" && typeof highs[0] === "number"
    ? Math.min(...lows, ...highs) : null;
  const bandBot = bandTop === null ? null : Math.max(...lows, ...highs);
  let out = `<svg class="lane-labs-chart" viewBox="0 0 ${W} ${H}" role="img"`
    + ` aria-label="${esc(opts.label || "trend chart")}">`;
  for (const t of niceTicks(lo, hi, 4)) {
    const yy = y(t);
    out += `<line x1="${pad.l}" y1="${r2(yy)}" x2="${W - pad.r}" y2="${r2(yy)}"`
      + ` class="lane-labs-grid"/>`
      + `<text x="${pad.l - 6}" y="${r2(yy + 4)}" text-anchor="end"`
      + ` class="lane-labs-tick">${fmtValue(t)}</text>`;
  }
  if (bandTop !== null && bandBot !== null && bandTop <= bandBot) {
    out += `<rect x="${pad.l}" y="${r2(y(bandBot))}" width="${W - pad.l - pad.r}"`
      + ` height="${Math.max(1, r2(y(bandTop) - y(bandBot)))}"`
      + ` class="lane-labs-band"/>`
      + `<text x="${W - pad.r - 4}" y="${r2(y(bandBot) - 4)}" text-anchor="end"`
      + ` class="lane-labs-bandlabel">reference</text>`;
  }
  let d = "";
  numeric.forEach((f, i) => {
    const px = r2(x(i));
    const py = r2(y(f.canonical_value));
    d += (d ? " L " : "M ") + px + " " + py;
  });
  if (numeric.length > 1) {
    out += `<path d="${d}" class="lane-labs-line"/>`;
  }
  pts.forEach((f, i) => {
    if (typeof f.canonical_value !== "number") return;
    const px = r2(x(i));
    const py = r2(y(f.canonical_value));
    const cls = f.needs_confirm ? "lane-labs-pt lane-labs-pt-open"
      : f.flag ? "lane-labs-pt lane-labs-pt-flag" : "lane-labs-pt";
    out += `<circle cx="${px}" cy="${py}" r="4.5" class="${cls}" tabindex="0"`
      + ` role="button" aria-label="${esc(pointLabel(f))}"><title>`
      + `${esc(pointLabel(f))}</title></circle>`;
  });
  const first = pts[0];
  const last = pts[pts.length - 1];
  out += `<text x="${pad.l}" y="${H - 8}" class="lane-labs-tick">`
    + `${esc(fmtDate(first.collected))}</text>`;
  if (pts.length > 1) {
    out += `<text x="${W - pad.r}" y="${H - 8}" text-anchor="end"`
      + ` class="lane-labs-tick">${esc(fmtDate(last.collected))}</text>`;
  }
  out += "</svg>";
  return out;
}

export function tableRows(series) {
  return (series || []).map((f) => ({
    date: fmtDate(f.collected),
    value: shownValue(f),
    unit: f.canonical_unit ? unitWords(f.canonical_unit) : (f.unit_raw || ""),
    // "ok" only for a value that was compared with a range and is inside it
    flag: flagText(f.flag, f.needs_confirm) || (wasCompared(f.compared) ? "ok" : ""),
    status: flagWords(f.flag, f.needs_confirm, f.compared),
    range: rangeWords(f) || (f.range_low !== null && f.range_low !== undefined
      ? `${fmtValue(f.range_low)} – ${fmtValue(f.range_high)}` : ""),
    printed: `${f.value_raw}${f.unit_raw ? " " + f.unit_raw : ""}`,
    confirm: f.confirm_reasons || [],
    note: f.note || "",
  }));
}

export function sortConfirmQueue(items) {
  const rank = (it) => {
    const rs = it.confirm_reasons || [];
    if (rs.includes("voter_disagreement")) return 0;
    if (rs.includes("critical") || it.critical) return 1;
    if (rs.includes("low_confidence")) return 2;
    return 3;
  };
  return [...items].sort((a, b) => rank(a) - rank(b)
    || String(a.created || "").localeCompare(String(b.created || "")));
}

export function needsRetry(report) {
  return report.status === "needs_review" || report.status === "failed";
}

/** A report that can be read again: one that needs review or failed, and one read
 * while the AI reader was down (its values were read once only). */
export function canReadAgain(report) {
  return needsRetry(report) || report.status === "degraded";
}

export function csvOfFacts(facts) {
  // "status" (last, so the earlier columns keep their place) says in words
  // what an empty "flag" means: in range, or why nothing was compared
  const head = ["name", "panel", "date", "value", "unit", "printed", "flag",
    "critical", "needs_confirm", "reasons", "loinc", "status"];
  const rows = [head.join(",")];
  for (const f of facts || []) {
    rows.push([f.name, f.panel, f.collected || "",
      f.canonical_value !== null && f.canonical_value !== undefined
        ? `${cmpWords(f.cmp)}${f.canonical_value}` : (f.qual ?? f.value_raw),
      f.canonical_unit || f.unit_raw || "", `${f.value_raw} ${f.unit_raw || ""}`.trim(),
      f.flag || "", f.critical ? "1" : "0", f.needs_confirm ? "1" : "0",
      (f.confirm_reasons || []).join(";"), f.loinc || "",
      flagWords(f.flag, f.needs_confirm, f.compared)]
      .map(csvCell).join(","));
  }
  return rows.join("\n") + "\n";
}

// A cell that a spreadsheet would run as a formula when the file is opened
// (it starts with = + - @, a tab or a carriage return) gets a leading
// apostrophe, so it is shown as the text it is. Test names, units and values
// are read from uploaded reports, so any of them can start that way. Two
// kinds of cell are left as they are, because they are results and cannot be
// formulas: a plain number with its sign ("-2.5") and a cell made only of
// plus and minus signs ("+", "++", "-": how a dipstick result is written).
const FORMULA_START = /^[=+\-@\t\r]/;
const PLAIN_NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const ONLY_SIGNS = /^[+-]+$/;

export function csvCell(v) {
  let s = String(v ?? "");
  if (FORMULA_START.test(s) && !PLAIN_NUMBER.test(s) && !ONLY_SIGNS.test(s)) s = `'${s}`;
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function r2(v) {
  return Math.round(v * 100) / 100;
}

// ------------------------------------------------- words a patient reads
// (the short codes above stay for the chart, the CSV and screen-reader
// labels that other code already pins; the page shows these instead)

// Why a value was not compared with a range (`fact.compared`), in words.
const NOT_COMPARED_WORDS = {
  no_range: "No range to compare with",
  no_unit: "No unit, so not compared",
  other_unit: "Different unit, so not compared",
  not_number: "Not compared",
};

/** A result's status in words: "High", "Very low", "To check", "In range",
 * or why nothing was compared. "In range" is said only of a value the server
 * compared with the range shown beside it (`compared`); a value with no flag
 * and no such comparison is never called in range. */
export function flagWords(flag, needsConfirm, compared) {
  if (needsConfirm) {
    return { HH: "Very high, to check", LL: "Very low, to check" }[flag] || "To check";
  }
  const said = { H: "High", L: "Low", HH: "Very high", LL: "Very low", A: "Abnormal" }[flag];
  if (said) return said;
  if (wasCompared(compared)) return "In range";
  return NOT_COMPARED_WORDS[compared] || "Not compared";
}

const REASON_WORDS = {
  unmapped_analyte: "BALM does not recognise this test name",
  mapping_uncertain: "the test name could mean more than one test",
  unit_missing: "no unit was found",
  unit_incompatible: "the unit does not fit this test",
  unit_conflict: "two readings disagree on the unit",
  voter_disagreement: "two readings of the value differ",
  voter_row_mismatch: "two readings of the value differ",
  low_confidence: "the print was hard to read",
  single_voter: "it was read once only, with no second check",
  ai_unavailable_single_voter: "it was read once only, with no second check",
  model_only: "only the AI reader found it",
  word_result: "the result is a word, but this test is reported as a number",
};

/** Why a value is waiting to be checked, as one plain sentence part. Codes
 * that mean the same thing collapse; an unknown code never shows raw. */
export function reasonWords(reasons) {
  const out = [];
  for (const r of reasons || []) {
    const w = REASON_WORDS[r] || "it needs a second look";
    if (!out.includes(w)) out.push(w);
  }
  if (!out.length) return "";
  const s = out.join("; ");
  return s.charAt(0).toUpperCase() + s.slice(1) + ".";
}

/** Change since the previous result: "Up 5%", "Down 3%", "No change". */
export function deltaWords(delta) {
  if (!delta) return "";
  const word = delta.direction === "up" ? "Up"
    : delta.direction === "down" ? "Down" : "No change";
  if (word === "No change" || delta.pct === null || delta.pct === undefined) return word;
  return `${word} ${Math.abs(delta.pct)}%`;
}

/** How many lines of a file were read and not stored as results, in words
 * ("" for none). The server leaves out a line that has no unit, no range and
 * no flag under a name BALM does not know, when the AI reader did not give
 * it either (a heading or a legend read as a row). Nothing said this before,
 * so a result left out that way went unnoticed. */
export function leftOutWords(n) {
  const k = Number(n) || 0;
  if (k <= 0) return "";
  return (k === 1
    ? "1 line of the file did not look like a result and was left out."
    : `${k} lines of the file did not look like results and were left out.`)
    + " If a result of yours is missing, add it by hand.";
}

/** What an upload/reading job came to: {tone, text, retry}. `job` is the
 * /api/labs/jobs/<id> payload once it has stopped (done or failed). */
export function jobMessage(job) {
  const r = (job && job.result) || {};
  if (!job || job.status === "failed") {
    return { tone: "fail", retry: true,
      text: "This file could not be read. You can try again, or add the results by hand." };
  }
  if (r.status === "needs_review") {
    if (r.error === "not_a_lab_report") {
      // judged without the AI reader (before E36 that could happen): reading
      // it again can find what the parser alone missed
      const again = Boolean(r.degraded || r.degraded_voter);
      return { tone: "hold", retry: again,
        text: again
          ? "No lab results were found in this file, so nothing was added. If it is a lab report, read it again, or add the results by hand."
          : "No lab results were found in this file, so nothing was added. If it is a lab report, add the results by hand." };
    }
    if (r.error === "no_results_read" && r.scanned) {
      // a scan (a picture of each page) has no text in it: neither reader had anything to read
      return { tone: "hold", retry: false,
        text: "This PDF is a scan (a picture of each page), which BALM cannot read yet, so nothing was added. Upload a photo of each page instead, or add the results by hand." };
    }
    if (r.error === "no_results_read" && r.kind === "csv") {
      return { tone: "hold", retry: false,
        text: "No results could be read from this spreadsheet, so nothing was added. BALM needs one column with the test names and one with the results. Check the file, or add the results by hand." };
    }
    if (r.error === "no_results_read") {
      return { tone: "hold", retry: true,
        text: r.ai_used === false
          ? "No results could be read from this file's layout, so nothing was added. Turning on AI processing (Account, then Consents) lets BALM read layouts it does not know; then read it again, or add the results by hand."
          : "No results could be read from this file's layout, and the AI reader was unavailable, so nothing was added. Read it again later, or add the results by hand." };
    }
    if (r.error === "consent_required") {
      return { tone: "hold", retry: true,
        text: "Reading a photo needs your permission for AI processing. Turn it on under Account, then Consents, and try again." };
    }
    return { tone: "hold", retry: true,
      text: "A photo can only be read with the AI reader, which is unavailable right now. Try again later, or add the results by hand." };
  }
  const n = Number(r.facts) || 0;
  const found = `${n} result${n === 1 ? "" : "s"} added`;
  const left = leftOutWords(r.left_out);
  if (r.degraded) {
    // read again once the AI reader is back: the values already checked stay as they are
    return { tone: "hold", retry: true,
      text: `${found}. The AI double-check was unavailable, so please check each value below. You can also read it again later, with the double-check.`
        + (left ? ` ${left}` : "") };
  }
  const c = Number(r.needs_confirm) || 0;
  return { tone: c ? "hold" : "pass", retry: false,
    text: (c ? `${found}, ${c} to check below.` : `${found}.`) + (left ? ` ${left}` : "") };
}

/** Typed-in rows -> the POST /api/labs/manual body, or the first problem in
 * plain words. Empty rows are ignored; a half-filled row is a problem. */
export function manualPayload(collected, rows) {
  const out = [];
  for (const r of rows || []) {
    const name = String((r && r.name) || "").trim();
    const value = String((r && r.value) || "").trim();
    const unit = String((r && r.unit) || "").trim();
    if (!name && !value && !unit) continue;
    if (!name) return { error: "Each result needs the name of the test, for example “Glucose”." };
    if (!value) return { error: `Enter the result for ${name}.` };
    out.push(unit ? { name, value, unit } : { name, value });
  }
  if (!out.length) return { error: "Enter at least one test name and its result." };
  const day = String(collected || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) {
    return { error: "Choose the date the sample was taken." };
  }
  return { body: { collected_at: day, rows: out } };
}

/** One uploaded or typed-in report, described for the "Your reports" list:
 * {title, detail, tone, retry}. */
export function reportLine(report) {
  const r = report || {};
  const typed = r.kind === "manual" || r.filename === "manual entry";
  const title = typed ? "Typed in by hand" : (r.filename || "Uploaded file");
  const n = Number(r.n_facts) || 0;
  if (r.status === "pending") {
    return { title, detail: "Being read…", tone: "run", retry: false };
  }
  if (r.status === "failed") {
    return { title, detail: "Could not be read.", tone: "fail", retry: true };
  }
  if (r.status === "needs_review") {
    const m = jobMessage({ status: "done",
      result: { status: "needs_review", error: r.error, ai_used: r.ai_used,
        degraded_voter: r.degraded_voter, kind: r.kind, scanned: r.scanned } });
    return { title, detail: m.text, tone: m.tone, retry: m.retry };
  }
  const left = leftOutWords(r.left_out);
  if (r.status === "degraded") {
    return { title, tone: "hold", retry: true,
      detail: `${n} result${n === 1 ? "" : "s"}. The AI double-check was unavailable when it was read. `
        + "Read it again to have it checked now; values you have already checked stay as they are."
        + (left ? ` ${left}` : "") };
  }
  // (how many still need checking changes as they are confirmed; the live
  // number is in the chips at the top, so it is not repeated here stale)
  return { title, tone: "pass", retry: false,
    detail: `${n} result${n === 1 ? "" : "s"}` + (left ? `. ${left}` : "") };
}

/** What went wrong, in words a patient can act on (kit ApiError in). Raw
 * server text and exception names never reach the page. */
export function plainError(e) {
  const code = e && e.code;
  const status = (e && e.status) || 0;
  const msg = String((e && e.message) || "");
  if (code === "consent_required") {
    return /ai_processing|literature/.test(msg)
      ? "This needs your permission for AI processing and literature search. Turn it on under Account, then Consents."
      : "Saving lab results needs your permission to store data. Turn it on under Account, then Consents.";
  }
  if (code === "auth_required") return "Please sign in again.";
  // ERRATA E38: the server was taking in other uploads; its own sentence says what to do
  if (code === "upload_busy") return msg || "BALM is taking in other uploads right now. Nothing was saved. Wait a minute and try again.";
  if (code === "ai_unavailable") return "The AI reader is unavailable right now. Please try again later.";
  if (code === "network" || !status || status >= 500) {
    return "Labs cannot be reached right now. Please try again shortly.";
  }
  if (status === 404) return "That is no longer there. Reload the page to see what is current.";
  if (status === 405) return "This server cannot do that yet. Please try again after its next update.";
  if (/collected_at/.test(msg)) return "Choose the date the sample was taken.";
  if (/rows required|too many rows/.test(msg)) return "Enter between 1 and 200 results.";
  if (/value required/.test(msg)) return "Type the corrected value first.";
  if (/retryable/.test(msg)) return "This report has already been read.";
  return "That did not work and nothing was changed. Please try again.";
}
