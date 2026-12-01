"""Tests for the DeckWatch window that shows a waiting error's clips next to the live feeds."""

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from hamilton_venus._internal import _deckwatch_live_view as live_view
from hamilton_venus._internal._deckwatch_error_clips import DeckWatchErrorClipExporter
from hamilton_venus._internal._deckwatch_live_view import CameraFeeds, DeckWatchWindow, ErrorPanel, LiveViewServer
from hamilton_venus.models import CameraInfo


def _server() -> LiveViewServer:
    server = LiveViewServer(lambda: [], lambda _id: (b"", "image/jpeg"), title="t", refresh_seconds=1)
    server.start()
    return server


def _get(url: str, headers: dict[str, str] | None = None) -> urllib.request.addinfourl:
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=5)


def test_server_reports_exporting_then_serves_clips_with_ranges_then_clears(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0123456789")
    server = _server()
    try:
        assert json.load(_get(server.url + "state.json"))["error"] is None

        server.set_panel(ErrorPanel(uuid="u 1", code="02/61", title="Z drive", at="08:30:15"))
        error = json.load(_get(server.url + "state.json"))["error"]
        assert (error["status"], error["clips"], error["code"]) == ("exporting", [], "02/61")

        server.set_panel(ErrorPanel(uuid="u 1", code="02/61", ready=True, clips=[("LHS", str(clip))]))
        error = json.load(_get(server.url + "state.json"))["error"]
        assert error["status"] == "ready"
        assert error["clips"][0]["camera"] == "LHS"
        url = server.url + error["clips"][0]["url"]
        assert _get(url).read() == b"0123456789"
        part = _get(url, {"Range": "bytes=2-4"})
        assert (part.status, part.read(), part.headers["Content-Range"]) == (206, b"234", "bytes 2-4/10")
        with pytest.raises(urllib.error.HTTPError):
            _get(server.url + "clip/other/0")

        assert server.clear_panel("u 1")
        assert json.load(_get(server.url + "state.json"))["error"] is None
    finally:
        server.stop()


def test_window_opens_itself_for_an_error_and_closes_after_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(live_view, "open_window", lambda url, **_: opened.append(url) or True)
    monkeypatch.setattr(live_view, "_AUTO_CLOSE_LINGER_SECONDS", 0.05)
    feeds = SimpleNamespace(streams=lambda: [], snapshot=lambda _id: (b"", "image/jpeg"))
    window = DeckWatchWindow(lambda: feeds)  # type: ignore[arg-type, return-value]

    window.show(ErrorPanel(uuid="e1", code="02/61"))
    server = window.server
    assert server is not None and len(opened) == 1
    state = json.load(_get(server.url + "state.json"))
    assert state["error"]["status"] == "exporting" and state["autoClose"] is True

    window.show(ErrorPanel(uuid="e1", code="02/61", ready=True, clips=[]))
    assert len(opened) == 1

    window.resolve("e1")
    assert json.load(_get(server.url + "state.json"))["error"] is None
    for _ in range(100):
        if window.server is None:
            break
        asyncio.run(asyncio.sleep(0.05))
    assert window.server is None


def test_window_reuses_an_open_live_view_and_reopens_it_when_its_window_was_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(live_view, "open_window", lambda url, **_: opened.append(url) or True)
    window = DeckWatchWindow(None)
    server = _server()
    window.attach(server)
    try:
        window.show(ErrorPanel(uuid="e1"))
        assert opened == []
        assert server.has_panels()

        _get(server.url + "bye").read()
        window.show(ErrorPanel(uuid="e1", ready=True))
        assert opened == [server.url]
        window.resolve("e1")
        assert window.server is server
    finally:
        window.close()


class _ExportVenus:
    async def get_camera_metadata(self) -> list[CameraInfo]:
        return [CameraInfo(id="c1", name="LHS"), CameraInfo(id="c2", name="RHS")]

    async def export_camera_stream(self, camera_id: str, start: object, end: object) -> bytes:
        return b"mp4 " + camera_id.encode()


class _RecordingWindow:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, bool, list[str]]] = []

    def show(self, panel: ErrorPanel) -> None:
        self.events.append(("show", panel.uuid, panel.ready, [camera for camera, _ in panel.clips]))

    def resolve(self, uuid: str) -> None:
        self.events.append(("resolve", uuid, False, []))


def _exporter(tmp_path: Path, viewer: bool | None) -> tuple[DeckWatchErrorClipExporter, _RecordingWindow]:
    exporter = DeckWatchErrorClipExporter(_ExportVenus(), viewer=viewer)  # type: ignore[arg-type]
    exporter._enabled = True
    exporter._settings = SimpleNamespace(
        duration_prior_to_error_s=0.0, duration_after_error_s=-2.0, recording_save_path=str(tmp_path)
    )  # type: ignore[assignment]
    window = _RecordingWindow()
    exporter._window = window  # type: ignore[assignment]
    return exporter, window


def _error(uuid: str = "e1") -> SimpleNamespace:
    return SimpleNamespace(uuid=uuid, code="02/61", title="Z drive", message="not initialized", date=None)


def test_operator_error_shows_exporting_banner_at_once_then_the_clips_then_resolves(tmp_path: Path) -> None:
    async def scenario() -> _RecordingWindow:
        exporter, window = _exporter(tmp_path, None)
        exporter.on_instrument_error(_error())  # type: ignore[arg-type]
        exporter.on_operator_involved("e1")
        assert window.events == [("show", "e1", False, [])]
        await exporter.drain()
        exporter.on_error_resolved("e1")
        return window

    window = asyncio.run(scenario())

    assert window.events == [
        ("show", "e1", False, []),
        ("show", "e1", True, ["LHS", "RHS"]),
        ("resolve", "e1", False, []),
    ]


def test_error_that_is_not_put_to_an_operator_stays_out_of_the_window(tmp_path: Path) -> None:
    async def scenario() -> _RecordingWindow:
        exporter, window = _exporter(tmp_path, None)
        exporter.on_instrument_error(_error())  # type: ignore[arg-type]
        await exporter.drain()
        return window

    assert asyncio.run(scenario()).events == []


def test_error_resolved_before_its_clips_exist_never_shows_them(tmp_path: Path) -> None:
    async def scenario() -> _RecordingWindow:
        exporter, window = _exporter(tmp_path, None)
        exporter.on_instrument_error(_error())  # type: ignore[arg-type]
        exporter.on_operator_involved("e1")
        exporter.on_error_resolved("e1")
        await exporter.drain()
        return window

    assert asyncio.run(scenario()).events == [("show", "e1", False, []), ("resolve", "e1", False, [])]


def test_camera_feeds_lists_streams_and_stills() -> None:
    class _Venus:
        async def get_camera_live_stream(self, camera_id: str) -> SimpleNamespace:
            return SimpleNamespace(live_stream_url="https://cam/embed", protocol=1)

    feeds = CameraFeeds(_Venus(), lambda: [CameraInfo(id="c1", name="LHS")], lambda coro: asyncio.run(coro))

    assert [(f.name, f.camera_id, f.embed_url) for f in feeds.streams()] == [("LHS", "c1", "https://cam/embed")]
