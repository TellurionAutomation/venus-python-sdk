"""The seam between the real SDK client stack and the offline simulator.

Only what touches the network is replaced; everything above it (command guard, ``_before_command``, run
log, ``success == False`` handling) runs unmodified. Targets are resolved by name and checked against the
expected kind and signature when the seam is installed.
"""

from __future__ import annotations

import importlib
import inspect
import itertools
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Literal, NoReturn

from hamilton_venus.exceptions import VenusError
from hamilton_venus.models import CommandResponse, ConnectionState, InstrumentType

from venus_run_planner._offline_simulation._deck_model import TRACK_COUNT
from venus_run_planner._offline_simulation._instrument import VANTAGE_TRACK_COUNT
from venus_run_planner._offline_simulation._sdk_version import describe_sdk_versions

if TYPE_CHECKING:
    from venus_run_planner.offline import OfflineVenus

_DISPATCHER = "hamilton_venus._internal._run_message_command_dispatcher", "_RunMessageCommandDispatcher"
_INSTRUMENT = "hamilton_venus._internal._async_instrument_client", "_AsyncInstrumentClient"
_LISTENER = "hamilton_venus._internal._signalr_listener", "_SignalRListener"
_VENUS = "hamilton_venus.venus_client", "VenusClient"

_MISSING = object()
_OFFLINE_RUN_GUID = "offline-run"
_trace_logger = logging.getLogger("hamilton_venus.traces")

TargetKind = Literal["async", "sync", "property"]


class OfflineSeamError(RuntimeError):
    """The vendor SDK no longer matches what the offline seam patches."""


class OfflineNotSupportedError(VenusError, NotImplementedError):
    """An SDK path needs the VENUS WebAPI and the offline simulator has no implementation for it.

    It is a ``VenusError`` so SDK code that already handles an unreadable VENUS resource (for example
    ``deck_import`` reading a layout file) keeps working offline instead of crashing.
    """


@dataclass(frozen=True)
class SeamTarget:
    """One attribute replaced while ``OfflineVenus`` is entered."""

    module: str
    owner: str
    attribute: str
    signature: str
    replacement: Callable[[OfflineVenus], object]
    kind: TargetKind = "async"

    @property
    def name(self) -> str:
        return f"{self.module}.{self.owner}.{self.attribute}"


def signature_shape(function: Callable[..., object]) -> str:
    """Render parameter names, kinds and which have defaults; annotations are ignored."""
    parts: list[str] = []
    keyword_marker_added = False
    positional_only_open = False
    for parameter in inspect.signature(function).parameters.values():
        if positional_only_open and parameter.kind is not inspect.Parameter.POSITIONAL_ONLY:
            parts.append("/")
            positional_only_open = False
        if parameter.kind is inspect.Parameter.POSITIONAL_ONLY:
            positional_only_open = True
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            text = f"*{parameter.name}"
            keyword_marker_added = True
        elif parameter.kind is inspect.Parameter.VAR_KEYWORD:
            text = f"**{parameter.name}"
        else:
            if parameter.kind is inspect.Parameter.KEYWORD_ONLY and not keyword_marker_added:
                parts.append("*")
                keyword_marker_added = True
            text = parameter.name
        if parameter.default is not inspect.Parameter.empty:
            text += "=..."
        parts.append(text)
    if positional_only_open:
        parts.append("/")
    return f"({', '.join(parts)})"


def _refuse(offline: OfflineVenus, message: str) -> NoReturn:
    offline.unsupported_calls.append(message)
    raise OfflineNotSupportedError(message)


def _push_command(offline: OfflineVenus) -> object:
    message_ids = itertools.count(1)

    async def push(
        dispatcher: Any, category: str, action_name: str, parameters: dict[str, Any]
    ) -> str:
        response = await offline._execute(category, action_name, parameters)
        message_id = f"offline-{next(message_ids)}"
        dispatcher._pending_responses[message_id] = response
        return message_id

    return push


def _wait_for_response(offline: OfflineVenus) -> object:
    del offline

    async def wait(dispatcher: Any, action_name: str, message_id: str) -> CommandResponse | None:
        del action_name
        try:
            response: CommandResponse = dispatcher._pending_responses.pop(message_id)
        except KeyError:
            raise OfflineSeamError(f"no offline response is pending for message id {message_id!r}") from None
        return response

    return wait


def _start(offline: OfflineVenus) -> object:
    async def start(instrument: Any, *, auto_connect: bool = True, deck_name: str | None = None) -> None:
        venus = instrument._venus
        is_vantage = instrument._instrument_type == InstrumentType.Vantage
        offline.deck.track_count = VANTAGE_TRACK_COUNT if is_vantage else TRACK_COUNT
        venus.set_before_command(instrument._before_command)
        venus.reset_command_state()
        offline.instrument_connected = False
        offline.terminated = False
        if instrument._run_log is not None:
            instrument._run_log.set_run_guid(_OFFLINE_RUN_GUID, "offline")
        if deck_name:
            await venus.send_command(
                category="Deck Layout",
                action_name="deck.loadDeck",
                parameters={"deck": deck_name, "previous": False},
            )
        if auto_connect:
            await venus.send_command(
                category="Instrument", action_name="status.connect", parameters={"initialize": False}
            )

    return start


def _stop(offline: OfflineVenus) -> object:
    del offline

    async def stop(instrument: Any) -> None:
        instrument._method_file_manager.cleanup()
        if instrument._trace_handler is not None:
            _trace_logger.removeHandler(instrument._trace_handler)
            instrument._trace_handler = None

    return stop


def _status_is_connected(offline: OfflineVenus) -> object:
    async def status_is_connected(instrument: Any) -> bool:
        del instrument
        return offline.instrument_connected

    return status_is_connected


def _status_is_idle(offline: OfflineVenus) -> object:
    async def status_is_idle(instrument: Any) -> bool:
        del instrument
        return not offline.terminated

    return status_is_idle


def _connected_listener_state(offline: OfflineVenus) -> object:
    del offline
    return property(lambda listener: ConnectionState.CONNECTED)


def _http_backstop(offline: OfflineVenus) -> object:
    async def request(client: Any, method: str, path: str, **kwargs: Any) -> NoReturn:
        del client, kwargs
        _refuse(offline, f"OfflineVenus cannot send HTTP requests to VENUS: {method} {path}")

    return request


def _not_supported(method_name: str, owner: str = "VenusClient") -> Callable[[OfflineVenus], object]:
    def factory(offline: OfflineVenus) -> object:
        async def unsupported(client: Any, *args: Any, **kwargs: Any) -> NoReturn:
            del client, args, kwargs
            _refuse(offline, f"{owner}.{method_name} has no offline implementation")

        return unsupported

    return factory


def _constant(value: object) -> Callable[[OfflineVenus], object]:
    def factory(offline: OfflineVenus) -> object:
        del offline

        async def answer(client: Any, *args: Any, **kwargs: Any) -> object:
            del client, args, kwargs
            return value

        return answer

    return factory


def _venus(attribute: str, signature: str, replacement: Callable[[OfflineVenus], object]) -> SeamTarget:
    return SeamTarget(*_VENUS, attribute, signature, replacement)


SEAM_TARGETS: tuple[SeamTarget, ...] = (
    SeamTarget(*_DISPATCHER, "_push_command", "(self, category, action_name, parameters)", _push_command),
    SeamTarget(*_DISPATCHER, "_wait_for_response", "(self, action_name, message_id)", _wait_for_response),
    SeamTarget(
        *_DISPATCHER,
        "send_signal_command",
        "(self, category, action_name, parameters=..., timeout=..., *, default_timeout, signal_channel)",
        _not_supported("send_signal_command", "_RunMessageCommandDispatcher"),
    ),
    SeamTarget(
        *_DISPATCHER,
        "_wait_for_run_message_channel",
        "(self, channel, timeout, wake_event=...)",
        _not_supported("_wait_for_run_message_channel", "_RunMessageCommandDispatcher"),
    ),
    SeamTarget(*_INSTRUMENT, "start", "(self, *, auto_connect=..., deck_name=...)", _start),
    SeamTarget(*_INSTRUMENT, "stop", "(self)", _stop),
    SeamTarget(*_INSTRUMENT, "status_is_connected", "(self)", _status_is_connected),
    SeamTarget(*_INSTRUMENT, "status_is_idle", "(self)", _status_is_idle),
    SeamTarget(*_LISTENER, "state", "(self)", _connected_listener_state, "property"),
    _venus("_request", "(self, method, path, *, json=..., params=..., error_prefix=...)", _http_backstop),
    _venus("get_file_asset", "(self, path, asset_type=...)", _not_supported("get_file_asset")),
    _venus("get_run_guid", "(self)", _constant("")),
    _venus("get_deckwatch_enabled", "(self)", _constant(False)),
    _venus("get_system_paths", "(self)", _not_supported("get_system_paths")),
    _venus("register_error_handler", "(self, key)", _not_supported("register_error_handler")),
    _venus("unregister_error_handler", "(self, key)", _not_supported("unregister_error_handler")),
    _venus("get_error_handler_registered", "(self)", _not_supported("get_error_handler_registered")),
    _venus("get_camera_metadata", "(self)", _not_supported("get_camera_metadata")),
    _venus("get_camera_live_stream", "(self, camera_id)", _not_supported("get_camera_live_stream")),
    _venus("get_camera_image_url", "(self, camera_id)", _not_supported("get_camera_image_url")),
    _venus("start_camera_recording", "(self, camera_ids)", _not_supported("start_camera_recording")),
    _venus(
        "stop_camera_recording",
        "(self, camera_ids, path_to_save_recording=...)",
        _not_supported("stop_camera_recording"),
    ),
    _venus("add_camera_bookmark", "(self, bookmark)", _not_supported("add_camera_bookmark")),
    _venus(
        "export_camera_stream",
        "(self, camera_id, start_time, end_time)",
        _not_supported("export_camera_stream"),
    ),
)


def _seam_error(message: str) -> OfflineSeamError:
    return OfflineSeamError(f"{message}; {describe_sdk_versions()}")


def _resolve(target: SeamTarget) -> tuple[type, object]:
    try:
        owner = getattr(importlib.import_module(target.module), target.owner)
        current = getattr(owner, target.attribute)
    except (ImportError, AttributeError) as exc:
        raise _seam_error(f"OfflineVenus patch target {target.name} not found ({exc})") from exc
    return owner, current


def _kind_of(current: object) -> TargetKind:
    if isinstance(current, property):
        return "property"
    return "async" if inspect.iscoroutinefunction(current) else "sync"


def _verify(target: SeamTarget) -> type:
    owner, current = _resolve(target)
    actual_kind = _kind_of(current)
    if actual_kind != target.kind:
        raise _seam_error(
            f"OfflineVenus patch target {target.name} changed: expected kind {target.kind}, found {actual_kind}"
        )
    function = current.fget if isinstance(current, property) else current
    try:
        actual = signature_shape(function)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise _seam_error(f"OfflineVenus patch target {target.name} has no readable signature ({exc})") from exc
    if actual != target.signature:
        raise _seam_error(
            f"OfflineVenus patch target {target.name} changed: expected signature {target.signature}, found {actual}"
        )
    return owner


class OfflineSeam:
    """Patches the SDK classes for the duration of an ``OfflineVenus`` block."""

    _active: ClassVar[OfflineSeam | None] = None

    def __init__(self, offline: OfflineVenus, environment: Mapping[str, str]) -> None:
        self._offline = offline
        self._environment = dict(environment)
        self._saved_attributes: list[tuple[type, str, object]] = []
        self._saved_environment: dict[str, str | None] = {}

    def install(self) -> None:
        if OfflineSeam._active is not None:
            raise RuntimeError(
                "Another OfflineVenus block is already active, and the SDK can only be patched by one at a time. "
                "Exit it before entering this one."
            )
        targets = SEAM_TARGETS
        owners = [_verify(target) for target in targets]
        OfflineSeam._active = self
        try:
            for target, owner in zip(targets, owners, strict=True):
                self._saved_attributes.append((owner, target.attribute, owner.__dict__.get(target.attribute, _MISSING)))
                setattr(owner, target.attribute, target.replacement(self._offline))
            for key, value in self._environment.items():
                self._saved_environment[key] = os.environ.get(key)
                os.environ[key] = value
        except BaseException:
            self.uninstall()
            raise

    def uninstall(self) -> None:
        errors: list[Exception] = []
        for owner, attribute, original in reversed(self._saved_attributes):
            try:
                if original is _MISSING:
                    delattr(owner, attribute)
                else:
                    setattr(owner, attribute, original)
            except Exception as exc:
                errors.append(exc)
        for key, previous in self._saved_environment.items():
            try:
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
            except Exception as exc:
                errors.append(exc)
        self._saved_attributes.clear()
        self._saved_environment.clear()
        if OfflineSeam._active is self:
            OfflineSeam._active = None
        if errors:
            raise errors[0]
