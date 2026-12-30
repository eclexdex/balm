#!/usr/bin/env python3
"""preflight_json.py — tiny JSON judges for preflight.sh (kept out of shell).

  check-envelope   # stdin: a 401 body; prints "ok" iff it is
                   # {"ok": false, "error": {"code": "auth_required", ...}}
  extract          # stdin: JSON, args: dotted.path — prints the value or nothing
                   #   (e.g. extract data.step < login_response.json)
"""
import json
import sys


def check_envelope():
    try:
        d = json.load(sys.stdin)
    except Exception:
        print("invalid-json")
        return
    ok = (
        isinstance(d, dict)
        and d.get("ok") is False
        and isinstance(d.get("error"), dict)
        and d["error"].get("code") == "auth_required"
    )
    print("ok" if ok else "shape-mismatch")


def extract():
    path = sys.argv[2:]  # argv[1] is the subcommand itself
    try:
        d = json.load(sys.stdin)
    except Exception:
        return
    # accept both "extract data.secret" and "extract data secret"
    keys = []
    for part in path:
        keys.extend(part.split("."))
    for k in keys:
        if isinstance(d, dict) and k in d:
            d = d[k]
        else:
            return
    if isinstance(d, (str, int, float, bool)):
        print(d)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "check-envelope":
        check_envelope()
    elif cmd == "extract":
        extract()


if __name__ == "__main__":
    main()
