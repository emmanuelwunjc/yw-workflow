#!/bin/bash
# Cases of start.sh: --on, --name and TERM or INT during a start.
set -u
TESTS=$(cd "$(dirname "$0")" && pwd); HERE=$(cd "$TESTS/.." && pwd)
# shellcheck source=start_test_lib.sh
. "$TESTS/start_test_lib.sh"

# --on <env> and --name (for skill space-cleanup's start_worker.py). The fake orca records every call. No server is reached.
wbin orca <<'ORCA'
#!/bin/bash
echo "$1 $2" >> "$T/calls"
case "$1 $2" in
  "worktree create") printf '%s\n' "$@" > "$T/create-args"; [ ! -f "$T/hang" ] || { touch "$T/hanging"; exec sleep 30; }
    echo '{"result":{"worktree":{"path":"/w/y"},"launch":{"outcome":{"kind":"terminal","handle":"term_t"}}}}' ;;
  "worktree ps") echo '{"result":{"worktrees":[],"truncated":false}}' ;;
  "terminal read") echo '{"result":{"terminal":{"source":"screen","tail":["\u276f"]}}}' ;;
  "bot item") printf '%s\n' "$@" > "$T/link-args"; [ ! -f "$T/link-hangs" ] || { sleep 10; touch "$T/link-finished"; }; [ ! -f "$T/link-fails" ] || exit 1 ;;
  "repo list") printf '%s\n' "$@" > "$T/list-args"; cat "$T/repos" ;;
  "orchestration worker-start") printf '%s\n' "$@" > "$T/start-args"; [ ! -f "$T/hang" ] || { touch "$T/hanging"; exec sleep 30; }
    [ ! -f "$T/start-fails" ] || exit 1
    if [ -f "$T/receipt" ]; then cat "$T/receipt"; else echo "dispatchId=d workspace=id::/w/y"; fi ;;
esac
ORCA
rm -f "$T/comments" "$T/issue-body" "$T/start-fails" "$T/hang"
python3 "$HERE/../../tools/yw_models.py" reset --no-automations >/dev/null
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha", "orca_repo_ids": {"remote-a": "rid-remote", "remote.lan": "rid-dot"}}}}' > "$T/on.json"
echo '{"projects": {"alpha": {"repo": "o/alpha", "orca_repo_id": "rid-alpha"}}}' > "$T/noid.json"
repo() { echo "{\"id\":\"$1\",\"gitRemoteIdentity\":{\"canonicalKey\":\"github.com/$2\"}}"; }
arg() { grep -A1 -x -- "$1" "$T/${2:-start-args}" 2>/dev/null | tail -1; }
held() { [ -d "$T/locks/652" ] && echo kept || echo dropped; }
on() { # $1 = projects file, rest = start.sh arguments. Prints the exit code.
  local p=$1; shift; rm -rf "$T/locks" "$T/calls" "$T/start-args" "$T/create-args" "$T/list-args" "$T/link-args"
  PROJECTS_JSON=$T/$p START_LOCKS="$T/locks" bash "$HERE/start.sh" "$@" > "$T/out" 2>&1; echo $?
}
check "--name: exit 0" "$(on on.json --name my-name 7 "$T/spec" 652 652)" 0
check "--name names the local workspace" "$(arg --name create-args)" my-name
check "a started worker keeps the lock" "$(held)" kept
START_LOCKS="$T/locks" PROJECTS_JSON=$T/on.json bash "$HERE/start.sh" 7 "$T/spec" 652 652 >/dev/null 2>&1
check "a refused second start leaves the other run's lock" "$?:$(held)" "1:kept"

check "--on: exit 0" "$(on on.json --on remote-a --name my-name 7 "$T/spec" 652 652)" 0
check "--on reaches worker-start" "$(arg --on):$(arg --worktree):$(arg --name)" "remote-a:new-top-level:my-name"
check "--on: repo id from projects.json, with no listing" "$(arg --repo):$([ -f "$T/list-args" ] && echo listed || echo none)" "id:rid-remote:none"
check "--on: a name with a dot is one key of orca_repo_ids" "$(on on.json --on remote.lan - "$T/spec"):$(arg --repo)" "0:id:rid-dot"
on on.json --on remote-a --name my-name 7 "$T/spec" 652 652 >/dev/null
check "--on: model flags, and no flag Orca refuses" "$(grep -cxE -- '--agent|--model' "$T/start-args"):$(grep -cxE -- '--surface|--item|--terminal' "$T/start-args")" "2:0"
check "--on: no local workspace" "$([ -f "$T/create-args" ] && echo made || echo none)" none
check "--on: links the item to the dispatch, keeps the lock" "$(tr '\n' ' ' < "$T/link-args"):$(held)" "bot item link 7 dispatch:d :kept"
touch "$T/link-fails"
check "--on: a failed link warns, exit 0, keeps the lock" \
  "$(on on.json --on remote-a 7 "$T/spec" 652 652):$(grep -c 'item 7 is not linked' "$T/out"):$(held)" "0:1:kept"
rm -f "$T/link-fails"
touch "$T/link-hangs"
rc=$(LINK_TIMEOUT_SECS=1 on on.json --on remote-a 7 "$T/spec" 652 652)
check "--on: a link that hangs is cut off, warns, exit 0, keeps the lock" \
  "$rc:$([ -f "$T/link-finished" ] && echo finished || echo cut):$(grep -c 'item 7 is not linked' "$T/out"):$(held)" "0:cut:1:kept"
rm -f "$T/link-hangs"
echo "taskId=t workspace=id::/w/y" > "$T/receipt"
rc=$(on on.json --on remote-a 7 "$T/spec" 652 652)
check "--on: a receipt with no dispatch id names no command to run" \
  "$rc:$(grep -c '^item 7 is not linked: no dispatch id in the start receipt, link the worker on remote-a by hand' "$T/out"):$(grep -c 'bot item link' "$T/out"):$([ -f "$T/link-args" ] && echo linked || echo none)" "0:1:0:none"
rm -f "$T/receipt"
check "--on with item -: no link" "$(on on.json --on remote-a - "$T/spec"):$([ -f "$T/link-args" ] && echo linked || echo none)" "0:none"

echo "{\"result\":{\"repos\":[$(repo rid-other o/beta),$(repo rid-listed O/Alpha)]}}" > "$T/repos"
check "--on=<env>: exit 0" "$(on noid.json --on=remote-a --name=my-name - "$T/spec")" 0
check "--on: repo id from the server's listing" "$(arg --environment list-args):$(arg --repo)" "remote-a:id:rid-listed"
for repos in "$(repo rid-other o/beta)" "$(repo a o/alpha),$(repo b o/alpha)"; do
  echo "{\"result\":{\"repos\":[$repos]}}" > "$T/repos"
  check "--on: no single repo id: exit 2, no start, no lock" \
    "$(on noid.json --on remote-a 7 "$T/spec" 652 652):$([ -f "$T/start-args" ] && echo started || echo none):$(held):$(grep -c 'set orca_repo_ids.remote-a' "$T/out")" "2:none:dropped:1"
done
echo 'not json' > "$T/repos"
check "--on: an unreadable listing starts nothing" "$(on noid.json --on remote-a 7 "$T/spec" 652 652):$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"
touch "$T/start-fails"
check "--on: a failed remote start drops the lock" "$(on on.json --on remote-a 7 "$T/spec" 652 652):$(held)" "1:dropped"
rm -f "$T/start-fails"
check "--name with no value starts nothing" "$(on on.json 7 "$T/spec" --name):$([ -f "$T/start-args" ] && echo started || echo none)" "2:none"

# Orca suffixes a taken name, so the printed name is the one in the receipt.
named() { # $1 = workspace= text of the receipt. Prints "<exit> <workspace line> <warnings> <lock>".
  echo "dispatchId=d taskId=t runId=r state=ready terminal=term_x workspace=$1" > "$T/receipt"
  local rc; rc=$(on on.json --on remote-a --name my-name 7 "$T/spec" 652 652)
  echo "$rc $(grep '^workspace=' "$T/out") $(grep -c '^WARNING: .*my-name-2.*not my-name$' "$T/out") $(held)"
  rm -f "$T/receipt"
}
want="0 workspace=my-name-2 on remote-a 1 kept"
check "--on: a suffixed name is printed, with a warning" "$(named 'id::/w/my-name-2')" "$want"
check "--on: a Windows path with spaces" "$(named 'id::C:\work space\orca\my-name-2')" "$want"
check "--on: the name stops at the next key= part" "$(named 'id::/w/my-name-2 state=ready terminal=term_x')" "$want"

# TERM or INT on the process group during a start frees the lock, so the next start takes it at once.
cut() { # $1 = signal name, rest = start.sh arguments. Prints "<exit> <lock>".
  rm -rf "$T/locks" "$T/hanging"; touch "$T/hang"
  PROJECTS_JSON=$T/on.json START_LOCKS="$T/locks" python3 -c '
import os, signal, subprocess, sys, time
p = subprocess.Popen(sys.argv[3:], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
for _ in range(1000):
    if os.path.exists(sys.argv[2]): break
    time.sleep(0.02)
else: sys.exit("the start never reached orca")
if not os.path.isdir(os.environ["START_LOCKS"] + "/652"): sys.exit("no lock was taken")
sig = getattr(signal, "SIG" + sys.argv[1])
for _ in range(40):  # a signal sent while a child is still forking can be lost, so send it again until the start exits
    os.killpg(p.pid, sig)
    try: print(p.wait(timeout=0.5), end=""); break
    except subprocess.TimeoutExpired: pass
else: sys.exit("the start ignored " + sys.argv[1])' "$1" "$T/hanging" bash "$HERE/start.sh" "${@:2}"
  echo " $(held)"; rm -f "$T/hang"
}
check "TERM during a remote start frees the lock" "$(cut TERM --on remote-a 7 "$T/spec" 652 652)" "143 dropped"
check "INT during a remote start frees the lock" "$(cut INT --on remote-a 7 "$T/spec" 652 652)" "130 dropped"
check "TERM during a local start frees the lock" "$(cut TERM 7 "$T/spec" 652 652)" "143 dropped"

[ $fail = 0 ] || [ ! -f "$T/err" ] || cat "$T/err"; exit $fail
