import json, hashlib, base64, secrets, urllib.request, urllib.parse, http.cookiejar

BASE = "http://127.0.0.1:18800"
F = BASE + "/fhir/R4"
EMAIL = "root@balm.test"
PW = "Balm-L1-Synthetic!2026"
PROJECT = "e5bed1e6-ac11-43b8-9f34-363355989dd4"
REDIRECT = "http://127.0.0.1:18801/"

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def post(url, obj=None, form=None):
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdr = {"Content-Type": "application/x-www-form-urlencoded"}
    else:
        data = json.dumps(obj).encode()
        hdr = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=hdr)
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()

st, login = post(BASE + "/auth/login", {
    "email": EMAIL, "password": PW, "projectId": PROJECT,
    "codeChallenge": challenge, "codeChallengeMethod": "S256",
    "scope": "openid offline_access profile", "redirectUri": REDIRECT,
})
print("login:", st, {k: login.get(k) for k in ("code", "login", "refreshToken") if k in login}, login.get("issue", "")[:2] if "issue" in login else "")
code = login.get("code")
st, tok = post(BASE + "/oauth2/token", form={
    "grant_type": "authorization_code", "code": code,
    "redirect_uri": REDIRECT, "code_verifier": verifier,
})
if "access_token" not in tok:
    print("token exchange failed:", st, json.dumps(tok)[:400])
    raise SystemExit(1)
print("token ok, expires_in", tok.get("expires_in"), "refresh:", bool(tok.get("refresh_token")))
json.dump(tok, open("token-store.json", "w"), indent=1)
import os; os.chmod("token-store.json", 0o600)

hdr = {"Authorization": "Bearer " + tok["access_token"]}
def get(url, h): 
    req = urllib.request.Request(url, headers=h)
    with opener.open(req, timeout=30) as r: return json.loads(r.read().decode())
# create automation client
ca = {
  "resourceType": "ClientApplication", "name": "balm-l1-automation",
  "clientType": "confidential", "grantType": ["client-credentials"],
  "projectCanRead": True, "projectCanWrite": True, "projectCanAuthenticate": True,
  "purpose": "BALM Stage1 S1-L1 synthetic automation",
}
req = urllib.request.Request(F + "/ClientApplication", data=json.dumps(ca).encode(),
                             headers={**hdr, "Content-Type": "application/json"})
with opener.open(req, timeout=30) as r:
    res = json.loads(r.read().decode())
print("ClientApplication created:", res.get("id"))
sec = get(F + "/ClientApplication/%s/secret" % res["id"], hdr)
json.dump({"client_id": sec["id"], "client_secret": sec["value"]}, open("client-credentials.json", "w"), indent=1)
os.chmod("client-credentials.json", 0o600)
print("client secret captured:", sec["resourceType"], len(sec["value"]))
