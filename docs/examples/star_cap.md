# Hamilton STAR Cap (STAR_CAP)

Guide for the Hamilton STAR Cap: the PC-connected enclosure for a STAR (STAR only; there is no Vantage version). Read its door, fan,
HEPA and pre-filter, light, humidity and temperature, and switch its fan and light.

> **Status:** tested in simulation and, on 2026-11-23, against one real enclosure (COM4): connect, all read commands
> and the fan and light switches, from a script and from SDK Studio. Not yet tried on other PCs or enclosures.

---

## Overview

The STAR Cap is a HEPA-filtered, fan-ventilated enclosure, optionally lit, that reports its door state,
fan speed and state, filter status, humidity and temperature. The driver is **pure Python and does not go
through the VENUS runtime**: it talks to the enclosure directly and has its own standalone client,
`StarCapClient`. There is no `StarClient` / `VantageClient` involved; it works with no instrument connection.

The Python methods map one-to-one onto the functions of the vendor HSL library (`HSLCap.hsl`), so anything
written against the HSL library translates directly.

### Hardware vs. simulation

`StarCapClient(simulate=True)` uses an in-memory model of up to 8 enclosures. Each starts with the door
closed, the fan off at speed 50, the light off, humidity 45.0, temperature `"22.0"` and both filters `"OK"`.
Setting the fan or light changes what the model reads back.

With `simulate=False` the client drives the vendor COM object `HSLCap.HSLCapCOM`, which the vendor installs
as `C:\Program Files (x86)\Hamilton\Bin\Hamilton HSLCap\HSLCapCOM.dll`. It is a 32-bit object, so a 64-bit
Python reaches it through the SDK's bundled 32-bit Python worker, as for the Heater Cooler and Inheco TEC.
`HAMILTON_STAR_CAP_PYTHON32` points at a different 32-bit Python (used as given).

The STAR Cap runs in its **own copy** of that 32-bit Python (`%PROGRAMDATA%\Hamilton\VenusSDK\py32_star_cap`,
created on first use). The Cap's vendor folder ships a different TransportLayer version than the Heater Cooler's, and
one shared `python.exe.config` cannot redirect both. If the copy cannot be created, the SDK logs a warning and uses the
shared host, where a real connect may fail with `Could not load file or assembly ... ComLink`.

If the vendor driver isn't installed, or no 32-bit Python is available, a client made with `simulate=False`
**falls back to simulation** and logs a warning with the reason. Check before a real run:

```powershell
hamilton-star-cap --diagnose   # driver files, 32-bit Python, and whether the enclosure is reachable
hamilton-star-cap --selftest   # try to create the COM object (no device I/O)
```

`HAMILTON_STAR_CAP_FORCE_ENABLE=1` treats the driver as available (for testing the integration without it).

---

## Fundamental Concepts

- **Addressing.** `star_cap_connect(com_port)` opens the enclosure on that COM port and returns an integer
  `device_id`. Every other call takes that `device_id`, so one client can drive several enclosures.
- **Responses.** Every call returns a typed response. The values are in `return_parameters`, and each
  reading also reports the `device_id` it came from (`deviceId` on the wire).
- **Errors.** A failure raises `StarCapError` (a `VenusError`): an unknown `device_id`, a call before
  `star_cap_connect`, or a vendor error, whose message includes the vendor's last error message.

---

## Basic Operations

```python
from hamilton_venus import StarCapClient, StarCapError

with StarCapClient(simulate=True) as cap:
    device_id = cap.star_cap_connect(com_port=4).return_parameters.device_id

    if cap.star_cap_get_door_state(device_id).return_parameters.door_state:
        print("The door is open")

    cap.star_cap_set_fan_speed(device_id, 80)
    cap.star_cap_set_fan_state(device_id, True)
    cap.star_cap_set_light_state(device_id, True)

    print("Temperature:", cap.star_cap_get_temperature(device_id).return_parameters.temperature)
    print("Humidity:", cap.star_cap_get_humidity(device_id).return_parameters.humidity)
    print("HEPA filter:", cap.star_cap_get_hepa_filter_status(device_id).return_parameters.hepa_filter_status)

    cap.star_cap_set_light_state(device_id, False)
    cap.star_cap_set_fan_state(device_id, False)
    cap.star_cap_disconnect(device_id)
```

Leaving the `with` block closes every enclosure the client opened. `example_scripts/devices/star_cap_example.py`
asks for the COM port and a fan speed, prints every reading, runs the fan and light for 30 s and switches
them off again (in simulation).

---

## STAR Cap API Reference

All methods are on `StarCapClient`. `device_id` is the value `star_cap_connect` returned.

| Method | Returns in `return_parameters` | Notes |
|---|---|---|
| `star_cap_connect(com_port)` | `device_id`, `com_port` | Opens the enclosure on that COM port. |
| `star_cap_disconnect(device_id)` | `message` | Closes the connection and forgets the `device_id`. |
| `star_cap_abort_remote_control(device_id)` | `message` | Aborts remote control of the enclosure. |
| `star_cap_get_door_state(device_id)` | `door_state` (bool) | `True` when the door is open. |
| `star_cap_get_fan_speed(device_id)` | `fan_speed` (int) | |
| `star_cap_get_fan_state(device_id)` | `fan_state` (bool) | `True` when the fan is running. |
| `star_cap_get_hepa_filter_status(device_id)` | `hepa_filter_status` (text) | As the vendor reports it. |
| `star_cap_get_prefilter_status(device_id)` | `prefilter_status` (text) | As the vendor reports it. |
| `star_cap_get_humidity(device_id)` | `humidity` (number) | |
| `star_cap_get_temperature(device_id)` | `temperature` (text) | The vendor reports it as text. |
| `star_cap_get_light_state(device_id)` | `light_state` (int) | `1` on, `0` off. |
| `star_cap_get_last_error_message(device_id)` | `last_error_message` (text) | The vendor object's last error. |
| `star_cap_set_fan_speed(device_id, fan_speed)` | `message` | The vendor rejects values it doesn't accept; the example uses 10 to 100 in steps of 10. |
| `star_cap_set_fan_state(device_id, fan_state)` | `message` | Turn the fan on or off. |
| `star_cap_set_light_state(device_id, light_state)` | `message` | Turn the light on or off. |

**Timing.** After `star_cap_set_fan_state(device_id, False)` the fan state can read `True` (speed 0) for about a
second before it reads `False`; wait a moment before checking it.

---

## See Also

- [Hamilton Heater Cooler](./heater_cooler.md) and [Inheco TEC](./inheco_tec.md): other devices driven
  through the same 32-bit COM bridge.
