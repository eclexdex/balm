"""Imaging lane storage: schema, indexing, frame cache, thumbnails, exports.

Ownership is enforced on EVERY lookup: every query filters by user_id, so a
foreign id is a plain NotFound (contract §3 BlobStore semantics), never 403.

Only bookkeeping lives in plaintext columns: ids, counts, picture size and
clip timing, the order of series and pictures (their numbers), and whether a
series is one BALM derived. Everything that says what was scanned is sealed
with the user's key (security review H5, 2026-11-10): the study, series and
picture reference numbers (UIDs), the study date, the kinds of scan and the
body part are in `facts_enc` (balm.lanes.atrest; AAD binds table, owner and
row id), beside the descriptions already sealed in `meta_enc`. A UID is found
again, and a second copy of the same study, series or picture recognised, by
a keyed tag (`uid_tag`). The old plain columns stay in the schema and never
hold those values again (the database refuses it): `study_uid`, `series_uid`
and `sop_uid` are NOT NULL and UNIQUE per person from the first version, so
they hold the row's own id; the others are empty. Studies are ordered by
date after opening.
"""
from __future__ import annotations

import io
import json
import secrets
import sys
import textwrap
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from balm.core import audit as audit_mod
from balm.core import db as db_mod
from balm.core.crypto import keyring, require_active_user
from balm.core.blobs import BlobStore
from balm.lanes import atrest

from . import dicom
from . import presets

THUMB_WIDTH = 256
KEYFRAME_MAX_SERIES = 3
# Kinds of picture that usually have the person's name, a date or an ID drawn
# into the image itself (ultrasound, endoscopy, saved screens and photographs).
_TEXT_IN_PICTURE_MODALITIES = dicom.TEXT_IN_PICTURE_MODALITIES

# What the "name removed" download does not do, in the words used wherever it
# is described: README.txt and manifest.json inside the zip (export_study_zip),
# the route (routes.export_study) and the page (static/lanes/imaging/page.js).
# The download strips fields of the file; it never changes a picture.
EXPORT_CAUTION = (
    "Names removed from the file's data may still be visible inside the pictures "
    "themselves, especially ultrasound. BALM cannot remove what is written into a "
    "picture: look through the pictures before you share them.")
# Added when the study is one where that is likely (text_in_pictures).
EXPORT_WARNING = (
    "This study is likely to show a name, a date or an ID inside the picture itself: "
    "it is ultrasound or another kind of picture that usually has them written in, or "
    "its files say that they are. That is part of the picture and is still there.")


# README.txt: what the download takes out of each file and what it leaves in
# (the rules themselves are in engine/dicom.py, above DEID_DROP_TAGS).
EXPORT_REMOVED = (
    "your name, other names and birth name, your ID numbers, date of birth, address "
    "and telephone numbers",
    "the names of the hospital and its departments, of every doctor and operator, "
    "and of the scanner and the stations it is connected to",
    "admission, visit, order and procedure numbers",
    "who issued your ID, accession, admission and visit numbers (the hospital or its "
    "record system, by name or by code), and where in the hospital you were",
    "comment fields and the note of your history, which can hold names",
    "drawings and notes laid over the pictures (overlays)",
    "every field that is private to the maker of the scanner",
)
EXPORT_KEPT = (
    "the dates and times of the study, its series and its pictures",
    "your age and sex",
    "the descriptions of the study and its series, the protocol names and the body part",
    "the reference numbers of the study, series and pictures (UIDs), which are the "
    "same in every copy of the study",
    "anything visible in the pictures themselves (see below)",
)


def text_in_pictures(modalities, study_meta: dict, series=()) -> bool:
    """True when a study's pictures are likely to show a name, a date or an ID
    written into the picture itself: it is of a kind that usually has them
    (ultrasound, endoscopy, saved screens, photographs), a picture of it is in
    colour, or a file's own header says text is burned in. The last two are
    recorded on the study when a file is indexed (`text_in_pictures` in its
    sealed details); `series` (study_detail's) adds the colour of series
    indexed before that was recorded. False is never a promise that the
    pictures are clean: most files do not say."""
    return (bool(study_meta.get("text_in_pictures"))
            or any(m in _TEXT_IN_PICTURE_MODALITIES for m in modalities)
            or any(s.get("photometric") == "RGB" for s in series))


def _aad(kind: str, row_id: str) -> str:
    return f"imaging:{kind}:{row_id}"


# A series BALM derived itself (the subtraction of a before-and-after pair,
# ERRATA E19) is stored like any other so the viewer can show it, and told
# apart by its series UID: no scanner writes this root. It is listed with
# `derived: true`, never counted among the study's series and pictures, never
# read by the AI and not part of the "name removed" download.
DERIVED_UID_PREFIX = "2.25.20261110.77."
# The series UID is sealed, so SQL tells a derived series by the `derived`
# column, set when the series is stored from is_derived(its UID).
_NOT_DERIVED = "derived=0"


def is_derived(series_uid) -> bool:
    return str(series_uid or "").startswith(DERIVED_UID_PREFIX)


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE imaging_studies(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       study_uid TEXT NOT NULL,
       study_date TEXT,
       modalities TEXT NOT NULL DEFAULT '',
       body_part TEXT,
       series_count INTEGER NOT NULL DEFAULT 0,
       instance_count INTEGER NOT NULL DEFAULT 0,
       frame_count INTEGER NOT NULL DEFAULT 0,
       meta_enc BLOB,
       created TEXT NOT NULL,
       UNIQUE(user_id, study_uid))"""),
    (2, """
     CREATE TABLE imaging_series(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       study_id TEXT NOT NULL REFERENCES imaging_studies(id) ON DELETE CASCADE,
       series_uid TEXT NOT NULL,
       series_number INTEGER,
       modality TEXT NOT NULL DEFAULT 'OT',
       body_part TEXT,
       instance_count INTEGER NOT NULL DEFAULT 0,
       frame_count INTEGER NOT NULL DEFAULT 0,
       rows INTEGER, cols INTEGER,
       frame_time_ms REAL,
       meta_enc BLOB,
       created TEXT NOT NULL,
       UNIQUE(user_id, series_uid))"""),
    (3, """
     CREATE TABLE imaging_instances(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       series_id TEXT NOT NULL REFERENCES imaging_series(id) ON DELETE CASCADE,
       sop_uid TEXT NOT NULL,
       instance_number INTEGER,
       position INTEGER NOT NULL DEFAULT 0,
       frame_count INTEGER NOT NULL DEFAULT 1,
       rows INTEGER, cols INTEGER,
       dicom_blob TEXT NOT NULL,
       thumb_blob TEXT,
       meta_enc BLOB,
       created TEXT NOT NULL,
       UNIQUE(user_id, sop_uid))"""),
    (4, """
     CREATE TABLE imaging_frames(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       instance_id TEXT NOT NULL REFERENCES imaging_instances(id) ON DELETE CASCADE,
       frame INTEGER NOT NULL,
       blob_id TEXT NOT NULL,
       created TEXT NOT NULL,
       UNIQUE(instance_id, frame))"""),
    (5, """
     CREATE TABLE imaging_notes(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       study_id TEXT NOT NULL REFERENCES imaging_studies(id) ON DELETE CASCADE,
       note_enc BLOB,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (6, """
     CREATE TABLE imaging_drafts(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       study_id TEXT NOT NULL REFERENCES imaging_studies(id) ON DELETE CASCADE,
       model TEXT NOT NULL DEFAULT '',
       status TEXT NOT NULL DEFAULT 'draft',
       reviewed INTEGER NOT NULL DEFAULT 0,
       draft_enc BLOB,
       created TEXT NOT NULL)"""),
    (7, """
     CREATE TABLE imaging_concordance(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       study_id TEXT NOT NULL REFERENCES imaging_studies(id) ON DELETE CASCADE,
       model TEXT NOT NULL DEFAULT '',
       result_enc BLOB,
       created TEXT NOT NULL)"""),
    # Security review H5 (2026-11-10): UIDs, study date, kinds of scan and
    # body part are sealed in facts_enc, with a keyed tag for each UID (the
    # unique index on it is what refuses a second copy now) and a plain
    # `derived` flag for the series BALM made. The triggers refuse a write
    # that puts a value in an old plain column or leaves the sealed ones out.
    # Rows from before are converted at start-up (migrate_at_rest), which is
    # the one UPDATE they let through for an old row.
    (8, atrest.secrets_sql("imaging")),
    (9, """
     ALTER TABLE imaging_studies ADD COLUMN facts_enc BLOB;
     ALTER TABLE imaging_studies ADD COLUMN uid_tag BLOB;
     ALTER TABLE imaging_series ADD COLUMN facts_enc BLOB;
     ALTER TABLE imaging_series ADD COLUMN uid_tag BLOB;
     ALTER TABLE imaging_series ADD COLUMN derived INTEGER NOT NULL DEFAULT 0;
     ALTER TABLE imaging_instances ADD COLUMN facts_enc BLOB;
     ALTER TABLE imaging_instances ADD COLUMN uid_tag BLOB;
     CREATE UNIQUE INDEX imaging_studies_by_tag ON imaging_studies(user_id, uid_tag);
     CREATE UNIQUE INDEX imaging_series_by_tag ON imaging_series(user_id, uid_tag);
     CREATE UNIQUE INDEX imaging_instances_by_tag ON imaging_instances(user_id, uid_tag);
     """),
    (10, """
     CREATE TRIGGER imaging_sealed_studies_insert BEFORE INSERT ON imaging_studies
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.study_uid<>NEW.id
       OR NEW.study_date IS NOT NULL OR NEW.modalities<>'' OR NEW.body_part IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     CREATE TRIGGER imaging_sealed_studies_update BEFORE UPDATE ON imaging_studies
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.study_uid<>NEW.id
       OR NEW.study_date IS NOT NULL OR NEW.modalities<>'' OR NEW.body_part IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     CREATE TRIGGER imaging_sealed_series_insert BEFORE INSERT ON imaging_series
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.series_uid<>NEW.id
       OR NEW.modality<>'' OR NEW.body_part IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     CREATE TRIGGER imaging_sealed_series_update BEFORE UPDATE ON imaging_series
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.series_uid<>NEW.id
       OR NEW.modality<>'' OR NEW.body_part IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     CREATE TRIGGER imaging_sealed_instances_insert BEFORE INSERT ON imaging_instances
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.sop_uid<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     CREATE TRIGGER imaging_sealed_instances_update BEFORE UPDATE ON imaging_instances
     WHEN NEW.facts_enc IS NULL OR NEW.uid_tag IS NULL OR NEW.sop_uid<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'imaging_sealed_required'); END;
     """),
]


# ------------------------------------------------------------------ sealed facts
def _key_of(user_id: str, ukey):
    """The key to open sealed facts with: the caller's, or (for the few
    functions that never took one) the person's own from the keyring."""
    return ukey if ukey is not None else keyring.for_user(user_id)


def _seal_study(ukey, user_id: str, study_id: str, *, study_uid, study_date,
                modalities, body_part) -> bytes:
    return atrest.seal(ukey, "imaging", "studies", user_id, study_id,
                       {"study_uid": study_uid, "study_date": study_date,
                        "modalities": modalities, "body_part": body_part})


def _study_facts(ukey, user_id: str, row) -> dict:
    """{study_uid, study_date, modalities (comma-joined, as the column held
    them), body_part} of one study row."""
    return atrest.open_facts(ukey, "imaging", "studies", user_id, row["id"], row["facts_enc"])


def _seal_series(ukey, user_id: str, series_id: str, *, series_uid, modality, body_part) -> bytes:
    return atrest.seal(ukey, "imaging", "series", user_id, series_id,
                       {"series_uid": series_uid, "modality": modality, "body_part": body_part})


def _series_facts(ukey, user_id: str, row) -> dict:
    """{series_uid, modality, body_part} of one series row."""
    return atrest.open_facts(ukey, "imaging", "series", user_id, row["id"], row["facts_enc"])


def _seal_instance(ukey, user_id: str, instance_id: str, *, sop_uid) -> bytes:
    return atrest.seal(ukey, "imaging", "instances", user_id, instance_id, {"sop_uid": sop_uid})


def _newest_first(studies: list) -> list:
    """[(facts, row)] of studies as ORDER BY COALESCE(study_date,'') DESC,
    created DESC gave them. That order is not total: two studies of the same
    day stored in the same second came out in the order of their study UID
    (the plain UNIQUE index the query walked), so that stays the tie-break."""
    return atrest.ordered(studies,
                          (lambda d: d[0]["study_date"] if d[0]["study_date"] is not None else "", "desc"),
                          (lambda d: d[1]["created"], "desc"),
                          (lambda d: d[0]["study_uid"], "asc"))


def _series_in_order(ukey, user_id: str, study_id: str) -> list:
    """[(facts, row)] of a study's series as ORDER BY COALESCE(series_number,
    1e9), created gave them; series with the same number stored in the same
    second came out in the order of their series UID (the plain UNIQUE index
    the query walked), so that stays the tie-break."""
    rows = db_mod.get_db().execute(
        "SELECT * FROM imaging_series WHERE study_id=? AND user_id=?", (study_id, user_id)).fetchall()
    return atrest.ordered([(_series_facts(ukey, user_id, r), r) for r in rows],
                          (lambda d: d[1]["series_number"] if d[1]["series_number"] is not None else 1e9, "asc"),
                          (lambda d: d[1]["created"], "asc"),
                          (lambda d: d[0]["series_uid"], "asc"))


class NotFound(Exception):
    """Row does not exist OR belongs to another user (404, never 403)."""


# ------------------------------------------------------------------ indexing
def index_file(user_id: str, ukey, blobs: BlobStore, data: bytes, name: str,
               dicom_blob_id: str | None = None) -> dict:
    """Parse + validate + index one DICOM file. Returns
    {"status": "ok", study_id/series_id/instance_id, ...} or a per-file error.
    dicom_blob_id: reuse an already-stored original instead of re-putting it.

    When indexing stops with an exception, the files this call stored for the
    picture (its thumbnail, and the original when it was not handed one) are
    removed again: no row points at them, so the person could never see or
    delete them."""
    made: list[str] = []
    try:
        return _index_file(user_id, ukey, blobs, data, name, dicom_blob_id, made)
    except BaseException:
        for blob_id in made:
            _delete_blob_quiet(blobs, user_id, blob_id)
        raise


def _index_file(user_id: str, ukey, blobs: BlobStore, data: bytes, name: str,
                dicom_blob_id: str | None, made: list) -> dict:
    """index_file's work. `made` collects the ids of the files it stores."""
    try:
        meta = dicom.parse_file(data)
        # Only the first picture is decoded here (for the thumbnail, and to
        # know the file can be opened at all). A clip's other frames are
        # decoded when they are looked at: 180 colour frames are 800 MB.
        pixels = dicom.Pixels(meta.dataset)
        first = pixels.frame(0)
    except dicom.DicomError as e:
        return {"status": "error", "name": name, "code": e.code, "message": e.message}
    # trust the pixel data over the header (never trust metadata blindly)
    meta.frame_count = int(pixels.frames)
    colour = dicom.is_colour(first)

    con = db_mod.get_db()
    if dicom_blob_id is None:
        dicom_blob = blobs.put(user_id, "dicom", data, mime="application/dicom",
                               name_hint=name)
        dicom_blob_id = dicom_blob.id
        made.append(dicom_blob_id)

    if colour:
        # A colour picture has no modality values to rescale and no VOI window
        # (PS3.3 C.11.2 is for grey pictures): it opens exactly as stored, and
        # the viewer's contrast control is a display adjustment on top.
        slope, intercept = 1.0, 0.0
        window = dicom.COLOUR_WINDOW
        photometric = "RGB"
        thumb_png = dicom.encode_png8(first)
    else:
        # thumbnail: frame 0, default window (or auto), MONOCHROME1 inverted
        u16, slope, intercept = dicom.to_uint16(
            first, meta.slope, meta.intercept, meta.signed)
        if meta.window_center is not None and meta.window_width \
                and meta.window_width >= 1:
            window = (float(meta.window_center), float(meta.window_width))
        else:
            window = dicom.auto_window(u16, slope, intercept)
        photometric = meta.photometric
        thumb_png = dicom.encode_png8(dicom.render_8bit(
            u16, slope, intercept, window[0], window[1],
            invert=dicom.is_monochrome1(meta.photometric)))
    thumb_blob = blobs.put(user_id, "dicom_frame", thumb_png,
                           mime="image/png", name_hint=f"{name}.thumb.png")
    made.append(thumb_blob.id)

    series_meta = {
        "desc": meta.series_desc or "",
        "study_desc": meta.study_desc or "",
        # what the viewer is served: "RGB" for every colour picture, whatever
        # colour model the file itself used (kept as stored_photometric)
        "photometric": photometric,
        "stored_photometric": meta.photometric,
        "colour": colour,
        "pixel_spacing": meta.pixel_spacing,
        "window": list(window),
        "transfer_syntax": meta.transfer_syntax,
        "sop_class_uid": meta.sop_class_uid,
        "bits_allocated": meta.bits_allocated,
        "patient_ref": meta.patient_ref,
    }
    stale_blobs: list[str] = []

    with db_mod.tx(con):
        require_active_user(user_id, con)
        # a study, series or picture already stored is found by the keyed tag
        # of its UID (the UID itself is sealed)
        key = atrest.index_key(con, ukey, user_id, "imaging")
        study_tag = atrest.tag(key, "study_uid", meta.study_uid)
        series_tag = atrest.tag(key, "series_uid", meta.series_uid)
        sop_tag = atrest.tag(key, "sop_uid", meta.sop_uid)
        study = con.execute(
            "SELECT * FROM imaging_studies WHERE user_id=? AND uid_tag=?",
            (user_id, study_tag)).fetchone()
        # A picture with text burned in (the header says so) or in colour marks
        # the whole study: its download gets the warning (text_in_pictures).
        text_drawn_in = bool(meta.burned_in or colour)
        if study is None:
            study_id = "st_" + secrets.token_hex(8)
            study_meta = {"desc": meta.study_desc or "", "patient_ref": meta.patient_ref}
            if text_drawn_in:
                study_meta["text_in_pictures"] = True
            con.execute(
                "INSERT INTO imaging_studies(id, user_id, study_uid, study_date,"
                " modalities, body_part, meta_enc, facts_enc, uid_tag, created)"
                " VALUES(?,?,?,NULL,'',NULL,?,?,?,?)",
                (study_id, user_id, study_id,
                 ukey.seal_json(study_meta, _aad("study", study_id)),
                 _seal_study(ukey, user_id, study_id, study_uid=meta.study_uid,
                             study_date=meta.study_date, modalities=meta.modality,
                             body_part=meta.body_part),
                 study_tag, db_mod.now_iso()))
        else:
            study_id = study["id"]
            if text_drawn_in:
                _mark_text_in_pictures(con, ukey, user_id, study)

        # ERRATA E41: a series is found within its own study. Two studies whose
        # files carry the same Series UID (a tool that writes one fixed UID)
        # each get their own series: a new series is tagged with its study,
        # and a series stored before carries the plain UID tag, which counts
        # only inside its own study.
        legacy_series_tag = series_tag
        series_tag = (atrest.tag(key, "study_series_uid", f"{study_id}|{meta.series_uid}")
                      if meta.series_uid else None)
        series = con.execute(
            "SELECT * FROM imaging_series WHERE user_id=? AND study_id=? AND uid_tag IN (?, ?)",
            (user_id, study_id, series_tag, legacy_series_tag)).fetchone()
        if series is None:
            series_id = "se_" + secrets.token_hex(8)
            con.execute(
                "INSERT INTO imaging_series(id, user_id, study_id, series_uid,"
                " series_number, modality, body_part, rows, cols, frame_time_ms,"
                " meta_enc, facts_enc, uid_tag, derived, created)"
                " VALUES(?,?,?,?,?,'',NULL,?,?,?,?,?,?,?,?)",
                (series_id, user_id, study_id, series_id,
                 meta.series_number,
                 meta.rows, meta.cols, meta.frame_time_ms,
                 ukey.seal_json(series_meta, _aad("series", series_id)),
                 _seal_series(ukey, user_id, series_id, series_uid=meta.series_uid,
                              modality=meta.modality, body_part=meta.body_part),
                 series_tag, 1 if is_derived(meta.series_uid) else 0,
                 db_mod.now_iso()))
        else:
            series_id = series["id"]

        old = con.execute(
            "SELECT id, series_id, dicom_blob, thumb_blob FROM imaging_instances"
            " WHERE user_id=? AND uid_tag=?", (user_id, sop_tag)).fetchone()
        left_series = None
        if old is not None:
            if old["series_id"] != series_id:
                left_series = old["series_id"]  # the picture moves (a study a PACS re-filed)
            # The same picture uploaded again replaces the earlier copy: its
            # original, its thumbnail AND every frame cached from it (the cache
            # rows went with the instance before, but their files stayed).
            stale_blobs.extend(b for b in (old["dicom_blob"], old["thumb_blob"]) if b)
            stale_blobs.extend(r["blob_id"] for r in con.execute(
                "SELECT blob_id FROM imaging_frames WHERE instance_id=? AND user_id=?",
                (old["id"], user_id)) if r["blob_id"])
            con.execute("DELETE FROM imaging_frames WHERE instance_id=? AND user_id=?",
                        (old["id"], user_id))
            con.execute("DELETE FROM imaging_instances WHERE id=?", (old["id"],))

        pos = con.execute(
            "SELECT COALESCE(MAX(position),-1)+1 FROM imaging_instances"
            " WHERE series_id=?", (series_id,)).fetchone()[0]
        instance_id = "in_" + secrets.token_hex(8)
        instance_meta = {
            # display values (post signed-offset remap) for the frame PNG/hdr
            "slope": slope, "intercept": intercept,
            "signed": bool(meta.signed) and not colour,
            # originals for re-decoding from PixelData (frame cache misses)
            "decode_slope": meta.slope, "decode_intercept": meta.intercept,
            "photometric": photometric, "stored_photometric": meta.photometric,
            "colour": colour,
            "window": list(window), "pixel_spacing": meta.pixel_spacing,
            "frames_hint": meta.frame_count,
        }
        con.execute(
            "INSERT INTO imaging_instances(id, user_id, series_id, sop_uid,"
            " instance_number, position, frame_count, rows, cols, dicom_blob,"
            " thumb_blob, meta_enc, facts_enc, uid_tag, created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (instance_id, user_id, series_id, instance_id, meta.instance_number,
             int(pos), meta.frame_count, meta.rows, meta.cols, dicom_blob_id,
             thumb_blob.id,
             ukey.seal_json(instance_meta, _aad("instance", instance_id)),
             _seal_instance(ukey, user_id, instance_id, sop_uid=meta.sop_uid),
             sop_tag, db_mod.now_iso()))
        if left_series is not None:
            # ERRATA E41: the series the picture left goes when nothing is left
            # in it, and the study it was in is counted again (the study itself
            # stays: notes and drafts the person has on it are not dropped).
            left = con.execute("SELECT study_id FROM imaging_series WHERE id=? AND user_id=?",
                               (left_series, user_id)).fetchone()
            if left is not None:
                if con.execute("SELECT 1 FROM imaging_instances WHERE series_id=? LIMIT 1",
                               (left_series,)).fetchone() is None:
                    con.execute("DELETE FROM imaging_series WHERE id=? AND user_id=?", (left_series, user_id))
                if left["study_id"] != study_id:
                    _refresh_counts(con, ukey, user_id, left["study_id"])
        _refresh_counts(con, ukey, user_id, study_id)
    # after the commit: a rolled-back replace must not have destroyed the old files
    for blob_id in dict.fromkeys(stale_blobs):
        if blob_id != dicom_blob_id:
            _delete_blob_quiet(blobs, user_id, blob_id)
    return {"status": "ok", "name": name, "study_id": study_id,
            "series_id": series_id, "instance_id": instance_id,
            "modality": meta.modality, "frame_count": meta.frame_count,
            "study_date": meta.study_date}


def _mark_text_in_pictures(con, ukey, user_id: str, study) -> None:
    """Record in a study's sealed details that a picture of it has text drawn
    in (see text_in_pictures). `study` is its row; runs in the caller's
    transaction."""
    meta = _open_meta(ukey, study["meta_enc"], "study", study["id"])
    if meta.get("text_in_pictures") or (study["meta_enc"] is not None and not meta):
        return        # already recorded, or the details cannot be opened: leave them as they are
    meta["text_in_pictures"] = True
    con.execute("UPDATE imaging_studies SET meta_enc=? WHERE id=? AND user_id=?",
                (ukey.seal_json(meta, _aad("study", study["id"])), study["id"], user_id))


def discard_upload(blobs: BlobStore, user_id: str, blob_id: str | None) -> None:
    """Remove an uploaded original that was never indexed (refused file)."""
    if not blob_id:
        return
    used = db_mod.get_db().execute(
        "SELECT 1 FROM imaging_instances WHERE user_id=? AND dicom_blob=?",
        (user_id, blob_id)).fetchone()
    if used is None:
        _delete_blob_quiet(blobs, user_id, blob_id)


def _delete_blob_quiet(blobs: BlobStore, user_id: str, blob_id: str | None) -> None:
    if not blob_id:
        return
    try:
        blobs.delete(user_id, blob_id)
    except Exception:  # noqa: BLE001 — best-effort cleanup
        pass


# ------------------------------------------------------------------ leftovers
# A stored imaging file is reachable only through a picture: its original and
# thumbnail from imaging_instances, a cached frame from imaging_frames. The
# Imaging page shows pictures, and deleting a study removes the files its
# pictures point at. A file nothing points at is therefore one the person can
# neither see nor delete, while it still goes into their full export, the
# evidence packs and the packs for the care team. So none is left: an upload
# that fails removes what it stored (routes.upload, jobs.ingest_job,
# index_file, _frame), and start-up sweeps what an earlier version or a stop
# in the middle left behind (sweep_at_startup). The person's access history
# says when files went this way, and how many (note_removed).
#
# The kinds of stored file this lane writes; the sweep looks at these only.
BLOB_KINDS = ("dicom", "dicom_frame")
# Every column that points at a stored file (table, column).
BLOB_COLUMNS = (("imaging_instances", "dicom_blob"), ("imaging_instances", "thumb_blob"),
                ("imaging_frames", "blob_id"))


def _pointed_at(con, user_id: str) -> set:
    """The ids of the stored files the person's pictures point at."""
    used: set = set()
    for table, column in BLOB_COLUMNS:
        used.update(r[0] for r in con.execute(
            f"SELECT {column} FROM {table} WHERE user_id=? AND {column} IS NOT NULL", (user_id,)))
    return used


def discard_unindexed(blobs: BlobStore, user_id: str, blob_ids) -> int:
    """Remove the uploaded originals among `blob_ids` that no picture points
    at -> how many were removed (one that is gone already, as a refused file
    is, is not counted). For an upload that stopped part-way: the files it
    did not get to, or could not read, are not kept."""
    blob_ids = [b for b in dict.fromkeys(blob_ids or ()) if b]
    if not blob_ids:
        return 0
    used = _pointed_at(db_mod.get_db(), user_id)
    gone = 0
    for blob_id in blob_ids:
        if blob_id in used:
            continue
        try:
            blobs.delete(user_id, blob_id)      # raises when it is not stored
            gone += 1
        except Exception:  # noqa: BLE001 — gone already, or the start-up sweep takes it
            pass
    return gone


def note_removed(user_id: str, files: int, *, by: str | None = None) -> None:
    """One row in the person's access history for stored files that were
    removed because nothing pointed at them: how many, and nothing else.
    `by` is who the row names as having done it: the person, for an upload
    of theirs that failed; nobody (BALM itself) for the start-up sweep."""
    if int(files) > 0:
        audit_mod.record(by, "imaging.leftovers_removed", subject_user_id=user_id,
                         meta={"files": int(files)})


def upload_waiting(user_id: str) -> bool:
    """True while an upload of the person is queued or being read: its files
    are stored and no picture points at them yet."""
    return db_mod.get_db().execute(
        "SELECT 1 FROM jobs WHERE user_id=? AND kind='imaging.ingest'"
        " AND status IN ('queued','running') LIMIT 1", (user_id,)).fetchone() is not None


def sweep_leftovers(blobs: BlobStore, user_id: str) -> int:
    """Remove the person's stored imaging files that nothing points at -> how
    many (recorded in their access history). Nothing is removed while an
    upload of theirs is waiting.

    Start-up only (sweep_at_startup): it must not run beside requests or
    jobs, which store a file a moment before the row that points at it."""
    con = db_mod.get_db()
    if upload_waiting(user_id):
        return 0
    marks = ",".join("?" * len(BLOB_KINDS))
    stored = [r["id"] for r in con.execute(
        f"SELECT id FROM blobs WHERE user_id=? AND kind IN ({marks})", (user_id, *BLOB_KINDS))]
    if not stored:
        return 0
    used = _pointed_at(con, user_id)
    gone = 0
    for blob_id in stored:
        if blob_id not in used:
            blobs.delete(user_id, blob_id)
            gone += 1
    note_removed(user_id, gone)
    return gone


def _blob_store_beside_db(con) -> BlobStore | None:
    """The store of the files, found from where the database is: the data
    folder holds both (balm.core.web.create_app). None when that folder has no
    stored files, so nothing is ever removed from a place that was guessed."""
    for row in con.execute("PRAGMA database_list").fetchall():
        if row["name"] == "main" and row["file"]:
            folder = Path(row["file"]).parent
            return BlobStore(str(folder)) if (folder / "blobs").is_dir() else None
    return None


def sweep_at_startup() -> int:
    """Remove, for every account, the stored imaging files nothing points at
    (sweep_leftovers) -> how many. Runs from the lane's start-up hook, before
    any request or job. It never stops start-up: when it cannot run, the
    files stay for the next start and one fixed line says so."""
    try:
        con = db_mod.get_db()
        marks = ",".join("?" * len(BLOB_KINDS))
        owners = [r["user_id"] for r in con.execute(
            f"SELECT DISTINCT user_id FROM blobs WHERE kind IN ({marks})", BLOB_KINDS)]
        if not owners:
            return 0
        blobs = _blob_store_beside_db(con)
        if blobs is None:
            return 0
        return sum(sweep_leftovers(blobs, user_id) for user_id in owners)
    except Exception:  # noqa: BLE001 — tidying up must never keep the server down
        print("balm.imaging start-up: leftover files not swept", file=sys.stderr)
        return 0


def _refresh_counts(con, ukey, user_id: str, study_id: str) -> None:
    # A study can hold more than one kind of scan (PET + CT, X-ray + ultrasound):
    # list every kind its series carry, not only the first file's. The kinds
    # are sealed: every series of the study is opened, and the study's own
    # sealed facts are written again when the list changed.
    mods = sorted({m for m in (_series_facts(ukey, user_id, r)["modality"] for r in con.execute(
        "SELECT id, facts_enc FROM imaging_series WHERE study_id=? AND user_id=?",
        (study_id, user_id)).fetchall()) if m})
    study = con.execute("SELECT id, facts_enc FROM imaging_studies WHERE id=? AND user_id=?",
                        (study_id, user_id)).fetchone()
    if mods and study is not None:
        facts = _study_facts(ukey, user_id, study)
        if facts["modalities"] != ",".join(mods):
            facts["modalities"] = ",".join(mods)
            con.execute("UPDATE imaging_studies SET facts_enc=? WHERE id=? AND user_id=?",
                        (atrest.seal(ukey, "imaging", "studies", user_id, study_id, facts),
                         study_id, user_id))
    # the scanner's own series and pictures: what BALM derived is not counted
    con.execute(
        "UPDATE imaging_studies SET"
        f" series_count=(SELECT COUNT(*) FROM imaging_series WHERE study_id=?1 AND {_NOT_DERIVED}),"
        " instance_count=(SELECT COUNT(*) FROM imaging_instances i"
        f"   JOIN imaging_series s ON s.id=i.series_id WHERE s.study_id=?1 AND s.{_NOT_DERIVED}),"
        " frame_count=(SELECT COALESCE(SUM(i.frame_count),0) FROM imaging_instances i"
        f"   JOIN imaging_series s ON s.id=i.series_id WHERE s.study_id=?1 AND s.{_NOT_DERIVED})"
        " WHERE id=?1", (study_id,))
    for row in con.execute(
            "SELECT s.id AS sid FROM imaging_series s WHERE s.study_id=?",
            (study_id,)).fetchall():
        con.execute(
            "UPDATE imaging_series SET"
            " instance_count=(SELECT COUNT(*) FROM imaging_instances WHERE series_id=?1),"
            " frame_count=(SELECT COALESCE(SUM(frame_count),0) FROM imaging_instances"
            "   WHERE series_id=?1) WHERE id=?1", (row["sid"],))


# ------------------------------------------------------------------ reads
def study_date_of(user_id: str, study_id: str) -> str:
    row = _study_row(user_id, study_id)
    return _study_facts(_key_of(user_id, None), user_id, row)["study_date"] or ""


def _study_row(user_id: str, study_id: str):
    row = db_mod.get_db().execute(
        "SELECT * FROM imaging_studies WHERE user_id=? AND id=?",
        (user_id, study_id)).fetchone()
    if row is None:
        raise NotFound(study_id)
    return row


def _open_meta(ukey, blob, kind: str, row_id: str) -> dict:
    if blob is None:
        return {}
    try:
        v = ukey.open_json(blob, _aad(kind, row_id))
        return v if isinstance(v, dict) else {}
    except Exception:  # noqa: BLE001 — corrupt meta degrades, never crashes
        return {}


def list_studies(user_id: str, ukey=None) -> list[dict]:
    """The person's studies, newest first. With `ukey` each entry also carries
    the study description (sealed at rest), so a list card can show the name
    the imaging centre gave the study. `pictures_may_show_identifiers` is true
    for a study whose "name removed" download needs the warning beside it
    (text_in_pictures; without `ukey` it goes by the kind of scan alone)."""
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT * FROM imaging_studies WHERE user_id=?", (user_id,)).fetchall()
    if not rows:
        return []
    # date, kinds of scan and body part are sealed: opened here, and the list
    # is put newest study first as the SQL did when the date was a plain column
    fkey = _key_of(user_id, ukey)
    out = []
    for facts, r in _newest_first([(_study_facts(fkey, user_id, r), r) for r in rows]):
        drafts = con.execute(
            "SELECT COUNT(*) FROM imaging_drafts WHERE study_id=? AND user_id=?"
            " AND reviewed=0", (r["id"], user_id)).fetchone()[0]
        meta = _open_meta(ukey, r["meta_enc"], "study", r["id"]) if ukey is not None else {}
        modalities = [m for m in (facts["modalities"] or "").split(",") if m]
        out.append({
            "id": r["id"], "study_date": facts["study_date"], "desc": str(meta.get("desc") or ""),
            "modalities": modalities,
            "body_part": facts["body_part"], "series_count": r["series_count"],
            "instance_count": r["instance_count"], "frame_count": r["frame_count"],
            "pending_drafts": int(drafts), "created": r["created"],
            "pictures_may_show_identifiers": text_in_pictures(modalities, meta),
        })
    return out


# A pasted radiologist's report (the report check). The whole text is kept,
# sealed inside the check's result like the rest of it; its opening is kept
# beside it for lists. Rows written before the whole text was kept hold the
# opening only, and are read as they are.
REPORT_EXCERPT_CHARS = 300
REPORT_TEXT_CHARS = 200_000


def report_fields(report: str) -> dict:
    """What a report check keeps of the pasted report."""
    text = str(report or "").strip()
    return {"report_excerpt": text[:REPORT_EXCERPT_CHARS], "report_text": text[:REPORT_TEXT_CHARS]}


def _listed_result(result: dict, whole_reports: bool) -> dict:
    """A report check's result for a list: the opening of the report, never
    the whole text (unless asked for, as the lane export does)."""
    if whole_reports or not isinstance(result, dict) or "report_text" not in result:
        return result
    return {k: v for k, v in result.items() if k != "report_text"}


def study_detail(user_id: str, ukey, study_id: str, *, whole_reports: bool = False) -> dict:
    """One study with its series, notes, AI drafts and report checks.
    `whole_reports`: carry the whole pasted report in each check's result
    (`report_text`); by default a check carries its opening only
    (`report_excerpt`)."""
    con = db_mod.get_db()
    row = _study_row(user_id, study_id)
    meta = _open_meta(ukey, row["meta_enc"], "study", study_id)
    fkey = _key_of(user_id, ukey)
    facts = _study_facts(fkey, user_id, row)
    series = []
    for sfacts, sr in _series_in_order(fkey, user_id, study_id):
        smeta = _open_meta(ukey, sr["meta_enc"], "series", sr["id"])
        inst_rows = con.execute(
            "SELECT id, instance_number, position, frame_count, rows, cols,"
            " thumb_blob FROM imaging_instances WHERE series_id=? AND user_id=?"
            " ORDER BY COALESCE(instance_number, 1e9), position",
            (sr["id"], user_id)).fetchall()
        instances = [{
            "id": i["id"], "instance_number": i["instance_number"],
            "position": i["position"], "frames": i["frame_count"],
            "rows": i["rows"], "cols": i["cols"],
            "thumb": i["thumb_blob"],
        } for i in inst_rows]
        fps = None
        if sr["frame_time_ms"] and sr["frame_time_ms"] > 0:
            fps = round(1000.0 / sr["frame_time_ms"], 2)
        series.append({
            "id": sr["id"], "series_uid": sfacts["series_uid"],
            "series_number": sr["series_number"], "modality": sfacts["modality"],
            "body_part": sfacts["body_part"], "instances": instances,
            "frame_count": sr["frame_count"], "instance_count": sr["instance_count"],
            "rows": sr["rows"], "cols": sr["cols"], "fps": fps,
            "frame_time_ms": sr["frame_time_ms"],
            "desc": smeta.get("desc", ""),
            "photometric": smeta.get("photometric", "MONOCHROME2"),
            "pixel_spacing": smeta.get("pixel_spacing"),
            "window": smeta.get("window"),
            "presets": presets.presets_for(sfacts["modality"]),
            "derived": is_derived(sfacts["series_uid"]),
        })
    notes = [
        {"id": n["id"], "text": _open_meta(ukey, n["note_enc"], "note", n["id"]).get("t", ""),
         "created": n["created"], "updated": n["updated"]}
        for n in con.execute(
            "SELECT * FROM imaging_notes WHERE study_id=? AND user_id=?"
            " ORDER BY created", (study_id, user_id)).fetchall()
    ]
    drafts = [
        {"id": d["id"], "status": d["status"], "model": d["model"],
         "reviewed": bool(d["reviewed"]), "created": d["created"],
         "draft": _open_meta(ukey, d["draft_enc"], "draft", d["id"])}
        for d in con.execute(
            "SELECT * FROM imaging_drafts WHERE study_id=? AND user_id=?"
            " ORDER BY created DESC", (study_id, user_id)).fetchall()
    ]
    concordances = [
        {"id": c["id"], "model": c["model"], "created": c["created"],
         "result": _listed_result(_open_meta(ukey, c["result_enc"], "concordance", c["id"]), whole_reports)}
        for c in con.execute(
            "SELECT * FROM imaging_concordance WHERE study_id=? AND user_id=?"
            " ORDER BY created DESC", (study_id, user_id)).fetchall()
    ]
    return {
        "id": row["id"], "study_uid": facts["study_uid"], "study_date": facts["study_date"],
        "modalities": [m for m in (facts["modalities"] or "").split(",") if m],
        "body_part": facts["body_part"], "series": series,
        "series_count": row["series_count"], "instance_count": row["instance_count"],
        "frame_count": row["frame_count"], "created": row["created"],
        "desc": meta.get("desc", ""), "notes": notes, "ai_drafts": drafts,
        "concordances": concordances,
    }


# ------------------------------------------------------------------ frames
def _instance_row(user_id: str, instance_id: str):
    row = db_mod.get_db().execute(
        "SELECT * FROM imaging_instances WHERE user_id=? AND id=?",
        (user_id, instance_id)).fetchone()
    if row is None:
        raise NotFound(instance_id)
    return row


def _colour_meta(imeta: dict) -> dict:
    """Instance meta as it applies to a colour frame: the samples are the
    colours themselves (no rescale, never inverted), opened as stored."""
    return {**imeta, "slope": 1.0, "intercept": 0.0, "photometric": "RGB",
            "colour": True, "window": list(dicom.COLOUR_WINDOW)}


def _png_is_colour(png: bytes) -> bool:
    """True when a stored frame PNG is RGB (IHDR colour type 2), not grey."""
    return len(png) > 25 and png[25] == 2


def _png_samples(png: bytes) -> np.ndarray:
    """The samples of a stored frame PNG: (rows, cols) uint16 for a grey
    frame, (rows, cols, 3) uint8 for a colour one."""
    from PIL import Image

    with Image.open(io.BytesIO(png)) as img:
        if img.mode in ("RGB", "RGBA", "P"):
            return np.array(img.convert("RGB"), dtype=np.uint8)
        return np.asarray(img, dtype=np.uint16)


# ERRATA E41: a first look at a frame opens the instance's whole file (decrypt
# and parse, about twice its size; a YBR_FULL_422 clip decodes every frame).
# Those opens run one at a time per instance, so a slider drag over a clip
# that sends many requests at once costs one file's worth of memory, not one
# per request, and a request that waited finds its frame already cached.
_OPENING: dict[str, list] = {}   # instance id -> [lock, requests holding or waiting]
_OPENING_GUARD = threading.Lock()


@contextmanager
def _opening(instance_id: str):
    with _OPENING_GUARD:
        entry = _OPENING.setdefault(instance_id, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _OPENING_GUARD:
            entry[1] -= 1
            if entry[1] == 0 and _OPENING.get(instance_id) is entry:
                del _OPENING[instance_id]


def _frame(user_id: str, ukey, blobs: BlobStore, instance_id: str, frame: int,
           *, samples: bool) -> tuple["object", bytes, dict]:
    """One frame of one of the person's instances: (samples or None, the stored
    PNG, instance meta). Decoded from the original file the first time, then
    served from the frame cache.

    The cache lookup is keyed by (instance_id, frame) — the same SOP instance
    from another user is a NotFound before we ever reach the cache. Only the
    frame that was asked for is ever decoded."""
    con = db_mod.get_db()
    row = _instance_row(user_id, instance_id)
    frame = int(frame)
    if frame < 0 or frame >= row["frame_count"]:
        raise NotFound(f"{instance_id}#{frame}")
    imeta = _open_meta(ukey, row["meta_enc"], "instance", instance_id)

    def cached():
        return con.execute(
            "SELECT blob_id FROM imaging_frames WHERE instance_id=? AND frame=?"
            " AND user_id=?", (instance_id, frame, user_id)).fetchone()

    hit = cached()
    if hit is None:
        with _opening(instance_id):
            hit = cached()   # cached by the request this one waited for
            if hit is None:
                return _decode_frame(user_id, blobs, instance_id, frame, row, imeta, con)
    png = blobs.get(user_id, hit["blob_id"])
    if _png_is_colour(png):
        return (_png_samples(png) if samples else None), png, _colour_meta(imeta)
    slope = imeta.get("slope", 1.0)
    intercept = imeta.get("intercept", 0.0)
    return ((_png_samples(png) if samples else None), png,
            {**imeta, "slope": slope, "intercept": intercept})


def _decode_frame(user_id: str, blobs: BlobStore, instance_id: str, frame: int,
                  row, imeta: dict, con) -> tuple["object", bytes, dict]:
    """Decode one frame from the original file and keep its PNG in the frame
    cache (the caller holds _opening(instance_id))."""
    data = blobs.get(user_id, row["dicom_blob"])
    pixels = dicom.Pixels(dicom.load_dataset(data))
    raw = pixels.frame(min(frame, pixels.frames - 1))
    if dicom.is_colour(raw):
        arr = raw
        meta_out = _colour_meta(imeta)
        png = dicom.encode_png_rgb(arr, pixel_spacing=imeta.get("pixel_spacing"))
    else:
        # decode from raw pixels with the ORIGINAL rescale (meta.slope/intercept
        # are already display values — re-remapping them would double the offset)
        arr, slope, intercept = dicom.to_uint16(
            raw, imeta.get("decode_slope", 1.0),
            imeta.get("decode_intercept", 0.0), bool(imeta.get("signed", False)))
        meta_out = {**imeta, "slope": slope, "intercept": intercept}
        png = dicom.encode_png16(
            arr, slope=slope, intercept=intercept,
            photometric=imeta.get("photometric", "MONOCHROME2"),
            window=tuple(imeta["window"]) if imeta.get("window") else None,
            pixel_spacing=imeta.get("pixel_spacing"))
    blob = blobs.put(user_id, "dicom_frame", png, mime="image/png",
                     name_hint=f"{instance_id}.{frame}.png")
    try:
        with db_mod.tx(con):
            require_active_user(user_id, con)
            added = con.execute(
                "INSERT OR IGNORE INTO imaging_frames(id, user_id, instance_id,"
                " frame, blob_id, created) VALUES(?,?,?,?,?,?)",
                ("fr_" + secrets.token_hex(8), user_id, instance_id, frame,
                 blob.id, db_mod.now_iso())).rowcount
    except BaseException:
        # the cache row was not written (the picture went meanwhile, or the
        # account did): its file is not kept either
        _delete_blob_quiet(blobs, user_id, blob.id)
        raise
    if not added:
        # another request cached this frame first: its file is the one in use
        _delete_blob_quiet(blobs, user_id, blob.id)
    return arr, png, meta_out


def frame_data(user_id: str, ukey, blobs: BlobStore, instance_id: str,
               frame: int = 0) -> tuple["object", dict]:
    """Owner-only decoded frame + instance meta.

    A grey frame is (rows, cols) uint16 stored values; `slope` / `intercept`
    in the meta turn them into modality values. A colour frame is
    (rows, cols, 3) uint8 RGB with slope 1, intercept 0, photometric "RGB"
    and the identity window (dicom.COLOUR_WINDOW): dicom.render_8bit and
    dicom.encode_png8 take either."""
    arr, _png, meta = _frame(user_id, ukey, blobs, instance_id, frame, samples=True)
    return arr, meta


def frame_png(user_id: str, ukey, blobs: BlobStore, instance_id: str,
              frame: int = 0) -> tuple[bytes, dict]:
    """The stored PNG of one frame plus response headers: 16-bit grayscale for
    a grey picture, 8-bit RGB for a colour one (X-Photometric: RGB). The bytes
    are the cached file itself; a cached frame is not decoded to be served."""
    _arr, png, imeta = _frame(user_id, ukey, blobs, instance_id, frame, samples=False)
    headers = {
        "X-Rescale-Slope": repr(float(imeta.get("slope", 1.0))),
        "X-Rescale-Intercept": repr(float(imeta.get("intercept", 0.0))),
        "X-Photometric": str(imeta.get("photometric", "MONOCHROME2")),
    }
    return png, headers


def thumbnail(user_id: str, ukey, blobs: BlobStore, instance_id: str) -> bytes:
    row = _instance_row(user_id, instance_id)
    if not row["thumb_blob"]:
        frame_png(user_id, ukey, blobs, instance_id, 0)  # warm cache
        row = _instance_row(user_id, instance_id)
    return blobs.get(user_id, row["thumb_blob"])


# ------------------------------------------------------------------ key frames
def key_frames(user_id: str, study_id: str, max_series: int = KEYFRAME_MAX_SERIES) -> list[dict]:
    """Middle frame of the middle instance of each of the first series.
    (What the AI read looked at before ERRATA E18; the read now covers every
    series through engine/readplan.py. Kept as a store query.)"""
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    series = _series_in_order(_key_of(user_id, None), user_id, study_id)[:max(0, int(max_series))]
    out = []
    for sfacts, sr in series:
        insts = con.execute(
            "SELECT id, frame_count FROM imaging_instances WHERE series_id=?"
            " AND user_id=? ORDER BY COALESCE(instance_number, 1e9), position",
            (sr["id"], user_id)).fetchall()
        if not insts:
            continue
        mid = insts[len(insts) // 2]
        out.append({
            "series_id": sr["id"], "modality": sfacts["modality"],
            "instance_id": mid["id"], "frame": (mid["frame_count"] or 1) // 2,
        })
    return out


# ------------------------------------------------------------------ AI read
def instance_header_facts(user_id: str, blobs: BlobStore, instance_id: str) -> dict:
    """Plane and request text of one of the person's instances, from its DICOM
    header (dicom.header_facts). Owner-only; anything unreadable is {}."""
    row = _instance_row(user_id, instance_id)
    try:
        data = blobs.get(user_id, row["dicom_blob"])
    except Exception:  # noqa: BLE001 — a missing original adds no facts
        return {}
    return dicom.header_facts(data)


def notes_through(user_id: str, ukey, study_id: str, limit: int = 12) -> list[dict]:
    """The person's own notes on this study and on their EARLIER studies (by
    study date), newest study first: [{text, study_date, desc, this_study}].
    A study with no date counts as earlier only when it is this study."""
    row = _study_row(user_id, study_id)
    fkey = _key_of(user_id, ukey)
    this_date = _study_facts(fkey, user_id, row)["study_date"] or ""
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT n.id AS nid, n.note_enc AS note_enc, n.created AS created, s.id AS sid,"
        " s.id AS id, s.facts_enc AS facts_enc, s.meta_enc AS meta_enc"
        " FROM imaging_notes n JOIN imaging_studies s ON s.id=n.study_id"
        " WHERE n.user_id=? AND s.user_id=? ORDER BY n.rowid",
        (user_id, user_id)).fetchall()
    # the study dates are sealed: opened once per study, then ordered as
    # ORDER BY (s.id=?) DESC, COALESCE(s.study_date,'') DESC, n.created DESC did
    dates: dict = {}
    for r in rows:
        if r["sid"] not in dates:
            dates[r["sid"]] = _study_facts(fkey, user_id, r)["study_date"] or ""
    rows = atrest.ordered(rows, (lambda r: 1 if r["sid"] == study_id else 0, "desc"),
                          (lambda r: dates[r["sid"]], "desc"),
                          (lambda r: r["created"], "desc"))
    out = []
    for r in rows:
        mine = r["sid"] == study_id
        date = dates[r["sid"]]
        if not mine and not (date and this_date and date <= this_date):
            continue
        text = str(_open_meta(ukey, r["note_enc"], "note", r["nid"]).get("t") or "").strip()
        if not text:
            continue
        out.append({"text": text, "study_date": date, "this_study": mine,
                    "desc": str(_open_meta(ukey, r["meta_enc"], "study", r["sid"]).get("desc") or "")})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ notes
def add_note(user_id: str, ukey, study_id: str, text: str) -> dict:
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    note_id = "no_" + secrets.token_hex(8)
    now = db_mod.now_iso()
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(
            "INSERT INTO imaging_notes(id, user_id, study_id, note_enc, created,"
            " updated) VALUES(?,?,?,?,?,?)",
            (note_id, user_id, study_id, ukey.seal_json({"t": text[:8000]},
                                                        _aad("note", note_id)),
             now, now))
    return {"id": note_id, "created": now}


def delete_note(user_id: str, ukey, note_id: str) -> dict:
    """Delete one note; returns {study_id, text} of what was deleted (text None
    when it could not be opened) so the caller can take its timeline entry out."""
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM imaging_notes WHERE user_id=? AND id=?",
                      (user_id, note_id)).fetchone()
    if row is None:
        raise NotFound(note_id)
    try:
        text = ukey.open_json(row["note_enc"], _aad("note", note_id)).get("t")
    except Exception:  # noqa: BLE001 — an unreadable note is still deleted
        text = None
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute("DELETE FROM imaging_notes WHERE id=?", (note_id,))
    return {"study_id": row["study_id"], "text": text if isinstance(text, str) else None}


# ------------------------------------------------------------------ drafts
def save_draft(user_id: str, ukey, study_id: str, draft: dict, model: str,
               status: str = "draft") -> dict:
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    draft_id = "ad_" + secrets.token_hex(8)
    now = db_mod.now_iso()
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(
            "INSERT INTO imaging_drafts(id, user_id, study_id, model, status,"
            " reviewed, draft_enc, created) VALUES(?,?,?,?,?,0,?,?)",
            (draft_id, user_id, study_id, model[:64], status,
             ukey.seal_json(draft, _aad("draft", draft_id)), now))
    return {"id": draft_id, "created": now}


def mark_draft_reviewed(user_id: str, draft_id: str) -> None:
    con = db_mod.get_db()
    row = con.execute("SELECT id FROM imaging_drafts WHERE user_id=? AND id=?",
                      (user_id, draft_id)).fetchone()
    if row is None:
        raise NotFound(draft_id)
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute("UPDATE imaging_drafts SET reviewed=1 WHERE id=?", (draft_id,))


def latest_draft(user_id: str, ukey, study_id: str) -> dict | None:
    row = db_mod.get_db().execute(
        "SELECT * FROM imaging_drafts WHERE user_id=? AND study_id=?"
        " ORDER BY created DESC LIMIT 1", (user_id, study_id)).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "model": row["model"], "status": row["status"],
            "draft": _open_meta(ukey, row["draft_enc"], "draft", row["id"])}


def save_concordance(user_id: str, ukey, study_id: str, result: dict, model: str) -> dict:
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    cid = "cc_" + secrets.token_hex(8)
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(
            "INSERT INTO imaging_concordance(id, user_id, study_id, model,"
            " result_enc, created) VALUES(?,?,?,?,?,?)",
            (cid, user_id, study_id, model[:64],
             ukey.seal_json(result, _aad("concordance", cid)), db_mod.now_iso()))
    return {"id": cid}


# ------------------------------------------------------------------ derived series
def _derived_file(study_uid: str, series_uid: str, number: int, pixels: np.ndarray, name: str,
                  window: tuple[float, float], modality: str, intercept: float) -> bytes:
    """One derived picture as a DICOM file BALM's own index can take: 16-bit
    grey, marked DERIVED, carrying no detail of any person."""
    from pydicom.dataset import Dataset, FileMetaDataset  # noqa: PLC0415
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid  # noqa: PLC0415

    sop_class, sop_uid = "1.2.840.10008.5.1.4.1.1.7", generate_uid(prefix=DERIVED_UID_PREFIX)
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = sop_class
    meta.MediaStorageSOPInstanceUID = sop_uid
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.ImplementationClassUID = DERIVED_UID_PREFIX + "1"
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID, ds.SOPInstanceUID = sop_class, sop_uid
    ds.StudyInstanceUID, ds.SeriesInstanceUID = study_uid, series_uid
    ds.Modality = modality
    ds.ImageType = ["DERIVED", "SECONDARY", "SUBTRACTION"]
    ds.SeriesDescription = name[:64]
    ds.InstanceNumber = number
    arr = np.ascontiguousarray(pixels, dtype=np.uint16)
    ds.Rows, ds.Columns = int(arr.shape[0]), int(arr.shape[1])
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 12, 11, 0
    ds.RescaleSlope, ds.RescaleIntercept = 1, int(intercept)
    ds.WindowCenter, ds.WindowWidth = int(window[0]), int(window[1])
    ds.PixelData = arr.tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def delete_derived(user_id: str, blobs: BlobStore, study_id: str) -> int:
    """Remove the series BALM derived for a study (their files too) -> how many."""
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    rows = [r["id"] for r in con.execute(
        f"SELECT id FROM imaging_series WHERE study_id=? AND user_id=? AND NOT ({_NOT_DERIVED})",
        (study_id, user_id))]
    if not rows:
        return 0
    marks = ",".join("?" * len(rows))
    blob_ids: list[str] = []
    for r in con.execute(f"SELECT dicom_blob AS d, thumb_blob AS t FROM imaging_instances"
                         f" WHERE user_id=? AND series_id IN ({marks})", (user_id, *rows)):
        blob_ids.extend(b for b in (r["d"], r["t"]) if b)
    for r in con.execute(f"SELECT f.blob_id AS b FROM imaging_frames f JOIN imaging_instances i"
                         f" ON i.id=f.instance_id WHERE f.user_id=? AND i.series_id IN ({marks})",
                         (user_id, *rows)):
        if r["b"]:
            blob_ids.append(r["b"])
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(f"DELETE FROM imaging_frames WHERE user_id=? AND instance_id IN (SELECT id FROM"
                    f" imaging_instances WHERE user_id=? AND series_id IN ({marks}))", (user_id, user_id, *rows))
        con.execute(f"DELETE FROM imaging_instances WHERE user_id=? AND series_id IN ({marks})", (user_id, *rows))
        con.execute(f"DELETE FROM imaging_series WHERE user_id=? AND id IN ({marks})", (user_id, *rows))
        _refresh_counts(con, _key_of(user_id, None), user_id, study_id)
    for b in set(blob_ids):
        _delete_blob_quiet(blobs, user_id, b)
    return len(rows)


def save_derived(user_id: str, ukey, blobs: BlobStore, study_id: str, name: str, pictures: list,
                 window: tuple[float, float], *, modality: str = "MR", intercept: float = 0.0) -> str:
    """Store pictures BALM derived (uint16 arrays, in order) as ONE series of
    the study, replacing any it derived before -> the series id. The series is
    named `name`, opens with `window` and is marked derived (see
    DERIVED_UID_PREFIX). Raises ValueError when a picture cannot be stored;
    nothing of the new series is then kept."""
    from pydicom.uid import generate_uid  # noqa: PLC0415

    study = _study_row(user_id, study_id)
    if not pictures:
        raise ValueError("no pictures to store")
    study_uid = _study_facts(_key_of(user_id, ukey), user_id, study)["study_uid"]
    delete_derived(user_id, blobs, study_id)
    series_uid = generate_uid(prefix=DERIVED_UID_PREFIX)
    series_id = ""
    for i, pixels in enumerate(pictures, 1):
        data = _derived_file(study_uid, series_uid, i, pixels, name, window, modality, intercept)
        res = index_file(user_id, ukey, blobs, data, f"derived-{i:04d}.dcm")
        if res["status"] != "ok":
            delete_derived(user_id, blobs, study_id)
            raise ValueError(f"a derived picture could not be stored ({res.get('code')})")
        series_id = res["series_id"]
    return series_id


# ------------------------------------------------------------------ delete
def delete_study(user_id: str, ukey, blobs: BlobStore, study_id: str) -> dict:
    """Delete the study and everything stored under it; returns {draft_ids}: the
    AI drafts that went with it (their timeline entries point at the draft)."""
    con = db_mod.get_db()
    _study_row(user_id, study_id)
    draft_ids = [r["id"] for r in con.execute(
        "SELECT id FROM imaging_drafts WHERE study_id=? AND user_id=?", (study_id, user_id))]
    # Only THIS study's stored files: originals, thumbnails and cached frames.
    # (Collecting by user alone would also destroy every other study's images.)
    blob_ids: list[str] = []
    for r in con.execute(
            "SELECT i.dicom_blob AS d, i.thumb_blob AS t FROM imaging_instances i"
            " JOIN imaging_series s ON s.id=i.series_id"
            " WHERE s.study_id=? AND i.user_id=?", (study_id, user_id)):
        blob_ids.extend(b for b in (r["d"], r["t"]) if b)
    for r in con.execute(
            "SELECT f.blob_id AS b FROM imaging_frames f"
            " JOIN imaging_instances i ON i.id=f.instance_id"
            " JOIN imaging_series s ON s.id=i.series_id"
            " WHERE s.study_id=? AND f.user_id=?", (study_id, user_id)):
        if r["b"]:
            blob_ids.append(r["b"])
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(
            "DELETE FROM imaging_frames WHERE user_id=? AND instance_id IN"
            " (SELECT i.id FROM imaging_instances i JOIN imaging_series s"
            "  ON s.id=i.series_id WHERE s.study_id=? AND i.user_id=?)",
            (user_id, study_id, user_id))
        con.execute(
            "DELETE FROM imaging_instances WHERE user_id=? AND series_id IN"
            " (SELECT id FROM imaging_series WHERE study_id=? AND user_id=?)",
            (user_id, study_id, user_id))
        con.execute("DELETE FROM imaging_series WHERE study_id=? AND user_id=?",
                    (study_id, user_id))
        con.execute("DELETE FROM imaging_notes WHERE study_id=? AND user_id=?",
                    (study_id, user_id))
        con.execute("DELETE FROM imaging_drafts WHERE study_id=? AND user_id=?",
                    (study_id, user_id))
        con.execute("DELETE FROM imaging_concordance WHERE study_id=? AND user_id=?",
                    (study_id, user_id))
        con.execute("DELETE FROM imaging_studies WHERE id=? AND user_id=?",
                    (study_id, user_id))
    for b in set(blob_ids):
        _delete_blob_quiet(blobs, user_id, b)
    return {"draft_ids": draft_ids}


# ------------------------------------------------------------------ exports
def export_readme(warn: bool, notes: bool) -> str:
    """README.txt of the "name removed" download: what is in the zip, what was
    removed, what is still inside, and what may still be visible in the
    pictures. `warn` puts the warning first. The two lists follow the rules in
    engine/dicom.py (DEID_DROP_TAGS, DEID_KEEP_TAGS)."""
    def para(text: str) -> str:
        return textwrap.fill(text, width=78, initial_indent="  ", subsequent_indent="  ")

    def bullets(items) -> list[str]:
        return [textwrap.fill(item, width=78, initial_indent="  - ", subsequent_indent="    ")
                for item in items]

    lines = ["BALM imaging download (name removed)", ""]
    if warn:
        lines += ["LOOK BEFORE YOU SHARE", para(EXPORT_WARNING), ""]
    lines += [
        "What is in this zip",
        "  dicom/         the pictures of one imaging study, as DICOM files",
        "  manifest.json  a list of those files",
    ]
    if notes:
        lines.append("  notes.json     your own notes on this study, exactly as you wrote them")
    lines += [
        "",
        "What was removed from the data of each file, wherever it occurred",
        *bullets(EXPORT_REMOVED),
        "",
        "What is still inside",
        *bullets(EXPORT_KEPT),
        para("So this is a copy with your name taken out, not an anonymous one. Someone "
             "who knows when you had the scan, or who has another copy of it, can tell "
             "that it is yours."),
        "",
        "What may still be visible in the pictures",
        para(EXPORT_CAUTION),
        "",
    ]
    return "\n".join(lines)


def export_study_zip(user_id: str, ukey, blobs: BlobStore, study_id: str) -> bytes:
    """The "name removed" download: the study's DICOM files with the fields
    that name the person, the hospital and the doctors stripped from each
    file's data at every level, and all private tags (dicom.deidentified_bytes),
    with README.txt, manifest.json and the person's notes.

    Only the file's data is changed, never a picture, and no redaction of the
    pictures is attempted: a name, a date or an ID drawn into a picture (usual
    on ultrasound and saved screens) is still there. README.txt and the
    manifest say so in every export (EXPORT_CAUTION), and say it first and
    stronger (EXPORT_WARNING, `pictures_may_show_identifiers`) when the study
    is one where it is likely: text_in_pictures, or a file's header that says
    text is burned in (read here from every file, and then recorded on the
    study so the page warns beside the button from now on)."""
    detail = study_detail(user_id, ukey, study_id)
    study = _study_row(user_id, study_id)
    study_meta = _open_meta(ukey, study["meta_enc"], "study", study_id)
    burned = False
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        manifest = {
            "study_uid": detail["study_uid"], "study_date": detail["study_date"],
            "deidentified": True,
            "note": "Names, patient, visit and order identifiers and who issued them,"
                    " institution, physician, operator and station names, comment fields,"
                    " overlays and private tags"
                    " were removed at every level of each file. Dates and times, age, sex,"
                    " descriptions, protocol names and UIDs are kept — treat the export as"
                    " de-identified, not anonymous.",
            "removed": list(EXPORT_REMOVED),
            "kept": list(EXPORT_KEPT),
            "series": [],
        }
        n = 0
        for s in detail["series"]:
            if s.get("derived"):
                continue          # made by BALM, not part of the study as it was taken
            smani = {"series_uid": s["series_uid"], "modality": s["modality"],
                     "instances": []}
            for inst in s["instances"]:
                raw = blobs.get(user_id, _dicom_blob_of(user_id, inst["id"]))
                ds = dicom.dcmread(io.BytesIO(raw), force=True)
                burned = burned or dicom.burned_in(ds)
                deid = dicom.deidentified_bytes(ds)
                n += 1
                fname = f"{s['modality'] or 'UNK'}-{int(s['series_number'] or 0):03d}-{n:04d}.dcm"
                zf.writestr(f"dicom/{fname}", deid)
                smani["instances"].append({"file": f"dicom/{fname}",
                                           "sop": inst["id"], "frames": inst["frames"]})
            manifest["series"].append(smani)
        # Stripping the file details cannot reach text that is part of the
        # picture: every export says so, and one where it is likely says it
        # first, instead of promising more.
        warn = burned or text_in_pictures(detail["modalities"], study_meta, detail["series"])
        manifest["note"] += " " + EXPORT_CAUTION
        if warn:
            manifest["pictures_may_show_identifiers"] = True
            manifest["note"] += " " + EXPORT_WARNING
        if detail["notes"]:
            zf.writestr("notes.json", json.dumps(
                [{"created": x["created"], "text": x["text"]} for x in detail["notes"]],
                indent=2))
        zf.writestr("README.txt", export_readme(warn, bool(detail["notes"])))
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    if burned and not study_meta.get("text_in_pictures"):
        # a study indexed before the header was looked at: record what it says
        con = db_mod.get_db()
        with db_mod.tx(con):
            require_active_user(user_id, con)
            _mark_text_in_pictures(con, ukey, user_id, study)
    return buf.getvalue()


def _dicom_blob_of(user_id: str, instance_id: str) -> str:
    row = _instance_row(user_id, instance_id)
    return row["dicom_blob"]


def _exported_check(check: dict) -> dict:
    """A report check as the lane export carries it. The whole pasted report
    sits on the check's own row as `report_text`, where the cards that read
    this export find it (they read the plain fields of a row that has an id);
    the result keeps the opening (`report_excerpt`). A check stored before the
    whole text was kept has the opening only and is exported as it always was."""
    result = check.get("result")
    if not isinstance(result, dict) or not result.get("report_text"):
        return check
    return {**{k: v for k, v in check.items() if k != "result"},
            "report_text": result["report_text"],
            "result": {k: v for k, v in result.items() if k != "report_text"}}


def lane_export(rc) -> dict[str, bytes]:
    """ERRATA E1 lane export hook: the user's whole imaging lane."""
    user_id = rc.user.id
    ukey = rc.ukey
    blobs = rc.blobs
    files: dict[str, bytes] = {}
    studies = list_studies(user_id)
    index = []
    for st in studies:
        try:
            detail = study_detail(user_id, ukey, st["id"], whole_reports=True)
        except NotFound:
            continue
        detail["concordances"] = [_exported_check(c) for c in detail["concordances"]]
        index.append({"id": st["id"], "study_uid": detail["study_uid"],
                      "study_date": st["study_date"], "series": [
                          {"series_uid": s["series_uid"], "modality": s["modality"],
                           "instances": len(s["instances"]), **({"derived": True} if s.get("derived") else {})}
                          for s in detail["series"]]})
        files[f"imaging/{st['id']}/study.json"] = json.dumps(
            {k: v for k, v in detail.items() if k != "series"}, indent=2,
            default=str).encode()
        if detail["notes"]:
            files[f"imaging/{st['id']}/notes.json"] = json.dumps(
                detail["notes"], indent=2, default=str).encode()
        for d in detail["ai_drafts"]:
            files[f"imaging/{st['id']}/ai-draft-{d['id']}.json"] = json.dumps(
                d, indent=2, default=str).encode()
        for c in detail["concordances"]:
            files[f"imaging/{st['id']}/concordance-{c['id']}.json"] = json.dumps(
                c, indent=2, default=str).encode()
    files["imaging/index.json"] = json.dumps(index, indent=2).encode()
    return files


# ------------------------------------------------------------------ summary
def study_summary(user_id: str, ukey, study_id: str) -> dict | None:
    """Compact study summary for other lanes (V-SWARM request, BOARD
    2026-11-07T06:29Z): {title, modality, body_part, occurred_at, n_series,
    read_state}. None when the study is unknown or another user's."""
    try:
        row = _study_row(user_id, study_id)
    except NotFound:
        return None
    meta = _open_meta(ukey, row["meta_enc"], "study", study_id)
    facts = _study_facts(_key_of(user_id, ukey), user_id, row)
    con = db_mod.get_db()
    drafts = con.execute(
        "SELECT COUNT(*) FROM imaging_drafts WHERE study_id=? AND user_id=?",
        (study_id, user_id)).fetchone()[0]
    pending = con.execute(
        "SELECT COUNT(*) FROM imaging_drafts WHERE study_id=? AND user_id=?"
        " AND reviewed=0", (study_id, user_id)).fetchone()[0]
    modality = (facts["modalities"] or "").split(",")[0] or "OT"
    title = meta.get("desc") or f"{modality} study"
    if drafts == 0:
        read_state = "none"
    elif pending:
        read_state = "pending_review"
    else:
        read_state = "reviewed"
    return {
        "title": f"{title} — {row['frame_count']} {'frame' if row['frame_count'] == 1 else 'frames'}",
        "modality": modality,
        "body_part": facts["body_part"],
        "occurred_at": facts["study_date"],
        "n_series": row["series_count"],
        "read_state": read_state,
    }


def card_summary(rc) -> dict:
    user_id = rc.user.id
    con = db_mod.get_db()
    studies = con.execute(
        "SELECT COUNT(*) FROM imaging_studies WHERE user_id=?", (user_id,)).fetchone()[0]
    # the newest study by its (sealed) date, as the SQL picked it
    last = None
    study_rows = con.execute(
        "SELECT id, facts_enc, created FROM imaging_studies WHERE user_id=?", (user_id,)).fetchall()
    if study_rows:
        fkey = _key_of(user_id, getattr(rc, "ukey", None))
        newest = _newest_first([(_study_facts(fkey, user_id, r), r) for r in study_rows])[0]
        last = {"study_date": newest[0]["study_date"], "created": newest[1]["created"]}
    pending = con.execute(
        "SELECT COUNT(*) FROM imaging_drafts WHERE user_id=? AND reviewed=0",
        (user_id,)).fetchone()[0]
    rows = [
        {"label": "Studies", "value": str(int(studies))},
        {"label": "Last study", "value": (last["study_date"] or "—") if last else "—"},
        {"label": "Pending AI drafts",
         "value": str(int(pending)),
         "hint": "draft findings to review" if pending else None},
    ]
    out = {
        "rows": rows,
        "source": "imaging lane",
        "as_of": db_mod.now_iso(),
        "stale": False,
    }
    if pending:
        out["badge"] = {"text": f"{int(pending)} draft{'s' if pending != 1 else ''} to review",
                        "tone": "hold"}
    return out


# ------------------------------------------------- start-up backfill (H5)
def _convert_study(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "imaging", active_only=False)
    con.execute(
        "UPDATE imaging_studies SET facts_enc=?, uid_tag=?, study_uid=id, study_date=NULL,"
        " modalities='', body_part=NULL WHERE id=? AND user_id=?",
        (_seal_study(ukey, uid, row["id"], study_uid=row["study_uid"],
                     study_date=row["study_date"], modalities=row["modalities"],
                     body_part=row["body_part"]),
         atrest.tag(key, "study_uid", row["study_uid"]), row["id"], uid))


def _convert_series(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "imaging", active_only=False)
    con.execute(
        "UPDATE imaging_series SET facts_enc=?, uid_tag=?, derived=?, series_uid=id,"
        " modality='', body_part=NULL WHERE id=? AND user_id=?",
        (_seal_series(ukey, uid, row["id"], series_uid=row["series_uid"],
                      modality=row["modality"], body_part=row["body_part"]),
         atrest.tag(key, "series_uid", row["series_uid"]),
         1 if is_derived(row["series_uid"]) else 0, row["id"], uid))


def _convert_instance(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "imaging", active_only=False)
    con.execute(
        "UPDATE imaging_instances SET facts_enc=?, uid_tag=?, sop_uid=id WHERE id=? AND user_id=?",
        (_seal_instance(ukey, uid, row["id"], sop_uid=row["sop_uid"]),
         atrest.tag(key, "sop_uid", row["sop_uid"]), row["id"], uid))


AT_REST_STEPS = (
    atrest.Step("imaging_studies", "facts_enc IS NULL", _convert_study),
    atrest.Step("imaging_series", "facts_enc IS NULL", _convert_series),
    atrest.Step("imaging_instances", "facts_enc IS NULL", _convert_instance),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal what studies, series and pictures stored
    before version 9 still hold in plain columns. Returns how many rows were
    converted (0 on every later start)."""
    return atrest.backfill("imaging", AT_REST_STEPS)


def startup() -> int:
    """The lane's start-up hook: seal what old rows still hold in plain
    columns (migrate_at_rest; its count is returned), then remove the stored
    files nothing points at (sweep_at_startup)."""
    converted = migrate_at_rest()
    sweep_at_startup()
    return converted
