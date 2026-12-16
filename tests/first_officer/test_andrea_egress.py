import ipaddress
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2] / "first-officer"
sys.path.insert(0, str(ROOT))
import andrea_egress as policy

PEER = str(policy.SHARED[2])


def test_alias_cannot_extend_lifetime():
    ips, ttl = policy.parse("example.org", "A", "example.org. 9 IN CNAME edge.example.org.\n"
                            "edge.example.org. 99 IN A 1.1.1.1")
    assert ips == {ipaddress.ip_address("1.1.1.1")} and ttl == 9


@pytest.mark.parametrize("record", [
    "example.org. 60 IN CNAME example.org.", "other.org. 60 IN A 1.1.1.1",
    "example.org. 30 IN AAAA ::1", "example.org. 1 IN A 127.0.0.53",
    f"example.org. 1 IN A {PEER}", "example.org. 1 IN A 224.0.0.1",
    "example.org. 1 IN A 192.0.2.10", "example.org. 1 IN A 1.1.1.1 ;",
    "example.org. 3 IN A 1.1.1.1\nexample.org. 3 IN CNAME other.org.",
])
def test_reject_untrusted_answer(record):
    with pytest.raises(ValueError):
        policy.parse("example.org", "A", record)


def test_dns_age_excludes_expired_values_and_bounds_peer():
    pools = {"model": {ipaddress.ip_address("1.1.1.1"): 5.5},
             "relay": {ipaddress.ip_address("8.8.8.8"): 13.8}}
    batch, grants, delay = policy.update(pools, PEER, 6)
    assert "1.1.1.1" not in batch and "8.8.8.8 timeout 7s" in batch
    assert grants == {"model": [], "relay": ["8.8.8.8/32", PEER + "/32"]}
    assert delay == 3
    with pytest.raises(ValueError):
        policy.update(pools, "127.0.0.1", 6)


def test_missing_hostname_prevents_readiness(monkeypatch):
    def lookup(*args):
        if "auth.openai.com." in args or "AAAA" in args:
            return ""
        return args[3] + " 30 IN A 1.1.1.1"
    monkeypatch.setattr(policy, "run", lookup)
    pools, until = policy.resolve()
    assert all(pools.values()) and until == 0


def test_policy_scoped_and_applies_to_established_connections():
    rules = policy.layout()
    assert "ct state" not in rules and "policy accept" in rules
    assert rules.count("socket cgroupv2 level 1") == 2
    assert rules.count(" drop") == 2
    assert 'relay ip daddr @mini oifname "tailscale0" tcp dport 38741 accept' in rules
    assert rules.count("38741") == 1
    assert "flush ruleset" not in rules and "delete table" not in rules
    for role, unit in policy.SLICES.items():
        assert f'"{unit}" jump {role}' in rules
        assert f"{role} ip daddr @{role}4 tcp dport 443 accept" in rules


def test_no_slice_grant_after_filter_failure(monkeypatch):
    monkeypatch.setattr(policy.os, "getuid", lambda: 0)
    monkeypatch.setattr(policy.Path, "is_file", lambda _: True)
    monkeypatch.setattr(policy, "slices", lambda: (3, 4))
    monkeypatch.setattr(policy, "run", lambda *args: "dev tailscale0")
    monkeypatch.setattr(policy, "resolve", lambda: ({"model": {}, "relay": {}}, 0))
    monkeypatch.setattr(policy, "nft", Mock(side_effect=[None, OSError()]))
    grant = Mock()
    monkeypatch.setattr(policy, "grant", grant)
    with pytest.raises(OSError):
        policy.serve(PEER, Mock())
    grant.assert_not_called()


def test_cleanup_attempts_both_slices(monkeypatch):
    grant = Mock(side_effect=[subprocess.TimeoutExpired("test", 1), None])
    monkeypatch.setattr(policy, "grant", grant)
    with pytest.raises(ValueError):
        policy.main(["--clear-grants"])
    assert grant.call_count == 2
