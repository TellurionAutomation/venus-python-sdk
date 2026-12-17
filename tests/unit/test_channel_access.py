from __future__ import annotations

import pytest

from hamilton_venus.channel_access import (
    ChannelAccessError,
    ChannelSpec,
    TargetPoint,
    assigned_batch,
    plan_channel_access,
)
from hamilton_venus.mixins.channel_tools_commands import travel_lanes
from hamilton_venus.models.enums import TravelLaneSite


def _channels(count: int, *, kind: str = "1ml", raster: float = 9.0, top: float = 600.0, front: float = 6.0):
    return [
        ChannelSpec(i + 1, kind, raster, y_min=front + raster * (count - 1 - i), y_max=top - raster * i)
        for i in range(count)
    ]


def _column(x: float, count: int = 8, top: float = 400.0, pitch: float = 9.0, group: str = "p"):
    return [TargetPoint(x, top - i * pitch, group) for i in range(count)]


def test_one_column_is_one_step():
    (batch,) = plan_channel_access(_column(100.0), _channels(8))
    assert [c.number for c in batch.channels] == list(range(1, 9))
    assert batch.indices == tuple(range(8))
    assert batch.pattern(8) == [1] * 8


def test_each_column_is_its_own_step_and_order_is_by_x_then_back_to_front():
    points = _column(109.0)[::-1] + _column(100.0)
    batches = plan_channel_access(points, _channels(8))
    assert [points[i].x for i in batches[0].indices] == [100.0] * 8
    assert [points[i].y for i in batches[1].indices] == sorted((p.y for p in points[:8]), reverse=True)


def test_384_well_column_takes_every_other_row():
    batches = plan_channel_access(_column(100.0, 16, pitch=4.5), _channels(8))
    assert [b.indices for b in batches] == [(0, 2, 4, 6, 8, 10, 12, 14), (1, 3, 5, 7, 9, 11, 13, 15)]


def test_back_position_is_left_to_a_back_channel_on_a_12_channel_arm():
    # Channel 12 cannot reach the back of the deck and channel 1 cannot reach the front.
    channels = _channels(12)
    (batch,) = plan_channel_access([TargetPoint(100.0, 596.0)], channels)
    assert [c.number for c in batch.channels] == [1]
    (batch,) = plan_channel_access([TargetPoint(100.0, 8.0)], channels)
    assert [c.number for c in batch.channels] == [12]


def test_5ml_channels_keep_their_own_raster():
    batches = plan_channel_access(_column(100.0), _channels(4, kind="5ml", raster=18.0))
    assert [b.indices for b in batches] == [(0, 2, 4, 6), (1, 3, 5, 7)]


def test_unreachable_position_raises():
    with pytest.raises(ChannelAccessError, match="no channel reaches"):
        plan_channel_access([TargetPoint(100.0, 700.0, "plate")], _channels(8))


def test_given_order_is_kept_without_xy_sorting():
    points = [TargetPoint(200.0, 300.0, "b"), TargetPoint(100.0, 300.0, "a")]
    batches = plan_channel_access(points, _channels(8), sort_by_xy=False)
    assert [b.indices for b in batches] == [(0,), (1,)]


def test_paired_positions_move_to_a_channel_that_reaches_both():
    # Channel 1 reaches the source A1 but not the target A1, which is too far forward.
    channels = _channels(12)
    source, target = _column(100.0), _column(500.0, top=100.0, group="t")
    batches = plan_channel_access(source, channels, paired=target)

    assert batches[0].channels[0].number == 2
    assert batches[0].indices[0] == 0
    assert sorted(i for b in batches for i in b.indices) == list(range(8))


def test_paired_positions_split_where_the_targets_do_not_line_up():
    row = [TargetPoint(500.0 + 9 * i, 400.0, "t") for i in range(8)]
    batches = plan_channel_access(_column(100.0), _channels(8), paired=row)
    assert [b.indices for b in batches] == [(i,) for i in range(8)]


def test_pair_no_single_channel_reaches_raises():
    with pytest.raises(ChannelAccessError, match="no single channel"):
        plan_channel_access([TargetPoint(100.0, 596.0)], _channels(12), paired=[TargetPoint(200.0, 8.0)])


def test_assigned_channels_are_checked():
    points = _column(100.0, 3)
    batch = assigned_batch(points, _channels(8), [2, 3, 4])
    assert batch.pattern(8) == [0, 1, 1, 1, 0, 0, 0, 0]
    with pytest.raises(ChannelAccessError, match="at once"):
        assigned_batch(points, _channels(8), [4, 3, 2])


def test_travel_lanes_follow_the_site_from_the_back():
    lanes = travel_lanes([605.5 - 9 * i for i in range(8)], [143.0 - 9 * i for i in range(8)], 9.0,
                         TravelLaneSite.CARRIER_SITE_2)
    assert lanes == [434.0 - 9 * i for i in range(8)]


def test_travel_lanes_stay_within_each_back_limit():
    """The 5 mL channels cannot reach the back edge of site 1."""
    max_y = [524.5, 506.5, 488.5, 470.5]
    assert travel_lanes(max_y, [71.0, 53.0, 35.0, 17.0], 18.0, TravelLaneSite.CARRIER_SITE_1) == max_y
