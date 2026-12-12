"""Coverage tests for the offline simulator's request and response contract maps."""

from __future__ import annotations

import ast

import pytest
from hamilton_venus import StarClient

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
