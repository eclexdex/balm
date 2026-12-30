# fetch server's own ClientApplication profile element paths
import json, urllib.request
tok = json.load(open("token-store.json")); H = {"Authorization": "Bearer " + tok["access_token"]}
def get(u):
    r = urllib.request.Request(u, headers=H)
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())
b = get("http://127.0.0.1:18800/fhir/R4/StructureDefinition?url=https://www.medplum.com/fhir/StructureDefinition/medplum-client-application")
if not b.get("entry"):
    b = get("http://127.0.0.1:18800/fhir/R4/StructureDefinition?type=profile")
    print("fallback candidates:", [e["resource"]["url"] for e in b.get("entry", []) if "client" in e["resource"]["url"].lower()])
    raise SystemExit(0)
for e in b["entry"]:
    sd = e["resource"]
    print(sd["url"])
    src = sd.get("snapshot") or sd.get("differential") or {}
    for d in src.get("element", []):
        if d["id"].startswith("ClientApplication") and d["id"].count(".") <= 2:
            print("  ", d["id"], [t.get("code") for t in d.get("type", [])], "min=" + str(d.get("min")))
