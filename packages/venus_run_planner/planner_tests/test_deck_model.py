"""Unit tests for the pure deck model."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import FrozenInstanceError

import pytest

from venus_run_planner._offline_simulation._deck_model import (
    ERR_INVALID_PLACEMENT,
    ERR_LABWARE_EXISTS,
    ERR_LABWARE_NOT_FOUND,
    ERR_SITE_OCCUPIED,
    ERR_STACKING,
    ERR_TOOL_BUSY,
    ERR_TRACK_OCCUPIED,
    DeckModel,
    DeckRuleError,
    Held,
    LabwareItem,
    On,
    Placement,
    Site,
    Track,
    Waste,
    carrier_site_ids,
    carrier_track_width,
)
from venus_run_planner._offline_simulation._requests import OfflineFidelityWarning


def carrier(name: str = "Car1", width: int = 6) -> LabwareItem:
    return LabwareItem(name, "carrier", {"sites": ["1", "2", "3"], "trackWidth": width})


def plate(name: str = "Plate1") -> LabwareItem:
    return LabwareItem(name, "plate", {})


def lid(name: str = "Lid1") -> LabwareItem:
    return LabwareItem(name, "lid", {})


def deck_with_carrier() -> DeckModel:
    deck = DeckModel()
    deck.add(carrier(), Track(1))
    return deck


def snapshot(deck: DeckModel) -> dict[str, Placement | None]:
    return {item.key: deck.placement_of(item.name) for item in deck.items()}


def error_code(action: Callable[[], object]) -> int:
    with pytest.raises(DeckRuleError) as info:
        action()
    return info.value.code


def test_definition_helpers() -> None:
    assert carrier_site_ids({"sites": ["1", "2"]}) == ["1", "2"]
    assert carrier_site_ids({"sites": [{"id": "A"}, {"id": 2}]}) == ["A", "2"]
    assert carrier_site_ids({}) == []
    assert carrier_track_width({}) == 1
    assert carrier_track_width({"trackWidth": 0}) == 1
    assert carrier_track_width({"trackWidth": 6}) == 6


def test_names_are_case_insensitive_but_keep_given_case() -> None:
    deck = DeckModel()
    deck.add(carrier("MyCarrier"))
    assert "mycarrier" in deck
    assert 5 not in deck
    assert deck.require("MYCARRIER").name == "MyCarrier"
    assert deck.get("nope") is None
    assert error_code(lambda: deck.require("nope")) == ERR_LABWARE_NOT_FOUND
    assert error_code(lambda: deck.add(carrier("MYCARRIER"))) == ERR_LABWARE_EXISTS


def test_items_and_of_kind_follow_insertion_order() -> None:
    deck = DeckModel()
    assert deck.items() == []
    deck.add(plate("B"))
    deck.add(carrier("A"))
    deck.add(lid("C"))
    assert [item.name for item in deck.items()] == ["B", "A", "C"]
    assert [item.name for item in deck.of_kind("lid", "plate")] == ["B", "C"]


def test_add_does_not_mutate_the_item_and_placements_live_in_the_model() -> None:
    deck = DeckModel()
    item = plate()
    deck.add(item)
    assert deck.placement_of("PLATE1") is None
    deck.add(carrier(), Track(1))
    assert deck.placement_of("car1") == Track(1)
    assert error_code(lambda: deck.placement_of("ghost")) == ERR_LABWARE_NOT_FOUND
    with pytest.raises(FrozenInstanceError):
        item.name = "other"  # type: ignore[misc]


def test_track_placement_and_occupancy() -> None:
    deck = DeckModel()
    assert deck.add(carrier("A", 3), Track(2)) == Track(2)
    assert deck.occupied_tracks() == [2, 3, 4]
    assert error_code(lambda: deck.add(carrier("B", 3), Track(4))) == ERR_TRACK_OCCUPIED
    assert "B" not in deck
    deck.add(carrier("C", 3), Track(5))
    assert deck.occupied_tracks() == [2, 3, 4, 5, 6, 7]


def test_moving_carrier_may_overlap_its_old_tracks() -> None:
    deck = DeckModel()
    deck.add(carrier("A", 4), Track(1))
    deck.move("A", Track(3))
    assert deck.occupied_tracks() == [3, 4, 5, 6]


def test_carrier_must_fit_on_deck() -> None:
    deck = DeckModel(track_count=10)
    assert error_code(lambda: deck.add(carrier("A", 3), Track(0))) == ERR_INVALID_PLACEMENT
    assert error_code(lambda: deck.add(carrier("A", 3), Track(9))) == ERR_INVALID_PLACEMENT
    deck.add(carrier("A", 3), Track(8))


def test_only_carriers_take_tracks() -> None:
    deck = DeckModel()
    assert error_code(lambda: deck.add(plate(), Track(1))) == ERR_INVALID_PLACEMENT


def test_carriers_only_go_to_tracks_or_nowhere() -> None:
    deck = deck_with_carrier()
    deck.add(carrier("Other"))
    for placement in (Site("car1", "1"), On("plate1"), Held("tool"), Waste()):
        assert error_code(lambda p=placement: deck.place("Other", p)) == ERR_INVALID_PLACEMENT
    assert deck.placement_of("Other") is None
    assert deck.occupied_tracks() == [1, 2, 3, 4, 5, 6]


def test_unplace_keeps_labware_attached_to_the_carrier() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    deck.unplace("CAR1")
    assert deck.placement_of("Car1") is None
    assert deck.occupied_tracks() == []
    assert deck.location("Plate1") == ("Car1", "1")
    deck.unplace("Plate1")
    assert deck.placement_of("Plate1") is None
    assert error_code(lambda: deck.unplace("ghost")) == ERR_LABWARE_NOT_FOUND


def test_track_queries() -> None:
    deck = DeckModel()
    deck.add(carrier("A", 3), Track(2))
    deck.add(carrier("B", 2))
    deck.add(plate())
    assert deck.carrier_at_track(1) is None
    assert [deck.carrier_at_track(t) for t in (2, 3, 4)] == [deck.require("A")] * 3
    assert deck.carrier_at_track(5) is None
    assert deck.track_of("a") == 2
    assert deck.track_of("B") is None
    assert deck.track_of("Plate1") is None


def test_site_validation() -> None:
    deck = deck_with_carrier()
    deck.add(plate("Other"))
    assert error_code(lambda: deck.add(plate(), Site("ghost", "1"))) == ERR_LABWARE_NOT_FOUND
    assert error_code(lambda: deck.add(plate(), Site("Other", "1"))) == ERR_INVALID_PLACEMENT
    assert error_code(lambda: deck.add(plate(), Site("Car1", "9"))) == ERR_INVALID_PLACEMENT
    assert error_code(lambda: deck.sites("Other")) == ERR_INVALID_PLACEMENT
    assert deck.sites("car1") == ["1", "2", "3"]


def test_placing_on_site_resolves_to_canonical_site() -> None:
    deck = deck_with_carrier()
    assert deck.add(plate(), Site("CAR1", "1")) == Site("car1", "1")
    assert deck.location("plate1") == ("Car1", "1")


def test_lid_on_plate_stacks_and_resolves() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    assert deck.add(lid(), Site("Car1", "1")) == On("plate1")
    assert [item.name for item in deck.stack("Car1", "1")] == ["Plate1", "Lid1"]
    assert deck.top("Car1", "1") is deck.require("Lid1")
    assert deck.location("Lid1") == ("Car1", "1")
    assert deck.stack("Car1", "2") == []
    assert deck.top("Car1", "2") is None


def test_occupied_site_is_error_in_strict_mode() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    before = snapshot(deck)
    assert error_code(lambda: deck.add(plate("P2"), Site("Car1", "1"))) == ERR_SITE_OCCUPIED
    assert "P2" not in deck
    assert snapshot(deck) == before


def test_occupied_site_warns_at_the_caller_when_not_strict() -> None:
    deck = DeckModel(strict=False)
    deck.add(carrier(), Track(1))
    deck.add(plate("P1"), Site("Car1", "1"))
    deck.add(plate("P2"))
    with pytest.warns(OfflineFidelityWarning) as added:
        assert deck.add(plate("P3"), Site("Car1", "1")) == On("p1")
    with pytest.warns(OfflineFidelityWarning) as placed:
        assert deck.place("P2", Site("Car1", "1")) == On("p3")
    assert [w.filename for w in added] == [__file__]
    assert [w.filename for w in placed] == [__file__]


def test_unknown_explicit_stack_is_error_in_strict_mode() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    assert error_code(lambda: deck.add(plate("P2"), On("P1"))) == ERR_STACKING
    assert "P2" not in deck


def test_unknown_explicit_stack_warns_at_the_caller_when_not_strict() -> None:
    deck = DeckModel(strict=False)
    deck.add(carrier(), Track(1))
    deck.add(plate("P1"), Site("Car1", "1"))
    with pytest.warns(OfflineFidelityWarning) as caught:
        assert deck.add(plate("P2"), On("P1")) == On("p1")
    assert [w.filename for w in caught] == [__file__]


@pytest.mark.parametrize("strict", [True, False])
def test_on_needs_a_base_on_a_carrier_site(strict: bool) -> None:
    deck = DeckModel(strict=strict)
    deck.add(carrier(), Track(1))
    deck.add(plate("Loose"))
    deck.add(plate("Held"), Site("Car1", "1"))
    deck.place("Held", Held("tool"))
    deck.add(plate("Wasted"), Site("Car1", "2"))
    deck.place("Wasted", Waste())
    for base in ("Car1", "Loose", "Held", "Wasted"):
        assert error_code(lambda b=base: deck.add(lid(), On(b))) == ERR_INVALID_PLACEMENT
    assert "Lid1" not in deck


def test_explicit_on_resolves_to_top_of_chain() -> None:
    deck = deck_with_carrier()
    deck.add(LabwareItem("Rack1", "tip_rack", {}), Site("Car1", "1"))
    assert deck.add(LabwareItem("Rack2", "tip_rack", {}), On("rack1")) == On("rack1")
    assert deck.add(LabwareItem("Rack3", "tip_rack", {}), On("rack1")) == On("rack2")
    assert error_code(lambda: deck.add(lid(), On("ghost"))) == ERR_LABWARE_NOT_FOUND


def test_moving_plate_carries_its_lid() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    deck.add(lid(), Site("Car1", "1"))
    deck.move("Plate1", Site("Car1", "2"))
    assert deck.location("Lid1") == ("Car1", "2")
    assert deck.stack("Car1", "1") == []


def test_moving_to_current_site_is_a_noop() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    deck.add(lid(), Site("Car1", "1"))
    before = snapshot(deck)
    assert deck.place("Plate1", Site("Car1", "1")) == Site("car1", "1")
    assert deck.place("Lid1", Site("Car1", "1")) == On("plate1")
    assert snapshot(deck) == before


def test_lid_can_move_to_another_plate_via_on() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    deck.add(plate("P2"), Site("Car1", "2"))
    deck.add(lid(), On("P1"))
    deck.place("Lid1", On("P2"))
    assert deck.location("Lid1") == ("Car1", "2")


def test_cannot_place_item_on_itself_or_its_stack() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    deck.add(lid(), On("Plate1"))
    before = snapshot(deck)
    assert error_code(lambda: deck.place("Plate1", On("Plate1"))) == ERR_STACKING
    assert error_code(lambda: deck.place("Plate1", On("Lid1"))) == ERR_STACKING
    assert snapshot(deck) == before


def test_failed_placement_leaves_model_unchanged() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    deck.add(plate("P2"))
    before = snapshot(deck)
    assert error_code(lambda: deck.place("P2", Site("Car1", "1"))) == ERR_SITE_OCCUPIED
    assert error_code(lambda: deck.place("P1", Site("Car1", "9"))) == ERR_INVALID_PLACEMENT
    assert snapshot(deck) == before


def test_held_rules() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    deck.add(plate("P2"), Site("Car1", "2"))
    deck.place("P1", Held("transport.iswap"))
    assert deck.held_by("transport.iswap") is deck.require("P1")
    assert deck.held_by("other") is None
    assert deck.location("P1") is None
    assert error_code(lambda: deck.place("P2", Held("transport.iswap"))) == ERR_TOOL_BUSY
    assert deck.place("P1", Held("transport.iswap")) == Held("transport.iswap")
    assert deck.location("P2") == ("Car1", "2")


def test_location_is_none_for_wasted_unplaced_and_carriers() -> None:
    deck = deck_with_carrier()
    deck.add(plate("Wasted"), Site("Car1", "1"))
    deck.place("Wasted", Waste())
    deck.add(plate("Loose"))
    assert deck.location("Wasted") is None
    assert deck.location("Loose") is None
    assert deck.location("Car1") is None


def test_children_descendants_and_remove_carrier() -> None:
    deck = deck_with_carrier()
    deck.add(plate("P1"), Site("Car1", "1"))
    deck.add(lid("L1"), On("P1"))
    deck.add(plate("P2"), Site("Car1", "2"))
    deck.add(plate("Elsewhere"))
    assert [item.name for item in deck.children("car1")] == ["P1", "P2"]
    assert [item.name for item in deck.descendants("Car1")] == ["P1", "L1", "P2"]
    removed = deck.remove("CAR1")
    assert [item.name for item in removed] == ["Car1", "P1", "L1", "P2"]
    assert [item.name for item in deck.items()] == ["Elsewhere"]
    assert deck.placement_of("Elsewhere") is None
    assert deck.get("P1") is None


def test_remove_plate_removes_its_lid_only() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    deck.add(lid(), On("Plate1"))
    assert [item.name for item in deck.remove("Plate1")] == ["Plate1", "Lid1"]
    assert "Car1" in deck


def test_clone_is_independent_but_shares_definitions() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    copy = deck.clone()
    copy.move("Plate1", Site("Car1", "2"))
    assert deck.location("Plate1") == ("Car1", "1")
    assert copy.location("Plate1") == ("Car1", "2")
    assert copy.require("Car1").definition is deck.require("Car1").definition
    assert copy.strict == deck.strict
    assert copy.track_count == deck.track_count
    copy.add(plate("Extra"))
    assert "Extra" not in deck


def test_restore_replaces_contents_in_place_with_an_independent_copy() -> None:
    deck = deck_with_carrier()
    deck.add(plate(), Site("Car1", "1"))
    reference = deck
    saved = deck.clone()
    deck.move("Plate1", Site("Car1", "2"))
    deck.add(plate("Extra"))
    deck.restore(saved)
    assert reference.location("Plate1") == ("Car1", "1")
    assert "Extra" not in reference
    deck.move("Plate1", Site("Car1", "3"))
    assert saved.location("Plate1") == ("Car1", "1")
    saved.add(plate("OnlySaved"))
    assert "OnlySaved" not in deck
