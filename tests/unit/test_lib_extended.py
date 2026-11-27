"""Tests for tests/lib_extended.sh (refactor plan, T-E).

Each test builds a small git repository in a temporary directory and drives the
library through ``bash -c``, so no real course file is ever touched.
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

LIB = pathlib.Path(__file__).resolve().parents[1] / "lib_extended.sh"
FASTQ = "data/session2/CTL_rep1_R1.fastq.gz"


def git(cwd: pathlib.Path, *args: str) -> None:
    """Run a git command quietly in cwd, failing the test if it fails."""
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class LibExtended(unittest.TestCase):
    """A temporary repository with one tracked FASTQ and an untracked output directory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        (self.root / "data/session2/CTL_rep1").mkdir(parents=True)
        (self.root / FASTQ).write_bytes(b"reads")
        (self.root / "data/session2/CTL_rep1/quant.sf").write_text("x")
        (self.root / ".gitignore").write_text("*.log\n")
        git(self.root, "init", "-q")
        git(self.root, "add", FASTQ, ".gitignore")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@t", "-c",
            "core.hooksPath=/dev/null", "commit", "-q", "-m", "init")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def bash(self, script: str, cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess:
        """Source the library, then run script with errexit and pipefail on."""
        code = f'set -euo pipefail\nsource "{LIB}"\n{script}'
        return subprocess.run(["bash", "-c", code], cwd=cwd or self.root,
                              capture_output=True, text=True, timeout=60)

    def test_1_regression_glob_spares_tracked_input(self) -> None:
        r = self.bash("load_tracked_paths\nremove_artifacts 'data/session2/CTL_rep[123]*'")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / "data/session2/CTL_rep1").exists())
        self.assertTrue((self.root / FASTQ).is_file())
        self.assertIn("Removed 1 path(s)", r.stdout)

    def test_2_directory_holding_tracked_file_is_kept(self) -> None:
        r = self.bash("load_tracked_paths\nremove_artifacts 'data/session*' 'data'")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / FASTQ).is_file())
        self.assertTrue((self.root / "data/session2/CTL_rep1/quant.sf").is_file())
        self.assertIn("Removed 0 path(s)", r.stdout)

    def test_2b_repository_root_is_never_removed(self) -> None:
        (self.root / "stray.txt").write_text("x")
        r = self.bash("load_tracked_paths\nremove_artifacts './' '.'")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "stray.txt").is_file())
        self.assertIn("Removed 0 path(s)", r.stdout)

    def test_3_empty_tracked_list_deletes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            target = pathlib.Path(other) / "spades_out"
            target.mkdir()
            r = self.bash("load_tracked_paths || true\nremove_artifacts 'spades_out*'",
                          cwd=pathlib.Path(other))
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(target.is_dir())

    def test_4_leftovers_sees_ignored_file(self) -> None:
        r = self.bash("snapshot_tree base.lst\n"
                      "touch x.log\nmkdir -p spades_out/sub && touch spades_out/sub/a\n"
                      "snapshot_tree cur.lst\nleftovers base.lst cur.lst cur.lst")
        self.assertEqual(r.returncode, 0, r.stderr)
        # x.log is gitignored and still reported; spades_out is reported once, not per file.
        self.assertEqual(sorted(r.stdout.splitlines()), ["spades_out", "x.log"])

    def test_5_tracked_state_changes_on_edit(self) -> None:
        r = self.bash(f'a="$(tracked_state)"\necho more >> {FASTQ}\nb="$(tracked_state)"\n'
                      '[ "$a" != "$b" ] && [ -z "$a" ]')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_6_lock_live_stale_and_missing_pid(self) -> None:
        live = self.bash("acquire_lock L\nbash -c 'source \"$0\"; acquire_lock L' "
                         f'"{LIB}" || echo "second=$?"')
        self.assertIn("second=4", live.stdout + live.stderr)
        self.assertIn("rm -rf L", live.stderr)

        (self.root / "L").mkdir(exist_ok=True)
        dead = subprocess.Popen(["true"])
        dead.wait()
        (self.root / "L/pid").write_text(f"{dead.pid}\n")
        stale = self.bash('acquire_lock L\n[ "$(cat L/pid)" = "$$" ]\nrelease_lock L\n[ ! -e L ]')
        self.assertEqual(stale.returncode, 0, stale.stderr)
        self.assertIn("Removing stale lock", stale.stderr)

        (self.root / "L").mkdir()
        (self.root / "L/junk").write_text("x")
        nopid = self.bash('acquire_lock L\n[ "$(cat L/pid)" = "$$" ]')
        self.assertEqual(nopid.returncode, 0, nopid.stderr)

    def test_7_path_with_space(self) -> None:
        spaced = self.root / "data/session2/CTL_rep2 copy"
        spaced.mkdir()
        (spaced / "f").write_text("x")
        r = self.bash("snapshot_tree base.lst\n"
                      "touch 'tmp_s1 x.log'\nsnapshot_tree cur.lst\n"
                      "leftovers base.lst cur.lst cur.lst\n"
                      "load_tracked_paths\nremove_artifacts 'data/session2/CTL_rep[123]*'")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("tmp_s1 x.log\n", r.stdout)
        self.assertFalse(spaced.exists())
        self.assertIn("Removed 2 path(s)", r.stdout)
        self.assertTrue((self.root / FASTQ).is_file())

    def test_8_release_lock_leaves_foreign_lock(self) -> None:
        (self.root / "L").mkdir()
        (self.root / "L/pid").write_text(f"{os.getpid()}\n")
        r = self.bash("release_lock L")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "L/pid").is_file())


if __name__ == "__main__":
    unittest.main()
