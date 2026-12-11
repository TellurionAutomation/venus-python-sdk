"""Shared helpers for reading the working tree's changes since HEAD.

Imported by the scripts in this folder (review_tier.py, review.py). Covers
tracked changes from `git diff` and untracked files, which count as wholly
added. Standard library only.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import pathlib
import re
import subprocess

# git's well-known empty tree, used as the base before the first commit.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
CONTRACTS_FILE = pathlib.Path(".claude/contracts.txt")
# Written by the scripts themselves; never part of a change under review.
BOOKKEEPING = (".claude/review/",)
# Generated dependency lockfiles: never counted for a review tier or sent to the
# reviewer. Any other *.lock file counts too (see is_lockfile).
LOCKFILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lockb",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "composer.lock",
    }
)
HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitError(RuntimeError):
    """Raised when a git command fails."""


@dataclasses.dataclass
class Hunk:
    """One diff hunk: where it sits and the lines it removes and adds.

    Attributes:
        path: File path relative to the repo root.
        old_start: First line of the hunk in HEAD's version.
        old_count: Number of HEAD lines the hunk covers.
        new_start: First line of the hunk in the working tree.
        new_count: Number of working-tree lines the hunk covers.
        removed: Removed lines, without the leading "-".
        added: Added lines, without the leading "+".
    """

    path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    removed: list[str] = dataclasses.field(default_factory=list)
    added: list[str] = dataclasses.field(default_factory=list)


def split_joined(paths: list[str]) -> list[str]:
    """Splits arguments that hold several paths joined by whitespace.

    zsh doesn't word-split an unquoted $VAR, so `review.py queue add $FILES`
    passes every path as one argument. An argument that names no existing file
    and contains whitespace is split; anything else is kept as given.

    Args:
        paths: The path arguments as received.

    Returns:
        One path per item.
    """
    out = []
    for path in paths:
        if any(c.isspace() for c in path) and not pathlib.Path(path).exists():
            out += path.split()
        else:
            out.append(path)
    return out


def git(*args: str, check: bool = True) -> str:
    """Runs git and returns its stdout.

    Args:
        *args: Arguments after `git`.
        check: Raise GitError on a non-zero exit when true.

    Returns:
        The command's stdout.

    Raises:
        GitError: If the command fails and check is true.
    """
    result = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def repo_root() -> pathlib.Path:
    """Returns the absolute path of the repository root."""
    return pathlib.Path(git("rev-parse", "--show-toplevel").strip())


def base() -> str:
    """Returns HEAD, or the empty tree in a repo with no commits yet."""
    if git("rev-parse", "--verify", "-q", "HEAD", check=False).strip():
        return "HEAD"
    return EMPTY_TREE


def untracked_files() -> list[str]:
    """Returns untracked, non-ignored files relative to the repo root."""
    return [
        line
        for line in git("ls-files", "--others", "--exclude-standard").splitlines()
        if line
    ]


def changed_files(since: str | None = None) -> list[str]:
    """Returns every file changed since a commit, tracked or untracked, sorted.

    Args:
        since: Commit to compare the working tree against. None means HEAD.
    """
    ref = since or base()
    tracked = git("diff", "--name-only", "--no-renames", ref).splitlines()
    return sorted(
        {p for p in tracked + untracked_files() if p and not is_bookkeeping(p)}
    )


def is_bookkeeping(path: str) -> bool:
    """True for files the scripts write, which are never under review."""
    return path.startswith(BOOKKEEPING)


def is_lockfile(path: str) -> bool:
    """True for generated dependency lockfiles, by file name."""
    name = pathlib.PurePosixPath(path).name
    return name in LOCKFILES or name.endswith(".lock")


def read_lines(path: pathlib.Path) -> list[str] | None:
    """Returns a file's lines, or None if it's missing, binary or unreadable."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace").splitlines()


def parse_diff(text: str) -> list[Hunk]:
    """Parses unified diff text into hunks.

    Args:
        text: Output of `git diff` (any context size, no renames).

    Returns:
        The hunks in order. Binary files produce none.
    """
    hunks: list[Hunk] = []
    path = ""
    current: Hunk | None = None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            current = None
            continue
        # File headers only appear before a file's first hunk; inside a hunk,
        # "--- x" is a removed line that starts with "-- ".
        if current is None and line.startswith("--- a/"):
            path = line[6:]
            continue
        if current is None and line.startswith("+++ b/"):
            path = line[6:]
            continue
        match = HUNK_HEADER.match(line)
        if match:
            old_start, old_count, new_start, new_count = match.groups()
            current = Hunk(
                path,
                int(old_start),
                1 if old_count is None else int(old_count),
                int(new_start),
                1 if new_count is None else int(new_count),
            )
            hunks.append(current)
            continue
        if current is None:
            continue
        if line.startswith("-"):
            current.removed.append(line[1:])
        elif line.startswith("+"):
            current.added.append(line[1:])
    return hunks


def diff_hunks(
    paths: list[str] | None = None, context: int = 0, since: str | None = None
) -> list[Hunk]:
    """Returns the hunks changed since a commit, untracked files included.

    Args:
        paths: Limit to these repo-relative paths. None means every change.
        context: Lines of context git uses when splitting hunks.
        since: Commit to compare the working tree against. None means HEAD.

    Returns:
        Hunks for tracked changes, then one all-added hunk per untracked text
        file.
    """
    args = ["diff", f"-U{context}", "--no-renames", "--no-color", since or base()]
    if paths is not None:
        if not paths:
            return []
        args += ["--", *paths]
    hunks = [h for h in parse_diff(git(*args)) if not is_bookkeeping(h.path)]
    root = repo_root()
    wanted = None if paths is None else set(paths)
    for path in untracked_files():
        if (wanted is not None and path not in wanted) or is_bookkeeping(path):
            continue
        lines = read_lines(root / path)
        if lines is None:
            continue
        hunks.append(Hunk(path, 0, 0, 1 if lines else 0, len(lines), [], lines))
    return hunks


def short(ref: str) -> str:
    """Returns the abbreviated hash of a ref, or the ref itself if unknown."""
    out = git("rev-parse", "--short", ref, check=False).strip()
    return out or ref


def load_globs(path: pathlib.Path) -> list[str]:
    """Reads a glob list: one per line, blank lines and # comments ignored."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def matches(path: str, pattern: str) -> bool:
    """Matches a path the way gate.sh does.

    A trailing slash matches everything under that directory. Anything else
    is a shell-style glob over the whole path, where `*` also crosses `/`.

    Args:
        path: Repo-relative file path.
        pattern: Glob or directory with a trailing slash.

    Returns:
        True if the path is covered by the pattern.
    """
    if pattern.endswith("/"):
        return path.startswith(pattern)
    return fnmatch.fnmatchcase(path, pattern)


def matching(path: str, patterns: list[str]) -> str | None:
    """Returns the first pattern that covers path, or None."""
    for pattern in patterns:
        if matches(path, pattern):
            return pattern
    return None
