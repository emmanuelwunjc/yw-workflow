#!/bin/bash
# Zero-token precheck wrapper for the pinned Gemini Quota watchdog automation (--precheck).
# Prints HEALTHY and exits 1 when no quota exhaustion is found (skips the scheduled run).
# Prints hit lines or PRECHECK ERROR and exits 0 when action is needed.
# Compatible with /bin/bash 3.2+ and stock macOS /usr/bin/python3.
D=$(cd "$(dirname "$0")" && pwd)
PY=python3
command -v python3 >/dev/null 2>&1 || PY=/usr/bin/python3
err_file=$(mktemp)
trap 'rm -f "$err_file"' EXIT
out=$("$PY" -I "$D/quota_watchdog.py" "$@" 2>"$err_file")
rc=$?
err=$(cat "$err_file")
if [ "$rc" -eq 1 ] && [ "$out" = "HEALTHY" ]; then
  [ -n "$err" ] && printf '%s\n' "$err" >&2
  printf '%s\n' "$out"
  exit 1
fi
if [ "$rc" -ne 0 ]; then
  if [ -n "$out" ] && [ -n "$err" ]; then
    combined="$out"$'\n'"$err"
  else
    combined="${out}${err}"
  fi
  tail_out=$(printf '%s' "$combined" | tail -c 1500)
  printf 'PRECHECK ERROR: quota_watchdog.py exited %s: %s\n' "$rc" "$tail_out"
  exit 0
fi
[ -n "$err" ] && printf '%s\n' "$err" >&2
printf '%s\n' "$out"
exit 0
