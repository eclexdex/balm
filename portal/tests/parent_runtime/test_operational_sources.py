"""Operational values must come from their producers, not invented healthy zeros."""
import json
import sqlite3

import pytest

from balm.core import db, jobs
from balm.core.upload_sink import UploadAdmission, UploadBusy, UPLOAD_ADMISSION


def test_upload_observations_follow_real_acquire_refusal_and_idempotent_release():
    admission = UploadAdmission(max_requests=1, max_bytes=100)
    first = admission.snapshot()
    assert first['source_status'] == 'observed'
    lease = admission.acquire(100)
    with pytest.raises(UploadBusy):
        admission.acquire(1)
    busy = admission.snapshot()
    assert busy['active'] == 1 and busy['reserved_bytes'] == 100
    assert busy['accepted'] == 1 and busy['refused'] == 1
    lease.release()
    lease.release()
    final = admission.snapshot()
    assert final['active'] == 0 and final['reserved_bytes'] == 0
    assert final['released'] == 1 and final['observed_at']
    assert final['limit_bytes'] == 100  # explicit library fixture, not shipping settings


def test_job_observations_are_fixed_state_counts_not_success_or_patient_labels(full_app):
    owner = full_app.account()
    jobs.register('parent.telemetry', lambda ctx: {'ok': True})
    jid = jobs.submit('parent.telemetry', owner.uid, {})
    value = jobs.operational_snapshot()
    assert value['source_status'] == 'observed'
    assert value['counts']['queued'] == 1 and value['counts']['done'] == 0
    with db.tx():
        db.get_db().execute("UPDATE jobs SET status='done',error='SyntheticFailure' WHERE id=?", (jid,))
    value = jobs.operational_snapshot()
    assert value['counts']['done'] == 1 and value['completed_with_error'] == 1
    assert 'success' not in value['counts']
    encoded = json.dumps(value)
    assert owner.uid not in encoded and jid not in encoded and 'parent.telemetry' not in encoded
    assert value['observed_at'] and value['live_workers'] == 0


def test_unavailable_job_source_is_unknown_not_zero_or_healthy(full_app, monkeypatch):
    def broken():
        raise sqlite3.OperationalError('SYNTHETIC_DATABASE_EXCEPTION_DETAIL')
    monkeypatch.setattr(db, 'get_db', broken)
    value = jobs.operational_snapshot()
    assert value['source_status'] == 'unknown' and value['counts'] is None
    assert value['completed_with_error'] is None
    assert 'SYNTHETIC_DATABASE_EXCEPTION_DETAIL' not in json.dumps(value)


def test_existing_admin_only_health_exposes_sources_without_model_readiness_inference(full_app, monkeypatch):
    admin = full_app.account(role='admin')
    member = full_app.account()
    response = full_app.client.get('/api/admin/health', headers=admin.headers)
    assert response.status_code == 200
    ops = response.json()['data']['health']['operations']
    assert ops['jobs']['source_status'] == 'observed'
    assert ops['uploads']['source_status'] == 'observed'
    assert ops['model_readiness']['source_status'] == 'not_attempted'
    assert ops['observed_at']
    assert full_app.client.get('/api/admin/health', headers=member.headers).status_code == 403
    def broken():
        raise RuntimeError('SYNTHETIC_OBSERVER_FAILURE_DETAIL')
    monkeypatch.setattr(UPLOAD_ADMISSION, 'snapshot', broken)
    response = full_app.client.get('/api/admin/health', headers=admin.headers)
    assert response.status_code == 200
    assert response.json()['data']['health']['operations']['uploads']['source_status'] == 'unknown'
    assert 'SYNTHETIC_OBSERVER_FAILURE_DETAIL' not in response.text
