"""balm.labs lanes labs.engine.explain — AI explanation with literature citations.

Consent-gated (ai_processing + literature), runs ai.chat + lit.search, and is
always returned flagged as an AI draft for the page to label (aiDraft).

What goes to the literature service is one fixed sentence around a term the
CALLER gives (`literature_term`): the analyte table's own name for a test BALM
recognised. This module never builds a search from the fact: a fact's name
can be the label printed on a report or typed by a person, and that can hold
anything. No term, or a term that is not a name in the analyte table, means no
search and no citations.
"""
from __future__ import annotations

import json
import re

from . import analytes

LIT_QUERY = "{name} reference range clinical significance"

# UCUM codes as a report prints the unit (the page's viz.js UNIT_WORDS); a ratio, an
# index or a pH has no unit to name
_UNIT_WORDS = {
    "{ratio}": "", "{index}": "", "[pH]": "",
    "mL/min/{1.73_m2}": "mL/min/1.73 m2",
    "u[IU]/mL": "uIU/mL", "m[IU]/L": "mIU/L", "m[IU]/mL": "mIU/mL", "[IU]/L": "IU/L", "[IU]/mL": "IU/mL",
    "10*3/uL": "x10^3/uL", "10*6/uL": "x10^6/uL", "10*9/L": "x10^9/L", "10*12/L": "x10^12/L",
    "/[HPF]": "/HPF", "/[LPF]": "/LPF", "/100{WBCs}": "/100 WBC",
    "ug/mL{FEU}": "ug/mL FEU", "mg/L{FEU}": "mg/L FEU", "ng/mL{FEU}": "ng/mL FEU", "ng/mL{DDU}": "ng/mL DDU",
    "mg/g{creat}": "mg/g creatinine", "mg/mg{creat}": "mg/mg creatinine", "ug/mg{creat}": "ug/mg creatinine",
    "{EhrlichU}/dL": "EU/dL", "mm[Hg]": "mmHg", "Cel": "degrees C", "[degF]": "degrees F",
}
# a censored value: the report gives a limit, not the number
_LIMIT_WORDS = {"<": "less than", "<=": "at most", "=<": "at most", "≤": "at most",
                ">": "more than", ">=": "at least", "=>": "at least", "≥": "at least"}


def unit_words(code) -> str:
    return _UNIT_WORDS.get(code, code) if code else ""


def _num(v) -> str:
    return f"{float(v):g}"


def shown_name(f: dict) -> str:
    """The test's name for a reader (the case lane's rule, case/sources.py _fact_name): the
    report's own wording when a person can read it, else the name Labs gave it, never a
    coding-system phrase ("Glomerular filtration rate/1.73 sq M.predicted ...")."""
    raw = str(f.get("name_raw") or "").strip()[:120]
    named = str(f.get("name") or "").strip()[:120]
    readable = len(raw) >= 4 and any(ch.islower() for ch in raw)
    return (raw if (readable or not named) else named) or "lab result"


def value_words(f: dict) -> str:
    """The value as the report gave it: in its own unit when BALM did not convert it, else
    the converted number in a unit a person reads; a censored value ("<0.1") as the limit
    it is, never as an exact number."""
    canon, number, cmp = f.get("canonical_value"), f.get("number"), f.get("cmp")
    converted = f.get("conv_rule") not in (None, "identity")
    if canon is not None and (converted or number is None):
        n, unit = canon, unit_words(f.get("canonical_unit")) or (f.get("unit_raw") or "")
    elif number is not None:
        n, unit = number, f.get("unit_raw") or unit_words(f.get("canonical_unit"))
    else:
        word = str(f.get("qual") or f.get("value_raw") or "").strip()
        return f"{word} {f.get('unit_raw') or ''}".strip()
    said = f"{_num(n)} {unit}".strip()
    limit = _LIMIT_WORDS.get(cmp or "")
    if limit:
        return f"{cmp}{said} ({limit} {said}: the report gives a limit, not an exact number)"
    return said


def _range_words(f: dict) -> str:
    text, unit = f.get("range_text") or "", f.get("range_unit")
    if text and unit and text.endswith(" " + unit):
        text = (text[: -len(unit)] + unit_words(unit)).strip()
    return text


def plain_text(text: str) -> str:
    """The model's reply as plain sentences: markdown marks, headings and list bullets
    (which the page showed as literal ** and dashes in one run-on paragraph) removed."""
    out = []
    for line in str(text or "").replace("\r", "").split("\n"):
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)           # a heading
        line = re.sub(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+", "", line)  # a list bullet
        line = line.replace("**", "").replace("__", "").strip()
        if line:
            out.append(line)
    return "\n".join(out)


def table_names() -> frozenset:
    """Every name the analyte table gives a test (what may be searched for)."""
    return frozenset(e.display.split("[")[0].strip() for e in analytes.BY_KEY.values())


def explain_fact(rc, fact_payload: dict, *, literature_term: str | None = None,
                 newer: dict | None = None) -> dict:
    """Build the explanation for one analyte fact. Returns a serializable dict.

    `literature_term`: the analyte table's name for this test, from the route
    (None for a test the table does not know). It is the only thing searched
    for; nothing of `fact_payload` goes to the literature service.

    Raises ConsentRequired via rc.consent.require; AIUnavailable propagates so
    the web layer maps it to 503 ai_unavailable (visible degraded state).
    """
    rc.consent.require("ai_processing")
    rc.consent.require("literature")

    name = shown_name(fact_payload)
    rng = _range_words(fact_payload)
    compared = fact_payload.get("compared") == "range"
    # no flag is "within the range" only when the number was compared with one
    flag = fact_payload.get("flag") or (
        "none, within the reference range" if compared
        else "none, and BALM did not compare this value with a reference range")
    delta = fact_payload.get("delta") or {}
    taken = fact_payload.get("collected")

    if compared:
        about = "what this value means relative to the range"
    elif rng:
        about = "what this result means compared with the range shown"
    else:
        # nothing came with the result to compare it with: the model filled one in from memory
        about = ("that no reference range came with this result, so BALM did not compare it "
                 "(do not quote typical ranges or limits)")
    prompt = (
        f"Explain this lab result for the patient who owns the record. Analyte: {name}. "
        f"Value: {value_words(fact_payload)}. "
        + (f"Taken on {taken}. " if taken else "The report gives no date for it. ")
        + f"Reference range: {rng or 'not provided'}. "
        f"Flag: {flag}. "
        + (f"Change from the result before ({delta.get('prev_collected') or 'date unknown'}): "
           f"{delta.get('pct')}% ({delta.get('direction')}). "
           if delta else "")
        + (f"A newer result of this test is in the record: {newer.get('value')} on "
           f"{newer.get('collected')}; say that this one is not the latest. "
           if newer else "")
        + "Write 3-5 short plain-language sentences: what the analyte measures, "
        f"{about}, what commonly moves it, and "
        "what follow-up question is worth asking a clinician. When the value is a limit "
        "(< or >), do not treat the limit as the exact value. Write plain sentences only, "
        "with no markdown, headings or lists. Do not diagnose. "
        "Do not invent citations; a separate literature list is attached by the app."
    )
    res = rc.ai.chat([{"role": "user", "content": prompt}], role="chat",
                    purpose="labs.explain", user_id=rc.user.id)

    hits = []
    if isinstance(literature_term, str) and literature_term in table_names():
        hits = rc.lit.search(LIT_QUERY.format(name=literature_term), k=4,
                             user_id=rc.user.id, purpose="labs.explain")

    rc.audit("labs.explain", target_type="labs_fact",
             target_id=str(fact_payload.get("fact_id") or "na")[:64],
             meta={"cites": len(hits)})
    return {
        "ai_draft": True,          # page must render through aiDraft()
        "model": res.model,
        "text": plain_text(res.text),
        "analyte": name,
        "citations": [
            {"pmid": h.pmid, "title": h.title, "journal": h.journal,
             "year": h.year, "snippet": h.snippet}
            for h in hits
        ],
    }


def to_json(obj) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
