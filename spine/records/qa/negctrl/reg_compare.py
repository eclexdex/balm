"""reg_compare.py — finals-set comparison: twin baseline ingests vs post-fix
regression cases. Final = observation_created WITHOUT status=preliminary;
VCF uses variant_validated. Prints per-doc match + sha256 of sorted finals."""
import hashlib, json
rows = [json.loads(l) for l in open("~/balm-suite/spine/records/chain/chain.jsonl")]
def ingests_for(case_id):
    out = [r["payload"]["ingest_id"] for r in rows
           if r["event"] == "intake_received" and r.get("case_id") == case_id]
    return out[-1] if out else None
def finals(ingest_id):
    fin = []
    for r in rows:
        p = r["payload"]
        if p.get("ingest_id") != ingest_id:
            continue
        if r["event"] == "observation_created" and p.get("status") != "preliminary":
            fin.append((p.get("name"), str(p.get("value")), str(p.get("unit"))))
        if r["event"] == "variant_validated":
            fin.append((p.get("variant"), "", ""))
    return sorted(fin)
PAIRS = [
    ("twin US",    "II-20261103-65cc", None, "NC-FIN-US"),
    ("twin FNA",   "II-20261103-ed8c", None, "NC-FIN-FNA"),
    ("twin REF",   "II-20261103-a201", None, "NC-FIN-REF"),
    ("twin LABS",  "II-20261103-030f", None, "NC-FIN-LABS"),
    ("twin VCF",   "II-20261103-2193", None, "NC-FIN-VCF"),
]
allok = True
for label, twin_iid, _b, reg_case in PAIRS:
    reg_iid = ingests_for(reg_case)
    a, b = finals(twin_iid), finals(reg_iid) if reg_iid else None
    ha = hashlib.sha256(json.dumps(a).encode()).hexdigest()[:16]
    hb = hashlib.sha256(json.dumps(b).encode()).hexdigest()[:16] if b is not None else "N/A"
    match = (b is not None and set(a) == set(b))
    allok &= match
    print(f"{label}: twin_finals={len(a)} reg_finals={len(b) if b is not None else 'PENDING'} sha twin={ha} reg={hb} MATCH={match}")
    if not match and b is not None:
        only_t = [x for x in a if x not in b]
        only_r = [x for x in b if x not in a]
        print("   twin-only:", only_t[:8]); print("   reg-only :", only_r[:8])
print("ALL_MATCH", allok)
