"""Tests for the extended-test seal script and loader (refactor plan, T-D).

Each test copies tests/test_extended.sh, seal_extended.sh and lib_key.sh into a
temporary tree with a tiny stand-in for test_extended_src.sh, so the real
encrypted test and its key are never used.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ("test_extended.sh", "seal_extended.sh", "lib_key.sh")
SOURCE = '#!/usr/bin/env bash\necho ran\necho "KEY=${VAJE_KEY:-unset}"\n'
KEY = "test key $HOME 123"


class SealLoader(unittest.TestCase):
    """A temporary repository-shaped tree holding copies of the scripts."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self.tests = self.root / "tests"
        self.tests.mkdir()
        for name in SCRIPTS:
            shutil.copy2(REPO / "tests" / name, self.tests / name)
        self.src = self.tests / "test_extended_src.sh"
        self.enc = self.tests / "test_extended.sh.enc"
        self.src.write_text(SOURCE, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_script(self, name: str, *args: str, key: str | None = None
                   ) -> subprocess.CompletedProcess:
        """Run a script with stdin from /dev/null (no prompt) and an optional VAJE_KEY."""
        env = {k: v for k, v in os.environ.items() if k != "VAJE_KEY"}
        if key is not None:
            env["VAJE_KEY"] = key
        return subprocess.run(["bash", str(self.tests / name), *args], cwd=self.root,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=60)

    def seal(self) -> None:
        r = self.run_script("seal_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_1_right_key_runs(self) -> None:
        self.seal()
        r = self.run_script("test_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ran", r.stdout)

    def test_2_wrong_key_no_key_missing_enc(self) -> None:
        self.seal()
        self.assertEqual(self.run_script("test_extended.sh", key="wrong").returncode, 3)
        self.assertEqual(self.run_script("test_extended.sh").returncode, 2)
        self.enc.unlink()
        self.assertEqual(self.run_script("test_extended.sh", key=KEY).returncode, 1)

    def test_3_key_is_not_inherited(self) -> None:
        self.seal()
        r = self.run_script("test_extended.sh", key=KEY)
        self.assertIn("KEY=unset", r.stdout)

    def test_4_no_pass_argument_and_positional_warns(self) -> None:
        for name in SCRIPTS:
            self.assertNotIn("pass:", (self.tests / name).read_text(encoding="utf-8"), name)
        self.seal()
        r = self.run_script("test_extended.sh", KEY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ran", r.stdout)
        self.assertIn("OPOZORILO", r.stderr)

    def test_5_syntax_error_is_refused_and_old_enc_kept(self) -> None:
        self.seal()
        before = self.enc.read_bytes()
        self.src.write_text("#!/usr/bin/env bash\nif then\n", encoding="utf-8")
        r = self.run_script("seal_extended.sh", key=KEY)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.enc.read_bytes(), before)
        self.assertEqual(list(self.tests.glob("test_extended.sh.enc.*")), [])

    def test_7_solution_drift_is_refused(self) -> None:
        self.seal()
        before = self.enc.read_bytes()
        tool = self.root / "docs" / "instructor" / "sync_test_solutions.py"
        tool.parent.mkdir(parents=True)
        tool.write_text("import sys\nprint('drift')\nsys.exit(1)\n", encoding="utf-8")
        self.src.write_text(SOURCE + "echo changed\n", encoding="utf-8")
        r = self.run_script("seal_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 1)
        self.assertIn("drift", r.stdout)
        self.assertEqual(self.enc.read_bytes(), before)
        tool.write_text("print('[OK]')\n", encoding="utf-8")
        self.assertEqual(self.run_script("seal_extended.sh", key=KEY).returncode, 0)
        self.assertNotEqual(self.enc.read_bytes(), before)

    def test_8_stale_enc_is_refused_where_source_exists(self) -> None:
        self.seal()
        self.src.write_text(SOURCE + "echo newer\n", encoding="utf-8")
        r = self.run_script("test_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("ran", r.stdout)
        self.assertIn("seal_extended.sh", r.stderr)
        self.src.unlink()  # a clone without the source (student, ~/test/) still runs
        r = self.run_script("test_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_6_key_with_space_and_dollar_round_trips(self) -> None:
        self.seal()
        r = self.run_script("test_extended.sh", key=KEY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_script("test_extended.sh", key="test key").returncode, 3)


if __name__ == "__main__":
    unittest.main()
