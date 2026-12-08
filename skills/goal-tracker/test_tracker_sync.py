#!/usr/bin/env python3
"""Offline self-check for tracker_sync.py. Run: python3 test_tracker_sync.py

Each case feeds a snapshot of the tracker to a pure function and asserts the
exact API calls. No network. The issue numbers are made up for the cases.
hooks/goal-tracker-selftest.py runs this file, so CI runs it too.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tracker_sync  # noqa: E402

TEMPLATE = HERE / "tracker-layers.yml"
TRACKER = 100
# The layers of the template map file, tracker-layers.yml.
CONFIG = {"slice:core": "Layer: Core", "slice:docs": "Layer: Docs",
          "slice:tests": "Layer: Tests", "slice:release": "Layer: Release",
          "slice:tooling": "Layer: Tooling"}
LAYERS = {"slice:core": 201, "slice:docs": 202, "slice:tests": 203,
          "slice:release": 204, "slice:tooling": 205}


def issue(number, labels, state="open", title=None):
    return {"number": number, "id": 9000 + number, "state": state,
            "title": title or f"Issue {number}", "labels": labels}


def layer_issue(label, state="open"):
    return issue(LAYERS[label], [label], state, CONFIG[label])


def snapshot(**kids):
    """Children of every layer and of the tracker. Keys: l201, ..., t100."""
    children = {n: [] for n in [*LAYERS.values(), TRACKER]}
    for key, value in kids.items():
        children[int(key[1:])] = value
    children[TRACKER] = children[TRACKER] + [layer_issue(lb) for lb in LAYERS]
    return children


STATES = {n: "open" for n in LAYERS.values()}


def sync(issues, children, states=STATES, layers=LAYERS, exempt=(), other_slices=()):
    if exempt or other_slices:
        return tracker_sync.sync_plan(
            issues, children, layers, states, TRACKER, CONFIG, exempt, other_slices)
    return tracker_sync.sync_plan(issues, children, layers, states, TRACKER, CONFIG)


def add(parent, number):
    return ("POST", f"issues/{parent}/sub_issues",
            {"sub_issue_id": 9000 + number, "replace_parent": True})


def state(layer, value):
    return ("PATCH", f"issues/{layer}", {"state": value})


# Every layer below except the ones a case is about holds one open issue,
# so only the layers under test change state.
def busy(**kids):
    filler = {f"l{n}": [issue(500 + n, [lb])] for lb, n in LAYERS.items()}
    filler.update(kids)
    return snapshot(**filler)


def filler_issues(*skip):
    return [issue(500 + n, [lb]) for lb, n in LAYERS.items() if n not in skip]


def map_file(text, directory=None, name="tracker-layers.yml"):
    """Write text to a temporary map file and return its path."""
    parent = Path(directory) if directory else Path(tempfile.mkdtemp())
    path = parent / name
    path.write_text(text, encoding="utf-8")
    return str(path)


# Sync: moves

def test_issue_under_tracker_moves_into_its_layer():
    x = issue(301, ["slice:core", "housekeeping"])
    calls, _ = sync(filler_issues() + [x], busy(t100=[x]))
    assert calls == [add(201, 301)], calls


def test_issue_with_no_parent_moves_into_its_layer():
    calls, _ = sync(filler_issues() + [issue(302, ["slice:tests"])], busy())
    assert calls == [add(203, 302)], calls


def test_consistent_tracker_needs_no_call():
    x = issue(301, ["slice:core"])
    calls, _ = sync(filler_issues(201) + [x], busy(l201=[x]))
    assert calls == [], calls


def test_relabel_moves_layers_and_sets_both_states():
    # 303 was the only open issue in 201. 202 held only closed issues.
    x = issue(303, ["slice:docs"])
    states = {**STATES, 202: "closed"}
    children = busy(l201=[issue(304, ["slice:core"], "closed"), x],
                    l202=[issue(305, ["slice:docs"], "closed")])
    issues = filler_issues(201, 202) + [x, issue(304, ["slice:core"], "closed"),
                                        issue(305, ["slice:docs"], "closed")]
    calls, _ = sync(issues, children, states)
    assert calls == [add(202, 303), state(201, "closed"), state(202, "open")], calls


def test_issue_with_no_slice_label_leaves_its_layer_for_the_tracker():
    closed = issue(304, ["slice:core"], "closed")
    children = busy(l201=[closed, issue(303, ["housekeeping"])])
    calls, _ = sync(filler_issues(201) + [closed], children)
    assert calls == [add(TRACKER, 303), state(201, "closed")], calls


def test_two_slice_labels_are_skipped_with_a_warning():
    x = issue(306, ["slice:docs", "slice:core"])
    calls, warnings = sync(filler_issues() + [x], busy(t100=[x]))
    assert calls == [], calls
    assert any("#306" in w and "slice:docs" in w and "slice:core" in w
               for w in warnings), warnings


def test_label_without_a_layer_is_skipped_with_a_warning():
    layers = {k: v for k, v in LAYERS.items() if k != "slice:release"}
    states = {n: "open" for n in layers.values()}
    x = issue(307, ["slice:release"])
    calls, warnings = sync(filler_issues() + [x], busy(t100=[x]), states, layers)
    assert calls == [], calls
    assert any("#307" in w and "slice:release" in w for w in warnings), warnings


def test_layer_and_tracker_are_never_moved():
    orphan = issue(300, ["slice:core"], title="Layer: Core")  # not under the tracker yet
    tracker = issue(TRACKER, ["slice:core"], title="Goal")
    issues = filler_issues() + [layer_issue(lb) for lb in LAYERS] + [orphan, tracker]
    calls, _ = sync(issues, busy())
    assert calls == [], calls


def test_unlabeled_tracker_child_is_listed_with_the_flag_to_label_it():
    # The general copy proposes no label: it has no words to guess one from.
    x = issue(308, [], "closed", "A figure of the docs")
    calls, warnings = sync(filler_issues(), busy(t100=[x]))
    assert calls == [], calls
    assert any("#308" in w and "--label 308=slice:<part>" in w for w in warnings), warnings
    assert not any("slice:docs" in w for w in warnings), warnings


# Sync: layer state

def test_closed_issue_into_layer_of_closed_issues_closes_it():
    done = issue(305, ["slice:docs"], "closed")
    x = issue(309, ["slice:docs"], "closed")
    calls, _ = sync(filler_issues(202) + [done, x], busy(l202=[done], t100=[x]))
    assert calls == [add(202, 309), state(202, "closed")], calls


def test_closed_layer_with_an_open_issue_reopens():
    x = issue(305, ["slice:docs"])
    states = {**STATES, 202: "closed"}
    calls, _ = sync(filler_issues(202) + [x], busy(l202=[x]), states)
    assert calls == [state(202, "open")], calls


def test_last_issue_closed_closes_the_layer():
    x = issue(303, ["slice:core"], "closed")
    calls, _ = sync(filler_issues(201) + [x], busy(l201=[x]))
    assert calls == [state(201, "closed")], calls


def test_layer_with_no_issues_keeps_its_state():
    # No ticket was finished, so nothing says the layer is done (#620).
    for value in ("open", "closed"):
        calls, _ = sync(filler_issues(201), busy(l201=[]), {**STATES, 201: value})
        assert calls == [], (value, calls)


# Finding layers

def test_find_layers_matches_titles_under_the_tracker():
    children = [issue(201, [], title="Layer: Core"), issue(301, []),
                issue(205, [], title="Layer: Tooling"), issue(9, [], title="Layer: Posters")]
    assert tracker_sync.find_layers(children, CONFIG) == {
        "slice:core": 201, "slice:tooling": 205}


def test_two_layers_with_one_title_fail():
    children = [issue(201, [], title="Layer: Core"), issue(206, [], title="Layer: Core")]
    try:
        tracker_sync.find_layers(children, CONFIG)
    except ValueError as err:
        assert "#201" in str(err) and "#206" in str(err) and "\n" not in str(err), err
    else:
        raise AssertionError("two children with one layer title must raise ValueError")


# Migration

def test_migration_reuses_attaches_or_creates_each_layer():
    under = [layer_issue("slice:core")]
    orphan = issue(206, ["slice:docs"], title="Layer: Docs")
    wrong_label = issue(207, ["slice:tooling"], title="Layer: Tests")
    labeled = [layer_issue("slice:core"), orphan, issue(301, ["slice:core"]), wrong_label]
    layers, calls, create = tracker_sync.plan_layers(CONFIG, under, labeled, TRACKER)
    assert layers == {"slice:core": 201, "slice:docs": 206}, layers
    assert calls == [add(TRACKER, 206)], calls
    assert create == ["slice:tests", "slice:release", "slice:tooling"], create


def test_orphan_layer_found_by_the_migration_goes_through_sync():
    # A crashed run made layer 206 and did not link it. The tracker's children,
    # read before the link, do not hold it, so its state comes from the labeled issues.
    orphan = issue(206, ["slice:docs"], "closed", "Layer: Docs")
    work = issue(301, ["slice:docs"])
    kids = [layer_issue(lb) for lb in LAYERS if lb != "slice:docs"]
    issues = [orphan, work] + filler_issues(202)
    layers, links, _ = tracker_sync.plan_layers(CONFIG, kids, issues, TRACKER)
    made = []
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: [i for i in issues if i["number"] == 500 + n]
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    tracker_sync.layer_groups = lambda repo, t, layers, config: (
        ELI5_LINE + "\n\n" + GOAL_LINE + "\n\n" + OLD_BARS, GROUPS)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            tracker_sync.sync("o/r", CONFIG, TRACKER, layers, kids, issues, True)
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    assert links == [add(TRACKER, 206)], links
    cut = ("PATCH", f"issues/{TRACKER}", {"body": GOOD_BODY})
    assert made == [add(206, 301), state(206, "open"), cut], made


def test_sync_writes_no_body_when_the_body_is_already_the_eli5_and_the_goal():
    made = []
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: []
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    tracker_sync.layer_groups = lambda repo, t, layers, config: (GOOD_BODY, GROUPS)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            tracker_sync.sync("o/r", CONFIG, TRACKER, LAYERS, [layer_issue(lb) for lb in LAYERS], [], True)
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    assert not [c for c in made if "body" in c[2]], made


def test_label_pairs_parse_and_reject_unknown_labels():
    assert tracker_sync.parse_label_pairs(["301=slice:tooling", "302=slice:docs"], CONFIG) == {
        301: "slice:tooling", 302: "slice:docs"}
    for bad in (["301=slice:posters"], ["three=slice:tooling"], ["301"]):
        try:
            tracker_sync.parse_label_pairs(bad, CONFIG)
        except ValueError as err:
            assert bad[0] in str(err), err
        else:
            raise AssertionError(f"{bad} must raise ValueError")


# The map file

def test_template_names_every_layer_once_the_tracker_is_set():
    text = TEMPLATE.read_text(encoding="utf-8").replace("\ntracker:", "\ntracker: 7", 1)
    tracker, config, exempt, write_body = tracker_sync.load_config(map_file(text))
    assert tracker == 7 and exempt == [] and write_body, (tracker, exempt)
    assert config == CONFIG, config


def test_template_as_shipped_has_no_tracker_number():
    try:
        tracker_sync.load_config(TEMPLATE)
    except ValueError as err:
        assert "tracker" in str(err), err
    else:
        raise AssertionError("the template must refuse to run until tracker: is set")


def expect_map_error(text, *words):
    try:
        tracker_sync.load_config(map_file(text))
    except ValueError as err:
        assert all(w in str(err) for w in words), err
    else:
        raise AssertionError(f"{text!r} must raise ValueError")


HEAD = "tracker: 12\nlayers:\n"
ACCEPTED = 'each layer as "slice:<part>": "<title>" in double quotes'


def test_map_file_reads_the_strict_form():
    text = ("# the map\n\ntracker: 12\n   # a comment\nlayers:\n"
            '  "slice:core": "Layer: Core"\n\n  "slice:release-2": "Layer: Release: 2"\n')
    assert tracker_sync.load_config(map_file(text)) == (
        12, {"slice:core": "Layer: Core", "slice:release-2": "Layer: Release: 2"}, [], True)


def test_map_file_strips_a_bom_and_crlf():
    text = '\ufefftracker: 12\r\nlayers:\r\n  "slice:core": "Layer: Core"\r\n'
    assert tracker_sync.load_config(map_file(text)) == (12, {"slice:core": "Layer: Core"}, [], True)


def test_layer_line_in_any_other_form_stops_with_its_number_and_the_accepted_form():
    refused = {
        "single quotes": "  'slice:core': 'Layer: Core'",
        "unquoted value": '  "slice:core": Layer: Core',
        "unquoted key": '  slice:core: "Layer: Core"',
        "trailing comment": '  "slice:core": "Layer: Core"  # first',
        "trailing space": '  "slice:core": "Layer: Core" ',
        "key with no value": '  "slice:core":',
        "upper-case key": '  "slice:Core": "Layer: Core"',
        "key without slice:": '  "core": "Layer: Core"',
        "quote in the title": '  "slice:core": "Layer: \\"Core\\""',
        "backslash in the title": '  "slice:core": "Layer: C\\\\"',
        "empty title": '  "slice:core": ""',
        "other indentation": '    "slice:core": "Layer: Core"',
        "list item": "  - slice:core",
        "stray carriage return": '  "slice:core": "Layer:\rCore"',
    }
    for case, line in refused.items():
        try:
            expect_map_error(HEAD + line + "\n", "line 3:", f"cannot read {line!r}", ACCEPTED)
        except AssertionError as err:
            raise AssertionError(f"{case}: {err}") from err


def test_tracker_line_in_any_other_form_stops_with_its_number():
    # tracker: alone is how the template ships, so it refuses to run until set.
    for line in ("tracker:", "tracker: 0", "tracker: -3", "tracker: abc", "tracker: '12'",
                 "tracker: 12  # top", "Tracker: 12", "  tracker: 12", "tracker: 012"):
        expect_map_error(line + '\nlayers:\n  "slice:core": "Layer: Core"\n',
                         "line 1:", f"cannot read {line!r}", "tracker: <number")


def test_heading_line_in_any_other_form_is_refused():
    for line in ("layers: ", "Layers:", "  layers:", "layers: {}", "slices:"):
        expect_map_error(f"tracker: 12\n{line}\n", "line 2:", f"cannot read {line!r}")


def test_layer_line_before_the_layers_heading_is_refused():
    expect_map_error('tracker: 12\n  "slice:core": "Layer: Core"\n', "line 2:", ACCEPTED)
    expect_map_error('layers:\ntracker: 12\n  "slice:core": "Layer: Core"\n', "line 3:")


def test_duplicate_key_names_both_lines():
    expect_map_error(HEAD + '  "slice:core": "Layer: Core"\n  "slice:core": "Layer: Two"\n',
                     "line 4:", "line 3", "slice:core")
    expect_map_error(HEAD + "tracker: 13\n", "line 3:", "line 1", "tracker")


def test_map_file_with_no_tracker_line_is_refused():
    expect_map_error('layers:\n  "slice:core": "Layer: Core"\n', "tracker: <number")


def test_missing_map_file_stops_with_a_clear_message():
    try:
        tracker_sync.load_config(Path(map_file("")).with_name("no-such-map.yml"))
    except ValueError as err:
        assert "no-such-map.yml" in str(err), err
    else:
        raise AssertionError("a missing map file must raise ValueError")


def test_label_case_that_differs_from_the_map_still_moves():
    x = issue(301, ["Slice:Core"])
    calls, warnings = sync(filler_issues() + [x], busy(t100=[x]))
    assert calls == [add(201, 301)], (calls, warnings)


def test_slice_label_not_in_the_map_warns_that_it_is_not_in_the_map():
    # The script fetches issues by the labels of the map, so this one shows
    # up only as a child. It leaves its layer, with the right warning.
    x = issue(301, ["slice:posters"])
    calls, warnings = sync(filler_issues(), busy(l201=[x, issue(701, ["slice:core"])]))
    assert calls == [add(TRACKER, 301)], calls
    assert any("#301" in w and "slice:posters" in w and "not in the map" in w
               for w in warnings), warnings
    assert not any("has no slice: label" in w for w in warnings), warnings


# The coverage check: an open issue with no slice: label is invisible to every tracker

def run_main(argv, open_issues, map_text=HEAD + '  "slice:core": "Layer: Core"\n', config_path=None):
    """Run main() with every gh read stubbed. Returns (exit code, stdout).

    The P3 check is off here. test_tracker_p3.py runs main() with it on.
    """
    def rows(path):
        return open_issues if "state=open" in path else []
    saved, saved_argv = tracker_sync.rows, sys.argv
    saved_p3 = tracker_sync.tracker_p3.enforce, tracker_sync.tracker_p3.check
    tracker_sync.rows = rows
    tracker_sync.tracker_p3.enforce = tracker_sync.tracker_p3.check = lambda *args, **kwargs: []
    sys.argv = ["tracker_sync.py", *argv, "--config", config_path or map_file(map_text)]
    os.environ["GITHUB_REPOSITORY"] = "o/r"
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = tracker_sync.main()
    finally:
        tracker_sync.rows, sys.argv = saved, saved_argv
        tracker_sync.tracker_p3.enforce, tracker_sync.tracker_p3.check = saved_p3
    return code, out.getvalue()


COVERAGE = [issue(12, [], title="Goal"),                       # the tracker itself
            issue(201, [], title="Layer: Core"),               # a layer, known by title
            issue(401, [], title="Lost ticket"),               # the one to list
            issue(402, ["Lane"], title="Lane: docs"),          # listed: lane retired (#228)
            issue(403, ["tracker"], title="Tracker: other"),   # exempt by default
            issue(404, ["wayfinder:map"], title="Map: x"),     # exempt in the map file
            issue(405, ["slice:nits"], title="A nit"),         # any slice: label counts
            issue(406, ["slice:core"], title="Core work")]


def test_sync_lists_each_open_issue_with_no_slice_label():
    text = HEAD + '  "slice:core": "Layer: Core"\nexempt:\n  - "wayfinder:map"\n'
    code, out = run_main(["--sync", "--dry-run"], COVERAGE, text)
    assert code == 0, (code, out)
    lines = [line for line in out.splitlines() if "has no slice: label" in line]
    assert lines == ["#401 has no slice: label (Lost ticket)",
                     "#402 has no slice: label (Lane: docs)"], out


def test_strict_exits_1_while_an_issue_has_no_slice_label():
    code, out = run_main(["--sync", "--strict"], [issue(401, [], title="Lost ticket")])
    assert code == 1 and "#401 has no slice: label (Lost ticket)" in out, (code, out)
    code, out = run_main(["--sync", "--strict"], [issue(406, ["slice:core"])])
    assert code == 0 and "has no slice: label" not in out, (code, out)


def test_without_its_exempt_line_the_map_label_is_listed():
    code, out = run_main(["--sync"], [issue(404, ["wayfinder:map"], title="Map: x")])
    assert "#404 has no slice: label (Map: x)" in out, out


def test_map_file_reads_the_exempt_list():
    text = HEAD + '  "slice:core": "Layer: Core"\nexempt:\n  - "wayfinder:map"\n  - "deferred"\n'
    assert tracker_sync.load_config(map_file(text)) == (
        12, {"slice:core": "Layer: Core"}, ["wayfinder:map", "deferred"], True)
    expect_map_error(HEAD + '  - "deferred"\n', "line 3:")          # outside exempt:
    expect_map_error(text + '  - "deferred"\n', "line 7:", "line 6")  # given twice
    expect_map_error(HEAD + "exempt:\n  - deferred\n", "line 4:")     # unquoted


def test_default_map_file_is_relative_to_the_repo_root():
    assert tracker_sync.DEFAULT_CONFIG == Path(".github/tracker-layers.yml"), \
        tracker_sync.DEFAULT_CONFIG



# The tracker body is the ELI5 and the goal, no bars (#386). tracker_progress.py holds the rule.
import tracker_progress  # noqa: E402

GROUPS = [{"title": "Layer: Core", "tickets": [(5, "CLOSED"), (3, "OPEN"), (8, "OPEN"),
                                               (2, "CLOSED")]},
          {"title": "Layer: Docs", "tickets": [(4, "OPEN")]},
          {"title": "Layer: Release", "tickets": []}]
ELI5_LINE = "ELI5: This page counts the tickets of the v2 release, one group per part."
GOAL_LINE = "Goal: v2 is out. Due 2026-12-16."
GOOD_BODY = ELI5_LINE + "\n\n" + GOAL_LINE
# The bar block that #379 and #383 wrote, the way a migrated tracker still holds it.
OLD_BARS = """<!-- tracker-progress:start -->
- Layer: Core: █████░░░░░ 2 of 4 closed
<!-- tracker-progress:end -->"""
OLD_BODY = "Goal: ship.\n\n## Order\nCore first.\n\n## How to add work\nx\n\n## Recount\ny"


def test_counts_give_closed_and_total_per_group_in_order():
    assert tracker_progress.counts(GROUPS) == [
        ("Layer: Core", 2, 4), ("Layer: Docs", 0, 1), ("Layer: Release", 0, 0)]


def test_a_rendered_body_is_the_eli5_then_the_goal_with_no_bars():
    assert tracker_progress.shape(GOOD_BODY) == GOOD_BODY
    assert tracker_progress.shape("\r\n" + GOOD_BODY + "\r\n") == GOOD_BODY
    assert not hasattr(tracker_progress, "render"), "no bar renderer is left"
    for bar in ("█", "░", tracker_progress.START):
        assert bar not in tracker_progress.shape(GOOD_BODY), bar


def test_old_bars_are_cut_and_the_eli5_and_goal_stay():
    for body in (GOOD_BODY + "\n\n" + OLD_BARS, OLD_BARS + "\n\n" + GOOD_BODY,
                 ELI5_LINE + "\n" + GOAL_LINE + "\n" + OLD_BARS):
        assert tracker_progress.shape(body) == GOOD_BODY, body


def expect_refusal(body, *words):
    try:
        got = tracker_progress.shape(body)
    except ValueError as err:
        assert all(w in str(err) for w in words), (words, str(err))
        assert "was not written" in str(err), err
        return
    raise AssertionError(f"wrote {got!r}")


def test_body_with_other_text_is_refused_so_nothing_is_lost():
    guide = tracker_progress.GUIDE
    expect_refusal(OLD_BODY, guide)  # an old body with no markers
    expect_refusal(OLD_BARS + "\n\n" + OLD_BODY, guide)  # the shape #379 wrote
    expect_refusal(GOOD_BODY + "\n\n" + OLD_BARS + "\nNote.", guide)  # text after the bars
    expect_refusal(GOOD_BODY + "\nDue: 2026-12-16.", guide)  # a second goal line
    expect_refusal(GOOD_BODY + "\nELI5: another.", guide)  # a second ELI5
    expect_refusal(tracker_progress.END + "\n" + tracker_progress.START + "\n" + GOOD_BODY, guide)


def test_missing_eli5_is_refused_and_says_what_to_write():
    for body in ("", None, GOAL_LINE, GOAL_LINE + "\n\n" + OLD_BARS):
        expect_refusal(body, "no ELI5 line", "ELI5:", "plain words", "e.g.")


def test_missing_goal_is_refused_and_says_what_to_write():
    expect_refusal(ELI5_LINE, "no goal line", "Goal:", "due date")


def test_a_second_line_that_is_no_goal_line_is_refused():
    for second in ("some note, no goal", "## Order", "Goal:", "Goal:   "):
        expect_refusal(ELI5_LINE + "\n\n" + second, "no goal line", "Goal:")
    expect_refusal(GOAL_LINE + "\n\n" + ELI5_LINE, "ELI5: line first")


def test_an_empty_eli5_is_refused():
    for first in ("ELI5:", "ELI5:   "):
        expect_refusal(first + "\n\n" + GOAL_LINE, "no ELI5 line", "plain words")


def test_body_none_in_the_map_reaches_sync_and_migrate_from_the_command_line():
    # The path a repo uses: the map line, through main(). The body holds text and
    # bars, so a dropped write_body would refuse it (exit 1) on either command.
    kids = {12: [issue(201, [], title="Layer: Core")]}
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    made = []
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call) or {}
    tracker_sync.layer_groups = lambda repo, t, layers, config: (OLD_BARS + "\n\n" + OLD_BODY, GROUPS)
    text = "tracker: 12\nbody: none\nlayers:\n" '  "slice:core": "Layer: Core"\n'
    try:
        for argv in (["--sync", "--dry-run"], ["--migrate", "--dry-run"]):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code, out = run_main(argv, [], text)
            assert (code, err.getvalue()) == (0, ""), (argv, code, out, err.getvalue())
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    assert not [c for c in made if "body" in c[2]], made


def test_sync_refuses_an_old_body_and_writes_no_body():
    made = []
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: []
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    tracker_sync.layer_groups = lambda repo, t, layers, config: (OLD_BARS + "\n\n" + OLD_BODY, GROUPS)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            refused = tracker_sync.sync("o/r", CONFIG, TRACKER, LAYERS,
                                        [layer_issue(lb) for lb in LAYERS], [], True)
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    assert tracker_progress.GUIDE in refused, refused
    assert not [c for c in made if "body" in c[2]], made


def test_skill_writes_the_eli5_and_goal_and_moves_old_text_before_the_sync():
    text = (HERE / "SKILL.md").read_text(encoding="utf-8")
    guide = tracker_progress.GUIDE
    assert guide in text, guide
    setup = text[text.index("### 3."):text.index("#### The body")]
    for part in ("ELI5", "Goal:", "Done means", "Order", "How to add work", "recount"):
        assert part in setup, part
    head = text.split("## When a repo gets one")[0]
    assert "progress bar" not in head and "█" not in text, head
    moving = text[text.index("#### Moving an existing tracker"):text.index("### 4.")]
    assert guide in moving and "ELI5" in moving, moving
    assert moving.index(guide) < moving.index("--sync"), moving


def test_start_order_is_layer_order_then_sub_issue_order():
    # Open tickets only: layer 1 top to bottom, then layer 2. Closed ones are skipped.
    assert tracker_progress.start_order(GROUPS) == [3, 8, 4]


def test_a_layer_becomes_a_group():
    kids = [{"number": 3, "state": "open", "title": "x"}, {"number": 5, "state": "closed"}]
    assert tracker_progress.group("Layer: Core", kids) == {
        "title": "Layer: Core", "tickets": [(3, "open"), (5, "closed")]}


def test_counts_dry_run_prints_one_line_per_group_from_the_layer_issues():
    # --counts reads the layer issues, never the body text, and writes nothing.
    kids = {12: [layer_issue("slice:core"), layer_issue("slice:docs")],
            201: [issue(7, ["slice:core"]), issue(3, ["slice:core"], "closed")],
            202: []}
    saved = tracker_sync.children_of, tracker_sync.gh, tracker_sync.run
    made = []
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.gh = lambda *args: json.dumps({"body": OLD_BODY})
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    try:
        code, out = run_main(["--counts"], [], HEAD + '  "slice:core": "Layer: Core"\n'
                             '  "slice:docs": "Layer: Docs"\n')
    finally:
        tracker_sync.children_of, tracker_sync.gh, tracker_sync.run = saved
    assert (code, out.splitlines(), made) == (
        0, ["Layer: Core: 1 of 2 closed", "Layer: Docs: 0 of 0 closed"], []), (code, out, made)


def test_body_none_line_stops_body_writes_and_keeps_moves_order_and_counts():
    # Twenty's request: a repo with a hand-written body sets "body: none". The
    # sync then never touches the body, even one with text and bars, and exits 0.
    assert tracker_sync.load_config(map_file(HEAD + "body: none\n"))[3] is False
    for bad in ("body: yes", "body: none\nbody: none"):
        try:
            tracker_sync.load_config(map_file(HEAD + bad + "\n"))
        except ValueError:
            continue
        raise AssertionError(bad)
    made = []
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: []
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    tracker_sync.layer_groups = lambda repo, t, layers, config: (OLD_BARS + "\n\n" + OLD_BODY, GROUPS)
    x = issue(301, ["slice:core"])
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            refused = tracker_sync.sync("o/r", CONFIG, TRACKER, LAYERS, [layer_issue(lb) for lb in LAYERS],
                                        [x], True, write_body=False)
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    assert refused == "" and made, (refused, made)  # the move still ran
    assert not [c for c in made if "body" in c[2]], made
    assert tracker_progress.start_order(GROUPS) == [3, 8, 4]  # --order reads groups, not the body


def test_order_dry_run_prints_the_start_order():
    # The allow-order dry run: --order reads a tracker of layers and prints the
    # open tickets in start order, one per line. It writes nothing. Only the
    # GitHub reads are stubbed. The map lists Docs (202) before Core (201), and
    # the sub-issues are in no number order, so both orders come from the code.
    kids = {12: [layer_issue("slice:core"), layer_issue("slice:docs")],
            202: [issue(9, ["slice:docs"]), issue(4, ["slice:docs"]),
                  issue(6, ["slice:docs"], "closed")],
            201: [issue(7, ["slice:core"]), issue(3, ["slice:core"])]}
    saved = tracker_sync.children_of, tracker_sync.gh, tracker_sync.run
    made = []
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.gh = lambda *args: json.dumps({"body": OLD_BODY})  # body text is never read
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call)
    text = HEAD + '  "slice:docs": "Layer: Docs"\n  "slice:core": "Layer: Core"\n'
    try:
        code, out = run_main(["--order"], [], text)
    finally:
        tracker_sync.children_of, tracker_sync.gh, tracker_sync.run = saved
    assert (code, out.split(), made) == (0, ["9", "4", "7", "3"], []), (code, out, made)


def run_main_on_old_body(argv, body=OLD_BODY):
    """main() on a tracker with layer Core and an unlabeled #5, whose body holds old sections."""
    kids = {12: [issue(201, [], title="Layer: Core"), issue(5, [])]}
    saved = tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.run = lambda repo, call, dry_run, note="": {}
    tracker_sync.layer_groups = lambda repo, t, layers, config: (body, GROUPS)
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            code, out = run_main(argv, [issue(401, [], title="Lost ticket")])
    finally:
        tracker_sync.children_of, tracker_sync.run, tracker_sync.layer_groups = saved
    return code, out, err.getvalue()


def test_refused_body_exits_1_and_keeps_the_warnings_and_the_unlabeled_list():
    # The first --migrate of an old tracker meets the refusal (SKILL.md cuts the body
    # last), so the list of issues to label must still print, and the exit code is 1.
    for argv in (["--migrate", "--dry-run"], ["--sync", "--dry-run"]):
        code, out, err = run_main_on_old_body(argv)
        assert code == 1, (argv, code, out, err)
        assert "#5 under #12 has no slice: label (give it one: --label 5=slice:<part>)" in out, \
            (argv, out)
        assert tracker_progress.GUIDE in err, (argv, err)
    assert "#401 has no slice: label (Lost ticket)" in out, out


def test_a_body_with_no_eli5_exits_1_and_says_what_to_write():
    code, out, err = run_main_on_old_body(["--sync", "--dry-run"], GOAL_LINE)
    assert code == 1 and "ELI5:" in err, (code, out, err)


def test_a_body_already_cut_exits_0_with_nothing_on_stderr():
    # After the last migration step cuts the body, the same runs must pass.
    for argv in (["--migrate", "--dry-run"], ["--sync", "--dry-run"]):
        code, out, err = run_main_on_old_body(argv, GOOD_BODY)
        assert (code, err) == (0, ""), (argv, code, out, err)


def test_exempt_ticket_is_not_moved_and_warns_with_issue_and_label():
    # An issue carrying an exempt label (map exempt:, glob, or default "tracker")
    # must never move into or out of a layer, and prints a warning naming both.
    a = issue(301, ["slice:core", "V2"])
    b = issue(302, ["slice:core", "slice:v2-core"])
    c = issue(303, ["slice:core", "tracker"])
    keep = issue(701, ["slice:core"])
    calls, warnings = sync(
        filler_issues() + [a, b, c], busy(t100=[a], l201=[keep, b]),
        exempt=["v2", "slice:v2-*"],
    )
    assert calls == [], calls
    for num, label in ((301, "V2"), (302, "slice:v2-core"), (303, "tracker")):
        assert any(f"#{num}" in w and label in w for w in warnings), (num, label, warnings)


def test_exempt_ticket_is_excluded_from_counts_and_order():
    kids = {
        12: [layer_issue("slice:core")],
        201: [
            issue(7, ["slice:core"]),
            issue(3, ["slice:core"], "closed"),
            issue(8, ["slice:core", "v2"]),
            issue(9, ["slice:core", "slice:v2-core"], "closed"),
            issue(10, ["slice:core", "tracker"]),
        ],
    }
    text = HEAD + '  "slice:core": "Layer: Core"\nexempt:\n  - "v2"\n  - "slice:v2-*"\n'
    saved = tracker_sync.children_of, tracker_sync.gh, tracker_sync.run
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.gh = lambda *args: json.dumps({"body": GOOD_BODY})
    tracker_sync.run = lambda repo, call, dry_run, note="": {}
    try:
        code_c, out_c = run_main(["--counts"], [], text)
        code_o, out_o = run_main(["--order"], [], text)
    finally:
        tracker_sync.children_of, tracker_sync.gh, tracker_sync.run = saved
    assert (code_c, out_c.splitlines()) == (0, ["Layer: Core: 1 of 2 closed"]), (code_c, out_c)
    assert (code_o, out_o.split()) == (0, ["7"]), (code_o, out_o)


def test_two_tracker_maps_skip_moving_and_warn_with_issue_and_label():
    # Issue whose slice label appears in a second tracker's map is not moved and warns.
    x = issue(301, ["slice:core"])
    y = issue(302, ["slice:v2-core"])
    keep = issue(701, ["slice:core"])
    calls, warnings = sync(
        filler_issues() + [x], busy(t100=[x], l201=[keep, y]),
        other_slices={"slice:core", "slice:v2-core"},
    )
    assert calls == [], calls
    assert any("#301" in w and "slice:core" in w for w in warnings), warnings
    assert any("#302" in w and "slice:v2-core" in w for w in warnings), warnings

    # End-to-end with two map files in one directory (plus an unrelated yaml file).
    d = tempfile.mkdtemp()
    m1 = map_file(
        'tracker: 12\nlayers:\n  "slice:core": "Layer: Core"\n  "slice:docs": "Layer: Docs"\n',
        d, "tracker-layers.yml",
    )
    map_file('tracker: 99\nlayers:\n  "slice:docs": "Layer: V2 Docs"\n  "slice:v2-core": "Layer: V2 Core"\n',
             d, "tracker-v2.yml")
    map_file("version: 2\nupdates:\n  - package-ecosystem: github-actions\n", d, "dependabot.yml")
    c_core, c_docs, c_v2 = issue(303, ["slice:core"]), issue(304, ["slice:docs"]), issue(305, ["slice:v2-core"])
    kids = {12: [issue(201, ["slice:core"], title="Layer: Core"),
                 issue(202, ["slice:docs"], "closed", title="Layer: Docs"), c_core, c_docs],
            201: [c_v2], 202: []}
    made = []
    saved = tracker_sync.children_of, tracker_sync.labeled_issues, tracker_sync.run, tracker_sync.layer_groups
    tracker_sync.children_of = lambda repo, n: kids.get(n, [])
    tracker_sync.labeled_issues = lambda repo, cfg: [c_core, c_docs]
    tracker_sync.run = lambda repo, call, dry_run, note="": made.append(call) or {}
    tracker_sync.layer_groups = lambda repo, t, layers, cfg: (GOOD_BODY, GROUPS)
    try:
        code, out = run_main(["--sync", "--dry-run"], [], config_path=m1)
    finally:
        tracker_sync.children_of, tracker_sync.labeled_issues, tracker_sync.run, tracker_sync.layer_groups = saved
    assert code == 0, (code, out)
    assert made == [add(201, 303)], (made, out)
    assert any("#304" in line and "slice:docs" in line for line in out.splitlines()), out
    assert any("#305" in line and "slice:v2-core" in line for line in out.splitlines()), out


def test_skill_explains_exempt_labels_and_multi_tracker_warning():
    text = " ".join((HERE / "SKILL.md").read_text(encoding="utf-8").split())
    assert "exempt:" in text and "--counts" in text and "--order" in text, text
    assert "another tracker" in text.lower() or "two tracker" in text.lower(), text


failed = []
for name, test in list(globals().items()):
    if name.startswith("test_"):
        try:
            test()
        except Exception as err:  # report every case, then fail
            failed.append(name)
            print(f"FAIL {name}: {type(err).__name__}: {str(err)[:200]}")
if failed:
    sys.exit(1)
print("ok: test_tracker_sync")
