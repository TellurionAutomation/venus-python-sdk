"""VENUS maintenance of the STAR / Vantage themselves -- status and the daily / weekly procedures.

These commands talk straight to the VENUS WebAPI (``GET maintenance/procedures`` and the
RunExecutor ``load`` / ``start`` / ``run-state`` / ``unload-method`` calls). They need **no**
``StarClient`` / ``VantageClient`` session -- a session starts a VENUS method of its own, and
the maintenance methods can only run while VENUS is **idle** (no method loaded or running).
Use :class:`VenusMaintenanceClient` on its own::

    with VenusMaintenanceClient() as maintenance:
        procedures = maintenance.venus_maintenance_get_procedures()
        for p in procedures.return_parameters.procedures:
            print(p.procedure_name, p.status, p.due_date, p.last_run_date)

        # Blocks until the method ends. The maintenance methods show VENUS dialogs the user
        # must answer, so there is no timeout unless one is passed.
        maintenance.venus_maintenance_run_daily()

====================================  =====================================================
Python method                         VENUS
====================================  =====================================================
``venus_maintenance_get_procedures``  ``GET maintenance/procedures/<instrument>``
``venus_maintenance_run_daily``       the procedure named "Daily maintenance"
``venus_maintenance_run_weekly``      the procedure named "Weekly maintenance"
====================================  =====================================================

Procedures are found by **name**, not id: the ids differ per instrument (STAR: daily 0, weekly 1;
Vantage: daily 1, weekly 6) and both are served by ``ML_STAR``. After a run the procedure list is
read again: ``status`` (``VALID`` / ``EXPIRED`` / ``FAILED``) and ``lastRunDate`` say whether
VENUS recorded a pass.

The ``.hsl`` path of each procedure comes from VENUS itself (the ``path`` field), never from
a hard-coded location.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from collections.abc import Coroutine
from typing import Any, TypeVar

from hamilton_venus.config import SdkConfig, load_config
from hamilton_venus.exceptions import VenusError
from hamilton_venus.models import (
    CommandResponse,
    MaintenanceProceduresResponse,
    MaintenanceRunResponse,
    RunState,
)
from hamilton_venus.venus_client import VenusClient

logger = logging.getLogger(__name__)

_ResponseT = TypeVar("_ResponseT", bound=CommandResponse)
_T = TypeVar("_T")

DAILY = "daily"
WEEKLY = "weekly"
PASSED_STATUS = "VALID"
_RECHECK_TRIES = 6  # VENUS may take a moment to record the run after the method ends
_RECHECK_INTERVAL_S = 2.0

# VENUS can only start a maintenance method when nothing is loaded or running.
_IDLE_STATES = frozenset({RunState.NOT_INITIALIZED, RunState.TERMINATED})
_ACTIVE_STATES = frozenset({RunState.STARTING, RunState.RUNNING, RunState.PAUSING, RunState.PAUSED})
_WINDING_DOWN_STATES = frozenset({RunState.TERMINATING, RunState.ABORTING})
_FINISHED_STATES = frozenset({RunState.PROCESSED, RunState.ABORTED, RunState.TERMINATED})
_POLL_INTERVAL_S = 1.0
_LOAD_WAIT_S = 600.0  # VENUS analyses the method after the load call returns; start only works once done
_TERMINATE_WAIT_S = 60.0  # a PROCESSED run normally goes on to TERMINATED; don't wait forever if it stays
_START_GRACE_S = 60.0  # how long the run may stay "loaded, not started" after start was accepted
_ABORT_WAIT_S = 30.0

class MaintenanceError(VenusError):
    """Raised when a VENUS maintenance procedure cannot be listed or run (VENUS busy,
    procedure unknown, method failed to start). Subclasses :class:`VenusError`."""


def venus_maintenance_available() -> bool:
    """Always ``True``: only the VENUS WebAPI is needed (no vendor COM driver)."""
    return True


def _run_sync(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run *coro* to completion from synchronous code, even when called from a thread that
    already has a running event loop (the MCP server dispatches commands that way)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class VenusMaintenanceCommands:
    """Command group for VENUS maintenance (status, daily, weekly).

    ``instrument`` is the VENUS instrument name the maintenance endpoint is keyed by
    (``"ML_STAR"``).
    """

    _config: SdkConfig | None = None
    _instrument: str = "ML_STAR"

    # -- plumbing -----------------------------------------------------------

    def _venus(self) -> VenusClient:
        config = self._config if self._config is not None else load_config()
        return VenusClient(
            base_url=config.base_url,
            timeout=config.timeouts.http,
            max_retries=config.network.max_retries,
            retry_backoff=config.network.retry_backoff,
            command_timeout=config.timeouts.command,
            auth_provider=None,
            verify=config.tls.verify,
        )

    @staticmethod
    def _ok(model_type: type[_ResponseT], return_parameters: object) -> _ResponseT:
        return model_type.model_validate(
            {"returnStatus": "Success", "returnCode": 0, "returnParameters": return_parameters}
        )

    # -- commands -------------------------------------------------------------

    def venus_maintenance_get_procedures(self) -> MaintenanceProceduresResponse:
        """List the VENUS maintenance procedures with their status and need: name, severity,
        due date, last run date and status (``VALID`` / ``EXPIRED`` / ``FAILED``) for the daily
        and weekly maintenance. Needs no session and no running method. Reads VENUS live."""

        async def _fetch() -> list[dict[str, Any]]:
            async with self._venus() as venus:
                return await venus.get_maintenance_procedures(self._instrument)

        procedures = _run_sync(_fetch())
        return self._ok(MaintenanceProceduresResponse, {"procedures": procedures})

    def venus_maintenance_run_daily(
        self, wait: bool = True, timeout_s: float | None = None
    ) -> MaintenanceRunResponse:
        """Run the VENUS daily maintenance (loads and starts VENUS's own maintenance method).
        VENUS must be idle -- no method loaded or running -- and NO session may be open.
        With ``wait`` (default) this blocks until the method ends; it shows VENUS dialogs the
        user must answer, so ``timeout_s`` is unset (wait forever) unless given. A timeout
        aborts the maintenance. It waits for the run to reach TERMINATED, unloads the method, then
        reads the status from VENUS again: ``status`` is ``"pass"`` only if VENUS now reports
        ``VALID`` with a newer last run date, else ``"fail"``. Maintenance has no
        simulation: it always runs live on the real instrument.
        Moves hardware."""
        return self._run_procedure(DAILY, wait, timeout_s)

    def venus_maintenance_run_weekly(
        self, wait: bool = True, timeout_s: float | None = None
    ) -> MaintenanceRunResponse:
        """Run the VENUS weekly maintenance (loads and starts VENUS's own maintenance method).
        VENUS must be idle -- no method loaded or running -- and NO session may be open.
        With ``wait`` (default) this blocks until the method ends; it shows VENUS dialogs the
        user must answer, so ``timeout_s`` is unset (wait forever) unless given. A timeout
        aborts the maintenance. It waits for the run to reach TERMINATED, unloads the method, then
        reads the status from VENUS again: ``status`` is ``"pass"`` only if VENUS now reports
        ``VALID`` with a newer last run date, else ``"fail"``. Maintenance has no
        simulation: it always runs live on the real instrument.
        Moves hardware."""
        return self._run_procedure(WEEKLY, wait, timeout_s)

    # -- implementation -------------------------------------------------------

    def _run_procedure(self, kind: str, wait: bool, timeout_s: float | None) -> MaintenanceRunResponse:
        if timeout_s is not None and timeout_s <= 0:
            raise ValueError("timeout_s must be greater than 0 (or None to wait indefinitely)")
        return _run_sync(self._run_procedure_async(kind, wait, timeout_s))

    async def _run_procedure_async(
        self, kind: str, wait: bool, timeout_s: float | None
    ) -> MaintenanceRunResponse:
        async with self._venus() as venus:
            state = await venus.get_run_state()
            if state not in _IDLE_STATES:
                raise MaintenanceError(
                    f"VENUS is not idle (run state {state.name}). Daily / weekly maintenance cannot run "
                    "with an active session: close the session (and any method) first."
                )
            original_simulation = await self._current_simulation(venus)
            procedures, live = await self._lookup(venus, original_simulation)
            proc = self._find_procedure(procedures, kind)
            if proc is None or not proc.get("path"):
                raise MaintenanceError(f"VENUS reports no {kind} maintenance procedure")
            name = str(proc.get("procedureName") or f"{kind} maintenance")
            path = str(proc["path"])
            before = proc if live else None  # a status read in simulation is not the real one
            logger.info("Maintenance: loading %s (%s)", name, path)

            # VENUS runs maintenance for real: switch its system-wide simulation off first.
            await venus.set_simulation(False, api_version=3)

            loaded = False
            finished = False
            completed = False
            after: dict[str, Any] | None = None
            started_only = False
            try:
                await venus.load_method(path)
                loaded = True
                await self._wait_until_loaded(venus)
                if before is None:  # the instrument is connected once the method is loaded
                    before = await self._read_live(venus, kind)
                await venus.start_method()
                if not wait:
                    # Left running on purpose; no result yet. The caller polls the VENUS run state.
                    started_only = True
                    return self._run_response(name, False, proc, before)
                final_state, completed = await self._wait_until_done(venus, timeout_s)
                finished = True
                logger.info("Maintenance: %s -> %s (completed=%s)", name, final_state.name, completed)
                if completed:  # live status, while VENUS is still connected to the instrument
                    after = await self._recheck(venus, kind, before)
            finally:
                if not started_only:
                    if loaded:
                        await self._cleanup(venus, finished)
                    if completed and after is None:
                        after = await self._recheck(venus, kind, before)
                    await self._restore_simulation(venus, original_simulation)

            passed, verdict = self._verdict(before, after, completed)
            logger.info("Maintenance: %s: %s", name, verdict)
            return self._run_response(name, completed, proc, before, after, passed)

    # VENUS only answers the maintenance status while it is connected to the instrument or in
    # simulation ("There is no connection to the instrument" otherwise), and a status read in
    # simulation is not the real one. So the statuses reported are always read LIVE, with the
    # method loaded (the instrument is connected). Only the .hsl path, which is the same either way,
    # is looked up in simulation when nothing else can answer.

    @staticmethod
    async def _current_simulation(venus: VenusClient) -> bool | None:
        try:
            return await venus.get_simulation()
        except Exception:
            logger.warning("Maintenance: could not read VENUS's simulation setting", exc_info=True)
            return None

    @staticmethod
    async def _restore_simulation(venus: VenusClient, original: bool | None) -> None:
        if original is None:
            return
        try:
            await venus.set_simulation(original, api_version=3)
        except Exception:
            logger.warning("Maintenance: could not restore VENUS's simulation setting", exc_info=True)

    async def _lookup(
        self, venus: VenusClient, original_simulation: bool | None
    ) -> tuple[list[dict[str, Any]], bool]:
        """``(procedures, live)``. Read live when VENUS can; otherwise in simulation, which is good
        for the ``.hsl`` path only (``live`` False), and the setting is put back."""
        try:
            return await venus.get_maintenance_procedures(self._instrument), True
        except Exception:
            logger.info("Maintenance: live status not available now; taking the method path from simulation")
        await venus.set_simulation(True, api_version=3)
        try:
            return await venus.get_maintenance_procedures(self._instrument), False
        finally:
            await self._restore_simulation(venus, original_simulation)

    @staticmethod
    def _find_procedure(procedures: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
        """The procedure whose name contains *kind* ("Daily maintenance"). By name, not id: the
        STAR and the Vantage number them differently."""
        return next((p for p in procedures if kind in str(p.get("procedureName", "")).lower()), None)

    async def _read_live(self, venus: VenusClient, kind: str) -> dict[str, Any] | None:
        """The procedure as VENUS reports it now (live); ``None`` if VENUS cannot answer."""
        try:
            return self._find_procedure(await venus.get_maintenance_procedures(self._instrument), kind)
        except Exception:
            logger.warning("Maintenance: could not read the live status", exc_info=True)
            return None

    async def _recheck(
        self, venus: VenusClient, kind: str, before: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Read the procedure live after the run. VENUS can take a moment to record it, so wait
        for the last run date to change (a few tries); return the last reading either way."""
        latest: dict[str, Any] | None = None
        for attempt in range(_RECHECK_TRIES):
            found = await self._read_live(venus, kind)
            if found is None:
                return latest  # VENUS cannot answer (e.g. the instrument is disconnected)
            latest = found
            if before is None or latest.get("lastRunDate") != before.get("lastRunDate"):
                return latest
            if attempt < _RECHECK_TRIES - 1:
                await asyncio.sleep(_RECHECK_INTERVAL_S)
        return latest

    @staticmethod
    def _verdict(
        before: dict[str, Any] | None, after: dict[str, Any] | None, completed: bool
    ) -> tuple[bool, str]:
        """``(passed, text)``: passed only if the method ended, VENUS says ``VALID`` and it recorded
        a new run (the last run date changed; not judged when the earlier reading is unknown)."""
        if not completed:
            return False, "the maintenance did not complete (aborted or timed out)"
        if after is None:
            return False, "could not read the status from VENUS afterwards"  # reported as unknown
        status = str(after.get("status", ""))
        recorded = before is None or after.get("lastRunDate") != before.get("lastRunDate")
        if status == PASSED_STATUS and recorded:
            return True, f"VENUS reports {status}"
        if status == PASSED_STATUS:
            return False, "VENUS reports VALID but did not record a new run (last run date unchanged)"
        return False, f"VENUS reports {status or 'no status'}"

    @staticmethod
    def _label(venus_status: object) -> str:
        """VENUS's procedure status as ``pass`` / ``fail`` / ``expired``."""
        text = str(venus_status or "")
        return {"VALID": "pass", "FAILED": "fail", "EXPIRED": "expired"}.get(text.upper(), text.lower())

    @staticmethod
    def _run_response(
        name: str, completed: bool, static: dict[str, Any], before: dict[str, Any] | None,
        after: dict[str, Any] | None = None, passed: bool | None = None,
    ) -> MaintenanceRunResponse:
        """The result: ``status`` is ``pass`` / ``fail`` once the run was waited for, ``unknown`` if
        VENUS's status could not be read afterwards, ``""`` when it was only started. Dates are
        VENUS's own live readings (empty when VENUS could not be read)."""
        now = after or before or {}
        if passed is None:
            status = ""
        elif completed and after is None:
            status = "unknown"
        else:
            status = "pass" if passed else "fail"
        return VenusMaintenanceCommands._ok(
            MaintenanceRunResponse,
            {
                "procedureName": name,
                "completed": completed,
                "status": status,
                "severityLevel": now.get("severityLevel") or static.get("severityLevel", ""),
                "lastRunDate": now.get("lastRunDate", ""),
                "dueDate": now.get("dueDate", ""),
                "previousStatus": VenusMaintenanceCommands._label(before.get("status")) if before else "unknown",
                "previousRunDate": before.get("lastRunDate", "") if before else "",
            },
        )

    @staticmethod
    async def _wait_until_loaded(venus: VenusClient) -> None:
        """The load call returns at once; VENUS then analyses the method (this takes a while) and
        reports INITIALIZED when it can be started. Starting earlier fails with HTTP 400."""
        began = time.monotonic()
        while True:
            state = await venus.get_run_state()
            if state == RunState.INITIALIZED or state in _ACTIVE_STATES or state in _FINISHED_STATES - _IDLE_STATES:
                return
            if time.monotonic() - began > _LOAD_WAIT_S:
                raise MaintenanceError(
                    f"The maintenance method did not finish loading within {_LOAD_WAIT_S:.0f} s "
                    f"(run state {state.name})"
                )
            await asyncio.sleep(_POLL_INTERVAL_S)

    @staticmethod
    async def _wait_until_done(venus: VenusClient, timeout_s: float | None) -> tuple[RunState, bool]:
        """Poll until the method ends. Returns ``(final_state, completed)``: completed is False for an
        abort (by the user in VENUS or by *timeout_s*), True when the method ran to its end."""
        began = time.monotonic()
        started = False
        aborting = False
        processed_since: float | None = None
        while True:
            state = await venus.get_run_state()
            logger.debug("Maintenance: run state %s", state.name)
            if state == RunState.ABORTED:
                return state, False
            if state == RunState.TERMINATED:
                return state, not aborting
            if state == RunState.PROCESSED:
                # The method ran to its end; VENUS goes on to TERMINATED. Wait for that (the method
                # is only unloaded once it is), but not forever if it stays PROCESSED.
                processed_since = processed_since if processed_since is not None else time.monotonic()
                if time.monotonic() - processed_since > _TERMINATE_WAIT_S:
                    return state, not aborting
            elif state in _ACTIVE_STATES or state in _WINDING_DOWN_STATES:
                started = True  # TERMINATING / ABORTING: still going, wait for TERMINATED / ABORTED
                aborting = aborting or state == RunState.ABORTING
            elif started:  # back to NOT_INITIALIZED / INITIALIZED after running (TERMINATED was between two polls)
                return state, not aborting
            elif time.monotonic() - began > _START_GRACE_S:
                raise MaintenanceError(f"The maintenance method did not start (run state stayed {state.name})")
            if timeout_s is not None and time.monotonic() - began > timeout_s:
                await venus.abort_method()
                return await VenusMaintenanceCommands._await_finished(venus), False
            await asyncio.sleep(_POLL_INTERVAL_S)

    @staticmethod
    async def _await_finished(venus: VenusClient) -> RunState:
        deadline = time.monotonic() + _ABORT_WAIT_S
        state = await venus.get_run_state()
        while state not in _FINISHED_STATES and time.monotonic() < deadline:
            await asyncio.sleep(_POLL_INTERVAL_S)
            state = await venus.get_run_state()
        return state

    @staticmethod
    async def _cleanup(venus: VenusClient, finished: bool) -> None:
        """Leave VENUS idle again: abort a method still running (error / cancel), then unload."""
        try:
            if not finished:
                state = await venus.get_run_state()
                if state in _ACTIVE_STATES:
                    await venus.abort_method()
                    await VenusMaintenanceCommands._await_finished(venus)
            await venus.unload_method()
        except Exception:
            logger.exception("Maintenance: could not leave VENUS idle (abort/unload failed)")


class VenusMaintenanceClient(VenusMaintenanceCommands):
    """Standalone client for VENUS maintenance -- no ``StarClient`` / ``VantageClient`` needed.

    A live client: there is no simulation. Status and the daily / weekly runs all talk to the real
    VENUS (maintenance runs VENUS's own method on the real instrument). ``config`` defaults to
    :func:`~hamilton_venus.load_config` (``HAMILTON_VENUS_BASE_URL``, ``hamilton_venus.toml``).
    """

    def __init__(self, *, config: SdkConfig | None = None, instrument: str = "ML_STAR") -> None:
        self._config = config
        self._instrument = instrument

    def close(self) -> None:
        """Nothing to release (each command opens and closes its own connection)."""

    def __enter__(self) -> VenusMaintenanceClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


__all__ = [
    "DAILY",
    "WEEKLY",
    "MaintenanceError",
    "VenusMaintenanceClient",
    "VenusMaintenanceCommands",
    "venus_maintenance_available",
]
