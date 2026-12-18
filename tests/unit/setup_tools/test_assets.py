from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

import pytest

from hamilton_venus.setup_tools import assets, cli


@pytest.fixture(autouse=True)
def _reset_latest_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assets, "_latest_tag_cache", None)
    for env in (assets.REPO_ENV, assets.TOKEN_ENV):
        monkeypatch.delenv(env, raising=False)


def _make_zip(path: Path, files: dict[str, bytes]) -> bytes:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path.read_bytes()


def _fake_downloads(
    monkeypatch: pytest.MonkeyPatch, zip_bytes: bytes, sha: str | None = None, sha_text: str | None = None
) -> list[str]:
    urls: list[str] = []

    def _download(url: str, dest: Path, *, timeout: float) -> Path:
        urls.append(url)
        if url.endswith(".sha256"):
            text = sha_text if sha_text is not None else f"{sha or hashlib.sha256(zip_bytes).hexdigest()}  file.zip\n"
            dest.write_text(text, encoding="utf-8")
        else:
            dest.write_bytes(zip_bytes)
        return dest

    monkeypatch.setattr(assets, "_download", _download)
    return urls


@pytest.mark.parametrize(
    ("version", "tag"),
    [
        ("1.2.0", "v1.2.0"),
        ("v1.2.0", "v1.2.0"),
        ("1.2.0rc1", "v1.2.0rc1"),
        ("1.2.0.post1", "v1.2.0.post1"),
        ("1.2.1.dev3", "latest"),
    ],
)
def test_release_tag(version: str, tag: str) -> None:
    assert assets.release_tag(version) == tag


def test_asset_url() -> None:
    assert assets.asset_url("prerequisites", "v1.2.0").endswith("/releases/download/v1.2.0/prerequisites.zip")


def test_repo_override_changes_url_and_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    public_cache = assets.default_cache_dir()
    monkeypatch.setenv(assets.REPO_ENV, "HamiltonSDKs/hamilton-venus-sdk-test")
    assert "github.com/HamiltonSDKs/hamilton-venus-sdk-test/" in assets.asset_url("prerequisites", "v1.2.0")
    assert assets.default_cache_dir() == public_cache / "HamiltonSDKs_hamilton-venus-sdk-test"


def test_request_adds_token_without_forwarding_on_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not assets._request("https://example.com", "*/*").has_header("Authorization")
    monkeypatch.setenv(assets.TOKEN_ENV, "secret")
    request = assets._request("https://example.com", "*/*")
    assert request.unredirected_hdrs["Authorization"] == "Bearer secret"
    assert "Authorization" not in request.headers


def test_generic_github_tokens_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "unrelated")
    monkeypatch.setenv("GH_TOKEN", "unrelated")
    assert assets.github_token() is None
    assert not assets._request("https://example.com", "*/*").has_header("Authorization")


def test_token_downloads_use_api_asset_urls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.txt": b"a"})
    monkeypatch.setenv(assets.TOKEN_ENV, "secret")
    api = {"prerequisites.zip": "https://api/1", "prerequisites.zip.sha256": "https://api/2"}
    monkeypatch.setattr(assets, "_api_asset_urls", lambda tag, timeout: api)
    sha = hashlib.sha256(zip_bytes).hexdigest()

    def _download(url: str, dest: Path, *, timeout: float) -> Path:
        if url == "https://api/2":
            dest.write_text(sha, encoding="utf-8")
        else:
            assert url == "https://api/1"
            dest.write_bytes(zip_bytes)
        return dest

    monkeypatch.setattr(assets, "_download", _download)
    dest = assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=tmp_path / "cache")
    assert (dest / "a.txt").read_bytes() == b"a"


def test_token_download_reports_missing_release_assets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(assets.TOKEN_ENV, "secret")
    monkeypatch.setattr(assets, "_api_asset_urls", lambda tag, timeout: {})
    with pytest.raises(assets.AssetDownloadError, match=r"has no prerequisites\.zip"):
        assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=tmp_path)


def test_ensure_asset_dev_build_caches_under_real_latest_tag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.exe": b"x"})
    urls = _fake_downloads(monkeypatch, zip_bytes)
    monkeypatch.setattr(assets, "latest_release_tag", lambda: "v1.3.0")

    path = assets.ensure_asset("prerequisites", version="1.3.1.dev2", cache_dir=tmp_path / "cache")

    assert path == tmp_path / "cache" / "v1.3.0" / "prerequisites"
    assert urls[0].endswith("/releases/download/v1.3.0/prerequisites.zip")


def test_dev_build_looks_up_latest_tag_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.exe": b"x"})
    _fake_downloads(monkeypatch, zip_bytes)
    lookups: list[int] = []
    monkeypatch.setattr(assets, "latest_release_tag", lambda: lookups.append(1) or "v1.3.0")

    assets.ensure_asset("prerequisites", version="1.3.1.dev2", cache_dir=tmp_path / "cache")
    assets.ensure_asset("sdk_method_structure", version="1.3.1.dev2", cache_dir=tmp_path / "cache")

    assert len(lookups) == 1


def _cache_release(cache: Path, tag: str, names: tuple[str, ...] = assets.ASSET_NAMES) -> None:
    for name in names:
        (cache / tag / name).mkdir(parents=True)
        (cache / tag / f"{name}.download-complete").write_text(tag, encoding="utf-8")


def test_dev_build_offline_uses_highest_fully_cached_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "cache"
    _cache_release(cache, "v1.3.0")
    _cache_release(cache, "v1.10.0rc1")
    _cache_release(cache, "v1.2.0")  # downloaded last, but an older version
    _cache_release(cache, "v1.11.0", ("prerequisites",))  # incomplete: missing sdk_method_structure
    lookups: list[int] = []

    def _offline() -> str:
        lookups.append(1)
        raise assets.AssetDownloadError("no network")

    monkeypatch.setattr(assets, "latest_release_tag", _offline)
    monkeypatch.setattr(assets, "_download", lambda *_a, **_k: pytest.fail("should not download"))

    for name in assets.ASSET_NAMES:
        assert assets.ensure_asset(name, version="1.3.1.dev2", cache_dir=cache) == cache / "v1.10.0rc1" / name
    assert len(lookups) == 1


@pytest.mark.parametrize(
    ("older", "newer"),
    [("v1.2.0", "v1.10.0"), ("v1.2.0rc1", "v1.2.0"), ("v1.2.0a1", "v1.2.0b1"), ("v1.2.0", "v1.2.0.post1")],
)
def test_tag_sort_key_orders_by_version(older: str, newer: str) -> None:
    older_key, newer_key = assets._tag_sort_key(older), assets._tag_sort_key(newer)
    assert older_key is not None and newer_key is not None
    assert older_key < newer_key


def test_dev_build_offline_without_cache_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _offline() -> str:
        raise assets.AssetDownloadError("no network")

    monkeypatch.setattr(assets, "latest_release_tag", _offline)

    with pytest.raises(assets.AssetDownloadError, match="no network"):
        assets.ensure_asset("prerequisites", version="1.3.1.dev2", cache_dir=tmp_path / "cache")


@pytest.mark.parametrize("sha_text", ["", "   \n", "not-a-hash  file.zip"])
def test_ensure_asset_rejects_malformed_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sha_text: str) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.exe": b"x"})
    _fake_downloads(monkeypatch, zip_bytes, sha_text=sha_text)

    with pytest.raises(assets.AssetDownloadError, match="valid SHA-256"):
        assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=tmp_path / "cache")


def test_ensure_asset_rejects_corrupt_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_downloads(monkeypatch, b"not a zip")

    with pytest.raises(assets.AssetDownloadError, match="not a valid zip"):
        assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=tmp_path / "cache")
    assert not (tmp_path / "cache" / "v1.2.0" / "prerequisites").exists()


def test_ensure_asset_downloads_verifies_and_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.exe": b"x", "manifest.json": b"{}"})
    urls = _fake_downloads(monkeypatch, zip_bytes)
    cache = tmp_path / "cache"

    path = assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=cache)

    assert path == cache / "v1.2.0" / "prerequisites"
    assert sorted(p.name for p in path.iterdir()) == ["a.exe", "manifest.json"]
    assert len(urls) == 2

    assert assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=cache) == path
    assert len(urls) == 2


def test_ensure_asset_rejects_hash_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"a.exe": b"x"})
    _fake_downloads(monkeypatch, zip_bytes, sha="0" * 64)

    with pytest.raises(assets.AssetDownloadError, match="hash mismatch"):
        assets.ensure_asset("prerequisites", version="1.2.0", cache_dir=tmp_path / "cache")
    assert not (tmp_path / "cache" / "v1.2.0" / "prerequisites").exists()


def test_ensure_asset_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_bytes = _make_zip(tmp_path / "src.zip", {"../evil.exe": b"x"})
    _fake_downloads(monkeypatch, zip_bytes)

    with pytest.raises(assets.AssetDownloadError, match="escapes"):
        assets.ensure_asset("sdk_method_structure", version="1.2.0", cache_dir=tmp_path / "cache")


def test_ensure_asset_rejects_unknown_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        assets.ensure_asset("other", cache_dir=tmp_path)


def _asset_args(prereqs: Path, *, offline: bool = False) -> argparse.Namespace:
    return argparse.Namespace(
        prereqs=prereqs, structure=prereqs, offline=offline, assets_version="1.2.0", dry_run=False, manifest=None
    )


def test_resolve_assets_downloads_missing_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "prerequisites"
    downloaded = tmp_path / "cache" / "prerequisites"
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: missing)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda name, version=None: downloaded)
    args = _asset_args(missing)

    assert cli._resolve_assets(args, need_prereqs=True, need_structure=False) == 0
    assert args.prereqs == downloaded


@pytest.mark.parametrize("offline", [True, False])
def test_resolve_assets_keeps_explicit_or_offline_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: bool
) -> None:
    missing = tmp_path / "prerequisites"
    default = missing if offline else tmp_path / "default"
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: default)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda *_a, **_k: pytest.fail("should not download"))
    monkeypatch.setattr(cli.assets, "find_cached_asset", lambda *_a, **_k: None)
    args = _asset_args(missing, offline=offline)

    assert cli._resolve_assets(args, need_prereqs=True, need_structure=False) == 0
    assert args.prereqs == missing


def test_resolve_assets_offline_uses_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "prerequisites"
    cache = tmp_path / "cache"
    _cache_release(cache, "v1.2.0")
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: missing)
    monkeypatch.setattr(assets, "default_cache_dir", lambda: cache)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda *_a, **_k: pytest.fail("should not download"))
    args = _asset_args(missing, offline=True)

    assert cli._resolve_assets(args, need_prereqs=True, need_structure=False) == 0
    assert args.prereqs == cache / "v1.2.0" / "prerequisites"


def test_find_cached_asset_dev_build_uses_newest_complete_release(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    _cache_release(cache, "v1.2.0")
    _cache_release(cache, "v1.3.0")

    assert assets.find_cached_asset("prerequisites", version="1.3.1.dev2", cache_dir=cache) == (
        cache / "v1.3.0" / "prerequisites"
    )
    assert assets.find_cached_asset("prerequisites", version="1.4.0", cache_dir=cache) is None


def test_resolve_assets_reads_manifest_from_downloaded_prereqs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "prerequisites"
    downloaded = tmp_path / "cache" / "prerequisites"
    monkeypatch.delenv("HAMILTON_VENUS_PREREQ_MANIFEST", raising=False)
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: missing)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda name, version=None: downloaded)
    args = _asset_args(missing)

    assert cli._resolve_assets(args, need_prereqs=True, need_structure=False) == 0
    assert args.manifest == downloaded / "manifest.json"


def test_resolve_assets_keeps_manifest_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "prerequisites"
    monkeypatch.setenv("HAMILTON_VENUS_PREREQ_MANIFEST", str(tmp_path / "custom.json"))
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: missing)
    monkeypatch.setattr(cli.assets, "ensure_asset", lambda name, version=None: tmp_path / "cache")
    args = _asset_args(missing)

    assert cli._resolve_assets(args, need_prereqs=True, need_structure=False) == 0
    assert args.manifest is None


def test_resolve_assets_reports_download_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "prerequisites"
    monkeypatch.setattr(cli.prerequisites, "default_prereqs_path", lambda: missing)

    def _fail(*_a: object, **_k: object) -> Path:
        raise assets.AssetDownloadError("boom")

    monkeypatch.setattr(cli.assets, "ensure_asset", _fail)

    assert cli._resolve_assets(_asset_args(missing), need_prereqs=True, need_structure=False) == 2
