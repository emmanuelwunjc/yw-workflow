#!/bin/bash
# Cases of PASS holder: a file held only by PRs whose latest verdict is PASS.
. "$(dirname "$0")/free_test_lib.sh"

# PASS holder (twenty sweeps with free tickets and slots that started none): a file held only by PRs whose
# latest trusted verdict is PASS is no clash. PR 60 holds scripts/a.py, the branch of #20 scripts/b.py.
export PROJECTS_JSON=$T/alpha.json
echo '["scripts/b.py"]' > "$T/compare-ticket-20.json"
jq '(.[].data.repository.issues.nodes[] | select(.number == 5)).body = "Files: scripts/a.py"
  | (.[].data.repository.issues.nodes[] | select(.number == 10)).body = "Files: scripts/b.py"' "$T/gql.json" > "$T/gql-p.json"
holder() { passes "$(GQL=$T/gql-p.json PRS=${1:-$T/prs.json} bash "$D/free_tickets.sh" 2>&1)"; }
passed=$(printf 'PASSED: scripts/a.py PR #60\nPASS_HOLDER: #5 over PR #60')
reviews 60 PASS
want "PASS holder: its file is no clash, and the ticket that names it says so" "$(holder)" "$passed"
want "PASS holder: the BUSY lines do not change" "$(GQL=$T/gql-p.json lines BUSY)" \
  "$(printf 'BUSY: scripts/a.py PR #60\nBUSY: scripts/b.py #20 branch ticket-20')"
reviews 60 "BLOCK 1" PASS
want "PASS holder: a PASS after a BLOCK counts" "$(holder)" "$passed"
reviews 60 PASS "BLOCK 1@someone"
want "PASS holder: another login's BLOCK is no trusted verdict" "$(holder)" "$passed"
reviews 60
want "in review: no verdict holds" "$(holder)" ""
reviews 60 PASS "BLOCK 1"
want "a later BLOCK after a PASS holds" "$(holder)" ""
reviews 60 PASS "REVIEW 0"
want "a later REVIEW after a PASS holds" "$(holder)" ""
reviews 60 PASS@someone
want "an untrusted-login PASS holds" "$(holder)" ""
reviews 60 PASS
out=$(REVIEWS_FAIL=1 GQL=$T/gql-p.json bash "$D/free_tickets.sh" 2>&1); rc=$?
want "a gh failure holds, says why, and the check goes on" \
  "$rc:$(passes "$out" | sed 's/^\(UNKNOWN: PR #60\).*/\1/'):$(grep -c '^FREE: #5$' <<<"$out")" "0:UNKNOWN: PR #60:1"
# Every holder must have passed: a second PR in review, or a taken branch, keeps the file.
jq '. + [{number: 62, headRefName: "h62", isDraft: false, files: [{path: "scripts/a.py"}]}]' "$T/prs.json" > "$T/prs-2h.json"
want "a second holder in review holds the file" "$(holder "$T/prs-2h.json")" ""
reviews 62 PASS
want "two passed holders: both are named" "$(holder "$T/prs-2h.json")" \
  "$(printf 'PASSED: scripts/a.py PR #60, PR #62\nPASS_HOLDER: #5 over PR #60\nPASS_HOLDER: #5 over PR #62')"
rm "$T/reviews-62.json"
echo '["scripts/a.py"]' > "$T/compare-ticket-20.json"
want "a taken branch that changes the file holds it" "$(holder)" ""
echo '["scripts/b.py"]' > "$T/compare-ticket-20.json"
# gh pr list cuts a PR's files at 100: an unpassed PR that long may hold any file.
jq '. + [{number: 62, headRefName: "h62", isDraft: false, files: [range(100) | {path: "x/\(.)"}]}]' "$T/prs.json" > "$T/prs-long.json"
want "an unpassed PR with a cut file list holds every file" "$(holder "$T/prs-long.json")" ""
rm "$T/reviews-60.json"
exit $fail
