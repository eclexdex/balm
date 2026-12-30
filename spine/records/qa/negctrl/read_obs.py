"""read_obs.py <Observation-id>... — lane-local read-back of FHIR status."""
import sys, os
sys.path.insert(0, os.environ.get("NEG_LANE", "."))
import fhirio
for oid in sys.argv[1:]:
    r = fhirio._fhir("GET", f"/Observation/{oid}")
    code = ""
    try:
        code = r["code"]["coding"][0]["code"]
    except Exception:
        pass
    comp = ""
    try:
        comp = r["component"][0]["valueCodeableConcept"]["coding"][0]["code"]
    except Exception:
        pass
    print(oid, "status=", r.get("status"), "code=", code, "comp=", comp)
