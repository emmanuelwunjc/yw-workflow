#!/usr/bin/env python3
"""Generate agy's global rules from the owner's Claude rules.

Reads the files named in harness.json, drops the Claude-only blocks, and writes
<rules_dir>/yw-owner-NN.md files that stay under agy's per-file size limit.
Run again after a source file changes: python3 agy/rules.py
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREFIX = "yw-owner-"
HEADER = "---\ntrigger: always_on\n---\n\n"


def drop_blocks(text, starts):
    """Remove each list item or paragraph that begins with one of `starts`.

    A block ends at a blank line, a heading, or the next line that is not
    indented deeper than its first line.
    """
    out, missing, skip = [], set(starts), None
    for line in text.splitlines():
        hit = next((s for s in starts if line.startswith(s)), None)
        if hit:
            missing.discard(hit)
            skip = len(line) - len(line.lstrip())
            continue
        if skip is not None:
            if line.strip() and len(line) - len(line.lstrip()) > skip:
                continue
            skip = None
        out.append(line)
    return "\n".join(out) + "\n", missing


def split(text, limit):
    """Cut at headings so that each piece is at most `limit` bytes."""
    pieces = [""]
    for block in re.split(r"(?m)^(?=#{1,3} )", text):
        if len(block.encode()) > limit:
            raise SystemExit(f"one section is over {limit} bytes: {block[:60]!r}")
        if len((pieces[-1] + block).encode()) > limit:
            pieces.append("")
        pieces[-1] += block
    return pieces


def generate(conf):
    rules = conf["rules"]
    body = (HERE / rules["preamble"]).read_text(encoding="utf-8") + "\n"
    missing = set(rules["drop"])
    for source in rules["sources"]:
        text = Path(source).expanduser().read_text(encoding="utf-8")
        kept, not_found = drop_blocks(text, rules["drop"])
        missing -= set(rules["drop"]) - not_found
        for old, new in rules["replace"].items():
            kept = kept.replace(old, new)
        body += f"\n# Rules from {source}\n\n{kept}"
    if missing:
        raise SystemExit(f"drop entries match no source line, update harness.json: {sorted(missing)}")
    return [HEADER + p for p in split(body, rules["max_bytes"] - len(HEADER))]


def write(conf):
    target = Path(conf["rules"]["rules_dir"]).expanduser()
    files = generate(conf)
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob(PREFIX + "*.md"):
        old.unlink()
    written = []
    for n, content in enumerate(files, 1):
        path = target / f"{PREFIX}{n:02d}.md"
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    config = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "harness.json"
    for path in write(json.loads(config.read_text(encoding="utf-8"))):
        print(f"{path} ({path.stat().st_size} bytes)")
