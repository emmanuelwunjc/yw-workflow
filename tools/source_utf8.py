"""Find a text read that names no encoding. tools/check-repo.py runs this (#946).

In Python files: a call that starts a program in text mode, open() of a text file
for reading, and read_text(), each with no `encoding`. In shell files: the same
calls in embedded Python, and `sys.stdin` read as text. Writes are not checked.
Tests are excluded. Self-test: hooks/tests/source-utf8-selftest.py.
"""
import ast
from pathlib import Path
import re
import warnings

import stdin_check

FOLDERS = ("hooks", "tools", "agy", "orca", "skills", ".github")
# The calls that stay: (file, function) -> (number of calls, reason).
# A shell file has no function name, so its entry uses "".
KEPT = {
    ("agy/installed.py", "kept_python"): (1, "reads one digit"),
    ("skills/space-cleanup/live_limit.py", "free_memory"): (1, "reads numbers from a system tool"),
    ("tools/run_tests_parallel.py", "run"): (1, "reads test output, not gh, git or orca"),
    ("skills/gcp-cost-audit/cost.sh", ""): (3, "reads gcloud or bq output in the system encoding"),
    ("skills/needs-you/ask.sh", ""): (2, "the script runs this Python with PYTHONUTF8=1"),
}
_STARTERS = {"run", "Popen", "check_output", "check_call", "call"}
_TEXT_MODE = ("text", "universal_newlines", "errors")
_SHELL_CALL = re.compile(r"(?:\b(?:subprocess|sp|io|os|codecs)\.|\.)?"
                         r"\b(?:run|Popen|check_output|check_call|call|open|fdopen|read_text)\(")


def _is(node, *values) -> bool:
    return isinstance(node, ast.Constant) and node.value in values


def _form(call: ast.Call):
    """What is wrong with this call, or None."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    keywords = {k.arg: k.value for k in call.keywords}
    if "encoding" in keywords and not _is(keywords["encoding"], None):
        return None
    if name in _STARTERS:
        text = any(k in keywords and not _is(keywords[k], False, None) for k in _TEXT_MODE)
        return "a program started in text mode" if text else None
    if name == "read_text":
        return None if call.args else "read_text()"
    if name not in ("open", "fdopen"):
        return None
    owner = getattr(func.value, "id", "") if isinstance(func, ast.Attribute) else None
    if owner == "os" and name == "open":
        return None
    # path.open(mode) takes the mode first. open(), io.open() and os.fdopen() take it second.
    first = 0 if owner not in (None, "io", "os", "codecs") else 1
    mode = keywords.get("mode") or (call.args[first] if len(call.args) > first else None)
    if mode is not None and isinstance(mode, ast.Constant):
        value = str(mode.value)
        if "b" in value or not ("r" in value or "+" in value):
            return None
    return "%s() of a text file" % name


def _python_calls(tree, function=""):
    """(function, line, form) for each refused call."""
    for node in ast.iter_child_nodes(tree):
        inner = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
        if isinstance(node, ast.Call) and _form(node):
            yield function, node.lineno, _form(node)
        yield from _python_calls(node, inner)


def _first_call(text: str):
    """The call at the start of `text`: the shortest prefix that parses, or None."""
    for end in re.finditer(r"\)", text[:2000]):
        try:
            return ast.parse(text[:end.end()], mode="eval").body
        except SyntaxError:
            pass
    return None


def _shell_reads(source: str):
    """("", line, form) for each refused read in the Python that a shell file holds."""
    # Comment lines go blank. `\"` is a quote in Python inside a double-quoted shell string.
    text = "\n".join("" if line.lstrip().startswith("#") else line
                     for line in source.split("\n")).replace('\\"', '"')
    for match in _SHELL_CALL.finditer(text):
        start = match.group()
        prefix = "_" if start.startswith(".") else ""
        call = _first_call(prefix + text[match.start():])
        form = "a call that cannot be read" if call is None else _form(call)
        if form:
            yield "", text.count("\n", 0, match.start()) + 1, form
    for number, line in enumerate(text.split("\n"), 1):
        for _ in stdin_check.TEXT_READ.finditer(line):
            yield "", number, "standard input read as text"


def _reads(path: Path, rel: str):
    data = path.read_bytes()
    first = data.split(b"\n", 1)[0] if data.startswith(b"#!") else b""
    if path.suffix == ".py" or b"python" in first:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return _python_calls(ast.parse(data))
    if path.suffix in (".sh", ".bash", ".zsh") or b"sh" in first or (
            rel.startswith(".github/") and path.suffix in (".yml", ".yaml")):
        return _shell_reads(data.decode("utf-8", errors="replace"))
    return ()


def _is_test(rel: Path) -> bool:
    return ("tests" in rel.parts or rel.name.startswith(("test_", "test-"))
            or "testkit" in rel.name)


def problems(root: Path, kept=None) -> list:
    """`path:line function form` for each refused read, and each stale list entry."""
    kept = KEPT if kept is None else kept
    found = {}
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*")):
            rel = path.relative_to(root)
            if path.is_symlink() or not path.is_file() or _is_test(rel):
                continue
            name = rel.as_posix()
            for function, line, form in _reads(path, name):
                found.setdefault((name, function), []).append(
                    "%s:%d %s %s" % (name, line, function, form))
    out = []
    for key in sorted(set(found) | set(kept)):
        lines, listed = found.get(key, []), kept.get(key, (0, ""))[0]
        if len(lines) != listed:
            out += lines or ["%s %s is on the list of calls that stay and has none" % key]
    return out


def result(root: Path) -> tuple:
    """(name, ok, detail) for tools/check-repo.py."""
    refused = problems(root)
    return "each text read names an encoding (tools/source_utf8.py)", not refused, "; ".join(refused)
