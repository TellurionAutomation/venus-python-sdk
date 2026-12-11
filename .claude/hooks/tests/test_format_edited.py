"""Exercises format_edited.sh on Python files in a scratch repo.

Needs ruff on PATH (black too for the formatting case); cases whose tool is
missing are skipped, not failed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
HOOK = str(HOOKS / "format_edited.sh")
fails = 0


def run(root: Path, path: Path) -> tuple[int, str]:
    """Runs the hook on one file and returns its exit code and stderr.

    Args:
        root: The project directory.
        path: The file the payload names.

    Returns:
        The exit code and stderr.
    """
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    result = subprocess.run(
        ["/bin/bash", HOOK],
        input=json.dumps({"tool_input": {"file_path": str(path)}}),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return result.returncode, result.stderr


def check(label: str, ok: bool, detail: object = "") -> None:
    """Prints one OK or FAIL line and counts failures.

    Args:
        label: Short description of the case.
        ok: Whether the case passed.
        detail: Shown after the label.
    """
    global fails
    fails += not ok
    print("OK  " if ok else "FAIL", label, detail)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    if not shutil.which("ruff"):
        print("SKIP ruff cases: ruff is not on PATH")
    else:
        unused = root / "unused.py"
        unused.write_text("import os\n\n\ndef f():\n    return 1\n")
        code, err = run(root, unused)
        check("KEEP unused import, no complaint", code == 0, code)
        check("KEEP unused import, still in file", "import os" in unused.read_text())

        local = root / "local.py"
        local.write_text("def f():\n    x = 1\n    return 2\n")
        code, err = run(root, local)
        check("KEEP unused variable", code == 0 and "x = 1" in local.read_text(), code)

        broken = root / "broken.py"
        broken.write_text("def f():\n    return undefined_name\n")
        code, err = run(root, broken)
        check("REPORT unfixable lint with exit 2", code == 2, code)
        check("REPORT names the rule", "F821" in err, err.strip()[:80])

    if not shutil.which("black"):
        print("SKIP black case: black is not on PATH")
    else:
        ugly = root / "ugly.py"
        ugly.write_text("x=[1,2 ,3]\n")
        code, _ = run(root, ugly)
        check(
            "SKIP black when not configured", ugly.read_text() == "x=[1,2 ,3]\n", code
        )

        # Each way a project can say it uses black, in its own scratch repo.
        configs = {
            "[tool.black] section": (
                "pyproject.toml",
                "[tool.black]\nline-length = 88\n",
            ),
            "inline dependency list": (
                "pyproject.toml",
                (
                    '[project]\nname = "x"\n'
                    '[project.optional-dependencies]\ndev = ["black>=24", "ruff"]\n'
                ),
            ),
            "requirements file": ("requirements-dev.txt", "pytest\nblack==24.1.0\n"),
        }
        for label, (name, text) in configs.items():
            with tempfile.TemporaryDirectory() as sub:
                (Path(sub) / name).write_text(text)
                ugly = Path(sub) / "ugly.py"
                ugly.write_text("x=[1,2 ,3]\n")
                code, _ = run(Path(sub), ugly)
                check(
                    f"FORMAT with black: {label}",
                    ugly.read_text() == "x = [1, 2, 3]\n",
                    code,
                )

        # Names that only contain "black" don't count.
        with tempfile.TemporaryDirectory() as sub:
            (Path(sub) / "pyproject.toml").write_text(
                '[project]\nname = "x"\ndependencies = ["blackbox>=1", "flake8-black"]\n'
            )
            (Path(sub) / "requirements.txt").write_text("blacken-docs\n")
            ugly = Path(sub) / "ugly.py"
            ugly.write_text("x=[1,2 ,3]\n")
            code, _ = run(Path(sub), ugly)
            check(
                "SKIP black: lookalike names", ugly.read_text() == "x=[1,2 ,3]\n", code
            )

    with tempfile.TemporaryDirectory() as other:
        outside = Path(other) / "out.py"
        outside.write_text("import os\n")
        code, _ = run(root, outside)
        check(
            "IGNORE file outside the repo",
            code == 0 and outside.read_text() == "import os\n",
        )

    env = dict(os.environ, CLAUDE_PROJECT_DIR=tmp)
    garbage = subprocess.run(
        ["/bin/bash", HOOK],
        input="not json",
        text=True,
        capture_output=True,
        env=env,
        check=False,
    ).returncode
    check("IGNORE garbage payload", garbage == 0, garbage)

print("FAILS", fails)
sys.exit(1 if fails else 0)
