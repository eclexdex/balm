"""Which way the pictures face, from the scan file and never from the model
(ERRATA E19).

On a real study the vision model could not tell left from right, or the back
of a ankle from the palm side, in any run. So directions are worked out here
from the DICOM header and stated to the model and on the page as file facts:
which edge of a picture is toward the patient's left, front or head, which way
the picture numbers run, and which side of the body was examined. A file that
does not carry them (pictures wrapped from a JPG export) yields nothing, and
the read is then told not to name sides at all.

The directions are those of the body in the scanner (DICOM's patient axes). The
file does not record how a limb was turned, so they are never translated into
thumb side / little-finger side or palm / back.

The header is read from the stored original through the lane's own reader
(`dicom.dcmread`), which bounds deflated and compressed files before pydicom
unpacks them.
"""
from __future__ import annotations

from balm.core import db as db_mod

from . import dicom

# DICOM patient axes (LPS): +x is the patient's left, +y the back, +z the head.
_AXES = (("R", "L"), ("A", "P"), ("F", "H"))
_PLANES = ("sagittal", "coronal", "axial")      # by the axis the slice normal runs along
TOWARD = {
    "L": "the patient's left", "R": "the patient's right",
    "A": "the front of the body", "P": "the back of the body",
    "H": "the head", "F": "the feet",
}
_SIDES = {"L": "left", "R": "right", "B": "both sides"}
STRAIGHT = 0.9          # a direction this close to one axis is said without "mostly"


def _floats(value, count: int) -> list[float] | None:
    try:
        out = [float(x) for x in value]
    except (TypeError, ValueError):
        return None
    return out if len(out) == count and all(x == x and abs(x) != float("inf") for x in out) else None


def _letter(vec) -> tuple[str, bool] | None:
    """The patient direction a vector points along: (letter, straight)."""
    mags = [abs(c) for c in vec]
    top = max(mags)
    norm = sum(c * c for c in vec) ** 0.5
    if norm < 1e-6:
        return None
    axis = mags.index(top)
    return _AXES[axis][1 if vec[axis] > 0 else 0], top / norm >= STRAIGHT


def _text(ds, tag: str) -> str:
    try:
        value = ds.get(tag)
    except Exception:  # noqa: BLE001 — one malformed element is skipped
        return ""
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = "\\".join(str(v) for v in value)
        except TypeError:
            value = str(value)
    return " ".join(str(value).split())


def header(data: bytes) -> dict:
    """Orientation facts of one DICOM file: {iop, ipp, edges, laterality,
    contrast, plane}, each present only when the header carries it. Never raises."""
    try:
        ds = dicom.dcmread(data, force=True, stop_before_pixels=True)
    except Exception:  # noqa: BLE001 — a header that cannot be read says nothing
        return {}
    out: dict = {}
    try:
        iop = _floats(ds.get("ImageOrientationPatient"), 6)
        ipp = _floats(ds.get("ImagePositionPatient"), 3)
    except Exception:  # noqa: BLE001
        iop = ipp = None
    if iop:
        row, col = iop[:3], iop[3:]
        normal = [row[1] * col[2] - row[2] * col[1], row[2] * col[0] - row[0] * col[2],
                  row[0] * col[1] - row[1] * col[0]]
        right, bottom, through = _letter(row), _letter(col), _letter(normal)
        if right and bottom and through:
            out["iop"] = iop
            out["normal"] = normal
            out["edges"] = {"right": right[0], "bottom": bottom[0],
                            "straight": bool(right[1] and bottom[1])}
            mags = [abs(c) for c in normal]
            name = _PLANES[mags.index(max(mags))]
            out["plane"] = name if through[1] else f"oblique, closest to {name}"
    if ipp:
        out["ipp"] = ipp
    if "edges" not in out:
        # Projection pictures carry the two edge directions as letters instead.
        letters = [p.strip().upper() for p in _text(ds, "PatientOrientation").split("\\")]
        if len(letters) == 2 and all(p and p[0] in TOWARD for p in letters):
            out["edges"] = {"right": letters[0][0], "bottom": letters[1][0],
                            "straight": all(len(p) == 1 for p in letters)}
    for tag in ("ImageLaterality", "Laterality", "FrameLaterality"):
        side = _SIDES.get(_text(ds, tag).upper())
        if side:
            out["laterality"] = side
            break
    if _text(ds, "ContrastBolusAgent"):
        out["contrast"] = True
        start = _seconds(_text(ds, "ContrastBolusStartTime"))
        if start is not None:
            out["contrast_start"] = start
    for tag in ("AcquisitionTime", "ContentTime", "SeriesTime"):
        taken = _seconds(_text(ds, tag))
        if taken is not None:
            out["acquired"] = taken
            break
    # What kind of picture the file says this is (seqfacts.from_header reads it).
    sequence = {}
    for key, tag in (("scanning", "ScanningSequence"), ("variant", "SequenceVariant"), ("options", "ScanOptions"),
                     ("image_type", "ImageType"), ("name", "SequenceName")):
        words = [w for w in _text(ds, tag).upper().split("\\") if w]
        if words:
            sequence[key] = words
    for key, tag in (("te", "EchoTime"), ("tr", "RepetitionTime"), ("ti", "InversionTime")):
        number = _number(_text(ds, tag))
        if number is not None and number > 0:
            sequence[key] = number
    if sequence:
        out["sequence"] = sequence
    spacing = [_number(x) for x in _text(ds, "PixelSpacing").split("\\")]
    if len(spacing) == 2 and all(x is not None and x > 0 for x in spacing):
        out["spacing"] = spacing
    return out


def _number(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _seconds(text: str) -> float | None:
    """A DICOM time (HHMMSS.FFFFFF) as seconds into the day."""
    digits = text.strip().replace(":", "")
    if len(digits) < 6 or not digits[:6].isdigit():
        return None
    hours, minutes = int(digits[0:2]), int(digits[2:4])
    seconds = _number(digits[4:])
    if hours > 23 or minutes > 59 or seconds is None or not 0 <= seconds < 61:
        return None
    return hours * 3600 + minutes * 60 + seconds


def instance_header(user_id: str, blobs, instance_id: str) -> dict:
    """header() of one of the person's stored instances; {} when it cannot be read."""
    row = db_mod.get_db().execute(
        "SELECT dicom_blob FROM imaging_instances WHERE user_id=? AND id=?",
        (user_id, instance_id)).fetchone()
    if row is None:
        return {}
    try:
        return header(blobs.get(user_id, row["dicom_blob"]))
    except Exception:  # noqa: BLE001 — a missing original says nothing
        return {}


def series_orientation(first: dict, last: dict | None = None, count: int = 0) -> dict:
    """What the file says about one series, from the headers of its first and
    last picture: {known, plane, right, bottom, increasing, straight, laterality,
    contrast, text, file, geometry}. `text` is the sentence for the model and
    the page; "" when the file does not say which way the pictures face.
    `file`: what the file says the series is (seqfacts.from_header). `geometry`:
    where its slices lie ({row, col, normal, first, step, spacing}, in
    millimetres, `step` from one picture to the next along `normal`) when the
    file gives orientation, the positions of the first and last of `count`
    pictures and the pixel size; else None."""
    from . import seqfacts  # noqa: PLC0415

    first = first or {}
    out = {"known": False, "plane": first.get("plane") or "", "right": "", "bottom": "",
           "increasing": "", "straight": True, "laterality": first.get("laterality") or "",
           "contrast": bool(first.get("contrast")), "text": "", "file": seqfacts.from_header(first),
           "geometry": None}
    if (count > 1 and last and first.get("iop") and first.get("ipp") and last.get("ipp") and first.get("normal")
            and first.get("spacing")):
        normal = first["normal"]
        size = sum(c * c for c in normal) ** 0.5
        if size > 1e-6:
            unit = [c / size for c in normal]
            along = sum((b - a) * n for a, b, n in zip(first["ipp"], last["ipp"], unit))
            if abs(along) > 1e-3:
                out["geometry"] = {"row": first["iop"][:3], "col": first["iop"][3:], "normal": unit,
                                   "first": first["ipp"], "step": along / (count - 1),
                                   "spacing": first["spacing"]}
    edges = first.get("edges")
    if not edges:
        return out
    out.update(known=True, right=edges["right"], bottom=edges["bottom"], straight=bool(edges["straight"]))
    if last and first.get("ipp") and last.get("ipp") and first.get("normal"):
        step = [b - a for a, b in zip(first["ipp"], last["ipp"])]
        along = sum(s * n for s, n in zip(step, first["normal"]))
        if abs(along) > 1e-3:
            run = _letter([n * (1 if along > 0 else -1) for n in first["normal"]])
            if run:
                out["increasing"] = run[0]
    mostly = "" if out["straight"] else "mostly "
    parts = [f"the right edge of each picture is {mostly}toward {TOWARD[out['right']]}",
             f"the bottom edge is {mostly}toward {TOWARD[out['bottom']]}"]
    if out["increasing"]:
        parts.append(f"higher picture numbers are toward {TOWARD[out['increasing']]}")
    out["text"] = "; ".join(parts)
    return out


def read_series(user_id: str, blobs, flat: list[tuple[str, int]]) -> dict:
    """series_orientation() of a stored series; `flat` is its pictures in
    viewer order as (instance id, frame)."""
    if not flat:
        return series_orientation({})
    first = instance_header(user_id, blobs, flat[0][0])
    last = instance_header(user_id, blobs, flat[-1][0]) if flat[-1][0] != flat[0][0] else None
    # Positions are trusted only when each picture is a file of its own.
    single = len({inst for inst, _frame in flat}) == len(flat)
    return series_orientation(first, last, len(flat) if single else 0)
