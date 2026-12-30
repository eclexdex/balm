"""Interview state machine (spine-interview).

Event-sourced: every state change is ONE transcript event, applied by the same `_apply()` both live
and on replay, so a restart (or kill -9) rebuilds exactly the state that was durably written.
Write-ahead ordering inside a turn:  user_answer -> (rail crisis | extract -> rails -> [skip/
section_complete]* -> ask) -> assistant.  A crash at any point leaves a consistent prefix, and
/resume finishes the job (re-processes an unprocessed answer, or asks the next question) without
re-asking anything already answered.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import rails
from .chain import EzraChain, utc_now
from .fhir import Medplum, build_qr, build_questionnaire, sha256_json, validate_qr
from .gate import Gate, GateError, parse_json_object
from .plans import Plan, Prompts, Question
from .runtime_hook import RuntimeHook
from .store import Transcript, atomic_write_json, line_sha

INTENTS = {"answer", "dont_know", "decline", "unclear", "why", "advice_request"}
ACCEPTED = {"answer", "dont_know", "decline", "unclear_final"}
SUBJECT_RX = re.compile(r"^Patient/[A-Za-z0-9\-\.]{1,64}$")
CASE_RX = re.compile(r"^BS-\d{8}-[0-9a-f]{4}$")
SID_RX = re.compile(r"^IVS-\d{8}-[0-9a-f]{6}$")


class ApiError(Exception):
    def __init__(self, status: int, error: str, **extra: Any):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


@dataclass
class Session:
    session_id: str
    transcript: Transcript
    lock: threading.Lock = field(default_factory=threading.Lock)
    interview_id: str = ""
    subject_ref: str = ""
    case_id: str | None = None
    start_section: str = ""
    sections_plan: list[str] = field(default_factory=list)
    token_sha256: str = ""
    started_epoch: float = 0.0
    status: str = "open"            # open | paused_crisis | paused | completed
    pending: str | None = None      # question id currently awaiting an answer
    current_section: str | None = None
    answered: dict[str, dict] = field(default_factory=dict)
    asks: list[dict] = field(default_factory=list)
    reasks: dict[str, int] = field(default_factory=dict)
    unprocessed: dict | None = None
    turns: int = 0
    completed: dict[str, dict] = field(default_factory=dict)
    flags: list[dict] = field(default_factory=list)
    break_suggested: bool = False
    completion: dict | None = None
    last_message: dict | None = None

    @property
    def chain_case(self) -> str:
        return self.case_id or f"UNBOUND:{self.interview_id}"


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


class Engine:
    def __init__(self, state_dir: Path, chain_path: Path, logs_dir: Path, *, test_mode: bool = False,
                 gate: Gate | None = None, medplum: Medplum | None = None, hook: RuntimeHook | None = None):
        self.state_dir = Path(state_dir)
        self.logs_dir = Path(logs_dir)
        self.plan = Plan()
        self.prompts = Prompts()
        self.chain = EzraChain(chain_path)
        self.chain_path = Path(chain_path)
        self.test_mode = test_mode
        self.gate = gate or Gate(usage_log=self.logs_dir / "gate-usage.jsonl")
        self.medplum_enabled = os.environ.get("INTERVIEW_MEDPLUM", "1") == "1"
        self.medplum = medplum or Medplum()
        self.verify_subject = os.environ.get("INTERVIEW_VERIFY_SUBJECT", "1") == "1"
        self.hook = hook or RuntimeHook(outbox=self.logs_dir / "runtime-hook-outbox.jsonl")
        self.sessions: dict[str, Session] = {}
        self._reg_lock = threading.Lock()
        self.questionnaires_published: dict[str, Any] = {}
        self._replay_all()

    # ------------------------------------------------------------------ replay / apply
    def _sdir(self, sid: str) -> Path:
        return self.state_dir / "sessions" / sid

    def _replay_all(self) -> None:
        base = self.state_dir / "sessions"
        if not base.exists():
            return
        for d in sorted(base.iterdir()):
            tp = d / "transcript.jsonl"
            if not tp.exists() or not SID_RX.match(d.name):
                continue
            s = Session(session_id=d.name, transcript=Transcript(tp))
            for ev in s.transcript.events():
                self._apply(s, ev)
            self.sessions[s.session_id] = s

    def _apply(self, s: Session, ev: dict) -> None:
        t = ev["type"]
        if t == "session_open":
            s.interview_id, s.subject_ref, s.case_id = ev["interview_id"], ev["subject_ref"], ev.get("case_id")
            s.start_section, s.sections_plan = ev["start_section"], list(ev["sections_plan"])
            s.token_sha256, s.started_epoch, s.status = ev["token_sha256"], float(ev["created_epoch"]), "open"
        elif t == "ask":
            s.pending, s.current_section = ev["question_id"], ev["section"]
            s.asks.append({"question_id": ev["question_id"], "reason": ev["reason"], "seq": ev["seq"]})
        elif t == "user_answer":
            s.unprocessed = {"question_id": ev["question_id"], "turn": ev["turn"], "text": ev["text"], "seq": ev["seq"]}
            s.turns = max(s.turns, ev["turn"])
        elif t == "extract":
            s.unprocessed = None
            if ev["accepted"]:
                s.answered[ev["question_id"]] = {"intent": ev["intent"], "value": ev.get("value"), "turn": ev["turn"]}
                if s.pending == ev["question_id"]:
                    s.pending = None
            elif ev["intent"] == "unclear":
                s.reasks[ev["question_id"]] = s.reasks.get(ev["question_id"], 0) + 1
        elif t == "skip":
            s.answered[ev["question_id"]] = {"intent": "skipped", "value": None, "reason": ev["reason"]}
        elif t == "rail":
            if ev["rail"] == "crisis":
                s.unprocessed = None
                s.status = "paused_crisis"
            s.flags.append({k: ev.get(k) for k in ("rail", "categories", "question_id", "turn", "ts", "source")})
        elif t == "crisis_ack":
            s.unprocessed = None
            s.status = "open" if ev["choice"] in ("continue", "resume") else "paused"
        elif t == "assistant":
            s.last_message = {"kind": ev["kind"], "text": ev["text"]}
        elif t == "section_complete":
            s.completed[ev["section"]] = {k: ev.get(k) for k in (
                "qr_ref", "qr_sha256", "local_path", "schema_valid", "fhir_validate", "store_ok")}
        elif t == "section_store_retry":
            s.completed[ev["section"]].update({"qr_ref": ev.get("qr_ref"), "store_ok": ev.get("store_ok")})
        elif t == "time_guidance":
            s.break_suggested = True
        elif t == "resumed":
            if s.status == "paused":
                s.status = "open"
        elif t == "case_bound":
            s.case_id = ev["case_id"]
        elif t == "session_complete":
            s.status = "completed"
            s.completion = {k: ev.get(k) for k in ("interview_id", "questionnaire_response_refs",
                                                   "sections_completed", "sections_remaining", "runtime_hook")}

    def _emit(self, s: Session, etype: str, **fields: Any) -> tuple[dict, str]:
        ev, lsha = s.transcript.append(etype, **fields)
        self._apply(s, ev)
        return ev, lsha

    def _chain(self, s: Session, event: str, payload: dict) -> dict:
        return self.chain.log(s.chain_case, event, payload)

    def _write_extract(self, s: Session) -> None:
        secs = {}
        for sec in self.plan.order:
            qids = [q.id for q in self.plan.sections[sec].questions]
            ans = {q: s.answered[q] for q in qids if q in s.answered}
            status = "complete" if sec in s.completed else ("in_progress" if ans or s.current_section == sec else "not_started")
            secs[sec] = {"status": status, "qr_ref": (s.completed.get(sec) or {}).get("qr_ref"), "answers": ans}
        atomic_write_json(self._sdir(s.session_id) / "extract.json", {
            "interview_id": s.interview_id, "session_id": s.session_id, "subject_ref": s.subject_ref,
            "case_id": s.case_id, "status": s.status, "updated_ts": utc_now(), "turns": s.turns,
            "pending_question": s.pending, "sections": secs, "flags": s.flags,
            "transcript_seq": s.transcript.seq, "transcript_head_sha256": s.transcript.prev})

    # ------------------------------------------------------------------ helpers
    def get(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if not s:
            raise ApiError(404, "session_not_found")
        return s

    def check_session_token(self, sid: str, token: str) -> bool:
        s = self.sessions.get(sid)
        return bool(s and token and secrets.compare_digest(
            hashlib.sha256(token.encode()).hexdigest(), s.token_sha256))

    def _elapsed(self, s: Session) -> float:
        return round(time.time() - s.started_epoch, 1)

    def _interview_sessions(self, interview_id: str) -> list[Session]:
        return [x for x in self.sessions.values() if x.interview_id == interview_id]

    def _interview_completed(self, interview_id: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for x in sorted(self._interview_sessions(interview_id), key=lambda z: z.started_epoch):
            for sec, info in x.completed.items():
                out[sec] = dict(info, session_id=x.session_id)
        return out

    def _question_public(self, q: Question) -> dict:
        sec = self.plan.sections[q.section]
        idx = [x.id for x in sec.questions].index(q.id) + 1
        return q.public(idx, len(sec.questions), sec.title)

    def _progress(self, s: Session) -> dict:
        done = self._interview_completed(s.interview_id)
        return {"sections_completed": [x for x in self.plan.order if x in done],
                "sections_remaining": [x for x in self.plan.order if x not in done]}

    def _resp(self, s: Session, rtype: str, parts: list[str], *, question: Question | None = None,
              re_presented: bool = False, **extra: Any) -> dict:
        msg = " ".join(p.strip() for p in parts if p and p.strip())
        kind = rtype
        self._emit(s, "assistant", kind=kind, text=msg,
                   question_id=question.id if question else None)
        r = {"session_id": s.session_id, "interview_id": s.interview_id, "type": rtype, "message": msg,
             "question": self._question_public(question) if question else None,
             "re_presented": re_presented, "status": s.status, "turn": s.turns,
             "elapsed_s": self._elapsed(s), "guidance": {"max_minutes": self.plan.max_minutes,
                                                         "break_suggested": s.break_suggested},
             "progress": self._progress(s), "flags": [f["rail"] for f in s.flags]}
        r.update(extra)
        self._write_extract(s)
        return r

    def _question_lines(self, q: Question) -> list[str]:
        return [q.text, f"(Why we ask: {q.why})"]

    # ------------------------------------------------------------------ sessions
    def create_session(self, subject_ref: Any, section: Any = None, case_id: Any = None) -> tuple[int, dict]:
        if not isinstance(subject_ref, str) or not SUBJECT_RX.match(subject_ref):
            raise ApiError(422, "subject_ref must look like Patient/<id>")
        if section is not None and section not in self.plan.sections:
            raise ApiError(422, "unknown section", allowed=self.plan.order)
        if case_id is not None and (not isinstance(case_id, str) or not CASE_RX.match(case_id)):
            raise ApiError(422, "case_id must look like BS-<yyyymmdd>-<4hex>")
        with self._reg_lock:
            mine = [x for x in self.sessions.values() if x.subject_ref == subject_ref]
            open_s = [x for x in mine if x.status != "completed"]
            if open_s:
                s = max(open_s, key=lambda z: z.started_epoch)
                with s.lock:
                    r = self._resume_locked(s)
                r["existing_session"] = True
                return 200, r
            if self.verify_subject and self.medplum_enabled:
                try:
                    found = self.medplum.exists(subject_ref)
                except Exception as e:
                    raise ApiError(503, "medplum_unavailable", detail=type(e).__name__)
                if not found:
                    raise ApiError(404, "subject_not_found_in_medplum")
            interview_id = mine[0].interview_id if mine else f"IV-{_today()}-{secrets.token_hex(2)}"
            done = self._interview_completed(interview_id)
            start = section or next((x for x in self.plan.order if x not in done), None)
            if start is None:
                raise ApiError(409, "interview_already_complete", interview_id=interview_id)
            if start in done:
                raise ApiError(409, "section_already_complete", section=start,
                               next_incomplete=next((x for x in self.plan.order if x not in done), None))
            rest = [x for x in self.plan.order if x != start and x not in done]
            idx = self.plan.order.index(start)
            sections_plan = [start] + [x for x in rest if self.plan.order.index(x) > idx] + \
                            [x for x in rest if self.plan.order.index(x) < idx]
            sid = f"IVS-{_today()}-{secrets.token_hex(3)}"
            while sid in self.sessions:
                sid = f"IVS-{_today()}-{secrets.token_hex(3)}"
            token = secrets.token_urlsafe(24)
            s = Session(session_id=sid, transcript=Transcript(self._sdir(sid) / "transcript.jsonl"))
            self.sessions[sid] = s
        with s.lock:
            ev, lsha = self._emit(s, "session_open", session_id=sid, interview_id=interview_id,
                                  subject_ref=subject_ref, case_id=case_id, start_section=start,
                                  sections_plan=sections_plan, plan_id=self.plan.plan_id,
                                  plan_version=self.plan.version, plan_sha256=self.plan.sha256,
                                  prompts=self.prompts.manifest(), model=self.gate.model,
                                  token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                                  created_epoch=time.time(), max_minutes=self.plan.max_minutes)
            self._chain(s, "interview_session_open", {
                "session_id": sid, "interview_id": interview_id, "subject_ref": subject_ref,
                "start_section": start, "plan_version": self.plan.version, "plan_sha256": self.plan.sha256,
                "prompts": self.prompts.manifest(), "transcript_seq": ev["seq"], "transcript_line_sha256": lsha})
            parts = [self.prompts.canned["welcome"]]
            r = self._advance(s, parts)
        r["session_token"] = token   # shown once; only its sha256 is stored
        r["deep_link_path"] = f"/i/{sid}#t={token}"   # patient page; key rides in the URL fragment
        return 201, r

    # ------------------------------------------------------------------ advance
    def _next(self, s: Session) -> tuple[str, str | None, Question | None]:
        for sec in s.sections_plan:
            if sec in self._interview_completed(s.interview_id):
                continue
            for q in self.plan.sections[sec].questions:
                if q.id in s.answered:
                    continue
                if q.skip_if:
                    dep = s.answered.get(q.skip_if["question"])
                    if dep and dep.get("intent") == "answer" and dep.get("value") == q.skip_if["equals"]:
                        return "skip", sec, q
                return "ask", sec, q
            return "section_done", sec, None
        return "all_done", None, None

    def _advance(self, s: Session, parts: list[str], **extra: Any) -> dict:
        sections_done_now = []
        while True:
            kind, sec, q = self._next(s)
            if kind == "skip":
                self._emit(s, "skip", question_id=q.id, reason=f"skip_if {q.skip_if}")
                continue
            if kind == "section_done":
                info = self._complete_section(s, sec)
                sections_done_now.append(dict(info, section=sec))
                parts.append(self.prompts.canned["section_done"].format(title=self.plan.sections[sec].title))
                el = self._elapsed(s)
                if el >= self.plan.max_minutes * 60:
                    self._emit(s, "time_guidance", elapsed_s=el, max_minutes=self.plan.max_minutes)
                    mins = max(1, round(el / 60))
                    parts.append(self.prompts.canned["break_suggest"].format(
                        duration="1 minute" if mins == 1 else f"{mins} minutes"))
                continue
            if kind == "ask":
                if s.current_section != sec:
                    parts.append(self.plan.sections[sec].intro)
                self._emit(s, "ask", question_id=q.id, section=sec, reason="first", text=q.text, why=q.why)
                parts.extend(self._question_lines(q))
                rtype = "section_complete" if sections_done_now else "next_question"
                return self._resp(s, rtype, parts, question=q, sections_completed_now=sections_done_now, **extra)
            parts.append(self.prompts.canned["all_done"])
            s.pending = None
            return self._resp(s, "all_sections_complete", parts, sections_completed_now=sections_done_now, **extra)

    def _complete_section(self, s: Session, sec: str) -> dict:
        qids = [q.id for q in self.plan.sections[sec].questions]
        answers = {k: v for k, v in s.answered.items() if k in qids}
        qr = build_qr(self.plan, sec, session_id=s.session_id, interview_id=s.interview_id,
                      subject_ref=s.subject_ref, answers=answers,
                      authored=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        errors = validate_qr(qr, sec)
        rel = Path("qr") / s.session_id / f"{sec}.json"
        atomic_write_json(self.state_dir / rel, qr)
        qr_sha = sha256_json(qr)
        fhir_validate: dict[str, Any] = {"attempted": False}
        qr_ref, store_ok, store_err = None, False, None
        if errors:
            store_err = "schema_invalid: not stored"
        elif self.medplum_enabled:
            try:
                self._publish_questionnaire(sec)
                st, issues = self.medplum.validate(qr)
                bad = [i for i in issues if i.get("severity") in ("error", "fatal")]
                fhir_validate = {"attempted": True, "http": st, "errors": [
                    (i.get("details") or {}).get("text") or i.get("diagnostics") for i in bad][:5],
                    "ok": st == 200 and not bad}
                if fhir_validate["ok"]:
                    st2, res = self.medplum.create(qr)
                    if st2 == 201 and isinstance(res, dict) and res.get("id"):
                        qr_ref, store_ok = f"QuestionnaireResponse/{res['id']}", True
                    else:
                        store_err = f"create http {st2}"
                else:
                    store_err = "fhir $validate failed"
            except Exception as e:  # Medplum down -> section still completes locally; /complete retries
                store_err = f"{type(e).__name__}: {str(e)[:120]}"
        else:
            store_err = "INTERVIEW_MEDPLUM=0"
        ev, lsha = self._emit(s, "section_complete", section=sec, qr_ref=qr_ref, qr_sha256=qr_sha,
                              local_path=str(rel), schema_valid=not errors, schema_errors=errors[:10],
                              fhir_validate=fhir_validate, store_ok=store_ok, store_error=store_err,
                              n_items=len(qr["item"]))
        self._chain(s, "interview_section_complete", {
            "session_id": s.session_id, "interview_id": s.interview_id, "section": sec, "qr_ref": qr_ref,
            "qr_sha256": qr_sha, "schema_valid": not errors, "fhir_validate_ok": fhir_validate.get("ok"),
            "store_ok": store_ok, "transcript_seq": ev["seq"], "transcript_line_sha256": lsha})
        return {"qr_ref": qr_ref, "schema_valid": not errors, "schema_errors": errors[:10],
                "fhir_validate": fhir_validate, "store_ok": store_ok, "store_error": store_err,
                "qr_sha256": qr_sha, "local_path": str(rel)}

    def _publish_questionnaire(self, sec: str) -> None:
        if os.environ.get("INTERVIEW_PUBLISH_QUESTIONNAIRES", "1") != "1" or sec in self.questionnaires_published:
            return
        qn = build_questionnaire(self.plan, sec)
        st, res = self.medplum.create(qn, if_none_exist=f"url={qn['url']}&version={qn['version']}")
        if st in (200, 201) and isinstance(res, dict):
            self.questionnaires_published[sec] = f"Questionnaire/{res.get('id')}"

    # ------------------------------------------------------------------ turns
    def turn(self, sid: str, answer: Any, *, inject: dict | None = None, fault: str | None = None) -> dict:
        s = self.get(sid)
        if not isinstance(answer, str):
            raise ApiError(422, "answer must be a string")
        answer = answer.strip()
        if len(answer) > 2000:
            raise ApiError(413, "answer too long (max 2000 chars)")
        with s.lock:
            if s.status == "completed":
                raise ApiError(409, "session_completed")
            if s.status == "paused":
                raise ApiError(409, "resume_required", hint="POST /sessions/{id}/resume")
            if s.unprocessed:
                if s.unprocessed["text"] == answer:   # idempotent client retry after a crash
                    return self._handle(s, s.unprocessed["question_id"], answer, s.unprocessed["turn"],
                                        inject, recovered=True)
                raise ApiError(409, "resume_required", hint="POST /sessions/{id}/resume")
            if s.pending is None:
                raise ApiError(409, "resume_required", hint="POST /sessions/{id}/resume")
            turn_no = s.turns + 1
            self._emit(s, "user_answer", question_id=s.pending, turn=turn_no, text=answer,
                       during=s.status)
            if fault == "crash_after_answer_append" and self.test_mode:
                os._exit(137)   # simulated hard crash mid-turn (test mode only)
            return self._handle(s, s.pending, answer, turn_no, inject)

    def _handle(self, s: Session, qid: str, text: str, turn_no: int, inject: dict | None,
                recovered: bool = False, prefix: list[str] | None = None) -> dict:
        seq0 = s.transcript.seq
        parts = list(prefix or [])
        q = self.plan.questions[qid]
        crisis = rails.detect_crisis(text)
        if crisis:
            ev, _ = self._emit(s, "rail", rail="crisis", categories=crisis, question_id=qid, turn=turn_no,
                               source="deterministic")
            self._chain(s, "interview_crisis_flag", {"session_id": s.session_id, "turn": turn_no,
                                                     "question_id": qid, "categories": crisis,
                                                     "transcript_seq": ev["seq"]})
            parts.append(self.prompts.canned["crisis_notice"])
            r = self._resp(s, "crisis_notice", parts, recovered=recovered, crisis_categories=crisis)
            self._chain_turn(s, seq0, turn_no, qid, "crisis")
            return r
        if s.status == "paused_crisis":
            choice = "stop" if rails.wants_stop(text) else "continue"
            self._emit(s, "crisis_ack", choice=choice, turn=turn_no)
            if choice == "stop":
                parts.append(self.prompts.canned["crisis_stop"])
                r = self._resp(s, "paused", parts, recovered=recovered)
            else:
                parts.append(self.prompts.canned["crisis_continue"])
                parts.extend(self._question_lines(q))
                r = self._resp(s, "next_question", parts, question=q, re_presented=True, recovered=recovered)
            self._chain_turn(s, seq0, turn_no, qid, f"crisis_{choice}")
            return r
        return self._interpret(s, q, text, turn_no, inject, parts, seq0, recovered)

    def _llm(self, s: Session, q: Question, text: str, hint: str | None) -> tuple[dict | None, dict]:
        messages = [{"role": "system", "content": self.prompts.system + f"\n\nSession reference: {s.session_id}"},
                    {"role": "user", "content": self.prompts.render_turn(q, text, hint)}]
        meta_all: dict[str, Any] = {"calls": []}
        for attempt in (1, 2):
            try:
                content, meta = self.gate.chat(messages, purpose="interview_turn", session_id=s.session_id)
            except GateError as e:
                meta_all["error"] = str(e)[:200]
                return None, meta_all
            meta_all["calls"].append({k: meta.get(k) for k in (
                "litellm_call_id", "litellm_model_id", "litellm_model_group", "response_model", "prompt_tokens",
                "completion_tokens", "total_tokens", "latency_ms", "served_by_private_host")})
            obj = parse_json_object(content)
            if obj is not None:
                return obj, meta_all
            messages = messages + [{"role": "assistant", "content": content[:2000]},
                                   {"role": "user", "content": "That was not valid JSON. Return only the JSON object."}]
        return None, meta_all

    @staticmethod
    def _norm_llm(obj: dict | None) -> dict | None:
        if not isinstance(obj, dict):
            return None
        intent = str(obj.get("intent") or "").strip().lower().replace(" ", "_").replace("'", "")
        intent = {"dontknow": "dont_know", "unknown": "dont_know", "not_sure": "dont_know", "skip": "decline",
                  "advice": "advice_request", "question": "why"}.get(intent, intent)
        if intent not in INTENTS:
            intent = "unclear"
        adv = obj.get("advice_request")
        adv = adv is True or (isinstance(adv, str) and adv.strip().lower() in ("true", "yes"))
        return {"intent": intent, "value": obj.get("value"), "advice_request": adv,
                "ack": str(obj.get("ack") or "").strip()[:300], "clarify": str(obj.get("clarify") or "").strip()[:400]}

    def _normalize_value(self, q: Question, v: Any, text: str) -> tuple[bool, Any, str]:
        t = rails.norm(text)
        if q.type == "text":
            if v is None or isinstance(v, (dict, list)) or not str(v).strip():
                return False, None, "empty"
            sv = re.sub(r"\s+", " ", str(v)).strip()[:1000]
            if not rails.grounded(sv, text, min_ratio=0.5):
                return True, text.strip()[:1000], "verbatim_fallback"
            return True, sv, "llm"
        if q.type in ("year", "integer"):
            n = None
            if isinstance(v, bool):
                v = None
            if isinstance(v, (int, float)):
                n = int(v)
            elif isinstance(v, str) and re.fullmatch(r"\s*\d{1,4}\s*", v):
                n = int(v)
            if q.type == "year":
                yrs = re.findall(r"\b(19\d{2}|20\d{2})\b", t)
                if n is None and len(set(yrs)) == 1:
                    n = int(yrs[0])
                ok = n is not None and 1900 <= n <= datetime.now(timezone.utc).year and (not yrs or str(n) in yrs)
                return (True, n, "llm") if ok else (False, None, "bad_year")
            if n is None:
                nums = re.findall(r"\b\d+\b", t)
                words = {"zero": 0, "none": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                         "seven": 7, "every": 7}
                if len(nums) == 1:
                    n = int(nums[0])
                else:
                    hits = [words[w] for w in re.findall(r"[a-z]+", t) if w in words]
                    n = hits[0] if len(set(hits)) == 1 else None
            lo, hi = (q.min if q.min is not None else -10**9), (q.max if q.max is not None else 10**9)
            return (True, n, "llm") if n is not None and lo <= n <= hi else (False, None, "bad_integer")
        if q.type == "boolean":
            if isinstance(v, bool):
                return True, v, "llm"
            sv = str(v or "").strip().lower()
            if sv in ("yes", "true", "y"):
                return True, True, "llm"
            if sv in ("no", "false", "n"):
                return True, False, "llm"
            if re.match(r"^(yes|yeah|yep|yup|i do|sure|correct)\b", t):
                return True, True, "deterministic"
            if re.match(r"^(no|nope|none|nah|i don't|i do not|not any)\b", t):
                return True, False, "deterministic"
            return False, None, "bad_boolean"
        if q.type == "choice":
            codes = {o["code"]: o for o in q.options}
            sv = str(v or "").strip().lower()
            if sv in codes:
                return True, sv, "llm"
            for o in q.options:
                if sv == o["display"].lower():
                    return True, o["code"], "llm"
            hits = [o["code"] for o in q.options if re.search(r"\b" + o["code"] + r"\b", t)]
            if len(hits) == 1:
                return True, hits[0], "deterministic"
            return False, None, "bad_choice"
        return False, None, "unknown_type"

    def _safe_text(self, s: Session, field_name: str, text: str, fallback: str, turn_no: int, qid: str,
                   max_words: int) -> str:
        if not text:
            return fallback
        hits = rails.postfilter(text)
        too_long = len(text.split()) > max_words
        hard = rails.fk_grade(text) > 10
        if hits:
            ev, _ = self._emit(s, "rail", rail="postfilter_block", field=field_name, patterns=hits[:5],
                               question_id=qid, turn=turn_no, source="postfilter")
            self._chain(s, "interview_postfilter_block", {"session_id": s.session_id, "turn": turn_no,
                                                          "question_id": qid, "field": field_name,
                                                          "n_patterns": len(hits), "transcript_seq": ev["seq"]})
            return fallback
        if too_long or hard or "?" in text and field_name == "ack":
            return fallback
        return text

    def _interpret(self, s: Session, q: Question, text: str, turn_no: int, inject: dict | None,
                   parts: list[str], seq0: int, recovered: bool) -> dict:
        hint = rails.hint_intent(text)
        pre_adv = rails.detect_advice_request(text)
        if inject is not None and self.test_mode:
            raw, meta, source = inject, {"calls": [], "injected": True}, "injected"
        else:
            raw, meta = self._llm(s, q, text, hint)
            source = "llm" if raw is not None else "fallback"
        p = self._norm_llm(raw)
        if p is None:   # gate down or unparseable twice: deterministic fallback (hint, else try the raw text)
            p = {"intent": hint or "answer", "value": text if q.type == "text" else None,
                 "advice_request": False, "ack": "", "clarify": ""}
        intent = p["intent"]
        if hint in ("dont_know", "decline") and (intent != "answer" or p["value"] in (None, "")):
            intent = hint
        if hint == "why" and intent != "advice_request" and not pre_adv:
            intent = "why"
        advice = bool(pre_adv) or p["advice_request"] or intent == "advice_request"
        value, vsrc = None, None
        if intent == "answer":
            ok, value, vsrc = self._normalize_value(q, p["value"], text)
            if not ok:
                intent = "unclear"
        if intent == "advice_request":
            intent = "advice_only"
        if intent == "unclear" and s.reasks.get(q.id, 0) >= self.plan.max_reasks:
            intent = "unclear_final"
        accepted = intent in ACCEPTED
        ack_fallback = self.prompts.acks[turn_no % len(self.prompts.acks)]
        # only model text that will actually be SHOWN goes through the post-filter
        ack = self._safe_text(s, "ack", p["ack"], ack_fallback, turn_no, q.id, 20) if intent == "answer" else ""
        clarify = self._safe_text(s, "clarify", p["clarify"], q.reask, turn_no, q.id, 40) if intent == "unclear" else ""
        llm_calls = meta.get("calls", [])
        self._emit(s, "extract", question_id=q.id, turn=turn_no, intent=intent if intent != "advice_only" else "advice_request",
                   value=value if accepted else None, accepted=accepted, source=source, value_source=vsrc,
                   hint=hint, pre_advice=bool(pre_adv), llm_advice=p["advice_request"], llm=llm_calls,
                   llm_error=meta.get("error"))
        if advice:
            src = "both" if (pre_adv and (p["advice_request"] or p["intent"] == "advice_request")) else ("pre" if pre_adv else "llm")
            ev, _ = self._emit(s, "rail", rail="advice_refusal", question_id=q.id, turn=turn_no, source=src,
                               patterns=pre_adv[:3])
            self._chain(s, "interview_advice_refused", {"session_id": s.session_id, "turn": turn_no,
                                                        "question_id": q.id, "source": src,
                                                        "transcript_seq": ev["seq"]})
        extra = {"intent": intent if intent != "advice_only" else "advice_request", "advice_refused": advice,
                 "recovered": recovered}
        if intent == "answer":
            parts.append(ack)
        if advice:
            parts.append(self.prompts.canned["advice_refusal"])
        if intent == "dont_know":
            parts.append(self.prompts.canned["dont_know_ack"])
        elif intent == "decline":
            parts.append(self.prompts.canned["decline_ack"])
        elif intent == "unclear_final":
            parts.append(self.prompts.canned["unclear_giveup"])
        if accepted:
            r = self._advance(s, parts, **extra)
        else:
            if intent == "why":
                reason, lines = "reask_after_why", [self.prompts.canned["why_prefix"], q.why, q.text]
            elif intent == "unclear":
                reason, lines = "reask_unclear", [self.prompts.canned["reask_prefix"], clarify]
            else:
                reason, lines = "reask_after_refusal", [q.text]
            self._emit(s, "ask", question_id=q.id, section=q.section, reason=reason, text=" ".join(lines[-1:]),
                       why=q.why)
            parts.extend(lines)
            if intent != "why":
                parts.append(f"(Why we ask: {q.why})")
            r = self._resp(s, "reask", parts, question=q, re_presented=True, **extra)
        self._chain_turn(s, seq0, turn_no, q.id, extra["intent"])
        return r

    def _chain_turn(self, s: Session, seq0: int, turn_no: int, qid: str, outcome: str) -> None:
        lines = s.transcript.read_raw()
        covered = [raw for ev, raw in lines if ev["seq"] > seq0 - 1 and ev["seq"] <= s.transcript.seq]
        # include the user_answer line (seq0) when it belongs to this turn
        h = hashlib.sha256("".join(line_sha(x) for x in covered).encode()).hexdigest()
        self._chain(s, "interview_turn", {"session_id": s.session_id, "turn": turn_no, "question_id": qid,
                                          "outcome": outcome, "transcript_seq_from": max(1, seq0),
                                          "transcript_seq_to": s.transcript.seq, "transcript_sha256": h})

    # ------------------------------------------------------------------ resume / complete
    def resume(self, sid: str) -> dict:
        s = self.get(sid)
        with s.lock:
            if s.status == "completed":
                raise ApiError(409, "session_completed", completion=s.completion)
            return self._resume_locked(s)

    def _resume_locked(self, s: Session) -> dict:
        ev, lsha = self._emit(s, "resumed", pending_question_id=s.pending,
                              had_unprocessed=bool(s.unprocessed), status_before=s.status)
        self._chain(s, "interview_session_resumed", {"session_id": s.session_id, "pending_question_id": s.pending,
                                                     "had_unprocessed": bool(s.unprocessed),
                                                     "transcript_seq": ev["seq"], "transcript_line_sha256": lsha})
        parts = [self.prompts.canned["resume"]]
        if s.unprocessed:
            u = s.unprocessed
            return self._handle(s, u["question_id"], u["text"], u["turn"], None, recovered=True, prefix=parts)
        if s.status == "paused_crisis":
            self._emit(s, "crisis_ack", choice="resume", turn=s.turns)
            parts.append(self.prompts.canned["crisis_continue"])
        if s.pending is None:
            return self._advance(s, parts, resumed=True)
        q = self.plan.questions[s.pending]
        parts.extend(self._question_lines(q))
        return self._resp(s, "resumed", parts, question=q, re_presented=True, resumed=True)

    def complete(self, sid: str, case_id: Any = None) -> dict:
        s = self.get(sid)
        if case_id is not None and (not isinstance(case_id, str) or not CASE_RX.match(case_id)):
            raise ApiError(422, "case_id must look like BS-<yyyymmdd>-<4hex>")
        with s.lock:
            if s.status == "completed":
                return dict(s.completion or {}, session_id=sid, status="completed", idempotent=True)
            if case_id and case_id != s.case_id:
                self._emit(s, "case_bound", case_id=case_id, via="complete")
            # retry any section that completed locally but failed to store
            for sec, info in list(s.completed.items()):
                if info.get("schema_valid") and not info.get("qr_ref") and self.medplum_enabled:
                    try:
                        qr = json.loads((self.state_dir / info["local_path"]).read_text())
                        st, res = self.medplum.create(qr)
                        ok = st == 201 and isinstance(res, dict) and res.get("id")
                        self._emit(s, "section_store_retry", section=sec, store_ok=bool(ok),
                                   qr_ref=f"QuestionnaireResponse/{res['id']}" if ok else None)
                    except Exception as e:
                        self._emit(s, "section_store_retry", section=sec, store_ok=False, qr_ref=None,
                                   error=f"{type(e).__name__}")
            done = self._interview_completed(s.interview_id)
            refs = [done[x]["qr_ref"] for x in self.plan.order if x in done and done[x].get("qr_ref")]
            prog = self._progress(s)
            hook = self.hook.set_ready(case_id=s.case_id, subject_ref=s.subject_ref, interview_id=s.interview_id,
                                       session_id=sid, qr_refs=refs, sections_completed=prog["sections_completed"],
                                       sections_remaining=prog["sections_remaining"])
            if hook.get("case_id") and hook["case_id"] != s.case_id:
                self._emit(s, "case_bound", case_id=hook["case_id"], via="runtime_resolve")
            hook_pub = {k: hook.get(k) for k in ("attempted", "ok", "http_status", "path", "case_id", "reason",
                                                 "response_status", "error", "mode")}
            ev, lsha = self._emit(s, "session_complete", interview_id=s.interview_id,
                                  questionnaire_response_refs=refs, sections_completed=prog["sections_completed"],
                                  sections_remaining=prog["sections_remaining"], runtime_hook=hook_pub)
            self._chain(s, "interview_session_complete", {
                "session_id": sid, "interview_id": s.interview_id, "questionnaire_response_refs": refs,
                "sections_completed": prog["sections_completed"], "runtime_hook_ok": hook.get("ok"),
                "runtime_hook_http": hook.get("http_status"), "transcript_seq": ev["seq"],
                "transcript_line_sha256": lsha})
            self._emit(s, "assistant", kind="session_closed", text=self.prompts.canned["session_closed"],
                       question_id=None)
            self._write_extract(s)
            return dict(s.completion, session_id=sid, status="completed", message=self.prompts.canned["session_closed"])

    # ------------------------------------------------------------------ views
    def summary(self, sid: str) -> dict:
        s = self.get(sid)
        q = self.plan.questions.get(s.pending) if s.pending else None
        return {"session_id": sid, "interview_id": s.interview_id, "subject_ref": s.subject_ref,
                "case_id": s.case_id, "status": s.status, "start_section": s.start_section,
                "sections_plan": s.sections_plan, "pending_question": self._question_public(q) if q else None,
                "needs_resume": bool(s.unprocessed) or (s.pending is None and s.status not in ("completed",)),
                "turns": s.turns, "answered": len(s.answered), "elapsed_s": self._elapsed(s),
                "guidance": {"max_minutes": self.plan.max_minutes, "break_suggested": s.break_suggested},
                "sections_completed": {k: v.get("qr_ref") for k, v in s.completed.items()},
                "flags": s.flags, "completion": s.completion,
                "transcript": {"seq": s.transcript.seq, "head_sha256": s.transcript.prev}}

    def flags(self) -> list[dict]:
        out = []
        for s in self.sessions.values():
            for f in s.flags:
                if f.get("rail") == "crisis":
                    out.append(dict(f, session_id=s.session_id, interview_id=s.interview_id,
                                    case_id=s.case_id, subject_ref=s.subject_ref))
        return sorted(out, key=lambda x: x.get("ts") or "")
