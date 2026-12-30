# Measures Docling extraction fidelity vs ground_truth.json; writes accuracy_result.json.
import os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tables_util import load_doc, table_grids, norm

gt = json.load(open(os.path.join(HERE, "ground_truth.json")))
timings = json.load(open(os.path.join(HERE, "timings.json"))) if os.path.exists(os.path.join(HERE, "timings.json")) else {}

def cell_eq(a, b):
    return norm(a).replace(" ", "") == norm(b).replace(" ", "")

report = {"table_fields": {}, "narrative_order": {}}
tot = {"ok": 0, "n": 0}
for fname, meta in gt["docs"].items():
    base = fname.replace(".pdf", "")
    doc = load_doc(os.path.join(HERE, base + ".docling.json"))
    if meta["type"] == "table":
        grids = table_grids(doc)
        grid = max(grids, key=lambda g: len(g)) if grids else []
        lookup = {}
        for row in grid:
            if row: lookup[str(row[0]).strip()] = row
        for tr in meta["table_rows"]:
            key = next((k for k in lookup if norm(k) == norm(tr["name"])), None)
            row = lookup.get(key) if key else None
            fields = {}
            for f, ci in [("value", 1), ("unit", 2), ("ref", 3), ("flag", 4)]:
                got = row[ci] if row and len(row) > ci and row[ci] is not None else ""
                if f == "flag" and tr["flag"] == "":  # blank flag: absent cell or empty string both OK
                    ok = str(got).strip() in ("", "None")
                else:
                    ok = cell_eq(got, tr[f])
                fields[f] = ok
                tot["n"] += 1; tot["ok"] += ok
            report["table_fields"][tr["name"]] = {"found_row": key is not None, **fields}
    else:  # narrative: check headings appear in order in the markdown
        md = open(os.path.join(HERE, base + ".md")).read()
        md_norm = norm(md)
        idxs = [md_norm.find(norm(h)) for h in meta["headings"]]
        found = all(i >= 0 for i in idxs)
        in_order = found and idxs == sorted(idxs) and len(set(idxs)) == len(idxs)
        report["narrative_order"][base] = {"all_found": found, "correct_order": in_order, "indices": idxs}

n_fields = tot["n"]
report["summary"] = {"fields_ok": tot["ok"], "fields_total": n_fields,
                     "accuracy_pct": round(100.0 * tot["ok"] / n_fields, 1), "timings": timings}
with open(os.path.join(HERE, "accuracy_result.json"), "w") as f:
    json.dump(report, f, indent=1)

print(f"TABLE FIELD ACCURACY: {tot['ok']}/{n_fields} = {report['summary']['accuracy_pct']}%")
for name, r in report["table_fields"].items():
    if not all([r["found_row"], r["value"], r["unit"], r["ref"], r["flag"]]):
        print("  MISS:", name, r)
for base, r in report["narrative_order"].items():
    print(f"READING ORDER {base}: found={r['all_found']} order_ok={r['correct_order']}")
