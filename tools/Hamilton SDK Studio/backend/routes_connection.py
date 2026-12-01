"""Where Studio connects: find the MCP servers that are up, choose one, and keep its token."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from orchestrator_client import local_spoke
from pydantic import BaseModel

from backend import instrument, service, target_resolver
from backend.connection_settings import normalize_mcp_url
from backend.mcp_bridge import BridgeError, TokenRequired

router = APIRouter()


class SettingsBody(BaseModel):
    mode: str | None = None
    spoke_url: str | None = None
    hub_url: str | None = None
    hub_spoke: str | None = None


class SearchBody(BaseModel):
    extra: str = ""  # an address the person typed: probed as an MCP server and as a hub


class UseBody(BaseModel):
    kind: str  # "local" | "spoke" | "hub"
    url: str | None = None
    spoke_id: str | None = None


class TokenBody(BaseModel):
    url: str
    token: str


class UrlBody(BaseModel):
    url: str


def apply_target(kind: str, url: str | None = None, spoke_id: str | None = None, name: str = "") -> None:
    """Point the bridge at a target, using the token kept for its URL."""
    bridge = service.bridge
    address = local_spoke.local_url(service.config.spoke_port) if kind == "local" else (url or "")
    bridge.set_target(kind, address, spoke_id, service.connections.token(address), name)
    instrument.use_spoke_type(None)  # the new target's instrument type is read when it is checked or connected


def apply_auto() -> dict[str, Any]:
    """Search (blocking), then use what the saved mode and the search choose. Returns the search result."""
    settings = service.connections.load()
    found = target_resolver.resolve(settings, local_spoke.local_url(service.config.spoke_port))
    chosen: target_resolver.Target = found["chosen"]
    apply_target(chosen.kind, chosen.url, chosen.spoke_id, chosen.name)
    return found


def describe() -> dict[str, Any]:
    bridge = service.bridge
    settings = service.connections.load()
    return {
        "settings": {"mode": settings.mode, "spoke_url": settings.spoke_url, "hub_url": settings.hub_url, "hub_spoke": settings.hub_spoke},
        "target": {"kind": bridge.kind, "url": bridge.url, "spoke_id": bridge.spoke_id, "name": bridge.target_name,
                   "resolved": bridge.resolved, "token_hint": service.connections.token_hint(bridge.url)},
    }


@router.get("/api/connection")
def connection() -> dict[str, Any]:
    return describe()


@router.post("/api/connection/search")
async def search(body: SearchBody | None = None) -> dict[str, Any]:
    """Look for MCP servers (blocking probes run off the event loop). Does not change the current target."""
    settings = service.connections.load()
    local_url = local_spoke.local_url(service.config.spoke_port)
    try:
        extra = normalize_mcp_url(body.extra) if body and body.extra else ""
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    found = await asyncio.to_thread(target_resolver.resolve, settings, local_url, extra)

    def row(t: target_resolver.Target) -> dict[str, Any]:
        return {**t.to_dict(), "token_hint": service.connections.token_hint(t.url)}

    return {"chosen": row(found["chosen"]), "spokes": [row(t) for t in found["spokes"]], "hubs": [row(t) for t in found["hubs"]],
            "local": row(found["local"]), **describe()}


@router.post("/api/connection/hub-discover")
async def hub_discover(body: UrlBody) -> dict[str, Any]:
    """Ask a hub to search the network for spokes (slow: it scans a subnet)."""
    try:
        url = normalize_mcp_url(body.url)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return {"spokes": await asyncio.to_thread(target_resolver.discover_hub_spokes, url)}


def _use_spoke_instrument(status: dict[str, Any]) -> dict[str, Any]:
    """Work with the instrument type of the server just checked (not this PC's) and return the effective one.
    A server that does not report it (older build) leaves this PC's type in use."""
    if not service.bridge.is_local:
        instrument.use_spoke_type(status.get("installed_instrument_type") or status.get("instrument_type"))
    return instrument.current()


@router.post("/api/connection/session")
async def target_session() -> dict[str, Any]:
    """The session already running on the chosen server (needs its token, so a missing one is a 401 the page answers)."""
    try:
        status = await asyncio.to_thread(service.bridge.status)
    except TokenRequired as exc:
        raise HTTPException(401, detail={"code": "token_required", "url": exc.url, "rejected": exc.rejected, "message": str(exc)}) from exc
    except BridgeError as exc:
        raise HTTPException(502, detail=str(exc)) from exc
    return {**status, "instrument": _use_spoke_instrument(status)}


@router.post("/api/attach")
async def attach() -> dict[str, Any]:
    """Join the session that is already running on the chosen server."""
    if service.runner.active:
        raise HTTPException(409, detail="A run is in progress.")
    try:
        status = await asyncio.to_thread(service.bridge.status)
        await asyncio.to_thread(service.bridge.attach, status)
        _use_spoke_instrument(status)
        await asyncio.to_thread(service.bridge.refresh_deckwatch)  # shows the DeckWatch button when the spoke has cameras
    except TokenRequired as exc:
        raise HTTPException(401, detail={"code": "token_required", "url": exc.url, "rejected": exc.rejected, "message": str(exc)}) from exc
    except BridgeError as exc:
        raise HTTPException(502, detail=str(exc)) from exc
    from backend.routes_run import _connection

    service.broadcaster.publish({"type": "connection", **_connection()})
    return _connection()


@router.put("/api/connection/settings")
def save_settings(body: SettingsBody) -> dict[str, Any]:
    try:
        service.connections.save(mode=body.mode, spoke_url=body.spoke_url, hub_url=body.hub_url, hub_spoke=body.hub_spoke)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return describe()


@router.post("/api/connection/use")
async def use(body: UseBody) -> dict[str, Any]:
    """Use this target for the next connect (refused while a session is open)."""
    if body.kind not in ("local", "spoke", "hub"):
        raise HTTPException(422, detail="kind must be local, spoke or hub.")
    try:
        url = normalize_mcp_url(body.url or "") if body.kind != "local" else None
        if body.kind != "local" and not url:
            raise ValueError("Enter the server's address.")
        if body.kind == "hub" and not body.spoke_id:
            raise ValueError("Choose which of the hub's spokes to use.")
        apply_target(body.kind, url, body.spoke_id)
        service.connections.save(**({"spoke_url": url} if body.kind == "spoke" else {"hub_url": url, "hub_spoke": body.spoke_id} if body.kind == "hub" else {}))
    except (ValueError, BridgeError) as exc:
        raise HTTPException(409 if isinstance(exc, BridgeError) else 422, detail=str(exc)) from exc
    return describe()


@router.put("/api/connection/token")
def save_token(body: TokenBody) -> dict[str, Any]:
    """Keep the token for a server (encrypted) and use it from now on; only a hint comes back."""
    try:
        url = normalize_mcp_url(body.url)
        service.connections.set_token(url, body.token)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    bridge = service.bridge
    if url == bridge.url:
        bridge.token = body.token.strip()
        from orchestrator_client import orchestrator_session

        orchestrator_session.set_auth_token(url, bridge.token)
    return describe()


@router.delete("/api/connection/token")
def forget_token(url: str) -> dict[str, Any]:
    try:
        address = normalize_mcp_url(url)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    service.connections.clear_token(address)
    if address == service.bridge.url:
        service.bridge.token = None
        from orchestrator_client import orchestrator_session

        orchestrator_session.set_auth_token(address, None)
    return describe()
