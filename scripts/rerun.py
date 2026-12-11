#!/usr/bin/env python3
"""Builds the RERUN command for a failed verify.sh step.

verify.sh pipes a failed step's output in and passes the repo root, the
step's directory and its command. This prints one shell command, to run
from the repo root, that reproduces only that failure:

  pytest     the FAILED/ERROR node ids, with --tb=short
  (exclude options are dropped whenever the command names files or tests)
  vitest     the failing test files (npm test scripts that use vitest)
  black      --check --diff on the files it would reformat
  ruff       check on the files with violations
  mypy       the files with errors
  prettier   --check on the files it warned about
  eslint     the files it reported
  anything else, or when no files can be found: the step's own command

At most MAX_TARGETS ids or files are named; the rest are counted in a
trailing shell comment (`# +N more`), so the line stays runnable and short.

Usage:
  <output> | python3 scripts/rerun.py <root> <dir> <command...>
"""

from __future__ import annotations

import os
import re
import shlex
import sys

PYTEST_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$")
VITEST_FAILED = re.compile(r"^\s*(?:FAIL|×|❯)\s+(\S+\.(?:test|spec)\.[cm]?[jt]sx?)")
BLACK_FILE = re.compile(r"^would reformat (.+)$")
LOCATED = re.compile(r"^(?:--> )?([^\s:()][^:()]*\.\w+)[:(]\d+")
PRETTIER_FILE = re.compile(r"^\[warn\] (.+\.\w+)$")

# Most test ids or files a RERUN line names. A run with hundreds of failures
# would otherwise print a line of tens of kilobytes.
MAX_TARGETS = 20


def unique(items: list[str]) -> list[str]:
    """Returns items without duplicates, keeping the first occurrence order."""
    return list(dict.fromkeys(items))


def found(pattern: re.Pattern[str], output: str) -> list[str]:
    """Returns the first group of every line the pattern matches."""
    return unique(
        [
            m.group(1).strip()
            for line in output.splitlines()
            if (m := pattern.match(line))
        ]
    )


def capped(items: list[str]) -> tuple[list[str], int]:
    """Returns the first MAX_TARGETS items and how many were left out."""
    return items[:MAX_TARGETS], max(0, len(items) - MAX_TARGETS)


# verify.sh shell functions that wrap a tool's command; not runnable on their own.
WRAPPERS = ("run_pytest", "run_mypy")


def tool_of(argv: list[str]) -> str:
    """Names the tool a step runs, from its command."""
    if argv and argv[0] in WRAPPERS:
        argv = argv[1:]
    if not argv:
        return ""
    name = os.path.basename(argv[0])
    # verify.sh adds --reporter=dot only to npm test scripts that use vitest.
    if (
        name == "npm"
        and argv[1:4] == ["run", "-s", "test"]
        and "--reporter=dot" in argv
    ):
        return "vitest"
    return name


def drop_option(argv: list[str], option: str) -> list[str]:
    """Removes an option and its value (`-m x`) or `--opt=value` from argv."""
    out: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
            continue
        if arg == option:
            skip = True
            continue
        if arg.startswith(option + "="):
            continue
        out.append(arg)
    return out


def without_targets(argv: list[str], directory: str) -> list[str]:
    """Drops trailing path arguments (like `.`) so files can replace them."""
    out = list(argv)
    while len(out) > 1 and os.path.exists(os.path.join(directory, out[-1])):
        out.pop()
    return out


def scoped(
    argv: list[str], output: str, root: str, directory: str
) -> tuple[list[str], int]:
    """Returns the rerun command for the step, scoped where possible.

    The second value is how many failing ids or files were left out of it.
    """
    tool = tool_of(argv)
    if argv and argv[0] in WRAPPERS:
        argv = argv[1:]
    if tool == "pytest":
        ids, more = capped(found(PYTEST_FAILED, output))
        base = drop_option(drop_option(argv, "-m"), "--ignore") if ids else argv
        base = [a for a in base if not a.startswith(("--tb", "-r"))]
        return base + ["--tb=short"] + ids, more
    if tool == "vitest":
        files, more = capped(found(VITEST_FAILED, output))
        base = [a for a in argv if not a.startswith("--reporter")]
        if base and base[-1] == "--":
            base = base[:-1]
        return base + (["--", *files] if files else []), more
    if tool == "black":
        files, more = capped(found(BLACK_FILE, output))
        if files:
            base = without_targets([a for a in argv if a != "-q"], directory)
            return drop_option(base, "--force-exclude") + ["--diff", *files], more
    if tool == "ruff":
        files, more = capped(found(LOCATED, output))
        if files:
            base = drop_option(without_targets(argv, directory), "--output-format")
            base = drop_option(base, "--extend-exclude")
            return [a for a in base if a != "-q"] + files, more
    if tool == "mypy":
        files, more = capped(
            [f for f in found(LOCATED, output) if f.endswith((".py", ".pyi"))]
        )
        if files:
            base = without_targets(drop_option(argv, "--exclude"), directory)
            return base + files, more
    if tool == "prettier":
        files, more = capped(found(PRETTIER_FILE, output))
        if files:
            return without_targets(argv, directory) + files, more
    if tool == "eslint":
        files, more = capped(
            unique(
                [
                    line.strip()
                    for line in output.splitlines()
                    if line.startswith(("/", root)) and os.path.isfile(line.strip())
                ]
            )
        )
        if files:
            return without_targets(argv, directory) + files, more
    return argv, 0


def relative(arg: str, directory: str) -> str:
    """Rewrites an absolute path under directory's tree relative to it."""
    if os.path.isabs(arg) and os.path.exists(arg):
        return os.path.relpath(arg, directory)
    return arg


def build(root: str, directory: str, argv: list[str], output: str) -> str:
    """Returns the full rerun command line, to run from the repo root."""
    argv, more = scoped(argv, output, root, directory)
    line = shlex.join(relative(arg, directory) for arg in argv)
    where = os.path.relpath(directory, root)
    if where != ".":
        line = f"cd {shlex.quote(where)} && {line}"
    return f"{line}  # +{more} more" if more else line


def main(argv: list[str]) -> int:
    """Reads the step output on stdin and prints the rerun command."""
    if len(argv) < 3:
        print("usage: rerun.py <root> <dir> <command...>", file=sys.stderr)
        return 64
    root, directory, command = argv[0], argv[1], argv[2:]
    print(build(root, directory, command, sys.stdin.read()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
