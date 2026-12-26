"""Pin which history a privacy-scan finding reported against this pull request belongs to.

The offline gate (`scripts/test_integration.sh`, step 4) runs
`first-officer/privacy/scan.py`, and `tests/first_officer/test_privacy.py` asserts
that the same scan is clean. The history scan reads every ref (`git log --all`),
and CI checks out with `fetch-depth: 0`, which fetches every branch. A commit
that exists only on another branch is therefore reported against any pull
request.

For this pull request the gate reported two `email` findings in
`tests/first_officer/test_andrea_media.py`, at commits 5b5ffca and 11fcdc6d.
Neither the file nor either commit is in this branch's history.

These tests run the repository's own scanner, as the gate runs it, to show:

* the reported file and commits are not in this branch's checkout or history;
* the files and the commits this branch can reach are clean;
* every finding the gate reports for this checkout names a commit that this
  branch cannot reach;
* an address committed on a ref outside this branch is reported with that
  commit, and removing the ref removes the finding.

Nothing here relaxes the scanner, and no scanner code is changed.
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

MEDIA_FILE = "tests/first_officer/test_andrea_media.py"
# The squash commit that merged #144 (the media fixture) into main.
MEDIA_MERGED_TO_MAIN = "a7e773c07358bd80bab4aca3065136cef0c3a3d4"
MEDIA_COMMITS = (
    "5b5ffca769b99b8fc65e92a2022df044b8985747",
    "11fcdc6de49a461b82de29fc95dc4499be5f6252",
)
# A reserved test domain, so the probe address belongs to nobody. It is assembled
# from its parts so that this file itself holds no address for the scanner to flag.
PROBE_ADDRESS = "scan-probe" + "@" + "scan-probe.test"
PROBE_COMMITTER = "probe" + "@" + "scan-probe.test"
PROBE_PATH = "probe/outside-ref.json"


def _git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode:
        raise AssertionError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result


def _reaches(root, commit):
    """True when the checked-out commit's history contains `commit`."""
    return _git(root, "merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode == 0


class PrivacyScanFindingAttributionTest(unittest.TestCase):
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

    def test_the_reported_media_file_and_commits_are_not_in_this_branch(self):
        # Once #144 merged, main carries the media fixture, so a CI merge ref (or a branch
        # updated from main) contains it. The claim only applies while main does not.
        if _reaches(ROOT, MEDIA_MERGED_TO_MAIN):
            text, code = scan.report(scan.survey(ROOT))
            self.assertEqual(code, 0, text)
            return
        self.assertFalse((ROOT / MEDIA_FILE).exists(), MEDIA_FILE)
        self.assertNotEqual(
            _git(ROOT, "cat-file", "-e", f"HEAD:{MEDIA_FILE}", check=False).returncode, 0,
            f"{MEDIA_FILE} is tracked by this branch",
        )
        file_findings, _files = scan.scan_files(ROOT)
        self.assertEqual([item for item in file_findings if item["path"] == MEDIA_FILE], [])
        for commit in MEDIA_COMMITS:
            present = _git(ROOT, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode == 0
            if not present:
                continue  # the other branch is not fetched here at all
            self.assertFalse(_reaches(ROOT, commit), f"{commit} is in this branch's history")

    def test_the_files_and_commits_this_branch_reaches_are_clean(self):
        clone = self._head_only_clone("own")
        result = scan.survey(clone)
        text, code = scan.report(result)
        self.assertEqual(code, 0, text)
        self.assertGreater(result["commits"], 0)
        self.assertEqual(_git(clone, "rev-list", "--all", "--count").stdout.strip(), str(result["commits"]))

    def test_every_finding_the_gate_reports_names_a_commit_this_branch_cannot_reach(self):
        findings, commits = scan.scan_history(ROOT)
        self.assertGreater(commits, 0)
        for finding in findings:
            commit = finding["commit"]
            self.assertFalse(
                _reaches(ROOT, commit),
                f"the gate reported {finding['rule']} at {commit} {finding['path']}, "
                "which is in this branch's history",
            )

    def test_an_address_on_another_ref_is_reported_with_that_commit_and_leaves_with_the_ref(self):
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
        # The probe commit is on another ref only. This branch cannot reach it.
        self.assertFalse(_reaches(clone, foreign))

        findings, _commits = scan.scan_history(clone)
        reported = [(item["rule"], item["commit"], item["path"]) for item in findings]
        self.assertIn(("email", foreign, PROBE_PATH), reported)
        self.assertFalse([item for item in findings if item["commit"] == head], findings)

        # Removing the foreign ref removes the finding, with no change to this branch.
        _git(clone, "branch", "-D", "foreign-probe")
        self.assertEqual(scan.scan_history(clone)[0], [])


if __name__ == "__main__":
    unittest.main()
