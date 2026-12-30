"""balm.lanes.insights.engine — deterministic + AI-derived views (E11).

Pure library: source adapters over the labs/meds/records lanes' OWN engine
accessors (never their tables directly, never their files), trend statistics,
flag detection, the med/problem co-occurrence table, the encrypted
insights store (runs / flags / AI annotations) and the E1 export builders.
No Starlette, no network, no clock (date-sensitive functions take `now`
from their caller). AI text is ANNOTATION ONLY: every number the page shows
comes from this engine's deterministic computation, never from a model.

Privacy model: only bookkeeping is plaintext — ids, user_id, a flag's
state, the model tag, counts, created/updated/computed_at. Every
human-readable payload — flag evidence, analyte names inside evidence, run
summaries, AI annotation text — is AES-GCM JSON sealed with the owner's UDK
under an AAD binding row id + user id. So are (security review H5,
2026-11-10; balm.lanes.atrest) which lab test a note is about, which rule
raised a flag, and the hash of a run's inputs (an unkeyed digest of the
person's values: for a small record it could be guessed and checked). They
are in `facts_enc`; the test of a note is also a keyed tag (`group_tag`) so
its notes are still found by an index. The old `group_key`, `kind` and
`input_hash` columns stay in the schema, always empty, and the database
refuses a write that fills them. Ownership is enforced in every WHERE
clause: another member's row is a miss (NotFound -> 404), never a 403.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import sqlite3
from datetime import date as _date

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
GROUP_RE = re.compile(r"^[a-z0-9_]{1,64}$")
GROUP_PATH_RE = re.compile(r"^[a-z0-9_:]{1,80}$")

MIN_BASELINE = 3          # prior points needed before sigma logic applies
SIGMA_THRESHOLD = 2.0     # |z| vs the owner's OWN history -> flag
PERSIST_MIN = 2           # consecutive out-of-range points for range_persist
MAX_EXPLAINS_PER_GROUP = 50
LIST_CAP = 1000
TITLE_MAX = 120           # timeline title cap (core timeline contract)

FLAG_KINDS = ("sigma", "range_persist")
BANNER = "AI-generated — verify with your clinician"

SOURCE_LANES = ("labs", "meds", "records")


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class SourceMissing(Exception):
    """A source lane's store is not present (lane not enabled)."""

    def __init__(self, lane: str):
        super().__init__(f"source lane not available: {lane}")
        self.lane = lane


# --------------------------------------------------------- source adapters
# Why Labs holds a value "To check" (labs agree.py, normalize.py). These two
# doubt which test a NAME means, not the number or its unit. Every other
# reason, and one this lane does not know, doubts the value itself.
NAME_DOUBTS = frozenset({"mapping_uncertain", "unmapped_analyte"})


def value_in_doubt(fact, always_held: bool, decimal_comma) -> bool:
    """Is THIS value of Labs still to be checked: its number, its unit, or
    whether it is a result of this test at all (E41)?

    Only such a value is left out of the analysis, the flags and the AI
    prompt. Labs also holds every result of the tests whose name alone does
    not say how they were measured (every eGFR, every plain "LDL", RDW,
    troponin and some thirty more: `always_held`, the test's own entry in
    the Labs table), whoever read or typed them. Those count like any other
    result: left out, such a test lost its chart, its latest value and its
    flags for good.

    `mapping_uncertain` on any other test is a doubt about this one row:
    Labs could not tell which test it is (a urine sodium of 40, a name Labs
    knows only as the blood test, is filed with the blood sodium results
    and marked Very low). It is left out until the person has checked it.

    `low_confidence` beside a doubt about the name is that same doubt (labs
    agree.py caps a read's confidence by the confidence of the name), unless
    the number was written with a decimal comma, the one read Labs lowers
    the confidence of for the number's own sake (labs parse.py). On its own
    it is a hard-to-read print. A value held with no reason given is not
    waved through.
    """
    if not fact.needs_confirm:
        return False
    reasons = set(fact.confirm_reasons or ())
    if not reasons or ("mapping_uncertain" in reasons and not always_held):
        return True
    doubts = reasons - NAME_DOUBTS
    if "low_confidence" in doubts and reasons & NAME_DOUBTS \
            and not decimal_comma.match(str(fact.value_raw or "").strip()):
        doubts.discard("low_confidence")
    return bool(doubts)


def fetch_labs(con, ukey, user_id: str) -> list[dict]:
    """Chronological usable facts from the labs lane's engine accessor.

    Reads through balm.lanes.labs.engine.store.all_facts (their public
    function; E8 respected — no labs_ table is touched by this lane).
    Raises SourceMissing("labs") when the lane (or its tables) is absent.
    """
    try:
        from balm.lanes.labs.engine import analytes as labs_tests
        from balm.lanes.labs.engine import store as labs_store
        from balm.lanes.labs.engine.values import DECIMAL_COMMA_RE
    except ImportError as e:
        raise SourceMissing("labs") from e
    try:
        facts = labs_store.all_facts(con, ukey, user_id)
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            raise SourceMissing("labs") from e
        raise
    out = []
    for sf in facts:
        if sf.confirm_status == "rejected":
            continue
        f = sf.fact
        if f.canonical_value is None:
            continue
        # A printed reference range is only usable in the value's canonical
        # unit space when the report's own unit IS the canonical unit (labs
        # canonicalizes values but keeps the printed range in report units).
        # Otherwise we hide the band rather than draw a wrong one.
        unit_ok = (f.unit_raw or "") == (f.canonical_unit or "")
        converted = bool(f.conv_rule) and f.conv_rule != "identity"
        test = labs_tests.BY_KEY.get(f.key)     # the test's entry in the Labs table
        out.append({
            "fact_id": sf.id,
            "report_id": sf.report_id,
            "group": f.group,
            "name": f.name or f.group,
            "collected": f.collected or "",
            "created": sf.created or "",
            "value": f.canonical_value,
            "unit": f.canonical_unit or f.unit_raw or "",
            "raw_unit": f.unit_raw or "",
            "range_low": f.range_low if unit_ok else None,
            "range_high": f.range_high if unit_ok else None,
            # E41: the report printed a range for this result in the unit it
            # was written in, and the value is shown converted. Its range is
            # not shown beside it, and no other result's range stands for it
            # (6.5 mmol/L, marked High against 3.9-6.1, sat inside another
            # lab's 70-125 mg/dL). A table range, or a unit only spelled
            # another way, is not a printed range in another unit.
            "range_other_unit": bool(
                converted and not unit_ok and f.range_source == "report"
                and (f.range_low is not None or f.range_high is not None)),
            "flag": f.flag,
            "panel": f.panel or "",
            # E41: a value Labs holds as "To check" for its own sake (two
            # reads differ, hard to read, read once, a unit that does not fit,
            # a row Labs could not tell the test of) is shown marked, never
            # analysed or sent to the AI as a settled result. A result of a
            # test Labs always holds for its name is not such a value.
            "needs_confirm": value_in_doubt(
                f, bool(test is not None and test.needs_confirm), DECIMAL_COMMA_RE),
            # E41: as it was written, for the AI prompt (a converted value is
            # quoted rounded beside it; a "<0.1" keeps its sign)
            "value_raw": f.value_raw or "",
            "cmp": f.cmp or "",
            "converted": converted,
        })
    out.sort(key=lambda r: (r["collected"], r["created"], r["fact_id"]))
    return out


def fetch_meds(con, ukey, user_id: str) -> list[dict]:
    """All meds via the meds lane's engine Store (their public class)."""
    try:
        from balm.lanes.meds import engine as meds_engine
    except ImportError as e:
        raise SourceMissing("meds") from e
    try:
        rows = meds_engine.Store(user_id, con, ukey).list("all")
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            raise SourceMissing("meds") from e
        raise
    out = []
    for r in rows:
        # a medicine restarted after a stop was taken in periods: each is a
        # window of its own, so the gap between them never reads as taken
        # (ERRATA E41). An earlier window is marked `earlier` and carries the
        # medicine's own `active`: it is the same medicine, still taken when
        # the medicine is, and not one more medicine (count_meds).
        for e in r.get("earlier") or []:
            out.append({"name": r["name"], "code": r["code"], "active": r["active"],
                        "start_day": e.get("start_day"), "end_day": e.get("end_day"),
                        "earlier": True})
        out.append({"name": r["name"], "code": r["code"], "active": r["active"],
                    "start_day": r["start_day"], "end_day": r["end_day"]})
    return out


def count_meds(meds: list[dict]) -> int:
    """How many medicines the windows of fetch_meds are: an earlier period of
    a restarted medicine is a window of its own, not a medicine of its own."""
    return sum(1 for m in meds if not m.get("earlier"))


def fetch_problems(con, ukey, user_id: str) -> list[dict]:
    """Problem-list items via the records lane's engine Store."""
    try:
        from balm.lanes.records import engine as records_engine
    except ImportError as e:
        raise SourceMissing("records") from e
    try:
        rows = records_engine.Store(user_id, con, ukey).list(kind="problem")
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            raise SourceMissing("records") from e
        raise
    return [{"code": r["code"], "display": r["display"],
             "status": r["status"], "effective_dt": r["effective_dt"] or "",
             "created": r["created"] or ""}
            for r in rows]


def fetch_sources(con, ukey, user_id: str) -> tuple[dict, dict]:
    """All three sources; missing lanes degrade per-lane, never raise."""
    labs: list[dict] = []
    meds: list[dict] = []
    problems: list[dict] = []
    missing: list[str] = []
    try:
        labs = fetch_labs(con, ukey, user_id)
    except SourceMissing:
        missing.append("labs")
    try:
        meds = fetch_meds(con, ukey, user_id)
    except SourceMissing:
        missing.append("meds")
    try:
        problems = fetch_problems(con, ukey, user_id)
    except SourceMissing:
        missing.append("records")
    return ({"labs": labs, "meds": meds, "problems": problems},
            {"missing": missing})


# ------------------------------------------------------------ input hash
def _num(v: float) -> float:
    """Stable float repr for hashing (float noise never flips a hash)."""
    return round(float(v), 6)


def input_hash(sources: dict) -> str:
    """sha256 over the canonical inputs — the staleness anchor.

    Only values that can change a deterministic result are hashed:
    lab (group, collected, value, unit, range), med identity + window,
    problem identity + date + status. Ids and display names are excluded
    (renaming a med must not mark flags stale; changing its dates must).
    A lab value still to be checked changes no result (E41), so it is left
    out: confirming it in Labs changes the hash, and a record with nothing
    to check hashes as it did before.
    """
    labs = sorted((f["group"], f["collected"], _num(f["value"]),
                   f["unit"], _num(f["range_low"]) if f["range_low"] is not None else None,
                   _num(f["range_high"]) if f["range_high"] is not None else None)
                  for f in checked(sources["labs"]))
    meds = sorted((m["name"].strip().lower(), m["code"], m["active"],
                   m["start_day"] or "", m["end_day"] or "")  # "" = start not known
                  for m in sources["meds"])
    problems = sorted((p["code"], p["display"].strip().lower(),
                       p["status"], p["effective_dt"])
                      for p in sources["problems"])
    canon = json.dumps({"labs": labs, "meds": meds, "problems": problems},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# -------------------------------------------------------------- statistics
def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def sample_std(xs: list[float]) -> float:
    """ddof=1 sample standard deviation; 0.0 for a single point."""
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def checked(points: list[dict]) -> list[dict]:
    """The results an analysis, a flag and an AI prompt may use: every one
    but those Labs still holds as "To check" for their own sake (E41,
    `value_in_doubt`). The chart's table lists all of them, the unchecked
    ones marked."""
    return [p for p in points if not p.get("needs_confirm")]


def series_by_analyte(labs: list[dict]) -> dict[str, dict]:
    """Group facts into per-analyte chronological series (pure)."""
    out: dict[str, dict] = {}
    for f in labs:
        s = out.setdefault(f["group"], {
            "group": f["group"], "name": f["name"], "unit": f["unit"],
            "points": []})
        s["points"].append(f)
    for s in out.values():
        s["points"].sort(key=lambda r: (r["collected"], r["created"],
                                        r["fact_id"]))
        # the trend is named and unitised by its newest checked result: a
        # value still to be checked can be in a unit Labs could not convert
        # ("8.4 mg/dL" hemoglobin) and would relabel every other result
        for p in checked(s["points"]) or s["points"]:
            if p["name"]:
                s["name"] = p["name"]
            if p["unit"]:
                s["unit"] = p["unit"]
    return out


def _unit_suffix(series: dict) -> str:
    unit = str(series.get("unit") or "").strip()
    return f" {unit}" if unit else ""


def _out_of_range(p: dict) -> str | None:
    """'H' / 'L' from the labs lane's own flag (unit-correct in report
    space — never recomputed here against canonical values)."""
    fl = p.get("flag")
    if fl in ("H", "HH"):
        return "H"
    if fl in ("L", "LL"):
        return "L"
    return None


def analyze_series(series: dict) -> dict:
    """Deterministic per-analyte stats + flag detection vs OWN history.

    sigma: the LATEST point deviates from the mean of the prior
    MIN_BASELINE+ points by more than SIGMA_THRESHOLD sample standard
    deviations (ddof=1) of those prior points.
    range_persist: the last PERSIST_MIN consecutive points are all outside
    the reference range in the SAME direction after >=1 earlier in-range
    point.

    E41: only checked results count (`checked`): `n` is every result on
    file, `to_check` how many Labs still holds as "To check" for their
    own sake, and `latest`, `range`, the baseline and the flags come
    from the checked ones. `range` is the one range EVERY checked result was
    given. When they were given different ones (two labs), or when some
    have a range and others have none here (none printed, or their own
    printed in another unit: `range_other_unit`), it is None and
    `ranges_differ` is true: lowest low to highest high is a range no lab
    printed, one result's range is not the range of the others, and results
    their own lab marked High sat inside it.
    """
    every = series["points"]
    pts = checked(every)
    stats: dict = {
        "group": series["group"], "name": series["name"],
        "unit": series["unit"], "n": len(every),
        "to_check": len(every) - len(pts),
        "latest": None, "range": None, "ranges_differ": False,
        "baseline_mean": None, "baseline_sd": None, "z": None,
    }
    if pts:
        last = pts[-1]
        stats["latest"] = {"date": last["collected"], "value": last["value"],
                           "flag": last["flag"]}
        ranges: dict = {}
        bare = 0    # results with no range here: none printed, or printed in another unit
        for p in pts:
            lo, hi = p["range_low"], p["range_high"]
            if lo is None and hi is None:
                bare += 1
                continue
            key = (None if lo is None else _num(lo), None if hi is None else _num(hi))
            ranges.setdefault(key, [lo, hi])
        if len(ranges) == 1 and not bare:
            stats["range"] = next(iter(ranges.values()))
        stats["ranges_differ"] = len(ranges) > 1 or bool(ranges and bare)
    flags: list[dict] = []
    if len(pts) >= MIN_BASELINE + 1:
        prior = [p["value"] for p in pts[:-1]]
        m, sd = mean(prior), sample_std(prior)
        stats["baseline_mean"] = round(m, 6)
        stats["baseline_sd"] = round(sd, 6)
        last = pts[-1]
        if sd > 0:
            z = (last["value"] - m) / sd
            stats["z"] = round(z, 4)
            if abs(z) > SIGMA_THRESHOLD:
                direction = "up" if z > 0 else "down"
                flags.append({
                    "kind": "sigma",
                    "group": series["group"],
                    "name": series["name"],
                    "opened_at": last["collected"],
                    "evidence": {
                        "value": last["value"], "unit": series["unit"],
                        "date": last["collected"], "direction": direction,
                        "z": round(z, 2), "baseline_mean": round(m, 4),
                        "baseline_sd": round(sd, 4),
                        "baseline_n": len(prior),
                        "threshold": SIGMA_THRESHOLD,
                    },
                    # plain words: no sigma / z= / n= shorthand reaches a person
                    "message": (f"{series['name']} is much "
                                f"{'higher' if z > 0 else 'lower'} than your own "
                                f"history: {last['value']:g}{_unit_suffix(series)} "
                                f"against a usual {m:.4g}{_unit_suffix(series)} "
                                f"(from {len(prior)} earlier results)."),
                })
    # persistent out-of-range (same direction, trailing window)
    if len(pts) >= PERSIST_MIN + 1:
        dirs = [_out_of_range(p) for p in pts]
        tail = dirs[-PERSIST_MIN:]
        if tail and all(d == tail[0] and d is not None for d in tail):
            if any(d is None for d in dirs[:-PERSIST_MIN]):
                last = pts[-1]
                flags.append({
                    "kind": "range_persist",
                    "group": series["group"],
                    "name": series["name"],
                    "opened_at": last["collected"],
                    "evidence": {
                        "value": last["value"], "unit": series["unit"],
                        "date": last["collected"], "direction": tail[0],
                        "range_low": last["range_low"],
                        "range_high": last["range_high"],
                        "consecutive": PERSIST_MIN,
                    },
                    "message": (f"{series['name']} has been "
                                f"{'above' if tail[0] == 'H' else 'below'} the "
                                f"reference range for the last "
                                f"{PERSIST_MIN} results."),
                })
    stats["flags"] = flags
    return stats


def analyze(sources: dict) -> dict:
    """Full deterministic analysis over the owner's current data."""
    per = {}
    flags: list[dict] = []
    for group, series in sorted(series_by_analyte(sources["labs"]).items()):
        st = analyze_series(series)
        per[group] = st
        flags.extend(st["flags"])
    order = {"sigma": 0, "range_persist": 1}
    flags.sort(key=lambda f: (order.get(f["kind"], 9), f["group"]))
    return {"analytes": per, "flags": flags,
            "cooccurrence": cooccurrence(sources["meds"],
                                         sources["problems"])}


# ------------------------------------------------------ co-occurrence
def cooccurrence(meds: list[dict], problems: list[dict]) -> list[dict]:
    """Med x problem co-occurrence: problems dated inside a med's window.

    Window = [start_day, end_day or open]. Date-string comparison
    (both sides are ISO dates). Deterministic; rows sorted by med then
    problem date. Purely descriptive — co-occurrence is NOT causality and
    the page says so.
    """
    rows: list[dict] = []
    probs = sorted(problems, key=lambda p: (p["effective_dt"], p["code"]))
    # a medicine whose start is not known has no window: it makes no row
    for m in sorted(meds, key=lambda m: (m["start_day"] or "", m["name"])):
        start = m["start_day"] or ""
        end = m["end_day"] or ""
        for p in probs:
            pd = p["effective_dt"] or p["created"][:10]
            if not pd or not start:
                continue
            if start <= pd and (not end or pd <= end):
                rows.append({
                    "med": m["name"], "code": m["code"],
                    "active": m["active"],
                    "med_from": start, "med_to": end or None,
                    "problem": p["display"], "problem_code": p["code"],
                    "problem_status": p["status"], "problem_date": pd,
                })
    return rows


# ------------------------------------------------------------- validators
def check_group(v) -> str:
    if not isinstance(v, str):
        raise BadParam("group must be a string")
    g = v.strip()
    if not GROUP_PATH_RE.fullmatch(g):
        raise BadParam("group charset is [a-z0-9_:], <=80")
    return g


def check_state(v) -> str:
    if v not in ("open", "resolved"):
        raise BadParam("state must be open|resolved")
    return v


# ----------------------------------------------------------- flag dedup
def flag_key(f: dict) -> str:
    """Identity of a deterministic flag across runs (dedup/reconcile)."""
    ev = f["evidence"]
    return f"{f['kind']}:{f['group']}:{f['opened_at']}:{_num(ev['value'])}"


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All insights storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind every row to its owner
    def _aad_run(self, rid: str) -> str:
        return f"insights:run:{self.uid}:{rid}"

    def _aad_flag(self, fid: str) -> str:
        return f"insights:flag:{self.uid}:{fid}"

    def _aad_explain(self, xid: str) -> str:
        return f"insights:explain:{self.uid}:{xid}"

    # ---- sealed facts (the input_hash / kind / group_key columns stay empty)
    def _seal(self, table: str, row_id: str, facts: dict) -> bytes:
        return atrest.seal(self.ukey, "insights", table, self.uid, row_id, facts)

    def _facts(self, table: str, row) -> dict:
        return atrest.open_facts(self.ukey, "insights", table, self.uid,
                                 row["id"], row["facts_enc"])

    def _group_tag(self, group: str, *, create: bool):
        """The tag one test's notes carry (None on a read when the person
        has no tagged note at all: a read never makes the key)."""
        key = atrest.index_key(self.con, self.ukey, self.uid, "insights",
                               create=create)
        return atrest.tag(key, "group", group) if key else None

    # ---- runs
    def save_run(self, ih: str, flags: list[dict], sources_meta: dict,
                 now: str) -> tuple[dict, list[dict]]:
        """Persist a run row + its flag rows; returns (run, flag rows)."""
        rid = _new_id()
        payload = {"input_hash": ih, "n_flags": len(flags),
                   "sources": sources_meta,
                   "flags": [f["message"] for f in flags][:20]}
        blob = self.ukey.seal_json(payload, self._aad_run(rid))
        created: list[dict] = []
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO insights_runs(id, user_id, computed_at,"
                " input_hash, n_flags, payload_enc, facts_enc)"
                " VALUES(?,?,?,'',?,?,?)",
                (rid, self.uid, now, len(flags), blob,
                 self._seal("runs", rid, {"input_hash": ih})))
            for f in flags:
                fid = _new_id()
                fp = {**f, "input_hash": ih, "computed_at": now,
                      "run_id": rid, "dedup": flag_key(f)}
                fb = self.ukey.seal_json(fp, self._aad_flag(fid))
                self.con.execute(
                    "INSERT INTO insights_flags(id, user_id, kind, state,"
                    " created, updated, payload_enc, facts_enc)"
                    " VALUES(?,?,'',?,?,?,?,?)",
                    (fid, self.uid, "open", now, now, fb,
                     self._seal("flags", fid, {"kind": f["kind"]})))
                created.append({"id": fid, "kind": f["kind"],
                                "group": f["group"],
                                "message": f["message"],
                                "opened_at": f.get("opened_at")})
        run = {"id": rid, "computed_at": now, "input_hash": ih,
               "n_flags": len(flags), "sources": sources_meta}
        return run, created

    def latest_run(self) -> dict | None:
        row = self.con.execute(
            "SELECT * FROM insights_runs WHERE user_id=?"
            " ORDER BY computed_at DESC, rowid DESC LIMIT 1",
            (self.uid,)).fetchone()
        if row is None:
            return None
        payload = self.ukey.open_json(row["payload_enc"],
                                      self._aad_run(row["id"]))
        return {"id": row["id"], "computed_at": row["computed_at"],
                "input_hash": self._facts("runs", row)["input_hash"],
                "n_flags": row["n_flags"],
                "sources": payload.get("sources", {})}

    # ---- flags
    def _decrypt_flag(self, row) -> dict:
        payload = self.ukey.open_json(row["payload_enc"],
                                      self._aad_flag(row["id"]))
        return {"id": row["id"], "kind": self._facts("flags", row)["kind"],
                "state": row["state"], "created": row["created"],
                "updated": row["updated"], **payload}

    def list_flags(self, state: str | None = None) -> list[dict]:
        if state is not None:
            state = check_state(state)
            rows = self.con.execute(
                "SELECT * FROM insights_flags WHERE user_id=? AND state=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, state, LIST_CAP)).fetchall()
        else:
            rows = self.con.execute(
                "SELECT * FROM insights_flags WHERE user_id=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, LIST_CAP)).fetchall()
        return [self._decrypt_flag(r) for r in rows]

    def get_flag(self, flag_id: str) -> dict:
        row = self.con.execute(
            "SELECT * FROM insights_flags WHERE id=? AND user_id=?",
            (flag_id, self.uid)).fetchone()
        if row is None:
            raise NotFound("no such flag")
        return self._decrypt_flag(row)

    def open_flag_keys(self) -> set[str]:
        """Dedup keys of currently-open flags (decrypted properly)."""
        return {f["dedup"] for f in self.list_flags(state="open")}

    def set_flag_state(self, flag_id: str, state: str) -> dict:
        state = check_state(state)
        row = self.con.execute(
            "SELECT id FROM insights_flags WHERE id=? AND user_id=?",
            (flag_id, self.uid)).fetchone()
        if row is None:
            raise NotFound("no such flag")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE insights_flags SET state=?, updated=?"
                " WHERE id=? AND user_id=?",
                (state, db_mod.now_iso(), flag_id, self.uid))
            if cur.rowcount != 1:
                raise NotFound("no such flag")
        return self.get_flag(flag_id)

    def autoresolve_gone(self, keep_keys: set[str], now: str) -> int:
        """Resolve open deterministic flags whose dedup key vanished."""
        rows = self.con.execute(
            "SELECT id, payload_enc FROM insights_flags"
            " WHERE user_id=? AND state='open'", (self.uid,)).fetchall()
        n = 0
        for r in rows:
            payload = self.ukey.open_json(r["payload_enc"],
                                          self._aad_flag(r["id"]))
            if payload.get("dedup") not in keep_keys:
                with db_mod.tx(self.con):
                    require_active_user(self.uid, self.con)
                    self.con.execute(
                        "UPDATE insights_flags SET state='resolved', updated=?"
                        " WHERE id=? AND user_id=? AND state='open'",
                        (now, r["id"], self.uid))
                n += 1
        return n

    def counts(self) -> dict:
        r = self.con.execute(
            "SELECT COUNT(*) AS n FROM insights_flags"
            " WHERE user_id=? AND state='open'", (self.uid,)).fetchone()
        return {"open_flags": r["n"]}

    # ---- AI annotations (encrypted; banner is part of the payload)
    def save_explain(self, group: str, text: str, model: str, ih: str,
                     series_hash: str, n_points: int, now: str,
                     dropped: list | None = None) -> dict:
        """Store one AI note. An analyte keeps MAX_EXPLAINS_PER_GROUP notes:
        when it is full the oldest is dropped to make room, and its id is
        appended to `dropped` so the caller can take the note's timeline
        entry down with it (routes.explain)."""
        xid = _new_id()
        payload = {"group": group, "text": text, "banner": BANNER,
                   "input_hash": ih, "series_hash": series_hash,
                   "n_points": n_points,
                   "disclaimer": BANNER}
        blob = self.ukey.seal_json(payload, self._aad_explain(xid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            tag = self._group_tag(group, create=True)
            n = self.con.execute(
                "SELECT COUNT(*) AS n FROM insights_explains"
                " WHERE user_id=? AND group_tag=?", (self.uid, tag)
            ).fetchone()["n"]
            if n >= MAX_EXPLAINS_PER_GROUP:
                old = self.con.execute(
                    "SELECT id FROM insights_explains WHERE user_id=? AND"
                    " group_tag=? ORDER BY created ASC, id ASC LIMIT 1",
                    (self.uid, tag)).fetchone()
                self.con.execute(
                    "DELETE FROM insights_explains WHERE id=? AND user_id=?",
                    (old["id"], self.uid))
                if dropped is not None:
                    dropped.append(old["id"])
            self.con.execute(
                "INSERT INTO insights_explains(id, user_id, group_key,"
                " model, created, payload_enc, facts_enc, group_tag)"
                " VALUES(?,?,'',?,?,?,?,?)",
                (xid, self.uid, model, now, blob,
                 self._seal("explains", xid, {"group": group}), tag))
        return {"id": xid, "group": group, "model": model, "created": now,
                "text": text, "banner": BANNER, "input_hash": ih,
                "series_hash": series_hash, "n_points": n_points}

    def list_explain_groups(self) -> list[str]:
        # as SELECT DISTINCT group_key ... ORDER BY group_key did: the tests
        # are sealed, so every note's is opened (an analyte keeps a few notes)
        rows = self.con.execute(
            "SELECT id, facts_enc FROM insights_explains WHERE user_id=?",
            (self.uid,)).fetchall()
        return sorted({self._facts("explains", r)["group"] for r in rows})

    def list_explains(self, group: str) -> list[dict]:
        tag = self._group_tag(group, create=False)
        if tag is None:
            return []
        rows = self.con.execute(
            "SELECT * FROM insights_explains WHERE user_id=? AND group_tag=?"
            " ORDER BY created DESC, id DESC LIMIT ?",
            (self.uid, tag, MAX_EXPLAINS_PER_GROUP)).fetchall()
        out = []
        for r in rows:
            payload = self.ukey.open_json(r["payload_enc"],
                                          self._aad_explain(r["id"]))
            out.append({"id": r["id"], "group": self._facts("explains", r)["group"],
                        "model": r["model"], "created": r["created"],
                        **payload})
        return out

    def delete_explain(self, xid: str) -> dict:
        """Remove one of the member's AI notes (E41: a note can quote a value
        that was corrected or deleted since). Another member's note, or an
        unknown id, is a miss."""
        row = self.con.execute(
            "SELECT id, facts_enc FROM insights_explains WHERE id=? AND user_id=?",
            (xid, self.uid)).fetchone()
        if row is None:
            raise NotFound("no such note")
        group = self._facts("explains", row)["group"]
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM insights_explains WHERE id=? AND user_id=?",
                (xid, self.uid))
            if cur.rowcount != 1:
                raise NotFound("no such note")
        return {"id": xid, "group": group}


# ------------------------------------------------------ export builders
def build_flags_json(flags: list[dict], runs: list[dict]) -> bytes:
    out = {
        "flags": [{k: v for k, v in f.items() if k != "run_id"}
                  for f in flags],
        "runs": runs,
        "note": ("Deterministic insights — computed from your own stored "
                 "data; not a diagnosis."),
    }
    return json.dumps(out, indent=2, ensure_ascii=True,
                      sort_keys=True).encode("utf-8")


def build_explains_json(explains: list[dict]) -> bytes:
    return json.dumps(explains, indent=2, ensure_ascii=True,
                      sort_keys=True).encode("utf-8")


def series_hash(stats_points: list[dict]) -> str:
    """Hash of exactly the data shown to the AI / on the chart. The explain
    route hashes the checked results it sends (E41); a saved note whose hash
    is not the current one was written about results that changed since."""
    canon = json.dumps(
        [[p["collected"], _num(p["value"]), p["unit"]] for p in stats_points],
        separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def series_hashes(labs: list[dict]) -> dict[str, str]:
    """The series_hash a note written now would carry, per analyte (E41)."""
    return {g: series_hash(checked(s["points"]))
            for g, s in series_by_analyte(labs).items()}


def mark_stale(notes: list[dict], current: dict[str, str]) -> list[dict]:
    """Each note with `stale`: written about results that have changed
    since, or that are no longer there at all (E41)."""
    for n in notes:
        n["stale"] = n.get("series_hash") != current.get(n.get("group"))
    return notes


def timeline_title_run(n_new: int, n_open: int) -> str:
    if n_new > 0:
        t = f"Insights run: {n_new} new flag{'s' if n_new != 1 else ''}"
    else:
        t = "Insights run: no new flags"
    return t[:TITLE_MAX]


def timeline_title_explain(name: str) -> str:
    return f"AI trend note: {name}"[:TITLE_MAX]


def check_real_date(d: str) -> bool:
    try:
        _date.fromisoformat(d)
        return True
    except ValueError:
        return False


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE insights_runs(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       computed_at TEXT NOT NULL,
       input_hash TEXT NOT NULL,
       n_flags INTEGER NOT NULL,
       payload_enc BLOB NOT NULL)"""),
    (2, """
     CREATE INDEX insights_runs_by_user
       ON insights_runs(user_id, computed_at DESC, id DESC)"""),
    (3, """
     CREATE TABLE insights_flags(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       kind TEXT NOT NULL,
       state TEXT NOT NULL DEFAULT 'open',
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       payload_enc BLOB NOT NULL)"""),
    (4, """
     CREATE INDEX insights_flags_by_state
       ON insights_flags(user_id, state, kind)"""),
    (5, """
     CREATE TABLE insights_explains(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       group_key TEXT NOT NULL,
       model TEXT NOT NULL,
       created TEXT NOT NULL,
       payload_enc BLOB NOT NULL)"""),
    (6, """
     CREATE INDEX insights_explains_by_group
       ON insights_explains(user_id, group_key, created DESC)"""),
    # Security review H5 (2026-11-10): the lab test a note is about, the rule
    # behind a flag and the hash of a run's inputs are sealed (facts_enc),
    # with a keyed tag for the test. The triggers refuse a write that fills
    # an old plain column or leaves the sealed one out. Rows from before are
    # converted at start-up (migrate_at_rest).
    (7, atrest.secrets_sql("insights")),
    (8, """
     ALTER TABLE insights_runs ADD COLUMN facts_enc BLOB;
     ALTER TABLE insights_flags ADD COLUMN facts_enc BLOB;
     ALTER TABLE insights_explains ADD COLUMN facts_enc BLOB;
     ALTER TABLE insights_explains ADD COLUMN group_tag BLOB;
     CREATE INDEX insights_explains_by_tag
       ON insights_explains(user_id, group_tag, created DESC);
     """),
    (9, """
     CREATE TRIGGER insights_sealed_runs_insert BEFORE INSERT ON insights_runs
     WHEN NEW.facts_enc IS NULL OR NEW.input_hash<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     CREATE TRIGGER insights_sealed_runs_update BEFORE UPDATE ON insights_runs
     WHEN NEW.facts_enc IS NULL OR NEW.input_hash<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     CREATE TRIGGER insights_sealed_flags_insert BEFORE INSERT ON insights_flags
     WHEN NEW.facts_enc IS NULL OR NEW.kind<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     CREATE TRIGGER insights_sealed_flags_update BEFORE UPDATE ON insights_flags
     WHEN NEW.facts_enc IS NULL OR NEW.kind<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     CREATE TRIGGER insights_sealed_explains_insert BEFORE INSERT ON insights_explains
     WHEN NEW.facts_enc IS NULL OR NEW.group_tag IS NULL OR NEW.group_key<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     CREATE TRIGGER insights_sealed_explains_update BEFORE UPDATE ON insights_explains
     WHEN NEW.facts_enc IS NULL OR NEW.group_tag IS NULL OR NEW.group_key<>''
     BEGIN SELECT RAISE(ABORT, 'insights_sealed_required'); END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_run(con, row, ukey) -> None:
    con.execute(
        "UPDATE insights_runs SET facts_enc=?, input_hash='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "insights", "runs", row["user_id"], row["id"],
                     {"input_hash": row["input_hash"]}), row["id"], row["user_id"]))


def _convert_flag(con, row, ukey) -> None:
    con.execute(
        "UPDATE insights_flags SET facts_enc=?, kind='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "insights", "flags", row["user_id"], row["id"],
                     {"kind": row["kind"]}), row["id"], row["user_id"]))


def _convert_explain(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "insights", active_only=False)
    con.execute(
        "UPDATE insights_explains SET facts_enc=?, group_tag=?, group_key=''"
        " WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "insights", "explains", uid, row["id"],
                     {"group": row["group_key"]}),
         atrest.tag(key, "group", row["group_key"]), row["id"], uid))


AT_REST_STEPS = (
    atrest.Step("insights_runs", "facts_enc IS NULL", _convert_run),
    atrest.Step("insights_flags", "facts_enc IS NULL", _convert_flag),
    atrest.Step("insights_explains", "facts_enc IS NULL", _convert_explain),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal what rows written before version 8 hold in
    plain columns. Returns how many rows were converted (0 on later starts)."""
    return atrest.backfill("insights", AT_REST_STEPS)
