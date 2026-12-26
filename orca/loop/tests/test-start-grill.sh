#!/bin/bash
# Test start-grill.sh against a fake gh and orca. No network. Usage: bash test-start-grill.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
cat > "$T/bin/gh" <<'GH'
#!/bin/bash
echo "$*" >> "$T/gh.log"
if [ -f "$T/issue-json" ]; then
  cat "$T/issue-json"
else
  echo '{"labels":[{"name":"type:planning"}],"title":"The bot replies by mail as demo-app"}'
fi
GH
cat > "$T/bin/orca" <<'ORCA'
#!/bin/bash
echo "$*" >> "$T/orca.log"
case "$1 $2" in
  "worktree ps") # like orca: 200 rows and truncated, unless --limit is large
    case " $* " in *" --limit 100000 "*) cat "$T/ps" ;;
      *) jq '.result.worktrees |= .[:200] | .result.truncated = (.result.worktrees | length > 200)' "$T/ps" ;; esac ;;
  "worktree create") printf '%s\n' "$@" > "$T/args"
    if [ -f "$T/create-out" ]; then cat "$T/create-out"; else
      echo '{"ok":true,"result":{"worktree":{"id":"r::/w/grill-416-the-bot-replies-by-mail"},"launch":{"outcome":{"kind":"terminal","handle":"term_g"}}}}'; fi ;;
  "worktree rm") printf '%s\n' "$@" > "$T/rm-args" ;;
esac
ORCA
chmod +x "$T/bin/"*
export T PATH="$T/bin:$PATH" HOME="$T/user-home" USERPROFILE="$T/user-home" BOT_HOME=$T/home
mkdir -p "$HOME"
# Two fake projects: alpha (alone in its own file, the default) and beta (in a two-project file).
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha"}, "beta": {"repo": "o/beta", "orca_repo_id": "rid-beta"}}}' > "$T/projects.json"
jq '{projects: {alpha: .projects.alpha}}' "$T/projects.json" > "$T/alpha.json"
export PROJECTS_JSON=$T/alpha.json
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
S="$HERE/start-grill.sh"

echo '{"result":{"truncated":false,"worktrees":[{"repoId":"rid-alpha","path":"/w/grill-4160-x"},{"repoId":"rid-alpha","path":"/w/other"}]}}' > "$T/ps"

# Owner HARD rule 2026-12-04: without --owner-approved, exit 1 before any orca/gh/worktree call.
rm -f "$T/orca.log" "$T/gh.log" "$T/args"
out=$(bash "$S" 416 2>&1); r=$?; check "without --owner-approved: exit 1" $r 1
case "$out" in *"explicit owner go-ahead"*"the boss bot"*"--owner-approved"*) r=0 ;; *) r=1 ;; esac
check "  and it names explicit owner go-ahead, the boss bot, and --owner-approved" $r 0
check "  and zero orca calls" "$([ -f "$T/orca.log" ] && echo ran || echo none)" none
check "  and zero gh calls" "$([ -f "$T/gh.log" ] && echo ran || echo none)" none

rm -f "$T/orca.log" "$T/gh.log"
out=$(PROJECTS_JSON=$T/projects.json bash "$S" --project beta 416 2>&1); r=$?
check "with --project but without --owner-approved: exit 1" $r 1
case "$out" in *"--owner-approved"*) r=0 ;; *) r=1 ;; esac; check "  and says --owner-approved" $r 0
check "  and zero orca calls" "$([ -f "$T/orca.log" ] && echo ran || echo none)" none
check "  and zero gh calls" "$([ -f "$T/gh.log" ] && echo ran || echo none)" none

rm -f "$T/orca.log" "$T/gh.log"
bash "$S" --dry-run 416 >/dev/null 2>&1; check "--dry-run without --owner-approved: exit 1" $? 1
check "  and zero orca calls" "$([ -f "$T/orca.log" ] && echo ran || echo none)" none
check "  and zero gh calls" "$([ -f "$T/gh.log" ] && echo ran || echo none)" none

rm -f "$T/orca.log" "$T/gh.log"
BOT_HOME= bash "$S" 416 >/dev/null 2>&1; check "without --owner-approved and unset BOT_HOME: exit 1" $? 1
check "  and zero orca calls" "$([ -f "$T/orca.log" ] && echo ran || echo none)" none
check "  and zero gh calls" "$([ -f "$T/gh.log" ] && echo ran || echo none)" none

check "prints the workspace path" "$(bash "$S" --owner-approved 416 "who gets a reply")" /w/grill-416-the-bot-replies-by-mail
check "name comes from the title" "$(sed -n '4p' "$T/args")" grill-416-the-bot-replies-by-mail
check "branch comes from labels and title" "$(grep -A1 -x -- --branch "$T/args" | tail -1)" docs/416-the-bot-replies-by-mail-as
check "the grill opens as a claude CLI terminal" "$(grep -A1 -x -- --surface "$T/args" | tail -1)" terminal
check "the grill runs on Opus" "$(grep -A1 -x -- --model "$T/args" | tail -1)" opus
# Active preset agy-week switches grill flags to Antigravity without editing start-grill.sh.
python3 "$HERE/../../tools/yw_models.py" use agy-week --no-automations >/dev/null
rm -f "$T/args"; bash "$S" --owner-approved 416 >/dev/null
check "agy-week preset: grill asks for antigravity gemini-4-neon high terminal" \
  "$(tr '\n' ' ' < "$T/args" | grep -c -- '--agent antigravity --model gemini-4-neon --effort high --surface terminal')" 1
rm -f "$HOME/.yw-models.json"
bash "$S" --owner-approved 416 "who gets a reply" >/dev/null
grep -q -- '--no-parent' "$T/args" && grep -q -- '--activate' "$T/args"; check "no parent, activate" $? 0
check "a term_ handle: nothing removed" "$([ -f "$T/rm-args" ] && echo removed || echo kept)" kept
grep -q 'Topics: who gets a reply.' "$T/args"; check "extra topic text is in the prompt" $? 0
grep -q 'ONE English comment on #416' "$T/args"; check "prompt asks for one comment on the ticket" $? 0
check "alpha: the Orca repo of alpha" "$(grep -A1 -x -- --repo "$T/args" | tail -1)" id:rid-alpha
grep -q -- '-R o/alpha' "$T/gh.log"; check "alpha: reads alpha's repo" $? 0
rm -f "$T/args" "$T/gh.log"
PROJECTS_JSON=$T/projects.json bash "$S" --owner-approved 416 >/dev/null 2>&1; check "two projects and no --project: exit 2" $? 2
check "  and no create" "$([ -f "$T/args" ] && echo ran || echo none)" none
PROJECTS_JSON=$T/projects.json bash "$S" --project beta --owner-approved 416 >/dev/null
check "--project beta then --owner-approved: the Orca repo of beta" "$(grep -A1 -x -- --repo "$T/args" | tail -1)" id:rid-beta
grep -q 'Repo: o/beta.' "$T/args" && ! grep -q 'o/alpha' "$T/gh.log" "$T/args"; check "  only beta in the prompt and gh calls" $? 0
rm -f "$T/args" "$T/gh.log"
PROJECTS_JSON=$T/projects.json bash "$S" --owner-approved --project beta 416 >/dev/null
check "--owner-approved then --project beta: the Orca repo of beta" "$(grep -A1 -x -- --repo "$T/args" | tail -1)" id:rid-beta
grep -q 'Repo: o/beta.' "$T/args" && ! grep -q 'o/alpha' "$T/gh.log" "$T/args"; check "  only beta in the prompt and gh calls" $? 0
rm -f "$T/args" "$T/gh.log"
PROJECTS_JSON=$T/projects.json bash "$S" --project=beta --owner-approved 416 >/dev/null
check "--project=beta then --owner-approved: the Orca repo of beta" "$(grep -A1 -x -- --repo "$T/args" | tail -1)" id:rid-beta
out=$(bash "$S" --owner-approved --dry-run 416 "--keep-topic")
case "$out" in *"Topics:"*"--keep-topic."*) r=0 ;; *) r=1 ;; esac; check "topic starting with - after ticket is kept" $r 0

# Owner rule 2026-12-01: every agent is a CLI terminal. A create that opens a chat (an orca_session_id
# handle) fails the grill and removes the new workspace.
echo '{"ok":true,"result":{"worktree":{"id":"r::/w/grill-416-x","path":"/w/grill-416-x"},"launch":{"outcome":{"kind":"terminal","handle":"orca_session_id:abc"}}}}' > "$T/create-out"
out=$(bash "$S" --owner-approved 416 2>&1); r=$?; check "a chat handle: exit 1" $r 1
case "$out" in *"no agent terminal"*) r=0 ;; *) r=1 ;; esac; check "  and it says no terminal" $r 0
check "  and the new workspace is removed" "$(tr '\n' ' ' < "$T/rm-args" 2>/dev/null)" "worktree rm --worktree path:/w/grill-416-x --force "
rm -f "$T/create-out" "$T/rm-args"

rm -f "$T/args"
out=$(bash "$S" --owner-approved --dry-run 416)
check "dry run creates nothing" "$([ -f "$T/args" ] && echo ran || echo none)" none
case "$out" in "orca worktree create --name grill-416-"*) r=0 ;; *) r=1 ;; esac; check "dry run prints the command" $r 0
out=$(bash "$S" --dry-run --owner-approved 416)
case "$out" in "orca worktree create --name grill-416-"*) r=0 ;; *) r=1 ;; esac; check "dry run before --owner-approved prints the command" $r 0

echo '{"result":{"truncated":false,"worktrees":[{"repoId":"rid-alpha","path":"/w/grill-416-mail-reply"}]}}' > "$T/ps"
bash "$S" --owner-approved 416 >/dev/null 2>&1; check "an existing grill for the ticket: exit 1" $? 1
check "  and no create" "$([ -f "$T/args" ] && echo ran || echo none)" none
bash "$S" --owner-approved 41x >/dev/null 2>&1; check "a ticket that is not a number: exit 1" $? 1
# A grill on #416 of another Orca repo does not hold beta's #416.
echo '{"result":{"truncated":false,"worktrees":[{"repoId":"rid-alpha","path":"/w/grill-416-mail-reply"}]}}' > "$T/ps"
check "a grill on the same number in another repo: beta's grill opens" "$(PROJECTS_JSON=$T/projects.json bash "$S" --project beta --owner-approved 416)" /w/grill-416-the-bot-replies-by-mail

echo '{"result":{"truncated":false,"worktrees":[{"repoId":"rid-alpha","path":"/w/grill-1-a"},{"repoId":"rid-alpha","path":"/w/grill-2-b"},{"repoId":"rid-alpha","path":"/w/other"}]}}' > "$T/ps"
check "2 grill workspaces open: a third one opens" "$(bash "$S" --owner-approved 416)" /w/grill-416-the-bot-replies-by-mail

# 1544 rows, the grill for #416 is row 1200: past the default page of 200.
rm -f "$T/args"
jq -n '{result: {truncated: false, worktrees: [range(1544) | {repoId: "rid-alpha", path: (if . == 1199 then "/w/grill-416-mail-reply" else "/w/ws-\(.)" end)}]}}' > "$T/ps"
bash "$S" --owner-approved 416 >/dev/null 2>&1; check "grill at row 1200 of 1544: exit 1" $? 1
check "  and no create" "$([ -f "$T/args" ] && echo ran || echo none)" none
jq '.result.truncated = true' "$T/ps" > "$T/ps2" && mv "$T/ps2" "$T/ps"
out=$(bash "$S" --owner-approved 417 2>&1); r=$?; check "truncated ps output: exit 1" $r 1
case "$out" in *truncated*) r=0 ;; *) r=1 ;; esac; check "  and it says truncated" $r 0
check "  and no create" "$([ -f "$T/args" ] && echo ran || echo none)" none

echo '{"labels":[{"name":"type:bug"}],"title":"Fix short"}' > "$T/issue-json"
echo '{"result":{"truncated":false,"worktrees":[]}}' > "$T/ps"
out=$(bash "$S" --owner-approved --dry-run 418)
case "$out" in *"--name grill-418-fix-short --branch fix/418-fix-short-work "*) r=0 ;; *) r=1 ;; esac
check "dry run passes --branch from issue labels and title" $r 0
rm -f "$T/issue-json"
exit $fail
