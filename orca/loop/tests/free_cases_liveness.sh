#!/bin/bash
# Cases of slots.py: LIVE count, DEAD tickets and start locks.
. "$(dirname "$0")/free_test_lib.sh"

# Live count (owner decision 2026-11-24): a working workspace of a project repo that is no review and on no TAKEN
# branch with no PR takes a slot. ws <name> <branch> <displayName> [state] [root] [archived] [taskTitle]
want "LIVE: working non-review workspaces of the project on no taken branch without a PR" \
  "$(PS=$T/ps-live.json bash -c "python3 -I '$D/slots.py'" | grep '^LIVE\|^SLOTS')" "$(printf 'LIVE: 4 (a, h, i, m)\nSLOTS: 3')"
# A cut ps list (result.truncated) may hide live work: the count fails.
jq '.result.truncated = true' "$T/ps-live.json" > "$T/ps-cut.json"
PS=$T/ps-cut.json python3 -I "$D/slots.py" >/dev/null 2>&1 && { echo "FAIL: slots must fail on a truncated ps list"; fail=1; }
# Sweeps of 2026-11-25: ps sets truncated when a paired host is not covered (hostScope.omittedHostIds), with
# every local row in the page (worktrees = totalCount). Loop workspaces are local, so the count goes on.
n=$(jq '.result.worktrees | length' "$T/ps-live.json")
jq --argjson n "$n" '.result.truncated = true | .result.totalCount = $n | .result.hostScope = {hostIds: ["local"], omittedHostIds: ["runtime:x"]}' \
  "$T/ps-live.json" > "$T/ps-omit.json"
want "an uncovered paired host with every local row in the page still counts" \
  "$(PS=$T/ps-omit.json python3 -I "$D/slots.py" 2>&1 | grep '^LIVE\|^SLOTS\|^slots:')" "$(printf 'LIVE: 4 (a, h, i, m)\nSLOTS: 3')"
jq '.result.totalCount += 1' "$T/ps-omit.json" > "$T/ps-omit-cut.json"
PS=$T/ps-omit-cut.json python3 -I "$D/slots.py" >/dev/null 2>&1 && { echo "FAIL: slots must fail when rows are cut (fewer than totalCount)"; fail=1; }

# Double count of 2026-11-24: 6 taken tickets, 3 live workspaces, 2 of them the workers of taken tickets
# (on ticket-104 and ticket-105, in the real ps shape). A workspace on a taken branch counts once: 8 - 6 - 1.
# #104 and #105 have no start lock: their workspace holds them.
mkdir "$T/held6" && for i in 20 101 102 103; do mkdir "$T/held6/$i"; done
{ ws mako refs/heads/ticket-104 "Fix ticket 104" working "" "" "Repo: o/alpha (~/code/alpha). Ticket: #104 (a..."
  ws koi refs/heads/ticket-105 "Fix chat short" working "" "" "Repo: o/alpha. Ticket: #105 (short list..."
  ws tope refs/heads/me/fix-demo-repo-status "Fix demo-repo status" working "" "" "Repo: none (bot home files under ~/.orca/bots/<bot>/skills/demo..."
} | psj > "$T/ps-dbl.json"
want "6 taken, 3 live of which 2 are taken workers: LIVE 1, SLOTS 1" \
  "$(GQL=$T/gql-w6.json PS=$T/ps-dbl.json START_LOCKS=$T/held6 python3 -I "$D/slots.py" | grep '^DEAD\|^LIVE\|^SLOTS')" \
  "$(printf 'LIVE: 1 (tope)\nSLOTS: 1')"
# A live bot-home helper on no taken branch counts (owner, 2026-11-24: it uses compute), next to 6 held tickets.
ws tope refs/heads/me/fix-demo-repo-status "Fix demo-repo status" working "" "" "Repo: none (bot home files under ~/.orca/bots/<bot>/skills/demo..." \
  | psj > "$T/ps-helper.json"
want "a live bot-home helper takes a slot: 8 - 6 - 1" \
  "$(GQL=$T/gql-w6.json PS=$T/ps-helper.json START_LOCKS=$T/held python3 -I "$D/slots.py" | grep '^LIVE\|^SLOTS')" \
  "$(printf 'LIVE: 1 (tope)\nSLOTS: 1')"
# Cutover (2026-11-25): a second bot runs this with its own BOT_HOME. A live workspace of the project that
# another bot started still takes a slot: the count reads workspaces by path, never by bot.
mkdir -p "$T/other-home" && echo '{"name": "Fake other bot"}' > "$T/other-home/bot.json"
want "another bot's live workspace takes a slot under this bot's BOT_HOME" \
  "$(BOT_HOME=$T/other-home GQL=$T/gql-w6.json PS=$T/ps-helper.json START_LOCKS=$T/held python3 -I "$D/slots.py" | grep '^LIVE\|^SLOTS')" \
  "$(printf 'LIVE: 1 (tope)\nSLOTS: 1')"
# 2 DEAD tickets free their slots: 6 taken, locks on 4, no workspace: 8 - 4 - 0.
want "2 DEAD tickets free their slots" \
  "$(GQL=$T/gql-w6.json START_LOCKS=$T/held6 python3 -I "$D/slots.py" | grep '^DEAD\|^LIVE\|^SLOTS')" \
  "$(printf 'DEAD: #104 ticket-104\nDEAD: #105 ticket-105\nLIVE: 0 ()\nSLOTS: 4')"
# Cutover (2026-11-25): a ticket another bot started under 3 hours ago has its start lock in that bot's home.
# It keeps its slot here too, or a sweep right after the cutover reads it as DEAD and may unlink its branch.
mkdir -p "$T/homes/other/locks/104" "$T/homes/stale/locks/105"; touch -t "$(date -v-4H +%Y%m%d%H%M 2>/dev/null || date -d '4 hours ago' +%Y%m%d%H%M)" "$T/homes/stale/locks/105"
want "a fresh start lock in another bot home keeps its ticket, a stale one does not" \
  "$(BOT_HOMES=$T/homes GQL=$T/gql-w6.json START_LOCKS=$T/held6 python3 -I "$D/slots.py" | grep '^DEAD\|^SLOTS')" \
  "$(printf 'DEAD: #105 ticket-105\nSLOTS: 3')"
# slot.sh <n>: the ticket the sweep just linked has no lock yet, and still holds its slot.
want "slot.sh <n> counts its own new link" \
  "$(GQL=$T/gql-w6.json START_LOCKS=$T/held6 python3 -I "$D/slots.py" 104 | grep '^DEAD\|^SLOTS')" \
  "$(printf 'DEAD: #105 ticket-105\nSLOTS: 3')"

# DEAD: a taken ticket with no PR, no working workspace on its branch or naming it, and no start lock under
# 3 hours old, and no live terminal on its branch. It frees its slot, and the line stays until someone
# unlinks the branch (review nit, 2026-11-24).
dead() { python3 -I "$D/slots.py" | grep '^DEAD' ; }
want "DEAD: #20 has no workspace and no start lock" "$(dead)" "DEAD: #20 ticket-20"
want "DEAD: a working workspace on the branch keeps it" "$(PS=$T/ps-live.json dead)" ""
ws q "" "Chore" working "" "" "Fix ticket #20 now" | psj > "$T/ps-name.json"
want "DEAD: a working agent that names #20 keeps it" "$(PS=$T/ps-name.json dead)" ""
ws d refs/heads/ticket-20 "Ticket 20" done | psj > "$T/ps-done.json"
want "DEAD: a done agent on the branch does not keep it" "$(PS=$T/ps-done.json dead)" "DEAD: #20 ticket-20"
# Review BLOCK 2 (2026-11-24): a worker that waits at its prompt is "done" with a live terminal. It keeps
# its ticket, whatever the agent state. A crashed one (terminalVerdict none) does not.
ws d refs/heads/ticket-20 "Ticket 20" done | jq -c '.terminalVerdict = "live"' | psj > "$T/ps-idle.json"
want "DEAD: a done agent with a live terminal on the branch keeps it" "$(PS=$T/ps-idle.json dead)" ""
ws d refs/heads/ticket-20 "Ticket 20" done | jq -c '.terminalVerdict = "none"' | psj > "$T/ps-crash.json"
want "DEAD: a done agent with no live terminal does not keep it" "$(PS=$T/ps-crash.json dead)" "DEAD: #20 ticket-20"
mkdir "$T/locks/20"
want "DEAD: a start lock under 3 hours old keeps it" "$(dead)" ""
touch -t "$(date -v-4H +%Y%m%d%H%M 2>/dev/null || date -d '4 hours ago' +%Y%m%d%H%M)" "$T/locks/20"
want "DEAD: a start lock over 3 hours old does not" "$(dead)" "DEAD: #20 ticket-20"
# Review BLOCK 1 (2026-11-24): a missing locks folder must not read as "every lock is gone" (8 DEAD, SLOTS 8).
out=$(GQL=$T/gql-w8.json START_LOCKS=$T/no/such python3 -I "$D/slots.py" 2>&1) && { echo "FAIL: a missing locks folder must exit nonzero"; fail=1; }
want "a missing locks folder: one error line, no DEAD and no SLOTS line" "$(grep -E '^(DEAD|SLOTS|slots:)' <<<"$out")" \
  "slots: no locks folder $T/no/such"
rmdir "$T/locks/20"
PS=$T/ps-7.json START_LOCKS=$T/held bash "$D/precheck.sh" >/dev/null && { echo "FAIL: precheck must fail at 1 worker + 7 live"; fail=1; }
for i in 1 2 3 4 5 6; do ws "l$i" "" "Fix $i"; done | psj > "$T/ps-6.json"
PS=$T/ps-6.json START_LOCKS=$T/held bash "$D/precheck.sh" >/dev/null || { echo "FAIL: precheck must pass at 1 worker + 6 live"; fail=1; }
out=$(ORCA_FAIL=1 bash "$D/precheck.sh") || { echo "FAIL: precheck must pass when orca fails"; fail=1; }
grep -q '^PRECHECK ERROR: slots.py failed' <<<"$out" && grep -q 'orca worktree ps failed' <<<"$out" || { echo "FAIL: precheck must name the orca failure, got: $out"; fail=1; }
exit $fail
