"""Strict, outbound-only private calendar client. No browser cookies or patient data."""
from __future__ import annotations
import hashlib
import hmac
import http.client
import ipaddress
import json
from pathlib import Path
import re
import ssl
from urllib.parse import urlsplit
from balm.core.web import ApiError

CODE = re.compile(r'[a-f0-9]{64}')
PROTOCOL = 'balm-private-v1'
OPS = {
    'pair': {'starter', 'code'}, 'list': {'binding'}, 'unlink': {'binding'},
    'redeem': {'binding', 'code'}, 'check': {'binding','slot','lease','rev'},
    'fence': {'binding','slot','lease','rev'},
}


def identifier(x):
    return isinstance(x, str) and bool(CODE.fullmatch(x))


def private_ip(host):
    addr = ipaddress.ip_address(host)
    return addr.version == 4 and any(addr in ipaddress.ip_network(cidr) for cidr in
        ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10'))


class Client:
    def __init__(self, config):
        if set(config) != {'tenant','origin','endpoint','ca','cert','key','peer_sha256'}:
            raise ValueError('invalid appointment settings')
        self.tenant = config['tenant']
        self.portal = config['origin']
        endpoint = urlsplit(config['endpoint'])
        if (not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}',self.tenant) or
                not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',self.portal) or
                endpoint.scheme != 'https' or not endpoint.hostname or not private_ip(endpoint.hostname)
                or not endpoint.port or config['endpoint'] != f'https://{endpoint.hostname}:{endpoint.port}'
                or not identifier(config['peer_sha256'])):
            raise ValueError('invalid private calendar peer')
        for name in ('ca','cert','key'):
            path = Path(config[name])
            if not path.is_absolute() or not path.is_file() or path.is_symlink():
                raise ValueError('absolute certificate paths required')
            if name == 'key' and path.stat().st_mode & 0o077:
                raise ValueError('private client key required')
        self.pin = config['peer_sha256']
        self.host, self.port = endpoint.hostname, endpoint.port
        self.identity = self.tenant + '|' + self.portal + '|' + self.pin
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_3
        self.tls.load_verify_locations(cafile=config['ca'])
        self.tls.load_cert_chain(config['cert'],config['key'])

    def exchange(self, op, **fields):
        # This allowlist is also the complete egress schema. No general proxy.
        if op not in OPS or set(fields) != OPS[op] or any(
            (type(v) is not int or v < 0) if k == 'rev' else not identifier(v)
            for k, v in fields.items()):
            raise ApiError('appointment_invalid',400)
        conn = http.client.HTTPSConnection(self.host,self.port,timeout=3,context=self.tls)
        try:
            conn.connect()
            der = conn.sock.getpeercert(binary_form=True)
            if not der:
                raise ApiError('calendar_unavailable',503)
            actual = hashlib.sha256(der).hexdigest()
            if not hmac.compare_digest(self.pin,actual):
                raise ApiError('calendar_unavailable',503)
            payload = json.dumps({'protocol':PROTOCOL,'tenant':self.tenant,'body':dict(op=op,**fields)}).encode()
            conn.request('POST','/private/v1',body=payload,headers={'Content-Type':'application/json','Connection':'close'})
            r = conn.getresponse()
            if r.status in (403,404,409,410):
                raise ApiError('appointment_denied' if r.status!=409 else 'appointment_conflict',r.status)
            if r.status!=200 or r.getheader('Content-Type')!='application/json':
                raise ValueError('invalid response')
            result = json.loads(r.read(65537))
            if not isinstance(result,dict) or result.get('tenant')!=self.tenant or result.get('protocol')!=PROTOCOL or not isinstance(result.get('body'),dict):
                raise ValueError('invalid scope')
            return result['body']
        except (OSError,ValueError,http.client.HTTPException,RecursionError):
            raise ApiError('calendar_unavailable',503) from None
        finally:
            conn.close()
