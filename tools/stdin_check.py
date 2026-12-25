"""Find hook code that reads standard input as text. check-repo.py uses this.

Read hook input with `hook_io.read_input()`, which reads it as UTF-8. A program
that cannot import that file reads `sys.stdin.buffer` and decodes the bytes.
"""
import re
from pathlib import Path

# The one file that may name sys.stdin as text: it holds the shared read.
ALLOWED = {"hooks/hook_io.py"}
_TEXT_READ = re.compile(r"\bsys\.stdin\b(?!\.buffer\b)")


def text_reads(root: Path) -> list:
    """`path:line` for each such read in hooks/ and agy/hook.py."""
    found = []
    for path in [root / "agy" / "hook.py", *sorted((root / "hooks").glob("*.py"))]:
        name = path.relative_to(root).as_posix()
        if name in ALLOWED or not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _TEXT_READ.search(line):
                found.append("%s:%d" % (name, number))
    return found
