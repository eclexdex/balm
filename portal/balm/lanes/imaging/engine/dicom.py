"""DICOM parsing and pixel decoding for the imaging lane (pure library).

Never trusts pixel metadata blindly: every statement about geometry comes from
the decoded array where it matters, and every failure is a per-file DicomError
(code + message), never a crash. 16-bit pipeline per PS3.3 C.11:

    stored -> (rescale slope/intercept) -> modality value
           -> (VOI window, LINEAR per C.11.2.1.2.1) -> 8-bit display value
           -> (MONOCHROME1 => inverse) -> display

Derived 16-bit frames are stored as 16-bit grayscale PNG (unsigned). Signed
inputs are offset into the unsigned range with a compensating intercept, so
`stored * slope + intercept` still yields the true modality value.

Colour pictures (RGB, YBR, palette colour: ultrasound, endoscopy, saved
screens) do not go through that pipeline: there is no modality value to
rescale. A colour frame is always handed on as 8-bit RGB, shape
(rows, cols, 3), and is stored as an 8-bit RGB PNG.

Pictures are decoded ONE FRAME AT A TIME (class Pixels). An ultrasound clip of
180 colour frames is 800 MB once decoded; nothing here ever holds more than
the frame that was asked for.
"""
from __future__ import annotations

import io
import math
import re
import zlib
from dataclasses import dataclass, field

import numpy as np
from pydicom import dcmread as _pydicom_dcmread
from pydicom import encaps
from pydicom.datadict import DicomDictionary, dictionary_VR, tag_for_keyword
from pydicom.dataset import Dataset
from pydicom.filereader import _read_command_set_elements, _read_file_meta_info, read_preamble

# --------------------------------------------------------------- transfer syntax
IMPLICIT_VR_LE = "1.2.840.10008.1.2"
EXPLICIT_VR_LE = "1.2.840.10008.1.2.1"
DEFLATED_EXPLICIT_VR_LE = "1.2.840.10008.1.2.1.99"
EXPLICIT_VR_BE = "1.2.840.10008.1.2.2"
JPEG_BASELINE = "1.2.840.10008.1.2.4.50"       # lossy, 8-bit: the usual ultrasound format
JPEG_EXTENDED = "1.2.840.10008.1.2.4.51"       # lossy, 8- or 12-bit (only 8-bit can be opened)
JPEG_2000_LOSSLESS = "1.2.840.10008.1.2.4.90"
JPEG_2000 = "1.2.840.10008.1.2.4.91"
RLE_LOSSLESS = "1.2.840.10008.1.2.5"

UNCOMPRESSED_TRANSFER_SYNTAXES = frozenset({
    IMPLICIT_VR_LE,
    EXPLICIT_VR_LE,
    DEFLATED_EXPLICIT_VR_LE,
    EXPLICIT_VR_BE,
})
# Compressed formats that can be opened with what is installed: Pillow carries
# libjpeg (JPEG baseline / extended) and OpenJPEG (JPEG 2000); RLE is decoded
# here (Pixels._rle_frame: pydicom's own RLE decoder has no output bound).
# Lossless JPEG (…4.57, …4.70) and JPEG-LS (…4.80, …4.81) need a decoder that
# is not installed (production installs offline from a fixed wheel folder), so
# they stay refused with a plain explanation. The set is pinned by a test.
COMPRESSED_TRANSFER_SYNTAXES = frozenset({
    JPEG_BASELINE,
    JPEG_EXTENDED,
    JPEG_2000_LOSSLESS,
    JPEG_2000,
    RLE_LOSSLESS,
})
SUPPORTED_TRANSFER_SYNTAXES = UNCOMPRESSED_TRANSFER_SYNTAXES | COMPRESSED_TRANSFER_SYNTAXES
_LIBJPEG_TRANSFER_SYNTAXES = frozenset({JPEG_BASELINE, JPEG_EXTENDED})

# One decoded picture of a COMPRESSED file may not be larger than this
# (rows x cols x samples x bytes per sample). A compressed file can claim any
# size in a few bytes; an uncompressed one has to carry every byte it claims,
# so the upload limits already bound it. The largest pictures in clinical use
# (mammography, long-leg X-rays) are 30 to 60 MB.
MAX_FRAME_BYTES = 256 * 1024 * 1024

# A file in the deflated transfer syntax is its file meta header followed by
# the whole dataset packed with deflate (PS3.5 A.5), and pydicom unpacks that
# in one call with no limit: a file of a few hundred KB can state gigabytes.
# What such a file may unpack to is held to the limit of one decoded picture
# of a compressed file, and it is measured before pydicom is handed the file
# (dcmread below).
MAX_INFLATED_BYTES = MAX_FRAME_BYTES
_INFLATE_FEED = 64 * 1024          # packed bytes handed to zlib at a time
_INFLATE_STEP = 1024 * 1024        # unpacked bytes taken from zlib at a time

# The window a colour picture opens with: 0..255 shown as 0..255 (PS3.3 VOI
# LINEAR with centre 128, width 256 is the identity on 8-bit values).
COLOUR_WINDOW = (128.0, 256.0)

# What the "name removed" export takes out of a file's data and what it keeps.
# Its purpose is sharing a study without the person's identity; it is not
# research anonymisation (owner's decision, 2026-11-10). The export's README
# lists both sides in plain words (store.export_readme).
#
# REMOVED wherever they occur, at the top of the dataset and inside every item
# of every sequence at any depth (a referenced patient, the request attributes
# and the other-patient-ids sequences carry the same names and numbers again):
#   * the attributes listed below, by their DICOM keyword;
#   * every person name (VR PN): the patient's names, every physician,
#     operator and observer, and a responsible person;
#   * every application entity title (VR AE): they name the hospital's machines;
#   * every issuer attribute (keyword contains "Issuer"): whoever issued the
#     patient ID, the accession number, the admission or visit number is the
#     hospital or its record system, by name or by code, and its qualifiers
#     (assigning facility, jurisdiction, agency, universal entity ID) say the
#     same thing again;
#   * every free-text comment attribute (keyword contains "Comment"): comments
#     can hold names;
#   * overlay planes (groups 6000 to 60FF): overlays can carry annotations;
#   * every private tag: nothing says what a vendor put in them.
# KEPT on purpose: study, series and acquisition dates and times; age and sex;
# study and series descriptions and protocol names (whoever reads the pictures
# needs them); UIDs. Text that is part of a picture is never touched.
#
# Two entries used to be spelt "InsurancePlanID" and "OperatorName", which are
# not DICOM keywords, so they never matched and the operator's name stayed in.
DEID_DROP_TAGS = (
    # the person
    "PatientName", "PatientID", "PatientBirthDate", "PatientBirthTime",
    "PatientAddress", "PatientTelephoneNumbers", "OtherPatientIDs",
    "OtherPatientNames", "PatientBirthName", "PatientMotherBirthName",
    "InsurancePlanIdentification",
    # free text about the person or the picture (the comment attributes are
    # also caught as a class, see _COMMENT_TAGS)
    "PatientComments", "AdditionalPatientHistory", "ImageComments",
    # the hospital, and where in it the person was
    "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName",
    "InstitutionCodeSequence", "ResponsibleOrganization", "CustodialOrganizationSequence",
    "VerifyingOrganization", "HumanPerformerOrganization",
    "CurrentPatientLocation", "PatientInstitutionResidence", "ScheduledPatientInstitutionResidence",
    "ScheduledStudyLocation", "ScheduledProcedureStepLocation", "PerformedLocation",
    "RequestedProcedureLocation", "OrderEntererLocation",
    # who issued the person's and the visit's numbers: the hospital or its
    # record system (every "Issuer" attribute is also caught as a class, see
    # _ISSUER_TAGS), and the qualifiers that name the issuer again
    "IssuerOfPatientID", "IssuerOfPatientIDQualifiersSequence", "TypeOfPatientID",
    "IssuerOfAccessionNumberSequence", "IssuerOfAdmissionID", "IssuerOfAdmissionIDSequence",
    "IssuerOfServiceEpisodeID", "IssuerOfServiceEpisodeIDSequence", "StudyIDIssuer",
    "IssuerOfTheContainerIdentifierSequence", "IssuerOfTheSpecimenIdentifierSequence",
    "AssigningFacilitySequence", "AssigningJurisdictionCodeSequence",
    "AssigningAgencyOrDepartmentCodeSequence", "IdentifierTypeCode",
    "LocalNamespaceEntityID", "UniversalEntityID", "UniversalEntityIDType",
    # doctors and operators (their names are also caught as a class, VR PN)
    "OperatorsName", "NameOfPhysiciansReadingStudy", "PhysiciansOfRecord",
    "PerformingPhysicianName", "ReferringPhysicianName", "RequestingPhysician",
    "ConsultingPhysicianName", "ScheduledPerformingPhysicianName",
    "ReferringPhysicianAddress", "ReferringPhysicianTelephoneNumbers",
    "ReferringPhysicianIdentificationSequence", "ConsultingPhysicianIdentificationSequence",
    "PhysiciansOfRecordIdentificationSequence", "PerformingPhysicianIdentificationSequence",
    "PhysiciansReadingStudyIdentificationSequence", "OperatorIdentificationSequence",
    "RequestingPhysicianIdentificationSequence",
    "ScheduledPerformingPhysicianIdentificationSequence",
    # machines and stations (their AE titles are also caught as a class, VR AE)
    "StationName", "ScheduledStationName", "PerformedStationName",
    "ScheduledStationNameCodeSequence", "PerformedStationNameCodeSequence",
    "StationAETitle", "RetrieveAETitle", "ScheduledStationAETitle",
    "PerformedStationAETitle", "DeviceSerialNumber",
    # the visit and the order
    "StudyID", "AccessionNumber", "AdmissionID", "ServiceEpisodeID",
    "RequestedProcedureID", "ScheduledProcedureStepID", "PerformedProcedureStepID",
    "PlacerOrderNumberImagingServiceRequest", "FillerOrderNumberImagingServiceRequest",
    "PlacerOrderNumberProcedure", "FillerOrderNumberProcedure",
    "PlacerOrderNumberImagingServiceRequestRetired",
    "FillerOrderNumberImagingServiceRequestRetired",
    "OrderPlacerIdentifierSequence", "OrderFillerIdentifierSequence",
)
# Attributes that stay in on purpose (never add one of these to the list above).
DEID_KEEP_TAGS = (
    "StudyDate", "StudyTime", "SeriesDate", "SeriesTime", "AcquisitionDate",
    "AcquisitionTime", "AcquisitionDateTime", "ContentDate", "ContentTime",
    "PatientAge", "PatientSex", "StudyDescription", "SeriesDescription",
    "ProtocolName", "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID",
)
_NAME_VRS = ("PN", "AE")                       # person names, application entity titles
_TEXT_VRS = ("LO", "LT", "ST", "UT")
# every free-text comment attribute the DICOM dictionary knows
_COMMENT_TAGS = frozenset(
    tag for tag, (vr, _vm, _name, _retired, keyword) in DicomDictionary.items()
    if "Comment" in keyword and vr in _TEXT_VRS)
# every issuer attribute the DICOM dictionary knows (issuer of patient ID, of
# the accession number, of an admission or service episode ID, of a clinical
# trial's IDs, of a specimen or container identifier, ...)
_ISSUER_TAGS = frozenset(
    tag for tag, (_vr, _vm, _name, _retired, keyword) in DicomDictionary.items()
    if "Issuer" in keyword)
# The whole rule as tag numbers. A keyword that is not in the DICOM dictionary
# fails here, at import, instead of silently never matching.
_DEID_DROP = (frozenset(int(tag_for_keyword(keyword)) for keyword in DEID_DROP_TAGS)
              | frozenset(tag for tag, entry in DicomDictionary.items() if entry[0] in _NAME_VRS)
              | _COMMENT_TAGS | _ISSUER_TAGS)
# In the file meta header: the AE titles of the machines the file passed
# through, and its slot for private information.
_FILE_META_DROP = frozenset({0x00020016, 0x00020017, 0x00020018, 0x00020100, 0x00020102})

# Kinds of picture that usually have the person's name, a date or an ID drawn
# into the image itself (ultrasound, endoscopy, saved screens and photographs).
TEXT_IN_PICTURE_MODALITIES = frozenset({"US", "IV", "ES", "SC", "XC", "GM", "OT"})


class DicomError(Exception):
    """A clear per-file error (never a crash)."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


# ------------------------------------------------------------------ reading
def dcmread(fp, **kwargs) -> Dataset:
    """pydicom's dcmread for the bytes of one file (or a binary file object
    holding them), with one limit added: a file in the deflated transfer syntax
    is measured before pydicom unpacks it, and refused with a DicomError when
    it unpacks past MAX_INFLATED_BYTES or its packed data is damaged. Every
    read of a DICOM file in this module and in store.py goes through here, so
    no file is stored without passing it."""
    data = fp if isinstance(fp, (bytes, bytearray, memoryview)) else fp.read()
    _check_deflated(data)
    return _pydicom_dcmread(io.BytesIO(data), **kwargs)


def _deflated_part(data):
    """The packed dataset of a file in the deflated transfer syntax (everything
    after its file meta header), or None for any other file. It is found with
    pydicom's own header readers, called in the order pydicom's reader calls
    them, so these are the bytes pydicom goes on to unpack."""
    fp = io.BytesIO(data)
    try:
        read_preamble(fp, True)
        syntax = _read_file_meta_info(fp).get("TransferSyntaxUID")
        if syntax is None or str(syntax) != DEFLATED_EXPLICIT_VR_LE:
            return None
        _read_command_set_elements(fp)
    except Exception:  # noqa: BLE001 — pydicom fails on the same header and says so
        return None
    return memoryview(data)[fp.tell():]


def _check_deflated(data) -> None:
    """Refuse a deflated file that unpacks past MAX_INFLATED_BYTES, without
    unpacking it: the packed data is run through zlib a piece at a time and
    what comes out is counted and dropped. A file that passes is unpacked once
    more by pydicom, which is the price of the limit for this rare format."""
    packed = _deflated_part(data)
    if not packed:
        return
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    total = 0
    try:
        for start in range(0, len(packed), _INFLATE_FEED):
            piece = packed[start:start + _INFLATE_FEED]
            while not inflater.eof:
                out = inflater.decompress(piece, _INFLATE_STEP)
                total += len(out)
                if total > MAX_INFLATED_BYTES:
                    raise DicomError(
                        "picture_too_large",
                        "the file is packed and unpacks to more than "
                        f"{MAX_INFLATED_BYTES // (1024 * 1024)} MB, which is larger than BALM can open")
                piece = inflater.unconsumed_tail
                if not piece and len(out) < _INFLATE_STEP:
                    break                      # this piece is used up
            if inflater.eof:
                break
    except zlib.error as e:
        raise DicomError(
            "parse_failed", f"the file is damaged or incomplete and could not be read: {e}") from e
    if not inflater.eof:
        raise DicomError(
            "parse_failed",
            "the file is damaged or incomplete and could not be read: its packed data is cut short")


# ------------------------------------------------------------------ sniffing
def has_dicm_preamble(data: bytes) -> bool:
    return len(data) >= 132 and data[128:132] == b"DICM"


def looks_like_dicom(data: bytes) -> bool:
    """DICM at offset 128, or a plausible implicit-VR dataset without preamble."""
    if has_dicm_preamble(data):
        return True
    if len(data) < 8:
        return False
    try:
        ds = dcmread(io.BytesIO(data), force=True, stop_before_pixels=True)
    except DicomError:
        return True   # a deflated DICOM file that is refused: load_dataset says why
    except Exception:  # noqa: BLE001 — junk is junk
        return False
    return bool(
        getattr(ds, "SOPClassUID", None)
        or getattr(ds, "SOPInstanceUID", None)
        or ds.get("PixelData") is not None
    )


def load_dataset(data: bytes) -> Dataset:
    """Parse one DICOM file, rejecting unsupported transfer syntaxes."""
    if not looks_like_dicom(data):
        raise DicomError("not_dicom", "this is not a medical image (DICOM) file")
    try:
        ds = dcmread(io.BytesIO(data), force=True)
    except DicomError:
        raise         # a deflated file past the size limit, or with damaged packed data
    except Exception as e:  # noqa: BLE001
        raise DicomError("parse_failed", f"the file is damaged or incomplete and could not be read: {e}") from e
    ts = transfer_syntax(ds)
    if ts not in SUPPORTED_TRANSFER_SYNTAXES or _decoder(ts) is None:
        raise DicomError("unsupported_transfer_syntax", _unsupported_message(ts))
    if ts == JPEG_EXTENDED:
        # libjpeg opens the 8-bit form only; 12-bit lossy JPEG needs another decoder
        bits = _int(ds.get("BitsStored"), None) or _int(ds.get("BitsAllocated"), 8) or 8
        if bits > 8:
            raise DicomError("unsupported_transfer_syntax", _unsupported_message(ts, "12-bit JPEG"))
    return ds


def _unsupported_message(ts: str, name: str | None = None) -> str:
    return (f"the image is saved in a compressed format ({name or compression_name(ts)}) that "
            "BALM cannot open yet; ask the imaging centre for an uncompressed copy "
            f"(transfer syntax {ts})")


_DECODERS: dict[str, object] = {}


def _decoder(ts: str):
    """pydicom's decoder for a transfer syntax, or None when this install cannot
    decode it (a Pillow built without libjpeg or OpenJPEG): the file is then
    refused in plain words instead of failing on every picture."""
    if ts not in _DECODERS:
        try:
            from pydicom.pixels import get_decoder

            dec = get_decoder(ts)
            _DECODERS[ts] = dec if dec.is_available else None
        except Exception:  # noqa: BLE001 — an unknown syntax has no decoder
            _DECODERS[ts] = None
    return _DECODERS[ts]


_COMPRESSION_FAMILIES = (
    (("1.2.840.10008.1.2.4.50", "1.2.840.10008.1.2.4.51"), "JPEG"),
    (("1.2.840.10008.1.2.4.57", "1.2.840.10008.1.2.4.70"), "lossless JPEG"),
    (("1.2.840.10008.1.2.4.80", "1.2.840.10008.1.2.4.81"), "JPEG-LS"),
    (("1.2.840.10008.1.2.4.90", "1.2.840.10008.1.2.4.91"), "JPEG 2000"),
    (("1.2.840.10008.1.2.5",), "RLE"),
)


def compression_name(ts: str) -> str:
    """Plain name of a compressed transfer syntax for a per-file message."""
    for uids, name in _COMPRESSION_FAMILIES:
        if ts in uids:
            return name
    if ts.startswith("1.2.840.10008.1.2.4.1"):
        return "video"
    return "not a format BALM knows"


def transfer_syntax(ds: Dataset) -> str:
    try:
        ts = str(getattr(ds.file_meta, "TransferSyntaxUID", "") or "")
    except AttributeError:
        ts = ""
    return ts or IMPLICIT_VR_LE


# ------------------------------------------------------------------ metadata
def _first(v, conv=str, default=None):
    """First value of a possibly multi-valued DICOM element."""
    if v is None:
        return default
    if isinstance(v, str):  # strings are iterable — do NOT char-split them
        v = v.split("\\")[0] if "\\" in v else v
        try:
            return conv(v)
        except (TypeError, ValueError):
            return default
    try:
        seq = list(v)
    except TypeError:
        seq = [v]
    for item in seq:
        if item is None or (isinstance(item, str) and item.strip() == ""):
            continue
        try:
            return conv(item)
        except (TypeError, ValueError):
            continue
    return default


def _float(v, default=None):
    return _first(v, float, default)


def _int(v, default=None):
    return _first(v, int, default)


@dataclass
class InstanceMeta:
    """Everything the index needs from one SOP instance."""

    study_uid: str
    series_uid: str
    sop_uid: str
    modality: str
    study_date: str | None
    body_part: str | None
    study_desc: str | None
    series_desc: str | None
    series_number: int | None
    instance_number: int | None
    rows: int
    cols: int
    frame_count: int
    frame_time_ms: float | None
    photometric: str
    bits_allocated: int
    signed: bool
    slope: float
    intercept: float
    window_center: float | None
    window_width: float | None
    pixel_spacing: tuple[float, float] | None
    sop_class_uid: str
    transfer_syntax: str
    patient_ref: str | None = None  # synthetic only; stored encrypted
    dataset: Dataset | None = field(default=None, repr=False)
    burned_in: bool = False         # the header says text is drawn into the picture (burned_in())


def burned_in(ds: Dataset) -> bool:
    """True when the file's own header says its picture has text drawn into it
    that could identify the person: Burned In Annotation (0028,0301) is "YES".
    Most files do not carry the element at all, so False never means that a
    picture is free of names."""
    try:
        return str(_first(ds.get("BurnedInAnnotation"), str, "") or "").strip().upper() == "YES"
    except Exception:  # noqa: BLE001 — a malformed element says nothing
        return False


# ERRATA E41: the study date is a real day (YYYY-MM-DD) or none. DA is YYYYMMDD
# (PS3.5 asks readers to accept the old YYYY.MM.DD too); files also carry a
# date and time (YYYYMMDDHHMMSS, a fraction, an offset) or ISO text. Anything
# else is stored undated: it never reaches the study order or the Timeline.
_STUDY_DAY = re.compile(r"(\d{4})(?:(\d{2})(\d{2})(?:[-T ]?\d{2,6}(?:\.\d{1,6})?(?:[+-]\d{4})?)?"
                        r"|\.(\d{2})\.(\d{2})|-(\d{2})-(\d{2}))")


def study_day(raw) -> str | None:
    """The study's day as YYYY-MM-DD, or None when the file gives no real day."""
    from datetime import date as _date  # noqa: PLC0415

    m = _STUDY_DAY.fullmatch(str(raw or "").strip())
    if m is None:
        return None
    year = int(m.group(1))
    month, day = next((int(m.group(i)), int(m.group(i + 1))) for i in (2, 4, 6) if m.group(i))
    try:
        return _date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_meta(ds: Dataset) -> InstanceMeta:
    try:
        study_uid = str(ds.StudyInstanceUID)
        series_uid = str(ds.SeriesInstanceUID)
        sop_uid = str(ds.SOPInstanceUID)
    except AttributeError as e:
        raise DicomError("missing_uids", f"the file does not say which study it belongs to (no picture in it): {e}") from e
    date = study_day(_first(getattr(ds, "StudyDate", None), str, None))
    rows = _int(getattr(ds, "Rows", None), 0)
    cols = _int(getattr(ds, "Columns", None), 0)
    if not rows or not cols:
        raise DicomError("missing_geometry", "the file holds no picture (no image size recorded)")
    frames = _int(getattr(ds, "NumberOfFrames", None), 1) or 1
    if frames < 1:
        raise DicomError("bad_frame_count", f"NumberOfFrames={frames}")
    slope = _float(getattr(ds, "RescaleSlope", None), 1.0)
    if slope is None or slope == 0:
        slope = 1.0
    intercept = _float(getattr(ds, "RescaleIntercept", None), 0.0)
    if intercept is None:
        intercept = 0.0
    spacing = getattr(ds, "PixelSpacing", None)
    spacing_pair = None
    if spacing is not None:
        r = _float(spacing)
        c = _float(list(spacing)[1] if len(list(spacing)) > 1 else spacing)
        if r and c and r > 0 and c > 0:
            spacing_pair = (float(r), float(c))
    patient = getattr(ds, "PatientID", None)
    return InstanceMeta(
        study_uid=study_uid,
        series_uid=series_uid,
        sop_uid=sop_uid,
        modality=(str(getattr(ds, "Modality", "") or "OT").upper() or "OT")[:2].upper() or "OT",
        study_date=date,
        body_part=_first(getattr(ds, "BodyPartExamined", None), str, None),
        study_desc=_first(getattr(ds, "StudyDescription", None), str, None),
        series_desc=_first(getattr(ds, "SeriesDescription", None), str, None),
        series_number=_int(getattr(ds, "SeriesNumber", None)),
        instance_number=_int(getattr(ds, "InstanceNumber", None)),
        rows=int(rows),
        cols=int(cols),
        frame_count=int(frames),
        frame_time_ms=_float(getattr(ds, "FrameTime", None)),
        photometric=str(getattr(ds, "PhotometricInterpretation", "") or "MONOCHROME2").upper(),
        bits_allocated=_int(getattr(ds, "BitsAllocated", None), 16),
        signed=_int(getattr(ds, "PixelRepresentation", None), 0) == 1,
        slope=float(slope),
        intercept=float(intercept),
        window_center=_float(getattr(ds, "WindowCenter", None)),
        window_width=_float(getattr(ds, "WindowWidth", None)),
        pixel_spacing=spacing_pair,
        sop_class_uid=str(getattr(ds, "SOPClassUID", "") or ""),
        transfer_syntax=transfer_syntax(ds),
        patient_ref=_first(patient, str, None) if patient is not None else None,
        dataset=ds,
        burned_in=burned_in(ds),
    )


def parse_file(data: bytes) -> InstanceMeta:
    ds = load_dataset(data)
    return parse_meta(ds)


# ------------------------------------------------------------------ decoding
class Pixels:
    """The picture(s) of one instance, decoded one frame at a time.

    `frames` is how many pictures the pixel data really holds (never the header
    alone). `frame(i)` is one picture ready for the pipeline:
      * grey: a (rows, cols) integer array of the stored values;
      * colour: a (rows, cols, 3) uint8 RGB array, whatever the file used
        (RGB, YBR_FULL, YBR_FULL_422, the JPEG 2000 colour transforms, a palette).
    Every failure is a DicomError.
    """

    def __init__(self, ds: Dataset):
        if ds.get("PixelData") is None:
            raise DicomError("no_pixel_data", "the file holds no picture")
        self.ds = ds
        self.ts = transfer_syntax(ds)
        self._codec = _decoder(self.ts)
        if self.ts not in SUPPORTED_TRANSFER_SYNTAXES or self._codec is None:
            raise DicomError("unsupported_transfer_syntax", _unsupported_message(self.ts))
        self.rows = _int(ds.get("Rows"), 0) or 0
        self.cols = _int(ds.get("Columns"), 0) or 0
        self.photometric = str(ds.get("PhotometricInterpretation", "") or "MONOCHROME2").strip().upper()
        self._native = None
        self._native_photometric = self.photometric
        header_frames = max(1, _int(ds.get("NumberOfFrames"), 1) or 1)
        if self.ts in COMPRESSED_TRANSFER_SYNTAXES:
            samples = max(1, _int(ds.get("SamplesPerPixel"), 1) or 1)
            depth = max(1, math.ceil((_int(ds.get("BitsAllocated"), 8) or 8) / 8))
            if self.rows < 1 or self.cols < 1 \
                    or self.rows * self.cols * samples * depth > MAX_FRAME_BYTES:
                raise DicomError("picture_too_large",
                                 "the picture in this file is larger than BALM can open")
            self.frames = _encapsulated_frames(ds, header_frames)
        else:
            # Uncompressed: one view over the bytes in the file, no copy. pydicom
            # checks the length against the header and counts whole extra frames.
            try:
                arr, props = self._codec.as_array(ds, raw=True, view_only=True)
            except Exception as e:  # noqa: BLE001 — any decoder failure is per-file
                raise DicomError(
                    "decode_failed", f"the picture in this file could not be read: {e}") from e
            arr = np.asarray(arr)
            samples = int(props.get("samples_per_pixel") or 1)
            if arr.ndim == (2 if samples == 1 else 3):
                arr = arr[np.newaxis, ...]
            if arr.ndim not in (3, 4) or min(arr.shape) < 1:
                raise DicomError("decode_failed", f"unexpected pixel shape {arr.shape}")
            self._native = arr
            self._native_photometric = str(props.get("photometric_interpretation")
                                           or self.photometric).upper()
            self.frames = int(arr.shape[0])

    def frame(self, index: int) -> np.ndarray:
        index = int(index)
        if index < 0 or index >= self.frames:
            raise DicomError("decode_failed", f"the file holds no picture number {index + 1}")
        try:
            if self._native is not None:
                arr, photometric = self._native[index], self._native_photometric
            elif self.ts in _LIBJPEG_TRANSFER_SYNTAXES:
                arr, photometric = self._jpeg_frame(index)
            elif self.ts == RLE_LOSSLESS:
                arr, photometric = self._rle_frame(index), self.photometric
            else:
                self._stream(self._frame_bytes(index)).close()   # size check before decoding
                arr, props = self._codec.as_array(self.ds, index=index, raw=True)
                photometric = str(props.get("photometric_interpretation") or self.photometric)
            return _display_frame(np.asarray(arr), photometric.upper(), self.ds)
        except DicomError:
            raise
        except Exception as e:  # noqa: BLE001 — any decoder failure is per-file
            raise DicomError(
                "decode_failed", f"the picture in this file could not be read: {e}") from e

    def _frame_bytes(self, index: int) -> bytes:
        """The compressed bytes of one frame (through the offset tables when the
        file has them, else by walking the fragments)."""
        ds = self.ds
        extended = None
        if ds.get("ExtendedOffsetTable") and ds.get("ExtendedOffsetTableLengths"):
            extended = (ds.ExtendedOffsetTable, ds.ExtendedOffsetTableLengths)
        return encaps.get_frame(ds.PixelData, index, number_of_frames=self.frames,
                                extended_offsets=extended)

    def _stream(self, data: bytes):
        """Open one compressed frame with Pillow (header only) and refuse a
        stream whose size is not the size the file states: the header is what
        the size limit was checked against."""
        from PIL import Image

        img = Image.open(io.BytesIO(data), formats=("JPEG", "JPEG2000"))
        if img.size != (self.cols, self.rows):
            size = img.size
            img.close()
            raise DicomError(
                "decode_failed",
                f"the picture in this file could not be read: it is {size[0]} x {size[1]} "
                f"but the file says {self.cols} x {self.rows}")
        return img

    def _jpeg_frame(self, index: int) -> tuple[np.ndarray, str]:
        """One JPEG (baseline / extended 8-bit) frame, decoded by libjpeg.

        For colour, libjpeg decides whether the stream is YCbCr or RGB (JFIF or
        Adobe marker, else the component ids) and hands back RGB. Files in the
        wild say "RGB" over a YCbCr stream as often as they say "YBR_FULL_422";
        going by the stream shows both correctly (the GDCM rule for lossy JPEG).
        """
        with self._stream(self._frame_bytes(index)) as img:
            if img.mode == "L":
                return np.array(img), "MONOCHROME2"
            if img.mode in ("RGB", "YCbCr"):
                return np.array(img.convert("RGB")), "RGB"
            raise DicomError(
                "unsupported_photometric",
                f"the picture uses a colour format BALM cannot show ({img.mode})")

    def _rle_frame(self, index: int) -> np.ndarray:
        """One RLE Lossless frame (PS3.5 Annex G), decoded here with a bound.

        The frame is a 64-byte header (segment count and offsets) and one
        PackBits segment per byte of every sample, most significant byte first:
        grey 8-bit is 1 segment, grey 16-bit 2, RGB 3. Each segment must decode
        to exactly rows x cols bytes, and decoding stops there (rle_segment):
        two bytes of RLE can claim 128, so an unbounded decoder can be made to
        fill memory from a small file."""
        ds = self.ds
        data = self._frame_bytes(index)
        samples = max(1, _int(ds.get("SamplesPerPixel"), 1) or 1)
        depth = (_int(ds.get("BitsAllocated"), 8) or 8) // 8
        if depth not in (1, 2) or samples not in (1, 3) or len(data) < 64:
            raise DicomError("decode_failed", "the picture in this file could not be read: "
                                              "an RLE picture must be 8- or 16-bit, grey or colour")
        header = np.frombuffer(data, dtype="<u4", count=16)
        count = int(header[0])
        offsets = [int(o) for o in header[1:1 + min(count, 15)]] + [len(data)]
        if count != samples * depth or any(a < 64 or a > b for a, b in zip(offsets, offsets[1:])):
            raise DicomError("decode_failed", "the picture in this file could not be read: "
                                              "its RLE segments do not match the picture")
        size = self.rows * self.cols
        out = np.zeros((samples, size), dtype="<u2" if depth == 2 else np.uint8)
        view = memoryview(data)
        for s in range(samples):
            for b in range(depth):                               # most significant byte first
                seg = rle_segment(view[offsets[s * depth + b]:offsets[s * depth + b + 1]], size)
                if len(seg) < size:
                    raise DicomError("decode_failed", "the picture in this file could not be read: "
                                                      "an RLE segment is shorter than the picture")
                plane = np.frombuffer(seg, dtype=np.uint8, count=size)
                if depth == 1:
                    out[s] = plane
                else:
                    out[s] |= plane.astype("<u2") << (8 * (depth - 1 - b))
        if depth == 2 and _int(ds.get("PixelRepresentation"), 0) == 1:
            out = out.view("<i2")
        frame = out.reshape(samples, self.rows, self.cols)
        return frame[0] if samples == 1 else np.ascontiguousarray(np.moveaxis(frame, 0, 2))


def rle_segment(src, expected: int) -> bytearray:
    """PackBits-decode one RLE segment, never producing more than `expected`
    bytes plus the tail of the run that reached it (at most 127 bytes)."""
    out = bytearray()
    pos, end = 0, len(src)
    while pos < end and len(out) < expected:
        control = src[pos]
        pos += 1
        if control < 128:                     # the next control + 1 bytes, as they are
            out += src[pos:pos + control + 1]
            pos += control + 1
        elif control > 128 and pos < end:     # the next byte, 257 - control times
            out += bytes(src[pos:pos + 1]) * (257 - control)
            pos += 1
    return out


def _encapsulated_frames(ds: Dataset, header_frames: int) -> int:
    """How many frames a compressed file holds. The header count is believed
    only as far as the data goes: a file that says more pictures than it has
    fragments for was cut short."""
    try:
        buf = io.BytesIO(ds.PixelData)
        encaps.parse_basic_offsets(buf)          # steps over the offset table
        fragments, _ = encaps.parse_fragments(buf)
    except Exception as e:  # noqa: BLE001
        raise DicomError(
            "decode_failed", f"the picture in this file could not be read: {e}") from e
    if fragments < 1:
        raise DicomError("no_pixel_data", "the file holds no picture")
    if fragments < header_frames:
        raise DicomError(
            "decode_failed",
            f"the file is incomplete: it says {header_frames} pictures but holds {fragments}")
    return header_frames


def _rgb8(arr: np.ndarray, bits: int) -> np.ndarray:
    """Colour samples as uint8 (deeper colour is reduced to its top 8 bits)."""
    if arr.dtype == np.uint8:
        return arr
    bits = min(max(int(bits or 8), 8), arr.dtype.itemsize * 8)
    return np.clip(np.asarray(arr, dtype=np.int64) >> (bits - 8), 0, 255).astype(np.uint8)


def ybr_to_rgb(ybr: np.ndarray) -> np.ndarray:
    """Full-range YCbCr (DICOM YBR_FULL, PS3.3 C.7.6.3.1.2; the JFIF matrix) to
    RGB, both (rows, cols, 3) uint8."""
    from PIL import Image

    ybr = np.ascontiguousarray(ybr, dtype=np.uint8)
    img = Image.frombuffer("YCbCr", (ybr.shape[1], ybr.shape[0]), ybr.tobytes(),
                           "raw", "YCbCr", 0, 1)
    return np.array(img.convert("RGB"))


def _display_frame(arr: np.ndarray, photometric: str, ds: Dataset) -> np.ndarray:
    """A decoded frame as the pipeline wants it: grey stored values (rows, cols)
    or 8-bit RGB (rows, cols, 3)."""
    if arr.ndim == 2:
        if photometric == "PALETTE COLOR":
            from pydicom.pixels import apply_color_lut

            rgb = np.asarray(apply_color_lut(arr, ds))
            if rgb.ndim != 3 or rgb.shape[2] < 3:
                raise DicomError("decode_failed", f"unexpected pixel shape {rgb.shape}")
            return _rgb8(rgb[..., :3], rgb.dtype.itemsize * 8)
        return arr
    if arr.ndim == 3 and arr.shape[2] == 3:
        bits = _int(ds.get("BitsStored"), None) or arr.dtype.itemsize * 8
        if photometric == "RGB":
            return _rgb8(arr, bits)
        if photometric in ("YBR_FULL", "YBR_FULL_422"):
            return ybr_to_rgb(_rgb8(arr, bits))
        raise DicomError(
            "unsupported_photometric",
            f"the picture uses a colour format BALM cannot show ({photometric or 'unnamed'})")
    raise DicomError("decode_failed", f"unexpected pixel shape {arr.shape}")


def is_colour(frame: np.ndarray) -> bool:
    """True for a colour frame ((rows, cols, 3) RGB), False for a grey one."""
    return getattr(frame, "ndim", 2) == 3


def pixel_frames(ds: Dataset) -> np.ndarray:
    """EVERY frame decoded at once: (frames, rows, cols) for grey pictures,
    (frames, rows, cols, 3) uint8 RGB for colour ones. Fine for a slice or a
    short loop; code that serves pictures uses Pixels and one frame at a time."""
    px = Pixels(ds)
    return np.stack([px.frame(i) for i in range(px.frames)])


def to_uint16(frame: np.ndarray, meta_slope: float, meta_intercept: float,
              signed: bool) -> tuple[np.ndarray, float, float]:
    """Map one decoded frame into uint16 storage, adjusting the intercept for
    signed inputs so `stored * slope + intercept` stays the modality value."""
    if signed:
        off = np.asarray(frame, dtype=np.int32) + 32768
        off = np.clip(off, 0, 65535)
        return off.astype(np.uint16), meta_slope, meta_intercept - 32768.0 * meta_slope
    u16 = np.clip(np.asarray(frame, dtype=np.int64), 0, 65535)
    return u16.astype(np.uint16), meta_slope, meta_intercept


# ------------------------------------------------------- VOI window (PS3.3)
def voi_linear(x, center: float, width: float) -> float:
    """LINEAR VOI per PS3.3 C.11.2.1.2.1 — the lower bound is INCLUSIVE
    (v <= lo -> ymin) and the upper bound EXCLUSIVE (v > hi -> ymax)."""
    if width < 1:
        width = 1.0
    if width == 1:
        return 0.0 if x <= center - 0.5 else 1.0
    lo = center - 0.5 - (width - 1) / 2.0
    hi = center - 0.5 + (width - 1) / 2.0
    if x <= lo:
        return 0.0
    if x > hi:
        return 1.0
    return (x - lo) / (width - 1)


def auto_window(u16: np.ndarray, slope: float, intercept: float) -> tuple[float, float]:
    """Percentile auto window (0.5%..99.5%) on modality values; matches the
    client-side autoWindow so previews agree."""
    mod = u16.astype(np.float64) * slope + intercept
    lo, hi = np.percentile(mod, [0.5, 99.5])
    if hi <= lo:
        hi = lo + 1.0
    return (lo + hi) / 2.0 + 0.5, float(hi - lo + 1.0)


def render_8bit(u16: np.ndarray, slope: float, intercept: float,
                center: float, width: float, *, invert: bool) -> np.ndarray:
    """Windowed 8-bit render (for thumbnails and the pictures the AI read sends).
    A colour frame (rows, cols, 3) keeps its shape: the window is applied to
    each channel, and COLOUR_WINDOW leaves the colours exactly as they are."""
    mod = u16.astype(np.float64) * slope + intercept
    lo = center - 0.5 - (width - 1) / 2.0
    hi = center - 0.5 + (width - 1) / 2.0
    if width < 1:
        width = 1.0
    if width == 1:
        t = (mod > center - 0.5).astype(np.float64)
    else:
        t = np.clip((mod - lo) / (width - 1), 0.0, 1.0)
    y = np.rint(t * 255.0)
    if invert:
        y = 255.0 - y
    return np.clip(y, 0, 255).astype(np.uint8)


def is_monochrome1(photometric: str | None) -> bool:
    return str(photometric or "").upper() == "MONOCHROME1"


# ------------------------------------------------------------------ PNG IO
def encode_png16(u16: np.ndarray, *, slope: float, intercept: float,
                 photometric: str, window: tuple[float, float] | None = None,
                 pixel_spacing: tuple[float, float] | None = None) -> bytes:
    """16-bit grayscale PNG with BALM metadata in tEXt chunks (the client PNG
    decoder reads these back; see static/lanes/imaging/lut.js frameMeta)."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    img = Image.fromarray(np.ascontiguousarray(u16))  # uint16 -> mode I;16
    info = PngInfo()
    info.add_text("balm:rescale_slope", _num(slope))
    info.add_text("balm:rescale_intercept", _num(intercept))
    info.add_text("balm:photometric", str(photometric or "MONOCHROME2").upper())
    if window is not None:
        info.add_text("balm:wl", f"{_num(window[0])},{_num(window[1])}")
        info.add_text("balm:windowed", "false")  # samples are raw, window is a hint
    if pixel_spacing is not None:
        info.add_text("balm:pixel_spacing", f"{_num(pixel_spacing[0])},{_num(pixel_spacing[1])}")
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


def encode_png_rgb(rgb: np.ndarray, *,
                   pixel_spacing: tuple[float, float] | None = None) -> bytes:
    """8-bit RGB PNG of a colour frame, with the same BALM tEXt chunks as the
    grey frames (the samples are the colours themselves: no rescale, and the
    window is a display contrast only)."""
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    img = Image.fromarray(np.ascontiguousarray(rgb, dtype=np.uint8), mode="RGB")
    info = PngInfo()
    info.add_text("balm:rescale_slope", "1")
    info.add_text("balm:rescale_intercept", "0")
    info.add_text("balm:photometric", "RGB")
    info.add_text("balm:wl", f"{_num(COLOUR_WINDOW[0])},{_num(COLOUR_WINDOW[1])}")
    info.add_text("balm:windowed", "false")
    if pixel_spacing is not None:
        info.add_text("balm:pixel_spacing", f"{_num(pixel_spacing[0])},{_num(pixel_spacing[1])}")
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


def encode_png8(arr8: np.ndarray, *, max_width: int = 256,
                max_side: int | None = None) -> bytes:
    """8-bit PNG — grayscale for a (rows, cols) array, RGB for a (rows, cols, 3)
    one — optionally downscaled: to `max_width` (thumbnails), or, when
    `max_side` is given, so that the LONGER side fits it (the AI read: a tall
    X-ray is limited by its height, not its width). Never upscaled."""
    from PIL import Image

    arr8 = np.ascontiguousarray(arr8, dtype=np.uint8)
    img = Image.fromarray(arr8, mode="RGB" if arr8.ndim == 3 else "L")
    if max_side is not None:
        longest = max(img.width, img.height)
        if longest > max_side:
            scale = max_side / longest
            img = img.resize((max(1, round(img.width * scale)),
                              max(1, round(img.height * scale))))
    elif img.width > max_width:
        h = max(1, round(img.height * max_width / img.width))
        img = img.resize((max_width, h))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ------------------------------------------------------------- header facts
# What the AI read tells the model about a series, beyond its description
# (ERRATA E18). Read from one stored instance's header at read time, so studies
# indexed before E18 have them too. Free text only; never a name or an id.
_PLANES = ("sagittal", "coronal", "axial")
_REQUEST_TAGS = (
    ("reason", ("ReasonForStudy", "ReasonForTheRequestedProcedure", "ReasonForVisit")),
    ("history", ("AdditionalPatientHistory",)),
    ("diagnosis", ("AdmittingDiagnosesDescription",)),
    ("requested", ("RequestedProcedureDescription",)),
    ("protocol", ("ProtocolName",)),
    ("view", ("ViewPosition",)),
    ("laterality", ("ImageLaterality", "Laterality")),
)
_SIDES = {"L": "left", "R": "right", "B": "both sides"}


def plane_of(orientation) -> str | None:
    """Slice plane from ImageOrientationPatient (row and column direction
    cosines): the axis the slice normal points along. None when absent/invalid."""
    try:
        v = [float(x) for x in orientation]
    except (TypeError, ValueError):
        return None
    if len(v) != 6:
        return None
    row, col = v[:3], v[3:]
    normal = (row[1] * col[2] - row[2] * col[1],
              row[2] * col[0] - row[0] * col[2],
              row[0] * col[1] - row[1] * col[0])
    mag = [abs(c) for c in normal]
    top = max(mag)
    if top < 1e-6:
        return None
    name = _PLANES[mag.index(top)]
    return name if top >= 0.9 else f"oblique, closest to {name}"


def header_facts(data: bytes) -> dict:
    """{plane, reason, history, diagnosis, requested, protocol, view, laterality}
    of one instance, each present only when its header carries it. Never raises."""
    try:
        ds = dcmread(io.BytesIO(data), force=True, stop_before_pixels=True)
    except Exception:  # noqa: BLE001 — a header that cannot be read adds nothing
        return {}
    out: dict = {}
    try:
        plane = plane_of(ds.get("ImageOrientationPatient"))
    except Exception:  # noqa: BLE001
        plane = None
    if plane:
        out["plane"] = plane
    for key, tags in _REQUEST_TAGS:
        for tag in tags:
            try:
                value = ds.get(tag)
                text = value if isinstance(value, str) else _first(value, str, None)
            except Exception:  # noqa: BLE001 — one malformed element is skipped
                text = None
            text = " ".join(str(text or "").split())
            if text:
                out[key] = _SIDES.get(text.upper(), text) if key == "laterality" else text[:600]
                break
    return out


def _num(v: float) -> str:
    f = float(v)
    return str(int(f)) if float(f).is_integer() else repr(round(f, 6))


# ------------------------------------------------------------------ de-ident
def text_may_be_in_picture(ds: Dataset) -> bool:
    """True when something about this file suggests that text which could
    identify the person is drawn into its picture: its header says so
    (burned_in), it is of a kind that usually has it (ultrasound, endoscopy,
    saved screens, photographs; a file that names no kind counts as "other"),
    or the picture is in colour."""
    try:
        kind = (str(_first(ds.get("Modality"), str, "") or "OT").upper() or "OT")[:2]
        photometric = str(_first(ds.get("PhotometricInterpretation"), str, "")
                          or "MONOCHROME2").strip().upper()
    except Exception:  # noqa: BLE001 — a header that cannot be read vouches for nothing
        return True
    return (burned_in(ds) or kind in TEXT_IN_PICTURE_MODALITIES
            or photometric not in ("MONOCHROME1", "MONOCHROME2"))


def _strip_identifiers(ds: Dataset) -> None:
    """Remove what the "name removed" export takes out (the rules above
    DEID_DROP_TAGS) from `ds` and from every item of every sequence in it, at
    any depth."""
    for tag in list(ds.keys()):
        if tag.is_private or int(tag) in _DEID_DROP or 0x6000 <= tag.group <= 0x60FF:
            del ds[tag]
            continue
        vr = getattr(ds.get_item(tag), "VR", None)
        if vr in (None, "UN"):
            # not yet decoded (implicit VR, or written as "unknown"): a
            # sequence is recognised by its tag, as pydicom does on reading it
            try:
                vr = dictionary_VR(tag)
            except KeyError:
                continue
        if vr in _NAME_VRS:
            del ds[tag]       # a name under a tag the dictionary does not know
            continue
        if vr != "SQ":
            continue
        try:
            items = list(ds[tag].value)
        except Exception:  # noqa: BLE001 — a sequence that cannot be read cannot be checked
            del ds[tag]
            continue
        for item in items:
            _strip_identifiers(item)


def deidentified_bytes(ds: Dataset) -> bytes:
    """Re-serialize an instance with what identifies the person stripped from
    its data, at every level of the dataset (the rules above DEID_DROP_TAGS
    say what goes and what is kept). The picture is not touched, so text drawn
    into it is still there, and the file is honest about that: Patient Identity
    Removed (0012,0062) vouches for the attributes AND the pixel data, so it is
    "YES" only when nothing suggests text in the picture (text_may_be_in_picture)
    and "NO" otherwise; the de-identification method says what was done."""
    in_picture = text_may_be_in_picture(ds)
    _strip_identifiers(ds)
    meta = getattr(ds, "file_meta", None)
    if meta is not None:
        for tag in [t for t in meta.keys() if int(t) in _FILE_META_DROP]:
            del meta[tag]
    ds.PatientIdentityRemoved = "NO" if in_picture else "YES"
    ds.DeidentificationMethod = [
        "BALM: identifying attributes and private tags removed",
        "Pixel data unchanged: text in the picture is not removed",
    ]
    buf = io.BytesIO()
    try:
        ds.save_as(buf, enforce_file_format=True)
    except Exception:  # noqa: BLE001 — older pydicom signatures
        ds.save_as(buf)
    return buf.getvalue()
