"""Single-clip transport for synthetic QA using the operator's existing SSH access.
Not a production login. A production deployment requires a restricted service identity.
No credentials, audio, or member identifiers in arguments or error messages.
"""
import contextlib,json,os,select,shlex,struct,subprocess,time,threading
from pathlib import Path
import speech

class Failed(Exception):pass

GATE=threading.BoundedSemaphore(1)
SSH=['/usr/bin/ssh','-T','-S','none','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
     '-o','ClearAllForwardings=yes','-o','ForwardAgent=no','-o','ConnectTimeout=5','the-runtime-host']

def command():
    program=Path(__file__).with_name('runtime_once.py').read_text()
    fixed=['env','-i','PATH=/usr/bin:/bin','HOME=/nonexistent','TMPDIR=/nonexistent',
           'HF_HUB_OFFLINE=1','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=4','OPENBLAS_NUM_THREADS=1',
           'RAYON_NUM_THREADS=4','/opt/commons-asr/newage/.venv/bin/python','-IB','-c',program]
    return SSH+['exec '+shlex.join(fixed)]

def obj(data):
    def unique(kvs):
        if len(dict(kvs))!=len(kvs):raise Failed()
        return dict(kvs)
    try:
        d=json.loads(data,object_pairs_hook=unique)
        if type(d) is not dict:raise Failed()
        return d
    except (ValueError,UnicodeError,RecursionError):raise Failed() from None

def check_ready(line):
    if not line.endswith(b'\n') or len(line)>192:raise Failed('no readiness receipt')
    r=obj(line)
    fields={'locked','ready','nondumpable','deny_open','deny_socket'}
    if set(r)!=fields|{'pid'} or not all(r[k] is True for k in fields) or type(r['pid'])!=int or r['pid']<2:
        raise Failed('unguarded worker')
    return r

def decode(data,rc):
    if type(rc) is not int or rc!=0 or len(data)>24576:raise Failed('no successful worker exit')
    d=obj(data)
    if set(d)!={'text'} or type(d['text']) is not str or len(d['text'])>2000 or (d['text'] and not d['text'].isprintable()):raise Failed('invalid response')
    return d['text']

def launch():
    return subprocess.Popen(command(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                            bufsize=0,env={'PATH':'/usr/bin:/bin','HOME':str(Path.home())})

def ready(p,deadline):
    d=bytearray()
    while len(d)<=192:
        left=deadline-time.monotonic()
        if left<=0 or not select.select([p.stdout],[],[],left)[0]:raise Failed('ready timeout')
        x=os.read(p.stdout.fileno(),1)
        if not x:raise Failed('worker refused startup')
        d+=x
        if x==b'\n':return check_ready(bytes(d))
    raise Failed('bad readiness')

def frame(w):
    if type(w)!=bytes or not 44<=len(w)<=700000:raise ValueError('clip size')
    rate=struct.unpack_from('<I',w,24)[0]
    speech.pcm(w,rate)
    if rate not in (8000,12000,16000,24000,32000,44100,48000):raise ValueError('rate')
    return struct.pack('!II',rate,len(w)-44)+w[44:]

def transcribe(wav,*,evidence=None):
    data=frame(wav);begin=time.monotonic();deadline=begin+22
    if not GATE.acquire(blocking=False):raise Failed('busy')
    try:
        with launch() as p:
            try:
                r=ready(p,deadline)
                if evidence is not None:evidence.update(r,ready_ms=round((time.monotonic()-begin)*1000))
                raw,_=p.communicate(input=data,timeout=max(0.01,deadline-time.monotonic()))
                if evidence is not None:evidence.update(rc=p.returncode,exited=p.poll() is not None,elapsed_ms=round((time.monotonic()-begin)*1000))
                return decode(raw,p.returncode)
            finally:
                if p.poll() is None:
                    p.kill();p.wait(timeout=3)
    except (OSError,subprocess.SubprocessError):raise Failed('speech unavailable') from None
    finally:GATE.release()
