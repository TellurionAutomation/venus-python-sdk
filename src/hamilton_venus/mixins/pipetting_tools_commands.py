"""Fixed-height aspirate, dispense and mix, the SDK counterpart of "STAR Pipetting Tools".

These commands drive the instrument with **firmware commands**. VENUS does not check the
movement for collisions, does not learn what is in the tips and offers no error recovery
dialog. Check the deck, the heights and the positions before using them.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise
from typing import Any

from hamilton_venus import well_volume
from hamilton_venus.channel_access import TargetPoint, assigned_batch
from hamilton_venus.constants import OVERRIDE_SAFETY_CHECKS
from hamilton_venus.deck_geometry import covering_labware
from hamilton_venus.exceptions import FirmwareError, VenusCommandFailedError
from hamilton_venus.firmware import commands as fw
from hamilton_venus.firmware.reply import RESET_AFTER, error_code
from hamilton_venus.mixins._tool_context import (
    Target,
    ToolArm,
    channel_specs,
    check_x_reach,
    configuration,
    deck_layout,
    instrument_family,
    labware_coordinates,
    liquid_definition,
    per_position,
    plan,
    resolve_targets,
    tool_arm,
)
from hamilton_venus.models.position import PositionInput
from hamilton_venus.models.tool_results import FirmwareStep, FixedHeightEndPosition, FixedHeightResult

logger = logging.getLogger(__name__)

_HEAD_PITCH = 9.0
# Distance between the outermost tips of the 96 head: 12 columns by 8 rows.
_HEAD_SPAN_X, _HEAD_SPAN_Y = 11 * _HEAD_PITCH, 7 * _HEAD_PITCH

_End = FixedHeightEndPosition | str


def correct_volume(points: Sequence[Any], volume: float) -> float:
    """*volume* through the liquid class correction curve (linear between points)."""
    curve = sorted((p.targeted_volume, p.corrected_volume) for p in points)
    if not curve:
        return volume
    if not curve[0][0] <= volume <= curve[-1][0]:
        raise ValueError(
            f"{volume} uL is outside the liquid class correction curve ({curve[0][0]}..{curve[-1][0]} uL)"
        )
    for (low, low_value), (high, high_value) in pairwise(curve):
        if low <= volume <= high:
            if high == low:
                return float(high_value)
            return float(low_value + (high_value - low_value) * (volume - low) / (high - low))
    return float(curve[0][1])


def follow_distance(target: Target, height: float, volume: float, *, aspirate: bool) -> float:
    """How far the tip moves to follow the liquid surface while *volume* uL goes in or out."""
    start = well_volume.volume_for_height(target.container, height)
    if aspirate:
        if volume > start:
            return height
        return max(0.0, height - well_volume.height_for_volume(target.container, start - volume))
    final = min(start + volume, well_volume.capacity(target.container))
    return max(0.0, well_volume.height_for_volume(target.container, final) - height)


def _liquid_values(definition: Any, step: str, volume: float, *, head: bool = False) -> fw.Liquid:
    """Firmware liquid handling values for ``"aspirate"``, ``"dispense"`` or ``"mix"``."""
    properties = definition.pipetting_properties
    corrected = correct_volume(properties.correction, volume)
    if step == "dispense":
        d = properties.dispense
        return fw.Liquid(
            volume=corrected,
            flow_rate=d.flow_rate,
            air_transport=d.air_transport_volume,
            blowout=d.blow_out_volume,
            settling_time=d.settling_time,
            swap_speed=d.swap_speed,
            stop_flow_rate=d.stop_flow_rate,
            stop_back_volume=d.stop_back_volume,
            dispense_mode=fw.dispense_mode_code(definition.internal.dispense_mode),
        )
    a = properties.aspirate
    return fw.Liquid(
        volume=corrected,
        flow_rate=a.flow_rate,
        air_transport=a.air_transport_volume,
        # The library's channel aspirate takes the dispense blow-out air (that is what is
        # pushed out later); its 96 head aspirate takes the aspirate value.
        blowout=a.blow_out_volume if head else properties.dispense.blow_out_volume,
        settling_time=a.settling_time,
        swap_speed=a.swap_speed,
        mix_flow_rate=a.mix_flow_rate,
    )


def _head_target(client: Any, labware_id: str, mph_pattern: Sequence[str] | None) -> tuple[Target, int]:
    """Where the head's A1 channel goes, and how many of its tips share that container.

    That is the back left of the 96 wells. A one-container trough has the head centred over it.
    """
    positions = f"{labware_id}@all" if mph_pattern is None else [f"{labware_id}@{well}" for well in mph_pattern]
    targets = resolve_targets(client, positions)
    opening = targets[0].container.opening_dimensions
    width, depth = getattr(opening, "width", None), getattr(opening, "depth", None)
    if len(targets) == 1 and width and depth and width >= _HEAD_SPAN_X and depth >= _HEAD_SPAN_Y:
        trough = targets[0]
        return replace(trough, x=trough.x - _HEAD_SPAN_X / 2, y=trough.y + _HEAD_SPAN_Y / 2), 96
    left, back = min(t.x for t in targets), max(t.y for t in targets)
    grid = {(round((t.x - left) / _HEAD_PITCH, 1), round((back - t.y) / _HEAD_PITCH, 1)) for t in targets}
    if len(targets) != 96 or grid != {(float(column), float(row)) for column in range(12) for row in range(8)}:
        hint = "pass one 96-well quadrant as mph_pattern" if mph_pattern is None else "mph_pattern is not such a set"
        raise ValueError(f"the 96 head needs 96 wells at {_HEAD_PITCH:g} mm spacing in 12 columns: {hint}")
    return next(t for t in targets if t.x == left and t.y == back), 1


class PipettingToolsCommandsMixin:
    """Mixin with the firmware based fixed-height pipetting commands."""

    # ------------------------------------------------------------------ 1 mL / 5 mL

    def aspirate_stay_low(
        self,
        positions: PositionInput,
        volumes: float | list[float],
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """Aspirate with the 1 mL channels at fixed heights, with control of where Z ends.

        WARNING: moves the instrument with firmware commands. VENUS does not check the
        movement for collisions and does not record the tip contents, so dispense with
        ``dispense_stay_low``. On a two-arm system the other arm is parked first.
        Do not use while CO-RE grips are picked up.

        Args:
            positions: Wells to aspirate from. Split into as many steps as channel
                access requires.
            volumes: uL. Every position gets the same volume; call once for each volume.
            heights: mm above the well bottom, one value or one per position.
            liquid_class: Supplies flow rate, air volumes, swap speed, settling time and
                the correction curve. LLD and TADM are not used.
            end_position: ``"traverse"``, ``"above_labware"``, ``"container_top"`` or
                ``"pipetting_height"`` (stay in the well).
            pull_out_distance: mm the tip rises out of the liquid for the transport air.
            liquid_following: Lower the tip with the liquid surface, from the labware
                geometry. Only meaningful if *heights* is the real liquid height.
            channels: Channel for each position, to keep the pairing of
                ``plan_channel_access``. The positions must then fit in one step.
            group_by_labware: Finish one labware before the next.
            sort_by_xy: Order by X then Y; ``False`` keeps the order given.
        """
        return self._fixed_height(
            "aspirate", "1ml", positions, volumes, heights, liquid_class, end_position,
            pull_out_distance, liquid_following, 0, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    def dispense_stay_low(
        self,
        positions: PositionInput,
        volumes: float | list[float],
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """Dispense with the 1 mL channels at fixed heights, with control of where Z ends.

        WARNING: moves the instrument with firmware commands. VENUS does not check the
        movement for collisions. On a two-arm system the other arm is parked first.
        Do not use while CO-RE grips are picked up.

        The dispense mode (jet/surface, partial/blow out) comes from the liquid class.
        See ``aspirate_stay_low`` for the arguments.
        """
        return self._fixed_height(
            "dispense", "1ml", positions, volumes, heights, liquid_class, end_position,
            pull_out_distance, liquid_following, 0, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    def mix(
        self,
        positions: PositionInput,
        volume: float,
        cycles: int,
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """Mix with the 1 mL channels at fixed heights, without transferring liquid.

        WARNING: moves the instrument with firmware commands. VENUS does not check the
        movement for collisions. On a two-arm system the other arm is parked first.
        Do not use while CO-RE grips are picked up.

        Args:
            volume: Mix volume (uL).
            cycles: Number of mix cycles (1..99).

        See ``aspirate_stay_low`` for the other arguments.
        """
        return self._fixed_height(
            "mix", "1ml", positions, volume, heights, liquid_class, end_position,
            0.0, liquid_following, cycles, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    def aspirate_stay_low_5ml(
        self,
        positions: PositionInput,
        volumes: float | list[float],
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """``aspirate_stay_low`` with the 5 mL channels. STAR only.

        WARNING: moves the instrument with firmware commands, without VENUS collision
        checks. On a two-arm system the other arm is parked first.
        """
        return self._fixed_height(
            "aspirate", "5ml", positions, volumes, heights, liquid_class, end_position,
            pull_out_distance, liquid_following, 0, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    def dispense_stay_low_5ml(
        self,
        positions: PositionInput,
        volumes: float | list[float],
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """``dispense_stay_low`` with the 5 mL channels. STAR only.

        WARNING: moves the instrument with firmware commands, without VENUS collision
        checks. On a two-arm system the other arm is parked first.
        """
        return self._fixed_height(
            "dispense", "5ml", positions, volumes, heights, liquid_class, end_position,
            pull_out_distance, liquid_following, 0, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    def mix_5ml(
        self,
        positions: PositionInput,
        volume: float,
        cycles: int,
        heights: float | list[float],
        liquid_class: str,
        *,
        channels: list[int] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        liquid_following: bool = False,
        group_by_labware: bool = True,
        sort_by_xy: bool = True,
    ) -> FixedHeightResult:
        """``mix`` with the 5 mL channels. STAR only.

        WARNING: moves the instrument with firmware commands, without VENUS collision
        checks. On a two-arm system the other arm is parked first.
        """
        return self._fixed_height(
            "mix", "5ml", positions, volume, heights, liquid_class, end_position,
            0.0, liquid_following, cycles, group_by_labware, sort_by_xy, channels,
        )  # fmt: skip

    # ------------------------------------------------------------------ 96 head

    def aspirate_stay_low_mph96(
        self,
        labware_id: str,
        volume: float,
        height: float,
        liquid_class: str,
        *,
        mph_pattern: list[str] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
    ) -> FixedHeightResult:
        """Aspirate with the 96 head at a fixed height. STAR only.

        WARNING: moves the instrument with firmware commands, without VENUS collision
        checks. On a two-arm system the other arm is parked first. Dispense with
        ``dispense_stay_low_mph96``.

        Args:
            labware_id: Plate or 96 head trough. The head is centred over a one-container trough.
            volume: uL per channel.
            height: mm above the well bottom.
            liquid_class: A 96 head liquid class.
            mph_pattern: The 96 wells the head goes into, as for ``aspirate_mph96``. Leave
                out for a 96-well plate. On a 384-well plate pass one quadrant, for example
                every second well of every second row starting at ``A2``.

        See ``aspirate_stay_low`` for the other arguments.
        """
        return self._head_step(
            "aspirate", labware_id, mph_pattern, volume, height, liquid_class, end_position,
            pull_out_distance, liquid_following,
        )  # fmt: skip

    def dispense_stay_low_mph96(
        self,
        labware_id: str,
        volume: float,
        height: float,
        liquid_class: str,
        *,
        mph_pattern: list[str] | None = None,
        end_position: _End = FixedHeightEndPosition.TRAVERSE,
        pull_out_distance: float = 5.0,
        liquid_following: bool = False,
    ) -> FixedHeightResult:
        """Dispense with the 96 head at a fixed height. STAR only.

        WARNING: moves the instrument with firmware commands, without VENUS collision
        checks. On a two-arm system the other arm is parked first.
        """
        return self._head_step(
            "dispense", labware_id, mph_pattern, volume, height, liquid_class, end_position,
            pull_out_distance, liquid_following,
        )  # fmt: skip

    # ------------------------------------------------------------------ tip pickup air

    def tip_pickup_set_air_volume(self: Any, volume: float) -> None:
        """Set the air the 1 mL channels take in when picking up tips (0 resets it).

        WARNING: sent as a firmware command. The setting stays until it is reset, also
        for VENUS steps, so call it again with 0 when done.
        """
        if not 0 <= volume <= 1000:
            raise ValueError("volume must be 0..1000 uL")
        family = instrument_family(self)
        selected = tool_arm(configuration(self), "1ml")
        channel_type = selected.arm.channels_1_ml.type
        vantage = family == "Vantage"
        module = fw.channel_module(family, selected.arm_id, channel_type, "PX") if vantage else "PX"
        fluid_motion = (channel_type or "").casefold() == fw.FLUID_MOTION.casefold()
        parameters = fw.tip_pickup_air_volume(volume, vantage=vantage, fluid_motion=fluid_motion)
        self._send_firmware(module + "AA", parameters, module)

    # ------------------------------------------------------------------ shared

    def _send_firmware(self: Any, command: str, parameters: str, module: str) -> str:
        response = self.firmware_command(command, parameters, safety_bypass_token=OVERRIDE_SAFETY_CHECKS)
        reply = response.return_parameters.return_value
        code = error_code(reply)
        if code:
            if code in RESET_AFTER:
                try:
                    self.firmware_command(module + "VP", "", safety_bypass_token=OVERRIDE_SAFETY_CHECKS)
                except VenusCommandFailedError:
                    logger.warning("could not send %sVP after firmware error %s", module, code)
            raise FirmwareError(f"{command} failed with firmware error {code}: {reply}", command=command, reply=reply)
        return reply

    def _park_other_arm(self: Any, selected: ToolArm, targets_x: Sequence[float]) -> None:
        """Firmware moves do not move a second arm out of the way, so park it first."""
        if selected.other is None:
            return
        other_id = selected.other.arm_id or (1 if selected.other_side == "left" else 2)
        if selected.other_side == "left":
            self.pip_arm_park_left(other_id)
        else:
            self.pip_arm_park_right(other_id)
        parameters = self.pip_arm_get_x_position(other_id).return_parameters
        x = parameters.get("x") if isinstance(parameters, dict) else None
        if x is None:
            raise RuntimeError("cannot confirm where the second arm is; not sending firmware movement")
        clear = x < min(targets_x) if selected.other_side == "left" else x > max(targets_x)
        if not clear:
            raise RuntimeError(f"the second arm is at x={x}, in the path of the movement")

    def _check_deck(self: Any, labware_names: set[str]) -> None:
        """Refuse when a lid or plate is on a target, or a gripper holds labware."""
        layout = deck_layout(self) if hasattr(self, "deck_get_current_layout") else {}
        for name in labware_names:
            cover = covering_labware(layout, name)
            if cover:
                raise ValueError(f"{name!r} is covered by {cover!r}")
            if cover is not None:
                continue
            try:
                location = self.get_labware_location(name).return_parameters
                if not location.carrier:
                    continue
                top = self.get_top_labware(location.carrier, location.site).return_parameters.labware_id
            except VenusCommandFailedError:
                continue  # not on a carrier site
            if top and top.casefold() != name.casefold():
                raise ValueError(f"{name!r} is covered by {top!r}")
        for query in ("core_transport_is_holding_labware", "iswap_is_holding_labware"):
            try:
                holding = getattr(self, query)().return_parameters.is_holding_labware
            except VenusCommandFailedError:
                continue  # that gripper is not fitted
            if holding:
                raise ValueError("a gripper is holding labware")

    def _end_z(self, end: FixedHeightEndPosition, targets: Sequence[Target], stay: float) -> float:
        if end is FixedHeightEndPosition.ABOVE_LABWARE:
            return max(t.clearance for t in targets)
        if end is FixedHeightEndPosition.CONTAINER_TOP:
            return max(t.top for t in targets)
        if end is FixedHeightEndPosition.PIPETTING_HEIGHT:
            return max(stay, max(t.bottom for t in targets))
        return fw.TRAVERSE_Z

    def _start_z(
        self: Any,
        current: Sequence[tuple[float, float]],
        targets: Sequence[Target],
    ) -> float:
        """Z to travel at to the targets: no lift if already over them, clearance within one plate."""
        if all(
            round(x * 10) == round(t.x * 10) and round(y * 10) == round(t.y * 10)
            for (x, y), t in zip(current, targets, strict=True)
        ):
            return max(t.bottom for t in targets)
        if len({t.position.labware for t in targets}) != 1:
            return fw.TRAVERSE_Z
        wells = labware_coordinates(self, targets[0].position.labware).wells or []
        if not wells:
            return fw.TRAVERSE_Z
        xs, ys = [w.x for w in wells], [w.y for w in wells]
        inside = all(min(xs) - 1 <= x <= max(xs) + 1 and min(ys) - 1 <= y <= max(ys) + 1 for x, y in current)
        return max(t.clearance for t in targets) if inside else fw.TRAVERSE_Z

    def _fixed_height(
        self: Any,
        step: str,
        channel_type: str,
        positions: PositionInput,
        volumes: float | list[float],
        heights: float | list[float],
        liquid_class: str,
        end_position: _End,
        pull_out_distance: float,
        liquid_following: bool,
        cycles: int,
        group_by_labware: bool,
        sort_by_xy: bool,
        channels: list[int] | None,
    ) -> FixedHeightResult:
        end = FixedHeightEndPosition(end_position)
        family = instrument_family(self)
        vantage = family == "Vantage"
        if vantage and channel_type == "5ml":
            raise ValueError("fixed-height firmware commands for the 5 mL channels exist for STAR only")
        if step == "mix" and not 1 <= cycles <= 99:
            raise ValueError("cycles must be 1..99")

        selected = tool_arm(configuration(self), channel_type)
        specs = channel_specs(selected.arm, channel_type)
        total = len(specs)
        targets = resolve_targets(self, positions)
        if not targets:
            raise ValueError("no positions given")
        check_x_reach(selected.arm, targets)
        volume_list = per_position(volumes, len(targets), "volumes")
        height_list = per_position(heights, len(targets), "heights")
        if min(volume_list) <= 0:
            raise ValueError("volumes must be above 0")
        if len(set(volume_list)) != 1:
            raise ValueError("one firmware step takes one volume: call once for each volume")
        for target, height in zip(targets, height_list, strict=True):
            if height < 0 or target.bottom + height > fw.TRAVERSE_Z:
                raise ValueError(f"height {height} mm is out of range for {target.position}")

        definition = liquid_definition(self, liquid_class)
        liquid = _liquid_values(definition, step, volume_list[0])
        if channels is None:
            batches = plan(targets, specs, group_by_labware=group_by_labware, sort_by_xy=sort_by_xy)
        else:
            points = [TargetPoint(t.x, t.y, t.position.labware) for t in targets]
            batches = [assigned_batch(points, specs, channels)]
        self._require_tips(channel_type, sorted({c.number for b in batches for c in b.channels}))
        self._check_deck({t.position.labware for t in targets})
        self._park_other_arm(selected, [t.x for t in targets])

        module = fw.channel_module(family, selected.arm_id, selected.arm.channels_1_ml.type) if vantage else "C0"
        codes = {"aspirate": "AS", "dispense": "DS", "mix": "AS"}
        if vantage:
            codes = {"aspirate": "DA", "dispense": "DD", "mix": "DA"}
        elif channel_type == "5ml":
            codes = {"aspirate": "LA", "dispense": "LD", "mix": "LA"}
        command = module + codes[step]

        result = FixedHeightResult()
        for batch in batches:
            used = batch.pattern(total)
            batch_targets = [targets[i] for i in batch.indices]
            x, y, z, follow, pull_out = ([0.0] * total for _ in range(5))
            for channel, index in zip(batch.channels, batch.indices, strict=True):
                n = channel.number - 1
                target, height = targets[index], height_list[index]
                x[n], y[n], z[n] = target.x, target.y, target.bottom + height
                distance = 0.0
                if liquid_following:
                    distance = follow_distance(target, height, volume_list[index], aspirate=step != "dispense")
                if step == "dispense":
                    highest = min(z[n] + distance + pull_out_distance, max(target.top, z[n]) - 0.5)
                    follow[n], pull_out[n] = distance, max(0.0, highest - distance - z[n])
                else:
                    follow[n] = min(distance, height)
                    if step == "mix" and follow[n]:
                        follow[n] = max(0.0, follow[n] - 0.5)
                    pull_out[n] = pull_out_distance

            status = getattr(self, "get_status" + ("_5ml" if channel_type == "5ml" else ""))()
            where = {s.channel: (s.x, s.y) for s in status.return_parameters.channel_status}
            current = [where.get(c.number, (-1.0, -1.0)) for c in batch.channels]
            # A mix returns the liquid, so it ends at the height it started from.
            direction = {"aspirate": -1, "dispense": 1, "mix": 0}[step]
            stay = max(z[c.number - 1] + direction * follow[c.number - 1] for c in batch.channels)
            move = fw.ChannelMove(
                used=used,
                x=x,
                y=y,
                z=z,
                start_z=self._start_z(current, batch_targets),
                end_z=self._end_z(end, batch_targets, stay),
                minimum_z=min(t.bottom for t in batch_targets),
                pull_out=pull_out,
                follow=follow,
            )
            if step == "mix":
                mixing = fw.Liquid(
                    mix_volume=liquid.volume, mix_cycles=cycles, mix_flow_rate=liquid.mix_flow_rate
                )
            if channel_type == "5ml":
                if step == "dispense":
                    parameters = fw.dispense_5ml(move, liquid)
                else:
                    parameters = fw.aspirate_5ml(move, mixing if step == "mix" else liquid, mix_only=step == "mix")
            elif step == "dispense":
                parameters = fw.dispense_1ml(move, liquid, vantage=vantage)
            else:
                parameters = fw.aspirate_1ml(
                    move, mixing if step == "mix" else liquid, vantage=vantage, mix_only=step == "mix"
                )

            reply = self._send_firmware(command, parameters, module)
            result.steps.append(
                FirmwareStep(
                    command=command,
                    parameters=parameters,
                    reply=reply,
                    positions=[t.position for t in batch_targets],
                    channels=[c.number for c in batch.channels],
                )
            )
            if step != "mix":
                self._track(batch_targets, volume_list[0] if step == "dispense" else -volume_list[0])
        return result

    def _head_step(
        self: Any,
        step: str,
        labware_id: str,
        mph_pattern: list[str] | None,
        volume: float,
        height: float,
        liquid_class: str,
        end_position: _End,
        pull_out_distance: float,
        liquid_following: bool,
    ) -> FixedHeightResult:
        if instrument_family(self) == "Vantage":
            raise ValueError("fixed-height firmware commands for the 96 head exist for STAR only")
        end = FixedHeightEndPosition(end_position)
        selected = tool_arm(configuration(self), "mph96")
        head = selected.arm.mph96
        target, sharing = _head_target(self, labware_id, mph_pattern)
        for value, low, high, axis in (
            (target.x, getattr(head, "x_min", None), getattr(head, "x_max", None), "x"),
            (target.y, getattr(head, "y_min", None), getattr(head, "y_max", None), "y"),
        ):
            if (low is not None and value < low) or (high is not None and value > high):
                raise ValueError(f"{target.position}: {axis}={value:.1f} is outside the 96 head's range {low}..{high}")
        if volume <= 0:
            raise ValueError("volume must be above 0")
        if height < 0 or target.bottom + height > fw.TRAVERSE_Z:
            raise ValueError(f"height {height} mm is out of range")

        definition = liquid_definition(self, liquid_class)
        liquid = _liquid_values(definition, step, volume, head=True)
        status = self.get_status_mph96().return_parameters.mph96_status
        if not status.tip_loaded and not getattr(self, "simulate", False):
            raise ValueError("no tips on the 96 head")
        self._check_deck({target.position.labware})
        self._park_other_arm(selected, [target.x])

        aspirate = step == "aspirate"
        follow = follow_distance(target, height, volume * sharing, aspirate=aspirate) if liquid_following else 0.0
        over = round(status.x * 10) == round(target.x * 10) and round(status.y * 10) == round(target.y * 10)
        z = target.bottom + height
        move = fw.HeadMove(
            x=target.x,
            y=target.y,
            z=z,
            start_z=target.bottom if over else fw.TRAVERSE_Z,
            end_z=self._end_z(end, [target], z - follow if aspirate else z + follow),
            minimum_z=target.bottom,
            pull_out=pull_out_distance,
            follow=follow,
        )
        command = "C0EA" if aspirate else "C0ED"
        parameters = (fw.aspirate_mph96 if aspirate else fw.dispense_mph96)(move, liquid)
        reply = self._send_firmware(command, parameters, "C0")
        return FixedHeightResult(
            steps=[FirmwareStep(command=command, parameters=parameters, reply=reply, positions=[target.position])]
        )

    def _track(self: Any, targets: Sequence[Target], change: float) -> None:
        """Keep the tracked well volumes in step. Wells with no tracked volume are left alone."""
        try:
            details = self.get_labware_details([t.position.labware for t in targets]).return_parameters.labware
            tracked = {
                (item.labware_id.casefold(), well.id.casefold()): well.volume
                for item in details
                for well in item.wells
            }
            for target in targets:
                volume = tracked.get((target.position.labware.casefold(), target.position.well.casefold()))
                if volume is not None:
                    self.set_labware_volume(target.position, max(0.0, round(volume + change, 2)))
        except Exception:  # tracking must never turn a finished step into a failure
            logger.warning("could not update the tracked volumes", exc_info=True)
