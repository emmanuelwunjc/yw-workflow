#!/usr/bin/env python3
"""Keep the review reports of a listed repo in a local folder (#886).

The table is in the user setting file only, `~/.handrail.toml` or `.json`:

    [local_review]
    "acme-org/lantern-kiln" = "~/review-reports/lantern-kiln"

For a listed repo, nothing about a review goes to GitHub, and the usual merge
commands refuse. An entry can only make a check stricter.

    named <owner/repo>      merge side. 0 listed, 2 the setting cannot be read,
                            1 every other case.
    listed <owner/repo>...  post side. 0 and prints the folder, 2 the setting is
                            damaged or cannot be read, 1 none is listed.

With exit 1, `named` and `listed` also print `not listed`. A caller goes on only
with both, because Python exits 1 too when this file cannot load.
    write <owner/repo> --sha <full id> --ticket <ticket>
          --verdict <PASS or "BLOCK ..."> --file <body>
                            one report. It never replaces an earlier one.

The hooks import the merge refusal, the repo name lookup and the agy choice.
Those never raise. Test: python3 hooks/tests/local-report-selftest.py
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "hooks"))
import handrail_config  # noqa: E402  (the TOML reader, also for Python < 3.11)

TABLE = "local_review"
REPO_NAME = re.compile(r"[\w.-]+/[\w.-]+")
PR_URL = re.compile(r"^https?://[^/\s]+/([\w.-]+/[\w.-]+)/pull/(\d+)")
# Every `gh pr merge`: a number, a URL, a branch name or no argument.
# A flag's value is one shell word, read the way the review hook reads it.
_WORD = r"""(?:"(?:\\.|[^"\\])*"|\$'(?:\\.|[^'\\])*'|'[^']*'|\\.|(?!\$')[^\s;|&"'\\])+"""
_FLAGS = r"""(?:-[\w-]+(?:(?:=|(?=["']))%s)?[ \t]+(?:(?![-#<>()])%s[ \t]+)?)*""" % (_WORD, _WORD)
ANY_MERGE = re.compile(r"\bgh\s+" + _FLAGS + r"pr\s+merge(?![\w-])")
REFUSAL = "BLOCKED: %s is merged only with its own tool."
UNREADABLE = "BLOCKED: the local_review setting in %s cannot be read. Repair the file."


class Refused(Exception):
    pass


# --- The setting ------------------------------------------------------------

def _folder(value):
    """The folder a table value names, or None when the value is not allowed."""
    if not isinstance(value, str):
        return None
    if value.startswith("~/"):
        return Path.home() / value[2:]
    return Path(value) if os.path.isabs(value) else None


def load_setting(table):
    """(path, data, names_table) of the user setting file that holds `table`.

    data is None when there is no file (path is then None) or the file at path
    cannot be used. names_table is then True when the file must be read for
    `table` to be known: it cannot be opened, the second file holds the table,
    or the broken file names it. hooks/no-write-repos.py reads through this too.
    """
    found = {}
    for name in handrail_config.BASENAMES:
        path = Path.home() / name
        try:
            found[path] = path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return path, None, True
    if not found:
        return None, None, False
    path, raw = next(iter(found.items()))  # the TOML file wins, as for every rule
    for extra, text in list(found.items())[1:]:
        if table.encode() in text:
            return extra, None, True
    try:
        text = raw.decode("utf-8")
        data = json.loads(text) if path.suffix == ".json" else handrail_config.parse_toml(text)
    except Exception:
        data = None
    if not isinstance(data, dict):
        return path, None, table.encode() in raw
    return path, data, False


def read_setting():
    """(entries, unreadable, damaged).

    entries maps a lower-case repo name to its folder, or None for a bad value.
    unreadable names the file whose table cannot be read, or is None. damaged is
    True when anything about the setting is wrong.
    """
    path, data, names_table = load_setting(TABLE)
    if data is None:
        return ({}, path, True) if names_table else ({}, None, False)
    table = data.get(TABLE, {})
    if not isinstance(table, dict):
        return {}, path, True
    entries = {str(k).lower(): _folder(v) for k, v in table.items()}
    damaged = any(not REPO_NAME.fullmatch(k) or v is None for k, v in entries.items())
    return entries, None, damaged


def slug(text: str) -> str:
    """owner/repo from a repo URL, a git remote, or owner/repo itself."""
    parts = re.split(r"[/:]", re.sub(r"(\.git)?/*$", "", text.strip()))
    return "/".join(parts[-2:]) if len(parts) > 1 else ""


def listed(names):
    """(exit code, folder) of the `listed` command."""
    entries, unreadable, damaged = read_setting()
    if unreadable:
        return 2, None
    for name in names:
        folder = entries.get(slug(name).lower())
        if folder:
            return 0, folder
    return (2 if damaged else 1), None


def named(name: str):
    """(exit code, message) of the `named` command."""
    entries, unreadable, _ = read_setting()
    if unreadable:
        return 2, UNREADABLE % unreadable
    if slug(name).lower() in entries:
        return 0, REFUSAL % slug(name)
    return 1, ""


def origin_listed(top: str) -> bool:
    """True when `listed` for the origin remote of the repo at top exits 0."""
    code, url = run(["git", "remote", "get-url", "origin"], {"cwd": top, "env": {}})
    return code == 0 and listed([url])[0] == 0


def rule_enabled(hc, policy, rule, default=True, payload=None):
    """True when agy runs the guard of this rule.

    The review guard also runs with its rule off while a repo is listed, for the
    listed-repo check only: `payload["listed_only"]` tells the hook.
    """
    if policy is not None:
        on = policy.enabled(rule)
    else:
        on = hc.DEFAULTS.get(rule, default) if hc is not None else default
    if on or rule != "require_review" or payload is None:
        return on
    entries, unreadable, _ = read_setting()
    if not (entries or unreadable):
        return False
    payload["listed_only"] = True
    return True


# --- Which repo a merge is for ----------------------------------------------

def run(argv: list, target: dict, timeout: int = 25):
    """(exit code, stdout) of argv in the merge's own directory and environment.
    (None, "") when it cannot run or passes the time limit: it gave no answer,
    so no caller can take this for a refusal."""
    try:
        out = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                             cwd=target["cwd"], env=dict(os.environ, **target["env"], PYTHONUTF8="1"))
        return out.returncode, out.stdout.strip()
    except Exception:
        return None, ""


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
    for name in (target["repo"], target["env"].get("GH_REPO"), os.environ.get("GH_REPO")):
        if name and slug(name):
            return slug(name), pr
    for argv in (["gh", "pr", "view", pr, "--json", "url", "--jq", ".url"],
                 ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
                 ["git", "remote", "get-url", "origin"]):
        code, out = run(argv, target)
        m = PR_URL.match(out)
        if code == 0 and slug(m.group(1) if m else out):
            return slug(m.group(1) if m else out), pr
    return None, None


def _repo_names(target: dict, start: str):
    """Each repo name this merge can be for, the cheapest first.

    A URL, -R or GH_REPO names it, and `gh pr view` adds the name GitHub has
    (the base repo of a fork, the new name after a rename). With neither, the
    folder answers. A folder that the command hides is read as `start`.
    """
    sel = target["pr"] or ""
    if re.search(r"[$`]", sel):
        sel = ""
    url = PR_URL.match(sel)
    given = url.group(1) if url else next(
        (slug(v) for v in (target["repo"], target["env"].get("GH_REPO"), os.environ.get("GH_REPO"))
         if v and slug(v)), "")
    if not REPO_NAME.fullmatch(given):
        given = ""
    else:
        yield given
    where = dict(target, cwd=target["cwd"] or start)
    repo_flag = ["-R", target["repo"]] if given and target["repo"] else []
    code, out = run(["gh", "pr", "view", *([sel] if sel else []), *repo_flag,
                     "--json", "url", "--jq", ".url"], where)
    viewed = PR_URL.match(out) if code == 0 else None
    if viewed:
        yield viewed.group(1)
    if given or (viewed and target["cwd"]):
        return
    for argv in (["git", "remote", "get-url", "origin"],
                 ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]):
        code, out = run(argv, where)
        if code == 0:
            yield slug(out)


def merge_refusal(cmd: str, start: str, walk):
    """The message that refuses this command, or None. `walk` is the hook's
    walk_targets, which follows a literal `cd`, -R and GH_REPO."""
    text = cmd.replace("\\\n", " ")
    # -R or --repo between `pr` and `merge` is read as if it stood before `pr`.
    text = re.sub(r"""\bpr\s+((?:(?:-R|--repo)(?:=|\s*)["']?[\w./:-]+["']?\s+)+)merge\b""",
                  r"\1pr merge", text)
    merges = len(ANY_MERGE.findall(text))
    if not merges:
        return None
    entries, unreadable, _ = read_setting()
    if unreadable:
        return UNREADABLE % unreadable
    if not entries:
        return None
    try:
        try:
            targets = walk(text, start, detect=ANY_MERGE)
        except ValueError:  # unbalanced quotes
            targets = []
        if len(targets) < merges:  # a merge the words do not show: ask the session folder
            targets.append({"pr": None, "repo": None, "env": {}, "cwd": start})
        for target in targets:
            for name in _repo_names(target, start):
                if name.lower() in entries:
                    return REFUSAL % name
    except Exception as exc:
        return "BLOCKED: the local_review check failed (%s), so no merge is allowed." % type(exc).__name__
    return None


# --- The report -------------------------------------------------------------

def write(repo: str, sha: str, ticket: str, verdict: str, body_file: str) -> Path:
    """Write one report and return its path. Refused or OSError on failure."""
    code, folder = listed([repo])
    if code:
        raise Refused("%s has no readable local_review entry" % repo)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise Refused("--sha needs the full commit ID")
    if not (verdict == "PASS" or verdict.startswith("BLOCK")) or verdict.splitlines() != [verdict]:
        raise Refused('--verdict is PASS or starts with BLOCK, on one line')
    if not ticket.strip() or len(ticket.splitlines()) != 1:
        raise Refused("--ticket needs one line of text")
    try:
        body = Path(body_file).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Refused("the body file is not UTF-8") from None
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines[0].strip():
        raise Refused("the body starts with an empty line")
    if re.match(r" {0,3}#{1,6}(\s|$)", lines[0]) or re.match(r" {0,3}(=+|-+)\s*$", "".join(lines[1:2])):
        raise Refused("the body starts with a heading")
    report = "\n".join([verdict, sha, ticket.strip(), *lines]).rstrip("\n") + "\n"
    try:  # before the file is made, so that a refusal leaves no empty report
        report.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused("--ticket or --verdict is not UTF-8") from None
    folder.mkdir(parents=True, exist_ok=True)
    own = re.compile(r"%s(?:-(\d+))?\.txt" % sha)
    while True:
        numbers = [int(m.group(1) or 1) for m in map(own.fullmatch, os.listdir(folder)) if m]
        path = folder / ("%s%s.txt" % (sha, "-%d" % (max(numbers) + 1) if numbers else ""))
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:
                f.write(report)
            return path
        except FileExistsError:
            continue  # another writer took this number


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="local_review.py")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("named").add_argument("repo")
    sub.add_parser("listed").add_argument("repos", nargs="+")
    w = sub.add_parser("write")
    w.add_argument("repo")
    for flag in ("--sha", "--ticket", "--verdict", "--file"):
        w.add_argument(flag, required=True)
    args = parser.parse_args(argv)
    if args.command == "named":
        code, message = named(args.repo)
        if message:
            print(message, file=sys.stderr)
        if code == 1:
            print("not listed")
        return code
    if args.command == "listed":
        code, folder = listed(args.repos)
        if code == 0:
            print(folder)
        elif code == 2:
            print("the local_review setting is damaged or cannot be read", file=sys.stderr)
        else:
            print("not listed")
        return code
    try:
        print(write(args.repo, args.sha, args.ticket, args.verdict, args.file))
    except (Refused, OSError) as exc:
        print("no report written: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
