# why ProjectMembership POST 400? inspect default client's membership as template + print issue detail
import json, urllib.request, urllib.error
BASE = "http://127.0.0.1:18800"; F = BASE + "/fhir/R4"; PROJECT = "e5bed1e6-ac11-43b8-9f34-363355989dd4"
def req(url, data=None, headers=None):
    r = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try: return e.code, json.loads(body)
        except Exception: return e.code, {"unparsed": body[:200]}
tok = json.load(open("token-store.json"))
H = {"Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json"}
st, b = req(F + "/ProjectMembership?member=ClientApplication/475474e8-cdee-4ae8-8a8a-92c9502a0bf3", None, H)
for e in b.get("entry", []):
    m = e["resource"]
    print("template membership:", {k: m.get(k) for k in ("project", "member", "role", "manualMembership", "active", "admin")})
cid = "2b12aab2-b7d3-4fc8-b596-68c876689272"
st, pm = req(F + "/ProjectMembership", json.dumps({
    "resourceType": "ProjectMembership",
    "project": {"reference": "Project/" + PROJECT},
    "member": {"reference": "ClientApplication/" + cid}}).encode(), H)
print("POST membership:", st, json.dumps(pm.get("issue", pm))[:500])
