#!/usr/bin/env bash
# PreToolUse(Bash) hook: mechanically enforces the git-safety rules stated in
# your CLAUDE.md's "Git Workflow and Concurrent Work" and "Executing actions
# with care" sections, instead of relying on the model to remember them.
# Wired by this plugin's hooks/hooks.json under PreToolUse (matcher: Bash).
#
# Known structural limit, not fixable from inside this script: it only ever
# runs when a git command reaches the local Bash tool. An agent given
# `isolation: "remote"` runs in a separate cloud environment where this file
# and its settings.json wiring do not exist, and any non-Bash tool with shell
# access would not match the "Bash" hook matcher either. Both need to be
# handled by choosing not to grant remote isolation (or other shell-capable
# tools) to sessions that share a working tree this hook is supposed to protect.
set -uo pipefail

input="$(cat)"
cmd="$(printf '%s' "$input" | jq -r '.tool_input.command // empty')"
sid="$(printf '%s' "$input" | jq -r '.session_id // "nosession"')"
[ -z "$cmd" ] && exit 0

SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do
  DIR="$(cd -P "$(dirname "$SRC")" && pwd)"
  SRC="$(readlink "$SRC")"
  [[ "$SRC" != /* ]] && SRC="$DIR/$SRC"
done
HOOK_DIR="$(cd -P "$(dirname "$SRC")" && pwd)"
PY="${GIT_SAFETY_PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || PY=/usr/bin/python3

deny() {
  jq -n --arg reason "$1" \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

note() {
  jq -n --arg msg "$1" '{systemMessage:$msg}'
  exit 0
}

if ! parsed="$(printf '%s' "$input" | "$PY" "$HOOK_DIR/git_safety_parser.py")"; then
  deny "CLAUDE.md: git-safety-guard parser failed; refusing to run command unchecked."
fi
if ! cmd_count="$(printf '%s' "$parsed" | jq -e 'if (.commands | type) == "array" then (.commands | length) else error("bad") end' 2>/dev/null)"; then
  deny "CLAUDE.md: git-safety-guard received invalid parser output; refusing to run command unchecked."
fi
block_reason="$(printf '%s' "$parsed" | jq -r '.block_reason // empty')"
if [ -n "$block_reason" ]; then
  deny "$block_reason"
fi
[ "$cmd_count" -eq 0 ] && exit 0

marker="${TMPDIR:-/tmp}/claude-git-status-seen-${sid}"

# Pass 1: check all blocking rules before any non-blocking note can exit 0.
while IFS= read -r item; do
  resolved_dir="$(printf '%s' "$item" | jq -r '.dir // empty')"
  dir_why="$(printf '%s' "$item" | jq -r '.dir_why // empty')"
  subcmd="$(printf '%s' "$item" | jq -r '.subcmd')"
  core_hooks_path="$(printf '%s' "$item" | jq -r '.core_hooks_path')"
  no_verify="$(printf '%s' "$item" | jq -r '.no_verify')"
  no_gpg_sign="$(printf '%s' "$item" | jq -r '.no_gpg_sign')"
  push_force="$(printf '%s' "$item" | jq -r '.push_force')"

  # Refuse to guess $PWD when cd/pushd/popd/-C left the target unreadable.
  if [ -z "$resolved_dir" ] && { [ "$subcmd" = "commit" ] || [ "$subcmd" = "push" ]; }; then
    deny "CLAUDE.md: cannot resolve target repo directory (${dir_why:-unknown path}). Re-run with an explicit literal path: git -C <literal path> $subcmd ..."
  fi

  # 1. Never skip hooks/signing on commit or push.
  if [ "$no_verify" = "true" ] && { [ "$subcmd" = "commit" ] || [ "$subcmd" = "push" ]; }; then
    deny "CLAUDE.md: never skip hooks (--no-verify) unless explicitly requested by the user. Ask first if you believe this case warrants it."
  fi
  if [ "$no_gpg_sign" = "true" ] && [ "$subcmd" = "commit" ]; then
    deny "CLAUDE.md: never bypass commit signing (--no-gpg-sign) unless explicitly requested by the user."
  fi
  if [ "$core_hooks_path" = "true" ] && { [ "$subcmd" = "commit" ] || [ "$subcmd" = "push" ]; }; then
    deny "CLAUDE.md: setting core.hooksPath disables local git hooks the same way --no-verify does. Same rule applies: do not, unless the user explicitly asked for it."
  fi

  branch=""
  if [ -n "$resolved_dir" ]; then
    branch="$(git -C "$resolved_dir" branch --show-current 2>/dev/null || true)"
  fi

  # 2. No direct commits to main/master in the resolved target repo.
  if [ "$subcmd" = "commit" ] && { [ "$branch" = "main" ] || [ "$branch" = "master" ]; }; then
    deny "CLAUDE.md: trunk-based workflow. Branch off ($branch) before committing instead of committing directly to it. Create a short-lived feature/fix branch first."
  fi

  # 3. Force-push to main/master needs explicit user confirmation.
  if [ "$subcmd" = "push" ] && [ "$push_force" = "true" ]; then
    while IFS= read -r target; do
      [ -z "$target" ] && target="$branch"
      if [ "$target" = "main" ] || [ "$target" = "master" ]; then
        deny "CLAUDE.md: force-pushing $target is hard to reverse and affects shared state. Confirm explicitly with the user before running this, do not just execute it."
      fi
    done < <(printf '%s' "$item" | jq -r '.push_targets[]')
  fi
done < <(printf '%s' "$parsed" | jq -c '.commands[]')

# Pass 2: record git status checks and emit Rule 4 / Rule 5 notes.
while IFS= read -r item; do
  subcmd="$(printf '%s' "$item" | jq -r '.subcmd')"
  if [ "$subcmd" = "status" ]; then
    touch "$marker" 2>/dev/null || true
    continue
  fi

  # 4. Destructive commands should follow a git status check in this session.
  destructive="$(printf '%s' "$item" | jq -r '.destructive')"
  if [ "$destructive" = "true" ] && [ ! -f "$marker" ]; then
    note "CLAUDE.md reminder: run 'git status' before a destructive command like this one ($cmd), and stash/commit anything uncommitted first."
  fi

  # 5. Never move the working tree while another session is active there.
  tree_move="$(printf '%s' "$item" | jq -r '.tree_move')"
  resolved_dir="$(printf '%s' "$item" | jq -r '.dir // empty')"
  if [ "$tree_move" = "true" ] && [ -n "$resolved_dir" ] && [ ! -f "$marker" ]; then
    dirty="$(git -C "$resolved_dir" status --porcelain 2>/dev/null | head -1)"
    if [ -n "$dirty" ]; then
      note "CLAUDE.md: this working tree has uncommitted changes. If they are not yours, another session is active here. Do not move the tree. Use 'git worktree add <path> -b <branch>' instead. Run 'git status' to confirm before proceeding."
    fi
  fi
done < <(printf '%s' "$parsed" | jq -c '.commands[]')

exit 0
