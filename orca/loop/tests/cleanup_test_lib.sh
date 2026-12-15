# Shared fake-CLI test harness for cleanup test scripts.
# Sourced with dir set to the orca/loop directory.
work=$(mktemp -d)
trap '[ -n "${KEEP_WORK:-}" ] || rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/fix" "$work/home"
export FIX="$work/fix" CLOSE_LOG="$work/closed" REAL_GIT GH_LOG="$work/gh.log"
export SET_LOG="$work/set" RM_LOG="$work/rm" CLEANUP_LEDGER="$work/ledger.tsv" ITEM_LOG="$work/items"
# The bot name for `orca bot item list` comes from $BOT_HOME/bot.json.
echo '{"name": "Test Bot"}' > "$work/home/bot.json"
export BOT_HOME="$work/home"
REAL_GIT=$(command -v git)

cat > "$work/bin/orca" <<'FAKE'
#!/usr/bin/env bash
case "$1 $2" in
  "worktree ps") cat "$FIX/${PS:-ps.json}" ;;
  "orchestration worker-list") # two pages; --cursor asks for page 2
    if [[ " $* " == *" --cursor="* ]]; then f=wl2.json; else f=wl1.json; fi
    jq --arg s "${WL_SCOPE:-all}" '.result.scope.source = $s' "$FIX/$f" ;;
  "orchestration inbox") cat "$FIX/inbox.json" ;;
  "terminal close") [ -n "${CLOSE_FAIL:-}" ] && exit 1; echo "$4" >> "$CLOSE_LOG" ;;
  "worktree set") echo "$4" >> "$SET_LOG" ;;
  "bot list") [ -n "${BOTS_FAIL:-}" ] && { echo '{"ok": false, "error": {"message": "bot list down"}}'; exit 1; }
    echo '{"result": {"bots": [{"name": "Test Bot"}, {"name": "Other Bot"}]}}' ;;
  "bot item") # list --status canceled: the canceled items of "Test Bot". list --status
    # in_progress,needs_you: $FIX/items-open-<bot>.json when it exists. Any other list: none.
    [ "$3" = set ] && { echo "$*" >> "$ITEM_LOG"; exit; }
    bot=; prev=; for a in "$@"; do [ "$prev" = --bot ] && bot=$a; prev=$a; done
    case "$bot" in "Test Bot" | "Other Bot") ;; *) exit 1 ;; esac
    [ -n "${ITEMS_FAIL:-}" ] && [[ " $* " == *" in_progress,needs_you "* ]] && [ "$bot" = "Other Bot" ] && { echo '{"ok": false, "error": {"message": "orca runtime not reachable"}}'; exit 1; }
    if [[ " $* " == *" --status canceled "* ]] && [ "$bot" = "Test Bot" ]; then cat "$FIX/items-canceled.json"
    elif [[ " $* " == *" --status in_progress,needs_you "* ]] && [ -e "$FIX/items-open-$bot.json" ]; then cat "$FIX/items-open-$bot.json"
    else echo '{"result": {"items": []}}'; fi ;;
  "worktree rm") echo "$4" >> "$RM_LOG"; [ -n "${RM_MOVE:-}" ] && mv "${4#path:}" "${4#path:}.rm"; true ;;
  *) echo "fake orca: $*" >&2; exit 1 ;;
esac
FAKE
# `gh api repos/<r>/commits/<sha>/pulls --jq length`: 1 when <sha> is in
# $FIX/pr-commits (a commit GitHub links to a PR), else 0.
cat > "$work/bin/gh" <<'FAKE'
#!/usr/bin/env bash
echo "$*" >> "$GH_LOG"
[ "$1" = api ] || { cat "$FIX/prs.json"; exit; }
# A <sha> in $FIX/gh-error gets what real gh gives on HTTP 422: the error
# JSON on stdout (--jq is skipped) and exit 1.
sha=${2#*/commits/}; sha=${sha%/pulls}
grep -qx "$sha" "$FIX/gh-error" 2>/dev/null && { echo '{"message":"No commit found for SHA","status":"422"}'; exit 1; }
grep -qx "$sha" "$FIX/pr-commits" 2>/dev/null && echo 1 || echo 0
FAKE
# cleanup.sh calls git several times per workspace, so this fake forks nothing.
cat > "$work/bin/git" <<'FAKE'
#!/bin/bash
[ -e "$2/.git" ] && exec "$REAL_GIT" "$@"
p=${2%/} f="$FIX/${p##*/}"
out() { local l; while IFS= read -r l || [ -n "$l" ]; do printf '%s\n' "$l"; done < "$1"; }
case "$3" in
  rev-parse) [ "$4" = --abbrev-ref ] || exit 0; [ -f "$f/upstream" ] && out "$f/upstream" || exit 1 ;;
  symbolic-ref) [ -f "$f/branch" ] && out "$f/branch" || exit 1 ;;
  rev-list) if [ -f "$f/unpushed" ]; then out "$f/unpushed"; else echo 0; fi ;;
  status) if [ -f "$f/status" ]; then out "$f/status"; fi ;;
esac
FAKE
# lsof exits 1 when nothing listens. The DONE line must still come.
printf '#!/bin/bash\nexit 1\n' > "$work/bin/lsof"
chmod +x "$work/bin/"*
export PATH="$work/bin:$PATH"

sa_bin="$work/bin-sa"
mkdir -p "$sa_bin"
printf '#!/usr/bin/env bash\nexec "%s" "$@"\n' "$REAL_GIT" > "$sa_bin/git"
printf '#!/usr/bin/env bash\necho "FAIL gh called in standalone mode: $*" >> "%s/sa-gh.log"\nexit 127\n' "$work" > "$sa_bin/gh"
chmod +x "$sa_bin/git" "$sa_bin/gh"

g() { "$REAL_GIT" -c user.name=t -c user.email=t@t -c init.defaultBranch=main "$@"; }
# ago <days>: that many days before now, as a ledger time. The offsets the
# fixtures use are computed by one Python start; any other offset starts its own.
AGO_PY='import sys, datetime as d
now = d.datetime.now(d.timezone.utc)
for a in sys.argv[1:]:
    t = (now - d.timedelta(days=float(a))).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    print(f"ago_{a}={t}" if len(sys.argv) > 2 else t)'
eval "$(python3 -c "$AGO_PY" 1 2 3 8 9 10)"
ago() {
  case "$1" in
    1 | 2 | 3 | 8 | 9 | 10) local v=ago_$1; printf '%s\n' "${!v}" ;;
    *) python3 -c "$AGO_PY" "$1" ;;
  esac
}
lg() { printf '%s\tdaily\t%s\t%s\tx\t-\t%s\t%s\t%s\t%s\n' "$(ago "$1")" "$2" "$3" "$4" "${5:-alpha}" "$6" "$7"; }
