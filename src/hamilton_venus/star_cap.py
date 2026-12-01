"""Pure-Python driver for the Hamilton STAR Cap (STAR_CAP) enclosure.

Like the Heater Cooler, ODTC, Media Fill and Inheco TEC drivers, this does **not**
go through the VENUS runtime. The STAR Cap is a PC-connected enclosure for a
STAR liquid handler -- HEPA-filtered, fan-ventilated, optionally lit -- that
reports door state, fan speed/state, HEPA and pre-filter status, humidity and
temperature. The vendor library ``HSLCap.hsl`` wraps the 32-bit in-process COM
object ``HSLCap.HSLCapCOM``; this module talks to that object directly.

The public surface is
:class:`~hamilton_venus.devices.star_cap_commands.StarCapClient` (the
``star_cap_*`` methods). This module holds the stateful bits underneath: a
pluggable transport and the ``device_id -> COM port`` registry.

Addressing
----------
One vendor COM object serves every device (the HSL keeps a single
``gHSLCap_hdlCommunication`` object): ``Connect(comPort, &deviceId)`` opens one
enclosure per COM port and returns an integer device id, which every later call
threads through. So the manager owns **one** transport and maps SDK
``device_id`` values to those COM ports.

Transports
----------
``_ComStarCapTransport``
    Drives ``HSLCap.HSLCapCOM`` through the shared 32-bit COM bridge
    (:mod:`hamilton_venus._com32`): in-process on 32-bit Python, otherwise via
    the SDK's bundled 32-bit Python worker (``HAMILTON_STAR_CAP_PYTHON32`` overrides it).
``_SimStarCapTransport``
    Deterministic in-memory model of up to :data:`MAX_SIM_DEVICES` enclosures,
    used whenever ``simulate=True`` or the vendor driver isn't reachable.

``hamilton-star-cap`` (``python -m hamilton_venus.star_cap``) prints the
reachability diagnosis (``--diagnose``), tries a real activation
(``--selftest``) and applies the install-time setup (``--configure``).
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import threading
from typing import Any, Protocol, cast

from hamilton_venus import _com32
from hamilton_venus.exceptions import StarCapError

logger = logging.getLogger(__name__)

_PROGID = "HSLCap.HSLCapCOM"
_FORCE_ENABLE_ENV = "HAMILTON_STAR_CAP_FORCE_ENABLE"
_PY32_ENV = "HAMILTON_STAR_CAP_PYTHON32"

#: Where the vendor registers ``HSLCapCOM.dll`` (its COM ``CodeBase``).
_VENDOR_BIN_DIR = r"C:\Program Files (x86)\Hamilton\Bin\Hamilton HSLCap"
_VENDOR_KEY_FILES = ("HSLCapCOM.dll",)
#: The SDK ships a private 32-bit CPython here (shared by every 32-bit-COM driver).
_BUNDLED_PY32 = _com32._BUNDLED_PY32
_IS_64BIT = sys.maxsize > 2**32
_TRUTHY = {"1", "true", "yes", "on"}

#: How many enclosures the simulation transport models.
MAX_SIM_DEVICES = 8


def _driver_installed() -> bool:
    """Whether the vendor STAR Cap COM server is on disk."""
    return os.path.isfile(os.path.join(_VENDOR_BIN_DIR, _VENDOR_KEY_FILES[0]))


def _vendor_bin_report() -> str:
    """One line: which of the vendor's key files are present in the Bin folder."""
    if not os.path.isdir(_VENDOR_BIN_DIR):
        return f"vendor Bin folder not found: {_VENDOR_BIN_DIR}"
    missing = [f for f in _VENDOR_KEY_FILES if not os.path.isfile(os.path.join(_VENDOR_BIN_DIR, f))]
    if missing:
        return f"missing from {_VENDOR_BIN_DIR}: {', '.join(missing)}"
    return f"all key vendor files present in {_VENDOR_BIN_DIR}"


def _force_enabled() -> bool:
    return os.environ.get(_FORCE_ENABLE_ENV, "").strip().lower() in _TRUTHY


def find_python32() -> str | None:
    """A 32-bit Python able to host the vendor COM worker (see
    :func:`hamilton_venus._com32.find_python32`)."""
    return _com32.find_python32(_PY32_ENV)


def star_cap_available() -> bool:
    """Whether the vendor STAR Cap COM driver is usable **from this process**.

    ``True`` when ``HAMILTON_STAR_CAP_FORCE_ENABLE`` is set, or when the vendor driver is
    installed *and* its 32-bit COM object is reachable: this interpreter is
    32-bit, or a 32-bit Python exists for the worker bridge. Otherwise ``False``
    and the driver falls back to simulation. Never raises.
    """
    try:
        if _force_enabled():
            return True
        if sys.platform != "win32" or not _driver_installed():
            return False
        if not _IS_64BIT:
            return True
        return find_python32() is not None
    except Exception:
        return False


def star_cap_com_diagnosis() -> str:
    """A human-readable one-liner on why the vendor COM transport is / isn't usable."""
    if sys.platform != "win32":
        return "not Windows: the vendor STAR Cap COM transport is unavailable."
    if not _driver_installed():
        return f"Hamilton STAR Cap driver not installed ({_vendor_bin_report()})."
    if not _IS_64BIT:
        return f"{_PROGID} is reachable in-process (32-bit Python)."
    py32 = find_python32()
    if py32:
        via = "bundled" if os.path.normcase(py32) == os.path.normcase(_BUNDLED_PY32) else py32
        return f"{_PROGID} is 32-bit; bridging through 32-bit Python ({via})."
    return (
        f"{_PROGID} is 32-bit and this Python is 64-bit, with no 32-bit Python for "
        f"the worker bridge. Reinstall the SDK (it bundles one), install a 32-bit "
        f"Python, set {_PY32_ENV}, or use simulate=True."
    )


def _fix_interop_bool(value: object) -> bool:
    """Normalise a COM boolean: ``win32com`` may hand back ``-1`` for True."""
    if isinstance(value, bool):
        return value
    try:
        return int(cast(Any, value)) != 0
    except (TypeError, ValueError):
        return bool(value)


class _StarCapTransport(Protocol):
    """One method per real ``gHSLCap_hdlCommunication`` COM operation."""

    def connect(self, com_port: int) -> int: ...
    def abort_remote_control(self, device_id: int) -> None: ...
    def disconnect(self, device_id: int) -> None: ...
    def get_door_state(self, device_id: int) -> bool: ...
    def get_fan_speed(self, device_id: int) -> int: ...
    def get_fan_state(self, device_id: int) -> bool: ...
    def get_hepa_filter_status(self, device_id: int) -> str: ...
    def get_humidity(self, device_id: int) -> float: ...
    def get_last_error_message(self, device_id: int) -> str: ...
    def get_light_state(self, device_id: int) -> int: ...
    def get_prefilter_status(self, device_id: int) -> str: ...
    def get_temperature(self, device_id: int) -> str: ...
    def set_fan_speed(self, device_id: int, fan_speed: int) -> None: ...
    def set_fan_state(self, device_id: int, fan_state: bool) -> None: ...
    def set_light_state(self, device_id: int, light_state: bool) -> None: ...


# --------------------------------------------------------------------------- #
# Simulation transport                                                         #
# --------------------------------------------------------------------------- #


class _SimDeviceState:
    """Per-device simulated state."""

    __slots__ = ("com_port", "door_state", "fan_speed", "fan_state", "humidity", "last_error", "light_state")

    def __init__(self, com_port: int) -> None:
        self.com_port = com_port
        self.door_state = False
        self.fan_speed = 50
        self.fan_state = False
        self.humidity = 45.0
        self.last_error = ""
        self.light_state = 0


class _SimStarCapTransport:
    """Deterministic in-memory STAR Cap used for tests, demos and offline runs."""

    HEPA_FILTER_STATUS = "OK"
    PREFILTER_STATUS = "OK"
    TEMPERATURE = "22.0"

    def __init__(self) -> None:
        self._devices: dict[int, _SimDeviceState] = {}
        self._next_id = 1

    def _device(self, device_id: int) -> _SimDeviceState:
        try:
            return self._devices[device_id]
        except KeyError:
            raise StarCapError(f"unknown STAR_CAP device_id {device_id}") from None

    def connect(self, com_port: int) -> int:
        if len(self._devices) >= MAX_SIM_DEVICES:
            raise StarCapError(f"simulation supports at most {MAX_SIM_DEVICES} STAR_CAP devices")
        device_id = self._next_id
        self._next_id += 1
        self._devices[device_id] = _SimDeviceState(com_port)
        return device_id

    def abort_remote_control(self, device_id: int) -> None:
        self._device(device_id)

    def disconnect(self, device_id: int) -> None:
        self._device(device_id)
        del self._devices[device_id]

    def get_door_state(self, device_id: int) -> bool:
        return self._device(device_id).door_state

    def get_fan_speed(self, device_id: int) -> int:
        return self._device(device_id).fan_speed

    def get_fan_state(self, device_id: int) -> bool:
        return self._device(device_id).fan_state

    def get_hepa_filter_status(self, device_id: int) -> str:
        self._device(device_id)
        return self.HEPA_FILTER_STATUS

    def get_humidity(self, device_id: int) -> float:
        return self._device(device_id).humidity

    def get_last_error_message(self, device_id: int) -> str:
        return self._device(device_id).last_error

    def get_light_state(self, device_id: int) -> int:
        return self._device(device_id).light_state

    def get_prefilter_status(self, device_id: int) -> str:
        self._device(device_id)
        return self.PREFILTER_STATUS

    def get_temperature(self, device_id: int) -> str:
        self._device(device_id)
        return self.TEMPERATURE

    def set_fan_speed(self, device_id: int, fan_speed: int) -> None:
        self._device(device_id).fan_speed = int(fan_speed)

    def set_fan_state(self, device_id: int, fan_state: bool) -> None:
        self._device(device_id).fan_state = bool(fan_state)

    def set_light_state(self, device_id: int, light_state: bool) -> None:
        self._device(device_id).light_state = int(bool(light_state))


# --------------------------------------------------------------------------- #
# COM-interop transport                                                        #
# --------------------------------------------------------------------------- #


def _candidate_backends() -> list[object]:
    """The backend to use for creating the vendor COM object: in-process on
    32-bit Python, otherwise the 32-bit worker bridge."""
    return _com32.candidate_backends(
        progid=_PROGID,
        bin_dirs=[_VENDOR_BIN_DIR],
        tl_bin_dir=_VENDOR_BIN_DIR,
        private_host="star_cap",
        env_vars=(_PY32_ENV,),
        error_cls=StarCapError,
        diagnosis=star_cap_com_diagnosis(),
    )


class _ComStarCapTransport:
    """Drives the vendor ``HSLCap.HSLCapCOM`` object.

    Chooses a backend lazily on first call: in-process (32-bit Python), else a
    32-bit subprocess worker (:mod:`hamilton_venus._com32_worker`). Output
    ``variable&`` parameters come back appended to the return value;
    :meth:`_call` normalises that and treats a non-zero leading return code as a
    failure, adding the vendor's ``GetLastErrorMessage`` text when it can.
    """

    def __init__(self, backend: object | None = None) -> None:
        self._backend: object | None = backend
        self._candidates: list[object] = [] if backend is not None else _candidate_backends()

    @staticmethod
    def _split(result: object) -> tuple[int, list[Any]]:
        if isinstance(result, (tuple, list)):
            code = int(result[0]) if result else 0
            return code, list(result[1:])
        return int(cast(Any, result)), []

    @staticmethod
    def _out(name: str, outputs: list[Any]) -> Any:
        if not outputs:
            raise StarCapError(f"StarCap {name} returned no output value from the vendor COM object")
        return outputs[0]

    def _select_backend(self) -> object:
        if self._backend is not None:
            return self._backend
        errors: list[str] = []
        for candidate in self._candidates:
            ensure = getattr(candidate, "_ensure", None)
            try:
                if callable(ensure):
                    ensure()
                self._backend = candidate
                logger.info("StarCap: using %s", type(candidate).__name__)
                return candidate
            except Exception as exc:
                errors.append(f"{type(candidate).__name__}: {exc}")
        raise StarCapError(
            f"could not create {_PROGID!r}. {star_cap_com_diagnosis()}"
            + ("  Tried -- " + "; ".join(errors) if errors else "")
        )

    def _raw(self, name: str, *args: object) -> tuple[int, list[Any]]:
        backend = self._select_backend()
        try:
            raw = backend.raw_call(name, *args)  # type: ignore[attr-defined]
        except StarCapError:
            raise
        except Exception as exc:
            raise StarCapError(f"StarCap {name} raised: {exc}") from exc
        return self._split(raw)

    def _last_error(self, args: tuple[object, ...]) -> str:
        if not args or not isinstance(args[0], int):
            return ""
        try:
            code, outputs = self._raw("GetLastErrorMessage", args[0], "")
        except StarCapError:
            return ""
        return str(outputs[0]) if code == 0 and outputs else ""

    def _call(self, name: str, *args: object) -> list[Any]:
        code, outputs = self._raw(name, *args)
        if code != 0:
            detail = "" if name == "GetLastErrorMessage" else self._last_error(args)
            raise StarCapError(
                f"StarCap {name} failed with return code {code}" + (f": {detail}" if detail else "")
            )
        return outputs

    def close(self) -> None:
        seen = {self._backend, *self._candidates}
        seen.discard(None)
        for backend in seen:
            close = getattr(backend, "close", None)
            if callable(close):
                close()

    def connect(self, com_port: int) -> int:
        outputs = self._call("Connect", int(com_port), 0)
        return int(self._out("Connect", outputs))

    def abort_remote_control(self, device_id: int) -> None:
        self._call("AbortRemoteControl", int(device_id))

    def disconnect(self, device_id: int) -> None:
        self._call("Disconnect", int(device_id))

    def get_door_state(self, device_id: int) -> bool:
        outputs = self._call("GetDoorState", int(device_id), False)
        return _fix_interop_bool(self._out("GetDoorState", outputs))

    def get_fan_speed(self, device_id: int) -> int:
        outputs = self._call("GetFanSpeed", int(device_id), 0)
        return int(self._out("GetFanSpeed", outputs))

    def get_fan_state(self, device_id: int) -> bool:
        outputs = self._call("GetFanState", int(device_id), False)
        return _fix_interop_bool(self._out("GetFanState", outputs))

    def get_hepa_filter_status(self, device_id: int) -> str:
        outputs = self._call("GetHepaFilterStatus", int(device_id), "")
        return str(self._out("GetHepaFilterStatus", outputs))

    def get_humidity(self, device_id: int) -> float:
        outputs = self._call("GetHumidity", int(device_id), 0.0)
        return float(self._out("GetHumidity", outputs))

    def get_last_error_message(self, device_id: int) -> str:
        outputs = self._call("GetLastErrorMessage", int(device_id), "")
        return str(self._out("GetLastErrorMessage", outputs))

    def get_light_state(self, device_id: int) -> int:
        outputs = self._call("GetLightState", int(device_id), 0)
        return int(self._out("GetLightState", outputs))

    def get_prefilter_status(self, device_id: int) -> str:
        outputs = self._call("GetPrefilterStatus", int(device_id), "")
        return str(self._out("GetPrefilterStatus", outputs))

    def get_temperature(self, device_id: int) -> str:
        outputs = self._call("GetTemperature", int(device_id), "")
        return str(self._out("GetTemperature", outputs))

    def set_fan_speed(self, device_id: int, fan_speed: int) -> None:
        self._call("SetFanSpeed", int(device_id), int(fan_speed))

    def set_fan_state(self, device_id: int, fan_state: bool) -> None:
        self._call("SetFanState", int(device_id), bool(fan_state))

    def set_light_state(self, device_id: int, light_state: bool) -> None:
        self._call("SetLightState", int(device_id), bool(light_state))


# --------------------------------------------------------------------------- #
# Manager                                                                      #
# --------------------------------------------------------------------------- #


class StarCapManager:
    """Owns the transport, the ``device_id -> COM port`` registry and a lock.

    One instance per client. Falls back to the simulation transport whenever
    ``simulate=True`` or :func:`star_cap_available` is ``False``.
    """

    def __init__(
        self,
        *,
        simulate: bool = False,
        transport: _StarCapTransport | None = None,
    ) -> None:
        self.lock = threading.RLock()
        self._by_id: dict[int, int] = {}
        if transport is not None:
            self._transport: _StarCapTransport = transport
        elif simulate:
            self._transport = _SimStarCapTransport()
        elif not star_cap_available():
            self._transport = _SimStarCapTransport()
            if sys.platform == "win32":
                logger.warning("StarCap: using the simulation transport. %s", star_cap_com_diagnosis())
        else:  # pragma: no cover - needs the vendor driver
            self._transport = _ComStarCapTransport()

    @property
    def transport(self) -> _StarCapTransport:
        return self._transport

    def resolve(self, device_id: int) -> _StarCapTransport:
        """The transport to use for *device_id*, once it is known to be registered."""
        if not self._by_id:
            raise StarCapError("no STAR_CAP connected; call star_cap_connect first")
        if device_id not in self._by_id:
            raise StarCapError(
                f"no STAR_CAP registered with device_id {device_id}; call star_cap_connect first"
            )
        return self._transport

    def port_for(self, device_id: int) -> int:
        return self._by_id[device_id]

    def devices(self) -> list[tuple[int, int]]:
        return list(self._by_id.items())

    def connect(self, com_port: int) -> int:
        with self.lock:
            device_id = self._transport.connect(int(com_port))
            self._by_id[device_id] = int(com_port)
            return device_id

    def disconnect(self, device_id: int) -> None:
        with self.lock:
            transport = self.resolve(device_id)
            transport.disconnect(device_id)
            self._by_id.pop(device_id, None)

    def terminate_one(self, device_id: int) -> None:
        with self.lock:
            if device_id not in self._by_id:
                return
            with contextlib.suppress(StarCapError):
                self._transport.disconnect(device_id)
            self._by_id.pop(device_id, None)

    def terminate(self) -> None:
        with self.lock:
            for device_id in list(self._by_id):
                self.terminate_one(device_id)
            close = getattr(self._transport, "close", None)
            if callable(close):
                close()

    def __del__(self) -> None:  # best-effort release
        with contextlib.suppress(Exception):
            self.terminate()


# --------------------------------------------------------------------------- #
# Install-time setup + CLI                                                     #
# --------------------------------------------------------------------------- #


def configure_star_cap() -> tuple[bool, str]:
    """Install-time setup: print the COM reachability diagnosis. Never raises.

    The STAR Cap ships its own TransportLayer version (7.2.1.717), which differs from the
    Heater Cooler's, so it runs in a private copy of the 32-bit Python (``py32_star_cap``)
    whose config is generated on first use; there is nothing to write at install time.
    """
    try:
        print(star_cap_com_diagnosis())
    except Exception:
        return False, "STAR_CAP configuration check failed"
    return True, "no additional configuration required"


def _selftest() -> int:
    """Try real COM activation (no device I/O). Returns an exit code."""
    transport = _ComStarCapTransport()
    try:
        backend = transport._select_backend()
    except Exception as exc:
        print("selftest FAILED:", exc)
        return 1
    finally:
        transport.close()
    print(f"selftest OK: created {_PROGID} via {type(backend).__name__}")
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="hamilton-star-cap")
    parser.add_argument("--diagnose", action="store_true", help="print the COM reachability diagnosis")
    parser.add_argument(
        "--selftest", action="store_true", help="try to create the COM object (no device I/O)"
    )
    parser.add_argument(
        "--configure", action="store_true", help="install-time setup: print the COM diagnosis"
    )
    args = parser.parse_args(argv)

    if args.configure:
        ok, msg = configure_star_cap()
        print(msg)
        return 0 if ok else 1
    if args.selftest:
        return _selftest()

    print("64-bit Python:  ", _IS_64BIT)
    print("driver:         ", "installed" if _driver_installed() else "NOT installed")
    print("available:      ", star_cap_available())
    print("diagnosis:      ", star_cap_com_diagnosis())
    print("vendor files:   ", _vendor_bin_report())
    py32 = find_python32()
    print("32-bit Python:  ", py32 or "(none found)")
    return 0


__all__ = [
    "MAX_SIM_DEVICES",
    "StarCapError",
    "StarCapManager",
    "configure_star_cap",
    "find_python32",
    "main",
    "star_cap_available",
    "star_cap_com_diagnosis",
]


if __name__ == "__main__":
    raise SystemExit(main())
