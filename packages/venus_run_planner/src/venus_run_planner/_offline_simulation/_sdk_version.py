"""Runtime check that the installed ``hamilton-venus-sdk`` is new enough for the offline seam.

Real SDK releases use calendar versions (``YYYYMMDD.N``), so a version whose first component is 0 never was a
release. Such versions are placeholders (for example setuptools-scm without git tags) and count as unknown.
"""

from __future__ import annotations

import functools
import importlib.metadata
import re
import warnings

MINIMUM_SDK_VERSION = "20261201.1"

_DISTRIBUTION = "hamilton-venus-sdk"
_VERSION_PATTERN = re.compile(
    r"(?P<release>\d+(?:\.\d+)*)(?P<pre>[._-]?(?:a|b|c|rc|alpha|beta|pre|preview|dev)[._-]?\d*)?"
    r"(?:[._-]?post[._-]?\d*)?(?:\+.*)?",
    re.IGNORECASE,
)


class SdkVersionWarning(UserWarning):
    """The installed ``hamilton-venus-sdk`` is older than the minimum this planner supports."""


@functools.cache
def installed_sdk_version() -> str | None:
    """Returns the installed SDK version, or ``None`` when package metadata is missing.

    The metadata is read once per process.
    """
    try:
        return importlib.metadata.version(_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def _sort_key(version: str) -> tuple[tuple[int, ...], int] | None:
    match = _VERSION_PATTERN.fullmatch(version.strip())
    if match is None:
        return None
    release = tuple(int(part) for part in match["release"].split("."))
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    return release, 0 if match["pre"] else 1


_parsed_minimum = _sort_key(MINIMUM_SDK_VERSION)
if _parsed_minimum is None:
    raise ValueError(f"MINIMUM_SDK_VERSION {MINIMUM_SDK_VERSION!r} is not a valid version")
_MINIMUM_KEY = _parsed_minimum


def is_known_older(installed: str | None) -> bool:
    """Returns whether *installed* is a real release known to be below the minimum.

    Missing metadata, unparseable versions and placeholders are unknown, not older. A first component of 0
    (``0.0.0`` from setuptools-scm without git tags) marks a placeholder: real SDK releases are calendar
    versions, so a 0.x release never existed.
    """
    if installed is None:
        return False
    key = _sort_key(installed)
    if key is None or key[0][0] == 0:
        return False
    return key < _MINIMUM_KEY


def describe_sdk_versions() -> str:
    """Returns the installed and minimum supported SDK versions for error messages."""
    return f"installed {_DISTRIBUTION} {installed_sdk_version() or 'unknown'}, minimum supported {MINIMUM_SDK_VERSION}"


def warn_if_sdk_outdated() -> None:
    """Warns with :class:`SdkVersionWarning` when the installed SDK is known to be too old.

    Repeats are left to the warnings filters, which by default show it once per call site.
    """
    installed = installed_sdk_version()
    if not is_known_older(installed):
        return
    warnings.warn(
        f"{_DISTRIBUTION} {installed} is older than the minimum version {MINIMUM_SDK_VERSION} supported by "
        f"venus_run_planner. Upgrade it with: pip install --upgrade {_DISTRIBUTION}",
        SdkVersionWarning,
        stacklevel=3,
    )
