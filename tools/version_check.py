"""Compare the plugin version against trunk or the latest tag.

tools/check-repo.py runs these checks on .claude-plugin/plugin.json.
Self-test: hooks/tests/check-repo-version-selftest.py.
"""


def parts(version):
    """Return numeric dot-separated version parts as a tuple of ints."""
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def branch_version_check(version, base):
    """Compare branch `version` against trunk `base`, returning (label, ok)."""
    if not base:
        return "version %s is ahead of main's <unknown>" % (version or "<missing>"), False
    if not version:
        return "version is missing (main's %s): bump it" % base, False
    vp, bp = parts(version), parts(base)
    if vp > bp:
        return "version %s is ahead of main's %s" % (version, base), True
    if vp == bp:
        return "version %s is the same as main's %s: bump it" % (version, base), False
    return "version %s is behind main's %s: bump it" % (version, base), False
