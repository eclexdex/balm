# durable client: create with secret + ProjectMembership, then live client_credentials exchange. Never prints secret.
import json, os, secrets as secmod, urllib.request, urllib.parse, urllib.error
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

boot = secmod.token_urlsafe(30)
st, ca = req(F + "/ClientApplication", json.dumps({
    "resourceType": "ClientApplication", "name": "balm-l1-bridge-cc2",
    "description": "BALM S2-L1b durable synthetic automation", "secret": boot}).encode(), H)
cid = ca["id"]; print("client created:", st, cid)

st, pm = req(F + "/ProjectMembership", json.dumps({
    "resourceType": "ProjectMembership",
    "project": {"reference": "Project/" + PROJECT},
    "member": {"reference": "ClientApplication/" + cid}}).encode(), H)
print("ProjectMembership:", st, pm.get("id"))

st, t = req(BASE + "/oauth2/token", urllib.parse.urlencode(
    {"grant_type": "client_credentials", "client_id": cid, "client_secret": boot}).encode(),
    {"Content-Type": "application/x-www-form-urlencoded"})
ok = st == 200 and "access_token" in t
print("cc exchange:", st, "OK" if ok else (t.get("error"), t.get("error_description")))
if not ok: raise SystemExit(2)
print("expires_in:", t.get("expires_in"), "scope:", t.get("scope"))
json.dump(t, open(".cc-token.json", "w"), indent=1); os.chmod(".cc-token.json", 0o600)
json.dump({"client_id": cid, "client_secret": boot,
           "token_endpoint": BASE + "/oauth2/token", "fhir_base": F},
          open("client-credentials-s2.json", "w"), indent=1)
os.chmod("client-credentials-s2.json", 0o600)
print("SAVED client-credentials-s2.json (0600); secret never printed")
at = t["access_token"]
st, bund = req(F + "/Patient?_count=5", None, {"Authorization": "Bearer " + at})
print("cc-token FHIR read Patient:", st, "entries:", len(bund.get("entry", [])))
st, cs = req(F + "/StructureDefinition?_count=1", None, {"Authorization": "Bearer " + at})
print("cc-token write scope probe (read StructureDefinition):", st)
