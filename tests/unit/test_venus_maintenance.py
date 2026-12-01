"""Unit tests for the session-free VENUS maintenance commands (status, daily, weekly)."""

from __future__ import annotations

import pytest

from hamilton_venus import MaintenanceError, VenusMaintenanceClient
from hamilton_venus import venus_maintenance as vm
from hamilton_venus.models import RunState
from hamilton_venus.standalone_devices import STANDALONE_DEVICES, find_standalone_device

PROCEDURES = [
    {
        "id": 0,
        "procedureName": "Daily maintenance",
        "severityLevel": "optional",
        "dueDate": "",
        "lastRunDate": "2002-04-24T16:25:00Z",
        "status": "VALID",
        "path": "C:\\VM\\Daily.hsl",
    },
    {
        "id": 1,
        "procedureName": "Weekly maintenance",
        "severityLevel": "optional",
        "dueDate": "",
        "lastRunDate": "2002-04-24T16:25:00Z",
        "status": "VALID",
        "path": "C:\\VM\\Weekly.hsl",
    },
]


class FakeVenus:
    """Stands in for VenusClient: run states are consumed in order (the last one repeats)."""

    def __init__(self, states, procedures=PROCEDURES, after=None):
        self.states = list(states)
        self.procedures = procedures
        self.simulation = True  # VENUS's system-wide simulation setting
        self.needs_connection = False  # status unreadable while simulation is off and nothing is connected
        self.connected = False  # the instrument is connected while a method is loaded
        self.after = after  # what VENUS reports once the method has run (the run is recorded)
        self.read_simulation: list[bool] = []  # the simulation setting at each status read
        self.calls: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def get_run_state(self):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return state

    async def get_maintenance_procedures(self, instrument="ML_STAR"):
        self.calls.append(f"procedures:{instrument}")
        self.read_simulation.append(self.simulation)
        if self.needs_connection and not self.simulation and not self.connected:
            raise RuntimeError("There is no connection to the instrument. Please check the cable and plugs.")
        if self.after is not None and "start" in self.calls:
            return self.after
        return self.procedures

    async def get_simulation(self):
        return self.simulation

    async def set_simulation(self, simulate, api_version=2):
        self.simulation = simulate
        self.calls.append(f"simulation:{simulate}:v{api_version}")

    async def load_method(self, path, *a, **k):
        self.connected = True
        self.calls.append(f"load:{path}")

    async def start_method(self):
        self.calls.append("start")

    async def abort_method(self):
        self.calls.append("abort")

    async def unload_method(self):
        self.connected = False
        self.calls.append("unload")


@pytest.fixture(autouse=True)
def _fast_polling(monkeypatch):
    monkeypatch.setattr(vm, "_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(vm, "_RECHECK_INTERVAL_S", 0.0)
    monkeypatch.setattr(vm, "_TERMINATE_WAIT_S", 0.0)


def _client_with(fake: FakeVenus) -> VenusMaintenanceClient:
    client = VenusMaintenanceClient()
    client._venus = lambda: fake  # type: ignore[method-assign]
    return client


def test_registered_as_session_free_client():
    spec = find_standalone_device("venus_maintenance_run_daily")
    assert spec is not None and spec.client_cls is VenusMaintenanceClient
    assert spec in STANDALONE_DEVICES
    assert spec.available()


def test_get_procedures_parses_status_and_need():
    fake = FakeVenus([RunState.NOT_INITIALIZED])
    result = _client_with(fake).venus_maintenance_get_procedures()
    daily, weekly = result.return_parameters.procedures
    assert (daily.id, daily.procedure_name, daily.status) == (0, "Daily maintenance", "VALID")
    assert weekly.path == "C:\\VM\\Weekly.hsl"
    assert weekly.last_run_date.startswith("2002")
    assert fake.calls == ["procedures:ML_STAR"]


def test_run_daily_loads_path_from_venus_waits_and_unloads():
    fake = FakeVenus(
        [RunState.NOT_INITIALIZED, RunState.INITIALIZED, RunState.RUNNING, RunState.RUNNING, RunState.PROCESSED]
    )
    result = _client_with(fake).venus_maintenance_run_daily()
    rp = result.return_parameters
    assert rp.completed
    assert fake.calls[:4] == ["procedures:ML_STAR", "simulation:False:v3", "load:C:\\VM\\Daily.hsl", "start"]
    assert fake.calls.index("procedures:ML_STAR", 4) < fake.calls.index("unload")  # status read live, before unloading


def _ran(status, last_run, kind=0):
    after = [dict(p) for p in PROCEDURES]
    after[kind] = {**after[kind], "status": status, "lastRunDate": last_run}
    return after


_RUN = [RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.TERMINATING, RunState.TERMINATED]


def test_waits_for_terminated_before_unloading_and_reading_the_status():
    # Seen live: the run went RUNNING -> TERMINATING and the result was taken right there, so it
    # said completed=false. TERMINATING is a transition: wait for TERMINATED, then unload.
    fake = FakeVenus(
        [RunState.NOT_INITIALIZED, RunState.INITIALIZED, RunState.RUNNING]
        + [RunState.TERMINATING] * 3
        + [RunState.TERMINATED],
        after=_ran("VALID", "2026-11-06T20:15:00Z"),
    )
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert fake.states == [RunState.TERMINATED]  # every TERMINATING was consumed before it finished
    assert rp.completed and rp.status == "pass"
    assert fake.calls.index("procedures:ML_STAR", 4) < fake.calls.index("unload")  # read before the method is unloaded


def test_processed_that_never_terminates_is_still_done():
    fake = FakeVenus(
        [RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.PROCESSED], after=_ran("VALID", "2026-11-06T20:15:00Z")
    )
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "pass"


def test_pass_is_read_back_from_venus():
    fake = FakeVenus(_RUN, after=_ran("VALID", "2026-11-06T10:00:00Z"))
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "pass"
    assert rp.procedure_name == "Daily maintenance" and rp.severity_level == "optional"
    assert rp.previous_status == "pass"
    assert rp.last_run_date == "2026-11-06T10:00:00Z" and rp.previous_run_date.startswith("2002")


def test_previous_status_is_pass_fail_or_expired():
    for venus_status, label in (("VALID", "pass"), ("FAILED", "fail"), ("EXPIRED", "expired")):
        before = [{**PROCEDURES[0], "status": venus_status}, PROCEDURES[1]]
        fake = FakeVenus(_RUN, procedures=before)
        assert _client_with(fake).venus_maintenance_run_daily().return_parameters.previous_status == label


def test_result_has_only_the_agreed_fields():
    rp = _client_with(FakeVenus(_RUN)).venus_maintenance_run_daily().return_parameters
    assert set(rp.model_dump(by_alias=True)) == {
        "procedureName",
        "completed",
        "status",
        "severityLevel",
        "lastRunDate",
        "dueDate",
        "previousStatus",
        "previousRunDate",
    }


def test_failed_status_means_not_passed_even_though_the_method_ended():
    fake = FakeVenus(_RUN, after=_ran("FAILED", "2026-11-06T10:00:00Z"))
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "fail"


def test_valid_without_a_new_run_date_is_not_a_pass():
    fake = FakeVenus(_RUN)  # VENUS never records the run: still the old date
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "fail"  # VALID but VENUS did not record a new run


def test_aborted_run_is_not_checked():
    fake = FakeVenus([RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.ABORTED])
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert not rp.completed and rp.status == "fail"
    assert fake.calls.count("procedures:ML_STAR") == 1  # only the one before the run


def test_vantage_ids_are_matched_by_name():
    vantage = [
        {
            "id": 1,
            "procedureName": "Daily maintenance",
            "severityLevel": "optional",
            "dueDate": "",
            "lastRunDate": "2026-09-24T17:03:00Z",
            "status": "EXPIRED",
            "path": "C:\\VM\\VOVDaily.hsl",
        },
        {
            "id": 6,
            "procedureName": "Weekly maintenance",
            "severityLevel": "optional",
            "dueDate": "",
            "lastRunDate": "1900-01-01T05:00:01Z",
            "status": "FAILED",
            "path": "C:\\VM\\VOVWeekly.hsl",
        },
    ]
    daily = FakeVenus(_RUN, procedures=vantage)
    assert _client_with(daily).venus_maintenance_run_daily().return_parameters.previous_status == "expired"
    assert "load:C:\\VM\\VOVDaily.hsl" in daily.calls
    weekly = FakeVenus(_RUN, procedures=vantage)
    rp = _client_with(weekly).venus_maintenance_run_weekly().return_parameters
    assert rp.procedure_name == "Weekly maintenance" and rp.previous_status == "fail"
    assert "load:C:\\VM\\VOVWeekly.hsl" in weekly.calls


def test_run_weekly_finds_the_weekly_procedure():
    fake = FakeVenus([RunState.TERMINATED, RunState.RUNNING, RunState.PROCESSED])
    result = _client_with(fake).venus_maintenance_run_weekly()
    assert result.return_parameters.procedure_name == "Weekly maintenance"
    assert "load:C:\\VM\\Weekly.hsl" in fake.calls


@pytest.mark.parametrize("state", [RunState.RUNNING, RunState.INITIALIZED, RunState.PAUSED])
def test_refuses_when_venus_not_idle(state):
    fake = FakeVenus([state])
    with pytest.raises(MaintenanceError, match="not idle"):
        _client_with(fake).venus_maintenance_run_daily()
    assert fake.calls == []  # nothing loaded, nothing aborted


def test_unknown_procedure_raises_before_loading():
    fake = FakeVenus([RunState.NOT_INITIALIZED], procedures=[PROCEDURES[0]])
    with pytest.raises(MaintenanceError, match="weekly maintenance"):
        _client_with(fake).venus_maintenance_run_weekly()
    assert not any(c.startswith("load") for c in fake.calls)


def test_aborted_by_user_is_reported_not_completed():
    fake = FakeVenus([RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.ABORTED])
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert not rp.completed and rp.status == "fail"
    assert "unload" in fake.calls and fake.simulation is True


def test_no_timeout_by_default_waits_through_long_run(monkeypatch):
    # Even if the clock jumps hours ahead (user answering dialogs), no timeout abort without timeout_s.
    clock = iter(range(0, 10_000_000, 3600))
    monkeypatch.setattr(vm.time, "monotonic", lambda: next(clock))
    fake = FakeVenus(
        [RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.RUNNING, RunState.RUNNING, RunState.PROCESSED]
    )
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed
    assert "abort" not in fake.calls


def test_explicit_timeout_aborts_and_unloads(monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(vm.time, "monotonic", lambda: next(clock))
    fake = FakeVenus([RunState.NOT_INITIALIZED, RunState.RUNNING, RunState.RUNNING, RunState.RUNNING, RunState.ABORTED])
    rp = _client_with(fake).venus_maintenance_run_daily(timeout_s=50).return_parameters
    assert not rp.completed and rp.status == "fail"
    assert fake.calls.index("abort") < fake.calls.index("unload")


def test_nonpositive_timeout_rejected():
    with pytest.raises(ValueError):
        _client_with(FakeVenus([RunState.NOT_INITIALIZED])).venus_maintenance_run_daily(timeout_s=0)


def test_wait_false_leaves_method_running():
    fake = FakeVenus([RunState.NOT_INITIALIZED, RunState.INITIALIZED])
    rp = _client_with(fake).venus_maintenance_run_daily(wait=False).return_parameters
    assert not rp.completed and rp.status == ""  # only started: no result yet
    assert fake.calls == ["procedures:ML_STAR", "simulation:False:v3", "load:C:\\VM\\Daily.hsl", "start"]


def test_error_during_start_aborts_and_unloads():
    fake = FakeVenus([RunState.NOT_INITIALIZED, RunState.INITIALIZED])

    async def boom():
        raise RuntimeError("start failed")

    fake.start_method = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        _client_with(fake).venus_maintenance_run_daily()
    assert "unload" in fake.calls and fake.simulation is True


def test_client_is_live_only_there_is_no_simulation():
    import inspect

    assert "simulate" not in inspect.signature(VenusMaintenanceClient.__init__).parameters
    with pytest.raises(TypeError):
        VenusMaintenanceClient(simulate=True)  # type: ignore[call-arg]
    for name in ("venus_maintenance_get_procedures", "venus_maintenance_run_daily", "venus_maintenance_run_weekly"):
        assert "simulate" not in inspect.signature(getattr(VenusMaintenanceClient, name)).parameters


def test_status_reads_venus_live():
    fake = FakeVenus([RunState.NOT_INITIALIZED])
    result = _client_with(fake).venus_maintenance_get_procedures()
    assert [p.procedure_name for p in result.return_parameters.procedures] == [
        "Daily maintenance",
        "Weekly maintenance",
    ]
    assert fake.calls == ["procedures:ML_STAR"]


def test_registry_entry_does_not_follow_session_simulate():
    # An MCP/Studio session-free call must not turn into a simulation just because no session is open.
    assert find_standalone_device("venus_maintenance_get_procedures").follows_session_simulate is False
    assert all(s.follows_session_simulate for s in STANDALONE_DEVICES if s.prefix != "venus_maintenance_")


def test_start_waits_for_the_method_analysis_after_load():
    # load returns at once; VENUS analyses the method (state stays NOT_INITIALIZED) and only then
    # accepts start (HTTP 400 before that).
    fake = FakeVenus([RunState.NOT_INITIALIZED] * 4 + [RunState.INITIALIZED, RunState.RUNNING, RunState.PROCESSED])

    async def start():
        assert fake.states[0] == RunState.RUNNING, "start was sent before the method finished loading"
        fake.calls.append("start")

    fake.start_method = start  # type: ignore[method-assign]
    assert _client_with(fake).venus_maintenance_run_daily().return_parameters.completed
    assert "start" in fake.calls


def test_load_that_never_finishes_raises_and_unloads(monkeypatch):
    clock = iter(range(0, 100_000, 100))
    monkeypatch.setattr(vm.time, "monotonic", lambda: next(clock))
    fake = FakeVenus([RunState.NOT_INITIALIZED])
    with pytest.raises(MaintenanceError, match="finish loading"):
        _client_with(fake).venus_maintenance_run_daily()
    assert "start" not in fake.calls and "unload" in fake.calls and fake.simulation is True


def test_back_to_idle_after_terminating_counts_as_completed():
    # Seen live: completed=false although the maintenance finished -- VENUS can go from TERMINATING
    # straight back to NOT_INITIALIZED between two polls, so TERMINATED is never seen.
    fake = FakeVenus(
        [
            RunState.NOT_INITIALIZED,
            RunState.INITIALIZED,
            RunState.RUNNING,
            RunState.TERMINATING,
            RunState.NOT_INITIALIZED,
        ],
        after=_ran("VALID", "2026-11-06T21:02:00Z"),
    )
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "pass"


def test_abort_seen_while_winding_down_is_not_completed():
    fake = FakeVenus(
        [RunState.NOT_INITIALIZED, RunState.INITIALIZED, RunState.RUNNING, RunState.ABORTING, RunState.NOT_INITIALIZED]
    )
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert not rp.completed and rp.status == "fail"


def test_statuses_are_read_live_never_in_simulation():
    # VENUS only answers the status with an instrument connection (or in simulation, which gives
    # different data). So with simulation off the before / after statuses are read live while the
    # method is loaded; only the .hsl path may come from simulation.
    fake = FakeVenus(_RUN, after=_ran("VALID", "2026-11-06T21:02:00Z"))
    fake.simulation = False
    fake.needs_connection = True
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "pass" and rp.last_run_date == "2026-11-06T21:02:00Z"
    assert rp.previous_status == "pass" and rp.previous_run_date.startswith("2002")
    # reads: [0] the live path lookup (no connection yet), [1] the same in simulation (path only),
    # then every status read is live
    assert fake.read_simulation[:2] == [False, True]
    assert fake.read_simulation[2:] and not any(fake.read_simulation[2:])
    assert fake.simulation is False  # the setting is put back


def test_simulation_setting_is_restored_after_the_run():
    fake = FakeVenus(_RUN)
    fake.simulation = True
    _client_with(fake).venus_maintenance_run_daily()
    assert fake.simulation is True
    assert fake.calls.index("simulation:False:v3") < fake.calls.index("load:C:\\VM\\Daily.hsl")


def test_unreadable_status_is_unknown_not_fail():
    fake = FakeVenus(_RUN)
    fake.simulation = False
    fake.needs_connection = True

    async def always_fails(instrument="ML_STAR"):
        if fake.calls and "start" in fake.calls:
            raise RuntimeError("HTTP 500")
        return fake.procedures

    fake.get_maintenance_procedures = always_fails  # type: ignore[method-assign]
    rp = _client_with(fake).venus_maintenance_run_daily().return_parameters
    assert rp.completed and rp.status == "unknown"
