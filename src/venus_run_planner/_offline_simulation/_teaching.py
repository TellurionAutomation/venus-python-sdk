"""Teaching needle and measurement command simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin


class TeachingSimulationMixin(SimulationSupportMixin):
    """Track a teaching needle and return deterministic local measurements."""

    def _simulate_teaching(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        operation = action.removeprefix("teaching.1mL.")
        if operation == "setTeachingChannel":
            self.teaching_channel = int(parameters.get("channel", self.teaching_channel))
            return {"channel": self.teaching_channel}
        if operation == "getTeachingChannel":
            return {"channel": self.teaching_channel}
        if operation == "pickupTeachingNeedle":
            self.teaching_needle_loaded = True
            return {"channel": self.teaching_channel}
        if operation == "ejectTeachingNeedle":
            self.teaching_needle_loaded = False
            return {}
        if operation == "isNeedlePickedUp":
            return {"isNeedlePickedUp": self.teaching_needle_loaded}
        if operation == "getLabwareDimensions":
            return self._teaching_dimensions(parameters)
        if operation == "moveChannelToPosition":
            for attribute, key in (
                ("teaching_x", "x"),
                ("teaching_y", "y"),
                ("teaching_z", "z"),
            ):
                if key in parameters and parameters[key] is not None:
                    setattr(self, attribute, float(parameters[key]))
            return {
                "x": self.teaching_x,
                "y": self.teaching_y,
                "z": self.teaching_z,
            }
        if operation == "measureZHeight":
            measured = float(parameters.get("zMin", self.teaching_z))
            self.teaching_z = measured
            return {
                "measuredZ": measured,
                "status": {"code": 1, "name": "WALL_FOUND"},
            }
        if operation == "measureXY":
            direction = int(parameters.get("direction", 0))
            axis = "x" if direction in {0, 1} else "y"
            coordinate = self.teaching_x if axis == "x" else self.teaching_y
            return {
                "wall": "found",
                "status": {"code": 1, "name": "WALL_FOUND"},
                "measured": {
                    "axis": axis,
                    "wallCoordinate": coordinate,
                    "entranceZ": self.teaching_z,
                },
            }
        return None

    def _teaching_dimensions(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = str(parameters.get("labwareName", ""))
        state = self.labware.get(labware_name.casefold())
        definition = state.definition if state is not None else {}
        dimensions = definition.get("dimensions", {})
        grid: dict[str, Any] = next(iter(definition.get("containerGrids", {}).values()), {})
        container = grid.get("containerDefinition", {})
        return {
            "labware": {
                "labwareId": labware_name,
                "center": {"x": 0.0, "y": 0.0},
                "bottomZ": 200.0,
                "height": float(dimensions.get("z", 20.0)),
            },
            "well": {
                "positionId": str(parameters.get("well", "")),
                "center": {
                    "x": float(grid.get("firstContainerCenter", {}).get("x", 0.0)),
                    "y": float(grid.get("firstContainerCenter", {}).get("y", 0.0)),
                },
                "bottomZ": 200.0
                + float(grid.get("firstContainerCenter", {}).get("z", 0.0)),
                "depth": float(container.get("totalDepth", 15.0)),
            },
        }
