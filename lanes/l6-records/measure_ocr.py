# S2-L6b: measure field accuracy on SCANS vs ground truth.
# Two joins are scored: (1) as-is Docling table rows (TableFormer row bands),
# (2) a deterministic tilt-corrected row-rejoin that fixes rotation-induced row drift.
# Per-field confidence = raw RapidOCR line-score mean over the cell bbox (Docling's
# ProvenanceItem carries no score) + deterministic sanity patterns; needs_confirm rule:
#   confidence < THRESH  OR  sanity pattern fails  OR  expected cell absent.
import os, json, re, difflib
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__))
import sys; sys.path.insert(0, HERE)
from tables_util import load_doc, norm, norm_key

GT = json.load(open(os.path.join(HERE, "ground_truth.json")))
LINES = json.load(open(os.path.join(HERE, "scans", "ocr_lines.json")))
CLEAN = json.load(open(os.path.join(HERE, "accuracy_result.json")))
SCANS = json.load(open(os.path.join(HERE, "scans", "scans_meta.json")))["scans"]
THRESH = float(os.environ.get("CONF_THRESH", "0.90"))
SCAN_TO_GT = {"scan1_doc1_cbc": "doc1_lab_cbc_cea.pdf",
              "scan2_doc4_cmp": "doc4_lab_cmp.pdf",
              "scan3_doc2_path": "doc2_pathology.pdf"}

VALUE_RE = re.compile(r"^\d{1,4}([.,]\d+)?$")
REF_RE   = re.compile(r"^\d{1,4}([.,]\d+)?\s*[-–—]\s*\d{1,4}([.,]\d+)?$")
FLAG_RE  = re.compile(r"^[HL]$", re.I)
UNIT_VOCAB = {norm(u) for u in ["g/dL", "%", "10*3/uL", "x10*3/uL", "mmol/L", "mg/dL",
                               "U/L", "ng/mL", "mEq/L", "IU/L", "10^3/uL", "K/uL"]}

def cell_eq(a, b):
    return norm(a).replace(" ", "") == norm(b).replace(" ", "")

def sanity(field, text):
    t = (text or "").strip()
    if field == "value": return bool(VALUE_RE.match(t))
    if field == "unit":  return norm(t) in UNIT_VOCAB or norm(t).replace("×", "x") in UNIT_VOCAB
    if field == "ref":   return bool(REF_RE.match(t))
    if field == "flag":  return t == "" or bool(FLAG_RE.match(t))
    return False

def eval_field(scan, gt_row, f, cell, tot):
    """Returns per-field detail + updates totals. gt_row only used for ok-scoring."""
    expect_blank = (f == "flag" and gt_row["flag"] == "")
    got = (cell.text or "") if cell is not None else ""
    if cell is None:
        ok = expect_blank                      # blank flag may simply be absent
        sane = expect_blank
        conf = 1.0 if ok else 0.0
    else:
        ok = (str(got).strip() in ("", "None")) if expect_blank else cell_eq(got, gt_row[f])
        sane = sanity(f, got)
        bb = cell.bbox
        conf = None
        if bb is not None:
            sc = SCAN_PX_PER_PT[scan]
            conf = line_conf(scan, [bb.l * sc, bb.t * sc, bb.r * sc, bb.b * sc])
        conf = 0.0 if conf is None else round(conf, 3)
        if not sane: conf = min(conf, 0.40)
    needs = (conf < THRESH) or (not sane) or (cell is None and not expect_blank)
    tot["n"] += 1; tot["ok"] += bool(ok)
    return {"got": got, "ok": bool(ok), "sane": bool(sane),
            "confidence": conf, "needs_confirm": bool(needs)}

def line_conf(scan, bbox_px, pad=6):
    l, t, r, b = (v + p for v, p in zip(bbox_px, (-pad, -pad, pad, pad)))
    scores, lens = [], []
    for ln in LINES[scan]:
        xs = [p[0] for p in ln["box"]]; ys = [p[1] for p in ln["box"]]
        cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
        if l <= cx <= r and t <= cy <= b:
            scores.append(ln["score"]); lens.append(max(len(ln["text"]), 1))
    if not scores: return None
    return sum(s * w for s, w in zip(scores, lens)) / sum(lens)

def header_fit(cells):
    """Fit page tilt a (dy/dx) from the header row; return (a, col_of_header_vocab)."""
    byrow = defaultdict(list)
    for c in cells: byrow[c.start_row_offset_idx].append(c)
    HVOC = ("test", "result", "unit", "referencerange", "flag", "name")
    header = max(byrow.values(), key=lambda rc: sum(1 for c in rc if norm_key(c.text) in HVOC))
    pts = [((c.bbox.l + c.bbox.r) / 2, (c.bbox.t + c.bbox.b) / 2) for c in header if c.bbox]
    a = 0.0
    if len(pts) >= 2:
        xs, ys = zip(*pts); n = len(pts); mx, my = sum(xs) / n, sum(ys) / n
        a = sum((x - mx) * (y - my) for x, y in pts) / max(sum((x - mx) ** 2 for x in xs), 1e-9)
    col_of = {norm_key(c.text): c.start_col_offset_idx for c in header}
    hrow_idx = max(byrow.items(), key=lambda kv: sum(1 for c in kv[1] if c in header))[0]
    return a, col_of, header, hrow_idx

def corrected_join(cells):
    """Tilt-corrected deterministic row-rejoin (see header)."""
    a, col_of, header, hrow = header_fit(cells)
    name_col = next((col_of[k] for k in ("test", "name", "analyte") if k in col_of), 0)
    fields = {"value": col_of.get("result", 1), "unit": col_of.get("unit", 2),
              "ref": col_of.get("referencerange", 3), "flag": col_of.get("flag", 4)}
    def yc(c): return (c.bbox.t + c.bbox.b) / 2 - a * ((c.bbox.l + c.bbox.r) / 2)
    name_cells = sorted((c for c in cells if c.start_col_offset_idx == name_col and c.bbox
                         and c.start_row_offset_idx != hrow and norm_key(c.text)),
                        key=yc)
    ys = [yc(c) for c in name_cells]
    spac = sorted(b - aa for aa, b in zip(ys, ys[1:]))
    tol = 0.6 * (spac[len(spac) // 2] if spac else 20.0)
    out = {}
    for nm, y0 in zip(name_cells, ys):
        row = {}
        for f, ci in fields.items():
            cands = [c for c in cells if c.start_col_offset_idx == ci and c.bbox and c.text]
            near = min(cands, key=lambda c: abs(yc(c) - y0), default=None)
            if near is not None and abs(yc(near) - y0) <= tol:
                row[f] = near
        out[norm_key(nm.text)] = row
    return out, round(a, 4)

def asis_join(cells):
    grid = {}
    for c in cells: grid[(c.start_row_offset_idx, c.start_col_offset_idx)] = c
    _, col_of, header, hrow = header_fit(cells)
    name_col = next((col_of[k] for k in ("test", "name", "analyte") if k in col_of), 0)
    fields = {"value": col_of.get("result", 1), "unit": col_of.get("unit", 2),
              "ref": col_of.get("referencerange", 3), "flag": col_of.get("flag", 4)}
    names = {}
    for (r, ci), c in grid.items():
        if ci == name_col and r != hrow and norm_key(c.text):
            names[norm_key(c.text)] = r
    out = {}
    for nk, r in names.items():
        out[nk] = {f: grid.get((r, ci)) for f, ci in fields.items()}
    return out

SCAN_PX_PER_PT = {}
def page_scale(doc, scan):
    pg = list(doc.pages.values())[0] if isinstance(doc.pages, dict) else doc.pages[0]
    pw = pg.size.width if hasattr(pg.size, "width") else pg.size.w
    return SCANS[scan]["final_size_px"][0] / pw

def find(out, name):
    nk = norm_key(name)
    if nk in out: return nk
    best = max(((difflib.SequenceMatcher(None, k, nk).ratio(), k) for k in out), default=(0, None))
    return best[1] if best[0] >= 0.75 else None

report = {"threshold": THRESH, "scans": {}}
tot_asis = {"ok": 0, "n": 0}; tot_fix = {"ok": 0, "n": 0}
for scan, gt_file in SCAN_TO_GT.items():
    doc = load_doc(os.path.join(HERE, "scans", scan + ".docling.json"))
    SCAN_PX_PER_PT[scan] = page_scale(doc, scan)
    meta = GT["docs"][gt_file]
    ent = {"gt_doc": gt_file, "fields": {}}
    if meta["type"] == "table":
        best = max((list(t.data.table_cells) for t in doc.tables), key=len)
        a_asis = asis_join(best); fixed, tilt = corrected_join(best)
        ent["tilt_slope_fit"] = tilt
        for tr in meta["table_rows"]:
            nk_f = find(fixed, tr["name"])
            nk_a = find(a_asis, tr["name"])
            row_detail = {"row_match": ("exact" if norm_key(tr["name"]) == nk_f else f"fuzzy->{nk_f}")
                          if nk_f else None}
            for f in ("value", "unit", "ref", "flag"):
                row_detail[f + "_asis"] = eval_field(scan, tr, f, (a_asis.get(nk_a) or {}).get(f) if nk_a else None, tot_asis)
                row_detail[f] = eval_field(scan, tr, f, fixed[nk_f].get(f) if nk_f else None, tot_fix)
            if nk_f is None: ent["rows_missing"] = ent.get("rows_missing", []) + [tr["name"]]
            ent["fields"][tr["name"]] = row_detail
    else:
        md = open(os.path.join(HERE, "scans", scan + ".md")).read()
        mdn = norm(md)
        idxs = [mdn.find(norm(h)) for h in meta["headings"]]
        found = all(i >= 0 for i in idxs)
        scores = [ln["score"] for ln in LINES[scan]]
        ent["narrative"] = {"all_found": found,
                            "correct_order": found and idxs == sorted(idxs) and len(set(idxs)) == len(idxs),
                            "headings_found": [h for h, i in zip(meta["headings"], idxs) if i >= 0],
                            "mean_line_ocr_conf": round(sum(scores) / max(len(scores), 1), 3)}
    report["scans"][scan] = ent

report["summary"] = {"as_is_fields_ok": tot_asis["ok"], "corrected_fields_ok": tot_fix["n"] and tot_fix["ok"],
                     "fields_total": tot_fix["n"],
                     "as_is_accuracy_pct": round(100.0 * tot_asis["ok"] / tot_asis["n"], 1),
                     "corrected_accuracy_pct": round(100.0 * tot_fix["ok"] / tot_fix["n"], 1),
                     "clean_accuracy_pct": CLEAN["summary"]["accuracy_pct"]}
def rule_metrics(get_fields):
    """Effect of the needs_confirm rule; row-propagated (any field nc -> whole row to human)."""
    stats = {"wrong": 0, "wrong_nc": 0, "right": 0, "right_nc": 0}
    for ent in report["scans"].values():
        for rd in ent.get("fields", {}).values():
            row_nc = any(get_fields(rd, f)["needs_confirm"] for f in FIELDS)
            for f in FIELDS:
                d = get_fields(rd, f)
                if d["ok"]: stats["right"] += 1; stats["right_nc"] += row_nc
                else: stats["wrong"] += 1; stats["wrong_nc"] += row_nc
    return {"fields_total": stats["wrong"] + stats["right"],
            "fields_sent_to_confirm": stats["wrong_nc"] + stats["right_nc"],
            "wrong_fields": stats["wrong"], "wrong_sent": stats["wrong_nc"],
            "error_capture_rate": round(stats["wrong_nc"] / max(stats["wrong"], 1), 3),
            "false_confirm_overhead": round(stats["right_nc"] / max(stats["right"], 1), 3)}
FIELDS = ("value", "unit", "ref", "flag")
report["rule_effect"] = {
    "rule": "needs_confirm if confidence < threshold OR sanity pattern fails OR expected cell absent; propagated to whole row",
    "threshold": THRESH,
    "on_as_is_rows": rule_metrics(lambda rd, f: rd[f + "_asis"]),
    "on_corrected_rows": rule_metrics(lambda rd, f: rd[f]),
    "field_level_on_corrected": {
        "flagged": sum(1 for ent in report["scans"].values() for rd in ent.get("fields", {}).values()
                       for f in FIELDS if rd[f]["needs_confirm"]),
        "min_conf_flagged": min((rd[f]["confidence"] for ent in report["scans"].values()
                                 for rd in ent.get("fields", {}).values() for f in FIELDS
                                 if rd[f]["needs_confirm"]), default=None)}}

with open(os.path.join(HERE, "scans", "scan_accuracy_result.json"), "w") as f:
    json.dump(report, f, indent=1)
print(f"AS-IS rows    : {tot_asis['ok']}/{tot_asis['n']} = {report['summary']['as_is_accuracy_pct']}%")
print(f"CORRECTED rows: {tot_fix['ok']}/{tot_fix['n']} = {report['summary']['corrected_accuracy_pct']}%  (clean: {report['summary']['clean_accuracy_pct']}%)")
print("RULE EFFECT:", json.dumps(report["rule_effect"]))
for scan, ent in report["scans"].items():
    if "narrative" in ent: print(scan, "narrative:", ent["narrative"]); continue
    print(scan, "tilt:", ent.get("tilt_slope_fit"), "rows_missing:", ent.get("rows_missing", []))
    for n, rd in ent["fields"].items():
        for f in ("value", "unit", "ref", "flag"):
            if not rd[f]["ok"] or rd[f]["needs_confirm"]:
                print(f"   {n[:34]:34} {f:5} ok={rd[f]['ok']} conf={rd[f]['confidence']:<5} nc={rd[f]['needs_confirm']} got={rd[f]['got']!r}")
