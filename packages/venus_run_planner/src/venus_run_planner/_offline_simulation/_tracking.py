"""Barcode and liquid-volume tracking offline simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin, labware_wells
from venus_run_planner._offline_simulation._deck_model import labware_key


class TrackingSimulationMixin(SimulationSupportMixin):
    """Store and query sample barcodes and well volumes."""

    def _simulate_tracking(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        operation = action.removeprefix("tracking.")
        if operation == "setBarcodes":
            return self._set_barcodes(parameters)
        if operation == "setLabwareVolume":
            return self._set_tracked_volumes(parameters)
        if operation == "getBarcodeLocations":
            return self._get_barcode_locations(parameters)
        if operation == "getLabwareDetails":
            return self._get_labware_details(parameters)
        return None

    def _set_barcodes(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_count = 0
        well_count = 0
        for entry in parameters.get("labware", []):
            labware_id = str(entry.get("labwareId", ""))
            if entry.get("barcode") is not None:
                self.tracked_barcodes[(labware_id, "")] = str(entry["barcode"])
                labware_count += 1
            for well in entry.get("wells") or []:
                well_id = str(well.get("id", ""))
                barcode = str(well.get("barcode", ""))
                self.tracked_barcodes[(labware_id, well_id)] = barcode
                well_count += 1
        return {
            "totalLabwareBarcodesSet": labware_count,
            "totalWellBarcodesSet": well_count,
        }

    def _set_tracked_volumes(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        for entry in parameters.get("labware", []):
            labware_id = str(entry.get("labwareId", ""))
            whole_volume = entry.get("volume")
            if whole_volume is not None:
                for well in self._tracked_wells(labware_id):
                    self.well_volumes[(labware_id, well)] = float(whole_volume)
            for well in entry.get("wells") or []:
                self.set_well_volume(
                    labware_id,
                    str(well.get("id", "")),
                    float(well.get("volume", 0.0)),
                )
        return {}

    def _get_barcode_locations(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        requested = [str(barcode) for barcode in parameters.get("barcodes", [])]
        by_barcode = {
            barcode: (labware, well)
            for (labware, well), barcode in self.tracked_barcodes.items()
            if barcode
        }
        found = [
            {
                "barcode": barcode,
                "labwareType": "Well" if by_barcode[barcode][1] else self._tracking_type(by_barcode[barcode][0]),
                "labwareId": by_barcode[barcode][0],
                "well": by_barcode[barcode][1],
            }
            for barcode in requested
            if barcode in by_barcode
        ]
        return {
            "barcodes": found,
            "notFound": [barcode for barcode in requested if barcode not in by_barcode],
            "totalBarcodesFound": len(found),
        }

    def _get_labware_details(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        details = []
        for query in parameters.get("labware", []):
            labware_id = str(query.get("labwareId", ""))
            wells = query.get("wells")
            requested_wells = (
                list(self._tracked_wells(labware_id))
                if wells is None
                else [str(well.get("id", "")) for well in wells]
            )
            details.append(
                {
                    "labwareId": labware_id,
                    "barcode": self.tracked_barcodes.get((labware_id, ""), ""),
                    "type": self._tracking_type(labware_id),
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.0,
                    "wells": [
                        {
                            "id": well,
                            "barcode": self.tracked_barcodes.get((labware_id, well), ""),
                            "volume": self.well_volumes.get((labware_id, well), 0.0),
                            "labwareType": "Well",
                            "labwareState": "Normal",
                            "x": 0.0,
                            "y": 0.0,
                            "z": 0.0,
                            "message": "",
                        }
                        for well in requested_wells
                    ],
                    "message": "",
                }
            )
        return {"labware": details}

    def _tracked_wells(self, labware_id: str) -> tuple[str, ...]:
        item = self.deck.get(labware_id)
        if item is not None:
            return labware_wells(item)
        known = sorted(
            {
                well
                for labware, well in (*self.well_volumes, *self.tracked_barcodes)
                if labware_key(labware) == labware_key(labware_id) and well
            }
        )
        return tuple(known)

    def _tracking_type(self, labware_id: str) -> str:
        item = self.deck.get(labware_id)
        if item is None:
            return "Well"
        return {
            "carrier": "Template",
            "tube_carrier": "Rack",
            "tip_rack": "Tip Rack",
            "reservoir": "Reservoir Rack",
            "plate": "Rack",
        }.get(item.kind, "Rack")
