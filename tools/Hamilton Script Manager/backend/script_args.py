"""Command-line arguments of a script: find them without running it, and turn the values
chosen in the UI into the ``sys.argv`` the script is started with.

Detection reads the script's source with ``ast`` -- nothing in it is executed -- and looks for
``argparse`` calls (``ArgumentParser(...)`` and ``<parser>.add_argument(...)``). Only literal values
can be read that way: a ``choices=`` or ``default=`` that is a module-level constant assigned a
literal is resolved too, anything else is simply left out (the argument then shows as a plain text
box). Scripts that build their parser with ``add_subparsers`` or read ``sys.argv`` by hand cannot be
described field by field, so they are reported as ``uses_argv`` and the UI offers a free-form
"other arguments" box.

Each detected argument is a JSON-friendly dict:

``dest``      key the UI sends the value under (what argparse calls the destination)
``label``     what the UI shows: the option string(s), or the positional's name / metavar
``flags``     option strings (``[]`` for a positional)
``kind``      ``flag`` (store_true / store_false / store_const), ``toggle`` (BooleanOptionalAction),
              ``count``, ``choice``, ``number`` or ``text``
``help``      the argument's help text, with ``%(default)s`` filled in when the default is known
``choices``   allowed values as strings (``choice`` kind), else ``None``
``default``   the default as a string / bool / int, or ``None``
``required``  an option with ``required=True``, or a positional that must be given
``multiple``  takes several values (``nargs`` of ``*`` / ``+`` / N, or ``action="append"``)
``number_type`` ``"int"`` or ``"float"`` for the ``number`` kind
``positional`` no option string
"""

from __future__ import annotations

import ast
import shlex
from typing import Any

__all__ = ["ArgumentError", "detect_arguments", "build_argv", "argv_for_run"]

_UNKNOWN = object()  # a node whose value is not a literal we can read

_FLAG_ACTIONS = {"store_true", "store_false", "store_const", "append_const"}
_SKIPPED_ACTIONS = {"help", "version"}
_MAX_COUNT = 20
_MAX_ARGUMENTS = 60


class ArgumentError(ValueError):
    """The values chosen for a run are not valid for the script's arguments."""


# -- detection --------------------------------------------------------------------------------


def _module_constants(tree: ast.Module) -> dict[str, Any]:
    """Top-level ``NAME = <literal>`` assignments, so ``choices=MODES`` can be resolved."""
    constants: dict[str, Any] = {}
    for node in tree.body:
        target = value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and value is not None:
            try:
                constants[target.id] = ast.literal_eval(value)
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                continue
    return constants


def _literal(node: ast.AST | None, constants: dict[str, Any]) -> Any:
    if node is None:
        return _UNKNOWN
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        pass
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    return _UNKNOWN


def _name_of(node: ast.AST | None) -> str | None:
    """``int`` / ``argparse.BooleanOptionalAction`` -> ``"int"`` / ``"BooleanOptionalAction"``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _as_text(value: Any) -> str | None:
    """A default / choice as the text a user would type, or None for things that have none."""
    if value is None or value is _UNKNOWN or isinstance(value, (dict, set, bytes)):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return " ".join(str(item) for item in value)
    return str(value)


def _spec_from_call(call: ast.Call, constants: dict[str, Any]) -> dict[str, Any] | None:
    names = [_literal(arg, constants) for arg in call.args]
    if not names or not all(isinstance(name, str) for name in names):
        return None
    kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg}

    flags = [name for name in names if name.startswith("-")]
    positional = not flags

    action_node = kwargs.get("action")
    action = _literal(action_node, constants)
    if action is _UNKNOWN:
        action = _name_of(action_node)  # argparse.BooleanOptionalAction
    if action in _SKIPPED_ACTIONS:
        return None

    dest = _literal(kwargs.get("dest"), constants)
    if not isinstance(dest, str):
        if positional:
            dest = names[0]
        else:
            longs = [flag for flag in flags if flag.startswith("--")]
            dest = (longs[0] if longs else flags[0]).lstrip("-").replace("-", "_")

    nargs = _literal(kwargs.get("nargs"), constants)
    nargs = None if nargs is _UNKNOWN else nargs
    multiple = action == "append" or nargs in ("*", "+") or (isinstance(nargs, int) and nargs > 1)

    default = _literal(kwargs.get("default"), constants)
    default_known = default is not _UNKNOWN
    if default is _UNKNOWN:
        default = None

    type_name = _name_of(kwargs.get("type"))
    number_type = type_name if type_name in ("int", "float") else None

    choices_raw = _literal(kwargs.get("choices"), constants)
    choices = None
    if isinstance(choices_raw, (list, tuple, set, frozenset, range)):
        choices = [str(choice) for choice in choices_raw]

    if action in _FLAG_ACTIONS:
        kind = "flag"
    elif action == "count":
        kind = "count"
    elif action == "BooleanOptionalAction":
        kind = "toggle"
    elif choices and not multiple:
        kind = "choice"
    elif number_type and not multiple:
        kind = "number"
    else:
        kind = "text"

    required = _literal(kwargs.get("required"), constants)
    if positional:
        required = nargs not in ("?", "*") and not (default_known and default is not None)
    else:
        required = required is True

    metavar = _literal(kwargs.get("metavar"), constants)
    if isinstance(metavar, (list, tuple)) and metavar:
        metavar = metavar[0]
    label = " / ".join(flags) if flags else (metavar if isinstance(metavar, str) else names[0])

    help_text = _literal(kwargs.get("help"), constants)
    help_text = help_text if isinstance(help_text, str) and help_text != "==SUPPRESS==" else ""
    shown_default = _as_text(default) if default_known else None
    help_text = help_text.replace("%(default)s", shown_default or "").replace("%%", "%")

    if kind == "flag":
        default_value: Any = False  # a flag is only passed when ticked
    elif kind == "toggle":
        default_value = default is True
    elif kind == "count":
        default_value = default if isinstance(default, int) and not isinstance(default, bool) else 0
    else:
        default_value = _as_text(default)

    return {
        "dest": dest,
        "label": label,
        "flags": flags,
        "kind": kind,
        "help": help_text.strip(),
        "choices": choices if kind == "choice" else None,
        "default": default_value,
        "required": bool(required),
        "multiple": bool(multiple),
        "number_type": number_type if kind == "number" else None,
        "positional": positional,
        "action": action if isinstance(action, str) else None,
    }


def detect_arguments(source: str) -> dict[str, Any]:
    """Describe the command-line arguments a script takes, without running it.

    Returns ``{"arguments": [spec, ...], "uses_argv": bool}``; see the module docstring.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {"arguments": [], "uses_argv": False}

    constants = _module_constants(tree)
    has_parser = has_subparsers = reads_argv = False
    add_calls: list[ast.Call] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "argv" and _name_of(node.value) == "sys":
            reads_argv = True
        elif isinstance(node, ast.Call):
            name = _name_of(node.func)
            if name == "ArgumentParser":
                has_parser = True
            elif name in ("add_subparsers", "add_parser"):
                has_subparsers = True
            elif name == "add_argument" and isinstance(node.func, ast.Attribute):
                add_calls.append(node)

    if has_parser and not has_subparsers:
        add_calls.sort(key=lambda call: (call.lineno, call.col_offset))
        specs: list[dict[str, Any]] = []
        seen: set[str] = set()
        for call in add_calls:
            spec = _spec_from_call(call, constants)
            if spec is not None and spec["dest"] not in seen:
                seen.add(spec["dest"])
                specs.append(spec)
        return {"arguments": specs[:_MAX_ARGUMENTS], "uses_argv": reads_argv or bool(specs)}
    return {"arguments": [], "uses_argv": reads_argv or has_parser}


# -- building argv ----------------------------------------------------------------------------


def _split(text: str) -> list[str]:
    """Split a typed argument string like a shell, keeping Windows backslashes."""
    try:
        tokens = shlex.split(text, posix=False)
    except ValueError as exc:  # unbalanced quote
        raise ArgumentError(f"Could not read the arguments: {exc}.") from exc
    return [token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'" else token for token in tokens]


def _flag(spec: dict[str, Any]) -> str:
    longs = [flag for flag in spec["flags"] if flag.startswith("--")]
    return longs[0] if longs else spec["flags"][0]


def _check_choice_and_type(spec: dict[str, Any], value: str) -> None:
    label = spec["label"]
    if spec["kind"] == "choice" and value not in (spec["choices"] or []):
        raise ArgumentError(f"{label}: choose one of {', '.join(spec['choices'] or [])}.")
    if spec["kind"] == "number" or spec["number_type"]:
        try:
            float(value) if spec["number_type"] == "float" else int(value)
        except ValueError:
            kind = "a number" if spec["number_type"] == "float" else "a whole number"
            raise ArgumentError(f"{label}: {value!r} is not {kind}.") from None


def build_argv(arguments: list[dict[str, Any]], values: dict[str, Any] | None, extra: str = "") -> list[str]:
    """The ``sys.argv[1:]`` for a run: positionals first, then options, then the free-form ``extra``.
    (Positionals go first so a multi-value option such as ``--wells A1 B2`` cannot swallow them.)

    ``values`` maps a spec's ``dest`` to what the UI collected: a bool for ``flag`` / ``toggle``, an
    int for ``count``, text for everything else. An option left at its default (or empty) is not
    passed, so the script behaves as if it had been started without it. Raises ``ArgumentError``
    for a missing required argument, a value outside ``choices`` or a number that is not one.
    """
    values = values or {}
    options: list[str] = []
    positionals: list[str] = []

    for spec in arguments:
        value = values.get(spec["dest"])
        kind, label = spec["kind"], spec["label"]

        if kind == "flag":
            if value is True:
                options.append(_flag(spec))
            continue
        if kind == "toggle":
            if isinstance(value, bool) and value != bool(spec["default"]):
                flag = _flag(spec)
                options.append(flag if value else "--no-" + flag[2:])
            continue
        if kind == "count":
            try:
                times = max(0, min(int(value or 0), _MAX_COUNT))
            except (TypeError, ValueError):
                raise ArgumentError(f"{label}: enter a whole number.") from None
            options.extend([_flag(spec)] * times)
            continue

        text = "" if value is None else str(value).strip()
        if not text:
            if spec["required"]:
                raise ArgumentError(f"{label} is required.")
            continue
        tokens = _split(text) if spec["multiple"] else [text]
        for token in tokens:
            _check_choice_and_type(spec, token)

        if spec["positional"]:
            positionals.extend(tokens)
        elif text == spec["default"] and not spec["required"]:
            continue  # unchanged from the script's own default
        else:
            flag = _flag(spec)
            if spec["multiple"]:
                options.append(flag)
                options.extend(tokens)
            elif flag.startswith("--"):
                options.append(f"{flag}={tokens[0]}")
            else:
                options.extend([flag, tokens[0]])

    return positionals + options + (_split(extra) if extra and extra.strip() else [])


def argv_for_run(source: str, values: dict[str, Any] | None, extra: str = "") -> list[str]:
    """``build_argv`` against the arguments detected in ``source`` (what the run will execute)."""
    return build_argv(detect_arguments(source)["arguments"], values, extra)
