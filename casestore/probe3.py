# locate clientapplication profile in medplum tree + probe mCODE IG build locations
import json, urllib.request
def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "balm-lane"})
    try:
        with urllib.request.urlopen(r, timeout=30) as x:
            return x.status, x.read()
    except Exception as e:
        return "ERR", str(e)[:200].encode()

st, body = get("https://api.github.com/repos/medplum/medplum/git/trees/v5.2.9?recursive=1")
try:
    t = json.loads(body)
    hits = [e["path"] for e in t.get("tree", []) if "clientapplication" in e["path"].lower() and e["path"].endswith(".json")]
    print("medplum tree:", st, hits[:8])
except Exception as ex:
    print("tree fail:", st, body[:200])

for u in ["https://build.fhir.org/ig/MSIST/MCode/package-list.json",
          "https://build.fhir.org/ig/MSIST/MCode/branches/master/package-list.json",
          "https://build.fhir.org/ig/MSIST/MCode/branches/main/package-list.json",
          "https://packages.fhir.org/hl7.fhir.us.mcode",
          "https://packages.fhir.org/hl7.fhir.us.mcode?versions=true"]:
    st, body = get(u)
    print(u, "->", st, body[:220].decode("utf-8", "replace").replace("\n", " "))
