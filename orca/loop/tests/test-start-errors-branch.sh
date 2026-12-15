#!/bin/bash
# Cases of start.sh: worker start errors and the derived branch name.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

use_recording_orca
export PROJECTS_JSON=$T/projects.json
# A chat came back instead of a terminal: no worker, and the ticket lock is dropped.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"structured","handle":"structworker_x"}}}}' > "$T/create-out"; rm -f "$T/rm-args"
rm -rf "$T/start-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>&1
check "chat instead of terminal: exit 1, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "1:none"
check "chat instead of terminal: lock dropped" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
check "chat instead of terminal: the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
# Owner rule 2026-12-01: a terminal outcome whose handle is no term_ handle (e.g. a chat session) is no terminal. No worker, the lock is dropped, and the new workspace is removed.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"orca_session_id:abc"}}}}' > "$T/create-out"; rm -f "$T/rm-args"
rm -rf "$T/start-args" "$T/locks"; START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>&1
check "chat handle (no term_): exit 1, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "1:none"
check "chat handle (no term_): lock dropped" "$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" dropped
check "chat handle (no term_): the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
# worker-start fails: exit 1, the lock is dropped, and the message names the workspace left behind.
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
touch "$T/start-fails"; rm -rf "$T/locks" "$T/rm-args"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 > "$T/out" 2>&1
check "worker-start fails: exit 1, lock dropped" "$?:$( [ -d "$T/locks/652" ] && echo kept || echo dropped)" "1:dropped"
check "worker-start fails: the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/y --force "
rm -f "$T/start-fails"
# A warning on stderr from worktree create does not break the JSON read: the worker starts.
touch "$T/create-warn"; rm -f "$T/start-args" "$T/rm-args"
bash "$HERE/start.sh" --project alpha 7 "$T/spec" >/dev/null 2>&1
check "create warns on stderr: the worker starts in its terminal" "$(grep -A1 -x -- --terminal "$T/start-args" 2>/dev/null | tail -1)" term_cli
check "create warns on stderr: nothing removed" "$( [ -f "$T/rm-args" ] && echo removed || echo kept)" kept
rm -f "$T/create-warn"
rm "$BOT_HOME/rules-alpha.txt"
rm -f "$T/start-args"; bash "$HERE/start.sh" --project alpha - "$T/spec" >/dev/null 2>&1
check "a missing worker_rules file: exit 2, no start" "$?:$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"

# Branch derivation helper (branch_name.py) and --branch passed to orca worktree create:
check "branch_name: type:bug -> fix" "$(python3 -I "$HERE/branch_name.py" --ticket 42 --title "Missing data line" --labels "type:bug")" "fix/42-missing-data-line"
# One real CLI run above. The other cases go through branch_name.main() in one process: name|title|labels|want.
ran=0
while IFS='|' read -r name got want; do ran=$((ran + 1)); check "branch_name: $name" "$got" "$want"; done < <(python3 -I -c '
import contextlib, io, sys; sys.path.insert(0, sys.argv[1]); import branch_name
for line in sys.stdin:
    name, title, labels, want = line.rstrip("\n").split("|")
    with contextlib.redirect_stdout(io.StringIO()) as out: branch_name.main(["--ticket", "42", "--title", title, "--labels", labels])
    print(name, out.getvalue().strip(), want, sep="|")
' "$HERE" <<'CASES'
type:feature -> feat|Add generic count tool|type:feature,P1|feat/42-add-generic-count-tool
type:docs -> docs|Update hook guide docs|type:docs|docs/42-update-hook-guide-docs
type:nit -> chore|Clean up old test|type:nit|chore/42-clean-up-old-test
type:planning -> docs|Plan new rollout steps|type:planning|docs/42-plan-new-rollout-steps
missing type label defaults to feat|Handle edge case here|P1|feat/42-handle-edge-case-here
short title padded to 3 words|Fix typo|type:bug|fix/42-fix-typo-work
8 words trimmed to 6|one two three four five six seven eight|type:feature|feat/42-one-two-three-four-five-six
long 6 words trimmed to <= 50 chars|aaaaaaaa bbbbbbbb cccccccc dddddddd eeeeeee fffffff|type:feature|feat/42-aaaaaaaa-bbbbbbbb-cccccccc-dddddddd-eeeeeee
leading digits get letter word|2026 audit check|type:nit|chore/42-task-2026-audit-check
non-ASCII normalized to ASCII|Fix café résumé parsing|type:bug|fix/42-fix-cafe-resume-parsing
empty title padded to 3 words||type:nit|chore/42-work-item-task
ultra-long 3 words <= 50 char slug|implement supercalifragilisticexpialidocious internationalization troubleshooting|type:feature|feat/42-implement-supercalifragilistic-internationalizatio
CASES
)
check "branch_name: every batched case ran" "$ran" 12

# start.sh passes --branch <derived> while keeping --name loop-... for the folder:
echo "Alpha rule: read ALPHA.md first." > "$BOT_HOME/rules-alpha.txt"
echo '{"labels":[{"name":"type:feature"}],"title":"Enforce branch naming rules via guard"}' > "$T/issue-json"
rm -rf "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha 7 "$T/spec" 652 652 >/dev/null 2>>"$T/err"
check "start.sh ticket: passes derived --branch" "$(grep -A1 -x -- --branch "$T/create-args" | tail -1)" "feat/652-enforce-branch-naming-rules-via-guard"
check "start.sh ticket: keeps loop-652-* --name" "$(grep -A1 -x -- --name "$T/create-args" | tail -1 | grep -c '^loop-652-')" 1
rm -rf "$T/create-args" "$T/locks"
START_LOCKS="$T/locks" bash "$HERE/start.sh" --project alpha - "$T/adversarial.txt" pr-701 >/dev/null 2>>"$T/err"
check "start.sh pr-<n>: passes conforming --branch" "$(grep -A1 -x -- --branch "$T/create-args" | tail -1)" "chore/701-review-pull-request"
check "start.sh pr-<n>: keeps loop-pr701-* --name" "$(grep -A1 -x -- --name "$T/create-args" | tail -1 | grep -c '^loop-pr701-')" 1

[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
