"""deploy/ai_selfcheck.py — the operator's proof that every AI feature works.

The self-check is run here exactly as an operator runs it (a subprocess,
`python -m deploy.ai_selfcheck --env-file …`), against a synthetic model gate
and literature service on a loopback socket of this test process. Every
record, reply, paper and key below is invented. Nothing reaches a real gate.
"""
from __future__ import annotations

import ast
import inspect
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from deploy import ai_selfcheck as sc
from deploy import release

ROOT = Path(__file__).resolve().parents[2]
GATE_KEY = "sk-synthetic-selfcheck-key-0123456789"
DEPLOYMENTS = {"chat-model": "demo-chat-a",
               "chat-model-longctx": "demo-vision",
               "reasoning-model": "synthetic-reason-deployment"}
LAB_ROWS_JSON = [{"name": name, "value": value, "unit": unit, "reference_range": rng,
                  "flag": flag or None, "panel": "Metabolic Panel", "collected": "2026-09-08", "note": None}
                 for name, value, flag, rng, unit in sc.LAB_ROWS]
PAPERS = [{"doc_id": f"SYN{n:07d}", "rerank_score": 4.0 - n,
           "text": f"Synthetic excerpt {n}: an invented finding about metformin in prediabetes.",
           "provenance": {"pmid": f"9000000{n}", "title": f"Synthetic paper number {n}",
                          "journal": "Journal of Synthetic Tests", "pub_date": "2024-05-01"}}
          for n in (1, 2, 3)]


# ------------------------------------------------------------ fake services
class Services:
    """A synthetic gate (/gate), literature service (/lit) and speech engines
    (/asr, /tts) on loopback ports. `mode` switches one fault on."""

    def __init__(self):
        self.mode: dict = {}
        self.requests: list[tuple[str, str]] = []
        self.models: list[str] = []
        self.lock = threading.Lock()

    # what the model "says", chosen by the product's own prompt texts
    def answer(self, body: dict) -> str:
        from balm.lanes.ask import answer as ask_answer
        from balm.lanes.case import wording as case_wording
        from balm.lanes.imaging.engine import airead
        from balm.lanes.interview import engine as interview
        from balm.lanes.labs.engine import modelvoter
        from balm.lanes.litteam import engine as team
        from balm.lanes.meds import interactions as meds_check
        from balm.lanes.records import understand as records_read
        from balm.lanes.swarm.engine import personas, planner
        from balm.lanes.swarm.engine import run as swarm

        texts, pictures, last = [], 0, ""
        for message in body["messages"]:
            content = message["content"]
            if isinstance(content, str):
                texts.append(content)
                last = content
                continue
            last = ""
            for part in content:
                if part["type"] == "text":
                    texts.append(part["text"])
                    last += part["text"] + "\n"
                else:
                    assert part["image_url"]["url"].startswith("data:image/")
                    pictures += 1
        text = "\n".join(texts)
        if "Classify a single record for filing only" in text:
            return json.dumps({"category": "Imaging"})
        if pictures:
            if any(prompt in text for prompt in modelvoter._VISION_PROMPTS):
                return json.dumps(LAB_ROWS_JSON)
            # the imaging read, by what the newest turn asks for
            if '"features_sure"' in last or "ONLY the JSON object" in last:
                return json.dumps({"abnormal": "yes", "where": "low in one lung field", "features_sure": [
                    {"feature": "a rounded opacity about 3 cm across", "series": 1, "pictures": [1]}],
                    "most_likely": "a solitary rounded opacity", "alternatives": ["a round shadow of the skin"],
                    "could_not_determine": ["whether it was there on earlier pictures"]})
            if '"how_soon"' in last:
                return json.dumps({"fits": ["the cough in the visit note fits a chest picture being taken"],
                                   "conflicts": [], "how_soon": "within 1-2 weeks",
                                   "why_that_soon": "A synthetic reason."})
            if '"findings"' in last:
                return json.dumps({"normal": False, "limits": "", "findings": [
                    {"region": "lower zone of the lung on the left of the picture", "slices": [1],
                     "finding": "a rounded opacity about 3 cm across"}]})
            return "Synthetic look: one rounded opacity low in one lung field on picture 1; nothing else abnormal."
        if case_wording.OUTPUT_CONTRACT in text:  # echo the record lines back unchanged
            return "\n".join(re.findall(r"(?m)^L\d+: .*$", text))
        if ask_answer.OUTPUT_CONTRACT in text:  # one sentence the cited medicine excerpt carries
            key = re.search(r"<<<(S\d+) \| Medicine \| [^|]* \| Metformin>>>", text).group(1)
            return json.dumps({"sentences": [{"text": "Metformin is listed with a dose of 500 mg.", "sources": [key]},
                                             {"text": "A synthetic sentence no record carries.", "sources": [key]}],
                               "not_in_records": []})
        if records_read.OUTPUT_CONTRACT in text:  # one entry that quotes the note, one that quotes nothing in it
            return json.dumps({"kind": "visit_note", "date": "2026-09-14", "entries": [
                {"type": "medication", "name": "ibuprofen 400 mg", "status": "active", "date": None, "detail": "",
                 "quote": "She takes ibuprofen 400 mg when the knee hurts"},
                {"type": "problem", "name": "Synthetic invention", "status": "active", "date": None, "detail": "",
                 "quote": "A sentence the synthetic note does not hold."}]})
        if meds_check.OUTPUT_CONTRACT in text:  # one cited statement for each pair it was given
            return json.dumps({"pairs": [
                {"pair": pid, "statements": [{"kind": "what", "text": "Synthetic statement from the excerpt.",
                                              "sources": [re.search(r"\[(S\d+)\]", block).group(1)]}]}
                for pid, block in re.findall(r"(?ms)^PAIR (P\d+):(.*?)(?=^PAIR |\Z)", text)]})
        from balm.lanes.helper import engine as helper_engine
        if helper_engine.SYSTEM.split("\n", 1)[0] in text:  # the chat helper: one tool, then an answer (E39)
            if "TOOL RESULT" in last:
                return json.dumps({"reply": "Open Labs and press Upload, then choose the report."})
            return json.dumps({"tool": "open_page", "args": {"path": "/app/labs"}})
        from balm.core import onboard_read
        if onboard_read.PROMPT in text:  # what the production model answered for these words (E37)
            return json.dumps({
                "problems": [{"text": "high blood pressure"}, {"text": "Hand, foot and mouth disease"}],
                "medicines": [{"text": "Metformin 1,000 mg twice a day"}, {"text": "Vitamin D 2,000 IU"}],
                "allergies": [{"text": "penicillin"}],
                "events": [{"text": "Knee surgery", "date": "2019"}, {"text": "an MRI of my back", "date": None}]})
        if modelvoter._CHAT_PROMPT in text:
            if self.mode.get("lab_rows_unreadable"):
                return json.dumps({"note": "no result table found"})  # not rows: a bare row is now accepted
            return json.dumps({"rows": LAB_ROWS_JSON})
        if planner.PLAN_CONTRACT in text:
            return json.dumps({"seats": [{"role": role, "why": "synthetic choice"} for role in personas.PERSONAS],
                               "gaps": ["synthetic gap"], "note": "synthetic team"})
        if swarm.GRADER_CONTRACT in text:
            return json.dumps({"overall": "synthetic grading", "grades": [
                {"claim": int(i), "grade": "moderate", "note": "synthetic"} for i in re.findall(r'"i": (\d+)', text)]})
        if swarm.REFEREE_CONTRACT in text:
            return json.dumps({"synthesis": "Synthetic synthesis of the review.", "points": ["synthetic point"],
                               "open_questions": ["synthetic question"], "gaps": ["synthetic gap"],
                               "follow_up": None})
        if swarm.prompts.INTEGRATE_CONTRACT in text:  # the integrator: a table, then no change (E41: no table = no report)
            if "There is no table yet" in text:
                return json.dumps({"claims": [], "issues": [], "note": "synthetic table", "differential": [
                    {"explanation": "Synthetic explanation: the glucose value rose", "standing": "leading",
                     "for_claims": [0], "urgency_if_true": "routine"}]})
            return json.dumps({"claims": [], "differential": [], "issues": [], "note": "nothing new"})
        if swarm.OUTPUT_CONTRACT in text:
            record = re.search(r"- record (\S+) \[", text).group(1)
            return json.dumps({"claims": [{"text": "Synthetic claim: the glucose value rose between the two results.",
                                           "cites": [f"record:{record}"], "confidence": 0.7,
                                           "stance": "support", "kind": "observation"}]})
        if team.SYSTEM in text and self.mode.get("team_reply_invalid"):
            return json.dumps({"message": "A key that was never supplied is refused [E9].", "citations": ["E1"]})
        if team.SYSTEM in text:
            return json.dumps({"message": "Synthetic evidence summary [E1].", "citations": ["E1"],
                               "approve": True, "challenge": "Synthetic challenge to the draft [E1].",
                               "issues": [{"message": "Only excerpts were read [E1].", "citations": ["E1"]}],
                               "attempted_refutation": True, "grade": "low"})
        if interview.QUESTION_SYSTEM in text:
            return json.dumps({"question": "Synthetic question: when did it start?", "complete": False})
        if airead.CONCORDANCE_SYSTEM in text:
            return json.dumps({"agreements": [{"item": "rounded opacity", "report_quote": "rounded opacity",
                                               "draft_quote": "a rounded opacity"}],
                               "disagreements": [], "missed": []})
        return "Synthetic plain-language explanation for the self-check."

    def handler(self):
        services = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _send(self, status: int, payload, headers: dict | None = None):
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _route(self, method: str):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                path = self.path.split("?", 1)[0]
                with services.lock:
                    services.requests.append((method, path))
                mode = services.mode
                if path.startswith("/lit/") and mode.get("lit_down"):
                    return self._send(503, {"detail": "synthetic outage"})
                if path == "/gate/health/liveliness" or path in ("/lit/health", "/asr/health", "/tts/health"):
                    return self._send(200, b'"ok"')
                if path in ("/gate/v1/embeddings", "/gate/v1/rerank"):
                    from balm.core.ai import RETRIEVAL_IDS
                    body = json.loads(raw)
                    alias = body["model"]
                    deployment = RETRIEVAL_IDS[alias]
                    assert body["disable_fallbacks"]
                    if path.endswith("/embeddings"):
                        def vector(text):
                            return ([1.0, 0.0] if "electrical" in text else [0.0, 1.0]) + [0.0] * 3070
                        reply = {"model": alias, "usage": {"prompt_tokens": 12}, "data": [
                            {"index": i, "embedding": vector(t)} for i,t in enumerate(body["input"])]}
                    else:
                        reply = {"meta": {"billed_units": {"total_tokens": 17}}, "results": [
                            {"index": i, "relevance_score": .99 if "electrical" in t else .01}
                            for i,t in enumerate(body["documents"])]}
                    return self._send(200, reply, {"x-litellm-model-id": deployment})
                if path == "/gate/v1/chat/completions":
                    if self.headers.get("Authorization") != "Bearer " + GATE_KEY:
                        return self._send(401, {"error": "synthetic: bad key"})
                    body = json.loads(raw)
                    alias = body["model"]
                    with services.lock:
                        services.models.append(alias)
                    deployment = mode.get("deployments", DEPLOYMENTS).get(alias, "unknown")
                    reply = {"model": alias, "usage": {"prompt_tokens": 11, "completion_tokens": 7},
                             "choices": [{"message": {"role": "assistant", "content": services.answer(body)},
                                          "finish_reason": mode.get("finish", "stop")}]}
                    return self._send(200, reply, {"x-litellm-model-id": deployment})
                if path == "/lit/search" and set(str(json.loads(raw).get("query")).split()) == set(sc.MEDS_PAIR):
                    a, b = sc.MEDS_PAIR  # the Medications check asks for the two names, in list order
                    return self._send(200, {"hits": [{"doc_id": "SYN0000009", "rerank_score": 3.0,
                                                      "text": f"Synthetic excerpt: an invented finding about {a} "
                                                              f"taken with {b}.",
                                                      "provenance": {"pmid": "90000009",
                                                                     "title": f"Synthetic paper on {a} and {b}",
                                                                     "journal": "Journal of Synthetic Tests",
                                                                     "pub_date": "2024-05-01"}}]})
                if path in ("/lit/search", "/lit/similar"):
                    return self._send(200, {"hits": PAPERS})
                if path.startswith("/lit/doc/"):
                    return self._send(200, {"doc_id": path.rsplit("/", 1)[1], "title": "Synthetic paper number 1",
                                            "journal": "Journal of Synthetic Tests", "year": 2024,
                                            "abstract": "A wholly synthetic abstract."})
                if path.startswith("/lit/cite/"):
                    return self._send(200, {"citation": "@article{synthetic1, title={Synthetic paper number 1}}"})
                if path == "/lit/stats":
                    return self._send(200, {"totals": {"documents": 4321}})
                return self._send(404, {"error": "synthetic: no such path"})

            def do_GET(self):  # noqa: N802
                self._route("GET")

            def do_POST(self):  # noqa: N802
                self._route("POST")

        return Handler


@contextmanager
def serving(services: Services):
    server = ThreadingHTTPServer(("127.0.0.1", 0), services.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def world(tmp_path):
    """Fake services, a 'real' data directory that must stay untouched, a gate
    key file and a helper that writes an env file and runs the self-check."""
    services = Services()
    real = tmp_path / "real-data"
    real.mkdir()
    (real / "balm.db").write_bytes(b"SENTINEL: the real database must never be opened")
    key = tmp_path / "gate.key"
    key.write_text(GATE_KEY + "\n")
    key.chmod(0o600)
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    # speech engines get a port of their own: the application treats every
    # call to a speech host:port as speech (loopback only, no query string)
    with serving(services) as port, serving(services) as speech_port:
        def env_file(env="dev", *, lit_port=None, speech=False, data_dir=real) -> Path:
            base = f"http://127.0.0.1:{port}"
            voice = f"http://127.0.0.1:{speech_port}"
            lit = f"http://127.0.0.1:{lit_port}/lit" if lit_port else f"{base}/lit"
            allow = (f"127.0.0.1:{port}" + (f",127.0.0.1:{lit_port}" if lit_port else "")
                     + (f",127.0.0.1:{speech_port}" if speech else ""))
            lines = [
                "# synthetic env file for the self-check tests",
                f'BALM_ENV="{env}"',
                f'BALM_DATA_DIR="{data_dir}"',
                f'BALM_MASTER_KEY_FILE="{tmp_path / "real-master.key"}"',
                'BALM_PUBLIC_ORIGIN="' + ("https://balm.example.com" if env == "prod" else "http://127.0.0.1:8700") + '"',
                f'BALM_AI_BASE="{base}/gate"',
                f'BALM_AI_KEY_FILE="{key}"',
                f'BALM_LIT_BASE="{lit}"',
                f'BALM_ASR_BASE="{voice + "/asr" if speech else ""}"',
                f'BALM_TTS_BASE="{voice + "/tts" if speech else ""}"',
                f'BALM_AI_ALLOWLIST="{allow}"',
                "DEPLOY_KIT_ONLY_KNOB=ignored",
            ]
            path = tmp_path / f"balm-{env}.env"
            path.write_text("\n".join(lines) + "\n")
            return path

        def run(*args, env="dev", tmp_root=scratch, cwd=ROOT, **kw):
            child_env = {k: v for k, v in os.environ.items()
                         if not k.startswith("BALM_") and k not in ("PYTHONPATH", "PYTHONDONTWRITEBYTECODE")}
            child_env["BALM_GENOMICS_REF"] = str(real / "reference.sqlite")  # a shell leftover: must be ignored
            cmd = [sys.executable, "-m", "deploy.ai_selfcheck", "--env-file", str(env_file(env, **kw)),
                   "--tmp-root", str(tmp_root), "--job-timeout", "60", "--swarm-timeout", "120", *args]
            return subprocess.run(cmd, cwd=cwd, env=child_env, capture_output=True, text=True, timeout=300)

        yield type("World", (), {"services": services, "real": real, "scratch": scratch, "run": staticmethod(run),
                                 "env_file": staticmethod(env_file), "tmp_path": tmp_path})


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def rows_of(proc) -> dict:
    report = json.loads(proc.stdout)
    return {row["feature"]: row for row in report["features"]}


# ---------------------------------------------------------------- end to end
def test_cortex_uses_cross_card_evidence_without_chat(world):
    proc = world.run('--json', '--only', 'ask.cortex')
    assert proc.returncode == 0, proc.stdout[-900:]
    row = rows_of(proc)['ask.cortex']
    assert row['result'] == 'ok' and row['calls'] == 1
    assert row['detail']['source'] == 'meds' and row['detail']['mode'] == 'hybrid'
    assert leftovers(world.scratch) == []


def test_atlas_checks_real_routes_and_accounts_for_both_model_calls(world):
    proc = world.run("--json", "--only", "records.atlas,records.semantic")
    assert proc.returncode == 0, proc.stdout[-700:]
    rows = rows_of(proc)
    assert rows["records.atlas"]["detail"]["category"] == "Imaging"
    semantic = rows["records.semantic"]
    assert semantic["result"] == "ok" and semantic["detail"] == {"indexed": 2, "top_match": True}
    assert semantic["calls"] == 4 and semantic["tokens_in"] == 53
    assert {x.split(" > ")[0] for x in semantic["answered"]} == {"embedding-model", "reranking-model"}
    assert leftovers(world.scratch) == []


def test_full_run_proves_every_feature_and_leaves_nothing_behind(world):
    proc = world.run("--json", speech=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    rows = {row["feature"]: row for row in report["features"]}
    assert list(rows) == [f.id for f in sc.FEATURES], "one row per known feature, in order"
    assert {name: row["result"] for name, row in rows.items() if row["result"] != "ok"} == {}
    assert report["ok"] is True and report["counts"] == {"ok": len(sc.FEATURES), "FAIL": 0, "off": 0, "skipped": 0}
    assert report["environment"] == "dev" and report["deployment_check"] is False
    assert 1 <= report["peak_inflight"] <= 2
    for name, row in rows.items():
        assert row["reached"] is True and row["usable"] is True and row["calls"] >= 1, name
    # which alias and deployment answered, time and tokens
    assert rows["insights.explain"]["answered"] == ["chat-model > demo-chat-a"]
    assert rows["imaging.read"]["answered"] == ["chat-model-longctx > demo-vision"]
    assert rows["imaging.report_check"]["answered"] == ["reasoning-model > synthetic-reason-deployment"]
    assert rows["library.search"]["answered"] == ["literature service"]
    assert rows["labs.explain"]["answered"] == ["chat-model > demo-chat-a", "literature service"]
    assert rows["trials.gist"]["tokens_in"] == 11 and rows["trials.gist"]["tokens_out"] == 7
    # the features did real work inside the temporary instance
    assert rows["labs.read_pdf"]["detail"]["results_read"] == len(sc.LAB_ROWS)
    assert rows["labs.read_image"]["calls"] == 2 and rows["imaging.read"]["calls"] >= 2
    assert rows["imaging.read"]["detail"]["history_attached"] is True
    assert rows["imaging.read"]["detail"]["series_read"] == 1 and rows["imaging.read"]["detail"]["findings"] == 1
    assert rows["lit_team"]["detail"]["turns"] == 7 and rows["lit_team"]["detail"]["status"] in ("complete", "no_consensus")
    swarm = rows["swarm"]["detail"]
    assert swarm["status"] == "held" and swarm["plan"] == "planner" and swarm["seats_failed"] == 0
    assert {"historian", "labs", "literature", "skeptic", "grader"} <= set(swarm["seats"])
    assert swarm["rounds"] == {"read": "done", "respond": "done", "critique": "done", "referee": "done"}
    assert swarm["lit_hits"] == 3 and swarm["claims"] >= 3
    assert rows["speech"]["detail"] == {"asr": "ok", "tts": "ok"}
    # every model role was exercised through the gate
    assert set(world.services.models) == set(DEPLOYMENTS)
    # nothing left behind; the real data directory was never touched; the key never printed
    assert leftovers(world.scratch) == []
    assert leftovers(world.real) == ["balm.db"]
    assert (world.real / "balm.db").read_bytes().startswith(b"SENTINEL")
    assert not (world.tmp_path / "real-master.key").exists()
    assert GATE_KEY not in proc.stdout and GATE_KEY not in proc.stderr
    assert "gate key file readable" in proc.stderr


def test_production_setting_refuses_a_reply_from_the_wrong_deployment(world):
    world.services.mode["deployments"] = {**DEPLOYMENTS, "chat-model": "some-weaker-deployment"}
    proc = world.run("--only", "trials.gist,genomics.explain,imaging.read,speech", env="prod")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "environment prod" in proc.stdout and "deployment check ON" in proc.stdout
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("trials.gist"))
    assert "FAIL" in line and "ai_unavailable: AI temporarily unavailable" in line
    assert "chat-model > some-weaker-deployment" in line
    assert ("answered by deployment 'some-weaker-deployment'; this alias is pinned to 'demo-chat-a', "
            "'demo-chat-b', 'demo-chat-c'") in line
    # the vision alias is answered by its own deployment and passes the same check
    assert re.search(r"^imaging\.read\s+ok\s+yes\s+chat-model-longctx > demo-vision", proc.stdout, re.M)
    # switched off by the application in production / not configured: reported, never a failure
    assert re.search(r"^genomics\.explain\s+off\b.*feature_unavailable", proc.stdout, re.M)
    assert re.search(r"^speech\s+off\b.*not configured", proc.stdout, re.M)
    assert "1 ok, 1 failed, 2 off, 0 skipped" in proc.stdout
    assert "RESULT: FAILED" in proc.stdout
    assert world.services.models.count("chat-model") == 2, "refused once, tried once more, then failed"
    assert leftovers(world.scratch) == [] and leftovers(world.real) == ["balm.db"]
    assert GATE_KEY not in proc.stdout + proc.stderr


def test_production_setting_passes_when_each_alias_has_its_own_deployment(world):
    proc = world.run("--json", "--only", "labs.read_pdf,interview", env="prod")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["deployment_check"] is True and report["environment"] == "prod"
    assert report["pinned_deployments"]["chat-model"] == [
        "demo-chat-a", "demo-chat-b", "demo-chat-c"]
    assert report["pinned_deployments"]["chat-model-longctx"] == [
        "demo-vision"]
    assert [row["result"] for row in report["features"]] == ["ok", "ok"]


def test_an_answer_the_application_cannot_use_is_a_failure(world):
    """The model answered (reached, right alias, not cut off) but not in a form
    the product can read: the report is stored as 'degraded'. That is a FAIL."""
    world.services.mode["lab_rows_unreadable"] = True
    proc = world.run("--json", "--only", "labs.read_pdf,records.read_as_labs")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    for row in rows_of(proc).values():
        assert row["result"] == "FAIL" and row["reached"] is True and row["usable"] is False
        assert row["error_code"] == "degraded_voter"
        assert "the model answered" in row["error_message"]
        assert row["detail"]["status"] == "degraded"


def test_a_team_that_stops_reports_its_own_reason_and_its_papers_can_still_be_cited(world):
    world.services.mode["team_reply_invalid"] = True
    proc = world.run("--json", "--only", "lit_team.cite")
    assert proc.returncode == 1
    rows = rows_of(proc)
    team = rows["lit_team"]
    assert (team["result"], team["reached"], team["usable"]) == ("FAIL", True, False)
    assert team["error_code"] == "invalid_agent_output"
    assert team["error_message"].startswith("A team member returned an invalid or unsupported answer.")
    assert team["detail"] == {"status": "draft", "turns": 0, "evidence": 3}
    assert rows["lit_team.cite"]["result"] == "ok"


def test_skip_slow_leaves_out_the_swarm_and_says_so(world):
    proc = world.run("--skip-slow")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert re.search(r"^swarm\s+skipped\b.*left out by --skip-slow$", proc.stdout, re.M)
    assert re.search(r"^speech\s+off\b", proc.stdout, re.M)
    assert f"{len(sc.FEATURES) - 2} ok, 0 failed, 1 off, 1 skipped" in proc.stdout
    assert "RESULT: every feature that ran is usable." in proc.stdout
    assert "reasoning-model" in proc.stdout and leftovers(world.scratch) == []


def test_a_cut_off_reply_is_reported_with_the_applications_own_code(world):
    world.services.mode["finish"] = "length"
    proc = world.run("--json", "--only", "insights.explain")
    assert proc.returncode == 1
    row = rows_of(proc)["insights.explain"]
    assert (row["result"], row["reached"], row["usable"]) == ("FAIL", True, False)
    assert row["error_code"] == "ai_truncated"
    assert row["error_message"] == "The AI's answer was cut off before it finished. Please try again."
    assert "cut off" in row["cause"]


def test_literature_service_answering_with_an_error_fails_only_what_needs_it(world):
    world.services.mode["lit_down"] = True
    proc = world.run("--json", "--only", "labs.explain,library.search,library.cite,insights.explain")
    assert proc.returncode == 1
    rows = rows_of(proc)
    assert rows["insights.explain"]["result"] == "ok"
    assert rows["labs.explain"]["result"] == "FAIL" and rows["labs.explain"]["error_code"] == "ai_unavailable"
    assert "gate returned 503" in rows["labs.explain"]["cause"]
    assert rows["library.search"]["result"] == "FAIL"
    # what builds on something a failed feature never produced cannot be proven either
    cite = rows["library.cite"]
    assert (cite["result"], cite["error_code"], cite["reached"], cite["calls"]) == ("FAIL", "blocked", None, 0)


def test_the_medicine_check_is_proven_by_a_cited_statement_and_fails_without_its_lookups(world):
    proc = world.run("--json", "--only", "meds.interactions")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    row = rows_of(proc)["meds.interactions"]
    assert (row["result"], row["reached"], row["usable"]) == ("ok", True, True)
    assert row["answered"] == ["reasoning-model > synthetic-reason-deployment", "literature service"]
    # no web lookup is configured in this env file: the local-only way was proven, and the row says so
    assert row["detail"] == {"mode": "local", "status": "complete", "pairs": 1, "state": "written",
                             "statements": 1, "sources": 1, "web_lookups": 0, "web_set_up": False}
    world.services.mode["lit_down"] = True
    proc = world.run("--json", "--only", "meds.interactions")
    assert proc.returncode == 1
    row = rows_of(proc)["meds.interactions"]
    assert (row["result"], row["usable"], row["error_code"]) == ("FAIL", False, "lookups_failed")
    assert row["error_message"].startswith("None of the lookups worked, so nothing was checked.")
    assert row["not_reached"] == ["gate"], "nothing was found, so the model was never asked"


def test_a_service_that_cannot_be_connected_to_is_not_reached(world):
    with socket.socket() as probe:  # a loopback port nothing listens on
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    proc = world.run("--json", "--only", "health,library.search", lit_port=closed)
    assert proc.returncode == 1
    rows = rows_of(proc)
    assert rows["health"]["error_code"] == "litsearch_down" and rows["health"]["not_reached"] == ["literature"]
    search = rows["library.search"]
    assert (search["result"], search["reached"], search["not_reached"]) == ("FAIL", False, ["literature"])
    assert search["error_code"] == "ai_unavailable" and "gate unreachable" in search["cause"]


def test_wrong_gate_key_fails_without_printing_it(world):
    (world.tmp_path / "gate.key").write_text("sk-synthetic-wrong-key-abcdefgh\n")
    proc = world.run("--only", "trials.gist")
    assert proc.returncode == 1
    assert "gate returned 401" in proc.stdout
    assert "sk-synthetic-wrong-key-abcdefgh" not in proc.stdout + proc.stderr


def test_refuses_a_temporary_folder_inside_the_real_data_directory(world):
    inside = world.real / "tmp"
    inside.mkdir()
    proc = world.run("--only", "health", tmp_root=inside)
    assert proc.returncode == 2
    assert "REFUSED" in proc.stderr and "inside the real data directory" in proc.stderr
    assert proc.stdout == ""
    assert leftovers(inside) == [] and leftovers(world.real) == ["balm.db", "tmp"]
    assert world.services.requests == [], "refused before anything was built or called"


def test_refuses_through_a_symlink_into_the_real_data_directory(world):
    inside = world.real / "tmp"
    inside.mkdir()
    link = world.tmp_path / "looks-harmless"
    link.symlink_to(inside, target_is_directory=True)
    proc = world.run("--only", "health", tmp_root=link)
    assert proc.returncode == 2 and "REFUSED" in proc.stderr
    assert leftovers(inside) == []


def test_keep_keeps_the_temporary_folder_and_says_where(world):
    proc = world.run("--json", "--keep", "--only", "health")
    assert proc.returncode == 0, proc.stderr
    kept = json.loads(proc.stdout)["tmp_kept"]
    assert leftovers(world.scratch) == [Path(kept).name] and Path(kept).name.startswith(sc.TMP_PREFIX)
    assert (Path(kept) / "data" / "balm.db").is_file() and (Path(kept) / "master.key").stat().st_size == 32
    assert oct(Path(kept).stat().st_mode & 0o777) == "0o700"


def test_usage_errors_refuse_before_anything_is_created(world):
    for args in (["--only", "no-such-feature"], ["--max-inflight", "0"]):
        proc = world.run(*args)
        assert proc.returncode == 2 and "REFUSED" in proc.stderr
    missing = subprocess.run([sys.executable, "-m", "deploy.ai_selfcheck", "--env-file",
                              str(world.tmp_path / "absent.env")], cwd=ROOT, capture_output=True, text=True)
    assert missing.returncode == 2 and "cannot read the env file" in missing.stderr
    no_env = subprocess.run([sys.executable, "-m", "deploy.ai_selfcheck"], cwd=ROOT, capture_output=True, text=True)
    assert no_env.returncode == 2 and "--env-file is required" in no_env.stderr
    assert leftovers(world.scratch) == [] and world.services.requests == []


def test_an_env_file_the_portal_would_not_start_with_is_refused(world):
    path = world.env_file("dev")
    path.write_text(path.read_text().replace("BALM_AI_ALLOWLIST=", "BALM_AI_ALLOWLIST_OFF="))
    proc = subprocess.run([sys.executable, "-m", "deploy.ai_selfcheck", "--env-file", str(path),
                           "--tmp-root", str(world.scratch)], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 2 and "does not give a startable configuration" in proc.stderr
    assert leftovers(world.scratch) == [], "the folder made before validation is removed again"


def test_list_names_every_feature_without_an_env_file():
    proc = subprocess.run([sys.executable, "-m", "deploy.ai_selfcheck", "--list"], cwd=ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 0
    for feature in sc.FEATURES:
        assert feature.id in proc.stdout and feature.caller in proc.stdout


# ------------------------------------------------------------------- pieces
def test_env_file_is_read_like_a_systemd_environment_file(tmp_path):
    path = tmp_path / "x.env"
    path.write_text('# comment\n; other comment\n\nBALM_ENV="prod"\nBALM_AI_BASE=http://gate.test:4000\n'
                    "BALM_LIT_BASE='http://lit.test:8090'\nBALM_EMPTY=\"\"\nnot a pair\n1BAD=x\n"
                    'BALM_QUOTED="a \\"b\\" c"\n  BALM_SPACED = "v"  \n')
    assert sc.read_env_file(path) == {
        "BALM_ENV": "prod", "BALM_AI_BASE": "http://gate.test:4000", "BALM_LIT_BASE": "http://lit.test:8090",
        "BALM_EMPTY": "", "BALM_QUOTED": 'a "b" c', "BALM_SPACED": "v"}


@pytest.fixture()
def restored_environ():
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def test_only_the_applications_own_variables_are_taken_and_the_data_dir_is_replaced(tmp_path, restored_environ):
    from balm.core.config import ENV_DEFAULTS

    os.environ["BALM_GENOMICS_REF"] = "/somewhere/real.sqlite"
    os.environ["BALM_ANCHOR_MODE"] = "mainnet"
    tmp = sc.make_tmp(str(tmp_path / "real"), str(tmp_path))
    settings = sc.build_settings({"BALM_ENV": "dev", "BALM_DATA_DIR": str(tmp_path / "real"),
                                  "BALM_MASTER_KEY_FILE": str(tmp_path / "real.key"),
                                  "BALM_PUBLIC_ORIGIN": "http://127.0.0.1:8700", "BALM_ANCHOR_MODE": "mainnet",
                                  "BALM_GENOMICS_REF": "/somewhere/real.sqlite"}, tmp)
    assert settings.env == "dev" and settings.anchor_mode == "prepare"
    assert Path(settings.data_dir) == tmp / "data" and Path(settings.master_key_file) == tmp / "master.key"
    assert (tmp / "master.key").stat().st_size == 32 and (tmp / "master.key").stat().st_mode & 0o777 == 0o400
    names = {name for name, _ in ENV_DEFAULTS}
    assert {n for n in os.environ if n.startswith("BALM_")} <= names
    assert not (tmp_path / "real").exists() and not (tmp_path / "real.key").exists()


def test_inside_check_covers_equal_nested_and_symlinked_paths(tmp_path):
    real = tmp_path / "real"
    (real / "deep").mkdir(parents=True)
    (tmp_path / "link").symlink_to(real / "deep", target_is_directory=True)
    assert sc.is_inside(real, real) and sc.is_inside(real / "deep", real) and sc.is_inside(tmp_path / "link", real)
    assert not sc.is_inside(tmp_path, real) and not sc.is_inside(tmp_path / "real-other", real)
    with pytest.raises(sc.Refused):
        sc.make_tmp(str(real), str(real / "deep"))
    with pytest.raises(sc.Refused):
        sc.make_tmp(str(real), str(tmp_path / "link"))
    assert list((real / "deep").iterdir()) == []


def test_feature_selection_dependencies_and_slow_runs():
    ids = [f.id for f in sc.FEATURES]
    chosen, left_out = sc.select([], False)
    assert [f.id for f in chosen] == ids and left_out == {}
    chosen, left_out = sc.select([], True)
    assert "swarm" not in [f.id for f in chosen] and left_out == {"swarm": "left out by --skip-slow"}
    assert [f.id for f in sc.FEATURES if f.slow] == ["swarm"]
    chosen, _ = sc.select(["imaging.report_check"], False)
    assert [f.id for f in chosen] == ["imaging.read", "imaging.report_check"]
    chosen, _ = sc.select(["lit_team.cite", "library.cite"], True)
    assert [f.id for f in chosen] == ["library.search", "library.cite", "lit_team", "lit_team.cite"]
    assert [f.id for f in sc.select(["swarm"], True)[0]] == ["swarm"], "asked for by name, it runs"
    with pytest.raises(sc.Refused):
        sc.select(["nope"], False)


def test_synthetic_lab_pdf_has_a_text_layer_the_lab_parser_reads():
    from balm.lanes.labs.engine import parse, pdf_text

    pdf = sc.synthetic_pdf(sc.lab_report_lines())
    assert pdf.startswith(b"%PDF-") and pdf_text.has_text_layer(pdf)
    doc = pdf_text.to_doc_text(pdf)
    assert doc.collected_hint == "2026-09-08"
    rows, _notes = parse.parse_pages(doc)
    assert [(r.name_raw, r.value_raw, r.unit_raw) for r in rows] == [(n, v, u) for n, v, _f, _r, u in sc.LAB_ROWS]


def test_synthetic_pictures_are_what_the_lanes_accept():
    import pydicom
    from PIL import Image

    png = Image.open(io.BytesIO(sc.synthetic_lab_png()))
    assert png.format == "PNG" and png.size[0] >= 1000
    ds = pydicom.dcmread(io.BytesIO(sc.synthetic_dicom()))
    assert (ds.Modality, ds.Rows, ds.Columns, ds.BitsAllocated) == ("CR", 512, 512, 16)
    assert str(ds.PatientName) == "SYNTHETIC^SELFCHECK" and ds.pixel_array.max() > ds.pixel_array.min()


def test_a_stored_image_read_is_judged_by_the_fields_its_draft_carries():
    """Both draft shapes: two reads per series (E18) and the threaded read (E19)."""
    history = {"attached": True, "why_not": ""}
    e18 = {"version": 2, "status": "ok", "findings": [{}], "history": history,
           "coverage": {"series_total": 2, "series_read": 2, "series_compared": 2, "pictures_read": 9},
           "series": [{"status": "read", "reason": ""}, {"status": "read", "reason": ""}]}
    facts, code, _ = sc.imaging_draft_problem(e18)
    assert code == "" and facts["series_compared"] == 2 and facts["history_attached"] is True
    one_unread = {**e18, "coverage": {**e18["coverage"], "series_read": 1},
                  "series": [{"status": "unread", "reason": "the AI took too long to answer"}]}
    assert sc.imaging_draft_problem(one_unread)[1:] == ("unusable_reply", "the AI took too long to answer")
    not_compared = {**e18, "coverage": {**e18["coverage"], "series_compared": 1}}
    assert sc.imaging_draft_problem(not_compared)[1] == "unusable_reply"
    no_record = {**e18, "history": {"attached": False, "why_not": "consent"}}
    assert sc.imaging_draft_problem(no_record)[1] == "history_not_attached"

    e19 = {"version": 3, "status": "ok", "findings": [{}], "history": history,
           "pictures_only": {"status": "ok"}, "reconciliation": {"status": "ok", "reason": ""},
           "turns": [{"status": "answered", "reason": ""}], "cost": {"calls": 3, "calls_failed": 0},
           "coverage": {"series_total": 3, "series_read": 1, "pictures_read": 16}, "series": []}
    facts, code, _ = sc.imaging_draft_problem(e19)
    assert code == "" and facts["turns_answered"] == 1 and facts["record_comparison"] == "ok"
    no_verdict = {**e19, "status": "empty", "pictures_only": {"status": "failed", "reason": "the AI was not available"}}
    assert sc.imaging_draft_problem(no_verdict)[1:] == ("unusable_reply", "the AI was not available")
    lost_turn = {**e19, "turns": e19["turns"] + [{"status": "failed", "reason": "the AI's answer was cut off"}]}
    assert sc.imaging_draft_problem(lost_turn)[1:] == ("unusable_reply", "the AI's answer was cut off")
    failed_call = {**e19, "cost": {"calls": 4, "calls_failed": 1}}
    assert sc.imaging_draft_problem(failed_call)[1] == "unusable_reply"
    record_failed = {**e19, "reconciliation": {"status": "failed", "reason": "The AI did not answer when shown your record."}}
    assert sc.imaging_draft_problem(record_failed)[1:] == (
        "unusable_reply", "The AI did not answer when shown your record.")
    assert sc.imaging_draft_problem({})[1] == "unusable_reply"


def test_failed_job_errors_map_to_the_applications_codes():
    from balm.core import ai

    assert sc.job_error("AITimeout: service did not answer in time: ReadTimeout") == (
        "ai_timeout", ai.ERROR_MESSAGES["ai_timeout"])
    assert sc.job_error("AITruncated: the model returned no answer")[0] == "ai_truncated"
    assert sc.job_error("DeploymentRefused: gate returned an unexpected deployment") == (
        "ai_unavailable", ai.ERROR_MESSAGES["ai_unavailable"])
    assert sc.job_error("ValueError: no pictures to read")[0] == "job_failed"
    assert sc.job_error(None)[0] == "job_failed"


def test_the_key_filter_removes_the_key_from_any_text(tmp_path):
    key = tmp_path / "k"
    key.write_text(GATE_KEY + "\n")
    assert sc.Redactor(str(key)).clean(f"gate said Bearer {GATE_KEY} no") == "gate said Bearer [gate key removed] no"
    assert sc.Redactor("").clean("unchanged") == "unchanged"
    assert sc.Redactor(str(tmp_path / "absent")).clean("unchanged") == "unchanged"


def test_table_has_one_row_per_feature_with_the_asked_for_columns():
    ok = sc.Result("a.ok", "t", "c", sc.OK, reached=True, answered=["alias > dep"], seconds=1.25, calls=1,
                   tokens_in=1200, tokens_out=34, usable=True).as_dict()
    bad = sc.Result("b.bad", "t", "c", sc.FAIL, reached=False, not_reached=["gate"], seconds=0.5, usable=False,
                    error_code="ai_unavailable", error_message="AI temporarily unavailable",
                    cause="AIUnavailable: gate unreachable: ConnectError").as_dict()
    off = sc.Result("c.off", "t", "c", sc.OFF, error_message="not configured").as_dict()
    text = sc.render_table({"features": [ok, bad, off], "ok": False, "environment": "prod", "gate": "g:1",
                            "literature": "l:2", "chat_alias": "x", "vision_alias": "y", "reason_alias": "z",
                            "deployment_check": True, "seconds": 3.0, "peak_inflight": 1,
                            "counts": {"ok": 1, "FAIL": 1, "off": 1, "skipped": 0}, "tmp_kept": None})
    lines = text.splitlines()
    header = next(ln for ln in lines if ln.startswith("feature"))
    assert header.split() == ["feature", "result", "reached", "alias", ">", "deployment", "seconds", "tokens",
                              "in/out", "usable", "error"]
    assert re.search(r"^a\.ok\s+ok\s+yes\s+alias > dep\s+1\.2\s+1,200/34\s+yes$", text, re.M)
    assert re.search(r"^b\.bad\s+FAIL\s+no \(gate\)\s+-\s+0\.5\s+-\s+no\s+ai_unavailable: AI temporarily "
                     r"unavailable \[AIUnavailable: gate unreachable: ConnectError\]$", text, re.M)
    assert re.search(r"^c\.off\s+off\s+.*not configured$", text, re.M)
    assert "RESULT: FAILED" in text


# -------------------------------------------- it ships, and it stays complete
def test_self_check_ships_in_releases_and_never_imports_the_qa_harness():
    names = [n for n in (ROOT / "deploy/release-paths.txt").read_text().splitlines() if n and not n.startswith("#")]
    assert names.count("deploy/ai_selfcheck.py") == 1 and release.allowed("deploy/ai_selfcheck.py")
    tree = ast.parse((ROOT / "deploy/ai_selfcheck.py").read_bytes())
    imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    imports.update(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names)
    assert not any(m == "balm.testing" or m.startswith(("balm.testing.", "tests")) or m in ("pytest", "reportlab")
                   for m in imports)
    assert "ai_selfcheck" in (ROOT / "deploy/README-DEPLOY.md").read_text()


def _reaches_ai(tree: ast.AST) -> bool:
    """Does this module call the AI client, the literature client or the egress
    helpers? Read from the syntax tree, so a docstring showing a call is not one."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("_http_get", "_http_post") \
                and isinstance(node.value, ast.Name) and node.value.id == "ai_mod":
            return True
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = node.func.value
        name = owner.attr if isinstance(owner, ast.Attribute) else owner.id if isinstance(owner, ast.Name) else ""
        if node.func.attr in ("chat", "vision", "embed", "semantic_embed", "rerank") and name == "ai":
            return True
        if node.func.attr in ("search", "similar", "cite", "doc", "stats") and name in ("lit", "client"):
            return True
    return False


def test_it_runs_from_an_installed_release_and_leaves_the_release_as_it_was(world, tmp_path):
    """Built from the reviewed path list and unpacked the way install.sh does:
    no tests/, no QA harness. The run must import everything it needs from the
    release, and the release must still pass its own membership check after:
    `python -m` would otherwise leave deploy/__pycache__ behind when the tree
    is writable (run as root), and rollback/switch refuse such a tree."""
    archive = tmp_path / "selfcheck-closure.tar.gz"
    release.build(ROOT, archive, ROOT / "deploy/release-paths.txt", "0" * 40)
    releases = tmp_path / "releases"
    release.unpack(archive, releases, release.digest(archive.read_bytes()))
    (tree,) = releases.iterdir()
    before = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*"))
    assert "deploy/ai_selfcheck.py" in before and "balm/testing.py" not in before
    assert not (tree / "tests").exists()
    proc = world.run("--only", "health,insights.explain,imaging.read", cwd=tree)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "3 ok, 0 failed" in proc.stdout
    assert sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*")) == before
    release.verify_tree(tree)
    assert leftovers(world.scratch) == []


def test_every_caller_of_a_model_or_the_literature_service_has_a_feature():
    """A new AI caller under balm/ must get a row in the self-check: every
    module that calls the AI client (chat, reason and vision roles, embeddings),
    the literature client or the egress helpers has to be named by a feature."""
    callers = set()
    for path in (ROOT / "balm").rglob("*.py"):
        name = path.relative_to(ROOT).as_posix()
        if name in ("balm/core/ai.py", "balm/testing.py") or "__pycache__" in path.parts:
            continue
        if _reaches_ai(ast.parse(path.read_bytes())):
            callers.add(name)
    assert len(callers) >= 14, f"the scan no longer finds the known callers: {sorted(callers)}"
    named = " ".join(f.caller for f in sc.FEATURES)
    assert sorted(c for c in callers if c not in named) == []
    for feature in sc.FEATURES:  # and the file a feature names first exists
        assert (ROOT / feature.caller.split(" ")[0]).is_file(), feature.caller


def test_recorder_stands_on_the_one_outbound_core_and_its_wording():
    """The self-check observes balm.core.ai._request. If that seam or the texts
    it sorts 'never sent' from 'answered' by change, this fails before a
    production run reports nonsense."""
    from balm.core import ai

    source = inspect.getsource(ai)
    assert list(inspect.signature(ai._request).parameters)[:2] == ["method", "url"]
    assert "_request(\"POST\", url" in source and "_request(\"GET\", url" in source
    for prefix in sc._NOT_SENT:
        assert prefix in source, prefix
    assert issubclass(ai.AITimeout, ai.AIUnavailable) and issubclass(ai.EgressRefused, ai.AIUnavailable)
    assert set(ai.DEPLOYMENT_IDS) == {"chat-model", "chat-model-longctx"}
