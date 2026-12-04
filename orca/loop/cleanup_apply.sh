# Verdict output, ledger logging, terminal close, status sync, and worktree removal, sourced by cleanup.sh.

log() { # workspace action reason result sha from to -> one ledger line. Append only.
  local ws_path sha=-
  ws_path=$(ws_path_for "$1")
  if [ -z "${5:-}" ] && [ -n "$ws_path" ] && [ -d "$ws_path" ]; then
    sha=$(git -C "$ws_path" rev-parse --short HEAD 2>/dev/null | grep . || echo -)
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(TZ=America/New_York date +%Y-%m-%dT%H:%M:%S%z)" "$kind" "$1" "$2" "$3" \
    "${5:-$sha}" "$4" "$project" "${6:--}" "${7:--}" >> "$ledger"
}

cleanup_report_and_apply() {
  local l v name ws_path reason closed=0 failed=0 removed=0 retired=0 failed_paths= res rc sha
  local closed_arr=() back_arr=() sync_arr=()

  awk -F'\t' '$1 == "CLOSE" || $1 == "KEEP" {print $1 " " $2 " (" $4 ")"}' <<<"$lines"
  for l in WAITING NUDGE: RETIRE HOLD REMOVE BACK; do
    case "$l" in
      WAITING | NUDGE:) awk -F'\t' -v v="$l" '$1 == v {print $1 " " $2 " " $4}' <<<"$lines" ;;
      *) awk -F'\t' -v v="$l" '$1 == v {print $1 " " $2 " (" $4 ")"}' <<<"$lines" ;;
    esac
  done

  # Each KEEP, and in a dry run each planned close, move and remove.
  while IFS=$'\t' read -r v name ws_path reason; do
    [ -n "$name" ] || continue
    case "$v" in
      KEEP) log "$name" keep "$reason" - ;;
      CLOSE) [ "$apply" = 1 ] || log "$name" close-terminal "$reason" dry-run ;;
      RETIRE) [ "$apply" = 1 ] || log "$name" retire "$reason" dry-run "" done retired ;;
      BACK) [ "$apply" = 1 ] || log "$name" back "$reason" dry-run "" retired in-progress ;;
      REMOVE) [ "$remove" = 1 ] || log "$name" remove "$reason" dry-run "" retired removed ;;
    esac
  done < <(awk -F'\t' '$1 ~ /^(KEEP|CLOSE|RETIRE|BACK|REMOVE)$/' <<<"$lines")

  if [ "$apply" = 1 ]; then
    # About 3 seconds per close, so a long list runs in the background.
    while IFS=$'\t' read -r v name ws_path reason; do
      [ -n "$name" ] || continue
      if orca terminal close --worktree "path:$ws_path" --all >/dev/null; then
        echo "closed $name"; closed=$((closed + 1)); closed_arr+=("$name"); log "$name" close-terminal "" ok
      else
        echo "FAILED $name"; failed=$((failed + 1)); failed_paths+="$ws_path"$'\n'; log "$name" close-terminal "" failed
      fi
    done < <(awk -F'\t' '$1 == "CLOSE"' <<<"$lines")
    while IFS=$'\t' read -r v name ws_path reason; do
      [ -n "$name" ] || continue
      back_arr+=("$name")
    done < <(awk -F'\t' '$1 == "BACK"' <<<"$lines")
    sync_arr=(${closed_arr[@]+"${closed_arr[@]}"} ${back_arr[@]+"${back_arr[@]}"})
    # The sidebar label of each closed and each BACK workspace, by the status-sync.sh rule.
    # With no name, status-sync.sh would set every workspace, so none skips it.
    if [ "$standalone" = 0 ] && [ "${#sync_arr[@]}" -gt 0 ]; then
      # Exit 3: another status-sync.sh run holds its lock. That is no failure: it sets the labels by the same rule.
      res=ok rc=0; bash "$LOOP/status-sync.sh" --project "$PROJECT" --apply "${sync_arr[@]}" || rc=$?
      case $rc in 0) ;; 3) res=busy ;; *) failed=$((failed + 1)); res=failed ;; esac
      for name in "${sync_arr[@]}"; do log "$name" set-status "" "$res"; done
    fi
    # Done -> Retired. A workspace whose close failed keeps its terminal: no retire.
    while IFS=$'\t' read -r v name ws_path reason; do
      [ -n "$name" ] || continue
      if [ -n "$failed_paths" ] && grep -qxF -- "$ws_path" <<<"$failed_paths"; then continue; fi
      echo "retired $name"; retired=$((retired + 1)); log "$name" retire "$reason" ok "" done retired
    done < <(awk -F'\t' '$1 == "RETIRE"' <<<"$lines")
    while IFS=$'\t' read -r v name ws_path reason; do
      [ -n "$name" ] || continue
      log "$name" back "$reason" ok "" retired in-progress
    done < <(awk -F'\t' '$1 == "BACK"' <<<"$lines")
  fi

  if [ "$remove" = 1 ]; then
    # Retired -> removed. The terminals close first: a failed close stops the rm.
    # No --force: git refuses a worktree with changes. No --delete-branch.
    while IFS=$'\t' read -r v name ws_path reason; do
      [ -n "$name" ] || continue
      sha=$([ -d "$ws_path" ] && git -C "$ws_path" rev-parse --short HEAD 2>/dev/null | grep . || echo -) # read before the rm
      orca terminal close --worktree "path:$ws_path" --all >/dev/null || { echo "FAILED remove $name (terminal close)"; failed=$((failed + 1)); log "$name" remove "$reason" failed "$sha" retired removed; continue; }
      # No time limit (command orca): a remove cut halfway leaves a half-deleted workspace.
      if command orca worktree rm --worktree "path:$ws_path" >/dev/null; then
        echo "removed $name"; removed=$((removed + 1)); log "$name" remove "$reason" ok "$sha" retired removed
      else
        echo "FAILED remove $name"; failed=$((failed + 1)); log "$name" remove "$reason" failed "$sha" retired removed
      fi
    done < <(awk -F'\t' '$1 == "REMOVE"' <<<"$lines")
  fi

  echo "TOTAL $(grep -c $'^CLOSE\t' <<<"$lines" || true) CLOSE, $(grep -c $'^KEEP\t' <<<"$lines" || true) KEEP$([ "$apply" = 1 ] && echo ", closed" || echo ", dry run")$([ "$scoped" = true ] && echo ", run-scoped" || true)"
  # KEEP lines by reason, the leading count dropped, e.g. `REASON 21 unpushed commits`.
  awk -F'\t' '$1 == "KEEP" {print $4}' <<<"$lines" | sed -E 's/^[0-9]+ //' | sort | uniq -c | sort -rn \
    | awk '{n = $1; sub(/^ *[0-9]+ /, ""); print "REASON " n " " $0}'
  # All of `orca worktree ps`, every root, to compare with Orca's own counts.
  jq -r '.result.worktrees | "LIVE \(map(.liveTerminalCount // 0) | add // 0) live terminals in \(map(select((.liveTerminalCount // 0) > 0)) | length) workspaces (all of orca worktree ps)"' <<<"$ps_json"

  echo "PORTS listening processes by command (none are stopped):"
  lsof -nP -iTCP -sTCP:LISTEN -Fpc 2>/dev/null \
    | awk '/^p/ {pid = substr($0, 2)} /^c/ {print pid "\t" substr($0, 2)}' \
    | sort -u | cut -f2 | sort | uniq -c | sort -rn || true # lsof exits 1 when nothing listens
  if [ "$apply" = 1 ]; then
    echo "DONE $closed closed, $failed failed, $retired retired$([ "$remove" = 1 ] && echo ", $removed removed" || true)"
    [ "$failed" = 0 ]
  fi
}
