"""Real lane writer scenarios for full-registry synthetic lifecycle tests."""
import importlib
from pathlib import Path
import runpy
import secrets
from types import SimpleNamespace
from typing import Any

from balm.core import crypto, db

WATCH_ITEM = {"title": "Synthetic lifecycle item", "category": "other", "cadence_n": 1,
              "cadence_unit": "m", "anchor_date": "2026-01-01", "note": "Synthetic only"}
WRITERS = [
    f"{lane}.{op}" for lane, operations in {
        "watch": "create update delete log_done delete_event snooze",
        "meds": "create update delete checkin undo_checkin",
        "library": "save update delete add_note update_note delete_note",
        "case": "create update_meta set_status set_step add_link delete_link add_note set_note_on_sheet delete_note save_sheet release_sheet",
        "visit": "create update delete add_attachments delete_attachment add_followup set_followup_done delete_followup",
        "interview": "create _update_blob set_status ask answer_pending add_review",
        "records": "add_document update_document_meta delete_document create_item update delete",
        "trials": "save update_note delete link delete_link",
        "insights": "save_run set_flag_state autoresolve_gone save_explain",
        "careteam": "create_person update_person delete_person create_allow revoke_allow extend_allow prepare_pack set_pack_status deliver_pack",
        "imaging": "index_file frame_data add_note delete_note save_draft mark_draft_reviewed save_concordance delete_study",
        "swarm": "new_run update_payload set_status",
        "litteam": "create attach_job save delete",
        "labs": "save_report save_facts set_prefs set_report_job_id set_report_status update_fact delete_facts_for_report pipeline_update",
        "genomics": "index_key insert_variants _fail_file h_file_delete",
        "proof": "download delete",
        "advocacy": "save_profile clear_profile add_manual dismiss restore delete_item create_request update_request delete_request mark_sent extend receive_item set_status add_note add_letter update_letter",
        "ask": "add",
    }.items() for op in operations.split()
]


def writer_action(h, ac, name):
    """Actual cached Store/function path, after valid active-owner setup."""
    lane, op = name.split(".")
    engine: Any = None
    store: Any = None
    actions = {}
    uid, con = ac.user["id"], db.get_db()
    key = crypto.keyring.for_user(uid)
    now = db.now_iso()
    if lane in ("imaging", "swarm"):
        engine = importlib.import_module(f"balm.lanes.{lane}.engine.store")
    elif lane == "litteam":
        engine = importlib.import_module("balm.lanes.litteam.store")
    elif lane == "ask":
        engine = importlib.import_module("balm.lanes.ask.store")
        store = engine.Store(uid, con, key)
    elif lane not in ("labs", "genomics", "proof"):
        engine = importlib.import_module(f"balm.lanes.{lane}.engine")
        if lane != "trials":
            store = engine.Store(uid, con, key)
    if lane == "watch":
        iid = store.create(WATCH_ITEM)["id"]
        eid = store.log_done(iid, "2026-01-02", "Synthetic")["event"]["id"]
        actions = {"create": lambda: store.create(WATCH_ITEM), "update": lambda: store.update(iid, {"title": "Synthetic changed"}),
                   "delete": lambda: store.delete(iid), "log_done": lambda: store.log_done(iid, "2026-01-03", "Synthetic"),
                   "delete_event": lambda: store.delete_event(iid, eid), "snooze": lambda: store.snooze(iid, 7, "2026-01-03")}
    elif lane == "meds":
        payload = {"name": "Synthetic medication", "route": "oral", "start_day": "2026-01-01"}
        mid = store.create(payload)["id"]
        store.checkin(mid, "2026-01-02")
        actions = {"create": lambda: store.create(payload), "update": lambda: store.update(mid, {"notes": "Synthetic changed"}),
                   "delete": lambda: store.delete(mid), "checkin": lambda: store.checkin(mid, "2026-01-03"),
                   "undo_checkin": lambda: store.undo_checkin(mid, "2026-01-02")}
    elif lane == "library":
        iid = store.save({"doc_id": "synthetic-" + secrets.token_hex(4), "title": "Synthetic"})["id"]
        nid = store.add_note(iid, "Synthetic note")["id"]
        actions = {"save": lambda: store.save({"doc_id": "synthetic-" + secrets.token_hex(4), "title": "Synthetic"}),
                   "update": lambda: store.update(iid, {"title": "Synthetic changed"}), "delete": lambda: store.delete(iid),
                   "add_note": lambda: store.add_note(iid, "Synthetic note"), "update_note": lambda: store.update_note(nid, "Synthetic changed"),
                   "delete_note": lambda: store.delete_note(nid)}
    elif lane == "case":
        cid = store.create("Synthetic case", "Synthetic condition", uid)["id"]
        lid = store.add_link(cid, 1, "labs", "synthetic-ref", "Synthetic label")["id"]
        nid = store.add_note(cid, "Synthetic note", False)["id"]
        sid = store.save_sheet(cid, {"synthetic": True})["id"]
        actions = {"create": lambda: store.create("Synthetic case", "Synthetic", uid),
                   "update_meta": lambda: store.update_meta(cid, title="Synthetic changed"), "set_status": lambda: store.set_status(cid, "gate"),
                   "set_step": lambda: store.set_step(cid, 1, "done", "Synthetic"), "add_link": lambda: store.add_link(cid, 1, "labs", "synthetic-other", "Synthetic"),
                   "delete_link": lambda: store.delete_link(lid), "add_note": lambda: store.add_note(cid, "Synthetic", False),
                   "set_note_on_sheet": lambda: store.set_note_on_sheet(nid, True), "delete_note": lambda: store.delete_note(nid),
                   "save_sheet": lambda: store.save_sheet(cid, {"synthetic": True}), "release_sheet": lambda: store.release_sheet(sid)}
    elif lane == "visit":
        payload = {"visit_date": "2026-01-01", "reason": "Synthetic visit"}
        vid = store.create(payload)["id"]
        aid = store.add_attachments(vid, ["synthetic-blob"])[0]["id"]
        fid = store.add_followup(vid, "Synthetic follow-up", "2026-01-02")["id"]
        actions = {"create": lambda: store.create(payload), "update": lambda: store.update(vid, {"summary": "Synthetic changed"}),
                   "delete": lambda: store.delete(vid), "add_attachments": lambda: store.add_attachments(vid, ["synthetic-other-blob"]),
                   "delete_attachment": lambda: store.delete_attachment(vid, aid), "add_followup": lambda: store.add_followup(vid, "Synthetic", "2026-01-03"),
                   "set_followup_done": lambda: store.set_followup_done(fid, True), "delete_followup": lambda: store.delete_followup(fid)}
    elif lane == "interview":
        sid = store.create("Synthetic topic")["id"]
        if op == "answer_pending":
            store.ask(sid, "Synthetic question?", "static", None)
        actions = {"create": lambda: store.create("Synthetic topic"), "_update_blob": lambda: store._update_blob(sid, {"finish_reason": "user_done"}),
                   "set_status": lambda: store.set_status(sid, "in_progress"), "ask": lambda: store.ask(sid, "Synthetic question?", "static", None),
                   "answer_pending": lambda: store.answer_pending(sid, "Synthetic answer"), "add_review": lambda: store.add_review(sid, "Synthetic review")}
    elif lane == "records":
        doc = dict(blob_id="synthetic-blob", doc_kind="pdf", mime="application/pdf", size=1, sha256="0" * 64, filename="synthetic.pdf")
        did = store.add_document(**doc)["id"]
        payload = {"kind": "problem", "display": "Synthetic problem", "status": "active"}
        iid = store.create_item(payload, document_id=did)["id"]
        actions = {"add_document": lambda: store.add_document(**doc), "update_document_meta": lambda: store.update_document_meta(did, label="Synthetic changed"),
                   "delete_document": lambda: store.delete_document(did), "create_item": lambda: store.create_item(payload, document_id=did),
                   "update": lambda: store.update(iid, {"display": "Synthetic changed"}), "delete": lambda: store.delete(iid)}
    elif lane == "trials":
        saved, links = engine.SavedStore(uid, con, key), engine.CaseStore(uid, con, key)
        found = saved.find_by_nct("NCT00000001")
        sid = found["id"] if found else saved.save("NCT00000001", "Synthetic note")["id"]
        lid = links.link(saved, sid, "synthetic-" + secrets.token_hex(4), "Synthetic")["id"]
        actions = {"save": lambda: saved.save("NCT00000002" if not saved.find_by_nct("NCT00000002") else "NCT00000003", "Synthetic"),
                   "update_note": lambda: saved.update_note(sid, "Synthetic changed"), "delete": lambda: saved.delete(sid),
                   "link": lambda: links.link(saved, sid, "synthetic-" + secrets.token_hex(4), "Synthetic"), "delete_link": lambda: links.delete(lid)}
    elif lane == "insights":
        flag = {"kind": "sigma", "group": "synthetic", "message": "Synthetic", "opened_at": "2026-01-01", "evidence": {"value": 1}}
        _, flags = store.save_run("synthetic", [flag], {}, now)
        actions = {"save_run": lambda: store.save_run("synthetic", [flag], {}, now),
                   "set_flag_state": lambda: store.set_flag_state(flags[0]["id"], "resolved"),
                   "autoresolve_gone": lambda: store.autoresolve_gone(set(), now),
                   "save_explain": lambda: store.save_explain("synthetic", "Synthetic", "synthetic", "synthetic", "synthetic", 1, now)}
    elif lane == "careteam":
        payload = {"name": "Synthetic person", "role": "other"}
        pid = store.create_person(payload)["id"]
        # Preserve the ordinary ledger rule; person-delete gets no allows.
        gid = pack = None
        if op != "delete_person":
            gid = store.create_allow(pid, {"scope": {"kind": "all"}, "expires_on": "2026-12-01"}, today="2026-01-01")["id"]
            pack = store.prepare_pack(gid, "Synthetic", today="2026-01-01")["id"]
        actions = {"create_person": lambda: store.create_person(payload), "update_person": lambda: store.update_person(pid, {"notes": "Synthetic changed"}),
                   "delete_person": lambda: store.delete_person(pid), "create_allow": lambda: store.create_allow(pid, {"scope": {"kind": "all"}, "expires_on": "2026-12-01"}, today="2026-01-01"),
                   "revoke_allow": lambda: store.revoke_allow(gid), "extend_allow": lambda: store.extend_allow(gid, "2027-01-01", today="2026-01-01"),
                   "prepare_pack": lambda: store.prepare_pack(gid, "Synthetic", today="2026-01-01"),
                   "set_pack_status": lambda: store.set_pack_status(pack, engine.PACK_READY), "deliver_pack": lambda: store.deliver_pack(pack, "Synthetic human handoff", "manual")}
    elif lane == "imaging":
        synthetic = runpy.run_path(str(Path(__file__).parent / "imaging/imaging_synthetic.py"))
        data = synthetic["make_ct"](slices=1)[0]
        indexed = engine.index_file(uid, key, h.app.state.blobs, data, "synthetic.dcm")
        assert indexed["status"] == "ok"
        sid, iid = indexed["study_id"], indexed["instance_id"]
        nid = engine.add_note(uid, key, sid, "Synthetic")["id"]
        did = engine.save_draft(uid, key, sid, {"synthetic": True}, "synthetic")["id"]
        actions = {"index_file": lambda: engine.index_file(uid, key, h.app.state.blobs, data, "synthetic.dcm"),
                   "frame_data": lambda: engine.frame_data(uid, key, h.app.state.blobs, iid, 0),
                   "add_note": lambda: engine.add_note(uid, key, sid, "Synthetic"), "delete_note": lambda: engine.delete_note(uid, key, nid),
                   "save_draft": lambda: engine.save_draft(uid, key, sid, {"synthetic": True}, "synthetic"),
                   "mark_draft_reviewed": lambda: engine.mark_draft_reviewed(uid, did),
                   "save_concordance": lambda: engine.save_concordance(uid, key, sid, {"synthetic": True}, "synthetic"),
                   "delete_study": lambda: engine.delete_study(uid, key, h.app.state.blobs, sid)}
    elif lane == "swarm":
        rid = engine.new_run(uid, question="Synthetic question?", records=[], job_id=None)
        actions = {"new_run": lambda: engine.new_run(uid, question="Synthetic question?", records=[], job_id=None),
                   "update_payload": lambda: engine.update_payload(uid, rid, {"synthetic": True}), "set_status": lambda: engine.set_status(uid, rid, "held")}
    elif lane == "litteam":
        rid = engine.create(uid, {"synthetic": True}, status="draft")
        actions = {"create": lambda: engine.create(uid, {"synthetic": True}, status="draft"),
                   "attach_job": lambda: engine.attach_job(uid, rid, "synthetic-job"), "save": lambda: engine.save(uid, rid, {"synthetic": True}),
                   "delete": lambda: engine.delete(uid, rid)}
    elif lane == "labs":
        from balm.lanes.labs.engine import pipeline, store as labs
        rid = "synthetic_" + secrets.token_hex(4)
        labs.save_report(con, key, uid, rid, source_kind="manual", status="done", job_id=None, payload={})
        response = ac.post("/api/labs/manual", json={"rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
        assert response.status_code == 201, response.text
        fact = labs.all_facts(con, key, uid)[0]
        actions = {"save_report": lambda: labs.save_report(con, key, uid, "synthetic_" + secrets.token_hex(4), source_kind="manual", status="done", job_id=None, payload={}),
                   "save_facts": lambda: labs.save_facts(con, key, uid, rid, [fact.fact]), "set_prefs": lambda: labs.set_prefs(con, key, uid, {"sex": "F"}),
                   "set_report_job_id": lambda: labs.set_report_job_id(con, uid, rid, "synthetic-job"), "set_report_status": lambda: labs.set_report_status(con, key, uid, rid, "degraded"),
                   "update_fact": lambda: labs.update_fact(con, key, uid, fact.id, fact.fact, "accepted"),
                   "delete_facts_for_report": lambda: labs.delete_facts_for_report(con, uid, fact.report_id),
                   "pipeline_update": lambda: pipeline._update_payload(con, key, uid, fact.id, fact.fact, "accepted")}
    elif lane == "genomics":
        from balm.lanes.genomics import routes
        from balm.lanes.genomics.engine import reader, storage
        rid = "synthetic_" + secrets.token_hex(4)
        blob = h.app.state.blobs.put(uid, "genomics_source", b"synthetic", mime="text/plain")
        con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,created,updated,payload_enc) VALUES(?,?, 'vcf','',?,?,?,?)",
                    (rid, uid, blob.id, now, now, storage.seal_record(key, "files", uid, rid, {"name": "synthetic.vcf", "sample": None, "meta": {}})))
        index = storage.index_key(con, key, uid)
        values = [None] * len(storage.VARIANT_FIELDS)
        values[-1] = {}
        rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=con, ukey=key, path={"file_id": rid},
                             blobs=h.app.state.blobs, audit=lambda *a, **k: None)
        actions = {"index_key": lambda: storage.index_key(con, key, uid),
                   "insert_variants": lambda: storage.insert_variants(con, [(rid, uid, *values)], ukey=key, key=index, budget=reader.WorkBudget()),
                   "_fail_file": lambda: routes._fail_file(con, rid, uid, key, "synthetic failure", "genomics_parse_failed"),
                   "h_file_delete": lambda: routes.h_file_delete(rc)}
    elif lane == "advocacy":
        day = "2026-01-02"
        found = {"key": "visit_note:" + secrets.token_hex(12), "kind": "visit_note", "what": "Synthetic visit note",
                 "line": "Synthetic visit note.", "holder": "Synthetic Clinic", "date": "2026-01-01",
                 "why": "Synthetic", "source": {"card": "visit", "id": "synthetic"}}
        body = {"holder": {"name": "Synthetic Clinic"}}
        store.save_profile({"full_name": "Synthetic Person"})
        mine = store.add_manual({"what": "Synthetic record"}, day=day)
        held = store.dismiss(found["key"], found, day=day)
        req = store.create_request("access", body, [dict(found, key="visit_note:" + secrets.token_hex(12))], day=day)
        rid, iid = req["id"], req["items"][0]["id"]
        if op not in ("create_request", "update_request", "delete_request", "mark_sent", "add_letter", "update_letter", "add_note"):
            store.mark_sent(rid, {"sent_on": day}, day=day)
        lid = store.add_letter(rid, "request", "Synthetic letter", day=day)["id"]
        fresh = lambda: dict(found, key="visit_note:" + secrets.token_hex(12))
        actions = {"save_profile": lambda: store.save_profile({"full_name": "Synthetic changed"}),
                   "clear_profile": lambda: store.clear_profile(),
                   "add_manual": lambda: store.add_manual({"what": "Synthetic record"}, day=day),
                   "dismiss": lambda: store.dismiss(mine["key"], None, day=day),
                   "restore": lambda: store.restore(held["key"], day=day),
                   "delete_item": lambda: store.delete_item(mine["id"], day=day),
                   "create_request": lambda: store.create_request("access", body, [fresh()], day=day),
                   "update_request": lambda: store.update_request(rid, {"delivery": "paper"}, day=day),
                   "delete_request": lambda: store.delete_request(rid, day=day),
                   "mark_sent": lambda: store.mark_sent(rid, {"sent_on": day}, day=day),
                   "extend": lambda: store.extend(rid, {}, day=day),
                   "receive_item": lambda: store.receive_item(rid, iid, {}, day=day),
                   "set_status": lambda: store.set_status(rid, {"status": "refused"}, day=day),
                   "add_note": lambda: store.add_note(rid, {"text": "Synthetic note"}, day=day),
                   "add_letter": lambda: store.add_letter(rid, "request", "Synthetic letter", day=day),
                   "update_letter": lambda: store.update_letter(lid, "Synthetic changed", day=day)}
    elif lane == "ask":
        turn = {"outcome": "not_in_records", "question": "Synthetic question?", "sentences": [], "sources": []}
        thread = store.add(None, turn)["thread_id"]
        actions = {"add": lambda: store.add(thread, turn)}
    elif lane == "proof":
        from balm.lanes.proof import routes
        blob = h.app.state.blobs.put(uid, "proof_pack", b"synthetic evidence fixture", mime="application/zip")
        jid = "synthetic_" + secrets.token_hex(4)
        job = SimpleNamespace(id=jid, status="done", result={"blob_id": blob.id})
        rc = SimpleNamespace(user=SimpleNamespace(id=uid), blobs=h.app.state.blobs, path={"job_id": jid},
                             jobs=SimpleNamespace(get=lambda job_id, user_id: job), audit=lambda *a, **k: None)
        if op == "delete":
            con.execute("INSERT INTO proof_pack_downloads(job_id,user_id,blob_id,downloaded_at) VALUES(?,?,?,?)", (jid, uid, blob.id, now))
        actions = {"download": lambda: routes._pack_download(rc, job), "delete": lambda: routes.pack_delete(rc)}
    return actions[op]
