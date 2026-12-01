"""Tests for the user-facing DeckWatch time helpers and clip export inputs."""

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from hamilton_venus._internal._deckwatch_live_view import DeckWatchWindow
from hamilton_venus.devices.deckwatch_commands import DeckWatchDeviceCommands
from hamilton_venus.exceptions import DeckWatchNotConfiguredError, MethodError
from hamilton_venus.models import CameraInfo


class _FakeVenus:
    def __init__(self) -> None:
        self.export_args: tuple[str, datetime, datetime] | None = None

    async def export_camera_stream(self, camera_id: str, start: datetime, end: datetime) -> bytes:
        self.export_args = camera_id, start, end
        return b"mp4 bytes"


class _Client(DeckWatchDeviceCommands):
    def __init__(self) -> None:
        self.venus = _FakeVenus()
        self._connected_instrument = SimpleNamespace(
            venus=self.venus, deckwatch_error_clips=SimpleNamespace(window=DeckWatchWindow())
        )

    def _deckwatch_resolve_cameras(self, cameras: str | list[str] | None) -> list[CameraInfo]:
        return [CameraInfo(id="camera-1", name="Camera 1")]

    @staticmethod
    def _run(coro: object) -> object:
        return asyncio.run(coro)  # type: ignore[arg-type]


def test_get_timestamp_returns_aware_timestamp() -> None:
    result = _Client().deckwatch_get_timestamp()

    assert result.return_parameters.timestamp.tzinfo is not None


def test_export_clip_uses_duration_as_recent_interval(tmp_path: Path) -> None:
    client = _Client()
    output = tmp_path / "clips" / "recent.mp4"

    result = client.deckwatch_export_clip(str(output), duration_seconds=12)

    assert output.read_bytes() == b"mp4 bytes"
    assert result.return_parameters.camera_id == "camera-1"
    assert client.venus.export_args is not None
    _, start, end = client.venus.export_args
    assert end - start == timedelta(seconds=12)


def test_export_clip_accepts_iso_timestamp_and_duration(tmp_path: Path) -> None:
    client = _Client()
    output = tmp_path / "clip.mp4"

    client.deckwatch_export_clip(
        str(output),
        start_time="2026-01-02T03:04:05",
        duration_seconds=5,
    )

    assert client.venus.export_args is not None
    _, start, end = client.venus.export_args
    assert start.tzinfo is not None  # Naive ISO times are interpreted as local time.
    assert end - start == timedelta(seconds=5)


def test_export_clip_rejects_missing_or_conflicting_time_inputs(tmp_path: Path) -> None:
    client = _Client()

    with pytest.raises(ValueError, match="start_time or duration_seconds"):
        client.deckwatch_export_clip(str(tmp_path / "missing.mp4"))
    with pytest.raises(ValueError, match="end_time or duration_seconds"):
        client.deckwatch_export_clip(
            str(tmp_path / "conflict.mp4"),
            start_time="2026-01-02T03:04:05Z",
            end_time="2026-01-02T03:04:10Z",
            duration_seconds=5,
        )


def test_camera_selection_accepts_camera_objects_from_a_kept_result() -> None:
    import typing

    from pydantic import TypeAdapter

    hints = typing.get_type_hints(DeckWatchDeviceCommands.deckwatch_get_live_streams, include_extras=True)
    adapter = TypeAdapter(hints["cameras"])
    kept = [{"id": "a", "name": "LHS", "connectionState": "CONNECTED"}, {"id": "b", "name": "N8"}]

    assert adapter.validate_python(kept) == ["a", "b"]
    assert adapter.validate_python(kept[0]) == "a"
    assert adapter.validate_python("LHS") == "LHS"
    assert adapter.validate_python(None) is None


def test_open_live_view_serves_selected_cameras_without_earlier_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import urllib.request

    from hamilton_venus._internal import _deckwatch_live_view as live_view
    from hamilton_venus.devices import deckwatch_commands

    class _Stream:
        def __init__(self, url: str | None, protocol: int) -> None:
            self.live_stream_url = url
            self.protocol = protocol

    class _LiveVenus(_FakeVenus):
        async def get_camera_live_stream(self, camera_id: str) -> _Stream:
            return _Stream("https://cam/embed", 1)

        async def get_camera_image_url(self, camera_id: str) -> str:
            return "https://cam/still.jpg"

    class _LiveClient(_Client):
        def __init__(self) -> None:
            self.venus = _LiveVenus()
            self._connected_instrument = SimpleNamespace(
            venus=self.venus, deckwatch_error_clips=SimpleNamespace(window=DeckWatchWindow())
        )

    opened: list[str] = []
    monkeypatch.setattr(deckwatch_commands, "open_window", lambda url, **_: opened.append(url) or True)
    monkeypatch.setattr(live_view, "fetch_snapshot", lambda url: (b"jpeg:" + url.encode(), "image/jpeg"))
    client = _LiveClient()

    result = client.deckwatch_open_live_view()
    try:
        params = result.return_parameters
        assert params.open and params.window_opened and params.cameras == ["Camera 1"]
        assert opened == [params.url]
        feeds = json.load(urllib.request.urlopen(params.url + "streams.json"))
        assert feeds == [{"name": "Camera 1", "cameraId": "camera-1", "embedUrl": "https://cam/embed"}]
        page = urllib.request.urlopen(params.url).read().decode()
        assert "DeckWatch live view" in page
        still = urllib.request.urlopen(params.url + "snapshot/camera-1").read()
        assert still == b"jpeg:https://cam/still.jpg"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(params.url.rsplit("/", 2)[0] + "/wrong/streams.json")
    finally:
        closed = client.deckwatch_close_live_view()
    assert closed.return_parameters.open is False
    with pytest.raises(OSError):
        urllib.request.urlopen(params.url + "streams.json", timeout=2)


def test_open_live_view_shows_given_urls_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import urllib.request

    from hamilton_venus.devices import deckwatch_commands

    monkeypatch.setattr(deckwatch_commands, "open_window", lambda url, **_: True)
    client = _Client()
    result = client.deckwatch_open_live_view(urls=["https://example/stream"])
    try:
        feeds = json.load(urllib.request.urlopen(result.return_parameters.url + "streams.json"))
        assert feeds == [{"name": "https://example/stream", "cameraId": None, "embedUrl": "https://example/stream"}]
    finally:
        client.deckwatch_close_live_view()


def test_export_clip_without_path_uses_deckwatch_folder_with_camera_and_time(tmp_path: Path) -> None:
    client = _Client()
    client._deckwatch_load_settings = lambda refresh=False: (  # type: ignore[method-assign]
        tmp_path,
        SimpleNamespace(recording_save_path=str(tmp_path / "rec")),
    )

    result = client.deckwatch_export_clip(None, start_time="2026-11-10T08:30:15", duration_seconds=5)

    expected = tmp_path / "rec" / "Camera 1_2026-11-10-08-30-15.mp4"
    assert Path(result.return_parameters.path) == expected
    assert expected.read_bytes() == b"mp4 bytes"


def test_export_clip_without_path_needs_a_save_folder(tmp_path: Path) -> None:
    client = _Client()
    client._deckwatch_load_settings = lambda refresh=False: (tmp_path, None)  # type: ignore[method-assign]

    with pytest.raises(ValueError, match="RecordingSavePath"):
        client.deckwatch_export_clip(duration_seconds=5)


def test_export_clip_without_camera_exports_every_selected_camera(tmp_path: Path) -> None:
    client = _Client()
    client._deckwatch_resolve_cameras = lambda cameras: [  # type: ignore[method-assign]
        CameraInfo(id="camera-1", name="LHS"),
        CameraInfo(id="camera-2", name="RHS"),
    ]
    client._deckwatch_load_settings = lambda refresh=False: (  # type: ignore[method-assign]
        tmp_path,
        SimpleNamespace(recording_save_path=str(tmp_path)),
    )

    result = client.deckwatch_export_clip(start_time="2026-11-10T08:30:15", duration_seconds=5)

    assert [clip.camera_name for clip in result.return_parameters.clips] == ["LHS", "RHS"]
    assert (tmp_path / "LHS_2026-11-10-08-30-15.mp4").exists()
    assert (tmp_path / "RHS_2026-11-10-08-30-15.mp4").exists()


def test_save_camera_images_without_path_saves_every_selected_camera_in_the_deckwatch_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hamilton_venus.devices import deckwatch_commands

    class _ImageVenus(_FakeVenus):
        async def get_camera_image_url(self, camera_id: str) -> str:
            return f"https://cam/{camera_id}.jpg"

    client = _Client()
    client.venus = _ImageVenus()
    client._connected_instrument = SimpleNamespace(venus=client.venus)
    client._deckwatch_resolve_cameras = lambda cameras: [  # type: ignore[method-assign]
        CameraInfo(id="camera-1", name="LHS"),
        CameraInfo(id="camera-2", name="RHS"),
    ]
    client._deckwatch_load_settings = lambda refresh=False: (  # type: ignore[method-assign]
        tmp_path,
        SimpleNamespace(recording_save_path=str(tmp_path / "rec")),
    )
    monkeypatch.setattr(deckwatch_commands, "fetch_snapshot", lambda url: (b"jpeg:" + url.encode(), "image/jpeg"))

    result = client.deckwatch_save_camera_images()

    paths = [Path(image.path) for image in result.return_parameters.images]
    assert [path.parent for path in paths] == [tmp_path / "rec"] * 2
    assert [path.name.split("_")[0] for path in paths] == ["LHS", "RHS"]
    assert all(path.suffix == ".jpg" for path in paths)
    assert paths[0].read_bytes() == b"jpeg:https://cam/camera-1.jpg"

    named = client.deckwatch_save_camera_images(str(tmp_path / "shots" / "deck.jpg"))
    assert [Path(i.path).name for i in named.return_parameters.images] == ["deck_LHS.jpg", "deck_RHS.jpg"]


class _CameraVenus:
    """VENUS stand-in whose camera endpoints answer as configured."""

    def __init__(self, *, cameras: list[CameraInfo] | None = None, fail: bool = False, enabled: bool = True) -> None:
        self._cameras = cameras or []
        self._fail = fail
        self._enabled = enabled

    async def get_camera_metadata(self) -> list[CameraInfo]:
        if self._fail:
            raise MethodError("GetCameraMetadata failed (HTTP 400)")
        return self._cameras

    async def get_deckwatch_enabled(self) -> bool:
        return self._enabled

    async def get_system_paths(self) -> dict[str, str]:
        return {}


class _CameraClient(DeckWatchDeviceCommands):
    def __init__(self, venus: _CameraVenus, settings: object | None = object()) -> None:
        self._connected_instrument = SimpleNamespace(venus=venus)
        self._settings = settings

    def _deckwatch_load_settings(self, refresh: bool = False) -> tuple[Path, object | None]:
        return Path("HxServices.cfg"), self._settings

    @staticmethod
    def _run(coro: object) -> object:
        return asyncio.run(coro)  # type: ignore[arg-type]


def test_http_400_with_deckwatch_disabled_says_the_plugin_is_not_enabled() -> None:
    client = _CameraClient(_CameraVenus(fail=True, enabled=False))

    with pytest.raises(DeckWatchNotConfiguredError, match="plugin is not enabled"):
        client.deckwatch_get_cameras()


def test_http_400_without_deckwatch_settings_says_there_are_none() -> None:
    client = _CameraClient(_CameraVenus(fail=True), settings=None)

    with pytest.raises(DeckWatchNotConfiguredError, match=r"no DeckWatch settings in HxServices\.cfg"):
        client.deckwatch_start_recording()


def test_http_400_with_no_known_cause_keeps_the_original_error_text() -> None:
    client = _CameraClient(_CameraVenus(fail=True))

    with pytest.raises(DeckWatchNotConfiguredError, match=r"HTTP 400") as info:
        client.deckwatch_get_cameras()
    assert isinstance(info.value.__cause__, MethodError)


def test_commands_that_need_cameras_say_when_there_are_none() -> None:
    client = _CameraClient(_CameraVenus(cameras=[]))

    with pytest.raises(DeckWatchNotConfiguredError, match="no cameras"):
        client.deckwatch_add_bookmark("mark")


def test_listing_cameras_with_none_configured_returns_an_empty_list() -> None:
    result = _CameraClient(_CameraVenus(cameras=[])).deckwatch_get_cameras()

    assert result.return_parameters.cameras == []
