# Workspace verdict and lifecycle decision logic, sourced by cleanup.sh.
# report() runs once per workspace and judges it in one pass. Lookups in the
# tab-separated row strings are bash builtins: a fork per lookup is what made
# this slow. Fields that can be empty are never split with `IFS=$'\t' read`,
# which joins two tabs into one.

ws_name() { # dir -> sets NAME, the display name
  local n p
  NAME=${1##*/}
  while IFS=$'\t' read -r n p; do
    [ "$p" = "$1" ] && { NAME=$n; return; }
  done < "$WS_MAP"
}

rows_of() { # rows key -> sets ROWS to the lines whose first tab field is key
  local line
  ROWS=
  while IFS= read -r line; do
    [ "${line%%$'\t'*}" = "$2" ] && ROWS+=$line$'\n'
  done <<<"$1"
  ROWS=${ROWS%$'\n'}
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

# decide() gives two verdicts. V is the printed one. R is for the lifecycle
# (Done -> Retired -> removed), where a closed terminal or a report is no reason
# to stay or to go. Both follow the same rules until a rule sets V alone.
verdict() { R=$1; V=${V:-$1}; } # a rule that ends both

decide() { # dir name -> sets V ("CLOSE|KEEP <reason>", then WAITING or NUDGE lines) and R
  local dir=$1 name=$2 row working main live alldone waits first why nodone item kind branch up b s states own unpushed status line tracked=0 untracked=0 ignored=0 p n remotes repo_heads
  V= R=
  rows_of "$ps_rows" "$dir"; row=${ROWS%%$'\n'*}
  [ -z "$row" ] && { verdict "KEEP no orca worktree ps row"; return; }
  IFS=$'\t' read -r _ working main live alldone _ <<<"$row"
  [ "$main" = 1 ] && { verdict "KEEP bot home or main worktree"; return; }
  if [ "$live" = 0 ]; then
    V="KEEP no live terminal"
    [ "$scoped" = true ] && return # a Run-scoped run moves no lifecycle
  fi
  case "${dir##*/}" in grill*) verdict "KEEP grill"; return ;; esac
  [ "$working" = 1 ] && { verdict "KEEP agent working"; return; }
  [ "$scoped" = true ] && [ "$alldone" != 1 ] && { verdict "KEEP not every agent done, run-scoped"; return; }
  rows_of "$wait_rows" "$dir"; waits=$ROWS
  # Run-scoped: a dispatch that succeeded in another Run is not visible, so a
  # missing worker_done is no wait there, except for a detached HEAD (below).
  nodone=
  if [ "$scoped" = true ] && [ -n "$waits" ]; then
    nodone=$(awk -F'\t' '$3 == "no worker_done"' <<<"$waits"); waits=$(awk -F'\t' '$3 != "no worker_done"' <<<"$waits")
  fi
  if [ -n "$waits" ]; then
    first=${waits%%$'\n'*}; why=${first#*$'\t'}; why=${why#*$'\t'}
    verdict "KEEP waits: ${why%%$'\t'*}"$'\n'"$(awk -F'\t' -v n="$name" -v p="$dir" '{print ($5 == "" ? "WAITING\t" n "\t" p "\t" $2 " " $4 : "NUDGE:\t" n "\t" p "\t" $2 " PR " $5 " merged")}' <<<"$waits")"
    return
  fi
  if [ "$standalone" = 1 ]; then
    rows_of "$held_rows" "$dir"; item=${ROWS%%$'\n'*}; item=${item#*$'\t'}
    [ -n "$item" ] && { verdict "KEEP $item, no retire"; return; }
  fi
  rows_of "$kind_rows" "$dir"; kind=${ROWS#*$'\t'}
  if ! git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    if [ "$standalone" = 1 ]; then
      case "$kind" in report | review) V=${V:-"CLOSE kind $kind"} ;; esac
      [ "$kind" = pr ] && { verdict "KEEP kind pr, no MERGED PR"; return; }
      [ "$alldone" != 1 ] && { verdict "KEEP not every agent done"; return; }
      V=${V:-"CLOSE folder"} R="KEEP plain folder"
      return
    fi
    verdict "KEEP not a git worktree"; return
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
        verdict "KEEP remote unreachable"; return
      fi
    fi
    states=""
  else
    # A branch may push under another name (local r3/x, upstream origin/feat/x): its PR has the upstream name.
    up=; [ -n "$branch" ] && up=$(git -C "$dir" rev-parse --abbrev-ref '@{u}' 2>/dev/null); up=${up#origin/}
    states= # each state of a PR of this branch once, each with a space after it
    if [ -n "$branch" ]; then
      while IFS=$'\t' read -r b s; do
        [ "$b" = "$branch" ] || { [ -n "$up" ] && [ "$b" = "$up" ]; } || continue
        case " $states" in *" $s "*) ;; *) states+="$s " ;; esac
      done <<<"$pr_rows"
    fi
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
  [ "$unpushed" != 0 ] && { verdict "KEEP $unpushed unpushed commits"; return; }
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
  [ "$tracked" != 0 ] && { verdict "KEEP $tracked tracked-file changes"; return; }
  [ "$untracked" != 0 ] && { verdict "KEEP $untracked untracked files"; return; }
  [ "$ignored" != 0 ] && { verdict "KEEP $ignored ignored files"; return; }
  [ -z "$branch" ] && [ -n "$nodone" ] && { verdict "KEEP detached, no worker_done after its last ask, run-scoped"; return; }
  # A report or review closes its terminal with no MERGED PR. R goes on, so an
  # OPEN or CLOSED-only PR never retires.
  case "$kind" in report | review) V=${V:-"CLOSE kind $kind"} ;; esac
  [ "$kind" = pr ] && [[ " $states" != *" MERGED "* ]] && { verdict "KEEP kind pr, no MERGED PR"; return; }
  [ -z "$branch" ] && { verdict "CLOSE detached"; return; }
  case " $states" in *" OPEN "*) verdict "KEEP OPEN PR"; return ;; esac
  case " $states" in *" MERGED "*) verdict "CLOSE MERGED"; return ;; esac
  [ "$scoped" = true ] && { verdict "KEEP no MERGED PR, run-scoped"; return; }
  [ -z "$states" ] && [ "$alldone" != 1 ] && { verdict "KEEP no PR, not every agent done"; return; }
  [ -z "$states" ] && { verdict "CLOSE no PR"; return; }
  verdict "KEEP PR ${states% } only"
}

report() { # dir -> tab-delimited <verdict>\t<name>\t<path>\t<reason> lines
  local first name sha r st= age= item live alldone sidebar
  ws_name "$1"; name=$NAME
  decide "$1" "$name"; first=${V%%$'\n'*}
  printf '%s\t%s\t%s\t%s\n' "${first%% *}" "$name" "$1" "${first#* }"
  [ "$V" = "$first" ] || printf '%s\n' "${V#*$'\n'}"
  # The HEAD for every ledger line of this workspace, read once, here in parallel.
  if [ -d "$1" ] && sha=$(git -C "$1" rev-parse --short HEAD 2>/dev/null) && [ -n "$sha" ]; then
    printf 'SHA\t%s\t%s\t%s\n' "$name" "$1" "$sha"
  fi
  rows_of "$life_rows" "$name"; IFS=$'\t' read -r _ st age <<<"${ROWS%%$'\n'*}"
  case "$first" in "KEEP agent working" | "KEEP waits: open dispatch" | "KEEP waits: state "*) [ "$st" = retired ] && printf 'BACK\t%s\t%s\t%s\n' "$name" "$1" "${first#KEEP }"; return 0 ;; esac
  [ "$scoped" = true ] && return 0
  case "$first" in "KEEP no live terminal" | CLOSE*) r=$R ;; *) return 0 ;; esac
  rows_of "$ps_rows" "$1"; IFS=$'\t' read -r _ _ _ live alldone sidebar <<<"${ROWS%%$'\n'*}"
  [ "$live" = 0 ] || [ "$alldone" = 1 ] || return 0
  if [ "$sidebar" != completed ]; then
    case $'\n'"$canceled_paths"$'\n' in *$'\n'"$1"$'\n'*) ;; *) return 0 ;; esac
  fi
  case "$r" in CLOSE*) ;; *) return 0 ;; esac
  rows_of "$held_rows" "$1"; item=${ROWS%%$'\n'*}; item=${item#*$'\t'}
  [ -n "$item" ] && { printf 'KEEP\t%s\t%s\t%s\n' "$name" "$1" "$item, no retire"; return 0; }
  if [ "$st" != retired ]; then printf 'RETIRE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }"
  elif [ "$age" -lt "$hold" ]; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, hold ${hold}d"
  elif [ "$standalone" = 1 ] && is_local_only_repo "$1"; then printf 'HOLD\t%s\t%s\t%s\n' "$name" "$1" "retired ${age}d ago, local-only repo, no remove"
  else printf 'REMOVE\t%s\t%s\t%s\n' "$name" "$1" "${r#* }, held ${age}d"; fi
}

cleanup_evaluate() {
  export -f decide verdict report rows_of setup_link ws_name is_local_only_repo
  export ps_rows pr_rows setup_target live_heads wait_rows scoped repo kind_rows life_rows hold canceled_paths held_rows standalone WS_MAP
  [ "$scoped" = true ] && echo "NOTE worker-list is scoped to one Run (--run-scoped): the waits guard was not checked for dispatches outside it. CLOSE needs every agent done and a MERGED PR or a detached HEAD."
  # Each workspace costs several git calls, so 8 run at a time.
  lines=$(while IFS=$'\t' read -r _ p; do if [ -n "$p" ]; then printf '%s\0' "$p"; fi; done < "$WS_MAP" \
    | xargs -0 -P 8 -I{} bash -c 'report "$1"' _ {} | sort -t$'\t' -k2,2)
}
