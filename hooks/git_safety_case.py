#!/usr/bin/env python3
"""Case/paren nesting state tracker shared by git_safety_lex and git_safety_shell."""
from __future__ import annotations

import re

CMD_PREFIX_WORDS = frozenset({"if", "then", "else", "elif", "while", "until", "do", "!", "{"})
CASE_END_OPS = frozenset({";;", ";&", ";;&"})
CMD_START_OPS = frozenset({";", "&", "|", "|&", "&&", "||", "\n", ";;", ";&", ";;&"})
ASSIGN_PREFIX = re.compile(r"^[A-Za-z_]\w*\+?=$")


class CaseStack:
    """Track paren, quote, and case/esac nesting so `case a in a)` never closes `$(...)`."""

    def __init__(self, initial: str = "cmd") -> None:
        self.frames: list[list] = [[initial, True, ""]]

    def top_kind(self) -> str:
        return self.frames[-1][0]

    def push_cmd(self, assign_prefix: bool = False) -> None:
        f = self.frames[-1]
        if f[0] == "case_head":
            f[1] = True
        elif f[0] == "case_pat":
            f[1] = False
        elif f[0] in ("cmd", "case_body"):
            if not assign_prefix:
                f[1] = False
            f[2] = ""
        self.frames.append(["cmd", True, ""])

    def _on_cmd_word(self, word: str, quoted: bool) -> None:
        f = self.frames[-1]
        kind, flag, mode = f[0], f[1], f[2]
        if mode == "func_kw":
            f[1], f[2] = (True, "fn_cand") if not quoted else (False, "")
            return
        if mode in ("for_var", "select_var"):
            f[2] = "loop_do" if not quoted else ""
            return
        if mode == "loop_do":
            f[2] = ""
            if not quoted and word == "do":
                f[1] = True
            return
        if not flag:
            f[2] = ""
            return
        if mode == "time" and not quoted and word in ("-p", "--"):
            f[2] = "time" if word == "-p" else ""
            return
        prev_mode, f[2] = mode, ""
        if not quoted and word == "case":
            self.frames.append(["case_head", False, ""])
        elif not quoted and word == "esac" and kind == "case_body":
            self.frames.pop()
            if self.frames and self.frames[-1][0] in ("cmd", "case_body"):
                self.frames[-1][1], self.frames[-1][2] = True, ""
        elif not quoted and word == "function":
            f[1], f[2] = False, "func_kw"
        elif not quoted and word in ("for", "select"):
            f[1], f[2] = False, "for_var" if word == "for" else "select_var"
        elif not quoted and word in ("time", "coproc"):
            f[2] = word
        elif not quoted and (word in CMD_PREFIX_WORDS or ASSIGN_PREFIX.match(word) or prev_mode == "coproc"):
            pass
        else:
            f[1] = False
            if not quoted:
                f[2] = "fn_cand"

    def on_word(self, word: str, quoted: bool) -> None:
        if not word and not quoted:
            return
        f = self.frames[-1]
        kind, flag = f[0], f[1]
        if kind == "case_head":
            if not flag:
                f[1] = True
            elif not quoted and word == "in":
                self.frames[-1] = ["case_pat", True, ""]
        elif kind == "case_pat":
            if flag and not quoted and word == "esac":
                self.frames.pop()
                if self.frames and self.frames[-1][0] in ("cmd", "case_body"):
                    self.frames[-1][1], self.frames[-1][2] = True, ""
            else:
                f[1] = False
        elif kind in ("cmd", "case_body"):
            self._on_cmd_word(word, quoted)

    def on_op(self, op: str) -> None:
        f = self.frames[-1]
        if op in CASE_END_OPS and f[0] == "case_body":
            self.frames[-1] = ["case_pat", True, ""]
        elif op in CMD_START_OPS and f[0] in ("cmd", "case_body"):
            f[1], f[2] = True, ""
        elif f[0] in ("cmd", "case_body") and f[2] == "fn_paren":
            f[2] = ""

    def on_open_paren(self, extglob: bool = False) -> None:
        f = self.frames[-1]
        kind, flag = f[0], f[1]
        if kind == "case_pat":
            f[1] = False
            if not (flag and not extglob):
                self.frames.append(["pat_paren", False, ""])
        else:
            for_arith = kind in ("cmd", "case_body") and not extglob and f[2] == "for_var"
            fn_paren = kind in ("cmd", "case_body") and not extglob and f[2] == "fn_cand"
            if kind in ("cmd", "case_body"):
                f[2] = ""
            if for_arith:
                self.frames.append(["for_arith", False, ""])
            else:
                self.frames.append(["cmd", True, "fn_paren" if fn_paren else ""])

    def on_close_paren(self, min_frames: int = 0) -> bool:
        """Handle ')'; return True if stack emptied past min_frames."""
        kind = self.frames[-1][0]
        if kind == "pat_paren":
            self.frames.pop()
            return False
        if kind == "case_pat":
            self.frames[-1] = ["case_body", True, ""]
            return False
        if len(self.frames) > min_frames:
            popped = self.frames.pop()
            if self.frames and self.frames[-1][0] in ("cmd", "case_body"):
                if popped[0] == "for_arith":
                    self.frames[-1][1], self.frames[-1][2] = False, "loop_do"
                elif len(popped) > 2 and popped[2] == "fn_paren":
                    self.frames[-1][1], self.frames[-1][2] = True, ""
            return not self.frames
        return False
