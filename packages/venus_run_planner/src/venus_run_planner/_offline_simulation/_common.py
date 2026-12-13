"""Shared state, types, and validation for offline VENUS simulation."""

from __future__ import annotations

import warnings
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NoReturn, TypedDict, TypeVar

from hamilton_venus.exceptions import VenusCommandFailedError
from hamilton_venus.models import CommandResponse

from venus_run_planner._offline_simulation._deck_model import (
    ERR_LABWARE_NOT_FOUND,
    ERR_POSITION_NOT_FOUND,
    DeckModel,
    DeckRuleError,
    LabwareItem,
    labware_key,
)
from venus_run_planner._offline_simulation._requests import OfflineFidelityWarning
from venus_run_planner._offline_simulation._tip_model import TipErrorKind, TipModel, TipPosition, TipRuleError

if TYPE_CHECKING:
    from venus_run_planner._offline_simulation._snapshot import DeckScene

CHANNEL_PREFIXES = ("channels.1mL", "channels.5mL", "channels.MagPip")
CHANNEL_CAPACITY_UL = {
    "channels.1mL": 1000.0,
    "channels.5mL": 5000.0,
    "channels.MagPip": 1000.0,
}
MPH96_CAPACITY_UL = 1000.0
MPH96_WELLS = tuple(f"{row}{column}" for column in range(1, 13) for row in "ABCDEFGH")
MPH384_WELLS = tuple(
    f"{row}{column}"
    for column in range(1, 25)
    for row in ("A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P")
)
TRANSPORT_TOOLS = ("transport.1mL", "transport.5mL", "transport.iswap")
TIP_TYPE_NAMES = {
    0: "300ul Standard Volume Tip",
    1: "1000ul High Volume Tip",
    2: "50ul Standard Volume Tip",
    3: "5mL Tip",
    4: "50ul MPH384 Tip",
}
TIP_CAPACITY_UL = {
    0: 300.0,
    1: 1000.0,
    2: 50.0,
    3: 5000.0,
    4: 50.0,
}

WellVolumes = Mapping[str | tuple[str, str], float]
Reply = Mapping[str, Any] | Callable[[dict[str, Any]], Mapping[str, Any]]


@dataclass
class OfflineChannelState:
    """Current state of one simulated pipetting channel."""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    tip_loaded: bool = False
    tip_volume_ul: float = 0.0
    liquid_class: str | None = None
    tip_pool: str | None = None
    pickup_position: TipPosition | None = None


@dataclass
class OfflineMPH96State:
    """Current state of the simulated 96-channel head."""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    loaded_positions: set[str] = field(default_factory=set)
    tip_volumes_ul: dict[str, float] = field(default_factory=dict)
    liquid_class: str | None = None
    tip_pool: str | None = None
    tip_origins: dict[str, TipPosition] = field(default_factory=dict)
    parked: str | None = None

    @property
    def tip_loaded(self) -> bool:
        """Whether the head has at least one tip."""
        return bool(self.loaded_positions)

    @property
    def tip_count(self) -> int:
        """Number of tips currently loaded on the head."""
        return len(self.loaded_positions)

    @property
    def total_volume_ul(self) -> float:
        """Total volume currently held across all loaded tips."""
        return sum(self.tip_volumes_ul.values())


@dataclass
class OfflineTransportState:
    """Current state of one simulated transport tool."""

    held_labware: str | None = None
    origin: tuple[str, str] | None = None
    offset_grip: float = 0.0
    parked: bool = True


class OfflineMPH384State(OfflineMPH96State):
    """Current state of the simulated 384-channel head."""


_K = TypeVar("_K", str, tuple[str, str])
_V = TypeVar("_V")


class LabwareKeyedMap(MutableMapping[_K, _V]):
    """A mapping keyed by labware name, or by ``(labware name, well)``, that matches names case-insensitively.

    A key keeps the form it was first stored with.
    """

    def __init__(self, initial: Mapping[_K, _V] | None = None) -> None:
        self._entries: dict[Any, tuple[_K, _V]] = {}
        for key, value in (initial or {}).items():
            self[key] = value

    @staticmethod
    def _normalize(key: _K) -> Any:
        if isinstance(key, tuple):
            return (labware_key(key[0]), *key[1:])
        return labware_key(key)

    def __getitem__(self, key: _K) -> _V:
        return self._entries[self._normalize(key)][1]

    def __setitem__(self, key: _K, value: _V) -> None:
        normalized = self._normalize(key)
        stored = self._entries.get(normalized)
        self._entries[normalized] = (stored[0] if stored is not None else key, value)

    def __delitem__(self, key: _K) -> None:
        del self._entries[self._normalize(key)]

    def __iter__(self) -> Iterator[_K]:
        return iter([key for key, _ in self._entries.values()])

    def __len__(self) -> int:
        return len(self._entries)


def labware_grid(item: LabwareItem) -> tuple[int, int]:
    """Return ``(rows, columns)`` of a labware item's default container grid."""
    grid = item.definition.get("containerGrids", {}).get("default", {})
    return int(grid.get("rows", 1)), int(grid.get("columns", 1))


def labware_wells(item: LabwareItem) -> tuple[str, ...]:
    """Return the well ids of a labware item from its default container grid."""
    rows, columns = labware_grid(item)
    if rows == 1 and columns > 1 and item.kind in {"reservoir", "tube_carrier", "tip_rack", "carrier"}:
        return tuple(str(index) for index in range(1, columns + 1))
    return tuple(f"{chr(ord('A') + row)}{column}" for column in range(1, columns + 1) for row in range(rows))


@dataclass
class OfflineHHSState:
    """Current state of one simulated Hamilton Heater Shaker."""

    device_id: int
    node: int
    connect_usb: bool
    serial_number: str = "SIM-HHS"
    firmware_version: str = "0.0S 2026-01-01"
    plate_locked: bool = False
    shaking_speed: int = 0
    temperature: float = 0.0
    target_temperature: float | None = None
    temp_control_status: str = "No error, temperature was always in the defined range."


@dataclass
class OfflineWXSState:
    """Current state of the simulated WXS balance."""

    connected: bool = False
    port: int | None = None
    gross_weight: float = 0.0
    tare_weight: float = 0.0
    weighing_mode: int = 0
    vibration: int = 3
    stability: int = 1
    weight_unit: int = 0
    auto_zero: bool = True

    @property
    def net_weight(self) -> float:
        return self.gross_weight - self.tare_weight


@dataclass(frozen=True)
class InjectedFailure:
    return_code: int
    message: str


class RecordedCommand(TypedDict):
    category: str | None
    action: str | None
    parameters: dict[str, Any]


class SimulationSupportMixin:
    """Shared data attributes and validation helpers for simulator mixins."""

    channel_count: int
    well_volumes: LabwareKeyedMap[tuple[str, str], float]
    barcodes: LabwareKeyedMap[str, str]
    channels: dict[str, dict[int, OfflineChannelState]]
    mph96: OfflineMPH96State
    mph384: OfflineMPH384State
    transport_tools: dict[str, OfflineTransportState]
    deck: DeckModel
    tips: TipModel
    labware_name_counter: int
    tracked_barcodes: LabwareKeyedMap[tuple[str, str], str]
    labware_definitions: dict[str, tuple[dict[str, Any], bool]]
    saved_decks: dict[str, DeckScene]
    saved_layouts: dict[str, dict[str, Any]]
    liquid_definitions: dict[str, dict[str, Any]]
    layout_transport_tools: dict[int, dict[str, Any]]
    teaching_channel: int
    teaching_needle_loaded: bool
    teaching_x: float
    teaching_y: float
    teaching_z: float
    front_cover_closed: bool
    front_cover_locked: bool
    pip_arm_positions: dict[int, float]
    tadm_modes: dict[int, dict[str, Any]]
    cleanup_disabled: bool
    firmware_debug: bool
    terminated: bool
    tip_pool_logging: bool
    hhs_devices: dict[int, OfflineHHSState]
    wxs: OfflineWXSState
    instrument_connected: bool

    def set_well_volume(self, labware_id: str, well_id: str, volume_ul: float) -> None:
        """Set the current simulated volume for a well."""
        self.well_volumes[(labware_id, well_id)] = self._validate_volume(volume_ul)

    def _set_initial_well_volume(self, location: str | tuple[str, str], volume_ul: float) -> None:
        if isinstance(location, str):
            try:
                labware_id, well_id = location.rsplit("@", 1)
            except ValueError as exc:
                raise ValueError(
                    "well volume keys must be (labware_id, well_id) or 'Labware@Well'"
                ) from exc
        else:
            labware_id, well_id = location
        self.set_well_volume(labware_id, well_id, volume_ul)

    @staticmethod
    def _validate_volume(volume_ul: float) -> float:
        value = float(volume_ul)
        if value < 0:
            raise ValueError("volume_ul must not be negative")
        return value

    @staticmethod
    def _position_key(position: Mapping[str, Any]) -> tuple[str, str]:
        try:
            return str(position["labwareId"]), str(position["wellId"])
        except KeyError as exc:
            raise ValueError(f"invalid simulated position: {position!r}") from exc

    def _require_positive_volume(
        self,
        volume: float,
        prefix: str,
        operation: str,
        channel: int,
    ) -> None:
        self._require_positive_value(volume, prefix, operation, f"channel {channel} volume")

    def _require_positive_value(
        self,
        value: float,
        prefix: str,
        operation: str,
        field_name: str,
    ) -> None:
        if value < 0:
            self._simulation_failure(
                prefix,
                operation,
                f"{field_name} cannot be negative ({value:g} uL)",
                3004,
            )

    def _require_position(
        self,
        prefix: str,
        operation: str,
        position: tuple[str, str],
        checked: set[tuple[str, str]],
        *,
        whole_head: bool = False,
    ) -> None:
        """Require a pipetting target to be a well of a labware item that is on the deck.

        Strict mode fails the command; non-strict mode warns and lets it proceed. *checked* is shared
        by one command's calls so each distinct target is checked, and warned about, once; a missing labware
is warned about once however many of its wells the command names.

        Provisional pending hardware capture V-A3: the codes, the strict/non-strict policy, that well ids
        are compared case-sensitively (labware names are not, V-A1), and that labware held by a tool or
        not placed on a site still counts as present. A single-well reservoir is also addressed by its
        position number ("Trough@1"), as the SDK examples do. With *whole_head* (the 96- and 384-channel
        heads) a single-well reservoir accepts any well id, because every channel dips into the one trough.
        """
        labware_name, well_id = position
        missing_labware = (labware_name, "")
        if position in checked or missing_labware in checked:
            return
        checked.add(position)
        item = self.deck.get(labware_name)
        if item is None:
            # A missing labware is reported once per command, not once per well of a head selection.
            checked.add(missing_labware)
            message, code = f'labware "{labware_name}" not found', ERR_LABWARE_NOT_FOUND
        else:
            wells = labware_wells(item)
            single_well_reservoir = item.kind == "reservoir" and len(wells) == 1
            if well_id in wells or (single_well_reservoir and (whole_head or well_id == "1")):
                return
            message = f'position "{well_id}" not found on labware "{labware_name}"'
            code = ERR_POSITION_NOT_FOUND
        if self.deck.strict:
            self._simulation_failure(prefix, operation, message, code)
        # Call chain: OfflineVenus._execute -> _simulate -> _dispatch -> _simulate_channels -> handler -> here.
        # The caller's own frame is on another thread, so the simulator's entry point is the closest.
        warnings.warn(f"{message}; allowed because strict mode is off", OfflineFidelityWarning, stacklevel=6)

    @contextmanager
    def _deck_rules(self, prefix: str, operation: str) -> Iterator[None]:
        """Turn a :class:`DeckRuleError` raised inside the block into a VENUS failure.

        It doesn't restore state: ``OfflineVenus._simulate`` rolls the whole command back when it fails.
        """
        try:
            yield
        except DeckRuleError as err:
            self._simulation_failure(prefix, operation, err.message, err.code)

    def _clear_transport(self, tool: str) -> None:
        state = self.transport_tools[tool]
        state.held_labware = None
        state.origin = None
        state.offset_grip = 0.0
        state.parked = False

    def _reconcile_held_state(self) -> None:
        """Make every tool's held labware agree with the deck."""
        for tool, state in self.transport_tools.items():
            held = self.deck.held_by(tool)
            state.held_labware = None if held is None else held.name

    def _apply_tip_returns(
        self,
        prefix: str,
        operation: str,
        pool_full_code: int,
        rejected_code: int,
        action: Callable[[], None],
    ) -> None:
        """Run ``action`` on the tip model, restoring the model and failing the command if it breaks a tip rule."""
        before = self.tips.clone()
        try:
            action()
        except TipRuleError as error:
            self.tips.restore(before)
            code = pool_full_code if error.kind is TipErrorKind.POOL_FULL else rejected_code
            self._simulation_failure(prefix, operation, error.message, code)

    def _return_to_origins(self, tips: Sequence[tuple[str | None, TipPosition | None]]) -> None:
        """Return each ``(pool, origin)`` tip to its origin rack, or to its pool when the origin isn't registered."""
        self._return_to_positions([origin for _, origin in tips if origin is not None])
        self._return_to_pools([(pool, None) for pool, origin in tips if origin is None or not self._tracked(origin)])

    def _return_to_pools(self, tips: Sequence[tuple[str | None, TipPosition | None]]) -> None:
        """Return each ``(pool, origin)`` tip to its pool, preferring a registered origin. Skips untracked pools."""
        by_pool: dict[str, list[TipPosition | None]] = {}
        for pool, origin in tips:
            if pool is not None and self.tips.has_pool(pool):
                by_pool.setdefault(pool, []).append(origin if origin is not None and self._tracked(origin) else None)
        for pool, origins in by_pool.items():
            self.tips.return_to_pool(pool, origins)

    def _return_to_positions(self, positions: Sequence[TipPosition]) -> None:
        """Return tips to the given slots. Positions on racks that aren't registered are untracked."""
        self.tips.return_to_positions([position for position in positions if self._tracked(position)])

    def _tracked(self, position: TipPosition) -> bool:
        return self.tips.has_rack(position[0])

    def _forget_tip_origins(self, rack: str) -> None:
        """Clear the origin of every held tip that was picked up from ``rack``."""
        key = labware_key(rack)
        for states in self.channels.values():
            for state in states.values():
                if state.pickup_position is not None and labware_key(state.pickup_position[0]) == key:
                    state.pickup_position = None
        for head in (self.mph96, self.mph384):
            head.tip_origins = {
                well: origin for well, origin in head.tip_origins.items() if labware_key(origin[0]) != key
            }

    def _forget_origins_of_missing_racks(self) -> None:
        """Clear held-tip origins that name a rack no longer on the deck."""
        origins = {
            state.pickup_position[0]
            for states in self.channels.values()
            for state in states.values()
            if state.pickup_position is not None
        }
        for head in (self.mph96, self.mph384):
            origins.update(origin[0] for origin in head.tip_origins.values())
        for rack in origins:
            if rack not in self.deck:
                self._forget_tip_origins(rack)

    @staticmethod
    def _simulation_failure(
        prefix: str,
        operation: str,
        message: str,
        return_code: int,
    ) -> NoReturn:
        response = CommandResponse(
            category="Instrument",
            action_name=f"{prefix}.{operation}",
            return_status="Error",
            return_code=return_code,
            return_parameters={"message": message},
        )
        raise VenusCommandFailedError(response)
