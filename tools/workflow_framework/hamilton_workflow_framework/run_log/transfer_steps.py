"""``sample_step`` records: everything one aspirate or dispense command did, for the
Sample Tracking transfer popup.

Pure helpers shared by the Script Manager's live tracking (``script_runner.py``) and the
rebuild from a finished run log (``samples.py``), so both produce the same shape::

    {"step_id", "operation": "aspirate"|"dispense", "timestamp", "success", "error",
     "labware": {name: {"rows", "cols", "labware_class", "numeric_addressing", "pattern", "barcode"}},
     "positions": [{"channel", "labware", "well", "volume_requested", "volume", "liquid_level_mm",
                    "liquid_volume_ul", "barcode", "liquid_class", "settings"}],
     "definitions": {liquid class name: definition}}

A dispense command names no liquid class (the tip keeps the one it aspirated with), so a
dispense step's ``liquid_class`` and ``definitions`` are those of its source aspirate.
"""

from __future__ import annotations

import re
from typing import Any

# Command parameters that say what and where, not how: they are not "settings".
_NOT_SETTINGS = {
    "channels", "positions", "volumes", "volume", "liquidClass", "liquid_class",
    "labwareName", "labwareId", "labware_name", "labware_id", "mphSelection", "mphPattern",
}
# Wire names whose capitals don't split cleanly.
_WIRE_NAMES = {"capacitiveLLD": "capacitive_lld", "pressureLLD": "pressure_lld", "maxLLdDifference": "max_lld_difference"}
# Large calibration blobs the popup never shows; they would bloat every run log.
_DEFINITION_DROPPED = {"_internal"}
_PROPERTIES_DROPPED = {"tadmBands", "whiPipJson"}


def per_channel(value: Any, index: int) -> Any:
    """A setting may be one value for every channel or a list aligned with the channels."""
    if isinstance(value, (list, tuple)):
        return value[index] if 0 <= index < len(value) else None
    return value


def setting_name(key: str) -> str:
    return _WIRE_NAMES.get(key) or re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()


def settings_for(values: dict[str, Any], index: int) -> dict[str, Any]:
    """The settings of the channel at *index*: snake_case names, per-channel lists resolved."""
    return {
        setting_name(key): per_channel(value, index)
        for key, value in values.items()
        if key not in _NOT_SETTINGS and value is not None
    }


def lld_on(settings: dict[str, Any]) -> bool:
    """Whether capacitive or pressure liquid level detection was on."""
    for key in ("capacitive_lld", "pressure_lld"):
        value = settings.get(key)
        try:
            if int(getattr(value, "value", value) or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def trim_definition(definition: dict[str, Any]) -> dict[str, Any]:
    trimmed = {k: v for k, v in definition.items() if k not in _DEFINITION_DROPPED}
    properties = trimmed.get("pipettingProperties")
    if isinstance(properties, dict):
        trimmed["pipettingProperties"] = {k: v for k, v in properties.items() if k not in _PROPERTIES_DROPPED}
    return trimmed


def definitions_of(return_parameters: Any) -> dict[str, dict[str, Any]]:
    """Liquid class name -> trimmed definition, from an aspirate's return parameters (a dict or
    the SDK's model): ``definitions`` (channels), ``definition`` (MPH heads, or per channel)."""

    def read(source: Any, key: str) -> Any:
        if isinstance(source, dict):
            return source.get(key)
        return getattr(source, key, None)

    found: list[Any] = []
    for key in ("definitions", "definition"):
        value = read(return_parameters, key)
        found.extend(value if isinstance(value, list) else [value])
    channels = read(return_parameters, "channels")
    if isinstance(channels, list):
        found.extend(read(channel, "definition") for channel in channels)
    return {
        str(d["id"]): trim_definition(d)
        for d in found
        if isinstance(d, dict) and d.get("id")
    }


def find_definition(definitions: dict[str, Any], name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    wanted = name.casefold()
    return next((d for key, d in definitions.items() if key.casefold() == wanted), None)


def new_step(step_id: str, operation: str, *, timestamp: str | None, success: bool, error: str | None) -> dict[str, Any]:
    return {
        "step_id": step_id, "operation": operation, "timestamp": timestamp, "success": success, "error": error,
        "labware": {}, "positions": [], "definitions": {},
    }


def position_entry(
    *, channel: Any, labware: str, well: str, volume_requested: Any, volume: Any, settings: dict[str, Any],
    liquid_class: str | None = None, liquid_level_mm: Any = None, liquid_volume_ul: Any = None, barcode: str | None = None,
) -> dict[str, Any]:
    """One channel (or one well of a head) of a step. The detected level and volume are kept
    only when LLD was on -- without it VENUS reports placeholders."""
    detected = lld_on(settings)
    return {
        "channel": channel,
        "labware": labware,
        "well": well,
        "volume_requested": volume_requested,
        "volume": volume,
        "liquid_level_mm": liquid_level_mm if detected else None,
        "liquid_volume_ul": liquid_volume_ul if detected else None,
        "barcode": barcode,
        "liquid_class": liquid_class,
        "settings": settings,
    }
