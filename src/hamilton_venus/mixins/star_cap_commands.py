"""Backwards-compatible alias for the STAR_CAP device command group."""

from hamilton_venus.devices.star_cap_commands import StarCapDeviceCommands as StarCapCommandsMixin

__all__ = ["StarCapCommandsMixin"]
