"""DeckWatch cameras of the connected spoke: status, stills, camera selection and clips.

Every call goes to the spoke Studio is connected to -- which may be on another computer -- through
its MCP tools, so the stills are fetched on the instrument's PC and handed over with the spoke's
bearer token. The page only ever talks to this backend.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from backend import capabilities, service
from backend.mcp_bridge import BridgeError, TokenRequired

router = APIRouter()


class SelectBody(BaseModel):
    # Camera ids or names; None drops this session's choice.
    cameras: list[str] | None = None
    # Also save the choice as the instrument PC's selection (used by every client on that PC).
    save: bool = False


class ExportBody(BaseModel):
    camera: str
    start_time: str
    end_time: str
    output_path: str


def _fail(exc: BridgeError) -> HTTPException:
    if isinstance(exc, TokenRequired):  # the page asks for the token, saves it, then retries
        return HTTPException(401, detail={"code": "token_required", "url": exc.url, "rejected": exc.rejected, "message": str(exc)})
    return HTTPException(502, detail=str(exc))


def _require_session() -> None:
    if service.bridge.connection_id is None:
        raise HTTPException(409, detail="Connect first: the camera commands need an open session.")


def _location() -> dict[str, Any]:
    bridge = service.bridge
    return {"host": bridge.host, "remote": bridge.is_remote}


def _returned(response: Any) -> dict[str, Any]:
    return capabilities.return_parameters(response) or {}


@router.get("/api/cameras")
async def cameras() -> dict[str, Any]:
    """Whether DeckWatch is set up on the spoke's PC and which cameras it has (asks the spoke again)."""
    try:
        status = await asyncio.to_thread(service.bridge.refresh_deckwatch)
    except BridgeError as exc:
        raise _fail(exc) from exc
    return {**status, **_location()}


@router.get("/api/cameras/{camera_id}/snapshot")
async def snapshot(camera_id: str) -> Response:
    """The camera's latest still, fetched on the spoke's PC."""
    try:
        reply = await asyncio.to_thread(service.bridge.deckwatch_snapshot, camera_id)
        image = base64.b64decode(reply["imageBase64"])
    except BridgeError as exc:
        raise _fail(exc) from exc
    except (KeyError, TypeError, binascii.Error) as exc:
        raise HTTPException(502, detail="The spoke returned no image for that camera.") from exc
    return Response(content=image, media_type=reply.get("contentType") or "image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/api/cameras/select")
async def select(body: SelectBody) -> dict[str, Any]:
    """Choose the active cameras for this session (and optionally on the instrument PC)."""
    _require_session()
    try:
        await asyncio.to_thread(
            service.bridge.run_command, "deckwatch_select_cameras", {"cameras": body.cameras, "save": body.save}, recovery=True
        )
        status = await asyncio.to_thread(service.bridge.refresh_deckwatch)
    except BridgeError as exc:
        raise _fail(exc) from exc
    return {**status, **_location()}


@router.get("/api/cameras/clips")
async def clips() -> dict[str, Any]:
    """This run's clips (VENUS's) and the clips the SDK exported for errors; paths are on the instrument PC."""
    _require_session()
    try:
        run_clips = await asyncio.to_thread(service.bridge.run_command, "deckwatch_get_run_clips", {}, recovery=True)
        error_clips = await asyncio.to_thread(service.bridge.run_command, "deckwatch_get_error_clips", {}, recovery=True)
    except BridgeError as exc:
        raise _fail(exc) from exc
    return {"run": _returned(run_clips), "errors": _returned(error_clips), **_location()}


@router.post("/api/cameras/export")
async def export(body: ExportBody) -> dict[str, Any]:
    """Export one camera's recording between two times to an MP4 on the instrument PC."""
    _require_session()
    try:
        response = await asyncio.to_thread(
            service.bridge.run_command,
            "deckwatch_export_clip",
            {"camera": body.camera, "start_time": body.start_time, "end_time": body.end_time, "output_path": body.output_path},
            recovery=True,
        )
    except BridgeError as exc:
        raise _fail(exc) from exc
    return {**_returned(response), **_location()}
