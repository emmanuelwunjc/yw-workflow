#!/usr/bin/env python3
"""Can inline `python -c` code write a file? Used by bot_delegation_shell.py (stdlib, 3.9+).

`.replace(` counts as a write unless the whole program is text-only: it can reach
only text, containers, sys std streams, re and json. No object in that set has a
`replace` that writes. Everything unknown counts as a write.
"""
import ast
import builtins
import re

OTHER_WRITE_RE = re.compile(
    r"\bopen\s*\([^)]*,\s*['\"][wax+]|"
    r"\.(?:write_text|write_bytes|unlink|rmdir|mkdir|rename)\s*\(|"
    r"\b(?:os\.remove|os\.unlink|os\.rename|os\.replace|shutil\.(?:rmtree|move|copy))\b"
)
DOT_REPLACE_RE = re.compile(r"\.replace\s*\(")
# The flags accepted before and with -c.
SAFE_FLAG_RE = re.compile(r"-[BEIOPSbdqsuv]+")
PLAIN_C_RE = re.compile(r"-[BEIOPSbdqsuv]*c")
# The only command shape that is narrowed: [cd D &&] [git show R:P | or cat F |] python3 -c CODE.
# Every other command keeps the stricter verdict.
_P = r"[A-Za-z0-9_./~:+@-]+"
COMMAND_RE = re.compile(
    rf"[ \t\n]*(?:cd {_P} && )?(?:(?:git (?:-C {_P} )?show {_P}:{_P}|cat {_P}) \| )?"
    r"""python3(?: -[BEIOPSbdqsuv]+)*? -[BEIOPSbdqsuv]*c (?:'[^']*'|"[^"$`\\]*")[ \t\n]*"""
)
TEXT_IMPORTS = frozenset({"sys", "re", "json"})
TEXT_BUILTINS = frozenset(
    "abs all any bool bytes dict enumerate float int isinstance len list max min "
    "print range repr reversed set sorted str sum tuple zip".split()
)
TEXT_ATTRS = frozenset(
    "stdin stdout stderr buffer read readline readlines write flush argv exit "
    "replace split rsplit splitlines partition rpartition strip lstrip rstrip lower upper "
    "startswith endswith count find index join decode encode isdigit "
    "search match fullmatch findall finditer sub compile escape group groups "
    "loads dumps load get keys values items append".split()
)
TEXT_NODES = (
    ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.For, ast.If, ast.comprehension,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.IfExp, ast.Name,
    ast.Constant, ast.Attribute, ast.Call, ast.keyword, ast.Starred, ast.Subscript, ast.Slice,
    ast.Tuple, ast.List, ast.Set, ast.Dict, ast.JoinedStr, ast.FormattedValue, ast.BinOp,
    ast.BoolOp, ast.UnaryOp, ast.Compare, ast.Import, ast.alias,
    ast.expr_context, ast.operator, ast.boolop, ast.unaryop, ast.cmpop,
)


def _text_only_replace_calls(code):
    """Number of `x.replace(...)` calls in a text-only program, or -1 if it is not one."""
    # Judge only source that reaches the interpreter exactly as parsed here.
    if "$" in code or "`" in code or re.search(r"\\[\r\n]|coding[:=]", code):
        return -1
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return -1
    stored = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    names = (stored - set(dir(builtins))) | TEXT_IMPORTS | TEXT_BUILTINS
    calls = 0
    for n in nodes:
        if not isinstance(n, TEXT_NODES):
            return -1
        if isinstance(n, ast.Import) and any(a.asname or a.name not in TEXT_IMPORTS for a in n.names):
            return -1
        if isinstance(n, ast.Name) and (n.id.startswith("_") or n.id not in names):
            return -1
        if isinstance(n, ast.keyword) and (n.arg or "").startswith("_"):
            return -1
        if isinstance(n, ast.Attribute) and (n.attr not in TEXT_ATTRS or not isinstance(n.ctx, ast.Load)):
            return -1
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "replace":
            calls += 1
    return calls


def _is_the_program(args, code, command):
    """True when `code` is surely what Python runs: safe flags, a plain -c, then `code`."""
    # Plain ASCII commands of the one shape only.
    if "<<" in command or not command.isascii() or not COMMAND_RE.fullmatch(command):
        return False
    i = 0
    while i < len(args) and SAFE_FLAG_RE.fullmatch(args[i]):
        i += 1
    return i + 1 < len(args) and bool(PLAIN_C_RE.fullmatch(args[i])) and args[i + 1] == code


def python_may_write(args, code, command):
    """True when the `-c` program `code` may write a file.

    `args` are the interpreter's arguments. `command` is the whole shell command
    as typed, or "" when `code` came from a nested shell.
    """
    if OTHER_WRITE_RE.search(code):
        return True
    hits = len(DOT_REPLACE_RE.findall(code))
    if not hits:
        return False
    # Every textual `.replace(` must be a real call that the parser saw.
    return not (_is_the_program(args, code, command) and _text_only_replace_calls(code) == hits)
