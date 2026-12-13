"""Channel, MagPip, and dispense-on-the-fly offline simulation.

Provisional failure codes, placeholders until VENUS reports the real ones:

- 2003: a ``tipPickup`` with ``positions`` on registered racks, where a slot is empty, unknown or repeated.
- 2102: a ``tipEject`` back to a tip pool with no empty slot (``POOL_FULL``).
- 2103: a ``tipEject`` back to a slot that is occupied, repeated or unknown.
- 2104: a ``tipEject`` in ``positions`` mode whose position count differs from the channel count.

A ``tipPickup`` against a tracked ``tipPool`` takes the requested slots on registered racks, and the other channels
take theirs from the pool in the same command. A shortage fails with 2001 and changes nothing. Each channel keeps the
slot it got as its ``pickup_position``; removing a rack clears the origins that point at it.

A ``tipEject`` with ``ejectMode="tipPool"`` uses the pool of the request. ``"return"`` uses the pool recorded at pickup.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from venus_run_planner._offline_simulation._common import (
    CHANNEL_CAPACITY_UL,
    TIP_CAPACITY_UL,
    TIP_TYPE_NAMES,
    OfflineChannelState,
    SimulationSupportMixin,
)
from venus_run_planner._offline_simulation._tip_model import TipPosition, TipRuleError


class ChannelSimulationMixin(SimulationSupportMixin):
    """Simulate 1 mL, 5 mL, and MagPip channel actions."""

    def _simulate_channels(
        self,
        prefix: str,
        operation: str,
        parameters: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        handler = {
            "tipPickup": self._tip_pickup,
            "tipEject": self._tip_eject,
            "aspirate": self._aspirate,
            "dispense": self._dispense,
            "getStatus": self._get_status,
            "tipCheck": self._tip_check,
            "moveAxis": self._move_axis,
            "detectLiquidLevel": self._detect_liquid_level,
            "dispenseOnTheFly": self._dispense_on_the_fly,
        }.get(operation)
        return handler(prefix, parameters) if handler is not None else None

    def _tip_pickup(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        loaded = [channel for channel in channels if self.channels[prefix][channel].tip_loaded]
        if loaded:
            self._simulation_failure(
                prefix,
                "tipPickup",
                f"channel(s) {loaded} already have tips loaded",
                2002,
            )

        tip_pool = parameters.get("tipPool")
        tip_pool_name = tip_pool if isinstance(tip_pool, str) else None
        requested = [self._position_key(position) for position in (parameters.get("positions") or [])]
        origins: list[TipPosition | None] = [
            requested[index] if index < len(requested) else None for index in range(len(channels))
        ]
        before = self.tips.clone()
        tracked = [position for position in origins if position is not None and self._tracked(position)]
        if tracked:
            self._apply_tip_returns(prefix, "tipPickup", 2003, 2003, lambda: self.tips.take_positions(tracked))
        if tip_pool_name is not None and self.tips.has_pool(tip_pool_name):
            untracked = [
                index for index, origin in enumerate(origins) if origin is None or not self._tracked(origin)
            ]
            try:
                taken = self.tips.take_from_pool(tip_pool_name, len(untracked))
            except TipRuleError:
                available = self.tips.available_count(tip_pool_name)
                self.tips.restore(before)
                self._simulation_failure(
                    prefix,
                    "tipPickup",
                    f'tip pool "{tip_pool_name}" has {available} tips, but {len(untracked)} were requested',
                    2001,
                )
            for index, position in zip(untracked, taken, strict=True):
                origins[index] = position

        for channel, origin in zip(channels, origins, strict=True):
            state = self.channels[prefix][channel]
            state.tip_loaded = True
            state.tip_volume_ul = 0.0
            state.liquid_class = None
            state.tip_pool = tip_pool_name
            state.pickup_position = origin

        if tip_pool_name is None or not self.tips.has_pool(tip_pool_name):
            return {}
        return {"remainingTips": self.tips.available_count(tip_pool_name)}

    def _tip_eject(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        eject_mode = parameters.get("ejectMode", "waste")
        tip_pool = parameters.get("tipPool")
        tip_pool_name = tip_pool if isinstance(tip_pool, str) else None
        states = [self.channels[prefix][channel] for channel in channels]
        unloaded = [channel for channel, state in zip(channels, states, strict=True) if not state.tip_loaded]
        if unloaded:
            self._simulation_failure(
                prefix,
                "tipEject",
                f"channel(s) {unloaded} do not have tips loaded",
                2101,
            )
        if eject_mode == "return":
            returns = [(state.tip_pool, state.pickup_position) for state in states]
            self._apply_tip_returns(prefix, "tipEject", 2102, 2103, lambda: self._return_to_origins(returns))
        elif eject_mode == "tipPool":
            returns = [
                (tip_pool_name if tip_pool_name is not None else state.tip_pool, state.pickup_position)
                for state in states
            ]
            self._apply_tip_returns(prefix, "tipEject", 2102, 2103, lambda: self._return_to_pools(returns))
        elif eject_mode == "positions":
            positions = [self._position_key(position) for position in (parameters.get("positions") or [])]
            if len(positions) != len(channels):
                self._simulation_failure(
                    prefix,
                    "tipEject",
                    f"{len(positions)} eject positions were given for {len(channels)} channels",
                    2104,
                )
            self._apply_tip_returns(prefix, "tipEject", 2102, 2103, lambda: self._return_to_positions(positions))
        for state in states:
            state.tip_loaded = False
            state.tip_volume_ul = 0.0
            state.liquid_class = None
            state.tip_pool = None
            state.pickup_position = None
        return {}

    def _aspirate(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        positions = self._positions_for_channels(parameters, len(channels))
        volumes = [
            self._channel_value(parameters.get("volumes", 0.0), channel)
            for channel in channels
        ]
        liquid_classes = parameters.get("liquidClass", "")
        result: list[dict[str, Any]] = []
        changes: list[tuple[int, OfflineChannelState, tuple[str, str], float, float, str]] = []
        requested_by_position: defaultdict[tuple[str, str], float] = defaultdict(float)
        checked: set[tuple[str, str]] = set()

        for channel, position, volume in zip(channels, positions, volumes, strict=True):
            self._require_positive_volume(volume, prefix, "aspirate", channel)
            state = self.channels[prefix][channel]
            if not state.tip_loaded:
                self._simulation_failure(
                    prefix,
                    "aspirate",
                    f"channel {channel} cannot aspirate without a loaded tip",
                    3001,
                )
            new_tip_volume = state.tip_volume_ul + volume
            default_tip_type = 3 if prefix == "channels.5mL" else 0
            tip_type = self._channel_tip_type(state, default_tip_type)
            capacity = TIP_CAPACITY_UL.get(tip_type, CHANNEL_CAPACITY_UL[prefix])
            if new_tip_volume > capacity:
                self._simulation_failure(
                    prefix,
                    "aspirate",
                    f"channel {channel} would contain {new_tip_volume:g} uL, above its {capacity:g} uL capacity",
                    3002,
                )
            liquid_class = (
                str(liquid_classes[channel - 1])
                if isinstance(liquid_classes, list) and channel <= len(liquid_classes)
                else str(liquid_classes)
            )
            self._require_position(prefix, "aspirate", position, checked)
            changes.append((channel, state, position, new_tip_volume, volume, liquid_class))
            requested_by_position[position] += volume

        for position, requested in requested_by_position.items():
            available = self.well_volumes.get(position)
            if available is not None and requested > available:
                self._simulation_failure(
                    prefix,
                    "aspirate",
                    f"{position[0]}@{position[1]} contains {available:g} uL, but {requested:g} uL was requested",
                    3003,
                )

        for channel, state, position, new_tip_volume, volume, liquid_class in changes:
            remaining = self.well_volumes.get(position)
            if remaining is not None:
                self.well_volumes[position] = remaining - volume
            state.tip_volume_ul = new_tip_volume
            state.liquid_class = liquid_class
            result.append(
                {
                    "channel": channel,
                    "aspiratedVolume": volume,
                    "liquidLevel_mm": 0.0,
                    "liquidVolume_uL": self.well_volumes.get(position, 0.0),
                }
            )
        return {"channels": result}

    def _dispense(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        positions = self._positions_for_channels(parameters, len(channels))
        volumes = [
            self._channel_value(parameters.get("volumes", 0.0), channel)
            for channel in channels
        ]
        result: list[dict[str, Any]] = []
        changes: list[tuple[OfflineChannelState, tuple[str, str], float, float]] = []
        checked: set[tuple[str, str]] = set()

        for channel, position, volume in zip(channels, positions, volumes, strict=True):
            self._require_positive_volume(volume, prefix, "dispense", channel)
            state = self.channels[prefix][channel]
            if not state.tip_loaded:
                self._simulation_failure(
                    prefix,
                    "dispense",
                    f"channel {channel} cannot dispense without a loaded tip",
                    3101,
                )
            if volume > state.tip_volume_ul:
                self._simulation_failure(
                    prefix,
                    "dispense",
                    f"channel {channel} contains {state.tip_volume_ul:g} uL, "
                    f"but {volume:g} uL was requested",
                    3102,
                )
            self._require_position(prefix, "dispense", position, checked)
            changes.append((state, position, state.tip_volume_ul - volume, volume))
            result.append({"channel": channel, "dispensedVolume": volume})

        for state, position, remaining_tip_volume, volume in changes:
            self.well_volumes[position] = self.well_volumes.get(position, 0.0) + volume
            state.tip_volume_ul = remaining_tip_volume
        return {"channels": result}

    def _get_status(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        return {
            "channelStatus": [
                {
                    "channel": channel,
                    "x": state.x,
                    "y": state.y,
                    "z": state.z,
                    "tipLoaded": int(state.tip_loaded),
                }
                for channel, state in self.channels[prefix].items()
            ]
        }

    def _tip_check(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        del parameters
        return {
            "activeChannels": [
                {
                    "channel": channel,
                    "tipType": self._channel_tip_type(state, 0),
                    "tipName": TIP_TYPE_NAMES[self._channel_tip_type(state, 0)],
                }
                for channel, state in self.channels[prefix].items()
                if state.tip_loaded
            ]
        }

    def _channel_tip_type(self, state: OfflineChannelState, default: int) -> int:
        if state.tip_pool is not None and self.tips.has_pool(state.tip_pool):
            return self.tips.tip_type(state.tip_pool)
        return default

    def _move_axis(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        selected = self._selected_channels(prefix, parameters)
        statuses: list[dict[str, Any]] = []
        for channel in selected:
            state = self.channels[prefix][channel]
            x = parameters.get("x")
            y = parameters.get("y")
            z = parameters.get("z")
            if x is not None:
                state.x = float(x)
            if y is not None:
                state.y = float(self._channel_value(y, channel))
            if z is not None:
                state.z = float(self._channel_value(z, channel))
        for channel, state in self.channels[prefix].items():
            statuses.append({"channel": channel, "x": state.x, "y": state.y, "z": state.z})
        return {"channelStatus": statuses}

    def _detect_liquid_level(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        positions = self._positions_for_channels(parameters, len(channels))
        result = []
        checked: set[tuple[str, str]] = set()
        for channel, position in zip(channels, positions, strict=True):
            if not self.channels[prefix][channel].tip_loaded:
                self._simulation_failure(
                    prefix,
                    "detectLiquidLevel",
                    f"channel {channel} cannot detect liquid without a loaded tip",
                    3201,
                )
            self._require_position(prefix, "detectLiquidLevel", position, checked)
            result.append(
                {
                    "channel": channel,
                    "liquidLevel_mm": 0.0,
                    "liquidVolume_uL": self.well_volumes.get(position, 0.0),
                }
            )
        return {"channels": result}

    def _dispense_on_the_fly(self, prefix: str, parameters: Mapping[str, Any]) -> Mapping[str, Any]:
        channels = self._selected_channels(prefix, parameters)
        raw_volumes = parameters.get("volumes", 0.0)
        volumes = (
            [float(value) for value in raw_volumes]
            if isinstance(raw_volumes, list)
            else [float(raw_volumes)] * len(channels)
        )
        if len(volumes) != len(channels):
            raise ValueError(
                f"offline simulation expected {len(channels)} dispense-on-the-fly volumes, "
                f"got {len(volumes)}"
            )
        excluded = set(str(value) for value in parameters.get("excludedPositions", []))
        wells: list[str] = []
        for channel in channels:
            row = chr(ord("A") + channel - 1)
            well = next(
                (f"{row}{column}" for column in range(1, 13) if f"{row}{column}" not in excluded),
                None,
            )
            if well is None:
                self._simulation_failure(
                    prefix,
                    "dispenseOnTheFly",
                    f"no destination well remains for channel {channel}",
                    3301,
                )
            wells.append(well)
        labware_name = str(parameters.get("labwareName", ""))
        changes: list[tuple[OfflineChannelState, tuple[str, str], float, float]] = []
        checked: set[tuple[str, str]] = set()
        for channel, well, volume in zip(channels, wells, volumes, strict=True):
            self._require_positive_volume(volume, prefix, "dispenseOnTheFly", channel)
            state = self.channels[prefix][channel]
            if not state.tip_loaded:
                self._simulation_failure(
                    prefix,
                    "dispenseOnTheFly",
                    f"channel {channel} cannot dispense without a loaded tip",
                    3302,
                )
            if volume > state.tip_volume_ul:
                self._simulation_failure(
                    prefix,
                    "dispenseOnTheFly",
                    f"channel {channel} contains {state.tip_volume_ul:g} uL, "
                    f"but {volume:g} uL was requested",
                    3303,
                )
            self._require_position(prefix, "dispenseOnTheFly", (labware_name, well), checked)
            changes.append((state, (labware_name, well), state.tip_volume_ul - volume, volume))

        for state, position, remaining_tip_volume, volume in changes:
            state.tip_volume_ul = remaining_tip_volume
            self.well_volumes[position] = self.well_volumes.get(position, 0.0) + volume
        return {}

    def _selected_channels(self, prefix: str, parameters: Mapping[str, Any]) -> list[int]:
        selected = parameters.get("channels")
        channels = list(range(1, self.channel_count + 1)) if selected is None else selected
        if isinstance(channels, int):
            channels = [channels]
        invalid = [channel for channel in channels if channel not in self.channels[prefix]]
        if invalid:
            self._simulation_failure(
                prefix,
                "channel-selection",
                f"channels {invalid} are outside the configured range 1..{self.channel_count}",
                1001,
            )
        return channels

    @staticmethod
    def _channel_value(value: Any, channel: int) -> float:
        if isinstance(value, list):
            return 0.0 if channel > len(value) else float(value[channel - 1])
        return float(value)

    def _positions_for_channels(
        self,
        parameters: Mapping[str, Any],
        channel_count: int,
    ) -> list[tuple[str, str]]:
        raw_positions = parameters.get("positions") or []
        if len(raw_positions) != channel_count:
            raise ValueError(
                f"offline simulation expected {channel_count} positions, got {len(raw_positions)}"
            )
        return [self._position_key(position) for position in raw_positions]
