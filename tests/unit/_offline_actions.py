"""Discovery of the actions the SDK client sends and the response models it parses, by static analysis."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from venus_run_planner._offline_simulation._requests import CHANNEL_ACTION_PREFIXES

_SOURCE_ROOT = Path(__file__).parents[2] / "src" / "hamilton_venus"

# (file name, enclosing function) of send sites that forward an action chosen by their caller. The actions
# themselves are discovered at the callers; any other site with an unresolvable action fails the blind-spot guard.
PASS_THROUGH_SENDS = frozenset(
    {
        ("teaching_commands.py", "_send_teaching"),
        ("_base_instrument_client.py", "send_command"),
        ("venus_client.py", "send_command"),
    }
)


def _client_source_files() -> list[Path]:
    return [
        *(_SOURCE_ROOT / "mixins").glob("*.py"),
        *(_SOURCE_ROOT / "devices").glob("*_commands.py"),
        *(_SOURCE_ROOT / "_internal").glob("*.py"),
        _SOURCE_ROOT / "venus_client.py",
    ]


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _functions(tree: ast.Module) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    """Yield the nodes of ``function`` without descending into nested functions."""
    pending: list[ast.AST] = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            pending.extend(ast.iter_child_nodes(node))


def _prefix_fstring_operation(node: ast.expr) -> str | None:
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


def _resolve_action_expr(node: ast.expr) -> set[str] | None:
    """Return the actions a ``send_command`` action expression names, or None if it cannot be resolved."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if (operation := _prefix_fstring_operation(node)) is not None:
        return {f"{prefix}.{operation}" for prefix in CHANNEL_ACTION_PREFIXES}
    return None


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return call.func.id
    return None


def _resolve_call(call: ast.Call) -> set[str] | None:
    """Return the actions sent by a ``send_command`` or ``_send_teaching`` call, or None if unresolvable."""
    name = _call_name(call)
    if name == "send_command":
        for keyword in call.keywords:
            if keyword.arg == "action_name":
                return _resolve_action_expr(keyword.value)
        return None
    if name == "_send_teaching" and call.args:
        first = call.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return {f"teaching.1mL.{first.value}"}
    return None


def _nodes_actions(nodes: Iterator[ast.AST]) -> set[str]:
    actions: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.keyword) and node.arg == "action_name":
            actions.update(_resolve_action_expr(node.value) or ())
        elif isinstance(node, ast.Call) and _call_name(node) == "_send_teaching":
            actions.update(_resolve_call(node) or ())
    return actions


def _is_response_model(node: ast.expr) -> bool:
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return name.endswith("Response") and name != "CommandResponse"


def _parses_response_model(nodes: Iterator[ast.AST]) -> bool:
    for node in nodes:
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "_parse_response" and node.args and _is_response_model(node.args[0]):
            return True
        if node.func.attr == "model_validate" and _is_response_model(node.func.value):
            return True
    return False


def client_command_actions() -> set[str]:
    """Return every action name the SDK client sends."""
    return {action for path in _client_source_files() for action in _nodes_actions(ast.walk(_parse(path)))}


def response_parsed_actions() -> set[str]:
    """Return the actions whose sending function parses the reply into a typed response model."""
    actions: set[str] = set()
    for path in _client_source_files():
        for function in _functions(_parse(path)):
            if _parses_response_model(_own_nodes(function)):
                actions |= _nodes_actions(_own_nodes(function))
    return actions


def unresolved_sends() -> list[str]:
    """Return ``file:line (function)`` for every send call whose action discovery cannot resolve."""
    unresolved: list[str] = []
    for path in _client_source_files():
        tree = _parse(path)
        sites = [(None, call) for call in ast.walk(tree) if isinstance(call, ast.Call)]
        for function in _functions(tree):
            sites.extend((function.name, call) for call in _own_nodes(function) if isinstance(call, ast.Call))
        # A call inside a function is listed twice (module walk and function walk); keep the named one.
        named = {id(call): name for name, call in sites if name is not None}
        for _, call in sites:
            if _call_name(call) not in {"send_command", "_send_teaching"} or _resolve_call(call) is not None:
                continue
            function_name = named.get(id(call))
            if (path.name, function_name) not in PASS_THROUGH_SENDS:
                unresolved.append(f"{path.name}:{call.lineno} ({function_name})")
    return sorted(set(unresolved))
