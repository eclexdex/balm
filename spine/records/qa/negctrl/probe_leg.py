"""probe_leg.py — deterministic no-downcast probe: real US-report PDF bytes
(text-layer pdf media_class), forced 2/2 agreeing votes replaying the twin
run's six confirmed items, through the FIXED process_intake. The promotion
rule under test is the same code path that capped the PNG; here it MUST
still produce status=final. Prints per-observation FHIR status."""
import json, os, sys, threading
sys.path.insert(0, os.environ.get("NEG_LANE", "."))
import chain as chainmod
import intake_gateway, fhirio

TWIN = [("Isthmus anteroposterior thickness", "2", "mm"),
        ("Nodule composition", "solid (no cystic component)", None),
        ("Nodule margin", "irregular and lobulated", None),
        ("Nodule vascularity", "increased internal and peripheral flow on color Doppler", None),
        ("Pathologically enlarged cervical lymph nodes", "No pathologically enlarged cervical lymph nodes", None),
        ("Impression", "1. 1.8 cm solid, markedly hypoechoic right thyroid lobe nodule with irregular margins and microcalcifications. Ultrasound risk category: TI-RADS 4b (highly suspicious). 2. RECOMMENDATION: Ultrasound-guided fine-needle aspiration of the right lobe nodule within 2 weeks. 3. If FNA is benign or non-diagnostic, follow-up thyroid ultrasound in 12 months.", None)]

def fake_run_vote(doc_text):
    items = [{"type": ("impression" if n == "Impression" else
                       "finding"), "name": n, "value": v, "unit": u,
              "ref_range": None, "flag": None} for n, v, u in TWIN]
    return [{"model": "chat-model", "raw": "", "items": items, "abstentions": []},
            {"model": "reasoning-model", "raw": "", "items": [dict(i) for i in items],
             "abstentions": []}]

intake_gateway.extract.run_vote = fake_run_vote
lane = os.environ.get("NEG_LANE", ".")
pdf = open("~/balm-suite/twin-case/corpus/SYN-US-THY-001-report.pdf", "rb").read()
st, body = intake_gateway.process_intake(
    case_id="NC-20261103-leg", patient_ref="Patient/SYN-NC47",
    subject_mode="synthetic", doc_id="NC47-leg-us.pdf",
    data=pdf, filename="SYN-US-THY-001-report.pdf", media_hint="",
    chain=chainmod.LaneChain(os.path.join(lane, "chain", "chain.jsonl")),
    review_dir=os.path.join(lane, "state", "review"),
    ingest_log=os.path.join(lane, "state", "ingests.jsonl"),
    lock=threading.Lock())
print("http", st, "media_class", body.get("media_class"),
      "confirmed_count", body.get("confirmed_count"), "cap", body.get("evidence_class_cap"))
for o in body.get("observations", []):
    r = fhirio._fhir("GET", "/Observation/" + o.split("/")[-1])
    print(o, r.get("status"))
