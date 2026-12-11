#!/usr/bin/env python3
"""Prints the shared facts a specialist needs before starting a brief.

The Senior Dev's brief lists the files the specialist may change and says
what to do. The specialist's first step is this script with those paths. It
prints each file with its line count (marking shared contracts), the verify
command, the shared contracts from .claude/contracts.txt, and an outline of
each large Python or Markdown file it names: classes and functions, or
headings, with their line ranges, so a range can be read without searching
first. The rules in CLAUDE.md aren't repeated: every agent already loads
CLAUDE.md.

The verify component is worked out from the paths: a path whose first folder
is a component from `scripts/verify.sh --list` uses that component, and so
does a bare component name (`backend`). Anything else uses `root` if there is
one. A bare argument that names an existing folder is read as that folder
(`backend` is `backend/`). With no match it falls back to the full
`scripts/verify.sh`.

Usage:
  scripts/brief.py --files <path, dir/ or glob>...
  scripts/brief.py --outline <file>...   outline only, any size (a spec, a module)
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import subprocess
import sys

import changes

MAX_FILES_PER_GLOB = 25
# --files outlines only files at least this long; shorter ones are cheap to read.
OUTLINE_MIN_LINES = 150
MAX_OUTLINE_ENTRIES = 80


def repo_files() -> list[str]:
    """Returns tracked and untracked, non-ignored files, sorted."""
    out = changes.git("ls-files", "--cached", "--others", "--exclude-standard")
    return sorted({line for line in out.splitlines() if line})


def line_count(path: pathlib.Path) -> str:
    """Returns "N lines", or "binary" for files that aren't text."""
    lines = changes.read_lines(path)
    if lines is None:
        return "binary"
    return "1 line" if len(lines) == 1 else f"{len(lines)} lines"


def file_lines(
    globs: list[str],
    files: list[str],
    root: pathlib.Path,
) -> list[str]:
    """Lists each allowed path or glob with the files it matches and sizes.

    Files that also match .claude/contracts.txt are marked CONTRACT.
    """
    contracts = changes.load_globs(root / changes.CONTRACTS_FILE)

    def describe(path: str) -> str:
        mark = ", CONTRACT" if changes.matching(path, contracts) else ""
        return f"{line_count(root / path)}{mark}"

    out: list[str] = []
    for glob in globs:
        matched = [path for path in files if changes.matches(path, glob)]
        if not matched:
            out.append(f"- `{glob}` (no files yet)")
            continue
        if matched == [glob]:
            out.append(f"- `{glob}` ({describe(glob)})")
            continue
        out.append(f"- `{glob}`")
        for path in matched[:MAX_FILES_PER_GLOB]:
            out.append(f"  - {path} ({describe(path)})")
        if len(matched) > MAX_FILES_PER_GLOB:
            out.append(f"  - ... and {len(matched) - MAX_FILES_PER_GLOB} more")
    return out


def python_outline(text: str) -> list[tuple[int, int, int, str]]:
    """Returns (depth, first, last, label) for classes and functions.

    Top-level definitions and those one level inside a class are listed;
    nested helpers inside functions are not.
    """
    entries: list[tuple[int, int, int, str]] = []

    def visit(nodes: list[ast.stmt], depth: int) -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                kind = "class"
            elif isinstance(node, ast.AsyncFunctionDef):
                kind = "async def"
            elif isinstance(node, ast.FunctionDef):
                kind = "def"
            else:
                continue
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            last = node.end_lineno or node.lineno
            entries.append((depth, first, last, f"{kind} {node.name}"))
            if isinstance(node, ast.ClassDef) and depth == 0:
                visit(node.body, 1)

    visit(ast.parse(text).body, 0)
    return entries


def markdown_outline(lines: list[str]) -> list[tuple[int, int, int, str]]:
    """Returns (depth, first, last, label) for each ATX heading.

    A section runs to the line before the next heading of the same or a
    higher level. Headings inside fenced code blocks are skipped.
    """
    found: list[tuple[int, int, str]] = []
    fence = ""
    for number, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not fence:
                fence = marker
            elif marker == fence:
                fence = ""
            continue
        if fence or not stripped.startswith("#") or len(line) - len(stripped) > 3:
            continue
        level = len(stripped) - len(stripped.lstrip("#"))
        rest = stripped[level:]
        if level > 6 or (rest and not rest[0].isspace()):
            continue
        title = rest.strip().rstrip("#").strip()
        if title:
            found.append((level, number, title))
    entries = []
    for index, (level, first, title) in enumerate(found):
        last = len(lines)
        for next_level, next_first, _ in found[index + 1 :]:
            if next_level <= level:
                last = next_first - 1
                break
        depth = level - min(item[0] for item in found)
        entries.append((depth, first, last, title))
    return entries


def outline(path: pathlib.Path) -> list[str] | None:
    """Returns indented `first-last  label` lines, or None for other types.

    A Python file that doesn't parse gets one line saying so.
    """
    suffix = path.suffix.lower()
    if suffix not in (".py", ".pyi", ".md", ".markdown"):
        return None
    lines = changes.read_lines(path)
    if lines is None:
        return None
    if suffix in (".md", ".markdown"):
        entries = markdown_outline(lines)
    else:
        try:
            entries = python_outline("\n".join(lines))
        except (SyntaxError, ValueError) as error:
            return [f"  (not parsed: {error})"]
    out = [
        f"{'  ' * (depth + 1)}{first}-{last}  {label}"
        for depth, first, last, label in entries[:MAX_OUTLINE_ENTRIES]
    ]
    if len(entries) > MAX_OUTLINE_ENTRIES:
        out.append(f"  ... and {len(entries) - MAX_OUTLINE_ENTRIES} more")
    return out or ["  (no definitions or headings)"]


def outline_section(
    globs: list[str], files: list[str], root: pathlib.Path
) -> list[str]:
    """Outlines the large Python and Markdown files named exactly in globs."""
    out: list[str] = []
    for glob in globs:
        if glob not in files:
            continue
        lines = changes.read_lines(root / glob)
        if lines is None or len(lines) < OUTLINE_MIN_LINES:
            continue
        entries = outline(root / glob)
        if entries:
            out += [f"- `{glob}`", *entries]
    if not out:
        return []
    return ["", "## Outline (lines; Read just the range you need)", *out]


def components(root: pathlib.Path) -> list[str]:
    """Returns component names from `scripts/verify.sh --list`, in order."""
    try:
        result = subprocess.run(
            ["bash", str(root / "scripts/verify.sh"), "--list"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    names: list[str] = []
    for line in result.stdout.splitlines():
        name = line.split(" ", 1)[0]
        if name and name not in names:
            names.append(name)
    return names


def verify_command(globs: list[str], known: list[str]) -> str:
    """Works out the verify command for paths from their first folder.

    Args:
        globs: Owned paths and globs.
        known: Component names from verify.sh --list.

    Returns:
        One `scripts/verify.sh <component>` per component, joined with &&, or
        plain `scripts/verify.sh` when nothing matches.
    """
    picked: list[str] = []
    for glob in globs:
        first = glob.split("/", 1)[0] if "/" in glob else glob
        if first in known:
            name = first
        elif "root" in known:
            name = "root"
        else:
            return "scripts/verify.sh"
        if name not in picked:
            picked.append(name)
    if not picked:
        return "scripts/verify.sh"
    return " && ".join(f"scripts/verify.sh {name}" for name in picked)


def as_dir(path: str, root: pathlib.Path) -> str:
    """Adds the trailing slash to a bare path that names an existing folder."""
    if path and not path.endswith("/") and (root / path).is_dir():
        return path + "/"
    return path


def brief(root: pathlib.Path, globs: list[str]) -> list[str]:
    """Builds the lines to print."""
    out = ["# Brief facts", "", "## Files you may change"]
    files = repo_files()
    out += file_lines(globs, files, root)
    out += outline_section(globs, files, root)
    out += ["", "## Verify", verify_command(globs, components(root))]
    out.append("Run it, then use its RERUN: lines rather than building commands.")
    out += ["", "## Shared contracts (stop and ask before changing these)"]
    contracts = changes.load_globs(root / changes.CONTRACTS_FILE)
    out += [f"- `{glob}`" for glob in contracts] or ["- none listed"]
    return out


def main(argv: list[str] | None = None) -> int:
    """Parses arguments and prints the brief's shared facts."""
    parser = argparse.ArgumentParser(
        description="Print the files, verify command and contracts for a brief."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--files", nargs="+", metavar="PATH", help="allowed paths")
    group.add_argument(
        "--outline", nargs="+", metavar="FILE", help="print only these outlines"
    )
    args = parser.parse_args(argv)
    if args.outline:
        status = 0
        for name in changes.split_joined(args.outline):
            path = pathlib.Path(name)
            entries = outline(path) if path.is_file() else ["  (no such file)"]
            if path.is_file() and entries is None:
                entries = ["  (no outline for this file type)"]
            status |= not path.is_file()
            print("\n".join([f"- `{name}`", *(entries or [])]))
        return status
    try:
        root = changes.repo_root()
        globs = [
            as_dir(path.removeprefix("./"), root)
            for path in changes.split_joined(args.files)
        ]
        print("\n".join(brief(root, globs)))
    except changes.GitError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
