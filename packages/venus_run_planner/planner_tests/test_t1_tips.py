"""T1-TIP scenarios (spec 6.3): pool order, explicit pickup, eject modes, rack add and head footprints.

Slot policies are provisional pending VENUS captures (V-C1, V-C3, V-C5, V-E1).
"""

from __future__ import annotations

from typing import Any

import pytest
from hamilton_venus import StarClient

from venus_run_planner._offline_simulation._common import MPH384_WELLS
from venus_run_planner.offline import OfflineVenus

RACK = "Tip_Rack_300uL"
COLUMN_1 = ["A1", "B1", "C1", "D1", "E1", "F1", "G1", "H1"]


def _setup(star: StarClient, racks: int = 2) -> None:
    star.add_carrier("TipCarrier", 1, labware_id="Carrier")
    for index in range(1, racks + 1):
        star.add_tip_rack(RACK, "Carrier", str(index), "Tips", f"Rack{index}")


def _channels(star: StarClient, action: str, **parameters: Any) -> None:
    star.send_command("Instrument", f"channels.1mL.{action}", parameters)


def _head(star: StarClient, command: str, **parameters: Any) -> None:
    star.send_command("Instrument", command, parameters)


def _empty(offline: OfflineVenus) -> dict[str, list[str]]:
    return {name: wells for name, wells in offline.tips.empty("Tips").items() if wells}


def _counter(star: StarClient) -> dict[str, Any]:
    return star.send_command("System", "tipPool.getTipCounter", {"tipPool": "Tips"}).return_parameters


def _at(rack: str, well: str) -> dict[str, str]:
    return {"labwareId": rack, "wellId": well}


def _pick_three(star: StarClient) -> None:
    _channels(star, "tipPickup", channels=[1, 2, 3], tipPool="Tips")


def test_pool_order_pickups_of_1_8_and_non_contiguous_channels_consume_consecutive_slots() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)

        _channels(star, "tipPickup", channels=[1], tipPool="Tips")
        assert _empty(offline) == {"Rack1": ["A1"]}

        _channels(star, "tipPickup", channels=[2, 3, 4, 5, 6, 7, 8], tipPool="Tips")
        assert _empty(offline) == {"Rack1": COLUMN_1}

        _channels(star, "tipEject", channels=[1, 2, 3, 4, 5, 6, 7, 8], ejectMode="waste")
        _channels(star, "tipPickup", channels=[1, 3, 5], tipPool="Tips")
        assert _empty(offline) == {"Rack1": [*COLUMN_1, "A2", "B2", "C2"]}
        counter = _counter(star)

    assert counter["totalConsumedTips"] == 11
    assert counter["totalAvailableTips"] == 181


def test_non_contiguous_channels_get_consecutive_slots_in_channel_order() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)

        _channels(star, "tipPickup", channels=[1, 3, 5], tipPool="Tips")

        assert [offline.get_channel(n).pickup_position for n in (1, 3, 5)] == [
            ("Rack1", "A1"),
            ("Rack1", "B1"),
            ("Rack1", "C1"),
        ]
        assert offline.get_channel(2).tip_loaded is False


def test_pool_order_moves_to_the_next_rack_when_the_first_is_used_up() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        eight = [1, 2, 3, 4, 5, 6, 7, 8]
        for _ in range(12):
            _channels(star, "tipPickup", channels=eight, tipPool="Tips")
            _channels(star, "tipEject", channels=eight, ejectMode="waste")
        _channels(star, "tipPickup", channels=[1], tipPool="Tips")

        assert len(offline.tips.rack("Rack1").empty_wells()) == 96
        assert offline.tips.rack("Rack2").empty_wells() == ["A1"]
        assert offline.get_channel(1).pickup_position == ("Rack2", "A1")


def test_explicit_pickup_marks_exactly_that_slot_used_and_leaves_pool_order_alone() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)

        _channels(star, "tipPickup", channels=[1], tipPool="Tips", positions=[_at("Rack2", "D4")])

        assert _empty(offline) == {"Rack2": ["D4"]}
        assert _counter(star)["totalAvailableTips"] == 191

        _channels(star, "tipPickup", channels=[2], tipPool="Tips")

        assert offline.get_channel(2).pickup_position == ("Rack1", "A1")


def test_waste_eject_leaves_the_slots_empty_and_the_counter_down() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _pick_three(star)

        _channels(star, "tipEject", channels=[1, 2, 3], ejectMode="waste")

        assert _empty(offline) == {"Rack1": ["A1", "B1", "C1"]}
        assert _counter(star)["totalAvailableTips"] == 189


@pytest.mark.parametrize("eject", ["return", "tipPool"])
def test_return_and_pool_eject_put_tips_back_in_their_pickup_slots(eject: str) -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _pick_three(star)

        _channels(star, "tipEject", channels=[1, 2, 3], ejectMode=eject, tipPool="Tips")

        assert _empty(offline) == {}
        assert _counter(star)["totalAvailableTips"] == 192
        assert offline.get_channel(1).tip_loaded is False


def test_positions_eject_returns_the_tip_to_the_named_slot_only() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _channels(star, "tipPickup", channels=[1], tipPool="Tips")
        _channels(star, "tipPickup", channels=[2], tipPool="Tips", positions=[_at("Rack2", "D4")])

        _channels(star, "tipEject", channels=[2], ejectMode="positions", positions=[_at("Rack2", "D4")])

        assert _empty(offline) == {"Rack1": ["A1"]}
        assert _counter(star)["totalAvailableTips"] == 191


def test_adding_a_rack_to_a_used_pool_appends_tips_and_keeps_used_slots() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star, racks=1)
        _pick_three(star)

        star.add_tip_rack(RACK, "Carrier", "2", "Tips", "Rack2")
        assert _empty(offline) == {"Rack1": ["A1", "B1", "C1"]}
        assert _counter(star)["totalAvailableTips"] == 189

        _channels(star, "tipPickup", channels=[4], tipPool="Tips")
        assert offline.get_channel(4).pickup_position == ("Rack1", "D1")


def test_mph96_full_pickup_takes_the_first_rack_that_is_still_whole() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _channels(star, "tipPickup", channels=[1], tipPool="Tips")

        _head(star, "mph96.tipPickup", tipPool="Tips")

        assert offline.tips.rack("Rack1").empty_wells() == ["A1"]
        assert len(offline.tips.rack("Rack2").empty_wells()) == 96
        assert len(offline.mph96.loaded_positions) == 96
        assert _counter(star)["totalAvailableTips"] == 95


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("rows", {f"{row}{column}" for row in "AB" for column in range(1, 13)}),
        ("cols", {f"{row}{column}" for row in "ABCDEFGH" for column in (1, 2)}),
    ],
)
def test_mph96_partial_pickups_consume_exactly_the_footprint(mode: str, expected: set[str]) -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)

        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode=mode, count=2)

        assert set(offline.tips.rack("Rack1").empty_wells()) == expected
        assert offline.mph96.loaded_positions == expected
        assert _counter(star)["totalAvailableTips"] == 192 - len(expected)


def test_mph96_partial_pickup_skips_a_rack_whose_footprint_is_used() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _setup(star)
        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode="rows", count=2)
        _head(star, "mph96.tipEject", ejectMode="waste")

        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode="rows", count=2)

        assert len(offline.tips.rack("Rack1").empty_wells()) == 24
        assert len(offline.tips.rack("Rack2").empty_wells()) == 24


def test_mph384_full_pickup_takes_a_whole_384_rack_and_the_next_one_after() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.tips.add_rack("Tips", "Rack384A", 4, MPH384_WELLS)
        offline.tips.add_rack("Tips", "Rack384B", 4, MPH384_WELLS)

        _head(star, "mph384.tipPickup", tipPool="Tips")
        assert len(offline.tips.rack("Rack384A").empty_wells()) == 384
        assert offline.tips.rack("Rack384B").empty_wells() == []
        assert _counter(star)["totalAvailableTips"] == 384

        _head(star, "mph384.tipEject", ejectMode="waste")
        _head(star, "mph384.tipPickup", tipPool="Tips")
        assert len(offline.tips.rack("Rack384B").empty_wells()) == 384
        assert _counter(star)["totalAvailableTips"] == 0
