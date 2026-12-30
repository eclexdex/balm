"""Operator tool: generate only the reviewed public question script, never free text."""
from pathlib import Path
import argparse, json, os, time, statistics, sys
import speech as v

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('flow', type=Path); ap.add_argument('out',type=Path)
    a=ap.parse_args(); os.umask(0o077)
    lines=v.questions(a.flow); out=a.out;out.mkdir(parents=True,exist_ok=False)
    key=os.environ.pop('LITELLM_API_KEY','')
    if not key: raise SystemExit('An authorized staging credential is required')
    info={'source_sha256':v.FLOW_SHA,'models':{k:v.health(k) for k in ('vox','a speech model')},'route':v.ROW,
          'voice':'Edwin','tests':[], 'selected':{},'method':'Normalized words in order. Punctuation and case ignored. Numbers and negation retained.'}
    def one(engine,label,words,take=1):
        t=time.monotonic();clip=v.render(engine,label,flow=a.flow);lat=time.monotonic()-t
        t=time.monotonic();text=v.recognize(clip,key);heard=time.monotonic()-t
        exact=v.same(words,text);seconds=(len(clip)-44)/48000
        record={'engine':engine,'id':label,'take':take,'match':exact,'tts_ms':round(lat*1000),'stt_ms':round(heard*1000),'seconds':round(seconds,3),'rtf':round(lat/seconds,3),'sha256':v.digest(clip)}
        info['tests'].append(record);print(engine,label,take,exact,record['tts_ms'],record['stt_ms'],flush=True)
        with (out/'audit.jsonl').open('a') as af: af.write(json.dumps(record)+'\n')
        return (clip,record) if exact else None
    for label,words in lines.items():
        main=one('vox',label,words);backup=one('a speech model',label,words)
        if not main and not backup:main=one('vox',label,words,2)
        if not main and not backup:print('HOLD: intelligibility check failed for',label);continue
        clip,r=main or backup
        (out/(label+'.wav')).write_bytes(clip)
        info['selected'][label]={'engine':r['engine'],'prompt':words,'sha256':r['sha256'],'take':r['take']}
    for name in ('vox','a speech model'):
        if v.health(name)!=info['models'][name]:raise SystemExit('model drift')
        runs=[x for x in info['tests'] if x['engine']==name and x['take']==1]; warm=runs[1:]
        print(name,len(runs),'first-pass exact',sum(x['match'] for x in runs),'warm median ms/rtf',*[statistics.median(x[k] for x in warm) for k in ('tts_ms','rtf')])
    if set(info['selected'])!=set(lines):raise SystemExit('Not published: not every prompt passed')
    for name,words in [('fixture',v.FIXTURE),('notice',v.NOTICE)]:
        r=one('a speech model',name,words)
        if not r:raise SystemExit('Synthetic input did not round-trip: '+name)
        (out/(name+'.wav')).write_bytes(r[0])
    (out/'manifest.json').write_text(json.dumps(info,indent=2)+'\n')
    print('complete',len(lines),'questions',v.digest((out/'manifest.json').read_bytes()))
if __name__=='__main__':main()
