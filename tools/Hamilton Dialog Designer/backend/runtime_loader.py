"""Loader for the Hamilton Dialog Designer runtime (generated; safe to delete).

The runtime itself lives in ``tools/Hamilton Dialog Designer/backend/dialog_runtime.py``.
Hamilton Dialog Designer recreates this file on export if it is missing.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

_RUNTIME = Path("tools") / "Hamilton Dialog Designer" / "backend" / "dialog_runtime.py"
_MODULE_NAME = "hamilton_dialog_designer_runtime"


def _load() -> Any:
    if _MODULE_NAME in sys.modules:
        return sys.modules[_MODULE_NAME]
    roots = [Path(p) for p in (os.environ.get("HAMILTON_VENUS_ROOT"),) if p]
    roots.extend(Path(__file__).resolve().parents)
    for root in roots:
        path = root / _RUNTIME
        if path.is_file():
            spec = importlib.util.spec_from_file_location(_MODULE_NAME, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[_MODULE_NAME] = module
            spec.loader.exec_module(module)
            return module
    raise FileNotFoundError(
        f"Dialog runtime not found at '{_RUNTIME}'. Set HAMILTON_VENUS_ROOT to the SDK checkout."
    )


_runtime = _load()
show_custom_dialog = _runtime.show_custom_dialog


def __getattr__(name: str) -> Any:
    return getattr(_runtime, name)
