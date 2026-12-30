"""S4-L1c step 2: load mCODE 4.0.0 StructureDefinitions/ValueSets (+ the dependency
profiles they constrain: US Core 6.1.0, UV extensions closure, UV genomics-reporting)
into the running Medplum (balm-l1, 127.0.0.1:18800) THROUGH provenance_bridge.py,
i.e. every write is Ezra-chain-logged and Provenance-linked.

Idempotent: search by canonical url; PUT over the existing resource if present.
Writes outputs/s4-load-results.json incrementally. Run under nohup; poll the file.
Synthetic/public artifacts only. No real patient data.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
from pathlib import Path

LANE = Path(os.environ.get("BALM_CASESTORE_HOME") or Path(__file__).resolve().parent).expanduser()
sys.path.insert(0, str(LANE))
from provenance_bridge import ProvenanceBridge  # noqa: E402

CACHE = LANE / "pkgcache"
PKG = {
    "mcode": CACHE / "package",                                            # hl7.fhir.us.mcode 4.0.0
    "uscore": CACHE / "hl7.fhir.us.core#6.1.0" / "package",
    "ext": CACHE / "hl7.fhir.uv.extensions.r4#5.2.0" / "package",
    "gx": CACHE / "hl7.fhir.uv.genomics-reporting#2.0.0" / "package",
}
CORE_URL_PREFIX = "http://hl7.org/fhir/StructureDefinition/"  # FHIR core: Medplum bundles these

RESULTS = LANE / "outputs" / "s4-load-results.json"


def load_json_dir(pkgdir: Path, rtype: str) -> list[dict]:
    out = []
    for p in sorted(pkgdir.glob(f"{rtype}-*.json")):
        if "/example/" in str(p):
            continue
        try:
            r = json.loads(p.read_text())
        except Exception:
            continue
        if r.get("resourceType") == rtype:
            out.append(r)
    return out


def referenced_profiles(sd: dict) -> set[str]:
    urls = set()
    for section in ("differential", "snapshot"):
        for el in sd.get(section, {}).get("element", []):
            for t in el.get("type", []):
                urls.update(t.get("profile", []))
                urls.update(t.get("targetProfile", []))
    return urls


def main() -> int:
    bridge = ProvenanceBridge()
    # ---- build the load set -------------------------------------------------
    sd_files: dict[str, dict] = {}   # canonical url -> resource
    def add_sds(pkgkey: str, base: bool):
        for r in load_json_dir(PKG[pkgkey], "StructureDefinition"):
            if r.get("url") and r["url"] not in sd_files:
                r["_pkg"] = pkgkey
                sd_files[r["url"]] = r
    add_sds("mcode", True)
    add_sds("uscore", True)
    add_sds("gx", True)
    ext_all = {r["url"]: r for r in load_json_dir(PKG["ext"], "StructureDefinition") if r.get("url")}
    # transitive closure of profile references from the primary set
    need = set()
    frontier = list(sd_files.values())
    while frontier:
        nxt = []
        for sd in frontier:
            for u in referenced_profiles(sd) | ({sd.get("baseDefinition")} - {None}):
                if u in ext_all and u not in sd_files and u not in need:
                    need.add(u)
                    nxt.append(ext_all[u])
        frontier = nxt
    sd_files.update({u: ext_all[u] for u in need})

    vs_files: dict[str, dict] = {}
    for key in ("mcode", "uscore", "gx"):
        for r in load_json_dir(PKG[key], "ValueSet"):
            if r.get("url") and r["url"] not in vs_files:
                r["_pkg"] = key
                vs_files[r["url"]] = r
    cs_files = load_json_dir(PKG["mcode"], "CodeSystem")

    summary = {"structure_definitions": {"total": len(sd_files), "by_pkg": {}},
               "value_sets": {"total": len(vs_files)},
               "code_systems": {"total": len(cs_files)},
               "created": 0, "updated": 0, "failed": [],
               "progress_done": 0, "done": False}

    def save():
        RESULTS.write_text(json.dumps(summary, indent=1))

    def upsert(res: dict, label: str):
        rt = res["resourceType"]
        res.pop("_pkg", None)
        url = res.get("url", "")
        st, found = bridge.fhir("GET", f"{rt}?url={urllib.parse.quote(url, safe='')}&_count=1")
        existing = None
        if st == 200 and found.get("entry"):
            existing = found["entry"][0]["resource"]["id"]
        if existing:
            res["id"] = existing
            res.setdefault("meta", {}).pop("versionId", None)
            r = bridge.write(res, method="PUT", resource_id=existing, detail=label)
            action = "update"
        else:
            res.pop("id", None)
            r = bridge.write(res, method="POST", detail=label)
            action = "create"
        if r.get("ok"):
            summary["created" if action == "create" else "updated"] += 1
            return True
        summary["failed"].append({
            "resource": f"{rt} {url}", "action": action, "http": r.get("status"),
            "issues": (r.get("response") or {}).get("issue", [])[:4] or [r.get("response")],
        })
        return False

    # order: extensions first (leaves of the chain), then us core/gx, then mcode; VS/CS after
    order = (["ext"] * sum(1 for v in sd_files.values() if v.get("_pkg") == "ext"))
    sds = sorted(sd_files.values(),
                 key=lambda r: {"ext": 0, "uscore": 1, "gx": 2, "mcode": 3}.get(r.get("_pkg"), 4))
    for r in sds:
        pkg = r.get("_pkg", "?")
        upsert(r, f"mcode-deps:{pkg}")
        summary["structure_definitions"]["by_pkg"].setdefault(
            pkg + ("_ok" if summary["failed"] == [] else "_seen"), 0)
        summary["progress_done"] += 1
        if summary["progress_done"] % 25 == 0:
            save()
    for r in list(vs_files.values()):
        upsert(r, "mcode-valueset")
        summary["progress_done"] += 1
        if summary["progress_done"] % 25 == 0:
            save()
    for r in cs_files:
        upsert(r, "mcode-codesystem")
        summary["progress_done"] += 1

    summary["done"] = True
    save()
    print(json.dumps({k: v for k, v in summary.items() if k != "failed"}, indent=1))
    print("FAILED:", len(summary["failed"]))
    for f in summary["failed"][:15]:
        print(json.dumps(f)[:400])
    # chain integrity
    from provenance_bridge import EzraChain, LOG_PATH
    print("chain verify after load:", EzraChain.verify_chain(LOG_PATH),
          "head:", EzraChain.chain_head(LOG_PATH)[:16])
    return 0


if __name__ == "__main__":
    main()
