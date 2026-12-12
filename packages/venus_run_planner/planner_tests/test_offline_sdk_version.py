"""Tests for the runtime check that the installed hamilton-venus-sdk is new enough for the offline seam."""

from __future__ import annotations

import importlib.metadata
import warnings
from collections.abc import Iterator

import pytest

from venus_run_planner import OfflineSeamError, OfflineVenus, SdkVersionWarning
from venus_run_planner._offline_simulation import _sdk_version, _seam
from venus_run_planner._offline_simulation._seam import SEAM_TARGETS, SeamTarget


@pytest.fixture(autouse=True)
def _fresh_version_cache() -> Iterator[None]:
    _sdk_version.installed_sdk_version.cache_clear()
    yield
    _sdk_version.installed_sdk_version.cache_clear()


def _install(monkeypatch: pytest.MonkeyPatch, version: str | None) -> None:
    def metadata_version(name: str) -> str:
        if version is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return version

    monkeypatch.setattr(importlib.metadata, "version", metadata_version)


def _enter_and_collect(*, instances: int = 1) -> list[warnings.WarningMessage]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for _ in range(instances):
            with OfflineVenus():
                pass
    return [warning for warning in caught if issubclass(warning.category, SdkVersionWarning)]


def test_older_version_warns_at_the_users_with_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, "20261130.9")

    caught = _enter_and_collect()

    assert len(caught) == 1
    message = str(caught[0].message)
    assert "20261130.9" in message
    assert _sdk_version.MINIMUM_SDK_VERSION in message
    assert "pip install --upgrade hamilton-venus-sdk" in message
    assert issubclass(SdkVersionWarning, UserWarning)
    assert caught[0].filename == __file__


def test_suppressed_first_enter_does_not_silence_later_enter(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, "20261130.9")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with OfflineVenus():
            pass

    assert len(_enter_and_collect()) == 1


def test_error_filter_on_first_enter_does_not_silence_later_enter(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, "20261130.9")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(SdkVersionWarning), OfflineVenus():
            pass

    assert len(_enter_and_collect()) == 1


def test_version_lookup_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def version(name: str) -> str:
        calls.append(name)
        return "20261201.7"

    monkeypatch.setattr(importlib.metadata, "version", version)

    assert _sdk_version.installed_sdk_version() == "20261201.7"
    assert _sdk_version.installed_sdk_version() == "20261201.7"
    assert len(calls) == 1


@pytest.mark.parametrize("version", ["20261201.1", "20261201.1.0", "20261201.2", "20270101.1", "20261201.1.post1"])
def test_equal_or_newer_version_is_silent(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    _install(monkeypatch, version)

    assert _enter_and_collect() == []


@pytest.mark.parametrize(
    ("version", "older"),
    [
        ("20261201.1.dev3", True),
        ("20261201.1rc1", True),
        ("20261201.1a2", True),
        ("20261201.1", False),
        ("20261201.2.dev1", False),
        ("20261201", True),
        ("20261201.1+local", False),
    ],
)
def test_pre_release_ordering(version: str, older: bool) -> None:
    assert _sdk_version.is_known_older(version) is older


@pytest.mark.parametrize("version", [None, "0.0.0", "0.0.0.dev0", "0.1.dev12", "not-a-version", ""])
def test_unknown_version_does_not_warn(monkeypatch: pytest.MonkeyPatch, version: str | None) -> None:
    _install(monkeypatch, version)

    assert _enter_and_collect() == []


def test_missing_package_metadata_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)

    assert _sdk_version.installed_sdk_version() is None
    assert _enter_and_collect() == []


def test_installed_version_reads_package_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "20261201.7")

    assert _sdk_version.installed_sdk_version() == "20261201.7"


@pytest.mark.parametrize(("version", "shown"), [("20261130.1", "20261130.1"), (None, "unknown")])
def test_seam_error_names_installed_and_minimum_version(
    monkeypatch: pytest.MonkeyPatch, version: str | None, shown: str
) -> None:
    _install(monkeypatch, version)
    missing = SeamTarget(
        SEAM_TARGETS[0].module, SEAM_TARGETS[0].owner, "_no_such_method", "(self)", SEAM_TARGETS[0].replacement
    )
    changed = SeamTarget(
        SEAM_TARGETS[0].module,
        SEAM_TARGETS[0].owner,
        SEAM_TARGETS[0].attribute,
        "(self, something_else)",
        SEAM_TARGETS[0].replacement,
    )

    for target in (missing, changed):
        monkeypatch.setattr(_seam, "SEAM_TARGETS", (target,))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with pytest.raises(OfflineSeamError) as caught, OfflineVenus():
                pass
        text = str(caught.value)
        assert text.startswith(f"OfflineVenus patch target {target.name}")
        assert f"installed hamilton-venus-sdk {shown}" in text
        assert f"minimum supported {_sdk_version.MINIMUM_SDK_VERSION}" in text
