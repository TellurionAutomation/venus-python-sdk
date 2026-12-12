"""Discovery of the actions the SDK client sends and the response models it parses, by static analysis."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import hamilton_venus

_SOURCE_ROOT = Path(hamilton_venus.__file__).parent

# Floors well under the current counts: they only catch a path or layout change that makes the scan find (almost)
# nothing, which would otherwise pass every coverage test vacuously.
MIN_SOURCE_FILES = 140
MIN_ACTIONS = 165

# (file name, enclosing function, action_name expression or NO_ACTION_NAME) of the single send site that forwards an
# action chosen by its caller. The actions themselves are discovered at the callers; any other site with an
# unresolvable action, including a second one in the same function, fails the blind-spot guard.
NO_ACTION_NAME = "<no action_name>"
PASS_THROUGH_SENDS = frozenset(
    {
        ("teaching_commands.py", "_send_teaching", "f'teaching.1mL.{action}'"),
        ("_base_instrument_client.py", "send_command", NO_ACTION_NAME),
        ("venus_client.py", "send_command", NO_ACTION_NAME),
        ("_run_message_command_dispatcher.py", "_push_command", "action_name"),
        ("_run_message_command_dispatcher.py", "send_signal_command", "action_name"),
    }
)

_TEACHING_SENDER = ("teaching_commands.py", "_send_teaching")


def _client_source_files() -> list[Path]:
    files = sorted(_SOURCE_ROOT.rglob("*.py"))
    assert len(files) >= MIN_SOURCE_FILES, f"scanned {len(files)} files, expected {MIN_SOURCE_FILES}+"
    return files


@cache
def _parse(path: Path) -> ast.Module:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    _annotate(tree, None, None)
    return tree


def _annotate(node: ast.AST, class_name: str | None, function_name: str | None) -> None:
    """Record on every node the innermost class and function it sits in (``_class`` and ``_function``)."""
    for child in ast.iter_child_nodes(node):
        child._class = class_name  # type: ignore[attr-defined]
        child._function = function_name  # type: ignore[attr-defined]
        _annotate(
            child,
            child.name if isinstance(child, ast.ClassDef) else class_name,
            child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function_name,
        )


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


def _string_constants(nodes: Iterator[ast.AST], name: str) -> set[str]:
    """Return the string literals passed as the keyword ``name`` or bound to the module-level ``name``."""
    found: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.keyword):
            names = {node.arg}
        elif isinstance(node, ast.Assign):
            names = {target.id for target in node.targets if isinstance(target, ast.Name)}
        else:
            continue
        if name in names and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            found.add(node.value.value)
    return found


def _own_prefixes(cls: ast.ClassDef, tree: ast.Module) -> set[str]:
    """Return the ``_ACTION_PREFIX`` values a class assigns (a literal, a module constant or a factory argument)."""
    prefixes: set[str] = set()
    for statement in cls.body:
        if not (
            isinstance(statement, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_ACTION_PREFIX" for t in statement.targets)
        ):
            continue
        if isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
            prefixes.add(statement.value.value)
        elif isinstance(statement.value, ast.Name):
            prefixes |= _string_constants(ast.walk(tree), statement.value.id)
    return prefixes


@cache
def _class_tables() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (own ``_ACTION_PREFIX`` values, direct subclass names) by class name across the SDK source."""
    own: dict[str, set[str]] = {}
    subclasses: dict[str, set[str]] = {}
    for path in _client_source_files():
        tree = _parse(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                own.setdefault(node.name, set()).update(_own_prefixes(node, tree))
                for base in node.bases:
                    if isinstance(base, ast.Name):
                        subclasses.setdefault(base.id, set()).add(node.name)
    return own, subclasses


def _class_prefixes(class_name: str, seen: frozenset[str] = frozenset()) -> set[str]:
    """Return the prefixes ``self._ACTION_PREFIX`` can have inside a class.

    A class that assigns a prefix uses its own. One that only declares it (an abstract base) takes the prefixes of
    its subclasses.
    """
    own, subclasses = _class_tables()
    if own.get(class_name):
        return own[class_name]
    return {
        prefix
        for subclass in subclasses.get(class_name, ())
        if subclass not in seen
        for prefix in _class_prefixes(subclass, seen | {class_name})
    }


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
        class_name = getattr(node, "_class", None)
        prefixes = _class_prefixes(class_name) if class_name else set()
        return {f"{prefix}.{operation}" for prefix in prefixes} or None
    return None


@cache
def _teaching_prefix() -> str:
    """Return the prefix ``_send_teaching`` puts in front of its action, read from its ``action_name=`` f-string."""
    file_name, function_name = _TEACHING_SENDER
    tree = _parse(_SOURCE_ROOT / "mixins" / file_name)
    for function in _functions(tree):
        if function.name != function_name:
            continue
        first_parameter = function.args.args[1].arg
        for node in _own_nodes(function):
            if not (isinstance(node, ast.keyword) and node.arg == "action_name"):
                continue
            if isinstance(node.value, ast.JoinedStr) and len(node.value.values) == 2:
                head, tail = node.value.values
                if (
                    isinstance(head, ast.Constant)
                    and isinstance(head.value, str)
                    and isinstance(tail, ast.FormattedValue)
                    and isinstance(tail.value, ast.Name)
                    and tail.value.id == first_parameter
                ):
                    return head.value
    raise AssertionError(f"{file_name}:{function_name} no longer builds action_name as f\"<prefix>{{action}}\"")


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return call.func.id
    return None


def _resolve_call(call: ast.Call) -> set[str] | None:
    """Return the actions sent by a call carrying ``action_name=`` or a ``_send_teaching`` call, else None."""
    for keyword in call.keywords:
        if keyword.arg == "action_name":
            return _resolve_action_expr(keyword.value)
    if _call_name(call) == "_send_teaching" and call.args:
        first = call.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return {f"{_teaching_prefix()}{first.value}"}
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
        if not isinstance(node, ast.Call):
            continue
        if _call_name(node) == "_typed" and node.args and _is_response_model(node.args[0]):
            return True
        if not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "_parse_response" and node.args and _is_response_model(node.args[0]):
            return True
        if node.func.attr == "model_validate" and _is_response_model(node.func.value):
            return True
    return False


def client_command_actions() -> set[str]:
    """Return every action name the SDK client sends."""
    actions = {action for path in _client_source_files() for action in _nodes_actions(ast.walk(_parse(path)))}
    assert len(actions) >= MIN_ACTIONS, f"discovered only {len(actions)} actions, expected {MIN_ACTIONS}+"
    return actions


def response_parsed_actions() -> set[str]:
    """Return the actions whose sending function parses the reply into a typed response model."""
    actions: set[str] = set()
    for path in _client_source_files():
        for function in _functions(_parse(path)):
            if _parses_response_model(_own_nodes(function)):
                actions |= _nodes_actions(_own_nodes(function))
    return actions


def unresolved_sends() -> list[str]:
    """Return ``file:line (function)`` for every send whose action discovery cannot resolve.

    Any call passing ``action_name=`` counts, whichever callee receives it, as do ``send_command`` calls without it
    and ``_send_teaching`` calls.
    """
    unresolved: set[str] = set()
    passed_through: set[tuple[str, str | None, str]] = set()
    for path in _client_source_files():
        for call in ast.walk(_parse(path)):
            if not isinstance(call, ast.Call):
                continue
            sends = (
                any(keyword.arg == "action_name" for keyword in call.keywords)
                or _call_name(call) in {"send_command", "_send_teaching"}
            )
            if not sends or _resolve_call(call) is not None:
                continue
            function_name = getattr(call, "_function", None)
            action_expr = next(
                (ast.unparse(keyword.value) for keyword in call.keywords if keyword.arg == "action_name"),
                NO_ACTION_NAME,
            )
            site = (path.name, function_name, action_expr)
            if site in PASS_THROUGH_SENDS and site not in passed_through:
                passed_through.add(site)
            else:
                unresolved.add(f"{path.name}:{call.lineno} ({function_name})")
    return sorted(unresolved)
