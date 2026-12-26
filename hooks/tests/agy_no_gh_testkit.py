#!/usr/bin/env python3
"""Test fixtures for hooks/tests/agy-no-gh-login-selftest.py."""
import base64
import http.server
import os
import ssl
import subprocess
import sys
import threading
from pathlib import Path

PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
CANARY_CALLER_ENV = {
    "GH_TOKEN": "dummy-canary-caller-gh",
    "GITHUB_TOKEN": "dummy-canary-caller-github",
    "GH_ENTERPRISE_TOKEN": "dummy-canary-caller-ghe",
    "GITHUB_ENTERPRISE_TOKEN": "dummy-canary-caller-ghee",
    "SSH_AUTH_SOCK": "/tmp/dummy-canary-agent.sock",
}


def run_via_terminal_command(tmp_dir: Path, cmd_str: str, caller_env: dict, probe_code: str = ""):
    """Run `sh -c <cmd_str>` with a fake `agy` on PATH and canary caller env vars."""
    import json
    fake_bin = tmp_dir / "fake-agy-bin"
    fake_bin.mkdir(exist_ok=True)
    rec_path = tmp_dir / "agy-record.json"
    probe_path = tmp_dir / "agy-probe.py"
    probe_path.write_text(probe_code, encoding="utf-8")
    fake_agy = fake_bin / "agy"
    fake_agy.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"open({str(rec_path)!r}, 'w', encoding='utf-8').write(json.dumps({{'argv': sys.argv[1:], 'env': dict(os.environ)}}))\n"
        f"code = open({str(probe_path)!r}, encoding='utf-8').read()\n"
        "if code: exec(compile(code, 'agy-probe', 'exec'), {'__name__': '__main__'})\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)
    env = {**caller_env, **CANARY_CALLER_ENV, "PATH": f"{fake_bin}:{caller_env.get('PATH', os.environ['PATH'])}"}
    proc = subprocess.run(["sh", "-c", cmd_str], env=env, capture_output=True, encoding="utf-8", errors="replace")
    rec = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.exists() else {"argv": [], "env": {}}
    return proc, rec["argv"], rec["env"]


def no_proxy_env(base_env=None) -> dict:
    env = dict(os.environ if base_env is None else base_env)
    for k in PROXY_VARS:
        env.pop(k, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return env


def git(cwd, *args, env=None, check=True):
    cmd = ["git", "-C", str(cwd), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args]
    return subprocess.run(cmd, env=env, check=check, capture_output=True, encoding="utf-8", errors="replace")


def start_server(handler_cls, ssl_ctx=None):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    if ssl_ctx:
        srv.socket = ssl_ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def make_git_auth_server(project_root: Path, expected_user: str, expected_pass: str):
    expected = "Basic " + base64.b64encode(f"{expected_user}:{expected_pass}".encode()).decode("ascii")
    git_exec = subprocess.run(["git", "--exec-path"], check=True, capture_output=True, encoding="utf-8").stdout.strip()
    backend = str(Path(git_exec) / "git-http-backend")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _handle(self):
            if self.headers.get("Authorization") != expected:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="test"')
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            path, _, qs = self.path.partition("?")
            cgi_env = {
                **os.environ, "GIT_PROJECT_ROOT": str(project_root), "GIT_HTTP_EXPORT_ALL": "1",
                "PATH_INFO": path, "QUERY_STRING": qs, "REQUEST_METHOD": self.command,
                "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                "CONTENT_LENGTH": str(len(body)), "REMOTE_USER": expected_user,
            }
            p = subprocess.run([backend], input=body, env=cgi_env, capture_output=True)
            hdrs, _, payload = p.stdout.partition(b"\r\n\r\n")
            if not payload:
                hdrs, _, payload = p.stdout.partition(b"\n\n")
            status, out_hdrs = 200, []
            for ln in hdrs.decode("latin1").splitlines():
                k, _, v = ln.partition(":")
                if k.lower() == "status":
                    status = int(v.strip().split()[0])
                elif k:
                    out_hdrs.append((k, v.strip()))
            self.send_response(status)
            for k, v in out_hdrs:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle

    return start_server(Handler)


def make_gh_tls_server(tmp_dir: Path):
    cert, key = tmp_dir / "cert.pem", tmp_dir / "key.pem"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(key), "-out", str(cert), "-days", "1",
        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
    ], check=True, capture_output=True)
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _reply(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            seen.append(self.headers.get("Authorization", ""))
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"message":"Bad credentials"}')

        do_GET = do_POST = do_PUT = do_PATCH = _reply

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert), str(key))
    return start_server(Handler, ssl_ctx=ctx), cert, seen


def write_fake_orca(bin_dir: Path):
    orca = bin_dir / "orca"
    orca.write_text(
        f"#!{sys.executable}\n"
        "import json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        "fix, main_wt, args = Path(os.environ['FIX']), Path(os.environ['MAIN_WT']), sys.argv[1:]\n"
        "with (fix / 'orca.log').open('a', encoding='utf-8') as f: f.write(' '.join(args) + '\\n')\n"
        "def load(name, default):\n"
        "    p = fix / name\n"
        "    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else default\n"
        "if args[:2] == ['worktree', 'create']:\n"
        "    name = args[args.index('--name') + 1]\n"
        "    br = args[args.index('--branch') + 1]\n"
        "    wt = main_wt.parent / 'wts' / name\n"
        "    wt.parent.mkdir(exist_ok=True)\n"
        "    subprocess.run(['git', '-C', str(main_wt), 'worktree', 'add', '-q', '-b', br, str(wt), 'origin/main'], check=True)\n"
        "    res = {'worktree': {'path': str(wt), 'branch': 'refs/heads/' + br}}\n"
        "    if load('idle_first.json', False): res['terminal'] = {'handle': 'term_idle_shell'}\n"
        "    print(json.dumps({'ok': True, 'result': res}))\n"
        "elif args[:2] == ['worktree', 'rm']:\n"
        "    wp = args[args.index('--worktree') + 1].removeprefix('path:')\n"
        "    subprocess.run(['git', '-C', str(main_wt), 'worktree', 'remove', '--force', wp], check=False)\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif args[:2] == ['worktree', 'ps']:\n"
        "    if load('ps_fail.json', False): sys.exit(1)\n"
        "    print(json.dumps({'ok': True, 'result': {'worktrees': load('ps.json', []), 'truncated': load('ps_trunc.json', False)}}))\n"
        "elif args[:2] == ['terminal', 'create']:\n"
        "    (fix / 'term_create.json').write_text(json.dumps(args), encoding='utf-8')\n"
        "    print(json.dumps({'ok': True, 'result': {'terminal': {'handle': 'term_agy_1'}}}))\n"
        "elif args[:2] == ['terminal', 'wait']:\n"
        "    if load('wait_trust.json', False) and not (fix / 'sent_enter').exists():\n"
        "        print(json.dumps({'ok': True, 'result': {'wait': {'satisfied': False, 'blockedReason': 'agent-trust-workspace'}}}))\n"
        "        sys.exit(1)\n"
        "    if load('wait_fail.json', False): sys.exit(1)\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif args[:2] == ['terminal', 'send']:\n"
        "    (fix / 'sent_enter').write_text('1', encoding='utf-8')\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif args[:2] == ['terminal', 'list']:\n"
        "    terms = [{'handle': 'term_agy_1'}]\n"
        "    if load('idle_first.json', False): terms.insert(0, {'handle': 'term_idle_shell'})\n"
        "    print(json.dumps({'ok': True, 'result': {'terminals': terms}}))\n"
        "elif args[:2] == ['terminal', 'close']:\n"
        "    print(json.dumps({'ok': True}))\n",
        encoding="utf-8",
    )
    orca.chmod(0o755)
    return orca
