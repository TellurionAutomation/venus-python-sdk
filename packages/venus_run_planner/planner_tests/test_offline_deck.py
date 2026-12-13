"""Deck placement behavior of the offline simulator, driven through the SDK."""

from __future__ import annotations

import pytest
from hamilton_venus import StarClient, VantageClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner.offline import OfflineVenus

ERR_NOT_FOUND = 6101
ERR_INVALID_PLACEMENT = 6111
ERR_SITE_OCCUPIED = 6112
ERR_TRACK_OCCUPIED = 6114


def _return_code(error: pytest.ExceptionInfo[VenusCommandFailedError]) -> int:
    return error.value.response.return_code


def _two_carriers(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_carrier("PLT_CAR_L3", 15, labware_id="Target")


@pytest.mark.parametrize("move", ["iswap_transport", "core_transport"])
def test_transport_moves_the_labware_between_sites(move: str) -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        getattr(star, move)("Plate", "Target", "2", 5.0)

        location = star.get_labware_location("Plate").return_parameters
        old_top = star.get_top_labware("Source", "1").return_parameters
        new_top = star.get_top_labware("Target", "2").return_parameters
        source_sites = star.get_occupied_carrier_sites("Source").return_parameters
        target_sites = star.get_occupied_carrier_sites("Target").return_parameters

    assert (location.carrier, location.site) == ("Target", "2")
    assert old_top.labware_id == ""
    assert new_top.labware_id == "Plate"
    assert source_sites.used_sites == []
    assert [site.site for site in target_sites.used_sites] == ["2"]


def test_transport_to_an_occupied_site_is_refused() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="First")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Second")

        with pytest.raises(VenusCommandFailedError, match="occupied") as error:
            star.iswap_transport("First", "Source", "2", 5.0)
        location = star.get_labware_location("First").return_parameters

    assert _return_code(error) == ERR_SITE_OCCUPIED
    assert (location.carrier, location.site) == ("Source", "1")


def test_transport_to_a_missing_site_is_refused() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        with pytest.raises(VenusCommandFailedError, match="no site") as error:
            star.iswap_transport("Plate", "Target", "9", 5.0)

    assert _return_code(error) == ERR_INVALID_PLACEMENT


def test_unknown_carrier_and_labware_fail_with_not_found() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        calls = [
            lambda: star.iswap_transport("Plate", "Missing", "1", 5.0),
            lambda: star.iswap_transport("Missing", "Target", "1", 5.0),
            lambda: star.add_plate("Nun_96_Fl", "Missing", "1", plate_id="Other"),
            lambda: star.get_labware_location("Missing"),
            lambda: star.get_labware_coordinates("Missing"),
            lambda: star.get_top_labware("Missing", "1"),
            lambda: star.get_occupied_carrier_sites("Missing"),
        ]
        for call in calls:
            with pytest.raises(VenusCommandFailedError, match="not found") as error:
                call()
            assert _return_code(error) == ERR_NOT_FOUND


def test_a_carrier_cannot_take_occupied_tracks() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")

        with pytest.raises(VenusCommandFailedError, match="occupied") as error:
            star.add_carrier("PLT_CAR_L3", 5, labware_id="Other")

    assert _return_code(error) == ERR_TRACK_OCCUPIED


def test_mixed_case_names_are_returned_in_stored_form() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="SourceCarrier")
        star.add_plate("Nun_96_Fl", "SourceCarrier", "1", plate_id="MixedCasePlate")

        added = star.get_added_plates().return_parameters
        location = star.get_labware_location("mixedcaseplate").return_parameters
        top = star.get_top_labware("SOURCECARRIER", "1").return_parameters
        positions = star.get_labware_positions("MIXEDCASEPLATE").return_parameters
        on_carrier = star.get_labware_on_carrier("sourcecarrier").return_parameters

    assert added.plates_added == ["MixedCasePlate"]
    assert location.carrier == "SourceCarrier"
    assert top.labware_id == "MixedCasePlate"
    assert list(positions.model_extra or {}) == ["MixedCasePlate"]
    assert [item.labware_name for item in on_carrier.labware] == ["MixedCasePlate"]


@pytest.mark.parametrize(
    ("definition", "sites"),
    [
        ("PLT_CAR_L5AC", ["1", "2", "3", "4", "5"]),
        ("PLT_CAR_L3", ["1", "2", "3"]),
        ("TIP_CAR_P2", ["1", "2"]),
        ("ReagentCarrier", ["1", "2", "3", "4", "5"]),
    ],
)
def test_carrier_site_count_comes_from_the_definition_name(definition: str, sites: list[str]) -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier(definition, 5, labware_id="Carrier")
        available = star.get_available_carrier_sites("Carrier").return_parameters

    assert offline.deck.sites("Carrier") == sites
    assert available.available_sites == sites


def test_lidded_plate_stacks_a_lid_that_travels_with_the_plate() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        added = star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate").return_parameters
        other = star.add_lidded_plate("Nun_96_Fl", "Source", "2", plate_id="Other").return_parameters
        top = star.get_top_labware("Source", "1").return_parameters

        star.iswap_transport("Plate", "Target", "1", 5.0)
        moved_top = star.get_top_labware("Target", "1").return_parameters

    assert (added.labware_name, added.lid_name) == ("Plate", "Plate_lid")
    assert other.lid_name == "Other_lid"
    assert top.labware_id == "Plate_lid"
    assert moved_top.labware_id == "Plate_lid"
    assert offline.get_labware_location("Plate_lid") == ("Target", "1")


def test_hold_lid_moves_only_the_lid() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        star.core_hold_lid("Plate_lid", 5.0)
        top = star.get_top_labware("Source", "1").return_parameters
        held = offline.get_transport("transport.1mL").held_labware
        plate_location = offline.get_labware_location("Plate")

    assert held == "Plate_lid"
    assert top.labware_id == "Plate"
    assert plate_location == ("Source", "1")
    assert offline.get_labware_location("Plate_lid") is None


def test_removing_a_carrier_removes_what_it_carries() -> None:
    with OfflineVenus(barcodes={"Plate": "BC1"}) as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Carrier")
        star.add_lidded_plate("Nun_96_Fl", "Carrier", "1", plate_id="Plate")
        star.add_plate("Nun_96_Fl", "Carrier", "2", plate_id="Other")
        star.set_labware_volume("Plate@A1", 50.0)

        removed = star.remove_labware("Carrier").return_parameters
        tracks = star.get_available_tracks().return_parameters.tracks_available

    assert removed.labware_removed == ["Carrier", "Plate", "Plate_lid", "Other"]
    assert offline.deck.items() == []
    assert "Plate" not in offline.barcodes
    assert list(offline.well_volumes) == []
    assert 5 in tracks


def test_star_deck_has_54_tracks() -> None:
    with OfflineVenus() as offline:
        assert offline.deck.track_count == 54
        with StarClient(auto_connect=False) as star:
            available = star.get_available_tracks().return_parameters.tracks_available
            with pytest.raises(VenusCommandFailedError, match="does not fit") as error:
                star.add_carrier("RGT_CAR_5R60", 59, labware_id="Reagents")

    assert available == list(range(1, 55))
    assert _return_code(error) == ERR_INVALID_PLACEMENT


def test_vantage_deck_has_a_track_59() -> None:
    with OfflineVenus() as offline, VantageClient(simulate=True) as vantage:
        available = vantage.get_available_tracks().return_parameters.tracks_available
        vantage.add_carrier("RGT_CAR_5R60", 59, labware_id="Reagents")
        occupied = vantage.get_occupied_tracks().return_parameters.tracks_occupied

    assert offline.deck.track_count > 54
    assert 59 in available
    assert 59 in occupied


ERR_TOOL_BUSY = 6115
ISWAP = "transport.iswap"


def _two_plates(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
    star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Other")


def test_moving_other_labware_while_holding_is_refused() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_plates(star)
        star.iswap_get_labware("Plate", 5.0)

        with pytest.raises(VenusCommandFailedError, match="already holding") as moved:
            star.iswap_transport("Other", "Source", "3", 5.0)
        with pytest.raises(VenusCommandFailedError, match="already holding") as wasted:
            star.iswap_transport_to_waste("Other", 5.0)

        assert offline.get_labware_location("Other") == ("Source", "2")
        assert offline.deck.held_by(ISWAP) is not None
        assert offline.get_transport(ISWAP).held_labware == "Plate"

    assert _return_code(moved) == ERR_TOOL_BUSY
    assert _return_code(wasted) == ERR_TOOL_BUSY


def test_moving_the_held_labware_clears_the_held_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_plates(star)
        star.iswap_get_labware("Plate", 5.0)
        star.iswap_transport("Plate", "Source", "3", 5.0)

        assert offline.get_transport(ISWAP).held_labware is None
        assert offline.deck.held_by(ISWAP) is None
        assert offline.get_labware_location("Plate") == ("Source", "3")


def test_removing_held_labware_clears_the_held_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_plates(star)
        star.iswap_get_labware("Plate", 5.0)
        star.remove_labware("Plate")

        assert offline.get_transport(ISWAP).held_labware is None
        assert offline.deck.held_by(ISWAP) is None

        star.iswap_get_labware("Other", 5.0)
        star.remove_labware("Source")

        assert offline.get_transport(ISWAP).held_labware == "Other"


def test_loading_a_deck_reconciles_the_held_state() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_plates(star)
        star.deck_save("Saved")
        star.iswap_get_labware("Plate", 5.0)
        origin = offline.get_transport(ISWAP).origin
        star.deck_save("Holding")

        star.deck_load("Saved")
        assert offline.get_transport(ISWAP).held_labware is None

        star.deck_load("Holding")
        assert offline.get_transport(ISWAP).held_labware == "Plate"
        assert offline.get_transport(ISWAP).origin == origin


def test_clearing_held_labware_after_it_was_removed_succeeds() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_plates(star)
        star.iswap_get_labware("Plate", 5.0)
        offline.deck.remove("Plate")

        star.iswap_tracking_clear()

        assert offline.get_transport(ISWAP).held_labware is None


def test_autoload_agrees_with_the_deck_about_occupied_tracks() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_carrier("PLT_CAR_L3", 15, labware_id="Target")

        assert star.autoload_is_track_occupied(5).return_parameters.is_occupied is True
        assert star.is_track_occupied(5).return_parameters.is_occupied is True

        star.move_carrier("Source", 25)
        star.remove_labware("Target")

        for track in (5, 15):
            assert star.autoload_is_track_occupied(track).return_parameters.is_occupied is False
            assert star.is_track_occupied(track).return_parameters.is_occupied is False
        assert star.autoload_is_track_occupied(25).return_parameters.is_occupied is True


def test_autoload_load_and_unload_move_the_carrier_on_the_deck() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_carrier("PLT_CAR_L3", 1, labware_id="Blocker")

        star.autoload_unload_carrier_by_id("Source")
        assert offline.deck.track_of("Source") is None

        loaded = star.autoload_load_carrier_by_id("source").return_parameters
        assert (loaded.track, loaded.carrier_labware_id) == (2, "Source")
        assert offline.deck.track_of("Source") == 2


def test_autoload_of_an_unknown_carrier_fails() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        with pytest.raises(VenusCommandFailedError, match="not found") as loaded:
            star.autoload_load_carrier_by_id("Missing")
        with pytest.raises(VenusCommandFailedError, match="not found") as unloaded:
            star.autoload_unload_carrier_by_id("Missing")

    assert _return_code(loaded) == ERR_NOT_FOUND
    assert _return_code(unloaded) == ERR_NOT_FOUND


def test_a_failed_lidded_plate_leaves_the_deck_unchanged() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Plate_lid")
        before = [item.name for item in offline.deck.items()]

        with pytest.raises(VenusCommandFailedError, match="already exists"):
            star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        assert [item.name for item in offline.deck.items()] == before
        assert offline.get_labware_location("Plate_lid") == ("Source", "2")


def test_a_failed_ntr_leaves_the_deck_and_tip_pools_unchanged() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Ntr_0002")
        before = [item.name for item in offline.deck.items()]

        with pytest.raises(VenusCommandFailedError, match="already exists"):
            star.add_ntr("TIP_50ul_L", "Source", "1", 2, tip_pool="Pool", labware_id="Ntr")

        assert [item.name for item in offline.deck.items()] == before
        assert not offline.tips.has_rack("Ntr_0001")
        assert not offline.tips.has_pool("Pool")
        assert offline.tips.pool_names() == []


def test_loading_a_deck_restores_tip_rack_pool_membership() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("TIP_CAR_480", 5, labware_id="Tips")
        star.add_tip_rack("TIP_50ul_L", "Tips", "1", tip_pool="Pool", labware_id="Rack")
        star.deck_save("Saved")
        star.remove_labware("Rack")
        assert not offline.tips.has_rack("Rack")

        star.deck_load("Saved")

        assert offline.tips.rack("Rack").pool == "Pool"


def test_removing_labware_drops_its_barcode_and_volume_in_any_case() -> None:
    with OfflineVenus(barcodes={"PLATE": "BC1"}, well_volumes={("plate", "A1"): 50.0}) as offline:
        with StarClient(auto_connect=False) as star:
            star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
            star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
            star.remove_labware("Plate")

        assert "Plate" not in offline.barcodes
        assert list(offline.well_volumes) == []


def test_constructor_locations_create_the_missing_carrier_and_labware() -> None:
    with OfflineVenus(labware_locations={"Plate": ("Carrier", "1")}) as offline:
        assert offline.get_labware_location("Plate") == ("Carrier", "1")
        assert "Carrier" in offline.deck


def test_labware_coordinates_use_the_labware_well_ids() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        star.add_reservoir("Reservoir", "Source", "2", labware_id="Trough")
        star.add_tube_carrier("SMP_CAR_32", 10, labware_id="Tubes")

        plate = star.get_labware_coordinates("Plate", "B2").return_parameters
        trough = star.get_labware_coordinates("Trough", "A1").return_parameters
        tube = star.get_labware_coordinates("Tubes", "1").return_parameters
        for labware, well in (("Plate", "Z9"), ("Tubes", "A1")):
            with pytest.raises(VenusCommandFailedError, match="no well") as missing:
                star.get_labware_coordinates(labware, well)
            assert _return_code(missing) == ERR_NOT_FOUND

    assert (plate.x, plate.y) == (18.0, 18.0)
    assert trough.well == "A1"
    assert tube.well == "1"


def test_carrier_queries_reject_labware_that_is_not_a_carrier_or_site() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        with pytest.raises(VenusCommandFailedError, match="not a carrier") as on_carrier:
            star.get_labware_on_carrier("Plate")
        with pytest.raises(VenusCommandFailedError, match="not a carrier") as top:
            star.get_top_labware("Plate", "1")
        with pytest.raises(VenusCommandFailedError, match="no site") as bad_site:
            star.get_top_labware("Source", "9")

    assert _return_code(on_carrier) == ERR_INVALID_PLACEMENT
    assert _return_code(top) == ERR_INVALID_PLACEMENT
    assert _return_code(bad_site) == ERR_INVALID_PLACEMENT
