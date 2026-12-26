#!/usr/bin/env python3
"""Shared configuration, line-counting, and policy matrix for module-size guards."""
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handrail_config

DEFAULT_SPLIT_TRIGGER = 350
DEFAULT_HARD_CEILING = 400
CODE_SUFFIXES = frozenset({
    ".py", ".pyi", ".sh", ".bash", ".zsh", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".rb", ".php", ".pl", ".pm", ".lua",
    ".r", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".cs", ".fs",
    ".swift", ".m", ".mm", ".dart", ".ex", ".exs",
})

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LIMIT_RE = re.compile(r"\bModule\s+size\s+limit\s*:\s*(\d+)\s*lines?\b", re.IGNORECASE)


# The last sentences of each refusal.
REFUSAL_END = (
    "If your task creates this file or changes the structure of this code, split the file by responsibility. "
    "If it does not, stop: name the file and its line counts in your report. Do not join lines. "
    "Do not remove comments or blank lines. Do not write the file in another form."
)
# In its place for a file that had more lines than the limit on the base commit:
# only such a file can get an exemption (tools/size_exemption.py).
EXEMPTION_END = (
    "If your task changes the structure of this code, split the file by responsibility. "
    "If it does not, add this line to the pull request text: `size-exemption: <path> | <reason>`. "
    "Only the reviewer can accept it. Do not join lines. Do not remove comments or blank lines. "
    "Do not write the file in another form."
)


class ModuleSizeConfigError(Exception):
    """Raised when repo module-size config has conflicting or invalid strict state."""


@dataclass(frozen=True)
class ModuleSizeConfig:
    split_trigger: int = DEFAULT_SPLIT_TRIGGER
    hard_ceiling: int = DEFAULT_HARD_CEILING
    legacy_exempt: tuple = ()

    def is_exempt(self, rel_path: str) -> bool:
        norm = normalize_rel_path(rel_path)
        if not norm:
            return False
        for pat in self.legacy_exempt:
            if any(ch in pat for ch in "*?["):
                if fnmatch.fnmatch(norm, pat):
                    return True
            elif norm == pat:
                return True
        return False


@dataclass(frozen=True)
class SizeDecision:
    allowed: bool
    action: str  # "allow" | "warn" | "block"
    message: str
    old_lines: int
    new_lines: int
    hard_ceiling: int
    split_trigger: int
    legacy_exempt: bool
    can_exempt: bool = False  # a refusal that a reviewer can lift


def normalize_rel_path(path_str: str) -> str:
    norm = str(path_str or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def is_code_file(path_str: str) -> bool:
    if not path_str:
        return False
    return Path(path_str).suffix.lower() in CODE_SUFFIXES


def count_lines(text: str) -> int:
    return len((text or "").splitlines())


def _fence_open(line: str):
    """Return (mark, length) when a row starts a code fence, else None."""
    m = _FENCE_RE.match(line)
    if not m:
        return None
    marks = m.group(1)
    if marks[0] == "`" and "`" in line[m.end():]:
        return None
    return marks[0], len(marks)


def _fence_close(line: str, fch: str, flen: int) -> bool:
    """Return True when a row closes the open code fence."""
    m = _FENCE_RE.match(line)
    if not m:
        return False
    marks = m.group(1)
    return marks[0] == fch and len(marks) >= flen and line[m.end():].strip(" \t") == ""


def _strip_comments_on_row(line: str, in_comment: bool):
    """Strip HTML comments from one row; return (kept_text, in_comment, had_comment)."""
    out, i, had = [], 0, in_comment
    while i < len(line):
        if in_comment:
            end = line.find("-->", i)
            if end == -1:
                return "".join(out), True, True
            in_comment, i = False, end + 3
        else:
            start = line.find("<!--", i)
            if start == -1:
                out.append(line[i:])
                return "".join(out), False, had
            out.append(line[i:start])
            in_comment, had, i = True, True, start + 4
    return "".join(out), in_comment, had


def strip_html_comments_and_fences(text: str) -> str:
    """Strip HTML comments (including unclosed) and fenced code blocks.

    Shared text-reader rules (size exemptions, doc limits, issue atomicity):
    - A row ends at LF, CRLF, or a lone CR, and at no other character.
      Returned rows are joined by LF, so callers split on "\\n".
    - A fence starts with three or more backticks or tildes after 0 to 3
      spaces. A row of backticks with one more backtick after them starts no
      fence.
    - A fence ends at a row with the same mark, of the same or greater length,
      after 0 to 3 spaces, with only spaces or tabs after it.
    - A comment mark in a fence is text. A fence mark in a comment is text.
    - Reading the returned text again follows the same rules.
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    out = []
    in_fence, fch, flen = False, "", 0
    in_comment, prefix = False, ""
    for line in raw.split("\n"):
        if in_fence:
            if _fence_close(line, fch, flen):
                in_fence = False
            continue
        if not in_comment:
            opened = _fence_open(line)
            if opened is not None:
                in_fence, (fch, flen) = True, opened
                continue
        part, in_comment, had = _strip_comments_on_row(line, in_comment)
        if in_comment:
            prefix += part
            continue
        row, prefix = prefix + part, ""
        if had:
            while not in_comment and "<!--" in row:
                row, in_comment, _ = _strip_comments_on_row(row, False)
            if in_comment:
                prefix = row
                continue
            if not row:
                continue
            opened = _fence_open(row)
            if opened is not None:
                in_fence, (fch, flen) = True, opened
                continue
        out.append(row)
    if in_comment and prefix:
        while "<!--" in prefix:
            prefix, _, _ = _strip_comments_on_row(prefix, False)
        if prefix and _fence_open(prefix) is None:
            out.append(prefix)
    return "\n".join(out)


def _positive_int(val, name: str, source: str):
    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
        return val
    sys.stderr.write(f"module-size: ignoring invalid {name} ({val!r}) in {source}; using fallback\n")
    return None


def _extract_doc_limit(repo_root: Path):
    """Parse `Module size limit: N lines` from root CLAUDE.md / AGENTS.md."""
    found = {}
    for fname in ("CLAUDE.md", "AGENTS.md"):
        fpath = repo_root / fname
        if not fpath.is_file():
            continue
        try:
            raw = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ModuleSizeConfigError(f"cannot read {fname}: {exc}") from exc
        vals = []
        for m in _LIMIT_RE.finditer(strip_html_comments_and_fences(raw)):
            n = int(m.group(1))
            if n <= 0:
                sys.stderr.write(f"module-size: ignoring non-positive limit {n} in {fname}\n")
            else:
                vals.append(n)
        unique = sorted(set(vals))
        if len(unique) > 1:
            raise ModuleSizeConfigError(f"conflicting Module size limit values in {fname}: {unique}")
        if unique:
            found[fname] = unique[0]
    distinct = set(found.values())
    if len(distinct) > 1:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(found.items()))
        raise ModuleSizeConfigError(f"conflicting Module size limit between docs ({detail})")
    return next(iter(distinct), None)


def _read_repo_handrail_doc(repo_root: Path, strict: bool) -> dict:
    present = [repo_root / n for n in handrail_config.BASENAMES if (repo_root / n).is_file()]
    if not present:
        return {}
    if len(present) > 1:
        if strict:
            raise ModuleSizeConfigError(f"ambiguous handrail config in {handrail_config.safe_path(repo_root)}")
        sys.stderr.write(f"module-size: both .handrail.toml and .handrail.json in {handrail_config.safe_path(repo_root)}, reading .handrail.toml\n")
    chosen = present[0]
    try:
        text = chosen.read_text(encoding="utf-8")
        data = json.loads(text) if chosen.suffix == ".json" else handrail_config.parse_toml(text)
    except Exception as exc:
        if strict:
            raise ModuleSizeConfigError(f"unreadable repo config ({handrail_config.safe_error(exc)})") from exc
        sys.stderr.write(f"module-size: repo config unreadable ({handrail_config.safe_error(exc)}), using defaults\n")
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ModuleSizeConfigError("handrail config root must be a table")
        sys.stderr.write("module-size: repo config root is not a table, using defaults\n")
        return {}
    return data


def _clamp_split_trigger(raw_split, hard_ceiling: int) -> int:
    if raw_split is not None:
        if raw_split > hard_ceiling:
            sys.stderr.write(f"module-size: split_trigger ({raw_split}) exceeds hard_ceiling ({hard_ceiling}); clamping to {hard_ceiling}\n")
            return hard_ceiling
        return max(1, raw_split)
    if hard_ceiling == DEFAULT_HARD_CEILING:
        return DEFAULT_SPLIT_TRIGGER
    if hard_ceiling > 50:
        return hard_ceiling - 50
    return max(1, hard_ceiling - max(1, hard_ceiling // 5))


def load_module_size_config(repo_root=None, strict: bool = False) -> ModuleSizeConfig:
    """Load effective module-size thresholds and legacy_exempt list for repo_root."""
    if repo_root is None:
        return ModuleSizeConfig()
    root = Path(repo_root)
    doc_limit = _extract_doc_limit(root)
    sec = _read_repo_handrail_doc(root, strict=strict).get("module_size")
    if sec is None:
        sec = {}
    elif not isinstance(sec, dict):
        sys.stderr.write("module-size: [module_size] must be a table; using defaults\n")
        sec = {}

    raw_hard = _positive_int(sec["hard_ceiling"], "hard_ceiling", "[module_size]") if "hard_ceiling" in sec else None
    hard_ceiling = raw_hard if raw_hard is not None else (doc_limit if doc_limit is not None else DEFAULT_HARD_CEILING)
    raw_split = _positive_int(sec["split_trigger"], "split_trigger", "[module_size]") if "split_trigger" in sec else None
    split_trigger = _clamp_split_trigger(raw_split, hard_ceiling)

    exempt = []
    if "legacy_exempt" in sec:
        raw_ex = sec["legacy_exempt"]
        if isinstance(raw_ex, list):
            for item in raw_ex:
                if isinstance(item, str) and item.strip():
                    exempt.append(normalize_rel_path(item))
                else:
                    sys.stderr.write(f"module-size: ignoring non-string legacy_exempt entry ({item!r})\n")
        else:
            sys.stderr.write(f"module-size: ignoring non-list legacy_exempt ({raw_ex!r})\n")
    return ModuleSizeConfig(split_trigger=split_trigger, hard_ceiling=hard_ceiling, legacy_exempt=tuple(exempt))


def resolve_repo_root(target_path=None, cwd=None):
    """Find git repository root for target_path (or cwd), returning resolved Path or None."""
    candidates = []
    if target_path is not None:
        p = Path(target_path)
        if not p.is_absolute() and cwd:
            p = Path(cwd) / p
        cur = p if p.is_dir() else p.parent
        while cur != cur.parent and not cur.exists():
            cur = cur.parent
        if cur.is_dir():
            candidates.append(cur)
    if cwd and os.path.isdir(cwd):
        candidates.append(Path(cwd))
    for start in candidates:
        try:
            done = subprocess.run(
                ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if done.returncode == 0 and done.stdout.strip():
                return Path(done.stdout.strip()).resolve()
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def repo_relative_path(target_path: Path, repo_root) -> str:
    """Return POSIX path relative to repo_root when inside it, else normalized path string."""
    if repo_root is None:
        return normalize_rel_path(str(target_path))
    root_res = Path(repo_root).resolve()
    parts = []
    cur = target_path
    while not cur.exists() and cur != cur.parent:
        parts.append(cur.name)
        cur = cur.parent
    try:
        resolved = cur.resolve()
        for name in reversed(parts):
            resolved = resolved / name
        return normalize_rel_path(resolved.relative_to(root_res).as_posix())
    except (OSError, ValueError):
        return normalize_rel_path(str(target_path))


def evaluate_change(
    rel_path: str, old_lines: int, new_lines: int, is_new: bool = False,
    config: ModuleSizeConfig = None, legacy_exempt_override=None,
) -> SizeDecision:
    """Evaluate a code-module size change against hard_ceiling, split_trigger, and legacy_exempt."""
    cfg = config or ModuleSizeConfig()
    exempt = cfg.is_exempt(rel_path) if legacy_exempt_override is None else bool(legacy_exempt_override)

    can_exempt = not is_new and old_lines > cfg.hard_ceiling
    end = EXEMPTION_END if can_exempt else REFUSAL_END

    def decide(allowed: bool, action: str, message: str) -> SizeDecision:
        return SizeDecision(
            allowed=allowed, action=action, message=message, old_lines=0 if is_new else old_lines,
            new_lines=new_lines, hard_ceiling=cfg.hard_ceiling, split_trigger=cfg.split_trigger, legacy_exempt=exempt,
            can_exempt=can_exempt and not allowed,
        )

    if new_lines <= cfg.hard_ceiling:
        if new_lines > cfg.split_trigger:
            return decide(True, "warn", f"Module size warning: `{rel_path}` is {new_lines} lines (split trigger: {cfg.split_trigger}, hard ceiling: {cfg.hard_ceiling}). Consider splitting before crossing {cfg.hard_ceiling} lines.")
        return decide(True, "allow", "")
    if is_new:
        return decide(False, "block", f"BLOCKED: new code module `{rel_path}` has {new_lines} lines, exceeding the hard ceiling of {cfg.hard_ceiling} lines. {REFUSAL_END}")
    if exempt:
        if new_lines <= old_lines:
            return decide(True, "warn", f"Module size notice: legacy-exempt `{rel_path}` is {new_lines} lines (was {old_lines}, ceiling {cfg.hard_ceiling}; neutral/shrinking edit allowed).")
        return decide(False, "block", f"BLOCKED: legacy-exempt oversized module `{rel_path}` would grow from {old_lines} to {new_lines} lines (hard ceiling: {cfg.hard_ceiling}). Legacy-exempt files may stay neutral or shrink, never grow. {end}")
    if new_lines < old_lines:
        return decide(True, "warn", f"Module size notice: oversized `{rel_path}` shrank from {old_lines} to {new_lines} lines (hard ceiling: {cfg.hard_ceiling}; continue splitting).")
    return decide(False, "block", f"BLOCKED: `{rel_path}` would be {new_lines} lines (was {old_lines}, hard ceiling: {cfg.hard_ceiling}). Non-exempt modules above {cfg.hard_ceiling} lines may only shrink. {end}")
