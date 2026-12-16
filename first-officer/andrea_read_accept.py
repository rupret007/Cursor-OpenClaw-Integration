"""Fixed, read-only protocol checks for the isolated checkpoint service."""
import asyncio
import hmac
import json
import secrets
import sys
import time

from andrea_read_probe import service_config, unique_fields
from text_bridge import PATH, ReadBridge, TailnetConnection, encode, require, sign


def check_denials(client):
    # Never accept an operation, arbitrary identifier or endpoint from the operator.
    other = "bb:iMessage;-;scope-check@example.invalid"
    require(client.chat != other)
    health = encode({"op": "health"})
    outside = encode({"op": "read_chat", "chat": other})

    def frame(body):
        stamp, nonce = str(int(time.time())), secrets.token_hex(16)
        mac = sign(client.key, "andrea/request/v1", "POST", PATH, stamp, nonce, body)
        return body.encode(), {"Content-Type": "application/json", "X-Andrea-Time": stamp,
                               "X-Andrea-Nonce": nonce, "X-Andrea-Mac": mac}

    def exchange(packet, denied):
        body, headers = packet
        connection = TailnetConnection(client.peer, 38741, timeout=12, source_address=(client.local, 0))
        try:
            connection.request("POST", PATH, body, headers)
            response = connection.getresponse()
            if denied:
                require(response.status == 403 and response.read(1) == b"")
                return
            require(response.status == 200)
            data = response.read(1025)
            require(0 < len(data) <= 1024)
            raw = data.decode("utf-8")
            expected = sign(client.key, "andrea/response/v1", headers["X-Andrea-Mac"], raw)
            require(hmac.compare_digest(expected, response.getheader("X-Andrea-Mac", "")))
            envelope = json.loads(raw, object_pairs_hook=unique_fields)
            require(isinstance(envelope, dict) and set(envelope) == {"value"})
            value = envelope["value"]
            require(isinstance(value, dict) and value.get("connected") is True
                    and value.get("writeConfigured") is False)
        finally:
            connection.close()

    first = frame(health)
    started = time.monotonic()
    exchange(first, False)
    exchange(first, True)
    # Expiration must not explain the refusal.
    require(time.monotonic() - started < 20 and
            0 <= int(time.time()) - int(first[1]["X-Andrea-Time"]) < 20)
    damaged = frame(health)
    original = damaged[1]["X-Andrea-Mac"]
    damaged[1]["X-Andrea-Mac"] = ("1" if original[0] == "0" else "0") + original[1:]
    exchange(damaged, True)
    exchange(frame(outside), True)


def verify(config, endpoints):
    require(endpoints == [config["ANDREA_BRIDGE_BIND"], config["ANDREA_BRIDGE_PEER"]])
    client = ReadBridge(config)
    check_denials(client)
    # A fresh authenticated positive control follows the refusals.
    rows = asyncio.run(client.self_history())
    require(1 <= len(rows) <= 30)


if __name__ == "__main__":
    try:
        verify(service_config(), sys.stdin.read(64).splitlines())
        print("verified")
    except Exception:
        raise SystemExit("Read acceptance unavailable") from None
