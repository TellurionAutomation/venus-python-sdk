"""Find the clips VENUS-managed DeckWatch recording writes to disk.

With ``RecordingMode`` on error (0) or entire run (1), VENUS exports clips to
the DeckWatch ``RecordingSavePath`` itself, one file per camera of the
recording-software site, named::

    <method>_<run GUID>_<timestamp>_<camera>.<ext>
    Deckwatch_053e0553739d4345885329be828a572c_2026-11-02-13-08-45_RHS.mp4
    _HSLDeckWatch_VENUSAPI_3db34e22e37a47b39d4fdb7be6397ddf_7-8-2026-11-57-40-AM_N1.mp4

The method name may itself contain underscores, so names are matched on the
32-hex-digit run GUID. The extension is ``.ave`` for ``VideoFormat`` 0 and
``.mp4`` otherwise.

Observed timing (on-error mode, 10 s prior / 10 s after): an error waiting for
recovery at 13:08:33 was followed at 13:08:45 by one trace line per camera
("A video recording of 10 seconds prior to the error can be found at <path>"),
all clips stamped 13:08:45, and the files written one after another from
13:08:47 to 13:08:58 -- fragmented MP4, about 20 s each. So the timestamp is
when VENUS exported the clips, not the error time.

The timestamp format follows the PC's regional settings (both forms above are
real), so it is parsed best-effort. Nothing here depends on it: clips are
matched by run GUID and, while waiting, by being new.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from hamilton_venus.models import DeckWatchClip

_logger = logging.getLogger(__name__)

_CLIP_NAME = re.compile(
    r"^(?P<method>.*)_(?P<guid>[0-9A-Fa-f]{32})_"
    r"(?P<stamp>\d{1,4}(?:-\d{1,4}){5}(?:-(?:AM|PM))?)_"
    r"(?P<camera>.+)$"
)
_STAMP_FORMATS = (
    "%Y-%m-%d-%H-%M-%S",
    "%m-%d-%Y-%I-%M-%S-%p",
    "%d-%m-%Y-%I-%M-%S-%p",
    "%m-%d-%Y-%H-%M-%S",
    "%d-%m-%Y-%H-%M-%S",
)


def _parse_stamp(stamp: str) -> datetime | None:
    for fmt in _STAMP_FORMATS:
        try:
            return datetime.strptime(stamp, fmt)
        except ValueError:
            continue
    return None


def normalize_run_guid(run_guid: str) -> str:
    """``"{3DB34E22-E37A-...}"`` -> ``"3db34e22e37a..."`` (the form used in clip names)."""
    return re.sub(r"[^0-9a-f]", "", run_guid.lower())


def parse_clip_path(path: Path) -> DeckWatchClip | None:
    """Describe *path* if its name follows the VENUS-managed clip convention, else ``None``."""
    match = _CLIP_NAME.match(path.stem)
    if match is None:
        return None
    recorded_at = _parse_stamp(match.group("stamp"))
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return DeckWatchClip(
        path=str(path),
        method_name=match.group("method"),
        run_guid=match.group("guid").lower(),
        recorded_at=recorded_at,
        camera=match.group("camera"),
        size_bytes=size,
    )


def list_run_clips(save_dir: Path, run_guid: str, extension: str) -> list[DeckWatchClip]:
    """Every clip of *run_guid* with *extension* in *save_dir*, oldest first."""
    guid = normalize_run_guid(run_guid)
    clips = []
    try:
        candidates = list(save_dir.glob(f"*_{guid}_*{extension}"))
    except OSError:
        _logger.debug("DeckWatch clips: cannot list %s", save_dir, exc_info=True)
        return []
    for path in candidates:
        clip = parse_clip_path(path)
        if clip is not None and clip.run_guid == guid and path.suffix.lower() == extension.lower():
            clips.append(clip)
    clips.sort(key=lambda c: (c.recorded_at or datetime.min, c.camera))
    return clips


async def wait_for_new_clips(
    save_dir: Path,
    run_guid: str,
    extension: str,
    *,
    known: set[str],
    expected: int | None = None,
    timeout: float = 90.0,
    poll_interval: float = 1.0,
    settle: float = 3.0,
) -> list[DeckWatchClip]:
    """Wait for clips of *run_guid* that are not in *known* (paths) to finish writing.

    A clip counts as finished once its size is non-zero and unchanged for
    *settle* seconds. Returns as soon as *expected* clips are finished, or --
    without *expected* -- once the finished set has not grown for *settle*
    seconds. At *timeout* it returns whatever has finished, possibly nothing.
    """
    deadline = time.monotonic() + timeout
    sizes: dict[str, tuple[int, float]] = {}  # path -> (size, time the size was first seen)
    last_growth = time.monotonic()
    finished: dict[str, DeckWatchClip] = {}
    while True:
        now = time.monotonic()
        for clip in list_run_clips(save_dir, run_guid, extension):
            if clip.path in known:
                continue
            previous = sizes.get(clip.path)
            if previous is None or previous[0] != clip.size_bytes:
                sizes[clip.path] = (clip.size_bytes, now)
                finished.pop(clip.path, None)
                last_growth = now
            elif clip.size_bytes > 0 and now - previous[1] >= settle and clip.path not in finished:
                finished[clip.path] = clip
                last_growth = now
        if expected is not None and len(finished) >= expected:
            break
        if expected is None and finished and len(finished) == len(sizes) and now - last_growth >= settle:
            break
        if now >= deadline:
            if len(finished) < len(sizes) or not finished:
                _logger.info(
                    "DeckWatch clips: %d of %d new clip(s) finished within %.0f s in %s",
                    len(finished),
                    len(sizes),
                    timeout,
                    save_dir,
                )
            break
        await asyncio.sleep(poll_interval)
    return sorted(finished.values(), key=lambda c: (c.recorded_at or datetime.min, c.camera))
