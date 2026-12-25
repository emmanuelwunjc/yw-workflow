#!/bin/bash
# Offline hermetic test for orca/loop/projects.py (show/set), orca/loop/caps.py, and tools/yw_caps.py.
# Compatible with /bin/bash 3.2+ and Python 3.9+. Usage: bash test-caps.sh
set -u
D=$(cd "$(dirname "$0")/.." && pwd)
ROOT=$(cd "$D/../.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0

check() {
  if [ "$2" = "$3" ]; then
    echo "ok   $1"
  else
    echo "FAIL $1: want [$3], got [$2]"
    fail=1
  fi
}

has() {
  if grep -qF -- "$2" <<<"$1"; then
    echo "ok   $1_has" >/dev/null
    return 0
  fi
  echo "FAIL $3: missing [$2] in [$1]"
  fail=1
  return 1
}

# Build isolated bots directory and sample files (never touch real ~/.orca/bots)
mkdir -p "$T/bots/bot1/skills/loop" "$T/bots/bot2" "$T/scan/sub" "$T/bin"
cat > "$T/bots/bot1/projects.json" <<'J'
{
  "live_agent_cap": 10,
  "live_terminal_max": 30,
  "projects": {
    "alpha": {
      "repo": "o/alpha",
      "ws_root": "~/ws/alpha",
      "setup_links": ["~/code/alpha/"],
      "worker_rules": "~/.orca/bots/bot1/worker-rules.txt",
      "worker_cap": 8,
      "pr_cap": 6,
      "custom_meta": {"keep": true},
      "labels": {"work": "slice:"}
    }
  }
}
J
chmod 640 "$T/bots/bot1/projects.json"

cat > "$T/bots/bot2/projects.json" <<'J'
{
  "live_agent_cap": 12,
  "live_terminal_max": 40,
  "projects": {
    "alpha": {
      "repo": "o/alpha-copy",
      "ws_root": "~/ws/alpha2",
      "worker_cap": 4,
      "pr_cap": 4
    },
    "beta": {
      "repo": "o/beta",
      "ws_root": "~/ws/beta",
      "worker_cap": 5,
      "pr_cap": 3
    }
  }
}
J

# Symlinked bot pointing to bot1 (tests realpath deduplication)
ln -s "$T/bots/bot1" "$T/bots/bot1-alias"

cat > "$T/bots/bot1/SOUL.md" <<'M'
Always run with worker_cap: 8 and max 6 open PRs.
M
cat > "$T/bots/bot1/MEMORY.md" <<'M'
- Keep 200 lines limit in mind (unrelated).
- Cap workers at 8 for now.
M
cat > "$T/bots/bot1/skills/loop/SKILL.md" <<'M'
Default pr_cap = 6 in this skill.
M
cat > "$T/scan/sub/note.txt" <<'M'
Limit of 40 terminals in old note.
M

# Fake orca binary for automation prompt scanning
cat > "$T/bin/orca" <<'SH'
#!/bin/bash
echo "$*" >> "${ORCA_LOG:?}"
if [ "$1 $2 $3" = "automations list --json" ]; then
  if [ -n "${ORCA_FAIL:-}" ]; then
    echo "orca offline" >&2
    exit 1
  fi
  printf '%s\n' '{"ok":true,"result":{"automations":[{"id":"a1","name":"Hourly patrol","prompt":"Keep up to 8 workers and 6 open PRs."}]}}'
  exit 0
fi
exit 1
SH
chmod +x "$T/bin/orca"

unset PROJECTS_JSON BOT_HOME
export ORCA_BOTS_DIR="$T/bots"
export ORCA_LOG="$T/orca.log"

# 1. show tests via projects.py and yw_caps.py / yw-caps
out_show=$(python3 -I "$D/projects.py" show --all --bots-dir "$T/bots" 2>&1)
rc=$?
check "show --all exits 0" "$rc" "0"
has "$out_show" "alpha: worker_cap=8 pr_cap=6" "show alpha"
has "$out_show" "beta: worker_cap=5 pr_cap=3" "show beta"
# bot1-alias symlink must be deduplicated
alias_hits=$(grep -c "bot1-alias/projects.json" <<<"$out_show" || true)
check "show deduplicates symlinked bots-dir via realpath" "$alias_hits" "0"

out_json=$(python3 -I "$ROOT/tools/yw_caps.py" show --project beta --json 2>&1)
rc=$?
check "yw_caps.py show --project beta --json exits 0" "$rc" "0"
py_check=$(python3 -c 'import json, sys; d=json.loads(sys.stdin.read()); assert len(d["files"])==1 and d["files"][0]["projects"]["beta"]=={"worker_cap":5,"pr_cap":3}; print("ok")' <<<"$out_json")
check "show --json filters to beta" "$py_check" "ok"

out_file=$(ORCA_BOTS_DIR="$T/empty" python3 -I "$D/projects.py" show --file "$T/bots/bot1/projects.json" --json 2>&1)
py_file=$(python3 -c 'import json, sys; d=json.loads(sys.stdin.read()); assert len(d["files"])==1 and list(d["files"][0]["projects"])==["alpha"]; print("ok")' <<<"$out_file")
check "show --file inspects only that file" "$py_file" "ok"

python3 -I "$D/projects.py" show --project missing-proj --file "$T/bots/bot1/projects.json" >/dev/null 2>&1
check "show missing --project exits 2" "$?" "2"

python3 -I "$D/projects.py" show --project alpha --all >/dev/null 2>&1
check "show --project and --all together exits 2" "$?" "2"

# 2. Ambiguity and missing project in set (zero disk writes)
cp "$T/bots/bot1/projects.json" "$T/bot1.orig"
out_amb=$(python3 -I "$D/projects.py" set --project alpha --preset quiet --no-automations 2>&1)
rc=$?
check "set ambiguous --project exits 2" "$rc" "2"
has "$out_amb" "--file" "ambiguous error instructs --file"
cmp -s "$T/bots/bot1/projects.json" "$T/bot1.orig"
check "ambiguous set writes nothing" "$?" "0"

python3 -I "$D/projects.py" set --project nope --workers 4 --no-automations >/dev/null 2>&1
check "set missing --project exits 2" "$?" "2"

# 3. Validation failures -> exit 2 and zero disk writes
bad_cases=(
  "--project alpha --workers 0"
  "--project alpha --workers -1"
  "--project alpha --workers 1.5"
  "--project alpha --workers true"
  "--project alpha --workers false"
  "--project alpha --workers abc"
  "--project alpha --workers 25"
  "--project alpha --prs 0"
  "--project alpha --prs 21"
  "--live-agent-cap 0"
  "--live-agent-cap 33"
  "--live-terminal-max 0"
  "--live-terminal-max 101"
  "--project alpha --preset turbo"
  "--project alpha"
  "--preset quiet"
  "--workers 4"
)
for c in "${bad_cases[@]}"; do
  # shellcheck disable=SC2086
  python3 -I "$D/projects.py" set $c --file "$T/bots/bot1/projects.json" --no-automations >/dev/null 2>&1
  check "reject invalid ($c) with exit 2" "$?" "2"
done
cmp -s "$T/bots/bot1/projects.json" "$T/bot1.orig"
check "invalid calls leave target file untouched" "$?" "0"

# 4. --dry-run validates, warns on pr_cap > worker_cap, scans prompts + automations, writes nothing
out_dry=$(PATH="$T/bin:$PATH" python3 -I "$ROOT/tools/yw-caps" set --project alpha --workers 4 --prs 6 --file "$T/bots/bot1/projects.json" --bots-dir "$T/bots" --dry-run 2>&1)
rc=$?
check "--dry-run with pr_cap > worker_cap exits 0" "$rc" "0"
has "$out_dry" "Warning: pr_cap (6) exceeds worker_cap (4)" "dry-run warning"
has "$out_dry" "[dry-run] Would update" "dry-run header"
has "$out_dry" "SOUL.md:1:" "dry-run SOUL.md hit"
has "$out_dry" "MEMORY.md:2:" "dry-run MEMORY.md hit"
has "$out_dry" "SKILL.md:1:" "dry-run skills hit"
has "$out_dry" "automation:Hourly patrol (prompt):" "dry-run automation hit"
cmp -s "$T/bots/bot1/projects.json" "$T/bot1.orig"
check "--dry-run writes nothing to disk" "$?" "0"

# 5. --no-automations skips orca call; --scan-root scopes file scan
: > "$T/orca.log"
out_scan=$(PATH="$T/bin:$PATH" python3 -I "$D/projects.py" set --project alpha --preset sprint --workers 14 --file "$T/bots/bot1/projects.json" --scan-root "$T/scan" --no-automations 2>&1)
rc=$?
check "set with --preset + --workers override + --scan-root exits 0" "$rc" "0"
check "--no-automations does not call orca" "$([ -s "$T/orca.log" ] && echo called || echo skipped)" "skipped"
has "$out_scan" "sub/note.txt:1:" "scan-root hit"
has "$out_scan" "projects.alpha.worker_cap: 8 -> 14" "workers override over preset"
has "$out_scan" "projects.alpha.pr_cap: 6 -> 10" "preset pr_cap applied"

# Verify raw JSON preserves ~/ paths, unrelated keys, file mode 640, and leaves no temp files
mode=$(python3 -c 'import os, stat, sys; print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode)))' "$T/bots/bot1/projects.json")
check "atomic write preserves file mode 0640" "$mode" "0o640"
leftovers=$(find "$T/bots/bot1" -name '.projects.*.tmp' | wc -l | tr -d ' ')
check "no leftover temp files" "$leftovers" "0"
raw_check=$(python3 - "$T/bots/bot1/projects.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
a = d["projects"]["alpha"]
assert a["ws_root"] == "~/ws/alpha", a["ws_root"]
assert a["setup_links"] == ["~/code/alpha/"], a["setup_links"]
assert a["worker_rules"] == "~/.orca/bots/bot1/worker-rules.txt", a["worker_rules"]
assert a["custom_meta"] == {"keep": True}, a["custom_meta"]
assert a["worker_cap"] == 14 and a["pr_cap"] == 10
print("ok")
PY
)
check "raw JSON preserves ~/ paths and unrelated keys" "$raw_check" "ok"

# 6. Partial --prs update triggering pr_cap > worker_cap warning against existing worker_cap
out_warn=$(python3 -I "$D/projects.py" set --project beta --prs 8 --bots-dir "$T/bots" --scan-root "$T/scan" --no-automations 2>&1)
rc=$?
check "unique --project beta resolved via bots-dir exits 0" "$rc" "0"
has "$out_warn" "Warning: pr_cap (8) exceeds worker_cap (5)" "partial update warning"

# 7. Global-only update via PROJECTS_JSON without --project, and orca missing/offline best-effort
cp "$T/bots/bot1/projects.json" "$T/global.json"
out_glob=$(PROJECTS_JSON="$T/global.json" PATH="/usr/bin:/bin" python3 -I "$ROOT/tools/yw_caps.py" set --live-agent-cap 20 --live-terminal-max 60 --scan-root "$T/scan" 2>&1)
rc=$?
check "global-only update with missing orca exits 0" "$rc" "0"
has "$out_glob" "live_agent_cap: 10 -> 20" "global live_agent_cap"
has "$out_glob" "live_terminal_max: 30 -> 60" "global live_terminal_max"

out_offline=$(ORCA_FAIL=1 PATH="$T/bin:$PATH" python3 -I "$D/projects.py" set --file "$T/global.json" --live-agent-cap 18 --scan-root "$T/scan" 2>&1)
check "orca failure during automation scan still exits 0" "$?" "0"

# 8. Standalone projects.py copy compatibility (as in test-free.sh)
mkdir -p "$T/lone"
cp "$D/projects.py" "$T/lone/projects.py"
cat > "$T/lone.json" <<'J'
{"live_terminal_max": 15, "projects": {"solo": {"repo": "o/solo", "worker_cap": 7, "pr_cap": 5}}}
J
lone_get=$(PROJECTS_JSON="$T/lone.json" python3 -I "$T/lone/projects.py" get solo worker_cap)
check "standalone projects.py copy still supports get" "$lone_get" "7"
lone_show=$(PROJECTS_JSON="$T/lone.json" python3 -I "$T/lone/projects.py" show 2>&1)
check "standalone projects.py copy exits 2 cleanly on show without caps.py" "$?" "2"
has "$lone_show" "cannot load caps module" "standalone missing caps message"

# 9. The sample beside the scripts is never read or written. A copy of the loop folder
# keeps the real sample safe from a script that would write it.
mkdir -p "$T/loop" "$T/own/bot1"
cp "$D/projects.py" "$D/caps.py" "$D/cap_presets.json" "$T/loop/"
printf '%s\n' '{"live_agent_cap": 2, "projects": {"alpha": {"worker_cap": 2, "pr_cap": 2}}}' > "$T/loop/projects.json"
cp "$T/loop/projects.json" "$T/own/bot1/projects.json"
cp "$T/loop/projects.json" "$T/sample.orig"
python3 -I "$T/loop/projects.py" set --live-agent-cap 16 --no-automations --scan-root "$T/scan" >/dev/null 2>&1
check "set of a top-level cap with no settings file exits 2" "$?" "2"
cmp -s "$T/loop/projects.json" "$T/sample.orig" && cmp -s "$T/own/bot1/projects.json" "$T/sample.orig"
check "set with no settings file writes no file" "$?" "0"
out_own=$(python3 -I "$T/loop/projects.py" set --project alpha --workers 3 --bots-dir "$T/own" --dry-run --no-automations --scan-root "$T/scan" 2>&1)
has "$out_own" "Would update $T/own/bot1/projects.json" "set --project names the private copy"
out_list=$(python3 -I "$T/loop/projects.py" show --bots-dir "$T/own" 2>&1)
check "show does not list the sample" "$(grep -c "$T/loop/projects.json" <<<"$out_list")" "0"

# 10. Stock macOS /usr/bin/python3 compatibility check (when present)
if [ -x /usr/bin/python3 ]; then
  out_sys=$(/usr/bin/python3 -I "$D/projects.py" show --file "$T/global.json" --json 2>&1)
  check "/usr/bin/python3 projects.py show exits 0" "$?" "0"
  out_sys2=$(/usr/bin/python3 -I "$ROOT/tools/yw_caps.py" set --file "$T/global.json" --live-agent-cap 19 --scan-root "$T/scan" --no-automations --dry-run 2>&1)
  check "/usr/bin/python3 yw_caps.py set --dry-run exits 0" "$?" "0"
fi

[ "$fail" = 0 ] && echo "test-caps ok"
exit "$fail"
