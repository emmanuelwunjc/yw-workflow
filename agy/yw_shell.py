"""How hook.py starts other programs: Git for Windows for the shell, and one reading of the answer.

--apply copies this file beside hook.py. Stdlib only and no side effects on import.
"""
import json
import locale
import os
import shutil
import subprocess
from pathlib import Path


def git_shell(name, windows=os.name == "nt", git=None):
    """The `bash` or `sh` to start. On Windows the one of Git for Windows, found from git.exe."""
    if not windows:
        return name
    git = git or shutil.which("git")
    if git and os.path.isabs(git):
        # git.exe is in cmd, bin or mingw64\bin of the Git folder. A drive root is not that folder.
        for root in list(Path(git).parents)[1:3]:
            found = root / "bin" / f"{name}.exe"
            if root != root.parent and found.is_file():
                return str(found)
    raise FileNotFoundError(f"no Git Bash was found: no bin\\{name}.exe in the folder of git ({git or 'not on PATH'})")


def decided(argv, payload, windows=os.name == "nt", **kw):  # a decision is read as UTF-8, else as the encoding of the computer
    if windows and payload.get("tool_name") == "Bash":  # agy runs its commands in PowerShell on Windows
        payload = dict(payload, command_shell="powershell")
    done = subprocess.run(argv, input=json.dumps(payload).encode("utf-8"), capture_output=True, **kw)
    for name, raw in (("stdout", done.stdout), ("stderr", done.stderr)):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode(locale.getpreferredencoding(False), errors="replace")
        setattr(done, name, text.replace("\r\n", "\n").replace("\r", "\n"))
    return done
