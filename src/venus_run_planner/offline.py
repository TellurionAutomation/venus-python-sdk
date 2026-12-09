"""In-process VENUS transport simulator for testing SDK scripts without VENUS."""

from __future__ import annotations

import copy
import importlib
import json
import os
from collections import defaultdict, deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from hamilton_venus.exceptions import VenusCommandFailedError
from hamilton_venus.models import CommandResponse, ConnectionState
from venus_run_planner._offline_simulation._autoload import AutoloadSimulationMixin
from venus_run_planner._offline_simulation._channels import ChannelSimulationMixin
from venus_run_planner._offline_simulation._common import (
    CHANNEL_PREFIXES,
    TRANSPORT_TOOLS,
    InjectedFailure,
    OfflineChannelState,
    OfflineHHSState,
    OfflineMPH96State,
    OfflineMPH384State,
    OfflineTransportState,
    OfflineWXSState,
    RecordedCommand,
    Reply,
    WellVolumes,
    offline_liquid_class_library,
    offline_liquid_class_sync,
)
from venus_run_planner._offline_simulation._contracts import validate_response_contract
from venus_run_planner._offline_simulation._deck import DeckSimulationMixin
from venus_run_planner._offline_simulation._devices import DeviceSimulationMixin
from venus_run_planner._offline_simulation._instrument import InstrumentSimulationMixin
from venus_run_planner._offline_simulation._liquid import LiquidSimulationMixin
from venus_run_planner._offline_simulation._mph96 import MPH96SimulationMixin
from venus_run_planner._offline_simulation._mph384 import MPH384SimulationMixin
from venus_run_planner._offline_simulation._teaching import TeachingSimulationMixin
from venus_run_planner._offline_simulation._tracking import TrackingSimulationMixin
from venus_run_planner._offline_simulation._transport import TransportSimulationMixin

_INSTRUMENT_CLIENT_TARGETS = (
    "hamilton_venus._internal._base_instrument_client._AsyncInstrumentClient",
    "hamilton_venus._internal._async_instrument_client._AsyncInstrumentClient",
)


def _resolve_instrument_client_target() -> str:
    for target in _INSTRUMENT_CLIENT_TARGETS:
        module_name, _, attribute_name = target.rpartition(".")
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        if hasattr(module, attribute_name):
            return target
    expected = ", ".join(_INSTRUMENT_CLIENT_TARGETS)
    raise RuntimeError(f"OfflineVenus could not find a compatible hamilton_venus patch target: {expected}")


class OfflineVenus(
    InstrumentSimulationMixin,
    AutoloadSimulationMixin,
    TeachingSimulationMixin,
    DeviceSimulationMixin,
    DeckSimulationMixin,
    TrackingSimulationMixin,
    LiquidSimulationMixin,
    ChannelSimulationMixin,
    MPH96SimulationMixin,
    MPH384SimulationMixin,
    TransportSimulationMixin,
):
    """Replace the VENUS transport with an in-process stateful simulator.

    The normal :class:`~hamilton_venus.StarClient` command methods still run,
    including model validation and position normalization. Only the connection
    to the VENUS WebAPI is replaced.

    Unknown source-well volumes and tip-pool counts are treated as unlimited so
    scripts can opt into simulation incrementally. Use *well_volumes* and
    *tip_pool_counts* when an underfill should be detected.
    """

    def __init__(
        self,
        replies: Mapping[str, Reply] | None = None,
        *,
        well_volumes: WellVolumes | None = None,
        tip_pool_counts: Mapping[str, int] | None = None,
        labware_locations: Mapping[str, tuple[str, str]] | None = None,
        barcodes: Mapping[str, str] | None = None,
        channel_count: int = 8,
        strict: bool = False,
    ) -> None:
        if channel_count < 1:
            raise ValueError("channel_count must be at least 1")

        self.commands: list[RecordedCommand] = []
        self.channel_count = channel_count
        self._strict = strict
        self.well_volumes: dict[tuple[str, str], float] = {}
        self.tip_pool_counts = dict(tip_pool_counts or {})
        self.labware_locations = dict(labware_locations or {})
        self.barcodes = dict(barcodes or {})
        self.labware = {}
        self.labware_definitions = {}
        self.saved_decks = {}
        self.saved_layouts: dict[str, dict[str, Any]] = {}
        self.liquid_definitions: dict[str, dict[str, Any]] = {}
        self.layout_transport_tools: dict[int, dict[str, Any]] = {}
        self.labware_name_counter = 0
        self.tip_pool_tip_types: dict[str, int] = {}
        self.tip_pool_capacities: dict[str, int] = {}
        self.tracked_barcodes: dict[tuple[str, str], str] = {}
        self.autoload_tracks: dict[int, str] = {}
        self.teaching_channel = 1
        self.teaching_needle_loaded = False
        self.teaching_x = 0.0
        self.teaching_y = 0.0
        self.teaching_z = 0.0
        self.front_cover_closed = True
        self.front_cover_locked = False
        self.pip_arm_positions = {1: 0.0, 2: 0.0}
        self.tadm_modes = {
            channel_type: {
                "channel": label,
                "enabled": False,
                "mode": None,
                "upload": None,
            }
            for channel_type, label in (
                (0, "1mL Channel"),
                (1, "5mL Channel"),
                (2, "MPH96"),
            )
        }
        self.cleanup_disabled = False
        self.firmware_debug = False
        self.terminated = False
        self.tip_pool_logging = False
        self.hhs_devices: dict[int, OfflineHHSState] = {}
        self.wxs = OfflineWXSState()
        self.instrument_connected = False
        self.channels: dict[str, dict[int, OfflineChannelState]] = {
            prefix: {channel: OfflineChannelState() for channel in range(1, channel_count + 1)}
            for prefix in CHANNEL_PREFIXES
        }
        self.mph96 = OfflineMPH96State()
        self.mph384 = OfflineMPH384State()
        self.transport_tools = {tool: OfflineTransportState() for tool in TRANSPORT_TOOLS}
        for location, volume in (well_volumes or {}).items():
            self._set_initial_well_volume(location, volume)

        self.replies: dict[str, Reply] = {}
        self.replies.update(replies or {})
        self._failures: defaultdict[str, deque[InjectedFailure]] = defaultdict(deque)
        self._patch = patch(_resolve_instrument_client_target())
        self._env = patch.dict(os.environ, {"HAMILTON_VENUS_RUN_LOG_ENABLED": "false"})
        self._entered = False

    def __enter__(self) -> OfflineVenus:
        if self._entered:
            raise RuntimeError("OfflineVenus cannot be entered more than once at a time")
        self._entered = True
        self._env.start()
        cls = self._patch.start()
        instrument = MagicMock()
        async def start(*, auto_connect: bool, deck_name: str | None) -> None:
            del deck_name
            self.instrument_connected = auto_connect
            self.terminated = False

        instrument.start = AsyncMock(side_effect=start)
        instrument.stop = AsyncMock()
        instrument.status_is_connected = AsyncMock(side_effect=lambda: self.instrument_connected)
        instrument.status_is_idle = AsyncMock(side_effect=lambda: not self.terminated)
        instrument.connection_state = ConnectionState.CONNECTED
        instrument.liquid_class_sync = offline_liquid_class_sync()
        instrument.liquid_class_library = offline_liquid_class_library(
            self.liquid_definitions
        )

        venus = MagicMock()
        venus.send_command = AsyncMock(side_effect=self._send)
        venus.get_file_asset = AsyncMock(return_value=b"")
        venus.set_command_guard = MagicMock()
        venus._command_timeout = 60.0

        @contextmanager
        def override_command_timeout(seconds: float) -> Iterator[None]:
            previous = venus._command_timeout
            venus._command_timeout = seconds
            try:
                yield
            finally:
                venus._command_timeout = previous

        instrument.override_command_timeout = MagicMock(side_effect=override_command_timeout)
        instrument.venus = venus
        cls.return_value = instrument
        return self

    def __exit__(self, *exc_info: object) -> None:
        try:
            self._patch.stop()
        finally:
            self._env.stop()
            self._entered = False

    def inject_failure(
        self,
        action_name: str,
        *,
        count: int = 1,
        return_code: int = 1,
        message: str = "Injected offline VENUS failure",
    ) -> None:
        """Make the next *count* commands for *action_name* fail."""
        if count < 1:
            raise ValueError("count must be at least 1")
        self._failures[action_name].extend(InjectedFailure(return_code, message) for _ in range(count))

    def get_well_volume(self, labware_id: str, well_id: str) -> float | None:
        """Return a configured well volume, or ``None`` for an unconstrained well."""
        return self.well_volumes.get((labware_id, well_id))

    def get_channel(self, channel: int, *, action_prefix: str = "channels.1mL") -> OfflineChannelState:
        """Return a channel state, raising for unsupported channel selections."""
        try:
            return self.channels[action_prefix][channel]
        except KeyError as exc:
            raise ValueError(
                f"unknown simulated channel {channel} for {action_prefix!r}"
            ) from exc

    def get_labware_location(self, labware_name: str) -> tuple[str, str] | None:
        """Return the simulated carrier/site for a labware, if known."""
        return self.labware_locations.get(labware_name)

    def get_transport(
        self,
        tool: str = "transport.1mL",
    ) -> OfflineTransportState:
        """Return one simulated transport tool."""
        try:
            return self.transport_tools[tool]
        except KeyError as exc:
            raise ValueError(f"unknown simulated transport tool {tool!r}") from exc

    def dump(self) -> str:
        """Serialize recorded commands as JSON Lines."""
        return "\n".join(json.dumps(command, default=str) for command in self.commands)

    async def _send(
        self,
        category: str | None = None,
        action_name: str | None = None,
        parameters: dict[str, Any] | None = None,
        **_: Any,
    ) -> CommandResponse:
        command: RecordedCommand = {
            "category": category,
            "action": action_name,
            "parameters": copy.deepcopy(parameters or {}),
        }
        self.commands.append(command)

        if action_name and self._failures[action_name]:
            self._raise_command_failure(command, self._failures[action_name].popleft())

        reply = self.replies.get(action_name or "")
        if reply is not None:
            return self._response(command, self._resolve_reply(reply, command["parameters"]))

        return_parameters = self._simulate(command) if action_name else {}
        return self._response(command, return_parameters)

    @staticmethod
    def _response(command: RecordedCommand, return_parameters: Mapping[str, Any]) -> CommandResponse:
        response = CommandResponse(
            category=command["category"] or "",
            action_name=command["action"] or "",
            parameters=command["parameters"],
            return_status="Success",
            return_code=0,
            return_parameters=dict(return_parameters),
        )
        validate_response_contract(response)
        return response

    @staticmethod
    def _resolve_reply(reply: Reply, parameters: dict[str, Any]) -> Mapping[str, Any]:
        result = reply(parameters) if callable(reply) else reply
        if not isinstance(result, Mapping):
            raise TypeError("offline VENUS replies must return a mapping")
        return result

    @staticmethod
    def _raise_command_failure(command: RecordedCommand, failure: InjectedFailure) -> None:
        response = CommandResponse(
            category=command["category"] or "",
            action_name=command["action"] or "",
            parameters=command["parameters"],
            return_status="Error",
            return_code=failure.return_code,
            return_parameters={"message": failure.message},
        )
        raise VenusCommandFailedError(response)

    def _simulate(self, command: RecordedCommand) -> Mapping[str, Any]:
        action = command["action"] or ""
        parameters = command["parameters"]
        result: Mapping[str, Any] | None
        if action.startswith("mph96."):
            result = self._simulate_mph96(action.removeprefix("mph96."), parameters)
        elif action.startswith("mph384."):
            result = self._simulate_mph384(action.removeprefix("mph384."), parameters)
        elif action.startswith("transport."):
            result = self._simulate_transport(action, parameters)
        elif action.startswith("autoload."):
            result = self._simulate_autoload(action, parameters)
        elif action.startswith("teaching.1mL."):
            result = self._simulate_teaching(action, parameters)
        elif action.startswith("tracking."):
            result = self._simulate_tracking(action, parameters)
        elif action.startswith(("HHS.", "WXS.")):
            result = self._simulate_device(action, parameters)
        elif action.startswith("liquidClass."):
            result = self._simulate_liquid(action, parameters)
        elif action.startswith(("labware.", "tipPool.", "deck.")) or action in {
            "status.getAddedCarriers",
            "status.getAddedPlates",
            "status.getAddedTipRacks",
            "status.getAddedReservoirs",
            "status.getLabwareLocation",
            "status.getLabwareOnCarrier",
            "status.getLabwareCoordinates",
            "status.getAvailableTracks",
            "status.getOccupiedTracks",
            "status.isTrackOccupied",
            "status.getAvailableCarrierSites",
            "status.getOccupiedCarrierSites",
            "status.getLabwarePositions",
            "status.getTopLabware",
            "status.getTransportTool",
            "status.getTransportToolIds",
        }:
            result = self._simulate_deck(action, parameters)
        elif action.startswith(
            (
                "configuration.",
                "statusLight.",
                "loadTray.",
                "frontCover.",
                "maintenance.",
                "firmware.",
                "pipArm.",
            )
        ) or action in {
            "status.init",
            "status.connect",
            "status.terminate",
            "status.getTADMMode",
            "status.setTADMMode",
        }:
            result = self._simulate_instrument(action, parameters)
        else:
            prefix, separator, operation = action.rpartition(".")
            result = (
                self._simulate_channels(prefix, operation, parameters)
                if separator and prefix in self.channels
                else None
            )

        if result is None:
            if self._strict:
                raise NotImplementedError(f"OfflineVenus has no state model for action {action!r}")
            return {}
        return result


__all__ = [
    "OfflineChannelState",
    "OfflineMPH96State",
    "OfflineMPH384State",
    "OfflineTransportState",
    "OfflineVenus",
]
