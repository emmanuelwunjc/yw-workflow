#!/bin/bash
# Open a grill on a ticket of the project as its own workspace, with the active grill agent in a
# terminal that the owner answers in (owner rule 2026-12-01: every agent the loop starts is a CLI terminal).
# Owner HARD rule 2026-12-04: never auto-open grills; requires explicit --owner-approved after
# explicit owner go-ahead via the boss bot.
# Agent, model, effort and surface come from tools/yw_models.py (role: grill).
# Usage: start-grill.sh --owner-approved [--project <name>] [--dry-run] <ticket> [extra topic text]
# The repo and the Orca repo id come from projects.json (project.sh).
# Refuses (exit 1) when --owner-approved is omitted, before any orca, gh, or worktree calls.
# Refuses (exit 1) when a workspace named grill-<ticket> or grill-<ticket>-* already exists.
# Stops (exit 1) when `orca worktree ps` is truncated, because a hidden row can hide that grill.
# Fails (exit 1) and removes the new workspace when the create opens no term_ terminal (e.g. a chat).
# Prints the new workspace path. --dry-run prints the orca command and runs nothing.
set -euo pipefail
LOOP=$(cd "$(dirname "$0")" && pwd)
owner_approved=0 dry=0 rest_args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --owner-approved) owner_approved=1; shift ;;
    --dry-run) dry=1; shift ;;
    --project)
      [ $# -ge 2 ] || { echo "--project needs a name" >&2; exit 2; }
      rest_args+=("$1" "$2"); shift 2 ;;
    --project=*|--all-projects)
      rest_args+=("$1"); shift ;;
    --) shift; rest_args+=("$@"); break ;;
    -*)
      echo "unknown option: $1" >&2
      echo "usage: start-grill.sh --owner-approved [--project <name>] [--dry-run] <ticket> [extra topic text]" >&2
      exit 2 ;;
    *) rest_args+=("$@"); break ;;
  esac
done
if [ "$owner_approved" != 1 ]; then
  echo "refused: grills require explicit owner go-ahead (via the boss bot) and --owner-approved" >&2
  exit 1
fi
. "$LOOP/project.sh" ${rest_args[@]+"${rest_args[@]}"}; set -- ${ARGS[@]+"${ARGS[@]}"}
[ "$ALL_PROJECTS" = 0 ] || { echo "start-grill.sh takes one project" >&2; exit 2; }
R=$(pget repo); RID=$(pget orca_repo_id)
t=${1:?usage: start-grill.sh --owner-approved [--project <name>] [--dry-run] <ticket> [extra topic text]}; shift
topics=${*:-}
case "$t" in *[!0-9]*) echo "ticket must be a number: $t" >&2; exit 1 ;; esac

ps_json=$(orca worktree ps --json --limit 100000)
[ "$(jq -r '.result.truncated' <<<"$ps_json")" = false ] || { echo "orca worktree ps output is truncated, so an open grill can hide. Stop." >&2; exit 1; }
# Only grills of this project's Orca repo count: ticket numbers of two repos overlap.
grills=$(python3 -c '
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
for w in json.load(sys.stdin.buffer)["result"]["worktrees"]:
    if w.get("repoId") == sys.argv[1] and os.path.basename(w.get("path") or "").startswith("grill-"):
        print(w["path"])' "$RID" <<<"$ps_json")
existing=$(printf '%s\n' "$grills" | grep -E "/grill-$t(-|\$)" || true)
[ -n "$existing" ] && { echo "refused: a grill workspace for #$t exists: $existing" >&2; exit 1; }

issue_json=$(gh issue view "$t" -R $R --json labels,title)
title=$(python3 -I -c 'import json, os, sys; sys.stdout.reconfigure(encoding="utf-8"); print(json.loads(os.fsencode(sys.argv[1])).get("title") or "")' "$issue_json")
branch=$(python3 -I "$LOOP/branch_name.py" --ticket "$t" --issue-json "$issue_json")
slug=$(printf '%s' "$title" | tr 'A-Z' 'a-z' | tr -cs 'a-z0-9' '-' | sed 's/^-//; s/-$//' | cut -d- -f1-5)
name="grill-$t-$slug"
prompt="Repo: $R. Run the mattpocock-skills:grill-with-docs skill (or yw-workflow:grill) on ticket #$t ($title). Read the repo's CLAUDE.md, the files it names, and the ticket (gh issue view $t -R $R) first. You interview the owner Yiming live in this terminal, one decision at a time, with the AskUserQuestion (or ask_question) tool (2 to 4 options, recommended first).${topics:+ Topics: $topics.} Answer facts yourself from the repo, never ask what the repo answers. At the end write the decisions as ONE English comment on #$t and tell the owner. Chat with the owner may be in the owner's language. Do not change code."
flags_out=$(python3 -I "$LOOP/../../tools/yw_models.py" flags grill) || { echo "could not read model flags for grill" >&2; exit 1; }
ROLE_FLAGS=()
while IFS= read -r _f; do [ -n "$_f" ] && ROLE_FLAGS+=("$_f"); done <<< "$flags_out"
[ ${#ROLE_FLAGS[@]} -gt 0 ] || { echo "empty model flags for grill" >&2; exit 1; }
cmd=(orca worktree create --name "$name" --branch "$branch" --repo "id:$RID" "${ROLE_FLAGS[@]}" --no-parent --activate --prompt "$prompt" --json)

if [ $dry = 1 ]; then printf '%q ' "${cmd[@]}"; echo; exit 0; fi
cr=$("${cmd[@]}")
read -r term wpath < <(python3 -c '
import json, sys
import os; sys.stdout.reconfigure(encoding="utf-8")
r = json.loads(os.fsencode(sys.argv[1]))["result"]; w = r["worktree"]; o = (r.get("launch") or {}).get("outcome") or {}
print(o.get("handle") or "-", w.get("path") or w["id"].split("::", 1)[1])' "$cr") \
  || { echo "could not read the worktree create output, no grill started (check orca worktree ps): $cr" >&2; exit 1; }
if [[ "$term" != term_* ]]; then
  orca worktree rm --worktree "path:$wpath" --force >/dev/null 2>&1 || true
  echo "worktree create opened no agent terminal (handle $term), $wpath removed, no grill started: $cr" >&2; exit 1
fi
echo "$wpath"
