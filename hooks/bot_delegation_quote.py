#!/usr/bin/env python3
"""Quoted text, text in backticks and continued lines for bot_delegation_lex.py (stdlib, 3.9+)."""
import re
from bisect import bisect_left, bisect_right

from bot_delegation_heredoc import DOUBLE_ESCAPE_RE, TAG_PIECE, Lines

# A quoted `;` is text, but the tokenizer returns the same word for `";"` and `;`. So each of these
# characters in quotes gets a stand-in, from a range of Unicode that has no characters of its own.
OPERATORS = ";&|()<>\n'"
FIRST = 0xE000
HIDE = {ord(ch): FIRST + n for n, ch in enumerate(OPERATORS)}
SHOW = {FIRST + n: ch for n, ch in enumerate(OPERATORS)}
FOREIGN = {code: "?" for code in SHOW}  # a stand-in that was already in the command
CONTINUED = "\\\n"  # the shell removes a backslash and a newline, and reads on
CONTINUED_RE = re.compile(r"(?:\\\n)+")
# A sign that goes on after a continued line, e.g. `$` before `(`. Outside a string it can also be a heredoc tag,
# and the closing quote of the tag can be on the next line. In a string, that quote ends the string.
SIGN = r"[$<>(]{1,3}"
OPEN_PIECE = r'\$?"(?:\\.|[^"\\\n])*'
SPLIT_RE = {
    False: re.compile(rf"(?:{SIGN}|<<-?[ \t]*(?:{TAG_PIECE})*(?:{OPEN_PIECE})?)(?=\\\n)"),
    True: re.compile(rf"{SIGN}(?=\\\n)"),  # in a string or in a heredoc body
}
MOST_SPLITS = 1000  # to join a word copies the text, so a limit keeps the time linear
ESCAPED_RE = re.compile(r"\\.", re.S)
TABS_RE = re.compile(r"\t*")
BACKTICK_BODY_RE = re.compile(r"(?:[^\\`]|\\.)*", re.S)
BACKTICK_ESCAPE_RE = re.compile(r"\\([\\$`])")
ANSI_RE = re.compile(r"\$'([^'\\]*(?:\\.[^'\\]*)*)'", re.S)
# These make a heredoc tag quoted. The shell then expands nothing in the body.
QUOTE_RE = re.compile(r"""[\\'"]""")
# Arithmetic with no other parts in it: `$((1|2))`, or `$[1|2]` in the older form.
NUMBER_RE = re.compile(r"""\$(?:\(\([^()'"`#$\\{}\n]*\)\)|\[[^]'"`#$\\{}]*\])""")
# The escapes of `$'...'`. bash has `\cX` for a control character, and `\x{...}`.
HEX = "[0-9A-Fa-f]"
NUMBERS = rf"u({HEX}{{1,4}})|U({HEX}{{1,8}})|([0-7]{{1,3}})"
BASH_ESCAPE_RE = re.compile(rf"\\(?:x\{{({HEX}+)\}}?|x({HEX}{{1,2}})|{NUMBERS}|c(\\\\|.)|(.))", re.S)
# zsh has `\C-X` or `\CX` for a control character, and `\M-X` or `\MX` for the high bit. X can be an escape.
KEYS = r"(?:\\[CM](?:-|(?!-)))"
ZSH_ESCAPE_RE = re.compile(rf"({KEYS}+)([^\\]|\Z)|({KEYS}*)\\(?:x({HEX}{{0,2}})|{NUMBERS}|(.))", re.S)
LETTERS = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
SAME = "\\'\"?"  # these stand for themselves after a backslash


class UnreadableText(ValueError):
    """The guard cannot read the text in the time it has, or as each shell does. It then refuses the command."""


def hide(text):
    """Return quoted text with a stand-in for each operator character."""
    return text.translate(HIDE)


def show(text):
    """Return the text as it was before hide()."""
    return text if text.isascii() else text.translate(SHOW)


def show_word(word):
    """Same as show(), but a word of only operator characters keeps its stand-ins. It is no separator."""
    plain = show(word)  # the same word when it has no stand-in
    return word if plain.strip(OPERATORS) == "" else plain


def _control(ch):
    """Return the control character of a key, e.g. a newline for J."""
    return "\x7f" if ch == "?" else chr(ord(ch) & 0x1F)


def _number(byte, code, octal):
    """Return the character for the number of an escape. Only one of the three has text."""
    if code:
        value = int(code, 16)
    else:
        value = (int(octal, 8) if octal else int(byte or "0", 16)) & 0xFF
    # Half of a surrogate pair and a number past Unicode cannot be in a path.
    return chr(value) if value < 0xD800 or 0xDFFF < value < 0x110000 else "?"


def _bash_character(match):
    """Return the character for one escape in `$'...'`, as bash and sh read it."""
    long_byte, byte, short, wide, octal, key, letter = match.groups()
    if letter:
        return LETTERS.get(letter, letter if letter in SAME else "\\" + letter)
    return _control(key[0]) if key else _number(long_byte or byte, short or wide, octal)


def _zsh_character(match):
    """Return the character for one escape in `$'...'`, as zsh reads it."""
    keys, plain, more_keys, byte, short, wide, octal, letter = match.groups()
    if keys:
        ch = plain
    elif letter:
        ch = LETTERS.get(letter, letter)
    else:
        ch = _number(byte, short or wide, octal)
    for key in ESCAPED_RE.findall(keys or more_keys) if ch else ():
        ch = _control(ch) if key == "\\C" else "?"  # with the high bit it is no separator and no letter
    return "?" if ch == "\0" else ch


def _single_quoted(text):
    """Return text as '...'. A quote in it becomes `'\\''`, so the result can be read again."""
    return "'" + "'\\''".join(map(hide, text.split("'"))) + "'"


def ansi_quote(text, start):
    """Return (the `$'...'` at start as '...' for bash, the same for zsh, its end), or None if it never closes."""
    found = ANSI_RE.match(text, start)
    if not found:
        return None
    bash = BASH_ESCAPE_RE.sub(_bash_character, found[1]).partition("\0")[0]  # bash stops at a zero byte
    zsh = ZSH_ESCAPE_RE.sub(_zsh_character, found[1])
    return _single_quoted(bash), _single_quoted(zsh), found.end()


def backtick_commands(text, start, double, body):
    """Return (the command in the backticks at start, its end). The shell removes one level of backslashes.

    It also joins the continued lines before it reads the command. The text as typed is in the result too.

    double: in double quotes. body: in a heredoc body, where dash also removes the backslash of `\\"`.
    """
    found = BACKTICK_BODY_RE.match(text, start + 1)
    escapes = [BACKTICK_ESCAPE_RE] * (not double) + [DOUBLE_ESCAPE_RE] * (double or body)
    texts = dict.fromkeys((found[0], join_lines(found[0])))
    return [escape.sub(r"\1", text) for text in texts for escape in escapes], found.end() + 1


def _continued(text):
    """Return where each backslash and newline is. After one more backslash, it is only a newline."""
    return [found.start() for found in ESCAPED_RE.finditer(text) if found[0] == CONTINUED]


def join_word(text, at, count):
    """Return (text with the word at `at` joined over its lines, how many characters that removes)."""
    if count > MOST_SPLITS:
        raise UnreadableText
    end = CONTINUED_RE.match(text, at).end()
    return text[:at] + text[end:], end - at


def join_lines(text):
    """Return text with each continued line joined to the next one."""
    joins = _continued(text) if CONTINUED in text else []
    return "".join(text[start + 2:end] for start, end in zip([-2, *joins], [*joins, len(text)]))


class JoinedLines(Lines):
    """The lines of a text after join_lines(). The places it takes and returns are places in the text before that."""

    def __init__(self, text):
        super().__init__(join_lines(text))
        self.joins = _continued(text)
        self.after = [at - 2 * n for n, at in enumerate(self.joins)]  # the same places in the joined text

    def first_line(self, kind, tag, at):
        """Return (start, end) of the closing line that starts at `at` in the joined text, or None."""
        first = TABS_RE.match(self.text, at).end() if "-" in kind else at
        end = first + len(tag)
        closes = self.text.startswith(tag, first) and self.text[end:end + 1] in ((")",) if ")" in kind else ("\n", ""))
        return (at, end) if closes else None

    def find(self, kind, tag, start):
        """Return (start, end) of the first closing line from `start` on, or None."""
        at = start - 2 * bisect_left(self.joins, start)
        # The line before can end with a comment and a backslash. The comment ends there, so a new line starts at `at`.
        found = self.first_line(kind, tag, at) or super().find(kind, tag, at)
        return found and tuple(at + 2 * bisect_right(self.after, at) for at in found)


def both_lines(text):
    """Return (the lines of a text, its lines after the continued ones are joined)."""
    return (Lines(text), JoinedLines(text)) if CONTINUED in text else (Lines(text),) * 2


def shell_words(text, tokenize_shell):
    """Tokenize text that has no comments left, so a `#` is only text.

    The shell can run the lines before an unclosed quote, so then the words of each line follow.
    """
    if "#" not in text and "\n" not in text:  # both modes of the tokenizer give the same words
        return tokenize_shell(text)
    try:
        return tokenize_shell(text, strict=True)
    except ValueError:
        words = tokenize_shell(text)
        if "\n" in text:
            for row in text.split("\n"):
                words += ["\n", *shell_words(row, tokenize_shell)]
        return words
