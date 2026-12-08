"""Liquid-class and registered-tip catalog responses for offline scripts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin

_TIP_TYPES = {
    "0": {
        "Tip View Name": "300 uL Standard Volume Tip",
        "Max Liquid Volume": 300.0,
        "Max Tip Volume": 360.0,
        "Tip Length": 59.9,
        "Stop Disk Immersion Depth": 8.0,
        "Liquid Device List": ["1mL Channels", "MagPip", "96 head"],
        "Tip Class": "Standard",
    },
    "1": {
        "Tip View Name": "1000 uL High Volume Tip",
        "Max Liquid Volume": 1000.0,
        "Max Tip Volume": 1150.0,
        "Tip Length": 95.0,
        "Stop Disk Immersion Depth": 8.0,
        "Liquid Device List": ["1mL Channels", "96 head"],
        "Tip Class": "High Volume",
    },
    "2": {
        "Tip View Name": "50 uL Standard Volume Tip",
        "Max Liquid Volume": 50.0,
        "Max Tip Volume": 70.0,
        "Tip Length": 51.0,
        "Stop Disk Immersion Depth": 8.0,
        "Liquid Device List": ["1mL Channels", "MagPip"],
        "Tip Class": "Standard",
    },
    "3": {
        "Tip View Name": "5 mL Tip",
        "Max Liquid Volume": 5000.0,
        "Max Tip Volume": 5500.0,
        "Tip Length": 100.0,
        "Stop Disk Immersion Depth": 8.0,
        "Liquid Device List": ["5mL channels"],
        "Tip Class": "High Volume",
    },
}


class LiquidSimulationMixin(SimulationSupportMixin):
    """Return local liquid-class metadata useful to discovery and scripts."""

    def _simulate_liquid(
        self,
        action: str,
        parameters: dict[str, Any],
    ) -> Mapping[str, Any] | None:
        operation = action.removeprefix("liquidClass.")
        if operation == "getTipTypes":
            return {"tipTypes": _TIP_TYPES}
        if operation == "getLiquidClasses":
            names = self._liquid_class_names(parameters)
            return {"count": len(names), "liquidClassNames": names}
        if operation == "getLiquidNames":
            return {"liquidNames": ["Water", "Buffer", "Serum", "MagneticBeads"]}
        if operation == "getLiquidDevices":
            return {
                "devices": [
                    {"deviceName": "1mL Channels", "deviceId": 0},
                    {"deviceName": "5mL Channels", "deviceId": 1},
                    {"deviceName": "MagPip", "deviceId": 5},
                    {"deviceName": "96 Head", "deviceId": 2},
                ]
            }
        if operation == "getLiquidClass":
            name = str(parameters.get("name", "Offline_Water"))
            return {
                "name": name,
                "definition": {
                    "name": name,
                    "appliesTo": {
                        "pipettingDevice": "channels_1000ul",
                        "tipType": "0",
                        "liquid": "Water",
                        "dispenseMode": "jet_part",
                        "volumeRange": {"min": 0.0, "max": 300.0},
                    },
                },
            }
        if operation in {
            "pullLiquidClasses",
            "pushLiquidClasses",
            "updateLiquidClass",
        }:
            return {}
        return None

    @staticmethod
    def _liquid_class_names(parameters: dict[str, Any]) -> list[str]:
        device = int(parameters.get("device", -1))
        mode = int(parameters.get("dispenseMode", -1))
        if device == 5 and mode == 6:
            return ["Offline_300uL_MagPip_Water_WhiPip"]
        return [
            "Offline_Water_300uL_JetPart",
            "Offline_Water_1000uL_SurfaceEmpty",
        ]
