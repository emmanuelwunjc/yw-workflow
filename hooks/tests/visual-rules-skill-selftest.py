#!/usr/bin/env python3
"""Offline TDD self-test for light-mode-only, softcoded sizing, and modern-web-guidance rules."""
import copy
import json
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
FRESH_EYE_PATH = ROOT / "skills" / "fresh-eye" / "SKILL.md"
ELI5_PATH = ROOT / "skills" / "eli5" / "SKILL.md"
HARNESS_PATH = ROOT / "agy" / "harness.json"
PLUGIN_KEY = "modern-web-guidance@googlechrome"
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "agy"))
import sync_global  # noqa: E402


def extract_frontmatter_version(text):
    """Return the frontmatter version string or None."""
    norm = text.replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return None
    end = norm.find("\n---", 4)
    if end == -1:
        return None
    for line in norm[4:end].splitlines():
        if line.startswith("version:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    return None


def parse_semver(ver):
    """Parse a dotted integer version string into a tuple, or None if invalid."""
    if not ver or not re.fullmatch(r"\d+(?:\.\d+)+", ver):
        return None
    return tuple(int(p) for p in ver.split("."))


def extract_section(text, heading):
    """Return the body under a markdown heading up to the next peer/higher heading."""
    norm = text.replace("\r\n", "\n")
    m = re.search(r"^" + re.escape(heading) + r"\b[^\n]*\n(.*)", norm, re.M | re.S)
    if not m:
        return None
    level = len(heading) - len(heading.lstrip("#"))
    stop = re.search(r"\n#{1," + str(level) + r"} ", m.group(1))
    return m.group(1)[:stop.start()] if stop else m.group(1)


def _require_clauses(low, raw, prefix, clauses):
    errs = []
    for tag, check in clauses:
        ok = check(low, raw)
        if not ok:
            errs.append(f"{prefix}: missing {tag}")
    return errs


def check_fresh_eye(text):
    """Validate fresh-eye frontmatter version and Prompt skeleton visual rules."""
    errs = []
    ver = parse_semver(extract_frontmatter_version(text))
    if ver is None or ver < (1, 13, 0):
        errs.append("fresh-eye: frontmatter version must be >= 1.13.0")

    sec = extract_section(text, "## Prompt skeleton")
    if sec is None:
        return errs + ["fresh-eye: missing ## Prompt skeleton section"]

    low = re.sub(r"\s+", " ", sec).lower()
    light_clauses = [
        ("light-mode-only BLOCKING rule", lambda l, r: "blocking" in l and ("light mode only" in l or "light-mode-only" in l) and "default" in l and ("owner" in l or "issue" in l)),
        ("unsolicited dark mode trigger", lambda l, r: "unsolicited dark mode" in l),
        ("dark theme tokens trigger", lambda l, r: "dark theme token" in l),
        ("prefers-color-scheme: dark trigger", lambda l, r: "prefers-color-scheme: dark" in l),
        ("theme toggle trigger", lambda l, r: "theme toggle" in l),
        ("chart dark themes trigger (plotly_dark, dark_background, ECharts, Altair)", lambda l, r: "plotly_dark" in l and "dark_background" in l and "echarts" in l and "altair" in l),
        ("dark-mode screenshots trigger", lambda l, r: "dark-mode screenshot" in l or "dark mode screenshot" in l),
        ("WCAG AA light-background contrast (4.5:1 and 3:1)", lambda l, r: "wcag aa" in l and "4.5:1" in l and "3:1" in l and ("light background" in l or "light surface" in l)),
        ("decorative dark-background + light-text exception", lambda l, r: "decorative" in l and "both" in l and "dark background" in l and "light text" in l),
        ("color-scheme: light exception", lambda l, r: "color-scheme: light" in l),
        ("forced-colors exception", lambda l, r: "forced-colors" in l),
        ("prefers-contrast exception", lambda l, r: "prefers-contrast" in l),
    ]
    sizing_clauses = [
        ("softcoded sizing BLOCKING rule", lambda l, r: "blocking" in l and ("softcod" in l or "soft-cod" in l) and "hardcoded pixel" in l),
        ("inline style px width/height rejection", lambda l, r: "inline" in l and "style" in l and "px" in l),
        ("D3 attr width/height rejection", lambda l, r: '.attr("width"' in l or ".attr('width'" in l or '.attr("width"|"height"' in l),
        ("SVG viewBox requirement", lambda l, r: "viewbox" in l),
        ("fixed px chart margin object rejection", lambda l, r: "margin" in l and "sizing config" in l),
        ("window.innerWidth JS breakpoint rejection", lambda l, r: "window.innerwidth" in l),
        ("fluid responsive layout requirement", lambda l, r: "fluid" in l and "responsive" in l),
        ("centralized CSS variables or sizing tokens requirement", lambda l, r: "css variable" in l and ("sizing" in l and "token" in l)),
        ("container-driven chart sizing with ResizeObserver", lambda l, r: "resizeobserver" in l and "container" in l),
        ("CSS @media and @container breakpoint exception", lambda l, r: "@media" in l and "@container" in l),
        ("1px borders and hairlines exception", lambda l, r: "1px" in l and ("border" in l or "hairline" in l)),
        ("fixed inline SVG icons exception", lambda l, r: "svg icon" in l),
    ]
    web_clauses = [
        ("modern-web-guidance repo requirement", lambda l, r: "googlechrome/modern-web-guidance" in l and "legacy" in l),
        ("frontend/web UI scope with backend and CLI exemption", lambda l, r: "frontend" in l and "web ui" in l and "backend" in l and "cli" in l and "exempt" in l),
        ("non-interactive search command", lambda l, r: "npx -y modern-web-guidance@latest search" in l),
        ("retrieve and legacy-scan verification", lambda l, r: "retrieve" in l and "legacy-scan" in l),
        ("offline or sandbox fallback", lambda l, r: "--offline" in l and "static checklist" in l),
        ("legacy pattern BLOCKING severity", lambda l, r: re.search(r"legacy [^.]*as blocking", l) is not None),
        ("items 13 and 14 precedence over dark-mode guide", lambda l, r: "13." in l and "14." in l and "take precedence" in l and "dark-mode guide" in l),
    ]
    errs.extend(_require_clauses(low, sec, "fresh-eye", light_clauses))
    errs.extend(_require_clauses(low, sec, "fresh-eye", web_clauses))
    errs.extend(_require_clauses(low, sec, "fresh-eye", sizing_clauses))
    return errs


def check_eli5(text):
    """Validate eli5 frontmatter version, removal of dual-mode prose, and Guardrails."""
    errs = []
    ver = parse_semver(extract_frontmatter_version(text))
    if ver is None or ver < (1, 1, 0):
        errs.append("eli5: frontmatter version must be >= 1.1.0")

    if "both light and dark mode" in text.lower():
        errs.append("eli5: forbidden dual-mode phrase 'both light and dark mode' still present")

    sec = extract_section(text, "## Guardrails")
    if sec is None:
        return errs + ["eli5: missing ## Guardrails section"]

    low = re.sub(r"\s+", " ", sec).lower()
    clauses = [
        ("light-mode-only default rule", lambda l, r: ("light mode only" in l or "light-mode-only" in l or "light mode" in l) and "default" in l),
        ("WCAG AA light-surface contrast (4.5:1 and 3:1)", lambda l, r: "wcag aa" in l and "4.5:1" in l and "3:1" in l and ("light surface" in l or "light background" in l)),
        ("decorative dark-background + light-text exception", lambda l, r: "decorative" in l and "both" in l and "dark background" in l and "light text" in l),
        ("softcoded fluid/responsive sizing rule", lambda l, r: ("softcod" in l or "fluid" in l) and "responsive" in l and ("sizing" in l or "layout" in l)),
    ]
    errs.extend(_require_clauses(low, sec, "eli5", clauses))
    return errs


def run_negative_cases():
    """Verify dropping any required clause or restoring dual-mode text fails its check."""
    valid_fresh_eye = (
        "---\nname: fresh-eye\nversion: 1.13.0\n---\n\n"
        "## Prompt skeleton\n\n"
        "    13. Light mode only by default: flag unsolicited dark mode, dark theme tokens, "
        "`prefers-color-scheme: dark`, theme toggles, chart dark themes (`plotly_dark`, "
        "`dark_background`, dark ECharts and Altair themes), and dark-mode screenshots as "
        "BLOCKING unless requested by the issue or owner. Verify WCAG AA contrast on light "
        "backgrounds (4.5:1 normal text, 3:1 large text and UI controls). Allowed non-blocking "
        "cases: decorative elements with both a hardcoded dark background and contrasting light "
        "text, `color-scheme: light`, `@media (forced-colors: active)`, and `prefers-contrast`.\n"
        "    14. Softcoded UI and chart sizing: flag hardcoded pixel widths or heights "
        "(inline `style` px, D3 `.attr(\"width\"|\"height\", <n>)`, SVG without `viewBox`, "
        "fixed px margin objects outside sizing config tokens, and `window.innerWidth`) as "
        "BLOCKING. Require fluid responsive layouts, centralized CSS variables or sizing tokens, "
        "and container-driven chart sizing (`ResizeObserver`). Allowed exceptions: CSS `@media` "
        "and `@container` breakpoints, `1px` borders/hairlines, and fixed inline SVG icons.\n"
        "    15. For frontend and web UI diffs, enforce `GoogleChrome/modern-web-guidance`: prefer "
        "modern native platform APIs over legacy JS/CSS patterns. Verify with "
        "`npx -y modern-web-guidance@latest search`, `retrieve`, and `legacy-scan`. When "
        "offline, use `npx --offline` or a static checklist. Flag avoidable legacy patterns "
        "as BLOCKING. Backend, Python, and CLI diffs are exempt. Items 13. and 14. take "
        "precedence if a dark-mode guide conflicts.\n"
    )
    valid_eli5 = (
        "---\nname: eli5\nversion: 1.1.0\n---\n\n"
        "## Guardrails\n\n"
        "- Default to light mode only, meeting WCAG AA contrast (4.5:1 normal text, 3:1 large "
        "text and UI components) on light surfaces; decorative elements with both a hardcoded "
        "dark background and contrasting light text are allowed.\n"
        "- Use softcoded fluid responsive sizing.\n"
    )

    errs = []
    fe_cases = [
        ("fresh-eye valid", valid_fresh_eye, None),
        ("fresh-eye stale version", valid_fresh_eye.replace("1.13.0", "1.12.0"), "version must be >= 1.13.0"),
        ("fresh-eye out of section", "---\nversion: 1.13.0\n---\n## Prompt skeleton\nEmpty.\n## Other\n" + valid_fresh_eye.split("## Prompt skeleton\n", 1)[1], "light-mode-only BLOCKING rule"),
        ("fresh-eye drop light-mode BLOCKING", valid_fresh_eye.replace("Light mode only by default", "Colors by preference"), "light-mode-only BLOCKING rule"),
        ("fresh-eye drop unsolicited dark mode", valid_fresh_eye.replace("unsolicited dark mode, ", ""), "unsolicited dark mode trigger"),
        ("fresh-eye drop dark theme tokens", valid_fresh_eye.replace("dark theme tokens, ", ""), "dark theme tokens trigger"),
        ("fresh-eye drop prefers-color-scheme", valid_fresh_eye.replace("`prefers-color-scheme: dark`, ", ""), "prefers-color-scheme: dark trigger"),
        ("fresh-eye drop theme toggle", valid_fresh_eye.replace("theme toggles, ", ""), "theme toggle trigger"),
        ("fresh-eye drop plotly_dark", valid_fresh_eye.replace("`plotly_dark`, ", ""), "chart dark themes trigger"),
        ("fresh-eye drop dark-mode screenshots", valid_fresh_eye.replace("dark-mode screenshots", "alternate shots"), "dark-mode screenshots trigger"),
        ("fresh-eye drop wcag 3:1", valid_fresh_eye.replace("3:1", "2:1"), "WCAG AA light-background contrast"),
        ("fresh-eye drop decorative exception", valid_fresh_eye.replace("decorative elements with both a hardcoded dark background and contrasting light text, ", ""), "decorative dark-background + light-text exception"),
        ("fresh-eye drop color-scheme: light", valid_fresh_eye.replace("`color-scheme: light`, ", ""), "color-scheme: light exception"),
        ("fresh-eye drop forced-colors", valid_fresh_eye.replace("`@media (forced-colors: active)`, ", ""), "forced-colors exception"),
        ("fresh-eye drop prefers-contrast", valid_fresh_eye.replace("`prefers-contrast`", "`hover`"), "prefers-contrast exception"),
        ("fresh-eye drop softcoded BLOCKING", valid_fresh_eye.replace("Softcoded UI and chart sizing: flag hardcoded pixel widths or heights", "UI sizing: check widths or heights"), "softcoded sizing BLOCKING rule"),
        ("fresh-eye drop inline style px", valid_fresh_eye.replace("inline `style` px, ", ""), "inline style px width/height rejection"),
        ("fresh-eye drop D3 attr", valid_fresh_eye.replace('D3 `.attr("width"|"height", <n>)`, ', ""), "D3 attr width/height rejection"),
        ("fresh-eye drop viewBox", valid_fresh_eye.replace("without `viewBox`, ", ""), "SVG viewBox requirement"),
        ("fresh-eye drop chart margin", valid_fresh_eye.replace("fixed px margin objects outside sizing config tokens, ", ""), "fixed px chart margin object rejection"),
        ("fresh-eye drop window.innerWidth", valid_fresh_eye.replace("and `window.innerWidth`", "and JS checks"), "window.innerWidth JS breakpoint rejection"),
        ("fresh-eye drop fluid responsive", valid_fresh_eye.replace("fluid responsive layouts", "standard layouts"), "fluid responsive layout requirement"),
        ("fresh-eye drop CSS variables", valid_fresh_eye.replace("centralized CSS variables or sizing tokens", "inline styles"), "centralized CSS variables or sizing tokens requirement"),
        ("fresh-eye drop ResizeObserver", valid_fresh_eye.replace("(`ResizeObserver`)", "(dynamic)"), "container-driven chart sizing with ResizeObserver"),
        ("fresh-eye drop @container", valid_fresh_eye.replace("and `@container` ", ""), "CSS @media and @container breakpoint exception"),
        ("fresh-eye drop 1px border", valid_fresh_eye.replace("`1px` borders/hairlines, ", ""), "1px borders and hairlines exception"),
        ("fresh-eye drop mwg repo", valid_fresh_eye.replace("`GoogleChrome/modern-web-guidance`", "web guidance"), "modern-web-guidance repo requirement"),
        ("fresh-eye drop frontend scope", valid_fresh_eye.replace("frontend and web UI diffs", "all diffs"), "frontend/web UI scope"),
        ("fresh-eye drop CLI exemption", valid_fresh_eye.replace("Backend, Python, and CLI diffs are exempt. ", ""), "frontend/web UI scope"),
        ("fresh-eye drop search -y", valid_fresh_eye.replace("npx -y modern", "npx modern"), "non-interactive search command"),
        ("fresh-eye drop retrieve", valid_fresh_eye.replace("`retrieve`, and ", ""), "retrieve and legacy-scan verification"),
        ("fresh-eye drop legacy-scan", valid_fresh_eye.replace("`legacy-scan`", "`lint`"), "retrieve and legacy-scan verification"),
        ("fresh-eye drop offline", valid_fresh_eye.replace("`npx --offline` or a static checklist", "retry"), "offline or sandbox fallback"),
        ("fresh-eye drop mwg BLOCKING", valid_fresh_eye.replace("as BLOCKING. Backend", "as findings. Backend"), "legacy pattern BLOCKING severity"),
        ("fresh-eye drop precedence", valid_fresh_eye.replace("take precedence", "apply"), "items 13 and 14 precedence"),
        ("fresh-eye drop dark-mode guide", valid_fresh_eye.replace("a dark-mode guide", "a guide"), "items 13 and 14 precedence"),
        ("fresh-eye drop svg icon", valid_fresh_eye.replace("inline SVG icons", "inline shapes"), "fixed inline SVG icons exception"),
    ]
    for label, sample, want in fe_cases:
        got = check_fresh_eye(sample)
        if want is None and got:
            errs.append(f"negative case {label!r}: expected pass, got {got}")
        elif want is not None and not any(want in e for e in got):
            errs.append(f"negative case {label!r}: expected {want!r} in {got}")

    el_cases = [
        ("eli5 valid", valid_eli5, None),
        ("eli5 stale version", valid_eli5.replace("1.1.0", "1.0.0"), "version must be >= 1.1.0"),
        ("eli5 out of section", "---\nversion: 1.1.0\n---\n## Guardrails\n- Short words.\n## Other\n" + valid_eli5.split("## Guardrails\n", 1)[1], "light-mode-only default rule"),
        ("eli5 restored dual mode", valid_eli5 + "- Keep it legible in both light and dark mode.\n", "both light and dark mode"),
        ("eli5 drop light-mode default", valid_eli5.replace("Default to light mode only, ", ""), "light-mode-only default rule"),
        ("eli5 drop wcag", valid_eli5.replace("4.5:1", "3.5:1"), "WCAG AA light-surface contrast"),
        ("eli5 drop decorative exception", valid_eli5.replace("decorative elements with both a hardcoded dark background and contrasting light text are allowed.", ""), "decorative dark-background + light-text exception"),
        ("eli5 drop softcoded sizing", valid_eli5.replace("- Use softcoded fluid responsive sizing.\n", ""), "softcoded fluid/responsive sizing rule"),
    ]
    for label, sample, want in el_cases:
        got = check_eli5(sample)
        if want is None and got:
            errs.append(f"negative case {label!r}: expected pass, got {got}")
        elif want is not None and not any(want in e for e in got):
            errs.append(f"negative case {label!r}: expected {want!r} in {got}")

    return errs


def _discover(plugin_present, drop_entry=False):
    """Run the real _discover_managed_skills on the real harness.json in an isolated temp plugin."""
    conf = copy.deepcopy(json.loads(HARNESS_PATH.read_text(encoding="utf-8")))
    skills = conf["skills"]
    skills.update(auto_discover_repo=None, auto_discover_claude=None, agy_skills_dirs=[], entries=[])
    if drop_entry:
        skills["plugin_skill_includes"].pop("modern-web-guidance", None)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        for name in ("modern-web-guidance", "chrome-extensions"):
            d = root / "skills" / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: |\n  Fixture {name}.\n---\n", encoding="utf-8")
        settings = {"enabledPlugins": {PLUGIN_KEY: True}}
        plugins = {"plugins": {PLUGIN_KEY: [{"installPath": str(root)}]} if plugin_present else {}}
        entries, warns = sync_global._discover_managed_skills(conf, settings, plugins)
        return entries, warns, str((root / "skills").resolve())


def check_sync_behavior():
    """Verify harness.json exposes modern-web-guidance only, and absent plugins are CI-safe."""
    errs = []
    entries, warns, base = _discover(True)
    want = [{"path": base, "include_only": ["modern-web-guidance"]}]
    if entries != want or warns:
        errs.append(f"sync: installed plugin expected {want} with no warnings, got {entries} {warns}")
    if _discover(False)[:2] != ([], []):
        errs.append("sync: absent plugin must discover nothing with zero warnings")
    if _discover(True, drop_entry=True)[:2] != ([], []):
        errs.append("sync: without the harness.json entry nothing must be discovered")
    return errs


def main():
    errs = run_negative_cases()
    errs.extend(check_sync_behavior())
    errs.extend(check_fresh_eye(FRESH_EYE_PATH.read_text(encoding="utf-8")))
    errs.extend(check_eli5(ELI5_PATH.read_text(encoding="utf-8")))
    for err in errs:
        print("FAIL:", err)
    if errs:
        return 1
    print("visual-rules-skill-selftest: all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
