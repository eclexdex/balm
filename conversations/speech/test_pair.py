"""No host access: isolated loopback and synthetic mono PCM."""
import base64, http.client, json, unittest, urllib.parse, tempfile
from pathlib import Path
from unittest.mock import patch
from test_speech import wav
import speech as v
import fleet_pair as pair

class Pair(unittest.TestCase):
    def setUp(self):
        self.b=wav(); self.sent=[]
        self.ask={'text':'Approved question?', 'format':'wav'}
        self.answer={'audio_b64':base64.b64encode(self.b).decode(),'language':'en','mime':'audio/wav','sample_rate':24000}
        self.context=pair.serve({self.ask['text']:self.b}, self.recognize)
        self.base=urllib.parse.urlsplit(self.context.__enter__()); self.addCleanup(self.context.__exit__,None,None,None)
    def recognize(self,b): self.sent.append(b);return 'Fictional answer.'
    def send(self,op,body=None,headers=None,root=None):
        c=http.client.HTTPConnection(self.base.hostname,self.base.port,timeout=3)
        try:
            h={'Content-Type':'application/json',**(headers or {})}
            c.request('POST' if body is not None else 'GET',(self.base.path if root is None else root)+op,json.dumps(body) if body is not None else None,h)
            r=c.getresponse();self.assertEqual(r.getheader('Cache-Control'),'no-store');return r.status,json.loads(r.read())
        finally:c.close()
    def test_only_exact_script_no_live_generation(self):
        with patch.object(v,'request',side_effect=AssertionError('unexpected network')):
            self.assertEqual(self.send('/health')[0],200)
            status,result=self.send('/v1/speak',self.ask);self.assertEqual(status,200)
            self.assertEqual(result,{'audio_b64':self.answer['audio_b64'],'mime':'audio/wav'})
            for extra in ({'text':'Private words'},{'voice':'edited'},{'format':'mp3'}):
                status,res=self.send('/v1/speak',{**self.ask,**extra});self.assertNotEqual(status,200);self.assertNotIn('Private',str(res))
    def test_exact_asr_has_no_profile_identifiers(self):
        self.assertEqual(self.send('/v1/transcribe',self.answer),(200,{'text':'Fictional answer.'}));self.assertEqual(self.sent,[self.b])
    def test_deny_extra_fields_wrong_origin_and_bad_audio_before_dispatch(self):
        for h in [{'Origin':'https://example.test'},{'Host':'example.test'},{'Content-Type':'text/plain'}]:
            self.assertNotEqual(self.send('/v1/transcribe',self.answer,h)[0],200)
        for bad in [{'user':'id'}, {'sample_rate':16000},{'audio_b64':'oops'},{'model':'wrong'},{'keep':True}]:
            self.assertNotEqual(self.send('/v1/transcribe',{**self.answer,**bad})[0],200)
        self.assertNotEqual(self.send('/v1/transcribe',self.answer,root='')[0],200)
        self.assertNotEqual(self.send('/v1/transcribe?x',self.answer)[0],200);self.assertEqual(self.sent,[])
    def test_no_transcript_or_engine_error_leaks_on_failure(self):
        with pair.serve({},lambda b: (_ for _ in ()).throw(v.Unavailable('private test detail'))) as root:
            self.base=urllib.parse.urlsplit(root); code,d=self.send('/v1/transcribe',self.answer)
            self.assertEqual(code,503);self.assertNotIn('private',str(d))
    def test_offline_playback_rejects_transcription_and_stays_local(self):
        with patch.object(v,'request',side_effect=AssertionError('unexpected network')):
            with pair.serve({self.ask['text']:self.b},None,playback_port=0) as base:
                self.base=urllib.parse.urlsplit(base)
                self.assertEqual(self.base.hostname,'127.0.0.1');self.assertFalse(self.base.path)
                self.assertNotIn('asr_route',self.send('/health')[1])
                self.assertEqual(self.send('/v1/speak',self.ask)[0],200)
                self.assertEqual(self.send('/v1/transcribe',self.answer)[0],404)
            with self.assertRaises(ValueError):
                with pair.serve({},self.recognize,playback_port=0):pass

    def test_integrity_checked_at_load(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); sample=r/'goal.wav'; sample.write_bytes(self.b); line='Approved question?'
            file=r/'manifest.json';file.write_text(json.dumps({'source_sha256':v.FLOW_SHA,'selected':{'goal':{'engine':'vox','prompt':line,'sha256':v.digest(self.b),'take':1}},'tests':[{'engine':'vox','id':'goal','sha256':v.digest(self.b),'match':True,'take':1}],'route':v.ROW,'models':{'vox':v.VOX,'a speech model':v.SPEECH_MODEL}}))
            pin=v.digest(file.read_bytes());self.assertEqual(pair.load(r,{'goal':line},pin),{line:self.b})
            with self.assertRaises(ValueError):pair.load(r,{'goal':line},'0'*64)
            with self.assertRaises(ValueError):pair.load(r,{'goal':'changed'},pin)
            sample.write_bytes(wav(16000))
            with self.assertRaises(ValueError):pair.load(r,{'goal':line},pin)
