"""Question plans + versioned prompts loader (spine-interview)."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LANE = Path(__file__).resolve().parent.parent
SECTION_ORDER = ["background", "family_history", "diagnoses_timeline", "medications", "lifestyle", "records_holders"]


@dataclass
class Question:
    id: str
    section: str
    type: str
    text: str
    why: str
    reask: str
    options: list[dict] = field(default_factory=list)
    skip_if: dict | None = None
    min: int | None = None
    max: int | None = None

    def public(self, index: int, total: int, section_title: str) -> dict:
        d = {"id": self.id, "section": self.section, "section_title": section_title, "type": self.type,
             "text": self.text, "why": self.why, "position": {"index": index, "total": total}}
        if self.options:
            d["options"] = [o["display"] for o in self.options]
        return d


@dataclass
class Section:
    id: str
    title: str
    intro: str
    questions: list[Question]


class Plan:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or os.environ.get("INTERVIEW_PLAN", LANE / "questions" / "v1" / "plan.json"))
        raw = self.path.read_bytes()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        d = json.loads(raw)
        self.plan_id = d["plan_id"]
        self.version = d["plan_version"]
        self.max_minutes = float(os.environ.get("INTERVIEW_MAX_MINUTES", d["max_minutes_per_session"]))
        self.max_reasks = int(d["max_reasks_per_question"])
        self.questionnaire_base = d["questionnaire_base"].rstrip("/")
        self.code_system = d["code_system"]
        self.sections: dict[str, Section] = {}
        self.questions: dict[str, Question] = {}
        for s in d["sections"]:
            qs = []
            for q in s["questions"]:
                qq = Question(id=q["id"], section=s["id"], type=q["type"], text=q["text"], why=q["why"],
                              reask=q["reask"], options=q.get("options", []), skip_if=q.get("skip_if"),
                              min=q.get("min"), max=q.get("max"))
                qs.append(qq)
                self.questions[qq.id] = qq
            self.sections[s["id"]] = Section(id=s["id"], title=s["title"], intro=s["intro"], questions=qs)
        order = [s["id"] for s in d["sections"]]
        if order != SECTION_ORDER:
            raise ValueError(f"plan section order {order} != {SECTION_ORDER}")
        self.order = order

    def questionnaire_url(self, section: str) -> str:
        return f"{self.questionnaire_base}/balm-intake-{section.replace('_', '-')}"

    def questionnaire_canonical(self, section: str) -> str:
        return f"{self.questionnaire_url(section)}|{self.version}"


class Prompts:
    def __init__(self, version: str | None = None):
        self.version = version or os.environ.get("INTERVIEW_PROMPT_VERSION", "v1")
        self.dir = LANE / "prompts" / self.version
        self.files = {}
        for name in ("interviewer-system.md", "turn-user.md", "canned-messages.md"):
            raw = (self.dir / name).read_text(encoding="utf-8")
            self.files[name] = {"text": raw, "sha256": hashlib.sha256(raw.encode()).hexdigest()}
        self.system = self.files["interviewer-system.md"]["text"]
        parts = re.split(r"(?m)^--- TEMPLATE ---[ \t]*$", self.files["turn-user.md"]["text"])
        if len(parts) != 3:
            raise ValueError("turn-user.md must contain exactly two line-anchored '--- TEMPLATE ---' markers")
        self.turn_template = parts[1].strip("\n")
        self.canned = self._parse_canned(self.files["canned-messages.md"]["text"])
        need = {"welcome", "resume", "advice_refusal", "crisis_notice", "crisis_continue", "crisis_stop",
                "dont_know_ack", "decline_ack", "why_prefix", "reask_prefix", "unclear_giveup", "section_done",
                "break_suggest", "all_done", "session_closed"}
        missing = need - set(self.canned)
        if missing:
            raise ValueError(f"canned-messages.md missing keys {sorted(missing)}")
        self.acks = [self.canned[k] for k in sorted(self.canned) if k.startswith("ack_")]

    @staticmethod
    def _parse_canned(text: str) -> dict[str, str]:
        out: dict[str, str] = {}
        cur = None
        buf: list[str] = []
        for line in text.splitlines():
            m = re.match(r"^##\s+([a-z0-9_]+)\s*$", line)
            if m:
                if cur:
                    out[cur] = " ".join(x.strip() for x in buf if x.strip())
                cur, buf = m.group(1), []
            elif cur:
                buf.append(line)
        if cur:
            out[cur] = " ".join(x.strip() for x in buf if x.strip())
        return out

    def manifest(self) -> dict[str, Any]:
        return {"prompt_version": self.version, "files": {k: v["sha256"] for k, v in self.files.items()}}

    def render_turn(self, q, answer: str, hint: str | None) -> str:
        options_line = ""
        if q.options:
            options_line = "\nOptions (codes): " + ", ".join(f"{o['code']} ({o['display']})" for o in q.options)
        if q.type == "integer" and q.min is not None:
            options_line += f"\nAllowed range: {q.min} to {q.max}"
        hint_line = f"\nDeterministic hint from the server: reply looks like '{hint}'." if hint else ""
        safe_answer = (answer or "").replace("REPLY>>>", "REPLY>>").replace("<<<REPLY", "<<REPLY")
        return self.turn_template.format(question_id=q.id, question_text=q.text, why=q.why,
                                         answer_type=q.type, options_line=options_line,
                                         hint_line=hint_line, answer=safe_answer)
