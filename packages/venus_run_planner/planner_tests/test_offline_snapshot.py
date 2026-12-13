"""SimulatorSnapshot capture and restore, and whole-command rollback in the offline simulator."""

from __future__ import annotations

from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner._offline_simulation._common import OfflineHHSState
from venus_run_planner._offline_simulation._deck_model import DeckModel
from venus_run_planner._offline_simulation._snapshot import DeckScene, SimulatorSnapshot, _TipsCopy
from venus_run_planner._offline_simulation._tip_model import TipModel
from venus_run_planner.offline import OfflineFidelityWarning, OfflineVenus

RACK = "Tip_Rack_300uL"


def _setup(star: StarClient) -> None:
    star.add_carrier("PLT_CAR_L3", 5, labware_id="Source")
    star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Plate")
    star.add_carrier("TipCarrier", 1, labware_id="Carrier")
    star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackA")


def _pickup(star: StarClient, channels: list[int], pool: str = "Tips") -> None:
    star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": channels, "tipPool": pool})


def _mutate_everything(offline: OfflineVenus) -> None:
    offline.set_well_volume("Plate", "A1", 55.0)
    offline.barcodes["Plate"] = "BC1"
    offline.tracked_barcodes[("Plate", "A1")] = "TUBE1"
    channel = offline.get_channel(1)
    channel.x, channel.tip_loaded, channel.pickup_position = 5.0, True, ("RackA", "A1")
    offline.mph96.loaded_positions.add("A1")
    offline.mph96.tip_volumes_ul["A1"] = 3.0
    offline.mph384.parked = "park"
    offline.get_transport().held_labware = "Plate"
    offline.hhs_devices[1] = OfflineHHSState(device_id=1, node=1, connect_usb=True)
    offline.wxs.connected = True
    offline.saved_decks["d"] = DeckScene.capture(offline)
    offline.saved_layouts["l"] = {"a": [1]}
    offline.labware_definitions["x"] = ({"id": "x"}, True)
    offline.liquid_definitions["lc"] = {"id": "lc"}
    offline.layout_transport_tools[3] = {"labwareName": "t"}
    offline.labware_name_counter = 9
    offline.teaching_x = 1.5
    offline.teaching_needle_loaded = True
    offline.front_cover_locked = True
    offline.pip_arm_positions[1] = 7.0
    offline.tadm_modes[0]["enabled"] = True
    offline.cleanup_disabled = offline.firmware_debug = offline.terminated = True
    offline.tip_pool_logging = offline.instrument_connected = True


def test_capture_and_restore_round_trip_every_group() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _pickup(star, [1])
        star.add_plate("Nun_96_Fl", "Source", "2", plate_id="Other")
        _mutate_everything(offline)
        saved = SimulatorSnapshot.capture(offline)
        assert saved == SimulatorSnapshot.capture(offline)

        star.remove_labware("Other")
        _pickup(star, [2])
        offline.set_well_volume("Plate", "A1", 1.0)
        offline.well_volumes[("New", "B2")] = 2.0
        offline.barcodes.clear()
        offline.get_channel(1).tip_loaded = False
        offline.mph96.loaded_positions.clear()
        offline.mph96.tip_volumes_ul.clear()
        offline.hhs_devices.clear()
        offline.hhs_devices[8] = OfflineHHSState(device_id=8, node=2, connect_usb=False)
        offline.get_transport().held_labware = None
        offline.wxs.connected = False
        offline.saved_decks.clear()
        offline.saved_layouts["l"]["a"].append(2)
        offline.labware_definitions.clear()
        offline.liquid_definitions["lc"]["id"] = "changed"
        offline.layout_transport_tools[3]["labwareName"] = "changed"
        offline.pip_arm_positions[1] = 0.0
        offline.tadm_modes[0]["enabled"] = False
        offline.teaching_x = 0.0
        offline.terminated = False
        assert SimulatorSnapshot.capture(offline) != saved

        saved.restore(offline)

        assert SimulatorSnapshot.capture(offline) == saved
        assert "Other" in offline.deck
        assert offline.get_well_volume("Plate", "A1") == 55.0
        assert offline.get_well_volume("New", "B2") is None
        assert offline.barcodes["plate"] == "BC1"
        assert list(offline.hhs_devices) == [1]


def test_restore_keeps_state_object_references_valid() -> None:
    with OfflineVenus() as offline:
        channel = offline.get_channel(1)
        transport = offline.get_transport()
        saved = SimulatorSnapshot.capture(offline)
        channel.x = 4.0
        transport.parked = False
        offline.mph96.tip_volumes_ul["A1"] = 1.0

        saved.restore(offline)

        assert offline.get_channel(1) is channel
        assert channel.x == 0.0
        assert transport.parked is True
        assert offline.mph96.tip_volumes_ul == {}


def test_restored_state_is_independent_of_the_snapshot() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _mutate_everything(offline)
        saved = SimulatorSnapshot.capture(offline)
        reference = SimulatorSnapshot.capture(offline)

        saved.restore(offline)
        offline.set_well_volume("Plate", "A1", 0.0)
        offline.saved_layouts["l"]["a"].append(9)
        offline.liquid_definitions["lc"]["id"] = "other"
        offline.tadm_modes[0]["mode"] = "x"
        offline.mph96.loaded_positions.add("B1")
        offline.hhs_devices[1].temperature = 40.0
        offline.saved_decks["d"].deck.restore(DeckModel())
        offline.saved_decks["d"].tips.model.restore(TipModel())
        star.remove_labware("Plate")
        _pickup(star, [3])

        assert saved == reference
        saved.restore(offline)
        assert SimulatorSnapshot.capture(offline) == reference


def test_capture_is_independent_of_the_simulator() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        before = SimulatorSnapshot.capture(offline)

        _pickup(star, [1])
        offline.mph96.tip_volumes_ul["A1"] = 2.0

        assert SimulatorSnapshot.capture(offline) != before
        assert before.mph96.tip_volumes_ul == {}


@pytest.mark.parametrize(
    "change",
    [
        lambda offline: setattr(offline, "terminated", True),
        lambda offline: offline.set_well_volume("A", "A1", 1.0),
        lambda offline: setattr(offline.get_channel(2), "z", 1.0),
        lambda offline: offline.tips.ensure_pool("P", 5, 0),
    ],
)
def test_snapshots_of_different_states_are_not_equal(change: Any) -> None:
    with OfflineVenus() as offline:
        before = SimulatorSnapshot.capture(offline)
        assert before == SimulatorSnapshot.capture(offline)

        change(offline)

        assert before != SimulatorSnapshot.capture(offline)


def test_tips_copy_compares_only_with_another_tips_copy() -> None:
    assert _TipsCopy(TipModel()) == _TipsCopy(TipModel())
    assert _TipsCopy(TipModel()) != TipModel()


def test_commands_replies_and_injected_failures_are_not_rolled_back() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.inject_failure("channels.1mL.tipPickup", count=2)
        with pytest.raises(VenusCommandFailedError):
            _pickup(star, [1])

        assert offline.commands[-1]["action"] == "channels.1mL.tipPickup"
        commands_logged = len(offline.commands)
        with pytest.raises(VenusCommandFailedError):
            _pickup(star, [1])
        _pickup(star, [1])
        assert len(offline.commands) == commands_logged + 2
        assert offline.get_channel(1).tip_loaded is True


def test_a_successful_command_is_kept() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        before = SimulatorSnapshot.capture(offline)

        _pickup(star, [1])

        assert SimulatorSnapshot.capture(offline) != before
        assert offline.get_channel(1).tip_loaded is True


def test_a_value_error_after_mutation_leaves_the_transport_hold_and_deck_unchanged() -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        before = SimulatorSnapshot.capture(offline)

        with pytest.warns(OfflineFidelityWarning), pytest.raises(ValueError, match="could not convert"):
            star.send_command(
                "Instrument",
                "transport.iswap.getLabware",
                {"labwareName": "Plate", "offsetGrip": "not a number"},
            )

        assert offline.get_transport("transport.iswap").held_labware is None
        assert offline.deck.held_by("transport.iswap") is None
        assert offline.get_labware_location("Plate") == ("Source", "1")
        assert SimulatorSnapshot.capture(offline) == before


def test_an_unexpected_exception_is_reraised_unchanged_after_rollback() -> None:
    with OfflineVenus() as offline:
        before = SimulatorSnapshot.capture(offline)

        def boom(command: Any) -> Any:
            offline.terminated = True
            raise KeyError("boom")

        offline._dispatch = boom  # type: ignore[method-assign]
        with pytest.raises(KeyError, match="boom"):
            offline._simulate({"category": "Instrument", "action": "x.y", "parameters": {}})

        assert SimulatorSnapshot.capture(offline) == before


def test_a_keyboard_interrupt_mid_command_rolls_back_and_propagates() -> None:
    with OfflineVenus() as offline:
        before = SimulatorSnapshot.capture(offline)

        def interrupted(command: Any) -> Any:
            offline.terminated = True
            raise KeyboardInterrupt

        offline._dispatch = interrupted  # type: ignore[method-assign]
        with pytest.raises(KeyboardInterrupt):
            offline._simulate({"category": "Instrument", "action": "x.y", "parameters": {}})

        assert SimulatorSnapshot.capture(offline) == before


def test_failing_deck_add_leaves_the_state_unchanged() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="occupied"):
            star.add_plate("Nun_96_Fl", "Source", "1", plate_id="Second")

        assert SimulatorSnapshot.capture(offline) == before


def test_failing_channel_pickup_with_a_shortage_leaves_the_state_unchanged() -> None:
    with OfflineVenus(tip_pool_counts={"Pool": 2}) as offline, StarClient(auto_connect=False) as star:
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="tips, but"):
            _pickup(star, [1, 2, 3], "Pool")

        assert SimulatorSnapshot.capture(offline) == before


def test_failing_mph96_pickup_leaves_the_state_unchanged() -> None:
    with OfflineVenus(tip_pool_counts={"Pool": 50}) as offline, StarClient(auto_connect=False) as star:
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="tips, but"):
            star.send_command("Instrument", "mph96.tipPickup", {"tipPool": "Pool"})

        assert SimulatorSnapshot.capture(offline) == before


def test_failing_aspirate_leaves_the_state_unchanged() -> None:
    with OfflineVenus(well_volumes={"Plate@A1": 10.0}) as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _pickup(star, [1])
        before = SimulatorSnapshot.capture(offline)

        with pytest.raises(VenusCommandFailedError, match="contains 10 uL"):
            star.aspirate(
                channels=[1],
                positions=[{"labwareId": "Plate", "wellId": "A1"}],
                volumes=20.0,
                liquid_class="Water",
            )

        assert SimulatorSnapshot.capture(offline) == before


CAPTURED_ATTRIBUTES = {
    "deck",
    "tips",
    "well_volumes",
    "barcodes",
    "tracked_barcodes",
    "transport_tools",
    "channels",
    "mph96",
    "mph384",
    "hhs_devices",
    "wxs",
    "saved_decks",
    "saved_layouts",
    "labware_definitions",
    "liquid_definitions",
    "layout_transport_tools",
    "labware_name_counter",
    "teaching_channel",
    "teaching_needle_loaded",
    "teaching_x",
    "teaching_y",
    "teaching_z",
    "front_cover_closed",
    "front_cover_locked",
    "pip_arm_positions",
    "tadm_modes",
    "cleanup_disabled",
    "firmware_debug",
    "terminated",
    "tip_pool_logging",
    "instrument_connected",
}
EXCLUDED_ATTRIBUTES = {
    "commands",
    "replies",
    "_failures",
    "unsupported_calls",
    "_seam",
    "_strict",
    "_entered",
    "channel_count",
}


def test_every_simulator_attribute_is_captured_or_deliberately_excluded() -> None:
    with OfflineVenus() as offline:
        attributes = set(vars(offline))

    assert attributes == CAPTURED_ATTRIBUTES | EXCLUDED_ATTRIBUTES
