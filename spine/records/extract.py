"""extract.py — LOCAL-gate-only LLM calls for structured item extraction.

Two voters: chat-model (default) and reasoning-model (reviewer,
thinking; budget >= 16K tokens per contract; reads content or
reasoning_content). Zero network beyond 127.0.0.1:4000 (the fleet gate).

RECORDS-FIX (2026-11-03):
- B1: ONE dimension rule. The canonical 'Tumor size (greatest dimension)'
  value is the GREATEST printed number of the measurement — the voter
  prompt and the deterministic canonicalizer now agree. Representations
  of the same measurement (single number, composite 'A x B x C', order
  flips) are grouped by number overlap WITHIN a vote and collapse to one
  item, so an ascending triple can never self-conflict. The ankle-OCR
  calibration measured the old disagreement (prompt FIRST vs
  canonicalizer MAX) zeroing fully-agreeing voters.
- B2: the item schema gains the radiology axis (impression,
  follow_up_interval, laterality, urgency with stated/derived kept
  separate, qualitative_finding with state+modifier) as structured
  fields — no longer invisible to the lane.
- B3: no SYNTHETIC hardcode in the prompt (the covenant, not the prompt,
  is the synthetic-data rail); voters that cannot extract
  qualitative/radiology findings emit an explicit abstention token so a
  large-local-only extraction is single_attestation BY DESIGN, not voter error.
"""
from __future__ import annotations

import json
import os
import re

import net

GATE_URL = os.environ.get("GATE_URL", "http://127.0.0.1:4000/v1")
VOTER_DEFAULT = "chat-model"
VOTER_REVIEWER = "reasoning-model"

# RX-FIX (defect 1) + B1: deterministic pre-vote canonicalization of
# measurement items. Both voters emit BOTH a composite ('4.2 x 3.1 x 1.4')
# and a greatest-dimension ('4.2') row for the same tumor, and the
# composite's name drifts run-to-run ('Tumor size' vs 'Tumor mass
# measurement'), which alias-fuses onto the greatest-dimension name and
# splits the vote on value. Canonicalize EVERY size-keyword item carrying
# a length measurement into ONE observation per measurement per voter:
# canonical name, value = greatest printed dimension OF THAT MEASUREMENT
# (all representations of one measurement are grouped by number overlap,
# so '1.4' + '1.4 x 3.1 x 4.2' is one measurement whose greatest
# dimension is 4.2 whichever order it was printed in), unit cm/mm.
# General pattern, no fixture strings.
_SIZE_KEY = re.compile(r"\b(tumor|mass|lesion|nodule|dimension|size)\b", re.I)
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_UNIT_RE = re.compile(r"\b(cm|mm|centimet(?:er|re)s?|millimet(?:er|re)s?)\b", re.I)
CANON_SIZE_NAME = "Tumor size (greatest dimension)"


def _canon_length_unit(u: str | None) -> str | None:
    m = _UNIT_RE.search(u or "")
    if not m:
        return None
    t = m.group(1).lower()
    return "mm" if t.startswith("mm") or t.startswith("milli") else "cm"


def canonicalize_size_items(items: list[dict]) -> list[dict]:
    """Reduce size-keyword items with length units to the synoptic canonical
    form before the fused vote: <number> (cm|mm) near (tumor|mass|lesion|
    nodule|dimension|size) -> ONE 'Tumor size (greatest dimension)' item
    PER MEASUREMENT, value = greatest (max) printed dimension across all
    representations of that measurement, unit normalized to cm/mm.

    B1: representations of the same measurement are recognized by
    NUMBER-SET OVERLAP and unioned — a prompt-shaped single ('1.4'), a
    composite ('1.4 x 3.1 x 4.2'), and the same triple printed in a
    different order are ONE measurement (greatest dimension 4.2), never
    two conflicting values under one canonical name. Disjoint number
    sets are DISTINCT measurements and stay separate items (fusion
    indexes them; it never folds them).

    Items without a resolvable length unit are passed through untouched,
    EXCEPT a size-keyword item whose numbers intersect an
    already-canonicalized measurement of the same vote — that is the same
    measurement in a less specific representation ('4.2' with no unit
    next to '4.2 x 3.1 x 1.4 cm') and would double-confirm; drop it.
    Non-intersecting unit-less items are kept (fusion flags genuine
    disagreement — never silently guessed)."""
    canon: list[dict] = []
    pool: list[dict] = []
    for it in items:
        val = str(it.get("value") or "").strip()
        if not _SIZE_KEY.search(it.get("name") or ""):
            canon.append(it)
            continue
        nums = _NUM_RE.findall(val)
        if not nums:
            canon.append(it)
            continue
        unit = _canon_length_unit(it.get("unit")) or _canon_length_unit(val)
        if not unit:
            canon.append(it)
            continue
        pool.append({"nums": list(nums), "fset": {float(n) for n in nums},
                     "unit": unit, "item": it})
    # union-find: representations sharing ANY printed number are the same
    # measurement (matches fuse's numeric-compatibility doctrine: '4.2'
    # vs '4.2 x 3.1 x 1.4' is one measurement in two representations).
    parent = list(range(len(pool)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            if pool[i]["fset"] & pool[j]["fset"]:
                parent[find(j)] = find(i)
    comps: dict[int, list[dict]] = {}
    for i in range(len(pool)):
        comps.setdefault(find(i), []).append(pool[i])
    canon_numsets: list[frozenset] = []
    for members in comps.values():
        all_nums = [n for m in members for n in m["nums"]]
        unit = next((m["unit"] for m in members if m["unit"]), None)
        first = members[0]["item"]
        canon.append({
            "type": first.get("type") or "finding",
            "name": CANON_SIZE_NAME,
            "value": max(all_nums, key=float),  # greatest dimension, as printed
            "unit": unit,
            "ref_range": None,
            "flag": first.get("flag"),
        })
        canon_numsets.append(frozenset().union(*[m["fset"] for m in members]))
    # second pass: drop unit-less size items that re-state an already
    # canonicalized measurement (same numbers, less specific representation)
    out: list[dict] = []
    for it in canon:
        val = str(it.get("value") or "").strip()
        if it["name"] != CANON_SIZE_NAME and _SIZE_KEY.search(it.get("name") or ""):
            fset = frozenset(float(n) for n in _NUM_RE.findall(val))
            if fset and any(fset & cs for cs in canon_numsets):
                continue  # duplicate representation of the same measurement
        out.append(it)
    # dedupe identical (name, value, unit) signatures within one vote: the
    # composite row and the greatest-dimension row of the SAME measurement
    # canonicalize identically and must not double-attest.
    seen: set = set()
    final: list[dict] = []
    for it in out:
        sig = (it["name"], str(it.get("value")), it.get("unit"))
        if sig in seen:
            continue
        seen.add(sig)
        final.append(it)
    return final


# --- B2/B3: radiology-axis item schema + type aliases --------------------

RADIAXIS_TYPES = ("impression", "follow_up_interval", "laterality", "urgency",
                  "qualitative_finding")

_TYPE_ALIASES = {
    "impression": "impression",
    "impressions": "impression",
    "follow_up_interval": "follow_up_interval",
    "follow-up interval": "follow_up_interval",
    "follow_up": "follow_up_interval",
    "follow-up": "follow_up_interval",
    "followup interval": "follow_up_interval",
    "laterality": "laterality",
    "urgency": "urgency",
    "qualitative_finding": "qualitative_finding",
    "qualitative finding": "qualitative_finding",
    "qualitative": "qualitative_finding",
}

_STRUCT_KEYS = ("interval", "interval_unit", "routine_urgent", "laterality",
                "state", "modifier", "stated", "derived")

SYSTEM_PROMPT = (
    "You are a clinical records extraction engine. Extract structured "
    "items from the document text. Item schema:\n"
    '{"items": [{"type": str, "name": str, "value": str, "unit": str|null, '
    '"ref_range": str|null, "flag": str|null, "interval": number|null, '
    '"interval_unit": "d|wk|mo|y"|null, "routine_urgent": "routine|urgent"|null, '
    '"laterality": "right|left|bilateral"|null, "state": "present|absent"|null, '
    '"modifier": str|null, "stated": str|null, "derived": str|null}], '
    '"abstentions": []}\n'
    '"type" is one of: lab, med, finding, impression, follow_up_interval, '
    "laterality, urgency, qualitative_finding.\n"
    "Rules: capture every lab table row (name, value, unit, reference range, "
    "flag; empty flag = null); capture every medication (name, value=dose "
    "string, unit, no range); capture key NUMERIC facts from narrative text "
    "as findings (e.g. lymph node counts, tumor measurements) with the "
    "quantity in 'value' and its unit in 'unit'. Follow synoptic pathology "
    "conventions: a count written 'X of Y' (e.g. '14 of 28 positive') is TWO "
    "items — '<structure> positive' with value X and '<structure> examined' "
    "with value Y (unit 'nodes' for lymph node counts); a multi-dimensional "
    "measurement 'A x B x C unit' is ALSO reported as an item named "
    "'Tumor size (greatest dimension)' whose value is the GREATEST (largest) "
    "printed dimension of that measurement, with that unit. "
    "Radiology narrative axis — extract as structured items: "
    "(a) impression: type 'impression', name 'Impression', value = the "
    "impression text verbatim; "
    "(b) recommended follow-up: type 'follow_up_interval', name 'Follow-up "
    "interval', interval = the number, interval_unit one of d|wk|mo|y, "
    "routine_urgent = routine or urgent as the report states it; "
    "(c) laterality: type 'laterality', name = the structure or exam, "
    "laterality = right|left|bilateral — ONLY when the report explicitly "
    "states it, never inferred; "
    "(d) urgency: type 'urgency', name 'Urgency', stated = the urgency word "
    "exactly as printed in the report, derived = your own assessment from "
    "clinical context; keep stated and derived SEPARATE; omit a field only "
    "when it is absent; "
    "(e) qualitative findings (e.g. tears, cobblestoning, fluid collections, "
    "vascular flow, a fracture present or absent): type "
    "'qualitative_finding', name = the finding, state = present|absent, "
    "modifier = any qualifier (e.g. 'mild', 'partial-thickness'), value = a "
    "short verbatim phrase. "
    "Copy values EXACTLY as printed — never compute, never guess, never "
    "normalize numbers. If a value is absent, omit the item. "
    "ABSTENTION: if you cannot reliably extract qualitative or radiology "
    "findings, do NOT silently omit them — include "
    '"abstentions": ["qualitative"] in your output object. '
    "Output ONE JSON object and nothing else."
)


def call_gate(model: str, user_text: str, max_tokens: int) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    status, resp = net.http_json(
        "POST",
        GATE_URL + "/chat/completions",
        body,
        headers={"Authorization": "Bearer " + os.environ.get("GATE_API_KEY", "")},
        timeout=300,
    )
    if status != 200:
        raise RuntimeError(f"gate {model} HTTP {status}: {str(resp)[:300]}")
    msg = resp["choices"][0]["message"]
    content = msg.get("content") or msg.get("reasoning_content") or ""
    items, abstentions = _parse_output(content)
    return {"model": model, "raw": content, "items": items,
            "abstentions": abstentions}


def run_vote(doc_text: str) -> list[dict]:
    """Two independent local-gate extractions (the fused vote inputs).

    RX-FIX (defect 1): each vote is canonicalized BEFORE fusion — size
    measurements are reduced to one deterministic synoptic item per
    measurement so voter phrasing cannot split the vote.

    B3: each vote carries its abstention token through to fusion so a
    voter that cannot do qualitative work is distinguished from a voter
    that extracted and disagreed."""
    votes = [
        call_gate(VOTER_DEFAULT, doc_text, 8192),
        call_gate(VOTER_REVIEWER, doc_text, 16384),  # reviewer thinking budget >=16K
    ]
    return [{"model": v["model"], "raw": v["raw"],
             "items": canonicalize_size_items(v["items"]),
             "abstentions": v["abstentions"]} for v in votes]


def _norm_item(it: dict) -> dict:
    t = str(it.get("type") or "lab").strip().lower()
    t = _TYPE_ALIASES.get(t, t)
    out = {
        "type": t,
        "name": str(it["name"]).strip(),
        "value": _s(it.get("value")),
        "unit": _s(it.get("unit")),
        "ref_range": _s(it.get("ref_range")),
        "flag": _s(it.get("flag")),
    }
    for k in _STRUCT_KEYS:
        v = _s(it.get(k))
        if v is not None:
            out[k] = v
    return out


def _parse_output(content: str) -> tuple[list[dict], list[str]]:
    """Parse a voter response -> (items, abstentions). B3: the abstention
    token makes a silent empty extraction impossible to mistake for
    'nothing to extract'."""
    obj = _outer_json(content)
    if obj is not None:
        abstentions = []
        for a in obj.get("abstentions", []) or []:
            a = str(a).strip().lower()
            if a:
                abstentions.append(a)
        items = []
        for it in obj.get("items", []) or []:
            if isinstance(it, dict) and it.get("name") and it.get("value") is not None:
                items.append(_norm_item(it))
        return items, abstentions
    # fallback: repair truncated JSON arrays (wave-1 behavior preserved)
    m = re.search(r'\[\s*\{.*\}\s*\]', content, re.S)
    if m:
        try:
            arr = json.loads(m.group(0))
            return ([_norm_item(i) for i in arr
                     if isinstance(i, dict) and i.get("name")
                     and i.get("value") is not None], [])
        except Exception:
            pass
    return [], []


def _outer_json(content: str) -> dict | None:
    # find the outermost JSON object in the content
    start = content.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(content)):
        if content[i] == "{":
            depth += 1
        elif content[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(content[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _parse_items(content: str) -> list[dict]:
    # compatibility wrapper (wave-1 probes): items only, no abstentions
    return _parse_output(content)[0]


def _s(v) -> str | None:
    if v is None:
        return None
    v = str(v).strip()
    return v or None
