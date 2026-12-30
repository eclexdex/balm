# inspect clientapplication.json structure + fetch mCODE versions/download
import json, urllib.request, os, subprocess
def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "balm-lane"})
    with urllib.request.urlopen(r, timeout=60) as x:
        return x.read()
prof = json.loads(get("https://raw.githubusercontent.com/medplum/medplum/v5.2.9/packages/docs/static/data/medplumDefinitions/clientapplication.json"))
print("top keys:", list(prof.keys()))
els = prof.get("snapshot", prof.get("differential", {})).get("element", [])
for d in els:
    if d["id"].startswith("ClientApplication") and d["id"].count(".") <= 2:
        print(" ", d["id"], [t.get("code") for t in d.get("type", [])], "min=" + str(d.get("min")))

meta = json.loads(get("https://packages.fhir.org/hl7.fhir.us.mcode?versions=true"))
vers = meta.get("versions") or {}
keys = list(vers.keys()) if isinstance(vers, dict) else vers
print("mCODE versions:", keys, "dist-tags:", meta.get("dist-tags") or meta.get("distTags"))
rel = [k for k in keys if isinstance(k, str) and "-" not in k] or keys
lat = rel[-1]
os.makedirs("outputs", exist_ok=True)
tgz = "outputs/mcode-%s.tgz" % lat
open(tgz, "wb").write(get("https://packages.fhir.org/hl7.fhir.us.mcode/-/hl7.fhir.us.mcode-%s.tgz" % lat))
print("downloaded:", tgz, os.path.getsize(tgz), "bytes")
print("sha256:", subprocess.run(["sha256sum", tgz], capture_output=True, text=True).stdout.split()[0])
