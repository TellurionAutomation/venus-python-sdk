"""Find the liquid class names in a command's parameters.

Before a command is sent the SDK uses the names to check each class's pipetting device and,
for an aspirate, to push the classes to VENUS (``liquidClass.pushLiquidClasses``).
"""

from __future__ import annotations

from typing import Any


def liquid_class_names(value: Any) -> list[str]:
    """Flatten a liquid class argument (a name, a per-channel list, or None) into names."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [name for item in value for name in liquid_class_names(item)]
    return []


def liquid_class_names_in(parameters: Any) -> list[str]:
    """Every name under a ``liquidClass`` key anywhere in a command's parameters."""
    found: list[str] = []
    if isinstance(parameters, dict):
        for key, value in parameters.items():
            if key == "liquidClass":
                found.extend(liquid_class_names(value))
            else:
                found.extend(liquid_class_names_in(value))
    elif isinstance(parameters, (list, tuple)):
        for item in parameters:
            found.extend(liquid_class_names_in(item))
    return found
