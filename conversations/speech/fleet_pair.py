"""BALM's optional local speech pair. No production startup/auto-discovery.
TTS: static, digest-pinned prompt table only. ASR: explicit, caller-provided
processor. The staging caller sends synthetic audio over SSH to the local fleet.
"""
import base64, contextlib, http.server, json, re, secrets, threading
from pathlib import Path
import speech as v


def load(folder, questions, pin):
    folder=Path(folder)
    def read(name,expected):
        p=folder/name
        if p.is_symlink() or not p.is_file() or p.stat().st_size>960044:raise ValueError('invalid voice file')
        data=p.read_bytes()
        if v.digest(data)!=expected:raise ValueError('voice hash mismatch')
        return data
    info=json.loads(read('manifest.json',pin))
    if (info['source_sha256']!=v.FLOW_SHA or info['models']!={'vox':v.VOX,'a speech model':v.SPEECH_MODEL}
            or info['route']!=v.ROW or set(info['selected'])!=set(questions) or not questions):
        raise ValueError('wrong pack')
    bank={}
    for label,line in questions.items():
        rec=info['selected'][label]
        if (not re.fullmatch('[a-z]+',label) or rec['prompt']!=line or line in bank
                or rec['engine'] not in ('vox','a speech model') or not any(
                    t['id']==label and t['match'] is True and all(t[k]==rec[k] for k in ('sha256','engine','take'))
                    for t in info['tests'])):raise ValueError('unverified prompt')
        bank[line]=v.pcm(read(label+'.wav',rec['sha256']),24000)
    return bank


def object_only(items):
    d=dict(items)
    if len(d)!=len(items):raise ValueError('duplicate fields')
    return d


@contextlib.contextmanager
def serve(bank, recognize, *, observe=None, playback_port=None):
    """Short-lived per-process adapter. No URL/config supplied by HTTP clients."""
    lookup={k:base64.b64encode(b).decode('ascii') for k,b in bank.items()}
    offline=playback_port is not None
    if offline:
        if recognize is not None or type(playback_port) is not int or not 0<=playback_port<=65535:
            raise ValueError('playback adapter cannot accept audio')
        prefix=''
    else:
        if not callable(recognize):raise ValueError('ASR not configured')
        prefix='/'+secrets.token_hex(32)
    class Server(http.server.HTTPServer):
        request_queue_size=4
        def get_request(self):
            sock,addr=super().get_request();sock.settimeout(4);return sock,addr
        def handle_error(self,*_):pass
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def send_error(self, code, *args, **kw):self.reply(code,{})
        def reply(self,code,obj):
            self.close_connection=True
            data=json.dumps(obj,ensure_ascii=True).encode()
            self.send_response_only(code)
            self.send_header('Content-Type','application/json')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Connection','close');self.end_headers();self.wfile.write(data)
        def allowed(self):
            return (self.headers.get_all('Host')==[f'127.0.0.1:{self.server.server_port}']
                and not any(x in self.headers for x in ('Origin','Referer','Transfer-Encoding','Content-Encoding','Expect','Cookie','Authorization','Sec-Fetch-Site'))
                and self.client_address[0]=='127.0.0.1')
        def do_GET(self):
            if not self.allowed() or self.path!=prefix+'/health':return self.reply(404,{})
            if offline:return self.reply(200,{'ok':True,'adapter':'local-prompt-bank','prompts':len(lookup)})
            self.reply(200,{'ok':True,'adapter':'local-prompt-bank','readiness':'adapter_only'})
        def do_POST(self):
            if not self.allowed() or self.path not in (prefix+'/v1/transcribe',prefix+'/v1/speak'):return self.reply(404,{})
            synth=self.path==prefix+'/v1/speak'
            if offline and not synth:return self.reply(404,{})
            lengths=self.headers.get_all('Content-Length',[])
            if len(lengths)!=1 or not re.fullmatch('[0-9]{1,7}',lengths[0]) or self.headers.get_all('Content-Type')!=['application/json']:
                return self.reply(400,{})
            length=int(lengths[0]); limit=4096 if synth else 934000
            if not 1<=length<=limit:return self.reply(413,{})
            try:
                data=self.rfile.read(length)
                if len(data)!=length:raise ValueError('short')
                obj=json.loads(data.decode('utf-8'),object_pairs_hook=object_only)
                if synth:
                    if (type(obj) is not dict or set(obj)!={'text','format'} or obj['format']!='wav'
                            or type(obj['text']) is not str or obj['text'] not in lookup):raise ValueError('not a public prompt')
                    result={'audio_b64':lookup[obj['text']],'mime':'audio/wav'}
                    if observe:observe('speak',v.digest(obj['text'].encode()))
                else:
                    audio=v.clip(obj)
                    text=recognize(audio)
                    if type(text) is not str:raise v.Unavailable('invalid response')
                    result={'text':text}
                    if observe:observe('hear',obj['sample_rate'])
            except (ValueError,TypeError,RecursionError,UnicodeError):return self.reply(400,{})
            except Exception:return self.reply(503,{})
            self.reply(200,result)
    with Server(('127.0.0.1',playback_port if offline else 0),Handler) as srv:
        task=threading.Thread(target=srv.serve_forever,kwargs={'poll_interval':0.05},daemon=True)
        task.start()
        try:yield f'http://127.0.0.1:{srv.server_port}'+prefix
        finally:srv.shutdown();task.join()
