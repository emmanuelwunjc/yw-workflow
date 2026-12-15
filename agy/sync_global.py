#!/usr/bin/env python3
"""Scope 1 (global) bidirectional cc <-> agy sync: rules, skills, plugin, MCP, settings."""
import json
import os
import re
import shlex
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

import rules as rules_mod
from sync_state import (
    HERE,
    REPO_ROOT,
    ValidationError,
    backup_once,
    classify_3way,
    dump_json,
    expand_path,
    load_json_strict,
    make_unit,
    put_file,
    sha256_json,
    sha256_text,
    stat_record,
    validate_safe_name,
)

_PY = shlex.quote(sys.executable)
PLUGIN_HOOK_SPEC = {
    "SessionStart": [
        {"type": "command", "command": f"{_PY} ./hook.py session-start", "timeout": 15}
    ],
    "PreInvocation": [
        {"type": "command", "command": f"{_PY} ./hook.py pre-invocation", "timeout": 30}
    ],
    "PostInvocation": [
        {"type": "command", "command": f"{_PY} ./hook.py post-invocation", "timeout": 30}
    ],
    "PreToolUse": [
        {
            "matcher": "*",
            "hooks": [
                {"type": "command", "command": f"{_PY} ./hook.py pre", "timeout": 60}
            ],
        }
    ],
    "PostToolUse": [
        {
            "matcher": "*",
            "hooks": [
                {"type": "command", "command": f"{_PY} ./hook.py post", "timeout": 30}
            ],
        }
    ],
    "Stop": [
        {"type": "command", "command": f"{_PY} ./hook.py stop", "timeout": 30}
    ],
}

MANAGED_PLUGIN_HOOK_KEY = "yw-guards"
PORTABLE_CLAUDE_HOOKS = {
    "english-only.py",
    "no-ai-attribution.py",
    "git-safety-guard.sh",
    "branch-name-guard.py",
    "no-email-send.py",
    "require-code-review.py",
    "slack-language.py",
    "github-pause.py",
    "zsh-trap-guard.py",
    "tmp-body-guard.py",
    "issue-template-guard.py",
    "issue_cmd_parser.py", "issue_template_lookup.py",
    "issue_template_validate.py", "issue_atomicity.py",
    "gh_shell_lib.py",
    "pr-template-guard.py",
    "pr_cmd_parser.py",
    "pr_template_lookup.py",
    "pr_template_validate.py",
    "model-rule.py",
    "module-size.py",
    "pii-env-guard.py", "light-mode-only.py", "loop1-plan-guard.py",
    "claude-md-guard.py", "memory-write-guard.py", "bot-needs-you-guard.py", "bot-relay-sync-guard.py",
    "orca-final-language.py",
    "issue-first-guard.py",
    "handoff-freshness.py",
    "unpushed-branches.py",
    "ste-guard.py",
    "agy-repo-bridge.py",
    "context-handoff.py",
    "bot-handover.py",
    "bot-delegation-guard.py",
    "bot_delegation_rules.py",
    "bot_delegation_shell.py",
}
CLAUDE_ONLY_HOOKS = {
    "usage-wind-down.py",
    "plugin-lag.py",
    "session-end.sh",
    "chrome-headless-sweep.sh",
    "commit-left-behind.py",
    "synthweave-session-record.py",
}
PROFILES = ("core-bot", "dev-loop")
DEFAULT_CORE_BOT_SKILLS = (
    "orca-bot",
    "needs-you",
    "eli5",
    "need-me",
    "handoff",
    "grill",
)
CORE_BOT_HANDRAIL_RULES = {
    "no_email_send": True,
    "pii_env_guard": True,
    "model_rule": True,
    "context_handoff": True,
    "bot_handover": True,
    "bot_delegation_guard": True, "memory_write_guard": True, "bot_needs_you_guard": True, "bot_relay_sync_guard": True,
    "branch_name_guard": True, "light_mode_only": True, "loop1_plan_guard": True,
    "em_dash": False,
    "negation": False,
    "git_safety": False,
    "require_review": False,
    "ai_attribution": False,
    "zsh_traps": False,
    "issue_first_guard": False,
    "pr_template_guard": False,
    "handoff_freshness": False,
    "handoff_shape": False,
    "ste_guard": False,
    "english_only": False,
    "slack_language": False,
    "module_size": False,
}


def valid_skill_frontmatter(skill_md):
    """True when SKILL.md starts with YAML frontmatter declaring name and description."""
    try:
        text = skill_md.read_text(encoding="utf-8").replace("\r\n", "\n")
    except OSError:
        return False
    if not text.startswith("---\n"):
        return False
    end = text.find("\n---", 4)
    if end == -1:
        return False
    front = text[4:end]
    keys = {}
    for line in front.splitlines():
        if ":" not in line or line.startswith((" ", "\t", "#")):
            continue
        k, _, v = line.partition(":")
        keys[k.strip()] = v.strip()
    return bool(keys.get("name")) and bool(keys.get("description"))


def _resolve_conf_paths(conf, config_path=None, profile="dev-loop"):
    raw = conf.get("paths") or {}
    eng_raw = raw.get("english_only")
    english_only = None if profile == "core-bot" else (expand_path(eng_raw) if eng_raw else None)
    resolved = {
        "hooks": expand_path(raw.get("hooks") or "${REPO_ROOT}/hooks"),
        "claude_hooks_dir": expand_path(raw.get("claude_hooks_dir") or "~/.claude/hooks"),
        "english_only": english_only,
        "state": expand_path(raw.get("state") or "~/.gemini/yw-harness-state"),
        "sync_script": expand_path(raw.get("sync_script") or "${REPO_ROOT}/agy/sync.py"),
    }
    if config_path:
        resolved["config_path"] = Path(config_path).resolve()
    return resolved


def _disabled_claude_skills(claude_settings):
    disabled = set()
    overrides = (claude_settings or {}).get("skillOverrides") or {}
    for name, val in overrides.items():
        if val in ("off", False):
            disabled.add(name)
        elif isinstance(val, dict) and (val.get("enabled") is False or val.get("state") == "off"):
            disabled.add(name)
    return disabled


def _discover_managed_skills(
    conf,
    claude_settings,
    installed_plugins,
    profile="dev-loop",
    selected_skills=None,
):
    """Build desired managed skill entries list (absolute paths, validated) and warnings."""
    if selected_skills is not None:
        for sname in selected_skills:
            validate_safe_name(sname, kind="skill")
    skills_cfg = conf.get("skills") or {}
    entries_by_path = {}
    warnings = []
    raw_agy_dirs = list(skills_cfg.get("agy_skills_dirs") or [])
    for default_dir in ("~/.gemini/config/skills", "~/.agents/skills"):
        if default_dir not in raw_agy_dirs:
            raw_agy_dirs.append(default_dir)
    native_agy_dirs = []
    for raw_dir in raw_agy_dirs:
        p = expand_path(raw_dir)
        if p.exists():
            try:
                native_agy_dirs.append(p.resolve())
            except OSError:
                pass

    def register(path_obj, include_only=None, exclude=None):
        key = str(path_obj.resolve())
        entry = {"path": key}
        if include_only is not None:
            entry["include_only"] = sorted(set(include_only))
        if exclude:
            entry["exclude"] = sorted(set(exclude))
        entries_by_path[key] = entry

    # 1. Valid skills in yw-workflow/skills (all or filtered by --skills / profile).
    repo_dir_raw = skills_cfg.get("auto_discover_repo")
    if repo_dir_raw:
        repo_dir = expand_path(repo_dir_raw)
        if not repo_dir.is_dir():
            raise ValidationError(f"configured repo skills dir does not exist: {repo_dir}")
        if selected_skills is not None:
            chosen = []
            for sname in selected_skills:
                skill_md = repo_dir / sname / "SKILL.md"
                if skill_md.is_file():
                    if valid_skill_frontmatter(skill_md):
                        chosen.append(sname)
                    else:
                        warnings.append(f"invalid frontmatter in {skill_md}")
                else:
                    warnings.append(f"starter skill not found on disk: {sname} (skipped)")
            if chosen:
                register(repo_dir, include_only=chosen)
        else:
            valid = []
            for child in sorted(repo_dir.iterdir()):
                skill_md = child / "SKILL.md"
                if child.is_dir() and skill_md.is_file():
                    if valid_skill_frontmatter(skill_md):
                        valid.append(child.name)
                    else:
                        warnings.append(f"invalid frontmatter in {skill_md}")
            if valid:
                register(repo_dir)

    # 2. Active top-level ~/.claude/skills (honoring skillOverrides: "off"); skipped in core-bot.
    claude_dir_raw = None if profile == "core-bot" else skills_cfg.get("auto_discover_claude")
    if claude_dir_raw:
        claude_dir = expand_path(claude_dir_raw)
        if claude_dir.is_dir():
            disabled = _disabled_claude_skills(claude_settings)
            active = []
            for child in sorted(claude_dir.iterdir()):
                if child.name.startswith(".") or child.name in disabled:
                    continue
                if child.is_symlink() and not child.exists():
                    warnings.append(f"broken symlink in claude skills: {child}")
                    continue
                skill_md = child / "SKILL.md"
                if not (child.is_dir() and skill_md.is_file()):
                    continue
                if native_agy_dirs and child.is_symlink():
                    try:
                        resolved_child = child.resolve()
                        if any(resolved_child.is_relative_to(d) for d in native_agy_dirs):
                            continue  # agy auto-discovers native agy skill dirs
                    except OSError:
                        pass
                if valid_skill_frontmatter(skill_md):
                    active.append(child.name)
                else:
                    warnings.append(f"invalid frontmatter in {skill_md}")
            if active:
                register(claude_dir, include_only=active)

    # 3. Curated enabled Claude plugins (resolved dynamically from installed_plugins.json); skipped in core-bot.
    plugin_includes = {} if profile == "core-bot" else (skills_cfg.get("plugin_skill_includes") or {})
    enabled_plugins = (claude_settings or {}).get("enabledPlugins") or {}
    plugins_map = (installed_plugins or {}).get("plugins") or {}
    for full_key, is_on in sorted(enabled_plugins.items()):
        if not is_on:
            continue
        short_name = full_key.split("@", 1)[0]
        specs = plugin_includes.get(short_name) or plugin_includes.get(full_key)
        if not specs:
            continue
        records = plugins_map.get(full_key) or []
        install_path = None
        for rec in reversed(records):
            cand = Path(rec.get("installPath") or "").expanduser()
            if cand.is_dir():
                install_path = cand
                break
        if install_path is None:
            continue
        for spec in specs:
            subpath = spec.get("subpath", "")
            target = (install_path / subpath) if subpath else install_path
            if not target.is_dir():
                continue
            inc = spec.get("include_only")
            if inc is not None:
                existing_inc = [
                    n for n in inc
                    if (target / n / "SKILL.md").is_file()
                    and valid_skill_frontmatter(target / n / "SKILL.md")
                ]
                if existing_inc:
                    register(target, include_only=existing_inc)
            else:
                has_any = any(
                    (c / "SKILL.md").is_file() and valid_skill_frontmatter(c / "SKILL.md")
                    for c in target.iterdir()
                    if c.is_dir()
                )
                if has_any:
                    register(target)

    # 4. Explicit entries in harness.json (validated to exist before any write).
    for raw_entry in skills_cfg.get("entries") or []:
        p = expand_path(raw_entry["path"])
        if not p.is_dir():
            raise ValidationError(f"configured skill path does not exist: {p}")
        inc = raw_entry.get("include_only")
        if inc:
            for sname in inc:
                if not (p / sname / "SKILL.md").is_file():
                    raise ValidationError(
                        f"configured skill {sname!r} missing SKILL.md under {p}"
                    )
        register(p, include_only=inc, exclude=raw_entry.get("exclude"))

    return list(entries_by_path.values()), warnings


def _normalize_mcp_server(name, cfg, side):
    """Normalize one MCP server into (canonical_dict | None, warning | None)."""
    if not isinstance(cfg, dict):
        return None, f"MCP server {name!r} on {side} is not a JSON object"
    srv_type = str(cfg.get("type") or "").lower()
    if srv_type == "sse":
        return None, (
            f"MCP server {name!r} uses legacy SSE transport; agy supports Streamable HTTP "
            "or stdio (wrap with `mcp-remote` if needed)"
        )
    if cfg.get("command"):
        canon = {"type": "stdio", "command": str(cfg["command"])}
        if cfg.get("args"):
            canon["args"] = [str(a) for a in cfg["args"]]
        if cfg.get("env"):
            canon["env"] = {str(k): str(v) for k, v in cfg["env"].items()}
        if cfg.get("cwd"):
            canon["cwd"] = str(Path(str(cfg["cwd"])).expanduser())
        return canon, None
    url = cfg.get("url") or cfg.get("serverUrl")
    if url:
        canon = {"type": "http", "url": str(url)}
        if cfg.get("headers"):
            canon["headers"] = {str(k): str(v) for k, v in cfg["headers"].items()}
        return canon, None
    return None, f"MCP server {name!r} on {side} has neither command nor url"


def _canon_to_agy_mcp(canon):
    if canon["type"] == "stdio":
        out = {"command": canon["command"]}
        if canon.get("args"):
            out["args"] = list(canon["args"])
        if canon.get("env"):
            out["env"] = dict(canon["env"])
        if canon.get("cwd"):
            out["cwd"] = canon["cwd"]
        return out
    out = {"url": canon["url"]}
    if canon.get("headers"):
        out["headers"] = dict(canon["headers"])
    return out


def _canon_to_cc_mcp(canon):
    out = dict(canon)
    return out


def _mcp_safe_summary(canon):
    """Non-secret structural summary for reports (env/header key names only)."""
    if not canon:
        return "absent"
    parts = [f"type={canon['type']}"]
    if canon.get("env"):
        parts.append(f"env_keys={sorted(canon['env'].keys())}")
    if canon.get("headers"):
        parts.append(f"header_keys={sorted(canon['headers'].keys())}")
    return ", ".join(parts)


def _audit_unmapped_claude_hooks(claude_settings, repo_hooks_json):
    """Return list of active Claude hook scripts not mapped in yw-harness or known Claude-only."""
    known = PORTABLE_CLAUDE_HOOKS | CLAUDE_ONLY_HOOKS
    unmapped = []
    for source_label, doc in (
        ("~/.claude/settings.json", claude_settings),
        ("hooks/hooks.json", repo_hooks_json),
    ):
        if not doc:
            continue
        hooks_map = doc.get("hooks") or {}
        for event, groups in hooks_map.items():
            for group in groups or []:
                for h in group.get("hooks") or []:
                    cmd = str(h.get("command") or "").strip()
                    if not cmd:
                        continue
                    tokens = cmd.replace("${CLAUDE_PLUGIN_ROOT}/", "").split()
                    script = next(
                        (
                            Path(t).name
                            for t in tokens
                            if t.endswith((".py", ".sh"))
                        ),
                        None,
                    )
                    if script and script not in known:
                        unmapped.append(f"{source_label}:{event}:{script}")
    return sorted(set(unmapped))


def _build_rules_agy_to_cc_op(existing_rule_files, conf, cc_rules_snapshot, rules_dir):
    """Reassemble agy rule chunks and pre-validate re-generation before any write."""
    restored = rules_mod.reassemble(list(existing_rule_files.items()), conf)
    if restored is None:
        return None
    try:
        resplit_chunks = rules_mod.generate(conf, anchored=True, source_overrides=restored)
    except SystemExit as err:
        raise ValidationError(f"cannot re-generate rules from agy edits: {err}") from err
    resplit_map = {
        f"{rules_mod.PREFIX}{i:02d}.md": txt
        for i, txt in enumerate(resplit_chunks, 1)
    }
    resplit_cc_snap = dict(cc_rules_snapshot, sources=dict(restored))
    return {
        "kind": "rules_agy_to_cc",
        "rules_dir": rules_dir,
        "restored": restored,
        "gen_map": resplit_map,
        "cc_hash": sha256_json(resplit_cc_snap),
        "agy_hash": sha256_json(resplit_map),
    }


def _load_tools_models():
    """Import tools/yw_models.py, tools/yw_models_sync.py, and tools/yw_models_cli.py."""
    tools_dir = REPO_ROOT / "tools"
    ym_path = tools_dir / "yw_models.py"
    ys_path = tools_dir / "yw_models_sync.py"
    yc_path = tools_dir / "yw_models_cli.py"
    if not (ym_path.is_file() and ys_path.is_file()):
        return None, None, None
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import yw_models
    import yw_models_sync
    yw_models_cli = None
    if yc_path.is_file():
        import yw_models_cli
    return yw_models, yw_models_sync, yw_models_cli


def _load_handrail_config():
    """Import hooks/handrail_config.py so TOML fallback is shared with hooks."""
    hooks_dir = REPO_ROOT / "hooks"
    if str(hooks_dir) not in sys.path:
        sys.path.insert(0, str(hooks_dir))
    import handrail_config
    return handrail_config


def _split_toml_code_comment(line, depth=0, triple=None):
    """Split a TOML line into (code, comment, next_depth, next_triple) outside quotes."""
    i = 0
    n = len(line)
    in_quote = triple
    escaped = False
    while i < n:
        ch = line[i]
        if in_quote in ('"""', "'''"):
            if line.startswith(in_quote, i) and not escaped:
                qch = in_quote[0]
                run = 3
                while i + run < n and line[i + run] == qch and run < 5:
                    run += 1
                in_quote = None
                i += run
                continue
            escaped = (ch == "\\" and in_quote == '"""' and not escaped)
            i += 1
            continue
        if in_quote == '"':
            if ch == "\\" and not escaped:
                escaped = True
            elif ch == '"' and not escaped:
                in_quote = None
            else:
                escaped = False
            i += 1
            continue
        if in_quote == "'":
            if ch == "'":
                in_quote = None
            i += 1
            continue
        if line.startswith('"""', i) or line.startswith("'''", i):
            in_quote = line[i:i + 3]
            i += 3
            continue
        if ch in ('"', "'"):
            in_quote = ch
            escaped = False
            i += 1
            continue
        if ch == "#":
            return line[:i], line[i:], depth, None
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    next_triple = in_quote if in_quote in ('"""', "'''") else None
    if in_quote in ('"', "'"):
        raise ValidationError("malformed TOML: unterminated string")
    return line, "", depth, next_triple


def _parse_handrail_rules(text, path):
    """Parse [rules] dict from TOML text using shared handrail_config parser."""
    hc = _load_handrail_config()
    try:
        parsed = hc.parse_toml(
            text,
            use_tomllib=(tomllib is not None and hc.tomllib is not None),
        )
    except Exception as err:
        raise ValidationError(f"malformed TOML in {path}: {type(err).__name__}") from err
    if not isinstance(parsed, dict):
        raise ValidationError(f"expected TOML table in {path}")
    rules = parsed.get("rules") or {}
    if not isinstance(rules, dict):
        raise ValidationError(f"expected [rules] table in {path}")
    return dict(rules)


def _merge_handrail_toml(existing_text, desired_rules):
    """Update [rules] keys in ~/.handrail.toml without disturbing other sections or comments."""
    if not existing_text or not existing_text.strip():
        lines = ["[rules]"]
        for k, v in desired_rules.items():
            lines.append(f"{k} = {'true' if v else 'false'}")
        return "\n".join(lines) + "\n"

    orig_lines = existing_text.splitlines(keepends=True)
    out = []
    in_rules = False
    saw_rules = False
    seen = set()
    insert_at = None
    depth = 0
    triple = None

    def _flush_missing():
        nonlocal insert_at
        missing_lines = [
            f"{k} = {'true' if v else 'false'}\n"
            for k, v in desired_rules.items()
            if k not in seen
        ]
        if missing_lines and insert_at is not None:
            out[insert_at:insert_at] = missing_lines
            insert_at += len(missing_lines)

    for raw_line in orig_lines:
        ending = "\n" if raw_line.endswith("\n") else ""
        stripped = raw_line.rstrip("\r\n")
        prev_depth, prev_triple = depth, triple
        code, comment, depth, triple = _split_toml_code_comment(stripped, depth, triple)
        trimmed = code.strip()
        if prev_depth == 0 and prev_triple is None and depth == 0 and triple is None and trimmed.startswith("["):
            if trimmed.startswith("[["):
                sec_name = None
            else:
                sec_match = re.fullmatch(r"\[([^\[\]]+)\]", trimmed)
                sec_name = sec_match.group(1).strip().strip("\"'") if sec_match else None
            if in_rules and sec_name != "rules":
                _flush_missing()
            in_rules = (sec_name == "rules")
            if in_rules:
                saw_rules = True
                out.append(raw_line if ending else raw_line + "\n")
                insert_at = len(out)
                continue
        if in_rules and prev_depth == 0 and prev_triple is None and depth == 0 and triple is None and "=" in trimmed:
            k_raw, _, _ = code.partition("=")
            key = k_raw.strip().strip("\"'")
            if key in desired_rules:
                seen.add(key)
                indent = stripped[:len(stripped) - len(stripped.lstrip(" \t"))]
                val_str = "true" if desired_rules[key] else "false"
                tail = (" " + comment) if comment else ""
                out.append(f"{indent}{key} = {val_str}{tail}\n")
                insert_at = len(out)
                continue
            if trimmed:
                out.append(raw_line if ending else raw_line + "\n")
                insert_at = len(out)
                continue
        out.append(raw_line if ending else raw_line + "\n")
        if in_rules and trimmed:
            insert_at = len(out)

    if in_rules:
        _flush_missing()
    elif not saw_rules:
        if out and out[-1].strip():
            out.append("\n")
        out.append("[rules]\n")
        for k, v in desired_rules.items():
            out.append(f"{k} = {'true' if v else 'false'}\n")
    return "".join(out)


def _filter_rules_conf(conf):
    """Filter conf['rules'] to existing Claude rule sources and matching drop entries."""
    rules_cfg = conf.get("rules") or {}
    sources = list(rules_cfg.get("sources") or [])
    existing = [s for s in sources if expand_path(s).is_file()]
    if not existing:
        return None
    texts = [expand_path(s).read_text(encoding="utf-8") for s in existing]
    drops = [
        d for d in (rules_cfg.get("drop") or [])
        if any(any(line.startswith(d) for line in txt.splitlines()) for txt in texts)
    ]
    return dict(conf, rules=dict(rules_cfg, sources=existing, drop=drops))


def plan_global(
    conf,
    state,
    resolve="abort",
    config_path=None,
    profile="dev-loop",
    preset_name=None,
    selected_skills=None,
):
    """Validate all global inputs and build a zero-write sync plan."""
    if profile not in PROFILES:
        raise ValidationError(f"unknown profile: {profile}")
    p = _resolve_conf_paths(conf, config_path=config_path, profile=profile)

    # Pre-validate required paths BEFORE any write.
    if not p["hooks"].is_dir():
        raise ValidationError(f"configured hooks directory does not exist: {p['hooks']}")
    for req in ("no-ai-attribution.py", "git-safety-guard.sh", "claude-md-guard.py"):
        if not (p["hooks"] / req).is_file():
            raise ValidationError(f"required hook missing under {p['hooks']}: {req}")
    if p["english_only"] is not None and not p["english_only"].is_file():
        raise ValidationError(f"configured english_only guard does not exist: {p['english_only']}")

    # Pre-validate model catalog & preset when requested (or core-bot default).
    yw_models, yw_models_sync, yw_models_cli = _load_tools_models()
    want_preset = preset_name
    catalog = None
    yw_models_file = expand_path(conf.get("yw_models_file") or "~/.yw-models.json")
    cur_yw_models = load_json_strict(yw_models_file, allow_empty=False)
    if yw_models is not None:
        try:
            catalog = yw_models.load_catalog()
        except Exception as err:
            if want_preset is not None or profile == "core-bot":
                raise ValidationError(f"cannot load tools/models.json: {err}") from err
            catalog = None
    if want_preset is None and profile == "core-bot" and catalog is not None:
        want_preset = "agy-3tier" if "agy-3tier" in catalog["presets"] else catalog["default_preset"]
    if want_preset is not None:
        if catalog is None:
            raise ValidationError("tools/models.json unavailable for --preset")
        if want_preset not in catalog["presets"]:
            raise ValidationError(
                f"unknown preset: {want_preset} (available: {', '.join(sorted(catalog['presets']))})"
            )

    # Pre-validate all target & source JSON/TOML files BEFORE any write.
    skills_file = expand_path(conf["skills_file"])
    settings_file = expand_path(conf["settings_file"])
    plugin_dir = expand_path(conf["plugin_dir"])
    mcp_cfg = conf.get("mcp") or {}
    cc_mcp_file = expand_path(mcp_cfg.get("claude_file") or "~/.claude.json")
    agy_mcp_file = expand_path(mcp_cfg.get("agy_file") or "~/.gemini/config/mcp_config.json")
    skills_cfg = conf.get("skills") or {}
    cc_settings_file = expand_path(skills_cfg.get("claude_settings") or "~/.claude/settings.json")
    cc_plugins_file = expand_path(
        skills_cfg.get("claude_installed_plugins") or "~/.claude/plugins/installed_plugins.json"
    )
    handrail_file = expand_path(conf.get("handrail_file") or "~/.handrail.toml")

    cur_skills = load_json_strict(skills_file, allow_empty=True)
    cur_settings = load_json_strict(settings_file, allow_empty=False)
    cur_plugin_hooks = load_json_strict(plugin_dir / "hooks.json", allow_empty=True)
    cur_plugin_paths = load_json_strict(plugin_dir / "paths.json", allow_empty=True)
    cur_plugin_meta = load_json_strict(plugin_dir / "plugin.json", allow_empty=True)
    cur_cc_json = None if profile == "core-bot" else load_json_strict(cc_mcp_file, allow_empty=True)
    cur_agy_mcp = load_json_strict(agy_mcp_file, allow_empty=True)
    cc_settings = None if profile == "core-bot" else load_json_strict(cc_settings_file, allow_empty=True)
    cc_plugins = None if profile == "core-bot" else load_json_strict(cc_plugins_file, allow_empty=True)
    repo_hooks_json = load_json_strict(p["hooks"] / "hooks.json", allow_empty=True)

    cur_handrail_text = None
    cur_handrail_rules = {}
    if profile == "core-bot" and handrail_file.exists():
        try:
            cur_handrail_text = handrail_file.read_text(encoding="utf-8")
        except OSError as err:
            raise ValidationError(f"cannot read {handrail_file}: {err}") from err
        cur_handrail_rules = _parse_handrail_rules(cur_handrail_text, handrail_file)

    # Validate rules generation (sources exist, drop entries match, byte cap fits).
    rules_conf = _filter_rules_conf(conf) if profile == "core-bot" else conf
    gen_chunks = None
    if rules_conf is not None:
        try:
            gen_chunks = rules_mod.generate(rules_conf, anchored=True)
        except SystemExit as err:
            raise ValidationError(str(err)) from err

    # Validate skills discovery + explicit paths.
    managed_skills, skill_warnings = _discover_managed_skills(
        conf, cc_settings, cc_plugins, profile=profile, selected_skills=selected_skills
    )

    units_state = state.get("units") or {}
    plan = {
        "scope": "global",
        "units": [],
        "ops": [],
        "state_updates": {},
        "watched": set(),
        "conflicting_watched": set(),
        "bot_steps": [],
    }

    # --- Unit 1: global:rules ---
    rules_dir = expand_path(conf["rules"]["rules_dir"])
    if rules_conf is None:
        plan["units"].append(make_unit("global", "rules", "skipped", "no Claude rule sources present; skipped"))
    else:
        gen_map = {f"{rules_mod.PREFIX}{i:02d}.md": txt for i, txt in enumerate(gen_chunks, 1)}
        existing_rule_files = {}
        if rules_dir.is_dir():
            for rf in sorted(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
                existing_rule_files[rf.name] = rf.read_text(encoding="utf-8")

        cc_rules_snapshot = {
            "sources": {s: expand_path(s).read_text(encoding="utf-8") for s in rules_conf["rules"]["sources"]},
            "preamble": (
                (HERE / rules_conf["rules"]["preamble"]).read_text(encoding="utf-8")
                if not Path(rules_conf["rules"]["preamble"]).is_absolute()
                else Path(rules_conf["rules"]["preamble"]).read_text(encoding="utf-8")
            ),
            "drop": rules_conf["rules"].get("drop") or [],
            "replace": rules_conf["rules"].get("replace") or {},
            "max_bytes": rules_conf["rules"]["max_bytes"],
        }
        cc_rules_hash = sha256_json(cc_rules_snapshot)
        agy_rules_hash = sha256_json(existing_rule_files) if existing_rule_files else None
        gen_rules_hash = sha256_json(gen_map)
        base_rules = units_state.get("global:rules") or {}
        cls_rules = classify_3way(
            cc_rules_hash,
            agy_rules_hash,
            base_rules.get("cc_hash"),
            base_rules.get("agy_hash"),
            semantic_equal=(existing_rule_files == gen_map),
        )
        if profile == "core-bot" and cls_rules == "ff_agy_to_cc":
            cls_rules = "in_sync"

        def _mark_rules_conflicting():
            for src in rules_conf["rules"]["sources"]:
                plan["conflicting_watched"].add(str(expand_path(src)))
            if rules_dir.is_dir():
                for rf in sorted(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
                    plan["conflicting_watched"].add(str(rf))

        reassemble_failed = False
        if cls_rules == "in_sync":
            plan["units"].append(make_unit("global", "rules", "in_sync", f"{len(gen_map)} chunk(s) match"))
            plan["state_updates"]["global:rules"] = {"cc_hash": cc_rules_hash, "agy_hash": gen_rules_hash}
        elif cls_rules == "ff_cc_to_agy":
            plan["units"].append(make_unit(
                "global", "rules", "drift", f"cc -> agy ({len(gen_map)} chunk(s))", direction="cc->agy"
            ))
            plan["ops"].append({
                "kind": "rules_cc_to_agy",
                "rules_dir": rules_dir,
                "gen_map": gen_map,
                "cc_hash": cc_rules_hash,
                "agy_hash": gen_rules_hash,
            })
        elif cls_rules == "ff_agy_to_cc":
            op = _build_rules_agy_to_cc_op(existing_rule_files, rules_conf, cc_rules_snapshot, rules_dir)
            if op is None:
                cls_rules = "conflict"
                reassemble_failed = True
            else:
                plan["units"].append(make_unit(
                    "global", "rules", "drift",
                    f"agy -> cc ({len(op['restored'])} source file(s))",
                    direction="agy->cc",
                ))
                plan["ops"].append(op)
        if cls_rules == "conflict":
            if resolve == "prefer-cc":
                plan["units"].append(make_unit(
                    "global", "rules", "drift",
                    "conflict resolved via prefer-cc",
                    direction="cc->agy",
                ))
                plan["ops"].append({
                    "kind": "rules_cc_to_agy",
                    "rules_dir": rules_dir,
                    "gen_map": gen_map,
                    "cc_hash": cc_rules_hash,
                    "agy_hash": gen_rules_hash,
                })
            elif resolve == "prefer-agy" and profile != "core-bot":
                op = _build_rules_agy_to_cc_op(existing_rule_files, rules_conf, cc_rules_snapshot, rules_dir)
                if op is None:
                    _mark_rules_conflicting()
                    plan["units"].append(make_unit(
                        "global", "rules", "conflict",
                        "cannot reverse agy rules without intact yw-sync markers and anchors; use --resolve prefer-cc",
                    ))
                else:
                    plan["units"].append(make_unit(
                        "global", "rules", "drift",
                        "conflict resolved via prefer-agy",
                        direction="agy->cc",
                    ))
                    plan["ops"].append(op)
            else:
                _mark_rules_conflicting()
                detail = (
                    "cannot reverse agy rules without intact yw-sync markers and anchors; pass --resolve prefer-cc"
                    if reassemble_failed
                    else "both Claude rule sources and agy yw-owner-*.md changed; pass --resolve prefer-cc|prefer-agy"
                )
                plan["units"].append(make_unit("global", "rules", "conflict", detail))

    # --- Unit 1b: custom non-generated rules (~/.gemini/config/rules/<name>.md <-> ~/.claude/rules/<name>.md) ---
    cc_rules_dir = expand_path(conf["rules"].get("claude_rules_dir") or "~/.claude/rules")
    custom_names = set()
    if profile != "core-bot":
        if rules_dir.is_dir():
            for f in rules_dir.glob("*.md"):
                if not f.name.startswith(rules_mod.PREFIX) and ".bak-" not in f.name:
                    custom_names.add(f.name)
        if cc_rules_dir.is_dir():
            for f in cc_rules_dir.glob("*.md"):
                if ".bak-" not in f.name:
                    custom_names.add(f.name)
    for cname in sorted(custom_names):
        cc_f = cc_rules_dir / cname
        agy_f = rules_dir / cname
        cc_txt = cc_f.read_text(encoding="utf-8") if cc_f.is_file() else None
        agy_txt = agy_f.read_text(encoding="utf-8") if agy_f.is_file() else None
        ch = sha256_text(cc_txt) if cc_txt is not None else None
        ah = sha256_text(agy_txt) if agy_txt is not None else None
        ukey = f"global:custom_rule:{cname}"
        b = units_state.get(ukey) or {}
        c = classify_3way(ch, ah, b.get("cc_hash"), b.get("agy_hash"), semantic_equal=(ch == ah))
        if c == "in_sync":
            plan["state_updates"][ukey] = {"cc_hash": ch, "agy_hash": ah}
        elif c == "ff_cc_to_agy" or (c == "conflict" and resolve == "prefer-cc"):
            plan["units"].append(make_unit("global", f"custom_rule:{cname}", "drift", "cc -> agy", direction="cc->agy"))
            plan["ops"].append({"kind": "file_copy", "unit_key": ukey, "dst": agy_f, "content": cc_txt, "hash": ch})
        elif c == "ff_agy_to_cc" or (c == "conflict" and resolve == "prefer-agy"):
            plan["units"].append(make_unit("global", f"custom_rule:{cname}", "drift", "agy -> cc", direction="agy->cc"))
            plan["ops"].append({"kind": "file_copy", "unit_key": ukey, "dst": cc_f, "content": agy_txt, "hash": ah})
        else:
            plan["units"].append(make_unit("global", f"custom_rule:{cname}", "conflict", "edited on both sides"))

    # --- Unit 2: global:skills (skills.json merge + agy->cc skill symlinks) ---
    existing_skills_doc = dict(cur_skills) if cur_skills is not None else {}
    existing_entries = list(existing_skills_doc.get("entries") or [])
    base_skills = units_state.get("global:skills") or {}
    prev_managed_paths = set(base_skills.get("managed_paths") or [])
    managed_by_path = {e["path"]: e for e in managed_skills}

    # Separate user custom entries from previously/currently managed entries.
    user_entries = []
    existing_managed = {}
    for entry in existing_entries:
        if not isinstance(entry, dict) or not entry.get("path"):
            user_entries.append(entry)
            continue
        norm = str(Path(entry["path"]).expanduser().resolve())
        if norm in managed_by_path or norm in prev_managed_paths:
            existing_managed[norm] = dict(entry, path=norm)
        else:
            user_entries.append(entry)

    merged_skills_doc = {}
    if "inherits" in existing_skills_doc:
        merged_skills_doc["inherits"] = existing_skills_doc["inherits"]
    for k, v in existing_skills_doc.items():
        if k not in ("inherits", "entries"):
            merged_skills_doc[k] = v
    merged_skills_doc["entries"] = user_entries + [managed_by_path[k] for k in sorted(managed_by_path)]

    cc_skills_hash = sha256_json(managed_by_path)
    agy_skills_hash = sha256_json(existing_managed) if cur_skills is not None else None
    same_skills = cur_skills is not None and (existing_skills_doc == merged_skills_doc)
    cls_skills = classify_3way(
        cc_skills_hash,
        agy_skills_hash,
        base_skills.get("cc_hash"),
        base_skills.get("agy_hash"),
        semantic_equal=same_skills,
    )
    # Note: if cur_skills exists with custom user entries only (existing_managed empty) and no baseline,
    # or when profile/skills initializes managed skills from no baseline, treat as clean ff_cc_to_agy.
    if cls_skills == "conflict" and not base_skills and (not existing_managed or profile == "core-bot" or selected_skills is not None):
        cls_skills = "ff_cc_to_agy"

    if cls_skills == "in_sync":
        plan["units"].append(make_unit(
            "global", "skills", "in_sync",
            f"{len(managed_skills)} managed path(s), {len(user_entries)} user entry/entries preserved",
        ))
        plan["state_updates"]["global:skills"] = {
            "cc_hash": cc_skills_hash,
            "agy_hash": cc_skills_hash,
            "managed_paths": sorted(managed_by_path),
        }
    elif cls_skills == "ff_cc_to_agy" or (cls_skills == "conflict" and resolve == "prefer-cc"):
        plan["units"].append(make_unit(
            "global", "skills", "drift",
            f"cc -> agy ({len(managed_skills)} managed path(s), preserving {len(user_entries)} user entry/entries)",
            direction="cc->agy",
        ))
        plan["ops"].append({
            "kind": "write_json",
            "path": skills_file,
            "data": merged_skills_doc,
            "unit_key": "global:skills",
            "state_val": {
                "cc_hash": cc_skills_hash,
                "agy_hash": cc_skills_hash,
                "managed_paths": sorted(managed_by_path),
            },
        })
    elif cls_skills == "ff_agy_to_cc" or (cls_skills == "conflict" and resolve == "prefer-agy"):
        plan["units"].append(make_unit(
            "global", "skills", "in_sync" if resolve == "prefer-agy" else "drift",
            "preserving manual agy edits in skills.json",
            direction="agy->cc",
        ))
        plan["state_updates"]["global:skills"] = {
            "cc_hash": cc_skills_hash,
            "agy_hash": agy_skills_hash,
            "managed_paths": sorted(set(existing_managed) | set(managed_by_path)),
        }
    else:
        plan["conflicting_watched"].update({str(skills_file), str(cc_settings_file)})
        plan["units"].append(make_unit(
            "global", "skills", "conflict",
            "managed skills.json entries edited on both sides; pass --resolve prefer-cc|prefer-agy",
        ))

    for w in skill_warnings:
        plan["units"].append(make_unit("global", "skills:warning", "warning", w))

    # --- Unit 2b: agy -> cc new skill symlinks (~/.gemini/config/skills/<name> -> ~/.claude/skills/<name>) ---
    claude_skills_dir = expand_path(skills_cfg.get("auto_discover_claude") or "~/.claude/skills")
    for agy_sdir_raw in ([] if profile == "core-bot" else (skills_cfg.get("agy_skills_dirs") or [])):
        agy_sdir = expand_path(agy_sdir_raw)
        if not agy_sdir.is_dir():
            continue
        for child in sorted(agy_sdir.iterdir()):
            skill_md = child / "SKILL.md"
            if not (child.is_dir() and skill_md.is_file() and valid_skill_frontmatter(skill_md)):
                continue
            target_link = claude_skills_dir / child.name
            if target_link.is_symlink():
                try:
                    if target_link.resolve() == child.resolve():
                        continue
                except OSError:
                    pass
                plan["units"].append(make_unit(
                    "global", f"agy_skill:{child.name}", "conflict",
                    f"{target_link} points elsewhere ({os.readlink(target_link)})",
                ))
            elif target_link.exists():
                plan["units"].append(make_unit(
                    "global", f"agy_skill:{child.name}", "conflict",
                    f"{target_link} exists as a non-symlink directory (name collision)",
                ))
            else:
                plan["units"].append(make_unit(
                    "global", f"agy_skill:{child.name}", "drift",
                    f"agy -> cc symlink {target_link} -> {child}",
                    direction="agy->cc",
                ))
                plan["ops"].append({"kind": "symlink", "link": target_link, "target": child.resolve()})

    # --- Unit 3: global:plugin (~/.gemini/config/plugins/yw-harness/) ---
    stop_cfg = conf.get("stop") or {}
    fresh_cfg = conf.get("freshness") or {}
    ctx_cfg = conf.get("context_handoff") or {}
    claude_hooks_val = (
        (str(p["claude_hooks_dir"]) if p["claude_hooks_dir"].is_dir() else None)
        if profile == "core-bot"
        else str(p["claude_hooks_dir"])
    )
    desired_paths_json = {
        "hooks": str(p["hooks"].resolve()),
        "claude_hooks_dir": claude_hooks_val,
        "english_only": str(p["english_only"].resolve()) if p["english_only"] else None,
        "state": str(p["state"]),
        "sync_script": str(p["sync_script"].resolve()),
        "default_negation": False if profile == "core-bot" else bool(stop_cfg.get("default_negation", True)),
        "enable_ste_guard": False if profile == "core-bot" else bool(stop_cfg.get("enable_ste_guard", True)),
        "auto_sync_fast_forward": bool(fresh_cfg.get("auto_sync_fast_forward", False)),
    }
    agy_win = ctx_cfg.get("antigravity_default_window")
    if isinstance(agy_win, int) and not isinstance(agy_win, bool) and agy_win > 0:
        desired_paths_json["antigravity_default_window"] = agy_win
    if p.get("config_path"):
        desired_paths_json["config_path"] = str(p["config_path"])

    desired_hooks_doc = dict(cur_plugin_hooks) if cur_plugin_hooks is not None else {}
    desired_hooks_doc[MANAGED_PLUGIN_HOOK_KEY] = PLUGIN_HOOK_SPEC
    desired_plugin_meta = {"name": plugin_dir.name}
    desired_hook_py = (HERE / "hook.py").read_text(encoding="utf-8")

    desired_plugin_bundle = {
        "plugin.json": desired_plugin_meta,
        "hooks.json:yw-guards": PLUGIN_HOOK_SPEC,
        "paths.json": desired_paths_json,
        "hook.py": desired_hook_py,
    }
    existing_hook_py = (
        (plugin_dir / "hook.py").read_text(encoding="utf-8")
        if (plugin_dir / "hook.py").is_file()
        else None
    )
    if existing_hook_py is None and cur_plugin_hooks is None:
        agy_plugin_hash = None
        same_plugin = False
    else:
        existing_plugin_bundle = {
            "plugin.json": cur_plugin_meta,
            "hooks.json:yw-guards": (cur_plugin_hooks or {}).get(MANAGED_PLUGIN_HOOK_KEY),
            "paths.json": cur_plugin_paths,
            "hook.py": existing_hook_py,
        }
        agy_plugin_hash = sha256_json(existing_plugin_bundle)
        same_plugin = existing_plugin_bundle == desired_plugin_bundle

    cc_plugin_hash = sha256_json(desired_plugin_bundle)
    base_plugin = units_state.get("global:plugin") or {}
    cls_plugin = classify_3way(
        cc_plugin_hash,
        agy_plugin_hash,
        base_plugin.get("cc_hash"),
        base_plugin.get("agy_hash"),
        semantic_equal=same_plugin,
    )
    if cls_plugin == "in_sync":
        plan["units"].append(make_unit("global", "plugin", "in_sync", f"{plugin_dir} up to date"))
        plan["state_updates"]["global:plugin"] = {"cc_hash": cc_plugin_hash, "agy_hash": cc_plugin_hash}
    elif cls_plugin == "ff_cc_to_agy" or (cls_plugin == "conflict" and resolve == "prefer-cc"):
        plan["units"].append(make_unit(
            "global", "plugin", "drift",
            f"install/update {plugin_dir} (never touches ~/.gemini/config/hooks.json)",
            direction="cc->agy",
        ))
        plan["ops"].append({
            "kind": "install_plugin",
            "plugin_dir": plugin_dir,
            "plugin_meta": desired_plugin_meta,
            "hooks_doc": desired_hooks_doc,
            "paths_json": desired_paths_json,
            "hook_py": desired_hook_py,
            "state_val": {"cc_hash": cc_plugin_hash, "agy_hash": cc_plugin_hash},
        })
    elif cls_plugin == "ff_agy_to_cc" or (cls_plugin == "conflict" and resolve == "prefer-agy"):
        plan["units"].append(make_unit(
            "global", "plugin", "drift" if resolve == "abort" else "in_sync",
            f"manual edit detected in {plugin_dir}; preserving local plugin files",
            direction="agy->cc",
        ))
        plan["state_updates"]["global:plugin"] = {"cc_hash": cc_plugin_hash, "agy_hash": agy_plugin_hash}
    else:
        plan["units"].append(make_unit(
            "global", "plugin", "conflict",
            f"both yw-workflow and {plugin_dir} changed; pass --resolve prefer-cc|prefer-agy",
        ))

    unmapped_hooks = [] if profile == "core-bot" else _audit_unmapped_claude_hooks(cc_settings, repo_hooks_json)
    if unmapped_hooks:
        plan["units"].append(make_unit(
            "global", "hooks:unmapped", "warning",
            f"{len(unmapped_hooks)} unmapped Claude hook(s): {', '.join(unmapped_hooks)}",
        ))

    # --- Unit 4: global:mcp (per-server 3-way hash sync, zero secret storage/output) ---
    if profile == "core-bot":
        plan["units"].append(make_unit("global", "mcp", "skipped", "Claude MCP sync skipped under core-bot profile"))
    else:
        cc_servers_raw = dict((cur_cc_json or {}).get("mcpServers") or {})
        agy_servers_raw = dict((cur_agy_mcp or {}).get("mcpServers") or {})
        all_srv_names = sorted(set(cc_servers_raw) | set(agy_servers_raw) | {
            k.split("global:mcp:", 1)[1] for k in units_state if k.startswith("global:mcp:")
        })
        cc_mcp_updates = {}
        agy_mcp_updates = {}
        cc_mcp_deletes = set()
        agy_mcp_deletes = set()
        mcp_state_pending = {}

        for sname in all_srv_names:
            cc_canon, cc_warn = (
                _normalize_mcp_server(sname, cc_servers_raw[sname], "cc")
                if sname in cc_servers_raw
                else (None, None)
            )
            agy_canon, agy_warn = (
                _normalize_mcp_server(sname, agy_servers_raw[sname], "agy")
                if sname in agy_servers_raw
                else (None, None)
            )
            if cc_warn:
                plan["units"].append(make_unit("global", f"mcp:{sname}", "warning", cc_warn))
                continue
            if agy_warn:
                plan["units"].append(make_unit("global", f"mcp:{sname}", "warning", agy_warn))
                continue

            ch = sha256_json(cc_canon) if cc_canon is not None else None
            ah = sha256_json(agy_canon) if agy_canon is not None else None
            ukey = f"global:mcp:{sname}"
            base = units_state.get(ukey) or {}
            c = classify_3way(ch, ah, base.get("cc_hash"), base.get("agy_hash"), semantic_equal=(ch == ah))

            if c == "in_sync":
                if ch is None and ah is None:
                    mcp_state_pending[ukey] = None  # prune deleted server from state
                else:
                    plan["units"].append(make_unit("global", f"mcp:{sname}", "in_sync", _mcp_safe_summary(cc_canon)))
                    mcp_state_pending[ukey] = {"cc_hash": ch, "agy_hash": ah}
            elif c == "ff_cc_to_agy" or (c == "conflict" and resolve == "prefer-cc"):
                if cc_canon is None:
                    agy_mcp_deletes.add(sname)
                    detail = "cc -> agy remove server"
                    mcp_state_pending[ukey] = None
                else:
                    agy_mcp_updates[sname] = _canon_to_agy_mcp(cc_canon)
                    detail = f"cc -> agy ({_mcp_safe_summary(cc_canon)})"
                    mcp_state_pending[ukey] = {"cc_hash": ch, "agy_hash": ch}
                plan["units"].append(make_unit("global", f"mcp:{sname}", "drift", detail, direction="cc->agy"))
            elif c == "ff_agy_to_cc" or (c == "conflict" and resolve == "prefer-agy"):
                if agy_canon is None:
                    cc_mcp_deletes.add(sname)
                    detail = "agy -> cc remove server"
                    mcp_state_pending[ukey] = None
                else:
                    cc_mcp_updates[sname] = _canon_to_cc_mcp(agy_canon)
                    detail = f"agy -> cc ({_mcp_safe_summary(agy_canon)})"
                    mcp_state_pending[ukey] = {"cc_hash": ah, "agy_hash": ah}
                plan["units"].append(make_unit("global", f"mcp:{sname}", "drift", detail, direction="agy->cc"))
            else:
                plan["conflicting_watched"].update({str(cc_mcp_file), str(agy_mcp_file)})
                plan["units"].append(make_unit(
                    "global", f"mcp:{sname}", "conflict",
                    f"server edited on both sides (cc: {_mcp_safe_summary(cc_canon)}; agy: {_mcp_safe_summary(agy_canon)})",
                ))

        if agy_mcp_updates or agy_mcp_deletes:
            new_agy_mcp = dict(cur_agy_mcp or {})
            srvs = dict(new_agy_mcp.get("mcpServers") or {})
            for sname in agy_mcp_deletes:
                srvs.pop(sname, None)
            srvs.update(agy_mcp_updates)
            new_agy_mcp["mcpServers"] = srvs
            plan["ops"].append({"kind": "write_json", "path": agy_mcp_file, "data": new_agy_mcp})
        if cc_mcp_updates or cc_mcp_deletes:
            new_cc_json = dict(cur_cc_json or {})
            srvs = dict(new_cc_json.get("mcpServers") or {})
            for sname in cc_mcp_deletes:
                srvs.pop(sname, None)
            srvs.update(cc_mcp_updates)
            new_cc_json["mcpServers"] = srvs
            plan["ops"].append({"kind": "write_json", "path": cc_mcp_file, "data": new_cc_json})
        for ukey, val in mcp_state_pending.items():
            plan["state_updates"][ukey] = val

    # --- Unit 5: global:settings (safe merge, billing keys untouched, manual edits detected) ---
    wanted_settings = dict(conf.get("settings") or {})
    target_effective = None
    if catalog is not None and yw_models is not None and yw_models_sync is not None:
        if want_preset is not None:
            target_effective = yw_models.resolve(catalog, {"preset": want_preset})
        elif cur_yw_models is not None:
            try:
                target_effective = yw_models.resolve(catalog, cur_yw_models)
            except Exception:
                target_effective = None
    if target_effective is not None and yw_models_sync is not None:
        cli_role = target_effective["roles"]["cli"]
        agy_target = (target_effective.get("cli_targets") or {}).get("antigravity")
        if cli_role["agent"] == "antigravity" and isinstance(agy_target, dict):
            wanted_settings["model"] = yw_models_sync.resolve_cli_model(
                agy_target, cli_role["model"], cli_role["effort"]
            )

    existing_settings = dict(cur_settings) if cur_settings is not None else {}
    new_settings = dict(existing_settings)
    base_settings = units_state.get("global:settings") or {}
    base_keys = base_settings.get("keys") or {}
    next_base_keys = dict(base_keys)
    settings_changed = False
    settings_conflicts = []
    settings_preserved = []

    for k, want_val in wanted_settings.items():
        if k == "permissions":
            continue
        want_h = sha256_json(want_val)
        has_cur = k in existing_settings
        cur_h = sha256_json(existing_settings[k]) if has_cur else None
        bk = base_keys.get(k) or {}
        if not has_cur:
            if cur_settings is not None and (
                want_val is False or (isinstance(want_val, bool) and bk.get("agy_hash") is not None)
            ):
                # agy omits default-false boolean keys when saving settings.json.
                cur_h = sha256_json(False)
            else:
                new_settings[k] = want_val
                settings_changed = True
                next_base_keys[k] = {"cc_hash": want_h, "agy_hash": want_h}
                continue
        c = classify_3way(want_h, cur_h, bk.get("cc_hash"), bk.get("agy_hash"), semantic_equal=(want_h == cur_h))
        if c == "conflict" and (want_preset is not None or profile == "core-bot") and (not bk or bk.get("cc_hash") != want_h):
            c = "ff_cc_to_agy"
        if c == "in_sync":
            next_base_keys[k] = {"cc_hash": want_h, "agy_hash": cur_h}
        elif c == "ff_cc_to_agy" or (c == "conflict" and resolve == "prefer-cc"):
            new_settings[k] = want_val
            settings_changed = True
            next_base_keys[k] = {"cc_hash": want_h, "agy_hash": want_h}
        elif c == "ff_agy_to_cc" or (c == "conflict" and resolve == "prefer-agy"):
            settings_preserved.append(k)
            next_base_keys[k] = {"cc_hash": want_h, "agy_hash": cur_h}
        else:
            settings_conflicts.append(k)

    # Permissions lists: union-merge so user allow/ask/deny entries are never dropped.
    wanted_perms = wanted_settings.get("permissions") or {}
    if wanted_perms:
        cur_perms = dict(existing_settings.get("permissions") or {})
        merged_perms = dict(cur_perms)
        for kind, items in wanted_perms.items():
            joined = list(dict.fromkeys(list(cur_perms.get(kind) or []) + list(items)))
            if joined != list(cur_perms.get(kind) or []):
                merged_perms[kind] = joined
                settings_changed = True
        if merged_perms != (existing_settings.get("permissions") or {}):
            new_settings["permissions"] = merged_perms

    if settings_conflicts:
        plan["conflicting_watched"].add(str(settings_file))
        plan["units"].append(make_unit(
            "global", "settings", "conflict",
            f"managed key(s) differ on both sides: {', '.join(settings_conflicts)}; pass --resolve prefer-cc|prefer-agy",
        ))
    elif settings_changed:
        plan["units"].append(make_unit(
            "global", "settings", "drift",
            f"safe merge into {settings_file} (billing and user keys preserved)",
            direction="cc->agy",
        ))
        plan["ops"].append({
            "kind": "write_json",
            "path": settings_file,
            "data": new_settings,
            "unit_key": "global:settings",
            "state_val": {"keys": next_base_keys},
        })
    else:
        detail = "in sync"
        if settings_preserved:
            detail = f"in sync (preserving manual agy values for {', '.join(settings_preserved)})"
        plan["units"].append(make_unit("global", "settings", "in_sync", detail))
        plan["state_updates"]["global:settings"] = {"keys": next_base_keys}

    # --- Unit 6: global:handrail (~/.handrail.toml profile switches under core-bot) ---
    if profile == "core-bot":
        base_hr = units_state.get("global:handrail") or {}
        base_hr_keys = base_hr.get("keys") or {}
        next_hr_keys = dict(base_hr_keys)
        hr_conflicts = []
        hr_preserved = []
        desired_hr = dict(CORE_BOT_HANDRAIL_RULES)
        apply_hr_rules = dict(cur_handrail_rules)
        hr_needs_write = False
        for k, want_val in CORE_BOT_HANDRAIL_RULES.items():
            want_h = sha256_json(want_val)
            has_cur = k in cur_handrail_rules
            cur_h = sha256_json(cur_handrail_rules[k]) if has_cur else None
            bk = base_hr_keys.get(k) or {}
            if not has_cur:
                apply_hr_rules[k] = want_val
                hr_needs_write = True
                next_hr_keys[k] = {"cc_hash": want_h, "agy_hash": want_h}
                continue
            c = classify_3way(want_h, cur_h, bk.get("cc_hash"), bk.get("agy_hash"), semantic_equal=(want_h == cur_h))
            if c == "conflict" and not bk:
                c = "ff_cc_to_agy"
            if c == "in_sync":
                next_hr_keys[k] = {"cc_hash": want_h, "agy_hash": cur_h}
            elif c == "ff_cc_to_agy" or (c == "conflict" and resolve == "prefer-cc"):
                apply_hr_rules[k] = want_val
                hr_needs_write = True
                next_hr_keys[k] = {"cc_hash": want_h, "agy_hash": want_h}
            elif c == "ff_agy_to_cc" or (c == "conflict" and resolve == "prefer-agy"):
                hr_preserved.append(k)
                desired_hr[k] = cur_handrail_rules[k]
                next_hr_keys[k] = {"cc_hash": want_h, "agy_hash": cur_h}
            else:
                hr_conflicts.append(k)

        if hr_conflicts:
            plan["conflicting_watched"].add(str(handrail_file))
            plan["units"].append(make_unit(
                "global", "handrail", "conflict",
                f"handrail rules differ on both sides: {', '.join(hr_conflicts)}; pass --resolve prefer-cc|prefer-agy",
            ))
        elif hr_needs_write or cur_handrail_text is None:
            merged_hr_text = _merge_handrail_toml(cur_handrail_text, desired_hr)
            plan["units"].append(make_unit(
                "global", "handrail", "drift",
                f"configure core-bot profile in {handrail_file}",
                direction="cc->agy",
            ))
            plan["ops"].append({
                "kind": "write_text",
                "path": handrail_file,
                "content": merged_hr_text,
                "unit_key": "global:handrail",
                "state_val": {"keys": next_hr_keys},
            })
        else:
            detail = "core-bot handrail profile in sync"
            if hr_preserved:
                detail += f" (preserving user overrides for {', '.join(hr_preserved)})"
            plan["units"].append(make_unit("global", "handrail", "in_sync", detail))
            plan["state_updates"]["global:handrail"] = {"keys": next_hr_keys}
        plan["watched"].add(str(handrail_file))

    # --- Unit 7: global:yw-models (~/.yw-models.json preset selection) ---
    if want_preset is not None and catalog is not None and yw_models is not None:
        base_ym = units_state.get("global:yw-models") or {}
        raw_ym = cur_yw_models if isinstance(cur_yw_models, dict) else {}
        try:
            cur_eff, cur_ok = yw_models.resolve(catalog, raw_ym), True
        except Exception:
            cur_eff, cur_ok = yw_models.resolve(catalog, {}), False
        cur_active = cur_eff["preset"] if not cur_eff.get("expired") else None
        prev = cur_eff["preset"]
        if prev == want_preset:
            saved_prev = raw_ym.get("previous_preset")
            prev = saved_prev if saved_prev in catalog["presets"] and saved_prev != want_preset else catalog["default_preset"]
        new_ym_state = {"preset": want_preset, "previous_preset": prev}
        want_ym_h = sha256_json(new_ym_state)
        if cur_ok and cur_eff.get("overrides") and isinstance(raw_ym.get("overrides"), dict):
            new_ym_state["overrides"] = dict(raw_ym["overrides"])
        if cur_ok and isinstance(raw_ym.get("scoped_overrides"), list) and raw_ym["scoped_overrides"]:
            new_ym_state["scoped_overrides"] = list(raw_ym["scoped_overrides"])
        cur_ym_h = sha256_json(cur_yw_models) if cur_yw_models is not None else None
        same_ym = cur_yw_models is not None and cur_active == want_preset and not cur_eff.get("until")
        c_ym = classify_3way(want_ym_h, cur_ym_h, base_ym.get("cc_hash"), base_ym.get("agy_hash"), semantic_equal=same_ym)
        if c_ym == "conflict" and (not base_ym or base_ym.get("cc_hash") != want_ym_h):
            c_ym = "ff_cc_to_agy"
        if c_ym == "in_sync":
            plan["units"].append(make_unit("global", "yw-models", "in_sync", f"preset {want_preset}"))
            plan["state_updates"]["global:yw-models"] = {"cc_hash": want_ym_h, "agy_hash": cur_ym_h or want_ym_h}
        elif c_ym == "ff_cc_to_agy" or (c_ym == "conflict" and resolve == "prefer-cc"):
            plan["units"].append(make_unit("global", "yw-models", "drift", f"set preset {want_preset} in {yw_models_file}", direction="cc->agy"))
            plan["ops"].append({
                "kind": "write_json",
                "path": yw_models_file,
                "data": new_ym_state,
                "unit_key": "global:yw-models",
                "state_val": {"cc_hash": want_ym_h, "agy_hash": sha256_json(new_ym_state)},
            })
        elif c_ym == "ff_agy_to_cc" or (c_ym == "conflict" and resolve == "prefer-agy"):
            plan["units"].append(make_unit("global", "yw-models", "in_sync", f"preserving manual preset in {yw_models_file}"))
            plan["state_updates"]["global:yw-models"] = {"cc_hash": want_ym_h, "agy_hash": cur_ym_h}
        else:
            plan["conflicting_watched"].add(str(yw_models_file))
            plan["units"].append(make_unit(
                "global", "yw-models", "conflict",
                f"{yw_models_file} differs from preset {want_preset}; pass --resolve prefer-cc|prefer-agy",
            ))
        if yw_models_cli is not None and target_effective is not None:
            plan["bot_steps"] = yw_models_cli.bot_settings_steps(target_effective)
        plan["watched"].add(str(yw_models_file))

    # Watched files for SessionStart fast freshness check.
    if rules_conf is not None:
        for src in rules_conf["rules"]["sources"]:
            plan["watched"].add(str(expand_path(src)))
    for rf in sorted(rules_dir.glob(f"{rules_mod.PREFIX}*.md")) if rules_dir.is_dir() else []:
        plan["watched"].add(str(rf))
    core_watched = (skills_file, settings_file, agy_mcp_file)
    dev_watched = (cc_settings_file, cc_mcp_file)
    for wpath in (core_watched if profile == "core-bot" else core_watched + dev_watched):
        plan["watched"].add(str(wpath))

    return plan


def apply_global_plan(plan, state, conf):
    """Execute validated global operations and update sync-state.json in memory."""
    applied = []
    units_state = state.setdefault("units", {})

    for op in plan["ops"]:
        kind = op["kind"]
        if kind == "rules_cc_to_agy":
            rules_dir = op["rules_dir"]
            rules_dir.mkdir(parents=True, exist_ok=True)
            gen_map = op["gen_map"]
            for old in list(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
                if old.name not in gen_map:
                    backup_once(old)
                    old.unlink()
                    applied.append(f"removed stale {old}")
            for name, content in gen_map.items():
                changed, bak = put_file(rules_dir / name, content)
                if changed:
                    applied.append(f"wrote {rules_dir / name}" + (f" (backup {bak.name})" if bak else ""))
            units_state["global:rules"] = {"cc_hash": op["cc_hash"], "agy_hash": op["agy_hash"]}
        elif kind == "rules_agy_to_cc":
            for src, text in op["restored"].items():
                src_path = expand_path(src)
                changed, bak = put_file(src_path, text)
                if changed:
                    applied.append(f"wrote {src_path}" + (f" (backup {bak.name})" if bak else ""))
            gen_map = op["gen_map"]
            rules_dir = op["rules_dir"]
            for old in list(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
                if old.name not in gen_map:
                    backup_once(old)
                    old.unlink()
            for name, content in gen_map.items():
                put_file(rules_dir / name, content)
            units_state["global:rules"] = {
                "cc_hash": op["cc_hash"],
                "agy_hash": op["agy_hash"],
            }
        elif kind == "file_copy":
            dst = op["dst"]
            if op["content"] is None:
                if dst.exists():
                    backup_once(dst)
                    dst.unlink()
                    applied.append(f"removed {dst}")
            else:
                changed, bak = put_file(dst, op["content"])
                if changed:
                    applied.append(f"wrote {dst}" + (f" (backup {bak.name})" if bak else ""))
            units_state[op["unit_key"]] = {"cc_hash": op["hash"], "agy_hash": op["hash"]}
        elif kind == "write_json":
            changed, bak = put_file(op["path"], dump_json(op["data"]))
            if changed:
                applied.append(f"wrote {op['path']}" + (f" (backup {bak.name})" if bak else ""))
            if op.get("unit_key") and "state_val" in op:
                units_state[op["unit_key"]] = op["state_val"]
        elif kind == "write_text":
            changed, bak = put_file(op["path"], op["content"])
            if changed:
                applied.append(f"wrote {op['path']}" + (f" (backup {bak.name})" if bak else ""))
            if op.get("unit_key") and "state_val" in op:
                units_state[op["unit_key"]] = op["state_val"]
        elif kind == "symlink":
            link = op["link"]
            link.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(op["target"], link)
            applied.append(f"symlinked {link} -> {op['target']}")
        elif kind == "install_plugin":
            pdir = op["plugin_dir"]
            for fname, text in (
                ("plugin.json", dump_json(op["plugin_meta"])),
                ("hooks.json", dump_json(op["hooks_doc"])),
                ("paths.json", dump_json(op["paths_json"])),
                ("hook.py", op["hook_py"]),
            ):
                changed, bak = put_file(pdir / fname, text)
                if changed:
                    applied.append(f"wrote {pdir / fname}" + (f" (backup {bak.name})" if bak else ""))
            units_state["global:plugin"] = op["state_val"]

    for ukey, val in plan["state_updates"].items():
        if val is None:
            units_state.pop(ukey, None)
        else:
            units_state[ukey] = val

    # Refresh watched_files stat records after writes so SessionStart is silent when clean.
    # Leave conflicting files untouched so SessionStart keeps warning until resolved.
    conflicting_watched = set(plan.get("conflicting_watched") or ())
    rules_conflict = any(
        u["unit"] == "rules" and u["status"] == "conflict"
        for u in plan["units"]
    )
    watched = state.setdefault("watched_files", {})
    rules_dir = expand_path(conf["rules"]["rules_dir"])
    all_watched = set(plan["watched"])
    if not rules_conflict and rules_dir.is_dir():
        for rf in sorted(rules_dir.glob(f"{rules_mod.PREFIX}*.md")):
            all_watched.add(str(rf))
    for w in sorted(all_watched):
        if w in conflicting_watched:
            continue
        rec = stat_record(w)
        if rec is not None:
            watched[w] = rec
        else:
            watched.pop(w, None)

    return applied
