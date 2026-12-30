#!/usr/bin/env python3
"""LEAD-INTERVIEW environment probe (read-only). Prints NO secret values.

- gate: GET /v1/models (ids only), tiny chat completion on chat-model
  (usage + selected headers + latency), json_object response_format support,
  per-request no-cache acceptance.
- medplum: client_credentials token exchange using l1 client creds (READ-only file),
  GET /fhir/R4/metadata, read-only QuestionnaireResponse search.
- runtime :18911: GET /status + /openapi.json (read-only) if up.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

GATE = os.environ.get("GATE_BASE", "http://127.0.0.1:4000/v1")
KEY = os.environ.get("GATE_API_KEY", "")
L1_CREDS = "~/balm-suite/l1-casestore/client-credentials-s2.json"


def req(method, url, body=None, headers=None, timeout=60):
    data = None
    h = dict(headers or {})
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        else:
            data = body if isinstance(body, bytes) else body.encode()
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    t0 = time.time()
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), raw, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read(), time.time() - t0
    except Exception as e:  # noqa
        return -1, {}, str(e).encode(), time.time() - t0


def main():
    print("GATE_API_KEY set:", bool(KEY))
    auth = {"Authorization": "Bearer " + KEY}
    st, hd, raw, dt = req("GET", GATE + "/models", headers=auth, timeout=15)
    ids = []
    try:
        ids = [m.get("id") for m in json.loads(raw).get("data", [])]
    except Exception:
        pass
    print("models:", st, f"{dt:.2f}s", [i for i in ids if "a local model" in (i or "")][:30], "n_total=", len(ids))

    def chat(extra, label):
        body = {"model": "chat-model", "temperature": 0, "max_tokens": 200,
                "messages": [{"role": "system", "content": "Reply with JSON only."},
                             {"role": "user", "content": 'Return {"ok": true, "word": "hello"} exactly.'}]}
        body.update(extra)
        st, hd, raw, dt = req("POST", GATE + "/chat/completions", body, auth, timeout=120)
        keep = {k: v for k, v in hd.items() if k.lower().startswith("x-litellm") and "key" not in k.lower()}
        out = {"label": label, "status": st, "latency_s": round(dt, 2), "hdr": keep}
        try:
            j = json.loads(raw)
            out["model"] = j.get("model")
            out["usage"] = j.get("usage")
            msg = j["choices"][0]["message"]
            out["content"] = (msg.get("content") or "")[:200]
            out["reasoning_len"] = len(msg.get("reasoning_content") or "")
            out["finish"] = j["choices"][0].get("finish_reason")
        except Exception:
            out["raw"] = raw[:300].decode("utf-8", "replace")
        print(json.dumps(out))

    chat({}, "plain")
    chat({"response_format": {"type": "json_object"}}, "json_object")
    chat({"cache": {"no-cache": True}}, "no_cache")
    chat({"reasoning_effort": "low"}, "effort_low")

    # Medplum
    try:
        c = json.load(open(L1_CREDS))
        print("l1 creds keys:", sorted(c.keys()), "fhir_base:", c.get("fhir_base"), "token_endpoint:", c.get("token_endpoint"))
        form = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": c["client_id"],
                                       "client_secret": c["client_secret"]})
        st, hd, raw, dt = req("POST", c["token_endpoint"], form,
                              {"Content-Type": "application/x-www-form-urlencoded"}, timeout=20)
        tok = json.loads(raw).get("access_token") if st == 200 else None
        print("medplum token:", st, "ok" if tok else raw[:200])
        if tok:
            base = c["fhir_base"].rstrip("/")
            st, hd, raw, dt = req("GET", base + "/metadata", headers={"Authorization": "Bearer " + tok}, timeout=20)
            try:
                md = json.loads(raw)
                print("metadata:", st, md.get("fhirVersion"), (md.get("software") or {}).get("version"))
            except Exception:
                print("metadata:", st, raw[:120])
            st, hd, raw, dt = req("GET", base + "/QuestionnaireResponse?_count=1&_summary=count",
                                  headers={"Authorization": "Bearer " + tok}, timeout=20)
            print("QR count:", st, raw[:200].decode("utf-8", "replace"))
            st, hd, raw, dt = req("GET", base + "/Questionnaire?_count=1&_summary=count",
                                  headers={"Authorization": "Bearer " + tok}, timeout=20)
            print("Questionnaire count:", st, raw[:200].decode("utf-8", "replace"))
    except Exception as e:
        print("medplum probe error:", type(e).__name__, str(e)[:200])

    for path in ("/status", "/openapi.json"):
        st, hd, raw, dt = req("GET", "http://127.0.0.1:18911" + path, timeout=5)
        print("runtime", path, st, raw[:300].decode("utf-8", "replace") if st > 0 else raw[:80])


if __name__ == "__main__":
    main()
