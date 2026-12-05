#!/usr/bin/env python3
"""Transcript, code-stripping, URL-query, and CI-scan helpers for claude-md-guard.py."""

import json
import re
import sys
import time
from pathlib import Path

EM_DASH = "—"
INLINE_CODE = re.compile(r"`[^`\n]*`")

GRILL_TRIGGER = re.compile(
    r"(^|[^a-z])/?"
    r"(grill(ing|-me|-with-docs)?|brainstorm|ideate|stress[ -]test|interview me)",
    re.IGNORECASE,
)

REMINDER = (
    "The interview-format rule is in force for this turn and it OVERRIDES any "
    "skill body loaded alongside it. A skill that says 'ask one question at a time' "
    "specifies CADENCE, not FORMAT. The format is fixed: every question you put "
    "to the user this turn goes through the AskUserQuestion tool, with 2-4 "
    "concrete options and the recommended one first, labelled '(Recommended)'. "
    "Do NOT ask in prose. If a question genuinely has only one path, that is not "
    "a question: state the path you are taking and continue. A Stop hook checks "
    "this turn and will refuse to end it if you asked in prose instead."
)

EMDASH_PROBLEM = (
    "You used an em-dash.%s Rewrite the offending "
    "sentences using periods, colons, or parentheses, then send the "
    "corrected response. Do not acknowledge this in the response body."
)
NEGATION_PROBLEM = (
    'You used %s, here: "%s".%s Never define a thing by what it is not before '
    "saying what it is. State the positive claim once and stop. Rewrite that "
    "sentence and send the corrected response. Do not acknowledge this in the "
    "response body."
)
ASKUSER_PROBLEM = (
    "This is a grilling/interview turn and you ended it by "
    "asking the user a question in prose, without "
    "calling AskUserQuestion. Re-ask that same question through the "
    "AskUserQuestion tool: 2-4 concrete options, recommended one "
    "first and labelled '(Recommended)'. If it truly has one path, "
    "state the path and continue instead of asking.%s"
)

# RFC-3986 scheme ([A-Za-z][A-Za-z0-9+.-]*://) plus non-delimiter host/path
# before any "?" or "#". Negative lookbehind stops mid-token matches (such as
# "1http://" or "Ready?https://") and keeps scanning linear-time on long runs.
URL_HEAD = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://[^\s?#<>()\[\]{}\"']+"
)
# Only a "?" starting a key=value parameter (e.g. ?q=1, ?Q=1, ?9=1, ?%41=1) is
# skipped. Glued prose ("merge https://x/p/5?Reply A or B.") lacks "=" and stays.
URL_QUERY_KEY = re.compile(r"\?[A-Za-z0-9_.~%+-]+=")


def strip_url_query_marks(text):
    """Replace each '?' starting a URL query with a space; keep all other '?'."""
    if "?" not in text or "://" not in text:
        return text
    out = []
    pos = 0
    for match in URL_HEAD.finditer(text):
        end = match.end()
        if URL_QUERY_KEY.match(text, end):
            out.append(text[pos:end])
            out.append(" ")
            pos = end + 1
    if not pos:
        return text
    out.append(text[pos:])
    return "".join(out)


def last_assistant_turn(transcript_path):
    """Assistant messages since the last real user message.

    Walks the JSONL transcript backwards. A user entry whose content is purely
    tool_result blocks is part of the SAME turn (it is the harness feeding tool
    output back), so it does not terminate the walk.
    """
    entries = []
    try:
        with open(transcript_path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []

    turn = []
    for entry in reversed(entries):
        message = entry.get("message") or {}
        role = message.get("role") or entry.get("type")
        if role == "assistant":
            turn.append(message)
        elif role == "user":
            content = message.get("content")
            is_tool_output = (
                isinstance(content, list)
                and content
                and all(
                    isinstance(block, dict) and block.get("type") == "tool_result"
                    for block in content
                )
            )
            if is_tool_output:
                continue
            break
    turn.reverse()
    return turn


def texts_and_tools(turn):
    texts, tools = [], set()
    for message in turn:
        content = message.get("content")
        if isinstance(content, str):
            texts.append(content)
            continue
        for block in content or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(block.get("text") or "")
            elif block.get("type") == "tool_use":
                tools.add(block.get("name") or "")
    return texts, tools


def strip_fences(text):
    """Drop fenced code blocks, toggling on fence lines rather than regex pairs.

    A non-greedy ```...``` pairs the first opener with the first closer, so a
    fence nested inside another (a markdown block quoting a python one) leaks
    its middle back into the prose and can block a turn on quoted source.
    """
    out, held, fence, fence_char, fence_quoted = [], [], 0, "", False
    for line in text.split("\n"):
        stripped = line.lstrip()
        quoted = stripped.startswith(">")
        # A fenced block inside a blockquote is still a fenced block, so the
        # quote markers come off before the marker is measured. Only while the
        # block ITSELF is quoted, though: inside an ordinary fence a leading ">"
        # is literal content, and stripping it there let a quoted markdown
        # sample close its own container early and leak the rest as prose.
        # Remembering the fence's quoted-ness is what makes this work. A plain
        # `if not fence` guard does not: the closing "> ```" then goes
        # unrecognised, the fence never closes, and the unterminated-fence
        # recovery hands the whole block back as prose.
        if not fence or fence_quoted:
            while stripped.startswith(">"):
                stripped = stripped[1:].lstrip()
        marker = "`" if stripped.startswith("`") else "~"
        ticks = len(stripped) - len(stripped.lstrip(marker))
        if ticks >= 3:
            if not fence:
                fence, fence_char, held, fence_quoted = ticks, marker, [], quoted
                continue
            # markdown closes a fence only with one at least as long, which is
            # how a longer outer fence can legally wrap a shorter inner one.
            if marker == fence_char and ticks >= fence:
                fence, held = 0, []
                continue
        if fence:
            held.append(line)
        else:
            out.append(line)
    # A fence that never closes is a truncated block, not a licence to skip the
    # rest of the document. Put those lines back rather than turning both rules
    # off for the turn with no signal.
    return "\n".join(out + held)


def prose_only(text):
    """Strip code, so a quoted em-dash (rule 2) or a "?" in code (rule 1) is
    not scanned as prose.

    ponytail: fenced and inline code only. A 4-space-indented code block is
    still scanned as prose, so quoting a diff that way can block a turn.
    Assistant turns almost always use fences; widen this if that stops holding.
    """
    return INLINE_CODE.sub("", strip_fences(text))


def prune_state_dir(state_dir, ttl_seconds):
    """Keep the state dir from growing without bound. Best-effort only."""
    try:
        cutoff = time.time() - ttl_seconds
        for path in state_dir.glob("*"):
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
    except OSError:
        pass


def scan_files(paths, safe_path, safe_error, find_negation_fn):
    """CI mode: apply the prose rules to files instead of a transcript.

    The hook rules run against one assistant turn held in memory. In CI there is
    no transcript, so the same two pure checks (em-dash, negation) run over the
    text of each file. Code is stripped first by the same prose_only() the hook
    uses, so a fenced sample containing an em-dash stays legal here too.

    ponytail: reports the offending quote, not a line number. find_negation()
    matches against text with emphasis markers removed, so the quote does not
    map back to a raw file offset without re-deriving it. Grepping the quote
    finds it. Add positions if annotations ever need them.

    Returns the number of files with at least one finding.
    """
    bad = 0
    for name in paths:
        try:
            text = Path(name).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            # A path that cannot be read is a broken invocation, not a pass.
            # Sanitised like every other repo-controlled string: this lands in a
            # CI log rather than a block reason, and it is the same class.
            print("%s: cannot read (%s)" % (safe_path(name),
                                            safe_error(exc)), file=sys.stderr)
            bad += 1
            continue
        prose = prose_only(text)
        found = []
        if EM_DASH in prose:
            found.append("em-dash")
        negation = find_negation_fn(prose)
        if negation:
            label, quote = negation
            found.append('%s: "%s"' % (label, quote))
        if found:
            bad += 1
            for f in found:
                print("%s: %s" % (safe_path(name), f), file=sys.stderr)
    return bad
