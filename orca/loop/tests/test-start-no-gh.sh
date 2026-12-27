#!/bin/bash
# Tests for no-GitHub-login writing antigravity starts in orca/loop/start.sh:
# ticket, --pr, fork-PR refusal, --over, brief ordering, kind: pr/report, YW_AGY_READ_ONLY=1, ROLE=reviewer, exit 16.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

# Real temp origin + main clone so agy/no_gh_launch.py executes real git fetch & checkout.
ORIGIN="$T/origin.git"; MAIN_WT="$T/main"
git init -q --bare -b main "$ORIGIN"
git clone -q "$ORIGIN" "$MAIN_WT" 2>/dev/null
git -C "$MAIN_WT" -c user.name=T -c user.email=t@example.com commit --allow-empty -qm "base"
git -C "$MAIN_WT" push -q -u origin main
for br in fix/652-missing-data-line fix/44-review-fixes; do
  git -C "$MAIN_WT" checkout -q -b "$br"
  git -C "$MAIN_WT" -c user.name=T -c user.email=t@example.com commit --allow-empty -qm "$br"
  git -C "$MAIN_WT" push -q -u origin "$br"
  git -C "$MAIN_WT" checkout -q main
  git -C "$MAIN_WT" branch -D "$br" >/dev/null
done

# Fake orca creating real git worktrees and recording create/terminal/worker-start args.
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create")
    printf '%s\n' "$@" > "$T/create-args"
    name=; br=; i=1; args=("$@")
    while [ $i -le $# ]; do
      a=${args[$((i-1))]}
      [ "$a" = --name ] && { name=${args[$i]}; i=$((i+2)); continue; }
      [ "$a" = --branch ] && { br=${args[$i]}; i=$((i+2)); continue; }
      i=$((i+1))
    done
    wt="$T/wts/$name"; mkdir -p "$T/wts"
    git -C "$MAIN_WT" worktree add -q -b "$br" "$wt" origin/main
    if printf '%s\n' "$@" | grep -qx -- --agent; then
      printf '{"result":{"worktree":{"path":"%s","branch":"refs/heads/%s"},"launch":{"outcome":{"kind":"terminal","handle":"term_std"}}}}\n' "$wt" "$br"
    else
      printf '{"result":{"worktree":{"path":"%s","branch":"refs/heads/%s"}}}\n' "$wt" "$br"
    fi ;;
  "worktree rm")
    wp=$(printf '%s\n' "$@" | grep '^path:' | sed 's/^path://')
    [ -n "$wp" ] && git -C "$MAIN_WT" worktree remove --force "$wp" >/dev/null 2>&1
    echo '{"ok":true}' ;;
  "worktree ps")
    if [[ " $* " == *" --environment remote-a "* ]] && [ -f "$T/ps-remote-a.json" ]; then cat "$T/ps-remote-a.json"
    else echo '{"result":{"worktrees":[],"truncated":false}}'; fi ;;
  "repo list")
    if [ -f "$T/repos.json" ]; then cat "$T/repos.json"; else exit 1; fi ;;
  "terminal create")
    printf '%s\n' "$@" > "$T/term-create-args"
    echo '{"ok":true,"result":{"terminal":{"handle":"term_no_gh"}}}' ;;
  "terminal wait") echo '{"ok":true}' ;;
  "terminal list") echo '{"ok":true,"result":{"terminals":[{"handle":"term_no_gh"}]}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":[">"]}}}' ;;
  "terminal close") echo '{"ok":true}' ;;
  "orchestration worker-start")
    printf '%s\n' "$@" > "$T/start-args"
    echo "dispatchId=d_nogh workspace=id::/w/nogh" ;;
esac
ORCA
export MAIN_WT

# Fake gh supporting --json title,body and pr view --json headRefName,isCrossRepository.
mv "$T/bin/gh" "$T/bin/gh.base"
wbin gh <<'GH'
#!/bin/bash
case " $* " in
  *" --json title,body "*)
    echo '{"title":"Missing data line","body":"Fix the missing line in parser."}' ;;
  *" pr view "*" --json headRefName,isCrossRepository "*)
    if [ -f "$T/pr-meta" ]; then cat "$T/pr-meta"; else echo '{"headRefName":"fix/44-review-fixes","isCrossRepository":false}'; fi ;;
  *) exec "$T/bin/gh.base" "$@" ;;
esac
GH

echo '{"projects":{"alpha":{"repo":"o/alpha","orca_repo_id":"rid-alpha","orca_repo_ids":{"remote-a":"rid-remote"},"worker_rules":"rules-alpha.txt"}}}' > "$T/alpha-on.json"
export PROJECTS_JSON="$T/alpha-on.json"
python3 "$HERE/../../tools/yw_models.py" failover worker --quota anthropic --no-automations >/dev/null

run_start() {
  rm -rf "$T/locks" "$T/create-args" "$T/term-create-args" "$T/start-args" "$T/out"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha "$@" > "$T/out" 2>&1; RC=$?
}

# 1. Ticket builder: uses no_gh_launch, pastes issue title/body, omits fetch/push, places no-gh rules after project rules, kind: pr.
run_start 7 "$T/spec" 652 652
check "ticket builder exits 0" "$RC" 0
check "ticket builder: worktree create omits --agent" "$(grep -cx -- --agent "$T/create-args")" 0
check "ticket builder: terminal create uses scrubbed env + --keep-open" \
  "$(grep -c -- '--keep-open' "$T/term-create-args"):$(grep -c 'GH_TOKEN=dummy-no-github-login' "$T/term-create-args"):$(grep -c -- '-u GITHUB_TOKEN' "$T/term-create-args"):$(grep -c -- '-u SSH_AUTH_SOCK' "$T/term-create-args"):$(grep -c 'GH_CONFIG_DIR=' "$T/term-create-args"):$(grep -c 'GIT_SSH_COMMAND=' "$T/term-create-args")" "1:1:1:1:1:1"
check "ticket builder: brief includes issue title and body" \
  "$(grep -c 'Missing data line' "$T/start-args"):$(grep -c 'Fix the missing line in parser.' "$T/start-args")" "1:1"
check "ticket builder: brief omits git fetch, git push, gh pr update-branch" \
  "$(grep -c 'git fetch origin' "$T/start-args"):$(grep -c 'git push' "$T/start-args"):$(grep -c 'gh pr update-branch' "$T/start-args")" "0:0:0"
alpha_ln=$(grep -n 'Alpha rule: read ALPHA.md first.' "$T/start-args" | head -1 | cut -d: -f1)
nogh_ln=$(grep -n 'Standing rules for no-GitHub-login' "$T/start-args" | head -1 | cut -d: -f1)
check "ticket builder: no-gh rules appear after project worker_rules" "$(( ${nogh_ln:-0} > ${alpha_ln:-999999} ))" 1
check "ticket builder: brief requires kind: pr and local-commit handoff fields" \
  "$([ "$(grep -c 'kind: pr' "$T/start-args")" -ge 2 ] && echo 1 || echo 0):$([ "$(grep -c 'HEAD commit SHA' "$T/start-args")" -ge 2 ] && echo 1 || echo 0)" "1:1"
wt_ticket=$(ls -d "$T/wts"/loop-652-* | tail -1)
check "ticket builder: worktree checked out on held branch" "$(git -C "$wt_ticket" rev-parse --abbrev-ref HEAD)" "fix/652-missing-data-line"
git -C "$MAIN_WT" worktree remove --force "$wt_ticket" >/dev/null 2>&1

# 2. --pr <n> fixer: checks out headRefName, keeps findings, omits push/fetch, places no-gh rules last.
printf 'Review finding B1: handle empty input.\n' > "$T/pr-spec"
run_start --pr 44 7 "$T/pr-spec"
check "--pr fixer exits 0" "$RC" 0
check "--pr fixer: brief keeps review findings and omits fetch/push" \
  "$([ "$(grep -c 'Review finding B1' "$T/start-args")" -ge 1 ] && echo 1 || echo 0):$(grep -c 'git fetch origin' "$T/start-args"):$(grep -c 'gh pr update-branch' "$T/start-args")" "1:0:0"
wt_pr=$(ls -d "$T/wts"/loop-pr44-* | tail -1)
check "--pr fixer: worktree checked out on PR headRefName" "$(git -C "$wt_pr" rev-parse --abbrev-ref HEAD)" "fix/44-review-fixes"

# 3. Fork PR refused with exit 1 before worktree creation.
echo '{"headRefName":"fix/44-review-fixes","isCrossRepository":true}' > "$T/pr-meta"
run_start --pr 44 7 "$T/pr-spec"
check "fork PR exits 1 with no worktree created" "$RC:$([ -f "$T/create-args" ] && echo 1 || echo 0)" "1:0"
rm -f "$T/pr-meta"

# 4. --over <pr>: coordinator rebases during publish after PR merges.
echo '[{"id":1,"user":{"login":"yiming-reviewer[bot]"},"state":"COMMENTED","body":"PASS","submitted_at":"2026-12-07T01:00:00Z"}]' > "$T/reviews-60.json"
run_start --over 60 7 "$T/spec" 652 652
check "--over exits 0" "$RC" 0
check "--over: coordinator rebases during publish, worker told not to rebase" \
  "$(grep -c 'coordinator will rebase onto main during publish after PR #60 merges' "$T/start-args"):$(grep -c 'before you open your own PR' "$T/start-args")" "1:0"

# 5. Ad-hoc writer: uses no_gh_launch and includes kind: report guidance.
run_start 7 "$T/spec"
check "ad-hoc writer exits 0 and uses no_gh_launch" "$RC:$([ -f "$T/term-create-args" ] && echo 1 || echo 0)" "0:1"
check "ad-hoc writer: brief mentions kind: report" "$(grep -c 'kind: report' "$T/start-args")" 1

# 6. YW_AGY_READ_ONLY=1 keeps normal GitHub-login launch and worker-rules.txt.
YW_AGY_READ_ONLY=1 run_start 7 "$T/spec"
check "YW_AGY_READ_ONLY=1 keeps standard --agent launch" \
  "$RC:$(grep -cx -- --agent "$T/create-args"):$([ -f "$T/term-create-args" ] && echo 1 || echo 0)" "0:1:0"
check "YW_AGY_READ_ONLY=1 uses standard worker-rules.txt" "$(grep -c 'Standing rules for every loop worker' "$T/start-args")" 1

# 7. ROLE=reviewer (pr-701) keeps normal GitHub-login launch.
run_start - "$T/adversarial.txt" pr-701
check "ROLE=reviewer keeps standard --agent launch" \
  "$RC:$(grep -cx -- --agent "$T/create-args"):$([ -f "$T/term-create-args" ] && echo 1 || echo 0)" "0:1:0"

# 8. --on remote-a for writing antigravity exits 16 before branch or workspace.
run_start --on remote-a 7 "$T/spec" 652 652
check "--on remote-a writing antigravity exits 16 with no workspace" \
  "$RC:$([ -f "$T/create-args" ] && echo 1 || echo 0):$([ -f "$T/start-args" ] && echo 1 || echo 0)" "16:0:0"

# 9. Regression: --on remote-a without orca_repo_ids.remote-a still exits 16 when repo list fails.
echo '{"projects":{"alpha":{"repo":"o/alpha","orca_repo_id":"rid-alpha","worker_rules":"rules-alpha.txt"}}}' > "$T/alpha-no-remote-id.json"
PROJECTS_JSON="$T/alpha-no-remote-id.json" run_start --on remote-a 7 "$T/spec" 652 652
check "--on remote-a without orca_repo_ids exits 16 with no workspace" \
  "$RC:$([ -f "$T/create-args" ] && echo 1 || echo 0):$([ -f "$T/start-args" ] && echo 1 || echo 0)" "16:0:0"

# 10. Two-family scoped pool [antigravity, claude] on --on remote-a: antigravity pick exits 16, claude pick starts.
cat > "$HOME/.yw-models.json" <<'POOL'
{"preset":"claude","scoped_overrides":[{"id":"two-family","match":{"repo":"o/alpha"},"roles":{"worker":[
  {"agent":"antigravity","model":"gemini-4-hydrogen","effort":"medium","surface":"terminal"},
  {"agent":"claude","model":"sonnet","effort":"medium","surface":"terminal"}
]}}]}
POOL
rm -rf "$T/locks" "$T/start-args" && mkdir -p "$T/locks"
echo 0 > "$T/locks/pool-seq-worker"
PROJECTS_JSON="$T/alpha-no-remote-id.json" START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha --on remote-a 7 "$T/spec" 652 652 > "$T/out" 2>&1; rc_agy=$?
check "two-family pool on --on: antigravity pick exits 16 with no start" \
  "$rc_agy:$([ -f "$T/start-args" ] && echo 1 || echo 0)" "16:0"
rm -rf "$T/locks" "$T/start-args" && mkdir -p "$T/locks"
echo 1 > "$T/locks/pool-seq-worker"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha --on remote-a 7 "$T/spec" 652 652 > "$T/out" 2>&1; rc_cl=$?
check "two-family pool on --on: claude pick starts on remote-a (exit 0)" \
  "$rc_cl:$(grep -A1 -x -- --agent "$T/start-args" | tail -1)" "0:claude"
rm -f "$HOME/.yw-models.json"

# 11. Regression: --on without orca_repo_ids still resolves repo id before live_clash.py (exit 10 when Orca display name differs from GitHub repo name).
python3 "$HERE/../../tools/yw_models.py" reset worker --no-automations >/dev/null
echo '{"projects":{"mix":{"repo":"o/mix-partner","orca_repo_id":"rid-local-mix"}}}' > "$T/mix-no-remote-id.json"
echo '{"result":{"repos":[{"id":"rid-mix","gitRemoteIdentity":{"canonicalKey":"github.com/o/mix-partner"}}]}}' > "$T/repos.json"
echo '{"result":{"worktrees":[{"path":"/remote/mix-652","repo":"Mix","repoId":"rid-mix","branch":"refs/heads/fix/652-demo","liveTerminalCount":1,"agents":[{"state":"working","address":"term_remote","prompt":"work #652"}]}],"truncated":false}}' > "$T/ps-remote-a.json"
rm -rf "$T/locks" "$T/start-args"
PROJECTS_JSON="$T/mix-no-remote-id.json" START_LOCKS="$T/locks" bash "$HERE/start.sh" --project mix --on remote-a 7 "$T/spec" 652 652 > "$T/out" 2>&1; rc_clash=$?
check "--on without orca_repo_ids detects live clash when display name differs from GitHub name (exit 10)" \
  "$rc_clash:$([ -f "$T/start-args" ] && echo 1 || echo 0)" "10:0"
rm -f "$T/repos.json" "$T/ps-remote-a.json"
exit $fail
