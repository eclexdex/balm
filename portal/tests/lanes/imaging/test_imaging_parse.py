"""DICOM parse edge cases: magic, implicit VR fallback, transfer syntaxes, tags."""
from __future__ import annotations

import io

import pytest

import imaging_synthetic as synth
from balm.lanes.imaging.engine import dicom


def test_dicm_preamble_detected():
    data = synth.make_ct(slices=1)[0]
    assert data[128:132] == b"DICM"
    assert dicom.has_dicm_preamble(data)
    assert dicom.looks_like_dicom(data)


def test_implicit_vr_without_preamble_still_parses():
    """Strip the preamble+meta from an IMPLICIT VR dataset: the magic-less
    fallback must still parse it and report the implicit syntax."""
    from pydicom.uid import ImplicitVRLittleEndian
    full = synth.make_mr(slices=1)[0]
    ds = dicom.dcmread(io.BytesIO(full))
    ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    body = buf.getvalue()[132:]  # cut preamble + file meta group
    assert not dicom.has_dicm_preamble(body)
    assert dicom.looks_like_dicom(body)
    ds2 = dicom.load_dataset(body)
    meta = dicom.parse_meta(ds2)
    assert meta.modality == "MR"
    assert meta.transfer_syntax == dicom.IMPLICIT_VR_LE


def test_random_bytes_are_a_per_file_error_not_a_crash():
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(b"just some text, definitely not dicom" * 4)
    assert e.value.code == "not_dicom"


def test_png_bytes_rejected():
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200)
    assert e.value.code == "not_dicom"


def test_lossless_jpeg_transfer_syntax_is_unsupported_with_clear_code():
    """Lossless JPEG has no decoder in the project's dependencies (the ordinary
    lossy JPEG that ultrasound uses is opened: test_imaging_compressed.py)."""
    fake = synth.make_unsupported("1.2.840.10008.1.2.4.70")
    assert dicom.has_dicm_preamble(fake)
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(fake)
    assert e.value.code == "unsupported_transfer_syntax"
    assert "1.2.840.10008.1.2.4.70" in e.value.message


def test_a_jpeg_header_with_no_picture_in_it_is_said_as_such():
    """…4.50 is a format BALM opens, so a file in it that carries no pixel
    data is "holds no picture", not "a format BALM cannot open"."""
    fake = synth.make_jpeg_fake()
    meta = dicom.parse_file(fake)                 # the header itself parses
    assert meta.transfer_syntax == "1.2.840.10008.1.2.4.50"
    with pytest.raises(dicom.DicomError) as e:
        dicom.Pixels(meta.dataset)
    assert e.value.code == "no_pixel_data"
    assert e.value.message == "the file holds no picture"


def test_supported_syntaxes_are_pinned():
    """Uncompressed, plus the compressed formats the pinned dependencies can
    decode: JPEG baseline and extended (libjpeg), JPEG 2000 (OpenJPEG), RLE
    (pydicom). Lossless JPEG (.57, .70), JPEG-LS (.80, .81) and video are not
    in the set: nothing installed decodes them."""
    assert dicom.UNCOMPRESSED_TRANSFER_SYNTAXES == {
        "1.2.840.10008.1.2", "1.2.840.10008.1.2.1",
        "1.2.840.10008.1.2.1.99", "1.2.840.10008.1.2.2",
    }
    assert dicom.COMPRESSED_TRANSFER_SYNTAXES == {
        "1.2.840.10008.1.2.4.50", "1.2.840.10008.1.2.4.51",
        "1.2.840.10008.1.2.4.90", "1.2.840.10008.1.2.4.91",
        "1.2.840.10008.1.2.5",
    }
    assert dicom.SUPPORTED_TRANSFER_SYNTAXES == (
        dicom.UNCOMPRESSED_TRANSFER_SYNTAXES | dicom.COMPRESSED_TRANSFER_SYNTAXES)
    for ts in ("1.2.840.10008.1.2.4.57", "1.2.840.10008.1.2.4.70",
               "1.2.840.10008.1.2.4.80", "1.2.840.10008.1.2.4.81",
               "1.2.840.10008.1.2.4.100", "1.2.840.10008.1.2.4.102"):
        assert ts not in dicom.SUPPORTED_TRANSFER_SYNTAXES


def test_parse_meta_reads_ct_fields():
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]))
    m = dicom.parse_meta(ds)
    assert m.modality == "CT"
    assert m.study_date == "2026-03-01"
    assert m.slope == 1.0 and m.intercept == -1024.0
    assert m.window_center == 40 and m.window_width == 400
    assert m.pixel_spacing == (0.7, 0.7)
    assert m.photometric == "MONOCHROME2"
    assert m.signed is False
    assert m.frame_count == 1
    assert m.patient_ref == "SYN-CT"


def test_study_date_with_time_variant_normalizes():
    ds = dicom.dcmread(io.BytesIO(synth.make_mr(slices=1)[0]))
    ds.StudyDate = "20260410123000"  # datetime-shaped input must not mangle
    m = dicom.parse_meta(ds)
    assert m.study_date.startswith("2026-04-10")


def test_multi_frame_us_metadata():
    ds = dicom.dcmread(io.BytesIO(synth.make_us_multiframe(frames=6)[0]))
    m = dicom.parse_meta(ds)
    assert m.modality == "US"
    assert m.frame_count == 6
    assert m.frame_time_ms == 40.0
    assert m.bits_allocated == 8
    assert m.photometric == "MONOCHROME2"


def test_monochrome1_cr_metadata():
    ds = dicom.dcmread(io.BytesIO(synth.make_cr_monochrome1()[0]))
    m = dicom.parse_meta(ds)
    assert m.modality == "CR"
    assert m.photometric == "MONOCHROME1"
    assert dicom.is_monochrome1(m.photometric)
    assert not dicom.is_monochrome1("MONOCHROME2")


def test_missing_uids_is_a_clear_error():
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]))
    del ds.StudyInstanceUID
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_meta(ds)
    assert e.value.code == "missing_uids"


def test_missing_geometry_is_rejected():
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]))
    del ds.Rows
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_meta(ds)
    assert e.value.code == "missing_geometry"


def test_multivalue_window_takes_first_value():
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]))
    ds.WindowCenter = [40, 400]
    ds.WindowWidth = [400, 40]
    m = dicom.parse_meta(ds)
    assert m.window_center == 40 and m.window_width == 400


def test_rescale_slope_zero_is_not_trusted():
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]))
    ds.RescaleSlope = 0
    m = dicom.parse_meta(ds)
    assert m.slope == 1.0


def test_refusal_messages_are_plain_words():
    """QA 2026-11-09: per-file messages say what is wrong and what to do, in
    words a patient can act on; the technical id stays at the end."""
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(synth.make_unsupported("1.2.840.10008.1.2.4.80"))
    msg = e.value.message
    assert "compressed format (JPEG-LS)" in msg
    assert "uncompressed copy" in msg
    assert msg.rstrip(")").endswith("1.2.840.10008.1.2.4.80")
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(b"holiday photo, not a scan" * 8)
    assert e.value.message == "this is not a medical image (DICOM) file"
    assert dicom.compression_name("1.2.840.10008.1.2.4.90") == "JPEG 2000"
    assert dicom.compression_name("1.2.840.10008.1.2.4.70") == "lossless JPEG"
    assert dicom.compression_name("1.2.840.10008.1.2.5") == "RLE"
