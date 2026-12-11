"""VENUS device-command state for HHS and WXS integrations."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from venus_run_planner._offline_simulation._common import (
    OfflineHHSState,
    SimulationSupportMixin,
)


class DeviceSimulationMixin(SimulationSupportMixin):
    """Simulate Hamilton Heater Shaker and WXS balance commands."""

    def _simulate_device(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if action.startswith("HHS."):
            return self._simulate_hhs(action.removeprefix("HHS."), parameters)
        if action.startswith("WXS."):
            return self._simulate_wxs(action.removeprefix("WXS."), parameters)
        return None

    def _simulate_hhs(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if operation in {"createStarDevice", "createUsbDevice"}:
            device_id = max(self.hhs_devices, default=0) + 1
            self.hhs_devices[device_id] = OfflineHHSState(
                device_id=device_id,
                node=int(parameters.get("node", 1)),
                connect_usb=operation == "createUsbDevice",
            )
            return {"deviceId": device_id}
        if operation == "getDeviceIds":
            return {
                "deviceIds": [
                    {
                        "deviceId": device.device_id,
                        "node": device.node,
                        "connectUsb": device.connect_usb,
                        "serialNumber": device.serial_number,
                        "firmwareVersion": device.firmware_version,
                    }
                    for device in sorted(
                        self.hhs_devices.values(),
                        key=lambda item: item.device_id,
                    )
                ]
            }
        if operation == "getStatus":
            return {
                "deviceIds": [
                    {
                        "deviceId": device.device_id,
                        "shakingSpeed": device.shaking_speed,
                        "temperature": device.temperature,
                        "tempControlStatus": device.temp_control_status,
                    }
                    for device in sorted(
                        self.hhs_devices.values(),
                        key=lambda item: item.device_id,
                    )
                ]
            }
        devices = self._selected_hhs_devices(parameters)
        if operation == "setPlateLock":
            locked = bool(parameters.get("lock", False))
            for device in devices:
                device.plate_locked = locked
            return {"plateLockStatus": locked}
        if operation == "startShaker":
            speed = int(parameters.get("speed", 0))
            for device in devices:
                device.shaking_speed = speed
            return {"shakingStarted": self._timestamp()}
        if operation in {"stopShaker", "waitForShaker"}:
            for device in devices:
                device.shaking_speed = 0
            return {"shakingStopped": self._timestamp()}
        if operation == "startTempControl":
            target = float(parameters.get("temperature", 0.0))
            for device in devices:
                device.target_temperature = target
                device.temperature = target
                device.temp_control_status = (
                    "No error, temperature was always in the defined range."
                )
            return {"tempControlStarted": self._timestamp()}
        if operation in {"stopTempControl", "waitForTempControl"}:
            for device in devices:
                device.target_temperature = None
            return {"tempControlStopped": self._timestamp()}
        if operation == "terminate":
            self.hhs_devices.clear()
            return {"message": "HHS disconnected"}
        return None

    def _simulate_wxs(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if operation == "initializeBalance":
            self.wxs.connected = True
            self.wxs.port = int(parameters.get("port", 1))
            return {"message": f"Connected to balance on COM{self.wxs.port}"}
        if operation == "resetScale":
            self.wxs.gross_weight = 0.0
            self.wxs.tare_weight = 0.0
            return {"message": "Scale reset"}
        if operation == "setZero":
            self.wxs.gross_weight = 0.0
            self.wxs.tare_weight = 0.0
            return {"message": "Zero set"}
        if operation == "tare":
            self.wxs.tare_weight = self.wxs.gross_weight
            return {"tareWeight": self.wxs.tare_weight}
        if operation == "internalCalibration":
            return {"message": "Internal calibration complete"}
        if operation == "getWeight":
            return {
                "weightGramm": self.wxs.net_weight,
                "weightStable": True,
                "measuredWeight": "",
                "measuredUnit": "",
            }
        if operation == "setScaleParameters":
            for field_name, parameter_name in (
                ("weighing_mode", "weighingMode"),
                ("vibration", "vibration"),
                ("stability", "stability"),
                ("weight_unit", "weightUnit"),
                ("auto_zero", "autoZero"),
            ):
                if parameter_name in parameters:
                    setattr(self.wxs, field_name, parameters[parameter_name])
            return {"message": "Scale parameters updated"}
        if operation == "terminateBalance":
            self.wxs.connected = False
            return {"message": "Balance disconnected"}
        return None

    def _selected_hhs_devices(
        self,
        parameters: Mapping[str, Any],
    ) -> list[OfflineHHSState]:
        device_id = parameters.get("deviceId")
        if device_id is None:
            return list(self.hhs_devices.values())
        device = self.hhs_devices.get(int(device_id))
        return [] if device is None else [device]

    @staticmethod
    def _timestamp() -> str:
        return datetime.now().replace(microsecond=0).isoformat()
