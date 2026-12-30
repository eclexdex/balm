"""A renamed contact, and an extended permission, take their timeline entries with them."""
from __future__ import annotations

from balm.core import timeline as timeline_mod


def _patch(u, path, json):
    return u._c.patch(path, json=json, headers=u._headers())


def _person(ac, name="Dr. Ada Fake"):
    r = ac.post("/api/careteam/people", json={"name": name, "role": "physician",
                                              "org": "Alpha Clinic", "notes": ""})
    assert r.status_code == 200, r.text
    return r.json()["data"]["person"]


def _allow(ac, person_id, expires_on="2027-06-01"):
    r = ac.post(f"/api/careteam/people/{person_id}/allows",
                json={"scope": {"kind": "class", "cls": "imaging"}, "expires_on": expires_on})
    assert r.status_code == 200, r.text
    return r.json()["data"]["allow"]


def _titles(uid, kind):
    return sorted(e["title"] for e in timeline_mod.list(uid, cards=["careteam"]) if e["kind"] == kind)


def test_a_renamed_contact_takes_the_entries_that_name_them(harness, member):
    uid = member.user["id"]
    p = _person(member)
    bystander = _person(member, name="Nurse Bea Sample")
    kept = _allow(member, p["id"])
    ended = _allow(member, p["id"], expires_on="2027-09-01")
    _allow(member, bystander["id"])
    pack = member.post(f"/api/careteam/allows/{kept['id']}/packs", json={}).json()["data"]["pack"]
    assert member.post(f"/api/careteam/packs/{pack['id']}/deliver", json={"note": "n"}).status_code == 200
    assert member.post(f"/api/careteam/allows/{ended['id']}/revoke").status_code == 200
    days = {e["id"]: e["occurred_at"] for e in timeline_mod.list(uid, cards=["careteam"])}

    r = _patch(member, f"/api/careteam/people/{p['id']}", {"name": "Dr. Ada Renamed", "role": "specialist"})
    assert r.status_code == 200, r.text
    assert _titles(uid, "person") == ["Care team: Dr. Ada Renamed (specialist)",
                                      "Care team: Nurse Bea Sample (doctor)"]
    assert _titles(uid, "allow") == [
        "Sharing allowed: Dr. Ada Renamed — all imaging until 2027-06-01",
        "Sharing allowed: Dr. Ada Renamed — all imaging until 2027-09-01",
        "Sharing allowed: Nurse Bea Sample — all imaging until 2027-06-01"]
    assert _titles(uid, "revoke") == ["Sharing withdrawn: Dr. Ada Renamed"]
    # a pack is the record of what was handed over, under the name it was prepared for
    assert _titles(uid, "pack") == ["Records pack prepared: Dr. Ada Fake — all imaging"]
    assert _titles(uid, "share") == ["Records handed over: Dr. Ada Fake"]
    after = timeline_mod.list(uid, cards=["careteam"])
    assert sorted(e["occurred_at"] for e in after) == sorted(days.values()), "no entry changes its day"

    # an edit that changes neither name nor role leaves every entry alone
    assert _patch(member, f"/api/careteam/people/{p['id']}", {"notes": "synthetic"}).status_code == 200
    assert timeline_mod.list(uid, cards=["careteam"]) == after


def test_an_extended_permission_says_its_new_last_day(harness, member):
    uid = member.user["id"]
    p = _person(member)
    g = _allow(member, p["id"])
    other_allow = _allow(member, p["id"], expires_on="2027-09-01")
    r = member.post(f"/api/careteam/allows/{g['id']}/extend", json={"expires_on": "2028-01-15"})
    assert r.status_code == 200, r.text
    mine = [e for e in timeline_mod.list(uid, cards=["careteam"]) if e["kind"] == "allow"]
    said = {e["ref_id"]: (e["title"], e["occurred_at"]) for e in mine}
    assert said[g["id"]] == ("Sharing allowed: Dr. Ada Fake — all imaging until 2028-01-15",
                             g["allowed_on"])
    assert said[other_allow["id"]][0] == "Sharing allowed: Dr. Ada Fake — all imaging until 2027-09-01"
