"""Where Studio connects: automatic, the local MCP, a direct MCP, or an MCP hub (and which of its spokes).

The choice lives in data/settings.json; bearer tokens are kept encrypted, one file per server URL, and
are never sent to the page (only a hint of the last four characters).
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

from backend.config import BackendConfig
from backend.secret_store import SecretStore

MODES = ("auto", "local", "spoke", "hub")


def normalize_mcp_url(value: str) -> str:
    """'' or an http(s) MCP endpoint; a bare host or host:port gets the servers' default port 8000 and path /mcp."""
    value = (value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = f"http://{value}"
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter the server's address, for example http://instrument-pc:8000/mcp.")
    netloc = parsed.netloc if parsed.port else f"{parsed.netloc}:8000"
    path = parsed.path.rstrip("/") or "/mcp"
    return f"{parsed.scheme}://{netloc}{path}"


def origin_of(url: str) -> str:
    """scheme://host:port of an MCP URL (where /ping and /api/status.json live)."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


@dataclass
class ConnectionSettings:
    mode: str = "auto"
    spoke_url: str = ""
    hub_url: str = ""
    hub_spoke: str = ""


class ConnectionStore:
    def __init__(self, config: BackendConfig) -> None:
        self._config = config
        self._lock = threading.Lock()

    # -- settings -------------------------------------------------------------------------------

    def load(self) -> ConnectionSettings:
        try:
            data = json.loads(self._config.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        saved = data.get("connection") if isinstance(data, dict) else None
        saved = saved if isinstance(saved, dict) else {}
        settings = ConnectionSettings()
        if saved.get("mode") in MODES:
            settings.mode = saved["mode"]
        for key in ("spoke_url", "hub_url", "hub_spoke"):
            if isinstance(saved.get(key), str):
                setattr(settings, key, saved[key])
        return settings

    def save(self, **changes: Any) -> ConnectionSettings:
        """Update some settings; URLs are normalized and a bad value raises ValueError."""
        with self._lock:
            settings = self.load()
            for key, value in changes.items():
                if value is None:
                    continue
                if key == "mode":
                    if value not in MODES:
                        raise ValueError(f"Unknown connection mode '{value}'.")
                elif key in ("spoke_url", "hub_url"):
                    value = normalize_mcp_url(str(value))
                elif key != "hub_spoke":
                    continue
                setattr(settings, key, value)
            path = self._config.settings_file
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                data = {}
            data["connection"] = asdict(settings)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return settings

    # -- tokens ---------------------------------------------------------------------------------

    def _token_store(self, url: str) -> SecretStore:
        digest = hashlib.sha256(normalize_mcp_url(url).encode()).hexdigest()[:20]
        return SecretStore(self._config.data_dir / "tokens" / f"{digest}.bin")

    def token(self, url: str) -> str | None:
        return self._token_store(url).get() if url else None

    def token_hint(self, url: str) -> str | None:
        return self._token_store(url).hint() if url else None

    def set_token(self, url: str, token: str) -> None:
        self._token_store(url).set(token)

    def clear_token(self, url: str) -> None:
        self._token_store(url).clear()
