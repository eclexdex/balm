# durable client via /oauth2/register (RFC7591); fallback: FHIR create with self-set secret. No printing of secrets.
import json, os, secrets as secmod, urllib.request, urllib.parse, urllib.error
BASE = "http://127.0.0.1:18800"; F = BASE + "/fhir/R4"
def req(url, data=None, headers=None):
    r = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try: return e.code, json.loads(body)
        except Exception: return e.code, {"unparsed": body[:160]}

tok = json.load(open("token-store.json"))
H = {"Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json"}

def try_cc(cid, csec, label):
    st, t = req(BASE + "/oauth2/token", urllib.parse.urlencode(
        {"grant_type": "client_credentials", "client_id": cid, "client_secret": csec}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    ok = st == 200 and "access_token" in t
    print(label, "cc exchange:", st, "OK" if ok else "no")
    if ok:
        print("expires_in:", t.get("expires_in"), "scope:", t.get("scope"))
        json.dump(t, open(".cc-token.json", "w"), indent=1); os.chmod(".cc-token.json", 0o600)
        json.dump({"client_id": cid, "client_secret": csec,
                   "token_endpoint": BASE + "/oauth2/token", "fhir_base": F},
                  open("client-credentials-s2.json", "w"), indent=1)
        os.chmod("client-credentials-s2.json", 0o600)
        print("saved client-credentials-s2.json (0600)")
    return ok

# A) RFC7591 register
st, reg = req(BASE + "/oauth2/register", json.dumps({
    "client_name": "balm-l1-provenance-bridge",
    "grant_types": ["client_credentials"]}).encode(), H)
print("register:", st, sorted(reg.keys()))
if st in (200, 201) and reg.get("client_id") and reg.get("client_secret"):
    if try_cc(reg["client_id"], reg["client_secret"], "register-path"):
        raise SystemExit(0)

# B) FHIR create with self-generated secret
my_secret = secmod.token_urlsafe(30)
st, ca = req(F + "/ClientApplication", json.dumps({
    "resourceType": "ClientApplication",
    "name": "balm-l1-provenance-bridge-b",
    "description": "BALM S2-L1b durable synthetic automation (self-secret)",
    "secret": my_secret}).encode(), H)
print("create-with-secret:", st, ca.get("resourceType"), ca.get("id"))
if st in (200, 201):
    print(json.dumps(ca.get("issue", ""))[:400] if st != 201 else "")
    if try_cc(ca["id"], my_secret, "self-secret-path"):
        raise SystemExit(0)
print("FAILED both paths")
raise SystemExit(2)
