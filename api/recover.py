"""Recover the intact part of a cut-off JSON payload. Lost data is reported, never guessed."""

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")
_TOKEN_RE = re.compile(
    r'\s*(?:(?P<open>[{\[])|(?P<close>[}\]])|(?P<comma>,)|(?P<colon>:)'
    r'|(?P<string>"(?:\\.|[^"\\])*")|(?P<scalar>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null))'
)


def strip_fences(text: str) -> str:
    return _FENCE_RE.sub("", text.strip())


def unclosed(text: str) -> bool:
    """True if brackets or a string are still open. Works on loose JSON (single quotes)."""
    start = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
    if start == -1:
        return False
    depth, quote, escaped = 0, "", False
    for char in strip_fences(text[start:]):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
            if depth == 0:
                return False
    return True


def recover(text: str) -> tuple[Any, list[str]] | None:
    """Return (partial_data, lost_paths) for a cut-off payload, or None if not cut off.

    A value counts only when it is certainly complete. A number at the very end is
    dropped, because "12" may have been "125". An unfinished list item is dropped whole.
    """
    body = strip_fences(text)
    if not body.startswith(("{", "[")):
        return None
    root: Any = None
    stack: list[dict[str, Any]] = []  # each: {"box", "key", "expect_key"}
    pos = 0

    def attach(value: Any) -> None:
        nonlocal root
        if not stack:
            root = value
            return
        top = stack[-1]
        if isinstance(top["box"], list):
            top["box"].append(value)
        else:
            top["box"][top["key"]] = value
            top["key"] = None

    while pos < len(body):
        match = _TOKEN_RE.match(body, pos)
        if not match:
            rest = body[pos:].strip()
            unfinished = rest.startswith('"') or rest == "-" or any(
                word.startswith(rest) for word in ("true", "false", "null")
            )
            if rest and not unfinished:
                return None  # not strict JSON (e.g. single quotes), so not judged here
            break
        kind, token = match.lastgroup, match[match.lastgroup]
        pos = match.end()
        if kind == "open":
            box: Any = {} if token == "{" else []
            attach(box)
            stack.append({"box": box, "key": None, "expect_key": token == "{"})
        elif kind == "close":
            if not stack or isinstance(stack[-1]["box"], dict) != (token == "}"):
                return None  # malformed, not merely cut off
            stack.pop()
            if not stack:
                return None  # the document closed properly
        elif kind == "comma":
            if stack:
                stack[-1]["expect_key"] = isinstance(stack[-1]["box"], dict)
        elif kind == "colon":
            if stack:
                stack[-1]["expect_key"] = False
        elif stack and stack[-1]["expect_key"]:
            if kind != "string":
                return None
            stack[-1]["key"] = json.loads(token)
        else:
            if kind == "scalar" and pos >= len(body.rstrip()):
                break
            attach(json.loads(token))

    if not stack:
        return None
    path: list[str] = []
    for depth, frame in enumerate(stack):
        box = frame["box"]
        child_open = depth + 1 < len(stack)
        if isinstance(box, list):
            if child_open:  # unfinished item: remove it whole
                index = len(box) - 1
                box.pop()
                return root, [".".join([*path, str(index)])]
            return root, [".".join([*path, f"{len(box)}+"])]
        if child_open:
            key = next(k for k, v in box.items() if v is stack[depth + 1]["box"])
            path.append(key)
        else:
            lost = frame["key"]
            return root, [".".join([*path, lost]) if lost else ".".join([*path, "*"])]
    return None
