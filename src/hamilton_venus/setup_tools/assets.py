"""Download the large setup assets (prerequisite installers, SDK method structure).

The installers and method structure are too large for PyPI, so a pip install does not
include them. Each GitHub Release carries them as ``<name>.zip`` plus ``<name>.zip.sha256``;
this module fetches the release matching the installed SDK version (or the latest release
for dev builds), verifies the hash and caches the extracted folder locally. The hash comes
from the same release, so it detects corrupted or truncated downloads, not tampering.

Public releases need no credentials. To test against a private repository, set
``VENUS_SDK_GITHUB_REPO`` to ``owner/name`` and ``VENUS_SDK_GITHUB_TOKEN`` to a token with
read access; downloads then go through the GitHub API instead of the public URLs. Generic
``GITHUB_TOKEN``/``GH_TOKEN`` are deliberately ignored: they are often set for unrelated repos.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

logger = logging.getLogger("venus_setup")

GITHUB_REPO = "hamilton-software/venus-python-sdk"
REPO_ENV = "VENUS_SDK_GITHUB_REPO"
TOKEN_ENV = "VENUS_SDK_GITHUB_TOKEN"
_USER_AGENT = "hamilton-venus-sdk-setup"
PREREQUISITES = "prerequisites"
SDK_METHOD_STRUCTURE = "sdk_method_structure"
ASSET_NAMES = (PREREQUISITES, SDK_METHOD_STRUCTURE)
# Optional desktop apps and SDK-only Python wheels; only fetched by --install-tools.
TOOLS = "tools"
OPTIONAL_ASSET_NAMES = (TOOLS,)
LATEST = "latest"

_COMPLETE_MARKER = ".download-complete"
_RELEASE_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?(?:\.post\d+)?$")
_CHUNK = 1024 * 1024
_PROGRESS_MIN_BYTES = 8 * _CHUNK
_latest_tag_cache: str | None = None


class AssetDownloadError(Exception):
    """Raised when a setup asset cannot be downloaded, verified or extracted."""


class AssetNotFoundError(AssetDownloadError):
    """Raised when the release exists but does not have the requested asset (e.g. older releases)."""


def installed_version() -> str:
    from hamilton_venus import __version__

    return str(__version__)


def release_tag(version: str) -> str:
    """The GitHub Release tag for *version*: ``v<version>`` for releases, ``latest`` for dev builds."""
    version = version.strip().removeprefix("v")
    return f"v{version}" if _RELEASE_VERSION.match(version) else LATEST


def github_repo() -> str:
    return os.environ.get(REPO_ENV, "").strip() or GITHUB_REPO


def github_token() -> str | None:
    return os.environ.get(TOKEN_ENV, "").strip() or None


def asset_url(name: str, tag: str) -> str:
    return f"https://github.com/{github_repo()}/releases/download/{tag}/{name}.zip"


def _request(url: str, accept: str) -> urllib.request.Request:
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": _USER_AGENT})
    if token := github_token():
        # Unredirected: asset downloads redirect to pre-signed storage URLs that reject extra auth.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def _api_json(path: str, *, timeout: float) -> dict[str, object]:
    url = f"https://api.github.com/repos/{github_repo()}/{path}"
    try:
        with urllib.request.urlopen(_request(url, "application/vnd.github+json"), timeout=timeout) as response:
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise AssetDownloadError(f"could not query {url}: {exc}") from exc
    if not isinstance(data, dict):
        raise AssetDownloadError(f"unexpected response from {url}")
    return data


def latest_release_tag(*, timeout: float = 30) -> str:
    """The tag of the latest (non-pre-release) GitHub Release, so dev builds cache per release."""
    tag = _api_json("releases/latest", timeout=timeout).get("tag_name")
    if not isinstance(tag, str) or not tag:
        raise AssetDownloadError(f"no tag_name in the latest release response for {github_repo()}")
    return tag


def _api_asset_urls(tag: str, *, timeout: float) -> dict[str, str]:
    """Asset name -> API download URL for *tag*; needed for private repositories."""
    assets = _api_json(f"releases/tags/{tag}", timeout=timeout).get("assets")
    if not isinstance(assets, list):
        return {}
    return {
        a["name"]: a["url"]
        for a in assets
        if isinstance(a, dict) and isinstance(a.get("name"), str) and isinstance(a.get("url"), str)
    }


def default_cache_dir() -> Path:
    """``%LOCALAPPDATA%\\Hamilton\\VenusSDK\\assets`` (``~/.cache/...`` off Windows)."""
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".cache"
    cache = root / "Hamilton" / "VenusSDK" / "assets"
    repo = github_repo()
    # Releases from a test repository can reuse tags, so never mix them into the public cache.
    return cache if repo == GITHUB_REPO else cache / repo.replace("/", "_")


def cached_asset_path(name: str, tag: str, cache_dir: Path | None = None) -> Path:
    return (cache_dir or default_cache_dir()) / tag / name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path, *, timeout: float) -> Path:
    request = _request(url, "application/octet-stream")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(dest, "wb") as fh:
            total = int(response.headers.get("Content-Length") or 0)
            show_progress = total >= _PROGRESS_MIN_BYTES
            if show_progress:
                logger.info("  %s: %.1f MB", dest.name, total / _CHUNK)
            done = 0
            next_report = 10
            while chunk := response.read(_CHUNK):
                fh.write(chunk)
                done += len(chunk)
                if show_progress and done * 100 >= total * next_report:
                    logger.info("  %s: %d%% (%.1f / %.1f MB)", dest.name, next_report, done / _CHUNK, total / _CHUNK)
                    next_report += 10
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise AssetNotFoundError(f"{url} was not found (404)") from exc
        raise AssetDownloadError(f"could not download {url}: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AssetDownloadError(f"could not download {url}: {exc}") from exc
    return dest


def _read_expected_sha256(path: Path) -> str:
    parts = path.read_text(encoding="utf-8", errors="replace").split()
    expected = parts[0].lower() if parts else ""
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise AssetDownloadError(f"{path.name} does not contain a valid SHA-256 hash")
    return expected


def _safe_extract(zip_path: Path, dest: Path) -> None:
    dest = dest.resolve()
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                target = (dest / member.filename).resolve()
                if target != dest and not target.is_relative_to(dest):
                    raise AssetDownloadError(f"refusing to extract {member.filename!r}: path escapes {dest}")
            zf.extractall(dest)
    except zipfile.BadZipFile as exc:
        raise AssetDownloadError(f"{zip_path.name} is not a valid zip file: {exc}") from exc


_PRE_RANK = {"a": 0, "b": 1, "rc": 2, None: 3}
_TAG_PARTS = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?(?:\.post(\d+))?$")


def _tag_sort_key(tag: str) -> tuple[int, ...] | None:
    """A version-ordering key for release tags, or None for anything that isn't a release tag."""
    m = _TAG_PARTS.match(tag)
    if m is None:
        return None
    major, minor, patch, pre, pre_n, post = m.groups()
    return (int(major), int(minor), int(patch), _PRE_RANK[pre], int(pre_n or 0), int(post or 0))


def _is_cached(name: str, tag: str, cache_dir: Path) -> bool:
    return (cache_dir / tag / name).is_dir() and (cache_dir / tag / f"{name}{_COMPLETE_MARKER}").is_file()


def _newest_cached_tag(cache_dir: Path, names: tuple[str, ...] = ASSET_NAMES) -> str | None:
    """The highest-version cached release that has every asset in *names*, so they come from one release."""
    if not cache_dir.is_dir():
        return None
    keyed = [
        (key, d.name)
        for d in cache_dir.iterdir()
        if (key := _tag_sort_key(d.name)) is not None and all(_is_cached(n, d.name, cache_dir) for n in names)
    ]
    return max(keyed)[1] if keyed else None


def _resolve_latest_tag(cache_dir: Path) -> str:
    """Resolve the latest release tag once per run; fall back to the cache when GitHub is unreachable."""
    global _latest_tag_cache
    if _latest_tag_cache is None:
        try:
            _latest_tag_cache = latest_release_tag()
        except AssetDownloadError as exc:
            cached = _newest_cached_tag(cache_dir)
            if cached is None:
                raise
            logger.warning("%s -- using the newest fully cached release, %s", exc, cached)
            _latest_tag_cache = cached
            return cached
        logger.info("Dev build: using assets from the latest release, %s", _latest_tag_cache)
    return _latest_tag_cache


def find_cached_asset(name: str, *, version: str | None = None, cache_dir: Path | None = None) -> Path | None:
    """Return the cached folder for asset *name* without touching the network, or None."""
    cache = cache_dir or default_cache_dir()
    tag: str | None = release_tag(version or installed_version())
    if tag == LATEST:
        if name in ASSET_NAMES:
            tag = _newest_cached_tag(cache)
        else:
            # Prefer the release the required assets come from, so optional assets match them.
            tag = _newest_cached_tag(cache, (*ASSET_NAMES, name)) or _newest_cached_tag(cache, (name,))
    if tag is None or not _is_cached(name, tag, cache):
        return None
    return cached_asset_path(name, tag, cache)


def ensure_asset(
    name: str,
    *,
    version: str | None = None,
    cache_dir: Path | None = None,
    timeout: float = 300,
) -> Path:
    """Return a local folder for asset *name*, downloading it from GitHub Releases if not cached."""
    if name not in ASSET_NAMES + OPTIONAL_ASSET_NAMES:
        raise ValueError(f"unknown asset {name!r}; expected one of {ASSET_NAMES + OPTIONAL_ASSET_NAMES}")
    tag = release_tag(version or installed_version())
    if tag == LATEST:
        tag = _resolve_latest_tag(cache_dir or default_cache_dir())
    dest = cached_asset_path(name, tag, cache_dir)
    marker = dest.parent / f"{name}{_COMPLETE_MARKER}"
    if dest.is_dir() and marker.is_file():
        logger.info("Using cached %s (%s) from %s", name, tag, dest)
        return dest

    url = asset_url(name, tag)
    sha_url = f"{url}.sha256"
    if github_token():
        api_urls = _api_asset_urls(tag, timeout=timeout)
        missing = [n for n in (f"{name}.zip", f"{name}.zip.sha256") if n not in api_urls]
        if missing:
            raise AssetNotFoundError(f"release {tag} in {github_repo()} has no {', '.join(missing)}")
        url, sha_url = api_urls[f"{name}.zip"], api_urls[f"{name}.zip.sha256"]
    logger.info("Downloading %s (%s) from %s ...", name, tag, url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        work_dir = Path(work)
        zip_path = _download(url, work_dir / f"{name}.zip", timeout=timeout)
        sha_path = _download(sha_url, work_dir / f"{name}.zip.sha256", timeout=timeout)
        expected = _read_expected_sha256(sha_path)
        actual = _sha256(zip_path)
        if actual != expected:
            raise AssetDownloadError(f"hash mismatch for {name}.zip: expected {expected}, got {actual}")

        extracted = work_dir / name
        _safe_extract(zip_path, extracted)
        marker.unlink(missing_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        extracted.rename(dest)
        marker.write_text(f"{tag}\n{actual}\n", encoding="utf-8")

    logger.info("Cached %s at %s", name, dest)
    return dest
