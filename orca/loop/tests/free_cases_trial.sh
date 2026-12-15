#!/bin/bash
# Cases of the merge trial on real git repos.
. "$(dirname "$0")/free_test_lib.sh"

# Merge trial (yw-workflow #389): real git repos, fake gh. A FREE ticket's `Files:` line names a busy .py
# file and a function in backticks. main moved `bar` and `other` after PR 60 forked,
# so main itself conflicts with it: only a trial on the merge-base reads `lid` as clean.
export PROJECTS_JSON=$T/trial.json
G=$T/origin; W=$T/clone
g() { git -C "$G" -c user.name=t -c user.email=t@t -c commit.gpgsign=false "$@"; }
src() { printf 'def bar():\n    return %s\n\n\n# a\n# b\n# c\n\n\ndef other():\n    return %s\n\n\n# d\n# e\n# f\n\n\nclass Box:\n    def lid(self):\n        return %s\n' "$1" "$2" "$3" > "$G/pkg/foo.py"; }
git init -q -b main "$G"; mkdir "$G/pkg"; src 1 1 1; printf 'def bar():\n    return 1\n' > "$G/pkg/bar.py"; echo text > "$G/pkg/doc.md"; g add -A; g commit -qm base
g checkout -qb p60; src 2 1 1; echo more >> "$G/pkg/doc.md"; g commit -qam pr60; g update-ref refs/pull/60/head HEAD
H60=$(g rev-parse HEAD)
g checkout -q main; src 9 3 1; g commit -qam later; g update-ref refs/pull/63/head HEAD; H63=$(g rev-parse HEAD)
git clone -q "$G" "$W"
jq --arg w "$W" '.projects.alpha.git_dir = $w' "$T/alpha.json" > "$T/trial.json"
pr() { echo "{\"number\":$1,\"headRefName\":\"h$1\",\"headRefOid\":\"$2\",\"isDraft\":false,\"files\":[{\"path\":\"pkg/foo.py\"},{\"path\":\"pkg/doc.md\"}]}"; }
pr 60 "$H60" | jq -s . > "$T/prs-t.json"
# body <number> <body>: gql.json without #20, with that body on the ticket.
# #20 and #21 have branches that are no PR head here: out.
echo '[.[] | .data.repository.issues.nodes |= map(select(.number != 20 and .number != 21))]' > "$T/no20.jq"
jq -f "$T/no20.jq" "$T/gql.json" > "$T/gql-t.json"
body() { jq --argjson n "$1" --arg b "$2" '(.[].data.repository.issues.nodes[] | select(.number == $n)).body = $b' "$T/gql-t.json" > "$T/gql-t2.json" && mv "$T/gql-t2.json" "$T/gql-t.json"; }
body 5 'Files: pkg/foo.py `bar()` (hot)'
body 10 $'Intro.\nFiles: pkg/foo.py (`other`), pkg/doc.md.'
body 12 $'Change `bar` in pkg/foo.py.\nSee Files: pkg/foo.py `bar`'
body 3 'Files: pkg/foo.py, pkg/doc.md `missing`'
body 30 'Files: pkg/foo.py `Box.lid`'
trial() { GQL=$T/gql-t.json PRS=${1:-$T/prs-t.json} bash "$D/free_tickets.sh" 2>&1; }
marks() { grep -E '^(CLASH|TRIAL-CLEAN|UNKNOWN)' <<<"$1"; }
out=$(trial)
want "trial: a changed function clashes, other functions are clean, no Files line or no name prints nothing" "$(marks "$out")" \
  "$(printf 'CLASH: #5 PR #60 pkg/foo.py\nTRIAL-CLEAN: #10 pkg/foo.py PR #60\nTRIAL-CLEAN: #30 pkg/foo.py PR #60')"
want "trial: every other line is the file rule's output, byte for byte" "$(grep -vE '^(CLASH|TRIAL-CLEAN|UNKNOWN)' <<<"$out")" \
  "$(GQL=$T/gql-t.json PRS=$T/prs-t.json PROJECTS_JSON=$T/alpha.json bash "$D/free_tickets.sh")"
want "trial: no git_dir, no trial" "$(marks "$(PROJECTS_JSON=$T/alpha.json trial)")" ""
want "trial: the clone's checkout and index stay as they were" "$(git -C "$W" status --porcelain)" ""
# A head that cannot be fetched: file rule for that PR, so no file it holds is TRIAL-CLEAN. A clash stays.
{ pr 60 "$H60"; pr 62 "$H60"; } | jq -s . > "$T/prs-gone.json"
out=$(trial "$T/prs-gone.json")
want "trial: an unfetchable head is UNKNOWN and nothing is clean" "$(marks "$out" | sed 's/^\(UNKNOWN: PR #62\).*/\1/')" \
  "$(printf 'UNKNOWN: PR #62\nCLASH: #5 PR #60 pkg/foo.py')"
# A head that is already in the base: a trial base must not hold the PR.
pr 63 "$H63" | jq -s . > "$T/prs-in.json"
want "trial: a head already in main is UNKNOWN" "$(marks "$(trial "$T/prs-in.json")" | sed 's/^\(UNKNOWN: PR #63\).*/\1/')" "UNKNOWN: PR #63"
# A taken branch with no PR holds the file too: it has no trial, so the file is not clean.
echo '["pkg/foo.py"]' > "$T/compare-ticket-20.json"
jq --argjson t "$(iss 20 slice:mvp-rules 0 "" ticket-20)" '.[1].data.repository.issues.nodes += [$t]' "$T/gql-t.json" > "$T/gql-tb.json"
want "trial: a file a taken branch holds is never TRIAL-CLEAN" "$(marks "$(GQL=$T/gql-tb.json PRS=$T/prs-t.json bash "$D/free_tickets.sh")")" \
  "CLASH: #5 PR #60 pkg/foo.py"
# merge-tree exits 128: unknown, never clean.
mkdir "$T/badgit"; printf '#!/bin/bash\n[[ " $* " == *" merge-tree "* ]] && { echo "fatal: boom" >&2; exit 128; }\nexec %s "$@"\n' "$(command -v git)" > "$T/badgit/git"
chmod +x "$T/badgit/git"
out=$(PATH="$T/badgit:$PATH" trial)
want "trial: a merge-tree error is UNKNOWN, never clean or clash" "$(marks "$out" | sed 's/^\(UNKNOWN: PR #60\).*/\1/' | sort -u)" "UNKNOWN: PR #60"
# pkg/bar.py is busy and defines `bar`, but no `Files:` line names it: no verdict on it.
jq '.[0].files += [{path: "pkg/bar.py"}]' "$T/prs-t.json" > "$T/prs-two.json"
want "trial: a busy .py file the Files: line does not name gets no verdict" "$(marks "$(trial "$T/prs-two.json")" | grep -c 'pkg/bar.py')" "0"
# A shared file is no clash already: no trial on it.
jq '.projects.alpha.shared_files = ["pkg/foo.py"]' "$T/trial.json" > "$T/trial-shared.json"
want "trial: a shared_files path gets no verdict" "$(marks "$(PROJECTS_JSON=$T/trial-shared.json trial)")" ""
# main moves `other` after the clone, and PR 64 holds that main and changes only `lid`. A trial on the
# clone's stale origin/main would count main's `other` as the PR's change.
g checkout -q main; src 9 7 1; g commit -qam moved; g checkout -qb p64; src 9 7 5; g commit -qam pr64
g update-ref refs/pull/64/head HEAD; pr 64 "$(g rev-parse HEAD)" | jq -s . > "$T/prs-moved.json"
want "trial: the base branch is fetched again, so a stale clone reads the new main" "$(marks "$(trial "$T/prs-moved.json")")" \
  "$(printf 'CLASH: #30 PR #64 pkg/foo.py\nTRIAL-CLEAN: #5 pkg/foo.py PR #64\nTRIAL-CLEAN: #10 pkg/foo.py PR #64')"

# A PR that passed review blocks nothing: with PR 60 passed, the trial never reads it (no CLASH line).
# reviews <pr> "<first line>[@login]" ...: the PR's reviews, oldest first.
reviews() { local pr=$1 i=0 r l; shift; for r in "$@"; do i=$((i+1)); l='yiming-reviewer[bot]'; [[ $r == *@* ]] && l=${r##*@}
    jq -nc --argjson i $i --arg b "${r%@*}" --arg l "$l" \
      '{id: $i, user: {login: $l}, state: "COMMENTED", body: $b, submitted_at: "2026-12-07T0\($i):00:00Z"}'
  done | jq -sc . > "$T/reviews-$pr.json"; }
passes() { grep -E '^(CLASH|TRIAL-CLEAN|UNKNOWN|PASSED|PASS_HOLDER)' <<<"$1"; }
reviews 60 PASS
want "trial: a passed PR clashes with no ticket" "$(passes "$(trial)")" \
  "$(printf 'PASSED: pkg/doc.md PR #60\nPASSED: pkg/foo.py PR #60\nPASS_HOLDER: #5 over PR #60\nPASS_HOLDER: #10 over PR #60\nPASS_HOLDER: #3 over PR #60\nPASS_HOLDER: #30 over PR #60')"
rm "$T/reviews-60.json"
exit $fail
