#!/usr/bin/env python3
"""Offline self-check of "no P3 work under a tracker". Run: python3 test_tracker_p3.py

Every case runs main() against FakeGitHub, which stands in for `gh api`. HOME is
a temporary folder, and starting any process raises, so no case can reach a real
repo or real settings. hooks/tests/goal-tracker-selftest.py runs this file.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = tempfile.mkdtemp()
os.environ.update(HOME=HOME, USERPROFILE=HOME, GH_CONFIG_DIR=HOME, GITHUB_REPOSITORY="o/r")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tracker_p3  # noqa: E402
import tracker_sync  # noqa: E402


def no_process(*args, **kwargs):
    raise AssertionError(f"a test started a process: {args}")


subprocess.run = no_process

GOAL = "ELI5: This page counts the release.\n\nGoal: v2 is out. Due 2026-12-16."
MAP = 'tracker: 1\nlayers:\n  "slice:core": "Layer: Core"\n'


class FakeGitHub:
    """Issues and sub-issue links in memory, answering the calls the scripts make."""

    def __init__(self):
        self.issues, self.subs, self.writes = {}, {}, []
        self.stuck, self.broken = False, set()

    def add(self, number, *labels, parent=None, repo="o/r", title=None, body="", state="open"):
        self.issues[(repo, number)] = {
            "number": number, "id": 9000 + number, "state": state, "body": body,
            "title": title or f"Issue {number}", "labels": list(labels)}
        if parent:
            self.subs.setdefault(("o/r", parent), []).append((repo, number))

    def node(self, key):
        return {**self.issues[key], "repository_url": f"https://api.github.com/repos/{key[0]}",
                "pull_request": False, "subs": len(self.subs.get(key, []))}

    def kids(self, number, repo="o/r"):
        return [n for _, n in self.subs.get((repo, number), [])]

    def __call__(self, *args):
        method = args[args.index("-X") + 1] if "-X" in args else "GET"
        path = next(a for a in args if a.startswith("repos/"))
        fields = dict(a.split("=", 1) for flag, a in zip(args, args[1:]) if flag in ("-f", "-F"))
        parts = path.split("?")[0].split("/")
        repo, rest = f"{parts[1]}/{parts[2]}", parts[3:]
        if method != "GET":
            self.writes.append((method, "/".join(rest), fields))
        if rest == ["issues"] and method == "GET":
            wanted = path.split("labels=")[1].split("&")[0] if "labels=" in path else None
            return "\n".join(json.dumps(self.node(k)) for k, v in self.issues.items()
                             if k[0] == repo and (wanted is None or wanted in v["labels"])
                             and ("state=open" not in path or v["state"] == "open"))
        key = (repo, int(rest[1]))
        if key in self.broken:
            raise RuntimeError("gh: Server Error (HTTP 502)")
        if key not in self.issues:
            raise RuntimeError("gh: Not Found (HTTP 404)")
        if rest[2:] == ["sub_issues"] and method == "GET":
            return "\n".join(json.dumps(self.node(k)) for k in self.subs.get(key, []))
        if rest[2:] == ["sub_issues"]:
            child = next(k for k, v in self.issues.items() if v["id"] == int(fields["sub_issue_id"]))
            for kids in self.subs.values():
                if child in kids:
                    kids.remove(child)
            self.subs.setdefault(key, []).append(child)
        elif rest[2:] == ["sub_issue"] and method == "DELETE":
            if not self.stuck:
                self.subs[key] = [k for k in self.subs[key]
                                  if self.issues[k]["id"] != int(fields["sub_issue_id"])]
        elif method == "PATCH":
            if not self.stuck:
                self.issues[key].update(fields)
        elif method != "GET":
            raise AssertionError(f"unexpected call: {args}")
        return json.dumps(self.node(key))


def tree(body=GOAL):
    """Tracker #1, layer #2 under it, open work #3 under the layer."""
    hub = FakeGitHub()
    hub.add(1, "tracker", title="Goal", body=body)
    hub.add(2, "slice:core", parent=1, title="Layer: Core")
    hub.add(3, "slice:core", "P2", parent=2)
    return hub


def run(hub, *argv, map_text=MAP):
    """main() with gh replaced by hub. Returns (exit code, stdout + stderr)."""
    path = Path(tempfile.mkdtemp()) / "map.yml"
    path.write_text(map_text, encoding="utf-8")
    saved, saved_argv = tracker_sync.gh, sys.argv
    tracker_sync.gh, sys.argv = hub, ["tracker_sync.py", *argv, "--config", str(path)]
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tracker_sync.main()
    except SystemExit as stop:
        code = stop.code
    finally:
        tracker_sync.gh, sys.argv = saved, saved_argv
    return code, out.getvalue()


def test_migrate_refuses_to_add_a_p3_issue_before_any_write():
    hub = tree()
    hub.add(4, "P3", parent=1)
    code, out = run(hub, "--migrate", "--label", "4=slice:core", "--apply")
    assert code == 1 and "#4 was not added" in out and "never holds P3" in out, (code, out)
    assert hub.writes == [] and hub.issues[("o/r", 4)]["labels"] == ["P3"], hub.writes


def test_sync_never_adds_a_p3_issue():
    hub = tree()
    hub.add(4, "slice:core", "p3")  # any case, and no parent
    code, out = run(hub, "--sync", "--apply")
    assert code == 0 and "#4 not added" in out, (code, out)
    assert hub.writes == [] and 4 not in hub.kids(2), hub.writes


def test_an_orphan_layer_that_is_p3_is_not_linked():
    orphan = {"number": 7, "id": 9007, "title": "Layer: Core", "labels": ["slice:core", "P3"]}
    try:
        tracker_sync.plan_layers({"slice:core": "Layer: Core"}, [], [orphan], 1)
    except ValueError as err:
        assert "#7 was not added" in str(err), err
    else:
        raise AssertionError("a P3 layer must not be linked")


def nested():
    hub = tree()
    hub.add(4, "slice:core", parent=3)
    hub.add(5, "slice:core", "P3", parent=4)              # depth 4
    hub.add(6, "P3", parent=5)                            # P3 under P3
    hub.add(8, "P3", parent=1, state="closed")            # right under the tracker
    hub.add(9, "P3", parent=3, repo="o/other")            # in another repo
    return hub


def test_nested_p3_is_found_and_unlinked_at_any_depth():
    hub = nested()
    code, out = run(hub, "--p3", "--apply")
    assert code == 0 and "P3 read-back: 4 unlinked" in out, (code, out)
    assert (hub.kids(4), hub.kids(5), hub.kids(1), hub.kids(3)) == ([], [], [2], [4]), hub.subs
    assert "o/other#9" in out, out
    # never closed, never relabeled
    assert not [w for w in hub.writes if w[0] != "DELETE"], hub.writes
    assert hub.issues[("o/r", 5)]["labels"] == ["slice:core", "P3"]


def test_non_p3_work_is_untouched():
    hub = tree(GOAL)
    hub.add(4, "slice:core", "P1", parent=2)
    hub.add(5, "slice:core", parent=2)
    before = json.dumps([sorted(map(str, hub.subs.items())), sorted(map(str, hub.issues.items()))])
    code, out = run(hub, "--sync", "--apply")
    assert code == 0 and "holds no P3 work" in out and hub.writes == [], (code, out, hub.writes)
    assert before == json.dumps([sorted(map(str, hub.subs.items())),
                                 sorted(map(str, hub.issues.items()))])


BODY = "\r\n".join([
    "ELI5: x. We left #10 out.",
    "| Ticket | What |",
    "| --- | --- |",
    "| #10 | P3 row |",
    "| #11 | keep, after #10 |",
    "- [ ] [nit](https://github.com/o/r/issues/10)",
    "1. o/r#10 numbered",
    "#10 bare line",
    "- #11 keep",
    "- #404 no such issue",
    "3. Roundup: #10, glossary #11.",
    "- Later: #10 and #10",
    "```",
    "- #10 in a code block",
    "```",
])


def body_tree():
    hub = tree(BODY)
    hub.add(10, "P3")
    hub.add(11, "P2")
    hub.issues[("o/r", 2)]["body"] = "- #10\n- #11"      # a layer body
    hub.issues[("o/r", 3)]["body"] = "- #10 blocks this"  # a work ticket
    return hub


def test_p3_body_rows_are_cut_and_other_lines_stay():
    hub = body_tree()
    code, out = run(hub, "--p3", "--apply")
    assert code == 1 and "P3 read-back: 5 unlinked" in out, (code, out)
    assert hub.issues[("o/r", 1)]["body"].split("\r\n") == [
        "ELI5: x. We left #10 out.", "| Ticket | What |", "| --- | --- |",
        "| #11 | keep, after #10 |", "- #11 keep", "- #404 no such issue",
        "3. Roundup: #10, glossary #11.",
        "- Later: #10 and #10",  # starts with prose, so left for a hand edit
        "```", "- #10 in a code block", "```"], hub.issues[("o/r", 1)]["body"]
    assert hub.issues[("o/r", 2)]["body"] == "- #11"
    assert hub.issues[("o/r", 3)]["body"] == "- #10 blocks this"
    assert "names P3 o/r#10. Not cut. Edit it by hand: | #11 | keep, after #10 |" in out, out
    assert "Edit it by hand: 3. Roundup: #10, glossary #11." in out, out


def test_a_direct_sub_issue_with_sub_issues_is_a_layer_whatever_its_title():
    hub = tree()
    hub.add(4, parent=1, title="Milestone one", body="- #10")
    hub.add(5, parent=4)
    hub.add(10, "P3")
    code, out = run(hub, "--p3", "--apply")
    assert code == 0 and hub.issues[("o/r", 4)]["body"] == "", (code, out)


def test_a_row_that_also_names_other_work_is_never_cut_whatever_leads_it():
    rows = ["- #12 blocks #5", "| #12 | #5 | #13 |", "- #5 then #12",
            "- #12 see o/private#7"]  # a 404 in another repo may be work we cannot read
    hub = tree("\n".join(rows + ["| #12 | #13 |", "- #12 fixed, no #404"]))
    hub.add(5, "P2")
    hub.add(12, "P3")
    hub.add(13, "P3")
    for flags in (["--sync", "--apply"], ["--p3", "--apply"]):
        code, out = run(hub, *flags)
        assert hub.issues[("o/r", 1)]["body"].split("\n") == rows, (code, out, hub.issues[("o/r", 1)])
        for row in rows:
            assert f"Edit it by hand: {row}" in out, (row, out)


def test_the_body_of_every_parent_is_read_at_any_depth():
    hub = tree()
    hub.add(4, parent=3, body="- #10\n- keep")  # depth 3, a plain parent
    hub.add(6, parent=4)
    hub.add(10, "P3")
    hub.issues[("o/r", 3)]["body"] = "- #10"     # depth 2, a plain parent
    code, out = run(hub, "--p3", "--apply")
    assert code == 0 and "P3 read-back: 2 unlinked" in out, (code, out)
    assert (hub.issues[("o/r", 3)]["body"], hub.issues[("o/r", 4)]["body"]) == ("", "- keep"), out


def test_the_body_of_a_p3_parent_and_of_what_leaves_with_it_is_not_edited():
    hub = tree()
    hub.add(4, "P3", parent=2, body="- #10")
    hub.add(5, parent=4, body="- #10")
    hub.add(6, parent=5)
    hub.add(10, "P3")
    code, out = run(hub, "--p3", "--apply")
    assert code == 0 and 4 not in hub.kids(2), (code, out)
    assert hub.issues[("o/r", 4)]["body"] == hub.issues[("o/r", 5)]["body"] == "- #10", out


def test_p3_with_another_priority_counts_as_p3():
    hub = tree()
    hub.add(4, "P1", "P3", parent=2)
    code, out = run(hub, "--p3", "--apply")
    assert code == 0 and hub.kids(2) == [3], (code, out)


def test_p3_label_added_later_takes_the_issue_out_on_the_next_sync():
    hub = tree()
    code, out = run(hub, "--sync", "--apply")
    assert code == 0 and hub.kids(2) == [3] and hub.writes == [], (code, out)
    hub.issues[("o/r", 3)]["labels"].append("P3")
    code, out = run(hub, "--sync", "--apply")
    assert code == 0 and hub.kids(2) == [], (code, out, hub.subs)
    code, out = run(hub, "--sync", "--apply")
    assert hub.kids(2) == [] and hub.kids(1) == [2], (out, hub.subs)  # it does not come back


def test_the_default_is_a_dry_run_that_changes_nothing():
    for argv in (["--p3"], ["--p3", "--dry-run"], ["--sync", "--dry-run"], ["--sync"],
                 ["--p3", "--tracker", "1"]):
        hub = body_tree()
        hub.add(12, "slice:core", "P3", parent=2)
        body = hub.issues[("o/r", 1)]["body"]
        code, out = run(hub, *argv)
        assert "P3 would unlink: #12 (Issue 12)" in out and "nothing changed" in out, (argv, out)
        assert "body row in #1: | #10 | P3 row |" in out, (argv, out)
        assert 12 in hub.kids(2) and hub.issues[("o/r", 1)]["body"] == body, (argv, hub.writes)
        assert not [w for w in hub.writes if w[0] == "DELETE" or "body" in w[2]], (argv, hub.writes)


def test_read_back_fails_when_a_p3_remains():
    for hub in (nested(), body_tree()):
        hub.stuck = True  # GitHub answers, and changes nothing
        code, out = run(hub, "--p3", "--apply")
        assert code == 1 and "P3 read-back failed" in out, (code, out)


def test_read_back_sees_a_link_left_below_an_unlinked_p3():
    hub = nested()
    real = hub.__call__

    def half(*args):
        hub.stuck = "repos/o/r/issues/5/sub_issue" in args  # only #6 stays on #5
        return real(*args)

    code, out = run(half, "--p3", "--apply")
    assert code == 1 and "#6 (Issue 6)" in out.split("read-back failed")[1], (code, out)


def test_a_failed_read_is_an_error_and_never_a_clean_tree():
    hub = body_tree()
    hub.broken.add(("o/r", 10))
    code, out = run(hub, "--p3")
    assert code == 1 and "HTTP 502" in out and "holds no P3 work" not in out, (code, out)
    code, out = run(tree(), "--p3", "--tracker", "999")
    assert code == 1 and "no such issue" in out, (code, out)


def test_p3_is_out_of_counts_order_and_the_unlabeled_list():
    hub = tree()
    hub.add(4, "slice:core", "P3", parent=2)
    hub.add(5, "P3")
    assert run(hub, "--counts") == (0, "Layer: Core: 0 of 1 closed\n")
    assert run(hub, "--order") == (0, "3\n")
    code, out = run(hub, "--sync", "--strict", "--apply")
    assert code == 0 and "#5 has no slice: label" not in out, (code, out)


def test_apply_is_refused_with_dry_run_or_a_read_only_command():
    for argv in (["--sync", "--apply", "--dry-run"], ["--order", "--apply"],
                 ["--sync", "--tracker", "1"]):
        hub = tree()
        code, _ = run(hub, *argv)
        assert code == 2 and hub.writes == [], (argv, code)


def test_the_rule_reads_the_label_name_only():
    assert tracker_p3.is_p3({"labels": ["p3"]}) and not tracker_p3.is_p3({"labels": ["P30", "P2"]})


def test_p3_that_comes_in_with_a_move_fails_the_run():  # defect 1 of #620
    hub = tree()
    hub.add(4, "slice:core", body="- #6")  # no parent yet, so the first check cannot see it
    hub.add(5, "P3", parent=4)
    hub.add(6, "P3")
    code, out = run(hub, "--sync", "--apply")
    assert 4 in hub.kids(2), (out, hub.subs)
    assert code == 1 and "after the moves" in out, (code, out)
    after = out.split("after the moves")[1]
    assert "#5 (Issue 5)" in after and "body row in #4: - #6" in after, out
    code, out = run(hub, "--sync", "--apply")  # the next run takes it out
    assert code == 0 and hub.kids(4) == [] and hub.issues[("o/r", 4)]["body"] == "", (code, out)


def test_a_row_left_for_a_hand_edit_is_never_a_clean_report():  # defect 2 of #620
    for argv in (["--p3"], ["--p3", "--apply"], ["--p3", "--tracker", "1"],
                 ["--sync", "--dry-run"], ["--sync", "--apply"]):
        hub = tree("ELI5: x\n- #10 then #3")
        hub.add(10, "P3")
        code, out = run(hub, *argv, map_text="body: none\n" + MAP)
        assert code == 1 and "Edit it by hand: - #10 then #3" in out, (argv, code, out)
        assert "holds no P3 work" not in out and "none left" not in out, (argv, out)


def test_a_layer_whose_tickets_all_went_to_p3_stays_open():  # defect 3 of #620
    hub = tree()
    hub.issues[("o/r", 3)]["labels"] = ["slice:core", "P3"]
    for argv in (["--sync", "--dry-run"], ["--sync"], ["--sync", "--apply"], ["--sync", "--apply"]):
        run(hub, *argv)
        assert hub.issues[("o/r", 2)]["state"] == "open", (argv, hub.writes)


def test_apply_keeps_hand_written_text_and_other_work():  # defect 4 of #620
    keep = [
        "- Owner decision: lanes stay closed. Do not reopen them until #10 ships.",
        "",
        "#10 stays out of the release",
        "because sites hold old files.",
        "",
        "We wait.",
        "#10 is the reason.",
        "",
        "- #10 waits",
        "  for the sites.",
        "",
        "- #10 and PR matching#4 hold the release",
        "- #10 after matching#5",
        "- #10 after o/matching#4",
        "",
        "````",
        "```",
        "- #10",
        "```",
        "````",
        "~~~~",
        "~~~",
        "- #10",
        "~~~~",
    ]
    cut = ["", "- #10", "- [x] [#10](https://github.com/o/r/issues/10) done", "| #10 | row |",
           "- r#10 short form", "- matching#6 also P3"]
    hub = tree("\n".join(keep + cut))
    hub.add(10, "P3")
    hub.add(4, repo="o/matching")
    hub.issues[("o/matching", 4)]["pull_request"] = True
    hub.add(6, "P3", repo="o/matching")
    real_node = hub.node
    hub.node = lambda key: {**real_node(key), "pull_request": hub.issues[key].get("pull_request", False)}
    code, out = run(hub, "--p3", "--apply")
    assert hub.issues[("o/r", 1)]["body"].split("\n") == keep + [""], hub.issues[("o/r", 1)]["body"]
    assert code == 1 and "5 unlinked" in out, (code, out)


def test_apply_keeps_a_table_header_row_that_names_p3():
    for delimiter in ("| --- | --- |", "|:--|--:|", "--- | ---"):
        rows = ["| #10 | Issue 10 |", delimiter, "| #3 | x |"]
        hub = tree("\r\n".join(rows + ["| #10 | data row |"]))
        hub.add(10, "P3")
        code, out = run(hub, "--p3", "--apply")
        assert hub.issues[("o/r", 1)]["body"].splitlines() == rows, (delimiter, out)
        assert code == 1 and "Edit it by hand: | #10 | Issue 10 |" in out, (delimiter, code, out)


def loose_ticket_with_p3_below():
    hub = tree()
    hub.add(4, "slice:core")  # no parent yet, so the first check cannot see below it
    hub.add(5, "P3", parent=4)
    return hub


def test_migrate_fails_when_a_moved_ticket_brings_p3_in():
    hub = loose_ticket_with_p3_below()
    code, out = run(hub, "--migrate", "--apply")
    assert 4 in hub.kids(2), (out, hub.subs)
    assert code == 1 and "#5 (Issue 5)" in out.split("after the moves")[-1], (code, out)


def test_migrate_dry_run_moves_nothing_and_still_fails_on_a_hand_edit_row():
    hub = loose_ticket_with_p3_below()
    code, out = run(hub, "--migrate", "--dry-run")
    assert code == 0 and hub.writes == [] and "after the moves" not in out, (code, out)
    hub = tree("ELI5: x\n- #10 then #3")
    hub.add(10, "P3")
    code, out = run(hub, "--migrate", "--dry-run", map_text="body: none\n" + MAP)
    assert code == 1 and hub.writes == [] and "Edit it by hand: - #10 then #3" in out, (code, out)


failed = []
for name, test in list(globals().items()):
    if name.startswith("test_"):
        try:
            test()
        except Exception as err:  # report every case, then fail
            failed.append(name)
            print(f"FAIL {name}: {type(err).__name__}: {str(err)[:600]}")
if failed:
    sys.exit(1)
print("ok: test_tracker_p3")
