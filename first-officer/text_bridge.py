"""Private Mini client. No proxies, redirects, DNS names, provider credentials or retries."""

import asyncio
from datetime import datetime
import sys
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


class _Transport:
    def __init__(self, env):
        self.peer = env.get("ANDREA_BRIDGE_PEER", "")
        self.local = env.get("ANDREA_BRIDGE_BIND", "")
        self.key = env.get("ANDREA_BRIDGE_KEY", "")
        require(env.get("ANDREA_BRIDGE_ENABLED") == "1"
                and self.peer != self.local and re.fullmatch("[0-9a-f]{64}", self.key)
                and env.get("ANDREA_TEXT_APPROVAL_KEY") != self.key)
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


class ReadBridge(_Transport):
    """Only the configured direct self thread. Never accept a write credential."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        super().__init__(env)
        require(not env.get("ANDREA_TEXT_APPROVAL_KEY") and not env.get("ANDREA_TEXT_OWNER")
                and env.get("ANDREA_BRIDGE_SEND", "0") in ("", "0"))
        self.query = env.get("ANDREA_SELF_CONTACT", "").strip()
        self.chat = "bb:" + env.get("ANDREA_BRIDGE_CHATS", "")

    def _exchange(self, request):
        if request != {"op": "health"}:
            require(self.query and re.fullmatch(r"bb:iMessage;-;[^,;\s]+", self.chat))
            require(request == {"op": "find_chat", "query": self.query}
                    or request == {"op": "read_chat", "chat": self.chat})
        return super()._exchange(request)

    async def health(self):
        status = await self.call("health")
        require(isinstance(status, dict) and status.get("connected") is True
                and status.get("writeConfigured") is False)

    async def self_history(self):
        await self.health()
        hits = await self.find_chat(self.query)
        require(len(hits) == 1 and hits[0].get("chatJid") == self.chat
                and hits[0].get("isGroup") is False
                and hits[0].get("name") == self.query)
        rows = await self.read_chat(self.chat)
        seen = set()
        previous = None
        for row in rows:
            uid = row["id"]
            stamp = datetime.fromisoformat(row["timestamp"])
            require(stamp.tzinfo and (previous is None or previous <= stamp)
                    and isinstance(uid, str) and uid.startswith("bb:") and len(uid) > 3
                    and uid not in seen and isinstance(row["fromMe"], bool)
                    and isinstance(row["author"], str) and row["author"].strip()
                    and isinstance(row["text"], str))
            seen.add(uid)
            previous = stamp
        return rows


class TextBridge(_Transport):
    def __init__(self, owner, env=None):
        env = os.environ if env is None else env
        super().__init__(env)
        require(positive_id(owner))
        self.owner = owner
        self.approval = env.get("ANDREA_TEXT_APPROVAL_KEY", "")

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


def probe(args):
    if args == ["--self-check"]:
        rows = asyncio.run(ReadBridge().self_history())
        require(rows)
        print(f"connected; read-only; verified rows={len(rows)}")
    elif args == ["--read-health"]:
        asyncio.run(ReadBridge().health())
        print("connected; read-only")
    else:
        require(not args)
        status = TextBridge(int(os.environ["ANDREA_TEXT_OWNER"]))._exchange({"op": "health"})
        require(status.get("connected") is True and isinstance(status.get("writeConfigured"), bool))
        print("connected; writes configured" if status["writeConfigured"] else "connected; read-only")


if __name__ == "__main__":
    try:
        probe(sys.argv[1:])
    except Exception:
        raise SystemExit("Private bridge unavailable") from None
