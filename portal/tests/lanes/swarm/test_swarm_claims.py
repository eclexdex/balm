"""Unit tests: agent-output parsing + the citation guard (hallucination guard)."""
from __future__ import annotations

import json

from balm.lanes.swarm.engine import claims as C

from swarmhelpers import agent_json, claim


# ------------------------------------------------------------ parsing
def test_parse_basic_json():
    out = C.parse_agent_output(agent_json([
        claim("nodule stable", ["record:7"], 0.8)]), "radiology")
    assert len(out) == 1
    c = out[0]
    assert c.text == "nodule stable"
    assert c.cites == ["record:7"]
    assert c.confidence == 0.8
    assert c.agent == "radiology"
    assert c.stance == "support"


def test_parse_fenced_json():
    text = "```json\n" + agent_json([claim("a", ["record:1"])]) + "\n```"
    assert len(C.parse_agent_output(text, "labs")) == 1


def test_parse_json_wrapped_in_prose():
    text = ("Here is my review, as requested: "
            + agent_json([claim("a", ["record:1"]), claim("b", ["pmid:123"])])
            + " — done.")
    out = C.parse_agent_output(text, "labs")
    assert [c.text for c in out] == ["a", "b"]


def test_parse_skips_malformed_entries():
    raw = json.dumps({"claims": [
        {"cites": ["record:1"], "confidence": 0.5},  # no text
        {"text": "x" * 601, "cites": ["record:1"]},  # too long
        "not a dict",
        {"text": "ok", "cites": ["record:1"]},
    ]})
    out = C.parse_agent_output(raw, "radiology")
    assert len(out) == 1 and out[0].text == "ok"


def test_parse_confidence_normalization():
    raw = json.dumps({"claims": [
        {"text": "pct", "cites": ["record:1"], "confidence": 80},
        {"text": "neg", "cites": ["record:1"], "confidence": -3},
        {"text": "big", "cites": ["record:1"], "confidence": 250},
        {"text": "str", "cites": ["record:1"], "confidence": "0.5"},
        {"text": "junk", "cites": ["record:1"], "confidence": "high"},
    ]})
    out = C.parse_agent_output(raw, "labs")
    confs = {c.text: c.confidence for c in out}
    assert confs["pct"] == 0.8
    assert confs["neg"] == 0.0
    assert confs["big"] == 1.0
    assert confs["str"] == 0.5
    assert confs["junk"] == 0.0


def test_parse_stance_normalized():
    raw = json.dumps({"claims": [
        {"text": "s", "cites": ["record:1"], "stance": "DISSENT"},
        {"text": "n", "cites": ["record:1"], "stance": "challenges"},
    ]})
    out = C.parse_agent_output(raw, "skeptic")
    assert [c.stance for c in out] == ["dissent", "support"]


def test_parse_garbage_returns_empty():
    assert C.parse_agent_output("", "radiology") == []
    assert C.parse_agent_output("no json here at all", "radiology") == []
    assert C.parse_agent_output("{broken", "radiology") == []
    assert C.parse_agent_output(json.dumps({"claims": "nope"}), "radiology") == []


def test_parse_caps_cites_list():
    cites = [f"record:{i}" for i in range(20)]
    out = C.parse_agent_output(agent_json([claim("a", cites)]), "labs")
    assert len(out[0].cites) == C.MAX_CITES


# ------------------------------------------------------------- the guard
def test_guard_keeps_valid_record_and_pmid_cites():
    cl = [C.Claim("ok", ["record:1", "pmid:5"], 0.5)]
    g = C.guard_claims(cl, {"1"}, {"5"})
    assert len(g.kept) == 1
    assert g.kept[0].cites == ["record:1", "pmid:5"]
    assert g.dropped_uncited == 0 and g.dropped_foreign == 0


def test_guard_drops_uncited_claim_and_counts_it():
    cl = [C.Claim("no cites", [], 0.9), C.Claim("ok", ["record:1"])]
    g = C.guard_claims(cl, {"1"})
    assert g.dropped_uncited == 1
    assert len(g.kept) == 1 and g.kept[0].text == "ok"


def test_guard_drops_foreign_record_cite_from_kept_claim():
    cl = [C.Claim("mixed", ["record:1", "record:999"], 0.7)]
    g = C.guard_claims(cl, {"1"})
    assert len(g.kept) == 1
    assert g.kept[0].cites == ["record:1"]
    assert g.foreign_cites_dropped == 1
    assert g.dropped_foreign == 0  # claim survived with its valid cite


def test_guard_drops_claim_whose_cites_are_all_foreign():
    cl = [C.Claim("all foreign", ["record:999"], 0.9)]
    g = C.guard_claims(cl, {"1"})
    assert g.kept == []
    assert g.dropped_foreign == 1
    assert g.foreign_cites_dropped == 1


def test_guard_pmid_outside_allowed_hits_is_dropped():
    cl = [C.Claim("bad pmid", ["pmid:999"], 0.9),
          C.Claim("good pmid", ["pmid:00000001"], 0.9)]
    g = C.guard_claims(cl, set(), {"00000001"})
    assert g.dropped_foreign == 1
    assert [c.text for c in g.kept] == ["good pmid"]
    assert g.foreign_cites_dropped == 1


def test_guard_pmid_format_only_when_no_hit_set():
    cl = [C.Claim("any digits ok", ["pmid:12345"], 0.9),
          C.Claim("not digits", ["pmid:12a45"], 0.9)]
    g = C.guard_claims(cl, set(), None)
    assert [c.text for c in g.kept] == ["any digits ok"]
    assert g.foreign_cites_dropped == 1


def test_guard_drops_unparseable_cite_format():
    cl = [C.Claim("weird cites", ["web:http://x", "record:1"], 0.5)]
    g = C.guard_claims(cl, {"1"})
    assert g.kept[0].cites == ["record:1"]
    assert g.foreign_cites_dropped == 1


def test_guard_empty_claims():
    g = C.guard_claims([], {"1"})
    assert g.kept == [] and g.dropped_uncited == 0 and g.dropped_foreign == 0


def test_guard_whitespace_record_ids_are_refused_without_repair():
    cl = [C.Claim("spaced", ["record: 1 "], 0.5)]
    g = C.guard_claims(cl, {"1"})
    assert g.kept == [] and g.dropped_foreign == 1
    valid = C.guard_claims([C.Claim("literal", ["record:1"], 0.5)], {"1"})
    assert valid.kept[0].cites == ["record:1"]


def test_guard_agent_attribution_survives():
    cl = [C.Claim("ok", ["record:1"], agent="skeptic")]
    g = C.guard_claims(cl, {"1"})
    assert g.kept[0].agent == "skeptic"
