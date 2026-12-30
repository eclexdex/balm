"""Offline BALM interview prompt playback. No key, no speech upload, no remote fallback."""
import argparse, base64, http.client, json, signal, threading, urllib.parse
from pathlib import Path
from fleet_pair import serve,load
from speech import questions

PIN='e5b80c28b59380d9434f2044a40d52de078340254f28bc9007b4a34728f8e8df'

def main():
    ap=argparse.ArgumentParser();ap.add_argument('flow',type=Path);ap.add_argument('pack',type=Path)
    mode=ap.add_mutually_exclusive_group(required=True);mode.add_argument('--check',action='store_true');mode.add_argument('--port',type=int)
    args=ap.parse_args(); bank=load(args.pack,questions(args.flow),PIN)
    if args.port is not None and not 1024<=args.port<=65535:raise SystemExit('an approved high loopback port is required')
    with serve(bank,None,playback_port=args.port or 0) as url:
        if args.check:
            u=urllib.parse.urlsplit(url)
            def post(path,obj):
                c=http.client.HTTPConnection(u.hostname,u.port,timeout=3)
                try:
                    c.request('POST',path,json.dumps(obj),{'Content-Type':'application/json'})
                    r=c.getresponse();return r.status,json.loads(r.read())
                finally:c.close()
            for line,audio in bank.items():
                code,js=post('/v1/speak',{'text':line,'format':'wav'})
                if code!=200 or base64.b64decode(js['audio_b64'],validate=True)!=audio:raise SystemExit('playback failure')
            if post('/v1/speak',{'text':'Not in the approved script','format':'wav'})[0]!=400 or post('/v1/transcribe',{})[0]!=404:
                raise SystemExit('unexpected endpoint or unlisted text accepted')
            print(f'PASS: {len(bank)} exact interview clips; no transcription or arbitrary synthesis')
        else:
            done=threading.Event()
            for sig in (signal.SIGINT,signal.SIGTERM): signal.signal(sig,lambda *_:done.set())
            print('Fixed-script playback only:',url,flush=True);done.wait()
if __name__=='__main__':main()
