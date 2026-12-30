"""Sequence tools vs hand-checked strings."""
import pytest

from balm.lanes.genomics.engine import seqtools


def test_revcomp_basic():
    assert seqtools.revcomp("ATGC") == "GCAT"
    assert seqtools.revcomp("A") == "T"
    assert seqtools.revcomp("") == ""


def test_revcomp_palindrome():
    assert seqtools.revcomp("GAATTC") == "GAATTC"


def test_revcomp_iupac_and_case():
    assert seqtools.revcomp("acgtn") == "NACGT"  # clean_seq upper-cases
    assert seqtools.revcomp("ARYK") == "MRYT"


def test_translate_hand_checked():
    assert seqtools.translate("ATGGCTTAA") == "MA*"
    assert seqtools.translate("ATGGCT") == "MA"
    assert seqtools.translate("ATGGCTXAA") == "MAX"  # unknown codon XAA -> X


def test_translate_frames():
    s = "GCCATGGCCAAATAAGGG"
    # frame 1: GCC ATG GCC AAA TAA GGG -> A M A K * G
    assert seqtools.translate(s, frame=1) == "AMAK*G"
    assert seqtools.translate(s, frame=2).startswith("P")  # CCA TGG ...
    assert seqtools.translate(s, frame=3).startswith("H")  # CAT GGC ...


def test_translate_reverse_strand():
    s = "TTTACATCAT"  # revcomp = ATGATGTAAA -> M M *
    assert seqtools.translate(s, frame=-1) == "MM*"


def test_translate_stop_at_stop():
    assert seqtools.translate("ATGTAAATA", stop_at_stop=True) == "M"


def test_translate_bad_frame_raises():
    with pytest.raises(ValueError):
        seqtools.translate("ATG", frame=4)


def test_six_frames_keys_and_length():
    s = "ATGGCCAAATAAGGGCC"
    frames = seqtools.six_frames(s)
    assert set(frames) == {"1", "2", "3", "-1", "-2", "-3"}
    assert len(frames["1"]) == len(s) // 3


def test_orf_finder_forward():
    s = "GGATGAAATAAGGG" + "ATGGGGTGAx"  # ORF1: ATG AAA TAA (3 aa), ORF2: ATG GGG TGA
    orfs = seqtools.find_orfs(s, min_aa=2)
    prots = {o.aa for o in orfs}
    assert "MK" in prots and "MG" in prots


def test_orf_finder_reverse_strand():
    # revcomp is ATGGGGTGA -> frame-1 minus-strand ORF "MG" ending in a stop
    s = "TCACCCCAT"
    orfs = seqtools.find_orfs(s, min_aa=2)
    assert any(o.strand == "-" and o.aa == "MG" and o.has_stop for o in orfs)


def test_orf_min_len_filter():
    s = "ATGTAA"
    assert seqtools.find_orfs(s, min_aa=5) == []
    assert len(seqtools.find_orfs(s, min_aa=1)) == 1


def test_orf_coords_and_length():
    s = "CCATGAAATAAGCC"
    o = seqtools.find_orfs(s, min_aa=1)[0]
    assert o.strand == "+"
    assert o.start0 == 2  # 0-based ATG start
    assert o.length_aa == 2
    assert o.has_stop is True


def test_gc_content_hand_checked():
    assert seqtools.gc_content("GGCC") == 1.0
    assert seqtools.gc_content("AATT") == 0.0
    assert seqtools.gc_content("GGCCATATNN") == 0.5  # N excluded
    assert seqtools.gc_content("NNNN") == 0.0
    assert seqtools.gc_content("  G C\nG\tC ") == 1.0


def test_codon_usage_fractions():
    r = seqtools.codon_usage("ATGGCTTAA")
    assert r["total"] == 3
    assert r["counts"]["ATG"] == 1
    assert r["fractions"]["M"] == {"ATG": 1.0}
    assert r["fractions"]["A"] == {"GCT": 1.0}
    assert r["gc3"] == pytest.approx(1 / 3, abs=1e-5)  # 3rd letters G,T,A


def test_codon_usage_empty():
    r = seqtools.codon_usage("")
    assert r["total"] == 0 and r["counts"] == {}
