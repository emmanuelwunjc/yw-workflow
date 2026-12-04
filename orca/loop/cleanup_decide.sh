# Workspace verdict and lifecycle decision logic, sourced by cleanup.sh.

ws_name() { # dir -> display name
  local n
  n=$(awk -F'\t' -v p="$1" '$2 == p {print $1; exit}' "$WS_MAP")
  printf '%s\n' "${n:-${1##*/}}"
}

ws_path_for() { # display name -> workspace path
  local p
  p=$(awk -F'\t' -v n="$1" '$1 == n {print $2; exit}' "$WS_MAP")
  if [ -n "$p" ]; then printf '%s\n' "$p"
  elif [ -n "${root:-}" ]; then printf '%s\n' "${root%/}/$1"
  else printf '%s\n' "$1"; fi
}

setup_link() { # link target -> exit 0 when it starts with one of the setup_links
  local t; while IFS= read -r t; do [ -n "$t" ] && [[ "$1" == "$t"* ]] && return 0; done <<<"$setup_target"; return 1
}

is_local_only_repo() { # dir -> exit 0 when standalone local-only repo (git-dir == git-common-dir and zero remotes)
  local dir=$1 gd gcd gd_abs gcd_abs remotes
  git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 1
  gd=$(git -C "$dir" rev-parse --git-dir 2>/dev/null || true)
  gcd=$(git -C "$dir" rev-parse --git-common-dir 2>/dev/null || true)
  [ -n "$gd" ] && [ -n "$gcd" ] || return 1
  gd_abs=$(cd "$dir" && cd "$gd" 2>/dev/null && pwd -P || true)
  gcd_abs=$(cd "$dir" && cd "$gcd" 2>/dev/null && pwd -P || true)
  [ -n "$gd_abs" ] && [ "$gd_abs" = "$gcd_abs" ] || return 1
  remotes=$(git -C "$dir" remote 2>/dev/null || true)
  [ -z "$remotes" ]
}

decide() { # dir -> prints "CLOSE|KEEP <reason>"
  local dir=$1 name row waits branch up states own unpushed status line tracked=0 untracked=0 ignored=0 p kind n item remotes repo_heads
  name=$(ws_name "$dir")
  row=$(awk -F'\t' -v p="$dir" '$1 == p' <<<"$ps_rows")
  [ -z "$row" ] && { echo "KEEP no orca worktree ps row"; return; }
  [ "$(cut -f3 <<<"$row")" = 1 ] && { echo "KEEP bot home or main worktree"; return; }
  # skip_live (the lifecycle check): a closed terminal is no reason to stay.
  [ -z "${skip_live:-}" ] && [ "$(cut -f4 <<<"$row")" = 0 ] && { echo "KEEP no live terminal"; return; }
  case "${dir##*/}" in grill*) echo "KEEP grill"; return ;; esac
  [ "$(cut -f2 <<<"$row")" = 1 ] && { echo "KEEP agent working"; return; }
  [ "$scoped" = true ] && [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP not every agent done, run-scoped"; return; }
  waits=$(awk -F'\t' -v p="$dir" '$1 == p' <<<"$wait_rows")
  # Run-scoped: a dispatch that succeeded in another Run is not visible, so a
  # missing worker_done is no wait there, except for a detached HEAD (below).
  nodone=; if [ "$scoped" = true ]; then
    nodone=$(awk -F'\t' '$3 == "no worker_done"' <<<"$waits"); waits=$(awk -F'\t' '$3 != "no worker_done"' <<<"$waits")
  fi
  [ -n "$waits" ] && { echo "KEEP waits: $(head -1 <<<"$waits" | cut -f3)"; awk -F'\t' -v n="$name" -v p="$dir" '{print ($5 == "" ? "WAITING\t" n "\t" p "\t" $2 " " $4 : "NUDGE:\t" n "\t" p "\t" $2 " PR " $5 " merged")}' <<<"$waits"; return; }
  if [ "$standalone" = 1 ]; then
    item=$(awk -F'\t' -v p="$dir" '$1 == p {print $2; exit}' <<<"$held_rows")
    [ -n "$item" ] && { echo "KEEP $item, no retire"; return; }
  fi
  kind=$(awk -F'\t' -v p="$dir" '$1 == p {print $2}' <<<"$kind_rows")
  if ! git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    if [ "$standalone" = 1 ]; then
      case "$kind" in report | review) [ -z "${skip_live:-}" ] && { echo "CLOSE kind $kind"; return; } ;; esac
      [ "$kind" = pr ] && { echo "KEEP kind pr, no MERGED PR"; return; }
      [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP not every agent done"; return; }
      [ -n "${skip_live:-}" ] && { echo "KEEP plain folder"; return; }
      echo "CLOSE folder"; return
    fi
    echo "KEEP not a git worktree"; return
  fi
  branch=$(git -C "$dir" symbolic-ref --short -q HEAD || true)
  if [ "$standalone" = 1 ]; then
    remotes=$(git -C "$dir" remote 2>/dev/null || true)
    if [ -z "$remotes" ]; then
      unpushed=0
    else
      repo_heads=$(git -C "$dir" ls-remote --heads origin 2>/dev/null | cut -f1 | sed 's/^/^/' || true)
      if [ -n "$repo_heads" ] || git -C "$dir" rev-parse --verify -q refs/remotes/origin/main >/dev/null 2>&1; then
        unpushed=$(git -C "$dir" rev-list --count --ignore-missing HEAD ^origin/main --stdin <<<"$repo_heads")
      else
        echo "KEEP remote unreachable"; return
      fi
    fi
    states=""
  else
    # A branch may push under another name (local r3/x, upstream origin/feat/x): its PR has the upstream name.
    up=$([ -n "$branch" ] && git -C "$dir" rev-parse --abbrev-ref '@{u}' 2>/dev/null | sed 's|^origin/||')
    states=$([ -n "$branch" ] && awk -F'\t' -v b="$branch" -v u="${up:-}" '$1 == b || (u != "" && $1 == u) {print $2}' <<<"$pr_rows" | sort -u | tr '\n' ' ')
    # Pushed: on origin/main or on a live remote branch. The branch's own origin
    # ref counts only after its PR merged (squash-merged, then deleted on GitHub).
    # Other stale origin refs never count, for a branch or a detached HEAD.
    own=; case " $states" in *" MERGED "*) own="^refs/remotes/origin/${up:-$branch}" ;; esac
    unpushed=$(git -C "$dir" rev-list --count --ignore-missing HEAD ^origin/main ${own:+"$own"} --stdin <<<"$live_heads")
    # A reviewer's detached HEAD can be an older head of a PR, whose newest head
    # is not fetched here. GitHub still links the commit to the PR: one call.
    # On an HTTP error gh prints the error JSON to stdout and exits 1: any gh
    # error, a 422 or a rate limit, means KEEP.
    if [ "$unpushed" != 0 ] && [ -z "$branch" ]; then
      n=$(gh api "repos/$repo/commits/$(git -C "$dir" rev-parse HEAD)/pulls" --jq length 2>/dev/null || echo error)
      case "$n" in "" | *[!0-9]*) n=0 ;; esac
      [ "$n" != 0 ] && unpushed=0
    fi
  fi
  [ "$unpushed" != 0 ] && { echo "KEEP $unpushed unpushed commits"; return; }
  # --ignored: `git worktree remove` deletes ignored files, e.g. a run record
  # in exports/. Caches and the session-setup links do not count.
  status=$(git -C "$dir" status --porcelain --untracked-files=all --ignored)
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    case "${line:0:2}" in "??" | "!!") ;; *) tracked=$((tracked + 1)); continue ;; esac
    p=${line:3}
    case "$p" in .claude/* | *__pycache__/* | .ruff_cache/* | */.ruff_cache/*) continue ;; esac
    if [ -L "$dir/$p" ] && setup_link "$(readlink "$dir/$p")"; then continue; fi
    if [ "${line:0:2}" = "!!" ]; then ignored=$((ignored + 1)); else untracked=$((untracked + 1)); fi
  done <<<"$status"
  [ "$tracked" != 0 ] && { echo "KEEP $tracked tracked-file changes"; return; }
  [ "$untracked" != 0 ] && { echo "KEEP $untracked untracked files"; return; }
  [ "$ignored" != 0 ] && { echo "KEEP $ignored ignored files"; return; }
  [ -z "$branch" ] && [ -n "$nodone" ] && { echo "KEEP detached, no worker_done after its last ask, run-scoped"; return; }
  # A report or review closes its terminal with no MERGED PR. The lifecycle
  # check (skip_live) skips this, so an OPEN or CLOSED-only PR never retires.
  case "$kind" in report | review) [ -z "${skip_live:-}" ] && { echo "CLOSE kind $kind"; return; } ;; esac
  [ "$kind" = pr ] && [[ " $states" != *" MERGED "* ]] && { echo "KEEP kind pr, no MERGED PR"; return; }
  [ -z "$branch" ] && { echo "CLOSE detached"; return; }
  case " $states" in *" OPEN "*) echo "KEEP OPEN PR"; return ;; esac
  case " $states" in *" MERGED "*) echo "CLOSE MERGED"; return ;; esac
  [ "$scoped" = true ] && { echo "KEEP no MERGED PR, run-scoped"; return; }
  [ -z "$states" ] && [ "$(cut -f5 <<<"$row")" != 1 ] && { echo "KEEP no PR, not every agent done"; return; }
  [ -z "$states" ] && { echo "CLOSE no PR"; return; }
  echo "KEEP PR ${states% } only"
}

report() { # tab-delimited <verdict>\t<name>\t<path>\t<reason> lines
  local v first r row name st age item
  v=$(decide "$1"); first=${v%%$'\n'*}; name=$(ws_name "$1")
  printf '%s\t%s\t%s\t%s\n' "${first%% *}" "$name" "$1" "${first#* }"
  [ "$v" = "$first" ] || printf '%s\n' "${v#*$'\n'}"
  read -r st age <<<"$(awk -F'\t' -v n="$name" '$1 == n {print $2, $3}' <<<"$life_rows")"
  case "$first" in "KEEP agent working" | "KEEP waits: open dispatch" | "KEEP waits: state "*) [ "$st" = retired ] && printf 'BACK\t%s\t%s\t%s\n' "$name" "$1" "${first#KEEP }"; return 0 ;; esac
  [ "$scoped" = true ] && return 0
  case "$first" in "KEEP no live terminal" | CLOSE*) r=$(skip_live=1 decide "$1" | head -1) ;; *) return 0 ;; esac
  row=$(awk -F'\t' -v p="$1" '$1 == p' <<<"$ps_rows")
  [ "$(cut -f4 <<<"$row")" = 0 ] || [ "$(cut -f5 <<<"$row")" = 1 ] || return 0
  [ "$(cut -f6 <<<"$row")" = completed ] || grep -qxF -- "$1" <<<"$canceled_paths" || return 0
  case "$r" in CLOSE*) ;; *) return 0 ;; esac
  item=$(awk -F'\t' -v p="$1" '$1 == p {print $2; exit}' <<<"$held_rows")
  [ -n "$item" ] && { printf 'KEEP\t%s\t%s\t%s\n' "$name" "$1" "$item, no retire"; return 0; }
  if [ "$st" != retired ]; then printf 'RETIRE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }"
  elif [ "$age" -lt "$hold" ]; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, hold ${hold}d"
  elif [ "$standalone" = 1 ] && is_local_only_repo "$1"; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, local-only repo, no remove"
  else printf 'REMOVE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }, held ${age}d"; fi
}

cleanup_evaluate() {
  export -f decide report setup_link ws_name is_local_only_repo
  export ps_rows pr_rows setup_target live_heads wait_rows scoped repo kind_rows life_rows hold canceled_paths held_rows standalone WS_MAP
  [ "$scoped" = true ] && echo "NOTE worker-list is scoped to one Run (--run-scoped): the waits guard was not checked for dispatches outside it. CLOSE needs every agent done and a MERGED PR or a detached HEAD."
  # Each workspace costs several git calls, so 8 run at a time.
  lines=$(python3 -I -c 'import sys; sys.stdout.write("\0".join(l.rstrip("\n").split("\t", 1)[1] for l in open(sys.argv[1]) if "\t" in l))' "$WS_MAP" \
    | xargs -0 -P 8 -I{} bash -c 'report "$1"' _ {} | sort -t$'\t' -k2,2)
}
