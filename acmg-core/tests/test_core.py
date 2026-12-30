"""Offline unit tests — no network, no LLM. Exercises the deterministic safety core."""
import json

from balm import grounded, spine
from balm.arbiter import arbitrate
from balm.ingest_vcf import vcf_to_hgvs_g
from balm.clinical_constants import classify_points, insilico_call, signed_points
from balm.moderator import moderate
from balm.scribe import Scribe
from balm.types import (
    ArbiterDecision, Classification, CriterionCall, Direction, Evidence, SpineReport, Strength,
)


def ev(field, value):
    return Evidence(source="test", field=field, value=value, query="t", retrieved_at="t")


# --- points framework (Tavtigian 2020) ---
def test_classify_points_boundaries():
    assert classify_points(10) == Classification.PATHOGENIC
    assert classify_points(9) == Classification.LIKELY_PATHOGENIC
    assert classify_points(6) == Classification.LIKELY_PATHOGENIC
    assert classify_points(5) == Classification.VUS
    assert classify_points(0) == Classification.VUS
    assert classify_points(-1) == Classification.LIKELY_BENIGN
    assert classify_points(-6) == Classification.LIKELY_BENIGN
    assert classify_points(-7) == Classification.BENIGN


def test_signed_points():
    assert signed_points(Direction.PATHOGENIC, Strength.STRONG) == 4
    assert signed_points(Direction.BENIGN, Strength.STRONG) == -4
    assert signed_points(Direction.BENIGN, Strength.STANDALONE) == -8


# --- in-silico calibration (Pejaver 2022, REVEL) ---
def test_insilico_revel():
    assert insilico_call("revel", 0.95) == (Direction.PATHOGENIC, Strength.STRONG)
    assert insilico_call("revel", 0.70) == (Direction.PATHOGENIC, Strength.SUPPORTING)
    assert insilico_call("revel", 0.50) is None  # uninformative gap
    assert insilico_call("revel", 0.01) == (Direction.BENIGN, Strength.STRONG)
    assert insilico_call("revel", 0.002) == (Direction.BENIGN, Strength.VERY_STRONG)


# --- grounded engine ---
def test_grounded_common_variant_is_ba1():
    calls, _ = grounded.grounded_criteria([ev("gnomad_genome.af.af_popmax", 0.2)], [])
    assert any(c.code == "BA1" for c in calls)


def test_grounded_rare_missense_pm2_plus_pp3():
    evid = [ev("gnomad_genome.af.af", 1e-5), ev("dbnsfp.revel.score", 0.95)]
    calls, _ = grounded.grounded_criteria(evid, [])
    codes = {c.code.split("_")[0] for c in calls}
    assert "PM2" in codes and "PP3" in codes
    countable, rep = spine.screen(calls, evid)
    assert rep.ok and len(countable) == 2
    mv = moderate(countable)
    assert mv.total_points == 5 and mv.classification == Classification.VUS


def test_grounded_lof_in_constrained_gene_is_pvs1():
    evid = [ev("snpeff.ann.effect", "stop_gained")]
    gene = [ev("gnomad_constraint.pli", 0.99)]
    calls, flags = grounded.grounded_criteria(evid, gene)
    assert any(c.code == "PVS1" for c in calls)
    assert any("PVS1" in f for f in flags)  # simplified-rule caveat raised
    countable, rep = spine.screen(calls, evid + gene)
    assert rep.ok and len(countable) == 1
    assert moderate(countable).classification == Classification.LIKELY_PATHOGENIC


# --- the verification spine: fabrications and ungrounded claims cannot be counted ---
def test_spine_drops_orphan_citation():
    planted = CriterionCall(code="PM2_supporting", direction=Direction.PATHOGENIC,
                            strength=Strength.SUPPORTING, applies=True,
                            evidence_ids=["deadbeef-not-real"], proposed_by="planted")
    countable, rep = spine.screen([planted], [])
    assert countable == []
    assert not rep.ok and "deadbeef-not-real" in rep.orphan_citations


def test_spine_refuses_to_count_ungrounded_criterion():
    real = ev("dbnsfp.revel.score", 0.95)
    bogus = CriterionCall(code="PS3", direction=Direction.PATHOGENIC, strength=Strength.STRONG,
                          applies=True, evidence_ids=[real.id], proposed_by="advocate")
    countable, rep = spine.screen([bogus], [real])
    assert countable == []                      # PS3 is not groundable in the MVP
    assert rep.ok                               # not an error — just surfaced
    assert any("PS3" in n for n in rep.notes)


# --- moderator: BA1 override + point sum ---
def test_moderator_ba1_override():
    ba1 = CriterionCall(code="BA1", direction=Direction.BENIGN, strength=Strength.STANDALONE,
                        applies=True, proposed_by="g")
    assert moderate([ba1]).classification == Classification.BENIGN


def test_moderator_point_sum():
    pvs1 = CriterionCall(code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.VERY_STRONG,
                         applies=True, proposed_by="g")
    pm2 = CriterionCall(code="PM2_supporting", direction=Direction.PATHOGENIC, strength=Strength.SUPPORTING,
                        applies=True, proposed_by="g")
    mv = moderate([pvs1, pm2])
    assert mv.total_points == 9 and mv.classification == Classification.LIKELY_PATHOGENIC


# --- Hub tier: PP2 via missense constraint, and the AN power guard ---
def test_pp2_hub_only_and_misz_gated():
    evid = [ev("snpeff.ann.effect", "missense_variant")]
    gene = [ev("gnomad_constraint.mis_z", 8.78)]
    edge, _ = grounded.grounded_criteria(evid, gene, hub=False)
    assert not any(c.code == "PP2" for c in edge)          # Edge never emits PP2
    hub, _ = grounded.grounded_criteria(evid, gene, hub=True)
    assert any(c.code == "PP2" for c in hub)
    countable, rep = spine.screen(hub, evid + gene)
    assert rep.ok and any(c.code == "PP2" for c in countable)
    # below threshold -> no PP2
    low, _ = grounded.grounded_criteria(evid, [ev("gnomad_constraint.mis_z", 1.5)], hub=True)
    assert not any(c.code == "PP2" for c in low)


def test_an_power_guard_on_ba1():
    common = ev("gnomad_genome.af.af_popmax", 0.2)
    underpowered, _ = grounded.grounded_criteria([common, ev("gnomad_genome.an.an", 500)], [])
    assert not any(c.code == "BA1" for c in underpowered)    # AN<2000 -> suppressed
    powered, _ = grounded.grounded_criteria([common, ev("gnomad_genome.an.an", 50000)], [])
    assert any(c.code == "BA1" for c in powered)


# --- Full PVS1 (AutoPVS1): spine must RE-DERIVE strength from the cited atoms ---
def _autopvs1_atoms(criterion, strength, strength_raw, level):
    return [ev("autopvs1.criterion", criterion), ev("autopvs1.strength", strength),
            ev("autopvs1.strength_raw", strength_raw), ev("autopvs1.gene_level", level)]


def test_spine_pvs1_autopvs1_strength_must_match():
    atoms = _autopvs1_atoms("NF6", "Moderate", "VeryStrong", "L2")  # gene-level downgraded
    ids = [a.id for a in atoms]
    good = CriterionCall(code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.MODERATE,
                         applies=True, evidence_ids=ids, proposed_by="autopvs1-oracle")
    c, rep = spine.screen([good], atoms)
    assert rep.ok and any(x.code == "PVS1" for x in c)        # Moderate matches atoms
    bad = CriterionCall(code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.VERY_STRONG,
                        applies=True, evidence_ids=ids, proposed_by="autopvs1-oracle")
    c2, _ = spine.screen([bad], atoms)
    assert not any(x.code == "PVS1" for x in c2)              # inflated VeryStrong dropped


def test_spine_simplified_pvs1_requires_verystrong():
    cons = ev("snpeff.ann.effect", "stop_gained")
    pli = ev("gnomad_constraint.pli", 0.99)
    weak = CriterionCall(code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.STRONG,
                         applies=True, evidence_ids=[cons.id, pli.id], proposed_by="grounded-engine")
    c, _ = spine.screen([weak], [cons, pli])
    assert not any(x.code == "PVS1" for x in c)               # R1 hole closed: non-VeryStrong dropped
    vs = CriterionCall(code="PVS1", direction=Direction.PATHOGENIC, strength=Strength.VERY_STRONG,
                       applies=True, evidence_ids=[cons.id, pli.id], proposed_by="grounded-engine")
    c2, rep2 = spine.screen([vs], [cons, pli])
    assert rep2.ok and any(x.code == "PVS1" for x in c2)


# --- PM1 via regional missense constraint (Hub) ---
def test_pm1_regional_constraint():
    hp = ev("snpeff.ann.hgvs_p", "p.Arg200Trp")
    eff = ev("snpeff.ann.effect", "missense_variant")
    region = ev("gnomad_rmc_region", {"aa_lo": 100, "aa_hi": 300, "obs_exp": 0.4, "p_value": 1e-4})
    calls, _ = grounded.grounded_criteria([hp, eff], [region], hub=True)
    assert any(c.code == "PM1" for c in calls)
    countable, rep = spine.screen([c for c in calls if c.code == "PM1"], [hp, eff, region])
    assert rep.ok and any(c.code == "PM1" for c in countable)
    # unconstrained region (obs/exp high) -> no PM1
    loose = ev("gnomad_rmc_region", {"aa_lo": 100, "aa_hi": 300, "obs_exp": 0.9, "p_value": 0.5})
    c2, _ = grounded.grounded_criteria([hp, eff], [loose], hub=True)
    assert not any(c.code == "PM1" for c in c2)


# --- Gene-calibrated BS1 (Hub): calibrated resolves, default escalates ---
def test_bs1_calibrated_vs_default_flag():
    common = ev("gnomad_genome.af.af_popmax", 0.02)
    an = ev("gnomad_genome.an.an", 50000)
    _, flags_cal = grounded.grounded_criteria([common, an], [], gene="PAH")       # PAH is in the table
    assert any("BS1-CALIBRATED" in f for f in flags_cal)
    _, flags_def = grounded.grounded_criteria([common, an], [], gene="NOT_A_GENE")
    assert any("BS1-DEFAULT" in f for f in flags_def)


def test_arbiter_resolves_calibrated_bs1_escalates_default():
    bs1 = CriterionCall(code="BS1", direction=Direction.BENIGN, strength=Strength.STRONG,
                        applies=True, proposed_by="grounded-engine")
    mv = moderate([bs1])  # -4 -> Likely Benign
    sr = SpineReport(ok=True)
    evd = [ev("gnomad_genome.af.af_popmax", 0.02)]
    cal = arbitrate(mv, [bs1], ["BS1-CALIBRATED (PAH: maxAF 0.005, AR)"], [], sr, evd)
    assert cal.decision == ArbiterDecision.RESOLVE
    deflt = arbitrate(mv, [bs1], ["BS1-DEFAULT: non-gene-calibrated"], [], sr, evd)
    assert deflt.decision == ArbiterDecision.ESCALATE


# --- PS1 via ClinVar same-amino-acid-change (Hub) ---
def test_ps1_same_aa_change():
    eff = ev("snpeff.ann.effect", "missense_variant")
    hp = ev("snpeff.ann.hgvs_p", "p.Arg175His")
    sa = ev("clinvar.same_aa_pathogenic",
            {"variant": "17-7675088-C-T", "stars": 3, "significance": "Pathogenic", "aa_change": "R175H"})
    calls, _ = grounded.grounded_criteria([eff, hp], [sa], hub=True)
    assert any(c.code == "PS1" for c in calls)
    countable, rep = spine.screen([c for c in calls if c.code == "PS1"], [eff, hp, sa])
    assert rep.ok and any(c.code == "PS1" for c in countable)
    # a 1-star neighbor must NOT pass the spine
    weak = ev("clinvar.same_aa_pathogenic", {"variant": "x", "stars": 1, "significance": "Pathogenic"})
    bad = CriterionCall(code="PS1", direction=Direction.PATHOGENIC, strength=Strength.STRONG,
                        applies=True, evidence_ids=[hp.id, weak.id], proposed_by="g")
    c2, _ = spine.screen([bad], [hp, weak])
    assert not any(x.code == "PS1" for x in c2)


# --- VCF -> BALM id (the DNA-pipeline handoff seam) ---
def test_vcf_to_hgvs_g():
    assert vcf_to_hgvs_g("17", 43093464, "A", "G") == "chr17:g.43093464A>G"     # SNV, adds chr
    assert vcf_to_hgvs_g("chr13", 32340799, "AG", "A") == "chr13:g.32340800del"  # 1bp del
    assert vcf_to_hgvs_g("chr13", 32340799, "ATG", "A") == "chr13:g.32340800_32340801del"
    assert vcf_to_hgvs_g("chr1", 100, "A", "ATT") == "chr1:g.100_101insTT"        # insertion
    assert vcf_to_hgvs_g("chr1", 100, "AT", "GC") == "chr1:g.100_101delinsGC"     # delins
    assert vcf_to_hgvs_g("chr1", 100, "A", "A") is None                          # no change
    assert vcf_to_hgvs_g("chr1", 100, "A", "<DEL>") is None                      # SV deferred


# --- Ezra: hash-chained attestation ---
def test_scribe_chain_and_tamper(tmp_path):
    p = tmp_path / "log.jsonl"
    s = Scribe(p, "c1")
    s.log("evt_a", {"x": 1})
    s.log("evt_b", {"y": 2})
    assert Scribe.verify_chain(p) is True

    lines = p.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0])
    rec["payload"] = {"x": 999}          # tamper, keep stale hash
    lines[0] = json.dumps(rec)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert Scribe.verify_chain(p) is False
