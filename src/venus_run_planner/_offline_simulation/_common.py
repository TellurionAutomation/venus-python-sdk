"""Shared state, types, and validation for offline VENUS simulation."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, NoReturn, TypedDict
from unittest.mock import AsyncMock, MagicMock

from hamilton_venus.exceptions import VenusCommandFailedError
from hamilton_venus.models import CommandResponse

CHANNEL_PREFIXES = ("channels.1mL", "channels.5mL", "channels.MagPip")
CHANNEL_CAPACITY_UL = {
    "channels.1mL": 1000.0,
    "channels.5mL": 5000.0,
    "channels.MagPip": 1000.0,
}
MPH96_CAPACITY_UL = 1000.0
MPH96_WELLS = tuple(f"{row}{column}" for column in range(1, 13) for row in "ABCDEFGH")
TRANSPORT_TOOLS = ("transport.1mL", "transport.5mL", "transport.iswap")
TIP_TYPE_NAMES = {
    0: "300ul Standard Volume Tip",
    1: "1000ul High Volume Tip",
    2: "50ul Standard Volume Tip",
    3: "5mL Tip",
}
TIP_CAPACITY_UL = {
    0: 300.0,
    1: 1000.0,
    2: 50.0,
    3: 5000.0,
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
    pickup_position: tuple[str, str] | None = None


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


@dataclass
class OfflineLabwareState:
    """One labware item on the simulated deck."""

    name: str
    definition: dict[str, Any]
    kind: str
    rows: int
    columns: int
    carrier: str = ""
    site: str = ""
    tip_pool: str | None = None
    tip_type: int | None = None

    @property
    def wells(self) -> tuple[str, ...]:
        if self.rows == 1 and self.columns > 1 and self.kind in {
            "reservoir",
            "tube_carrier",
            "tip_rack",
            "carrier",
        }:
            return tuple(str(index) for index in range(1, self.columns + 1))
        return tuple(
            f"{chr(ord('A') + row)}{column}"
            for column in range(1, self.columns + 1)
            for row in range(self.rows)
        )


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
    well_volumes: dict[tuple[str, str], float]
    tip_pool_counts: dict[str, int]
    labware_locations: dict[str, tuple[str, str]]
    barcodes: dict[str, str]
    channels: dict[str, dict[int, OfflineChannelState]]
    mph96: OfflineMPH96State
    transport_tools: dict[str, OfflineTransportState]
    labware: dict[str, OfflineLabwareState]
    labware_name_counter: int
    tip_pool_tip_types: dict[str, int]
    tip_pool_capacities: dict[str, int]
    tracked_barcodes: dict[tuple[str, str], str]
    labware_definitions: dict[str, tuple[dict[str, Any], bool]]
    saved_decks: dict[str, dict[str, OfflineLabwareState]]
    autoload_tracks: dict[int, str]
    teaching_channel: int
    teaching_needle_loaded: bool
    teaching_x: float
    teaching_y: float
    teaching_z: float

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


def offline_liquid_class_sync() -> MagicMock:
    sync = MagicMock()
    sync.ensure = AsyncMock()

    @contextmanager
    def hold(names: list[str]) -> Iterator[None]:
        del names
        yield

    sync.hold = MagicMock(side_effect=hold)
    return sync
