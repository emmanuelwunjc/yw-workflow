# Atomic directory creation via Python os.mkdir (raw mkdir(2) syscall) so GNU-compatible
# mkdir replacements cannot race on EEXIST.
# Returns: 0 = created, 2 = already exists (EEXIST), 3 (or other non-0/2 on python3 failure) = error.
atomic_mkdir() {
  python3 -c '
import errno, os, sys
try:
    os.mkdir(sys.argv[1])
except OSError as e:
    sys.exit(2 if e.errno == errno.EEXIST else 3)
' "$1" 2>/dev/null
}
