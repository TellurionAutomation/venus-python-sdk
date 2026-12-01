"""DeckWatch (instrument cameras) for the script manager: is it set up, the cameras, and their pictures.

All of it goes through the SDK's session-free ``hamilton_venus.deckwatch_setup``, which talks only to the
VENUS WebAPI. No instrument session is started, so none of this interrupts a script that is running.
The live view itself is a modal in the page that refreshes a still of each camera.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

_logger = logging.getLogger("backend.deckwatch")

_STATUS_TTL_S = 60.0
_lock = threading.Lock()
_cached: tuple[float, bool] | None = None


def _probe() -> dict[str, Any]:
    from hamilton_venus.deckwatch_setup import deckwatch_status

    return deckwatch_status()


def is_available(*, refresh: bool = False) -> bool:
    """Whether DeckWatch is enabled in VENUS with at least one camera (cached for a minute; blocking)."""
    global _cached
    with _lock:
        if not refresh and _cached is not None and time.monotonic() - _cached[0] < _STATUS_TTL_S:
            return _cached[1]
    try:
        status = _probe()
        available = bool(status.get("configured"))
        _logger.info("DeckWatch probe: configured=%s enabled=%s cameras=%d%s", available, status.get("enabled"),
                     len(status.get("cameras") or []), f" error={status['error']}" if status.get("error") else "")
    except Exception:  # noqa: BLE001 - no DeckWatch support (older SDK) reads as not available
        _logger.warning("DeckWatch probe failed (is the SDK up to date?)", exc_info=True)
        available = False
    with _lock:
        _cached = (time.monotonic(), available)
    return available


def active_cameras() -> list[dict[str, str]]:
    """The cameras to show: the ones in this PC's saved selection, else every camera DeckWatch reports (blocking)."""
    cameras = _probe().get("cameras") or []
    return [{"id": c["id"], "name": c["name"]} for c in cameras if c.get("selected")]


def snapshot(camera_id: str) -> tuple[bytes, str]:
    """The latest still of one camera as (image bytes, content type) (blocking)."""
    from hamilton_venus.deckwatch_setup import deckwatch_snapshot

    return deckwatch_snapshot(camera_id)
