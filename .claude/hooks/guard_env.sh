#!/usr/bin/env bash
# PreToolUse hook: blocks any tool call that targets a .env file.
#
# The permission deny rules only match exact command shapes (`cat .env`), so
# `head .env` or a Python one-liner would slip past them. This checks the
# fields that name a file or run a command: file paths, search paths and globs,
# and Bash commands. It deliberately ignores file contents and search
# patterns, so docs that mention `.env` can still be edited. `.env.example` is
# allowed. It also blocks recursive grep from Bash when the search could reach
# a directory that holds a .env file.
#
# Bash commands are split into words. Unquoted words are always checked.
# Quoted words are checked only where they name a file: the operands of a
# file-reading command (cat, head, cp, source, grep's files but not its
# pattern, ...), a redirect target, or inline code run with -c/-e (python,
# node, bash, sh, ...) or eval. So `git commit -m "read .env"` is allowed but
# `cat ".env"` isn't. A command that can't be split (or has a heredoc) is
# checked as one string, as before.
#
# Fails closed: if no Python is available, or the payload can't be handled,
# the tool call is blocked (exit 2). HOOK_PYTHON overrides the interpreter.
set -uo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
# Hooks use only the standard library: HOOK_PYTHON if set, else python3.
if [[ -n "${HOOK_PYTHON:-}" && -x "$HOOK_PYTHON" ]]; then
  PY="$HOOK_PYTHON"
elif ! PY=$(command -v python3); then
  echo "Blocked: guard_env cannot run (no python3 on PATH)." >&2
  exit 2
fi

# shellcheck disable=SC2016  # the Python source mentions $( literally
GUARD_ROOT="$ROOT" "$PY" -I -c '
from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import shlex
import sys

ENV_RE = re.compile(
    r"(?<![\w)\]}])\.env(?!\.example(?![\w.]))(?![A-Za-z0-9_])", re.IGNORECASE
)
SEPARATOR_CHARS = set("();&|")
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
GREP_NAMES ={"grep", "egrep", "fgrep"}
SHORT_WITH_ARG = "efmABCdD"
LONG_WITH_ARG = {
    "--exclude-dir",
    "--exclude-from",
    "--max-count",
    "--after-context",
    "--before-context",
    "--context",
    "--binary-files",
    "--directories",
    "--devices",
    "--label",
}
ENV_MESSAGE = (
    "Blocked: .env holds secrets and is off limits to agents. Use "
    ".env.example for variable names, and ask the user if a value is needed."
)
GREP_MESSAGE = (
    "Blocked: this recursive grep could read a .env file. Use the Grep tool, "
    "or narrow the path (for example: grep -rn foo src/)."
)


def holds_env_file(directory):
    try:
        names = os.listdir(directory)
    except OSError:
        return False
    return any(
        n.lower().startswith(".env")
        and n.lower() != ".env.example"
        and os.path.isfile(os.path.join(directory, n))
        for n in names
    )


def sensitive_dirs(root):
    candidates = [root]
    try:
        candidates += [
            e.path for e in os.scandir(root) if e.is_dir(follow_symlinks=False)
        ]
    except OSError:
        pass
    return [os.path.realpath(d) for d in candidates if holds_env_file(d)]


def reaches(path, directories):
    prefix = path.rstrip("/") + "/"
    return any(d == path or d.startswith(prefix) for d in directories)


def covers_env(pattern):
    return any(fnmatch.fnmatch(n, pattern) for n in (".env", ".env.local"))


def resolve(operand, cwd, root):
    if "$" in operand or "`" in operand:
        return [root]
    path = os.path.expanduser(operand)
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return [os.path.realpath(p) for p in glob.glob(path) or [path]]


def next_cwd(args, cwd, root):
    targets = [a for a in args if not a.startswith("-")]
    if not targets:
        return os.path.realpath(os.path.expanduser("~"))
    if targets[0] == "-" or "$" in targets[0] or "`" in targets[0]:
        return root
    return resolve(targets[0], cwd, root)[0]


def unsafe_recursive_grep(args, cwd, root, directories):
    recursive = covered = pattern_given = False
    operands = []
    options_done = False
    i = 0
    while i < len(args):
        arg = args[i]
        if options_done or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
        elif arg == "--":
            options_done = True
        elif arg.startswith("--"):
            name, has_value, value = arg.partition("=")
            takes_arg = name in LONG_WITH_ARG or name in (
                "--include",
                "--exclude",
                "--regexp",
                "--file",
            )
            if not has_value and takes_arg and i + 1 < len(args):
                i += 1
                value = args[i]
            if name in ("--recursive", "--dereference-recursive"):
                recursive = True
            elif name == "--include":
                covered = True
            elif name == "--exclude":
                covered = covered or covers_env(value)
            elif name in ("--regexp", "--file"):
                pattern_given = True
        else:
            letters = arg[1:]
            for position, letter in enumerate(letters):
                if letter in "rR":
                    recursive = True
                if letter in SHORT_WITH_ARG:
                    pattern_given = pattern_given or letter in "ef"
                    value = letters[position + 1 :]
                    if not value and i + 1 < len(args):
                        i += 1
                        value = args[i]
                    if letter == "d" and value == "recurse":
                        recursive = True
                    break
        i += 1
    if not recursive or covered:
        return False
    if not pattern_given:
        operands = operands[1:]
    paths = operands or [cwd]
    return any(
        reaches(p, directories) for operand in paths for p in resolve(operand, cwd, root)
    )


def is_redirect(word):
    return bool(word) and all(c in "<>&|" for c in word)


def is_separator(token):
    return set(token) <= SEPARATOR_CHARS


def strip_redirects(words):
    kept = []
    skip = False
    for index, word in enumerate(words):
        if skip:
            skip = False
        elif is_redirect(word):
            skip = True
        elif word.isdigit() and index + 1 < len(words) and is_redirect(words[index + 1]):
            continue
        else:
            kept.append(word)
    return kept


def recursive_grep_blocked(command, root, cwd):
    try:
        lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return False
    directories = sensitive_dirs(root)
    if not directories:
        return False
    words = []
    for token in tokens + [";"]:
        if not is_separator(token):
            words.append(token)
            continue
        words = strip_redirects(words)
        while words and (re.fullmatch(r"\w+=.*", words[0]) or words[0] in KEYWORDS):
            words = words[1:]
        if words:
            name = os.path.basename(words[0])
            if name == "cd":
                cwd = next_cwd(words[1:], cwd, root)
            elif name in GREP_NAMES and unsafe_recursive_grep(
                words[1:], cwd, root, directories
            ):
                return True
        words = []
    return False


QUOTED = "\x01"
READERS = {
    "cat", "tac", "head", "tail", "less", "more", "most", "bat", "batcat", "view",
    "nl", "od", "xxd", "hexdump", "strings", "base64", "base32", "wc", "cut",
    "sort", "uniq", "paste", "join", "comm", "fold", "rev", "column", "diff",
    "cmp", "source", ".", "cp", "mv", "ln", "install", "rsync", "scp", "tar",
    "zip", "gzip", "bzip2", "xz", "jq", "yq", "vi", "vim", "nvim", "nano",
    "emacs", "ed", "open", "xdg-open", "dd", "iconv", "tee", "file", "stat",
    "md5sum", "sha1sum", "sha256sum", "shasum", "pr", "expand", "fmt", "split",
    "csplit", "truncate", "touch", "rm", "chmod", "chown", "dotenv",
}
PATTERN_FIRST = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "sed", "awk", "gawk"}
INTERPRETERS = re.compile(
    r"(python[0-9.]*|pypy[0-9.]*|node|nodejs|deno|bun|bash|sh|zsh|dash|ksh|fish"
    r"|perl|ruby|php|osascript)"
)
INLINE_LETTERS = set("ceEp")
WRAPPERS = {"sudo", "doas", "env", "nohup", "nice", "command", "exec", "builtin",
            "time", "xargs", "stdbuf", "timeout"}


def mask_quotes(command):
    """Copies command with every quoted character replaced by QUOTED.

    Quote marks and backslashes stay, so shlex splits the copy into the same
    words, each as long as the real one. Double-quoted text with $( or a
    backtick runs code, so it stays as is (checked like unquoted text).
    """
    out = []
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\":
            out.append(c + QUOTED if i + 1 < n else c)
            i += 2
        elif c == "\x27":
            end = command.find(c, i + 1)
            if end < 0:
                raise ValueError("unclosed quote")
            out.append(c + QUOTED * (end - i - 1) + c)
            i = end + 1
        elif c == "\"":
            j, body = i + 1, []
            while j < n and command[j] != c:
                if command[j] == "\\" and j + 1 < n:
                    body.append(QUOTED if command[j + 1] in "\"\\" else QUOTED * 2)
                    j += 2
                else:
                    body.append(QUOTED)
                    j += 1
            if j >= n:
                raise ValueError("unclosed quote")
            raw = command[i : j + 1]
            runs_code = "$(" in raw or "`" in raw
            out.append(raw if runs_code else c + "".join(body) + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def split_words(command):
    """Splits a command as the grep check does. Returns (value, mask) pairs.

    In each mask, QUOTED marks a character that came from quoted text.
    Raises ValueError when the command cannot be split reliably.
    """
    if "<<" in command or QUOTED in command:
        raise ValueError("heredoc or control character")
    command = command.replace("\n", " ; ")

    def lex(text):
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)

    values = lex(command)
    masks = lex(mask_quotes(command))
    if len(values) != len(masks) or any(
        len(v) != len(m) for v, m in zip(values, masks)
    ):
        raise ValueError("quote tracking lost alignment")
    return list(zip(values, masks))


def unquoted_env(value, mask):
    """True if a .env match in value includes an unquoted character."""
    return any(
        any(mask[k] != QUOTED for k in range(m.start(), m.end()))
        for m in ENV_RE.finditer(value)
    )


def file_operands(name, args):
    """Returns the args of a file-reading command that may name files."""
    if name not in PATTERN_FIRST:
        return args
    kept, pattern_given, i = [], False, 0
    awk = name in ("awk", "gawk")
    sed = name == "sed"
    while i < len(args):
        arg = args[i]
        if arg in ("-e", "--regexp", "--expression") and not awk:
            pattern_given = True
            i += 2
            continue
        if arg.startswith(("--regexp=", "--expression=")) or (
            arg.startswith("-e") and not arg.startswith("--") and not awk
        ):
            pattern_given = True
        elif arg in ("-f", "--file") or arg.startswith(("--file=", "-f")):
            pattern_given = True
            kept.append(arg)
        elif arg.startswith("-") and arg != "-":
            kept.append(arg)
            letters = arg[1:] if not arg.startswith("--") else ""
            takes = letters and letters[-1] in SHORT_WITH_ARG and not (sed or awk)
            if (takes or arg in LONG_WITH_ARG) and i + 1 < len(args):
                i += 1
                kept.append(args[i])
        elif not pattern_given:
            pattern_given = True
        else:
            kept.append(arg)
        i += 1
    return kept


def runs_inline_code(args):
    """True if an interpreter gets code on its command line (-c, -e, ...)."""
    for arg in args:
        if not arg.startswith("-") or arg == "--":
            return False
        if arg in ("--eval", "--print", "--command") or arg.startswith("--eval="):
            return True
        if not arg.startswith("--") and set(arg[1:]) & INLINE_LETTERS:
            return True
    return False


def command_name(words):
    """Drops wrappers (sudo, env, xargs, ...) and returns (name, args)."""
    while words:
        name = os.path.basename(words[0].strip("`"))
        if name not in WRAPPERS:
            return name, words[1:]
        words = words[1:]
        if name == "timeout" and words and not words[0].startswith("-"):
            words = words[1:]
        while words and (words[0].startswith("-") or re.fullmatch(r"\w+=.*", words[0])):
            words = words[1:]
    return "", []


def segment_names_env(words):
    """Checks one simple command: a list of (value, mask) pairs."""
    if any(unquoted_env(v, m) for v, m in words):
        return True
    plain = []
    after_redirect = False
    for value, _ in words:
        if after_redirect:
            if ENV_RE.search(value):
                return True
            after_redirect = False
        elif is_redirect(value):
            after_redirect = True
        else:
            plain.append(value)
    while plain and (re.fullmatch(r"\w+=.*", plain[0]) or plain[0] in KEYWORDS):
        plain = plain[1:]
    name, args = command_name(plain)
    if name in READERS or name in PATTERN_FIRST:
        checked = file_operands(name, args)
    elif name == "eval" or (
        INTERPRETERS.fullmatch(name) and runs_inline_code(args)
    ):
        checked = args
    else:
        checked = []
    return any(ENV_RE.search(arg) for arg in checked)


def command_names_env(command):
    """True if a Bash command reads, writes or runs a .env file."""
    try:
        words = split_words(command)
    except ValueError:
        return bool(ENV_RE.search(command))
    segment = []
    for value, mask in words + [(";", ";")]:
        if mask == value and is_separator(value):
            if segment_names_env(segment):
                return True
            segment = []
        else:
            segment.append((value, mask))
    return False


def main():
    payload = json.load(sys.stdin)
    tool_input = payload.get("tool_input") or {}
    # Only fields that point at files or run commands; never content or regexes.
    fields = ("file_path", "notebook_path", "path", "glob")
    if payload.get("tool_name") == "Glob":
        fields += ("pattern",)
    targets = [str(tool_input[f]) for f in fields if tool_input.get(f)]
    command = str(tool_input.get("command") or "")
    if any(ENV_RE.search(t) for t in targets) or (
        command and command_names_env(command)
    ):
        print(ENV_MESSAGE, file=sys.stderr)
        sys.exit(2)
    root = os.path.realpath(os.environ["GUARD_ROOT"])
    cwd = os.path.realpath(payload.get("cwd") or root)
    if command and recursive_grep_blocked(command, root, cwd):
        print(GREP_MESSAGE, file=sys.stderr)
        sys.exit(2)


try:
    main()
except SystemExit:
    raise
except Exception as error:
    print("Blocked: guard_env failed (%s)." % type(error).__name__, file=sys.stderr)
    sys.exit(2)
'
status=$?
# Python exits 1 on a syntax error or crash outside main(); treat as a block.
[[ $status -eq 0 ]] && exit 0
exit 2
