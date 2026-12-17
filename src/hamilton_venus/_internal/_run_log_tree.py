"""Rebuild the section tree from a flat run log.

This module is internal; :func:`build_section_tree` is exported from ``hamilton_venus``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def build_section_tree(log: Mapping[str, Any]) -> dict[str, Any]:
    """Nest the sections and SDK commands of a run log.

    *log* is a parsed run log ``.json`` (finalized or recovered). Returns a
    JSON-serializable dict describing the run, whose ``children`` are sections
    (``"type": "section"``, with ``children`` of their own) and SDK commands
    (``"type": "command"``, each request merged with its response).

    A section without a ``section_end`` (the process was killed) has status
    ``"incomplete"``, and a command without a response ``"no_response"``. A
    command belongs to the most recently opened section that is still open.
    Damaged entries are skipped or filled in, never an error.
    """
    root: dict[str, Any] = {
        key: log.get(key) for key in ("session_id", "run_guid", "method_name", "script_name", "started_at", "ended_at")
    }
    # A recovered log has no reason: the session never ended properly.
    reason = log.get("reason")
    root["status"] = {"normal": "completed", "error": "failed"}.get(str(reason), "incomplete")
    root["children"] = []

    sections: dict[int, dict[str, Any]] = {}
    open_ids: list[int] = []
    commands: dict[str, dict[str, Any]] = {}

    def siblings(parent_id: Any) -> list[Any]:
        parent = sections.get(parent_id) if isinstance(parent_id, int) else None
        children: list[Any] = parent["children"] if parent is not None else root["children"]
        return children

    entries = log.get("log")
    for entry in entries if isinstance(entries, list) else []:
        payload = entry.get("payload") if isinstance(entry, dict) else None
        if not isinstance(payload, dict):
            continue
        kind, timestamp = entry.get("type"), entry.get("timestamp")

        if kind in ("section_start", "section_end"):
            section_id = payload.get("section_id")
            if not isinstance(section_id, int):
                continue
            section = sections.get(section_id)
            if section is None:  # its start, or an end whose start entry is damaged
                section = {
                    "type": "section",
                    "section_id": section_id,
                    "name": payload.get("name"),
                    "status": "incomplete",
                    "start_time": timestamp if kind == "section_start" else None,
                    "end_time": None,
                    "children": [],
                }
                siblings(payload.get("parent_id")).append(section)
                sections[section_id] = section
                if kind == "section_start":
                    if "metadata" in payload:
                        section["metadata"] = payload["metadata"]
                    open_ids.append(section_id)
            if kind == "section_end":
                section["status"] = payload.get("status")
                section["end_time"] = timestamp
                section["duration_seconds"] = payload.get("duration_seconds")
                if payload.get("error_type"):
                    section["error"] = {
                        "type": payload["error_type"],
                        "message": payload.get("error_message"),
                        "traceback": payload.get("traceback"),
                    }
                if section_id in open_ids:
                    open_ids.remove(section_id)

        elif kind == "command_request":
            command = {
                "type": "command",
                "timestamp": timestamp,
                "command": payload.get("action_name"),
                "status": "no_response",
                "parameters": payload.get("parameters"),
            }
            siblings(open_ids[-1] if open_ids else None).append(command)
            command_id = payload.get("command_id")
            if isinstance(command_id, str):
                commands[command_id] = command

        elif kind == "command_response":
            response_id = payload.get("id")
            matched = commands.get(response_id) if isinstance(response_id, str) else None
            if matched is not None:
                ok = payload.get("returnCode") == 0 and payload.get("returnStatus") == "Success"
                matched["status"] = "completed" if ok else "failed"
                matched["end_time"] = timestamp
                matched["return_parameters"] = payload.get("returnParameters")

    return root
