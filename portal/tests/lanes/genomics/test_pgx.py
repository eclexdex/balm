"""PGx: diplotype -> phenotype for hand-built genotypes with expected phenotypes."""
from balm.lanes.genomics.engine import pgx


def as_calls(**kwargs):
    # kwargs: rsid -> (copies, genotype); copies -1 = no call
    zmap = {0: "hom_ref", 1: "het", 2: "hom_alt", -1: "no_call"}
    out = []
    for rsid, (copies, gt) in kwargs.items():
        out.append({"rsid": rsid, "gene": None, "chrom": "", "pos": 0,
                    "zygosity": zmap[copies],
                    "genotype": gt})
    return out


def g(gene, calls):
    r = pgx.call_gene(gene, calls)
    assert r is not None
    return r


# ------------------------------------------------------------------ CYP2C19
def test_cyp2c19_one_lof_het_is_im():
    r = g("CYP2C19", as_calls(rs4244285=(1, "GA")))
    assert r.diplotype == "*1/*2"
    assert r.phenotype == "Intermediate metabolizer"
    assert r.activity_score == 1.0
    assert not r.ambiguous


def test_cyp2c19_two_lof_is_pm():
    r = g("CYP2C19", as_calls(rs4244285=(2, "AA"), rs4986893=(0, "AA")))
    assert r.diplotype == "*2/*2"
    assert r.phenotype == "Poor metabolizer"
    assert r.activity_score == 0.0
    assert "clopidogrel" in r.guidance.lower()


def test_cyp2c19_17_17_is_rapid():
    r = g("CYP2C19", as_calls(rs12248560=(2, "TT")))
    assert r.diplotype == "*17/*17"
    assert r.phenotype == "Rapid metabolizer"
    assert r.activity_score == 3.0


def test_cyp2c19_1_17_is_rapid():
    r = g("CYP2C19", as_calls(rs12248560=(1, "CT")))
    assert r.diplotype == "*1/*17"
    assert r.phenotype == "Rapid metabolizer"
    assert r.activity_score == 2.5


def test_cyp2c19_2_3_compound_het_is_pm():
    r = g("CYP2C19", as_calls(rs4244285=(1, "GA"), rs4986893=(1, "AG")))
    assert r.diplotype == "*2/*3"
    assert r.phenotype == "Poor metabolizer"
    assert not r.ambiguous  # unique explanation


def test_cyp2c19_no_markers_assumes_ref():
    r = g("CYP2C19", [])
    assert r.diplotype == "*1/*1"
    assert r.phenotype == "Normal metabolizer"
    assert not r.ambiguous
    assert any("*1/*1 assumed" in n for n in r.notes)


# ------------------------------------------------------------------ CYP2C9
def test_cyp2c9_star2_het_is_im():
    r = g("CYP2C9", as_calls(rs1799853=(1, "CT")))
    assert r.diplotype == "*1/*2"
    assert r.phenotype == "Intermediate metabolizer"
    assert r.activity_score == 1.5


def test_cyp2c9_star3_star3_is_pm():
    r = g("CYP2C9", as_calls(rs1057910=(2, "CC")))
    assert r.diplotype == "*3/*3"
    assert r.phenotype == "Poor metabolizer"
    assert "warfarin" in r.guidance.lower()


def test_cyp2c9_2_3_compound():
    r = g("CYP2C9", as_calls(rs1799853=(1, "CT"), rs1057910=(1, "AC")))
    assert r.diplotype == "*2/*3"
    assert r.phenotype == "Intermediate metabolizer"
    assert r.activity_score == 0.5


# ------------------------------------------------------------------ VKORC1
def test_vkorc1_three_genotypes():
    assert g("VKORC1", as_calls(rs9923231=(0, "CC"))).phenotype == "Normal sensitivity"
    im = g("VKORC1", as_calls(rs9923231=(1, "CT")))
    assert im.diplotype == "C/T" and im.phenotype == "Intermediate sensitivity"
    low = g("VKORC1", as_calls(rs9923231=(2, "TT")))
    assert low.diplotype == "T/T" and low.phenotype == "Increased sensitivity"


def test_vkorc1_no_call_not_assessed():
    r = g("VKORC1", as_calls(rs9923231=(-1, "")))
    assert r.phenotype == "Not assessed"


# ------------------------------------------------------------------ SLCO1B1
def test_slco1b1_star5_het_intermediate():
    r = g("SLCO1B1", as_calls(rs4149056=(1, "TC")))
    assert r.diplotype == "*1/*5"
    assert r.phenotype == "Intermediate function"
    assert "simvastatin" in r.guidance.lower()


def test_slco1b1_star5_hom_poor():
    r = g("SLCO1B1", as_calls(rs4149056=(2, "CC")))
    assert r.diplotype == "*5/*5"
    assert r.phenotype == "Poor function"


# ------------------------------------------------------------------ TPMT
def test_tpmt_star2_het_im():
    r = g("TPMT", as_calls(rs1800462=(1, "CT")))
    assert r.diplotype == "*1/*2"
    assert r.phenotype == "Intermediate metabolizer"


def test_tpmt_3a_is_im_when_only_one_lof_hap_possible():
    # rs1800460 hom_alt + rs1142345 hom_alt = *3A/*3A -> PM
    r = g("TPMT", as_calls(rs1800460=(2, "AA"), rs1142345=(2, "GG")))
    assert r.diplotype == "*3A/*3A"
    assert r.phenotype == "Poor metabolizer"
    assert not r.ambiguous


def test_tpmt_phase_ambiguity_conservative_pm():
    # rs1800460 het + rs1142345 het: *1/*3A (IM) vs *3B/*3C (PM) both consistent
    r = g("TPMT", as_calls(rs1800460=(1, "GA"), rs1142345=(1, "AG")))
    assert r.ambiguous
    assert r.phenotype == "Poor metabolizer"  # conservative worst function
    diplos = {c["diplotype"] for c in r.candidates}
    assert "*1/*3A" in diplos and "*3B/*3C" in diplos
    assert "thiopurine" in r.guidance.lower() or "azathioprine" in r.guidance.lower()


# ------------------------------------------------------------------ DPYD
def test_dpyd_single_het_is_im():
    r = g("DPYD", as_calls(rs3918290=(1, "GA")))
    assert r.phenotype == "Intermediate metabolizer"
    assert "50%" in r.guidance


def test_dpyd_two_lof_is_pm():
    r = g("DPYD", as_calls(rs3918290=(1, "GA"), rs55886062=(1, "TC")))
    assert r.phenotype == "Poor metabolizer"
    assert "avoid" in r.guidance.lower()


def test_dpyd_none_is_normal():
    r = g("DPYD", [])
    assert r.phenotype == "Normal metabolizer"


# ------------------------------------------------------------------ CYP2D6
def test_cyp2d6_star4_star4_pm():
    r = g("CYP2D6", as_calls(rs3892097=(2, "AA")))
    assert r.diplotype == "*4/*4"
    assert r.phenotype == "Poor metabolizer"
    assert r.activity_score == 0.0


def test_cyp2d6_1_10_is_normal():
    r = g("CYP2D6", as_calls(rs1065852=(1, "CT")))
    assert r.diplotype == "*1/*10"
    assert r.phenotype == "Normal metabolizer"
    assert r.activity_score == 1.25


def test_cyp2d6_cnv_limitation_always_stated():
    r = g("CYP2D6", as_calls(rs3892097=(0, "GG")))
    assert any("CNV" in n or "*5" in n for n in r.notes)
    r2 = g("CYP2D6", [])
    assert any("CNV" in n or "*5" in n for n in r2.notes)


def test_cyp2d6_star5_never_called_without_cnv():
    r = g("CYP2D6", as_calls(rs3892097=(1, "GA"), rs1065852=(1, "CT")))
    assert "*5" not in r.diplotype


# ------------------------------------------------------------------ report
def test_report_structure_and_actionable():
    rep = pgx.pgx_report(as_calls(rs4244285=(1, "GA"), rs4149056=(1, "TC")))
    assert rep["table_version"].startswith("BALM-PGx")
    genes = {g["gene"]: g for g in rep["genes"]}
    assert genes["CYP2C19"]["phenotype"] == "Intermediate metabolizer"
    assert genes["SLCO1B1"]["phenotype"] == "Intermediate function"
    assert "CYP2C19" in rep["actionable"]
    assert "SLCO1B1" in rep["actionable"]
    assert "CYP2C9" not in rep["actionable"]  # nothing typed -> NM assumed
    assert rep["disclaimer"]


def test_report_genotype_letters_drive_copies():
    # genotype letters alone resolve the marker when zygosity is unknown
    rep = pgx.pgx_report([{"rsid": "rs4244285", "gene": None, "chrom": "10",
                           "pos": 94781859, "zygosity": "unknown",
                           "genotype": "AA"}])
    cyp = next(g for g in rep["genes"] if g["gene"] == "CYP2C19")
    assert cyp["diplotype"] == "*2/*2"


def test_inconsistent_marker_data_reports_unknown():
    # hom_alt at two distinct LoF markers needs 4 alt copies on 2 haplotypes:
    # impossible -> no consistent diplotype, never a guess
    rep = pgx.pgx_report([{"rsid": "rs4244285", "zygosity": "hom_alt", "genotype": "AA",
                           "gene": None, "chrom": "10", "pos": 0},
                          {"rsid": "rs4986893", "zygosity": "hom_alt", "genotype": "GG",
                           "gene": None, "chrom": "10", "pos": 0}])
    cyp = next(g for g in rep["genes"] if g["gene"] == "CYP2C19")
    assert cyp["phenotype"] == "No consistent diplotype"
    assert cyp["diplotype"] == "unknown"
