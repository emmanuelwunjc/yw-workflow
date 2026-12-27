#!/bin/bash
# The ticket hold: start.sh and branch_name.py --take link a conforming <type>/<n>-<slug> branch, the free
# check reads the ticket as taken, and an old ticket-<n> branch still reads as taken. A fake gh keeps the
# linked branches in files, a fake orca records its calls. No network. Usage: bash test-ticket-branch.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/linked" "$T/refs" "$T/home"
cat > "$T/bin/gh" <<'GH'
#!/bin/bash
case "$1 $2" in
  "issue view")
    case " $* " in *" comments "*) ;; *) echo '{"labels":[{"name":"type:bug"}],"title":"Missing data line"}' ;; esac ;;
  "issue develop")
    if [ "$3" = --list ]; then [ -f "$T/linked/$4" ] && printf '%s\thttps://x\n' "$(cat "$T/linked/$4")"; exit 0; fi
    echo "gh $*" >> "$T/develop.log"
    n=$3; while [ $# -gt 0 ]; do [ "$1" = --name ] && { echo "$2" > "$T/linked/$n"; mkdir -p "$T/refs/$2"; }; shift; done ;;
  "pr list") cat "$T/prs.json" ;;
  "api graphql")
    for n in 7 8 9; do
      jq -nc --argjson n $n --arg b "$(cat "$T/linked/$n" 2>/dev/null)" '{number: $n, body: "",
        labels: {nodes: [{name: "slice:a"}]}, subIssues: {totalCount: 0}, blockedBy: {nodes: []},
        linkedBranches: {nodes: [$b | select(. != "") | {ref: {name: .}}]}, closedByPullRequestsReferences: {totalCount: 0}}'
    done | jq -sc '[{data: {repository: {issues: {nodes: .}}}}]' ;;
  "api -X") b=${4#*git/refs/heads/}; rm -rf "$T/refs/$b"; grep -lxF "$b" "$T/linked/"* 2>/dev/null | xargs rm -f ;;
  "api repos/"*)
    case "$2" in
      */issues/*/comments) echo '[[{"id":1,"created_at":"2026-01-01T00:00:00Z","user":{"login":"yiming-reviewer[bot]"},"body":"PASS"}]]' ;;
      */issues/*) echo '{"labels":[],"state":"open"}' ;;
      */git/matching-refs/heads/*)
        [ -n "${REFS_FAIL:-}" ] && { echo "gh: boom" >&2; exit 1; }
        p=${2#*matching-refs/heads/}
        (cd "$T/refs" && find . -mindepth 1 -type d -empty | sed 's|^\./||') |
          jq -Rsc --arg p "$p" '[split("\n")[] | select(startswith($p) and . != "") | {ref: ("refs/heads/" + .)}]' ;;
      */compare/*) echo '["scripts/old.py"]' ;;
    esac ;;
  *) echo "fake gh: unknown call $*" >&2; exit 1 ;;
esac
exit 0
GH
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"
    echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"
    [ -n "${START_FAIL:-}" ] && { echo "boom"; exit 1; }; echo "dispatchId=d workspace=id::/w/y" ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["❯ "]}}}' ;;
esac
ORCA
chmod +x "$T/bin/"*
cat > "$T/projects.json" <<J
{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid", "ws_root": "$T/ws", "git_dir": "$T/home",
  "worker_cap": 8, "pr_cap": 6, "labels": {"work": "slice:"}}}}
J
export T PATH="$T/bin:$PATH" HOME="$T/user-home" USERPROFILE="$T/user-home" BOT_HOME=$T/home PROJECTS_JSON=$T/projects.json \
  SUBMIT_WAIT_SECS=0 CLOSE_POLL_SECS=1
mkdir -p "$HOME"; echo "fix it" > "$T/spec"; echo '[]' > "$T/prs.json"
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
reset() { rm -rf "$T/linked" "$T/refs" "$T/locks" "$T/create-args" "$T/start-args" "$T/develop.log"
  mkdir -p "$T/linked" "$T/refs"; echo '[]' > "$T/prs.json"; }
start() { START_LOCKS="$T/locks" bash "$HERE/start.sh" - "$T/spec" "$1" "$1" > "$T/out" 2>&1; echo $?; }
take() { python3 -I "$HERE/branch_name.py" --take --project alpha --ticket "$1" 2>"$T/err"; }
taken() { bash "$HERE/free_tickets.sh" 2>&1 | grep "^TAKEN: #$1 "; }
free() { bash "$HERE/free_tickets.sh" 2>&1 | grep -cx "FREE: #$1"; }
arg() { grep -A1 -x -- "$1" "$T/create-args" 2>/dev/null | tail -1; }
developed() { cat "$T/develop.log" 2>/dev/null | wc -l | tr -d ' '; }
worker() { [ -f "$T/start-args" ] && echo started || echo none; }
# guard <command>: the exit code of the branch-name hook on that command (0 = it passes).
guard() { jq -nc --arg c "$1" --arg d "$T/home" '{tool_name: "Bash", tool_input: {command: $c}, cwd: $d}' |
  HOME="$T/user-home" USERPROFILE="$T/user-home" python3 "$HERE/../../hooks/branch-name-guard.py" >/dev/null 2>&1; echo $?; }
B=fix/7-missing-data-line

reset
check "start with no hold: exit 0" "$(start 7)" 0
check "start with no hold: links a conforming branch" "$(cat "$T/linked/7" 2>/dev/null)" "$B"
check "start with no hold: from the base branch, in the project repo" \
  "$(cat "$T/develop.log")" "gh issue develop 7 -R o/alpha --name $B --base main"
check "start: worktree --branch conforms" "$(arg --branch)" "$B"
check "start: the free check reads the ticket as taken" "$(taken 7)" "TAKEN: #7 $B"
check "start: the ticket is no longer FREE" "$(free 7)" 0
switch="git fetch -- origin '$B' && git switch -- '$B' && git merge --ff --no-edit -- 'origin/$B'"
check "start: the brief puts the worker on the held branch" "$(grep -c -F "\`$switch\`" "$T/start-args")" 1
check "start: the brief omits the obsolete claim step" "$(grep -c -F "Skip the claim step" "$T/start-args")" 0
check "hook passes: gh issue develop" "$(guard "$(cat "$T/develop.log")")" 0
check "hook passes: orca worktree create" "$(guard "orca $(tr '\n' ' ' < "$T/create-args")")" 0
check "hook passes: the brief's git commands" "$(guard "$switch")" 0
check "hook passes: the sweep's take command" "$(guard "python3 -I $HERE/branch_name.py --take --project alpha --ticket 7")" 0
check "hook still blocks the old hold" "$(guard "gh issue develop 7 -R o/alpha --base main --name ticket-7")" 2

# Real git check: resuming origin/$B branched from an older main keeps local commits even with merge.ff=only.
mkdir -p "$T/git"
git init -q --bare "$T/git/remote.git"
git clone -q "$T/git/remote.git" "$T/git/work" 2>/dev/null
(
  set -e
  cd "$T/git/work" || exit 1
  git config user.name test && git config user.email test@example.com && git config commit.gpgsign false && git config merge.ff only
  git checkout -q -b main
  echo base > base.txt && git add base.txt && git commit -q -m "base"
  git push -q -u origin main
  git checkout -q -b "$B"
  echo remote > remote.txt && git add remote.txt && git commit -q -m "remote work"
  git push -q origin "$B"
  git checkout -q main
  echo newer > newer.txt && git add newer.txt && git commit -q -m "newer main"
  git push -q origin main
  git branch -D -q "$B"
  git checkout -q -b "$B" main
  echo local > local.txt && git add local.txt && git commit -q -m "local commit"
  git checkout -q main
) >/dev/null 2>&1
brief_cmd=$(sed -n 's/.*Before your first edit run `\([^`]*\)`.*/\1/p' "$T/start-args")
resume_rc=1
if [ -n "$brief_cmd" ]; then
  resume_rc=0
  (cd "$T/git/work" && bash -c "$brief_cmd" >/dev/null 2>&1) || resume_rc=$?
fi
check "resume command merges older origin/$B into newer local branch" "$resume_rc" 0
check "resume command keeps remote and local commits" \
  "$([ -f "$T/git/work/remote.txt" ] && [ -f "$T/git/work/local.txt" ] && [ -f "$T/git/work/newer.txt" ] && echo ok || echo missing)" ok

reset
check "take: prints the linked conforming branch" "$(take 7)" "$B"
check "take: a held ticket is refused" "$(take 7 >/dev/null; echo $?)" 1
rm -f "$T/develop.log"
check "start after the sweep's take: exit 0" "$(start 7)" 0
check "start after the sweep's take: no second branch" "$(developed)" 0
check "start after the sweep's take: same branch" "$(arg --branch)" "$B"

reset; mkdir -p "$T/refs/ticket-8"
check "old unlinked ticket-<n>: the free check reads it as taken" \
  "$(bash "$HERE/free_tickets.sh" | grep '^OLD')" "OLD: #8 ticket-8"
check "old unlinked ticket-<n>: it holds no files and no worker slot" \
  "$(bash "$HERE/free_tickets.sh" | grep -E '^(TAKEN|BUSY|WORKERS)')" "WORKERS: 0/8"
check "old unlinked ticket-<n>: not FREE" "$(free 8)" 0
check "old unlinked ticket-<n>: another ticket stays FREE" "$(free 9)" 1
check "old unlinked ticket-<n>: take refuses" "$(take 8 >/dev/null; echo $?)" 1
check "old unlinked ticket-<n>: no start" "$(start 8):$(worker):$(developed)" "1:none:0"
check "old unlinked ticket-<n>: the refused start leaves no lock" "$([ -d "$T/locks/8" ] && echo kept || echo dropped)" dropped
check "an unreadable ref list stops the free check" "$(REFS_FAIL=1 bash "$HERE/free_tickets.sh" >/dev/null 2>&1; echo $?)" 1

reset; mkdir -p "$T/refs/ticket-8"; echo ticket-8 > "$T/linked/8"
check "old linked ticket-<n>: taken, one line" "$(taken 8)" "TAKEN: #8 ticket-8"
check "old linked ticket-<n>: a start keeps it" "$(start 8):$(developed):$(grep -c "git switch -- 'ticket-8' " "$T/start-args")" "0:0:1"
check "old linked ticket-<n>: worktree --branch still conforms" "$(arg --branch)" "fix/8-missing-data-line"

reset
echo '[{"number":60,"headRefName":"fix/7-first-try-here","closingIssuesReferences":[{"number":7}],"files":[],"isDraft":false}]' > "$T/prs.json"
check "an open PR closes the ticket: take refuses" "$(take 7 >/dev/null; echo $?)" 1
check "an open PR closes the ticket: a fix start joins its branch" \
  "$(start 7):$(developed):$(arg --branch)" "0:0:fix/7-first-try-here"

reset
echo '[{"number":61,"headRefName":"x;id","closingIssuesReferences":[{"number":7}],"isCrossRepository":true,"files":[],"isDraft":false}]' > "$T/prs.json"
check "a fork PR's branch never reaches the brief" \
  "$(start 7):$(arg --branch):$(grep -c 'x;id' "$T/start-args")" "0:$B:0"

# A held name that is no safe git argument starts nothing, and the ticket's lock drops.
for bad in '--upload-pack=id' 'x;id' 'fix/7-a..b'; do
  reset; echo "$bad" > "$T/linked/7"
  python3 -I "$HERE/branch_name.py" --ensure --project alpha --ticket 7 >/dev/null 2>"$T/err"
  check "held branch '$bad': ensure exits 1 and asks for a rename" "$?:$(grep -c 'rename the branch' "$T/err")" 1:1
  check "held branch '$bad': no worker, no workspace, no lock" \
    "$(start 7):$(worker):$([ -f "$T/create-args" ] && echo made || echo none):$([ -d "$T/locks/7" ] && echo kept || echo dropped)" "1:none:none:dropped"
  check "held branch '$bad': the hold stays" "$(cat "$T/linked/7")" "$bad"
done

reset; mkdir -p "$T/refs/$B"
check "the derived name already on GitHub: take refuses, so no work is reset" "$(take 7 >/dev/null; echo $?):$(developed)" "1:0"

reset
check "a failed start frees the branch it linked" "$(START_FAIL=1 start 7):$([ -f "$T/linked/7" ] && echo kept || echo freed)" "1:freed"
reset; take 7 >/dev/null
check "a failed start keeps the sweep's branch" "$(START_FAIL=1 start 7):$([ -f "$T/linked/7" ] && echo kept || echo freed)" "1:kept"
[ $fail = 0 ] || cat "$T/out" "$T/err"; exit $fail
