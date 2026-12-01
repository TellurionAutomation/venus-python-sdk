"""Tests for the session-free DeckWatch probe and live view in ``hamilton-deckwatch``."""

from __future__ import annotations

import json

import pytest

from hamilton_venus import deckwatch_setup
from hamilton_venus.models import CameraInfo


class _FakeVenus:
    """Stands in for ``_Venus``: ``run`` returns what the fake client's coroutine would."""

    def __init__(self, *, enabled: bool = True, cameras: list[CameraInfo] | None = None, fail: bool = False) -> None:
        self.closed = False
        self.client = self
        self._enabled, self._cameras, self._fail = enabled, cameras or [], fail

    def get_deckwatch_enabled(self) -> bool:
        if self._fail:
            raise RuntimeError("VENUS is not running")
        return self._enabled

    def get_camera_metadata(self) -> list[CameraInfo]:
        return self._cameras

    def run(self, value: object) -> object:
        return value

    def close(self) -> None:
        self.closed = True


def _status(monkeypatch: pytest.MonkeyPatch, venus: _FakeVenus) -> dict:
    monkeypatch.setattr(deckwatch_setup, "_Venus", lambda config: venus)
    return deckwatch_setup.deckwatch_status(config=object())  # type: ignore[arg-type]


def test_status_is_configured_when_enabled_with_cameras(monkeypatch: pytest.MonkeyPatch) -> None:
    venus = _FakeVenus(cameras=[CameraInfo(id="c1", name="LHS")])

    status = _status(monkeypatch, venus)

    assert status["configured"] is True
    camera = status["cameras"][0]
    assert (camera["id"], camera["name"], camera["selected"]) == ("c1", "LHS", True)
    assert venus.closed


def test_status_is_not_configured_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    status = _status(monkeypatch, _FakeVenus(enabled=False, cameras=[CameraInfo(id="c1", name="LHS")]))

    assert status == {"enabled": False, "cameras": [], "configured": False}


def test_status_is_not_configured_with_no_cameras(monkeypatch: pytest.MonkeyPatch) -> None:
    status = _status(monkeypatch, _FakeVenus(cameras=[]))

    assert status["enabled"] is True
    assert status["configured"] is False


def test_status_never_raises_when_venus_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    venus = _FakeVenus(fail=True)

    assert _status(monkeypatch, venus)["configured"] is False
    assert venus.closed


def test_status_never_raises_when_the_client_cannot_be_created(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(config: object) -> None:
        raise OSError("no event loop")

    monkeypatch.setattr(deckwatch_setup, "_Venus", broken)

    assert deckwatch_setup.deckwatch_status(config=object())["configured"] is False  # type: ignore[arg-type]


def test_status_flag_prints_json(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(
        deckwatch_setup, "deckwatch_status", lambda: {"enabled": True, "cameras": [], "configured": False}
    )

    assert deckwatch_setup.main(["--status"]) == 0

    assert json.loads(capsys.readouterr().out)["enabled"] is True


def test_selected_cameras_falls_back_to_every_camera(monkeypatch: pytest.MonkeyPatch) -> None:
    cameras = [CameraInfo(id="c1", name="LHS"), CameraInfo(id="c2", name="RHS")]
    monkeypatch.setattr(deckwatch_setup, "load_camera_selection", lambda: None)

    assert deckwatch_setup._selected_cameras(_FakeVenus(cameras=cameras)) == cameras  # type: ignore[arg-type]


def test_status_marks_the_selected_cameras(monkeypatch: pytest.MonkeyPatch) -> None:
    cameras = [CameraInfo(id="c1", name="LHS"), CameraInfo(id="c2", name="RHS")]
    monkeypatch.setattr(deckwatch_setup, "_Venus", lambda config: _FakeVenus(cameras=cameras))

    status = deckwatch_setup.deckwatch_status(config=object(), selector=lambda available: available[1:])  # type: ignore[arg-type]

    assert [(c["id"], c["selected"]) for c in status["cameras"]] == [("c1", False), ("c2", True)]


def test_status_keeps_every_camera_when_the_selector_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(available: list[CameraInfo]) -> list[CameraInfo]:
        raise RuntimeError("bad selection")

    monkeypatch.setattr(deckwatch_setup, "_Venus", lambda config: _FakeVenus(cameras=[CameraInfo(id="c1", name="LHS")]))

    status = deckwatch_setup.deckwatch_status(config=object(), selector=broken)  # type: ignore[arg-type]

    assert status["cameras"][0]["selected"] is True


def test_status_says_why_when_venus_cannot_be_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    status = _status(monkeypatch, _FakeVenus(fail=True))

    assert status["configured"] is False
    assert "VENUS is not running" in status["error"]
