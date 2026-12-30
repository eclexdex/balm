"""Contracts at the real release boundary, not pilot route aliases."""
from pathlib import Path
import re

BASE=Path(__file__).resolve().parents[2]


def test_private_entry_in_interview_only():
    page=(BASE/'static/lanes/interview/page.js').read_text()
    assert 'mountConversations(' in page
    assert 'unmountConversations' in page
    assert '../experiments' not in page and 'window.lab' not in page


def test_optional_speaker_has_no_access_to_member_storage():
    unit='deploy/systemd/balm-tts.service'
    assert unit in (BASE/'deploy/release-paths.txt').read_text().splitlines()
    lines=(BASE/unit).read_text().splitlines()
    assert {'IPAddressDeny=any','IPAddressAllow=localhost','PrivateDevices=yes','LimitCORE=0',
            'NoNewPrivileges=yes','ProtectHome=yes','ProtectSystem=strict','DynamicUser=yes',
            'Environment=BALM_TTS_HOST=127.0.0.1','Environment=BALM_TTS_VOICE=en'} <= set(lines)
    assert any(x.startswith('InaccessiblePaths=') and all(y in x for y in ('/etc/balm','/var/lib/balm','/var/backups')) for x in lines)
    assert 'ExecStart=/usr/bin/python3 -IB /opt/balm/current/deploy/voice/tts_server.py' in lines
    assert not any('balm.env' in x for x in lines)


def test_release_membership_and_routes():
    lines=(BASE/'deploy/release-paths.txt').read_text().splitlines()
    for p in ('static/lanes/interview/conversations.js','static/lanes/interview/conversations.css',
              'balm/lanes/interview/appointments.py','balm/lanes/interview/commons_client.py',
              'balm/lanes/interview/conversation.py','balm/lanes/interview/conversation_flow.py',
              'deploy/voice/tts_server.py'):
        assert lines.count(p)==1
    assert not any(n.startswith('experiments/') for n in lines)
    paths=(BASE/'deploy/api-routes.txt').read_text().splitlines()
    assert 'GET /api/interview/conversations 401,403' in paths
    assert 'POST /api/interview/step 401,403' in paths
