"""Autoload shuttle and carrier sensor offline simulation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import SimulationSupportMixin, labware_grid
from venus_run_planner._offline_simulation._deck_model import CARRIER_KINDS, ERR_LABWARE_NOT_FOUND, DeckRuleError, Track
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
            return {"trackOccupied": int(parameters.get("trackId", 0)) in self.deck.occupied_tracks()}
        if operation == "getCarrierSensorStatus":
            return {
                "carrierSensorStatus": [
                    {
                        "carrier": item.name,
                        "sensorTrack": self.deck.track_of(item.name) or 0,
                        "sensorAvailable": True,
                        "status": self.deck.track_of(item.name) is not None,
                    }
                    for item in self.deck.of_kind(*CARRIER_KINDS)
                ]
            }
        return None

    def _autoload_load(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._deck_rules("autoload", "loadCarrier"):
            carrier = self._carrier_for_autoload(parameters)
            # Provisional (G-20): an unplaced carrier goes to the first track past the occupied ones.
            track = self.deck.track_of(carrier) or max(self.deck.occupied_tracks(), default=0) + 1
            self.deck.place(carrier, Track(track))
            name = self.deck.require(carrier).name
        return {
            "track": track,
            "carrierBarcode": self.barcodes.get(name, ""),
            "carrierLabwareID": name,
            "barcodeReturns": self._autoload_barcode_returns(parameters, name),
        }

    def _autoload_unload(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._deck_rules("autoload", "unloadCarrier"):
            self.deck.unplace(self._carrier_for_autoload(parameters))
        return {}

    def _carrier_for_autoload(self, parameters: Mapping[str, Any]) -> str:
        """Return the stored name of the carrier a request names by id or by track."""
        carrier = sent_value(parameters, "carrierId")
        if isinstance(carrier, str):
            return self.deck.require(carrier).name
        track = int(parameters.get("trackId", 0))
        on_track = self.deck.carrier_at_track(track)
        if on_track is None:
            raise DeckRuleError(f"no carrier on track {track}", ERR_LABWARE_NOT_FOUND)
        return on_track.name

    def _autoload_barcode_returns(
        self,
        parameters: Mapping[str, Any],
        carrier: str,
    ) -> list[dict[str, str]]:
        item = self.deck.get(carrier)
        count = labware_grid(item)[1] if item is not None else 0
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
