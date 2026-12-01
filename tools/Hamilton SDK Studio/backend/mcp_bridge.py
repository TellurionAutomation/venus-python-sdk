"""The one place SDK Studio talks to the MCP spoke.

Everything the UI does to the instrument -- connect, run a card, stop, resume, list the SDK's
commands -- goes through a spoke's tools via orchestrator_client, so Studio, the AI Assistant
and scripts all share the same session, command journal and hold-on-error behavior.

By default Studio starts (or reuses) a spoke on 127.0.0.1; a hub or remote spoke URL can be
set instead. The calls are blocking: the routes run them in worker threads.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from orchestrator_client import local_spoke, orchestrator_session as osess

from backend import capabilities as caps

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
DEFAULT_CALL_TIMEOUT_S = 60.0
SESSION_FREE_CALL_TIMEOUT_S = 24 * 3600.0  # VENUS maintenance waits on dialogs a person answers


class BridgeError(RuntimeError):
    """A spoke call failed; the message is safe to show the user."""


class TokenRequired(BridgeError):
    """The server needs a bearer token (none was sent, or it was refused): the page asks for one."""

    def __init__(self, url: str, rejected: bool, message: str) -> None:
        super().__init__(message)
        self.url = url
        self.rejected = rejected


def _as_bridge_error(exc: Exception, url: str) -> BridgeError:
    """A BridgeError for a failed call; a 401 from the server becomes TokenRequired."""
    text = str(exc)
    if "refused the call" in text:
        return TokenRequired(url, "rejected" in text, text)
    return BridgeError(text)


class SpokeBridge:
    def __init__(self, *, spoke_port: int = local_spoke.DEFAULT_PORT, url: str | None = None, spoke_id: str | None = None):
        self._spoke_port = spoke_port
        self._remote_url = url
        self.spoke_id = spoke_id
        self.token: str | None = None
        self.kind = "local" if url is None else ("hub" if spoke_id else "spoke")
        self.target_name = ""
        self.attached = False  # joined a session someone else started: leaving must not end it
        self.resolved = url is not None  # False until a target was chosen (the first connect chooses one)
        self.connection_id: str | None = None
        self.simulate: bool | None = None
        self.instrument_type: str | None = None
        self.instrument_connected = False
        self.capabilities: dict[str, Any] | None = None
        self.serial_number: str | None = None
        self.deckwatch: dict[str, Any] | None = None  # the spoke's DeckWatch status; None until probed
        self._lock = threading.Lock()

    # -- spoke ---------------------------------------------------------------------------------

    @property
    def url(self) -> str:
        return self._remote_url or local_spoke.local_url(self._spoke_port)

    @property
    def is_local(self) -> bool:
        return self._remote_url is None

    @property
    def host(self) -> str:
        """The computer the spoke runs on: where VENUS's own APIs (deck viewer, run state, cameras) are asked."""
        return urlparse(self.url).hostname or "localhost"

    @property
    def is_remote(self) -> bool:
        """The spoke is on another computer than Studio, so nothing may be assumed to be on this PC."""
        return self.host.lower() not in _LOCAL_HOSTS

    # -- DeckWatch (cameras) -------------------------------------------------------------------

    def refresh_deckwatch(self) -> dict[str, Any]:
        """Ask the spoke whether DeckWatch is set up on its PC. Never raises: a spoke that cannot be reached
        reads as not configured.

        A spoke from before the camera tools existed ("Unknown tool") is asked through its DeckWatch SDK commands
        instead, which need the open session: the camera list and setup work, but it cannot send pictures, so the
        status says "outdated"."""
        none = {"configured": False, "enabled": False, "cameras": []}
        try:
            status = self._tool("deckwatch_status", timeout_s=20.0)
            self.deckwatch = status if isinstance(status, dict) else none
        except Exception as exc:  # noqa: BLE001 - the DeckWatch button simply stays hidden
            self.deckwatch = self._deckwatch_from_sdk_commands() if "Unknown tool" in str(exc) else none
        return self.deckwatch

    def _deckwatch_from_sdk_commands(self) -> dict[str, Any]:
        none = {"configured": False, "enabled": False, "cameras": []}
        if self.connection_id is None:
            return none
        try:
            response = self.run_command("deckwatch_get_cameras", {}, recovery=True)
        except Exception:  # noqa: BLE001 - DeckWatch not set up there (or an older SDK): no button
            return none
        found = caps.return_parameters(response) or {}
        selected = set(found.get("selectedCameraIds") or [])
        cameras = [
            {"id": c.get("id"), "name": c.get("name"), "connectionState": c.get("connectionState"), "selected": c.get("id") in selected}
            for c in found.get("cameras") or [] if isinstance(c, dict)
        ]
        return {"enabled": bool(cameras), "cameras": cameras, "configured": bool(cameras), "outdated": True}

    def deckwatch_snapshot(self, camera_id: str) -> dict[str, Any]:
        """The latest still of one camera, fetched on the spoke's PC: {"contentType", "imageBase64"}."""
        return self._tool("deckwatch_snapshot", {"camera_id": camera_id}, timeout_s=20.0)

    def set_target(self, kind: str, url: str | None = None, spoke_id: str | None = None, token: str | None = None, name: str = "") -> None:
        """Point the bridge at the local MCP (kind "local"), a direct MCP ("spoke") or a hub and one of its spokes ("hub").
        Refused while a session is open: the session belongs to the server it was started on."""
        if self.connection_id is not None:
            raise BridgeError("Disconnect before connecting to a different MCP.")
        self.kind = kind
        self._remote_url = None if kind == "local" else url
        self.spoke_id = spoke_id if kind == "hub" else None
        self.token = token
        self.target_name = name
        self.resolved = True
        osess.set_auth_token(self.url, token)

    def attach(self, status: dict[str, Any]) -> None:
        """Join the session already running on the server (from its get_session_status) instead of starting one."""
        if self.is_local:
            raise BridgeError("A session on the local MCP is Studio's own: it always ends when Studio disconnects.")
        if not status.get("session_active"):
            raise BridgeError("No session is running on that server.")
        with self._lock:
            self.attached = True
            self.connection_id = status.get("connection_id")
            self.simulate = status.get("simulate")
            self.instrument_type = str(status.get("instrument_type") or "STAR")
            self.instrument_connected = bool(status.get("instrument_connected"))
            self.capabilities = self._read_capabilities() if self.instrument_connected else None
            self.serial_number = None if self.simulate or not self.instrument_connected else self._read_serial_number()

    def ensure_spoke(self) -> dict[str, Any]:
        """Start the local spoke if it is not running (a remote URL is assumed to be up)."""
        if not self.is_local:
            return {"running": True, "url": self.url}
        try:
            # The spoke embeds VENUS's COM trace in each session's run log only when told to at start-up.
            return local_spoke.start_local_spoke(self._spoke_port, token=self.token, env={"HAMILTON_MCP_COM_TRACE": "1"})
        except osess.OrchestratorCallError as exc:
            raise _as_bridge_error(exc, self.url) from exc

    def _tool(self, name: str, arguments: dict[str, Any] | None = None, *, timeout_s: float = DEFAULT_CALL_TIMEOUT_S) -> Any:
        try:
            return osess._dispatch(self.url, self.spoke_id, name, arguments or {}, timeout_s=timeout_s)  # noqa: SLF001
        except osess.OrchestratorCallError as exc:
            raise _as_bridge_error(exc, self.url) from exc

    # -- session -------------------------------------------------------------------------------

    def venus_run_state(self) -> Any:
        """VENUS's current run state, for the "is something already running?" gate: starting a
        session aborts whatever method VENUS is running, including someone else's."""
        return self._tool("get_venus_run_state")

    def status(self) -> dict[str, Any]:
        return self._tool("get_session_status")

    def start_session(
        self,
        *,
        simulate: bool,
        instrument_type: str | None = "STAR",
        deck_name: str | None = None,
        load_previous_deck: bool = False,
        hold_on_error: bool = True,
    ) -> dict[str, Any]:
        """Open a session on the spoke WITHOUT connecting the instrument. Commands that need the
        instrument fail until connect_instrument runs (from the Connect Instrument card or the
        Connect button); the user decides when."""
        with self._lock:
            self.ensure_spoke()
            arguments: dict[str, Any] = {
                "simulate": simulate,
                "deck_name": deck_name,
                "load_previous_deck": load_previous_deck,
                # Studio asked the user already: say "blank" outright so the spoke never prompts.
                "blank_deck": deck_name is None and not load_previous_deck,
            }
            # None: the spoke uses what its own VENUS is installed for (it refuses the other family), which is what a
            # remote spoke needs: this PC's install says nothing about the instrument over there.
            if instrument_type is not None:
                arguments["instrument_type"] = str(osess.InstrumentType(instrument_type))
            if hold_on_error:
                arguments["hold_on_error"] = True
            result = self._tool("start_session", arguments, timeout_s=200.0)
            self.connection_id = result.get("connection_id")
            self.simulate = simulate
            self.instrument_type = str(result.get("instrument_type") or instrument_type or "STAR")
            self.instrument_connected = False
            self.capabilities = None
            self.serial_number = None
            return result

    def connect_instrument(self, *, initialize: bool = True) -> dict[str, Any]:
        """Connect the instrument for the open session (optionally initializing it)."""
        if self.connection_id is None:
            raise BridgeError("Start a session first.")
        result = self._tool(
            "connect_instrument",
            {"initialize": initialize, "expected_connection_id": self.connection_id},
            timeout_s=300.0,
        )
        self.instrument_connected = bool(result.get("connected", True))
        if self.instrument_connected:
            self.capabilities = self._read_capabilities()
            self.serial_number = None if self.simulate else self._read_serial_number()
        return result

    def _read_serial_number(self) -> str | None:
        """The connected instrument's serial number (shown beside "Live"); None when it cannot be read."""
        try:
            response = self.run_command("instrument_get_serial_number", {}, recovery=True)
        except Exception:  # noqa: BLE001 - the pill just shows "Live"
            return None
        serial = (caps.return_parameters(response) or {}).get("serialNumber")
        return str(serial).strip() or None if serial else None

    def _read_capabilities(self) -> dict[str, Any] | None:
        """What this instrument has fitted (channels, heads, gripper), so the palette can hide the rest.
        None when it cannot be read; nothing is hidden then."""
        try:
            response = self.run_command("instrument_get_configuration", {}, recovery=True)
        except Exception:  # noqa: BLE001 - the palette just shows everything
            return None
        return caps.from_configuration(caps.return_parameters(response))

    def connect(self, *, connect_instrument: bool = True, initialize: bool = True, **session: Any) -> dict[str, Any]:
        """Start a session and, unless told not to, connect the instrument too."""
        result = self.start_session(**session)
        if connect_instrument:
            result = {**result, **self.connect_instrument(initialize=initialize)}
        return result

    def detach(self) -> None:
        """Let go of the session without ending it: it keeps running on the server for whoever started it."""
        if self.is_local:  # the local MCP's session is Studio's own: letting go of it would strand it
            self.disconnect()
            return
        with self._lock:
            self.attached = False
            self.connection_id = None
            self.simulate = None
            self.instrument_connected = False
            self.capabilities = None
            self.serial_number = None
            self.deckwatch = None

    def disconnect(self) -> None:
        with self._lock:
            if self.connection_id is None and self.simulate is None:
                return
            osess.finish(self.url, self.spoke_id, expected_connection_id=self.connection_id)
            self.attached = False
            self.connection_id = None
            self.simulate = None
            self.instrument_connected = False
            self.capabilities = None
            self.serial_number = None
            self.deckwatch = None

    # -- catalog -------------------------------------------------------------------------------

    def list_commands(self) -> list[dict[str, Any]]:
        return self._tool("list_sdk_commands")

    def describe_command(self, name: str) -> dict[str, Any]:
        return self._tool("describe_sdk_command", {"name": name})

    # -- commands ------------------------------------------------------------------------------

    def run_command(
        self,
        name: str,
        kwargs: dict[str, Any],
        *,
        recovery: bool = False,
        max_hold_s: float | None = None,
        on_held: Callable[[dict[str, Any]], None] | None = None,
        session_free: bool = False,
    ) -> Any:
        """One card. Raises BridgeError on a failed command; a held step (hold-on-error) is
        waited on until it is resumed or released. A session-free card (VENUS maintenance) needs
        no session -- the spoke is started if it is not running -- and may wait on VENUS dialogs
        a person answers, so it gets a call timeout of a day instead of ten minutes."""
        if session_free:
            self.ensure_spoke()
        try:
            return osess.run_command(
                self.url,
                self.spoke_id,
                name,
                kwargs,
                expected_connection_id=self.connection_id,
                recovery=recovery,
                max_hold_s=max_hold_s,
                on_held=on_held,
                call_timeout_s=SESSION_FREE_CALL_TIMEOUT_S if session_free else 600.0,
            )
        except osess.OrchestratorCallError as exc:
            raise _as_bridge_error(exc, self.url) from exc

    def venus_abort(self) -> Any:
        """Abort whatever VENUS is running (a session-free maintenance run has no session to stop)."""
        return self._tool("venus_abort")

    def stop(self) -> dict[str, Any]:
        return self._tool("stop_commands")

    def resume(self) -> dict[str, Any]:
        return self._tool("resume_commands", timeout_s=600.0)

    def resume_from(self, step: int) -> dict[str, Any]:
        return self._tool("resume_commands_from", {"step": step}, timeout_s=600.0)

    def import_script(self, name: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        """Store a script in the spoke's script store (validated there, then runnable with run_script)."""
        stem = "".join(c if c.isalnum() or c in " _-." else "_" for c in name.strip()).strip(" .") or "studio_flow"
        file_name = stem if stem.lower().endswith(".py") else f"{stem}.py"
        return self._tool("import_script", {"name": file_name, "content": content, "overwrite": overwrite})

    def spoke_state(self) -> dict[str, Any]:
        return self._tool("get_spoke_state", timeout_s=10.0)

    def resolve_operator_prompt(self, error_uuid: str, action: str | None, channel_actions: dict[str, int] | None = None) -> dict[str, Any]:
        """Answer the operator prompt a command is blocked on (one action for the whole error, or one recovery per channel)."""
        arguments: dict[str, Any] = {"error_uuid": error_uuid}
        if channel_actions:
            arguments["channel_actions"] = channel_actions
        else:
            arguments["action"] = action
        return self._tool("resolve_operator_prompt", arguments)

    def release_hold(self,message: str | None = None) -> dict[str, Any]:
        return self._tool("release_command_hold", {"message": message} if message else {})

    def hold_status(self) -> dict[str, Any]:
        return self._tool("get_command_hold")

    def journal(self, since_step: int = 0) -> list[dict[str, Any]]:
        return osess.journal(self.url, self.spoke_id, since_step=since_step)
