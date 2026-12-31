#!/usr/bin/env python3
"""Pure text-cleaning and atomicity rules for hooks/needs-you-atomicity-guard.py.

Pure Python 3.9+ stdlib module. Checks each `--ask` individually and inspects
unquoted question marks in `--comment` / `--comment-file`.
Known limit: bundles in `--ask` or `--comment` written with at most one question
mark and no recognized list marker or bundler phrase pass.
Tests: hooks/tests/needs-you-atomicity-guard-selftest.py
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from claude_md_prose import prose_only, strip_url_query_marks  # noqa: E402

_QMARK_RE = re.compile(r"[?\uff1f]")
_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+", re.IGNORECASE)
_LEAD_BADGE_RE = re.compile(r"^\s*\u3010[^\u3011\n]*\d+/\d+[^\u3011\n]*\u3011")
_PAREN_EXAMPLE_RE = re.compile(
    r"[\uff08(]\s*(?:e\.g\.|for\s+example|such\s+as|\u4f8b\u5982|\u6bd4\u5982|\u793a\u4f8b|\u4e3e\u4f8b|\u5982[\uff1a:])"
    r"[^()\uff08\uff09\n]{0,200}[)\uff09]",
    re.IGNORECASE,
)
_BLOCKQUOTE_LINE_RE = re.compile(r"(?m)^\s*>.*$")
_QUOTED_SPAN_RE = re.compile(
    r'"[^"\n]*"'
    r"|(?<![A-Za-z0-9_])'(?![0-9])(?:(?<=[A-Za-z0-9_])'(?=[A-Za-z0-9_])|[^'\n])*'(?![A-Za-z0-9_])"
    r'|\u201c[^\u201d\n]*\u201d|\u2018[^\u2019\n]*\u2019'
    r'|\u300c[^\u300d\n]*\u300d|\u300e[^\u300f\n]*\u300f'
)

_CN_DIGIT_MAP = {
    "\u4e00": 1, "\u4e8c": 2, "\u4e09": 3, "\u56db": 4, "\u4e94": 5,
    "\u516d": 6, "\u4e03": 7, "\u516b": 8, "\u4e5d": 9, "\u5341": 10,
}
_EN_ORDINAL_MAP = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_FW_DIGITS = str.maketrans("\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19", "0123456789")

_PAREN_NUM_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c:\uff1a.\u3002?!\uff1f\uff01])[\uff08(]\s*([0-9\uff10-\uff19]{1,2})\s*[)\uff09](?=\s*\S)")
_RIGHT_PAREN_NUM_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c:\uff1a.\u3002?!\uff1f\uff01])([0-9\uff10-\uff19]{1,2})\s*[)\uff09](?=\s*\S)")
_CN_ENUM_NUM_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c:\uff1a.\u3002?!\uff1f\uff01])([0-9\uff10-\uff19]{1,2})\s*\u3001(?!\s*\d)")
_DOT_NUM_START_RE = re.compile(r"(?:^|[\n;\uff1b:\uff1a,\uff0c?!\uff1f\uff01]\s*)([0-9\uff10-\uff19]{1,2})[.\uff0e](?=\s+\S)")
_DOT_NUM_ANY_RE = re.compile(r"(?:^|[\n;\uff1b:\uff1a,\uff0c?!\uff1f\uff01]\s*|\s+)([0-9\uff10-\uff19]{1,2})[.\uff0e](?=\s+\S)")
_CIRCLED_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c:\uff1a.\u3002?!\uff1f\uff01])([\u2460-\u2473])")
_Q_LABEL_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c.\u3002?!\uff1f\uff01])(?:\u95ee\u9898|Q)\s*([0-9\uff10-\uff19]{1,2})\s*[:\uff1a]", re.IGNORECASE)
_ORDINAL_ITEM_RE = re.compile(
    r"(?:^|[\n;\uff1b,\uff0c.\u3002?!\uff1f\uff01]\s*)\u7b2c"
    r"([\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u53410-9\uff10-\uff19]+)"
    r"(?:([\u9879\u6761\u70b9\u95ee\u4ef6\u4e8b])|\u6b65\s*[:\uff1a\u3001])"
)
_PAREN_ALPHA_RE = re.compile(r"(?:^|[\s;\uff1b,\uff0c:\uff1a.\u3002?!\uff1f\uff01])[\uff08(]\s*([A-Za-z])\s*[)\uff09](?=\s+\S)")
_DOT_ALPHA_START_RE = re.compile(r"(?:^|[\n;\uff1b:\uff1a,\uff0c?!\uff1f\uff01]\s*)([A-Z])[.\uff0e](?=\s+\S)")
_DOT_ALPHA_ANY_RE = re.compile(r"(?:^|[\n;\uff1b:\uff1a,\uff0c?!\uff1f\uff01]\s*|\s+)([A-Z])[.\uff0e](?=\s+\S)")
_EN_ORDINAL_RE = re.compile(r"(?:^|[\n;\uff1b:\uff1a.\u3002?!\uff1f\uff01]\s*)(first|second|third|fourth)\s*[,:]", re.IGNORECASE)

_TAG_RE = re.compile(r"\u3010[^\]\u3011\n]+\u3011")
_TAG_BEFORE_CHOICE_RE = re.compile(
    r"(?:\u9009\u62e9?|\u7528|\u628a|\u5c06|\u7ed9|\u4ece|\u5230|\u5728|\u5bf9|\u6539\u6210?|\u6362\u6210?|"
    r"\u5220\u9664?|\u4fdd?\u7559|\u542f\u7528|\u7981\u7528|\u5408\u5e76|\u5bf9\u6bd4|\u6bd4\u8f83|"
    r"\u8fd8\u662f|\u6216\u8005?|\u548c|\u4e0e|\u8ddf|\u53ca|\u81f3|\u3001|\b(?:vs|or|and|to))\s*$",
    re.IGNORECASE,
)
_TAG_AFTER_CHOICE_RE = re.compile(
    r"^\s*(?:\u8fd8\u662f|\u6216\u8005?|\u548c|\u4e0e|\u8ddf|\u53ca|\u81f3|\u6539\u6210?|\u6362\u6210?|"
    r"\u3001|[,\uff0c.\u3002?!\uff1f\uff01;\uff1b]|$|\b(?:vs|or|and|to)\b)",
    re.IGNORECASE,
)
_CHOICE_JOIN_BEFORE_RE = re.compile(r"(?:\b(?:or|and|vs)|\u8fd8\u662f|\u6216)\s+$", re.IGNORECASE)
_BULLET_LINE_RE = re.compile(r"(?m)^\s*[-*\u2022]\s+\S")

_CN_DECISION_VERB = (
    r"(?:\u5b9a\u4e0b\u6765?|\u5b9a\u597d|\u5b9a\u4e00\u4e0b|\u5b9a\u593a|\u5b9a\u4e86|\u5b9a\u6848|"
    r"\u5b9a(?=[\u5417\u4e48\u5462\u5427\uff1f?,\uff0c.\u3002;\uff1b\s]|$)|"
    r"\u9009\u4e0b|\u9009\u597d|\u9009\u5b9a|\u9009\u62e9|\u9009\u4e86|\u9009\u4e00\u4e0b|"
    r"\u9009(?=[\u4e2a\u54ea\u4e00\u5417\u4e48\u5462\u5427\uff1f?,\uff0c.\u3002;\uff1b\s]|$)|"
    r"\u786e\u8ba4|\u62cd\u677f|\u51b3\u5b9a|\u56de\u590d|\u6572\u5b9a)"
)
_BUNDLER_RES = (
    re.compile(
        r"(?:\u4e00\u5e76|\u4e00\u8d77|\u987a\u4fbf|\u540c\u65f6|\u4e00\u5757\u513f?)"
        r"\s*(?:\u628a.{0,12})?" + _CN_DECISION_VERB
    ),
    re.compile(
        r"\u8fd9\s*(?:[\u4e24\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u51e0\u591a]|[2-9]|\d{2,})"
        r"\s*[\u4e2a\u9879\u6761\u70b9\u7ec4]\s*"
        r"(?:\u95ee\u9898|\u51b3\u5b9a|\u51b3\u7b56|\u4e8b\u9879|\u4e8b\u60c5)"
    ),
    re.compile(
        r"\u5206\u522b\s*(?:\u8bf4\u4e00\u4e0b|" + _CN_DECISION_VERB[3:]
    ),
    re.compile(
        r"\b(?:answer|decide|address|resolve|settle|pick|choose|confirm|handle)\s+"
        r"(?:(?:both|all)(?:\s+of\s+(?:these|those|the))?(?:\s+\d+)?|two|three|multiple|several)\s+"
        r"(?:questions|decisions)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:\u8981\u4e0d\u8981|\u662f\u5426|\u80fd\u4e0d\u80fd|\u53ef\u4e0d\u53ef\u4ee5|"
        r"\u9009\u54ea[\u4e2a\u79cd\u5957]|\u600e\u4e48\u9009|\u600e\u4e48\u5b9a|\u7559\u54ea\u4e2a)"
        r"[^\n\uff1f?]{1,40}(?:\uff1b|;|\u4ee5\u53ca)[^\n\uff1f?]{0,12}"
        r"(?:\u8981\u4e0d\u8981|\u662f\u5426|\u80fd\u4e0d\u80fd|\u53ef\u4e0d\u53ef\u4ee5|"
        r"\u9009\u54ea[\u4e2a\u79cd\u5957]|\u600e\u4e48\u9009|\u600e\u4e48\u5b9a|\u7559\u54ea\u4e2a)"
    ),
)


def _parse_int_token(token):
    norm = token.translate(_FW_DIGITS)
    if norm.isdigit():
        return int(norm)
    return _CN_DIGIT_MAP.get(token)


def _has_seq_1_2(values):
    """True when list-item ordinal sequence 1 then 2 appears in order."""
    seen_one = False
    for val in values:
        if val == 1:
            seen_one = True
        elif val == 2 and seen_one:
            return True
    return False


def _has_open_paren_before(text, pos):
    chunk = text[max(0, pos - 40):pos]
    last_open = max(chunk.rfind("("), chunk.rfind("\uff08"))
    last_close = max(chunk.rfind(")"), chunk.rfind("\uff09"))
    return last_open > last_close


def _extract_sequence(cleaned, rx, parser, guard_paren=False, guard_join=False):
    values = []
    for m in rx.finditer(cleaned):
        if guard_paren and _has_open_paren_before(cleaned, m.start(1)):
            continue
        if guard_join and _CHOICE_JOIN_BEFORE_RE.search(cleaned[:m.start(1)].rstrip(" (\uff08")):
            continue
        val = parser(m.group(1))
        if val is not None:
            values.append(val)
    return _has_seq_1_2(values)


def _has_dot_sequence(cleaned, start_rx, any_rx, parser, guard_join=False):
    first = start_rx.search(cleaned)
    if not first or parser(first.group(1)) != 1:
        return False
    values = [1]
    for m in any_rx.finditer(cleaned, first.end()):
        if guard_join and _CHOICE_JOIN_BEFORE_RE.search(cleaned[:m.start(1)].rstrip(" (\uff08")):
            continue
        val = parser(m.group(1))
        if val is not None:
            values.append(val)
    return _has_seq_1_2(values)


def _has_bundled_tags(cleaned):
    section_tags = 0
    for m in _TAG_RE.finditer(cleaned):
        before = cleaned[:m.start()]
        after = cleaned[m.end():]
        if _TAG_BEFORE_CHOICE_RE.search(before) or _TAG_AFTER_CHOICE_RE.search(after):
            continue
        section_tags += 1
    return section_tags >= 2


def _has_bundled_items(cleaned):
    if _has_bundled_tags(cleaned) or len(_BULLET_LINE_RE.findall(cleaned)) >= 2:
        return True
    alpha_val = lambda t: ord(t.lower()) - ord("a") + 1
    return any((
        _extract_sequence(cleaned, _PAREN_NUM_RE, _parse_int_token),
        _extract_sequence(cleaned, _RIGHT_PAREN_NUM_RE, _parse_int_token, guard_paren=True),
        _extract_sequence(cleaned, _CN_ENUM_NUM_RE, _parse_int_token),
        _has_dot_sequence(cleaned, _DOT_NUM_START_RE, _DOT_NUM_ANY_RE, _parse_int_token),
        _extract_sequence(cleaned, _CIRCLED_RE, lambda c: ord(c) - 0x2460 + 1),
        _extract_sequence(cleaned, _Q_LABEL_RE, _parse_int_token),
        _extract_sequence(cleaned, _ORDINAL_ITEM_RE, _parse_int_token),
        _extract_sequence(cleaned, _PAREN_ALPHA_RE, alpha_val, guard_join=True),
        _has_dot_sequence(cleaned, _DOT_ALPHA_START_RE, _DOT_ALPHA_ANY_RE, alpha_val, guard_join=True),
        _extract_sequence(cleaned, _EN_ORDINAL_RE, lambda t: _EN_ORDINAL_MAP.get(t.lower())),
    ))


def _clean_for_scan(text, strip_badge=False):
    """Remove code blocks, inline code, URLs, optional leading badge, and parenthetical examples."""
    cleaned = strip_url_query_marks(prose_only(text))
    cleaned = _URL_RE.sub(" ", cleaned)
    if strip_badge:
        cleaned = _LEAD_BADGE_RE.sub("", cleaned, count=1)
    return _PAREN_EXAMPLE_RE.sub(" ", cleaned)


def _clean_comment_for_questions(text):
    """Strip code, URLs, examples, blockquotes, and quoted spans before counting comment questions."""
    cleaned = _clean_for_scan(text, strip_badge=False)
    cleaned = _BLOCKQUOTE_LINE_RE.sub(" ", cleaned)
    return _QUOTED_SPAN_RE.sub(" ", cleaned)


def _check_single_ask(ask):
    """Return a block reason when one `--ask` text packs multiple decisions, else None."""
    cleaned = _clean_for_scan(ask, strip_badge=True)
    q_count = len(_QMARK_RE.findall(cleaned))
    if q_count >= 2:
        return (
            "needs-you-atomicity-guard: an --ask question contains multiple questions (%d question marks). "
            "Put each decision in its own --ask flag, or ask one decision at a time and wait for the answer."
            % q_count
        )
    if _has_bundled_items(cleaned):
        return (
            "needs-you-atomicity-guard: an --ask question bundles multiple numbered or tagged items. "
            "Put each decision in its own --ask flag, or ask one decision at a time."
        )
    if any(rx.search(cleaned) for rx in _BUNDLER_RES):
        return (
            "needs-you-atomicity-guard: an --ask question uses a multi-decision bundler phrase. "
            "Put each decision in its own --ask flag, or ask one decision at a time."
        )
    return None


def check_atomicity(asks, comments=()):
    """Return a block reason when a card packs multiple decisions into one question, else None."""
    non_empty_asks = [a for a in asks if isinstance(a, str) and a.strip()]
    for ask in non_empty_asks:
        reason = _check_single_ask(ask)
        if reason:
            return reason

    combined = "\n".join(c for c in comments if isinstance(c, str) and c.strip())
    if not combined:
        return None
    comment_q = len(_QMARK_RE.findall(_clean_comment_for_questions(combined)))
    if non_empty_asks:
        if comment_q >= 1:
            return (
                "needs-you-atomicity-guard: --comment/--comment-file contains an unquoted question mark "
                "alongside --ask. Move every real question into its own --ask flag; wrap quoted error "
                "or log text only in code spans or quotes so --comment holds context only."
            )
        return None
    if comment_q >= 2:
        return (
            "needs-you-atomicity-guard: --ask was omitted and --comment/--comment-file contains "
            "%d unquoted questions. Put each decision in its own --ask flag and keep only context in --comment."
            % comment_q
        )
    return None
