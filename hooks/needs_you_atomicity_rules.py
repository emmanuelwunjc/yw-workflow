#!/usr/bin/env python3
"""Pure text-cleaning and atomicity rules for hooks/needs-you-atomicity-guard.py.

Pure Python 3.9+ stdlib module. Checks each `--ask` individually and inspects
unquoted question marks in `--comment` / `--comment-file`.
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
    r"|(?<![A-Za-z0-9_])'(?:(?<=[A-Za-z0-9_])'(?=[A-Za-z0-9_])|[^'\n])*'(?![A-Za-z0-9_])"
    r'|\u201c[^\u201d\n]*\u201d|\u2018[^\u2019\n]*\u2019'
    r'|\u300c[^\u300d\n]*\u300d|\u300e[^\u300f\n]*\u300f'
)

_PAREN_NUM_RE = re.compile(r"[\uff08(]\s*\d{1,2}\s*[)\uff09]")
_RIGHT_PAREN_NUM_RE = re.compile(r"(?<![0-9\uff10-\uff19A-Za-z.(\uff08])\d{1,2}\s*[)\uff09]")
_CN_ENUM_NUM_RE = re.compile(r"(?<![0-9\uff10-\uff19.\u7b2c])\d{1,2}\s*\u3001(?!\s*\d)")
_DOT_NUM_RE = re.compile(r"(?:^|[\s;\uff1b\n])\d{1,2}[.\uff0e](?=\s+\S)")
_CIRCLED_RE = re.compile(r"[\u2460-\u2473]")
_ORDINAL_ITEM_RE = re.compile(
    r"\u7b2c[\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\d]+"
    r"[\u9879\u6761\u70b9\u95ee\u6b65\u4ef6\u4e8b]"
)
_Q_LABEL_RE = re.compile(r"(?:\u95ee\u9898|\bQ)\s*\d{1,2}(?:[\uff1a:\s.\uff0e]|$)", re.IGNORECASE)
_TAG_RE = re.compile(r"\u3010[^\]\u3011\n]+\u3011")
_BULLET_LINE_RE = re.compile(r"(?m)^\s*[-*\u2022]\s+\S")

_BUNDLER_RES = (
    re.compile(
        r"(?:\u4e00\u5e76|\u4e00\u8d77|\u987a\u4fbf|\u540c\u65f6|\u4e00\u5757\u513f?)"
        r"\s*(?:\u628a.{0,12})?"
        r"(?:\u5b9a|\u9009|\u786e\u8ba4|\u62cd\u677f|\u51b3\u5b9a|\u56de\u590d|\u5b9a\u4e0b|\u9009\u597d|\u6572\u5b9a)"
    ),
    re.compile(
        r"\u8fd9\s*(?:[\u4e24\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u51e0\u591a]|[2-9]|\d{2,})"
        r"\s*[\u4e2a\u9879\u6761\u70b9\u7ec4]\s*"
        r"(?:\u95ee\u9898|\u51b3\u5b9a|\u51b3\u7b56|\u4e8b\u9879|\u4e8b\u60c5|\u90fd|\u4e00\u8d77|\u5206\u522b)"
    ),
    re.compile(
        r"\u5206\u522b\s*(?:\u9009|\u5b9a|\u786e\u8ba4|\u51b3\u5b9a|\u62cd\u677f|\u56de\u590d|\u8bf4\u4e00\u4e0b)"
    ),
    re.compile(
        r"\b(?:both|all\s+\d+|two|three|multiple|several)\s+(?:questions|decisions)\b",
        re.IGNORECASE,
    ),
)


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
    numbered_hits = sum(
        len(rx.findall(cleaned))
        for rx in (
            _PAREN_NUM_RE, _RIGHT_PAREN_NUM_RE, _CN_ENUM_NUM_RE,
            _DOT_NUM_RE, _CIRCLED_RE, _ORDINAL_ITEM_RE, _Q_LABEL_RE,
        )
    )
    if numbered_hits >= 2 or len(_TAG_RE.findall(cleaned)) >= 2 or len(_BULLET_LINE_RE.findall(cleaned)) >= 2:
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
