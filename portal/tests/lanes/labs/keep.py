"""tests.lanes.labs.keep — what the release before E41 (a2a8009) read, kept as a yardstick.

The rule this guards (E41 review, 3 December 2026): NO RESULT THE LIVE CODE STORED
CORRECTLY MAY BE LOST, DOUBLED OR CHANGED by a change to the lab readers.
tests/lanes/labs/test_e41_labs_keep.py holds today's readers to these records:

  keep/lines.json   text lines -> the line parser's rows. "lines": the reviewer's hand-made
                    lines and this round's, each with the rows the release read ("live");
                    where today's reading differs, today's rows ("now") and the reason
                    ("why", a name from the test's WHY). "digests": a 1-in-23 sample of the
                    reviewer's 102,543 generated one-line rows (`generated` below, from
                    "aliases": the release's table of test names), 8 characters each;
                    "changed": today's digest where it differs.
  keep/cases.json   the synthetic reports of the two lab-reading batteries (keep/files/;
                    photos are read through the model only, so they need no file), each
                    with its answer key ("key") and the replies the REAL model gave for it
                    on 24-25 November ("real"). "live": which parts of each key row the
                    release stored right and how many times it stored the row, with the AI
                    reader down ("down") and with those replies ("real").

Everything here is synthetic (invented person, laboratories and values).

The release's side was made by running this file under the a2a8009 tree, so its answers
and today's come from the same code here:

    cd <a2a8009 tree>
    PYTHONPATH=$PWD PYTHONDONTWRITEBYTECODE=1 python <this file> record-lines IN.json OUT.json
    PYTHONPATH=$PWD PYTHONDONTWRITEBYTECODE=1 python <this file> record-files DIR OUT.json

It is never edited. When a change to the readers is MEANT to read a line differently,
record today's reading and say why (a name added to the test's WHY, with its ruling):

    PYTHONPATH=$PWD PYTHONDONTWRITEBYTECODE=1 python tests/lanes/labs/keep.py accept WHY
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEEP = HERE / "keep"
PURPOSE = "labs.extraction"
STRIDE, PHASE = 23, 7   # the sample of the generated rows: every 23rd, from the 8th


# ------------------------------------------------------------------ text lines -> rows
def read_lines(lines: list[str]) -> list[str]:
    """The line parser alone over one page of text lines; each row as one line of text:
    name | value | unit | range | printed flag | date > test | number | sign | flag |
    critical | held (a doubt of its own, beyond having been read once)."""
    from balm.lanes.labs.engine import parse
    from balm.lanes.labs.engine.agree import single_voter_rows
    from balm.lanes.labs.engine.rows import DocText
    rows, _notes = parse.parse_pages(DocText(pages=[list(lines)], n_pages=1))
    facts = single_voter_rows(rows, sex=None, age_years=None)
    once = {"ai_unavailable_single_voter", "single_voter", "low_confidence"}
    out = []
    for r, f in zip(rows, facts):
        num = "" if f.number is None else repr(float(f.number))
        out.append(" | ".join(str(x) if x is not None else "" for x in (
            r.name_raw, r.value_raw, r.unit_raw, r.range_raw, r.flag_raw, r.collected)) + " > " + " | ".join((
                f.key, num, f.cmp or "", f.flag or "", "critical" if f.critical else "",
                "held" if set(f.confirm_reasons) - once else "")))
    return out


def digest(rows: list[str]) -> str:
    return hashlib.sha1("\n".join(rows).encode()).hexdigest()[:8]


# The printed spelling of a table unit, for a generated row (the reviewer's generator).
_PRINTED_UNIT = {"10*3/uL": "x10E3/uL", "10*6/uL": "x10E6/uL", "10*9/L": "x10^9/L", "[IU]/L": "IU/L",
                 "u[IU]/mL": "uIU/mL", "m[IU]/L": "mIU/L", "m[IU]/mL": "mIU/mL", "mL/min/{1.73_m2}": "mL/min/1.73m2",
                 "/[HPF]": "/HPF", "mm[Hg]": "mmHg", "{ratio}": "ratio", "[degF]": "degF", "Cel": "degC",
                 "/[LPF]": "/LPF"}
_VALUES = ("7.4", "12", "125", "0.8", "61", "4", "1,250", "<0.01", "25", "3")
_WORDS = ("Negative", "Trace", "Positive", "1+", "Not Detected")


def generated(aliases: list[list]) -> list[tuple[str, list[str]]]:
    """The reviewer's generated one-line rows: every name the a2a8009 table knows
    (`aliases`: [test, first unit, name], in the table's order) in each common layout.
    -> [(case id, lines)], 102,543 of them."""
    out: list[tuple[str, list[str]]] = []
    for key, unit, al in aliases:
        pu = _PRINTED_UNIT.get(unit, unit)
        base = f"{key}|{al}"
        for v in _VALUES:
            if pu:
                out.append((f"{base}|L1|{v}", [f"{al} {v} {pu} 3.5-5.1"]))
                out.append((f"{base}|L2|{v}", [f"{al} {v} H 3.5-5.1 {pu}"]))
                out.append((f"{base}|L6|{v}", [f"{al} {v} {pu}"]))
                out.append((f"{base}|L7|{v}", [f"{al}   {v}   {pu}   3.5-5.1   H"]))
                out.append((f"{base}|L9|{v}", [f"{al} {v} {pu} 3.5 - 5.1"]))
                out.append((f"{base}|L10|{v}", [f"{al} {v} L {pu} >39"]))
            out.append((f"{base}|L3|{v}", [f"{al} {v}"]))
            out.append((f"{base}|L8|{v}", [f"{al} {v} 3.5-5.1"]))
        if pu:
            out.append((f"{base}|L4", [f"{al} 1 7.4 {pu} 3.5-5.1"]))
            out.append((f"{base}|L5", [f"{al} 01 112 {pu} 65-99"]))
            out.append((f"{base}|L11", [f"{al} 7.4 {pu} 3.5-5.1 SY"]))
        for q in _WORDS:
            out.append((f"{base}|Q1|{q}", [f"{al} {q}"]))
            out.append((f"{base}|Q2|{q}", [f"{al} {q} Negative"]))
            out.append((f"{base}|Q3|{q}", ["URINALYSIS", f"{al} {q} Negative"]))
        out.append((f"{base}|U1", ["URINALYSIS", f"{al} 7.4 {pu or ''} 3.5-5.1".replace("  ", " ")]))
        out.append((f"{base}|U2", ["URINALYSIS, COMPLETE", f"{al} 12", "BASIC METABOLIC PANEL",
                                   f"{al} 7.4 {pu or ''}".strip()]))
    return out


def sample(aliases: list[list]) -> list[tuple[str, list[str]]]:
    return generated(aliases)[PHASE::STRIDE]


# ------------------------------------------------------------------ a report -> stored results
def wait_job(member, job_id: str, timeout_s: float = 60.0) -> dict:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        last = member.get(f"/api/labs/jobs/{job_id}").json()["data"]
        if last["status"] in ("done", "failed"):
            return last
        time.sleep(0.02)
    return last


def read_file(harness, case: dict, mode: str, placeholder_png: bytes) -> tuple[dict, list[dict]]:
    """Upload a case's report as a fresh member and return (job, stored results). mode
    "down": the AI reader is down (the parser and the table reader alone); "real": the
    model answers with the replies the real model gave for this report."""
    ai = harness.fake_ai
    assert not [s for s in ai.script if s.get("purpose") == PURPOSE], "a reply scripted earlier was not used"
    member = harness.login("member")
    if case["kind"] == "image":
        name, data, mime = Path(case["file"]).stem + ".png", placeholder_png, "image/png"  # the pixels do not matter
    else:
        name, data, mime = case["file"], (KEEP / "files" / case["file"]).read_bytes(), "application/pdf"
    if mode == "real":
        for reply in case["real"]:
            ai.add_script(reply, purpose=PURPOSE)
    else:
        ai.fail_next = True
    try:
        r = member.upload("/api/labs/upload", files=[("files", (name, data, mime))])
        assert r.status_code == 200, r.text
        item = r.json()["data"][0]
        job = wait_job(member, item["job_id"])
    finally:
        ai.fail_next = False
        ai.script[:] = [s for s in ai.script if s.get("purpose") != PURPOSE]
    assert job and job["status"] == "done", job
    facts = member.get(f"/api/labs/reports/{item['report_id']}").json()["data"]["facts"]
    return job, facts


# ------------------------------------------------------------------ the answer key
def _squash(s) -> str:
    return re.sub(r"[^a-z0-9+]+", "", str(s or "").lower())


_SIGNS = {"<": "<", ">": ">", "<=": "<=", ">=": ">=", "≤": "<=", "≥": ">=", "=<": "<=", "=>": ">="}


def _sign(s) -> str:
    m = re.match(r"^\s*(<=|>=|=<|=>|<|>|≤|≥)", str(s or ""))
    return _SIGNS[m.group(1)] if m else ""


def _same_value(e: dict, f: dict) -> bool:
    if e.get("number") is not None:
        n = f.get("number")
        if not isinstance(n, (int, float)) or isinstance(n, bool):
            return False
        return math.isclose(float(n), float(e["number"]), rel_tol=1e-9, abs_tol=1e-9) \
            and _sign(f.get("cmp")) == _sign(e.get("value"))
    want = re.sub(r"\s+", "", str(e.get("value") or "").lower())
    return want in {re.sub(r"\s+", "", str(f.get(k) or "").lower()) for k in ("value_raw", "qual")}


def _name_eq(e: dict, f: dict) -> bool:
    return _squash(f.get("name_raw")) == _squash(e["name"])


def _same_test(e: dict, f: dict) -> bool:
    """The test the key names; a test BALM does not know is itself only under its own name."""
    return f.get("group") == (e.get("group") or "unmapped") and (e.get("group") is not None or _name_eq(e, f))


def _date_ok(e: dict, f: dict) -> bool:
    return (f.get("collected") or None) == (e.get("date") or None)


def _unit_ok(e: dict, f: dict) -> bool:
    return (f.get("unit_ucum") or None) == (e.get("unit") or None)


# the parts of a stored result that can be right or wrong, in the order they are recorded
PARTS = ("stored", "test", "value", "unit", "flag", "date", "critical")


def _assign(key: list[dict], facts: list[dict]) -> list[dict | None]:
    """Each key row -> the stored result that is its read, each result used once (as the
    batteries pair them): the same test, date and value first; then the same test and
    date; then the printed name and date; then the value, date and unit under another
    test; then the value and date; then the test or the name with the value on another
    date."""
    out: list[dict | None] = [None] * len(key)
    taken: set[int] = set()
    passes = (
        lambda e, f: _same_test(e, f) and _date_ok(e, f) and _same_value(e, f),
        lambda e, f: _same_test(e, f) and _date_ok(e, f),
        lambda e, f: _name_eq(e, f) and _date_ok(e, f),
        lambda e, f: _same_value(e, f) and _date_ok(e, f) and _unit_ok(e, f),
        lambda e, f: _same_value(e, f) and _date_ok(e, f),
        lambda e, f: _same_test(e, f) and _same_value(e, f),
        lambda e, f: _name_eq(e, f) and _same_value(e, f),
    )
    for test in passes:
        for i, e in enumerate(key):
            if out[i] is not None:
                continue
            for j, f in enumerate(facts):
                if j not in taken and test(e, f):
                    out[i] = f
                    taken.add(j)
                    break
    return out


def parts_right(e: dict, f: dict | None) -> str:
    """One character for each of PARTS: "1" where the stored result has that part of key
    row `e` right, "0" where it has not (all "0": the row was not stored)."""
    if f is None:
        return "0" * len(PARTS)
    ok = (True, _same_test(e, f), _same_value(e, f), _unit_ok(e, f),
          (f.get("flag") or None) == (e.get("flag") or None), _date_ok(e, f),
          bool(f.get("critical")) == bool(e.get("critical")))
    return "".join("1" if x else "0" for x in ok)


def copies(e: dict, facts: list[dict]) -> int:
    """How many stored results are the printed line of key row `e`: its name or its test,
    with its value, on its date (or undated)."""
    return sum(1 for f in facts
               if (_name_eq(e, f) or (e.get("group") and f.get("group") == e["group"]))
               and _same_value(e, f) and (f.get("collected") or None) in (None, e.get("date") or None))


def judge(key: list[dict], facts: list[dict]) -> dict:
    """{"parts": [for each key row, which parts are stored right], "copies": [for each
    key row, how many stored results are its printed line]}"""
    return {"parts": [parts_right(e, f) for e, f in zip(key, _assign(key, facts))],
            "copies": [copies(e, facts) for e in key]}


def worse(key: list[dict], then: dict, now: dict) -> list[str]:
    """What `now` has lost, changed or doubled of what `then` (the release) had right, in
    words: one line for each key row."""
    out = []
    for e, was, got, n_was, n_got in zip(key, then["parts"], now["parts"], then["copies"], now["copies"]):
        gone = [p for p, a, b in zip(PARTS, was, got) if a == "1" and b != "1"]
        if gone:
            out.append(f"{e['name']} {e['value']}: was right and is not now: {', '.join(gone)}")
        if n_got > max(n_was, 1):
            out.append(f"{e['name']} {e['value']}: stored {n_got} times (the release: {n_was})")
    return out


def modes_of(case: dict) -> list[str]:
    return (["down"] if case["kind"] == "pdf" else []) + (["real"] if case.get("real") else [])


# ------------------------------------------------------------------ recording
def _record_lines(src: str, out: str) -> None:
    """The line cases of `src` ({"aliases", "lines"}) as the tree this runs under reads them."""
    data = json.loads(Path(src).read_text())
    for c in data["lines"]:
        c["rows"] = read_lines(c["lines"])
    data["digests"] = "".join(digest(read_lines(lines)) for _cid, lines in sample(data["aliases"]))
    Path(out).write_text(json.dumps(data))
    print(len(data["lines"]), "hand-made cases;", len(data["digests"]) // 8, "generated rows sampled")


def _record_files(src: str, out: str) -> None:
    """The reports of `src` (cases.json and files/) as the tree this runs under stores them."""
    from balm.lanes.labs import LANE
    from balm.testing import make_harness
    global KEEP
    KEEP = Path(src)
    cases = json.loads((KEEP / "cases.json").read_text())
    png = (HERE / "corpus" / "P-photo-cbc.png").read_bytes()
    harness = make_harness(lanes=[LANE])
    res = {}
    try:
        for case in cases:
            res[case["id"]] = {}
            for mode in modes_of(case):
                job, facts = read_file(harness, case, mode, png)
                res[case["id"]][mode] = {**judge(case["key"], facts), "status": (job.get("result") or {}).get("status"),
                                         "facts": facts}
    finally:
        harness.close()
    Path(out).write_text(json.dumps(res))
    print(len(res), "reports read")


def _accept(why: str) -> None:
    """Record today's reading of every line case that reads differently from the record,
    with the reason `why`. What the release read ("live", "digests") is not touched."""
    path = KEEP / "lines.json"
    data = json.loads(path.read_text())
    n = 0
    for c in data["lines"]:
        rows = read_lines(c["lines"])
        if rows == c.get("now", c["live"]):
            continue
        n += 1
        if rows == c["live"]:
            c.pop("now", None), c.pop("why", None)
        else:
            c["now"], c["why"] = rows, why
    was = data["digests"]
    for k, (_cid, lines) in enumerate(sample(data["aliases"])):
        d = digest(read_lines(lines))
        if d == data["changed"].get(str(k), was[8 * k:8 * k + 8]):
            continue
        n += 1
        data["changed"].pop(str(k), None), data.setdefault("changed_why", {}).pop(str(k), None)
        if d != was[8 * k:8 * k + 8]:
            data["changed"][str(k)] = d
            data.setdefault("changed_why", {})[str(k)] = why
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(n, "readings recorded as", why)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    {"record-lines": _record_lines, "record-files": _record_files, "accept": _accept}[sys.argv[1]](*sys.argv[2:])
