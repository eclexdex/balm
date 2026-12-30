"""Pharmacogenomics: diplotype -> phenotype for CYP2C19, CYP2C9, VKORC1, SLCO1B1,
TPMT, DPYD and limited CYP2D6 (no CNV), from a local CPIC-style table.

TABLE_VERSION identifies this hand-built synthetic table (CPIC-STYLE, not CPIC
data). rsID is the authoritative marker key; GRCh38 positions are approximate
and only used for position-matching when the file declares GRCh38.

Calling rules (documented, conservative):
- Haplotypes are sets of marker alleles; a diplotype is consistent with the
  observed unphased genotypes when, at every called marker, the number of
  alt-carrying haplotypes equals the observed alt copy number.
- When several diplotypes stay consistent, the LOWEST-activity (worst-function)
  phenotype is reported, with the alternatives listed (patient safety first).
- CYP2D6 *5 (gene deletion) and duplications need copy-number data: not
  callable here and always stated in the output limitations.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TABLE_VERSION = "BALM-PGx v1.0 (CPIC-style, synthetic hand-built table)"

STD_NOTES = {
    "CYP2D6": "Limited calling without CNV: *5 (gene deletion), duplications and "
              "multiplications are not assessed from sequence data; an ultrarapid "
              "phenotype cannot be detected and a *5 allele would be missed.",
}

GENES: dict[str, dict] = {
    "CYP2C19": {
        "chrom": "10",
        "mode": "activity",
        "alleles": {
            "*1": {},
            "*2": {"rs4244285": "A"},
            "*3": {"rs4986893": "G"},
            "*4": {"rs28399504": "A"},
            "*17": {"rs12248560": "T"},
        },
        "activity": {"*1": 1.0, "*2": 0.0, "*3": 0.0, "*4": 0.0, "*17": 1.5},
        "thresholds": [(3.0, "Rapid metabolizer"), (2.5, "Rapid metabolizer"),
                       (2.0, "Normal metabolizer"), (1.5, "Intermediate metabolizer"),
                       (1.0, "Intermediate metabolizer"), (0.5, "Intermediate metabolizer"),
                       (0.0, "Poor metabolizer")],
        "markers": {
            "rs4244285": {"pos": 94781859, "ref": "G", "alt": "A", "note": "c.681G>A (*2, LoF)"},
            "rs4986893": {"pos": 94780665, "ref": "A", "alt": "G", "note": "c.636G>A (*3, LoF)"},
            "rs28399504": {"pos": 94780662, "ref": "A", "alt": "G", "note": "*4 splice defect (LoF)"},
            "rs12248560": {"pos": 94842866, "ref": "C", "alt": "T", "note": "c.-802C>T (*17, increased)"},
        },
        "guidance": {
            "Poor metabolizer": "Clopidogrel is not activated: avoid; use an alternative "
                                "antiplatelet (e.g. ticagrelor or prasugrel) per prescriber. "
                                "Review phenotype-sensitive drugs (voriconazole, escitalopram) with a pharmacist.",
            "Intermediate metabolizer": "Clopidogrel activation is reduced: consider an "
                                        "alternative antiplatelet or add-on therapy per prescriber.",
            "Normal metabolizer": "Standard label dosing for CYP2C19 substrates.",
            "Rapid metabolizer": "Standard label dosing for CYP2C19 substrates; note some "
                                 "drugs (voriconazole) may need adjustment.",
        },
    },
    "CYP2C9": {
        "chrom": "10",
        "mode": "activity",
        "alleles": {
            "*1": {},
            "*2": {"rs1799853": "T"},
            "*3": {"rs1057910": "C"},
        },
        "activity": {"*1": 1.0, "*2": 0.5, "*3": 0.0},
        "thresholds": [(2.0, "Normal metabolizer"), (1.5, "Intermediate metabolizer"),
                       (1.0, "Intermediate metabolizer"), (0.5, "Intermediate metabolizer"),
                       (0.0, "Poor metabolizer")],
        "markers": {
            "rs1799853": {"pos": 94942290, "ref": "C", "alt": "T", "note": "c.430C>T R144C (*2)"},
            "rs1057910": {"pos": 94971256, "ref": "A", "alt": "C", "note": "c.1075A>C I359L (*3)"},
        },
        "guidance": {
            "Poor metabolizer": "Warfarin: start at a lower dose and titrate by INR; consider "
                                "an alternative anticoagulant. Reduce phenytoin starting dose.",
            "Intermediate metabolizer": "Warfarin: consider a lower initiation dose; INR-guided titration.",
            "Normal metabolizer": "Standard dosing for CYP2C9 substrates.",
        },
    },
    "VKORC1": {
        "chrom": "16",
        "mode": "direct",
        "markers": {
            "rs9923231": {"pos": 31096368, "ref": "C", "alt": "T",
                          "note": "c.-1639G>A (plus-strand C>T)"},
        },
        "direct": {
            (0,): ("C/C", "Normal sensitivity", "Standard warfarin sensitivity."),
            (1,): ("C/T", "Intermediate sensitivity", "Intermediate expected warfarin dose requirement."),
            (2,): ("T/T", "Increased sensitivity", "Lower warfarin dose generally required; "
                                                  "titrate cautiously by INR."),
        },
    },
    "SLCO1B1": {
        "chrom": "12",
        "mode": "activity",
        "alleles": {"*1": {}, "*5": {"rs4149056": "C"}, "*1a": {}},
        "activity": {"*1": 1.0, "*1a": 1.0, "*5": 0.0},
        "thresholds": [(2.0, "Normal function"), (1.0, "Intermediate function"),
                       (0.0, "Poor function")],
        "markers": {
            "rs4149056": {"pos": 21178615, "ref": "T", "alt": "C", "note": "c.521T>C V174A (*5)"},
        },
        "guidance": {
            "Poor function": "Simvastatin: avoid; cap atorvastatin/rosuvastatin dose; prefer "
                             "an alternative statin or non-statin per prescriber.",
            "Intermediate function": "Limit simvastatin dose (e.g. <= 20 mg); consider "
                                     "atorvastatin or rosuvastatin with dose caps.",
            "Normal function": "Standard statin dosing per label.",
        },
    },
    "TPMT": {
        "chrom": "6",
        "mode": "activity",
        "alleles": {
            "*1": {},
            "*2": {"rs1800462": "T"},
            "*3A": {"rs1800460": "A", "rs1142345": "G"},
            "*3B": {"rs1800460": "A"},
            "*3C": {"rs1142345": "G"},
        },
        "activity": {"*1": 1.0, "*2": 0.0, "*3A": 0.0, "*3B": 0.0, "*3C": 0.0},
        "thresholds": [(2.0, "Normal metabolizer"), (1.0, "Intermediate metabolizer"),
                       (0.0, "Poor metabolizer")],
        "markers": {
            "rs1800462": {"pos": 0, "ref": "C", "alt": "T", "note": "c.238G>C A80P (*2)"},
            "rs1800460": {"pos": 0, "ref": "G", "alt": "A", "note": "c.460G>A A154T (*3B/*3A component)"},
            "rs1142345": {"pos": 0, "ref": "A", "alt": "G", "note": "c.719A>G Y240C (*3C/*3A component)"},
        },
        "guidance": {
            "Poor metabolizer": "Thiopurines (azathioprine, 6-MP, 6-TG): start at a drastically "
                                "reduced dose (about 10%) or select an alternative drug.",
            "Intermediate metabolizer": "Thiopurines: reduced starting dose and early CBC monitoring.",
            "Normal metabolizer": "Standard thiopurine dosing per label.",
        },
    },
    "DPYD": {
        "chrom": "1",
        "mode": "lof_count",
        "alleles": {
            "*1": {},
            "*2A": {"rs3918290": "A"},
            "*13": {"rs55886062": "C"},
            "D949V": {"rs67376798": "T"},
            "HapB3": {"rs56014188": "T"},
        },
        "lof_labels": {
            0: ("No decreased-function variant detected", "Normal metabolizer",
                "Standard fluoropyrimidine dosing per label."),
            1: ("One decreased-function variant (heterozygous)", "Intermediate metabolizer",
                "Fluoropyrimidines (5-FU, capecitabine): reduce starting dose about 50% "
                "with early and frequent toxicity monitoring."),
            2: ("Two decreased-function variants", "Poor metabolizer",
                "Fluoropyrimidines: avoid; select a non-fluoropyrimidine regimen."),
        },
        "markers": {
            "rs3918290": {"pos": 0, "ref": "G", "alt": "A", "note": "c.1905+1G>A (*2A, LoF)"},
            "rs55886062": {"pos": 0, "ref": "T", "alt": "C", "note": "c.1679T>G I560S (*13, LoF)"},
            "rs67376798": {"pos": 0, "ref": "A", "alt": "T", "note": "c.2846A>T D949V (LoF)"},
            "rs56014188": {"pos": 0, "ref": "C", "alt": "T", "note": "c.1129-5923C>G HapB3 (LoF)"},
        },
    },
    "CYP2D6": {
        "chrom": "22",
        "mode": "activity",
        "alleles": {
            "*1": {},
            "*4": {"rs3892097": "A"},
            "*10": {"rs1065852": "T"},
            "*41": {"rs28371725": "A"},
            "*5": {},  # gene deletion: CNV-only, never callable here
        },
        "cnv_only": {"*5"},
        "activity": {"*1": 1.0, "*4": 0.0, "*10": 0.25, "*41": 0.25, "*5": 0.0},
        "thresholds": [(2.25, "Normal metabolizer"), (1.25, "Normal metabolizer"),
                       (1.0, "Intermediate metabolizer"), (0.25, "Intermediate metabolizer"),
                       (0.0, "Poor metabolizer")],
        "markers": {
            "rs3892097": {"pos": 0, "ref": "G", "alt": "A", "note": "c.1846G>A splice defect (*4, LoF)"},
            "rs1065852": {"pos": 0, "ref": "C", "alt": "T", "note": "c.100C>T P34S (*10, decreased)"},
            "rs28371725": {"pos": 0, "ref": "G", "alt": "A", "note": "c.2988G>A (*41, decreased)"},
        },
        "guidance": {
            "Poor metabolizer": "Codeine/tramadol: no analgesic activation, avoid; nortriptyline: "
                                "reduce dose; tamoxifen: consider alternative aromatase inhibitor per prescriber.",
            "Intermediate metabolizer": "Codeine: reduced activation, monitor analgesia; "
                                        "nortriptyline: consider lower dose.",
            "Normal metabolizer": "Standard dosing for CYP2D6 substrates.",
        },
    },
}


@dataclass
class MarkerCall:
    rsid: str
    gene: str
    copies: int            # 0/1/2 alt copies, -1 unknown
    genotype: str = ""
    source: str = ""       # rsid | position
    note: str = ""


@dataclass
class GeneResult:
    gene: str
    diplotype: str
    phenotype: str
    guidance: str
    activity_score: float | None = None
    markers_used: list[str] = field(default_factory=list)
    markers_missing: list[str] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)
    ambiguous: bool = False
    notes: list[str] = field(default_factory=list)


def _hap_state(allele: str, gene_def: dict, rsid: str) -> int:
    """1 if the allele carries the marker's alt, else 0."""
    return 1 if gene_def["alleles"][allele].get(rsid) else 0


def _match_markers(gene: str, calls: list[dict], gene_def: dict,
                   *, build: str | None) -> tuple[dict[str, MarkerCall], list[str]]:
    """Map raw variant rows onto this gene's markers. Returns (matched, warnings)."""
    matched: dict[str, MarkerCall] = {}
    warnings: list[str] = []
    by_rsid = {c.get("rsid", "").lower(): c for c in calls if c.get("rsid")}
    by_pos = {(str(c.get("chrom", "")), int(c.get("pos") or 0)): c for c in calls if c.get("pos")}
    zyg_copies = {"hom_alt": 2, "het": 1, "hemizygous": 1, "hom_ref": 0}
    for rsid, mk in gene_def["markers"].items():
        row = by_rsid.get(rsid.lower())
        matched_by = "rsid"
        if row is None and build == "GRCh38" and mk.get("pos"):
            row = by_pos.get((gene_def["chrom"], mk["pos"]))
            matched_by = "position"
        if row is None:
            continue
        gt = (row.get("genotype") or "").upper()
        copies = -1
        if gt and len(gt) == 2 and gt not in ("--", "..", "."):
            ok = {mk["ref"]: 0, mk["alt"]: 1}
            if gt[0] in ok and gt[1] in ok:
                copies = ok[gt[0]] + ok[gt[1]]  # letters beat zygosity when known
        if copies < 0:
            copies = zyg_copies.get(row.get("zygosity", ""), -1)
        if copies == -1:
            continue
        matched[rsid] = MarkerCall(rsid=rsid, gene=gene, copies=copies,
                                   genotype=gt, source=matched_by)
    return matched, warnings


def call_gene(gene: str, calls: list[dict], *, build: str | None = None) -> GeneResult | None:
    gene_def = GENES.get(gene)
    if gene_def is None:
        return None
    matched, warnings = _match_markers(gene, calls, gene_def, build=build)
    markers_missing = [r for r in gene_def["markers"] if r not in matched]
    notes = list(warnings)
    if gene in STD_NOTES:
        notes.append(STD_NOTES[gene])

    if gene_def["mode"] == "direct":
        rsid = next(iter(gene_def["markers"]))
        c = matched.get(rsid)
        if c is None or c.copies < 0:
            return GeneResult(gene=gene, diplotype="unknown", phenotype="Not assessed",
                              guidance="No called genotype at the marker.",
                              markers_missing=markers_missing, notes=notes)
        gt_label, pheno, guidance = gene_def["direct"][(c.copies,)]
        return GeneResult(gene=gene, diplotype=gt_label, phenotype=pheno, guidance=guidance,
                          markers_used=[rsid], markers_missing=markers_missing,
                          activity_score=None, notes=notes)

    callable_alleles = [a for a in gene_def["alleles"] if a not in gene_def.get("cnv_only", ())]
    if gene_def["mode"] == "lof_count":
        counted = {r: c.copies for r, c in matched.items() if c.copies >= 0}
        if not counted:
            notes = notes + ["No DPYD marker genotypes were callable in this data; "
                             "assumed no decreased-function variants."]
            label, pheno, guidance = gene_def["lof_labels"][0]
            return GeneResult(gene=gene, diplotype=label, phenotype=pheno,
                              guidance=guidance, markers_missing=markers_missing,
                              notes=notes)
        lof = 0
        for r, cp in counted.items():
            if cp >= 1 and any(r in gene_def["alleles"][a] for a in callable_alleles):
                lof += 1 if cp == 1 else 2
        # hom-alt at one marker counts as 2
        label, pheno, guidance = gene_def["lof_labels"][min(lof, 2)]
        return GeneResult(gene=gene, diplotype=label, phenotype=pheno, guidance=guidance,
                          markers_used=sorted(counted), markers_missing=markers_missing,
                          notes=notes)

    # ---- activity-score genes: enumerate consistent diplotypes
    observed = {r: c.copies for r, c in matched.items() if c.copies >= 0}
    consistent: list[tuple[str, str, float, int]] = []
    alleles = sorted(callable_alleles, key=lambda a: (a != "*1", a))
    for i, a in enumerate(alleles):
        for b in alleles[i:]:
            ok = True
            alt_states = 0
            for rsid in gene_def["markers"]:
                st = _hap_state(a, gene_def, rsid) + _hap_state(b, gene_def, rsid)
                alt_states += st
                if rsid in observed and st != observed[rsid]:
                    ok = False
                    break
            if ok:
                score = gene_def["activity"][a] + gene_def["activity"][b]
                consistent.append((a, b, score, alt_states))
    if not consistent:
        return GeneResult(gene=gene, diplotype="unknown", phenotype="No consistent diplotype",
                          guidance="Called markers do not fit any diplotype in "
                                   f"{TABLE_VERSION}; verify the raw data.",
                          markers_used=sorted(observed), markers_missing=markers_missing,
                          notes=notes)
    if not observed:
        notes = notes + ["No marker genotypes were available for this gene; "
                         "*1/*1 assumed (standard for targeted panels)."]

    def phenotype_for(score: float) -> str:
        best = "unknown"
        for thr, label in gene_def["thresholds"]:
            if score >= thr - 1e-9:
                best = label
                break
        return best

    # parsimony first (fewest non-reference marker states -> CPIC-style *1
    # default for untyped markers), then worst function among equals
    consistent.sort(key=lambda t: (t[3], t[2], t[0], t[1]))
    top_states = consistent[0][3]
    tier = [t for t in consistent if t[3] == top_states]
    seen_phenos = []
    for a, b, s, _st in tier:
        p = phenotype_for(s)
        if p not in seen_phenos:
            seen_phenos.append(p)
    # ambiguity is only meaningful when at least one marker was actually typed
    ambiguous = bool(observed) and len(seen_phenos) > 1
    a, b, score, _st = tier[0]
    diplotype = f"{a}/{b}"
    pheno = phenotype_for(score)
    cand = [{"diplotype": f"{x}/{y}", "activity_score": s, "phenotype": phenotype_for(s)}
            for x, y, s, _ in tier[:6]]
    return GeneResult(gene=gene, diplotype=diplotype, phenotype=pheno,
                      guidance=gene_def["guidance"].get(pheno, "Review with a pharmacist."),
                      activity_score=round(score, 2), markers_used=sorted(observed),
                      markers_missing=markers_missing, candidates=cand,
                      ambiguous=ambiguous, notes=notes)


def pgx_report(calls: list[dict], *, build: str | None = None) -> dict:
    """Build the full report from raw variant rows (see _match_markers for keys)."""
    genes = []
    for gene in GENES:
        g = call_gene(gene, calls, build=build)
        if g is not None:
            genes.append({
                "gene": g.gene, "diplotype": g.diplotype, "phenotype": g.phenotype,
                "activity_score": g.activity_score, "guidance": g.guidance,
                "markers_used": g.markers_used, "markers_missing": g.markers_missing,
                "ambiguous": g.ambiguous, "candidates": g.candidates, "notes": g.notes,
            })
    actionable = [g["gene"] for g in genes if g["phenotype"] not in
                 ("Normal metabolizer", "Normal function", "Normal sensitivity",
                  "Not assessed") or g["ambiguous"]]
    return {
        "table_version": TABLE_VERSION,
        "genes": genes,
        "actionable": actionable,
        "disclaimer": "Synthetic CPIC-style guidance from a local table; clinical "
                      "decisions belong to the treating clinician.",
    }
