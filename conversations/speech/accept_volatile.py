"""Bound synthetic QA for an unpacked release. No production database, mic or service edits."""
import os,sys,tempfile,argparse,base64,time,json,contextlib,hashlib,importlib.util
from pathlib import Path
import speech as v, fleet_pair, volatile, prove_volatile

PINS={'stagecheck.py':'93135a1fbfad4afe760457890311f200038fd81b041b03eb8b16ab8cabc04c95',
      'release-browser/check.py':'3a577b48f025bfe03ab276a1fafa5710f569b40ed67424942a41548e666c4ffe',
      'release-browser/_browser_child.py':'822147df8dc20e989c783edea5e13baca06f7687d6c72db7b1deac6edb39b953',
      'audio/real_pair.py':'b89e952da01a442ba3750fc724fa7628054061bbc25ae77e3740f92482fac013',
      'freeze8/build/Commons-portal.tar.gz':'1621bc1c2272d7bfb6a51478f812c443ed57b7cd6871ef300225898b0c9096ce',
      'freeze8/build/BALM.tar.gz':'e0aafdc7cce11c48df2d9db65a0652fc018f8c8d606128e7c2234573eb93ab3b',
      'freeze8/source.json':'d6ed0f85a9019af6b53527ece5646a050a022d17acd9e04e1fb793ee49668046'}
PACK='e5b80c28b59380d9434f2044a40d52de078340254f28bc9007b4a34728f8e8df'

def main():
    if not __debug__:raise SystemExit('run without optimization')
    arg=argparse.ArgumentParser();arg.add_argument('qa',type=Path);arg.add_argument('pack',type=Path);arg.add_argument('out',type=Path)
    arg.add_argument('case',choices=['native','desktop','phone','notice','outage','typed','questions']);a=arg.parse_args()
    home=str(Path.home()); os.umask(0o077)
    work=a.qa.resolve();folder=a.pack.resolve();out=a.out.resolve();out.mkdir(mode=0o700,parents=True,exist_ok=False)
    for n,pin in PINS.items():assert v.digest((work/n).read_bytes())==pin,n
    F=work/'freeze8';M=json.loads((F/'build/release.json').read_text());src=json.loads((F/'source.json').read_text())
    assert M['commits']=={k:meta['revision'] for k,meta in src.items()}
    B=Path(M['balm']);P=Path(M['commons']);FIX=Path(M['fixtures'])
    assert B.resolve()==F/'unpacked/0947203a3d9a-543c5354245c570a' and P.resolve()==F/'unpacked/portal' and FIX.resolve()==F/'fixture'
    for d,k,prefix in [(B,'balm',''),(P,'commons','comms/mods/portal/'),(FIX,'commons','comms/mods/portal/')]:
        for p in d.rglob('*'):
            if not p.is_file() or p.name=='RELEASE-MANIFEST.json':continue
            assert p.resolve()==p and v.digest(p.read_bytes())==src[k]['files'][prefix+str(p.relative_to(d))],p.name
    fixture=F/'balm/balm/testing.py'; assert v.digest(fixture.read_bytes())==src['balm']['files']['balm/testing.py']
    questions=v.questions(B/'balm/lanes/interview/conversation_flow.py'); bank=fleet_pair.load(folder,questions,PACK)
    data=json.loads((folder/'manifest.json').read_text());answers={}
    for label,phrase in [('fixture',v.FIXTURE),('notice',v.NOTICE)]:
        b=(folder/(label+'.wav')).read_bytes(); rec,=[r for r in data['tests'] if r['id']==label];assert rec['match'] and v.digest(b)==rec['sha256'];answers[label]=v.pcm(b,24000)
    os.environ.clear();os.environ.update(HOME=home,TMPDIR=str(out),PATH='/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin',LC_ALL='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',BALM_VOICE_ROOT=str(B),COMMONS_STAGE=str(P),COMMONS_FIXTURES=str(FIX),QA_ROOT=str(F))
    tempfile.tempdir=str(out);sys.path.insert(0,str(work));import stagecheck as st
    assert st.B==B and st.P==P
    requests=[];heard=[];report={'case':a.case,'provenance':M['commits'],'voice_pack_sha256':PACK,'synthetic_only':True,'production_activated':False}
    def record(op,x):
        tag=next((k for k,w in questions.items() if v.digest(w.encode())==x),'fixture') if op=='speak' else x
        requests.append([op,tag])
    def asr(wav):
        if a.case=='outage':
            heard.append({'injected_outage':True});raise v.Unavailable('simulated failure')
        if a.case not in ('phone','desktop') and wav not in answers.values():raise ValueError('unknown synthetic fixture')
        stats={};words=volatile.transcribe(wav,evidence=stats)
        assert prove_volatile.reaped(stats.pop('pid'))
        matched=v.same(words, v.NOTICE if a.case=='notice' else v.FIXTURE)
        heard.append({'engine':'a speech model','verified_worker_exit':True,'ms':stats['elapsed_ms'],'words_match':matched,**stats})
        if not matched:raise ValueError('wrong canary words')
        return words
    # Fixture input is never part of the runtime question table. Only the
    # stage and Chrome harness synthesize the fictional answer by exact name.
    stagebank={**bank, v.FIXTURE:answers['fixture']}
    with fleet_pair.serve(stagebank, asr,observe=record) as root, tempfile.TemporaryDirectory(dir=out) as temp:
        s=st.Stage(Path(temp),root,root)
        try:
            assert s.facts['unpacked'] and not s.settings.onboard_retain_audio
            from balm.lanes.interview.conversation import _voice_config
            cfg=_voice_config(s.settings)
            assert not st.voice.voice_config(s.settings).asr_base and not st.voice.voice_config(s.settings).tts_base
            report['general_voice_disabled']=True
            assert st.voice.engine_status(root) is None
            if a.case=='questions':
                times=[]
                for name,text in questions.items():
                    reply=st.voice.synthesize(cfg,text)
                    assert reply.outcome=='ok' and base64.b64decode(reply.audio_b64)==bank[text]
                    times.append(reply.latency_ms)
                assert st.voice.synthesize(cfg,'This arbitrary string must not be spoken.').outcome=='unavailable'
                assert len(requests)==len(bank) and not heard
                report.update(verified_local_questions=len(times),adapter_ms=times,unlisted_refused=True)
            elif a.case=='native':
                s.exercise();assert len(heard)==1 and heard[0]['words_match'] and ['speak','goal'] in requests;report.update(native=s.facts)
            elif a.case in ('desktop','phone','typed'):
                sys.path.insert(0,str(work/'release-browser'));import check
                sys.argv=['check.py']+({'phone':['--mobile','--undo'],'typed':['--typed'],'desktop':[]}[a.case])
                res=check.run(s)
                assert res['ok'] and res['child_rc']==0,'browser witness failed'
                steps=[p['step'] for p in res['steps'] if p['ok']]
                assert 'page errors' in steps and 'explicit apply -> native readback shown' in steps and 'disclosure before voice and microphone' in steps
                if a.case!='typed':assert 'mic identifies the voice host; no retention switch' in steps
                if a.case=='typed':assert not requests and not heard and any('no speech operations' in f for f in steps)
                else:assert len(heard)==1 and ['speak','goal'] in requests and ['hear',16000] in requests and 'voice returns draft without advancing' in steps
                if a.case=='phone':assert 'one undo between distinct readbacks' in steps
                report.update(browser_steps=steps,verified=res['verify'])
            else:
                s.link();view=s.join(s.book());r={'call':view['call'],'rev':view['rev']}
                content={'audio_b64':base64.b64encode(answers['notice' if a.case=='notice' else 'fixture']).decode(),'sample_rate':24000}
                s.step('hear',deny=True,**content,**r);assert not heard
                assert view['speech_scope']=='socii-v1'
                assert s.step('voice',allow=True,deny=True,**r)==409
                assert s.step('voice',allow=True,speech_scope='socii-v1',**r)['enabled'];assert s.step('speak',**r)['outcome']=='ok'
                assert not s.step('voice',allow=False,**r)['enabled'];s.step('hear',deny=True,**content,**r);assert not heard
                s.step('voice',allow=True,speech_scope='socii-v1',**r)
                if a.case=='notice':
                    answer=s.step('hear',**content,**r);assert answer['phase']=='closed' and answer['notice']['level']=='now' and 'text' not in answer
                    s.step('turn',words='skip',deny=True,**r);report['notice_closed_without_words']=True
                else:
                    assert s.step('hear',deny=True,**content,**r)==503;assert s.step('look',call=r['call'])['q']=='goal'
                    assert s.step('turn',words='skip',**r)['q']=='conditions';report['typing_after_failure']=True
                assert len(heard)==1 and not s.login.get('/api/records/atlas').json()['data']['rows'];s.silence()
                report.update(preconsent_block=True,withdrawal_block=True,no_record=True)
        finally:s.closer()
    report.update(requests=requests,recognition=heard,ok=True)
    (out/'receipt.json').write_text(json.dumps(report,indent=2)+'\n')
    print(a.case,'PASS',len(requests),'speech adapter requests',heard,report.get('adapter_ms',''))
if __name__=='__main__':main()
