"""Chronicle: a run's real event history and model provenance (V-SWARM EVENTS).

One Chronicle lives on ``_Run`` and records immutable checkpoints on real
emissions only — claims a seat kept, a seat that failed, a position taken, a
table update, the final answer. Each event carries its own small public
summaries (seat states, issue states) captured at that moment, so the history
replays frame by frame without hindsight: an early frame never references what
later frames or the final answer found. Nothing here persists raw record
content, prompts, provider text or chain of thought: every stored string is a
short plain status built by the runner, never model or record text.

Stored shape (``as_dict()``, version 1) — the shape the review page and the
compare panel read as ``run["chronicle"]``::

    {"version": 1,
     "events": [{"seq": int, "phase": str, "label": str, "seat": str,
                 "kind": str, "detail": str, "claim_ids": [int],
                 "seats": [{"role": str, "status": str, "claims": int}],
                 "issues": [{"title": str, "status": str}]}],
     "first":  [{"role": str, "claims": [int], "status": str}],
     "models": [{"role": str, "model": str|None, "model_id": str|None,
                 "fallback_from": str|None, "calls": int,
                 "same_model_as": [str]}],
     "truncated": bool, "dropped_events": int}

Extensions to the required shape, documented deliberately:
  * ``dropped_events`` — how many checkpoints the cap clipped (with
    ``truncated`` it discloses the clipping explicitly);
  * ``models[].same_model_as`` — the other roles whose attested deployment is
    the same (same model_id, or same model name when no id is attested). Two
    seats served by one engine are one engine's opinion twice, not independent
    corroboration; this field is what lets a reader see that, and it is only
    ever what the AI results actually attested — never a guess.

claim_ids are indices into the run's claim list. Claims are append-only in the
runner, so an index never moves: an id recorded at emission names the same
claim forever.
"""
from __future__ import annotations

import json
import threading

VERSION = 1
MAX_EVENTS = 300          # a full run emits a few dozen; this is a safety cap
END_KINDS = ("final", "failed")  # the run-ending events may clip an ordinary frame, never themselves
MAX_CLAIM_IDS = 200
MAX_SEATS = 40
MAX_ISSUES = 60
MAX_DETAIL = 160
MAX_LABEL = 120
MAX_FIELD = 80            # per seat role / status, per issue title


def _plain(value, cap: int) -> str:
    """One short safe line: str(), no control characters, collapsed spacing.
    Nothing model-generated or patient-generated passes through here — callers
    hand built plain statuses only."""
    text = " ".join(str(value if value is not None else "").split())
    text = "".join(ch for ch in text if ch >= " " or ch == "\t").replace("\t", " ")
    text = " ".join(text.split())
    return text[:cap]


class Chronicle:
    """Append-only recorder. Every method is thread-safe (model calls and
    batch events run on pool threads); events take their ``seq`` and land in
    the list under one lock, so stored seq order is the true record order."""

    def __init__(self):
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._seq = 0
        self._dropped = 0
        self.truncated = False
        self.first: list[dict] | None = None
        self._models: dict[tuple, dict] = {}

    # ------------------------------------------------------------- events
    def record(self, phase: str, kind: str, *, label: str = "", seat: str = "",
               detail: str = "", claim_ids=(), seats=(), issues=()) -> dict:
        """Freeze one checkpoint. ``seats``/``issues`` are the caller's small
        public summaries taken now; they are copied, so later changes to the
        run never rewrite an earlier frame."""
        ev = {
            "seq": 0,
            "phase": _plain(phase, MAX_FIELD),
            "label": _plain(label, MAX_LABEL),
            "seat": _plain(seat, MAX_FIELD),
            "kind": _plain(kind, MAX_FIELD),
            "detail": _plain(detail, MAX_DETAIL),
            "claim_ids": [i for i in (int(x) for x in claim_ids) if 0 <= i < 1_000_000][:MAX_CLAIM_IDS],
            "seats": [{"role": _plain(s.get("role"), MAX_FIELD),
                       "status": _plain(s.get("status"), MAX_FIELD),
                       "claims": max(0, int(s.get("claims") or 0))}
                      for s in list(seats)[:MAX_SEATS] if isinstance(s, dict)],
            "issues": [{"title": _plain(i.get("title"), MAX_FIELD),
                        "status": _plain(i.get("status"), MAX_FIELD)}
                       for i in list(issues)[:MAX_ISSUES] if isinstance(i, dict)],
        }
        with self._lock:
            ev["seq"] = self._seq
            self._seq += 1
            if len(self._events) < MAX_EVENTS:
                self._events.append(ev)
            elif ev["kind"] in END_KINDS and self._make_room():
                self._events.append(ev)  # the ending is never the thing that is clipped
            else:
                self.truncated = True
                self._dropped += 1
        return ev

    def _make_room(self) -> bool:  # caller holds the lock
        """Clipping is disclosed, never silent: the oldest ordinary checkpoint
        gives its place to the run-ending event, and the clip is counted."""
        for i, old in enumerate(self._events):
            if old["kind"] not in END_KINDS:
                self._events.pop(i)
                self.truncated = True
                self._dropped += 1
                return True
        return False

    # ---------------------------------------------------- frame summaries
    @staticmethod
    def seats_state(roster) -> list[dict]:
        """The public seat table as it is now (role, stage, claims kept)."""
        return [{"role": e.get("role", ""), "status": e.get("stage", ""),
                 "claims": int(e.get("claims") or 0)} for e in roster]

    @staticmethod
    def issues_state(issues) -> list[dict]:
        """The issue list as it is now: titles and statuses, no positions."""
        return [{"title": i.get("title", ""), "status": i.get("status", "")} for i in issues]

    # --------------------------------------------------------- first read
    def mark_first(self, kept, roster) -> None:
        """Freeze the initial read, kept separate from every later change:
        each seat's claims from the read phase, with the seat's state then.
        Called once, after the read phase; never rewritten afterwards."""
        by_role = {e.get("role"): e for e in roster}
        claims: dict[str, list[int]] = {}
        for idx, c in enumerate(kept):
            if getattr(c, "round", "") != "read":
                continue
            claims.setdefault(str(getattr(c, "agent", "") or ""), []).append(idx)
        roles = [e.get("role") for e in roster if e.get("role") in by_role]
        first = []
        for role in dict.fromkeys(list(claims) + [r for r in roles if r]):
            entry = by_role.get(role) or {}
            first.append({"role": _plain(role, MAX_FIELD),
                          "claims": claims.get(role, [])[:MAX_CLAIM_IDS],
                          "status": _plain(entry.get("stage", ""), MAX_FIELD)})
        with self._lock:
            if self.first is None:  # the first read is recorded once, as it was
                self.first = first

    # ----------------------------------------------------- model provenance
    def model_call(self, role: str, model, model_id=None, fallback_from=None) -> None:
        """Note one call that reached a model, by the seat that made it. Only
        what the AI result attests is stored — no assumed identities."""
        role = _plain(role, MAX_FIELD) or "unknown"
        with self._lock:
            entry = self._models.setdefault(
                (role, model, model_id, fallback_from), {"role": role, "model": None, "model_id": None,
                       "fallback_from": None, "calls": 0})
            entry["calls"] += 1
            if model:
                entry["model"] = _plain(model, MAX_FIELD)
            if model_id:
                entry["model_id"] = _plain(model_id, MAX_FIELD)
            if fallback_from:
                entry["fallback_from"] = _plain(fallback_from, MAX_FIELD)

    def _models_list(self) -> list[dict]:
        out = [dict(m) for m in self._models.values()]
        for m in out:  # shared engine is visible, not claimed as independence
            key = m["model_id"] or m["model"]
            m["same_model_as"] = sorted(o["role"] for o in out
                                        if o["role"] != m["role"] and (o["model_id"] or o["model"]) == key) if key else []
        return out

    # ------------------------------------------------------------- export
    def as_dict(self) -> dict:
        """A frozen copy for the encrypted snapshot: a JSON round-trip, so
        nothing the run does afterwards can reach back into a stored frame."""
        with self._lock:
            body = {"version": VERSION,
                    "events": json.loads(json.dumps(self._events)),
                    "first": json.loads(json.dumps(self.first)) if self.first is not None else None,
                    "models": self._models_list(),
                    "truncated": self.truncated,
                    "dropped_events": self._dropped}
        return body