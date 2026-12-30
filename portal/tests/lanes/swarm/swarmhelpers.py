"""V-SWARM shared helpers (synthetic data only).

ERRATA E26: a run is plan -> read -> deliberate -> check and grade -> write up.
The calls of one round are made at the same time, so a scripted reply names the
call it is for (FakeAI `purpose`): the order of the script does not matter
inside a round. In call order a run is:

  swarm.plan
  swarm.agent.<reader>            one per reader (several per reader when its records are long)
  swarm.integrate                 the first table of explanations and the issues
  swarm.respond.<reader>, swarm.advocate          round 1 of the deliberation
  swarm.integrate                 the table and the issues after round 1 (and so on per round)
  swarm.check (one call per dozen claims), swarm.critique.skeptic, swarm.critique.grader
  swarm.referee x referee_runs, then swarm.referee.final when there was more than one
"""
from __future__ import annotations

import json
import time

from balm.core import timeline as tl

# Seats the imaging+labs fixture (seed_timeline n=2) gets under the roster
# rules: historian (any record), imaging + lab readers, literature (consent);
# the integrator (any record), the advocate, the skeptic and the grader always.
# genetics sits out: no genomic record, no engine.
READERS = ("historian", "radiology", "labs", "literature")
PROCESS = ("integrator", "advocate")       # seated for every run with a record; they read no lane of their own
CRITICS = ("skeptic", "grader")
ROLES = READERS + CRITICS
SEATED = ("historian", "radiology", "labs", "integrator", "literature", "advocate", "skeptic", "grader")
REFEREE_RUNS = 3  # the default number of independent write-ups (BALM_SWARM_REFEREE_RUNS)

STABLE = "The lung nodule size appears stable across the studies"
ALTERNATIVE = "Different scanners at the two visits could account for a small apparent change"


def claim(text, cites, confidence=0.8, stance="support", **extra):
    out = {"text": text, "cites": cites, "confidence": confidence, "stance": stance}
    out.update(extra)
    return out


def agent_json(claims):
    return json.dumps({"claims": claims})


def plan_json(seats, gaps=("no imaging report text is on file yet",), note="synthetic plan", rounds=1,
              focus=("whether the nodule changed",)):
    """The planner's reply: the given reader roles plus the two process seats and
    both critics, each with a why, and the number of deliberation rounds."""
    return json.dumps({"seats": [{"role": r, "why": f"synthetic reason for {r}"}
                                 for r in list(seats) + list(PROCESS) + list(CRITICS)],
                       "gaps": list(gaps), "note": note, "rounds": rounds, "focus": list(focus)})


def table_json(leading="The nodule is unchanged", for_claims=(0,), issue=True, **extra):
    """The integrator's first reply: two rows (one leading) and one open issue."""
    return json.dumps({
        "claims": [],
        "differential": [
            {"explanation": leading, "standing": "leading", "for": "the reviewers read the size as stable",
             "for_claims": list(for_claims), "against": "", "against_claims": [],
             "confirm_or_exclude": "a report that measures the nodule on both studies", "urgency_if_true": "routine"},
            {"explanation": "The nodule changed a little", "standing": "possible", "for": "", "for_claims": [],
             "against": "no measurement shows it", "against_claims": [],
             "confirm_or_exclude": "the same", "urgency_if_true": "soon"}],
        "issues": ([{"title": "Is the size measured or estimated?",
                     "question": "Do the records give a measurement on both studies?",
                     "claims": list(for_claims), "seats": ["radiology"], "status": "open"}] if issue else []),
        "note": "synthetic first table", **extra})


def table_update_json(resolve=True, **extra):
    """The integrator after a round: one row updated, the issue settled (or left alone)."""
    return json.dumps({
        "claims": [],
        "differential": [{"id": "D2", "explanation": "The nodule changed a little", "standing": "unlikely",
                          "why": "every reader agreed the size reads as stable"}],
        "issues": ([{"id": "I1", "status": "resolved", "resolution": "the readers agree the report states it"}]
                   if resolve else []),
        "note": "synthetic update", **extra})


def response_json(to, rec_id, other, position="agree"):
    """One reader's deliberation reply: a response to claim `to` (another seat's)."""
    return json.dumps({"claims": [], "memo": "synthetic deliberation memo",
                       "responses": [{"to": to, "position": position,
                                      "text": STABLE + f" (agreed, responding to {other})",
                                      "cites": [f"record:{rec_id}"], "confidence": 0.7}],
                       "issues": [{"id": "I1", "position": "the report text states it", "cites": [f"record:{rec_id}"]}],
                       "changed_mind": []})


def advocate_json(rec_id, verdict="weak"):
    return json.dumps({"claims": [claim(ALTERNATIVE, [f"record:{rec_id}"], 0.4, "dissent", kind="inference")],
                       "alternative": "D2", "case": "Synthetic case for the alternative.",
                       "unexplained": [], "decider": "a measured comparison", "verdict": verdict})


def checks_json(n, verdict="supported"):
    """The check of claims 0..n-1 against the record text (one reply serves any batch of them)."""
    return json.dumps({"checks": [{"claim": i, "verdict": verdict, "record_says": "synthetic record words",
                                   "note": "synthetic check"} for i in range(n)]})


def grader_json(n, grade="moderate"):
    return json.dumps({"grades": [{"claim": i, "grade": grade, "note": "synthetic grade"}
                                  for i in range(n)],
                       "overall": "synthetic grading"})


def referee_json(text="Synthetic synthesis: reviewers broadly agree.",
                 points=("size stable",), questions=("same scanner?",),
                 gaps=("a recent imaging report would settle the size question",),
                 follow_up=None, leading="D1", urgency="routine",
                 seek_care="Raise it at your next planned appointment.", **extra):
    return json.dumps({"synthesis": text, "points": list(points),
                       "open_questions": list(questions), "gaps": list(gaps),
                       "follow_up": follow_up, "leading": leading, "urgency": urgency,
                       "seek_care": seek_care, **extra})


def seed_timeline(uid, n=2):
    """Emit synthetic timeline events; returns their ids (newest last)."""
    titles = [
        ("imaging", "study", "CT chest — synthetic nodule follow-up",
         "2026-10-01", "imaging_study", "st_1"),
        ("labs", "panel", "CMP panel — synthetic values", "2026-10-03",
         "labs_panel", "lp_1"),
        ("genomics", "variant", "BRCA1 synthetic variant note", "2026-09-20",
         "variant", "v_77"),
    ]
    ids = []
    for card, kind, title, when, rt, rid in titles[:n]:
        ids.append(tl.emit(uid, card=card, kind=kind, occurred_at=when,
                           title=title, ref_type=rt, ref_id=rid))
    return ids


# What stands behind the seed_timeline() events: one synthetic item per record,
# exported the way a lane's ERRATA E1 hook exports it. A run whose records have
# nothing behind them does not present an answer (it fails), so the API harness
# carries these stand-in lanes beside the swarm lane (conftest.harness).
SEED_CONTENT = {
    "imaging": {"imaging/st_1/study.json": {
        "id": "st_1", "modality": "CT", "body_part": "CHEST",
        "report_text": "Synthetic report: 6 mm nodule, unchanged from the prior study."}},
    "labs": {"labs.json": {"reports": [
        {"id": "lp_1", "panel": "CMP", "note": "Synthetic panel: every value inside its range."}]}},
    "genomics": {"variants.json": [
        {"id": "v_77", "gene": "BRCA1", "note": "Synthetic variant note: uncertain significance."}]},
}


def content_lanes(content=None, calls=None):
    """Core Lane objects with an export hook only (no routes, no card, no tables)."""
    from balm.core.lanes import Lane

    def lane(card, files):
        def export(rc):
            if calls is not None:
                calls.append(card)
            return {path: json.dumps(doc).encode() for path, doc in files.items()}
        return Lane(id=card, title=f"Synthetic {card}", card=None, routes=[], export=export)

    return [lane(card, files) for card, files in (content or SEED_CONTENT).items()]


def script_rounds(fake_ai, rec_id, *, readers=READERS, lit=True, skeptic_dissent=True,
                  extra_literature_bad_pmid=True, respond=True, grades=True,
                  referee=None, follow_up_reply=None, referee_final=None, plan=None,
                  rounds=1, referee_runs=REFEREE_RUNS, advocate=True, table=None, table_update=None,
                  checks=True):
    """Script every model reply of one run, each for the call it belongs to.

    Fixture math for the default (imaging+labs) run, asserted by the API tests:
      - read:      hist/rad/labs each: 1 cited + 1 uncited + 1 foreign; literature:
                   1 good pmid (+1 bad pmid when extra_literature_bad_pmid)
      - integrate: the first table (2 rows, 1 issue), no claims of its own
      - round 1:   every reader: 1 cited response to another seat's claim, and a
                   position on the issue; the advocate: 1 cited dissenting claim
      - integrate: 1 row updated, the issue resolved
      - check:     every claim against the record text (one call here: nine claims)
      - skeptic:   1 cited dissent + 1 uncited; grader: a grade for every claim
      - referee:   `referee_runs` identical write-ups, then the final answer
      - kept claims: 4 (read) + 4 (responses) + 1 (advocate) + 1 (skeptic) = 10
      - dropped uncited: 4 (hist/rad/labs + skeptic); dropped foreign: 4
      - big group: 4 support agents + skeptic dissent -> disagreement 0.2
    `rounds` deliberation rounds are scripted (each: responses, then an update)."""
    readers = [r for r in readers if lit or r != "literature"]
    # E16: the planner picks exactly these readers (dropping any other eligible seat);
    # plan=False leaves the planner reply to the caller.
    if plan is not False:
        fake_ai.add_script(plan if plan is not None else plan_json(readers, rounds=rounds if respond else 0),
                           purpose="swarm.plan")
    kept = 0
    for role in readers:
        if role == "literature":
            cl = [claim(f"{STABLE[:-12]} studies in record {rec_id}",
                        [f"record:{rec_id}", "pmid:00000001"])]
            if extra_literature_bad_pmid:
                cl.append(claim("Bad pmid citation never searched", ["pmid:99999999"], 0.6))
        else:
            cl = [
                claim(STABLE + f" (reviewed by {role})", [f"record:{rec_id}"], 0.8, kind="observation"),
                claim(f"Uncited {role} assertion with no evidence", [], 0.5),
                claim(f"{role} claim citing a record not in this run", ["record:999999"], 0.9),
            ]
        fake_ai.add_script(json.dumps({"claims": cl, "memo": f"synthetic memo of the {role}",
                                       "could_not_determine": [f"what the {role} could not see"]}),
                           purpose=f"swarm.agent.{role}")
        kept += 1
    fake_ai.add_script(table if table is not None else table_json(), purpose="swarm.integrate")
    if respond:
        for k in range(1, rounds + 1):
            for i, role in enumerate(readers):
                other = next(r for r in readers if r != role) if len(readers) > 1 else ""
                to = readers.index(other) if other else 0
                fake_ai.add_script(response_json(to, rec_id, other or "nobody"), purpose=f"swarm.respond.{role}")
                kept += 1 if other else 0
            if k == 1 and advocate:
                fake_ai.add_script(advocate_json(rec_id), purpose="swarm.advocate")
                kept += 1
            fake_ai.add_script(table_update if table_update is not None else table_update_json(),
                               purpose="swarm.integrate")
    cl = [claim("The lung nodule size stability is not established by these studies",
                [f"record:{rec_id}"], 0.55, "dissent" if skeptic_dissent else "support",
                about=readers[0] if readers else ""),
          claim("Totally uncited skeptic assertion", [], 0.4)]
    if checks:
        fake_ai.add_script(checks_json(kept), purpose="swarm.check")
    fake_ai.add_script(agent_json(cl), purpose="swarm.critique.skeptic")
    kept += 1
    fake_ai.add_script(grader_json(kept) if grades else json.dumps({"grades": "nope"}),
                       purpose="swarm.critique.grader")
    # the two rows of the default table compared in both orders (the leading row both times), and the
    # integrator's read of a record nobody cited; a run without them leaves these replies unused
    for prefer in ("A", "B"):
        fake_ai.add_script(json.dumps({"prefer": prefer, "why": "the report says stable", "decisive": [0]}),
                           purpose="swarm.tournament")
    fake_ai.add_script(json.dumps({"claims": [], "memo": "Nothing in it bears on the question."}), purpose="swarm.sweep")
    for _ in range(referee_runs):
        fake_ai.add_script(referee if referee is not None else referee_json(), purpose="swarm.referee")
    if follow_up_reply is not None:
        seat = json.loads(referee)["follow_up"]["seat"] if referee is not None else readers[0]
        fake_ai.add_script(follow_up_reply, purpose=f"swarm.follow_up.{seat}")
    if referee_runs > 1 or follow_up_reply is not None:
        fake_ai.add_script(referee_final if referee_final is not None else referee_json(
            "Synthetic final synthesis after the follow-up." if follow_up_reply is not None else
            "Synthetic synthesis: reviewers broadly agree."), purpose="swarm.referee.final")
    return kept


def script_simple(fake_ai, readers, rec_id="1", *, rounds=1, referee_runs=REFEREE_RUNS, referee=None,
                  plan=None, cites=None):
    """One plain run for tests about something else: every reader makes one
    cited claim and answers another seat in each round, the advocate argues
    once, the skeptic dissents once, the grader grades, the referee writes.
    `cites(role)` gives a reader's cites (default: the record; the scout adds
    the fixture's first paper). -> the number of kept claims."""
    readers = list(readers)

    def cited(role):
        if cites is not None:
            return cites(role)
        return [f"record:{rec_id}", "pmid:00000001"] if role == "literature" else [f"record:{rec_id}"]

    fake_ai.add_script(plan if plan is not None else plan_json(readers, rounds=rounds), purpose="swarm.plan")
    for role in readers:
        fake_ai.add_script(json.dumps({"claims": [claim(f"{role} says", cited(role), 0.6)],
                                       "memo": f"synthetic memo of the {role}", "could_not_determine": []}),
                           purpose=f"swarm.agent.{role}")
    kept = len(readers)
    fake_ai.add_script(table_json(), purpose="swarm.integrate")
    for k in range(1, rounds + 1):
        for role in readers:
            other = next((r for r in readers if r != role), "")
            if other:
                fake_ai.add_script(json.dumps({"claims": [], "responses": [
                    {"to": readers.index(other), "position": "agree", "text": f"{role} agrees",
                     "cites": [f"record:{rec_id}"]}]}), purpose=f"swarm.respond.{role}")
                kept += 1
        if k == 1:
            fake_ai.add_script(advocate_json(rec_id), purpose="swarm.advocate")
            kept += 1
        fake_ai.add_script(table_update_json(), purpose="swarm.integrate")
    fake_ai.add_script(checks_json(kept), purpose="swarm.check")
    fake_ai.add_script(agent_json([claim("skeptic doubts", [f"record:{rec_id}"], 0.5, "dissent")]),
                       purpose="swarm.critique.skeptic")
    kept += 1
    fake_ai.add_script(grader_json(kept), purpose="swarm.critique.grader")
    for _ in range(referee_runs):
        fake_ai.add_script(referee if referee is not None else referee_json(), purpose="swarm.referee")
    if referee_runs > 1:
        fake_ai.add_script(referee if referee is not None else referee_json(), purpose="swarm.referee.final")
    return kept


# Backward-compatible name used across the API tests.
script_full_run = script_rounds


def create_run(ac, question, record_ids, **kw):
    return ac.post("/api/swarm/runs", json={
        "question": question, "records": [str(r) for r in record_ids]}, **kw)


def wait_run(ac, run_id, timeout=15.0):
    """Poll the detail endpoint until the run leaves 'running'."""
    deadline = time.monotonic() + timeout
    d = None
    while time.monotonic() < deadline:
        d = ac.get(f"/api/swarm/runs/{run_id}").json()["data"]
        if d["status"] != "running":
            return d
        time.sleep(0.1)
    return d


def run_full(ac, fake_ai, *, question="Is the synthetic lung nodule stable "
             "compared to last year?", n_records=2, **script_kw):
    """Seed a fresh user's timeline, script one conversation, create + wait."""
    uid = ac.user["id"]
    recs = seed_timeline(uid, n_records)
    script_rounds(fake_ai, recs[0], **script_kw)
    r = create_run(ac, question, recs)
    assert r.status_code == 201, r.text
    run_id = r.json()["data"]["run_id"]
    return run_id, wait_run(ac, run_id)
