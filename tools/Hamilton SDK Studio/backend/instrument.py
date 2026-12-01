"""Which instrument Studio works with. A VENUS install is a STAR or a Vantage, never both, so Studio
reports it instead of asking -- read the same way the installer does: the InstCfgFile registry
value ("VStar.cfg" or any Vantage-flavoured name is a Vantage, anything else a STAR).

That is this PC's install -- unless Studio is connected to an MCP on another computer: the instrument
there is the one that counts (its VENUS may be the other family), so the spoke's type, once known,
replaces this PC's. The two PCs' installs and builds need not match."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from hamilton_venus._internal._sdk_paths import read_instrument_cfg_name

# Dev/test machines without a VENUS install can pin the type; a real install never needs this.
OVERRIDE_ENV = "HAMILTON_SDK_STUDIO_INSTRUMENT"


_spoke_type: str | None = None


def use_spoke_type(value: str | None) -> None:
    """The instrument type of the MCP spoke Studio is connected to ("STAR" / "Vantage"), or None to go back to this PC's."""
    global _spoke_type
    _spoke_type = {"star": "STAR", "vantage": "Vantage"}.get(str(value or "").strip().lower())


@lru_cache(maxsize=1)
def detect() -> dict[str, Any]:
    """This PC's own install: {"type": "STAR" | "Vantage", "detected": bool, "config": cfg file name or None}.

    `detected` is False when the registry value is missing (no VENUS install found); the type
    is then STAR, the same fallback the SDK uses."""
    override = os.environ.get(OVERRIDE_ENV, "").strip()
    if override.lower() in ("star", "vantage"):
        return {"type": "Vantage" if override.lower() == "vantage" else "STAR", "detected": True, "config": None}
    config = read_instrument_cfg_name()
    name = (config or "").lower()
    vantage = name.startswith("vstar") or "vantage" in name
    return {"type": "Vantage" if vantage else "STAR", "detected": config is not None, "config": config}


def current() -> dict[str, Any]:
    """The instrument Studio works with: detect() plus "source" -- "spoke" when it is the MCP spoke's type."""
    if _spoke_type is not None:
        return {"type": _spoke_type, "detected": True, "config": None, "source": "spoke"}
    return {**detect(), "source": "local"}


def instrument_type() -> str:
    return current()["type"]
