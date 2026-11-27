#!/usr/bin/env bash
#
# Loader for the extended integration test.
#
# The test runs all five session pipelines end to end, including the optional
# tasks, so it contains every solution. The repository is public, so the test
# itself is encrypted (`tests/test_extended.sh.enc`) and only the instructor,
# who has the key, can run it.
#
# Usage (instructor):
#   pixi run test-extended          # then type the key at the hidden prompt
#   VAJE_KEY=... pixi run test-extended   (non-interactive)
#
# Never pass the key as an argument: other users can read it with `ps`
# (it still works, with a warning).
#
# This test is not meant for students: to verify their installation they run
# `pixi run test`, which is public and needs no key.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

ENC="tests/test_extended.sh.enc"
# shellcheck source=tests/lib_key.sh
source tests/lib_key.sh
KEY="$(read_key "${1:-}")"

if [ -z "$KEY" ]; then
    cat >&2 <<'EOF'
==========================================================
  RAZŠIRJENI TEST JE ZAKLENJEN
==========================================================
Ta test je namenjen učitelju in zahteva ključ. Zaženite

    pixi run test-extended

in ključ vnesite, ko vas skripta vpraša zanj.

Za preverjanje svoje namestitve uporabite javni test, ki
ključa ne potrebuje:

    pixi run test
==========================================================
EOF
    exit 2
fi

if [ ! -f "$ENC" ]; then
    echo "[NAPAKA] Šifrirane datoteke $ENC ni." >&2
    exit 1
fi

if ! command -v openssl >/dev/null 2>&1; then
    echo "[NAPAKA] Program openssl ni na voljo, odklepanje ni mogoče." >&2
    exit 1
fi

TMP="$(mktemp -t vaje_extended.XXXXXXXX)"
chmod 600 "$TMP"
cleanup() { rm -f "$TMP"; }
trap cleanup EXIT INT TERM

if ! VAJE_KEY="$KEY" openssl enc -aes-256-cbc -pbkdf2 -a -d -in "$ENC" -out "$TMP" -pass env:VAJE_KEY 2>/dev/null; then
    echo "[NAPAKA] Napačen ključ — testa ni mogoče odkleniti." >&2
    exit 3
fi

# Make sure the decrypted content really is a script and not random bytes:
# a wrong key can occasionally produce output without reporting an error.
if ! head -n 1 "$TMP" | grep -q '^#!/usr/bin/env bash'; then
    echo "[NAPAKA] Napačen ključ — odšifrirana vsebina ni veljavna skripta." >&2
    exit 3
fi

# Where the test is authored, the plain source must be what was sealed: otherwise
# this run tests an old .enc while its sync check reads the newer source on disk.
if [ -f tests/test_extended_src.sh ] && ! cmp -s tests/test_extended_src.sh "$TMP"; then
    echo "[NAPAKA] $ENC ni usklajena s tests/test_extended_src.sh. Najprej poženite: bash tests/seal_extended.sh" >&2
    exit 1
fi

# The script runs from a temporary file, so pass the repository path explicitly.
# Run it without the key in its environment, so no child process inherits it.
export VAJE_REPO_ROOT="$REPO_ROOT"
unset KEY
env -u VAJE_KEY bash "$TMP"
