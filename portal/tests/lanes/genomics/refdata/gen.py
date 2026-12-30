"""One-shot generator for tests/lanes/genomics/refdata fixtures (synthetic data).

Run: .venv/bin/python tests/lanes/genomics/refdata/gen.py
Writes: clinvar.tsv, mane.tsv, hgnc.tsv, seqs.tsv in this directory.
The KRAS transcript is synthetic but self-consistent: codon 12 is GGT, so
NM_033360.4:c.35G>A predicts p.G12D under the RX7 checker.
"""
import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))

_UTR5 = "GCCACCACCGCCACCACCGC"          # 20 nt
_CODES = ["ATG"] + ["GCT"] * 10 + ["GGT"] + ["GAA"] * 49 + ["TAA"]  # 62 codons
_UTR3 = "TTTTGCAATGCAATGCAATGCAATGCAAT"  # 30 nt
KRAS_MRNA = _UTR5 + "".join(_CODES) + _UTR3
CDS_START = len(_UTR5)                  # 20
CDS_LEN = 3 * len(_CODES)               # 186
CDS_END = CDS_START + CDS_LEN           # 206
assert KRAS_MRNA[CDS_START + 33:CDS_START + 36] == "GGT", "codon 12 must be GGT"

# SYNG1: tiny synthetic transcript, codon 4 = CGA (R4) -> c.11G>A gives CAA Q4
_S1_CODES = ["ATG", "GCT", "GCT", "CGA", "TAA"]
SYNG1_MRNA = "ACGTACGTAC" + "".join(_S1_CODES) + "TTTTTTTTTT"
SYNG1_START = 10


def write(name, header, rows):
    with open(os.path.join(HERE, name), "w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


write("clinvar.tsv",
      ["chrom", "pos", "ref", "alt", "rsid", "gene", "significance", "hgvs_c",
       "hgvs_p", "review"],
      [
          ("12", 25245347, "C", "T", "rs121913529", "KRAS", "Pathogenic",
           "NM_033360.4:c.35G>A", "NP_203524.1:p.Gly12Asp", "reviewed by expert panel"),
          ("12", 25245348, "G", "A", "", "KRAS", "Uncertain significance", "", "", "single submitter"),
          ("12", 25245350, "C", "T", "rsSYN0009", "KRAS", "Likely pathogenic", "", "", "criteria provided"),
          ("7", 700000, "A", "G", "rsSYN0001", "SYNG1", "Benign", "", "", "no assertion"),
      ])
write("mane.tsv", ["gene", "acc", "kind", "ensembl"],
      [
          ("KRAS", "NM_033360.4", "mane_select", "ENST00000311936.9"),
          ("SYNG1", "NM_999999.1", "mane_select", ""),
          ("SYNG2", "NM_888888.1", "mane_plus", ""),
          ("BRAF", "NM_004333.6", "mane_select", "ENST00000646891.2"),
      ])
write("hgnc.tsv", ["symbol", "hgnc_id", "name", "aliases"],
      [
          ("KRAS", "HGNC:6407", "KRAS proto-oncogene, GTPase", "KRAS2,RASK2"),
          ("SYNG1", "HGNC:99999", "synthetic gene one", "SYNGONE"),
          ("SYNG2", "HGNC:99998", "synthetic gene two", ""),
          ("BRAF", "HGNC:1097", "B-Raf proto-oncogene, serine/threonine kinase", "BRAF1"),
          ("CYP2C19", "HGNC:2621", "cytochrome P450 2C19", ""),
          ("CYP2C9", "HGNC:2623", "cytochrome P450 2C9", ""),
          ("CYP2D6", "HGNC:2625", "cytochrome P450 2D6", ""),
          ("TPMT", "HGNC:12014", "thiopurine S-methyltransferase", ""),
          ("DPYD", "HGNC:3012", "dihydropyrimidine dehydrogenase", ""),
          ("SLCO1B1", "HGNC:11559", "solute carrier organic anion transporter 1B1", ""),
          ("VKORC1", "HGNC:23663", "vitamin K epoxide reductase complex 1", ""),
      ])
write("seqs.tsv", ["acc", "gene", "kind", "mrna", "cds_start", "cds_end", "protein"],
      [
          ("NM_033360.4", "KRAS", "mane_select", KRAS_MRNA, CDS_START, CDS_END, "."),
          ("NM_999999.1", "SYNG1", "mane_select", SYNG1_MRNA, SYNG1_START, "", "."),
      ])
print("fixtures written to", HERE)
print("KRAS mrna len", len(KRAS_MRNA), "codon12", KRAS_MRNA[CDS_START + 33:CDS_START + 36])
