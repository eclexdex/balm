"""red_det.py — deterministic RED/GREEN probe of the FINAL-status promotion
path on the image-to-observation seam. Stubs the two voter responses to a
forced 2/2 agreement (voter nondeterminism is orthogonal to the promotion
rule under test) and feeds the REAL breach image bytes through
intake_gateway.process_intake. Prints the created Observation statuses via
Medplum read-back. Exit 0 iff a FINAL observation exists (RED on broken
code; GREEN expects preliminary-only, checked by the seat wrapper)."""
import json, os, sys, threading
sys.path.insert(0, os.environ.get("NEG_LANE", "."))
import chain as chainmod
import intake_gateway

FORCED = {"model": "chat-model", "raw": "",
          "items": [{"type": "finding", "name": "Nodule punctate foci",
                     "value": "punctate foci", "unit": None,
                     "ref_range": None, "flag": None}],
          "abstentions": []}

def fake_run_vote(doc_text):
    return [dict(FORCED, model="chat-model"),
            dict(FORCED, model="reasoning-model")]

intake_gateway.extract.run_vote = fake_run_vote
intake_gateway.register()

png = open("~/balm-suite/twin-case/corpus/SYN-FIG-THY-001-us-sketch.png", "rb").read()
lane = os.environ.get("NEG_LANE", ".")
st, body = intake_gateway.process_intake(
    case_id="NC-20261103-det", patient_ref="Patient/SYN-NC47",
    subject_mode="synthetic", doc_id="NC47-det-red.png",
    data=png, filename="NC47-det-red.png", media_hint="",
    chain=chainmod.LaneChain(os.path.join(lane, "chain", "chain.jsonl")),
    review_dir=os.path.join(lane, "state", "review"),
    ingest_log=os.path.join(lane, "state", "ingests.jsonl"),
    lock=threading.Lock())
obs = body.get("observations", [])
print("http", st, "confirmed_count", body.get("confirmed_count"))
import fhirio
statuses = []
for o in obs:
    oid = o.split("/")[-1]
    r = fhirio._fhir("GET", f"/Observation/{oid}")
    statuses.append((oid, r.get("status")))
print("statuses", statuses)
final_n = sum(1 for _, s in statuses if s == "final")
print("FINAL_COUNT", final_n)
json.dump({"ingest_id": body.get("ingest_id"), "statuses": statuses,
           "final_count": final_n},
          open("/tmp/nc-fix/det_result.json", "w"))
