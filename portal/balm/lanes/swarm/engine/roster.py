"""Who sits at the table for THIS run (adaptive swarm, Phase A — ERRATA E13).

The roster is chosen by rules from the case profile — records per card in the
run, which engines serve on this server, which consents the person allowed —
so a seat is never filled for data that is not there: no imaging records, no
imaging reader; genomics engine not serving, no genetic counselor. The skeptic,
the evidence grader and the devil's advocate are always seated; the record
historian and the clinical integrator sit whenever there is any record (E26:
the integrator keeps the table of explanations and the list of open issues, so
it no longer waits for two record-reading seats).
Every seat and every empty chair carries a plain-language reason the person
can read on the roster and on the doctor sheet. No model is involved here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Seat:
    role: str                       # stable id used in claims, sheet and tests
    label: str                      # role label (never a persona name)
    cards: tuple[str, ...] = ()     # any record from these cards feeds the seat
    engine: str | None = None       # engines[engine] must be true
    consent: str | None = None      # is_allowed(consent) must be true
    always: bool = False            # seated whatever the case
    any_records: bool = False       # seated when the run holds any record
    needs_readers: int = 0          # seated when at least N record-reading seats sit (E16)


SEATS: tuple[Seat, ...] = (
    Seat("historian", "Record historian", any_records=True),
    Seat("radiology", "Imaging reader", cards=("imaging",)),
    Seat("labs", "Lab trend reader", cards=("labs",)),
    Seat("genetics", "Genetic counselor", cards=("genomics",), engine="genomics"),
    Seat("meds", "Medication reviewer", cards=("meds",)),
    Seat("visit", "Visit-notes reader", cards=("visit",)),
    Seat("integrator", "Clinical integrator", any_records=True),
    Seat("literature", "Literature scout", consent="literature"),
    Seat("coordinator", "Care-visit coordinator", any_records=True),
    Seat("advocate", "Devil's advocate", always=True),
    Seat("skeptic", "Skeptic", always=True),
    Seat("grader", "Evidence grader", always=True),
)
ROLE_ORDER: tuple[str, ...] = tuple(s.role for s in SEATS)
SEAT_LABELS: dict[str, str] = {s.role: s.label for s in SEATS}

_CARD_WORD = {"imaging": "imaging", "labs": "lab", "genomics": "genomic", "meds": "medication",
              "visit": "visit"}
_ENGINE_WORD = {"genomics": "the genomics engine"}
_ALWAYS_REASON = {
    "grader": "always seated: grades the evidence behind every claim",
    "skeptic": "always seated: checks every claim against the record text",
    "advocate": "always seated: argues for the strongest alternative explanation",
}


@dataclass(frozen=True)
class CaseProfile:
    counts: dict      # card -> records of that card in this run
    engines: dict     # engine -> serving?
    consents: dict    # scope -> allowed?

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def case_profile(records, *, engines: dict | None = None,
                 is_allowed: Callable[[str], bool] | None = None) -> CaseProfile:
    """Inventory of what this run can feed. `records` are RecordSummary-like
    (attribute or key `card`). Unknown engines count as not serving."""
    counts: dict[str, int] = {}
    for r in records:
        card = getattr(r, "card", None)
        if card is None and isinstance(r, dict):
            card = r.get("card")
        card = str(card or "")
        counts[card] = counts.get(card, 0) + 1
    eng = {str(k): bool(v) for k, v in (engines or {}).items()}
    scopes = sorted({s.consent for s in SEATS if s.consent})
    consents = {s: bool(is_allowed(s)) if is_allowed is not None else False
                for s in scopes}
    return CaseProfile(counts=counts, engines=eng, consents=consents)


def _n(n: int, word: str) -> str:
    return f"{n} {word} record" + ("" if n == 1 else "s")


def select_roster(profile: CaseProfile) -> tuple[list[dict], list[dict]]:
    """-> (seated, sits_out); each item {role, label, reason} in SEATS order."""
    seated: list[dict] = []
    sits_out: list[dict] = []
    for seat in SEATS:
        entry = {"role": seat.role, "label": seat.label}
        if seat.needs_readers:
            readers = [s for s in seated if s["role"] not in ("historian", "coordinator")
                       and s["role"] not in [x.role for x in SEATS if x.always]]
            if len(readers) >= seat.needs_readers:
                seated.append({**entry, "reason": f"{len(readers)} record-reading seats to reason across"})
            else:
                sits_out.append({**entry, "reason": "fewer than two record-reading seats in this run"})
            continue
        if seat.always:
            seated.append({**entry, "reason": _ALWAYS_REASON.get(seat.role, "always seated")})
            continue
        if seat.any_records:
            if profile.total:
                seated.append({**entry, "reason": (
                    f"reads all {profile.total} selected record{'' if profile.total == 1 else 's'} as one timeline"
                    if seat.role == "historian" else
                    "keeps the table of possible explanations and the list of open issues"
                    if seat.role == "integrator" else
                    "turns the review into questions and next steps for the care team")})
            else:
                sits_out.append({**entry, "reason": "no records in this run"})
            continue
        have = sum(profile.counts.get(c, 0) for c in seat.cards)
        if seat.cards and not have:
            word = " or ".join(_CARD_WORD.get(c, c) for c in seat.cards)
            sits_out.append({**entry, "reason": f"no {word} records in this run"})
            continue
        if seat.engine and not profile.engines.get(seat.engine):
            sits_out.append({**entry, "reason": f"{_ENGINE_WORD.get(seat.engine, seat.engine)} "
                             f"is not serving on this server"})
            continue
        if seat.consent and not profile.consents.get(seat.consent):
            sits_out.append({**entry, "reason": f"{seat.consent} scope not allowed"})
            continue
        if seat.cards:
            word = _CARD_WORD.get(seat.cards[0], seat.cards[0])
            reason = f"{_n(have, word)} in this run"
        elif seat.consent:
            reason = "searches the literature for this question"
        else:
            reason = "seated for this question"
        seated.append({**entry, "reason": reason})
    return seated, sits_out
