#!/bin/bash
# Cases of free_tickets.sh: FREE, TAKEN, shared_files, nits, PR cap, GraphQL error, taxonomy, PLAN-WAIT.
. "$(dirname "$0")/free_test_lib.sh"

out=$(bash "$D/free_tickets.sh"); echo "$out" | sed 's/^/  /'
want "FREE: mvp by number, then other slices, nits wait, each rule drops its ticket" \
  "$(grep '^FREE' <<<"$out")" "$(printf 'FREE: #5\nFREE: #10\nFREE: #12\nFREE: #3\nFREE: #30')"
want "NO SLICE: only the open ticket with no slice label" "$(grep '^NO SLICE' <<<"$out")" "NO SLICE: #23"
want "BUSY: files of open PRs and of a taken branch with no PR" "$(grep '^BUSY' <<<"$out")" \
  "$(printf 'BUSY: scripts/a.py PR #60\nBUSY: scripts/b.py #20 branch ticket-20')"
want "WORKERS: a linked branch with no PR is one worker" "$(grep '^WORKERS' <<<"$out")" "WORKERS: 1/8"

# shared_files: a BUSY file on the list prints as SHARED (no clash). Its ticket stays free all the same.
jq '.projects.alpha.shared_files = ["scripts/a.py"]' "$T/alpha.json" > "$T/shared.json"
out_s=$(PROJECTS_JSON=$T/shared.json bash "$D/free_tickets.sh")
want "SHARED: a shared_files path is no BUSY file" "$(grep -E '^(BUSY|SHARED)' <<<"$out_s")" \
  "$(printf 'SHARED: scripts/a.py PR #60\nBUSY: scripts/b.py #20 branch ticket-20')"
want "SHARED: the FREE list does not change" "$(grep '^FREE' <<<"$out_s")" "$(grep '^FREE' <<<"$out")"

# Nits wait while another ticket is free, also with no worker (no #20).
jq '[.[] | .data.repository.issues.nodes |= map(select(.number != 20))]' "$T/gql.json" > "$T/gql-0.json"
want "a nit waits while 5 others are free" "$(GQL=$T/gql-0.json lines FREE)" \
  "$(printf 'FREE: #5\nFREE: #10\nFREE: #12\nFREE: #3\nFREE: #30')"
# Nits start only when nothing else is free.
jq '[.[] | .data.repository.issues.nodes |= map(select(.number as $n | [3,5,10,12,30] | index($n) | not))]' \
  "$T/gql.json" > "$T/gql-nits.json"
want "a nit starts when nothing else is free" "$(GQL=$T/gql-nits.json lines FREE)" "FREE: #40"

# The worker cap limits what the sweep starts, never what this script lists (bug of 2026-11-24:
# 5 FREE lines, all dropped for clashes or owner waits, hid 27 more). 1 worker, 8 free: all 8 print.
jq --slurpfile x <(for b in 50 51 52; do iss $b slice:mvp-chat; done) \
  '.[1].data.repository.issues.nodes += $x' "$T/gql.json" > "$T/gql-8.json"
want "1 worker, 8 free tickets: all 8 FREE lines, best first" "$(GQL=$T/gql-8.json lines 'WORKERS\|FREE')" \
  "$(printf 'WORKERS: 1/8\nFREE: #5\nFREE: #10\nFREE: #12\nFREE: #50\nFREE: #51\nFREE: #52\nFREE: #3\nFREE: #30')"
want "TAKEN: every linked branch, with or without a PR" "$(lines TAKEN)" "$(printf 'TAKEN: #20 ticket-20\nTAKEN: #21 feat/x PR #60')"
want "8 workers run: WORKERS 8/8 and all 5 FREE lines" "$(GQL=$T/gql-w8.json lines 'WORKERS\|FREE')" \
  "$(printf 'WORKERS: 8/8\nFREE: #5\nFREE: #10\nFREE: #12\nFREE: #3\nFREE: #30')"
GQL=$T/gql-w8.json START_LOCKS=$T/held bash "$D/precheck.sh" >/dev/null && { echo "FAIL: precheck must fail when 8 workers run"; fail=1; }
[ -n "$(PRS=$T/prs6.json lines FREE)" ] || { echo "FAIL: 6 PRs wait, FREE lines must still print"; fail=1; }
want "7 PRs wait: a CAP line and no FREE line" "$(PRS=$T/prs7.json bash "$D/free_tickets.sh")" \
  "CAP: 7 open PRs, more than 6: start nothing"
# A GraphQL error stops the script: a ticket it could not read is never FREE.
jq '.[0].errors = [{"type":"FORBIDDEN"}]' "$T/gql.json" > "$T/gql-err.json"
out=$(GQL=$T/gql-err.json bash "$D/free_tickets.sh" 2>/dev/null) && { echo "FAIL: a GraphQL error must exit non-zero"; fail=1; }
[ -z "$(grep '^FREE' <<<"$out")" ] || { echo "FAIL: a GraphQL error must print no FREE line"; fail=1; }

# precheck.sh passes on a FREE line, fails on the PR cap, and passes with a PRECHECK ERROR line on a failure.
bash "$D/precheck.sh" >/dev/null || { echo "FAIL: precheck must pass when a ticket is free"; fail=1; }
PRS=$T/prs7.json bash "$D/precheck.sh" >/dev/null && { echo "FAIL: precheck must fail when 7 PRs wait"; fail=1; }
jq '[.[] | .data.repository.issues.nodes |= map(select(.number == 20))]' "$T/gql.json" > "$T/gql-none.json"
GQL=$T/gql-none.json bash "$D/precheck.sh" >/dev/null && { echo "FAIL: precheck must fail with slots but no FREE line"; fail=1; }
out=$(GQL_FAIL=1 bash "$D/precheck.sh") || { echo "FAIL: precheck must pass when free_tickets.sh fails"; fail=1; }
grep -q '^PRECHECK ERROR: slots.py failed.*free_tickets.sh failed' <<<"$out" || { echo "FAIL: precheck must name the failure, got: $out"; fail=1; }
# 4-axis taxonomy: P0 > P1 > P2 > unprioritized (mvp < other < nits), and skip P3, type:planning, blocked, needs-owner, tracker.
jq '.projects.alpha.labels = {"work": "type:", "skip": []}' "$T/alpha.json" > "$T/tax.json"
{ iss 200 P2,type:feature
  iss 201 P0,type:bug
  iss 202 P1,type:feature
  iss 203 type:docs
  iss 204 P3,type:nit
  iss 205 P0,type:planning
  iss 206 P0,type:bug,blocked
  iss 207 P0,type:bug,needs-owner
  iss 208 P0,type:feature,tracker
} | page | jq -s . > "$T/gql-tax.json"
want "4-axis priority order P0 > P1 > P2 > unprioritized and skips P3/planning/blocked/needs-owner/tracker" \
  "$(PROJECTS_JSON=$T/tax.json GQL=$T/gql-tax.json PRS=$T/prs.json lines FREE)" \
  "$(printf 'FREE: #201\nFREE: #202\nFREE: #200\nFREE: #203')"
jq '.projects.alpha.labels.priority = ["P1", "P0"]' "$T/tax.json" > "$T/tax-custom.json"
want "4-axis custom labels.priority overrides order" \
  "$(PROJECTS_JSON=$T/tax-custom.json GQL=$T/gql-tax.json PRS=$T/prs.json lines FREE)" \
  "$(printf 'FREE: #202\nFREE: #201\nFREE: #200\nFREE: #203')"

# Ticket-Plan Review hold gate (needs-plan-review): P1 + area:* + needs-plan-review prints PLAN-WAIT and stays out of FREE;
# removing needs-plan-review releases the ticket into FREE; slots.py handles PLAN-WAIT lines without miscounting.
jq '.projects.alpha.labels = {"work": "area:", "skip": []}' "$T/alpha.json" > "$T/plan-hold.json"
iss 210 P1,area:skills,needs-plan-review | page | jq -s . > "$T/gql-plan-held.json"
iss 210 P1,area:skills | page | jq -s . > "$T/gql-plan-free.json"
out_ph=$(PROJECTS_JSON=$T/plan-hold.json GQL=$T/gql-plan-held.json PRS=$T/prs.json bash "$D/free_tickets.sh")
want "PLAN-WAIT holds P1 + area:* + needs-plan-review out of FREE" \
  "$(grep -E '^(PLAN-WAIT|FREE):' <<<"$out_ph")" \
  "PLAN-WAIT: #210 (needs-plan-review)"
out_slots_ph=$(BOT_HOME=$T/home PROJECTS_JSON=$T/plan-hold.json GQL=$T/gql-plan-held.json PRS=$T/prs.json START_LOCKS=$T/held python3 -I "$D/slots.py")
want "slots.py handles PLAN-WAIT lines cleanly without miscounting SLOTS" \
  "$(grep -E '^(PLAN-WAIT|SLOTS):' <<<"$out_slots_ph")" \
  "$(printf 'PLAN-WAIT: #210 (needs-plan-review)\nSLOTS: 8')"
out_pf=$(PROJECTS_JSON=$T/plan-hold.json GQL=$T/gql-plan-free.json PRS=$T/prs.json bash "$D/free_tickets.sh")
want "removing needs-plan-review releases ticket into FREE" \
  "$(grep -E '^(PLAN-WAIT|FREE):' <<<"$out_pf")" \
  "FREE: #210"
exit $fail
