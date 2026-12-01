"""Read the DeckWatch settings from VENUS's ``HxServices.cfg``.

The VENUS Configuration Editor stores the DeckWatch settings as the
``HxServicesDeckWatch`` data definition of ``<Config>\\HxServices.cfg``; the
VENUS WebAPI reads them once at startup. VENUS writes ``.cfg`` files in one of
two formats (both observed for this file):

Text
    CRLF-terminated text, one ``DataDef,<name>,<version>,<instance>,`` header
    per entry, followed by ``{``, one ``Key, "value",`` line per setting (the
    last without the trailing comma) and ``};``. Values are quoted strings with
    backslashes escaped (``"C:\\\\_Deckwatch"``).
Binary
    ``uint16`` format version, ``uint16``, ``uint32`` entry count; then per
    entry a string ``"<name>,<instance>"``, ``uint16`` version, ``uint32``
    setting count and that many key / value string pairs. Strings are
    MFC ``CArchive`` strings: a length byte, or ``0xFF`` + ``uint16`` length,
    or ``0xFF`` + ``0xFFFF`` + ``uint32`` length, then the bytes. All integers
    are little-endian.

Both end with a ``* $$author=...$$checksum=...$$`` line, which is ignored here.
Only reading is supported -- writing would have to keep that checksum valid.
The recording-software password (``RecordingSoftwarePassword``) is skipped and
never held in memory.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import logging
import re
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hamilton_venus.models import DeckWatchRecordingMode, DeckWatchSettings

_logger = logging.getLogger(__name__)

#: Fallback VENUS ``Config`` directory (standard install location), used only
#: when VENUS's ``system/paths`` endpoint does not report one.
DEFAULT_CONFIG_DIR = r"C:\Program Files (x86)\Hamilton\Config"
HXSERVICES_CFG_NAME = "HxServices.cfg"

_DATA_DEF_NAME = "HxServicesDeckWatch"
_ENTRY_LINE = re.compile(r'^\s*(\w+)\s*,\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')
_ESCAPE = re.compile(r"\\(.)")

# cfg key -> (DeckWatchSettings field, converter)
_FIELDS: dict[str, tuple[str, Callable[[str], Any]]] = {
    "DurationAfterErrorToCapture": ("duration_after_error_s", float),
    "DurationPriorToErrorToCapture": ("duration_prior_to_error_s", float),
    "LiveStreamProxyAddress": ("live_stream_proxy_address", str),
    "LiveStreamProxyApiPort": ("live_stream_proxy_api_port", int),
    "ManageLiveStreamProxy": ("manage_live_stream_proxy", lambda v: v.strip() == "1"),
    "ProxyLiveStream": ("proxy_live_stream", lambda v: v.strip() == "1"),
    "RecordingMode": ("recording_mode", lambda v: DeckWatchRecordingMode(int(v))),
    "RecordingSavePath": ("recording_save_path", str),
    "RecordingSoftwareAddress": ("recording_software_address", str),
    "RecordingSoftwareUserName": ("recording_software_user_name", str),
    "VideoFormat": ("video_format", int),
    "VideoQuality": ("video_quality", int),
}


def hxservices_cfg_path(config_dir: str | None) -> Path:
    """``<config_dir>\\HxServices.cfg``, using :data:`DEFAULT_CONFIG_DIR` when *config_dir* is empty."""
    return Path(config_dir or DEFAULT_CONFIG_DIR) / HXSERVICES_CFG_NAME


def _settings_from_raw(raw_values: dict[str, str]) -> DeckWatchSettings:
    values: dict[str, Any] = {}
    for key, raw in raw_values.items():
        if key not in _FIELDS:
            continue
        field, convert = _FIELDS[key]
        try:
            values[field] = convert(raw)
        except ValueError:
            _logger.warning("HxServices.cfg: ignoring %s=%r (unexpected value)", key, raw)
    return DeckWatchSettings(**values)


def parse_deckwatch_settings(text: str) -> DeckWatchSettings | None:
    """Parse the ``HxServicesDeckWatch`` entry out of text-format ``HxServices.cfg`` *text*.

    Returns ``None`` when the file has no such entry (DeckWatch never
    configured). A setting with an unreadable value keeps its default and is
    logged.
    """
    raw_values: dict[str, str] = {}
    in_entry = False
    for line in text.splitlines():
        stripped = line.strip()
        if not in_entry:
            if stripped.startswith(f"DataDef,{_DATA_DEF_NAME},"):
                in_entry = True
            continue
        if stripped.startswith("};"):
            break
        match = _ENTRY_LINE.match(line)
        if match is not None and match.group(1) in _FIELDS:
            raw_values[match.group(1)] = _ESCAPE.sub(r"\1", match.group(2))
    if not in_entry:
        return None
    return _settings_from_raw(raw_values)


class _BinaryReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.pos = 0

    def _unpack(self, fmt: str) -> int:
        (value,) = struct.unpack_from(fmt, self._data, self.pos)
        self.pos += struct.calcsize(fmt)
        return int(value)

    def u16(self) -> int:
        return self._unpack("<H")

    def u32(self) -> int:
        return self._unpack("<I")

    def string(self) -> str:
        length = self._unpack("<B")
        if length == 0xFF:
            length = self.u16()
            if length == 0xFFFF:
                length = self.u32()
        end = self.pos + length
        if end > len(self._data):
            raise ValueError("string runs past the end of the file")
        raw = self._data[self.pos : end]
        self.pos = end
        return raw.decode("cp1252", errors="replace")


def parse_deckwatch_settings_binary(data: bytes) -> DeckWatchSettings | None:
    """Parse the ``HxServicesDeckWatch`` entry out of binary-format ``HxServices.cfg`` *data*.

    Returns ``None`` when the file has no such entry. Raises :class:`ValueError`
    when the data is not a well-formed binary ``.cfg``.
    """
    reader = _BinaryReader(data)
    try:
        reader.u16()  # format version
        reader.u16()
        entry_count = reader.u32()
        for _ in range(entry_count):
            name = reader.string()
            reader.u16()  # entry version
            setting_count = reader.u32()
            is_deckwatch = name.split(",", 1)[0] == _DATA_DEF_NAME
            raw_values: dict[str, str] = {}
            for _ in range(setting_count):
                key = reader.string()
                value = reader.string()
                if is_deckwatch and key in _FIELDS:
                    raw_values[key] = value
            if is_deckwatch:
                return _settings_from_raw(raw_values)
    except struct.error as exc:
        raise ValueError(f"truncated binary .cfg: {exc}") from exc
    return None


def _is_binary_cfg(data: bytes) -> bool:
    head = data.lstrip()[:16]
    return not (head.startswith(b"DataDef") or head.startswith(b"*") or head.startswith(b"\xef\xbb\xbf"))


def load_deckwatch_settings(path: Path) -> DeckWatchSettings | None:
    """Read and parse *path* (text or binary format).

    Returns ``None`` when the file is missing, unreadable, or has no DeckWatch entry.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        _logger.info("DeckWatch settings: %s not found", path)
        return None
    except OSError as exc:
        _logger.warning("DeckWatch settings: cannot read %s: %s", path, exc)
        return None
    if _is_binary_cfg(data):
        try:
            return parse_deckwatch_settings_binary(data)
        except ValueError as exc:
            _logger.warning("DeckWatch settings: %s is not a readable binary .cfg: %s", path, exc)
            return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return parse_deckwatch_settings(text)
