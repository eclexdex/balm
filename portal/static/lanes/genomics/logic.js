// Pure, DOM-free helpers for the genomics page (imported by page.js and node --test).
// No imports: this module must load in node without the browser kit.

export const TABS = ["variants", "pgx", "rna", "seq"];

export function clamp(n, lo, hi) {
  return Math.min(hi, Math.max(lo, n));
}

export function tabValid(id) {
  return TABS.includes(id);
}

// Virtualization window: which slice of a row list is visible.
export function windowFor(scrollTop, viewportH, rowH, total, overscan = 6) {
  if (!Number.isFinite(scrollTop) || scrollTop < 0) scrollTop = 0;
  if (!Number.isFinite(viewportH) || viewportH <= 0) viewportH = 1;
  if (!Number.isFinite(rowH) || rowH <= 0) rowH = 1;
  if (!Number.isFinite(total) || total <= 0) {
    return { start: 0, end: 0, padTop: 0, padBottom: 0 };
  }
  const first = Math.floor(scrollTop / rowH);
  const visible = Math.ceil(viewportH / rowH);
  // Pin to the tail when scrolled past the end: clamping `first` independently
  // could otherwise yield start == end == total (an empty window — blank rows
  // while data exists, e.g. a restored scrollTop after the list shrank).
  const firstPinned = Math.min(first, Math.max(0, total - visible));
  const start = clamp(firstPinned - overscan, 0, total);
  const end = clamp(firstPinned + visible + overscan, 0, total);
  return {
    start,
    end,
    padTop: start * rowH,
    padBottom: (total - end) * rowH,
  };
}

export function totalPages(total, pageSize) {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(pageSize) || pageSize <= 0) {
    return 0;
  }
  return Math.ceil(total / pageSize);
}

// Paged cache for the variants table: fetch pages of 200 on demand, expose
// the visible window; missing ranges report holes so the page can fetch them.
export class PageCache {
  constructor(fetchPage, pageSize = 200) {
    this.fetchPage = fetchPage; // async (pageIndex) => {rows, total}
    this.pageSize = pageSize;
    this.total = 0;
    this.pages = new Map(); // pageIndex -> rows[]
    this.pending = new Set();
  }

  has(pageIndex) {
    return this.pages.has(pageIndex);
  }

  put(pageIndex, rows, total) {
    this.pages.set(pageIndex, Array.isArray(rows) ? rows : []);
    if (Number.isFinite(total)) this.total = total;
  }

  rowsFor(start, end) {
    const out = [];
    const holes = [];
    const firstPage = Math.floor(start / this.pageSize);
    const lastPage = Math.floor(Math.max(end - 1, 0) / this.pageSize);
    for (let p = firstPage; p <= lastPage; p++) {
      if (!this.pages.has(p)) {
        holes.push(p);
        continue;
      }
      out.push(...this.pages.get(p));
    }
    return { rows: out, holes };
  }

  ensure(start, end) {
    // return page indices missing in [start, end) that are not already loading
    const firstPage = Math.floor(start / this.pageSize);
    const lastPage = Math.floor(Math.max(end - 1, 0) / this.pageSize);
    const need = [];
    for (let p = firstPage; p <= lastPage; p++) {
      const maxStart = p * this.pageSize;
      if (maxStart >= this.total && this.total > 0) break;
      if (!this.pages.has(p) && !this.pending.has(p)) need.push(p);
    }
    for (const p of need) this.pending.add(p);
    return need;
  }

  settle(pageIndex) {
    this.pending.delete(pageIndex);
  }

  reset() {
    this.pages.clear();
    this.pending.clear();
    this.total = 0;
  }
}

export function significanceTone(sig) {
  if (!sig) return "hold";
  const s = String(sig).toLowerCase();
  if (s.startsWith("pathogenic")) return "fail";
  if (s.startsWith("likely pathogenic")) return "fail";
  if (s.startsWith("uncertain")) return "hold";
  if (s.includes("drug response")) return "run";
  if (s.startsWith("benign") || s.startsWith("likely benign")) return "pass";
  return "hold";
}

export function zygosityTone(z) {
  if (z === "hom_alt" || z === "hom") return "fail";
  if (z === "het") return "run";
  if (z === "no_call") return "hold";
  return "pass"; // hom_ref / unknown / hemizygous-ish
}

export function pgxTone(phenotype) {
  const p = String(phenotype || "").toLowerCase();
  if (p.includes("poor")) return "fail";
  if (p.includes("intermediate") || p.includes("increased sensitivity")) return "hold";
  if (p.startsWith("normal")) return "pass";
  if (p.includes("rapid")) return "run";
  return "hold";
}

export function fmtVaf(v) {
  if (v === null || v === undefined || v === "") return "—";
  const x = Number(v);
  if (!Number.isFinite(x)) return "—";
  return (x * 100).toFixed(1) + "%";
}

export function fmtP(p) {
  const x = Number(p);
  if (!Number.isFinite(x)) return "—";
  if (x === 0) return "0";
  if (x < 0.001) return "<0.001";
  if (x < 0.1) return x.toFixed(3);
  return x.toFixed(2);
}

export function fmtFc(v) {
  const x = Number(v);
  if (!Number.isFinite(x)) return "—";
  return (x >= 0 ? "+" : "") + x.toFixed(2);
}

export function variantTitle(v) {
  if (!v) return "";
  const locus = `${v.chrom}:${v.pos} ${v.ref}>${v.alt}`;
  return v.gene ? `${v.gene} ${locus}` : locus;
}

// A cell that a spreadsheet would run as a formula when the file is opened
// (it starts with = + - @, a tab or a carriage return) gets a leading
// apostrophe, so it is shown as the text it is: gene names come from the
// uploaded file. A plain number keeps its sign, and so does a cell made only
// of plus and minus signs (same rule as the Labs export and the server's).
const CSV_FORMULA_START = /^[=+\-@\t\r]/;
const CSV_PLAIN_NUMBER = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const CSV_ONLY_SIGNS = /^[+-]+$/;

export function csvEscape(s) {
  let v = s === null || s === undefined ? "" : String(s);
  if (CSV_FORMULA_START.test(v) && !CSV_PLAIN_NUMBER.test(v) && !CSV_ONLY_SIGNS.test(v)) v = "'" + v;
  if (/[",\n\r]/.test(v)) return '"' + v.replace(/"/g, '""') + '"';
  return v;
}

// filters object (from the form) -> URL query string; skips empties
export function buildFilterQuery(filters, offset, limit) {
  const params = new URLSearchParams();
  for (const key of ["file_id", "gene", "significance", "zygosity", "impact", "min_vaf"]) {
    const v = filters ? filters[key] : "";
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(key, String(v).trim());
    }
  }
  if (Number.isFinite(offset)) params.set("offset", String(Math.max(0, Math.floor(offset))));
  if (Number.isFinite(limit)) params.set("limit", String(clamp(Math.floor(limit), 1, 500)));
  return params.toString();
}

// RNA compare validation: sample lists vs dataset samples
export function groupErrors(samples, a, b) {
  const known = new Set(samples || []);
  const ga = (a || []).map((s) => String(s).trim()).filter(Boolean);
  const gb = (b || []).map((s) => String(s).trim()).filter(Boolean);
  const errs = [];
  if (ga.length < 2 || gb.length < 2) errs.push("each group needs at least 2 samples");
  for (const s of [...ga, ...gb]) {
    if (!known.has(s)) errs.push(`unknown sample: ${s}`);
  }
  const shared = ga.filter((s) => gb.includes(s));
  if (shared.length) errs.push(`sample in both groups: ${shared.join(", ")}`);
  return errs;
}

export function rnaSignificant(row, { padjMax = 0.05, fcMin = 1 } = {}) {
  // null is NOT 0: a missing padj must never count as maximally significant
  // (Number(null) === 0). Same rule as the server: padj < padjMax && |fc| >= fcMin.
  if (row.padj === null || row.padj === undefined ||
      row.log2fc === null || row.log2fc === undefined) return false;
  const padj = Number(row.padj);
  const fc = Math.abs(Number(row.log2fc));
  return Number.isFinite(padj) && Number.isFinite(fc) && padj < padjMax && fc >= fcMin;
}

export function parseSampleList(text) {
  return String(text || "")
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function orfLabel(orf) {
  if (!orf) return "";
  const stop = orf.has_stop ? "" : " (no stop)";
  return `${orf.strand}${orf.frame} ${orf.nt_coords} ${orf.length_aa}aa${stop}`;
}

export function gcPercent(x) {
  const v = Number(x);
  if (!Number.isFinite(v)) return "—";
  return (v * 100).toFixed(1) + "%";
}

export function summarizeFiles(files) {
  const list = Array.isArray(files) ? files : [];
  const ready = list.filter((f) => f.status === "ready").length;
  const failed = list.filter((f) => f.status === "failed").length;
  const variants = list.reduce(
    (acc, f) => acc + (f.meta && Number.isFinite(f.meta.variants) ? f.meta.variants : 0),
    0,
  );
  return { total: list.length, ready, failed, variants };
}
