# Release Tag Versioning (`x.y.zz`)

This standard governs git release tags across repositories hardened with `yw-workflow`.

## Format

Every new git release tag uses the strict `vX.Y.ZZ` form:

- Leading lowercase `v`.
- Major `X` and minor `Y`: `0` or a positive integer with no leading zero.
- Patch `ZZ`: exactly two zero-padded ASCII digits from `00` to `99`.

Valid examples: `v0.1.00`, `v3.2.00`, `v3.10.05`, `v4.0.00`.

Invalid examples:

- `v3.02.00` (leading zero in minor)
- `v3.2.1` (one-digit patch)
- `v3.2.001` (three-digit patch)
- `v3.2.100` (patch above `99`)
- `3.2.00` (missing leading `v`)

## Core Rules

1. **Git tags only.** This format applies strictly to git tags. Package and plugin manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `.claude-plugin/plugin.json`) keep standard SemVer because package registries and SemVer parsers reject zero-padded numeric patch fields.
2. **Natural progression.** Advance versions strictly upward as work ships (`v0.1.00`, `v0.2.00`, `v1.0.00`, and onward). Never pin a version number to a milestone codename, sprint number, or calendar label.
3. **Releases on `x` or `y` bumps; git tags only on `zz` bumps.**
   - Increasing `x` or `y` (or creating the first tag in a repo) publishes a GitHub Release (`release`), e.g. `v3.1.04 -> v3.2.00`, `v3.2.99 -> v3.3.00`, `v3.9.00 -> v3.10.00`, `v3.9.05 -> v4.0.00`, `v1.4.0 -> v1.5.00`.
   - Increasing only `zz` pushes a git tag only (`tag-only`) and skips creating a GitHub Release, e.g. `v3.2.00 -> v3.2.01`, `v1.4.0 -> v1.4.01`, `1.41.23 -> v1.41.24`.
4. **Private repos and Releases stay private.** Keep private repositories private. GitHub Releases inside a private repository stay private to repository members; never change repository visibility to publish a release.

## Helper CLI (`tools/release_version.py`)

`tools/release_version.py` (Python 3.9+, standard library only) enforces the format and classifies each new tag:

```bash
# Validate one tag against strict vX.Y.ZZ (prints "ok" or exits 1)
python3 tools/release_version.py check v3.2.00

# Classify a new tag relative to the previous highest tag
python3 tools/release_version.py decide --new v3.2.00 --prev v3.1.04   # prints: release
python3 tools/release_version.py decide --new v3.2.01 --prev v3.2.00   # prints: tag-only
python3 tools/release_version.py decide --new v3.2.00                  # prints: release (first tag)
```

`--new` and `check` accept only `vX.Y.ZZ`. `--prev` also accepts legacy `v?<n>.<n>.<n>` tags (such as `v1.4.0` or `1.41.23`) and compares versions numerically as three integers `(major, minor, patch)`. When `--new` is less than or equal to `--prev`, the command prints `new tag <new> is not greater than previous tag <prev>` to stderr and exits `1`.

### How Another Repo Gets the Helper

Other repositories obtain `tools/release_version.py` in one of two ways:

- **Vendored copy (recommended for self-contained workflows):** Copy `tools/release_version.py` from `emmanuelwunjc/yw-workflow` into `tools/release_version.py` in the target repo with executable permissions (`chmod +x tools/release_version.py`). Because it uses only the Python 3.9+ standard library, it runs with no extra installs or cross-repo checkout tokens.
- **Pinned workflow checkout:** Check out `emmanuelwunjc/yw-workflow` at a pinned tag or commit SHA into a subdirectory (such as `.yw-workflow`) during the release workflow and invoke `python3 .yw-workflow/tools/release_version.py`.

## GitHub Actions Workflow Example

This workflow validates every pushed `v*` tag, finds the highest previous version tag by numeric `(major, minor, patch)` order (rather than commit date or lexicographic order), and creates a GitHub Release only when `tools/release_version.py decide` prints `release`:

```yaml
name: Release

on:
  push:
    tags:
      - "v*"

permissions:
  contents: write

jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0

      - name: Validate tag and decide release action
        id: version
        env:
          NEW_TAG: ${{ github.ref_name }}
        run: |
          python3 tools/release_version.py check "$NEW_TAG"
          PREV_TAG=$(python3 - <<'PY'
          import os
          import subprocess
          import sys

          sys.path.insert(0, "tools")
          import release_version

          new_tag = os.environ["NEW_TAG"]
          tags = subprocess.run(
              ["git", "tag", "--list"],
              check=True,
              capture_output=True,
              encoding="utf-8",
          ).stdout.splitlines()
          candidates = []
          for tag in tags:
              if tag == new_tag:
                  continue
              parts = release_version.parse_prev(tag)
              if parts is not None:
                  candidates.append((parts, tag))
          if candidates:
              candidates.sort()
              print(candidates[-1][1])
          PY
          )
          if [ -n "$PREV_TAG" ]; then
            ACTION=$(python3 tools/release_version.py decide --new "$NEW_TAG" --prev "$PREV_TAG")
          else
            ACTION=$(python3 tools/release_version.py decide --new "$NEW_TAG")
          fi
          echo "action=$ACTION" >> "$GITHUB_OUTPUT"

      - name: Create GitHub Release
        if: steps.version.outputs.action == 'release'
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          NEW_TAG: ${{ github.ref_name }}
        run: gh release create "$NEW_TAG" --generate-notes
```

## Adoption Checklist

Use this checklist when moving an existing repo onto `x.y.zz` tags:

1. **Find the highest existing tag by numeric version order.** Compare all existing `v?<n>.<n>.<n>` tags by `(major, minor, patch)` integers so `v1.10.0` sorts above `v1.9.0` and bare tags like `1.41.23` sort properly beside `v`-prefixed tags.
2. **Choose the next `vX.Y.ZZ` tag strictly above it.** For example, above `v1.4.0` pick `v1.4.01` for a patch tag or `v1.5.00` for a minor release; above `1.41.23` pick `v1.41.24` for a patch tag or `v1.42.00` for a minor release.
3. **Do not retag old releases.** Leave every historical tag and release untouched; `tools/release_version.py decide --prev` reads legacy tags directly.
4. **Do not change repo visibility.** Private repositories and their GitHub Releases stay private.
5. **Keep manifests on standard SemVer.** Apply `vX.Y.ZZ` to git tags only and leave `package.json`, `pyproject.toml`, and plugin manifests untouched.
6. **Install the helper and workflow.** Add `tools/release_version.py` (mode `0755`) or pin `emmanuelwunjc/yw-workflow`, then add the tag workflow above after owner approval.
