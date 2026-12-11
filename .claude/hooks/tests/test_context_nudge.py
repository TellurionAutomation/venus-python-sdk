"""Exercises context_nudge.sh for both events it's wired to."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
HOOK = str(HOOKS / "context_nudge.sh")
fails = 0


def transcript(path: Path, tokens: int) -> None:
    """Writes a transcript whose latest assistant message used tokens.

    Args:
        path: Where to write the JSON-lines transcript.
        tokens: Context size to report, split across the usage fields.
    """
    records = [
        {"type": "user", "message": {"content": "hi"}},
        {"type": "assistant", "message": {"usage": {"input_tokens": 10}}},
        {
            "type": "assistant",
            "message": {
                "usage": {
                    "input_tokens": 100,
                    "cache_read_input_tokens": tokens - 300,
                    "cache_creation_input_tokens": 200,
                }
            },
        },
        {"type": "user", "message": {"content": "tool result"}},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def run(text: str, threshold: str | None = None) -> tuple[int, str]:
    """Runs the hook and returns its exit code and stdout.

    Args:
        text: The payload for stdin.
        threshold: CONTEXT_NUDGE_TOKENS to set, if any.

    Returns:
        The exit code and stdout.
    """
    env = dict(os.environ)
    env.pop("CONTEXT_NUDGE_TOKENS", None)
    env["CLAUDE_PROJECT_DIR"] = str(HOOKS.parents[1])
    if threshold is not None:
        env["CONTEXT_NUDGE_TOKENS"] = threshold
    result = subprocess.run(
        ["/bin/bash", HOOK],
        input=text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return result.returncode, result.stdout


def check(label: str, ok: bool, detail: object = "") -> None:
    """Prints one OK or FAIL line and counts failures.

    Args:
        label: Short description of the case.
        ok: Whether the case passed.
        detail: Shown after the label.
    """
    global fails
    fails += not ok
    print("OK  " if ok else "FAIL", label, repr(detail)[:100])


with tempfile.TemporaryDirectory() as tmp:
    big = Path(tmp) / "big.jsonl"
    small = Path(tmp) / "small.jsonl"
    transcript(big, 150_000)
    transcript(small, 50_000)

    def payload(event: str, path: Path) -> str:
        """Builds a payload for event that points at a transcript."""
        fields = {"hook_event_name": event, "transcript_path": str(path)}
        if event == "PostToolUse":
            fields["tool_name"] = "Agent"
        return json.dumps(fields)

    code, out = run(payload("UserPromptSubmit", big))
    check("PROMPT large context: plain line", code == 0, out)
    check("PROMPT names the size", out.startswith("Context is about 150k"), out)

    code, out = run(payload("PostToolUse", big))
    try:
        hook_output = json.loads(out)["hookSpecificOutput"]
        ok = hook_output["hookEventName"] == "PostToolUse" and hook_output[
            "additionalContext"
        ].startswith("Context is about 150k")
    except (ValueError, KeyError, TypeError):
        ok = False
    check("AGENT large context: additionalContext JSON", code == 0 and ok, out)

    for event in ("UserPromptSubmit", "PostToolUse"):
        code, out = run(payload(event, small))
        check(f"QUIET {event} small context", code == 0 and out == "", out)

    code, out = run(payload("PostToolUse", small), threshold="40000")
    check("AGENT honours CONTEXT_NUDGE_TOKENS", '"additionalContext"' in out, out)

    code, out = run(payload("PostToolUse", Path(tmp) / "missing.jsonl"))
    check("QUIET missing transcript", code == 0 and out == "", out)
    code, out = run("not json")
    check("QUIET garbage payload", code == 0 and out == "", out)

print("FAILS", fails)
sys.exit(1 if fails else 0)
