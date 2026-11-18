# shellcheck shell=bash
#
# Helpers for the extended integration test (tests/test_extended_src.sh).
#
# This file is public and holds no solution content: only the lock, the cleanup
# and the clean-tree checks, which are the riskiest code in the test (an earlier
# cleanup deleted six FASTQ inputs). Keeping them here lets the unit tests in
# tests/unit/test_lib_extended.py exercise them without the key.
#
# Every function assumes the current directory is the repository root.

# The sealed test requires this exact value, so an old .enc never runs against
# a library whose functions it does not expect (or the other way round).
VAJE_LIB_VERSION=1

# ----------------------------------------------------------------------
# Single-instance lock
# ----------------------------------------------------------------------

# True if a process with this pid exists (signal 0 only tests; nothing is sent).
_pid_alive() {
    local pid="$1"
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" 2>/dev/null && return 0
    # kill -0 also fails for another user's live process; ps still sees it.
    ps -p "$pid" >/dev/null 2>&1
}

# Take the lock DIR. Returns 0 on success, 4 if a live process holds it.
# The pid file is written into a temporary directory that is then renamed onto
# DIR, so the lock never exists without its pid file.
acquire_lock() {
    local dir="$1" tmp pid
    local attempt
    for attempt in 1 2; do
        tmp="$(mktemp -d "${dir}.new.XXXXXX")" || return 1
        echo "$$" > "$tmp/pid"
        if mv -T "$tmp" "$dir" 2>/dev/null; then
            return 0
        fi
        rm -rf "$tmp"
        [ "$attempt" -eq 2 ] && break
        pid="$(cat "$dir/pid" 2>/dev/null || true)"
        if _pid_alive "$pid"; then
            break
        fi
        echo "[INFO] Removing stale lock left by process ${pid:-<unknown>}" >&2
        rm -rf "$dir"
    done
    echo "[ERROR] Another extended test is already running (found $dir)." >&2
    echo "        Wait for it to finish. If it died, remove the lock with:" >&2
    echo "            rm -rf $dir" >&2
    return 4
}

# Release the lock DIR, but only if this process holds it.
release_lock() {
    local dir="$1"
    [ "$(cat "$dir/pid" 2>/dev/null || true)" = "$$" ] && rm -rf "$dir"
    return 0
}

# ----------------------------------------------------------------------
# Tracked-file guard and cleanup
# ----------------------------------------------------------------------

declare -gA TRACKED_PATHS=()
declare -gA _TRACKED_DIRS=()

# Fill TRACKED_PATHS with every git-tracked path. Returns 1 if the list is empty
# (for example when this is not a git repository), so callers can refuse to delete.
load_tracked_paths() {
    TRACKED_PATHS=()
    _TRACKED_DIRS=()
    local f d
    while IFS= read -r -d '' f; do
        [ -n "$f" ] || continue
        TRACKED_PATHS["$f"]=1
        d="$f"
        while [[ "$d" == */* ]]; do
            d="${d%/*}"
            _TRACKED_DIRS["$d"]=1
        done
    done < <(git ls-files -z 2>/dev/null || true)
    [ "${#TRACKED_PATHS[@]}" -gt 0 ]
}

# True when the path, or anything inside it, is tracked by git.
is_protected() {
    local p="${1#./}"
    p="${p%/}"
    [ -n "${TRACKED_PATHS[$p]:-}" ] || [ -n "${_TRACKED_DIRS[$p]:-}" ]
}

# Remove every existing, unprotected path matching the glob patterns.
# Returns 1, deleting nothing, if the tracked list is empty.
remove_artifacts() {
    if [ "${#TRACKED_PATHS[@]}" -eq 0 ]; then
        echo "[ERROR] The git file list is empty; refusing to delete anything." >&2
        return 1
    fi
    local pat path count=0
    for pat in "$@"; do
        # Unquoted on purpose: the pattern is a glob. Matches are not word-split.
        for path in $pat; do
            [ -e "$path" ] || [ -L "$path" ] || continue
            is_protected "$path" && continue
            rm -rf -- "$path"
            count=$((count + 1))
        done
    done
    echo "[CLEAN] Removed $count path(s)."
}

# ----------------------------------------------------------------------
# Clean-tree checks
# ----------------------------------------------------------------------

# Write a sorted listing of the tree to FILE, without .pixi/ and .git/.
# Uses find, not git status, so .gitignore cannot hide a leftover.
snapshot_tree() {
    find . \( -name .pixi -o -name .git \) -prune -o -print | LC_ALL=C sort > "$1"
}

# Print the paths in CURRENT that are not in BASELINE, without the leading ./,
# showing only the topmost new path of each new directory tree. Paths given as
# further arguments (and everything beneath them) are ignored.
leftovers() {
    local base="$1" cur="$2"
    shift 2
    LC_ALL=C comm -13 "$base" "$cur" | awk -v skip="$(printf '%s\n' "$@")" '
        BEGIN { n = split(skip, s, "\n"); for (i = 1; i <= n; i++) if (s[i] != "") ign[s[i]] = 1 }
        { p = $0; sub(/^\.\//, "", p); if (p == "" || p == ".") next; order[++k] = p; isnew[p] = 1 }
        END {
            for (i = 1; i <= k; i++) {
                p = order[i]; keep = 1; q = p
                while (keep) {
                    if (q in ign) { keep = 0; break }
                    if (q !~ /\//) break
                    sub(/\/[^\/]*$/, "", q)
                    if (q in isnew) keep = 0
                }
                if (keep) print p
            }
        }'
}

# State of the tracked files (modified, deleted, staged), ignoring untracked ones.
tracked_state() {
    git status --porcelain --untracked-files=no
}
