"""Exercises guard_reads.sh with block and allow cases in a scratch git repo."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
GUARD = str(HOOKS / "guard_reads.sh")
fails = 0


def setup(root: Path) -> None:
    """Creates a git repo with long and short files of several kinds.

    Args:
        root: An empty directory to fill.
    """
    long_text = "".join(f"line {n}\n" for n in range(400))
    (root / "big.py").write_text(long_text)
    (root / "small.py").write_text("x = 1\n")
    (root / "big.ipynb").write_text(long_text)
    (root / "big.png").write_bytes(b"\x89PNG\0" + long_text.encode())
    (root / "big.pdf").write_text(long_text)
    (root / "sub").mkdir()
    (root / "sub" / "deep.ts").write_text(long_text)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(git + ["init", "-q"], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    (root / "untracked.log").write_text(long_text)


def payload(tool: str, root: Path, **tool_input: object) -> str:
    """Builds a PreToolUse payload.

    Args:
        tool: "Read" or "Bash".
        root: The session's working directory.
        **tool_input: The tool's input fields.

    Returns:
        A JSON string in the shape Claude Code sends to hooks.
    """
    return json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(root)})


def run(text: str, extra_env: dict[str, str] | None = None) -> int:
    """Runs the hook and returns its exit code.

    Args:
        text: The payload for stdin.
        extra_env: Environment variables to add.

    Returns:
        The hook's exit code.
    """
    env = dict(os.environ, **(extra_env or {}))
    env.pop("CLAUDE_PROJECT_DIR", None)
    result = subprocess.run(
        ["/bin/bash", GUARD],
        input=text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return result.returncode


def check(label: str, got: int, want: int) -> None:
    """Prints one OK or FAIL line and counts failures.

    Args:
        label: Short description of the case.
        got: The exit code the hook returned.
        want: The exit code the case expects.
    """
    global fails
    ok = got == want
    fails += not ok
    print("OK  " if ok else "FAIL", label, got)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    setup(root)
    big = str(root / "big.py")
    reads: list[tuple[str, dict[str, object], int]] = [
        ("BLOCK Read long file", {"file_path": big}, 2),
        (
            "BLOCK Read long untracked file",
            {"file_path": str(root / "untracked.log")},
            2,
        ),
        ("BLOCK Read relative path", {"file_path": "sub/deep.ts"}, 2),
        (
            "ALLOW Read with offset and limit",
            {"file_path": big, "offset": 1, "limit": 50},
            0,
        ),
        ("ALLOW Read with limit only", {"file_path": big, "limit": 400}, 0),
        ("ALLOW Read short file", {"file_path": str(root / "small.py")}, 0),
        ("ALLOW Read notebook", {"file_path": str(root / "big.ipynb")}, 0),
        ("ALLOW Read image", {"file_path": str(root / "big.png")}, 0),
        ("ALLOW Read PDF", {"file_path": str(root / "big.pdf")}, 0),
        ("ALLOW Read missing file", {"file_path": str(root / "nope.py")}, 0),
    ]
    for label, tool_input, want in reads:
        check(label, run(payload("Read", root, **tool_input)), want)

    commands = [
        ("BLOCK", "cat big.py", 2),
        ("BLOCK", "cat -n big.py", 2),
        ("BLOCK", "less sub/deep.ts", 2),
        ("BLOCK", "more big.py", 2),
        ("BLOCK", f"cat {big}", 2),
        ("BLOCK", "cat small.py big.py", 2),
        ("BLOCK", "cat < big.py", 2),
        ("BLOCK", "cat big.py | sort", 2),
        ("BLOCK", "ls; cat big.py", 2),
        ("BLOCK", "cat sub/*.ts", 2),
        ("ALLOW", "cat small.py", 0),
        ("ALLOW", "cat untracked.log", 0),
        ("ALLOW", "head -50 big.py", 0),
        ("ALLOW", "tail -n 20 big.py", 0),
        ("ALLOW", "sed -n 1,40p big.py", 0),
        ("ALLOW", "cat big.py | grep line", 0),
        ("ALLOW", "cat big.py | wc -l", 0),
        ("ALLOW", "cat <<'EOF'\nhello\nEOF", 0),
        ("ALLOW", "git commit -m 'cat big.py'", 0),
        ("ALLOW", "cat big.png", 0),
        ("ALLOW", "cat 'unterminated", 0),
    ]
    for name, command, want in commands:
        check(
            f"{name} {command[:50]!r}",
            run(payload("Bash", root, command=command)),
            want,
        )

    check(
        "ALLOW Read under a raised READ_GUARD_LINES",
        run(payload("Read", root, file_path=big), {"READ_GUARD_LINES": "1000"}),
        0,
    )
    check(
        "BLOCK Read under a lowered READ_GUARD_LINES",
        run(
            payload("Read", root, file_path=str(root / "small.py")),
            {"READ_GUARD_LINES": "0"},
        ),
        2,
    )
    check("ALLOW garbage payload (fails open)", run("not json"), 0)
    check(
        "ALLOW no python (fails open)",
        run(
            payload("Read", root, file_path=big),
            {"HOOK_PYTHON": "/nonexistent", "PATH": "/nonexistent"},
        ),
        0,
    )

print("FAILS", fails)
sys.exit(1 if fails else 0)
