"""Imaging lane jobs: ingest (parse+index+thumbnails, with progress) and the
threaded AI read (ERRATA E19)."""
from __future__ import annotations

from balm.core import audit as audit_mod
from balm.core import timeline as timeline_mod

from .engine import store, threaded


# What kind of pictures a study holds, as its audit row may say it: one of
# these fixed words. The modality itself is text read from the uploaded files.
AUDIT_MODALITIES = ("CR", "CT", "DX", "MG", "MR", "NM", "PT", "RF", "US", "XA")


def audit_modality(modalities) -> str:
    """One fixed word: the modality when the study has a single common one,
    "mixed" for several, "other" for one not listed, "none" for none."""
    found = sorted({str(m) for m in modalities if m})
    if not found:
        return "none"
    if len(found) > 1:
        return "mixed"
    return found[0] if found[0] in AUDIT_MODALITIES else "other"


def _emit_timeline(user_id: str, kind: str, title: str, ref_type: str, ref_id: str,
                   occurred_at: str) -> None:
    try:
        timeline_mod.emit(
            user_id, card="imaging", kind=kind, occurred_at=occurred_at or "",
            title=title, ref_type=ref_type, ref_id=ref_id,
        )
    except Exception:  # noqa: BLE001 — never fail a finished job on timeline
        pass


def ingest_job(ctx) -> dict:
    """Parse + index every uploaded blob; per-file errors are reported, not fatal.

    However the job ends, no uploaded file stays that no picture points at:
    a refused file is removed as it is refused, and when the job stops with
    an error the files it did not get to are removed too (the pictures
    indexed before that stay, and show as a study)."""
    blob_ids: list[str] = ctx.payload.get("blob_ids", [])
    try:
        return _ingest(ctx, blob_ids)
    finally:
        try:
            store.note_removed(ctx.user_id, store.discard_unindexed(
                ctx.blobs, ctx.user_id, blob_ids), by=ctx.user_id)
        except Exception:  # noqa: BLE001 — never fail the job on tidying up:
            pass           # the start-up sweep takes what is left


def _ingest(ctx, blob_ids: list[str]) -> dict:
    names: dict[str, str] = ctx.payload.get("names", {})
    total = max(1, len(blob_ids))
    results: list[dict] = []
    ok_studies: dict[str, dict] = {}

    for i, blob_id in enumerate(blob_ids):
        name = names.get(blob_id, "unnamed")
        ctx.progress(int(5 + 90 * i / total), "parse")
        try:
            data = ctx.blobs.get(ctx.user_id, blob_id)
        except Exception as e:  # noqa: BLE001 — blob vanished: per-file error
            results.append({"status": "error", "name": name,
                            "code": "blob_unreadable", "message": str(e)[:200]})
            continue
        res = store.index_file(ctx.user_id, ctx.ukey, ctx.blobs, data, name,
                               dicom_blob_id=blob_id)
        results.append(res)
        if res["status"] != "ok":
            # A file that was refused (a holiday photo, a PDF, a compressed or
            # damaged image) is not kept: nothing points at it, so the person
            # could never see or delete it.
            store.discard_upload(ctx.blobs, ctx.user_id, blob_id)
        if res["status"] == "ok":
            agg = ok_studies.setdefault(res["study_id"], {
                "study_id": res["study_id"], "series": set(), "instances": 0,
                "frames": 0, "modalities": set(), "study_date": ""})
            agg["series"].add(res["series_id"])
            agg["instances"] += 1
            agg["frames"] += int(res.get("frame_count") or 1)
            agg["modalities"].add(res["modality"])
            if res.get("study_date"):
                agg["study_date"] = res["study_date"]

    ctx.progress(96, "index")
    for study_id, agg in ok_studies.items():
        mods = "/".join(sorted(agg["modalities"])) or "images"
        title = (f"{mods} study uploaded — {agg['series'] and len(agg['series']) or 0} "
                 f"series, {agg['frames']} {'frame' if agg['frames'] == 1 else 'frames'}")
        try:
            _emit_timeline(ctx.user_id, "study", title, "study", study_id,
                           agg["study_date"] or "")
            audit_mod.record(
                ctx.user_id, "imaging.ingest",
                subject_user_id=ctx.user_id, target_type="study", target_id=study_id,
                meta={"series": len(agg["series"]), "instances": agg["instances"],
                      "frames": agg["frames"], "modality": audit_modality(agg["modalities"])},
            )
        except Exception:  # noqa: BLE001 — timeline/audit must not fail the ingest
            pass

    ctx.progress(100, "done")
    out_studies = [
        {"study_id": a["study_id"], "series": len(a["series"]),
         "instances": a["instances"], "frames": a["frames"],
         "modalities": sorted(a["modalities"]), "study_date": a["study_date"]}
        for a in ok_studies.values()]
    return {
        "files": results,
        "studies": out_studies,
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "errors": [r for r in results if r["status"] == "error"],
    }


def ai_read_job(ctx) -> dict:
    """The threaded image read (ERRATA E19): engine/threaded.py reads the study
    several times, each read ONE conversation, builds the verdict the reads
    agree on from the pictures alone and freezes it, and only then (with the
    cross-card consent) holds the person's record against it. This job stores
    the draft and says what the read cost.

    A turn that fails is recorded in the draft in plain words and the read
    carries on; the job fails, and saves nothing, only when the AI answered for
    no picture turn at all."""
    study_id = ctx.payload.get("study_id", "")
    detail = store.study_detail(ctx.user_id, ctx.ukey, study_id)
    ctx.progress(2, "plan")
    result = threaded.run(ctx, detail)
    draft = result.draft
    findings = len(draft["findings"])
    ctx.progress(95, "save")
    if result.derived:
        # The subtraction BALM made goes into the viewer as a derived series,
        # replacing the one an earlier read derived. Failing to store it never
        # fails the read: the draft then simply names no series.
        try:
            from .engine import measure  # noqa: PLC0415
            draft["measured"]["subtraction"]["series"] = store.save_derived(
                ctx.user_id, ctx.ukey, ctx.blobs, study_id, result.derived["name"], result.derived["pictures"],
                result.derived["window"], modality=(detail.get("modalities") or ["MR"])[0],
                intercept=-float(measure.STORED_OFFSET))
        except Exception as e:  # noqa: BLE001
            import sys  # noqa: PLC0415
            print(f"balm.imaging read: derived series not stored ({type(e).__name__})", file=sys.stderr)
    saved = store.save_draft(ctx.user_id, ctx.ukey, study_id, draft,
                             ", ".join(sorted(result.models))[:64])
    _emit_timeline(ctx.user_id, "ai_draft",
                   f"AI draft ready for review ({findings} findings)",
                   "draft", saved["id"], detail["study_date"] or "")
    cov, cost = draft["coverage"], draft["cost"]
    record = bool(draft["history"]["attached"])
    audit_mod.record(ctx.user_id, "imaging.ai_read", subject_user_id=ctx.user_id,
                     target_type="study", target_id=study_id,
                     meta={"findings": findings, "series": cov["series_read"],
                           "series_total": cov["series_total"], "pictures": cov["pictures_read"],
                           "history": record, "reads": cost["reads"],
                           "reads_ok": int(draft["pictures_only"].get("reads_ok") or 0),
                           "calls": cost["calls"], "calls_failed": cost["calls_failed"],
                           "seconds": int(round(cost["seconds"])), "tokens_in": cost["tokens_in"],
                           "tokens_out": cost["tokens_out"]})
    ctx.progress(100, "done")
    return {"draft_id": saved["id"], "findings": findings, "study_id": study_id,
            "series_read": cov["series_read"], "series_total": cov["series_total"],
            "pictures_read": cov["pictures_read"], "pictures_total": cov["pictures_total"],
            "history": record, "verdict": draft["pictures_only"].get("status") == "ok",
            "reads": cost["reads"], "reads_ok": int(draft["pictures_only"].get("reads_ok") or 0),
            "calls": cost["calls"], "seconds": cost["seconds"],
            "tokens_in": cost["tokens_in"], "tokens_out": cost["tokens_out"],
            "measured": (draft.get("measured") or {}).get("status") or "not_run"}


JOBS = {
    "imaging.ingest": ingest_job,
    "imaging.read": ai_read_job,
}
