#!/usr/bin/env python3
"""PreToolUse hook (Write|Edit|MultiEdit|NotebookEdit): enforce light mode only."""
from collections import Counter
import fnmatch
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_io  # noqa: E402
try:
    import handrail_config
except Exception:
    handrail_config = None

RULE = "light_mode_only"
SKIP_DIRS = frozenset({"node_modules", "vendor", "_vendor", "dist", "build", ".next", "_archive"})
UI_SUFFIXES = frozenset({
    ".css", ".scss", ".sass", ".less", ".html", ".htm", ".svg", ".jsx", ".tsx",
    ".vue", ".svelte", ".astro", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".mdx",
})

PLOTLY_DARK_RE = re.compile(r"""(['"])plotly_dark\1""")
PYTHON_PATTERNS = (
    (PLOTLY_DARK_RE, "chart dark theme (plotly_dark)"),
    (re.compile(r"""(['"])dark_background\1"""), "chart dark theme (dark_background)"),
    (re.compile(r"""\bthemes?\.enable\s*\(\s*(['"])dark\1\s*\)"""), "chart dark theme (Altair)"),
)
SIMPLE_UI_PATTERNS = (
    (re.compile(r"""@media\b[^{;]{0,300}\(\s*prefers-color-scheme\s*:\s*dark\s*\)""", re.I), "@media prefers-color-scheme: dark"),
    (re.compile(r"""\bdata-(?:theme|color-scheme)\s*=\s*(?:(['"])dark\1|dark(?=\s|\]|>|$))""", re.I), "dark theme attribute"),
    (re.compile(r"""\.setAttribute\s*\(\s*(['"])data-(?:theme|color-scheme)\1\s*,\s*(['"])dark\2\s*\)""", re.I), "dark theme attribute"),
    (re.compile(r"""\.dataset\.(?:theme|colorScheme)\s*=\s*(['"])dark\1"""), "dark theme attribute"),
    (re.compile(r"""(?:(?<![A-Za-z0-9_/-])|(?<=\bhtml)|(?<=\bbody))\.(?:dark-theme|dark-mode|theme-dark)(?![A-Za-z0-9_-])"""), "dark theme selector"),
    (re.compile(r"""(?:\bhtml|(?<![A-Za-z0-9_-]):root)\.dark(?![A-Za-z0-9_-])"""), "dark theme selector"),
    (re.compile(r"""(?:^|(?<=[\s"'`:]))dark:(?:[a-z]+-[a-z0-9\[\]/%-]+|(?:invert|hidden|block|flex|grid|inline|visible|invisible|underline|italic|truncate|antialiased)(?![A-Za-z0-9_-]))"""), "Tailwind dark: utility"),
    (re.compile(r"""\bdarkMode\s*:\s*(?:(['"])(?:class|media|selector|variant)\1|\[\s*(['"])(?:class|media|selector|variant)\2)"""), "Tailwind darkMode config"),
    (re.compile(r"""@custom-variant\s+dark\b"""), "Tailwind @custom-variant dark"),
    (re.compile(r"""\bmatchMedia\s*\(\s*(['"`])[^'"`]*prefers-color-scheme\s*:\s*dark[^'"`]*\1\s*\)""", re.I), "matchMedia prefers-color-scheme: dark"),
    (re.compile(r"""\bcolorScheme\s*:\s*(['"])dark\1""", re.I), "colorScheme: dark"),
    (re.compile(r"""\b(?:toggleTheme|toggleDarkMode|ThemeToggle|DarkModeToggle|setDarkMode|isDarkMode)\b"""), "theme toggle identifier"),
    (PLOTLY_DARK_RE, "chart dark theme (plotly_dark)"),
)

COLOR_SCHEME_CSS_RE = re.compile(r"""(?<![A-Za-z0-9_-])color-scheme\s*:\s*([^;{}\n/]+)""", re.I)
META_TAG_RE = re.compile(r"""<meta\b[^>]*>""", re.I | re.DOTALL)
META_NAME_RE = re.compile(r"""\bname\s*=\s*(?:(['"])color-scheme\1|color-scheme(?=\s|>))""", re.I)
META_CONTENT_RE = re.compile(r"""\bcontent\s*=\s*(?:(['"])([^"']*)\1|([^\s>]+))""", re.I)
FILTER_DECL_RE = re.compile(r"""(?<![A-Za-z0-9_-])filter\s*:\s*([^;{}\n"']+|(['"])[^'"]+\2)""", re.I)
INVERT_CALL_RE = re.compile(r"""\binvert\s*\(""", re.I)
HUE_ROTATE_RE = re.compile(r"""\bhue-rotate\s*\(\s*-?180deg\s*\)""", re.I)
CSS_BLOCK_RE = re.compile(r"""(?:^|[;{}])\s*([^{};@]+?)\s*\{([^{}]*)\}""")
ROOT_SEL_RE = re.compile(r"""(?:html|:root|body)(?:\.[A-Za-z0-9_-]+|\[[^\]]+\])*""", re.I)
ROOT_INVERT_RE = re.compile(r"""(?<![A-Za-z0-9_-])filter\s*:\s*[^;{}\n]*\binvert\s*\(\s*(?:1(?:\.0+)?|100%|0?\.[89]\d*)\s*\)""", re.I)
ECHARTS_INIT_RE = re.compile(r"""\becharts\s*\.\s*init\s*\(""")
VEGA_EMBED_RE = re.compile(r"""\b(?:vegaEmbed|vega\.embed)\s*\(""")
VEGA_THEME_DARK_RE = re.compile(r"""\btheme\s*:\s*(['"])dark\1""")


def _norm(text: str) -> str:
    return " ".join(text.split())


def _split_call_args(text: str, open_paren_idx: int):
    """Split top-level call arguments starting right after '('; return (args, end_idx)."""
    args, start, depth, in_quote, escaped = [], open_paren_idx + 1, 1, None, False
    i, n = start, len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\" and in_quote != "`":
                escaped = True
            elif ch == in_quote:
                in_quote = None
        elif ch in ("'", '"', "`"):
            in_quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                args.append(text[start:i])
                return args, i + 1
        elif ch == "," and depth == 1:
            args.append(text[start:i])
            start = i + 1
        i += 1
    return args, n


def _find_python_matches(text: str):
    return [(label, _norm(m.group(0))) for regex, label in PYTHON_PATTERNS for m in regex.finditer(text)]


def _find_ui_matches(text: str):
    hits = [(label, _norm(m.group(0))) for regex, label in SIMPLE_UI_PATTERNS for m in regex.finditer(text)]
    for m in COLOR_SCHEME_CSS_RE.finditer(text):
        if re.search(r"\bdark\b", m.group(1), re.I):
            hits.append(("color-scheme: dark", _norm(m.group(0))))
    for m in META_TAG_RE.finditer(text):
        tag = m.group(0)
        if META_NAME_RE.search(tag):
            cm = META_CONTENT_RE.search(tag)
            if cm and re.search(r"\bdark\b", cm.group(2) or cm.group(3) or "", re.I):
                hits.append(("meta color-scheme: dark", _norm(tag)))
    for m in FILTER_DECL_RE.finditer(text):
        if INVERT_CALL_RE.search(m.group(1)) and HUE_ROTATE_RE.search(m.group(1)):
            hits.append(("page-inversion invert/hue-rotate filter hack", _norm(m.group(0))))
    for m in CSS_BLOCK_RE.finditer(text):
        parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
        if any(ROOT_SEL_RE.fullmatch(p) for p in parts) and ROOT_INVERT_RE.search(m.group(2)):
            hits.append(("root-level invert filter", _norm(m.group(0))))
    for m in ECHARTS_INIT_RE.finditer(text):
        args, end_idx = _split_call_args(text, m.end() - 1)
        if len(args) >= 2 and re.fullmatch(r"""(['"])dark\1""", args[1].strip()):
            hits.append(("chart dark theme (ECharts)", _norm(text[m.start():end_idx])))
    for m in VEGA_EMBED_RE.finditer(text):
        args, end_idx = _split_call_args(text, m.end() - 1)
        if any(VEGA_THEME_DARK_RE.search(a) for a in args[1:]):
            hits.append(("chart dark theme (Vega-Embed)", _norm(text[m.start():end_idx])))
    return hits


def _scan_text(text: str, mode: str):
    if not text:
        return []
    if mode == "python":
        return _find_python_matches(text)
    if mode == "notebook":
        ui_text = text.replace('\\"', '"').replace("\\'", "'").replace("\\n", "\n")
        return _find_python_matches(text) + _find_ui_matches(ui_text)
    return _find_ui_matches(text)


def _added_matches(old_text: str, new_text: str, mode: str):
    new_counts = Counter(_scan_text(new_text, mode))
    if not new_counts:
        return []
    return list((new_counts - Counter(_scan_text(old_text, mode))).elements())


def _notebook_text(raw: str) -> str:
    try:
        doc = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(doc, dict) and isinstance(doc.get("cells"), list):
        chunks = []
        for cell in doc["cells"]:
            if isinstance(cell, dict):
                src = cell.get("source")
                if isinstance(src, list):
                    chunks.append("".join(s for s in src if isinstance(s, str)))
                elif isinstance(src, str):
                    chunks.append(src)
        return "\n".join(chunks)
    return raw


def _route_target(tool: str, target: Path):
    try:
        resolved = target.resolve()
    except OSError:
        resolved = target
    if resolved == Path(__file__).resolve() or target.name == "light-mode-only.py":
        return None
    if any(part in SKIP_DIRS for part in target.parts[:-1]):
        return None
    suffix = target.suffix.lower()
    if tool == "NotebookEdit" or suffix == ".ipynb":
        return "notebook"
    if suffix == ".py":
        low = target.name.lower()
        if "tests" in target.parts[:-1] or low.startswith(("test_", "lint_")) or low.endswith(("_test.py", "-selftest.py", "_lint.py")):
            return None
        return "python"
    return "ui" if suffix in UI_SUFFIXES else None


def _collect_hits(tool: str, inp: dict, mode: str, is_ipynb_json_edit: bool):
    if tool == "Write":
        content = inp.get("content") if "content" in inp else inp.get("new_source")
        if not isinstance(content, str):
            return []
        return _scan_text(_notebook_text(content) if mode == "notebook" else content, mode)
    if tool == "NotebookEdit":
        if inp.get("edit_mode") == "delete":
            return []
        src = inp.get("new_source") if "new_source" in inp else inp.get("content")
        return _scan_text(src, "notebook") if isinstance(src, str) else []
    raw_edits = inp.get("edits")
    entries = (
        [(e.get("old_string") or "", e.get("new_string") or "") for e in raw_edits if isinstance(e, dict)]
        if isinstance(raw_edits, list) and len(raw_edits) > 0
        else [(inp.get("old_string") or "", inp.get("new_string") or "")]
    )
    hits = []
    for old_s, new_s in entries:
        if not isinstance(new_s, str):
            continue
        old_str = old_s if isinstance(old_s, str) else ""
        if is_ipynb_json_edit:
            old_str = old_str.replace('\\"', '"').replace("\\'", "'").replace("\\n", "\n")
            new_s = new_s.replace('\\"', '"').replace("\\'", "'").replace("\\n", "\n")
        hits.extend(_added_matches(old_str, new_s, mode))
    return hits


def _config_dir(target: Path, cwd: str) -> str:
    cur = target if target.is_dir() else target.parent
    while cur != cur.parent and not cur.exists():
        cur = cur.parent
    if cur.is_dir():
        return str(cur)
    return cwd if cwd and os.path.isdir(cwd) else os.getcwd()


def _path_matches_allowlist(target: Path, cfg_root, raw_paths) -> bool:
    if not isinstance(raw_paths, list):
        sys.stderr.write("handrail: [light_mode_only] allow_paths must be a list of strings\n")
        return False
    rel_posix = None
    if cfg_root is not None:
        try:
            res_target, res_root = target.resolve(), Path(cfg_root).resolve()
            if res_target.is_relative_to(res_root):
                rel_posix = res_target.relative_to(res_root).as_posix()
        except OSError:
            rel_posix = None
    for item in raw_paths:
        if not isinstance(item, str) or not item.strip():
            sys.stderr.write("handrail: ignoring malformed entry in [light_mode_only] allow_paths\n")
            continue
        pat = item.strip().replace("\\", "/")
        while pat.startswith("./"):
            pat = pat[2:]
        if not pat or pat.startswith("/") or ".." in Path(pat).parts or rel_posix is None:
            continue
        if any(ch in pat for ch in "*?["):
            if fnmatch.fnmatch(rel_posix, pat) or (pat.startswith("**/") and fnmatch.fnmatch(rel_posix, pat[3:])):
                return True
        else:
            clean = pat.rstrip("/")
            if rel_posix == clean or rel_posix.startswith(clean + "/"):
                return True
    return False


def _policy_allows(target: Path, cwd: str):
    if handrail_config is None:
        return False, ""
    try:
        cfg = handrail_config.load(cwd=_config_dir(target, cwd))
    except Exception as exc:
        sys.stderr.write("handrail: config unreadable (%s), enforcing light_mode_only defaults\n" % handrail_config.safe_error(exc))
        return False, ""
    if not cfg.enabled(RULE):
        return True, ""
    try:
        allow_dark, allow_paths = cfg.value(RULE, "allow_dark_mode"), cfg.value(RULE, "allow_paths")
    except (KeyError, TypeError):
        return False, cfg.citation()
    if allow_dark is True:
        return True, ""
    if not isinstance(allow_dark, bool):
        sys.stderr.write("handrail: [light_mode_only] allow_dark_mode must be a boolean, ignoring it\n")
    if _path_matches_allowlist(target, cfg.root, allow_paths):
        return True, ""
    return False, cfg.citation()


def _deny(hits, citation: str):
    labels = list(dict.fromkeys(label for label, _ in hits))
    reason = (
        f"Blocked by light-mode-only: matched {', '.join(labels)}. "
        "Light mode only is the default for pages, charts, and visual outputs. "
        "Remove the dark-mode code, or ask the owner before changing it. "
        "Never edit .handrail.toml to set allow_dark_mode = true without explicit owner approval."
    )
    if citation:
        reason += " " + citation
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def main():
    try:
        payload = json.loads(hook_io.read_input())
    except (ValueError, json.JSONDecodeError):
        sys.exit(0)
    if not isinstance(payload, dict):
        sys.exit(0)
    tool = payload.get("tool_name")
    if tool not in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        sys.exit(0)
    inp = payload.get("tool_input")
    if not isinstance(inp, dict):
        sys.exit(0)
    raw_path = (inp.get("notebook_path") or inp.get("file_path") or "") if tool == "NotebookEdit" else (inp.get("file_path") or inp.get("notebook_path") or "")
    if not isinstance(raw_path, str) or not raw_path.strip():
        sys.exit(0)
    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else os.getcwd()
    target = Path(raw_path)
    if not target.is_absolute():
        target = Path(cwd) / target
    mode = _route_target(tool, target)
    if mode is None:
        sys.exit(0)
    hits = _collect_hits(tool, inp, mode, is_ipynb_json_edit=(tool != "NotebookEdit" and target.suffix.lower() == ".ipynb"))
    if not hits:
        sys.exit(0)
    allowed, citation = _policy_allows(target, cwd)
    if allowed:
        sys.exit(0)
    _deny(hits, citation)
    sys.exit(0)


if __name__ == "__main__":
    main()
