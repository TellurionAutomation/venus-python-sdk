"""Coverage tests for the offline simulator's request and response contract maps."""

from __future__ import annotations

from tests.unit._offline_actions import client_command_actions, response_parsed_actions
from venus_run_planner._offline_simulation._contracts import _ACTION_RESPONSE_MODELS, _UNMODELED_RESPONSES
from venus_run_planner._offline_simulation._requests import _ACTION_REQUEST_MODELS, _UNTYPED_REQUESTS


def test_t0_req_coverage_every_action_is_in_exactly_one_request_map() -> None:
    typed = set(_ACTION_REQUEST_MODELS)
    untyped = set(_UNTYPED_REQUESTS)
    actions = client_command_actions()

    assert not typed & untyped, f"in both maps: {sorted(typed & untyped)}"
    assert not actions - typed - untyped, f"unmapped actions: {sorted(actions - typed - untyped)}"
    assert not (typed | untyped) - actions, f"stale entries: {sorted((typed | untyped) - actions)}"


def test_t0_resp_coverage_every_response_parsed_action_has_a_model_or_exemption() -> None:
    parsed = response_parsed_actions()
    modeled = set(_ACTION_RESPONSE_MODELS)
    exempt = set(_UNMODELED_RESPONSES)

    assert not parsed - modeled - exempt, f"unmodeled responses: {sorted(parsed - modeled - exempt)}"
    assert not exempt & modeled, f"exempt but modeled: {sorted(exempt & modeled)}"
    assert not exempt - parsed, f"stale exemptions: {sorted(exempt - parsed)}"
