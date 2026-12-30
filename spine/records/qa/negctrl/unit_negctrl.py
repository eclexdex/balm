"""unit_negctrl.py — offline proof of the fuse-level negative-control
dissent block (F-T2). No network, no LLM calls."""
import sys, os
sys.path.insert(0, os.environ.get("NEG_LANE", "."))
import fuse

def vote(model, items, abst=None):
    return {"model": model, "raw": "", "items": items,
            "abstentions": abst or []}

def item(name, value):
    return {"type": "finding", "name": name, "value": value, "unit": None,
            "ref_range": None, "flag": None}

DOC = "SYNTHETIC NON-MEDICAL SCHEMATIC - NOT A REAL ULTRASOUND\nnodule punctate foci 1.8 cm"
fails = []

# 1) agreement WITHOUT dissent -> confirmed (baseline behavior preserved)
v = [vote("a", [item("Nodule punctate foci", "punctate foci")], ["qualitative"]),
     vote("b", [item("Nodule punctate foci", "punctate foci")], [])]
r = fuse.fuse(v, DOC)
if not (len(r["confirmed"]) == 1 and not r["provisional"]):
    fails.append(f"baseline: confirmed={len(r['confirmed'])} prov={len(r['provisional'])}")

# 2) agreement WITH dissent from one voter -> promotion blocked
v2 = [vote("a", [item("Nodule punctate foci", "punctate foci")], ["negative_control"]),
      vote("b", [item("Nodule punctate foci", "punctate foci")], [])]
r2 = fuse.fuse(v2, DOC)
if r2["confirmed"]:
    fails.append("dissent: confirmed non-empty")
if len(r2["provisional"]) != 1:
    fails.append(f"dissent: provisional={len(r2['provisional'])}")
if not any(x.get("_attestation", "").startswith("negative_control dissent")
           for x in r2["provisional"]):
    fails.append("dissent: no attestation on demoted item")
if not any(x.get("reason") == "negative_control_dissent" for x in r2["review"]):
    fails.append("dissent: no review flag")

# 3) dissent from both voters -> same block, nothing dropped
v3 = [vote("a", [item("X", "1")], ["negative_control"]),
      vote("b", [item("X", "1")], ["negative_control"])]
r3 = fuse.fuse(v3, DOC)
if r3["confirmed"] or len(r3["provisional"]) != 1:
    fails.append("both-dissent: wrong buckets")

# 4) unrelated abstention token does NOT trigger the block
v4 = [vote("a", [item("Y", "2")], ["qualitative"]),
      vote("b", [item("Y", "2")], [])]
r4 = fuse.fuse(v4, DOC)
if len(r4["confirmed"]) != 1:
    fails.append("token-scope: block fired without negative_control")

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
