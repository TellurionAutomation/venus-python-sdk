"""SDK-managed DeckWatch error clips.

VENUS's own on-error export (``RecordingMode`` 0) only fires when its legacy
error dialog is displayed, and it anchors the clip window to the moment the
dialog appears rather than to the error. Errors the SDK resolves itself
(profile retries, operator callbacks) therefore get no clips, and errors held
by a callback before being deferred get clips that miss the failure.

With ``RecordingMode`` 2 (none) the SDK does it instead: for every new
instrument error it waits until ``DurationAfterErrorToCapture`` has passed,
then exports ``[error - DurationPriorToErrorToCapture, error +
DurationAfterErrorToCapture]`` from each selected camera through the WebAPI
``export-stream`` endpoint (the recording server records continuously), and
writes the clips to ``RecordingSavePath`` with VENUS's naming::

    <method>_<run GUID>_<error time>_<camera>.mp4

so :meth:`deckwatch_get_run_clips` lists them like VENUS-made clips. Unlike
VENUS's clips, the timestamp is the time of the error.

Exports run in the background and never delay error resolution. Failures are
logged, not raised.

As soon as an error is put to an operator (the SDK callback or the VENUS
dialog), the DeckWatch browser window -- the one that shows the live feeds,
opened if need be -- shows a banner that its clips are being exported; once
they are written the window shows them. They are taken down when a recovery
option is selected. VENUS's own clip view only appears with its own exports.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid as uuid_module
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hamilton_venus._internal._deckwatch_clips import normalize_run_guid
from hamilton_venus._internal._deckwatch_live_view import CameraFeeds, DeckWatchWindow, ErrorPanel
from hamilton_venus._internal._deckwatch_settings import hxservices_cfg_path, load_deckwatch_settings
from hamilton_venus.models import DeckWatchRecordingMode

if TYPE_CHECKING:
    from hamilton_venus.models import CameraInfo, DeckWatchSettings, ErrorData
    from hamilton_venus.venus_client import VenusClient

_logger = logging.getLogger(__name__)

CameraFilter = Callable[[list["CameraInfo"]], list["CameraInfo"]]

#: Extra wait after the capture window closes, so the recording server has the footage.
_EXPORT_MARGIN_S = 2.0
#: A VENUS error ``date`` further than this from the time the event arrived is ignored.
_MAX_DATE_SKEW_S = 120.0
#: Extra time :meth:`DeckWatchErrorClipExporter.drain` allows beyond the capture window.
_DRAIN_EXTRA_S = 60.0
_STAMP_FORMAT = "%Y-%m-%d-%H-%M-%S"
_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class ErrorClip:
    """One clip the SDK exported for an instrument error."""

    error_uuid: str
    camera: str
    path: str
    start_time: datetime
    end_time: datetime
    size_bytes: int


@dataclass
class _RunIdentity:
    method_name: str = "SDK"
    run_guid: str = field(default_factory=lambda: uuid_module.uuid4().hex)


def _error_time(error: ErrorData, received_at: datetime) -> datetime:
    """When the error happened: VENUS's ``date`` if it is plausible, else when the event arrived."""
    if error.date:
        try:
            parsed = datetime.fromisoformat(error.date.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            local = parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
            if abs((local - received_at).total_seconds()) <= _MAX_DATE_SKEW_S:
                return local
            _logger.debug("DeckWatch error clips: ignoring implausible error date %r", error.date)
    return received_at


def _safe_part(text: str) -> str:
    return _UNSAFE_FILENAME_CHARS.sub("_", text).strip() or "camera"


class DeckWatchErrorClipExporter:
    """Exports camera clips around every new instrument error (see the module docstring).

    Parameters
    ----------
    venus:
        REST client used to read the settings, list cameras and export streams.
    mode:
        ``None`` to enable only when ``RecordingMode`` is NONE and DeckWatch is
        enabled; ``True`` to enable whenever the settings can be read (VENUS may
        then export its own clips too); ``False`` to disable.
    camera_filter:
        Picks the cameras to export from the ones DeckWatch reports; ``None``
        exports every camera.
    viewer:
        Show the error and its clips in the DeckWatch window: ``None`` for
        errors put to an operator (callback or VENUS dialog), ``True`` for
        every error, ``False`` never.
    """

    def __init__(
        self,
        venus: VenusClient,
        *,
        mode: bool | None = None,
        camera_filter: CameraFilter | None = None,
        viewer: bool | None = None,
    ) -> None:
        self._venus = venus
        self._viewer = viewer
        self._errors: dict[str, ErrorPanel] = {}
        self._exported: dict[str, list[ErrorClip]] = {}
        self._operator_uuids: set[str] = set()
        self._resolved: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._window = DeckWatchWindow(self._default_feeds)
        self._mode = mode
        self._camera_filter = camera_filter
        self._settings: DeckWatchSettings | None = None
        self._enabled = False
        self._run = _RunIdentity()
        self._seen: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._clips: list[ErrorClip] = []

    @property
    def enabled(self) -> bool:
        """Whether errors are currently exported."""
        return self._enabled

    @property
    def clips(self) -> list[ErrorClip]:
        """The clips exported so far, in export order."""
        return list(self._clips)

    @property
    def window(self) -> DeckWatchWindow:
        """The DeckWatch browser window (live feeds, and the error waiting for an operator)."""
        return self._window

    def _call(self, coro: Coroutine[Any, Any, Any]) -> Any:
        if self._loop is None:
            coro.close()
            raise RuntimeError("DeckWatch error clips: not configured yet")
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(30)

    def _default_feeds(self) -> CameraFeeds:
        def cameras() -> list[CameraInfo]:
            available = self._call(self._venus.get_camera_metadata())
            return self._camera_filter(available) if self._camera_filter else available

        return CameraFeeds(self._venus, cameras, self._call)

    async def configure(self) -> None:
        """Read the DeckWatch settings and decide whether to export. Never raises."""
        self._enabled = False
        self._loop = asyncio.get_running_loop()
        if self._mode is False:
            _logger.info("DeckWatch error clips: disabled by the client")
            return
        try:
            try:
                config_dir = (await self._venus.get_system_paths()).get("Config")
            except Exception:
                _logger.debug("DeckWatch error clips: system/paths lookup failed", exc_info=True)
                config_dir = None
            path = hxservices_cfg_path(config_dir)
            settings = await asyncio.to_thread(load_deckwatch_settings, path)
            if settings is None:
                _logger.info("DeckWatch error clips: off (no DeckWatch settings in %s)", path)
                return
            if not settings.recording_save_path:
                _logger.warning("DeckWatch error clips: off (no RecordingSavePath in %s)", path)
                return
            if self._mode is None:
                if settings.recording_mode is not DeckWatchRecordingMode.NONE:
                    _logger.info(
                        "DeckWatch error clips: off (RecordingMode=%s, VENUS exports its own clips)",
                        settings.recording_mode.name,
                    )
                    return
                if not await self._venus.get_deckwatch_enabled():
                    _logger.info("DeckWatch error clips: off (DeckWatch is not enabled in VENUS)")
                    return
            elif settings.recording_mode is not DeckWatchRecordingMode.NONE:
                _logger.warning(
                    "DeckWatch error clips: forced on while RecordingMode=%s; VENUS may export its own clips too",
                    settings.recording_mode.name,
                )
        except Exception:
            _logger.warning("DeckWatch error clips: off (could not read the DeckWatch settings)", exc_info=True)
            return
        self._settings = settings
        self._enabled = True
        _logger.info(
            "DeckWatch error clips: on -- %.1f s before / %.1f s after each error, into %s",
            settings.duration_prior_to_error_s,
            settings.duration_after_error_s,
            settings.recording_save_path,
        )

    def set_run(self, method_name: str | None, run_guid: str | None) -> None:
        """Name clips after this run (VENUS's ``methodName`` and ``runGuid``)."""
        if method_name:
            # VENUS reports the method file path; its clips use the bare name.
            self._run.method_name = Path(method_name.replace("\\", "/")).stem or method_name
        if run_guid and normalize_run_guid(run_guid):
            self._run.run_guid = normalize_run_guid(run_guid)

    def on_instrument_error(self, error: ErrorData) -> None:
        """Schedule clips for *error* the first time its UUID is seen. Returns at once."""
        if not self._enabled or self._settings is None or error.uuid in self._seen:
            return
        main_code = (error.code or "").split("/")[0]
        if main_code == "00":
            return
        self._seen.add(error.uuid)
        happened_at = _error_time(error, datetime.now())
        self._errors[error.uuid] = ErrorPanel(
            uuid=error.uuid,
            code=error.code or "",
            title=error.title or "",
            message=error.message or "",
            at=happened_at.strftime("%H:%M:%S"),
        )
        self._refresh_window(error.uuid)
        task = asyncio.get_running_loop().create_task(
            self._export(error.uuid, happened_at, self._settings), name=f"deckwatch-error-clips-{error.uuid}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def on_operator_involved(self, error_uuid: str) -> None:
        """Note that *error_uuid* was put to an operator; its banner (and clips, once exported) go up at once."""
        self._operator_uuids.add(error_uuid)
        self._refresh_window(error_uuid)

    def on_error_resolved(self, error_uuid: str) -> None:
        """Take *error_uuid*'s banner and clips down: a recovery option was selected."""
        self._resolved.add(error_uuid)
        self._operator_uuids.discard(error_uuid)
        try:
            self._window.resolve(error_uuid)
        except Exception:
            _logger.warning("DeckWatch error clips: could not close the view of error %s", error_uuid, exc_info=True)

    def _refresh_window(self, error_uuid: str) -> None:
        if self._viewer is False or error_uuid in self._resolved:
            return
        if self._viewer is None and error_uuid not in self._operator_uuids:
            return
        panel = self._errors.get(error_uuid)
        if panel is None:
            return
        clips = self._exported.get(error_uuid)
        if clips:
            panel.ready = True
            panel.clips = [(clip.camera, clip.path) for clip in clips]
        try:
            self._window.show(panel)
        except Exception:
            _logger.warning("DeckWatch error clips: could not show error %s in the window", error_uuid, exc_info=True)

    async def drain(self, timeout: float | None = None) -> None:
        """Wait for pending exports, at most *timeout* seconds (default: the capture window plus a minute)."""
        if not self._tasks:
            return
        if timeout is None:
            after = self._settings.duration_after_error_s if self._settings else 0.0
            timeout = after + _EXPORT_MARGIN_S + _DRAIN_EXTRA_S
        pending = list(self._tasks)
        _logger.info("DeckWatch error clips: waiting up to %.0f s for %d pending export(s)", timeout, len(pending))
        _done, not_done = await asyncio.wait(pending, timeout=timeout)
        for task in not_done:
            task.cancel()
        if not_done:
            _logger.warning(
                "DeckWatch error clips: %d export(s) did not finish in time and were cancelled", len(not_done)
            )

    async def _export(self, error_uuid: str, happened_at: datetime, settings: DeckWatchSettings) -> None:
        start = happened_at - timedelta(seconds=settings.duration_prior_to_error_s)
        end = happened_at + timedelta(seconds=settings.duration_after_error_s)
        wait = (end - datetime.now()).total_seconds() + _EXPORT_MARGIN_S
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            available = await self._venus.get_camera_metadata()
            cameras = self._camera_filter(available) if self._camera_filter else available
        except Exception:
            _logger.warning("DeckWatch error clips: cannot list cameras for error %s", error_uuid, exc_info=True)
            return
        if not cameras:
            _logger.warning("DeckWatch error clips: no cameras to export for error %s", error_uuid)
            return
        folder = Path(settings.recording_save_path)
        stamp = happened_at.strftime(_STAMP_FORMAT)
        prefix = f"{_safe_part(self._run.method_name)}_{self._run.run_guid}_{stamp}_"
        results = await asyncio.gather(
            *(self._export_camera(error_uuid, camera, start, end, folder, prefix) for camera in cameras)
        )
        written = [clip for clip in results if clip is not None]
        if written:
            self._exported[error_uuid] = written
            self._refresh_window(error_uuid)
        _logger.info(
            "DeckWatch error clips: error %s at %s -> %d of %d camera(s) exported to %s",
            error_uuid,
            happened_at.isoformat(timespec="milliseconds"),
            len(written),
            len(cameras),
            folder,
        )

    async def _export_camera(
        self,
        error_uuid: str,
        camera: CameraInfo,
        start: datetime,
        end: datetime,
        folder: Path,
        prefix: str,
    ) -> ErrorClip | None:
        try:
            content = await self._venus.export_camera_stream(camera.id, start, end)
        except Exception as exc:
            _logger.warning("DeckWatch error clips: export of %s for error %s failed: %s", camera.name, error_uuid, exc)
            return None
        if not content:
            _logger.warning("DeckWatch error clips: %s returned an empty clip for error %s", camera.name, error_uuid)
            return None
        try:
            path = await asyncio.to_thread(self._write, folder, prefix, _safe_part(camera.name), content)
        except OSError as exc:
            _logger.warning(
                "DeckWatch error clips: cannot write %s clip for error %s: %s", camera.name, error_uuid, exc
            )
            return None
        clip = ErrorClip(error_uuid, camera.name, str(path), start, end, len(content))
        self._clips.append(clip)
        _logger.info("DeckWatch error clips: wrote %s (%d bytes)", path, len(content))
        return clip

    @staticmethod
    def _write(folder: Path, prefix: str, camera: str, content: bytes) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{prefix}{camera}.mp4"
        n = 2
        while path.exists():
            path = folder / f"{prefix}{camera}-{n}.mp4"
            n += 1
        path.write_bytes(content)
        return path
