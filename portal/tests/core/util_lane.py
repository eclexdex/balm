"""A richer dummy lane shared by web/home/export tests."""
from __future__ import annotations

import time

from balm.core.blobs import BlobNotFound
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import NotFoundE, ok, raw


def upload_doc(rc):
    files = rc.files()
    if not files:
        return {"error": "no files"} if False else ok({"error": "no files"}, 400)
    out = []
    for f in files:
        ref = rc.blobs.put(rc.user.id, "doc", f.data, mime=f.mime or "application/octet-stream",
                           name_hint=f.filename)
        rc.audit("doc.upload", target_type="blob", target_id=ref.id,
                 meta={"size": ref.size})
        rc.timeline.emit(rc.user.id, card="dummy", kind="doc.uploaded",
                         occurred_at="2026-11-07", title=f"Uploaded {f.filename}",
                         ref_type="blob", ref_id=ref.id)
        out.append(ref.as_dict())
    return ok({"blobs": out})


def get_doc(rc):
    blob_id = rc.path.get("blob_id", "")
    try:
        data = rc.blobs.get(rc.user.id, blob_id)
    except BlobNotFound:
        raise NotFoundE("doc")  # other users' objects -> 404, never 403
    return raw(data, "application/octet-stream", download_name="doc.bin")


def slow_summary(rc):
    time.sleep(3.0)
    return {"rows": [{"label": "Never", "value": "seen"}], "source": "slow",
            "as_of": "2026-11-07T00:00:00+00:00"}


def good_summary(rc):
    return {
        "rows": [{"label": "Docs", "value": "7", "hint": "synthetic"},
                 {"label": "Reports", "value": "2"}],
        "badge": {"text": "pass", "tone": "pass"},
        "source": "dummy-db",
        "as_of": "2026-11-07T01:02:03+00:00",
        "stale": False,
    }


def crash_summary(rc):
    raise RuntimeError("card backend exploded")


def echo_role(rc):
    return ok({"role": rc.user.role})


def export(rc):
    return {"docs.json": b'{"docs": "synthetic"}'}


def make_test_lane(*, slow_card=False, crash_card=False, with_card=True):
    summary = slow_summary if slow_card else crash_summary if crash_card else good_summary
    return Lane(
        id="dummy",
        title="Dummy",
        card=CardSpec(kind="dummy", title="Dummy card", summary=summary) if with_card else None,
        routes=[
            Route("POST", "docs", upload_doc, upload=True),
            Route("GET", "docs/{blob_id}", get_doc),
            Route("GET", "whoami", echo_role, role="clinician"),
        ],
        export=export,
    )
