"""Turn one agy tool call into the Claude-shaped payloads that hook.py gives to the guards.

A run_workflow call holds a Python script. with_workflow_text() reads the script of a ScriptPath, and
guarded_calls() adds one shell call for each program that the script starts. It reads plain program
starts from the text and is no sandbox. A start that it cannot read raises WorkflowRefused.
"""
import ast
import os
import shlex
import stat

# Keys of an edit call that hold the text being replaced.
OLD_KEYS = {"Target", "TargetContent"}
# Keys that hold no new text.
SKIP_KEYS = {"Path", "TargetFile", "AbsolutePath", "toolSummary", "toolAction"}
PURE_WRITE_TOOLS = {"write_file", "write_to_file"}
EDIT_TOOLS = {"edit_file", "replace_file_content", "multi_replace_file_content", "sed_file"}
NOTEBOOK_TOOLS = {"notebook_edit"}
SHELL_TOOLS = {"run_command": "CommandLine", "send_command_input": "Input"}
MAX_WORKFLOW_BYTES = 1024 * 1024  # of a ScriptPath file: the limit of agy itself
# The calls that start a program, by the last two parts of the name: (form, place of the command, its keyword).
# "command": one text or list. "exec": the program, then its words. "argv": the program, then a list of words.
# "words": the program, then its words. "words+env": the same, then the environment. In the last three, the
# first word is only the name that the program sees for itself, so the command leaves it out.
PROCESS_CALLS = {
    **dict.fromkeys(("subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
                     "subprocess.Popen"), ("command", 0, "args")),
    **dict.fromkeys(("subprocess.getoutput", "subprocess.getstatusoutput", "os.popen", "asyncio.create_subprocess_shell",
                     "subprocess.create_subprocess_shell"), ("command", 0, "cmd")),
    "os.system": ("command", 0, "command"), "pty.spawn": ("command", 0, "argv"),
    **dict.fromkeys(("asyncio.create_subprocess_exec", "subprocess.create_subprocess_exec"), ("exec", 0, None)),
    **dict.fromkeys(("os.execl", "os.execlp"), ("words", 0, None)),
    **dict.fromkeys(("os.execle", "os.execlpe"), ("words+env", 0, None)),
    **dict.fromkeys(("os.execv", "os.execve", "os.execvp", "os.execvpe", "os.posix_spawn", "os.posix_spawnp"),
                    ("argv", 0, None)),
    **dict.fromkeys(("os.spawnl", "os.spawnlp"), ("words", 1, None)),
    **dict.fromkeys(("os.spawnle", "os.spawnlpe"), ("words+env", 1, None)),
    **dict.fromkeys(("os.spawnv", "os.spawnve", "os.spawnvp", "os.spawnvpe"), ("argv", 1, None)),
}
FOLDER_CALLS = {"os.chdir", "os.fchdir", "contextlib.chdir"}  # after one, the folder of a start is not known


class WorkflowRefused(Exception):
    """A run_workflow call that the guards cannot judge. Its text is the reason of the deny."""

    def __init__(self, problem):
        super().__init__(f"BLOCKED: run_workflow: {problem}")


def strings(value, keys):
    """Yield every string under a dict key accepted by `keys`, at any depth."""
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str):
                if keys(k):
                    yield v
            else:
                yield from strings(v, keys)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, keys)


def claude_calls(data):
    """Map one agy tool call to Claude-shaped PreToolUse/PostToolUse payloads."""
    call = data.get("toolCall") or {}
    name, args = call.get("name", ""), call.get("args") or {}
    cwd = args.get("Cwd") or data.get("cwd") or os.getcwd()
    base = {"session_id": data.get("conversationId", "nosession"), "cwd": cwd}
    if isinstance(data.get("transcriptPath"), str) and data["transcriptPath"]:
        base["transcript_path"] = data["transcriptPath"]
    agent_id = data.get("agent_id") or data.get("agentId")
    if agent_id:
        base["agent_id"] = agent_id
    if name in SHELL_TOOLS:
        command = str(args.get(SHELL_TOOLS[name]) or "")
        return [dict(base, tool_name="Bash", tool_input={"command": command})]
    if name == "manage_task" and args.get("Action") == "send_input":
        command = str(args.get("Input") or "")
        return [dict(base, tool_name="Bash", tool_input={"command": command})]
    if name == "run_workflow":
        script = str(args.get("Script") or "")
        if not script:
            return []
        wf_path = os.path.join(cwd, "workflow_script.py")
        return [
            dict(base, tool_name="Edit", tool_input={
                "file_path": wf_path, "old_string": "", "new_string": script,
            }),
            dict(base, tool_name="Bash", tool_input={"command": script}, _from_workflow=True, command_shell="python"),
        ]
    if name in PURE_WRITE_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        if "Content" in args:
            new = str(args.get("Content") or "")
        elif "CodeContent" in args:
            new = str(args.get("CodeContent") or "")
        else:
            new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        return [dict(base, tool_name="Write", tool_input={
            "file_path": path, "content": new, "append": bool(args.get("Append")),
        })]
    if name in EDIT_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        if name == "edit_file":
            raw_edits = args.get("Edits")
            if isinstance(raw_edits, list) and raw_edits:
                edits = [{"old_string": str(e.get("Target") or ""), "new_string": str(e.get("Replacement") or ""), "replace_all": True} for e in raw_edits if isinstance(e, dict)]
                return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": "\n".join(e["old_string"] for e in edits), "new_string": "\n".join(e["new_string"] for e in edits), "edits": edits})]
            return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": str(args.get("Target") or ""), "new_string": str(args.get("Replacement") or ""), "replace_all": True})]
        if name == "replace_file_content":
            return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": str(args.get("TargetContent") or ""), "new_string": str(args.get("ReplacementContent") or ""), "replace_all": bool(args.get("AllowMultiple"))})]
        if name == "multi_replace_file_content":
            chunks = args.get("ReplacementChunks")
            if isinstance(chunks, list) and chunks:
                edits = [{"old_string": str(c.get("TargetContent") or ""), "new_string": str(c.get("ReplacementContent") or ""), "replace_all": bool(c.get("AllowMultiple"))} for c in chunks if isinstance(c, dict)]
                return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": "\n".join(e["old_string"] for e in edits), "new_string": "\n".join(e["new_string"] for e in edits), "edits": edits})]
        new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        old = "\n".join(strings(args, lambda k: k in OLD_KEYS))
        return [dict(base, tool_name="Edit", tool_input={"file_path": path, "old_string": old, "new_string": new})]
    if name in NOTEBOOK_TOOLS:
        path = args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or name
        new = "\n".join(strings(args, lambda k: k not in OLD_KEYS | SKIP_KEYS))
        return [dict(base, tool_name="NotebookEdit", tool_input={
            "notebook_path": path, "file_path": path, "new_source": new,
        })]
    if name == "invoke_subagent":
        return [dict(base, tool_name="Agent", tool_input={
            "subagent_type": args.get("TypeName", ""),
            "model": args.get("Model", ""),
            "prompt": args.get("Prompt", ""),
        })]
    if name.startswith("mcp__"):
        return [dict(base, tool_name=name, tool_input=args)]
    return []


def with_workflow_text(data):
    """`data` with the text of a ScriptPath file in Script. Any other call comes back as it is."""
    call = data.get("toolCall")
    args = call.get("args") if isinstance(call, dict) and call.get("name") == "run_workflow" else None
    if not isinstance(args, dict) or not args.get("ScriptPath"):
        return data
    path = args["ScriptPath"]
    if args.get("Script"):
        raise WorkflowRefused("the call has both Script and ScriptPath. Give one of them.")
    if not isinstance(path, str):
        raise WorkflowRefused("ScriptPath is not a text.")
    try:
        path = os.path.join(args.get("Cwd") or data.get("cwd") or os.getcwd(), path)
        if not stat.S_ISREG(os.stat(path).st_mode):  # before open(), which waits on a pipe
            raise WorkflowRefused(f"ScriptPath is not a regular file: {path}")
        with open(path, "rb") as fh:
            raw = fh.read(MAX_WORKFLOW_BYTES + 1)
        if len(raw) > MAX_WORKFLOW_BYTES:
            raise WorkflowRefused(f"ScriptPath is larger than {MAX_WORKFLOW_BYTES} bytes: {path}")
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise WorkflowRefused(f"ScriptPath is not UTF-8 text: {path}") from None
    except (OSError, ValueError) as why:
        raise WorkflowRefused(f"ScriptPath cannot be read: {why}") from None
    args = dict({k: v for k, v in args.items() if k != "ScriptPath"}, Script=text)
    return dict(data, toolCall=dict(call, args=args))


def guarded_calls(data, calls):
    """Yield (agy call, Claude payload) for `calls`, then for each program that a workflow script starts."""
    for payload in calls:
        yield data, payload
    for payload in calls:
        if payload.get("_from_workflow"):
            for command, cwd, mark in program_starts(payload["tool_input"]["command"], payload["cwd"]):
                call = {"name": "run_command", "args": {"CommandLine": command, "Cwd": cwd}}
                started = dict(data, toolCall=call, **mark)
                yield started, dict(claude_calls(started)[0], **mark)


def program_starts(script, cwd):
    """[(command, folder, shell mark)] of each program that the text of a workflow script starts."""
    try:
        nodes = list(ast.walk(ast.parse(script)))
    except (SyntaxError, ValueError, RecursionError, MemoryError) as why:
        raise WorkflowRefused(f"the script does not parse: {why}. Correct it, or use `run_command`.") from None
    imported = _imported_names(nodes)
    called = {id(node.func): node for node in nodes if isinstance(node, ast.Call)}
    starts, moves = [], False
    for node in nodes:
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            names = {".".join(name.split(".")[-2:]) for name in _full_names(node, imported)}
            starts += [(name, node) for name in sorted(names & PROCESS_CALLS.keys())]
            moves = moves or bool(names & FOLDER_CALLS)
    found = []
    for name, node in starts:
        start = _read_start(name, node, called.get(id(node)), cwd, moves)
        if start not in found:
            found.append(start)
    return found


def _imported_names(nodes):
    """{a name in the script: the full names that its imports give it}."""
    found = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            pairs = [(a.asname, a.name) if a.asname else (a.name.split(".")[0],) * 2 for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            pairs = [(a.asname or a.name, f"{node.module}.{a.name}") for a in node.names if a.name != "*"]
            if len(pairs) < len(node.names):  # import *
                pairs += [(full.split(".")[1], full) for full in (*PROCESS_CALLS, *FOLDER_CALLS)
                          if full.split(".")[0] == str(node.module).split(".")[-1]]
        else:
            continue
        for name, full in pairs:
            found.setdefault(name, set()).add(full)
    return found


def _full_names(node, imported):
    """Each full name that a name or an attribute can stand for."""
    if isinstance(node, ast.Name):
        return imported.get(node.id, {node.id})
    if isinstance(node, ast.Attribute):
        return {f"{name}.{node.attr}" for name in _full_names(node.value, imported)}
    return set()


def _literal(node):
    """The text, or the list of texts, that `node` spells out. None for anything else."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        words = [_literal(item) for item in node.elts]
        return words if all(isinstance(word, str) for word in words) else None
    return None


def _command(call, form, place, keyword):
    """The command of a start, as a text or a list of words. None when the script does not spell it out."""
    given = [_literal(node) for node in call.args[place:]]
    if form == "command":
        given = given[:1] + [_literal(k.value) for k in call.keywords if k.arg == keyword]
        return given[0] if len(given) == 1 else None
    if form == "argv":
        words = given[1] if len(given) > 1 and isinstance(given[1], list) else [None]
        given = given[:1] + words[1:] if None not in words else [None]
    elif form != "exec":
        given = given[:1] + given[2:-1 if form == "words+env" else None]
    return given if given and all(isinstance(word, str) for word in given) else None


def _read_start(name, node, call, cwd, moves):
    """(command, folder, shell mark) of one start. `cwd` is the folder of the script, and `moves` is True
    when the script changes it."""
    def refuse(problem):
        raise WorkflowRefused(f"line {node.lineno}: {name} {problem}, so no guard can check it. "
                              "Use literal text, or run the command with `run_command`.")

    if call is None:
        refuse("is used as a value")
    options = {k.arg: k.value for k in call.keywords}
    if None in options or any(isinstance(arg, ast.Starred) for arg in call.args):
        refuse("has arguments behind a star")
    command = _command(call, *PROCESS_CALLS[name])
    if command is None:
        refuse("has a command that is not literal text")
    if name.startswith("subprocess.") and PROCESS_CALLS[name][0] == "command" and len(call.args) > 1:
        refuse("has options without a name")  # one of them can be another program or a folder
    fixed = {key: value.value for key, value in options.items() if isinstance(value, ast.Constant)}
    if fixed.get("executable", options.get("executable")) is not None:
        refuse("names another program in executable=")
    if isinstance(command, list) and fixed.get("shell", options.get("shell")):
        refuse("has a list and shell=")  # the shell reads the first word as the command
    folder = fixed.get("cwd", options.get("cwd"))
    if not isinstance(folder, (str, type(None))):
        refuse("has a folder that is not literal text")
    if moves and not os.path.isabs(folder or ""):
        refuse("runs after a change of the folder and has no absolute cwd=")
    folder = os.path.join(cwd, folder) if folder else cwd
    if isinstance(command, list):  # joined for a POSIX shell, so on Windows it is no PowerShell text
        return shlex.join(command), folder, {"command_shell": "bash"}
    return command, folder, {}


def _is_agy_model_rule_call(data):
    """True when an agy tool call is governed by hooks/model-rule.py."""
    call = data.get("toolCall")
    if not isinstance(call, dict):
        return False
    name = call.get("name", "")
    args = call.get("args") or {}
    if not isinstance(args, dict):
        return False
    if name in ("run_command", "send_command_input", "invoke_subagent"):
        return True
    if name == "manage_task" and args.get("Action") == "send_input":
        return True
    return False
