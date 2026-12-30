#!/usr/bin/env python3
"""Parent-only generated-public AI probe. Worker native status: NOT_EXECUTED.

No model/info, metadata key roundtrips, catalog-health inference, patient input,
service changes, GPU bypass, response text or credential output. Default refuses.
The parent supplies a sealed key path and its independently obtained SHA256 in
BALM_PUBLIC_PROBE_KEY_SHA256 (never the key itself on argv/stdout).

What it proves: with the pins production runs on, the real AIClient gets a known
answer for text chat and for vision from the gate deployment each alias is pinned
to, on the approved host. Since ERRATA E17 those pins differ: text chat defaults to
chat-model (Flash B/C/D) and vision stays on
chat-model-longctx (Flash C). The probe follows them. A chat pin
of the 512k alias is still accepted, because an existing production env file may
carry it. The probe asks for the client's default output limit, as the product
does: the models think before they answer, and a small limit is a cut-off reply.
The literals below are the probe's own copy of the pins, on purpose; a test holds
them equal to the product's.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
from urllib.parse import urlsplit

CHAT_PIN = 'chat-model'           # the text-chat default since ERRATA E17
VISION_PIN = 'chat-model-longctx'    # vision, and the chat pin of an older env file
CHAT_PINS = (CHAT_PIN, VISION_PIN)
# Independent copy of the public example identities; keep aliases disjoint.
DEPLOYMENTS = {
    CHAT_PIN: ('demo-chat-a', 'demo-chat-b', 'demo-chat-c'),
    VISION_PIN: ('demo-vision',),
}


class ProbeRefused(Exception):
    pass


def preflight(*, root: Path, base: str, approved_origin: str, key_hash: str,
              chat_model: str, vision_model: str, native_authorized: bool) -> str:
    # This is a transfer helper, not permission to call any endpoint from a seat.
    if not native_authorized or platform.system() != 'Linux':
        raise ProbeRefused('native_parent_authorization_required')
    # text chat: the default alias or the older 512k pin; vision: the 512k alias only
    if chat_model not in CHAT_PINS or vision_model != VISION_PIN:
        raise ProbeRefused('model_pin_mismatch')
    if not re.fullmatch('[0-9a-f]{64}', key_hash):
        raise ProbeRefused('credential_binding_unset')
    sys.path.insert(0, str(root.resolve()))
    from balm.core.config import host_port_of
    try:
        hp = host_port_of(base)
        host_port_of(approved_origin)
        b, a = urlsplit(base), urlsplit(approved_origin)
        if (b.scheme, b.netloc) != (a.scheme, a.netloc) or b.path not in ('', '/') or b.query:
            raise ProbeRefused('approved_gate_origin_mismatch')
        if a.path not in ('', '/') or a.query:
            raise ProbeRefused('approved_gate_origin_mismatch')
    except ProbeRefused:
        raise
    except Exception:
        raise ProbeRefused('invalid_gate_origin') from None
    return hp


def load_parent_key(path: Path, expected_hash: str) -> str:
    # Executed by parent only. Refuse unset/mismatched key BEFORE a request.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) not in (0o400, 0o600):
                raise ProbeRefused('credential_file_policy')
            raw = f.read(8193)
        if not raw or len(raw) > 8192 or hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ProbeRefused('credential_binding_mismatch')
        key = raw.decode('ascii').strip()
        if not key or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in key):
            raise ProbeRefused('credential_format')
        return key
    except ProbeRefused:
        raise
    except Exception:
        raise ProbeRefused('credential_file_unavailable') from None


def fixture_png() -> bytes:
    # Wholly generated public geometric fixture, no supplied patient files.
    from PIL import Image, ImageDraw
    image = Image.new('RGB', (160, 120), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 70, 70), fill='red')
    draw.ellipse((90, 10, 150, 70), fill='blue')
    draw.text((10, 90), 'PUBLIC FIXTURE 731', fill='black')
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()


def run_generated_probe(settings, *, credential: str, transport=None) -> dict:
    """Actual AIClient + dispatcher. Optional transport is synthetic tests only."""
    import httpx
    from balm.core import ai
    root = Path(ai.__file__).resolve().parents[2]
    png = fixture_png()
    observations = []
    original_client = ai.httpx.Client
    original_auth, original_settings = ai._auth_header, ai._SETTINGS
    original_audit = ai._audit_call

    def observe(response):
        mid = response.headers.get('x-litellm-model-id')
        upstream = response.headers.get('x-litellm-model-api-base', '')
        requested = json.loads(response.request.content).get('model')
        # Verify actual upstream attribution, not an operator-copied catalog.
        try:
            host = urlsplit(upstream).hostname
        except ValueError:
            host = None
        # Both approved example hosts are fixtures, not live deployment details.
        # an alias may have other deployments behind it, and a reply from any
        # of them (or from another host) is a mismatch, never a pass.
        if requested in DEPLOYMENTS and (mid not in DEPLOYMENTS[requested]
                                         or host not in ('model.example.test', 'alternate.example.test')):
            raise ProbeRefused('serving_attribution_mismatch')
        if not isinstance(mid, str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,128}', mid):
            raise ProbeRefused('serving_model_id_unavailable')
        observations.append({'status': response.status_code, 'model_id': mid,
                             'upstream_base_sha256': hashlib.sha256(upstream.encode()).hexdigest()})

    def client_factory(*args, **kwargs):
        kwargs['event_hooks'] = {'response': [observe]}
        if transport is not None:
            kwargs['transport'] = transport
        return original_client(*args, **kwargs)

    try:
        ai.configure(settings)
        ai._auth_header = lambda: {'Authorization': 'Bearer ' + credential}
        # No application/clinical DB or synthetic audit rows are created by this probe.
        ai._audit_call = lambda *args, **kwargs: None
        ai.httpx.Client = client_factory
        client = ai.AIClient(settings)
        # No output limit of its own (ERRATA E17): the client's default, as the product sends it.
        chat = client.chat([{'role': 'user', 'content': 'Reply with exactly PUBLIC731.'}],
                           temperature=0, purpose='probe.public_chat', user_id='public_probe')
        if chat.text.strip() != 'PUBLIC731':
            raise ProbeRefused('chat_known_answer_mismatch')
        vision = client.vision(png, 'Describe only the two shapes and their colors, and transcribe the printed fixture number.',
                               purpose='probe.public_vision', user_id='public_probe')
        words = vision.text.lower()
        if not all(s in words for s in ('red', 'blue', '731')) or not ('square' in words or 'rectangle' in words) or not ('circle' in words or 'ellipse' in words):
            raise ProbeRefused('vision_known_answer_mismatch')
        # Embedding availability is an actual request, never a catalog inference.
        vectors = client.embed(['PUBLIC FIXTURE 731'], purpose='probe.public_embed', user_id='public_probe')
        return {'status': 'PASS_GENERATED_PUBLIC_ONLY', 'native': transport is None,
                'models': {'chat': chat.model, 'vision': vision.model, 'embed': ai.MODELS['embed'],
                           'rerank_alias': 'reranking-model'},
                'model_id': getattr(chat, 'model_id', None),
                'vision_model_id': getattr(vision, 'model_id', None), 'observations': observations,
                'counts': {'requests': len(observations), 'vectors': len(vectors), 'dimensions': len(vectors[0])},
                'hashes': {'fixture_png': hashlib.sha256(png).hexdigest(),
                           'chat_text': hashlib.sha256(chat.text.encode()).hexdigest(),
                           'vision_text': hashlib.sha256(vision.text.encode()).hexdigest(),
                           'ai_source': hashlib.sha256((root/'balm/core/ai.py').read_bytes()).hexdigest()},
                'rerank_serving': 'NOT_EXECUTED', 'cache_disabled_native_policy': 'PARENT_GATE',
                'embedding_upstream_native_policy': 'PARENT_GATE'}
    finally:
        ai.httpx.Client = original_client
        ai._auth_header, ai._SETTINGS = original_auth, original_settings
        ai._audit_call = original_audit


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--base', default='')
    parser.add_argument('--approved-gate-origin', default='')
    parser.add_argument('--key-file', type=Path)
    parser.add_argument('--chat-model', default='')
    parser.add_argument('--vision-model', default='')
    parser.add_argument('--execute-native-public-only', action='store_true')
    args = parser.parse_args(argv)
    try:
        hp = preflight(root=args.root, base=args.base, approved_origin=args.approved_gate_origin,
                       key_hash=os.environ.get('BALM_PUBLIC_PROBE_KEY_SHA256', ''),
                       chat_model=args.chat_model, vision_model=args.vision_model,
                       native_authorized=args.execute_native_public_only)
        if args.key_file is None:
            raise ProbeRefused('credential_file_unset')
        key = load_parent_key(args.key_file, os.environ.get('BALM_PUBLIC_PROBE_KEY_SHA256', ''))
        from balm.core.config import Settings
        settings = Settings(env='prod', ai_base=args.base, ai_allowlist=(hp,),
                            ai_chat_model=args.chat_model, ai_vision_model=args.vision_model)
        settings._check_ai_bases()
        result = run_generated_probe(settings, credential=key)
        print(json.dumps(result, sort_keys=True))
        return 0
    except ProbeRefused as exc:
        print(json.dumps({'status': 'REFUSED', 'reason': str(exc), 'native': 'NOT_EXECUTED_OR_NOT_VERIFIED'}))
        return 2
    except Exception as exc:
        # Never print exception content, provider body, headers or credential.
        print(json.dumps({'status': 'FAIL', 'exception_type': type(exc).__name__, 'native': 'NOT_VERIFIED'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
