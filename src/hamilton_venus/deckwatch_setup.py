"""``hamilton-deckwatch`` -- choose which DeckWatch cameras belong to this instrument.

The VENUS WebAPI reports every camera of the recording software's site
(``GET /api/vector/v3/cameras/metadata``), cameras of other instruments
included. This tool saves the ones that matter for this PC's instrument as the
machine's camera selection (see :mod:`hamilton_venus._internal._deckwatch_selection`),
which the DeckWatch commands of every ``StarClient`` / ``VantageClient`` on this
PC then use whenever ``cameras`` is omitted.

``hamilton-deckwatch --configure`` opens a local page with a live view of each
camera and a checkbox; ``--list``, ``--select`` and ``--clear`` do the same
from the terminal. ``--live`` opens the live view alone and ``--status`` prints
whether DeckWatch is enabled and has cameras (JSON). Only the VENUS WebAPI is
used -- no VENUS method is loaded and no instrument session is started, so none
of this interrupts a running method.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import secrets
import threading
import time
import webbrowser
from collections.abc import Callable, Coroutine
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, TypeVar

from hamilton_venus._internal._deckwatch_live_view import CameraFeeds, LiveViewServer, open_window
from hamilton_venus._internal._deckwatch_selection import (
    apply_camera_selection,
    camera_selection_path,
    load_camera_selection,
    save_camera_selection,
)
from hamilton_venus.config import SdkConfig, load_config
from hamilton_venus.models import CameraInfo, CameraStreamProtocol
from hamilton_venus.venus_client import VenusClient

_logger = logging.getLogger(__name__)
_T = TypeVar("_T")

# Stream protocols a browser page can show by embedding the stream URL.
_EMBEDDABLE = {CameraStreamProtocol.WEBRTC, CameraStreamProtocol.HLS}


class _Venus:
    """A ``VenusClient`` on its own background loop, for synchronous use."""

    def __init__(self, config: SdkConfig) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="hamilton-deckwatch")
        self._thread.start()
        auth_provider = None
        try:
            from hamilton_venus._internal._auth import _AccessTokenProvider

            config.auth.validate_credentials()
            auth_provider = _AccessTokenProvider(config.auth, timeout=config.timeouts.http, verify=config.tls.verify)
        except ValueError:
            pass  # no credentials configured: VENUS in authentication mode "None"
        self.client = VenusClient(
            base_url=config.base_url,
            timeout=config.timeouts.http,
            max_retries=config.network.max_retries,
            auth_provider=auth_provider,
            verify=config.tls.verify,
        )

    def run(self, coro: Coroutine[Any, Any, _T]) -> _T:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def close(self) -> None:
        self.run(self.client.aclose())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)


def _camera_rows(venus: _Venus) -> list[dict[str, Any]]:
    cameras = venus.run(venus.client.get_camera_metadata())
    saved = load_camera_selection()
    selected_ids = {c.id for c in apply_camera_selection(cameras, saved.cameras)[0]} if saved else set()
    rows = []
    for camera in cameras:
        try:
            stream = venus.run(venus.client.get_camera_live_stream(camera.id))
            url, protocol = stream.live_stream_url, stream.protocol
        except Exception as exc:
            _logger.info("No live stream for %s: %s", camera.name, exc)
            url, protocol = None, CameraStreamProtocol.NONE
        rows.append(
            {
                "id": camera.id,
                "name": camera.name,
                "state": camera.connection_state,
                "streamUrl": url if protocol in _EMBEDDABLE else None,
                "protocol": CameraStreamProtocol(protocol).name,
                "selected": camera.id in selected_ids,
            }
        )
    return rows


def _snapshot(venus: _Venus, camera_id: str) -> tuple[bytes, str]:
    import httpx

    url = venus.run(venus.client.get_camera_image_url(camera_id))
    # The recording software serves stills over HTTPS with its own certificate; this is a preview only.
    response = httpx.get(url, verify=False, timeout=10)
    response.raise_for_status()
    return response.content, response.headers.get("content-type", "image/jpeg")


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DeckWatch Cameras</title>
<style>
:root { --bg:#f6f7f9; --card:#fff; --text:#1c2430; --muted:#5d6878; --line:#d9dee5; --accent:#0b62c4; --ok:#1d7a3a; --warn:#a15c00; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#14181e; --card:#1d232b; --text:#e6eaf0; --muted:#9aa5b4; --line:#323b47; --accent:#5aa2ff; --ok:#5cc98a; --warn:#e0a54a; }
}
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 system-ui, "Segoe UI", sans-serif; }
header { position:sticky; top:0; z-index:1; background:var(--bg); border-bottom:1px solid var(--line); padding:16px; display:flex; flex-wrap:wrap; gap:12px; align-items:center; }
h1 { font-size:18px; margin:0 auto 0 0; }
.note { color:var(--muted); font-size:13px; margin:0; flex-basis:100%; }
button { font:inherit; border:1px solid var(--line); background:var(--card); color:var(--text); border-radius:6px; padding:7px 14px; cursor:pointer; }
button.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
main { padding:16px; display:grid; gap:16px; grid-template-columns:repeat(auto-fill, minmax(min(100%, 340px), 1fr)); }
.card { background:var(--card); border:2px solid var(--line); border-radius:10px; overflow:hidden; }
.card.on { border-color:var(--accent); }
.card label { display:flex; gap:10px; align-items:center; padding:10px 12px; cursor:pointer; }
.card input { width:18px; height:18px; }
.name { font-weight:600; }
.state { margin-left:auto; font-size:12px; color:var(--warn); }
.state.CONNECTED { color:var(--ok); }
.view { aspect-ratio:16/9; background:#000; display:flex; align-items:center; justify-content:center; }
.view iframe, .view img { width:100%; height:100%; border:0; object-fit:contain; }
.view span { color:#aab; font-size:13px; }
#status { font-size:14px; }
</style>
</head>
<body>
<header>
  <h1>DeckWatch cameras for this instrument</h1>
  <span id="status"></span>
  <button type="button" id="none">Clear all</button>
  <button type="button" class="primary" id="save">Save selection</button>
  <p class="note">Tick the cameras that watch this instrument. Scripts on this PC use them whenever no cameras are named.
  Saving with nothing ticked removes the selection, so every camera counts again. Saved to __PATH__.</p>
</header>
<main id="grid"></main>
<script>
const base = location.pathname.replace(/\\/$/, "");
const grid = document.getElementById("grid");
const status = document.getElementById("status");
function card(cam) {
  const el = document.createElement("section");
  el.className = "card" + (cam.selected ? " on" : "");
  const label = document.createElement("label");
  const box = Object.assign(document.createElement("input"), { type: "checkbox", checked: cam.selected, value: cam.id });
  box.addEventListener("change", () => el.classList.toggle("on", box.checked));
  const name = Object.assign(document.createElement("span"), { className: "name", textContent: cam.name });
  const state = Object.assign(document.createElement("span"), { className: "state " + cam.state, textContent: cam.state || "unknown" });
  label.append(box, name, state);
  const view = document.createElement("div");
  view.className = "view";
  if (cam.streamUrl) {
    view.append(Object.assign(document.createElement("iframe"), { src: cam.streamUrl, allow: "autoplay", loading: "lazy", title: cam.name }));
  } else {
    const img = Object.assign(document.createElement("img"), { src: base + "/snapshot/" + encodeURIComponent(cam.id), alt: cam.name });
    img.onerror = () => img.replaceWith(Object.assign(document.createElement("span"), { textContent: "No preview available" }));
    view.append(img);
  }
  el.append(label, view);
  return el;
}
fetch(base + "/cameras.json").then(r => r.json()).then(cams => {
  cams.forEach(c => grid.append(card(c)));
  status.textContent = cams.length + " camera(s) on the site";
}).catch(e => { status.textContent = "Could not load cameras: " + e; });
document.getElementById("none").onclick = () => grid.querySelectorAll("input").forEach(b => { b.checked = false; b.dispatchEvent(new Event("change")); });
document.getElementById("save").onclick = async () => {
  const ids = [...grid.querySelectorAll("input:checked")].map(b => b.value);
  const r = await fetch(base + "/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }) });
  const body = await r.json();
  status.textContent = r.ok ? body.message + " You can close this window." : "Save failed: " + body.error;
};
</script>
</body>
</html>
"""


class _SetupServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, venus: _Venus) -> None:
        super().__init__(("127.0.0.1", 0), _SetupHandler)
        self.venus = venus
        self.token = secrets.token_urlsafe(16)
        self.saved = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/{self.token}/"


class _SetupHandler(BaseHTTPRequestHandler):
    server: _SetupServer

    def log_message(self, format: str, *args: Any) -> None:
        _logger.debug("setup page: " + format, *args)

    def _route(self) -> str | None:
        prefix = f"/{self.server.token}"
        if self.path == prefix or self.path.startswith(prefix + "/"):
            return self.path[len(prefix) :].rstrip("/") or "/"
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: HTTPStatus, payload: object) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def do_GET(self) -> None:
        route = self._route()
        if route is None:
            return
        try:
            if route == "/":
                page = _PAGE.replace("__PATH__", html.escape(str(camera_selection_path())))
                self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8")
            elif route == "/cameras.json":
                self._send_json(HTTPStatus.OK, _camera_rows(self.server.venus))
            elif route.startswith("/snapshot/"):
                from urllib.parse import unquote

                body, content_type = _snapshot(self.server.venus, unquote(route[len("/snapshot/") :]))
                self._send(HTTPStatus.OK, body, content_type)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            _logger.info("setup page: %s failed: %s", route, exc)
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})

    def do_POST(self) -> None:
        route = self._route()
        if route is None:
            return
        if route != "/save":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            ids = json.loads(self.rfile.read(length) or b"{}").get("ids") or []
            cameras = self.server.venus.run(self.server.venus.client.get_camera_metadata())
            chosen = [camera for camera in cameras if camera.id in set(ids)]
            path = save_camera_selection(chosen)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        message = (
            f"Saved {len(chosen)} camera(s) to {path}."
            if chosen
            else "Removed the selection: every camera counts again."
        )
        print(message)
        self._send_json(HTTPStatus.OK, {"message": message, "path": str(path)})
        self.server.saved.set()


def deckwatch_status(
    config: SdkConfig | None = None,
    selector: Callable[[list[CameraInfo]], list[CameraInfo]] | None = None,
) -> dict[str, Any]:
    """Whether DeckWatch is enabled in VENUS and which cameras it reports, without starting a session.

    Never raises: any failure (VENUS not running, DeckWatch not set up, no network) reads as not
    enabled, so callers can use it as a quiet probe. ``configured`` is true when DeckWatch is
    enabled and at least one camera is listed. When VENUS could not be asked, ``error`` says why.
    Each camera has ``selected``: whether it is in the
    active selection (*selector* picks the selected cameras from the reported ones; by default the
    machine's saved selection, else every camera).
    """
    status: dict[str, Any] = {"enabled": False, "cameras": [], "configured": False}
    try:
        venus = _Venus(config or load_config())
    except Exception as exc:
        _logger.debug("DeckWatch status: could not create the VENUS client", exc_info=True)
        status["error"] = f"{type(exc).__name__}: {exc}"
        return status
    try:
        status["enabled"] = bool(venus.run(venus.client.get_deckwatch_enabled()))
        if status["enabled"]:
            cameras = venus.run(venus.client.get_camera_metadata())
            try:
                chosen = (selector or _machine_selection)(cameras)
            except Exception:
                _logger.debug("DeckWatch status: could not apply the camera selection", exc_info=True)
                chosen = cameras
            selected = {camera.id for camera in chosen}
            status["cameras"] = [
                {
                    "id": camera.id,
                    "name": camera.name,
                    "connectionState": camera.connection_state,
                    "selected": camera.id in selected,
                }
                for camera in cameras
            ]
    except Exception as exc:
        _logger.debug("DeckWatch status: VENUS did not answer", exc_info=True)
        status["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            venus.close()
        except Exception:
            _logger.debug("DeckWatch status: closing the client failed", exc_info=True)
    status["configured"] = bool(status["enabled"] and status["cameras"])
    return status


def _machine_selection(cameras: list[CameraInfo]) -> list[CameraInfo]:
    """The machine's saved selection among *cameras*, else all of them."""
    saved = load_camera_selection()
    if saved is None or not saved.cameras:
        return cameras
    return apply_camera_selection(cameras, saved.cameras)[0] or cameras


def _selected_cameras(venus: _Venus) -> list[CameraInfo]:
    """The machine's selected cameras, else every camera DeckWatch reports."""
    return _machine_selection(venus.run(venus.client.get_camera_metadata()))


_snapshot_lock = threading.Lock()
_snapshot_state: dict[str, Any] = {}


def deckwatch_snapshot(camera_id: str) -> tuple[bytes, str]:
    """The latest still of one camera as ``(image bytes, content type)``, without starting a session.

    Keeps one VENUS client and one image-URL cache for the process, so repeated calls (a feed
    refreshing every second) are cheap. Raises if VENUS or the camera cannot be reached.
    """
    with _snapshot_lock:
        feeds = _snapshot_state.get("feeds")
        if feeds is None:
            venus = _Venus(load_config())
            feeds = CameraFeeds(venus.client, lambda: _selected_cameras(venus), venus.run)
            _snapshot_state.update(venus=venus, feeds=feeds)
    return feeds.snapshot(camera_id)


def _live(venus: _Venus, open_browser: bool, refresh_seconds: float = 1.0) -> int:
    """Show the live view of the selected cameras until its window is closed."""
    feeds = CameraFeeds(venus.client, lambda: _selected_cameras(venus), venus.run)
    server = LiveViewServer(feeds.streams, feeds.snapshot, title="DeckWatch", refresh_seconds=refresh_seconds)
    server.start()
    print(f"DeckWatch live view: {server.url}")
    if open_browser:
        open_window(server.url)
    try:
        while server.window_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def _print_cameras(venus: _Venus) -> None:
    cameras: list[CameraInfo] = venus.run(venus.client.get_camera_metadata())
    saved = load_camera_selection()
    found, missing = apply_camera_selection(cameras, saved.cameras) if saved else ([], [])
    selected = {camera.id for camera in found}
    print(f"Selection file: {camera_selection_path()} ({'saved' if saved else 'none -- every camera counts'})")
    for camera in cameras:
        mark = "x" if camera.id in selected else " "
        print(f"  [{mark}] {camera.name:<20} {camera.connection_state}")
    for ref in missing:
        print(f"  [!] {ref.name or ref.id:<20} selected, but not reported by DeckWatch")


def _configure(venus: _Venus, open_browser: bool) -> int:
    server = _SetupServer(venus)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    print(f"DeckWatch camera setup: {server.url}")
    print("Tick the cameras for this instrument and click Save (Ctrl+C to quit without saving).")
    if open_browser:
        webbrowser.open(server.url)
    try:
        while not server.saved.wait(0.5):
            pass
        server.saved.wait(1.0)  # let the page receive the reply
    except KeyboardInterrupt:
        print("\nNot saved.")
        return 1
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="hamilton-deckwatch",
        description="Choose which DeckWatch cameras belong to this PC's instrument.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--configure", action="store_true", help="open the setup page with a live view of each camera (default)"
    )
    action.add_argument("--list", action="store_true", help="list the site's cameras and mark the selected ones")
    action.add_argument(
        "--select", nargs="+", metavar="CAMERA", help="save these cameras (names or ids) as the selection"
    )
    action.add_argument("--live", action="store_true", help="open the live view of the selected cameras")
    action.add_argument(
        "--status", action="store_true", help="print whether DeckWatch is enabled and has cameras (JSON)"
    )
    action.add_argument("--clear", action="store_true", help="remove the selection (every camera counts)")
    parser.add_argument(
        "--no-browser", action="store_true", help="with --configure or --live, only print the page address"
    )
    args = parser.parse_args(argv)

    if args.clear:
        print(f"Removed the selection: {save_camera_selection([])}")
        return 0

    if args.status:
        print(json.dumps(deckwatch_status()))
        return 0
    venus = _Venus(load_config())
    try:
        if args.live:
            return _live(venus, open_browser=not args.no_browser)
        if args.list:
            _print_cameras(venus)
            return 0
        if args.select:
            cameras = venus.run(venus.client.get_camera_metadata())
            by_key = {camera.id: camera for camera in cameras} | {camera.name.casefold(): camera for camera in cameras}
            unknown = [key for key in args.select if key not in by_key and key.casefold() not in by_key]
            if unknown:
                print(f"Unknown camera(s): {', '.join(unknown)}; run --list to see the site's cameras")
                return 1
            chosen = list({id(c): c for c in (by_key.get(k) or by_key[k.casefold()] for k in args.select)}.values())
            print(f"Saved {len(chosen)} camera(s) to {save_camera_selection(chosen)}")
            return 0
        return _configure(venus, open_browser=not args.no_browser)
    finally:
        venus.close()


if __name__ == "__main__":
    raise SystemExit(main())
