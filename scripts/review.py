#!/usr/bin/env python3
"""Review state on disk: packets for the reviewer, rejections, and a queue.

State lives in .claude/review/:
  rejected.md     rejected findings, committed with the project
  queue.jsonl     work waiting for a batch review, one per line (gitignored:
                  it only means something in this working copy)

Usage:
  scripts/review.py packet [<file, dir/ or glob>...]
      Changed files with their hunk line ranges (since HEAD, untracked
      included), then the rejected findings for those files. No arguments
      means every changed file. Under each FILE line come the lines each
      hunk removed (the reviewer can't run git), up to REMOVED_MAX per hunk
      with a note when cut. Lockfiles are named on one LOCKFILES line but
      never sent for review.
  scripts/review.py reject <path> <finding> <reason> [--lines A-B]
      Records a rejected finding with HEAD and the date. With --lines (the
      flagged lines in the working tree, e.g. 40-52 or 40), it stores a hash
      of those lines' text: packets show it as `still rejected` while that
      text is anywhere in the file, even after it moves, and as `CODE CHANGED
      SINCE` once it's edited or gone. Still-rejected entries more than
      NEAR_LINES lines from every change are counted, not listed. Without
      --lines it falls back to the whole file's content hash, so any edit to
      the file flips it (as does a recorded commit lost to a rebase or
      squash). Rejecting the same finding on the same path again replaces
      the old entry.
  scripts/review.py prune
      Drops rejections for files that no longer exist, rejections whose
      flagged lines are gone, and rejections older than REJECTION_MAX_DAYS
      (env var, default 90).
  scripts/review.py queue add <files...> [-m note]
      Queues work for the next batch review. Run it before committing, so the
      recorded base commit is the one the work started from.
  scripts/review.py queue list
  scripts/review.py queue flush
      One combined packet for everything queued (diffed from the oldest
      queued base), a consistency instruction for the reviewer, then clears
      the queue.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import pathlib
import re
import sys
from typing import Any

import changes

STATE_DIR = pathlib.Path(".claude/review")
REJECTED = STATE_DIR / "rejected.md"
REJECTION_MAX_DAYS = int(os.environ.get("REJECTION_MAX_DAYS", "90"))
REJECTED_HEADER = """# Rejected review findings

Written by `scripts/review.py reject`; tidied by `scripts/review.py prune`.
Review packets list these so the reviewer doesn't raise them again.
"""
# A still-rejected finding this far from every changed range is only counted.
NEAR_LINES = 10
# Removed lines shown per hunk in a packet, and characters per removed line.
REMOVED_MAX = 15
REMOVED_WIDTH = 200
LINE_RANGE = re.compile(r"^(\d+)(?:-(\d+))?$")
QUEUE = STATE_DIR / "queue.jsonl"
# git's empty tree: diffing against it shows whole files.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
BATCH_INSTRUCTION = (
    "REVIEWER: these pieces were built separately. Besides the usual review, "
    "check them against each other for consistency: naming, structure, error "
    "handling, styling and edge-case behavior that should match."
)


@dataclasses.dataclass
class Rejection:
    """A reviewer finding the Senior Dev decided not to act on.

    Attributes:
        path: Repo-relative file the finding is about.
        finding: The reviewer's finding, on one line.
        reason: Why it was rejected, on one line.
        commit: Short HEAD hash when it was recorded.
        date: ISO date when it was recorded.
        blob: git hash of the whole file when it was recorded.
        lines: The flagged range at the time, "A-B", or "" for none.
        code: Hash of the flagged lines' text (see code_hash), or "".
    """

    path: str
    finding: str
    reason: str
    commit: str
    date: str
    blob: str
    lines: str = ""
    code: str = ""


def read_rejections(path: pathlib.Path) -> list[Rejection]:
    """Reads rejected.md; a missing file has none.

    Each rejection is a `## <path>` heading followed by `- Finding:`,
    `- Reason:`, `- Date:`, `- Commit:` and `- Content:` lines, and
    optionally `- Lines: A-B (code <hash>)` (older entries have none).

    Raises:
        SystemExit: If an entry is missing a field, naming the file and line.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    fields = {
        "Finding": "finding",
        "Reason": "reason",
        "Date": "date",
        "Commit": "commit",
        "Content": "blob",
    }
    entries: list[tuple[int, dict[str, str]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("## "):
            entries.append((number, {"path": line[3:].strip()}))
        elif entries and line.startswith("- ") and ":" in line:
            label, _, value = line[2:].partition(":")
            if label in fields:
                entries[-1][1][fields[label]] = value.strip()
            elif label == "Lines":
                span, _, code = value.strip().partition(" (code ")
                entries[-1][1]["lines"] = span.strip()
                entries[-1][1]["code"] = code.rstrip(")").strip()
    out = []
    for number, entry in entries:
        missing = [name for name in fields.values() if name not in entry]
        if missing:
            raise SystemExit(f"ERROR {path}:{number}: missing {', '.join(missing)}")
        out.append(Rejection(**entry))
    return out


def one_line(text: str) -> str:
    """Collapses whitespace, including newlines, to single spaces."""
    return " ".join(text.split())


def write_rejections(path: pathlib.Path, rejections: list[Rejection]) -> None:
    """Writes rejected.md, creating the folder if needed."""
    blocks = [
        f"## {r.path}\n- Finding: {one_line(r.finding)}\n- Reason: "
        f"{one_line(r.reason)}\n- Date: {r.date}\n- Commit: {r.commit}\n"
        f"- Content: {r.blob}\n"
        + (f"- Lines: {r.lines} (code {r.code})\n" if r.code else "")
        for r in rejections
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([REJECTED_HEADER, *blocks]), encoding="utf-8")


def commit_exists(commit: str) -> bool:
    """True if the commit is still in the repository."""
    out = changes.git("cat-file", "-t", commit, check=False).strip()
    return out == "commit"


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    """Reads a JSON-lines file; a missing file is empty.

    Raises:
        SystemExit: If a line isn't valid JSON, naming the file and line.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    entries = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise SystemExit(f"ERROR {path}:{number}: not valid JSON ({error})")
    return entries


def write_jsonl(path: pathlib.Path, entries: list[dict[str, Any]]) -> None:
    """Writes entries as JSON lines, creating the folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
        encoding="utf-8",
    )


def blob_hash(root: pathlib.Path, path: str) -> str:
    """Returns git's hash of the file's current content, or "deleted"."""
    if not (root / path).is_file():
        return "deleted"
    return changes.git("hash-object", "--", str(root / path)).strip()


def code_hash(lines: list[str]) -> str:
    """Hashes lines of code, ignoring leading and trailing whitespace on each."""
    text = "\n".join(line.strip() for line in lines)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def parse_range(text: str) -> tuple[int, int]:
    """Parses "A-B" or "A" into a 1-based inclusive range.

    Raises:
        ValueError: If the text isn't a range or ends before it starts.
    """
    match = LINE_RANGE.match(text.strip())
    if not match:
        raise ValueError(f"not a line range: {text!r} (use A-B or A)")
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if start < 1 or end < start:
        raise ValueError(f"not a line range: {text!r}")
    return start, end


def locate(rejection: Rejection, root: pathlib.Path) -> tuple[int, int] | None:
    """Finds the rejection's flagged lines in the current file.

    Returns:
        The range where the same text now sits (the one nearest the recorded
        range if it appears more than once), or None if it's gone.
    """
    lines = changes.read_lines(root / rejection.path)
    if lines is None:
        return None
    start, end = parse_range(rejection.lines)
    size = end - start + 1
    hits = [
        first
        for first in range(1, len(lines) - size + 2)
        if code_hash(lines[first - 1 : first - 1 + size]) == rejection.code
    ]
    if not hits:
        return None
    first = min(hits, key=lambda hit: abs(hit - start))
    return first, first + size - 1


def normalize(path: str, root: pathlib.Path) -> str:
    """Turns a user-supplied path into a repo-relative one.

    A bare path that names an existing folder gets a trailing slash, so it
    selects that folder the way gate.sh and brief.py read it.
    """
    candidate = pathlib.Path(path)
    if not candidate.is_absolute():
        candidate = pathlib.Path.cwd() / candidate
    resolved = candidate.resolve()
    try:
        result = resolved.relative_to(root).as_posix()
    except ValueError:
        return path
    if path.endswith("/") or (result != "." and resolved.is_dir()):
        return result + "/"
    return result


def select(patterns: list[str], candidates: list[str]) -> list[str]:
    """Returns candidates covered by any pattern, plus plain paths as given."""
    if not patterns:
        return candidates
    chosen = [path for path in candidates if changes.matching(path, patterns)]
    for pattern in patterns:
        is_glob = any(ch in pattern for ch in "*?[") or pattern.endswith("/")
        if not is_glob and pattern not in chosen:
            chosen.append(pattern)
    return sorted(chosen)


def ranges(hunks: list[changes.Hunk]) -> str:
    """Formats the new-side line ranges of hunks, e.g. "3-9, 40, del@52"."""
    return ", ".join(
        (
            f"del@{hunk.new_start}"
            if hunk.new_count == 0
            else span_text(hunk.new_start, hunk.new_count)
        )
        for hunk in hunks
    )


def span_text(start: int, count: int) -> str:
    """Formats a line span as "N" or "A-B"."""
    return str(start) if count == 1 else f"{start}-{start + count - 1}"


def removed_lines(hunks: list[changes.Hunk]) -> list[str]:
    """Shows the code each hunk removed, indented under its FILE line.

    Each hunk gets a header with where it sits now and the HEAD lines it
    replaced, then up to REMOVED_MAX of those lines prefixed with "-".
    """
    out = []
    for hunk in hunks:
        if not hunk.removed:
            continue
        was = span_text(hunk.old_start, hunk.old_count)
        out.append(f"  REMOVED at {ranges([hunk])} (was {was} in the base):")
        for line in hunk.removed[:REMOVED_MAX]:
            if len(line) > REMOVED_WIDTH:
                line = line[:REMOVED_WIDTH] + " [cut]"
            out.append(f"  -{line}")
        extra = len(hunk.removed) - REMOVED_MAX
        if extra > 0:
            out.append(f"  ... {extra} more removed lines not shown")
    return out


def file_lines(paths: list[str], since: str | None) -> list[str]:
    """One FILE line per path (counts and hunk ranges), then removed code."""
    hunks = changes.diff_hunks(paths, context=0, since=since)
    ref = since or changes.base()
    added_files = set(changes.untracked_files())
    added_files.update(
        changes.git(
            "diff", "--name-only", "--no-renames", "--diff-filter=A", ref
        ).splitlines()
    )
    deleted_files = set(
        changes.git(
            "diff", "--name-only", "--no-renames", "--diff-filter=D", ref
        ).splitlines()
    )
    out = []
    for path in paths:
        mine = [hunk for hunk in hunks if hunk.path == path]
        added = sum(len(hunk.added) for hunk in mine)
        removed = sum(len(hunk.removed) for hunk in mine)
        if not mine:
            out.append(f"FILE {path} (no text changes)")
        elif path in added_files:
            out.append(f"FILE {path} (new, {added} lines)")
        elif path in deleted_files:
            out.append(f"FILE {path} (deleted, {removed} lines)")
            out += removed_lines(mine)
        else:
            out.append(f"FILE {path} (+{added} -{removed}) lines {ranges(mine)}")
            out += removed_lines(mine)
    return out


def changed_spans(hunks: list[changes.Hunk]) -> dict[str, list[tuple[int, int]]]:
    """Maps each path to the working-tree line spans its hunks touch."""
    spans: dict[str, list[tuple[int, int]]] = {}
    for hunk in hunks:
        end = hunk.new_start + max(hunk.new_count, 1) - 1
        spans.setdefault(hunk.path, []).append((hunk.new_start, end))
    return spans


def near(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    """True if span is within NEAR_LINES lines of any of spans."""
    return any(
        span[0] <= end + NEAR_LINES and start - NEAR_LINES <= span[1]
        for start, end in spans
    )


def rejection_state(
    rejection: Rejection, root: pathlib.Path
) -> tuple[str, tuple[int, int] | None]:
    """Works out whether a rejection still holds.

    Returns:
        The state text for the packet, and where the flagged lines are now
        (None if the rejection has no line range or its code is gone).
    """
    if rejection.code:
        where = locate(rejection, root)
        if where is None:
            return f"CODE CHANGED SINCE {rejection.commit} (re-review it)", None
        span = str(where[0]) if where[0] == where[1] else f"{where[0]}-{where[1]}"
        return f"still rejected (lines {span})", where
    if not commit_exists(rejection.commit):
        return (
            f"CODE CHANGED SINCE {rejection.commit} (commit gone; re-review it)",
            None,
        )
    if blob_hash(root, rejection.path) == rejection.blob:
        return "still rejected", None
    return f"CODE CHANGED SINCE {rejection.commit} (re-review it)", None


def rejection_lines(
    paths: list[str],
    root: pathlib.Path,
    spans: dict[str, list[tuple[int, int]]] | None = None,
) -> list[str]:
    """One REJECTED line per recorded rejection that applies to paths.

    Args:
        paths: The packet's files.
        root: The repo root.
        spans: Changed working-tree spans per path. A still-rejected finding
            with a line range far from all of them is counted in a closing
            note instead of listed. None lists everything.

    Returns:
        The REJECTED lines, then the note if anything was left out.
    """
    wanted = set(paths)
    out = []
    hidden = 0
    for rejection in read_rejections(root / REJECTED):
        if rejection.path not in wanted:
            continue
        state, where = rejection_state(rejection, root)
        if (
            where
            and spans is not None
            and not near(where, spans.get(rejection.path, []))
        ):
            hidden += 1
            continue
        out.append(
            f"REJECTED {rejection.path}: {rejection.finding} | why: "
            f"{rejection.reason} | {rejection.date} | {state}"
        )
    if hidden:
        out.append(
            f"({hidden} more still-rejected findings in these files sit away "
            "from the changes; not listed)"
        )
    return out


def packet(patterns: list[str], since: str | None = None) -> list[str]:
    """Builds the lines of a review packet.

    Args:
        patterns: Files, dirs with a trailing slash, or globs. Empty means
            every changed file.
        since: Commit to diff from. None means HEAD.

    Returns:
        The packet's lines.
    """
    root = changes.repo_root()
    chosen = select(patterns, changes.changed_files(since))
    paths = [path for path in chosen if not changes.is_lockfile(path)]
    locks = [path for path in chosen if changes.is_lockfile(path)]
    lock_line = f"LOCKFILES changed, not for review: {', '.join(locks)}"
    if not paths:
        return ["PACKET: no changed files match"] + ([lock_line] if locks else [])
    ref = changes.short(since or changes.base())
    out = [f"PACKET: {len(paths)} files, changes since {ref}"]
    out += file_lines(paths, since)
    if locks:
        out.append(lock_line)
    spans = changed_spans(changes.diff_hunks(paths, context=0, since=since))
    rejected = rejection_lines(paths, root, spans)
    if rejected:
        out.append("Rejected before; drop these unless marked CODE CHANGED SINCE:")
        out += rejected
    return out


def cmd_packet(args: argparse.Namespace) -> int:
    """Prints a packet for the given files."""
    root = changes.repo_root()
    print("\n".join(packet([normalize(f, root) for f in args.files])))
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    """Records a rejected finding."""
    root = changes.repo_root()
    path = normalize(args.path, root)
    commit = changes.short(changes.base())
    lines, code = "", ""
    if args.lines:
        try:
            start, end = parse_range(args.lines)
        except ValueError as error:
            print(f"ERROR {error}", file=sys.stderr)
            return 64
        text = changes.read_lines(root / path)
        if text is None or end > len(text):
            print(
                f"ERROR {path} has no lines {start}-{end} "
                f"({'missing or binary' if text is None else f'{len(text)} lines'})",
                file=sys.stderr,
            )
            return 64
        lines, code = f"{start}-{end}", code_hash(text[start - 1 : end])
    finding = one_line(args.finding)
    rejections = [
        r
        for r in read_rejections(root / REJECTED)
        if not (r.path == path and one_line(r.finding) == finding)
    ]
    rejections.append(
        Rejection(
            path=path,
            finding=args.finding,
            reason=args.reason,
            commit=commit,
            date=datetime.date.today().isoformat(),
            blob=blob_hash(root, path),
            lines=lines,
            code=code,
        )
    )
    write_rejections(root / REJECTED, rejections)
    where = f" lines {lines}" if lines else " (whole file; pass --lines to anchor it)"
    print(f"RECORDED rejection for {path}{where} at {commit}")
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    """Drops rejections for missing files or code, and old ones."""
    root = changes.repo_root()
    rejections = read_rejections(root / REJECTED)
    cutoff = datetime.date.today() - datetime.timedelta(days=REJECTION_MAX_DAYS)
    kept, gone, stale, old = [], 0, 0, 0
    for rejection in rejections:
        if not (root / rejection.path).exists():
            gone += 1
        elif rejection.code and locate(rejection, root) is None:
            stale += 1
        elif datetime.date.fromisoformat(rejection.date) < cutoff:
            old += 1
        else:
            kept.append(rejection)
    if gone or stale or old:
        write_rejections(root / REJECTED, kept)
    print(
        f"PRUNED {gone + stale + old} ({gone} for missing files, {stale} for "
        f"changed code, {old} older than {REJECTION_MAX_DAYS} days); "
        f"kept {len(kept)}"
    )
    return 0


def cmd_queue(args: argparse.Namespace) -> int:
    """Handles queue add, list and flush."""
    root = changes.repo_root()
    entries = read_jsonl(root / QUEUE)
    if args.action == "add":
        if not args.files:
            print("ERROR queue add needs at least one file", file=sys.stderr)
            return 64
        entry = {
            "files": [normalize(f, root) for f in args.files],
            "note": args.message or "",
            "base": changes.git("rev-parse", changes.base()).strip(),
            "date": datetime.date.today().isoformat(),
        }
        entries.append(entry)
        write_jsonl(root / QUEUE, entries)
        print(f"QUEUED {len(entry['files'])} files; queue has {len(entries)}")
        return 0
    if args.action == "list":
        if not entries:
            print("QUEUE: empty")
            return 0
        for number, entry in enumerate(entries, start=1):
            note = f": {entry['note']}" if entry.get("note") else ""
            print(f"QUEUED {number} {entry['date']} {' '.join(entry['files'])}{note}")
        print(f"QUEUE: {len(entries)}")
        return 0
    if not entries:
        print("QUEUE: empty, nothing to flush")
        return 0
    patterns = sorted({f for entry in entries for f in entry["files"]})
    bases = [entry["base"] for entry in entries if commit_exists(entry["base"])]
    lines = [
        f"NOTE {entry['date']}: {entry['note']}" for entry in entries if entry["note"]
    ]
    if len(bases) < len(entries):
        lines.append(
            "NOTE: a queued base commit is gone (rebase or squash); "
            + (
                "ranges run from the oldest one left."
                if bases
                else "showing whole files."
            )
        )
    since = oldest_base(bases) if bases else EMPTY_TREE
    lines += packet(patterns, since)
    lines.append(BATCH_INSTRUCTION)
    print("\n".join(lines))
    write_jsonl(root / QUEUE, [])
    return 0


def oldest_base(commits: list[str]) -> str:
    """Returns the commit among commits that is an ancestor of the others."""
    oldest = commits[0]
    for commit in commits[1:]:
        merge_base = changes.git("merge-base", oldest, commit, check=False).strip()
        if merge_base:
            oldest = merge_base
    return oldest


def main(argv: list[str] | None = None) -> int:
    """Parses arguments and runs the subcommand."""
    parser = argparse.ArgumentParser(description="Review packets and state.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_packet = sub.add_parser("packet", help="changed ranges and rejections")
    p_packet.add_argument("files", nargs="*")
    p_packet.set_defaults(func=cmd_packet)
    p_reject = sub.add_parser("reject", help="record a rejected finding")
    p_reject.add_argument("path")
    p_reject.add_argument("finding")
    p_reject.add_argument("reason")
    p_reject.add_argument(
        "--lines", default="", metavar="A-B", help="the flagged lines, e.g. 40-52"
    )
    p_reject.set_defaults(func=cmd_reject)
    p_prune = sub.add_parser("prune", help="drop stale rejections")
    p_prune.set_defaults(func=cmd_prune)
    p_queue = sub.add_parser("queue", help="batch review queue")
    p_queue.add_argument("action", choices=["add", "list", "flush"])
    p_queue.add_argument("files", nargs="*")
    p_queue.add_argument("-m", "--message", default="")
    p_queue.set_defaults(func=cmd_queue)
    args = parser.parse_args(argv)
    if hasattr(args, "files"):
        args.files = changes.split_joined(args.files)
    try:
        result: int = args.func(args)
    except changes.GitError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1
    return result


if __name__ == "__main__":
    sys.exit(main())
