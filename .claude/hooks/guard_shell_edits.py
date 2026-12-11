"""Decides whether a Bash command writes to a file. Used by guard_shell_edits.sh.

Reads a PreToolUse payload on stdin and exits 2 with a message on stderr when
the command edits files through the shell. Anything that cannot be parsed is
allowed.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator

Token = tuple[str, bool]

MESSAGE = (
    "Blocked: edit files with the Edit or Write tools, not the shell, so the "
    "change is visible and gets formatted. For the same edit across many "
    "files, hand it to chore-dev or propose a script."
)
SEPARATORS = {";", "&&", "||", "|", "&", "|&", "(", ")", ";;"}
OPERATOR_CHARS = "|&;()<>"
OPERATORS = (
    "<<<",
    "&>>",
    "&&",
    "||",
    ";;",
    "|&",
    ">>",
    "&>",
    ">|",
    ">&",
    "<&",
    "<>",
    "<<",
)
HEREDOC_RE = re.compile(r"<<(-?)\s*(['\"]?)([\w.-]+)\2")
HEREDOC_MARK = "\x00"
# Words that start a command position but are not the command itself.
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"}
WRAPPERS = {"time", "env", "command", "exec", "nohup", "sudo"}
XARGS_OPTIONS_WITH_ARG = {"-I", "-L", "-n", "-P", "-s", "-d", "-E", "-a"}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
REDIRECTS = {">", ">>", "&>", "&>>", ">|", ">&"}
SAFE_TARGETS = ("/dev/null", "/dev/stderr", "/dev/stdout", "/dev/tty")
TEMP_PREFIXES = ("/tmp/", "/private/tmp/", "$TMPDIR/", "${TMPDIR}/")
PYTHON_RE = re.compile(r"python[\d.]*")
SHELLS = {"bash", "sh", "zsh"}
SED_INPLACE_RE = re.compile(r"-[A-Za-z]*i[A-Za-z.]*|--in-place.*")
PERL_INPLACE_RE = re.compile(r"-[pnals0-9]*i[\w.]*")
CODE_WRITE_RE = re.compile(
    r"write_text|write_bytes|writelines\s*\("
    r"|(?<!stdout)(?<!stderr)\.write\s*\("
    r"|\bos\.(remove|rename|replace|unlink|rmdir|mkdir|makedirs)\b"
    r"|\bshutil\.(copy|move|rmtree)"
    r"|\.(unlink|rename|touch)\s*\("
    r"|\bopen\s*\([^)]*?,\s*(mode\s*=\s*)?['\"][rbtU]*[wax+]"
    r"|\bopen\s*\([^)]*mode\s*=\s*['\"][rbtU]*[wax+]"
    r"|writeFile|appendFile|createWriteStream"
    r"|\bfs\.(rm|rmSync|unlink|unlinkSync|rename|renameSync|copyFile|mkdir)"
)


def split_heredocs(text: str) -> tuple[str, list[str]]:
    """Returns the command with heredoc bodies removed, plus the bodies.

    Unquoted newlines become `;` so the tokenizer sees command boundaries.
    """
    out: list[str] = []
    bodies: list[str] = []
    pending: list[tuple[str, bool]] = []
    quote = ""
    i = 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            out.append(c)
            quote = "" if c == "'" else quote
        elif quote == '"':
            if c == "\\" and i + 1 < len(text):
                out.append(text[i : i + 2])
                i += 1
            else:
                out.append(c)
                quote = "" if c == '"' else quote
        elif c == "\\" and text[i + 1 : i + 2] == "\n":
            out.append(" ")
            i += 1
        elif c == "\\":
            out.append(text[i : i + 2])
            i += 1
        elif c in "'\"":
            quote = c
            out.append(c)
        elif c == "#" and (not out or out[-1] in " \t\n;"):
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif text.startswith("<<<", i):
            out.append("<<<")
            i += 2
        elif text.startswith("<<", i):
            match = HEREDOC_RE.match(text, i)
            if match:
                pending.append((match.group(3), bool(match.group(1))))
                out.append(f" {HEREDOC_MARK} ")
                i = match.end() - 1
            else:
                out.append(c)
        elif c == "\n":
            out.append(";")
            for delimiter, strip_tabs in pending:
                lines = []
                i += 1
                while i < len(text):
                    end = text.find("\n", i)
                    end = len(text) if end < 0 else end
                    line = text[i:end]
                    i = end
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    lines.append(line)
                    i += 1
                bodies.append("\n".join(lines))
            pending = []
        else:
            out.append(c)
        i += 1
    if quote:
        raise ValueError("unterminated quote")
    return "".join(out), bodies


def tokenize(text: str) -> list[Token]:
    """Splits shell text into (text, is_operator) tokens.

    Quotes and backslashes are removed from words, and a quoted or escaped
    operator character stays part of its word instead of becoming an operator.
    """
    tokens: list[Token] = []
    word: list[str] = []
    in_word = False
    quote = ""
    i = 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word.append(c)
        elif quote == '"':
            if c == "\\" and i + 1 < len(text):
                i += 1
                word.append(text[i])
            elif c == '"':
                quote = ""
            else:
                word.append(c)
        elif c in "'\"":
            quote = c
            in_word = True
        elif c == "\\" and i + 1 < len(text):
            i += 1
            word.append(text[i])
            in_word = True
        elif c.isspace() or c in OPERATOR_CHARS:
            if in_word:
                tokens.append(("".join(word), False))
                word, in_word = [], False
            if not c.isspace():
                operator = next((op for op in OPERATORS if text.startswith(op, i)), c)
                tokens.append((operator, True))
                i += len(operator) - 1
        else:
            word.append(c)
            in_word = True
        i += 1
    if quote:
        raise ValueError("unterminated quote")
    if in_word:
        tokens.append(("".join(word), False))
    return tokens


def is_allowed_target(target: str, after_fd_redirect: bool) -> bool:
    """Returns True if redirecting output to `target` is not a file edit."""
    if target in SAFE_TARGETS or target.startswith(TEMP_PREFIXES):
        return True
    return after_fd_redirect and (target.isdigit() or target == "-")


def writes_code(code: str) -> bool:
    """Returns True if inline interpreter code looks like it writes files."""
    return bool(CODE_WRITE_RE.search(code))


def inline_code(args: list[str], bodies: list[str]) -> str | None:
    """Returns the inline code an interpreter would run, or None if it runs a file."""
    for index, arg in enumerate(args):
        if re.fullmatch(r"-[A-Za-z]*[cep]", arg) or arg in ("--eval", "--print"):
            return args[index + 1] if index + 1 < len(args) else ""
    positional = [a for a in args if not a.startswith("-") or a == "-"]
    if not positional or positional[0] == "-":
        return "\n".join(bodies)
    return None


def strip_prefix(words: list[str]) -> list[str]:
    """Drops assignments, shell keywords and wrapper commands before the command."""
    while words:
        if re.fullmatch(r"\w+=.*", words[0]) or words[0] in KEYWORDS:
            words = words[1:]
        elif os.path.basename(words[0]) in WRAPPERS:
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[1:]
        else:
            break
    return words


def xargs_command(args: list[str]) -> list[str]:
    """Returns the command that follows xargs and its options."""
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in XARGS_OPTIONS_WITH_ARG else 1
    return args[index:]


def find_commands(args: list[str]) -> Iterator[list[str]]:
    """Yields each command run by find's -exec, -execdir, -ok or -okdir."""
    index = 0
    while index < len(args):
        if args[index] in FIND_EXEC:
            end = index + 1
            while end < len(args) and args[end] not in (";", "+"):
                end += 1
            yield args[index + 1 : end]
            index = end
        index += 1


def command_writes(words: list[str], bodies: list[str]) -> bool:
    """Returns True if one simple command (words, no operators) edits files."""
    words = strip_prefix([w for w in words if w != HEREDOC_MARK])
    if not words:
        return False
    name = os.path.basename(words[0])
    args = words[1:]
    if name == "xargs":
        return command_writes(xargs_command(args), bodies)
    if name == "find":
        return any(command_writes(c, bodies) for c in find_commands(args))
    if name == "sed":
        return any(SED_INPLACE_RE.fullmatch(a) for a in args if a.startswith("-"))
    if name in ("perl", "ruby"):
        return any(PERL_INPLACE_RE.fullmatch(a) for a in args if a.startswith("-"))
    if name in ("awk", "gawk"):
        return "-i" in args and "inplace" in args
    if name in ("tee", "sponge"):
        return any(
            not a.startswith("-") and not is_allowed_target(a, False) for a in args
        )
    if name in SHELLS and "-c" in args[:-1]:
        return check_command(args[args.index("-c") + 1])
    if PYTHON_RE.fullmatch(name) or name in ("node", "nodejs"):
        code = inline_code(args, bodies)
        return code is not None and writes_code(code)
    return False


def check_command(command: str) -> bool:
    """Returns True if the shell command should be blocked."""
    text, bodies = split_heredocs(command)
    tokens = tokenize(text)
    words: list[str] = []
    index = 0
    while index <= len(tokens):
        token, is_operator = tokens[index] if index < len(tokens) else (";", True)
        if is_operator and token in SEPARATORS:
            if command_writes(words, bodies):
                return True
            words = []
        elif is_operator and token in REDIRECTS:
            target = tokens[index + 1][0] if index + 1 < len(tokens) else ""
            if not is_allowed_target(target, token == ">&"):
                return True
            index += 1
        else:
            words.append(token)
        index += 1
    return False


def main() -> int:
    """Reads the hook payload and blocks file-writing Bash commands."""
    try:
        payload = json.load(sys.stdin)
        command = str((payload.get("tool_input") or {}).get("command", ""))
        blocked = check_command(command)
    except Exception:  # noqa: BLE001 - fail open: an unparseable command is allowed.
        return 0
    if blocked:
        print(MESSAGE, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
