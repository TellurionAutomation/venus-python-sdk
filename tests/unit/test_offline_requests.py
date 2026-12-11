"""Coverage tests for the offline simulator's request and response contract maps."""

from __future__ import annotations

import ast

from tests.unit._offline_actions import (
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
)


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
