"""Actual private nginx wire admission, not a full-upload/RSS test."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / 'deploy'


def test_real_nginx_admits_max_file_and_refuses_over_wire_budget(tmp_path):
    nginx = shutil.which('nginx')
    assert nginx is not None, 'installed nginx required for this offline witness'
    work = tmp_path / 'edge'
    work.mkdir(mode=0o700)
    # Short unique AF_UNIX path also works inside deeply nested frozen roots.
    short = Path(tempfile.mkdtemp(prefix='bw-', dir=os.environ.get('TMPDIR')))
    listener = short / 's'
    proc = None
    record = {'synthetic': True, 'kind': 'header admission only',
              'source': str(KIT / 'nginx/balm-site.conf.in')}
    try:
        text = (KIT / 'nginx/balm-site.conf.in').read_text().replace('@BALM_DOMAIN@', 'balm.example.com')
        http = text.split('server {', 1)[0]
        tls = text.rsplit('server {', 1)[1]
        lines = [line for line in tls.splitlines() if not line.strip().startswith((
            'listen ', 'ssl_certificate ', 'ssl_certificate_key ',
            'include /etc/letsencrypt/', 'ssl_dhparam '))]
        config = work / 'nginx.conf'
        config.write_text('pid ' + str(work / 'nginx.pid') + ';\nerror_log /dev/null;\nevents {}\nhttp {\n' +
                          http.replace('/var/log/nginx/balm.access.log', str(work / 'safe.log')) +
                          'server {\nlisten unix:' + str(listener) + ';\n' + '\n'.join(lines) + '\n}\n')
        subprocess.run([nginx, '-p', str(work) + '/', '-c', str(config), '-t', '-e', '/dev/null'],
                       check=True, capture_output=True, timeout=20)
        with (work / 'process.log').open('w') as log:
            proc = subprocess.Popen([nginx, '-p', str(work) + '/', '-c', str(config), '-e', '/dev/null',
                                     '-g', 'daemon off; master_process off;'], stdout=log, stderr=log)
            record['owned_pid'] = proc.pid
            for _ in range(100):
                if listener.exists() or proc.poll() is not None:
                    break
                time.sleep(0.02)
            assert listener.exists(), 'private nginx did not bind'
            statuses = []
            for length in (512 * 1024 ** 2 + 1024, 513 * 1024 ** 2 + 1):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(3)
                    client.connect(str(listener))
                    client.sendall(('POST /api/labs/upload HTTP/1.1\r\nHost: balm.example.com\r\n'
                                    f'Content-Length: {length}\r\nExpect: 100-continue\r\n'
                                    'Connection: close\r\n\r\n').encode())
                    statuses.append(int(client.recv(4096).split(b'\r\n', 1)[0].split()[1]))
            record['statuses'] = statuses
            assert statuses == [100, 413]
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            record.update(stopped=proc.poll() is not None, exit=proc.returncode)
        (work / 'pid-receipt.json').write_text(json.dumps(record, indent=2) + '\n')
        shutil.rmtree(short)
