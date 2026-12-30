import json, urllib.request, time, os
tok=json.load(open("token-store.json"))["access_token"]
F="http://127.0.0.1:18800/fhir/R4"
def req(url):
    r=urllib.request.Request(url, headers={"Authorization":"Bearer "+tok,"Prefer":"respond-async"})
    return urllib.request.urlopen(r, timeout=60)
resp=req(F+"/$export"); u=resp.headers.get("Content-Location")
print("job:",u)
for i in range(90):
    body=req(u).read()
    if body.strip():
        m=json.loads(body); break
    time.sleep(2)
print("manifest keys:", list(m.keys()))
outs = m.get("output") or [o for it in m.get("item",[]) for o in it.get("output",[])]
os.makedirs("outputs/export", exist_ok=True)
total=0; lines=0
for out in outs:
    typ, cnt, url = out["type"], out.get("count"), out["url"]
    data=req(url).read()
    path="outputs/export/%s.ndjson" % typ
    open(path,"wb").write(data)
    n=data.decode().strip().count("\n")+1 if data.strip() else 0
    total+=(cnt or 0); lines+=n
    print(f"type={typ:22s} count={str(cnt):>5s} ndjson_lines={n}")
print("TOTAL:",total,"LINES:",lines)
print("sample first line (Patient or Observation if present):")
for f in ["outputs/export/Patient.ndjson","outputs/export/Observation.ndjson"]:
    if os.path.exists(f) and os.path.getsize(f)>0:
        l=open(f).readline(); d=json.loads(l)
        print(" ", f, "->", d["resourceType"], d["id"], "sample-safe synthetic:", ("SYNTHETIC" in json.dumps(d) or d["resourceType"]=="Observation"))
json.dump({"outputs":[(o['type'],o.get('count')) for o in outs],"total":total,"lines":lines}, open("outputs/export-manifest-summary.json","w"), indent=1)
