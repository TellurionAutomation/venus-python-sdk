"""Discovery of the actions the SDK client sends and the response models it parses, by static analysis."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

_SOURCE_ROOT = Path(__file__).parents[2] / "src" / "hamilton_venus"
_CHANNEL_PREFIXES = ("channels.1mL", "channels.5mL", "channels.MagPip")


def _client_source_files() -> list[Path]:
    return [*(_SOURCE_ROOT / "mixins").glob("*.py"), *(_SOURCE_ROOT / "devices").glob("*_commands.py")]


def _functions(path: Path) -> Iterator[ast.FunctionDef]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef):
            yield node


def _is_prefix_fstring(node: ast.expr) -> str | None:
    """Return the operation of ``f"{self._ACTION_PREFIX}.<operation>"``, else None."""
    if not isinstance(node, ast.JoinedStr) or len(node.values) != 2:
        return None
    head, tail = node.values
    if (
        isinstance(head, ast.FormattedValue)
        and isinstance(head.value, ast.Attribute)
        and head.value.attr == "_ACTION_PREFIX"
        and isinstance(tail, ast.Constant)
        and isinstance(tail.value, str)
        and tail.value.startswith(".")
    ):
        return tail.value[1:]
    return None


def _function_actions(function: ast.FunctionDef) -> set[str]:
    actions: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.keyword) and node.arg == "action_name":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                actions.add(node.value.value)
            elif (operation := _is_prefix_fstring(node.value)) is not None:
                actions.update(f"{prefix}.{operation}" for prefix in _CHANNEL_PREFIXES)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_send_teaching"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            actions.add(f"teaching.1mL.{node.args[0].value}")
    return actions


def _parses_response_model(function: ast.FunctionDef) -> bool:
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "_parse_response" and node.args:
            model = node.args[0]
        elif isinstance(func, ast.Attribute) and func.attr == "model_validate":
            model = func.value
        else:
            continue
        if isinstance(model, ast.Name) and model.id.endswith("Response") and model.id != "CommandResponse":
            return True
    return False


def client_command_actions() -> set[str]:
    """Return every action name the SDK client sends."""
    return {action for path in _client_source_files() for fn in _functions(path) for action in _function_actions(fn)}


def response_parsed_actions() -> set[str]:
    """Return the actions whose sending function parses the reply into a typed response model."""
    return {
        action
        for path in _client_source_files()
        for fn in _functions(path)
        if _parses_response_model(fn)
        for action in _function_actions(fn)
    }
