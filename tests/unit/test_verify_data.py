"""Characterization tests for scripts/verify_data.py (refactor plan, T-A).

Every test builds a throwaway repository in a temporary directory and points the
module's REPO_ROOT / DATA_DIR at it, so the real data/ is never touched. The git
identity is passed with `-c` on each command; no git config is written.
"""
import contextlib
import gzip
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import verify_data as vd  # noqa: E402

GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]


def fastq_bytes(records: int) -> bytes:
    """A gzip FASTQ with the given number of 4-line records."""
    text = "".join(f"@r{i}\nACGTACGTAC\n+\nIIIIIIIIII\n" for i in range(records))
    return gzip.compress(text.encode(), mtime=0)


def vcf_text(variants: int = vd.EXPECTED_VCF_VARIANTS,
             samples: int = vd.EXPECTED_VCF_SAMPLES) -> str:
    names = "\t".join(f"S{i}" for i in range(samples))
    head = ("##fileformat=VCFv4.2\n"
            f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{names}\n")
    gts = "\t".join("0/1" for _ in range(samples))
    body = "".join(f"1\t{i + 1}\t.\tA\tC\t50\tPASS\t.\tGT\t{gts}\n" for i in range(variants))
    return head + body


class Fixture(unittest.TestCase):
    """A temporary repository with a minimal data/ tree."""

    in_git = True

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._tmp.name)
        self.data = self.root / "data"
        (self.data / "session1").mkdir(parents=True)
        (self.data / "session4").mkdir(parents=True)
        self.fq1 = self.data / "session1" / "yeast_R1.fastq.gz"
        self.fq2 = self.data / "session1" / "yeast_R2.fastq.gz"
        self.vcf = self.data / "session4" / "population_structure.vcf"
        self.fq1.write_bytes(fastq_bytes(1000))
        self.fq2.write_bytes(fastq_bytes(1000))
        self.vcf.write_text(vcf_text())
        self.original = self.fq1.read_bytes()
        if self.in_git:
            self.git("init", "-q", ".")
            self.git("add", "data")
            self.git("commit", "-q", "-m", "fixture")
        self._patches = [mock.patch.object(vd, "REPO_ROOT", self.root),
                         mock.patch.object(vd, "DATA_DIR", self.data),
                         mock.patch.object(vd, "EXPECTED_FASTQ", {"session1": 2}),
                         mock.patch.object(vd, "REQUIRED_INPUTS",
                                           ("session4/population_structure.vcf",))]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        # Read-only files inside a temp dir are still removable (the dir is writable).
        self._tmp.cleanup()

    def git(self, *args: str) -> None:
        subprocess.run(GIT + list(args), cwd=self.root, check=True,
                       capture_output=True, text=True)

    def run_quiet(self, func, *args):
        """Call func, returning (result, captured stdout)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = func(*args)
        return result, out.getvalue()


class TestRepairInGit(Fixture):

    def test_01_deleted_file_is_restored(self) -> None:
        self.fq1.unlink()
        ok, out = self.run_quiet(vd.repair_missing_inputs)
        self.assertTrue(ok)
        self.assertEqual(self.fq1.read_bytes(), self.original)
        self.assertIn("[MISSING]", out)
        self.assertIn("[RESTORED]", out)

    def test_02a_junk_overwrite_is_restored(self) -> None:
        self.fq1.write_bytes(b"junk")
        ok, out = self.run_quiet(vd.repair_missing_inputs)
        self.assertTrue(ok)
        self.assertEqual(self.fq1.read_bytes(), self.original)
        self.assertIn("[MODIFIED]", out)

    def test_02b_zero_length_is_restored(self) -> None:
        self.fq1.write_bytes(b"")
        ok, _ = self.run_quiet(vd.repair_missing_inputs)
        self.assertTrue(ok)
        self.assertEqual(self.fq1.read_bytes(), self.original)

    def test_03_read_only_corrupted_is_restored(self) -> None:
        self.fq1.write_bytes(b"corrupted")
        self.fq1.chmod(0o444)
        ok, _ = self.run_quiet(vd.repair_missing_inputs)
        self.assertTrue(ok)
        self.assertEqual(self.fq1.read_bytes(), self.original)

    def test_04_failed_restore_is_not_reported_as_restored(self) -> None:
        self.fq1.write_bytes(b"corrupted")
        (self.root / ".git" / "index.lock").touch()
        ok, out = self.run_quiet(vd.repair_missing_inputs)
        self.assertFalse(ok)
        self.assertIn("[FAIL]", out)
        self.assertNotIn("[RESTORED]", out)

    def test_05_staged_new_file_does_not_block_restore(self) -> None:
        new = self.data / "session1" / "new_R1.fastq.gz"
        new.write_bytes(fastq_bytes(1000))
        self.git("add", str(new.relative_to(self.root)))
        self.fq1.write_bytes(b"corrupted")
        ok, out = self.run_quiet(vd.repair_missing_inputs)
        self.assertTrue(ok)
        self.assertEqual(self.fq1.read_bytes(), self.original)
        self.assertIn("[INFO]", out)
        self.assertIn("new_R1.fastq.gz", out)
        self.assertTrue(new.exists())

    def test_06_git_failure_is_not_nothing_to_check(self) -> None:
        real_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if "ls-files" in cmd:
                raise OSError("git not runnable")
            return real_run(cmd, *args, **kwargs)

        with mock.patch.object(vd.subprocess, "run", side_effect=fake_run):
            ok, _ = self.run_quiet(vd.repair_missing_inputs)
        self.assertFalse(ok)


class TestConstants(unittest.TestCase):
    """The real completeness lists (the Fixture replaces them)."""

    def test_08d_every_read_input_is_required(self) -> None:
        # Session 2 optional task 3 reads the ground truth; a zip download has no repair.
        self.assertIn("session2/ground_truth_de_genes.tsv", vd.REQUIRED_INPUTS)


class TestOutsideGit(Fixture):

    in_git = False

    def test_07_truncated_gzip_fails_without_raising(self) -> None:
        self.fq1.write_bytes(self.original[: len(self.original) // 2])
        ok, out = self.run_quiet(vd.verify_fastq_files)
        self.assertFalse(ok)
        self.assertIn("[FAIL]", out)

    def test_08_missing_session_dir_fails(self) -> None:
        for p in (self.fq1, self.fq2):
            p.unlink()
        (self.data / "session1").rmdir()
        with self.assertRaises(SystemExit) as cm:
            self.run_quiet(vd.main)
        self.assertEqual(cm.exception.code, 1)

    def test_08b_complete_fixture_passes(self) -> None:
        with self.assertRaises(SystemExit) as cm:
            self.run_quiet(vd.main)
        self.assertEqual(cm.exception.code, 0)

    def test_08c_missing_required_input_fails(self) -> None:
        self.vcf.unlink()
        ok, out = self.run_quiet(vd.verify_completeness)
        self.assertFalse(ok)
        self.assertIn("population_structure.vcf is missing", out)

    def test_09_low_depth_threshold_table(self) -> None:
        raw = self.data / "session5" / "raw_reads"
        raw.mkdir(parents=True)
        (raw / "Sample9_R1.fastq.gz").write_bytes(fastq_bytes(600))
        ok, _ = self.run_quiet(vd.verify_fastq_files)
        self.assertTrue(ok, "Sample9 with 600 records must pass")
        (raw / "Sample1_R1.fastq.gz").write_bytes(fastq_bytes(600))
        ok, out = self.run_quiet(vd.verify_fastq_files)
        self.assertFalse(ok, "Sample1 with 600 records must fail")
        self.assertIn("Sample1_R1.fastq.gz: only 600 records", out)

    def test_10a_vcf_with_499_variants_fails(self) -> None:
        self.vcf.write_text(vcf_text(variants=499))
        ok, _ = self.run_quiet(vd.verify_vcf)
        self.assertFalse(ok)

    def test_10b_vcf_with_19_samples_fails(self) -> None:
        self.vcf.write_text(vcf_text(samples=19))
        ok, _ = self.run_quiet(vd.verify_vcf)
        self.assertFalse(ok)

    def test_10c_valid_vcf_passes(self) -> None:
        ok, _ = self.run_quiet(vd.verify_vcf)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
