"""Autoload shuttle and carrier sensor offline simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin
from venus_run_planner._offline_simulation._requests import sent_value


class AutoloadSimulationMixin(SimulationSupportMixin):
    """Track which carriers are pushed into the instrument."""

    def _simulate_autoload(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        operation = action.removeprefix("autoload.")
        if operation in {"moveTo", "parkLeft", "parkRight"}:
            return {}
        if operation.startswith("loadCarrier"):
            return self._autoload_load(parameters)
        if operation.startswith("unloadCarrier"):
            return self._autoload_unload(parameters)
        if operation == "isTrackOccupied":
            track = int(parameters.get("trackId", 0))
            return {"trackOccupied": track in self.autoload_tracks}
        if operation == "getCarrierSensorStatus":
            return {
                "carrierSensorStatus": [
                    {
                        "carrier": state.name,
                        "sensorTrack": self._track_for_carrier(state.name),
                        "sensorAvailable": True,
                        "status": self._track_for_carrier(state.name) in self.autoload_tracks,
                    }
                    for state in self.labware.values()
                    if state.kind in {"carrier", "tube_carrier"}
                ]
            }
        return None

    def _autoload_load(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = self._carrier_for_autoload(parameters)
        track = self._track_for_carrier(carrier)
        self.autoload_tracks[track] = carrier
        return {
            "track": track,
            "carrierBarcode": self.barcodes.get(carrier, ""),
            "carrierLabwareID": carrier,
            "barcodeReturns": self._autoload_barcode_returns(parameters, carrier),
        }

    def _autoload_unload(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = self._carrier_for_autoload(parameters)
        track = self._track_for_carrier(carrier)
        self.autoload_tracks.pop(track, None)
        return {}

    def _carrier_for_autoload(self, parameters: Mapping[str, Any]) -> str:
        carrier = sent_value(parameters, "carrierId")
        if isinstance(carrier, str):
            return carrier
        track = int(parameters.get("trackId", 0))
        return self.autoload_tracks.get(track, f"track_{track}")

    def _track_for_carrier(self, carrier: str) -> int:
        state = self.labware.get(carrier.casefold())
        location = self.labware_locations.get(state.name if state is not None else carrier)
        if location and location[0].startswith("track-"):
            return int(location[0].removeprefix("track-"))
        if state and state.carrier.isdigit():
            return int(state.carrier)
        return max(self.autoload_tracks, default=0) + 1

    def _autoload_barcode_returns(
        self,
        parameters: Mapping[str, Any],
        carrier: str,
    ) -> list[dict[str, str]]:
        state = self.labware.get(carrier.casefold())
        count = state.columns if state is not None else 0
        selected = parameters.get("scanPositions")
        if isinstance(selected, str) and selected not in {"", "*", "?"}:
            requested = {int(value) for value in selected.split(",") if value}
        elif isinstance(selected, list):
            requested = {int(value) for value in selected}
        else:
            requested = set(range(1, count + 1)) if selected == "*" else set()
        return [
            {
                "barcode": self.tracked_barcodes.get((carrier, str(position)), "")
                if position in requested
                else "",
                "position": str(position) if position in requested else "",
                "barcodeMask": "",
            }
            for position in range(1, count + 1)
        ]
