"""Runnable STAR_CAP example (always simulate=True).

Run with:
    python example_scripts/devices/star_cap_example.py
"""

import logging
import time
import tkinter as tk
from tkinter import messagebox, simpledialog

from hamilton_venus import StarCapClient


def get_com_port(default: int = 4) -> int:
    """Show a Tkinter dialog and return the COM port number entered by the user."""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        com_port = simpledialog.askinteger(
            "COM Port",
            "Enter the COM port number for the STAR CAP:",
            initialvalue=default,
            minvalue=1,
            parent=root,
        )
    finally:
        root.destroy()

    if com_port is None:
        raise SystemExit("Cancelled: no COM port provided.")
    return com_port


def get_fan_speed(default: int = 50) -> int:
    """Prompt for a fan speed: 10-100 in increments of 10. Re-prompts on invalid input."""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        while True:
            fan_speed = simpledialog.askinteger(
                "Fan Speed",
                "Enter the fan speed (10-100, in increments of 10):",
                initialvalue=default,
                minvalue=10,
                maxvalue=100,
                parent=root,
            )
            if fan_speed is None:
                raise SystemExit("Cancelled: no fan speed provided.")
            if fan_speed % 10 == 0:
                return fan_speed
            messagebox.showerror(
                "Invalid fan speed",
                "Fan speed must be a multiple of 10 (10, 20, ... 100).",
                parent=root,
            )
    finally:
        root.destroy()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    com_port = get_com_port()
    fan_speed = get_fan_speed()

    with StarCapClient(simulate=True) as cap:
        result = cap.star_cap_connect(com_port=com_port)
        device_id = result.return_parameters.device_id
        print("Connected, device_id:", device_id)
        print("Door state:", cap.star_cap_get_door_state(device_id).return_parameters.door_state)
        print("Fan speed:", cap.star_cap_get_fan_speed(device_id).return_parameters.fan_speed)
        print("Fan state:", cap.star_cap_get_fan_state(device_id).return_parameters.fan_state)
        print("Humidity:", cap.star_cap_get_humidity(device_id).return_parameters.humidity)
        print("Temperature:", cap.star_cap_get_temperature(device_id).return_parameters.temperature)
        print("HEPA filter:", cap.star_cap_get_hepa_filter_status(device_id).return_parameters.hepa_filter_status)
        print("Prefilter:", cap.star_cap_get_prefilter_status(device_id).return_parameters.prefilter_status)
        print("Light state:", cap.star_cap_get_light_state(device_id).return_parameters.light_state)
        print("Last error:", repr(cap.star_cap_get_last_error_message(device_id).return_parameters.last_error_message))

        cap.star_cap_set_fan_speed(device_id, fan_speed)
        cap.star_cap_set_fan_state(device_id, True)
        cap.star_cap_set_light_state(device_id, True)
        print("holding for 30 seconds")
        time.sleep(30)

        print("Fan speed after set:", cap.star_cap_get_fan_speed(device_id).return_parameters.fan_speed)
        print("Fan state after set:", cap.star_cap_get_fan_state(device_id).return_parameters.fan_state)
        print("Light state after set:", cap.star_cap_get_light_state(device_id).return_parameters.light_state)

        cap.star_cap_set_light_state(device_id, False)
        cap.star_cap_set_fan_state(device_id, False)
        cap.star_cap_disconnect(device_id)
        print("Done.")


if __name__ == "__main__":
    main()
