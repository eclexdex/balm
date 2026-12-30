"""Measured by BALM, not the AI (ERRATA E19, the measuring layer).

The vision model sees that a lesion is there. It does not reliably see how the
lesion took up contrast: asked for the pattern it ends "cannot tell" or the
reads disagree, and asked "brighter than before?" of two different image types
it agreed with itself on the wrong answer. So the part that is arithmetic is
done here, in code, and handed to the reader as numbers:

  pair      a series taken after contrast with one taken before it, only when
            plane, picture size and image type are known to match (seqfacts)
  align     the same slice positions when the files give them, otherwise the
            slice offset and one in-plane shift found by phase correlation,
            both bounded; a pair that does not line up is rejected
  scale     both series put on one brightness scale against a tissue that does
            not take up contrast (fat where fat is bright, else muscle), with
            muscle before contrast = 1.00
  subtract  after minus before, picture by picture
  measure   inside a box the reader drew: the centre, the edge all the way
            round, and reference muscle, before and after; then one of
            "none", "thin rim only", "solid or centre" by stated thresholds,
            or nothing at all when any step is unsound

Nothing here is tuned to a diagnosis. The thresholds follow from how the
sequences work and are stated beside each number. numpy and the standard
library only (no registration or imaging toolkit is installed in production).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from . import seqfacts

METHOD = "measure-1"

# ------------------------------------------------------------------ alignment
MAX_SLICE_OFFSET = 2          # without positions from the file, slices may be this far out of step
MAX_COUNT_DIFFERENCE = 2      # and the two series may differ by this many pictures
SHIFT_SHARE = 0.05            # the in-plane shift may be at most this share of the picture's short side
ALIGN_PICTURES = 8            # pictures of the middle of the series the alignment is found on
# Most tissue does not change with contrast, so two pictures of the same place
# and the same kind are nearly the same picture. Measured on one real study: a
# like-for-like in-phase pair 0.94, the same pair one slice out of step 0.90,
# in-phase against opposed-phase 0.76.
MIN_CORRELATION = 0.90
MIN_LOWEST_CORRELATION = 0.80
MIN_OFFSET_MARGIN = 0.02      # the best slice offset must beat the next best by this much
# At the marked area itself the surroundings must line up as well as the series
# does as a whole, and no neighbouring slice may fit them better.
MIN_LOCAL_LIKENESS = 0.90
LOCAL_SHIFT = 4               # pixels the area may sit away from where the whole-series shift puts it
SAME_SHIFT_SHARE = 0.7        # this share of the pictures must agree on the shift within one pixel
POSITION_TOLERANCE = 0.25     # of the slice spacing: how far apart "the same slice position" may be

# ------------------------------------------------------------------ the rule
# In units of muscle's brightness before contrast, beyond muscle's own gain.
# Tissue that takes up gadolinium gains about half its T1 brightness or more;
# fluid gains nothing early; the usual reading threshold for "enhances" is a
# gain of about 15%. So: at most 0.10 is no uptake, at least 0.20 is uptake,
# and what falls between is not called.
NO_UPTAKE_MAX = 0.10
UPTAKE_MIN = 0.20
# Contrast seeps from a lesion's wall into fluid within minutes (it is how a
# joint is outlined by an injection into a vein), so a centre that gained
# signal means solid tissue only on pictures taken early.
EARLY_MINUTES = 5.0
SECTORS = 8                   # the edge is judged in this many directions
SECTORS_NEEDED = 5            # a rim is uptake in at least this many of them
MIN_BOX_SIDE = 8              # pixels: a region narrower than this is not measured
MIN_CENTRE_PIXELS = 25
MAX_BOX_SHARE = 0.25          # of the picture's area: a larger box is not a lesion
MAX_BOX_SIDE_SHARE = 0.6
MAX_NOISE = 0.15              # spread of the subtraction in reference muscle, in muscle units
MIN_REFERENCE_PIXELS = 150
# Per picture, the ratio between the two series may differ from the series' own by at most this.
MAX_SCALE_SPREAD = 0.25
SATURATED_SHARE = 0.05        # share of edge pixels at the top of the picture's range
EDGE_FROM, EDGE_TO = 0.6, 1.3  # where the edge is looked for, as a share of the box's own ellipse
STABLE_IOU = 0.5              # two boxes mark the same region when they overlap this much
# The subtraction as pictures: 0 (no gain) is black, this many muscle units white.
SUBTRACTION_WHITE = 1.2


@dataclass
class Series:
    """What the measuring needs of one series. `load(n)` gives picture `n`
    (1-based) as a 2-D array of the stored values on their own scale."""
    number: int
    name: str
    total: int
    load: Callable[[int], np.ndarray]
    geometry: dict | None = None      # orient.series_orientation()["geometry"] when the file gives one
    kind: str = ""                    # seqfacts kind: "in-phase", "water", "fat-suppressed", "plain", ...
    _cache: dict = field(default_factory=dict, repr=False)

    def picture(self, n: int) -> np.ndarray:
        if n not in self._cache:
            if len(self._cache) >= 24:
                self._cache.pop(next(iter(self._cache)))
            self._cache[n] = np.asarray(self.load(n), dtype=np.float64)
        return self._cache[n]


def middle_numbers(total: int, count: int = ALIGN_PICTURES) -> list[int]:
    """Up to `count` picture numbers spread over the middle half of a series."""
    lo, hi = total // 4, max(total // 4 + 1, (3 * total) // 4)
    return sorted({int(round(x)) + 1 for x in np.linspace(lo, hi - 1, min(count, hi - lo))})


# ------------------------------------------------------------------ shift and likeness
def phase_shift(a: np.ndarray, b: np.ndarray, bound: int) -> tuple[int, int]:
    """The whole-pixel shift (rows, columns) that lays picture `b` on picture
    `a`, by phase correlation, searched within +-`bound` pixels."""
    rows, cols = a.shape
    window = np.outer(np.hanning(rows), np.hanning(cols))
    fa = np.fft.rfft2((a - a.mean()) * window)
    fb = np.fft.rfft2((b - b.mean()) * window)
    cross = fa * np.conj(fb)
    cross /= np.maximum(np.abs(cross), 1e-9)
    peak = np.fft.fftshift(np.fft.irfft2(cross, s=a.shape))
    cy, cx = rows // 2, cols // 2
    bound = max(1, min(bound, cy - 1, cx - 1))
    near = peak[cy - bound:cy + bound + 1, cx - bound:cx + bound + 1]
    iy, ix = np.unravel_index(int(np.argmax(near)), near.shape)
    return int(iy) - bound, int(ix) - bound


def shifted(img: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """`img` moved by (dy, dx) whole pixels; what moves in from outside is NaN."""
    out = np.full(img.shape, np.nan, dtype=np.float64)
    rows, cols = img.shape
    out[max(0, dy):min(rows, rows + dy), max(0, dx):min(cols, cols + dx)] = \
        img[max(0, -dy):min(rows, rows - dy), max(0, -dx):min(cols, cols - dx)]
    return out


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """Correlation of two pictures over the pixels both have (-1 to 1)."""
    ok = np.isfinite(a) & np.isfinite(b)
    if int(ok.sum()) < 100:
        return 0.0
    x, y = a[ok] - a[ok].mean(), b[ok] - b[ok].mean()
    denom = math.sqrt(float((x * x).sum()) * float((y * y).sum()))
    return float((x * y).sum() / denom) if denom > 0 else 0.0


def _from_file(pre: Series, post: Series) -> dict | None:
    """How the slices of two series pair up by the positions their files give:
    {offset, shift, why}; None when either file gives no positions."""
    g, h = pre.geometry, post.geometry
    if not g or not h:
        return None
    try:
        normal, row, col = (np.asarray(g[k], dtype=np.float64) for k in ("normal", "row", "col"))
        spacing = [float(x) for x in g["spacing"]]
        other_normal = np.asarray(h["normal"], dtype=np.float64)
        other_spacing = [float(x) for x in h["spacing"]]
        first, other_first = np.asarray(g["first"], dtype=np.float64), np.asarray(h["first"], dtype=np.float64)
        step, other_step = float(g["step"]), float(h["step"])
    except (KeyError, TypeError, ValueError):
        return None
    if min(spacing + other_spacing) <= 0 or abs(step) < 1e-6 or abs(other_step) < 1e-6:
        return None
    out = {"offset": 0, "shift": (0, 0), "why": ""}
    if float(np.dot(normal, other_normal)) < 0.999:
        out["why"] = "the files say the two series were not taken in the same direction"
    elif max(abs(a - b) / a for a, b in zip(spacing, other_spacing)) > 0.01:
        out["why"] = "the files say the two series have different pixel sizes"
    elif abs(abs(step) - abs(other_step)) > POSITION_TOLERANCE * abs(step) or step * other_step < 0:
        out["why"] = "the files say the two series have different slice spacing"
    if out["why"]:
        return out
    apart = other_first - first
    along = float(np.dot(apart, normal)) / step            # in slices of the pre-contrast series
    offset = int(round(-along))
    if abs(-along - offset) > POSITION_TOLERANCE:
        out["why"] = "the files put the slices of the two series at different positions"
        return out
    out["offset"] = offset
    out["shift"] = (int(round(float(np.dot(apart, col)) / spacing[0])),
                    int(round(float(np.dot(apart, row)) / spacing[1])))
    return out


def align(pre: Series, post: Series) -> dict:
    """Line a post-contrast series up with a pre-contrast one ->
    {status "ok" | "rejected", why, by "file" | "pictures", offset, shift [dy, dx],
     correlation, lowest, pictures, tried}.

    `offset`: picture n of the pre-contrast series is the same slice as picture
    n + offset of the post-contrast one. `shift`: the whole-pixel move that lays
    a post-contrast picture on its pre-contrast partner. With slice positions
    in both files the offset comes from them; otherwise the offsets within
    +-MAX_SLICE_OFFSET are tried and the best must stand clear of the next. The
    shift is one shift for the whole series (the median over the pictures
    looked at), bounded to SHIFT_SHARE of the short side."""
    out = {"status": "rejected", "why": "", "by": "pictures", "offset": 0, "shift": [0, 0],
           "correlation": 0.0, "lowest": 0.0, "pictures": 0, "tried": {}}
    try:
        a0, b0 = pre.picture(max(1, pre.total // 2)), post.picture(max(1, post.total // 2))
    except Exception:  # noqa: BLE001 — pictures that cannot be opened cannot be aligned
        out["why"] = "the pictures of one of the two series could not be opened"
        return out
    if a0.ndim != 2 or b0.ndim != 2 or a0.shape != b0.shape:
        out["why"] = "the pictures of the two series are not the same size"
        return out
    if min(a0.shape) < seqfacts.MIN_SIDE:
        out["why"] = "the pictures are too small to measure"
        return out
    placed = _from_file(pre, post)
    if placed is not None and placed["why"]:
        out.update(by="file", why=placed["why"])
        return out
    if placed is None and abs(pre.total - post.total) > MAX_COUNT_DIFFERENCE:
        out["why"] = ("the two series have different numbers of slices and the files do not record slice "
                      "positions")
        return out
    bound = max(2, int(round(SHIFT_SHARE * min(a0.shape))))
    offsets = [placed["offset"]] if placed is not None else list(range(-MAX_SLICE_OFFSET, MAX_SLICE_OFFSET + 1))
    numbers = middle_numbers(pre.total)
    results = {}
    for offset in offsets:
        pairs = [(n, n + offset) for n in numbers if 1 <= n + offset <= post.total]
        if len(pairs) < min(3, len(numbers)):
            continue
        shifts = [phase_shift(pre.picture(i), post.picture(j), bound) for i, j in pairs]
        dy, dx = int(np.median([s[0] for s in shifts])), int(np.median([s[1] for s in shifts]))
        same = sum(1 for s in shifts if abs(s[0] - dy) <= 1 and abs(s[1] - dx) <= 1) / len(shifts)
        scores = [likeness(pre.picture(i), shifted(post.picture(j), dy, dx)) for i, j in pairs]
        results[offset] = {"shift": [dy, dx], "same": same, "correlation": float(np.mean(scores)),
                           "lowest": float(np.min(scores)), "pictures": len(pairs)}
    out["tried"] = {str(k): round(v["correlation"], 3) for k, v in results.items()}
    if not results:
        out["why"] = "the two series share too few slices to line up"
        return out
    ranked = sorted(results, key=lambda k: -results[k]["correlation"])
    best = results[ranked[0]]
    out.update(by="file" if placed is not None else "pictures", offset=int(ranked[0]), shift=best["shift"],
               correlation=round(best["correlation"], 3), lowest=round(best["lowest"], 3),
               pictures=best["pictures"])
    if placed is not None and (abs(best["shift"][0] - placed["shift"][0]) > bound
                               or abs(best["shift"][1] - placed["shift"][1]) > bound):
        out["why"] = "the pictures do not sit where the files say they should"
    elif max(abs(best["shift"][0]), abs(best["shift"][1])) >= bound and placed is None:
        out["why"] = "the two series are shifted against each other by more than BALM corrects for"
    elif best["same"] < SAME_SHIFT_SHARE:
        out["why"] = "the pictures moved differently from slice to slice between the two series"
    elif len(ranked) > 1 and best["correlation"] - results[ranked[1]]["correlation"] < MIN_OFFSET_MARGIN:
        out["why"] = ("the slices of the two series do not line up one to one (two slice offsets fit about "
                      "equally well)")
    elif best["correlation"] < MIN_CORRELATION or best["lowest"] < MIN_LOWEST_CORRELATION:
        out["why"] = ("after lining them up the two series are not alike enough to be the same kind of picture "
                      f"of the same place (likeness {best['correlation']:.2f}, needed {MIN_CORRELATION:.2f})")
    else:
        out["status"] = "ok"
    return out


def siblings(a: Series, b: Series) -> bool:
    """True when two series are images of ONE acquisition: the same number of
    pictures of the same size, lying on each other with no shift at all on
    every picture looked at."""
    if a.total != b.total or a.total < 1:
        return False
    try:
        numbers = middle_numbers(a.total, 5)
        first = a.picture(numbers[0]), b.picture(numbers[0])
        if first[0].shape != first[1].shape or min(first[0].shape) < seqfacts.MIN_SIDE:
            return False
        for n in numbers:
            x, y = a.picture(n), b.picture(n)
            if phase_shift(x, y, 3) != (0, 0) or likeness(x, y) < 0.5:
                return False
    except Exception:  # noqa: BLE001
        return False
    return True


# ------------------------------------------------------------------ one scale for both series
class Pair:
    """A post-contrast series lined up with its pre-contrast partner and put on
    one brightness scale. Build with `pair_up`; `sound` says whether it may be
    measured, `why` why not."""

    def __init__(self, pre: Series, post: Series, alignment: dict):
        self.pre, self.post, self.alignment = pre, post, alignment
        self.sound = alignment.get("status") == "ok"
        self.why = alignment.get("why") or ""
        self.reference = ""
        self.levels_pre: dict = {}
        self.levels_post: dict = {}
        self.scale = 1.0              # post-contrast values times this are on the pre-contrast scale
        self.scale_spread = 0.0
        self._scaled: dict = {}
        self._muscle_gain: float | None = None
        # When the post-contrast series was taken: minutes after the injection
        # when the file says so, and its place among the series taken after contrast.
        self.minutes: float | None = None
        self.order: int = 0
        if self.sound:
            self._find_scale()

    # which picture goes with which
    def partner(self, pre_number: int) -> int | None:
        n = pre_number + int(self.alignment["offset"])
        return n if 1 <= pre_number <= self.pre.total and 1 <= n <= self.post.total else None

    def pre_number(self, post_number: int) -> int | None:
        n = post_number - int(self.alignment["offset"])
        return n if self.partner(n) == post_number else None

    def numbers(self) -> list[int]:
        """Pre-contrast picture numbers that have a post-contrast partner."""
        return [n for n in range(1, self.pre.total + 1) if self.partner(n) is not None]

    def _both(self, pre_number: int, shift=None) -> tuple[np.ndarray, np.ndarray]:
        """One slice before and after, each above its own background; the
        post-contrast picture moved onto the pre-contrast one, not yet scaled."""
        dy, dx = shift if shift is not None else self.alignment["shift"]
        return (self.pre.picture(pre_number) - self.levels_pre["floor"],
                shifted(self.post.picture(self.partner(pre_number)), dy, dx) - self.levels_post["floor"])

    def _masks(self, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Even tissue of one pre-contrast picture at muscle's brightness, and
        the tissue the two series are scaled by (fat where fat is bright, else
        the same muscle): (muscle, reference)."""
        lv = self.levels_pre
        k = max(5, a.shape[1] // 58) | 1
        mean = seqfacts.box_mean(a, k)
        spread = np.sqrt(np.maximum(0.0, seqfacts.box_mean(a * a, k) - mean * mean))
        even = (mean > lv["tissue"] - lv["floor"]) & (spread < seqfacts.EVEN_SD * mean) & np.isfinite(b)
        near = lambda level: even & (mean > 0.85 * level) & (mean < 1.15 * level)  # noqa: E731
        muscle = near(lv["muscle"])
        return muscle, (near(lv["bright"]) if self.reference == "fat" else muscle)

    @staticmethod
    def _ratio(a: np.ndarray, b: np.ndarray, where: np.ndarray) -> float | None:
        if int(where.sum()) < MIN_REFERENCE_PIXELS:
            return None
        after = float(np.median(b[where]))
        return float(np.median(a[where])) / after if after > 0 else None

    def _find_scale(self) -> None:
        numbers = [n for n in middle_numbers(self.pre.total) if self.partner(n) is not None]
        self.levels_pre = seqfacts.levels([self.pre.picture(n) for n in numbers])
        self.levels_post = seqfacts.levels([self.post.picture(self.partner(n)) for n in numbers])
        if self.levels_pre["status"] != "ok" or self.levels_post["status"] != "ok":
            self.sound, self.why = False, "muscle could not be found in the pictures to scale them by"
            return
        # Fat does not take up contrast, so where it is bright it is the yardstick.
        self.reference = "fat" if self.pre.kind in ("in-phase", "plain") and self.levels_pre["bright"] else "muscle"
        ratios = []
        for n in numbers:
            a, b = self._both(n)
            ratio = self._ratio(a, b, self._masks(a, b)[1])
            if ratio is not None:
                ratios.append(ratio)
        if len(ratios) < 2:
            self.sound = False
            self.why = f"too little {self.reference} lies in both series to put them on one brightness scale"
            return
        self.scale = float(np.median(ratios))
        self.scale_spread = float(np.max(np.abs(np.asarray(ratios) / self.scale - 1.0)))
        if self.scale_spread > MAX_SCALE_SPREAD:
            self.sound = False
            self.why = ("the brightness of the two series does not keep one ratio from picture to picture, so "
                        "they cannot be put on one scale")

    def scaled(self, pre_number: int, around: tuple[float, float, float] | None = None,
               shift: tuple[int, int] | None = None) -> dict | None:
        """One slice before and after on one scale, muscle before contrast = 1.00
        -> {before, after, muscle (mask), scale, scale_from, unit_from}; None
        when the slice has no partner.

        The scanner's brightness drifts across a picture and from slice to
        slice, differently in the two series, so the scale is taken as close to
        where it is used as the reference tissue allows. `around` = (x, y,
        reach): reference tissue within `reach` pixels of that point, then
        within twice and four times that, then this whole picture, then the
        series. Without `around`: this picture, then the series. `shift`: a
        whole-pixel shift found at the area itself, in place of the series' own."""
        if not self.sound or self.partner(pre_number) is None:
            return None
        key = (pre_number, tuple(round(float(v)) for v in around) if around else None,
               tuple(shift) if shift is not None else None)
        if key in self._scaled:
            return self._scaled[key]
        if len(self._scaled) >= 12:
            self._scaled.pop(next(iter(self._scaled)))
        a, b = self._both(pre_number, shift)
        muscle, reference = self._masks(a, b)
        fields = []
        if around is not None:
            x, y, reach = around
            yy, xx = np.mgrid[0:a.shape[0], 0:a.shape[1]]
            away = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
            fields = [(away <= reach * f, "near the area") for f in (1.0, 2.0, 4.0)]
        fields.append((np.ones(a.shape, dtype=bool), "this picture"))
        scale, scale_from = self.scale, "the series"
        for field_, name in fields:
            ratio = self._ratio(a, b, reference & field_)
            if ratio is not None and abs(ratio / self.scale - 1.0) <= MAX_SCALE_SPREAD:
                scale, scale_from = ratio, name
                break
        unit, unit_from = float(self.levels_pre["muscle"]), "the series"
        for field_, name in fields:
            if int((muscle & field_).sum()) >= MIN_REFERENCE_PIXELS:
                unit, unit_from = float(np.median(a[muscle & field_])), name
                break
        self._scaled[key] = {"before": a / unit, "after": b * scale / unit, "muscle": muscle,
                             "scale": scale, "scale_from": scale_from, "unit_from": unit_from}
        return self._scaled[key]

    def subtraction(self, pre_number: int) -> np.ndarray | None:
        """After minus before for one slice, in muscle units; NaN where the
        shifted post-contrast picture has nothing."""
        both = self.scaled(pre_number)
        return None if both is None else both["after"] - both["before"]

    def muscle_gain(self) -> float:
        """How much reference muscle itself gained across the series (0 when
        muscle is the yardstick)."""
        if self._muscle_gain is None:
            gains = []
            for n in middle_numbers(self.pre.total):
                both = self.scaled(n)
                if both is not None and int(both["muscle"].sum()) >= MIN_REFERENCE_PIXELS:
                    gains.append(float(np.median(both["after"][both["muscle"]]))
                                 - float(np.median(both["before"][both["muscle"]])))
            self._muscle_gain = float(np.median(gains)) if gains else 0.0
        return self._muscle_gain

    def facts(self) -> dict:
        """What was paired and how well it lined up, for the draft."""
        al = self.alignment
        return {"before": self.pre.number, "after": self.post.number, "before_name": self.pre.name,
                "after_name": self.post.name, "kind": self.pre.kind, "sound": bool(self.sound),
                "why": self.why, "by": al.get("by"), "offset": al.get("offset"), "shift": al.get("shift"),
                "likeness": al.get("correlation"), "lowest": al.get("lowest"), "pictures": al.get("pictures"),
                "tried": al.get("tried"), "reference": self.reference, "scale": round(self.scale, 3),
                "scale_spread": round(self.scale_spread, 3), "minutes": self.minutes, "order": self.order,
                "early": self.early}

    @property
    def early(self) -> bool | None:
        """True when the file says the pictures were taken within EARLY_MINUTES
        of the injection, False when it says later or when another series was
        taken after contrast before this one, None when nothing says."""
        if self.minutes is not None:
            return self.minutes <= EARLY_MINUTES
        return False if self.order > 1 else None

    def timing_words(self) -> str:
        if self.minutes is not None:
            when = f"about {self.minutes:g} minutes after the injection (from the file)"
        else:
            when = "at a time after the injection that the files do not record"
        if self.order > 1:
            when += f", as series number {self.order} of those taken after contrast"
        return when


def pair_up(pre: Series, post: Series) -> Pair:
    """Align and scale one candidate pair. The caller has already checked that
    plane and image type match; this checks that the pictures do."""
    return Pair(pre, post, align(pre, post))


# ------------------------------------------------------------------ the box
def box_pixels(box, shape: tuple[int, int]) -> tuple[float, float, float, float] | None:
    """[x1, y1, x2, y2] in thousandths of the picture -> pixels; None when it is
    not four numbers inside the picture with x1 < x2 and y1 < y2."""
    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and 0 <= v <= 1000 for v in (x1, y1, x2, y2)) or x2 <= x1 or y2 <= y1:
        return None
    rows, cols = shape
    return x1 * cols / 1000.0, y1 * rows / 1000.0, x2 * cols / 1000.0, y2 * rows / 1000.0


def box_problem(px: tuple[float, float, float, float] | None, shape: tuple[int, int]) -> str:
    """Why a box cannot be measured ("" when it can)."""
    if px is None:
        return "the region was not given as a box inside the picture"
    rows, cols = shape
    w, h = px[2] - px[0], px[3] - px[1]
    if min(w, h) < MIN_BOX_SIDE:
        return f"the area is smaller than {MIN_BOX_SIDE} pixels across, too small to measure"
    if w * h > MAX_BOX_SHARE * rows * cols or w > MAX_BOX_SIDE_SHARE * cols or h > MAX_BOX_SIDE_SHARE * rows:
        return "the box covers too much of the picture to be one area"
    return ""


def overlap(a, b) -> float:
    """Intersection over union of two boxes [x1, y1, x2, y2]."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def same_region(marks: list[dict]) -> dict:
    """Do repeated marks point at one region? `marks`: [{picture, box}] with the
    box in thousandths. -> {stable, why, picture, box, overlap}: the middle
    picture and the average box when every pair of marks is within one picture
    of each other and overlaps by STABLE_IOU or more."""
    marks = [m for m in marks if m and m.get("box")]
    out = {"stable": False, "why": "", "picture": 0, "box": None, "overlap": 0.0, "marks": len(marks)}
    if len(marks) < 2:
        out["why"] = "the area was marked only once, so there is nothing to check the mark against"
        return out
    lowest = 1.0
    for i, a in enumerate(marks):
        for b in marks[i + 1:]:
            if abs(int(a["picture"]) - int(b["picture"])) > 1:
                out["why"] = "asked twice, the AI marked the area on pictures that are not next to each other"
                return out
            lowest = min(lowest, overlap(a["box"], b["box"]))
    out["overlap"] = round(lowest, 2)
    if lowest < STABLE_IOU:
        out["why"] = "asked twice, the AI did not mark the same region (the two boxes overlap too little)"
        return out
    pictures = sorted(int(m["picture"]) for m in marks)
    out.update(stable=True, picture=pictures[(len(pictures) - 1) // 2],
               box=[round(float(np.mean([m["box"][k] for m in marks])), 1) for k in range(4)])
    return out


# ------------------------------------------------------------------ measuring one region
def _polar(delta: np.ndarray, cx: float, cy: float, a: float, b: float):
    """The subtraction sampled along SECTORS x 8 rays from the box's centre, out
    to EDGE_TO x 1.1 of the box's own ellipse -> (values[ray, step], rho[step])."""
    steps = max(8, int(math.ceil(EDGE_TO * 1.1 * min(a, b))))
    rho = (np.arange(steps) + 0.5) / steps * EDGE_TO * 1.1
    theta = (np.arange(SECTORS * 8) + 0.5) / (SECTORS * 8) * 2.0 * math.pi
    xs = cx + a * np.outer(np.cos(theta), rho)
    ys = cy + b * np.outer(np.sin(theta), rho)
    xi, yi = np.rint(xs).astype(int), np.rint(ys).astype(int)
    inside = (xi >= 0) & (xi < delta.shape[1]) & (yi >= 0) & (yi < delta.shape[0])
    values = np.full(xs.shape, np.nan)
    values[inside] = delta[yi[inside], xi[inside]]
    return values, rho, (xi, yi, inside)


def _nanmedian(values) -> float:
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    return float(np.median(values)) if values.size else float("nan")


def local_fit(pair: Pair, pre_number: int, box_px) -> dict:
    """Do the two series line up AT the marked area? -> {ok, why, shift,
    likeness, offsets}.

    A window of surroundings is taken around the box (the box itself is left
    out: uptake changes it). In that window the post-contrast picture is laid on
    the pre-contrast one again, at most LOCAL_SHIFT pixels from where the
    whole-series shift put it. The surroundings must then be alike by
    MIN_LOCAL_LIKENESS, and the slice either side must not fit them better:
    where it does, the body lay differently for the two series at this spot."""
    out = {"ok": False, "why": "", "shift": list(pair.alignment["shift"]), "likeness": 0.0, "offsets": {}}
    a_full = pair.pre.picture(pre_number)
    rows, cols = a_full.shape
    x1, y1, x2, y2 = box_px
    cx, cy, a, b = (x1 + x2) / 2.0, (y1 + y2) / 2.0, (x2 - x1) / 2.0, (y2 - y1) / 2.0
    half = int(max(48, round(2.5 * max(a, b))))
    r0, r1 = max(0, int(cy) - half), min(rows, int(cy) + half)
    c0, c1 = max(0, int(cx) - half), min(cols, int(cx) + half)
    if r1 - r0 < 48 or c1 - c0 < 48:
        out["why"] = "the area lies too close to the edge of the picture to check that the two series line up there"
        return out
    yy, xx = np.mgrid[r0:r1, c0:c1]
    around = np.sqrt(((xx - cx) / a) ** 2 + ((yy - cy) / b) ** 2) > 1.3
    before = a_full[r0:r1, c0:c1].astype(np.float64)
    gy, gx = pair.alignment["shift"]
    scores = {}
    for step in (-1, 0, 1):
        other = pair.partner(pre_number)
        other = other + step if other is not None else None
        if other is None or not 1 <= other <= pair.post.total:
            continue
        moved = shifted(pair.post.picture(other), gy, gx)[r0:r1, c0:c1]
        dy, dx = phase_shift(before, np.nan_to_num(moved, nan=float(np.nanmedian(moved))), LOCAL_SHIFT)
        again = shifted(pair.post.picture(other), gy + dy, gx + dx)[r0:r1, c0:c1]
        scores[step] = (likeness(np.where(around, before, np.nan), again), [gy + dy, gx + dx])
    out["offsets"] = {f"{k:+d}": round(v[0], 3) for k, v in scores.items()}
    here, shift = scores[0]
    out.update(shift=shift, likeness=round(here, 3))
    better = [k for k, v in scores.items() if k != 0 and v[0] > here - MIN_OFFSET_MARGIN]
    if here < MIN_LOCAL_LIKENESS:
        out["why"] = ("at the marked area the two series do not line up well enough to subtract (likeness of the "
                      f"surroundings {here:.2f}; at least {MIN_LOCAL_LIKENESS:.2f} is required)")
    elif better:
        out["why"] = ("at the marked area the slices of the two series do not correspond one to one (the slice "
                      "next to it fits about as well)")
    else:
        out["ok"] = True
    return out


def measure_slice(pair: Pair, pre_number: int, box_px, muscle_gain: float, shift=None) -> dict:
    """The centre, the edge and reference muscle of one region on one slice.

    `box_px`: the region on the pre-contrast picture's grid, in pixels. Values
    are in muscle units (muscle before contrast = 1.00); gains are after minus
    before. `muscle_gain`: what muscle gained across the series, used when this
    slice has too little muscle of its own. -> {status "measured" |
    "not_measurable", why, answer, centre, edge, inside_edge, muscle, noise, ...}."""
    out = {"status": "not_measurable", "why": "", "answer": "", "picture_before": pre_number,
           "picture_after": pair.partner(pre_number), "box": [round(float(v), 1) for v in box_px]}
    if pair.partner(pre_number) is None:
        out["why"] = "that picture has no partner in the other series"
        return out
    shape = pair.pre.picture(pre_number).shape
    problem = box_problem(box_px, shape)
    if problem:
        out["why"] = problem
        return out
    x1, y1, x2, y2 = box_px
    cx, cy, a, b = (x1 + x2) / 2.0, (y1 + y2) / 2.0, (x2 - x1) / 2.0, (y2 - y1) / 2.0
    both = pair.scaled(pre_number, around=(cx, cy, max(40.0, 3.0 * max(a, b))), shift=shift)
    before, after, muscle = both["before"], both["after"], both["muscle"]
    delta = after - before
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]]
    rho_image = np.sqrt(((xx - cx) / a) ** 2 + ((yy - cy) / b) ** 2)

    # --- reference muscle and the noise of the subtraction, away from the region
    away = muscle & (rho_image > 1.6)
    if int(away.sum()) >= MIN_REFERENCE_PIXELS:
        m_before, m_after = float(np.median(before[away])), float(np.median(after[away]))
        noise = 1.4826 * float(np.median(np.abs(delta[away] - np.median(delta[away]))))
        muscle_from, own_gain = "this picture", m_after - m_before
    else:
        m_before, m_after, noise, muscle_from, own_gain = 1.0, 1.0 + muscle_gain, None, "the series", muscle_gain
    out["muscle"] = {"before": round(m_before, 2), "after": round(m_after, 2), "gain": round(own_gain, 2),
                     "from": muscle_from, "pixels": int(away.sum())}
    out["scale_from"] = both["scale_from"]
    out["noise"] = None if noise is None else round(noise, 3)
    if noise is not None and noise > MAX_NOISE:
        out["why"] = ("the subtraction is too noisy to measure from (reference muscle varies by "
                      f"{noise:.2f} of its own brightness; at most {MAX_NOISE:.2f} is accepted)")
        return out

    # --- the edge: per direction, the strongest gain and the strongest loss near the box's outline
    values, rho, (xi, yi, inside) = _polar(delta, cx, cy, a, b)
    band = (rho >= EDGE_FROM) & (rho <= EDGE_TO)
    kernel = np.ones(3)
    peaks, troughs, radii = [], [], []
    for s in range(SECTORS):
        rays = values[s * 8:(s + 1) * 8]
        seen = np.isfinite(rays).sum(axis=0)
        profile = np.nansum(rays, axis=0) / np.maximum(seen, 1)      # the mean across this direction's rays
        known = seen >= 4
        weight = np.convolve(known.astype(np.float64), kernel, mode="same")
        smooth = np.convolve(np.where(known, profile, 0.0), kernel, mode="same") / np.maximum(weight, 1.0)
        near = np.where(band & known, smooth, np.nan)
        if not np.isfinite(near).any():
            peaks.append(float("nan"))
            troughs.append(float("nan"))
            radii.append(float("nan"))
            continue
        k = int(np.nanargmax(near))
        peaks.append(float(near[k]))
        troughs.append(float(-np.nanmin(near)))
        radii.append(float(rho[k]))
    judged = [p for p in peaks if math.isfinite(p)]
    if len(judged) < SECTORS_NEEDED:
        out["why"] = "the area lies too close to the edge of the picture to judge its outline all the way round"
        return out
    edge_gain = float(np.median(judged)) - own_gain
    edge_loss = max(0.0, float(np.median([t for t in troughs if math.isfinite(t)])) + own_gain)
    up = sum(1 for p in judged if p - own_gain >= UPTAKE_MIN)
    lit = [r for r, p in zip(radii, peaks) if math.isfinite(p) and p - own_gain >= UPTAKE_MIN]
    edge_radius = float(np.median(lit)) if len(lit) >= SECTORS_NEEDED else 1.0

    # --- before and after at the edge itself: the pixels around each direction's strongest gain
    ring = np.zeros(shape, dtype=bool)
    for s in range(SECTORS):
        if not math.isfinite(radii[s]):
            continue
        rows = slice(s * 8, (s + 1) * 8)
        pick = (np.abs(rho - radii[s]) <= max(rho[1] - rho[0], 0.08))[None, :] & inside[rows]
        ring[yi[rows][pick], xi[rows][pick]] = True
    ring &= np.isfinite(after)

    centre = (rho_image <= 0.5 * edge_radius) & np.isfinite(after)
    middle = (rho_image > 0.5 * edge_radius) & (rho_image <= 0.75 * edge_radius) & np.isfinite(after)
    if int(centre.sum()) < MIN_CENTRE_PIXELS:
        out["why"] = (f"the centre of the area holds {int(centre.sum())} pixels; at least {MIN_CENTRE_PIXELS} "
                      "are needed to measure it")
        return out
    c_before, c_after = float(np.median(before[centre])), float(np.median(after[centre]))
    centre_gain = c_after - c_before - own_gain
    middle_gain = (float(np.median(delta[middle])) - own_gain) if int(middle.sum()) >= 8 else centre_gain
    top = float(np.nanmax(after))
    saturated = float((after[ring] >= 0.98 * top).mean()) if int(ring.sum()) else 0.0
    out.update(
        size=[int(round(x2 - x1)), int(round(y2 - y1))],
        centre={"before": round(c_before, 2), "after": round(c_after, 2), "gain": round(centre_gain, 2),
                "pixels": int(centre.sum())},
        edge={"before": round(_nanmedian(before[ring]), 2), "after": round(_nanmedian(after[ring]), 2),
              "gain": round(edge_gain, 2), "loss": round(edge_loss, 2), "directions_up": int(up),
              "directions": len(judged), "radius": round(edge_radius, 2), "pixels": int(ring.sum()),
              "by_direction": [None if not math.isfinite(p) else round(p - own_gain, 2) for p in peaks]},
        inside_edge={"gain": round(middle_gain, 2)}, saturated=round(saturated, 3))
    out["answer"], out["why"] = decide(centre_gain, edge_gain, edge_loss, up, len(judged), middle_gain,
                                       early=pair.early, when=pair.timing_words())
    out["status"] = "measured" if out["answer"] else "not_measurable"
    return out


def decide(centre_gain: float, edge_gain: float, edge_loss: float, up: int, judged: int,
           middle_gain: float, *, early: bool | None = None, when: str = "") -> tuple[str, str]:
    """The rule -> (answer, why not). Gains are in muscle units, beyond
    muscle's own gain.

      solid or centre   the centre gained UPTAKE_MIN or more, on pictures known
                        to be early (`early`); later, or at an unknown time, the
                        same gain can be contrast that seeped into fluid, so no
                        answer is given and the numbers stand on their own
      thin rim only     the centre gained NO_UPTAKE_MAX or less; the edge gained
                        UPTAKE_MIN or more in at least SECTORS_NEEDED of the
                        directions judged; the edge gained at least twice what
                        it lost (a pair that is out of line gains on one side
                        of every border what it loses on the other); and the
                        gain does not reach well inside the edge
      none              centre and edge both gained NO_UPTAKE_MAX or less
      ""                anything else, with the reason"""
    if centre_gain >= UPTAKE_MIN:
        if early:
            return "solid or centre", ""
        return "", (f"the centre gained {centre_gain:.2f} of muscle's brightness, but these pictures were taken "
                    f"{when or 'at a time that is not recorded'}. Contrast seeps into fluid within minutes, so "
                    "this late a gain in the centre does not tell solid tissue from fluid that has filled in")
    if centre_gain > NO_UPTAKE_MAX:
        return "", (f"the centre gained {centre_gain:.2f} of muscle's brightness, between the "
                    f"{NO_UPTAKE_MAX:.2f} that counts as no uptake and the {UPTAKE_MIN:.2f} that counts as uptake")
    rim = edge_gain >= UPTAKE_MIN and up >= math.ceil(SECTORS_NEEDED * judged / SECTORS)
    if rim and edge_gain < 2.0 * edge_loss:
        return "", ("the edge gained on one side about what it lost on the other, which is what two pictures "
                    "that are slightly out of line look like")
    if rim and middle_gain >= UPTAKE_MIN:
        return "", ("the gain reaches well inside the edge but not to the centre (a thick or uneven rim); "
                    "none of the three answers describes that")
    if rim:
        return "thin rim only", ""
    if edge_gain <= NO_UPTAKE_MAX:
        return "none", ""
    return "", (f"the edge gained {edge_gain:.2f} of muscle's brightness in {up} of {judged} directions: more "
                "than no uptake, less than a rim all the way round")


def measure(pair: Pair, post_number: int, box, *, neighbours: bool = True) -> dict:
    """Measure the region `box` (thousandths of the picture, drawn on picture
    `post_number` of the post-contrast series) on the lined-up pair.

    -> the measure_slice() result for that slice, plus `local` (how well the
    two series line up at the area itself) and `neighbours`: the same box on
    the slice either side, as a check on how much the answer depends on the
    slice. Nothing is measured where the series do not line up at the area."""
    out = {"status": "not_measurable", "why": "", "answer": "", "method": METHOD}
    if not pair.sound:
        out["why"] = pair.why or "the two series could not be lined up"
        return out
    n = pair.pre_number(int(post_number))
    if n is None:
        out["why"] = "that picture has no partner in the series taken before contrast"
        return out
    shape = pair.pre.picture(n).shape
    px = box_pixels(box, shape)
    problem = box_problem(px, shape)
    if problem:
        out["why"] = problem
        return out
    out.update(picture_before=n, picture_after=int(post_number))
    dy, dx = pair.alignment["shift"]
    rough = (px[0] + dx, px[1] + dy, px[2] + dx, px[3] + dy)       # onto the pre-contrast picture's grid
    fit = local_fit(pair, n, rough)
    out["local"] = fit
    if not fit["ok"]:
        out["why"] = fit["why"]
        return out
    dy, dx = fit["shift"]
    px = (px[0] + dx, px[1] + dy, px[2] + dx, px[3] + dy)
    gain = pair.muscle_gain()
    out.update(measure_slice(pair, n, px, gain, shift=(dy, dx)))
    out["method"] = METHOD
    if neighbours and out["status"] == "measured":
        out["neighbours"] = []
        for other in (n - 1, n + 1):
            if pair.partner(other) is None:
                continue
            near = local_fit(pair, other, px)
            got = (measure_slice(pair, other, px, gain, shift=tuple(near["shift"])) if near["ok"]
                   else {"answer": "", "why": near["why"]})
            out["neighbours"].append({"picture_before": other, "picture_after": pair.partner(other),
                                      "answer": got["answer"], "why": got["why"]})
        if any(x["answer"] and x["answer"] != out["answer"] for x in out["neighbours"]):
            said = ", ".join(f"picture {x['picture_after']}: {x['answer']}" for x in out["neighbours"] if x["answer"])
            out.update(status="not_measurable", measured_here=out["answer"], answer="",
                       why=(f"this picture measured \"{out['answer']}\" but the same box on the next picture "
                            f"measured differently ({said}), so the answer depends on the slice"))
    return out


def agree(measurements: list[dict]) -> dict:
    """ONE measured answer from the measurements made in each read's region ->
    {status "measured" | "not_measurable", answer, why, made, agreeing, chosen}.
    It stands only when every measurement that gave an answer gave the same
    one; `chosen` is the index of the first of them."""
    made = [(i, m) for i, m in enumerate(measurements) if m and m.get("status") == "measured"]
    out = {"status": "not_measurable", "answer": "", "why": "", "made": len(made), "agreeing": 0,
           "chosen": None}
    if not made:
        reasons = [m.get("why") for m in measurements if m and m.get("why")]
        out["why"] = reasons[0] if reasons else "nothing was measured"
        return out
    answers = {m["answer"] for _i, m in made}
    if len(answers) > 1:
        out["why"] = ("the regions marked in different reads measured differently ("
                      + ", ".join(sorted(answers)) + "), so no measured answer is given")
        return out
    out.update(status="measured", answer=made[0][1]["answer"], agreeing=len(made), chosen=made[0][0])
    return out


# ------------------------------------------------------------------ the subtraction as pictures
def subtraction_8bit(delta: np.ndarray) -> np.ndarray:
    """A subtraction slice as an 8-bit picture: no gain black, a gain of
    SUBTRACTION_WHITE muscle units or more white; a loss is black too."""
    scaled = np.clip(np.nan_to_num(delta, nan=0.0) / SUBTRACTION_WHITE, 0.0, 1.0)
    return np.rint(scaled * 255.0).astype(np.uint8)


# Stored for the viewer in thousandths of muscle's brightness, 1000 added so a
# loss stays a positive number: stored - 1000 = the gain x 1000.
STORED_OFFSET = 1000
STORED_WINDOW = (int(SUBTRACTION_WHITE * 500), int(SUBTRACTION_WHITE * 1000))    # centre, width


def subtraction_stored(delta: np.ndarray) -> np.ndarray:
    values = np.rint(np.nan_to_num(delta, nan=0.0) * 1000.0) + STORED_OFFSET
    return np.clip(values, 0, 4095).astype(np.uint16)


# ------------------------------------------------------------------ in plain words
def _signed(x: float) -> str:
    return f"{x:+.2f}"


def pair_lines(facts: dict) -> list[str]:
    """What was paired and how well it lined up."""
    if not facts:
        return []
    head = (f"Series {facts['after']} ({facts['after_name']}), taken after contrast, was paired with series "
            f"{facts['before']} ({facts['before_name']}), taken before: the same plane and the same kind of "
            f"picture ({facts.get('kind') or 'not determined'}).")
    if not facts.get("sound"):
        return [head, f"The pair was not used: {facts.get('why') or 'it could not be lined up'}."]
    dy, dx = facts.get("shift") or [0, 0]
    how = ("by the slice positions in the files" if facts.get("by") == "file"
           else "by trying slice offsets, because the files record no positions")
    offset = int(facts.get("offset") or 0)
    step = ("picture for picture" if offset == 0 else
            f"with picture N before contrast against picture N{offset:+d} after")
    return [head,
            f"Lined up {how}: {step}, and the pictures after contrast moved {abs(dy)} pixel"
            f"{'' if abs(dy) == 1 else 's'} {'down' if dy >= 0 else 'up'} and {abs(dx)} "
            f"{'right' if dx >= 0 else 'left'}. Likeness of the lined-up pictures: {facts.get('likeness'):.2f} "
            f"on average, {facts.get('lowest'):.2f} at worst, over {facts.get('pictures')} pictures "
            f"(1.00 is identical; at least {MIN_CORRELATION:.2f} is required).",
            (f"Both series were put on one brightness scale against {facts.get('reference')}, which does not "
             "take up contrast." if facts.get("reference") == "fat" else
             "Both series were put on one brightness scale against muscle. Muscle takes up a little contrast "
             "itself, so gains are slightly understated.")]


def number_lines(m: dict) -> list[str]:
    """The numbers of one measurement in plain words."""
    if not m or m.get("status") != "measured" and not m.get("centre"):
        return []
    c, e, mu = m["centre"], m["edge"], m["muscle"]
    lines = [
        "Brightness is given against muscle before contrast (= 1.00). Gains are after minus before, beyond "
        f"what muscle itself gained ({_signed(mu['gain'])}).",
        f"Centre of the area: {c['before']:.2f} before, {c['after']:.2f} after: gain {_signed(c['gain'])} "
        f"({c['pixels']} pixels).",
        f"Edge of the area: {e['before']:.2f} before, {e['after']:.2f} after; strongest gain along the edge "
        f"{_signed(e['gain'])} (the middle of {e['directions']} directions; {e['directions_up']} of them gained "
        f"{UPTAKE_MIN:.2f} or more), strongest loss {e['loss']:.2f}.",
        f"Reference muscle: {mu['before']:.2f} before, {mu['after']:.2f} after (from {mu['from']}).",
    ]
    if m.get("noise") is not None:
        lines.append(f"Noise of the subtraction in muscle: {m['noise']:.2f}.")
    return lines


RULE_LINE = (
    f"The rule: a gain of {UPTAKE_MIN:.2f} or more counts as uptake, {NO_UPTAKE_MAX:.2f} or less as none, and "
    "anything between is not called. Uptake in the centre is \"solid or centre\", but only on pictures known "
    f"to be taken within {EARLY_MINUTES:g} minutes of the injection: later, contrast has had time to seep into "
    "fluid. No uptake in the centre with uptake along the edge in at least "
    f"{SECTORS_NEEDED} of {SECTORS} directions is \"thin rim only\". Neither is \"none\".")
CAVEATS = (
    "This is arithmetic on the pictures, not a reading. It depends on the box the AI drew: a box on the wrong "
    "structure measures the wrong structure.",
    "The two series were shifted as whole pictures. Tissue that moved or changed shape between them is not "
    "corrected for, and a small misalignment can look like a bright edge.",
    "One slice was measured. A wall thinner than a pixel, or uptake that comes later than these pictures were "
    "taken, does not show.",
)
