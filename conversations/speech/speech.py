"""BALM Conversations • private fleet adapter primitives. Fixed sources, no discovery or cloud fallback.
Only synthetic inputs are authorized for the current staging kit.
"""
import ast, base64, contextlib, hashlib, http.client, json, os, re, secrets, socket, struct
import subprocess, urllib.parse
from pathlib import Path

ROW = 'demo-speech'
VOX = 'openbmb/VoxCPM2@7936080b41163874f38610f46f438e2c0757f9fd (Apache-2.0)'
SPEECH_MODEL = 'a local speech model@8f7a37c'
FLOW_SHA = '6b570063d5d6ea397f1e416bb76382536adecabd42130b44e011c5c55c0a935a'
FIXTURE = 'Please keep track of my appointment.'
NOTICE = 'I have chest pain right now.'
class Unavailable(Exception): pass

def digest(data): return hashlib.sha256(data).hexdigest()

def questions(path):
    src = Path(path).read_bytes()
    if digest(src) != FLOW_SHA: raise ValueError('unreviewed question source')
    table, = [ast.literal_eval(n.value) for n in ast.parse(src).body if isinstance(n, ast.Assign)
              and any(isinstance(t,ast.Name) and t.id == 'ASK' for t in n.targets)]
    if not table or not all(re.fullmatch('[a-z]+',s) and isinstance(v,str) and 0<len(v)<600 for s,v in table.items()):
        raise ValueError('invalid agenda')
    return table

def same(a, b):
    def words(s):return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+(?:'[^\W\d_]+)?",s.casefold().replace('’',"'"))
    return bool(words(a)) and words(a)==words(b)

def pcm(data, rate, *, stream=False):
    # Exactly the canonical PCM envelope emitted by VoxCPM2, a speech model and BALM's mic.
    # Reject non-audio chunks, truncated frames, trailing data and inconsistent headers.
    if type(data) is not bytes or type(rate) is not int or not 8000<=rate<=48000 or len(data)<44:
        raise ValueError('unsupported audio')
    head=struct.Struct('<4sI4s4sIHHIIHH4sI')
    n=len(data)-44
    if not rate//2<=n<=rate*2*20 or n%2: raise ValueError('duration')
    def header(size):return head.pack(b'RIFF',size,b'WAVE',b'fmt ',16,1,1,rate,rate*2,2,16,b'data',size-36)
    if data[:44] != header(n+36) and not (stream and data[:44]==header(0x7fffffff)):
        raise ValueError('PCM header or length')
    return header(n+36)+data[44:]

def clip(obj):
    if type(obj) is not dict or set(obj)!={'mime','sample_rate','language','audio_b64'} or obj['mime']!='audio/wav' or obj['language']!='en':
        raise ValueError('clip fields')
    b=obj['audio_b64']
    if type(b) is not str or len(b)>933336: raise ValueError('audio envelope')
    data=base64.b64decode(b,validate=True)
    if len(data)>700000:raise ValueError('clip size')
    return pcm(data,obj['sample_rate'])

class Channel(http.client.HTTPConnection):
    def connect(self):raise Unavailable('no implicit reconnection')

@contextlib.contextmanager
def channel(port):
    # the-workstation canary only. the-runtime-host-02 uses the existing supervised local forward.
    # the-runtime-host-01 uses direct SSH stdio to the two exact services; no listener on a LAN.
    proc=None
    if port==18796:
        sock=socket.create_connection(('127.0.0.1',port),timeout=4)
    elif port in (8794,4000):
        sock,peer=socket.socketpair()
        try:
            with peer:
                proc=subprocess.Popen(['/usr/bin/ssh','-T','-oBatchMode=yes','-oStrictHostKeyChecking=yes',
                    '-oConnectTimeout=5','-oClearAllForwardings=yes','-oForwardAgent=no','-W',f'127.0.0.1:{port}','the-runtime-host'],
                    stdin=peer,stdout=peer,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','HOME':str(Path.home())})
        except BaseException:
            sock.close();raise
    else: raise ValueError('unknown port')
    with sock:
        sock.settimeout(15)
        c=Channel('127.0.0.1',port);c.sock=sock
        try: yield c
        finally:
            c.close()
            if proc:
                try:proc.wait(1)
                except subprocess.TimeoutExpired:proc.terminate();proc.wait(2)

def request(port,path,body=None,ctype=None,*,key=None):
    if (port,path) not in {(18796,'/health'),(8794,'/health'),(18796,'/tts/stream'),(8794,'/tts'),(4000,'/v1/audio/transcriptions')}:
        raise ValueError('unknown destination')
    if (port==4000) != bool(key):raise ValueError('invalid authorization scope')
    headers={'Connection':'close','Cache-Control':'no-store'}
    if ctype:headers['Content-Type']=ctype
    if key:headers['Authorization']='Bearer '+key
    try:
        with channel(port) as c:
            c.request('GET' if body is None else 'POST',path,body,headers)
            with c.getresponse() as r:
                cap=32000 if path=='/health' or port==4000 else 960044
                payload=r.read(cap+1)
                if len(payload)>cap or r.getheader('Content-Encoding') not in ('identity',None):raise Unavailable('invalid size/encoding')
                if r.getheader('Content-Length') is not None and r.getheader('Content-Length')!=str(len(payload)): raise Unavailable('incomplete reply')
                if r.getheader('x-litellm-cache-hit','').lower() in ('1','true'):raise Unavailable('cached result')
                return r.status,r.headers.get_content_type(),r.getheader('x-litellm-model-id'),payload
    except (OSError,http.client.HTTPException,subprocess.SubprocessError):raise Unavailable('transport unavailable') from None

def health(engine):
    port={'vox':18796,'a speech model':8794}[engine]
    status,mime,_,raw=request(port,'/health')
    if status!=200 or mime!='application/json':raise Unavailable('unhealthy engine')
    j=json.loads(raw)
    if engine=='vox':
        ok=j.get('ok') is True and 'edwin' in j.get('voices',[]) and j.get('rate')==24000 and j.get('model')==VOX
    else:ok=j.get('status')=='healthy' and j.get('model')==SPEECH_MODEL
    if not ok:raise Unavailable('wrong speech generator')
    return j['model']

def render(engine, label, *, flow=None):
    if engine not in ('vox','a speech model') or not re.fullmatch('[a-z]+',label):raise ValueError('fixed prompts only')
    lines={'fixture':FIXTURE,'notice':NOTICE}
    if flow:lines.update(questions(flow))
    if label not in lines:raise ValueError('prompt unknown')
    text=lines[label]
    if engine=='vox':
        payload=json.dumps({'text':text,'voice':'edwin','style':'calm, reassuring'}).encode()
        status,mime,_,data=request(18796,'/tts/stream',payload,'application/json')
    else:
        payload=urllib.parse.urlencode({'text':text,'voice_url':'Miles' if label in ('fixture','notice') else 'Edwin'}).encode()
        status,mime,_,data=request(8794,'/tts',payload,'application/x-www-form-urlencoded')
    if status!=200 or mime!='audio/wav':raise Unavailable('synthesis unavailable')
    return pcm(data,24000,stream=engine=='vox')

def recognize(audio,key):
    if not key or not key.isascii() or not key.isprintable() or ' ' in key: raise Unavailable('missing gate authorization')
    if len(audio)<44 or len(audio)>700000:raise ValueError('audio size')
    pcm(audio,struct.unpack_from('<I',audio,24)[0])
    sep='balm'+secrets.token_hex(24)
    parts=[]
    for name,value in [('model','a speech model'),('response_format','json'),('language','en')]:
        parts.append(f'--{sep}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts += [f'--{sep}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode(),audio,f'\r\n--{sep}--\r\n'.encode()]
    status,mime,row,raw=request(4000,'/v1/audio/transcriptions',b''.join(parts),'multipart/form-data; boundary='+sep,key=key)
    if status!=200 or row!=ROW or mime!='application/json':raise Unavailable('unconfirmed recognizer')
    try: text=json.loads(raw)['text']
    except (TypeError,KeyError,ValueError,RecursionError):raise Unavailable('bad transcript') from None
    if type(text) is not str or len(text)>2000 or not text.isprintable():raise Unavailable('bad transcript')
    return text.strip()
