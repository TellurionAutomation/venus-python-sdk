"""Finds the MCP server Studio should use.

Nothing advertises itself, so the resolver probes addresses. A spoke answers GET /ping (unauthenticated,
and says whether it needs a token); a hub answers GET /api/status.json and lists the spokes it knows, and
its own search (GET /api/spokes/discover) finds more on the network.

Order for "auto": a direct MCP (the saved address, then this PC's ports 8000-8010), then a hub (same
places), then the local MCP, which Studio starts itself.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.connection_settings import ConnectionSettings, normalize_mcp_url, origin_of

LOCAL_PORTS = tuple(range(8000, 8011))
PROBE_TIMEOUT_S = 1.0
DISCOVER_TIMEOUT_S = 30.0  # the hub scans a subnet


@dataclass
class Target:
    kind: str  # "spoke" | "hub" | "local"
    url: str = ""
    spoke_id: str | None = None
    name: str = ""
    auth_required: bool = False
    found: bool = True
    spokes: list[dict[str, Any]] = field(default_factory=list)  # a hub's spokes
    extra: bool = False  # the address the person typed, not one found by searching

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "url": self.url, "spoke_id": self.spoke_id, "name": self.name,
                "auth_required": self.auth_required, "found": self.found, "spokes": self.spokes, "extra": self.extra}


def _get(url: str, timeout_s: float = PROBE_TIMEOUT_S) -> Any:
    try:
        response = httpx.get(url, timeout=timeout_s)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


def probe_spoke(mcp_url: str) -> Target | None:
    """A Target when an MCP spoke answers at this URL's host:port, else None."""
    data = _get(f"{origin_of(mcp_url)}/ping")
    if not isinstance(data, dict) or data.get("service") != "hamilton-venus-mcp":
        return None
    return Target("spoke", mcp_url, None, str(data.get("name") or ""), bool(data.get("auth_required")))


def probe_hub(mcp_url: str) -> Target | None:
    """A Target when an MCP hub answers at this URL's host:port, with the spokes it already knows."""
    data = _get(f"{origin_of(mcp_url)}/api/status.json")
    if not isinstance(data, dict) or "hub" not in data or not isinstance(data.get("spokes"), list):
        return None
    return Target("hub", mcp_url, None, "MCP hub", False, True, [_spoke_row(s) for s in data["spokes"]])


def _spoke_row(spoke: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(spoke.get("id", "")), "url": str(spoke.get("url", "")), "connected": bool(spoke.get("connected")),
            "session_active": bool(spoke.get("session_active")), "known": True}


def discover_hub_spokes(hub_url: str) -> list[dict[str, Any]]:
    """Spokes the hub's own network search finds (merged by the caller with the ones it already lists)."""
    data = _get(f"{origin_of(hub_url)}/api/spokes/discover", DISCOVER_TIMEOUT_S)
    rows = data.get("spokes") if isinstance(data, dict) else None
    found = []
    for item in rows if isinstance(rows, list) else []:
        if isinstance(item, dict):
            found.append({"id": str(item.get("id") or item.get("name") or ""), "url": str(item.get("url", "")),
                          "connected": False, "session_active": False, "known": bool(item.get("known") or item.get("registered"))})
    return found


def _candidates(settings: ConnectionSettings) -> list[str]:
    urls = [u for u in (settings.spoke_url, settings.hub_url) if u]
    urls += [f"http://127.0.0.1:{port}/mcp" for port in LOCAL_PORTS]
    seen: set[str] = set()
    return [u for u in urls if not (u in seen or seen.add(u))]


def resolve(settings: ConnectionSettings, local_url: str, extra: str = "") -> dict[str, Any]:
    """{"chosen": Target, "spokes": [Target], "hubs": [Target], "local": Target} -- everything that answered,
    and the one "auto" (or the explicit mode) picks. Blocking: callers run it in a worker thread."""
    local = Target("local", local_url, None, "This PC (started by Studio)")
    if settings.mode == "local":
        return {"chosen": local, "spokes": [], "hubs": [], "local": local}
    if settings.mode == "spoke" and settings.spoke_url:
        found = probe_spoke(settings.spoke_url) or Target("spoke", settings.spoke_url, None, "", False, False)
        return {"chosen": found, "spokes": [found] if found.found else [], "hubs": [], "local": local}
    if settings.mode == "hub" and settings.hub_url:
        found = probe_hub(settings.hub_url) or Target("hub", settings.hub_url, None, "MCP hub", False, False)
        found.spoke_id = settings.hub_spoke or None
        return {"chosen": found, "spokes": [], "hubs": [found] if found.found else [], "local": local}

    urls = _candidates(settings)
    if extra and extra not in urls:
        urls.insert(0, extra)
    with ThreadPoolExecutor(max_workers=min(16, len(urls) * 2 or 1)) as pool:
        spoke_jobs = [pool.submit(probe_spoke, u) for u in urls]
        hub_jobs = [pool.submit(probe_hub, u) for u in urls]
        spokes = [t for t in (j.result() for j in spoke_jobs) if t]
        hubs = [t for t in (j.result() for j in hub_jobs) if t]
    # A spoke already running at the address Studio would start its own on is the local MCP, not a direct one.
    for t in spokes:
        if t.url == local_url:
            local = t
            t.kind, t.name = "local", t.name or local.name
    for t in [*spokes, *hubs]:
        t.extra = bool(extra) and t.url == extra
    spokes = sorted((t for t in spokes if t.kind != "local"), key=lambda t: (t.url != settings.spoke_url, t.url))
    hubs.sort(key=lambda t: (t.url != settings.hub_url, t.url))
    chosen = spokes[0] if spokes else (hubs[0] if hubs else local)
    if chosen.kind == "hub":
        known = [s["id"] for s in chosen.spokes]
        chosen.spoke_id = settings.hub_spoke if settings.hub_spoke in known else (known[0] if known else None)
    return {"chosen": chosen, "spokes": spokes, "hubs": hubs, "local": local}
