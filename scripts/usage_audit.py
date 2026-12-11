#!/usr/bin/env python3
"""Read-only report on how Claude Code sessions spend tokens.

Reads the JSONL session logs Claude Code keeps under ~/.claude/projects/ for
this repository and prints a one-page plain-text report:

  1. Most frequent Bash commands (normalized).
  2. Largest tool outputs.
  3. Files re-read without an intervening edit.
  4. Near-duplicate subagent briefs.
  5. Token usage per agent type.
  6. Most expensive runs.

Log format facts relied on:
  * Main transcript: <project-dir>/<session-id>.jsonl. Subagent transcripts:
    <project-dir>/<session-id>/subagents/agent-<agentId>.jsonl with a sibling
    agent-<agentId>.meta.json holding "agentType".
  * Assistant records carry message.id, message.usage and message.content
    blocks. One API message is streamed as several records (one per content
    block) that repeat the same usage, so usage is counted once per id.
  * Tool calls are assistant content blocks of type "tool_use" (id, name,
    input). Results are user-record content blocks of type "tool_result"
    (tool_use_id, content as a string or list of text blocks).
  * Subagents are launched with the "Agent" tool (input.subagent_type,
    input.prompt).

Only reads files; nothing is written anywhere. Bash-side file changes (sed,
redirects, git checkout) are not detected by the re-read check.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import pathlib
import re
import shlex
import sys
from collections.abc import Iterator
from typing import Any

DEFAULT_LOGS = pathlib.Path.home() / ".claude" / "projects"
WIDTH = 100
CHARS_PER_TOKEN = 4
SIMILARITY_THRESHOLD = 0.6
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
USAGE_FIELDS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)


@dataclasses.dataclass
class Transcript:
    """One JSONL transcript (a main session or a subagent run)."""

    label: str
    agent_type: str
    short_id: str
    records: list[dict[str, Any]]
    usage: dict[str, dict[str, int]] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Stats:
    """Counters for records that could not be parsed."""

    bad_lines: int = 0
    bad_records: int = 0


def tail(text: str, width: int) -> str:
    """Keeps the last width characters of text, marking any cut."""
    return text if len(text) <= width else "..." + text[-(width - 3) :]


def trunc(text: str, width: int = WIDTH) -> str:
    """Collapses whitespace and truncates text to width characters."""
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 3] + "..."


def load_transcript(
    path: pathlib.Path,
    label: str,
    agent_type: str,
    short_id: str,
    since: str,
    stats: Stats,
) -> Transcript | None:
    """Loads a transcript, dropping records before `since` (ISO date string)."""
    records = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    stats.bad_lines += 1
                    continue
                if not isinstance(record, dict):
                    stats.bad_records += 1
                    continue
                if record.get("type") not in ("assistant", "user"):
                    continue
                if str(record.get("timestamp", "")) < since:
                    continue
                records.append(record)
    except OSError:
        stats.bad_lines += 1
        return None
    return Transcript(label, agent_type, short_id, records) if records else None


def assign_usage(transcripts: list[Transcript]) -> None:
    """Gives each API message id's usage to the first transcript containing it.

    A resumed or forked session can repeat earlier messages, so the same
    message id may appear in several files. Transcripts must already be in
    their stable order.
    """
    seen: set[str] = set()
    for transcript in transcripts:
        by_id = usage_by_id(transcript)
        transcript.usage = {i: u for i, u in by_id.items() if i not in seen}
        seen.update(by_id)


def find_transcripts(root: pathlib.Path, since: str, stats: Stats) -> list[Transcript]:
    """Finds and loads every main and subagent transcript under root.

    The result is ordered main sessions first, then older before newer.
    """
    transcripts = []
    for main in sorted(root.glob("*.jsonl")):
        short_id = main.stem[:8]
        loaded = load_transcript(
            main, f"main {short_id}", "main", short_id, since, stats
        )
        if loaded:
            transcripts.append(loaded)
        for sub in sorted((root / main.stem / "subagents").glob("agent-*.jsonl")):
            agent_type = "unknown"
            try:
                meta = json.loads(
                    sub.with_suffix(".meta.json").read_text(
                        encoding="utf-8", errors="replace"
                    )
                )
                agent_type = str(meta.get("agentType", "unknown"))
            except (OSError, json.JSONDecodeError, AttributeError):
                pass
            short_id = sub.stem[6:12]
            label = f"{agent_type} {short_id} (in {main.stem[:8]})"
            loaded = load_transcript(sub, label, agent_type, short_id, since, stats)
            if loaded:
                transcripts.append(loaded)
    transcripts.sort(
        key=lambda t: (
            t.agent_type != "main",
            str(t.records[0].get("timestamp", "")),
            t.label,
        )
    )
    assign_usage(transcripts)
    return transcripts


def content_blocks(record: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yields the dict content blocks of a record's message."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                yield block


def tool_calls(transcript: Transcript) -> Iterator[dict[str, Any]]:
    """Yields each tool_use block once, in order."""
    seen: set[object] = set()
    for record in transcript.records:
        if record["type"] != "assistant":
            continue
        for block in content_blocks(record):
            block_id = block.get("id")
            if block.get("type") == "tool_use" and block_id not in seen:
                seen.add(block_id)
                yield block


def result_text(block: dict[str, Any]) -> str:
    """Returns the text of a tool_result block."""
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return ""


# --- Bash normalization -----------------------------------------------------

SPLIT_RE = re.compile(r"&&|\|\||;|\n")
QUOTED_RE = re.compile(r"\"[^\"]*\"|'[^']*'")
REDIRECT_RE = re.compile(r"\d*>+&?\d*|<")
PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)")
REPO_ROOT = str(pathlib.Path(__file__).resolve().parent.parent)


def normalize_segment(segment: str) -> str:
    """Normalizes one simple command so variants group together."""
    try:
        tokens = shlex.split(segment)
    except ValueError:
        tokens = segment.split()
    if tokens:
        tokens[0] = tokens[0].rsplit("/", 1)[-1]
    words, flags = [], []
    for index, token in enumerate(tokens):
        if REDIRECT_RE.fullmatch(token):
            continue
        if index == 0:
            words.append(token)
            continue
        if token.startswith("-") and len(token) > 1:
            flags.append(token.split("=")[0])
        elif "/" in token or token.startswith(("~", ".")) and len(token) > 1:
            placeholder = "PATH"
            if not words or words[-1] != placeholder:
                words.append(placeholder)
        elif re.fullmatch(r"[\d.:]+", token):
            words.append("N")
        elif len(words) >= 2 and not re.fullmatch(r"[a-z][a-z0-9_-]*", token):
            words.append("S")
        else:
            words.append(token)
    return " ".join(words + sorted(set(flags)))


def normalize_command(command: str) -> list[tuple[str, str]]:
    """Splits a command line into (normalized, example) simple commands."""
    first_lines = command.split("<<", 1)[0]
    first_lines = QUOTED_RE.sub('"S"', first_lines)
    result = []
    for segment in SPLIT_RE.split(first_lines):
        segment = PIPE_RE.split(segment)[0].strip()
        if segment.startswith(("(", ")")):
            segment = segment.strip("() ")
        if not segment or re.match(r"(cd|export|set|true|echo)\b", segment):
            continue
        normalized = normalize_segment(segment)
        if normalized:
            prefix = segment.split('"S"')[0].strip()
            start = command.find(prefix)
            result.append((normalized, command[max(start, 0) :]))
    return result


# --- Report sections --------------------------------------------------------


def cat_source(command: str) -> str | None:
    """Classifies a command that runs `cat`: repo, task output, other, or None."""
    for segment in SPLIT_RE.split(QUOTED_RE.sub("S", command.split("<<", 1)[0])):
        words = PIPE_RE.split(segment)[0].split()
        if not words or words[0].rsplit("/", 1)[-1] != "cat":
            continue
        paths = [w for w in words[1:] if not w.startswith("-")]
        target = paths[0] if paths else ""
        if re.match(r"(/private)?/tmp/claude-[^/]+/.*/tasks/", target):
            return "task output"
        if target.startswith(("/", "~", "$")) and not target.startswith(REPO_ROOT):
            return "other"
        return "repo source" if target else "other"
    return None


def cat_summary(transcripts: list[Transcript]) -> str:
    """Summarizes what `cat` commands read: commands and ~tokens per source."""
    counts: collections.Counter[str] = collections.Counter()
    chars: collections.Counter[str] = collections.Counter()
    for transcript in transcripts:
        kinds = {}
        for call in tool_calls(transcript):
            if call.get("name") == "Bash":
                kind = cat_source(str(call.get("input", {}).get("command", "")))
                if kind:
                    kinds[call["id"]] = kind
                    counts[kind] += 1
        for record in transcript.records:
            if record["type"] != "user":
                continue
            for block in content_blocks(record):
                kind = kinds.get(block.get("tool_use_id"))
                if block.get("type") == "tool_result" and kind:
                    chars[kind] += len(result_text(block))
    parts = [
        f"{kind} {counts[kind]} cmds ~{chars[kind] // CHARS_PER_TOKEN}t"
        for kind in ("repo source", "task output", "other")
    ]
    return "  cat reads: " + ", ".join(parts)


def section_bash(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the most-frequent Bash commands section."""
    counts: collections.Counter[str] = collections.Counter()
    examples: dict[str, str] = {}
    for transcript in transcripts:
        for call in tool_calls(transcript):
            if call.get("name") != "Bash":
                continue
            command = str(call.get("input", {}).get("command", ""))
            for key, example in normalize_command(command):
                counts[key] += 1
                examples.setdefault(key, example)
    lines = ["1. MOST FREQUENT BASH COMMANDS (normalized; count, group, example)"]
    for key, count in counts.most_common(limit):
        lines.append(f"  {count:4d}  {trunc(key, 40)}  e.g. {trunc(examples[key], 50)}")
    lines.append(cat_summary(transcripts))
    return lines


def section_outputs(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the largest tool outputs section."""
    rows = []
    for transcript in transcripts:
        calls = {call["id"]: call for call in tool_calls(transcript)}
        for record in transcript.records:
            if record["type"] != "user":
                continue
            for block in content_blocks(record):
                if block.get("type") != "tool_result":
                    continue
                call = calls.get(block.get("tool_use_id"))
                if call is None:
                    continue
                args = call.get("input", {})
                what = (
                    args.get("command")
                    or args.get("file_path")
                    or args.get("pattern")
                    or args.get("prompt")
                    or ""
                )
                rows.append(
                    (
                        len(result_text(block)),
                        call.get("name"),
                        str(what),
                        transcript.label,
                    )
                )
    rows.sort(reverse=True)
    lines = [
        "2. LARGEST TOOL OUTPUTS (chars, ~tokens at 4 chars/token, tool, command/path)"
    ]
    for size, name, what, label in rows[:limit]:
        # Paths keep their tail (the file name); commands keep their start.
        shown = tail(what, 50) if name in ("Read", "Edit", "Write") else trunc(what, 50)
        lines.append(
            f"  {size:7d} ~{size // CHARS_PER_TOKEN:5d}t  {name}: {shown}"
            f"  [{trunc(label, 24)}]"
        )
    return lines


def section_rereads(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the repeated-reads section (per transcript, no edit between)."""
    rows: list[tuple[int, str, str]] = []
    for transcript in transcripts:
        reads: collections.Counter[str] = collections.Counter()
        peak: collections.Counter[str] = collections.Counter()
        for call in tool_calls(transcript):
            args = call.get("input", {})
            path = args.get("file_path") or args.get("notebook_path")
            if not isinstance(path, str):
                continue
            if call.get("name") == "Read":
                if "offset" in args or "limit" in args:
                    continue
                reads[path] += 1
                peak[path] = max(peak[path], reads[path])
            elif call.get("name") in EDIT_TOOLS:
                reads[path] = 0
        rows.extend(
            (times, path, transcript.label) for path, times in peak.items() if times > 1
        )
    rows.sort(reverse=True)
    lines = [
        "3. FILES READ REPEATEDLY, NO EDIT BETWEEN (per transcript; partial reads",
        "   skipped; Bash-side changes not detected)",
    ]
    for times, path, label in rows[:limit]:
        lines.append(f"  {times:3d}x  {tail(path, 55)}  [{trunc(label, 30)}]")
    return lines


def shingles(text: str) -> set[tuple[str, ...]]:
    """Returns the set of word 3-grams of text."""
    words = text.lower().split()
    if len(words) < 3:
        return {tuple(words)}
    return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


def section_briefs(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the near-duplicate subagent briefs section."""
    briefs = []
    seen_ids: set[str] = set()
    for transcript in transcripts:
        for call in tool_calls(transcript):
            args = call.get("input", {})
            if call["id"] in seen_ids:
                continue
            seen_ids.add(call["id"])
            if call.get("name") == "Agent" and isinstance(args.get("prompt"), str):
                briefs.append(
                    (
                        str(args.get("subagent_type", "?")),
                        args["prompt"],
                        shingles(args["prompt"]),
                    )
                )
    pairs = []
    for i, (type_a, prompt_a, set_a) in enumerate(briefs):
        for type_b, prompt_b, set_b in briefs[i + 1 :]:
            union = len(set_a | set_b)
            score = len(set_a & set_b) / union if union else 0.0
            if score >= SIMILARITY_THRESHOLD:
                pairs.append((score, type_a, prompt_a, type_b, prompt_b))
    pairs.sort(reverse=True, key=lambda pair: pair[0])
    lines = [
        (
            f"4. NEAR-DUPLICATE SUBAGENT BRIEFS ({len(briefs)} briefs; "
            f"Jaccard of word 3-grams >= {SIMILARITY_THRESHOLD})"
        )
    ]
    for score, type_a, prompt_a, type_b, prompt_b in pairs[:limit]:
        first_a = prompt_a.strip().splitlines()[0] if prompt_a.strip() else ""
        first_b = prompt_b.strip().splitlines()[0] if prompt_b.strip() else ""
        lines.append(f"  {score:.2f}  {type_a} / {type_b}")
        lines.append(f"        A: {trunc(first_a, 90)}")
        lines.append(f"        B: {trunc(first_b, 90)}")
    if not pairs:
        lines.append("  (none)")
    return lines


def usage_by_id(transcript: Transcript) -> dict[str, dict[str, int]]:
    """Returns token usage per API message id, so streamed records count once."""
    by_id: dict[str, dict[str, int]] = {}
    for record in transcript.records:
        message = record.get("message")
        if record["type"] != "assistant" or not isinstance(message, dict):
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict) or not message.get("id"):
            continue
        current = by_id.setdefault(message["id"], {})
        for field in USAGE_FIELDS:
            value = usage.get(field)
            if isinstance(value, int):
                current[field] = max(current.get(field, 0), value)
    return by_id


def section_usage(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the per-agent-type token usage section."""
    totals: dict[str, collections.Counter[str]] = collections.defaultdict(
        collections.Counter
    )
    runs: collections.Counter[str] = collections.Counter()
    for transcript in transcripts:
        runs[transcript.agent_type] += 1
        for usage in transcript.usage.values():
            for field, value in usage.items():
                totals[transcript.agent_type][field] += value
    lines = [
        "5. TOKENS PER AGENT TYPE (each API message id counted once across all",
        "   transcripts, for the first one: main before subagents, older before newer)",
        (
            f"  {'agent':18s} {'runs':>4s} {'input':>10s} {'cache_read':>12s} "
            f"{'cache_new':>11s} {'output':>9s}"
        ),
    ]
    ordered = sorted(
        totals, key=lambda name: -sum(totals[name][f] for f in USAGE_FIELDS)
    )
    for name in ordered[:limit]:
        t = totals[name]
        lines.append(
            f"  {trunc(name, 18):18s} {runs[name]:4d} {t['input_tokens']:10,d} "
            f"{t['cache_read_input_tokens']:12,d} "
            f"{t['cache_creation_input_tokens']:11,d} "
            f"{t['output_tokens']:9,d}"
        )
    return lines


def first_user_text(transcript: Transcript) -> str:
    """Returns the first user message text (a subagent's brief)."""
    for record in transcript.records:
        if record["type"] != "user":
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            return content
        for block in content_blocks(record):
            if block.get("type") == "text":
                return str(block.get("text", ""))
    return ""


def section_expensive(transcripts: list[Transcript], limit: int) -> list[str]:
    """Builds the most expensive runs section."""
    rows = []
    for transcript in transcripts:
        usages = transcript.usage.values()
        total = sum(u.get(f, 0) for u in usages for f in USAGE_FIELDS)
        output = sum(u.get("output_tokens", 0) for u in usages)
        brief = ""
        if transcript.agent_type != "main":
            brief = trunc(first_user_text(transcript).strip().split("\n")[0], 50)
        rows.append((total, output, transcript, brief))
    rows.sort(key=lambda row: -row[0])
    lines = [
        "6. MOST EXPENSIVE RUNS (input + cache + output tokens)",
        f"  {'agent':16s} {'id':8s} {'total':>11s} {'output':>9s}  brief",
    ]
    for total, output, transcript, brief in rows[:limit]:
        lines.append(
            f"  {trunc(transcript.agent_type, 16):16s} {transcript.short_id:8s} "
            f"{total:11,d} {output:9,d}  {brief}"
        )
    return lines


def log_dir_for(repo: str) -> pathlib.Path:
    """Returns the Claude Code log directory for a repo's absolute path.

    Claude Code names it after that path, with every character that isn't a
    letter or digit replaced by "-".
    """
    return DEFAULT_LOGS / re.sub(r"[^A-Za-z0-9]", "-", repo)


def default_project_dir() -> pathlib.Path:
    """Returns the Claude Code log directory for the repo this script lives in."""
    return log_dir_for(REPO_ROOT)


def resolve_project_dir(path: pathlib.Path) -> pathlib.Path:
    """Maps a repo path given as --project-dir to that repo's log directory.

    A path under ~/.claude/projects/ is a log directory already and is
    returned as is.
    """
    path = path.expanduser()
    logs = DEFAULT_LOGS.resolve()
    full = path.resolve()
    if full == logs or logs in full.parents:
        return path
    # The path as given first: through a symlink, Claude Code may have named
    # the directory after either form.
    for repo in (str(path.absolute()), str(full)):
        if log_dir_for(repo).is_dir():
            return log_dir_for(repo)
    return log_dir_for(str(full))


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Read-only token-usage report for Claude Code sessions."
    )
    parser.add_argument("--since", default="", help="only records on/after YYYY-MM-DD")
    parser.add_argument("--limit", type=int, default=10, help="rows per section")
    parser.add_argument(
        "--project-dir",
        type=pathlib.Path,
        default=default_project_dir(),
        help="directory holding the session logs, or a repo path to map to it",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Runs the audit and prints the report."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    args.project_dir = resolve_project_dir(args.project_dir)
    if not args.project_dir.is_dir():
        print(f"No such log directory: {args.project_dir}", file=sys.stderr)
        repo_name = re.sub(r"[^A-Za-z0-9]", "-", pathlib.Path(REPO_ROOT).name)
        nearby = sorted(DEFAULT_LOGS.glob(f"*{repo_name}*"))
        if nearby:
            print("Pass one of these with --project-dir:", file=sys.stderr)
            for path in nearby:
                print(f"  {path}", file=sys.stderr)
        return 1
    stats = Stats()
    transcripts = find_transcripts(args.project_dir, args.since, stats)
    subagents = sum(1 for t in transcripts if t.agent_type != "main")
    report = [
        (
            f"USAGE AUDIT  since={args.since or 'all'}  "
            f"transcripts={len(transcripts)} (subagent runs={subagents})"
        ),
        "",
    ]
    for section in (
        section_bash,
        section_outputs,
        section_rereads,
        section_briefs,
        section_usage,
        section_expensive,
    ):
        report.extend(section(transcripts, args.limit))
        report.append("")
    report.append(
        f"Skipped: {stats.bad_lines} unreadable lines, "
        f"{stats.bad_records} non-object records."
    )
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
