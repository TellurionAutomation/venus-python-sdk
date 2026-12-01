"""The per-machine DeckWatch camera selection.

``GET /api/vector/v3/cameras/metadata`` returns every camera of the recording
software's site, which can include cameras of other instruments. The cameras
that belong to this machine's instrument are saved as JSON in
``%ProgramData%\\Hamilton\\VENUS SDK\\deckwatch_cameras.json`` (override the
path with ``HAMILTON_VENUS_DECKWATCH_CAMERAS``)::

    {"version": 1, "cameras": [{"id": "...", "name": "LHS"}], "updatedAt": "..."}

No file means no selection: every camera counts.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from hamilton_venus.models import CameraInfo, DeckWatchCameraRef, DeckWatchCameraSelection

_logger = logging.getLogger(__name__)

SELECTION_PATH_ENV = "HAMILTON_VENUS_DECKWATCH_CAMERAS"


def camera_selection_path() -> Path:
    """Where the machine's camera selection is stored."""
    override = os.environ.get(SELECTION_PATH_ENV)
    if override:
        return Path(override)
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    return Path(program_data) / "Hamilton" / "VENUS SDK" / "deckwatch_cameras.json"


def load_camera_selection(path: Path | None = None) -> DeckWatchCameraSelection | None:
    """The saved selection, or ``None`` when there is none (or it is unreadable)."""
    path = path or camera_selection_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        _logger.warning("DeckWatch camera selection: cannot read %s: %s", path, exc)
        return None
    try:
        return DeckWatchCameraSelection.model_validate_json(text)
    except ValidationError as exc:
        _logger.warning("DeckWatch camera selection: ignoring malformed %s: %s", path, exc)
        return None


def save_camera_selection(cameras: list[CameraInfo] | list[DeckWatchCameraRef], path: Path | None = None) -> Path:
    """Save *cameras* as the machine's selection (an empty list removes it); return the path."""
    path = path or camera_selection_path()
    if not cameras:
        path.unlink(missing_ok=True)
        return path
    selection = DeckWatchCameraSelection(
        cameras=[DeckWatchCameraRef(id=camera.id, name=camera.name) for camera in cameras],
        updated_at=datetime.now().astimezone(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(selection.model_dump_json(by_alias=True, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return path


def apply_camera_selection(
    available: list[CameraInfo],
    selection: list[DeckWatchCameraRef],
) -> tuple[list[CameraInfo], list[DeckWatchCameraRef]]:
    """Split *selection* into the cameras found in *available* and the ones missing.

    A camera matches by id, or -- if its id is not found -- by name, so a
    camera re-added to the site under the same name still counts.
    """
    by_id = {camera.id: camera for camera in available}
    by_name = {camera.name.casefold(): camera for camera in available}
    found: list[CameraInfo] = []
    missing: list[DeckWatchCameraRef] = []
    for ref in selection:
        camera = by_id.get(ref.id) or by_name.get(ref.name.casefold())
        if camera is None:
            missing.append(ref)
        elif camera not in found:
            found.append(camera)
    return found, missing
