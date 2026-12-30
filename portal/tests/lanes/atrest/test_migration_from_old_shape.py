"""Security review H5: a database in the old shape is converted at start-up.

The fixture builds a database with the schema as it was BEFORE the change
(core up to migration 4, each lane up to its last version before H5) and
writes rows into it exactly as the old code did: clinical dates, codes, UIDs
and names of tests in plain columns, the rest sealed under the owner's key.
Synthetic values only; no operator database is ever copied.

Then the real runner applies the new migrations and the lanes' start-up
hooks, and the tests check:

  * every value reads back through the stores, and every list comes out in
    the order the old SQL gave it (the old ORDER BY queries are run on the old
    database first, and their answer is the expectation);
  * nothing of the old plain values is left in the file or its log;
  * a second start changes nothing; an account an admin disabled is
    converted too; a row whose owner has no key stops start-up and is kept;
  * an interrupted run (an error mid-way, and a process killed mid-way)
    leaves only whole rows, and the next start finishes the job.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import atrest_classes as classes

from balm.core import crypto, db, jobs, timeline
from balm.core.web import create_app
from balm.lanes import atrest
from balm.lanes.advocacy import LANE as ADVOCACY
from balm.lanes.advocacy import engine as advocacy
from balm.lanes.case import LANE as CASE
from balm.lanes.case import engine as case
from balm.lanes.imaging import LANE as IMAGING
from balm.lanes.imaging.engine import store as imaging
from balm.lanes.insights import LANE as INSIGHTS
from balm.lanes.insights import engine as insights
from balm.lanes.labs import LANE as LABS
from balm.lanes.labs.engine import store as labs
from balm.lanes.labs.engine.normalize import Fact
from balm.lanes.library import LANE as LIBRARY
from balm.lanes.library import engine as library
from balm.lanes.meds import LANE as MEDS
from balm.lanes.meds import engine as meds
from balm.lanes.records import LANE as RECORDS
from balm.lanes.records import engine as records
from balm.lanes.visit import LANE as VISIT
from balm.lanes.visit import engine as visit
from balm.lanes.watch import LANE as WATCH
from balm.lanes.watch import engine as watch
from balm.testing import make_harness

# Everything that registers migrations when it is first imported (the
# onboarding and literature-team tables, every lane) is imported NOW, into the
# real registry: the fixture below swaps the registry for the old one, and a
# module first imported during that swap would register into the swapped copy
# and be missing from the real one for the rest of the session.
import balm.core.lit_team  # noqa: E402,F401
import balm.core.onboard_flow  # noqa: E402,F401
import balm.core.onboard_tune  # noqa: E402,F401
from balm import lanes as _all_lanes  # noqa: E402

_all_lanes.load_lanes()

REPO = Path(__file__).resolve().parents[3]
LANES = (RECORDS, LABS, MEDS, VISIT, IMAGING, INSIGHTS, WATCH, ADVOCACY, LIBRARY, CASE)
# the last version of each lane before H5
BEFORE = {"records": 5, "labs": 4, "meds": 6, "visit": 6, "imaging": 7,
          "insights": 6, "watch": 4, "advocacy": 9, "library": 3, "case": 5}
CORE_BEFORE = 4
NOW = "2026-01-02T03:04:05+00:00"

# Distinctive values: none may be readable in the file afterwards.
VISIT_DATES = ["1951-01-03", "1951-01-03", "1952-02-04", "1949-12-31", "1953-03-05"]
DUE_DATES = ["1954-04-06", "1954-04-06", "1950-05-07"]
MED_DAYS = [("1955-05-07", None, 1), ("1956-06-08", "1957-07-09", 0), ("1955-05-07", "1958-08-10", 0),
            ("1959-09-11", None, 1), ("1956-06-08", None, 0)]
MARK_DAYS = ["1971-01-02", "1971-01-03", "1971-01-04", "1971-01-02"]
ITEMS = [("problem", "111222333444555", "snomed", "remission", "1972-02-03"),
         ("problem", "", "none", "active", None),
         ("allergy", "666777888999000", "snomed", "active", "1972-02-03"),
         ("medication", "87654321", "rxnorm", "stopped", "1973-03-04"),
         ("procedure", "", "none", "completed", None),
         ("immunization", "20701", "cvx", "completed", "1970-01-01")]
LAB_ROWS = [("zqa_marker_group", "H", "1974-04-05"), ("zqa_marker_group", None, "1975-05-06"),
            ("zqa_marker_group", "L", None), ("zqb_marker_group", None, "1974-04-05"),
            ("zqa_marker_group", "HH", "1974-04-05"), ("zqb_marker_group", "H", None)]
STUDIES = [("2.25.555000111", "1976-06-07", "MR", "ZQMKNEE"), ("2.25.555000222", "1976-06-07", "CT,PT", None),
           ("2.25.555000333", None, "US", "ZQMABDOMEN")]
SERIES = [(0, "2.25.555100003", 2, "MR", "ZQMKNEE"), (0, "2.25.555100001", 2, "MR", None),
          (0, "2.25.555100002", None, "MR", "ZQMKNEE"), (1, "2.25.555100004", 1, "CT", None),
          (1, "2.25.555100005", 1, "PT", None),
          (0, imaging.DERIVED_UID_PREFIX + "424242", 9, "MR", None)]
INSTANCES = [(0, "2.25.555200001", 2), (0, "2.25.555200002", 1), (3, "2.25.555200003", None),
             (5, imaging.DERIVED_UID_PREFIX + "777", 1)]
EVENT_DATES = ["1977-07-08", "1977-07-08T10:00:00+00:00", "1978-08-09", "1977-07-08", "1960-01-01"]
# Insights: (lab test of a note, when it was made), the rules behind two flags, a run's input hash
EXPLAINS = [("zqa_marker_group", "2026-01-03"), ("zqb_marker_group", "2026-01-02"),
            ("zqa_marker_group", "2026-01-01"), ("zqa_marker_group", "2026-01-03")]
FLAG_KINDS = ["sigma", "range_persist"]
INPUT_HASH = "5a" * 32
# Watch: (category, anchor date, snoozed until), and (item, day done)
WATCH_ITEMS = [("lab", "1979-09-10", None), ("imaging", "1980-10-11", "1981-11-12"), ("lab", "1979-09-10", None)]
WATCH_DONE = [(0, "1982-12-13"), (0, "1982-12-13"), (0, "1976-01-14"), (1, "1983-02-15")]
# Advocacy: requests (status, sent, delivered, due, closed); records (request, kind, date, received on)
REQUESTS = [("draft", None, None, None, None),
            ("requested", "1984-03-16", "1984-03-19", "1984-04-18", None),
            ("received", "1985-04-17", None, "1985-05-17", "1985-05-01")]
GAPS = [(1, "visit_note", "1986-06-18", None), (1, "imaging_report", None, None),
        (2, "visit_note", "1986-06-18", "1985-05-01"), (None, "manual", "1987-07-19", None),
        (1, "labs_report", "1986-06-17", None)]
LETTER_DAYS = [(1, "1984-03-16"), (1, "1984-05-20"), (2, "1985-04-17")]
LOG_DAYS = ["1988-08-20", "1988-08-20", "1989-09-21"]
# Library and Cases: ids of papers, and what case links point at
PAPERS = ["pmid:70010001", "pmid:70010002", "doi:10.5555/zqm.777"]
LINK_REFS = [(2, "labs", "r_0123456789abcdef0123"), (1, "library", "pmid:70010002"),
             (2, "library", "zqm-typed-reference.1")]
# What the events point at: ids BALM minted (they stay plain) and two
# references from outside, a trial number and a paper's id (they are sealed).
EVENT_REFS = ["r_00000000000000a1", "NCT05550123", "0123456789abcdef", "pmid:31415926", "r_00000000000000a1"]
OUTSIDE_REFS = {"NCT05550123", "pmid:31415926"}

PLAIN_BEFORE = (set(VISIT_DATES) | set(DUE_DATES) | {d for row in MED_DAYS for d in row[:2] if d}
                | set(MARK_DAYS) | {i[1] for i in ITEMS if len(i[1]) > 6} | {i[4] for i in ITEMS if i[4]}
                | {"remission", "zqa_marker_group", "zqb_marker_group"} | {r[2] for r in LAB_ROWS if r[2]}
                | {s[0] for s in STUDIES} | {s[1] for s in STUDIES if s[1]} | {"ZQMKNEE", "ZQMABDOMEN"}
                | {s[1] for s in SERIES} | {i[1] for i in INSTANCES} | {d[:10] for d in EVENT_DATES}
                | OUTSIDE_REFS | {INPUT_HASH, "range_persist"}
                | {w[1] for w in WATCH_ITEMS} | {"1981-11-12"} | {d for _, d in WATCH_DONE}
                | {d for r in REQUESTS for d in r[1:] if d} | {"imaging_report", "visit_note"}
                | {g[2] for g in GAPS if g[2]} | {d for _, d in LETTER_DAYS} | set(LOG_DAYS)
                | set(PAPERS) | {"zqm-typed-reference.1"})


def _fact(group: str, flag, collected, n: int) -> Fact:
    return Fact(key=group, group=group, name=f"Synthetic test {n}", name_raw=f"synthetic {n}",
                loinc=None, loinc_display=None, panel="Synthetic panel", value_raw=str(n),
                value_kind="number", number=float(n), cmp=None, qual=None, unit_raw="mg/dL",
                unit_ucum="mg/dL", canonical_value=float(n), canonical_unit="mg/dL", conv_rule=None,
                range_raw=None, range_low=None, range_high=None, range_text=None, range_source=None,
                flag=flag, collected=collected)


def write_old_rows(con, uid: str, tag: str) -> dict:
    """One account's rows, written as the code before H5 wrote them."""
    key = crypto.keyring.for_user(uid)
    ids: dict = {"visits": [], "followups": [], "meds": [], "marks": [], "items": [], "facts": [],
                 "studies": [], "series": [], "instances": [], "events": []}
    with db.tx(con):
        for n, day in enumerate(VISIT_DATES):
            vid = f"v{tag}{n}"
            con.execute("INSERT INTO visit_visits(id,user_id,visit_date,detail_enc,created,updated)"
                        " VALUES(?,?,?,?,?,?)",
                        (vid, uid, day, key.seal_json({"facility": f"Synthetic clinic {n}", "provider": "",
                                                       "provider_contact_id": None, "reason": "", "summary": ""},
                                                      f"visit:{vid}:{uid}"), NOW, NOW))
            ids["visits"].append(vid)
        for n, due in enumerate(DUE_DATES):
            fid, vid = f"f{tag}{n}", ids["visits"][n % 2]
            con.execute("INSERT INTO visit_followups(id,user_id,visit_id,due,done,text_enc,created,updated)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (fid, uid, vid, due, n % 2, key.seal_json({"text": f"synthetic follow-up {n}"},
                                                                  f"visit_followup:{fid}:{uid}:{vid}"), NOW, NOW))
            ids["followups"].append(fid)
        for n, (start, end, active) in enumerate(MED_DAYS):
            mid = f"m{tag}{n}"
            con.execute("INSERT INTO meds_list(id,user_id,active,start_day,end_day,detail_enc,created_day,"
                        "updated_day) VALUES(?,?,?,?,?,?,?,?)",
                        (mid, uid, active, start, end, key.seal_json(
                            {"name": f"Synthetic medicine {n}", "code": "", "dose": "", "route": "",
                             "schedule": "", "prescriber_id": "", "notes": ""}, f"meds_med:{mid}:{uid}"),
                         "2026-01-0%d" % (n + 1), "2026-01-0%d" % (5 - n)))
            ids["meds"].append(mid)
        for n, day in enumerate(MARK_DAYS):
            aid = f"a{tag}{n}"
            con.execute("INSERT INTO meds_adherence(id,user_id,med_id,day) VALUES(?,?,?,?)",
                        (aid, uid, ids["meds"][n % 4], day))
            ids["marks"].append(aid)
        for n, (kind, code, system, status, eff) in enumerate(ITEMS):
            iid = f"i{tag}{n}"
            con.execute("INSERT INTO records_items(id,user_id,kind,code,code_system,status,effective_dt,"
                        "source,document_id,entered_by,payload_enc,created,updated)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (iid, uid, kind, code, system, status, eff, "manual", None, uid,
                         key.seal_json({"display": f"Synthetic entry {n}", "value": None,
                                        "entered_by_name": "Synthetic"}, f"records_item:{iid}:{uid}"),
                         "2026-01-0%dT00:00:00+00:00" % (n + 1), NOW))
            ids["items"].append(iid)
        rid = f"r{tag}"
        con.execute("INSERT INTO labs_reports(id,user_id,source_kind,status,created,job_id,payload_enc)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (rid, uid, "manual", "done", NOW, None, key.seal_json({"filename": "synthetic"},
                                                                          f"labs:report:{uid}:{rid}")))
        ids["report"] = rid
        for n, (group, flag, collected) in enumerate(LAB_ROWS):
            fid = f"l{tag}{n}"
            payload = _fact(group, flag, collected, n).to_payload()
            payload.update(fact_id=fid, report_id=rid)
            con.execute("INSERT INTO labs_facts(id,user_id,report_id,group_key,panel,flag,needs_confirm,"
                        "confirm_status,collected,created,updated,payload_enc) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (fid, uid, rid, group, None, flag, 0, "auto", collected,
                         "2026-01-0%dT00:00:00+00:00" % (1 + n % 3), NOW,
                         key.seal_json(payload, f"labs:fact:{uid}:{fid}")))
            ids["facts"].append(fid)
        for n, (uid_, date, mods, part) in enumerate(STUDIES):
            sid = f"st_{tag}{n}"
            con.execute("INSERT INTO imaging_studies(id,user_id,study_uid,study_date,modalities,body_part,"
                        "series_count,instance_count,frame_count,meta_enc,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (sid, uid, uid_, date, mods, part, 0, 0, 0,
                         key.seal_json({"desc": f"Synthetic study {n}", "patient_ref": None},
                                       f"imaging:study:{sid}"), NOW))
            ids["studies"].append(sid)
        for n, (study_n, uid_, number, mod, part) in enumerate(SERIES):
            sid = f"se_{tag}{n}"
            con.execute("INSERT INTO imaging_series(id,user_id,study_id,series_uid,series_number,modality,"
                        "body_part,rows,cols,frame_time_ms,meta_enc,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sid, uid, ids["studies"][study_n], uid_, number, mod, part, 8, 8, None,
                         key.seal_json({"desc": f"Synthetic series {n}"}, f"imaging:series:{sid}"), NOW))
            ids["series"].append(sid)
        for n, (series_n, uid_, number) in enumerate(INSTANCES):
            iid = f"in_{tag}{n}"
            con.execute("INSERT INTO imaging_instances(id,user_id,series_id,sop_uid,instance_number,position,"
                        "frame_count,rows,cols,dicom_blob,thumb_blob,meta_enc,created)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (iid, uid, ids["series"][series_n], uid_, number, n, 1, 8, 8, f"blob{n}", None,
                         key.seal_json({}, f"imaging:instance:{iid}"), NOW))
            ids["instances"].append(iid)
        for n, when in enumerate(EVENT_DATES):
            cur = con.execute("INSERT INTO timeline_events(user_id,card,kind,occurred_at,title_enc,ref_type,"
                              "ref_id,created) VALUES(?,?,?,?,?,?,?,?)",
                              (uid, "visit", "visit", when, b"", "visit", EVENT_REFS[n], NOW))
            con.execute("UPDATE timeline_events SET title_enc=? WHERE id=?",
                        (key.seal(f"Synthetic event {n}".encode(), f"timeline:{cur.lastrowid}"), cur.lastrowid))
            ids["events"].append(cur.lastrowid)
        write_more_old_rows(con, uid, tag, key, ids)
    return ids


def gap_key_of(tag: str, n: int, kind: str) -> str:
    """A gap's key as gaps.gap_key made it: the kind and an unkeyed digest."""
    import hashlib
    return f"{kind}:{hashlib.sha256(f'{tag}{n}'.encode()).hexdigest()[:24]}"


def write_more_old_rows(con, uid: str, tag: str, key, ids: dict) -> None:
    """Insights, Watch, Advocacy, Library and Cases rows as the code before H5
    wrote them (inside write_old_rows' transaction)."""
    ids.update({k: [] for k in ("explains", "flags", "watch_items", "watch_events", "requests",
                                "gaps", "letters", "log", "papers", "links")})
    rid = f"ir{tag}"
    con.execute("INSERT INTO insights_runs(id,user_id,computed_at,input_hash,n_flags,payload_enc)"
                " VALUES(?,?,?,?,?,?)",
                (rid, uid, NOW, INPUT_HASH, 2, key.seal_json({"input_hash": INPUT_HASH, "sources": {}},
                                                             f"insights:run:{uid}:{rid}")))
    ids["run"] = rid
    for n, kind in enumerate(FLAG_KINDS):
        fid = f"if{tag}{n}"
        con.execute("INSERT INTO insights_flags(id,user_id,kind,state,created,updated,payload_enc)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (fid, uid, kind, "open", NOW, "2026-01-0%dT00:00:00+00:00" % (n + 1),
                     key.seal_json({"kind": kind, "group": "zqa_marker_group", "message": "synthetic",
                                    "dedup": f"d{n}"}, f"insights:flag:{uid}:{fid}")))
        ids["flags"].append(fid)
    for n, (group, made) in enumerate(EXPLAINS):
        xid = f"ix{tag}{n}"
        con.execute("INSERT INTO insights_explains(id,user_id,group_key,model,created,payload_enc)"
                    " VALUES(?,?,?,?,?,?)",
                    (xid, uid, group, "synthetic", made,
                     key.seal_json({"group": group, "text": f"synthetic note {n}"},
                                   f"insights:explain:{uid}:{xid}")))
        ids["explains"].append(xid)
    for n, (category, anchor, snoozed) in enumerate(WATCH_ITEMS):
        iid = f"w{tag}{n}"
        con.execute("INSERT INTO watch_items(id,user_id,category,anchor_date,cadence_n,cadence_unit,"
                    "snoozed_until,archived,detail_enc,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (iid, uid, category, anchor, 3, "m", snoozed, 0,
                     key.seal_json({"title": f"Synthetic reminder {n}", "note": "", "artifact_ref": None},
                                   f"watch:{iid}:{uid}"), "2026-01-0%dT00:00:00+00:00" % (3 - n), NOW))
        ids["watch_items"].append(iid)
    for n, (item_n, day) in enumerate(WATCH_DONE):
        eid, iid = f"we{tag}{n}", ids["watch_items"][item_n]
        con.execute("INSERT INTO watch_events(id,user_id,item_id,done_date,note_enc,created)"
                    " VALUES(?,?,?,?,?,?)",
                    (eid, uid, iid, day, key.seal_json({"note": ""}, f"watch_event:{eid}:{uid}:{iid}"),
                     "2026-01-0%dT00:00:00+00:00" % (4 - n)))
        ids["watch_events"].append(eid)
    for n, (status, sent, delivered, due, closed) in enumerate(REQUESTS):
        qid = f"q{tag}{n}"
        con.execute("INSERT INTO advocacy_requests(id,user_id,kind,status,sent_on,sent_how,delivered_on,"
                    "extended,due_on,closed_on,detail_enc,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (qid, uid, "access", status, sent, "mail" if sent else None, delivered, 0, due, closed,
                     key.seal_json({"holder": {"name": f"Synthetic holder {n}", "address": ""},
                                    "delivery": "email", "amendment": None, "extension": None,
                                    "refusal": None}, f"advocacy_request:{qid}:{uid}"),
                     "2026-01-0%dT00:00:00+00:00" % (n + 1), NOW))
        ids["requests"].append(qid)
    for n, (req_n, kind, date, received_on) in enumerate(GAPS):
        gid = f"g{tag}{n}"
        con.execute("INSERT INTO advocacy_items(id,user_id,origin,gap_key,kind,record_date,state,"
                    "request_id,received,received_on,detail_enc,created,updated)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (gid, uid, "manual" if kind == "manual" else "auto", gap_key_of(tag, n, kind), kind,
                     date, "open", ids["requests"][req_n] if req_n is not None else None,
                     1 if received_on else 0, received_on,
                     key.seal_json({"what": f"Synthetic record {n}", "line": "", "holder": "", "why": "",
                                    "note": "", "source": None, "link": None},
                                   f"advocacy_item:{gid}:{uid}"), NOW, NOW))
        ids["gaps"].append(gid)
    for n, (req_n, day) in enumerate(LETTER_DAYS):
        lid, qid = f"al{tag}{n}", ids["requests"][req_n]
        con.execute("INSERT INTO advocacy_letters(id,user_id,request_id,kind,letter_date,body_enc,"
                    "created,updated) VALUES(?,?,?,?,?,?,?,?)",
                    (lid, uid, qid, "request", day,
                     key.seal_json({"text": f"synthetic letter {n}"}, f"advocacy_letter:{lid}:{uid}:{qid}"),
                     "2026-01-0%dT00:00:00+00:00" % (n + 1), NOW))
        ids["letters"].append(lid)
    for n, day in enumerate(LOG_DAYS):
        eid = f"ag{tag}{n}"
        con.execute("INSERT INTO advocacy_log(id,user_id,request_id,kind,day,detail_enc,created)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (eid, uid, ids["requests"][1], "note", day,
                     key.seal_json({"text": f"synthetic line {n}"}, f"advocacy_log:{eid}:{uid}"),
                     "2026-01-0%dT00:00:00+00:00" % (n + 1)))
        ids["log"].append(eid)
    for n, doc_id in enumerate(PAPERS):
        pid = f"p{tag}{n}"
        con.execute("INSERT INTO library_items(id,user_id,doc_id,meta_enc,created,updated)"
                    " VALUES(?,?,?,?,?,?)",
                    (pid, uid, doc_id, key.seal_json({"doc_id": doc_id, "title": f"Synthetic study {n}"},
                                                     f"library_item:{pid}:{uid}"),
                     "2026-01-0%dT00:00:00+00:00" % (n + 1), NOW))
        ids["papers"].append(pid)
    ids["case"] = case.Store(uid, con, key).create("Synthetic case", "synthetic", uid)["id"]
    for n, (step, kind, ref) in enumerate(LINK_REFS):
        lid = f"cl{tag}{n}"
        con.execute("INSERT INTO case_links(id,user_id,case_id,step_n,kind,ref_id,created,meta_enc)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (lid, uid, ids["case"], step, kind, ref, "2026-01-0%dT00:00:00+00:00" % (n + 1),
                     key.seal_json({"label": f"synthetic link {n}"}, f"case:link:{lid}:{uid}")))
        ids["links"].append(lid)


def old_answers(con, uid: str, ids: dict) -> dict:
    """What the code before H5 answered: its own queries, run on the old rows."""
    q = lambda sql, *a: [tuple(r) for r in con.execute(sql, (uid, *a))]
    return {
        "visits": q("SELECT id, visit_date FROM visit_visits WHERE user_id=? ORDER BY visit_date DESC, id DESC"),
        "followups": q("SELECT id, due FROM visit_followups WHERE user_id=? AND visit_id=? ORDER BY due ASC, id ASC",
                       ids["visits"][0]),
        "meds_all": q("SELECT id, start_day, end_day FROM meds_list WHERE user_id=? ORDER BY start_day DESC, id DESC"),
        "meds_active": q("SELECT id FROM meds_list WHERE user_id=? AND active=1 ORDER BY start_day DESC, id DESC"),
        "meds_history": q("SELECT id FROM meds_list WHERE user_id=? AND active=0"
                          " ORDER BY COALESCE(end_day, updated_day) DESC, id DESC"),
        "marks": q("SELECT med_id, day FROM meds_adherence WHERE user_id=? AND day>=? AND day<=?"
                   " ORDER BY day DESC, med_id", "1971-01-01", "1971-01-03"),
        "items": q("SELECT id, code, code_system, status, effective_dt FROM records_items WHERE user_id=?"
                   " ORDER BY COALESCE(effective_dt, created) DESC, id DESC"),
        "items_active": q("SELECT id FROM records_items WHERE user_id=? AND status=?"
                          " ORDER BY COALESCE(effective_dt, created) DESC, id DESC", "active"),
        "facts": q("SELECT id, group_key, flag, collected FROM labs_facts WHERE user_id=?"
                   " ORDER BY collected ASC, created ASC, id"),
        "facts_newest": q("SELECT id FROM labs_facts WHERE user_id=? ORDER BY collected DESC, created DESC, id"),
        "facts_group": q("SELECT id FROM labs_facts WHERE user_id=? AND group_key=?"
                         " ORDER BY collected ASC, created ASC, id", "zqa_marker_group"),
        "studies": q("SELECT id, study_uid, study_date, modalities, body_part FROM imaging_studies"
                     " WHERE user_id=? ORDER BY COALESCE(study_date,'') DESC, created DESC"),
        "series": q("SELECT id, series_uid, modality, body_part FROM imaging_series WHERE user_id=? AND study_id=?"
                    " ORDER BY COALESCE(series_number, 1e9), created", ids["studies"][0]),
        "events": q("SELECT id, occurred_at, ref_id FROM timeline_events WHERE user_id=?"
                    " ORDER BY occurred_at DESC, id DESC"),
        "events_range": q("SELECT id FROM timeline_events WHERE user_id=? AND occurred_at >= ? AND"
                          " occurred_at <= ? ORDER BY occurred_at DESC, id DESC", "1977-07-08", "1977-07-08T23:59:59"),
        # ---- Insights
        "run_hash": q("SELECT input_hash FROM insights_runs WHERE user_id=?"
                      " ORDER BY computed_at DESC, rowid DESC LIMIT 1"),
        "flags": q("SELECT id, kind FROM insights_flags WHERE user_id=? ORDER BY updated DESC, id DESC"),
        "explain_groups": q("SELECT DISTINCT group_key FROM insights_explains WHERE user_id=? ORDER BY group_key"),
        "explains": q("SELECT id, group_key FROM insights_explains WHERE user_id=? AND group_key=?"
                      " ORDER BY created DESC, id DESC", "zqa_marker_group"),
        # ---- Watch
        "watch": q("SELECT i.id, i.category, i.anchor_date, COALESCE(i.snoozed_until,''),"
                   " (SELECT MAX(e.done_date) FROM watch_events e WHERE e.item_id=i.id AND e.user_id=i.user_id)"
                   " FROM watch_items i WHERE i.user_id=? ORDER BY i.created ASC, i.id ASC"),
        "watch_lab": q("SELECT id FROM watch_items WHERE user_id=? AND category=? ORDER BY created ASC, id ASC",
                       "lab"),
        "watch_done": q("SELECT id, done_date FROM watch_events WHERE user_id=? AND item_id=?"
                        " ORDER BY done_date ASC, created ASC, id ASC", ids["watch_items"][0]),
        # ---- Advocacy
        "requests": q("SELECT id, COALESCE(sent_on,''), COALESCE(delivered_on,''), COALESCE(due_on,''),"
                      " COALESCE(closed_on,'') FROM advocacy_requests WHERE user_id=?"
                      " ORDER BY created DESC, id DESC"),
        "soonest_due": q("SELECT id FROM advocacy_requests WHERE user_id=? AND status IN ('requested','partial')"
                         " ORDER BY COALESCE(due_on,'9999') ASC, id ASC LIMIT 1"),
        "gaps_of": q("SELECT id, gap_key, kind, COALESCE(record_date,''), COALESCE(received_on,'')"
                     " FROM advocacy_items WHERE user_id=? AND request_id=?"
                     " ORDER BY COALESCE(record_date,'') ASC, created ASC, id ASC", ids["requests"][1]),
        "tracked": q("SELECT id, gap_key FROM advocacy_items WHERE user_id=? ORDER BY created ASC, id ASC"),
        "letters": q("SELECT id, letter_date FROM advocacy_letters WHERE user_id=? AND request_id=?"
                     " ORDER BY created ASC, id ASC", ids["requests"][1]),
        "last_letter": q("SELECT MAX(letter_date) FROM advocacy_letters WHERE user_id=? AND request_id=?"
                         " AND kind='request'", ids["requests"][1]),
        "history": q("SELECT id, day FROM advocacy_log WHERE user_id=? ORDER BY created DESC, rowid DESC"),
        # ---- Library and Cases
        "papers": q("SELECT id, doc_id FROM library_items WHERE user_id=? ORDER BY created DESC, id DESC"),
        "links": q("SELECT id, kind, ref_id FROM case_links WHERE user_id=? AND case_id=?"
                   " ORDER BY step_n, created", ids["case"]),
    }


def new_answers(con, uid: str, ids: dict) -> dict:
    """The same answers from the stores as they are now."""
    key = crypto.keyring.for_user(uid)
    v, m, r = visit.Store(uid, con, key), meds.Store(uid, con, key), records.Store(uid, con, key)
    detail = imaging.study_detail(uid, key, ids["studies"][0])
    return {
        "visits": [(x["id"], x["visit_date"]) for x in v.list()],
        "followups": [(x["id"], x["due"]) for x in v.list_followups(ids["visits"][0])],
        "meds_all": [(x["id"], x["start_day"], x["end_day"]) for x in m.list("all")],
        "meds_active": [(x["id"],) for x in m.list("active")],
        "meds_history": [(x["id"],) for x in m.list("history")],
        "marks": [(x["med_id"], x["day"]) for x in m.adherence("1971-01-01", "1971-01-03")],
        "items": [(x["id"], x["code"], x["code_system"], x["status"], x["effective_dt"]) for x in r.list()],
        "items_active": [(x["id"],) for x in r.list(status="active")],
        "facts": [(s.id, s.fact.group, s.fact.flag, s.fact.collected) for s in labs.all_facts(con, key, uid)],
        "facts_newest": [(s.id,) for s in labs._fact_query(con, key, uid, order=labs.NEWEST_FIRST)],
        "facts_group": [(s.id,) for s in labs._facts_of_group(con, key, uid, "zqa_marker_group")],
        "studies": [(d["id"], d["study_uid"], d["study_date"], ",".join(d["modalities"]), d["body_part"])
                    for d in (imaging.study_detail(uid, key, s["id"]) for s in imaging.list_studies(uid, key))],
        "series": [(s["id"], s["series_uid"], s["modality"], s["body_part"]) for s in detail["series"]],
        "events": [(e["id"], e["occurred_at"], e["ref_id"]) for e in timeline.list(uid, limit=1000)],
        "events_range": [(e["id"],) for e in timeline.list(uid, since="1977-07-08", until="1977-07-08")],
        **more_new_answers(con, uid, ids, key),
    }


def more_new_answers(con, uid: str, ids: dict, key) -> dict:
    ins, wat = insights.Store(uid, con, key), watch.Store(uid, con, key)
    adv, lib = advocacy.Store(uid, con, key), library.Store(uid, con, key)
    waiting = adv.summary("1984-03-20")
    request = adv.get_request(ids["requests"][1])
    return {
        "run_hash": [(ins.latest_run()["input_hash"],)],
        "flags": [(f["id"], f["kind"]) for f in ins.list_flags()],
        "explain_groups": [(g,) for g in ins.list_explain_groups()],
        "explains": [(x["id"], x["group"]) for x in ins.list_explains("zqa_marker_group")],
        "watch": [(i["id"], i["category"], i["anchor_date"], i["snoozed_until"], i["last_done"])
                  for i in wat.list()],
        "watch_lab": [(i["id"],) for i in wat.list(category="lab")],
        "watch_done": [(e["id"], e["done_date"]) for e in wat.list_events(ids["watch_items"][0])],
        "requests": [(r["id"], r["sent_on"], r["delivered_on"], r["due_on"], r["closed_on"])
                     for r in adv.list_requests()],
        "soonest_due": [((waiting["next_due"] or waiting["most_overdue"])["id"],)],
        "gaps_of": [(i["id"], i["key"], i["kind"], i["date"], i["received_on"]) for i in request["items"]],
        "tracked": [(i["id"], i["key"]) for i in adv.tracked_items()],
        "letters": [(lt["id"], lt["letter_date"]) for lt in request["letters"]],
        "last_letter": [(adv.last_letter_day(ids["requests"][1], "request"),)],
        "history": [(h["id"], h["day"]) for h in adv.history()],
        "papers": [(i["id"], i["doc_id"]) for i in lib.list()],
        "links": [(link["id"], link["kind"], link["ref_id"])
                  for link in case.Store(uid, con, key).links(ids["case"])],
    }


class World:
    def __init__(self, h):
        self.h, self.con = h, db.get_db()
        self.accounts: dict = {}

    def add(self, tag: str):
        ac = self.h.login("member")
        uid = ac.user["id"]
        ids = write_old_rows(self.con, uid, tag)
        self.accounts[tag] = (uid, ids, old_answers(self.con, uid, ids))
        return uid

    def register_new(self):
        db._REGISTRY[""] = list(db.CORE_MIGRATIONS)
        for lane in LANES:
            db.register_migrations(lane.id, lane.migrations)

    def start_up(self):
        """What the server does at start: migrations, then each lane's hook."""
        self.register_new()
        db.run_migrations(self.con)
        return {lane.id: lane.on_startup() for lane in LANES}

    def pending(self) -> dict:
        steps = (*records.AT_REST_STEPS, *labs.AT_REST_STEPS, *meds.AT_REST_STEPS,
                 *visit.AT_REST_STEPS, *imaging.AT_REST_STEPS, *insights.AT_REST_STEPS,
                 *watch.AT_REST_STEPS, *advocacy.AT_REST_STEPS, *library.AT_REST_STEPS,
                 *case.AT_REST_STEPS)
        left = {s.table: atrest.pending_count([s]) for s in steps}
        left["timeline_events"] = self.con.execute(
            "SELECT COUNT(*) FROM timeline_events WHERE occurred_enc IS NULL").fetchone()[0]
        left["timeline_refs"] = sum(1 for (ref,) in self.con.execute(
            "SELECT ref_id FROM timeline_events WHERE ref_id <> ''") if not timeline.is_minted(ref))
        return left

    def raw(self) -> dict:
        return {p.name: p.read_bytes() for p in sorted(Path(self.h.settings.data_dir).glob("balm.db*"))}

    def plain_left(self) -> list:
        return sorted(f"{v} in {name}" for name, data in self.raw().items()
                      for v in PLAIN_BEFORE if v.encode() in data)

    def tables(self) -> dict:
        names = ("visit_visits", "visit_followups", "meds_list", "meds_adherence", "records_items",
                 "labs_facts", "imaging_studies", "imaging_series", "imaging_instances", "timeline_events",
                 "insights_runs", "insights_flags", "insights_explains", "watch_items", "watch_events",
                 "advocacy_requests", "advocacy_items", "advocacy_letters", "advocacy_log",
                 "library_items", "case_links")
        return {t: [tuple(r) for r in self.con.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in names}

    def whole_rows_only(self) -> None:
        """No row is half converted: sealed and emptied together, or neither."""
        for (table, column), blank in classes.RETIRED.items():
            if table.startswith(("genomics_",)):
                continue    # sealed before this change; not part of this fixture
            sealed = {"meds_list": "days_enc", "meds_adherence": "day_enc",
                      "timeline_events": "occurred_enc"}.get(table, "facts_enc")
            cols = {c[1] for c in self.con.execute(f"PRAGMA table_info({table})")}
            if sealed not in cols:
                continue    # the new columns are not there yet: every row is wholly old
            for row in self.con.execute(f"SELECT * FROM {table}"):
                want = row["id"] if blank is classes.ROW_ID else blank
                if row[sealed] is None:
                    continue    # wholly old: whatever it held, it still holds
                assert row[column] == want, f"{table}.{column}: sealed but the plain value is still there"


@pytest.fixture
def old(monkeypatch):
    """A database in the shape before H5, holding two accounts' old rows."""
    monkeypatch.setattr(db, "_REGISTRY", {"": [m for m in db.CORE_MIGRATIONS if m[0] <= CORE_BEFORE]})
    monkeypatch.setattr(atrest, "BATCH", atrest.BATCH)   # restored after tests that shrink it
    monkeypatch.setattr(atrest, "_row_done", atrest._row_done)
    lanes = [replace(lane, migrations=[m for m in lane.migrations if m[0] <= BEFORE[lane.id]],
                     on_startup=None, jobs={}) for lane in LANES]
    h = make_harness(lanes=lanes)
    jobs.stop()
    world = World(h)
    try:
        cols = {c[1] for c in world.con.execute("PRAGMA table_info(visit_visits)")}
        assert "facts_enc" not in cols, "the fixture must really be in the old shape"
        world.add("a")
        world.add("b")
        found = world.plain_left()
        assert len(found) >= len(PLAIN_BEFORE), "the fixture must really hold the old plain values"
        yield world
    finally:
        h.close()


# ------------------------------------------------------------------ tests
def test_old_rows_are_sealed_and_read_back_as_before(old):
    report = old.start_up()
    assert report["labs"] is True and all(report[k] > 0 for k in (
        "records", "meds", "visit", "imaging", "insights", "watch", "advocacy", "library", "case"))
    assert set(old.pending().values()) == {0}
    for tag, (uid, ids, before) in old.accounts.items():
        assert new_answers(old.con, uid, ids) == before, f"account {tag} reads differently"
        assert len(before["visits"]) == len(VISIT_DATES) and len(before["facts"]) == len(LAB_ROWS)
    old.whole_rows_only()
    assert old.plain_left() == []          # the file AND the log written before the migration
    # row ids are the ones the rows always had
    uid, ids, _ = old.accounts["a"]
    assert {r[0] for r in old.con.execute("SELECT id FROM imaging_instances WHERE user_id=?", (uid,))} == \
        set(ids["instances"])
    # a derived series is still told apart, now by its own column
    derived = [r["id"] for r in old.con.execute(
        "SELECT id FROM imaging_series WHERE user_id=? AND derived=1", (uid,))]
    assert derived == [ids["series"][5]]
    # what an event points at: ids BALM minted stay plain, the trial number and
    # the paper's id are sealed and still found by the card that removes them
    refs = [(r["ref_id"], r["ref_enc"] is not None) for r in old.con.execute(
        "SELECT ref_id, ref_enc FROM timeline_events WHERE user_id=? ORDER BY id", (uid,))]
    assert refs == [(ref, False) if ref not in OUTSIDE_REFS else ("", True) for ref in EVENT_REFS]
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="NCT05550123") == 1
    assert timeline.remove(uid, card="visit", ref_type="visit", ref_id="r_00000000000000a1") == 2
    assert [e["ref_id"] for e in timeline.list(uid)] == ["0123456789abcdef", "pmid:31415926"]


def test_a_second_start_changes_nothing(old):
    old.start_up()
    before = old.tables()
    again = old.start_up()
    assert again == {"records": 0, "labs": False, "meds": 0, "visit": 0, "imaging": 0, "insights": 0,
                     "watch": 0, "advocacy": 0, "library": 0, "case": 0}
    assert old.tables() == before


def test_real_start_up_converts_before_any_job_runs(old, monkeypatch):
    seen = []
    real = jobs.start

    def witness(app):
        seen.append(dict(old.pending()))
        return real(app)

    monkeypatch.setattr(jobs, "start", witness)
    old.register_new()
    with TestClient(create_app(old.h.settings, lanes=list(LANES))):
        assert seen and set(seen[0].values()) == {0}
        uid, ids, before = old.accounts["a"]
        assert new_answers(old.con, uid, ids) == before


def test_between_migration_and_backfill_nothing_is_read_the_old_way(old):
    """Fail closed: with the new schema in place and the rows not converted
    yet, a read is an error. It is never answered from the plain column."""
    old.register_new()
    crypto_keys_before = old.con.execute("SELECT COUNT(*) FROM user_keys").fetchone()[0]
    # the lane steps only (core has converted the timeline by now)
    db.run_migrations(old.con)
    uid, ids, _ = old.accounts["a"]
    key = crypto.keyring.for_user(uid)
    with pytest.raises(atrest.SealedRowError):
        visit.Store(uid, old.con, key).list()
    with pytest.raises(atrest.SealedRowError):
        meds.Store(uid, old.con, key).list("all")
    with pytest.raises(atrest.SealedRowError):
        records.Store(uid, old.con, key).list()
    with pytest.raises(atrest.SealedRowError):
        labs.all_facts(old.con, key, uid)
    with pytest.raises(atrest.SealedRowError):
        imaging.list_studies(uid, key)
    with pytest.raises(atrest.SealedRowError):
        watch.Store(uid, old.con, key).list()
    with pytest.raises(atrest.SealedRowError):
        advocacy.Store(uid, old.con, key).list_requests()
    with pytest.raises(atrest.SealedRowError):
        library.Store(uid, old.con, key).list()
    with pytest.raises(atrest.SealedRowError):
        insights.Store(uid, old.con, key).latest_run()
    with pytest.raises(atrest.SealedRowError):
        case.Store(uid, old.con, key).links(ids["case"])
    # and an old row cannot be changed in place either
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError, match="visit_sealed_required"):
        old.con.execute("UPDATE visit_visits SET updated=? WHERE user_id=?", (NOW, uid))
    assert old.con.execute("SELECT COUNT(*) FROM user_keys").fetchone()[0] == crypto_keys_before


def test_a_disabled_account_is_converted_too(old):
    uid, ids, before = old.accounts["b"]
    old.con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    old.start_up()
    assert set(old.pending().values()) == {0}
    assert old.plain_left() == []
    old.con.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))   # the admin enables it again
    assert new_answers(old.con, uid, ids) == before


@pytest.mark.parametrize("how", ["no_key", "shredded"])
def test_a_row_whose_owner_has_no_key_stops_start_up_and_is_kept(old, how):
    uid, ids, _ = old.accounts["b"]
    if how == "no_key":
        old.con.execute("DELETE FROM user_keys WHERE user_id=?", (uid,))
    else:
        crypto.keyring.shred(uid)
    old.con.execute("DELETE FROM timeline_events WHERE user_id=?", (uid,))  # so core gets through
    before = old.tables()
    old.register_new()
    db.run_migrations(old.con)
    with pytest.raises(atrest.BackfillError, match="^visit_migration_failed$"):
        VISIT.on_startup()
    with pytest.raises(RuntimeError, match="^labs_migration_failed$"):
        LABS.on_startup()
    after = old.tables()
    for table in ("visit_visits", "labs_facts"):
        mine = lambda rows: [r for r in rows if uid in r]
        assert [r[:6] for r in mine(after[table])] == [r[:6] for r in mine(before[table])], \
            "the rows that could not be converted must be exactly as they were"
    assert not crypto.keyring.has_key(uid), "no key may be made for an account that had none"


def test_timeline_events_without_a_key_stop_the_core_migration(old):
    uid, ids, _ = old.accounts["b"]
    old.con.execute("DELETE FROM user_keys WHERE user_id=?", (uid,))
    before = [tuple(r) for r in old.con.execute("SELECT * FROM timeline_events ORDER BY id")]
    old.register_new()
    with pytest.raises(crypto.KeyShredded):
        db.run_migrations(old.con)
    rows = old.con.execute("SELECT id, user_id, card, kind, occurred_at, title_enc, ref_type, ref_id, created"
                           " FROM timeline_events ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == before, "all or nothing: no event was touched"
    assert old.con.execute("SELECT COUNT(*) FROM schema_migrations WHERE prefix='' AND version>=6"
                           ).fetchone()[0] == 0


def test_an_error_in_the_middle_leaves_whole_rows_and_the_next_start_finishes(old, monkeypatch):
    old.register_new()
    db.run_migrations(old.con)
    monkeypatch.setattr(atrest, "BATCH", 3)
    done = []

    def fail_at_eight(row):
        done.append(row["id"])
        if len(done) == 8:
            raise OSError("synthetic stop")

    monkeypatch.setattr(atrest, "_row_done", fail_at_eight)
    with pytest.raises(atrest.BackfillError, match="^imaging_migration_failed$"):
        IMAGING.on_startup()
    left = old.pending()
    # studies (6 rows, two batches of 3) are committed; the batch of series that
    # hit the error is rolled back as a whole
    assert left["imaging_studies"] == 0 and left["imaging_series"] == 12 and left["imaging_instances"] == 8
    old.whole_rows_only()
    monkeypatch.setattr(atrest, "_row_done", lambda row: None)
    report = {lane.id: lane.on_startup() for lane in LANES}
    assert report["imaging"] == 20, "only what was left is converted"
    assert set(old.pending().values()) == {0} and old.plain_left() == []
    for tag, (uid, ids, before) in old.accounts.items():
        assert new_answers(old.con, uid, ids) == before


_CHILD = textwrap.dedent("""
    import os, sys
    from balm.core import crypto, db
    from balm.lanes import atrest
    from balm.lanes.advocacy import LANE as ADVOCACY
    from balm.lanes.case import LANE as CASE
    from balm.lanes.imaging import LANE as IMAGING
    from balm.lanes.insights import LANE as INSIGHTS
    from balm.lanes.labs import LANE as LABS
    from balm.lanes.library import LANE as LIBRARY
    from balm.lanes.meds import LANE as MEDS
    from balm.lanes.records import LANE as RECORDS
    from balm.lanes.visit import LANE as VISIT
    from balm.lanes.watch import LANE as WATCH

    data_dir, key_file, where, limit = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
    count = [0]

    def die(*_):
        count[0] += 1
        if count[0] == limit:
            os._exit(9)          # no rollback, no close: the process is simply gone

    if where in ("core", "refs"):
        real = crypto.UserKey.seal
        ending = ":occurred" if where == "core" else ":ref"
        def seal(self, data, aad):
            if aad.startswith("timeline:") and aad.endswith(ending):
                die()
            return real(self, data, aad)
        crypto.UserKey.seal = seal
    else:
        atrest._row_done = die
        atrest.BATCH = 3
    crypto.configure(key_file)
    lanes = (RECORDS, LABS, MEDS, VISIT, IMAGING, INSIGHTS, WATCH, ADVOCACY, LIBRARY, CASE)
    for lane in lanes:
        db.register_migrations(lane.id, lane.migrations)
    db.open(os.path.join(data_dir, "balm.db"))
    for lane in lanes:
        lane.on_startup()
    os._exit(0)
""")


def _killed_start(world, where: str, limit: int) -> int:
    env = {**os.environ, "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-c", _CHILD, world.h.settings.data_dir,
                           world.h.settings.master_key_file, where, str(limit)],
                          env=env, cwd=str(REPO), capture_output=True, timeout=120).returncode


def test_a_process_killed_inside_the_core_migration_changes_nothing(old):
    before = [tuple(r) for r in old.con.execute(
        "SELECT id, user_id, occurred_at, title_enc, ref_id FROM timeline_events ORDER BY id")]
    assert _killed_start(old, "core", 4) == 9
    assert [tuple(r) for r in old.con.execute(
        "SELECT id, user_id, occurred_at, title_enc, ref_id FROM timeline_events ORDER BY id")] == before
    assert old.con.execute("SELECT COUNT(*) FROM timeline_events WHERE occurred_enc IS NOT NULL"
                           ).fetchone()[0] == 0
    assert old.con.execute("SELECT MAX(version) FROM schema_migrations WHERE prefix=''").fetchone()[0] == 5
    # killed again, further on: while the references from outside are being sealed
    assert _killed_start(old, "refs", 3) == 9
    assert old.con.execute("SELECT MAX(version) FROM schema_migrations WHERE prefix=''").fetchone()[0] == 7
    dates_left = old.con.execute(
        "SELECT COUNT(*) FROM timeline_events WHERE occurred_enc IS NULL").fetchone()[0]
    refs_sealed = old.con.execute(
        "SELECT COUNT(*) FROM timeline_events WHERE ref_enc IS NOT NULL").fetchone()[0]
    plain_refs = {r[0] for r in old.con.execute("SELECT ref_id FROM timeline_events")}
    assert dates_left == 0 and refs_sealed == 0 and OUTSIDE_REFS <= plain_refs, \
        "the dates were finished; of the references, all or none"
    old.start_up()
    assert set(old.pending().values()) == {0} and old.plain_left() == []
    for tag, (uid, ids, answers) in old.accounts.items():
        assert new_answers(old.con, uid, ids) == answers


def test_a_process_killed_inside_a_lane_backfill_leaves_whole_rows(old):
    assert _killed_start(old, "lanes", 11) == 9
    left = old.pending()
    assert left["timeline_events"] == 0, "the core step had finished"
    assert left["records_items"] == 12 - 9, "three batches of three were committed, the fourth died"
    assert left["visit_visits"] == 10 and left["imaging_instances"] == 8
    old.whole_rows_only()
    report = old.start_up()
    assert report["records"] == 3
    assert set(old.pending().values()) == {0} and old.plain_left() == []
    for tag, (uid, ids, answers) in old.accounts.items():
        assert new_answers(old.con, uid, ids) == answers
