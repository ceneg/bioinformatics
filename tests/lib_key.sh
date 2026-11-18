# Shared by tests/test_extended.sh and tests/seal_extended.sh (sourced, not run).
#
# The key must never travel as a command-line argument: process arguments are
# readable by every account on the machine (`ps aux`, /proc/<pid>/cmdline), and
# the extended test runs for minutes on the shared teaching server.

# read_key [ARG]: print the key, taken from (1) ARG — accepted, with a warning —
# (2) $VAJE_KEY, or (3) a hidden prompt when stdin is a terminal. Prints nothing
# when there is no key.
read_key() {
    local key=""
    if [ -n "${1:-}" ]; then
        echo "[OPOZORILO] Ključ v ukazni vrstici lahko vidijo drugi uporabniki tega računalnika" >&2
        echo "            (ukaz ps). Raje ga vnesite, ko vas skripta vpraša zanj." >&2
        key="$1"
    elif [ -n "${VAJE_KEY:-}" ]; then
        key="$VAJE_KEY"
    elif [ -t 0 ]; then
        read -rs -p "Ključ: " key </dev/tty || key=""
        echo >&2
    fi
    printf '%s' "$key"
}
