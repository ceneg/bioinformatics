#!/usr/bin/env bash
#
# Seal the extended test.
#
# The extended test contains the solution to every task, including the ones
# students have to write themselves. The repository is public, so the plaintext
# source is never published: only the encrypted `test_extended.sh.enc` is.
#
#   tests/test_extended_src.sh   <- plaintext source (NOT in git; edit this one)
#   tests/test_extended.sh.enc   <- encrypted copy (in git)
#   tests/test_extended.sh       <- small loader that asks for the key
#
# Run this script after every change to the source, otherwise the encrypted
# copy goes stale.
#
# Usage:
#   bash tests/seal_extended.sh     # then type the key at the hidden prompt
#   VAJE_KEY=... bash tests/seal_extended.sh
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

SRC="tests/test_extended_src.sh"
ENC="tests/test_extended.sh.enc"

# shellcheck source=tests/lib_key.sh
source tests/lib_key.sh
KEY="$(read_key "${1:-}")"
if [ -z "$KEY" ]; then
    echo "Uporaba: bash tests/seal_extended.sh  (ključ vnesite, ko vas vpraša zanj)" >&2
    exit 2
fi

if [ ! -f "$SRC" ]; then
    echo "[NAPAKA] Izvorne datoteke $SRC ni." >&2
    echo "         Odšifrirajte jo iz $ENC ali jo obnovite iz varnostne kopije." >&2
    exit 1
fi

# Check the source is syntactically valid before sealing it: a broken script
# cannot easily be inspected once encrypted.
if ! bash -n "$SRC"; then
    echo "[NAPAKA] $SRC vsebuje sintaktično napako. Zaklepanje prekinjeno." >&2
    exit 1
fi

# Where the manuals are authored, the solutions in the source must be the printed
# ones (docs/instructor/sync_test_solutions.py); never seal a test that drifted.
if [ -d docs/instructor ]; then
    if ! python3 docs/instructor/sync_test_solutions.py --check; then
        echo "[NAPAKA] Test ne izvaja natisnjenih rešitev. Zaklepanje prekinjeno." >&2
        exit 1
    fi
fi

# Encrypt into a temporary file and replace the committed copy only once the
# result is verified, so a failure never leaves a broken .enc behind.
NEW="$(mktemp "$ENC.XXXXXX")"
TMP="$(mktemp)"
trap 'rm -f "$TMP" "$NEW"' EXIT
VAJE_KEY="$KEY" openssl enc -aes-256-cbc -pbkdf2 -a -salt -in "$SRC" -out "$NEW" -pass env:VAJE_KEY

# Verify the result really decrypts back to the original.
if ! VAJE_KEY="$KEY" openssl enc -aes-256-cbc -pbkdf2 -a -d -in "$NEW" -out "$TMP" -pass env:VAJE_KEY 2>/dev/null; then
    echo "[NAPAKA] Šifrirane datoteke ni mogoče odšifrirati nazaj." >&2
    exit 1
fi
if ! cmp -s "$SRC" "$TMP"; then
    echo "[NAPAKA] Odšifrirana vsebina se ne ujema z izvirnikom." >&2
    exit 1
fi
chmod 644 "$NEW"
mv -f "$NEW" "$ENC"

echo "[OK] $SRC -> $ENC ($(wc -c < "$ENC") bajtov), preverjeno z odšifriranjem."
echo "     Ne pozabite v git dodati $ENC (izvorne datoteke NE)."
