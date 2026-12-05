#!/usr/bin/env python3
"""Case/paren nesting state tracker shared by git_safety_lex and git_safety_shell."""
from __future__ import annotations

import re

CMD_PREFIX_WORDS = frozenset({"if", "then", "else", "elif", "while", "until", "do", "!", "time", "{"})
CASE_END_OPS = frozenset({";;", ";&", ";;&"})
CMD_START_OPS = frozenset({";", "&", "|", "|&", "&&", "||", "\n", ";;", ";&", ";;&"})
ASSIGN_PREFIX = re.compile(r"^[A-Za-z_]\w*\+?=$")


class CaseStack:
    """Track paren, quote, and case/esac nesting so `case a in a)` never closes `$(...)`."""

    def __init__(self, initial: str = "cmd") -> None:
        self.frames: list[list] = [[initial, True]]

    def top_kind(self) -> str:
        return self.frames[-1][0]

    def push_cmd(self, assign_prefix: bool = False) -> None:
        kind = self.frames[-1][0]
        if kind == "case_head":
            self.frames[-1][1] = True
        elif kind == "case_pat":
            self.frames[-1][1] = False
        elif kind in ("cmd", "case_body") and not assign_prefix:
            self.frames[-1][1] = False
        self.frames.append(["cmd", True])

    def on_word(self, word: str, quoted: bool) -> None:
        if not word and not quoted:
            return
        kind, flag = self.frames[-1]
        if kind == "case_head":
            if not flag:
                self.frames[-1][1] = True
            elif not quoted and word == "in":
                self.frames[-1] = ["case_pat", True]
        elif kind == "case_pat":
            if flag and not quoted and word == "esac":
                self.frames.pop()
                if self.frames and self.frames[-1][0] in ("cmd", "case_body"):
                    self.frames[-1][1] = True
            else:
                self.frames[-1][1] = False
        elif kind in ("cmd", "case_body") and flag:
            if not quoted and word == "case":
                self.frames.append(["case_head", False])
            elif not quoted and word == "esac" and kind == "case_body":
                self.frames.pop()
                if self.frames and self.frames[-1][0] in ("cmd", "case_body"):
                    self.frames[-1][1] = True
            elif quoted or (word not in CMD_PREFIX_WORDS and not ASSIGN_PREFIX.match(word)):
                self.frames[-1][1] = False

    def on_op(self, op: str) -> None:
        kind = self.frames[-1][0]
        if op in CASE_END_OPS and kind == "case_body":
            self.frames[-1] = ["case_pat", True]
        elif op in CMD_START_OPS and kind in ("cmd", "case_body"):
            self.frames[-1][1] = True

    def on_open_paren(self, extglob: bool = False) -> None:
        kind, flag = self.frames[-1]
        if kind == "case_pat":
            self.frames[-1][1] = False
            if not (flag and not extglob):
                self.frames.append(["pat_paren", False])
        else:
            self.frames.append(["cmd", True])

    def on_close_paren(self, min_frames: int = 0) -> bool:
        """Handle ')'; return True if stack emptied past min_frames."""
        kind = self.frames[-1][0]
        if kind == "pat_paren":
            self.frames.pop()
            return False
        if kind == "case_pat":
            self.frames[-1] = ["case_body", True]
            return False
        if len(self.frames) > min_frames:
            self.frames.pop()
            return not self.frames
        return False
