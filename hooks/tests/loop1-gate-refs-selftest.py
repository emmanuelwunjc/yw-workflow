#!/usr/bin/env python3
"""Self-test for the closing references that the Loop 1 gate accepts (#1089).

The gate reads the text that GitHub shows, needs one closing reference in the repo of
the pull request, and accepts only an open ticket. Each body case runs through pr_gate()
and through `check-pr`. A fake gh answers from a dict (a missing path fails like an API
error). No network.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inprocess_hook_testkit as tk  # noqa: E402
from review_verdict import REVIEWER_LOGIN as BOT  # noqa: E402

guard = tk.load("loop1_plan_guard", ROOT / "hooks" / "loop1-plan-guard.py")
lv = tk.load("loop1_verdict", ROOT / "tools" / "loop1_verdict.py")
REPO, PR = "o/r", "9"
NO_TICKET, REPAIR = "must close a ticket", "Reopen it or file a new ticket"


def ticket(repo, number, verdict="PASS", **meta):
    path = "repos/%s/issues/%s" % (repo, number)
    note = {"id": 1, "body": verdict, "user": {"login": BOT}, "created_at": "2026-12-01T10:00:00Z"}
    return {path: {"labels": [], **meta}, path + "/comments": [note]}


TICKETS = {
    **ticket(REPO, 5, state="open"),
    **ticket(REPO, 7, state="closed"),
    **ticket(REPO, 8),
    **ticket("other/repo", 5, state="open"),
    **ticket("other/repo", 6, verdict="BLOCK 1", state="open"),
}


def with_gh(fn, data):
    def fake(cmd, **_):
        if cmd[:1] != ["gh"]:
            return None
        path = next((a for a in cmd if a.startswith("repos/")), None)
        if path not in data:
            return subprocess.CompletedProcess(cmd, 1, "", "fake gh: HTTP 404: %s" % path)
        answer = [data[path]] if "--slurp" in cmd else data[path]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(answer), "")

    with tk.patch_run(fake):
        return fn()


class GateRefs(unittest.TestCase):
    def gate(self, body, reason=None, repo=REPO, tickets=TICKETS):
        """pr_gate and check-pr both pass `body` (no reason), or both refuse it for `reason`."""
        why = with_gh(lambda: guard.pr_gate(repo, body, None), tickets)
        pull = "repos/%s/pulls/%s" % (repo, PR)
        data = {**tickets, pull: {"body": body, "changed_files": 1},
                pull + "/files": [{"filename": "a.py", "additions": 40, "deletions": 0}]}
        ci = with_gh(lambda: tk.call(lambda: guard.ci([PR, "-R", repo])), data)
        if reason is None:
            self.assertIsNone(why, body)
            self.assertEqual(ci.returncode, 0, ci.stdout)
        else:
            self.assertIn(reason, why or "passed", body)
            self.assertEqual(ci.returncode, 1, body)
            self.assertIn(reason, ci.stdout, body)

    def test_visible_reference_passes(self):
        self.gate("Closes #5")

    def test_reference_in_a_comment_is_no_reference(self):
        for body in ("<!-- Closes #5 -->", "Text\n\n<!--\nCloses #5\n-->\n", "> <!-- Closes #5 -->",
                     "Refs #5 <!-- Closes #5 --> done", "<!-- Closes #5"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)

    def test_comment_beside_a_visible_reference_passes(self):
        for body in ("<!-- note -->\nCloses #5", "<!-- note --> Closes #5", "Closes #5 <!-- note -->",
                     "<!-- Closes #7 -->\n\nCloses #5", "a --> b\n\nCloses #5"):
            with self.subTest(body=body):
                self.gate(body)

    def test_a_comment_keeps_the_words_beside_it_apart(self):
        for body in ("Closes <!-- --> #5", "Closes<!-- --> #5", "Closes <!-- -->#5", "Closes <!--\n--> #5",
                     "Clo<!-- -->ses #5", "Closes <!-- a --><!-- b --> #5", "Closes <!--> #5",
                     "Closes: <!-- --> o/r#5"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)

    def test_a_comment_that_does_not_end_hides_the_rest(self):
        for body in ("<!-- x --><!-- Closes #5", "<!-- x --> <!-- Closes #5", "<!-- x -->   <!--\nCloses #5",
                     " <!--\n--> <!-- Closes #5", "> <!-- x --> <!-- Closes #5", "- <!-- x --><!-- Closes #5"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)

    def test_a_fence_after_a_comment_hides_its_rows(self):
        for body in ("<!-- note -->```\nCloses #5\n```", "<!-- x -->~~~\nCloses #5\n~~~",
                     "<!--\nx\n-->```\nCloses #5\n```"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)
        self.gate("<!-- note -->```\ncode\n```\nCloses #5")

    def test_a_quoted_or_indented_fence_after_a_comment_hides_its_rows(self):
        for body in ("> <!-- note -->```\n> Closes #5\n> ```", "> <!-- note -->~~~\n> Closes #5\n> ~~~",
                     "> <!--\n> x\n> -->```\n> Closes #5\n> ```", "> <!-- note --> > ```\n> > Closes #5\n> > ```",
                     "    <!-- x -->```\nCloses #5\n```"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)

    def test_a_comment_does_not_change_how_a_fence_or_code_span_reads(self):
        for body in ("> <!-- x --> ```\n> Closes #5\n> ```", "> ```\n> a\n> ```<!-- x -->\n> ```\n> Closes #5\n> ```",
                     "> ``<!-- x -->`\n> Closes #5\n> ```", "    <!-- x -->~~~\nCloses #5",
                     "a \\`<!-- x -->` Closes #5 ``", "en\u2028> <!-- x -->```\n> Closes #5\n> ```"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)
        for body in ("> <!-- x -->```\n> code\n> ```\n\nCloses #5", "    <!-- x -->```\n    code\n    ```\n\nCloses #5",
                     "- item\n\n      ```\n      code\n      ```\n\nCloses #5", "> <!-- x --> text\n> Closes #5",
                     "```foo``` is code\n\nCloses #5", "> ```foo``` is code\n> Closes #5"):
            with self.subTest(body=body):
                self.gate(body)

    def test_a_word_or_number_that_a_comment_splits_is_no_reference(self):
        for body in ("en<!-- -->Closes #5", "en<!--\n-->Closes #5", "en<!-- --><!-- -->Closes #5",
                     "Closes #5<!-- -->0", "Closes #<!-- -->5", "Closes #5<!-- -->_",
                     "Closes o<!-- -->/r#5", "Closes o/r<!-- -->#5", "Closes o/<!-- -->r#5",
                     "Closes https://github.com/o/r/issues/5<!-- -->0"):
            with self.subTest(body=body):
                self.gate(body, NO_TICKET)

    def test_a_split_repo_name_is_no_reference(self):
        for name in ("myrepo", "my_repo"):
            with self.subTest(name=name):
                repo = "o/" + name
                self.gate("Closes o/my<!-- -->repo#5", NO_TICKET, repo, ticket(repo, 5, state="open"))

    def test_a_comment_that_touches_a_whole_reference_passes(self):
        for body in ("<!-- note -->Closes #5", "Closes #5<!-- note -->", "> <!-- note -->Closes #5",
                     "Text (<!-- note -->Closes #5<!-- note -->)", "one<!-- -->word. Closes #5"):
            with self.subTest(body=body):
                self.gate(body)

    def test_reference_to_another_repo_only_is_refused(self):
        for body in ("Closes other/repo#5", "Fixes https://github.com/other/repo/issues/5"):
            with self.subTest(body=body):
                self.gate(body, "must close a ticket in o/r")

    def test_same_repo_in_other_letter_case_passes(self):
        tickets = {**TICKETS, **ticket("O/R", 5, state="open")}
        for body in ("Closes O/R#5", "Closes https://github.com/O/R/issues/5"):
            with self.subTest(body=body):
                self.gate(body, tickets=tickets)

    def test_each_reference_is_checked(self):
        self.gate("Closes #5\nCloses other/repo#5")
        self.gate("Closes #5\nCloses other/repo#6", "BLOCK 1")
        self.gate("Closes #5\nCloses #7", REPAIR)

    def test_unknown_repo_is_refused(self):
        for repo in (None, ""):
            for body in ("Closes #5", "Closes other/repo#5"):
                with self.subTest(repo=repo, body=body):
                    self.assertTrue(with_gh(lambda: guard.pr_gate(repo, body, None), TICKETS))

    def test_ticket_that_is_not_open_is_refused(self):
        self.gate("Closes #7", REPAIR)
        self.gate("Closes #8", REPAIR)


class OpenTicket(unittest.TestCase):
    def verdict(self, **meta):
        data = ticket(REPO, 5, **meta)
        return with_gh(lambda: tk.call(lambda: lv.main(["5", "-R", REPO])), data)

    def test_open_ticket_passes(self):
        self.assertEqual(self.verdict(state="open").returncode, 0)

    def test_any_other_state_is_refused(self):
        for meta in ({}, *({"state": s} for s in ("closed", "", "OPEN ", None, True, 1, ["open"], {"open": 1}))):
            with self.subTest(meta=meta):
                res = self.verdict(**meta)
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(REPAIR, res.stdout)


if __name__ == "__main__":
    unittest.main()
