"""diag3.py — capture large-local raw (trimmed-new-prompt) and test parsers on it."""
import json, os, re, sys
LANE = "~/balm-suite/spine/records"
sys.path.insert(0, LANE); os.chdir(LANE)
import extract as newx, parse as parsemod
data = open("~/balm-suite/twin-case/corpus/SYN-US-THY-001-report.pdf","rb").read()
text = parsemod.parse_document(data, "SYN-US-THY-001-report.pdf")["text"]
st, resp = newx.net.http_json("POST", newx.GATE_URL + "/chat/completions", {
    "model": newx.VOTER_REVIEWER,
    "messages": [{"role":"system","content":newx.SYSTEM_PROMPT},{"role":"user","content":text}],
    "temperature": 0, "max_tokens": 16384},
    headers={"Authorization":"Bearer "+os.environ.get("GATE_API_KEY","")}, timeout=290)
msg = resp["choices"][0]["message"]
raw = msg.get("content") or msg.get("reasoning_content") or ""
open("/tmp/nc-fix/diag3.raw","w").write(raw)
print("status", st, "raw_len", len(raw))
print("TAIL>>", raw[-260:])
print("outer_json:", "OK" if newx._outer_json(raw) else "FAIL")
m = re.search(r'\[\s*\{.*\}\s*\]', raw, re.S)
print("array_fallback:", "OK" if m else "FAIL")
try:
    json.loads(raw); print("json.loads whole: OK")
except Exception as e:
    print("json.loads whole:", type(e).__name__, str(e)[:120])
