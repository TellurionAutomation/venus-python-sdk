from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

STATIC_DIR = Path(__file__).resolve().parent / "static"
SDK_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_DIR = SDK_ROOT / "src" / "hamilton_venus"
DIALOGS_DIR = PACKAGE_DIR / "dialogs"
# PROJECTS_DIR holds the designer's own saved projects, next to the app (and next to the exe in a release package).
# It is deliberately separate from DIALOGS_DIR, which is the SDK's exported Python modules folder.
PROJECTS_DIR = Path(__file__).resolve().parents[1] / "dialogs"
# Theme templates are small, named JSON files stored beside saved dialog projects.
THEMES_DIR = Path(__file__).resolve().parents[1] / "themes"
# A 2 MB logo expands to under 3 MB as base64; constrain both request size and decoded logo payload.
MAX_THEME_BYTES = 3 * 1024 * 1024
MAX_LOGO_BYTES = 2 * 1024 * 1024
THEME_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\- ]{0,79}\.json$")
THEME_FORMAT = "hamilton-dialog-theme"
THEME_COLORS = {"primary", "primaryHover", "sidebar", "accent", "appBackground"}
# Header text and footer colors were added later, so they are optional: themes saved before them stay valid.
THEME_OPTIONAL_COLORS = {"headerText", "footerBackground", "footerButton", "footerButtonText"}
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
LOGO_DATA = re.compile(r"^data:image/(png|jpeg|gif|webp|svg\+xml);base64,([A-Za-z0-9+/]+=*)$", re.IGNORECASE)
MAX_BODY = 20 * 1024 * 1024
MAX_ZIP = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
RESERVED_MODULES = {"__init__.py", "runtime.py", "dialog_commands.py"}
FILENAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-]*\.py$")
# Also accepts browser-duplicate names such as "Name.hvdialog (2).json".
PROJECT_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-. ]*\.hvdialog(?: \(\d+\))?\.json$")
EMBEDDED_ENV = "HAMILTON_EMBEDDED_UI"
APP_PREFIX = "app/"
CONTENT_TYPES = {
    ".css": "text/css",
    ".html": "text/html",
    ".js": "text/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
EMBEDDED_FILES: dict[str, bytes] | None = None


def load_embedded_files() -> dict[str, bytes] | None:
    """Read the UI zip the exe writes to stdin, or None when the UI is served from disk."""
    if not os.environ.get(EMBEDDED_ENV):
        return None
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as archive:
        for name in archive.namelist():
            path = name.replace("\\", "/")
            if path.startswith(APP_PREFIX) and not path.endswith("/"):
                files[path.removeprefix(APP_PREFIX)] = archive.read(name)
    if "index.html" not in files:
        raise ValueError("The embedded UI has no index.html")
    return files


INIT_SOURCE = '''"""Operator dialogs exported by Hamilton Dialog Designer."""

from hamilton_venus.dialogs.runtime import show_custom_dialog

__all__ = ["show_custom_dialog"]
'''


def require_sdk_layout() -> None:
    """Refuse to touch the disk unless this server sits at <sdk>/tools/<app>/backend in the SDK."""
    here = Path(__file__).resolve()
    if here.parents[2].name.lower() != "tools" or not (SDK_ROOT / "pyproject.toml").is_file() or not (PACKAGE_DIR / "__init__.py").is_file():
        raise OSError(f"Not running inside the Python SDK (expected {PACKAGE_DIR}); nothing was exported.")


def ensure_runtime_support() -> None:
    """Create the loader and package init that exported dialogs import, if the default SDK dialogs folder lacks them.

    Always targets the built-in package folder, never a custom scripts folder: dialogs import
    ``hamilton_venus.dialogs.runtime``, so copies elsewhere would never be used.
    """
    package = DEFAULT_FOLDERS["scriptsDir"]
    package.mkdir(exist_ok=True)
    loader = package / "runtime.py"
    if not loader.exists():
        shutil.copyfile(Path(__file__).with_name("runtime_loader.py"), loader)
    init = package / "__init__.py"
    if not init.exists():
        init.write_text(INIT_SOURCE, encoding="utf-8", newline="\n")


def build_dialogs_zip() -> bytes:
    """Zip every dialog script in the SDK dialogs folder, leaving out the SDK support modules."""
    require_sdk_layout()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if DIALOGS_DIR.is_dir():
            for path in sorted(DIALOGS_DIR.glob("*.py")):
                if path.name not in RESERVED_MODULES and FILENAME.match(path.name):
                    archive.write(path, path.name)
    return buffer.getvalue()


def import_dialogs_zip(data: bytes, overwrite: bool) -> dict:
    """Write the dialog scripts in a zip into the SDK dialogs folder; existing files are skipped unless overwrite."""
    require_sdk_layout()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("Not a valid zip file.") from exc
    with archive:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        if not entries or len(entries) > MAX_ZIP_ENTRIES:
            raise ValueError("The zip is empty or has too many files.")
        sources: dict[str, str] = {}
        for info in entries:
            name = info.filename
            if not FILENAME.match(name) or name in RESERVED_MODULES:
                raise ValueError(f"Unsupported file in zip: {name}")
            if info.file_size > MAX_BODY:
                raise ValueError(f"{name} is too large.")
            sources[name] = archive.read(info).decode("utf-8")
    DIALOGS_DIR.mkdir(exist_ok=True)
    ensure_runtime_support()
    written, skipped = [], []
    for name, source in sources.items():
        target = DIALOGS_DIR / name
        if target.exists() and not overwrite:
            skipped.append(name)
            continue
        target.write_text(source, encoding="utf-8", newline="\n")
        written.append(name)
    return {"written": written, "skipped": skipped}


# --- Saved designer projects (local dialogs folder) ---
def ensure_projects_dir() -> Path:
    """Create the local dialogs folder on first use and return it."""
    PROJECTS_DIR.mkdir(exist_ok=True)
    return PROJECTS_DIR


def project_path(name: str) -> Path:
    """Resolve a project file name inside PROJECTS_DIR, rejecting anything that could escape the folder."""
    if not PROJECT_NAME.match(name) or any(bad in name for bad in ("/", "\\", "..", "\0")):
        raise ValueError("Invalid project file name.")
    target = PROJECTS_DIR / name
    if target.resolve().parent != PROJECTS_DIR.resolve():
        raise ValueError("Invalid project file name.")
    return target


def list_projects() -> dict:
    """List the saved projects newest first, with each dialog's title when the file parses."""
    folder = ensure_projects_dir()
    projects = []
    for path in folder.glob("*.hvdialog*.json"):
        if not PROJECT_NAME.match(path.name):
            continue
        title = path.stem
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            document = loaded.get("document") if isinstance(loaded, dict) else None
            found = document.get("title") if isinstance(document, dict) else None
            if isinstance(found, str) and found.strip():
                title = found
        except (OSError, ValueError):
            pass
        projects.append({"name": path.name, "title": title, "modified": path.stat().st_mtime})
    projects.sort(key=lambda project: project["modified"], reverse=True)
    return {"dir": str(folder.resolve()), "projects": projects}


# --- Saved designer themes (local themes folder) ---
def ensure_themes_dir() -> Path:
    """Create the local themes folder on first use and return it."""
    THEMES_DIR.mkdir(exist_ok=True)
    return THEMES_DIR


def theme_path(name: str) -> Path:
    """Resolve a theme file inside THEMES_DIR, rejecting names that can escape the folder."""
    if not THEME_NAME.fullmatch(name) or any(bad in name for bad in ("/", "\\", "..", "\0")):
        raise ValueError("Invalid theme file name.")
    target = THEMES_DIR / name
    if target.resolve().parent != THEMES_DIR.resolve():
        raise ValueError("Invalid theme file name.")
    return target


def validate_theme(content: object) -> dict:
    """Enforce the small portable theme schema before saving templates from the browser."""
    if not isinstance(content, dict) or content.get("format") != THEME_FORMAT or type(content.get("version")) is not int or content.get("version") != 1:
        raise ValueError("Unsupported theme template format.")
    colors = content.get("colors")
    # Only the canvas background may be "transparent" (a clear canvas); every other color stays six-digit hex.
    if not isinstance(colors, dict) or not THEME_COLORS <= set(colors) <= THEME_COLORS | THEME_OPTIONAL_COLORS or any(
        not isinstance(value, str) or not (HEX_COLOR.fullmatch(value) or (key == "appBackground" and value == "transparent"))
        for key, value in colors.items()
    ):
        raise ValueError("Theme colors must be six-digit hex values; only appBackground may be \"transparent\".")
    logo = content.get("logo", "")
    if not isinstance(logo, str):
        raise ValueError("Invalid theme logo.")
    if logo:
        match = LOGO_DATA.fullmatch(logo)
        if not match or len(match.group(2)) * 3 // 4 > MAX_LOGO_BYTES:
            raise ValueError("Theme logo must be a supported image up to 2 MB.")
    return content


def list_themes() -> dict:
    """List saved JSON theme templates newest first for the Theme Designer modal."""
    folder = ensure_themes_dir()
    themes = [{"name": path.name, "modified": path.stat().st_mtime} for path in folder.glob("*.json") if path.is_file()]
    themes.sort(key=lambda theme: theme["modified"], reverse=True)
    return {"dir": str(folder.resolve()), "themes": themes}


# --- User settings (default folders) ---
# Built-in defaults, kept so a setting can be reset and the UI can show what "default" means.
DEFAULT_FOLDERS = {"scriptsDir": DIALOGS_DIR, "dialogsDir": PROJECTS_DIR, "themesDir": THEMES_DIR}
SETTINGS_FILE = Path(__file__).resolve().parents[1] / "settings.json"
# Child process source: tkinter must own the main thread of its process, so the picker never runs inside the server.
FOLDER_PICKER = (
    "import sys, tkinter\n"
    "from tkinter import filedialog\n"
    "root = tkinter.Tk(); root.withdraw(); root.attributes('-topmost', True)\n"
    "sys.stdout.write(filedialog.askdirectory(initialdir=sys.argv[1], title=sys.argv[2], mustexist=False, parent=root))\n"
)


def effective_folders() -> dict:
    """The folders in use right now, as strings keyed by setting name."""
    return {"scriptsDir": str(DIALOGS_DIR), "dialogsDir": str(PROJECTS_DIR), "themesDir": str(THEMES_DIR)}


def apply_folders(chosen: dict) -> None:
    """Point the scripts, dialogs and themes folders at the chosen paths; a missing key keeps the built-in default."""
    global DIALOGS_DIR, PROJECTS_DIR, THEMES_DIR
    DIALOGS_DIR = Path(chosen.get("scriptsDir") or DEFAULT_FOLDERS["scriptsDir"])
    PROJECTS_DIR = Path(chosen.get("dialogsDir") or DEFAULT_FOLDERS["dialogsDir"])
    THEMES_DIR = Path(chosen.get("themesDir") or DEFAULT_FOLDERS["themesDir"])


def load_settings() -> None:
    """Apply the folders saved in settings.json at startup; a missing or unreadable file keeps the defaults."""
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(saved, dict):
        apply_folders({key: saved[key] for key in DEFAULT_FOLDERS if isinstance(saved.get(key), str) and Path(saved[key]).is_absolute()})


def save_settings(payload: dict) -> dict:
    """Validate the three folders (absolute, creatable, a directory), apply them and persist them. Nothing is moved."""
    chosen: dict[str, Path] = {}
    for key in DEFAULT_FOLDERS:
        text = payload.get(key)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Every folder needs a path.")
        folder = Path(text.strip())
        if not folder.is_absolute() or "\0" in text:
            raise ValueError(f"Use a full folder path: {text}")
        folder.mkdir(parents=True, exist_ok=True)
        if not folder.is_dir():
            raise ValueError(f"Not a folder: {text}")
        chosen[key] = folder.resolve()
    SETTINGS_FILE.write_text(json.dumps({key: str(path) for key, path in chosen.items()}, indent=2) + "\n", encoding="utf-8", newline="\n")
    apply_folders(chosen)
    return effective_folders()


def pick_folder(start: str, title: str) -> str:
    """Open a native folder picker on this machine at `start` and return the chosen path, or "" when cancelled."""
    folder = Path(start)
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    try:
        result = subprocess.run([sys.executable, "-c", FOLDER_PICKER, str(folder), title], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Could not open the folder picker: {exc}") from exc
    if result.returncode != 0:
        raise ValueError("The folder picker is not available here; type the folder path instead.")
    return str(Path(result.stdout.strip())) if result.stdout.strip() else ""


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/dialogs.zip":
            self._send_dialogs_zip()
            return
        # Project routes come before the static/embedded fallback so they work in both serving modes.
        if path == "/api/projects":
            self._list_projects()
            return
        if path.startswith("/api/projects/"):
            self._get_project(unquote(path.removeprefix("/api/projects/")))
            return
        if path == "/api/settings":
            self._reply(200, {"folders": effective_folders(), "defaults": {key: str(value) for key, value in DEFAULT_FOLDERS.items()}})
            return
        if path == "/api/themes":
            self._list_themes()
            return
        if path.startswith("/api/themes/"):
            self._get_theme(unquote(path.removeprefix("/api/themes/")))
            return
        if EMBEDDED_FILES is None:
            super().do_GET()
        else:
            self._serve_embedded(send_body=True)

    def do_DELETE(self) -> None:
        path = urlsplit(self.path).path
        if path.startswith("/api/projects/"):
            self._delete_project(unquote(path.removeprefix("/api/projects/")))
            return
        if path.startswith("/api/themes/"):
            self._delete_theme(unquote(path.removeprefix("/api/themes/")))
            return
        self._reply(404, {"error": "Not found"})

    def do_HEAD(self) -> None:
        if EMBEDDED_FILES is None:
            super().do_HEAD()
        else:
            self._serve_embedded(send_body=False)

    def _serve_embedded(self, send_body: bool) -> None:
        name = unquote(urlsplit(self.path).path).replace("\\", "/").lstrip("/") or "index.html"
        content = (EMBEDDED_FILES or {}).get(name)
        if content is None:
            self._reply(404, {"error": "Not found"})
            return
        kind = CONTENT_TYPES.get(os.path.splitext(name)[1].lower()) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if send_body:
            self.wfile.write(content)

    def _send_dialogs_zip(self) -> None:
        try:
            data = build_dialogs_zip()
        except OSError as exc:
            self._reply(400, {"error": str(exc)})
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        route = urlsplit(self.path)
        if route.path == "/api/import":
            self._import_zip(route.query == "overwrite=1")
            return
        if route.path == "/api/projects":
            self._save_project()
            return
        if route.path == "/api/themes":
            self._save_theme()
            return
        if route.path in ("/api/settings", "/api/settings/pick-folder"):
            self._settings_post(route.path.endswith("pick-folder"))
            return
        if self.path != "/api/export":
            self._reply(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            filename = str(payload["filename"])
            source = str(payload["source"])
            if not FILENAME.match(filename):
                raise ValueError("Invalid file name.")
            require_sdk_layout()
            DIALOGS_DIR.mkdir(exist_ok=True)
            ensure_runtime_support()
            target = DIALOGS_DIR / filename
            target.write_text(source, encoding="utf-8", newline="\n")
        except (KeyError, ValueError, OSError) as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, {"path": str(target)})

    def _import_zip(self, overwrite: bool) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_ZIP:
                raise ValueError("Invalid request size.")
            result = import_dialogs_zip(self.rfile.read(length), overwrite)
        except (ValueError, OSError) as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, result)

    def _list_projects(self) -> None:
        try:
            self._reply(200, list_projects())
        except OSError as exc:
            self._reply(400, {"error": str(exc)})

    def _get_project(self, name: str) -> None:
        try:
            target = project_path(name)
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
            return
        if not target.is_file():
            self._reply(404, {"error": "Not found"})
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _save_project(self) -> None:
        """Write a project into the dialogs folder, answering 409 instead of replacing one unless overwrite is set."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            target = project_path(str(payload["name"]))
            content = payload["content"]
            if not isinstance(content, dict):
                raise ValueError("Invalid project content.")
        except (KeyError, ValueError) as exc:
            self._reply(400, {"error": str(exc)})
            return
        if target.exists() and not payload.get("overwrite"):
            self._reply(409, {"error": "exists"})
            return
        try:
            ensure_projects_dir()
            target.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, {"path": str(target), "name": target.name})

    def _delete_project(self, name: str) -> None:
        try:
            target = project_path(name)
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
            return
        if not target.is_file():
            self._reply(404, {"error": "Not found"})
            return
        try:
            target.unlink()
        except OSError as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, {"deleted": target.name})

    # --- Theme API handlers ---
    def _list_themes(self) -> None:
        """Return saved theme names and the folder path for the Theme Designer."""
        try:
            self._reply(200, list_themes())
        except OSError as exc:
            self._reply(400, {"error": str(exc)})

    def _get_theme(self, name: str) -> None:
        """Read one saved theme template by its validated JSON filename."""
        try:
            target = theme_path(name)
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
            return
        if not target.is_file():
            self._reply(404, {"error": "Not found"})
            return
        try:
            content = validate_theme(json.loads(target.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            self._reply(400, {"error": f"Invalid saved theme: {exc}"})
            return
        self._reply(200, content)

    def _save_theme(self) -> None:
        """Save a validated template, refusing to replace an existing file unless overwrite is explicit."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_THEME_BYTES:
                raise ValueError("Invalid theme request size.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Invalid theme request.")
            target = theme_path(str(payload["name"]))
            content = validate_theme(payload.get("content"))
        except (KeyError, ValueError) as exc:
            self._reply(400, {"error": str(exc)})
            return
        if target.exists() and not payload.get("overwrite"):
            self._reply(409, {"error": "exists"})
            return
        try:
            ensure_themes_dir()
            target.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, {"path": str(target), "name": target.name})

    def _delete_theme(self, name: str) -> None:
        """Delete one validated theme template after the client confirms the action."""
        try:
            target = theme_path(name)
        except ValueError as exc:
            self._reply(400, {"error": str(exc)})
            return
        if not target.is_file():
            self._reply(404, {"error": "Not found"})
            return
        try:
            target.unlink()
        except OSError as exc:
            self._reply(400, {"error": str(exc)})
            return
        self._reply(200, {"deleted": target.name})

    # --- Settings API handlers ---
    def _settings_post(self, picking: bool) -> None:
        """Save the three default folders, or open the native folder picker at a given start folder."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 65536:
                raise ValueError("Invalid request size.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Invalid settings request.")
            if picking:
                self._reply(200, {"path": pick_folder(str(payload.get("start", "")), str(payload.get("title", "Choose folder")))})
            else:
                self._reply(200, {"folders": save_settings(payload)})
        except (ValueError, OSError) as exc:
            self._reply(400, {"error": str(exc)})

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    global EMBEDDED_FILES
    EMBEDDED_FILES = load_embedded_files()
    load_settings()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    handler = partial(Handler, directory=str(STATIC_DIR))
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    main()
