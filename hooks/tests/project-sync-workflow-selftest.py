#!/usr/bin/env python3
"""Selftest for the project board workflow template in skills/harden/references (no network).

Text checks use the standard library. The two `run:` scripts are executed with a
fake `gh` and a fake sync tool. PyYAML, when present, also parses the file.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REFS = ROOT / "skills" / "harden" / "references"
TOOL_REPO = "emmanuelwunjc/yw-workflow"
BOARD_TOKEN = "${{ secrets.PROJECTS_SYNC_TOKEN }}"
FORK_IF = (
    "github.actor != 'dependabot[bot]' && "
    "(!startsWith(github.event_name, 'pull_request') || "
    "github.event.pull_request.head.repo.full_name == github.repository)"
)
EVENTS = {
    "issues": "opened, reopened, closed, labeled, unlabeled",
    "pull_request": "opened, reopened, closed, edited, ready_for_review, converted_to_draft",
    "pull_request_review": "submitted, dismissed",
}
FAILS = []


def check(name, cond, detail=""):
    if not cond:
        FAILS.append(f"{name}: {detail}" if detail else name)


def read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def split_steps(code):
    """Return each step's text, split on the list dash under `steps:`."""
    body = code.partition("    steps:\n")[2]
    return [s for s in re.split(r"^      - ", body, flags=re.M) if s.strip()]


def run_script(step):
    """Return the dedented block under `run: |`, or an empty string."""
    return textwrap.dedent(step.partition("run: |\n")[2])


def check_triggers(text, code):
    on_block = code.partition("\non:\n")[2].partition("\npermissions:")[0]
    for event, types in EVENTS.items():
        check(f"{event} types", f"  {event}:\n    types: [{types}]\n" in on_block, on_block)
    check("workflow_dispatch is on", "  workflow_dispatch:" in on_block)
    check("schedule is commented out", "schedule:" not in code and re.search(r"^\s*# schedule:", text, re.M))
    check("no pull_request_target", bool(code) and "pull_request_target" not in code)


def check_safety(code):
    job_if = re.search(r"^    if: >-\n((?:      .*\n)+)", code, re.M)
    condition = " ".join(job_if.group(1).split()) if job_if else ""
    check("job condition tests the event name before the head repo", condition == FORK_IF, condition)
    check("one concurrency group per repo", "\nconcurrency:\n  group: project-sync-${{ github.repository }}\n" in code)
    check("waiting runs are kept", "\n  queue: max\n  cancel-in-progress: false\n" in code)
    rights = "\npermissions:\n  contents: read\n  issues: read\n  pull-requests: read\n\n"
    check("read-only rights", rights in code and code.count("permissions:") == 1)


def check_steps(steps):
    checkouts = [s for s in steps if "uses: actions/checkout@" in s]
    check("two checkouts", len(checkouts) == 2, str(len(checkouts)))
    config = [s for s in checkouts if "repository:" not in s]
    check("config comes from the default branch",
          len(config) == 1 and "ref: ${{ github.event.repository.default_branch }}\n" in config[0])
    tool = [s for s in checkouts if f"repository: {TOOL_REPO}\n" in s]
    sha = re.search(r"^\s+ref: ([0-9a-f]{40})$", tool[0], re.M) if tool else None
    check("tool checkout uses a full commit SHA", sha is not None)
    if sha:
        held = subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "-e", f"{sha.group(1)}:tools/project_sync.py"],
            capture_output=True,
        )
        check("pinned commit holds tools/project_sync.py", held.returncode == 0, sha.group(1))

    scripts = [s for s in steps if "run: |\n" in s]
    check("two run steps", len(scripts) == 2, str(len(scripts)))
    for step in scripts:
        check("no event expression in a run line", "${{" not in run_script(step))
        is_sync = "project_sync.py" in step
        check("board token only in the sync step", (BOARD_TOKEN in step) == is_sync)
        check("workflow token never in the sync step", ("${{ github.token }}" in step) != is_sync)
    return scripts


FAKE_GH = r'''#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
assert a[:2] == ["pr", "view"] and a[a.index("--repo") + 1] == os.environ["GITHUB_REPOSITORY"], a
assert a[a.index("--json") + 1] == "closingIssuesReferences", a
os.execvp("jq", ["jq", "-r", a[a.index("--jq") + 1], os.environ["FAKE_REFS"]])
'''
FAKE_SYNC = "import os, sys\nopen(os.environ['CALLS'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"


def ref(owner, name, number):
    return {"number": number, "repository": {"name": name, "owner": {"login": owner}}}


def run_steps(scripts, event, issue="", pr="", refs=()):
    """Run both scripts as the runner does; return (exit code, sync calls, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "bin").mkdir()
        gh = base / "bin" / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        tool = base / "yw-workflow" / "tools" / "project_sync.py"
        tool.parent.mkdir(parents=True)
        tool.write_text(FAKE_SYNC, encoding="utf-8")
        for name in ("calls", "output"):
            (base / name).write_text("", encoding="utf-8")
        (base / "refs").write_text(json.dumps({"closingIssuesReferences": list(refs)}), encoding="utf-8")
        env = dict(
            os.environ, PATH=f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}", GH_TOKEN="fake",
            GITHUB_EVENT_NAME=event, GITHUB_REPOSITORY="Org/App", GITHUB_OUTPUT=str(base / "output"),
            ISSUE=issue, PR=pr, CALLS=str(base / "calls"), FAKE_REFS=str(base / "refs"),
        )
        log = ""
        for script in scripts:
            proc = subprocess.run(["bash", "-e", "-c", script], cwd=tmp, env=env,
                                  capture_output=True, text=True, encoding="utf-8")
            log += proc.stdout + proc.stderr
            if proc.returncode:
                return proc.returncode, [], log
            numbers = re.findall(r"^numbers=(.*)$", (base / "output").read_text(encoding="utf-8"), re.M)
            env["NUMBERS"] = numbers[-1] if numbers else ""
        return 0, (base / "calls").read_text(encoding="utf-8").splitlines(), log


def check_behavior(steps):
    if not (shutil.which("bash") and shutil.which("jq")):
        print("project-sync-workflow-selftest: bash or jq is missing, the scripts were not run")
        return
    scripts = [run_script(s) for s in steps]
    one = "--config repo/.github/project-sync.json --issue {}".format
    full = ["--config repo/.github/project-sync.json"]
    refs = [ref("org", "app", 7), ref("org", "other", 8), ref("else", "app", 9), ref("Org", "App", 10)]
    cases = [
        ("issue event", dict(event="issues", issue="5"), [one(5)]),
        ("pull request event", dict(event="pull_request", pr="3", refs=refs), [one(7), one(10)]),
        ("review event", dict(event="pull_request_review", pr="3", refs=refs[:1]), [one(7)]),
        ("pull request with no issue", dict(event="pull_request", pr="3"), []),
        ("manual run", dict(event="workflow_dispatch"), full),
        ("scheduled run", dict(event="schedule"), full),
    ]
    for name, kwargs, want in cases:
        code, calls, log = run_steps(scripts, **kwargs)
        check(name, code == 0 and calls == want, f"exit {code}, calls {calls}, log {log}")


def check_docs(doc, skill):
    needs = {
        "owner approval": "owner",
        "config path": ".github/project-sync.json",
        "config names the repo": '"repo"',
        "secret name": "PROJECTS_SYNC_TOKEN",
        "pinned SHA": "git ls-remote",
        "missed events": "linked branch",
        "missed blockers": "blocker",
        "contents right for private repos": "`Contents`",
        "linkedBranches": "`linkedBranches`",
        "review events": "`pull_request_review`",
        "why review events are redundant": "`compute_status`",
    }
    for name, needle in needs.items():
        check(f"install doc: {name}", needle in doc)
    check("SKILL.md points at the install doc", "references/project-sync.md" in skill)


def check_parse(text):
    try:
        import yaml
    except ImportError:
        print("project-sync-workflow-selftest: PyYAML is missing, the parse was skipped")
        return
    data = yaml.safe_load(text) or {}
    jobs = data.get("jobs") or {}
    check("YAML parse finds one job with four steps",
          [len(j.get("steps") or []) for j in jobs.values()] == [4], str(jobs))
    print("project-sync-workflow-selftest: PyYAML parsed the template")


def main():
    text = read(REFS / "project-sync.yml")
    check("template exists", bool(text))
    code = "".join(ln for ln in text.splitlines(True) if not ln.lstrip().startswith("#"))
    check_triggers(text, code)
    check_safety(code)
    scripts = check_steps(split_steps(code))
    if len(scripts) == 2:
        check_behavior(scripts)
    check_docs(read(REFS / "project-sync.md"), read(ROOT / "skills" / "harden" / "SKILL.md"))
    check_parse(text)
    for item in FAILS:
        print(f"FAIL {item}")
    print(f"project-sync-workflow-selftest: {'FAILED ' + str(len(FAILS)) if FAILS else 'ok'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
