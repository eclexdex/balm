"""What each series IS, from the file first, then its description, then its
pixels (ERRATA E19, the measuring layer).

A before-and-after comparison is only worth making between two series that are
the same kind of picture. On a real study the vision model compared two
different Dixon image types and agreed with itself on the wrong answer, so
what a series is must not be left to it. Three sources, in this order:

  file         the DICOM header: plane, kind of sequence, Dixon image type, fat
               suppression, whether contrast was given and how long before
  description  what the scanner's operator typed ("SAG T1 DIXON_in")
  pixels       two plain measurements, for files that say nothing (pictures
               wrapped from a JPG export carry no header):
                 * how bright the tissue just under the skin is against muscle.
                   Fat lies under the skin, so there a bright band means fat is
                   bright (not suppressed);
                 * how much of the tissue is a one-pixel dark line. An
                   opposed-phase Dixon picture outlines every fat/water border
                   in black, because fat and water cancel inside one pixel.

Every fact carries where it came from and, for the pixel ones, a confidence.
What cannot be decided stays "" ("not determined"): nothing here guesses.

numpy and the standard library only.
"""
from __future__ import annotations

import numpy as np

# ------------------------------------------------------------------ the file
_IN = frozenset({"IN_PHASE", "IN PHASE", "INPHASE", "IN-PHASE"})
_OPP = frozenset({"OPP_PHASE", "OPP PHASE", "OPPHASE", "OUT_PHASE", "OUT PHASE", "OPPOSED", "OPPOSED_PHASE",
                  "OPPOSED-PHASE"})
_WATER = frozenset({"WATER", "WATER_ONLY", "WATER ONLY"})
_FAT = frozenset({"FAT", "FAT_ONLY", "FAT ONLY"})
_SHORT = {"IP": "in-phase", "OP": "opposed-phase", "W": "water", "F": "fat"}
_DIXON_WORDS = ("DIXON", "IDEAL", "FLEX", "WFS")
_FAT_SAT_OPTIONS = frozenset({"FS", "FAT_SAT", "FATSAT", "SFS", "SPIR", "SPAIR", "FAT_SUPPRESSED"})
STIR_TI_MAX = 300.0       # ms: an inversion time this short nulls fat (about 150 at 1.5 T, 220 at 3 T)
FLAIR_TI_MIN = 1500.0     # ms: an inversion time this long nulls fluid


def _tokens(value) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split("\\")
    return [str(x).strip().upper() for x in items if str(x).strip()]


def from_header(header: dict | None) -> dict:
    """Facts the file itself states -> {weighting, family, image_type, fat,
    contrast, contrast_minutes}; a key is present only when the header carries
    it. `header`: orient.header() of one picture of the series."""
    header = header or {}
    seq = header.get("sequence") or {}
    out: dict = {}
    scanning, options = _tokens(seq.get("scanning")), _tokens(seq.get("options"))
    image_type = _tokens(seq.get("image_type"))
    names = " ".join(_tokens(seq.get("name")) + image_type)
    te, tr, ti = seq.get("te"), seq.get("tr"), seq.get("ti")
    if "IR" in scanning and ti:
        if ti <= STIR_TI_MAX:
            out["weighting"] = "STIR"
        elif ti >= FLAIR_TI_MIN:
            out["weighting"] = "FLAIR"
    if "weighting" not in out and te and tr:
        if "GR" in scanning and "SE" not in scanning:
            if te <= 8:
                out["weighting"] = "T1"        # a spoiled gradient echo with a short echo time
        elif tr <= 1000 and te <= 30:
            out["weighting"] = "T1"
        elif tr >= 1500 and te >= 60:
            out["weighting"] = "T2"
        elif tr >= 1500 and te < 60:
            out["weighting"] = "PD"
    dixon = any(word in names for word in _DIXON_WORDS)
    kinds = []
    for name, words in (("in-phase", _IN), ("opposed-phase", _OPP), ("water", _WATER), ("fat", _FAT)):
        if any(token in words for token in image_type):
            kinds.append(name)
    if not kinds:
        # One- and two-letter image types (W, F, IP, OP) count only where the file
        # marks the series as Dixon, or repeats the letter the way mDIXON files do.
        short = [t for t in image_type[2:] if t in _SHORT]
        if short and (dixon or (len(short) >= 2 and len(set(short)) == 1)):
            kinds = list(dict.fromkeys(_SHORT[t] for t in short))
    if len(kinds) == 1:
        out["family"], out["image_type"] = "Dixon", kinds[0]
    elif dixon:
        out["family"] = "Dixon"
    if out.get("image_type") in ("water",) or out.get("weighting") == "STIR" or _FAT_SAT_OPTIONS & set(options):
        out["fat"] = "dark"
        out.setdefault("family", "fat-suppressed")
    elif out.get("image_type") in ("in-phase", "opposed-phase", "fat"):
        out["fat"] = "bright"
    if header.get("contrast"):
        out["contrast"] = True
        start, taken = header.get("contrast_start"), header.get("acquired")
        if start is not None and taken is not None:
            minutes = (taken - start) / 60.0
            if minutes < -1:
                minutes += 24 * 60                 # the scan ran over midnight
            if -1 <= minutes <= 180:
                out["contrast_minutes"] = round(max(0.0, minutes), 1)
    return out


# ------------------------------------------------------------------ the pixels
FLAT_SPAN = 16.0             # a picture whose values span less than this is not judged
TISSUE_SHARE = 0.12          # tissue: above the floor by this share of the picture's range
EVEN_SD = 0.10               # "even" tissue: local spread under this share of the local brightness
MIN_EVEN_PIXELS = 400
PEAK_SHARE = 0.25            # a tissue brightness counts when its peak is this tall against the tallest
BRIGHT_PEAK_SHARE = 0.08     # and a second, brighter tissue when its peak is this tall
MIN_SIDE = 64                # pictures smaller than this are not measured
# Fat under the skin against muscle. Fat is about twice as bright as muscle on a
# T1 picture without fat suppression and about half as bright, or darker, with it.
FAT_BRIGHT_RATIO, FAT_BRIGHT_SHARE = 1.5, 0.25
FAT_DARK_RATIO, FAT_DARK_SHARE = 1.25, 0.20
SURE_BRIGHT_RATIO, SURE_BRIGHT_SHARE = 1.8, 0.30
SURE_DARK_RATIO, SURE_DARK_SHARE = 1.15, 0.12
BRIGHTER_THAN_MUSCLE = 1.5
# One-pixel dark lines. On the one real study these thresholds were set on,
# four opposed-phase series measured 1.1% to 3.6% of their tissue and eight
# in-phase, plain T1 and STIR series 0.00% to 0.28%. The gap between the two
# thresholds is left undetermined on purpose.
ETCHED_SHARE, NOT_ETCHED_SHARE, SURE_ETCHED_SHARE = 0.008, 0.0035, 0.015
# Two series that are images of ONE acquisition (siblings): the opposed-phase
# one has at least this many times the dark lines of the other.
SIBLING_LINES_RATIO = 4.0


def box_mean(a: np.ndarray, k: int) -> np.ndarray:
    """Mean over a k x k window (k odd), edges repeated."""
    if k <= 1:
        return a.astype(np.float64)
    pad = k // 2
    out = a.astype(np.float64)
    for axis in (0, 1):
        widths = [(pad, pad) if i == axis else (0, 0) for i in range(2)]
        c = np.cumsum(np.pad(out, widths, mode="edge"), axis=axis)
        c = np.concatenate([np.zeros_like(np.take(c, [0], axis=axis)), c], axis=axis)
        n = out.shape[axis]
        out = (np.take(c, np.arange(k, k + n), axis=axis) - np.take(c, np.arange(0, n), axis=axis)) / k
    return out


def erode(mask: np.ndarray, times: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(max(0, times)):
        nxt = out.copy()
        nxt[1:, :] &= out[:-1, :]
        nxt[:-1, :] &= out[1:, :]
        nxt[:, 1:] &= out[:, :-1]
        nxt[:, :-1] &= out[:, 1:]
        nxt[0, :] = nxt[-1, :] = False
        nxt[:, 0] = nxt[:, -1] = False
        out = nxt
    return out


def enclosed(mask: np.ndarray) -> np.ndarray:
    """Every pixel that has something of `mask` on all four sides of it: the
    body's outline filled in, dark fat between skin and muscle included."""
    left = np.maximum.accumulate(mask, axis=1)
    right = np.maximum.accumulate(mask[:, ::-1], axis=1)[:, ::-1]
    up = np.maximum.accumulate(mask, axis=0)
    down = np.maximum.accumulate(mask[::-1, :], axis=0)[::-1, :]
    return left & right & up & down


def _odd(n: int) -> int:
    return int(n) | 1


def levels(samples: list[np.ndarray]) -> dict:
    """The brightness scale of a series from a few of its pictures ->
    {status, why, floor, span, tissue, muscle, bright, even_pixels}.

    `floor`: the empty background. `muscle`: the darkest brightness that a
    good share of the EVEN tissue has (even = little local variation: muscle
    and fat are even, edges and tendons are not). On every kind of picture
    measured that is muscle: fat and fluid, where they show, are brighter.
    `bright`: the brightest such peak when it stands clear of muscle, else None."""
    out = {"status": "not_determined", "why": "", "floor": 0.0, "span": 0.0, "tissue": 0.0,
           "muscle": None, "bright": None, "even_pixels": 0}
    samples = [np.asarray(s, dtype=np.float64) for s in samples if getattr(s, "ndim", 0) == 2]
    if not samples or min(min(s.shape) for s in samples) < MIN_SIDE:
        out["why"] = "the pictures are too small to measure"
        return out
    every = np.concatenate([s.ravel() for s in samples])
    floor, top = (float(x) for x in np.percentile(every, [3.0, 99.5]))
    span = top - floor
    out.update(floor=floor, span=span, tissue=floor + TISSUE_SHARE * span)
    if span < FLAT_SPAN:
        out["why"] = "the pictures are nearly one flat brightness"
        return out
    even = []
    for s in samples:
        k = _odd(max(5, s.shape[1] // 58))
        mean = box_mean(s, k)
        spread = np.sqrt(np.maximum(0.0, box_mean(s * s, k) - mean * mean))
        ok = (mean > out["tissue"]) & (spread < EVEN_SD * (mean - floor))
        even.append(mean[ok] - floor)
    even = np.concatenate(even)
    out["even_pixels"] = int(even.size)
    if even.size < MIN_EVEN_PIXELS:
        out["why"] = "too little even tissue in the pictures to find muscle"
        return out
    counts, edges = np.histogram(even, bins=64, range=(0.0, 1.25 * span))
    smooth = np.convolve(counts, [1, 2, 3, 2, 1], mode="same") / 9.0
    tallest = float(smooth.max())
    peaks = [i for i in range(1, len(smooth) - 1)
             if smooth[i] >= smooth[i - 1] and smooth[i] > smooth[i + 1] and smooth[i] >= PEAK_SHARE * tallest]
    if not peaks:
        out["why"] = "no tissue brightness stands out in the pictures"
        return out

    def level(i: int) -> float:
        # the middle value of the even tissue around a peak: finer than the bin it was found in
        centre = float((edges[i] + edges[i + 1]) / 2.0)
        around = even[(even > 0.85 * centre) & (even < 1.15 * centre)]
        return float(np.median(around)) if around.size else centre
    out["muscle"] = level(peaks[0])
    # A brighter tissue needs a smaller peak to count: fat is less even than muscle.
    above = [i for i in range(peaks[0] + 1, len(smooth) - 1)
             if smooth[i] >= smooth[i - 1] and smooth[i] > smooth[i + 1] and smooth[i] >= BRIGHT_PEAK_SHARE * tallest
             and float((edges[i] + edges[i + 1]) / 2.0) >= 1.4 * out["muscle"]]
    if above:
        out["bright"] = level(max(above, key=lambda i: smooth[i]))
    out["status"] = "ok"
    return out


def under_skin(sample: np.ndarray, lv: dict) -> tuple[float, float] | None:
    """(how bright the band just under the skin is against muscle, the share of
    the body brighter than BRIGHTER_THAN_MUSCLE x muscle) for one picture; None
    when the body does not stand clear of the background."""
    s = np.asarray(sample, dtype=np.float64)
    step = max(1, int(np.ceil(max(s.shape) / 256.0)))
    small = box_mean(s, _odd(step))[::step, ::step] if step > 1 else s
    body = enclosed(box_mean(small, 3) > lv["tissue"])
    share = float(body.mean())
    if share < 0.04 or share > 0.92:
        return None
    side = min(small.shape)
    outer = max(1, round(side / 144.0))
    inner = outer + max(3, round(side / 48.0))
    band = erode(body, outer) & ~erode(body, inner)
    inside = erode(body, outer)
    if int(band.sum()) < 60 or int(inside.sum()) < 200:
        return None
    ratio = (float(np.percentile(small[band], 75)) - lv["floor"]) / lv["muscle"]
    brighter = float(((small[inside] - lv["floor"]) >= BRIGHTER_THAN_MUSCLE * lv["muscle"]).mean())
    return ratio, brighter


def dark_line_share(sample: np.ndarray, lv: dict) -> float | None:
    """The share of tissue pixels that are a one-pixel dark line: less than half
    as bright as the tissue on both sides of them, left and right or above and below."""
    v = np.asarray(sample, dtype=np.float64) - lv["floor"]
    tissue = lv["tissue"] - lv["floor"]
    mid = v[1:-1, 1:-1]
    sides_h = np.minimum(v[1:-1, :-2], v[1:-1, 2:])
    sides_v = np.minimum(v[:-2, 1:-1], v[2:, 1:-1])
    line = ((sides_h > tissue) & (mid < 0.5 * sides_h)) | ((sides_v > tissue) & (mid < 0.5 * sides_v))
    body = int((box_mean(v, 3) > tissue).sum())
    return float(line.sum()) / body if body >= 400 else None


def from_pixels(samples: list[np.ndarray]) -> dict:
    """What the pixels of a few pictures of one series say ->
    {status, why, fat, fat_confidence, etched, etched_confidence, under_skin,
     brighter_share, dark_lines, muscle, floor, pictures}.

    `fat`: "bright" (the band under the skin is clearly brighter than muscle and
    a good share of the body is), "dark" (neither: a fat-suppressed or
    water-only picture; a fat-only picture measures the same, so this alone is
    never high confidence) or "". `etched`: True (the one-pixel black outline
    of an opposed-phase picture), False or None. Anything in between the
    stated thresholds is left undetermined."""
    out = {"status": "not_determined", "why": "", "fat": "", "fat_confidence": "", "etched": None,
           "etched_confidence": "", "under_skin": None, "brighter_share": None, "dark_lines": None,
           "muscle": None, "floor": None, "pictures": 0}
    samples = [np.asarray(s, dtype=np.float64) for s in samples if getattr(s, "ndim", 0) == 2]
    lv = levels(samples)
    if lv["status"] != "ok":
        out["why"] = lv["why"]
        return out
    skins = [x for x in (under_skin(s, lv) for s in samples) if x is not None]
    lines = [x for x in (dark_line_share(s, lv) for s in samples) if x is not None]
    out.update(muscle=round(lv["muscle"], 2), floor=round(lv["floor"], 2), pictures=len(samples))
    if lines:
        share = float(np.median(lines))
        out["dark_lines"] = round(share, 5)
        if share >= ETCHED_SHARE:
            out["etched"], out["etched_confidence"] = True, "high" if share >= SURE_ETCHED_SHARE else "medium"
        elif share <= NOT_ETCHED_SHARE:
            out["etched"], out["etched_confidence"] = False, "medium"
    if skins:
        ratio = float(np.median([r for r, _b in skins]))
        brighter = float(np.median([b for _r, b in skins]))
        out.update(under_skin=round(ratio, 2), brighter_share=round(brighter, 3))
        if ratio >= FAT_BRIGHT_RATIO and brighter >= FAT_BRIGHT_SHARE:
            out["fat"] = "bright"
            out["fat_confidence"] = ("high" if ratio >= SURE_BRIGHT_RATIO and brighter >= SURE_BRIGHT_SHARE
                                     else "medium")
        elif ratio <= FAT_DARK_RATIO and brighter <= FAT_DARK_SHARE and out["etched"] is False:
            out["fat"] = "dark"
            out["fat_confidence"] = ("medium" if ratio <= SURE_DARK_RATIO and brighter <= SURE_DARK_SHARE
                                     else "low")
    if out["fat"] or out["etched"] is not None:
        out["status"] = "ok"
    else:
        out["why"] = ("the body does not stand clear of the background" if not skins and not lines
                      else "the measurements fall between the thresholds")
    return out


# ------------------------------------------------------------------ the three together
_CONFIDENCE_ORDER = {"": 0, "low": 1, "medium": 2, "high": 3}
MEASURABLE_KINDS = ("in-phase", "water", "fat-suppressed", "plain")


def combine(file: dict | None, described: dict | None, pixels: dict | None) -> dict:
    """One series' facts from its three sources.

    `file`: from_header(). `described`: {plane, weighting, family, image_type,
    contrast} read from the description (readplan). `pixels`: from_pixels(), or
    None when the pixels were not looked at.
    -> {weighting, weighting_from, family, family_from, image_type,
        image_type_from, image_type_confidence, fat, fat_from, fat_confidence,
        contrast_minutes, pixels, conflicts[], kind}

    The file outranks the description, which outranks the pixels. The pixels
    fill a gap; they never overrule what was written, but where they contradict
    it the fact is withdrawn and the conflict is listed. `kind_from` says which
    source decided `kind`. `kind` is the name two
    series must share to be like-for-like before and after contrast: "in-phase",
    "opposed-phase", "water", "fat", "fat-suppressed" or "plain" for a T1
    series; "" when it is not T1 or not determined."""
    file, described = dict(file or {}), dict(described or {})
    out = {"weighting": "", "weighting_from": "", "family": "", "family_from": "", "image_type": "",
           "image_type_from": "", "image_type_confidence": "", "fat": "", "fat_from": "", "fat_confidence": "",
           "contrast_minutes": file.get("contrast_minutes"), "pixels": pixels, "conflicts": [], "kind": ""}
    for key in ("weighting", "family", "image_type"):
        for source, facts in (("file", file), ("description", described)):
            if facts.get(key):
                out[key], out[key + "_from"] = facts[key], source
                break
    if out["image_type"]:
        out["image_type_confidence"] = "high"
    if file.get("fat"):
        out.update(fat=file["fat"], fat_from="file", fat_confidence="high")
    elif out["image_type"] in ("in-phase", "opposed-phase", "fat"):
        out.update(fat="bright", fat_from=out["image_type_from"], fat_confidence="high")
    elif out["image_type"] == "water" or out["family"] == "fat-suppressed" or out["weighting"] == "STIR":
        out.update(fat="dark", fat_from=out["image_type_from"] or out["family_from"] or out["weighting_from"],
                   fat_confidence="high")
    px = pixels if isinstance(pixels, dict) and pixels.get("status") == "ok" else None
    if px:
        seen = ("opposed-phase" if px["etched"] else
                "in-phase" if px["etched"] is False and px["fat"] == "bright" else
                "water" if px["etched"] is False and px["fat"] == "dark" else "")
        if out["image_type"]:
            # Written down already: the pixels may only confirm it or contradict it.
            sure = px["etched_confidence"] == "high"
            clash = ((out["image_type"] == "opposed-phase" and px["etched"] is False)
                     or (out["image_type"] in ("in-phase", "water", "fat") and px["etched"] is True and sure)
                     or (out["image_type"] in ("in-phase", "opposed-phase") and px["fat"] == "dark")
                     or (out["image_type"] == "water" and px["fat"] == "bright"))
            if clash:
                out["conflicts"].append(
                    f"the {out['image_type_from']} says {out['image_type']}, but the pixels look like "
                    + (seen or "another kind of picture"))
                out["image_type_confidence"] = ""
        elif out["family"] == "Dixon" and seen:
            confidence = (px["etched_confidence"] if seen == "opposed-phase" else
                          min(px["etched_confidence"], px["fat_confidence"], key=_CONFIDENCE_ORDER.get))
            out.update(image_type=seen, image_type_from="pixels", image_type_confidence=confidence)
        if not out["fat"] and px["fat"]:
            out.update(fat=px["fat"], fat_from="pixels", fat_confidence=px["fat_confidence"])
        elif not out["fat"] and px["etched"]:
            out.update(fat="bright", fat_from="pixels", fat_confidence=px["etched_confidence"])
        elif out["fat"] and px["fat"] and px["fat"] != out["fat"] and not out["conflicts"]:
            out["conflicts"].append(f"the {out['fat_from']} says fat is {out['fat']}, but in the pixels it is "
                                    f"{px['fat']}")
            out["fat_confidence"] = ""
    out["kind"] = kind_of(out)
    # Where the deciding fact came from: the image type of a Dixon series, else the fat signal.
    out["kind_from"] = (out["image_type_from"] if out["kind"] and out["image_type"] else out["fat_from"]) \
        if out["kind"] else ""
    return out


def kind_of(facts: dict) -> str:
    """The like-for-like name of a T1 series (see combine); "" when unknown."""
    if facts.get("weighting") != "T1" or facts.get("conflicts"):
        return ""
    known = facts.get("image_type_confidence") in ("medium", "high")
    if facts.get("family") == "Dixon":
        return facts.get("image_type") if known else ""
    if facts.get("image_type") and known:
        return facts["image_type"]
    sure = facts.get("fat_confidence") in ("medium", "high")
    if facts.get("fat") == "dark" and sure:
        return "fat-suppressed"
    if facts.get("fat") == "bright" and sure:
        return "plain"
    return ""


def sentence(facts: dict) -> str:
    """One series' facts in plain words, with where each came from."""
    if not facts:
        return "not determined"
    parts = []
    if facts.get("weighting"):
        parts.append(f"{facts['weighting']} (from the {facts['weighting_from']})")
    if facts.get("image_type"):
        sure = facts.get("image_type_confidence")
        note = f", {sure} confidence" if facts.get("image_type_from") == "pixels" and sure else ""
        parts.append(f"Dixon {facts['image_type']} image (from the {facts['image_type_from']}{note})"
                     if sure else f"Dixon image type not determined")
    elif facts.get("family") == "Dixon":
        parts.append("Dixon, image type not determined")
    if facts.get("fat"):
        sure = facts.get("fat_confidence")
        note = f", {sure} confidence" if facts.get("fat_from") == "pixels" and sure else ""
        parts.append(f"fat {facts['fat']} (from the {facts['fat_from']}{note})" if sure
                     else "fat signal not determined")
    else:
        parts.append("fat signal not determined")
    for conflict in facts.get("conflicts") or []:
        parts.append(f"not relied on: {conflict}")
    return "; ".join(parts)
