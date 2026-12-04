#!/usr/bin/env bash
# Self-test for cleanup.sh. Fake orca, gh and git on PATH read fixtures, so
# nothing real is read or closed. A workspace with a .git entry runs real git
# against a scratch remote.
set -u
dir=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap '[ -n "${KEEP_WORK:-}" ] || rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/ws" "$work/beta" "$work/fix" "$work/setup/.venv"
export FIX="$work/fix" CLOSE_LOG="$work/closed" REAL_GIT GH_LOG="$work/gh.log"
# Two fake projects: alpha (root $work/ws, every case, alone in its own file) and beta (root $work/beta,
# no workspace, repo o/beta) in a two-project file.
cat > "$work/projects.json" <<J
{"live_terminal_max": 40, "projects": {
  "alpha": {"repo": "o/alpha", "ws_root": "$work/ws", "git_dir": "$work/clone", "setup_links": ["$work/setup/"],
            "retire_hold_days": 7, "labels": {"owner_wait": "needs-owner"}},
  "beta":  {"repo": "o/beta", "ws_root": "$work/beta", "git_dir": "$work/clone", "setup_links": [],
            "retire_hold_days": 7, "labels": {"owner_wait": "needs-owner"}}}}
J
jq '{live_terminal_max, projects: {alpha: .projects.alpha}}' "$work/projects.json" > "$work/alpha.json"
export PROJECTS_JSON=$work/alpha.json
export SET_LOG="$work/set" RM_LOG="$work/rm" CLEANUP_LEDGER="$work/ledger.tsv"
# The bot name for `orca bot item list` comes from $BOT_HOME/bot.json.
mkdir -p "$work/home"; echo '{"name": "Test Bot"}' > "$work/home/bot.json"; export BOT_HOME="$work/home" ITEM_LOG="$work/items"
REAL_GIT=$(command -v git)

cat > "$work/bin/orca" <<'FAKE'
#!/usr/bin/env bash
case "$1 $2" in
  "worktree ps") cat "$FIX/${PS:-ps.json}" ;;
  "orchestration worker-list") # two pages; --cursor asks for page 2
    if [[ " $* " == *" --cursor="* ]]; then f=wl2.json; else f=wl1.json; fi
    jq --arg s "${WL_SCOPE:-all}" '.result.scope.source = $s' "$FIX/$f" ;;
  "orchestration inbox") cat "$FIX/inbox.json" ;;
  "terminal close") [ -n "${CLOSE_FAIL:-}" ] && exit 1; echo "$4" >> "$CLOSE_LOG" ;;
  "worktree set") echo "$4" >> "$SET_LOG" ;;
  "bot list") [ -n "${BOTS_FAIL:-}" ] && { echo '{"ok": false, "error": {"message": "bot list down"}}'; exit 1; }
    echo '{"result": {"bots": [{"name": "Test Bot"}, {"name": "Other Bot"}]}}' ;;
  "bot item") # list --status canceled: the canceled items of "Test Bot". list --status
    # in_progress,needs_you: $FIX/items-open-<bot>.json when it exists. Any other list: none.
    [ "$3" = set ] && { echo "$*" >> "$ITEM_LOG"; exit; }
    bot=; prev=; for a in "$@"; do [ "$prev" = --bot ] && bot=$a; prev=$a; done
    case "$bot" in "Test Bot" | "Other Bot") ;; *) exit 1 ;; esac
    [ -n "${ITEMS_FAIL:-}" ] && [[ " $* " == *" in_progress,needs_you "* ]] && [ "$bot" = "Other Bot" ] && { echo '{"ok": false, "error": {"message": "orca runtime not reachable"}}'; exit 1; }
    if [[ " $* " == *" --status canceled "* ]] && [ "$bot" = "Test Bot" ]; then cat "$FIX/items-canceled.json"
    elif [[ " $* " == *" --status in_progress,needs_you "* ]] && [ -e "$FIX/items-open-$bot.json" ]; then cat "$FIX/items-open-$bot.json"
    else echo '{"result": {"items": []}}'; fi ;;
  "worktree rm") echo "$4" >> "$RM_LOG"; [ -n "${RM_MOVE:-}" ] && mv "${4#path:}" "${4#path:}.rm"; true ;;
  *) echo "fake orca: $*" >&2; exit 1 ;;
esac
FAKE
# `gh api repos/<r>/commits/<sha>/pulls --jq length`: 1 when <sha> is in
# $FIX/pr-commits (a commit GitHub links to a PR), else 0.
cat > "$work/bin/gh" <<'FAKE'
#!/usr/bin/env bash
echo "$*" >> "$GH_LOG"
[ "$1" = api ] || { cat "$FIX/prs.json"; exit; }
# A <sha> in $FIX/gh-error gets what real gh gives on HTTP 422: the error
# JSON on stdout (--jq is skipped) and exit 1.
sha=${2#*/commits/}; sha=${sha%/pulls}
grep -qx "$sha" "$FIX/gh-error" 2>/dev/null && { echo '{"message":"No commit found for SHA","status":"422"}'; exit 1; }
grep -qx "$sha" "$FIX/pr-commits" 2>/dev/null && echo 1 || echo 0
FAKE
cat > "$work/bin/git" <<'FAKE'
#!/usr/bin/env bash
[ -e "$2/.git" ] && exec "$REAL_GIT" "$@"
f="$FIX/$(basename "$2")"
case "$3" in
  rev-parse) [ "$4" = --abbrev-ref ] || exit 0; [ -f "$f/upstream" ] && cat "$f/upstream" || exit 1 ;;
  symbolic-ref) [ -f "$f/branch" ] && cat "$f/branch" || exit 1 ;;
  rev-list) cat "$f/unpushed" 2>/dev/null || echo 0 ;;
  status) cat "$f/status" 2>/dev/null || true ;;
esac
FAKE
# lsof exits 1 when nothing listens. The DONE line must still come.
printf '#!/bin/bash\nexit 1\n' > "$work/bin/lsof"
chmod +x "$work/bin/"*
export PATH="$work/bin:$PATH"

# name, branch (- for detached), unpushed, status line, expected verdict,
# expected verdict with --run-scoped and worker-list scoped to one Run.
# With --run-scoped, CLOSE needs every agent done and a MERGED PR or a
# detached HEAD, and a missing worker_done is not checked.
ws() {
  mkdir -p "$work/ws/$1" "$FIX/$1"
  [ "$2" != - ] && echo "$2" > "$FIX/$1/branch"
  echo "$3" > "$FIX/$1/unpushed"
  [ -n "$4" ] && printf '%s\n' "$4" > "$FIX/$1/status"
  echo "$1 $5 $6" >> "$work/expect"
}
ws merged    b-merged  0 ""                  CLOSE CLOSE
ws detached  -         0 ""                  CLOSE CLOSE
ws nopr      b-nopr    0 ""                  CLOSE KEEP
ws claude    b-merged2 0 "?? .claude/x.json" CLOSE CLOSE
ws setuplink b-merged3 0 "?? .venv"          CLOSE CLOSE
ln -s "$work/setup/.venv" "$work/ws/setuplink/.venv"
# A symlink to a folder outside setup_links is the worker's own output: KEEP.
ws otherlink b-merged3 0 "?? .venv"          KEEP  KEEP
mkdir -p "$work/elsewhere/.venv"; ln -s "$work/elsewhere/.venv" "$work/ws/otherlink/.venv"
ws working   b-merged4 0 ""                  KEEP  KEEP
ws openpr    b-open    0 ""                  KEEP  KEEP
ws unpushed  b-merged5 2 ""                  KEEP  KEEP
ws tracked   b-merged6 0 " M scripts/a.py"   KEEP  KEEP
ws untracked b-merged7 0 "?? notes.txt"      KEEP  KEEP
ws closedpr  b-closed  0 ""                  KEEP  KEEP
ws bothome   -         0 ""                  KEEP  KEEP
ws mainwt    -         0 ""                  KEEP  KEEP
ws nops      b-merged9 0 ""                  KEEP  KEEP
ws nolive    -         0 ""                  KEEP  KEEP
ws grill-x   -         0 ""                  KEEP  KEEP
# Local branch b-local pushes as b-renamed, whose PR is open (lookdown, PR #583).
ws renamed   b-local   0 ""                  KEEP  KEEP
echo origin/b-renamed > "$FIX/renamed/upstream"
# Orchestration: an agent in state done or idle is finished only with a
# worker_done on record (a message, or its dispatch succeeded).
# donemerged: agent done, PR MERGED, no worker_done and no dispatch on record.
ws waitnodone -        0 ""                  KEEP  KEEP
ws donemerged b-merged8 0 ""                 KEEP  CLOSE
ws waitopen   -        0 ""                  KEEP  KEEP
ws blocked    -        0 ""                  KEEP  KEEP
ws idledone   -        0 ""                  CLOSE KEEP
# nopridle: a branch with no PR and a worker_done, but an idle agent. A branch
# with no PR closes only when every agent is done.
ws nopridle   b-nopr3  0 ""                  KEEP  KEEP
ws noagent    -        0 ""                  KEEP  KEEP
# askafter: a detached reviewer asks a question after its worker_done. It waits,
# also with --run-scoped (a detached HEAD is CLOSE there only with a worker_done
# after its last ask). Its dispatch ctx_aa succeeded: that counts only with no
# ask newer than its newest worker_done. waitnodone above has no worker_done.
ws askafter   -        0 ""                  KEEP  KEEP
# Last ask `ready for review: PR <n>`: PR 9 MERGED gives a NUDGE line, no
# WAITING line. PR 8 OPEN still waits. twowait has two open dispatches of one
# worker: one WAITING line, the newest.
ws nudge      -        0 ""                  KEEP  KEEP
ws waitpr     -        0 ""                  KEEP  KEEP
ws twowait    -        0 ""                  KEEP  KEEP
# donefailed: its only worker_done has outcome failed, so it is not finished.
ws donefailed -        0 ""                  KEEP  KEEP
# A worker_done body that starts with `kind: pr.`, `kind: report.` or
# `kind: review.`, the real shape (52 of 54 live bodies). report or review owes no PR:
# kindreport (a CLOSED PR only) and kindreview (an OPEN PR) close. kind pr
# needs a MERGED PR: kindprdet (detached, no PR) stays, kindprmerged closes.
ws kindreport   b-closed2  0 ""              CLOSE CLOSE
ws kindreview   b-open2    0 ""              CLOSE CLOSE
ws kindprdet    -          0 ""              KEEP  KEEP
ws kindprmerged b-merged10 0 ""              CLOSE CLOSE
# The lifecycle (Done -> Retired -> removed), read from the ledger seed below.
# held: retired 2 days ago (HOLD). backagain: retired, now a working agent.
# backdsp: retired, now an open dispatch. Both go BACK to in-progress.
# reback: retired 9 days ago, back 1 day ago, so its hold clock restarts (RETIRE).
# agedkeep: retired 8 days ago, now an untracked file: KEEP, no REMOVE.
# notdone: CLOSE, but its sidebar status is in-progress, so it is not Done yet.
ws held       -        0 ""                  CLOSE CLOSE
ws backagain  -        0 ""                  KEEP  KEEP
ws backdsp    -        0 ""                  KEEP  KEEP
ws reback     -        0 ""                  CLOSE CLOSE
ws agedkeep   -        0 "?? notes.txt"      KEEP  KEEP
ws notdone    -        0 ""                  CLOSE CLOSE
# canceled: status in-progress like notdone, but a canceled item links its
# dispatch, so it counts as Done and retires.
ws canceled   -        0 ""                  CLOSE CLOSE

# Real git. Each branch's commit lives only under one remote ref:
# stale:    branch local-only, commit only under origin/feat, deleted on the
#           remote with no prune. Old `--not --remotes` counted 0 and closed it.
# ownstale: branch gone, pushed, merged, then deleted on the remote. Its own
#           origin/gone ref holds the commit.
# livehead: branch alias at the tip of live branch kept, no PR. The local
#           branch kept is deleted, so only the sha matches the live tip.
# ownnopr:  branch orphan, pushed, then deleted on the remote, no PR. Its own
#           stale origin/orphan ref does not count, since no PR merged.
# detstale: detached HEAD at feat, which lives only under a stale ref.
# prhead:   a reviewer's detached HEAD at the head commit of a PR whose branch
#           is deleted on the remote. The PR head is on GitHub, so it is pushed.
# prold:    detached at the parent of that PR head: also on GitHub.
# prpast:   detached at an older head of a PR (a review round before the last).
#           The PR's newest head is not fetched here, but GitHub links the
#           commit to the PR (gh api .../commits/<sha>/pulls).
# squash:   trap: a squash-merged branch. Its commits are on no remote (the
#           branch and its origin/squash ref are both gone). Merged comes from
#           its MERGED PR, whose head is the branch tip.
# gherror:  detached at a commit that was never pushed, and gh api fails
#           (422, as for a sha GitHub does not have). A gh error means KEEP.
# ignored:  detached at a PR head, with an ignored run record under exports/
#           (as exports/name-backfill-*.json). `git worktree remove` deletes
#           ignored files, so it is KEEP. prold holds only ignored caches and
#           a .env setup link, which do not count.
g() { "$REAL_GIT" -c user.name=t -c user.email=t@t -c init.defaultBranch=main "$@"; }
g init -q --bare "$work/remote.git"
g clone -q "$work/remote.git" "$work/clone" 2>/dev/null
g -C "$work/clone" commit -q --allow-empty -m base
g -C "$work/clone" push -q origin main
for b in feat gone kept orphan prhead prpast squash; do
  g -C "$work/clone" checkout -q -b "$b" main
  g -C "$work/clone" commit -q --allow-empty -m "$b"
  g -C "$work/clone" push -q origin "$b"
done
g -C "$work/clone" checkout -q main
g --git-dir="$work/remote.git" update-ref -d refs/heads/feat
g --git-dir="$work/remote.git" update-ref -d refs/heads/gone
g --git-dir="$work/remote.git" update-ref -d refs/heads/orphan
g --git-dir="$work/remote.git" update-ref -d refs/heads/prhead
g --git-dir="$work/remote.git" update-ref -d refs/heads/prpast
g --git-dir="$work/remote.git" update-ref -d refs/heads/squash
g -C "$work/clone" update-ref -d refs/remotes/origin/squash
g -C "$work/clone" rev-parse prpast > "$FIX/pr-commits"
g -C "$work/clone" checkout -q -b never main
g -C "$work/clone" commit -q --allow-empty -m never
g -C "$work/clone" rev-parse never > "$FIX/gh-error"
g -C "$work/clone" checkout -q main
g -C "$work/clone" checkout -q prhead
g -C "$work/clone" commit -q --allow-empty -m prhead2
g -C "$work/clone" checkout -q main
g -C "$work/clone" worktree add -q -b local-only "$work/ws/stale" feat
g -C "$work/clone" worktree add -q "$work/ws/ownstale" gone
g -C "$work/clone" worktree add -q -b alias "$work/ws/livehead" kept
g -C "$work/clone" branch -q -D kept
g -C "$work/clone" worktree add -q "$work/ws/ownnopr" orphan
g -C "$work/clone" worktree add -q --detach "$work/ws/detstale" feat
g -C "$work/clone" worktree add -q --detach "$work/ws/prhead" prhead
g -C "$work/clone" worktree add -q --detach "$work/ws/prold" prhead~1
g -C "$work/clone" worktree add -q --detach "$work/ws/prpast" prpast
g -C "$work/clone" worktree add -q --detach "$work/ws/gherror" never
g -C "$work/clone" worktree add -q "$work/ws/squash" squash
g -C "$work/clone" worktree add -q --detach "$work/ws/ignored" prhead~1
printf '%s\n' exports/ .env __pycache__/ .ruff_cache/ >> "$work/clone/.git/info/exclude"
mkdir -p "$work/ws/ignored/exports" "$work/ws/prold/scripts/__pycache__" "$work/ws/prold/.ruff_cache"
echo '{}' > "$work/ws/ignored/exports/name-backfill-1.json"
touch "$work/ws/prold/scripts/__pycache__/a.pyc" "$work/ws/prold/.ruff_cache/x"
touch "$work/setup/.env"; ln -s "$work/setup/.env" "$work/ws/prold/.env"
printf '%s\n' "stale KEEP KEEP" "ownstale CLOSE CLOSE" "livehead CLOSE KEEP" "ownnopr KEEP KEEP" "detstale KEEP KEEP" "prhead CLOSE CLOSE" "prold CLOSE CLOSE" "prpast CLOSE CLOSE" "gherror KEEP KEEP" "squash CLOSE CLOSE" "ignored KEEP KEEP" >> "$work/expect"

# One ps row per workspace except nops. Only working has a working agent.
# working has 2 live terminals, nolive none, the others 1. One extra row
# outside the root has 3, so the LIVE line counts all of ps.
ps_fixture() { # truncated -> ps json
  awk '$1 != "nops" {print $1}' "$work/expect" | jq -R . | jq -s --arg r "$work/ws" --argjson t "$1" \
    '{result: {truncated: $t, worktrees: ([.[] | {path: "\($r)/\(.)", botHome: (. == "bothome"), isMainWorktree: (. == "mainwt"),
      workspaceStatus: (if . == "notdone" or . == "canceled" then "in-progress" else "completed" end),
      liveTerminalCount: (if . == "nolive" then 0 elif . == "working" then 2 else 1 end),
      agents: (if . == "noagent" then [] else [{address: "term_\(.)", state: (if . == "blocked" then "blocked" elif . == "idledone" or . == "nopridle" then "idle" else "done" end),
        children: (if . == "working" or . == "backagain" then [{state: "working"}] else [] end)}] end)}]
      + [{path: "/elsewhere/other", liveTerminalCount: 3, agents: []}])}}'
}
ps_fixture false > "$FIX/ps.json"
ps_fixture true > "$FIX/ps-truncated.json"
cat > "$FIX/prs.json" <<'JSON'
[{"number":9,"headRefName":"b-nine","state":"MERGED"},{"number":8,"headRefName":"b-eight","state":"OPEN"},
 {"headRefName":"b-merged","state":"MERGED"},{"headRefName":"b-merged2","state":"MERGED"},
 {"headRefName":"b-merged3","state":"MERGED"},{"headRefName":"b-merged4","state":"MERGED"},
 {"headRefName":"b-merged5","state":"MERGED"},{"headRefName":"b-merged6","state":"MERGED"},
 {"headRefName":"b-merged7","state":"MERGED"},{"headRefName":"b-open","state":"MERGED"},
 {"headRefName":"b-open","state":"OPEN"},{"headRefName":"b-closed","state":"CLOSED"},
 {"headRefName":"b-merged8","state":"MERGED"},{"headRefName":"b-merged9","state":"MERGED"},{"headRefName":"b-closed2","state":"CLOSED"},{"headRefName":"b-open2","state":"OPEN"},{"headRefName":"b-merged10","state":"MERGED"},
 {"headRefName":"gone","state":"MERGED"},{"headRefName":"b-renamed","state":"OPEN"}]
JSON
# An OPEN PR whose head is the prhead commit. gh gives headRefOid.
jq --arg o "$(g -C "$work/clone" rev-parse prhead)" --arg q "$(g -C "$work/clone" rev-parse squash)" \
  '. + [{number: 7, headRefName: "prhead", state: "OPEN", headRefOid: $o}, {number: 6, headRefName: "squash", state: "MERGED", headRefOid: $q}]' \
  "$FIX/prs.json" > "$FIX/prs.tmp" && mv "$FIX/prs.tmp" "$FIX/prs.json"

# Every agent sent worker_done except waitnodone, donemerged and idledone.
# donefailed's has outcome failed. Bodies are the real shape. Newest first.
long="Should I take lane 280 now, or wait for the reviewer of PR 700 to finish first? It holds the same file."
awk '$1 !~ /^(waitnodone|donemerged|idledone)$/ {print $1}' "$work/expect" | jq -R . | jq -s --arg long "$long" '{result: {messages: (
  [{type: "question", from_handle: "term_askafter", subject: "q", body: "Did you see my review?", payload: null},
   {type: "question", from_handle: "term_waitnodone", subject: "q", body: $long, payload: null},
   {type: "escalation", from_handle: "term_waitopen", subject: "Worker stopped without reporting", body: "x",
    payload: "{\"dispatchId\":\"ctx_open\",\"stopReason\":\"finished\"}"},
   {type: "status", from_handle: "term_waitopen", subject: "ready for review: PR 661", body: "x", payload: null},
   {type: "status", from_handle: "term_nudge", subject: "ready for review: PR 9", body: "x", payload: null},
   {type: "status", from_handle: "term_waitpr", subject: "ready for review: PR 8", body: "x", payload: null},
   {type: "question", from_handle: "term_twowait", subject: "q", body: "Which lane?", payload: null},
   {type: "question", from_handle: "term_waitnodone", subject: "q", body: "old ask", payload: null}]
  + [.[] | {type: "worker_done", from_handle: "term_\(.)", subject: "done",
    payload: (if . == "donefailed" then "{\"dispatchId\":\"ctx_df\",\"outcome\":\"failed\"}" else null end),
    body: ({kindreport: "kind: report. I read the bot transcripts and the Orca code (read only), and wrote a report.",
      kindreview: "kind: review. I reviewed PR 825 at 2365483 and posted a comment review.",
      kindprdet: "kind: pr. I opened PR 900: scripts/peer_ties.py counts each peer'"'"'s partner ties.",
      kindprmerged: "kind: pr. I opened PR 5 and it merged."}[.] // "done")}])}}' > "$FIX/inbox.json"
# Newest first: waitopen holds an open dispatch over an older finished one.
cat > "$FIX/wl1.json" <<'JSON'
{"result": {"scope": {"source": "all"}, "page": {"hasMore": true, "nextCursor": "c2"}, "workers": [
 {"dispatchId": "ctx_nudge", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_nudge",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/nudge"}}},
 {"dispatchId": "ctx_waitpr", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_waitpr",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/waitpr"}}},
 {"dispatchId": "ctx_two1", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_twowait",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/twowait"}}},
 {"dispatchId": "ctx_two2", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_twowait",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/twowait"}}},
 {"dispatchId": "ctx_open", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_waitopen",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/waitopen"}}},
 {"dispatchId": "ctx_backdsp", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_backdsp",
  "projection": {"outcome": "in_progress", "workspace": {"id": "repo::WS/backdsp"}}},
 {"dispatchId": "ctx_heldm", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_held",
  "projection": {"outcome": "succeeded", "workspace": {"id": "repo::WS/merged"}}},
 {"dispatchId": "ctx_heldp", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_held",
  "projection": {"outcome": "succeeded", "workspace": {"id": "repo::WS/prhead"}}},
 {"dispatchId": "ctx_cancel", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_canceled",
  "projection": {"outcome": "succeeded", "workspace": {"id": "repo::WS/canceled"}}},
 {"dispatchId": "ctx_noagent", "dispatchStatus": "dispatched", "workerState": "ready", "agentTerminalHandle": "term_gone",
  "resource": {"worktreeId": "repo::WS/noagent"}, "projection": {"outcome": "in_progress"}},
 {"dispatchId": "ctx_old", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_waitopen",
  "projection": {"outcome": "succeeded", "workspace": {"id": "repo::WS/waitopen"}}},
 {"dispatchId": "ctx_fail", "dispatchStatus": "failed", "workerState": "failed", "agentTerminalHandle": "term_waitnodone",
  "projection": {"outcome": "failed"}}]}}
JSON
cat > "$FIX/wl2.json" <<'JSON'
{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": [
 {"dispatchId": "ctx_idle", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_idledone",
  "projection": {"outcome": "succeeded"}},
 {"dispatchId": "ctx_aa", "dispatchStatus": "completed", "workerState": "succeeded", "agentTerminalHandle": "term_askafter",
  "projection": {"outcome": "succeeded"}}]}}
JSON
sed -i.bak "s|WS/|$work/ws/|" "$FIX/wl1.json"
printf '%s\n' "WAITING askafter ctx_aa Did you see my review?" "WAITING backdsp ctx_backdsp -" "WAITING blocked - -" "WAITING donefailed - -" "WAITING donemerged - -" "WAITING noagent ctx_noagent -" "WAITING twowait ctx_two1 Which lane?" "WAITING waitnodone ctx_fail ${long:0:80}" "WAITING waitopen ctx_open ready for review: PR 661" "WAITING waitpr ctx_waitpr ready for review: PR 8" > "$work/expect-waiting"
echo "NUDGE: nudge ctx_nudge PR 9 merged" > "$work/expect-nudge"
# RETIRE with an empty ledger: every Done workspace where every guard holds.
# grill-x (a grill), kindreport (a CLOSED PR only) and kindreview (an OPEN PR)
# never retire, though their terminals close.
jq -n '{result: {items: [{number: 90, status: "canceled", links: [{kind: "dispatch", ref: "ctx_cancel"}]},
  {number: 91, status: "canceled", links: [{kind: "dispatch", ref: "ctx_gone"}]}]}}' > "$FIX/items-canceled.json"
printf '%s\n' canceled claude detached held kindprmerged livehead merged nolive nopr ownstale prhead prold prpast reback setuplink squash > "$work/expect-retire0"
# The ledger seed: 10 fields, time in Eastern with its offset. Only an `ok` line
# of this project (ws, the root folder name) counts. prhead: retired 8 days ago,
# so REMOVE. merged has an old 7-field line, nopr a dry-run retire and squash a
# retire of another project: none of them counts.
ago() { python3 -c 'import sys, datetime as d; print((d.datetime.now(d.timezone.utc) - d.timedelta(days=float(sys.argv[1]))).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"))' "$1"; }
lg() { printf '%s\tdaily\t%s\t%s\tx\t-\t%s\t%s\t%s\t%s\n' "$(ago "$1")" "$2" "$3" "$4" "${5:-alpha}" "$6" "$7"; }
{ lg 8 prhead retire ok alpha done retired; lg 2 held retire ok alpha done retired; lg 9 backagain retire ok alpha done retired
  lg 3 backdsp retire ok alpha done retired; lg 9 reback retire ok alpha done retired; lg 1 reback back ok alpha retired in-progress
  lg 8 agedkeep retire ok alpha done retired; lg 10 nopr retire dry-run alpha done retired; lg 9 squash retire ok other done retired
  printf '%s\tmanual\tmerged\tremove\tdetached\t-\tok\n' "$(ago 9)"; } > "$work/ledger-seed"
grep -vxE 'prhead|held' "$work/expect-retire0" > "$work/expect-retire"
echo held > "$work/expect-hold"; echo prhead > "$work/expect-remove"; printf '%s\n' backagain backdsp > "$work/expect-back"

cases() { # script -> prints FAIL lines, returns 1 on any failure
  local script=$1 fail=0 name want got l
  # Each run starts from the ledger seed, so an --apply run does not move the next.
  cl() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; bash "$script" "$@"; }
  rm -f "$CLOSE_LOG"
  out=$(cl 2>&1)
  [ -e "$CLOSE_LOG" ] && { echo "FAIL dry run closed a workspace"; fail=1; }
  while read -r name want _; do
    got=$(awk -v n="$name" '$2 == n && $1 ~ /^(CLOSE|KEEP)$/ {print $1}' <<<"$out")
    [ "$got" = "$want" ] || { echo "FAIL $name: $got, want $want"; fail=1; }
  done < "$work/expect"
  grep -q '^NOTE' <<<"$out" && { echo "FAIL NOTE line without --run-scoped"; fail=1; }
  for l in retire hold remove back; do
    got=$(awk -v v="$(tr a-z A-Z <<<"$l")" '$1 == v {print $2}' <<<"$out" | sort)
    [ "$got" = "$(sort "$work/expect-$l")" ] || { echo "FAIL $l lines:" $got; fail=1; }
  done
  # The owner-asked path: worker-list scoped to one Run, with --run-scoped.
  sout=$(WL_SCOPE=bound cl --run-scoped 2>&1)
  [ -e "$CLOSE_LOG" ] && { echo "FAIL run-scoped dry run closed a workspace"; fail=1; }
  grep -q '^NOTE worker-list is scoped to one Run (--run-scoped): the waits guard was not checked' <<<"$sout" || { echo "FAIL run-scoped NOTE line missing"; fail=1; }
  # A Run-scoped worker list cannot prove a worker finished: nothing retires or goes.
  grep -Eq '^(RETIRE|REMOVE) ' <<<"$sout" && { echo "FAIL run-scoped run retires or removes"; fail=1; }
  while read -r name _ want; do
    got=$(awk -v n="$name" '$2 == n && $1 ~ /^(CLOSE|KEEP)$/ {print $1}' <<<"$sout")
    [ "$got" = "$want" ] || { echo "FAIL run-scoped $name: $got, want $want"; fail=1; }
  done < "$work/expect"
  WL_SCOPE=bound cl --apply --run-scoped > /dev/null 2>&1
  want=$(awk '$3 == "CLOSE" {print "path:'"$work/ws/"'" $1}' "$work/expect" | sort)
  got=$(sort "$CLOSE_LOG" 2>/dev/null)
  [ "$got" = "$want" ] || { echo "FAIL run-scoped --apply closed the wrong set"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG"
  [ "$(grep '^WAITING' <<<"$out")" = "$(cat "$work/expect-waiting")" ] || { echo "FAIL WAITING lines:"; grep '^WAITING' <<<"$out"; fail=1; }
  [ "$(grep '^NUDGE:' <<<"$out")" = "$(cat "$work/expect-nudge")" ] || { echo "FAIL NUDGE lines:"; grep '^NUDGE:' <<<"$out"; fail=1; }
  cl --apply > /dev/null 2>&1
  want=$(awk '$2 == "CLOSE" {print "path:'"$work/ws/"'" $1}' "$work/expect" | sort)
  got=$(sort "$CLOSE_LOG" 2>/dev/null)
  [ "$got" = "$want" ] || { echo "FAIL --apply closed the wrong set"; fail=1; }
  # status-sync.sh gets each closed and each BACK workspace. Of those, notdone
  # becomes completed and the BACK ones in-progress; the others are completed already.
  [ "$(sort -u "$SET_LOG" 2>/dev/null)" = "$(printf 'path:%s\n' "$work/ws/backagain" "$work/ws/backdsp" "$work/ws/notdone")" ] && [ ! -e "$ITEM_LOG" ] || { echo "FAIL --apply set the status of the wrong set:" $(cat "$SET_LOG" 2>/dev/null); fail=1; }
  # One ledger line per move: done -> retired, retired -> in-progress.
  got=$(awk -F'\t' 'NR > 10 && $7 == "ok" && $4 != "close-terminal" && $4 != "set-status" {print $3, $4, $9, $10}' "$CLEANUP_LEDGER" | sort)
  want=$( { sed 's/$/ retire done retired/' "$work/expect-retire"; sed 's/$/ back retired in-progress/' "$work/expect-back"; } | sort)
  [ "$got" = "$want" ] || { echo "FAIL --apply ledger moves:"; diff <(echo "$want") <(echo "$got"); fail=1; }
  # Another status-sync.sh run holds its lock (#354): set-status is busy, and the run has no failure.
  rm -f "$CLOSE_LOG" "$SET_LOG"; mkdir -p "$BOT_HOME/locks"
  ln -sfn "$$ $(LC_ALL=C TZ=UTC0 ps -o lstart= -p $$)" "$BOT_HOME/locks/status-sync-alpha"
  bout=$(cl --apply 2>&1); brc=$?; rm -f "$BOT_HOME/locks/status-sync-alpha"
  [ "$brc" = 0 ] && grep -q '^DONE .*, 0 failed' <<<"$bout" && [ ! -e "$SET_LOG" ] \
    && grep -q $'\tset-status\t\t[^\t]*\tbusy\t' "$CLEANUP_LEDGER" || { echo "FAIL a busy status-sync.sh: exit $brc, $(grep '^DONE' <<<"$bout")"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG" "$RM_LOG"
  # REMOVE: only a workspace Retired for RETIRE_HOLD_DAYS (7) or more, with
  # every guard true now. Its terminals close first, then it is removed.
  cl --apply --remove > /dev/null 2>&1
  [ "$(sort "$RM_LOG" 2>/dev/null)" = "$(sed "s|^|path:$work/ws/|" "$work/expect-remove" | sort)" ] || { echo "FAIL --remove removed the wrong set:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
  grep -q $'\tprhead\tremove\t.*\tok\talpha\tretired\tremoved$' "$CLEANUP_LEDGER" || { echo "FAIL ledger retired -> removed line"; fail=1; }
  rm -f "$RM_LOG"
  # A hold of 1 day: held (2 days) goes too.
  RETIRE_HOLD_DAYS=1 cl --apply --remove > /dev/null 2>&1
  [ "$(sort "$RM_LOG" 2>/dev/null)" = "$(printf 'path:%s\n' "$work/ws/held" "$work/ws/prhead")" ] || { echo "FAIL RETIRE_HOLD_DAYS=1 removed:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
  rm -f "$RM_LOG"
  cl --remove > /dev/null 2>&1 && { echo "FAIL --remove ran without --apply"; fail=1; }
  [ -e "$RM_LOG" ] && { echo "FAIL a dry run removed a workspace"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG"
  # Every close fails: only the BACK names go to status-sync.sh, and only
  # nolive (no live terminal, so no close) retires.
  CLOSE_FAIL=1 cl --apply > /dev/null 2>&1
  [ "$(sort -u "$SET_LOG" 2>/dev/null)" = "$(printf 'path:%s\n' "$work/ws/backagain" "$work/ws/backdsp")" ] || { echo "FAIL --apply with no close set:" $(cat "$SET_LOG" 2>/dev/null); fail=1; }
  [ "$(awk -F'\t' 'NR > 10 && $4 == "retire" && $7 == "ok" {print $3}' "$CLEANUP_LEDGER")" = nolive ] || { echo "FAIL a failed close retired"; fail=1; }
  rm -f "$SET_LOG"
  # A failed terminal close: that workspace is not removed.
  CLOSE_FAIL=1 cl --apply --remove > /dev/null 2>&1
  [ -e "$RM_LOG" ] && { echo "FAIL --remove ran after a failed close:"; cat "$RM_LOG"; fail=1; }
  rm -f "$RM_LOG" "$SET_LOG"
  if out=$(PS=ps-truncated.json cl --apply 2>&1) || [ -e "$CLOSE_LOG" ] || grep -q '^CLOSE' <<<"$out"; then
    echo "FAIL truncated ps output did not stop the run"; fail=1
  fi
  rm -f "$CLOSE_LOG"
  if out=$(WL_SCOPE=bound cl --apply 2>&1) || [ -e "$CLOSE_LOG" ] || grep -q '^CLOSE' <<<"$out"; then
    echo "FAIL a worker list scoped to one Run did not stop the run"; fail=1
  fi
  # Projects (#244): two projects need a name, --project beta reads only beta, --all-projects runs both.
  PROJECTS_JSON=$work/projects.json cl > /dev/null 2>&1 && { echo "FAIL ran with two projects and no --project"; fail=1; }
  : > "$GH_LOG"; sout=$(PROJECTS_JSON=$work/projects.json cl --project beta 2>&1)
  grep -qx 'TOTAL 0 CLOSE, 0 KEEP, dry run' <<<"$sout" || { echo "FAIL --project beta TOTAL: $(grep '^TOTAL' <<<"$sout")"; fail=1; }
  grep -q 'o/alpha' "$GH_LOG" && { echo "FAIL --project beta read alpha's repo"; fail=1; }
  grep -q -- '-R o/beta' "$GH_LOG" || { echo "FAIL --project beta did not read beta's repo"; fail=1; }
  sout=$(PROJECTS_JSON=$work/projects.json cl --all-projects 2>&1)
  [ "$(grep '^PROJECT ' <<<"$sout" | tr '\n' ' ')" = "PROJECT alpha PROJECT beta " ] || { echo "FAIL --all-projects PROJECT lines"; fail=1; }
  [ "$(grep -c '^TOTAL ' <<<"$sout")" = 2 ] && grep -q '^CLOSE ' <<<"$sout" || { echo "FAIL --all-projects did not run alpha and beta"; fail=1; }
  PROJECTS_JSON=$work/projects.json cl --all-projects --project beta > /dev/null 2>&1 && { echo "FAIL --all-projects with --project ran"; fail=1; }
  # One failed project fails the --all-projects run, and the other project still runs.
  jq 'del(.projects.beta.git_dir)' "$work/projects.json" > "$work/betabad.json"
  sout=$(PROJECTS_JSON=$work/betabad.json cl --all-projects 2>&1) && { echo "FAIL --all-projects exits 0 when beta fails"; fail=1; }
  grep -q '^TOTAL ' <<<"$sout" || { echo "FAIL --all-projects did not run alpha when beta fails"; fail=1; }
  # The daily run may act by rule, but --run-scoped needs the owner in chat.
  if CLEANUP_KIND=daily WL_SCOPE=bound cl --run-scoped > /dev/null 2>&1; then
    echo "FAIL CLEANUP_KIND=daily did not refuse --run-scoped"; fail=1
  fi
  # An open item (#317): a workspace that an In progress or Needs you item of
  # any bot links by a dispatch (its first or its latest) never retires or
  # goes. It gets a KEEP line with the item number. Another status does not hold.
  jq -n '{result: {items: [{number: 7, status: "in_progress", links: [{kind: "dispatch", ref: "ctx_x", latest: "ctx_heldm"}]}]}}' > "$FIX/items-open-Other Bot.json"
  jq -n '{result: {items: [{number: 5, status: "needs_you", links: [{kind: "dispatch", ref: "ctx_heldp"}]},
    {number: 6, status: "needs_you", links: [{kind: "pr", ref: "ctx_heldm"}]}]}}' > "$FIX/items-open-Test Bot.json"
  rm -f "$RM_LOG"; out=$(cl --apply --remove 2>&1)
  grep -qx 'KEEP merged (item 7 of Other Bot In progress, no retire)' <<<"$out" || { echo "FAIL no KEEP line for merged under item 7"; fail=1; }
  grep -qx 'KEEP prhead (item 5 of Test Bot Needs you, no retire)' <<<"$out" || { echo "FAIL no KEEP line for prhead under item 5"; fail=1; }
  grep -Eq '^(RETIRE|HOLD|REMOVE) (merged|prhead) ' <<<"$out" && { echo "FAIL a workspace under an open item retires or goes"; fail=1; }
  [ -e "$RM_LOG" ] && { echo "FAIL --remove removed under an open item:"; cat "$RM_LOG"; fail=1; }
  awk -F'\t' 'NR > 10 && $4 == "retire" && $7 == "ok" {print $3}' "$CLEANUP_LEDGER" | grep -qx merged && { echo "FAIL merged retired under item 7"; fail=1; }
  # A failed item read stops the run before any move.
  rm -f "$CLOSE_LOG"
  out=$(ITEMS_FAIL=1 cl --apply --remove 2>&1) && { echo "FAIL a failed item read did not stop the run"; fail=1; }
  # The daily log must say why: one ERROR line with the bot and the orca error.
  grep -q '^ERROR orca bot item list --bot Other Bot .* failed, so nothing retires or is removed: .*orca runtime not reachable' <<<"$out" || { echo "FAIL no ERROR line for a failed item read:"; tail -3 <<<"$out"; fail=1; }
  [ -e "$CLOSE_LOG" ] || [ -e "$RM_LOG" ] && { echo "FAIL a failed item read closed or removed"; fail=1; }
  # A failed bot list stops the run the same way, before any close or remove.
  rm -f "$CLOSE_LOG" "$RM_LOG"
  out=$(BOTS_FAIL=1 cl --apply --remove 2>&1) && { echo "FAIL a failed bot list did not stop the run"; fail=1; }
  grep -q '^ERROR orca bot list --json failed, so nothing retires or is removed: .*bot list down' <<<"$out" || { echo "FAIL no ERROR line for a failed bot list"; fail=1; }
  [ -e "$CLOSE_LOG" ] || [ -e "$RM_LOG" ] && { echo "FAIL a failed bot list closed or removed"; fail=1; }
  rm -f "$FIX/items-open-"*.json "$CLOSE_LOG" "$RM_LOG" "$SET_LOG"
  return $fail
}

fail=0
if cases "$dir/cleanup.sh"; then echo "ok cases pass"; else fail=1; fi
total="TOTAL $(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ') CLOSE, $(awk '$2 == "KEEP"' "$work/expect" | wc -l | tr -d ' ') KEEP, dry run"
out=$(bash "$dir/cleanup.sh")
grep -qx "$total" <<<"$out" || { echo "FAIL total line, want $total"; fail=1; }
# Live terminals over every ps row: 1 per workspace row, 2 for working,
# 0 for nolive, 3 outside the root.
rows=$(awk '$1 != "nops"' "$work/expect" | wc -l | tr -d ' ')
live="LIVE $((rows - 1 + 1 + 3)) live terminals in $rows workspaces (all of orca worktree ps)"
grep -qx "$live" <<<"$out" && echo "ok $live" || { echo "FAIL live line, want $live"; fail=1; }
# The ledger: one line per workspace verdict and per REMOVE line, 7 fields,
# appended, never rewritten. A bad CLEANUP_KIND stops the run.
rm -f "$CLEANUP_LEDGER"; bash "$dir/cleanup.sh" > /dev/null 2>&1; cp "$CLEANUP_LEDGER" "$work/ledger1"
CLEANUP_KIND=load bash "$dir/cleanup.sh" > /dev/null 2>&1
want=$(( $(wc -l < "$work/expect") + $(wc -l < "$work/expect-retire0") ))
if [ "$(wc -l < "$work/ledger1" | tr -d ' ')" = "$want" ] && [ "$(head -n "$want" "$CLEANUP_LEDGER")" = "$(cat "$work/ledger1")" ] \
  && [ "$(wc -l < "$CLEANUP_LEDGER" | tr -d ' ')" = $((want * 2)) ] && awk -F'\t' 'NF != 10 {exit 1}' "$CLEANUP_LEDGER" \
  && grep -q $'\tmanual\ttracked\tkeep\t1 tracked-file changes\t-\t-\talpha\t-\t-$' "$work/ledger1" \
  && grep -q $'\tload\tnolive\tretire\tdetached\t-\tdry-run\talpha\tdone\tretired$' "$CLEANUP_LEDGER" \
  && ! CLEANUP_KIND=x bash "$dir/cleanup.sh" > /dev/null 2>&1; then
  echo "ok ledger: $want lines per dry run, appended"
else echo "FAIL ledger"; fail=1; fi
# A remove line in the ledger has the HEAD sha of the workspace, read before
# the rm (the fake rm moves the folder away, as the real one deletes it).
cp "$work/ledger-seed" "$CLEANUP_LEDGER"; RM_MOVE=1 bash "$dir/cleanup.sh" --apply --remove > /dev/null 2>&1
for d in "$work/ws/"*.rm; do mv "$d" "${d%.rm}"; done; rm -f "$RM_LOG" "$CLOSE_LOG" "$SET_LOG"
grep -q $'\tprhead\tremove\tdetached, held 8d\t'"$(g -C "$work/ws/prhead" rev-parse --short HEAD)"$'\tok\talpha\tretired\tremoved$' "$CLEANUP_LEDGER" \
  && echo "ok ledger remove line has the HEAD sha" || { echo "FAIL ledger remove line sha:"; grep $'\tremove\t' "$CLEANUP_LEDGER" | head -3; fail=1; }
rm -f "$CLEANUP_LEDGER"
# REASON lines count the KEEP lines by reason, with the leading number dropped.
keep=$(awk '$2 == "KEEP"' "$work/expect" | wc -l | tr -d ' ')
if [ "$(awk '/^REASON/ {s += $2} END {print s + 0}' <<<"$out")" = "$keep" ] && grep -qx 'REASON 1 tracked-file changes' <<<"$out"; then
  echo "ok REASON lines add up to $keep KEEP"
else echo "FAIL REASON lines:"; grep '^REASON' <<<"$out"; fail=1; fi
# --apply in the background, as the skill runs it: the log ends with DONE.
rm -f "$CLEANUP_LEDGER"
bash "$dir/cleanup.sh" --apply > "$work/apply.log" 2>&1 &
wait $!
done_line="DONE $(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ') closed, 0 failed, $(wc -l < "$work/expect-retire0" | tr -d ' ') retired"
[ "$(grep -c $'\tclose-terminal\t[^\t]*\t[^\t]*\tok\t' "$CLEANUP_LEDGER")" = "$(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ')" ] || { echo "FAIL ledger close-terminal lines after --apply"; fail=1; }
[ "$(tail -1 "$work/apply.log")" = "$done_line" ] && echo "ok background apply log ends: $done_line" || { echo "FAIL apply log last line: $(tail -1 "$work/apply.log")"; fail=1; }
rm -f "$CLOSE_LOG"
# load.sh: live terminals under the project roots. alpha's root holds 20, beta's 19, a row outside
# both 5. --all-projects sums 39, --project alpha 20. live_terminal_max (40) is the default limit.
jq -n --arg w "$work" '{result: {truncated: false, worktrees: [{path: "\($w)/ws/a", liveTerminalCount: 20},
  {path: "\($w)/beta/b", liveTerminalCount: 19}, {path: "\($w)/other/c", liveTerminalCount: 5}]}}' > "$FIX/load.json"
jq '.result.truncated = true' "$FIX/load.json" > "$FIX/load-truncated.json"
load() { PROJECTS_JSON=$work/projects.json PS=$1 LIVE_MAX=$2 bash "$dir/load.sh" "${@:3}" 2>/dev/null; }
out=$(load load.json 40 --all-projects) && { echo "FAIL load.sh below LIVE_MAX exits 0"; fail=1; } || echo "ok load.sh 39 below 40 exits 1"
[ "$(load load.json 39 --all-projects)" = 39 ] && echo "ok load.sh 39 at 39 prints 39" || { echo "FAIL load.sh at LIVE_MAX"; fail=1; }
[ "$(load load.json 38 --all-projects)" = 39 ] && echo "ok load.sh 39 above 38 prints 39" || { echo "FAIL load.sh above LIVE_MAX"; fail=1; }
[ "$(load load.json 1 --project alpha)" = 20 ] && echo "ok load.sh --project alpha counts only alpha's root" || { echo "FAIL load.sh --project alpha"; fail=1; }
[ "$(load load.json 1 --project beta)" = 19 ] && echo "ok load.sh --project beta counts only beta's root" || { echo "FAIL load.sh --project beta"; fail=1; }
load load.json 1 > /dev/null && { echo "FAIL load.sh with two projects and no --project exits 0"; fail=1; } || echo "ok load.sh needs a project"
load load-truncated.json 1 --all-projects > /dev/null && { echo "FAIL load.sh truncated exits 0"; fail=1; } || echo "ok load.sh truncated exits 1"
sed 's/^ *"live_terminal_max": 40,/"live_terminal_max": 39,/; s/{"live_terminal_max": 40,/{"live_terminal_max": 39,/' "$work/projects.json" > "$work/max39.json"
[ "$(PROJECTS_JSON=$work/max39.json PS=load.json bash "$dir/load.sh" --all-projects 2>/dev/null)" = 39 ] \
  && ! PS=load.json PROJECTS_JSON=$work/projects.json bash "$dir/load.sh" --all-projects > /dev/null 2>&1 \
  && echo "ok load.sh reads live_terminal_max when LIVE_MAX is unset" || { echo "FAIL load.sh live_terminal_max"; fail=1; }
# A workspace whose terminal close_done.py closed has no agent row. It retires like one whose agents are
# all done, and keeps the worker_done kind: a `kind: pr` with no MERGED PR stays.
jq '(.result.worktrees[] | select(.path | endswith("/nopr") or endswith("/detached"))) |= (.agents = [] | .liveTerminalCount = 0)' "$FIX/ps.json" > "$FIX/ps-closed.json"
closedrun() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; PS=ps-closed.json bash "$dir/cleanup.sh" 2>/dev/null | awk '$1 == "RETIRE" && ($2 == "nopr" || $2 == "detached") {print $2}' | sort | tr '\n' ' '; }
mkdir -p "$BOT_HOME/logs"; rm -f "$BOT_HOME/logs/closed.tsv"
[ "$(closedrun)" = "detached " ] && echo "ok no closed list: no agent row retires no branch with no PR" || { echo "FAIL no closed list: $(closedrun)"; fail=1; }
printf '%s\treport\n%s\tpr\n' "$work/ws/nopr" "$work/ws/detached" > "$BOT_HOME/logs/closed.tsv"
[ "$(closedrun)" = "nopr " ] && echo "ok closed report retires, closed kind pr with no MERGED PR stays" || { echo "FAIL closed list: $(closedrun)"; fail=1; }
# A line there says nothing about a workspace that still has an agent row: its agent state and kind count.
verdict() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; bash "$dir/cleanup.sh" 2>/dev/null | awk -v n="$1" '$2 == n && $1 ~ /^(CLOSE|KEEP)$/ {print $1}'; }
printf '%s\treport\n' "$work/ws/nopridle" > "$BOT_HOME/logs/closed.tsv"
[ "$(verdict nopridle)" = KEEP ] && echo "ok closed list: an idle agent row still holds its workspace" || { echo "FAIL closed list hides an idle agent: $(verdict nopridle)"; fail=1; }
printf '%s\tpr\n' "$work/ws/detached" > "$BOT_HOME/logs/closed.tsv"
[ "$(verdict detached)" = CLOSE ] && echo "ok closed list: its kind does not replace that of a live agent row" || { echo "FAIL closed list kind on an agent row: $(verdict detached)"; fail=1; }
rm -f "$BOT_HOME/logs/closed.tsv"

# Standalone mode: no projects.json, no gh remote, plain folders and local-only git repos.
sa_work="$work/standalone"
sa_bin="$work/bin-sa"
sa_home="$work/home-sa"
sa_fix="$work/fix-sa"
mkdir -p "$sa_work/root" "$sa_work/other" "$sa_bin" "$sa_home" "$sa_fix"
printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$REAL_GIT" > "$sa_bin/git"
printf '#!/usr/bin/env bash\necho "FAIL gh called in standalone mode: $*" >> "%s/sa-gh.log"\nexit 127\n' "$work" > "$sa_bin/gh"
chmod +x "$sa_bin/git" "$sa_bin/gh"

# Plain folders under $sa_work/root (no .git anywhere).
for n in folder-done folder-report folder-working folder-wait folder-manual folder-idle folder-main folder-bot folder-held; do
  mkdir -p "$sa_work/root/$n"
done
# Local-only git repos (no remote): clean, dirty, untracked, detached, held.
for n in gitlocal-clean gitlocal-dirty gitlocal-untracked gitlocal-detached gitlocal-held; do
  g init -q "$sa_work/root/$n"
  g -C "$sa_work/root/$n" commit -q --allow-empty -m init
done
echo "changed" > "$sa_work/root/gitlocal-dirty/a.txt"
g -C "$sa_work/root/gitlocal-dirty" add a.txt
g -C "$sa_work/root/gitlocal-dirty" commit -q -m add
echo "edited" > "$sa_work/root/gitlocal-dirty/a.txt"
echo "note" > "$sa_work/root/gitlocal-untracked/note.txt"
g -C "$sa_work/root/gitlocal-detached" checkout -q --detach HEAD
# A single plain-folder workspace in another parent directory.
mkdir -p "$sa_work/other/single-ws"

jq -n --arg r "$sa_work/root" --arg o "$sa_work/other/single-ws" '{result: {truncated: false, worktrees: [
  {path: "\($r)/folder-done", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_fd", state: "done", children: []}]},
  {path: "\($r)/folder-report", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fr", state: "done", children: []}]},
  {path: "\($r)/folder-working", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fw", state: "working", children: []}]},
  {path: "\($r)/folder-wait", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_fwa", state: "done", children: []}]},
  {path: "\($r)/folder-manual", botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: []},
  {path: "\($r)/folder-idle", botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fi", state: "idle", children: []}]},
  {path: "\($r)/folder-main", botHome: false, isMainWorktree: true, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fm", state: "done", children: []}]},
  {path: "\($r)/folder-bot", botHome: true, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_fb", state: "done", children: []}]},
  {path: "\($r)/folder-held", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_fh", state: "done", children: []}]},
  {path: "\($r)/gitlocal-clean", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gc", state: "done", children: []}]},
  {path: "\($r)/gitlocal-dirty", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gd", state: "done", children: []}]},
  {path: "\($r)/gitlocal-untracked", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gu", state: "done", children: []}]},
  {path: "\($r)/gitlocal-detached", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_gdet", state: "done", children: []}]},
  {path: "\($r)/gitlocal-held", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_gh", state: "done", children: []}]},
  {path: $o, botHome: false, isMainWorktree: false, workspaceStatus: "-", liveTerminalCount: 1,
   agents: [{address: "term_single", state: "done", children: []}]}
]}}' > "$sa_fix/ps.json"

jq -n --arg r "$sa_work/root" --arg o "$sa_work/other/single-ws" '{result: {scope: {source: "all"}, page: {hasMore: false, nextCursor: null}, workers: [
  {dispatchId: "ctx_fwa", dispatchStatus: "dispatched", workerState: "ready", agentTerminalHandle: "term_fwa",
   projection: {outcome: "in_progress", workspace: {id: ("folder::" + $r + "/folder-wait")}}},
  {dispatchId: "ctx_fh", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_fh",
   projection: {outcome: "succeeded", workspace: {id: ("folder::" + $r + "/folder-held")}}},
  {dispatchId: "ctx_gh", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_gh",
   projection: {outcome: "succeeded", workspace: {id: ($r + "/gitlocal-held")}}},
  {dispatchId: "ctx_single", dispatchStatus: "completed", workerState: "succeeded", agentTerminalHandle: "term_single",
   projection: {outcome: "succeeded", workspace: {id: $o}}}
]}}' > "$sa_fix/wl1.json"

jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_fd", subject: "done", body: "finished notes", payload: null},
  {type: "worker_done", from_handle: "term_fr", subject: "done", body: "kind: report. done.", payload: null},
  {type: "worker_done", from_handle: "term_fi", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fm", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fb", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_fh", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gc", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gd", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gu", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gdet", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_gh", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_single", subject: "done", body: "done", payload: null}
]}}' > "$sa_fix/inbox.json"

jq -n '{result: {items: [{number: 11, status: "in_progress", links: [{kind: "dispatch", ref: "ctx_fh"}]}]}}' > "$sa_fix/items-open-Other Bot.json"
jq -n '{result: {items: [{number: 12, status: "needs_you", links: [{kind: "dispatch", ref: "ctx_gh"}]}]}}' > "$sa_fix/items-open-Test Bot.json"

run_sa() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$sa_fix" BOT_HOME="$sa_home" \
    CLEANUP_LEDGER="$sa_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$work/sa-gh.log" "$CLOSE_LOG" "$RM_LOG" "$SET_LOG" "$sa_home/ledger.tsv"
sa_out=$(run_sa --standalone --root "$sa_work/root" 2>&1) || { echo "FAIL standalone dry run exited $?: $sa_out"; fail=1; }
[ ! -e "$work/sa-gh.log" ] || { echo "FAIL gh was called in standalone mode"; fail=1; }
[ ! -e "$CLOSE_LOG" ] || { echo "FAIL standalone dry run closed a terminal"; fail=1; }

for want_line in \
  "CLOSE folder-done (folder)" \
  "CLOSE folder-report (kind report)" \
  "KEEP folder-working (agent working)" \
  "KEEP folder-wait (waits: open dispatch)" \
  "KEEP folder-manual (not every agent done)" \
  "KEEP folder-idle (not every agent done)" \
  "KEEP folder-main (bot home or main worktree)" \
  "KEEP folder-bot (bot home or main worktree)" \
  "KEEP folder-held (item 11 of Other Bot In progress, no retire)" \
  "CLOSE gitlocal-clean (no PR)" \
  "KEEP gitlocal-dirty (1 tracked-file changes)" \
  "KEEP gitlocal-untracked (1 untracked files)" \
  "CLOSE gitlocal-detached (detached)" \
  "KEEP gitlocal-held (item 12 of Test Bot Needs you, no retire)" \
  "RETIRE gitlocal-clean (no PR)"; do
  grep -qxF "$want_line" <<<"$sa_out" || { echo "FAIL standalone missing line: $want_line"; echo "$sa_out"; fail=1; }
done
grep -q 'single-ws' <<<"$sa_out" && { echo "FAIL --root scanned outside root"; fail=1; }
grep -Eq '^(RETIRE|HOLD|REMOVE) folder-' <<<"$sa_out" && { echo "FAIL plain folder retired or removed"; fail=1; }
grep -Eq '^(RETIRE|HOLD|REMOVE) (folder-held|gitlocal-held) ' <<<"$sa_out" && { echo "FAIL held item retired"; fail=1; }

# Standalone --apply --remove: closes finished terminals, never touches status-sync.sh or gh,
# never removes plain folders or held items.
rm -f "$CLOSE_LOG" "$RM_LOG" "$SET_LOG"
sa_apply=$(run_sa --standalone --root "$sa_work/root" --apply --remove 2>&1) || { echo "FAIL standalone apply exited $?: $sa_apply"; fail=1; }
[ ! -e "$SET_LOG" ] || { echo "FAIL standalone apply called status-sync"; fail=1; }
[ ! -e "$RM_LOG" ] || { echo "FAIL standalone apply removed plain folder or unheld fresh retire"; fail=1; }
want_sa_close=$(printf 'path:%s\n' \
  "$sa_work/root/folder-done" \
  "$sa_work/root/folder-report" \
  "$sa_work/root/gitlocal-clean" \
  "$sa_work/root/gitlocal-detached" | sort)
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_sa_close" ] || { echo "FAIL standalone apply closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -q $'\tstandalone\t-\t-\t' "$sa_home/ledger.tsv" || grep -q $'\tok\tstandalone\t' "$sa_home/ledger.tsv" || { echo "FAIL standalone ledger missing project=standalone"; fail=1; }

# Automatic fallback when projects.json is absent (no --standalone, no --project, no PROJECTS_JSON).
rm -f "$CLOSE_LOG"
fb_out=$(run_sa --apply 2>&1) || { echo "FAIL standalone fallback exited $?: $fb_out"; fail=1; }
grep -qx 'CLOSE single-ws (folder)' <<<"$fb_out" || { echo "FAIL fallback missed single-ws"; fail=1; }
grep -qx "path:$sa_work/other/single-ws" "$CLOSE_LOG" || { echo "FAIL fallback did not close single-ws"; fail=1; }

# Single plain folder passed directly as --root.
rm -f "$CLOSE_LOG"
single_out=$(run_sa --standalone --root "$sa_work/other/single-ws" --apply 2>&1) || { echo "FAIL single --root exited $?: $single_out"; fail=1; }
grep -qx 'TOTAL 1 CLOSE, 0 KEEP, closed' <<<"$single_out" || { echo "FAIL single --root TOTAL: $single_out"; fail=1; }
[ "$(cat "$CLOSE_LOG")" = "path:$sa_work/other/single-ws" ] || { echo "FAIL single --root closed wrong path"; fail=1; }

# Active-item read failure still aborts standalone cleanup before closing anything.
rm -f "$CLOSE_LOG"
ITEMS_FAIL=1 run_sa --standalone --root "$sa_work/root" --apply > /dev/null 2>&1 && { echo "FAIL standalone ITEMS_FAIL exited 0"; fail=1; }
[ ! -e "$CLOSE_LOG" ] || { echo "FAIL standalone ITEMS_FAIL closed a terminal"; fail=1; }

# Invalid flag combinations exit 2.
run_sa --standalone --project alpha > /dev/null 2>&1 && { echo "FAIL --standalone --project exited 0"; fail=1; }
run_sa --standalone --all-projects > /dev/null 2>&1 && { echo "FAIL --standalone --all-projects exited 0"; fail=1; }
run_sa --standalone --root "$sa_work/does-not-exist" > /dev/null 2>&1 && { echo "FAIL bad --root exited 0"; fail=1; }
[ $fail = 0 ] && echo "ok standalone cleanup cases pass"

# Regression tests: workspace folder names and --root paths containing spaces.
sp_work="$work/space cases"
sp_root="$sp_work/my root"
sp_home="$work/home-spaces"
sp_fix="$work/fix-spaces"
mkdir -p "$sp_root/my folder ws" "$sp_root/my" "$sp_home" "$sp_fix"
g init -q "$sp_work/repo"
g -C "$sp_work/repo" commit -q --allow-empty -m init
g -C "$sp_work/repo" worktree add -q --detach "$sp_root/my git ws" HEAD
sp_sha=$(g -C "$sp_root/my git ws" rev-parse --short HEAD)

jq -n --arg r "$sp_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/my folder ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_folder", state: "done", children: []}]},
  {path: "\($r)/my", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_sp_my", state: "working", children: []}]},
  {path: "\($r)/my git ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_git", state: "done", children: []}]}
]}}' > "$sp_fix/ps.json"
jq -n --arg r "$sp_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/my folder ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sp_folder", state: "done", children: []}]},
  {path: "\($r)/my", botHome: false, isMainWorktree: false, workspaceStatus: "in-progress", liveTerminalCount: 1,
   agents: [{address: "term_sp_my", state: "working", children: []}]}
]}}' > "$sp_fix/ps-noroot.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$sp_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_sp_folder", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_sp_git", subject: "done", body: "done", payload: null}
]}}' > "$sp_fix/inbox.json"

run_sp() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$sp_fix" BOT_HOME="$sp_home" \
    CLEANUP_LEDGER="$sp_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

# 1) Plain folder and git worktree with spaces under --root with spaces; sibling "my" stays untouched.
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
sp_dry=$(run_sp --standalone --root "$sp_root" 2>&1) || { echo "FAIL spaces dry run exited $?: $sp_dry"; fail=1; }
for want_line in \
  "CLOSE my folder ws (folder)" \
  "KEEP my (agent working)" \
  "CLOSE my git ws (detached)" \
  "RETIRE my git ws (detached)" \
  "REASON 1 agent working"; do
  grep -qxF "$want_line" <<<"$sp_dry" || { echo "FAIL spaces dry run missing line: $want_line"; echo "$sp_dry"; fail=1; }
done
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
sp_apply=$(run_sp --standalone --root "$sp_root" --apply 2>&1) || { echo "FAIL spaces --apply exited $?: $sp_apply"; fail=1; }
want_sp_close=$(printf 'path:%s\n' "$sp_root/my folder ws" "$sp_root/my git ws" | sort)
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_sp_close" ] || { echo "FAIL spaces --apply closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -qxF "path:$sp_root/my" "$CLOSE_LOG" 2>/dev/null && { echo "FAIL spaces --apply touched sibling my"; fail=1; }
grep -qxF "closed my folder ws" <<<"$sp_apply" || { echo "FAIL spaces --apply stdout missing closed my folder ws"; fail=1; }
grep -qxF "retired my git ws" <<<"$sp_apply" || { echo "FAIL spaces --apply stdout missing retired my git ws"; fail=1; }
grep -q $'\tmy folder ws\tclose-terminal\t\t-\tok\tstandalone\t-\t-$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my folder ws close-terminal"; cat "$sp_home/ledger.tsv"; fail=1; }
grep -q $'\tmy git ws\tretire\tdetached\t'"$sp_sha"$'\tok\tstandalone\tdone\tretired$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my git ws retire"; cat "$sp_home/ledger.tsv"; fail=1; }
grep -q $'\tmy\tclose-terminal\t' "$sp_home/ledger.tsv" && { echo "FAIL ledger recorded truncated close-terminal for my"; fail=1; }

# 2) Standalone without --root closes a workspace name with spaces using the exact path.
rm -f "$CLOSE_LOG" "$sp_home/ledger.tsv"
sp_noroot=$(PS=ps-noroot.json run_sp --standalone --apply 2>&1) || { echo "FAIL spaces without --root exited $?: $sp_noroot"; fail=1; }
[ "$(cat "$CLOSE_LOG" 2>/dev/null)" = "path:$sp_root/my folder ws" ] || { echo "FAIL spaces without --root closed wrong path:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
grep -qxF "closed my folder ws" <<<"$sp_noroot" || { echo "FAIL spaces without --root stdout missing closed my folder ws"; fail=1; }

# 3) --apply --remove on a git worktree with spaces in its name without word-splitting.
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
lg 8 "my git ws" retire ok standalone done retired > "$sp_home/ledger.tsv"
sp_rm=$(RM_MOVE=1 run_sp --standalone --root "$sp_root" --apply --remove 2>&1) || { echo "FAIL spaces --apply --remove exited $?: $sp_rm"; fail=1; }
[ "$(sort -u "$CLOSE_LOG" 2>/dev/null)" = "$want_sp_close" ] || { echo "FAIL spaces --remove closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }
[ "$(cat "$RM_LOG" 2>/dev/null)" = "path:$sp_root/my git ws" ] || { echo "FAIL spaces --remove removed wrong path:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
grep -qxF "removed my git ws" <<<"$sp_rm" || { echo "FAIL spaces --remove stdout missing removed my git ws"; fail=1; }
grep -q $'\tmy git ws\tremove\tdetached, held 8d\t'"$sp_sha"$'\tok\tstandalone\tretired\tremoved$' "$sp_home/ledger.tsv" || { echo "FAIL ledger missing full name my git ws remove"; cat "$sp_home/ledger.tsv"; fail=1; }

# Failed terminal close on a workspace with spaces must not retire it.
mv "$sp_root/my git ws.rm" "$sp_root/my git ws"
rm -f "$CLOSE_LOG" "$RM_LOG" "$sp_home/ledger.tsv"
CLOSE_FAIL=1 run_sp --standalone --root "$sp_root" --apply > /dev/null 2>&1 && { echo "FAIL CLOSE_FAIL spaces exited 0"; fail=1; }
grep -q $'\tmy git ws\tretire\t' "$sp_home/ledger.tsv" && { echo "FAIL CLOSE_FAIL retired my git ws"; fail=1; }
grep -q $'\tmy git ws\tclose-terminal\t\t'"$sp_sha"$'\tfailed\tstandalone\t-\t-$' "$sp_home/ledger.tsv" || { echo "FAIL CLOSE_FAIL ledger missing failed close for my git ws"; cat "$sp_home/ledger.tsv"; fail=1; }

[ $fail = 0 ] && echo "ok standalone workspace names with spaces pass"

# Regression tests: standalone --root nested workspaces, symlinked --root, and local-only repo REMOVE guard.
ns_work="$work/nested"
ns_root="$ns_work/real-root"
ns_sym="$ns_work/sym-root"
ns_home="$work/home-nested"
ns_fix="$work/fix-nested"
mkdir -p "$ns_root/sub/nested-ws" "$ns_root/sub/deep/deeper-ws" "$ns_root/sym-target-ws" \
  "$ns_work/real-root-sibling/outside-ws" "$ns_home" "$ns_fix"
ln -s "$ns_root" "$ns_sym"
ln -s "$ns_root/sym-target-ws" "$ns_work/sym-single"

jq -n --arg r "$ns_root" --arg sr "$ns_sym" --arg sib "$ns_work/real-root-sibling/outside-ws" '{result: {truncated: false, worktrees: [
  {path: "\($r)/sub/nested-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns1", state: "done", children: []}]},
  {path: "\($r)/sub/deep/deeper-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns2", state: "done", children: []}]},
  {path: "\($sr)/sym-target-ws", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_ns3", state: "done", children: []}]},
  {path: $sib, botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_sib", state: "done", children: []}]}
]}}' > "$ns_fix/ps.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$ns_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_ns1", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_ns2", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_ns3", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_sib", subject: "done", body: "done", payload: null}
]}}' > "$ns_fix/inbox.json"

run_ns() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$ns_fix" BOT_HOME="$ns_home" \
    CLEANUP_LEDGER="$ns_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_dry=$(run_ns --standalone --root "$ns_root" 2>&1) || { echo "FAIL nested --root exited $?: $ns_dry"; fail=1; }
for want_line in \
  "CLOSE nested-ws (folder)" \
  "CLOSE deeper-ws (folder)" \
  "CLOSE sym-target-ws (folder)" \
  "TOTAL 3 CLOSE, 0 KEEP, dry run"; do
  grep -qxF "$want_line" <<<"$ns_dry" || { echo "FAIL nested --root missing line: $want_line"; echo "$ns_dry"; fail=1; }
done
grep -qE 'outside-ws|\bsub\b' <<<"$ns_dry" && { echo "FAIL nested --root included outside or parent folder: $ns_dry"; fail=1; }

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_sym_apply=$(run_ns --standalone --root "$ns_sym" --apply 2>&1) || { echo "FAIL symlinked --root exited $?: $ns_sym_apply"; fail=1; }
want_ns_close=$(printf 'path:%s\n' "$ns_root/sub/nested-ws" "$ns_root/sub/deep/deeper-ws" "$ns_sym/sym-target-ws" | sort)
[ "$(sort "$CLOSE_LOG" 2>/dev/null)" = "$want_ns_close" ] || { echo "FAIL symlinked --root closed wrong set:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }

rm -f "$CLOSE_LOG" "$ns_home/ledger.tsv"
ns_single_sym=$(run_ns --standalone --root "$ns_work/sym-single" --apply 2>&1) || { echo "FAIL symlinked single --root exited $?: $ns_single_sym"; fail=1; }
[ "$(cat "$CLOSE_LOG" 2>/dev/null)" = "path:$ns_sym/sym-target-ws" ] || { echo "FAIL symlinked single --root closed wrong path:"; cat "$CLOSE_LOG" 2>/dev/null; fail=1; }

lg_work="$work/local-guard"
lg_root="$lg_work/root"
lg_home="$work/home-lg"
lg_fix="$work/fix-lg"
mkdir -p "$lg_root" "$lg_home" "$lg_fix"
g init -q "$lg_root/local-init-repo"
g -C "$lg_root/local-init-repo" commit -q --allow-empty -m init
g init -q "$lg_work/originless-parent"
g -C "$lg_work/originless-parent" commit -q --allow-empty -m init
g -C "$lg_work/originless-parent" worktree add -q --detach "$lg_root/local-linked-wt" HEAD

jq -n --arg r "$lg_root" '{result: {truncated: false, worktrees: [
  {path: "\($r)/local-init-repo", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_linit", state: "done", children: []}]},
  {path: "\($r)/local-linked-wt", botHome: false, isMainWorktree: false, workspaceStatus: "completed", liveTerminalCount: 1,
   agents: [{address: "term_llink", state: "done", children: []}]}
]}}' > "$lg_fix/ps.json"
echo '{"result": {"scope": {"source": "all"}, "page": {"hasMore": false, "nextCursor": null}, "workers": []}}' > "$lg_fix/wl1.json"
jq -n '{result: {messages: [
  {type: "worker_done", from_handle: "term_linit", subject: "done", body: "done", payload: null},
  {type: "worker_done", from_handle: "term_llink", subject: "done", body: "done", payload: null}
]}}' > "$lg_fix/inbox.json"

run_lg() {
  env -u PROJECTS_JSON PATH="$sa_bin:$PATH" FIX="$lg_fix" BOT_HOME="$lg_home" \
    CLEANUP_LEDGER="$lg_home/ledger.tsv" bash "$dir/cleanup.sh" "$@"
}

rm -f "$CLOSE_LOG" "$RM_LOG" "$lg_home/ledger.tsv"
lg_retire=$(run_lg --standalone --root "$lg_root" 2>&1) || { echo "FAIL local-guard initial dry run exited $?: $lg_retire"; fail=1; }
grep -qx 'RETIRE local-init-repo (no PR)' <<<"$lg_retire" || { echo "FAIL local-init-repo did not retire initially: $lg_retire"; fail=1; }
grep -qx 'RETIRE local-linked-wt (detached)' <<<"$lg_retire" || { echo "FAIL local-linked-wt did not retire initially: $lg_retire"; fail=1; }

{ lg 8 local-init-repo retire ok standalone done retired
  lg 8 local-linked-wt retire ok standalone done retired; } > "$lg_home/ledger.tsv"
lg_aged=$(run_lg --standalone --root "$lg_root" 2>&1) || { echo "FAIL local-guard aged dry run exited $?: $lg_aged"; fail=1; }
grep -qx 'HOLD local-init-repo (retired 8d ago, local-only repo, no remove)' <<<"$lg_aged" || { echo "FAIL local-init-repo missing HOLD line: $lg_aged"; fail=1; }
grep -q '^REMOVE local-init-repo ' <<<"$lg_aged" && { echo "FAIL local-init-repo emitted REMOVE: $lg_aged"; fail=1; }
grep -qx 'REMOVE local-linked-wt (detached, held 8d)' <<<"$lg_aged" || { echo "FAIL local-linked-wt missing REMOVE line: $lg_aged"; fail=1; }

rm -f "$CLOSE_LOG" "$RM_LOG"
lg_apply=$(RM_MOVE=1 run_lg --standalone --root "$lg_root" --apply --remove 2>&1) || { echo "FAIL local-guard --apply --remove exited $?: $lg_apply"; fail=1; }
[ "$(cat "$RM_LOG" 2>/dev/null)" = "path:$lg_root/local-linked-wt" ] || { echo "FAIL local-guard removed wrong set:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
[ -d "$lg_root/local-init-repo/.git" ] || { echo "FAIL local-init-repo was removed from disk"; fail=1; }
grep -q $'\tlocal-init-repo\tremove\t' "$lg_home/ledger.tsv" && { echo "FAIL ledger recorded remove for local-init-repo"; fail=1; }
grep -q $'\tlocal-linked-wt\tremove\t.*\tok\tstandalone\tretired\tremoved$' "$lg_home/ledger.tsv" || { echo "FAIL ledger missing remove for local-linked-wt"; fail=1; }

[ $fail = 0 ] && echo "ok standalone nested --root, symlinked --root, and local-only repo guard pass"
exit $fail
