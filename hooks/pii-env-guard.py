#!/usr/bin/env python3
"""PreToolUse hook (Write, Edit, NotebookEdit, Bash): block hardcoded PII,
secrets, cloud identifiers, and concrete sensitive env assignments.

Blocks newly added content containing:
  1. Real email addresses (allows RFC 2606 / placeholder domains: example.com,
     example.edu, example.org, example.net, localhost, invalid, test, example;
     standard noreply addresses; git SSH remotes).
  2. GCP billing account IDs (6-6-6 uppercase hex; allows 000000-000000-000000).
  3. Concrete GCP service account addresses (*.iam.gserviceaccount.com and
     *.gserviceaccount.com; allows ${VAR} / <placeholder> templates and
     placeholder project names like your-project or example-project).
  4. Private key headers (-----BEGIN ... PRIVATE KEY-----) and common raw API
     token prefixes (ghp_, gho_, ghs_, github_pat_, sk-, AIza, xoxb-, xoxp-,
     AKIA).
  5. Hardcoded concrete assignments to sensitive env keys (GCP_PROJECT,
     GCP_PROJECT_ID, BILLING_ACCOUNT, BILLING_ID, SERVICE_ACCOUNT, API_KEY,
     SECRET_KEY, AUTH_TOKEN, PASSWORD, and *_SECRET / *_TOKEN / *_API_KEY /
     *_PASSWORD keys) outside untracked .env / .env.local files. Allows
     placeholder values and $VAR / ${VAR} / ${{...}} expansions.

Diff-aware on Edit: compares matches in new_string against old_string so
leaving or removing existing lines passes.

Skips /tmp and /private/tmp scratch files and untracked .env / .env.local
files for direct file writes. Blocks staging or committing .env / .env.local
via git, and scans git/gh write commands plus their message files (-F,
--file, --body-file, --notes-file, --input) and Bash file redirects/heredocs.

Returns exit 0 with PreToolUse permissionDecision: "deny" JSON on stdout,
compatible with both Claude Code and agy hook translation. Block reasons name
only the matched categories and never echo raw matched values.

Config in .handrail.toml:
  [rules]
  pii_env_guard = true            # on by default; only ~/.handrail.toml may turn it off

  [pii_env_guard]
  allow_patterns = []             # optional regex list for verified non-sensitive constants

Known misses:
  - Writes made inside a script or interpreter call (e.g. python3 -c) with no
    shell redirect.
  - Files copied into the tree with cp or mv.
  - Message files named through variables that shell expansion resolves later.

Self-test: ./hooks/pii-env-guard-selftest.py
"""
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import handrail_config
except Exception:  # a missing or broken config must not disarm the guard
    handrail_config = None
try:
    import hook_io
except Exception:  # a hook copied without it must still guard
    hook_io = None

RULE = "pii_env_guard"
READ_LIMIT = 1_000_000
SCRATCH_DIRS = (Path("/tmp"), Path("/private/tmp"))

CATEGORY_LABELS = {
    "email_address": "real email address",
    "gcp_billing_id": "GCP billing account ID",
    "gcp_service_account": "concrete GCP service account address",
    "private_key_or_token": "private key header or API token",
    "hardcoded_env_assignment": "hardcoded sensitive environment variable assignment",
    "env_file_commit": "staging or committing a local .env file",
}

ALLOWED_EMAIL_DOMAINS = {
    "example.com", "example.edu", "example.org", "example.net",
    "localhost", "invalid", "test", "example",
}
ALLOWED_EMAIL_SUFFIXES = tuple("." + d for d in ALLOWED_EMAIL_DOMAINS)
ALLOWED_EXACT_EMAILS = {
    "noreply@github.com",
    "noreply@anthropic.com",
    "noreply@google.com",
}
GIT_SSH_HOSTS = {"github.com", "gitlab.com", "bitbucket.org"}

# Non-TLD file extensions that appear after @ in asset names (e.g. icon@2x.png).
NON_EMAIL_EXTENSIONS = {
    "png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "pdf", "json", "yaml",
    "yml", "toml", "js", "ts", "tsx", "jsx", "css", "scss", "html", "htm",
    "txt", "csv", "tsv", "xml", "sql", "log", "lock", "map", "bak", "tmp",
    "env", "woff", "woff2", "ttf", "eot", "mp4", "mp3", "wav", "zip", "gz",
    "tar", "whl", "pyc", "class", "java", "cpp", "hpp", "swift", "rb", "php",
    "cfg", "ini", "rst", "tex",
}

PLACEHOLDER_GCP_PROJECTS = {
    "your-project", "your-project-id", "example-project", "example-project-id",
    "my-project-id", "project-id", "placeholder-project", "placeholder",
    "example",
}

PLACEHOLDER_EXACT_VALUES = {
    "true", "false", "none", "null", "nil", "undefined", "string", "str",
    "int", "integer", "bool", "boolean", "number", "object", "array", "any",
    "required", "optional", "unset", "empty", "default", "todo", "tbd",
    "fixme", "changeme", "change-me", "change_me", "replace-me", "replace_me",
    "redacted", "placeholder", "example", "sample", "dummy", "fake", "test",
    "testing", "local", "localhost", "dev", "development", "staging", "prod",
    "production", "secret", "password", "token", "api_key", "apikey", "n/a",
    "na", "000000-000000-000000",
}
PLACEHOLDER_PREFIXES = (
    "your-", "your_", "my-", "my_", "example-", "example_", "sample-",
    "sample_", "placeholder-", "placeholder_", "dummy-", "dummy_", "fake-",
    "fake_", "test-", "test_", "replace-", "replace_", "insert-", "insert_",
    "enter-", "enter_", "set-", "set_", "put-", "put_", "change-", "change_",
)
PLACEHOLDER_SUFFIXES = (
    "-here", "_here", "-placeholder", "_placeholder", "-example", "_example",
    "-me", "_me",
)
TOKEN_PLACEHOLDER_MARKERS = (
    "placeholder", "example", "your_", "your-", "changeme", "replace_me",
    "replace-me", "redacted", "dummy",
)

EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"([A-Za-z0-9][A-Za-z0-9._%+-]{0,63})@"
    r"((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24})"
    r"(?![A-Za-z0-9])(?!\.[A-Za-z0-9])"
)
BILLING_ID_RE = re.compile(
    r"(?<![0-9A-Za-z-])([0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6})(?![0-9A-Za-z-])"
)
_SA_TEMPLATE_ATOM = (
    r"(?:\$\{[A-Za-z0-9_.-]+\}|\$[A-Za-z_][A-Za-z0-9_]*|<[A-Za-z0-9_.-]+>)"
)
SA_TEMPLATE_RE = re.compile(
    r"\$\{[A-Za-z0-9_.-]+\}|\$[A-Za-z_][A-Za-z0-9_]*|(?:^|[-_.])<[A-Za-z0-9_.-]+>(?:$|[-_.])"
)
SERVICE_ACCOUNT_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"((?:[A-Za-z0-9._-]|" + _SA_TEMPLATE_ATOM + r"){1,100})@"
    r"((?:[A-Za-z0-9-]|" + _SA_TEMPLATE_ATOM + r"){1,100}\.(?:iam\.)?gserviceaccount\.com)"
    r"(?![A-Za-z0-9])(?!\.[A-Za-z0-9])",
    re.I,
)
PRIVATE_KEY_RE = re.compile(
    r"-{5}\s*BEGIN\s+(?:[A-Z0-9]+\s+)*PRIVATE\s+KEY\s*-{5}", re.I
)
TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"ghp_[A-Za-z0-9_]{20,}|"
    r"gho_[A-Za-z0-9_]{20,}|"
    r"ghs_[A-Za-z0-9_]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{20,}|"
    r"AIza[0-9A-Za-z_-]{30,}|"
    r"xoxb-[0-9A-Za-z-]{20,}|"
    r"xoxp-[0-9A-Za-z-]{20,}|"
    r"AKIA[0-9A-Z]{16}"
    r")(?![A-Za-z0-9_])"
)
TOKEN_PREFIX_RE = re.compile(
    r"^(?:ghp_|gho_|ghs_|github_pat_|sk-(?:proj-|ant-|live-|test-)?|AIza|xoxb-|xoxp-|AKIA)"
)

SENSITIVE_KEY_PART = (
    r"(?:"
    r"(?:GCP|GOOGLE_CLOUD)_PROJECT(?:_ID)?|"
    r"(?:GCP_)?BILLING_(?:ACCOUNT(?:_ID)?|ID)|"
    r"(?:GCP_)?SERVICE_ACCOUNT(?:_EMAIL)?|"
    r"(?:[A-Z][A-Z0-9_]*_)?(?:API_KEY|SECRET_KEY|AUTH_TOKEN|ACCESS_TOKEN|PASSWORD|PASSWD)|"
    r"(?:[A-Z][A-Z0-9_]*_)?(?:SECRET|TOKEN)"
    r")"
)
QUOTED_ENV_RE = re.compile(
    r"""(?:^|[\s,{;("'])"""
    r"""(?:export\s+)?"""
    r"""["']?(?P<key>""" + SENSITIVE_KEY_PART + r""")["']?"""
    r"""\s*(?:(?<![=!<>])=(?!=)|:(?!:))\s*"""
    r"""(?P<quote>["'])(?P<val>[^"'\r\n]+)(?P=quote)""",
    re.MULTILINE,
)
UNQUOTED_SHELL_ENV_RE = re.compile(
    r"""(?:^|[\s;(&|"'])"""
    r"""(?:export\s+)?"""
    r"""(?P<key>""" + SENSITIVE_KEY_PART + r""")"""
    r"""=(?!=)"""
    r"""(?P<val>[^\s"'`$#;()&|<>\[\]{}\\,]+)"""
    r"""(?=$|[\s;#&|"')])""",
    re.MULTILINE,
)
UNQUOTED_YAML_ENV_RE = re.compile(
    r"""^[ \t-]*"""
    r"""(?P<key>""" + SENSITIVE_KEY_PART + r""")"""
    r""":[ \t]+"""
    r"""(?P<val>[^\s"'`$#()&|<>\[\]{},!*][^\s"'`$#()&|<>\[\]{},]*)"""
    r"""(?=[ \t]*(?:#.*)?$)""",
    re.MULTILINE,
)

LOCAL_ENV_RE = re.compile(r"^\.env(?:\.local|\.[A-Za-z0-9_-]+\.local)?$")

SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")
PREFIX_WORDS = {"env", "command", "time", "sudo", "nohup", "exec"}
ASSIGNMENT = re.compile(r"^\w+=")
GIT_WRITES = {"commit", "tag", "notes", "merge", "revert"}
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
GH_GROUPS = {"pr", "issue", "release", "gist"}
GH_WRITES = {"create", "edit", "comment", "review", "merge"}
GH_OPTS_WITH_VALUE = {"-R", "--repo"}
MESSAGE_FLAGS = {"-F", "--file", "-t", "--template", "--body-file", "--notes-file", "--input"}
FIELD_FILE = re.compile(r"=@(.+)$")
CAT_FILE = re.compile(r"\$\(\s*(?:cat\s+(?:--\s+)?|<\s*)(?:\"([^\"]+)\"|'([^']+)'|([^\s)]+))")
STDIN_FILE = re.compile(r"(?<![<\d])<\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s)<>|;&]+))")
CD_SHELL_PREFIXES = {"{", "!", "if", "then", "elif", "else", "while", "until", "do"}
CD_OPT_RE = re.compile(r"^-[LPe@]+$")
COMMAND_OPT_RE = re.compile(r"^-[pVv]+$")
SHELL_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
FD_DUP_TARGET_RE = re.compile(r"^(?:\d+-?|-)$")
FD_DUP_EXEMPT_RE = re.compile(r"^&(?:\d+-?|-)$")
REDIRECT_OP_RE = re.compile(r"^(?:\d*>>?[|!]?|&>>?[|!]?|<)")
REDIRECT_ONLY_RE = re.compile(r"^(?:\d*>>?[|!]?|&>>?[|!]?|>&|<)$")


def _is_scratch_path(path):
    if not path:
        return False
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, ValueError):
        return False
    return any(resolved.is_relative_to(d.resolve()) for d in SCRATCH_DIRS)


def is_local_env_path(path):
    """True for .env, .env.local, and .env.<name>.local; False for .env.example."""
    if not path:
        return False
    return bool(LOCAL_ENV_RE.match(Path(path).name))


def _native(path):
    return hook_io.native_path(path) if hook_io else path


def _resolve_path(path, cwd):
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path(cwd or os.getcwd()) / p
    return p


def _is_git_tracked(path, cwd):
    full = _resolve_path(path, cwd)
    parent = full.parent
    if not parent.exists():
        return False
    try:
        done = subprocess.run(
            ["git", "-C", str(parent), "ls-files", "--error-unmatch", "--", full.name],
            capture_output=True, text=True, errors="replace", timeout=5,
        )
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _is_untracked_env_file(path, cwd):
    return is_local_env_path(path) and not _is_git_tracked(path, cwd)


def _is_allowed_email(local, domain, full_text, end_pos):
    domain_l = domain.lower()
    local_l = local.lower()
    if domain_l == "gserviceaccount.com" or domain_l.endswith(".gserviceaccount.com"):
        return True  # classified by gcp_service_account instead
    tld = domain_l.rsplit(".", 1)[-1]
    if not (tld.isalpha() and 2 <= len(tld) <= 24) or tld in NON_EMAIL_EXTENSIONS:
        return True
    if domain_l in ALLOWED_EMAIL_DOMAINS or domain_l.endswith(ALLOWED_EMAIL_SUFFIXES):
        return True
    if f"{local_l}@{domain_l}" in ALLOWED_EXACT_EMAILS:
        return True
    if domain_l == "users.noreply.github.com":
        return True
    if local_l == "git" and (domain_l in GIT_SSH_HOSTS or full_text[end_pos:end_pos + 1] == ":"):
        return True
    return False


def _is_placeholder_service_account(local, host):
    host_l = host.lower()
    if host_l.endswith(".iam.gserviceaccount.com"):
        proj = host[:-len(".iam.gserviceaccount.com")]
    elif host_l.endswith(".gserviceaccount.com"):
        proj = host[:-len(".gserviceaccount.com")]
    else:
        proj = host
    if SA_TEMPLATE_RE.search(local) or SA_TEMPLATE_RE.search(proj):
        return True
    return proj.lower() in PLACEHOLDER_GCP_PROJECTS


def _is_placeholder_token(token):
    if token == "AKIAIOSFODNN7EXAMPLE":
        return True
    body = TOKEN_PREFIX_RE.sub("", token)
    alnum = [c.lower() for c in body if c.isalnum()]
    if len(set(alnum)) <= 1:
        return True
    low = body.lower()
    return any(marker in low for marker in TOKEN_PLACEHOLDER_MARKERS)


def _is_placeholder_env_value(key, val):
    v = val.strip()
    if len(v) < 4:
        return True
    if v.startswith("$") or "${" in v or "{{" in v or "<" in v and ">" in v:
        return True
    if re.search(r"%\([A-Za-z0-9_]+\)[a-z]|%[sd]|\{[A-Za-z0-9_.-]+\}", v):
        return True
    low = v.lower()
    key_l = key.lower()
    if low in (key_l, key_l.replace("_", "-")):
        return True
    if low in PLACEHOLDER_EXACT_VALUES:
        return True
    if low.startswith(PLACEHOLDER_PREFIXES) or low.endswith(PLACEHOLDER_SUFFIXES):
        return True
    alnum = [c for c in low if c.isalnum()]
    if not alnum or len(set(alnum)) <= 1:
        return True
    if re.fullmatch(r"[0-]+", v):
        return True
    if "@" in v:
        sa = SERVICE_ACCOUNT_RE.fullmatch(v)
        if sa and _is_placeholder_service_account(sa.group(1), sa.group(2)):
            return True
        em = EMAIL_RE.fullmatch(v)
        if em and _is_allowed_email(em.group(1), em.group(2), v, len(v)):
            return True
    return False


def _compile_allow_patterns(raw_patterns):
    compiled = []
    if not isinstance(raw_patterns, list):
        return compiled
    for item in raw_patterns:
        if not isinstance(item, str) or not item:
            continue
        try:
            compiled.append(re.compile(item))
        except re.error:
            sys.stderr.write("handrail: invalid regex in [pii_env_guard] allow_patterns, skipping\n")
    return compiled


def _allowed_by_config(text, allow_regexes):
    return any(p.search(text) for p in allow_regexes)


def _is_code_kwarg(text, pos):
    """True when pos sits unquoted inside a call's (...) argument list."""
    stack = []
    inner_stack = []
    in_quote = None
    inner_quote = None
    inner_escaped = False
    triple = False
    i = 0
    while i < pos:
        ch = text[i]
        if in_quote:
            if triple:
                if text[i:i + 3] == in_quote * 3:
                    in_quote = None
                    inner_quote = None
                    inner_escaped = False
                    inner_stack.clear()
                    triple = False
                    i += 3
                    continue
                if ch == "\\" and i + 1 < pos:
                    if text[i + 1] == in_quote:
                        if inner_quote is None:
                            inner_quote = in_quote
                            inner_escaped = True
                        elif inner_quote == in_quote and inner_escaped:
                            inner_quote = None
                            inner_escaped = False
                    i += 2
                    continue
            else:
                if ch == "\\" and i + 1 < pos:
                    if text[i + 1] == in_quote:
                        if inner_quote == in_quote:
                            inner_quote = None
                            inner_escaped = False
                        elif inner_quote is None:
                            inner_quote = in_quote
                            inner_escaped = True
                    i += 2
                    continue
                if ch == in_quote or ch == "\n":
                    in_quote = None
                    inner_quote = None
                    inner_escaped = False
                    inner_stack.clear()
                    i += 1
                    continue
            if inner_quote:
                if ch == "\n" or (ch == inner_quote and not inner_escaped):
                    inner_quote = None
                    inner_escaped = False
            elif ch in ("'", '"') and (triple or ch != in_quote):
                prev = text[i - 1] if i > 0 else ""
                is_apostrophe = (
                    ch == "'"
                    and prev.isalnum()
                    and not (prev in "rRbBuUfF" and (i < 2 or not text[i - 2].isalnum()))
                )
                if not is_apostrophe:
                    inner_quote = ch
                    inner_escaped = False
            elif ch == "(":
                prev = text[i - 1] if i > 0 else ""
                inner_stack.append(bool(prev and (prev.isalnum() or prev in "_])")))
            elif ch == ")":
                if inner_stack:
                    inner_stack.pop()
            i += 1
            continue
        if ch == "#":
            nl = text.find("\n", i, pos)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch in ("'", '"'):
            if text[i:i + 3] == ch * 3:
                in_quote = ch
                triple = True
                i += 3
                continue
            in_quote = ch
            triple = False
            i += 1
            continue
        if ch == "(":
            prev = text[i - 1] if i > 0 else ""
            stack.append(bool(prev and (prev.isalnum() or prev in "_])")))
        elif ch == ")":
            if stack:
                stack.pop()
        i += 1
    if in_quote is not None:
        return inner_quote is None and any(inner_stack)
    return any(stack)


def find_matches(text, allow_regexes=()):
    """Return list of (category, matched_text) tuples found in text."""
    if not text:
        return []
    hits = []

    for m in EMAIL_RE.finditer(text):
        local, domain = m.group(1), m.group(2)
        if _is_allowed_email(local, domain, text, m.end()):
            continue
        raw = m.group(0)
        if not _allowed_by_config(raw, allow_regexes):
            hits.append(("email_address", raw.lower()))

    for m in BILLING_ID_RE.finditer(text):
        raw = m.group(1)
        if raw == "000000-000000-000000":
            continue
        if not _allowed_by_config(raw, allow_regexes):
            hits.append(("gcp_billing_id", raw))

    for m in SERVICE_ACCOUNT_RE.finditer(text):
        local, host = m.group(1), m.group(2)
        if _is_placeholder_service_account(local, host):
            continue
        raw = m.group(0)
        if not _allowed_by_config(raw, allow_regexes):
            hits.append(("gcp_service_account", raw.lower()))

    for m in PRIVATE_KEY_RE.finditer(text):
        raw = m.group(0)
        if not _allowed_by_config(raw, allow_regexes):
            hits.append(("private_key_or_token", raw.upper()))

    for m in TOKEN_RE.finditer(text):
        raw = m.group(1)
        if _is_placeholder_token(raw):
            continue
        if not _allowed_by_config(raw, allow_regexes):
            hits.append(("private_key_or_token", raw))

    seen_spans = set()
    for pattern in (QUOTED_ENV_RE, UNQUOTED_SHELL_ENV_RE, UNQUOTED_YAML_ENV_RE):
        for m in pattern.finditer(text):
            if pattern is UNQUOTED_SHELL_ENV_RE and _is_code_kwarg(text, m.start("key")):
                continue
            span = (m.start("key"), m.end("val"))
            if span in seen_spans:
                continue
            seen_spans.add(span)
            key, val = m.group("key"), m.group("val")
            if _is_placeholder_env_value(key, val):
                continue
            pair = f"{key}={val}"
            if not _allowed_by_config(pair, allow_regexes) and not _allowed_by_config(val, allow_regexes):
                hits.append(("hardcoded_env_assignment", pair))

    return hits


def scan_text(text, allow_patterns=()):
    """Public helper for read-only scans: return {category: count} dict."""
    allow_regexes = _compile_allow_patterns(list(allow_patterns))
    counts = Counter(cat for cat, _ in find_matches(text, allow_regexes))
    return dict(counts)


def _added_matches(old_text, new_text, allow_regexes=()):
    """Matches present in new_text beyond those already in old_text."""
    new_counts = Counter(find_matches(new_text, allow_regexes))
    if not new_counts:
        return []
    old_counts = Counter(find_matches(old_text, allow_regexes))
    diff = new_counts - old_counts
    return list(diff.elements())


def _words_of(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _skip_options(words, i, with_value, collect=None):
    while i < len(words) and words[i].startswith("-"):
        if words[i] in with_value:
            if collect is not None and words[i] == "-C" and i + 1 < len(words):
                collect.append(words[i + 1])
            i += 2
        else:
            i += 1
    return i


def _strip_prefixes(words):
    while words and (ASSIGNMENT.match(words[0]) or words[0] in PREFIX_WORDS):
        words = words[1:]
    return words


def _git_subcommand(words):
    words = _strip_prefixes(words)
    if not words or os.path.basename(words[0]) != "git":
        return None, [], 0
    dirs = []
    i = _skip_options(words, 1, GIT_OPTS_WITH_VALUE, dirs)
    if i < len(words):
        return words[i], dirs, i + 1
    return None, dirs, i


def _gh_is_write(words):
    words = _strip_prefixes(words)
    if not words or os.path.basename(words[0]) != "gh":
        return False
    i = _skip_options(words, 1, GH_OPTS_WITH_VALUE)
    if i >= len(words):
        return False
    if words[i] == "api":
        return True
    if words[i] not in GH_GROUPS:
        return False
    j = _skip_options(words, i + 1, GH_OPTS_WITH_VALUE)
    return j < len(words) and words[j] in GH_WRITES


def _message_files(segment, words):
    paths = [next(g for g in m.groups() if g) for m in CAT_FILE.finditer(segment)]
    reads_stdin = "-" in words
    for i, w in enumerate(words):
        if w in MESSAGE_FLAGS and i + 1 < len(words):
            if words[i + 1] == "-":
                reads_stdin = True
            else:
                paths.append(words[i + 1])
        elif w.startswith("--") and "=" in w and w.split("=", 1)[0] in MESSAGE_FLAGS:
            val = w.split("=", 1)[1]
            if val == "-":
                reads_stdin = True
            else:
                paths.append(val)
        elif w.startswith(("-F", "-t")) and len(w) > 2 and "=" not in w:
            val = w[2:]
            if val == "-":
                reads_stdin = True
            else:
                paths.append(val)
        elif FIELD_FILE.search(w):
            val = FIELD_FILE.search(w).group(1)
            if val == "-":
                reads_stdin = True
            else:
                paths.append(val)
    if reads_stdin:
        paths += [next(g for g in m.groups() if g) for m in STDIN_FILE.finditer(segment)]
    return paths


def _read_text_file(path):
    try:
        with open(path, "rb") as f:
            raw = f.read(READ_LIMIT)
    except OSError:
        return ""
    if b"\0" in raw:
        return ""
    return raw.decode("utf-8", errors="replace")


def _git_stages_env_file(subcmd, args):
    """True when `git add` or `git commit` names a local .env file."""
    if subcmd not in ("add", "commit"):
        return False
    skip_next = False
    value_flags = {"-m", "--message", "-F", "-t", "-c", "-C", "--file", "--template",
                   "--author", "--date", "--pathspec-from-file"}
    for tok in args:
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            continue
        if tok.startswith("-"):
            if tok in value_flags:
                skip_next = True
            continue
        if is_local_env_path(tok):
            return True
    return False


def _has_balanced_arith_close(line, start, allow_bitwise=False):
    """True when line[start:] closes an arithmetic expression with balanced ))."""
    depth = 0
    in_single = False
    in_double = False
    k = start
    n = len(line)
    while k < n:
        ch = line[k]
        if in_single:
            if ch == "'":
                in_single = False
            k += 1
            continue
        if in_double:
            if ch == "\\" and k + 1 < n:
                k += 2
                continue
            if ch == '"':
                in_double = False
            k += 1
            continue
        if ch == "\\" and k + 1 < n:
            k += 2
            continue
        if ch == "'":
            in_single = True
            k += 1
            continue
        if ch == '"':
            in_double = True
            k += 1
            continue
        if ch == "#" and (k == 0 or line[k - 1] in " \t;|&("):
            return False
        if ch == "(":
            depth += 1
            k += 1
            continue
        if ch == ")":
            if depth > 0:
                depth -= 1
                k += 1
                continue
            return line[k:k + 2] == "))"
        if depth == 0 and (ch == ";" or (not allow_bitwise and ch in ("&", "|"))):
            return False
        k += 1
    return False


def _find_unquoted_heredocs(line):
    """Return list of (delimiter, strip_tabs) for heredoc operators outside quotes."""
    found = []
    in_single = False
    in_double = False
    arith_frames = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#" and (i == 0 or line[i - 1] in " \t;|&("):
            break
        if arith_frames:
            if line[i:i + 3] == "$((" and _has_balanced_arith_close(line, i + 3, allow_bitwise=True):
                arith_frames.append(0)
                i += 3
                continue
            if ch == "(":
                arith_frames[-1] += 1
                i += 1
                continue
            if ch == ")":
                if arith_frames[-1] > 0:
                    arith_frames[-1] -= 1
                    i += 1
                    continue
                if line[i:i + 2] == "))":
                    arith_frames.pop()
                    i += 2
                    continue
            i += 1
            continue
        if line[i:i + 3] == "$((" and _has_balanced_arith_close(line, i + 3, allow_bitwise=True):
            arith_frames.append(0)
            i += 3
            continue
        if line[i:i + 2] == "((" and _has_balanced_arith_close(line, i + 2, allow_bitwise=False):
            arith_frames.append(0)
            i += 2
            continue
        if ch == "<" and i + 1 < n and line[i + 1] == "<":
            if i + 2 < n and line[i + 2] == "<":
                i += 3
                continue
            j = i + 2
            strip_tabs = False
            if j < n and line[j] == "-":
                strip_tabs = True
                j += 1
            while j < n and line[j] in " \t":
                j += 1
            if j < n and line[j] != "#":
                delim, next_i = _read_shell_word(line, j)
                if delim or next_i > j:
                    found.append((delim, strip_tabs))
                    i = next_i
                    continue
            i = j
            continue
        i += 1
    return found


def _shell_lines_without_heredocs(command):
    """Return (shell_text, has_heredoc) with heredoc bodies omitted."""
    out = []
    pending_delims = []
    has_heredoc = False
    buf = ""
    for line in command.splitlines():
        if pending_delims:
            delim, strip_tabs = pending_delims[0]
            candidate = line.lstrip("\t") if strip_tabs else line
            if candidate == delim:
                pending_delims.pop(0)
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        logical = buf + line
        buf = ""
        out.append(logical)
        heredocs = _find_unquoted_heredocs(logical)
        if heredocs:
            has_heredoc = True
            pending_delims.extend(heredocs)
    if buf:
        out.append(buf)
        if _find_unquoted_heredocs(buf):
            has_heredoc = True
    return "\n".join(out), has_heredoc


def _read_shell_word_info(text, i):
    """Read one shell word starting at i; return (word, next_i, has_quote, assign_unquoted)."""
    n = len(text)
    while i < n and text[i] in " \t":
        i += 1
    chars = []
    has_quote = False
    seen_eq = False
    quote_before_eq = False
    while i < n:
        ch = text[i]
        if ch in " \t\r\n;|&<>()":
            break
        if ch == "'":
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            i += 1
            while i < n and text[i] != "'":
                chars.append(text[i])
                i += 1
            if i < n:
                i += 1
        elif ch == '"':
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '$`"\\':
                    i += 1
                chars.append(text[i])
                i += 1
            if i < n:
                i += 1
        elif ch == "\\" and i + 1 < n:
            has_quote = True
            if not seen_eq:
                quote_before_eq = True
            chars.append(text[i + 1])
            i += 2
        else:
            if ch == "=":
                seen_eq = True
            chars.append(ch)
            i += 1
    word = "".join(chars)
    assign_unquoted = seen_eq and not quote_before_eq and bool(SHELL_ASSIGNMENT_RE.match(word))
    return word, i, has_quote, assign_unquoted


def _read_shell_word(text, i):
    """Read one shell word (unquoted or quoted) starting at i; return (word, next_i)."""
    word, next_i, _, _ = _read_shell_word_info(text, i)
    return word, next_i


def _split_pipelines(shell_text, split_commands=False):
    """Split shell_text on unquoted ;, &&, ||, &, and newlines (plus pipes/subshells if split_commands)."""
    pipes = []
    buf = []
    in_single = False
    in_double = False
    i = 0
    n = len(shell_text)
    while i < n:
        ch = shell_text[i]
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                buf.append(shell_text[i:i + 2])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(shell_text[i:i + 2])
            i += 2
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or shell_text[i - 1] in " \t\n;|&("):
            nl = shell_text.find("\n", i)
            if nl == -1:
                break
            i = nl
            continue
        if shell_text[i:i + 2] in ("&&", "||"):
            pipes.append("".join(buf))
            buf = []
            i += 2
            continue
        if split_commands and shell_text[i:i + 2] == "|&":
            pipes.append("".join(buf))
            buf = []
            i += 2
            continue
        if split_commands and ch == "|" and not (i > 0 and shell_text[i - 1] == ">"):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if split_commands and ch == "(" and not (i > 0 and shell_text[i - 1] == "="):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if (
            ch == "&"
            and not (i + 1 < n and shell_text[i + 1] == ">")
            and not (i > 0 and shell_text[i - 1] in (">", "<", "|"))
        ):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        if ch in (";", "\n"):
            pipes.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        pipes.append("".join(buf))
    return pipes


def _shell_command_words(seg):
    """Return list of (word, has_quote, assign_unquoted) tokens for one shell command segment."""
    tokens = []
    i = 0
    n = len(seg)
    while i < n:
        while i < n and seg[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        ch = seg[i]
        if ch in "()":
            i += 1
            continue
        if ch == "&" and i + 1 < n and seg[i + 1] == ">":
            i += 2
            if i < n and seg[i] == ">":
                i += 1
            if i < n and seg[i] in ("|", "!"):
                i += 1
            _, i = _read_shell_word(seg, i)
            continue
        if ch in ("<", ">"):
            if seg[i:i + 3] in ("<<<", "<<-"):
                i += 3
            elif seg[i:i + 2] in ("<<", ">>", ">|", ">!", ">&", "<&", "<>"):
                op = seg[i:i + 2]
                i += 2
                if op == ">>" and i < n and seg[i] in ("|", "!"):
                    i += 1
            else:
                i += 1
            _, i = _read_shell_word(seg, i)
            continue
        start = i
        word, next_i, has_quote, assign_unquoted = _read_shell_word_info(seg, i)
        if next_i == start:
            i += 1
            continue
        i = next_i
        if not has_quote and word.isdigit() and i < n and seg[i] in ("<", ">"):
            continue
        tokens.append((word, has_quote, assign_unquoted))
    return tokens


def _parse_cd_segment(seg):
    """Return (True, target_or_None) if seg invokes cd, else (False, None)."""
    tokens = _shell_command_words(seg)
    i = 0
    n = len(tokens)
    while i < n:
        w, has_quote, assign_unquoted = tokens[i]
        if not has_quote and w in CD_SHELL_PREFIXES:
            i += 1
            continue
        if not has_quote and w == "time":
            i += 1
            while i < n and not tokens[i][1] and tokens[i][0] in ("-p", "--"):
                flag = tokens[i][0]
                i += 1
                if flag == "--":
                    break
            continue
        if assign_unquoted:
            i += 1
            continue
        if w == "builtin":
            i += 1
            if i < n and tokens[i][0] == "--":
                i += 1
            continue
        if w == "command":
            i += 1
            query_only = False
            while i < n:
                opt = tokens[i][0]
                if opt == "--":
                    i += 1
                    break
                if COMMAND_OPT_RE.match(opt):
                    if "v" in opt or "V" in opt:
                        query_only = True
                    i += 1
                    continue
                break
            if query_only:
                return False, None
            continue
        break

    if i >= n or tokens[i][0] != "cd":
        return False, None
    i += 1
    while i < n:
        w = tokens[i][0]
        if w == "--":
            i += 1
            break
        if CD_OPT_RE.match(w):
            i += 1
            continue
        break
    if i >= n:
        return True, None
    return True, tokens[i][0]


def _cd_targets(shell_text):
    """Yield target (str or None for bare cd) for each cd command in shell_text."""
    for seg in _split_pipelines(shell_text, split_commands=True):
        if not seg.strip():
            continue
        is_cd, target = _parse_cd_segment(seg)
        if is_cd:
            yield target


def _redirect_targets(shell_text):
    """Return list of (fd, target) pairs for unquoted output redirects and tee."""
    targets = []
    in_single = False
    in_double = False
    i = 0
    n = len(shell_text)
    while i < n:
        ch = shell_text[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#" and (i == 0 or shell_text[i - 1] in " \t\n;|&("):
            nl = shell_text.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        if ch == "&" and i + 1 < n and shell_text[i + 1] == ">":
            j = i + 2
            if j < n and shell_text[j] == ">":
                j += 1
            if j < n and shell_text[j] in ("|", "!"):
                j += 1
            word, i = _read_shell_word(shell_text, j)
            if word:
                targets.append(("&", word))
            continue
        if ch == ">":
            if i + 1 < n and shell_text[i + 1] == "(":
                i += 2  # bash process substitution >(...)
                continue
            fd = "1"
            k = i - 1
            while k >= 0 and shell_text[k].isdigit():
                k -= 1
            if k < i - 1 and (k < 0 or shell_text[k] in " \t\n;|&()"):
                fd = shell_text[k + 1:i]
            j = i + 1
            is_dup = False
            if j < n and shell_text[j] == ">":
                j += 1
                if j < n and shell_text[j] in ("|", "!"):
                    j += 1
            elif j < n and shell_text[j] in ("|", "!"):
                j += 1
            elif j < n and shell_text[j] == "&":
                is_dup = True
                j += 1
            word, i = _read_shell_word(shell_text, j)
            if word:
                if is_dup and FD_DUP_TARGET_RE.match(word):
                    targets.append((fd, "&" + word))
                elif is_dup:
                    targets.append(("&", word))
                else:
                    targets.append((fd, word))
            continue
        i += 1

    for seg in SEGMENT_SPLIT.split(shell_text):
        words = _strip_prefixes(_words_of(seg.strip().lstrip("(")))
        if words and os.path.basename(words[0]) == "tee":
            skip_next = False
            for w in words[1:]:
                if skip_next:
                    skip_next = False
                    continue
                if REDIRECT_ONLY_RE.match(w):
                    skip_next = True
                    continue
                if REDIRECT_OP_RE.match(w):
                    continue
                if not w.startswith("-"):
                    targets.append(("1", w))
    return targets


def _target_is_exempt(target, bases):
    if target == "/dev/null" or FD_DUP_EXEMPT_RE.match(target):
        return True
    if isinstance(bases, (str, Path)):
        bases = [bases]
    return all(
        _is_scratch_path(_resolve_path(target, b)) or _is_untracked_env_file(target, b)
        for b in bases
    )


def _check_bash(command, cwd, allow_regexes=()):
    shell_text, has_heredoc = _shell_lines_without_heredocs(command)
    segments = [s for s in SEGMENT_SPLIT.split(shell_text) if s.strip()]
    base = Path(cwd or os.getcwd())
    bases = [base]
    cur = base
    for d in _cd_targets(shell_text):
        if d in ("-", ""):
            continue
        p = Path.home() if d is None else Path(_native(d)).expanduser()
        cur = cur / p
        if cur not in bases:
            bases.append(cur)
        alt = base / p
        if alt not in bases:
            bases.append(alt)

    hits = []
    has_git_or_gh_write = False
    msg_file_candidates = []

    for seg in segments:
        words = [w.strip("()") for w in _words_of(seg.strip().lstrip("("))]
        words = [w for w in words if w]
        if not words:
            continue
        subcmd, git_dirs, arg_idx = _git_subcommand(words)
        if subcmd:
            if _git_stages_env_file(subcmd, words[arg_idx:]):
                hits.append(("env_file_commit", ".env"))
            if subcmd in GIT_WRITES:
                has_git_or_gh_write = True
                roots = bases + [base / Path(_native(d)).expanduser() for d in git_dirs]
                for name in _message_files(seg, words):
                    msg_file_candidates.append((name, roots))
            continue
        if _gh_is_write(words):
            has_git_or_gh_write = True
            for name in _message_files(seg, words):
                msg_file_candidates.append((name, bases))

    if has_git_or_gh_write:
        hits.extend(find_matches(command, allow_regexes))
        seen_files = set()
        for name, roots in msg_file_candidates:
            p = Path(_native(name)).expanduser()
            candidates = [p] if p.is_absolute() else [r / p for r in roots]
            for full in candidates:
                key = str(full)
                if key in seen_files:
                    continue
                if full.is_file():
                    seen_files.add(key)
                    hits.extend(find_matches(_read_text_file(full), allow_regexes))
                    break
        return hits

    # Not a git/gh write: check file redirects, tee, or heredocs writing to repo files.
    targets = _redirect_targets(shell_text)
    has_non_exempt = any(not _target_is_exempt(t, bases) for _, t in targets)
    has_unexempt_heredoc = False
    if has_heredoc:
        for pipe in _split_pipelines(shell_text):
            if not _find_unquoted_heredocs(pipe):
                continue
            pipe_targets = _redirect_targets(pipe)
            pipe_exempt_out = any(
                fd != "2"
                and t != "/dev/null"
                and not FD_DUP_EXEMPT_RE.match(t)
                and _target_is_exempt(t, bases)
                for fd, t in pipe_targets
            )
            if not pipe_exempt_out:
                has_unexempt_heredoc = True
                break
    if has_non_exempt or has_unexempt_heredoc:
        hits.extend(find_matches(command, allow_regexes))

    return hits


def _check_payload(payload, allow_regexes=()):
    tool = payload.get("tool_name", "")
    inp = payload.get("tool_input")
    if not isinstance(inp, dict):
        return []
    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else os.getcwd()

    if tool == "Bash":
        command = str(inp.get("command") or "")
        return _check_bash(command, cwd, allow_regexes)

    if tool == "Write":
        path = str(inp.get("file_path") or "")
        if (path and _is_scratch_path(_resolve_path(path, cwd))) or _is_untracked_env_file(path, cwd):
            return []
        return find_matches(str(inp.get("content") or ""), allow_regexes)

    if tool == "Edit":
        path = str(inp.get("file_path") or "")
        if (path and _is_scratch_path(_resolve_path(path, cwd))) or _is_untracked_env_file(path, cwd):
            return []
        return _added_matches(
            str(inp.get("old_string") or ""),
            str(inp.get("new_string") or ""),
            allow_regexes,
        )

    if tool == "NotebookEdit":
        path = str(inp.get("notebook_path") or inp.get("file_path") or "")
        if path and _is_scratch_path(_resolve_path(path, cwd)):
            return []
        return find_matches(str(inp.get("new_source") or ""), allow_regexes)

    return []


def _load_policy(cwd):
    """Return (enabled, allow_regexes, citation). Defaults to on if config fails."""
    if handrail_config is None:
        return True, [], ""
    try:
        cfg = handrail_config.load(cwd)
    except Exception as exc:
        sys.stderr.write(
            "handrail: config unreadable (%s), enforcing pii_env_guard defaults\n"
            % handrail_config.safe_error(exc)
        )
        return True, [], ""
    enabled = cfg.enabled(RULE)
    try:
        raw_allow = cfg.value(RULE, "allow_patterns")
    except (KeyError, TypeError):
        raw_allow = []
    if not isinstance(raw_allow, list):
        sys.stderr.write("handrail: [pii_env_guard] allow_patterns must be a list of strings\n")
        raw_allow = []
    return enabled, _compile_allow_patterns(raw_allow), cfg.citation()


def _deny(categories, citation=""):
    ordered = []
    for cat in categories:
        label = CATEGORY_LABELS.get(cat, cat)
        if label not in ordered:
            ordered.append(label)
    reason = (
        "Blocked by pii-env-guard: matched categories: "
        + ", ".join(ordered)
        + ". Put real values in a gitignored .env or .env.local file, "
        "read them from environment variables at runtime, and keep only "
        "placeholder values in .env.example."
    )
    if citation:
        reason += " " + citation
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(payload, dict):
        sys.exit(0)
    if payload.get("tool_name") not in ("Write", "Edit", "NotebookEdit", "Bash"):
        sys.exit(0)

    # Fast pass before loading config (handrail_config.load shells out to git).
    hits = _check_payload(payload)
    if not hits:
        sys.exit(0)

    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else os.getcwd()
    enabled, allow_regexes, citation = _load_policy(cwd)
    if not enabled:
        sys.exit(0)

    if allow_regexes:
        hits = _check_payload(payload, allow_regexes)
        if not hits:
            sys.exit(0)

    _deny([cat for cat, _ in hits], citation=citation)
    sys.exit(0)


def guarded(event):
    """A call this hook can block: a file write, or a command that publishes
    or writes a file."""
    if event.get("tool_name") != "Bash":
        return event.get("tool_name") in ("Write", "Edit", "NotebookEdit")
    return hook_io.command_matches(r"\b(git|gh|tee)\b|>")(event)


if __name__ == "__main__":
    if hook_io and sys.argv[1:2] not in (["scan"], ["check-pr"]):
        hook_io.run(main, guarded)
    else:
        main()
