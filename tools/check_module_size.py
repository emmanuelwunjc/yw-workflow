#!/usr/bin/env python3
"""CI and local check enforcing module size limits on changed code files."""
import argparse
from pathlib import Path
import subprocess
import sys

HOOKS_DIR = Path(__file__).resolve().parent.parent / "hooks"
sys.path.insert(0, str(HOOKS_DIR))
import handrail_config  # noqa: E402
import module_size_lib  # noqa: E402
import size_exemption  # noqa: E402

_REGULAR_GIT_MODES = frozenset({"100644", "100755"})
_MODE_KINDS = {
    "120000": "symlink",
    "040000": "directory",
    "160000": "submodule",
}


def _mode_kind(mode: str) -> str:
    return _MODE_KINDS.get(mode, "non-regular entry")


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
    )


def _resolve_repo_root(raw_root: str) -> Path:
    if raw_root:
        return Path(raw_root).resolve()
    done = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if done.returncode != 0 or not done.stdout.strip():
        raise RuntimeError("not inside a git repository")
    return Path(done.stdout.strip()).resolve()


def _detect_renames(repo_root: Path, base: str, head: str) -> dict:
    proc = _run_git(repo_root, "diff", "-z", "-M", "--diff-filter=R", "--name-status", base, head)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git diff rename detection failed: {err or proc.returncode}")
    parts = proc.stdout.decode("utf-8", errors="replace").split("\x00")
    renames = {}
    i = 0
    while i < len(parts):
        status = parts[i]
        if not status:
            i += 1
            continue
        if status.startswith("R"):
            if i + 2 >= len(parts):
                raise RuntimeError("malformed NUL-delimited rename record from git diff")
            old_path = module_size_lib.normalize_rel_path(parts[i + 1])
            new_path = module_size_lib.normalize_rel_path(parts[i + 2])
            renames[new_path] = old_path
            i += 3
        else:
            i += 1
    return renames


def _changed_files_from_git(repo_root: Path, base: str, head: str) -> list:
    proc = _run_git(repo_root, "diff", "-z", "--diff-filter=d", "--name-only", base, head)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git diff failed: {err or proc.returncode}")
    raw = proc.stdout.decode("utf-8", errors="replace").split("\x00")
    return [module_size_lib.normalize_rel_path(p) for p in raw if p]


def _inspect_git_policy_tree(repo_root: Path, ref: str) -> dict:
    """Return {filename: git_mode} for root policy entries at ref via git ls-tree."""
    found = {}
    for fname in module_size_lib.POLICY_FILES:
        proc = _run_git(repo_root, "ls-tree", "-z", ref, "--", fname)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"git ls-tree {ref} -- {fname} failed: {err or proc.returncode}")
        if not proc.stdout:
            continue
        records = [r for r in proc.stdout.decode("utf-8", errors="replace").split("\x00") if r]
        if len(records) != 1:
            raise RuntimeError(f"unexpected git ls-tree output for {ref}:{fname}")
        meta, sep, path = records[0].partition("\t")
        parts = meta.split(" ")
        if not sep or len(parts) < 3 or path != fname:
            raise RuntimeError(f"malformed git ls-tree record for {ref}:{fname}")
        found[fname] = parts[0]
    return found


def _validate_head_policy(repo_root: Path, head: str) -> None:
    """Validate HEAD policy files strictly without using any values from HEAD."""
    module_size_lib.load_module_size_config(repo_root, strict=True)
    head_modes = _inspect_git_policy_tree(repo_root, head)
    for fname, mode in head_modes.items():
        if mode not in _REGULAR_GIT_MODES:
            raise module_size_lib.ModuleSizeConfigError(
                f"policy file {fname} at {handrail_config.safe_path(head)} has non-regular "
                f"git mode {mode} ({_mode_kind(mode)}); replace it with a regular file"
            )


def _load_base_policy(repo_root: Path, base: str) -> module_size_lib.ModuleSizeConfig:
    """Load policy config from the --base git commit using ls-tree + show."""
    base_modes = _inspect_git_policy_tree(repo_root, base)
    for fname, mode in base_modes.items():
        if mode not in _REGULAR_GIT_MODES:
            raise module_size_lib.ModuleSizeConfigError(
                f"base policy file {fname} has non-regular git mode {mode} ({_mode_kind(mode)})"
            )
    handrail_present = [n for n in handrail_config.BASENAMES if n in base_modes]
    if len(handrail_present) > 1:
        raise module_size_lib.ModuleSizeConfigError(
            f"ambiguous handrail config at {handrail_config.safe_path(base)}"
        )

    handrail_blobs = {}
    doc_texts = {}
    for fname in base_modes:
        proc = _run_git(repo_root, "show", f"{base}:{fname}")
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"git show {base}:{fname} failed: {err or proc.returncode}")
        if fname in handrail_config.BASENAMES:
            handrail_blobs[fname] = proc.stdout
        else:
            doc_texts[fname] = proc.stdout.decode("utf-8", errors="replace")

    return module_size_lib.build_module_size_config(
        handrail_blobs,
        doc_texts,
        source_label=handrail_config.safe_path(base),
        strict=True,
    )


def check_module_sizes(
    repo_root: Path,
    base: str,
    head: str = "HEAD",
    files: list = None,
) -> tuple:
    """Return (errors, warnings, checked_count) for changed code files against base.

    Each error is (path, message, whether a reviewer can lift it).
    """
    verify = _run_git(repo_root, "cat-file", "-e", f"{base}^{{commit}}")
    if verify.returncode != 0:
        raise RuntimeError(
            f"base commit {base!r} is missing in {repo_root} "
            "(fetch base history before running check_module_size)"
        )

    _validate_head_policy(repo_root, head)

    warnings = []
    try:
        size_cfg = _load_base_policy(repo_root, base)
    except module_size_lib.ModuleSizeConfigError as exc:
        warnings.append(
            f"Module size warning: invalid base policy at {handrail_config.safe_path(base)} "
            f"({exc}); falling back to built-in default limits."
        )
        size_cfg = module_size_lib.ModuleSizeConfig()

    renames = _detect_renames(repo_root, base, head)
    candidates = files if files is not None else _changed_files_from_git(repo_root, base, head)

    errors = []
    checked = 0
    seen = set()
    for raw in candidates:
        rel_path = module_size_lib.normalize_rel_path(raw)
        if not rel_path or rel_path in seen:
            continue
        seen.add(rel_path)
        if not module_size_lib.is_code_file(rel_path):
            continue
        abs_path = repo_root / rel_path
        if abs_path.is_symlink() or not abs_path.is_file():
            continue

        checked += 1
        new_text = abs_path.read_text(encoding="utf-8", errors="replace")
        new_lines = module_size_lib.count_lines(new_text)
        old_rel = renames.get(rel_path, rel_path)

        exists = _run_git(repo_root, "cat-file", "-e", f"{base}:{old_rel}")
        if exists.returncode == 0:
            old_proc = _run_git(repo_root, "show", f"{base}:{old_rel}")
            if old_proc.returncode != 0:
                err = old_proc.stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"git show {base}:{old_rel} failed: {err}")
            old_lines = module_size_lib.count_lines(
                old_proc.stdout.decode("utf-8", errors="replace")
            )
            is_new = False
        else:
            old_lines = 0
            is_new = True

        exempt = size_cfg.is_exempt(rel_path) or (
            rel_path in renames and size_cfg.is_exempt(renames[rel_path])
        )
        decision = module_size_lib.evaluate_change(
            rel_path,
            old_lines,
            new_lines,
            is_new=is_new,
            config=size_cfg,
            legacy_exempt_override=exempt,
        )
        if not decision.allowed:
            errors.append((rel_path, decision.message, decision.can_exempt))
        elif decision.action == "warn" and decision.message:
            warnings.append(decision.message)

    return errors, warnings, checked


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main", help="Base commit/ref (default: origin/main)")
    parser.add_argument("--head", default="HEAD", help="Head commit/ref (default: HEAD)")
    parser.add_argument("--files-from", default="", help="Newline-delimited changed file list")
    parser.add_argument("--repo-root", default="", help="Repository root path")
    parser.add_argument("--pr", default="", help="Pull request number, to read a size exemption")
    parser.add_argument("--repo", default="", help="owner/name of the pull request's repository")
    parser.add_argument("--reviewed-head", default="", help="Head commit of the pull request event")
    parser.add_argument("paths", nargs="*", help="Optional explicit repo-relative paths")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    files = None
    if args.files_from:
        list_path = Path(args.files_from)
        if not list_path.is_file():
            print(f"error: --files-from path does not exist: {list_path}", file=sys.stderr)
            return 1
        lines = [
            ln.strip() for ln in list_path.read_text(encoding="utf-8").splitlines() if ln.strip()
        ]
        if not lines:
            print("module-size: no changed files to check")
            return 0
        files = lines
    elif args.paths:
        files = list(args.paths)

    try:
        repo_root = _resolve_repo_root(args.repo_root)
        errors, warnings, checked = check_module_sizes(
            repo_root, args.base, head=args.head, files=files
        )
    except (RuntimeError, module_size_lib.ModuleSizeConfigError) as exc:
        print(f"module-size error: {exc}", file=sys.stderr)
        return 1

    for warn in warnings:
        print(warn)
    accepted = {}
    asked = args.pr and args.repo and args.reviewed_head
    if asked and any(can_exempt for _, _, can_exempt in errors):
        accepted = size_exemption.exempt_paths(args.repo, args.pr, args.reviewed_head)
    refused = []
    for path, message, can_exempt in errors:
        if can_exempt and path in accepted:
            print(f"size exemption accepted: {path} | {accepted[path]}")
        else:
            refused.append(message)
    if refused:
        for err in refused:
            print(err, file=sys.stderr)
        return 1
    print(f"module-size: {checked} code file(s) checked, all within policy")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # printed text that was read is UTF-8 on every computer
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
