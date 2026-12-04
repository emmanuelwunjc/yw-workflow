#!/bin/bash
# Patrol precheck wrapper for Orca automations (--precheck).
# Prints HEALTHY and exits 1 when idle (skipping the scheduled run).
# Prints anomaly lines or PRECHECK ERROR and exits 0 when action is needed.
# Compatible with /bin/bash 3.2+ and stock macOS /usr/bin/python3.
D=$(cd "$(dirname "$0")" && pwd)
PY=python3
command -v python3 >/dev/null 2>&1 || PY=/usr/bin/python3
out=$("$PY" -I "$D/patrol_check.py" "$@" 2>&1)
rc=$?
if [ "$rc" -eq 1 ] && [ "$out" = "HEALTHY" ]; then
  printf '%s\n' "$out"
  exit 1
fi
if [ "$rc" -ne 0 ]; then
  tail_out=$(printf '%s' "$out" | tail -c 1500)
  printf 'PRECHECK ERROR: patrol_check.py exited %s: %s\n' "$rc" "$tail_out"
  exit 0
fi
printf '%s\n' "$out"
exit 0
