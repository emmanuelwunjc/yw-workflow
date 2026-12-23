#!/usr/bin/env python3
"""Block `gh pr merge` when nothing has code-reviewed the PR.

CLAUDE.md Section 2 step 3 requires the code-review skill on non-trivial
diffs before anything is called done. On 2026-08-04 that step was skipped on
22 of 26 PRs merged in one session. Nothing stopped it, because the rule was
prose. The four PRs that *were* reviewed each produced a real finding,
including a fix whose covering test did not exist while CI stayed green.

So this is the mechanism, per CLAUDE.md's own rule that a broken rule gets a
hook rather than a stronger sentence.

A non-trivial PR may merge only when tools/review_verdict.py says so (#707): the
newest verdict is a `COMMENTED` review whose first line is `PASS`, posted by the
reviewer bot, and the PR's change at the head still equals the reviewed change.
An approval, a CHANGES_REQUESTED review, a BLOCK, or a PASS from the PR author
is no verdict. This hook only finds the repo and PR, reads the changed files,
and runs that script, which sits in this plugin's tools/ folder.

Trivial diffs are exempt: a PR touching no code file, or under the line
threshold, merges without ceremony. The point is to stop unreviewed
*behaviour* changes, not to add friction to a typo fix.

The PR is looked up in the repo the merge command targets, which is often a
different repo from the one the session started in: `cd <elsewhere> && gh pr
merge 24`, `-R owner/repo`, a PR URL, `GH_REPO=owner/repo`. When a merge it
found names a target it cannot read, the hook blocks and asks for an explicit
`-R owner/repo` instead of guessing.

Two limits on that sentence, both listed with the rest under the two-jobs
comment below. It blocks only for a merge DETECTION found, so a merge the text
pattern cannot see is not checked at all. And a redirect the pattern and the
walk both miss, such as `env -C <dir> gh pr merge 25`, is looked up in the
session's repo without a word, the way 1.6.0 does it.

Escape hatch: SKIP_REVIEW_GATE=1, as a real assignment. In the hook's own
environment it covers the session. In a command whose words the hook could read,
it counts as a prefix on the merge, an `env` argument, or an `export` earlier in
the same command. For a merge the hook found and could NOT read down to a
command, only `export SKIP_REVIEW_GATE=1;` in front of the whole command counts,
which is the one spelling every block message gives. The text appearing
elsewhere (inside a --body, in a trailing comment) does not count. When it is
honored the hook says so on stderr, so a skipped gate is visible after the fact
rather than only in the shell history.
"""

from __future__ import annotations

import collections
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parent))

# Files whose change is behaviour, not prose. Matched on the lowercased path.
CODE_SUFFIXES = (".py", ".pyi", ".yml", ".yaml", ".toml", ".cfg", ".sh", ".bash", ".zsh",
                 ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".scss", ".html",
                 ".svelte", ".vue", ".go", ".rs", ".sql")
# Below this, a code diff is treated as trivial.
TRIVIAL_LINES = 25
# Found next to this file, never in the working directory, so a merge run from
# another repo (CI, a `cd`) still reaches it.
VERDICT_TOOL = Path(__file__).resolve().parent.parent / "tools" / "review_verdict.py"
# The tool's refusals that mean "could not read GitHub", not "no PASS".
API_FAILURE = re.compile(r"gh api \S+ failed|cannot read")
PR_URL = re.compile(r"^https?://[^/\s]+/([\w.-]+/[\w.-]+)/pull/(\d+)")
# What a merge needs, in every refusal.
RULE = ("a `COMMENTED` review from `yiming-reviewer[bot]` whose first line is `PASS`, "
        "on the current head diff of the PR (tools/review_verdict.py)")


# --- Two jobs, kept apart ---------------------------------------------------
#
# DETECTION decides whether a command holds a merge, and of which PR. It is a
# text pattern run over the raw command, and it is 1.6.0's pattern. That is
# crude on purpose: it never asks what runs the text, so it sees a merge inside
# `bash -c`, inside `$( )`, piped to `sh`, handed to `git rebase --exec`. Its
# price is known and unchanged: a command that only MENTIONS `gh pr merge 24`
# is judged as if it merged PR 24. Quoting is what usually saves an ordinary
# command, because the pattern needs whitespace and a number right after
# `merge`, so `grep -rn "gh pr merge" hooks/` never matches.
#
# TARGET RESOLUTION decides which repo to ask about each merge detection found.
# That is the only job of the word walk below.
#
# The history, because the split was learned the hard way. Until 2026-09-17
# every gh call here ran in the hook's own working directory, the folder the
# session started in. That day a session started in one repo ran `cd <a second
# repo> && gh pr merge 24 --squash`. The hook looked up PR 24 of the SESSION's
# repo, an old unreviewed PR, and blocked, although the second repo's PR 24
# carried a posted "Verdict: PASS". The mirror is worse: when the session
# repo's PR with that number is reviewed, the hook passes an unreviewed merge
# somewhere else. The defect was WHICH REPO gets asked. It was never WHETHER a
# merge is seen.
#
# The first two attempts at the fix replaced detection with the word walk.
# Review round 1 found three false passes. The rewrite that answered them was
# reviewed again and round 2 found four more: merges 1.6.0 caught now passed
# (`echo "out: $(gh pr merge 24)"`, `echo '<merge>' | sh`, `git rebase --exec`),
# and read-only commands 1.6.0 allowed now blocked (23 of 48 realistic non-merge
# commands, against 11 for 1.6.0). Blocking findings went 3, then 4. A word walk
# that has to decide what is and is not a merge is a shell parser, and each
# exception added to it opened the next hole. So detection went back to the text
# pattern and the walk answers one question about merges the pattern found.
#
# Three additions to 1.6.0's pattern, each measured against those 48 commands
# for new false blocks (none, 22 of 48 match either way):
#   - `-R`/`--repo` between `gh` and `pr`, which gh accepts
#   - flags between `merge` and the number (`gh pr merge --squash 24`), with a
#     value flag's value skipped so it is never read as the number
#   - a PR URL in place of the number, and a backslash-newline read as the
#     space the shell makes of it
#
# Deliberately NOT handled, as in 1.6.0, because a text pattern cannot see them:
#   - a merge with no number at all (`gh pr merge --squash`, the current branch)
#   - a variable or a command substitution as the number (`gh pr merge $PR`,
#     `gh pr merge $(cat n)`), and `xargs gh pr merge` fed numbers on stdin
#   - `gh api -X PUT repos/o/r/pulls/N/merge`, which merges without `pr merge`
#   - quoting or a variable that spells the words (`"gh" pr merge`, `$G pr
#     merge`), a shell function, an alias, a `gh alias`, a gh extension
#   - a script file, or a subprocess argv list, that runs the merge
#   - `gh -Rowner/repo pr merge 25`, the attached spelling before `pr`. The skip
#     stops at the `/`, so the pattern never reaches `pr merge`. The walk reads
#     that spelling fine, and never gets the chance.
#   - `env -C <dir> gh pr merge 25`, which moves the directory with no `cd`. The
#     merge IS found, and the redirect is not, so it is looked up in the
#     session's repo and nothing says so. Same class as the defect this file
#     fixes, and 1.6.0 answers it the same way.
# All of these are emmanuelwunjc/yw-workflow#17, with a reproduction and the
# false-block numbers any fix has to beat.
#
# The number must not run into another token, so `gh pr merge --squash 2>&1`
# does not read the redirect's `2` as PR 2.
# A flag's value cannot itself start with `-`. Without that, one flag can be
# read as the previous flag's value, the pattern has two paths per word, and a
# line of 40 flag-shaped words takes exponential time to fail.
_SKIP_FLAGS = r"(?:-[\w-]+(?:=[^\s;|&]+)?[ \t]+(?:[\w./:@][^\s;|&]*[ \t]+)?)*"
DETECT = re.compile(
    r"\bgh\s+" + _SKIP_FLAGS + r"pr\s+merge\s+" + _SKIP_FLAGS
    + r"(\d+(?![\w<>=/.-])|https?://\S+?/pull/\d+)"
)
# When the walk reads no merge at all, these in the text mean the merge may be
# aimed somewhere other than the session's repo, so the session's repo is no
# longer a safe answer.
REDIRECT_HINT = re.compile(
    r"\b(?:cd|pushd|popd)\b|(?:^|\s)(?:-R|--repo)|\bGH_REPO\b|\bGH_HOST\b|https?://")
# gh flags that take a value, so the value is never mistaken for the PR.
MERGE_VALUE_FLAGS = {"-R", "--repo", "-b", "--body", "-F", "--body-file", "-t",
                     "--subject", "-A", "--author-email", "--match-head-commit"}
# Words that can stand in front of a command without changing what it is.
# Without these, `{ cd /elsewhere; gh pr merge 5; }` hides its cd behind the `{`.
SHELL_PREFIXES = {"{", "}", "!", "then", "do", "else", "elif", "if", "while",
                  "until", "time", "command", "builtin", "exec"}
ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*=")
# Environment names copied from the command onto the hook's own gh calls, plus
# the override, which counts only as a real assignment.
TRACKED_ENV = ("GH_REPO", "GH_HOST", "SKIP_REVIEW_GATE")
OVERRIDE = "SKIP_REVIEW_GATE=1"
# The override in front of the whole command, the one spelling every block
# message gives, for the targets no walked command backs. `export` only, and
# deliberately: a bare `SKIP_REVIEW_GATE=1 gh ...` prefix binds to that one
# command, which is why it covers its own merge and no other on the walked
# path. Honoring it here would cover a merge we just said we could not read.
OVERRIDE_PREFIX = re.compile(r"^\s*export\s+%s\b" % re.escape(OVERRIDE))
# What a literal looks like. Anything else (`$n`, `{}`, a backtick) is a value
# only the shell knows.
LITERAL_PR = re.compile(r"^(\d+|https?://[\w./:@-]+/pull/\d+\S*)$")
LITERAL_REPO = re.compile(r"^[\w.-]+(/[\w.-]+){1,2}$|^https?://[\w./:@-]+$")
LITERAL_HOST = re.compile(r"^[\w.-]+(:\d+)?$")


def shell_assignments(raw: list) -> list:
    """The words of one simple command that leave a variable set in the shell,
    in order: every word of a command made only of `NAME=value` words, or the
    words after `export`. Any other command leaves none, so this returns [].

    no-ai-attribution.py loads this too, so both hooks read `export` the same
    way. A `NAME=value` in front of another command binds to that command only.
    """
    words = list(raw)
    while words and words[0] in SHELL_PREFIXES:
        words.pop(0)
    if words and all(ASSIGNMENT.match(w) for w in words):
        return words
    while words and ASSIGNMENT.match(words[0]):
        words.pop(0)
    if words and os.path.basename(words[0]) == "export":
        return words[1:]
    return []


def _join_lines(cmd: str) -> str:
    """The shell removes a backslash-newline before anything sees the words."""
    return cmd.replace("\\\n", " ")


def _pr_key(pr: str) -> str:
    """One PR, however it was written. `.../pull/24` and `24` are the same PR
    for the purpose of counting what detection saw against what the walk read."""
    m = re.search(r"/pull/(\d+)", pr or "")
    return m.group(1) if m else (pr or "")


def _scoped(words: list, env: dict) -> dict:
    """env plus the assignments standing in front of a command: a prefix on it,
    or the arguments of `env`. Both really do set the variable for what runs."""
    out = dict(env)
    for w in words:
        key, _, value = w.partition("=")
        if key in TRACKED_ENV:
            out[key] = value
    return out


def _target(pr=None, repo=None, env=None, cwd=None, skip=False, unreadable=None):
    return {"pr": pr, "repo": repo, "env": dict(env or {}), "cwd": cwd,
            "skip": skip, "unreadable": unreadable}


def _repo_flag(args: list, k: int):
    """If args[k] is a -R/--repo flag in any of gh's spellings, (value, words
    used). Otherwise (None, 0). `-R=o/r` is real: gh accepts it."""
    a = args[k]
    if a in ("-R", "--repo"):
        return (args[k + 1] if k + 1 < len(args) else ""), 2
    if a.startswith("--repo="):
        return a[len("--repo="):], 1
    if a.startswith("-R") and len(a) > 2:
        return a[2:].lstrip("="), 1
    return None, 0


def _cd(words: list, cwd):
    """Where `cd`/`pushd` with these arguments lands, or None when that cannot
    be known from the text alone.

    A path that does not exist is NOT unknown, it is unchanged. The `cd` fails,
    so with `;` the shell is still in the old directory, and with `&&` the merge
    never runs at all. Both answers are the old directory. Treating it as
    unknown instead cost a false block on ordinary text, e.g. a heredoc writing
    `cd other && gh pr merge 25` into a file. The ceiling: a directory this same
    command creates first (`git clone x && cd x && gh pr merge 25`) is judged in
    the old directory, which is 1.6.0's answer rather than a new hole.

    A variable, a glob, `cd -` and a bare `cd` are genuinely unknown, and those
    block.
    """
    args = [w for w in words if w not in ("--", "-P", "-L", "-e", "-@")]
    if len(args) != 1 or args[0] == "-" or any(c in args[0] for c in "$`*?"):
        return None
    path = os.path.expanduser(__import__("hook_io").native_path(args[0]))
    if not os.path.isabs(path):
        if cwd is None:
            return None
        path = os.path.join(cwd, path)
    path = os.path.normpath(path)
    return path if os.path.isdir(path) else cwd


def _blind(text: str, cwd, skip: bool) -> list:
    """Targets for the merges detection sees in text whose words cannot be read.

    1.6.0's answer stands, the directory the session is in, unless something in
    the text could aim the merge somewhere else, or a shell expansion is spliced
    onto the PR number.
    """
    hint = REDIRECT_HINT.search(text)
    out = []
    for m in DETECT.finditer(text):
        why = None
        if text[m.end():m.end() + 1] in ("$", "`"):
            why = ("the PR number runs into a shell expansion, so which PR is "
                   "meant is decided at run time")
        elif hint:
            why = ("the command's words cannot be read, and `%s` in it may aim "
                   "the merge at another repo" % hint.group(0).strip())
        out.append(_target(pr=m.group(1), cwd=cwd, skip=skip, unreadable=why))
    return out


def walk_targets(cmd: str, cwd, env=None, cwd_why="") -> list:
    """For each `gh pr merge` the words of cmd spell out, the context it would
    run in. Detection is NOT this function's job: see the comment above.

    Returns dicts with: pr (as typed), repo (-R/--repo, on either side of `pr
    merge`), env (GH_REPO and GH_HOST as assigned in the command), cwd (the
    directory gh would run in, None when that cannot be known), skip (the
    override was really assigned for this merge), unreadable (None, or a
    sentence saying what could not be read). Raises ValueError on unbalanced
    quotes.

    A merge with no PR argument yields no target, because detection cannot see
    one either, and a target detection never counted would be counted as
    missing further down.

    ponytail: this walks shell words, it does not parse shell. `popd` makes the
    directory unknown rather than tracking the stack, and a cd inside `if`/`for`
    counts as taken. Both err toward blocking. The upgrade path is a real shell
    parser, and two review rounds say to stay away from one.
    """
    env = dict(env or {})
    # `2>&1` would otherwise leave a bare "2" among the words.
    text = re.sub(r"(?<=\s)\d+(?=[<>])", "", _join_lines(cmd))
    # Backticks are a subshell. Written as `$(` and `)`, the walk handles them.
    ticks = iter(range(text.count("`")))
    text = re.sub("`", lambda _m: " $( " if next(ticks) % 2 == 0 else " ) ", text)
    # shlex treats a newline as plain whitespace, and a newline ends a command.
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""   # a `#` in a PR URL fragment or a body is not a comment
    tokens = list(lex)

    found, subshells, seg = [], [], []
    skip_next = False
    for tok in tokens + [";"]:
        if skip_next:                       # the file name after a redirect
            skip_next = False
            continue
        if not all(c in "();<>|&" for c in tok):
            seg.append(tok)
            continue
        if "<" in tok or ">" in tok:
            skip_next = True
            continue

        # --- one simple command is complete ---------------------------------
        raw, seg = seg, []
        words = list(raw)
        while words and (words[0] in SHELL_PREFIXES or ASSIGNMENT.match(words[0])):
            words.pop(0)
        name = os.path.basename(words[0]) if words else ""

        if name in ("cd", "pushd", "popd"):
            cwd = _cd(words[1:], cwd) if name != "popd" else None
            cwd_why = ("`%s` leaves the shell in a directory that cannot be "
                       "read from the command text" % " ".join(words))
        elif name == "export":
            for w in shell_assignments(raw):
                key, _, value = w.partition("=")
                if key in TRACKED_ENV:
                    env[key] = value

        here = []
        # `gh` is looked for anywhere in the words, so that `timeout 60 gh`,
        # `env X=1 gh`, `xargs gh` and `watch gh` are all tied to a target.
        for j, w in enumerate(raw):
            if os.path.basename(w) != "gh":
                continue
            target = _target(cwd=cwd)
            k = j + 1                        # gh's own flags, before the subcommand
            while k < len(raw) and raw[k].startswith("-"):
                repo, used = _repo_flag(raw, k)
                if used:
                    target["repo"] = repo
                k += used or 1
            if raw[k:k + 2] != ["pr", "merge"]:
                continue
            args = raw[k + 2:]
            k = 0
            while k < len(args):
                repo, used = _repo_flag(args, k)
                if used:
                    target["repo"] = repo
                elif not args[k].startswith("-") and target["pr"] is None:
                    target["pr"] = args[k]
                k += used or (2 if args[k] in MERGE_VALUE_FLAGS else 1)
            if target["pr"] is None:
                continue                     # numberless: detection cannot see it
            # posix shlex glues an adjacent quoted and bare run into one word,
            # so a merge written inside a data structure arrives as `25]]` from
            # `[["x", "gh pr merge 25"]]`. Trailing punctuation is that glue and
            # comes off. A `$` or a backtick is not glue, it is a value only the
            # shell knows, so it stays and the target reads as unreadable.
            target["pr"] = re.sub(r"[^\w$`/.:@-]+$", "", target["pr"])
            scoped = _scoped(raw[:j], env)
            target["skip"] = scoped.pop("SKIP_REVIEW_GATE", "") == "1"
            target["env"] = scoped
            if any(os.path.basename(w2) == "xargs" for w2 in raw[:j]):
                target["unreadable"] = ("`xargs` adds arguments to the merge "
                                        "that the command text does not show")
            here.append(target)

        # A quoted string holding a merge is walked the same way, whatever it is
        # an argument of: `bash -c '...'`, `echo '<merge>' | sh`, `git rebase
        # --exec`, a commit message. Whether it counts as a merge was
        # detection's call, and detection already said yes.
        # Assignments standing in front of whatever runs it come with it, so
        # `env SKIP_REVIEW_GATE=1 bash -c '<a merge>'` really does set it for
        # the subshell, and so does `env GH_REPO=o/r bash -c ...`.
        for i, w in enumerate(raw):
            if re.search(r"\s", w) and DETECT.search(_join_lines(w)):
                inner = _scoped(raw[:i], env)
                try:
                    here += walk_targets(w, cwd, inner, cwd_why)
                except ValueError:       # prose with an apostrophe, most often
                    here += _blind(_join_lines(w), cwd,
                                   inner.get("SKIP_REVIEW_GATE") == "1")

        for target in here:
            if target["unreadable"]:
                pass
            elif not LITERAL_PR.match(target["pr"]):
                target["unreadable"] = ("the PR is written as `%s`, which is not "
                                        "a literal number or URL" % target["pr"])
            elif target["repo"] is not None and not LITERAL_REPO.match(target["repo"]):
                target["unreadable"] = ("the repo is written as `%s`, which is not "
                                        "a literal owner/repo" % target["repo"])
            elif "GH_REPO" in target["env"] and not LITERAL_REPO.match(target["env"]["GH_REPO"]):
                target["unreadable"] = ("GH_REPO is set to `%s`, which is not a "
                                        "literal owner/repo" % target["env"]["GH_REPO"])
            elif "GH_HOST" in target["env"] and not LITERAL_HOST.match(target["env"]["GH_HOST"]):
                target["unreadable"] = ("GH_HOST is set to `%s`, which is not a "
                                        "literal host" % target["env"]["GH_HOST"])
            elif not target_known(target):
                target["unreadable"] = cwd_why or "the directory it runs in is unknown"
        found += here

        # A subshell's cd ends with the subshell. Per character, because shlex
        # hands back a run of punctuation such as `);` as one token.
        for c in tok:
            if c == "(":
                subshells.append(cwd)
            elif c == ")" and subshells:
                cwd = subshells.pop()
    return found


def merge_targets(cmd: str, start, hook_skip: bool) -> list:
    """Detection, then a target for every merge it found.

    The rule: a detected merge that cannot be tied to a fully literal target
    blocks. If the walk ties fewer merges than detection found, that blocks too,
    because the ones it did not tie are the ones nobody checked. If the walk
    reads no merge at all, 1.6.0's answer stands, the session's own repo, unless
    the text could aim the merge elsewhere.
    """
    text = _join_lines(cmd)
    detected = collections.Counter(_pr_key(m.group(1)) for m in DETECT.finditer(text))
    if not detected:
        return []
    try:
        walked = walk_targets(cmd, start, {"SKIP_REVIEW_GATE": "1"} if hook_skip else None)
    except ValueError:
        walked = []
    # The override in front of the whole command, for the targets below that no
    # walked command backs. Without it the hook prints "review gate skipped",
    # blocks anyway, and names the workaround you just used. Found in review
    # round 3, on `export SKIP_REVIEW_GATE=1; gh pr merge 24 && gh
    # --no-such-flag v pr merge 24`.
    prefixed = hook_skip or bool(OVERRIDE_PREFIX.match(cmd))
    if not walked:
        return _dedupe(_blind(text, start, prefixed))
    missing = detected - collections.Counter(_pr_key(t["pr"]) for t in walked)
    for pr in sorted(missing.elements()):
        walked.append(_target(
            pr=pr, skip=prefixed,
            unreadable="the text holds a merge of %s that could not be tied to "
                       "a command" % pr))
    return _dedupe(walked)


def _dedupe(targets: list) -> list:
    """One lookup per distinct target, keeping the order they were read in.

    Each target costs up to four `gh` calls, and detection counts every mention
    of a merge, so a doc listing ten of them cost forty calls and about 14
    seconds against 1.6.0's 1.5. The same PR in the same repo answers the same
    way however many times the text names it.
    """
    seen, out = set(), []
    for t in targets:
        key = (t["pr"], t["repo"], t["cwd"], tuple(sorted(t["env"].items())),
               t["skip"], t["unreadable"])
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def target_known(target: dict) -> bool:
    """Can gh be pointed at the same repo the merge will hit? Yes when anything
    names the repo outright, or when the directory gh would run in is known."""
    return bool(
        target["cwd"] or target["repo"] or target["env"].get("GH_REPO")
        or os.environ.get("GH_REPO")
        or re.match(r"https?://", target["pr"] or "")
    )


def describe(target: dict) -> str:
    """The PR and where the hook looked for it. A block that does not say which
    repo it asked is how a wrong-repo lookup stayed invisible until 2026-09-17."""
    pr = target["pr"]
    if re.match(r"https?://", pr or ""):
        return pr
    where = (target["repo"] or target["env"].get("GH_REPO")
             or os.environ.get("GH_REPO") or target["cwd"])
    return f"PR #{pr} in {where}"


def _run(argv: list, target: dict, timeout: int = 25):
    """(exit code, stdout) of argv in the merge's own directory and environment.
    (1, "") when it cannot run at all, which every caller reads as no answer."""
    try:
        out = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                             cwd=target["cwd"], env=dict(os.environ, **target["env"], PYTHONUTF8="1"))
        return out.returncode, out.stdout.strip()
    except Exception:
        return 1, ""


def gh(sub: str, target: dict, *args: str) -> str:
    """Run `gh pr <sub>` against the merge's own target: same PR argument, same
    -R, same GH_REPO and GH_HOST, same directory. See the block comment above."""
    argv = ["gh", "pr", sub, target["pr"]]
    if target["repo"]:
        argv += ["-R", target["repo"]]
    code, out = _run(argv + list(args), target)
    return out if code == 0 else ""


def _slug(text: str) -> str:
    """owner/repo from a repo URL, a git remote, or owner/repo itself."""
    parts = re.split(r"[/:]", re.sub(r"(\.git)?/*$", "", text.strip()))
    return "/".join(parts[-2:]) if len(parts) > 1 else ""


def resolve_pr(target: dict):
    """(owner/repo, PR number) for the merge, or (None, None). Deterministic: a
    PR URL gives both. Else the number is read as typed and the repo comes from,
    in order, -R, the command's GH_REPO, the hook's GH_REPO, then the directory
    the merge runs in (the repo of `gh pr view`, `gh repo view`, or origin)."""
    pr = target["pr"] or ""
    m = PR_URL.match(pr)
    if m:
        return m.group(1), m.group(2)
    if not pr.isdigit():
        return None, None
    for named in (target["repo"], target["env"].get("GH_REPO"), os.environ.get("GH_REPO")):
        if named and _slug(named):
            return _slug(named), pr
    for argv in (["gh", "pr", "view", pr, "--json", "url", "--jq", ".url"],
                 ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
                 ["git", "remote", "get-url", "origin"]):
        code, out = _run(argv, target)
        m = PR_URL.match(out)
        if code == 0 and _slug(m.group(1) if m else out):
            return _slug(m.group(1) if m else out), pr
    return None, None


def code_lines_changed(repo: str, pr: str, target: dict):
    """Changed lines in code files, read page by page from the files API (the
    GraphQL view stops at 100 files). None when the list cannot be read."""
    code, out = _run(["gh", "api", "repos/%s/pulls/%s/files" % (repo, pr),
                      "--paginate", "--slurp"], target)
    try:
        rows = [f for page in json.loads(out) for f in page] if code == 0 else []
        return sum(f["additions"] + f["deletions"] for f in rows
                   if f["filename"].lower().endswith(CODE_SUFFIXES)) if rows else None
    except (ValueError, KeyError, TypeError):
        return None


def review_status(target: dict):
    """Gate 2 as a query: may the PR this target names merge on its review?

    Returns (verdict, code_lines, detail) where verdict is one of:
      "ok"         nothing to stop: docs-only, trivial, or a strict PASS
      "unreviewed" a non-trivial code diff that tools/review_verdict.py refuses.
                   detail is its reason
      "unknown"    the repo, the files, or the verdict could not be read, so the
                   question is unanswered. detail says what failed

    The hook treats "unknown" as ok with a warning, because a network blip must
    not wedge a local merge. CI treats it as a failure: a check that cannot see
    the PR has proved nothing, and passing on it is how a required gate becomes
    a rubber stamp.
    """
    repo, pr = resolve_pr(target)
    if not repo:
        return "unknown", 0, "no repo could be worked out for PR %s" % target["pr"]
    code_lines = code_lines_changed(repo, pr, target)
    if code_lines is None:
        return "unknown", 0, "the files of PR %s in %s could not be read" % (pr, repo)
    if code_lines < TRIVIAL_LINES:
        return "ok", code_lines, ""       # docs or data only, or a trivial change
    code, out = _run([sys.executable, str(VERDICT_TOOL), pr, "-R", repo], target, 90)
    if code == 0:
        return "ok", code_lines, ""
    if code != 1 or not out or API_FAILURE.search(out):
        return "unknown", code_lines, out or "tools/review_verdict.py gave no answer"
    return "unreviewed", code_lines, out


def refusal(label: str, code_lines: int, detail: str) -> str:
    return ("BLOCKED: %s changes %d lines of code and the review check refuses it.\n"
            "%s\n\n"
            "Green CI proves the tests pass. It does not prove the change matches "
            "its issue, and it does not catch a bad design decision.\n"
            "A merge needs %s.\n" % (label, code_lines, detail, RULE))


def check_pr(pr: str) -> int:
    """CI mode: fail the job unless PR #pr passes the strict review check, and on
    "unknown" too. SKIP_REVIEW_GATE is never read here.

    Gate 1 (every check green) is deliberately NOT run here. In CI this check is
    itself one of those checks, so asking whether all checks are green would
    always find this one in progress and fail every time.
    """
    # CI names its repo through GH_REPO in the job's environment (see the guards
    # action). cwd None means "wherever the job runs".
    verdict, code_lines, detail = review_status(_target(pr=pr))
    if verdict == "ok":
        return 0
    if verdict == "unknown":
        print(
            "BLOCKED: could not read PR #%s from the GitHub API, so whether it "
            "was reviewed is unknown: %s. Check GH_REPO and the job's token "
            "permissions (pull-requests: read)." % (pr, detail),
            file=sys.stderr,
        )
        return 1
    print(refusal("PR #%s" % pr, code_lines, detail), file=sys.stderr)
    return 1


def deny(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(2)


# Every block message ends with this. `export ...;` in front of the whole
# command works for any command, including one that only mentions a merge and
# runs none, which a prefix on `gh pr merge` cannot do.
OVERRIDE_HELP = (
    "Deliberate override, and it shows: put `export SKIP_REVIEW_GATE=1;` in "
    "front of the whole command.\n"
    "If the command only mentions a merge and runs none, that works too, or "
    "break the text, e.g. grep 'gh pr [m]erge'.\n"
)


def main() -> None:
    # check-pr takes a PR number on argv and never reads stdin. The mode is
    # matched on its own, before the argument count: falling through to the hook
    # path on a missing number reads an empty stdin and exits 0, so a broken
    # invocation would look like a pass.
    if len(sys.argv) > 1 and sys.argv[1] == "check-pr":
        if len(sys.argv) < 3:
            print("usage: require-code-review.py check-pr <pr-number>",
                  file=sys.stderr)
            sys.exit(1)
        sys.exit(check_pr(sys.argv[2]))

    raw = sys.stdin.read()
    try:
        event = json.loads(raw)
    except Exception:
        sys.exit(0)

    if event.get("tool_name") != "Bash":
        sys.exit(0)
    cmd = (event.get("tool_input") or {}).get("command", "")

    if not DETECT.search(_join_lines(cmd)):
        sys.exit(0)
    # The event's cwd is where the Bash tool's shell stands now. An earlier call
    # may have cd'd it away from the folder this process was started in.
    start = event.get("cwd") or os.getcwd()
    # Every merge in the command is judged, each against its own target. The
    # first one that fails blocks the whole command, because the command runs
    # as a whole or not at all.
    hook_skip = os.environ.get("SKIP_REVIEW_GATE") == "1"
    for target in merge_targets(cmd, start, hook_skip):
        check_merge(target)
    sys.exit(0)


def check_merge(target: dict) -> None:
    """Both gates for one `gh pr merge`. Returns when it may go ahead."""
    if target["skip"]:
        # Said out loud, because an override nobody sees is an override nobody
        # reconsiders. Until 2026-09-17 the text SKIP_REVIEW_GATE=1 anywhere in
        # the command was enough, so a --body or a trailing comment holding those
        # words switched the gate off without the shell ever setting anything.
        print("review gate skipped: SKIP_REVIEW_GATE=1 is set for the merge of "
              "PR %s" % target["pr"], file=sys.stderr)
        return

    # --- Gate 0: the target has to be readable ------------------------------
    # Added 2026-09-17. `cd "$DIR" && gh pr merge 24` names a PR in a repo the
    # hook cannot see from the text. It must not fall back to the session's
    # repo: that is the defect this gate exists for, and it fails in both
    # directions. It also must not pass the way a failed lookup does below. A
    # failed lookup is a network blip, it is transient, and nothing the caller
    # types will fix it. An unreadable target is permanent for that command and
    # costs one literal to fix. A gate that waves through what it cannot see is
    # a rubber stamp, so this one blocks, says what it could not read, and says
    # what to type.
    if target["unreadable"]:
        deny(
            f"BLOCKED: this command runs `gh pr merge` and the review check "
            f"cannot tell which PR in which repo it means: "
            f"{target['unreadable']}.\n\n"
            f"Looking up a guess would check the wrong PR, so write the merge "
            f"with literal values, one command per PR:\n"
            f"  gh pr merge {target['pr'] if (target['pr'] or '').isdigit() else '<number>'}"
            f" -R owner/repo ...\n\n" + OVERRIDE_HELP
        )

    pr = target["pr"]
    label = describe(target)

    # --- Gate 1: every check must be passing -------------------------------
    # Added 2026-08-04. The review gate below is not enough on its own: a PR
    # can be reviewed and still be red, or still have a check pending that
    # nobody waited for. "100% green" means zero failing AND zero pending, not
    # "green apart from the one we know about".
    #
    # This runs BEFORE the triviality check on purpose. A one-line change that
    # turns CI red is exactly the merge worth stopping, and skipping the gate
    # for small diffs would let the most common red slip through.
    checks = gh("checks", target, "--json", "name,state",
                "--jq", '.[] | "\\(.state) \\(.name)"')
    if checks.strip():
        bad = []
        for line in checks.strip().splitlines():
            state, _, name = line.partition(" ")
            if state.upper() not in ("SUCCESS", "SKIPPED", "NEUTRAL"):
                bad.append(f"  {state.lower():<12} {name}")
        if bad:
            deny(
                f"BLOCKED: {label} is not 100% green.\n\n"
                + "\n".join(bad)
                + "\n\nA pending check is not a passing check: wait for it "
                "rather than merging past it.\n"
                f"Run `gh pr checks {pr} --watch` in its own Bash call, "
                "then run the merge in the next call.\n\n" + OVERRIDE_HELP
            )

    # --- Gate 2: a code review must have run -------------------------------
    verdict, code_lines, detail = review_status(target)
    if verdict == "ok":
        return
    if verdict == "unknown":
        # A broken lookup is a network blip, and the hook must not wedge on one.
        print(f"review gate warning: {label} could not be checked, so whether it "
              f"was reviewed is unknown ({detail}). The merge goes ahead here. CI "
              f"fails closed on the same answer.", file=sys.stderr)
        return

    deny(
        refusal(label, code_lines, detail)
        + "\nDo one of:\n"
        "  1. Run an independent code-review, have the Reviewer app post the "
        "PASS at the current head, then merge.\n"
        "  2. " + OVERRIDE_HELP
    )

if __name__ == "__main__":
    import hook_io; hook_io.run(main)
