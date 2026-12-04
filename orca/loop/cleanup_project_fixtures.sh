# Project-mode workspace, git, and JSON fixture setup, sourced by test-cleanup.sh after cleanup_test_lib.sh.
mkdir -p "$work/ws" "$work/beta" "$work/setup/.venv"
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
{ lg 8 prhead retire ok alpha done retired; lg 2 held retire ok alpha done retired; lg 9 backagain retire ok alpha done retired
  lg 3 backdsp retire ok alpha done retired; lg 9 reback retire ok alpha done retired; lg 1 reback back ok alpha retired in-progress
  lg 8 agedkeep retire ok alpha done retired; lg 10 nopr retire dry-run alpha done retired; lg 9 squash retire ok other done retired
  printf '%s\tmanual\tmerged\tremove\tdetached\t-\tok\n' "$(ago 9)"; } > "$work/ledger-seed"
grep -vxE 'prhead|held' "$work/expect-retire0" > "$work/expect-retire"
echo held > "$work/expect-hold"; echo prhead > "$work/expect-remove"; printf '%s\n' backagain backdsp > "$work/expect-back"
