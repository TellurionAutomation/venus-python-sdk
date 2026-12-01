"""Unit tests for the Hamilton STAR Cap (STAR_CAP) driver: simulation transport,
manager and availability/diagnosis helpers."""

from __future__ import annotations

import pytest

from hamilton_venus import star_cap as sc
from hamilton_venus.exceptions import StarCapError
from hamilton_venus.star_cap import (
    MAX_SIM_DEVICES,
    StarCapManager,
    _SimStarCapTransport,
    star_cap_available,
    star_cap_com_diagnosis,
)


class _RecordingTransport(_SimStarCapTransport):
    """Sim transport that records whether its backend was released."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    def close(self) -> None:
        self.closed = True


class TestSimTransport:
    def test_connect_assigns_incrementing_ids(self):
        transport = _SimStarCapTransport()
        assert transport.connect(4) == 1
        assert transport.connect(5) == 2

    def test_defaults(self):
        transport = _SimStarCapTransport()
        device_id = transport.connect(4)
        assert transport.get_door_state(device_id) is False
        assert transport.get_fan_speed(device_id) == 50
        assert transport.get_fan_state(device_id) is False
        assert transport.get_humidity(device_id) == 45.0
        assert transport.get_temperature(device_id) == "22.0"
        assert transport.get_hepa_filter_status(device_id) == "OK"
        assert transport.get_prefilter_status(device_id) == "OK"
        assert transport.get_light_state(device_id) == 0
        assert transport.get_last_error_message(device_id) == ""

    def test_setters_round_trip(self):
        transport = _SimStarCapTransport()
        device_id = transport.connect(4)
        transport.set_fan_speed(device_id, 80)
        transport.set_fan_state(device_id, True)
        transport.set_light_state(device_id, True)
        assert transport.get_fan_speed(device_id) == 80
        assert transport.get_fan_state(device_id) is True
        assert transport.get_light_state(device_id) == 1

    def test_fan_speed_has_no_invented_limit(self):
        transport = _SimStarCapTransport()
        device_id = transport.connect(4)
        transport.set_fan_speed(device_id, 250)
        assert transport.get_fan_speed(device_id) == 250

    def test_unknown_device_id_raises(self):
        transport = _SimStarCapTransport()
        with pytest.raises(StarCapError):
            transport.get_fan_speed(99)

    def test_disconnect_forgets_the_device(self):
        transport = _SimStarCapTransport()
        device_id = transport.connect(4)
        transport.disconnect(device_id)
        with pytest.raises(StarCapError):
            transport.get_door_state(device_id)

    def test_abort_remote_control_validates_the_device(self):
        transport = _SimStarCapTransport()
        device_id = transport.connect(4)
        transport.abort_remote_control(device_id)
        with pytest.raises(StarCapError):
            transport.abort_remote_control(99)

    def test_at_most_max_sim_devices(self):
        transport = _SimStarCapTransport()
        for port in range(1, MAX_SIM_DEVICES + 1):
            transport.connect(port)
        with pytest.raises(StarCapError):
            transport.connect(MAX_SIM_DEVICES + 1)


class TestManager:
    def test_simulate_uses_the_sim_transport(self):
        manager = StarCapManager(simulate=True)
        assert isinstance(manager.transport, _SimStarCapTransport)

    def test_connect_registers_the_com_port(self):
        manager = StarCapManager(simulate=True)
        device_id = manager.connect(4)
        assert manager.devices() == [(device_id, 4)]
        assert manager.port_for(device_id) == 4

    def test_resolve_before_connect_raises(self):
        manager = StarCapManager(simulate=True)
        with pytest.raises(StarCapError):
            manager.resolve(1)

    def test_resolve_unknown_device_id_raises(self):
        manager = StarCapManager(simulate=True)
        manager.connect(4)
        with pytest.raises(StarCapError):
            manager.resolve(99)

    def test_disconnect_forgets_the_device(self):
        manager = StarCapManager(simulate=True)
        device_id = manager.connect(4)
        manager.disconnect(device_id)
        assert manager.devices() == []
        with pytest.raises(StarCapError):
            manager.resolve(device_id)

    def test_terminate_one_forgets_only_that_device(self):
        manager = StarCapManager(simulate=True)
        first = manager.connect(4)
        second = manager.connect(5)
        manager.terminate_one(first)
        assert manager.devices() == [(second, 5)]

    def test_terminate_one_ignores_an_unknown_device(self):
        manager = StarCapManager(simulate=True)
        manager.terminate_one(42)
        assert manager.devices() == []

    def test_terminate_releases_the_backend(self):
        transport = _RecordingTransport()
        manager = StarCapManager(transport=transport)
        manager.connect(4)
        manager.terminate()
        assert manager.devices() == []
        assert transport.closed is True

    def test_falls_back_to_simulation_when_unavailable(self, monkeypatch):
        monkeypatch.setattr(sc, "star_cap_available", lambda: False)
        manager = StarCapManager()
        assert isinstance(manager.transport, _SimStarCapTransport)


class TestAvailability:
    def test_force_enable_env(self, monkeypatch):
        monkeypatch.setenv("HAMILTON_STAR_CAP_FORCE_ENABLE", "1")
        assert star_cap_available() is True

    def test_force_enable_off_value(self, monkeypatch):
        monkeypatch.setenv("HAMILTON_STAR_CAP_FORCE_ENABLE", "no")
        assert star_cap_available() in (True, False)

    def test_driverless_is_unavailable(self, monkeypatch):
        monkeypatch.delenv("HAMILTON_STAR_CAP_FORCE_ENABLE", raising=False)
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_driver_installed", lambda: False)
        assert star_cap_available() is False

    def test_64bit_with_driver_and_py32_is_available(self, monkeypatch):
        monkeypatch.delenv("HAMILTON_STAR_CAP_FORCE_ENABLE", raising=False)
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_IS_64BIT", True)
        monkeypatch.setattr(sc, "_driver_installed", lambda: True)
        monkeypatch.setattr(sc, "find_python32", lambda: r"C:\py32\python.exe")
        assert star_cap_available() is True

    def test_64bit_with_driver_no_py32_is_unavailable(self, monkeypatch):
        monkeypatch.delenv("HAMILTON_STAR_CAP_FORCE_ENABLE", raising=False)
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_IS_64BIT", True)
        monkeypatch.setattr(sc, "_driver_installed", lambda: True)
        monkeypatch.setattr(sc, "find_python32", lambda: None)
        assert star_cap_available() is False

    def test_32bit_with_driver_is_available(self, monkeypatch):
        monkeypatch.delenv("HAMILTON_STAR_CAP_FORCE_ENABLE", raising=False)
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_IS_64BIT", False)
        monkeypatch.setattr(sc, "_driver_installed", lambda: True)
        assert star_cap_available() is True

    def test_available_never_raises(self, monkeypatch):
        monkeypatch.delenv("HAMILTON_STAR_CAP_FORCE_ENABLE", raising=False)
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_driver_installed", lambda: True)
        monkeypatch.setattr(sc, "_IS_64BIT", True)

        def boom() -> str:
            raise OSError("no python32")

        monkeypatch.setattr(sc, "find_python32", boom)
        assert star_cap_available() is False

    def test_diagnosis_never_raises(self, monkeypatch):
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_driver_installed", lambda: False)
        assert "not installed" in star_cap_com_diagnosis()

    def test_diagnosis_names_the_bridge(self, monkeypatch):
        monkeypatch.setattr(sc.sys, "platform", "win32")
        monkeypatch.setattr(sc, "_IS_64BIT", True)
        monkeypatch.setattr(sc, "_driver_installed", lambda: True)
        monkeypatch.setattr(sc, "find_python32", lambda: r"C:\py32\python.exe")
        assert "bridging through 32-bit Python" in star_cap_com_diagnosis()
