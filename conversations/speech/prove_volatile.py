"""Exercise one-shot synthetic failure modes, including abrupt loss of the QA connection.
Never accepts an input clip from the caller. Status only, no output of transcript or audio.
"""
import os, time, json, struct, subprocess as sp, sys
from pathlib import Path
import volatile as z, speech as v

def reaped(pid):
    assert type(pid) is int and pid>1
    # Only this test's freshly issued process ID. No content or unrelated processes.
    run=sp.run(z.SSH+[f'test ! -e /proc/{pid}'],stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=8)
    if run.returncode not in (0,1):raise RuntimeError('probe transport')
    return run.returncode==0

def check():
    assert __debug__
    f=Path(__file__).resolve().parent.parent/'Voices/fixture.wav'
    if not f.is_file() and os.environ.get('BALM_VOICE_FIXTURE'):f=Path(os.environ['BALM_VOICE_FIXTURE']).expanduser()
    if not f.is_file():raise FileNotFoundError('synthetic fixture.wav not found (set BALM_VOICE_FIXTURE)')
    a=f.read_bytes();assert v.digest(a)=='c95c1c92bffffa2414ed0e06ae8a49f23a6a212f0ed3b5c2c3829a0fb4c9101d'
    frame=z.frame(a); results={}
    for label in ('normal','short','extra','disconnect','timeout','normal_after_faults'):
        start=time.monotonic();state={};result=None
        if label.startswith('normal'):
            text=z.transcribe(a,evidence=state);assert v.same(text,v.FIXTURE)
            state['matched']=True
        else:
            with z.launch() as proc:
                try:
                    state.update(z.ready(proc,start+16));state['ready_ms']=round(1000*(time.monotonic()-start))
                    if label=='disconnect':
                        proc.stdin.write(frame[:4096]);proc.stdin.flush();proc.terminate();proc.wait(4)
                    elif label=='timeout':
                        proc.stdin.write(frame[:4096]);proc.stdin.flush();proc.wait(25)
                    else:
                        result,_=proc.communicate(input=frame[:-4] if label=='short' else frame+b'X',timeout=10)
                    if result is None:result=proc.stdout.read(256)
                    assert proc.returncode!=0 and not result,(label,proc.returncode,len(result))
                    state.update(rc=proc.returncode,exited=True,zero_reply=True)
                finally:
                    if proc.poll() is None:proc.kill();proc.wait()
        pid=state.pop('pid'); gone=reaped(pid)
        if not gone and label=='disconnect':
            time.sleep(2);gone=reaped(pid)
        assert gone,label
        state.update(worker_absent=gone,wall_with_check_ms=round((time.monotonic()-start)*1000))
        for k in ('locked','nondumpable','deny_open','deny_socket','ready','exited'):assert state[k] is True
        results[label]=state;print(label,'reaped',gone,'rc',state['rc'],'wall with check',state['wall_with_check_ms'],flush=True)
    return results
if __name__=='__main__':
    os.umask(0o077);report=check()
    with Path(sys.argv[1]).open('x') as out:json.dump(report,out,indent=2)
