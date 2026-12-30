"""A swarm run must not silently answer from record titles.

Three cases, each at the adapter, the engine and the API:
  none    no selected record yields content      -> the run fails, plainly
  some    some records yield content, some not   -> the run holds, the payload
          names the title-only records with why, and the referee is told
  all     every record yields content            -> nothing is flagged
The reason a record has no content is a code in the payload; the exception that
caused it is logged server-side (class and code location, never its text).
Synthetic data only.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import (SEED_CONTENT, agent_json, claim, content_lanes, create_run,  # noqa: E402
                          grader_json, plan_json, referee_json, script_rounds, script_simple,
                          seed_timeline, wait_run)

from balm.lanes.swarm import LANE  # noqa: E402
from balm.lanes.swarm.engine import run as R  # noqa: E402
from balm.lanes.swarm.engine import sheet as SH  # noqa: E402
from balm.lanes.swarm.engine import sources as S  # noqa: E402
from balm.lanes.swarm.engine.sources import RecordSummary  # noqa: E402
from balm.testing import FakeAI, FakeLit, make_harness  # noqa: E402

SECRET = "synthetic-secret: potassium 9.9 in /private/file-of-ada.pdf"
QUESTION = "Is the synthetic lung nodule stable compared to last year?"


def rec(i, card, kind, ref_type, ref_id, title="synthetic"):
    return RecordSummary(id=str(i), card=card, kind=kind, title=title,
                         occurred_at="2026-10-0%d" % (i % 9 + 1), ref_type=ref_type, ref_id=ref_id)


def lane(lane_id, export):
    return SimpleNamespace(id=lane_id, export=export)


def factory(lane_id):
    return SimpleNamespace(lane_id=lane_id)


def boom(ctx):
    raise RuntimeError(SECRET)


class StubSource:
    name = "stub"

    def __init__(self, records):
        self._records = {r.id: r for r in records}

    def fetch(self, user_id, ids):
        return [self._records[str(i)] for i in ids if str(i) in self._records]


# ------------------------------------------------------------------ adapter
def test_read_says_why_each_record_has_no_content(caplog):
    lanes = [
        lane("labs", boom),                                       # the export raises
        SimpleNamespace(id="visit", export=None),                 # a lane without a hook
        lane("meds", lambda ctx: {"medications.json": json.dumps(
            [{"id": "m1", "name": "Lisinopril", "dose": "10 mg"}]).encode()}),
        lane("records", lambda ctx: {"items.json": json.dumps(
            [{"id": "it_empty", "created": "2026-10-01"}]).encode()}),  # an item with nothing readable
    ]
    src = S.LaneContentSource(lanes, factory)
    records = [rec(1, "labs", "panel", "labs_report", "rep1"),
               rec(2, "visit", "visit", "visit", "v1"),
               rec(3, "genomics", "variant", "variant", "v77"),   # no such lane on this server
               rec(4, "meds", "start", "med", "m1"),
               rec(5, "meds", "start", "med", "m_deleted"),       # the export holds nothing for it
               rec(6, "records", "problem", "records_item", "it_empty")]
    with caplog.at_level(logging.ERROR, logger="balm.error"):
        blocks, missing = src.read(records)
    assert set(blocks) == {"4"} and "Lisinopril" in blocks["4"]
    assert missing == {"1": "lane_error", "2": "no_export", "3": "no_export",
                       "5": "no_match", "6": "empty"}
    assert set(missing.values()) <= set(S.NO_CONTENT_REASONS)
    assert src.blocks(records) == blocks, "blocks() is read() without the reasons"
    # the failure is logged: which lane, what kind of error, where — never its text
    lines = [r.getMessage() for r in caplog.records if r.name == "balm.error"]
    assert len(lines) == 2, "once for read(), once for blocks()"
    assert lines[0].startswith("swarm_content_read_failed lane=labs error=RuntimeError at=test_swarm_title_only.py:")
    assert lines[0].endswith(":boom")
    assert SECRET not in caplog.text and "potassium" not in caplog.text and "ada" not in caplog.text


def test_a_block_that_is_only_the_record_title_is_not_content():
    src = S.LaneContentSource([lane("records", lambda ctx: {"items.json": json.dumps(
        [{"id": "it1", "sha256": "abc", "created": "c"}]).encode()})], factory)
    blocks, missing = src.read([rec(1, "records", "problem", "records_item", "it1", "Asthma")])
    assert blocks == {} and missing == {"1": "empty"}


# ------------------------------------------------------------------- engine
def script_two_readers(ai):
    script_simple(ai, ("historian", "radiology"))


class Broken:
    name = "broken"

    def blocks(self, records):
        raise RuntimeError(SECRET)


def test_none_readable_fails_the_run_before_any_model_call(caplog):
    records = [rec(1, "imaging", "study", "study", "st_1", "MRI knee"),
               rec(2, "visit", "visit", "visit", "v1", "Hospital radiology: knee")]
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource(records)], content=Broken(),
                           is_allowed=lambda u, s: s != "literature")
    snapshots = []
    with caplog.at_level(logging.ERROR, logger="balm.error"), pytest.raises(R.ContentUnreadable) as err:
        runner.run("u1", "sr_x", QUESTION, ["1", "2"], on_agent_done=snapshots.append)
    assert str(err.value) == R.CONTENT_UNREADABLE == "record contents could not be read"
    assert isinstance(err.value, R.SwarmRunError), "the job stores it as the run's error and fails"
    assert ai.calls == [] and lit.calls == [], "no model or literature call was made"
    assert len(snapshots) == 1
    snap = snapshots[0]
    assert snap["content"] == {"records": 2, "with_content": 0, "chars": 0,
                               "title_only": [{"id": "1", "reason": "lane_error"},
                                              {"id": "2", "reason": "lane_error"}]}
    assert snap["synthesis"] is None and snap["roster"] == [] and snap["claims"] == []
    assert SECRET not in json.dumps(snap), "the exception's text never reaches the payload"
    logged = [r.getMessage() for r in caplog.records if r.name == "balm.error"]
    assert logged == ["swarm_content_read_failed lane=content-source error=RuntimeError "
                      f"at=test_swarm_title_only.py:{Broken.blocks.__code__.co_firstlineno + 1}:blocks"]
    assert SECRET not in caplog.text


def test_none_readable_through_the_lane_source_carries_each_reason():
    records = [rec(1, "labs", "panel", "labs_report", "rep1"),
               rec(2, "visit", "visit", "visit", "v_deleted"),
               rec(3, "genomics", "variant", "variant", "v77")]
    src = S.LaneContentSource([lane("labs", boom), lane("visit", lambda ctx: {"visits.json": b"[]"})], factory)
    ai = FakeAI()
    runner = R.SwarmRunner(ai=ai, lit=FakeLit(), sources=[StubSource(records)], content=src)
    snapshots = []
    with pytest.raises(R.ContentUnreadable):
        runner.run("u1", "sr_x", QUESTION, ["1", "2", "3"], on_agent_done=snapshots.append)
    assert snapshots[0]["content"]["title_only"] == [
        {"id": "1", "reason": "lane_error"}, {"id": "2", "reason": "no_match"}, {"id": "3", "reason": "no_export"}]
    assert ai.calls == []


def test_some_readable_holds_names_the_title_only_records_and_tells_the_referee():
    records = [rec(1, "imaging", "study", "study", "st_1", "CT chest"),
               rec(2, "visit", "visit", "visit", "v_gone", "Hospital radiology: knee pain"),
               rec(3, "labs", "panel", "labs_report", "rep1", "CMP panel")]
    src = S.LaneContentSource([
        lane("imaging", lambda ctx: {"imaging/st_1/study.json": json.dumps(
            {"id": "st_1", "report_text": "IMAGING-CONTENT stable 6 mm nodule"}).encode()}),
        lane("visit", lambda ctx: {"visits.json": b"[]"}),       # the visit was deleted
        lane("labs", boom)], factory)
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource(records)], content=src,
                           is_allowed=lambda u, s: s != "literature")
    script_two_readers(ai)
    payload = runner.run("u1", "sr_x", QUESTION, ["1", "2", "3"])
    assert payload["synthesis"] is not None, "one readable record is enough to answer"
    content = payload["content"]
    assert (content["records"], content["with_content"]) == (3, 1)
    assert content["title_only"] == [{"id": "2", "reason": "no_match"}, {"id": "3", "reason": "lane_error"}]
    assert SECRET not in json.dumps(payload)
    by_purpose = {c["purpose"]: c["messages"][1]["content"] for c in ai.calls if c["method"] == "chat"}
    referee = by_purpose["swarm.referee"]
    assert "1 of 3 records had decrypted content" in referee
    assert "Records BALM could read by TITLE ONLY" in referee
    assert 'record 2 "Hospital radiology: knee pain" (nothing is stored behind this timeline entry any more)' in referee
    assert 'record 3 "CMP panel" (BALM hit a problem opening it)' in referee
    assert "say so plainly in the synthesis and name these records under gaps" in referee
    assert "record 1 \"" not in referee.split("TITLE ONLY")[1].split("Kept claims")[0], "the readable record is not listed"
    # the seats are told the same, so a record BALM could not read is not reported as missing
    for purpose in ("swarm.agent.historian", "swarm.respond.historian", "swarm.integrate", "swarm.advocate",
                    "swarm.check", "swarm.critique.skeptic", "swarm.critique.grader"):
        prompt = by_purpose[purpose]
        assert "IMAGING-CONTENT" in prompt
        assert "Records BALM could read by TITLE ONLY" in prompt and "not evidence that a record is empty, missing" in prompt
    assert SECRET not in "\n".join(by_purpose.values())


def test_all_readable_flags_nothing_and_adds_nothing_to_the_prompts():
    records = [rec(1, "imaging", "study", "study", "st_1", "CT chest")]
    src = S.LaneContentSource([lane("imaging", lambda ctx: {"imaging/st_1/study.json": json.dumps(
        {"id": "st_1", "report_text": "IMAGING-CONTENT"}).encode()})], factory)
    ai = FakeAI()
    runner = R.SwarmRunner(ai=ai, lit=FakeLit(), sources=[StubSource(records)], content=src,
                           is_allowed=lambda u, s: s != "literature")
    script_two_readers(ai)
    payload = runner.run("u1", "sr_x", QUESTION, ["1"])
    assert payload["content"]["title_only"] == [] and payload["content"]["with_content"] == 1
    assert not any("TITLE ONLY" in c["messages"][1]["content"] for c in ai.calls if c["method"] == "chat")


def test_a_source_that_only_knows_blocks_still_gets_a_reason_per_record():
    class BlocksOnly:
        name = "blocks-only"

        def blocks(self, records):
            return {"1": "record 1 CONTENT"}
    records = [rec(1, "imaging", "study", "study", "st_1"), rec(2, "labs", "panel", "labs_report", "rep1")]
    blocks = R.SwarmRunner(ai=FakeAI(), lit=FakeLit(), content=BlocksOnly())._content_blocks(records)
    assert dict(blocks) == {"1": "record 1 CONTENT"}
    assert blocks.title_only == [{"id": "2", "reason": "no_match"}]


def test_a_reason_the_engine_does_not_know_is_never_stored():
    class Chatty:
        name = "chatty"

        def read(self, records):
            return {}, {"1": SECRET}
    blocks = R.SwarmRunner(ai=FakeAI(), lit=FakeLit(), content=Chatty())._content_blocks(
        [rec(1, "imaging", "study", "study", "st_1")])
    assert blocks.title_only == [{"id": "1", "reason": "no_match"}]


def test_the_job_never_runs_without_a_content_source():
    """No app, no lanes or no such user: the stand-in source reports every record
    as unreadable, so the run fails instead of answering from titles."""
    records = [rec(1, "imaging", "study", "study", "st_1")]
    blocks, missing = R.NoContentSource().read(records)
    assert blocks == {} and missing == {"1": "no_export"}
    runner = R.SwarmRunner(ai=FakeAI(), lit=FakeLit(), sources=[StubSource(records)], content=R.NoContentSource())
    with pytest.raises(R.ContentUnreadable):
        runner.run("u1", "sr_x", QUESTION, ["1"])


def test_title_only_note_is_empty_without_rows_and_ignores_unknown_ids():
    records = [rec(1, "imaging", "study", "study", "st_1", "CT chest")]
    assert R.title_only_note(records, []) == "" and R.title_only_note(records, None) == ""
    assert R.title_only_note(records, [{"id": "99", "reason": "no_match"}]) == ""
    note = R.title_only_note(records, [{"id": "1", "reason": "not-a-reason"}])
    assert 'record 1 "CT chest" (nothing is stored behind this timeline entry any more)' in note


# ---------------------------------------------------------------------- API
def test_api_none_readable_run_fails_with_the_plain_reason(bare_harness):
    """Observed 2026-11-09: 5 records, `with_content: 0`, a normal-looking answer."""
    harness = bare_harness
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 2)
    harness.fake_ai.add_script(referee_json("An answer that must not be presented."))
    r = create_run(ac, QUESTION, ids)
    assert r.status_code == 201, r.text
    run_id = r.json()["data"]["run_id"]
    d = wait_run(ac, run_id)
    assert d["status"] == "failed" and d["error"] == "record contents could not be read"
    assert d["synthesis"] is None and d["claims"] == [] and d["roster"] == []
    assert d["content"] == {"records": 2, "with_content": 0, "chars": 0,
                            "title_only": [{"id": str(ids[0]), "reason": "no_export"},
                                           {"id": str(ids[1]), "reason": "no_export"}]}
    assert d["job"]["status"] == "failed"
    assert harness.fake_ai.calls == [], "no model was asked anything"
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 409
    assert ac.get(f"/api/swarm/runs/{run_id}/export").status_code == 409
    listed = [x for x in ac.get("/api/swarm/runs").json()["data"]["runs"] if x["id"] == run_id][0]
    assert listed["status"] == "failed" and listed["error"] == "record contents could not be read"
    harness.fake_ai.script.clear()


def test_api_lane_error_is_logged_and_never_reaches_the_person(caplog):
    from balm.core.lanes import Lane
    broken = [Lane(id=card, title=card, card=None, routes=[], export=boom) for card in ("imaging", "labs")]
    harness = make_harness(lanes=[LANE, *broken])
    try:
        ac = harness.login()
        ids = seed_timeline(ac.user["id"], 2)
        with caplog.at_level(logging.ERROR, logger="balm.error"):
            run_id = create_run(ac, QUESTION, ids).json()["data"]["run_id"]
            d = wait_run(ac, run_id)
        assert d["status"] == "failed" and d["error"] == "record contents could not be read"
        assert [row["reason"] for row in d["content"]["title_only"]] == ["lane_error", "lane_error"]
        assert SECRET not in json.dumps(d) and "RuntimeError" not in json.dumps(d)
        logged = [r.getMessage() for r in caplog.records if r.name == "balm.error"]
        assert sorted(line.split(" at=")[0] for line in logged) == [
            "swarm_content_read_failed lane=imaging error=RuntimeError",
            "swarm_content_read_failed lane=labs error=RuntimeError"]
        assert SECRET not in caplog.text
    finally:
        harness.close()


def test_api_some_readable_run_holds_and_the_sheet_names_the_title_only_record():
    lanes = content_lanes({"imaging": SEED_CONTENT["imaging"]})  # nothing stands behind the lab panel
    harness = make_harness(lanes=[LANE, *lanes])
    try:
        ac = harness.login()
        ids = seed_timeline(ac.user["id"], 2)
        script_rounds(harness.fake_ai, ids[0])
        run_id = create_run(ac, QUESTION, ids).json()["data"]["run_id"]
        d = wait_run(ac, run_id)
        assert d["status"] == "held" and d["synthesis"] is not None
        assert (d["content"]["records"], d["content"]["with_content"]) == (2, 1)
        assert d["content"]["title_only"] == [{"id": str(ids[1]), "reason": "no_export"}]
        referee = [c for c in harness.fake_ai.calls if c.get("purpose") == "swarm.referee"][0]["messages"][1]["content"]
        assert f'record {ids[1]} "CMP panel — synthetic values" (this kind of record cannot be opened for a review)' in referee
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
        text = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
        line = ('1 of the 2 entries chosen was not read by this review: "CMP panel — synthetic values" (3 October 2026): '
                "this kind of entry cannot be opened for a review. It is in the person's account; this answer does not "
                "rest on it.")
        assert line in text and text.index(line) < text.index("APPENDIX"), "said before the appendix"
        html = ac.get(f"/api/swarm/runs/{run_id}/export?format=html").text
        assert "was not read by this review" in html and "CMP panel" in html
    finally:
        harness.close()


def test_api_all_readable_run_flags_nothing(harness):
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 2)
    script_rounds(harness.fake_ai, ids[0])
    d = wait_run(ac, create_run(ac, QUESTION, ids).json()["data"]["run_id"])
    assert d["status"] == "held"
    assert (d["content"]["records"], d["content"]["with_content"], d["content"]["title_only"]) == (2, 2, [])
    assert SH.title_only_line(d) == ""
    assert "Title only" not in SH.build_sheet_text({**d, "released_at": "2026-11-09T00:00:00Z"})


def test_sheet_line_is_safe_on_runs_stored_before_the_reasons_existed():
    assert SH.title_only_line({"content": {"records": 2, "with_content": 0, "chars": 0}}) == ""
    assert SH.title_only_line({}) == "" and SH.title_only_line({"content": "junk"}) == ""
    assert SH.title_only_line({"content": {"title_only": ["junk", None]}}) == ""
    line = SH.title_only_line({"records": [{"id": "7", "title": "MRI  knee\nright"}],
                               "content": {"records": 1, "title_only": [{"id": "7", "reason": "no_match"}]}})
    assert line.startswith("1 of the 1 entry chosen was not read by this review") and '"MRI knee right"' in line
    assert "record:7" not in line
