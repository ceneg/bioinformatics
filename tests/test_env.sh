#!/usr/bin/env bash
set -euo pipefail

# Never let a `pixi run` below re-solve and rewrite pixi.lock on a student
# machine: every environment must come from the committed lockfile.
export PIXI_FROZEN=true

# Ensure we're in the repository root directory
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"


echo "=== Testing Data ==="
if ! command -v python >/dev/null 2>&1; then
    echo "[ERROR] 'python' is not on PATH. Run this check as: pixi run test" >&2
    exit 1
fi
python scripts/verify_data.py

# ----------------------------------------------------------------------
# INSTALL EVERYTHING
# ----------------------------------------------------------------------
# This is the only script students run, and it must leave the machine ready
# for all five sessions on its own. Nothing later in the course may install
# anything — in particular not the extended test, which needs a key students
# do not have. If installation moved there, every lab machine would need the
# instructor present to finish its setup.
#
# The post-link setting has to be configured BEFORE the first environment is
# created. Bioconductor data packages (genomeinfodbdata) ship their metadata in
# a post-link script, which pixi skips by default; an environment created
# before this line would be built without it.
echo "=== Preparing Pixi ==="
pixi config set --local run-post-link-scripts insecure

# Install every environment from the frozen lockfile, so students get the
# instructor's exact pixi.lock with no local resolution drift. This is the slow
# step on a fresh machine (roughly 8 GB across five environments).
echo "=== Installing all environments (first run takes a while) ==="
pixi install --frozen --all

# Belt and braces: Bioconductor's GenomeInfoDbData installs its data in a
# post-link script. `pixi install` normally runs it already, so only re-run it
# when the package does not load — otherwise every run would download it again,
# and a run without network would print a false warning.
echo "Checking the Bioconductor data package (GenomeInfoDbData)..."
if pixi run -e transkriptomika Rscript -e 'library(GenomeInfoDbData)' >/dev/null 2>&1; then
    echo "[OK] GenomeInfoDbData loads; no post-link script needed."
else
    shopt -s dotglob
    for script in .pixi/envs/transkriptomika/bin/*post-link.sh; do
        [ -f "$script" ] || continue
        echo "Running post-link script: $script"
        # Export PREFIX as CONDA_PREFIX for compatibility with Bioconductor scripts
        if ! pixi run -e transkriptomika bash -c 'export PREFIX=$CONDA_PREFIX; bash "$1"' _ "$script"; then
            echo "[WARNING] Post-link script failed: $script"
            echo "          Bioconductor data packages install their metadata from"
            echo "          this script, so the R library check below will fail."
            echo "          The script calls 'yq', which needs 'jq' on PATH. 'jq' is"
            echo "          declared in pixi.toml for exactly this reason -- if it is"
            echo "          missing here, the environment was built from a stale lock."
        fi
    done
    shopt -u dotglob
fi

# ----------------------------------------------------------------------
# Check every tool the sessions use
# ----------------------------------------------------------------------
# Each check must be able to FAIL. A tool that is missing, crashes or dies with
# "Illegal instruction" stops the script here, before the success message.
# Output is captured in a variable (not piped to `head`), so pipefail is safe.

# check_tool ENV PATTERN CMD...: CMD must exit 0 and print a line matching PATTERN.
check_tool() {
    local env="$1" pattern="$2"; shift 2
    local out status=0
    out=$(pixi run -e "$env" "$@" 2>&1) || status=$?
    if [ "$status" -ne 0 ] || ! grep -Eq "$pattern" <<<"$out"; then
        echo "[ERROR] '$*' failed in environment '$env' (exit status $status). Last lines:" >&2
        tail -n 5 <<<"$out" >&2
        exit 1
    fi
    grep -E -m 1 "$pattern" <<<"$out"
}

# check_tool_any_status ENV PATTERN CMD...: only the pattern counts (bwa exits 1
# when run without arguments, even though it works).
check_tool_any_status() {
    local env="$1" pattern="$2"; shift 2
    local out
    out=$(pixi run -e "$env" "$@" 2>&1) || true
    if ! grep -Eq "$pattern" <<<"$out"; then
        echo "[ERROR] '$*' did not run in environment '$env'. Last lines:" >&2
        tail -n 5 <<<"$out" >&2
        exit 1
    fi
    grep -E -m 1 "$pattern" <<<"$out"
}

# check_r ENV LABEL PKG...: every R package must load.
check_r() {
    local env="$1" label="$2"; shift 2
    local expr="" pkg out
    for pkg in "$@"; do expr+="suppressPackageStartupMessages(library($pkg)); "; done
    if ! out=$(pixi run -e "$env" Rscript -e "$expr" 2>&1); then
        echo "[ERROR] R packages missing or broken in $env! Last lines:" >&2
        tail -n 15 <<<"$out" >&2
        exit 1
    fi
    echo "R packages ($label) OK"
}

echo "=== Testing Environments ==="
echo "Checking genomika..."
check_tool genomika 'SPAdes' spades.py --version
check_tool genomika '^fastp' fastp --version
check_tool genomika 'QUAST' quast --version
check_tool genomika 'AUGUSTUS' augustus --version
check_tool genomika '^biopython' python -c 'import Bio; print("biopython", Bio.__version__)'

# `augustus --version` succeeds even on a build that crashes on real input (an
# AVX2 build on an older CPU or under Rosetta 2), so predict genes on a small
# piece of DNA too.
AUG_TMP="$(mktemp)"
trap 'rm -f "$AUG_TMP"' EXIT
head -n 400 data/session3/ecoli_ref_region.fasta > "$AUG_TMP"
aug_status=0
pixi run -e genomika augustus --species=saccharomyces "$AUG_TMP" > /dev/null 2>&1 || aug_status=$?
if [ "$aug_status" -eq 132 ]; then
    echo "[ERROR] Augustus crashed with 'Illegal instruction' (exit 132): this build needs" >&2
    echo "        CPU instructions (AVX2) this computer does not have." >&2
    echo "        See docs/instructor/ENVIRONMENT_TROUBLESHOOTING.md (Augustus)." >&2
    exit 1
elif [ "$aug_status" -ne 0 ]; then
    echo "[ERROR] Augustus gene prediction test failed (exit status $aug_status)." >&2
    exit 1
fi
echo "Augustus gene prediction test OK"

echo "Checking transkriptomika..."
check_tool transkriptomika '^salmon' salmon --version
check_r transkriptomika "tximport, DESeq2, readr, ggplot2, dplyr, pheatmap, jsonlite" \
    tximport DESeq2 readr ggplot2 dplyr pheatmap jsonlite
echo "Checking polimorfizmi..."
check_tool_any_status polimorfizmi '^Version' bwa
check_tool polimorfizmi '^samtools' samtools --version
check_tool polimorfizmi '^bcftools' bcftools --version
check_tool polimorfizmi 'VCFtools' vcftools --version
check_r polimorfizmi "vcfR, adegenet, hierfstat, poppr, ape, ggplot2" \
    vcfR adegenet hierfstat poppr ape ggplot2
echo "Checking qiime2..."
check_tool qiime2 '^QIIME 2 release' qiime info

# ----------------------------------------------------------------------
# Confirm the machine is fully provisioned
# ----------------------------------------------------------------------
# A student must never have to run anything else, so state plainly whether
# every session environment is really on disk. `conda-meta` only exists once
# an environment has been installed completely.
missing=0
for env in genomika transkriptomika polimorfizmi qiime2; do
    if [ -d ".pixi/envs/$env/conda-meta" ]; then
        echo "[OK] Environment '$env' is installed."
    else
        echo "[ERROR] Environment '$env' is NOT installed." >&2
        missing=$((missing + 1))
    fi
done
if [ "$missing" -gt 0 ]; then
    echo "[FAILED] $missing environment(s) missing — rerun this script." >&2
    exit 1
fi

# ----------------------------------------------------------------------
# Protect the input data from accidental modification
# ----------------------------------------------------------------------
# Every file under data/session*/ is a read-only course input. Making them
# non-writable stops an accidental `>` redirect or in-place edit from
# destroying them. The DIRECTORIES stay writable, so the exercises can still
# write their own outputs (e.g. *.sorted.bam, CTL_rep1/) alongside them.
echo "Protecting input data files from accidental overwriting..."
protected=0
while IFS= read -r f; do
    if [ -f "$f" ]; then
        chmod a-w "$f" 2>/dev/null && protected=$((protected + 1))
    fi
done < <(git ls-files -- data 2>/dev/null || true)
if [ "$protected" -gt 0 ]; then
    echo "[OK] Write-protected $protected input files (directories remain writable)."
    echo "     If you ever need to modify one deliberately: chmod u+w <file>"
else
    echo "[INFO] Could not list tracked data files (not a git checkout); skipping."
fi

echo -e "\n[SUCCESS] All environments and data are verified successfully!"
echo "This computer is ready for all five sessions. Nothing else needs to be installed."
