"""Unit tests for the pure tip model."""

from __future__ import annotations

import pytest

from venus_run_planner._offline_simulation._tip_model import (
    TipErrorKind,
    TipModel,
    TipRuleError,
    TipSlot,
    virtual_rack_name,
)

WELLS = ["A1", "B1", "C1", "D1"]


def model_with(*racks: tuple[str, str], wells: list[str] | None = None) -> TipModel:
    model = TipModel()
    for pool, rack in racks:
        model.add_rack(pool, rack, 1, wells or WELLS)
    return model


def kind_of(excinfo: pytest.ExceptionInfo[TipRuleError]) -> TipErrorKind:
    return excinfo.value.kind


def snapshot(model: TipModel) -> dict[str, object]:
    return {
        pool: (
            model.tip_type(pool),
            [(rack.name, rack.tip_type, rack.virtual, dict(rack.slots)) for rack in model.racks_in(pool)],
        )
        for pool in model.pool_names()
    }


# Racks and pools


def test_add_rack_starts_with_all_wells_present() -> None:
    model = model_with(("P", "R1"))

    assert set(model.rack("R1").slots.values()) == {TipSlot.PRESENT}
    assert model.available_count("P") == 4


def test_add_rack_duplicate_name_in_any_case_raises_and_leaves_model_unchanged() -> None:
    model = model_with(("P", "R1"))
    model.take_from_pool("P", 1)
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.add_rack("Q", "r1", 2, WELLS)

    assert kind_of(excinfo) is TipErrorKind.RACK_EXISTS
    assert snapshot(model) == before
    assert not model.has_pool("Q")


def test_pool_takes_tip_type_of_first_rack_and_racks_append_in_order() -> None:
    model = TipModel()
    model.add_rack("P", "R1", 1, WELLS)
    model.add_rack("P", "R2", 5, WELLS)

    assert model.tip_type("P") == 1
    assert [rack.name for rack in model.racks_in("P")] == ["R1", "R2"]


def test_add_rack_drops_the_pools_virtual_rack() -> None:
    model = TipModel()
    model.ensure_pool("P", 8, 1)

    model.add_rack("P", "R1", 1, WELLS)

    assert [rack.name for rack in model.racks_in("P")] == ["R1"]
    assert not model.has_rack(virtual_rack_name("P"))


def test_remove_rack_keeps_pool_and_shrinks_its_racks() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))

    model.remove_rack("r1")

    assert not model.has_rack("R1")
    assert [rack.name for rack in model.racks_in("P")] == ["R2"]
    model.remove_rack("R2")
    assert model.has_pool("P")
    assert model.racks_in("P") == []


def test_remove_unknown_rack_is_a_no_op() -> None:
    model = model_with(("P", "R1"))

    model.remove_rack("nope")

    assert model.has_rack("R1")


def test_ensure_pool_creates_virtual_rack_with_capacity() -> None:
    model = TipModel()

    model.ensure_pool("P", 5, 3)

    (rack,) = model.racks_in("P")
    assert rack.name == virtual_rack_name("P")
    assert rack.virtual
    assert list(rack.slots) == ["1", "2", "3", "4", "5"]
    assert model.capacity("P") == 5
    assert model.available_count("P") == 5
    assert model.tip_type("P") == 3


def test_ensure_pool_partial_available_fills_first_slots() -> None:
    model = TipModel()

    model.ensure_pool("P", 5, 1, available=2)

    assert model.available("P") == {virtual_rack_name("P"): ["1", "2"]}
    assert model.empty("P") == {virtual_rack_name("P"): ["3", "4", "5"]}


@pytest.mark.parametrize(("available", "expected"), [(-3, 0), (99, 5), (0, 0)])
def test_ensure_pool_clamps_available(available: int, expected: int) -> None:
    model = TipModel()

    model.ensure_pool("P", 5, 1, available=available)

    assert model.available_count("P") == expected
    assert model.capacity("P") == 5


def test_ensure_pool_leaves_pool_with_racks_untouched() -> None:
    model = model_with(("P", "R1"))
    model.take_from_pool("P", 1)

    model.ensure_pool("P", 10, 2, available=10)

    assert [rack.name for rack in model.racks_in("P")] == ["R1"]
    assert model.available_count("P") == 3


def test_ensure_pool_gives_pool_emptied_by_remove_rack_a_virtual_rack() -> None:
    model = model_with(("P", "R1"))
    model.remove_rack("R1")

    model.ensure_pool("P", 3, 1)

    assert [rack.name for rack in model.racks_in("P")] == [virtual_rack_name("P")]
    assert model.available_count("P") == 3


# Lookups


def test_has_pool_is_case_sensitive_and_has_rack_is_not() -> None:
    model = model_with(("P", "R1"))

    assert model.has_pool("P")
    assert not model.has_pool("p")
    assert model.has_rack("r1")
    assert not model.has_rack("R2")


def test_pool_names_are_in_creation_order() -> None:
    model = model_with(("B", "R1"), ("A", "R2"), ("B", "R3"))

    assert model.pool_names() == ["B", "A"]


def test_unknown_pool_and_rack_lookups_raise() -> None:
    model = TipModel()

    with pytest.raises(TipRuleError) as pool_error:
        model.pool("P")
    with pytest.raises(TipRuleError) as rack_error:
        model.rack("R")

    assert kind_of(pool_error) is TipErrorKind.UNKNOWN_POOL
    assert kind_of(rack_error) is TipErrorKind.UNKNOWN_RACK
    assert "P" in pool_error.value.message
    assert "R" in rack_error.value.message


def test_racks_in_unknown_pool_raises() -> None:
    with pytest.raises(TipRuleError) as excinfo:
        TipModel().racks_in("P")

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_POOL


# Counters


def test_counters_derive_from_slots() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))
    model.take_positions([("R1", "A1"), ("R2", "B1")])

    assert model.available("P") == {"R1": ["B1", "C1", "D1"], "R2": ["A1", "C1", "D1"]}
    assert model.empty("P") == {"R1": ["A1"], "R2": ["B1"]}
    assert model.available_count("P") == 6
    assert model.capacity("P") == 8
    assert model.consumed_count("P") == 2


def test_returned_slot_counts_as_available() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1")])
    model.return_to_positions([("R1", "A1")])

    assert model.rack("R1").slots["A1"] is TipSlot.USED_RETURNED
    assert model.available_count("P") == 4
    assert model.consumed_count("P") == 0


def test_reset_fills_every_slot() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))
    model.set_count("P", 0)

    model.reset("P")

    assert model.available_count("P") == 8
    assert set(model.rack("R1").slots.values()) == {TipSlot.PRESENT}


def test_set_count_spans_racks_in_pool_order() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))

    model.set_count("P", 6)

    assert model.available("P") == {"R1": WELLS, "R2": ["A1", "B1"]}


def test_set_count_zero_empties_everything() -> None:
    model = model_with(("P", "R1"))

    model.set_count("P", 0)

    assert model.available_count("P") == 0


def test_set_count_above_capacity_fills_everything_and_negative_empties() -> None:
    model = model_with(("P", "R1"))

    model.set_count("P", 100)
    assert model.available_count("P") == 4

    model.set_count("P", -5)
    assert model.available_count("P") == 0


def test_set_available_keeps_only_listed_wells_and_empties_unlisted_racks() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))

    model.set_available("P", {"r1": ["B1", "D1"]})

    assert model.available("P") == {"R1": ["B1", "D1"], "R2": []}


def test_set_available_same_rack_under_different_case_unions_wells() -> None:
    model = model_with(("P", "R1"))

    model.set_available("P", {"R1": ["A1"], "r1": ["C1"]})

    assert model.available("P") == {"R1": ["A1", "C1"]}


def test_set_available_unknown_rack_raises_and_changes_nothing() -> None:
    model = model_with(("P", "R1"), ("Q", "R2"))
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.set_available("P", {"R1": ["A1"], "R2": ["A1"]})

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_RACK
    assert snapshot(model) == before


def test_set_available_unknown_well_raises_and_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.set_available("P", {"R1": ["A1", "Z9"]})

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_WELL
    assert "Z9" in excinfo.value.message
    assert snapshot(model) == before


# take_from_pool


def test_take_from_pool_follows_pool_order_and_skips_empty_slots() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))
    model.take_positions([("R1", "B1"), ("R1", "C1")])

    picked = model.take_from_pool("P", 4)

    assert picked == [("R1", "A1"), ("R1", "D1"), ("R2", "A1"), ("R2", "B1")]
    assert model.available_count("P") == 8 - 2 - 4


def test_take_from_pool_not_enough_tips_takes_nothing() -> None:
    model = model_with(("P", "R1"))
    model.set_count("P", 2)

    with pytest.raises(TipRuleError) as excinfo:
        model.take_from_pool("P", 3)

    assert kind_of(excinfo) is TipErrorKind.NOT_ENOUGH_TIPS
    assert model.available_count("P") == 2


def test_take_from_pool_zero_takes_nothing() -> None:
    model = model_with(("P", "R1"))

    assert model.take_from_pool("P", 0) == []
    assert model.available_count("P") == 4


def test_take_from_pool_negative_count_raises_value_error() -> None:
    model = model_with(("P", "R1"))

    with pytest.raises(ValueError, match="-1"):
        model.take_from_pool("P", -1)


def test_take_from_unknown_pool_raises() -> None:
    with pytest.raises(TipRuleError) as excinfo:
        TipModel().take_from_pool("P", 1)

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_POOL


# take_positions


def test_take_positions_empties_those_slots_case_insensitively() -> None:
    model = model_with(("P", "R1"))

    model.take_positions([("r1", "A1"), ("R1", "C1")])

    assert model.available("P") == {"R1": ["B1", "D1"]}


def test_take_positions_empty_slot_raises_and_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "B1")])
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.take_positions([("R1", "A1"), ("R1", "B1")])

    assert kind_of(excinfo) is TipErrorKind.SLOT_EMPTY
    assert snapshot(model) == before


def test_take_positions_unknown_rack_or_well_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    before = snapshot(model)

    with pytest.raises(TipRuleError) as rack_error:
        model.take_positions([("R1", "A1"), ("R9", "A1")])
    with pytest.raises(TipRuleError) as well_error:
        model.take_positions([("R1", "A1"), ("R1", "Z9")])

    assert kind_of(rack_error) is TipErrorKind.UNKNOWN_RACK
    assert kind_of(well_error) is TipErrorKind.UNKNOWN_WELL
    assert snapshot(model) == before


def test_take_positions_duplicate_slot_under_different_rack_case_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.take_positions([("R1", "A1"), ("r1", "A1")])

    assert kind_of(excinfo) is TipErrorKind.DUPLICATE_SLOT
    assert snapshot(model) == before


# take_footprint


def test_take_footprint_takes_first_rack_holding_whole_footprint() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))

    taken = model.take_footprint("P", ["B1", "A1"])

    assert taken == [("R1", "B1"), ("R1", "A1")]
    assert model.available("P")["R1"] == ["C1", "D1"]
    assert model.available("P")["R2"] == WELLS


def test_take_footprint_skips_partly_used_rack() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))
    model.take_positions([("R1", "B1")])

    taken = model.take_footprint("P", ["A1", "B1"])

    assert taken == [("R2", "A1"), ("R2", "B1")]
    assert model.available("P")["R1"] == ["A1", "C1", "D1"]


def test_take_footprint_well_missing_from_rack_is_not_held() -> None:
    model = model_with(("P", "R1"))

    with pytest.raises(TipRuleError) as excinfo:
        model.take_footprint("P", ["A1", "Z9"])

    assert kind_of(excinfo) is TipErrorKind.NOT_ENOUGH_TIPS
    assert model.available_count("P") == 4


def test_take_footprint_rejects_a_repeated_well_and_takes_nothing() -> None:
    model = model_with(("P", "R1"))
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.take_footprint("P", ["A1", "A1"])

    assert kind_of(excinfo) is TipErrorKind.DUPLICATE_SLOT
    assert snapshot(model) == before


def test_take_footprint_on_virtual_rack_takes_any_tips() -> None:
    model = TipModel()
    model.ensure_pool("P", 6, 1, available=4)

    taken = model.take_footprint("P", ["X", "Y", "Z"])

    name = virtual_rack_name("P")
    assert taken == [(name, "1"), (name, "2"), (name, "3")]
    assert model.available_count("P") == 1


def test_take_footprint_virtual_rack_with_too_few_tips_raises_and_changes_nothing() -> None:
    model = TipModel()
    model.ensure_pool("P", 6, 1, available=2)

    with pytest.raises(TipRuleError) as excinfo:
        model.take_footprint("P", ["X", "Y", "Z"])

    assert kind_of(excinfo) is TipErrorKind.NOT_ENOUGH_TIPS
    assert model.available_count("P") == 2


def test_take_footprint_with_no_wells_takes_nothing() -> None:
    model = model_with(("P", "R1"))

    assert model.take_footprint("P", []) == []
    assert model.available_count("P") == 4


def test_take_footprint_not_enough_tips_when_no_rack_holds_footprint() -> None:
    model = model_with(("P", "R1"), ("P", "R2"))
    model.take_positions([("R1", "A1"), ("R2", "B1")])

    with pytest.raises(TipRuleError) as excinfo:
        model.take_footprint("P", ["A1", "B1"])

    assert kind_of(excinfo) is TipErrorKind.NOT_ENOUGH_TIPS
    assert model.available_count("P") == 6


def test_take_footprint_unknown_pool_raises_even_without_wells() -> None:
    with pytest.raises(TipRuleError) as excinfo:
        TipModel().take_footprint("P", [])

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_POOL


# return_to_positions


def test_return_to_positions_marks_slots_used_returned() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1"), ("R1", "B1")])

    model.return_to_positions([("r1", "A1"), ("R1", "B1")])

    assert model.rack("R1").slots["A1"] is TipSlot.USED_RETURNED
    assert model.available("P") == {"R1": WELLS}


def test_return_to_positions_occupied_slot_takes_nothing() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1")])
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.return_to_positions([("R1", "A1"), ("R1", "B1")])

    assert kind_of(excinfo) is TipErrorKind.SLOT_OCCUPIED
    assert snapshot(model) == before


def test_return_to_positions_duplicate_slot_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1")])
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.return_to_positions([("R1", "A1"), ("r1", "A1")])

    assert kind_of(excinfo) is TipErrorKind.DUPLICATE_SLOT
    assert snapshot(model) == before


# return_to_pool


def test_return_to_pool_puts_tip_back_at_empty_origin() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1"), ("R1", "C1")])

    result = model.return_to_pool("P", [("r1", "C1")])

    assert result == [("R1", "C1")]
    assert model.rack("R1").slots["C1"] is TipSlot.USED_RETURNED
    assert model.rack("R1").slots["A1"] is TipSlot.EMPTY


def test_return_to_pool_none_origin_does_not_steal_a_later_origin_slot() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1"), ("R1", "B1")])

    result = model.return_to_pool("P", [None, ("R1", "A1")])

    assert result == [("R1", "B1"), ("R1", "A1")]


def test_return_to_pool_occupied_or_foreign_origin_falls_back_to_first_empty() -> None:
    model = model_with(("P", "R1"), ("Q", "R2"))
    model.take_positions([("R1", "B1"), ("R1", "C1"), ("R2", "A1")])

    result = model.return_to_pool("P", [("R1", "A1"), ("R2", "A1")])

    assert result == [("R1", "B1"), ("R1", "C1")]
    assert model.rack("R2").slots["A1"] is TipSlot.EMPTY


def test_return_to_pool_repeated_origin_second_tip_falls_back() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1"), ("R1", "B1")])

    result = model.return_to_pool("P", [("R1", "B1"), ("R1", "B1")])

    assert result == [("R1", "B1"), ("R1", "A1")]


def test_return_to_pool_full_raises_and_changes_nothing() -> None:
    model = model_with(("P", "R1"))
    model.take_positions([("R1", "A1")])
    before = snapshot(model)

    with pytest.raises(TipRuleError) as excinfo:
        model.return_to_pool("P", [None, None])

    assert kind_of(excinfo) is TipErrorKind.POOL_FULL
    assert snapshot(model) == before


def test_return_to_pool_with_no_origins_returns_nothing() -> None:
    model = model_with(("P", "R1"))

    assert model.return_to_pool("P", []) == []


def test_return_to_pool_unknown_pool_raises() -> None:
    with pytest.raises(TipRuleError) as excinfo:
        TipModel().return_to_pool("P", [None])

    assert kind_of(excinfo) is TipErrorKind.UNKNOWN_POOL


# clone and restore


def test_clone_is_independent_of_the_original() -> None:
    model = model_with(("P", "R1"))
    copy = model.clone()

    model.take_from_pool("P", 2)
    copy.add_rack("Q", "R2", 1, WELLS)
    copy.remove_rack("R1")

    assert model.available_count("P") == 2
    assert model.has_rack("R1")
    assert not model.has_rack("R2")
    assert copy.has_pool("Q")
    assert not copy.has_rack("R1")


def test_clone_preserves_state_and_virtual_racks() -> None:
    model = TipModel()
    model.ensure_pool("P", 4, 7, available=3)
    model.add_rack("Q", "R1", 1, WELLS)
    model.take_positions([("R1", "A1")])

    copy = model.clone()

    assert copy.pool_names() == ["P", "Q"]
    assert copy.tip_type("P") == 7
    assert copy.rack(virtual_rack_name("P")).virtual
    assert snapshot(copy) == snapshot(model)


def test_restore_replaces_state_and_stays_independent_of_the_source() -> None:
    model = model_with(("P", "R1"))
    saved = model.clone()
    model.take_from_pool("P", 3)
    model.add_rack("Q", "R2", 1, WELLS)

    model.restore(saved)
    saved.take_from_pool("P", 1)

    assert model.available_count("P") == 4
    assert not model.has_pool("Q")
    assert not model.has_rack("R2")
