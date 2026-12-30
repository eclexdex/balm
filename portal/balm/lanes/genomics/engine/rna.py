"""RNA expression matrices: parse, per-gene table, top-N, two-group comparison.

Comparison: per gene, log2 fold change of group means with a pseudocount of 1
(count domain), Welch's t-test on log2(x+1) values, and Benjamini-Hochberg FDR.
All pure stdlib maths; the Welch p-value uses the regularized incomplete beta
function (continued fraction), validated in tests against closed forms.
"""
from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from itertools import chain

from .reader import IngestLimit, WorkBudget, iter_lines

PSEUDOCOUNT = 1.0
MAX_MATRIX_BYTES = 64 * 1024 * 1024
MAX_MATRIX_ROWS = 250_000
MAX_MATRIX_CELLS = 2_000_000
MAX_MATRIX_SAMPLES = 4096


@dataclass
class RnaMatrix:
    genes: list[str]
    samples: list[str]
    values: dict[str, list[float]]          # gene -> row aligned with samples
    units: str = "TPM"                      # TPM | counts
    sep: str = "\t"
    warnings: list[str] = field(default_factory=list)

    def column(self, sample: str) -> list[float]:
        i = self.samples.index(sample)
        return [self.values[g][i] for g in self.genes]

    def mean(self, gene: str) -> float:
        v = self.values[gene]
        return sum(v) / len(v) if v else 0.0

    def top_n(self, n: int = 20) -> list[dict]:
        rows = sorted(({"gene": g, "mean": self.mean(g), "min": min(self.values[g]),
                        "max": max(self.values[g])} for g in self.genes),
                      key=lambda r: -r["mean"])
        return rows[: max(0, n)]


def parse_matrix(text: str, *, units: str = "TPM", budget=None) -> RnaMatrix:
    """Parse a genes x samples CSV/TSV. First column = gene id."""
    units = units if units.upper() in ("TPM", "COUNTS") else "TPM"
    header = None
    genes: list[str] = []
    values: dict[str, list[float]] = {}
    warnings: list[str] = []
    # csv.Sniffer is unreliable on small matrices; decide from the first line
    budget = budget or WorkBudget(max_bytes=MAX_MATRIX_BYTES,
                                  max_records=MAX_MATRIX_ROWS)
    source = text.encode("utf-8") if isinstance(text, str) else text
    lines = iter_lines(source, budget=budget, encoding_errors="strict")
    first = next(lines, "")
    sep = "\t" if first.count("\t") >= first.count(",") else ","
    rdr = csv.reader(chain((first,), lines), delimiter=sep)
    cells_seen = 0
    for row in rdr:
        budget.record()
        cells_seen += len(row)
        if cells_seen > MAX_MATRIX_CELLS or len(row) > MAX_MATRIX_SAMPLES + 1:
            raise IngestLimit("genomics_cell_budget")
        if not row or all(not c.strip() for c in row):
            continue
        if header is None:
            if len(row) < 2 or not _is_number(row[1]):
                cells = [c.strip() for c in row]
                if not cells[0] or cells[0].lower() in ("gene", "genes", "id", "symbol", "name", ""):
                    header = cells[1:]
                else:  # no header at all
                    header = [f"s{i}" for i in range(1, len(row))]
                    genes.append(cells[0])
                    values.setdefault(cells[0], _numrow(row[1:], warnings, cells[0]))
                continue
            # first row IS data (no header)
            header = [f"s{i}" for i in range(1, len(row))]
            genes.append(row[0].strip())
            values.setdefault(row[0].strip(), _numrow(row[1:], warnings, row[0]))
            continue
        gene = row[0].strip()
        if not gene:
            continue
        vals = _numrow(row[1:], warnings, gene)
        if len(vals) != len(header):
            warnings.append(f"{gene}: {len(vals)} values for {len(header)} samples; padded/truncated")
            vals = (vals + [0.0] * len(header))[: len(header)]
        if gene in values:
            warnings.append(f"duplicate gene row {gene}; first kept")
            continue
        genes.append(gene)
        values[gene] = vals
    if header is None:
        raise ValueError("empty expression matrix")
    return RnaMatrix(genes=genes, samples=header, values=values, units=units,
                     sep=sep, warnings=warnings)


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _numrow(cells: list[str], warnings: list, gene: str) -> list[float]:
    out = []
    for c in cells:
        c = c.strip()
        if c in ("", "NA", "na", "NaN", "."):
            out.append(0.0)
        else:
            try:
                out.append(float(c))
            except ValueError:
                warnings.append(f"{gene}: non-numeric {c!r} read as 0")
                out.append(0.0)
    return out


# ------------------------------------------------------------------ statistics
def log2fc(a: list[float], b: list[float]) -> float:
    """log2((mean(a)+1)/(mean(b)+1)) in the RAW domain (pseudocount 1)."""
    ma = sum(a) / len(a) if a else 0.0
    mb = sum(b) / len(b) if b else 0.0
    return math.log2((ma + PSEUDOCOUNT) / (mb + PSEUDOCOUNT))


def _mean_var(xs: list[float]) -> tuple[float, float]:
    n = len(xs)
    m = sum(xs) / n
    if n < 2:
        return m, 0.0
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return m, var


def welch_t(a: list[float], b: list[float]) -> tuple[float, float] | None:
    """Return (t, df) for Welch's t; None when either variance is zero with n==1."""
    na, nb = len(a), len(b)
    if na < 1 or nb < 1:
        return None
    ma, va = _mean_var(a)
    mb, vb = _mean_var(b)
    sea = va / na
    seb = vb / nb
    denom = sea + seb
    if denom <= 0:
        return (0.0, float(na + nb - 2))
    t = (ma - mb) / math.sqrt(denom)
    df = denom * denom / (sea * sea / max(na - 1, 1) + seb * seb / max(nb - 1, 1)) \
        if na > 1 and nb > 1 else float(na + nb - 2)
    return t, max(df, 1.0)


def _betacf(a: float, b: float, x: float) -> float:
    MAXIT, EPS, FPMIN = 200, 3e-16, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbeta + b * math.log1p(-x) + a * math.log(x)) * _betacf(b, a, 1.0 - x) / b


def t_sf(t: float, df: float) -> float:
    """Upper-tail P(T >= t) for Student t via the incomplete beta."""
    if df <= 0:
        return float("nan")
    t = abs(float(t))
    x = df / (df + t * t)
    return 0.5 * betainc(df / 2.0, 0.5, x)


def welch_pvalue(a: list[float], b: list[float], *, log_scale: bool = True) -> tuple[float, float, float] | None:
    """(p two-sided, t, df) — Welch's t on log2(x+1) by default."""
    if log_scale:
        a = [math.log2(x + PSEUDOCOUNT) for x in a]
        b = [math.log2(x + PSEUDOCOUNT) for x in b]
    r = welch_t(a, b)
    if r is None:
        return None
    t, df = r
    return t_sf(t, df) * 2.0, t, df


def bh_fdr(pvals: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (monotone enforced, capped at 1)."""
    m = len(pvals)
    if m == 0:
        return []
    idx = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = idx[rank - 1]
        running = min(running, pvals[i] * m / rank)
        adj[i] = min(1.0, running)
    return adj


@dataclass
class ComparisonRow:
    gene: str
    mean_a: float
    mean_b: float
    log2fc: float
    t: float
    df: float
    pvalue: float
    padj: float


def compare_groups(mat: RnaMatrix, group_a: list[str], group_b: list[str],
                   *, fdr: bool = True) -> list[ComparisonRow]:
    for s in group_a + group_b:
        if s not in mat.samples:
            raise ValueError(f"sample {s!r} not in matrix samples {mat.samples}")
    if set(group_a) & set(group_b):
        raise ValueError("a sample appears in both groups")
    rows: list[ComparisonRow] = []
    for g in mat.genes:
        v = mat.values[g]
        a = [v[mat.samples.index(s)] for s in group_a]
        b = [v[mat.samples.index(s)] for s in group_b]
        p = welch_pvalue(a, b)
        if p is None:
            continue
        pv, t, df = p
        rows.append(ComparisonRow(gene=g,
                                  mean_a=sum(a) / len(a), mean_b=sum(b) / len(b),
                                  log2fc=round(log2fc(a, b), 6), t=round(t, 6),
                                  df=round(df, 4), pvalue=round(pv, 8), padj=0.0))
    if fdr and rows:
        adjusted = bh_fdr([r.pvalue for r in rows])
        for r, adj in zip(rows, adjusted):
            r.padj = round(adj, 8)
    rows.sort(key=lambda r: r.pvalue)
    return rows
