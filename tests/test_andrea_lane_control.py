"""Focused offline checks for bin/andrea-lane-control.

Every test runs against a temp HOME, so the only files touched are inside that folder.
Nothing here reads a real process list for a kill: the stop-all tests pass a fake process
table and a fake killer, so no real process is ever signaled.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin" / "andrea-lane-control"

_loader = importlib.machinery.SourceFileLoader("andrea_lane_control", str(BIN))
_spec = importlib.util.spec_from_loader("andrea_lane_control", _loader)
mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(mod)


def run(*argv, table=None, killer=None):
    """Run the control in-process. Returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(list(argv), table=table, killer=killer)
    return code, out.getvalue(), err.getvalue()


def cli(*argv, home):
    """Run the real command line in a temp HOME. Returns (exit code, stdout, stderr)."""
    env = dict(os.environ, HOME=str(home))
    done = subprocess.run([sys.executable, str(BIN), *argv], env=env, capture_output=True, text=True, timeout=30)
    return done.returncode, done.stdout, done.stderr


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="andrea-lane-control-")
        self.home = Path(self._tmp.name)
        for project in mod.PROJECTS:
            job = self.home.joinpath(*mod.PROJECTS[project])
            (job / "m4").mkdir(parents=True)
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    def files(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*") if p.is_file())

    def requests(self):
        directory = self.home / "work" / "state" / "andrea-lane-control" / "requests"
        return [json.loads(p.read_text()) for p in sorted(directory.glob("*.json"))]


class PlainControls(Base):
    def test_stop_writes_only_that_projects_stop_files(self):
        code, out, _ = run("stop", "bandduder")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.files(), ["work/bandduder-1224/STOP", "work/bandduder-1224/m4/STOP"])
        self.assertIn("only stop-all stops them", out)

    def test_pause_records_only_its_own_request(self):
        code, out, _ = run("pause", "bands")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.files()), 1)
        row, = self.requests()
        self.assertEqual((row["action"], row["project"], row["status"], row["confirmed"]),
                         ("pause", "bands", "pending", None))
        self.assertIn("Recorded only", out)

    def test_start_is_refused_while_the_kill_switch_is_active(self):
        (self.home / "work" / "state").mkdir(parents=True)
        (self.home / "work" / "state" / "JARVIS_STOP").write_text("x\n")
        before = self.files()
        code, _, err = run("start", "bandduder")
        self.assertEqual(code, 2)
        self.assertIn("kill switch", err)
        self.assertEqual(self.files(), before)

    def test_private_and_unknown_projects_are_refused(self):
        for name in ("consoleiq", "cisco", "tac-track", "../state", "andrea"):
            code, _, err = run("stop", name)
            self.assertEqual(code, 2, name)
            self.assertTrue(err.startswith("Refused:"), err)
        self.assertEqual(self.files(), [])

    def test_status_and_requests_only_read(self):
        run("pause", "bandduder")
        before = self.files()
        code, out, _ = run("status")
        self.assertEqual(code, 0)
        self.assertIn("- Kill switch: off", out)
        self.assertIn("- bandduder: no stop file", out)
        self.assertIn("Requests recorded, not yet acted on: 1 (pause=1)", out)
        code, out, _ = run("requests")
        self.assertEqual(code, 0)
        self.assertIn("pause bandduder", out)
        self.assertEqual(self.files(), before)


class RiskyControls(Base):
    def test_risky_action_without_confirmation_changes_nothing_and_asks_once(self):
        for argv, phrase in ((("stop-all",), "stop all lanes"),
                             (("resume-all",), "resume all lanes"),
                             (("resume", "bandduder"), "resume bandduder"),
                             (("prioritize", "bands", "2"), "prioritize bands 2")):
            before = self.files()
            code, out, err = run(*argv)
            self.assertEqual(code, 3, argv)
            self.assertEqual(out, f"Nothing changed. To do this, send exactly: {phrase}\n")
            self.assertEqual(err, "")
            self.assertEqual(self.files(), before)

    def test_confirmation_of_a_different_action_is_refused(self):
        (self.home / "work" / "bandduder-1224" / "STOP").write_text("x\n")
        before = self.files()
        wrong = {"stop-all": ("resume all lanes", "yes", "stop-all"),
                 "resume-all": ("stop all lanes",),
                 "resume": ("resume bands", "resume all lanes"),
                 "prioritize": ("prioritize bands 3", "prioritize bands", "pause bands")}
        for action, phrases in wrong.items():
            argv = (action, "bands", "2") if action == "prioritize" else ((action, "bandduder") if action == "resume" else (action,))
            for phrase in phrases:
                code, out, err = run(*argv, "--confirm", phrase)
                self.assertEqual(code, 2, (argv, phrase))
                self.assertIn("Nothing changed", err)
                self.assertNotIn("recorded", out)
        self.assertEqual(self.files(), before)

    def test_a_confirmation_for_another_action_never_runs_a_plain_action(self):
        for phrase in ("stop all lanes", "resume all lanes", "prioritize bandduder 1", "stop bands"):
            code, _, err = run("stop", "bandduder", "--confirm", phrase)
            self.assertEqual(code, 2, phrase)
            self.assertIn("send exactly: stop bandduder", err)
        self.assertEqual(self.files(), [])
        code, out, _ = run("stop", "bandduder", "--confirm", "stop bandduder")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.files(), ["work/bandduder-1224/STOP", "work/bandduder-1224/m4/STOP"])

    def test_prioritize_with_its_own_confirmation_records_one_request(self):
        code, out, _ = run("prioritize", "bandduder", "1", "--confirm", "prioritize bandduder 1")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.files()), 1)
        row, = self.requests()
        self.assertEqual((row["action"], row["project"], row["priority"], row["confirmed"]),
                         ("prioritize", "bandduder", 1, "prioritize bandduder 1"))
        for bad in ("0", "6", "high"):
            code, _, _ = run("prioritize", "bandduder", bad, "--confirm", f"prioritize bandduder {bad}")
            self.assertEqual(code, 2, bad)
        self.assertEqual(len(self.files()), 1)


FAKE_TABLE = {
    1: {"cmdline": "/sbin/init", "ppid": 0},
    100: {"cmdline": "sshd: jeff@pts/0", "ppid": 1},
    101: {"cmdline": "python3 /home/jeff/work/setup/tools/andrea_health.py", "ppid": 1},
    102: {"cmdline": "/usr/bin/openclaw gateway --port 18789", "ppid": 1},
    103: {"cmdline": "/lib/systemd/systemd --user", "ppid": 1},
    104: {"cmdline": "/bin/bash /home/jeff/work/setup/tools/m4-lane.sh bandduder", "ppid": 1},
    105: {"cmdline": "python3 /home/jeff/work/setup/tools/minimax-code --prompt x", "ppid": 104},
    106: {"cmdline": "/bin/bash /home/jeff/work/setup/tools/go3.sh /job /work claude 4", "ppid": 1},
    107: {"cmdline": "/bin/bash /home/jeff/work/setup/tools/codex-lane.sh candace", "ppid": 1},
    108: {"cmdline": "sshd: jeff@pts/1", "ppid": 100},
    109: {"cmdline": "/bin/bash /home/jeff/work/setup/tools/m4-lane.sh andrea-nano", "ppid": 102},
    500: {"cmdline": "python3 /home/jeff/bin/andrea-lane-control stop-all", "ppid": 109},
    501: {"cmdline": "python3 /home/jeff/work/setup/tools/minimax-code --prompt y", "ppid": 104},
}


class StopAll(Base):
    def test_protected_processes_are_never_targeted(self):
        self.assertEqual(mod.find_worker_pids(FAKE_TABLE, self_pid=500), [104, 105, 106, 107, 501])
        for pid in (100, 101, 102, 103, 108, 109, 500):
            self.assertTrue(mod.is_protected(pid, FAKE_TABLE[pid], {500, 109, 102, 1}), pid)
        # a worker that is not protected and not this process or one of its parents stays a target
        self.assertFalse(mod.is_protected(501, FAKE_TABLE[501], {500, 109, 102, 1}))

    def test_stop_all_writes_the_switch_and_signals_only_unprotected_workers(self):
        signaled = []
        with mock.patch.object(mod.os, "getpid", return_value=500):
            code, out, _ = run("stop-all", "--confirm", "stop all lanes", table=FAKE_TABLE, killer=signaled.append)
        self.assertEqual(code, 0, out)
        self.assertEqual(signaled, [104, 105, 106, 107, 501])
        self.assertEqual(self.files(), ["work/state/JARVIS_STOP"])
        self.assertTrue((self.home / "work" / "state" / "JARVIS_STOP").read_text().startswith("stopped at "))

    def test_real_process_table_is_only_read(self):
        table = mod.read_process_table()
        self.assertIn(os.getpid(), table)
        self.assertTrue(table[os.getpid()]["cmdline"])
        self.assertNotIn(os.getpid(), mod.find_worker_pids(table))


class SignalRecheck(Base):
    """The real killer reads the command line again right before it signals."""

    def _proc(self, rows):
        root = Path(self.home) / "proc"
        for pid, cmdline in rows.items():
            (root / str(pid)).mkdir(parents=True)
            (root / str(pid) / "cmdline").write_bytes(cmdline.encode() + b"\0")
        return root

    def test_terminate_rechecks_the_process_before_signaling(self):
        root = self._proc({
            500: "/bin/bash /home/jeff/work/setup/tools/go3.sh",
            501: "python3 -m openclaw gateway",
            502: "/bin/bash /home/jeff/work/setup/tools/m4-lane.sh --openclaw",
            503: "python3 -c pass",
            504: "",
        })
        with mock.patch.object(mod.os, "kill") as kill:
            self.assertTrue(mod.terminate(500, root))
            self.assertFalse(mod.terminate(501, root))
            self.assertFalse(mod.terminate(502, root))
            self.assertFalse(mod.terminate(503, root))
            self.assertFalse(mod.terminate(504, root))
            self.assertFalse(mod.terminate(505, root))  # gone
            self.assertFalse(mod.terminate(1, root))
        kill.assert_called_once_with(500, mod.signal.SIGTERM)

    def test_a_worker_that_changed_is_reported_as_not_signaled(self):
        table = {500: {"cmdline": "/bin/bash /home/jeff/work/setup/tools/go3.sh", "ppid": 1}}
        code, out, _ = run("stop-all", "--confirm", "stop all lanes", table=table, killer=lambda pid: False)
        self.assertEqual(code, mod.EXIT_OK)
        self.assertIn("created", out)
        self.assertNotIn("signaled SIGTERM", out)
        self.assertIn("not signaled", out)


class RoundTripAndDryRun(Base):
    def test_stop_and_resume_round_trip(self):
        self.assertEqual(run("stop", "bandduder")[0], 0)
        self.assertIn("- bandduder: stopped (stop file)", run("status")[1])
        self.assertEqual(run("stop", "bandduder")[0], 0)  # already stopped, nothing more
        self.assertEqual(run("start", "bandduder")[0], 2)  # must be resumed first

        before = self.files()
        self.assertEqual(run("resume", "bandduder")[0], 3)
        self.assertEqual(self.files(), before)

        code, out, _ = run("resume", "bandduder", "--confirm", "resume bandduder")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.files(), ["work/state/andrea-lane-control/requests/" + p.name
                                        for p in (self.home / "work/state/andrea-lane-control/requests").glob("*.json")])
        self.assertEqual(self.requests()[0]["action"], "resume")
        self.assertIn("- bandduder: no stop file", run("status")[1])

    def test_dry_run_lists_exactly_what_would_change(self):
        signaled = []
        for argv in (("stop", "bands"), ("pause", "bands"), ("prioritize", "bands", "2"),
                     ("stop-all",), ("resume-all",), ("resume", "bands")):
            before = self.files()
            code, out, _ = self.run_as_lane(*argv, "--dry-run", killer=signaled.append)
            self.assertEqual(code, 0, argv)
            self.assertEqual(self.files(), before, argv)
            self.assertEqual(signaled, [])
            self.assertTrue(out.startswith("Dry run: nothing changed.\n"))

        code, dry, _ = self.run_as_lane("stop-all", "--dry-run", killer=signaled.append)
        self.assertEqual(dry.splitlines(), [
            "Dry run: nothing changed.",
            "- would create " + str(self.home / "work/state/JARVIS_STOP"),
            "- would signal SIGTERM pid 104",
            "- would signal SIGTERM pid 105",
            "- would signal SIGTERM pid 106",
            "- would signal SIGTERM pid 107",
            "- would signal SIGTERM pid 501",
            "- needs confirmation: stop all lanes",
        ])
        code, done, _ = self.run_as_lane("stop-all", "--confirm", "stop all lanes", killer=signaled.append)
        changed = [line.replace("- created ", "- would create ").replace("- signaled ", "- would signal ")
                   for line in done.splitlines() if line.startswith(("- created", "- signaled"))]
        self.assertEqual(changed, dry.splitlines()[1:7])
        self.assertEqual(signaled, [104, 105, 106, 107, 501])

    def run_as_lane(self, *argv, killer):
        """Run as pid 500 in the fake table: a control asked for from inside the andrea-nano lane."""
        with mock.patch.object(mod.os, "getpid", return_value=500):
            return run(*argv, table=FAKE_TABLE, killer=killer)

    def test_command_line_in_a_temp_home(self):
        code, out, _ = cli("stop", "bandduder", home=self.home)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / "work/bandduder-1224/STOP").is_file())
        code, out, _ = cli("--dry-run", "resume", "bandduder", home=self.home)
        self.assertEqual(code, 0, out)
        self.assertIn("- would remove " + str(self.home / "work/bandduder-1224/STOP"), out)
        self.assertTrue((self.home / "work/bandduder-1224/STOP").is_file())
        code, out, _ = cli("stop-all", home=self.home)  # never reaches the process list
        self.assertEqual(code, 3)
        self.assertEqual(out, "Nothing changed. To do this, send exactly: stop all lanes\n")
        self.assertFalse((self.home / "work/state/JARVIS_STOP").exists())


if __name__ == "__main__":
    unittest.main()
