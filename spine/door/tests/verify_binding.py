import json
import os
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
pid=int((ROOT/'door.pid').read_text().strip())
os.kill(pid,0)
cmd=Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\x00',b' ').decode()
assert str(ROOT/'.venv/bin/python') in cmd and 'uvicorn app:create_app' in cmd
assert Path(f'/proc/{pid}/cwd').resolve()==ROOT
out=subprocess.check_output(['ss','-ltnp'],text=True)
lines=[line for line in out.splitlines() if ':18913 ' in line]
assert len(lines)==1,lines
assert '127.0.0.1:18913' in lines[0] and f'pid={pid},' in lines[0],lines
result={'pid':pid,'bind':'127.0.0.1:18913','listener_count':len(lines),'cwd':str(ROOT)}
(ROOT/'logs'/'binding-proof.json').write_text(json.dumps(result,indent=2)+'\n')
print('BINDING PROOF:',json.dumps(result,sort_keys=True))
