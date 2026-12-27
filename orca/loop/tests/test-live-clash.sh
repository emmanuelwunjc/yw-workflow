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
if [ -f "$T/sleep-$env_name" ]; then exec sleep "$(cat "$T/sleep-$env_name")"; fi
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
cat > "$T/ps-remote-a.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["remote-a"],"omittedHostIds":[]},"worktrees":[
  {"displayName":"fix-42","path":"/remote/42","repo":"alpha","hostId":"remote-a",
   "linkedIssue":{"number":42},"agents":[{"status":"running","address":"term_remote1"}]}
]}}
J
run_lc 10 "live paired-server clash exits 10" --ticket 42 --repo o/alpha --envs local,remote-a

# 3b. --require-env repeats, and each silent one gets an UNSEEN_ENV line (#1108).
reset_ps; touch "$T/fail-remote-a" "$T/fail-remote-b"
run_lc 14 "two silent required hosts exit 14" --ticket 42 --envs local,remote-a,remote-b --allow-unreachable-remote --require-env remote-a --require-env remote-b
[[ "$LAST_OUT" == *"UNSEEN_ENV: remote-a"*"UNSEEN_ENV: remote-b"* ]] || { echo "FAIL missing UNSEEN_ENV lines: $LAST_OUT"; fail=1; }

# 4. omittedHostSelectors deduplication (--envs local,remote-a queries remote-a once)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-remote"],
  "omittedHostSelectors":["orca worktree ps --environment remote-a --limit 100000"]},"worktrees":[]}}
J
run_lc 0 "omittedHostSelectors deduplicated case-insensitively" --ticket 42 --envs local,REMOTE-A
[ "$(grep -ci '^remote-a$' "$T/envs_called")" = "1" ] || { echo "FAIL remote-a queried != 1: $(cat "$T/envs_called")"; fail=1; }

# 5. omittedHostSelectors auto-discovery (--envs local auto-queries remote-a)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-remote"],
  "omittedHostSelectors":["orca worktree ps --environment=remote-a --limit 100000"]},"worktrees":[]}}
J
cat > "$T/ps-remote-a.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["remote-a"],"omittedHostIds":[]},"worktrees":[
  {"name":"remote-42","path":"/remote/42","hostId":"remote-a","linkedItems":[{"provider":"github","type":"issue","number":42}],
   "agents":[{"state":"thinking","address":"term_remote2"}]}
]}}
J
run_lc 10 "omittedHostSelectors auto-discovery catches clash" --ticket 42 --envs local

# 6. Unqueryable omittedHostIds / omittedHostSelectors fail closed (exit 11)
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-remote"]},"worktrees":[]}}
J
run_lc 11 "omittedHostIds without selectors fails closed" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-remote"],
  "omittedHostSelectors":["--host id-remote"]},"worktrees":[]}}
J
run_lc 11 "unparseable omittedHostSelector fails closed" --ticket 42 --envs local

cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["local"],"omittedHostIds":["id-1","id-2"],
  "omittedHostSelectors":["--environment remote-a"]},"worktrees":[]}}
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

# 7b. Object-shaped omittedHostSelectors, quoting, and fail-closed matrix
chk_sel() {
  local want=$1 label=$2 scope=$3
  printf '{"ok":true,"result":{"truncated":false,"hostScope":%s,"worktrees":[]}}\n' "$scope" > "$T/ps-local.json"
  run_lc "$want" "$label" --ticket 42 --envs "${4:-local}"
}
reset_ps
chk_sel 0 "object omittedHostSelectors clean auto-discovery" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[{"hostId":"runtime:host-1","selector":"--environment PairedHost"}]}'
grep -qx 'PairedHost' "$T/envs_called" || { echo "FAIL PairedHost not queried"; fail=1; }
chk_sel 0 "object omittedHostSelectors deduped case-insensitively" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[{"hostId":"runtime:host-1","selector":"--environment PairedHost"}]}' "local,pairedhost"
[ "$(grep -ci '^pairedhost$' "$T/envs_called")" = "1" ] || { echo "FAIL PairedHost queried != 1"; fail=1; }
cat > "$T/ps-PairedHost.json" <<'J'
{"ok":true,"result":{"truncated":false,"hostScope":{"hostIds":["PairedHost"],"omittedHostIds":[]},"worktrees":[
  {"name":"ph-42","path":"/ph/42","hostId":"PairedHost","linkedIssue":42,"agents":[{"state":"working","address":"term_ph"}]}
]}}
J
chk_sel 10 "object omittedHostSelectors catches live clash" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[{"hostId":"runtime:host-1","selector":"--environment PairedHost"}]}'
reset_ps
chk_sel 0 "object omittedHostSelectors quoted spaces" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[{"hostId":"runtime:host-1","selector":"--environment \"Paired Host\""}]}'
grep -qx 'Paired Host' "$T/envs_called" || { echo "FAIL Paired Host not queried"; fail=1; }
chk_sel 0 "full command selector with extra flags" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[{"hostId":"runtime:host-1","selector":"orca worktree ps --environment PairedHost --limit 100000"}]}'
grep -qx 'PairedHost' "$T/envs_called" || { echo "FAIL PairedHost not queried from full cmd"; fail=1; }
chk_sel 0 "empty omittedHostSelectors with empty omittedHostIds passes" \
  '{"hostIds":["local"],"omittedHostIds":[],"omittedHostSelectors":[]}'
chk_sel 11 "empty omittedHostSelectors with omittedHostIds fails closed" \
  '{"hostIds":["local"],"omittedHostIds":["id-1"],"omittedHostSelectors":[]}'
for bad_sel in \
  '{"hostId":"runtime:1"}' \
  '{"hostId":"runtime:1","selector":null}' \
  '{"hostId":"runtime:1","selector":123}' \
  '{"hostId":"runtime:1","selector":["--environment","PairedHost"]}' \
  '{"hostId":"runtime:1","selector":"   "}' \
  '{"hostId":"runtime:1","selector":"orca worktree ps --limit 100"}' \
  '{"hostId":"runtime:1","selector":"--environment --limit"}' \
  '{"hostId":"runtime:1","selector":"--environment=-h"}' \
  '{"hostId":"runtime:1","selector":"--environment=--json"}' \
  '{"hostId":"runtime:1","selector":"--environment PairedHost\u0000bad"}' \
  '{"hostId":"runtime:1","selector":"--environment \"PairedHost\nbad\""}' \
  '{"hostId":"runtime:1","selector":"--environment \"PairedHost\r\""}' \
  '{"hostId":"runtime:1","selector":"--environment \"Paired Host"}' \
  '{"hostId":"runtime:1","selector":"--pairing-code abc"}' \
  '{"hostId":"runtime:1","selector":"--environment HostA --environment HostB"}' \
  '"--environment --limit"' '"--environment=-h"' '"--environment HostA --environment HostB"' \
  '"--environment PairedHost\u0000bad"' 'null' '123' '["--environment","PairedHost"]'
do
  chk_sel 11 "bad selector $bad_sel" "{\"hostIds\":[\"local\"],\"omittedHostIds\":[\"id-1\"],\"omittedHostSelectors\":[$bad_sel]}"
done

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
touch "$T/fail-remote-a"
run_lc 11 "unreachable remote fails closed by default" --ticket 42 --envs local,remote-a
run_lc 0 "unreachable remote allowed when --allow-unreachable-remote and local succeeded" --ticket 42 --envs local,remote-a --allow-unreachable-remote
run_lc 11 "unreachable remote without local fails closed even with --allow-unreachable-remote" --ticket 42 --envs remote-a --allow-unreachable-remote

# 11c. A silent computer that is passed gets one warning line. --require-env makes it exit 14, under 10 and 11
reset_ps
touch "$T/fail-PC2"
run_lc 0 "a passed computer exits 0" --ticket 42 --envs local,PC2 --allow-unreachable-remote
[[ "$LAST_OUT" == *"WARNING: PC2 does not answer. Live workers there are not checked for #42."* ]] \
  || { echo "FAIL no warning line: $LAST_OUT"; fail=1; }
run_lc 14 "a silent --require-env computer exits 14, any letter case" --ticket 42 --envs local,PC2 --allow-unreachable-remote --require-env pc2
run_lc 0 "a silent computer that is not required exits 0" --ticket 42 --envs local,PC2 --allow-unreachable-remote --require-env PC3
echo '{"result":{"truncated":true,"worktrees":[]}}' > "$T/ps-PC3.json"
run_lc 11 "a list that cannot be trusted wins over 14" --ticket 42 --envs local,PC2,PC3 --allow-unreachable-remote --require-env PC2
echo '{"result":{"truncated":false,"worktrees":[{"name":"w","path":"/w","linkedIssue":42,"agents":[{"state":"working"}]}]}}' > "$T/ps-PC3.json"
run_lc 10 "a clash wins over 14" --ticket 42 --envs local,PC2,PC3 --allow-unreachable-remote --require-env PC2
rm -f "$T/fail-PC2" "$T/ps-PC3.json"
echo '[]' > "$T/ps-PC2.json"
run_lc 11 "JSON that is not an object fails closed" --ticket 42 --envs local,PC2 --allow-unreachable-remote

# 11b. A clash that was found wins over a later host that fails or has a wrong host list
reset_ps
cat > "$T/ps-local.json" <<'J'
{"ok":true,"result":{"truncated":false,"worktrees":[
  {"name":"loop-42-1","path":"/w/42","linkedIssue":42,"agents":[{"state":"working","address":"term_first"}]}
]}}
J
touch "$T/fail-remote-a"
run_lc 10 "a clash before a failed host exits 10" --ticket 42 --envs local,remote-a
[[ "$LAST_OUT" == *"LIVE_CLASH:"*"term_first"*"VERIFICATION_FAILED:"*"unreachable remote-a"* ]] \
  || { echo "FAIL clash and failure not both printed: $LAST_OUT"; fail=1; }
rm -f "$T/fail-remote-a"
echo '{"ok":true,"result":{"truncated":false,"hostScope":{"omittedHostIds":["id-1"]},"worktrees":[]}}' > "$T/ps-remote-a.json"
run_lc 10 "a clash before a wrong host list exits 10" --ticket 42 --envs local,remote-a
[[ "$LAST_OUT" == *"LIVE_CLASH:"*"term_first"*"VERIFICATION_FAILED:"* ]] \
  || { echo "FAIL clash and host list failure not both printed: $LAST_OUT"; fail=1; }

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

# 13. start.sh integration (POSIX only: requires fcntl for yw_models/start.sh)
if python3 -c "import fcntl" 2>/dev/null; then
  cat > "$T/bin/gh" <<'GH'
#!/bin/bash
case " $* " in
  *" api repos/"*"/issues/"*) case "$*" in *comments*) echo '[[{"id":1,"created_at":"2026-01-01T00:00:00Z","user":{"login":"yiming-reviewer[bot]"},"body":"PASS"}]]' ;; *) echo '{"labels":[],"state":"open"}' ;; esac ;;
  *" pr list "* | *"/git/matching-refs/"*) echo '[]' ;;
  *" --json labels,title "*) echo '{"labels":[{"name":"type:feature"}],"title":"Live clash check"}' ;;
  *" --json body "*) echo '{"body":""}' ;;
  *"/pulls/"*"/reviews "*) echo '[]' ;;
esac
GH
  cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps")
    env=local; prev=
    for a in "$@"; do [ "$prev" = --environment ] && { env=$a; break; }; prev=$a; done
    [ -f "$T/ps-$env.json" ] && cat "$T/ps-$env.json" || echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["\u276f"]}}}' ;;
  "bot item") ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
  chmod +x "$T/bin/gh" "$T/bin/orca"
  echo "fix #652" > "$T/spec"; mkdir -p "$T/home" "$T/u"
  echo '{"projects":{"alpha":{"repo":"o/alpha","orca_repo_id":"rid-a","orca_repo_ids":{"remote-a":"rid-remote"}}}}' > "$T/on.json"
  srun() {
    rm -rf "$T/locks" "$T/start-args"; local rc=0
    HOME="$T/u" USERPROFILE="$T/u" BOT_HOME="$T/home" PROJECTS_JSON="$T/on.json" START_LOCKS="$T/locks" SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=1 \
      bash "$HERE/start.sh" "$@" > "$T/sout" 2>&1 || rc=$?
    echo "$rc"
  }
  chk_s() { [ "$2" = "$3" ] && echo "ok   $1" || { echo "FAIL $1: want $3, got $2"; fail=1; }; }
  reset_ps
  echo '{"result":{"truncated":false,"worktrees":[{"name":"loop-652-old","path":"/w/652","repo":"o/alpha","linkedIssue":{"number":652},"agents":[{"state":"working","address":"term_652"}]}]}}' > "$T/ps-local.json"
  chk_s "start.sh local ticket clash exits 10 and drops lock" "$(srun 7 "$T/spec" 652 652):$([ -d "$T/locks/652" ] && echo kept || echo dropped):$([ -f "$T/start-args" ] && echo s || echo n)" "10:dropped:n"
  rm -f "$T/ps-local.json"
  echo '{"result":{"truncated":false,"worktrees":[{"name":"remote-652","path":"/remote/652","repo":"o/alpha","linkedIssue":{"number":652},"agents":[{"state":"running","address":"term_remote652"}]}]}}' > "$T/ps-remote-a.json"
  chk_s "start.sh --on remote-a ticket clash exits 10 and drops lock" "$(srun --on remote-a 7 "$T/spec" 652 652):$([ -d "$T/locks/652" ] && echo kept || echo dropped):$([ -f "$T/start-args" ] && echo s || echo n)" "10:dropped:n"
  rm -f "$T/ps-remote-a.json"
  echo '{"result":{"truncated":false,"worktrees":[{"name":"fix-44","path":"/w/44","repo":"o/alpha","linkedPR":{"number":44},"agents":[{"state":"working","address":"term_pr44"}]}]}}' > "$T/ps-local.json"
  chk_s "start.sh --pr fix clash exits 10" "$(srun --pr 44 - "$T/spec"):$([ -f "$T/start-args" ] && echo s || echo n)" "10:n"
  echo '{"result":{"truncated":false,"worktrees":[{"name":"ops-sync","path":"/w/ops","agents":[{"state":"working","address":"term_ops","prompt":"Run [lock:sync-job]"}]}]}}' > "$T/ps-local.json"
  chk_s "start.sh --lock-key clash exits 10" "$(srun --lock-key sync-job - "$T/spec"):$([ -f "$T/start-args" ] && echo s || echo n)" "10:n"
  rm -f "$T/ps-local.json"
  chk_s "start.sh clean --lock-key starts and tags spec" "$(srun --lock-key sync-job - "$T/spec"):$(grep -c '\[lock:sync-job\]' "$T/start-args")" "0:1"
  echo '{"result":{"truncated":true,"worktrees":[]}}' > "$T/ps-local.json"
  chk_s "start.sh truncated ps exits 11 and drops lock" "$(srun 7 "$T/spec" 652 652):$([ -d "$T/locks/652" ] && echo kept || echo dropped)" "11:dropped"
  # A crash or an unknown exit code of live_clash.py is no silent computer: start.sh still exits 11.
  rm -f "$T/ps-local.json"
  printf '#!/bin/bash\ncase "$*" in *live_clash.py*) exit "$LC_RC" ;; esac\nexec "%s" "$@"\n' "$(command -v python3)" > "$T/bin/python3"
  chmod +x "$T/bin/python3"
  for code in 1 7; do
    chk_s "start.sh --on: live_clash exit $code gives 11" "$(LC_RC=$code srun --on remote-a 7 "$T/spec" 652 652):$([ -d "$T/locks/652" ] && echo kept || echo dropped)" "11:dropped"
  done
  rm -f "$T/bin/python3"
fi

[ $fail = 0 ] && echo "ALL test-live-clash CHECKS PASSED"
exit $fail
