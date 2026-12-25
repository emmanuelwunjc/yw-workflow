#!/usr/bin/env python3
"""Generate and reverse-sync agy global rules from the owner's Claude rules.

Reads the files named in harness.json, drops Claude-only blocks with invisible
anchors, and writes <rules_dir>/yw-owner-NN.md files under agy's per-file byte
limit. Supports fence-aware splitting, idempotent atomic writes, and lossless
agy -> cc reassembly when a generated rule file is edited directly.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
PREFIX = "yw-owner-"
HEADER = "---\ntrigger: always_on\n---\n\n"
PREAMBLE_START = "<!-- yw-sync:preamble-start -->"
PREAMBLE_END = "<!-- yw-sync:preamble-end -->"
SOURCE_START_RE = re.compile(
    r"<!-- yw-sync:source=(.+?) -->\n(.*?)<!-- yw-sync:source-end -->\n?",
    re.DOTALL,
)
DROP_ANCHOR_RE = re.compile(r"^<!-- yw-sync:dropped=(\d+) -->$", re.MULTILINE)
HEADING_RE = re.compile(r"^#{1,3} ")


def expand_path(raw):
    """Expand ${REPO_ROOT} and ~ in a configured path string."""
    text = str(raw).replace("${REPO_ROOT}", str(REPO_ROOT))
    return Path(text).expanduser()


def _drop_blocks_impl(text, starts, emit_anchors=False):
    """Remove each list item or paragraph starting with any prefix in `starts`.

    A block ends at a blank line, a heading, or the next line that is not
    indented deeper than its first line.
    """
    out, missing, dropped = [], set(starts), []
    skip, current = None, []
    for line in text.splitlines():
        hit = next((s for s in starts if line.startswith(s)), None)
        if hit:
            if skip is not None:
                dropped.append("\n".join(current))
                current = []
            missing.discard(hit)
            skip = len(line) - len(line.lstrip())
            current = [line]
            if emit_anchors:
                out.append(f"<!-- yw-sync:dropped={len(dropped)} -->")
            continue
        if skip is not None:
            if line.strip() and len(line) - len(line.lstrip()) > skip:
                current.append(line)
                continue
            dropped.append("\n".join(current))
            current = []
            skip = None
        out.append(line)
    if skip is not None:
        dropped.append("\n".join(current))
    result = "\n".join(out) + ("\n" if text.endswith("\n") or out else "")
    return result, missing, dropped


def drop_blocks(text, starts):
    """Remove each list item or paragraph beginning with one of `starts`."""
    kept, missing, _ = _drop_blocks_impl(text, starts, emit_anchors=False)
    return kept, missing


def drop_blocks_anchored(text, starts):
    """Drop blocks like drop_blocks() while recording anchors and original text."""
    return _drop_blocks_impl(text, starts, emit_anchors=True)


def _fence_delta(line, fence_len, fence_char):
    """Update Markdown code fence state for one line."""
    stripped = line.lstrip()
    if not stripped:
        return fence_len, fence_char
    ch = stripped[0]
    if ch not in ("`", "~"):
        return fence_len, fence_char
    run = len(stripped) - len(stripped.lstrip(ch))
    if run < 3:
        return fence_len, fence_char
    if fence_len == 0:
        # Opening backtick fence cannot have backticks in its info string.
        if ch == "`" and "`" in stripped[run:]:
            return 0, ""
        return run, ch
    if ch == fence_char and run >= fence_len and not stripped[run:].strip():
        return 0, ""
    return fence_len, fence_char


def _split_blocks(text):
    """Split markdown text on level 1-3 headings outside fenced code blocks."""
    blocks, current = [], []
    fence_len, fence_char = 0, ""
    for line in text.splitlines(keepends=True):
        if fence_len == 0 and HEADING_RE.match(line) and current:
            blocks.append("".join(current))
            current = [line]
        else:
            current.append(line)
        fence_len, fence_char = _fence_delta(line, fence_len, fence_char)
    if current:
        blocks.append("".join(current))
    return blocks or [""]


def split(text, limit):
    """Cut at non-fenced headings so each piece is at most `limit` UTF-8 bytes."""
    pieces = [""]
    for block in _split_blocks(text):
        if len(block.encode("utf-8")) > limit:
            raise SystemExit(f"one section is over {limit} bytes: {block[:60]!r}")
        if pieces[-1] and len((pieces[-1] + block).encode("utf-8")) > limit:
            pieces.append("")
        pieces[-1] += block
    return pieces


def generate(conf, anchored=True, source_overrides=None):
    """Render all yw-owner-NN.md rule files from configured Claude sources."""
    rules_cfg = conf["rules"]
    preamble_path = Path(rules_cfg["preamble"])
    if not preamble_path.is_absolute():
        preamble_path = HERE / preamble_path
    preamble_text = preamble_path.read_text(encoding="utf-8").rstrip("\n")
    if anchored:
        body = f"{PREAMBLE_START}\n{preamble_text}\n{PREAMBLE_END}\n"
    else:
        body = preamble_text + "\n"

    drops = list(rules_cfg.get("drop") or [])
    replaces = dict(rules_cfg.get("replace") or {})
    missing = set(drops)
    for source in rules_cfg["sources"]:
        if source_overrides is not None and source in source_overrides:
            text = source_overrides[source]
        else:
            src_path = expand_path(source)
            if not src_path.is_file():
                raise SystemExit(f"missing rule source file: {src_path}")
            text = src_path.read_text(encoding="utf-8")
        if anchored:
            kept, not_found, _ = drop_blocks_anchored(text, drops)
        else:
            kept, not_found = drop_blocks(text, drops)
        missing -= set(drops) - not_found
        for old, new in replaces.items():
            kept = kept.replace(old, new)
        if anchored:
            body += (
                f"\n# Rules from {source}\n\n"
                f"<!-- yw-sync:source={source} -->\n"
                f"{kept}"
                f"<!-- yw-sync:source-end -->\n"
            )
        else:
            body += f"\n# Rules from {source}\n\n{kept}"
    if missing:
        raise SystemExit(
            f"drop entries match no source line, update harness.json: {sorted(missing)}"
        )
    limit = rules_cfg["max_bytes"] - len(HEADER.encode("utf-8"))
    return [HEADER + p for p in split(body, limit)]


def _strip_frontmatter(text):
    if text.startswith(HEADER):
        return text[len(HEADER):]
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5:].lstrip("\n")
    return text


def reassemble(agy_files, conf):
    """Reconstruct source Claude rule files from edited yw-owner-NN.md chunks.

    Returns {source_spec: restored_text} or None when markers are missing or
    anchors cannot be restored cleanly against the current source files.
    """
    if not agy_files:
        return None
    rules_cfg = conf["rules"]
    drops = list(rules_cfg.get("drop") or [])
    replaces = dict(rules_cfg.get("replace") or {})
    combined = "".join(_strip_frontmatter(content) for _, content in sorted(agy_files))
    found = {}
    for m in SOURCE_START_RE.finditer(combined):
        src_key = m.group(1)
        if src_key in found:
            return None
        found[src_key] = m.group(2)
    restored = {}
    for source in rules_cfg["sources"]:
        if source not in found:
            return None
        src_path = expand_path(source)
        if not src_path.is_file():
            return None
        orig = src_path.read_text(encoding="utf-8")
        _, _, dropped = drop_blocks_anchored(orig, drops)
        body = found[source]
        for old, new in replaces.items():
            body = body.replace(new, old)
        bad_anchor = False
        seen_anchors = set()

        def _restore(match):
            nonlocal bad_anchor
            idx = int(match.group(1))
            if 0 <= idx < len(dropped) and idx not in seen_anchors:
                seen_anchors.add(idx)
                return dropped[idx]
            bad_anchor = True
            return match.group(0)

        body = DROP_ANCHOR_RE.sub(_restore, body)
        if bad_anchor or seen_anchors != set(range(len(dropped))):
            return None
        if orig.endswith("\n") and not body.endswith("\n"):
            body += "\n"
        restored[source] = body
    return restored


def _atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-rules-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write(conf):
    """Write generated rule chunks idempotently, preserving unchanged mtimes."""
    target = expand_path(conf["rules"]["rules_dir"])
    files = generate(conf)
    target.mkdir(parents=True, exist_ok=True)
    wanted = {f"{PREFIX}{n:02d}.md": content for n, content in enumerate(files, 1)}
    for old in list(target.glob(PREFIX + "*.md")):
        if old.name not in wanted:
            old.unlink()
    paths = []
    for name, content in wanted.items():
        path = target / name
        if not (path.exists() and path.read_text(encoding="utf-8") == content):
            _atomic_write(path, content)
        paths.append(path)
    return paths


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # it prints paths
    config = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "harness.json"
    for path in write(json.loads(config.read_text(encoding="utf-8"))):
        print(f"{path} ({path.stat().st_size} bytes)")
