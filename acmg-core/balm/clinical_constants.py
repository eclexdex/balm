"""ACMG / ClinGen clinical constants — VERIFIED.

Every value here is sourced and adversarially re-derived; see CLINICAL_CONSTANTS.md
for full provenance and the balm-acmg-constants workflow (2026-06-19). The
combining math here is deterministic and auditable: LLM cells argue *which*
criteria apply on *what* evidence, but the class is computed by classify_points().
"""
from __future__ import annotations

from typing import Optional

from .types import Classification, Direction, Strength

# Flipped True only after reconciling the verified workflow output into this file.
CONSTANTS_VERIFIED = True

# --- ClinGen Bayesian points per evidence strength (Tavtigian 2020, Table 2) ---
# Magnitudes; the sign is applied by direction in the Moderator (pathogenic +, benign -).
STRENGTH_POINTS: dict[Strength, int] = {
    Strength.VERY_STRONG: 8,
    Strength.STRONG: 4,
    Strength.MODERATE: 2,
    Strength.SUPPORTING: 1,
    Strength.STANDALONE: 8,  # BA1; applied benign (-8) AND an absolute override
}

# Class boundaries the Arbiter uses to gauge proximity to an edge (VUS danger zone).
POINT_BOUNDARIES = (-7, -1, 6, 10)


def signed_points(direction: Direction, strength: Strength) -> int:
    mag = STRENGTH_POINTS[strength]
    return mag if direction == Direction.PATHOGENIC else -mag


def classify_points(points: int) -> Classification:
    """Tavtigian 2020 Table 3: P>=10, LP 6..9, VUS 0..5, LB -1..-6, B<=-7."""
    if points >= 10:
        return Classification.PATHOGENIC
    if 6 <= points <= 9:
        return Classification.LIKELY_PATHOGENIC
    if -6 <= points <= -1:
        return Classification.LIKELY_BENIGN
    if points <= -7:
        return Classification.BENIGN
    return Classification.VUS  # 0..5


def points_to_nearest_boundary(points: int) -> int:
    """Smallest distance to any class boundary; small = fragile call (Arbiter input)."""
    return min(abs(points - b) for b in POINT_BOUNDARIES)


# --- PP3/BP4 in-silico calibration (Pejaver 2022, Table 2) ---
# Tier tables ordered strongest-first. PP3: applies if score >= threshold.
# BP4: applies if score <= threshold. Apply ONCE, with a single calibrated tool.
REVEL_PP3 = [(Strength.STRONG, 0.932), (Strength.MODERATE, 0.773), (Strength.SUPPORTING, 0.644)]
REVEL_BP4 = [(Strength.VERY_STRONG, 0.003), (Strength.STRONG, 0.016),
             (Strength.MODERATE, 0.183), (Strength.SUPPORTING, 0.290)]
CADD_PP3 = [(Strength.MODERATE, 28.1), (Strength.SUPPORTING, 25.3)]
CADD_BP4 = [(Strength.STRONG, 0.15), (Strength.MODERATE, 17.3), (Strength.SUPPORTING, 22.7)]


def insilico_call(tool: str, score: float) -> Optional[tuple[Direction, Strength]]:
    """Map a predictor score to (direction, strength) per ClinGen calibration, or None
    if the score is in the uninformative gap. AlphaMissense intentionally excluded."""
    pp3, bp4 = {"revel": (REVEL_PP3, REVEL_BP4), "cadd": (CADD_PP3, CADD_BP4)}.get(tool, (None, None))
    if pp3 is None:
        return None
    for strength, thr in pp3:                 # pathogenic: score >= thr (strongest first)
        if score >= thr:
            return (Direction.PATHOGENIC, strength)
    for strength, thr in bp4:                 # benign: score <= thr (strongest first)
        if score <= thr:
            return (Direction.BENIGN, strength)
    return None


# --- Allele-frequency criteria (ClinGen SVI) ---
BA1_AF = 0.05      # stand-alone benign (filtering-AF; MVP uses popmax point-AF as proxy)
BS1_AF = 0.01      # APPROXIMATE default — truly gene-specific; Arbiter flags it
PM2_AF = 1e-4      # absent/rare -> PM2_Supporting (upper-bound AF)
AN_MIN = 2000      # min observed alleles for a frequency to be powered (ClinGen BA1 v2 / Whiffin)

# --- Hub tier: PP2 via gnomAD gene missense constraint (ClinGen overview; Z>3.09 ~ p<1e-3) ---
PP2_MIS_Z_MIN = 3.09  # gnomAD missense Z above which a gene is missense-constrained

# --- Hub tier: PM1 via gnomAD REGIONAL missense constraint (Samocha 2017) ---
PM1_OBS_EXP_MAX = 0.6    # region obs/exp at/below which it is missense-depleted (constrained)
PM1_P_MAX = 0.001        # region significance (chi-sq p) required for the depletion

# --- Hub tier: full PVS1 via AutoPVS1 (Abou-Tayoun 2018). Strength names -> BALM strengths.
# Unmet/Unset deliberately omitted (criterion not applicable). ---
AUTOPVS1_STRENGTH_TO_BALM = {
    "VeryStrong": Strength.VERY_STRONG,
    "Strong": Strength.STRONG,
    "Moderate": Strength.MODERATE,
    "Supporting": Strength.SUPPORTING,
}
# Whitelist of AutoPVS1 PVS1-family criterion codes the spine will accept.
AUTOPVS1_PVS1_CODES = {
    "NF0", "NF1", "NF2", "NF3", "NF4", "NF5", "NF6",
    "SS1", "SS2", "SS3", "SS4", "SS5", "SS6", "SS7", "SS8", "SS9", "SS10",
    "IC0", "IC1", "IC2", "IC3", "IC4", "IC5", "PTEN", "CDH1",
    "DEL1", "DEL2", "DEL3", "DEL4", "DEL5", "DEL6", "DEL7", "DEL8", "DEL9", "DEL10", "DEL11",
    "DUP1", "DUP3", "DUP5",
}

# --- Simplified PVS1 grounding (MVP approximation, flagged) ---
PVS1_PLI_MIN = 0.9
PVS1_LOEUF_MAX = 0.35
NULL_CONSEQUENCES = {
    # SO / snpEff terms
    "stop_gained", "frameshift_variant", "splice_acceptor_variant",
    "splice_donor_variant", "start_lost", "transcript_ablation",
    # CADD-style synonyms
    "frame_shift", "canonical_splice", "stopgain",
}

CITATIONS = {
    "points": "Tavtigian 2020 Hum Mutat 41(10):1734 (10.1002/humu.24088)",
    "criteria": "Richards 2015 Genet Med 17(5):405 (10.1038/gim.2015.30)",
    "insilico": "Pejaver 2022 AJHG 109(12):2163 (10.1016/j.ajhg.2022.10.013)",
    "ba1": "Ghosh 2018 Hum Mutat 39(11):1525 (10.1002/humu.23642)",
    "pm2": "ClinGen SVI PM2 Recommendation v1.0 (2020-09-04)",
    "bs1": "Whiffin 2017 Genet Med 19(10):1151 (10.1038/gim.2017.26)",
}


def assert_verified() -> None:
    if not CONSTANTS_VERIFIED:
        raise RuntimeError(
            "BALM clinical constants are unverified; the classifier must not emit a "
            "classification. Reconcile clinical_constants.py with balm-acmg-constants first."
        )
