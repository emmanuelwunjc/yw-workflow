#!/usr/bin/env bash
# PreToolUse(Bash, PowerShell) hook: mechanically enforces the git-safety rules stated in
# your CLAUDE.md's "Git Workflow and Concurrent Work" and "Executing actions
# with care" sections, instead of relying on the model to remember them.
# Wired by this plugin's hooks/hooks.json under PreToolUse (matchers: Bash, PowerShell).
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

# One deadline for the whole guard, in seconds from its start, inside its 60 s hook limit. At the
# first number the command is refused, in either plan or in a check. At the second the reminders stop.
DENY_LIMIT=40
NOTE_LIMIT=45
((SECONDS >= 0)) || SECONDS=0

# A closed stdin is opened on /dev/null, so it reads as empty input.
{ : 3<&0; } 2>/dev/null || exec </dev/null
input="$(cat)"

# True when no letter case of git is left after the quote marks, `\` and `$` are removed.
# With no answer from tr or grep, this is false and the command is read.
no_git() {
  local bare
  bare="$(printf '%s' "$1" | LC_ALL=C tr -d '"'\''\\$')" || return 1
  [ "$(printf '%s' "$bare" | LC_ALL=C grep -ci git 2>/dev/null)" = 0 ]
}

# An early end, before jq and python3 start: the command can be read, and no word of the
# input can be git. Other input goes on to the checks below.
# grep checks the command: a Bash pattern takes minutes for a long one.
if [[ "$input" != *'\u'* ]] && no_git "$input" && printf '%s' "$input" |
  LC_ALL=C grep -qzE '^[[:space:]]*\{.*"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*".*\}[[:space:]]*$' 2>/dev/null; then
  exit 0
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${GIT_SAFETY_PYTHON:-python3}"

# True when the input cannot be read or does not match the expected event shape.
# jq says so, else python3, else the outer braces. A program that is absent is not the input's fault.
unreadable() {
  if [ "$(printf '{}' | jq -r type 2>/dev/null | tr -d '\r')" = object ]; then
    [ "$(printf '%s' "$input" | jq -rs 'length == 1 and (.[0] | type) == "object" and ((.[0] | has("tool_name") | not) or (.[0].tool_name | type) == "string") and ((.[0] | has("tool_input") | not) or ((.[0].tool_input | type) == "object" and ((.[0].tool_name != "Bash" and .[0].tool_name != "PowerShell") or (.[0].tool_input | has("command") | not) or (.[0].tool_input.command | type) == "string")))' 2>/dev/null | tr -d '\r')" != true ]
    return
  fi
  local parse='import json,sys; d=json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace")); ti=d.get("tool_input") if isinstance(d, dict) else None; sys.exit(0 if isinstance(d, dict) and ("tool_name" not in d or isinstance(d["tool_name"], str)) and ("tool_input" not in d or (isinstance(ti, dict) and (d.get("tool_name") not in ("Bash", "PowerShell") or "command" not in ti or isinstance(ti["command"], str)))) else 1)'
  if printf '{}' | "$PY" -I -c "$parse" 2>/dev/null; then
    ! printf '%s' "$input" | "$PY" -I -c "$parse" 2>/dev/null
    return
  fi
  local braces=$'^(\xef\xbb\xbf)?[[:space:]]*\\{.*\\}[[:space:]]*$'
  ! [[ "$input" =~ $braces ]]
}

# The rules did not get the call. Input that cannot be read is refused, and printf
# needs no jq. A readable call with an absent program: refuse a commit or push,
# where exit code 2 blocks without jq.
refuse_unread() {
  if unreadable; then
    printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"git-safety-guard: the hook input is unreadable, so this call is refused. If this repeats, a person must repair the plugin by hand."}}'
    exit 0
  fi
  # Only the command field counts. `grep -q` would stop early and break the pipe.
  local field
  field="$(printf '%s' "$input" | LC_ALL=C grep -oE '"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"')"
  if [[ "$field" == *[Gg][Ii][Tt]* && ( "$field" == *push* || "$field" == *commit* ) ]]; then
    echo "git-safety-guard: cannot read this call ($1 failed), so commit and push are blocked. Check that jq and python3 run in this shell." >&2
    exit 2
  fi
  exit 0
}

# Windows (Git Bash), `.exe` names and PowerShell: hook_io.py rewrites the command first.
win="${YW_HOOK_WINDOWS:-}"
case "${OSTYPE:-}" in msys*|cygwin*) win=1 ;; esac
export YW_HOOK_WINDOWS="$win"
if [ "$win" = 1 ] || [[ "$input" == *.exe* || "$input" == *'"PowerShell"'* ]]; then
  readable="$(printf '%s' "$input" | "$PY" "$SCRIPT_DIR/hook_io.py")" && [ -n "$readable" ] || refuse_unread hook_io.py
  input="$readable"
fi

# One jq call. @sh quotes each value, so newlines, tabs and quotes survive eval.
# Windows jq ends lines with CRLF, so strip CR from what it prints.
cmd="" sid="nosession" event_cwd=""
fields="$(printf '%s' "$input" | jq -rs '
  if length == 1 and (.[0] | type) == "object" and ((.[0] | has("tool_name") | not) or (.[0].tool_name | type) == "string") and ((.[0] | has("tool_input") | not) or ((.[0].tool_input | type) == "object" and ((.[0].tool_name != "Bash" and .[0].tool_name != "PowerShell") or (.[0].tool_input | has("command") | not) or (.[0].tool_input.command | type) == "string"))) then .[0] else error("no object") end |
  @sh "cmd=\(.tool_input.command // "" | tostring)",
  @sh "sid=\(.session_id // "nosession" | tostring)",
  @sh "event_cwd=\(.cwd // "" | tostring)"' 2>/dev/null | tr -d '\r')" || refuse_unread jq
# A jq that exits 0 with nothing or broken text has not read the call either.
[[ "$fields" == cmd=*event_cwd=* ]] && eval "$fields" || refuse_unread jq
[ -z "$cmd" ] && exit 0
# The computer can find a program by a name in another letter case.
no_git "$cmd" && exit 0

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
  local aliases="$1" text="$2" name value key
  local expanded="$text"
  while read -r name value; do
    [ -z "$name" ] && continue
    key="${name#alias.}"
    if printf '%s' "$expanded" | grep -Eq "(^|[^A-Za-z0-9_-])git +$key(\$|[^A-Za-z0-9_-])"; then
      expanded="$expanded ## alias:$key expands to: git $value"
    fi
  done <<< "$aliases"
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
  local dir="$1" c_raw="$2" n_raw="$3" branch c_cmd n_cmd aliases
  ((SECONDS < DENY_LIMIT)) ||
    deny "git-safety-guard: this command takes too long to check, so it is refused. Run the git command on its own."
  branch="$(git -C "$dir" branch --show-current 2>/dev/null || true)"
  aliases="$(git -C "$dir" config --get-regexp '^alias\.' 2>/dev/null || true)"
  # Both forms get expanded: c_raw keeps global flags such as -c, n_raw drops them.
  c_cmd="$c_raw" n_cmd="$n_raw"
  if [ -n "$aliases" ]; then
    c_cmd="$(expand_aliases "$aliases" "$c_raw")"
    if [ "$c_raw" = "$n_raw" ]; then n_cmd="$c_cmd"; else n_cmd="$(expand_aliases "$aliases" "$n_raw")"; fi
  fi
  n_cmd="$(printf '%s' "$n_cmd" | sed -E 's/git +(-C +[^ ]+ +|-c +[^ ]+ +)+/git /g')"

  # 1. Never skip hooks/signing on commit or push.
  if printf '%s' "$n_cmd" | grep -Eq 'git +(commit|push)[^;&|]*--no-verify\b'; then
    deny "CLAUDE.md: never skip hooks (--no-verify) unless explicitly requested by the user. Ask first if you believe this case warrants it."
  fi
  if printf '%s' "$n_cmd" | grep -Eq 'git +commit[^;&|]*--no-gpg-sign\b'; then
    deny "CLAUDE.md: never bypass commit signing (--no-gpg-sign) unless explicitly requested by the user."
  fi
  if printf '%s' "$c_cmd" | grep -Eiq 'core\.hooksPath' && printf '%s' "$n_cmd" | grep -Eq 'git +(commit|push)\b'; then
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
  ((SECONDS < NOTE_LIMIT)) || return 0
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

plan="$(printf '%s' "$input" | "$PY" "$SCRIPT_DIR/git_safety_path.py" "$((DENY_LIMIT - SECONDS))" 2>/dev/null || true)"
# A command with `$` gets a second plan, which judges its other forms too. With no second plan, a
# commit or push is refused.
if [[ "$cmd" == *'$'* && "$plan" != *'"action": "deny"'* ]]; then
  if more="$(printf '%s' "$input" | "$PY" "$SCRIPT_DIR/git_safety_plan.py" "$((DENY_LIMIT - SECONDS))" 2>/dev/null)" && [ -n "$more" ]; then
    plan="$more"
  elif [[ "$cmd" == *push* || "$cmd" == *commit* ]]; then
    deny "git-safety-guard: cannot read this command, so it is refused. Run the git command on its own."
  fi
fi
# One jq call for the whole plan. hit_* hold one row per (command, directory).
action="" reason=""
fallback_dirs=() hit_dirs=() hit_check=() hit_norm=()
eval "$(printf '%s' "$plan" | jq -r '
  [.commands[]? | . as $c | .dirs[] | {d: ., c: $c.check_cmd, n: $c.norm_cmd}] as $hits
  | @sh "action=\(.action // "")",
    @sh "reason=\(.reason // "")",
    "fallback_dirs=(\(.fallback_dirs // [] | @sh))",
    "hit_dirs=(\($hits | map(.d) | @sh))",
    "hit_check=(\($hits | map(.c) | @sh))",
    "hit_norm=(\($hits | map(.n) | @sh))"' 2>/dev/null | tr -d '\r')"

if [ "$action" = "deny" ]; then
  deny "$reason"
fi
# No plan means the push rule did not run.
if [ -z "$action" ] && [[ "$cmd" == *push* ]]; then
  deny "git-safety-guard: cannot check where this push goes, so it is refused. Check that python3 and jq run in this shell."
fi

# Index loops: Bash 3.2 rejects "${empty[@]}" under set -u.
for ((i = 0; i < ${#hit_dirs[@]}; i++)); do
  check_denies "${hit_dirs[i]}" "${hit_check[i]}" "${hit_norm[i]}"
done

check_hit_notes() {
  local i
  for ((i = 0; i < ${#hit_dirs[@]}; i++)); do
    check_notes "${hit_dirs[i]}" "$cmd" "${hit_norm[i]}"
  done
}

if [ "$action" = "parsed" ]; then
  check_hit_notes
  exit 0
fi

norm_fallback="$(printf '%s' "$cmd" | sed -E 's/git +(-C +[^ ]+ +|-c +[^ ]+ +)+/git /g')"
tdir="$(target_dir "$cmd" "$start_dir")"
fb_dirs=()
for ((i = 0; i < ${#fallback_dirs[@]}; i++)); do
  [ -n "${fallback_dirs[i]}" ] && fb_dirs+=("${fallback_dirs[i]}")
done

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

check_hit_notes

for d in "${fb_dirs[@]}"; do
  check_notes "$d" "$cmd" "$norm_fallback"
done
exit 0
