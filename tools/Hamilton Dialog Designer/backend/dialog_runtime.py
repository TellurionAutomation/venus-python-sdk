"""Runtime for dialogs exported by Hamilton Dialog Designer.

Lives with the Designer so everything dialog-related stays in one directory.
Exported modules reach it through ``hamilton_venus.dialogs.runtime``.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any


_DESIGNER_DIRECTORY = Path(__file__).resolve().parent.parent


def _host_candidates(designer_directory: Path) -> tuple[Path, ...]:
    shell = designer_directory / "shell" / "HamiltonDialogDesigner.Shell"
    return (
        designer_directory / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Debug" / "net10.0" / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Release" / "net10.0" / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Release" / "net10.0" / "win-x64" / "publish" / "HamiltonDialogDesigner.exe",
    )


def _resolve_host(host_executable: str | os.PathLike[str] | None = None) -> Path:
    configured = host_executable or os.environ.get("HAMILTON_DIALOG_HOST_EXE")
    if configured:
        path = Path(configured).expanduser().resolve()
        if path.is_file():
            return path
        raise FileNotFoundError(f"Hamilton dialog host executable was not found: {path}")

    for candidate in _host_candidates(_DESIGNER_DIRECTORY):
        if candidate.is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        f"Hamilton Dialog Designer host was not found under '{_DESIGNER_DIRECTORY}'. "
        "Build it with 'Build Dialog Designer.bat', or set HAMILTON_DIALOG_HOST_EXE to its path."
    )


def show_custom_dialog(
    html: str,
    *,
    title: str = "Hamilton Dialog",
    width: int = 640,
    height: int = 420,
    host_executable: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """Show an exported HTML dialog and return its values, or ``None`` if cancelled.

    The host executable is discovered in the Designer directory by default.
    ``HAMILTON_DIALOG_HOST_EXE`` or ``host_executable`` can override discovery for
    development and integration testing.
    """
    if not isinstance(html, str) or not html.strip():
        raise ValueError("html must be a non-empty string")
    if not 120 <= width <= 2400 or not 120 <= height <= 2400:
        raise ValueError("dialog width and height must be between 120 and 2400 pixels")

    host = _resolve_host(host_executable)
    command = [str(host), "--dialog", "--stdin-html", "--title", title, "--width", str(width), "--height", str(height)]

    completed = subprocess.run(command, input=html, capture_output=True, text=True, encoding="utf-8", check=False)
    if completed.returncode:
        detail = completed.stderr.strip() or f"host exited with status {completed.returncode}"
        raise RuntimeError(f"Hamilton dialog host failed: {detail}")
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("Hamilton dialog host closed without returning a result")
    try:
        result = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Hamilton dialog host returned invalid JSON: {lines[-1]!r}") from exc
    if result is not None and not isinstance(result, dict):
        raise RuntimeError("Hamilton dialog host result must be a JSON object or null")
    return result
