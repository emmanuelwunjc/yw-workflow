#!/bin/bash
# Loop scripts and skills read and write text as UTF-8, also on a computer whose own encoding is another one.
# Each child here runs in the C locale with UTF-8 mode off. No network. Usage: bash test-text-utf8.sh
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd); ROOT=$(cd "$HERE/../.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"
WORD=$'caf\xc3\xa9-\xe4\xb8\xad'   # a word outside ASCII
export WORD

# A child that starts with -I ignores PYTHONUTF8, so the shim turns UTF-8 mode off with -X. It also
# reaches the python3 calls inside the shell scripts. -S: no site setup changes the default of open().
REAL=$(command -v python3)
printf '#!/bin/sh\nexec "%s" -S -X utf8=0 "$@"\n' "$REAL" > "$T/bin/python3"
cat > "$T/bin/gh" <<'EOF'
#!/bin/sh
case "$1 $2" in
  "pr list") printf '[{"number":7,"headRefName":"%s","headRefOid":"h","mergeable":"CONFLICTING","updatedAt":"2026-11-24T19:00:00Z","statusCheckRollup":[],"reviews":[],"isDraft":false}]\n' "$WORD" ;;
  *) printf '{"title":"%s"}\n' "$WORD" ;;
esac
EOF
cat > "$T/bin/orca" <<'EOF'
#!/bin/sh
printf '{"result":{"worktrees":[],"title":"%s"}}\n' "$WORD"
EOF
chmod +x "$T/bin/"*
export PATH="$T/bin:$PATH" LC_ALL=C PYTHONUTF8=0
unset PYTHONIOENCODING

fails=0
check() { # name, expected, actual
  if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected [$2], got [$3]"; fails=$((fails + 1)); fi
}
# Run Python with the folders of the scripts on sys.path. It prints bytes, so the test reads exact text.
py() { python3 -c "import os, sys; sys.path[:0] = [os.path.join('$ROOT', d) for d in ('orca/loop', 'skills/space-cleanup', 'tools')]
def out(text): sys.stdout.buffer.write(text.encode('utf-8'))
$1" 2>&1 | tail -n 1; }

check "child is not in UTF-8 mode" "0" "$(py 'out(str(sys.flags.utf8_mode))')"
check "orca/: a gh read" "{\"title\":\"$WORD\"}" "$(py 'import branch_name; out(branch_name._gh("issue", "view").strip())')"
check "orca/: an orca read" "$WORD" "$(py 'import close_done; out(close_done.orca("x")["title"])')"
check "skills/: a gh read" "$WORD" "$(py 'import start_queue; out(start_queue.gh("issue", "view")["title"])')"
check "tools/: an orca read" "$WORD" "$(py 'import yw_models_cli; out(yw_models_cli._orca_json("x")["title"])')"

printf '{"projects":{"p":{"repo":"o/%s","pr_idle_hours":4}}}\n' "$WORD" > "$T/projects.json"
export PROJECTS_JSON="$T/projects.json"
check "a file read and a print" "o/$WORD" "$(python3 -I "$HERE/projects.py" get p repo 2>&1 | tail -n 1)"

export BOT_HOME="$T/home"; mkdir -p "$BOT_HOME"
check "embedded Python: saved JSON and a print" "WAIT 7 conflict" \
  "$(PR_WAIT_NOW=2026-11-24T20:00:00Z bash "$HERE/pr_wait.sh" --project p 2>&1 | tail -n 1)"

check "skills/: a ledger write of read text" "$WORD" "$(py "import state_io
cfg = {'state_dir': '$T/state', 'ledger_max_bytes': 100000}
word = os.environ['WORD'].encode('utf-8', 'surrogateescape').decode('utf-8')
state_io.log(cfg, 'close', word, 'ok')
with open('$T/state/ledger.tsv', 'rb') as f: out(f.read().decode('utf-8').split(chr(9))[2])")"

[ "$fails" = 0 ] && echo "PASS" || echo "$fails failed"
[ "$fails" = 0 ]
