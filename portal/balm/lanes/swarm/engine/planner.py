"""The planner (adaptive swarm, Phase D — ERRATA E16).

Given the question and the case profile, a reason-model call picks the team
from the ELIGIBLE personas (rules decide eligibility, never the model), says
why each seat sits, and names the data gaps it already sees. Everything it
returns is validated against the rules: an ineligible seat is refused, the
mandatory seats stay, the team is 3–9 seats (ERRATA E17: the 7-seat cap dropped
the medication reviewer in a case whose only treatment was a medicine), unknown
text is dropped. When the
call fails or the reply is junk, the rules' full eligible team runs instead —
the planner can make the team sharper, never emptier than the rules.
"""
from __future__ import annotations

import json

from . import personas as personas_mod
from .claims import _extract_json
from .roster import CaseProfile

MIN_SEATS = 3
MAX_SEATS = 12  # E26: every persona may sit (was 9, before the integrator and the advocate became mandatory)
MAX_WHY_CHARS = 200
MAX_GAP_CHARS = 300
MAX_GAPS = 6
MAX_FOCUS = 5
MAX_FOCUS_CHARS = 300
DEFAULT_ROUNDS = 2  # deliberation rounds when the planner does not say (within the server's ceiling)

PLAN_CONTRACT = (
    'Respond ONLY as JSON: {"seats": [{"role": <eligible role>, "why": str (<=200 chars)}], '
    '"gaps": [str] (<=6; data that is missing for this question, or a seat that could not '
    'sit and why that matters), "note": str (<=300 chars, one line on the team), '
    '"rounds": <whole number: how many rounds of deliberation this case needs>, '
    '"focus": [str] (<=5; the points the team has to settle to answer the question)}. Choose '
    f'only from the ELIGIBLE roles; keep every MANDATORY role; {MIN_SEATS} to {MAX_SEATS} seats '
    'in all. Do not invent roles, records or facts.'
)
ROUNDS_GUIDE = (
    "Rounds of deliberation: in a round every reviewer answers the others' claims and the open issues, and the "
    "table of possible explanations is updated. Ask for 1 when the question is a plain one over one or two short "
    "records; 2 for most cases; more when the records are many or long, when they may disagree with each other, "
    "or when the answer could be urgent. A round that changes nothing ends the deliberation early, so asking for "
    "one more costs little."
)


def clamp_rounds(value, ceiling: int) -> int:
    """The planner's number of deliberation rounds inside the server's ceiling
    (BALM_SWARM_MAX_ROUNDS); DEFAULT_ROUNDS when it gave none."""
    ceiling = max(0, int(ceiling))
    if ceiling == 0:
        return 0
    if type(value) is not int:
        value = DEFAULT_ROUNDS
    return max(1, min(ceiling, value))


def profile_summary(profile: CaseProfile) -> str:
    counts = ", ".join(f"{card}: {n}" for card, n in sorted(profile.counts.items())) or "none"
    engines = ", ".join(f"{k}: {'serving' if v else 'not serving'}" for k, v in sorted(profile.engines.items())) or "none known"
    consents = ", ".join(f"{k}: {'allowed' if v else 'not allowed'}" for k, v in sorted(profile.consents.items())) or "none"
    return f"Records in this run by lane — {counts}. Engines — {engines}. Consents — {consents}."


def plan_prompt(question: str, profile: CaseProfile, eligible: list[dict], sits_out: list[dict],
                max_rounds: int | None = None, content: dict | None = None) -> str:
    lines = [f"Case question: {question}", "", profile_summary(profile)]
    if content:
        lines.append(f"Record content the team can read: {content.get('with_content', 0)} of "
                     f"{content.get('records', 0)} records, about {content.get('chars', 0):,} characters in all.")
    if max_rounds is not None:
        lines += ["", ROUNDS_GUIDE + (f" This server allows at most {max_rounds}." if max_rounds > 0 else
                                      " Deliberation is switched off on this server: answer 0.")]
    lines += ["", "ELIGIBLE seats (the rules allow these for this run):"]
    for s in eligible:
        p = personas_mod.persona(s["role"])
        tag = " [MANDATORY]" if p and p.mandatory else ""
        lines.append(f"- {s['role']}{tag}: {p.label if p else s['role']} — {p.lens if p else ''} "
                     f"Needs: {p.inputs if p else 'n/a'}. Rules: {s.get('reason', '')}.")
    if sits_out:
        lines.append("")
        lines.append("Cannot sit for this run (no data, engine or consent):")
        for s in sits_out:
            lines.append(f"- {s['role']}: {s.get('reason', '')}")
    lines += ["", PLAN_CONTRACT]
    return "\n".join(lines)


def _clean(value, cap: int) -> str:
    return " ".join(str(value).split())[:cap]


def parse_plan(raw_text: str, eligible: list[dict]) -> dict:
    """-> {"ok": bool, "seats": [{"role","why"}], "gaps": [str], "note": str, "error": str|None,
    "rounds": int | None (what the planner asked for, unclamped), "focus": [str]}.
    Seats come back in RULES order (eligible order), never the model's."""
    eligible_roles = [s["role"] for s in eligible]
    mandatory = [r for r in eligible_roles if personas_mod.persona(r) and personas_mod.persona(r).mandatory]
    obj = _extract_json(raw_text or "")
    if not isinstance(obj, dict) or not isinstance(obj.get("seats"), list):
        return {"ok": False, "seats": [], "gaps": [], "note": "", "error": "planner_invalid_output"}
    chosen: dict[str, str] = {}
    refused: list[str] = []
    for item in obj["seats"][:24]:
        if not isinstance(item, dict):
            continue
        role = _clean(item.get("role", ""), 40).lower()
        if role not in eligible_roles:
            if role:
                refused.append(role)
            continue
        chosen[role] = _clean(item.get("why", ""), MAX_WHY_CHARS)
    for role in mandatory:  # the planner may not drop a mandatory seat
        chosen.setdefault(role, "mandatory for every run")
    ordered = [{"role": r, "why": chosen[r]} for r in eligible_roles if r in chosen]
    # a reader is a seat that reads records in the first round (the process seats
    # and the critics work on what the readers produce)
    readers = [s for s in ordered if personas_mod.takes_part(s["role"], "read")]
    eligible_readers = [r for r in eligible_roles if personas_mod.takes_part(r, "read")]
    if eligible_readers and not readers:
        return {"ok": False, "seats": [], "gaps": [], "note": "", "error": "planner_no_reader"}
    if len(ordered) < min(MIN_SEATS, len(eligible_roles)):
        return {"ok": False, "seats": [], "gaps": [], "note": "", "error": "planner_too_few"}
    if len(ordered) > MAX_SEATS:
        # keep mandatory seats and the first chosen readers up to the cap
        keep = set(mandatory)
        for s in ordered:
            if len(keep) >= MAX_SEATS:
                break
            keep.add(s["role"])
        ordered = [s for s in ordered if s["role"] in keep]
    gaps = [_clean(g, MAX_GAP_CHARS) for g in (obj.get("gaps") or []) if isinstance(g, (str, int, float)) and str(g).strip()][:MAX_GAPS]
    note = _clean(obj.get("note", ""), 300)
    if refused:
        note = (note + " " if note else "") + f"(refused ineligible seats: {', '.join(sorted(set(refused))[:5])})"
    rounds = obj.get("rounds")
    focus = [_clean(f, MAX_FOCUS_CHARS) for f in (obj.get("focus") or [])
             if isinstance(f, (str, int, float)) and str(f).strip()][:MAX_FOCUS] if isinstance(obj.get("focus"), list) else []
    return {"ok": True, "seats": ordered, "gaps": gaps, "note": note, "error": None,
            "rounds": rounds if type(rounds) is int else None, "focus": focus}


def apply_plan(plan: dict, eligible: list[dict], sits_out: list[dict]) -> tuple[list[dict], list[dict]]:
    """Narrow the rules' eligible team to the planner's choice. Seats the planner
    left out join sits_out with its reason. The planner never adds a seat."""
    if not plan.get("ok"):
        return list(eligible), list(sits_out)
    why = {s["role"]: s["why"] for s in plan["seats"]}
    seated = []
    left_out = []
    for s in eligible:
        if s["role"] in why:
            seated.append({**s, "reason": why[s["role"]] or s["reason"], "rules_reason": s["reason"]})
        else:
            left_out.append({"role": s["role"], "label": s.get("label", s["role"]),
                             "reason": "not chosen by the planner for this question"})
    return seated, list(sits_out) + left_out


def rules_plan(eligible: list[dict], error: str | None = None) -> dict:
    return {"source": "rules", "seats": [{"role": s["role"], "why": s["reason"]} for s in eligible],
            "gaps": [], "note": "every eligible seat sits (the planner did not decide this run)",
            "error": error, "model": None, "rounds": None, "focus": []}
