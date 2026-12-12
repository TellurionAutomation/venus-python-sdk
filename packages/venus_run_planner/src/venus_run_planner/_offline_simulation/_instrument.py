"""Instrument configuration and lightweight status-state simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin

# Provisional: large enough for the examples that place a carrier at track 59. The real per-instrument
# Vantage track count is pending a capture from an instrument.
VANTAGE_TRACK_COUNT = 60


class InstrumentSimulationMixin(SimulationSupportMixin):
    """Report a capable offline instrument matching the stateful simulator."""

    def _simulate_instrument(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if action == "configuration.getConfiguration":
            return self._configuration()
        if action == "configuration.disableCleanup":
            self.cleanup_disabled = True
            return {}
        if action == "configuration.getSerialNumber":
            return {"serialNumber": "OFFLINE-SIMULATOR"}
        if action == "configuration.getDeckTracks":
            return {"tracks": list(range(1, self.deck.track_count + 1))}
        if action == "configuration.getDeckDimensions":
            return {"x": 1000.0, "y": 500.0, "z": 400.0}
        if action == "configuration.getWasteLocations":
            return {"wasteLocations": []}
        if action in {"status.init", "status.connect"}:
            self.instrument_connected = True
            self.terminated = False
            return {
                "instrumentName": "Offline Simulator",
                "autoloadCurrentTrack": 0,
                "message": "Connected to offline simulator",
            }
        if action == "status.terminate":
            self.instrument_connected = False
            self.terminated = True
            return {}
        if action == "status.getTADMMode":
            return self._get_tadm_mode(parameters)
        if action == "status.setTADMMode":
            return self._set_tadm_mode(parameters)
        if action in {"statusLight.setFrontLight", "statusLight.setInteriorLight"}:
            return {}
        if action in {"loadTray.lowerTray", "loadTray.raiseTray"}:
            return {}
        if action == "frontCover.isClosed":
            return {"isClosed": self.front_cover_closed}
        if action == "frontCover.isLocked":
            return {"isLocked": self.front_cover_locked}
        if action == "frontCover.lock":
            self.front_cover_locked = True
            return {}
        if action == "frontCover.unlock":
            self.front_cover_locked = False
            return {}
        if action in {
            "maintenance.getDailyMaintenanceData",
            "maintenance.getVerificationData",
            "maintenance.getWeeklyMaintenanceData",
        }:
            return {
                "status": "Not Required",
                "expirationDate": "2099-01-01T00:00:00Z",
                "processedDate": "2026-01-01T00:00:00Z",
                "processedStatus": "Success",
                "processedCode": 1,
                "isMandatory": False,
            }
        if action == "firmware.debugMode":
            self.firmware_debug = bool(parameters.get("enable", False))
            return {
                "message": (
                    "Firmware debug enabled"
                    if self.firmware_debug
                    else "Firmware debug disabled"
                )
            }
        if action == "firmware.command":
            return {"return": ""}
        if action.startswith("pipArm."):
            return self._simulate_pip_arm(action.removeprefix("pipArm."), parameters)
        del parameters
        return None

    def _get_tadm_mode(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channel_type = int(parameters.get("channelType", 0))
        mode = self.tadm_modes.get(channel_type, self.tadm_modes[0])
        return {
            "channel": mode["channel"],
            "enabled": mode["enabled"],
            **(
                {"mode": mode["mode"], "upload": mode["upload"]}
                if mode["enabled"]
                else {}
            ),
        }

    def _set_tadm_mode(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channel_type = int(parameters.get("channelType", 0))
        mode = self.tadm_modes.setdefault(
            channel_type,
            {
                "channel": ("1mL Channel", "5mL Channel", "MPH96")[channel_type],
                "enabled": False,
                "mode": "recording",
                "upload": "none",
            },
        )
        mode["enabled"] = bool(parameters["enabled"])
        if "mode" in parameters:
            mode["mode"] = "recording" if int(parameters["mode"]) == 0 else "monitoring"
        if "upload" in parameters:
            mode["upload"] = ("none", "error curves only", "all curves")[
                int(parameters["upload"])
            ]
        return self._get_tadm_mode({"channelType": channel_type})

    def _simulate_pip_arm(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        arm_id = int(parameters.get("armId", 1))
        current = self.pip_arm_positions.setdefault(arm_id, 0.0)
        if operation == "getXPosition":
            return {"x": current}
        if operation == "parkLeft":
            self.pip_arm_positions[arm_id] = 0.0
            return {}
        if operation == "parkRight":
            self.pip_arm_positions[arm_id] = 1000.0
            return {}
        if operation == "moveTo":
            value = float(parameters.get("value", 0.0))
            self.pip_arm_positions[arm_id] = (
                current + value if int(parameters.get("mode", 0)) == 1 else value
            )
            return {}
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
            "MPH384": True,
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
            "tracks": self.deck.track_count,
            "MaxAutoloadTrack": self.deck.track_count,
        }
