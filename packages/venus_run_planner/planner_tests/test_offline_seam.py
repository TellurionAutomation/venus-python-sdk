"""Tests for the offline seam: the real SDK client stack runs, only the network calls are replaced."""

from __future__ import annotations

import ast
import asyncio
import contextlib
import functools
import inspect
import logging
import os
import textwrap
import types
import unittest.mock
from pathlib import Path
from typing import Any

import pytest
from hamilton_venus import LiquidClassMismatchError, StarClient, VenusCommandFailedError, VenusError
from hamilton_venus._internal._async_instrument_client import _AsyncInstrumentClient
from hamilton_venus._internal._base_instrument_client import _InstrumentSyncClientBase
from hamilton_venus._internal._run_message_command_dispatcher import _RunMessageCommandDispatcher

from venus_run_planner import OfflineNotSupportedError, OfflineSeamError, OfflineVenus
from venus_run_planner._offline_simulation import _seam
from venus_run_planner._offline_simulation._seam import SEAM_TARGETS, OfflineSeam, SeamTarget, signature_shape

# Captured at import, before planner_tests/conftest.py stubs it for every test.
_REAL_LOAD_INSTRUMENT_CONFIG = _InstrumentSyncClientBase._load_instrument_config

TUBE_RACK = {"containerGrids": {"tubes": {"containerDefinition": {"totalDepth": 98.9}}}}
DEEP_TIP_TYPES = {
    "22": {
        "Tip Length": 50.4,
        "Stop Disk Immersion Depth": 8,
        "Max Liquid Volume": 50,
        "Liquid Device List": ["1mL Channels", "96 head"],
        "Tip View Name": "50ul Tip",
        "Tip Class": "tip",
    }
}
MAGPIP_CLASS = {
    "id": "MagPipWater",
    "isUserDefined": False,
    "appliesTo": {"pipettingDevice": "channels_magpip", "tipType": "300 uL", "liquid": "Water"},
}
HEAD_96_CLASS = {
    "id": "Head96Water",
    "isUserDefined": False,
    "appliesTo": {"pipettingDevice": "head_96", "tipType": "300 uL", "liquid": "Water"},
}
TIP_REACH_WARNING = (
    "Contamination risk: 50ul Tip reaches only 42.4 mm below the channel, but Tubes is 98.9 mm deep. "
    "At the fixed height of 5 mm the channel itself would be 51.5 mm inside the container, where it can touch "
    "the wall; with this tip, pipette at 46.5 mm or higher. No registered tip on this device is long enough; "
    "pipette higher (fixed height) instead."
)
RUN_LOG_VARIABLES = (
    "HAMILTON_VENUS_RUN_LOG_ENABLED",
    "HAMILTON_VENUS_RUN_LOG_DIR",
    "HAMILTON_VENUS_RUN_LOG_INCLUDE_COM_TRACE",
    "HAMILTON_VENUS_RUN_LOG_CONSOLE_CAPTURE",
)


@pytest.fixture
def real_instrument_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_InstrumentSyncClientBase, "_load_instrument_config", _REAL_LOAD_INSTRUMENT_CONFIG)


def _originals() -> dict[str, object]:
    return {target.name: _original(target) for target in SEAM_TARGETS}


def _retarget(target: SeamTarget, **changes: Any) -> SeamTarget:
    fields = {
        "module": target.module,
        "owner": target.owner,
        "attribute": target.attribute,
        "signature": target.signature,
        "replacement": target.replacement,
        "kind": target.kind,
    }
    return SeamTarget(**{**fields, **changes})
ASPIRATE = {
    "channels": [1],
    "positions": [{"labwareId": "Tubes", "wellId": "1"}],
    "volumes": 10.0,
}


def _tubes_on_deck(star: StarClient) -> None:
    star.add_tube_carrier("SMP_CAR_32", 10, labware_id="Tubes")


def _original(target: SeamTarget) -> object:
    owner, _ = _seam._resolve(target)
    return owner.__dict__[target.attribute]


def _actions(offline: OfflineVenus) -> list[str | None]:
    return [command["action"] for command in offline.commands]


def test_seam_signatures_match_the_installed_sdk() -> None:
    for target in SEAM_TARGETS:
        _, current = _seam._resolve(target)
        function = current.fget if isinstance(current, property) else current
        assert signature_shape(function) == target.signature, target.name


def test_seam_patches_only_inside_the_block_and_restores_after_an_error() -> None:
    originals = {target.name: _original(target) for target in SEAM_TARGETS}

    with pytest.raises(RuntimeError, match="boom"), OfflineVenus():
        assert _RunMessageCommandDispatcher._push_command is not originals[SEAM_TARGETS[0].name]
        raise RuntimeError("boom")

    assert {target.name: _original(target) for target in SEAM_TARGETS} == originals


def test_wrong_signature_raises_seam_error_and_patches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    originals = {target.name: _original(target) for target in SEAM_TARGETS}
    changed = SeamTarget(
        SEAM_TARGETS[0].module,
        SEAM_TARGETS[0].owner,
        SEAM_TARGETS[0].attribute,
        "(self, something_else)",
        SEAM_TARGETS[0].replacement,
    )
    monkeypatch.setattr(_seam, "SEAM_TARGETS", (*SEAM_TARGETS[1:], changed))

    with pytest.raises(OfflineSeamError) as caught, OfflineVenus():
        pass

    assert changed.name in str(caught.value)
    assert "(self, something_else)" in str(caught.value)
    assert "category" in str(caught.value)
    assert {target.name: _original(target) for target in SEAM_TARGETS} == originals


def test_missing_target_raises_seam_error_and_patches_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    originals = {target.name: _original(target) for target in SEAM_TARGETS}
    missing = SeamTarget(
        SEAM_TARGETS[0].module, SEAM_TARGETS[0].owner, "_no_such_method", "(self)", SEAM_TARGETS[0].replacement
    )
    monkeypatch.setattr(_seam, "SEAM_TARGETS", (*SEAM_TARGETS, missing))

    with pytest.raises(OfflineSeamError, match="_no_such_method"), OfflineVenus():
        pass

    assert {target.name: _original(target) for target in SEAM_TARGETS} == originals


def test_commands_record_what_reaches_push_command_in_order() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _tubes_on_deck(star)
        star.tip_pickup(channels=[1], tip_pool="Tips")
        star.aspirate(**ASPIRATE, liquid_class="Offline_Water_300uL_JetPart")

    actions = _actions(offline)
    assert actions.index("channels.1mL.tipPickup") < actions.index("liquidClass.pushLiquidClasses")
    assert actions.index("liquidClass.pushLiquidClasses") < actions.index("channels.1mL.aspirate")
    assert actions[-1] == "channels.1mL.aspirate"


def test_injected_failure_raises_through_the_real_dispatcher() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        offline.inject_failure("channels.1mL.tipPickup", message="No tips")
        with pytest.raises(VenusCommandFailedError, match="No tips"):
            star.tip_pickup(channels=[1], tip_pool="Tips")


@pytest.mark.parametrize("definition", [MAGPIP_CLASS, HEAD_96_CLASS], ids=["magpip", "head_96"])
def test_liquid_class_for_another_device_is_refused_before_sending(definition: dict[str, Any]) -> None:
    offline = OfflineVenus()
    offline.liquid_definitions[definition["id"]] = definition

    with offline, StarClient(auto_connect=False) as star:
        _tubes_on_deck(star)
        with pytest.raises(LiquidClassMismatchError):
            star.aspirate(**ASPIRATE, liquid_class=definition["id"])

    assert "channels.1mL.aspirate" not in _actions(offline)


def test_aspirate_is_preceded_by_a_liquid_class_push() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        _tubes_on_deck(star)
        star.tip_pickup(channels=[1], tip_pool="Tips")
        star.aspirate(**ASPIRATE, liquid_class="Offline_Water_300uL_JetPart")

    actions = _actions(offline)
    assert actions.index("liquidClass.pushLiquidClasses") < actions.index("channels.1mL.aspirate")
    push = next(c for c in offline.commands if c["action"] == "liquidClass.pushLiquidClasses")
    assert push["parameters"] == {"names": ["Offline_Water_300uL_JetPart"]}


def test_short_tip_in_a_deep_tube_warns_like_the_sdk() -> None:
    replies: dict[str, Any] = {
        "tipPool.getTipCounter": {"tipType": 22},
        "liquidClass.getTipTypes": {"tipTypes": DEEP_TIP_TYPES},
        "labware.getLabwareParamsFromID": {"definition": TUBE_RACK},
    }

    with OfflineVenus(replies), StarClient(auto_connect=False) as star:
        _tubes_on_deck(star)
        star.tip_pickup(channels=[1], tip_pool="Tips50")
        star.aspirate(**ASPIRATE, liquid_class="Offline_Water_300uL_JetPart")
        warnings = star.pop_command_warnings()

    assert warnings == [TIP_REACH_WARNING]


def _reachable_mocks(root: object) -> list[object]:
    """Find mocks reachable from *root*. Classes and modules are not entered, so a class-level patch such as
    the conftest ``_load_instrument_config`` stub is out of scope (tests that care restore the real method)."""
    seen: set[int] = set()
    found: list[object] = []
    stack = [root]
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, unittest.mock.NonCallableMock):
            found.append(item)
        elif isinstance(item, (type, types.ModuleType)):
            continue
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)
        elif isinstance(item, functools.partial):
            stack.extend([item.func, item.args, item.keywords])
        elif isinstance(item, property):
            stack.extend([item.fget, item.fset, item.fdel])
        elif isinstance(item, (types.MethodType, types.BuiltinMethodType)):
            stack.append(item.__self__)
            stack.append(getattr(item, "__func__", None))
        elif isinstance(item, types.FunctionType):
            stack.extend(cell.cell_contents for cell in item.__closure__ or () if _cell_filled(cell))
            stack.extend([item.__defaults__, item.__kwdefaults__])
        else:
            stack.extend(_attribute_values(item))
    return found


def _cell_filled(cell: types.CellType) -> bool:
    try:
        _ = cell.cell_contents
    except ValueError:
        return False
    return True


def _attribute_values(item: object) -> list[object]:
    values: list[object] = list(getattr(item, "__dict__", {}).values())
    for cls in type(item).__mro__:
        slots = cls.__dict__.get("__slots__", ())
        for name in (slots,) if isinstance(slots, str) else slots:
            if hasattr(item, name):
                values.append(getattr(item, name))
    return values


class _Slotted:
    __slots__ = ("held",)

    def __init__(self, held: object) -> None:
        self.held = held


class _Holder:
    def __init__(self, held: object) -> None:
        self.held = held

    def method(self) -> None:
        pass


def _closure_over(held: object) -> object:
    def inner() -> object:
        return held

    return inner


@pytest.mark.parametrize(
    "plant",
    [
        lambda mock: {"key": mock},
        lambda mock: [mock],
        lambda mock: _Holder(mock).method,
        lambda mock: _closure_over(mock),
        lambda mock: _Holder(mock),
        lambda mock: _Slotted(mock),
        lambda mock: functools.partial(print, mock),
        lambda mock: property(_closure_over(mock)),
    ],
    ids=["dict", "list", "bound_method_self", "closure", "instance_attribute", "slots", "partial", "property"],
)
def test_mock_walker_finds_planted_mocks(plant: Any) -> None:
    mock = unittest.mock.MagicMock()
    assert _reachable_mocks({"root": [plant(mock)]}) == [mock]
    assert _reachable_mocks({"root": [plant(object())]}) == []


def test_no_mock_objects_are_reachable_from_a_client_built_under_offline_venus(
    real_instrument_config: None,
) -> None:
    with OfflineVenus(), StarClient() as star:
        installed = [_seam._resolve(target)[0].__dict__[target.attribute] for target in SEAM_TARGETS]
        assert _reachable_mocks(star) == []
        assert _reachable_mocks(installed) == []
        assert isinstance(star._instrument, _AsyncInstrumentClient)


def test_default_auto_connect_reads_the_simulated_configuration_and_allows_optional_hardware(
    real_instrument_config: None,
) -> None:
    with OfflineVenus() as offline, StarClient() as star:
        assert star._feature_support == {"mph96": True, "mph384": True, "autoload": True, "gripper": True}
        star.get_status_mph96()
        star.autoload_get_carrier_sensor_status()

    actions = _actions(offline)
    assert "configuration.getConfiguration" in actions
    assert "mph96.getStatus" in actions
    assert any(action and action.startswith("autoload.") for action in actions)


def test_a_second_offline_venus_cannot_be_entered_while_one_is_active() -> None:
    originals = _originals()
    first, second = OfflineVenus(), OfflineVenus()

    with first:
        with pytest.raises(RuntimeError, match="already active"), second:
            pass
        assert _original(SEAM_TARGETS[0]) is not originals[SEAM_TARGETS[0].name]

    assert _originals() == originals
    with second:
        pass
    assert _originals() == originals


def test_the_same_offline_venus_cannot_be_reentered() -> None:
    originals = _originals()
    offline = OfflineVenus()

    with offline:
        with pytest.raises(RuntimeError, match="more than once"), offline:
            pass
        assert _original(SEAM_TARGETS[0]) is not originals[SEAM_TARGETS[0].name]

    assert _originals() == originals


def _fail_to_replace(offline: OfflineVenus) -> object:
    raise RuntimeError("cannot build replacement")


def test_a_failed_install_rolls_back_every_target_and_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    originals = _originals()
    environment = {name: os.environ.get(name) for name in RUN_LOG_VARIABLES}
    failing = _retarget(SEAM_TARGETS[-1], replacement=_fail_to_replace)
    monkeypatch.setattr(_seam, "SEAM_TARGETS", (*SEAM_TARGETS[:-1], failing))

    with pytest.raises(RuntimeError, match="cannot build replacement"), OfflineVenus():
        pass

    assert _originals() == originals
    assert {name: os.environ.get(name) for name in RUN_LOG_VARIABLES} == environment
    assert OfflineSeam._active is None


class _CannotRestore:
    def __setattr__(self, name: str, value: object) -> None:
        raise OSError("cannot restore")


def test_uninstall_restores_everything_then_reraises_the_first_error() -> None:
    originals = _originals()
    environment = {name: os.environ.get(name) for name in RUN_LOG_VARIABLES}
    offline = OfflineVenus()
    seam = offline._seam
    seam.install()
    seam._saved_attributes.append((_CannotRestore(), "x", 1))  # type: ignore[arg-type]

    with pytest.raises(OSError, match="cannot restore"):
        seam.uninstall()

    assert _originals() == originals
    assert {name: os.environ.get(name) for name in RUN_LOG_VARIABLES} == environment
    assert OfflineSeam._active is None
    assert seam._saved_attributes == []


def test_a_target_that_changed_from_async_to_sync_raises_seam_error(monkeypatch: pytest.MonkeyPatch) -> None:
    originals = _originals()
    changed = _retarget(SEAM_TARGETS[0], kind="sync")
    monkeypatch.setattr(_seam, "SEAM_TARGETS", (*SEAM_TARGETS[1:], changed))

    with pytest.raises(OfflineSeamError) as caught, OfflineVenus():
        pass

    assert changed.name in str(caught.value)
    assert "expected kind sync, found async" in str(caught.value)
    assert _originals() == originals


def test_a_target_that_changed_from_method_to_property_raises_seam_error(monkeypatch: pytest.MonkeyPatch) -> None:
    listener = next(target for target in SEAM_TARGETS if target.kind == "property")
    changed = _retarget(listener, kind="async")
    monkeypatch.setattr(_seam, "SEAM_TARGETS", (*(t for t in SEAM_TARGETS if t is not listener), changed))

    with pytest.raises(OfflineSeamError) as caught, OfflineVenus():
        pass

    assert changed.name in str(caught.value)
    assert "expected kind async, found property" in str(caught.value)


def test_signature_shape_marks_positional_only_parameters() -> None:
    def positional_only(a: int, b: int, /, c: int) -> None: ...

    def positional_only_last(a: int, /) -> None: ...

    assert signature_shape(positional_only) == "(a, b, /, c)"
    assert signature_shape(positional_only_last) == "(a, /)"
    assert signature_shape(lambda a, b, c: None) == "(a, b, c)"


def test_signal_commands_and_channel_waits_are_refused() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        dispatcher = star._instrument.venus._command_dispatcher  # type: ignore[union-attr]
        with pytest.raises(OfflineNotSupportedError, match="send_signal_command"):
            star._run(
                dispatcher.send_signal_command(
                    "Instrument", "status.connect", default_timeout=1.0, signal_channel="x"
                )
            )
        with pytest.raises(OfflineNotSupportedError, match="_wait_for_run_message_channel"):
            star._run(dispatcher._wait_for_run_message_channel("x", 1.0))

    assert len(offline.unsupported_calls) == 2


def test_unsupported_http_helpers_raise_instead_of_reaching_the_network() -> None:
    with OfflineVenus(), StarClient(auto_connect=False) as star:
        instrument = star._instrument
        assert instrument is not None
        with pytest.raises(OfflineNotSupportedError, match="get_camera_metadata"):
            star._run(instrument.venus.get_camera_metadata())


def test_unsupported_calls_are_recorded_even_when_the_caller_swallows_the_error() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        instrument = star._instrument
        assert instrument is not None
        with pytest.raises(OfflineNotSupportedError):
            star._run(instrument.venus.get_system_paths())
        with contextlib.suppress(Exception):
            star._run(instrument.venus.get_camera_metadata())
        with pytest.raises(OfflineNotSupportedError, match="HTTP"):
            star._run(instrument.venus._request("GET", "/anything"))

    assert offline.unsupported_calls == [
        "VenusClient.get_system_paths has no offline implementation",
        "VenusClient.get_camera_metadata has no offline implementation",
        "OfflineVenus cannot send HTTP requests to VENUS: GET /anything",
    ]


def test_get_file_asset_is_refused_instead_of_returning_empty_bytes() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        instrument = star._instrument
        assert instrument is not None
        with pytest.raises(OfflineNotSupportedError, match="get_file_asset"):
            star._run(instrument.venus.get_file_asset("layout.lay", asset_type="lay"))

    assert issubclass(OfflineNotSupportedError, VenusError)
    assert offline.unsupported_calls == ["VenusClient.get_file_asset has no offline implementation"]


def test_deck_import_reports_unreadable_positions_instead_of_crashing() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        star.deck_import("offline.lay")
        with pytest.raises(VenusError, match="could not be read"):
            star.get_deck_position("anything")

    assert any("get_file_asset" in call for call in offline.unsupported_calls)


def test_offline_stop_removes_the_trace_handler_and_cleans_method_files(tmp_path: Path) -> None:
    handlers_before = list(logging.getLogger("hamilton_venus.traces").handlers)
    leftover = tmp_path / "method.hsl"
    leftover.write_text("")

    with OfflineVenus(), StarClient(auto_connect=False, venus_trace_logging=True) as star:
        instrument = star._instrument
        assert isinstance(instrument, _AsyncInstrumentClient)
        instrument._method_file_manager._created_files.append(leftover)
        assert len(logging.getLogger("hamilton_venus.traces").handlers) == len(handlers_before) + 1

    assert logging.getLogger("hamilton_venus.traces").handlers == handlers_before
    assert not leftover.exists()


async def _unused_request(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("the dispatcher must not send a request")


def test_wait_for_response_raises_for_an_unknown_message_id() -> None:
    with OfflineVenus(), pytest.raises(OfflineSeamError, match="no-such-id"):
        dispatcher = _RunMessageCommandDispatcher(request=_unused_request)
        asyncio.run(dispatcher._wait_for_response("x", "no-such-id"))


def test_start_with_a_deck_name_loads_the_deck() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=False, deck_name="MyDeck"):
        pass

    load = next(command for command in offline.commands if command["action"] == "deck.loadDeck")
    assert load["parameters"] == {"deck": "MyDeck", "previous": False}


def test_run_log_is_off_by_default_and_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    before = {name: os.environ.get(name) for name in RUN_LOG_VARIABLES}

    with OfflineVenus() as offline, StarClient(auto_connect=False) as star:
        assert os.environ["HAMILTON_VENUS_RUN_LOG_ENABLED"] == "false"
        star.get_status()

    assert offline.commands
    assert not list(tmp_path.rglob("*SdkRunLog*"))
    assert not (tmp_path / "LogFiles").exists()
    assert {name: os.environ.get(name) for name in RUN_LOG_VARIABLES} == before


def test_run_log_dir_gets_a_log_linked_to_a_synthetic_run_guid_without_console_capture(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    before = {name: os.environ.get(name) for name in RUN_LOG_VARIABLES}

    with OfflineVenus(run_log_dir=log_dir), StarClient(auto_connect=False) as star:
        assert os.environ["HAMILTON_VENUS_RUN_LOG_CONSOLE_CAPTURE"] == "false"
        assert star._console_proxy is None
        star.get_status()

    logs = list(log_dir.rglob("*.json*"))
    assert logs
    assert any("offline-run" in path.read_text(encoding="utf-8") for path in logs)
    assert {name: os.environ.get(name) for name in RUN_LOG_VARIABLES} == before


def _real_start_commands() -> list[tuple[str, str, dict[str, Any]]]:
    """Return the (category, action, parameters) of each send_command in the real start, with deck_name="MyDeck"."""
    source_file = inspect.getsourcefile(_AsyncInstrumentClient.start)
    assert source_file is not None, "source of _AsyncInstrumentClient.start not found; update _real_start_commands"
    lines, first_line = inspect.getsourcelines(_AsyncInstrumentClient.start)
    start = ast.parse(textwrap.dedent("".join(lines)))
    ast.increment_lineno(start, first_line - 1)
    calls = sorted(
        (
            node
            for node in ast.walk(start)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "send_command"
        ),
        key=lambda node: node.lineno,
    )
    commands = []
    for call in calls:
        arguments = {}
        for keyword in call.keywords:
            expression = ast.unparse(keyword.value)
            try:
                arguments[keyword.arg] = eval(expression, {"deck_name": "MyDeck"})
            except Exception as error:
                pytest.fail(
                    f"send_command at {source_file}:{call.lineno} has an argument the drift test can't evaluate: "
                    f"{type(error).__name__}: {error} in `{expression}`; "
                    "if it needs a name, add it to the eval namespace in _real_start_commands"
                )
        for required in ("category", "action_name", "parameters"):
            assert required in arguments, (
                f"send_command at {source_file}:{call.lineno} has no `{required}` keyword; "
                "the drift test only understands keyword arguments to send_command"
            )
        commands.append((arguments["category"], arguments["action_name"], arguments["parameters"]))
    return commands


def test_offline_start_sends_the_commands_the_real_start_sends() -> None:
    with OfflineVenus() as offline, StarClient(auto_connect=True, deck_name="MyDeck"):
        pass

    sent = [
        (command["category"], command["action"], command["parameters"])
        for command in offline.commands
        if command["action"] in {"deck.loadDeck", "status.connect"}
    ]
    expected = _real_start_commands()
    assert [action for _, action, _ in expected] == ["deck.loadDeck", "status.connect"]
    assert sent == expected
