"""Focused offline checks for scripts/grokbot_handoff_loop.py.

Everything runs in --test-mode against a temp inbox, a temp state dir, a stub
shared-week gate and a loopback HTTP server on 127.0.0.1. Use the unmodified
grokbot-send where installed, otherwise exercise its CLI contract with a fixture.
"""
import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOOP = os.path.join(REPO, "scripts", "grokbot_handoff_loop.py")
INSTALLED_SEND = os.path.expanduser("~/work/setup/tools/grokbot-send")
FIXTURE_SEND = os.path.join(REPO, "tests", "fixtures", "grokbot_send.py")


def load_loop_module():
    spec = importlib.util.spec_from_file_location("grokbot_handoff_loop", LOOP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.server.posts.append({
            "plan_id": self.headers.get("X-Jarvis-Plan-Id"),
            "body": json.loads(body.decode("utf-8")),
        })
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *args):
        pass


class HandoffLoopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_loop_module()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="grokbot-loop-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = os.path.join(self.tmp, "inbox")
        self.state = os.path.join(self.tmp, "state")
        self.plans = os.path.join(self.tmp, "plans")
        os.makedirs(self.state)
        os.makedirs(self.plans)

        port = int(os.environ.get("GROKBOT_TEST_PORT", 0))
        self.server = http.server.HTTPServer(("127.0.0.1", port), _Handler)
        self.server.posts = []
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

        self.hook = os.path.join(self.tmp, "hook")
        self.write_hook(f"http://127.0.0.1:{self.server.server_port}/hook")
        self.week = os.path.join(self.tmp, "shared-week")
        self.write_week(0)

        self.env = dict(os.environ)
        self.env.update({
            "HOME": self.tmp,
            "GROKBOT_HOOK_FILE": self.hook,
            "SHARED_WEEK_BIN": self.week,
            "JARVIS_STATE_DIR": self.state,
            "GROKBOT_SEND_BIN": INSTALLED_SEND if os.path.isfile(INSTALLED_SEND) else FIXTURE_SEND,
            "GROKBOT_INBOX_DIR": self.inbox,
        })

    def write_hook(self, url):
        with open(self.hook, "w") as f:
            f.write(f"URL={url}\nSECRET=test-only-secret\n")
        os.chmod(self.hook, 0o600)

    def write_week(self, code):
        with open(self.week, "w") as f:
            f.write("#!/bin/sh\n")
            f.write("echo 'shared-week test stub'\n")
            f.write(f"exit {code}\n")
        os.chmod(self.week, 0o755)

    def plan(self, plan_id, text="Fix the sample formatter"):
        path = os.path.join(self.plans, f"{plan_id}.json")
        with open(path, "w") as f:
            json.dump({"id": plan_id, "short_text": text}, f)
        return path

    def run_loop(self, *args):
        return subprocess.run(
            [sys.executable, LOOP, "--test-mode", *args],
            capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=60,
        )

    def handoff(self, plan_id, text="Fix the sample formatter"):
        return self.run_loop("handoff", self.plan(plan_id, text))

    def inbox_record(self, plan_id):
        with open(os.path.join(self.inbox, f"{plan_id}.json")) as f:
            return json.load(f)

    # --- handoff gets an id; a fake result is matched to that id ---

    def test_handoff_gets_id_and_fake_result_is_matched(self):
        sent = self.handoff("plan-a")
        self.assertEqual(sent.returncode, 0, sent.stdout + sent.stderr)
        self.assertEqual(len(self.server.posts), 1)
        self.assertEqual(self.server.posts[0]["plan_id"], "plan-a")
        self.assertIn('"inbox_status": "queued"', sent.stdout)
        self.assertEqual(self.inbox_record("plan-a")["replies"], [])

        reply = self.run_loop("reply", "--id", "plan-a", "--status", "done",
                              "--result", "Patched and tested locally")
        self.assertEqual(reply.returncode, 0, reply.stdout + reply.stderr)
        record = self.inbox_record("plan-a")
        self.assertEqual(record["id"], "plan-a")
        self.assertEqual([r["status"] for r in record["replies"]], ["done"])
        self.assertEqual(record["replies"][0]["result"], "Patched and tested locally")

        shown = self.run_loop("status", "--id", "plan-a")
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertIn("Handoff plan-a · done", shown.stdout)
        self.assertIn("Patched and tested locally", shown.stdout)

    # --- unknown and duplicate ids are refused ---

    def test_unknown_id_is_refused(self):
        reply = self.run_loop("reply", "--id", "never-sent", "--status", "done",
                              "--result", "x")
        self.assertEqual(reply.returncode, 2)
        self.assertIn("unknown handoff id", reply.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "never-sent.json")))
        self.assertEqual(self.run_loop("status", "--id", "never-sent").returncode, 2)

    def test_duplicate_reply_is_refused(self):
        self.assertEqual(self.handoff("plan-b").returncode, 0)
        first = self.run_loop("reply", "--id", "plan-b", "--status", "done",
                              "--result", "first result")
        self.assertEqual(first.returncode, 0)
        for status in ("done", "working", "blocked"):
            again = self.run_loop("reply", "--id", "plan-b", "--status", status,
                                  "--result", "second result")
            self.assertEqual(again.returncode, 2, status)
            self.assertIn("duplicate", again.stdout)
        record = self.inbox_record("plan-b")
        self.assertEqual(len(record["replies"]), 1)
        self.assertEqual(record["replies"][0]["result"], "first result")

    def test_repeat_handoff_of_same_id_is_refused_without_second_post(self):
        self.assertEqual(self.handoff("plan-c").returncode, 0)
        again = self.handoff("plan-c")
        self.assertEqual(again.returncode, 2)
        self.assertIn("already recorded", again.stdout)
        self.assertEqual(len(self.server.posts), 1)

    def test_replacing_outbox_before_sender_reads_cannot_switch_plans(self):
        plan = self.plan("plan-a", "Original task")
        replacement = self.plan("plan-b", "Different task")
        self.write_record("plan-b", self.good_record("plan-b"))
        # Swap the original file after the duplicate check, right before the
        # sender opens its argument. No timing assumptions or sleeps.
        stub = os.path.join(self.tmp, "swap-send")
        with open(stub, "w") as f:
            f.write(
                "import os, sys\n"
                f"os.replace({replacement!r}, {plan!r})\n"
                f"os.execv(sys.executable, [sys.executable, {self.env['GROKBOT_SEND_BIN']!r}, *sys.argv[1:]])\n"
            )
        self.env["GROKBOT_SEND_BIN"] = stub
        sent = self.run_loop("handoff", plan)
        self.assertEqual(sent.returncode, 0, sent.stdout + sent.stderr)
        self.assertEqual([post["plan_id"] for post in self.server.posts], ["plan-a"])
        self.assertEqual(self.inbox_record("plan-a")["task"], "Original task")
        self.assertEqual(self.inbox_record("plan-b"), self.good_record("plan-b"))
        self.assertCountEqual(os.listdir(self.inbox), [".lock", "plan-a.json", "plan-b.json"])

    def test_unconfirmed_sender_id_never_queues_a_handoff(self):
        stub = os.path.join(self.tmp, "receipt-send")
        self.env["GROKBOT_SEND_BIN"] = stub
        for n, receipt in enumerate(({"status": "sent", "id": "other"}, {"status": "sent"}, [])):
            with self.subTest(receipt=receipt):
                with open(stub, "w") as f:
                    f.write(f"print({json.dumps(receipt)!r})\n")
                sent = self.handoff(f"plan-{n}")
                self.assertEqual(sent.returncode, 4, sent.stdout + sent.stderr)
                self.assertNotIn("queued", sent.stdout)
                self.assertEqual(os.listdir(self.inbox), [".lock"])

    def test_plan_id_must_match_the_wire_id_without_normalization(self):
        sent = self.handoff("plan-a ")
        self.assertEqual(sent.returncode, 2, sent.stdout + sent.stderr)
        self.assertEqual(self.server.posts, [])

    def test_concurrent_handoff_of_same_id_sends_once(self):
        # A slow stub in front of the sender widens the window so both
        # handoffs reach the duplicate check before either one finishes sending.
        stub = os.path.join(self.tmp, "slow-send")
        with open(stub, "w") as f:
            f.write(
                "#!/usr/bin/env python3\n"
                "import os, sys, time\n"
                "time.sleep(1.0)\n"
                "os.execv(sys.executable, [sys.executable, os.environ['REAL_GROKBOT_SEND'], *sys.argv[1:]])\n"
            )
        os.chmod(stub, 0o755)
        env = dict(self.env, GROKBOT_SEND_BIN=stub, REAL_GROKBOT_SEND=self.env["GROKBOT_SEND_BIN"])
        plan = self.plan("plan-race")
        procs = [
            subprocess.Popen(
                [sys.executable, LOOP, "--test-mode", "handoff", plan],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            for _ in range(2)
        ]
        outs = [p.communicate(timeout=60) for p in procs]
        self.assertEqual(sorted(p.returncode for p in procs), [0, 2], outs)
        self.assertEqual(len(self.server.posts), 1)
        self.assertEqual(self.server.posts[0]["plan_id"], "plan-race")
        loser = next(o for p, o in zip(procs, outs) if p.returncode == 2)[0]
        self.assertIn("already recorded", loser)
        self.assertEqual(self.inbox_record("plan-race")["replies"], [])

    # --- reply text shows status and result for every status ---

    def test_reply_text_shows_each_status_and_result(self):
        self.assertEqual(self.handoff("plan-q", "Queued task").returncode, 0)
        self.assertEqual(self.handoff("plan-w", "Working task").returncode, 0)
        self.assertEqual(self.handoff("plan-d", "Done task").returncode, 0)
        self.assertEqual(self.handoff("plan-k", "Blocked task").returncode, 0)
        self.assertEqual(self.run_loop("reply", "--id", "plan-w", "--status", "working",
                                       "--result", "On it").returncode, 0)
        self.assertEqual(self.run_loop("reply", "--id", "plan-d", "--status", "done",
                                       "--result", "Finished").returncode, 0)
        self.assertEqual(self.run_loop("reply", "--id", "plan-k", "--status", "blocked",
                                       "--result", "Needs the API key").returncode, 0)

        shown = self.run_loop("status")
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        for expected in (
            "Handoff plan-q · queued",
            "Queued task",
            "No reply from Grok Bot yet.",
            "Handoff plan-w · working",
            "Working (from Grok Bot, unverified): On it",
            "Handoff plan-d · done",
            "Done (from Grok Bot, unverified): Finished",
            "Handoff plan-k · blocked",
            "Blocked (from Grok Bot, unverified): Needs the API key",
            "A handoff is never approval to send, post or spend.",
        ):
            self.assertIn(expected, shown.stdout)

    # --- existing send guards still refuse ---

    def test_daily_cap_still_refuses(self):
        today = __import__("datetime").date.today().isoformat()
        with open(os.path.join(self.state, f"grokbot-sends-{today}.json"), "w") as f:
            json.dump([{"id": f"old-{n}", "status": "sent"} for n in range(4)], f)
        held = self.handoff("plan-cap")
        self.assertEqual(held.returncode, 3, held.stdout + held.stderr)
        self.assertIn("daily cap reached (4/4)", held.stdout)
        self.assertEqual(self.server.posts, [])
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "plan-cap.json")))

    def test_shared_week_gate_still_refuses(self):
        self.write_week(1)
        held = self.handoff("plan-week")
        self.assertEqual(held.returncode, 3, held.stdout + held.stderr)
        self.assertIn("shared-week refused", held.stdout)
        self.assertEqual(self.server.posts, [])
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "plan-week.json")))

    def test_readable_by_others_hook_is_refused(self):
        os.chmod(self.hook, 0o644)
        held = self.handoff("plan-hook")
        self.assertEqual(held.returncode, 3, held.stdout + held.stderr)
        self.assertEqual(self.server.posts, [])
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "plan-hook.json")))

    def test_non_loopback_hook_is_refused_in_test_mode(self):
        self.write_hook("https://example.invalid/hook")
        held = self.handoff("plan-remote")
        self.assertEqual(held.returncode, 3, held.stdout + held.stderr)
        self.assertIn("loopback", held.stdout)
        self.assertEqual(self.server.posts, [])

    # --- production mode and untrusted text ---

    def test_test_mode_requires_an_isolated_inbox(self):
        # HOME is temporary even if the wrapper accidentally uses production defaults.
        live = os.path.join(self.tmp, "work/setup/jarvis/grokbot-inbox")
        os.makedirs(live)
        record = self.good_record("live")
        with open(os.path.join(live, "live.json"), "w") as f:
            json.dump(record, f)
        alias = os.path.join(self.tmp, "alias")
        os.symlink(live, alias)
        plan = self.plan("simulated")
        for override in (None, "", "  ", live, alias, os.path.join(alias, "child")):
            if override is None:
                self.env.pop("GROKBOT_INBOX_DIR")
            else:
                self.env["GROKBOT_INBOX_DIR"] = override
            for command in (
                ("status",),
                ("reply", "--id", "live", "--status", "done", "--result", "fake"),
                ("handoff", plan),
            ):
                with self.subTest(override=override, command=command[0]):
                    proc = self.run_loop(*command)
                    self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                    self.assertIn("GROKBOT_INBOX_DIR", proc.stdout)
                    self.assertNotIn("Handoff live", proc.stdout)
        self.assertEqual(self.server.posts, [])
        self.assertEqual(os.listdir(live), ["live.json"])
        with open(os.path.join(live, "live.json")) as f:
            self.assertEqual(json.load(f), record)

    def test_production_mode_ignores_env_overrides(self):
        os.environ["GROKBOT_INBOX_DIR"] = self.inbox
        os.environ["GROKBOT_SEND_BIN"] = "/nonexistent/grokbot-send"
        self.addCleanup(os.environ.pop, "GROKBOT_INBOX_DIR", None)
        self.addCleanup(os.environ.pop, "GROKBOT_SEND_BIN", None)
        send_bin, inbox_dir = self.module.resolve_paths(False)
        self.assertEqual(send_bin, self.module.PROD_SEND_BIN)
        self.assertEqual(inbox_dir, self.module.PROD_INBOX_DIR)
        self.assertEqual(self.module.resolve_paths(True), ("/nonexistent/grokbot-send", self.inbox))

    def test_untrusted_result_is_sanitized_and_capped(self):
        self.assertEqual(self.handoff("plan-x").returncode, 0)
        reply = self.run_loop("reply", "--id", "plan-x", "--status", "done",
                              "--result", "line one\nline two\x07\x1b[31m " + "z" * 900)
        self.assertEqual(reply.returncode, 0, reply.stdout + reply.stderr)
        result = self.inbox_record("plan-x")["replies"][0]["result"]
        prefix = "line one line two[31m "
        self.assertEqual(result, prefix + "z" * (self.module.MAX_TEXT - len(prefix)))
        self.assertNotIn("\x1b", result)
        self.assertLessEqual(len(result), self.module.MAX_TEXT)

    # --- stored records are validated before they are accepted or displayed ---

    def write_record(self, plan_id, record):
        os.makedirs(self.inbox, exist_ok=True)
        path = os.path.join(self.inbox, f"{plan_id}.json")
        with open(path, "w") as f:
            json.dump(record, f)
        return path

    @staticmethod
    def good_record(plan_id="plan-stored"):
        return {
            "id": plan_id,
            "task": "Fix the sample formatter",
            "created_at": "2026-12-26T13:20:00",
            "replies": [],
        }

    def test_well_formed_stored_record_is_read(self):
        record = self.good_record()
        record["replies"] = [
            {"status": "working", "result": "On it", "at": "2026-12-26T13:21:00"},
            {"status": "done", "result": "Finished", "at": "2026-12-26T13:25:00"},
        ]
        self.write_record("plan-stored", record)
        shown = self.run_loop("status", "--id", "plan-stored")
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertIn("Handoff plan-stored · done", shown.stdout)
        self.assertIn("Working (from Grok Bot, unverified): On it", shown.stdout)
        self.assertIn("Done (from Grok Bot, unverified): Finished", shown.stdout)

    def test_malformed_stored_record_fails_closed(self):
        reply = {"status": "done", "result": "Finished", "at": "2026-12-26T13:25:00"}
        working = {"status": "working", "result": "On it", "at": "2026-12-26T13:21:00"}
        cases = {
            "record is a list": [],
            "id mismatch": dict(self.good_record(), id="other"),
            "task is not text": dict(self.good_record(), task=123),
            "created_at is not text": dict(self.good_record(), created_at=5),
            "created_at is not a timestamp": dict(self.good_record(), created_at="\x1b[31mfake"),
            "replies is not a list": dict(self.good_record(), replies={"status": "done"}),
            "reply is not an object": dict(self.good_record(), replies=["done"]),
            "reply status missing": dict(self.good_record(), replies=[{"result": "x", "at": "2026-12-26T13:25:00"}]),
            "reply status unknown": dict(self.good_record(), replies=[dict(reply, status="queued")]),
            "reply status is not text": dict(self.good_record(), replies=[dict(reply, status=["done"])]),
            "reply result missing": dict(self.good_record(), replies=[{"status": "done", "at": "2026-12-26T13:25:00"}]),
            "reply result is not text": dict(self.good_record(), replies=[dict(reply, result=["Finished"])]),
            "reply at is not a timestamp": dict(self.good_record(), replies=[dict(reply, at="soon")]),
            "two final replies": dict(self.good_record(), replies=[reply, dict(reply, status="blocked")]),
            "reply after a final one": dict(self.good_record(), replies=[reply, working]),
            "repeated status": dict(self.good_record(), replies=[working, working]),
        }
        for label, record in cases.items():
            with self.subTest(label):
                # good_record() ids the record "plan-stored"; only the "id mismatch" case differs.
                path = self.write_record("plan-stored", record)
                with open(path, "rb") as f:
                    before = f.read()
                for args in (
                    ("status", "--id", "plan-stored"),
                    ("status",),
                    ("reply", "--id", "plan-stored", "--status", "working", "--result", "x"),
                ):
                    proc = self.run_loop(*args)
                    self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
                    self.assertIn("failing closed", proc.stdout)
                    self.assertNotIn("\x1b", proc.stdout)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), before)
        self.assertEqual(self.server.posts, [])

    def test_unsanitized_stored_text_is_sanitized_before_display(self):
        record = self.good_record()
        record["task"] = "Task\x1b[31m\nsecond line"
        record["replies"] = [{
            "status": "done",
            "result": "line one\nline two\x07\x1b[31m " + "z" * 900,
            "at": "2026-12-26T13:25:00",
        }]
        self.write_record("plan-stored", record)
        shown = self.run_loop("status", "--id", "plan-stored")
        self.assertEqual(shown.returncode, 0, shown.stdout + shown.stderr)
        self.assertNotIn("\x1b", shown.stdout)
        self.assertNotIn("\x07", shown.stdout)
        lines = shown.stdout.splitlines()
        self.assertIn("Task: Task[31m second line", lines)
        prefix = "line one line two[31m "
        result_lines = [ln for ln in lines if ln.startswith("Done (from Grok Bot, unverified): ")]
        self.assertEqual(len(result_lines), 1)
        shown_result = result_lines[0][len("Done (from Grok Bot, unverified): "):]
        self.assertEqual(shown_result, prefix + "z" * (self.module.MAX_TEXT - len(prefix)))


if __name__ == "__main__":
    unittest.main()
