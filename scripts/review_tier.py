#!/usr/bin/env python3
"""Classifies the changes since HEAD into a review tier.

Prints exactly one line:

    REVIEW: always (<reason>)
    REVIEW: batch (<reason>)
    REVIEW: skip (<reason>)

Lockfiles (changes.LOCKFILES, any *.lock) are left out of every rule below;
a change to nothing but lockfiles is skip.

Rules 5, 6, 8 and 9 only look at files whose own change isn't docs, comments
or config values (the kinds rule 4 names), so a small code change that comes
with a long README edit still counts as small.

Rules, first match wins:

  1. always: a changed file matches a glob in .claude/contracts.txt.
  2. always: a path looks security-sensitive (a word of the path is in
     SECURITY_WORDS, splitting on / _ - . and camelCase, so auth/ and
     authToken.ts count but authors/ and tokenizer.py don't; or
     .github/workflows/, a Dockerfile) or a changed script uses sudo.
  3. always: a changed path is under .claude/ (agent definitions, hooks,
     settings, contracts.txt). These are the guardrails, so even a one-line
     edit or a docs-looking agents/*.md change is reviewed. .claude/review/
     is bookkeeping and never counted.
  4. skip: every changed file is docs, a comment-only edit, or a config-value
     edit (same keys, new values), and none is a dependency manifest.
  5. always: ALWAYS_LINES or more changed lines in total.
  6. always: one hunk removes and adds REWRITE_LINES or more lines each,
     which approximates a rewrite.
  7. batch: a dependency manifest changed (package.json, pyproject.toml,
     requirements*.txt, Cargo.toml, go.mod, Gemfile). Adding or bumping a
     dependency is a Senior Dev decision, so it is never skip.
  8. skip: fewer than SKIP_LINES changed lines.
  9. batch: everything else.

This is a heuristic over paths and diff shape. It can't see meaning: a
one-line change to a shared interface outside contracts.txt, or a risky
change in an innocently named file, comes out as skip or batch. If the
classifier itself fails, it says always.

Usage:
  python3 scripts/review_tier.py
"""

from __future__ import annotations

import pathlib
import re
import sys

import changes

ALWAYS_LINES = 50
SKIP_LINES = 20
REWRITE_LINES = 15
SECURITY_WORDS = frozenset(
    {
        "auth",
        "authn",
        "authz",
        "oauth",
        "authentication",
        "authorization",
        "secret",
        "secrets",
        "token",
        "tokens",
        "crypto",
        "cryptography",
        "permission",
        "permissions",
    }
)
# Splits a path into words: on / _ - . and other punctuation, and camelCase.
PATH_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
DOC_SUFFIXES = {".md", ".markdown", ".rst", ".adoc"}
DOC_DIRS = {"docs", "doc"}
HASH_COMMENT_SUFFIXES = {
    ".py",
    ".sh",
    ".bash",
    ".zsh",
    ".yml",
    ".yaml",
    ".toml",
    ".cfg",
    ".ini",
    ".rb",
    ".pl",
    ".r",
}
SLASH_COMMENT_SUFFIXES = {
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".swift",
    ".css",
    ".scss",
    ".less",
}
DASH_COMMENT_SUFFIXES = {".sql", ".lua"}
CONFIG_SUFFIXES = {
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".properties",
}
MANIFESTS = frozenset(
    {"package.json", "pyproject.toml", "Cargo.toml", "go.mod", "Gemfile"}
)
CONFIG_KEY = re.compile(r"""^\s*["']?([\w.\-/@]+)["']?\s*[:=]""")
AGENT_CONFIG = ".claude/"
SUDO = re.compile(r"(^|[\s;&|(`])sudo(\s|$)")


def is_doc(path: str) -> bool:
    """True for documentation files: markdown and friends, or under docs/."""
    pure = pathlib.PurePosixPath(path)
    return pure.suffix.lower() in DOC_SUFFIXES or (
        len(pure.parts) > 1 and pure.parts[0] in DOC_DIRS
    )


def is_manifest(path: str) -> bool:
    """True for files that declare dependencies (MANIFESTS, requirements*.txt)."""
    name = pathlib.PurePosixPath(path).name
    return name in MANIFESTS or (
        name.startswith("requirements") and name.endswith(".txt")
    )


def is_comment(path: str, line: str) -> bool:
    """True if the line is blank or a comment in the file's language."""
    text = line.strip()
    if not text:
        return True
    suffix = pathlib.PurePosixPath(path).suffix.lower()
    if suffix in HASH_COMMENT_SUFFIXES:
        return text.startswith("#") and not text.startswith("#!")
    if suffix in SLASH_COMMENT_SUFFIXES:
        return text.startswith(("//", "/*", "*", "*/"))
    if suffix in DASH_COMMENT_SUFFIXES:
        return text.startswith("--")
    return False


def is_config_value_edit(hunks: list[changes.Hunk]) -> bool:
    """True if every hunk swaps values under the same keys, one for one."""
    for hunk in hunks:
        if len(hunk.removed) != len(hunk.added) or not hunk.removed:
            return False
        for old, new in zip(hunk.removed, hunk.added):
            old_key = CONFIG_KEY.match(old)
            new_key = CONFIG_KEY.match(new)
            if not old_key or not new_key or old_key.group(1) != new_key.group(1):
                return False
    return True


def trivial_kind(path: str, hunks: list[changes.Hunk]) -> str | None:
    """Names why a file's change needs no review, or returns None."""
    if is_doc(path):
        return "docs"
    if not hunks:
        return None
    if all(is_comment(path, line) for h in hunks for line in h.removed + h.added):
        return "comments"
    suffix = pathlib.PurePosixPath(path).suffix.lower()
    if suffix in CONFIG_SUFFIXES and is_config_value_edit(hunks):
        return "config values"
    return None


def uses_sudo(path: str, root: pathlib.Path, hunks: list[changes.Hunk]) -> bool:
    """True if a shell script (by suffix or shebang) runs sudo."""
    lines = changes.read_lines(root / path)
    if lines is None:
        lines = [line for hunk in hunks for line in hunk.removed]
    if not lines:
        return False
    is_script = pathlib.PurePosixPath(path).suffix in {".sh", ".bash", ".zsh"}
    if not is_script and not lines[0].startswith("#!"):
        return False
    return any(SUDO.search(line) for line in lines if not line.lstrip().startswith("#"))


def security_reason(path: str, root: pathlib.Path, hunks: list[changes.Hunk]) -> str:
    """Returns why a path looks security-sensitive, or an empty string."""
    lower = path.lower()
    words = {word.lower() for word in PATH_WORD.findall(path)}
    if words & SECURITY_WORDS:
        return f"security-sensitive path: {path}"
    name = pathlib.PurePosixPath(lower).name
    if lower.startswith(".github/workflows/"):
        return f"CI workflow: {path}"
    if name.startswith("dockerfile") or name.endswith(".dockerfile"):
        return f"Dockerfile: {path}"
    if uses_sudo(path, root, hunks):
        return f"script uses sudo: {path}"
    return ""


def classify() -> tuple[str, str]:
    """Classifies the working tree's changes since HEAD.

    Returns:
        The tier (always, batch or skip) and a short reason.
    """
    root = changes.repo_root()
    everything = changes.changed_files()
    if not everything:
        return "skip", "no changes"
    files = [path for path in everything if not changes.is_lockfile(path)]
    if not files:
        return "skip", "only lockfiles"
    hunks = [
        h for h in changes.diff_hunks(context=3) if not changes.is_lockfile(h.path)
    ]
    by_file: dict[str, list[changes.Hunk]] = {path: [] for path in files}
    for hunk in hunks:
        by_file.setdefault(hunk.path, []).append(hunk)

    contracts = changes.load_globs(root / changes.CONTRACTS_FILE)
    for path in files:
        pattern = changes.matching(path, contracts)
        if pattern:
            return "always", f"contract: {path} matches {pattern}"
    for path in files:
        reason = security_reason(path, root, by_file[path])
        if reason:
            return "always", reason
    for path in files:
        if path.startswith(AGENT_CONFIG) and not path.startswith(changes.BOOKKEEPING):
            return "always", f"agent config or hook: {path}"

    manifests = [path for path in files if is_manifest(path)]
    kind_of = {path: trivial_kind(path, by_file[path]) for path in files}
    kinds = set(kind_of.values())
    if None not in kinds and not manifests:
        return "skip", "only " + ", ".join(sorted(k for k in kinds if k))

    # Docs, comment-only and config-value files don't count toward size.
    code_hunks = [h for h in hunks if kind_of.get(h.path) is None]
    total = sum(len(h.removed) + len(h.added) for h in code_hunks)
    left_out = sum(len(h.removed) + len(h.added) for h in hunks) - total
    note = f"; {left_out} docs, comment or config lines not counted" if left_out else ""
    if total >= ALWAYS_LINES:
        return "always", f"{total} changed lines, threshold {ALWAYS_LINES}{note}"
    for hunk in code_hunks:
        if len(hunk.removed) >= REWRITE_LINES and len(hunk.added) >= REWRITE_LINES:
            return "always", (
                f"rewrite: {hunk.path}:{hunk.new_start} replaces "
                f"{len(hunk.removed)} lines with {len(hunk.added)}"
            )
    if manifests:
        return "batch", f"dependency manifest: {', '.join(manifests)}"
    if total < SKIP_LINES:
        return "skip", f"{total} changed lines, under {SKIP_LINES}{note}"
    return "batch", f"{total} changed lines{note}"


def main() -> int:
    """Prints the REVIEW line. Always exits 0; errors classify as always."""
    try:
        tier, reason = classify()
    except (changes.GitError, OSError) as error:
        tier, reason = "always", f"classifier error: {error}"
    print(f"REVIEW: {tier} ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
