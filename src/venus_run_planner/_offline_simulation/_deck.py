"""Deck layout, labware, and tip-pool offline simulation."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

from venus_run_planner._offline_simulation._common import (
    OfflineLabwareState,
    SimulationSupportMixin,
)
from venus_run_planner._offline_simulation._requests import sent_value

_LABWARE_ADD_KINDS = {
    "addCarrier": "carrier",
    "addCarrierToSite": "carrier",
    "addSampleTubeCarrier": "tube_carrier",
    "addPlate": "plate",
    "addLiddedPlate": "plate",
    "addLid": "lid",
    "addReservoir": "reservoir",
    "addTipRack": "tip_rack",
    "addTipBox": "tip_rack",
    "addTipSupport": "tip_support",
    "addChannelLiquidWaste": "waste",
    "addLiquidWaste": "waste",
}
_NOMINAL_Z = 200.0
_TRANSPORT_TOOL_ACTIONS = {"add1mLCoreGrip", "add5mLCoreGrip", "addQCG", "removeTransportTool"}


class DeckSimulationMixin(SimulationSupportMixin):
    """Simulate deck/labware commands and return usable typed responses."""

    def _simulate_deck(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if action.startswith("deck."):
            return self._simulate_deck_persistence(action, parameters)
        if action.startswith("tipPool."):
            return self._simulate_tip_pool(action.removeprefix("tipPool."), parameters)
        if action == "labware.getLabwareParamsFromID":
            return self._get_labware_params(parameters)
        if action in {"labware.getLabwareDefinition", "labware.getLabwareDefinitions"}:
            return self._get_labware_definition(parameters)
        if action == "labware.addLabwareDefinition":
            return self._add_labware_definition(parameters)
        if action == "labware.updateLabwareDefinition":
            return self._update_labware_definition(parameters)
        if action == "labware.deleteLabwareDefinition":
            return self._delete_labware_definition(parameters)
        if action == "labware.importLabwareDefinition":
            return self._import_labware_definition(parameters)
        if action in {"labware.getLabwareTypes"}:
            return {"labwareTypes": sorted({state.kind for state in self.labware.values()})}
        if action.startswith("labware."):
            operation = action.removeprefix("labware.")
            if operation in _LABWARE_ADD_KINDS:
                return self._add_labware(operation, parameters)
            if operation == "addNTR":
                return self._add_ntr(parameters)
            if operation == "addTubesToCarrier":
                return self._add_tubes_to_carrier(parameters)
            if operation == "removeLabware":
                return self._remove_labware(parameters)
            if operation == "addTransportSite":
                return {"siteAdded": str(parameters.get("siteName", "TransportSite"))}
            if operation == "moveCarrier":
                return self._move_carrier(parameters)
            if operation == "shiftLabware":
                return self._shift_labware(parameters)
            if operation == "tiltLabware":
                return self._tilt_labware(parameters)
            if operation in {"splitWells", "addSplitWellSite"}:
                return {}
            if operation in _TRANSPORT_TOOL_ACTIONS:
                return self._transport_tool_layout(operation, parameters)
        if action == "status.getAddedCarriers":
            return self._added_by_kind({"carrier", "tube_carrier"}, "totalCarriers", "carriersAdded")
        if action == "status.getAddedPlates":
            return self._added_by_kind({"plate"}, "totalPlates", "platesAdded")
        if action == "status.getAddedTipRacks":
            return self._added_by_kind({"tip_rack"}, "totalTipRacks", "tipRacksAdded")
        if action == "status.getAddedReservoirs":
            return self._added_by_kind({"reservoir"}, "totalReservoirs", "reservoirsAdded")
        if action == "status.getLabwareLocation":
            return self._get_labware_location(parameters)
        if action == "status.getLabwareOnCarrier":
            return self._get_labware_on_carrier(parameters)
        if action == "status.getLabwareCoordinates":
            return self._get_labware_coordinates(parameters)
        if action == "status.getAvailableTracks":
            occupied = self._occupied_tracks()
            return {"tracksAvailable": [track for track in range(1, 55) if track not in occupied]}
        if action == "status.getOccupiedTracks":
            return {"tracksOccupied": self._occupied_tracks()}
        if action == "status.isTrackOccupied":
            return {"isOccupied": int(parameters.get("trackId", 0)) in self._occupied_tracks()}
        if action == "status.getAvailableCarrierSites":
            return self._carrier_sites(parameters, available=True)
        if action == "status.getOccupiedCarrierSites":
            return self._carrier_sites(parameters, available=False)
        if action == "status.getLabwarePositions":
            return self._labware_positions(parameters)
        if action == "status.getTopLabware":
            return self._top_labware(parameters)
        if action == "status.getTransportTool":
            return self._get_transport_tool(parameters)
        if action == "status.getTransportToolIds":
            return {
                "transportTools": [
                    {
                        "transportToolID": tool_id,
                        "labwareName": tool["labwareName"],
                    }
                    for tool_id, tool in sorted(self.layout_transport_tools.items())
                ]
            }
        return None

    def _simulate_deck_persistence(
        self,
        action: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        operation = action.removeprefix("deck.")
        if operation == "getPreviousDeck":
            return {"deckAvailable": bool(self.saved_decks)}
        if operation == "getSavedDecks":
            return {"savedDecks": sorted(self.saved_decks)}
        if operation == "getSavedDeck":
            name = str(parameters.get("layoutName", ""))
            saved = self.saved_layouts.get(name)
            if saved is None:
                self._simulation_failure(
                    "deck",
                    "getSavedDeck",
                    f'saved deck "{name}" not found',
                    6102,
                )
            return saved
        if operation == "getCurrentLayout":
            return self._current_layout()
        if operation == "setSavedDeck":
            name = str(parameters.get("LayoutName", ""))
            overwrite = bool(parameters.get("overwrite", False))
            if name in self.saved_layouts and not overwrite:
                self._simulation_failure(
                    "deck",
                    "setSavedDeck",
                    f'saved deck "{name}" already exists',
                    6101,
                )
            layout = {
                key: value
                for key, value in parameters.items()
                if key not in {"LayoutName", "overwrite"}
            }
            self.saved_layouts[name] = copy.deepcopy(layout)
            self.saved_decks[name] = copy.deepcopy(self.labware)
            return {}
        if operation == "saveDeck":
            name = str(parameters.get("name", ""))
            self.saved_decks[name] = copy.deepcopy(self.labware)
            self.saved_layouts[name] = self._current_layout()
            return {}
        if operation == "loadDeck":
            name = str(parameters.get("deck", ""))
            if name in self.saved_decks:
                self.labware = copy.deepcopy(self.saved_decks[name])
            return {}
        if operation == "deleteSavedDeck":
            self.saved_decks.pop(str(parameters.get("name", "")), None)
            return {}
        if operation == "importDeck":
            self.labware_name_counter += 1
            name = f"imported_carrier_{self.labware_name_counter}"
            state = OfflineLabwareState(
                name=name,
                definition=self._synthetic_definition(name, "carrier", 1, 1),
                kind="carrier",
                rows=1,
                columns=1,
            )
            self.labware[name] = state
            return {"carriersAdded": [{"labwareName": name, "leftTrack": 1}]}
        if operation == "getRackIdsFromDeck":
            carrier_filter = set(parameters.get("carrierFilter") or [])
            return {
                "racksFound": {
                    state.name: {
                        "file": f"offline://{state.name}.rck",
                        "x": 0.0,
                        "y": 0.0,
                        "z": 0.0,
                        "angle": 0.0,
                    }
                    for state in self.labware.values()
                    if state.kind not in {"carrier", "tube_carrier"}
                    and (not carrier_filter or state.carrier in carrier_filter)
                }
            }
        if operation == "importRackAsSite":
            return {
                "siteAdded": str(
                    parameters.get("siteName") or parameters["targetLabwareName"]
                )
            }
        return None

    def _add_labware(self, operation: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        kind = _LABWARE_ADD_KINDS[operation]
        name = self._new_labware_name(operation, parameters)
        definition = str(sent_value(parameters, "labwareDefinition", ""))
        rows, columns = self._grid_size(kind, definition)
        state = OfflineLabwareState(
            name=name,
            definition=self._synthetic_definition(name, kind, rows, columns),
            kind=kind,
            rows=rows,
            columns=columns,
            carrier=str(sent_value(parameters, "carrier", "")),
            site=str(sent_value(parameters, "site", "")),
        )
        self.labware[name.casefold()] = state

        if kind == "tip_rack":
            tip_pool = str(sent_value(parameters, "tipPool") or f"{name}_tips")
            tip_type = self._tip_type_for_definition(definition)
            state.tip_pool = tip_pool
            state.tip_type = tip_type
            total = rows * columns
            self.tip_pool_tip_types[tip_pool] = tip_type
            self.tip_pool_capacities[tip_pool] = self.tip_pool_capacities.get(tip_pool, 0) + total
            self.tip_pool_counts[tip_pool] = self.tip_pool_capacities[tip_pool]
            return {
                "totalTips": total,
                "tipPoolName": tip_pool,
                "labwareName": name,
                "tipType": tip_type,
            }
        if operation == "addLiddedPlate":
            return {
                "labwareName": name,
                "lidName": str(sent_value(parameters, "lidDefinition", "Nunc_Lid")).lower(),
            }
        if kind in {"carrier", "tube_carrier"}:
            left_track = sent_value(parameters, "leftTrack")
            if left_track is not None:
                self.labware_locations[name] = (f"track-{left_track}", "")
        return {"labwareName": name}

    def _add_ntr(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        count = int(parameters.get("stack", 1))
        base = self._new_labware_name("addNTR", parameters)
        rows, columns = self._grid_size(
            "tip_rack",
            str(parameters.get("labwareDefinition", "")),
        )
        names = [f"{base}_{index:04d}" for index in range(1, count + 1)]
        tip_pool = str(parameters.get("tipPool") or f"{base}_tips")
        tip_type = self._tip_type_for_definition(str(parameters.get("labwareDefinition", "")))
        for name in names:
            state = OfflineLabwareState(
                name=name,
                definition=self._synthetic_definition(name, "tip_rack", rows, columns),
                kind="tip_rack",
                rows=rows,
                columns=columns,
                carrier=str(parameters.get("carrier", "")),
                site=str(parameters.get("site", "")),
                tip_pool=tip_pool,
                tip_type=tip_type,
            )
            self.labware[name.casefold()] = state
        self.tip_pool_tip_types[tip_pool] = tip_type
        tips_per_rack = rows * columns
        self.tip_pool_capacities[tip_pool] = (
            self.tip_pool_capacities.get(tip_pool, 0) + tips_per_rack * count
        )
        self.tip_pool_counts[tip_pool] = self.tip_pool_capacities[tip_pool]
        return {
            "totalTips": tips_per_rack * count,
            "tipPoolName": tip_pool,
            "labwareName": names,
            "tipType": tip_type,
        }

    def _add_tubes_to_carrier(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        return {
            "positions": [
                {
                    "position": str(position.get("position", "")),
                    "x": float(position.get("xOffset", 0.0)),
                    "y": float(position.get("yOffset", 0.0)),
                    "z": float(position.get("zOffset", 0.0)),
                }
                for position in parameters.get("positions", [])
            ]
        }

    def _remove_labware(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareName", ""))
        state = self.labware.pop(name.casefold(), None)
        removed = [] if state is None else [state.name]
        self.labware_locations.pop(name, None)
        for key in [key for key in self.tracked_barcodes if key[0].casefold() == name.casefold()]:
            self.tracked_barcodes.pop(key)
        for key in [key for key in self.well_volumes if key[0].casefold() == name.casefold()]:
            self.well_volumes.pop(key)
        return {"labwareRemoved": removed}

    def _move_carrier(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareName", ""))
        state = self._find_labware(name)
        if state is not None:
            self.labware_locations[state.name] = (f"track-{parameters.get('leftTrack', '')}", "")
        return {"message": f"Moved {name}"}

    def _transport_tool_layout(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if operation == "removeTransportTool":
            self.layout_transport_tools.pop(int(parameters.get("toolId", 0)), None)
            return {"message": "Removed transport tool"}
        self.labware_name_counter += 1
        name = f"{operation.lower()}_{self.labware_name_counter}"
        is_qcg = operation == "addQCG"
        self.layout_transport_tools[self.labware_name_counter] = {
            "labwareName": name,
            "is1mL": operation == "add1mLCoreGrip",
            "isQCG": is_qcg,
            "positions": ["1", "2", "3", "4"] if is_qcg else ["1", "2"],
        }
        return {"labwareName": name, "transportID": self.labware_name_counter}

    def _simulate_tip_pool(
        self,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        tip_pool = str(parameters["tipPool"]) if "tipPool" in parameters else ""
        if operation in {"initializeTipCounter", "resetTipCounter"}:
            if tip_pool in self.tip_pool_capacities:
                self.tip_pool_counts[tip_pool] = self.tip_pool_capacities[tip_pool]
            else:
                self.tip_pool_counts.setdefault(tip_pool, 96)
                self.tip_pool_capacities.setdefault(tip_pool, self.tip_pool_counts[tip_pool])
                self.tip_pool_tip_types.setdefault(tip_pool, 0)
            return {}
        if operation == "setTipCounter":
            available = parameters.get("availableTips") or []
            count = sum(len(rack.get("positions") or []) for rack in available)
            self.tip_pool_counts[tip_pool] = count
            self.tip_pool_capacities[tip_pool] = max(count, self.tip_pool_capacities.get(tip_pool, count))
            return {}
        if operation == "getTipCounter":
            return self._tip_counter(tip_pool)
        if operation == "getTipCounters":
            return {"tipCounterNames": sorted(set(self.tip_pool_tip_types) | set(self.tip_pool_counts))}
        if operation == "getAvailableTips":
            return {
                "totalAvailableTips": self.tip_pool_counts.get(tip_pool, 0),
                "availableTips": self._available_tips(tip_pool),
            }
        if operation == "getEmptyTips":
            return {"totalEmptyTips": 0, "emptyTips": []}
        if operation == "getMissingRacks":
            return {"missingRacks": []}
        if operation == "showTipCounters":
            requested = parameters.get("tipPools")
            names = requested if isinstance(requested, list) else sorted(self.tip_pool_counts)
            return {"tipCounters": [self._tip_counter_summary(name) for name in names]}
        if operation == "showTipCounter":
            return {
                "totalAvailableTips": self.tip_pool_counts.get(tip_pool, 0),
                "availableTips": {
                    next(iter(rack)): next(iter(rack.values()))
                    for rack in self._available_tips(tip_pool)
                },
                "missingRacks": [],
                "cancelSelected": False,
            }
        if operation in {"startLogging", "stopLogging"}:
            self.tip_pool_logging = operation == "startLogging"
            return {}
        return None

    def _tip_counter(self, tip_pool: str) -> Mapping[str, Any]:
        available = self.tip_pool_counts.get(tip_pool, 0)
        consumed = max(0, self.tip_pool_capacities.get(tip_pool, available) - available)
        tip_type = self.tip_pool_tip_types.get(tip_pool, 0)
        return {
            "totalAvailableTips": available,
            "totalEmptyTips": 0,
            "totalConsumedTips": consumed,
            "availableTips": self._available_tips(tip_pool),
            "emptyTips": [],
            "missingRacks": [],
            "tipType": tip_type,
            "tipTypeId": str(tip_type),
        }

    def _tip_counter_summary(self, tip_pool: str) -> Mapping[str, Any]:
        return {
            "tipCounter": tip_pool,
            "totalAvailableTips": self.tip_pool_counts.get(tip_pool, 0),
            "availableTips": {
                next(iter(rack)): next(iter(rack.values()))
                for rack in self._available_tips(tip_pool)
            },
            "missingRacks": [],
        }

    def _available_tips(self, tip_pool: str) -> list[dict[str, dict[str, Any]]]:
        remaining = self.tip_pool_counts.get(tip_pool, 0)
        racks = []
        for state in self.labware.values():
            if state.tip_pool != tip_pool:
                continue
            positions = list(state.wells[:remaining])
            if positions:
                racks.append(
                    {
                        state.name: {
                            "count": len(positions),
                            "positions": positions,
                        }
                    }
                )
                remaining -= len(positions)
            if remaining <= 0:
                break
        return racks

    def _get_labware_params(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareName", ""))
        state = self._find_labware(name)
        if state is None:
            state = OfflineLabwareState(
                name=name,
                definition=self._synthetic_definition(name, "plate", 8, 12),
                kind="plate",
                rows=8,
                columns=12,
            )
        return {"labwareName": state.name, "definition": state.definition}

    def _get_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(sent_value(parameters, "labwareDefinition", ""))
        if name:
            state = self._find_labware(name)
            catalog_entry = self.labware_definitions.get(name.casefold())
            if state is not None:
                definition = state.definition
            elif catalog_entry is not None:
                definition = catalog_entry[0]
            else:
                definition = self._synthetic_definition(name, "plate", 8, 12)
                self.labware_definitions[name.casefold()] = (definition, False)
            return {"labwareName": name, "definition": definition}
        return {
            "labware": {
                name: [definition["labwareClass"], definition]
                for name, (definition, _user_defined) in self.labware_definitions.items()
            }
        }

    def _add_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareDefinition", ""))
        definition = self._validate_definition(parameters.get("definition"))
        key = name.casefold()
        if key in self.labware_definitions:
            self._simulation_failure(
                "labware",
                "addLabwareDefinition",
                f"labware definition {name!r} already exists",
                6001,
            )
        self.labware_definitions[key] = (copy.deepcopy(definition), True)
        return {}

    def _update_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareDefinition", ""))
        definition = self._validate_definition(parameters.get("definition"))
        entry = self.labware_definitions.get(name.casefold())
        if entry is None:
            entry = (self._synthetic_definition(name, "plate", 8, 12), False)
            self.labware_definitions[name.casefold()] = entry
        if not entry[1]:
            self._simulation_failure(
                "labware",
                "updateLabwareDefinition",
                f"labware definition {name!r} is system-defined and read-only",
                6002,
            )
        self.labware_definitions[name.casefold()] = (copy.deepcopy(definition), True)
        return {}

    def _delete_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareDefinition", ""))
        entry = self.labware_definitions.pop(name.casefold(), None)
        if entry is not None and not entry[1]:
            self.labware_definitions[name.casefold()] = entry
            self._simulation_failure(
                "labware",
                "deleteLabwareDefinition",
                f"labware definition {name!r} is system-defined and read-only",
                6003,
            )
        return {}

    def _validate_definition(self, definition: Any) -> dict[str, Any]:
        if not isinstance(definition, dict):
            self._simulation_failure(
                "labware",
                "definition",
                "labware definition must be an object",
                6004,
            )
        missing = {"labwareClass", "dimensions", "containerGrids"} - definition.keys()
        if missing:
            self._simulation_failure(
                "labware",
                "definition",
                f"labware definition is missing required keys: {sorted(missing)}",
                6005,
            )
        return definition

    def _added_by_kind(self, kinds: set[str], count_key: str, list_key: str) -> Mapping[str, Any]:
        names = [state.name for state in self.labware.values() if state.kind in kinds]
        return {count_key: len(names), list_key: names}

    def _get_labware_location(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareName", ""))
        state = self._find_labware(name)
        return {
            "carrier": state.carrier if state is not None else "",
            "site": state.site if state is not None else "",
        }

    def _get_labware_on_carrier(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = str(parameters.get("carrier", ""))
        return {
            "labware": [
                {"labwareName": state.name, "labwareType": state.kind}
                for state in self.labware.values()
                if state.carrier == carrier
            ]
        }

    def _get_labware_coordinates(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        labware_name = str(parameters.get("labwareName", ""))
        well = parameters.get("well")
        state = self._find_labware(labware_name)
        coordinates = list(self._nominal_well_coordinates(state).values())
        if well is not None:
            match = next(
                (coordinate for coordinate in coordinates if coordinate["well"] == str(well)),
                {"well": str(well), "x": 0.0, "y": 0.0, "z": 200.0, "angle": 0.0},
            )
            return match
        if state is not None and state.kind in {"carrier", "tube_carrier"}:
            return {
                "x": 0.0,
                "y": 0.0,
                "z": 200.0,
                "angle": 0.0,
                "origin": {"x": 0.0, "y": 0.0, "z": 200.0, "angle": 0.0},
                "wells": None,
            }
        return {
            "origin": {"x": 0.0, "y": 0.0, "z": 200.0, "angle": 0.0},
            "wells": coordinates,
        }

    @staticmethod
    def _nominal_well_coordinates(state: OfflineLabwareState | None) -> dict[str, dict[str, Any]]:
        rows = state.rows if state is not None else 8
        columns = state.columns if state is not None else 12
        return {
            f"{chr(ord('A') + row)}{column}": {
                "well": f"{chr(ord('A') + row)}{column}",
                "x": 9.0 + (column - 1) * 9.0,
                "y": 9.0 + row * 9.0,
                "z": _NOMINAL_Z,
                "angle": 0.0,
            }
            for column in range(1, columns + 1)
            for row in range(rows)
        }

    def _require_labware(self, operation: str, name: str) -> OfflineLabwareState:
        state = self._find_labware(name)
        if state is None:
            self._simulation_failure("labware", operation, f"labware {name!r} not found", 6101)
        return state

    def _shift_labware(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        """Returns the requested offsets applied to the nominal origin.

        Offline-fidelity limitation: the simulator keeps no labware positions, so shifts do not compound and
        ``getLabwareCoordinates`` does not reflect them.
        """
        self._require_labware("shiftLabware", str(parameters["labwareName"]))
        return {
            "x": float(parameters["relativeX"]),
            "y": float(parameters["relativeY"]),
            "z": _NOMINAL_Z + float(parameters["relativeZ"]),
            "angle": float(parameters["relativeAngle"]),
        }

    def _tilt_labware(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        """Returns each well's nominal X/Y plus its deltas, with Z as the container base offset above the rack base.

        The rack base sits at the nominal origin Z. Offline-fidelity limitation: the simulator keeps no tilt state, so
        ``tiltDegrees`` and the pivot are echoed or ignored and ``getLabwareCoordinates`` does not reflect the tilt.
        """
        state = self._require_labware("tiltLabware", str(parameters["labwareName"]))
        nominal = self._nominal_well_coordinates(state)
        wells = []
        for delta in parameters["wells"]:
            base = nominal.get(delta["well"], {"x": 0.0, "y": 0.0, "z": _NOMINAL_Z, "angle": 0.0})
            wells.append(
                {
                    "well": delta["well"],
                    "x": base["x"] + float(delta["deltaX"]),
                    "y": base["y"] + float(delta.get("deltaY", 0.0)),
                    "z": _NOMINAL_Z + float(delta["deltaZ"]),
                    "angle": base["angle"],
                }
            )
        return {"labwareName": state.name, "tiltDegrees": float(parameters["tiltDegrees"]), "wells": wells}

    def _occupied_tracks(self) -> list[int]:
        tracks: set[int] = set()
        for state in self.labware.values():
            location = self.labware_locations.get(state.name)
            if location is None or not location[0].startswith("track-"):
                continue
            suffix = location[0].removeprefix("track-")
            if suffix.lstrip("-").isdigit():
                tracks.add(int(suffix))
        return sorted(tracks)

    def _carrier_sites(
        self,
        parameters: Mapping[str, Any],
        *,
        available: bool,
    ) -> Mapping[str, Any]:
        carrier = str(parameters.get("carrier", ""))
        state = self._find_labware(carrier)
        if state is None or state.kind == "tube_carrier":
            return {"availableSites": []} if available else {"usedSites": []}
        child_sites = {
            item.site
            for item in self.labware.values()
            if item.carrier.casefold() == carrier.casefold()
        }
        all_sites = [str(site) for site in range(1, 6)]
        if available:
            return {"availableSites": [site for site in all_sites if site not in child_sites]}
        return {
            "usedSites": [
                {
                    "site": site,
                    "labwareCount": sum(
                        item.carrier.casefold() == carrier.casefold() and item.site == site
                        for item in self.labware.values()
                    ),
                }
                for site in sorted(child_sites)
            ]
        }

    def _labware_positions(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(parameters.get("labwareName", ""))
        state = self._find_labware(name)
        positions = list(state.wells) if state is not None else []
        return {name.lower(): {"count": len(positions), "positions": positions}}

    def _top_labware(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = str(parameters.get("carrierId", ""))
        site = str(parameters.get("site", ""))
        matches = [
            state
            for state in self.labware.values()
            if state.carrier.casefold() == carrier.casefold() and state.site == site
        ]
        if not matches:
            return {"labwareId": "", "type": ""}
        top = matches[-1]
        return {"labwareId": top.name, "type": top.kind}

    def _get_transport_tool(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        candidates = list(self.layout_transport_tools.items())
        if "toolId" in parameters:
            candidates = [item for item in candidates if item[0] == int(parameters["toolId"])]
        elif "is1mL" in parameters:
            candidates = [
                item
                for item in candidates
                if item[1]["is1mL"] is bool(parameters["is1mL"])
            ]
        elif "isQCG" in parameters:
            candidates = [
                item
                for item in candidates
                if item[1]["isQCG"] is bool(parameters["isQCG"])
            ]
        if not candidates:
            return {
                "transportToolID": 0,
                "labwareName": "",
                "transportToolPositions": {"count": 0, "positions": []},
            }
        tool_id, tool = candidates[0]
        return {
            "transportToolID": tool_id,
            "labwareName": tool["labwareName"],
            "transportToolPositions": {
                "count": len(tool["positions"]),
                "positions": tool["positions"],
            },
        }

    def _current_layout(self) -> dict[str, Any]:
        carrier_tracking: dict[str, dict[str, dict[str, Any]]] = {}
        for state in self.labware.values():
            if not state.carrier or not state.site:
                continue
            sites = carrier_tracking.setdefault(state.carrier, {})
            entry = sites.setdefault(state.site, {"labware": []})
            entry["labware"].append({"ID": state.name})
        return {
            "Layout": {"simulated": True},
            "Carriers": {
                state.name: state.definition
                for state in self.labware.values()
                if state.kind in {"carrier", "tube_carrier"}
            },
            "Racks": {
                state.name: state.definition
                for state in self.labware.values()
                if state.kind not in {"carrier", "tube_carrier"}
            },
            "Lids": {},
            "Containers": {},
            "LayoutTracking": {},
            "CarrierTracking": carrier_tracking,
            "TipCounterTracking": {
                pool: {"available": self.tip_pool_counts.get(pool, 0)}
                for pool in self.tip_pool_counts
            },
            "ToolTracking": dict(self.layout_transport_tools),
            "TipSupportTracking": {},
            "ModelManifest": {},
            "TaughtLocations": {},
        }

    def _import_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(
            parameters.get("labwareDefinition")
            or PureWindowsPath(str(parameters.get("labwarePath", ""))).stem
            or "ImportedLabware"
        )
        definition = self._synthetic_definition(name, "plate", 8, 12)
        self.labware_definitions[name.casefold()] = (definition, True)
        return {
            "message": f"Imported {name}",
            "definition": definition,
            "labwareName": name,
            "models": {
                "converted": [],
                "alreadyPresent": [],
                "missing": [],
                "failed": [],
                "modelsPath": "",
                "definitionUpdated": False,
            },
        }

    def _find_labware(self, name: str) -> OfflineLabwareState | None:
        return self.labware.get(name.casefold())

    def _new_labware_name(self, operation: str, parameters: Mapping[str, Any]) -> str:
        # addTipSupport has no labwareName field, so read the keys that were sent rather than the model's.
        if labware_name := sent_value(parameters, "labwareName"):
            return str(labware_name).lower()
        self.labware_name_counter += 1
        return f"{operation.removeprefix('add').lower()}_{self.labware_name_counter}"

    @staticmethod
    def _grid_size(kind: str, definition: str) -> tuple[int, int]:
        lowered = definition.lower()
        if kind == "reservoir":
            return 1, 1
        if kind == "tip_rack":
            if "384" in lowered:
                return 16, 24
            return 8, 12
        if kind == "tube_carrier":
            if "16" in lowered:
                return 1, 16
            if "24" in lowered:
                return 1, 24
            return 1, 32
        if kind == "plate":
            if "1536" in lowered:
                return 32, 48
            if "384" in lowered:
                return 16, 24
            if "24" in lowered:
                return 4, 6
            if "12" in lowered:
                return 3, 4
            if "6" in lowered and "96" not in lowered:
                return 2, 3
            return 8, 12
        return 1, 1

    @staticmethod
    def _tip_type_for_definition(definition: str) -> int:
        lowered = definition.lower()
        if "384" in lowered:
            return 4
        if "5ml" in lowered or "5 ml" in lowered or "4ml" in lowered:
            return 3
        if "1000" in lowered or "1ml" in lowered:
            return 1
        if "50ul" in lowered or "50 ul" in lowered:
            return 2
        return 0

    @staticmethod
    def _synthetic_definition(name: str, kind: str, rows: int, columns: int) -> dict[str, Any]:
        numeric = kind in {"reservoir", "tube_carrier", "tip_rack", "carrier"}
        opening_diameter = 11.0 if kind == "plate" else 7.0
        return {
            "$schema": "urn:hamilton:schemas:microlab:labware:v1",
            "id": f"hamilton:offline:{name.lower().replace(' ', '_')}",
            "schemaVersion": "1.0.0",
            "displayName": name,
            "description": "Offline simulator generated labware definition",
            "labwareClass": kind,
            "dimensions": {"x": 127.0, "y": 86.0, "z": 20.0},
            "containerGrids": {
                "default": {
                    "columns": columns,
                    "rows": rows,
                    "columnPitch": 9.0,
                    "rowPitch": 9.0,
                    "iterationOrder": "column_major",
                    "firstContainerCenter": {"x": 9.0, "y": 9.0, "z": 0.0},
                    "namingConvention": {
                        "rowStyle": "numeric" if numeric else "alpha",
                        "columnStyle": "numeric",
                        "format": "[col]" if numeric else "[row][col]",
                    },
                    "containerDefinition": {
                        "openingDimensions": {
                            "shape": "circle",
                            "diameter": opening_diameter,
                        },
                        "totalDepth": 15.0,
                        "maxPipettingDepth": 0.1,
                        "bottomWallThickness": 0.1,
                        "volumeModel": {
                            "segments": [
                                {
                                    "type": "cylinder",
                                    "height": 15.0,
                                    "diameter": opening_diameter,
                                }
                            ]
                        },
                        "liquidDetection": {
                            "supportsLLD": True,
                            "liquidSeekingStartHeight": 15.0,
                        },
                    },
                }
            },
        }
