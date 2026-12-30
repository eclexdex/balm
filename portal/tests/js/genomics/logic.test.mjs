// node --test tests/js/genomics — pure-logic tests for the genomics page.
import test from "node:test";
import assert from "node:assert/strict";

import {
  PageCache, buildFilterQuery, clamp, csvEscape, fmtFc, fmtP, fmtVaf, gcPercent,
  groupErrors, orfLabel, parseSampleList, pgxTone, rnaSignificant,
  significanceTone, summarizeFiles, tabValid, totalPages, variantTitle,
  windowFor, zygosityTone,
} from "../../../static/lanes/genomics/logic.js";

// ------------------------------------------------------------------ windowFor
test("windowFor basic window", () => {
  const w = windowFor(0, 300, 30, 1000, 0);
  assert.equal(w.start, 0);
  assert.equal(w.end, 10);
  assert.equal(w.padTop, 0);
  assert.equal(w.padBottom, (1000 - 10) * 30);
});

test("windowFor overscan and deep scroll", () => {
  const w = windowFor(3000, 300, 30, 1000, 6);
  assert.equal(w.start, 100 - 6);
  assert.equal(w.end, 100 + 10 + 6);
  assert.equal(w.padTop, w.start * 30);
});

test("windowFor clamps at the end of the list", () => {
  const w = windowFor(1e9, 300, 30, 100);
  assert.equal(w.end, 100);
  assert.equal(w.padBottom, 0);
  assert.ok(w.start < 100);
});

test("windowFor degenerate inputs", () => {
  assert.deepEqual(windowFor(-5, 300, 30, 0), { start: 0, end: 0, padTop: 0, padBottom: 0 });
  // NaN viewportH/rowH normalize to 1, default overscan 6 still applies
  assert.deepEqual(windowFor(NaN, NaN, NaN, 10), { start: 0, end: 7, padTop: 0, padBottom: 3 });
});

// ------------------------------------------------------------------ PageCache
test("PageCache returns rows and reports holes", () => {
  const c = new PageCache(async () => ({ rows: [], total: 0 }), 3);
  c.put(0, ["a", "b", "c"], 7);
  const r = c.rowsFor(0, 4);
  assert.deepEqual(r.rows, ["a", "b", "c"]);
  assert.deepEqual(r.holes, [1]);
});

test("PageCache ensure lists missing pages once", () => {
  const c = new PageCache(async () => ({ rows: [], total: 12 }), 3);
  assert.deepEqual(c.ensure(0, 12), [0, 1, 2, 3]);
  assert.deepEqual(c.ensure(0, 12), []); // all pending now
  c.put(1, ["x"], 12);
  c.settle(1);
  // pages 0/2/3 are still pending and 1 is cached: nothing new to request
  assert.deepEqual(c.ensure(3, 12), []);
  // a fetch that settled WITHOUT a put (failed fetch) may be re-requested
  c.settle(2);
  assert.deepEqual(c.ensure(3, 12), [2]);
});

test("PageCache never requests pages beyond total", () => {
  const c = new PageCache(async () => ({ rows: [], total: 5 }), 3);
  c.put(0, [1, 2, 3], 5);
  c.settle(0);
  assert.deepEqual(c.ensure(0, 20), [1]); // page 2 would start at 6 >= total 5
});

test("PageCache reset clears state", () => {
  const c = new PageCache(async () => ({ rows: [], total: 0 }), 3);
  c.put(0, [1], 9);
  c.total = 9;
  c.reset();
  assert.equal(c.total, 0);
  assert.equal(c.has(0), false);
});

// ------------------------------------------------------------------ tones
test("significanceTone maps classes", () => {
  assert.equal(significanceTone("Pathogenic"), "fail");
  assert.equal(significanceTone("Likely pathogenic"), "fail");
  assert.equal(significanceTone("Uncertain significance"), "hold");
  assert.equal(significanceTone("Benign"), "pass");
  assert.equal(significanceTone("Drug response"), "run");
  assert.equal(significanceTone(null), "hold");
});

test("zygosityTone maps classes", () => {
  assert.equal(zygosityTone("hom_alt"), "fail");
  assert.equal(zygosityTone("het"), "run");
  assert.equal(zygosityTone("no_call"), "hold");
  assert.equal(zygosityTone("hom_ref"), "pass");
});

test("pgxTone maps phenotypes", () => {
  assert.equal(pgxTone("Poor metabolizer"), "fail");
  assert.equal(pgxTone("Intermediate metabolizer"), "hold");
  assert.equal(pgxTone("Normal metabolizer"), "pass");
  assert.equal(pgxTone("Rapid metabolizer"), "run");
});

// ------------------------------------------------------------------ formats
test("fmtVaf percentages", () => {
  assert.equal(fmtVaf(0.5), "50.0%");
  assert.equal(fmtVaf(0.987), "98.7%");
  assert.equal(fmtVaf(null), "—");
  assert.equal(fmtVaf("x"), "—");
});

test("fmtP adaptive precision", () => {
  assert.equal(fmtP(0.5), "0.50");
  assert.equal(fmtP(0.05), "0.050");
  assert.equal(fmtP(0.0004), "<0.001");
  assert.equal(fmtP(0), "0");
  assert.equal(fmtP("nope"), "—");
});

test("fmtFc signs values", () => {
  assert.equal(fmtFc(1.5), "+1.50");
  assert.equal(fmtFc(-2.25), "-2.25");
  assert.equal(fmtFc(undefined), "—");
});

test("gcPercent formats", () => {
  assert.equal(gcPercent(0.5), "50.0%");
  assert.equal(gcPercent("x"), "—");
});

// ------------------------------------------------------------------ queries+csv
test("buildFilterQuery skips empties and caps limit", () => {
  const q = buildFilterQuery({ gene: "KRAS", significance: "", zygosity: "het", impact: null }, 40, 9999);
  assert.equal(q, "gene=KRAS&zygosity=het&offset=40&limit=500");
});

test("buildFilterQuery empty filters", () => {
  assert.equal(buildFilterQuery({}, 0, 100), "offset=0&limit=100");
});

test("csvEscape quotes separators and quotes", () => {
  assert.equal(csvEscape("plain"), "plain");
  assert.equal(csvEscape("a,b"), '"a,b"');
  assert.equal(csvEscape('say "hi"'), '"say ""hi"""');
  assert.equal(csvEscape(null), "");
});

// Security review (Low): a gene name comes from the uploaded file; a
// spreadsheet opening the export must show "=HYPERLINK(...)", not run it.
test("csvEscape defuses what a spreadsheet would run as a formula", () => {
  assert.equal(csvEscape('=HYPERLINK("http://x.example.test")'), `"'=HYPERLINK(""http://x.example.test"")"`);
  assert.equal(csvEscape("+cmd|' /C calc'!A0"), "'+cmd|' /C calc'!A0");
  assert.equal(csvEscape("@SUM(A1)"), "'@SUM(A1)");
  assert.equal(csvEscape("-2+3"), "'-2+3");
  assert.equal(csvEscape("\tx"), "'\tx");
  assert.equal(csvEscape("\rx"), `"'\rx"`);
});

test("csvEscape leaves numbers and gene names as they are", () => {
  for (const cell of ["-2.5", "+1", "1e-5", "-", "+", "KRAS", "HLA-B", "0.25", ""]) {
    assert.equal(csvEscape(cell), cell, cell);
  }
  assert.equal(csvEscape(-2.5), "-2.5");
  assert.equal(csvEscape(12), "12");
  assert.equal(csvEscape(undefined), "");
});

// ------------------------------------------------------------------ RNA helpers
test("groupErrors catches unknown, short, and shared samples", () => {
  const samples = ["a", "b", "c", "d"];
  assert.deepEqual(groupErrors(samples, ["a", "b"], ["c", "d"]), []);
  assert.ok(groupErrors(samples, ["a"], ["c", "d"]).includes("each group needs at least 2 samples"));
  assert.ok(groupErrors(samples, ["a", "zz"], ["c", "d"]).some((e) => e.startsWith("unknown sample")));
  assert.ok(groupErrors(samples, ["a", "b"], ["b", "c"]).some((e) => e.startsWith("sample in both")));
});

test("parseSampleList splits commas and whitespace", () => {
  assert.deepEqual(parseSampleList("a, b  c\n"), ["a", "b", "c"]);
  assert.deepEqual(parseSampleList(""), []);
});

test("rnaSignificant threshold", () => {
  assert.equal(rnaSignificant({ padj: 0.01, log2fc: 2 }), true);
  assert.equal(rnaSignificant({ padj: 0.01, log2fc: 0.5 }), false);
  assert.equal(rnaSignificant({ padj: 0.2, log2fc: 2 }), false);
  assert.equal(rnaSignificant({ padj: null, log2fc: 2 }), false);
});

// ------------------------------------------------------------------ misc
test("tabValid accepts only the four tabs", () => {
  for (const t of ["variants", "pgx", "rna", "seq"]) assert.equal(tabValid(t), true);
  assert.equal(tabValid("admin"), false);
});

test("clamp and totalPages math", () => {
  assert.equal(clamp(5, 0, 3), 3);
  assert.equal(clamp(-2, 0, 3), 0);
  assert.equal(totalPages(1000, 200), 5);
  assert.equal(totalPages(1001, 200), 6);
  assert.equal(totalPages(0, 200), 0);
});

test("variantTitle includes gene when present", () => {
  assert.equal(variantTitle({ chrom: "12", pos: 25245347, ref: "C", alt: "T", gene: "KRAS" }),
    "KRAS 12:25245347 C>T");
  assert.equal(variantTitle({ chrom: "1", pos: 2, ref: "A", alt: "G" }), "1:2 A>G");
  assert.equal(variantTitle(null), "");
});

test("summarizeFiles counts ready/failed/variants", () => {
  const s = summarizeFiles([
    { status: "ready", meta: { variants: 5 } },
    { status: "ready", meta: { variants: 2 } },
    { status: "failed", meta: {} },
    { status: "parsing" },
  ]);
  assert.deepEqual(s, { total: 4, ready: 2, failed: 1, variants: 7 });
  assert.deepEqual(summarizeFiles(null), { total: 0, ready: 0, failed: 0, variants: 0 });
});

test("orfLabel renders strand frame coords and length", () => {
  assert.equal(orfLabel({ strand: "+", frame: 1, nt_coords: "3-11", length_aa: 2, has_stop: true }), "+1 3-11 2aa");
  assert.equal(orfLabel({ strand: "-", frame: 2, nt_coords: "1-9", length_aa: 2, has_stop: false }), "-2 1-9 2aa (no stop)");
  assert.equal(orfLabel(null), "");
});
