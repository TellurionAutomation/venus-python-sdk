"""Liquid-class and registered-tip catalog responses for offline scripts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import TIP_CAPACITY_UL, SimulationSupportMixin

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
    "4": {
        "Tip View Name": "50 uL MPH384 Tip",
        "Max Liquid Volume": 50.0,
        "Max Tip Volume": 70.0,
        "Tip Length": 51.0,
        "Stop Disk Immersion Depth": 8.0,
        "Liquid Device List": ["384 head"],
        "Tip Class": "Standard",
    },
}


_CATALOG_DEVICES = {
    0: ("channels_1000ul", "channels_magpip", "head_96"),
    1: ("channels_1000ul", "head_96"),
    2: ("channels_1000ul", "channels_magpip"),
    3: ("channels_5ml",),
    4: ("head_384",),
}


def _catalog_definitions(tip_type_id: int) -> list[dict[str, Any]]:
    """One generic class per device and dispense mode that VENUS would list for a registered tip type."""
    modes = ("jet_empty", "surface_empty", "whipip") if tip_type_id in {0, 2} else ("jet_empty",)
    return [
        {
            "id": f"Offline_{device}_{tip_type_id}_{mode}",
            "isUserDefined": False,
            "version": "1.0",
            "tadmEnabled": True,
            "validated": True,
            "appliesTo": {
                "pipettingDevice": device,
                "tipType": _TIP_TYPES[str(tip_type_id)]["Tip View Name"],
                "liquid": "Water",
                "dispenseMode": mode,
                "volumeRange": {"min": 0.1, "max": TIP_CAPACITY_UL.get(tip_type_id, 300.0)},
            },
            "pipettingProperties": {},
            "_internal": {"tipTypeId": tip_type_id},
        }
        for device in _CATALOG_DEVICES.get(tip_type_id, ())
        for mode in modes
    ]


class LiquidSimulationMixin(SimulationSupportMixin):
    """Return local liquid-class metadata useful to discovery and scripts."""

    def _simulate_liquid(
        self,
        action: str,
        parameters: Mapping[str, Any],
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
                "definition": self._known_liquid_definition(name),
            }
        if operation == "getLiquidClassDefinitions":
            tip_type = int(parameters.get("tipType", -1))
            if tip_type >= 0:
                definitions = _catalog_definitions(tip_type)
                definitions.extend(
                    definition
                    for definition in self.liquid_definitions.values()
                    if (definition.get("_internal") or {}).get("tipTypeId") == tip_type
                )
            else:
                definitions = [self._liquid_definition(name) for name in self._liquid_class_names(parameters)]
                definitions.extend(self.liquid_definitions.values())
            return {"count": len(definitions), "definitions": definitions}
        if operation == "importLiquidClassDefinitions":
            imported = []
            skipped = []
            validation_errors = []
            for definition in parameters.get("definitions", []):
                if not isinstance(definition, dict):
                    validation_errors.append({"definition": definition})
                    continue
                name = str(definition.get("id") or definition.get("name") or "")
                if not name:
                    validation_errors.append({"definition": definition})
                    continue
                if definition.get("isUserDefined") is False:
                    skipped.append(name)
                    continue
                self.liquid_definitions[name] = definition
                imported.append(name)
            return {
                "filesProcessed": len(parameters.get("definitions", [])),
                "recordsUpdated": len(imported),
                "importedClasses": imported,
                "skippedOriginals": skipped,
                "failedImports": [],
                "validationErrors": validation_errors,
                "unchangedClasses": [],
            }
        if operation == "deleteLiquidClass":
            name = str(parameters.get("name", ""))
            deleted = self.liquid_definitions.pop(name, None)
            return {
                "deletedClass": name if deleted is not None else None,
                "tadmBandsDeleted": 0 if deleted is not None else None,
            }
        if operation in {
            "pullLiquidClasses",
            "pushLiquidClasses",
        }:
            return {}
        if operation == "updateLiquidClass":
            definition = parameters.get("definition")
            if isinstance(definition, dict):
                name = str(definition.get("id") or definition.get("name") or "")
                if name:
                    self.liquid_definitions[name] = definition
            return {}
        return None

    @staticmethod
    def _liquid_class_names(parameters: Mapping[str, Any]) -> list[str]:
        device = int(parameters.get("device", -1))
        mode = int(parameters.get("dispenseMode", -1))
        if device == 5 and mode == 6:
            return ["Offline_300uL_MagPip_Water_WhiPip"]
        return [
            "Offline_Water_300uL_JetPart",
            "Offline_Water_1000uL_SurfaceEmpty",
        ]

    def _known_liquid_definition(self, name: str) -> dict[str, Any]:
        """The definition of a class the simulator knows, or ``{}`` as VENUS answers for an unknown name."""
        if name in self.liquid_definitions:
            return self.liquid_definitions[name]
        for tip_type in _CATALOG_DEVICES:
            for definition in _catalog_definitions(tip_type):
                if definition["id"] == name:
                    return definition
        synthetic = {*self._liquid_class_names({}), *self._liquid_class_names({"device": 5, "dispenseMode": 6})}
        return self._liquid_definition(name) if name in synthetic else {}

    def _liquid_definition(self, name: str) -> dict[str, Any]:
        stored = self.liquid_definitions.get(name)
        if stored is not None:
            return stored
        is_magpip = "magpip" in name.casefold() or "whipip" in name.casefold()
        is_384 = "head_384" in name.casefold() or "384" in name
        tip_type = 4 if is_384 else 0
        device = "head_384" if is_384 else "channels_magpip" if is_magpip else "channels_1000ul"
        mode = "whipip" if is_magpip else "jet_empty"
        return {
            "id": name,
            "isUserDefined": False,
            "version": "1.0",
            "tadmEnabled": True,
            "validated": True,
            "appliesTo": {
                "instrument": "VANTAGE" if is_magpip else "STAR",
                "pipettingDevice": device,
                "tipType": str(tip_type),
                "liquid": "Water",
                "dispenseMode": mode,
                "volumeRange": {
                    "min": 0.1,
                    "max": 50.0 if is_384 else 300.0,
                },
            },
            "pipettingProperties": {},
            "_internal": {
                "tipTypeId": tip_type,
                "dispenseMode": 6 if is_magpip else 1,
                "liquidDeviceIds": [5 if is_magpip else 0],
            },
        }
