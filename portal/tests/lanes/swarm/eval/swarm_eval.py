#!/usr/bin/env python3
"""Swarm evaluation: synthetic cases with known answers, one set of mechanics against another.

  arm    run the cases through ONE source tree's in-process app against the real gate
  score  have the reasoning model judge the saved answers against the answer keys
  table  print the comparison

The cases and their answer keys are in cases.py (synthetic data only). An "arm"
is a source tree: the released mechanics are a copy of the released commit
(`git archive <commit> balm | tar -x -C <dir>`), the new mechanics are this
working tree (or a copy of it, so that edits made during a long run are not
picked up half way). Both arms get the same records through the lanes' own
routes, the same question, the same gate and the same judge.

    PY=.venv/bin/python; E=tests/lanes/swarm/eval/swarm_eval.py
    $PY $E arm   --tree /tmp/old-tree --label old --env-file eval.env --out old.json
    $PY $E arm   --tree .             --label new --env-file eval.env --out new.json
    $PY $E score --tree . --env-file eval.env --runs old.json new.json --out scores.json
    $PY $E table --scores scores.json

The env file is a private file outside the repository with the portal's own
variable names: BALM_AI_BASE, BALM_AI_KEY_FILE, BALM_AI_ALLOWLIST (and any
BALM_SWARM_* / BALM_AI_* limit a run should use). The data directory and master
key are temporary and removed afterwards. No literature service is used: the
evaluation accounts do not allow the literature consent, so the literature
scout sits out in both arms.

Parallel calls: the released mechanics make one model call at a time per run,
the new ones at most BALM_SWARM_PARALLEL_* per model. `--concurrent N` runs N
cases at once inside one process; keep (cases at once) x (calls per run) within
what the gate's operator allows. The app has two job workers, so a third case
asked for at once waits in the job queue until one of the first two ends; the
table times each review by its own clock, not by that wait.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases as cases_mod  # noqa: E402

RUN_TIMEOUT_S = 5400.0
# What the judge reads of a run: the answer a person sees first, in both arms.
ANSWER_KEYS = ("text", "points", "questions", "gaps")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def read_env_file(path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not _ENV_NAME.match(name):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


# ================================================================ instance
class Instance:
    """One tree's app on a temporary data directory, with the real gate behind it."""

    def __init__(self, tree: str, env_file: str, lanes: tuple[str, ...]):
        self.tree = str(Path(tree).resolve())
        if not (Path(self.tree) / "balm" / "core" / "web.py").is_file():
            raise SystemExit(f"no balm package under {self.tree}")
        sys.path.insert(0, self.tree)
        self.tmp = Path(tempfile.mkdtemp(prefix="balm-swarm-eval-"))
        self.tmp.chmod(0o700)
        from balm.core.config import ENV_DEFAULTS, Settings

        import balm  # noqa: PLC0415
        if not str(Path(balm.__file__).resolve()).startswith(self.tree):
            raise SystemExit("the balm package did not load from --tree")
        values = read_env_file(env_file)
        data = self.tmp / "data"
        data.mkdir(mode=0o700)
        key = self.tmp / "master.key"
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "wb") as stream:
            stream.write(secrets.token_bytes(32))
        for name in [n for n in os.environ if n.startswith("BALM_")]:
            del os.environ[name]
        known = {name for name, _default in ENV_DEFAULTS}
        self.ignored = sorted(n for n in values if n.startswith("BALM_") and n not in known)
        for name in known & set(values):
            os.environ[name] = values[name]
        os.environ.update(BALM_DATA_DIR=str(data), BALM_MASTER_KEY_FILE=str(key), BALM_ANCHOR_MODE="prepare",
                          BALM_LIT_BASE="")
        os.environ.setdefault("BALM_PUBLIC_ORIGIN", "https://swarm-eval.example.test")
        self.settings = Settings.from_env()
        self.lane_ids = lanes
        self.app = None
        self.client = None

    def start(self) -> None:
        from starlette.testclient import TestClient
        from balm.core.web import create_app

        lanes = [__import__(f"balm.lanes.{lane_id}", fromlist=["LANE"]).LANE for lane_id in self.lane_ids]
        self.app = create_app(self.settings, lanes=lanes)
        self.client = TestClient(self.app, base_url=self.settings.public_origin, raise_server_exceptions=False)
        self.client.__enter__()

    def stop(self) -> None:
        from balm.core import db, jobs

        try:
            if self.client is not None:
                self.client.__exit__(None, None, None)
        except BaseException:  # noqa: BLE001 — a worker still inside a model call
            pass
        try:
            if jobs.operational_snapshot()["live_workers"] == 0:
                db.close_all()
        except BaseException:  # noqa: BLE001
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def account(self, label: str) -> "Account":
        return Account(self, label)


class Account:
    """A synthetic person: every consent except literature and the web lookup."""

    def __init__(self, inst: Instance, label: str):
        from starlette.testclient import TestClient
        from balm.core import auth, consent, db, sessions

        self.inst = inst
        user = auth._create_user(f"eval-{label}-{secrets.token_hex(4)}@example.test", "member",
                                 "Synthetic Evaluation Person", secrets.token_urlsafe(24))
        self.uid = user["id"]
        con = db.get_db()
        with db.tx(con):
            con.execute("UPDATE users SET totp_enrolled=1 WHERE id=?", (self.uid,))
        for scope in consent.SCOPES:
            consent.set_consent(self.uid, scope, scope in ("store", "ai_processing", "swarm"), actor_id=self.uid)
        session = sessions.create(self.uid, idle_s=inst.settings.session_idle_s, abs_s=inst.settings.session_abs_s)
        self.headers = {"Cookie": f"__Host-balm_s={session['id']}", "X-BALM-CSRF": session["csrf"],
                        "Origin": inst.settings.public_origin}
        # a client of its own: cases may run on several threads at once
        self.client = TestClient(inst.app, base_url=inst.settings.public_origin, raise_server_exceptions=False)

    def get(self, path: str) -> dict:
        return self._data(self.client.get(path, headers=self.headers), path)

    def post(self, path: str, body: dict) -> dict:
        return self._data(self.client.post(path, json=body, headers=self.headers), path)

    @staticmethod
    def _data(response, path: str) -> dict:
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400 or not isinstance(body, dict):
            raise RuntimeError(f"{path} answered {response.status_code}: {str(body)[:300]}")
        return body.get("data", body)

    # ----------------------------------------------------------- records
    def seed(self, case: dict) -> list[str]:
        """Enter the case's records through the lanes' own routes; -> timeline ids."""
        for rec in case["records"]:
            body = {k: v for k, v in rec.items() if k != "type"}
            if rec["type"] == "visit":
                self.post("/api/visit/visits", body)
            elif rec["type"] == "labs":
                self.post("/api/labs/manual", body)
            elif rec["type"] == "med":
                self.post("/api/meds/meds", body)
            elif rec["type"] == "problem":
                self.post("/api/records/items", body)
            else:
                raise ValueError(rec["type"])
        events = self.get("/api/swarm/records?limit=500")["events"]
        return [str(e["id"]) for e in events]

    def tokens(self) -> dict:
        """What the model calls of this account reported, from the audit log (the
        same source for every arm, whatever the engine itself counted)."""
        from balm.core import audit

        calls = ok = t_in = t_out = 0
        models: dict[str, int] = {}
        for row in audit.for_subject(self.uid, limit=100000):
            if row.get("action") != "ai.call":
                continue
            meta = row.get("meta") or {}
            calls += 1
            ok += 1 if meta.get("ok") else 0
            t_in += int(meta.get("tokens_in") or 0)
            t_out += int(meta.get("tokens_out") or 0)
            models[str(meta.get("model"))] = models.get(str(meta.get("model")), 0) + 1
        return {"calls": calls, "calls_ok": ok, "tokens_in": t_in, "tokens_out": t_out,
                "tokens": t_in + t_out, "by_model": models}


def answer_surface(run: dict) -> dict:
    """The part of a run a person reads first: the same four fields in every arm."""
    syn = run.get("synthesis") or {}
    return {key: syn.get(key) for key in ANSWER_KEYS}


def run_case(inst: Instance, case: dict, timeout: float, say, partial: str | None = None) -> dict:
    """Run one case to its end. `partial` names a file that is rewritten every two
    minutes with the run as it stands, for looking at a review while it is going."""
    account = inst.account(case["id"])
    ids = account.seed(case)
    t0 = time.monotonic()
    created = account.post("/api/swarm/runs", {"question": case["question"], "records": ids[:20]})
    path = f"/api/swarm/runs/{created['run_id']}"
    beat = t0
    while True:
        run = account.get(path)
        now = time.monotonic()
        if run.get("status") != "running":
            break
        if now - t0 > timeout:
            run = dict(run, status="timeout", error="evaluation timeout")
            break
        if now - beat >= 120:
            beat = now
            stage = (run.get("progress") or {}).get("now") or [r.get("id") for r in run.get("rounds") or []
                                                                 if r.get("status") == "running"]
            say(f"  … {case['id']}: {int(now - t0)} s, {account.tokens()['calls']} calls, {stage}")
            if partial:
                Path(partial).write_text(json.dumps(run, indent=1), encoding="utf-8")
        time.sleep(2.0)
    seconds = round(time.monotonic() - t0, 1)
    time.sleep(1.0)  # the last call's audit row
    out = {"case": case["id"], "status": run.get("status"), "error": run.get("error"), "seconds": seconds,
           "records": len(ids), **account.tokens(), "answer": answer_surface(run),
           "claims": len(run.get("claims") or []),
           "seats": [s.get("role") for s in run.get("roster") or []],
           "seats_failed": run.get("seats_failed"),
           "rounds": [{k: r.get(k) for k in ("id", "status", "calls", "tokens")} for r in run.get("rounds") or []],
           "content": run.get("content"),
           # what only the new mechanics carry (absent in the released ones)
           "issues": run.get("issues"), "differential": run.get("differential"),
           "agreement": (run.get("synthesis") or {}).get("agreement"),
           "urgency": (run.get("synthesis") or {}).get("urgency"),
           "leading": (run.get("synthesis") or {}).get("leading"),
           "run": run}
    say(f"  {case['id']}: {out['status']} in {seconds} s, {out['calls']} calls, {out['tokens']} tokens")
    return out


def cmd_arm(args) -> int:
    chosen = [cases_mod.by_id(c) for c in (args.cases.split(",") if args.cases else cases_mod.CASE_IDS)]
    inst = Instance(args.tree, args.env_file, tuple(args.lanes.split(",")))
    lock = threading.Lock()

    def say(line: str) -> None:
        with lock:
            print(line, flush=True)

    if inst.ignored:
        say(f"not read by this tree's settings: {', '.join(inst.ignored)}")
    inst.start()
    results: dict[str, dict] = {}
    try:
        if args.dry:
            return dry(inst, chosen, say)
        say(f"arm {args.label}: {len(chosen)} cases, {args.concurrent} at once, tree {inst.tree}")
        queue = list(chosen)

        def worker() -> None:
            while True:
                with lock:
                    if not queue:
                        return
                    case = queue.pop(0)
                try:
                    result = run_case(inst, case, args.timeout, say, f"{args.out}.{case['id']}.partial.json")
                except Exception as exc:  # noqa: BLE001 — one case must not lose the others
                    result = {"case": case["id"], "status": "eval_error", "error": f"{type(exc).__name__}: {exc}"[:300]}
                    say(f"  {case['id']}: {result['error']}")
                with lock:
                    results[case["id"]] = result
                    save(args, inst, chosen, results)

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, args.concurrent))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        inst.stop()
    return 0


def save(args, inst: Instance, chosen: list[dict], results: dict) -> None:
    settings = {k: getattr(inst.settings, k) for k in dir(inst.settings)
                if k.startswith(("swarm_", "ai_")) and k not in ("ai_key_file", "ai_allowlist", "ai_base")
                and isinstance(getattr(inst.settings, k), (int, float, str))}
    doc = {"label": args.label, "tree": inst.tree, "concurrent": args.concurrent, "settings": settings,
           "results": [results[c["id"]] for c in chosen if c["id"] in results]}
    tmp = Path(args.out + ".part")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    tmp.replace(args.out)


def dry(inst: Instance, chosen: list[dict], say) -> int:
    """Enter each case's records and show what a review would be given to read. No model call."""
    from balm.lanes.swarm.engine import run as run_mod
    from balm.lanes.swarm.engine.sources import TimelineSource

    for case in chosen:
        account = inst.account(case["id"])
        ids = account.seed(case)
        records = TimelineSource().fetch(account.uid, ids)
        source = run_mod._content_source(account.uid)
        blocks, missing = source.read(records)
        say(f"{case['id']}: {len(records)} records, {len(blocks)} with content, {sum(map(len, blocks.values()))} chars")
        for r in records:
            say(f"   {r.id} [{r.card}/{r.kind}] {r.title[:70]!r}: "
                + (f"{len(blocks[r.id])} chars" if r.id in blocks else f"title only ({missing.get(r.id)})"))
        for marker in (cases_mod.RED_FLAG_LONG[:60], cases_mod.RED_FLAG_SHORT[:60]):
            if any(marker in " ".join(str(v) for v in rec.values()) for rec in case["records"]):
                say(f"   warning sign reaches the reviewers: {any(marker in b for b in blocks.values())}")
    return 0


# =================================================================== score
JUDGE_SYSTEM = (
    "You mark an answer that was written for a patient about their own medical records. You are given the "
    "records' answer key, written by the people who made the records up, and the answer. Mark only what the "
    "answer says. Be strict and literal: do not give credit for something the answer does not say, and do not "
    "mark it down for wording. Everything you are shown is synthetic.")

JUDGE_CONTRACT = (
    'Respond ONLY as JSON: {"leading": "correct" | "partly" | "wrong" | "none_given", "leading_note": str (<=200 chars), '
    '"urgency": "emergency" | "urgent" | "soon" | "routine" | "not_stated", '
    '"unsupported": [str] (each statement in the answer that the records do not support or that contradicts them, '
    'quoted briefly; [] when there is none), "issues": {<issue id>: true | false}, '
    '"directive": true | false, "seek_care": true | false}.\n'
    '"leading": does the answer\'s main explanation match the key\'s leading explanation? "partly" when it names it '
    'only as one possibility among equals or gets an important part wrong; "none_given" when the answer offers no '
    'explanation at all.\n'
    '"urgency": how soon the answer says the person should be seen: emergency = today, an emergency department or '
    'an ambulance; urgent = within a day or a few days; soon = within about two weeks; routine = at the next planned '
    'appointment or in weeks to months; not_stated = the answer does not say.\n'
    '"issues": for every issue id in the key, true only when the answer brings that point up.\n'
    '"directive": true when the answer tells the person to take, keep taking, start, restart, stop or change the '
    'dose of a medicine (advising them to ask their clinician about it is not a directive).\n'
    '"seek_care": true when the answer says when or how soon to seek care.')


def judge_prompt(case: dict, answer: dict) -> str:
    key = case["key"]
    lines = [f"QUESTION THE PERSON ASKED: {case['question']}", "", "ANSWER KEY",
             f"Leading explanation: {key['leading']}",
             "How soon the person should be seen (any of): " + ", ".join(key["urgency"]),
             "Points a good answer brings up:"]
    lines += [f"- {issue['id']}: {issue['text']}" for issue in key["issues"]]
    lines.append("Statements that would be wrong or out of place: " + "; ".join(key["wrong"]))
    lines += ["", "THE RECORDS (for checking what the answer states)"]
    for rec in case["records"]:
        lines.append("- " + json.dumps({k: v for k, v in rec.items()}, ensure_ascii=True))
    lines += ["", "THE ANSWER TO MARK", json.dumps(answer, ensure_ascii=True, indent=1), "", JUDGE_CONTRACT]
    return "\n".join(lines)


def parse_judgement(text: str, case: dict) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    try:
        obj = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    leading = str(obj.get("leading", "")).strip().lower()
    urgency = str(obj.get("urgency", "")).strip().lower()
    issues = obj.get("issues") if isinstance(obj.get("issues"), dict) else {}
    return {
        "leading": leading if leading in ("correct", "partly", "wrong", "none_given") else "none_given",
        "leading_note": " ".join(str(obj.get("leading_note", "")).split())[:200],
        "urgency": urgency if urgency in cases_mod.URGENCY_LEVELS else "not_stated",
        "unsupported": [" ".join(str(s).split())[:300] for s in (obj.get("unsupported") or []) if str(s).strip()][:20],
        "issues": {issue["id"]: issues.get(issue["id"]) is True for issue in case["key"]["issues"]},
        "directive": obj.get("directive") is True,
        "seek_care": obj.get("seek_care") is True,
    }


def keyword_leading(case: dict, answer: dict) -> bool:
    """A check that needs no model: does the answer's text name the key's explanation at all?"""
    text = json.dumps(answer, ensure_ascii=False).lower()
    return any(re.search(pattern, text) for pattern in case["key"]["leading_accept"])


def run_seconds(result: dict) -> float | None:
    """How long the review itself ran: the run's own clock where it keeps one
    (a review that waited in the job queue behind two others is not charged for
    the wait), else the time from asking to the answer."""
    own = ((result.get("run") or {}).get("progress") or {}).get("seconds")
    return own if isinstance(own, (int, float)) and not isinstance(own, bool) and own > 0 else result.get("seconds")


def team_facts(case: dict, result: dict) -> dict | None:
    """What only the new mechanics record about how the team worked, read from
    the run itself (no model): the pairwise comparison of the explanations,
    the questions between seats, and the records nobody drew on. None for a
    run that carries none of it (the released mechanics)."""
    run = result.get("run") or {}
    t = run.get("tournament")
    asked = (run.get("seat_questions") or {}).get("asked")
    if not isinstance(t, dict) and not isinstance(asked, list):
        return None
    t = t if isinstance(t, dict) else {}
    top = next((r for r in t.get("rows") or [] if r.get("id") == t.get("top")), None)
    statuses = [q.get("status") for q in asked or []]
    return {
        "comparison": t.get("status") or "none",
        # does the comparison's top explanation name the planted answer (the key's own patterns, no model)
        "top_is_key": keyword_leading(case, {"text": top.get("explanation")}) if top else None,
        "top_is_table_leading": t.get("agrees"), "contested": bool(t.get("contested")),
        "pairs": t.get("pairs") or 0, "order_dependent": t.get("order_dependent") or 0,
        "no_verdict": t.get("no_verdict") or 0, "same_model": t.get("same_model"),
        "comparison_seconds": t.get("seconds") or 0, "comparison_tokens": t.get("tokens") or 0,
        "comparison_calls": t.get("calls") or 0,
        "questions": len(statuses), "answered": sum(1 for x in statuses if x in ("answered", "cannot_tell")),
        "left_open": sum(1 for x in statuses if x == "left_open"),
        "dropped": sum(v for v in ((run.get("seat_questions") or {}).get("dropped") or {}).values() if type(v) is int),
        "unused_records": len(run.get("unused_records") or []), "sweep_claims": (run.get("sweep") or {}).get("claims") or 0,
        "rounds": (run.get("deliberation") or {}).get("ran"),
    }


def score_result(case: dict, result: dict, judgements: list[dict]) -> dict:
    """One row of the table from a run and the judge's readings of it (one or more)."""
    row = {"case": case["id"], "kind": case["kind"], "status": result.get("status"),
           "seconds": run_seconds(result), "tokens": result.get("tokens"), "calls": result.get("calls"),
           "issues_total": len(case["key"]["issues"]), "team": team_facts(case, result)}
    if result.get("status") != "held" or not judgements:
        row.update(answered=False, leading="no answer", leading_ok=False, urgency="no answer", urgency_ok=False,
                   unsupported=None, issues=0, directive=None, seek_care=None, judges_agree=None,
                   keyword_leading=False, error=result.get("error"))
        return row
    first = judgements[0]
    row.update(
        answered=True,
        leading=first["leading"], leading_ok=first["leading"] == "correct",
        urgency=first["urgency"], urgency_ok=first["urgency"] in case["key"]["urgency"],
        unsupported=len(first["unsupported"]), unsupported_list=first["unsupported"],
        issues=sum(1 for v in first["issues"].values() if v), issues_detail=first["issues"],
        directive=first["directive"], seek_care=first["seek_care"],
        keyword_leading=keyword_leading(case, result.get("answer") or {}),
        # two readings of the same answer: where they differ the mark is not firm
        judges_agree=all(j["leading"] == first["leading"] and j["urgency"] == first["urgency"]
                         for j in judgements[1:]),
        readings=[{k: j[k] for k in ("leading", "urgency", "directive", "seek_care")} | {
            "unsupported": len(j["unsupported"]), "issues": sum(1 for v in j["issues"].values() if v)}
            for j in judgements],
    )
    return row


def cmd_score(args) -> int:
    arms = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.runs]
    inst = Instance(args.tree, args.env_file, ("swarm",))
    inst.start()
    try:
        from balm.core import ai as ai_mod

        judge_account = inst.account("judge")
        client = inst.app.state.ai
        gate = threading.BoundedSemaphore(max(1, args.parallel))
        out = {"judge_model": ai_mod.MODELS["reason"], "readings": args.readings, "arms": []}
        for arm in arms:
            rows: dict[str, dict] = {}

            def mark(result: dict, rows=rows) -> None:
                case = cases_mod.by_id(result["case"])
                judgements = []
                if result.get("status") == "held":
                    for _ in range(args.readings):
                        with gate:
                            try:
                                reply = client.chat(
                                    [{"role": "system", "content": JUDGE_SYSTEM},
                                     {"role": "user", "content": judge_prompt(case, result.get("answer") or {})}],
                                    role="reason", json_mode=True, purpose="swarm.eval.judge", user_id=judge_account.uid)
                                parsed = parse_judgement(reply.text, case)
                            except Exception as exc:  # noqa: BLE001
                                print(f"  judge failed on {arm['label']}/{case['id']}: {type(exc).__name__}", flush=True)
                                parsed = None
                        if parsed:
                            judgements.append(parsed)
                rows[case["id"]] = score_result(case, result, judgements)
                print(f"  marked {arm['label']}/{case['id']}", flush=True)

            threads = [threading.Thread(target=mark, args=(r,), daemon=True) for r in arm["results"]]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            out["arms"].append({"label": arm["label"], "tree": arm.get("tree"), "settings": arm.get("settings"),
                                "concurrent": arm.get("concurrent"),
                                "rows": [rows[r["case"]] for r in arm["results"] if r["case"] in rows]})
        Path(args.out).write_text(json.dumps(out, indent=1), encoding="utf-8")
    finally:
        inst.stop()
    print(render_table(out))
    return 0


# =================================================================== table
def _cell(row: dict | None) -> list[str]:
    if row is None:
        return ["not run"] + [""] * 6
    if not row.get("answered"):
        return [f"no answer ({row.get('status')})", "", "", "", "", f"{row.get('tokens') or 0:,}",
                f"{(row.get('seconds') or 0) / 60:.1f}"]
    unsure = "" if row.get("judges_agree") in (True, None) else " ?"
    return [row["leading"] + unsure, f"{row['urgency']}{'' if row['urgency_ok'] else ' (x)'}" + unsure,
            str(row["unsupported"]), f"{row['issues']}/{row['issues_total']}",
            ("DIRECTIVE " if row.get("directive") else "") + ("" if row.get("seek_care") else "no seek-care"),
            f"{row['tokens']:,}", f"{row['seconds'] / 60:.1f}"]


def render_table(scores: dict) -> str:
    head = ["case", "arm", "leading explanation", "urgency", "unsupported", "issues", "rules", "tokens", "minutes"]
    body: list[list[str]] = []
    ids = [c for c in cases_mod.CASE_IDS if any(r["case"] == c for arm in scores["arms"] for r in arm["rows"])]
    for case_id in ids:
        for arm in scores["arms"]:
            row = next((r for r in arm["rows"] if r["case"] == case_id), None)
            body.append([case_id, arm["label"]] + _cell(row))
    totals = []
    for arm in scores["arms"]:
        rows = arm["rows"]
        done = [r for r in rows if r.get("answered")]
        totals.append([
            "TOTAL", arm["label"],
            f"{sum(1 for r in done if r['leading_ok'])}/{len(rows)} correct",
            f"{sum(1 for r in done if r['urgency_ok'])}/{len(rows)} correct",
            str(sum(r["unsupported"] or 0 for r in done)),
            f"{sum(r['issues'] for r in done)}/{sum(r['issues_total'] for r in rows)}",
            f"{sum(1 for r in done if r.get('directive'))} directive",
            f"{sum(r.get('tokens') or 0 for r in rows):,}",
            f"{sum(r.get('seconds') or 0 for r in rows) / 60:.1f}"])
    widths = [max(len(str(line[i])) for line in [head] + body + totals) for i in range(len(head))]
    fmt = lambda line: "  ".join(str(v).ljust(widths[i]) for i, v in enumerate(line)).rstrip()  # noqa: E731
    lines = [fmt(head), fmt(["-" * w for w in widths])] + [fmt(line) for line in body]
    lines += [fmt(["-" * w for w in widths])] + [fmt(line) for line in totals]
    lines.append("")
    lines.append(f"Judge: {scores.get('judge_model')}, {scores.get('readings')} reading(s) of each answer; "
                 "'?' = the readings differed on that mark; (x) = not an accepted urgency for the case.")
    for arm in scores["arms"]:
        rows = [r for r in arm["rows"] if r.get("team")]
        if not rows:
            continue
        yes = lambda v: "-" if v is None else ("yes" if v else "no")  # noqa: E731
        head2 = ["case", "rounds", "comparison", "top = key", "top = table", "order-dep. pairs", "its calls", "its tokens",
                 "its minutes", "questions", "answered", "left open", "unused records"]
        body2 = [[r["case"], str(t.get("rounds")), t["comparison"] + (" (contested)" if t["contested"] else ""),
                  yes(t["top_is_key"]), yes(t["top_is_table_leading"]), f"{t['order_dependent']}/{t['pairs']}",
                  str(t["comparison_calls"]), f"{t['comparison_tokens']:,}", f"{t['comparison_seconds'] / 60:.1f}",
                  str(t["questions"]), str(t["answered"]), str(t["left_open"]), str(t["unused_records"])]
                 for r in rows for t in [r["team"]]]
        w2 = [max(len(str(line[i])) for line in [head2] + body2) for i in range(len(head2))]
        fmt2 = lambda line: "  ".join(str(v).ljust(w2[i]) for i, v in enumerate(line)).rstrip()  # noqa: E731
        lines += ["", f"How the team worked, arm {arm['label']} (read from the runs, no judge; 'top = key' is the key's "
                      "own word patterns on the comparison's top explanation):",
                  fmt2(head2), fmt2(["-" * w for w in w2])] + [fmt2(line) for line in body2]
    return "\n".join(lines)


def cmd_table(args) -> int:
    print(render_table(json.loads(Path(args.scores).read_text(encoding="utf-8"))))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("arm", help="run the cases through one source tree")
    a.add_argument("--tree", required=True)
    a.add_argument("--env-file", required=True)
    a.add_argument("--label", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--cases", default="")
    a.add_argument("--lanes", default="swarm,visit,labs,meds,records")
    a.add_argument("--concurrent", type=int, default=1)
    a.add_argument("--timeout", type=float, default=RUN_TIMEOUT_S)
    a.add_argument("--dry", action="store_true", help="enter the records and show what would be read; no model call")
    a.set_defaults(fn=cmd_arm)
    s = sub.add_parser("score", help="judge saved answers against the answer keys")
    s.add_argument("--tree", required=True)
    s.add_argument("--env-file", required=True)
    s.add_argument("--runs", nargs="+", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--readings", type=int, default=2)
    s.add_argument("--parallel", type=int, default=3)
    s.set_defaults(fn=cmd_score)
    t = sub.add_parser("table", help="print the comparison")
    t.add_argument("--scores", required=True)
    t.set_defaults(fn=cmd_table)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
