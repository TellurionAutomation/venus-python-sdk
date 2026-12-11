"""T0-STRICT: strict mode refuses actions the offline simulator does not model."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from tests.unit._offline_actions import client_command_actions
from venus_run_planner import OfflineVenus
from venus_run_planner._offline_simulation._ack_only import ACK_ONLY_ACTIONS

FAMILIES = sorted({action.rpartition(".")[0] for action in client_command_actions()})


@pytest.fixture(autouse=True)
def _skip_request_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Request validation rejects an unregistered action before the dispatch this file is about.
    def skip_validation(action: str, parameters: Mapping[str, Any] | None, *, strict: bool) -> Mapping[str, Any]:
        return {}

    monkeypatch.setattr("venus_run_planner.offline.prepare_request", skip_validation)


@pytest.mark.parametrize("family", FAMILIES)
def test_t0_strict_an_unknown_operation_in_every_family_raises(family: str) -> None:
    action = f"{family}.doesNotExist"

    with pytest.raises(NotImplementedError, match=action):
        OfflineVenus(strict=True)._simulate({"category": None, "action": action, "parameters": {}})


def test_t0_strict_an_unknown_operation_returns_an_empty_response_when_not_strict() -> None:
    offline = OfflineVenus()

    assert offline._simulate({"category": None, "action": "autoload.doesNotExist", "parameters": {}}) == {}


def test_t0_strict_an_ack_only_action_returns_an_empty_response() -> None:
    offline = OfflineVenus(strict=True)

    assert offline._simulate({"category": None, "action": "autoload.moveTo", "parameters": {}}) == {}


def test_t0_strict_no_ack_only_entry_is_stale() -> None:
    assert set(ACK_ONLY_ACTIONS) <= client_command_actions()
