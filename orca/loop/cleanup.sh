#!/usr/bin/env bash
# Close the terminals of finished worker workspaces of one project. Files stay on disk.
# Usage: cleanup.sh [--project <name> | --all-projects | --standalone [--root <dir>]] [--apply [--remove]] [--run-scoped]
# The project's ws_root, repo, git_dir, setup_links and retire_hold_days come from
# projects.json (projects.py). --all-projects runs once per project, each run
# after a `PROJECT <name>` line, and exits 1 when any run fails.
# --standalone (or automatic fallback when --project/--all-projects, PROJECTS_JSON,
# and $BOT_HOME/projects.json are all absent) runs without projects.json, gh, or
# status-sync.sh. --root <dir> scopes standalone mode to <dir> (when it is in
# orca worktree ps) or workspaces nested under it via realpath; without --root,
# standalone mode checks every workspace in orca worktree ps. Plain folders
# (non-git) close finished terminals and never retire or get removed; standalone
# local-only git repos (git-dir == git-common-dir and zero remotes) skip remote
# and PR checks, may retire, and never get removed.
# Default is a dry run: one line per workspace, CLOSE or KEEP with the reason.
# --apply runs `orca terminal close --worktree path:<dir> --all` for each CLOSE.
# --remove (requires --apply) closes terminals then runs `orca worktree rm` on
# eligible workspaces retired at least RETIRE_HOLD_DAYS (or retire_hold_days) ago.
# --run-scoped (owner in chat; refused under CLEANUP_KIND=daily) proceeds when
# worker-list is scoped to one Run, with no retire or remove.
# Every run appends TSV lines to $BOT_HOME/logs/ledger.tsv (or CLEANUP_LEDGER).
# One run per project at a time (run-lock.sh); a gh or orca call over
# LOOP_CALL_SECS (default 300) is cut with TIMEOUT.
# Implementation modules: cleanup_collect.sh, cleanup_decide.sh, cleanup_apply.sh.
set -euo pipefail
LOOP=$(cd "$(dirname "$0")" && pwd)
standalone=0 root_arg= has_proj=0 all_proj=0 rest=()
while [ $# -gt 0 ]; do
  case "$1" in
    --standalone) standalone=1; shift ;;
    --root) [ $# -ge 2 ] || { echo "--root needs a folder" >&2; exit 2; }; root_arg=$2; shift 2 ;;
    --root=*) root_arg=${1#*=}; shift ;;
    --project) [ $# -ge 2 ] || { echo "--project needs a name" >&2; exit 2; }; has_proj=1; rest+=("$1" "$2"); shift 2 ;;
    --project=*) has_proj=1; rest+=("$1"); shift ;;
    --all-projects) all_proj=1; rest+=("$1"); shift ;;
    *) rest+=("$1"); shift ;;
  esac
done
[ -n "${BOT_HOME:-}" ] || { echo "BOT_HOME is not set: export the bot's home folder, e.g. BOT_HOME=~/.orca/bots/<bot>" >&2; exit 2; }
if [ -n "$root_arg" ]; then
  [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] || { echo "--root is for standalone mode only" >&2; exit 2; }
  standalone=1
  [ -d "$root_arg" ] || { echo "root folder does not exist: $root_arg" >&2; exit 2; }
  case "$root_arg" in /*) root=${root_arg%/} ;; *) root=$(cd "$root_arg" && pwd) ;; esac
  [ -n "$root" ] || root=/
fi
if [ "$standalone" = 1 ]; then
  [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] || { echo "--standalone cannot be combined with --project or --all-projects" >&2; exit 2; }
elif [ "$has_proj" = 0 ] && [ "$all_proj" = 0 ] && [ -z "${PROJECTS_JSON:-}" ] && [ ! -f "$BOT_HOME/projects.json" ]; then
  standalone=1
fi
if [ "$standalone" = 0 ]; then
  . "$LOOP/project.sh" ${rest[@]+"${rest[@]}"}; set -- ${ARGS[@]+"${ARGS[@]}"}
  if [ "$ALL_PROJECTS" = 1 ]; then
    rc=0 names=$(pall) || exit 2
    for p in $names; do echo "PROJECT $p"; bash "$0" --project "$p" "$@" || rc=1; done
    exit $rc
  fi
  # One Python call reads every field as shell assignments. A missing field exits
  # 2 in projects.py. setup_links is optional, and retire_hold_days is read only
  # when RETIRE_HOLD_DAYS is unset. -B: the import leaves no __pycache__ here.
  # git_dir is any checkout of the repo: every workspace shares its `origin`.
  # setup_target: untracked symlinks into the primary checkout come from the
  # session setup (e.g. .venv), so they are not worker output. One per line.
  fields=$(python3 -I -B -c '
import shlex, sys
sys.path.insert(0, sys.argv[1])
import projects

sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
name = sys.argv[2]
proj = projects.project(name)

def get(key):
    return projects.show(projects.dig(proj, key, f"project {name}")).rstrip("\n")

out = {"root": get("ws_root"), "repo": get("repo")}
out["setup_target"] = get("setup_links") if "setup_links" in proj else ""
out["git_dir"] = get("git_dir")
out["hold"] = sys.argv[3] or get("retire_hold_days")
for key, value in out.items():
    print(f"{key}={shlex.quote(value)}")
' "$LOOP" "$PROJECT" "${RETIRE_HOLD_DAYS:-}") || exit 2
  eval "$fields"
  project=$PROJECT
else
  set -- ${rest[@]+"${rest[@]}"}
  PROJECT=standalone project=standalone root=${root:-} repo= setup_target= git_dir=
  hold=${RETIRE_HOLD_DAYS:-7}
fi
apply=0 run_scoped=0 remove=0 scoped=false
for arg in "$@"; do
  case "$arg" in
    --apply) apply=1 ;;
    --run-scoped) run_scoped=1 ;;
    --remove) remove=1 ;;
    *) echo "usage: $0 [--project <name> | --all-projects | --standalone [--root <dir>]] [--apply [--remove]] [--run-scoped]" >&2; exit 2 ;;
  esac
done
[ "$remove$apply" = 10 ] && { echo "--remove needs --apply: the terminals close first." >&2; exit 2; }
ledger=${CLEANUP_LEDGER:-$BOT_HOME/logs/ledger.tsv}; mkdir -p "$(dirname "$ledger")"
kind=${CLEANUP_KIND:-manual}
case "$kind" in daily | load | manual) ;; *) echo "CLEANUP_KIND is daily, load or manual" >&2; exit 2 ;; esac
# The owner allowed the daily run to close and remove by rule (2026-11-24, #246).
# A Run-scoped worker list still needs the owner in chat.
[ "$kind" = daily ] && [ "$run_scoped" = 1 ] && { echo "CLEANUP_KIND=daily: --run-scoped needs the owner in chat. Stop." >&2; exit 2; }
case "$hold" in "" | *[!0-9]*) echo "RETIRE_HOLD_DAYS is a whole number of days" >&2; exit 2 ;; esac
# One run per project at a time, and a time limit on each gh and orca call (#354).
. "$LOOP/run-lock.sh"; run_lock

WS_MAP=$(mktemp)
trap 'rm -f "${WS_MAP:-}"; run_unlock' EXIT

. "$LOOP/cleanup_collect.sh"
. "$LOOP/cleanup_decide.sh"
. "$LOOP/cleanup_apply.sh"

cleanup_collect
cleanup_evaluate
cleanup_report_and_apply
