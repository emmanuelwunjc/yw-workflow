#!/usr/bin/env python3
"""Can an inline Python program write a file? Used by bot_delegation_shell.py (stdlib, 3.9+).

A program comes from `python -c` or from a heredoc. The patterns read its text, and
_calls() reads what the parser sees, so blanks and import forms make no difference.

`.replace(` counts as a write unless the whole program is text-only: it can reach
only text, containers, sys std streams, re and json. No object in that set has a
`replace` that writes. Everything unknown counts as a write.
"""
import ast
import builtins
import functools
import re
import textwrap
from pathlib import Path

# A string that starts with the path of the code folder. The two names are the home folder and the real code folder.
CODE_STRING = r"""['"](?:(?:~|\$\{?HOME\}?|%s)/code|%s)(?:/|['"])"""
# Two patterns for `open(..., "w`: finditer() reads each part once, so the time stays linear.
OPEN_RE = re.compile(r"\bopen\s*\(([^)]*)")
MODE_RE = re.compile(r",\s*['\"][wax+]")
OTHER_WRITE_RE = re.compile(
    r"\.(?:write_text|write_bytes|unlink|rmdir|mkdir|rename)\s*\(|"
    r"\b(?:os\.remove|os\.unlink|os\.rename|os\.replace|shutil\.(?:rmtree|move|copy))\b"
)
DOT_REPLACE_RE = re.compile(r"\.replace\s*\(")
MODULE_WRITES = {
    "os": frozenset(
        "remove unlink rename renames replace rmdir removedirs mkdir makedirs truncate link symlink".split()
    ),
    "shutil": frozenset("rmtree move copy copy2 copyfile copytree".split()),
}
WRITE_MODE_RE = re.compile(r"[rbtU]*[wax+][rwaxbtU+]*")
VARIABLE_RE = re.compile(r"\$(?:\w+|\{\w+\})")  # a shell variable outside quotes is no Python
# In a heredoc with a plain tag, the shell runs these and puts their output in the program.
INNER_COMMAND_RE = re.compile(r"\$\([^()]*(?:\([^()]*\)[^()]*)*\)|`[^`]*`")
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


def _from_import(node, imported):
    """True for an imported name, or for a part of one, e.g. `io.open` or `Path.replace`."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id in imported


def _opens_to_write(call, path_first, openers):
    """True when the call is `open` with a mode that writes, or with a mode that is not plain text."""
    method = isinstance(call.func, ast.Attribute)
    if not _is_open(call.func, openers):
        return False
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return True  # `open(*args)` can hold any mode
    # The mode comes second in `open(path, "w")` and first in `path.open("w")`.
    modes = [k.value for k in call.keywords if k.arg == "mode"] + call.args[1:2]
    if method and getattr(call.func.value, "id", "") not in path_first:
        modes += call.args[:1]
    if any(not isinstance(mode, ast.Constant) for mode in modes):
        return True
    texts = [str(mode.value) for mode in modes + call.args[:method] if isinstance(mode, ast.Constant)]
    return any(WRITE_MODE_RE.fullmatch(text) for text in texts)


def _moves_a_file(call, imported):
    """True when `x.replace(...)` can be the one of a path. The one of a text has two or three arguments."""
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "replace":
        return False
    if _from_import(call.func.value, imported):  # e.g. `Path.replace(a, b)`
        return True
    names = {k.arg for k in call.keywords}
    return len(call.args) == 1 or bool(names & {None, "target"}) or any(isinstance(a, ast.Starred) for a in call.args)


def _path_first(nodes):
    """Return the names that stand only for a module. `io.open(x)` gets a path first, `x.open(y)` can get the mode first."""
    names, others = set(), set()
    for n in nodes:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:  # `from x import y` can give a path. The image module is common, so it has a rule.
                module = isinstance(n, ast.Import) or (n.module, a.name) == ("PIL", "Image")
                (names if module else others).add(a.asname or a.name.partition(".")[0])
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            others.add(n.id)
        elif isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load):
            others.add(getattr(n.value, "id", ""))  # `io.open = x`
        elif not isinstance(n, (ast.alias, ast.keyword)):  # an argument, a function, a class, `except ... as name`, or a name in a `case`
            others.update(str(getattr(n, field, "")) for field in ("arg", "name", "rest"))
    return set() if "*" in others else names - others


def _is_open(node, openers):
    return getattr(node, "attr", "") == "open" or getattr(node, "id", "") in openers


def _nodes(code):
    """Return the parts of the program, or None when it does not parse."""
    try:
        return list(ast.walk(ast.parse(textwrap.dedent(VARIABLE_RE.sub("_", code)))))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


@functools.lru_cache(maxsize=64)
def _calls(code):
    """Return (a call writes, a `.replace` call can move a file), or None when the code does not parse."""
    nodes = _nodes(code) or _nodes(INNER_COMMAND_RE.sub("_", code))
    if not nodes:
        return None
    modules, imported, openers, writes = {}, set(), {"open"}, False
    for n in nodes:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            imported.update(a.asname or a.name.partition(".")[0] for a in n.names)
        if isinstance(n, ast.Import):
            modules.update((a.asname or a.name, MODULE_WRITES[a.name]) for a in n.names if a.name in MODULE_WRITES)
        elif isinstance(n, ast.ImportFrom):
            openers.update(a.asname or a.name for a in n.names if a.name == "open")
            writes = writes or any(a.name in {"*", *MODULE_WRITES[n.module]} for a in n.names if n.module in MODULE_WRITES)
    modules = {**MODULE_WRITES, **modules}
    calls = [n for n in nodes if isinstance(n, ast.Call)]
    called, path_first = {id(call.func) for call in calls}, _path_first(nodes)
    # `o = open` or `o = path.open`: the calls of `o` can then have any mode.
    writes = writes or any(_is_open(n, openers) and id(n) not in called for n in nodes)
    writes = writes or any(_opens_to_write(call, path_first, openers) for call in calls) or any(
        n.attr in modules.get(getattr(n.value, "id", ""), ()) for n in nodes if isinstance(n, ast.Attribute)
    )
    return writes, any(_moves_a_file(call, imported) for call in calls)


def _opens_in_text(code):
    """True when the text has `open(..., "w`, or a file name in that place that starts with such a letter."""
    return any(MODE_RE.search(part[1]) for part in OPEN_RE.finditer(code))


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
    if OTHER_WRITE_RE.search(code) or _opens_in_text(code) or (_calls(code) or (False,))[0]:
        return True
    hits = len(DOT_REPLACE_RE.findall(code))
    if not hits:
        return False
    # Every textual `.replace(` must be a real call that the parser saw.
    return not (_is_the_program(args, code, command) and _text_only_replace_calls(code) == hits)


def heredoc_may_write(code):
    """True when the program `code` from a heredoc may write a file.

    Most programs that only read use `.replace` on text, so here only the forms that can move a file count.
    """
    if OTHER_WRITE_RE.search(code):
        return True
    calls = _calls(code)
    return any(calls) if calls else _opens_in_text(code) or bool(DOT_REPLACE_RE.search(code))


def program_writes(programs, args, folder, helpers):
    """True when a heredoc body that Python runs may write into ~/code/*."""
    if not programs:
        return False
    resolve_path, is_under, croot, *_ = helpers
    near = any(is_under(resolve_path(path, folder), croot) for path in (".", *args))
    code_string = re.compile(CODE_STRING % (re.escape(str(Path.home())), re.escape(str(croot))))
    return any((near or code_string.search(program)) and heredoc_may_write(program) for program in programs)
