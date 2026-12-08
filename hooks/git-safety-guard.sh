#!/usr/bin/env bash
# PreToolUse(Bash) hook: mechanically enforces the git-safety rules stated in
# your CLAUDE.md's "Git Workflow and Concurrent Work" and "Executing actions
# with care" sections, instead of relying on the model to remember them.
# Wired by this plugin's hooks/hooks.json under PreToolUse (matcher: Bash).
#
# Known structural limit, not fixable from inside this script: it only ever
# runs when a git command reaches the local Bash tool. An agent given
# `isolation: "remote"` runs in a separate cloud environment where this file
# and its settings.json wiring don't exist, and any non-Bash tool with shell
# access wouldn't match the "Bash" hook matcher either. Neither is caught
# here; both need to be handled by choosing not to grant remote isolation (or
# other shell-capable tools) to sessions that share a working tree with
# something this hook is supposed to protect.
set -uo pipefail

input="$(cat)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${GIT_SAFETY_PYTHON:-python3}"

# On Windows jq ends each line with CRLF. A "\r" left on a directory name makes
# the branch lookup fail, and the commit on main passes.
windows=0
case "${OSTYPE:-}" in
  msys*|cygwin*)
    windows=1
    export PYTHONUTF8=1
    jq() { command jq "$@" | tr -d '\r'; }
    ;;
esac

# A PowerShell call, or `git.exe`, is rewritten to the form the rules read.
if [ "$windows" -eq 1 ] || [[ "$input" == *PowerShell* ]]; then
  normalized="$(printf '%s' "$input" | "$PY" "$SCRIPT_DIR/hook_io.py" 2>/dev/null)" &&
    [ -n "$normalized" ] && input="$normalized"
fi

# A guard that cannot read the call must not wave a commit or push through.
if ! printf '%s' "$input" | jq -e . >/dev/null 2>&1; then
  case "$input" in
    *git*commit*|*git*push*)
      echo "Blocked: git-safety-guard cannot read this call (is jq installed and working?)." >&2
      exit 2
      ;;
  esac
  exit 0
fi

cmd="$(printf '%s' "$input" | jq -r '.tool_input.command // empty')"
sid="$(printf '%s' "$input" | jq -r '.session_id // "nosession"')"
event_cwd="$(printf '%s' "$input" | jq -r '.cwd // empty')"
[ -z "$cmd" ] && exit 0
case "$cmd" in *git*) ;; *) exit 0 ;; esac

start_dir="${event_cwd:-$PWD}"
marker="${TMPDIR:-/tmp}/claude-git-status-seen-${sid}"

# Fallback directory heuristic (origin/main floor) used only when complex or
# ambiguous shell syntax appears alongside git.
target_dir() {
  local text="$1" base="$2" dir hit
  dir="$base"
  hit="$(printf '%s' "$text" | grep -oE '(^|[;&]) *cd +[^ ;&]+' | tail -1 | sed -E 's/^[;&]* *cd +//')"
  [ -n "$hit" ] && dir="$hit"
  hit="$(printf '%s' "$text" | grep -oE -- '-C +[^ ;&]+' | tail -1 | sed -E 's/^-C +//')"
  [ -n "$hit" ] && dir="$hit"
  ( cd "$base" 2>/dev/null && cd "$dir" 2>/dev/null && pwd ) 2>/dev/null || printf '%s' "$base"
}

# A git alias can hide any command inside a name the rules below never
# checked for (`git config alias.cm "commit --no-verify"` then `git cm`).
# Expand known aliases into the string the rules actually match against, so
# `git cm` is judged as what it really runs, not as a name.
expand_aliases() {
  local dir="$1" text="$2" name value key
  local expanded="$text"
  while read -r name value; do
    [ -z "$name" ] && continue
    key="${name#alias.}"
    if printf '%s' "$expanded" | grep -Eq "(^|[^A-Za-z0-9_-])git +$key(\$|[^A-Za-z0-9_-])"; then
      expanded="$expanded ## alias:$key expands to: git $value"
    fi
  done < <(git -C "$dir" config --get-regexp '^alias\.' 2>/dev/null)
  printf '%s' "$expanded"
}

deny() {
  jq -n --arg reason "$1" \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

note() {
  jq -n --arg msg "$1" '{systemMessage:$msg}'
  exit 0
}

check_denies() {
  local dir="$1" c_raw="$2" n_raw="$3" branch c_cmd n_cmd
  branch="$(git -C "$dir" branch --show-current 2>/dev/null || true)"
  c_cmd="$(expand_aliases "$dir" "$c_raw")"
  n_cmd="$(expand_aliases "$dir" "$n_raw" | sed -E 's/git +(-C +[^ ]+ +|-c +[^ ]+ +)+/git /g')"

  # 1. Never skip hooks/signing on commit or push.
  if printf '%s' "$n_cmd" | grep -Eq 'git +(commit|push)[^;&|]*--no-verify\b'; then
    deny "CLAUDE.md: never skip hooks (--no-verify) unless explicitly requested by the user. Ask first if you believe this case warrants it."
  fi
  if printf '%s' "$n_cmd" | grep -Eq 'git +commit[^;&|]*--no-gpg-sign\b'; then
    deny "CLAUDE.md: never bypass commit signing (--no-gpg-sign) unless explicitly requested by the user."
  fi
  if printf '%s' "$c_cmd" | grep -Eq 'core\.hooksPath' && printf '%s' "$n_cmd" | grep -Eq 'git +(commit|push)\b'; then
    deny "CLAUDE.md: setting core.hooksPath disables local git hooks the same way --no-verify does. Same rule applies: don't, unless the user explicitly asked for it."
  fi

  # 2. No direct commits to main/master (trunk-based development).
  if [ "$branch" = "main" ] || [ "$branch" = "master" ]; then
    if printf '%s' "$n_cmd" | grep -Eq 'git +commit\b'; then
      deny "CLAUDE.md: trunk-based workflow. Branch off ($branch) before committing instead of committing directly to it. Create a short-lived feature/fix branch first."
    fi
  fi

  # 3. Force-push to main/master needs explicit user confirmation.
  if printf '%s' "$n_cmd" | grep -Eq 'git +push\b'; then
    local push_src push_line has_plus_refspec is_force target remote_seen w
    local -a words
    push_src="$(printf '%s' "$n_cmd" | sed 's/ ## alias:.*//')"
    push_line="$(printf '%s' "$push_src" | grep -oE 'git +push[^;&|]*')"
    read -r -a words <<< "$push_line"
    has_plus_refspec=0
    for w in "${words[@]:2}"; do
      case "$w" in +*) has_plus_refspec=1 ;; esac
    done
    is_force=0
    if printf '%s' "$push_src" | grep -Eq -- '--force-with-lease\b|--force\b|(^| )-f( |$)'; then is_force=1; fi
    if [ "$is_force" -eq 1 ] || [ "$has_plus_refspec" -eq 1 ]; then
      target=""
      remote_seen=0
      for w in "${words[@]:2}"; do
        case "$w" in -*) continue ;; esac
        if [ "$remote_seen" -eq 0 ]; then remote_seen=1; continue; fi
        target="${w#+}"
        target="${target##*:}"
        target="${target#refs/heads/}"
        break
      done
      [ -z "$target" ] && target="$branch"
      if [ "$target" = "main" ] || [ "$target" = "master" ]; then
        deny "CLAUDE.md: force-pushing $target is hard to reverse and affects shared state. Confirm explicitly with the user before running this, don't just execute it."
      fi
    fi
  fi
}

check_notes() {
  local dir="$1" raw="$2" n_cmd="$3" dirty
  # Remember that a status check happened this session, for rule 4 below.
  if printf '%s' "$n_cmd" | grep -Eq '(^|[;&|]) *git +status\b'; then
    touch "$marker" 2>/dev/null || true
  fi

  # 4. Destructive, working-tree-discarding commands should follow a git status check.
  if printf '%s' "$n_cmd" | grep -Eq 'git +reset +--hard\b|git +clean +-[a-zA-Z]*f|git +checkout +--( |$)|git +checkout +\.( |$)|git +restore\b'; then
    if [ ! -f "$marker" ]; then
      note "CLAUDE.md reminder: run 'git status' before a destructive command like this one ($raw), and stash/commit anything uncommitted first."
    fi
  fi

  # 5. Never move the working tree while another session is active there.
  if printf '%s' "$n_cmd" | grep -Eq 'git +(checkout|switch)\b|git +pull\b|git +stash\b'; then
    dirty="$(git -C "$dir" status --porcelain 2>/dev/null | head -1)"
    if [ -n "$dirty" ] && [ ! -f "$marker" ]; then
      note "CLAUDE.md: this working tree has uncommitted changes. If they are not yours, another session is active here -- do not move the tree. Use 'git worktree add <path> -b <branch>' instead. Run 'git status' to confirm before proceeding."
    fi
  fi
}

plan="$(printf '%s' "$input" | "$PY" "$SCRIPT_DIR/git_safety_path.py" 2>/dev/null || true)"
action="$(printf '%s' "$plan" | jq -r '.action // empty' 2>/dev/null || true)"

if [ "$action" = "deny" ]; then
  reason="$(printf '%s' "$plan" | jq -r '.reason')"
  deny "$reason"
fi

if [ "$action" = "parsed" ] || [ "$action" = "fallback" ]; then
  while IFS= read -r entry; do
    c_cmd="$(printf '%s' "$entry" | jq -r '.check_cmd')"
    n_cmd="$(printf '%s' "$entry" | jq -r '.norm_cmd')"
    while IFS= read -r d; do
      check_denies "$d" "$c_cmd" "$n_cmd"
    done < <(printf '%s' "$entry" | jq -r '.dirs[]')
  done < <(printf '%s' "$plan" | jq -c '.commands[]? // empty')
fi

if [ "$action" = "parsed" ]; then
  while IFS= read -r entry; do
    n_cmd="$(printf '%s' "$entry" | jq -r '.norm_cmd')"
    while IFS= read -r d; do
      check_notes "$d" "$cmd" "$n_cmd"
    done < <(printf '%s' "$entry" | jq -r '.dirs[]')
  done < <(printf '%s' "$plan" | jq -c '.commands[]? // empty')
  exit 0
fi

norm_fallback="$(printf '%s' "$cmd" | sed -E 's/git +(-C +[^ ]+ +|-c +[^ ]+ +)+/git /g')"
tdir="$(target_dir "$cmd" "$start_dir")"
fb_dirs=()
while IFS= read -r d; do
  [ -n "$d" ] && fb_dirs+=("$d")
done < <(printf '%s' "$plan" | jq -r '.fallback_dirs[]? // empty' 2>/dev/null || true)

if [ "${#fb_dirs[@]}" -eq 0 ]; then
  fb_dirs=("$tdir")
elif [ "$tdir" != "$start_dir" ]; then
  seen=0
  for d in "${fb_dirs[@]}"; do
    [ "$d" = "$tdir" ] && seen=1 && break
  done
  [ "$seen" -eq 0 ] && fb_dirs+=("$tdir")
fi

for d in "${fb_dirs[@]}"; do
  check_denies "$d" "$cmd" "$norm_fallback"
done

while IFS= read -r entry; do
  n_cmd="$(printf '%s' "$entry" | jq -r '.norm_cmd')"
  while IFS= read -r d; do
    check_notes "$d" "$cmd" "$n_cmd"
  done < <(printf '%s' "$entry" | jq -r '.dirs[]')
done < <(printf '%s' "$plan" | jq -c '.commands[]? // empty')

for d in "${fb_dirs[@]}"; do
  check_notes "$d" "$cmd" "$norm_fallback"
done
exit 0
