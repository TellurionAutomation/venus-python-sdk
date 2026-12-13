"""MPH96 offline state transitions and responses.

Provisional failure codes, placeholders until VENUS reports the real ones:

- 4103: a ``tipEject`` back to a tip pool with no empty slot (``POOL_FULL``).
- 4104: a ``tipEject`` back to a slot that is occupied or unknown.

A ``tipEject`` in ``positions`` mode without a registered string ``labwareName`` is untracked. This is provisional and
deliberately differs from channels, which track registered slots by position.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import (
    MPH96_WELLS,
    TIP_CAPACITY_UL,
    SimulationSupportMixin,
)
from venus_run_planner._offline_simulation._tip_model import TipPosition, TipRuleError


class MPH96SimulationMixin(SimulationSupportMixin):
    """Simulate all public MPH96 command paths."""

    def _simulate_mph96(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        handler = {
            "tipPickup": self._mph96_tip_pickup,
            "tipPickupPartial": self._mph96_tip_pickup_partial,
            "tipEject": self._mph96_tip_eject,
            "aspirate": self._mph96_aspirate,
            "dispense": self._mph96_dispense,
            "parkBack": self._mph96_park_back,
            "parkFront": self._mph96_park_front,
            "moveAxis": self._mph96_move_axis,
            "detectLiquidLevel": self._mph96_detect_liquid_level,
            "getStatus": self._mph96_get_status,
            "clearTipSupport": self._mph96_clear_tip_support,
        }.get(operation)
        return handler(parameters) if handler is not None else None

    def _mph96_tip_pickup(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._load_mph96_tips(parameters, set(MPH96_WELLS))

    def _mph96_tip_pickup_partial(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        count = int(parameters.get("count", 0))
        mode = parameters.get("mode")
        if mode == "rows":
            requested = count * 12
            positions = {
                f"{row}{column}"
                for row in "ABCDEFGH"[:count]
                for column in range(1, 13)
            }
        elif mode == "cols":
            requested = count * 8
            positions = {
                f"{row}{column}"
                for column in range(1, count + 1)
                for row in "ABCDEFGH"
            }
        else:
            self._simulation_failure("mph96", "tipPickupPartial", f"unknown MPH96 pickup mode {mode!r}", 4001)
        if requested < 1 or requested > len(MPH96_WELLS):
            self._simulation_failure(
                "mph96",
                "tipPickupPartial",
                f"partial pickup requests {requested} tips, outside 1..96",
                4002,
            )
        return self._load_mph96_tips(parameters, positions)

    def _load_mph96_tips(
        self,
        parameters: Mapping[str, Any],
        positions: set[str],
    ) -> Mapping[str, Any]:
        if self.mph96.tip_loaded:
            self._simulation_failure("mph96", "tipPickup", "MPH96 already has tips loaded", 4003)
        tip_pool_value = parameters.get("tipPool")
        tip_pool = tip_pool_value if isinstance(tip_pool_value, str) else None
        origins: dict[str, TipPosition] = {}
        if tip_pool is not None and self.tips.has_pool(tip_pool):
            wells = [well for well in MPH96_WELLS if well in positions]
            try:
                origins = dict(zip(wells, self.tips.take_footprint(tip_pool, wells), strict=True))
            except TipRuleError:
                available = self.tips.available_count(tip_pool)
                self._simulation_failure(
                    "mph96",
                    "tipPickup",
                    f'tip pool "{tip_pool}" has {available} tips, but {len(positions)} were requested',
                    4004,
                )
        self.mph96.loaded_positions = positions
        self.mph96.tip_volumes_ul = dict.fromkeys(positions, 0.0)
        self.mph96.liquid_class = None
        self.mph96.tip_pool = tip_pool
        self.mph96.tip_origins = origins
        self.mph96.parked = None
        if tip_pool is None or not self.tips.has_pool(tip_pool):
            return {}
        return {"remainingTips": self.tips.available_count(tip_pool)}

    def _mph96_tip_eject(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        positions = self._mph96_selection(parameters)
        if not positions:
            self._simulation_failure("mph96", "tipEject", "MPH96 has no tips to eject", 4101)
        missing = positions - self.mph96.loaded_positions
        if missing:
            self._simulation_failure(
                "mph96",
                "tipEject",
                f"MPH96 positions {sorted(missing)} do not have tips",
                4102,
            )
        eject_mode = parameters.get("ejectMode", "waste")
        wells = [well for well in MPH96_WELLS if well in positions]
        returns = [(self.mph96.tip_pool, self.mph96.tip_origins.get(well)) for well in wells]
        labware_name = parameters.get("labwareName")
        if eject_mode == "return":
            self._apply_tip_returns("mph96", "tipEject", 4103, 4104, lambda: self._return_to_origins(returns))
        elif eject_mode == "tipPool":
            self._apply_tip_returns("mph96", "tipEject", 4103, 4104, lambda: self._return_to_pools(returns))
        elif eject_mode == "positions" and isinstance(labware_name, str):
            slots = [(labware_name, well) for well in wells]
            self._apply_tip_returns("mph96", "tipEject", 4103, 4104, lambda: self._return_to_positions(slots))
        for position in positions:
            self.mph96.loaded_positions.remove(position)
            self.mph96.tip_volumes_ul.pop(position, None)
            self.mph96.tip_origins.pop(position, None)
        if not self.mph96.loaded_positions:
            self.mph96.liquid_class = None
            self.mph96.tip_pool = None
        return {}

    def _mph96_aspirate(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        positions = self._mph96_selection(parameters)
        volume = float(parameters.get("volume", 0.0))
        self._require_positive_value(volume, "mph96", "aspirate", "volume")
        self._require_mph96_tips(positions, "aspirate")
        pool = self.mph96.tip_pool
        tip_type = self.tips.tip_type(pool) if pool is not None and self.tips.has_pool(pool) else 0
        capacity = TIP_CAPACITY_UL.get(tip_type, 300.0)
        for position in positions:
            if self.mph96.tip_volumes_ul[position] + volume > capacity:
                self._simulation_failure(
                    "mph96",
                    "aspirate",
                    f"MPH96 tip {position} would exceed {capacity:g} uL",
                    4201,
                )

        labware_name = str(parameters.get("labwareName", ""))
        ordered_positions = sorted(positions)
        requested = [(labware_name, position) for position in ordered_positions]
        checked: set[tuple[str, str]] = set()
        for well in requested:
            self._require_position("mph96", "aspirate", well, checked, whole_head=True)
        for well in requested:
            available = self.well_volumes.get(well)
            if available is not None and volume > available:
                self._simulation_failure(
                    "mph96",
                    "aspirate",
                    f"{well[0]}@{well[1]} contains {available:g} uL, but {volume:g} uL was requested",
                    4202,
                )
        for well, position in zip(requested, ordered_positions, strict=True):
            if well in self.well_volumes:
                self.well_volumes[well] -= volume
            self.mph96.tip_volumes_ul[position] += volume
        self.mph96.liquid_class = str(parameters.get("liquidClass", ""))
        return {
            "aspiratedVolume": volume,
            "detectedLiquidHeight": 0.0,
            "detectedLiquidVolume": 0.0,
        }

    def _mph96_dispense(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        positions = self._mph96_selection(parameters)
        volume = float(parameters.get("volume", 0.0))
        self._require_positive_value(volume, "mph96", "dispense", "volume")
        self._require_mph96_tips(positions, "dispense")
        for position in positions:
            available = self.mph96.tip_volumes_ul[position]
            if volume > available:
                self._simulation_failure(
                    "mph96",
                    "dispense",
                    f"MPH96 tip {position} contains {available:g} uL, but {volume:g} uL was requested",
                    4301,
                )
        labware_name = str(parameters.get("labwareName", ""))
        checked: set[tuple[str, str]] = set()
        for position in sorted(positions):
            self._require_position("mph96", "dispense", (labware_name, position), checked, whole_head=True)
        for position in positions:
            self.mph96.tip_volumes_ul[position] -= volume
            well = (labware_name, position)
            self.well_volumes[well] = self.well_volumes.get(well, 0.0) + volume
        return {
            "dispensedVolume": volume,
            "detectedLiquidHeight": 0.0,
            "detectedLiquidVolume": 0.0,
        }

    def _mph96_park_back(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self.mph96.parked = "back"
        return {}

    def _mph96_park_front(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self.mph96.parked = "front"
        return {}

    def _mph96_move_axis(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        axis = int(parameters.get("axis", 0))
        value = float(parameters.get("value", 0.0))
        relative = int(parameters.get("mode", 0)) == 1
        if axis == 0:
            self.mph96.x = self.mph96.x + value if relative else value
        elif axis == 1:
            self.mph96.y = self.mph96.y + value if relative else value
        elif axis == 2:
            self.mph96.z = self.mph96.z + value if relative else value
        else:
            self._simulation_failure("mph96", "moveAxis", f"unknown axis {axis}", 4401)
        self.mph96.parked = None
        return {
            "x": self.mph96.x,
            "y": self.mph96.y,
            "z": self.mph96.z,
        }

    def _mph96_detect_liquid_level(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        positions = self._mph96_selection(parameters)
        self._require_mph96_tips(positions, "detectLiquidLevel")
        labware_name = str(parameters.get("labwareName", ""))
        checked: set[tuple[str, str]] = set()
        for position in sorted(positions):
            self._require_position("mph96", "detectLiquidLevel", (labware_name, position), checked, whole_head=True)
        return {
            "detectedLiquidHeight": 0.0,
            "detectedLiquidVolume": sum(
                self.well_volumes.get((str(parameters.get("labwareName", "")), position), 0.0)
                for position in positions
            ),
        }

    def _mph96_get_status(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        return {
            "mph96Status": {
                "x": self.mph96.x,
                "y": self.mph96.y,
                "z": self.mph96.z,
                "tipLoaded": int(self.mph96.tip_loaded),
            }
        }

    def _mph96_clear_tip_support(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        tip_pool = str(parameters.get("tipPool", ""))
        return {"remainingTips": self.tips.available_count(tip_pool) if self.tips.has_pool(tip_pool) else 0}

    def _mph96_selection(self, parameters: Mapping[str, Any]) -> set[str]:
        selection = parameters.get("mphSelection")
        if selection is None:
            return set(self.mph96.loaded_positions)
        if not isinstance(selection, list):
            raise ValueError(f"invalid MPH96 selection: {selection!r}")
        if all(isinstance(value, str) for value in selection):
            return set(selection)
        if all(isinstance(value, int) for value in selection):
            return {
                well
                for well, selected in zip(MPH96_WELLS, selection, strict=False)
                if selected
            }
        raise ValueError(f"invalid mixed MPH96 selection: {selection!r}")

    def _require_mph96_tips(self, positions: set[str], operation: str) -> None:
        if not positions:
            self._simulation_failure("mph96", operation, "MPH96 command selected no tips", 4402)
        missing = positions - self.mph96.loaded_positions
        if missing:
            self._simulation_failure(
                "mph96",
                operation,
                f"MPH96 positions {sorted(missing)} do not have tips",
                4403,
            )
