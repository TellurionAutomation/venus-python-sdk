"""In-process VENUS transport simulator for testing SDK scripts without VENUS."""

from __future__ import annotations

import copy
import json
import os
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Any

from hamilton_venus.exceptions import VenusCommandFailedError
from hamilton_venus.models import CommandResponse

from venus_run_planner._offline_simulation._ack_only import ACK_ONLY_ACTIONS
from venus_run_planner._offline_simulation._autoload import AutoloadSimulationMixin
from venus_run_planner._offline_simulation._channels import ChannelSimulationMixin
from venus_run_planner._offline_simulation._common import (
    CHANNEL_PREFIXES,
    TRANSPORT_TOOLS,
    InjectedFailure,
    LabwareKeyedMap,
    OfflineChannelState,
    OfflineHHSState,
    OfflineMPH96State,
    OfflineMPH384State,
    OfflineTransportState,
    OfflineWXSState,
    RecordedCommand,
    Reply,
    WellVolumes,
)
from venus_run_planner._offline_simulation._contracts import validate_response_contract
from venus_run_planner._offline_simulation._deck import DeckSimulationMixin
from venus_run_planner._offline_simulation._deck_model import DeckModel
from venus_run_planner._offline_simulation._devices import DeviceSimulationMixin
from venus_run_planner._offline_simulation._instrument import InstrumentSimulationMixin
from venus_run_planner._offline_simulation._liquid import LiquidSimulationMixin
from venus_run_planner._offline_simulation._mph96 import MPH96SimulationMixin
from venus_run_planner._offline_simulation._mph384 import MPH384SimulationMixin
from venus_run_planner._offline_simulation._requests import (
    OfflineFidelityWarning,
    OfflineRequestError,
    prepare_request,
)
from venus_run_planner._offline_simulation._sdk_version import warn_if_sdk_outdated
from venus_run_planner._offline_simulation._seam import OfflineSeam
from venus_run_planner._offline_simulation._snapshot import DeckScene, SimulatorSnapshot
from venus_run_planner._offline_simulation._teaching import TeachingSimulationMixin
from venus_run_planner._offline_simulation._tip_model import TipModel
from venus_run_planner._offline_simulation._tracking import TrackingSimulationMixin
from venus_run_planner._offline_simulation._transport import TransportSimulationMixin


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
    including model validation and position normalization. The real instrument
    client, command dispatcher and their pre-send checks run too; only the
    network calls underneath them are replaced.

    Unknown source-well volumes and tip-pool counts are treated as unlimited so
    scripts can opt into simulation incrementally. Use *well_volumes* and
    *tip_pool_counts* when an underfill should be detected.

    Construct clients inside the ``with`` block: a client built before entry has already bound the real
    transport. Only one ``OfflineVenus`` block can be active at a time. Calls the simulator cannot answer
    raise :class:`OfflineNotSupportedError` and are also listed in ``unsupported_calls``, because SDK code
    that catches broad exceptions can swallow the error.

    Labware existence and placement live in ``deck``, a :class:`DeckModel`; labware names keep the case they
    were sent with and match case-insensitively. *labware_locations* maps a labware name to ``(carrier, site)``
    as a convenience: for each entry, an unknown carrier is added (unplaced, with provisional sites), an unknown
    labware is added as a plate, and the labware is placed on that site.

    Strict mode is the default: actions the simulator does not model and request parameters that do not match
    the recorded command shape are rejected, as is an empty handler response for an action not in
    ``ACK_ONLY_ACTIONS``. Pass ``strict=False`` to run scripts that use actions the simulator does not model
    yet: they are answered leniently, and unknown actions or mismatched parameters emit
    :class:`OfflineFidelityWarning` instead of raising.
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
        strict: bool = True,
        run_log_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        if channel_count < 1:
            raise ValueError("channel_count must be at least 1")

        self.commands: list[RecordedCommand] = []
        self.channel_count = channel_count
        self._strict = strict
        self.well_volumes: LabwareKeyedMap[tuple[str, str], float] = LabwareKeyedMap()
        self.barcodes: LabwareKeyedMap[str, str] = LabwareKeyedMap(barcodes)
        self.deck = DeckModel(strict=strict)
        self.tips = TipModel()
        for pool, count in (tip_pool_counts or {}).items():
            self.tips.ensure_pool(pool, count, 0)
        self.labware_definitions = {}
        self.saved_decks: dict[str, DeckScene] = {}
        self.saved_layouts: dict[str, dict[str, Any]] = {}
        self.liquid_definitions: dict[str, dict[str, Any]] = {}
        self.layout_transport_tools: dict[int, dict[str, Any]] = {}
        self.labware_name_counter = 0
        self.tracked_barcodes: LabwareKeyedMap[tuple[str, str], str] = LabwareKeyedMap()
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
        self._add_initial_labware(labware_locations or {})

        self.replies: dict[str, Reply] = {}
        self.replies.update(replies or {})
        self._failures: defaultdict[str, deque[InjectedFailure]] = defaultdict(deque)
        self.unsupported_calls: list[str] = []
        environment = {"HAMILTON_VENUS_RUN_LOG_ENABLED": "false"}
        if run_log_dir is not None:
            environment = {
                "HAMILTON_VENUS_RUN_LOG_ENABLED": "true",
                "HAMILTON_VENUS_RUN_LOG_DIR": os.fspath(run_log_dir),
                "HAMILTON_VENUS_RUN_LOG_INCLUDE_COM_TRACE": "false",
                "HAMILTON_VENUS_RUN_LOG_CONSOLE_CAPTURE": "false",
            }
        self._seam = OfflineSeam(self, environment)
        self._entered = False

    def __enter__(self) -> OfflineVenus:
        if self._entered:
            raise RuntimeError("OfflineVenus cannot be entered more than once at a time")
        warn_if_sdk_outdated()
        self._seam.install()
        self._entered = True
        return self

    def __exit__(self, *exc_info: object) -> None:
        try:
            self._seam.uninstall()
        finally:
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
        """Return the simulated carrier/site for a labware, or ``None`` if it is unknown or not on a site."""
        return self.deck.location(labware_name) if labware_name in self.deck else None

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

    async def _execute(self, category: str, action_name: str, parameters: dict[str, Any]) -> CommandResponse:
        """Answer one command the dispatcher pushed; failures come back as error responses."""
        command: RecordedCommand = {
            "category": category,
            "action": action_name,
            "parameters": copy.deepcopy(parameters),
        }
        self.commands.append(command)

        if action_name and self._failures[action_name]:
            return self._failure_response(command, self._failures[action_name].popleft())

        reply = self.replies.get(action_name)
        if reply is not None:
            return self._response(command, self._resolve_reply(reply, command["parameters"]))

        try:
            return_parameters = self._simulate(command) if action_name else {}
        except VenusCommandFailedError as exc:
            return exc.response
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
    def _failure_response(command: RecordedCommand, failure: InjectedFailure) -> CommandResponse:
        return CommandResponse(
            category=command["category"] or "",
            action_name=command["action"] or "",
            parameters=command["parameters"],
            return_status="Error",
            return_code=failure.return_code,
            return_parameters={"message": failure.message},
        )

    def _simulate(self, command: RecordedCommand) -> Mapping[str, Any]:
        """Run one command, rolling the whole simulator state back if it raises."""
        before = SimulatorSnapshot.capture(self)
        try:
            return self._dispatch(command)
        except BaseException:
            before.restore(self)
            raise

    def _dispatch(self, command: RecordedCommand) -> Mapping[str, Any]:
        action = command["action"] or ""
        parameters = prepare_request(action, command["parameters"], strict=self._strict)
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
        if self._strict and not result and action not in ACK_ONLY_ACTIONS:
            raise NotImplementedError(
                f"OfflineVenus returns no data for action {action!r}; list it in ACK_ONLY_ACTIONS"
            )
        return result


__all__ = [
    "OfflineChannelState",
    "OfflineFidelityWarning",
    "OfflineMPH96State",
    "OfflineMPH384State",
    "OfflineRequestError",
    "OfflineTransportState",
    "OfflineVenus",
]
