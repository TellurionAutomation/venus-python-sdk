"""Blocks whole-file reads of long text files. Used by guard_reads.sh.

Reads a PreToolUse payload on stdin and exits 2 with a message on stderr when:

  * Read has neither offset nor limit and the file has more than
    READ_GUARD_LINES lines (env var, default 300), or
  * a Bash command runs cat, less or more on a git-tracked file that long,
    unless the output is piped into a filter (grep, head, tail, wc and the
    like). head, tail and sed -n are never blocked.

Images, PDFs, notebooks and binary files are skipped. Anything that fails
(an unparseable command, a git error) is allowed. Shell parsing comes from
guard_shell_edits.py.
"""

from __future__ import annotations

import glob
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import guard_shell_edits as shell

DEFAULT_LINES = 300
PAGERS = {"cat", "less", "more"}
# A pager piped into one of these only shows what the filter lets through.
FILTERS = {"grep", "egrep", "fgrep", "rg", "head", "tail", "wc"}
SKIP_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".webp",
    ".ico",
    ".tif",
    ".tiff",
    ".pdf",
    ".ipynb",
}
HINT = "Find the part you need with Grep, then Read with offset and limit."


def limit() -> int:
    """Returns the line limit from READ_GUARD_LINES, or the default."""
    try:
        return int(os.environ.get("READ_GUARD_LINES", DEFAULT_LINES))
    except ValueError:
        return DEFAULT_LINES


def text_lines(path: pathlib.Path) -> int | None:
    """Returns a text file's line count, or None for skipped or binary files."""
    if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
        return None
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        return None
    return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)


def is_tracked(path: pathlib.Path) -> bool:
    """True if git tracks the file."""
    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", path.name],
        cwd=path.parent,
        capture_output=True,
        check=False,
        timeout=5,
    )
    return result.returncode == 0


def check_read(tool_input: dict[str, object], cwd: pathlib.Path) -> str | None:
    """Returns a block message for a whole-file Read of a long file."""
    if tool_input.get("offset") is not None or tool_input.get("limit") is not None:
        return None
    path = cwd / str(tool_input.get("file_path", ""))
    lines = text_lines(path)
    if lines is None or lines <= limit():
        return None
    return (
        f"Blocked: {path.name} has {lines} lines (limit {limit()}). {HINT} "
        f"If you really need all of it, pass limit: {lines}."
    )


def commands(command: str) -> list[tuple[list[str], list[str], str]]:
    """Splits shell text into simple commands.

    Returns:
        For each command: its words, files fed to it with `<`, and the
        operator that follows it ("" at the end).
    """
    text, _ = shell.split_heredocs(command)
    tokens = shell.tokenize(text)
    out: list[tuple[list[str], list[str], str]] = []
    words: list[str] = []
    inputs: list[str] = []
    index = 0
    while index < len(tokens):
        token, is_operator = tokens[index]
        nxt = tokens[index + 1][0] if index + 1 < len(tokens) else ""
        if is_operator and token in shell.SEPARATORS:
            out.append((words, inputs, token))
            words, inputs = [], []
        elif is_operator and token == "<":
            inputs.append(nxt)
            index += 1
        elif is_operator:
            index += 1  # Other redirects: skip their target.
        elif token != shell.HEREDOC_MARK:
            words.append(token)
        index += 1
    out.append((words, inputs, ""))
    return out


def file_args(words: list[str]) -> list[str]:
    """Returns the non-option arguments after the command name."""
    args: list[str] = []
    options = True
    for word in words[1:]:
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            continue
        else:
            args.append(word)
    return args


def check_bash(command: str, cwd: pathlib.Path) -> str | None:
    """Returns a block message for cat, less or more on a long tracked file."""
    parsed = commands(command)
    for index, (raw, inputs, operator) in enumerate(parsed):
        words = shell.strip_prefix(raw)
        if not words or os.path.basename(words[0]) not in PAGERS:
            continue
        if operator in ("|", "|&") and index + 1 < len(parsed):
            following = shell.strip_prefix(parsed[index + 1][0])
            if following and os.path.basename(following[0]) in FILTERS:
                continue
        for arg in file_args(words) + inputs:
            pattern = os.path.expanduser(arg)
            if not os.path.isabs(pattern):
                pattern = str(cwd / pattern)
            for name in glob.glob(pattern) or [pattern]:
                path = pathlib.Path(name)
                lines = text_lines(path)
                if lines is not None and lines > limit() and is_tracked(path):
                    return (
                        f"Blocked: {words[0]} on {arg} ({lines} lines, limit "
                        f"{limit()}). {HINT} head, tail, sed -n and pipes into "
                        "grep are fine."
                    )
    return None


def main() -> int:
    """Reads the hook payload and blocks whole reads of long files."""
    try:
        payload = json.load(sys.stdin)
        tool_input = payload.get("tool_input") or {}
        cwd = pathlib.Path(payload.get("cwd") or os.getcwd())
        if payload.get("tool_name") == "Read":
            message = check_read(tool_input, cwd)
        elif payload.get("tool_name") == "Bash":
            message = check_bash(str(tool_input.get("command", "")), cwd)
        else:
            message = None
    except Exception:  # noqa: BLE001  # Fail open: errors never block the call.
        return 0
    if message:
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
