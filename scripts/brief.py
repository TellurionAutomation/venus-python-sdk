#!/usr/bin/env python3
"""Prints the shared facts a specialist needs before starting a brief.

The Senior Dev's brief lists the files the specialist may change and says
what to do. The specialist's first step is this script with those paths. It
prints each file with its line count (marking shared contracts), the verify
command, and the shared contracts from .claude/contracts.txt. The rules in
CLAUDE.md aren't repeated: every agent already loads CLAUDE.md.

The verify component is worked out from the paths: a path whose first folder
is a component from `scripts/verify.sh --list` uses that component, and so
does a bare component name (`backend`). Anything else uses `root` if there is
one. A bare argument that names an existing folder is read as that folder
(`backend` is `backend/`). With no match it falls back to the full
`scripts/verify.sh`.

Usage:
  scripts/brief.py --files <path, dir/ or glob>...
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

import changes

MAX_FILES_PER_GLOB = 25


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
    out += file_lines(globs, repo_files(), root)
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
    parser.add_argument(
        "--files", nargs="+", required=True, metavar="PATH", help="allowed paths"
    )
    args = parser.parse_args(argv)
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
