"""Isolated behavior counterexamples against production/full18, wholly synthetic."""
import io
import json
import time
import zipfile
import pytest
from balm.core import db, jobs


def data(response):
    assert response.status_code == 200, (response.status_code, response.text)
    return response.json()["data"]


def new_case(member):
    return data(member.request("POST", "/api/case/cases", json={"title": "Synthetic Rowan: reconcile supplied notes"}))["case"]


def new_allow(member, scope):
    person = data(member.request("POST", "/api/careteam/people", json={"name": "Synthetic contact — no verified clinician identity", "role": "other"}))["person"]
    allow = data(member.request("POST", f"/api/careteam/people/{person['id']}/allows", json={"scope": scope, "expires_on": "2099-12-31"}))["allow"]
    return person, allow


def wait_pack(member, pack):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        found = data(member.request("GET", f"/api/careteam/packs/{pack['id']}"))["pack"]
        if found["status"] != "pending":
            return found
        time.sleep(0.02)
    raise AssertionError("real proof job did not finish within bounded deadline")


def test_unrelated_step_does_not_resolve_other_human_gate(production):
    member = production.member()
    case = new_case(member)
    root = f"/api/case/cases/{case['id']}"
    data(member.request("POST", root + "/steps/3", json={"state": "needs", "note": "Human needs to check source date"}))
    result = data(member.request("POST", root + "/steps/1", json={"state": "done"}))
    assert result["case"]["status"] == "gate", "unrelated completion must not waive an outstanding human gate"


def test_resolving_one_of_two_human_gates_keeps_other_gate(production):
    member = production.member()
    case = new_case(member)
    root = f"/api/case/cases/{case['id']}"
    for step in (3, 4):
        data(member.request("POST", root + f"/steps/{step}", json={"state": "needs"}))
    result = data(member.request("POST", root + "/steps/3", json={"state": "done"}))
    assert result["case"]["status"] == "gate", "second human gate must remain"
    result = data(member.request("POST", root + "/steps/4", json={"state": "done"}))
    assert result["case"]["status"] == "active", "last gate may resolve by human update"


def test_class_scope_pack_does_not_include_other_classes_or_whole_audit(production):
    member = production.member()
    allowed = production.app.state.blobs.put(member.uid, "dicom", b"SYNTHETIC DICOM custody bytes", mime="application/dicom", name_hint="synthetic.dcm")
    forbidden = production.app.state.blobs.put(member.uid, "records_doc", b"SYNTHETIC UNRELATED PRIVATE NOTE", mime="application/pdf", name_hint="unrelated.pdf")
    _person, allow = new_allow(member, {"kind": "class", "cls": "imaging"})
    pack = data(member.request("POST", f"/api/careteam/allows/{allow['id']}/packs", json={}))["pack"]
    ready = wait_pack(member, pack)
    assert ready["status"] == "ready"
    response = member.request("GET", ready["download_href"])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        selected = {f["blob_id"] for f in manifest["files"]}
        assert selected == {allowed.id}, "class scope must not broaden to all owned records"
        assert forbidden.id not in selected
        assert manifest['audit']['included'] is False
        assert manifest['audit']['events'] == [], "record-class permission is not whole-account audit permission"


def test_prepare_pack_still_requires_store_consent(production):
    member = production.member()
    _person, allow = new_allow(member, {"kind": "class", "cls": "imaging"})
    member.consent(store=False)
    response = member.request("POST", f"/api/careteam/allows/{allow['id']}/packs", json={})
    assert response.status_code == 409, "persisting a pack must require current store consent"
    assert db.get_db().execute("SELECT count(*) FROM careteam_packs WHERE user_id=?", (member.uid,)).fetchone()[0] == 0


def test_unsupported_structured_scope_stays_manual_not_all_records_job(production):
    member = production.member()
    _person, allow = new_allow(member, {"kind": "class", "cls": "meds"})
    response = data(member.request("POST", f"/api/careteam/allows/{allow['id']}/packs", json={}))
    assert response["proof_lane"] is False, "no supported structured meds export adapter; do not substitute all blobs"
    assert response["pack"]["job_id"] is None
    assert response["pack"]["status"] == "pending"
    assert "scope" in response["hint"].lower() and "manual" in response["hint"].lower()
    assert db.get_db().execute("SELECT count(*) FROM jobs WHERE user_id=? AND kind='proof.pack'", (member.uid,)).fetchone()[0] == 0


@pytest.mark.parametrize('cls,kinds', [
    ('imaging', ('dicom', 'dicom_frame')), ('labs', ('labs_report',)),
    ('records', ('records_doc',)), ('visit', ('visit',)),
    ('genomics', ('genomics', 'genomics_pgx', 'genomics_rna', 'genomics_rna_cmp')),
])
def test_scoped_selection_matches_actual_storage_kind_contract(production, cls, kinds):
    """Synthetic stored bytes test packaging, NOT clinical/Genomics analysis."""
    member, other = production.member(), production.member()
    expected = {production.app.state.blobs.put(member.uid, kind, b'SYNTHETIC CUSTODY ONLY', mime='application/octet-stream').id for kind in kinds}
    production.app.state.blobs.put(member.uid, 'proof_pack', b'SYNTHETIC UNRELATED PACK', mime='application/zip')
    production.app.state.blobs.put(other.uid, kinds[0], b'SYNTHETIC OTHER TENANT', mime='application/octet-stream')
    _person, allow = new_allow(member, {'kind': 'class', 'cls': cls})
    pack = data(member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}))['pack']
    ready = wait_pack(member, pack)
    assert ready['status'] == 'ready'
    response = member.request('GET', ready['download_href'])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert {row['blob_id'] for row in manifest['files']} == expected


def test_scoped_export_does_not_include_whole_account_audit(production):
    member = production.member()
    production.app.state.blobs.put(member.uid, 'dicom', b'SYNTHETIC ONLY SELECTED RECORD', mime='application/dicom')
    _person, allow = new_allow(member, {'kind': 'class', 'cls': 'imaging'})
    pack = data(member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}))['pack']
    ready = wait_pack(member, pack)
    response = member.request('GET', ready['download_href'])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert manifest['audit']['included'] is False
        assert manifest['audit']['events'] == [], 'record scope is not whole-account audit permission'


def test_explicit_all_scope_preserves_all_owned_record_selection(production):
    member, other = production.member(), production.member()
    expected = {production.app.state.blobs.put(member.uid, kind, b'SYNTHETIC ALL RECORD CONTROL', mime='application/octet-stream').id for kind in ('dicom', 'records_doc')}
    production.app.state.blobs.put(other.uid, 'records_doc', b'SYNTHETIC OTHER TENANT', mime='application/octet-stream')
    _person, allow = new_allow(member, {'kind': 'all'})
    pack = data(member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}))['pack']
    ready = wait_pack(member, pack)
    response = member.request('GET', ready['download_href'])
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert {row['blob_id'] for row in manifest['files']} == expected
        assert manifest['audit']['included'] is True
        assert manifest['audit']['events'], 'explicit everything allow preserves existing audit inclusion'


def test_case_scopes_do_not_fall_back_to_all_records(production):
    member = production.member()
    case = new_case(member)
    _person, allow = new_allow(member, {'kind': 'cases', 'case_ids': [case['id']]})
    response = data(member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}))
    assert response['proof_lane'] is False
    assert response['pack']['job_id'] is None
    assert 'manual' in response['hint']
