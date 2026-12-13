"""A small shell tokenizer: enough to find install commands in chained, quoted, redirected input.

Not a shell. It splits a command line into segments (at `;`, `&&`, `||`, `|`, `&`, newlines and
parentheses) and words (quotes and escapes resolved). A word that contains `$`, `$(...)` or a
backtick is marked `dynamic`: its real value is only known at run time, so callers skip it.
Redirections (`> file`, `2>&1`) are dropped. `#` starts a comment.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Tok:
    text: str
    dynamic: bool = False


def _swallow_parens(cmd: str, i: int, buf: list) -> int:
    """cmd[i] == '(' ; copy a balanced (...) group into buf, return index after it."""
    depth = 0
    n = len(cmd)
    while i < n:
        c = cmd[i]
        buf.append(c)
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


def tokenize(cmd: str, powershell: bool = False) -> list:
    segs: list = []
    seg: list = []
    buf: list = []
    st = {"started": False, "dyn": False, "skip": False}

    def flush():
        if st["started"]:
            if st["skip"]:
                st["skip"] = False
            else:
                seg.append(Tok("".join(buf), st["dyn"]))
        buf.clear()
        st["started"] = False
        st["dyn"] = False

    def endseg():
        nonlocal seg
        flush()
        st["skip"] = False
        if seg:
            segs.append(seg)
        seg = []

    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            endseg()
            i += 1
        elif c == "#" and not st["started"]:
            while i < n and cmd[i] != "\n":
                i += 1
        elif c in ";|&":
            endseg()
            i += 1
            while i < n and cmd[i] in ";|&":
                i += 1
        elif c in "()":
            endseg()
            i += 1
        elif c in "<>":
            if st["started"] and "".join(buf).isdigit():
                buf.clear()
                st["started"] = False
            else:
                flush()
            while i < n and cmd[i] in "<>":
                i += 1
            if i < n and cmd[i] == "&":  # >&2 : fd duplication, no file target
                i += 1
                while i < n and (cmd[i].isdigit() or cmd[i] == "-"):
                    i += 1
            else:
                st["skip"] = True
        elif c == "'":
            st["started"] = True
            j = cmd.find("'", i + 1)
            if j == -1:
                j = n
            buf.append(cmd[i + 1:j])
            i = j + 1
        elif c == '"':
            st["started"] = True
            i += 1
            while i < n and cmd[i] != '"':
                ch = cmd[i]
                if powershell and ch == "`" and i + 1 < n:
                    buf.append(cmd[i + 1])
                    i += 2
                elif not powershell and ch == "\\" and i + 1 < n and cmd[i + 1] in ('"', "\\", "$", "`", "\n"):
                    if cmd[i + 1] != "\n":
                        buf.append(cmd[i + 1])
                    i += 2
                elif ch == "$":
                    st["dyn"] = True
                    if i + 1 < n and cmd[i + 1] == "(":
                        buf.append("$")
                        i = _swallow_parens(cmd, i + 1, buf)
                    else:
                        buf.append(ch)
                        i += 1
                elif ch == "`":
                    st["dyn"] = True
                    buf.append(ch)
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            i += 1
        elif c == "\\" and not powershell:
            if i + 1 < n and cmd[i + 1] == "\n":
                i += 2
            elif i + 2 < n and cmd[i + 1] == "\r" and cmd[i + 2] == "\n":
                i += 3
            elif i + 1 < n:
                buf.append(cmd[i + 1])
                st["started"] = True
                i += 2
            else:
                i += 1
        elif c == "`" and powershell:
            if i + 1 < n:
                buf.append(cmd[i + 1])
                st["started"] = True
            i += 2
        elif c == "`":
            st["started"] = True
            st["dyn"] = True
            j = cmd.find("`", i + 1)
            j = n if j == -1 else j
            buf.append(cmd[i:j + 1])
            i = j + 1
        elif c == "$":
            st["started"] = True
            st["dyn"] = True
            if i + 1 < n and cmd[i + 1] == "(":
                buf.append("$")
                i = _swallow_parens(cmd, i + 1, buf)
            elif i + 1 < n and cmd[i + 1] == "{":
                j = cmd.find("}", i)
                j = n - 1 if j == -1 else j
                buf.append(cmd[i:j + 1])
                i = j + 1
            else:
                buf.append("$")
                i += 1
        else:
            buf.append(c)
            st["started"] = True
            i += 1
    endseg()
    return segs
