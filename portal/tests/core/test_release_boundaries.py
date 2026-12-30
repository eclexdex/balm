"""Offline checks for the redistributable configuration, not live endpoints."""
from balm.core.ai import DEPLOYMENT_IDS, MODELS, RETRIEVAL_IDS
from balm.lanes.interview.commons_client import private_ip


def test_model_roles_remain_distinguishable():
    assert MODELS['embed'] != MODELS['rerank']
    assert RETRIEVAL_IDS[MODELS['embed']] != RETRIEVAL_IDS[MODELS['rerank']]
    assert set(DEPLOYMENT_IDS[MODELS['chat']]).isdisjoint(DEPLOYMENT_IDS[MODELS['vision']])
    assert all(ids and len(ids) == len(set(ids)) for ids in DEPLOYMENT_IDS.values())


def test_calendar_cidr_constants_are_valid_and_bounded():
    # Reserved ranges only. No packets are sent.
    for ip in ('127.0.0.1', '10.0.0.1', '172.16.0.1', '172.31.255.254',
               '192.168.0.1', '100.64.0.1', '100.127.255.254'):
        assert private_ip(ip)
    for ip in ('192.0.2.1', '198.51.100.1', '203.0.113.1', '::1', '2001:db8::1'):
        assert not private_ip(ip)
