#!/usr/bin/env python3
"""Self-test for hooks/light-mode-only.py and agy/hook.py integration."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fork_run import forker
from stdin_fault import warm

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks" / "light-mode-only.py"
AGY_HOOK = ROOT / "agy" / "hook.py"
PYCACHE = tempfile.mkdtemp()
atexit.register(shutil.rmtree, PYCACHE, True)  # a fork ends with os._exit, so only the test process does this
FORK = forker(PYCACHE) if hasattr(os, "fork") else None  # Windows has no fork

failures = []
cases = 0


def run_guard(payload, home, cwd=None):
    """The first row is a real start. Each later row is a fork, where the system has one."""
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
    start = FORK if FORK and cases else subprocess.run
    return start(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True, text=True, cwd=str(cwd or home), env=env,
    )


def run_agy(payload, home, cwd=None):
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, str(AGY_HOOK), "pre"],
        input=json.dumps(payload),
        capture_output=True, text=True, cwd=str(cwd or home), env=env,
    )


def assert_deny(label, res, needle=None):
    global cases
    cases += 1
    if res.returncode != 0:
        failures.append(f"{label}: expected exit 0, got {res.returncode} stderr={res.stderr!r}")
        return
    try:
        out = json.loads(res.stdout)
    except ValueError:
        failures.append(f"{label}: expected JSON stdout, got {res.stdout!r}")
        return
    hso = out.get("hookSpecificOutput") or {}
    if hso.get("permissionDecision") != "deny":
        failures.append(f"{label}: expected deny, got {out!r}")
        return
    reason = hso.get("permissionDecisionReason") or ""
    if "light mode only" not in reason.lower() or "allow_dark_mode" not in reason or ".handrail.toml" not in reason:
        failures.append(f"{label}: deny reason missing policy/handrail warning: {reason!r}")
        return
    if needle and needle.lower() not in reason.lower():
        failures.append(f"{label}: expected {needle!r} in reason: {reason!r}")


def assert_allow(label, res):
    global cases
    cases += 1
    if res.returncode != 0:
        failures.append(f"{label}: expected exit 0, got {res.returncode} stderr={res.stderr!r}")
        return
    if res.stdout.strip():
        try:
            out = json.loads(res.stdout)
            if (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny":
                failures.append(f"{label}: unexpected deny: {out!r}")
        except ValueError:
            failures.append(f"{label}: unexpected stdout: {res.stdout!r}")


def write_payload(path, content, cwd):
    return {"tool_name": "Write", "cwd": str(cwd), "tool_input": {"file_path": str(path), "content": content}}


def main():
    global cases
    warm([str(HOOK)], PYCACHE)
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        home = tmp / "home"
        repo = tmp / "repo"
        outside = tmp / "outside"
        home.mkdir()
        outside.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)

        # 1. High-signal blocked UI/web and chart patterns on Write.
        blocked_writes = [
            ("media-dark", "a.css", "@media (prefers-color-scheme: dark) { body { color: #fff; } }", "prefers-color-scheme"),
            ("data-theme", "a.html", '<html data-theme="dark"></html>', "dark theme"),
            ("data-color-scheme", "a.html", '<div data-color-scheme="dark"></div>', "dark theme"),
            ("cls-dark-theme", "a.css", ".dark-theme { background: #111; }", "dark theme"),
            ("cls-dark-mode", "a.scss", "body.dark-mode { color: #eee; }", "dark theme"),
            ("cls-theme-dark", "a.css", ".theme-dark { color: #eee; }", "dark theme"),
            ("html-dark", "a.css", "html.dark { background: #000; }", "dark theme"),
            ("root-dark", "a.css", ":root.dark { --bg: #000; }", "dark theme"),
            ("color-scheme-dark", "a.css", ":root { color-scheme: dark; }", "color-scheme"),
            ("color-scheme-ld", "a.css", ":root { color-scheme: light dark; }", "color-scheme"),
            ("color-scheme-dl", "a.css", ":root { color-scheme: dark light; }", "color-scheme"),
            ("meta-cs-1", "a.html", '<meta name="color-scheme" content="light dark">', "color-scheme"),
            ("meta-cs-2", "a.html", '<meta content="dark light" name="color-scheme">', "color-scheme"),
            ("tw-util", "a.tsx", '<div className="bg-white dark:bg-slate-900">x</div>', "tailwind"),
            ("tw-prefix", "a.jsx", '<span className="hover:dark:text-white">x</span>', "tailwind"),
            ("tw-standalone", "a.html", '<img class="dark:invert">', "tailwind"),
            ("tw-cfg-str", "tailwind.config.js", "module.exports = { darkMode: 'class' };", "tailwind"),
            ("tw-cfg-arr", "tailwind.config.ts", "export default { darkMode: ['selector', '[data-mode=\"dark\"]'] };", "tailwind"),
            ("tw-v4", "a.css", "@custom-variant dark (&:where(.dark, .dark *));", "tailwind"),
            ("match-media", "a.ts", "const q = window.matchMedia('(prefers-color-scheme: dark)');", "prefers-color-scheme"),
            ("playwright-spec", "e2e.spec.ts", "test.use({ colorScheme: 'dark' });", "colorscheme"),
            ("puppeteer-test", "shot.test.js", "await page.emulateMedia({ colorScheme: 'dark' });", "colorscheme"),
            ("toggle-fn", "a.tsx", "function toggleTheme() {}", "theme toggle"),
            ("toggle-dm", "a.js", "const toggleDarkMode = () => {};", "theme toggle"),
            ("toggle-comp", "a.tsx", "export function ThemeToggle() { return null; }", "theme toggle"),
            ("dm-comp", "a.jsx", "export const DarkModeToggle = () => <button />;", "theme toggle"),
            ("set-dm", "a.ts", "const [d, setDarkMode] = useState(false);", "theme toggle"),
            ("is-dm", "a.ts", "if (isDarkMode) render();", "theme toggle"),
            ("filter-both-1", "a.css", ".page { filter: invert(1) hue-rotate(180deg); }", "invert"),
            ("filter-both-2", "a.css", ".page { filter: hue-rotate(180deg) invert(0.95); }", "invert"),
            ("filter-root-1", "a.css", "html { filter: invert(1); }", "invert"),
            ("filter-root-2", "a.css", ":root { filter: invert(100%); }", "invert"),
            ("filter-root-3", "a.css", "body { filter: invert(0.9); }", "invert"),
            ("plotly-js", "chart.js", "Plotly.newPlot(el, data, { template: 'plotly_dark' });", "chart"),
            ("echarts-nested", "chart.js", "const c = echarts.init(document.getElementById('chart'), 'dark');", "chart"),
            ("vega-embed", "chart.ts", "vegaEmbed('#vis', spec, { actions: false, theme: 'dark' });", "chart"),
            ("py-plotly", "viz.py", 'fig.update_layout(template="plotly_dark")', "chart"),
            ("py-mpl", "viz.py", "plt.style.use('dark_background')", "chart"),
            ("py-altair", "viz.py", "alt.themes.enable('dark')", "chart"),
        ]
        for label, fname, body, needle in blocked_writes:
            assert_deny(label, run_guard(write_payload(repo / fname, body, repo), home, repo), needle)

        # 2. NotebookEdit and .ipynb targets (Python + %%html + HTML(...)).
        nb_file = repo / "analysis.ipynb"
        nb_file.write_text(json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}), encoding="utf-8")
        for label, src in [
            ("nb-mpl", "import matplotlib.pyplot as plt\nplt.style.use('dark_background')"),
            ("nb-plotly", "fig.update_layout(template='plotly_dark')"),
            ("nb-html-magic", "%%html\n<style>@media (prefers-color-scheme: dark) { body { color: #fff; } }</style>"),
            ("nb-html-call", 'HTML("<div data-theme=\\"dark\\">x</div>")'),
        ]:
            res = run_guard({
                "tool_name": "NotebookEdit",
                "cwd": str(repo),
                "tool_input": {"notebook_path": str(nb_file), "new_source": src},
            }, home, repo)
            assert_deny(label, res)
        assert_allow("nb-clean", run_guard({
            "tool_name": "NotebookEdit",
            "cwd": str(repo),
            "tool_input": {"notebook_path": str(nb_file), "new_source": "plt.style.use('seaborn-v0_8-whitegrid')"},
        }, home, repo))
        nb_json = json.dumps({"cells": [{"cell_type": "code", "source": ["fig.update_layout(template='plotly_dark')\n"]}], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
        assert_deny("nb-write-json", run_guard(write_payload(nb_file, nb_json, repo), home, repo), "plotly_dark")

        # 3. Diff-aware Edit, MultiEdit, and agy batched Edit (no cross-chunk cancellation).
        assert_allow("edit-unrelated", run_guard({
            "tool_name": "Edit",
            "cwd": str(repo),
            "tool_input": {
                "file_path": str(repo / "a.css"),
                "old_string": ".dark-mode { color: #fff; }",
                "new_string": ".dark-mode { color: #eee; }",
            },
        }, home, repo))
        assert_deny("edit-added-dark", run_guard({
            "tool_name": "Edit",
            "cwd": str(repo),
            "tool_input": {
                "file_path": str(repo / "a.css"),
                "old_string": "body { color: #111; }",
                "new_string": "body { color: #111; }\nhtml.dark { color: #eee; }",
            },
        }, home, repo))
        assert_deny("edit-batched-no-cancel", run_guard({
            "tool_name": "Edit",
            "cwd": str(repo),
            "tool_input": {
                "file_path": str(repo / "a.css"),
                "old_string": "data-theme=\"dark\"\nbody {}",
                "new_string": "data-theme=\"light\"\n@media (prefers-color-scheme: dark) {}",
                "edits": [
                    {"old_string": '[data-theme="dark"] { color: #fff; }', "new_string": ""},
                    {"old_string": "body {}", "new_string": "@media (prefers-color-scheme: dark) { body {} }"},
                ],
            },
        }, home, repo))
        assert_deny("multiedit-added", run_guard({
            "tool_name": "MultiEdit",
            "cwd": str(repo),
            "tool_input": {
                "file_path": str(repo / "a.tsx"),
                "edits": [{"old_string": "<div />", "new_string": '<div className="dark:bg-black" />'}],
            },
        }, home, repo))

        # 4. Zero false positives.
        allowed_writes = [
            ("cs-light", "a.css", ":root { color-scheme: light; }"),
            ("meta-light", "a.html", '<meta name="color-scheme" content="light">'),
            ("tokens-hex", "a.css", ":root { --brand-navy-dark: #0f172a; --text-dark: #111; }"),
            ("navy-banner", "a.css", ".navy-banner { background: #1f4e79; color: #fff; }\n.navy-banner img.logo { filter: brightness(0) invert(1); }"),
            ("compact-js", "a.ts", "const palette = {light:lightShade,dark:navyShade}; const c = flag?dark:light;"),
            ("a11y-media", "a.css", "@media (forced-colors: active) { a { color: LinkText; } }\n@media (prefers-contrast: more) { body { color: #000; } }"),
            ("non-ui-md", "README.md", "@media (prefers-color-scheme: dark) {} data-theme=\"dark\""),
            ("non-ui-json", "theme.json", '{"darkMode": "class"}'),
            ("vendor-nested", "site/vendor/lib.css", "@media (prefers-color-scheme: dark) {}"),
            ("dist-nested", "site/dist/app.css", "html.dark { color: #fff; }"),
            ("node-modules", "web/node_modules/pkg/index.js", "toggleDarkMode()"),
            ("py-tests-dir", "tests/ui_helper.py", 'template="plotly_dark"'),
            ("py-test-prefix", "test_charts.py", "plt.style.use('dark_background')"),
            ("py-test-suffix", "charts_test.py", "alt.themes.enable('dark')"),
            ("py-selftest", "charts-selftest.py", 'template="plotly_dark"'),
            ("py-lint-pre", "lint_charts.py", "plt.style.use('dark_background')"),
            ("py-lint-suf", "charts_lint.py", 'template="plotly_dark"'),
        ]
        for label, fname, body in allowed_writes:
            assert_allow(label, run_guard(write_payload(repo / fname, body, repo), home, repo))

        # Self-block exemption (both real path and worktree copy basename).
        assert_allow("self-path", run_guard(write_payload(HOOK, "plotly_dark\ndark_background", repo), home, repo))
        wt_copy = tmp / "wt" / "hooks" / "light-mode-only.py"
        assert_allow("self-basename", run_guard(write_payload(wt_copy, '"plotly_dark"\n"dark_background"', repo), home, repo))

        # 5. Config resolution (outside cwd) & ratchet.
        dark_css = "@media (prefers-color-scheme: dark) { body { color: #fff; } }"
        hr_repo = repo / ".handrail.toml"
        hr_user = home / ".handrail.toml"

        hr_repo.write_text("[rules]\nlight_mode_only = false\n", encoding="utf-8")
        assert_deny("ratchet-repo-cannot-disable", run_guard(write_payload(repo / "x.css", dark_css, outside), home, outside))

        hr_repo.write_text('[light_mode_only]\nallow_dark_mode = "false"\n', encoding="utf-8")
        assert_deny("strict-bool-string-false", run_guard(write_payload(repo / "x.css", dark_css, outside), home, outside))

        hr_repo.write_text("[light_mode_only]\nallow_dark_mode = true\n", encoding="utf-8")
        assert_allow("repo-allow-dark-mode-outside-cwd", run_guard(write_payload(repo / "x.css", dark_css, outside), home, outside))

        hr_repo.write_text('[light_mode_only]\nallow_paths = ["legacy/*.css", "demos/dark/"]\n', encoding="utf-8")
        assert_allow("allow-paths-glob", run_guard(write_payload(repo / "legacy" / "a.css", dark_css, outside), home, outside))
        assert_allow("allow-paths-prefix", run_guard(write_payload(repo / "demos" / "dark" / "b.tsx", "toggleDarkMode()", outside), home, outside))
        assert_deny("allow-paths-nonmatch", run_guard(write_payload(repo / "src" / "c.css", dark_css, outside), home, outside))

        hr_repo.write_text('[light_mode_only]\nallow_paths = [123, ""]\n', encoding="utf-8")
        mal_res = run_guard(write_payload(repo / "src" / "c.css", dark_css, outside), home, outside)
        assert_deny("malformed-allow-paths", mal_res)
        cases += 1
        if "handrail:" not in mal_res.stderr:
            failures.append(f"malformed-allow-paths: expected stderr warning, got {mal_res.stderr!r}")

        hr_repo.write_text('[light_mode_only]\nallow_paths = "not-a-list"\n', encoding="utf-8")
        bad_list_res = run_guard(write_payload(repo / "src" / "c.css", dark_css, outside), home, outside)
        assert_deny("non-list-allow-paths", bad_list_res)
        cases += 1
        if "allow_paths must be a list" not in bad_list_res.stderr:
            failures.append(f"non-list-allow-paths: expected stderr warning, got {bad_list_res.stderr!r}")

        hr_repo.write_text("[broken toml\n", encoding="utf-8")
        for fp_label, fp_name, fp_body in [("fastpath-skip-ext", "notes.md", dark_css), ("fastpath-clean-ui", "clean.css", "body { color: #111; }")]:
            fp_res = run_guard(write_payload(repo / fp_name, fp_body, repo), home, repo)
            assert_allow(fp_label, fp_res)
            cases += 1
            if fp_res.stderr:
                failures.append(f"{fp_label}: fast path should skip handrail_config.load, got stderr={fp_res.stderr!r}")

        hr_repo.unlink()
        hr_user.write_text("[rules]\nlight_mode_only = false\n", encoding="utf-8")
        assert_allow("user-can-disable", run_guard(write_payload(repo / "x.css", dark_css, repo), home, repo))
        hr_user.unlink()

        # 6. End-to-end Antigravity CLI dispatch via agy/hook.py.
        agy_w = run_agy({
            "conversationId": "lmo-1", "cwd": str(repo),
            "toolCall": {"name": "write_file", "args": {"Path": "app.css", "Content": dark_css}},
        }, home, repo)
        cases += 1
        agy_w_doc = json.loads(agy_w.stdout) if agy_w.stdout.strip() else {}
        if agy_w_doc.get("decision") != "deny":
            failures.append(f"agy-write_file: expected deny, got {agy_w.stdout!r}")

        agy_e = run_agy({
            "conversationId": "lmo-2", "cwd": str(repo),
            "toolCall": {"name": "edit_file", "args": {
                "Path": "app.css",
                "Edits": [
                    {"Target": '[data-theme="dark"] { color: #fff; }', "Replacement": ""},
                    {"Target": "body {}", "Replacement": "html.dark { color: #fff; }"},
                ],
            }},
        }, home, repo)
        cases += 1
        agy_e_doc = json.loads(agy_e.stdout) if agy_e.stdout.strip() else {}
        if agy_e_doc.get("decision") != "deny":
            failures.append(f"agy-edit_file-edits: expected deny, got {agy_e.stdout!r}")

    if failures:
        print(f"light-mode-only: {len(failures)}/{cases} FAILED")
        for f in failures:
            print("  FAIL:", f)
        sys.exit(1)
    print(f"light-mode-only: all {cases} checks pass")


if __name__ == "__main__":
    main()
