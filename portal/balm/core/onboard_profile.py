"""Canonical onboarding Profile v1 and a pure, local-only consult reducer.

No IO, clock, model, storage, or network. JS mirror: static/shell/onboard_script.js.
Profile fields: version=1; conditions/medications/worries/history_notes: <=12
strings of <=80 code points; comfort: {tone: plain|clinical, reading_level: 4..12};
focus_cards: <=6 known lane ids; reminders: <=12 {title, due, every:{n,unit},
category, card, worry}. All fields are required; unknown fields are rejected.

Text is reduced to an allowlisted topic summary, NOT regex "de-identified" prose.
Unknown text is withheld. Topics are self-reported notes, never diagnoses.
Summary data is still sensitive and MUST stay local. Optional local_only is
{flag:"LOCAL_ONLY", raw:{question_id:[original_text]}}; no persistence is done
here. serialize()/to_shareable() omit it. The voice adapter disables raw retention
so its sealed, client-held relay state never contains our raw text field. (The
relay, balm.core.onboard_voice, keeps what the person typed in their own sealed
progress row on the server, and the wording below says so.)
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date

VERSION = 1
MAX_ITEMS, MAX_ITEM, MAX_TEXT = 12, 80, 2000
FIELDS = ("version", "conditions", "medications", "worries", "history_notes",
          "comfort", "focus_cards", "reminders")
LIST_FIELDS = ("conditions", "medications", "worries", "history_notes")
STEPS = ("conditions", "medications", "history", "history_date", "worries", "tone",
         "reading", "focus", "reminder_date", "reminder_repeat")
CARDS = ("imaging", "labs", "genomics", "meds", "records", "timeline", "visit",
         "careteam", "watch")
CADENCE_MAX = {"d": 3650, "w": 520, "m": 120}
# Says what really happens (2026-11-10): answers are posted to this server and
# saved with the account until setup ends. The old text said nothing left "this
# machine" and that words were "kept on this device"; neither was true.
OPENING = ("I will ask a few short questions to set up your home page. "
           "What you type goes to this BALM server and no place else. "
           "It is saved with your account, so you can stop and come back. "
           "I do not give health advice. You can skip each question.")
CLOSING = "Thank you for sharing what feels right. You can check these notes before you use them."
SKIP_ACK = "That is okay. We can leave that out."
UNCLEAR = "That is okay. Please try a short answer, pick a choice, or skip this one."
SKIP_WORDS = ("skip", "skip it", "skip this", "skip this one", "pass", "prefer not to say", "no thanks")
NONE_WORDS = ("none", "no", "nothing", "not sure", "i don't know", "i dont know", "n/a")

# Bounded vocabularies: no substring of the input is copied to a summary.
CONDITIONS = (
    ("Cancer note", r"cancer|tumou?r|lymphoma|leukemia|melanoma", ("imaging", "labs")),
    ("Diabetes note", r"diabetes|diabetic", ("labs", "meds")),
    ("Blood pressure note", r"blood pressure|hypertension", ("labs", "meds")),
    ("Heart note", r"heart|cardiac", ("labs", "meds")),
    ("Lung note", r"asthma|copd|lung", ("meds", "imaging")),
    ("Kidney note", r"kidney|renal", ("labs",)),
    ("Gene note", r"gene|genetic|brca|lynch", ("genomics",)),
    ("Pain note", r"pain|pains|painful|hurts|hurting|aches|aching|sore|arthritis|migraine", ("visit", "meds")),
)
WORRIES = (
    ("Cancer worry", r"cancer|tumou?r|chemo", ("imaging", "labs")),
    ("Heart worry", r"heart|chest|blood pressure", ("labs", "meds")),
    ("Memory worry", r"memory|forget|dementia", ("visit", "careteam")),
    ("Pain worry", r"pain|pains|painful|hurt|hurts|hurting|ache|aches|aching|sore", ("visit", "meds")),
    ("Sleep worry", r"sleep|insomnia|tired", ("visit",)),
    ("Medicine worry", r"medicine|medicines|medication|medications|meds|pills|side effects", ("meds",)),
    ("Records worry", r"records|lost notes|paperwork", ("records", "timeline")),
)
MEDICINES = tuple((name, re.escape(name), ()) for name in (
    "metformin", "insulin", "lisinopril", "losartan", "amlodipine", "atorvastatin",
    "albuterol", "salbutamol", "aspirin", "levothyroxine", "ibuprofen", "acetaminophen"))
HISTORY = (("Scan note", r"scan|mri|ct|x-ray|imaging", ()),
           ("Surgery note", r"surgery|operation", ()),
           ("Hospital stay note", r"hospital|admission", ()),
           ("Test note", r"test|lab|biopsy", ()))
FALLBACK = {"conditions": "Other health note",
            "medications": "Other medicine",
            "worries": "Other worry",
            "history_notes": "Other past event"}
RULES = {"conditions": CONDITIONS, "medications": MEDICINES,
         "worries": WORRIES, "history_notes": HISTORY}


def _opt(label, value):
    return {"label": label, "value": value}


QUESTIONS = (
    ("What health problems would you like to note?", []),
    ("What meds do you take?", []),
    ("What past health event would you like to note?", []),
    ("When did that happen? Use a year or a date like 2024-03-12.", []),
    ("What weighs on you most? Pick or type what feels right.", [
        _opt("Fear of cancer", "cancer"), _opt("My heart", "heart"),
        _opt("My memory", "memory"), _opt("Pain", "pain"), _opt("Sleep", "sleep"),
        _opt("My meds", "medicine"), _opt("My records", "records")]),
    ("What kind of words feel best?", [
        _opt("Plain words", "plain"), _opt("Health terms are okay", "clinical")]),
    ("Which line feels best to read?", [
        _opt("Your scan notes are here.", 4),
        _opt("You can view your scan report here.", 8),
        _opt("Your imaging report is available for review.", 12)]),
    ("Does this order feel right?", [_opt("Yes, use this order", "yes"), _opt("Not now", "no")]),
    ("What day would you like a nudge to sort these notes? Use a date like 2027-03-12.", []),
    ("How often should that nudge repeat?", [
        _opt("Each week", "weekly"), _opt("Each month", "monthly"), _opt("Each year", "yearly")]),
)
ACKS = {"conditions": "Thank you. I will treat these as your notes, not as facts I have checked.",
        "medications": "Thank you. This list is just to help sort your notes.",
        "history": "Thank you for sharing that part of your story.",
        "history_date": "Thank you. I will keep the year in your short notes.",
        "worries": "Thank you for telling me what weighs on you. We can take this at your pace.",
        "tone": "Okay. I will use words that feel right to you.",
        "reading": "Okay. I will use that style. This is not a test.",
        "focus": "Okay. You choose what comes first.",
        "reminder_date": "Okay. One more choice will set that nudge.",
        "reminder_repeat": "Okay. This nudge is to sort notes, not to book tests or care."}


def _word(text):
    return text.strip().lower().strip(" .!?")


def _integer(value):
    # JSON numbers have the same semantics in both runtimes (1.0 == 1).
    return type(value) is int or (type(value) is float and value.is_integer())


def _text(value, cap):
    return isinstance(value, str) and 0 < len(value) <= cap and value == value.strip() and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)


def _day(value, *, year_only=False):
    if not isinstance(value, str):
        return False
    if year_only and re.fullmatch(r"[0-9]{4}", value):
        return 1900 <= int(value) <= 9999
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        return date.fromisoformat(value).year >= 1900
    except ValueError:
        return False


def blank_profile(*, retain_raw=False):
    p = {"version": VERSION, "conditions": [], "medications": [], "worries": [],
         "history_notes": [], "comfort": {"tone": "plain", "reading_level": 6},
         "focus_cards": [], "reminders": []}
    if retain_raw:
        p["local_only"] = {"flag": "LOCAL_ONLY", "raw": {}}
    return p


def profile_errors(p, *, allow_local=False):
    """Structural validator; returns field paths only, never supplied values.

    This is deliberately named profile_errors: ONB-TUNE accepts partial legacy
    inputs via its own validator. This strict full-schema API does not override it.
    Validation is NOT a de-identification certificate or permission for egress.
    """
    if type(allow_local) is not bool:
        return ["allow_local"]
    if not isinstance(p, dict):
        return ["profile"]
    errors = []
    if set(p) - set(FIELDS) - ({"local_only"} if allow_local else set()):
        errors.append("profile.keys")
    if not _integer(p.get("version")) or p.get("version") != VERSION:
        errors.append("version")
    for key in LIST_FIELDS:
        seq = p.get(key)
        if not isinstance(seq, list) or len(seq) > MAX_ITEMS or any(not _text(x, MAX_ITEM) for x in seq):
            errors.append(key)
    c = p.get("comfort")
    if not isinstance(c, dict) or set(c) != {"tone", "reading_level"}:
        errors.append("comfort")
    else:
        if c["tone"] not in ("plain", "clinical"):
            errors.append("comfort.tone")
        if not _integer(c["reading_level"]) or not 4 <= c["reading_level"] <= 12:
            errors.append("comfort.reading_level")
    focus = p.get("focus_cards")
    if (not isinstance(focus, list) or len(focus) > 6 or
            any(not isinstance(x, str) or x not in CARDS for x in focus) or
            len(set(focus)) != len(focus)):
        errors.append("focus_cards")
    rems = p.get("reminders")
    if not isinstance(rems, list) or len(rems) > MAX_ITEMS:
        errors.append("reminders")
    else:
        for i, r in enumerate(rems):
            key = f"reminders.{i}"
            if not isinstance(r, dict) or set(r) != {"title", "due", "every", "category", "card", "worry"}:
                errors.append(key)
                continue
            for name, cap in (("title", 200), ("worry", MAX_ITEM)):
                if not _text(r[name], cap):
                    errors.append(f"{key}.{name}")
            if not _day(r["due"]) or r["due"] < "1901-01-01":
                errors.append(f"{key}.due")
            ev = r["every"]
            if (not isinstance(ev, dict) or set(ev) != {"n", "unit"} or
                    not isinstance(ev.get("unit"), str) or ev["unit"] not in CADENCE_MAX or
                    not _integer(ev.get("n")) or not 1 <= ev["n"] <= CADENCE_MAX[ev["unit"]]):
                errors.append(f"{key}.every")
            if r["category"] not in ("lab", "imaging", "visit", "other"):
                errors.append(f"{key}.category")
            if not isinstance(r["card"], str) or r["card"] not in CARDS:
                errors.append(f"{key}.card")
    if allow_local and "local_only" in p:
        loc = p["local_only"]
        if (not isinstance(loc, dict) or set(loc) != {"flag", "raw"} or
                loc.get("flag") != "LOCAL_ONLY" or not isinstance(loc.get("raw"), dict)):
            errors.append("local_only")
        else:
            for key, seq in loc["raw"].items():
                if (key not in STEPS or not isinstance(seq, list) or len(seq) > MAX_ITEMS or
                        any(not isinstance(x, str) or len(x) > MAX_TEXT or re.search(r"[\ud800-\udfff]", x) for x in seq)):
                    errors.append("local_only.raw")
    return errors


def to_shareable(p):
    """Return a fresh canonical profile with raw data removed; LOCAL use only."""
    if profile_errors(p, allow_local=True):
        raise ValueError("invalid profile")
    clean = {k: copy.deepcopy(p[k]) for k in FIELDS}
    clean["version"] = int(clean["version"])
    clean["comfort"]["reading_level"] = int(clean["comfort"]["reading_level"])
    for reminder in clean["reminders"]:
        reminder["every"]["n"] = int(reminder["every"]["n"])
    return clean


def serialize(p, *, include_local=False):
    """Stable JSON. Raw export needs an explicit include_local=True opt-in."""
    if type(include_local) is not bool:
        raise ValueError("include_local must be boolean")
    clean = to_shareable(p)
    if include_local and "local_only" in p:
        clean["local_only"] = copy.deepcopy(p["local_only"])
    return json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def deserialize(text, *, allow_local=False):
    """Strict full-schema read; defaults to rejecting LOCAL_ONLY/raw extras."""
    if not isinstance(text, str) or len(text) > 300000:
        raise ValueError("invalid profile JSON")
    try:
        p = json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError("invalid profile JSON") from None
    if profile_errors(p, allow_local=allow_local):
        raise ValueError("invalid profile")
    return p


def _topics(field, text):
    # Avoid assigning negated/family-history mentions to the person's condition.
    clauses = re.split(r"[,;.!?\n]|\bbut\b|\band\b", text.lower(), flags=re.ASCII)
    out = []
    for label, pattern, _ in RULES[field]:
        for clause in clauses:
            if re.search(r"\b(no|not|without|denies|never)\b", clause, flags=re.ASCII):
                continue
            if field == "conditions" and re.search(r"\b(mother|father|sister|brother|family|mom|dad)\b", clause, flags=re.ASCII):
                continue
            if re.search(r"\b(?:" + pattern + r")\b", clause, flags=re.ASCII):
                out.append(label)
                break
    return out


def redact_free_text(field, text):
    """Allowlist-only summary + flagged exact raw; never echoes unknown prose.

    Callers that do not need raw should discard local_only immediately.
    Invalid/oversize text is rejected, not silently truncated into a new fact.
    """
    if field not in LIST_FIELDS or not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or re.search(r"[\ud800-\udfff]", text):
        raise ValueError("invalid answer")
    summary = [] if _word(text) in NONE_WORDS else (_topics(field, text) or [FALLBACK[field]])
    return {"summary": summary[:MAX_ITEMS], "local_only": {"flag": "LOCAL_ONLY", "raw": text}}


def derive_focus(conditions, worries):
    """Worries first, cancer worry first even if mentioned last; no care advice."""
    out = []
    for seq, rules in ((worries, WORRIES), (conditions, CONDITIONS)):
        if not isinstance(seq, list):
            continue
        text = ";".join(x for x in seq[:MAX_ITEMS] if isinstance(x, str) and len(x) <= MAX_TEXT)
        field = "worries" if rules is WORRIES else "conditions"
        labels = _topics(field, text)
        for label, _, cards in rules:
            if label in labels:
                out.extend(c for c in cards if c not in out)
    if ((isinstance(conditions, list) and conditions) or
            (isinstance(worries, list) and worries)):
        out.extend(c for c in ("records", "timeline") if c not in out)
    return out[:6]


def start(*, retain_raw=True):
    """Fresh state; raw is local memory only. Relay uses retain_raw=False."""
    return {"version": VERSION, "step": STEPS[0], "profile": blank_profile(retain_raw=retain_raw),
            "pending_due": None, "ack": "", "outcome": "started"}


def _check_state(st):
    if (not isinstance(st, dict) or set(st) != {"version", "step", "profile", "pending_due", "ack", "outcome"} or
            not _integer(st.get("version")) or st["version"] != VERSION or
            st.get("step") not in (*STEPS, "done") or profile_errors(st.get("profile"), allow_local=True) or
            (st.get("pending_due") is not None and (not _day(st["pending_due"]) or st["pending_due"] < "1901-01-01")) or
            not isinstance(st.get("ack"), str) or st.get("outcome") not in ("started", "answered", "skipped", "unclear", "done")):
        raise ValueError("invalid consult state")
    if ((st["step"] == "history_date" and not st["profile"]["history_notes"]) or
            (st["step"] == "reminder_repeat" and (st["pending_due"] is None or not st["profile"]["worries"])) or
            (st["pending_due"] is not None and st["step"] != "reminder_repeat")):
        raise ValueError("invalid consult state")


def question(st):
    _check_state(st)
    if st["step"] == "done":
        return None
    i = STEPS.index(st["step"])
    text, opts = QUESTIONS[i]
    if st["step"] == "focus":
        cards = derive_focus(st["profile"]["conditions"], st["profile"]["worries"])
        if cards[:2] == ["imaging", "labs"]:
            text = "Your scan and test notes can come first. Does that feel right?"
        elif cards:
            text = "Notes tied to what you shared can come first. Does that feel right?"
        else:
            text = "We can keep the usual home page. Does that feel right?"
    return {"id": st["step"], "index": i + 1, "total": len(STEPS),
            "text": text + " You can skip this.", "options": copy.deepcopy(opts),
            "multi": st["step"] in ("conditions", "medications", "history", "worries"),
            "skippable": True}


def validate_answer(step, answer):
    """Validate one {text: string|list[string]} or {choice: value} answer.

    Returns {ok, value, raw, skip, error}. Invalid inputs do not change the step.
    Raw is returned only to the local reducer, never in errors/acknowledgements.
    """
    bad = {"ok": False, "value": None, "raw": [], "skip": False, "error": "answer"}
    if step not in STEPS or not isinstance(answer, dict) or len(answer) != 1:
        return bad
    text = answer.get("text")
    choice = answer.get("choice")
    raw: list[str] = []
    if "text" in answer:
        supplied = text if isinstance(text, list) else [text]
        if not supplied or len(supplied) > MAX_ITEMS:
            return bad
        for item in supplied:
            if not isinstance(item, str) or not item.strip() or re.search(r"[\ud800-\udfff]", item):
                return bad
            raw.append(item)
        if sum(len(x) for x in raw) + 2 * (len(raw) - 1) > MAX_TEXT:
            return bad
        text = "; ".join(raw)
        if _word(text) in SKIP_WORDS:
            return {"ok": True, "value": None, "raw": [], "skip": True, "error": None}
    elif "choice" not in answer or isinstance(choice, bool) or not isinstance(choice, (str, int, float)):
        return bad
    opts = QUESTIONS[STEPS.index(step)][1]
    value = None
    if step in ("conditions", "medications", "history", "worries"):
        if "choice" in answer:
            match = next((o for o in opts if str(o["value"]) == str(choice)), None)
            if match is None:
                return bad
            text = match["label"]
        field = "history_notes" if step == "history" else step
        value = redact_free_text(field, text)["summary"]
    elif step in ("history_date", "reminder_date"):
        if not isinstance(text, str) or not _day(text.strip(), year_only=step == "history_date"):
            return bad
        value = text.strip()
        if step == "reminder_date" and value < "1901-01-01":
            return bad
    else:
        for idx, opt in enumerate(opts):
            val = opt["value"]
            if "choice" in answer:
                matches = choice == val or (isinstance(choice, str) and choice == str(val))
            else:
                low = _word(text)
                ordinals = (("1", "one", "first"), ("2", "two", "second"), ("3", "three", "third"))
                matches = low in (_word(opt["label"]), str(val)) or low in ordinals[idx]
            if matches:
                value = val
                break
        if value is None:
            return bad
    return {"ok": True, "value": value, "raw": list(raw), "skip": False, "error": None}


def _next(st):
    i = STEPS.index(st["step"]) + 1
    while i < len(STEPS):
        step = STEPS[i]
        p = st["profile"]
        if ((step == "history_date" and not p["history_notes"]) or
                (step == "reminder_date" and not p["worries"]) or
                (step == "reminder_repeat" and st["pending_due"] is None)):
            i += 1
            continue
        break
    st["step"] = STEPS[i] if i < len(STEPS) else "done"
    return st


def transition(st, event):
    """Pure dict -> dict reducer. event: {type:'answer', text|choice} or {type:'skip'}.

    Bad events return an unchanged step/profile and a kind retry prompt. Malformed
    states raise ValueError (never silently reset or accept a tampered profile).
    Done is idempotent. No dates/cadences are guessed; skipping cadence adds no row.
    """
    _check_state(st)
    out = copy.deepcopy(st)
    step, p = st["step"], out["profile"]
    if step == "done":
        return out
    if not isinstance(event, dict) or event.get("type") not in ("answer", "skip"):
        out.update(ack=UNCLEAR, outcome="unclear")
        return out
    skip = event["type"] == "skip" and set(event) == {"type"}
    parsed: dict = validate_answer(step, {k: v for k, v in event.items() if k != "type"}) if event["type"] == "answer" else {"ok": skip, "skip": skip}
    if not parsed["ok"]:
        out.update(ack=UNCLEAR, outcome="unclear")
        return out
    if skip or parsed["skip"]:
        if step == "focus":
            p["focus_cards"] = []
        if step in ("reminder_date", "reminder_repeat"):
            out["pending_due"] = None
        out.update(ack=SKIP_ACK, outcome="skipped")
        return _next(out)
    val = parsed["value"]
    if "local_only" in p and parsed["raw"]:
        p["local_only"]["raw"][step] = parsed["raw"]
    if step in ("conditions", "medications", "history", "worries"):
        p["history_notes" if step == "history" else step] = val
    elif step == "history_date":
        p["history_notes"] = p["history_notes"][:MAX_ITEMS - 1] + ["Event year: " + val[:4]]
    elif step == "tone":
        p["comfort"]["tone"] = val
    elif step == "reading":
        p["comfort"]["reading_level"] = val
    elif step == "focus":
        p["focus_cards"] = derive_focus(p["conditions"], p["worries"]) if val == "yes" else []
    elif step == "reminder_date":
        out["pending_due"] = val
    elif step == "reminder_repeat":
        # Generic organizer nudge, not a recommended test/follow-up schedule.
        focus = derive_focus(p["conditions"], p["worries"])
        card = focus[0] if focus else "records"
        p["reminders"] = [{"title": "Sort my health notes", "due": out["pending_due"],
                           "every": {"n": 1 if val != "yearly" else 12, "unit": "w" if val == "weekly" else "m"},
                           "category": {"labs": "lab", "imaging": "imaging", "visit": "visit"}.get(card, "other"),
                           "card": card, "worry": p["worries"][0]}]
        out["pending_due"] = None
    out.update(ack=ACKS[step], outcome="answered")
    out = _next(out)
    _check_state(out)
    return out


class ConsultScript:
    """ONB-VOICE protocol adapter. No raw text in the relay's sealed state."""

    source = "onboard_profile_v1"

    def opening(self):
        return OPENING

    def closing(self, st):
        return CLOSING

    def start(self):
        return start(retain_raw=False)

    def question(self, st):
        return question(st)

    def answer(self, st, *, text=None, choice=None):
        data = {"text": text} if choice is None else {"choice": choice}
        out = transition(st, {"type": "answer", **data})
        return out, out["ack"], out["outcome"]

    def skip(self, st):
        out = transition(st, {"type": "skip"})
        return out, out["ack"]

    def profile(self, st):
        _check_state(st)
        return to_shareable(st["profile"])


def consult_script():
    return ConsultScript()
