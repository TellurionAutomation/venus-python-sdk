"""Runtime for dialogs exported by Hamilton Dialog Designer.

Lives with the Designer so everything dialog-related stays in one directory.
Exported modules reach it through ``hamilton_venus.dialogs.runtime``.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


_DESIGNER_DIRECTORY = Path(__file__).resolve().parent.parent

# Largest page (bytes) handed to the host on stdin. WebView2 renders a bigger LoadRawString page as a blank black window,
# so larger pages (for example a dialog embedding an animated GIF) are served over loopback HTTP instead.
_MAX_STDIN_HTML_BYTES = 1_500_000

# Live deck viewer assets used by the Deck Layout widget; pages that embed it are always served over loopback because
# stdin HTML cannot resolve the viewer's relative script, font and page URLs. The files are embedded in the host exe and
# read from it at run time; the folder below is only the fallback for development and for an exe without the export flag.
_VIEWER_DIRECTORY = _DESIGNER_DIRECTORY / "backend" / "static" / "deck_viewer"
_VIEWER_URL_PREFIX = "deck_viewer/"
_VIEWER_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
}


def _viewer_file(url_path: str) -> Path | None:
    """Map a request path under ``/deck_viewer/`` to a viewer file, or ``None`` if it is not an allowed asset."""
    relative = url_path.lstrip("/")
    if not relative.startswith(_VIEWER_URL_PREFIX):
        return None
    candidate = (_VIEWER_DIRECTORY / relative[len(_VIEWER_URL_PREFIX):]).resolve()
    root = _VIEWER_DIRECTORY.resolve()
    if root not in candidate.parents or candidate.suffix not in _VIEWER_CONTENT_TYPES or not candidate.is_file():
        return None
    return candidate


# --- Embedded viewer assets ---
def _embedded_viewer_files(host: Path) -> dict[str, bytes] | None:
    """Ask the host exe for its embedded deck viewer files (``--export-viewer``); ``None`` if it cannot supply them."""
    try:
        completed = subprocess.run([str(host), "--export-viewer"], capture_output=True, check=False, timeout=30)
        if completed.returncode or not completed.stdout:
            return None
        with zipfile.ZipFile(io.BytesIO(completed.stdout)) as archive:
            files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        return None
    return files if _VIEWER_URL_PREFIX + "viewer.html" in files else None


def _host_candidates(designer_directory: Path) -> tuple[Path, ...]:
    shell = designer_directory / "shell" / "HamiltonDialogDesigner.Shell"
    return (
        designer_directory / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Debug" / "net10.0" / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Release" / "net10.0" / "HamiltonDialogDesigner.exe",
        shell / "bin" / "Release" / "net10.0" / "win-x64" / "publish" / "HamiltonDialogDesigner.exe",
    )


def _resolve_host(host_executable: str | os.PathLike[str] | None = None) -> Path:
    configured = host_executable or os.environ.get("HAMILTON_DIALOG_HOST_EXE")
    if configured:
        path = Path(configured).expanduser().resolve()
        if path.is_file():
            return path
        raise FileNotFoundError(f"Hamilton dialog host executable was not found: {path}")

    for candidate in _host_candidates(_DESIGNER_DIRECTORY):
        if candidate.is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        f"Hamilton Dialog Designer host was not found under '{_DESIGNER_DIRECTORY}'. "
        "Build it with 'Build Dialog Designer.bat', or set HAMILTON_DIALOG_HOST_EXE to its path."
    )


# --- Large page serving ---
def _serve_page_once(html: str, viewer_files: dict[str, bytes] | None = None) -> tuple[ThreadingHTTPServer, str]:
    """Serve ``html`` at ``/`` and the deck viewer assets under ``/deck_viewer/`` on an ephemeral 127.0.0.1 port.

    ``viewer_files`` (name -> bytes, from the host exe) is served from memory; without it the assets come from disk.

    Returns the running server and its URL. Only loopback can reach it, and the caller shuts it down when the host window closes.
    """
    body = html.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            content_type = "text/html; charset=utf-8"
            payload = body
            if path != "/":
                relative = path.lstrip("/")
                suffix = Path(relative).suffix
                if viewer_files is not None:
                    found = viewer_files.get(relative) if suffix in _VIEWER_CONTENT_TYPES else None
                else:
                    asset = _viewer_file(path)
                    found = asset.read_bytes() if asset is not None else None
                if found is None:
                    self.send_error(404)
                    return
                content_type = _VIEWER_CONTENT_TYPES[suffix]
                payload = found
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


# --- Window placement ---
def _keep_on_top(pid: int, closed: threading.Event) -> None:
    """Keep the host's windows topmost, so an operator prompt is not hidden behind VENUS or an editor."""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    focused: set[int] = set()

    def raise_window(window: wintypes.HWND, take_focus: bool) -> None:
        # While another application has the focus, Windows ignores these requests (the taskbar button only
        # flashes) unless this thread shares that application's input queue.
        current = kernel32.GetCurrentThreadId()
        foreground = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        attached = bool(foreground) and bool(user32.AttachThreadInput(current, foreground, True))
        try:
            # HWND_TOPMOST with SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            user32.SetWindowPos(window, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            if take_focus:
                user32.SetForegroundWindow(window)
        finally:
            if attached:
                user32.AttachThreadInput(current, foreground, False)

    def visit(hwnd: int, _: int) -> bool:
        window = wintypes.HWND(hwnd)
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(window):
            return True
        first = hwnd not in focused
        # Checked on every pass: the style can be missing while the page is still loading.
        if first or not user32.GetWindowLongW(window, -20) & 0x8:  # GWL_EXSTYLE, WS_EX_TOPMOST
            focused.add(hwnd)
            raise_window(window, first)
        return True

    callback = enum_proc(visit)
    while not closed.wait(0.2):
        user32.EnumWindows(callback, 0)


def _run_host(command: list[str], stdin_html: str | None) -> subprocess.CompletedProcess[str]:
    """Run the dialog host to completion with its window kept on top.

    Closes the window and raises ``VenusCommandAbortedError`` if the VENUS run is aborted or ends meanwhile.
    """
    from hamilton_venus._internal import _run_ended
    from hamilton_venus.exceptions import VenusCommandAbortedError

    closed = threading.Event()
    aborted = threading.Event()
    with subprocess.Popen(
        command, stdin=None if stdin_html is None else subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8",
    ) as process:
        if sys.platform == "win32":
            threading.Thread(target=_keep_on_top, args=(process.pid, closed), daemon=True).start()
        def close_dialog() -> None:
            aborted.set()
            process.kill()

        unsubscribe = _run_ended.subscribe(close_dialog)
        try:
            stdout, stderr = process.communicate(stdin_html)
        except BaseException:
            process.kill()
            raise
        finally:
            unsubscribe()
            closed.set()
    if aborted.is_set():
        raise VenusCommandAbortedError("The VENUS run ended while an operator dialog was open; the dialog was closed.")
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def show_custom_dialog(
    html: str,
    *,
    title: str = "Hamilton Dialog",
    width: int = 640,
    height: int = 420,
    host_executable: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """Show an exported HTML dialog on top of other windows and return its values, or ``None`` if cancelled.

    The host executable is discovered in the Designer directory by default.
    ``HAMILTON_DIALOG_HOST_EXE`` or ``host_executable`` can override discovery for
    development and integration testing.
    """
    if not isinstance(html, str) or not html.strip():
        raise ValueError("html must be a non-empty string")
    if not 120 <= width <= 2400 or not 120 <= height <= 2400:
        raise ValueError("dialog width and height must be between 120 and 2400 pixels")

    host = _resolve_host(host_executable)
    command = [str(host), "--dialog", "--title", title, "--width", str(width), "--height", str(height)]

    server = None
    stdin_html = None
    if len(html.encode("utf-8")) > _MAX_STDIN_HTML_BYTES or _VIEWER_URL_PREFIX + "viewer.html" in html:
        server, url = _serve_page_once(html, _embedded_viewer_files(host) if _VIEWER_URL_PREFIX in html else None)
        command += ["--url", url]
    else:
        command.insert(2, "--stdin-html")
        stdin_html = html
    try:
        completed = _run_host(command, stdin_html)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    if completed.returncode:
        detail = completed.stderr.strip() or f"host exited with status {completed.returncode}"
        raise RuntimeError(f"Hamilton dialog host failed: {detail}")
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("Hamilton dialog host closed without returning a result")
    try:
        result = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Hamilton dialog host returned invalid JSON: {lines[-1]!r}") from exc
    if result is not None and not isinstance(result, dict):
        raise RuntimeError("Hamilton dialog host result must be a JSON object or null")
    return result
