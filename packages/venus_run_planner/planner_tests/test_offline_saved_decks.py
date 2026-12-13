"""Saved-deck lifecycle of the offline simulator (spec T1 SAVE-LOAD, gap G-08)."""

from __future__ import annotations

from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner._offline_simulation._snapshot import SimulatorSnapshot
from venus_run_planner.offline import OfflineFidelityWarning, OfflineVenus

RACK = "Tip_Rack_300uL"


def _setup(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
    star.add_carrier("TipCarrier", 1, labware_id="Carrier")
    star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackA")


def _pickup(star: StarClient, channels: list[int]) -> None:
    star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": channels, "tipPool": "Tips"})


def _deck(star: StarClient, operation: str, **parameters: object) -> dict:
    return dict(star.send_command("Instrument", f"deck.{operation}", parameters).return_parameters)


def _available(star: StarClient) -> int:
    return star.tip_pool_get_tip_counter("Tips").return_parameters.total_available_tips


def _saved_names(star: StarClient) -> list[str]:
    return _deck(star, "getSavedDecks")["savedDecks"]


def test_load_restores_the_whole_scene_but_not_the_library() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        offline.set_well_volume("Plate", "A1", 55.0)
        offline.barcodes["Plate"] = "BC1"
        offline.tracked_barcodes[("Plate", "A1")] = "TUBE1"
        full = _available(star)
        _deck(star, "saveDeck", name="first")
        scene = SimulatorSnapshot.capture(offline).scene

        star.iswap_get_labware(labware_name="Plate", grip_height_above_bottom=5.0)
        assert offline.get_transport("transport.iswap").held_labware == "Plate"
        _pickup(star, [1, 2])
        assert _available(star) == full - 2
        offline.set_well_volume("Plate", "A1", 1.0)
        offline.barcodes["Plate"] = "BC2"
        offline.tracked_barcodes.clear()
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Extra")
        _deck(star, "saveDeck", name="second")
        offline.get_channel(1).z = 9.0
        offline.teaching_x = 4.0
        offline.labware_name_counter = 7

        _deck(star, "loadDeck", deck="first")

        assert SimulatorSnapshot.capture(offline).scene == scene
        assert _available(star) == full
        assert offline.get_labware_location("Plate") == ("Source", "1")
        assert "Extra" not in offline.deck
        assert offline.get_transport("transport.iswap").held_labware is None
        assert offline.get_well_volume("Plate", "A1") == 55.0
        assert offline.get_channel(1).z == 9.0
        assert offline.teaching_x == 4.0
        assert offline.labware_name_counter == 7
        assert _saved_names(star) == ["first", "second"]
        assert set(_saved_names(star)) == set(offline.saved_layouts)


def test_load_restores_a_held_labware() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.iswap_get_labware(labware_name="Plate", grip_height_above_bottom=5.0)
        _deck(star, "saveDeck", name="holding")
        star.iswap_put_labware(carrier="Source", site="2")

        _deck(star, "loadDeck", deck="holding")

        assert offline.get_transport("transport.iswap").held_labware == "Plate"


def test_load_restores_the_transport_state_exactly() -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        star.iswap_get_labware(labware_name="Plate", grip_height_above_bottom=5.0, offset_grip=2.5)
        _deck(star, "saveDeck", name="holding")
        star.iswap_put_labware(carrier="Source", site="2")

        _deck(star, "loadDeck", deck="holding")

        holding = star.iswap_is_holding_labware().return_parameters.model_dump(by_alias=True)
        assert holding.get("isHoldingPlate", holding.get("is_holding_labware")) is True
        assert (holding["carrier"], holding["site"], holding["offsetGrip"]) == ("Source", "1", 2.5)
        with pytest.warns(OfflineFidelityWarning):
            star.send_command("Instrument", "transport.iswap.returnLabware", {})
        assert offline.get_labware_location("Plate") == ("Source", "1")


def test_load_of_a_scene_with_nothing_held_clears_grip_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        transport = offline.get_transport("transport.iswap")
        transport.parked = True
        _deck(star, "saveDeck", name="empty")
        star.iswap_get_labware(labware_name="Plate", grip_height_above_bottom=5.0, offset_grip=2.5)
        transport.parked = False

        _deck(star, "loadDeck", deck="empty")

        assert offline.get_transport("transport.iswap") is transport
        assert (transport.held_labware, transport.origin, transport.offset_grip, transport.parked) == (
            None,
            None,
            0.0,
            True,
        )


def test_saved_scene_is_independent_of_the_live_maps() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        offline.set_well_volume("Plate", "A1", 10.0)
        offline.barcodes["Plate"] = "BC1"
        offline.tracked_barcodes[("Plate", "A1")] = "T1"
        _deck(star, "saveDeck", name="d")
        for _ in range(2):
            offline.set_well_volume("Plate", "A1", 99.0)
            offline.set_well_volume("Plate", "B1", 5.0)
            offline.barcodes["Plate"] = "OTHER"
            offline.tracked_barcodes[("Plate", "A1")] = "OTHER"
            offline.tracked_barcodes[("Plate", "B1")] = "OTHER"

            _deck(star, "loadDeck", deck="d")

            assert offline.get_well_volume("Plate", "A1") == 10.0
            assert offline.get_well_volume("Plate", "B1") is None
            assert offline.barcodes["Plate"] == "BC1"
            assert dict(offline.tracked_barcodes.items()) == {("Plate", "A1"): "T1"}


def test_library_order_survives_a_failed_command() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _deck(star, "saveDeck", name="a")
        _deck(star, "saveDeck", name="b")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Extra")
        _deck(star, "saveDeck", name="a", overwrite=True)
        star.remove_labware("Extra")

        def boom(command: Any) -> Any:
            offline.saved_decks.pop("a")
            offline.saved_decks["a"] = offline.saved_decks["b"]
            raise KeyError("boom")

        original = offline._dispatch
        offline._dispatch = boom  # type: ignore[method-assign]
        with pytest.raises(KeyError):
            offline._simulate({"category": "Instrument", "action": "x.y", "parameters": {}})
        offline._dispatch = original  # type: ignore[method-assign]

        assert list(offline.saved_decks) == ["b", "a"]
        _deck(star, "loadDeck", previous=True)
        assert "Extra" in offline.deck


def test_save_without_overwrite_fails_and_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _deck(star, "saveDeck", name="d")
        _pickup(star, [1])
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="already exists"):
            _deck(star, "saveDeck", name="d")

        assert SimulatorSnapshot.capture(offline) == before


def test_overwrite_replaces_both_views() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        full = _available(star)
        _deck(star, "saveDeck", name="d")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Extra")
        _pickup(star, [1])
        _deck(star, "saveDeck", name="d", overwrite=True)
        star.remove_labware("Extra")

        _deck(star, "loadDeck", deck="d")

        assert "Extra" in offline.deck
        assert _available(star) == full - 1
        layout = _deck(star, "getSavedDeck", layoutName="d")
        assert "Extra" in str(layout)


@pytest.mark.parametrize(
    ("operation", "parameters"),
    [
        ("loadDeck", {"deck": "nope"}),
        ("loadDeck", {"previous": True}),
        ("deleteSavedDeck", {"name": "nope"}),
    ],
)
@pytest.mark.parametrize("strict", [True, False])
def test_unknown_saved_deck_warns_and_changes_nothing(operation: str, parameters: dict, strict: bool) -> None:
    with OfflineVenus(strict=strict) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        before = SimulatorSnapshot.capture(offline)

        with pytest.warns(OfflineFidelityWarning, match="not known to the simulator"):
            assert _deck(star, operation, **parameters) == {}

        assert SimulatorSnapshot.capture(offline) == before


def test_delete_removes_both_views() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _deck(star, "saveDeck", name="a")
        _deck(star, "saveDeck", name="b")

        _deck(star, "deleteSavedDeck", name="a")

        assert _saved_names(star) == ["b"]
        assert list(offline.saved_layouts) == ["b"]
        with pytest.raises(VenusCommandFailedError, match="not found"):
            _deck(star, "getSavedDeck", layoutName="a")


def test_previous_loads_the_most_recently_saved_deck() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        assert _deck(star, "getPreviousDeck")["deckAvailable"] is False
        _deck(star, "saveDeck", name="old")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Extra")
        _deck(star, "saveDeck", name="new")
        star.remove_labware("Extra")
        _deck(star, "saveDeck", name="old", overwrite=True)
        star.add_plate("Nun_96_Fl", "Source", "3", plate_id="Other")

        assert _deck(star, "getPreviousDeck")["deckAvailable"] is True
        _deck(star, "loadDeck", previous=True)

        assert "Other" not in offline.deck
        assert "Extra" not in offline.deck


def test_set_saved_deck_and_save_deck_keep_both_views_consistent() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _deck(star, "saveDeck", name="a")
        _deck(star, "setSavedDeck", LayoutName="b", Layout={})

        assert _saved_names(star) == ["a", "b"]
        assert set(offline.saved_layouts) == {"a", "b"}
        _deck(star, "getSavedDeck", layoutName="b")


def test_load_forgets_tip_origins_on_racks_missing_from_the_restored_deck() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("TipCarrier", 1, labware_id="Carrier")
        _deck(star, "saveDeck", name="no_rack")
        star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackR")
        position = {"labwareId": "RackR", "wellId": "E5"}
        star.send_command(
            "Instrument", "channels.1mL.tipPickup", {"channels": [1], "tipPool": "Tips", "positions": [position]}
        )
        assert offline.get_channel(1).pickup_position == ("RackR", "E5")

        _deck(star, "loadDeck", deck="no_rack")

        assert offline.get_channel(1).tip_loaded is True
        assert offline.get_channel(1).pickup_position is None
        star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackR")
        offline.tips.take_positions([("RackR", "A1")])
        star.send_command("Instrument", "channels.1mL.tipEject", {"channels": [1], "ejectMode": "return"})

        assert offline.tips.rack("RackR").empty_wells() == []
