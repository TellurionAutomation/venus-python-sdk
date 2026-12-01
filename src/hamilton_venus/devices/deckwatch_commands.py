"""DeckWatch camera command methods for the instrument clients.

DeckWatch is a VENUS plugin, so unlike the HHC / ODTC these are not a standalone
driver -- but unlike the HHS they do not go through the run-message channel
either: each method is a plain REST call to the VENUS WebAPI
(``/api/vector/v3/cameras``). They work once the client is started, with or
without an instrument connection.

Cameras are addressed by id or by display name (as DeckWatch shows them, e.g.
``"LHS"``). DeckWatch reports every camera of the recording software's site,
including cameras of other instruments, so ``cameras=None`` means the
*selected* cameras: those chosen for this client with
:meth:`~DeckWatchDeviceCommands.deckwatch_select_cameras`, else the machine's
selection saved by ``hamilton-deckwatch --configure``, else every camera.

The DeckWatch settings in VENUS's ``HxServices.cfg`` (see
:meth:`DeckWatchDeviceCommands.deckwatch_get_settings`) shape what these
methods do:

* ``RecordingMode`` ``0`` (on error) or ``1`` (entire run): VENUS starts, stops
  and exports recordings itself. :meth:`~DeckWatchDeviceCommands.deckwatch_start_recording`
  stops VENUS's recording on the requested cameras before starting its own.
* ``RecordingMode`` ``2`` (none): recordings are entirely up to these methods,
  and the client exports error clips itself: for every instrument error,
  whether the SDK resolves it or hands it to the VENUS dialog, each selected
  camera's recording around the error goes to ``RecordingSavePath`` (see the
  ``deckwatch_error_clips`` client option and
  :meth:`~DeckWatchDeviceCommands.deckwatch_get_error_clips`).

When the settings cannot be read (e.g. VENUS on another PC), no rule is applied.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, TypeVar, cast

from pydantic import BeforeValidator

from hamilton_venus._internal._deckwatch_clips import list_run_clips, normalize_run_guid, parse_clip_path
from hamilton_venus._internal._deckwatch_error_clips import _STAMP_FORMAT, _safe_part
from hamilton_venus._internal._deckwatch_live_view import (
    CameraFeeds,
    LiveFeed,
    LiveViewServer,
    fetch_snapshot,
    open_window,
)
from hamilton_venus._internal._deckwatch_selection import (
    apply_camera_selection,
    camera_selection_path,
    load_camera_selection,
    save_camera_selection,
)
from hamilton_venus._internal._deckwatch_settings import hxservices_cfg_path, load_deckwatch_settings
from hamilton_venus.exceptions import DeckWatchNotConfiguredError, MethodError, VenusCommandUnsupportedError
from hamilton_venus.models import (
    CameraBookmarkRequest,
    CameraInfo,
    CommandResponse,
    DeckWatchBookmarkResponse,
    DeckWatchCameraRef,
    DeckWatchCameraSelectionResponse,
    DeckWatchCamerasResponse,
    DeckWatchEnabledResponse,
    DeckWatchExportResponse,
    DeckWatchLiveStreamsResponse,
    DeckWatchLiveViewResponse,
    DeckWatchRecordingResponse,
    DeckWatchRunClipsResponse,
    DeckWatchSaveImagesResponse,
    DeckWatchSettings,
    DeckWatchSettingsResponse,
    DeckWatchTimestampResponse,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient

_ResponseT = TypeVar("_ResponseT", bound=CommandResponse)

logger = logging.getLogger(__name__)


def _camera_key(value: Any) -> Any:
    if isinstance(value, dict):
        return value.get("id") or value.get("cameraId") or value.get("name") or value
    return getattr(value, "id", value)


def _coerce_camera_selection(value: Any) -> Any:
    """Accept camera objects (as Studio passes a kept result) as well as ids or names."""
    if isinstance(value, (list, tuple)):
        return [_camera_key(item) for item in value]
    return _camera_key(value)


CameraSelection = Annotated[str | list[str] | None, BeforeValidator(_coerce_camera_selection)]


class DeckWatchDeviceCommands:
    """Device command group for the VENUS DeckWatch camera plugin."""

    if TYPE_CHECKING:

        @property
        def _connected_instrument(self) -> _AsyncInstrumentClient: ...

        def _run(self, coro: Coroutine[Any, Any, Any]) -> Any: ...

    @staticmethod
    def _deckwatch_ok(model_type: type[_ResponseT], return_parameters: object) -> _ResponseT:
        return model_type.model_validate(
            {
                "returnStatus": "Success",
                "returnCode": 0,
                "returnParameters": return_parameters,
            }
        )

    def _deckwatch_load_settings(self, refresh: bool = False) -> tuple[Path, DeckWatchSettings | None]:
        """Read ``HxServices.cfg`` once per client (or again with *refresh*)."""
        cached = getattr(self, "_deckwatch_settings_cache", None)
        if cached is not None and not refresh:
            return cast("tuple[Path, DeckWatchSettings | None]", cached)
        try:
            config_dir = self._run(self._connected_instrument.venus.get_system_paths()).get("Config")
        except Exception:
            logger.debug("DeckWatch: system/paths lookup failed; using the default Config directory", exc_info=True)
            config_dir = None
        path = hxservices_cfg_path(config_dir)
        settings = load_deckwatch_settings(path)
        if settings is None:
            logger.warning("DeckWatch: no settings found in %s; recording-mode rules are not applied", path)
        else:
            logger.info(
                "DeckWatch: settings from %s: recording_mode=%s proxy_live_stream=%s",
                path,
                settings.recording_mode.name,
                settings.proxy_live_stream,
            )
        cached = (path, settings)
        self._deckwatch_settings_cache = cached
        return cached

    def _deckwatch_selection(
        self, available: list[CameraInfo]
    ) -> tuple[str, list[CameraInfo], list[DeckWatchCameraRef]]:
        """The active selection as ``(source, cameras, missing)``; see the module docstring."""
        session: list[DeckWatchCameraRef] | None = getattr(self, "_deckwatch_session_selection", None)
        if session:
            source, refs = "session", session
        else:
            saved = load_camera_selection()
            if saved is None or not saved.cameras:
                return "all", available, []
            source, refs = "machine", saved.cameras
        found, missing = apply_camera_selection(available, refs)
        if missing:
            logger.warning(
                "DeckWatch: %d selected camera(s) not reported by DeckWatch: %s",
                len(missing),
                ", ".join(ref.name or ref.id for ref in missing),
            )
        if not found:
            logger.warning("DeckWatch: none of the %s-selected cameras is available; using every camera", source)
            return "all", available, missing
        return source, found, missing

    def _deckwatch_not_configured_reason(self) -> str | None:
        """Why DeckWatch cannot serve cameras on this system, or ``None`` if nothing points to a cause."""
        try:
            if not self._run(self._connected_instrument.venus.get_deckwatch_enabled()):
                return "the DeckWatch plugin is not enabled in VENUS"
        except Exception:
            logger.debug("DeckWatch: enabled check failed", exc_info=True)
        try:
            path, settings = self._deckwatch_load_settings()
            if settings is None:
                return f"there are no DeckWatch settings in {path}"
        except Exception:
            logger.debug("DeckWatch: settings check failed", exc_info=True)
        return None

    def _deckwatch_available_cameras(self, *, require_cameras: bool = True) -> list[CameraInfo]:
        """Every camera DeckWatch reports, with a clear error when DeckWatch is not set up.

        Raises
        ------
        DeckWatchNotConfiguredError
            DeckWatch is not configured or enabled, VENUS refused the camera
            request, or (with *require_cameras*) it reports no cameras.
        """
        guidance = "Set DeckWatch up in the VENUS Configuration Editor and enable the plugin."
        try:
            cameras = self._run(self._connected_instrument.venus.get_camera_metadata())
        except MethodError as exc:
            reason = self._deckwatch_not_configured_reason()
            detail = (
                f"DeckWatch is not available on this system: {reason}."
                if reason
                else (f"DeckWatch did not return its cameras ({exc}).")
            )
            raise DeckWatchNotConfiguredError(f"{detail} {guidance}") from exc
        if require_cameras and not cameras:
            raise DeckWatchNotConfiguredError(
                "DeckWatch reports no cameras on this system. Add the instrument's cameras in DeckWatch "
                "and check the recording software connection."
            )
        return cast("list[CameraInfo]", cameras)

    def _deckwatch_resolve_cameras(self, cameras: CameraSelection) -> list[CameraInfo]:
        """Map camera ids or display names to DeckWatch cameras (``None`` = the selected ones)."""
        available = self._deckwatch_available_cameras()
        coerced = _coerce_camera_selection(cameras)
        if coerced is None:
            return self._deckwatch_selection(available)[1]
        requested: list[str] = [coerced] if isinstance(coerced, str) else list(coerced)
        if not requested:
            raise ValueError("cameras must not be empty (omit `cameras` to use the selected cameras)")
        by_id = {camera.id: camera for camera in available}
        by_name = {camera.name.casefold(): camera for camera in available}
        resolved: list[CameraInfo] = []
        for key in requested:
            camera = by_id.get(key) or by_name.get(key.casefold())
            if camera is None:
                names = ", ".join(sorted(c.name for c in available)) or "none"
                raise ValueError(f"Unknown DeckWatch camera {key!r}; available cameras: {names}")
            if camera not in resolved:
                resolved.append(camera)
        return resolved

    # -- discovery ------------------------------------------------------------

    @staticmethod
    def _deckwatch_datetime(value: datetime | str, name: str) -> datetime:
        """Accept a Python datetime or an ISO-8601 string (as Studio variables provide)."""
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"{name} must be a datetime or ISO-8601 string") from exc
        if isinstance(value, datetime):
            return value.astimezone() if value.tzinfo is None else value
        raise TypeError(f"{name} must be a datetime or ISO-8601 string")

    def deckwatch_get_timestamp(self) -> DeckWatchTimestampResponse:
        """Capture the current local time for use as an export or bookmark boundary.

        In Studio, keep ``returnParameters.timestamp`` as a variable and pass it
        to a later DeckWatch command; ISO-8601 strings are accepted there.
        """
        timestamp = datetime.now().astimezone()
        return self._deckwatch_ok(DeckWatchTimestampResponse, {"timestamp": timestamp})

    def deckwatch_is_enabled(self) -> DeckWatchEnabledResponse:
        """Return whether the DeckWatch camera plugin is enabled in VENUS."""
        enabled = self._run(self._connected_instrument.venus.get_deckwatch_enabled())
        return self._deckwatch_ok(DeckWatchEnabledResponse, {"enabled": enabled})

    def deckwatch_get_settings(self, refresh: bool = False) -> DeckWatchSettingsResponse:
        """Return the DeckWatch settings from VENUS's ``HxServices.cfg``.

        The file is read once per client and cached. The VENUS WebAPI itself
        reads it only at startup, so after editing the settings in the VENUS
        Configuration Editor, restart VENUS before relying on them.

        Parameters
        ----------
        refresh:
            Read the file again instead of using the cached settings.
        """
        path, settings = self._deckwatch_load_settings(refresh=refresh)
        return self._deckwatch_ok(
            DeckWatchSettingsResponse,
            {"configPath": str(path), "settings": settings.model_dump(by_alias=True) if settings else None},
        )

    def deckwatch_get_cameras(self) -> DeckWatchCamerasResponse:
        """Return every camera DeckWatch reports, and which of them are selected.

        Lists the whole recording-software site, cameras of other instruments
        included; ``selectedCameraIds`` names the ones in the active selection.
        """
        cameras = self._deckwatch_available_cameras(require_cameras=False)
        _, selected, _ = self._deckwatch_selection(cameras)
        return self._deckwatch_ok(
            DeckWatchCamerasResponse,
            {
                "cameras": [camera.model_dump(by_alias=True) for camera in cameras],
                "selectedCameraIds": [camera.id for camera in selected],
            },
        )

    # -- camera selection -----------------------------------------------------

    def deckwatch_get_camera_selection(self) -> DeckWatchCameraSelectionResponse:
        """Return the cameras that ``cameras=None`` stands for, and where that choice comes from.

        ``source`` is ``"session"`` (set with :meth:`deckwatch_select_cameras`
        for this client), ``"machine"`` (saved by ``hamilton-deckwatch
        --configure``) or ``"all"`` (nothing selected). ``missing`` lists
        selected cameras DeckWatch no longer reports.
        """
        available = self._deckwatch_available_cameras(require_cameras=False)
        source, cameras, missing = self._deckwatch_selection(available)
        return self._deckwatch_ok(
            DeckWatchCameraSelectionResponse,
            {
                "source": source,
                "path": str(camera_selection_path()),
                "cameras": [camera.model_dump(by_alias=True) for camera in cameras],
                "missing": [ref.model_dump(by_alias=True) for ref in missing],
            },
        )

    def deckwatch_select_cameras(
        self,
        cameras: CameraSelection,
        save: bool = False,
    ) -> DeckWatchCameraSelectionResponse:
        """Choose the cameras that ``cameras=None`` stands for.

        Parameters
        ----------
        cameras:
            Camera ids or names. ``None`` drops this client's choice, so the
            machine's saved selection applies again.
        save:
            Also save the choice as the machine's selection, used by every
            client on this PC (``None`` with *save* removes the saved selection).
        """
        if cameras is None:
            self._deckwatch_session_selection = None
            if save:
                path = save_camera_selection([])
                logger.info("DeckWatch: removed the saved camera selection %s", path)
        else:
            resolved = self._deckwatch_resolve_cameras(cameras)
            refs = [DeckWatchCameraRef(id=camera.id, name=camera.name) for camera in resolved]
            self._deckwatch_session_selection = refs
            logger.info("DeckWatch: selected camera(s) %s", ", ".join(ref.name for ref in refs))
            if save:
                path = save_camera_selection(refs)
                logger.info("DeckWatch: saved the camera selection to %s", path)
        return self.deckwatch_get_camera_selection()

    def deckwatch_get_live_streams(self, cameras: CameraSelection = None) -> DeckWatchLiveStreamsResponse:
        """Return the live stream URL and protocol of each camera.

        Parameters
        ----------
        cameras:
            Camera ids or names; ``None`` for the selected cameras.
        """
        venus = self._connected_instrument.venus
        streams = []
        for camera in self._deckwatch_resolve_cameras(cameras):
            stream = self._run(venus.get_camera_live_stream(camera.id))
            streams.append(
                {
                    "cameraId": camera.id,
                    "name": camera.name,
                    "liveStreamUrl": stream.live_stream_url,
                    "protocol": stream.protocol,
                }
            )
        return self._deckwatch_ok(DeckWatchLiveStreamsResponse, {"streams": streams})

    def deckwatch_save_camera_images(
        self,
        output_path: str | None = None,
        camera: CameraSelection = None,
    ) -> DeckWatchSaveImagesResponse:
        """Save a current still image (JPEG) from each camera.

        Leave ``camera`` blank to save every selected camera. Leave ``output_path``
        blank to save into the DeckWatch recording folder (``RecordingSavePath``)
        as ``<camera name>_<yyyy-mm-dd-hh-mm-ss>.jpg``.

        Parameters
        ----------
        output_path:
            JPEG file to write; parent directories are created. With several
            cameras, the camera name is added to the file name.
        camera:
            Camera id or name; blank saves all selected cameras.
        """
        venus = self._connected_instrument.venus
        cameras = self._deckwatch_resolve_cameras(camera)
        if not cameras:
            raise ValueError("No cameras to save; select cameras or provide a camera")
        folder = "" if output_path else self._deckwatch_save_folder()
        stamp = datetime.now().strftime(_STAMP_FORMAT)
        images: list[dict[str, Any]] = []
        for resolved in cameras:
            path = self._deckwatch_output_path(output_path, folder, resolved.name, len(cameras), stamp, ".jpg")
            content, _ = fetch_snapshot(self._run(venus.get_camera_image_url(resolved.id)))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            logger.info("DeckWatch: saved %d byte(s) of %s to %s", len(content), resolved.name, path)
            images.append(
                {"cameraId": resolved.id, "cameraName": resolved.name, "path": str(path), "sizeBytes": len(content)}
            )
        return self._deckwatch_ok(DeckWatchSaveImagesResponse, {**images[0], "images": images})

    def _deckwatch_save_folder(self) -> str:
        _, settings = self._deckwatch_load_settings()
        folder = settings.recording_save_path if settings else ""
        if not folder:
            raise ValueError("No DeckWatch recording folder (RecordingSavePath) is configured; provide output_path")
        return folder

    @staticmethod
    def _deckwatch_output_path(
        output_path: str | None, folder: str, camera_name: str, count: int, stamp: str, suffix: str
    ) -> Path:
        """Where one camera's file goes: the given path (camera name added for several), else the default folder."""
        if not output_path:
            return Path(folder) / f"{_safe_part(camera_name)}_{stamp}{suffix}"
        given = Path(output_path)
        if count == 1:
            return given
        return given.with_name(f"{given.stem}_{_safe_part(camera_name)}{given.suffix or suffix}")

    def deckwatch_open_live_view(
        self,
        cameras: CameraSelection = None,
        urls: list[str] | None = None,
        refresh_seconds: float = 1.0,
        app_window: bool = True,
    ) -> DeckWatchLiveViewResponse:
        """Open a browser window showing the live feeds of the cameras.

        No earlier command is needed: leave ``cameras`` blank to show the selected
        cameras, or name some (ids, names, or the result of an earlier DeckWatch
        command). The window is a bare app window (no tabs or address bar) in Edge
        or Chrome when one is installed, else a tab in the default browser. Cameras
        whose stream a browser can play (WebRTC, HLS) are embedded live; the others
        show a still image refreshed every ``refresh_seconds``. Calling this again
        replaces the previous window's feed. Close it with
        :meth:`deckwatch_close_live_view`, or by closing the window itself.

        Parameters
        ----------
        cameras:
            Camera ids or names; ``None`` for the selected cameras.
        urls:
            Stream or page URLs to show instead of cameras.
        refresh_seconds:
            How often still images refresh (at least 0.2).
        app_window:
            ``True`` for a bare app window; ``False`` for a normal browser tab.
        """
        self.deckwatch_close_live_view()
        venus = self._connected_instrument.venus
        if urls:
            feeds = [LiveFeed(name=url, embed_url=url) for url in urls]
            names = list(urls)

            def provider() -> list[LiveFeed]:
                return feeds

            def snapshot(camera_id: str) -> tuple[bytes, str]:
                raise ValueError("no still image for a URL feed")
        else:
            resolved = self._deckwatch_resolve_cameras(cameras)
            names = [camera.name for camera in resolved]
            camera_feeds = CameraFeeds(venus, lambda: resolved, self._run)
            provider = camera_feeds.streams
            snapshot = camera_feeds.snapshot

        server = LiveViewServer(provider, snapshot, title="DeckWatch live view", refresh_seconds=refresh_seconds)
        server.start()
        self._connected_instrument.deckwatch_error_clips.window.attach(server)
        opened = open_window(server.url, app_window=app_window)
        logger.info("DeckWatch: live view of %s at %s (window opened: %s)", ", ".join(names), server.url, opened)
        return self._deckwatch_ok(
            DeckWatchLiveViewResponse,
            {"open": True, "url": server.url, "cameras": names, "windowOpened": opened},
        )

    def deckwatch_close_live_view(self) -> DeckWatchLiveViewResponse:
        """Stop serving the live view; its window then stops updating (close the window itself separately)."""
        try:
            window = self._connected_instrument.deckwatch_error_clips.window
        except RuntimeError:
            return self._deckwatch_ok(DeckWatchLiveViewResponse, {"open": False})
        if window.close():
            logger.info("DeckWatch: live view closed")
        return self._deckwatch_ok(DeckWatchLiveViewResponse, {"open": False})

    # -- VENUS-managed clips --------------------------------------------------

    def deckwatch_get_run_clips(
        self,
        run_guid: str | None = None,
        save_dir: str | None = None,
        all_cameras: bool = False,
    ) -> DeckWatchRunClipsResponse:
        """Return the clips VENUS-managed recording has written for a run.

        With ``RecordingMode`` on error or entire run, VENUS exports one clip
        per camera of the recording-software site into the DeckWatch
        ``RecordingSavePath``. This lists the finished and in-progress files of
        *run_guid* there, oldest first -- of the selected cameras only, unless
        *all_cameras*.

        Parameters
        ----------
        run_guid:
            VENUS run GUID; ``None`` for the current run.
        save_dir:
            Folder to look in; ``None`` for ``RecordingSavePath`` from the
            DeckWatch settings.
        all_cameras:
            Include clips of cameras outside the selection.
        """
        _, settings = self._deckwatch_load_settings()
        folder = save_dir or (settings.recording_save_path if settings else "")
        if not folder:
            raise VenusCommandUnsupportedError(
                "DeckWatch recording folder unknown: no RecordingSavePath in HxServices.cfg; pass save_dir"
            )
        if run_guid is None:
            try:
                run_guid = self._run(self._connected_instrument.venus.get_run_guid())
            except MethodError as exc:
                raise ValueError(f"No active VENUS run to take the run GUID from; pass run_guid ({exc})") from exc
            if not run_guid:
                raise ValueError("VENUS reported no run GUID; pass run_guid")
        # SDK-made error clips (RecordingMode none) are always MP4.
        extension = settings.clip_extension if settings and settings.venus_manages_recording else ".mp4"
        clips = list_run_clips(Path(folder), run_guid, extension)
        if not all_cameras:
            # Clip files carry the camera's display name, not its id.
            selected = {camera.name.casefold() for camera in self._deckwatch_resolve_cameras(None)}
            clips = [clip for clip in clips if clip.camera.casefold() in selected]
        return self._deckwatch_ok(
            DeckWatchRunClipsResponse,
            {
                "runGuid": normalize_run_guid(run_guid),
                "saveDir": folder,
                "clips": [clip.model_dump(by_alias=True) for clip in clips],
            },
        )

    def deckwatch_get_error_clips(self) -> DeckWatchRunClipsResponse:
        """Return the error clips this client has exported itself so far.

        With ``RecordingMode`` none (or ``deckwatch_error_clips=True``), the
        client exports clips around every instrument error in the background;
        this lists the ones finished so far, in export order. Pending exports
        are waited for when the client stops, and the list stays available
        after it has stopped (e.g. after an abort shut it down).
        """
        instrument = getattr(self, "_instrument", None)
        exporter = (
            instrument.deckwatch_error_clips if instrument is not None else getattr(self, "_deckwatch_exporter", None)
        )
        if exporter is None:
            raise RuntimeError("Client is not started. Call start() or use 'with' statement.")
        clips = []
        for exported in exporter.clips:
            clip = parse_clip_path(Path(exported.path))
            if clip is not None:
                clips.append(clip.model_dump(by_alias=True))
        folder = str(Path(exporter.clips[0].path).parent) if exporter.clips else ""
        run_guid = clips[0]["runGuid"] if clips else ""
        return self._deckwatch_ok(
            DeckWatchRunClipsResponse,
            {"runGuid": run_guid, "saveDir": folder, "clips": clips},
        )

    # -- recording ------------------------------------------------------------

    def deckwatch_start_recording(self, cameras: CameraSelection = None) -> DeckWatchRecordingResponse:
        """Start recording on the given cameras.

        When VENUS manages recording (``RecordingMode`` on error or entire
        run), its recording on these cameras is stopped first -- saved to the
        DeckWatch default location -- so this recording can start.

        Parameters
        ----------
        cameras:
            Camera ids or names; ``None`` for the selected cameras.
        """
        venus = self._connected_instrument.venus
        camera_ids = [camera.id for camera in self._deckwatch_resolve_cameras(cameras)]
        _, settings = self._deckwatch_load_settings()
        stopped_managed = False
        if settings is not None and settings.venus_manages_recording:
            logger.info(
                "DeckWatch: RecordingMode=%s, stopping VENUS-managed recording on %d camera(s) first",
                settings.recording_mode.name,
                len(camera_ids),
            )
            try:
                self._run(venus.stop_camera_recording(camera_ids))
                stopped_managed = True
            except MethodError as exc:
                # Nothing to stop (e.g. no error capture in progress) must not block the new recording.
                logger.warning("DeckWatch: stopping VENUS-managed recording failed, starting anyway: %s", exc)
        logger.info("DeckWatch: starting recording on %d camera(s)", len(camera_ids))
        timestamp = datetime.now().astimezone()
        self._run(venus.start_camera_recording(camera_ids))
        return self._deckwatch_ok(
            DeckWatchRecordingResponse,
            {"cameraIds": camera_ids, "stoppedManagedRecording": stopped_managed, "timestamp": timestamp},
        )

    def deckwatch_stop_recording(
        self,
        cameras: CameraSelection = None,
        save_path: str | None = None,
    ) -> DeckWatchRecordingResponse:
        """Stop recording on the given cameras and save the recordings.

        Parameters
        ----------
        cameras:
            Camera ids or names; ``None`` for the selected cameras.
        save_path:
            Where DeckWatch saves the recordings: ``None`` for its default
            location, a directory to save there with generated file names, or a
            bare file name to save under that name (suffixed with the camera
            name) in the default location.
        """
        camera_ids = [camera.id for camera in self._deckwatch_resolve_cameras(cameras)]
        logger.info("DeckWatch: stopping recording on %d camera(s) (save_path=%r)", len(camera_ids), save_path)
        timestamp = datetime.now().astimezone()
        self._run(self._connected_instrument.venus.stop_camera_recording(camera_ids, save_path))
        return self._deckwatch_ok(
            DeckWatchRecordingResponse,
            {"cameraIds": camera_ids, "savePath": save_path, "timestamp": timestamp},
        )

    def deckwatch_add_bookmark(
        self,
        name: str,
        cameras: CameraSelection = None,
        description: str = "",
        start_time: datetime | str | None = None,
        duration_seconds: float = 0.0,
    ) -> DeckWatchBookmarkResponse:
        """Add a bookmark to the cameras' recordings.

        Parameters
        ----------
        name:
            Bookmark name shown in DeckWatch.
        cameras:
            Camera ids or names; ``None`` for the selected cameras.
        description:
            Optional longer text stored with the bookmark.
        start_time:
            When the bookmarked moment starts; ``None`` for now. Accepts a
            datetime or ISO-8601 string; naive times are interpreted locally.
        duration_seconds:
            Length of the bookmarked span; ``0`` marks a single moment.
        """
        if duration_seconds < 0:
            raise ValueError("duration_seconds must be greater than or equal to 0")
        camera_ids = [camera.id for camera in self._deckwatch_resolve_cameras(cameras)]
        bookmark_start = (
            self._deckwatch_datetime(start_time, "start_time")
            if start_time is not None
            else datetime.now().astimezone()
        )
        bookmark = CameraBookmarkRequest.model_validate(
            {
                "name": name,
                "description": description,
                "cameraIds": camera_ids,
                "startTime": bookmark_start,
                "duration": timedelta(seconds=duration_seconds),
            }
        )
        logger.info("DeckWatch: adding bookmark %r on %d camera(s)", name, len(camera_ids))
        self._run(self._connected_instrument.venus.add_camera_bookmark(bookmark))
        return self._deckwatch_ok(
            DeckWatchBookmarkResponse,
            {
                "name": name,
                "cameraIds": camera_ids,
                "startTime": bookmark.start_time,
                "durationSeconds": duration_seconds,
            },
        )

    def deckwatch_export_clip(
        self,
        output_path: str | None = None,
        camera: CameraSelection = None,
        start_time: datetime | str | None = None,
        end_time: datetime | str | None = None,
        duration_seconds: float | None = None,
    ) -> DeckWatchExportResponse:
        """Export camera recordings between two times to MP4 files.

        Leave ``camera`` blank to export every selected camera (one file each),
        or provide an explicit camera id/name. Give a start
        and end time, a start time (ending now), or a duration (the most recent
        interval). Times accept Python datetimes or ISO-8601 strings; naive
        datetimes are local time.

        Parameters
        ----------
        output_path:
            MP4 file to write; parent directories are created. Blank uses the
            DeckWatch recording folder (``RecordingSavePath``) with the file name
            ``<camera name>_<start time yyyy-mm-dd-hh-mm-ss>.mp4``. With several
            cameras, the camera name is added to the given file name.
        camera:
            Camera id or name; blank exports all selected cameras.
        start_time:
            Beginning of the clip. If omitted, ``duration_seconds`` is required.
        end_time:
            End of the clip; blank means now.
        duration_seconds:
            Clip length in seconds. With no start time, exports this many seconds
            ending at ``end_time`` (or now). With a start time, sets the end time.
        """
        if duration_seconds is not None and duration_seconds <= 0:
            raise ValueError("duration_seconds must be greater than 0")
        if duration_seconds is not None and end_time is not None:
            raise ValueError("provide end_time or duration_seconds, not both")

        now = datetime.now().astimezone()
        start = self._deckwatch_datetime(start_time, "start_time") if start_time is not None else None
        end = self._deckwatch_datetime(end_time, "end_time") if end_time is not None else None
        if duration_seconds is not None:
            duration = timedelta(seconds=duration_seconds)
            if start is None:
                end = end or now
                start = end - duration
            else:
                end = start + duration
        elif start is None:
            raise ValueError("provide start_time or duration_seconds")
        elif end is None:
            end = now

        assert start is not None and end is not None
        if end <= start:
            raise ValueError("end_time must be later than start_time")
        cameras = self._deckwatch_resolve_cameras(camera)
        if not cameras:
            raise ValueError("No cameras to export; select cameras or provide a camera")
        folder = "" if output_path else self._deckwatch_save_folder()
        stamp = start.strftime(_STAMP_FORMAT)
        clips: list[dict[str, Any]] = []
        for resolved in cameras:
            path = self._deckwatch_output_path(output_path, folder, resolved.name, len(cameras), stamp, ".mp4")
            logger.info(
                "DeckWatch: exporting %s from %s to %s into %s",
                resolved.name,
                start.isoformat(),
                end.isoformat(),
                path,
            )
            content = self._run(self._connected_instrument.venus.export_camera_stream(resolved.id, start, end))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            logger.info("DeckWatch: exported %d byte(s) to %s", len(content), path)
            clips.append(
                {
                    "cameraId": resolved.id,
                    "cameraName": resolved.name,
                    "path": str(path),
                    "sizeBytes": len(content),
                    "startTime": start,
                    "endTime": end,
                }
            )
        return self._deckwatch_ok(DeckWatchExportResponse, {**clips[0], "clips": clips})
