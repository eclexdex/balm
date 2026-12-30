"""RNA matrix parsing, top-N, log2FC, Welch t (closed-form checks) and BH-FDR."""
import math

import pytest

from balm.lanes.genomics.engine import rna

TSV = "gene\tc1\tc2\tt1\tt2\nG1\t10\t12\t2\t3\nG2\t5\t4\t40\t44\nG3\t8\t8\t8\t8\n"
CSV = "gene,c1,c2,t1,t2\nG1,10,12,2,3\nG2,5,4,40,44\n"


def test_parse_tsv():
    m = rna.parse_matrix(TSV)
    assert m.genes == ["G1", "G2", "G3"]
    assert m.samples == ["c1", "c2", "t1", "t2"]
    assert m.values["G1"] == [10.0, 12.0, 2.0, 3.0]
    assert m.units == "TPM"


def test_parse_csv_comma():
    m = rna.parse_matrix(CSV, units="counts")
    assert m.genes == ["G1", "G2"]
    assert m.units == "counts"
    assert m.sep == ","


def test_parse_headerless_gets_auto_names():
    m = rna.parse_matrix("G1\t1\t2\nG2\t3\t4\n")
    assert m.samples == ["s1", "s2"]
    assert m.values["G1"] == [1.0, 2.0]


def test_parse_gene_label_header():
    m = rna.parse_matrix("gene\ta\tb\nG1\t1\t2\n")
    assert m.samples == ["a", "b"]
    assert m.genes == ["G1"]


def test_duplicate_gene_kept_once_with_warning():
    m = rna.parse_matrix("gene\ts1\nG1\t1\nG1\t2\n")
    assert m.genes == ["G1"]
    assert m.values["G1"] == [1.0]
    assert any("duplicate" in w for w in m.warnings)


def test_non_numeric_becomes_zero_with_warning():
    m = rna.parse_matrix("g\ts1\nG1\tNA\nG2\tx\n")
    assert m.values["G1"] == [0.0]
    assert any("non-numeric" in w for w in m.warnings)


def test_ragged_row_padded_with_warning():
    m = rna.parse_matrix("g\ts1\ts2\nG1\t1\n")
    assert m.values["G1"] == [1.0, 0.0]
    assert any("padded" in w for w in m.warnings)


def test_empty_matrix_raises():
    with pytest.raises(ValueError):
        rna.parse_matrix("")


def test_top_n_ordering():
    m = rna.parse_matrix(TSV)
    top = m.top_n(2)
    assert [t["gene"] for t in top] == ["G2", "G3"]  # means 23.25, 8, 6.75
    assert top[0]["mean"] == 23.25


def test_log2fc_exact_hand_values():
    # pseudocount 1: log2((mean+1)/(mean+1))
    assert rna.log2fc([3], [1]) == pytest.approx(1.0)   # (3+1)/(1+1)=2
    assert rna.log2fc([7], [1]) == pytest.approx(2.0)   # 8/2=4
    assert rna.log2fc([1], [1]) == 0.0
    assert rna.log2fc([0], [0]) == 0.0                  # 1/1


def test_welch_t_hand_case_df2():
    # a=[1,3] b=[3,5]: means 2 vs 4, var 2 vs 2, sea=seb=1 -> t=-sqrt(2), df=2
    t, df = rna.welch_t([1, 3], [3, 5])
    assert t == pytest.approx(-math.sqrt(2))
    assert df == pytest.approx(2.0)


def test_welch_pvalue_closed_form_df2():
    # Student t with df=2: two-sided p = 1 - |t|/sqrt(t^2+2)
    p, t, df = rna.welch_pvalue([1, 3], [3, 5], log_scale=False)
    assert df == pytest.approx(2.0)
    expected = 1 - math.sqrt(2) / math.sqrt(2 + 2)
    assert p == pytest.approx(expected, rel=1e-6)  # 0.292893...


def test_welch_pvalue_identical_groups_is_one():
    p, _, _ = rna.welch_pvalue([2, 2, 2], [2, 2, 2], log_scale=False)
    assert p == pytest.approx(1.0)


def test_welch_pvalue_range_and_asymmetry():
    p1, t1, _ = rna.welch_pvalue([1, 2, 3, 20], [5, 5, 5, 5], log_scale=False)
    assert 0.0 < p1 < 1.0
    p2, t2, _ = rna.welch_pvalue([5, 5, 5, 5], [1, 2, 3, 20], log_scale=False)
    assert t2 == pytest.approx(-t1)
    assert p2 == pytest.approx(p1)


def test_betainc_arcsine_identity():
    # I_x(1/2,1/2) = (2/pi) arcsin(sqrt(x)); x=0.25 -> 1/3 exactly
    assert rna.betainc(0.5, 0.5, 0.25) == pytest.approx(1 / 3, rel=1e-6)
    assert rna.betainc(0.5, 0.5, 0.0) == 0.0
    assert rna.betainc(0.5, 0.5, 1.0) == 1.0


def test_t_sf_basics():
    assert rna.t_sf(0.0, 5) == pytest.approx(0.5)
    assert rna.t_sf(10.0, 5) < 0.001
    assert rna.t_sf(-3.0, 5) == rna.t_sf(3.0, 5)  # defined on |t| (two-sided use)


def test_bh_fdr_hand_example_4():
    # hand-computed: sorted 0.005,0.01,0.03,0.04 -> adj 0.02,0.02,0.04,0.04
    got = rna.bh_fdr([0.01, 0.04, 0.03, 0.005])
    assert got == pytest.approx([0.02, 0.04, 0.04, 0.02])


def test_bh_fdr_hand_example_flat():
    # [0.01,0.02,0.03] all -> 0.03 (4-rank rule meets cap-through-monotonicity)
    assert rna.bh_fdr([0.01, 0.02, 0.03]) == pytest.approx([0.03, 0.03, 0.03])


def test_bh_fdr_monotone_and_capped():
    p = [0.9, 0.01, 0.5, 0.2]
    adj = rna.bh_fdr(p)
    assert all(0 <= a <= 1 for a in adj)
    s = sorted(zip(p, adj))
    assert all(s[i][1] <= s[i + 1][1] + 1e-12 for i in range(len(s) - 1))
    assert max(adj) <= 1.0


def test_bh_fdr_empty():
    assert rna.bh_fdr([]) == []


def test_compare_groups_end_to_end():
    m = rna.parse_matrix(TSV)
    rows = rna.compare_groups(m, ["c1", "c2"], ["t1", "t2"])
    by_gene = {r.gene: r for r in rows}
    # G2 is down in group A (control): log2((4.5+1)/(42+1)) < 0
    assert by_gene["G2"].log2fc == pytest.approx(math.log2((4.5 + 1) / (42 + 1)), abs=1e-4)
    assert by_gene["G3"].pvalue == pytest.approx(1.0)
    assert by_gene["G1"].log2fc > 0  # control > treated for G1
    # sorted by p: G2 or G1 first, never G3
    assert rows[-1].gene == "G3"
    assert rows[0].padj <= rows[-1].padj


def test_compare_groups_unknown_sample():
    m = rna.parse_matrix(TSV)
    with pytest.raises(ValueError, match="not in matrix"):
        rna.compare_groups(m, ["c1", "nope"], ["t1", "t2"])


def test_compare_groups_overlap_rejected():
    m = rna.parse_matrix(TSV)
    with pytest.raises(ValueError, match="both groups"):
        rna.compare_groups(m, ["c1", "t1"], ["t1", "t2"])


def test_compare_groups_padj_ordering():
    import random

    random.seed(7)
    genes = [f"G{i}" for i in range(20)]
    lines = ["gene\tc1\tc2\tt1\tt2"]
    for g in genes:
        lines.append(f"{g}\t{random.uniform(1, 50):.2f}\t{random.uniform(1, 50):.2f}"
                     f"\t{random.uniform(1, 50):.2f}\t{random.uniform(1, 50):.2f}")
    m = rna.parse_matrix("\n".join(lines) + "\n")
    rows = rna.compare_groups(m, ["c1", "c2"], ["t1", "t2"])
    ps = sorted(r.pvalue for r in rows)
    assert [r.pvalue for r in rows] == ps
    for r in rows:
        assert r.padj >= r.pvalue - 1e-9
