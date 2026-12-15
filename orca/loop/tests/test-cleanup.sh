#!/usr/bin/env bash
# Self-test for cleanup.sh (project mode, lifecycle, ledger, load.sh, and closed.tsv).
# Fake orca, gh and git on PATH read fixtures, so nothing real is read or closed.
# A workspace with a .git entry runs real git against a scratch remote.
set -u
tests_dir=$(cd "$(dirname "$0")" && pwd)
dir=$(cd "$tests_dir/.." && pwd)
# shellcheck source=cleanup_test_lib.sh
. "$tests_dir/cleanup_test_lib.sh"
# shellcheck source=cleanup_project_fixtures.sh
. "$tests_dir/cleanup_project_fixtures.sh"
# Every group below runs in its own subshell with its own bot home, ledger and
# fake-CLI logs, so the groups run at the same time.
iso() { # group -> private state for this subshell
  local d="$work/g/$1"
  mkdir -p "$d/home"; cp "$work/home/bot.json" "$d/home/"
  export BOT_HOME="$d/home" CLEANUP_LEDGER="$d/ledger.tsv" GH_LOG="$d/gh.log" ITEM_LOG="$d/items"
  export CLOSE_LOG="$d/closed" SET_LOG="$d/set" RM_LOG="$d/rm"
}
# Each run starts from the ledger seed, so an --apply run does not move the next.
cl() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; bash "$dir/cleanup.sh" "$@"; }

t_dry() {
  local fail=0 name want got l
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
  [ "$(grep '^WAITING' <<<"$out")" = "$(cat "$work/expect-waiting")" ] || { echo "FAIL WAITING lines:"; grep '^WAITING' <<<"$out"; fail=1; }
  [ "$(grep '^NUDGE:' <<<"$out")" = "$(cat "$work/expect-nudge")" ] || { echo "FAIL NUDGE lines:"; grep '^NUDGE:' <<<"$out"; fail=1; }
  total="TOTAL $(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ') CLOSE, $(awk '$2 == "KEEP"' "$work/expect" | wc -l | tr -d ' ') KEEP, dry run"
  grep -qx "$total" <<<"$out" || { echo "FAIL total line, want $total"; fail=1; }
  # Live terminals over every ps row: 1 per workspace row, 2 for working,
  # 0 for nolive, 3 outside the root.
  rows=$(awk '$1 != "nops"' "$work/expect" | wc -l | tr -d ' ')
  live="LIVE $((rows - 1 + 1 + 3)) live terminals in $rows workspaces (all of orca worktree ps)"
  grep -qx "$live" <<<"$out" && echo "ok $live" || { echo "FAIL live line, want $live"; fail=1; }
  # REASON lines count the KEEP lines by reason, with the leading number dropped.
  keep=$(awk '$2 == "KEEP"' "$work/expect" | wc -l | tr -d ' ')
  if [ "$(awk '/^REASON/ {s += $2} END {print s + 0}' <<<"$out")" = "$keep" ] && grep -qx 'REASON 1 tracked-file changes' <<<"$out"; then
    echo "ok REASON lines add up to $keep KEEP"
  else echo "FAIL REASON lines:"; grep '^REASON' <<<"$out"; fail=1; fi
  return $fail
}

t_scoped() {
  local fail=0 name want got l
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
  return $fail
}

t_scopedapply() {
  local fail=0 name want got l
  WL_SCOPE=bound cl --apply --run-scoped > /dev/null 2>&1
  want=$(awk '$3 == "CLOSE" {print "path:'"$work/ws/"'" $1}' "$work/expect" | sort)
  got=$(sort "$CLOSE_LOG" 2>/dev/null)
  [ "$got" = "$want" ] || { echo "FAIL run-scoped --apply closed the wrong set"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG"
  return $fail
}

t_apply() {
  local fail=0 name want got l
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
  return $fail
}

t_busy() {
  local fail=0 name want got l
  # Another status-sync.sh run holds its lock (#354): set-status is busy, and the run has no failure.
  rm -f "$CLOSE_LOG" "$SET_LOG"; mkdir -p "$BOT_HOME/locks"
  ln -sfn "$$ $(LC_ALL=C TZ=UTC0 ps -o lstart= -p $$)" "$BOT_HOME/locks/status-sync-alpha"
  bout=$(cl --apply 2>&1); brc=$?; rm -f "$BOT_HOME/locks/status-sync-alpha"
  [ "$brc" = 0 ] && grep -q '^DONE .*, 0 failed' <<<"$bout" && [ ! -e "$SET_LOG" ] \
    && grep -q $'\tset-status\t\t[^\t]*\tbusy\t' "$CLEANUP_LEDGER" || { echo "FAIL a busy status-sync.sh: exit $brc, $(grep '^DONE' <<<"$bout")"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG" "$RM_LOG"
  return $fail
}

t_remove() {
  local fail=0 name want got l
  # REMOVE: only a workspace Retired for RETIRE_HOLD_DAYS (7) or more, with
  # every guard true now. Its terminals close first, then it is removed.
  cl --apply --remove > /dev/null 2>&1
  [ "$(sort "$RM_LOG" 2>/dev/null)" = "$(sed "s|^|path:$work/ws/|" "$work/expect-remove" | sort)" ] || { echo "FAIL --remove removed the wrong set:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
  grep -q $'\tprhead\tremove\t.*\tok\talpha\tretired\tremoved$' "$CLEANUP_LEDGER" || { echo "FAIL ledger retired -> removed line"; fail=1; }
  rm -f "$RM_LOG"
  return $fail
}

t_hold() {
  local fail=0 name want got l
  # A hold of 1 day: held (2 days) goes too.
  RETIRE_HOLD_DAYS=1 cl --apply --remove > /dev/null 2>&1
  [ "$(sort "$RM_LOG" 2>/dev/null)" = "$(printf 'path:%s\n' "$work/ws/held" "$work/ws/prhead")" ] || { echo "FAIL RETIRE_HOLD_DAYS=1 removed:"; cat "$RM_LOG" 2>/dev/null; fail=1; }
  rm -f "$RM_LOG"
  cl --remove > /dev/null 2>&1 && { echo "FAIL --remove ran without --apply"; fail=1; }
  [ -e "$RM_LOG" ] && { echo "FAIL a dry run removed a workspace"; fail=1; }
  rm -f "$CLOSE_LOG" "$SET_LOG"
  return $fail
}

t_closefail() {
  local fail=0 name want got l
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
  return $fail
}

t_stops() {
  local fail=0 name want got l
  if out=$(PS=ps-truncated.json cl --apply 2>&1) || [ -e "$CLOSE_LOG" ] || grep -q '^CLOSE' <<<"$out"; then
    echo "FAIL truncated ps output did not stop the run"; fail=1
  fi
  rm -f "$CLOSE_LOG"
  if out=$(WL_SCOPE=bound cl --apply 2>&1) || [ -e "$CLOSE_LOG" ] || grep -q '^CLOSE' <<<"$out"; then
    echo "FAIL a worker list scoped to one Run did not stop the run"; fail=1
  fi
  return $fail
}

t_projects() {
  local fail=0 name want got l
  # Projects (#244): two projects need a name, --project beta reads only beta, --all-projects runs both.
  PROJECTS_JSON=$work/projects.json cl > /dev/null 2>&1 && { echo "FAIL ran with two projects and no --project"; fail=1; }
  : > "$GH_LOG"; sout=$(PROJECTS_JSON=$work/projects.json cl --project beta 2>&1)
  grep -qx 'TOTAL 0 CLOSE, 0 KEEP, dry run' <<<"$sout" || { echo "FAIL --project beta TOTAL: $(grep '^TOTAL' <<<"$sout")"; fail=1; }
  grep -q 'o/alpha' "$GH_LOG" && { echo "FAIL --project beta read alpha's repo"; fail=1; }
  grep -q -- '-R o/beta' "$GH_LOG" || { echo "FAIL --project beta did not read beta's repo"; fail=1; }
  sout=$(PROJECTS_JSON=$work/lean.json PS=ps-lean.json cl --all-projects 2>&1)
  [ "$(grep '^PROJECT ' <<<"$sout" | tr '\n' ' ')" = "PROJECT alpha PROJECT beta " ] || { echo "FAIL --all-projects PROJECT lines"; fail=1; }
  [ "$(grep -c '^TOTAL ' <<<"$sout")" = 2 ] && grep -q '^CLOSE ' <<<"$sout" || { echo "FAIL --all-projects did not run alpha and beta"; fail=1; }
  PROJECTS_JSON=$work/projects.json cl --all-projects --project beta > /dev/null 2>&1 && { echo "FAIL --all-projects with --project ran"; fail=1; }
  # One failed project fails the --all-projects run, and the other project still runs.
  jq 'del(.projects.beta.git_dir)' "$work/lean.json" > "$work/betabad.json"
  sout=$(PROJECTS_JSON=$work/betabad.json PS=ps-lean.json cl --all-projects 2>&1) && { echo "FAIL --all-projects exits 0 when beta fails"; fail=1; }
  grep -q '^TOTAL ' <<<"$sout" || { echo "FAIL --all-projects did not run alpha when beta fails"; fail=1; }
  # The daily run may act by rule, but --run-scoped needs the owner in chat.
  if CLEANUP_KIND=daily WL_SCOPE=bound cl --run-scoped > /dev/null 2>&1; then
    echo "FAIL CLEANUP_KIND=daily did not refuse --run-scoped"; fail=1
  fi
  return $fail
}

t_items() {
  local fail=0 name want got l
  cp -r "$FIX" "$work/g/items/fix"; export FIX="$work/g/items/fix" # this group adds item fixtures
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

t_ledger() {
  local fail=0 name want got l
  # The ledger: one line per workspace verdict and per REMOVE line, 7 fields,
  # appended, never rewritten. A bad CLEANUP_KIND stops the run.
  rm -f "$CLEANUP_LEDGER"; lean_run > /dev/null 2>&1; cp "$CLEANUP_LEDGER" "$work/ledger1"
  CLEANUP_KIND=load lean_run > /dev/null 2>&1
  want=$(( $(wc -l < "$lean/expect") + $(wc -l < "$lean/expect-retire0") ))
  if [ "$(wc -l < "$work/ledger1" | tr -d ' ')" = "$want" ] && [ "$(head -n "$want" "$CLEANUP_LEDGER")" = "$(cat "$work/ledger1")" ] \
    && [ "$(wc -l < "$CLEANUP_LEDGER" | tr -d ' ')" = $((want * 2)) ] && awk -F'\t' 'NF != 10 {exit 1}' "$CLEANUP_LEDGER" \
    && grep -q $'\tmanual\ttracked\tkeep\t1 tracked-file changes\t-\t-\talpha\t-\t-$' "$work/ledger1" \
    && grep -q $'\tload\tnolive\tretire\tdetached\t-\tdry-run\talpha\tdone\tretired$' "$CLEANUP_LEDGER" \
    && ! CLEANUP_KIND=x lean_run > /dev/null 2>&1; then
    echo "ok ledger: $want lines per dry run, appended"
  else echo "FAIL ledger"; fail=1; fi
  return $fail
}

t_background() {
  local fail=0 name want got l
  # --apply in the background, as the skill runs it: the log ends with DONE.
  rm -f "$CLEANUP_LEDGER"
  bash "$dir/cleanup.sh" --apply > "$work/apply.log" 2>&1 &
  wait $!
  done_line="DONE $(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ') closed, 0 failed, $(wc -l < "$work/expect-retire0" | tr -d ' ') retired"
  [ "$(grep -c $'\tclose-terminal\t[^\t]*\t[^\t]*\tok\t' "$CLEANUP_LEDGER")" = "$(awk '$2 == "CLOSE"' "$work/expect" | wc -l | tr -d ' ')" ] || { echo "FAIL ledger close-terminal lines after --apply"; fail=1; }
  [ "$(tail -1 "$work/apply.log")" = "$done_line" ] && echo "ok background apply log ends: $done_line" || { echo "FAIL apply log last line: $(tail -1 "$work/apply.log")"; fail=1; }
  rm -f "$CLOSE_LOG"
  return $fail
}

t_load() {
  local fail=0 name want got l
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
  return $fail
}

t_closed() {
  local fail=0 name want got l
  # A workspace whose terminal close_done.py closed has no agent row. It retires like one whose agents are
  # all done, and keeps the worker_done kind: a `kind: pr` with no MERGED PR stays.
  jq '(.result.worktrees[] | select(.path | endswith("/nopr") or endswith("/detached"))) |= (.agents = [] | .liveTerminalCount = 0)' "$FIX/ps-lean.json" > "$FIX/ps-closed.json"
  closedrun() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; PS=ps-closed.json lean_run 2>/dev/null | awk '$1 == "RETIRE" && ($2 == "nopr" || $2 == "detached") {print $2}' | sort | tr '\n' ' '; }
  mkdir -p "$BOT_HOME/logs"; rm -f "$BOT_HOME/logs/closed.tsv"
  [ "$(closedrun)" = "detached " ] && echo "ok no closed list: no agent row retires no branch with no PR" || { echo "FAIL no closed list: $(closedrun)"; fail=1; }
  printf '%s\treport\n%s\tpr\n' "$lean/ws/nopr" "$lean/ws/detached" > "$BOT_HOME/logs/closed.tsv"
  [ "$(closedrun)" = "nopr " ] && echo "ok closed report retires, closed kind pr with no MERGED PR stays" || { echo "FAIL closed list: $(closedrun)"; fail=1; }
  # A line there says nothing about a workspace that still has an agent row: its agent state and kind count.
  verdict() { cp "$work/ledger-seed" "$CLEANUP_LEDGER"; lean_run 2>/dev/null | awk -v n="$1" '$2 == n && $1 ~ /^(CLOSE|KEEP)$/ {print $1}'; }
  printf '%s\treport\n' "$lean/ws/nopridle" > "$BOT_HOME/logs/closed.tsv"
  [ "$(verdict nopridle)" = KEEP ] && echo "ok closed list: an idle agent row still holds its workspace" || { echo "FAIL closed list hides an idle agent: $(verdict nopridle)"; fail=1; }
  printf '%s\tpr\n' "$lean/ws/detached" > "$BOT_HOME/logs/closed.tsv"
  [ "$(verdict detached)" = CLOSE ] && echo "ok closed list: its kind does not replace that of a live agent row" || { echo "FAIL closed list kind on an agent row: $(verdict detached)"; fail=1; }
  rm -f "$BOT_HOME/logs/closed.tsv"
  return $fail
}

t_rmsha() {
  local fail=0 sha
  # A remove line in the ledger has the HEAD sha of the workspace, read before
  # the rm (the fake rm moves the folder away, as the real one deletes it).
  sha=$(g -C "$rmsha/ws/prhead" rev-parse --short HEAD)
  cp "$work/ledger-seed" "$CLEANUP_LEDGER"
  PROJECTS_JSON=$work/rmsha.json PS=ps-rmsha.json RM_MOVE=1 bash "$dir/cleanup.sh" --apply --remove > /dev/null 2>&1
  grep -q $'\tprhead\tremove\tdetached, held 8d\t'"$sha"$'\tok\talpha\tretired\tremoved$' "$CLEANUP_LEDGER" \
    && echo "ok ledger remove line has the HEAD sha" || { echo "FAIL ledger remove line sha:"; grep $'\tremove\t' "$CLEANUP_LEDGER" | head -3; fail=1; }
  return $fail
}

# The fake rm moves the folder it removes, so that check gets a root of its own
# that holds one worktree at the prhead commit.
rmsha="$work/rmsha"
g -C "$work/clone" worktree add -q --detach "$rmsha/ws/prhead" prhead
jq --arg r "$rmsha/ws" '.projects.alpha.ws_root = $r' "$work/alpha.json" > "$work/rmsha.json"
jq --arg f "$work/ws/prhead" --arg t "$rmsha/ws/prhead" '.result.worktrees |= [.[] | select(.path == $f) | .path = $t]' \
  "$FIX/ps.json" > "$FIX/ps-rmsha.json"

# A lean alpha for checks that do not read the whole matrix: six of its
# workspaces, with the same fake git fixtures (keyed by folder name), ps rows
# and expected verdicts.
lean="$work/lean"
for n in merged detached nopr nopridle nolive tracked; do
  mkdir -p "$lean/ws/$n"; grep "^$n " "$work/expect" >> "$lean/expect"
done
printf '%s\n' detached merged nolive nopr > "$lean/expect-retire0"
jq --arg r "$lean/ws" '.projects.alpha.ws_root = $r' "$work/projects.json" > "$work/lean.json"
jq '{live_terminal_max, projects: {alpha: .projects.alpha}}' "$work/lean.json" > "$work/lean-alpha.json"
jq --arg f "$work/ws/" --arg t "$lean/ws/" --rawfile e "$lean/expect" '($e | split("\n") | map(split(" ")[0])) as $names
  | .result.worktrees |= [.[] | select((.path | startswith($f)) and (.path[($f | length):] | IN($names[]))) | .path |= $t + .[($f | length):]]' \
  "$FIX/ps.json" > "$FIX/ps-lean.json"
lean_run() { PROJECTS_JSON=$work/lean-alpha.json PS=${PS:-ps-lean.json} bash "$dir/cleanup.sh" "$@"; }

fail=0 pids=()
groups="dry scoped scopedapply apply busy remove hold closefail stops projects items ledger background load closed rmsha"
for n in $groups; do
  mkdir -p "$work/g"; ( iso "$n"; "t_$n" ) > "$work/g/$n.out" 2>&1 &
  pids+=($!)
done
i=0
for n in $groups; do
  wait "${pids[$i]}" || { fail=1; echo "FAIL group $n"; }
  cat "$work/g/$n.out"; i=$((i + 1))
done
[ "$fail" = 0 ] && echo "ok cases pass"
exit $fail
