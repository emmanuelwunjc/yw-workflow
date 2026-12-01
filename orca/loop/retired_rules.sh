#!/bin/bash
# usage: retired_rules.sh   (read-only: orca bot item list, orca orchestration inbox)
# The retired-rule check of the sweep (yw-workflow #390). When the owner replaces a rule, every item and
# worker that still waits on the old one must restart under the new one. The bot keeps the old phrases in
# $BOT_HOME/retired-rules.txt: one phrase per line, blank lines and lines that start with # skipped.
# A phrase is plain text, and any case matches. Prints one line per hit:
#   RETIRED item <n> <phrase>                    an open item of the bot: its title, description, done-means, wait text, or question (a string, or an object: every text in it)
#   RETIRED report <from> <type> <phrase>        an unread worker mail (worker_done, question or escalation): subject or body
# Mail already read is old: the inbox keeps it for ever, so it would print a line in every sweep.
# No file, or no phrase in it: prints nothing and exits 0. The bot owns the file, so one check serves every
# project of projects.json. Any orca failure: no RETIRED line, exit 1. Test: bash test-retired-rules.sh
set -u
LOOP=$(cd "$(dirname "$0")" && pwd); . "$LOOP/project.sh" --all-projects "$@"; set -- ${ARGS[@]+"${ARGS[@]}"}
[ $# = 0 ] || { sed -n '2p' "$0" >&2; exit 2; }
FILE=$BOT_HOME/retired-rules.txt
PHRASES=$(grep -v '^[[:space:]]*\(#\|$\)' "$FILE" 2>/dev/null) || exit 0
. "$LOOP/run-lock.sh"; run_lock
bot=$(jq -r '.name // empty' "$BOT_HOME/bot.json" 2>/dev/null)
[ -n "$bot" ] || { echo "retired_rules: no bot name in $BOT_HOME/bot.json" >&2; exit 1; }
items='[]' cur=
while :; do
  page=$(orca bot item list --bot "$bot" --json --limit 100 ${cur:+--cursor "$cur"}) || { echo "retired_rules: orca bot item list failed" >&2; exit 1; }
  items=$(jq -cs '.[0] + .[1].result.items' <(printf '%s' "$items") - <<<"$page") || exit 1
  cur=$(jq -r '.result.nextCursor // empty' <<<"$page")
  [ -n "$cur" ] || break
done
mail=$(orca orchestration inbox --json --full --limit 100000) || { echo "retired_rules: orca orchestration inbox failed" >&2; exit 1; }
# Lines come out phrase by phrase in file order: the items that hit it, then the mail.
while IFS= read -r phrase; do
  phrase=$(sed 's/^[[:space:]]*//; s/[[:space:]]*$//' <<<"$phrase")
  jq -r --arg p "$phrase" --argjson items "$items" '
    def has: [.[]? | .. | strings | ascii_downcase | contains($p | ascii_downcase)] | any;  # every string inside a field: a question is an object
    ($items[] | select([.title, .description, .doneMeans, .wait.text, .question] | has) | "RETIRED item \(.number) \($p)"),
    (.result.messages[]? | select(.read != 1) | select(.type | IN("worker_done", "question", "escalation"))
      | select([.subject, .body] | has) | "RETIRED report \(.from_handle) \(.type) \($p)")' <<<"$mail"
done <<<"$PHRASES"
