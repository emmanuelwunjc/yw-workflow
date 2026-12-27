#!/usr/bin/env python3
"""Refuse a Python form that needs a later Python than README.md names (#1191).

Usage: python3 tools/python_floor.py [repo folder]

The version comes from this sentence in README.md:
    The hooks, tools and self-tests need Python <major>.<minor> or later.
It reads each tracked file that ends in .py or has a python shebang.
Self-test: hooks/tests/python-floor-selftest.py.

Known limit: it knows a fixed list of forms. A newer library call outside the
list passes. Only a run on the lowest Python proves the rest.
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
import warnings

SENTENCE = re.compile(r"The hooks, tools and self-tests need Python (\d+)\.(\d+) or later\.")
# (called name, keyword): the first version that has the keyword.
KEYWORDS = {("write_text", "newline"): (3, 10),
            ("TemporaryDirectory", "ignore_cleanup_errors"): (3, 10)}


def _unions(tree):
    """Each `X | Y` that Python evaluates because the file has no `annotations` future import."""
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            if any(alias.name == "annotations" for alias in node.names):
                return
    for node in ast.walk(tree):
        if isinstance(node, (ast.arg, ast.AnnAssign)):
            annotation = node.annotation
        else:
            annotation = getattr(node, "returns", None)
        for part in ast.walk(annotation) if annotation else ():
            if isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr):
                yield part.lineno


def _forms(tree, source):
    """(line, form, first version) for each form of the list."""
    lines = source.split("\n")
    for line in _unions(tree):
        yield line, "X | Y in an annotation", (3, 10)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            for keyword in node.keywords:
                if (name, keyword.arg) in KEYWORDS:
                    yield node.lineno, "%s(%s=)" % (name, keyword.arg), KEYWORDS[name, keyword.arg]
        elif (isinstance(node, ast.Attribute) and node.attr == "chdir"
              and getattr(node.value, "id", "") == "contextlib"
              or isinstance(node, ast.ImportFrom) and node.module == "contextlib"
              and any(alias.name == "chdir" for alias in node.names)):
            yield node.lineno, "contextlib.chdir", (3, 11)
        # Below 3.12 the parse refuses this form, and node positions in f-strings are wrong.
        elif (sys.version_info >= (3, 12) and isinstance(node, ast.FormattedValue)
              # The lines come first: get_source_segment splits the whole file at each call.
              and "\\" in "".join(lines[node.lineno - 1:node.end_lineno])
              and "\\" in ast.get_source_segment(source, node.value)):
            yield node.lineno, "a backslash in an f-string expression", (3, 12)


def _python_files(root):
    """(name, bytes) of each tracked Python file."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    for name in listed.stdout.decode("utf-8").split("\0"):
        path = root / name
        if not name or path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        first = data.split(b"\n", 1)[0]
        if path.suffix == ".py" or first.startswith(b"#!") and b"python" in first:
            yield name, data


def problems(root, floor) -> list:
    """`name:line reason` for each file that needs a Python later than `floor`."""
    out = []
    for name, data in _python_files(root):
        try:
            source = importlib.util.decode_source(data)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(source, feature_version=floor)
        except (SyntaxError, ValueError) as why:
            out.append("%s:%s does not parse as Python %d.%d: %s"
                       % (name, getattr(why, "lineno", 0), *floor, why))
            continue
        out += ["%s:%d %s needs Python %d.%d" % (name, line, form, *since)
                for line, form, since in _forms(tree, source) if since > floor]
    return out


def main(argv) -> int:
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[1]
    found = SENTENCE.search((root / "README.md").read_text(encoding="utf-8"))
    if not found:
        print("python_floor: README.md has no sentence that matches %r" % SENTENCE.pattern, file=sys.stderr)
        return 1
    refused = problems(root, (int(found[1]), int(found[2])))
    print("\n".join(refused) or "python_floor: each tracked Python file passes")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
