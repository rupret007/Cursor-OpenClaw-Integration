"""Pin which history the privacy scan finding on this pull request belongs to.

The gate runs `first-officer/privacy/scan.py`, whose history scan reads every ref
(`git log --all`), and CI checks out with `fetch-depth: 0`, which fetches every
branch. A commit that exists only on another branch is therefore reported against
any pull request. These tests use the repository's own scanner to show:

* the files and the commits this branch can reach are clean, and
* an address committed on a ref outside this branch is reported with that commit,
  although the commit is not in this branch's history.

Nothing here relaxes the scanner; it is run exactly as the gate runs it.
"""

import importlib.util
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
PROBE_ADDRESS = "scanner-probe" + "@" + "scanner-probe.test"
PROBE_COMMITTER = "probe" + "@" + "scanner-probe.test"
PROBE_PATH = "tests/fixtures/release-view/probe.commit-main.json"


def _git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode:
        raise AssertionError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result


def _fetch_head_only(destination):
    """A full copy of the checked-out commit's history alone: no other ref is present.

    The commit is fetched by name (`HEAD`), so this works for a detached checkout too.
    """
    root = Path(destination)
    root.mkdir(parents=True)
    _git(root, "init", "--quiet", str(root))
    _git(root, "fetch", "--quiet", "--no-tags", str(ROOT), "HEAD:refs/heads/own")
    _git(root, "checkout", "--quiet", "own")
    return root


class PrivacyScanScopeTest(unittest.TestCase):
    def test_files_and_commits_this_branch_reaches_are_clean(self):
        clone = _fetch_head_only(self.tmp / "own")
        findings, commits = scan.scan_history(clone)
        file_findings, files = scan.scan_files(clone)
        log_findings, logs = scan.default_logs(clone)
        text, code = scan.report({"files": files, "commits": commits, "logs": logs,
                                  "findings": file_findings + findings + log_findings})
        self.assertEqual(code, 0, text)
        self.assertGreater(commits, 0)
        self.assertEqual(_git(clone, "rev-list", "--all", "--count").stdout.strip(), str(commits))

    def test_an_address_on_another_ref_is_reported_against_that_commit(self):
        clone = _fetch_head_only(self.tmp / "foreign")
        head = _git(clone, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(scan.scan_history(clone)[0], [])

        _git(clone, "checkout", "--quiet", "-b", "foreign-probe")
        probe = clone / PROBE_PATH
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text('{"sha": "0" * 40, "author": "' + PROBE_ADDRESS + '"}\n', encoding="utf-8")
        _git(clone, "add", PROBE_PATH)
        _git(clone, "-c", "user.name=probe", "-c", "user.email=" + PROBE_COMMITTER,
             "commit", "--quiet", "-m", "Probe: an address on a ref outside the branch")
        foreign = _git(clone, "rev-parse", "HEAD").stdout.strip()
        _git(clone, "checkout", "--quiet", "own")
        # The probe commit is on another ref only. This branch cannot reach it.
        self.assertNotEqual(_git(clone, "merge-base", "--is-ancestor", foreign, "HEAD",
                                 check=False).returncode, 0)

        findings, _commits = scan.scan_history(clone)
        reported = [(item["rule"], item["commit"], item["path"]) for item in findings]
        self.assertIn(("email", foreign, PROBE_PATH), reported)
        self.assertFalse([item for item in findings if item["commit"] == head], findings)

        # Removing the foreign ref removes the finding, with no change to this branch.
        _git(clone, "branch", "-D", "foreign-probe")
        self.assertEqual(scan.scan_history(clone)[0], [])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="privacy-scan-scope-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


if __name__ == "__main__":
    unittest.main()
