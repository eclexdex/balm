import urllib.request, re
def get(u):
    r = urllib.request.Request(u, headers={"User-Agent": "balm-lane"})
    try:
        with urllib.request.urlopen(r, timeout=30) as x: return x.read().decode()
    except Exception as e: return "ERR " + str(e)[:120]
src = get("https://raw.githubusercontent.com/medplum/medplum/v5.2.9/packages/server/src/oauth/token.ts")
i = src.find("async function getClientApplicationMembership")
print(src[i-200:i+1600] if i > 0 else "not found in token.ts")
