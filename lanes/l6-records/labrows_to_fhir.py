# Deterministic lab-row -> FHIR Observation extractor + accuracy vs ground truth.
import os, json, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tables_util import load_doc, table_grids, norm_key
from loinc_map import LAB_MAP

gt = json.load(open(os.path.join(HERE, "ground_truth.json")))
NAME_TO_SPEC = {norm_key(k): (k, v) for k, v in LAB_MAP.items()}

def obs_for_row(cells):
    spec = NAME_TO_SPEC.get(norm_key(cells[0]))
    if not spec: return None
    name, (loinc, display, ucum, lo, hi) = spec
    try: val = float(str(cells[1]).strip())
    except ValueError: return None
    unit = str(cells[2]).strip() or ucum
    ob = {"resourceType": "Observation", "status": "final",
          "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                     "code": "laboratory", "display": "Laboratory"}]}],
          "code": {"coding": [{"system": "http://loinc.org", "code": loinc, "display": display}]},
          "valueQuantity": {"value": val, "unit": unit,
                            "system": "http://unitsofmeasure.org", "code": ucum},
          "referenceRange": [{"low": {"value": lo, "unit": ucum, "system": "http://unitsofmeasure.org"},
                              "high": {"value": hi, "unit": ucum, "system": "http://unitsofmeasure.org"}}],
          "method": {"text": "deterministic-rule-map-v1"},
          "text": {"status": "generated", "display": f"{name} = {val} {unit} (synthetic)"}}
    interp = {"H": "high", "L": "low"}.get(str(cells[4]).strip() if len(cells) > 4 else "")
    if interp:
        ob["interpretation"] = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-interpretation",
                                             "code": interp.upper(), "display": interp}]}]
    return ob

observations = []
for fname, meta in gt["docs"].items():
    if meta["type"] != "table": continue
    doc = load_doc(os.path.join(HERE, fname.replace(".pdf", "") + ".docling.json"))
    grids = table_grids(doc)
    grid = max(grids, key=lambda g: len(g)) if grids else []
    for row in grid[1:]:  # skip header
        if row and row[0]:
            ob = obs_for_row(list(row))
            if ob: observations.append(ob)

with open(os.path.join(HERE, "observations.json"), "w") as f:
    json.dump({"resourceType": "Bundle", "type": "collection",
               "entry": [{"resource": o} for o in observations]}, f, indent=1)

by_loinc_value = {}
for o in observations:
    by_loinc_value.setdefault((o["code"]["coding"][0]["code"], o["valueQuantity"]["value"]), []).append(o)

c = {"emitted": 0, "loinc_ok": 0, "value_ok": 0, "ucum_ok": 0, "refrange_ok": 0, "n": 0}
misses = []
for exp in gt["expected_observations"]:
    c["n"] += 1
    got = None
    for (code, val), lst in by_loinc_value.items():
        if code == exp["loinc"] and any(abs(v - exp["value"]) < 1e-9 for v in
                                        [o["valueQuantity"]["value"] for o in lst]):
            got = lst[0]; break
    okv = got is not None
    okl = okv and got["code"]["coding"][0]["code"] == exp["loinc"]
    oku = okv and got["valueQuantity"]["code"] == exp["ucum"]
    rr = got["referenceRange"][0] if okv else None
    okr = okv and rr["low"]["value"] == exp["low"] and rr["high"]["value"] == exp["high"]
    c["emitted"] += okv; c["loinc_ok"] += okl; c["value_ok"] += okv and abs(got["valueQuantity"]["value"] - exp["value"]) < 1e-9
    c["ucum_ok"] += oku; c["refrange_ok"] += okr
    if not (okv and okl and oku and okr): misses.append({"exp": exp, "got": bool(got)})

n = c["n"]
result = {"checks": n, "observations_emitted_for_expected": c["emitted"],
          "loinc_correct": c["loinc_ok"], "value_correct": c["value_ok"],
          "ucum_correct": c["ucum_ok"],          "referencerange_correct": c["refrange_ok"]}
# recompute overall properly: fraction of expected rows fully correct
full = n - len(misses)
result["fully_correct_rows_pct"] = round(100.0 * full / n, 1)
result["misses"] = misses
json.dump(result, open(os.path.join(HERE, "fhir_accuracy.json"), "w"), indent=1)
print(f"FHIR EXTRACTOR: emitted {len(observations)} Observations; fully-correct rows {full}/{n} = {result['fully_correct_rows_pct']}%")
print(f"  loinc {c['loinc_ok']}/{n}, value {c['value_ok']}/{n}, ucum {c['ucum_ok']}/{n}, refrange {c['refrange_ok']}/{n}")
for m in misses: print("  MISS:", m["exp"]["name"], "got_row:", m["got"])
