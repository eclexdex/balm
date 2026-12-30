"""Reconstruct a temporary verified QA pair. Only the packaged synthetic microphone is used."""
from pathlib import Path
import json,sys,tempfile,tarfile,shutil,os,subprocess,hashlib

def main():
    if len(sys.argv)!=2 or sys.argv[1] not in ('questions','native','notice','typed','desktop','phone','outage'):raise SystemExit('select one synthetic case')
    if not __debug__:raise SystemExit('run without optimization')
    case=sys.argv[1]; os.umask(0o077)
    root=Path(__file__).resolve().parents[1]
    for line in (root/'SHA256SUMS').read_text().splitlines():
        pin,rel=line.split('  ',1);p=root/rel
        if p.resolve()!=p or not p.is_relative_to(root) or hashlib.sha256(p.read_bytes()).hexdigest()!=pin:raise SystemExit('packet drift')
    tmp=Path.home()/'.agent/cache/scratch'; tmp.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='balm-fleet-replay-',dir=tmp) as td:
        q=Path(td)/'qa';shutil.copytree(root/'QA',q);f=q/'freeze7';build=f/'build';build.mkdir()
        targets={'balm':f/'unpacked/40c61fe76ce4-9d935770e79678c7','commons':f/'unpacked/portal','fixtures':f/'fixture'}
        for name,key in [('BALM.tar.gz','balm'),('Commons-portal.tar.gz','commons')]:
            shutil.copyfile(root/'Build'/name,build/name)
            with tarfile.open(build/name,'r:gz') as tar:
                if not all(i.isfile() for i in tar):raise SystemExit('unexpected archive member')
                targets[key].mkdir(parents=True);tar.extractall(targets[key],filter='data')
        m=json.loads((root/'Evidence/payload.json').read_text());m.update({k:str(p) for k,p in targets.items()});(build/'release.json').write_text(json.dumps(m))
        env={k:os.environ[k] for k in ('HOME','PATH','LITELLM_API_KEY') if k in os.environ}
        env.update(TMPDIR=td,PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1')
        subprocess.run([sys.executable,'-B',str(root/'Speech/acceptance.py'),str(q),str(root/'Voices'),str(Path(td)/'run'),case],check=True,env=env,timeout=180)
        receipt=json.loads((Path(td)/'run/receipt.json').read_text());assert receipt['case']==case and receipt['ok'] and receipt['synthetic_only']
        print('Verified packaged replay:',case)
if __name__=='__main__':main()
