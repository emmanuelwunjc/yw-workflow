#!/usr/bin/env python3
"""Enforce the >4 non-test source files atomicity ceiling on issue creation."""
import fnmatch
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from module_size_lib import CODE_SUFFIXES, strip_html_comments_and_fences

MAX_NON_TEST_FILES = 4
MIN_RATIONALE_CHARS = 15
EXEMPT_LABELS = frozenset({"tracker", "layer", "type:tracker", "type:layer"})
EXEMPT_LABEL_PREFIXES = ("wayfinder:",)
EXEMPT_TITLE_PREFIXES = ("tracker:", "layer:", "map:")
TEST_NAME_PATTERNS = ("test_*.py", "*_test.py", "*-selftest.*", "*.test.*", "*.spec.*")

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LIST_PREFIX_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_LINE_ANCHOR_RE = re.compile(r"#L\d+(?:-L?\d+)?$", re.IGNORECASE)
_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?(?::\d+)?$")
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_ESCAPE_RE = re.compile(
    r"^(?:\*\*)?(?:Split\s+exemption|Cannot\s+be\s+split|Mechanical\s+rename|Mechanical\s+deletion)"
    r"(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+)$",
    re.IGNORECASE,
)


def _repo_exempt_labels(cfg) -> set:
    if not (cfg and hasattr(cfg, "value")):
        return set()
    raw_ex = cfg.value("issue_template_guard", "exempt_labels")
    if isinstance(raw_ex, list) and all(isinstance(x, str) for x in raw_ex):
        return {x.strip().lower() for x in raw_ex if x.strip()}
    return set()


def _is_exempt(call, cfg) -> bool:
    title = (getattr(call, "title", "") or "").strip().lower()
    if title.startswith(EXEMPT_TITLE_PREFIXES):
        return True
    repo_exempt = _repo_exempt_labels(cfg)
    for raw in getattr(call, "labels", None) or ():
        lbl = str(raw).strip().lower()
        if not lbl:
            continue
        if lbl in EXEMPT_LABELS or lbl in repo_exempt or lbl.startswith(EXEMPT_LABEL_PREFIXES):
            return True
    return False


def _extract_files_lines(cleaned: str) -> tuple[bool, list[str]]:
    found = False
    in_files = False
    files_depth = 0
    lines: list[str] = []
    for ln in cleaned.split("\n"):
        hm = _HEADING_RE.match(ln.strip(" \t"))
        if hm:
            level = len(hm.group(1))
            title = hm.group(2).rstrip("#").strip().lower()
            if in_files and level <= files_depth:
                in_files = False
            if level in (2, 3) and title == "files":
                found = True
                in_files = True
                files_depth = level
            continue
        if in_files:
            lines.append(ln)
    return found, lines


def _normalize_token(raw_tok: str) -> str:
    tok = raw_tok.strip("`'\"()[]<>").rstrip(".,;:")
    if not tok or _URL_RE.match(tok):
        return ""
    tok = _LINE_ANCHOR_RE.sub("", tok)
    tok = _LINE_SUFFIX_RE.sub("", tok).rstrip(":")
    tok = tok.strip("`'\"()[]<>").rstrip(".,;:")
    tok = _LINE_SUFFIX_RE.sub("", tok).rstrip(":")
    tok = tok.replace("\\", "/")
    while tok.startswith("./"):
        tok = tok[2:]
    if not tok or tok.endswith("/"):
        return ""
    return tok


def _is_test_path(path_str: str) -> bool:
    p = Path(path_str)
    if "tests" in [part.lower() for part in p.parts[:-1]]:
        return True
    name = p.name.lower()
    return any(fnmatch.fnmatch(name, pat) for pat in TEST_NAME_PATTERNS)


def _replace_md_link(match: re.Match) -> str:
    label, target = match.group(1).strip(), match.group(2).strip()
    if not _URL_RE.match(target):
        return f" {target} "
    if "." in label and " " not in label:
        return f" {label} "
    return " "


def _extract_non_test_code_files(lines: list[str]) -> list[str]:
    seen: set[str] = set()
    files: list[str] = []
    for ln in lines:
        s = _LIST_PREFIX_RE.sub("", ln.strip(" \t"))
        if not s:
            continue
        s = _MD_LINK_RE.sub(_replace_md_link, s)
        for raw_tok in re.split(r"[\s,]+", s):
            norm = _normalize_token(raw_tok)
            if not norm:
                continue
            if Path(norm).suffix.lower() not in CODE_SUFFIXES:
                continue
            if _is_test_path(norm):
                continue
            if norm not in seen:
                seen.add(norm)
                files.append(norm)
    return files


def _has_escape_hatch(cleaned: str) -> bool:
    for ln in cleaned.split("\n"):
        s = _LIST_PREFIX_RE.sub("", ln.strip(" \t"))
        m = _ESCAPE_RE.match(s)
        if not m:
            continue
        rationale = re.sub(r"\s+", "", m.group(1))
        if len(rationale) >= MIN_RATIONALE_CHARS:
            return True
    return False


def validate_atomicity(call, cfg=None):
    """Return None on pass, or an 'Atomicity: ...' error string when >4 code files lack an exemption."""
    if _is_exempt(call, cfg):
        return None
    cleaned = strip_html_comments_and_fences(getattr(call, "body", "") or "")
    found, lines = _extract_files_lines(cleaned)
    if not found:
        return None
    files = _extract_non_test_code_files(lines)
    if len(files) <= MAX_NON_TEST_FILES:
        return None
    if _has_escape_hatch(cleaned):
        return None
    listed = ", ".join(files)
    return (
        f"Atomicity: issue lists {len(files)} non-test code files (limit is {MAX_NON_TEST_FILES}): "
        f"{listed}. Split into smaller issues (<= {MAX_NON_TEST_FILES} non-test code files each), "
        "or add a structured exemption (`Split exemption:`, `Cannot be split:`, "
        "`Mechanical rename:`, or `Mechanical deletion:` followed by at least 15 non-whitespace characters of rationale)."
    )
