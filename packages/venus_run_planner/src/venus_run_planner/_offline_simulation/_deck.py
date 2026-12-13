"""Deck layout, labware, and tip-pool offline simulation.

Provisional policies, pending a VENUS capture:

- ``setTipCounter`` failures (a tip rule broken, or a malformed ``availableTips``) return code 6120, a placeholder.
  The tip model is unchanged.
- Saved decks, pending capture V-F4: ``saveDeck`` or ``setSavedDeck`` on an existing name without ``overwrite``
  fails with the placeholder code 6101; ``getSavedDeck`` of an unknown name fails with 6102. ``loadDeck`` or
  ``deleteSavedDeck`` of a name the simulator never saved (and ``loadDeck(previous=True)`` with nothing saved)
  changes nothing, returns an empty reply and warns with ``OfflineFidelityWarning`` in strict and non-strict mode:
  the name is most likely a VENUS deck file on disk that the simulator cannot see (``StarClient(deck_name=...)``).
  ``previous`` loads the most recently saved deck; saving again under an existing name makes it the most recent.
- ``setTipCounter`` listing a rack that is not in the pool: a pool with no real racks gets its virtual rack rebuilt
  with the listed tip count; a pool with real racks fills that many slots from the front.
"""

from __future__ import annotations

import copy
import re
import warnings
from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any

from venus_run_planner._offline_simulation._common import (
    SimulationSupportMixin,
    labware_grid,
    labware_wells,
)
from venus_run_planner._offline_simulation._deck_model import (
    CARRIER_KINDS,
    ERR_INVALID_PLACEMENT,
    ERR_LABWARE_NOT_FOUND,
    DeckRuleError,
    LabwareItem,
    Site,
    Track,
    labware_key,
)
from venus_run_planner._offline_simulation._requests import OfflineFidelityWarning, sent_value
from venus_run_planner._offline_simulation._snapshot import DeckScene
from venus_run_planner._offline_simulation._tip_model import TipRuleError, virtual_rack_name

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
_ERR_TIP_COUNTER = 6120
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
            return {"labwareTypes": sorted({item.kind for item in self.deck.items()})}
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
            occupied = self.deck.occupied_tracks()
            return {
                "tracksAvailable": [track for track in range(1, self.deck.track_count + 1) if track not in occupied]
            }
        if action == "status.getOccupiedTracks":
            return {"tracksOccupied": self.deck.occupied_tracks()}
        if action == "status.isTrackOccupied":
            return {"isOccupied": int(parameters.get("trackId", 0)) in self.deck.occupied_tracks()}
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
            self._snapshot_deck(name)
            return {}
        if operation == "saveDeck":
            name = str(parameters.get("name", ""))
            if name in self.saved_decks and not bool(parameters.get("overwrite", False)):
                self._simulation_failure("deck", "saveDeck", f'saved deck "{name}" already exists', 6101)
            self._snapshot_deck(name)
            self.saved_layouts[name] = self._current_layout()
            return {}
        if operation == "loadDeck":
            if parameters.get("previous", False):
                name = next(reversed(self.saved_decks), "")
            else:
                name = str(parameters.get("deck") or "")
            if name not in self.saved_decks:
                self._warn_unknown_saved_deck(name)
                return {}
            self.saved_decks[name].restore(self)
            self._reconcile_held_state()
            self._forget_origins_of_missing_racks()
            return {}
        if operation == "deleteSavedDeck":
            name = str(parameters.get("name", ""))
            if name not in self.saved_decks:
                self._warn_unknown_saved_deck(name)
                return {}
            del self.saved_decks[name]
            self.saved_layouts.pop(name, None)
            return {}
        if operation == "importDeck":
            self.labware_name_counter += 1
            name = f"imported_carrier_{self.labware_name_counter}"
            with self._deck_rules("deck", "importDeck"):
                self.deck.add(self._new_item(name, "carrier"))
            return {"carriersAdded": [{"labwareName": name, "leftTrack": 1}]}
        if operation == "getRackIdsFromDeck":
            carrier_filter = {labware_key(str(carrier)) for carrier in parameters.get("carrierFilter") or []}
            return {
                "racksFound": {
                    item.name: {
                        "file": f"offline://{item.name}.rck",
                        "x": 0.0,
                        "y": 0.0,
                        "z": 0.0,
                        "angle": 0.0,
                    }
                    for item in self.deck.items()
                    if item.kind not in CARRIER_KINDS
                    and (not carrier_filter or self._carrier_key_of(item) in carrier_filter)
                }
            }
        if operation == "importRackAsSite":
            return {
                "siteAdded": str(
                    parameters.get("siteName") or parameters["targetLabwareName"]
                )
            }
        return None

    def _warn_unknown_saved_deck(self, name: str) -> None:
        warnings.warn(
            f'saved deck "{name}" not known to the simulator; deck left unchanged',
            OfflineFidelityWarning,
            stacklevel=2,
        )

    def _snapshot_deck(self, name: str) -> None:
        self.saved_decks.pop(name, None)
        self.saved_decks[name] = DeckScene.capture(self)

    def _add_labware(self, operation: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        kind = _LABWARE_ADD_KINDS[operation]
        name = self._new_labware_name(operation, parameters)
        definition = str(sent_value(parameters, "labwareDefinition", ""))
        item = self._new_item(name, kind, definition)
        carrier = str(sent_value(parameters, "carrier", ""))
        with self._deck_rules("labware", operation):
            if kind in CARRIER_KINDS:
                left_track = sent_value(parameters, "leftTrack")
                self.deck.add(item, None if left_track is None else Track(int(left_track)))
            else:
                site = Site(carrier, str(sent_value(parameters, "site", ""))) if carrier else None
                self.deck.add(item, site)
                if kind == "tip_rack":
                    self.tips.add_rack(
                        str(sent_value(parameters, "tipPool") or f"{name}_tips"),
                        item.name,
                        self._tip_type_for_definition(definition),
                        labware_wells(item),
                    )
                if operation == "addLiddedPlate":
                    lid = self._new_item(
                        str(sent_value(parameters, "lidName") or f"{name}_lid"),
                        "lid",
                        str(sent_value(parameters, "lidDefinition", "Nunc_Lid")),
                    )
                    self.deck.add(lid, site)
                    return {"labwareName": name, "lidName": lid.name}

        if kind == "tip_rack":
            tip_pool = str(sent_value(parameters, "tipPool") or f"{name}_tips")
            tip_type = self._tip_type_for_definition(definition)
            rows, columns = labware_grid(item)
            total = rows * columns
            return {
                "totalTips": total,
                "tipPoolName": tip_pool,
                "labwareName": name,
                "tipType": tip_type,
            }
        return {"labwareName": name}

    def _add_ntr(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        count = int(parameters.get("stack", 1))
        base = self._new_labware_name("addNTR", parameters)
        definition = str(parameters.get("labwareDefinition", ""))
        names = [f"{base}_{index:04d}" for index in range(1, count + 1)]
        tip_pool = str(parameters.get("tipPool") or f"{base}_tips")
        tip_type = self._tip_type_for_definition(definition)
        carrier = str(parameters.get("carrier", ""))
        site = Site(carrier, str(parameters.get("site", ""))) if carrier else None
        with self._deck_rules("labware", "addNTR"):
            for name in names:
                item = self._new_item(name, "tip_rack", definition)
                self.deck.add(item, site)
                self.tips.add_rack(tip_pool, item.name, tip_type, labware_wells(item))
        rows, columns = self._grid_size("tip_rack", definition)
        tips_per_rack = rows * columns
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
        with self._deck_rules("labware", "removeLabware"):
            removed = self.deck.remove(str(parameters.get("labwareName", "")))
        removed_keys = {item.key for item in removed}
        for tool, state in self.transport_tools.items():
            if state.held_labware is not None and labware_key(state.held_labware) in removed_keys:
                self._clear_transport(tool)
        for item in removed:
            self.tips.remove_rack(item.name)
            self._forget_tip_origins(item.name)
            self.barcodes.pop(item.name, None)
            for tracked in (self.tracked_barcodes, self.well_volumes):
                for key in [key for key in tracked if labware_key(key[0]) == item.key]:
                    del tracked[key]
        return {"labwareRemoved": [item.name for item in removed]}

    def _move_carrier(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        with self._deck_rules("labware", "moveCarrier"):
            item = self.deck.require(str(parameters.get("labwareName", "")))
            self.deck.place(item.name, Track(int(parameters["leftTrack"])))
        return {"message": f"Moved {item.name}"}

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
            self.tips.ensure_pool(tip_pool, 96, 0)
            self.tips.reset(tip_pool)
            return {}
        if operation == "setTipCounter":
            self._set_tip_counter(tip_pool, parameters.get("availableTips", []))
            return {}
        if operation == "getTipCounter":
            return self._tip_counter(tip_pool)
        if operation == "getTipCounters":
            return {"tipCounterNames": sorted(self.tips.pool_names())}
        if operation == "getAvailableTips":
            return {
                "totalAvailableTips": self._available_count(tip_pool),
                "availableTips": self._tip_racks_payload(self._available_tips(tip_pool)),
            }
        if operation == "getEmptyTips":
            return {
                "totalEmptyTips": self._empty_count(tip_pool),
                "emptyTips": self._tip_racks_payload(self._empty_tips(tip_pool)),
            }
        if operation == "getMissingRacks":
            return {"missingRacks": []}
        if operation == "showTipCounters":
            requested = parameters.get("tipPools")
            names = requested if isinstance(requested, list) else sorted(self.tips.pool_names())
            return {"tipCounters": [self._tip_counter_summary(name) for name in names]}
        if operation == "showTipCounter":
            return {
                "totalAvailableTips": self._available_count(tip_pool),
                "availableTips": self._tip_racks_summary(tip_pool),
                "missingRacks": [],
                "cancelSelected": False,
            }
        if operation in {"startLogging", "stopLogging"}:
            self.tip_pool_logging = operation == "startLogging"
            return {}
        return None

    def _tip_counter(self, tip_pool: str) -> Mapping[str, Any]:
        known = self.tips.has_pool(tip_pool)
        tip_type = self.tips.tip_type(tip_pool) if known else 0
        return {
            "totalAvailableTips": self._available_count(tip_pool),
            "totalEmptyTips": self._empty_count(tip_pool),
            "totalConsumedTips": self.tips.consumed_count(tip_pool) if known else 0,
            "availableTips": self._tip_racks_payload(self._available_tips(tip_pool)),
            "emptyTips": self._tip_racks_payload(self._empty_tips(tip_pool)),
            "missingRacks": [],
            "tipType": tip_type,
            "tipTypeId": str(tip_type),
        }

    def _tip_counter_summary(self, tip_pool: str) -> Mapping[str, Any]:
        return {
            "tipCounter": tip_pool,
            "totalAvailableTips": self._available_count(tip_pool),
            "availableTips": self._tip_racks_summary(tip_pool),
            "missingRacks": [],
        }

    def _set_tip_counter(self, tip_pool: str, available_tips: object) -> None:
        listed = self._parse_available_tips(available_tips)
        if not listed and not self.tips.has_pool(tip_pool):
            return
        before = self.tips.clone()
        try:
            self._apply_tip_counter(tip_pool, listed)
        except TipRuleError as err:
            self.tips.restore(before)
            self._simulation_failure("tipPool", "setTipCounter", err.message, _ERR_TIP_COUNTER)

    def _parse_available_tips(self, available_tips: object) -> dict[str, list[str]]:
        if not isinstance(available_tips, list):
            self._simulation_failure("tipPool", "setTipCounter", "availableTips must be a list", _ERR_TIP_COUNTER)
        listed: dict[str, list[str]] = {}
        for entry in available_tips:
            if not isinstance(entry, Mapping):
                self._simulation_failure(
                    "tipPool", "setTipCounter", "availableTips entries must be objects", _ERR_TIP_COUNTER
                )
            for name, state in entry.items():
                positions = (state.get("positions") or []) if isinstance(state, Mapping) else None
                if not isinstance(positions, list) or not all(isinstance(well, str) for well in positions):
                    self._simulation_failure(
                        "tipPool",
                        "setTipCounter",
                        f"tip rack {name!r} needs a list of position strings",
                        _ERR_TIP_COUNTER,
                    )
                merged = listed.setdefault(str(name), [])
                merged.extend(well for well in dict.fromkeys(positions) if well not in merged)
        return listed

    def _apply_tip_counter(self, tip_pool: str, listed: dict[str, list[str]]) -> None:
        known = self.tips.has_pool(tip_pool)
        # An empty ``listed`` passes ``all`` on purpose: an empty list empties the pool.
        if known and all(self.tips.has_rack(name) and self.tips.rack(name).pool == tip_pool for name in listed):
            self.tips.set_available(tip_pool, listed)
            return
        total = sum(len(wells) for wells in listed.values())
        if known and any(not rack.virtual for rack in self.tips.racks_in(tip_pool)):
            self.tips.set_count(tip_pool, total)
            return
        capacity = max(self.tips.capacity(tip_pool) if known else 0, total)
        tip_type = self.tips.tip_type(tip_pool) if known else 0
        self.tips.remove_rack(virtual_rack_name(tip_pool))
        self.tips.ensure_pool(tip_pool, capacity, tip_type, total)

    def _available_count(self, tip_pool: str) -> int:
        return self.tips.available_count(tip_pool) if self.tips.has_pool(tip_pool) else 0

    def _empty_count(self, tip_pool: str) -> int:
        return sum(len(wells) for wells in self._empty_tips(tip_pool).values())

    def _available_tips(self, tip_pool: str) -> dict[str, list[str]]:
        return self.tips.available(tip_pool) if self.tips.has_pool(tip_pool) else {}

    def _empty_tips(self, tip_pool: str) -> dict[str, list[str]]:
        return self.tips.empty(tip_pool) if self.tips.has_pool(tip_pool) else {}

    def _tip_racks_payload(self, racks: Mapping[str, list[str]]) -> list[dict[str, dict[str, Any]]]:
        return [
            {name: {"count": len(wells), "positions": wells}}
            for name, wells in racks.items()
            if wells and not self.tips.rack(name).virtual
        ]

    def _tip_racks_summary(self, tip_pool: str) -> dict[str, dict[str, Any]]:
        payload = self._tip_racks_payload(self._available_tips(tip_pool))
        return {name: state for entry in payload for name, state in entry.items()}

    def _get_labware_params(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        item = self._require_labware("getLabwareParamsFromID", str(parameters.get("labwareName", "")))
        return {"labwareName": item.name, "definition": item.definition}

    def _get_labware_definition(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(sent_value(parameters, "labwareDefinition", ""))
        if name:
            item = self.deck.get(name)
            catalog_entry = self.labware_definitions.get(name.casefold())
            if item is not None:
                definition = item.definition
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
        names = [item.name for item in self.deck.of_kind(*kinds)]
        return {count_key: len(names), list_key: names}

    def _get_labware_location(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        item = self._require_labware("getLabwareLocation", str(parameters.get("labwareName", "")), prefix="status")
        carrier, site = self.deck.location(item.name) or ("", "")
        return {"carrier": carrier, "site": site}

    def _get_labware_on_carrier(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = self._require_labware("getLabwareOnCarrier", str(parameters.get("carrier", "")), prefix="status")
        with self._deck_rules("status", "getLabwareOnCarrier"):
            sites = self.deck.sites(carrier.name)
        return {
            "labware": [
                {"labwareName": item.name, "labwareType": item.kind}
                for site in sites
                for item in self.deck.stack(carrier.name, site)
            ]
        }

    def _carrier_key_of(self, item: LabwareItem) -> str | None:
        location = self.deck.location(item.name)
        return None if location is None else labware_key(location[0])

    def _get_labware_coordinates(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        well = parameters.get("well")
        state = self._require_labware(
            "getLabwareCoordinates", str(parameters.get("labwareName", "")), prefix="status"
        )
        nominal = self._nominal_well_coordinates(state)
        coordinates = list(nominal.values())
        if well is not None:
            if str(well) not in nominal:
                self._simulation_failure(
                    "status",
                    "getLabwareCoordinates",
                    f"labware {state.name!r} has no well {str(well)!r}",
                    ERR_LABWARE_NOT_FOUND,
                )
            return nominal[str(well)]
        if state.kind in CARRIER_KINDS:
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
    def _nominal_well_coordinates(item: LabwareItem) -> dict[str, dict[str, Any]]:
        rows = labware_grid(item)[0]
        coordinates: dict[str, dict[str, Any]] = {}
        for index, well in enumerate(labware_wells(item)):
            column, row = divmod(index, rows)
            coordinates[well] = {
                "well": well,
                "x": 9.0 + column * 9.0,
                "y": 9.0 + row * 9.0,
                "z": _NOMINAL_Z,
                "angle": 0.0,
            }
        return coordinates

    def _require_labware(self, operation: str, name: str, *, prefix: str = "labware") -> LabwareItem:
        with self._deck_rules(prefix, operation):
            return self.deck.require(name)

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

    def _carrier_sites(
        self,
        parameters: Mapping[str, Any],
        *,
        available: bool,
    ) -> Mapping[str, Any]:
        operation = "getAvailableCarrierSites" if available else "getOccupiedCarrierSites"
        carrier = self._require_labware(operation, str(parameters.get("carrier", "")), prefix="status")
        with self._deck_rules("status", operation):
            stacks = {site: self.deck.stack(carrier.name, site) for site in self.deck.sites(carrier.name)}
        if available:
            return {"availableSites": [site for site, stack in stacks.items() if not stack]}
        return {
            "usedSites": [{"site": site, "labwareCount": len(stack)} for site, stack in stacks.items() if stack]
        }

    def _labware_positions(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        item = self._require_labware("getLabwarePositions", str(parameters.get("labwareName", "")), prefix="status")
        positions = list(labware_wells(item))
        return {item.name: {"count": len(positions), "positions": positions}}

    def _top_labware(self, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        carrier = self._require_labware("getTopLabware", str(parameters.get("carrierId", "")), prefix="status")
        site = str(parameters.get("site", ""))
        with self._deck_rules("status", "getTopLabware"):
            if site not in self.deck.sites(carrier.name):
                raise DeckRuleError(f"carrier {carrier.name!r} has no site {site!r}", ERR_INVALID_PLACEMENT)
        top = self.deck.top(carrier.name, site)
        if top is None:
            return {"labwareId": "", "type": ""}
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
        for carrier in self.deck.of_kind(*CARRIER_KINDS):
            for site in self.deck.sites(carrier.name):
                if stack := self.deck.stack(carrier.name, site):
                    carrier_tracking.setdefault(carrier.name, {})[site] = {
                        "labware": [{"ID": item.name} for item in stack]
                    }
        return {
            "Layout": {"simulated": True},
            "Carriers": {item.name: item.definition for item in self.deck.of_kind(*CARRIER_KINDS)},
            "Racks": {item.name: item.definition for item in self.deck.items() if item.kind not in CARRIER_KINDS},
            "Lids": {},
            "Containers": {},
            "LayoutTracking": {},
            "CarrierTracking": carrier_tracking,
            "TipCounterTracking": {
                pool: {"available": self.tips.available_count(pool)}
                for pool in self.tips.pool_names()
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

    def _add_initial_labware(self, locations: Mapping[str, tuple[str, str]]) -> None:
        """Place the labware of the ``labware_locations=`` constructor argument, adding what the deck lacks."""
        for name, (carrier, site) in locations.items():
            try:
                if carrier not in self.deck:
                    self.deck.add(self._new_item(carrier, "carrier", carrier))
                if name not in self.deck:
                    self.deck.add(self._new_item(name, "plate"))
                self.deck.place(name, Site(carrier, site))
            except DeckRuleError as err:
                raise ValueError(f"labware_locations entry {name!r}: {err.message}") from err

    def _new_item(self, name: str, kind: str, definition: str = "") -> LabwareItem:
        rows, columns = self._grid_size(kind, definition)
        synthetic = self._synthetic_definition(name, kind, rows, columns)
        if kind in CARRIER_KINDS:
            # Provisional (V-F1/A6): the real site count and track width come from the carrier definition.
            site_count = 0 if kind == "tube_carrier" else self._carrier_site_count(definition)
            synthetic["sites"] = [str(site) for site in range(1, site_count + 1)]
            synthetic["trackWidth"] = 1
        return LabwareItem(name=name, kind=kind, definition=synthetic)

    @staticmethod
    def _carrier_site_count(definition: str) -> int:
        match = re.search(r"_[LP](\d+)", definition)
        return int(match.group(1)) if match else 5

    def _new_labware_name(self, operation: str, parameters: Mapping[str, Any]) -> str:
        # addTipSupport has no labwareName field, so read the keys that were sent rather than the model's.
        if labware_name := sent_value(parameters, "labwareName"):
            return str(labware_name)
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
