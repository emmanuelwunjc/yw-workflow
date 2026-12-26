#!/bin/bash
# A brief can sit unsent in the worker's input box (3 times on 2026-11-23).
# Read the rendered screen: the last "❯" (Claude) or ">" (Antigravity) line is the input box.
# Text after it = unsent. A read with no rendered screen is "unknown": wait, send nothing.
# Usage: brief_check.sh <terminal-handle>
term=${1:?usage: brief_check.sh <terminal-handle>}
brief() { orca terminal read --terminal "$1" --screen --json 2>/dev/null | python3 -c '
import sys, json, re
try: t = json.load(sys.stdin.buffer)["result"]["terminal"]
except Exception: print("unknown"); sys.exit()
p = [l for l in t.get("tail") or [] if l.startswith("\u276f") or l == ">" or l.startswith("> ")]
# A menu line ("❯ 1. Yes" or "> 1. Yes") is no input box: Enter would pick that option.
print("unknown" if t.get("source") != "screen" or not p or re.match(r"\s*\d+\.", p[-1][1:]) else "unsent" if p[-1][1:].strip() else "sent")'; }
TRIES=${SUBMIT_TRIES:-3}
for i in $(seq 0 "$TRIES"); do
  sleep "${SUBMIT_WAIT_SECS:-5}"
  st=$(brief "$term")
  [ "$st" = sent ] && { echo "brief: sent"; exit 0; }
  [ "$i" = "$TRIES" ] && break
  [ "$st" = unsent ] && orca terminal send --terminal "$term" --text $'\r' >/dev/null 2>&1 && echo "brief: unsent in $term, sent Enter again ($((i + 1)))"
done
echo "brief: still $st in $term after $TRIES retries. Check the terminal."; exit 3
