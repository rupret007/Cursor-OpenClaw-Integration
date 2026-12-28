"""Opt-in loopback sidecar. One OpenClaw poller, no independent getUpdates loop."""

import asyncio
from concurrent.futures import Future
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import sys
import time
from contextlib import contextmanager, nullcontext
from threading import Lock, Thread

from standby import private_directory
from standby_telegram import BotAPI, TelegramInbox, positive_id
from text_approvals import TTL, TextApprovals, cycle
from text_bridge import ReadBridge, TextBridge, require
from text_turns import EmailReviewTurns, SelfSummaryTurns, TextTurns


class Gateway:
    """Only Telegram supplies a command. The LLM yields prose once per challenge."""

    def __init__(self, turns, api):
        turns.approvals.retire_pending()
        turns.current = turns.prepared = turns.choices = None
        self.turns = turns
        self.inbox = turns.inbox
        self.prepare = self.inbox.reply_adapter(api.send_message, on_receipt=turns.receipt)
        self.lock = Lock()
        self.pending = None
        self.last_poll = None

    def observe(self, updates):
        self.inbox.ingest(updates)
        self.last_poll = time.monotonic()

    def request(self, fields):
        mid = fields.get("fo_message_id")
        require(str(fields.get("chat_id")) == str(self.inbox.owner) and positive_id(mid))
        with self.lock:
            if fields.keys() == {"chat_id", "fo_message_id"}:
                if isinstance(self.turns, SelfSummaryTurns):
                    # Verify the target before retiring anything in the queue.
                    # A handled turn suppresses fallback text, not a delivery receipt.
                    with self.inbox.database() as db:
                        row = db.execute("SELECT outcome FROM inbox WHERE message_id=?", (mid,)).fetchone()
                    require(row is not None)
                    if row[0] is not None or (self.pending and self.pending[0] == mid):
                        return {"handled": True}
                require(self.pending is None)
                # An older abandoned turn cannot be revived by a later poll.
                while (head := self.inbox.next()) and head["message_id"] < mid:
                    self.turns.approvals.retire_pending()
                    self.turns.current = self.turns.prepared = self.turns.choices = None
                    self.inbox.complete(head["message_id"], "unconfirmed")
                require(head and head["message_id"] == mid)
                if isinstance(self.turns, SelfSummaryTurns):
                    # A crash can leave a consumed turn without a reply receipt.
                    approvals = self.turns.approvals
                    with approvals.transaction() as db:
                        watermark = db.execute("SELECT watermark FROM inbox").fetchone()[0]
                    if mid <= watermark or not 0 <= int(approvals.clock()) - head["date"] < TTL:
                        self.turns.current = self.turns.prepared = None
                        self.inbox.complete(mid, "unconfirmed")
                        return {"handled": True}
                output, prose = Future(), Future()
                challenge = secrets.token_hex(16)
                self.pending = (mid, challenge, output, prose)
                Thread(target=self._run, args=(mid, challenge, output, prose), daemon=True).start()
                response = output
            else:
                require(fields.keys() == {"chat_id", "fo_message_id", "challenge", "prose"} and self.pending)
                current, challenge, output, prose = self.pending
                require(current == mid and isinstance(fields["challenge"], str)
                        and hmac.compare_digest(challenge, fields["challenge"])
                        and output.done() and not prose.done() and output.result().get("task")
                        and isinstance(fields["prose"], str) and len(fields["prose"].encode()) <= 2800)
                response = Future()
                prose.set_result((fields["prose"], response))
        return response.result(timeout=64)

    def _run(self, mid, challenge, output, prose):
        response = output

        async def render(mode, instruction, history, previous):
            nonlocal response
            task = dict(mode=mode, instruction=instruction, history=history, previous=previous)
            require(len(json.dumps(task).encode()) <= 64000)
            output.set_result(dict(task=task, challenge=challenge))
            body, response = await asyncio.wait_for(asyncio.wrap_future(prose), 35)
            return body

        outcome = "unconfirmed"
        result = {"handled": True}
        try:
            text = asyncio.run(self.turns.handle(mid, render))
            if text is None:
                result = {"handled": False}
            else:
                _, send = self.prepare(dict(message_id=mid, phase="final", text=text))
                send()
                outcome = "confirmed"
        except Exception:
            # A failed Telegram echo cannot authorize an iMessage or trigger a retry.
            result = {"handled": True, "uncertain": True}
        finally:
            with self.lock:
                try:
                    self.inbox.complete(mid, outcome)
                finally:
                    self.pending = None
                    if not response.done():
                        response.set_result(result)


ADDRESS = ("127.0.0.1", 38742)
ACTIVATION = ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES")


def network_cookie(sock):
    # SO_NETNS_COOKIE from Linux asm-generic/socket.h on the x86_64 relay.
    option = getattr(socket, "SO_NETNS_COOKIE", None)
    if option is None:
        require(os.uname().machine == "x86_64")
        option = 71
    cookie = sock.getsockopt(socket.SOL_SOCKET, option, 8)
    require(len(cookie) == 8 and any(cookie))
    return cookie


def validate_listener(listener):
    require(listener.family == socket.AF_INET and listener.type == socket.SOCK_STREAM
            and listener.proto == socket.IPPROTO_TCP and listener.getsockname() == ADDRESS
            and listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) == 1)
    # The relay runs in the host network. Never accept its own loopback listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as current:
        require(network_cookie(listener) != network_cookie(current))


def activation_socket():
    require(sys.platform == "linux" and os.getuid() == os.geteuid() != 0
            and os.environ.get("LISTEN_PID") == str(os.getpid())
            and os.environ.get("LISTEN_FDS") == "1"
            and os.environ.get("LISTEN_FDNAMES") == "andrea-private")
    listener = socket.socket(fileno=3)
    try:
        listener.set_inheritable(False)
        validate_listener(listener)
        for name in ACTIVATION:
            os.environ.pop(name)
        return listener
    except BaseException:
        listener.close()
        raise


def poll_permitted():
    """Only the empty root-created permit is visible inside the relay."""
    try:
        directory = Path("/run/andrea-poll")
        parent = directory.lstat()
        marker = (directory / "permit").lstat()
        return (stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0
                and stat.S_IMODE(parent.st_mode) == 0o711
                and stat.S_ISREG(marker.st_mode) and marker.st_uid == 0
                and stat.S_IMODE(marker.st_mode) == 0o600
                and marker.st_size == 0 and marker.st_nlink == 1)
    except OSError:
        return False


class PollFence:
    """A new poll acknowledges only an offset already observed by this relay."""

    def __init__(self, first, permit=None):
        require(isinstance(first, str) and re.fullmatch(r"[1-9][0-9]{0,15}", first)
                and int(first) < 2**53)
        self.next_offsets = {int(first)}
        self.lock = Lock()
        self.permit = permit
        self.draining = False
        require(self.enabled())

    def enabled(self):
        if self.permit is not None and not self.permit():
            self.draining = True
        return not self.draining

    def status(self, recent):
        if self.enabled():
            return dict(ready=True, polling=recent)
        return dict(ready=False, polling=False, draining=True, pollInFlight=self.lock.locked())

    @contextmanager
    def enter(self, method, command, path, content_types, data):
        method = method.lower()
        require(method not in ("setwebhook", "logout", "close"))
        if method not in ("getupdates", "deletewebhook"):
            yield None
            return
        require(command == "POST" and "?" not in path and len(data) <= 16384
                and len(content_types) == 1
                and content_types[0].partition(";")[0].strip().lower() == "application/json")
        from andrea_read_probe import unique_fields
        fields = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
        require(isinstance(fields, dict))
        if method == "deletewebhook":
            require(self.enabled())
            require(set(fields) <= {"drop_pending_updates"} and fields.get("drop_pending_updates", False) is False)
            yield None
            return
        require(set(fields) <= {"offset", "timeout", "limit", "allowed_updates"})
        offset = fields.get("offset")
        require(type(offset) is int and self.lock.acquire(blocking=False))
        try:
            require(self.enabled() and offset in self.next_offsets)
            # If the upstream times out it may already have accepted this
            # acknowledgement. Never regress to an earlier cursor.
            self.next_offsets = {offset}
            yield offset
        finally:
            self.lock.release()

    def observe(self, offset, updates, gateway):
        require(isinstance(updates, list) and len(updates) <= 100)
        previous = offset - 1
        confirmed = set()
        for update in updates:
            current = update.get("update_id") if isinstance(update, dict) else None
            require(type(current) is int and previous < current < 2**53 - 1)
            confirmed.add(current + 1)
            previous = current
        gateway.observe(updates)
        self.next_offsets.update(confirmed)


class Loopback(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, api, gateway, local, listener=None):
        require(re.fullmatch(r"[1-9][0-9]{5,15}:[A-Za-z0-9_-]{40,}", local)
                and local.partition(":")[0] == str(api.bot_id) and not hmac.compare_digest(api._token, local))
        self.api, self.gateway, self.local = api, gateway, local
        super().__init__(ADDRESS, Request, bind_and_activate=listener is None)
        if listener is not None:
            self.socket.close()
            self.socket = listener
            self.server_name, self.server_port = ADDRESS

    def handle_error(self, request, client_address):
        # Do not log request URLs, headers, bodies or tracebacks.
        pass


class Request(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.do_POST()

    def do_POST(self):
        try:
            status, content_type, data = self.dispatch()
        except Exception:
            status, content_type, data = 503, "application/json", b'{"ok":false}'
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        self.connection.settimeout(10)
        if self.path == "/readyz" and self.command == "GET":
            last = self.server.gateway.last_poll
            recent = last is not None and time.monotonic() - last < 75
            fence = getattr(self.server, "poll_fence", None)
            status = fence.status(recent) if fence else dict(ready=True, polling=recent)
            return 200, "application/json", json.dumps(status).encode()
        api, gateway = self.server.api, self.server.gateway
        path = self.path.partition("?")[0]
        prefix = "/file/bot" if path.startswith("/file/bot") else "/bot"
        token_path, _, method = path[len(prefix):].partition("/")
        require(path.startswith(prefix) and hmac.compare_digest(token_path, self.server.local))
        lengths = self.headers.get_all("Content-Length", [])
        require(len(lengths) <= 1 and not self.headers.get("Transfer-Encoding"))
        size = int(lengths[0]) if lengths else 0
        require(0 <= size <= 20_000_000)
        data = self.rfile.read(size)
        require(len(data) == size)
        if method == "foPrivateText":
            require(prefix == "/bot" and self.command == "POST" and size <= 16384)
            result = gateway.request(json.loads(data))
            return 200, "application/json", json.dumps(dict(ok=True, result=result)).encode()
        if prefix == "/file/bot":
            require(self.command == "GET" and re.fullmatch(r"[A-Za-z0-9_./-]+", method) and ".." not in method)
        else:
            require(re.fullmatch("[A-Za-z]{1,80}", method))
        fence = getattr(self.server, "poll_fence", None) if prefix == "/bot" else None
        guard = (fence.enter(method, self.command, self.path, self.headers.get_all("Content-Type", []), data)
                 if fence else nullcontext())
        with guard as offset:
            return self.forward(api, gateway, prefix, token_path, method, data, fence, offset)

    def forward(self, api, gateway, prefix, token_path, method, data, fence, offset):
        # No upstream hostname or authentication material is supplied by a model.
        conn = http.client.HTTPSConnection("api.telegram.org", 443, context=api.tls, timeout=65)
        try:
            target = prefix + api._token + self.path[len(prefix) + len(token_path):]
            conn.request(self.command, target, data,
                         {"Content-Type": self.headers.get("Content-Type", "application/json")})
            resp = conn.getresponse()
            raw = resp.read(20_000_001)
            require(len(raw) <= 20_000_000 and not 300 <= resp.status < 400)
            if prefix == "/bot" and method.lower() == "getupdates" and resp.status == 200:
                from andrea_read_probe import unique_fields
                packet = json.loads(raw, object_pairs_hook=unique_fields)
                require(packet.get("ok") is True)
                if fence:
                    fence.observe(offset, packet["result"], gateway)
                else:
                    gateway.observe(packet["result"])
            return resp.status, resp.getheader("Content-Type", "application/json"), raw
        finally:
            conn.close()


def build_turns(inbox, approvals, env):
    mode = env.get("ANDREA_SELF_READ_ONLY", "0")
    email = env.get("ANDREA_EMAIL_DRAFTS", "0")
    require(mode in ("0", "1") and email in ("0", "1"))
    require(email == "0" or (mode == "1" and env.get("ANDREA_BRIDGE_SEND") == "0"))
    if "CREDENTIALS_DIRECTORY" in env or "ANDREA_READER_CREDENTIAL" in env:
        from andrea_read_probe import reader_credential
        require(env.get("ANDREA_READER_CREDENTIAL") == "1" and mode == "1"
                and env.get("ANDREA_BRIDGE_ENABLED") == "1"
                and env.get("ANDREA_BRIDGE_SEND") == "0"
                and str(inbox.owner) == env.get("ANDREA_TEXT_OWNER")
                and env.get("CREDENTIALS_DIRECTORY"))
        allowed = {"ANDREA_READER_CREDENTIAL", "ANDREA_SELF_READ_ONLY",
                   "ANDREA_BRIDGE_ENABLED", "ANDREA_BRIDGE_SEND", "ANDREA_TEXT_OWNER",
                   "ANDREA_TELEGRAM_BOT_ID", "ANDREA_TEXT_STATE", "ANDREA_AUDIT_ROOT",
                   "ANDREA_TELEGRAM_LOCAL"}
        require(all(k in allowed or not k.startswith(("ANDREA_", "BLUEBUBBLES_")) for k in env))
        bridge = ReadBridge(reader_credential())
        bridge.owner = inbox.owner
        return SelfSummaryTurns(inbox, approvals, bridge)
    if mode == "1":
        # The local pairing identifies the inbox. Never pass it to the read client.
        require(str(inbox.owner) == env.get("ANDREA_TEXT_OWNER")
                and env.get("ANDREA_SELF_CONTACT", "").strip()
                and re.fullmatch(r"iMessage;-;[^,;\s/\\]+", env.get("ANDREA_BRIDGE_CHATS", "")))
        bridge = ReadBridge({k: v for k, v in env.items() if k != "ANDREA_TEXT_OWNER"})
        bridge.owner = inbox.owner
        if email == "1":
            return EmailReviewTurns(inbox, approvals, bridge)
        return SelfSummaryTurns(inbox, approvals, bridge)
    require(not env.get("ANDREA_SELF_CONTACT"))
    return TextTurns(inbox, approvals, TextBridge(inbox.owner, env))


def isolated_tokens(bot):
    from andrea_read_probe import service_credential
    require(os.environ.get("ANDREA_READER_CREDENTIAL") == "1"
            and os.environ.get("ANDREA_SELF_READ_ONLY") == "1"
            and os.environ.get("ANDREA_BRIDGE_SEND") == "0"
            and os.environ.get("CREDENTIALS_DIRECTORY")
            and "TELEGRAM_BOT_TOKEN" not in os.environ
            and "ANDREA_TELEGRAM_LOCAL" not in os.environ)
    upstream, local = (service_credential(name).decode("ascii").removesuffix("\n")
                       for name in ("telegram-upstream", "telegram-local"))
    require(re.fullmatch(r"[1-9][0-9]{5,11}:[A-Za-z0-9_-]{30,}", upstream)
            and re.fullmatch(r"[1-9][0-9]{5,11}:[A-Za-z0-9_-]{40,}", local)
            and upstream.partition(":")[0] == local.partition(":")[0] == str(bot)
            and not hmac.compare_digest(upstream, local))
    return upstream, local


def main(args=()):
    require(tuple(args) in ((), ("--isolated",), ("--isolated", "--socket")))
    activated = len(args) == 2
    require(activated or not any(name in os.environ for name in ACTIVATION))
    with activation_socket() if activated else nullcontext() as listener:
        run(bool(args), listener)


def run(isolated, listener):
    fence = PollFence(os.environ.get("PILOT_START_OFFSET"), poll_permitted) if listener is not None else None
    require(fence or "PILOT_START_OFFSET" not in os.environ)
    require(os.environ.get("ANDREA_BRIDGE_ENABLED") == "1")
    owner = int(os.environ["ANDREA_TEXT_OWNER"])
    bot = int(os.environ["ANDREA_TELEGRAM_BOT_ID"])
    state = Path(os.environ["ANDREA_TEXT_STATE"])
    audit = Path(os.environ["ANDREA_AUDIT_ROOT"])
    private_directory(state)
    # Unsealed chains are valid offline fixtures only. Require a production
    # anchor before any Bot API operation or inbound listener.
    require(cycle.production_anchor_targets())
    cycle.verify(audit)
    if isolated:
        upstream, local = isolated_tokens(bot)
    else:
        upstream, local = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["ANDREA_TELEGRAM_LOCAL"]
    inbox = TelegramInbox(state, owner, bot)
    turns = build_turns(inbox, TextApprovals(state, owner, audit), os.environ)
    api = BotAPI(upstream, bot)
    api.verify()
    with Loopback(api, Gateway(turns, api), local, listener) as server:
        server.poll_fence = fence
        server.serve_forever()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Private text service unavailable") from None
