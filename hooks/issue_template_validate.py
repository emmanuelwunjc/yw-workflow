#!/usr/bin/env python3
"""Parse .github/ISSUE_TEMPLATE files and validate issue bodies."""
from dataclasses import dataclass, field
from pathlib import Path
import re, sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import issue_atomicity

BUILTIN_EXEMPT_LABELS = {"tracker", "wayfinder:map", "wayfinder:grilling", "wayfinder:ticket"}
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_BOLD_KEY_RE = re.compile(r"^\*\*([^*\n:]+?):\*\*\s*(.*)$")
_ELI5_PREFIX_RE = re.compile(r"^ELI5\s*:\s*(.*)$", re.I)
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


@dataclass
class TemplateField:
    label: str
    required: bool = True
    defaults: list[str] = field(default_factory=list)
    bold_key: bool = False


@dataclass
class ParsedTemplate:
    filename: str
    name: str = ""
    title_prefix: str = ""
    labels: list[str] = field(default_factory=list)
    fields: list[TemplateField] = field(default_factory=list)
    bold_only: bool = False


def _strip_q(val):
    val = val.strip()
    return val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"') else val

def _parse_list(val):
    val = val.strip()
    if not val: return []
    inner = val[1:-1].strip() if val.startswith("[") and val.endswith("]") else val
    return [_strip_q(p) for p in inner.split(",") if _strip_q(p)] if inner else []


def _consume_block(lines, start_idx, key_indent, style):
    buf, c_indent, i = [], None, start_idx
    while i < len(lines):
        raw, stripped = lines[i], lines[i].strip()
        if not stripped: buf.append(""); i += 1; continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent <= key_indent: break
        if c_indent is None: c_indent = indent
        buf.append(raw[c_indent:] if len(raw) >= c_indent else stripped); i += 1
    while buf and buf[-1] == "": buf.pop()
    return (" ".join(x.strip() for x in buf) if style.startswith(">") else "\n".join(buf)).strip(), i


def _parse_frontmatter(lines):
    meta, i, n = {"labels": []}, 0, len(lines)
    while i < n:
        raw, s = lines[i], lines[i].strip()
        if not s or s.startswith("#") or ":" not in s or s.startswith("- "): i += 1; continue
        indent = len(raw) - len(raw.lstrip(" "))
        k, _, v = s.partition(":"); k, v = k.strip(), v.strip()
        if k == "labels":
            if v: meta["labels"].extend(_parse_list(v)); i += 1
            else:
                i += 1
                while i < n:
                    ln, ls = lines[i], lines[i].strip()
                    if ls and (len(ln) - len(ln.lstrip(" "))) <= indent and not ls.startswith("- "): break
                    if ls.startswith("- ") and (val := _strip_q(ls[2:])): meta["labels"].append(val)
                    i += 1
            continue
        elif k in ("name", "title"): meta[k] = _strip_q(v)
        i += 1
    return meta


def parse_config_yml(text):
    """Return blank_issues_enabled bool (default True)."""
    for ln in text.replace("\r\n", "\n").splitlines():
        s = ln.strip()
        if not s.startswith("#") and ":" in s:
            k, _, v = s.partition(":")
            if k.strip() == "blank_issues_enabled": return v.strip().lower() != "false"
    return True


def parse_yaml_form(filename, text):
    """Indentation-aware parser for GitHub YAML Issue Forms."""
    lines = text.replace("\r\n", "\n").splitlines()
    in_body, body_ind, i, n, top, fields = False, None, 0, len(lines), [], []
    cur, sec, attr_ind, attr_child_ind, opt_ind, in_opt = None, None, -1, -1, -1, False
    while i < n:
        raw, s = lines[i], lines[i].strip()
        if not s or s.startswith("#"): i += 1; continue
        indent = len(raw) - len(raw.lstrip(" "))
        if not in_body:
            if s == "body:" and indent == 0: in_body = True
            else: top.append(raw)
            i += 1; continue
        if s.startswith("- ") and (body_ind is None or indent <= body_ind):
            if body_ind is None: body_ind = indent
            if cur and cur["type"] != "markdown" and cur["label"]:
                fields.append(TemplateField(cur["label"], cur["required"], cur["defaults"]))
            cur = {"type": "", "label": "", "required": False, "defaults": []}
            sec, attr_ind, attr_child_ind, opt_ind, in_opt = None, -1, -1, -1, False
            if s[2:].strip().startswith("type:"): cur["type"] = _strip_q(s[2:].split(":", 1)[1])
            i += 1; continue
        if cur is None or ":" not in s: i += 1; continue
        if sec == "attributes" and indent > attr_ind and attr_child_ind == -1 and not s.startswith("- "):
            attr_child_ind = indent
        if in_opt and indent <= opt_ind and not s.startswith("- "): in_opt = False
        k, _, v = s.partition(":"); k, v = k.strip(), v.strip()
        if k == "type" and not cur["type"]: cur["type"] = _strip_q(v)
        elif k == "attributes" and not v: sec, attr_ind, attr_child_ind, in_opt = "attributes", indent, -1, False
        elif k == "validations" and not v: sec, in_opt = "validations", False
        elif sec == "attributes" and k == "options" and not v: in_opt, opt_ind = True, indent
        elif sec == "attributes" and not in_opt and k == "label" and indent == attr_child_ind: cur["label"] = _strip_q(v)
        elif sec == "attributes" and not in_opt and k in ("value", "placeholder", "description") and indent == attr_child_ind:
            if v in ("|", ">", "|-", ">-"):
                blk, i = _consume_block(lines, i + 1, indent, v)
                if blk and k != "description": cur["defaults"].append(blk)
                continue
            if k != "description" and (val := _strip_q(v)): cur["defaults"].append(val)
        elif sec == "validations" and k == "required": cur["required"] = v.lower() == "true"
        elif sec == "attributes" and in_opt and (k == "required" or s.startswith("- required:")) and v.lower() == "true":
            cur["required"] = True
        i += 1
    if cur and cur["type"] != "markdown" and cur["label"]:
        fields.append(TemplateField(cur["label"], cur["required"], cur["defaults"]))
    meta = _parse_frontmatter(top)
    return ParsedTemplate(filename, meta.get("name", ""), meta.get("title", ""), meta["labels"], fields)


def parse_md_template(filename, text):
    """Parse Markdown issue template frontmatter, headings, or bold-key fields."""
    norm = text.replace("\r\n", "\n")
    meta, body = {"labels": []}, norm
    if norm.startswith("---\n") and (end := norm.find("\n---", 4)) != -1:
        meta, body = _parse_frontmatter(norm[4:end].splitlines()), norm[end + 4:]
    cleaned = _HTML_COMMENT.sub("", body)
    headings, cur_h, buf = [], None, []
    for ln in cleaned.splitlines():
        if (hm := _HEADING_RE.match(ln.strip())) and len(hm.group(1)) in (2, 3):
            if cur_h is not None: headings.append((cur_h, "\n".join(buf).strip()))
            cur_h, buf = hm.group(2).strip(), []
        elif cur_h is not None: buf.append(ln)
    if cur_h is not None: headings.append((cur_h, "\n".join(buf).strip()))
    if headings:
        return ParsedTemplate(filename, meta.get("name", ""), meta.get("title", ""), meta["labels"],
                              [TemplateField(h, True, [d] if d else []) for h, d in headings])
    bold = [TemplateField(bm.group(1).strip(), True, [d] if (d := bm.group(2).strip()) else [], True)
            for ln in cleaned.splitlines() if (bm := _BOLD_KEY_RE.match(ln.strip()))]
    return ParsedTemplate(filename, meta.get("name", ""), meta.get("title", ""), meta["labels"],
                          bold if len(bold) >= 2 else [], len(bold) >= 2)


def load_parsed_templates(raw_templates):
    """Return (parsed_templates, blank_issues_enabled)."""
    blank_ok, parsed = True, []
    for name, text in sorted((raw_templates or {}).items()):
        low = name.lower()
        if low in ("config.yml", "config.yaml"): blank_ok = parse_config_yml(text)
        elif low.endswith((".yml", ".yaml")): parsed.append(parse_yaml_form(name, text))
        elif low.endswith(".md"): parsed.append(parse_md_template(name, text))
    return parsed, blank_ok


def _read_guard_cfg(cfg):
    exempt, label_map, default_tmpl = set(BUILTIN_EXEMPT_LABELS), {}, None
    if not (cfg and hasattr(cfg, "value")):
        return exempt, label_map, default_tmpl
    raw_ex = cfg.value("issue_template_guard", "exempt_labels")
    raw_map = cfg.value("issue_template_guard", "label_templates")
    raw_def = cfg.value("issue_template_guard", "default_template")
    if isinstance(raw_ex, list) and all(isinstance(x, str) for x in raw_ex):
        exempt.update(x.strip().lower() for x in raw_ex if x.strip())
    elif raw_ex is not None:
        print("handrail: [issue_template_guard].exempt_labels must be a list of strings, ignoring", file=sys.stderr)
    if isinstance(raw_map, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in raw_map.items()):
        label_map = {k.strip().lower(): v.strip() for k, v in raw_map.items()}
    elif raw_map is not None:
        print("handrail: [issue_template_guard].label_templates must be a string map, ignoring", file=sys.stderr)
    if isinstance(raw_def, str): default_tmpl = raw_def.strip() or None
    elif raw_def is not None:
        print("handrail: [issue_template_guard].default_template must be a string, ignoring", file=sys.stderr)
    return exempt, label_map, default_tmpl


def _find_template(templates, key):
    want = key.strip().lower()
    return next((t for t in templates if want in (t.filename.lower(), t.filename.rsplit(".", 1)[0].lower(), t.name.lower())), None)


def _norm_txt(text):
    return " ".join(_HTML_COMMENT.sub("", text or "").split()).strip()


def _flush_section(sections, frame):
    _, k, buf = frame
    txt = "\n".join(buf).strip()
    if k not in sections or not sections[k]:
        sections[k] = txt


def _fence_open(line):
    """Return (char, length) if line opens a CommonMark code fence, else None."""
    fm = _FENCE_RE.match(line)
    if not fm or (fm.group(1)[0] == "`" and "`" in fm.group(2)):
        return None
    return fm.group(1)[0], len(fm.group(1))

def _strip_line_comments(line, in_comment):
    """Strip outside-fence HTML comments on one line; return (text, in_comment)."""
    out, i = [], 0
    while i < len(line):
        if in_comment:
            end = line.find("-->", i)
            if end == -1: return "".join(out), True
            in_comment, i = False, end + 3
        else:
            start = line.find("<!--", i)
            if start == -1: return "".join(out) + line[i:], False
            out.append(line[i:start]); in_comment, i = True, start + 4
    return "".join(out), in_comment

def _extract_sections(body):
    """Extract markdown sections in one pass, preserving inner fenced lines."""
    sections, stack, eli5_inline = {}, [], None
    in_fence, fch, flen, in_comment = False, "", 0, False
    for ln in (body or "").splitlines():
        if in_fence:
            fm = _FENCE_RE.match(ln)
            if fm and fm.group(1)[0] == fch and len(fm.group(1)) >= flen and not fm.group(2).strip():
                in_fence = False
            else:
                for _, _, buf in stack: buf.append(ln)
            continue
        if not in_comment and (fo := _fence_open(ln)): in_fence, (fch, flen) = True, fo; continue
        cleaned, in_comment = _strip_line_comments(ln, in_comment)
        if not in_comment and cleaned and (fo := _fence_open(cleaned)): in_fence, (fch, flen) = True, fo; continue
        s = cleaned.strip()
        if (hm := _HEADING_RE.match(s)):
            level, key = len(hm.group(1)), hm.group(2).strip().lower()
            while stack and stack[-1][0] >= level: _flush_section(sections, stack.pop())
            stack.append((level, key, []))
        elif (bm := _BOLD_KEY_RE.match(s)):
            while stack: _flush_section(sections, stack.pop())
            sections[bm.group(1).strip().lower()] = bm.group(2).strip()
        elif not stack and (em := _ELI5_PREFIX_RE.match(s)) and eli5_inline is None:
            eli5_inline = em.group(1).strip()
        else:
            for _, _, buf in stack: buf.append(cleaned)
    while stack: _flush_section(sections, stack.pop())
    return sections, eli5_inline

def _is_missing_or_default(val, defaults):
    nv = " ".join((val or "").split()).strip()
    return not nv or any(nv == _norm_txt(d) for d in defaults if _norm_txt(d))


def _validate_fields(body, fields, allow_prefix=False):
    sections, eli5_inline = _extract_sections(body)
    missing = []
    eli5_val = next((v for k, v in sections.items() if re.match(r"^eli5\b", k)), None)
    if eli5_val is None and allow_prefix: eli5_val = eli5_inline
    eli5_defs = [d for f in fields if re.match(r"^eli5\b", f.label.strip(), re.I) for d in f.defaults]
    if _is_missing_or_default(eli5_val, eli5_defs): missing.append("ELI5")
    for f in fields:
        if not f.required or re.match(r"^eli5\b", f.label.strip(), re.I): continue
        lbl = f.label.strip()
        val = next((v for k, v in sections.items() if k == lbl.lower() or k.startswith(lbl.lower() + " ")), None)
        if _is_missing_or_default(val, f.defaults): missing.append(lbl)
    return missing


def _validate_template_sections(call, raw_templates, cfg=None):
    if call.error: return call.error
    if not _norm_txt(call.body):
        return "issue body is missing or empty; every issue requires ## ELI5 and any required template sections."
    templates, blank_ok = load_parsed_templates(raw_templates)
    exempt, label_map, default_tmpl = _read_guard_cfg(cfg)
    low_labels = [lbl.strip().lower() for lbl in call.labels]
    allow_prefix = any(lbl in ("tracker", "wayfinder:map") for lbl in low_labels)
    is_exempt = any(lbl in exempt for lbl in low_labels)
    if is_exempt or not templates:
        missing = _validate_fields(call.body, [], allow_prefix)
        return f"missing or empty required section(s): {', '.join(missing)}" if missing else None
    selected = (_find_template(templates, call.template) if call.template else None)
    selected = selected or next((_find_template(templates, label_map[l]) for l in low_labels if l in label_map), None)
    selected = selected or next((t for t in templates if any(l in [x.lower() for x in t.labels] for l in low_labels)), None)
    if selected is None and call.title:
        selected = next((t for t in templates if t.title_prefix and call.title.startswith(t.title_prefix)), None)
    if selected is None and default_tmpl: selected = _find_template(templates, default_tmpl)
    if selected is None and len(templates) == 1: selected = templates[0]
    if selected is not None:
        missing = _validate_fields(call.body, selected.fields, allow_prefix)
        return f"template {selected.filename}: missing or untouched required section(s): {', '.join(missing)}" if missing else None
    if not blank_ok:
        unlabeled = [t for t in templates if not t.labels]
        if len(unlabeled) == 1:
            missing = _validate_fields(call.body, unlabeled[0].fields, allow_prefix)
            return f"template {unlabeled[0].filename}: missing or untouched required section(s): {', '.join(missing)}" if missing else None
        if any(not _validate_fields(call.body, t.fields, allow_prefix) for t in templates): return None
        return f"blank_issues_enabled is false; body must satisfy one of: {', '.join(t.filename for t in templates)}"
    sections, _ = _extract_sections(call.body)
    matches = [t for t in templates if any(
        f.label.strip().lower() in sections for f in t.fields if not re.match(r"^eli5\b", f.label.strip(), re.I))]
    if len(matches) == 1:
        missing = _validate_fields(call.body, matches[0].fields, allow_prefix)
        return f"template {matches[0].filename}: missing or untouched required section(s): {', '.join(missing)}" if missing else None
    common = None
    for t in templates:
        req = {f.label.strip().lower() for f in t.fields if f.required}
        common = req if common is None else (common & req)
    missing = _validate_fields(call.body, [TemplateField(l, True) for l in sorted(common or ())], allow_prefix)
    return f"missing or empty required section(s): {', '.join(missing)}" if missing else None


def validate_issue(call, raw_templates, cfg=None):
    """Return None on pass, or an actionable error string on violation."""
    err = _validate_template_sections(call, raw_templates, cfg)
    if err:
        return err
    return issue_atomicity.validate_atomicity(call, cfg)
