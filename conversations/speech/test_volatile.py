"""Only the synthetic voice pack. No real microphone. One test may call the local QA runner."""
import os,unittest,struct,json,subprocess,time
from pathlib import Path
from unittest.mock import patch
import volatile

FIX=Path(__file__).resolve().parent.parent/'Voices'
if not FIX.is_dir() and os.environ.get('BALM_VOICE_FIXTURES_DIR'):FIX=Path(os.environ['BALM_VOICE_FIXTURES_DIR']).expanduser()

class Protocol(unittest.TestCase):
    def test_malformed_response_or_missing_exit_is_not_a_transcript(self):
        good=b'{"text":"Sample."}'
        self.assertEqual(volatile.decode(good,0),'Sample.')
        for msg,code in ((good,1),(good,None),(b'{"text":"a","debug":"x"}',0),(b'{}',0),(b'{"text":"a","text":"b"}',0),(b'junk',0),(b'{"text":"abc\\u0000"}',0)):
            with self.subTest(code=code), self.assertRaises(volatile.Failed):volatile.decode(msg,code)
    def test_refuse_non_audio_before_process(self):
        with patch('volatile.subprocess.Popen') as create:
            for data in (b'',b'RIFF'*5000,(FIX/'fixture.wav').read_bytes()+b'append'):
                with self.assertRaises(ValueError):volatile.transcribe(data)
            create.assert_not_called()
    def test_readiness_requires_protected_memory_and_isolation(self):
        for reply in (b'',b'READY',b'{"locked":true}',b'{"pid":1,"locked":false,"ready":true}'):
            with self.assertRaises(volatile.Failed):volatile.check_ready(reply)
    def test_no_user_data_in_process_arguments(self):
        command=volatile.command()
        self.assertTrue('StrictHostKeyChecking=yes' in command and 'BatchMode=yes' in command)
        self.assertNotIn('fixture.wav',str(command)); self.assertNotIn('appointment.',str(command));self.assertNotIn('LITELLM_API_KEY',str(command))

@unittest.skipUnless(os.environ.get('BALM_SYNTHETIC_ZED')=='1','explicit synthetic run only')
class SyntheticZed(unittest.TestCase):
    def test_known_audio_and_reap(self):
        import speech
        begin=time.monotonic();stats={}; text=volatile.transcribe((FIX/'fixture.wav').read_bytes(),evidence=stats)
        self.assertTrue(speech.same(text,speech.FIXTURE));self.assertTrue(stats['exited']);self.assertEqual(stats['rc'],0)
        self.assertTrue(stats['deny_open'] and stats['deny_socket'] and stats['locked'] and stats['nondumpable']);print('synthetic match; status only:',stats,round(time.monotonic()-begin,3))
