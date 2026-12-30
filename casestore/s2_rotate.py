# bootstrap durable secret via ClientApplication/$rotate-secret (project-admin). Never prints the secret.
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
        except Exception: return e.code, {"unparsed": body[:200]}

tok = json.load(open("token-store.json"))
H = {"Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json"}

def cc_exchange(cid, csec, label):
    st, t = req(BASE + "/oauth2/token", urllib.parse.urlencode(
        {"grant_type": "client_credentials", "client_id": cid, "client_secret": csec}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    ok = st == 200 and "access_token" in t
    print(label, "cc:", st, "OK" if ok else (t.get("error"), t.get("error_description")))
    if ok:
        print("  expires_in:", t.get("expires_in"), "scope:", t.get("scope"))
        json.dump(t, open(".cc-token.json", "w"), indent=1); os.chmod(".cc-token.json", 0o600)
    return ok, t

# 1) fresh client with self-set secret; persist candidate immediately (0600)
boot = secmod.token_urlsafe(30)
st, ca = req(F + "/ClientApplication", json.dumps({
    "resourceType": "ClientApplication", "name": "balm-l1-bridge-cc",
    "description": "BALM S2-L1b durable synthetic automation", "secret": boot}).encode(), H)
print("create:", st, ca.get("id"), "secret-key-in-response:", "secret" in ca)
cid = ca["id"]

# 2) direct exchange (diagnostic)
ok, _ = cc_exchange(cid, boot, "bootstrap-secret")

# 3) $rotate-secret: prove secret is server-stored; response carries the new generated secret
params = {"resourceType": "Parameters", "parameter": [{"name": "secret", "valueString": boot}]}
st, out = req(F + "/ClientApplication/%s/$rotate-secret" % cid, json.dumps(params).encode(), H)
issue = out.get("issue")
print("rotate:", st, out.get("resourceType"), (json.dumps(issue[0].get("details", {}).get("text"))) if issue else "")
rot = out.get("parameter", [{}])[0].get("resource", {}) if out.get("parameter") else {}
new_secret = rot.get("secret")
print("rotate returned secret field:", bool(new_secret))
if new_secret:
    ok2, t2 = cc_exchange(cid, new_secret, "rotated-secret")
    if ok2:
        json.dump({"client_id": cid, "client_secret": new_secret,
                   "token_endpoint": BASE + "/oauth2/token", "fhir_base": F},
                  open("client-credentials-s2.json", "w"), indent=1)
        os.chmod("client-credentials-s2.json", 0o600)
        print("SAVED client-credentials-s2.json (0600) — durable client-credentials login works")
    else:
        raise SystemExit(3)
else:
    raise SystemExit(4)
