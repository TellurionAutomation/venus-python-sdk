"""Prints a context-size warning when the session is large. Used by context_nudge.sh.

Reads a hook payload on stdin. When the latest assistant message shows a
context at or above the threshold, it tells the model:

  UserPromptSubmit   one plain line on stdout, which Claude Code adds to the
                     context.
  PostToolUse        a JSON object whose hookSpecificOutput.additionalContext
                     carries the line (plain stdout from this event only
                     reaches the transcript view, not the model). Wired to the
                     Agent tool, so long autonomous runs see it too.

Prints nothing below the threshold or on any error.
"""

from __future__ import annotations

import json
import os
import sys

DEFAULT_THRESHOLD = 120_000
TAIL_BYTES = 2_000_000
USAGE_FIELDS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def read_tail(path: str) -> list[str]:
    """Returns the complete lines in the last TAIL_BYTES of the file."""
    with open(path, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - TAIL_BYTES)
        handle.seek(start)
        data = handle.read()
    lines = data.decode("utf-8", errors="ignore").split("\n")
    return lines[1:] if start > 0 else lines


def context_tokens(lines: list[str]) -> int:
    """Returns the context size from the most recent assistant usage, or 0."""
    for line in reversed(lines):
        try:
            record = json.loads(line)
            if record.get("type") != "assistant":
                continue
            usage = record["message"]["usage"]
            total = sum(int(usage.get(field) or 0) for field in USAGE_FIELDS)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if total > 0:
            return total
    return 0


def main() -> int:
    """Prints the nudge if the context is large."""
    try:
        payload = json.load(sys.stdin)
        threshold = int(os.environ.get("CONTEXT_NUDGE_TOKENS", DEFAULT_THRESHOLD))
        tokens = context_tokens(read_tail(payload["transcript_path"]))
        if tokens >= threshold:
            message = (
                f"Context is about {round(tokens / 1000)}k tokens. If this is a "
                "milestone boundary, run scripts/handoff.sh, fill in its empty "
                "sections, run scripts/handoff.sh --commit, and ask the user to "
                "start a fresh session."
            )
            event = payload.get("hook_event_name", "UserPromptSubmit")
            if event == "UserPromptSubmit":
                print(message)
            else:
                output = {"hookEventName": event, "additionalContext": message}
                print(json.dumps({"hookSpecificOutput": output}))
    except Exception:  # noqa: BLE001, S110 - never get in the way of the session.
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
