// ERRATA E41 (bug hunt of 24 November 2026): the Labs page's side of the fixes.
// Synthetic values only. Run: node --test tests/js/labs/e41_labs.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { installDom, StubNode } from "../kit/domstub.mjs";
import { h, ui } from "../../../static/kit/balm.js";
import {
  canReadAgain, cmpWords, csvOfFacts, flagTone, flagWords, jobMessage, needsRetry, pointLabel, rangeWords,
  reasonWords, reportLine, shownValue, tableRows, unitWords,
} from "../../../static/lanes/labs/viz.js";

installDom();
const page = (await import("../../../static/lanes/labs/page.js")).default;

const fact = (over = {}) => ({
  fact_id: "f1", group: "trop_i", panel: "Cardiac & Critical", name: "Troponin I",
  value_raw: "<0.01", value_kind: "comparator", cmp: "<", number: 0.01,
  canonical_value: 0.01, canonical_unit: "ng/mL", unit_raw: "ng/mL",
  range_low: null, range_high: 0.04, range_text: "<0.04", range_unit: "ng/mL", compared: "range",
  flag: null, critical: false, needs_confirm: false, confirm_reasons: [], collected: "2026-10-21",
  delta: null, qual: null, ...over,
});

// ------------------------------------------------------------ 1/2/4 word result
test("a word result on a test reported as a number says so in words", () => {
  assert.equal(reasonWords(["word_result"]),
    "The result is a word, but this test is reported as a number.");
  assert.equal(reasonWords(["single_voter", "word_result"]),
    "It was read once only, with no second check; the result is a word, but this test is reported as a number.");
});

// ------------------------------------------------------------ 25 censored values
test("a censored result keeps its sign wherever its number is shown", () => {
  const f = fact();
  assert.equal(shownValue(f), "<0.01");
  assert.match(pointLabel(f), /Troponin I: <0\.01 ng\/mL/);
  assert.equal(tableRows([f])[0].value, "<0.01");
  assert.match(csvOfFacts([f]).split("\n")[1], /,<0\.01,/);
  assert.equal(cmpWords(">="), "≥");
  assert.equal(shownValue(fact({ cmp: null, value_raw: "0.02", canonical_value: 0.02 })), "0.02");
});

test("the results list shows a censored value with its sign", async () => {
  const el = await mounted({ results: [fact({ cmp: ">", value_raw: ">90", canonical_value: 90, name: "eGFR",
    group: "egfr", canonical_unit: "mL/min/{1.73_m2}", unit_raw: "mL/min/1.73m2", range_text: ">59",
    range_unit: "mL/min/{1.73_m2}" })] });
  const text = el.querySelector("#labs-results").textContent;
  assert.ok(text.includes(">90 mL/min/1.73 m²"), text);
  assert.ok(!text.includes("{1.73_m2}"), text);
});

// ------------------------------------------------------------ 26 critical and to check
test("a very high or very low value waiting to be checked keeps the fail tone and says it", () => {
  assert.equal(flagTone("HH", true, "range"), "fail");
  assert.equal(flagTone("LL", true, "range"), "fail");
  assert.equal(flagTone("H", true, "range"), "hold");
  assert.equal(flagWords("HH", true, "range"), "Very high, to check");
  assert.equal(flagWords("LL", true, "range"), "Very low, to check");
  assert.equal(flagWords("H", true, "range"), "To check");
  assert.equal(flagWords("HH", false, "range"), "Very high");
});

test("the check list says a critical value is critical", async () => {
  const k = fact({ fact_id: "k1", name: "Potassium", group: "k", value_raw: "7.4", value_kind: "number",
    cmp: null, canonical_value: 7.4, canonical_unit: "mmol/L", unit_raw: "mmol/L", flag: "HH", critical: true,
    needs_confirm: true, confirm_reasons: ["single_voter", "ai_unavailable_single_voter"] });
  const el = await mounted({ queue: [k], results: [k] });
  const check = el.querySelector("#labs-confirm");
  const badge = check.querySelectorAll("span").find((s) => s.textContent === "Very high, to check");
  assert.ok(badge && badge.getAttribute("class") === "badge fail", check.textContent);
  assert.ok(check.textContent.includes("far outside the usual range"), check.textContent);
});

// ------------------------------------------------------------ 27 units in words
test("UCUM codes are printed as a report prints the unit", () => {
  assert.equal(unitWords("u[IU]/mL"), "µIU/mL");
  assert.equal(unitWords("10*3/uL"), "×10³/µL");
  assert.equal(unitWords("{ratio}"), "");
  assert.equal(unitWords("mg/dL"), "mg/dL");
  assert.equal(unitWords(null), "");
  assert.equal(rangeWords({ range_text: "4.5 - 11 10*3/uL", range_unit: "10*3/uL" }), "4.5 - 11 ×10³/µL");
  assert.equal(rangeWords({ range_text: "70 - 99", range_unit: "mg/dL" }), "70 - 99");
});

// ------------------------------------------------------------ 31 a spreadsheet nothing was read from
test("a spreadsheet with no results says what BALM needs, with no retry", () => {
  const m = jobMessage({ status: "done", result: { status: "needs_review", error: "no_results_read",
    kind: "csv", ai_used: true } });
  assert.equal(m.retry, false);
  assert.match(m.text, /spreadsheet/);
  assert.doesNotMatch(m.text, /AI reader was unavailable/);
  const line = reportLine({ status: "needs_review", error: "no_results_read", kind: "csv", filename: "x.csv" });
  assert.match(line.detail, /spreadsheet/);
});

// ------------------------------------------------------------ 19/32 a report holding several dates
test("a report whose results carry several dates shows their span", async () => {
  const el = await mounted({ reports: [{ id: "r1", kind: "pdf", status: "done", created: "2026-11-24T10:00:00+00:00",
    filename: "trends.pdf", collected_at: "2026-09-28", collected_first: "2026-03-14", n_facts: 6,
    n_needs_confirm: 0, degraded_voter: false, error: null, notes: [] }] });
  const text = el.querySelector("#labs-reports").textContent;
  assert.ok(text.includes("Samples taken Mar 14, 2026 to Sep 28, 2026"), text);
});

// ------------------------------------------------------------ 22 a degraded report can be read again
test("a report read while the AI reader was down can be read again", async () => {
  const deg = { id: "r9", kind: "pdf", status: "degraded", created: "2026-11-23T10:00:00+00:00",
    filename: "outage.pdf", collected_at: "2026-11-23", n_facts: 44, n_needs_confirm: 44,
    degraded_voter: true, error: null, notes: [] };
  assert.equal(canReadAgain(deg), true);
  assert.equal(needsRetry(deg), false);  // the review states keep their own rule
  const line = reportLine(deg);
  assert.equal(line.retry, true);
  assert.match(line.detail, /values you have already checked stay as they are/);
  const job = jobMessage({ status: "done", result: { status: "degraded", facts: 6, needs_confirm: 6, degraded: true } });
  assert.equal(job.retry, true);
  const el = await mounted({ reports: [deg] });
  const btn = el.querySelector("#labs-reports").querySelectorAll("button").find((b) => b.textContent === "Read again");
  assert.ok(btn, el.querySelector("#labs-reports").textContent);
});

// ------------------------------------------------------------ the page, mounted on the strict stub
const SUMMARY = { latest_panel_date: "2026-10-01", analytes_tracked: 1, out_of_range: 0, in_range: 0,
  not_compared: 0, needs_confirmation: 0 };

function installFetch(routes) {
  globalThis.fetch = async (path, init = {}) => {
    const p = String(path).split("?")[0];
    if (!Object.prototype.hasOwnProperty.call(routes, p)) throw new Error(`unexpected fetch: ${path}`);
    return { ok: true, status: 200, json: async () => ({ ok: true, data: routes[p] }), blob: async () => new Blob([]) };
  };
}

async function mounted({ results = [], queue = [], reports = [] } = {}) {
  page.unmount();
  installFetch({
    "/api/auth/session": { user: { id: "u1", email: "syn@example.test", display_name: "Syn", role: "member" }, csrf: "t" },
    "/api/labs/summary": SUMMARY, "/api/labs/results": results, "/api/labs/confirm-queue": queue,
    "/api/labs/reports": reports,
  });
  const ctx = { api: async () => { throw new Error("unused"); }, upload: async () => [], h, ui,
    user: { display_name: "Syn" }, route: "labs", params: {}, nav: () => {} };
  const el = new StubNode("div");
  await page.mount(el, ctx);
  await new Promise((r) => setTimeout(r, 5));
  return el;
}

test("a scanned PDF is said to be a scan, with what to do instead and no retry", () => {
  const m = jobMessage({ status: "done", result: { status: "needs_review", error: "no_results_read",
    kind: "pdf", scanned: true, ai_used: true, degraded: false } });
  assert.equal(m.retry, false);
  assert.match(m.text, /This PDF is a scan/);
  assert.match(m.text, /photo of each page/);
  assert.doesNotMatch(m.text, /AI reader was unavailable/);
  assert.match(reportLine({ status: "needs_review", error: "no_results_read", kind: "pdf", scanned: true }).detail,
    /This PDF is a scan/);
});
