from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest

from hamilton_venus.setup_tools import assets, cli, tools


def _tools_dir(tmp_path: Path, wheels: tuple[str, ...] = ("a-0.1.0-py3-none-any.whl",)) -> Path:
    root = tmp_path / "tools"
    (root / tools.WHEELS_DIR).mkdir(parents=True)
    for name in wheels:
        (root / tools.WHEELS_DIR / name).write_bytes(b"")
    return root


def _cache_tools(cache: Path, tag: str) -> Path:
    (cache / tag / assets.TOOLS).mkdir(parents=True)
    (cache / tag / f"{assets.TOOLS}.download-complete").write_text(tag, encoding="utf-8")
    return cache / tag / assets.TOOLS


def test_install_tools_flag_is_off_by_default() -> None:
    assert cli.parse_args([]).install_tools is False
    assert cli.parse_args(["--install-tools"]).install_tools is True


def test_tools_is_optional_asset() -> None:
    assert assets.TOOLS not in assets.ASSET_NAMES
    assert assets.TOOLS in assets.OPTIONAL_ASSET_NAMES


def test_find_cached_tools_dev_build_ignores_required_assets(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    _cache_tools(cache, "v1.2.0")

    assert assets.find_cached_asset(assets.TOOLS, version="1.3.0.dev1", cache_dir=cache) == (
        cache / "v1.2.0" / assets.TOOLS
    )


@pytest.mark.parametrize("offline", [False, True])
def test_pip_install_command_uses_bundled_wheels(tmp_path: Path, offline: bool) -> None:
    root = _tools_dir(tmp_path, ("b-0.1.0-py3-none-any.whl", "a-0.1.0-py3-none-any.whl"))

    cmd = tools.pip_install_command(root, tools.bundled_wheels(root), offline=offline)

    assert cmd[:4] == [sys.executable, "-m", "pip", "install"]
    assert cmd[cmd.index("--find-links") + 1] == str(root / tools.WHEELS_DIR)
    assert ("--no-index" in cmd) is offline
    assert [Path(c).name for c in cmd if c.endswith(".whl")] == [
        "a-0.1.0-py3-none-any.whl",
        "b-0.1.0-py3-none-any.whl",
    ]


def test_install_tools_runs_pip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tools_dir(tmp_path)
    calls: list[list[str]] = []

    def _run(cmd: list[str], check: bool) -> subprocess.CompletedProcess[bytes]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(tools.subprocess, "run", _run)

    assert tools.install_tools(root) == 0
    assert len(calls) == 1


def test_install_tools_reports_pip_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tools_dir(tmp_path)
    monkeypatch.setattr(tools.subprocess, "run", lambda cmd, check: subprocess.CompletedProcess(cmd, 3))

    assert tools.install_tools(root) == 3


def test_install_tools_dry_run_does_not_run_pip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tools_dir(tmp_path)
    monkeypatch.setattr(tools.subprocess, "run", lambda *_a, **_k: pytest.fail("should not run pip"))

    assert tools.install_tools(root, dry_run=True) == 0


def test_install_tools_without_wheels_fails(tmp_path: Path) -> None:
    assert tools.install_tools(_tools_dir(tmp_path, ())) == 1


def _tools_args(*, offline: bool) -> argparse.Namespace:
    return argparse.Namespace(offline=offline, assets_version="1.2.0")


def test_resolve_tools_asset_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    downloaded = tmp_path / "tools"
    names: list[str] = []

    def _ensure(name: str, version: str | None = None) -> Path:
        names.append(name)
        return downloaded

    monkeypatch.setattr(cli.assets, "ensure_asset", _ensure)

    assert cli._resolve_tools_asset(_tools_args(offline=False)) == downloaded
    assert names == [assets.TOOLS]


def test_resolve_tools_asset_offline_uses_cache_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "cache"
    cached = _cache_tools(cache, "v1.2.0")
    monkeypatch.setattr(assets, "default_cache_dir", lambda: cache)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda *_a, **_k: pytest.fail("should not download"))

    assert cli._resolve_tools_asset(_tools_args(offline=True)) == cached
    assert cli._resolve_tools_asset(argparse.Namespace(offline=True, assets_version="1.3.0")) is None


def test_resolve_tools_asset_reports_download_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*_a: object, **_k: object) -> Path:
        raise assets.AssetDownloadError("no network")

    monkeypatch.setattr(cli.assets, "ensure_asset", _fail)

    assert cli._resolve_tools_asset(_tools_args(offline=False)) is None


def test_resolve_tools_asset_reports_release_without_tools(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _missing(*_a: object, **_k: object) -> Path:
        raise assets.AssetNotFoundError("release v1.2.0 has no tools.zip")

    monkeypatch.setattr(cli.assets, "ensure_asset", _missing)

    assert cli._resolve_tools_asset(_tools_args(offline=False)) is None
    assert "This release has no tools asset" in caplog.text


def test_download_404_is_asset_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _urlopen(*_a: object, **_k: object) -> object:
        raise assets.urllib.error.HTTPError("https://x/tools.zip", 404, "Not Found", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(assets.urllib.request, "urlopen", _urlopen)

    with pytest.raises(assets.AssetNotFoundError):
        assets._download("https://x/tools.zip", tmp_path / "tools.zip", timeout=1)


def test_find_cached_tools_dev_build_prefers_release_of_required_assets(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    _cache_tools(cache, "v1.3.0")
    _cache_tools(cache, "v1.2.0")
    for name in assets.ASSET_NAMES:
        (cache / "v1.2.0" / name).mkdir()
        (cache / "v1.2.0" / f"{name}.download-complete").write_text("v1.2.0", encoding="utf-8")

    assert assets.find_cached_asset(assets.TOOLS, version="1.4.0.dev1", cache_dir=cache) == (
        cache / "v1.2.0" / assets.TOOLS
    )


def _main_with_tools(
    monkeypatch: pytest.MonkeyPatch, calls: list[str], tools_dir: Path | None, **overrides: object
) -> int:
    from tests.unit.setup_tools.test_cli import _args

    args = _args(install_tools=True, **overrides)
    monkeypatch.setattr(cli, "parse_args", lambda _argv=None: args)
    monkeypatch.setattr(cli, "_resolve_assets", lambda *_a, **_k: 0)
    monkeypatch.setattr(cli, "warn_if_outdated", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "_resolve_tools_asset", lambda _args: calls.append("resolve") or tools_dir)
    monkeypatch.setattr(cli.prerequisites, "main", lambda _argv=None: calls.append("prereqs") or 0)
    monkeypatch.setattr(cli.structure, "main", lambda _argv=None: calls.append("structure") or 0)
    monkeypatch.setattr(cli.generate_catalog, "main", lambda _argv=None: calls.append("catalog") or 0)
    monkeypatch.setattr(cli.tools, "install_tools", lambda *_a, **_k: calls.append("tools") or 0)
    return cli.main([])


def test_main_installs_tools_after_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    assert _main_with_tools(monkeypatch, calls, tmp_path / "tools") == 0
    assert calls[0] == "resolve"
    assert calls[-2:] == ["catalog", "tools"]


def test_main_returns_2_when_tools_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    assert _main_with_tools(monkeypatch, calls, None) == 2
    assert calls == ["resolve"]


def test_main_does_not_download_tools_when_user_declines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(cli, "confirm", lambda *_a, **_k: False)

    assert _main_with_tools(monkeypatch, calls, tmp_path / "tools", prompt=True) == 1
    assert calls == []
