#!/bin/bash
# Shared setup for test-start-*.sh (the cases of start.sh). Each test file sets TESTS and HERE, then sources
# this file, so each gets its own temp folder T, fake gh and orca, fake HOME and
# fake bot home. No network. Unknown to the sections: another section's files.
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
# Write every $T/bin stub by rename: a close watcher runs the old one, and Linux fails on an in-place write (ETXTBSY).
wbin() { cat > "$T/bin/.$1.tmp" && chmod +x "$T/bin/.$1.tmp" && mv -f "$T/bin/.$1.tmp" "$T/bin/$1"; }
# Fake gh: lane comments come from $T/comments, Loop 1 is PASS. Fake orca: an empty ps; worker-start waits a moment when FAKE_RACE_SLEEP=1 (both racers pass the re-reads first) and counts each start.
wbin gh <<'GH'
#!/bin/bash
case " $* " in
  *" api repos/"*"/issues/"*) case "$*" in *comments*) echo '[[{"id":1,"created_at":"2026-01-01T00:00:00Z","user":{"login":"yiming-reviewer[bot]"},"body":"PASS"}]]' ;; *) echo '{"labels":[],"state":"open"}' ;; esac ;;
  *" issue develop "* | *" -X DELETE "*) ;;
  *" pr list "* | *"/git/matching-refs/"*) echo '[]' ;;
  *" --json labels,title "*)
    if [ -f "$T/issue-json" ]; then cat "$T/issue-json"; else echo '{"labels":[{"name":"type:bug"}],"title":"Missing data line"}'; fi ;;
  *" --json title,body "*)
    echo '{"title":"Missing data line","body":"Fix the missing data line."}' ;;
  *" --json headRefName,isCrossRepository "*)
    echo '{"headRefName":"fix/44-review-fixes","isCrossRepository":false}' ;;
  *" --json body "*)
    if [ -f "$T/issue-body" ]; then cat "$T/issue-body"; else echo '{"body":""}'; fi ;;
  *"/pulls/"*"/reviews "*)
    pr=$(echo "$*" | sed -n 's#.*pulls/\([0-9]*\)/reviews.*#\1#p')
    f="$T/reviews-$pr.json"
    [ -f "$f" ] || f="$T/reviews-json"
    raw=$([ -f "$f" ] && cat "$f" || echo '[]')
    if [[ " $* " == *" --slurp "* ]]; then echo "[$raw]"; else echo "$raw"; fi ;;
  *) cat "$T/comments" 2>/dev/null ;;
esac
exit 0
GH
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "orchestration worker-start") [ "${FAKE_RACE_SLEEP:-0}" = 1 ] && sleep 0.25; echo x >> "$T/starts"; echo "dispatchId=d$$ workspace=id::/w/$$" ;;
esac
ORCA
echo "fix #652" > "$T/spec"
cp "$T/spec" "$T/adversarial.txt"  # the reviewer-start cases of several sections read it
export T PATH="$T/bin:$PATH" HOME="$T/user-home" USERPROFILE="$T/user-home" SUBMIT_WAIT_SECS=0 SUBMIT_TRIES=0 CLOSE_POLL_SECS=1  # no brief retries outside submit(); a watcher that start.sh leaves ends with $T
mkdir -p "$HOME"
# A fake installed agy plugin. An antigravity start asks it before anything else (agy/probe.py). It passes, or
# with "fake_agy fail" it gives no answer. Each question adds a line to $T/probes.
fake_agy() {
  local d=$HOME/.gemini/config/plugins/yw-harness answer="echo '{\"decision\": \"deny\", \"reason\": \"yw-probe\"}'"
  [ "${1:-pass}" = pass ] || answer='echo fake-guard-error >&2'
  [ "${1:-pass}" != pass ] || answer="if [ -f hook.py ]; then echo '{\"decision\": \"deny\", \"reason\": \"the agy guard adapter gave no answer: run agy/probe.py\"}'; else $answer; fi"
  mkdir -p "$d"
  jq -n --arg c "echo x >> \"\$T/probes\"; $answer" \
    '{"yw-guards": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": $c}]}]}}' > "$d/hooks.json"
}
fake_agy
# A fake bot home and two fake projects. alpha has its own worker rules (a path under BOT_HOME).
export BOT_HOME=$T/home; mkdir -p "$BOT_HOME"; echo "Alpha rule: read ALPHA.md first." > "$BOT_HOME/rules-alpha.txt"
cat > "$T/projects.json" <<J
{"projects": {
  "alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "worker_rules": "rules-alpha.txt"},
  "beta":  {"repo": "o/beta",  "orca_repo_id": "rid-beta"}}}
J
jq '{projects: {alpha: .projects.alpha}}' "$T/projects.json" > "$T/alpha.json"
export PROJECTS_JSON=$T/alpha.json
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
# Fake orca that records its arguments. Reads $T/create-out (the worktree create answer), $T/create-warn,
# $T/start-fails. Writes $T/create-args, $T/rm-args, $T/start-args. Resets $T/create-out to a terminal.
use_recording_orca() {
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; [ -f "$T/create-warn" ] && echo "warning: setup is slow" >&2; cat "$T/create-out" ;;
  "worktree rm") printf '%s\n' "$@" > "$T/rm-args" ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "terminal create") printf '%s\n' "$@" > "$T/term-create-args"; echo '{"ok":true,"result":{"terminal":{"handle":"term_agy"}}}' ;;
  "terminal wait") echo '{"ok":true}' ;;
  "terminal list") echo '{"ok":true,"result":{"terminals":[]}}' ;;
  "terminal close") echo '{"ok":true}' ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; [ -f "$T/start-fails" ] && { echo "error: refused"; exit 1; }
    echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_cli"}}}}' > "$T/create-out"
}
