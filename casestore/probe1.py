# probe: error shapes for retoken and ClientApplication create (no secrets printed)
import json, urllib.request, urllib.error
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
# A) is the old access token still alive?
st, b = req(F + "/Patient?_count=1", None, H)
print("user-token FHIR read:", st)
# B) standard oauth2 refresh_token allow
import urllib.parse
st, b = req(BASE + "/oauth2/token",
            urllib.parse.urlencode({"grant_type": "refresh_token",
                                    "refresh_token": tok["refresh_token"]}).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"})
print("oauth2 refresh_token allow:", st, b.get("resourceType", "token-ok" if "access_token" in b else "?"))
if "access_token" in b:
    tok = b
    json.dump(tok, open("token-store.json", "w"), indent=1)
    import os; os.chmod("token-store.json", 0o600)
    H = {"Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json"}
    st, b = req(F + "/Patient?_count=1", None, H)
    print("refreshed user-token FHIR read:", st)
# C) ClientApplication 400 detail
ca = {"resourceType": "ClientApplication", "name": "balm-l1-provenance-bridge",
      "clientType": "confidential", "grantType": ["client-credentials"],
      "projectCanRead": True, "projectCanWrite": True, "projectCanAuthenticate": True}
st, b = req(F + "/ClientApplication", json.dumps(ca).encode(), H)
print("create A:", st, json.dumps(b.get("issue", b))[:300])
# D) grantType as Coding objects (wave-1 hint: 'grantType array single-coding')
ca2 = dict(ca); ca2["grantType"] = [{"system": "https://www.medplum.com/fhir/codeable-concept", "code": "client-credentials"}]
st2, b2 = req(F + "/ClientApplication", json.dumps(ca2).encode(), H)
print("create B:", st2, json.dumps(b2.get("issue", b2))[:300] if st2 != 201 else "created " + b2.get("id",""))
