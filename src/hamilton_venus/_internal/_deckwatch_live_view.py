"""Browser window that shows the live feeds of DeckWatch cameras and, when an error is waiting, its clips.

A small web server on ``127.0.0.1`` (random port, secret path) serves one page. The page asks the
server for the cameras' streams and shows each one: an embedded player for the protocols a browser
can show (WebRTC, HLS), otherwise a still image that refreshes every moment. The stills are fetched
by the server because the recording software serves them over HTTPS with its own certificate.

The page also polls the server for the error waiting for an operator. While that error's clips are
being exported it shows a banner saying so; once they exist it shows them (served by the same
server) in place of the live feeds, and it returns to the live feeds when the error is resolved.

This module is internal and not part of the public API.
"""

from __future__ import annotations

import dataclasses
import html
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time
import webbrowser
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

logger = logging.getLogger(__name__)

EMBEDDABLE_PROTOCOLS = frozenset({1, 5})  # CameraStreamProtocol.WEBRTC, CameraStreamProtocol.HLS

_IMAGE_URL_TTL_SECONDS = 20.0
_WINDOW_STARTUP_GRACE_SECONDS = 15.0
_WINDOW_ALIVE_SECONDS = 8.0
_AUTO_CLOSE_LINGER_SECONDS = 5.0
_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class LiveFeed:
    """One tile of the page: a camera (or a bare URL) and how to show it."""

    name: str
    camera_id: str | None = None
    embed_url: str | None = None


@dataclass
class ErrorPanel:
    """An error waiting for an operator, and its clips once they are exported."""

    uuid: str
    code: str = ""
    title: str = ""
    message: str = ""
    at: str = ""
    ready: bool = False
    clips: list[tuple[str, str]] = field(default_factory=list)


StreamProvider = Callable[[], list[LiveFeed]]
SnapshotProvider = Callable[[str], tuple[bytes, str]]


def fetch_snapshot(url: str) -> tuple[bytes, str]:
    import httpx

    # The recording software serves stills over HTTPS with its own certificate; this is a preview only.
    response = httpx.get(url, verify=False, timeout=10)
    response.raise_for_status()
    return response.content, response.headers.get("content-type", "image/jpeg")


class CameraFeeds:
    """Live feeds and stills of cameras, read from VENUS on demand.

    *cameras* picks the cameras each time the page asks; *call* runs a coroutine on the instrument's
    event loop and returns its result (the server's threads are not that loop).
    """

    def __init__(self, venus: Any, cameras: Callable[[], list[Any]], call: Callable[[Coroutine[Any, Any, Any]], Any]):
        self._venus = venus
        self._cameras = cameras
        self._call = call
        self._image_urls: dict[str, tuple[str, float]] = {}

    def streams(self) -> list[LiveFeed]:
        feeds = []
        for camera in self._cameras():
            embed_url = None
            try:
                stream = self._call(self._venus.get_camera_live_stream(camera.id))
                if stream.live_stream_url and int(stream.protocol) in EMBEDDABLE_PROTOCOLS:
                    embed_url = stream.live_stream_url
            except Exception:
                logger.info("DeckWatch: no live stream for %s; showing stills", camera.name, exc_info=True)
            feeds.append(LiveFeed(name=camera.name, camera_id=camera.id, embed_url=embed_url))
        return feeds

    def snapshot(self, camera_id: str) -> tuple[bytes, str]:
        cached = self._image_urls.get(camera_id)
        if cached is not None and time.monotonic() - cached[1] < _IMAGE_URL_TTL_SECONDS:
            try:
                return fetch_snapshot(cached[0])
            except Exception:
                logger.debug("DeckWatch: cached image URL failed; requesting a new one", exc_info=True)
        url = self._call(self._venus.get_camera_image_url(camera_id))
        self._image_urls[camera_id] = (url, time.monotonic())
        return fetch_snapshot(url)


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
html, body { height: 100%; margin: 0; background: #000; color: #e7eaf0; overflow: hidden;
             font: 14px/1.4 "Segoe UI", system-ui, sans-serif; }
body { display: flex; flex-direction: column; }
.grid { flex: 1; min-height: 0; display: grid; gap: 4px; padding: 4px; box-sizing: border-box; }
figure { position: relative; margin: 0; background: #0b0d10; border-radius: 4px; overflow: hidden;
         display: flex; align-items: center; justify-content: center; min-width: 0; min-height: 0; }
figure iframe, figure img, figure video { width: 100%; height: 100%; border: 0; object-fit: contain; }
figcaption { position: absolute; top: 6px; left: 6px; padding: 2px 8px; border-radius: 4px;
             background: rgba(0, 0, 0, .6); font-size: 12px; font-weight: 600; pointer-events: none; }
.msg { color: #9aa3b2; }
#banner { flex: none; display: none; align-items: center; gap: 12px; flex-wrap: wrap; padding: 8px 14px;
          background: #3a1f1f; border-bottom: 2px solid #ff8a80; }
#banner .code { padding: 1px 8px; border-radius: 4px; background: #5a2a2a; color: #ff8a80; font-weight: 600;
                font-family: Consolas, monospace; }
#banner h1 { font-size: 15px; margin: 0; }
#banner .at { color: #c9a3a0; font-variant-numeric: tabular-nums; }
#banner .text { color: #e7c9c6; flex: 1 1 320px; white-space: pre-wrap; }
#banner .wait { display: none; align-items: center; gap: 8px; font-weight: 600; color: #ffd2cd; }
#banner.exporting .wait { display: inline-flex; }
.spin { width: 14px; height: 14px; border: 2px solid #ff8a80; border-top-color: transparent; border-radius: 50%;
        animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
#clips { display: none; }
</style>
</head>
<body>
<div id="banner">
  <span class="code" id="b-code"></span>
  <h1 id="b-title"></h1>
  <span class="at" id="b-at"></span>
  <span class="wait"><span class="spin"></span><span id="b-wait"></span></span>
  <span class="text" id="b-text"></span>
</div>
<main id="live" class="grid"></main>
<main id="clips" class="grid"></main>
<script>
const base = location.pathname.replace(/\\/$/, "");
const REFRESH_MS = __REFRESH_MS__;
const live = document.getElementById("live");
const clips = document.getElementById("clips");
const banner = document.getElementById("banner");
function layout(grid) {
  const n = grid.children.length;
  if (!n) return;
  const ratio = grid.clientWidth / Math.max(grid.clientHeight, 1);
  const cols = Math.ceil(Math.sqrt(n * ratio / (16 / 9)));
  const c = Math.min(Math.max(cols, 1), n);
  grid.style.gridTemplateColumns = `repeat(${c}, 1fr)`;
  grid.style.gridTemplateRows = `repeat(${Math.ceil(n / c)}, 1fr)`;
}
function tile(feed) {
  const fig = document.createElement("figure");
  const caption = Object.assign(document.createElement("figcaption"), { textContent: feed.name });
  if (feed.embedUrl) {
    fig.append(Object.assign(document.createElement("iframe"),
      { src: feed.embedUrl, allow: "autoplay", title: feed.name }));
  } else if (feed.cameraId) {
    const img = document.createElement("img");
    img.alt = feed.name;
    const url = base + "/snapshot/" + encodeURIComponent(feed.cameraId);
    let busy = false;
    const next = () => {
      if (busy) return;
      busy = true;
      const probe = new Image();
      probe.onload = () => { img.src = probe.src; busy = false; };
      probe.onerror = () => { busy = false; };
      probe.src = url + "?t=" + Date.now();
    };
    next();
    setInterval(next, REFRESH_MS);
    fig.append(img);
  } else {
    fig.append(Object.assign(document.createElement("span"),
      { className: "msg", textContent: "No preview available" }));
  }
  fig.append(caption);
  return fig;
}
function clipTile(clip) {
  const fig = document.createElement("figure");
  const video = Object.assign(document.createElement("video"),
    { src: base + "/" + clip.url, controls: true, muted: true, autoplay: true, loop: true });
  video.setAttribute("playsinline", "");
  fig.append(video, Object.assign(document.createElement("figcaption"), { textContent: clip.camera }));
  return fig;
}
let shown = "";
function render(state) {
  const error = state.error;
  const key = error ? error.uuid + ":" + error.status : "";
  if (key === shown) return;
  const hadError = shown !== "";
  shown = key;
  clips.replaceChildren();
  if (!error) {
    banner.style.display = "none";
    clips.style.display = "none";
    live.style.display = "grid";
    layout(live);
    if (hadError && state.autoClose) {
      fetch(base + "/bye", { keepalive: true }).finally(() => window.close());
    }
    return;
  }
  document.getElementById("b-code").textContent = error.code || "error";
  document.getElementById("b-title").textContent = error.title || "Instrument error";
  document.getElementById("b-at").textContent = error.at;
  document.getElementById("b-text").textContent = error.message;
  document.getElementById("b-wait").textContent = "Exporting error clips and fetching them for review...";
  banner.className = error.status === "ready" ? "" : "exporting";
  banner.style.display = "flex";
  if (error.status === "ready" && error.clips.length) {
    error.clips.forEach(c => clips.append(clipTile(c)));
    live.style.display = "none";
    clips.style.display = "grid";
    layout(clips);
  } else {
    clips.style.display = "none";
    live.style.display = "grid";
    layout(live);
  }
}
function poll() {
  fetch(base + "/state.json").then(r => r.json()).then(render).catch(() => {}).finally(() => setTimeout(poll, 500));
}
addEventListener("pagehide", () => fetch(base + "/bye", { keepalive: true }));
fetch(base + "/streams.json").then(r => r.json()).then(feeds => {
  if (!feeds.length) {
    live.append(Object.assign(document.createElement("span"), { className: "msg", textContent: "No cameras" }));
  } else {
    feeds.forEach(f => live.append(tile(f)));
    layout(live);
  }
  addEventListener("resize", () => { layout(live); layout(clips); });
}).catch(e => { live.textContent = "Could not load cameras: " + e; }).finally(poll);
</script>
</body>
</html>
"""


class LiveViewServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        streams: StreamProvider,
        snapshot: SnapshotProvider,
        *,
        title: str,
        refresh_seconds: float,
    ) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.streams = streams
        self.snapshot = snapshot
        self.token = secrets.token_urlsafe(16)
        self.page = _PAGE.replace("__TITLE__", html.escape(title)).replace(
            "__REFRESH_MS__", str(max(int(refresh_seconds * 1000), 200))
        )
        self.auto_close = False
        self.last_poll = time.monotonic() + _WINDOW_STARTUP_GRACE_SECONDS
        self._panels: dict[str, ErrorPanel] = {}
        self._panel_lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True, name="deckwatch-live-view")

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/{self.token}/"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        self._thread.join(timeout=5)

    def window_alive(self) -> bool:
        """Whether a page has polled recently (a closed window stops polling)."""
        return time.monotonic() - self.last_poll < _WINDOW_ALIVE_SECONDS

    def expect_window(self) -> None:
        """Give a window being opened time to load before it counts as closed."""
        self.last_poll = time.monotonic() + _WINDOW_STARTUP_GRACE_SECONDS

    def set_panel(self, panel: ErrorPanel) -> None:
        with self._panel_lock:
            self._panels.pop(panel.uuid, None)
            self._panels[panel.uuid] = dataclasses.replace(panel, clips=list(panel.clips))

    def clear_panel(self, uuid: str) -> bool:
        with self._panel_lock:
            return self._panels.pop(uuid, None) is not None

    def has_panels(self) -> bool:
        with self._panel_lock:
            return bool(self._panels)

    def state(self) -> dict[str, Any]:
        with self._panel_lock:
            panel = next(reversed(self._panels.values()), None)
        error = None
        if panel is not None:
            error = {
                "uuid": panel.uuid,
                "code": panel.code,
                "title": panel.title,
                "message": panel.message,
                "at": panel.at,
                "status": "ready" if panel.ready else "exporting",
                "clips": [
                    {"camera": camera, "url": f"clip/{quote(panel.uuid, safe='')}/{index}"}
                    for index, (camera, _) in enumerate(panel.clips)
                ],
            }
        return {"error": error, "autoClose": self.auto_close}

    def clip_path(self, uuid: str, index: int) -> Path | None:
        with self._panel_lock:
            panel = self._panels.get(uuid)
            if panel is None or not 0 <= index < len(panel.clips):
                return None
            return Path(panel.clips[index][1])


class _Handler(BaseHTTPRequestHandler):
    server: LiveViewServer

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("live view: " + format, *args)

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_clip(self, path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        start, end = 0, size - 1
        status = HTTPStatus.OK
        requested = self.headers.get("Range", "")
        if requested.startswith("bytes=") and "," not in requested:
            first, _, last = requested[len("bytes=") :].partition("-")
            try:
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                elif last:
                    start = max(size - int(last), 0)
                if start > end or start >= size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT
            except ValueError:
                start, end = 0, size - 1
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status is HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = handle.read(min(_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_GET(self) -> None:
        prefix = f"/{self.server.token}"
        path = self.path.split("?", 1)[0]
        if path != prefix and not path.startswith(prefix + "/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        route = path[len(prefix) :].rstrip("/") or "/"
        try:
            if route == "/":
                self._send(HTTPStatus.OK, self.server.page.encode(), "text/html; charset=utf-8")
            elif route == "/streams.json":
                feeds = [
                    {"name": f.name, "cameraId": f.camera_id, "embedUrl": f.embed_url}
                    for f in self.server.streams()
                ]
                self._send(HTTPStatus.OK, json.dumps(feeds).encode(), "application/json")
            elif route == "/state.json":
                self.server.last_poll = time.monotonic()
                self._send(HTTPStatus.OK, json.dumps(self.server.state()).encode(), "application/json")
            elif route == "/bye":
                self.server.last_poll = 0.0
                self._send(HTTPStatus.OK, b"{}", "application/json")
            elif route.startswith("/snapshot/"):
                body, content_type = self.server.snapshot(unquote(route[len("/snapshot/") :]))
                self._send(HTTPStatus.OK, body, content_type)
            elif route.startswith("/clip/"):
                uuid, _, index = unquote(route[len("/clip/") :]).rpartition("/")
                clip = self.server.clip_path(uuid, int(index)) if index.isdigit() else None
                if clip is None:
                    self.send_error(HTTPStatus.NOT_FOUND)
                else:
                    self._send_clip(clip)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            logger.info("live view: %s failed: %s", route, exc)
            self._send(HTTPStatus.BAD_GATEWAY, json.dumps({"error": str(exc)}).encode(), "application/json")


def _app_browser() -> str | None:
    """Path of Edge or Chrome, which can open a page as a bare app window (no tabs or address bar)."""
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    relatives = ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")
    for root in filter(None, roots):
        for relative in relatives:
            candidate = Path(root) / relative
            if candidate.is_file():
                return str(candidate)
    return None


def open_window(url: str, *, app_window: bool = True, width: int = 1280, height: int = 720) -> bool:
    """Open *url* as a bare app window if possible, else in the default browser. True if a window was requested."""
    if app_window:
        browser = _app_browser()
        if browser:
            try:
                subprocess.Popen([browser, f"--app={url}", f"--window-size={width},{height}"])
                return True
            except OSError:
                logger.info("live view: could not start %s; using the default browser", browser, exc_info=True)
    return bool(webbrowser.open(url, new=1))


class DeckWatchWindow:
    """The one DeckWatch browser window of a client: live feeds, plus the error waiting for an operator.

    A window opened by the live-view command is attached here and left open. When an error needs a window
    and none is open, one is opened with the *default_feeds* cameras and closes itself once the error
    has been resolved.
    """

    def __init__(self, default_feeds: Callable[[], CameraFeeds] | None = None) -> None:
        self._default_feeds = default_feeds
        self._server: LiveViewServer | None = None
        self._lock = threading.RLock()

    @property
    def server(self) -> LiveViewServer | None:
        return self._server

    def attach(self, server: LiveViewServer) -> None:
        with self._lock:
            previous, self._server = self._server, server
        if previous is not None:
            previous.stop()

    def close(self) -> bool:
        with self._lock:
            server, self._server = self._server, None
        if server is None:
            return False
        server.stop()
        return True

    def show(self, panel: ErrorPanel) -> None:
        """Show *panel* (a banner while it has no clips, the clips once it has) in the window, opening one if needed."""
        with self._lock:
            server = self._ensure_open()
            if server is not None:
                server.set_panel(panel)

    def resolve(self, uuid: str) -> None:
        """Take the error's banner and clips down; a window opened for it closes itself."""
        with self._lock:
            server = self._server
            if server is None or not server.clear_panel(uuid):
                return
            if server.auto_close and not server.has_panels():
                timer = threading.Timer(_AUTO_CLOSE_LINGER_SECONDS, self._retire, args=(server,))
                timer.daemon = True
                timer.start()

    def _retire(self, server: LiveViewServer) -> None:
        with self._lock:
            if self._server is not server or server.has_panels():
                return
            self._server = None
        server.stop()

    def _ensure_open(self) -> LiveViewServer | None:
        server = self._server
        if server is not None:
            if not server.window_alive():
                server.expect_window()
                open_window(server.url)
                logger.info("DeckWatch: reopened the window at %s", server.url)
            return server
        if self._default_feeds is None:
            return None
        feeds = self._default_feeds()
        server = LiveViewServer(feeds.streams, feeds.snapshot, title="DeckWatch", refresh_seconds=1.0)
        server.auto_close = True
        server.start()
        self._server = server
        opened = open_window(server.url)
        logger.info("DeckWatch: opened a window for an error at %s (window opened: %s)", server.url, opened)
        return server
