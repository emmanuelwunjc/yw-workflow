#!/bin/bash
# Loop 1 gate of start.sh: a builder start on a ticket needs a PASS plan verdict from the Reviewer app.
# Reviewer (pr-<n>) and PR-fix (--pr <n>) starts are exempt, SKIP_LOOP1_GATE=1 overrides.
# A fake gh and orca, no network. Usage: bash test-start-loop1.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
cat > "$T/bin/gh" <<'GH'
#!/bin/bash
echo "$*" >> "$T/gh.log"
case " $* " in
  *" api repos/"*"/issues/"*"/comments"*) cat "$T/verdicts" ;;
  *" api repos/"*"/issues/"*) cat "$T/meta" ;;
  *" pr list "* | *"/git/matching-refs/"*) echo '[]' ;;
  *" --json labels,title "*) echo '{"labels":[{"name":"type:bug"}],"title":"Missing data line"}' ;;
  *" --json body "*) echo '{"body":""}' ;;
  *"/pulls/"*"/reviews "*) echo '[[]]' ;;
esac
exit 0
GH
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["❯"]}}}' ;;
  "orchestration worker-start") echo x >> "$T/starts"; echo "dispatchId=d$$ workspace=id::/w/$$" ;;
esac
ORCA
chmod +x "$T/bin/"*
echo "fix #652" > "$T/spec"
export T PATH="$T/bin:$PATH" HOME="$T/user-home" USERPROFILE="$T/user-home" SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=1
mkdir -p "$HOME/.gemini/config/plugins/yw-harness"
# A fake installed agy plugin that passes the self-check: the reviewer start below picks antigravity.
jq -n --arg c 'if [ -f hook.py ]; then echo "{\"decision\": \"deny\", \"reason\": \"the agy guard adapter gave no answer: run agy/probe.py\"}"; else echo "{\"decision\": \"deny\", \"reason\": \"yw-probe\"}"; fi' \
  '{"yw-guards": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": $c}]}]}}' \
  > "$HOME/.gemini/config/plugins/yw-harness/hooks.json"
export BOT_HOME=$T/home; mkdir -p "$BOT_HOME"
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha"}}}' > "$T/projects.json"
export PROJECTS_JSON=$T/projects.json
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
verdict() { # $1 = login, $2 = first line of the comment
  printf '[[{"id":1,"created_at":"2026-01-01T00:00:00Z","user":{"login":"%s"},"body":"%s"}]]' "$1" "$2" > "$T/verdicts"
}
run() { # args of start.sh. Sets RC and OUT, and S (started or none).
  rm -rf "$T/starts" "$T/locks" "$T/gh.log"
  OUT=$(START_LOCKS="$T/locks" bash "$HERE/start.sh" "$@" 2>&1); RC=$?
  S=$([ -f "$T/starts" ] && echo started || echo none)
}
echo '{"labels":[],"state":"open"}' > "$T/meta"; echo '[[]]' > "$T/verdicts"

run 7 "$T/spec" 652 652
check "no verdict: refused" "$RC:$S" "1:none"
check "no verdict: refused before the lock" "$([ -e "$T/locks/652" ] && echo kept || echo none)" none
check "no verdict: refused before gh issue view" "$(grep -c '^issue view' "$T/gh.log")" 0
check "the gate asks the GitHub repo, not the Orca repo id" "$(grep -c '^api repos/o/alpha/issues/652' "$T/gh.log")" 2
verdict "yiming-reviewer[bot]" BLOCK; run 7 "$T/spec" 652 652
check "BLOCK from the Reviewer app: refused" "$RC:$S" "1:none"
verdict "someone-else" PASS; run 7 "$T/spec" 652 652
check "PASS from another login: refused" "$RC:$S" "1:none"
verdict "yiming-reviewer[bot]" PASS; echo '{"labels":[{"name":"needs-plan-review"}],"state":"open"}' > "$T/meta"; run 7 "$T/spec" 652 652
check "needs-plan-review label: refused" "$RC:$S" "1:none"
echo '{"labels":[],"state":"open"}' > "$T/meta"; run 7 "$T/spec" 652 652
check "PASS from the Reviewer app: started" "$RC:$S" "0:started"
verdict "yiming-reviewer[bot]" PASS; run 7 "$T/spec" '#652' 652
check "a #-prefixed ticket is checked too" "$RC:$S" "0:started"

echo '[[]]' > "$T/verdicts"
SKIP_LOOP1_GATE=1 run 7 "$T/spec" 652 652
check "SKIP_LOOP1_GATE=1: started" "$RC:$S" "0:started"
check "SKIP_LOOP1_GATE=1: stderr notice" "$(grep -c 'SKIP_LOOP1_GATE=1' <<<"$OUT")" 1
check "SKIP_LOOP1_GATE=1: no verdict call" "$(cat "$T/gh.log" 2>/dev/null | grep -c '^api repos/o/alpha/issues/652')" 0

run --pr 44 - "$T/spec"
check "--pr fix start is exempt" "$RC:$S" "0:started"
check "--pr fix start makes no verdict call" "$(cat "$T/gh.log" 2>/dev/null | grep -c '^api repos/o/alpha/issues')" 0
cp "$T/spec" "$T/adversarial.txt"
run - "$T/adversarial.txt" pr-701
check "pr-<n> reviewer start is exempt" "$RC:$S" "0:started"
check "pr-<n> reviewer start makes no verdict call" "$(cat "$T/gh.log" 2>/dev/null | grep -c '^api repos/o/alpha/issues')" 0
exit $fail
