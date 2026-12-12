#!/bin/bash
# Self-tests for orca/loop/live_clash.py against a fake orca binary (no network).
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
LC="$HERE/live_clash.py"
if command -v cygpath >/dev/null 2>&1; then LC=$(cygpath -m "$LC"); fi
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
env_name="local"
prev=""
for a in "$@"; do
  if [ "$prev" = "--environment" ]; then env_name="$a"; break; fi
  case "$a" in --environment=*) env_name="${a#*=}"; break ;; esac
  prev="$a"
done
echo "$env_name" >> "$T/envs_called"
printf '%s\n' "$*" >> "$T/orca_calls"
if [ -f "$T/sleep-$env_name" ]; then sleep "$(cat "$T/sleep-$env_name")"; fi
if [ -f "$T/fail-$env_name" ]; then echo "unreachable $env_name" >&2; exit 1; fi
if [ -f "$T/ps-$env_name.json" ]; then cat "$T/ps-$env_name.json"
else echo '{"ok":true,"result":{"worktrees":[],"hostScope":{"hostIds":["'"$env_name"'"],"omittedHostIds":[]},"truncated":false}}'; fi
ORCA
chmod +x "$T/bin/orca"
if command -v cygpath >/dev/null 2>&1; then
  printf '@echo off\r\n"%s" "%s/bin/orca" %%*\r\n' "$(cygpath -w "$(command -v bash)")" "$T" > "$T/bin/orca.cmd"
fi
export T PATH="$T/bin:$PATH" MSYS_NO_PATHCONV=1
fail=0

run_lc() {
  local want=$1 name=$2; shift 2
  rm -f "$T/envs_called" "$T/orca_calls"
  local out rc=0
  out=$(python3 "$LC" "$@" 2>&1) || rc=$?
  if [ "$rc" = "$want" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name: want exit $want, got $rc (out: $out)"
    fail=1
  fi
  LAST_OUT=$out
}

reset_ps() { rm -f "$T"/ps-*.json "$T"/fail-* "$T"/sleep-*; }

# 1. Clean start
reset_ps
run_lc 0 "clean start exits 0" --ticket 42 --repo o/alpha --envs local
grep -q -- '--limit 100000' "$T/orca_calls" || { echo "FAIL missing --limit 100000"; fail=1; }

# 2. Live local clash (exit 10) with diagnostic fields
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":[]},"worktrees":[
  {"name":"loop-42-1","path":"/w/42","repo":"o/alpha","hostId":"local","branch":"refs/heads/feat/42-fix-it",
   "agents":[{"state":"working","address":"term_abc","prompt":"Work on #42"}]}
]}}
J
run_lc 10 "live local clash exits 10" --ticket 42 --repo o/alpha --envs local
for tok in "host=local" "workspace=loop-42-1" "terminal=term_abc" "status=working"; do
  [[ "$LAST_OUT" == *"$tok"* ]] || { echo "FAIL diagnostic missing $tok: $LAST_OUT"; fail=1; }
done

# 3. Live paired-server clash (exit 10)
reset_ps
cat > "$T/ps-EG377.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["EG377"],"omittedHostIds":[]},"worktrees":[
  {"displayName":"fix-42","path":"/eg/42","repo":"alpha","hostId":"EG377",
   "linkedIssue":{"number":42},"agents":[{"status":"running","address":"term_eg1"}]}
]}}
J
run_lc 10 "live paired-server clash exits 10" --ticket 42 --repo o/alpha --envs local,EG377

# 4. omittedHostSelectors deduplication (--envs local,EG377 queries eg377 once)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-eg"],
  "omittedHostSelectors":["orca worktree ps --environment eg377 --limit 100000"]},"worktrees":[]}}
J
run_lc 0 "omittedHostSelectors deduplicated case-insensitively" --ticket 42 --envs local,EG377
[ "$(grep -ci '^eg377$' "$T/envs_called")" = "1" ] || { echo "FAIL eg377 queried != 1: $(cat "$T/envs_called")"; fail=1; }

# 5. omittedHostSelectors auto-discovery (--envs local auto-queries EG377)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-eg"],
  "omittedHostSelectors":["orca worktree ps --environment=EG377 --limit 100000"]},"worktrees":[]}}
J
cat > "$T/ps-EG377.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["EG377"],"omittedHostIds":[]},"worktrees":[
  {"name":"eg-42","path":"/eg/42","hostId":"EG377","linkedItems":[{"provider":"github","type":"issue","number":42}],
   "agents":[{"state":"thinking","address":"term_eg2"}]}
]}}
J
run_lc 10 "omittedHostSelectors auto-discovery catches clash" --ticket 42 --envs local

# 6. Unqueryable omittedHostIds / omittedHostSelectors fail closed (exit 11)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-eg"]},"worktrees":[]}}
J
run_lc 11 "omittedHostIds without selectors fails closed" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-eg"],
  "omittedHostSelectors":["--host id-eg"]},"worktrees":[]}}
J
run_lc 11 "unparseable omittedHostSelector fails closed" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-1","id-2"],
  "omittedHostSelectors":["--environment EG377"]},"worktrees":[]}}
J
run_lc 11 "fewer selectors than omittedHostIds fails closed" --ticket 42 --envs local

# 7. None / non-list omittedHostSelectors guards
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":[],"omittedHostSelectors":null},"worktrees":[]}}
J
run_lc 0 "omittedHostSelectors null guard passes" --ticket 42 --envs local
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":[],"omittedHostSelectors":"bad"},"worktrees":[]}}
J
run_lc 0 "omittedHostSelectors non-list with empty omittedHostIds passes" --ticket 42 --envs local
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":"bad"},"worktrees":[]}}
J
run_lc 11 "omittedHostSelectors non-list with omittedHostIds fails closed" --ticket 42 --envs local

# 8. Finished PTY allowed vs untracked live PTY blocked
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"done-42","path":"/w/d42","hasLivePty":true,"liveTerminalCount":1,"terminalVerdict":"live",
   "linkedIssue":{"number":42},"agents":[{"state":"done","address":"term_done"}]},
  {"name":"idle-42","path":"/w/i42","hasLivePty":true,
   "linkedIssue":{"number":42},"agents":[{"status":"completed","address":"term_comp"}]}
]}}
J
run_lc 0 "finished agents allowed even with hasLivePty=true" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"pty-42","path":"/w/p42","liveTerminalCount":1,"terminalHandle":"term_raw",
   "linkedIssue":{"number":42},"agents":[]}
]}}
J
run_lc 10 "untracked liveTerminalCount>0 with no finished agent blocked" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"verdict-42","path":"/w/v42","terminalVerdict":"live",
   "linkedIssue":{"number":42},"agents":[{"state":"","address":"term_empty"}]}
]}}
J
run_lc 10 "empty agent state with terminalVerdict=live blocked" --ticket 42 --envs local

# 9. Unknown/future active agent state + child agent treated as LIVE
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"future-42","path":"/w/f42","linkedIssue":42,"agents":[{"state":"streaming_tools","address":"term_fut"}]}
]}}
J
run_lc 10 "unknown non-finished agent state treated as LIVE" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"parent-42","path":"/w/c42","linkedIssue":42,"agents":[{"state":"done","children":[{"state":"waiting","address":"term_ch"}]}]}
]}}
J
run_lc 10 "live child agent treated as LIVE" --ticket 42 --envs local

# 10. Operational --lock-key without a code ticket, and --pr matching
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"ops-job","path":"/w/ops","agents":[{"state":"working","address":"term_ops","prompt":"Run nightly [lock:sync-job]"}]}
]}}
J
run_lc 10 "explicit --lock-key clashes on live job" --lock-key sync-job --envs local
run_lc 0 "different --lock-key is clean" --lock-key sync-job-2 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"review-99","path":"/w/r99","linkedPR":{"number":99},"agents":[{"state":"working","address":"term_pr"}]}
]}}
J
run_lc 10 "--pr matches dict-shaped linkedPR" --pr 99 --envs local
run_lc 0 "--ticket 99 ignores linkedPR-only workspace" --ticket 99 --envs local

# 11. Unreachable / truncated / timeout fail closed vs --allow-unreachable-remote
reset_ps
echo 'not-json' > "$T/ps-local.json"
run_lc 11 "malformed JSON fails closed" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":true,"worktrees":[]}}
J
run_lc 11 "truncated=true fails closed even with --allow-unreachable-remote" --ticket 42 --envs local --allow-unreachable-remote

reset_ps
echo 2 > "$T/sleep-local"
run_lc 11 "timeout fails closed" --ticket 42 --envs local --timeout 0.2

reset_ps
touch "$T/fail-EG377"
run_lc 11 "unreachable remote fails closed by default" --ticket 42 --envs local,EG377
run_lc 0 "unreachable remote allowed when --allow-unreachable-remote and local succeeded" --ticket 42 --envs local,EG377 --allow-unreachable-remote
run_lc 11 "unreachable remote without local fails closed even with --allow-unreachable-remote" --ticket 42 --envs EG377 --allow-unreachable-remote

# 12. Repo isolation, skip botHome/isArchived/exclude-path, bounded tokens & branch regex
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"loop-42-1","path":"/w/beta","repo":"o/beta","linkedIssue":42,"agents":[{"state":"working","address":"term_b"}]},
  {"name":"loop-42-2","path":"/w/arch","repo":"o/alpha","isArchived":true,"linkedIssue":42,"agents":[{"state":"working","address":"term_a"}]},
  {"name":"bot-home","path":"/w/bot","botHome":true,"linkedIssue":42,"agents":[{"state":"working","address":"term_h"}]},
  {"name":"loop-42-3","path":"/w/excl","repo":"o/alpha","linkedIssue":42,"agents":[{"state":"working","address":"term_e"}]},
  {"name":"loop-420-1","path":"/w/420","repo":"o/alpha","branch":"refs/heads/feat/420-other","agents":[{"state":"working","address":"term_420"}]},
  {"name":"pr-42","path":"/w/pr42","repo":"o/alpha","agents":[{"state":"working","address":"term_p42","prompt":"Review PR #42"}]}
]}}
J
run_lc 0 "repo isolation, skip flags, exclude-path, and bounded tokens stay clean" --ticket 42 --repo o/alpha --exclude-path /w/excl --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"worker-a","path":"/w/a","repo":"o/alpha","branch":"refs/heads/fix/42-edge-case","agents":[{"state":"working","address":"term_br"}]}
]}}
J
run_lc 10 "(?:^|/) branch regex matches fix/42-edge-case" --ticket 42 --repo o/alpha --envs local

[ $fail = 0 ] && echo "ALL test-live-clash CHECKS PASSED"
exit $fail
