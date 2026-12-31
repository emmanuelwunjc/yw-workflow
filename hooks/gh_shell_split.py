#!/usr/bin/env python3
"""Read shell text into simple commands, in the order bash runs them.

One scanner reads the text, so quotes, comments, here-documents, substitutions,
groups and `case` share one state. `gh_shell_lex.py` reads the words.

`split_commands(text)` returns one `(items, heredocs)` for each reading of the text.
Most text has one reading. Text that the shell families read differently has two or three.
An item is `(words, op_before, op_after)`. A group is wrapped in the markers
`("(", None, None)`, or `("$(", None, None)` for a substitution, and `(")", None, None)`.
Text after an unterminated quote is dropped. The commands before it are kept.
"""
from __future__ import annotations
import re

from gh_shell_lex import Lexer

_REDIRS = ("&>>", "&>", "<<<", "<<-", "<<", ">>", ">|", ">&", "<&", "<>", ">", "<")
_ARM_ENDS = (";;&", ";;", ";&")
_JOINS = ("&&", "||", "|", "|&")
_CONT = r"(?:\\\n)*"  # a line continuation can split a word or an operator
_OP = re.compile("|".join(_CONT.join(map(re.escape, op)) for op in sorted(
    (*_REDIRS, *_ARM_ENDS, "&&", "||", "|&", ";", "|", "&", "\n", "(", ")"), key=len, reverse=True)))
# Unquoted words that stand in front of a command, or close a compound command.
_KEYWORDS = frozenset({"{", "}", "!", "time", "if", "then", "elif", "else", "fi", "while", "until",
                       "do", "done", "esac"})
_ESAC = re.compile(_CONT.join("esac") + _CONT + r"(?![^\s;&|()<>])")
# bash 5.3, bash 3.2 and zsh. The table is in `gh_shell_lex.py`.
_FAMILIES = ({"pairs": True, "modern": True}, {"pairs": True, "modern": False}, {"pairs": False, "modern": False})
# A block can follow the name in `function NAME` or `coproc NAME`.
_BLOCKS = frozenset({"{", "if", "while", "until", "case"})


class Redir(str):
    """An unquoted redirection operator. A quoted `>` or `<<` stays a plain `str`."""


class _Scanner(Lexer):
    def case(self):
        """Read `case WORD in PATTERN) LIST ;; ... esac`. A pattern `)` closes no group."""
        self.skip()
        yield self.word()
        self.skip(newlines=True)
        yield self.word()  # `in`
        while True:
            self.skip(newlines=True)
            if self.i >= len(self.text):
                return
            if self.text.startswith("(", self.i):
                self.i += 1
            elif (m := _ESAC.match(self.text, self.i)):
                self.i = m.end()
                return
            while True:  # the patterns, up to their `)`
                self.skip()
                if self.text.startswith(")", self.i):
                    self.i += 1
                    break
                mark = self.i
                if self.text.startswith("|", self.i):
                    self.i += 1
                else:
                    yield self.word()
                if self.i == mark:
                    raise ValueError("unreadable case pattern")
            if (yield self.commands(closer="esac")) == "esac":
                return

    def commands(self, closer=None):
        """Read commands up to the end of the text, or through `closer`.

        `closer` is `)` for a group, `}` for `${ list; }`, or `esac` for one arm of a `case`."""
        cur, before, start, braces, named = [], None, len(self.items), [], None
        while True:
            self.skip()
            if self.i >= len(self.text):
                break
            if closer == "}" and self.text[self.i] == "}" and not cur:
                self.i += 1  # as a first word it closes, whatever comes after it
                if not braces:
                    return closer
                start, named = braces.pop(), None
                continue
            m = None if self.text.startswith(("<(", ">("), self.i) else _OP.match(self.text, self.i)
            if not m:
                value, bare = yield self.word()
                if bare and value in _BLOCKS and (named == "function" or named and len(cur) == 1):
                    cur.clear()  # the words so far are the name
                    named = None
                if bare and not cur:
                    if value == closer and not braces:
                        return closer
                    if value in ("function", "coproc"):
                        named = value
                        self.skip()
                        if value == "function" and not self.text.startswith("{", self.i):
                            name, _ = yield self.word()  # a keyword can be a name
                            cur.append(name)
                        continue
                    if value == "{":
                        braces.append(start)
                    elif value == "}" and braces:  # `{ a; b; } &` is one list
                        start = braces.pop()
                    if value in _KEYWORDS:
                        named = None
                        continue
                    if value == "case":
                        yield self.case()
                        before = "esac"
                        continue
                cur.append(value)
                continue
            op = m[0].replace("\\\n", "")
            if self.text.startswith("((", self.i) and (yield self.arithmetic()):
                continue
            self.i = m.end()
            if op in _REDIRS:
                cur.append(Redir(op))
                if op in ("<<", "<<-"):
                    cur.append((yield self.heredoc(strip_tabs=op == "<<-")))
                continue
            header = False
            if op == "(":
                self.skip()
                header = bool(cur) and self.text.startswith(")", self.i)  # `name()`: a function header
            joined = op == "\n" and not cur and before in _JOINS  # a newline after `&&`, `||` or `|` goes on
            if cur:
                self.items.append((cur, before, ")" if header else op))
                cur = []
            named = None
            if header:
                self.i += 1
                before = ")"
            elif op == "(":
                self.items.append(("(", None, None))
                yield self.commands(closer=")")
                self.items.append((")", None, None))
                before = ")"
            elif op == "\n":
                if not joined:
                    before, start = op, len(self.items)
                self.i = self.bodies(self.i)
            else:
                before = op
                if op == "&":  # bash runs the whole `a && b &` list in a subshell
                    self.items.insert(start, ("(", None, None))
                    self.items.append((")", None, None))
                if op in (";", "&", *_ARM_ENDS):
                    start = len(self.items)
                if op == ")" and closer == ")":
                    return ")"
                if op in _ARM_ENDS and closer == "esac":
                    return op
        if cur:
            self.items.append((cur, before, None))
        return None


def _flat(items):
    """The items in order, with each nested list replaced by its items."""
    flat, open_lists = [], [iter(items)]
    while open_lists:
        for item in open_lists[-1]:
            if isinstance(item, list):
                open_lists.append(iter(item))
                break
            flat.append(item)
        else:
            open_lists.pop()
    return flat


def split_commands(text):
    """Split shell text into a list of readings. Each one is `(items, heredocs)`."""
    readings, done = [], []
    for family in _FAMILIES:
        if any(all(getattr(old, name) == family[name] for name in old.differs) for old in done):
            continue  # an earlier reading met no place that this family reads differently
        scanner = _Scanner(text, **family)
        items = scanner.items  # an error can leave the scanner in a nested list
        try:
            scanner.drive(scanner.commands())
        except ValueError:
            pass
        scanner.bodies(len(scanner.text))
        readings.append((_flat(items), scanner.heredocs))
        done.append(scanner)
    return readings
