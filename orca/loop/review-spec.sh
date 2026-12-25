#!/bin/bash
# usage: review-spec.sh [--project <name>] [--fix <from-sha> [--finding "<text>"]] <pr> <issue> [outdir]
# Writes adversarial.txt (the reviewer spec) for a PR of the project's repo. The project's
# name, git_dir, repo and review_rules fill the templates. Fails on an empty branch, commit or body.
# Line 1 names the PR ("Review of PR <n>." or "FIX ROUND of PR <n>. ..."): orca worktree ps cuts a prompt
# to 200 characters, and the sweep's pr_wait.sh finds a working reviewer by that line.
# --fix writes a fix-round spec: the reviewer reads only the fix since <from-sha> (the commit the last
# review read). When each merge in that range merges main (gh pr update-branch), the reviewer reads the
# fix commits only (git log -p --no-merges --first-parent, which leaves out main). A merge with any other
# parent (a branch such as ticket-650, also in an octopus merge of main and ticket-650) gets the full git diff.
# --finding names the earlier blocking finding.
# Test: bash test-review-spec.sh
set -e
LOOP=$(cd "$(dirname "$0")" && pwd); . "$LOOP/project.sh" "$@"; set -- ${ARGS[@]+"${ARGS[@]}"}
[ "$ALL_PROJECTS" = 0 ] || { echo "review-spec.sh takes one project"; exit 2; }
USAGE='usage: review-spec.sh [--project <name>] [--fix <from-sha> [--finding "<text>"]] <pr> <issue> [outdir]'
FROM=; FINDING=
while [ $# -gt 0 ]; do
  case "$1" in
    --fix) FROM=$2; shift 2 ;;
    --finding) FINDING=$2; shift 2 ;;
    *) break ;;
  esac
done
[ -z "$FINDING" ] || [ -n "$FROM" ] || { echo "--finding needs --fix"; exit 2; }
[ -z "$FROM" ] || [[ "$FROM" =~ ^[0-9a-f]{7,40}$ ]] || { echo "--fix needs a commit sha, got: $FROM"; exit 2; }
PR=$1; ISSUE=$2; OUT=${3:-$(mktemp -d)}
[ -n "$PR" ] && [ -n "$ISSUE" ] || { echo "$USAGE"; exit 2; }
R=$(pget repo); GIT_DIR_=$(pget git_dir); RULES=$(pget review_rules); D=$LOOP
rc=0; ans=$(python3 -I "$LOOP/../../tools/local_review.py" listed "$R") || rc=$?; [ "$rc $ans" = "1 not listed" ] || { echo "$R keeps its review reports in a local folder, or local_review is damaged: no spec written"; exit 1; }
# shared_files: PRs of the project share these files and merge main before review (twenty: Matteo Wu, 2026-11-24).
SHARED_FILES=$(python3 -I "$LOOP/projects.py" get "$PROJECT" shared_files 2>/dev/null | tr '\n' ' ' | sed 's/ $//')
MERGE=
[ -z "$SHARED_FILES" ] || MERGE="When the branch merged main and $SHARED_FILES changed on both sides, check the merge resolved it: no lost line from either side. A lost one blocks."
BRANCH=$(gh pr view "$PR" -R $R --json headRefName --jq .headRefName)
SHA=$(gh pr view "$PR" -R $R --json headRefOid --jq .headRefOid)
BODY=$(gh issue view "$ISSUE" -R $R --json body --jq .body)
[ -n "$BRANCH" ] && [ -n "$SHA" ] && [ -n "$BODY" ] || { echo "empty branch, commit or issue body: no spec written"; exit 1; }
FIRST="Review of PR $PR."
if [ -n "$FROM" ]; then
  # Every parent after the first of each merge after FROM (an octopus merge has more than 2 parents).
  # Only when each one is on main is it safe to leave the merges out. A merge of another branch
  # (e.g. ticket-650) brings new code: read the full diff.
  merged=$(gh api "repos/$R/compare/$FROM...$SHA" --jq '.commits[] | select(.parents | length >= 2) | .parents[1:][].sha') \
    || { echo "gh api compare $FROM...$SHA failed: no spec written"; exit 1; }
  DIFF="the fix diff: git diff $FROM..$SHA"
  if [ -n "$merged" ]; then
    DIFF="the fix commits only: git log -p --no-merges --first-parent $FROM..$SHA"
    for p in $merged; do
      st=$(gh api "repos/$R/compare/$p...main" --jq .status) \
        || { echo "gh api compare $p...main failed: no spec written"; exit 1; }
      case "$st" in ahead|identical) ;; *) DIFF="the fix diff: git diff $FROM..$SHA" ;; esac
    done
  fi
  # The log leaves out the merge, so it hides how the merge resolved the shared files (review of 2026-11-24).
  [ -z "$SHARED_FILES" ] || MERGE="$MERGE Read that resolution with: git diff $FROM..$SHA -- $SHARED_FILES"
  FIRST="FIX ROUND of PR $PR. Review ONLY $DIFF. Check the fix, that each new case fails on the old code, and that the fix opened no new defect."
  [ -z "$FINDING" ] || FIRST="$FIRST
Earlier blocking finding: $FINDING"
fi
mkdir -p "$OUT"
for t in adversarial; do
  F=$D/reviewer-$t.txt
  BRANCH="$BRANCH" SHA="$SHA" BODY="$BODY" PR="$PR" FIRST="$FIRST" R="$R" PROJ="$PROJECT" GD="$GIT_DIR_" RULES="$RULES" MERGE="$MERGE" python3 -I -c '
import os,sys
e={k: os.fsencode(v).decode("utf-8","replace") for k,v in os.environ.items()}  # env holds UTF-8 bytes
s=open(sys.argv[1], encoding="utf-8").read()
s=s.replace("<project>",e["PROJ"]).replace("<git_dir>",e["GD"]).replace("<repo>",e["R"]).replace("<review_rules>",e["RULES"])
# The body goes in last: its text is data, so no later replace reads it.
s=s.replace("<branch>",e["BRANCH"]).replace("<commit>",e["SHA"]).replace("<n>",e["PR"]).replace("<the ticket or PR body, pasted in>",e["BODY"])
open(sys.argv[2],"w",encoding="utf-8").write(e["FIRST"]+"\n"+s+(e["MERGE"]+"\n" if e["MERGE"] else ""))' "$F" "$OUT/$t.txt"
done
echo "$OUT"
echo "start it with: bash $D/start.sh --project $PROJECT - $OUT/adversarial.txt pr-$PR (no item link, one reviewer per PR)"
