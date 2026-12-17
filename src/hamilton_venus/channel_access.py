"""Channel access planning: which channel takes which position, and in how many steps.

Pure geometry, no instrument access. Follows the rule of the ``CHAN_ACCESS_Sort*``
functions of the VENUS "STAR Channel Tools" library: walk the channels from back to
front and give each the next unused position that shares the step's X, lies at least one
channel raster further forward than the previous channel, and is inside that channel's
Y limits.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: Positions closer than this in X (mm) can be addressed in the same step.
X_TOLERANCE = 0.05
_Y_TOLERANCE = 0.05


class ChannelAccessError(ValueError):
    """A position cannot be reached by any of the offered channels."""


@dataclass(frozen=True)
class ChannelSpec:
    """One physical channel, listed back to front.

    ``number`` is the channel number within its own kind (1 mL and 5 mL channels are
    numbered separately by the SDK).
    """

    number: int
    kind: str
    raster: float
    y_min: float
    y_max: float


@dataclass(frozen=True)
class TargetPoint:
    """A deck position to be visited. ``group`` keeps positions of one labware together."""

    x: float
    y: float
    group: str = ""


@dataclass(frozen=True)
class AccessBatch:
    """One simultaneous channel step: ``channels[i]`` goes to ``points[indices[i]]``."""

    channels: tuple[ChannelSpec, ...]
    indices: tuple[int, ...]

    def pattern(self, total: int) -> list[int]:
        """1/0 per channel number ``1..total`` for the channels this batch uses."""
        used = {channel.number for channel in self.channels}
        return [1 if number in used else 0 for number in range(1, total + 1)]


def _in_reach(channel: ChannelSpec, point: TargetPoint) -> bool:
    return channel.y_min - _Y_TOLERANCE <= point.y <= channel.y_max + _Y_TOLERANCE


def assigned_batch(
    points: Sequence[TargetPoint], channels: Sequence[ChannelSpec], numbers: Sequence[int]
) -> AccessBatch:
    """The single step in which channel ``numbers[i]`` takes ``points[i]``.

    Raises:
        ChannelAccessError: If the channels cannot all be at their positions at once.
        ValueError: If the numbers do not match the points.
    """
    specs = {channel.number: channel for channel in channels}
    if len(numbers) != len(points) or len(set(numbers)) != len(numbers):
        raise ValueError("give one channel for each position, each channel once")
    unknown = [n for n in numbers if n not in specs]
    if unknown:
        raise ValueError(f"no channel(s) {unknown}")
    order = sorted(range(len(numbers)), key=lambda i: numbers[i])
    for position, index in enumerate(order):
        channel, point = specs[numbers[index]], points[index]
        if not _in_reach(channel, point):
            raise ChannelAccessError(f"channel {channel.number} cannot reach y={point.y:.1f}")
        if position:
            behind = order[position - 1]
            gap = channel.raster * (channel.number - numbers[behind])
            if abs(point.x - points[behind].x) > X_TOLERANCE or point.y > points[behind].y - gap + _Y_TOLERANCE:
                raise ChannelAccessError(
                    f"channels {numbers[behind]} and {channel.number} cannot be at their positions at once"
                )
    return AccessBatch(tuple(specs[numbers[i]] for i in order), tuple(order))


def plan_channel_access(
    points: Sequence[TargetPoint],
    channels: Sequence[ChannelSpec],
    *,
    group_by_labware: bool = True,
    sort_by_xy: bool = True,
    paired: Sequence[TargetPoint] | None = None,
) -> list[AccessBatch]:
    """Split *points* into the channel steps needed to visit all of them.

    Args:
        points: Positions to visit.
        channels: Usable channels in physical order, back (highest Y) to front.
        group_by_labware: With ``sort_by_xy``, finish one labware before the next.
        sort_by_xy: Order by X ascending then Y descending. ``False`` keeps the given
            order (grouped by labware when ``group_by_labware`` is set).
        paired: A second position for each point, such as where its liquid goes. A channel
            takes a point only if it can also reach the pair, and every step is valid at
            both, so each position keeps its channel.

    Raises:
        ChannelAccessError: If a position is out of reach of every offered channel.
        ValueError: If no channels are offered.
    """
    if not channels:
        raise ValueError("no channels are available")
    if paired is not None and len(paired) != len(points):
        raise ValueError(f"{len(points)} positions but {len(paired)} paired positions")
    visits = [points] if paired is None else [points, paired]

    order = list(range(len(points)))
    group_rank: dict[str, int] = {}
    for point in points:
        group_rank.setdefault(point.group, len(group_rank))
    if sort_by_xy:
        order.sort(
            key=lambda i: (
                group_rank[points[i].group] if group_by_labware else 0,
                round(points[i].x, 1),
                -points[i].y,
            )
        )
    elif group_by_labware:
        order.sort(key=lambda i: group_rank[points[i].group])

    batches: list[AccessBatch] = []
    remaining = order
    while remaining:
        used_channels: list[ChannelSpec] = []
        used_indices: list[int] = []
        batch_x: list[float] = []
        ceiling = [float("inf")] * len(visits)
        previous: ChannelSpec | None = None
        for channel in channels:
            if previous is not None:
                ceiling = [y - max(previous.raster, channel.raster) for y in ceiling]
            previous = channel
            for index in remaining:
                if index in used_indices:
                    continue
                here = [visit[index] for visit in visits]
                if batch_x and any(abs(p.x - x) > X_TOLERANCE for p, x in zip(here, batch_x, strict=True)):
                    continue
                if any(p.y > y + _Y_TOLERANCE for p, y in zip(here, ceiling, strict=True)):
                    continue
                if not all(_in_reach(channel, p) for p in here):
                    continue
                used_channels.append(channel)
                used_indices.append(index)
                batch_x = [p.x for p in here]
                ceiling = [p.y for p in here]
                break
        if not used_indices:
            here = [visit[remaining[0]] for visit in visits]
            unreachable = next((p for p in here if not any(_in_reach(c, p) for c in channels)), None)
            reach = ", ".join(f"{c.kind} {c.number}: {c.y_min:.1f}..{c.y_max:.1f}" for c in channels)
            if unreachable is None:
                where = " and ".join(f"y={p.y:.1f} ({p.group or 'unnamed labware'})" for p in here)
                raise ChannelAccessError(f"no single channel reaches both {where}. Channel Y limits: {reach}")
            raise ChannelAccessError(
                f"no channel reaches the position at x={unreachable.x:.1f}, y={unreachable.y:.1f} "
                f"({unreachable.group or 'unnamed labware'}). Channel Y limits: {reach}"
            )
        batches.append(AccessBatch(tuple(used_channels), tuple(used_indices)))
        remaining = [i for i in remaining if i not in used_indices]
    return batches
