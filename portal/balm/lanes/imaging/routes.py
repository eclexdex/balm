"""Imaging lane HTTP routes (CONTRACT §8). Every handler is sync; audit on
every view/frame/AI call; ownership checks return not_found, never 403."""
from __future__ import annotations

import re
from dataclasses import asdict

from balm.core import db as db_mod
from balm.core.lanes import Route
from balm.core.web import ApiError, BadRequest, NotFoundE, raw, today_for

from .engine import dicom
from .engine import store
from .engine import zipsafe
from .engine.airead import (
    CONCORDANCE_SYSTEM,
    build_concordance_user_prompt,
    concordance_view,
    parse_concordance,
    report_check_findings,
)

# Files one upload may add (zip entries and loose files together). The same
# number as one zip may hold: a CT or MRI is routinely 500 to 3,000 pictures.
MAX_FILES_PER_UPLOAD = zipsafe.MAX_ENTRIES


def _too_large(limit_bytes: int) -> ApiError:
    """413 for an upload that unpacks past the aggregate limit, saying what to do."""
    return ApiError(
        "upload_too_large", 413,
        f"this upload unpacks to more than {max(1, limit_bytes // (1024 * 1024))} MB, the "
        "most one upload can hold; upload the study in parts, for example one series "
        "folder at a time")


def _nf(fn, *args, **kw):
    """Run a store call; an owned-row miss (foreign or unknown id) -> 404."""
    try:
        return fn(*args, **kw)
    except store.NotFound as e:
        raise NotFoundE(str(e)) from e


def upload(rc):
    rc.consent.require("store")
    files = rc.files()
    if not files:
        raise BadRequest("no files arrived; choose the files again")
    uploads: list[tuple[str, bytes]] = []
    rejected: list[dict] = []
    limit = min(zipsafe.MAX_TOTAL_BYTES, rc.settings.upload_max_mb * 1024 * 1024)
    remaining = limit
    # One free allowance of the zip ratio rule for the whole upload, however
    # many zips it carries (engine/zipsafe.py, "The ratio rule").
    ratio_free = zipsafe.RATIO_FREE_BYTES
    for f in files:
        name = zipsafe.sanitize_name(f.filename or "upload")
        data = f.data
        if zipsafe.is_zip(data):
            try:
                entries = zipsafe.read_zip(data, max_total=remaining, ratio_free=ratio_free)
            except zipsafe.ZipRejected as e:
                if e.code == "zip_too_large":
                    raise _too_large(limit) from None
                rejected.append({"name": name, "code": e.code, "message": e.message})
                continue
            unpacked = sum(len(blob) for _, blob in entries)
            remaining -= unpacked
            ratio_free = zipsafe.ratio_free_left(ratio_free, unpacked, len(data))
            uploads.extend(entries)
        else:
            if len(data) > remaining:
                raise _too_large(limit)
            remaining -= len(data)
            uploads.append((name, data))
    if len(uploads) > MAX_FILES_PER_UPLOAD:
        raise BadRequest(
            f"{len(uploads)} files is more than the per-upload limit of "
            f"{MAX_FILES_PER_UPLOAD}; upload the study in parts, for example one "
            "series folder at a time")
    if not uploads and not rejected:
        raise BadRequest("nothing to ingest")
    if not uploads:
        return {"job_id": None, "accepted": 0, "rejected": rejected}

    blob_names: dict[str, str] = {}
    blob_ids: list[str] = []
    try:
        for name, data in uploads:
            ref = rc.blobs.put(rc.user.id, "dicom", data, mime="application/dicom",
                               name_hint=name)
            blob_ids.append(ref.id)
            blob_names[ref.id] = name
        job_id = rc.jobs.submit("imaging.ingest", rc.user.id,
                                {"blob_ids": blob_ids, "names": blob_names})
    except BaseException:
        # No job will read these files, so nothing would ever point at them:
        # an upload that could not be stored whole or queued keeps nothing.
        try:
            store.note_removed(rc.user.id, store.discard_unindexed(
                rc.blobs, rc.user.id, blob_ids), by=rc.user.id)
        except Exception:  # noqa: BLE001 — the first error is the one to report;
            pass           # the start-up sweep takes what is left
        raise
    rc.audit("imaging.upload", target_type="job", target_id=job_id,
             meta={"files": len(blob_ids), "zips": sum(
                 1 for f in files if zipsafe.is_zip(f.data))})
    return {"job_id": job_id, "accepted": len(blob_ids), "rejected": rejected}


def job_status(rc):
    job = rc.jobs.get(rc.path["job_id"], rc.user.id)  # foreign/unknown -> 404
    out = asdict(job)
    # The stage a job last reported ("look:2:5:7": picture turn 2 of at most 5,
    # on series 7), so the page can say what the AI read is doing instead of a
    # bare percentage (ERRATA E18, E19).
    row = rc.db.execute("SELECT progress_stage FROM jobs WHERE id=? AND user_id=?",
                        (job.id, rc.user.id)).fetchone()
    out["stage"] = str((row["progress_stage"] if row else "") or "")
    return out


def studies(rc):
    return {"studies": store.list_studies(rc.user.id, rc.ukey)}


def study_detail_route(rc):
    study_id = rc.path["study_id"]
    detail = _nf(store.study_detail, rc.user.id, rc.ukey, study_id)  # -> 404
    rc.audit("imaging.view", target_type="study", target_id=study_id,
             meta={"series": detail["series_count"],
                   "frames": detail["frame_count"]})
    return detail


def delete_study_route(rc):
    study_id = rc.path["study_id"]
    gone = _nf(store.delete_study, rc.user.id, rc.ukey, rc.blobs, study_id)
    rc.audit("imaging.study_delete", target_type="study", target_id=study_id)
    # the study, its notes, report checks and AI drafts leave the timeline with it
    rc.timeline.remove(rc.user.id, card="imaging", ref_type="study", ref_id=study_id)
    for draft_id in gone["draft_ids"]:
        rc.timeline.remove(rc.user.id, card="imaging", ref_type="draft", ref_id=draft_id)
    return {"deleted": study_id}


def frame(rc):
    instance_id = rc.path["instance_id"]
    try:
        frame_i = int(rc.query.get("frame", "0") or 0)
    except ValueError:
        raise BadRequest("frame must be a whole number") from None
    try:
        png, headers = _nf(store.frame_png, rc.user.id, rc.ukey, rc.blobs,
                           instance_id, frame_i)
    except dicom.DicomError as e:
        # A clip's frames are decoded when they are looked at, so a damaged
        # frame shows up here, not at upload: say so for this one picture.
        rc.audit("imaging.frame", target_type="instance", target_id=instance_id,
                 meta={"frame": frame_i, "unreadable": 1})
        raise ApiError("frame_unreadable", 422,
                       "this picture could not be read from its file") from e
    rc.audit("imaging.frame", target_type="instance", target_id=instance_id,
             meta={"frame": frame_i})
    resp = raw(png, "image/png")
    for k, v in headers.items():
        resp.headers[k] = v
    return resp


def thumb(rc):
    instance_id = rc.path["instance_id"]
    data = _nf(store.thumbnail, rc.user.id, rc.ukey, rc.blobs, instance_id)
    rc.audit("imaging.frame", target_type="instance", target_id=instance_id,
             meta={"frame": -1, "thumb": 1})
    return raw(data, "image/png")


def ai_read(rc):
    study_id = rc.path["study_id"]
    rc.consent.require("ai_processing")
    _nf(store.study_detail, rc.user.id, rc.ukey, study_id)  # ownership + existence
    job_id = rc.jobs.submit("imaging.read", rc.user.id, {"study_id": study_id})
    rc.audit("imaging.ai_read", target_type="study", target_id=study_id,
             meta={"job": 1})
    return {"job_id": job_id}


# ERRATA E41: what the report check shows in quotation marks as the report's or
# the AI draft's words must be words of that text. Compared on the words: case,
# spacing, typographic quotes and dashes made alike; "..." joins parts that must
# each be there, in order.
_QUOTE_TRANS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                              "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " "})


def _quote_norm(text) -> str:
    return " ".join(str(text or "").translate(_QUOTE_TRANS).casefold().split())


def _quote_found(quote, text_norm: str) -> bool:
    parts = [_quote_norm(p).strip(" \"'.,;:") for p in re.split(r"\.{3,}|\u2026", str(quote or ""))]
    parts = [p for p in parts if len(p) >= 4]
    if not parts:
        return False
    at = 0
    for part in parts:
        found = text_norm.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


def _check_quotes(result: dict, report: str, findings: list[dict]) -> None:
    """Take out of each entry a quote that is not in the text it names, and
    say so on the entry (`not_found`: the quote fields taken out)."""
    texts = {"report_quote": _quote_norm(report),
             "draft_quote": _quote_norm("\n".join(str(v) for row in concordance_view(findings)
                                                  for v in row.values()))}
    for name in ("agreements", "disagreements", "missed"):
        for entry in result[name]:
            gone = [key for key, text in texts.items() if key in entry and not _quote_found(entry[key], text)]
            for key in gone:
                del entry[key]
            if gone:
                entry["not_found"] = gone


def concordance(rc):
    study_id = rc.path["study_id"]
    rc.consent.require("ai_processing")
    body = rc.json()
    report = str(body.get("report_text") or "").strip()
    if len(report) < 10:
        raise BadRequest("report_text is required (paste the radiologist report)")
    draft_id = body.get("draft_id")
    detail = _nf(store.study_detail, rc.user.id, rc.ukey, study_id)
    if draft_id:
        draft = next((d for d in detail["ai_drafts"] if d["id"] == draft_id), None)
        if draft is None:
            raise NotFoundE("draft not found")
    else:
        # ERRATA E41: the newest draft whose read gave a verdict, by the draft's
        # own status (a read whose verdict could not be read leaves an empty
        # draft). A read that found nothing abnormal is status ok and lists
        # nothing: it is compared with, and the report's findings come back
        # as missed.
        usable = [d for d in detail["ai_drafts"] if (d.get("draft") or {}).get("status") == "ok"]
        if detail["ai_drafts"] and not usable:
            raise BadRequest("none of this study's AI drafts has a verdict to compare with yet; "
                             "run the AI draft again first")
        draft = usable[0] if usable else None
    if draft is None:
        raise BadRequest("no AI draft to compare with yet; run the AI draft first")
    # A threaded draft (ERRATA E19) is checked on what its frozen verdict saw plus
    # its leading explanation; an earlier draft on its findings, as before.
    findings = report_check_findings(draft.get("draft") or {})
    res = rc.ai.chat(
        [
            {"role": "system", "content": CONCORDANCE_SYSTEM},
            {"role": "user", "content": build_concordance_user_prompt(report, findings)},
        ],
        # No explicit max_tokens: the client default is the gate's ceiling (ERRATA
        # E17). 4,000 was spent on thinking and the reply came back cut off.
        role="reason", temperature=0.1, json_mode=True,
        purpose="imaging_concordance", user_id=rc.user.id,
    )
    parsed = parse_concordance(res.text)
    result = {
        "status": parsed["status"],
        "agreements": parsed["agreements"],
        "disagreements": parsed["disagreements"],
        "missed": parsed["missed"],
        "draft_id": draft["id"],
    }
    if result["status"] != "ok":
        # ERRATA E41: a reply that could not be read is not kept as a check
        # and puts nothing on the Timeline; the page says so and offers a retry
        rc.audit("imaging.concordance", target_type="study", target_id=study_id,
                 meta={"agree": 0, "disagree": 0, "missed": 0})
        return {"id": None, **result}
    _check_quotes(result, report, findings)
    # the whole pasted report is sealed with the result; the reply and the
    # study's own lists carry its opening only
    kept = store.report_fields(report)
    saved = store.save_concordance(rc.user.id, rc.ukey, study_id, {**result, **kept}, res.model)
    result["report_excerpt"] = kept["report_excerpt"]
    when = detail["study_date"] or today_for(rc)
    rc.audit("imaging.concordance", target_type="study", target_id=study_id,
             meta={"agree": len(result["agreements"]),
                   "disagree": len(result["disagreements"]),
                   "missed": len(result["missed"])})
    rc.timeline.emit(
        rc.user.id, card="imaging", kind="concordance", occurred_at=when,
        title=("Report concordance checked ("
               f"{len(result['agreements'])} {'agreement' if len(result['agreements']) == 1 else 'agreements'}, "
               f"{len(result['disagreements'])} "
               f"{'disagreement' if len(result['disagreements']) == 1 else 'disagreements'})"),
        ref_type="study", ref_id=study_id,
    )
    return {"id": saved["id"], **result}


def add_note(rc):
    study_id = rc.path["study_id"]
    body = rc.json()
    text = str(body.get("text") or "").strip()
    if not text:
        raise BadRequest("note text is required")
    note = _nf(store.add_note, rc.user.id, rc.ukey, study_id, text[:8000])
    rc.audit("imaging.note", target_type="study", target_id=study_id,
             meta={"chars": len(text)})
    rc.timeline.emit(
        rc.user.id, card="imaging", kind="note",
        occurred_at=store.study_date_of(rc.user.id, study_id)
        or today_for(rc),
        title=_note_title(text),
        ref_type="study", ref_id=study_id,
    )
    return note


def _note_title(text: str) -> str:
    """The timeline title of a study note (its opening words)."""
    return f"Imaging note added: {text[:60]}{'…' if len(text) > 60 else ''}"


def delete_note(rc):
    gone = _nf(store.delete_note, rc.user.id, rc.ukey, rc.path["note_id"])
    rc.audit("imaging.note_delete", target_type="note", target_id=rc.path["note_id"])
    if gone["text"] is not None:
        # the note's own entry (it quotes the note); the study's other entries stay
        rc.timeline.remove(rc.user.id, card="imaging", ref_type="study",
                           ref_id=gone["study_id"], kind="note",
                           title=_note_title(gone["text"]), limit=1)
    return {"deleted": rc.path["note_id"]}


def review_draft(rc):
    draft_id = rc.path["draft_id"]
    _nf(store.mark_draft_reviewed, rc.user.id, draft_id)
    rc.audit("imaging.draft_reviewed", target_type="draft", target_id=draft_id)
    return {"reviewed": draft_id}


def export_study(rc):
    """GET /studies/{study_id}/export — the "Download (name removed)" zip.

    Removed from the data of each DICOM file, at every level (nested sequences
    too): the person's names, ID numbers, date of birth, address and telephone;
    the names of the hospital, of every doctor and operator, and of the stations
    (AE titles included); admission, visit, order and procedure numbers; comment
    fields and the patient history note; overlays; all private tags. Kept on
    purpose, and listed in the zip's README: dates and times, age and sex,
    descriptions and protocol names, UIDs. It is a copy without the name, not
    an anonymous one (engine/dicom.py, above DEID_DROP_TAGS).
    Each file's Patient Identity Removed is "YES" only when nothing suggests
    text in its picture, otherwise "NO" (dicom.deidentified_bytes).
    Names removed from the file's data may still be visible inside
    the pictures themselves, especially ultrasound: the pictures are not
    changed and no redaction of them is attempted, so the person should look
    through the pictures before sharing the zip. The zip says this itself
    (README.txt and manifest.json, store.EXPORT_CAUTION), and the studies list
    marks the studies where it is likely (`pictures_may_show_identifiers`:
    ultrasound and similar kinds, colour pictures, or a file whose header says
    text is burned in) so the page can warn beside the button."""
    study_id = rc.path["study_id"]
    data = _nf(store.export_study_zip, rc.user.id, rc.ukey, rc.blobs, study_id)
    rc.audit("imaging.export", target_type="study", target_id=study_id,
             meta={"deid": 1, "kb": len(data) // 1024})
    return raw(data, "application/zip",
               download_name=f"{study_id}-deidentified.zip")


def summary(rc):
    return store.card_summary(rc)


ROUTES = [
    Route("POST", "/upload", upload, upload=True),
    Route("GET", "/jobs/{job_id}", job_status),
    Route("GET", "/studies", studies),
    Route("GET", "/studies/{study_id}", study_detail_route),
    Route("DELETE", "/studies/{study_id}", delete_study_route),
    Route("GET", "/frame/{instance_id}", frame),
    Route("GET", "/thumb/{instance_id}", thumb),
    Route("POST", "/studies/{study_id}/ai-read", ai_read),
    Route("POST", "/studies/{study_id}/concordance", concordance),
    Route("POST", "/studies/{study_id}/notes", add_note),
    Route("DELETE", "/notes/{note_id}", delete_note),
    Route("POST", "/drafts/{draft_id}/reviewed", review_draft),
    Route("GET", "/studies/{study_id}/export", export_study),
    Route("GET", "/summary", summary),
]
