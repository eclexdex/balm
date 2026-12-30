# S2-L1b proof: synthetic writes via bridge -> Ezra-format chain -> Provenance link -> tamper test.
import copy, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from provenance_bridge import ProvenanceBridge, EzraChain, LOG_PATH

out = {"steps": []}
def step(name, ok, **kw):
    out["steps"].append({"step": name, "ok": bool(ok), **kw})
    print(("PASS" if ok else "FAIL"), name, {k: v for k, v in kw.items() if k != "detail"})
    return ok

br = ProvenanceBridge()
allok = True

# 1) create synthetic Patient
pt = {"resourceType": "Patient", "name": [{"family": "Testland", "given": ["Iris"]}],
      "gender": "female", "birthDate": "1988-02-02"}
r1 = br.write(pt, detail="S2-L1b synthetic patient")
allok &= step("create Patient", r1["ok"], id=r1.get("resource", {}).get("id"))

# 2) create synthetic Observation (LOINC + UCUM)
obs = {"resourceType": "Observation", "status": "final",
       "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
       "code": {"coding": [{"system": "http://loinc.org", "code": "20449-5", "display": "CEA"}]},
       "subject": {"reference": "Patient/" + r1["resource"]["id"]},
       "valueQuantity": {"value": 6.1, "unit": "ng/mL", "system": "http://unitsofmeasure.org", "code": "ng/mL"}}
r2 = br.write(obs, detail="S2-L1b synthetic observation")
allok &= step("create Observation", r2["ok"], id=r2.get("resource", {}).get("id"))

# 3) update (PUT) same Observation -> version 2, second chain entry
obs2 = dict(obs); obs2["id"] = r2["resource"]["id"]; obs2["valueQuantity"] = dict(obs["valueQuantity"], value=8.9)
r3 = br.write(obs2, method="PUT", resource_id=obs2["id"], detail="S2-L1b synthetic update")
# Medplum versionIds are UUIDs, not "1","2": assert the version CHANGED instead.
_v2, _v3 = r2.get("resource", {}).get("meta", {}).get("versionId"), r3.get("resource", {}).get("meta", {}).get("versionId")
allok &= step("update Observation (new version)", r3["ok"] and _v3 and _v3 != _v2, vid_before=_v2, vid_after=_v3)

# 4) every write has a Provenance whose entity.identifier.value == that entry's hash
links = []
for r in (r1, r2, r3):
    if not r.get("provenance_id"):
        print("  provenance POST failed:", r.get("provenance_status"), str(r.get("provenance_error"))[:300])
        links.append({"provenance": None, "hash_ok": False, "target": None, "desc_ok": False}); continue
    st, prov = br.fhir("GET", "Provenance/" + r["provenance_id"])
    val = prov.get("entity", [{}])[0].get("what", {}).get("identifier", {}).get("value")
    _t = prov.get("target") or [{}]
    tgt = (_t[0] if isinstance(_t, list) else _t).get("reference")
    links.append({"provenance": r["provenance_id"], "hash_ok": val == r["log_entry"]["hash"],
                  "target": tgt, "desc_ok": ((prov.get("reason") or [{}])[0].get("text", "")).endswith(r["log_entry"]["hash"])})
allok &= step("Provenance entity.identifier == log hash", all(l["hash_ok"] and l["desc_ok"] for l in links),
              links=links)

# 5) FHIR search by the log hash (if Medplum indexes entity:identifier) — else by target
st, s1 = br.fhir("GET", "Provenance?entity:identifier=" + r2["log_entry"]["hash"])
found_by_hash = st == 200 and any(e["resource"]["id"] == r2["provenance_id"] for e in s1.get("entry", []))
st2, s2b = br.fhir("GET", "Provenance?target=Observation/" + r2["resource"]["id"])
found_by_target = st2 == 200 and any(e["resource"]["id"] == r2["provenance_id"] for e in s2b.get("entry", []))
step("search Provenance?entity:identifier=<hash>", found_by_hash, status=st)
allok &= step("search Provenance?target=<resource> finds audit", found_by_target, status=st2)

# 6) chain verification: ours + Ezra's own verifier (read-only import)
n_entries = sum(1 for line in open(LOG_PATH) if line.strip())
mine = EzraChain.verify_chain(LOG_PATH)
ezra_ok = None
try:
    sys.path.insert(0, str(Path(os.environ.get("BALM_HOME", Path.home() / "BALM")).expanduser()))
    from balm.scribe import Scribe
    ezra_ok = Scribe.verify_chain(LOG_PATH)
except Exception as e:
    print("ezra import failed:", e)
allok &= step("chain verify (lane)", mine, entries=n_entries)
allok &= step("chain verify (Ezra's own Scribe on lane log)", ezra_ok is True, ezra_verdict=ezra_ok)
out["chain_head"] = EzraChain.chain_head(LOG_PATH)

# 7) tamper test on a COPY of the log
tampered = Path("outputs/tampered-copy.jsonl")
txt = Path(LOG_PATH).read_text().splitlines()
# mutate a payload field in the middle record, keep its hash field untouched
rec = json.loads(txt[len(txt)//2]); rec["payload"]["detail"] = "TAMPERED"
txt[len(txt)//2] = json.dumps(rec)
tampered.write_text("\n".join(txt) + "\n")
tamper_caught_lane = not EzraChain.verify_chain(tampered)
ezra_catches = None
try:
    ezra_catches = not Scribe.verify_chain(tampered)
except Exception:
    pass
allok &= step("tamper detected (lane verifier)", tamper_caught_lane)
step("tamper detected (Ezra verifier)", bool(ezra_catches), ezra_verdict=ezra_catches)

# 8) head attests whole chain: append after provenances and confirm prev linkage
tail = [json.loads(l) for l in open(LOG_PATH) if l.strip()]
chain_prev_ok = all(tail[i]["prev"] == tail[i-1]["hash"] for i in range(1, len(tail))) and tail[0]["prev"] == "GENESIS"
allok &= step("prev-linkage across all entries", chain_prev_ok, entries=len(tail))

out["all_ok"] = bool(allok)
Path("outputs/s2-provenance-results.json").write_text(json.dumps(out, indent=1))
print("ALL_OK:", allok, "| head:", out["chain_head"])
sys.exit(0 if allok else 1)
