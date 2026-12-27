#!/usr/bin/env python3
"""The shell lexer of hooks/no_write_scan.py (#922): command text to tokens.

A token is ["word", Word], ["op", text] or ["redir", text, Word]. A word holds
the tokens of each substitution inside it. The lexer follows quotes, comments,
heredocs, substitutions and arithmetic, because a shortcut there hides the next
line from the guard. It raises ScanError for text that it cannot follow.
"""
import re

from hook_io import SHELL_PREFIXES

MAX_DEPTH = 8
_OPERATOR = re.compile(r";;&|;;|;&|&&|\|\||\|&|&>>|&>|<<<|<<-|<<|<>|<&|>&|>>|>\||[;&|<>()]")
_REDIRECTS = ("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">&", ">>", ">|", "<", ">")


class ScanError(Exception):
    pass


class Word(str):
    """One shell word after its quotes are removed."""
    dyn = False   # an expansion or a glob: the text is not the value
    proc = False  # a process substitution
    quoted = False
    subs = ()     # the token lists of the substitutions inside it


class _Lexer:
    def __init__(self, text):
        self.s, self.i = text, 0

    def frame(self, closer=None, depth=0):
        """Tokens up to `closer`: ("word", Word), ("op", text) or ("redir", text, Word)."""
        if depth > MAX_DEPTH:
            raise ScanError("substitutions are nested too deep")
        items, heredocs = [], []
        buf, redirect, parens, cases = None, None, 0, 0

        def end_word():
            nonlocal buf, redirect, cases
            if buf is None:
                return
            word = Word("".join(buf["text"]))
            word.dyn = buf["dyn"] or bool(re.search(r"\{[^{}]*(?:,|\.\.)[^{}]*\}", buf["bare"]))
            word.subs, word.proc, word.quoted = tuple(buf["subs"]), buf["proc"], buf["quoted"]
            if redirect in ("<<", "<<-"):
                item = ["redir", "<<", Word("")]
                heredocs.append((str(word), redirect == "<<-", buf["quoted"], item))
                items.append(item)
            elif redirect:
                items.append(["redir", redirect, word])
            else:
                start = not items or items[-1][0] == "op" or items[-1][1] in SHELL_PREFIXES
                if start and buf["bare"] in ("case", "esac"):
                    cases = max(0, cases + (1 if word == "case" else -1))
                items.append(["word", word])
            buf, redirect = None, None

        def add(text="", bare="", dyn=False, quoted=False, subs=(), proc=False):
            nonlocal buf
            if buf is None:
                buf = {"text": [], "bare": "", "dyn": False, "quoted": False, "subs": [], "proc": False}
            buf["text"].append(text)
            buf["bare"] += bare
            buf["dyn"] |= dyn
            buf["quoted"] |= quoted
            buf["proc"] |= proc
            buf["subs"] += subs

        while self.i < len(self.s):
            c, two = self.s[self.i], self.s[self.i:self.i + 2]
            if two == "\\\n":
                self.i += 2
            elif c == "\\":
                add(self.s[self.i + 1:self.i + 2], quoted=True)
                self.i += 2
            elif c == "'":
                end = self.s.find("'", self.i + 1)
                if end < 0:
                    raise ScanError("a quote is not closed")
                add(self.s[self.i + 1:end], quoted=True)
                self.i = end + 1
            elif c == '"' or two == '$"':
                self.i += len(c if c == '"' else two)
                add(quoted=True, **self.quoted('"', depth))
            elif two == "$'":
                add(quoted=True, **self.ansi())
            elif c in "$`":
                part = self.expansion(depth)
                add(**part)
            elif c in " \t\r":
                end_word()
                self.i += 1
            elif c == "#" and buf is None:
                end = self.s.find("\n", self.i)
                self.i = len(self.s) if end < 0 else end
            elif c == "\n":
                end_word()
                if redirect:
                    raise ScanError("a redirection has no target")
                items.append(["op", "\n"])
                self.i += 1
                self.bodies(heredocs, closer, depth)
            elif two in ("<(", ">("):
                self.i += 2
                add("<()", dyn=True, proc=True, subs=(self.frame(")", depth + 1),))
            elif two == "((" and buf is None and (inner := self.arithmetic(self.i + 2, depth)) is not None:
                add("((", dyn=True, subs=inner)
                end_word()
            elif found := _OPERATOR.match(self.s, self.i):
                op = found[0]
                if op in _REDIRECTS:
                    if buf is not None and "".join(buf["text"]).isdigit() and not buf["quoted"]:
                        buf = None  # the file descriptor in `2>`
                    end_word()
                    redirect = op
                else:
                    end_word()
                    if redirect:
                        raise ScanError("a redirection has no target")
                    if op == "(":
                        parens += 1
                    elif op == ")" and parens:
                        parens -= 1
                    elif op == ")" and closer == ")" and not cases:
                        if heredocs:
                            raise ScanError("a heredoc is not closed")
                        self.i += 1
                        return items
                    items.append(["op", {";;": ";", ";&": ";", ";;&": ";", "|&": "|"}.get(op, op)])
                self.i += len(op)
            else:
                add(c, bare=c, dyn=c in "*?[")
                self.i += 1
        end_word()
        if closer or heredocs or redirect:
            raise ScanError("a substitution, heredoc or redirection is not closed")
        return items

    def quoted(self, end, depth):
        """The inside of "..." (or of an unquoted heredoc, `end` None)."""
        text, subs, dyn = [], [], False
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == end:
                self.i += 1
                return {"text": "".join(text), "subs": tuple(subs), "dyn": dyn}
            if c == "\\":
                nxt = self.s[self.i + 1:self.i + 2]
                text.append("" if nxt == "\n" else nxt if nxt and nxt in '$`"\\' else "\\" + nxt)
                self.i += 2
            elif c in "$`":
                part = self.expansion(depth, True)
                text.append(part.get("text", ""))
                subs += part.get("subs", ())
                dyn |= part.get("dyn", False)
            else:
                text.append(c)
                self.i += 1
        if end:
            raise ScanError("a quote is not closed")
        return {"text": "".join(text), "subs": tuple(subs), "dyn": dyn}

    def ansi(self):
        """$'...'. An escape that stands for another character makes the word unreadable."""
        found = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.DOTALL).match(self.s, self.i)
        if not found:
            raise ScanError("a quote is not closed")
        self.i = found.end()
        return {"text": re.sub(r"""\\(['"\\?])""", r"\1", found[1]),
                "dyn": bool(re.search(r"""\\[^'"\\?]""", found[1]))}

    def expansion(self, depth, double=False):
        """`...`, $(...), $((...)), ${...} or $name, from the current position.
        `double`: it stands in double quotes, a heredoc body or arithmetic."""
        if self.s[self.i] == "`":
            found = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL).match(self.s, self.i)
            if not found:
                raise ScanError("a backtick is not closed")
            self.i = found.end()
            inner = re.sub(r"\\([`$\\])", r"\1", found[1])
            return {"text": "``", "dyn": True, "subs": (_Lexer(inner).frame(None, depth + 1),)}
        if self.s.startswith("$((", self.i) and (inner := self.arithmetic(self.i + 3, depth)) is not None:
            return {"text": "$(())", "dyn": True, "subs": inner}
        if self.s.startswith("$(", self.i):
            self.i += 2
            return {"text": "$()", "dyn": True, "subs": (self.frame(")", depth + 1),)}
        if self.s.startswith("${", self.i):
            return self.braced(depth + 1, double)
        found = re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*#?$!-])?").match(self.s, self.i)
        self.i = found.end()
        return {"text": found[0], "dyn": len(found[0]) > 1}

    def braced(self, depth, double):
        """${...}. A `}` inside quotes does not end it. In double quotes, a single quote is
        plain text to zsh and can be a quote to bash, so only a pair that both read alike passes."""
        if depth > MAX_DEPTH:
            raise ScanError("substitutions are nested too deep")
        start, subs = self.i, []
        self.i += 2
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "}":
                self.i += 1
                return {"text": self.s[start:self.i], "dyn": True, "subs": tuple(subs)}
            if c == "\\":
                self.i += 2
            elif c == "'" and double:
                pair = re.compile(r"""'[^'"`$\\{}]*'""").match(self.s, self.i)
                if not pair:
                    raise ScanError("shells read a single quote inside \"${...}\" in different ways")
                self.i = pair.end()
            elif c == "'":
                end = self.s.find("'", self.i + 1)
                self.i = len(self.s) if end < 0 else end + 1
            elif not double and self.s.startswith("$'", self.i):
                self.ansi()
            elif c == '"':
                self.i += 1
                subs += self.quoted('"', depth)["subs"]
            elif c in "$`":
                subs += self.expansion(depth, double).get("subs", ())
            else:
                self.i += 1
        raise ScanError("a ${ is not closed")

    def arithmetic(self, start, depth):
        """The substitutions of the arithmetic that begins at `start`, or None when the
        text is not arithmetic. A `<<` in it is a shift, not a heredoc. As in the shell,
        the `)` that closes the inner `(` must come right before the last one."""
        level, at = 2, start
        while at < len(self.s):
            level += {"(": 1, ")": -1}.get(self.s[at], 0)
            if level == 1 and self.s[at] == ")":
                break
            at += 1
        if self.s[at:at + 2] != "))":
            return None
        inner, subs = _Lexer(self.s[start:at]), []
        while inner.i < len(inner.s):
            if inner.s[inner.i] in "$`":
                subs += inner.expansion(depth + 1, True).get("subs", ())
            else:
                inner.i += 1
        self.i = at + 2
        return tuple(subs)

    def bodies(self, heredocs, closer, depth):
        """Read the bodies that wait for this line end. A quoted delimiter keeps the body as text."""
        while heredocs:
            delim, strip, literal, item = heredocs.pop(0)
            lines = []
            while True:
                if self.i >= len(self.s):
                    raise ScanError("a heredoc is not closed")
                end = self.s.find("\n", self.i)
                end = len(self.s) if end < 0 else end
                line = self.s[self.i:end]
                bare = line.lstrip("\t") if strip else line
                if bare == delim:
                    self.i = end + 1
                    break
                if closer == ")" and bare.startswith(delim + ")"):
                    self.i += len(line) - len(bare) + len(delim)
                    break
                lines.append(bare)
                self.i = end + 1
            body = "\n".join(lines)
            if literal:
                item[2] = Word(body)
            else:
                part = _Lexer(body).quoted(None, depth)
                item[2] = Word(part["text"])
                item[2].subs, item[2].dyn = part["subs"], part["dyn"]


def lex(text, depth=0):
    """The tokens of one command text."""
    return _Lexer(text).frame(None, depth)
