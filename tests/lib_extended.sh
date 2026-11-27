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
#
# The extended test must also run on macOS, where /usr/bin/env bash is Apple's
# Bash 3.2 and the tools are BSD: no associative arrays, mapfile or mv -T here.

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

# Rename directory SRC to DST with rename(2), which fails if DST is a non-empty
# directory. This is GNU mv -T; BSD mv would move SRC into an existing DST.
_rename_dir() {
    python3 -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "$1" "$2" 2>/dev/null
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
        if _rename_dir "$tmp" "$dir"; then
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

# Every tracked file and every directory above one, each on its own line, with a
# newline at both ends, so a lookup is one literal match (Bash 3.2 has no
# associative arrays). _TRACKED_COUNT counts the files only.
_TRACKED_SET=$'\n'
_TRACKED_COUNT=0

# Fill the set with every git-tracked path. Returns 1 if the list is empty
# (for example when this is not a git repository), so callers can refuse to delete.
load_tracked_paths() {
    _TRACKED_SET=$'\n'
    _TRACKED_COUNT=0
    local f d
    while IFS= read -r -d '' f; do
        [ -n "$f" ] || continue
        _TRACKED_SET="$_TRACKED_SET$f"$'\n'
        _TRACKED_COUNT=$((_TRACKED_COUNT + 1))
        d="$f"
        while [[ "$d" == */* ]]; do
            d="${d%/*}"
            # A directory already listed has its parents listed too.
            case "$_TRACKED_SET" in *$'\n'"$d"$'\n'*) break ;; esac
            _TRACKED_SET="$_TRACKED_SET$d"$'\n'
        done
    done < <(git ls-files -z 2>/dev/null || true)
    [ "$_TRACKED_COUNT" -gt 0 ]
}

# True when the path, or anything inside it, is tracked by git.
is_protected() {
    local p="${1#./}"
    p="${p%/}"
    # The repository root holds everything: "./" or "." must never be removed.
    case "$p" in ""|.) return 0 ;; esac
    case "$_TRACKED_SET" in *$'\n'"$p"$'\n'*) return 0 ;; esac
    return 1
}

# Remove every existing, unprotected path matching the glob patterns.
# Returns 1, deleting nothing, if the tracked list is empty.
remove_artifacts() {
    if [ "$_TRACKED_COUNT" -eq 0 ]; then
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
    # Through the environment, not -v: BSD awk rejects a newline in a -v value.
    LC_ALL=C comm -13 "$base" "$cur" | _VAJE_SKIP="$(printf '%s\n' "$@")" awk '
        BEGIN { n = split(ENVIRON["_VAJE_SKIP"], s, "\n"); for (i = 1; i <= n; i++) if (s[i] != "") ign[s[i]] = 1 }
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
