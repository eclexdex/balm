"""tests.lanes.labs.corpus — the synthetic lab report corpus + SEALED gold key.

Six PDF layouts (A portal/Quest-like, B LabCorp-like 2-page CBC, C EHR
printout with urinalysis, D portal trend, E reference-lab SI, F corrected)
plus one CSV export and one PNG photo-style fixture. Every patient, value and
date is invented (CONTRACT §1). PDFs are rendered with reportlab (TEST-only
dep) so pdfium sees a real text layer.

SEAL PROTOCOL (acceptance gate "key written BEFORE extraction runs"):
  - the gold key is derived from the SAME data structures that render the PDFs
    (by construction), written to corpus_key.json;
  - corpus_key.sha256 records sha256(corpus_key.json) at generation time and
    is echoed into the receipt;
  - this module never imports the labs engine; the extractor never imports it
    at runtime. The accuracy test refuses to run if the seal does not match.
Run:  .venv/bin/python -m tests.lanes.labs.corpus   (regenerates + reseals)
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS_DIR = HERE / "corpus"
KEY_PATH = HERE / "corpus_key.json"
SEAL_PATH = HERE / "corpus_key.sha256"

# conversion factors mirrored by hand in the unit tests (hand-checked numbers)
F_GLUCOSE = 18.016      # mmol/L -> mg/dL
F_CHOL = 38.67          # mmol/L -> mg/dL
F_CREAT = 1 / 88.4      # umol/L -> mg/dL
F_HGB = 1.6114          # mmol/L -> g/dL


def _r(name, group, value, unit, low=None, high=None, flag=None, collected=None,
       panel=None, cmp=None, range_text=None, **extra):
    d = {"name": name, "group": group, "value": str(value), "unit": unit,
         "low": low, "high": high, "flag": flag, "collected": collected,
         "panel": panel, "cmp": cmp, "range_text": range_text}
    d.update(extra)
    return d


# ------------------------------------------------------------------ layouts
def layout_a():
    """Portal/Quest-like: VALUE FLAG RANGE-with-unit columns, one comparator,
    one cancelled row (never a fact)."""
    rows = [
        _r("Glucose", "glu_serum", "102", "mg/dL", 70, 99, "H"),
        _r("Sodium", "na", "140", "mmol/L", 135, 145),
        _r("Potassium", "k", "4.2", "mmol/L", 3.5, 5.1),
        _r("Creatinine", "creat_serum", "0.92", "mg/dL", 0.57, 1.00),
        _r("Calcium", "ca", "9.4", "mg/dL", 8.6, 10.3),
        _r("LDL Cholesterol", "ldl", "<40", "mg/dL", 0, 99, cmp="<"),
    ]
    text = [
        "SYNTHETIC REFERENCE LABORATORY",
        "PATIENT: SYNTHIA A. PATIENT        DOB: 04/04/1986",
        "Collected: 03/14/2026",
        "METABOLIC PANEL",
    ]
    for r in rows:
        rng = f"{r['low']}-{r['high']} {r['unit']}"
        flag = r["flag"] or ""
        text.append(f"{r['name']:<24}{r['value']:>8} {flag:<3}{rng:>18}")
    text += ["Canceled: Bilirubin, Total (test not performed)",
             "H = High   L = Low",
             "Performed at: Synthetic Reference Lab (SYN)"]
    return rows, text, {"collected": "2026-03-14", "panel": "Metabolic Panel"}


def layout_b():
    """LabCorp-like 2-page CBC with differential, footnote markers, Not Estab."""
    page1_rows = [
        _r("WBC", "wbc", "6.1", "10*3/uL", 4.5, 11.0),
        _r("RBC", "rbc", "4.88", "10*6/uL", 4.10, 5.10),
        _r("Hemoglobin", "hgb", "14.2", "g/dL", 12.0, 15.5),
        _r("Hematocrit", "hct", "42.1", "%", 36.0, 46.0),
        _r("MCV", "mcv", "86", "fL", 80, 100),
        _r("MCH", "mch", "29.1", "pg", 27, 33),
        _r("MCHC", "mchc", "33.9", "g/dL", 32, 36),
        _r("RDW", "rdw_cv", "12.4", "%", 11.5, 14.5, footnote="1"),
        _r("Platelets", "plt", "247", "10*3/uL", 150, 400),
    ]
    page2_rows = [
        _r("Neutrophils", "neut_pct", "45", "%", 40, 75),
        _r("Lymphocytes", "lymph_pct", "41", "%", 20, 45),
        _r("Monocytes", "mono_pct", "8", "%", 2, 10),
        _r("Eosinophils", "eos_pct", "4", "%", 1, 6),
        _r("Basophils", "baso_pct", "2", "%", 0, 2),
        _r("RDW-SD", "rdw_sd", "41.0", "fL", None, None, range_text="Not Estab."),
    ]
    t1 = ["SYNTHETIC DIAGNOSTICS  Page 1 of 2",
          "CBC WITH DIFFERENTIAL",
          "PATIENT: SYNTHIA A. PATIENT   MRN: SYN-000042",
          "Collected: 03/14/2026"]
    for r in page1_rows:
        rng = "Not Estab." if r["range_text"] else f"{r['low']}-{r['high']}"
        label = r["name"] + (f" {r['footnote']}" if r.get("footnote") else "")
        t1.append(f"{label:<22}{r['value']:>8}  {r['unit']:<10}{rng:>10}")
    t2 = ["SYNTHETIC DIAGNOSTICS  Page 2 of 2", "DIFFERENTIAL"]
    for r in page2_rows:
        rng = "Not Estab." if r["range_text"] else f"{r['low']}-{r['high']}"
        t2.append(f"{r['name']:<22}{r['value']:>8}  {r['unit']:<10}{rng:>10}")
    t2 += ["1 Not Estab. = reference interval not established",
           "Collected by: Synthetic Phlebotomy"]
    rows = page1_rows + page2_rows
    return rows, [t1, t2], {"collected": "2026-03-14", "panel": "CBC"}


def layout_c():
    """EHR printout: unit in name, single-space columns, urine qualitative,
    footer collection time."""
    rows = [
        _r("Glucose (mg/dL)", "glu_serum", "98", "mg/dL", 70, 99),
        _r("Sodium (mmol/L)", "na", "139", "mmol/L", 135, 145),
        _r("Creatinine (mg/dL)", "creat_serum", "0.92", "mg/dL", 0.57, 1.00),
        _r("Color", "ua_color", "YELLOW", None, None, None, range_text="YELLOW"),
        _r("Clarity", "ua_clarity", "Clear", None, None, None, range_text="Clear"),
        _r("Glucose, Urine", "ua_glu", "Negative", None, None, None,
           range_text="Negative"),
        _r("Specific Gravity", "ua_sg", "1.015", None, 1.005, 1.030),
        _r("pH", "ua_ph", "6.0", None, 5.0, 8.0),
        _r("Protein, Urine", "ua_prot", "Negative", None, None, None,
           range_text="Negative"),
        _r("WBC (/hpf)", "ua_wbc", "2", "/hpf", 0, 5),
    ]
    text = [
        "SYNTHETIC HEALTH SYSTEM - EHR LAB PRINTOUT",
        "Comprehensive Panel 03/14/2026",
    ]
    for r in rows[:3]:
        text.append(f"{r['name']} {r['value']} {r['low']}-{r['high']}")
    text.append("URINALYSIS")            # section header BEFORE its rows
    for r in rows[3:]:
        if r["unit"]:
            text.append(f"{r['name']} {r['value']} {r['low']}-{r['high']}")
        elif r["low"] is not None:
            text.append(f"{r['name']} {r['value']} {r['low']}-{r['high']}")
        elif r["range_text"]:
            text.append(f"{r['name']} {r['value']} {r['range_text']}")
        else:
            text.append(f"{r['name']} {r['value']}")
    text += ["URINALYSIS completed", "Collected 03/14/2026 07:30"]
    return rows, text, {"collected": "2026-03-14", "panel": "Urinalysis"}


def layout_d():
    """Portal trend: three date columns, per-row unit, no per-cell ranges."""
    dates = ["2026-03-14", "2026-06-15", "2026-09-28"]
    hdr_dates = ["03/14/26", "06/15/26", "09/28/26"]
    series = [
        # trend cells carry no printed range: the 03/14 glucose lands H via the
        # local table range (deterministic, encoded in the sealed key)
        ("Glucose", "glu_serum", ["102", "95", "88"], "mg/dL", ["H", None, None]),
        ("Sodium", "na", ["140", "138", "141"], "mmol/L", [None, None, None]),
        ("Creatinine", "creat_serum", ["1.42", "1.30", "1.15"], "mg/dL",
         [None, None, None]),
        ("Hemoglobin", "hgb", ["14.2", "13.8", "14.0"], "g/dL", [None, None, None]),
    ]
    rows = []
    for (name, group, vals, unit, flags), in [(s,) for s in series]:
        for d, v, fl in zip(dates, vals, flags):
            rows.append(_r(name, group, v, unit, collected=d, flag=fl))
    text = ["PATIENT HEALTH PORTAL - LAB TRENDS", "Test      " + "  ".join(hdr_dates) + "  Units"]
    for name, _g, vals, unit, _f in series:
        text.append(f"{name:<10}" + " ".join(f"{v:>7}" for v in vals) + f"  {unit}")
    return rows, text, {"collected": None, "panel": "Trends"}


def layout_e():
    """Reference-lab SI: molar units exercising canonical conversion."""
    rows = [
        _r("Glucose", "glu_serum", "5.6", "mmol/L", 3.9, 5.5, "H",
           canonical=5.6 * F_GLUCOSE),
        _r("Cholesterol, Total", "chol", "4.8", "mmol/L", None, 5.2, canonical=4.8 * F_CHOL),
        _r("Creatinine", "creat_serum", "102", "umol/L", 62, 106,
           canonical=102 * F_CREAT),
        _r("Hemoglobin", "hgb", "8.8", "mmol/L", 8.4, 10.9, canonical=8.8 * F_HGB),
    ]
    text = ["INSTITUT DE REFERENCE SYNTHETIQUE (SI UNITS)",
            "Collected: 2026-03-14", "PANEL METABOLIQUE"]
    for r in rows:
        rng = f"{r['low']}-{r['high']}" if r["low"] is not None else f"<{r['high']}"
        text.append(f"{r['name']:<20}{r['value']:>8}  {r['unit']:<8}{rng:>10}")
    return rows, text, {"collected": "2026-03-14", "panel": "Metabolic Panel"}


def layout_f():
    """Corrected report: amended creatinine + previously reported glucose."""
    rows = [
        _r("Creatinine", "creat_serum", "1.42", "mg/dL", 0.57, 1.00, "H",
           note="previously reported 1.12; corrected"),
        _r("Glucose", "glu_serum", "101", "mg/dL", 70, 99, "H",
           note="corrected"),
    ]
    text = ["SYNTHETIC REFERENCE LABORATORY - CORRECTED REPORT (AMENDED)",
            "Collected: 2026-03-14", "METABOLIC PANEL"]
    for r in rows:
        rng = f"{r['low']}-{r['high']} {r['unit']}"
        text.append(f"{r['name']:<24}{r['value']:>8} {r['flag']:<3}{rng:>18}")
        if "previously reported" in (r.get("note") or ""):
            text.append("Previously reported: 1.12")
    text += ["Corrected result: 1.42", "H = High"]
    return rows, text, {"collected": "2026-03-14", "panel": "Metabolic Panel"}


# ------------------------------------------------------------------ render
def _render_pdf(path: Path, pages: list[list[str]]):
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=(612, 792))
    for page in pages:
        y = 740
        c.setFont("Courier", 10)
        for ln in page:
            c.drawString(54, y, ln)
            y -= 16
        c.showPage()
    c.save()


def _clean(rows):
    out = []
    for r in rows:
        d = dict(r)
        canon = d.pop("canonical", None)
        if canon is not None:
            d["canonical_value"] = round(canon, 6)
        out.append(d)
    return out


def build_key():
    key = {"generated_by": "tests.lanes.labs.corpus (by construction)",
           "files": {}}
    rows_a, _, meta_a = layout_a()
    rows_b, _, meta_b = layout_b()
    rows_c, _, meta_c = layout_c()
    rows_d, _, meta_d = layout_d()
    rows_e, _, meta_e = layout_e()
    rows_f, _, meta_f = layout_f()
    key["files"] = {
        "A-portal-cmp.pdf": {"meta": meta_a, "rows": _clean(rows_a)},
        "B-labcorp-cbc.pdf": {"meta": meta_b, "rows": _clean(rows_b)},
        "C-ehr-ua.pdf": {"meta": meta_c, "rows": _clean(rows_c)},
        "D-portal-trend.pdf": {"meta": meta_d, "rows": _clean(rows_d)},
        "E-si-molar.pdf": {"meta": meta_e, "rows": _clean(rows_e)},
        "F-corrected.pdf": {"meta": meta_f, "rows": _clean(rows_f)},
        "M-portal-export.csv": {"meta": {"collected": "2026-03-14",
                                         "panel": "Metabolic Panel"},
                                "rows": _clean(rows_a)},
        "P-photo-cbc.png": {"meta": {"collected": "2026-03-14", "panel": "CBC"},
                            "rows": _clean(rows_b[:9])},
    }
    return key


def generate():
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    key = build_key()
    for name, pages in [
        ("A-portal-cmp.pdf", [layout_a()[1]]),
        ("B-labcorp-cbc.pdf", layout_b()[1]),
        ("C-ehr-ua.pdf", [layout_c()[1]]),
        ("D-portal-trend.pdf", [layout_d()[1]]),
        ("E-si-molar.pdf", [layout_e()[1]]),
        ("F-corrected.pdf", [layout_f()[1]]),
    ]:
        _render_pdf(CORPUS_DIR / name, pages)
    # CSV export of layout A data
    import csv
    with open(CORPUS_DIR / "M-portal-export.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Test Name", "Result", "Units", "Reference Range", "Flag",
                    "Collection Date"])
        for r in key["files"]["M-portal-export.csv"]["rows"]:
            rng = f"{r['low']}-{r['high']}" if r["low"] is not None else ""
            w.writerow([r["name"], r["value"], r["unit"], rng, r["flag"] or "",
                        "2026-03-14"])
    # PNG "photo" of a CBC page (a rendered title image; the vision fake is
    # scripted with rows in the test, the image only proves the pipe)
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (600, 200), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 20), "SYNTHETIC CBC (photo) - WBC 6.1 - HGB 14.2", fill="black")
    img.save(CORPUS_DIR / "P-photo-cbc.png")
    # seal
    blob = json.dumps(key, indent=2, sort_keys=True).encode()
    KEY_PATH.write_bytes(blob)
    digest = hashlib.sha256(blob).hexdigest()
    SEAL_PATH.write_text(digest + "\n")
    print("corpus:", sorted(p.name for p in CORPUS_DIR.iterdir()))
    print("sealed:", digest)
    return digest


def verify_seal() -> str:
    """Return the sealed digest; raise if the key was touched after sealing."""
    digest = SEAL_PATH.read_text().strip()
    actual = hashlib.sha256(KEY_PATH.read_bytes()).hexdigest()
    if digest != actual:
        raise RuntimeError("corpus key seal mismatch: regenerate with -m tests.lanes.labs.corpus")
    return digest


if __name__ == "__main__":
    generate()
