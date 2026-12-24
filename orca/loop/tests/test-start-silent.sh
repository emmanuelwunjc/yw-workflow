#!/bin/bash
# Cases of start.sh with a computer that does not answer (PC2 is an invented name). No server is reached.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

wbin orca <<'ORCA'
#!/bin/bash
echo "$*" >> "$T/calls"
case "$1 $2" in
  "worktree create") echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps")
    case " $* " in *" --environment PC2 "*) echo "PC2 does not answer" >&2; exit 1 ;; esac
    echo '{"result":{"worktrees":[],"truncated":false,"hostScope":{"omittedHostIds":["id-2"],"omittedHostSelectors":[{"hostId":"runtime:id-2","selector":"--environment PC2"}]}}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["\u276f"]}}}' ;;
  "orchestration worker-start") echo "dispatchId=d workspace=id::/w/y" ;;
esac
ORCA
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"PC2": "rid-pc2"}}}}' > "$T/on.json"
run() { # start.sh arguments. Prints "<exit> <worker-start calls> <lock>".
  rm -rf "${T:?}/locks" "${T:?}/calls"
  PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" bash "$HERE/start.sh" "$@" > "$T/out" 2>&1
  echo "$? $(grep -c '^orchestration worker-start' "$T/calls") $([ -d "$T/locks/652" ] && echo kept || echo dropped)"
}
warned() { grep -c '^WARNING: PC2 does not answer. Live workers there are not checked for #652.$' "$T/out"; }

check "no --on: the worker starts, with a warning" "$(run 7 "$T/spec" 652 652) $(warned)" "0 1 kept 1"
check "--on the silent computer: exit 1, no worker-start, no lock" "$(run --on PC2 7 "$T/spec" 652 652)" "1 0 dropped"
check "--on the silent computer: the line names it" "$(grep -c '^#652: PC2 does not answer.*(no worker started)$' "$T/out")" 1
check "--on in other letter case is the same" "$(run --on pc2 7 "$T/spec" 652 652 | cut -d' ' -f2)" 0
exit $fail
