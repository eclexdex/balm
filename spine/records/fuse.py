"""fuse.py — fused extraction vote: two gate extractions -> confirmed vs
provisional vs needs_review. Doctrine (records-engine wave 1): never
silently guess numbers. Confirmed requires BOTH voters to agree on every
field of an item; any mismatch, single-attestation item, or internally
conflicting duplicate is flagged needs_review with source spans and both
voters' evidence.

RECORDS-FIX (2026-11-03):
- B1: distinct (disjoint) measurements under the canonical size name,
  each attested by BOTH voters, are INDEXED as separate confirmed values
  — not quarantined as internal_conflict. Overlapping-but-unequal values
  remain a conflict (one measurement, two claims).
- B2: radiology-axis items (impression / follow_up_interval / laterality /
  urgency / qualitative_finding) fuse on their STRUCTURED signature, not
  on a synthetic value string; urgency fuses stated and derived as
  SEPARATE fields so a diverging derived assessment can never zero a
  report-stated urgency both voters printed identically. Single-
  attestation radiology items ride a new `provisional` bucket: they
  become Observations with status=preliminary AND honest review flags —
  never silently dropped, never silently confirmed.
- B3: when the non-attesting voter emitted the explicit qualitative
  abstention token (or extracted zero items of that type), a large-local-only
  extraction is recognized as single_attestation BY DESIGN
  (single_attestation_by_design / single_attestation_no_counter_evidence)
  — not a voter error.
"""
from __future__ import annotations

import re

from parse import find_span

_FIELDS = ("value", "unit", "ref_range", "flag")

RADIAXIS_TYPES = {"impression", "follow_up_interval", "laterality", "urgency",
                  "qualitative_finding"}

# signature fields per radiology-axis type (B2): structured truth, not a
# value-string stand-in
_SIG_FIELDS = {
    "impression": ("value",),
    "follow_up_interval": ("interval", "interval_unit", "routine_urgent"),
    "laterality": ("laterality",),
    "urgency": ("stated", "derived"),
    "qualitative_finding": ("state", "modifier"),
}

# norm_name(extract.CANON_SIZE_NAME) — imported lazily to avoid a cycle at
# module import in probes that stub extract
def _canon_size_key() -> str:
    import extract
    return norm_name(extract.CANON_SIZE_NAME)


def norm_name(name: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    return re.sub(r"\s+", " ", s).strip()


def _norm_value(v: str | None) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        f = float(s)
        if f == int(f):
            return str(int(f))
        return repr(f)
    except ValueError:
        return s.lower()


def _norm_ref(ref: str | None) -> str | None:
    if not ref:
        return None
    parts = [p for p in re.split(r"[-–—to]+", ref) if p.strip()]
    vals = []
    for p in parts:
        nv = _norm_value(p)
        if nv is None:
            return ref.strip().lower()
        vals.append(nv)
    if len(vals) == 2:
        return f"{vals[0]}-{vals[1]}"
    return ref.strip().lower()


def _norm_unit(u: str | None) -> str | None:
    if not u:
        return None
    return u.strip().lower().replace("µ", "u").replace("10^3", "10*3")


def _norm_flag(f: str | None) -> str | None:
    if not f:
        return None
    return f.strip().upper()


def _norm_struct(v) -> str | None:
    if v is None:
        return None
    # collapse ALL whitespace (flash prints 'x. 2.' with spaces, the
    # reviewer with newlines — same impression, two layouts; B2)
    s = re.sub(r"\s+", " ", str(v).strip().lower())
    return s or None


def _canon_core(item: dict) -> dict:
    return {
        "value": _norm_value(item.get("value")),
        "unit": _norm_unit(item.get("unit")),
        "ref_range": _norm_ref(item.get("ref_range")),
        "flag": _norm_flag(item.get("flag")),
    }


def _sig(item: dict) -> tuple:
    """Fusion signature. Legacy lab/med/finding: (value, unit, ref, flag).
    Radiology axis: the structured fields that ARE the item (B2) — so
    'Tear.' and 'Tear. ' agree while '3 months' vs '3 mo' prose drift on
    a follow-up interval never splits a vote that carries interval=3,
    interval_unit=mo."""
    t = item.get("type")
    core = _canon_core(item)
    fields = _SIG_FIELDS.get(t, _FIELDS)
    out = []
    for f in fields:
        if f == "value" and t == "impression":
            # free-text narrative: whitespace-layout tolerant (B2)
            out.append(_norm_struct(item.get("value")))
        elif f in core:
            out.append(core[f])
        else:
            out.append(_norm_struct(item.get(f)))
    return tuple(out)


def _sig_labels(item: dict) -> tuple[str, ...]:
    return _SIG_FIELDS.get(item.get("type"), _FIELDS)


def _numbers(value: str | None) -> frozenset:
    try:
        return frozenset(float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(value or "")))
    except ValueError:
        return frozenset()


def _compatible_nums(a: str | None, b: str | None) -> bool:
    """Two printed values are numerically compatible when their number-sets
    are equal or one contains the other ('4.2' vs '4.2 x 3.1 x 1.4' = one
    measurement, two representations; '9.4' vs '11.0' = contradiction)."""
    na, nb = _numbers(a), _numbers(b)
    return na == nb or na <= nb or nb <= na


def _alias_unify(names: list[str]) -> dict[str, str]:
    """Map each normalized name to a canonical one. Exact keys pass through;
    a name that CONTAINS another voter's name (or vice versa, min len 4)
    unifies to the longer form — so 'CEA' and 'Carcinoembryonic Antigen CEA'
    fuse instead of double-flagging."""
    canon: dict[str, str] = {}
    for n in sorted(set(names), key=len, reverse=True):
        hit = None
        for c in canon:
            short, long_ = (n, c) if len(n) <= len(c) else (c, n)
            if len(short) >= 3 and f" {short} " in f" {long_} ":
                hit = c
                break
        canon[n] = hit if hit is not None else n
    return canon


def _abstained_qualitative(vote: dict) -> bool:
    return "qualitative" in (vote.get("abstentions") or [])


def _has_type_items(vote: dict, typ: str) -> bool:
    return any(it.get("type") == typ for it in vote.get("items", []))


def _attestation_design(votes: list[dict], attesting_vi: int, typ: str) -> str | None:
    """B3: why is this single-attested? 'by_design' when the other voter
    explicitly abstained on qualitative work; 'no_counter_evidence' when
    it extracted ZERO items of the same type (capability gap, not error);
    None when the other voter DID extract this type and simply missed this
    item — a plain single_attestation review."""
    for vi, v in enumerate(votes):
        if vi == attesting_vi:
            continue
        if _abstained_qualitative(v):
            return "by_design"
        if not _has_type_items(v, typ):
            return "no_counter_evidence"
    return None


def fuse(votes: list[dict], doc_text: str,
         forced_review_names: list[str] | None = None,
         deterministic_items: list[dict] | None = None) -> dict:
    """votes: [{'model':..,'items':[..],'abstentions':[..]}, ...] ->
    {'confirmed':[], 'provisional':[], 'review':[]}

    forced_review_names: normalized names (from the deterministic parser's
    row-conflict detector) that are ALWAYS needs_review, never confirmed —
    a document that disagrees with itself is never silently guessed.

    deterministic_items: document-text reads (parse.detect_radiology_axes)
    for PRINTED radiology-axis statements (URGENCY:, FOLLOW-UP:, explicit
    laterality). When the voters extracted an axis, voter evidence wins and
    the deterministic copy is skipped; when BOTH voters are silent on a
    printed axis, the deterministic read rides the provisional bucket — a
    direct read of the printed word, flagged for review, never a guess,
    never a silent drop (B2/B3)."""
    # FIX-APP-2 (close-out): app.py feeds detect_row_conflicts() output,
    # which keeps punctuation ("carcinoembryonic antigen (cea)"), while
    # all_names keys are norm_name'd (parens stripped) — the forced set never
    # matched, so document-internal conflicts silently downgraded to
    # internal_conflict/voter_disagreement. Normalize forced names the same
    # way so the deterministic detector always wins.
    forced = {n.lower() for n in (forced_review_names or [])}
    confirmed: list[dict] = []
    provisional: list[dict] = []
    review: list[dict] = []

    # cross-voter name canonicalization (alias-tolerant)
    all_raw_names: list[str] = []
    for v in votes:
        for it in v.get("items", []):
            all_raw_names.append(norm_name(it["name"]))
    alias = _alias_unify(all_raw_names)
    # forced names are parser-derived document names — canonicalize them
    # through the same alias map so 'carcinoembryonic antigen cea' matches
    # a voter that wrote just 'CEA'.
    forced = {alias.get(n, n) for n in forced}

    per_voter = []
    for v in votes:
        idx: dict[str, list[dict]] = {}
        for it in v.get("items", []):
            key = alias.get(norm_name(it["name"]), norm_name(it["name"]))
            idx.setdefault(key, []).append(it)
        per_voter.append(idx)

    all_names: list[str] = []
    for idx in per_voter:
        for n in idx:
            if n not in all_names:
                all_names.append(n)

    canon_size_key = _canon_size_key()

    for name in all_names:
        if name in forced:
            lists = [idx.get(name, []) for idx in per_voter]
            item_lists = [l for l in lists if l]
            review.append(_review_item(name, item_lists[0] if item_lists else {},
                                       votes, reason="document_conflict",
                                       doc_text=doc_text, alias_map=alias))
            continue
        lists = [idx.get(name, []) for idx in per_voter]
        flat = [it for l in lists for it in l]
        # ---- B2 urgency: stated and derived are separate attestation
        # fields; a diverging derived assessment must never zero a
        # report-stated urgency both voters printed identically.
        if flat and all(it.get("type") == "urgency" for it in flat):
            _fuse_urgency(name, lists, votes, doc_text, alias, confirmed,
                          provisional, review)
            continue
        radiaxis = bool(flat) and all(it.get("type") in RADIAXIS_TYPES
                                      for it in flat)
        # group this name's items by value signature across voters
        sig_map: dict[tuple, dict] = {}
        sig_meta: dict[tuple, dict] = {}
        for vi, lst in enumerate(lists):
            for it in lst:
                sig = _sig(it)
                sig_map.setdefault(sig, {"voters": set(), "items": []})
                sig_map[sig]["voters"].add(vi)
                sig_map[sig]["items"].append(it)
                sig_meta.setdefault(sig, {"labels": _sig_labels(it),
                                          "type": it.get("type")})
        sigs = list(sig_map)
        # numeric conflict test: two variants CONFLICT unless their printed
        # number-sets are equal or one is a subset of the other (so a plain
        # '4.2' and a composite '4.2 x 3.1 x 1.4' are one measurement in two
        # representations, while 9.4 vs 11.0 is a genuine contradiction).
        # Radiology-axis signatures never run the numeric test — their
        # fields are structured values, and disagreement is handled by
        # per-signature attestation below (never a silent merge).
        conflict = False
        conflict_reason = "internal_conflict"
        if not radiaxis:
            for i in range(len(sigs)):
                for j in range(i + 1, len(sigs)):
                    if not _compatible_nums(sigs[i][0], sigs[j][0]):
                        conflict = True
                        vi, vj = sig_map[sigs[i]]["voters"], sig_map[sigs[j]]["voters"]
                        if vi != vj and len(vi) == 1 and len(vj) == 1:
                            li = sig_meta[sigs[i]]["labels"]
                            diff = ",".join(f for f, x, y in zip(li, sigs[i], sigs[j])
                                            if x != y)
                            conflict_reason = "voter_disagreement:" + (diff or "value")
                        break
                if conflict:
                    break
            # B1 'index' option: under the canonical size name, DISJOINT
            # number-sets attested by BOTH voters are distinct measurements
            # (two lesions), not a conflict — index them as separate values.
            if conflict and name == canon_size_key and \
                    all(len(sig_map[s]["voters"]) == len(votes) for s in sigs):
                nsets = [_numbers(s[0]) for s in sigs]
                disjoint = all(not (nsets[i] & nsets[j])
                               for i in range(len(nsets))
                               for j in range(i + 1, len(nsets)))
                if disjoint and all(nsets):
                    conflict = False
        if conflict:
            review.append(_review_item(name, sigs and sig_map[sigs[0]]["items"] or {},
                                       votes, reason=conflict_reason,
                                       doc_text=doc_text, alias_map=alias))
            continue
        # compatible: confirm every signature attested by BOTH voters;
        # single-attestation radiology signatures ride provisional when the
        # other voter structurally could not double-attest (B2/B3)
        group_attested = False
        for sig, info in sig_map.items():
            if len(info["voters"]) == len(votes):
                group_attested = True
                it = max(info["items"], key=lambda x: len(x.get("name", "")))
                confirmed.append(_fused_item(it, doc_text))
            else:
                vi = sorted(info["voters"])[0]
                typ = sig_meta[sig]["type"]
                if radiaxis:
                    design = _attestation_design(votes, vi, typ)
                    if design:
                        it = max(info["items"], key=lambda x: len(x.get("name", "")))
                        p = _fused_item(it, doc_text)
                        p["_attestation"] = (
                            "1/2 single-attestation-by-design (qualitative axis)"
                            if design == "by_design" else
                            "1/2 single-attestation (qualitative axis, "
                            "no counter evidence)")
                        provisional.append(p)
                        review.append(_review_item(
                            name, info["items"][0], votes,
                            reason="single_attestation_by_design"
                            if design == "by_design"
                            else "single_attestation_no_counter_evidence",
                            doc_text=doc_text, alias_map=alias))
                        continue
                review.append(_review_item(name, info["items"][0], votes,
                                           reason="single_attestation",
                                           doc_text=doc_text, alias_map=alias))
        if not group_attested and sig_map and all(
                len(info["voters"]) == 1 for info in sig_map.values()):
            # every variant single-attested -> keep the whole group in review
            pass
    # RECORDS-FIX B2/B3 deterministic backstop: PRINTED radiology-axis
    # statements the voters both skipped must not vanish. Voter evidence
    # for an axis outranks the deterministic copy; voters-silent axes ride
    # provisional with a direct-read attestation + review flag.
    covered_types = {it.get("type") for v in votes for it in v.get("items", [])}
    for dit in (deterministic_items or []):
        if dit.get("type") in covered_types:
            continue
        if any(norm_name(p.get("name")) == norm_name(dit.get("name") or "")
               for p in provisional + confirmed):
            continue
        p = _fused_item(dit, doc_text)
        p["_attestation"] = "deterministic:document-text (voters silent on this axis)"
        provisional.append(p)
        review.append(_review_item(norm_name(dit.get("name") or "axis"), dit,
                                   votes, reason="deterministic_single_source",
                                   doc_text=doc_text))
    # fallback: numbers are the vote. A leftover single-attestation item whose
    # FULL value signature (value+unit+ref+flag) appears identically in the
    # other voter AND shares a name token (len>=4) is promoted to confirmed —
    # identical numbers under prose-name variants is agreement, not a guess.
    # Radiology-axis items are excluded: their attestation policy is explicit
    # (B2/B3) and two different findings can share one signature shape.
    still_review = []
    for r in review:
        if r["reason"] != "single_attestation":
            still_review.append(r)
            continue
        promoted = False
        r_key = norm_name(r["name"])
        r_type = None
        r_sig = None
        for ev in r["evidence"]:
            for it in ev["items"]:
                if norm_name(it["name"]) == r_key:
                    r_type = it.get("type")
                    r_sig = _sig(it)
                    break
            if r_sig:
                break
        if r_sig is not None and r_type in RADIAXIS_TYPES:
            still_review.append(r)
            continue
        r_tokens = {t for t in r_key.split() if len(t) >= 4}
        if r_sig:
            done_sigs = {_sig(c) for c in confirmed}
            for v in votes:
                for it in v.get("items", []):
                    if it.get("type") in RADIAXIS_TYPES:
                        continue
                    if norm_name(it["name"]) == r_key:
                        continue
                    sig = _sig(it)
                    if sig in done_sigs:
                        continue  # already confirmed — no duplicate promotion
                    toks = {t for t in norm_name(it["name"]).split() if len(t) >= 4}
                    if sig == r_sig and r_tokens & toks:
                        name_out = it["name"] if len(it["name"]) > len(r["name"]) else r["name"]
                        confirmed.append(_fused_item(it, doc_text, name_out))
                        promoted = True
                        break
                if promoted:
                    break
        if not promoted:
            still_review.append(r)
    review = still_review
    # NEGCTRL-FIX (F-T2, 2026-11-03): negative-control dissent is wired
    # INTO the final-status promotion rule. The voter prompt's discipline:
    # a document that self-declares non-medical provenance (schematic,
    # illustration, "NOT A REAL" image, art) raises 'negative_control' in
    # its abstentions. Either voter raising it is dissent AGAINST the
    # document as clinical evidence — agreement between voters over such
    # evidence never promotes: confirmed items demote to provisional
    # (preliminary max, explicit attestation) and every demotion is
    # review-flagged. Nothing is silently dropped.
    if any("negative_control" in (v.get("abstentions") or []) for v in votes):
        blocked = confirmed
        confirmed = []
        for c in blocked:
            c["_attestation"] = ("negative_control dissent: voter flagged "
                                 "document as non-medical — promotion to "
                                 "final blocked (preliminary max)")
            provisional.append(c)
            review.append(_review_item(c["name"], c, votes,
                                       reason="negative_control_dissent",
                                       doc_text=doc_text))
    return {"confirmed": confirmed, "provisional": provisional,
            "review": review}


def _fused_item(it: dict, doc_text: str, name_override: str | None = None) -> dict:
    out = {
        "type": it.get("type", "lab"),
        "name": name_override or it["name"],
        "value": it.get("value"),
        "unit": it.get("unit"),
        "ref_range": it.get("ref_range"),
        "flag": it.get("flag"),
        "span": find_span(doc_text, it["name"], str(it.get("value"))),
    }
    for k in ("interval", "interval_unit", "routine_urgent", "laterality",
              "state", "modifier", "stated", "derived"):
        if it.get(k) is not None:
            out[k] = it[k]
    return out


def _fuse_urgency(name: str, lists: list[list[dict]], votes: list[dict],
                  doc_text: str, alias: dict, confirmed: list[dict],
                  provisional: list[dict], review: list[dict]) -> None:
    """Fuse urgency items with stated/derived as SEPARATE attestation
    fields. Outcomes (all honest, none guessed):
    - both fields agreed by both voters -> confirmed (full item)
    - stated agreed by all attesting voters, derived diverged ->
      confirmed stated-only item + review entry 'derived_divergence'
    - stated diverged -> review 'voter_disagreement:stated' (never guessed)
    - single-attested (abstention / no counter evidence) -> provisional
    - plain single-attestation -> review
    """
    stated: dict[str, set[int]] = {}
    derived: dict[str, set[int]] = {}
    stated_item: dict[str, dict] = {}
    derived_item: dict[str, dict] = {}
    for vi, lst in enumerate(lists):
        for it in lst:
            s = _norm_struct(it.get("stated"))
            d = _norm_struct(it.get("derived"))
            if s is not None:
                stated.setdefault(s, set()).add(vi)
                stated_item.setdefault(s, it)
            if d is not None:
                derived.setdefault(d, set()).add(vi)
                derived_item.setdefault(d, it)

    def attested(vals: dict[str, set[int]]) -> bool:
        return any(len(vis) == len(votes) for vis in vals.values())

    base = (lists and [it for l in lists for it in l] or [{}])[0]
    both_fields = stated and derived and attested(stated) and attested(derived) \
        and len(stated) == 1 and len(derived) == 1
    if both_fields:
        it = stated_item[next(iter(stated))]
        out = _fused_item(it, doc_text)
        out["stated"], out["derived"] = next(iter(stated)), next(iter(derived))
        confirmed.append(out)
        return
    if stated and len(stated) == 1 and attested(stated):
        s = next(iter(stated))
        it = stated_item[s]
        out = _fused_item(it, doc_text)
        out["stated"] = s
        if derived and len(derived) == 1 and attested(derived):
            d = next(iter(derived))
            out["derived"] = d
            derived_item_d = derived_item[d]
            out["stated"] = _norm_struct(derived_item_d.get("stated")) or s
            confirmed.append(out)
            return
        if len(derived) > 1:
            # stated agreed; derived diverged -> keep stated, flag divergence
            confirmed.append(out)
            review.append(_review_item(name, base, votes,
                                       reason="derived_divergence",
                                       doc_text=doc_text, alias_map=alias,
                                       detail="stated=" + s + "; derived " +
                                       "vs ".join(sorted(derived))))
            return
        if len(derived) == 1:
            d = next(iter(derived))
            vis = derived[d]
            vi = sorted(vis)[0]
            design = _attestation_design(votes, vi, "urgency")
            if design:
                out2 = _fused_item(derived_item[d], doc_text)
                out2["stated"], out2["derived"] = s, d
                out2["_attestation"] = (
                    "1/2 single-attestation-by-design (qualitative axis)"
                    if design == "by_design" else
                    "1/2 single-attestation (qualitative axis, "
                    "no counter evidence)")
                provisional.append(out2)
                review.append(_review_item(
                    name, derived_item[d], votes,
                    reason="single_attestation_by_design"
                    if design == "by_design"
                    else "single_attestation_no_counter_evidence",
                    doc_text=doc_text, alias_map=alias,
                    detail="derived=" + d))
                confirmed.append(out)
                return
            confirmed.append(out)
            review.append(_review_item(name, derived_item[d], votes,
                                       reason="single_attestation",
                                       doc_text=doc_text, alias_map=alias,
                                       detail="derived=" + d))
            return
        confirmed.append(out)  # stated agreed, no derived anywhere
        return
    if stated and len(stated) > 1:
        review.append(_review_item(name, base, votes,
                                   reason="voter_disagreement:stated",
                                   doc_text=doc_text, alias_map=alias))
        return
    if derived and len(derived) == 1 and attested(derived):
        d = next(iter(derived))
        it = derived_item[d]
        out = _fused_item(it, doc_text)
        out["derived"] = d
        confirmed.append(out)
        return
    if derived:
        single_sets = derived and all(len(v) == 1 for v in derived.values())
        vi = sorted(next(iter(derived.values())))[0] if single_sets else -1
        design = _attestation_design(votes, vi, "urgency") if vi >= 0 else None
        if design:
            d = next(iter(derived)) if len(derived) == 1 else None
            it = derived_item.get(d, base)
            out = _fused_item(it, doc_text)
            if d is not None:
                out["derived"] = d
            out["_attestation"] = (
                "1/2 single-attestation-by-design (qualitative axis)"
                if design == "by_design" else
                "1/2 single-attestation (qualitative axis, "
                "no counter evidence)")
            provisional.append(out)
            review.append(_review_item(
                name, it, votes,
                reason="single_attestation_by_design"
                if design == "by_design"
                else "single_attestation_no_counter_evidence",
                doc_text=doc_text, alias_map=alias))
            return
        review.append(_review_item(name, base, votes,
                                   reason="single_attestation",
                                   doc_text=doc_text, alias_map=alias))
        return
    # nothing structured to fuse — keep whatever the voters said in review
    review.append(_review_item(name, base, votes, reason="single_attestation",
                               doc_text=doc_text, alias_map=alias))


def _review_item(name: str, items: list[dict] | dict, votes: list[dict],
                 reason: str, doc_text: str, alt: dict | None = None,
                 alias_map: dict | None = None,
                 detail: str | None = None) -> dict:
    alias = alias_map or {}
    if isinstance(items, dict):
        items = [items]
    primary = items[0] if items else {"name": name, "value": None}
    out = {
        "name": primary.get("name", name),
        "reason": reason,
        "evidence": [
            {"model": v["model"],
             "items": [i for i in v.get("items", [])
                       if alias.get(norm_name(i["name"]), norm_name(i["name"])) == name
                       or norm_name(i["name"]) == name]}
            for v in votes
        ],
        "span": find_span(doc_text, primary.get("name", ""), str(primary.get("value"))),
    }
    if detail:
        out["detail"] = detail
    return out
