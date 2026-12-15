# Run commands side by side, then replay each one's output in start order.
# Sourced by tests. The caller sets par_dir (an existing folder) first.
#   par_start <label> <command...>   start the command in a background subshell
#   par_wait                         wait for all of them, print their output,
#                                    return 1 when any one exited non-zero
# No `wait -n`: each pid is waited for in turn, so Bash 3.2 and Linux Bash agree.
par_jobs=
par_start() {
  local label=$1; shift
  ( "$@" ) > "$par_dir/$label.out" 2>&1 &
  par_jobs="$par_jobs $!:$label"
}
par_wait() {
  local job rc=0 code
  for job in $par_jobs; do
    code=0
    wait "${job%%:*}" || code=$?
    cat "$par_dir/${job#*:}.out"
    [ "$code" = 0 ] || { echo "FAIL ${job#*:} exited $code"; rc=1; }
  done
  par_jobs=
  return $rc
}
