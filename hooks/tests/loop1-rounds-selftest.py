#!/usr/bin/env python3
"""In-process self-test for tools/loop1_rounds.py (Loop 1 tiered round caps)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import loop1_rounds  # noqa: E402
from review_verdict import REVIEWER_LOGIN  # noqa: E402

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
    if "--paginate" in args and "--slurp" in args:
        print(json.dumps(val))
    else:
        print(json.dumps(val))
    sys.exit(0)
sys.stderr.write("unexpected gh args: %r\n" % (args,))
sys.exit(2)
'''


def cmt(cid, body, login=REVIEWER_LOGIN):
    return {"id": cid, "body": body, "user": {"login": login}}


def lbls(*names):
    return [{"name": n} for n in names]


LANG_OK = "## Language\n\nNo code.\n"
THREE_LINES = "Language: Go.\nDecided by: question 3, Install.\nEvidence: one file to install.\n"
FENCE = "```"
# Each issue body, and whether it has a language part: a `## Language` heading with text below it.
LANGUAGE_BODIES = {
    "three lines": ("## ELI5\nx\n\n## Language\n\n%s\n## Files\ny\n" % THREE_LINES, True),
    "three lines in a code block": ("## Language\n\n%s\n%s%s\n" % (FENCE, THREE_LINES, FENCE), True),
    "bold labels": ("## Language\n**Language:** Go.\n", True),
    "existing code": ("## Language\nStays in Python, because it changes existing code.\n", True),
    "no code": (LANG_OK, True),
    "form heading": ("### Problem\nx\n\n### Language\n\nNo code.\n", True),
    "CRLF line ends": ("## Problem\r\nx\r\n## Language\r\nNo code.\r\n", True),
    "comment mark in inline code above": ("Strip `<!--` first.\n" + LANG_OK, True),
    "real part after a code block": ("%s\n## Language\n%s\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a list block": ("- %s\n  x\n  %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a star list block": ("* %s\n  x\n  %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a plus list block": ("+ %s\n  x\n  %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a numbered list block": ("1. %s\n   x\n   %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a 2. list block": ("2. %s\n   x\n   %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a paren list block": ("2) %s\n   x\n   %s\n\n%s" % (FENCE, FENCE, LANG_OK), True),
    "real part below a list tilde block": ("- ~~~md\n  x\n  ~~~\n\n%s" % LANG_OK, True),
    "heading with a colon": ("## Language:\nNo code.\n", True),
    "form heading with a colon": ("### Language:\nNo code.\n", True),
    "heading in bold": ("## **Language**\nNo code.\n", True),
    "heading in bold with colon": ("## **Language:**\nNo code.\n", True),
    "heading in bold then colon": ("## **Language**:\nNo code.\n", True),
    "list block inside language part": ("## Language\n- %s\n  Language: Go.\n  %s\n" % (FENCE, FENCE), True),
    "part below a comment": ("<!-- a hint -->\n" + LANG_OK, True),
    "no body": (None, False),
    "no heading": ("## Problem\nLanguage: Go.\n", False),
    "other heading": ("## Language server\nIt is slow.\n", False),
    "other heading in bold": ("## **Language server**\nIt is slow.\n", False),
    "other heading with colon": ("## Language: server\nIt is slow.\n", False),
    "empty part": ("## Language\n\n## Files\ny\n", False),
    "empty part at the end": ("## Language\n", False),
    "empty form field": ("### Language\n\n_No response_\n\n### Files\ny\n", False),
    "only a comment in the part": ("## Language\n<!-- say why -->\n## Files\ny\n", False),
    "only an empty code block in the part": ("## Language\n%s\n%s\n## Files\ny\n" % (FENCE, FENCE), False),
    "only an empty list block in the part": ("## Language\n- %s\n  %s\n## Files\ny\n" % (FENCE, FENCE), False),
    "heading only in a code block": ("## Design\n%s\n%s%s\n" % (FENCE, LANG_OK, FENCE), False),
    "heading only in a list block": ("- %s\n  %s  %s\n" % (FENCE, LANG_OK, FENCE), False),
    "heading only in a numbered list block": ("2. %s\n   %s   %s\n" % (FENCE, LANG_OK, FENCE), False),
    "heading only in a tilde block": ("~~~~md\n%s\n~~~\n%s~~~~\n" % (FENCE, LANG_OK), False),
    "heading only in an indented code block": ("1. e.g.\n\n    %s\n    %s    x\n    %s\n" % (FENCE, LANG_OK, FENCE), False),
    "heading only in a comment": ("<!--\n%s-->\n" % LANG_OK, False),
    "heading only in an open comment": ("<!--\n%s" % LANG_OK, False),
}


def check_language(check):
    """check_dispatch refuses a plan with no language part, and only after the PASS and the caps."""
    old_api = loop1_rounds.api

    def dispatch(body, comments):
        issue = {"labels": [], "body": body}
        loop1_rounds.api = lambda path, paginate=False: [comments] if paginate else issue
        try:
            return run_cli(["check-dispatch", "o/r", "1"])
        finally:
            loop1_rounds.api = old_api

    for name, (body, has_part) in LANGUAGE_BODIES.items():
        rc, out, err = dispatch(body, [])
        if has_part:
            check("language: %s -> allow" % name, rc == 0, out + err)
        else:
            check("language: %s -> exit 2, names the skill" % name, rc == 2 and "language-fit" in out, out + err)
    start = time.monotonic()
    rc, out, err = dispatch("## a%sb\n%s" % (" " * 20000, LANG_OK), [])
    took = time.monotonic() - start
    check("language: a heading with many inner spaces is read fast", rc == 0 and took < 1, "%.1f s" % took)
    rc, out, err = dispatch("## Language ##\nNo code.\n", [])
    check("language: a heading with closing marks -> allow", rc == 0, out + err)
    rc, out, err = dispatch("## Problem\nx\n", [cmt(1, "BLOCK 1"), cmt(2, "PASS")])
    check("language: a PASS needs no language part", rc == 0 and "already passed" in out, out + err)
    rc, out, err = dispatch("## Problem\nx\n", [cmt(1, "PASS"), cmt(2, "BLOCK 1")])
    check("language: a BLOCK after a PASS needs it", rc == 2 and "language-fit" in out, out + err)
    at_cap = [cmt(n, "BLOCK %d" % (5 - n)) for n in range(1, 5)]
    rc, out, err = dispatch(LANG_OK, at_cap)
    check("language: the part does not lift the round cap", rc == 2 and "4/4" in out, out + err)
    rc, out, err = dispatch("## Problem\nx\n", at_cap)
    check("language: the round cap is named first", rc == 2 and "4/4" in out and "language-fit" not in out, out + err)


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = loop1_rounds.main(argv)
    return rc, out.getvalue(), err.getvalue()


def main():
    failures = []

    def check(name, cond, detail=""):
        print("%s %s" % ("PASS" if cond else "FAIL", name))
        if not cond:
            failures.append("%s: %s" % (name, detail))

    ev = loop1_rounds.evaluate_dispatch

    # 1. Routine tier: cap at 2
    check("routine 1 round -> allow", ev(lbls("loop1:routine"), [cmt(1, "BLOCK 2")])["exit_code"] == 0)
    r = ev(lbls("loop1:routine"), [cmt(1, "BLOCK 2"), cmt(2, "BLOCK 1")])
    check("routine 2 rounds -> block (cap 2)", r["exit_code"] == 2 and r["tier"] == "routine" and r["cap"] == 2, r)

    # 2. Complex tier (default): cap at 4
    falling_3 = [cmt(1, "BLOCK 4"), cmt(2, "BLOCK 3"), cmt(3, "BLOCK 2")]
    check("complex 3 falling rounds -> allow", ev([], falling_3)["exit_code"] == 0)
    r = ev([], falling_3 + [cmt(4, "BLOCK 1")])
    check("complex 4 rounds -> block (cap 4)", r["exit_code"] == 2 and r["tier"] == "complex" and r["cap"] == 4, r)

    # 3. Non-falling streak at 3
    streak_3 = [cmt(1, "BLOCK 2"), cmt(2, "BLOCK 2"), cmt(3, "BLOCK 2")]
    r = ev([], streak_3)
    check("3-round non-falling streak -> block", r["exit_code"] == 2 and r["streak_hit"] and not r["cap_hit"], r)

    # 4. Pivot resets streak only (not cap)
    pivoted = streak_3 + [cmt(4, "  LOOP1_PIVOT  \nChanged approach")]
    check("LOOP1_PIVOT resets streak below cap -> allow", ev([], pivoted)["exit_code"] == 0)
    r = ev([], pivoted + [cmt(5, "BLOCK 1")])
    check("4th round after pivot hits cap -> block", r["exit_code"] == 2 and r["cap_hit"] and not r["streak_hit"], r)

    # 5. Pivot at cap still exits 2
    at_cap = falling_3 + [cmt(4, "BLOCK 1"), cmt(5, "LOOP1_PIVOT")]
    check("LOOP1_PIVOT at cap still exits 2", ev([], at_cap)["exit_code"] == 2)

    # 6. Quoted / inline markers ignored
    quoted = streak_3 + [
        cmt(4, "> LOOP1_PIVOT", login="someone"),
        cmt(5, "Please post LOOP1_PIVOT or LOOP1_OWNER_RESOLVED", login="someone"),
    ]
    check("quoted/inline LOOP1_PIVOT ignored", ev([], quoted)["exit_code"] == 2)
    quoted_cap = falling_3 + [cmt(4, "BLOCK 1"), cmt(5, "> LOOP1_OWNER_RESOLVED", login="someone")]
    check("quoted LOOP1_OWNER_RESOLVED ignored", ev([], quoted_cap)["exit_code"] == 2)

    # 7. Empty and None comment bodies
    empty_cmts = [cmt(1, ""), cmt(2, None), cmt(3, "\n\n"), cmt(4, "BLOCK 1")]
    check("empty/None bodies handled safely", ev([], empty_cmts)["rounds"] == 1)

    # 8. Owner-resolved allows 1 verification round (even when BOTH streak and cap hit) and re-blocks on new BLOCK
    both_hit = [cmt(1, "BLOCK 2"), cmt(2, "BLOCK 2"), cmt(3, "BLOCK 2"), cmt(4, "BLOCK 2")]
    r = ev([], both_hit + [cmt(5, "LOOP1_OWNER_RESOLVED\nOwner approved", login="owner")])
    check("owner-resolved wins when both streak and cap hit", r["exit_code"] == 0 and r["owner_resolved"], r)
    r2 = ev([], both_hit + [cmt(5, "LOOP1_OWNER_RESOLVED", login="owner"), cmt(6, "REVIEW 1")])
    check("re-blocks if another REVIEW/BLOCK lands after owner-resolved", r2["exit_code"] == 2, r2)

    # 9. Non-reviewer comments ignored
    non_rev = [cmt(1, "BLOCK 5", login="someone-else"), cmt(2, "REVIEW 2", login="bot"), cmt(3, "BLOCK 1")]
    check("non-reviewer BLOCK/REVIEW ignored", ev(lbls("loop1:routine"), non_rev)["rounds"] == 1)

    # 10. PASS past cap remains valid
    pass_past_cap = both_hit + [cmt(5, "PASS\nLooks good")]
    check("PASS past cap remains valid (exit 0)", ev([], pass_past_cap)["exit_code"] == 0)

    # 11. Out-of-order comment IDs sorted deterministically
    shuffled = [cmt(30, "BLOCK 2"), cmt(10, "BLOCK 3"), cmt(25, "LOOP1_PIVOT", login="owner"), cmt(20, "BLOCK 2")]
    # Ordered by id: 10(3), 20(2), 25(PIVOT), 30(2) -> streak after pivot is [2] -> no streak, 3 rounds < 4 -> allow
    check("out-of-order IDs sorted deterministically", ev([], shuffled)["exit_code"] == 0)
    # Without pivot, 10(2), 20(2), 30(2) shuffled -> streak detected -> block
    shuffled_streak = [cmt(30, "BLOCK 2"), cmt(10, "BLOCK 2"), cmt(20, "BLOCK 2")]
    check("out-of-order IDs detect streak", ev([], shuffled_streak)["exit_code"] == 2)

    check_language(check)

    # 12. End-to-end CLI with two-page paginated comments + API failure (fail closed)
    with tempfile.TemporaryDirectory() as tmp:
        gh_bin = Path(tmp) / "gh"
        gh_bin.write_text(FAKE_GH, encoding="utf-8")
        gh_bin.chmod(0o755)
        data_file = Path(tmp) / "data.json"
        data_file.write_text(json.dumps({
            "repos/o/r/issues/10": {"labels": lbls("loop1:routine")},
            "repos/o/r/issues/10/comments": [
                [cmt(1, "BLOCK 2"), cmt(2, "Note", login="user")],
                [cmt(3, "BLOCK 1")],
            ],
            "repos/o/r/issues/11": {"labels": [], "body": LANG_OK},
            "repos/o/r/issues/11/comments": [
                [cmt(1, "BLOCK 3"), cmt(2, "BLOCK 2")],
                [cmt(3, "BLOCK 1")],
            ],
        }), encoding="utf-8")
        old_path = os.environ.get("PATH", "")
        old_data = os.environ.get("FAKE_GH_DATA")
        os.environ["PATH"] = tmp + os.pathsep + old_path
        os.environ["FAKE_GH_DATA"] = str(data_file)
        try:
            rc, out, _ = run_cli(["check-dispatch", "o/r", "10"])
            check("two-page paginated routine cap -> exit 2", rc == 2 and "2/2" in out, out)
            rc, out, _ = run_cli(["check-dispatch", "o/r", "11"])
            check("two-page paginated complex below cap -> exit 0", rc == 0 and "3/4" in out, out)
            rc, _, err = run_cli(["check-dispatch", "o/r", "999"])
            check("API failure fails closed (exit 2)", rc == 2 and "fail closed" in err, err)
            rc, _, _ = run_cli(["check-dispatch", "badrepo", "10"])
            check("bad args -> exit 2", rc == 2)
        finally:
            os.environ["PATH"] = old_path
            if old_data is None:
                os.environ.pop("FAKE_GH_DATA", None)
            else:
                os.environ["FAKE_GH_DATA"] = old_data

    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
