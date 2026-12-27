#!/bin/bash
# Self-tests for the live clash check of orca/loop/start.sh against fake orca and gh binaries (no network).
# test-live-clash.sh holds the cases of live_clash.py. Each case here is a real start of start.sh.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
export T PATH="$T/bin:$PATH" MSYS_NO_PATHCONV=1
fail=0

# start.sh integration (POSIX only: requires fcntl for yw_models/start.sh)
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

[ $fail = 0 ] && echo "ALL test-live-clash-start CHECKS PASSED"
exit $fail
