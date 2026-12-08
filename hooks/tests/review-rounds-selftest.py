#!/usr/bin/env python3
"""Self-test for tools/review_rounds.py (PR round counting and split ticket Parent PR)."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import review_rounds

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
data = json.load(open(os.environ["FAKE_GH_DATA"]))
if args[:1] == ["api"]:
    path = next((a for a in args if a.startswith("repos/")), None)
    if path not in data:
        sys.stderr.write("not found: %s\n" % path)
        sys.exit(1)
    val = data[path]
    print(json.dumps(val if "--slurp" in args else val[0]))
    sys.exit(0)
if args[:2] == ["issue", "view"]:
    key = "issue:" + args[2]
    if key not in data:
        sys.stderr.write("issue not found: %s\n" % args[2])
        sys.exit(1)
    print(json.dumps(data[key]))
    sys.exit(0)
sys.stderr.write("unexpected gh args: %r\n" % (args,))
sys.exit(2)
'''


def rev(body, state="COMMENTED", submitted_at="2026-12-07T10:00:00Z"):
    return {"state": state, "body": body, "submitted_at": submitted_at}


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    # 1. Pure count_non_pass_rounds edge cases
    check("empty reviews -> 0", review_rounds.count_non_pass_rounds([]) == 0)
    check("3 BLOCK reviews -> 3",
          review_rounds.count_non_pass_rounds([
              rev("BLOCK 2\nDetails"), rev("BLOCK 1"), rev("REVIEW 0\nOwner call"),
          ]) == 3)
    check("4 BLOCK/REVIEW reviews -> 4",
          review_rounds.count_non_pass_rounds([
              rev("BLOCK 3"), rev("BLOCK 2"), rev("REVIEW 0"), rev("BLOCK 1"),
          ]) == 4)
    check("4 BLOCK plus split PASS -> 4",
          review_rounds.count_non_pass_rounds([
              rev("BLOCK 3"), rev("BLOCK 2"), rev("BLOCK 2"), rev("BLOCK 1"), rev("PASS\nLooks good"),
          ]) == 4)
    check("PENDING, plain prose, BLOCKED, REVIEWING, PASS ignored",
          review_rounds.count_non_pass_rounds([
              rev("BLOCK 1", state="PENDING", submitted_at=None),
              rev("BLOCK 1", state="COMMENTED", submitted_at=None),
              rev("PASS"),
              rev("Looks good, no BLOCK 1"),
              rev("BLOCKED by #10"),
              rev("REVIEWING tomorrow"),
              rev("BLOCK 1", state="DISMISSED"),
              rev("REVIEW\nQuestion"),
          ]) == 2)

    # 2. Pure parse_parent_pr cases
    check("Parent PR: #569 -> 569",
          review_rounds.parse_parent_pr("Follow-up after split.\nParent PR: #569\n") == 569)
    check("Parent PR URL matching repo -> 569",
          review_rounds.parse_parent_pr(
              "Parent PR: https://github.com/o/r/pull/569\n", repo="o/r"
          ) == 569)
    check("Parent PR URL foreign repo skipped",
          review_rounds.parse_parent_pr(
              "Parent PR: https://github.com/other/repo/pull/569\n", repo="o/r"
          ) is None)
    check("Unrelated PR mention in body ignored",
          review_rounds.parse_parent_pr("## Problem\nSee PR #569 for background.\n") is None)

    # 3. End-to-end resolve_round_count via fake gh (paginated + errors)
    with tempfile.TemporaryDirectory() as tmp:
        gh_bin = Path(tmp) / "gh"
        gh_bin.write_text(FAKE_GH, encoding="utf-8")
        gh_bin.chmod(0o755)
        data_file = Path(tmp) / "data.json"
        data_file.write_text(json.dumps({
            "repos/o/r/pulls/43/reviews": [[rev("BLOCK 2"), rev("BLOCK 1")], [rev("REVIEW 0"), rev("PASS")]],
            "repos/o/r/pulls/44/reviews": [[rev("BLOCK 3"), rev("BLOCK 2")], [rev("BLOCK 1"), rev("BLOCK 1")]],
            "repos/o/r/pulls/569/reviews": [[rev("BLOCK 5"), rev("BLOCK 2"), rev("BLOCK 1"), rev("BLOCK 1"), rev("PASS")]],
            "issue:600": {"body": "## ELI5\nFollow-up.\n\nParent PR: #569\n"},
            "issue:601": {"body": "## ELI5\nFresh ticket.\n"},
        }), encoding="utf-8")
        old_path = os.environ.get("PATH", "")
        old_data = os.environ.get("FAKE_GH_DATA")
        os.environ["PATH"] = tmp + os.pathsep + old_path
        os.environ["FAKE_GH_DATA"] = str(data_file)
        try:
            r43 = review_rounds.resolve_round_count("o/r", pr=43)
            check("PR 43 -> 3 rounds", r43 == {"pr": 43, "parent_pr": None, "rounds": 3}, r43)
            r44 = review_rounds.resolve_round_count("o/r", pr=44)
            check("PR 44 -> 4 rounds", r44 == {"pr": 44, "parent_pr": None, "rounds": 4}, r44)
            t600 = review_rounds.resolve_round_count("o/r", ticket=600)
            check("ticket 600 inherits PR 569 (4 rounds)",
                  t600 == {"pr": 569, "parent_pr": 569, "rounds": 4}, t600)
            t601 = review_rounds.resolve_round_count("o/r", ticket=601)
            check("ticket 601 without Parent PR -> 0",
                  t601 == {"pr": None, "parent_pr": None, "rounds": 0}, t601)
            err_hit = False
            try:
                review_rounds.resolve_round_count("o/r", pr=999)
            except review_rounds.RoundLookupError:
                err_hit = True
            check("missing PR raises RoundLookupError (fail closed)", err_hit)
        finally:
            os.environ["PATH"] = old_path
            if old_data is None:
                os.environ.pop("FAKE_GH_DATA", None)
            else:
                os.environ["FAKE_GH_DATA"] = old_data

    for line in failures:
        print("FAIL " + line)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
