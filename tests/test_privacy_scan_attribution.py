"""Pin which history a privacy-scan finding belongs to.

The offline gate runs `first-officer/privacy/scan.py`. The history scan used to
read every ref (`git log --all`), and CI checks out with `fetch-depth: 0`, which
fetches every branch. A commit that exists only on another branch was therefore
reported against any pull request. On this branch the gate reported two `email`
findings in `tests/first_officer/test_andrea_media.py`, at commits 5b5ffca and
11fcdc6d. Neither commit is in this branch's history.

The scanner now reads the commits the checked-out commit reaches, which is what
its own description promises, so a finding belongs to the checkout that carries
it. `--all-refs` keeps the whole-clone audit available.

These tests run the repository's own scanner, exactly as the gate runs it, to
show:

* the files and the commits this branch can reach are clean;
* an address committed only on another ref is not reported against this
  checkout, and leaves with that ref;
* a whole-clone audit still reports that address with its commit, and every
  finding it reports for this checkout names a commit this branch cannot reach.

No rule, exemption or fixture list is changed.
"""

import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("fo_privacy_scan", ROOT / "first-officer/privacy/scan.py")
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)

# A reserved test domain, so the probe address belongs to nobody. It is assembled
# from its parts so that this file itself holds no address for the scanner to flag.
PROBE_ADDRESS = "scan-probe" + "@" + "scan-probe.test"
PROBE_COMMITTER = "probe" + "@" + "scan-probe.test"
PROBE_PATH = "tests/fixtures/privacy-scan-attribution/probe.commit-main.json"


def _git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode:
        raise AssertionError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result


def _reaches(root, commit):
    """True when the checked-out commit's history contains `commit`."""
    return _git(root, "merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode == 0


class PrivacyScanAttributionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="privacy-scan-attribution-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _head_only_clone(self, name):
        """A full copy of the checked-out commit's history alone: no other ref is present.

        The commit is fetched by name (`HEAD`), so this works for a detached checkout too.
        """
        root = self.tmp / name
        root.mkdir(parents=True)
        _git(root, "init", "--quiet", str(root))
        _git(root, "fetch", "--quiet", "--no-tags", str(ROOT), "HEAD:refs/heads/own")
        _git(root, "checkout", "--quiet", "own")
        return root

    def test_the_files_and_commits_this_branch_reaches_are_clean(self):
        clone = self._head_only_clone("own")
        history_findings, commits = scan.scan_history(clone)
        file_findings, files = scan.scan_files(clone)
        log_findings, logs = scan.default_logs(clone)
        text, code = scan.report({"files": files, "commits": commits, "logs": logs,
                                  "findings": file_findings + history_findings + log_findings})
        self.assertEqual(code, 0, text)
        self.assertGreater(commits, 0)
        self.assertEqual(_git(clone, "rev-list", "HEAD", "--count").stdout.strip(), str(commits))

    def test_an_address_on_another_ref_is_not_reported_against_this_checkout(self):
        clone = self._head_only_clone("foreign")
        head = _git(clone, "rev-parse", "HEAD").stdout.strip()
        _git(clone, "checkout", "--quiet", "-b", "foreign-probe")
        probe = clone / PROBE_PATH
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text('{"sha": "' + "0" * 40 + '", "author": "' + PROBE_ADDRESS + '"}\n', encoding="utf-8")
        _git(clone, "add", PROBE_PATH)
        _git(clone, "-c", "user.name=probe", "-c", "user.email=" + PROBE_COMMITTER,
             "commit", "--quiet", "-m", "Probe: an address on a ref outside the branch")
        foreign = _git(clone, "rev-parse", "HEAD").stdout.strip()
        _git(clone, "checkout", "--quiet", "own")
        # The probe commit is on another ref only. This checkout cannot reach it.
        self.assertFalse(_reaches(clone, foreign))

        # As the gate runs it: nothing is reported against this checkout.
        self.assertEqual(scan.scan_history(clone)[0], [])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(scan.main(["--root", str(clone)]), 0)
        self.assertNotIn(PROBE_ADDRESS, stderr.getvalue())

        # A whole-clone audit still reports it, with the commit that carries it.
        findings, _commits = scan.scan_history(clone, all_refs=True)
        reported = [(item["rule"], item["commit"], item["path"]) for item in findings]
        self.assertIn(("email", foreign, PROBE_PATH), reported)
        self.assertFalse([item for item in findings if item["commit"] == head], findings)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(scan.main(["--root", str(clone), "--all-refs"]), 1)
        self.assertIn(f"email {foreign} {PROBE_PATH}", stderr.getvalue())
        self.assertNotIn(PROBE_ADDRESS, stderr.getvalue())

        # Removing the foreign ref removes the finding from the audit too.
        _git(clone, "branch", "-D", "foreign-probe")
        self.assertEqual(scan.scan_history(clone, all_refs=True)[0], [])

    def test_every_finding_a_whole_clone_audit_reports_names_a_commit_this_branch_cannot_reach(self):
        findings, commits = scan.scan_history(ROOT, all_refs=True)
        self.assertGreater(commits, 0)
        for finding in findings:
            commit = finding["commit"]
            self.assertFalse(
                _reaches(ROOT, commit),
                f"the audit reported {finding['rule']} at {commit} {finding['path']}, "
                "which is in this branch's history",
            )


if __name__ == "__main__":
    unittest.main()
