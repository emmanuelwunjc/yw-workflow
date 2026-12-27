# The start lock of start.sh, which sources this file. It needs atomic-mkdir.sh, LOCKS and the EXIT trap on HELD_LOCK.
take_lock() { # $1 = lock dir, $2 = busy label, $3 = spec file
  local rc=0
  atomic_mkdir "$1" || rc=$?
  case $rc in
    0) HELD_LOCK=$1; echo "$3 $(date -u +%FT%TZ) pid $$" > "$1/owner" ;;
    2) echo "$2: locked by $(cat "$1/owner" 2>/dev/null) (no worker started)"; exit 1 ;;
    *) echo "$2: could not take lock (no worker started)"; exit 1 ;;
  esac
}

# The one place that removes an old lock. It removes only a direct child of $LOCKS, and only when its mtime
# is unchanged, so a lock another sweep just took survives. Returns 1 when it removes nothing.
# ponytail: a 1-second window between the mtime read and rm remains, so two sweeps that both
# see a stale lock can both start (2 starts in 2 of 30 forced races). Sweeps are minutes apart.
drop_unchanged_lock() { # $1 = lock dir, $2 = its mtime when the caller judged it old
  local root parent
  case "${1##*/}" in '' | . | ..) echo "not a lock folder, kept: $1" >&2; return 1 ;; esac
  # Both paths are resolved, so a link in either one (e.g. /tmp on macOS) compares equal.
  root=$([ -n "${LOCKS:-}" ] && CDPATH='' cd -P -- "$LOCKS" && pwd -P) \
    && parent=$(CDPATH='' cd -P -- "$(dirname -- "$1")" && pwd -P) \
    && [ "$parent" = "$root" ] && ! [ "$1" -ef "$root" ] || { echo "not a lock in ${LOCKS:-LOCKS}, kept: $1" >&2; return 1; }
  [ "$(date -r "$1" +%s 2>/dev/null)" = "$2" ] && rm -rf -- "$1"
}
