#!/bin/bash
# Cases of start.sh: projects, the pinned worker CLI terminal, model presets, trial and failover.
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=start_test_lib.sh
. "$here/start_test_lib.sh"

# Projects (#243): the worker starts in the named project's Orca repo, with the loop rules and the project's own rules in its brief. Two projects and no --project starts nothing.
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
rm -f "$T/start-args"; bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>>"$T/err"
check "alpha: the Orca repo of alpha" "$(grep -A1 -x -- --repo "$T/create-args" | tail -1)" "id:rid-alpha"
check "alpha: the brief starts with the spec" "$(grep -c -x 'fix #652' "$T/start-args")" 1
check "alpha: the brief holds the loop rules" "$(grep -c 'Standing rules for every loop worker' "$T/start-args")" 1
check "alpha: the brief holds alpha's own rules" "$(grep -c 'Alpha rule: read ALPHA.md first.' "$T/start-args")" 1
export PROJECTS_JSON=$T/projects.json
rm -f "$T/start-args"; bash "$HERE/start.sh" --project beta - "$T/spec" >/dev/null 2>>"$T/err"
check "--project beta: the Orca repo of beta" "$(grep -A1 -x -- --repo "$T/create-args" | tail -1)" "id:rid-beta"
check "--project beta: no alpha rules" "$(grep -c 'Alpha rule' "$T/start-args")" 0
rm -f "$T/start-args"; bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>&1
check "two projects and no --project: exit 2, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"
# Owner rule 2026-11-30: each worker runs as a claude CLI terminal. The start makes the workspace with the CLI in a terminal, then starts the worker in that terminal. worker-start --agent opens a chat.
use_recording_orca
rm -f "$T/start-args"; bash "$HERE/start.sh" --project alpha 7 "$T/spec" > "$T/out" 2>>"$T/err"
check "terminal: create asks for the pinned CLI in a terminal" "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort medium --surface terminal')" 1
check "terminal: create makes a top-level workspace" "$(grep -c -x -- --no-parent "$T/create-args")" 1
check "terminal: worker-start uses that terminal" "$(grep -A1 -x -- --terminal "$T/start-args" | tail -1)" term_cli
check "terminal: worker-start opens no chat (no --agent)" "$(grep -c -x -- --agent "$T/start-args")" 0
check "terminal: the item link stays" "$(grep -A1 -x -- --item "$T/start-args" | tail -1)" 7
check "terminal: prints dispatchId and workspace" "$(grep -c -e '^dispatchId=d$' -e '^workspace=/w/y$' "$T/out")" 2
# Active preset agy-week keeps the pinned Claude worker without editing start.sh.
python3 "$HERE/../../tools/yw_models.py" use agy-week --no-automations >/dev/null
rm -f "$T/create-args"; bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
check "agy-week preset: create keeps the pinned claude sonnet medium terminal" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort medium --surface terminal')" 1
# Reviewer starts (pr-<n>) use the reviewer role, separate from the worker role.
python3 "$HERE/../../tools/yw_models.py" set reviewer claude opus - terminal >/dev/null
rm -rf "$T/create-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "pr-<n> start uses reviewer role flags" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model opus --surface terminal')" 1
# Hybrid preset rotates evenly across worker pool even with $3 empty and missing $LOCKS; reviewer stays antigravity.
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" use hybrid --no-automations >/dev/null
rm -rf "$T/locks"
agents_seq=""
for step in 1 2; do
  rm -f "$T/create-args"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
  agents_seq="$agents_seq $(grep -A1 -x -- --agent "$T/create-args" | tail -1)"
done
rm -f "$T/create-args"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
hyb_rev=$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal')
for step in 3 4; do
  rm -f "$T/create-args"
  START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>>"$T/err"
  agents_seq="$agents_seq $(grep -A1 -x -- --agent "$T/create-args" | tail -1)"
done
check "hybrid preset: consecutive worker starts stay pinned to claude (no role pool)" \
  "$(echo "$agents_seq" | xargs)" "claude claude claude claude"
check "hybrid preset: pr-<n> reviewer stays antigravity gemini-4-hydrogen medium terminal" "$hyb_rev" 1
rm -f "$HOME/.yw-models.json"
# Pinned worker ignores builder-ab trial and stays on claude sonnet medium; --quota anthropic failover flips to antigravity
cat > "$T/trial-projects.json" <<J
{"projects": {
  "twenty": {"repo": "o/twenty", "orca_repo_id": "rid-twenty"},
  "beta":   {"repo": "o/beta",   "orca_repo_id": "rid-beta"}}}
J
ORIG_PROJECTS_JSON=$PROJECTS_JSON
export PROJECTS_JSON=$T/trial-projects.json
python3 "$HERE/../../tools/yw_models.py" use claude --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" trial start builder-ab >/dev/null
echo '{"result":{"worktree":{"path":"/w/y","branch":"refs/heads/ticket-101"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
rm -rf "$T/locks" "$T/create-args" "$T/start-args" "$BOT_HOME/logs"
bash "$HERE/start.sh" --project twenty 101 "$T/spec" >/dev/null 2>>"$T/err"
check "pinned twenty worker ignores trial and uses claude sonnet medium" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent claude --model sonnet --effort medium --surface terminal')" 1
check "pinned twenty worker does not write builder-ab.log" \
  "$([ -f "$BOT_HOME/logs/builder-ab.log" ] && echo 1 || echo 0)" 0
python3 "$HERE/../../tools/yw_models.py" failover worker --quota anthropic --no-automations >/dev/null
rm -f "$T/create-args"
bash "$HERE/start.sh" --project twenty 102 "$T/spec" >/dev/null 2>>"$T/err"
check "failover --quota anthropic flips worker to antigravity hydrogen medium terminal" \
  "$(tr '\n' ' ' < "$T/create-args" | grep -c -- '--agent antigravity --model gemini-4-hydrogen --effort medium --surface terminal')" 1
python3 "$HERE/../../tools/yw_models.py" reset worker --no-automations >/dev/null
python3 "$HERE/../../tools/yw_models.py" trial stop >/dev/null
rm -f "$T/create-args" "$T/start-args" "$BOT_HOME/logs/builder-ab.log"
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"

export PROJECTS_JSON=$ORIG_PROJECTS_JSON
rm -f "$HOME/.yw-models.json" "$BOT_HOME/logs/builder-ab.log"

[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
