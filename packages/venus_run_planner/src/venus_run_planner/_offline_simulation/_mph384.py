"""MPH384 offline state transitions and responses.

Provisional failure codes, placeholders until VENUS reports the real ones:

- 7102: a ``tipEject`` back to a tip pool with no empty slot (``POOL_FULL``).
- 7103: a ``tipEject`` back to a slot that is occupied or unknown.

A ``tipEject`` in ``positions`` mode without a registered string ``labwareName`` is untracked. This is provisional and
deliberately differs from channels, which track registered slots by position.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import (
    MPH384_WELLS,
    TIP_CAPACITY_UL,
    SimulationSupportMixin,
)
from venus_run_planner._offline_simulation._tip_model import TipPosition, TipRuleError


class MPH384SimulationMixin(SimulationSupportMixin):
    """Simulate all public MPH384 commands."""

    def _simulate_mph384(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        handler = {
            "tipPickup": self._mph384_tip_pickup,
            "tipEject": self._mph384_tip_eject,
            "aspirate": self._mph384_aspirate,
            "dispense": self._mph384_dispense,
            "parkBack": self._mph384_park_back,
            "parkFront": self._mph384_park_front,
            "moveAxis": self._mph384_move_axis,
            "detectLiquidLevel": self._mph384_detect_liquid_level,
            "getStatus": self._mph384_get_status,
        }.get(operation)
        return handler(parameters) if handler is not None else None

    def _mph384_tip_pickup(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        if self.mph384.tip_loaded:
            self._simulation_failure("mph384", "tipPickup", "MPH384 already has tips loaded", 7001)
        tip_pool_value = parameters.get("tipPool")
        tip_pool = tip_pool_value if isinstance(tip_pool_value, str) else None
        origins: dict[str, TipPosition] = {}
        if tip_pool is not None and self.tips.has_pool(tip_pool):
            try:
                origins = dict(zip(MPH384_WELLS, self.tips.take_footprint(tip_pool, MPH384_WELLS), strict=True))
            except TipRuleError:
                available = self.tips.available_count(tip_pool)
                self._simulation_failure(
                    "mph384",
                    "tipPickup",
                    f'tip pool "{tip_pool}" has {available} tips, but 384 were requested',
                    7002,
                )
        self.mph384.loaded_positions = set(MPH384_WELLS)
        self.mph384.tip_volumes_ul = dict.fromkeys(MPH384_WELLS, 0.0)
        self.mph384.tip_pool = tip_pool
        self.mph384.tip_origins = origins
        self.mph384.parked = None
        if tip_pool is None or not self.tips.has_pool(tip_pool):
            return {}
        return {"remainingTips": self.tips.available_count(tip_pool)}

    def _mph384_tip_eject(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self.mph384.tip_loaded:
            self._simulation_failure("mph384", "tipEject", "MPH384 has no tips to eject", 7101)
        eject_mode = parameters.get("ejectMode")
        labware_name = parameters.get("labwareName")
        returns = [(self.mph384.tip_pool, self.mph384.tip_origins.get(well)) for well in MPH384_WELLS]
        if eject_mode == "return":
            self._apply_tip_returns("mph384", "tipEject", 7102, 7103, lambda: self._return_to_origins(returns))
        elif eject_mode == "tipPool":
            self._apply_tip_returns("mph384", "tipEject", 7102, 7103, lambda: self._return_to_pools(returns))
        elif eject_mode == "positions" and isinstance(labware_name, str):
            slots = [(labware_name, well) for well in MPH384_WELLS]
            self._apply_tip_returns("mph384", "tipEject", 7102, 7103, lambda: self._return_to_positions(slots))
        self.mph384.loaded_positions.clear()
        self.mph384.tip_volumes_ul.clear()
        self.mph384.tip_origins.clear()
        self.mph384.liquid_class = None
        self.mph384.tip_pool = None
        return {}

    def _mph384_aspirate(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        self._require_mph384_tips("aspirate")
        volume = float(parameters.get("volume", 0.0))
        self._require_positive_value(volume, "mph384", "aspirate", "volume")
        pool = self.mph384.tip_pool
        tip_type = self.tips.tip_type(pool) if pool is not None and self.tips.has_pool(pool) else 4
        capacity = TIP_CAPACITY_UL.get(tip_type, 50.0)
        if volume > capacity:
            self._simulation_failure(
                "mph384",
                "aspirate",
                f"MPH384 tip volume {volume:g} uL exceeds the {capacity:g} uL capacity",
                7201,
            )
        labware_name = str(parameters.get("labwareName", ""))
        checked: set[tuple[str, str]] = set()
        for position in MPH384_WELLS:
            self._require_position("mph384", "aspirate", (labware_name, position), checked, whole_head=True)
        for position in MPH384_WELLS:
            self.mph384.tip_volumes_ul[position] += volume
        self.mph384.liquid_class = str(parameters.get("liquidClass", ""))
        return {
            "aspiratedVolume": volume,
            "detectedLiquidHeight": 0.0,
            "detectedLiquidVolume": 0.0,
            "definition": {
                "id": self.mph384.liquid_class,
                "appliesTo": {"pipettingDevice": "head_384", "tipType": "50uL"},
                "pipettingProperties": {},
            },
        }

    def _mph384_dispense(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        self._require_mph384_tips("dispense")
        volume = float(parameters.get("volume", 0.0))
        self._require_positive_value(volume, "mph384", "dispense", "volume")
        for position in MPH384_WELLS:
            available = self.mph384.tip_volumes_ul[position]
            if volume > available:
                self._simulation_failure(
                    "mph384",
                    "dispense",
                    f"MPH384 tip {position} contains {available:g} uL, "
                    f"but {volume:g} uL was requested",
                    7301,
                )
        labware_name = str(parameters.get("labwareName", ""))
        checked: set[tuple[str, str]] = set()
        for position in MPH384_WELLS:
            self._require_position("mph384", "dispense", (labware_name, position), checked, whole_head=True)
        for position in MPH384_WELLS:
            self.mph384.tip_volumes_ul[position] -= volume
            well = (labware_name, position)
            self.well_volumes[well] = self.well_volumes.get(well, 0.0) + volume
        return {
            "dispensedVolume": volume,
            "detectedLiquidHeight": 0.0,
            "detectedLiquidVolume": 0.0,
        }

    def _mph384_park_back(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self.mph384.parked = "back"
        return {}

    def _mph384_park_front(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self.mph384.parked = "front"
        return {}

    def _mph384_move_axis(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        axis = int(parameters.get("axis", 0))
        value = float(parameters.get("value", 0.0))
        relative = int(parameters.get("mode", 0)) == 1
        attributes = ("x", "y", "z")
        if axis not in {0, 1, 2}:
            self._simulation_failure("mph384", "moveAxis", f"unknown axis {axis}", 7401)
        attribute = attributes[axis]
        current = getattr(self.mph384, attribute)
        setattr(self.mph384, attribute, current + value if relative else value)
        self.mph384.parked = None
        return {"x": self.mph384.x, "y": self.mph384.y, "z": self.mph384.z}

    def _mph384_detect_liquid_level(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        self._require_mph384_tips("detectLiquidLevel")
        if "labwareName" in parameters:
            labware_name = str(parameters["labwareName"])
            checked: set[tuple[str, str]] = set()
            for position in MPH384_WELLS:
                target = (labware_name, position)
                self._require_position("mph384", "detectLiquidLevel", target, checked, whole_head=True)
        return {"detectedLiquidHeight": 0.0, "detectedLiquidVolume": 0.0}

    def _mph384_get_status(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        return {
            "mph96Status": {
                "x": self.mph384.x,
                "y": self.mph384.y,
                "z": self.mph384.z,
                "tipLoaded": int(self.mph384.tip_loaded),
            }
        }

    def _require_mph384_tips(self, operation: str) -> None:
        if not self.mph384.tip_loaded:
            self._simulation_failure("mph384", operation, "MPH384 has no tips loaded", 7402)
