"""Channel tools: access planning, volume/height, moves, travel lanes and foil piercing.

The SDK counterpart of functions in the VENUS "STAR Channel Tools" and "STAR Pipetting
Tools" libraries. Everything here moves the instrument through normal SDK commands, so
VENUS safety checks apply.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from hamilton_venus import well_volume
from hamilton_venus.mixins._tool_context import (
    SUFFIX,
    channel_specs,
    check_x_reach,
    configuration,
    labware_coordinates,
    labware_definition,
    plan,
    resolve_targets,
    tool_arm,
)
from hamilton_venus.models.enums import TravelLaneSite
from hamilton_venus.models.position import PositionInput
from hamilton_venus.models.tool_results import (
    ChannelAccessPlan,
    ChannelAccessStep,
    ChannelAssignment,
    LabwareHeights,
    LiquidMeasurement,
    MeasuredLiquid,
)

_TRAVERSE_Z = 245.0
#: Deck Y (mm) of each carrier site a travel lane can follow.
_SITE_Y = {
    TravelLaneSite.CARRIER_SITE_1: 530.0,
    TravelLaneSite.CARRIER_SITE_2: 434.0,
    TravelLaneSite.CARRIER_SITE_3: 338.0,
    TravelLaneSite.CARRIER_SITE_4: 242.0,
    TravelLaneSite.CARRIER_SITE_5: 146.0,
}

_logger = logging.getLogger(__name__)


def travel_lanes(
    max_y: Sequence[float], min_y: Sequence[float], raster: float, site: int = TravelLaneSite.MIDDLE_GAP
) -> list[float]:
    """Y of each channel in the travel lanes; see :class:`TravelLaneSite`.

    A channel that cannot reach that far back stays at its own back limit, with the channels
    in front of it following at normal spacing.
    """
    site = TravelLaneSite(site)
    total = len(max_y)
    if site is TravelLaneSite.MIDDLE_GAP:
        split = total if total < 8 else total // 2
        return [max_y[i] - 3.0 if i < split else min_y[i] + 2.0 for i in range(total)]
    lanes: list[float] = []
    for i in range(total):
        behind = lanes[-1] - raster if lanes else _SITE_Y[site]
        lanes.append(min(behind, max_y[i]))
    return lanes


class ChannelToolsCommandsMixin:
    """Mixin with channel access planning and tools built on normal SDK commands."""

    def _channel_call(self: Any, name: str, channel_type: str) -> Any:
        return getattr(self, name + SUFFIX[channel_type])

    def plan_channel_access(
        self: Any,
        positions: PositionInput,
        *,
        target_positions: PositionInput | None = None,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> ChannelAccessPlan:
        """Work out which 1 mL channel reaches which position, and in how many steps.

        Uses the channel count, raster and Y limits of each channel from the instrument
        configuration. Nothing moves. Pipette each step with the channels it names.

        Args:
            positions: Selector strings or positions.
            target_positions: Where each position's liquid goes, one for one. A channel is
                only given a position if it can also reach its target.
            group_by_labware: Finish one labware before the next.
            sort_by_xy: Order by X then Y; ``False`` keeps the order given.
        """
        return self._plan_access(positions, "1ml", target_positions, group_by_labware, sort_by_xy)

    def plan_channel_access_5ml(
        self: Any,
        positions: PositionInput,
        *,
        target_positions: PositionInput | None = None,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> ChannelAccessPlan:
        """Work out which 5 mL channel reaches which position, and in how many steps.

        Uses the channel count, raster and Y limits of each channel from the instrument
        configuration. Nothing moves. Pipette each step with the channels it names.

        Args:
            positions: Selector strings or positions.
            target_positions: Where each position's liquid goes, one for one. A channel is
                only given a position if it can also reach its target.
            group_by_labware: Finish one labware before the next.
            sort_by_xy: Order by X then Y; ``False`` keeps the order given.
        """
        return self._plan_access(positions, "5ml", target_positions, group_by_labware, sort_by_xy)

    def _plan_access(
        self: Any,
        positions: PositionInput,
        channel_type: str,
        target_positions: PositionInput | None,
        group_by_labware: bool,
        sort_by_xy: bool,
    ) -> ChannelAccessPlan:
        selected = tool_arm(configuration(self), channel_type)
        channels = channel_specs(selected.arm, channel_type)
        targets = resolve_targets(self, positions)
        check_x_reach(selected.arm, targets)
        paired = None
        if target_positions is not None:
            paired = resolve_targets(self, target_positions)
            check_x_reach(selected.arm, paired)
        batches = plan(
            targets, channels, group_by_labware=group_by_labware, sort_by_xy=sort_by_xy, paired=paired
        )
        return ChannelAccessPlan(
            steps=[
                ChannelAccessStep(
                    assignments=[
                        ChannelAssignment(
                            channel=c.number,
                            channel_type=c.kind,
                            position=targets[i].position,
                            target=None if paired is None else paired[i].position,
                        )
                        for c, i in zip(batch.channels, batch.indices, strict=True)
                    ]
                )
                for batch in batches
            ]
        )

    def labware_heights(self: Any, labware_name: str) -> LabwareHeights:
        """bottom_z, seal_z, clearance_z, well_depth, well_capacity_ul, opening_x, opening_y of *labware_name*.

        Read from the deck layout and the labware definition. Nothing moves.

        Returns:
            bottom_z: Deck Z of the well bottom (mm).
            seal_z: Deck Z of the top of the wells, where a seal or foil lies (mm). This is
                the ``foil_height`` for ``move_axis_pierce_seal``; add the thickness of
                anything between the labware and the seal.
            clearance_z: Deck Z at which a tip can pass over the wells (mm).
            well_depth: Depth of a well (mm), ``seal_z - bottom_z``.
            well_capacity_ul: Volume of a full well (uL), from the volume model.
            opening_x: Well opening in X (mm); the diameter for a round well.
            opening_y: Well opening in Y (mm); the diameter for a round well.
        """
        well = resolve_targets(self, f"{labware_name}@all")[0]
        opening = well.container.opening_dimensions
        diameter = getattr(opening, "diameter", None)
        return LabwareHeights(
            bottom_z=well.bottom,
            seal_z=well.top,
            clearance_z=well.clearance,
            well_depth=well.container.total_depth,
            well_capacity_ul=well_volume.capacity(well.container),
            opening_x=diameter or getattr(opening, "width", None),
            opening_y=diameter or getattr(opening, "depth", None),
        )

    def labware_volume_for_height(self: Any, labware_name: str, height: float) -> float:
        """Volume (uL) in one container of *labware_name* filled to *height* mm above its bottom."""
        return well_volume.volume_for_height(self._container_of(labware_name), height)

    def labware_height_for_volume(self: Any, labware_name: str, volume: float) -> float:
        """Liquid height (mm above the bottom) of *volume* uL in one container of *labware_name*.

        Uses the labware's volume model, not measured Volume Lookup Tool tables.
        """
        return well_volume.height_for_volume(self._container_of(labware_name), volume)

    def _container_of(self: Any, labware_name: str) -> Any:
        definition = labware_definition(self, labware_name)
        if not definition.container_grids:
            raise ValueError(f"{labware_name!r} has no containers")
        return next(iter(definition.container_grids.values())).container_definition

    def detect_liquid_level_volume(
        self: Any,
        positions: PositionInput,
        tip_pool: str,
        *,
        update_tracking: bool = False,
    ) -> LiquidMeasurement:
        """Pick up tips on 1 mL channels, detect the liquid level at *positions*, then eject to waste.

        Args:
            positions: Containers to measure.
            tip_pool: Tip pool to take conductive tips from.
            update_tracking: Also store the measured volumes in sample tracking.
        """
        return self._detect_volume(positions, tip_pool, "1ml", update_tracking)

    def detect_liquid_level_volume_5ml(
        self: Any,
        positions: PositionInput,
        tip_pool: str,
        *,
        update_tracking: bool = False,
    ) -> LiquidMeasurement:
        """Pick up tips on 5 mL channels, detect the liquid level at *positions*, then eject to waste.

        Args:
            positions: Containers to measure.
            tip_pool: Tip pool to take conductive tips from.
            update_tracking: Also store the measured volumes in sample tracking.
        """
        return self._detect_volume(positions, tip_pool, "5ml", update_tracking)

    def _detect_volume(
        self: Any, positions: PositionInput, tip_pool: str, channel_type: str, update_tracking: bool
    ) -> LiquidMeasurement:
        selected = tool_arm(configuration(self), channel_type)
        targets = resolve_targets(self, positions)
        check_x_reach(selected.arm, targets)
        measurements = []
        for batch in plan(targets, channel_specs(selected.arm, channel_type)):
            channels = [c.number for c in batch.channels]
            self._channel_call("tip_pickup", channel_type)(channels=channels, tip_pool=tip_pool)
            detected = False
            try:
                response = self._channel_call("detect_liquid_level", channel_type)(
                    [targets[i].position for i in batch.indices], channels=channels
                )
                results = {r.channel: r for r in response.return_parameters.channels}
                for channel, index in zip(channels, batch.indices, strict=True):
                    result = results.get(channel)
                    if result is None:
                        raise ValueError(f"liquid level detection returned nothing for channel {channel}")
                    volume = result.liquid_volume_ul or well_volume.volume_for_height(
                        targets[index].container, result.liquid_level_mm
                    )
                    measurements.append(
                        MeasuredLiquid(
                            position=targets[index].position,
                            channel=channel,
                            height_mm=result.liquid_level_mm,
                            volume_ul=volume,
                        )
                    )
                detected = True
            finally:
                # Eject even when detection fails (an empty well), or the next pickup on these channels fails.
                try:
                    self._channel_call("tip_eject", channel_type)(channels=channels)
                except Exception:
                    if detected:
                        raise
                    _logger.warning("Could not eject tips after a failed liquid level detection", exc_info=True)
        if update_tracking:
            for m in measurements:
                self.set_labware_volume(m.position, round(m.volume_ul, 2))
        return LiquidMeasurement(measurements=measurements)

    def move_axis_to_positions(
        self: Any,
        positions: PositionInput,
        *,
        z: float | None = None,
    ) -> ChannelAccessPlan:
        """Move 1 mL channels over *positions*, at traverse height or down to deck height *z*.

        All positions must be reachable in one step.
        """
        return self._move_to_positions(positions, "1ml", z)

    def move_axis_to_positions_5ml(
        self: Any,
        positions: PositionInput,
        *,
        z: float | None = None,
    ) -> ChannelAccessPlan:
        """Move 5 mL channels over *positions*, at traverse height or down to deck height *z*.

        All positions must be reachable in one step.
        """
        return self._move_to_positions(positions, "5ml", z)

    def _move_to_positions(
        self: Any, positions: PositionInput, channel_type: str, z: float | None
    ) -> ChannelAccessPlan:
        selected = tool_arm(configuration(self), channel_type)
        specs = channel_specs(selected.arm, channel_type)
        targets = resolve_targets(self, positions)
        check_x_reach(selected.arm, targets)
        batches = plan(targets, specs)
        if len(batches) != 1:
            raise ValueError(f"the positions need {len(batches)} channel steps; move to one step at a time")
        batch = batches[0]
        channels = [c.number for c in batch.channels]
        move = self._channel_call("move_axis", channel_type)
        move([c.number for c in specs], z=_TRAVERSE_Z)
        move(channels, x=targets[batch.indices[0]].x, y=[targets[i].y for i in batch.indices])
        if z is not None:
            move(channels, z=z)
        return ChannelAccessPlan(
            steps=[
                ChannelAccessStep(
                    assignments=[
                        ChannelAssignment(channel=n, channel_type=channel_type, position=targets[i].position)
                        for n, i in zip(channels, batch.indices, strict=True)
                    ]
                )
            ]
        )

    def move_axis_pierce_seal(
        self: Any,
        positions: PositionInput,
        foil_height: float,
        piercing_depth: float,
        *,
        offset_above: float = 2.0,
    ) -> ChannelAccessPlan:
        """Pierce a foil over *positions* with the tips already on the 1 mL channels.

        Positions that need more than one channel step are pierced with the same tips, which
        can carry liquid between wells. To avoid it, pierce one set of wells for each tip
        pickup, then change tips before pipetting.

        Args:
            positions: Wells to pierce; as many steps as channel access requires.
            foil_height: Deck Z of the foil (mm).
            piercing_depth: How far below the foil to go (mm); never below the well bottom.
            offset_above: Height above the foil to approach from (mm, at most 5).
        """
        return self._pierce_seal(positions, foil_height, piercing_depth, "1ml", offset_above)

    def move_axis_pierce_seal_5ml(
        self: Any,
        positions: PositionInput,
        foil_height: float,
        piercing_depth: float,
        *,
        offset_above: float = 2.0,
    ) -> ChannelAccessPlan:
        """Pierce a foil over *positions* with the tips already on the 5 mL channels.

        Positions that need more than one channel step are pierced with the same tips, which
        can carry liquid between wells. To avoid it, pierce one set of wells for each tip
        pickup, then change tips before pipetting.

        Args:
            positions: Wells to pierce; as many steps as channel access requires.
            foil_height: Deck Z of the foil (mm).
            piercing_depth: How far below the foil to go (mm); never below the well bottom.
            offset_above: Height above the foil to approach from (mm, at most 5).
        """
        return self._pierce_seal(positions, foil_height, piercing_depth, "5ml", offset_above)

    def _pierce_seal(
        self: Any,
        positions: PositionInput,
        foil_height: float,
        piercing_depth: float,
        channel_type: str,
        offset_above: float,
    ) -> ChannelAccessPlan:
        selected = tool_arm(configuration(self), channel_type)
        specs = channel_specs(selected.arm, channel_type)
        targets = resolve_targets(self, positions)
        check_x_reach(selected.arm, targets)
        batches = plan(targets, specs)
        self._require_tips(channel_type, sorted({c.number for b in batches for c in b.channels}))

        above = foil_height + min(abs(offset_above), 5.0)
        pierce = foil_height - abs(piercing_depth)
        clear = foil_height + 5.0
        everything = [c.number for c in specs]
        move = self._channel_call("move_axis", channel_type)
        same_labware = len({t.position.labware for t in targets}) == 1
        steps = []
        move(everything, z=_TRAVERSE_Z)
        try:
            for number, batch in enumerate(batches):
                channels = [c.number for c in batch.channels]
                if number and not same_labware:
                    move(everything, z=_TRAVERSE_Z)
                move(channels, x=targets[batch.indices[0]].x, y=[targets[i].y for i in batch.indices])
                move(channels, z=above)
                move(channels, z=[max(pierce, targets[i].bottom) for i in batch.indices])
                move(channels, z=clear)
                steps.append(
                    ChannelAccessStep(
                        assignments=[
                            ChannelAssignment(channel=n, channel_type=channel_type, position=targets[i].position)
                            for n, i in zip(channels, batch.indices, strict=True)
                        ]
                    )
                )
        finally:
            move(everything, z=_TRAVERSE_Z)
        return ChannelAccessPlan(steps=steps)

    def _require_tips(self: Any, channel_type: str, channels: Sequence[int]) -> None:
        if getattr(self, "simulate", False):
            return  # the simulator reports no tips even after a pickup
        status = self._channel_call("get_status", channel_type)().return_parameters.channel_status
        loaded = {s.channel for s in status if s.tip_loaded}
        missing = [n for n in channels if n not in loaded]
        if missing:
            raise ValueError(f"no tips on {channel_type} channel(s) {missing}")

    def _to_travel_lanes(self: Any, channel_type: str, site: TravelLaneSite) -> None:
        selected = tool_arm(configuration(self), channel_type)
        specs = channel_specs(selected.arm, channel_type)
        lanes = travel_lanes([c.y_max for c in specs], [c.y_min for c in specs], specs[0].raster, site)
        numbers = [c.number for c in specs]
        move = self._channel_call("move_axis", channel_type)
        move(numbers, z=_TRAVERSE_Z)
        move(numbers, y=lanes)

    def _in_travel_lanes(
        self: Any, positions: PositionInput, channel_type: str, x_offset: float, site: TravelLaneSite
    ) -> ChannelAccessPlan:
        targets = resolve_targets(self, positions)
        origin = labware_coordinates(self, targets[0].position.labware).origin
        if origin is None:
            raise ValueError("the labware reports no origin")
        self._to_travel_lanes(channel_type, site)
        selected = tool_arm(configuration(self), channel_type)
        numbers = [c.number for c in channel_specs(selected.arm, channel_type)]
        self._channel_call("move_axis", channel_type)(numbers, x=origin.x + x_offset)
        return self._move_to_positions(positions, channel_type, None)

    def move_axis_to_travel_lanes(self: Any, *, site: TravelLaneSite = TravelLaneSite.MIDDLE_GAP) -> None:
        """Raise the 1 mL channels and move them into travel lanes.

        Args:
            site: Where the channels line up, a :class:`TravelLaneSite`: ``MIDDLE_GAP``
                (default) or ``CARRIER_SITE_1`` (back) to ``CARRIER_SITE_5`` (front).
        """
        self._to_travel_lanes("1ml", site)

    def move_axis_to_travel_lanes_5ml(self: Any, *, site: TravelLaneSite = TravelLaneSite.MIDDLE_GAP) -> None:
        """Raise the 5 mL channels and move them into travel lanes.

        Args:
            site: Where the channels line up, a :class:`TravelLaneSite`: ``MIDDLE_GAP``
                (default) or ``CARRIER_SITE_1`` (back) to ``CARRIER_SITE_5`` (front).
        """
        self._to_travel_lanes("5ml", site)

    def move_axis_in_travel_lanes(
        self: Any, positions: PositionInput, *, x_offset: float = 0.0, site: TravelLaneSite = TravelLaneSite.MIDDLE_GAP
    ) -> ChannelAccessPlan:
        """Travel in the lanes to the labware of *positions*, then move the 1 mL channels over them.

        The arm moves in X with the channels in the travel lanes, to the labware origin
        plus *x_offset*, before the channels spread out to the targets.

        *site* is a :class:`TravelLaneSite`: ``MIDDLE_GAP`` (default) or ``CARRIER_SITE_1``
        (back) to ``CARRIER_SITE_5`` (front).
        """
        return self._in_travel_lanes(positions, "1ml", x_offset, site)

    def move_axis_in_travel_lanes_5ml(
        self: Any, positions: PositionInput, *, x_offset: float = 0.0, site: TravelLaneSite = TravelLaneSite.MIDDLE_GAP
    ) -> ChannelAccessPlan:
        """Travel in the lanes to the labware of *positions*, then move the 5 mL channels over them.

        The arm moves in X with the channels in the travel lanes, to the labware origin
        plus *x_offset*, before the channels spread out to the targets.

        *site* is a :class:`TravelLaneSite`: ``MIDDLE_GAP`` (default) or ``CARRIER_SITE_1``
        (back) to ``CARRIER_SITE_5`` (front).
        """
        return self._in_travel_lanes(positions, "5ml", x_offset, site)

    def move_axis_to_back(self: Any, channels: list[int]) -> None:
        """Raise all 1 mL channels and move *channels* to their back Y limit, out of the way.

        For use after pipetting from a single source.
        """
        self._move_to_back(channels, "1ml")

    def move_axis_to_back_5ml(self: Any, channels: list[int]) -> None:
        """Raise all 5 mL channels and move *channels* to their back Y limit, out of the way.

        For use after pipetting from a single source.
        """
        self._move_to_back(channels, "5ml")

    def _move_to_back(self: Any, channels: list[int], channel_type: str) -> None:
        selected = tool_arm(configuration(self), channel_type)
        specs = {c.number: c for c in channel_specs(selected.arm, channel_type)}
        move = self._channel_call("move_axis", channel_type)
        move(list(specs), z=_TRAVERSE_Z)
        for number in sorted(channels):
            move([number], y=specs[number].y_max - 1.0)
