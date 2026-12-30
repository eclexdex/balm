"""Swarm claims: agent-output parsing + the citation guard (hallucination guard).

A claim is {text, cites: ["record:<id>" | "pmid:<n>"], confidence, stance}.
Guard rules (CONTRACT §8 swarm):
  - a claim with no cites at all is dropped and counted as uncited;
  - a cite to a record the run did NOT include is dropped (foreign); a claim
    whose cites are all foreign/invalid is dropped and counted as foreign;
  - pmid cites must appear in the run's literature hits when a hit set is
    supplied (otherwise digits-only format check).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace

RECORD_CITE_RE = re.compile(r"^record:(.+)$")
PMID_CITE_RE = re.compile(r"^pmid:(\d{1,15})$")

MAX_CLAIM_TEXT = 600
MAX_CITES = 8
MAX_CLAIMS_PER_REPLY = 40  # was 24: a lab report alone can hold thirty results
MAX_QUOTE_CHARS = 400
MAX_NOTE_CHARS = 300
POSITIONS = ("agree", "disagree", "refine")
CHECKS = ("supported", "partly", "not_supported", "contradicted")
_SENTENCE_END = re.compile(r"[.!?](?=\s)")


def fit_text(text: str, cap: int = MAX_CLAIM_TEXT) -> str | None:
    """A claim's text inside its limit. Up to half as long again is cut back to
    whole sentences and marked " …" (a seat that reasons at length overshoots
    now and then, and dropping the claim lost it without a trace); longer than
    that, or with no sentence to cut at, it is refused (None)."""
    text = str(text or "").strip()
    if not text:
        return None
    if len(text) <= cap:
        return text
    if len(text) > cap + cap // 2:
        return None
    ends = [m.end() for m in _SENTENCE_END.finditer(text) if m.end() <= cap - 2]
    return text[:ends[-1]] + " …" if ends else None


def _line(value, cap: int) -> str:
    return " ".join(str(value or "").split())[:cap]


@dataclass
class Claim:
    text: str
    cites: list[str] = field(default_factory=list)
    confidence: float = 0.0  # 0..1
    stance: str = "support"  # "support" | "dissent"
    agent: str = ""  # filled by the runner
    kind: str = "unspecified"  # E14: "observation" | "inference" | "unspecified"
    round: str = "read"        # E15: "read" | "respond" | "critique" | "follow_up"
    about: str = ""            # E15: role of the seat this claim responds to ("" = none)
    grade: str = ""            # E15: evidence grader's grade ("" = ungraded)
    grade_note: str = ""
    # E26 (deliberation): what the seat says the record states, what would change
    # its mind, whether the finding is urgent whatever the question, and, for a
    # response, which claim it answers and how.
    quote: str = ""            # the record's own words or value the claim rests on
    quote_check: str = ""      # "found" | "partly" | "not_found" (checked in code); "" = no quote given
    would_change: str = ""     # what finding would change the seat's mind
    red_flag: bool = False     # could need urgent attention whatever the question was
    to: int | None = None      # index of the claim this one responds to
    position: str = ""         # "agree" | "disagree" | "refine" ("" = not a response)
    check: str = ""            # the skeptic's verdict against the record text (CHECKS; "" = not checked)
    check_note: str = ""       # what the record says, in the skeptic's quote of it
    answers: str = ""          # id of the seat-to-seat question this claim answers ("" = none)

    def as_dict(self) -> dict:
        out = self._as_dict()
        if self.answers:  # only on a claim that answers a question
            out["answers"] = self.answers
        return out

    def _as_dict(self) -> dict:
        return {
            "text": self.text,
            "cites": list(self.cites),
            "confidence": round(float(self.confidence), 3),
            "stance": self.stance,
            "agent": self.agent,
            "kind": self.kind,
            "round": self.round,
            "about": self.about,
            "grade": self.grade,
            "grade_note": self.grade_note,
            "quote": self.quote,
            "quote_check": self.quote_check,
            "would_change": self.would_change,
            "red_flag": bool(self.red_flag),
            "to": self.to,
            "position": self.position,
            "check": self.check,
            "check_note": self.check_note,
        }

    @staticmethod
    def from_dict(d: dict, agent: str = "", round: str = "read",
                  roles: tuple | list = ()) -> "Claim | None":
        text = fit_text(d.get("text", ""))
        if text is None:
            return None
        raw_cites = d.get("cites", [])
        if not isinstance(raw_cites, list):
            raw_cites = []
        cites = [c for c in raw_cites if isinstance(c, str) and c][:MAX_CITES]
        conf = d.get("confidence", 0.0)
        try:
            conf = float(conf)
        except (TypeError, ValueError):
            conf = 0.0
        if conf > 1.0:  # model emitted a percent
            conf = conf / 100.0 if conf <= 100.0 else 1.0
        conf = max(0.0, min(1.0, conf))
        stance = str(d.get("stance", "support")).strip().lower()
        if stance not in ("support", "dissent"):
            stance = "support"
        kind = str(d.get("kind", "unspecified")).strip().lower()
        if kind not in ("observation", "inference"):
            kind = "unspecified"
        about = str(d.get("about", "")).strip().lower()
        if about == agent or about not in set(roles or ()):
            about = ""  # only a seat that sat, and never yourself
        position = str(d.get("position", "")).strip().lower()
        if position not in POSITIONS:
            position = ""
        to = d.get("to")
        to = to if type(to) is int and to >= 0 else None
        return Claim(text=text, cites=cites, confidence=conf, stance=stance,
                     agent=agent, kind=kind, round=round, about=about,
                     quote=_line(d.get("quote"), MAX_QUOTE_CHARS),
                     would_change=_line(d.get("would_change"), MAX_NOTE_CHARS),
                     red_flag=d.get("red_flag") is True, to=to, position=position)


def _extract_json(text: str) -> dict | None:
    """Pull the first JSON object out of a model reply (json_mode usually
    returns a bare object; be robust to fenced/wrapped output)."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    start = text.find("{")
    depth = 0
    for i in range(start, len(text)) if start >= 0 else ():
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start : i + 1])
                    if isinstance(obj, dict):
                        return obj
                except ValueError:
                    return None
    return None


def parse_agent_output(raw_text: str, agent: str, round: str = "read",
                       roles: tuple | list = ()) -> list[Claim]:
    """Parse one agent's reply into sanitized claims; malformed entries are
    skipped (never raise on model noise). `roles` = seats that sat, so a
    claim's `about` can only name one of them (and never the author)."""
    obj = _extract_json(raw_text)
    if obj is None:
        return []
    raw_claims = obj.get("claims", [])
    if not isinstance(raw_claims, list):
        return []
    out: list[Claim] = []
    for item in raw_claims[:MAX_CLAIMS_PER_REPLY]:
        if not isinstance(item, dict):
            continue
        c = Claim.from_dict(item, agent=agent, round=round, roles=roles)
        if c is not None:
            out.append(c)
    return out


GRADES = ("high", "moderate", "low", "very_low")


def parse_grades(raw_text: str, n_claims: int) -> dict[int, tuple[str, str]]:
    """E15: the evidence grader's reply -> {claim index: (grade, note)}. Indexes
    outside the kept list, unknown grades and junk are dropped; the last grade
    for an index wins. Never raises on model noise."""
    obj = _extract_json(raw_text)
    if obj is None:
        return {}
    rows = obj.get("grades", [])
    if not isinstance(rows, list):
        return {}
    out: dict[int, tuple[str, str]] = {}
    for item in rows[:1000]:
        if not isinstance(item, dict):
            continue
        # an index is a whole JSON number, as for the record check (deliberation.parse_checks): 1e400 is
        # read as infinity, and int() of it raised OverflowError on the run's thread (bug hunt 2026-11-24)
        idx = item.get("claim")
        if isinstance(idx, str):  # "3": a model sometimes writes the index in quotes, and it was always read
            try:
                idx = int(idx)
            except ValueError:
                continue
        if type(idx) is not int:
            continue
        grade = str(item.get("grade", "")).strip().lower().replace(" ", "_").replace("-", "_")
        if not (0 <= idx < n_claims) or grade not in GRADES:
            continue
        note = " ".join(str(item.get("note", "")).split())[:200]
        out[idx] = (grade, note)
    return out


@dataclass
class GuardResult:
    kept: list[Claim] = field(default_factory=list)
    dropped_uncited: int = 0  # claims with no cites at all
    dropped_foreign: int = 0  # claims whose every cite was foreign/invalid
    foreign_cites_dropped: int = 0  # individual bad cites removed from kept claims


def guard_claims(
    claims: list[Claim],
    included_record_ids: set[str] | frozenset[str],
    allowed_pmids: set[str] | frozenset[str] | None = None,
) -> GuardResult:
    """The citation guard. `included_record_ids` = record ids the run actually
    included; `allowed_pmids` = PMIDs the run's literature search returned
    (None -> accept any well-formed pmid cite)."""
    res = GuardResult()
    included = {str(r) for r in included_record_ids}
    pmids = None if allowed_pmids is None else {str(p) for p in allowed_pmids}
    for claim in claims:
        if not claim.cites:
            res.dropped_uncited += 1
            continue
        valid: list[str] = []
        for cite in claim.cites:
            m = RECORD_CITE_RE.fullmatch(cite)
            if m:
                rid = m.group(1)
                if rid in included:
                    valid.append(f"record:{rid}")
                else:  # cite to a record the run did not include
                    res.foreign_cites_dropped += 1
                continue
            m = PMID_CITE_RE.fullmatch(cite)
            if m:
                if pmids is None or m.group(1) in pmids:
                    valid.append(f"pmid:{m.group(1)}")
                else:
                    res.foreign_cites_dropped += 1
                continue
            res.foreign_cites_dropped += 1  # unparseable cite format
        if not valid:
            res.dropped_foreign += 1
            continue
        # keep every other field (kind, round, about, grade): the guard only
        # filters citations, it never rewrites what the seat said
        kept = replace(claim, cites=valid)
        res.kept.append(kept)
    return res
