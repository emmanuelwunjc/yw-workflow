#!/usr/bin/env python3
"""Validate x.y.zz git release tags and classify tag-only vs release bumps.

Format for new tags (`vX.Y.ZZ`):
- Leading lowercase `v`.
- Major `X` and minor `Y`: `0` or a positive integer with no leading zero.
- Patch `ZZ`: exactly two ASCII digits (`00` through `99`).

Subcommands:
- `check <tag>`: prints `ok` and exits 0 for valid `vX.Y.ZZ`; otherwise prints
  `invalid version: <tag>` to stderr and exits 1.
- `decide --new <tag> [--prev <tag>]`: validates `--new` as `vX.Y.ZZ` and
  optional `--prev` as `v?<n>.<n>.<n>` compared numerically as three integers.
  Prints `release` when no `--prev` is given or when major/minor increases,
  prints `tag-only` when only patch increases, and exits 1 when `--new` is
  invalid, `--prev` is invalid, or `--new` is not greater than `--prev`.

Self-test: hooks/tests/release-version-selftest.py.
"""
import argparse
import re
import sys
from typing import Optional, Sequence, Tuple

STRICT_TAG_RE = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.([0-9]{2})")
PREV_TAG_RE = re.compile(r"v?([0-9]+)\.([0-9]+)\.([0-9]+)")

VersionTuple = Tuple[int, int, int]


def parse_strict(tag: str) -> Optional[VersionTuple]:
    """Parse a strict `vX.Y.ZZ` tag into `(major, minor, patch)`, or None."""
    match = STRICT_TAG_RE.fullmatch(tag)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_prev(tag: str) -> Optional[VersionTuple]:
    """Parse a previous tag (`vX.Y.ZZ` or legacy `v?<n>.<n>.<n>`), or None."""
    match = PREV_TAG_RE.fullmatch(tag)
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def cmd_check(tag: str) -> int:
    """Validate one tag against the strict `vX.Y.ZZ` format."""
    if parse_strict(tag) is None:
        sys.stderr.write(f"invalid version: {tag}\n")
        return 1
    sys.stdout.write("ok\n")
    return 0


def cmd_decide(new_tag: str, prev_tag: Optional[str]) -> int:
    """Decide whether `new_tag` cuts a GitHub Release or stays tag-only."""
    new_parts = parse_strict(new_tag)
    if new_parts is None:
        sys.stderr.write(f"invalid version: {new_tag}\n")
        return 1
    if prev_tag is None:
        sys.stdout.write("release\n")
        return 0
    prev_parts = parse_prev(prev_tag)
    if prev_parts is None:
        sys.stderr.write(f"invalid version: {prev_tag}\n")
        return 1
    if new_parts <= prev_parts:
        sys.stderr.write(
            f"new tag {new_tag} is not greater than previous tag {prev_tag}\n"
        )
        return 1
    if new_parts[:2] > prev_parts[:2]:
        sys.stdout.write("release\n")
        return 0
    sys.stdout.write("tag-only\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate x.y.zz git release tags and decide release action."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser(
        "check",
        help="Validate a tag against strict vX.Y.ZZ format.",
    )
    check_parser.add_argument("tag", help="Tag name to validate, e.g. v3.2.00.")

    decide_parser = subparsers.add_parser(
        "decide",
        help="Print release or tag-only for a new tag relative to previous tag.",
    )
    decide_parser.add_argument(
        "--new",
        dest="new_tag",
        required=True,
        help="New tag to validate and classify, e.g. v3.2.01.",
    )
    decide_parser.add_argument(
        "--prev",
        dest="prev_tag",
        default=None,
        help="Previous highest tag (vX.Y.ZZ or legacy v?<n>.<n>.<n>).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "check":
        return cmd_check(args.tag)
    if args.command == "decide":
        return cmd_decide(args.new_tag, args.prev_tag)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
