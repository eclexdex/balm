"""A real >1MiB multipart disconnect is a client abort, with no orphan custody."""
import asyncio
import json

from balm.core import db
from balm.core.upload_sink import UPLOAD_ADMISSION


def test_midstream_disconnect_maps_to_client_abort_and_releases_real_admission(full_app):
    owner = full_app.account()
    boundary = b'parent-disconnect-fixture'
    partial = (b'--' + boundary + b'\r\nContent-Disposition: form-data; name="file"; '
               b'filename="generated.pdf"\r\nContent-Type: application/pdf\r\n\r\n'
               + b'%PDF-1.4\n% generated only\n' + b'X' * (2 * 1024 * 1024))
    headers = [(k.lower().encode(), v.encode()) for k, v in owner.headers.items()]
    headers += [(b'host', b'parent.synthetic.invalid'),
                (b'content-type', b'multipart/form-data; boundary=' + boundary)]
    scope = {'type':'http', 'asgi':{'version':'3.0','spec_version':'2.4'},
             'http_version':'1.1', 'scheme':'https', 'method':'POST',
             'path':'/api/records/documents', 'raw_path':b'/api/records/documents',
             'query_string':b'', 'root_path':'', 'headers':headers,
             'server':('parent.synthetic.invalid',443), 'client':('127.0.0.1',49000)}
    messages, reads = [], []
    async def receive():
        reads.append(True)
        return ({'type':'http.request','body':partial,'more_body':True}
                if len(reads)==1 else {'type':'http.disconnect'})
    async def send(message):
        messages.append(message)
    asyncio.run(full_app.app(scope, receive, send))
    assert len(reads) == 2
    assert messages[0]['status'] == 400
    body = b''.join(m.get('body',b'') for m in messages if m['type']=='http.response.body')
    assert json.loads(body)['error']['code'] == 'client_disconnected'
    assert UPLOAD_ADMISSION.active == 0 and UPLOAD_ADMISSION.reserved == 0
    assert db.get_db().execute('SELECT COUNT(*) FROM blobs').fetchone()[0] == 0
    assert db.get_db().execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0
