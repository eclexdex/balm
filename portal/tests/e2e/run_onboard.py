"""Fresh synthetic browser QA, never a deployment.

Run from ROOT with .venv/bin/python tests/e2e/run_onboard.py. Owns exactly one
loopback listener for the portal, on a spare port the system picks (never a
port something else holds), records its exact PID, and stops it in finally.
No saved invite links, passwords, TOTP secrets or recovery codes. Bootstrap is
passed only over anonymous process stdout/stdin pipes to the browser process.
Real prod Settings, local generated TLS and all enabled lanes; no demo/FakeAI.

Speech (--speech fake, the default): the real speech adapter
(deploy/voice/asr_server.py) runs inside the QA server process on its own spare
loopback port with its stand-in backend, and the portal is configured to use
it exactly as an operator would (BALM_ASR_BASE + allowlist). The browser gets
Chrome's fake microphone fed from a generated tone, so the whole path is real
except the model: page -> BALM route -> egress choke point -> adapter. With
--speech off nothing is configured and the pages must show no microphone.

Artifacts go under tmp/PROD-ONB-SOL (the default) or, with --artifact-dir,
under the system temporary folder ($TMPDIR).
"""
from __future__ import annotations

import argparse
import dataclasses
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave

ROOT = Path(__file__).resolve().parents[2]
NODE = 'node'
SPOKEN = 'synthetic spoken words'  # what the stand-in speech backend "hears"
OWNED = ROOT / 'tmp/PROD-ONB-SOL'
EXPECTED_LANES = ['account', 'imaging', 'labs', 'genomics', 'swarm', 'ask', 'timeline', 'anchor',
                  'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials',
                  'watch', 'proof', 'insights', 'careteam', 'advocacy', 'helper']
SOURCES = sorted({
    'static/brand/brand-hero.png', 'static/kit/balm-logo.css',
    'balm/lanes/lifecycle.py', 'balm/core/upload_sink.py',
    'balm/core/onboard_profile.py', 'balm/core/onboard_voice.py',
    'balm/core/onboard_tune.py', 'balm/core/onboard_flow.py',
    'balm/core/web.py', 'balm/core/auth.py', 'balm/core/security.py',
    'balm/core/config.py', 'balm/core/ai.py', 'balm/lanes/__init__.py',
    'balm/lanes/insights/routes.py', 'static/shell/app.js',
    'static/shell/router.mjs', 'static/shell/login.js',
    'static/shell/onboard_consult.js',
    'static/shell/onboard_script.js', 'static/shell/onboard_steps.js',
    'static/shell/onboard_mic.js', 'static/shell/onboard_mic_worklet.js',
    'static/shell/onboard.css', 'deploy/voice/asr_server.py', 'static/shell/lit_team.js',
    'static/kit/mark.svg', 'static/kit/v4.css', 'tests/e2e/onboard_browser.mjs',
    'tests/e2e/run_onboard.py', 'tmp/ONB-GLUE-A/verify_artifacts.py',
    *(str(path.relative_to(ROOT)) for folder in ('balm', 'static')
      for path in (ROOT / folder).rglob('*') if path.is_file()
      and '__pycache__' not in path.parts and path.suffix not in ('.pyc', '.pyo')),
})


def hashes():
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in SOURCES}


def clean_env(directory):
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith('BALM_') or key.lower() in ('pythonpath', 'http_proxy', 'https_proxy', 'all_proxy'):
            env.pop(key, None)
    env.update(TMPDIR=str(directory), PYTHONDONTWRITEBYTECODE='1')
    return env


def local_tls(directory):
    """Generate a disposable loopback certificate, never use an operator key."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes as crypto_hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'BALM synthetic loopback QA')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, crypto_hashes.SHA256()))
    keyfile = directory / 'synthetic-tls.key'
    keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    keyfile.chmod(0o600)
    (directory / 'synthetic-tls.crt').write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def allowed_dir(directory: Path) -> bool:
    """Artifacts stay in this harness's own folder or under the temp folder."""
    directory = directory.resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    zones = [OWNED.resolve()]
    if ROOT.resolve() not in (temp, *temp.parents):  # a temp folder inside the repo is not "outside" it
        zones.append(temp)
    return any(directory == zone or zone in directory.parents for zone in zones)


def tone_wav(path: Path, seconds=4.0, rate=48000, hz=330.0, level=0.3):
    """A plain tone for Chrome's fake microphone (synthetic; nobody's voice)."""
    frames = b''.join(struct.pack('<h', int(32767 * level * math.sin(2 * math.pi * hz * i / rate)))
                      for i in range(int(seconds * rate)))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)


def start_speech():
    """The real adapter with its stand-in backend, on a spare loopback port."""
    spec = importlib.util.spec_from_file_location('balm_asr_e2e', ROOT / 'deploy/voice/asr_server.py')
    asr = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = asr
    spec.loader.exec_module(asr)
    backend = asr.FakeBackend(SPOKEN)
    server = asr.make_server(dataclasses.replace(asr.Settings(), port=0), backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, backend


def serve(listen_fd, directory, port, speech):
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    # Parent passes a scrubbed environment; no operator configuration is read.
    from balm.core import auth, db, onboard_flow
    from balm.core.config import Settings
    from balm.core.web import create_app
    import uvicorn

    data = directory / 'data'
    data.mkdir()
    key = directory / 'synthetic-master.key'
    # Generated QA key, not operator credentials. Contents are never read/logged by this harness.
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    base = f'https://127.0.0.1:{port}'
    bootstrap_pipe = sys.stdout
    with (directory / 'server.log').open('w') as log:
        sys.stdout = sys.stderr = log
        asr_base, allow, speech_backend = '', (), None
        if speech == 'fake':
            speech_server, speech_backend = start_speech()
            asr_port = speech_server.server_address[1]
            asr_base, allow = f'http://127.0.0.1:{asr_port}', (f'127.0.0.1:{asr_port}',)
        settings = Settings(env='prod', data_dir=str(data), master_key_file=str(key),
                            bind_host='127.0.0.1', bind_port=port, public_origin=base,
                            ai_base='', ai_key_file='', lit_base='', ai_allowlist=allow,
                            asr_base=asr_base, tts_base='', onboard_retain_audio=False,
                            anchor_mode='prepare')
        app = create_app(settings)
        db.run_migrations()
        assert [lane.id for lane in app.state.lanes] == EXPECTED_LANES
        invite = auth.create_invite(None, 'qa-admin@fixture.test', 'admin', 'Synthetic QA Admin')
        private = {'bootstrap': base + '/invite/' + invite['token'],
                   'lanes': [lane.id for lane in app.state.lanes],
                   'mount_report': onboard_flow.MOUNT_REPORT,
                   'routes': sorted(getattr(route, 'path', '') for route in app.routes),
                   'runtime': {'env': settings.env, 'ai': 'disabled', 'literature': 'disabled',
                               'speech': 'adapter with stand-in backend' if speech == 'fake' else 'unconfigured',
                               'anchor_mode': settings.anchor_mode,
                               'ai_chat_model': settings.ai_chat_model, 'ai_vision_model': settings.ai_vision_model}}
        bootstrap_pipe.write(json.dumps(private) + '\n')
        bootstrap_pipe.flush()
        bootstrap_pipe.close()
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port,
                                                access_log=False, log_level='warning',
                                                proxy_headers=False,
                                                ssl_keyfile=str(directory / 'synthetic-tls.key'),
                                                ssl_certfile=str(directory / 'synthetic-tls.crt')))
        server.run(sockets=[socket.socket(fileno=listen_fd)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chrome', default='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    parser.add_argument('--artifact-dir', default=str(OWNED))
    parser.add_argument('--speech', choices=('fake', 'off'), default='fake',
                        help='fake: the real adapter with its stand-in backend; off: not configured')
    parser.add_argument('--serve-dir', help=argparse.SUPPRESS)
    parser.add_argument('--listen-fd', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--port', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve_dir:
        directory = Path(args.serve_dir).resolve()
        # Only a run folder the parent just made (it holds the generated certificate).
        if (not directory.name.startswith('e2e-') or not (directory / 'synthetic-tls.crt').is_file()
                or args.listen_fd is None or not args.port):
            parser.error('invalid private server arguments')
        serve(args.listen_fd, directory, args.port, args.speech)
        return 0
    directory = Path(args.artifact_dir).resolve()
    if not allowed_dir(directory):
        parser.error('artifacts must stay inside tmp/PROD-ONB-SOL or the temporary folder')
    directory.mkdir(parents=True, exist_ok=True)
    run_dir = directory / ('e2e-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + str(os.getpid()))
    run_dir.mkdir()
    local_tls(run_dir)
    tone_wav(run_dir / 'fake-microphone.wav')
    before = hashes()
    (run_dir / 'source-before.json').write_text(json.dumps(before, indent=2) + '\n')
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))  # A spare port of the system's choosing; never another service's.
    listener.listen(128)
    port = listener.getsockname()[1]
    BASE = f'https://127.0.0.1:{port}'
    process = None
    record = {'port': port, 'base': BASE, 'artifact_dir': str(run_dir), 'pass': False,
              'synthetic': True, 'ai': 'disabled', 'literature': 'disabled',
              'voice': 'adapter with stand-in backend' if args.speech == 'fake' else 'unconfigured'}
    exit_code = 1
    try:
        server_command = [sys.executable, str(Path(__file__).resolve()), '--serve-dir', str(run_dir),
                          '--listen-fd', str(listener.fileno()), '--port', str(port),
                          '--speech', args.speech]
        process = subprocess.Popen(server_command, cwd=ROOT, env=clean_env(run_dir),
                                   pass_fds=(listener.fileno(),), stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True)
        listener.close()
        record['server_pid'] = process.pid
        record['server_command'] = server_command
        (run_dir / 'lifecycle.json').write_text(json.dumps(record, indent=2) + '\n')
        assert process.stdout is not None  # Popen(stdout=PIPE), also narrows the descriptor type.
        if not select.select([process.stdout], [], [], 30)[0]:
            raise RuntimeError('QA server bootstrap failed; inspect redacted server.log')
        private = json.loads(process.stdout.readline())
        process.stdout.close()
        record['registry'] = private['lanes']
        record['mount_report'] = private['mount_report']
        record['runtime'] = private['runtime']
        if record['registry'] != EXPECTED_LANES or any(not value.startswith('mounted ') for value in record['mount_report'].values()):
            raise RuntimeError(f'QA requires all {len(EXPECTED_LANES)} lanes and actual onboarding mounts')
        import httpx
        import ssl
        deadline = time.monotonic() + 30
        with httpx.Client(trust_env=False, verify=ssl.create_default_context(cafile=str(run_dir / 'synthetic-tls.crt'))) as client:
            while True:
                if process.poll() is not None:
                    raise RuntimeError('QA server exited before readiness')
                try:
                    if client.get(BASE + '/login', timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError('QA server did not become ready on owned port')
                time.sleep(0.1)
        env = clean_env(run_dir)
        payload = {**private, 'base': BASE, 'directory': str(run_dir), 'chrome': args.chrome,
                   'speech': args.speech, 'spoken': SPOKEN,
                   'fakeMicrophone': str(run_dir / 'fake-microphone.wav')}
        command = [NODE, str(ROOT / 'tests/e2e/onboard_browser.mjs')]
        with (run_dir / 'browser.log').open('w') as log:
            with subprocess.Popen(command, stdin=subprocess.PIPE, text=True, cwd=ROOT,
                                  env=env, stdout=log, stderr=subprocess.STDOUT) as browser:
                record['browser_pid'] = browser.pid
                try:
                    browser.communicate(input=json.dumps(payload), timeout=420)
                except subprocess.TimeoutExpired:
                    browser.terminate()
                    try:
                        browser.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        browser.kill()
                        browser.wait(timeout=5)
                    raise RuntimeError('Browser QA timed out; exact owned Node process stopped') from None
                finally:
                    record['browser_stopped'] = browser.poll() is not None
        record['browser_command'] = command
        record['browser_exit'] = browser.returncode
        if browser.returncode:
            raise RuntimeError('Browser QA failed; inspect redacted browser.log/e2e-result.json')
        # Actual CLI verifies the same disposable DB after the browser's endpoint proof.
        env.update(BALM_ENV='prod', BALM_DATA_DIR=str(run_dir / 'data'),
                   BALM_MASTER_KEY_FILE=str(run_dir / 'synthetic-master.key'),
                   BALM_PUBLIC_ORIGIN=BASE, BALM_ANCHOR_MODE='prepare')
        cli_command = [sys.executable, '-m', 'balm.core.cli', 'audit-verify', '--data-dir', str(run_dir / 'data')]
        cli = subprocess.run(cli_command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        (run_dir / 'audit-cli.log').write_text(cli.stdout + cli.stderr)
        record['audit_cli'] = {'command': cli_command, 'exit_code': cli.returncode, 'output': cli.stdout.strip()}
        match = re.fullmatch(r'ok=true checked=(\d+) first_bad_seq=-', cli.stdout.strip())
        if cli.returncode or not match:
            raise RuntimeError('Actual audit CLI did not verify the chain')
        result = json.loads((run_dir / 'e2e-result.json').read_text())
        if int(match[1]) < result['auditVerify']['checked']:
            raise RuntimeError('CLI checked fewer global events than the earlier endpoint')
        command = [sys.executable, str(ROOT / 'tmp/ONB-GLUE-A/verify_artifacts.py'), str(run_dir)]
        proof = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        (run_dir / 'verifier.log').write_text(proof.stdout + proof.stderr)
        record['verifier'] = {'command': command, 'exit_code': proof.returncode}
        if proof.returncode:
            raise RuntimeError('Saved real browser evidence did not verify')
        record['checks'] = len(result['checks'])
        record['shots'] = len(result['shots'])
        record['pass'] = True
        exit_code = 0
    except Exception as exc:
        record['failure'] = str(exc)  # Only fixed harness messages, never private bootstrap payload.
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()  # Exact owned PID only, uvicorn graceful SIGTERM.
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            record['server_exit'] = process.returncode
            record['server_stopped'] = process.poll() is not None
            if process.stdout and not process.stdout.closed:
                process.stdout.close()
        listener.close()
        # Browser secrets live in memory/private profile only. Do not retain its cookie jar.
        for profile in run_dir.glob('browser-profile-*'):
            shutil.rmtree(profile, ignore_errors=True)
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.3):
                record['port_free'] = False
        except OSError:
            record['port_free'] = True
        after = hashes()
        (run_dir / 'source-after.json').write_text(json.dumps(after, indent=2) + '\n')
        record['source_unchanged_during_run'] = before == after
        record['source_drift'] = [path for path in before if before[path] != after[path]]
        record['pass'] = (record['pass'] and record.get('server_stopped', False) and record['port_free']
                          and record['source_unchanged_during_run'])
        if not record['pass']:
            exit_code = 1
        (run_dir / 'lifecycle.json').write_text(json.dumps(record, indent=2) + '\n')
        (directory / 'latest-e2e.json').write_text(json.dumps(record, indent=2) + '\n')
        print(json.dumps(record, indent=2))
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
