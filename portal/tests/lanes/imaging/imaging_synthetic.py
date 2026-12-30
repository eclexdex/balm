"""Synthetic DICOM fixtures (SYNTHETIC DATA ONLY — every patient and pixel is
invented here). Generates small pydicom datasets: MR, CT, CR MONOCHROME1,
US multi-frame, signed CT."""
from __future__ import annotations

import io

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid


def _file_meta(sop_class: str, sop_instance: str) -> FileMetaDataset:
    fm = FileMetaDataset()
    fm.MediaStorageSOPClassUID = sop_class
    fm.MediaStorageSOPInstanceUID = sop_instance
    fm.TransferSyntaxUID = ExplicitVRLittleEndian
    return fm


def _base(modality: str, study_uid: str, series_uid: str, sop_uid: str,
          rows: int, cols: int, *, study_date: str = "20260301",
          body_part: str = "CHEST", series_desc: str = "Synthetic series",
          study_desc: str = "Synthetic study", patient_id: str = "SYN-001",
          series_number: int = 1, instance_number: int = 1,
          photometric: str = "MONOCHROME2", bits: int = 16, signed: bool = False,
          slope: float = 1.0, intercept: float = 0.0,
          window: tuple[float, float] | None = None,
          pixel_spacing: tuple[float, float] = (0.7, 0.7),
          frame_time_ms: float | None = None, frames: int = 1,
          sop_class: str = "1.2.840.10008.5.1.4.1.1.7", number_of_frames=None,
          ) -> Dataset:
    ds = Dataset()
    ds.file_meta = _file_meta(sop_class, sop_uid)
    ds.SOPClassUID = sop_class
    ds.SOPInstanceUID = sop_uid
    ds.StudyInstanceUID = study_uid
    ds.SeriesInstanceUID = series_uid
    ds.Modality = modality
    ds.StudyDate = study_date
    ds.SeriesDate = study_date
    ds.BodyPartExamined = body_part
    ds.StudyDescription = study_desc
    ds.SeriesDescription = series_desc
    ds.PatientName = "SYNTHETIC^PATIENT"
    ds.PatientID = patient_id
    ds.PatientBirthDate = ""
    ds.InstitutionName = "BALM Synthetic Hospital"
    ds.SeriesNumber = series_number
    ds.InstanceNumber = instance_number
    ds.Rows = rows
    ds.Columns = cols
    ds.PhotometricInterpretation = photometric
    ds.SamplesPerPixel = 1
    ds.BitsAllocated = bits
    ds.BitsStored = bits
    ds.HighBit = bits - 1
    ds.PixelRepresentation = 1 if signed else 0
    if frames > 1 or number_of_frames:
        ds.NumberOfFrames = number_of_frames if number_of_frames is not None else frames
    if frame_time_ms is not None:
        ds.FrameTime = frame_time_ms
        ds.RecommendedDisplayFrameRate = int(round(1000.0 / frame_time_ms))
    if slope != 1.0 or intercept != 0.0:
        ds.RescaleSlope = slope
        ds.RescaleIntercept = intercept
        ds.RescaleType = "SYNTHETIC"
    if window is not None:
        ds.WindowCenter = window[0]
        ds.WindowWidth = window[1]
    if pixel_spacing is not None:
        ds.PixelSpacing = [pixel_spacing[0], pixel_spacing[1]]
    return ds


def _encode(ds: Dataset, arr: np.ndarray) -> bytes:
    ds.PixelData = arr.tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def _phantom(rows: int, cols: int, slice_i: int = 0, base: float = 100.0,
             lesion: bool = True) -> np.ndarray:
    yy, xx = np.mgrid[0:rows, 0:cols]
    cx, cy = cols / 2, rows / 2
    r = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    img = np.full((rows, cols), base, dtype=np.float64)
    img[r > min(rows, cols) * 0.45] = 0.0                    # "air" rim
    img[r < min(rows, cols) * 0.30] = base * 1.4             # "tissue" core
    if lesion:
        lx, ly = cx + min(rows, cols) * 0.12, cy - min(rows, cols) * 0.10
        img[(xx - lx) ** 2 + (yy - ly) ** 2 < (min(rows, cols) * 0.08) ** 2] = \
            base * 2.2 + slice_i                             # "lesion"
    return img


def make_ct(study_uid=None, series_uid=None, slices: int = 3, rows: int = 48,
            cols: int = 48, signed: bool = False, slope: float = 1.0,
            intercept: float = -1024.0, window: tuple = (40, 400),
            series_number: int = 1, study_date: str = "20260301",
            patient_id: str = "SYN-CT") -> list[bytes]:
    """CT volume: HU-like values stored unsigned (HU = stored + intercept)."""
    study_uid = study_uid or generate_uid(prefix="2.25.3000.")
    series_uid = series_uid or generate_uid(prefix="2.25.3100.")
    out = []
    for i in range(slices):
        hu = _phantom(rows, cols, slice_i=i, base=40.0, lesion=True)
        if signed:
            # stored values straddle zero (PixelRepresentation=1, no rescale)
            stored = np.clip(hu - 60.0, -2048, 3071).astype(np.int16)
            slope_use, intercept_use, signed_use = slope, 0.0, True
        else:
            stored = np.clip(hu - intercept, 0, 4095).astype(np.uint16)
            slope_use, intercept_use, signed_use = slope, intercept, False
        ds = _base("CT", study_uid, series_uid,
                   generate_uid(prefix="2.25.3200."), rows, cols,
                   study_date=study_date, body_part="CHEST",
                   series_desc="Synthetic CT chest",
                   study_desc="Synthetic CT screening", patient_id=patient_id,
                   series_number=series_number, instance_number=i + 1,
                   photometric="MONOCHROME2", bits=16, signed=signed_use,
                   slope=slope_use, intercept=intercept_use, window=window,
                   sop_class="1.2.840.10008.5.1.4.1.1.2")
        out.append(_encode(ds, stored))
    return out


def make_mr(study_uid=None, series_uid=None, slices: int = 2, rows: int = 40,
            cols: int = 40, series_number: int = 2,
            study_date: str = "20260410") -> list[bytes]:
    """MR: unsigned signal values, no rescale."""
    study_uid = study_uid or generate_uid(prefix="2.25.3300.")
    series_uid = series_uid or generate_uid(prefix="2.25.3400.")
    out = []
    for i in range(slices):
        sig = _phantom(rows, cols, slice_i=i, base=600.0)
        stored = np.clip(sig, 0, 4095).astype(np.uint16)
        ds = _base("MR", study_uid, series_uid,
                   generate_uid(prefix="2.25.3500."), rows, cols,
                   study_date=study_date, body_part="HEAD",
                   series_desc="Synthetic MR head",
                   study_desc="Synthetic MR brain", patient_id="SYN-MR",
                   series_number=series_number, instance_number=i + 1,
                   bits=16, window=(400, 800),
                   sop_class="1.2.840.10008.5.1.4.1.1.4")
        out.append(_encode(ds, stored))
    return out


def make_cr_monochrome1(study_uid=None, rows: int = 64, cols: int = 48,
                        study_date: str = "20260120") -> list[bytes]:
    """CR with MONOCHROME1 photometric (white = 0) and 8-bit pixels."""
    study_uid = study_uid or generate_uid(prefix="2.25.3600.")
    img = _phantom(rows, cols, base=140.0)
    stored = np.clip(255 - img, 0, 255).astype(np.uint8)  # inverted at source
    ds = _base("CR", study_uid, generate_uid(prefix="2.25.3700."),
               generate_uid(prefix="2.25.3800."), rows, cols,
               study_date=study_date, body_part="CHEST",
               series_desc="Synthetic CR chest (MONOCHROME1)",
               study_desc="Synthetic CR chest", patient_id="SYN-CR",
               photometric="MONOCHROME1", bits=8, window=(128, 256),
               sop_class="1.2.840.10008.5.1.4.1.1.1")
    return [_encode(ds, stored)]


def make_us_multiframe(study_uid=None, frames: int = 5, rows: int = 32,
                       cols: int = 40, frame_time_ms: float = 40.0,
                       study_date: str = "20260505") -> list[bytes]:
    """US multi-frame cine loop (NumberOfFrames > 1, FrameTime set)."""
    study_uid = study_uid or generate_uid(prefix="2.25.3900.")
    yy, xx = np.mgrid[0:rows, 0:cols]
    stack = np.zeros((frames, rows, cols), dtype=np.uint8)
    for f in range(frames):
        phase = (f / max(frames, 1)) * 2 * np.pi  # full cycle so f=0 != f=last
        fan = (np.abs(xx - cols / 2) < cols * 0.30) & (yy > rows * 0.15)
        base = np.where(fan, 60 + 30 * np.sin(phase), 5)
        cyst = ((xx - cols * 0.45) ** 2 + (yy - rows * 0.55) ** 2
                < (rows * 0.16 * (1 + 0.2 * np.sin(phase))) ** 2)
        stack[f] = np.clip(np.where(cyst, 200, base), 0, 255).astype(np.uint8)
    ds = _base("US", study_uid, generate_uid(prefix="2.25.4000."),
               generate_uid(prefix="2.25.4100."), rows, cols,
               study_date=study_date, body_part="ABDOMEN",
               series_desc="Synthetic US cine loop",
               study_desc="Synthetic US abdomen", patient_id="SYN-US",
               photometric="MONOCHROME2", bits=8, frames=frames,
               frame_time_ms=frame_time_ms, pixel_spacing=(0.4, 0.4),
               sop_class="1.2.840.10008.5.1.4.1.1.6.1")
    return [_encode(ds, stack)]


def make_signed_ct(study_uid=None, rows: int = 32, cols: int = 32,
                   study_date: str = "20260615") -> list[bytes]:
    """CT with PixelRepresentation=1 (signed stored values)."""
    return make_ct(study_uid=study_uid, slices=1, rows=rows, cols=cols,
                   signed=True, slope=1.0, intercept=0.0, window=(40, 400),
                   study_date=study_date, patient_id="SYN-CTS")


def make_jpeg_fake(data: bytes = b"not really a dicom") -> bytes:
    """Valid DICOM claiming a JPEG transfer syntax (no pixel decode attempted:
    the syntax check must refuse it first)."""
    ds = _base("CT", generate_uid(prefix="2.25.4200."),
               generate_uid(prefix="2.25.4300."),
               generate_uid(prefix="2.25.4400."), 8, 8)
    from pydicom.uid import JPEGBaseline8Bit
    ds.file_meta.TransferSyntaxUID = JPEGBaseline8Bit
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def make_zip(files: list[tuple[str, bytes]]) -> bytes:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files:
            zf.writestr(name, data)
    return buf.getvalue()


def make_zip_bomb(entries: int = 1, size: int = 8 * 1024 * 1024) -> bytes:
    """A high-ratio bomb: `entries` zero-filled members of `size` bytes."""
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(entries):
            zf.writestr(f"bomb-{i}.dcm", b"\x00" * size)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Compressed and colour pictures (synthetic pixels compressed here with the
# encoders the project already has: Pillow for JPEG and JPEG 2000, pydicom for
# RLE). Each maker returns (file bytes, the source frames) so a test can hold
# the decoded picture against what went in.
JPEG_BASELINE = "1.2.840.10008.1.2.4.50"
JPEG_EXTENDED = "1.2.840.10008.1.2.4.51"
JPEG_LOSSLESS = "1.2.840.10008.1.2.4.57"
JPEG_LOSSLESS_SV1 = "1.2.840.10008.1.2.4.70"
JPEG_LS_LOSSLESS = "1.2.840.10008.1.2.4.80"
JPEG_LS_NEAR = "1.2.840.10008.1.2.4.81"
JPEG_2000_LOSSLESS = "1.2.840.10008.1.2.4.90"
JPEG_2000 = "1.2.840.10008.1.2.4.91"
RLE_LOSSLESS = "1.2.840.10008.1.2.5"
US_MULTIFRAME_SOP = "1.2.840.10008.5.1.4.1.1.3.1"
RED, GREEN, BLUE = (215, 35, 30), (30, 190, 50), (35, 45, 215)


def grey_frames(frames: int = 1, rows: int = 48, cols: int = 64, top: int = 255) -> np.ndarray:
    """(frames, rows, cols) smooth grey pictures; every frame differs."""
    yy, xx = np.mgrid[0:rows, 0:cols]
    out = np.zeros((frames, rows, cols), dtype=np.uint16 if top > 255 else np.uint8)
    for f in range(frames):
        wave = 0.5 + 0.5 * np.sin((xx + 5 * f) / cols * 2 * np.pi) * np.cos(yy / rows * np.pi)
        out[f] = np.clip(top * (0.15 + 0.7 * wave), 0, top).astype(out.dtype)
    return out


def colour_frames(frames: int = 1, rows: int = 48, cols: int = 64) -> np.ndarray:
    """(frames, rows, cols, 3) RGB: a soft grey background with a red, a green
    and a blue block (so a channel swap or a missed YCbCr conversion shows).
    The blocks sit on 16-pixel boundaries to survive chroma subsampling; the
    background brightness changes from frame to frame."""
    yy, xx = np.mgrid[0:rows, 0:cols]
    out = np.zeros((frames, rows, cols, 3), dtype=np.uint8)
    for f in range(frames):
        shade = 70 + 60 * xx / cols + 6 * f
        for c in range(3):
            out[f, :, :, c] = np.clip(shade, 0, 255)
        out[f, 0:16, 0:16] = RED
        out[f, 0:16, 16:32] = GREEN
        out[f, 16:32, 0:16] = BLUE
    return out


def block_colours(rgb: np.ndarray) -> tuple[tuple, tuple, tuple]:
    """Mean colour at the middle of the red, green and blue blocks of one frame."""
    def mid(r0, c0):
        return tuple(int(round(v)) for v in rgb[r0 + 5:r0 + 11, c0 + 5:c0 + 11].reshape(-1, 3).mean(axis=0))
    return mid(0, 0), mid(0, 16), mid(16, 0)


def _pil_bytes(frame: np.ndarray, fmt: str, **kw) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(frame)).save(buf, fmt, **kw)
    return buf.getvalue()


def _image_dataset(source: np.ndarray, photometric: str, *, modality: str = "US",
                   frame_time_ms: float | None = 40.0, study_uid=None, series_uid=None,
                   sop_uid=None, window=None, series_desc: str = "Synthetic compressed series",
                   signed: bool = False, sop_class: str = US_MULTIFRAME_SOP) -> Dataset:
    colour = source.ndim == 4
    frames, rows, cols = source.shape[:3]
    bits = source.dtype.itemsize * 8
    ds = _base(modality, study_uid or generate_uid(prefix="2.25.5000."),
               series_uid or generate_uid(prefix="2.25.5100."),
               sop_uid or generate_uid(prefix="2.25.5200."), rows, cols,
               study_date="20260712", body_part="ABDOMEN", series_desc=series_desc,
               study_desc="Synthetic compressed study", patient_id="SYN-CMP",
               photometric=photometric, bits=bits, signed=signed, frames=frames,
               frame_time_ms=frame_time_ms if frames > 1 else None,
               pixel_spacing=(0.4, 0.4), window=window, sop_class=sop_class)
    if colour:
        ds.SamplesPerPixel = 3
        ds.PlanarConfiguration = 0
    return ds


def _save(ds: Dataset) -> bytes:
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def make_compressed(ts: str, *, colour: bool = False, frames: int = 1, rows: int = 48,
                    cols: int = 64, bits: int = 8, photometric: str | None = None,
                    bot: bool = True, stream: str | None = None, **kw) -> tuple[bytes, np.ndarray]:
    """One instance in a compressed transfer syntax.

    JPEG (…4.50 / …4.51): `photometric` picks how colour is stored — "YBR_FULL_422"
    (4:2:2, the usual ultrasound form), "YBR_FULL" (4:4:4) or "RGB" (the stream
    holds RGB and carries an Adobe marker). `stream="ycbcr"` with photometric
    "RGB" makes the mislabelled file seen in the wild: a YCbCr stream that the
    header calls RGB.
    JPEG 2000 (…4.90 lossless, …4.91 lossy): "RGB", or "YBR_RCT" / "YBR_ICT"
    for the colour transform.
    RLE (…1.2.5): lossless, grey 8/16-bit or RGB.
    `bot=False` leaves the basic offset table empty, as most scanners do.
    """
    from pydicom.encaps import encapsulate

    source = colour_frames(frames, rows, cols) if colour else \
        grey_frames(frames, rows, cols, top=255 if bits == 8 else 4000)
    if ts == RLE_LOSSLESS:
        ds = _image_dataset(source, photometric or ("RGB" if colour else "MONOCHROME2"), **kw)
        ds.PixelData = source.tobytes()
        ds.compress(RLE_LOSSLESS, encoding_plugin="pydicom")
        return _save(ds), source
    if ts in (JPEG_BASELINE, JPEG_EXTENDED):
        photometric = photometric or ("YBR_FULL_422" if colour else "MONOCHROME2")
        opts: dict = {"quality": 95}
        if colour:
            if photometric == "RGB" and stream != "ycbcr":
                opts["keep_rgb"] = True
            else:
                opts["subsampling"] = 0 if photometric == "YBR_FULL" else 1
        encoded = [_pil_bytes(f, "JPEG", **opts) for f in source]
    elif ts in (JPEG_2000_LOSSLESS, JPEG_2000):
        photometric = photometric or ("RGB" if colour else "MONOCHROME2")
        opts = {"no_jp2": True, "irreversible": ts == JPEG_2000}
        if ts == JPEG_2000:
            opts.update(quality_mode="dB", quality_layers=[48])
        if colour and photometric in ("YBR_RCT", "YBR_ICT"):
            opts["mct"] = 1
        encoded = [_pil_bytes(f, "JPEG2000", **opts) for f in source]
    else:
        raise ValueError(f"no synthetic encoder for {ts}")
    ds = _image_dataset(source, photometric, **kw)
    ds.file_meta.TransferSyntaxUID = ts
    ds.PixelData = encapsulate(encoded, has_bot=bot)
    ds["PixelData"].is_undefined_length = True
    if ts in (JPEG_BASELINE, JPEG_EXTENDED, JPEG_2000):
        ds.LossyImageCompression = "01"
    return _save(ds), source


def make_colour_native(photometric: str = "RGB", *, frames: int = 1, rows: int = 48,
                       cols: int = 64, planar: int = 0, **kw) -> tuple[bytes, np.ndarray]:
    """Uncompressed colour: "RGB" (colour-by-pixel or, planar=1, colour-by-plane)
    or "YBR_FULL" (the same picture stored as full-range YCbCr)."""
    from PIL import Image

    source = colour_frames(frames, rows, cols)
    stored = source
    if photometric == "YBR_FULL":
        stored = np.stack([np.asarray(Image.fromarray(f, "RGB").convert("YCbCr")) for f in source])
    ds = _image_dataset(source, photometric, **kw)
    if planar:
        ds.PlanarConfiguration = 1
        stored = np.moveaxis(stored, 3, 1)       # frames, samples, rows, cols
    ds.PixelData = np.ascontiguousarray(stored).tobytes()
    return _save(ds), source


def make_palette(rows: int = 32, cols: int = 32) -> tuple[bytes, np.ndarray]:
    """PALETTE COLOR: 8-bit indices into a 256-entry 16-bit palette. Returns the
    file and the RGB picture the palette spells out."""
    yy, xx = np.mgrid[0:rows, 0:cols]
    index = ((xx * 7 + yy * 3) % 256).astype(np.uint8)
    red = (np.arange(256, dtype=np.uint16) << 8)
    green = ((255 - np.arange(256, dtype=np.uint16)) << 8)
    blue = (((np.arange(256, dtype=np.uint16) * 3) % 256) << 8)
    ds = _image_dataset(index[np.newaxis], "PALETTE COLOR", frame_time_ms=None)
    for name, lut in (("Red", red), ("Green", green), ("Blue", blue)):
        setattr(ds, f"{name}PaletteColorLookupTableDescriptor", [256, 0, 16])
        setattr(ds, f"{name}PaletteColorLookupTableData", lut.tobytes())
    ds.PixelData = index.tobytes()
    rgb = np.stack([red[index] >> 8, green[index] >> 8, blue[index] >> 8], axis=-1).astype(np.uint8)
    return _save(ds), rgb


def make_unsupported(ts: str = JPEG_LOSSLESS_SV1) -> bytes:
    """A valid DICOM header in a transfer syntax BALM has no decoder for (the
    syntax check refuses it before any pixel is looked at)."""
    ds = _base("CT", generate_uid(prefix="2.25.4500."), generate_uid(prefix="2.25.4600."),
               generate_uid(prefix="2.25.4700."), 8, 8)
    ds.file_meta.TransferSyntaxUID = ts
    return _save(ds)


# ---------------------------------------------------------------------------
# The deflated transfer syntax (PS3.5 A.5): the file meta header as usual, then
# the whole dataset packed with deflate. A reader has to unpack the dataset to
# read anything, so what it unpacks to has to be bounded before it is unpacked.
DEFLATED = "1.2.840.10008.1.2.1.99"


def _dataset_start(data: bytes) -> int:
    """Offset of the dataset in a file with a preamble: after the 128 bytes,
    "DICM", and the file meta group, whose first element states its length."""
    assert data[128:132] == b"DICM" and data[132:136] == b"\x02\x00\x00\x00"
    return 144 + int.from_bytes(data[140:144], "little")


def make_deflated(rows: int = 40, cols: int = 40, **changes) -> tuple[bytes, np.ndarray]:
    """One MR slice saved deflated. Returns (file bytes, the stored picture).
    `changes` set dataset elements by keyword (BurnedInAnnotation="YES")."""
    from pydicom import dcmread

    ds = dcmread(io.BytesIO(make_mr(slices=1, rows=rows, cols=cols)[0]))
    stored = np.frombuffer(ds.PixelData, dtype="<u2").reshape(rows, cols).copy()
    for key, value in changes.items():
        setattr(ds, key, value)
    ds.file_meta.TransferSyntaxUID = DEFLATED
    return _save(ds), stored


def edited(data: bytes, **changes) -> bytes:
    """The same file with dataset elements set by keyword (BurnedInAnnotation="YES")."""
    from pydicom import dcmread

    ds = dcmread(io.BytesIO(data))
    for key, value in changes.items():
        setattr(ds, key, value)
    return _save(ds)


# Invented identifiers placed where a top-level strip does not reach: inside
# sequences (two levels deep) and in private tags. None may survive an export.
NESTED_MARKERS = (
    b"SYNTHETIC^NESTED", b"SYN-NESTED-ID", b"19700101", b"SYN-NESTED-ACC",
    b"SYNTHETIC^REFERRER", b"SYNTHETIC^OPERATOR",
    b"SYNTHETIC^PRIVATE", b"SYN-PRIVATE-ID", b"19700102", b"SYNTHETIC CREATOR",
)


def with_nested_identifiers(data: bytes, *, implicit: bool = False) -> bytes:
    """The same file with a name, an ID and a date of birth inside nested
    sequences (other patient IDs; request attributes holding a referenced
    patient) and in private tags, at the top level and inside an item.
    `implicit` saves it as implicit VR, where a sequence is only recognised
    by its tag when the file is read back."""
    from pydicom import dcmread
    from pydicom.uid import ImplicitVRLittleEndian

    ds = dcmread(io.BytesIO(data))
    ds.OperatorsName = "SYNTHETIC^OPERATOR"
    other = Dataset()
    other.PatientID = "SYN-NESTED-ID"
    other.IssuerOfPatientID = "SYNTH-ISSUER"            # who issued it names the hospital: goes
    ds.OtherPatientIDsSequence = [other]
    patient = Dataset()
    patient.PatientName = "SYNTHETIC^NESTED"
    patient.PatientID = "SYN-NESTED-ID"
    patient.PatientBirthDate = "19700101"
    request = Dataset()
    request.AccessionNumber = "SYN-NESTED-ACC"
    request.ReferringPhysicianName = "SYNTHETIC^REFERRER"
    request.RequestedProcedureDescription = "Synthetic request"     # not on the rule list: stays
    request.ReferencedPatientSequence = [patient]
    inner = request.private_block(0x0013, "SYNTHETIC CREATOR", create=True)
    inner.add_new(0x01, "PN", "SYNTHETIC^PRIVATE")
    ds.RequestAttributesSequence = [request]
    block = ds.private_block(0x0011, "SYNTHETIC CREATOR", create=True)
    block.add_new(0x01, "PN", "SYNTHETIC^PRIVATE")
    block.add_new(0x02, "LO", "SYN-PRIVATE-ID")
    block.add_new(0x03, "DA", "19700102")
    buf = io.BytesIO()
    if implicit:
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
        ds.save_as(buf, enforce_file_format=True, implicit_vr=True, little_endian=True)
    else:
        ds.save_as(buf, enforce_file_format=True)
    out = buf.getvalue()
    assert all(marker in out for marker in NESTED_MARKERS)
    return out


# The rest of what the "name removed" export takes out (owner's decision,
# 2026-11-10), placed at the top level and inside nested sequences, and what
# it keeps on purpose. All of it is invented.
DECIDED_MARKERS = (
    b"SYNTHETIC^BIRTHNAME", b"SYNTHETIC^GUARDIAN", b"SYN-COMMENT-TEXT", b"SYN-HISTORY-TEXT",
    b"SYN-IMAGE-COMMENT", b"SYN-FRAME-COMMENT", b"SYN-STEP-COMMENT",
    b"SYNTHETIC^RECORDDOC", b"SYNTHETIC^CONSULTANT", b"SYNTHETIC^SCHEDULED", b"SYNTHETIC^OBSERVER",
    b"SYN-DOC-CODE", b"SYN-DOC-ADDRESS",
    b"SYN-ADMISSION", b"SYN-REQPROC", b"SYN-SPS", b"SYN-PPS", b"SYN-PLACER", b"SYN-FILLER",
    b"SYN_AE_SOURCE", b"SYN_AE_RETRIEVE", b"SYN_AE_PERFORMED", b"SYN_AE_SCHEDULED",
    b"SYN-STATION-P", b"SYN-STATION-S",
    b"SYN-OVERLAY-BITS", b"SYN-OVERLAY-COMMENT", b"SYN-OVERLAY-LABEL",
)
DECIDED_KEPT = {
    "StudyDate": "20260301", "StudyTime": "101000", "SeriesDate": "20260301",
    "AcquisitionDate": "20260301", "AcquisitionTime": "101500",
    "PatientAge": "045Y", "PatientSex": "O", "ProtocolName": "Synthetic protocol",
}


def with_decided_identifiers(data: bytes, *, implicit: bool = False) -> bytes:
    """The same file with birth name, comment and history text, more doctors,
    visit and order numbers, AE titles and station names and two overlay
    planes, at the top level and two levels down inside sequences, plus the
    attributes the export keeps (DECIDED_KEPT)."""
    from pydicom import dcmread
    from pydicom.uid import ImplicitVRLittleEndian

    ds = dcmread(io.BytesIO(data))
    for key, value in DECIDED_KEPT.items():
        setattr(ds, key, value)
    ds.PatientBirthName = "SYNTHETIC^BIRTHNAME"
    ds.ResponsiblePerson = "SYNTHETIC^GUARDIAN"
    ds.PatientComments = "SYN-COMMENT-TEXT"
    ds.AdditionalPatientHistory = "SYN-HISTORY-TEXT"
    ds.ImageComments = "SYN-IMAGE-COMMENT"
    ds.PhysiciansOfRecord = "SYNTHETIC^RECORDDOC"
    ds.ConsultingPhysicianName = "SYNTHETIC^CONSULTANT"
    code = Dataset()
    code.CodeValue = "SYN-DOC-CODE"
    who = Dataset()
    who.PersonIdentificationCodeSequence = [code]
    who.PersonAddress = "SYN-DOC-ADDRESS"
    ds.ReferringPhysicianIdentificationSequence = [who]
    ds.AdmissionID = "SYN-ADMISSION"
    ds.PerformedProcedureStepID = "SYN-PPS"
    ds.RetrieveAETitle = "SYN_AE_RETRIEVE"
    ds.PerformedStationAETitle = "SYN_AE_PERFORMED"
    ds.PerformedStationName = "SYN-STATION-P"
    ds.file_meta.SourceApplicationEntityTitle = "SYN_AE_SOURCE"
    # two overlay planes (groups 6000 and 6002), one bit a pixel
    bits = (b"SYN-OVERLAY-BITS" * (int(ds.Rows) * int(ds.Columns) // 8 // 16 + 1))
    bits = bits[:int(ds.Rows) * int(ds.Columns) // 8]
    bits += b"\x00" * (len(bits) % 2)
    for group in (0x6000, 0x6002):
        ds.add_new((group, 0x0010), "US", int(ds.Rows))
        ds.add_new((group, 0x0011), "US", int(ds.Columns))
        ds.add_new((group, 0x0040), "CS", "G")
        ds.add_new((group, 0x0050), "SS", [1, 1])
        ds.add_new((group, 0x0100), "US", 1)
        ds.add_new((group, 0x0102), "US", 0)
        ds.add_new((group, 0x1500), "LO", "SYN-OVERLAY-LABEL")
        ds.add_new((group, 0x3000), "OW", bits)
        ds.add_new((group, 0x4000), "LT", "SYN-OVERLAY-COMMENT")
    # two levels down
    deep = Dataset()
    deep.PatientBirthName = "SYNTHETIC^BIRTHNAME"
    deep.PatientComments = "SYN-COMMENT-TEXT"
    deep.AdmissionID = "SYN-ADMISSION"
    deep.PersonName = "SYNTHETIC^OBSERVER"
    deep.FrameComments = "SYN-FRAME-COMMENT"
    deep.PatientAge = "045Y"                                   # kept
    step = Dataset()
    step.ScheduledProcedureStepID = "SYN-SPS"
    step.RequestedProcedureID = "SYN-REQPROC"
    step.ScheduledPerformingPhysicianName = "SYNTHETIC^SCHEDULED"
    step.ScheduledStationAETitle = "SYN_AE_SCHEDULED"
    step.ScheduledStationName = "SYN-STATION-S"
    step.PlacerOrderNumberImagingServiceRequest = "SYN-PLACER"
    step.FillerOrderNumberImagingServiceRequest = "SYN-FILLER"
    step.CommentsOnTheScheduledProcedureStep = "SYN-STEP-COMMENT"
    step.ScheduledProcedureStepDescription = "Synthetic step"  # kept
    step.ScheduledProcedureStepStartDate = "20260301"          # kept
    step.ReferencedPatientSequence = [deep]
    ds.ScheduledProcedureStepSequence = [step]
    buf = io.BytesIO()
    if implicit:
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
        ds.save_as(buf, enforce_file_format=True, implicit_vr=True, little_endian=True)
    else:
        ds.save_as(buf, enforce_file_format=True)
    out = buf.getvalue()
    assert all(marker in out for marker in DECIDED_MARKERS)
    return out


def inflated_size(data: bytes) -> int:
    """What the dataset of a deflated file unpacks to, in bytes."""
    import zlib

    return len(zlib.decompress(data[_dataset_start(data):], -zlib.MAX_WBITS))


def make_deflated_bomb(unpacked: int) -> bytes:
    """A deflated file of a few hundred KB whose dataset unpacks to a
    little more than `unpacked` bytes: an ordinary header, then one blank
    16-bit picture large enough. It is a valid file (a reader that unpacked it
    would find the picture it states), so only a bound on the unpacking stops it."""
    import zlib

    from pydicom import dcmread

    side = int(np.ceil(np.sqrt(unpacked / 2)))
    ds = dcmread(io.BytesIO(make_mr(slices=1, rows=8, cols=8)[0]))
    del ds.PixelData
    ds.Rows = ds.Columns = side
    ds.file_meta.TransferSyntaxUID = DEFLATED
    small = _save(ds)
    start = _dataset_start(small)
    header = zlib.decompress(small[start:], -zlib.MAX_WBITS)
    pixels = side * side * 2
    # (7FE0,0010) PixelData, VR OW, explicit little endian: tag, VR, two reserved bytes, length
    element = b"\xe0\x7f\x10\x00OW\x00\x00" + pixels.to_bytes(4, "little")
    packer = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    out = bytearray(small[:start]) + packer.compress(header + element)
    block = bytes(1024 * 1024)
    for _ in range(pixels // len(block)):
        out += packer.compress(block)
    out += packer.compress(bytes(pixels % len(block))) + packer.flush()
    return bytes(out)
