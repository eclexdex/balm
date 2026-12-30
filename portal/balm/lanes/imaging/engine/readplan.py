"""What the AI read looks at: which series of a study, which pictures of each
series, and the 8-bit windowed pictures that go to the model.

ERRATA E19 (the threaded read, second half of this file): the read is one
conversation that looks at one series per turn. For a volume it shows a window
of about 16 neighbouring slices centred on the skin marker when a cheap
small-picture call found one, otherwise 16 slices spread evenly across the
series, enlarged to 768 px on the short side. It starts with a pre-contrast
anatomical series, lets the model choose the next ones, and pairs a
post-contrast series with the matching pre-contrast series of the same plane.
Pictures that stand on their own (X-rays) all go in one turn at up to 2,048 px.

ERRATA E18 (first half). Coverage was every series, bounded: up to MAX_SERIES
series, and from a long series up to MAX_PICTURES_PER_SERIES evenly spaced
pictures, all of one series in ONE request, each captioned with its own number
in the series ("Picture 12 of 36") — the number the viewer shows. The read job
no longer calls `plan_read` / `render_series`; the threaded read uses this
half's window choice, PNG rendering, size ladder and request byte budget.

Resolution follows what the picture is. Slices of a volume (CT, MRI, an
ultrasound loop) go at up to STACK_LONG_SIDE px. A picture that stands on its
own (X-ray and the other projection modalities, or the only picture of a
series) goes at up to SINGLE_LONG_SIDE px: at 512 px a normal ankle X-ray was
read as a comminuted fracture. One request never carries more picture bytes
than REQUEST_PICTURE_BYTES, which keeps it under the AI client's request bound
once base64 has grown it by a third.
"""
from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field

import numpy as np

from balm.core import ai as ai_mod

from . import airead, dicom, store

MAX_SERIES = 16
MAX_PICTURES_PER_SERIES = 40
STACK_LONG_SIDE = 512
SINGLE_LONG_SIDE = 2048
SIDE_LADDER = (2048, 1536, 1024, 768, 512)
# Pictures that are not slices through a volume: each one is read on its own.
PROJECTION_MODALITIES = frozenset({"CR", "DX", "MG", "RF", "XA", "IO", "PX"})
REQUEST_PICTURE_BYTES = min(20 * 1024 * 1024, int(ai_mod.MAX_REQUEST_BYTES * 0.6))


@dataclass
class SeriesPlan:
    series_id: str
    position: int                      # 0-based place in the study's series list
    modality: str
    body_part: str
    desc: str
    pictures_total: int
    picks: list[tuple[int, str, int]]  # (picture number 1-based, instance id, frame)
    stack: bool                        # slices of one volume (True) or separate pictures
    long_side: int

    @property
    def numbers(self) -> list[int]:
        return [n for n, _inst, _frame in self.picks]

    @property
    def name(self) -> str:
        return _series_name(self.desc, self.position)


@dataclass
class ReadPlan:
    series: list[SeriesPlan]
    skipped: list[dict] = field(default_factory=list)  # {series, name, pictures_total, reason}
    series_total: int = 0
    pictures_total: int = 0


@dataclass
class Rendered:
    pictures: list[tuple[str, bytes]]  # (caption, PNG) in order — what vision() takes
    picks: list[tuple[int, str, int]]  # the picks actually rendered (a subset when thinned)
    long_side: int
    size: int

    @property
    def numbers(self) -> list[int]:
        return [n for n, _inst, _frame in self.picks]

    def ref(self, number: int) -> dict | None:
        for n, inst, frame in self.picks:
            if n == number:
                return {"instance": inst, "frame": frame}
        return None

    def tolerance(self, total: int) -> int:
        """How many pictures apart two reads may place the same finding."""
        step = math.ceil(max(1, total) / max(1, len(self.picks)))
        return max(2, 2 * step)


def evenly_spaced(n: int, k: int) -> list[int]:
    """Up to k indices out of range(n), evenly spaced, first and last included."""
    if n <= 0 or k <= 0:
        return []
    if n <= k:
        return list(range(n))
    if k == 1:
        return [n // 2]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def _series_name(desc, position: int) -> str:
    """The series' own description, shorthand spelled out; else its place in the study."""
    return " ".join(airead.expand_shorthand(desc or "").split())[:120] or f"Series {position + 1}"


def plan_read(detail: dict) -> ReadPlan:
    """Which series and pictures one read covers, from store.study_detail().
    Pictures are numbered as the viewer numbers them: instances in order, the
    frames of a multi-frame instance in a row."""
    plan = ReadPlan(series=[], series_total=len(detail.get("series") or []))
    for position, s in enumerate(detail.get("series") or []):
        flat = [(inst["id"], frame) for inst in s.get("instances") or []
                for frame in range(max(1, int(inst.get("frames") or 1)))]
        plan.pictures_total += len(flat)
        name = _series_name(s.get("desc"), position)
        if not flat:
            plan.skipped.append({"series": s["id"], "name": name,
                                 "pictures_total": 0, "reason": "it holds no pictures"})
            continue
        if len(plan.series) >= MAX_SERIES:
            plan.skipped.append({
                "series": s["id"], "name": name, "pictures_total": len(flat),
                "reason": f"one read covers the first {MAX_SERIES} series of a study"})
            continue
        modality = str(s.get("modality") or "OT").upper()
        stack = not (modality in PROJECTION_MODALITIES or len(flat) == 1)
        picks = [(i + 1, *flat[i]) for i in evenly_spaced(len(flat), MAX_PICTURES_PER_SERIES)]
        plan.series.append(SeriesPlan(
            series_id=s["id"], position=position, modality=modality,
            body_part=str(s.get("body_part") or detail.get("body_part") or ""),
            desc=str(s.get("desc") or ""), pictures_total=len(flat), picks=picks,
            stack=stack, long_side=STACK_LONG_SIDE if stack else SINGLE_LONG_SIDE))
    return plan


def series_facts(sp: SeriesPlan, header: dict | None = None) -> dict:
    """What a read is told about a series: what the scanner wrote about it and
    nothing about the person (airead.build_read_prompt)."""
    header = header or {}
    return {
        "modality": sp.modality, "body_part": sp.body_part,
        "desc": sp.desc or header.get("protocol") or "",
        "plane": header.get("plane") or "", "view": header.get("view") or "",
        "laterality": header.get("laterality") or "", "stack": sp.stack,
    }


# ------------------------------------------------------------------ rendering
def _window(imeta: dict, u16, slope: float, intercept: float, invert: bool) -> tuple[float, float]:
    """The window the viewer opens this picture with (the scanner's own when the
    file carried one), unless it leaves the picture blank; then a percentile one.
    A colour picture (rows, cols, 3) keeps its colours: its stored window, else
    the one that shows 0..255 as 0..255."""
    stored = imeta.get("window")
    colour = getattr(u16, "ndim", 2) == 3
    if isinstance(stored, (list, tuple)) and len(stored) == 2:
        try:
            center, width = float(stored[0]), float(stored[1])
        except (TypeError, ValueError):
            center, width = 0.0, 0.0
        if math.isfinite(center) and math.isfinite(width) and width >= 1:
            if colour:
                return center, width
            img = dicom.render_8bit(u16, slope, intercept, center, width, invert=invert)
            flat = float(((img == 0) | (img == 255)).mean())
            if flat < 0.97:
                return center, width
    return (128.0, 256.0) if colour else dicom.auto_window(u16, slope, intercept)


def _decode(user_id: str, ukey, blobs, instance_id: str, frame: int):
    u16, imeta = store.frame_data(user_id, ukey, blobs, instance_id, frame)
    slope = float(imeta.get("slope", 1.0) or 1.0)
    intercept = float(imeta.get("intercept", 0.0) or 0.0)
    invert = dicom.is_monochrome1(imeta.get("photometric", "MONOCHROME2"))
    return u16, imeta, slope, intercept, invert


def _png(user_id: str, ukey, blobs, instance_id: str, frame: int, side: int,
         window: tuple[float, float] | None) -> bytes:
    u16, imeta, slope, intercept, invert = _decode(user_id, ukey, blobs, instance_id, frame)
    center, width = window or _window(imeta, u16, slope, intercept, invert)
    img8 = dicom.render_8bit(u16, slope, intercept, center, width, invert=invert)
    return dicom.encode_png8(img8, max_side=side)


def render_series(user_id: str, ukey, blobs, sp: SeriesPlan,
                  budget: int = REQUEST_PICTURE_BYTES) -> Rendered:
    """The planned pictures of one series as captioned 8-bit windowed PNGs.

    A stack is shown through ONE window (its middle picture's), so brightness
    means the same thing on every slice; separate pictures each get their own.
    When the pictures do not fit `budget` at the planned size the long side
    steps down SIDE_LADDER; if they still do not fit at the smallest size an
    evenly spaced subset is kept (`picks` says which)."""
    picks = list(sp.picks)
    window = None
    if sp.stack and picks:
        _n, inst, frame = picks[len(picks) // 2]
        u16, imeta, slope, intercept, invert = _decode(user_id, ukey, blobs, inst, frame)
        window = _window(imeta, u16, slope, intercept, invert)
    sides = [s for s in SIDE_LADDER if s <= sp.long_side] or [sp.long_side]
    pngs: list[bytes] = []
    side = sides[-1]
    for side in sides:
        pngs, used, fits = [], 0, True
        for _n, inst, frame in picks:
            png = _png(user_id, ukey, blobs, inst, frame, side, window)
            used += len(png)
            if used > budget and side != sides[-1]:
                fits = False              # too big at this size: try the next one down
                break
            pngs.append(png)
        if fits:
            break
    while len(picks) > 1 and sum(len(p) for p in pngs) > budget:
        keep = evenly_spaced(len(picks), max(1, min(len(picks) - 1,
                                                    len(picks) * budget // sum(len(p) for p in pngs))))
        picks = [picks[i] for i in keep]
        pngs = [pngs[i] for i in keep]
    return Rendered(
        pictures=[(f"Picture {n} of {sp.pictures_total}", png) for (n, _i, _f), png in zip(picks, pngs)],
        picks=picks, long_side=side, size=sum(len(p) for p in pngs))


# ================================================================== the threaded read (ERRATA E19)
MAX_PICTURE_TURNS = 5            # picture turns in one conversation
WINDOW_CAP = 16                  # slices of one series shown in one turn
WINDOW_MARGIN = 3                # slices kept either side of the marker's own
LOOK_SHORT_SIDE = 768            # a shown slice's short side (the measured size)
LOOK_LADDER = (768, 640, 512, 384)
LOOK_LONG_SIDE_MAX = 2048        # a very long, narrow slice is held to this
LOCATE_SHORT_SIDE = 256          # the marker search looks at small pictures
LOCATE_MAX_PICTURES = 64         # and at this many of a long series, evenly spaced
LIST_MAX_SERIES = 40             # series the model can choose from
MAX_VIEWS = 24                   # stand-alone pictures shown in one turn
JPEG_QUALITY = 95
# A skin marker (a capsule taped over the area of concern) is an MRI and CT habit.
MARKER_MODALITIES = frozenset({"MR", "CT"})

_EDGE_L, _EDGE_R = r"(?<![A-Z0-9])", r"(?![A-Z0-9])"
_PLANE_WORDS = (("axial", "AX|AXIAL|TRA|TRANS|TRANSVERSE"), ("coronal", "COR|CORONAL"),
                ("sagittal", "SAG|SAGITTAL"))
_POST = re.compile(
    _EDGE_L + r"(?:POST(?![- ]?(?:OP|SURG|TRAUMA|REDUCTION|VOID))|GAD\w*|GD|CE|ENHANCED|ARTERIAL|VENOUS"
    r"|PORTAL|DELAYED)" + _EDGE_R + r"|C\+" + _EDGE_R + r"|\+\s*(?:C|GD|GAD\w*)" + _EDGE_R
    + "|" + _EDGE_L + r"(?:W/?|WITH)\s+(?:IV\s+)?(?:CONTRAST|GAD\w*)" + _EDGE_R)
_PRE = re.compile(_EDGE_L + r"(?:PRE|NON[- ]?CON\w*|UNENHANCED|W/?O|WITHOUT)" + _EDGE_R)
_WEIGHTING = (("STIR", "STIR"), ("FLAIR", "FLAIR"), ("DWI", "DWI|ADC|DIFF"), ("T1", "T1"), ("T2", "T2"),
              ("PD", "PD|PROTON"))
_FAT_SUPPRESSED = re.compile(
    _EDGE_L + r"(?:FS|FAT\s*SAT\w*|FATSAT|SPAIR|SPIR|STIR|WATER|FAT)" + _EDGE_R
    + r"|DIXON[ _-]*(?:W|F)" + _EDGE_R)
_OPPOSED = re.compile(_EDGE_L + r"(?:OPP\w*|OUT)" + _EDGE_R)
_NOT_SEQUENCE = frozenset(
    "AX AXIAL TRA TRANS TRANSVERSE COR CORONAL SAG SAGITTAL POST PRE GAD GADO GADOLINIUM GD CE C "
    "CONTRAST ENHANCED WITH WITHOUT W WO MR MRI CT".split())


def plane_from_description(desc) -> str:
    """The plane a series description names ("SAG T1" -> sagittal), else ""."""
    up = str(desc or "").upper()
    for name, words in _PLANE_WORDS:
        if re.search(_EDGE_L + f"(?:{words})" + _EDGE_R, up):
            return name
    return ""


def contrast_from_description(desc) -> bool | None:
    """True: the description says after contrast; False: it says before or
    without; None: it does not say (or says both)."""
    up = str(desc or "").upper()
    post, pre = bool(_POST.search(up)), bool(_PRE.search(up))
    return None if post == pre else post


def weighting(desc) -> str:
    """The kind of sequence a description names: STIR, FLAIR, DWI, T1, T2, PD or ""."""
    up = str(desc or "").upper()
    for name, words in _WEIGHTING:
        if re.search(_EDGE_L + f"(?:{words})", up):
            return name
    return ""


def _sequence_words(desc) -> set[str]:
    return {w for w in re.findall(r"[A-Z0-9]+", str(desc or "").upper()) if w not in _NOT_SEQUENCE}


@dataclass
class ThreadSeries:
    number: int                        # 1-based place in the study's series list: its name in the conversation
    series_id: str
    modality: str
    body_part: str
    desc: str
    flat: list[tuple[str, int]]        # every picture in viewer order: (instance id, frame)
    stack: bool                        # slices of one volume (True) or separate pictures
    plane: str = ""                    # from the file's orientation, else from the description
    post_contrast: bool = False
    orientation: dict = field(default_factory=dict)   # orient.series_orientation()
    # What the series is, from the file, its description and its pixels
    # (seqfacts.combine); {} until the measuring layer has looked.
    facts: dict = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.flat)

    @property
    def name(self) -> str:
        return _series_name(self.desc, self.number - 1)

    @property
    def weighting(self) -> str:
        return weighting(self.desc)


@dataclass
class ThreadPlan:
    series: list[ThreadSeries]
    skipped: list[dict] = field(default_factory=list)   # {series, name, pictures_total, reason}
    series_total: int = 0
    pictures_total: int = 0

    @property
    def stacks(self) -> list[ThreadSeries]:
        return [s for s in self.series if s.stack]

    def by_number(self, number) -> ThreadSeries | None:
        return next((s for s in self.series if s.number == number), None)


def thread_plan(detail: dict, orientations: dict | None = None) -> ThreadPlan:
    """The series the threaded read can show, from store.study_detail().
    `orientations` maps a series id to what its file says (orient.read_series)."""
    # A series BALM derived itself (a subtraction) is not one the scanner took:
    # it is never listed, shown or counted.
    scanned = [s for s in detail.get("series") or [] if not s.get("derived")]
    plan = ThreadPlan(series=[], series_total=len(scanned))
    for position, s in enumerate(scanned):
        flat = [(inst["id"], frame) for inst in s.get("instances") or []
                for frame in range(max(1, int(inst.get("frames") or 1)))]
        plan.pictures_total += len(flat)
        name = _series_name(s.get("desc"), position)
        if not flat:
            plan.skipped.append({"series": s["id"], "name": name, "pictures_total": 0,
                                 "reason": "it holds no pictures"})
            continue
        if len(plan.series) >= LIST_MAX_SERIES:
            plan.skipped.append({"series": s["id"], "name": name, "pictures_total": len(flat),
                                 "reason": f"one read lists the first {LIST_MAX_SERIES} series of a study"})
            continue
        modality = str(s.get("modality") or "OT").upper()
        facts = dict((orientations or {}).get(s["id"]) or {})
        plan.series.append(ThreadSeries(
            number=position + 1, series_id=s["id"], modality=modality,
            body_part=str(s.get("body_part") or detail.get("body_part") or ""),
            desc=str(s.get("desc") or ""), flat=flat,
            stack=not (modality in PROJECTION_MODALITIES or len(flat) == 1),
            plane=str(facts.get("plane") or "") or plane_from_description(s.get("desc")),
            orientation=facts))
    # A contrast-agent tag counts only when it tells the series of a study apart:
    # some scanners write it on every series once contrast was ordered.
    tagged = [bool(s.orientation.get("contrast")) for s in plan.series]
    telling = any(tagged) and not all(tagged)
    for s in plan.series:
        said = contrast_from_description(s.desc)
        s.post_contrast = said if said is not None else (telling and bool(s.orientation.get("contrast")))
    return plan


def first_series(plan: ThreadPlan) -> ThreadSeries | None:
    """Where the conversation starts: a pre-contrast anatomical series. T1 before
    other kinds, plain before fat-suppressed, in-phase before opposed-phase,
    then sagittal, axial, coronal (the plane order of the study this method was
    measured on), then the study's own order. None when there is no volume."""
    planes = {"sagittal": 0, "axial": 1, "coronal": 2}

    def rank(s: ThreadSeries):
        up = s.desc.upper()
        kind = s.weighting
        return (s.post_contrast, 0 if kind == "T1" else 1 if kind in ("", "PD") else 2,
                bool(_FAT_SUPPRESSED.search(up)), bool(_OPPOSED.search(up)),
                planes.get(s.plane, 3), s.number)
    return min(plan.stacks, key=rank, default=None)


# A before-and-after comparison is like-for-like only when the two series are
# the same kind of picture: the same plane, the same kind of sequence (T1 with
# T1), the same sequence family (Dixon, fat-suppressed or plain) AND, for Dixon,
# the same image type (in-phase, opposed-phase, water or fat), stated by both
# descriptions. An in-phase picture (fat bright) held against a water picture
# (fat dark) makes everything that is not fat look brighter with no contrast
# uptake at all, so a pair whose image types are not known to match is never
# called like-for-like.
_DIXON = re.compile(_EDGE_L + r"(?:M?DIXON|IDEAL|FLEX|WFS)" + _EDGE_R)
_FAT_SAT = re.compile(_EDGE_L + r"(?:FS|FAT\s*SAT\w*|FATSAT|SPAIR|SPIR|STIR|WATER)" + _EDGE_R)
_COMPONENTS = (("in-phase", "IN|INPHASE|IP"), ("opposed-phase", r"OPP\w*|OP|OUT"), ("water", "W|WATER"),
               ("fat", "F|FAT"))


def sequence_family(desc) -> str:
    """"Dixon", "fat-suppressed" or "plain", from a series description."""
    up = str(desc or "").upper()
    if _DIXON.search(up):
        return "Dixon"
    return "fat-suppressed" if _FAT_SAT.search(up) else "plain"


def dixon_component(desc) -> str:
    """Which Dixon image a description names: "in-phase", "opposed-phase",
    "water" or "fat"; "" when it is not a Dixon series or does not say."""
    up = str(desc or "").upper()
    if not _DIXON.search(up):
        return ""
    for name, words in _COMPONENTS:
        if re.search(_EDGE_L + f"(?:{words})" + _EDGE_R, up):
            return name
    return ""


def _same_kind(post: ThreadSeries, s: ThreadSeries) -> bool:
    """A pre-contrast candidate of the same plane and kind of sequence (T1 with
    T1) as a post-contrast series; family and image type are judged separately."""
    if s.number == post.number or s.post_contrast or not s.stack or not post.plane or s.plane != post.plane:
        return False
    kind = post.weighting
    return (s.weighting == kind or (kind == "" and s.weighting == "T1")
            or (kind == "T1" and s.weighting == "" and s.modality != "MR"))


def described(desc) -> dict:
    """What a series description states, for seqfacts.combine: {weighting,
    family, image_type}. `family` only when the description names one: a
    description that says nothing about fat is not a statement that fat is bright."""
    family = sequence_family(desc)
    return {"weighting": weighting(desc), "family": "" if family == "plain" else family,
            "image_type": dixon_component(desc)}


def like_for_like(pre: ThreadSeries, post: ThreadSeries) -> bool:
    """True only when a before/after pair is KNOWN to be the same kind of
    picture: same plane, kind and family, and for Dixon the same stated image type.

    Where the FILE or the description states what both series are
    (`facts["kind"]`, seqfacts), that decides; a series whose sources contradict
    each other is never paired. A kind read off the pixels alone is used for
    BALM's own measurement (threaded._Measuring), not for what the model is
    asked to compare: there the descriptions decide, as before."""
    if pre.facts.get("conflicts") or post.facts.get("conflicts"):
        return False
    written = ("file", "description")
    if (pre.facts.get("kind") and post.facts.get("kind") and pre.facts.get("kind_from") in written
            and post.facts.get("kind_from") in written):
        return (pre.number != post.number and not pre.post_contrast and pre.stack and bool(post.plane)
                and pre.plane == post.plane and pre.facts["kind"] == post.facts["kind"])
    if not _same_kind(post, pre) or sequence_family(pre.desc) != sequence_family(post.desc):
        return False
    if sequence_family(post.desc) != "Dixon":
        return True
    component = dixon_component(post.desc)
    return bool(component) and component == dixon_component(pre.desc)


def matching_pre(plan: ThreadPlan, post: ThreadSeries, shown=()) -> ThreadSeries | None:
    """The pre-contrast series a post-contrast series can be held against
    like-for-like (`like_for_like`). Among several, one already in the
    conversation wins, then the closest description. None when the study has no
    series known to be like-for-like in that plane."""
    words = _sequence_words(post.desc)
    best = None
    for s in plan.stacks:
        if not like_for_like(s, post):
            continue
        other = _sequence_words(s.desc)
        overlap = len(words & other) / max(1, len(words | other))
        key = (s.number not in shown, -overlap, s.number)
        if best is None or key < best[0]:
            best = (key, s)
    return best[1] if best else None


def across_image_types(plan: ThreadPlan, post: ThreadSeries) -> list[ThreadSeries]:
    """Pre-contrast series of the same plane, kind and family as a post-contrast
    series whose image type is not known to match (a Dixon pair where either
    description leaves the image unstated, or they name different ones)."""
    family = sequence_family(post.desc)
    return [s for s in plan.stacks if _same_kind(post, s) and sequence_family(s.desc) == family
            and not like_for_like(s, post)]


def unlike_pre(plan: ThreadPlan, post: ThreadSeries) -> list[ThreadSeries]:
    """Pre-contrast series of the same plane and kind as a post-contrast series
    but of ANOTHER sequence family: a comparison with them is not like-for-like."""
    family = sequence_family(post.desc)
    return [s for s in plan.stacks if _same_kind(post, s) and sequence_family(s.desc) != family]


def true_pair_elsewhere(plan: ThreadPlan, post: ThreadSeries, attempted=(), shown=()):
    """A like-for-like before/after pair in another plane, for a post-contrast
    series that has none in its own: (pre, post2) or None. `attempted`: series
    numbers already tried; a pair whose pre-contrast half is already in the
    conversation (`shown`) is preferred."""
    best = None
    for other in plan.stacks:
        if (not other.post_contrast or other.number == post.number or other.number in attempted
                or other.plane == post.plane or other.weighting != post.weighting):
            continue
        pre = matching_pre(plan, other, shown)
        if pre is None or (pre.number in attempted and pre.number not in shown):
            continue
        key = (pre.number not in shown, other.number)
        if best is None or key < best[0]:
            best = (key, (pre, other))
    return best[1] if best else None


def post_siblings(plan: ThreadPlan, post: ThreadSeries) -> list[ThreadSeries]:
    """Other post-contrast Dixon series of the same plane and kind: with `post`
    they are image types (in-phase, opposed-phase, water, fat) of ONE acquisition."""
    if not post.post_contrast or sequence_family(post.desc) != "Dixon":
        return []
    return [s for s in plan.stacks if s.number != post.number and s.post_contrast and s.plane == post.plane
            and s.plane and s.weighting == post.weighting and sequence_family(s.desc) == "Dixon"]


# ------------------------------------------------------------------ which slices
def locate_numbers(total: int) -> tuple[list[int], int]:
    """(picture numbers the marker search looks at, how far apart they are)."""
    numbers = [i + 1 for i in evenly_spaced(total, LOCATE_MAX_PICTURES)]
    return numbers, max(1, math.ceil(total / max(1, len(numbers))))


def even_window(total: int) -> list[int]:
    """Slices spread evenly across a series, when there is no marker to centre on."""
    return [i + 1 for i in evenly_spaced(total, WINDOW_CAP)]


def marker_run(reported, numbers: list[int]) -> list[int]:
    """The marker's pictures: the longest run among the picture numbers the model
    reported, of those it was shown. One missed picture inside a run is allowed."""
    shown = sorted(set(numbers))
    place = {n: i for i, n in enumerate(shown)}
    hits = sorted({place[n] for n in reported or [] if n in place})
    if not hits:
        return []
    runs, cur = [], [hits[0]]
    for i in hits[1:]:
        if i - cur[-1] <= 2:
            cur.append(i)
        else:
            runs.append(cur)
            cur = [i]
    runs.append(cur)
    return [shown[i] for i in max(runs, key=len)]


def marker_window(marker: list[int], total: int, step: int = 1) -> list[int]:
    """The slices to show around a skin marker seen on pictures `marker` of a
    series of `total`: the marker's own slices and WINDOW_MARGIN either side, at
    most WINDOW_CAP. A marker in the outer third of the stack sits where the
    slices run parallel to the skin, so the tissue under it lies deeper in the
    stack: the window then runs from the marker's end inwards, up to the cap.
    `step`: how far apart the pictures of the marker search were."""
    lo, hi = min(marker), max(marker)
    margin = max(WINDOW_MARGIN, step)
    a, b = max(1, lo - margin), min(total, hi + margin)
    where = ((lo + hi) / 2 - 0.5) / max(1, total)
    if where < 1 / 3:
        b = min(total, max(b, a + WINDOW_CAP - 1))
    elif where > 2 / 3:
        a = max(1, min(a, b - WINDOW_CAP + 1))
    if b - a + 1 <= WINDOW_CAP:
        return list(range(a, b + 1))
    if step == 1:
        a = int(max(1, min(total - WINDOW_CAP + 1, round((lo + hi) / 2 - WINDOW_CAP / 2 + 0.5))))
        return list(range(a, a + WINDOW_CAP))
    return [a + i for i in evenly_spaced(b - a + 1, WINDOW_CAP)]


# ------------------------------------------------------------------ the pictures of a turn
@dataclass
class Shown:
    pictures: list[tuple[str, bytes]]            # (caption, picture) in order — what goes to the model
    picks: list[tuple[int, int, str, int]]       # (series number, picture number, instance id, frame)
    side: int                                    # the short side (slices) or long side (views) they went at
    size: int

    def numbers(self, series_number: int) -> list[int]:
        return [n for sn, n, _inst, _frame in self.picks if sn == series_number]

    def refs(self, series_number: int) -> dict[int, dict]:
        return {n: {"instance": inst, "frame": frame}
                for sn, n, inst, frame in self.picks if sn == series_number}


def _jpeg(img8, short_side: int, enlarge: bool) -> bytes:
    """An 8-bit picture as JPEG with its short side at `short_side`: a smaller
    one is enlarged only when `enlarge`; a bigger one is always brought down."""
    from PIL import Image

    img = Image.fromarray(np.ascontiguousarray(img8))
    scale = short_side / max(1, min(img.width, img.height))
    if scale > 1 and not enlarge:
        scale = 1.0
    scale = min(scale, LOOK_LONG_SIDE_MAX / max(1, max(img.width, img.height)))
    if abs(scale - 1.0) > 1e-9:
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                         Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue()


def _thin(picks: list, blobs_: list[bytes], budget: int) -> tuple[list, list[bytes]]:
    while len(picks) > 1 and sum(len(b) for b in blobs_) > budget:
        keep = evenly_spaced(len(picks), max(1, min(len(picks) - 1,
                                                    len(picks) * budget // sum(len(b) for b in blobs_))))
        picks = [picks[i] for i in keep]
        blobs_ = [blobs_[i] for i in keep]
    return picks, blobs_


def render_slices(user_id: str, ukey, blobs, ts: ThreadSeries, numbers: list[int], *,
                  short_side: int = LOOK_SHORT_SIDE, enlarge: bool = True,
                  budget: int = REQUEST_PICTURE_BYTES, caption=None) -> Shown:
    """Slices `numbers` of one volume as captioned JPEGs, all through ONE window
    (the middle slice's), so brightness means the same on every slice. When they
    do not fit `budget` the short side steps down LOOK_LADDER, then slices are
    thinned evenly (`picks` says which went)."""
    picks = [(ts.number, n, *ts.flat[n - 1]) for n in numbers]
    _sn, _n, inst, frame = picks[len(picks) // 2]
    u16, imeta, slope, intercept, invert = _decode(user_id, ukey, blobs, inst, frame)
    center, width = _window(imeta, u16, slope, intercept, invert)
    frames = []
    for _sn, _n, inst, frame in picks:
        u16, _imeta, slope, intercept, invert = _decode(user_id, ukey, blobs, inst, frame)
        frames.append(dicom.render_8bit(u16, slope, intercept, center, width, invert=invert))
    sides = [s for s in LOOK_LADDER if s <= short_side] or [short_side]
    side, jpgs = sides[-1], []
    for side in sides:
        jpgs = [_jpeg(f, side, enlarge) for f in frames]
        if sum(len(j) for j in jpgs) <= budget:
            break
    picks, jpgs = _thin(picks, jpgs, budget)
    caption = caption or (lambda n: f"Series {ts.number}, picture {n} of {ts.total}")
    return Shown(pictures=[(caption(n), jpg) for (_sn, n, _i, _f), jpg in zip(picks, jpgs)],
                 picks=picks, side=side, size=sum(len(j) for j in jpgs))


def render_views(user_id: str, ukey, blobs, views: list[tuple[ThreadSeries, int]],
                 budget: int = REQUEST_PICTURE_BYTES) -> Shown:
    """Pictures that stand on their own (X-ray views), each through its own
    window, as PNG at a long side of at most SINGLE_LONG_SIDE and never
    enlarged. When they do not fit `budget` the long side steps down
    SIDE_LADDER, then views are thinned evenly."""
    picks = [(ts.number, n, *ts.flat[n - 1]) for ts, n in views]
    totals = {ts.number: ts.total for ts, _n in views}
    side, pngs = SIDE_LADDER[-1], []
    for side in SIDE_LADDER:
        pngs = [_png(user_id, ukey, blobs, inst, frame, side, None) for _sn, _n, inst, frame in picks]
        if sum(len(p) for p in pngs) <= budget:
            break
    picks, pngs = _thin(picks, pngs, budget)
    return Shown(pictures=[(f"Series {sn}, picture {n} of {totals[sn]}", png)
                           for (sn, n, _i, _f), png in zip(picks, pngs)],
                 picks=picks, side=side, size=sum(len(p) for p in pngs))
