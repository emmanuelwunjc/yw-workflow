#!/bin/bash
# Test retired_rules.sh against a fake orca. No network. Usage: bash test-retired-rules.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin" "$T/home"; cd "$T"
echo '{"projects": {"alpha": {"repo": "o/alpha"}, "beta": {"repo": "o/beta"}}}' > projects.json
echo '{"name": "Test Bot"}' > home/bot.json
export PROJECTS_JSON=$T/projects.json BOT_HOME=$T/home
# Items in the shape of `orca bot item list --json`, two pages. Phrases come from the file, so
# the fake data holds a phrase with a dot, a space and capitals.
jq -n '{result: {items: [
  {number: 1, title: "alpha #5 build", description: "Wait: the per-build cap is 0.50 USD.", links: []},
  {number: 2, title: "no hit", description: "Spend is under 5 USD.", links: []},
  {number: 3, title: "an item", description: "Waits for the owner", doneMeans: "the 0.50 usd cap is lifted", links: []},
  {number: 6, title: "waits", description: "d", wait: {text: "Waits for the 0.50 USD cap answer"}, links: []},
  {number: 7, title: "asks", description: "d", question: {text: "May the build pass 0.50 USD?", gist: "spend", decisions: []}, links: []},
  {number: 11, title: "asks", description: "d", question: {text: "t", gist: "the 0.50 USD cap", decisions: []}, links: []},
  {number: 12, title: "asks", description: "d", question: {text: "t", gist: "g", decisions: [{id: "a", text: "Keep the 0.50 USD cap"}]}, links: []},
  {number: 13, title: "asks", description: "d", question: "A plain 0.50 USD string question", links: []},
  {number: 8, title: "pad", description: "uses a padded phrase here", links: []},
  {number: 9, title: "dot", description: "the string axb only", links: []},
  {number: 10, title: "dot", description: "the string a.b here", links: []}], nextCursor: "c2"}}' > items1.json
jq -n '{result: {items: [
  {number: 4, title: "page two", description: "Ask for ok before each Deploy", links: []},
  {number: 5, title: "x", description: "050 USD", links: [{kind: "url", url: "https://example.org/0.50 USD"}]}]}}' > items2.json
jq -n '{result: {messages: [
  {type: "question", from_handle: "t7", subject: "spend", body: "May I spend 0.50 USD on this build?"},
  {type: "worker_done", from_handle: "t8", subject: "done", body: "Finished. Spent 3 USD."},
  {type: "question", from_handle: "t11", subject: "Re: the 0.50 USD cap", body: "Ok."},
  {type: "worker_done", from_handle: "t12", subject: "old", body: "Spent 0.30 of the 0.50 USD cap.", read: 1},
  {type: "status", from_handle: "t9", subject: "s", body: "0.50 USD", payload: null}]}}' > inbox.json
cat > bin/orca <<'FAKE'
#!/bin/bash
case "$1 $2" in
  "bot item") [[ " $* " == *" --bot Test Bot "* ]] || exit 1
    if [[ " $* " == *" --cursor "* ]]; then cat items2.json; else cat items1.json; fi ;;
  "orchestration inbox") [ -z "${INBOX_FAIL:-}" ] || exit 1; cat inbox.json ;;
  *) exit 1 ;;
esac
FAKE
chmod +x bin/orca; export PATH="$T/bin:$PATH"
fail=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: want $3, got $2"; fail=1; fi; }
run() { bash "$HERE/retired_rules.sh" "$@" 2>"$T/err"; }

check "no retired file: no output, exit 0" "$(run; echo "rc=$?")" "rc=0"
: > home/retired-rules.txt
check "an empty file: no output, exit 0" "$(run; echo "rc=$?")" "rc=0"
printf '# retired 2026-12-01: the old spend cap\n\n   \n' > home/retired-rules.txt
check "comments and blank lines only: no output" "$(run)" ""
printf '# the per-build cap\n0.50 USD\nbefore each deploy\n' > home/retired-rules.txt
out=$(run); rc=$?
check "runs" $rc 0
check "an item hit in the description" "$(echo "$out" | grep -c '^RETIRED item 1 0.50 USD$')" 1
check "an item hit in doneMeans, any case" "$(echo "$out" | grep -c '^RETIRED item 3 0.50 USD$')" 1
check "an item with no phrase: no line" "$(echo "$out" | grep -c '^RETIRED item 2 ')" 0
check "an item on page two, a second phrase" "$(echo "$out" | grep -c '^RETIRED item 4 before each deploy$')" 1
check "a phrase is no pattern: 050 USD is no hit" "$(echo "$out" | grep -c '^RETIRED item 5 ')" 0
check "a worker question hit" "$(echo "$out" | grep -c '^RETIRED report t7 question 0.50 USD$')" 1
check "a worker report with no phrase: no line" "$(echo "$out" | grep -c ' t8 ')" 0
check "a status mail is no worker report" "$(echo "$out" | grep -c ' t9 ')" 0
check "a waiting item: wait.text hit" "$(echo "$out" | grep -c '^RETIRED item 6 0.50 USD$')" 1
for n in 7 11 12 13; do check "an item question hit (item $n: text, gist, decisions text, plain string)" "$(echo "$out" | grep -c "^RETIRED item $n 0.50 USD\$")" 1; done
check "a mail hit in the subject, with an empty-of-phrase body" "$(echo "$out" | grep -c '^RETIRED report t11 question 0.50 USD$')" 1
check "mail that is read is old: no line" "$(echo "$out" | grep -c ' t12 ')" 0
check "one line per hit, 10 in all" "$(echo "$out" | grep -c '^RETIRED ')" 10
printf '0.50 USD\n  padded phrase  \r\n' > home/retired-rules.txt
out=$(run)
check "a padded phrase is trimmed" "$(echo "$out" | grep -c '^RETIRED item 8 padded phrase$')" 1
printf 'a.b\n' > home/retired-rules.txt
out=$(run)
check "a phrase is plain text: a.b hits a.b" "$(echo "$out" | grep -c '^RETIRED item 10 a.b$')" 1
check "a phrase is plain text: a.b does not hit axb" "$(echo "$out" | grep -c '^RETIRED item 9 ')" 0
printf '0.50 USD\n' > home/retired-rules.txt
check "the inbox fails: exit 1, no RETIRED line" "$(INBOX_FAIL=1 bash "$HERE/retired_rules.sh" 2>/dev/null | grep -c RETIRED):$(INBOX_FAIL=1 bash "$HERE/retired_rules.sh" >/dev/null 2>&1; echo $?)" "0:1"
check "no argument works with two projects" "$(run >/dev/null; echo $?)" 0
printf '#!/bin/bash\nexit 1\n' > bin/orca
run >"$T/o"; rc=$?
check "orca fails: exit 1, no RETIRED line" "$rc:$(grep -c RETIRED "$T/o")" "1:0"
exit $fail
