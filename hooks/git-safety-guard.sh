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
cmd="$(printf '%s' "$input" | jq -r '.tool_input.command // empty')"
sid="$(printf '%s' "$input" | jq -r '.session_id // "nosession"')"
[ -z "$cmd" ] && exit 0

# The directory a command actually operates on isn't always $PWD: `git -C
# <dir> ...` and a leading `cd <dir> &&`/`cd <dir>;` both redirect it. Without
# this, checking $PWD's branch lets `git -C <other-repo-on-main> commit` slip
# straight past rule 2 -- the hook would be judging the wrong repo entirely.
# Last `-C`/`cd` wins, matching git's own "last flag wins" precedent; this is
# a heuristic over the raw string, not a real shell parse, so it can still
# miss more exotic constructions (it's the same class of gap noted in rule 5's
# comment below, not a claim of full coverage).
target_dir() {
  local text="$1" dir="$PWD" hit
  hit="$(printf '%s' "$text" | grep -oE '(^|[;&]) *cd +[^ ;&]+' | tail -1 | sed -E 's/^[;&]* *cd +//')"
  [ -n "$hit" ] && dir="$hit"
  hit="$(printf '%s' "$text" | grep -oE -- '-C +[^ ;&]+' | tail -1 | sed -E 's/^-C +//')"
  [ -n "$hit" ] && dir="$hit"
  ( cd "$PWD" 2>/dev/null && cd "$dir" 2>/dev/null && pwd ) 2>/dev/null || printf '%s' "$PWD"
}

# A git alias can hide any command inside a name the rules below never
# checked for (`git config alias.cm "commit --no-verify"` then `git cm`).
# Expand known aliases into the string the rules actually match against, so
# `git cm` is judged as what it really runs, not as a name.
expand_aliases() {
  local text="$1" name value key
  local expanded="$text"
  while read -r name value; do
    [ -z "$name" ] && continue
    key="${name#alias.}"
    if printf '%s' "$expanded" | grep -Eq "(^|[^A-Za-z0-9_-])git +$key(\$|[^A-Za-z0-9_-])"; then
      # Prefixed with "git " so the existing "git +(commit|push)...--no-verify"
      # style regexes match inside this appended expansion the same way they
      # would against the flag written out literally.
      expanded="$expanded ## alias:$key expands to: git $value"
    fi
  done < <(git -C "$resolved_dir" config --get-regexp '^alias\.' 2>/dev/null)
  printf '%s' "$expanded"
}

resolved_dir="$(target_dir "$cmd")"
branch="$(git -C "$resolved_dir" branch --show-current 2>/dev/null || true)"
check_cmd="$(expand_aliases "$cmd")"
# `git -C <dir> commit` and `git -c k=v commit` put a global flag between
# "git" and the subcommand, so a plain `git +commit\b` regex never matches
# against check_cmd as-is. norm_cmd strips those known flag forms so the
# subcommand-adjacency checks in rules 1 and 2 still fire; check_cmd itself
# is kept unstripped since rule 1's core.hooksPath check needs to see the
# `-c core.hooksPath=...` flag it's specifically looking for.
norm_cmd="$(printf '%s' "$check_cmd" | sed -E 's/git +(-C +[^ ]+ +|-c +[^ ]+ +)+/git /g')"
marker="${TMPDIR:-/tmp}/claude-git-status-seen-${sid}"

deny() {
  jq -n --arg reason "$1" \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

note() {
  jq -n --arg msg "$1" '{systemMessage:$msg}'
  exit 0
}

# Remember that a status check happened this session, for rule 4 below.
if printf '%s' "$cmd" | grep -Eq '(^|[;&|]) *git +status\b'; then
  touch "$marker" 2>/dev/null || true
fi

# 1. Never skip hooks/signing on commit or push (CLAUDE.md: "never skip
#    hooks... or bypass signing... unless the user has explicitly requested").
#    Checked against check_cmd (alias-expanded) so `git cm` aliased to
#    `commit --no-verify` can't hide the flag behind a name.
if printf '%s' "$norm_cmd" | grep -Eq 'git +(commit|push)[^;&|]*--no-verify\b'; then
  deny "CLAUDE.md: never skip hooks (--no-verify) unless explicitly requested by the user. Ask first if you believe this case warrants it."
fi
if printf '%s' "$norm_cmd" | grep -Eq 'git +commit[^;&|]*--no-gpg-sign\b'; then
  deny "CLAUDE.md: never bypass commit signing (--no-gpg-sign) unless explicitly requested by the user."
fi
# core.hooksPath is the config-level equivalent of --no-verify: it disables
# git's local hooks just as effectively, without ever writing that flag.
# Checked against check_cmd (pre-flag-stripping) since norm_cmd would have
# already erased the very -c core.hooksPath=... flag this looks for.
if printf '%s' "$check_cmd" | grep -Eq 'core\.hooksPath' && printf '%s' "$norm_cmd" | grep -Eq 'git +(commit|push)\b'; then
  deny "CLAUDE.md: setting core.hooksPath disables local git hooks the same way --no-verify does. Same rule applies: don't, unless the user explicitly asked for it."
fi

# 2. No direct commits to main/master (CLAUDE.md: trunk-based development:
#    short-lived branches, not commits straight to trunk). branch is resolved
#    from the command's actual target dir (see target_dir above), not
#    blindly from the hook's own $PWD.
if [ "$branch" = "main" ] || [ "$branch" = "master" ]; then
  if printf '%s' "$norm_cmd" | grep -Eq 'git +commit\b'; then
    deny "CLAUDE.md: trunk-based workflow. Branch off ($branch) before committing instead of committing directly to it. Create a short-lived feature/fix branch first."
  fi
fi

# 3. Force-push to main/master needs explicit user confirmation, not a
#    silently-approved hook (CLAUDE.md: hard-to-reverse + affects shared
#    state → confirm first). The target is whatever branch the push command
#    actually names, not just the locally checked-out branch -- pushing some
#    other feature branch while sitting on main must not trip this.
if printf '%s' "$cmd" | grep -Eq 'git +push\b'; then
  push_line="$(printf '%s' "$cmd" | grep -oE 'git +push[^;&|]*')"
  read -r -a words <<< "$push_line"
  # A refspec's own leading "+" means force, same as --force/-f -- git's own
  # convention for "push, no matter what's there." Missing this let
  # `git push origin +main` force-push with no --force flag anywhere.
  has_plus_refspec=0
  for w in "${words[@]:2}"; do
    case "$w" in +*) has_plus_refspec=1 ;; esac
  done
  is_force=0
  if printf '%s' "$cmd" | grep -Eq -- '--force-with-lease\b|--force\b|(^| )-f( |$)'; then is_force=1; fi
  if [ "$is_force" -eq 1 ] || [ "$has_plus_refspec" -eq 1 ]; then
    target=""
    remote_seen=0
    for w in "${words[@]:2}"; do
      case "$w" in
        -*) continue ;;
      esac
      if [ "$remote_seen" -eq 0 ]; then remote_seen=1; continue; fi
      target="${w#+}"
      target="${target##*:}"
      # `main:refs/heads/main` and `main:main` both mean the same destination
      # as plain `main` -- strip the refs/heads/ prefix so a fully-qualified
      # ref path still compares equal instead of silently missing the check.
      target="${target#refs/heads/}"
      break
    done
    [ -z "$target" ] && target="$branch"
    if [ "$target" = "main" ] || [ "$target" = "master" ]; then
      deny "CLAUDE.md: force-pushing $target is hard to reverse and affects shared state. Confirm explicitly with the user before running this, don't just execute it."
    fi
  fi
fi

# 4. Destructive, working-tree-discarding commands should follow a git
#    status check in the same session (CLAUDE.md: "run git status before any
#    command that could discard uncommitted work").
if printf '%s' "$cmd" | grep -Eq 'git +reset +--hard\b|git +clean +-[a-zA-Z]*f|git +checkout +--( |$)|git +checkout +\.( |$)|git +restore\b'; then
  if [ ! -f "$marker" ]; then
    note "CLAUDE.md reminder: run 'git status' before a destructive command like this one ($cmd), and stash/commit anything uncommitted first."
  fi
fi

# 5. Never move the working tree while another session is active there.
#    (CLAUDE.md: "Concurrent and multi-agent work" -- never share one working
#    directory.) File ownership does not prevent this: checkout/pull/stash
#    move the WHOLE tree regardless of who owns which file. Added 2026-08-02
#    after two agents and the maintainer interleaved work in one checkout.
if printf '%s' "$cmd" | grep -Eq 'git +(checkout|switch)\b|git +pull\b|git +stash\b'; then
  # Uncommitted work you did not create means someone else is in this tree.
  dirty="$(git status --porcelain 2>/dev/null | head -1)"
  if [ -n "$dirty" ] && [ ! -f "$marker" ]; then
    note "CLAUDE.md: this working tree has uncommitted changes. If they are not yours, another session is active here -- do not move the tree. Use 'git worktree add <path> -b <branch>' instead. Run 'git status' to confirm before proceeding."
  fi
fi

exit 0
