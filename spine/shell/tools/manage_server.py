#!/usr/bin/env python3
"""Own-PID starter. Never stops an unowned service. No secrets persisted."""
import os, json, subprocess, sys, time, urllib.request, signal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/'run'; RUN.mkdir(mode=0o700,exist_ok=True)
PID=RUN/'shell.pid'
def own(pid):
    try:
        cmd=Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0',b' ').decode()
        return str(ROOT/'server.py') in cmd and Path(f'/proc/{pid}/cwd').resolve()==ROOT
    except OSError: return False
mode=sys.argv[1] if len(sys.argv)>1 else 'start'
old=int(PID.read_text()) if PID.exists() else None
if mode=='stop':
    if old and own(old):
        os.kill(old,signal.SIGTERM)
        for _ in range(40):
            if not own(old): break
            time.sleep(.1)
        if own(old): raise SystemExit('Own PID did not stop')
        PID.unlink(missing_ok=True); print('Stopped own shell PID',old)
    else: print('No owned shell process; nothing signaled')
    raise SystemExit(0)
if mode=='status':
    print(json.dumps({'pid':old,'owned_running':bool(old and own(old))})); raise SystemExit(0)
if mode!='start': raise SystemExit('start|stop|status only')
if old and own(old): print('Already running own PID',old); raise SystemExit(0)
# Refuse to take over a port, even if a pid file is stale.
import socket
s=socket.socket()
try: s.bind(('127.0.0.1',18916))
except OSError: raise SystemExit('Port 18916 is occupied; no process touched')
finally: s.close()
with (RUN/'server.log').open('ab') as log:
    p=subprocess.Popen([sys.executable,str(ROOT/'server.py')],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
PID.write_text(str(p.pid)+'\n'); PID.chmod(0o600)
for _ in range(50):
    if p.poll() is not None: raise SystemExit('Shell exited at startup')
    try:
        with urllib.request.urlopen('http://127.0.0.1:18916/health',timeout=1) as r: health=json.load(r)
        if health.get('service')=='spine-shell' and own(p.pid): print(json.dumps({'pid':p.pid,'health':health})); break
    except OSError: time.sleep(.1)
else: raise SystemExit('Shell health not confirmed; own PID retained for diagnosis')
