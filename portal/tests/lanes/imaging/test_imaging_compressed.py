"""Compressed and colour pictures: what hospitals actually hand out.

JPEG baseline / extended, JPEG 2000 and RLE are opened; grey and colour;
single pictures and clips. Every file here is synthetic: invented pixels,
compressed in the test with the encoders the project already has (Pillow for
JPEG and JPEG 2000, pydicom for RLE).
"""
from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

import imaging_synthetic as synth
from balm.core import blobs as blobs_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.lanes.imaging.engine import dicom, readplan, store
from imaging_conftest import first_study, upload_files

LOSSLESS = (synth.JPEG_2000_LOSSLESS, synth.RLE_LOSSLESS)
LOSSY = (synth.JPEG_BASELINE, synth.JPEG_EXTENDED, synth.JPEG_2000)
OPENED = LOSSY + LOSSLESS
REFUSED = (synth.JPEG_LOSSLESS, synth.JPEG_LOSSLESS_SV1, synth.JPEG_LS_LOSSLESS,
           synth.JPEG_LS_NEAR, "1.2.840.10008.1.2.4.100")


def _frames(data: bytes) -> list[np.ndarray]:
    px = dicom.Pixels(dicom.load_dataset(data))
    return [px.frame(i) for i in range(px.frames)]


def _close(got: np.ndarray, want: np.ndarray, ts: str) -> None:
    """Lossless formats give the picture back exactly; lossy ones nearly."""
    assert got.shape == want.shape
    diff = np.abs(got.astype(np.int64) - want.astype(np.int64))
    if ts in LOSSLESS:
        assert int(diff.max()) == 0
    else:
        assert float(diff.mean()) < 1.5, f"mean error {diff.mean():.2f}"


def _colours_right(rgb: np.ndarray) -> None:
    """The red block is red, the green one green, the blue one blue: catches a
    channel swap and a YCbCr picture shown without conversion (which is pink
    and green all over)."""
    for got, want in zip(synth.block_colours(rgb), (synth.RED, synth.GREEN, synth.BLUE)):
        assert max(abs(g - w) for g, w in zip(got, want)) <= 6, (got, want)


def _blobs(harness):
    return blobs_mod.BlobStore(harness.settings.data_dir)


def _ukey(ac):
    return crypto_mod.keyring.for_user(ac.user["id"])


# ---------------------------------------------------------------- the pinned set
def test_every_opened_format_has_its_decoder_installed():
    """The supported set promises these five. If a build of Pillow came without
    libjpeg or OpenJPEG the promise would be empty: fail here, not at a bedside."""
    from pydicom.pixels import get_decoder

    assert set(OPENED) == set(dicom.COMPRESSED_TRANSFER_SYNTAXES)
    for ts in OPENED:
        assert get_decoder(ts).is_available, ts


def test_formats_without_an_installed_decoder_stay_out_of_the_set():
    """Lossless JPEG and JPEG-LS need a decoder the project does not ship
    (production installs offline from a fixed wheel folder)."""
    from pydicom.pixels import get_decoder

    for ts in REFUSED[:4]:
        assert ts not in dicom.SUPPORTED_TRANSFER_SYNTAXES
        assert not get_decoder(ts).is_available, (
            f"a decoder for {ts} is installed now: support it and move it into the set")


# ---------------------------------------------------------------- every format, grey and colour
@pytest.mark.parametrize("ts", OPENED)
@pytest.mark.parametrize("frames", [1, 4])
def test_grey_pictures_decode(ts, frames):
    data, source = synth.make_compressed(ts, frames=frames)
    got = _frames(data)
    assert len(got) == frames
    for i, frame in enumerate(got):
        assert frame.ndim == 2 and frame.dtype == np.uint8
        _close(frame, source[i], ts)
    if frames > 1:
        assert not np.array_equal(got[0], got[-1]), "each frame is its own picture"


@pytest.mark.parametrize("ts", OPENED)
@pytest.mark.parametrize("frames", [1, 3])
def test_colour_pictures_decode_to_rgb(ts, frames):
    data, source = synth.make_compressed(ts, colour=True, frames=frames)
    got = _frames(data)
    assert len(got) == frames
    for i, frame in enumerate(got):
        assert frame.shape == source[i].shape and frame.dtype == np.uint8
        _close(frame, source[i], ts)
        _colours_right(frame)
    if frames > 1:
        assert not np.array_equal(got[0], got[-1])


@pytest.mark.parametrize("ts", LOSSLESS)
def test_sixteen_bit_grey_survives_lossless_compression_exactly(ts):
    data, source = synth.make_compressed(ts, bits=16, frames=2)
    got = _frames(data)
    assert got[0].dtype == np.uint16 and int(got[0].max()) > 255
    assert np.array_equal(np.stack(got), source)


@pytest.mark.parametrize("ts,photometric", [
    (synth.JPEG_BASELINE, "YBR_FULL_422"),     # the usual ultrasound form
    (synth.JPEG_BASELINE, "YBR_FULL"),
    (synth.JPEG_BASELINE, "RGB"),              # RGB stream, Adobe marker
    (synth.JPEG_2000_LOSSLESS, "RGB"),
    (synth.JPEG_2000_LOSSLESS, "YBR_RCT"),     # reversible colour transform
    (synth.JPEG_2000, "YBR_ICT"),              # irreversible colour transform
    (synth.RLE_LOSSLESS, "RGB"),
])
def test_each_colour_model_comes_out_in_the_right_colours(ts, photometric):
    data, source = synth.make_compressed(ts, colour=True, photometric=photometric)
    assert str(dicom.load_dataset(data).PhotometricInterpretation) == photometric
    frame = _frames(data)[0]
    _colours_right(frame)
    assert float(np.abs(frame.astype(int) - source[0].astype(int)).mean()) < 1.5


def test_a_jpeg_labelled_rgb_over_a_ycbcr_stream_is_still_shown_in_true_colours():
    """Scanners write "RGB" over an ordinary YCbCr JPEG as often as not. Going
    by the header alone shows the picture pink and green."""
    data, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True, photometric="RGB",
                                    stream="ycbcr")
    _colours_right(_frames(data)[0])


@pytest.mark.parametrize("photometric,planar", [("RGB", 0), ("RGB", 1), ("YBR_FULL", 0)])
def test_uncompressed_colour_pictures_decode_to_rgb(photometric, planar):
    data, source = synth.make_colour_native(photometric, planar=planar, frames=2)
    got = _frames(data)
    assert len(got) == 2
    for i, frame in enumerate(got):
        assert frame.shape == source[i].shape and frame.dtype == np.uint8
        _colours_right(frame)
        assert int(np.abs(frame.astype(int) - source[i].astype(int)).max()) <= 3


def test_a_palette_picture_is_shown_through_its_palette():
    data, rgb = synth.make_palette()
    frame = _frames(data)[0]
    assert frame.shape == rgb.shape and np.array_equal(frame, rgb)


def test_a_clip_without_an_offset_table_gives_every_frame():
    """Most scanners leave the basic offset table empty; the frames are then
    found by walking the fragments."""
    data, source = synth.make_compressed(synth.JPEG_BASELINE, colour=True, frames=6, bot=False)
    got = _frames(data)
    assert len(got) == 6
    for i, frame in enumerate(got):
        assert float(np.abs(frame.astype(int) - source[i].astype(int)).mean()) < 1.5


def test_pixel_frames_still_returns_everything_at_once():
    grey, gsrc = synth.make_compressed(synth.RLE_LOSSLESS, frames=3)
    assert np.array_equal(dicom.pixel_frames(dicom.load_dataset(grey)), gsrc)
    colour, csrc = synth.make_compressed(synth.RLE_LOSSLESS, colour=True, frames=2)
    assert np.array_equal(dicom.pixel_frames(dicom.load_dataset(colour)), csrc)


# ---------------------------------------------------------------- refusals
@pytest.mark.parametrize("ts,name", [
    (synth.JPEG_LOSSLESS, "lossless JPEG"), (synth.JPEG_LOSSLESS_SV1, "lossless JPEG"),
    (synth.JPEG_LS_LOSSLESS, "JPEG-LS"), (synth.JPEG_LS_NEAR, "JPEG-LS"),
    ("1.2.840.10008.1.2.4.100", "video"),
])
def test_formats_without_a_decoder_are_refused_in_plain_words(ts, name):
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(synth.make_unsupported(ts))
    assert e.value.code == "unsupported_transfer_syntax"
    msg = e.value.message
    assert f"compressed format ({name})" in msg
    assert "BALM cannot open yet" in msg and "uncompressed copy" in msg
    assert msg.rstrip(")").endswith(ts), "the technical id stays at the end"


def test_twelve_bit_lossy_jpeg_is_refused_in_plain_words():
    """…4.51 allows 12-bit samples; libjpeg opens the 8-bit form only."""
    ds = dicom.dcmread(io.BytesIO(synth.make_compressed(synth.JPEG_EXTENDED)[0]))
    ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 12, 11
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    with pytest.raises(dicom.DicomError) as e:
        dicom.parse_file(buf.getvalue())
    assert e.value.code == "unsupported_transfer_syntax"
    assert "compressed format (12-bit JPEG)" in e.value.message
    assert "uncompressed copy" in e.value.message


def test_a_clip_cut_short_is_refused_as_incomplete():
    data, _ = synth.make_compressed(synth.JPEG_BASELINE, frames=3)
    ds = dicom.dcmread(io.BytesIO(data))
    ds.NumberOfFrames = 9                     # the header promises more than the data holds
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    with pytest.raises(dicom.DicomError) as e:
        dicom.Pixels(dicom.load_dataset(buf.getvalue()))
    assert e.value.code == "decode_failed"
    assert "incomplete" in e.value.message and "9" in e.value.message


@pytest.mark.parametrize("ts", [synth.JPEG_BASELINE, synth.JPEG_2000_LOSSLESS])
def test_a_stream_whose_size_is_not_the_stated_size_is_refused_before_decoding(ts):
    data, _ = synth.make_compressed(ts)
    ds = dicom.dcmread(io.BytesIO(data))
    ds.Rows = int(ds.Rows) + 8
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    px = dicom.Pixels(dicom.load_dataset(buf.getvalue()))
    with pytest.raises(dicom.DicomError) as e:
        px.frame(0)
    assert e.value.code == "decode_failed"
    assert "the file says" in e.value.message


@pytest.mark.parametrize("ts", OPENED)
def test_a_compressed_file_may_not_claim_a_picture_past_the_size_limit(ts, monkeypatch):
    """A compressed file can state any size in a few bytes. The decoded size
    of one picture is bounded before anything is decoded."""
    data, _ = synth.make_compressed(ts)                      # 48 x 64, one byte a pixel
    monkeypatch.setattr(dicom, "MAX_FRAME_BYTES", 48 * 64)
    assert dicom.Pixels(dicom.load_dataset(data)).frames == 1, "exactly at the limit is fine"
    monkeypatch.setattr(dicom, "MAX_FRAME_BYTES", 48 * 64 - 1)
    with pytest.raises(dicom.DicomError) as e:
        dicom.Pixels(dicom.load_dataset(data))
    assert e.value.code == "picture_too_large"
    assert dicom.MAX_FRAME_BYTES < 48 * 64
    # an uncompressed file carries every byte it claims, so the limit is not for it
    assert dicom.Pixels(dicom.load_dataset(synth.make_ct(slices=1)[0])).frames == 1


def test_the_size_limit_is_256_mb_a_picture():
    assert dicom.MAX_FRAME_BYTES == 256 * 1024 * 1024


def test_a_damaged_compressed_picture_is_a_per_file_error():
    data, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True)
    ds = dicom.dcmread(io.BytesIO(data))
    from pydicom.encaps import encapsulate
    ds.PixelData = encapsulate([b"\xff\xd8\xff\xe0 not a picture at all" * 4])
    ds["PixelData"].is_undefined_length = True
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    res = None
    with pytest.raises(dicom.DicomError) as e:
        res = dicom.Pixels(dicom.load_dataset(buf.getvalue())).frame(0)
    assert res is None and e.value.code == "decode_failed"


def test_an_implicit_file_without_a_preamble_now_decodes_too():
    from pydicom.uid import ImplicitVRLittleEndian

    ds = dicom.dcmread(io.BytesIO(synth.make_mr(slices=1)[0]))
    want = ds.pixel_array.copy()
    ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    body = buf.getvalue()[132:]               # no preamble, no file meta group
    px = dicom.Pixels(dicom.load_dataset(body))
    assert px.frames == 1 and np.array_equal(px.frame(0), want)


# ---------------------------------------------------------------- one frame at a time
def test_ingest_decodes_only_the_first_frame_of_a_clip(harness, ac, monkeypatch):
    """A real ultrasound clip is 180 colour frames of 1050 x 1400: 800 MB once
    decoded. Taking it in must not decode the clip, only its first picture."""
    asked: list[int] = []
    real = dicom.Pixels.frame

    def counting(self, index):
        asked.append(int(index))
        return real(self, index)

    monkeypatch.setattr(dicom.Pixels, "frame", counting)
    data, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True, frames=12, bot=False)
    job, _ = upload_files(ac, [("clip", data)])
    assert job["result"]["ok"] == 1
    assert asked == [0]
    st = first_study(ac)
    inst = st["series"][0]["instances"][0]
    assert inst["frames"] == 12 and st["frame_count"] == 12
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=7").status_code == 200
    assert asked == [0, 7], "looking at one frame decodes that frame and no other"


# ---------------------------------------------------------------- through the API
@pytest.mark.parametrize("ts", OPENED)
def test_a_compressed_colour_clip_uploads_and_every_frame_can_be_looked_at(harness, ac, ts):
    data, source = synth.make_compressed(ts, colour=True, frames=4, bot=False)
    job, body = upload_files(ac, [("clip.dcm", data)])
    assert body["accepted"] == 1 and job["status"] == "done"
    assert job["result"]["ok"] == 1 and job["result"]["errors"] == []
    assert job["result"]["studies"][0]["frames"] == 4
    st = first_study(ac)
    se = st["series"][0]
    assert se["modality"] == "US" and se["frame_count"] == 4
    assert se["photometric"] == "RGB", "the viewer is told what it is served"
    assert se["window"] == [128.0, 256.0], "a colour picture opens exactly as stored"
    assert se["fps"] == 25.0, "the cine speed comes from the file"
    inst = se["instances"][0]
    assert inst["frames"] == 4
    for i in range(4):
        r = ac.get(f"/api/imaging/frame/{inst['id']}?frame={i}")
        assert r.status_code == 200
        assert r.headers["X-Photometric"] == "RGB"
        assert float(r.headers["X-Rescale-Slope"]) == 1.0
        assert float(r.headers["X-Rescale-Intercept"]) == 0.0
        img = Image.open(io.BytesIO(r.content))
        assert img.mode == "RGB" and img.size == (source.shape[2], source.shape[1])
        got = np.asarray(img)
        _close(got, source[i], ts)
        _colours_right(got)
    thumb = Image.open(io.BytesIO(ac.get(f"/api/imaging/thumb/{inst['id']}").content))
    assert thumb.mode == "RGB" and thumb.width <= 256
    _colours_right(np.asarray(thumb.resize((source.shape[2], source.shape[1]))))


@pytest.mark.parametrize("ts", OPENED)
def test_a_compressed_grey_clip_uploads_and_keeps_the_grey_pipeline(harness, ac, ts):
    data, source = synth.make_compressed(ts, frames=3)
    job, _ = upload_files(ac, [("grey.dcm", data)])
    assert job["result"]["ok"] == 1
    se = first_study(ac)["series"][0]
    assert se["photometric"] == "MONOCHROME2" and se["frame_count"] == 3
    inst = se["instances"][0]
    for i in range(3):
        r = ac.get(f"/api/imaging/frame/{inst['id']}?frame={i}")
        assert r.status_code == 200 and r.headers["X-Photometric"] == "MONOCHROME2"
        img = Image.open(io.BytesIO(r.content))
        assert img.mode == "I;16"
        _close(np.asarray(img), source[i].astype(np.uint16), ts)
    assert Image.open(io.BytesIO(ac.get(f"/api/imaging/thumb/{inst['id']}").content)).mode == "L"


def test_one_study_holds_grey_xrays_and_a_colour_ultrasound_clip(harness, ac):
    """The real case: X-rays and ultrasound clips handed out as one study."""
    from pydicom.uid import generate_uid

    study = generate_uid(prefix="2.25.5900.")
    clip, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True, frames=5, bot=False,
                                    study_uid=study)
    xray = synth.make_cr_monochrome1(study_uid=study)[0]
    job, _ = upload_files(ac, [("clip", clip), ("xray", xray)])
    assert job["result"]["ok"] == 2 and job["result"]["errors"] == []
    st = first_study(ac)
    assert st["modalities"] == ["CR", "US"] and st["frame_count"] == 6
    kinds = {s["modality"]: s["photometric"] for s in st["series"]}
    assert kinds == {"CR": "MONOCHROME1", "US": "RGB"}


@pytest.mark.parametrize("ts", REFUSED)
def test_an_unsupported_format_is_reported_per_file_and_nothing_is_kept(harness, ac, ts):
    good, _ = synth.make_compressed(synth.JPEG_BASELINE)
    job, _ = upload_files(ac, [("cannot-open.dcm", synth.make_unsupported(ts)), ("fine.dcm", good)])
    assert job["result"]["ok"] == 1
    (err,) = job["result"]["errors"]
    assert err["code"] == "unsupported_transfer_syntax" and err["name"] == "cannot-open.dcm"
    assert "BALM cannot open yet" in err["message"] and ts in err["message"]
    assert len(_blobs(harness).list(ac.user["id"], kind="dicom")) == 1


def test_a_damaged_frame_inside_a_clip_is_said_for_that_picture_only(harness, ac):
    """Frames are decoded when they are looked at, so a damaged one shows up in
    the viewer, on that picture, and the others still open."""
    from pydicom.encaps import encapsulate

    data, source = synth.make_compressed(synth.JPEG_BASELINE, frames=3)
    ds = dicom.dcmread(io.BytesIO(data))
    px = dicom.Pixels(ds)
    parts = [px._frame_bytes(i) for i in range(3)]
    parts[1] = parts[1][:40]                                  # the middle frame is cut off
    ds.PixelData = encapsulate(parts)
    ds["PixelData"].is_undefined_length = True
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    job, _ = upload_files(ac, [("clip.dcm", buf.getvalue())])
    assert job["result"]["ok"] == 1
    inst = first_study(ac)["series"][0]["instances"][0]
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 200
    bad = ac.get(f"/api/imaging/frame/{inst['id']}?frame=1")
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "frame_unreadable"
    assert bad.json()["error"]["message"] == "this picture could not be read from its file"
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=2").status_code == 200
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=two").status_code == 400


# ---------------------------------------------------------------- the frame cache
def test_a_cached_colour_frame_is_served_as_stored_and_decoded_once(harness, ac):
    data, source = synth.make_compressed(synth.JPEG_2000_LOSSLESS, colour=True, frames=3)
    upload_files(ac, [("clip.dcm", data)])
    inst = first_study(ac)["series"][0]["instances"][0]
    uid, blobs, ukey = ac.user["id"], _blobs(harness), _ukey(ac)
    p1, h1 = store.frame_png(uid, ukey, blobs, inst["id"], 2)
    rows = db_mod.get_db().execute(
        "SELECT blob_id FROM imaging_frames WHERE instance_id=?", (inst["id"],)).fetchall()
    assert len(rows) == 1
    assert blobs.get(uid, rows[0]["blob_id"]) == p1, "what is served is the cached file itself"
    p2, h2 = store.frame_png(uid, ukey, blobs, inst["id"], 2)
    assert p1 == p2 and h1 == h2
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM imaging_frames WHERE instance_id=?", (inst["id"],)).fetchone()[0] == 1
    # engine callers get the colours and a meta that says what they are
    arr, meta = store.frame_data(uid, ukey, blobs, inst["id"], 2)
    assert arr.dtype == np.uint8 and np.array_equal(arr, source[2])
    assert meta["photometric"] == "RGB" and meta["colour"] is True
    assert (meta["slope"], meta["intercept"]) == (1.0, 0.0)
    assert tuple(meta["window"]) == dicom.COLOUR_WINDOW
    fresh, meta0 = store.frame_data(uid, ukey, blobs, inst["id"], 0)      # not cached yet
    assert np.array_equal(fresh, source[0]) and meta0 == meta


def test_a_cached_grey_frame_keeps_its_samples_and_headers(harness, ac):
    data, source = synth.make_compressed(synth.RLE_LOSSLESS, bits=16, frames=2)
    upload_files(ac, [("grey16.dcm", data)])
    inst = first_study(ac)["series"][0]["instances"][0]
    uid, blobs, ukey = ac.user["id"], _blobs(harness), _ukey(ac)
    first, _ = store.frame_data(uid, ukey, blobs, inst["id"], 1)           # decodes and caches
    again, meta = store.frame_data(uid, ukey, blobs, inst["id"], 1)        # from the cache
    assert first.dtype == np.uint16 and np.array_equal(first, source[1])
    assert np.array_equal(again, source[1]) and meta["photometric"] == "MONOCHROME2"
    png, headers = store.frame_png(uid, ukey, blobs, inst["id"], 1)
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(png))), source[1])
    assert headers["X-Photometric"] == "MONOCHROME2"


def test_uploading_the_same_picture_again_leaves_no_cached_frames_behind(harness, ac):
    """QA 2026-11-09: a re-upload replaced the instance but left the frame
    files cached from the first copy in storage for good."""
    data, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True, frames=4)
    uid, blobs = ac.user["id"], _blobs(harness)
    upload_files(ac, [("clip.dcm", data)])
    inst = first_study(ac)["series"][0]["instances"][0]
    for i in range(4):
        assert ac.get(f"/api/imaging/frame/{inst['id']}?frame={i}").status_code == 200
    assert len(blobs.list(uid, kind="dicom_frame")) == 5        # 4 frames + the thumbnail
    assert len(blobs.list(uid, kind="dicom")) == 1

    job, _ = upload_files(ac, [("clip-again.dcm", data)])
    assert job["result"]["ok"] == 1
    again = first_study(ac)["series"][0]["instances"][0]
    assert again["id"] != inst["id"] and again["frames"] == 4
    assert len(blobs.list(uid, kind="dicom_frame")) == 1, "only the new thumbnail is left"
    assert len(blobs.list(uid, kind="dicom")) == 1, "and one original"
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM imaging_frames WHERE user_id=?", (uid,)).fetchone()[0] == 0
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 404
    assert ac.get(f"/api/imaging/frame/{again['id']}?frame=3").status_code == 200


def test_deleting_a_colour_study_removes_its_cached_frames(harness, ac):
    data, _ = synth.make_compressed(synth.RLE_LOSSLESS, colour=True, frames=2)
    upload_files(ac, [("clip.dcm", data)])
    st = first_study(ac)
    inst = st["series"][0]["instances"][0]
    for i in range(2):
        ac.get(f"/api/imaging/frame/{inst['id']}?frame={i}")
    assert ac.delete(f"/api/imaging/studies/{st['id']}").status_code == 200
    blobs = _blobs(harness)
    assert blobs.list(ac.user["id"], kind="dicom_frame") == []
    assert blobs.list(ac.user["id"], kind="dicom") == []


def test_a_colour_study_exports_as_a_deidentified_zip(harness, ac):
    import zipfile

    data, _ = synth.make_compressed(synth.JPEG_BASELINE, colour=True, frames=2)
    upload_files(ac, [("clip.dcm", data)])
    st = first_study(ac)
    r = ac.get(f"/api/imaging/studies/{st['id']}/export")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    (name,) = [n for n in zf.namelist() if n.endswith(".dcm")]
    out = zf.read(name)
    assert b"SYNTHETIC^PATIENT" not in out and b"SYN-CMP" not in out
    assert len(_frames(out)) == 2, "the exported file still opens"
    # the file details are stripped, but a name drawn into an ultrasound picture
    # is part of the picture: the export says so instead of promising more
    import json
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["pictures_may_show_identifiers"] is True
    assert "inside the picture itself" in manifest["note"]
    assert store.EXPORT_CAUTION in manifest["note"] and store.EXPORT_WARNING in manifest["note"]
    readme = " ".join(zf.read("README.txt").decode().split())
    assert readme.index("LOOK BEFORE YOU SHARE") < readme.index("What is in this zip"), "the warning comes first"
    assert store.EXPORT_WARNING in readme and store.EXPORT_CAUTION in readme


# ---------------------------------------------------------------- "Download (name removed)" is honest
# The download strips fields of the file. A name drawn into a picture (usual
# on ultrasound) is still there, and nothing here tries to remove it: every
# place that describes the download says so, and a study where it is likely is
# flagged so the page can warn beside the button.
def _export(ac, study_id: str):
    """(the zip, its manifest, its README as one line of text)."""
    import json
    import zipfile

    r = ac.get(f"/api/imaging/studies/{study_id}/export")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    text = zf.read("README.txt").decode()
    assert max(len(line) for line in text.splitlines()) <= 78, "wrapped for a plain text viewer"
    return zf, json.loads(zf.read("manifest.json")), " ".join(text.split())


def _listed(ac) -> dict:
    return {s["id"]: s for s in ac.get("/api/imaging/studies").json()["data"]["studies"]}


def test_the_caution_says_what_the_download_cannot_do():
    text = store.EXPORT_CAUTION
    assert "Names removed from the file's data may still be visible inside the pictures themselves" in text
    assert "especially ultrasound" in text
    assert "look through the pictures before you share them" in text
    assert "inside the picture itself" in store.EXPORT_WARNING
    # the route that serves the download describes it the same way
    from balm.lanes.imaging import routes
    doc = " ".join(routes.export_study.__doc__.split())
    assert "may still be visible inside the pictures themselves, especially ultrasound" in doc
    assert "look through the pictures before sharing" in doc
    assert "no redaction of them is attempted" in doc


def test_a_grey_ct_export_carries_the_caution_without_the_warning(harness, ac, ct_study):
    zf, manifest, readme = _export(ac, ct_study["id"])
    assert "pictures_may_show_identifiers" not in manifest
    assert "inside the picture itself" not in manifest["note"]
    # every export says what it cannot do, in the zip itself
    assert store.EXPORT_CAUTION in manifest["note"] and store.EXPORT_CAUTION in readme
    assert "LOOK BEFORE YOU SHARE" not in readme and store.EXPORT_WARNING not in readme
    # the README lists plainly what was removed and what is still inside
    assert readme.index("What was removed") < readme.index("What is still inside") \
        < readme.index("What may still be visible in the pictures")
    for item in store.EXPORT_REMOVED + store.EXPORT_KEPT:
        assert item in readme, item
    kept = " ".join(store.EXPORT_KEPT)
    for word in ("dates and times", "age and sex", "descriptions", "protocol names", "UIDs",
                 "anything visible in the pictures"):
        assert word in kept, word
    assert "not an anonymous one" in readme
    assert manifest["kept"] == list(store.EXPORT_KEPT) and manifest["removed"] == list(store.EXPORT_REMOVED)
    assert "notes.json" not in readme and "notes.json" not in zf.namelist()
    assert _listed(ac)[ct_study["id"]]["pictures_may_show_identifiers"] is False


def test_an_ultrasound_study_is_flagged_and_its_download_warns_first(harness, ac, us_study):
    """A grey ultrasound clip: nothing in its files says so, but ultrasound
    usually has the name and the date drawn into every picture."""
    assert _listed(ac)[us_study["id"]]["pictures_may_show_identifiers"] is True
    _, manifest, readme = _export(ac, us_study["id"])
    assert manifest["pictures_may_show_identifiers"] is True
    assert store.EXPORT_WARNING in manifest["note"]
    assert readme.startswith("BALM imaging download (name removed) LOOK BEFORE YOU SHARE " + store.EXPORT_WARNING)
    assert store.EXPORT_CAUTION in readme


def test_a_file_whose_header_says_text_is_burned_in_flags_its_study(harness, ac):
    data = synth.edited(synth.make_mr(slices=1)[0], BurnedInAnnotation="YES")
    job, _ = upload_files(ac, [("marked.dcm", data)])
    assert job["result"]["ok"] == 1
    st = first_study(ac)
    assert st["modalities"] == ["MR"], "not a kind that is flagged by itself"
    assert _listed(ac)[st["id"]]["pictures_may_show_identifiers"] is True
    _, manifest, readme = _export(ac, st["id"])
    assert manifest["pictures_may_show_identifiers"] is True
    assert "LOOK BEFORE YOU SHARE" in readme


def test_a_burned_in_picture_added_later_flags_the_study_it_joins(harness, ac):
    first, second = synth.make_mr(slices=2)
    upload_files(ac, [("one.dcm", first)])
    st = first_study(ac)
    assert _listed(ac)[st["id"]]["pictures_may_show_identifiers"] is False
    job, _ = upload_files(ac, [("two.dcm", synth.edited(second, BurnedInAnnotation="YES"))])
    assert job["result"]["ok"] == 1
    listed = _listed(ac)[st["id"]]
    assert listed["instance_count"] == 2 and listed["pictures_may_show_identifiers"] is True
    assert listed["desc"] == "Synthetic MR brain", "the study's other details are kept"
    # "NO" and an absent flag say nothing
    upload_files(ac, [("ct.dcm", synth.edited(synth.make_ct(slices=1)[0], BurnedInAnnotation="NO"))])
    ct = next(s for s in _listed(ac).values() if s["modalities"] == ["CT"])
    assert ct["pictures_may_show_identifiers"] is False


def test_a_study_indexed_before_the_header_was_looked_at_is_flagged_by_its_download(harness, ac):
    """Studies already stored have no record of what their headers say. The
    download reads every header anyway: it warns, and records it for the page."""
    upload_files(ac, [("marked.dcm", synth.edited(synth.make_mr(slices=1)[0], BurnedInAnnotation="YES"))])
    st = first_study(ac)
    uid, ukey = ac.user["id"], _ukey(ac)
    con = db_mod.get_db()
    row = con.execute("SELECT meta_enc FROM imaging_studies WHERE id=?", (st["id"],)).fetchone()
    meta = ukey.open_json(row["meta_enc"], f"imaging:study:{st['id']}")
    assert meta.pop("text_in_pictures") is True
    with db_mod.tx(con):                                   # as it was stored before this record existed
        con.execute("UPDATE imaging_studies SET meta_enc=? WHERE id=? AND user_id=?",
                    (ukey.seal_json(meta, f"imaging:study:{st['id']}"), st["id"], uid))
    assert _listed(ac)[st["id"]]["pictures_may_show_identifiers"] is False
    _, manifest, readme = _export(ac, st["id"])
    assert manifest["pictures_may_show_identifiers"] is True and "LOOK BEFORE YOU SHARE" in readme
    listed = _listed(ac)[st["id"]]
    assert listed["pictures_may_show_identifiers"] is True and listed["desc"] == "Synthetic MR brain"


def test_the_download_removes_identifiers_at_every_level_and_in_private_tags(harness, ac):
    """A name, an ID and a date of birth inside nested sequences and in private
    tags: after the download none of them is in any exported file."""
    files = [synth.with_decided_identifiers(synth.with_nested_identifiers(f), implicit=i == 1)
             for i, f in enumerate(synth.make_ct(slices=2))]
    job, _ = upload_files(ac, [("a.dcm", files[0]), ("b.dcm", files[1])])
    assert job["result"]["ok"] == 2
    st = first_study(ac)
    zf, _, _ = _export(ac, st["id"])
    names = [n for n in zf.namelist() if n.endswith(".dcm")]
    assert len(names) == 2
    for name in names:
        out = zf.read(name)
        for marker in synth.NESTED_MARKERS + synth.DECIDED_MARKERS + (
                b"SYNTHETIC^PATIENT", b"SYN-CT", b"BALM Synthetic Hospital"):
            assert marker not in out, (name, marker)
        dd = dicom.dcmread(io.BytesIO(out), force=True)
        assert not [t for t in dd.keys() if 0x6000 <= t.group <= 0x60FF], "overlay planes are gone"
        for keyword, value in synth.DECIDED_KEPT.items():
            assert str(dd.get(keyword)) == value, f"{keyword} is kept on purpose"
        private = []
        dd.walk(lambda _d, elem: private.append(elem.tag) if elem.tag.is_private else None)
        assert private == []
        assert len(dd.RequestAttributesSequence[0].ReferencedPatientSequence[0]) == 0
        assert str(dd.PatientIdentityRemoved) == "YES", "a grey CT that nothing flags"
        assert len(_frames(out)) == 1, "the exported file still opens"


def test_the_download_does_not_vouch_for_the_pictures_of_an_ultrasound(harness, ac, us_study):
    zf, manifest, _ = _export(ac, us_study["id"])
    (name,) = [n for n in zf.namelist() if n.endswith(".dcm")]
    dd = dicom.dcmread(io.BytesIO(zf.read(name)), force=True)
    assert str(dd.PatientIdentityRemoved) == "NO"
    assert "Pixel data unchanged: text in the picture is not removed" in list(dd.DeidentificationMethod)
    assert dd.get("PatientName") is None
    assert manifest["pictures_may_show_identifiers"] is True


def test_the_readme_lists_the_notes_when_the_download_carries_them(harness, ac, ct_study):
    assert ac.post(f"/api/imaging/studies/{ct_study['id']}/notes",
                   json={"text": "Synthetic note"}).status_code == 200
    zf, _, readme = _export(ac, ct_study["id"])
    assert "notes.json" in zf.namelist()
    assert "notes.json your own notes on this study, exactly as you wrote them" in readme


def test_the_burned_in_flag_is_read_from_the_header_only():
    ds = dicom.dcmread(io.BytesIO(synth.make_mr(slices=1)[0]))
    assert dicom.burned_in(ds) is False and dicom.parse_meta(ds).burned_in is False
    for value, want in (("YES", True), ("NO", False), ("", False)):
        ds.BurnedInAnnotation = value
        assert dicom.burned_in(ds) is want, value
    assert dicom.parse_meta(ds).burned_in is False
    ds.BurnedInAnnotation = "YES"
    assert dicom.parse_meta(ds).burned_in is True


def test_which_studies_get_the_warning():
    assert store.text_in_pictures(["CT"], {}) is False
    assert store.text_in_pictures(["MR", "US"], {}) is True
    for kind in ("US", "IV", "ES", "SC", "XC", "GM", "OT"):
        assert store.text_in_pictures([kind], {}) is True, kind
    assert store.text_in_pictures(["CT"], {"text_in_pictures": True}) is True
    assert store.text_in_pictures(["CT"], {}, [{"photometric": "MONOCHROME2"}]) is False
    assert store.text_in_pictures(["CT"], {}, [{"photometric": "RGB"}]) is True


# ---------------------------------------------------------------- what the AI read is handed
def test_the_ai_read_is_handed_a_colour_clip_as_colour_pictures(harness, ac):
    """engine/readplan.py is not changed here: it takes a frame from the store,
    windows it and makes a PNG. A colour frame has to pass through those same
    calls and come out as the colour picture, in its own colours."""
    data, source = synth.make_compressed(synth.JPEG_2000_LOSSLESS, colour=True, frames=3)
    upload_files(ac, [("clip.dcm", data)])
    uid = ac.user["id"]
    detail = store.study_detail(uid, _ukey(ac), first_study(ac)["id"])
    plan = readplan.plan_read(detail)
    assert plan.pictures_total == 3 and len(plan.series) == 1
    rendered = readplan.render_series(uid, _ukey(ac), _blobs(harness), plan.series[0])
    assert rendered.numbers == [1, 2, 3]
    for (caption, png), want in zip(rendered.pictures, source):
        img = Image.open(io.BytesIO(png))
        assert img.mode == "RGB" and caption.startswith("Picture ")
        assert np.array_equal(np.asarray(img), want)


def test_windowing_and_png_helpers_take_a_colour_frame():
    rgb = synth.colour_frames(1, 40, 600)[0]
    same = dicom.render_8bit(rgb, 1.0, 0.0, *dicom.COLOUR_WINDOW, invert=False)
    assert same.shape == rgb.shape and np.array_equal(same, rgb), "the colour window changes nothing"
    small = Image.open(io.BytesIO(dicom.encode_png8(rgb, max_width=256)))
    assert small.mode == "RGB" and small.width == 256
    sided = Image.open(io.BytesIO(dicom.encode_png8(rgb, max_side=300)))
    assert sided.mode == "RGB" and max(sided.size) == 300
    png = dicom.encode_png_rgb(rgb, pixel_spacing=(0.4, 0.5))
    img = Image.open(io.BytesIO(png))
    assert img.mode == "RGB" and np.array_equal(np.asarray(img), rgb)
    assert img.info["balm:photometric"] == "RGB" and img.info["balm:wl"] == "128,256"
    assert img.info["balm:pixel_spacing"] == "0.4,0.5"
    c, w = dicom.auto_window(rgb, 1.0, 0.0)
    assert w >= 1 and 0 <= c <= 256


# ---------------------------------------------------------------- RLE is decoded with a bound
def _rle_file(arr: np.ndarray, photometric: str = "MONOCHROME2", signed: bool = False) -> bytes:
    ds = synth._image_dataset(arr, photometric, signed=signed)
    ds.PixelData = arr.tobytes()
    ds.compress(synth.RLE_LOSSLESS, encoding_plugin="pydicom")
    return synth._save(ds)


@pytest.mark.parametrize("name", ["grey8", "grey16", "signed16", "rgb", "flat", "runs"])
def test_the_rle_decoder_agrees_with_pydicom_on_every_kind_of_picture(name):
    """BALM decodes RLE itself (to bound it). It must give exactly what the
    reference decoder gives, on noise as well as on long runs."""
    from pydicom.pixels import get_decoder

    rng = np.random.default_rng(3)
    arr, photometric, signed = {
        "grey8": (rng.integers(0, 256, (3, 37, 53), dtype=np.uint8), "MONOCHROME2", False),
        "grey16": (rng.integers(0, 65536, (2, 41, 29), dtype=np.uint16), "MONOCHROME2", False),
        "signed16": (rng.integers(-2000, 3000, (2, 33, 47)).astype(np.int16), "MONOCHROME2", True),
        "rgb": (rng.integers(0, 256, (2, 31, 45, 3), dtype=np.uint8), "RGB", False),
        "flat": (np.full((1, 64, 64), 7, np.uint8), "MONOCHROME2", False),
        "runs": (np.repeat(np.arange(40, dtype=np.uint16)[None, :, None] * 300, 300, axis=2),
                 "MONOCHROME2", False),
    }[name]
    ds = dicom.load_dataset(_rle_file(arr, photometric, signed))
    px = dicom.Pixels(ds)
    mine = np.stack([px.frame(i) for i in range(px.frames)])
    ref = np.stack([get_decoder(synth.RLE_LOSSLESS).as_array(ds, index=i, raw=True)[0]
                    for i in range(px.frames)])
    assert mine.dtype == arr.dtype and np.array_equal(mine, arr)
    assert np.array_equal(mine, ref)


def test_an_rle_segment_is_never_decoded_past_the_picture():
    """Two bytes of RLE can claim 128. A segment that claims far more than the
    picture holds is cut off at the picture, not inflated."""
    bomb = bytes([0x81, 0x00]) * 500_000          # would decode to 64 MB of zeros
    out = dicom.rle_segment(bomb, 64)
    assert 64 <= len(out) <= 64 + 127
    assert bytes(dicom.rle_segment(bytes([2, 10, 11, 12, 0xFE, 7]), 100)) == bytes([10, 11, 12, 7, 7, 7])
    assert bytes(dicom.rle_segment(bytes([0x80, 0, 5]), 100)) == b"\x05", "128 is a no-op"
    assert dicom.rle_segment(b"", 10) == bytearray()


def test_an_rle_bomb_file_costs_no_more_than_its_picture(monkeypatch):
    from pydicom.encaps import encapsulate

    data = _rle_file(np.zeros((1, 8, 8), np.uint8))
    ds = dicom.dcmread(io.BytesIO(data))
    segment = bytes([0x81, 0x00]) * 2_000_000     # 4 MB that claim 256 MB
    header = np.zeros(16, dtype="<u4")
    header[0], header[1] = 1, 64
    ds.PixelData = encapsulate([header.tobytes() + segment])
    ds["PixelData"].is_undefined_length = True
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    made: list[int] = []
    real = dicom.rle_segment

    def watched(src, expected):
        out = real(src, expected)
        made.append(len(out))
        return out

    monkeypatch.setattr(dicom, "rle_segment", watched)
    frame = dicom.Pixels(dicom.load_dataset(buf.getvalue())).frame(0)
    assert frame.shape == (8, 8) and int(frame.max()) == 0
    assert made and max(made) <= 64 + 127


@pytest.mark.parametrize("damage", ["segments", "offset", "short", "tiny"])
def test_a_malformed_rle_frame_is_a_per_file_error(damage):
    from pydicom.encaps import encapsulate

    data = _rle_file(np.arange(64, dtype=np.uint8).reshape(1, 8, 8))
    ds = dicom.dcmread(io.BytesIO(data))
    frame = bytearray(dicom.Pixels(ds)._frame_bytes(0))
    header = np.frombuffer(bytes(frame[:64]), dtype="<u4").copy()
    if damage == "segments":
        header[0] = 3                              # an 8-bit grey picture has one segment
    elif damage == "offset":
        header[1] = 5_000_000                      # points past the end of the frame
    elif damage == "short":
        frame = frame[:70]                         # the segment ends before the picture does
    else:
        frame = frame[:20]                         # not even a whole header
    if damage in ("segments", "offset"):
        frame[:64] = header.tobytes()
    ds.PixelData = encapsulate([bytes(frame)])
    ds["PixelData"].is_undefined_length = True
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    with pytest.raises(dicom.DicomError) as e:
        dicom.Pixels(dicom.load_dataset(buf.getvalue())).frame(0)
    assert e.value.code == "decode_failed"


# ---------------------------------------------------------------- the deflated transfer syntax
# The whole dataset of such a file is packed with deflate, and pydicom unpacks
# it in one call with no limit. What it unpacks to is measured first and held
# to the same 256 MB as one decoded picture of a compressed file.
def _pydicom_must_not_unpack(monkeypatch):
    """pydicom's own unpacking (zlib.decompress, unbounded) fails the test."""
    import types
    import zlib

    import pydicom.filereader

    def forbidden(*args, **kwargs):
        raise AssertionError("pydicom unpacked the file")

    monkeypatch.setattr(pydicom.filereader, "zlib",
                        types.SimpleNamespace(MAX_WBITS=zlib.MAX_WBITS, decompress=forbidden))


def test_a_deflated_file_opens_and_gives_its_picture_back_exactly():
    data, stored = synth.make_deflated()
    ds = dicom.load_dataset(data)
    assert dicom.transfer_syntax(ds) == dicom.DEFLATED_EXPLICIT_VR_LE == synth.DEFLATED
    (frame,) = _frames(data)
    assert np.array_equal(frame, stored)
    assert dicom.parse_file(data).modality == "MR"
    # the header-only readers go through the same bounded reader
    assert dicom.header_facts(synth.make_deflated(ViewPosition="AP")[0])["view"] == "AP"


def test_the_deflated_limit_is_the_limit_of_one_compressed_picture():
    assert dicom.MAX_INFLATED_BYTES == dicom.MAX_FRAME_BYTES == 256 * 1024 * 1024


def test_a_small_deflated_file_that_unpacks_past_the_limit_is_refused_without_unpacking_it(monkeypatch):
    """About 260 KB that state a little over 256 MB. Refused in plain words,
    before pydicom is handed the file, and without holding what it unpacks to."""
    import tracemalloc

    bomb = synth.make_deflated_bomb(dicom.MAX_INFLATED_BYTES)
    assert len(bomb) < 512 * 1024
    _pydicom_must_not_unpack(monkeypatch)
    tracemalloc.start()
    try:
        with pytest.raises(dicom.DicomError) as e:
            dicom.load_dataset(bomb)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert e.value.code == "picture_too_large"
    assert e.value.message == ("the file is packed and unpacks to more than 256 MB, "
                               "which is larger than BALM can open")
    assert peak < 16 * 1024 * 1024, f"{peak // 2**20} MB were held to measure a 256 MB file"
    # every way into the file is bounded: the sniff, the header facts, the export's reader
    assert dicom.looks_like_dicom(bomb) is True
    assert dicom.header_facts(bomb) == {}
    with pytest.raises(dicom.DicomError):
        dicom.dcmread(io.BytesIO(bomb), force=True, stop_before_pixels=True)
    with pytest.raises(dicom.DicomError):
        dicom.parse_file(bomb)


def test_the_deflated_limit_is_exact(monkeypatch):
    data, stored = synth.make_deflated()
    size = synth.inflated_size(data)
    monkeypatch.setattr(dicom, "MAX_INFLATED_BYTES", size)
    assert np.array_equal(_frames(data)[0], stored), "exactly at the limit is fine"
    monkeypatch.setattr(dicom, "MAX_INFLATED_BYTES", size - 1)
    with pytest.raises(dicom.DicomError) as e:
        dicom.load_dataset(data)
    assert e.value.code == "picture_too_large"
    # a file that is not deflated carries every byte it states: the limit is not for it
    assert dicom.Pixels(dicom.load_dataset(synth.make_ct(slices=1)[0])).frames == 1


def test_a_deflated_file_just_under_the_limit_still_opens():
    """The limit refuses nothing ordinary: 200 MB of picture in a deflated file opens."""
    big = synth.make_deflated_bomb(200 * 1024 * 1024)
    ds = dicom.load_dataset(big)
    assert int(ds.Rows) * int(ds.Columns) * 2 >= 200 * 1024 * 1024
    assert dicom.Pixels(ds).frames == 1


def test_a_deflated_file_without_a_preamble_is_held_to_the_limit_too(monkeypatch):
    bomb = synth.make_deflated_bomb(dicom.MAX_INFLATED_BYTES)[132:]     # starts at the file meta group
    _pydicom_must_not_unpack(monkeypatch)
    assert dicom.looks_like_dicom(bomb) is True, "recognised, so the refusal can say why"
    with pytest.raises(dicom.DicomError) as e:
        dicom.load_dataset(bomb)
    assert e.value.code == "picture_too_large"


@pytest.mark.parametrize("damage", ["cut", "garbage"])
def test_a_damaged_deflated_file_is_a_per_file_error(damage, monkeypatch):
    data, _ = synth.make_deflated()
    start = synth._dataset_start(data)
    broken = data[:-40] if damage == "cut" else data[:start] + b"\xff" * 64 + data[start + 64:]
    _pydicom_must_not_unpack(monkeypatch)
    with pytest.raises(dicom.DicomError) as e:
        dicom.load_dataset(broken)
    assert e.value.code == "parse_failed"
    assert e.value.message.startswith("the file is damaged or incomplete and could not be read")


def test_a_deflated_bomb_is_reported_per_file_and_nothing_is_kept(harness, ac):
    good, _ = synth.make_deflated()
    bomb = synth.make_deflated_bomb(dicom.MAX_INFLATED_BYTES)
    job, _ = upload_files(ac, [("packed-too-large.dcm", bomb), ("packed.dcm", good)])
    assert job["status"] == "done" and job["result"]["ok"] == 1
    (err,) = job["result"]["errors"]
    assert err["name"] == "packed-too-large.dcm" and err["code"] == "picture_too_large"
    assert "unpacks to more than 256 MB" in err["message"]
    assert len(_blobs(harness).list(ac.user["id"], kind="dicom")) == 1, "the refused file is not kept"
    st = first_study(ac)
    assert st["instance_count"] == 1 and st["modalities"] == ["MR"]
    inst = st["series"][0]["instances"][0]
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 200
    # the deflated study exports, and the exported file still opens
    import zipfile

    r = ac.get(f"/api/imaging/studies/{st['id']}/export")
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    (name,) = [n for n in zf.namelist() if n.endswith(".dcm")]
    assert b"SYNTHETIC^PATIENT" not in zlib_free(zf.read(name))
    assert len(_frames(zf.read(name))) == 1


def zlib_free(data: bytes) -> bytes:
    """A deflated file with its dataset unpacked, so its text can be searched."""
    import zlib

    start = synth._dataset_start(data)
    return data[:start] + zlib.decompress(data[start:], -zlib.MAX_WBITS)
