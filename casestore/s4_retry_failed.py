"""S4-L1c step 2b: retry the resources that hit HTTP 429 during the initial load.
Paced writes (0.35 s between bridge writes); on 429, sleep per server hint and retry.
Updates outputs/s4-load-results.json in place.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

LANE = Path(os.environ.get("BALM_CASESTORE_HOME") or Path(__file__).resolve().parent).expanduser()
sys.path.insert(0, str(LANE))
from provenance_bridge import ProvenanceBridge, EzraChain, LOG_PATH  # noqa: E402

CACHE = LANE / "pkgcache"
RESULTS = LANE / "outputs" / "s4-load-results.json"

# index every artifact by (resourceType, url) across the loaded packages
index = {}
for pkgdir in [CACHE / "package",
               CACHE / "hl7.fhir.us.core#6.1.0" / "package",
               CACHE / "hl7.fhir.uv.extensions.r4#5.2.0" / "package",
               CACHE / "hl7.fhir.uv.genomics-reporting#2.0.0" / "package"]:
    for p in pkgdir.glob("*.json"):
        if "-all-" in p.name or p.name == "package.json":
            continue
        try:
            r = json.loads(p.read_text())
        except Exception:
            continue
        rt = r.get("resourceType")
        if rt in ("StructureDefinition", "ValueSet", "CodeSystem") and r.get("url"):
            index.setdefault((rt, r["url"]), r)

res = json.loads(RESULTS.read_text())
failed = res["failed"]
bridge = ProvenanceBridge()

def upsert_with_backoff(r: dict) -> dict:
    rt = r["resourceType"]
    url = r["url"]
    for attempt in range(8):
        st, found = bridge.fhir("GET", f"{rt}?url={urllib.parse.quote(url, safe='')}&_count=1")
        if st == 429:
            time.sleep(20)
            continue
        existing = found["entry"][0]["resource"]["id"] if (st == 200 and found.get("entry")) else None
        if existing:
            r = dict(r); r["id"] = existing
            r.get("meta", {}).pop("versionId", None)
            out = bridge.write(r, method="PUT", resource_id=existing, detail="mcode-retry-429")
        else:
            out = bridge.write(r, method="POST", detail="mcode-retry-429")
        if out.get("ok"):
            return out
        issues = (out.get("response") or {}).get("issue", [])
        if out.get("status") == 429:
            hint = 15
            for i in issues:
                d = i.get("diagnostics", "")
                if "_msBeforeNext" in d:
                    try:
                        hint = max(hint, json.loads(d)["_msBeforeNext"] / 1000 + 2)
                    except Exception:
                        pass
            print(f"429 on {url}; sleeping {hint:.0f}s (attempt {attempt+1})", flush=True)
            time.sleep(hint)
            continue
        return out
    return out

still_failed = []
n = 0
for f in failed:
    label, url = f["resource"].split(" ", 1)
    key = (label, url)
    if key not in index:
        still_failed.append({**f, "note": "artifact not found in cache"})
        continue
    out = upsert_with_backoff(index[key])
    if out.get("ok"):
        res["created" if out["status"] == 201 else "updated"] += 1
        n += 1
    else:
        still_failed.append({**f, "http": out.get("status"),
                             "issues": (out.get("response") or {}).get("issue", [])[:4]})
    time.sleep(0.35)
res["failed"] = still_failed
RESULTS.write_text(json.dumps(res, indent=1))
print(f"recovered {n}/{len(failed)}; remaining failed: {len(still_failed)}")
print("counts: created", res["created"], "updated", res["updated"])
print("chain verify:", EzraChain.verify_chain(LOG_PATH))
for f in still_failed[:10]:
    print("STILL FAILED:", json.dumps(f)[:300])
