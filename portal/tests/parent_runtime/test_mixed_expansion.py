"""A raw file and a valid ZIP share the same expanded allowance in either order."""
import pytest

from balm.core import db
from .test_imaging_expansion import archive


@pytest.mark.parametrize('raw_first', [False, True])
def test_mixed_raw_and_archive_over_budget_has_no_custody(full_app, raw_first):
    owner = full_app.account()
    object.__setattr__(full_app.settings, 'upload_max_mb', 1)
    items = [('file', ('generated.zip', archive(600000), 'application/zip')),
             ('file', ('generated-opaque.dcm', b'P' * 600000, 'application/dicom'))]
    if raw_first:
        items.reverse()
    response = full_app.client.post('/api/imaging/upload', headers=owner.headers, files=items)
    assert response.status_code == 413
    assert response.json()['error']['code'] == 'upload_too_large'
    assert db.get_db().execute('SELECT COUNT(*) FROM blobs').fetchone()[0] == 0
    assert db.get_db().execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0
