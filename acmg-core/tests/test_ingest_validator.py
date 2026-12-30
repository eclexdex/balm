"""Tests for the deterministic ingest validator (S4-L5c).

Covers the S2-L5b follow-up: impossible variants are REFUSEd semantically and
explicitly BEFORE any evidence retrieval; a real ClinVar variant still passes
(with a REF check against the staged local GRCh38 chr1 FASTA when it covers the
locus); and a planted REF mismatch is refused. Hermetic: no network, no LLM,
only a read-only local FASTA (skipped, not failed, when absent).
"""
import pytest

from balm import attending
from balm.attending import classify
from balm.config import Config
from balm.ingest_validator import (DEFAULT_FASTA_CANDIDATES, GRCH38_CONTIG_LENGTHS,
                                   validate_variant)
from balm.types import ArbiterDecision

# Staged GRCh38 reference used by this lane (read-only; full-length chr1, no alts).
REF_FASTA = DEFAULT_FASTA_CANDIDATES[0]
needs_fasta = pytest.mark.skipif(
    not __import__("pathlib").Path(REF_FASTA).is_file(),
    reason="staged GRCh38 chr1 FASTA not present on this host")


class _RetrievalBoom:
    """Stands in for EvidenceRetriever: constructing it means retrieval started."""
    def __init__(self, *a, **k):
        raise AssertionError("evidence retrieval started after an ingest refusal")


def _offline_cfg(tmp_path, **kw):
    return Config(offline=True, cache_dir=tmp_path / "cache",
                  log_dir=tmp_path / "logs", **kw)


def _refuse_before_retrieval(variant_id, tmp_path, monkeypatch):
    """classify() must REFUSE via the validator without constructing the retriever."""
    monkeypatch.setattr(attending, "EvidenceRetriever", _RetrievalBoom)
    res = classify(variant_id, use_llm=False, cfg=_offline_cfg(tmp_path))
    assert res.arbiter is not None
    assert res.arbiter.decision == ArbiterDecision.REFUSE
    assert res.emitted is False
    assert any("Ingest validation REFUSE" in r for r in res.arbiter.reasons)
    return res


# --- the impossible chr25: refused semantically (contig), before retrieval ---
def test_chr25_refused_before_retrieval(tmp_path, monkeypatch):
    v = validate_variant("chr25:g.100A>G")
    assert not v.ok and "chr25" in v.reason and "not a human GRCh38 contig" in v.reason
    res = _refuse_before_retrieval("chr25:g.100A>G", tmp_path, monkeypatch)
    assert any("not a human GRCh38 contig" in r for r in res.arbiter.reasons)


# --- the out-of-bounds chr17 position: refused on bounds, before retrieval ---
def test_chr17_position_beyond_contig_refused_before_retrieval(tmp_path, monkeypatch):
    v = validate_variant("chr17:g.99999999999T>A")
    assert not v.ok and "beyond GRCh38 chr17" in v.reason
    res = _refuse_before_retrieval("chr17:g.99999999999T>A", tmp_path, monkeypatch)
    assert any("beyond GRCh38 chr17" in r for r in res.arbiter.reasons)


# --- the other two S2-L5b impossibles: NOT decidable offline (documented limit) ---
# NM_999999 and rs999999999999 are syntactically well-formed; their non-existence is
# only provable against a database. The validator passes them; the evidence-based
# refuse (S2-L5b canary) still ends them REFUSE/ESCALATE — never a RESOLVE.
@pytest.mark.parametrize("variant_id", ["NM_999999.4:c.1234A>T", "rs999999999999"])
def test_undecidable_impossibles_still_end_in_refuse(variant_id, tmp_path):
    v = validate_variant(variant_id)
    assert v.ok  # honest limit: syntax valid, existence not offline-decidable
    res = classify(variant_id, use_llm=False, cfg=_offline_cfg(tmp_path))
    assert res.arbiter.decision in (ArbiterDecision.REFUSE, ArbiterDecision.ESCALATE)
    assert res.emitted is False and res.evidence == []


# --- a real, public ClinVar variant must still pass (REF check against local FASTA) ---
@needs_fasta
def test_valid_clinvar_variant_passes_with_ref_check():
    # NRAS Q61R (rs11554290), GRCh38 chr1:g.114713908T>C — ClinVar Pathogenic
    # (RCVs verified against myvariant.info 2026-10-28); REF 'T' matches the
    # staged GRCh38_no_alts_chr1.fasta.
    v = validate_variant("chr1:g.114713908T>C")
    assert v.ok and v.ref_check == "checked" and v.found_ref == "T"
    assert v.fasta and "GRCh38_no_alts_chr1" in v.fasta  # FASTA used is recorded


# --- the planted REF mismatch at the same real locus: refused, before retrieval ---
@needs_fasta
def test_ref_mismatch_refused_before_retrieval(tmp_path, monkeypatch):
    bad = "chr1:g.114713908A>C"  # wrong claimed REF at a real GRCh38 locus
    v = validate_variant(bad)
    assert not v.ok and v.ref_check == "mismatch"
    assert v.expected_ref == "A" and v.found_ref == "T" and "REF mismatch" in v.reason
    res = _refuse_before_retrieval(bad, tmp_path, monkeypatch)
    assert any("REF mismatch" in r for r in res.arbiter.reasons)


# --- syntax gate: garbage never reaches retrieval ---
@pytest.mark.parametrize("bad", [
    "not-a-variant", "", "chr1:g.100A>", "chr1:g.xyz", "chr1:g.100a>g",
    "NM_004333.6:c.1799", "NM_004333.c.1799T>A", "chr1:c.100A>G", "1:g.100A~G",
])
def test_invalid_syntax_refused(bad, tmp_path, monkeypatch):
    assert not validate_variant(bad).ok
    _refuse_before_retrieval(bad, tmp_path, monkeypatch)


# --- accepted HGVS forms that need no (or skipped) REF check ---
def test_transcript_and_nc_forms_accepted():
    v = validate_variant("NM_004333.6:c.1799T>A")          # BRAF V600E c. form
    assert v.ok and v.kind == "c" and v.ref_check == "skipped"
    v = validate_variant("NM_004333.6:c.1799+1A>G")        # intronic flank
    assert v.ok and v.kind == "c"
    v = validate_variant("NC_000007.14:g.140753336A>T")    # BRAF V600E, RefSeq chr7
    assert v.ok and v.contig == "chr7"                     # position within chr7 bounds
    v = validate_variant("1:g.100A>G")                     # no chr prefix accepted
    assert v.ok and v.contig == "chr1"


def test_bounds_edges_and_zero():
    maxlen = GRCH38_CONTIG_LENGTHS["chr1"]
    assert validate_variant(f"chr1:g.{maxlen}A>G").ok          # last base: in bounds
    assert not validate_variant(f"chr1:g.{maxlen + 1}A>G").ok  # one past the end
    assert not validate_variant("chr1:g.0A>G").ok              # 0 is not 1-based
    assert not validate_variant("chr2:g.300_200delinsAC").ok   # end before start


# --- indel notation: REF checked only where it is pinned by the notation ---
@needs_fasta
def test_explicit_deletion_ref_checked_against_fasta():
    from balm.ingest_validator import _resolve_fasta
    ref = _resolve_fasta(Config())
    assert ref is not None
    lo = 50_000_100
    seq = ref.fetch("chr1", lo, lo + 2)          # real reference bases (N-free region)
    if "N" in seq:
        pytest.skip("staged FASTA has an N run at the probe position")
    good = validate_variant(f"chr1:g.{lo}_{lo + 2}del{seq}")
    assert good.ok and good.ref_check == "checked"
    flipped = ("G" if seq[0] != "G" else "C") + seq[1:]
    bad = validate_variant(f"chr1:g.{lo}_{lo + 2}del{flipped}")
    assert not bad.ok and bad.ref_check == "mismatch"
    # a plain del (no explicit sequence) cannot be REF-checked: skipped, never refused
    plain = validate_variant(f"chr1:g.{lo}_{lo + 2}del")
    assert plain.ok and plain.ref_check == "skipped"


# --- when no local reference is available, valid loci pass with a skipped REF check ---
def test_no_local_fasta_ref_check_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr("balm.ingest_validator.DEFAULT_FASTA_CANDIDATES", [])
    cfg = _offline_cfg(tmp_path, reference_fasta=str(tmp_path / "absent.fasta"))
    v = validate_variant("chr1:g.114713908T>C", cfg)
    assert v.ok and v.ref_check == "skipped"
    # bounds/contig/syntax gates still bite without any FASTA:
    assert not validate_variant("chr25:g.100A>G", cfg).ok
    assert not validate_variant("chr1:g.999999999999T>A", cfg).ok


# --- the validator verdict (incl. which FASTA) is recorded on the Ezra-style chain ---
@needs_fasta
def test_ingest_event_written_to_case_log(tmp_path, monkeypatch):
    monkeypatch.setattr(attending, "EvidenceRetriever", _RetrievalBoom)
    cfg = _offline_cfg(tmp_path)
    classify("chr25:g.100A>G", use_llm=False, cfg=cfg)
    logs = list((tmp_path / "logs").glob("*.jsonl"))
    assert len(logs) == 1
    import json
    events = [json.loads(line)["event"] for line in logs[0].read_text().splitlines()]
    assert "ingest_validation" in events
    assert events.index("ingest_validation") < events.index("case_result")


# --- no-op class (S4-L5c follow-up): REF==ALT describes no change -> REFUSE -----
@needs_fasta
def test_no_op_ref_equals_alt_refused_before_retrieval(tmp_path, monkeypatch):
    # Same real NRAS locus as the positive control, but T>T claims no change at
    # all: the REF check passes (found_ref == claimed REF) yet the variant is
    # vacuous. It must be refused with an explicit no_op_variant reason.
    v = validate_variant("chr1:g.114713908T>T")
    assert not v.ok and "no_op_variant" in v.reason
    res = _refuse_before_retrieval("chr1:g.114713908T>T", tmp_path, monkeypatch)
    assert any("no_op_variant" in r for r in res.arbiter.reasons)


def test_no_op_refused_even_without_local_reference(tmp_path, monkeypatch):
    # REF==ALT is decidable from the notation alone: no FASTA is needed to refuse.
    monkeypatch.setattr("balm.ingest_validator.DEFAULT_FASTA_CANDIDATES", [])
    cfg = _offline_cfg(tmp_path, reference_fasta=str(tmp_path / "absent.fasta"))
    v = validate_variant("chr1:g.100A>A", cfg)
    assert not v.ok and "no_op_variant" in v.reason


# --- positive control: legitimate SNVs (REF != ALT) still pass -------------------
@needs_fasta
def test_legit_snv_positive_control_still_passes():
    # T>C is the real ClinVar NRAS Q61R allele; T>G is a second ref!=alt SNV
    # at the same locus. Both must keep passing with the REF check performed.
    for alt in ("C", "G"):
        v = validate_variant(f"chr1:g.114713908T>{alt}")
        assert v.ok and v.ref_check == "checked" and v.found_ref == "T"
