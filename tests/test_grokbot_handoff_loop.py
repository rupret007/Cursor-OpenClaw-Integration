"""Focused offline checks for scripts/grokbot_handoff_loop.py.

Everything runs in --test-mode against a temp inbox, a temp state dir, a stub
shared-week gate and a loopback HTTP server on 127.0.0.1. The installed
grokbot-send runs unmodified. No production POST is made.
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
        cls.have_send = os.path.isfile(INSTALLED_SEND)
        cls.module = load_loop_module()

    def setUp(self):
        if not self.have_send:
            self.skipTest("installed grokbot-send not present on this host")
        self.tmp = tempfile.mkdtemp(prefix="grokbot-loop-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inbox = os.path.join(self.tmp, "inbox")
        self.state = os.path.join(self.tmp, "state")
        self.plans = os.path.join(self.tmp, "plans")
        os.makedirs(self.state)
        os.makedirs(self.plans)

        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        self.server.posts = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

        self.hook = os.path.join(self.tmp, "hook")
        self.write_hook(f"http://127.0.0.1:{self.server.server_port}/hook")
        self.week = os.path.join(self.tmp, "shared-week")
        self.write_week(0)

        self.env = dict(os.environ)
        self.env.update({
            "GROKBOT_HOOK_FILE": self.hook,
            "SHARED_WEEK_BIN": self.week,
            "JARVIS_STATE_DIR": self.state,
            "GROKBOT_SEND_BIN": INSTALLED_SEND,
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
            capture_output=True, text=True, env=self.env, timeout=60,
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

    def test_non_loopback_hook_is_refused_in_test_mode(self):
        self.write_hook("https://example.invalid/hook")
        held = self.handoff("plan-remote")
        self.assertEqual(held.returncode, 3, held.stdout + held.stderr)
        self.assertIn("loopback", held.stdout)
        self.assertEqual(self.server.posts, [])

    # --- production mode and untrusted text ---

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


if __name__ == "__main__":
    unittest.main()
