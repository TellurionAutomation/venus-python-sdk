"""Instrument configuration and lightweight status-state simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin


class InstrumentSimulationMixin(SimulationSupportMixin):
    """Report a capable offline instrument matching the stateful simulator."""

    def _simulate_instrument(
        self,
        action: str,
        parameters: dict[str, Any],
    ) -> Mapping[str, Any] | None:
        if action == "configuration.getConfiguration":
            return self._configuration()
        if action == "configuration.getSerialNumber":
            return {"serialNumber": "OFFLINE-SIMULATOR"}
        if action == "configuration.getDeckTracks":
            return {"tracks": list(range(1, 55))}
        if action == "configuration.getDeckDimensions":
            return {"x": 1000.0, "y": 500.0, "z": 400.0}
        if action == "configuration.getWasteLocations":
            return {"wasteLocations": []}
        if action in {"status.init", "status.connect"}:
            return {}
        if action in {"statusLight.setFrontLight", "statusLight.setInteriorLight"}:
            return {}
        del parameters
        return None

    def _configuration(self) -> Mapping[str, Any]:
        positions = [605.5 - 9.0 * index for index in range(self.channel_count)]
        channels = {
            "total": self.channel_count,
            "raster": 9.0,
            "capacity": 1000,
            "type": "Fluid Motion",
            "maxY": positions,
            "minY": [value - 462.5 for value in positions],
        }
        arm = {
            "armId": 1,
            "gripper": {"type": "iSWAP"},
            "MPH96": {
                "total": 96,
                "raster": 9.0,
                "capacity": 300.0,
                "type": "MPH96",
                "xMin": 100.0,
                "xMax": 1225.0,
                "yMin": 17.0,
                "yMax": 605.5,
            },
            "channels1mL": channels,
            "channels5mL": {
                **channels,
                "capacity": 5000,
            },
            "channelsMagPip": channels,
        }
        return {
            "LeftArm": arm,
            "RightArm": None,
            "type": "Offline",
            "Autoload": True,
            "tracks": 54,
            "MaxAutoloadTrack": 54,
        }
