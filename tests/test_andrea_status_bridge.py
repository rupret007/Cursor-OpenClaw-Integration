"""Offline checks for bin/andrea-status: the read-only status reply for Andrea Nano.

Recorded samples only (tests/fixtures/andrea_status). No network, no Telegram, no live tools.
Run: python3 tests/test_andrea_status_bridge.py   (also collects under pytest)
"""
import contextlib
import datetime as dt
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "bin", "andrea-status")
FIX = os.path.join(ROOT, "tests", "fixtures", "andrea_status")
NOW = "2026-12-26T12:50:00-06:00"
# The MiniMax pace sample is deliberately not named *.log and lives outside any "logs"
# directory: the repository privacy scan counts such files as logs and requires none.
FIXTURES = ["jarvis-status-1250.txt", "open-prs.json", "snapshot-1250.md",
            "minimax-pace-sample.txt", "cooldowns.json", "andrea-releases.v1"]


def load_tool():
    loader = importlib.machinery.SourceFileLoader("andrea_status", TOOL)
    spec = importlib.util.spec_from_loader("andrea_status", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def argv(directory):
    # git checkouts do not preserve the capture time used by --prs-file.
    prs = Path(directory, "open-prs.json")
    prs.write_bytes(Path(FIX, "open-prs.json").read_bytes())
    timestamp = dt.datetime.fromisoformat(NOW).timestamp()
    os.utime(prs, (timestamp, timestamp))
    return ["--now", NOW,
            "--status-file", os.path.join(FIX, "jarvis-status-1250.txt"),
            "--prs-file", str(prs),
            "--gateway-state", "active",
            "--snapshot", os.path.join(FIX, "snapshot-1250.md"),
            "--pace-log", os.path.join(FIX, "minimax-pace-sample.txt"),
            "--cooldowns", os.path.join(FIX, "cooldowns.json"),
            "--catalog", os.path.join(FIX, "andrea-releases.v1")]


def reply(cwd, args):
    r = subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, cwd=cwd, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    return r.stdout


def block(text, heading):
    """The one block that starts with `heading`, up to the next blank line."""
    m = re.search(rf"^{re.escape(heading)}[^\n]*\n((?:- [^\n]*\n?)*)", text, re.M)
    assert m, f"no block for {heading!r} in:\n{text}"
    return m.group(0)


class AndreaStatusBridge(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.args = argv(self._tmp.name)
        self.tmp = os.path.join(self._tmp.name, "cwd")
        os.mkdir(self.tmp)
        self.text = reply(self.tmp, self.args)

    def tearDown(self):
        self._tmp.cleanup()

    def test_one_short_block_per_topic_with_ct_timestamps(self):
        for h in ("Lanes (", "Open pull requests (", "Health (", "Usage ("):
            self.assertEqual(self.text.count(h), 1)
        blocks = self.text.strip().split("\n\n")
        self.assertEqual(len(blocks), 4)
        for b in blocks:
            self.assertLessEqual(len(b.splitlines()), 8, b)
        self.assertIn("12:50 PM CT", self.text)
        self.assertIn("Open pull requests (as of 12:50 PM CT)", self.text)
        self.assertIsNone(re.search(r"\d{1,2}:\d\d [AP]M(?! CT)", self.text), "a time without CT")

    def test_stale_shared_week_reading_is_labeled_and_fresh_readings_are_not(self):
        usage = block(self.text, "Usage (")
        week = next(l for l in usage.splitlines() if "Shared Grok/Cursor week" in l)
        self.assertIn("44.4% used", week)
        self.assertIn("read 7:33 AM CT — stale (5h 16m old)", week)
        self.assertNotIn("stale", next(l for l in usage.splitlines() if "MiniMax" in l))
        self.assertIn("- Claude: cooling down, back at 3:22 PM CT.", usage)
        self.assertEqual(self.text.count("stale"), 1)

    def test_server_capacity_uses_its_own_status_time(self):
        tool = load_tool()
        args = self.args.copy()
        i = args.index("--status-file") + 1
        with open(args[i]) as fh:
            recorded = fh.read()
        args[i] = os.path.join(self.tmp, "status.txt")
        for time, expected in (("10:50", "as of 10:50 AM CT — stale (2h 0m old)"),
                               ("12:50", "as of 12:50 PM CT"),
                               ("unknown", "stale (no time on the reading)")):
            with self.subTest(time=time):
                with open(args[i], "w") as fh:
                    fh.write(recorded.replace("12:50 CT", time + " CT"))
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(tool.main([*args, "health"]), 0)
                lines = out.getvalue().splitlines()
                self.assertEqual(lines[0], "Health (checked 12:50 PM CT)")
                self.assertIn("- Gateway: running.", lines)
                self.assertIn("- Release: 6ef756b1 (from the release record).", lines)
                server = next(line for line in lines if line.startswith("- Server:"))
                self.assertIn(expected, server)
                self.assertEqual("stale" in server, time != "12:50")

    def test_lane_counts_match_the_recorded_jarvis_status(self):
        lanes = block(self.text, "Lanes (")
        recorded = {"bandduder": (24, 1, 3, 10, 5), "bands": (3, 1, 5, 3, 0), "consoleiq": (22, 1, 0, 6, 4)}
        for line in lanes.splitlines()[1:]:
            name = line.split()[1].rstrip(":").lower()
            counts = tuple(int(n) for n in re.findall(r"(?:to do|in progress|shipped|done|blocked) (\d+)", line))
            self.assertEqual(counts, recorded[name], line)
        self.assertIn("BandDuder: running, working on event-band-zone", lanes)
        self.assertIn("Bands: idle, last item rush-neon", lanes)

    def test_consoleiq_and_other_private_work_never_show_item_text(self):
        for secret in ("cisco-customer-import", "Real Cisco customer", "street addresses",
                       "Import real Cisco", "TACTrack", "AdoptIQ private plan",
                       "Add event starts", "M4 draft: review-raddad"):
            self.assertNotIn(secret.lower(), self.text.lower(), secret)
        lanes = block(self.text, "Lanes (")
        ciq = next(l for l in lanes.splitlines() if "ConsoleIQ" in l)
        self.assertEqual(ciq, "- ConsoleIQ: to do 22, in progress 1, shipped 0, done 6, blocked 4")
        prs = block(self.text, "Open pull requests (")
        self.assertIn("- consoleIQ: 1 open (details private)", prs)
        self.assertIn("- AdoptIQ: 1 open (details private)", prs)
        self.assertIn("- Cursor-OpenClaw-Integration: 2 open (#131, #132)", prs)

    def test_consoleiq_aliases_hide_items_state_and_pr_numbers(self):
        tool = load_tool()
        for alias in ("console-iq", "console_iq", "Console-IQ", "CONSOLE_IQ"):
            with self.subTest(alias=alias):
                args = self.args.copy()
                for option in ("--status-file", "--snapshot", "--prs-file"):
                    i = args.index(option) + 1
                    with open(args[i]) as fh:
                        sample = re.sub("consoleiq", alias, fh.read(), flags=re.I)
                    args[i] = os.path.join(self.tmp, option)
                    with open(args[i], "w") as fh:
                        fh.write(sample)
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(tool.main(args), 0)
                text = out.getvalue()
                with self.subTest(source="lanes"):
                    self.assertNotIn("cisco-customer-import", text)
                    self.assertIn(f"- {alias.title()}: to do 22, in progress 1, shipped 0, done 6, blocked 4",
                                  block(text, "Lanes (").splitlines())
                with self.subTest(source="prs"):
                    self.assertIn(f"- {alias}: 1 open (details private)",
                                  block(text, "Open pull requests (").splitlines())
                    self.assertNotRegex(text, r"#7\b")

    def test_unreadable_cooldown_record_never_claims_claude_is_available(self):
        tool = load_tool()
        for bad in ("", "{not json", "[]", '{"jeff-claude": {"reason": "usage_limit"}}'):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
                fh.write(bad)
                path = fh.name
            try:
                args = self.args.copy()
                args[args.index("--cooldowns") + 1] = path
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(tool.main(args), 0)
            finally:
                os.unlink(path)
            usage = block(out.getvalue(), "Usage (")
            self.assertIn("- Claude: no reading (cooldown record unreadable).", usage, bad)
            self.assertNotIn("available", usage, bad)

    def test_long_pull_request_list_stays_short_and_keeps_private_titles_out(self):
        tool = load_tool()
        prs = [{"repository": {"nameWithOwner": f"rupret007/repo-{n:02d}"}, "number": n} for n in range(1, 13)]
        prs.append({"repository": {"nameWithOwner": "rupret007/consoleIQ"}, "number": 9,
                    "title": "Real Cisco customer list"})
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(prs, fh)
            path = fh.name
        try:
            args = self.args.copy()
            args[args.index("--prs-file") + 1] = path
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(tool.main(args), 0)
        finally:
            os.unlink(path)
        text = out.getvalue()
        prs_block = block(text, "Open pull requests (")
        self.assertEqual(len(prs_block.strip().splitlines()), 8, prs_block)  # heading + 6 repos + 1 summary
        self.assertIn("- consoleIQ: 1 open (details private)", prs_block)
        self.assertIn("- and 7 more repos with 7 open.", prs_block)
        self.assertNotIn("Real Cisco customer list", text)
        self.assertNotIn("repo-11", text)

    def test_recorded_run_is_offline_and_changes_nothing(self):
        tool = load_tool()

        def refuse(*a, **k):
            raise AssertionError("a recorded run must not start any command")

        def digest(name):
            with open(os.path.join(FIX, name), "rb") as fh:
                return hashlib.sha256(fh.read()).hexdigest()

        inputs = [*FIXTURES, self.args[self.args.index("--prs-file") + 1]]
        before = {f: digest(f) for f in inputs}
        with mock.patch.object(tool.subprocess, "run", side_effect=refuse):
            out = tool.main(self.args)
        after = {f: digest(f) for f in inputs}
        self.assertEqual(out, 0)
        self.assertEqual(before, after)
        self.assertEqual(os.listdir(self.tmp), [])
        source = Path(TOOL).read_text()
        self.assertNotIn("grokbot-send", source)
        self.assertIn("subprocess.run(argv", source)

    def test_the_status_command_is_fixed_and_cannot_be_replaced(self):
        tool = load_tool()
        # No option may point the status read at another program.
        for extra in (["--jarvis-ctl", "/bin/echo"], ["--jarvis-ctl=/bin/echo", "lanes"]):
            with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
                tool.main([*self.args, *extra])
            self.assertEqual(raised.exception.code, 2, extra)
        source = Path(TOOL).read_text()
        self.assertNotIn('"--jarvis-ctl"', source)

        # A live run starts only the fixed command, with exactly one argument, and nothing else.
        calls = []

        def record(command, **kwargs):
            calls.append((list(command), kwargs))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with mock.patch.object(tool.subprocess, "run", side_effect=record), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(tool.main(["--now", NOW, "health"]), 0)
        self.assertTrue(calls)
        self.assertEqual(calls[0][0], [tool.JARVIS_CTL, "status"])
        self.assertEqual(calls[0][0], [os.path.join(os.path.expanduser("~"), "work/setup/tools/jarvis-ctl"),
                                      "status"])
        for command, kwargs in calls:
            self.assertIn(command[0], {tool.JARVIS_CTL, "systemctl"}, command)
            self.assertNotIn("shell", command)
            self.assertNotIn(True, [kwargs.get("shell")], kwargs)

    def test_status_topic_is_the_documented_whole_reply_and_named_topics_still_work(self):
        tool = load_tool()

        def run(*topics):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(tool.main([*self.args, *topics]), 0)
            return out.getvalue()

        self.assertEqual(run("status"), self.text)
        self.assertEqual(run("status", "lanes"), self.text)
        for topic, heading in (("lanes", "Lanes ("), ("prs", "Open pull requests ("),
                               ("health", "Health ("), ("usage", "Usage (")):
            text = run(topic)
            self.assertEqual(len(text.strip().split("\n\n")), 1, text)
            self.assertEqual(text.count(heading), 1)
        for bad in ("everything", "lane"):
            with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
                tool.main([*self.args, bad])
            self.assertEqual(raised.exception.code, 2, bad)

    def test_private_lane_lines_are_identical_counts_whether_running_or_stopped(self):
        """Even when the source supplies a state, the reply may show only counts."""
        tool = load_tool()
        with open(os.path.join(FIX, "jarvis-status-1250.txt")) as fh:
            recorded = fh.read()
        status = tool.parse_status(recorded)
        private = [p for p in status["projects"] if tool.is_private(p["name"])]
        self.assertTrue(private, "the recorded status has no private lane to check")
        lanes = block(self.text, "Lanes (")
        for p in private:
            name = tool.DISPLAY.get(p["name"], p["name"].title())
            counts = ", ".join(f"{word} {p['counts'][k]}" for k, word in tool.COUNT_WORDS
                               if k in p["counts"])
            line = next(l for l in lanes.splitlines() if l.startswith(f"- {name}:"))
            self.assertEqual(line, f"- {name}: {counts}")

        # Changing only the private state must leave the entire reply unchanged.
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write(recorded.replace("- consoleiq: running |", "- consoleiq: stopped |"))
            path = fh.name
        try:
            args = self.args.copy()
            args[args.index("--status-file") + 1] = path
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(tool.main(args), 0)
        finally:
            os.unlink(path)
        stopped = next(l for l in block(out.getvalue(), "Lanes (").splitlines() if "ConsoleIQ" in l)
        self.assertEqual(out.getvalue(), self.text)
        self.assertEqual(stopped, "- ConsoleIQ: to do 22, in progress 1, "
                                  "shipped 0, done 6, blocked 4")
        # Keep the upstream wording in the recording to exercise the stricter reply policy.
        with open(os.path.join(FIX, "snapshot-1250.md")) as fh:
            self.assertIn("ConsoleIQ is intentionally counts + running/stopped only.", fh.read())

    def test_prepared_wiring_leaves_gateway_permissions_alone(self):
        docs = os.path.join(ROOT, "docs", "andrea-status-bridge")
        with open(os.path.join(docs, "SKILL-addition.md")) as fh:
            skill = fh.read()
        patches = [os.path.join(docs, name) for name in os.listdir(docs) if name.endswith(".diff")]
        result = subprocess.run(["git", "apply", "--numstat", *patches], cwd=self.tmp,
                                capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({line.split("\t")[-1] for line in result.stdout.splitlines()},
                         {".config/systemd/user/andrea-status.service",
                          ".config/systemd/user/andrea-status.timer"})
        self.assertIn("andrea-status.txt", skill)
        self.assertNotIn("@@ANDREA_STATUS@@", skill)

    def test_recorded_samples_carry_no_personal_data(self):
        """The repository privacy scan must find nothing in this tool's recorded samples.

        The offline gate fails on any personal email, phone number, address or credential in
        the checkout, so a re-recorded sample that keeps a commit author's address fails the
        gate for everyone. This runs the repository's own scanner over the sample directory.
        """
        scan = os.path.join(ROOT, "first-officer", "privacy", "scan.py")
        r = subprocess.run([sys.executable, scan, "--root", FIX, "--files-only"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
