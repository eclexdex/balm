"""Dedicated BALM target unit policy, backed by native Linux parser evidence."""
import configparser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def unit(name):
    parsed = configparser.ConfigParser(interpolation=None, strict=False)
    parsed.read(ROOT / "deploy/systemd" / name)
    return parsed


def test_restart_limits_are_in_the_native_unit_section():
    parsed = unit("balm-portal.service")
    assert parsed["Unit"].get("StartLimitIntervalSec") == "60"
    assert parsed["Unit"].get("StartLimitBurst") == "10"
    assert "StartLimitIntervalSec" not in parsed["Service"]
    assert "StartLimitBurst" not in parsed["Service"]


@pytest.mark.parametrize("name", ["balm-portal.service", "balm-anchor.service", "balm-backup.service"])
def test_private_payload_units_disable_core_dumps(name):
    assert unit(name)["Service"].get("LimitCORE") == "0"


def test_dedicated_target_capacity_is_single_worker_noswap_and_reviewed_headroom():
    service = unit("balm-portal.service")["Service"]
    assert "--workers 1" in service["ExecStart"]
    assert service.get("MemoryHigh") == "2400M"
    assert service.get("MemoryMax") == "3G"
    assert service.get("MemorySwapMax") == "0"
