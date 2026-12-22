#!/usr/bin/env python3
"""Verify — and, where possible, repair — the course input datasets.

Every file under `data/session*/` is tracked in git, so a student who deletes or
corrupts an input can get it back byte-exact without any download. This script
detects missing, truncated or modified inputs and restores them from HEAD (the
last commit), so uncommitted changes to data/ are reverted.

Exit codes: 0 = all data present and valid, 1 = validation failed.
"""
import gzip
import pathlib
import subprocess
import sys
import zlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"

# Two session 5 samples taken during antibiotics are deliberately shallow
# (~600-700 reads); every other FASTQ should carry at least 1000 records.
LOW_DEPTH_SAMPLES = ("P03-D07", "P06-D07")
MIN_RECORDS_DEFAULT = 1000
MIN_RECORDS_LOW_DEPTH = 500

EXPECTED_VCF_VARIANTS = 500
EXPECTED_VCF_SAMPLES = 20

# Completeness, checked with or without git (a zip download has no repair).
EXPECTED_FASTQ = {"session1": 2, "session2": 12, "session3": 10, "session5": 48}
REQUIRED_INPUTS = (
    "session2/escherichia_coli_transcriptome.fasta",
    "session2/ground_truth_de_genes.tsv",
    "session3/ecoli_ref_region.fasta",
    "session4/population_structure.vcf",
    "session4/sample_metadata.tsv",
    "session5/amplicon_demux.qza",
    "session5/silva_classifier_excerpt.qza",
    "session5/sample_metadata.tsv",
)
FASTQ_PATTERNS = ("**/*.fastq", "**/*.fastq.gz")


def is_git_worktree() -> bool:
    """True if the repository is a usable git working tree."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=15,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


def git_lines(args: list[str], timeout: int = 60) -> list[str] | None:
    """Run a read-only git command; return its output lines, or None on failure.

    A failure is reported as ``[FAIL]`` so it can never pass for "nothing to do".
    """
    try:
        result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True,
                                text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[FAIL] git {args[0]} failed: {exc}")
        return None
    if result.returncode != 0:
        tail = " ".join(result.stderr.strip().splitlines()[-3:])
        print(f"[FAIL] git {args[0]} failed: {tail}")
        return None
    return [line for line in result.stdout.splitlines() if line.strip()]


def tracked_data_files() -> list[pathlib.Path] | None:
    """All input files under data/ that git knows about; None if git failed."""
    lines = git_lines(["ls-files", "--", "data"], timeout=30)
    return None if lines is None else [REPO_ROOT / line for line in lines]


def new_data_files() -> list[pathlib.Path] | None:
    """Inputs that are staged but not in HEAD yet; None if git failed."""
    lines = git_lines(["diff", "--name-only", "--diff-filter=A", "HEAD", "--", "data"])
    return None if lines is None else [REPO_ROOT / line for line in lines]


def modified_data_files() -> list[pathlib.Path] | None:
    """Input files whose content differs from HEAD; None if git failed.

    Catches corruption and accidental edits, which a missing/empty check alone
    would miss — a file overwritten with junk is still non-empty.
    """
    lines = git_lines(["diff", "--name-only", "HEAD", "--", "data"])
    return None if lines is None else [REPO_ROOT / line for line in lines]


def run_restore(rel: list[str]) -> bool:
    """Restore the given repo-relative paths from HEAD; True if a git command exited 0."""
    # `git restore` exists from git 2.23; fall back to `git checkout` on older versions.
    for cmd in (["git", "restore", "--source=HEAD", "--"], ["git", "checkout", "HEAD", "--"]):
        try:
            result = subprocess.run(cmd + rel, cwd=REPO_ROOT, capture_output=True,
                                    text=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return True
    return False


def restore_from_git(paths: list[pathlib.Path]) -> bool:
    """Restore paths from HEAD. If the batch fails, retry one file at a time.

    Returns True only if every restore command succeeded. Callers must still
    re-check the files: success here is not proof the content is right.
    """
    rel = [str(p.relative_to(REPO_ROOT)) for p in paths]
    if run_restore(rel):
        return True
    return all([run_restore([r]) for r in rel])


def broken_inputs() -> tuple[list[pathlib.Path], list[pathlib.Path], list[pathlib.Path]] | None:
    """Return (absent, changed, new) input files, or None if git failed."""
    tracked = tracked_data_files()
    if tracked is None:
        return None
    new = new_data_files()
    modified = modified_data_files()
    if new is None or modified is None:
        return None
    absent = [p for p in tracked
              if p not in new and (not p.exists() or p.stat().st_size == 0)]
    changed = [p for p in modified if p not in absent and p not in new]
    return absent, changed, new


def repair_missing_inputs() -> bool:
    """Restore any tracked input that is missing, empty or modified.

    Returns False if git could not be queried or something could not be restored.
    """
    found = broken_inputs()
    if found is None:
        return False
    absent, changed, new = found
    for p in new:
        print(f"[INFO] new input not yet committed: {p.relative_to(REPO_ROOT)}")
    broken = absent + changed
    if not broken:
        return True

    print(f"\n=== Repairing {len(broken)} missing or damaged input file(s) ===")
    for p in absent:
        print(f"[MISSING] {p.relative_to(REPO_ROOT)}")
    for p in changed:
        print(f"[MODIFIED] {p.relative_to(REPO_ROOT)} (content differs from the original)")

    # Restoring over a write-protected file works because the directory is
    # writable, but clear the flag first so git never has to fight the mode.
    for p in broken:
        if p.exists():
            try:
                p.chmod(p.stat().st_mode | 0o200)
            except OSError:
                pass

    restore_from_git(broken)
    # Judge the result by asking git again, never by whether the file exists.
    after = broken_inputs()
    if after is None:
        still = set(broken)
    else:
        still = set(after[0]) | set(after[1])
    for p in broken:
        if p not in still:
            print(f"[RESTORED] {p.relative_to(REPO_ROOT)}")
    still_broken = [p for p in broken if p in still]
    for p in still_broken:
        print(f"[FAIL] Could not restore {p.relative_to(REPO_ROOT)}")
    print()
    return not still_broken


def count_fastq_records(path: pathlib.Path) -> int:
    """Number of 4-line records in a (gzipped) FASTQ file."""
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt") as handle:
        return sum(1 for _ in handle) // 4


def fastq_files(directory: pathlib.Path) -> list[pathlib.Path]:
    """All FASTQ files under a directory, recursively."""
    return sorted({p for pattern in FASTQ_PATTERNS for p in directory.glob(pattern)})


def verify_completeness() -> bool:
    """Every session has its FASTQ files and every required input exists."""
    ok = True
    for session, expected in EXPECTED_FASTQ.items():
        found = len(fastq_files(DATA_DIR / session))
        if found < expected:
            print(f"[FAIL] data/{session}: {found} FASTQ file(s), expected {expected}")
            ok = False
    for rel in REQUIRED_INPUTS:
        if not (DATA_DIR / rel).is_file():
            print(f"[FAIL] data/{rel} is missing")
            ok = False
    return ok


def verify_fastq_files() -> bool:
    """Every FASTQ under data/session*/ is readable and deep enough."""
    paths = sorted({p for d in DATA_DIR.glob("session*") for p in fastq_files(d)})

    ok = True
    for path in paths:
        try:
            record_count = count_fastq_records(path)
        except (OSError, EOFError, zlib.error) as exc:
            print(f"[FAIL] {path.relative_to(REPO_ROOT)}: unreadable or truncated ({exc})")
            ok = False
            continue
        size_mb = path.stat().st_size / (1024 * 1024)
        expected_min = (MIN_RECORDS_LOW_DEPTH
                        if any(s in path.name for s in LOW_DEPTH_SAMPLES)
                        else MIN_RECORDS_DEFAULT)

        if record_count < expected_min:
            print(f"[FAIL] {path.relative_to(REPO_ROOT)}: only {record_count} records "
                  f"(Expected >= {expected_min})")
            ok = False
        else:
            print(f"[OK] {path.relative_to(REPO_ROOT)}: {record_count} records ({size_mb:.2f} MB)")
    return ok


def verify_vcf() -> bool:
    """The session 4 VCF has the expected number of variants and samples."""
    vcf_path = DATA_DIR / "session4" / "population_structure.vcf"
    if not vcf_path.exists():
        print("[FAIL] VCF file does not exist and could not be restored.")
        return False

    lines = vcf_path.read_text().splitlines()
    header_lines = [line for line in lines if line.startswith("#")]
    variant_lines = [line for line in lines if not line.startswith("#")]
    samples = header_lines[-1].split("\t")[9:] if header_lines else []

    print("\n=== VCF Validation ===")
    print(f"Header lines count: {len(header_lines)}")
    print(f"Variant records count: {len(variant_lines)}")
    print(f"Samples found in VCF ({len(samples)}): {', '.join(samples)}")

    ok = True
    if len(variant_lines) != EXPECTED_VCF_VARIANTS:
        print(f"[FAIL] VCF variant count is {len(variant_lines)}, "
              f"expected {EXPECTED_VCF_VARIANTS}.")
        ok = False
    if len(samples) != EXPECTED_VCF_SAMPLES:
        print(f"[FAIL] VCF sample count is {len(samples)}, expected {EXPECTED_VCF_SAMPLES}.")
        ok = False
    return ok


def main() -> None:
    """Repair what git can restore, then validate; exit 0 or 1."""
    print("=== Verification of Simulated Data ===")

    if is_git_worktree():
        repairable = repair_missing_inputs()
    else:
        repairable = True
        print("[INFO] Not a git working tree — automatic repair is unavailable.")
        print("       If input files are missing, re-download the repository from")
        print("       https://github.com/ceneg/bioinformatics\n")

    complete = verify_completeness()
    fastq_ok = verify_fastq_files()
    vcf_ok = verify_vcf()

    if repairable and complete and fastq_ok and vcf_ok:
        print("\n[SUCCESS] All datasets successfully validated.")
        sys.exit(0)

    print("\n[ERROR] Validation failed.")
    if not is_git_worktree():
        print("Re-clone the repository to restore the input data:")
        print("  git clone https://github.com/ceneg/bioinformatics")
    else:
        print("Try restoring the input data manually with:")
        print("  git restore --source=HEAD -- data/")
    sys.exit(1)


if __name__ == "__main__":
    main()
