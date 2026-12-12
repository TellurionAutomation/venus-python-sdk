"""Coverage tests for the offline simulator's request and response contract maps."""

from __future__ import annotations

import ast
from typing import Any

import pytest
from hamilton_venus import StarClient
from hamilton_venus.models import (
    AutoloadLoadCarrierByIdParameters,
    AutoloadLoadCarrierByTrackParameters,
    ChannelDispenseOnTheFlyParameters,
    LabwareDefinitionParameters,
    LayoutAddSplitWellSiteParameters,
    LiquidClassDefinition,
    LiquidClassImportParameters,
    MagPipDispenseOnTheFlyParameters,
    ScanPositions,
    SplitWellSlotInput,
    TeachingDirection,
    TeachingMeasureXYParameters,
    TeachingMoveParameters,
    UpdateLiquidClassParameters,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from planner_tests._offline_actions import (
    _SOURCE_ROOT,
    client_command_actions,
    response_parsed_actions,
    unresolved_sends,
)
from venus_run_planner._offline_simulation._contracts import _ACTION_RESPONSE_MODELS, _UNMODELED_RESPONSES
from venus_run_planner._offline_simulation._requests import (
    _ACTION_REQUEST_MODELS,
    _UNTYPED_REQUESTS,
    CHANNEL_ACTION_PREFIXES,
    OfflineFidelityWarning,
    OfflineRequestError,
    _model_input,
    prepare_request,
    sent_value,
)
from venus_run_planner.offline import OfflineVenus


def _sdk_channel_prefixes() -> set[str]:
    prefixes: set[str] = set()
    channel_tree = ast.parse((_SOURCE_ROOT / "mixins" / "channel_commands.py").read_text(encoding="utf-8"))
    for node in ast.walk(channel_tree):
        if isinstance(node, ast.keyword) and node.arg == "action_prefix":
            assert isinstance(node.value, ast.Constant), "action_prefix is no longer a literal; update this test"
            prefixes.add(node.value.value)
    magpip_tree = ast.parse((_SOURCE_ROOT / "mixins" / "magpip_commands.py").read_text(encoding="utf-8"))
    for node in ast.walk(magpip_tree):
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "_MAGPIP_ACTION_PREFIX" for target in node.targets)
            and isinstance(node.value, ast.Constant)
        ):
            prefixes.add(node.value.value)
    return prefixes


def test_t0_channel_prefixes_match_the_sdk_registrations() -> None:
    assert set(CHANNEL_ACTION_PREFIXES) == _sdk_channel_prefixes()


def test_t0_no_send_site_has_an_action_discovery_cannot_resolve() -> None:
    assert not unresolved_sends()


def test_t0_req_coverage_no_action_is_in_both_request_maps() -> None:
    both = set(_ACTION_REQUEST_MODELS) & set(_UNTYPED_REQUESTS)
    assert not both, f"in both maps: {sorted(both)}"


def test_t0_req_coverage_every_action_is_in_a_request_map() -> None:
    mapped = set(_ACTION_REQUEST_MODELS) | set(_UNTYPED_REQUESTS)
    unmapped = client_command_actions() - mapped
    assert not unmapped, f"unmapped actions: {sorted(unmapped)}"


def test_t0_req_coverage_no_request_map_entry_is_stale() -> None:
    mapped = set(_ACTION_REQUEST_MODELS) | set(_UNTYPED_REQUESTS)
    stale = mapped - client_command_actions()
    assert not stale, f"stale entries: {sorted(stale)}"


def test_t0_resp_coverage_every_response_parsed_action_has_a_model_or_exemption() -> None:
    parsed = response_parsed_actions()
    unmodeled = parsed - set(_ACTION_RESPONSE_MODELS) - set(_UNMODELED_RESPONSES)
    assert not unmodeled, f"unmodeled responses: {sorted(unmodeled)}"


def test_t0_resp_coverage_no_action_is_both_modeled_and_exempt() -> None:
    both = set(_UNMODELED_RESPONSES) & set(_ACTION_RESPONSE_MODELS)
    assert not both, f"exempt but modeled: {sorted(both)}"


def test_t0_resp_coverage_no_exemption_is_stale() -> None:
    stale = set(_UNMODELED_RESPONSES) - response_parsed_actions()
    assert not stale, f"stale exemptions: {sorted(stale)}"


_JSON_SCALAR = st.none() | st.booleans() | st.integers(-(2**31), 2**31 - 1) | st.text(max_size=8)
_JSON_OBJECT = st.dictionaries(st.text(min_size=1, max_size=8), _JSON_SCALAR, max_size=3)
_SCAN_POSITIONS = st.none() | st.from_type(ScanPositions) | st.lists(st.integers(1, 99), min_size=1, max_size=5)
_EXCLUDED_POSITIONS = st.lists(st.text(max_size=4), max_size=3)


def _from_wire(model: type[BaseModel], **fields: st.SearchStrategy[Any]) -> st.SearchStrategy[BaseModel]:
    """Builds a model from strategies keyed by wire alias (the models reject their Python field names)."""
    return st.fixed_dictionaries(fields).map(model.model_validate)


def _strategy_overrides() -> dict[type[BaseModel], st.SearchStrategy[BaseModel]]:
    """Explicit strategies for the request models that ``st.from_type`` cannot build on its own."""
    return {
        # Hypothesis cannot resolve typing.Any (dict[str, Any] fields) or default_factory fields.
        LabwareDefinitionParameters: _from_wire(
            LabwareDefinitionParameters, labwareDefinition=st.text(), definition=_JSON_OBJECT
        ),
        LayoutAddSplitWellSiteParameters: _from_wire(
            LayoutAddSplitWellSiteParameters,
            splitLabwareName=st.text(),
            parentLabwareName=st.text(),
            parentWell=st.text(),
            definition=_JSON_OBJECT,
            slots=st.lists(st.builds(SplitWellSlotInput, well=st.text()), max_size=3),
        ),
        LiquidClassImportParameters: _from_wire(
            LiquidClassImportParameters, definitions=st.lists(_JSON_OBJECT, max_size=3)
        ),
        UpdateLiquidClassParameters: _from_wire(
            UpdateLiquidClassParameters, definition=st.builds(LiquidClassDefinition)
        ),
        ChannelDispenseOnTheFlyParameters: _from_wire(
            ChannelDispenseOnTheFlyParameters,
            channels=st.lists(st.integers(1, 16), min_size=1, max_size=4),
            labwareName=st.text(),
            volumes=st.floats(0, 1000),
            labwareSurfaceDistance=st.floats(0, 100),
            excludedPositions=_EXCLUDED_POSITIONS,
        ),
        MagPipDispenseOnTheFlyParameters: st.builds(
            MagPipDispenseOnTheFlyParameters, excluded_positions=_EXCLUDED_POSITIONS
        ),
        # Optional constrained floats trip hypothesis's constraint handling.
        TeachingMeasureXYParameters: _from_wire(
            TeachingMeasureXYParameters,
            safeHeight=st.floats(100, 334),
            minSearchZ=st.floats(100, 334),
            wellWidth=st.floats(2, 100),
            direction=st.from_type(TeachingDirection),
            stepDistance=st.floats(0.3, 2.4),
        ),
        TeachingMoveParameters: _from_wire(
            TeachingMoveParameters,
            x=st.floats(0, 500),
            y=st.floats(0, 500),
            z=st.floats(105, 245),
            zTraverse=st.floats(105, 245),
        ),
        # scanPositions is None, a ScanPositions, or a list of 1-based positions (the SDK sends a "1,2,3" string).
        AutoloadLoadCarrierByIdParameters: _from_wire(
            AutoloadLoadCarrierByIdParameters, carrierId=st.text(), scanPositions=_SCAN_POSITIONS
        ),
        AutoloadLoadCarrierByTrackParameters: _from_wire(
            AutoloadLoadCarrierByTrackParameters, trackId=st.integers(1, 54), scanPositions=_SCAN_POSITIONS
        ),
    }


_OVERRIDES = _strategy_overrides()

_MPH96_TIP_EJECT = "mph96.tipEject"
_ROUNDTRIP_ACTIONS = sorted(a for a, m in _ACTION_REQUEST_MODELS.items() if isinstance(m, type))
_EXPECTED_ROUNDTRIP_ACTION_COUNT = 136
_ROUNDTRIP_SETTINGS = settings(
    max_examples=15,
    deadline=None,
    derandomize=True,
    # parametrize runs the one @given body once per action, which hypothesis flags as differing executors.
    suppress_health_check=[HealthCheck.differing_executors],
)


def test_t0_req_roundtrip_the_action_filter_has_not_shrunk() -> None:
    assert len(_ROUNDTRIP_ACTIONS) == len(_ACTION_REQUEST_MODELS) == _EXPECTED_ROUNDTRIP_ACTION_COUNT
    assert _MPH96_TIP_EJECT in _ROUNDTRIP_ACTIONS


# Stale-override guard: strict xfail would not notice an override whose model no action uses any more.
def test_t0_req_roundtrip_no_strategy_override_is_stale() -> None:
    assert set(_OVERRIDES) <= set(_ACTION_REQUEST_MODELS.values())


def _request_strategy(action: str) -> st.SearchStrategy[Any]:
    model = _ACTION_REQUEST_MODELS[action]
    override = _OVERRIDES.get(model)
    return st.from_type(model) if override is None else override


@pytest.mark.parametrize("action", [a for a in _ROUNDTRIP_ACTIONS if a != _MPH96_TIP_EJECT])
@_ROUNDTRIP_SETTINGS
@given(data=st.data())
def test_t0_req_roundtrip_sdk_request_is_read_back_by_the_simulator(action: str, data: st.DataObject) -> None:
    request = data.draw(_request_strategy(action))
    payload = request.model_dump(by_alias=True, exclude_none=True)

    view = prepare_request(action, payload, strict=True)

    assert dict(view) == payload
    assert type(request).model_validate(_model_input(action, payload)) == request


# A strict xfail would pass on any OfflineRequestError; this pins the one known cause. Once the SDK bug is fixed it
# fails with "DID NOT RAISE", and mph96.tipEject should move back into the parametrized test above.
@_ROUNDTRIP_SETTINGS
@given(data=st.data())
def test_t0_req_roundtrip_known_bug_mph96_tip_eject_rejects_its_own_mph_pattern(data: st.DataObject) -> None:
    """SDK bug: mphPattern is dumped as the pattern int, but mph_selection also validates from that alias."""
    # mphSelection, when sent, is read first and hides the bug, so only requests with just mphPattern hit it.
    request = data.draw(
        _request_strategy(_MPH96_TIP_EJECT).filter(lambda r: r.mph_pattern is not None and r.mph_selection is None)
    )
    payload = request.model_dump(by_alias=True, exclude_none=True)

    with pytest.raises(OfflineRequestError, match=r"mphPattern\.list"):
        prepare_request(_MPH96_TIP_EJECT, payload, strict=True)


VALID_TIP_POOL = {"tipPool": "Tips"}


@pytest.mark.parametrize(
    ("action", "parameters"),
    [
        ("tipPool.getTipCounter", {"tipPool": 7}),
        ("tipPool.getTipCounter", {"tipPool": "Tips", "extra": 1}),
        ("unknown.action", {}),
    ],
    ids=["wrong-value-type", "extra-key", "unknown-action"],
)
def test_strict_mode_raises_on_a_request_that_does_not_match_its_model(
    action: str, parameters: dict[str, object]
) -> None:
    with pytest.raises(OfflineRequestError, match=action):
        prepare_request(action, parameters, strict=True)


@pytest.mark.parametrize(
    ("action", "parameters"),
    [
        ("tipPool.getTipCounter", {"tipPool": 7}),
        ("tipPool.getTipCounter", {"tipPool": "Tips", "extra": 1}),
        ("unknown.action", {"anything": 1}),
    ],
    ids=["wrong-value-type", "extra-key", "unknown-action"],
)
def test_non_strict_mode_warns_and_continues_with_the_raw_parameters(
    action: str, parameters: dict[str, object]
) -> None:
    with pytest.warns(OfflineFidelityWarning, match=action):
        prepared = prepare_request(action, parameters, strict=False)
    assert prepared == parameters


def test_view_raises_when_a_handler_reads_a_key_the_model_does_not_define() -> None:
    view = prepare_request("tipPool.getTipCounter", VALID_TIP_POOL, strict=False)
    assert view["tipPool"] == "Tips"
    assert "labwareName" not in view
    assert list(view) == ["tipPool"]
    with pytest.raises(OfflineRequestError, match="labwareName"):
        view["labwareName"]
    with pytest.raises(OfflineRequestError, match="labwareName"):
        view.get("labwareName")


def test_view_sent_reads_undefined_keys_without_raising() -> None:
    view = prepare_request("tipPool.getTipCounter", VALID_TIP_POOL, strict=True)
    assert sent_value(view, "tipPool") == "Tips"
    assert sent_value(view, "labwareName") is None
    assert sent_value(view, "labwareName", "x") == "x"
    assert sent_value({"a": 1}, "a") == 1


def test_labware_add_view_still_rejects_an_undefined_key_on_the_strict_path() -> None:
    view = prepare_request("labware.addTipSupport", {"carrier": "C", "site": "1"}, strict=True)
    with pytest.raises(OfflineRequestError, match="labwareName"):
        view["labwareName"]
    assert sent_value(view, "labwareName") is None


def test_scan_positions_with_a_non_ascii_digit_fails_validation() -> None:
    with pytest.raises(OfflineRequestError, match="loadCarrierById"):
        prepare_request("autoload.loadCarrierById", {"carrierId": "C", "scanPositions": "²"}, strict=True)


def test_untyped_actions_get_the_plain_dict_and_none_becomes_empty() -> None:
    assert prepare_request("WXS.tare", None, strict=True) == {}
    parameters = {"deviceId": "HHS1"}
    assert prepare_request("HHS.stopShaker", parameters, strict=True) is parameters


def test_scan_positions_sent_as_the_wire_string_validate() -> None:
    view = prepare_request("autoload.loadCarrierById", {"carrierId": "C", "scanPositions": "1,2,3"}, strict=True)
    assert view["scanPositions"] == "1,2,3"


def test_get_labware_params_from_id_returns_the_definition_of_the_named_labware() -> None:
    with OfflineVenus(strict=True), StarClient(auto_connect=False) as star:
        carrier = star.add_carrier(labware_definition="PlateCarrier", left_track=20, labware_id="Carrier")
        star.add_plate(
            labware_definition="Cos_384_Sq",
            carrier_id=carrier.return_parameters.labware_name,
            site="1",
            plate_id="Plate384",
        )
        definition = star.labware_get_params_from_id("Plate384").return_parameters.definition

    grid = definition["containerGrids"]["default"]
    assert (grid["rows"], grid["columns"]) == (16, 24)
