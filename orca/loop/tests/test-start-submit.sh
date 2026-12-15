#!/bin/bash
# Cases of start.sh: the unsent brief is submitted with Enter, at most 3 times.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

# The brief sits unsent in the worker's input box. start.sh sends Enter again, at most 3 times. Fake orca: the screen lines come from $T/screen, the read source from $T/source. Each Enter
# is counted. After $T/clear_after Enters the input box is empty (the brief was sent), and the sent brief shows as "❯ fix #652" in the history above it.
wbin orca <<'ORCA'
#!/bin/bash
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "orchestration worker-start") echo "dispatchId=d workspace=id::/w/y terminal=term_t" ;;
  "terminal read") n=$(cat "$T/enters" 2>/dev/null | wc -l)
    if [ "$n" -ge "$(cat "$T/clear_after")" ]; then f="$T/sent"; else f="$T/screen"; fi
    jq -Rsc --arg s "$(cat "$T/source")" '{result:{terminal:{source:$s,tail:(rtrimstr("\n")|split("\n"))}}}' "$f" ;;
  "terminal send") echo x >> "$T/enters" ;;
esac
ORCA
printf '  welcome\n───\n❯ [Pasted text #1 +40 lines]\n───\n' > "$T/screen"
printf '❯ fix #652\n  working\n───\n❯\n───\n' > "$T/sent"
echo screen > "$T/source"
submit() { # $1 = Enters needed, $2 = script. Prints "<enters> <exit>".
  rm -f "$T/enters"; echo "$1" > "$T/clear_after"
  SUBMIT_TRIES= SUBMIT_WAIT_SECS=0 bash "${2:-$HERE/start.sh}" - "$T/spec" > "$T/out" 2>>"$T/err"; rc=$?
  echo "$(cat "$T/enters" 2>/dev/null | wc -l | tr -d ' ') $rc"
}
check "brief sent at once: no Enter" "$(submit 0)" "0 0"
check "brief sent after one more Enter" "$(submit 1)" "1 0"
check "brief never sent: 3 Enters, exit 3" "$(submit 99)" "3 3"
check "brief never sent: says so" "$(grep -c 'still unsent in term_t' "$T/out")" 1
# The start records the dispatch and its terminal for close_done.py, which closes it after worker_done.
rm -rf "$BOT_HOME/closing"; echo 0 > "$T/clear_after"
sed 's/dispatchId=d /dispatchId=ctx_s /' "$T/bin/orca" | wbin orca; SUBMIT_WAIT_SECS=0 bash "$HERE/start.sh" - "$T/spec" >/dev/null 2>>"$T/err"
check "start records the dispatch's terminal for the close" "$(jq -r .terminal "$BOT_HOME/closing/ctx_s" 2>/dev/null)" term_t
rm -rf "$BOT_HOME/closing"; sed 's/dispatchId=ctx_s /dispatchId=d /' "$T/bin/orca" | wbin orca
# Only the last "❯" line is the input box, so the history line "❯ fix #652" is no unsent brief.
check "history line is not an unsent brief" "$(submit 0)" "0 0"
# No rendered screen: send no Enter into a screen that cannot be read.
echo screen-unavailable > "$T/source"
check "no rendered screen: no Enter, exit 3" "$(submit 99)" "0 3"
check "no rendered screen: says so" "$(grep -c 'still unknown in term_t' "$T/out")" 1
# A permission menu also starts with "❯". Enter would pick option 1, so it reads as unknown.
echo screen > "$T/source"
printf 'Do you want to proceed?\n❯ 1. Yes\n  2. No\n' > "$T/screen"
check "menu is not an unsent brief: no Enter" "$(submit 99)" "0 3"
# Antigravity screen uses ">" as the input prompt mark.
printf '  welcome\n───\n> Task: fix #652\n───\n' > "$T/screen"
printf '  working\n───\n>\n───\n' > "$T/sent"
check "agy brief sent at once: no Enter" "$(submit 0)" "0 0"
check "agy brief sent after one more Enter" "$(submit 1)" "1 0"
printf 'Choose:\n> 1. Yes\n  2. No\n' > "$T/screen"
check "agy menu is not an unsent brief: no Enter" "$(submit 99)" "0 3"


[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
