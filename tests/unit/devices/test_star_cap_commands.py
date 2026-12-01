"""Command-group tests for the Hamilton STAR Cap (STAR_CAP), through the
standalone ``StarCapClient``."""

from __future__ import annotations

import inspect

import pytest

import hamilton_venus
from hamilton_venus import StarCapClient, StarCapError, VenusError
from hamilton_venus.devices.star_cap_commands import StarCapDeviceCommands
from hamilton_venus.standalone_devices import STANDALONE_DEVICES, find_standalone_device

STAR_CAP_METHODS = {
    "star_cap_connect",
    "star_cap_disconnect",
    "star_cap_abort_remote_control",
    "star_cap_get_door_state",
    "star_cap_get_fan_speed",
    "star_cap_get_fan_state",
    "star_cap_get_hepa_filter_status",
    "star_cap_get_humidity",
    "star_cap_get_last_error_message",
    "star_cap_get_light_state",
    "star_cap_get_prefilter_status",
    "star_cap_get_temperature",
    "star_cap_set_fan_speed",
    "star_cap_set_fan_state",
    "star_cap_set_light_state",
}


def _public_methods() -> set[str]:
    members = inspect.getmembers(StarCapDeviceCommands, inspect.isfunction)
    return {n for n, _ in members if n.startswith("star_cap_")}


class TestSurface:
    def test_one_method_per_vendor_operation_and_nothing_else(self):
        assert _public_methods() == STAR_CAP_METHODS

    def test_registered_as_standalone_device(self):
        spec = find_standalone_device("star_cap_get_fan_speed")
        assert spec is not None and spec.client_cls is StarCapClient
        assert sum(s.prefix == "star_cap_" for s in STANDALONE_DEVICES) == 1

    def test_exports(self):
        assert hamilton_venus.StarCapClient is StarCapClient
        assert issubclass(StarCapError, VenusError)
        from hamilton_venus.devices import StarCapClient as FromDevices
        from hamilton_venus.mixins.star_cap_commands import StarCapCommandsMixin

        assert FromDevices is StarCapClient
        assert StarCapCommandsMixin is StarCapDeviceCommands

    def test_simulate_keyword_construction(self):
        client = StarCapClient(simulate=True)
        assert client._simulate is True

    def test_transport_can_be_injected(self):
        from hamilton_venus.star_cap import _SimStarCapTransport

        transport = _SimStarCapTransport()
        with StarCapClient(transport=transport) as cap:
            cap.star_cap_connect(4)
            assert cap._star_cap().transport is transport


class TestSimulatedClient:
    def test_connect_returns_a_device_id(self):
        with StarCapClient(simulate=True) as cap:
            result = cap.star_cap_connect(com_port=4)
            assert result.return_parameters.device_id == 1
            assert result.model_dump(by_alias=True)["returnParameters"] == {"deviceId": 1, "comPort": 4}

    def test_readings_report_the_device_id_by_wire_name(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            dumped = cap.star_cap_get_temperature(device_id).model_dump(by_alias=True)
            assert dumped["returnStatus"] == "Success"
            assert dumped["returnParameters"] == {"deviceId": device_id, "temperature": "22.0"}

    def test_fan_speed_round_trip(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_set_fan_speed(device_id, 80).return_parameters.message == "fan speed set"
            assert cap.star_cap_get_fan_speed(device_id).return_parameters.fan_speed == 80

    def test_fan_state_round_trip(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_set_fan_state(device_id, True).return_parameters.message == "fan state set"
            assert cap.star_cap_get_fan_state(device_id).return_parameters.fan_state is True

    def test_light_state_round_trip(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_set_light_state(device_id, True).return_parameters.message == "light state set"
            assert cap.star_cap_get_light_state(device_id).return_parameters.light_state == 1
            cap.star_cap_set_light_state(device_id, False)
            assert cap.star_cap_get_light_state(device_id).return_parameters.light_state == 0

    def test_read_only_values(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_get_door_state(device_id).return_parameters.door_state is False
            assert cap.star_cap_get_humidity(device_id).return_parameters.humidity == 45.0
            assert cap.star_cap_get_temperature(device_id).return_parameters.temperature == "22.0"
            assert cap.star_cap_get_hepa_filter_status(device_id).return_parameters.hepa_filter_status == "OK"
            assert cap.star_cap_get_prefilter_status(device_id).return_parameters.prefilter_status == "OK"
            assert cap.star_cap_get_last_error_message(device_id).return_parameters.last_error_message == ""

    def test_abort_remote_control(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_abort_remote_control(device_id).return_parameters.message == "aborted"

    def test_disconnect(self):
        with StarCapClient(simulate=True) as cap:
            device_id = cap.star_cap_connect(4).return_parameters.device_id
            assert cap.star_cap_disconnect(device_id).return_parameters.message == "disconnected"
            with pytest.raises(StarCapError):
                cap.star_cap_get_fan_speed(device_id)

    def test_unknown_device_id_raises(self):
        with StarCapClient(simulate=True) as cap:
            cap.star_cap_connect(4)
            with pytest.raises(StarCapError):
                cap.star_cap_get_fan_speed(99)

    def test_command_before_connect_raises(self):
        with StarCapClient(simulate=True) as cap, pytest.raises(StarCapError):
            cap.star_cap_get_door_state(1)

    def test_close_on_never_used_client_is_a_no_op(self):
        client = StarCapClient(simulate=True)
        client.close()
        assert getattr(client, "_star_cap_manager", None) is None

    def test_with_block_closes_the_manager(self):
        with StarCapClient(simulate=True) as cap:
            cap.star_cap_connect(4)
            manager = cap._star_cap_manager
            assert manager.devices() != []
        assert manager.devices() == []
