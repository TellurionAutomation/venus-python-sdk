"""Tip pool, tip counter and tip eject behavior of the offline simulator, driven through the SDK."""

from __future__ import annotations

from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.exceptions import VenusCommandFailedError

from venus_run_planner.offline import OfflineVenus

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
