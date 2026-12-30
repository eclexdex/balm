"""balm.core.account_export — the account export archive (ERRATA E1).

One zip with everything BALM holds for a person. It used to be built whole in
memory, base64'd into one database value and loaded whole again to be served;
an account of a few hundred megabytes took gigabytes of memory, twice.

Now the archive is never held whole, anywhere:

  building   the zip is written file by file straight into a sealed file on
             disk (balm.core.sealed_stream: the owner's key, a megabyte at a
             time). One stored file is opened, written and let go before the
             next is read, so the memory needed is that of the largest single
             stored file, not of the account.
  at rest    <data_dir>/exports/<user id>/<job id>.bin, sealed under the
             owner's key and bound to that owner and that job. It is not a
             row in `blobs`, so no card lists it and no later export or pack
             picks it up. The job's result holds only a few counts.
  download   the pieces are opened and sent one after another.
  its end    the file is unlinked at its one download, an hour after it was
             built when nobody fetched it, when the account is deleted, and
             by the sweep whenever no finished job stands behind it.

The lane export hook (ERRATA E1) is unchanged for the lanes: a dict of file
name to bytes. A value may also be a function that returns the bytes when
called; the archive calls it when that file's turn has come and lets the
bytes go before the next file.

A stored file or a card that cannot be read does not fail the export. The
archive is built without it and says so in NOT-INCLUDED.txt (card and item,
nothing of the content) and in manifest.json (`not_included`).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path

from . import audit, consent, crypto, db, jobs, onboard_flow, onboard_tune, sealed_stream, timeline
from .web import RequestContext, User

EXPORT_DIR = "exports"
NOTE_NAME = "NOT-INCLUDED.txt"
# How much of one file is handed to the zip (and on to the sealed file) at a time.
SLICE = 1024 * 1024
_AUDIT_PAGE = 1000
# What may become a folder or file name here: the ids BALM mints ("u_", "j_" and
# hex), and nothing that could leave the folder (no dot, no slash).
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# One archive is built at a time: while a stored file is being opened its
# ciphertext and its plaintext are in memory together, and two exports must
# not do that at the same moment on a server with a fixed memory limit.
# An export that finds another one being built does not wait for it in its
# job worker (there are two, for every job of every person): it goes back to
# the queue (jobs.Later), and no worker takes an export while can_build() is
# false (ERRATA E41).
_BUILDING = threading.Lock()


def can_build() -> bool:
    """No archive is being built: an export can start now."""
    return not _BUILDING.locked()


LANE_FAILED = (
    "This card's part of the export could not be built, so its files are not in this archive.\n"
    f"Nothing was changed or deleted. See {NOTE_NAME} at the top of the archive.\n"
).encode("utf-8")

# Plain words for the kinds of stored file, and the card each belongs to.
_KINDS = {
    "dicom": ("imaging", "scan file"),
    "dicom_frame": ("imaging", "picture made from a scan"),
    "records_doc": ("records", "document"),
    "records_text": ("records", "text read from a document"),
    "labs_report": ("labs", "lab report file"),
    "visit": ("visit", "visit attachment"),
    "proof_pack": ("proof", "evidence pack"),
    "genomics": ("genomics", "genetic data file"),
    "genomics_pgx": ("genomics", "drug-gene report"),
    "genomics_rna": ("genomics", "gene activity data"),
    "genomics_rna_cmp": ("genomics", "gene activity comparison"),
    "onboard_audio": ("", "voice clip from getting started"),
}


# ------------------------------------------------- what the export covers
# Every table that holds a person's rows is in one of these two lists; a test
# (tests/core/test_account_export_cover.py) fails when a new table is in
# neither. EXPORTED says where in the archive its rows are.
EXPORTED: dict[str, str] = {
    "users": "account/profile.json",
    "blobs": "blobs/<kind>/<id>_<name> (every stored file)",
    "timeline_events": "timeline.json",
    "consents": "consents.json",
    "consent_events": "account/consent_history.json",
    "audit_log": "audit.json",
    "home_layout": "onboarding/setup.json",
    "onboard_flow_progress": "onboarding/answers.json",
    "onboard_tune_state": "onboarding/setup.json",
    "litteam_runs": "litteam/reviews.json",
    "advocacy_items": "advocacy/tracked-records.json",
    "advocacy_letters": "advocacy/letters/<request>-<n>-<kind>.txt",
    "advocacy_log": "advocacy/history.txt",
    "advocacy_profile": "advocacy/sender-details.json",
    "advocacy_requests": "advocacy/requests.json",
    "ask_turns": "ask/history.txt",
    "ask_desk": "ask/workspace.txt (personal workspaces, if saved)",
    "helper_threads": "helper/chats.txt",
    "helper_support": "helper/chats.txt (the person's support requests and the answers)",
    "careteam_allows": "careteam/allows.json",
    "careteam_packs": "careteam/packs.json",
    "careteam_people": "careteam/people.json",
    "case_cases": "case/cases.json",
    "case_links": "case/cases.json",
    "case_notes": "case/cases.json",
    "case_steps": "case/cases.json",
    "case_sheets": "case/sheet-<case>-v<n>.txt",
    "genomics_variants": "genomics/variants.csv",
    "genomics_rna_sets": "genomics/rna-datasets.csv",
    "genomics_pgx_reports": "genomics/pgx-report.json (the latest); every report under blobs/genomics_pgx/",
    "genomics_files": "blobs/genomics/ (the file as it was stored)",
    "genomics_comparisons": "blobs/genomics_rna_cmp/ (the comparison as it was stored)",
    "imaging_studies": "imaging/imaging/<study>/study.json",
    "imaging_series": "imaging/imaging/index.json",
    "imaging_instances": "imaging/imaging/index.json; the scan files under blobs/dicom/",
    "imaging_frames": "blobs/dicom_frame/ (pictures made from the scan files)",
    "imaging_notes": "imaging/imaging/<study>/notes.json",
    "imaging_drafts": "imaging/imaging/<study>/ai-draft-<id>.json",
    "imaging_concordance": "imaging/imaging/<study>/concordance-<id>.json",
    "insights_flags": "insights/flags.json",
    "insights_runs": "insights/flags.json (the latest run)",
    "insights_explains": "insights/explains.json",
    "interview_conversation_receipts": "interview/interview-conversations.json (approved outcomes)",
    "interview_conversation_next": "interview/interview-conversations.json (active follow-up)",
    "interview_sessions": "interview/<session>.json",
    "interview_turns": "interview/<session>.json",
    "interview_reviews": "interview/<session>.json",
    "labs_reports": "labs/labs.json",
    "labs_facts": "labs/labs.json",
    "labs_prefs": "labs/labs.json",
    "library_items": "library/items.json",
    "library_notes": "library/notes.txt",
    "meds_list": "meds/medications.json",
    "meds_adherence": "meds/adherence.csv",
    "meds_checks": "meds/interaction-check.txt (the last check)",
    "records_atlas": "records/atlas.json (personal workspace when created)",
    "records_documents": "records/documents.json",
    "records_items": "records/items.json",
    "swarm_runs": "swarm/swarm.json (released); swarm/reviews-not-released.txt (every other review)",
    "trials_saved": "trials/saved.json",
    "trials_case_links": "trials/cases.csv",
    "visit_visits": "visit/visits.json",
    "visit_followups": "visit/visits.json",
    "visit_attachments": "visit/attachments.json",
    "watch_items": "watch/watch-items.json",
    "watch_events": "watch/watch-items.json",
}

_SIGN_IN = "sign-in state or a sign-in secret: a key to the account, not a record in it"
_LOOKUP_KEY = "a per-person key BALM uses to find sealed rows; it holds no record"
NOT_EXPORTED: dict[str, str] = {
    "records_atlas_vectors": "rebuildable search index derived only from exported workspace and record text; no original content",
    "sessions": _SIGN_IN,
    "recovery_codes": _SIGN_IN,
    "login_challenges": _SIGN_IN,
    "enrollments": _SIGN_IN,
    "user_keys": "the key that seals the person's records; the archive holds the records opened",
    "user_shredded": "the mark that an account was deleted; a deleted account has no export",
    "advocacy_secrets": _LOOKUP_KEY,
    "genomics_secrets": _LOOKUP_KEY,
    "imaging_secrets": _LOOKUP_KEY,
    "insights_secrets": _LOOKUP_KEY,
    "labs_secrets": _LOOKUP_KEY,
    "library_secrets": _LOOKUP_KEY,
    "meds_secrets": _LOOKUP_KEY,
    "jobs": "the work queue; what a job produced is in its card's own files",
    "export_downloads": "that an export was downloaded; the same fact is in audit.json",
    "proof_pack_downloads": "that a pack was downloaded; the same fact is in audit.json, the pack under blobs/proof_pack/",
    "interview_looks": "an index of access-history rows; the rows themselves are in audit.json",
    "interview_allows": "who an interview is shared with, until when: access control that names another account;"
                        " each allow and its end is in audit.json",
    "interview_share_codes": "a clinician's code for being shared with: works like a credential",
    "interview_share_notice": "a one-time notice flag",
    "interview_conversation_link": "opaque private calendar authorization; no credentials are exported",
    "meds_lookups": "copies of public reference pages kept so they are not fetched twice;"
                    " the check that used them is exported",
    "onboard_tune_reminders": "which reminders getting started made; the reminders are under watch/",
    "onboard_tune_snapshots": "earlier copies of the set-up, kept for Undo; the set-up in force is exported",
}


# ----------------------------------------------------------- the zip itself
class _Forward:
    """An output for zipfile that only takes bytes in order. With no seek and
    no tell, zipfile writes each file's size after its data and never goes
    back, which is what lets the archive leave memory as it is made."""

    def __init__(self, sink):
        self._sink = sink

    def write(self, data) -> int:
        self._sink.write(data)
        return len(data)

    def flush(self) -> None:
        pass


class ArchiveWriter:
    """The archive, one file at a time, onto `sink` (anything with write).
    `checkpoint` is called between pieces and may raise to stop the work."""

    def __init__(self, sink, *, checkpoint=None):
        self._zf = zipfile.ZipFile(_Forward(sink), "w", zipfile.ZIP_DEFLATED)
        self._checkpoint = checkpoint or (lambda: None)
        self._stamp = time.localtime(time.time())[:6]
        self.manifest: dict[str, str] = {}
        self.left_out: list[dict] = []

    def leave_out(self, card: str, item: str) -> None:
        """Note an item that could not be included: which card, which item,
        nothing of its content."""
        self.left_out.append({"card": card or "Stored files", "item": item})

    def add(self, path: str, value, *, card: str = "", item: str = "") -> bool:
        """One file of the archive. `value` is its bytes, or a function that
        returns them when called; the bytes are not kept after this returns.
        False (and a note) when the bytes could not be had."""
        self._checkpoint()
        try:
            if path in self.manifest:
                raise ValueError("two files with one name")
            data = value() if callable(value) else value
            if isinstance(data, str):
                data = data.encode("utf-8")
            view = memoryview(data).cast("B")
        except crypto.KeyShredded:
            raise  # the account itself is gone or disabled: nothing to export
        except Exception:  # noqa: BLE001 — one unreadable item never fails the export
            self.leave_out(card, item or path)
            return False
        info = zipfile.ZipInfo(path, date_time=self._stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        info.file_size = len(view)
        digest = hashlib.sha256()
        with self._zf.open(info, "w") as dest:
            for at in range(0, len(view), SLICE):
                self._checkpoint()
                piece = view[at:at + SLICE]
                digest.update(piece)
                dest.write(piece)
        self.manifest[path] = digest.hexdigest()
        return True

    def abandon(self) -> None:
        """Give the archive up half-made (the caller removes what was
        written): the zip must not write its closing index when it is
        collected later."""
        self._zf.fp = None

    def finish(self, user_id: str) -> dict:
        if self.left_out:
            self.add(NOTE_NAME, _note_text(self.left_out))
        files = dict(self.manifest)
        self._zf.writestr("manifest.json", json.dumps(
            {"generated": db.now_iso(), "user_id": user_id, "files": files,
             "not_included": self.left_out}, indent=2).encode())
        self._zf.close()
        return {"files": len(files) + 1, "not_included": len(self.left_out)}


def _note_text(left_out: list[dict]) -> bytes:
    lines = [
        "BALM could not put everything into this export.",
        "",
        "These items are stored for you in BALM, but they could not be read when this",
        "export was made, so they are not in this archive:",
        "",
    ]
    lines += [f"- {entry['card']}: {entry['item']}" for entry in left_out]
    lines += [
        "",
        "Nothing was changed or deleted. Everything else BALM holds for you is here.",
        "You can ask for a new export at any time. If the same items are missing",
        "again, tell the person who looks after your BALM server.",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


# ------------------------------------------------------------ core's files
def _whole_history(user_id: str) -> list[dict]:
    """Every access-history row about this person, newest first."""
    rows: list[dict] = []
    before = None
    while True:
        page = audit.for_subject(user_id, limit=_AUDIT_PAGE, before_seq=before)
        rows.extend(page)
        if len(page) < _AUDIT_PAGE:
            return rows
        before = page[-1]["seq"]


def _has_table(con, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (name,)).fetchone() is not None


def _add_stored_files(w: ArchiveWriter, store, user_id: str, lane_titles: dict, progress) -> None:
    try:
        refs = store.list(user_id)
    except crypto.KeyShredded:
        raise
    except Exception:  # noqa: BLE001
        w.leave_out("Stored files", "the list of your stored files (none of them is in this archive)")
        return
    total = sum(ref.size for ref in refs) or 1
    done = 0
    for ref in refs:
        name = ref.name or ref.id
        safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
        lane_id, words = _KINDS.get(ref.kind, ("", "stored file"))
        w.add(f"blobs/{ref.kind}/{ref.id}_{safe}",
              lambda ref=ref: store.get(user_id, ref.id),
              card=lane_titles.get(lane_id, "Getting started" if ref.kind == "onboard_audio" else ""),
              item=f"{words} “{ref.name}”" if ref.name else f"one {words}")
        done += ref.size
        if progress is not None:
            progress(done, total)


def _add_literature_team(w: ArchiveWriter, user_id: str) -> None:
    """Literature team reviews: a core-mounted feature with no lane, so no
    lane hook carries it (its rows were in no export before 2026-11-22)."""
    from balm.lanes.litteam import store as litteam  # as auth._cleanup_hooks does

    con = db.get_db()
    if not _has_table(con, "litteam_runs"):
        return
    ids = [r["id"] for r in con.execute(
        "SELECT id FROM litteam_runs WHERE user_id=? ORDER BY created, rowid", (user_id,))]

    def build() -> bytes:
        reviews = []
        for rid in ids:
            try:
                reviews.append(litteam.get(user_id, rid))
            except crypto.KeyShredded:
                raise
            except Exception:  # noqa: BLE001 — one unreadable review, not the whole file
                reviews.append({"id": rid, "could_not_be_read": True})
                w.leave_out("Literature team", "one review")
        return json.dumps({"kind": "literature team reviews", "count": len(reviews), "reviews": reviews},
                          indent=2, sort_keys=True, default=str).encode("utf-8")

    w.add("litteam/reviews.json", build, card="Literature team", item="your reviews")


def _add_getting_started(w: ArchiveWriter, app, user_id: str, ukey) -> None:
    """Onboarding: what the person typed (kept until getting started ends)
    and how BALM was set up from it, the Home layout included."""
    con = db.get_db()
    if _has_table(con, onboard_flow.PROGRESS_TABLE):
        row = con.execute(
            f"SELECT step, data_enc, updated FROM {onboard_flow.PROGRESS_TABLE} WHERE user_id=?",
            (user_id,)).fetchone()
        if row is not None:
            def answers() -> bytes:
                saved = (ukey.open_json(row["data_enc"], onboard_flow._aad(user_id))  # noqa: SLF001
                         if row["data_enc"] is not None else {})
                return json.dumps({"kind": "getting started: what you typed", "step": row["step"],
                                   "updated": row["updated"], "saved": saved},
                                  indent=2, sort_keys=True, default=str).encode("utf-8")

            w.add("onboarding/answers.json", answers, card="Getting started", item="what you typed")

    def setup() -> bytes:
        state = onboard_tune.tuning_state(user_id, app=app)
        applied = con.execute("SELECT applied_at, updated FROM onboard_tune_state WHERE user_id=?",
                              (user_id,)).fetchone()
        return json.dumps({"kind": "getting started: how BALM was set up for you",
                           "home_cards": state["layout"], "comfort": state["comfort"],
                           "focus_cards": state["focus_cards"], "reminders": state["reminders"],
                           "undo_steps": state["snapshots"],
                           "applied_at": applied["applied_at"] if applied else None,
                           "updated": applied["updated"] if applied else None},
                          indent=2, sort_keys=True, default=str).encode("utf-8")

    w.add("onboarding/setup.json", setup, card="Getting started", item="how BALM was set up for you")


def write_archive(app, user, sink, *, checkpoint=None, progress=None) -> dict:
    """Write the whole archive of `user` (a users row) onto `sink`, file by
    file. Returns {"files", "not_included"}. Same layout as always (ERRATA
    E1): blobs/, timeline.json, consents.json, audit.json, <lane id>/...,
    manifest.json; added: litteam/, onboarding/, NOT-INCLUDED.txt when
    something could not be read."""
    user_id = user["id"]
    lanes = list(getattr(app.state, "lanes", []) or [])
    titles = {lane.id: getattr(lane, "title", lane.id) for lane in lanes}
    w = ArchiveWriter(sink, checkpoint=checkpoint)
    try:
        return _write_all(w, app, user, lanes, titles, progress)
    except BaseException:
        w.abandon()
        raise


def _write_all(w: ArchiveWriter, app, user, lanes: list, titles: dict, progress) -> dict:
    user_id = user["id"]
    _add_stored_files(w, app.state.blobs, user_id, titles, progress)
    # all of it: the timeline and the access history are not cut at 1,000
    w.add("timeline.json", lambda: json.dumps(timeline.list(user_id, limit=None), indent=2).encode(),
          card="Timeline", item="your timeline")
    w.add("consents.json", lambda: json.dumps(consent.get_all(user_id), indent=2).encode(),
          card="Account", item="your consents")
    w.add("audit.json", lambda: json.dumps(_whole_history(user_id), indent=2).encode(),
          card="Account", item="your access history")
    for lane in lanes:  # lane exports (ERRATA E1)
        if lane.export is None:
            continue
        title = titles[lane.id]
        try:
            # a copy of the lane's dict, so that taking a file out of it
            # lets that file's bytes go
            files = dict(lane.export(RequestContext(
                None, settings=app.state.settings, app=app,
                user=User(user["id"], user["email"], user["display_name"], user["role"]))) or {})
        except crypto.KeyShredded:
            raise
        except Exception:  # noqa: BLE001 — a lane failure must not kill the export
            w.add(f"{lane.id}/ERROR.txt", LANE_FAILED)
            w.leave_out(title, "everything this card holds")
            continue
        for name in list(files):
            w.add(f"{lane.id}/{name}", files.pop(name), card=title, item=str(name))
    _add_literature_team(w, user_id)
    _add_getting_started(w, app, user_id, crypto.keyring.for_user(user_id))
    return w.finish(user_id)


# ------------------------------------------------- the sealed file on disk
def _checked(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("not an id")
    return value


def archive_path(data_dir, user_id: str, job_id: str) -> Path:
    return Path(data_dir) / EXPORT_DIR / _checked(user_id) / (_checked(job_id) + ".bin")


def _label(user_id: str, job_id: str) -> str:
    return f"export:{user_id}:{job_id}"


def build_file(app, user, job_id: str, *, checkpoint=None, progress=None) -> dict:
    """Build `user`'s archive into its sealed file. Returns the few numbers
    the job keeps as its result. On any failure nothing is left on disk.
    Raises jobs.Later, having done nothing, while another archive is built."""
    checkpoint = checkpoint or (lambda: None)
    user_id = user["id"]
    path = archive_path(app.state.settings.data_dir, user_id, job_id)
    part = path.with_name(path.name + ".part")
    ukey = crypto.keyring.for_user(user_id)
    if not _BUILDING.acquire(blocking=False):
        raise jobs.Later()  # another export is being built: back to the queue
    try:
        path.parent.parent.mkdir(mode=0o700, exist_ok=True)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            sealed = sealed_stream.SealedWriter(out, ukey, _label(user_id, job_id))
            summary = write_archive(app, user, sealed, checkpoint=checkpoint, progress=progress)
            sealed.close()
        os.replace(part, path)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        _BUILDING.release()
    return {"v": 1, "bytes": sealed.plain_bytes, **summary}


def open_file(data_dir, user_id: str, job_id: str):
    """The sealed file, opened for reading (FileNotFoundError when it is no
    longer kept). An open file outlives its unlinking, which is how the one
    download takes the archive off the disk before the first byte is sent."""
    return open(archive_path(data_dir, user_id, job_id), "rb")


def read_file(fileobj, ukey, user_id: str, job_id: str):
    """The archive's bytes, a piece at a time, each authenticated before it is
    handed on; closes `fileobj` at the end, however it ends."""
    try:
        yield from sealed_stream.read_pieces(fileobj, ukey, _label(user_id, job_id))
    finally:
        fileobj.close()


def remove_file(data_dir, user_id: str, job_id: str) -> None:
    try:
        archive_path(data_dir, user_id, job_id).unlink(missing_ok=True)
    except OSError:
        pass  # the sweep comes back for it


def remove_for_user(data_dir, user_id: str) -> None:
    """An account that is deleted takes its archives with it. Never raises:
    deleting an account must not depend on this. (An id that could not be a
    folder name never had a folder: archive_path refuses to make one.)"""
    if isinstance(user_id, str) and _ID.fullmatch(user_id):
        shutil.rmtree(Path(data_dir) / EXPORT_DIR / user_id, ignore_errors=True)


def sweep(data_dir) -> int:
    """Remove every archive file no job can still hand out: built by a job
    that failed, was interrupted or is unknown, already downloaded, past its
    keep time (the job's result is cleared first), or of a deleted account.
    Kept: the file of a running job and of a finished one whose result is
    still held. Returns how many files went. A folder that goes away while it
    is looked at (its account was just deleted) is not an error."""
    root = Path(data_dir) / EXPORT_DIR
    con = db.get_db()
    removed = 0
    try:
        folders = [f for f in root.iterdir() if f.is_dir() and not f.is_symlink()]
    except OSError:
        return 0  # no archive was ever built here
    for folder in folders:
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            job_id = entry.name.split(".", 1)[0]
            row = con.execute(
                "SELECT user_id, status, result_enc IS NOT NULL AS held FROM jobs"
                " WHERE id=? AND kind='account.export'", (job_id,)).fetchone()
            keep = row is not None and row["user_id"] == folder.name and (
                row["status"] == "running"
                or (row["status"] == "done" and row["held"] and entry.name == job_id + ".bin"))
            if keep:
                continue
            try:
                entry.unlink()
                removed += 1
            except OSError:
                pass
    return removed


# ------------------------------------------------- what the person is told
def last_export(data_dir, user_id: str) -> dict:
    """What became of the newest export this person asked for, and when a
    copy of their data last left BALM: for the Account card and its Profile
    tab (ERRATA E41). The access history alone cannot say it: it records that
    an export was started, never that it failed or was cleared unread.

      state          never | running (waiting or being built) | ready (built,
                     still kept, not downloaded) | downloaded | failed |
                     cleared (built, never downloaded, no longer kept)
      ts             when that export was downloaded, else when it was asked for
      job_id         the newest export's job
      downloaded_ts  the newest download of any export, or None
    """
    con = db.get_db()
    last = con.execute("SELECT MAX(downloaded_at) AS at FROM export_downloads WHERE user_id=?",
                       (user_id,)).fetchone()["at"]
    job = con.execute(
        "SELECT j.id, j.status, j.result_enc IS NOT NULL AS held, j.created, d.downloaded_at"
        " FROM jobs j LEFT JOIN export_downloads d ON d.job_id=j.id"
        " WHERE j.user_id=? AND j.kind='account.export'"
        " ORDER BY j.created DESC, j.rowid DESC LIMIT 1", (user_id,)).fetchone()
    if job is None:
        return {"state": "never", "ts": None, "job_id": None, "downloaded_ts": last}
    ts = job["created"]
    if job["downloaded_at"] is not None:
        state, ts = "downloaded", job["downloaded_at"]
    elif job["status"] in ("queued", "running"):
        state = "running"
    elif job["status"] == "done":
        # its one download is still possible only while the job holds its
        # result and the file is on disk (archives are never in backups)
        state = "ready" if job["held"] and _on_disk(data_dir, user_id, job["id"]) else "cleared"
    else:
        state = "failed"
    return {"state": state, "ts": ts, "job_id": job["id"], "downloaded_ts": last}


def _on_disk(data_dir, user_id: str, job_id: str) -> bool:
    try:
        return archive_path(data_dir, user_id, job_id).is_file()
    except (OSError, ValueError):
        return False