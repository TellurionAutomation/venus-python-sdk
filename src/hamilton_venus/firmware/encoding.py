"""Parameter encoding, as ``FirmwareTools.hsi`` does it.

A parameter is its two-letter name followed by the value scaled to firmware units and
zero-padded. A trailing ``&`` applies one value to all channels; per-channel values are
space separated, one entry per channel.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def units(value: float, resolution: float, digits: int) -> str:
    """*value* in firmware units of *resolution*, zero-padded to *digits*."""
    scaled = value / resolution
    rounded = math.floor(abs(scaled) + 0.5 + 1e-9)
    if scaled < 0 and rounded:
        raise ValueError(f"negative firmware value: {value}")
    text = str(rounded).rjust(digits, "0")
    if len(text) > digits:
        raise ValueError(f"{value} does not fit the {digits}-digit firmware field (resolution {resolution})")
    return text


def single(name: str, value: float, resolution: float, digits: int) -> str:
    """One value without the all-channel marker."""
    return name + units(value, resolution, digits)


def all_channels(name: str, value: float, resolution: float, digits: int) -> str:
    """One value applied to every channel."""
    return name + units(value, resolution, digits) + "&"


def per_channel(name: str, values: Sequence[float], resolution: float, digits: int) -> str:
    """One value per channel."""
    return name + " ".join(units(value, resolution, digits) for value in values)


def pattern(name: str, used: Sequence[int]) -> str:
    """The 1/0 channel pattern."""
    return name + " ".join("1" if flag else "0" for flag in used)
