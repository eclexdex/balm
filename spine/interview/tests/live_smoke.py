#!/usr/bin/env python3
"""Live gate smoke for spine-interview: one synthetic session, a few real turns through the
fleet-local gate, then print the token usage the service logged for that session.

usage: python tests/live_smoke.py [--subject Patient/<id>] [--turns 3]
Needs INTERVIEW_TOKEN in env (source SPINE-CREDS.env); never prints it.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18914"
ANSWERS = {
    "bg_preferred_name": "Please call me Sam.",
    "bg_birth_year": "I was born in 1971.",
    "bg_sex_at_birth": "Female.",
    "bg_main_concern": "I keep getting tired and I want to understand my family cancer risk.",
    "bg_language": "English is best for me.",
}


def call(method, path, body=None, token=None):
    h = {"Content-Type": "application/json", "Authorization": "Bearer " + (token or os.environ["INTERVIEW_TOKEN"])}
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", required=True)
    ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--complete", action="store_true", help="POST /complete at the end (fires the runtime hook)")
    a = ap.parse_args()
    st, r = call("POST", "/sessions", {"subject_ref": a.subject, "section": "background"})
    print("create", st, r.get("type"), r.get("session_id"), "| Q:", (r.get("question") or {}).get("id"))
    print("  msg:", r.get("message"))
    sid = r["session_id"]
    for _ in range(a.turns):
        qid = (r.get("question") or {}).get("id")
        if not qid:
            break
        st, r = call("POST", f"/sessions/{sid}/turn", {"answer": ANSWERS.get(qid, "I don't know.")})
        print("turn", st, r.get("type"), r.get("intent"), "| next Q:", (r.get("question") or {}).get("id"))
        print("  msg:", r.get("message"))
    st, u = call("GET", f"/usage?session_id={sid}")
    print("usage", st, json.dumps(u))
    st, s = call("GET", f"/sessions/{sid}")
    print("summary", st, json.dumps({k: s.get(k) for k in ("status", "turns", "answered", "pending_question")})[:400])
    if a.complete:
        st, c = call("POST", f"/sessions/{sid}/complete", {})
        print("complete", st, json.dumps({k: c.get(k) for k in ("status", "questionnaire_response_refs",
                                                                 "sections_completed", "runtime_hook")}))
    st, v = call("GET", "/chain/verify")
    print("chain", st, json.dumps(v))
    return 0 if u.get("ok", 0) >= 1 and u.get("total_tokens", 0) > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
