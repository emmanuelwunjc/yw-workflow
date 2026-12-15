#!/bin/bash
# Cases of slot.sh, precheck.sh and slots.py run from other folders or with two projects.
. "$(dirname "$0")/free_test_lib.sh"

# slot.sh runs after the sweep links its own branch, so that branch is in WORKERS: SLOTS 0 may start, -1 may not.
# Two overlapping sweeps (review of 2026-11-24): per-ticket locks let them start one worker over the cap.
GQL=$T/gql-w8.json START_LOCKS=$T/held bash "$D/slot.sh" 107 >/dev/null || { echo "FAIL: slot must pass at 8/8 (own branch counted)"; fail=1; }
want "slot: 9 workers after linking, the start stops" "$(GQL=$T/gql-w9.json START_LOCKS=$T/held bash "$D/slot.sh" 108; echo "exit $?")" \
  "$(printf 'WORKERS: 9/8 LIVE: 0 () no slot, start nothing\nexit 1')"
GQL=$T/gql-w2.json PS=$T/ps-7.json START_LOCKS=$T/held bash "$D/slot.sh" 101 >/dev/null && { echo "FAIL: slot must count live work (2 + 7 > 8)"; fail=1; }
GQL_FAIL=1 bash "$D/slot.sh" 20 >/dev/null 2>&1 && { echo "FAIL: slot must fail when free_tickets.sh fails"; fail=1; }
ORCA_FAIL=1 bash "$D/slot.sh" 20 >/dev/null 2>&1 && { echo "FAIL: slot must fail when orca fails"; fail=1; }
PRS=$T/prs7.json bash "$D/slot.sh" 20 >/dev/null && { echo "FAIL: slot must fail on the PR cap (no SLOTS line)"; fail=1; }
# Review NIT 2: no ticket, two tickets, a word, or a ticket on no TAKEN line with no PR starts nothing.
for a in "" "107 108" abc 999 21; do
  GQL=$T/gql-w8.json START_LOCKS=$T/held bash "$D/slot.sh" $a >/dev/null 2>&1 && { echo "FAIL: slot.sh '$a' must exit 1"; fail=1; }
done
# Run from another folder (sweep run 97, 2026-11-24: a status script called by a relative path cd'd into the
# repo, so slots.py was not found, exit 2, and no worker started). The absolute path works from any folder.
want "slots.py by its absolute path from a temp folder" "$(cd "$T" && START_LOCKS=$T/held python3 -I "$D/slots.py" | grep '^SLOTS')" "SLOTS: 7"
out=$(cd "$D/.." && bash loop/precheck.sh 2>&1; echo "exit $?")
want "precheck.sh by a relative path still runs slots.py" "$out" "exit 0"
# slots.py with no free_tickets.sh beside it (a lone copy): one hint line before the error, exit nonzero.
mkdir "$T/lone" && cp "$D/slots.py" "$D/projects.py" "$T/lone/"
out=$(cd "$T" && python3 -I lone/slots.py 2>&1) && { echo "FAIL: a lone slots.py must exit nonzero"; fail=1; }
want "hint line first when slots.py cannot read free_tickets.sh" "$(head -1 <<<"$out")" \
  "slots.py: run it by its absolute path, e.g. ~/code/yw-workflow/orca/loop/slots.py"
# A wrong relative path never runs slots.py, so only python's own error shows: exit nonzero.
(cd "$T" && python3 -I loop/slots.py >/dev/null 2>&1) && { echo "FAIL: a wrong relative path must exit nonzero"; fail=1; }

# Two projects (#243): each script reads the named project, and refuses to guess when none is named.
export PROJECTS_JSON=$T/projects.json
for c in "bash $D/free_tickets.sh" "python3 -I $D/slots.py"; do
  out=$($c 2>&1) && { echo "FAIL: $c with two projects and no --project must exit nonzero"; fail=1; }
  grep -q '^FREE' <<<"$out" && { echo "FAIL: $c with two projects and no --project printed a FREE line"; fail=1; }
done
bash "$D/slot.sh" 20 >/dev/null 2>&1 && { echo "FAIL: slot.sh with two projects and no --project must exit 1"; fail=1; }
: > "$T/gh.log"
want "--project beta: beta's worker cap" "$(bash "$D/free_tickets.sh" --project beta | grep '^WORKERS')" "WORKERS: 1/5"
want "--project beta: gh reads beta's repo only" "$(grep -c 'o/alpha\|name=alpha' "$T/gh.log"):$(grep -c 'o/beta\|name=beta' "$T/gh.log")" "0:5"
want "--project alpha: alpha's worker cap" "$(bash "$D/free_tickets.sh" --project alpha | grep '^WORKERS')" "WORKERS: 1/8"
# LIVE counts only the workspaces under the named project's root: f is beta's, a h i m are alpha's.
want "--project beta: LIVE reads beta's workspace root" \
  "$(PS=$T/ps-live.json START_LOCKS=$T/held python3 -I "$D/slots.py" --project beta | grep '^LIVE')" "LIVE: 1 (f)"
want "slot.sh --project beta <n>: 5 - 1 - 1" "$(PS=$T/ps-live.json START_LOCKS=$T/held bash "$D/slot.sh" --project beta 20)" "SLOTS: 3"
want "precheck.sh --project beta passes" "$(START_LOCKS=$T/held bash "$D/precheck.sh" --project beta; echo "exit $?")" "exit 0"
want "an unknown project: exit 2" "$(bash "$D/free_tickets.sh" --project gamma >/dev/null 2>&1; echo $?)" 2
# labels.work may be a list of prefixes (yw-workflow, #251: bug, enhancement, slice:...). #23 (bug) is then
# a work ticket, ranked with the other slices by number, and no NO SLICE line is left.
jq '.projects.alpha.labels.work = ["slice:", "bug"]' "$T/alpha.json" > "$T/list.json"
out=$(PROJECTS_JSON=$T/list.json bash "$D/free_tickets.sh" 2>&1)
want "labels.work as a list: each prefix is a work label" "$(grep '^FREE\|^NO SLICE' <<<"$out")" \
  "$(printf 'FREE: #5\nFREE: #10\nFREE: #12\nFREE: #3\nFREE: #23\nFREE: #30')"
unset BOT_HOME
out=$(python3 -I "$D/slots.py" --project alpha 2>&1) && { echo "FAIL: slots.py with no BOT_HOME must exit nonzero"; fail=1; }
grep -q 'BOT_HOME is not set' <<<"$out" || { echo "FAIL: slots.py must name the missing BOT_HOME, got: $out"; fail=1; }
exit $fail
