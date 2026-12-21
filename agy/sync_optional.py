#!/usr/bin/env python3
"""Optional user-local file handling for agy global sync.

Allows fresh secondary hosts to skip absent optional hooks and rule sources
with visible warnings, while failing closed (ValidationError -> exit 3) when
an already-installed guard disappears, a drop entry is stale, or generated
agy rules still carry a yw-sync:source block for an absent source.
"""
import re

import rules as rules_mod
from sync_state import ValidationError, expand_path

ENGLISH_ONLY_SKIP_WARNING = "WARNING: optional english_only guard absent, skipped"
_SOURCE_MARKER_RE = re.compile(r"<!-- yw-sync:source=(.+?) -->")


def parse_english_only_spec(raw_val):
    """Return (Path | None, is_optional) from a paths.english_only config value."""
    if not raw_val:
        return None, False
    if isinstance(raw_val, dict):
        path_str = raw_val.get("path")
        opt = bool(raw_val.get("optional_when_uninstalled") or raw_val.get("optional"))
        return (expand_path(path_str) if path_str else None), opt
    return expand_path(raw_val), False


def resolve_english_only(conf, resolved_path, cur_plugin_paths, profile="dev-loop"):
    """Validate or optionally skip paths.english_only.

    Returns (Path | None, warning_message | None). Raises ValidationError if
    required or already recorded as non-null in installed paths.json.
    """
    if profile == "core-bot" or resolved_path is None:
        return None, None
    if resolved_path.is_file():
        return resolved_path, None

    raw_val = (conf.get("paths") or {}).get("english_only")
    _, is_optional = parse_english_only_spec(raw_val)
    installed_eng = (cur_plugin_paths or {}).get("english_only")
    if is_optional and not installed_eng:
        return None, ENGLISH_ONLY_SKIP_WARNING
    raise ValidationError(f"configured english_only guard does not exist: {resolved_path}")


def _find_absent_source_markers(rules_dir, absent_sources):
    """Return sorted absent source specs still present as yw-sync:source markers."""
    if not absent_sources or not rules_dir.is_dir():
        return []
    absent_set = set(absent_sources)
    found = set()
    for rf in sorted(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
        try:
            text = rf.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in _SOURCE_MARKER_RE.finditer(text):
            src_key = match.group(1).strip()
            if src_key in absent_set:
                found.add(src_key)
    return sorted(found)


def filter_rules_conf_optional(conf, profile="dev-loop"):
    """Filter absent optional rule sources and their owned drops after safety checks.

    Returns a filtered conf copy (or None when all optional sources are absent).
    Raises ValidationError when:
    - a non-optional rule source is missing,
    - an absent optional source still has a yw-sync:source marker in rules_dir, or
    - a drop entry is unowned or belongs to a present source when no sources exist.
    """
    rules_cfg = conf.get("rules") or {}
    sources = list(rules_cfg.get("sources") or [])
    optional_set = (
        set(sources)
        if profile == "core-bot"
        else set(rules_cfg.get("optional_sources") or [])
    )

    existing = [s for s in sources if expand_path(s).is_file()]
    absent = [s for s in sources if not expand_path(s).is_file()]

    for src in absent:
        if src not in optional_set:
            raise ValidationError(f"missing rule source file: {expand_path(src)}")

    if absent:
        rules_dir = expand_path(rules_cfg["rules_dir"])
        marked = _find_absent_source_markers(rules_dir, absent)
        if marked:
            raise ValidationError(
                f"optional rule source(s) absent on disk ({', '.join(marked)}), "
                f"but {rules_dir} still contains yw-sync:source marker(s); "
                f"restore the missing source file(s) or remove the stale "
                f"generated block(s) in {rules_dir / (rules_mod.PREFIX + '*.md')} explicitly"
            )

    absent_set = set(absent)
    drop_sources = dict(rules_cfg.get("drop_sources") or {})
    drops = list(rules_cfg.get("drop") or [])

    if not existing:
        if profile != "core-bot":
            unowned_or_present = [d for d in drops if drop_sources.get(d) not in absent_set]
            if unowned_or_present:
                raise ValidationError(
                    f"drop entries match no source line, update harness.json: {sorted(unowned_or_present)}"
                )
        return None

    texts = [expand_path(s).read_text(encoding="utf-8") for s in existing]
    matched_drops = {
        d for d in drops
        if any(any(line.startswith(d) for line in txt.splitlines()) for txt in texts)
    }
    if profile == "core-bot":
        kept_drops = [d for d in drops if d in matched_drops]
    else:
        kept_drops = [
            d for d in drops
            if d in matched_drops or drop_sources.get(d) not in absent_set
        ]

    return dict(conf, rules=dict(rules_cfg, sources=existing, drop=kept_drops))
