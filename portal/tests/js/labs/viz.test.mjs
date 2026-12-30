import { test } from "node:test";
import assert from "node:assert/strict";
import {
  chart, csvCell, csvOfFacts, deltaArrow, deltaWords, flagText, flagTone, flagWords,
  fmtDate, fmtValue, groupByPanel, jobMessage, manualPayload, niceTicks,
  needsRetry, PANEL_ORDER, plainError, plotPlan, pointLabel, reasonWords, reportLine,
  scaleLinear, sortConfirmQueue, tableRows, wasCompared,
} from "../../../static/lanes/labs/viz.js";

const fact = (over = {}) => ({
  name: "Glucose", group: "glu_serum", panel: "Metabolic Panel",
  value_raw: "102", canonical_value: 102, canonical_unit: "mg/dL",
  unit_raw: "mg/dL", value_kind: "number", collected: "2026-03-14",
  range_low: 70, range_high: 99, range_text: "70 – 99", flag: "H",
  range_unit: "mg/dL", compared: "range",   // as the server sends a compared result
  needs_confirm: false, confirm_reasons: [], ...over,
});

test("scaleLinear maps domain onto range", () => {
  const s = scaleLinear([0, 10], [0, 100]);
  assert.equal(s(5), 50);
  assert.equal(s(0), 0);
  assert.equal(s(10), 100);
});

test("scaleLinear collapses degenerate domain to midpoint", () => {
  const s = scaleLinear([3, 3], [0, 100]);
  assert.equal(s(3), 50);
});

test("scaleLinear extrapolates linearly", () => {
  const s = scaleLinear([0, 1], [10, 20]);
  assert.equal(s(2), 30);
});

test("niceTicks returns sane steps", () => {
  const t = niceTicks(0, 10, 5);
  assert.deepEqual(t, [0, 2, 4, 6, 8, 10]);
});

test("niceTicks handles equal bounds", () => {
  assert.deepEqual(niceTicks(5, 5, 4), [5]);
});

test("fmtValue trims float noise", () => {
  assert.equal(fmtValue(100.8896000001), "100.89");
  assert.equal(fmtValue(102.0), "102");
  assert.equal(fmtValue(null), "");
});

test("fmtDate shortens ISO dates", () => {
  assert.equal(fmtDate("2026-03-14"), "2026-03-14");
  assert.equal(fmtDate("2026-03-14T07:30:00"), "2026-03-14");
  assert.equal(fmtDate(undefined), "—");
});

test("flagTone maps flags to badge tones", () => {
  assert.equal(flagTone("H", false), "hold");
  assert.equal(flagTone("HH", false), "fail");
  assert.equal(flagTone("LL", false), "fail");
  // green only for a value the server compared with a range (it used to be
  // green for any value without a flag, compared or not)
  assert.equal(flagTone(null, false, "range"), "pass");
  assert.equal(flagTone(null, false), "");
  for (const why of ["no_range", "no_unit", "other_unit", "not_number", "", null, "zzz"]) {
    assert.equal(flagTone(null, false, why), "", String(why));
  }
  assert.equal(flagTone("H", false, "no_range"), "hold", "a printed flag still colours");
  assert.equal(flagTone(null, true), "hold");
});

test("flagText renders critical text", () => {
  assert.equal(flagText("HH", false), "crit H");
  assert.equal(flagText(null, true), "confirm?");
  assert.equal(flagText(null, false), "");
});

test("deltaArrow renders direction and percent", () => {
  assert.equal(deltaArrow({ direction: "up", pct: 10 }), "↑ +10%");
  assert.equal(deltaArrow({ direction: "down", pct: -7.4 }), "↓ -7.4%");
  assert.equal(deltaArrow({ direction: "flat", pct: 0 }), "→ 0%");
  assert.equal(deltaArrow(null), "");
});

test("groupByPanel groups and orders panels", () => {
  const groups = groupByPanel([
    fact({ panel: "Urinalysis", name: "pH" }),
    fact({ name: "Glucose" }),
    fact({ panel: "Complete Blood Count", name: "WBC" }),
  ]);
  assert.deepEqual(groups.map((g) => g.panel),
    ["Complete Blood Count", "Metabolic Panel", "Urinalysis"]);
  assert.equal(groups[0].facts[0].name, "WBC");
});

test("groupByPanel sorts unknown panels last", () => {
  const groups = groupByPanel([fact({ panel: "Zebra Panel" }), fact()]);
  assert.equal(groups[groups.length - 1].panel, "Zebra Panel");
});

test("chart emits an svg with reference band and focusable points", () => {
  const svg = chart([fact({ collected: "2026-03-14" }),
    fact({ canonical_value: 95, collected: "2026-06-15", flag: null })],
    { label: "Glucose trend" });
  assert.ok(svg.startsWith("<svg"));
  assert.ok(svg.includes('class="lane-labs-band"'));
  assert.ok(svg.includes('tabindex="0"'));
  assert.ok(svg.includes('role="button"'));
  assert.ok(svg.includes("Glucose: 102 mg/dL on 2026-03-14 (H)"));
  assert.ok(svg.includes("2026-06-15"));
  assert.ok(svg.includes("reference"));
});

test("chart marks unconfirmed points as open circles", () => {
  const svg = chart([fact({ needs_confirm: true })]);
  assert.ok(svg.includes("lane-labs-pt-open"));
});

test("chart single point has no connecting path", () => {
  const svg = chart([fact()]);
  assert.ok(!svg.includes("<path"));
  assert.ok(svg.includes("<circle"));
});

test("chart empty and qualitative series return empty string", () => {
  assert.equal(chart([]), "");
  assert.equal(chart([fact({ value_kind: "qual", canonical_value: null,
    qual: "Negative" })]), "");
});

test("chart escapes hostile labels", () => {
  const svg = chart([fact({ name: '<script>alert("x")</script>' })]);
  assert.ok(!svg.includes("<script"));
  assert.ok(svg.includes("&lt;script&gt;"));
});

test("tableRows exposes fallback view data", () => {
  const rows = tableRows([fact()]);
  assert.equal(rows[0].date, "2026-03-14");
  assert.equal(rows[0].value, "102");
  assert.equal(rows[0].printed, "102 mg/dL");
  assert.equal(rows[0].flag, "H");
});

test("sortConfirmQueue ranks disagreements first", () => {
  const sorted = sortConfirmQueue([
    { confirm_reasons: ["low_confidence"], created: "2026-01-01" },
    { confirm_reasons: ["voter_disagreement"], created: "2026-02-02" },
  ]);
  assert.equal(sorted[0].confirm_reasons[0], "voter_disagreement");
});

test("needsRetry flags review states only", () => {
  assert.equal(needsRetry({ status: "needs_review" }), true);
  assert.equal(needsRetry({ status: "failed" }), true);
  assert.equal(needsRetry({ status: "done" }), false);
  assert.equal(needsRetry({ status: "degraded" }), false);
});

test("csvOfFacts quotes and escapes", () => {
  const csv = csvOfFacts([fact({ name: 'Glucose, "fasting"' })]);
  const line = csv.split("\n")[1];
  assert.ok(line.startsWith('"Glucose, ""fasting"""'));
  assert.ok(csv.startsWith("name,panel,date"));
});

// Security review (Low): a report can name a test "=HYPERLINK(...)"; a
// spreadsheet opening the export must show it, not run it.
test("csvCell defuses what a spreadsheet would run as a formula", () => {
  for (const [cell, written] of [
    ['=HYPERLINK("http://x.example.test")', `"'=HYPERLINK(""http://x.example.test"")"`],
    ["+cmd|' /C calc'!A0", "'+cmd|' /C calc'!A0"],
    ["-2+3", "'-2+3"], ["@SUM(A1)", "'@SUM(A1)"], ["\tx", "'\tx"], ["\rx", `"'\rx"`],
    ["-AT", "'-AT"], ["=1,2", `"'=1,2"`],
  ]) assert.equal(csvCell(cell), written, cell);
});

test("csvCell leaves results as they are: signed numbers and dipstick signs", () => {
  for (const cell of ["-2.5", "+1", "-0", "1e-5", "-", "+", "++", "+++", "Glucose", "<5", "102",
    "", "p.Gly12Asp", "H"]) assert.equal(csvCell(cell), cell, cell);
  assert.equal(csvCell(-2.5), "-2.5");
  assert.equal(csvCell(null), "");
  assert.equal(csvCell(undefined), "");
});

test("csvOfFacts defuses every cell read from a report", () => {
  const csv = csvOfFacts([fact({
    name: "=cmd|' /C calc'!A0", panel: "@panel", value_raw: "-2.5", canonical_value: -2.5,
    canonical_unit: "+unit", confirm_reasons: ["=x"], loinc: "-1+1", flag: "H",
  })]);
  const cells = csv.split("\n")[1].split(",");
  assert.equal(cells[0], "'=cmd|' /C calc'!A0");
  assert.equal(cells[1], "'@panel");
  assert.equal(cells[3], "-2.5", "a negative result stays a number");
  assert.equal(cells[4], "'+unit");
  assert.equal(cells[5], "'-2.5 mg/dL", "the printed value with its unit is text, not a number");
  assert.equal(cells[9], "'=x");
  assert.equal(cells[10], "'-1+1");
  for (const cell of cells) assert.ok(!/^[=@]/.test(cell), cell);
});

test("pointLabel includes unit, date and flag", () => {
  const s = pointLabel(fact());
  assert.match(s, /Glucose: 102 mg\/dL on 2026-03-14 \(H\)/);
});

test("PANEL_ORDER is the canonical page order", () => {
  assert.equal(PANEL_ORDER[0], "Complete Blood Count");
  assert.ok(PANEL_ORDER.includes("Urinalysis"));
});

// ------------------------------------------------ words a patient reads
test("flagWords / deltaWords say it in words", () => {
  assert.equal(flagWords("H", false), "High");
  assert.equal(flagWords("L", false), "Low");
  assert.equal(flagWords("HH", false), "Very high");
  assert.equal(flagWords("LL", false), "Very low");
  assert.equal(flagWords("A", false), "Abnormal");
  // "In range" is said only of a value the server compared with a range.
  // (This test pinned "In range" for any value without a flag.)
  assert.equal(flagWords("", false, "range"), "In range");
  assert.equal(flagWords(null, false, "range"), "In range");
  assert.equal(flagWords("H", true), "To check");
  assert.equal(deltaWords(null), "");
  assert.equal(deltaWords({ direction: "up", pct: 5 }), "Up 5%");
  assert.equal(deltaWords({ direction: "down", pct: -12.5 }), "Down 12.5%");
  assert.equal(deltaWords({ direction: "flat", pct: 0 }), "No change");
  assert.equal(deltaWords({ direction: "up", pct: null }), "Up");
});

test("reasonWords: one sentence, codes that mean the same collapse, none leak", () => {
  assert.equal(reasonWords([]), "");
  assert.equal(reasonWords(null), "");
  assert.equal(reasonWords(["ai_unavailable_single_voter", "single_voter"]),
    "It was read once only, with no second check.");
  assert.equal(reasonWords(["voter_disagreement", "unit_conflict", "low_confidence"]),
    "Two readings of the value differ; two readings disagree on the unit; the print was hard to read.");
  assert.equal(reasonWords(["unmapped_analyte"]), "BALM does not recognise this test name.");
  const unknown = reasonWords(["some_new_code"]);
  assert.equal(unknown, "It needs a second look.");
  for (const code of ["unmapped_analyte", "mapping_uncertain", "unit_missing", "unit_incompatible",
    "unit_conflict", "voter_disagreement", "voter_row_mismatch", "low_confidence", "single_voter",
    "ai_unavailable_single_voter", "model_only", "zzz"]) {
    const w = reasonWords([code]);
    assert.ok(!/_|voter|analyte|mapping/.test(w), `${code} -> ${w}`);
  }
});

test("jobMessage: every outcome is a sentence with the right next step", () => {
  const done = (result) => jobMessage({ status: "done", result });
  assert.deepEqual(done({ status: "done", facts: 6, needs_confirm: 0 }),
    { tone: "pass", retry: false, text: "6 results added." });
  assert.deepEqual(done({ status: "done", facts: 1, needs_confirm: 1 }),
    { tone: "hold", retry: false, text: "1 result added, 1 to check below." });
  const deg = done({ status: "degraded", facts: 6, needs_confirm: 6, degraded: true });
  assert.equal(deg.tone, "hold");
  assert.match(deg.text, /^6 results added\. The AI double-check was unavailable/);
  const notLab = done({ status: "needs_review", error: "not_a_lab_report", facts: 0 });
  assert.equal(notLab.retry, false, "retrying a non-lab file would only repeat it");
  const notLabNoAi = done({ status: "needs_review", error: "not_a_lab_report", degraded: true });
  assert.equal(notLabNoAi.retry, true, "judged without the AI reader: reading again can find results (E36)");
  assert.match(notLab.text, /^No lab results were found in this file, so nothing was added\./);
  const unread = done({ status: "needs_review", error: "no_results_read", facts: 0 });
  assert.equal(unread.retry, true);
  assert.match(unread.text, /^No results could be read from this file's layout, and the AI reader was unavailable/);
  const unreadNoAi = done({ status: "needs_review", error: "no_results_read", ai_used: false });
  assert.match(unreadNoAi.text, /Turning on AI processing/);
  const consent = done({ status: "needs_review", error: "consent_required" });
  assert.equal(consent.retry, true);
  assert.match(consent.text, /permission for AI processing/);
  const aiDown = done({ status: "needs_review", error: "ai_unavailable" });
  assert.equal(aiDown.retry, true);
  assert.match(aiDown.text, /unavailable right now/);
  const failed = jobMessage({ status: "failed", error: "ValueError: boom" });
  assert.equal(failed.retry, true);
  assert.equal(failed.tone, "fail");
  for (const m of [notLab, unread, unreadNoAi, consent, aiDown, failed, deg, jobMessage(null)]) {
    assert.ok(!/ValueError|not_a_lab|no_results|consent_required|ai_unavailable|needs_review|voter|queued/.test(m.text), m.text);
  }
});

test("manualPayload: rows in, POST body or the first problem in words", () => {
  const rows = [{ name: " Glucose ", value: " 102 ", unit: " mg/dL " },
    { name: "", value: "", unit: "" }, { name: "Sodium", value: "140", unit: "" }];
  assert.deepEqual(manualPayload("2026-11-01", rows), { body: { collected_at: "2026-11-01",
    rows: [{ name: "Glucose", value: "102", unit: "mg/dL" }, { name: "Sodium", value: "140" }] } });
  assert.equal(manualPayload("2026-11-01", []).error, "Enter at least one test name and its result.");
  assert.equal(manualPayload("2026-11-01", [{ name: "", value: "", unit: "" }]).error,
    "Enter at least one test name and its result.");
  assert.equal(manualPayload("2026-11-01", [{ name: "Glucose", value: "" }]).error,
    "Enter the result for Glucose.");
  assert.match(manualPayload("2026-11-01", [{ name: "", value: "102" }]).error,
    /needs the name of the test/);
  assert.equal(manualPayload("", [{ name: "Glucose", value: "102" }]).error,
    "Choose the date the sample was taken.");
  assert.equal(manualPayload("11/01/2026", [{ name: "Glucose", value: "102" }]).error,
    "Choose the date the sample was taken.");
});

test("reportLine describes a report without status codes", () => {
  assert.deepEqual(reportLine({ kind: "pdf", filename: "cmp.pdf", status: "done", n_facts: 6, n_needs_confirm: 2 }),
    { title: "cmp.pdf", tone: "pass", retry: false, detail: "6 results" });
  assert.deepEqual(reportLine({ kind: "manual", filename: "manual entry", status: "done", n_facts: 1 }),
    { title: "Typed in by hand", tone: "pass", retry: false, detail: "1 result" });
  assert.equal(reportLine({ filename: "p.png", status: "pending" }).detail, "Being read…");
  const failed = reportLine({ filename: "p.png", status: "failed", error: "KeyError" });
  assert.equal(failed.retry, true);
  assert.ok(!failed.detail.includes("KeyError"));
  const notLab = reportLine({ filename: "letter.pdf", status: "needs_review", error: "not_a_lab_report" });
  assert.equal(notLab.retry, false);
  assert.match(notLab.detail, /No lab results were found/);
  assert.equal(reportLine({ status: "degraded", n_facts: 0 }).title, "Uploaded file");
});

test("plainError never shows raw server text", () => {
  const e = (code, status, message) => ({ code, status, message });
  assert.match(plainError(e("consent_required", 409, "store")), /permission to store data/);
  assert.match(plainError(e("consent_required", 409, "ai_processing")), /AI processing and literature search/);
  assert.match(plainError(e("network", 0, "network error")), /cannot be reached/);
  assert.match(plainError(e("internal", 500, "Traceback")), /cannot be reached/);
  assert.match(plainError(e("not_found", 404, "report not found")), /no longer there/);
  assert.match(plainError(e("bad_request", 405, "Method Not Allowed")), /cannot do that yet/);
  assert.match(plainError(e("bad_request", 400, "collected_at must be YYYY-MM-DD")), /date the sample was taken/);
  assert.match(plainError(e("bad_request", 400, "value required for correct")), /Type the corrected value first/);
  const unknown = plainError(e("bad_request", 400, "KeyError: zzz"));
  assert.match(unknown, /did not work and nothing was changed/);
  assert.ok(!/KeyError|zzz/.test(unknown));
});

test("groupByPanel: a panel printed in capitals joins its group", () => {
  const g = groupByPanel([
    fact({ name: "Glucose", panel: "Metabolic Panel" }),
    fact({ name: "Sodium", panel: "METABOLIC PANEL" }),
    fact({ name: "Zinc", panel: "trace elements" }),
    fact({ name: "Copper", panel: "Trace Elements" }),
    fact({ name: "Mystery", panel: "" }),
  ]);
  assert.deepEqual(g.map((x) => [x.panel, x.facts.map((f) => f.name)]), [
    ["Metabolic Panel", ["Glucose", "Sodium"]],
    ["Other", ["Mystery"]],
    ["trace elements", ["Copper", "Zinc"]],
  ]);
});

// ------------------------------------------------------------------------
// Bug scan 2026-11-22, S10: units, and "In range" only for what was compared
// ------------------------------------------------------------------------
const UNCOMPARED = [
  ["no_range", "No range to compare with"],
  ["no_unit", "No unit, so not compared"],
  ["other_unit", "Different unit, so not compared"],
  ["not_number", "Not compared"],
];

test("S10c: a value with no flag is 'In range' only when the server compared it with a range", () => {
  assert.equal(wasCompared("range"), true);
  for (const [code, words] of UNCOMPARED) {
    assert.equal(wasCompared(code), false, code);
    assert.equal(flagWords(null, false, code), words);
    assert.equal(flagWords("", false, code), words);
    assert.equal(flagTone(null, false, code), "", `${code} is not coloured as good`);
  }
  // no answer, or one this page does not know, is "not compared": never in range
  for (const odd of [undefined, null, "", "in_range", "yes", true, 1, "RANGE", "range "]) {
    assert.equal(wasCompared(odd), false, String(odd));
    assert.equal(flagWords(null, false, odd), "Not compared", String(odd));
    assert.notEqual(flagTone(null, false, odd), "pass", String(odd));
  }
  // a flag (the report's own, or a critical mark) is said whatever was compared
  assert.equal(flagWords("H", false, "no_range"), "High");
  assert.equal(flagWords("LL", false, "no_unit"), "Very low");
  assert.equal(flagWords("A", false, "not_number"), "Abnormal");
  assert.equal(flagWords(null, true, "no_unit"), "To check");
  for (const [, words] of UNCOMPARED) assert.ok(!/_|compared:|null|undefined/.test(words), words);
});

test("S10c: the table view and the CSV say why nothing was compared", () => {
  const noRange = fact({ name: "Hemoglobin", canonical_value: 7.5, canonical_unit: "g/dL", value_raw: "7.5",
    unit_raw: "g/dL", flag: null, range_low: null, range_high: null, range_text: null, range_unit: null,
    compared: "no_range" });
  const noUnit = fact({ value_raw: "5.5", unit_raw: null, canonical_value: null, canonical_unit: null, flag: null,
    range_low: null, range_high: null, range_text: null, range_unit: null, compared: "no_unit" });
  const inRange = fact({ canonical_value: 90, value_raw: "90", flag: null });
  const rows = tableRows([noRange, noUnit, inRange, fact()]);
  assert.deepEqual(rows.map((r) => r.status),
    ["No range to compare with", "No unit, so not compared", "In range", "High"]);
  // the short code "ok" is for a compared value only (it used to be every value without a flag)
  assert.deepEqual(rows.map((r) => r.flag), ["", "", "ok", "H"]);
  assert.deepEqual(rows.map((r) => r.range), ["", "", "70 – 99", "70 – 99"]);
  const csv = csvOfFacts([noRange, noUnit, inRange, fact()]).trim().split("\n");
  assert.equal(csv[0], "name,panel,date,value,unit,printed,flag,critical,needs_confirm,reasons,loinc,status");
  const endings = [",No range to compare with", ",\"No unit, so not compared\"", ",In range", ",High"];
  csv.slice(1).forEach((line, i) => assert.ok(line.endsWith(endings[i]), line));
  assert.deepEqual(csv.slice(1).map((line) => line.split(",")[6]), ["", "", "", "H"]);
});

test("S10c: no place in the page's code says 'In range' or colours green on its own", async () => {
  const { readFileSync } = await import("node:fs");
  const dir = new URL("../../../static/lanes/labs/", import.meta.url);
  const viz = readFileSync(new URL("viz.js", dir), "utf8");
  const page = readFileSync(new URL("page.js", dir), "utf8");
  const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
  // the words are made in one place, behind the server's answer
  assert.equal((code(viz).match(/"In range"/g) || []).length, 1);
  assert.match(code(viz), /if \(wasCompared\(compared\)\) return "In range";/);
  assert.equal(/In range|"ok"/.test(code(page)), false);
  assert.equal((code(viz).match(/"ok"/g) || []).length, 1);
  assert.match(code(viz), /wasCompared\(f\.compared\) \? "ok" : ""/);
  // every caller hands over what the server said (three arguments), so a new
  // caller cannot fall back to "no flag means in range"
  for (const [name, src] of [["viz.js", code(viz)], ["page.js", code(page)]]) {
    const calls = [...src.matchAll(/\b(flagWords|flagTone)\(([^()]*)\)/g)]
      .filter((m) => !/^\s*flag, needsConfirm/.test(m[2]));   // the two definitions
    for (const m of calls) {
      assert.equal(m[2].split(",").length, 3, `${name}: ${m[0]}`);
      assert.match(m[2], /\.compared\s*$/, `${name}: ${m[0]}`);
    }
    if (name === "page.js") assert.ok(calls.length >= 2, "the list uses both");
  }
  // "pass" for a result comes from flagTone alone; the one summary badge is behind the in_range count
  assert.equal(/badge pass/.test(code(viz)), false);
  const passes = code(page).match(/.*badge pass.*/g) || [];
  assert.equal(passes.length, 2);
  assert.match(code(page), /else if \(inRange && inRange === s\.analytes_tracked\) \{\s*kids\.push\(ctxRef\.h\("span", \{ class: "badge pass" \}, "All within the usual range"\)\);/);
  assert.match(code(page), /else if \(inRange\) \{\s*kids\.push\(ctxRef\.h\("span", \{ class: "badge pass" \}, `\$\{inRange\} within the usual range`\)\);/);
});

// what the server sends for the corpus report printed in SI units (E-si-molar.pdf)
const SI = (over = {}) => fact({
  name: "Glucose", value_raw: "5.6", unit_raw: "mmol/L", canonical_value: 100.8896, canonical_unit: "mg/dL",
  range_raw: "3.9-5.5", range_low: 70.2624, range_high: 99.088, range_text: "70.26 - 99.09 mg/dL",
  range_unit: "mg/dL", range_source: "report", flag: "H", compared: "range", ...over,
});
const bandOf = (svg) => {
  const m = /<rect x="[\d.]+" y="([\d.]+)" width="[\d.]+" height="([\d.]+)" class="lane-labs-band"/.exec(svg);
  return m ? { top: Number(m[1]), bottom: Number(m[1]) + Number(m[2]) } : null;
};
const dotsOf = (svg) => [...svg.matchAll(/<circle cx="[\d.]+" cy="([\d.]+)"/g)].map((m) => Number(m[1]));

test("S10b: the value and the range beside it are in one unit, in the list row and on the chart", () => {
  const row = tableRows([SI()])[0];
  assert.deepEqual([row.value, row.unit, row.range, row.printed],
    ["100.89", "mg/dL", "70.26 - 99.09 mg/dL", "5.6 mmol/L"]);
  // a point just above its range sits just above the band; one inside it sits inside
  const inside = SI({ canonical_value: 85, value_raw: "4.7", flag: null, collected: "2026-06-01" });
  const svg = chart([SI(), inside]);
  const band = bandOf(svg);
  const [above, within] = dotsOf(svg);
  assert.ok(band, "a band is drawn");
  assert.ok(above < band.top && band.top - above < 12, `just above the band: ${above} against ${band.top}`);
  assert.ok(within > band.top && within < band.bottom, `inside the band: ${within}`);
});

test("S10b: a range that is not stated in the unit of the points is not drawn", () => {
  // the shape the release before 2026-11-22 sent: value converted, range still in mmol/L
  const old = SI({ range_low: 3.9, range_high: 5.5, range_text: "3.9-5.5", range_unit: undefined });
  assert.equal(bandOf(chart([old, { ...old, collected: "2026-02-01" }])), null);
  for (const unit of ["mmol/L", "", null]) {
    assert.equal(bandOf(chart([SI({ range_low: 3.9, range_high: 5.5, range_unit: unit })])), null, String(unit));
  }
  // and the points keep their own scale: no axis stretched down to 3.9
  const svg = chart([old, { ...old, canonical_value: 95, collected: "2026-02-01" }]);
  const ticks = [...svg.matchAll(/class="lane-labs-tick">([\d.]+)<\/text>/g)].map((m) => Number(m[1]));
  assert.ok(Math.min(...ticks) > 50, String(ticks));
});

test("S10a: results in another unit are left off the chart, and counted", () => {
  const mg = (v, day) => fact({ name: "LDL", canonical_value: v, value_raw: String(v), flag: null, collected: day,
    range_low: 0, range_high: 100, range_text: "0 - 100" });
  // LDL typed in mmol/L: BALM could not convert it, so it keeps its unit and has no range
  const mmol = fact({ name: "LDL", canonical_value: 4.9, canonical_unit: "mmol/L", value_raw: "4.9",
    unit_raw: "mmol/L", flag: null, collected: "2026-09-01", range_low: null, range_high: null,
    range_text: null, range_unit: null, compared: "other_unit" });
  const series = [mg(130, "2026-01-01"), mg(110, "2026-04-01"), mmol];
  assert.deepEqual(plotPlan(series), { unit: "mg/dL", leftOut: 1 });
  const svg = chart(series);
  assert.equal(dotsOf(svg).length, 2, "the mmol/L value is not drawn among the mg/dL ones");
  assert.ok(!svg.includes("4.9 mmol/L"));
  assert.ok(svg.includes("LDL: 130 mg/dL") && svg.includes("LDL: 110 mg/dL"));
  // it never sat inside the mg/dL band: before, the point for 4.9 was drawn within 0 - 100
  const band = bandOf(svg);
  assert.ok(band && dotsOf(svg).every((y) => y < band.top), "both drawn points are above the 0 - 100 band");
  // the unit most results are in wins; a tie goes to the newer; one unit leaves nothing out
  assert.deepEqual(plotPlan([mmol, mg(130, "2026-10-01")]), { unit: "mg/dL", leftOut: 1 });
  assert.deepEqual(plotPlan([mg(130, "2026-01-01"), mmol]), { unit: "mmol/L", leftOut: 1 });
  assert.deepEqual(plotPlan([mg(130, "2026-01-01"), mg(120, "2026-02-01")]), { unit: "mg/dL", leftOut: 0 });
  assert.deepEqual(plotPlan([]), { unit: null, leftOut: 0 });
  assert.deepEqual(plotPlan([fact({ value_kind: "qual", canonical_value: null })]), { unit: null, leftOut: 0 });
  // a value with no unit has no number to draw at all
  assert.equal(chart([fact({ canonical_value: null, canonical_unit: null, value_raw: "5.5", unit_raw: null,
    compared: "no_unit" })]), "");
});

test("a busy upload slot shows the server's own sentence (ERRATA E38)", async () => {
  const viz = await import("../../../static/lanes/labs/viz.js");
  const said = "BALM is taking in other uploads right now. Nothing was saved. Wait a minute and try again.";
  assert.equal(viz.plainError({ code: "upload_busy", status: 503, message: said }), said);
});
