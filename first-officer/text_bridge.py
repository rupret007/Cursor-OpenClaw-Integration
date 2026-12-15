"""Private Mini client. No proxies, redirects, DNS names, provider credentials or retries."""

import asyncio
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import time

from text_approvals import SIGNATURE
from standby_telegram import positive_id

LIMIT = 524288
PATH = "/v1/texts"
TAILNET = ipaddress.IPv4Network((0x64400000, 10))  # RFC 6598 shared address space


def require(ok):
    if not ok:
        raise ValueError("Private bridge unavailable")


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sign(key, *parts):
    return hmac.digest(key.encode(), "\n".join(parts).encode(), "sha256").hex()


class TailnetConnection(http.client.HTTPConnection):
    def connect(self):
        with_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock = with_socket
        self.sock.settimeout(self.timeout)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tailscale0")
        self.sock.bind(self.source_address)
        self.sock.connect((self.host, self.port))


class TextBridge:
    def __init__(self, owner, env=None):
        env = os.environ if env is None else env
        self.owner = owner
        self.peer = env.get("ANDREA_BRIDGE_PEER", "")
        self.local = env.get("ANDREA_BRIDGE_BIND", "")
        self.key = env.get("ANDREA_BRIDGE_KEY", "")
        self.approval = env.get("ANDREA_TEXT_APPROVAL_KEY", "")
        require(positive_id(owner) and env.get("ANDREA_BRIDGE_ENABLED") == "1"
                and self.peer != self.local and re.fullmatch("[0-9a-f]{64}", self.key)
                and self.approval != self.key)
        for address in (self.peer, self.local):
            try:
                require(ipaddress.IPv4Address(address) in TAILNET)
            except ValueError:
                raise ValueError("Invalid tailnet endpoint") from None

    def _exchange(self, request):
        body = encode(request)
        require(len(body.encode()) <= 32768)
        stamp, nonce = str(int(time.time())), secrets.token_hex(16)
        mac = sign(self.key, "andrea/request/v1", "POST", PATH, stamp, nonce, body)
        conn = TailnetConnection(self.peer, 38741, timeout=15, source_address=(self.local, 0))
        try:
            conn.request("POST", PATH, body.encode(), {"Content-Type": "application/json",
                         "X-Andrea-Time": stamp, "X-Andrea-Nonce": nonce, "X-Andrea-Mac": mac})
            response = conn.getresponse()
            require(response.status == 200)
            data = response.read(LIMIT + 1)
            require(len(data) <= LIMIT)
            raw = data.decode()
            expected = sign(self.key, "andrea/response/v1", mac, raw)
            require(hmac.compare_digest(expected, response.getheader("X-Andrea-Mac", "")))
            return json.loads(raw)["value"]
        except Exception:
            raise RuntimeError("Private bridge unavailable") from None
        finally:
            conn.close()

    async def call(self, op, **fields):
        return await asyncio.to_thread(self._exchange, {"op": op, **fields})

    async def find_chat(self, query):
        matches = await self.call("find_chat", query=query)
        require(isinstance(matches, list))
        return matches

    async def read_chat(self, chat):
        rows = await self.call("read_chat", chat=chat)
        require(isinstance(rows, list) and len(rows) <= 30)
        return rows

    async def submit(self, draft):
        require(re.fullmatch("[0-9a-f]{64}", self.approval) and positive_id(draft.card_id)
                and draft.message > draft.card_id and draft.expires - 900 <= draft.approved_at
                <= time.time() < min(draft.expires, draft.approved_at + 60))
        payload = encode(dict(owner=str(self.owner), approval=draft.approval, chat=draft.chat,
                              title=draft.title, text=draft.text, expires=draft.expires,
                              approvedAt=draft.approved_at, card=draft.card_id, message=draft.message,
                              command="send", asMe=not draft.text.endswith("\n" + SIGNATURE)))
        return await self.call("send_text", payload=payload,
                               proof=sign(self.approval, "andrea/send/v1", payload))

    async def lookup(self, chat, receipt):
        require(isinstance(receipt, str) and receipt.startswith("bb:") and len(receipt) > 3)
        rows = await self.read_chat(chat)
        matches = [row for row in rows if row.get("id") == receipt]
        if len(matches) == 1:
            row = matches[0]
            return dict(chat=chat, guid=receipt, text=row.get("text"), isFromMe=row.get("fromMe"))
        return None


if __name__ == "__main__":
    try:
        status = TextBridge(int(os.environ["ANDREA_TEXT_OWNER"]))._exchange({"op": "health"})
        require(status.get("connected") is True)
        print("connected; writes configured" if status.get("writeConfigured") is True else "connected; read-only")
    except Exception:
        raise SystemExit("Private bridge unavailable") from None
