"""A card added to the server after a home layout or an offering was saved.

A saved layout and a saved offering list only the ticked cards. Before this
rule a card added later was in neither list, so it stayed hidden from every
account that had saved a layout, and from every account on a server whose
admin had saved an offering, until someone ticked it (the Advocacy card on a
server upgraded from release prod-20261110).

The rule (balm.core.home.admit_new_cards, run at startup): a card this
database has not been started with before is appended to every saved layout
and to a saved offering, once. After that, leaving it out is a choice and is
kept. A card with a place of its own (home.NEW_CARD_PLACE: Ask goes straight
after Swarm review) is put there instead of last. "Restart" below is a real one: a new application on the same data
directory with one more lane, lifespan and all.

Synthetic lanes only.
"""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from balm import lanes as real_lanes
from balm.core import db as db_mod
from balm.core import home
from balm.core.lanes import CardSpec, Lane
from balm.core.web import create_app
from balm.testing import make_harness

from util_lane import good_summary

# What release prod-20261110 had. The list in the code is history and is never
# added to: the next card is found by the register, not by an edit there.
RELEASED_BEFORE_THE_REGISTER = (
    "imaging", "labs", "genomics", "swarm", "timeline", "account", "meds",
    "library", "case", "visit", "interview", "records", "trials", "watch",
    "proof", "insights", "careteam",
)


def card_lane(kind: str) -> Lane:
    return Lane(id=kind, title=kind.title(), routes=[],
                card=CardSpec(kind=kind, title=f"{kind.title()} card", summary=good_summary))


def start(kinds) -> object:
    return make_harness(lanes=[card_lane(k) for k in kinds])


def restart(h, lanes) -> None:
    """Stop the application and start a new one on the same data directory."""
    h.client.__exit__(None, None, None)
    h.app = create_app(h.settings, lanes=list(lanes))
    h.app.state.ai, h.app.state.lit = h.fake_ai, h.fake_lit
    h.client = TestClient(h.app)
    h.client.__enter__()


def restart_with(h, kinds) -> None:
    restart(h, [card_lane(k) for k in kinds])


def again(h, ac):
    """The same person, signed in to the restarted application."""
    return h.login(ac.user["role"], email=ac.user["email"])


def home_kinds(ac) -> list[str]:
    r = ac.get("/api/home/cards")
    assert r.status_code == 200, r.text
    return [c["kind"] for c in r.json()["data"]["cards"]]


def catalog(ac) -> list[str]:
    return ac.get("/api/home/catalog").json()["data"]["offered"]


def save_layout(ac, kinds) -> None:
    r = ac.put("/api/home/layout", json={"kinds": kinds})
    assert r.status_code == 200, r.text


def save_offering(admin, kinds) -> None:
    r = admin.put("/api/admin/cards", json={"offered": kinds})
    assert r.status_code == 200, r.text


def config(key: str):
    row = db_mod.get_db().execute("SELECT value_json FROM app_config WHERE key=?", (key,)).fetchone()
    return None if row is None else json.loads(row["value_json"])


def stored_layout(ac):
    row = db_mod.get_db().execute("SELECT kinds_json FROM home_layout WHERE user_id=?",
                                  (ac.user["id"],)).fetchone()
    return None if row is None else json.loads(row["kinds_json"])


@pytest.fixture
def h3():
    h = start(["alpha", "beta", "gamma"])
    yield h
    h.close()


# ------------------------------------------------------------- saved layouts
def test_a_card_added_after_a_layout_was_saved_is_on_that_home_at_the_end(h3):
    arranged, untouched = h3.login(), h3.login()
    save_layout(arranged, ["gamma", "alpha"])          # beta: hidden by this person
    assert home_kinds(arranged) == ["gamma", "alpha"]

    restart_with(h3, ["alpha", "beta", "gamma", "delta"])
    arranged, untouched = again(h3, arranged), again(h3, untouched)
    assert home_kinds(arranged) == ["gamma", "alpha", "delta"], \
        "the new card is there, after the person's own order; the card they hid is still hidden"
    assert stored_layout(arranged) == ["gamma", "alpha", "delta"]
    assert home_kinds(untouched) == ["alpha", "beta", "gamma", "delta"] and stored_layout(untouched) is None
    assert catalog(arranged) == ["alpha", "beta", "gamma", "delta"]


def test_hiding_the_new_card_is_kept_and_the_next_new_card_still_appears(h3):
    ac = h3.login()
    save_layout(ac, ["gamma", "alpha"])
    restart_with(h3, ["alpha", "beta", "gamma", "delta"])
    ac = again(h3, ac)
    save_layout(ac, ["alpha", "gamma"])                # delta was on the sheet and is unticked

    restart_with(h3, ["alpha", "beta", "gamma", "delta"])   # a plain restart: nothing is new
    ac = again(h3, ac)
    assert home_kinds(ac) == ["alpha", "gamma"], "a card is put on a home once, not at every start"

    restart_with(h3, ["alpha", "beta", "gamma", "delta", "epsilon"])
    ac = again(h3, ac)
    assert home_kinds(ac) == ["alpha", "gamma", "epsilon"], "not a one-off: the card after that one appears too"
    assert config("cards_known")[-5:] == ["alpha", "beta", "gamma", "delta", "epsilon"]


def test_a_card_that_went_away_and_came_back_is_not_new(h3):
    ac = h3.login()
    save_layout(ac, ["alpha"])
    restart_with(h3, ["alpha", "gamma"])               # beta is not installed for a while
    restart_with(h3, ["alpha", "beta", "gamma"])
    assert home_kinds(again(h3, ac)) == ["alpha"], "beta was hidden by this person; coming back does not undo that"


def test_two_new_cards_at_once_and_a_layout_that_already_has_one():
    h = start(["alpha"])
    try:
        ac = h.login()
        save_layout(ac, ["alpha"])
        with db_mod.tx() as con:   # e.g. a database restored into a build that has the card
            con.execute("UPDATE home_layout SET kinds_json=? WHERE user_id=?",
                        (json.dumps(["delta", "alpha"]), ac.user["id"]))
        restart_with(h, ["alpha", "gamma", "delta"])
        assert stored_layout(ac) == ["delta", "alpha", "gamma"], "appended once, in the server's order, never twice"
    finally:
        h.close()


def test_a_full_home_is_left_alone():
    kinds = [f"card{i:02d}" for i in range(home.MAX_LAYOUT)]
    h = start(kinds)
    try:
        ac = h.login()
        save_layout(ac, kinds)
        restart_with(h, kinds + ["extra"])
        ac = again(h, ac)
        assert stored_layout(ac) == kinds and home_kinds(ac) == kinds
        assert "extra" in catalog(ac), "it is offered, so it is on the Arrange sheet to be swapped in"
    finally:
        h.close()


# ----------------------------------------------------------- saved offerings
def test_a_card_added_after_an_offering_was_saved_is_offered_unless_an_admin_switched_it_off():
    h = start(["alpha", "beta"])
    try:
        admin, member = h.login("admin"), h.login()
        save_offering(admin, ["alpha"])                # beta: switched off by the admin
        assert home_kinds(member) == ["alpha"]

        restart_with(h, ["alpha", "beta", "gamma"])
        admin, member = again(h, admin), again(h, member)
        sheet = admin.get("/api/admin/cards").json()["data"]
        assert sheet == {"offered": ["alpha", "gamma"], "installed": ["alpha", "beta", "gamma"]}, \
            "the new card is offered; the one the admin switched off stays off; the sheet lists all three"
        assert home_kinds(member) == ["alpha", "gamma"] and catalog(member) == ["alpha", "gamma"]

        save_offering(admin, ["alpha"])                # gamma was on the sheet: now switched off
        restart_with(h, ["alpha", "beta", "gamma", "delta"])
        admin, member = again(h, admin), again(h, member)
        assert admin.get("/api/admin/cards").json()["data"]["offered"] == ["alpha", "delta"], \
            "switching the new card off is kept, and the next new card is still offered"
        assert home_kinds(member) == ["alpha", "delta"]
    finally:
        h.close()


def test_a_new_card_reaches_a_saved_home_when_the_admin_offers_it_later():
    h = start(["alpha", "beta"])
    try:
        admin, member = h.login("admin"), h.login()
        save_layout(member, ["beta", "alpha"])
        restart_with(h, ["alpha", "beta", "gamma"])
        admin, member = again(h, admin), again(h, member)
        save_offering(admin, ["alpha", "beta"])        # the admin holds the new card back
        assert home_kinds(member) == ["beta", "alpha"] and stored_layout(member) == ["beta", "alpha", "gamma"]
        save_offering(admin, ["alpha", "beta", "gamma"])
        assert home_kinds(member) == ["beta", "alpha", "gamma"]
    finally:
        h.close()


# ------------------------------------------ a database from before the register
def test_a_database_from_before_the_register_gets_the_cards_added_since():
    """The upgrade of a prod-20261110 server: layouts and an offering saved
    while the server had the seventeen cards of that release and no register."""
    h = start(["labs", "meds", "imaging"])
    try:
        admin, member, default = h.login("admin"), h.login(), h.login()
        save_offering(admin, ["labs", "meds"])         # imaging: switched off by the admin
        save_layout(member, ["meds"])                  # labs: hidden by this person
        with db_mod.tx() as con:
            con.execute("DELETE FROM app_config WHERE key='cards_known'")

        restart_with(h, ["labs", "meds", "imaging", "advocacy", "nextcard"])
        admin, member, default = again(h, admin), again(h, member), again(h, default)
        assert admin.get("/api/admin/cards").json()["data"]["offered"] == ["labs", "meds", "advocacy", "nextcard"]
        assert home_kinds(member) == ["meds", "advocacy", "nextcard"]
        assert home_kinds(default) == ["labs", "meds", "advocacy", "nextcard"]
        assert config("cards_known") == [*RELEASED_BEFORE_THE_REGISTER, "advocacy", "nextcard"]
    finally:
        h.close()


def test_the_list_of_cards_before_the_register_is_history():
    assert home.CARDS_BEFORE_REGISTER == RELEASED_BEFORE_THE_REGISTER
    assert "advocacy" not in home.CARDS_BEFORE_REGISTER


def test_the_real_cards_on_a_database_from_before_the_register():
    """Every real card that is not one of the seventeen (Advocacy today, and
    whatever comes next) is on a home saved before the register."""
    h = make_harness(lanes=real_lanes.load_lanes())
    try:
        installed = home.valid_kinds(h.app)
        since = [k for k in installed if k not in RELEASED_BEFORE_THE_REGISTER]
        assert "advocacy" in since
        admin, member = h.login("admin"), h.login()
        save_offering(admin, list(RELEASED_BEFORE_THE_REGISTER))
        save_layout(member, ["labs", "meds"])
        with db_mod.tx() as con:
            con.execute("DELETE FROM app_config WHERE key='cards_known'")
        assert home_kinds(member) == ["labs", "meds"], "before the rule: saved, so the new card is missing"

        restart(h, real_lanes.load_lanes())
        admin, member = again(h, admin), again(h, member)
        assert home_kinds(member) == ["labs", "meds", *since]
        # in the offering Ask is put straight after Swarm review; the rest are appended
        offered = list(RELEASED_BEFORE_THE_REGISTER)
        offered.insert(offered.index("swarm") + 1, "ask")
        assert since[0] == "ask"
        assert admin.get("/api/admin/cards").json()["data"] == {
            "offered": [*offered, *since[1:]], "installed": installed}
        advocacy = next(c for c in member.get("/api/home/cards").json()["data"]["cards"] if c["kind"] == "advocacy")
        assert advocacy["href"] == "/app/advocacy" and advocacy["error"] is None
    finally:
        h.close()


# ------------------------------------------- a new card with a place of its own
UNDERSTANDING = ("swarm", "ask", "library", "insights", "interview")   # the shelf's cards, in the shelf's order


def test_ask_lands_straight_after_swarm_review_on_a_saved_home_and_in_a_saved_offering():
    before = ["imaging", "labs", "swarm", "timeline", "account", "library", "interview", "insights"]
    h = start(before)
    try:
        admin, default_order, own_order, no_swarm, bare = (h.login("admin"), h.login(), h.login(), h.login(),
                                                           h.login())
        save_offering(admin, before)
        save_layout(default_order, before)
        save_layout(own_order, ["insights", "account", "library", "swarm", "imaging"])
        save_layout(no_swarm, ["labs", "account", "interview", "library", "timeline"])
        save_layout(bare, ["labs", "account"])

        restart_with(h, ["imaging", "labs", "swarm", "ask", "timeline", "account", "library", "interview",
                         "insights", "zeta"])
        admin, default_order, own_order, no_swarm, bare = (again(h, x) for x in (admin, default_order, own_order,
                                                                                 no_swarm, bare))
        assert stored_layout(default_order) == ["imaging", "labs", "swarm", "ask", "timeline", "account",
                                                "library", "interview", "insights", "zeta"]
        assert [k for k in home_kinds(default_order) if k in UNDERSTANDING] == [
            "swarm", "ask", "library", "interview", "insights"], "second on its shelf, not last"
        assert stored_layout(own_order) == ["insights", "account", "library", "swarm", "ask", "imaging", "zeta"], \
            "the person's own order is kept: Ask follows Swarm review wherever they put it"
        assert stored_layout(no_swarm) == ["labs", "account", "ask", "interview", "library", "timeline", "zeta"], \
            "Swarm review hidden: Ask goes ahead of the rest of its shelf"
        assert stored_layout(bare) == ["labs", "account", "ask", "zeta"], "nothing of its shelf on the home: last"
        assert admin.get("/api/admin/cards").json()["data"]["offered"] == [
            "imaging", "labs", "swarm", "ask", "timeline", "account", "library", "interview", "insights", "zeta"]
        # once: moving or hiding it afterwards is the person's choice and is kept
        save_layout(default_order, ["imaging", "swarm", "library", "ask"])
        restart_with(h, ["imaging", "labs", "swarm", "ask", "timeline", "account", "library", "interview",
                         "insights", "zeta"])
        assert stored_layout(again(h, default_order)) == ["imaging", "swarm", "library", "ask"]
    finally:
        h.close()


def test_place_new_card_leaves_every_other_card_last_and_never_reorders():
    assert home.place_new_card(["b", "swarm", "a"], "delta") == ["b", "swarm", "a", "delta"]
    assert home.place_new_card([], "ask") == ["ask"]
    assert home.place_new_card(["library", "swarm"], "ask") == ["library", "swarm", "ask"]
    assert home.place_new_card(["x", "interview", "y", "library"], "ask") == ["x", "ask", "interview", "y", "library"]
    kinds = ["swarm", "x"]
    assert home.place_new_card(kinds, "ask") == ["swarm", "ask", "x"] and kinds == ["swarm", "x"], "a new list"


def test_a_full_home_is_left_alone_even_by_a_card_with_a_place():
    kinds = ["swarm", *[f"card{i:02d}" for i in range(home.MAX_LAYOUT - 1)]]
    h = start(kinds)
    try:
        ac = h.login()
        save_layout(ac, kinds)
        restart_with(h, kinds + ["ask"])
        assert stored_layout(again(h, ac)) == kinds
    finally:
        h.close()


def test_the_place_of_a_new_card_names_cards_of_its_own_shelf():
    """The shelves are a static map in the page (static/shell/home.js SHELVES).
    A place given here must stay inside the card's shelf there, or "right
    after Swarm review" would put the card somewhere the home never shows it."""
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "static/shell/home.js").read_text(encoding="utf-8")
    shelves = [re.findall(r"'([a-z-]+)'", kinds)
               for kinds in re.findall(r"kinds: Object\.freeze\(\[([^\]]*)\]\)", source)]
    assert len(shelves) >= 4 and all(shelves[:4])
    for kind, rule in home.NEW_CARD_PLACE.items():
        shelf = next(s for s in shelves if kind in s)
        assert set(rule["after"]) | set(rule["before"]) <= set(shelf) - {kind}, kind
        # every other card of the shelf is named, so the card is never left last by an omission
        cards = set(shelf) - {kind, "lit-team", "admin"}      # routes on the rail, not cards
        assert cards == set(rule["after"]) | set(rule["before"]), kind
        assert shelf.index(rule["after"][0]) + 1 == shelf.index(kind), "the page's own order agrees"


# ------------------------------------------------------------------ the step
def test_a_fresh_server_registers_its_cards_and_changes_nothing(h3):
    assert config("cards_known") == [*RELEASED_BEFORE_THE_REGISTER, "alpha", "beta", "gamma"]
    assert config("cards_offered") is None, "no offering is saved for the admin: the default stays every card"
    assert db_mod.get_db().execute("SELECT COUNT(*) FROM home_layout").fetchone()[0] == 0
    assert home.admit_new_cards(h3.app) == [], "nothing is new the second time"


def test_a_failure_part_way_changes_nothing_and_does_not_stop_the_start(h3, monkeypatch, capsys):
    ac, admin = h3.login(), h3.login("admin")
    save_layout(ac, ["alpha"])
    save_offering(admin, ["alpha", "beta"])
    h3.app.state.lanes.append(card_lane("delta"))
    before = (stored_layout(ac), config("cards_offered"), config("cards_known"))
    real = home._set_config_list

    def fails_at_the_register(con, key, values):
        if key == "cards_known":
            raise RuntimeError("synthetic failure after the layouts were written")
        real(con, key, values)

    monkeypatch.setattr(home, "_set_config_list", fails_at_the_register)
    home.admit_new_cards_at_startup(h3.app)            # what the lifespan calls: it must return
    assert "RuntimeError" in capsys.readouterr().err
    assert (stored_layout(ac), config("cards_offered"), config("cards_known")) == before, \
        "one transaction: no layout or offering changed without the card being registered"

    monkeypatch.setattr(home, "_set_config_list", real)
    assert home.admit_new_cards(h3.app) == ["delta"], "so the next start does it"
    assert stored_layout(ac) == ["alpha", "delta"] and config("cards_offered") == ["alpha", "beta", "delta"]
