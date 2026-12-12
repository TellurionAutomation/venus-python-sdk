"""Environment isolation shared by the function-scoped autouse fixtures and module-scoped fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest


def isolate_run_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep clients out of VENUS's LogFiles directory: the run log and its COM trace default off, and a log with no
    ``output_dir`` goes to a temp "LogFiles" directory."""
    monkeypatch.setenv("HAMILTON_VENUS_RUN_LOG_ENABLED", "0")
    monkeypatch.setenv("HAMILTON_VENUS_RUN_LOG_INCLUDE_COM_TRACE", "0")
    monkeypatch.setattr(
        "hamilton_venus._internal._com_trace.registry_logfiles_dir", lambda: str(tmp_path / "LogFiles")
    )


def isolate_shared_py32_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point PROGRAMDATA at a temp dir so no test sees a real shared 32-bit runtime."""
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "programdata"))
