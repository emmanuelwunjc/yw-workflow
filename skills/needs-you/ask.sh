#!/usr/bin/env bash
# Wraps `orca bot item set`. On --status needs-you it refuses (exit 1) when
# --comment, --comment-file, or --ask names a manual owner step, unless
# --agent-cannot "<reason>" explains why no agent and no bot can do that step.
# Other statuses pass through unchanged.
#
# On --status needs-you it also refuses when another open Needs you item, of any
# bot, names the same GitHub issue or PR. --allow-duplicate skips that check.
# A failed read warns and lets the call through.
#
# Usage: ask.sh <item> [orca bot item set args...] [--agent-cannot "<reason>"] [--allow-duplicate]
#        ask.sh --selftest
# Compatible with /bin/bash 3.2+ and Linux bash.
set -euo pipefail

# ponytail: word list heuristic. It misses steps worded otherwise and flags "open" in "PR 12 is open".
WORDS='\b(run|open|terminal|secpol|command|admin|powershell|pid)\b'

usage() {
  cat >&2 <<'EOF'
usage: ask.sh <item> [orca bot item set args...] [--agent-cannot "<reason>"] [--allow-duplicate]
       ask.sh --selftest
EOF
}

# Reads orca JSON (or plain text) on stdin and prints canonical refs.
IFS= read -r -d '' SCAN <<'PY' || true
import json, re, sys
sys.stdout.reconfigure(newline="\n")
URL = re.compile(r"(?<![\w.-])(?:www\.)?github\.com/([\w-]+)/([\w.-]+)/(?:issues|pull)/(\d+)", re.I | re.A)
SHORT = re.compile(r"(?<![\w./-])([a-z0-9][a-z0-9-]*)/([\w.-]+)#(\d+)(?!\w)", re.I | re.A)

def refs(*texts):
    return {f"{o}/{r}#{int(n)}".lower()
            for t in texts if isinstance(t, str)
            for rx in (URL, SHORT) for o, r, n in rx.findall(t)}

def item_refs(item):
    texts = [item.get("title"), item.get("description")]
    for link in item.get("links") or []:
        for part in (link, link.get("pr")):
            if isinstance(part, dict):
                texts += [part.get("ref"), part.get("url")]
    return refs(*texts)

def result():
    data = json.load(sys.stdin)
    if data.get("ok") is False:
        sys.exit(1)
    return data["result"]

def ids(item):
    return {f"id:{item[k]}" for k in ("number", "uid") if item.get(k) is not None}

mode = sys.argv[1]
if mode == "text":
    print(*refs(sys.stdin.read()))
elif mode == "bots":
    print(*(bot["name"] for bot in result()["bots"]), sep="\n")
elif mode == "show":
    item = result()["item"]
    print(*ids(item), *item_refs(item))
else:  # page <bot> <target ids and refs...>
    want = set(sys.argv[3:])
    res = result()
    for item in res["items"]:
        hit = sorted(item_refs(item) & want)
        if hit and not ids(item) & want:
            title = " ".join(str(item.get("title")).split())
            print(f'dup item {item.get("number")} of bot {sys.argv[2]} already asks about {hit[0]}: "{title}".')
            break
    else:
        if res.get("nextCursor"):
            print("next", res["nextCursor"])
PY

IFS= read -r -d '' ATOMICITY_PY <<'PY' || true
import importlib.util, pathlib, sys
guard_path = sys.argv[1]
n_asks = int(sys.argv[2])
n_comments = int(sys.argv[3])
asks = sys.argv[4:4 + n_asks]
comments = list(sys.argv[4 + n_asks:4 + n_asks + n_comments])
for fpath in sys.argv[4 + n_asks + n_comments:]:
    try:
        comments.append(pathlib.Path(fpath).read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        pass
try:
    spec = importlib.util.spec_from_file_location("needs_you_atomicity_guard", guard_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    reason = mod.check_atomicity(asks, comments)
except Exception as exc:
    print(f"needs-you: warning: atomicity check failed ({exc}); allowing.", file=sys.stderr)
    sys.exit(0)
if reason:
    print(f"needs-you: refused. {reason}", file=sys.stderr)
    sys.exit(1)
PY

atomicity_check() {
  local script_dir guard wguard f wf rc=0
  local wfiles=()
  script_dir=$(cd "$(dirname "$0")" && pwd)
  guard="$script_dir/../../hooks/needs-you-atomicity-guard.py"
  if [ ! -f "$guard" ]; then
    echo "needs-you: warning: atomicity guard missing ($guard); allowing." >&2
    return 0
  fi
  wguard=$(cygpath -w "$guard" 2>/dev/null || printf '%s' "$guard")
  for f in ${comment_files[@]+"${comment_files[@]}"}; do
    wf=$(cygpath -w "$f" 2>/dev/null || printf '%s' "$f")
    wfiles+=("$wf")
  done
  PYTHONUTF8=1 python3 -c "$ATOMICITY_PY" "$wguard" "${#asks[@]}" "${#comments[@]}" \
    ${asks[@]+"${asks[@]}"} ${comments[@]+"${comments[@]}"} ${wfiles[@]+"${wfiles[@]}"} || rc=$?
  if [ "$rc" -eq 1 ]; then
    exit 1
  elif [ "$rc" -ne 0 ]; then
    echo "needs-you: warning: atomicity check exited $rc; allowing." >&2
  fi
}

scan() { PYTHONUTF8=1 python3 -c "$SCAN" "$@" 2>/dev/null; }
warn() { echo "needs-you: warning: duplicate check: $1." >&2; }

# Exits 1 when another open Needs you item names a ref of this one.
dedup_check() {
  local want out page bots b cursor
  [ -n "$target" ] || return 0
  want=$(printf '%s' "$reftext" | scan text) || { warn "skipped, python3 failed"; return 0; }
  if page=$(orca bot item show "$target" --json ${conn[@]+"${conn[@]}"} </dev/null) &&
    out=$(printf '%s' "$page" | scan show); then
    want="$want $out"
  else
    warn "orca bot item show failed, checking the new text only"
  fi
  case "$want" in *'#'*) ;; *) return 0 ;; esac
  page=$(orca bot list --json ${conn[@]+"${conn[@]}"} </dev/null) &&
    bots=$(printf '%s' "$page" | scan bots) || { warn "skipped, orca bot list failed"; return 0; }
  while IFS= read -r b; do
    cursor=""
    while [ -n "$b" ]; do
      # $want is split on purpose: ids and refs hold no spaces or globs.
      page=$(orca bot item list --bot "$b" --status needs_you --json --limit 100 \
        ${cursor:+--cursor "$cursor"} ${conn[@]+"${conn[@]}"} </dev/null) &&
        out=$(printf '%s' "$page" | scan page "$b" "id:$target" $want) ||
        { warn "skipped bot $b, orca bot item list failed"; break; }
      case "$out" in
        "dup "*)
          echo "needs-you: refused. ${out#dup } Reuse or update that item, or pass --allow-duplicate if this is a different question." >&2
          exit 1
          ;;
        "next "*) cursor=${out#next } ;;
        *) break ;;
      esac
    done
  done <<<"$bots"
}

selftest() {
  local work fail=0
  work=$(mktemp -d)
  trap 'rm -rf "$work"' RETURN
  mkdir "$work/bin"
  cat > "$work/bin/orca" <<'EOF'
#!/bin/sh
printf '%s\n' "$@" > "$ORCA_FAKE_LOG"
EOF
  chmod +x "$work/bin/orca"
  export ORCA_FAKE_LOG="$work/log"

  t() {
    local name=$1 want=$2 got=0
    shift 2
    rm -f "$work/log"
    PATH="$work/bin:$PATH" bash "$0" "$@" >/dev/null 2>&1 && got=0 || got=$?
    if [ "$got" = "$want" ]; then
      echo "ok   $name"
    else
      echo "FAIL $name: exit $got, want $want"
      fail=1
    fi
  }

  t "owner step refused" 1 7 --status needs-you --comment "Run apply-config.sh as admin in a terminal."
  [ ! -e "$work/log" ] || { echo "FAIL orca ran on a refusal"; fail=1; }
  t "owner step in --ask refused" 1 7 --status needs-you --ask "Can you open settings?" --option Yes
  t "owner step with reason passes" 0 7 --status needs-you --comment "Run the hardware reset." --agent-cannot "needs a physical key"
  [ "$(tr '\n' '|' < "$work/log")" = "bot|item|set|7|--status|needs-you|--comment|Run the hardware reset.|" ] || {
    echo "FAIL args not passed through: $(cat "$work/log")"
    fail=1
  }
  t "plain decision passes" 0 7 --status needs-you --comment "Two designs." --ask "Keep design A?" --option A --option B
  t "other status passes" 0 7 --status waiting --note "CI; run a wait"
  printf 'Open a terminal.\n' > "$work/c.txt"
  t "--comment-file checked" 1 7 --status needs-you --comment-file "$work/c.txt"
  t "--comment= form checked" 1 7 --status=needs-you "--comment=run it"
  return "$fail"
}

if [ "${1:-}" = "--selftest" ]; then
  selftest
  exit $?
fi
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  usage
  exit 0
fi
if [ $# -eq 0 ]; then
  usage
  exit 2
fi

tmps=()
cleanup() {
  for t in ${tmps[@]+"${tmps[@]}"}; do
    rm -f "$t"
  done
}
trap cleanup EXIT

args=()
reason=""
needs=0
status_set=0
text=""
asks=()
comments=()
comment_files=()
comment_file_resolved=""
allow=0
target=""    # item id, from the positional argument or --id
reftext=""   # incoming text searched for issue and PR refs
conn=()      # --environment / --pairing-code, forwarded to every read

read_comment_file() {
  local f=$1
  if [ "$f" = "-" ]; then
    local tmp
    tmp=$(mktemp)
    tmps+=("$tmp")
    cat > "$tmp"
    f=$tmp
  else
    [ -f "$f" ] && [ -r "$f" ] || { echo "needs-you: cannot read --comment-file: $f" >&2; exit 1; }
  fi
  text+=" $(cat "$f")"
  reftext+=" $(cat "$f")"
  comment_file_resolved=$f
}

while [ $# -gt 0 ]; do
  case "$1" in
    --allow-duplicate)
      allow=1
      shift
      continue
      ;;
    --agent-cannot)
      [ $# -ge 2 ] || { echo "needs-you: --agent-cannot needs a reason" >&2; exit 2; }
      reason=$2
      shift 2
      continue
      ;;
    --agent-cannot=*)
      reason=${1#*=}
      shift
      continue
      ;;
    --status=needs-you|--status=needs_you)
      needs=1
      status_set=1
      ;;
    --status=*)
      needs=0
      status_set=1
      ;;
    --status)
      [ $# -ge 2 ] || { echo "needs-you: --status needs a value" >&2; exit 2; }
      status_set=1
      if [ "$2" = "needs-you" ] || [ "$2" = "needs_you" ]; then
        needs=1
      else
        needs=0
      fi
      args+=("$1" "$2")
      shift 2
      continue
      ;;
    --comment)
      [ $# -ge 2 ] || { echo "needs-you: $1 needs text" >&2; exit 2; }
      text+=" $2"
      reftext+=" $2"
      comments+=("$2")
      args+=("$1" "$2")
      shift 2
      continue
      ;;
    --ask)
      [ $# -ge 2 ] || { echo "needs-you: $1 needs text" >&2; exit 2; }
      text+=" $2"
      reftext+=" $2"
      asks+=("$2")
      args+=("$1" "$2")
      shift 2
      continue
      ;;
    --comment=*)
      text+=" ${1#*=}"
      reftext+=" ${1#*=}"
      comments+=("${1#*=}")
      ;;
    --ask=*)
      text+=" ${1#*=}"
      reftext+=" ${1#*=}"
      asks+=("${1#*=}")
      ;;
    --comment-file)
      [ $# -ge 2 ] || { echo "needs-you: --comment-file needs a path" >&2; exit 2; }
      read_comment_file "$2"
      comment_files+=("$comment_file_resolved")
      args+=("$1" "$comment_file_resolved")
      shift 2
      continue
      ;;
    --comment-file=*)
      read_comment_file "${1#*=}"
      comment_files+=("$comment_file_resolved")
      args+=("--comment-file=$comment_file_resolved")
      shift
      continue
      ;;
    --title|--description|--id|--environment|--pairing-code)
      [ $# -ge 2 ] || { echo "needs-you: $1 needs a value" >&2; exit 2; }
      case "$1" in
        --title|--description) reftext+=" $2" ;;
        --id) target=$2 ;;
        *) conn+=("$1" "$2") ;;
      esac
      args+=("$1" "$2")
      shift 2
      continue
      ;;
    --title=*|--description=*) reftext+=" ${1#*=}" ;;
    --id=*) target=${1#*=} ;;
    --environment=*|--pairing-code=*) conn+=("$1") ;;
    --note|--note-file|--description-file|--done-means|--done-means-file|--reason|--reason-file|--option|--recommended|--expected-version|--file)
      [ $# -ge 2 ] || { echo "needs-you: $1 needs a value" >&2; exit 2; }
      args+=("$1" "$2")
      shift 2
      continue
      ;;
    -*) ;;
    *) [ -n "$target" ] || target=$1 ;;
  esac
  args+=("$1")
  shift
done

if [ "$needs" = 1 ]; then
  echo "needs-you check: can an agent or this bot do this step, so the owner only clicks a prompt or picks an option?" >&2
  trimmed_reason=${reason//[[:space:]]/}
  if printf '%s' "$text" | grep -qiE "$WORDS" && [ -z "$trimmed_reason" ]; then
    matched=$(printf '%s' "$text" | grep -oiE "$WORDS" | sort -u | tr '\n' ' ')
    echo "needs-you: refused. The text names a manual owner step ($matched). Give the step to an agent, or pass --agent-cannot \"<reason>\"." >&2
    exit 1
  fi
  [ -z "$trimmed_reason" ] || echo "needs-you: agent cannot: $reason" >&2
  atomicity_check
  target=${target#\#}
  [ "$allow" = 1 ] || dedup_check
elif [ "$status_set" = 0 ] && [ "${#asks[@]}" -gt 0 ]; then
  atomicity_check
fi

if [ ${#tmps[@]} -eq 0 ]; then
  exec orca bot item set ${args[@]+"${args[@]}"}
fi
orca bot item set ${args[@]+"${args[@]}"}
