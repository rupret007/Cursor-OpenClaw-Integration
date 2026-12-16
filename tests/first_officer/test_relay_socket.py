"""Linux socket activation for the private gateway. Never touch test runner fd 3."""
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import text_gateway as relay


@pytest.fixture
def activation(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "getuid", lambda: 60001, raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: 60001, raising=False)
    monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
    monkeypatch.setenv("LISTEN_FDS", "1")
    monkeypatch.setenv("LISTEN_FDNAMES", "andrea-private")
    monkeypatch.setattr(relay, "run", Mock())


@pytest.mark.parametrize("key,value", [
    ("LISTEN_PID", "0"), ("LISTEN_FDS", "2"), ("LISTEN_FDS", "0"),
    ("LISTEN_FDNAMES", "unknown"), ("LISTEN_FDNAMES", ""),
])
def test_requires_exact_activation(activation, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        relay.main(["--isolated", "--socket"])
    relay.run.assert_not_called()


@pytest.mark.parametrize("args", [[], ["--isolated"], ["--socket"]])
def test_never_fallback_to_bind(activation, args):
    with pytest.raises(ValueError):
        relay.main(args)
    relay.run.assert_not_called()


def test_adopts_only_valid_descriptor(activation):
    with patch.object(socket, "socket") as factory, patch.object(relay, "validate_listener") as validate:
        listener = factory.return_value
        listener.__enter__.return_value = listener
        relay.main(["--isolated", "--socket"])
        factory.assert_called_once_with(fileno=3)
        validate.assert_called_once_with(listener)
        listener.set_inheritable.assert_called_once_with(False)
        relay.run.assert_called_once_with(True, listener)
        assert not set(relay.ACTIVATION).intersection(os.environ)


def test_bad_descriptor_closed_before_api(activation):
    with patch.object(socket, "socket") as factory, patch.object(relay, "validate_listener", side_effect=ValueError):
        with pytest.raises(ValueError):
            relay.main(["--isolated", "--socket"])
        factory.return_value.close.assert_called_once()
        relay.run.assert_not_called()


@pytest.mark.parametrize("error", ["address", "port", "ipv6", "udp", "protocol", "inactive", "same-network"])
def test_listener_identity(error):
    listener = Mock(family=socket.AF_INET, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    listener.getsockname.return_value = relay.ADDRESS
    listener.getsockopt.return_value = 1
    if error == "address":
        listener.getsockname.return_value = ("0.0.0.0", 38742)
    elif error == "port":
        listener.getsockname.return_value = ("127.0.0.1", 80)
    elif error == "ipv6":
        listener.family = socket.AF_INET6
    elif error == "udp":
        listener.type = socket.SOCK_DGRAM
    elif error == "protocol":
        listener.proto = 0
    elif error == "inactive":
        listener.getsockopt.return_value = 0
    with patch.object(relay, "network_cookie", return_value=b"same-net"), pytest.raises(ValueError):
        relay.validate_listener(listener)


def test_http_server_does_not_rebind():
    api = SimpleNamespace(bot_id=123456, _token="upstream-fixture")
    with socket.socket() as inherited, patch.object(relay.Loopback, "server_bind", side_effect=AssertionError):
        with relay.Loopback(api, object(), "123456:" + "X" * 40, inherited) as server:
            assert server.socket is inherited and server.server_address == relay.ADDRESS
        assert inherited.fileno() == -1
