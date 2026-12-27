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


class PathIsolation(Base):
    def setUp(self):
        super().setUp()
        self.job = Path(mod.job_dir("bandduder"))
        self.other = Path(mod.job_dir("bands"))

    def test_linked_m4_refuses_stop_and_resume_before_any_change(self):
        (self.job / "m4").rmdir()
        (self.job / "m4").symlink_to(self.other / "m4")
        for args in (("stop", "bandduder", "--dry-run"), ("stop", "bandduder")):
            code, _, err = cli(*args, home=self.home)
            self.assertEqual(code, mod.EXIT_REFUSED, err)
            self.assertEqual(self.files(), [])
        (self.job / "STOP").write_text("ours")
        (self.other / "m4/STOP").write_text("theirs")
        before = self.files()
        code, _, err = cli("resume", "bandduder", "--confirm", "resume bandduder", home=self.home)
        self.assertEqual(code, mod.EXIT_REFUSED, err)
        self.assertEqual(self.files(), before)
        self.assertEqual((self.other / "m4/STOP").read_text(), "theirs")

    def test_linked_job_and_dangling_stop_cannot_redirect_creates(self):
        (self.job / "STOP").symlink_to(self.other / "STOP")
        self.assertEqual(run("stop", "bandduder")[0], mod.EXIT_REFUSED)
        self.job.rename(self.job.with_suffix(".original"))
        self.job.symlink_to(self.other)
        self.assertEqual(run("stop", "bandduder")[0], mod.EXIT_REFUSED)
        self.assertEqual(self.files(), [])

    def test_linked_switch_or_request_storage_refuses_before_acting(self):
        state = Path(mod.state_dir())
        state.symlink_to(self.other)
        killer = mock.Mock()
        code, _, _ = run("stop-all", "--confirm", "stop all lanes", table=FAKE_TABLE, killer=killer)
        self.assertEqual(code, mod.EXIT_REFUSED)
        killer.assert_not_called()
        state.unlink()
        directory = Path(mod.request_dir())
        directory.parent.mkdir(parents=True)
        directory.symlink_to(self.other)
        (self.job / "STOP").write_text("ours")
        self.assertEqual(run("pause", "bandduder")[0], mod.EXIT_REFUSED)
        self.assertEqual(run("resume", "bandduder", "--confirm", "resume bandduder")[0], mod.EXIT_REFUSED)
        self.assertEqual(self.files(), ["work/bandduder-1224/STOP"])

    def test_directory_swap_after_planning_cannot_redirect_mutations(self):
        apply = mod.apply

        def swap(plan, killer):
            (self.job / "m4").rename(self.job / "saved")
            (self.job / "m4").symlink_to(self.other / "m4")
            return apply(plan, killer)

        for args in (("stop", "bandduder"), ("resume", "bandduder", "--confirm", "resume bandduder")):
            if args[0] == "resume":
                (self.job / "m4").unlink()
                (self.job / "saved").rename(self.job / "m4")
                (self.job / "m4/STOP").write_text("ours")
                (self.other / "m4/STOP").write_text("theirs")
            with mock.patch.object(mod, "apply", swap):
                self.assertEqual(run(*args)[0], mod.EXIT_REFUSED)
            self.assertFalse((self.job / "STOP").exists())
            self.assertEqual((self.other / "m4/STOP").exists(), args[0] == "resume")
            self.assertEqual(self.requests(), [])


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
        wrong = {"stop-all": ("resume all lanes", "yes", "stop-all", "Do not stop all lanes", "stop all lanes please"),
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


def proc(argv, ppid, exe):
    """One fake /proc entry: the same fields read_proc_entry returns."""
    return {"argv": list(argv), "cmdline": " ".join(argv), "ppid": ppid, "starttime": 1000 + ppid, "exe": exe}


FAKE_TABLE = {
    1: proc(["/sbin/init"], 0, "/sbin/init"),
    100: proc(["sshd: jeff@pts/0"], 1, "/usr/sbin/sshd"),
    101: proc(["python3", "/home/jeff/work/setup/tools/andrea_health.py"], 1, "/usr/bin/python3"),
    102: proc(["/usr/bin/openclaw", "gateway", "--port", "18789"], 1, "/usr/bin/openclaw"),
    103: proc(["/lib/systemd/systemd", "--user"], 1, "/lib/systemd/systemd"),
    104: proc(["/bin/bash", "/home/jeff/work/setup/tools/m4-lane.sh", "bandduder"], 1, "/usr/bin/bash"),
    105: proc(["python3", "/home/jeff/work/setup/tools/minimax-code", "--prompt", "x"], 104, "/usr/bin/python3.11"),
    106: proc(["/bin/bash", "/home/jeff/work/setup/tools/go3.sh", "/job", "/work", "claude", "4"], 1, "/usr/bin/bash"),
    107: proc(["/bin/bash", "/home/jeff/work/setup/tools/codex-lane.sh", "candace"], 1, "/usr/bin/bash"),
    108: proc(["sshd: jeff@pts/1"], 100, "/usr/sbin/sshd"),
    109: proc(["/bin/bash", "/home/jeff/work/setup/tools/m4-lane.sh", "andrea-nano"], 102, "/usr/bin/bash"),
    500: proc(["python3", "/home/jeff/bin/andrea-lane-control", "stop-all"], 109, "/usr/bin/python3"),
    501: proc(["python3", "/home/jeff/work/setup/tools/minimax-code", "--prompt", "y"], 104, "/usr/bin/python3.11"),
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
            code, out, _ = run("stop-all", "--confirm", "stop all lanes", table=FAKE_TABLE, killer=lambda step: signaled.append(step["pid"]))
        self.assertEqual(code, 0, out)
        self.assertEqual(signaled, [104, 105, 106, 107, 501])
        self.assertEqual(self.files(), ["work/state/JARVIS_STOP"])
        self.assertTrue((self.home / "work" / "state" / "JARVIS_STOP").read_text().startswith("stopped at "))

    def test_real_process_table_is_only_read(self):
        table = mod.read_process_table()
        self.assertIn(os.getpid(), table)
        self.assertTrue(table[os.getpid()]["cmdline"])
        self.assertNotIn(os.getpid(), mod.find_worker_pids(table))


class WorkerIdentity(Base):
    """A lane worker is the lane script as the executable or as an interpreter's script, and nothing else."""

    def test_option_values_and_inline_code_are_never_scripts(self):
        unrelated = [
            ["python3", "-W", "go3.sh", "unrelated.py"],
            ["python3", "-X", "minimax-code", "unrelated.py"],
            ["bash", "--rcfile", "m4-lane.sh", "unrelated.sh"],
            ["bash", "-lc", "go3.sh"],
            ["node", "--require", "codex-lane.sh", "unrelated.js"],
            ["env", "-u", "minimax-code", "bash", "unrelated.sh"],
            ["bash", "--unknown/go3.sh", "unrelated.sh"],
        ]
        table = {pid: proc(args, 1, "/bin/" + ("bash" if args[0] == "env" else args[0]))
                 for pid, args in enumerate(unrelated, 200)}
        table[220] = proc(["bash", "--", "/tools/go3.sh"], 1, "/bin/bash")
        self.assertEqual(mod.find_worker_pids(table, self_pid=500), [220])
        for args in unrelated:
            self.assertIsNone(mod.worker_script(args), args)

    def test_a_name_elsewhere_in_the_command_line_is_not_a_worker(self):
        table = {
            200: proc(["vim", "/home/jeff/work/setup/tools/go3.sh"], 1, "/usr/bin/vim"),
            201: proc(["grep", "-r", "minimax-code", "/home/jeff/work"], 1, "/usr/bin/grep"),
            202: proc(["less", "/home/jeff/work/setup/tools/m4-lane.sh"], 1, "/usr/bin/less"),
            203: proc(["cat", "/home/jeff/work/setup/tools/codex-lane.sh"], 1, "/usr/bin/cat"),
            204: proc(["python3", "-c", "open('/home/jeff/work/setup/tools/go3.sh').read()"], 1, "/usr/bin/python3"),
            205: proc(["/bin/bash", "-c", "vim /home/jeff/work/setup/tools/go3.sh"], 1, "/usr/bin/bash"),
            206: proc(["/bin/bash", "-c", "tail -f /home/jeff/work/setup/tools/m4-lane.sh"], 1, "/usr/bin/bash"),
            207: proc(["tail", "-f", "/home/jeff/work/setup/tools/minimax-code"], 1, "/usr/bin/tail"),
            208: proc(["/bin/bash", "/home/jeff/work/other/run-lane.sh"], 1, "/usr/bin/bash"),  # not codex-lanes
            209: proc(["sshd: jeff@pts/2"], 1, "/usr/sbin/sshd"),
            # only the name is a lane script: the real executable is something else
            210: proc(["/home/jeff/work/setup/tools/go3.sh", "/job"], 1, "/usr/bin/vim"),
            # the real lane workers
            220: proc(["/bin/bash", "/home/jeff/work/setup/tools/go3.sh", "/job", "/work"], 1, "/usr/bin/bash"),
            221: proc(["/home/jeff/work/setup/tools/m4-lane.sh", "bands"], 1, "/usr/bin/bash"),
            222: proc(["python3", "/home/jeff/work/setup/tools/minimax-code", "--prompt", "x"], 1, "/usr/bin/python3"),
            223: proc(["/bin/bash", "/home/jeff/work/codex-lanes/run-lane.sh", "travis"], 1, "/usr/bin/bash"),
            224: proc(["env", "FOO=bar", "/bin/bash", "/home/jeff/work/setup/tools/codex-lane.sh", "jeff"], 1, "/usr/bin/bash"),
            225: proc(["/home/jeff/bin/minimax-code", "--prompt", "x"], 1, "/home/jeff/bin/minimax-code"),
        }
        with mock.patch.object(mod.os, "getpid", return_value=500):
            self.assertEqual(mod.find_worker_pids(table, self_pid=500), [220, 221, 222, 223, 224, 225])
        self.assertIsNone(mod.worker_script(["vim", "/path/go3.sh"]))
        self.assertEqual(mod.worker_script(["/bin/bash", "/path/go3.sh", "/job"]), "/path/go3.sh")

    def test_a_process_whose_executable_cannot_be_read_is_not_a_target(self):
        good = proc(["/bin/bash", "/home/jeff/work/setup/tools/go3.sh"], 1, "/usr/bin/bash")
        for missing in ("exe", "argv"):
            entry = dict(good)
            entry.pop(missing)
            self.assertFalse(mod.is_lane_worker(entry), missing)
        self.assertTrue(mod.is_lane_worker(good))
        self.assertTrue(mod.is_lane_worker(dict(good, exe="/usr/bin/bash (deleted)")))


class SignalRecheck(Base):
    """The real killer reads the process again right before it signals and compares it with the plan."""

    def _proc(self, rows):
        """rows: {pid: (argv, starttime, exe)}. Returns the fake /proc root."""
        root = Path(self.home) / "proc"
        for pid, (argv, starttime, exe) in rows.items():
            (root / str(pid)).mkdir(parents=True)
            (root / str(pid) / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
            (root / str(pid) / "stat").write_text(f"{pid} (name) S 1 1 1 0 -1 4194560 1 1 1 1 1 1 1 1 20 0 1 0 {starttime} 1 1\n")
            os.symlink(exe, root / str(pid) / "exe")
        return root

    def _plan(self, pid, argv, starttime):
        return {"op": "signal", "pid": pid, "argv": list(argv), "starttime": starttime}

    def test_an_empty_script_argument_is_not_skipped(self):
        argv = ["bash", "", "go3.sh"]
        root = self._proc({500: (argv, 4242, "/usr/bin/bash")})
        entry = mod.read_proc_entry(500, root)
        self.assertEqual(entry["argv"], argv)
        self.assertFalse(mod.is_lane_worker(entry))

    def test_terminate_signals_only_the_exact_process_the_plan_named(self):
        go3 = ["/bin/bash", "/home/jeff/work/setup/tools/go3.sh", "/job"]
        mini = ["python3", "/home/jeff/work/setup/tools/minimax-code", "--prompt", "x"]
        root = self._proc({
            500: (go3, 4242, "/usr/bin/bash"),
            501: (["python3", "-m", "openclaw", "gateway"], 4242, "/usr/bin/python3"),
            502: (["/bin/bash", "/home/jeff/work/setup/tools/m4-lane.sh", "--openclaw"], 4242, "/usr/bin/bash"),
            503: (["python3", "-c", "pass"], 4242, "/usr/bin/python3"),
            504: ([], 4242, "/usr/bin/bash"),
            505: (mini, 4242, "/usr/bin/python3"),
            506: (["vim", "/home/jeff/work/setup/tools/go3.sh"], 4242, "/usr/bin/vim"),
            507: (go3, 4242, "/usr/bin/vim"),  # renamed itself; the kernel says vim
        })
        with (mock.patch.object(mod.os, "getpid", return_value=999),
              mock.patch.object(mod.os, "kill") as kill,
              mock.patch.object(mod.os, "pidfd_open", side_effect=lambda pid: pid + 1000) as bind,
              mock.patch.object(mod.signal, "pidfd_send_signal") as send,
              mock.patch.object(mod.os, "close") as close):
            self.assertTrue(mod.terminate(self._plan(500, go3, 4242), root))
            for pid, argv in ((501, ["python3", "-m", "openclaw", "gateway"]),
                              (502, ["/bin/bash", "/home/jeff/work/setup/tools/m4-lane.sh", "--openclaw"]),
                              (503, ["python3", "-c", "pass"]),
                              (504, []),
                              (505, go3),  # the PID is another lane worker now: a different process
                              (506, go3),
                              (507, go3)):
                self.assertFalse(mod.terminate(self._plan(pid, argv, 4242), root), pid)
            # the same command line with a different start time is a different process
            self.assertFalse(mod.terminate(self._plan(500, go3, 4243), root))
            # a plan that could not record a start time or an argv cannot be verified
            self.assertFalse(mod.terminate({"op": "signal", "pid": 500}, root))
            self.assertFalse(mod.terminate(self._plan(500, go3, None), root))
            self.assertFalse(mod.terminate(self._plan(508, go3, 4242), root))  # gone
            self.assertFalse(mod.terminate(self._plan(1, go3, 4242), root))
        kill.assert_not_called()
        send.assert_called_once_with(1500, mod.signal.SIGTERM)
        self.assertEqual(close.call_args_list, [mock.call(call.args[0] + 1000) for call in bind.call_args_list])

    def test_exit_after_verification_cannot_signal_a_reused_pid(self):
        worker = FAKE_TABLE[104]
        step = self._plan(104, worker["argv"], worker["starttime"])
        calls = mock.Mock()
        calls.bind.return_value = 901
        calls.read.return_value = worker
        # The original worker exits just after the read. Only its descriptor goes stale.
        calls.send.side_effect = ProcessLookupError
        with (mock.patch.object(mod.os, "getpid", return_value=999),
              mock.patch.object(mod.os, "pidfd_open", calls.bind),
              mock.patch.object(mod, "read_proc_entry", calls.read),
              mock.patch.object(mod.signal, "pidfd_send_signal", calls.send),
              mock.patch.object(mod.os, "kill", calls.kill),
              mock.patch.object(mod.os, "close", calls.close)):
            self.assertFalse(mod.terminate(step))
        self.assertEqual(calls.mock_calls, [
            mock.call.bind(104), mock.call.read(104, "/proc"),
            mock.call.send(901, mod.signal.SIGTERM), mock.call.close(901),
        ])

    def test_no_numeric_pid_fallback_when_pidfds_are_unavailable(self):
        worker = FAKE_TABLE[104]
        step = self._plan(104, worker["argv"], worker["starttime"])
        with (mock.patch.object(mod.os, "pidfd_open", side_effect=OSError),
              mock.patch.object(mod, "read_proc_entry", return_value=worker),
              mock.patch.object(mod.signal, "pidfd_send_signal") as send,
              mock.patch.object(mod.os, "kill") as kill):
            self.assertFalse(mod.terminate(step))
        send.assert_not_called()
        kill.assert_not_called()

    def test_stop_all_plan_carries_each_workers_identity(self):
        with mock.patch.object(mod.os, "getpid", return_value=500):
            plan, _ = mod.build_plan("stop-all", None, None, FAKE_TABLE)
        signals = [step for step in plan if step["op"] == "signal"]
        self.assertEqual([step["pid"] for step in signals], [104, 105, 106, 107, 501])
        for step in signals:
            self.assertEqual(step["argv"], FAKE_TABLE[step["pid"]]["argv"])
            self.assertEqual(step["starttime"], FAKE_TABLE[step["pid"]]["starttime"])

    def test_a_worker_that_changed_is_reported_as_not_signaled(self):
        table = {500: proc(["/bin/bash", "/home/jeff/work/setup/tools/go3.sh"], 1, "/usr/bin/bash")}
        code, out, _ = run("stop-all", "--confirm", "stop all lanes", table=table, killer=lambda step: False)
        self.assertEqual(code, mod.EXIT_OK)
        self.assertIn("created", out)
        self.assertNotIn("signaled SIGTERM", out)
        self.assertIn("not signaled", out)


class RoundTripAndDryRun(Base):
    def test_global_resume_clears_only_the_switch_and_start_records_only_a_request(self):
        self.assertEqual(run("stop", "bands")[0], 0)
        flags = self.files()
        self.assertEqual(run("stop-all", "--confirm", "stop all lanes", table={})[0], 0)
        switch = Path(mod.kill_switch())
        code, out, _ = cli("resume-all", "--dry-run", home=self.home)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            "Dry run: nothing changed.", f"- would remove {switch}", "- needs confirmation: resume all lanes",
        ])
        self.assertTrue(switch.exists())
        self.assertEqual(cli("resume-all", "--confirm", "resume all lanes", home=self.home)[0], 0)
        self.assertEqual(self.files(), flags)
        self.assertEqual(cli("start", "andrea-nano", home=self.home)[0], 0)
        row, = self.requests()
        self.assertEqual((row["action"], row["project"], row["confirmed"]), ("start", "andrea-nano", None))
        self.assertEqual(self.files(), flags + [f"work/state/andrea-lane-control/requests/{row['id']}.json"])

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
            code, out, _ = self.run_as_lane(*argv, "--dry-run", killer=lambda step: signaled.append(step["pid"]))
            self.assertEqual(code, 0, argv)
            self.assertEqual(self.files(), before, argv)
            self.assertEqual(signaled, [])
            self.assertTrue(out.startswith("Dry run: nothing changed.\n"))

        code, dry, _ = self.run_as_lane("stop-all", "--dry-run", killer=lambda step: signaled.append(step["pid"]))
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
        code, done, _ = self.run_as_lane("stop-all", "--confirm", "stop all lanes", killer=lambda step: signaled.append(step["pid"]))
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
