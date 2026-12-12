#!/usr/bin/env python3
"""Parse PR templates and validate PR bodies against ELI5 and template sections."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import sys

_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_CHECKLIST_LINE_RE = re.compile(r"^[-*]\s+\[[ xX]\](?:\s|$)")
_OPT_MARKER_RE = re.compile(r"(?:\(\s*optional\s*\)|\[\s*optional\s*\])", re.I)
_ELI5_RE = re.compile(r"^eli5\b", re.I)
_ELI5_PLACEHOLDERS = {"tbd", "todo", "n/a", "none", "...", "placeholder"}
_SEC_PLACEHOLDERS = {"tbd", "todo", "...", "placeholder"}
_ANGLE_PH_RE = re.compile(r"^<[^>\n]+>$")
_BRACKET_PH_RE = re.compile(r"^\[[^\]\n]+\]$")


@dataclass
class PrTemplateSection:
    """One section extracted from a PR template file."""
    heading: str
    optional: bool = False
    checklist_only: bool = False
    default_text: str = ""


@dataclass
class ParsedPrTemplate:
    """Parsed PR template keyed by repo-relative path."""
    path: str
    sections: list[PrTemplateSection] = field(default_factory=list)


def _norm_txt(text):
    return " ".join(_HTML_COMMENT.sub("", text or "").split()).strip()


def _extract_sections(body):
    """Extract markdown sections outside fences, keeping nested prose without raw subheaders."""
    cleaned = _HTML_COMMENT.sub("", (body or "").replace("\r\n", "\n"))
    sections, stack = {}, []
    in_fence, fence_ch, fence_len = False, "", 0
    for ln in cleaned.splitlines():
        s_left = ln.lstrip()
        fm = _FENCE_RE.match(s_left)
        if in_fence:
            if fm and fm.group(1)[0] == fence_ch and len(fm.group(1)) >= fence_len and not s_left[fm.end():].strip():
                in_fence = False
            else:
                for _, _, buf in stack:
                    buf.append(ln)
            continue
        if fm:
            in_fence, fence_ch, fence_len = True, fm.group(1)[0], len(fm.group(1))
            for _, _, buf in stack:
                buf.append(ln)
            continue
        if (hm := _HEADING_RE.match(ln.strip())):
            level, key = len(hm.group(1)), hm.group(2).strip().lower()
            while stack and stack[-1][0] >= level:
                _, k, buf = stack.pop()
                txt = "\n".join(buf).strip()
                if k not in sections or not sections[k]:
                    sections[k] = txt
            stack.append((level, key, []))
        else:
            for _, _, buf in stack:
                buf.append(ln)
    while stack:
        _, k, buf = stack.pop()
        txt = "\n".join(buf).strip()
        if k not in sections or not sections[k]:
            sections[k] = txt
    return sections


def parse_pr_template(path, text):
    """Parse ## sections (or ### fallback when no ## exist) from a PR template."""
    cleaned = _HTML_COMMENT.sub("", (text or "").replace("\r\n", "\n"))
    raw_headings = []
    in_fence, fence_ch, fence_len = False, "", 0
    for ln in cleaned.splitlines():
        s_left = ln.lstrip()
        fm = _FENCE_RE.match(s_left)
        if in_fence:
            if fm and fm.group(1)[0] == fence_ch and len(fm.group(1)) >= fence_len and not s_left[fm.end():].strip():
                in_fence = False
            continue
        if fm:
            in_fence, fence_ch, fence_len = True, fm.group(1)[0], len(fm.group(1))
            continue
        if (hm := _HEADING_RE.match(ln.strip())) and len(hm.group(1)) in (2, 3):
            raw_headings.append((len(hm.group(1)), hm.group(2).strip()))
    target_level = 2 if any(lvl == 2 for lvl, _ in raw_headings) else 3
    picked = [h for lvl, h in raw_headings if lvl == target_level]
    sec_map = _extract_sections(cleaned)
    sections = []
    for h in picked:
        default_txt = sec_map.get(h.lower(), "")
        non_empty = [x.strip() for x in default_txt.splitlines() if x.strip()]
        chk = bool(non_empty) and all(_CHECKLIST_LINE_RE.match(x) for x in non_empty)
        sections.append(PrTemplateSection(h, bool(_OPT_MARKER_RE.search(h)), chk, default_txt))
    return ParsedPrTemplate(path, sections)


def _read_guard_cfg(cfg):
    exempt, opt_secs, default_tmpl = set(), set(), None
    if not (cfg and hasattr(cfg, "value")):
        return exempt, opt_secs, default_tmpl
    raw_ex = cfg.value("pr_template_guard", "exempt_labels")
    raw_opt = cfg.value("pr_template_guard", "optional_sections")
    raw_def = cfg.value("pr_template_guard", "default_template")
    if isinstance(raw_ex, list) and all(isinstance(x, str) for x in raw_ex):
        exempt = {x.strip().lower() for x in raw_ex if x.strip()}
    elif raw_ex is not None:
        print("handrail: [pr_template_guard].exempt_labels must be a list of strings, ignoring", file=sys.stderr)
    if isinstance(raw_opt, list) and all(isinstance(x, str) for x in raw_opt):
        opt_secs = {x.strip().lstrip("#").strip().lower() for x in raw_opt if x.strip()}
    elif raw_opt is not None:
        print("handrail: [pr_template_guard].optional_sections must be a list of strings, ignoring", file=sys.stderr)
    if isinstance(raw_def, str):
        default_tmpl = raw_def.strip() or None
    elif raw_def is not None:
        print("handrail: [pr_template_guard].default_template must be a string, ignoring", file=sys.stderr)
    return exempt, opt_secs, default_tmpl


def _is_placeholder(norm_val, is_eli5):
    low = norm_val.lower()
    if is_eli5:
        return low in _ELI5_PLACEHOLDERS or bool(_ANGLE_PH_RE.fullmatch(norm_val) or _BRACKET_PH_RE.fullmatch(norm_val))
    return low in _SEC_PLACEHOLDERS or bool(_ANGLE_PH_RE.fullmatch(norm_val))


def _is_missing_or_untouched(val, defaults, is_eli5=False, checklist_only=False):
    nv = _norm_txt(val)
    if not nv:
        return True
    if checklist_only:
        return False
    if _is_placeholder(nv, is_eli5):
        return True
    return any(nv == _norm_txt(d) for d in defaults if _norm_txt(d))


def _validate_sections(body_sections, tmpl_sections, opt_cfg):
    missing = []
    eli5_val = next((v for k, v in body_sections.items() if _ELI5_RE.match(k)), None)
    eli5_defs = [s.default_text for s in tmpl_sections if _ELI5_RE.match(s.heading) and s.default_text]
    if _is_missing_or_untouched(eli5_val, eli5_defs, is_eli5=True):
        missing.append("ELI5")
    for sec in tmpl_sections:
        if _ELI5_RE.match(sec.heading):
            continue
        low = sec.heading.strip().lower()
        if sec.optional or low in opt_cfg:
            continue
        val = next((v for k, v in body_sections.items() if k == low or k.startswith(low + " ")), None)
        if _is_missing_or_untouched(
            val, [sec.default_text] if sec.default_text else [], is_eli5=False, checklist_only=sec.checklist_only
        ):
            missing.append(sec.heading)
    return missing


def _find_template(templates, key):
    want = key.strip().replace("\\", "/").lower()
    for t in templates:
        p = Path(t.path)
        if want in (t.path.lower(), p.name.lower(), p.stem.lower()):
            return t
    return None


def _pick_single_file(templates):
    by_low = {t.path.lower(): t for t in templates}
    for rel in (".github/pull_request_template.md", "pull_request_template.md", "docs/pull_request_template.md"):
        if rel in by_low:
            return by_low[rel]
    return None


def validate_pr(call, raw_templates, cfg=None):
    """Return None on pass, or an actionable error string on violation."""
    if call.error:
        return call.error
    if not _norm_txt(call.body):
        return "PR body is missing or empty; every PR requires ## ELI5 and any required template sections."
    exempt, opt_cfg, default_tmpl = _read_guard_cfg(cfg)
    body_sections = _extract_sections(call.body)
    templates = [parse_pr_template(p, txt) for p, txt in sorted((raw_templates or {}).items())]
    low_labels = [lbl.strip().lower() for lbl in call.labels]
    if call.template:
        selected = _find_template(templates, call.template)
        if selected is None:
            return f"unknown PR template {call.template!r}"
        if any(lbl in exempt for lbl in low_labels):
            missing = _validate_sections(body_sections, [], opt_cfg)
            return f"missing or empty required section(s): {', '.join(missing)}" if missing else None
        missing = _validate_sections(body_sections, selected.sections, opt_cfg)
        return f"template {selected.path}: missing or untouched required section(s): {', '.join(missing)}" if missing else None
    if any(lbl in exempt for lbl in low_labels) or not templates:
        missing = _validate_sections(body_sections, [], opt_cfg)
        return f"missing or empty required section(s): {', '.join(missing)}" if missing else None
    selected = _find_template(templates, default_tmpl) if default_tmpl else None
    selected = selected or _pick_single_file(templates)
    if selected is None and len(templates) == 1:
        selected = templates[0]
    if selected is not None:
        missing = _validate_sections(body_sections, selected.sections, opt_cfg)
        return f"template {selected.path}: missing or untouched required section(s): {', '.join(missing)}" if missing else None
    for tmpl in templates:
        if not _validate_sections(body_sections, tmpl.sections, opt_cfg):
            return None
    names = ", ".join(t.path for t in templates)
    return f"PR body must satisfy ## ELI5 and all required sections of one template ({names})"
