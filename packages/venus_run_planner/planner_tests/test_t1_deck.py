"""T1-DECK state behavior: every deck query agrees after each deck change (spec 6.3)."""

from __future__ import annotations

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner._offline_simulation._snapshot import SimulatorSnapshot
from venus_run_planner.offline import OfflineVenus

ERR_NOT_FOUND = 6101
ERR_TRACK_OCCUPIED = 6114
ISWAP = "transport.iswap"
CORE = "transport.1mL"
CORE_5ML = "transport.5mL"
TIP_RACK = "Tip_Rack_300uL"


def _return_code(error: pytest.ExceptionInfo[VenusCommandFailedError]) -> int:
    return error.value.response.return_code


def _two_carriers(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_carrier("PLT_CAR_L3", 15, labware_id="Target")


def _top(star: StarClient, carrier: str, site: str) -> str:
    return star.get_top_labware(carrier, site).return_parameters.labware_id


def _used_sites(star: StarClient, carrier: str) -> list[str]:
    return [site.site for site in star.get_occupied_carrier_sites(carrier).return_parameters.used_sites]


def test_added_labware_is_reported_consistently_by_every_query() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_carrier("TipCarrier", 1, labware_id="TipCar")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        star.add_lid("Nun_96_Fl_lid", "Source", "1", lid_id="Lid")
        star.add_reservoir("Reservoir", "Source", "2", labware_id="Trough")
        star.add_tip_rack(TIP_RACK, "TipCar", "1", "Tips", "Rack")

        carriers = star.get_added_carriers().return_parameters
        plates = star.get_added_plates().return_parameters
        racks = star.get_added_tip_racks().return_parameters
        reservoirs = star.get_added_reservoirs().return_parameters
        on_carrier = star.get_labware_on_carrier("Source").return_parameters
        available = star.get_available_carrier_sites("Source").return_parameters
        occupied_tracks = star.get_occupied_tracks().return_parameters.tracks_occupied
        available_tracks = star.get_available_tracks().return_parameters.tracks_available
        positions = star.get_labware_positions("Plate").return_parameters
        location = star.get_labware_location("Lid").return_parameters
        top_plate_site = _top(star, "Source", "1")
        top_trough_site = _top(star, "Source", "2")

    assert carriers.carriers_added == ["Source", "TipCar"]
    assert plates.plates_added == ["Plate"]
    assert racks.tip_racks_added == ["Rack"]
    assert reservoirs.reservoirs_added == ["Trough"]
    assert sorted((item.labware_name, item.labware_type) for item in on_carrier.labware) == [
        ("Lid", "lid"),
        ("Plate", "plate"),
        ("Trough", "reservoir"),
    ]
    assert available.available_sites == ["3"]
    assert {1, 5}.issubset(occupied_tracks)
    assert not {1, 5} & set(available_tracks)
    assert list(positions.model_extra or {}) == ["Plate"]
    assert (location.carrier, location.site) == ("Source", "1")
    assert top_plate_site == "Lid"
    assert top_trough_site == "Trough"


@pytest.mark.parametrize("tool_move", ["iswap_transport", "core_transport", "core_5ml_transport"])
def test_transport_updates_location_top_labware_and_sites(tool_move: str) -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        getattr(star, tool_move)("Plate", "Target", "2", 5.0)

        location = star.get_labware_location("Plate").return_parameters
        on_source = star.get_labware_on_carrier("Source").return_parameters.labware
        on_target = star.get_labware_on_carrier("Target").return_parameters.labware
        available_source = star.get_available_carrier_sites("Source").return_parameters.available_sites
        available_target = star.get_available_carrier_sites("Target").return_parameters.available_sites

        assert (location.carrier, location.site) == ("Target", "2")
        assert _top(star, "Source", "1") == ""
        assert _top(star, "Target", "2") == "Plate"
        assert _used_sites(star, "Source") == []
        assert _used_sites(star, "Target") == ["2"]
    assert on_source == []
    assert [item.labware_name for item in on_target] == ["Plate"]
    assert "1" in available_source
    assert "2" not in available_target


def test_iswap_get_and_put_moves_the_labware_in_two_steps() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        star.iswap_get_labware("Plate", 5.0)
        held_top = _top(star, "Source", "1")
        held_location = star.get_labware_location("Plate").return_parameters
        held_sites = _used_sites(star, "Source")
        star.iswap_put_labware("Target", "1")

        assert offline.get_transport(ISWAP).held_labware is None
        assert _top(star, "Source", "1") == ""
        assert _top(star, "Target", "1") == "Plate"
        assert _used_sites(star, "Target") == ["1"]
    assert held_top == ""
    assert held_location.carrier == ""
    assert held_sites == []


@pytest.mark.parametrize(
    ("hold", "return_plate"),
    [
        ("core_hold_lid", "core_transport_return_plate"),
        ("core_5ml_hold_lid", "core_5ml_transport_return_plate"),
    ],
)
def test_core_hold_and_return_moves_the_lid_to_the_return_site(hold: str, return_plate: str) -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        star.add_plate("Nun_96_Fl", "Target", "1", plate_id="Other")

        getattr(star, hold)("Plate_lid", 5.0)
        held_top = _top(star, "Source", "1")
        getattr(star, return_plate)(carrier="Target", site="1")

        assert held_top == "Plate"
        assert _top(star, "Source", "1") == "Plate"
        assert _top(star, "Target", "1") == "Plate_lid"
        assert offline.get_labware_location("Plate_lid") == ("Target", "1")
        assert offline.deck.held_by(CORE) is None
        assert offline.deck.held_by(CORE_5ML) is None


@pytest.mark.parametrize(
    ("hold", "return_plate"),
    [
        ("core_hold_lid", "core_transport_return_plate"),
        ("core_5ml_hold_lid", "core_5ml_transport_return_plate"),
    ],
)
def test_core_return_without_a_site_goes_back_to_the_origin(hold: str, return_plate: str) -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")

        getattr(star, hold)("Plate_lid", 5.0)
        getattr(star, return_plate)()

        assert _top(star, "Source", "1") == "Plate_lid"
        assert star.get_labware_location("Plate_lid").return_parameters.site == "1"


def test_stacking_and_lifting_a_lid_changes_the_top_labware() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        assert _top(star, "Source", "1") == "Plate"

        star.add_lid("Nun_96_Fl_lid", "Source", "1", lid_id="Lid")
        stacked = _top(star, "Source", "1")
        stacked_sites = _used_sites(star, "Source")
        stacked_on_site = star.get_labware_on_carrier("Source").return_parameters.labware

        star.core_hold_lid("Lid", 5.0)
        lifted = _top(star, "Source", "1")
        lifted_sites = _used_sites(star, "Source")

        star.core_transport_return_plate()
        returned = _top(star, "Source", "1")

    assert stacked == "Lid"
    assert stacked_sites == ["1"]
    assert sorted(item.labware_name for item in stacked_on_site) == ["Lid", "Plate"]
    assert lifted == "Plate"
    assert lifted_sites == ["1"]
    assert returned == "Lid"


def test_removing_a_lidded_plate_frees_the_site_and_its_data() -> None:
    with OfflineVenus(barcodes={"Plate": "BC1"}) as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_lidded_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Keep")
        star.set_labware_volume("Plate@A1", 50.0)

        removed = star.remove_labware("Plate").return_parameters

        on_carrier = star.get_labware_on_carrier("Source").return_parameters.labware
        available = star.get_available_carrier_sites("Source").return_parameters.available_sites
        top = _top(star, "Source", "1")
        added = star.get_added_plates().return_parameters.plates_added
        with pytest.raises(VenusCommandFailedError) as location:
            star.get_labware_location("Plate_lid")

        assert "Plate" not in offline.barcodes
        assert list(offline.well_volumes) == []
        assert offline.get_labware_location("Keep") == ("Source", "2")

    assert removed.labware_removed == ["Plate", "Plate_lid"]
    assert [item.labware_name for item in on_carrier] == ["Keep"]
    assert "1" in available
    assert top == ""
    assert added == ["Keep"]
    assert _return_code(location) == ERR_NOT_FOUND


def test_names_are_stored_as_sent_and_matched_case_insensitively_by_every_query() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="MixedCarrier")
        star.add_carrier("PLT_CAR_L3", 15, labware_id="Target")
        star.add_plate("Nun_96_Fl", "MIXEDCARRIER", "1", plate_id="MixedPlate")

        with pytest.raises(VenusCommandFailedError, match="already exists"):
            star.add_plate("Nun_96_Fl", "MixedCarrier", "2", plate_id="MIXEDPLATE")

        sites = star.get_occupied_carrier_sites("mixedcarrier").return_parameters.used_sites
        available = star.get_available_carrier_sites("MIXEDCARRIER").return_parameters.available_sites
        location = star.get_labware_location("mixedplate").return_parameters
        coordinates = star.get_labware_positions("MIXEDPLATE").return_parameters
        on_carrier = star.get_labware_on_carrier("MiXeDcArRiEr").return_parameters.labware
        top = star.get_top_labware("mixedCARRIER", "1").return_parameters.labware_id

        star.iswap_transport("mixedplate", "TARGET", "1", 5.0)
        moved = star.get_labware_location("MixedPlate").return_parameters
        removed = star.remove_labware("MIXEDCARRIER").return_parameters.labware_removed

        assert offline.get_labware_location("MixedPlate") == ("Target", "1")
        assert offline.deck.get("MixedCarrier") is None

    assert [site.site for site in sites] == ["1"]
    assert "1" not in available
    assert location.carrier == "MixedCarrier"
    assert list(coordinates.model_extra or {}) == ["MixedPlate"]
    assert [item.labware_name for item in on_carrier] == ["MixedPlate"]
    assert top == "MixedPlate"
    assert (moved.carrier, moved.site) == ("Target", "1")
    assert removed == ["MixedCarrier"]


def test_sensor_status_reports_an_unplaced_carrier_as_absent() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.autoload_unload_carrier_by_id("Source")

        status = star.autoload_get_carrier_sensor_status().return_parameters.carrier_sensor_status

    by_carrier = {item.carrier: item for item in status}
    assert (by_carrier["Source"].sensor_track, by_carrier["Source"].status) == (0, False)
    assert (by_carrier["Target"].sensor_track, by_carrier["Target"].status) == (15, True)


def test_autoload_by_track_unloads_and_loads_the_carrier_on_that_track() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)

        loaded = star.autoload_load_carrier_by_track(5).return_parameters
        star.autoload_unload_carrier_by_track(15)
        occupied_after_unload = star.get_occupied_tracks().return_parameters.tracks_occupied
        sensor = star.autoload_get_carrier_sensor_status().return_parameters.carrier_sensor_status

        assert offline.deck.track_of("Target") is None

    assert (loaded.track, loaded.carrier_labware_id) == (5, "Source")
    assert 15 not in occupied_after_unload
    assert {item.carrier: item.status for item in sensor} == {"Source": True, "Target": False}


def test_autoload_by_track_with_no_carrier_on_the_track_fails() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="no carrier") as loaded:
            star.autoload_load_carrier_by_track(30)
        with pytest.raises(VenusCommandFailedError, match="no carrier") as unloaded:
            star.autoload_unload_carrier_by_track(30)

        assert SimulatorSnapshot.capture(offline) == before

    assert _return_code(loaded) == ERR_NOT_FOUND
    assert _return_code(unloaded) == ERR_NOT_FOUND


def test_autoload_unload_of_an_already_unplaced_carrier_is_a_silent_no_op() -> None:
    """Current behavior, policy undecided: a second unload succeeds and changes nothing."""
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.autoload_unload_carrier_by_id("Source")
        tracks = star.get_occupied_tracks().return_parameters.tracks_occupied

        star.autoload_unload_carrier_by_id("Source")

        assert star.get_occupied_tracks().return_parameters.tracks_occupied == tracks
        assert offline.deck.track_of("Source") is None


@pytest.mark.parametrize(
    ("get", "to_waste"),
    [
        (lambda star: star.iswap_get_labware("Plate", 5.0), lambda star: star.iswap_transport_to_waste("Plate", 5.0)),
        (lambda star: star.core_hold_lid("Plate", 5.0), lambda star: star.core_transport_to_waste("Plate", 5.0)),
    ],
    ids=["iswap", "core"],
)
def test_moving_the_held_labware_to_waste_clears_the_held_state(get, to_waste) -> None:  # type: ignore[no-untyped-def]
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        get(star)

        to_waste(star)

        assert offline.deck.held_by(ISWAP) is None
        assert offline.deck.held_by(CORE) is None
        assert offline.get_transport(ISWAP).held_labware is None
        assert offline.get_transport(CORE).held_labware is None
        assert offline.get_labware_location("Plate") is None
        assert _top(star, "Source", "1") == ""
        assert _used_sites(star, "Source") == []
        assert star.get_labware_location("Plate").return_parameters.carrier == ""


def test_a_failed_carrier_move_onto_occupied_tracks_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _two_carriers(star)
        star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
        tracks = offline.deck.occupied_tracks()
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError) as error:
            star.move_carrier("Source", 15)

        assert offline.deck.track_of("Source") == 5
        assert offline.deck.occupied_tracks() == tracks
        assert offline.get_labware_location("Plate") == ("Source", "1")
        assert SimulatorSnapshot.capture(offline) == before

    assert _return_code(error) == ERR_TRACK_OCCUPIED
