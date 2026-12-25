# Input collection and workspace map builder, sourced by cleanup.sh.

orca_read() { # orca args -> its stdout, or the ERROR line and exit 1
  local out
  out=$(orca "$@" 2>&1) && { printf '%s\n' "$out"; return; }
  echo "ERROR orca $* failed, so nothing retires or is removed: ${out//$'\n'/ }" >&2
  exit 1
}

cleanup_collect() {
  local page cursor src bot b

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
  # One Python call for both local reads, the ledger and the workspace map.
  # stdout: workspace TAB state (retired, removed, in-progress) TAB whole days
  # since, from the newest `ok` move line of this project in the ledger.
  # $WS_MAP gets one `name TAB path` line per workspace to judge: each folder of
  # ws_root, or in standalone mode the orca worktree ps paths under --root
  # (compared by realpath). The name is the folder name, or the path when two
  # workspaces share a folder name.
  life_rows=$(python3 -I -c '
import datetime as d, json, os, sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
ledger, project, standalone, raw_root, map_path = sys.argv[1:]
standalone = standalone == "1"

last = {}
try:
    lines = open(ledger, encoding="utf-8", errors="replace").read().splitlines()
except FileNotFoundError:
    lines = []
for line in lines:
    f = line.split("\t")
    if len(f) == 10 and f[6] == "ok" and f[7] == project and f[9] in ("retired", "removed", "in-progress"):
        last[f[2]] = (f[9], f[0])
now = d.datetime.now(d.timezone.utc)
for ws, (state, t) in sorted(last.items()):
    age = (now - d.datetime.strptime(t, "%Y-%m-%dT%H:%M:%S%z")).days
    print(f"{ws}\t{state}\t{age}")

root = raw_root.rstrip("/") or ("/" if raw_root else "")
ps = json.load(sys.stdin.buffer)
ps_paths = [w.get("path") for w in (ps.get("result") or {}).get("worktrees") or [] if w.get("path")]

if not standalone:
    paths = [os.path.join(root, n) for n in sorted(os.listdir(root))
             if not n.startswith(".") and os.path.isdir(os.path.join(root, n))] if os.path.isdir(root) else []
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
with open(map_path, "w", encoding="utf-8", errors="surrogateescape") as f:
    for p in paths:
        p = p.rstrip("/") or "/"
        base = os.path.basename(p) or p
        name = base if counts[base] == 1 else p
        f.write(f"{name}\t{p}\n")
' "$ledger" "$project" "$standalone" "${root:-}" "$WS_MAP" <<<"$ps_json")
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
}
