"""1 mL, 5 mL, and iSWAP transport offline simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin


class TransportSimulationMixin(SimulationSupportMixin):
    """Track labware held by each transport tool and its deck location."""

    def _simulate_transport(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        tool, separator, operation = action.rpartition(".")
        if not separator or tool not in self.transport_tools:
            return None
        handler = {
            "moveLabware": self._transport_move_labware,
            "isHoldingLabware": self._transport_is_holding,
            "clearHeldLabware": self._transport_clear_held,
            "ejectGrips": self._transport_eject_grips,
            "returnLabware": self._transport_return_labware,
            "moveToWaste": self._transport_to_waste,
            "presentAndScan": self._transport_present_and_scan,
            "holdLid": self._transport_hold_labware,
            "getLabware": self._transport_hold_labware,
            "putLabware": self._transport_put_labware,
            "park": self._transport_park,
        }.get(operation)
        return handler(tool, parameters) if handler is not None else None

    def _transport_move_labware(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = self._transport_labware_name(tool, parameters)
        self._require_not_held_elsewhere(tool, labware_name)
        carrier, site = self._transport_destination(tool, parameters)
        self.labware_locations[labware_name] = (carrier, site)
        state = self.transport_tools[tool]
        state.held_labware = None
        state.origin = None
        state.parked = False
        return {"message": f"Moved {labware_name} to {carrier} [{site}]"}

    def _transport_is_holding(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        state = self.transport_tools[tool]
        origin = state.origin or ("", "")
        return {
            "isHoldingPlate": state.held_labware is not None,
            "labwareName": state.held_labware or "",
            "carrier": origin[0],
            "site": origin[1],
            "offsetGrip": state.offset_grip,
        }

    def _transport_clear_held(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self._clear_transport(tool)
        return {"message": "Transport tracking reset"}

    def _transport_eject_grips(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        self.transport_tools[tool].parked = False
        return {"message": "Grips successfully removed"}

    def _transport_return_labware(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        state = self.transport_tools[tool]
        if state.held_labware is None:
            self._simulation_failure(tool, "returnLabware", f"{tool} is not holding labware", 5001)
        labware_name = state.held_labware
        carrier_value = parameters.get("carrier")
        site_value = parameters.get("site")
        if carrier_value is not None and site_value is not None:
            destination = (str(carrier_value), str(site_value))
        elif state.origin is not None:
            destination = state.origin
        else:
            self._simulation_failure(
                tool,
                "returnLabware",
                f"no return location is known for {labware_name!r}",
                5002,
            )
        self.labware_locations[labware_name] = destination
        self._clear_transport(tool)
        return {"message": f"Returned {labware_name} to {destination[0]} [{destination[1]}]"}

    def _transport_to_waste(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = self._transport_labware_name(tool, parameters)
        self._require_not_held_elsewhere(tool, labware_name)
        self.labware_locations[labware_name] = ("waste", "")
        self._clear_transport(tool)
        return {"message": f"Moved {labware_name} to waste"}

    def _transport_present_and_scan(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = self._transport_hold(tool, parameters)
        return {
            "message": f"Presented {labware_name} for scanning",
            "barcode": self.barcodes.get(labware_name, ""),
        }

    def _transport_hold_labware(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = self._transport_hold(tool, parameters)
        return {"message": f"Successfully picked up {labware_name}."}

    def _transport_put_labware(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        state = self.transport_tools[tool]
        if state.held_labware is None:
            self._simulation_failure(tool, "putLabware", f"{tool} is not holding labware", 5101)
        labware_name = state.held_labware
        carrier, site = self._transport_destination(tool, parameters)
        self.labware_locations[labware_name] = (carrier, site)
        self._clear_transport(tool)
        return {"message": f"Successfully placed {labware_name} at {carrier} [{site}]."}

    def _transport_park(self, tool: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        state = self.transport_tools[tool]
        if state.held_labware is not None:
            self._simulation_failure(
                tool,
                "park",
                f"{tool} cannot park while holding {state.held_labware!r}",
                5201,
            )
        state.parked = True
        return {}

    def _transport_hold(self, tool: str, parameters: Mapping[str, Any]) -> str:
        labware_name = self._transport_labware_name(tool, parameters)
        self._require_not_held_elsewhere(tool, labware_name)
        state = self.transport_tools[tool]
        if state.held_labware is not None:
            self._simulation_failure(
                tool,
                "getLabware",
                f"{tool} is already holding {state.held_labware!r}",
                5301,
            )
        source = self.labware_locations.get(labware_name)
        if source is None and "carrier" in parameters and "site" in parameters:
            source = (str(parameters["carrier"]), str(parameters["site"]))
            self.labware_locations[labware_name] = source
        state.held_labware = labware_name
        state.origin = source
        state.offset_grip = float(parameters["offsetGrip"] or 0.0) if "offsetGrip" in parameters else 0.0
        state.parked = False
        return labware_name

    def _transport_labware_name(self, tool: str, parameters: Mapping[str, Any]) -> str:
        value = parameters.get("labwareName")
        if not isinstance(value, str) or not value:
            self._simulation_failure(tool, "transport", "labwareName is required", 5302)
        return value

    def _transport_destination(self, tool: str, parameters: Mapping[str, Any]) -> tuple[str, str]:
        carrier = parameters.get("carrier")
        site = parameters.get("site")
        if carrier is None or site is None:
            self._simulation_failure(tool, "transport", "carrier and site are required", 5303)
        return str(carrier), str(site)

    def _require_not_held_elsewhere(self, tool: str, labware_name: str) -> None:
        for other_tool, state in self.transport_tools.items():
            if other_tool != tool and state.held_labware == labware_name:
                self._simulation_failure(
                    tool,
                    "transport",
                    f"{labware_name!r} is already held by {other_tool}",
                    5304,
                )

    def _clear_transport(self, tool: str) -> None:
        state = self.transport_tools[tool]
        state.held_labware = None
        state.origin = None
        state.offset_grip = 0.0
        state.parked = False
