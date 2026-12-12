"""T0-DISCOVERY: a recording run over every public client command method cross-checks the AST discovery."""

from __future__ import annotations

import copy
import enum
import inspect
import json
import types
import typing
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import hamilton_venus
import pytest
from hamilton_venus import StarClient, VantageClient, error_simulator, taught_locations
from hamilton_venus.error_handling import profile
from hamilton_venus.exceptions import VenusCommandFailedError, VenusError
from hamilton_venus.models import LabwareDefinitionSingleResponse, compound_results, liquid_handling_settings
from hamilton_venus.teaching import TeachingError
from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from planner_tests._isolation import isolate_run_log, isolate_shared_py32_runtime
from planner_tests._offline_actions import client_command_actions
from venus_run_planner import OfflineVenus
from venus_run_planner._offline_simulation._ack_only import ACK_ONLY_ACTIONS
from venus_run_planner._offline_simulation._contracts import _ACTION_RESPONSE_MODELS
from venus_run_planner._offline_simulation._requests import (
    _ACTION_REQUEST_MODELS,
    _UNTYPED_REQUESTS,
)
from venus_run_planner._offline_simulation._seam import OfflineNotSupportedError

_PACKAGE_ROOT = Path(__file__).parents[1]
_SDK_ROOT = Path(hamilton_venus.__file__).parent
_IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
_LABWARE_FIXTURES = Path(__file__).parent / "fixtures" / "labware"

# Public methods that no recording run can cover, with the reason. A method that sends nothing and is not listed
# here fails test_every_public_method_sends_an_action.
EXEMPT_METHODS: dict[str, str] = {
    "start": "connection lifecycle; the offline seam replaces it",
    "stop": "connection lifecycle; the offline seam replaces it",
    "send_command": "forwards a caller-chosen action; the callers are covered individually",
    "set_command_timeout": "local setting; sends nothing",
    "pop_command_warnings": "local buffer read; sends nothing",
    "use_error_profile": "local configuration; sends nothing",
    "get_labware_spec": "resolves a definition locally; sends nothing",
    "register_labware_definition": "registers a definition locally; sends nothing",
    "instrument_is_connected": "answered by the connection seam, not a command",
    "instrument_is_idle": "answered by the connection seam, not a command",
    "clear_taught_locations": "reads and writes the local taught-location store",
    "get_taught_locations": "reads the local taught-location store",
    "get_taught_offset": "reads the local taught-location store",
    "get_taught_position": "reads the local taught-location store",
    "get_taught_positions": "reads the local taught-location store",
    "register_taught_offset": "writes the local taught-location store",
    "register_taught_position": "writes the local taught-location store",
    "remove_taught_offset": "writes the local taught-location store",
    "remove_taught_position": "writes the local taught-location store",
    "resolve_taught_location": "reads the local taught-location store",
    "get_split_wells": "reads the local split-well store",
    "remove_split_wells": "writes the local split-well store",
    "get_tilt_settings": "reads the local tilt store",
    "get_tilted_labware": "reads the local tilt store",
    "is_labware_tilted": "reads the local tilt store",
    "clear_simulated_errors": "HTTP call to the error simulator; no command action",
    "list_simulatable_errors": "HTTP call to the error simulator; no command action",
    "list_simulatable_modules": "HTTP call to the error simulator; no command action",
    "list_simulatable_steps": "HTTP call to the error simulator; no command action",
    "simulate_error": "HTTP call to the error simulator; no command action",
    "simulate_error_by_code": "HTTP call to the error simulator; no command action",
    "deckwatch_add_bookmark": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_close_live_view": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_export_clip": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_camera_selection": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_cameras": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_error_clips": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_live_streams": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_run_clips": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_settings": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_get_timestamp": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_is_enabled": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_open_live_view": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_save_camera_images": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_select_cameras": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_start_recording": "DeckWatch is read over HTTP and the file system; no command action",
    "deckwatch_stop_recording": "DeckWatch is read over HTTP and the file system; no command action",
}

# Actions in the AST-discovered or recorded set that the simulator does not handle, with the reason.
EXEMPT_ACTIONS: dict[str, str] = {}

# Actions in the AST-discovered set that no recorded call sends, with the reason.
UNRECORDED_ACTIONS: dict[str, str] = {}

# Per client: methods that legitimately send no command when called with synthesized arguments.
SILENT_METHODS: dict[str, dict[str, str]] = {
    "StarClient": {
        "add_liquid_waste": "raises ValueError before sending: Vantage only",
        "front_cover_is_locked": "raises VenusCommandUnsupportedError before sending: not on a STAR",
    },
    "VantageClient": {
        "core_present_and_scan": "raises VenusCommandUnsupportedError before sending: STAR only",
        "iswap_present_and_scan": "raises VenusCommandUnsupportedError before sending: STAR only",
    },
}

_NEEDS_TIPS = "the SDK refuses the call: the synthesized tip pool holds no tips"

_NO_TIP_REPLY = "the simulated instrument holds no tip, so the command fails instead of replying"

# ACK_ONLY_ACTIONS entries whose recorded calls get no reply to check.
ACK_ONLY_UNCHECKABLE: dict[str, str] = {
    "channels.1mL.dispenseOnTheFly": _NO_TIP_REPLY,
    "channels.5mL.dispenseOnTheFly": _NO_TIP_REPLY,
    "channels.MagPip.dispenseOnTheFly": _NO_TIP_REPLY,
    "channels.1mL.tipEject": _NO_TIP_REPLY,
    "channels.5mL.tipEject": _NO_TIP_REPLY,
    "channels.MagPip.tipEject": _NO_TIP_REPLY,
    "mph96.tipEject": _NO_TIP_REPLY,
    "mph384.tipEject": _NO_TIP_REPLY,
    "labware.updateLabwareDefinition": "the simulator rejects an update of a system-defined definition",
}

# Public methods the offline simulator refuses by design (OfflineNotSupportedError), with the reason.
OFFLINE_UNSUPPORTED_METHODS: dict[str, str] = {}

# Methods that raise the listed exception type, with the reason, when called with synthesized arguments. They still
# send their command, so the action is recorded.
FAILING_METHODS: dict[str, tuple[type[Exception], str]] = {
    **dict.fromkeys(
        [
            "add_reagent",
            "copy_plate",
            "hit_picking",
            "pool_samples",
            "replicate_samples",
            "serial_dilution_by_dilution_factor",
            "serial_dilution_by_volume",
        ],
        (ValueError, _NEEDS_TIPS),
    ),
    **dict.fromkeys(
        [
            "aspirate",
            "aspirate_5ml",
            "aspirate_magpip",
            "aspirate_mph384",
            "aspirate_mph96",
            "dispense",
            "dispense_5ml",
            "dispense_magpip",
            "dispense_mph384",
            "dispense_mph96",
            "dispense_on_the_fly",
            "dispense_on_the_fly_5ml",
            "dispense_on_the_fly_magpip",
            "detect_liquid_level",
            "detect_liquid_level_5ml",
            "detect_liquid_level_magpip",
            "mph384_detect_liquid_level",
            "mph96_detect_liquid_level",
            "tip_eject",
            "tip_eject_5ml",
            "tip_eject_magpip",
            "tip_eject_mph384",
            "tip_eject_mph96",
        ],
        (VenusCommandFailedError, "the simulated instrument holds no tip, so the command fails"),
    ),
    **dict.fromkeys(
        [
            "core_5ml_transport_return_plate",
            "core_transport_return_plate",
            "iswap_put_labware",
            "iswap_put_labware_complex_movement",
        ],
        (VenusCommandFailedError, "the simulated transport arm holds no labware"),
    ),
    "deck_get_saved_layout": (VenusCommandFailedError, "no saved layout has the synthesized name"),
    "labware_definition_update_definition": (VenusCommandFailedError, "the synthesized definition is system-defined"),
    "labware_update_definition": (VenusCommandFailedError, "the synthesized definition is system-defined"),
    "delete_liquid_class": (VenusError, "VENUS reports no class deleted for an unknown name"),
    "teach_well": (TeachingError, "the SDK refuses the call: no teaching needle is picked up"),
}

# The default deck: carrier "carrier_x" far from track 1, with plate "x" at site 2 and sites 1 and 3-5 empty.
_CARRIER_TRACK = 30

# Arguments the type hints alone cannot make valid.
ARGUMENT_OVERRIDES: dict[str, dict[str, Any]] = {
    "move_carrier": {"labware_name": "carrier_x", "left_track": 40},
    "autoload_load_carrier_by_track": {"track_id": _CARRIER_TRACK},
    "autoload_unload_carrier_by_track": {"track_id": _CARRIER_TRACK},
    "add_tubes_to_carrier": {"positions": [{"position": "1", "tube": "Tub_17x75_FlipTop_A00"}]},
    "check_tip_reach": {"tip_pool": "Tips"},
    "deck_set_saved_layout": {"layout": {"Layout": {"Carrier": "C"}}},
    "find_liquid_classes": {"tip_pool": "Tips"},
    "serial_dilution_by_volume": {"diluent_tip_pool": "Tips"},
    "set_barcodes": {"barcodes": "B1"},
    "set_labware_volume": {"volume": 1.0},
    "teaching_measure_wall": {"safe_height": 200.0, "min_search_z": 150.0, "well_width": 5.0},
    "teaching_measure_z": {"z_start": 200.0, "z_min": 150.0},
}

_CLIENT_FACTORIES: dict[str, Callable[[], Any]] = {
    "StarClient": lambda: StarClient(auto_connect=False),
    "VantageClient": lambda: VantageClient(auto_connect=False),
}

# Names the SDK imports only under TYPE_CHECKING.
_TYPE_NAMESPACE: dict[str, Any] = {
    **vars(compound_results),
    **vars(error_simulator),
    **vars(liquid_handling_settings),
    **vars(profile),
}


# Dummy strings for parameters that name something other than the default plate "x".
_STRING_ARGUMENTS = {"carrier": "carrier_x", "carrier_id": "carrier_x", "site": "1"}


def _minimal(annotation: Any, name: str) -> Any:
    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin in (typing.Union, types.UnionType):
        arms = [arm for arm in arguments if arm is not type(None)]
        return _minimal(next((arm for arm in arms if arm is str), arms[0]), name)
    if origin is list:
        return [_minimal(arguments[0], name)]
    if origin is dict:
        return {}
    if annotation is bool:
        return False
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is str or annotation is typing.Any:
        return _STRING_ARGUMENTS.get(name, "x")
    if inspect.isclass(annotation) and issubclass(annotation, enum.Enum):
        return next(iter(annotation))
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return _minimal_model(annotation)
    raise TypeError(f"cannot generate a value for parameter {name!r} of type {annotation!r}")


def _minimal_model(model: type[BaseModel]) -> BaseModel:
    hints = typing.get_type_hints(model)
    values = {
        (field.alias or field_name): _minimal(hints[field_name], field_name)
        for field_name, field in model.model_fields.items()
        if field.default is PydanticUndefined and field.default_factory is None
    }
    return model.model_validate(values)


def _call_arguments(client_class: type, method_name: str) -> dict[str, Any]:
    method = getattr(client_class, method_name)
    if any(p.kind is p.VAR_POSITIONAL for p in inspect.signature(method).parameters.values()):
        # The channel mixins wrap an implementation whose signature the public name does not carry.
        method = getattr(client_class, f"_{method_name.removesuffix('_5ml')}_impl")
    hints = typing.get_type_hints(method, localns=_TYPE_NAMESPACE)
    overrides = ARGUMENT_OVERRIDES.get(method_name, {})
    required = {
        name: _minimal(hints[name], name)
        for name, parameter in list(inspect.signature(method).parameters.items())[1:]
        if parameter.default is inspect.Parameter.empty
        and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)
        and name not in overrides
    }
    return {**required, **overrides}


class Recording(typing.NamedTuple):
    sent: dict[str, list[str]]
    silent: dict[str, str]
    simulator_refusals: dict[str, str]
    offline_unsupported: dict[str, str]
    raised: dict[str, Exception]


class SimulatedCommand(typing.NamedTuple):
    action: str
    parameters: dict[str, Any]
    result: dict[str, Any]


class Run(typing.NamedTuple):
    recordings: dict[str, Recording]
    simulated: list[SimulatedCommand]
    files_before: list[tuple[str, str, int, int]]
    files_after: list[tuple[str, str, int, int]]


def _prepare_split_wells(client: Any) -> None:
    definition = json.loads((_LABWARE_FIXTURES / "Greiner_Culture_Plate_6.json").read_text(encoding="utf-8-sig"))
    response = LabwareDefinitionSingleResponse.model_validate(
        {"returnParameters": {"labwareName": "Plate6", "definition": definition}}
    )
    client.labware_get_params_from_id = lambda *args, **kwargs: response


def _prepare_plate_x(client: Any) -> None:
    client.add_carrier("PLT_CAR_L5MD_A00", left_track=_CARRIER_TRACK, labware_id="carrier_x")
    client.add_plate("Cos_96_Rd", "carrier_x", "2", plate_id="x")


# Per-method client preparation for calls whose commands depend on state the offline deck does not provide.
PREPARE_CLIENT: dict[str, Callable[[Any], None]] = {
    "split_wells": _prepare_split_wells,
}


def _record(client_name: str) -> Recording:
    client_class = type(_CLIENT_FACTORIES[client_name]())
    methods = [
        name
        for name, _ in inspect.getmembers(client_class, inspect.isfunction)
        if not name.startswith("_") and name not in EXEMPT_METHODS
    ]
    recording = Recording({}, {}, {}, {}, {})
    for name in methods:
        offline = OfflineVenus(strict=True)
        outcome = "returned"
        with offline, _CLIENT_FACTORIES[client_name]() as client:
            _prepare_plate_x(client)
            PREPARE_CLIENT.get(name, lambda _client: None)(client)
            prepared = len(offline.commands)
            try:
                getattr(client, name)(**_call_arguments(client_class, name))
            except OfflineNotSupportedError as error:
                outcome = f"{type(error).__name__}: {error}"
                recording.offline_unsupported[name] = str(error)
            except NotImplementedError as error:
                outcome = f"{type(error).__name__}: {error}"
                recording.simulator_refusals[name] = str(error)
            except Exception as error:
                outcome = f"{type(error).__name__}: {error}"
                recording.raised[name] = error
        # The commands list is written before the simulator dispatches, so a simulator error cannot hide an action.
        actions = [command["action"] for command in offline.commands[prepared:]]
        assert None not in actions, f"{client_name}.{name} sent a command without an action"
        if actions:
            recording.sent[name] = actions
        else:
            recording.silent[name] = outcome
    return recording


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Run:
    layout = tmp_path_factory.mktemp("active_layout")
    worklist = tmp_path_factory.mktemp("worklist") / "transfers.csv"
    worklist.write_text("source_labware,source_well,dest_labware,dest_well,volume\nSource,A1,Dest,A1,10\n")
    results: list[SimulatedCommand] = []
    simulate = OfflineVenus._simulate

    def capture(self: OfflineVenus, command: Any) -> Mapping[str, Any]:
        result = simulate(self, command)
        results.append(SimulatedCommand(command["action"], copy.deepcopy(command["parameters"]), dict(result)))
        return result

    cwd = tmp_path_factory.mktemp("recording_cwd")
    files_before = _file_snapshot(cwd)
    with pytest.MonkeyPatch.context() as patch:
        isolate_run_log(patch, cwd)
        isolate_shared_py32_runtime(patch, cwd)
        patch.chdir(cwd)
        # The teaching register=True path writes TaughtLocations.json to the SDK's Active Layout folder.
        patch.setattr(taught_locations, "get_sdk_active_layout_path", lambda: layout)
        patch.setattr(OfflineVenus, "_simulate", capture)
        patch.setitem(ARGUMENT_OVERRIDES, "hit_picking", {"transfer_csv": str(worklist)})
        recordings = {client_name: _record(client_name) for client_name in _CLIENT_FACTORIES}
        files_after = _file_snapshot(cwd)
    return Run(recordings, results, files_before, files_after)


def _file_snapshot(cwd: Path) -> list[tuple[str, str, int, int]]:
    """(tree, relative path, size, mtime) of every file under the cwd, the planner package and the SDK package."""
    return sorted(
        (str(root), str(path.relative_to(root)), stat.st_size, stat.st_mtime_ns)
        for root in (cwd, _PACKAGE_ROOT, _SDK_ROOT)
        for path in root.rglob("*")
        if path.is_file()
        and not _IGNORED_DIRS.intersection(path.parts)
        and ".coverage" not in path.name
        and (stat := path.stat())
    )


def _recorded_actions(recordings: dict[str, Recording]) -> set[str]:
    return {action for recording in recordings.values() for actions in recording.sent.values() for action in actions}


def _senders(recordings: dict[str, Recording], action: str) -> str:
    methods = sorted(
        f"{client_name}.{method}"
        for client_name, recording in recordings.items()
        for method, actions in recording.sent.items()
        if action in actions
    )
    return ", ".join(methods) or "no recorded method"


def test_t0_discovery_the_run_writes_no_files(run: Run) -> None:
    """The recording run's cwd, the planner package and the SDK package are unchanged afterwards."""
    assert run.files_after == run.files_before


def test_t0_discovery_the_simulator_refuses_no_recorded_call(run: Run) -> None:
    refused = {
        f"{client_name}.{method}": reason
        for client_name, recording in run.recordings.items()
        for method, reason in recording.simulator_refusals.items()
    }
    unsupported = {
        f"{client_name}.{method}": reason
        for client_name, recording in run.recordings.items()
        for method, reason in recording.offline_unsupported.items()
        if method not in OFFLINE_UNSUPPORTED_METHODS
    }
    raising = {method for recording in run.recordings.values() for method in recording.offline_unsupported}
    stale = sorted(set(OFFLINE_UNSUPPORTED_METHODS) - raising)
    assert not refused, f"strict simulator refusals: {refused}"
    assert not unsupported, f"methods raising OfflineNotSupportedError; fix the simulator or list them: {unsupported}"
    assert not stale, f"OFFLINE_UNSUPPORTED_METHODS entries that no longer raise; remove them: {stale}"


def test_t0_discovery_recorded_and_static_actions_are_handled_or_exempt(run: Run) -> None:
    seen = _recorded_actions(run.recordings) | client_command_actions()
    known = set(_ACTION_REQUEST_MODELS) | set(_UNTYPED_REQUESTS) | set(EXEMPT_ACTIONS)
    unhandled = {action: _senders(run.recordings, action) for action in sorted(seen - known)}
    stale = sorted(known - seen)
    assert not unhandled, f"actions sent but neither handled nor exempt: {unhandled}"
    assert not stale, f"handled or exempt actions nothing sends: {stale}"


def test_t0_discovery_every_recorded_action_is_found_by_ast_discovery(run: Run) -> None:
    missed = {
        action: _senders(run.recordings, action)
        for action in sorted(_recorded_actions(run.recordings) - client_command_actions())
    }
    assert not missed, f"AST discovery gaps: {missed}"


def test_t0_discovery_every_ast_action_is_recorded_or_exempt(run: Run) -> None:
    unrecorded = client_command_actions() - _recorded_actions(run.recordings) - set(UNRECORDED_ACTIONS)
    assert not unrecorded, f"actions no recorded call sends: {sorted(unrecorded)}"


def test_t0_discovery_every_silent_method_is_listed_with_a_reason(run: Run) -> None:
    problems: list[str] = []
    for client_name, recording in run.recordings.items():
        listed = SILENT_METHODS[client_name]
        unlisted = {name: outcome for name, outcome in recording.silent.items() if name not in listed}
        stale = sorted(set(listed) - set(recording.silent))
        if unlisted:
            problems.append(f"{client_name} methods that send nothing; list them in SILENT_METHODS: {unlisted}")
        if stale:
            problems.append(f"{client_name} SILENT_METHODS entries that now send a command; remove them: {stale}")
    assert not problems, "\n".join(problems)


def test_t0_discovery_no_method_fails_unexpectedly(run: Run) -> None:
    problems: list[str] = []
    for client_name, recording in run.recordings.items():
        for name, error in recording.raised.items():
            outcome = f"{type(error).__name__}: {error}"
            if name in SILENT_METHODS[client_name]:
                continue
            if name not in FAILING_METHODS:
                problems.append(f"{client_name}.{name} raised and is not in FAILING_METHODS: {outcome}")
            elif not isinstance(error, FAILING_METHODS[name][0]):
                expected = FAILING_METHODS[name][0].__name__
                problems.append(f"{client_name}.{name} should raise {expected} (FAILING_METHODS) but raised {outcome}")
    raising = {name for recording in run.recordings.values() for name in recording.raised}
    stale = sorted(set(FAILING_METHODS) - raising)
    if stale:
        problems.append(f"FAILING_METHODS entries that no longer raise; remove them: {stale}")
    assert not problems, "\n".join(problems)


def test_t0_discovery_every_ack_only_action_returned_an_empty_response(run: Run) -> None:
    assert run.simulated, "the recording run captured no simulated commands"
    sent = _recorded_actions(run.recordings)
    replies = {action: [c.result for c in run.simulated if c.action == action] for action in ACK_ONLY_ACTIONS}
    unrecorded = sorted(set(ACK_ONLY_ACTIONS) - sent)
    unreplied = sorted(
        action
        for action, results in replies.items()
        if action in sent and not results and action not in ACK_ONLY_UNCHECKABLE
    )
    returned_data = {action: results for action, results in replies.items() if any(results)}
    stale = sorted(action for action in ACK_ONLY_UNCHECKABLE if action not in sent or replies.get(action))
    assert not unrecorded, f"ACK_ONLY_ACTIONS entries no recorded call sends: {unrecorded}"
    assert not unreplied, f"ack-only actions sent but never answered; add to ACK_ONLY_UNCHECKABLE or fix: {unreplied}"
    assert not returned_data, f"ACK_ONLY_ACTIONS entries that returned data: {returned_data}"
    assert not stale, f"ACK_ONLY_UNCHECKABLE entries that are not sent or now answer; remove them: {stale}"


def test_t0_discovery_every_empty_response_is_ack_only_or_modeled(run: Run) -> None:
    assert run.simulated, "the recording run captured no simulated commands"
    empty = {command.action for command in run.simulated if not command.result}
    unaccounted = sorted(empty - set(ACK_ONLY_ACTIONS) - set(_ACTION_RESPONSE_MODELS))
    assert not unaccounted, f"actions answered with {{}} that are neither ack-only nor modeled: {unaccounted}"
