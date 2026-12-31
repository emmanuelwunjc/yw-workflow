#!/usr/bin/env python3
"""Do the expansions in the words of a command, for bot_delegation_options.py (stdlib, 3.9+).

The guard does not know if a variable is set. So `${x:-text}` can be its text or nothing, and `$x touch a` can be
`touch a`. The functions here return each form of the words that this gives.
"""
import itertools
import re

from bot_delegation_forms import SUBSTITUTION
from bot_delegation_quote import UnreadableText
from bot_delegation_scan import HAD_FLAGS, NAME_RE, UNMARK, open_braces
from bot_delegation_wrappers import ASSIGN_RE, KEYWORDS, WITH_VALUE, skip_wrappers

FILE = "__PROCSUB__"  # the word for `<(...)` that the other modules know
DEFAULT_RE = re.compile(r"\$\{\[?\w*:?[-=+]([^{}]*)\}")  # `${x:-text}` and `${x:+text}` can be the text
# An expansion with no other `${` in it. It gives nothing, or its text, e.g. in `${x:-text}`, `${x/part/text}` or `$12`.
# One with a `${` in its index waits until that is done. zsh changes a value with letters, e.g. `$x:u` or `$x:s/a/b/`.
CHANGE = r"(?::(?:g?s(?P<end>[^\s\0])(?:(?!(?P=end))[^\0])*(?P=end)(?:(?!(?P=end))[^\0])*(?P=end)?|[A-Za-z&]))*"
EXPANSION_RE = re.compile(
    r"\$\{((?:[^$}]|\$(?!\{))*)\}|\$\d(\d*)(?!\d*(?:\[|:[A-Za-z&]))"
    rf"|\$[=~^]*(?:[A-Za-z_]\w*|[*@!-]|\d+(?=[\[:])|[?$#](?=\[))"
    rf"(?:\[[^\[\]{{}}]*\]|(?!\[[^\[\]{{}}]*\$\{{[^{{}}]*\}})){CHANGE}|{SUBSTITUTION}"
)
# What stands before the text in `${...}`: signs such as `~` of zsh, the name, an index, and `:-` or `/part/`.
# bash 3.2 permits one more `]` after the index.
TEXT_RE = re.compile(
    r"[\[=~^+#!]*(?:\w+|[*@?$-])?(?:\[(?:[^\[\]]|\[[^\[\]]*\])*\])*\]*(?::{0,2}([-=+])|:?//?[^/]*/)(.*)", re.S)
# The value of an expansion that stands in the place of a name, e.g. `${${x:-text}}` of zsh.
VALUE = "\2"
VALUE_RE = re.compile(rf"\[?[=~^]*{VALUE}([^{VALUE}]*){VALUE}")
CHOICE_RE = re.compile(r"\$\d\d|\$\{(?!\w*\})")  # each expansion that can have a text
ESCAPED_RE = re.compile(r"\\([$`])")
NOTHING_RE = re.compile(rf"\$?{SUBSTITUTION}")
SLASH = "\x10"  # see _with_plain_slashes()
NUMBER_END = "\6"
NUMBER_RE = re.compile(rf"\0(\d+){NUMBER_END}")  # see _places()
MOST_CHOICES = 4  # side by side, that are tried in each mix. One more doubles the work.
MOST_NESTED = 20  # expansions in one another
MOST_FORMS = 100  # of one command
ZSH_PREFIXES = frozenset({"noglob", "nocorrect", "coproc", "-", "repeat"})  # words of zsh before a command


def distinct(items):
    """Return the items with no doubles, in order."""
    return list(dict.fromkeys(items))


def base_name(word):
    """Same as os.path.basename(), but faster. This runs for each word."""
    return word.rpartition("/")[2]


def _with_plain_slashes(word):
    """Return the word with a stand-in for each `/` in its `${...}`. Else `a${x%/}` has the base name `}`, a keyword."""
    parts, count = [], 0
    for part in word.split("/"):
        count = open_braces(part, count)
        parts += [part, SLASH if count else "/"]
    return word if count else "".join(parts[:-1])  # a `${` that does not end in the word is only text


def command_words(words):
    """Return (the words of the command behind assignments and wrappers, the words before it)."""
    plain = [_with_plain_slashes(word) if "${" in word else word for word in words]
    first = plain[0] if plain else ""
    if first not in KEYWORDS and base_name(first) not in KEYWORDS and not ASSIGN_RE.match(first):  # most commands
        return words, []
    command = [word.replace(SLASH, "/") for word in skip_wrappers(plain, "", lambda path, folder: None)[0]]
    return command, words[:max(len(words) - len(command), 0)]


def commands_in(args):
    """Return the command of a list of words, and each one behind `{` or `]]`, e.g. in `if [[ a ]] { cat; }` of zsh."""
    parts = itertools.groupby(args, ("{", "]]").__contains__)
    return [command_words(list(part))[0] for is_mark, part in parts if not is_mark]


def _is_name(text, at):
    """True when a value at this place stands in the place of a name, e.g. after `${` or `${~`."""
    while text[at - 1:at] in ("=", "~", "^"):
        at -= 1
    return text.endswith(("${", HAD_FLAGS), 0, at)


def _expanded(text, choice):
    """Return the text with its expansions done.

    choice: which expansions act as if the variable is not set, again and again. None: each one gives its text.
    """
    choice = itertools.cycle(choice or (True,))
    if next(choice) is None:
        text = re.sub(r"\$\w+", "", text)

    def value(found):
        # With a value in the place of the name, an expansion is never one with no value.
        inner = VALUE_RE.match(found[1]) if VALUE in (found[1] or "") else None
        part = TEXT_RE.match(found[1][inner.end() if inner else 0:]) if found[1] else None
        text, other = part[2] if part else found[2] or "", inner[1] if inner else ""
        is_default = bool(part) and part[1] in ("-", "=")  # `${x:-text}` gives it for no value
        if not text or next(choice) not in (None, is_default):
            text = other
        return f"{VALUE}{text}{VALUE}" if text and _is_name(found.string, found.start()) else text

    for _ in range(MOST_NESTED):
        text, count = EXPANSION_RE.subn(value, text)
        if not count:
            return text.replace(VALUE, "").translate(UNMARK)
    raise UnreadableText


def _each_expanded(text):
    """Return the text with its expansions done in each way."""
    count = min(len(CHOICE_RE.findall(text)), MOST_CHOICES)
    return distinct(_expanded(text, choice) for choice in [(None,), *itertools.product((True, False), repeat=count)])


def expansion_forms(words):
    """Return the words, and the words with their expansions done in each way. A name of an inner command gives nothing."""
    plain = [NAME_RE.sub(lambda name: FILE if name[2] == "f" else "", word or "''") for word in words]
    return [words, *([word for word in text.split("\0") if word] for text in _each_expanded("\0".join(plain)))]


def _can_be_unset(words):
    """True when an expansion or an unknown text is in the words."""
    text = "".join(words)
    return "$" in text or SUBSTITUTION in text


def _head(command):
    """Return the words up to the first one that surely is or ends the name of the command. The other ones take time."""
    is_open = 0
    for n, word in enumerate(command, 1):
        is_open += word.count("{") - word.count("}")
        if is_open <= 0 and "}" not in word and not _can_be_unset([word]):
            return command[:n]
    return command


def _places(words):
    """Return the words with their expansions done in each way, as [(word, index of the word behind it)].

    `${x:+a b}` is two words before and one after. So the number of each word stands before it in the text.
    """
    text = "".join(f"\0{n}{NUMBER_END}{word}" for n, word in enumerate(words))
    for text in _each_expanded(text):
        _, *found = NUMBER_RE.split(text)  # [number, word, number, word, ...]
        yield [(word, int(after)) for word, after in zip(found[1::2], [*found[2::2], len(words)]) if word]


def _next_forms(words):
    """Return the words with the expansions in the name of the command done. The name can be one more wrapper."""
    command, before = command_words(words)
    found, head = [], _head(command)
    if _can_be_unset(command[:1]):
        for places in _places(head):
            found += [(*before, name, *command[after:]) for name, after in places[:1]]
            if len(places) > 1:  # e.g. for `${x:-nice -n} 0 touch a`
                found.append((*before, *(word for word, _ in places), *command[len(head):]))
    if _can_be_unset(before) and any(base_name(word) in WITH_VALUE for word in before):  # `nice -n$x 0 touch a`
        for places in _places(words):
            plain = [word for word, _ in places]
            at = len(plain) - len(command_words(plain)[0])
            if 0 <= at < len(plain):
                found.append((*plain[:at + 1], *words[places[at][1]:]))
    return found


def _without_unset(words):
    """Return each form of the words with no expansion in the name of the command or in a wrapper before it.

    E.g. `touch a` for `$x to${y}uch a`, and `env -i touch a` for `$x env -i $y touch a`.
    """
    forms = {tuple(words): None}
    waiting = list(forms)
    for form in waiting:  # it grows here
        new = [found for found in distinct(_next_forms(list(form))) if found not in forms]
        forms.update(dict.fromkeys(new))
        waiting += new
        if len(forms) > MOST_FORMS:
            raise UnreadableText
    return [list(form) for form in waiting[1:]]


def without_prefix(words):
    """Return the words with no words of zsh before the command, e.g. `bash` for `repeat 2 noglob bash`."""
    kept, rest = [], iter(words)
    for word in rest:
        if word in KEYWORDS or ASSIGN_RE.match(word):
            kept.append(word)
        elif word not in ZSH_PREFIXES:
            return [*kept, word, *rest]
        elif word == "repeat":
            next(rest, None)
    return kept


def _is_part(word):
    """True when the word is a part of a `${...}` with blanks, or when it has a stand-in in it."""
    return "$" in word and (open_braces(word) or word.translate(UNMARK) != word)


def _unmarked(ways):
    """Return the lists of words with the braces and slashes that have a stand-in, see Marker in bot_delegation_scan.py."""
    return [[word.translate(UNMARK) for word in way] for way in ways]


def with_unset(ways):
    """Return the lists of words of a command, and the lists for an expansion that gives nothing or its default text.

    A command after a word such as `repeat 2` is in the lists too.
    """
    ways = ways + [without_prefix(way) for way in ways if not ZSH_PREFIXES.isdisjoint(way)]
    # The tokenizer keeps the backslash of `"\$x"` and of an escaped backtick. A program from quotes has none there.
    ways += [[ESCAPED_RE.sub(r"\1", word) for word in way] for way in ways if ESCAPED_RE.search(" ".join(way))]
    if not any(map(_can_be_unset, ways)):
        return _unmarked(ways)
    # An unknown part of a word can be empty, e.g. `to$(false)uch`.
    # The lexer reads the `$[1]` in `$$[1]` as arithmetic, and for zsh it is the index of `$$`.
    ways = ways + [[NOTHING_RE.sub("", word) or word for word in way] for way in ways if SUBSTITUTION in " ".join(way)]
    ways += [DEFAULT_RE.sub(r"\1", "\0".join(way)).split("\0") for way in ways if DEFAULT_RE.search(" ".join(way))]
    # Blanks and quotes in `${...}` give words that the other modules do not know, e.g. `bash ${x#a b} -c "touch a"`.
    ways += [form for way in ways if any(map(_is_part, way)) for form in expansion_forms(way)[1:]]
    ways += [form for way in ways for form in _without_unset(way)]
    return _unmarked(ways)
