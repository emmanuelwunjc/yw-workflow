#!/usr/bin/env python3
"""Inline Python that starts a process in each round of a loop, for hooks/run-length-guard.py (#1123).

It parses the text and runs nothing. A loop over a fixed list of files is no seed loop.
It follows one step: a function of the same text that starts the process.
"""
import ast

LOOPS = (ast.For, ast.AsyncFor)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


def repeats(code, rules, many):
    """True when `code` has such a loop over seeds or of a fuzz run. `many(rounds)`: over the limit."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError):
        return False
    starts = _starter(nodes, rules)
    helpers = {n.name: n for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and starts(n)}
    for node in nodes:
        used = [helpers[n.id] for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in helpers]
        found = _loop(node, used, rules["pool_calls"]) if used or starts(node) else None
        if not found:
            continue
        values, variables = found
        rounds, numbers = _count(values)
        text = _text([node, *used])
        seeded = rules["seed_word"] in _text([*variables, *([values] if values else [])])
        repeated = numbers and any(word in text for word in (rules["seed_word"], *rules["fuzz_words"]))
        if many(rounds) and (seeded or repeated):
            return True
    return False


def _text(nodes):
    return " ".join(map(ast.unparse, nodes)).lower()


def _starter(nodes, rules):
    """A function: does a node hold a call that starts a process?"""
    calls, modules = rules["process_calls"], rules["process_modules"]
    named = {a.asname or a.name for n in nodes if isinstance(n, ast.Import) for a in n.names if a.name in modules}
    direct = {a.asname or a.name for n in nodes if isinstance(n, ast.ImportFrom) and n.module in modules
              for a in n.names if a.name in calls}

    def is_start(func):
        if isinstance(func, ast.Name):
            return func.id in direct
        return isinstance(func, ast.Attribute) and func.attr in calls and ast.unparse(func.value) in named

    return lambda node: any(isinstance(n, ast.Call) and is_start(n.func) for n in ast.walk(node))


def _loop(node, used, pool_calls):
    """(what the loop reads or None for `while`, the nodes that name its variable), or None for no loop."""
    if isinstance(node, LOOPS):
        return node.iter, [node.target]
    if isinstance(node, COMPREHENSIONS):
        return node.generators[0].iter, [node.generators[0].target]
    if isinstance(node, ast.While):
        return None, []
    if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in pool_calls and len(node.args) > 1:
        return node.args[1], [helper.args for helper in used]
    return None


def _count(values):
    """(how many rounds or None, True when the loop only counts)."""
    if values is None:
        return None, True
    ranged = isinstance(values, ast.Call) and ast.unparse(values.func) == "range"
    try:
        if ranged:
            return len(range(*map(ast.literal_eval, values.args))), True
        items = ast.literal_eval(values)
        return len(items), all(type(item) is int for item in items)
    except (ValueError, TypeError, OverflowError):
        return None, ranged
