#!/usr/bin/env bash
# Close the terminals of finished worker workspaces of one project. Files stay on disk.
# Usage: cleanup.sh [--project <name> | --all-projects | --standalone [--root <dir>]] [--apply [--remove]] [--run-scoped]
# The project's ws_root, repo, git_dir, setup_links and retire_hold_days come from
# projects.json (projects.py). --all-projects runs once per project, each run
# after a `PROJECT <name>` line, and exits 1 when any run fails.
# --standalone (or automatic fallback when --project/--all-projects, PROJECTS_JSON,
# and $BOT_HOME/projects.json are all absent) runs without projects.json, gh, or
# status-sync.sh. --root <dir> scopes standalone mode to <dir> (when it is in
# orca worktree ps) or workspaces nested under it via realpath; without --root,
# standalone mode checks every workspace in orca worktree ps. Plain folders
# (non-git) close finished terminals and never retire or get removed; standalone
# local-only git repos (git-dir == git-common-dir and zero remotes) skip remote
# and PR checks, may retire, and never get removed.
# Default is a dry run: one line per workspace, CLOSE or KEEP with the reason.
# --apply runs `orca terminal close --worktree path:<dir> --all` for each CLOSE.
# Inputs come from one `orca worktree ps` call, one `gh pr list` call, the
# pages of `orca orchestration worker-list` and one `orca orchestration inbox`.
# A worker that waits (no worker_done on record, or an open dispatch) is KEEP
# and gets a `WAITING <workspace> <dispatch> <last ask>` line, one per worker.
# A worker whose last ask is `ready for review: PR <n>` with PR <n> MERGED
# owes only a worker_done: it gets `NUDGE: <workspace> <dispatch> PR <n> merged`.
# --run-scoped (only when the owner asks in chat): when worker-list is scoped
# to one Run, go on instead of stopping. Then CLOSE needs every agent `done`
# and a MERGED PR or a detached HEAD, and the worker_done check is skipped,
# because dispatches of other Runs are not visible, except for a detached HEAD.
# A NOTE line says so, and nothing retires or is removed in such a run.
# CLEANUP_KIND=daily (the daily automation) refuses --run-scoped.
# The lifecycle (Done -> Retired -> removed), by rule, with no yes per run.
# Orca has no Sleep command a script can run, so Retired is: the terminals are
# closed, the status stays completed, and the ledger holds `done -> retired`.
# A workspace is eligible when its sidebar status is completed (Done) or a
# canceled item of the bot (BOT_HOME/bot.json) links one of its dispatches, its
# verdict is CLOSE (or KEEP only for no live terminal), every guard holds
# again with the kind shortcut off (so an OPEN or CLOSED-only PR stays), and its
# terminal is closed or every agent is done. A grill never retires.
# A workspace that an In progress or Needs you item links by a dispatch is not
# eligible: it gets `KEEP <ws> (item <n> of <bot> <status>, no retire)` instead.
#   RETIRE <ws>: eligible, not Retired. --apply logs `done -> retired` after
#                its close (a failed close: no retire).
#   HOLD <ws>:   eligible, Retired fewer than retire_hold_days (RETIRE_HOLD_DAYS
#                overrides it) days ago.
#   REMOVE <ws>: eligible, Retired that many days or more. --apply --remove
#                runs `orca terminal close --worktree path:<dir> --all`, then
#                `orca worktree rm --worktree path:<dir>` (no --force, no
#                --delete-branch), and logs `retired -> removed`.
#   BACK <ws>:   Retired, and now an agent works or waits or a dispatch is
#                open. --apply logs `retired -> in-progress` and runs
#                status-sync.sh for it. The hold clock restarts at the next RETIRE.
# The state of a workspace is the to state of its newest `ok` ledger line of
# this project with one (retired, removed or in-progress).
# Every run appends one TSV line per action to $BOT_HOME/logs/ledger.tsv
# (CLEANUP_LEDGER moves it): time, run kind (CLEANUP_KIND: daily|load|manual),
# workspace, action (close-terminal|retire|back|remove|set-status|keep),
# reason, HEAD sha, result, project (the --project name), from state, to state
# (`-` when the line is no move). Lines before 2026-11-24 have 7 fields.
# One run per project at a time (run-lock.sh): a second run prints one BUSY line and exits 3.
# A gh or orca call over LOOP_CALL_SECS (default 300) is cut with a TIMEOUT line, and the run
# fails. `orca worktree rm` has no limit. A busy status-sync.sh logs set-status `busy`.
set -euo pipefail
LOOP=$(cd "$(dirname "$0")" && pwd)
standalone=0 root_arg= has_proj=0 all_proj=0 rest=()
while [ $# -gt 0 ]; do
  case "$1" in
    --standalone) standalone=1; shift ;;
    --root) [ $# -ge 2 ] || { echo "--root needs a folder" >&2; exit 2; }; root_arg=$2; shift 2 ;;
    --root=*) root_arg=${1#*=}; shift ;;
    --project) [ $# -ge 2 ] || { echo "--project needs a name" >&2; exit 2; }; has_proj=1; rest+=("$1" "$2"); shift 2 ;;
    --project=*) has_proj=1; rest+=("$1"); shift ;;
    --all-projects) all_proj=1; rest+=("$1"); shift ;;
    *) rest+=("$1"); shift ;;
  esac
done
[ -n "${BOT_HOME:-}" ] || { echo "BOT_HOME is not set: export the bot's home folder, e.g. BOT_HOME=~/.orca/bots/<bot>" >&2; exit 2; }
if [ -n "$root_arg" ]; then
  [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] || { echo "--root is for standalone mode only" >&2; exit 2; }
  standalone=1
  [ -d "$root_arg" ] || { echo "root folder does not exist: $root_arg" >&2; exit 2; }
  case "$root_arg" in /*) root=${root_arg%/} ;; *) root=$(cd "$root_arg" && pwd) ;; esac
  [ -n "$root" ] || root=/
fi
if [ "$standalone" = 1 ]; then
  [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] || { echo "--standalone cannot be combined with --project or --all-projects" >&2; exit 2; }
elif [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] && [ -z "${PROJECTS_JSON:-}" ] && [ ! -f "$BOT_HOME/projects.json" ]; then
  standalone=1
fi
if [ "$standalone" = 0 ]; then
  . "$LOOP/project.sh" ${rest[@]+"${rest[@]}"}; set -- ${ARGS[@]+"${ARGS[@]}"}
  if [ "$ALL_PROJECTS" = 1 ]; then
    rc=0 names=$(pall) || exit 2
    for p in $names; do echo "PROJECT $p"; bash "$0" --project "$p" "$@" || rc=1; done
    exit $rc
  fi
  root=$(pget ws_root)
  repo=$(pget repo)
  # Untracked symlinks into the primary checkout come from the session setup
  # (e.g. .venv), so they are not worker output. One target per line.
  setup_target=$(python3 -I "$LOOP/projects.py" get "$PROJECT" setup_links 2>/dev/null || true)
  # Any checkout of the repo. Every workspace shares its `origin`.
  git_dir=$(pget git_dir)
  project=$PROJECT
  hold=${RETIRE_HOLD_DAYS:-$(pget retire_hold_days)}
else
  set -- ${rest[@]+"${rest[@]}"}
  PROJECT=standalone project=standalone root=${root:-} repo= setup_target= git_dir=
  hold=${RETIRE_HOLD_DAYS:-7}
fi
apply=0 run_scoped=0 remove=0 scoped=false
for arg in "$@"; do
  case "$arg" in
    --apply) apply=1 ;;
    --run-scoped) run_scoped=1 ;;
    --remove) remove=1 ;;
    *) echo "usage: $0 [--project <name> | --all-projects | --standalone [--root <dir>]] [--apply [--remove]] [--run-scoped]" >&2; exit 2 ;;
  esac
done
[ "$remove$apply" = 10 ] && { echo "--remove needs --apply: the terminals close first." >&2; exit 2; }
ledger=${CLEANUP_LEDGER:-$BOT_HOME/logs/ledger.tsv}; mkdir -p "$(dirname "$ledger")"
kind=${CLEANUP_KIND:-manual}
case "$kind" in daily | load | manual) ;; *) echo "CLEANUP_KIND is daily, load or manual" >&2; exit 2 ;; esac
# The owner allowed the daily run to close and remove by rule (2026-11-24, #246).
# A Run-scoped worker list still needs the owner in chat.
[ "$kind" = daily ] && [ "$run_scoped" = 1 ] && { echo "CLEANUP_KIND=daily: --run-scoped needs the owner in chat. Stop." >&2; exit 2; }
case "$hold" in "" | *[!0-9]*) echo "RETIRE_HOLD_DAYS is a whole number of days" >&2; exit 2 ;; esac
# One run per project at a time, and a time limit on each gh and orca call (#354).
. "$LOOP/run-lock.sh"; run_lock

ps_json=$(orca worktree ps --json --limit 100000)
[ "$(jq -r '.result.truncated' <<<"$ps_json")" = false ] || { echo "orca worktree ps output is truncated, so a working agent can hide. Stop." >&2; exit 1; }
# close_done.py closed the terminal of a finished worker, so its workspace may have no agent row left.
# $BOT_HOME/logs/closed.tsv: path TAB worker_done kind, the newest line last.
closed=$({ cat "$BOT_HOME/logs/closed.tsv" 2>/dev/null || true; } | jq -Rn '[inputs | split("\t") | {key: .[0], value: (.[1] // "")}] | from_entries')
# path TAB working(0/1) TAB botHome or main worktree(0/1) TAB live terminals
# TAB every agent and child agent done(0/1) TAB sidebar status, one line per workspace.
ps_rows=$(jq -r --argjson c "$closed" '.result.worktrees[] | .path as $p | [.path,
  (if [.agents[]? | .. | objects | .state? ] | any(. == "working") then 1 else 0 end),
  (if .botHome or .isMainWorktree then 1 else 0 end),
  (.liveTerminalCount // 0),
  (if ([.agents[]? | recurse(.children[]?) | .state] | length > 0 and all(. == "done"))
      or ((.agents // []) == [] and ($c | has($p))) then 1 else 0 end),
  (.workspaceStatus // "-")] | @tsv' <<<"$ps_json")
# workspace TAB state (retired, removed, in-progress) TAB whole days since,
# from the newest `ok` move line of this project in the ledger.
life_rows=$(python3 - "$ledger" "$project" <<'PY'
import sys, datetime as d
last = {}
try:
    lines = open(sys.argv[1]).read().splitlines()
except FileNotFoundError:
    lines = []
for line in lines:
    f = line.split("\t")
    if len(f) == 10 and f[6] == "ok" and f[7] == sys.argv[2] and f[9] in ("retired", "removed", "in-progress"):
        last[f[2]] = (f[9], f[0])
now = d.datetime.now(d.timezone.utc)
for ws, (state, t) in sorted(last.items()):
    print(f"{ws}\t{state}\t{(now - d.datetime.strptime(t, '%Y-%m-%dT%H:%M:%S%z')).days}")
PY
)
# Every supervised dispatch, newest first, over all pages.
workers='[]' cursor=
while :; do
  page=$(orca orchestration worker-list --json --full --limit 100 ${cursor:+--cursor="$cursor"})
  src=$(jq -r '.result.scope.source' <<<"$page")
  [ "$src" = all ] || [ "$run_scoped" = 1 ] || { echo "orca orchestration worker-list is scoped to one Run, so an open dispatch can hide. Stop. The owner may ask for --run-scoped." >&2; exit 1; }
  [ "$src" = all ] || scoped=true
  workers=$(jq -cs '.[0] + .[1].result.workers' <(printf '%s' "$workers") - <<<"$page")
  cursor=$(jq -r 'if .result.page.hasMore then .result.page.nextCursor else empty end' <<<"$page")
  [ -n "$cursor" ] || break
done
mail=$(orca orchestration inbox --json --full --limit 100000)
# The workspaces a canceled item links, by its dispatch links. They count as Done.
canceled='[]' cursor= bot=$(jq -r '.name // empty' "$BOT_HOME/bot.json" 2>/dev/null || true)
while [ -n "$bot" ]; do
  page=$(orca bot item list --bot "$bot" --status canceled --json --limit 100 ${cursor:+--cursor "$cursor"})
  canceled=$(jq -cs '.[0] + .[1].result.items' <(printf '%s' "$canceled") - <<<"$page")
  cursor=$(jq -r '.result.nextCursor // empty' <<<"$page")
  [ -n "$cursor" ] || break
done
canceled_paths=$(jq -nr --slurpfile c <(printf '%s' "$canceled") --slurpfile d <(printf '%s' "$workers") '
  [$c[0][].links[]? | select(.kind == "dispatch") | .ref] as $refs
  | $d[0][] | select(IN(.dispatchId; $refs[])) | ((.resource.worktreeId // .projection.workspace.id // "") | split("::") | if length > 1 then .[1] else .[0] end) | select(. != "")')
# The workspaces an In progress or Needs you item of any bot links by a dispatch
# (its first or its latest): path TAB `item <n> of <bot> <status>`. They never
# retire or go. Read from Orca on each run. A failed read prints one ERROR line
# (to stderr, the daily log) with the command and the orca output, and stops the run.
orca_read() { # orca args -> its stdout, or the ERROR line and exit 1
  local out; out=$(orca "$@" 2>&1) && { printf '%s\n' "$out"; return; }
  echo "ERROR orca $* failed, so nothing retires or is removed: ${out//$'\n'/ }" >&2; exit 1
}
# Plain assignments only: left of && or || a failed $(orca_read) does not stop the run.
open_items='[]'
bots=$(orca_read bot list --json)
bots=$(jq -r '.result.bots[].name' <<<"$bots")
while IFS= read -r b; do
  cursor=
  while [ -n "$b" ]; do
    page=$(orca_read bot item list --bot "$b" --status in_progress,needs_you --json --limit 100 ${cursor:+--cursor "$cursor"})
    open_items=$(jq -cs --arg b "$b" '.[0] + [.[1].result.items[] | .bot = $b]' <(printf '%s' "$open_items") - <<<"$page")
    cursor=$(jq -r '.result.nextCursor // empty' <<<"$page")
    [ -n "$cursor" ] || break
  done
done <<<"$bots"
held_rows=$(jq -nr --slurpfile h <(printf '%s' "$open_items") --slurpfile d <(printf '%s' "$workers") '
  $d[0][] | .dispatchId as $id | ((.resource.worktreeId // .projection.workspace.id // "") | split("::") | if length > 1 then .[1] else .[0] end) as $p | select($p != "")
  | first($h[0][] | select(any(.links[]?; .kind == "dispatch" and (.ref == $id or .latest == $id))))
  | [$p, "item \(.number) of \(.bot) \(if .status == "needs_you" then "Needs you" else "In progress" end)"] | @tsv')
if [ "$standalone" = 1 ]; then
  prs='[]'
else
  prs=$(gh pr list -R "$repo" --state all --limit 100000 --json number,headRefName,state,headRefOid)
fi
# path TAB dispatch TAB why TAB last ask TAB merged PR (or empty), one line
# per worker that waits:
# each open dispatch (outcome in_progress) of a workspace, and each agent not
# working with no open dispatch and no worker_done on record. Finished means a
# worker_done from its terminal or for one of its dispatches, or a dispatch
# that succeeded. Mail and dispatches are newest first.
# A worker_done counts only when it is newer than the worker's last ask. A
# succeeded dispatch counts only when the worker sent no ask: an ask after a
# worker_done means it waits again, and the dispatch still says succeeded.
# The inputs go through files: as arguments they pass the size limit.
wait_rows=$(jq -nr --slurpfile ps <(printf '%s' "$ps_json") --slurpfile d <(printf '%s' "$workers") \
  --slurpfile mail <(printf '%s' "$mail") --slurpfile prs <(printf '%s' "$prs") '
  $ps[0] as $ps | $d[0] as $d | $mail[0].result.messages as $m
  | [$prs[0][] | select(.state == "MERGED") | .number | tostring] as $merged
  | def did: (.payload // "{}") | fromjson | .dispatchId // empty;
    # The last ask: the newest question, escalation or status the worker sent.
    # The "stopped without reporting" mail from Orca (payload stopReason) is skipped.
    def asks($t): $m | to_entries[] | select(.value.from_handle == $t and (.value.type | IN("question", "escalation", "status")))
      | select((.value.payload // "{}") | fromjson | has("stopReason") | not);
    def ask($t): [asks($t).value][0]
      | (if .type == "question" then .body else .subject // .body end) // "-" | gsub("\\s+"; " ") | .[0:80];
    def path: (.resource.worktreeId // .projection.workspace.id // "") | split("::") | if length > 1 then .[1] else .[0] end;
  [$m | to_entries[] | select(.value.type == "worker_done" and ((.value.payload // "{}") | fromjson | .outcome) != "failed") | {i: .key, h: .value.from_handle, d: (.value | did // null)}] as $done
  | [$d[] | select(.projection.outcome == "in_progress")] as $open
  | [$ps.result.worktrees[] | .path as $p
    | ($open[] | select(path == $p) | [$p, .dispatchId, "open dispatch", (ask(.agentTerminalHandle) // "-"), .agentTerminalHandle]),
      (.agents[]? | select(.state != "working") | .address as $a
       | [$d[] | select(.agentTerminalHandle == $a)] as $mine
       | select(any($open[]; .agentTerminalHandle == $a or path == $p) | not)
       | ([asks($a).key][0] // infinite) as $asked
       | ([$mine[].dispatchId] as $ids | any($done[]; (.h == $a or IN(.d; $ids[])) and .i < $asked) or ($asked == infinite and any($mine[]; .workerState == "succeeded"))) as $fin
       | [ (if .state | IN("done", "idle") | not then "state \(.state)" else empty end),
           (if $fin | not then "no worker_done" else empty end),
           empty ] | select(length > 0)
       | [$p, ($mine[0].dispatchId // "-"), .[0], (ask($a) // "-"), $a])]
  | unique_by([.[0], .[4]])
  | .[]
  | (.[3] | capture("^ready for review: PR (?<n>[0-9]+)\\b").n // "") as $n
  | .[4] = (if IN($merged[]; $n) then $n else "" end)
  | @tsv')
# branch TAB state, one line per PR.
pr_rows=$(jq -r '.[] | [.headRefName, .state] | @tsv' <<<"$prs")
# path TAB kind, from the newest worker_done of an agent in the workspace whose
# body starts with `kind: pr`, `kind: report` or `kind: review` as a word, e.g.
# `kind: review. I reviewed PR 825`. A report or review worker owes no PR.
kind_rows=$(jq -nr --argjson c "$closed" --slurpfile ps <(printf '%s' "$ps_json") --slurpfile mail <(printf '%s' "$mail") '
  $mail[0].result.messages as $m | $ps[0].result.worktrees[] | .path as $p
  | [.agents[]?.address as $a | $m[] | select(.type == "worker_done" and .from_handle == $a)
     | (.body // "") | capture("\\Akind: (?<k>pr|report|review)\\b").k][0]
     // (if (.agents // []) == [] then $c[$p] // "" | select(. != "") else empty end)
  | [$p, .] | @tsv')
# Tips of the branches on the live remote, one call per run, and the head
# commit of every PR, as `^sha` lines. A PR head stays on GitHub after its
# branch is deleted, so a reviewer's checkout of it holds no local work.
# A local origin/<name> ref stays after its branch is deleted on GitHub (no
# prune), so `--remotes` alone can hide commits that exist only here.
if [ "$standalone" = 1 ]; then
  live_heads=''
else
  live_heads=$({ git -C "$git_dir" ls-remote --heads origin | cut -f1; jq -r '.[].headRefOid // empty' <<<"$prs"; } | sed 's/^/^/')
fi

WS_MAP=$(mktemp)
trap 'rm -f "${WS_MAP:-}"; run_unlock' EXIT
python3 -I -c '
import json, os, sys
from collections import Counter

standalone = sys.argv[1] == "1"
raw_root = sys.argv[2]
root = raw_root.rstrip("/") or ("/" if raw_root else "")
map_path = sys.argv[3]
ps = json.load(sys.stdin)
ps_paths = [w.get("path") for w in (ps.get("result") or {}).get("worktrees") or [] if w.get("path")]

if not standalone:
    paths = [os.path.join(root, d) for d in sorted(os.listdir(root))
             if not d.startswith(".") and os.path.isdir(os.path.join(root, d))] if os.path.isdir(root) else []
elif root:
    real_root = os.path.realpath(root)
    prefix = "/" if real_root == "/" else real_root + "/"
    paths = []
    seen = set()
    for raw_p in ps_paths:
        p = raw_p.rstrip("/") or "/"
        real_p = os.path.realpath(p)
        if (real_p == real_root or real_p.startswith(prefix)) and p not in seen:
            seen.add(p)
            paths.append(p)
else:
    paths = list(dict.fromkeys(p.rstrip("/") or "/" for p in ps_paths))

counts = Counter(os.path.basename(p.rstrip("/")) or p for p in paths)
with open(map_path, "w") as f:
    for p in paths:
        p = p.rstrip("/") or "/"
        base = os.path.basename(p) or p
        name = base if counts[base] == 1 else p
        f.write(f"{name}\t{p}\n")
' "$standalone" "${root:-}" "$WS_MAP" <<<"$ps_json"

ws_name() { # dir -> display name
  local n
  n=$(awk -F'\t' -v p="$1" '$2 == p {print $1; exit}' "$WS_MAP")
  printf '%s\n' "${n:-${1##*/}}"
}
ws_path_for() { # display name -> workspace path
  local p
  p=$(awk -F'\t' -v n="$1" '$1 == n {print $2; exit}' "$WS_MAP")
  if [ -n "$p" ]; then printf '%s\n' "$p"
  elif [ -n "${root:-}" ]; then printf '%s\n' "${root%/}/$1"
  else printf '%s\n' "$1"; fi
}
setup_link() { # link target -> exit 0 when it starts with one of the setup_links
  local t; while IFS= read -r t; do [ -n "$t" ] && [[ "$1" == "$t"* ]] && return 0; done <<<"$setup_target"; return 1
}
is_local_only_repo() { # dir -> exit 0 when standalone local-only repo (git-dir == git-common-dir and zero remotes)
  local dir=$1 gd gcd gd_abs gcd_abs remotes
  git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 1
  gd=$(git -C "$dir" rev-parse --git-dir 2>/dev/null || true)
  gcd=$(git -C "$dir" rev-parse --git-common-dir 2>/dev/null || true)
  [ -n "$gd" ] && [ -n "$gcd" ] || return 1
  gd_abs=$(cd "$dir" && cd "$gd" 2>/dev/null && pwd -P || true)
  gcd_abs=$(cd "$dir" && cd "$gcd" 2>/dev/null && pwd -P || true)
  [ -n "$gd_abs" ] && [ "$gd_abs" = "$gcd_abs" ] || return 1
  remotes=$(git -C "$dir" remote 2>/dev/null || true)
  [ -z "$remotes" ]
}
decide() { # dir -> prints "CLOSE|KEEP <reason>"
  local dir=$1 name row waits branch up states own unpushed status line tracked=0 untracked=0 ignored=0 p kind n item remotes repo_heads
  name=$(ws_name "$dir")
  row=$(awk -F'\t' -v p="$dir" '$1 == p' <<<"$ps_rows")
  [ -z "$row" ] && { echo "KEEP no orca worktree ps row"; return; }
  [ "$(cut -f3 <<<"$row")" = 1 ] && { echo "KEEP bot home or main worktree"; return; }
  # skip_live (the lifecycle check): a closed terminal is no reason to stay.
  [ -z "${skip_live:-}" ] && [ "$(cut -f4 <<<"$row")" = 0 ] && { echo "KEEP no live terminal"; return; }
  case "${dir##*/}" in grill*) echo "KEEP grill"; return ;; esac
  [ "$(cut -f2 <<<"$row")" = 1 ] && { echo "KEEP agent working"; return; }
  [ "$scoped" = true ] && [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP not every agent done, run-scoped"; return; }
  waits=$(awk -F'\t' -v p="$dir" '$1 == p' <<<"$wait_rows")
  # Run-scoped: a dispatch that succeeded in another Run is not visible, so a
  # missing worker_done is no wait there, except for a detached HEAD (below).
  nodone=; if [ "$scoped" = true ]; then
    nodone=$(awk -F'\t' '$3 == "no worker_done"' <<<"$waits"); waits=$(awk -F'\t' '$3 != "no worker_done"' <<<"$waits")
  fi
  [ -n "$waits" ] && { echo "KEEP waits: $(head -1 <<<"$waits" | cut -f3)"; awk -F'\t' -v n="$name" -v p="$dir" '{print ($5 == "" ? "WAITING\t" n "\t" p "\t" $2 " " $4 : "NUDGE:\t" n "\t" p "\t" $2 " PR " $5 " merged")}' <<<"$waits"; return; }
  if [ "$standalone" = 1 ]; then
    item=$(awk -F'\t' -v p="$dir" '$1 == p {print $2; exit}' <<<"$held_rows")
    [ -n "$item" ] && { echo "KEEP $item, no retire"; return; }
  fi
  kind=$(awk -F'\t' -v p="$dir" '$1 == p {print $2}' <<<"$kind_rows")
  if ! git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    if [ "$standalone" = 1 ]; then
      case "$kind" in report | review) [ -z "${skip_live:-}" ] && { echo "CLOSE kind $kind"; return; } ;; esac
      [ "$kind" = pr ] && { echo "KEEP kind pr, no MERGED PR"; return; }
      [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP not every agent done"; return; }
      [ -n "${skip_live:-}" ] && { echo "KEEP plain folder"; return; }
      echo "CLOSE folder"; return
    fi
    echo "KEEP not a git worktree"; return
  fi
  branch=$(git -C "$dir" symbolic-ref --short -q HEAD || true)
  if [ "$standalone" = 1 ]; then
    remotes=$(git -C "$dir" remote 2>/dev/null || true)
    if [ -z "$remotes" ]; then
      unpushed=0
    else
      repo_heads=$(git -C "$dir" ls-remote --heads origin 2>/dev/null | cut -f1 | sed 's/^/^/' || true)
      if [ -n "$repo_heads" ] || git -C "$dir" rev-parse --verify -q refs/remotes/origin/main >/dev/null 2>&1; then
        unpushed=$(git -C "$dir" rev-list --count --ignore-missing HEAD ^origin/main --stdin <<<"$repo_heads")
      else
        echo "KEEP remote unreachable"; return
      fi
    fi
    states=""
  else
    # A branch may push under another name (local r3/x, upstream origin/feat/x): its PR has the upstream name.
    up=$([ -n "$branch" ] && git -C "$dir" rev-parse --abbrev-ref '@{u}' 2>/dev/null | sed 's|^origin/||')
    states=$([ -n "$branch" ] && awk -F'\t' -v b="$branch" -v u="${up:-}" '$1 == b || (u != "" && $1 == u) {print $2}' <<<"$pr_rows" | sort -u | tr '\n' ' ')
    # Pushed: on origin/main or on a live remote branch. The branch's own origin
    # ref counts only after its PR merged (squash-merged, then deleted on GitHub).
    # Other stale origin refs never count, for a branch or a detached HEAD.
    own=; case " $states" in *" MERGED "*) own="^refs/remotes/origin/${up:-$branch}" ;; esac
    unpushed=$(git -C "$dir" rev-list --count --ignore-missing HEAD ^origin/main ${own:+"$own"} --stdin <<<"$live_heads")
    # A reviewer's detached HEAD can be an older head of a PR, whose newest head
    # is not fetched here. GitHub still links the commit to the PR: one call.
    # On an HTTP error gh prints the error JSON to stdout and exits 1: any gh
    # error, a 422 or a rate limit, means KEEP.
    if [ "$unpushed" != 0 ] && [ -z "$branch" ]; then
      n=$(gh api "repos/$repo/commits/$(git -C "$dir" rev-parse HEAD)/pulls" --jq length 2>/dev/null || echo error)
      case "$n" in "" | *[!0-9]*) n=0 ;; esac
      [ "$n" != 0 ] && unpushed=0
    fi
  fi
  [ "$unpushed" != 0 ] && { echo "KEEP $unpushed unpushed commits"; return; }
  # --ignored: `git worktree remove` deletes ignored files, e.g. a run record
  # in exports/. Caches and the session-setup links do not count.
  status=$(git -C "$dir" status --porcelain --untracked-files=all --ignored)
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    case "${line:0:2}" in "??" | "!!") ;; *) tracked=$((tracked + 1)); continue ;; esac
    p=${line:3}
    case "$p" in .claude/* | *__pycache__/* | .ruff_cache/* | */.ruff_cache/*) continue ;; esac
    if [ -L "$dir/$p" ] && setup_link "$(readlink "$dir/$p")"; then continue; fi
    if [ "${line:0:2}" = "!!" ]; then ignored=$((ignored + 1)); else untracked=$((untracked + 1)); fi
  done <<<"$status"
  [ "$tracked" != 0 ] && { echo "KEEP $tracked tracked-file changes"; return; }
  [ "$untracked" != 0 ] && { echo "KEEP $untracked untracked files"; return; }
  [ "$ignored" != 0 ] && { echo "KEEP $ignored ignored files"; return; }
  [ -z "$branch" ] && [ -n "$nodone" ] && { echo "KEEP detached, no worker_done after its last ask, run-scoped"; return; }
  # A report or review closes its terminal with no MERGED PR. The lifecycle
  # check (skip_live) skips this, so an OPEN or CLOSED-only PR never retires.
  case "$kind" in report | review) [ -z "${skip_live:-}" ] && { echo "CLOSE kind $kind"; return; } ;; esac
  [ "$kind" = pr ] && [[ " $states" != *" MERGED "* ]] && { echo "KEEP kind pr, no MERGED PR"; return; }
  [ -z "$branch" ] && { echo "CLOSE detached"; return; }
  case " $states" in *" OPEN "*) echo "KEEP OPEN PR"; return ;; esac
  case " $states" in *" MERGED "*) echo "CLOSE MERGED"; return ;; esac
  [ "$scoped" = true ] && { echo "KEEP no MERGED PR, run-scoped"; return; }
  [ -z "$states" ] && [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP no PR, not every agent done"; return; }
  [ -z "$states" ] && { echo "CLOSE no PR"; return; }
  echo "KEEP PR ${states% } only"
}

report() { # tab-delimited <verdict>\t<name>\t<path>\t<reason> lines
  local v first r row name st age item; v=$(decide "$1"); first=${v%%$'\n'*}; name=$(ws_name "$1")
  printf '%s\t%s\t%s\t%s\n' "${first%% *}" "$name" "$1" "${first#* }"
  [ "$v" = "$first" ] || printf '%s\n' "${v#*$'\n'}"
  read -r st age <<<"$(awk -F'\t' -v n="$name" '$1 == n {print $2, $3}' <<<"$life_rows")"
  case "$first" in "KEEP agent working" | "KEEP waits: open dispatch" | "KEEP waits: state "*) [ "$st" = retired ] && printf 'BACK\t%s\t%s\t%s\n' "$name" "$1" "${first#KEEP }"; return 0 ;; esac
  [ "$scoped" = true ] && return 0
  case "$first" in "KEEP no live terminal" | CLOSE*) r=$(skip_live=1 decide "$1" | head -1) ;; *) return 0 ;; esac
  row=$(awk -F'\t' -v p="$1" '$1 == p' <<<"$ps_rows")
  [ "$(cut -f4 <<<"$row")" = 0 ] || [ "$(cut -f5 <<<"$row")" = 1 ] || return 0
  [ "$(cut -f6 <<<"$row")" = completed ] || grep -qxF -- "$1" <<<"$canceled_paths" || return 0
  case "$r" in CLOSE*) ;; *) return 0 ;; esac
  item=$(awk -F'\t' -v p="$1" '$1 == p {print $2; exit}' <<<"$held_rows")
  [ -n "$item" ] && { printf 'KEEP\t%s\t%s\t%s\n' "$name" "$1" "$item, no retire"; return 0; }
  if [ "$st" != retired ]; then printf 'RETIRE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }"
  elif [ "$age" -lt "$hold" ]; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, hold ${hold}d"
  elif [ "$standalone" = 1 ] && is_local_only_repo "$1"; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, local-only repo, no remove"
  else printf 'REMOVE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }, held ${age}d"; fi
}
export -f decide report setup_link ws_name is_local_only_repo
export ps_rows pr_rows setup_target live_heads wait_rows scoped repo kind_rows life_rows hold canceled_paths held_rows standalone WS_MAP
[ "$scoped" = true ] && echo "NOTE worker-list is scoped to one Run (--run-scoped): the waits guard was not checked for dispatches outside it. CLOSE needs every agent done and a MERGED PR or a detached HEAD."
# Each workspace costs several git calls, so 8 run at a time.
lines=$(python3 -I -c 'import sys; sys.stdout.write("\0".join(l.rstrip("\n").split("\t", 1)[1] for l in open(sys.argv[1]) if "\t" in l))' "$WS_MAP" \
  | xargs -0 -P 8 -I{} bash -c 'report "$1"' _ {} | sort -t$'\t' -k2,2)
awk -F'\t' '$1 == "CLOSE" || $1 == "KEEP" {print $1 " " $2 " (" $4 ")"}' <<<"$lines"
for l in WAITING NUDGE: RETIRE HOLD REMOVE BACK; do
  case "$l" in
    WAITING | NUDGE:) awk -F'\t' -v v="$l" '$1 == v {print $1 " " $2 " " $4}' <<<"$lines" ;;
    *) awk -F'\t' -v v="$l" '$1 == v {print $1 " " $2 " (" $4 ")"}' <<<"$lines" ;;
  esac
done
log() { # workspace action reason result sha from to -> one ledger line. Append only.
  local ws_path sha=-
  ws_path=$(ws_path_for "$1")
  if [ -z "${5:-}" ] && [ -n "$ws_path" ] && [ -d "$ws_path" ]; then
    sha=$(git -C "$ws_path" rev-parse --short HEAD 2>/dev/null | grep . || echo -)
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(TZ=America/New_York date +%Y-%m-%dT%H:%M:%S%z)" "$kind" "$1" "$2" "$3" \
    "${5:-$sha}" "$4" "$project" "${6:--}" "${7:--}" >> "$ledger"
}
# Each KEEP, and in a dry run each planned close, move and remove.
while IFS=$'\t' read -r v name ws_path reason; do
  [ -n "$name" ] || continue
  case "$v" in
    KEEP) log "$name" keep "$reason" - ;;
    CLOSE) [ "$apply" = 1 ] || log "$name" close-terminal "$reason" dry-run ;;
    RETIRE) [ "$apply" = 1 ] || log "$name" retire "$reason" dry-run "" done retired ;;
    BACK) [ "$apply" = 1 ] || log "$name" back "$reason" dry-run "" retired in-progress ;;
    REMOVE) [ "$remove" = 1 ] || log "$name" remove "$reason" dry-run "" retired removed ;;
  esac
done < <(awk -F'\t' '$1 ~ /^(KEEP|CLOSE|RETIRE|BACK|REMOVE)$/' <<<"$lines")
closed=0 failed=0 removed=0 retired=0 failed_paths=
closed_arr=() back_arr=()
if [ "$apply" = 1 ]; then
  # About 3 seconds per close, so a long list runs in the background.
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    if orca terminal close --worktree "path:$ws_path" --all >/dev/null; then
      echo "closed $name"; closed=$((closed + 1)); closed_arr+=("$name"); log "$name" close-terminal "" ok
    else
      echo "FAILED $name"; failed=$((failed + 1)); failed_paths+="$ws_path"$'\n'; log "$name" close-terminal "" failed
    fi
  done < <(awk -F'\t' '$1 == "CLOSE"' <<<"$lines")
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    back_arr+=("$name")
  done < <(awk -F'\t' '$1 == "BACK"' <<<"$lines")
  sync_arr=(${closed_arr[@]+"${closed_arr[@]}"} ${back_arr[@]+"${back_arr[@]}"})
  # The sidebar label of each closed and each BACK workspace, by the status-sync.sh rule.
  # With no name, status-sync.sh would set every workspace, so none skips it.
  if [ "$standalone" = 0 ] && [ "${#sync_arr[@]}" -gt 0 ]; then
    # Exit 3: another status-sync.sh run holds its lock. That is no failure: it sets the labels by the same rule.
    res=ok rc=0; bash "$LOOP/status-sync.sh" --project "$PROJECT" --apply "${sync_arr[@]}" || rc=$?
    case $rc in 0) ;; 3) res=busy ;; *) failed=$((failed + 1)); res=failed ;; esac
    for name in "${sync_arr[@]}"; do log "$name" set-status "" "$res"; done
  fi
  # Done -> Retired. A workspace whose close failed keeps its terminal: no retire.
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    if [ -n "$failed_paths" ] && grep -qxF -- "$ws_path" <<<"$failed_paths"; then continue; fi
    echo "retired $name"; retired=$((retired + 1)); log "$name" retire "$reason" ok "" done retired
  done < <(awk -F'\t' '$1 == "RETIRE"' <<<"$lines")
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    log "$name" back "$reason" ok "" retired in-progress
  done < <(awk -F'\t' '$1 == "BACK"' <<<"$lines")
fi
if [ "$remove" = 1 ]; then
  # Retired -> removed. The terminals close first: a failed close stops the rm.
  # No --force: git refuses a worktree with changes. No --delete-branch.
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    sha=$([ -d "$ws_path" ] && git -C "$ws_path" rev-parse --short HEAD 2>/dev/null | grep . || echo -) # read before the rm
    orca terminal close --worktree "path:$ws_path" --all >/dev/null || { echo "FAILED remove $name (terminal close)"; failed=$((failed + 1)); log "$name" remove "$reason" failed "$sha" retired removed; continue; }
    # No time limit (command orca): a remove cut halfway leaves a half-deleted workspace.
    if command orca worktree rm --worktree "path:$ws_path" >/dev/null; then
      echo "removed $name"; removed=$((removed + 1)); log "$name" remove "$reason" ok "$sha" retired removed
    else
      echo "FAILED remove $name"; failed=$((failed + 1)); log "$name" remove "$reason" failed "$sha" retired removed
    fi
  done < <(awk -F'\t' '$1 == "REMOVE"' <<<"$lines")
fi
echo "TOTAL $(grep -c $'^CLOSE\t' <<<"$lines" || true) CLOSE, $(grep -c $'^KEEP\t' <<<"$lines" || true) KEEP$([ "$apply" = 1 ] && echo ", closed" || echo ", dry run")$([ "$scoped" = true ] && echo ", run-scoped" || true)"
# KEEP lines by reason, the leading count dropped, e.g. `REASON 21 unpushed commits`.
awk -F'\t' '$1 == "KEEP" {print $4}' <<<"$lines" | sed -E 's/^[0-9]+ //' | sort | uniq -c | sort -rn \
  | awk '{n = $1; sub(/^ *[0-9]+ /, ""); print "REASON " n " " $0}'
# All of `orca worktree ps`, every root, to compare with Orca's own counts.
jq -r '.result.worktrees | "LIVE \(map(.liveTerminalCount // 0) | add // 0) live terminals in \(map(select((.liveTerminalCount // 0) > 0)) | length) workspaces (all of orca worktree ps)"' <<<"$ps_json"

echo "PORTS listening processes by command (none are stopped):"
lsof -nP -iTCP -sTCP:LISTEN -Fpc 2>/dev/null \
  | awk '/^p/ {pid = substr($0, 2)} /^c/ {print pid "\t" substr($0, 2)}' \
  | sort -u | cut -f2 | sort | uniq -c | sort -rn || true # lsof exits 1 when nothing listens
if [ "$apply" = 1 ]; then
  echo "DONE $closed closed, $failed failed, $retired retired$([ "$remove" = 1 ] && echo ", $removed removed" || true)"
  [ "$failed" = 0 ]
fi
