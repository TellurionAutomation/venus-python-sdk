"""Tip pool, tip counter and tip eject behavior of the offline simulator, driven through the SDK."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner._offline_simulation._common import MPH384_WELLS
from venus_run_planner.offline import OfflineFidelityWarning, OfflineVenus

ERR_TIP_COUNTER = 6120
ERR_CHANNEL_SHORT = 2001
ERR_CHANNEL_POOL_FULL = 2102
ERR_MPH96_SHORT = 4004
ERR_MPH96_POOL_FULL = 4103
ERR_MPH384_SHORT = 7002
ERR_MPH384_POOL_FULL = 7102

RACK = "Tip_Rack_300uL"


def _code(error: pytest.ExceptionInfo[VenusCommandFailedError]) -> int:
    return error.value.response.return_code


def _pool_action(star: StarClient, action: str, **parameters: Any) -> Any:
    return star.send_command("System", f"tipPool.{action}", parameters).return_parameters


def _pickup(star: StarClient, pool: str, channels: list[int]) -> None:
    star.send_command("Instrument", "channels.1mL.tipPickup", {"channels": channels, "tipPool": pool})


def _eject_to_pool(star: StarClient, channels: list[int]) -> None:
    star.send_command("Instrument", "channels.1mL.tipEject", {"channels": channels, "ejectMode": "tipPool"})


def _add_racks(star: StarClient, pool: str, names: list[str]) -> None:
    star.add_carrier("TipCarrier", 1, labware_id="Carrier")
    for index, name in enumerate(names, start=1):
        star.add_tip_rack(RACK, "Carrier", str(index), pool, name)


def _available(offline: OfflineVenus, pool: str) -> dict[str, list[str]]:
    return {name: wells for name, wells in offline.tips.available(pool).items() if wells}


def test_set_tip_counter_makes_exactly_the_listed_wells_available() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        wells = offline.tips.rack("RackA").wells_with_tips()

        star.tip_pool_set_tip_counter("Tips", [{"RackA": {"count": 2, "positions": wells[:2]}}])

        assert _available(offline, "Tips") == {"RackA": wells[:2]}
        counter = star.tip_pool_get_tip_counter("Tips").return_parameters
    assert counter.total_available_tips == 2
    assert counter.total_empty_tips == 190


def test_set_tip_counter_merges_a_rack_repeated_across_entries() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        wells = offline.tips.rack("RackA").wells_with_tips()

        star.tip_pool_set_tip_counter(
            "Tips",
            [
                {"RackA": {"count": 2, "positions": wells[:2]}},
                {"RackA": {"count": 2, "positions": [wells[1], wells[5]]}},
            ],
        )

        assert _available(offline, "Tips") == {"RackA": [wells[0], wells[1], wells[5]]}


def test_set_tip_counter_with_an_unknown_well_fails_and_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1, 2])
        before = _available(offline, "Tips")

        with pytest.raises(VenusCommandFailedError, match="no well") as error:
            star.tip_pool_set_tip_counter("Tips", [{"RackA": {"count": 1, "positions": ["Z99"]}}])

        assert _available(offline, "Tips") == before
    assert _code(error) == ERR_TIP_COUNTER


@pytest.mark.filterwarnings("ignore::venus_run_planner._offline_simulation._requests.OfflineFidelityWarning")
@pytest.mark.parametrize(
    ("available_tips", "message"),
    [
        ("RackA", "must be a list"),
        ("", "must be a list"),
        ({}, "must be a list"),
        (None, "must be a list"),
        ({"RackA": {"positions": ["A1"]}}, "must be a list"),
        (["RackA"], "entries must be objects"),
        ([{"RackA": "A1"}], "position strings"),
        ([{"RackA": {"positions": "A1"}}], "position strings"),
        ([{"RackA": {"positions": [1, 2]}}], "position strings"),
    ],
)
def test_set_tip_counter_rejects_malformed_payloads(available_tips: object, message: str) -> None:
    with OfflineVenus(strict=False) as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        before = _available(offline, "Tips")

        with pytest.raises(VenusCommandFailedError, match=message) as error:
            _pool_action(star, "setTipCounter", tipPool="Tips", availableTips=available_tips)

        assert _available(offline, "Tips") == before
    assert _code(error) == ERR_TIP_COUNTER


def test_set_tip_counter_for_a_rack_outside_a_count_only_pool_sets_the_count() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 10}) as offline, StarClient(auto_connect=False) as star:
        large = [f"X{index}" for index in range(25)]
        star.tip_pool_set_tip_counter("Tips", [{"Elsewhere": {"count": 25, "positions": large}}])
        grown = (offline.tips.capacity("Tips"), offline.tips.available_count("Tips"))

        star.tip_pool_set_tip_counter("Tips", [{"Elsewhere": {"count": 3, "positions": ["A1", "B1", "C1"]}}])
        shrunk = (offline.tips.capacity("Tips"), offline.tips.available_count("Tips"))

    assert grown == (25, 25)
    assert shrunk == (25, 3)


def test_set_tip_counter_for_a_rack_outside_a_real_pool_fills_from_the_front() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        wells = offline.tips.rack("RackA").wells_with_tips()
        listed = [f"X{index}" for index in range(100)]

        star.tip_pool_set_tip_counter("Tips", [{"Elsewhere": {"count": 100, "positions": listed}}])

        assert _available(offline, "Tips") == {"RackA": wells, "RackB": wells[:4]}


def test_set_tip_counter_with_an_empty_list_leaves_an_unknown_pool_untracked() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.tip_pool_set_tip_counter("Nowhere", [])
        _pickup(star, "Nowhere", [1])

        assert not offline.tips.has_pool("Nowhere")
        assert offline.get_channel(1).tip_loaded is True


def test_count_only_pools_report_totals_without_virtual_rack_names() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        _pickup(star, "Tips", [1, 2])
        star.tip_pool_initialize_tip_counter("Initialized")

        for pool, total in (("Tips", 94), ("Initialized", 96)):
            available = _pool_action(star, "getAvailableTips", tipPool=pool)
            empty = _pool_action(star, "getEmptyTips", tipPool=pool)
            counter = _pool_action(star, "getTipCounter", tipPool=pool)
            shown = _pool_action(star, "showTipCounter", tipPool=pool)
            assert available["totalAvailableTips"] == counter["totalAvailableTips"] == total
            assert shown["totalAvailableTips"] == total
            assert empty["totalEmptyTips"] == counter["totalEmptyTips"] == 96 - total
            assert available["availableTips"] == counter["availableTips"] == []
            assert empty["emptyTips"] == counter["emptyTips"] == []
            assert shown["availableTips"] == {}

        listed = _pool_action(star, "showTipCounters")["tipCounters"]
        assert {entry["tipCounter"]: entry["availableTips"] for entry in listed} == {"Tips": {}, "Initialized": {}}
        assert offline.tips.available_count("Tips") == 94


def test_real_rack_reports_its_empty_wells_after_a_pickup() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1, 2])
        taken = offline.tips.rack("RackA").empty_wells()

        empty = _pool_action(star, "getEmptyTips", tipPool="Tips")
        counter = _pool_action(star, "getTipCounter", tipPool="Tips")

    assert len(taken) == 2
    assert empty["totalEmptyTips"] == counter["totalEmptyTips"] == 2
    assert empty["emptyTips"] == counter["emptyTips"] == [{"RackA": {"count": 2, "positions": taken}}]
    assert counter["totalConsumedTips"] == 2


def test_adding_a_second_rack_does_not_refill_the_first() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1, 2, 3])
        star.add_tip_rack(RACK, "Carrier", "2", "Tips", "RackB")

        assert len(offline.tips.rack("RackA").wells_with_tips()) == 93
        assert len(offline.tips.rack("RackB").wells_with_tips()) == 96
        assert offline.tips.available_count("Tips") == 189


def test_load_deck_restores_the_tips_saved_with_the_deck() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1])
        star.deck_save("Saved")
        _pickup(star, "Tips", [2, 3])
        assert offline.tips.available_count("Tips") == 93

        star.deck_load("Saved")

        assert offline.tips.available_count("Tips") == 95
        assert len(offline.tips.rack("RackA").empty_wells()) == 1


def test_load_deck_restores_count_only_pools() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        star.deck_save("Saved")
        _pickup(star, "Tips", [1, 2])

        star.deck_load("Saved")

        assert offline.tips.available_count("Tips") == 96


def test_deleted_saved_deck_is_forgotten() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        star.deck_save("Saved")
        _pickup(star, "Tips", [1])
        star.deck_delete_saved("Saved")

        with pytest.warns(OfflineFidelityWarning, match="not known"):
            star.deck_load("Saved")

        assert offline.tips.available_count("Tips") == 95


def test_channel_eject_to_a_full_pool_fails_and_changes_nothing() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 4}) as offline, StarClient(auto_connect=False) as star:
        _pickup(star, "Tips", [1])
        star.tip_pool_reset_tip_counter("Tips")

        with pytest.raises(VenusCommandFailedError, match="no empty slot") as error:
            _eject_to_pool(star, [1])

        assert offline.get_channel(1).tip_loaded is True
        assert offline.tips.available_count("Tips") == 4
    assert _code(error) == ERR_CHANNEL_POOL_FULL


def test_channel_eject_to_a_pool_with_room_returns_the_tip() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 4}) as offline, StarClient(auto_connect=False) as star:
        _pickup(star, "Tips", [1])

        _eject_to_pool(star, [1])

        assert offline.get_channel(1).tip_loaded is False
        assert offline.tips.available_count("Tips") == 4


def test_mixed_pool_eject_rolls_back_the_first_pools_return() -> None:
    with OfflineVenus(tip_pool_counts={"First": 4, "Second": 4}) as offline, StarClient(auto_connect=False) as star:
        _pickup(star, "First", [1])
        _pickup(star, "Second", [2])
        star.tip_pool_reset_tip_counter("Second")

        with pytest.raises(VenusCommandFailedError, match="Second") as error:
            _eject_to_pool(star, [1, 2])

        assert offline.tips.available_count("First") == 3
        assert offline.tips.available_count("Second") == 4
        assert offline.get_channel(1).tip_loaded is True
        assert offline.get_channel(2).tip_loaded is True
    assert _code(error) == ERR_CHANNEL_POOL_FULL


def test_mph96_eject_to_a_full_pool_fails() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 96}) as offline, StarClient(auto_connect=False) as star:
        star.send_command("Instrument", "mph96.tipPickup", {"tipPool": "Tips"})
        star.tip_pool_reset_tip_counter("Tips")

        with pytest.raises(VenusCommandFailedError, match="no empty slot") as error:
            star.send_command("Instrument", "mph96.tipEject", {"ejectMode": "tipPool"})

        assert offline.mph96.tip_loaded is True
    assert _code(error) == ERR_MPH96_POOL_FULL


def test_mph384_eject_to_a_full_pool_fails() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        star.send_command("Instrument", "mph384.tipPickup", {"tipPool": "Tips"})
        star.tip_pool_reset_tip_counter("Tips")

        with pytest.raises(VenusCommandFailedError, match="no empty slot") as error:
            star.send_command("Instrument", "mph384.tipEject", {"ejectMode": "tipPool"})

        assert offline.mph384.tip_loaded is True
    assert _code(error) == ERR_MPH384_POOL_FULL


@pytest.mark.parametrize(
    ("action", "parameters", "pool_size", "code"),
    [
        ("channels.1mL.tipPickup", {"channels": [1, 2, 3]}, 2, ERR_CHANNEL_SHORT),
        ("mph96.tipPickup", {}, 50, ERR_MPH96_SHORT),
        ("mph384.tipPickup", {}, 100, ERR_MPH384_SHORT),
    ],
)
def test_pickup_from_a_short_pool_fails_and_leaves_the_pool_unchanged(
    action: str, parameters: dict[str, Any], pool_size: int, code: int
) -> None:
    with OfflineVenus(tip_pool_counts={"Tips": pool_size}) as offline, StarClient(auto_connect=False) as star:
        with pytest.raises(VenusCommandFailedError, match="tips, but") as error:
            star.send_command("Instrument", action, {**parameters, "tipPool": "Tips"})

        assert offline.tips.available_count("Tips") == pool_size
    assert _code(error) == code


ERR_CHANNEL_POSITIONS_REJECTED = 2003
ERR_CHANNEL_RETURN_REJECTED = 2103
ERR_CHANNEL_POSITION_COUNT = 2104
ERR_MPH96_RETURN_REJECTED = 4104
ERR_MPH384_RETURN_REJECTED = 7103


def _at(rack: str, well: str) -> dict[str, str]:
    return {"labwareId": rack, "wellId": well}


def _channel(star: StarClient, action: str, **parameters: Any) -> None:
    star.send_command("Instrument", f"channels.1mL.{action}", parameters)


def _head(star: StarClient, command: str, **parameters: Any) -> None:
    star.send_command("Instrument", command, parameters)


def _available_wells(offline: OfflineVenus, rack: str) -> set[str]:
    return set(offline.tips.rack(rack).wells_with_tips())


def _empty_rack(offline: OfflineVenus, pool: str, rack: str, wells: Iterable[str]) -> None:
    offline.tips.add_rack(pool, rack, 4, list(wells))
    offline.tips.take_positions([(rack, well) for well in offline.tips.rack(rack).slots])


def test_channel_pickup_with_positions_takes_exactly_those_slots() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])

        _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackB", "C3"), _at("RackA", "E5")])

        assert offline.tips.rack("RackB").empty_wells() == ["C3"]
        assert offline.tips.rack("RackA").empty_wells() == ["E5"]
        assert offline.get_channel(1).pickup_position == ("RackB", "C3")
        assert offline.get_channel(2).pickup_position == ("RackA", "E5")


@pytest.mark.parametrize("wells", [["C3", "C3"], ["C3", "Z9"], ["A1", "C3"]])
def test_channel_pickup_with_bad_positions_fails_and_changes_nothing(wells: list[str]) -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[3], positions=[_at("RackA", "A1")])
        positions = [_at("RackA", well) for well in wells]

        with pytest.raises(VenusCommandFailedError) as error:
            _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=positions)

        assert offline.tips.rack("RackA").empty_wells() == ["A1"]
        assert offline.get_channel(1).tip_loaded is False
        assert offline.get_channel(2).tip_loaded is False
    assert _code(error) == ERR_CHANNEL_POSITIONS_REJECTED


def test_channel_pickup_from_a_pool_records_the_slot_each_channel_got() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        first, second, third = list(offline.tips.rack("RackA").slots)[:3]

        _pickup(star, "Tips", [2, 5, 1])

        assert offline.get_channel(2).pickup_position == ("RackA", first)
        assert offline.get_channel(5).pickup_position == ("RackA", second)
        assert offline.get_channel(1).pickup_position == ("RackA", third)


def test_channel_pickup_with_positions_on_unregistered_labware_uses_the_pool() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])

        _channel(star, "tipPickup", channels=[1], tipPool="Tips", positions=[_at("Plate", "A1")])

        assert offline.tips.available_count("Tips") == 95
        assert offline.get_channel(1).pickup_position == ("RackA", next(iter(offline.tips.rack("RackA").slots)))


def test_channel_pickup_with_positions_on_unregistered_labware_and_no_pool_is_untracked() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _channel(star, "tipPickup", channels=[1], positions=[_at("Plate", "A1")])

        assert offline.get_channel(1).pickup_position == ("Plate", "A1")
        assert offline.get_channel(1).tip_loaded is True


def test_channel_return_eject_puts_each_tip_back_in_its_own_slot() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackA", "E5"), _at("RackA", "A1")])

        _channel(star, "tipEject", channels=[1], ejectMode="return")

        assert offline.tips.rack("RackA").empty_wells() == ["A1"]
        assert offline.get_channel(1).tip_loaded is False
        assert offline.get_channel(1).pickup_position is None
        counter = star.tip_pool_get_tip_counter("Tips").return_parameters
        assert counter.total_available_tips == 95


def test_channel_return_eject_to_an_occupied_slot_fails_and_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[1], tipPool="Tips", positions=[_at("RackA", "E5")])
        star.tip_pool_reset_tip_counter("Tips")

        with pytest.raises(VenusCommandFailedError, match="already holds a tip") as error:
            _channel(star, "tipEject", channels=[1], ejectMode="return")

        assert offline.get_channel(1).tip_loaded is True
        assert offline.get_channel(1).pickup_position == ("RackA", "E5")
    assert _code(error) == ERR_CHANNEL_RETURN_REJECTED


def test_channel_return_eject_from_a_removed_rack_goes_back_to_the_pool() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        positions = [_at("RackA", "A1"), _at("RackB", "B1"), _at("RackB", "C1")]
        _channel(star, "tipPickup", channels=[1, 2, 3], tipPool="Tips", positions=positions)
        star.remove_labware("RackA")

        _channel(star, "tipEject", channels=[1], ejectMode="return")

        assert offline.get_channel(1).pickup_position is None
        assert offline.get_channel(2).pickup_position == ("RackB", "B1")
        assert offline.tips.rack("RackB").empty_wells() == ["C1"]
        assert offline.tips.available_count("Tips") == 95


def test_channel_return_eject_after_the_rack_is_removed_and_re_added_goes_to_the_pool() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[1], tipPool="Tips", positions=[_at("RackA", "A1")])
        star.remove_labware("RackA")
        star.add_tip_rack(RACK, "Carrier", "1", "Tips", "RackA")
        offline.tips.take_positions([("RackA", "A1")])

        _channel(star, "tipEject", channels=[1], ejectMode="return")

        assert offline.get_channel(1).pickup_position is None
        assert offline.tips.available_count("Tips") == 96


def test_channel_pickup_with_fewer_positions_than_channels_takes_the_rest_from_the_pool() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        first, second = list(offline.tips.rack("RackA").slots)[:2]

        _channel(star, "tipPickup", channels=[1, 2, 3], tipPool="Tips", positions=[_at("RackA", "E5")])

        assert offline.get_channel(1).pickup_position == ("RackA", "E5")
        assert offline.get_channel(2).pickup_position == ("RackA", first)
        assert offline.get_channel(3).pickup_position == ("RackA", second)
        assert offline.tips.available_count("Tips") == 93


def test_channel_pickup_with_mixed_registered_and_unregistered_positions_fills_from_the_pool() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        first = next(iter(offline.tips.rack("RackA").slots))

        _channel(
            star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("Plate", "A1"), _at("RackA", "E5")]
        )

        assert offline.get_channel(1).pickup_position == ("RackA", first)
        assert offline.get_channel(2).pickup_position == ("RackA", "E5")
        assert offline.tips.available_count("Tips") == 94


def test_channel_pickup_that_the_pool_cannot_complete_fails_and_changes_nothing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        offline.tips.set_count("Tips", 1)
        before = _available(offline, "Tips")
        (well,) = offline.tips.rack("RackA").wells_with_tips()

        with pytest.raises(VenusCommandFailedError) as error:
            _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackA", well)])

        assert _available(offline, "Tips") == before
        assert offline.get_channel(1).tip_loaded is False
        assert offline.get_channel(2).tip_loaded is False
    assert _code(error) == ERR_CHANNEL_SHORT


def test_channel_return_eject_to_a_count_only_pool_restores_the_count() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 4}) as offline, StarClient(auto_connect=False) as star:
        _pickup(star, "Tips", [1, 2])

        _channel(star, "tipEject", channels=[1, 2], ejectMode="return")

        assert offline.tips.available_count("Tips") == 4


def test_channel_pool_eject_prefers_the_pickup_slot_over_the_first_empty_one() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackA", "E5"), _at("RackA", "A1")])

        _eject_to_pool(star, [1])

        assert offline.tips.rack("RackA").empty_wells() == ["A1"]


def test_channel_pool_eject_of_a_tip_from_no_tracked_pool_is_untracked() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Other", ["RackA"])
        _channel(star, "tipPickup", channels=[1])
        pools = offline.tips.pool_names()
        available = _available(offline, "Other")

        _channel(star, "tipEject", channels=[1], ejectMode="tipPool")

        assert offline.get_channel(1).tip_loaded is False
        assert offline.tips.pool_names() == pools
        assert _available(offline, "Other") == available


def test_channel_waste_eject_leaves_the_slots_empty() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1, 2])

        _channel(star, "tipEject", channels=[1, 2], ejectMode="waste")

        assert offline.tips.available_count("Tips") == 94
        assert offline.get_channel(1).tip_loaded is False


def test_channel_positions_eject_returns_tips_to_the_given_slots() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackA", "A1"), _at("RackB", "B1")])

        _channel(star, "tipEject", channels=[1], ejectMode="positions", positions=[_at("RackB", "B1")])

        assert offline.tips.rack("RackA").empty_wells() == ["A1"]
        assert offline.tips.rack("RackB").empty_wells() == []


def test_channel_positions_eject_to_unregistered_labware_is_untracked() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1])

        _channel(star, "tipEject", channels=[1], ejectMode="positions", positions=[_at("Plate", "A1")])

        assert offline.tips.available_count("Tips") == 95
        assert offline.get_channel(1).tip_loaded is False


def test_channel_positions_eject_with_a_failing_slot_rolls_back_the_others() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _channel(star, "tipPickup", channels=[1, 2], tipPool="Tips", positions=[_at("RackA", "A1"), _at("RackA", "B1")])
        positions = [_at("RackA", "A1"), _at("RackA", "C1")]

        with pytest.raises(VenusCommandFailedError) as error:
            _channel(star, "tipEject", channels=[1, 2], ejectMode="positions", positions=positions)

        assert offline.tips.rack("RackA").empty_wells() == ["A1", "B1"]
        assert offline.get_channel(1).tip_loaded is True
        assert offline.get_channel(2).tip_loaded is True
    assert _code(error) == ERR_CHANNEL_RETURN_REJECTED


def test_channel_positions_eject_with_the_wrong_position_count_fails() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _pickup(star, "Tips", [1, 2])

        with pytest.raises(VenusCommandFailedError, match="1 eject positions") as error:
            _channel(star, "tipEject", channels=[1, 2], ejectMode="positions", positions=[_at("RackA", "A1")])

        assert offline.get_channel(1).tip_loaded is True
    assert _code(error) == ERR_CHANNEL_POSITION_COUNT


def test_mph96_pickup_records_each_wells_origin() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])

        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode="rows", count=1)

        assert offline.mph96.tip_origins == {f"A{column}": ("RackA", f"A{column}") for column in range(1, 13)}


def test_mph96_partial_return_eject_returns_only_the_selected_wells() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode="rows", count=1)

        _head(star, "mph96.tipEject", ejectMode="return", mphSelection=["A1", "A2"])

        assert _available_wells(offline, "RackA") >= {"A1", "A2"}
        assert len(offline.tips.rack("RackA").empty_wells()) == 10
        assert len(offline.mph96.loaded_positions) == 10
        assert set(offline.mph96.tip_origins) == offline.mph96.loaded_positions


def test_mph96_pool_eject_prefers_the_pickup_slot() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _head(star, "mph96.tipPickupPartial", tipPool="Tips", mode="rows", count=1)

        _head(star, "mph96.tipEject", ejectMode="tipPool", mphSelection=["A5"])

        assert "A5" in _available_wells(offline, "RackA")
        assert "A1" not in _available_wells(offline, "RackA")


def test_mph96_waste_eject_leaves_the_slots_empty() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _head(star, "mph96.tipPickup", tipPool="Tips")

        _head(star, "mph96.tipEject", ejectMode="waste")

        assert offline.tips.available_count("Tips") == 0
        assert offline.mph96.tip_origins == {}


def test_mph96_return_eject_to_occupied_slots_fails_and_keeps_the_head_loaded() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _head(star, "mph96.tipPickup", tipPool="Tips")
        star.tip_pool_reset_tip_counter("Tips")

        with pytest.raises(VenusCommandFailedError, match="already holds a tip") as error:
            _head(star, "mph96.tipEject", ejectMode="return")

        assert offline.mph96.tip_count == 96
        assert len(offline.mph96.tip_origins) == 96
    assert _code(error) == ERR_MPH96_RETURN_REJECTED


def test_mph96_return_eject_from_a_removed_rack_fails_when_the_pool_is_full() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        _head(star, "mph96.tipPickup", tipPool="Tips")
        star.remove_labware("RackA")

        with pytest.raises(VenusCommandFailedError, match="no empty slot") as error:
            _head(star, "mph96.tipEject", ejectMode="return")

        assert offline.mph96.tip_loaded is True
    assert _code(error) == ERR_MPH96_POOL_FULL


def test_mph96_return_eject_from_a_removed_rack_goes_back_to_the_pool_when_it_has_room() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        _head(star, "mph96.tipPickup", tipPool="Tips")
        star.remove_labware("RackA")
        offline.tips.take_positions([("RackB", well) for well in offline.tips.rack("RackB").slots])

        _head(star, "mph96.tipEject", ejectMode="return")

        assert offline.mph96.tip_loaded is False
        assert len(_available_wells(offline, "RackB")) == 96


def test_mph384_return_eject_from_a_removed_rack_goes_back_to_the_pool_when_it_has_room() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.tips.add_rack("Tips", "Rack384", 4, MPH384_WELLS)
        offline.tips.add_rack("Tips", "Spare384", 4, MPH384_WELLS)
        _head(star, "mph384.tipPickup", tipPool="Tips")
        offline.tips.remove_rack("Rack384")
        offline._forget_tip_origins("Rack384")
        offline.tips.take_positions([("Spare384", well) for well in MPH384_WELLS])

        _head(star, "mph384.tipEject", ejectMode="return")

        assert offline.mph384.tip_loaded is False
        assert len(_available_wells(offline, "Spare384")) == 384


def test_mph96_positions_eject_returns_to_the_same_wells_of_a_registered_rack() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        _head(star, "mph96.tipPickup", tipPool="Tips")
        offline.tips.take_positions([("RackB", well) for well in offline.tips.rack("RackB").slots])

        _head(star, "mph96.tipEject", ejectMode="positions", labwareName="RackB")

        assert len(_available_wells(offline, "RackB")) == 96
        assert offline.tips.rack("RackA").wells_with_tips() == []
        assert offline.mph96.tip_loaded is False


def test_mph96_positions_eject_to_an_occupied_rack_fails() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA", "RackB"])
        _head(star, "mph96.tipPickup", tipPool="Tips")

        with pytest.raises(VenusCommandFailedError) as error:
            _head(star, "mph96.tipEject", ejectMode="positions", labwareName="RackB")

        assert offline.mph96.tip_count == 96
    assert _code(error) == ERR_MPH96_RETURN_REJECTED


def test_mph96_positions_eject_without_a_registered_rack_is_untracked() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _add_racks(star, "Tips", ["RackA"])
        _head(star, "mph96.tipPickup", tipPool="Tips")

        _head(star, "mph96.tipEject", ejectMode="positions", labwareName="Plate")

        assert offline.tips.available_count("Tips") == 0
        assert offline.mph96.tip_loaded is False


def test_mph384_pickup_records_origins_and_return_eject_restores_them() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.tips.add_rack("Tips", "Rack384", 4, MPH384_WELLS)
        _head(star, "mph384.tipPickup", tipPool="Tips")
        recorded = dict(offline.mph384.tip_origins)

        _head(star, "mph384.tipEject", ejectMode="return")

        assert recorded == {well: ("Rack384", well) for well in MPH384_WELLS}
        assert offline.mph384.tip_origins == {}
        assert len(_available_wells(offline, "Rack384")) == 384


def test_mph384_waste_eject_leaves_the_slots_empty() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        _head(star, "mph384.tipPickup", tipPool="Tips")

        _head(star, "mph384.tipEject", ejectMode="waste")

        assert offline.tips.available_count("Tips") == 0


def test_mph384_pool_eject_returns_the_tips() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        _head(star, "mph384.tipPickup", tipPool="Tips")

        _head(star, "mph384.tipEject", ejectMode="tipPool")

        assert offline.tips.available_count("Tips") == 384


def test_mph384_positions_eject_returns_to_a_registered_rack() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        _head(star, "mph384.tipPickup", tipPool="Tips")
        _empty_rack(offline, "Other", "Rack384", MPH384_WELLS)

        _head(star, "mph384.tipEject", ejectMode="positions", labwareName="Rack384")

        assert len(_available_wells(offline, "Rack384")) == 384
        assert offline.mph384.tip_loaded is False


def test_mph384_positions_eject_to_a_full_rack_fails() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        _head(star, "mph384.tipPickup", tipPool="Tips")
        offline.tips.add_rack("Other", "Full384", 4, MPH384_WELLS)

        with pytest.raises(VenusCommandFailedError) as error:
            _head(star, "mph384.tipEject", ejectMode="positions", labwareName="Full384")

        assert offline.mph384.tip_loaded is True
    assert _code(error) == ERR_MPH384_RETURN_REJECTED


def test_mph384_positions_eject_without_a_registered_rack_is_untracked() -> None:
    with OfflineVenus(tip_pool_counts={"Tips": 384}) as offline, StarClient(auto_connect=False) as star:
        _head(star, "mph384.tipPickup", tipPool="Tips")

        _head(star, "mph384.tipEject", ejectMode="positions", labwareName="Plate")

        assert offline.mph384.tip_loaded is False
        assert offline.tips.available_count("Tips") == 0
