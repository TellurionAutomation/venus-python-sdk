"""Shared planner-test fixtures."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from hamilton_venus._internal._base_instrument_client import _InstrumentSyncClientBase

from planner_tests._isolation import isolate_run_log, isolate_shared_py32_runtime


@pytest.fixture(autouse=True)
def _skip_connect_time_channel_limit_query():
    """Stub the connect-time ``configuration.getConfiguration`` read."""
    with patch.object(_InstrumentSyncClientBase, "_load_instrument_config", new=AsyncMock()):
        yield


@pytest.fixture(autouse=True)
def _no_default_run_log(tmp_path, monkeypatch):
    isolate_run_log(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def _isolate_shared_py32_runtime(tmp_path, monkeypatch):
    isolate_shared_py32_runtime(monkeypatch, tmp_path)
