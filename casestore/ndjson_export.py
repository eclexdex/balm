import json, urllib.request, time, os
tok=json.load(open("token-store.json"))["access_token"]
F="http://127.0.0.1:18800/fhir/R4"
def req(url, method="GET", hdr=None, body=None):
    r=urllib.request.Request(url, method=method, data=body, headers={"Authorization":"Bearer "+tok, **(hdr or {})})
    return urllib.request.urlopen(r, timeout=60)
r=req(F+"/$export", hdr={"Prefer":"respond-async"})
status_url=r.headers.get("Content-Location")
print("202 status Location:", status_url)
u = status_url if status_url.startswith("http") else F+"/"+status_url.lstrip("/")
for i in range(60):
    resp=req(u)
    body=resp.read()
    try: m=json.loads(body)
    except Exception:
        print("still running (empty body), retry"); time.sleep(2); continue
    if "error" in m and "transactionTime" not in m:
        print("server-side progress:", str(m)[:200]); time.sleep(2); continue
    break
print("manifest transactionTime:", m.get("transactionTime"), "request:", m.get("request"), "user:", m.get("requiresAccessToken"))
os.makedirs("outputs/export", exist_ok=True)
total=0; lines=0
for item in m.get("item", []):
    for out in item.get("output", []):
        typ, cnt, url = out["type"], out.get("count"), out["url"]
        data=req(url).read()
        path="outputs/export/%s.ndjson" % typ
        open(path,"wb").write(data)
        n=data.decode().count("\n")
        total+=cnt or 0; lines+=n
        print(f"type={typ:22s} count={cnt:5d} file={path} ndjson_lines={n}")
print("TOTAL resources:", total, "| total NDJSON lines:", lines)
json.dump({"manifest_items":[(o['type'],o.get('count')) for it in m.get('item',[]) for o in it.get('output',[])],"total":total,"lines":lines}, open("outputs/export-manifest-summary.json","w"), indent=1)
