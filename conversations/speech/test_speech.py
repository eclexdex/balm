"""Offline tests only; no real recordings or transport."""
import base64, hashlib, io, json, struct, tempfile, unittest, wave
from pathlib import Path
from unittest.mock import patch
import speech


def wav(rate=24000, secs=1):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as w:
        w.setparams((1,2,rate,0,'NONE','not compressed'))
        w.writeframes(struct.pack('<h',256)*(rate*secs))
    return buf.getvalue()

class Audio(unittest.TestCase):
    def test_stream_is_reframed_only_for_correct_engine(self):
        original=wav(); stream=bytearray(original)
        struct.pack_into('<I',stream,4,2147483647);struct.pack_into('<I',stream,40,2147483611)
        self.assertEqual(speech.pcm(bytes(stream),24000,stream=True),original)
        with self.assertRaises(ValueError):speech.pcm(bytes(stream),24000)
        with self.assertRaises(ValueError):speech.pcm(bytes(stream[:-1]),24000,stream=True)
    def test_valid_formats_and_no_ancillary_chunks(self):
        for rate in [8000,16000,24000]: self.assertEqual(speech.pcm(wav(rate),rate),wav(rate))
        extra=bytearray(wav()); extra[36:36]=b'LIST\x04\0\0\0info'; struct.pack_into('<I',extra,4,len(extra)-8)
        for b in (wav()[:-6],wav()+b'zz',b'RIFF',bytes(extra),wav(16000),wav(24000,21),wav()[:22]+b'\x02\0'+wav()[24:]):
            with self.subTest(size=len(b)), self.assertRaises(ValueError):speech.pcm(b,24000)
    def test_transcription_exact_schema(self):
        b=wav(16000); js={'mime':'audio/wav','sample_rate':16000,'language':'en','audio_b64':base64.b64encode(b).decode()}
        self.assertEqual(speech.clip(js),b)
        for bad in ({'retain_audio':True},{'language':'es'},{'sample_rate':24000},{'sample_rate':False},{'audio_b64':'x*'},{'mime':'audio/ogg'},{'url':'localhost'}):
            with self.assertRaises(ValueError):speech.clip({**js,**bad})
    def test_asr_deployment_and_errors(self):
        b=wav(16000)
        with patch.object(speech,'request',return_value=(200,'application/json',speech.ROW,b'{"text":"A sample."}')) as f:
            self.assertEqual(speech.recognize(b,'mock'), 'A sample.')
            self.assertIn(b'a speech model',f.call_args.args[2]); self.assertIn(b,f.call_args.args[2])
        for bad in [(307,'application/json',speech.ROW,b'{}'),(200,'application/json','other',b'{"text":"hi"}'),(200,'application/json',None,b'{"text":"hi"}'),(200,'application/json',speech.ROW,b'{"text":3}'),(200,'text/plain',speech.ROW,b'{}')]:
            with patch.object(speech,'request',return_value=bad) as f:
                with self.assertRaises(speech.Unavailable):speech.recognize(b,'mock')
                self.assertEqual(f.call_count,1)
    def test_missing_credential_never_opens_transport(self):
        with patch.object(speech,'request') as f:
            with self.assertRaises(speech.Unavailable):speech.recognize(wav(),'')
            f.assert_not_called()
    def test_only_render_exact_compiled_questions(self):
        with self.assertRaises(ValueError):speech.render('not-a-question', 'arbitrary text')
        with self.assertRaises(ValueError):speech.render('vox', 'arbitrary text')
    def test_comparator_preserves_negation_and_numerals(self):
        self.assertTrue(speech.same('Ask again?', 'ASK, again.'))
        self.assertFalse(speech.same('not taking', 'taking'))
        self.assertFalse(speech.same('check 40', 'check 14'))
        self.assertFalse(speech.same('2.5 mg', '25 mg'))
    def test_source_must_be_frozen(self):
        with tempfile.TemporaryDirectory() as td:
            bad=Path(td)/'fake.py';bad.write_text('ASK={"goal":"send my text"}')
            with self.assertRaises(ValueError): speech.questions(bad)
