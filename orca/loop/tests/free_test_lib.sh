# Shared fixtures of the test-free cases. Each free_cases_*.sh sources this file and runs alone in its own
# temp folder $T, so the sections share no file and run side by side (test-free.sh starts them).
# Fake-data test of free_tickets.py, slots.py, slot.sh and precheck.sh. A fake `gh` and `orca` go first on
# PATH: no network. One case per rule of the free work check (twenty ticket #689). Two fake projects:
# alpha (most cases, alone in its own projects.json) and beta (a second repo, workspace root and cap in a
# two-project file).
D=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
LABELS='{"work": "slice:", "first": "slice:mvp-", "last": "slice:nits",
  "skip": ["needs-owner", "wayfinder:grilling", "wayfinder:map", "deferred", "slice:later-slices", "tracker"]}'
cat > "$T/projects.json" <<J
{"projects": {
  "alpha": {"repo": "o/alpha", "ws_root": "$T/ws/alpha", "worker_cap": 8, "pr_cap": 6, "labels": $LABELS},
  "beta":  {"repo": "o/beta",  "ws_root": "$T/ws/beta",  "worker_cap": 5, "pr_cap": 6, "labels": $LABELS}}}
J
jq '{projects: {alpha: .projects.alpha}}' "$T/projects.json" > "$T/alpha.json"
export PROJECTS_JSON=$T/alpha.json BOT_HOME=$T/home
mkdir -p "$T/home"
# iss <number> <labels, comma list> [subIssues] [blockedBy states, comma list] [linked branch] [closing PRs]
iss() {
  jq -nc --arg n "$1" --arg l "$2" --arg s "${3:-0}" --arg b "${4:-}" --arg br "${5:-}" --arg c "${6:-0}" '{
    number: ($n|tonumber), labels: {nodes: [$l | split(",")[] | select(. != "") | {name: .}]},
    subIssues: {totalCount: ($s|tonumber)}, blockedBy: {nodes: [$b | split(",")[] | select(. != "") | {state: .}]},
    linkedBranches: {nodes: [$br | select(. != "") | {ref: {name: .}}]},
    closedByPullRequestsReferences: {totalCount: ($c|tonumber)}}'
}
page() { jq -sc '{data: {repository: {issues: {nodes: .}}}}'; }
# Page 1:
#  #3 another slice: free, after every mvp ticket. #5, #10 mvp: free. #11 an open blocker. #12 a closed blocker: free. #13 to #18 one SKIP label each.
#  #19 a layer (sub-issues): not free and no NO SLICE line. #20 taken by a branch with no PR (1 worker,
#  its diff is BUSY). #21 taken by the head branch of an open PR (no worker). #22 an open PR closes it.
#  #23 no slice label: NO SLICE. #40 a nit: waits while another ticket is free.
{ iss 3 slice:demo-repo-data; iss 5 slice:mvp-chat; iss 10 slice:mvp-rules; iss 11 slice:mvp-rules 0 OPEN; iss 12 slice:mvp-rules 0 CLOSED
  iss 13 slice:mvp-rules,needs-owner; iss 14 slice:mvp-rules,wayfinder:grilling; iss 15 slice:mvp-rules,wayfinder:map
  iss 16 slice:mvp-rules,deferred; iss 17 slice:later-slices; iss 18 slice:mvp-rules,tracker; iss 19 slice:mvp-rules 3
  iss 20 slice:mvp-rules 0 "" ticket-20; iss 21 slice:mvp-rules 0 "" feat/x; iss 22 slice:mvp-rules 0 "" "" 1
  iss 23 bug; iss 40 slice:nits; } | page > "$T/p1.json"
# Page 2: #30 another slice, read only when the second page is read.
iss 30 slice:reads-more | page > "$T/p2.json"
jq -s . "$T/p1.json" "$T/p2.json" > "$T/gql.json"
echo '["scripts/b.py"]' > "$T/compare-ticket-20.json"
echo '[{"number":60,"headRefName":"feat/x","files":[{"path":"scripts/a.py"}],"isDraft":false},
       {"number":61,"headRefName":"draft/y","files":[],"isDraft":true}]' > "$T/prs.json"
mkdir "$T/bin"
cat > "$T/bin/gh" <<EOF
#!/bin/bash
echo "\$*" >> "$T/gh.log"
case "\$1 \$2" in
  "pr list") cat "\${PRS:-$T/prs.json}" ;;
  "api graphql") [ -n "\${GQL_FAIL:-}" ] && { echo "gh: FORBIDDEN" >&2; exit 1; }; cat "\${GQL:-$T/gql.json}" ;;
  "api repos/"*/git/matching-refs/*) echo '[]' ;;
  "api repos/"*/pulls/*/reviews) [ -n "\${REVIEWS_FAIL:-}" ] && { echo "gh: timeout" >&2; exit 1; }
    n=\${2%/reviews}; echo "[\$(cat "$T/reviews-\${n##*/}.json" 2>/dev/null || echo '[]')]" ;;
  "api repos/"*) b=\${2##*...}; cat "$T/compare-\$b.json" ;;
  *) echo "fake gh: unknown call \$*" >&2; exit 1 ;;
esac
EOF
chmod +x "$T/bin/gh"
echo '{"result":{"worktrees":[]}}' > "$T/ps.json"
cat > "$T/bin/orca" <<EOF
#!/bin/bash
[ "\$*" = "worktree ps --since 1d --agent-wait --json" ] || { echo "fake orca: unknown call \$*" >&2; exit 1; }
[ -n "\${ORCA_FAIL:-}" ] && { echo "orca: not running" >&2; exit 1; }
cat "\${PS:-$T/ps.json}"
EOF
chmod +x "$T/bin/orca"
export PATH="$T/bin:$PATH" START_LOCKS=$T/locks  # start locks of start.sh: never the live folder
export BOT_HOMES=$T/no-homes  # the other bot homes whose start locks also count: never the live ones
mkdir "$T/locks"
# $T/held: fresh start locks for #20 and #101 to #108, so those taken tickets have a worker (not DEAD).
mkdir -p "$T/held/20" && for i in 101 102 103 104 105 106 107 108; do mkdir "$T/held/$i"; done
fail=0
want() { [ "$2" = "$3" ] || { echo "FAIL: $1"; echo "  want: $(tr '\n' '|' <<<"$3")"; echo "  got:  $(tr '\n' '|' <<<"$2")"; fail=1; }; }
lines() { bash "$D/free_tickets.sh" 2>&1 | grep "^$1" ; }
# taken <k>: gql.json (1 worker, #20) plus k taken tickets #101.. with no PR, so 1+k workers.
taken() { for ((i=101; i<101+$1; i++)); do echo '[]' > "$T/compare-ticket-$i.json"; done
  jq --slurpfile x <(for ((i=101; i<101+$1; i++)); do iss $i slice:mvp-rules 0 "" ticket-$i; done) \
    '.[1].data.repository.issues.nodes += $x' "$T/gql.json" > "$T/gql-w$((1+$1)).json"; }
taken 7; taken 8; taken 1; taken 5
# PR cap: 6 non-draft PRs (plus a draft) still start work. 7 start nothing. The first PR keeps #21's head.
prs() { { for ((i=0; i<$1; i++)); do echo "{\"number\":$((70+i)),\"headRefName\":\"$( ((i)) && echo b$i || echo feat/x)\",\"files\":[],\"isDraft\":false}"; done
          echo '{"number":99,"headRefName":"d","files":[],"isDraft":true}'; } | jq -s . > "$T/prs$1.json"; }
prs 6; prs 7
ws() { jq -nc --arg n "$1" --arg b "$2" --arg d "$3" --arg s "${4:-working}" --arg r "${5:-$T/ws/alpha}" --arg a "${6:-false}" --arg t "${7:-}" \
  '{path: ($r + "/" + $n), branch: $b, displayName: $d, isArchived: ($a == "true"), agents: [{state: $s, taskTitle: $t, prompt: $t}]}'; }
psj() { jq -sc '{result: {worktrees: .}}'; }
{ ws a refs/heads/feat/a "Fix a"; ws b "" "Review code review 1"; ws c refs/heads/me/review-adversarial-x "Adversarial x"
  ws d refs/heads/ticket-20 "Ticket 20"; ws e refs/heads/feat/e "Fix e" done; ws f refs/heads/feat/f "Fix f" working "$T/ws/beta"
  ws g refs/heads/feat/g "Fix g" working "" true; ws h "" "Chore h"
  # i: on #21's taken branch feat/x, which has open PR #60: WORKERS skips it, so LIVE counts it (review BLOCK 1).
  ws i refs/heads/feat/x "Fix conflict PR 60"
  # Reviewers by task title, as review-spec.sh and the reviewer specs write it. m is a fixer: it counts.
  ws j "" "Pr 793" working "" "" "Review of PR 793."
  ws k "" "Round" working "" "" "FIX ROUND of PR 701. Review ONLY the fix diff"
  ws l "" "Fresh eye 36" working "" "" "Repo: demo-repo (~/code/demo-repo). You are an independent adversarial reviewer (sk..."
  ws m "" "Fix demo-repo status" working "" "" "Cap 8 review: BLOCK 2, fix now"; } | psj > "$T/ps-live.json"
for i in 1 2 3 4 5 6 7; do ws "l$i" "" "Fix $i"; done | psj > "$T/ps-7.json"
# reviews <pr> "<first line>[@login]" ...: the PR's reviews, oldest first.
reviews() { local pr=$1 i=0 r l; shift; for r in "$@"; do i=$((i+1)); l='yiming-reviewer[bot]'; [[ $r == *@* ]] && l=${r##*@}
    jq -nc --argjson i $i --arg b "${r%@*}" --arg l "$l" \
      '{id: $i, user: {login: $l}, state: "COMMENTED", body: $b, submitted_at: "2026-12-07T0\($i):00:00Z"}'
  done | jq -sc . > "$T/reviews-$pr.json"; }
passes() { grep -E '^(CLASH|TRIAL-CLEAN|UNKNOWN|PASSED|PASS_HOLDER)' <<<"$1"; }
