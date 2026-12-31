#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""An ESPHome without the functions the components need gives one clear message, not a Python error. Run with the Python
that has ESPHome (scripts/check_configs.sh does). The old version is imitated by removing those functions."""
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2]

import esphome.components  # noqa: E402
import esphome.config_validation as cv  # noqa: E402
from esphome.components import binary_sensor, esp32, esp32_ble, sensor, text_sensor, wifi  # noqa: E402, F401

esphome.components.__path__.append(str(ROOT / "components"))
masks_keys, scan_events = cv.sensitive, esp32_ble.register_gap_scan_event_handler


def message(component):
    for name in [n for n in sys.modules if n.startswith(f"esphome.components.{component}")]:
        del sys.modules[name]
    module = __import__(f"esphome.components.{component}", fromlist=["CONFIG_SCHEMA"])
    try:
        module.CONFIG_SCHEMA({})
    except cv.Invalid as e:
        return str(e)
    return "accepted"


for component in ("fastcon", "bridge_link"):
    assert "newer ESPHome" not in message(component), component
del cv.sensitive  # before 2026.6
for component in ("fastcon", "bridge_link"):
    assert f"{component} needs a newer ESPHome than" in message(component), message(component)
cv.sensitive = masks_keys
del esp32_ble.register_gap_scan_event_handler
assert "fastcon needs a newer ESPHome than" in message("fastcon"), message("fastcon")
esp32_ble.register_gap_scan_event_handler = scan_events

# lamp_slots needs more of ESPHome than the rest, and says so by itself.
from esphome.components.fastcon import lamp_slots as slots  # noqa: E402



def slots_message():
    try:
        return f"accepted {len(slots.validate_lamp_slots(2)['lights'])}"
    except cv.Invalid as e:
        return str(e)


assert slots_message() == "accepted 2", slots_message()
this = slots.ESPHOME_VERSION
for version, refused in (("2025.12.7", True), ("2026.9.4", True), ("2026.10.0b1", False), ("2027.1.0-dev", False)):
    slots.ESPHOME_VERSION = version
    text = slots_message()
    assert text.startswith(f"lamp_slots needs ESPHome 2026.10 or newer, this is {version}.") == refused, text
slots.ESPHOME_VERSION = this
# A newer ESPHome that changed what the slots use of it: each of the things looked for, and a file that is gone.
read = pathlib.Path.read_text
for path, code in (
    ("core/entity_base.h", "void configure_entity_("),
    ("core/device.h", "void set_device_id("),
    ("core/device.h", "void set_name("),
    ("components/light/light_state.h", "void stop_effect_("),
    ("components/light/light_state.h", "void set_immediately_("),
):
    pathlib.Path.read_text = lambda self, *a, path=path, code=code, **k: (
        read(self, *a, **k).replace(code, "void other(") if self.as_posix().endswith(path) else read(self, *a, **k)
    )
    text = slots_message()
    assert text.startswith(f"lamp_slots does not work with ESPHome {this} yet") and code in text, text


def gone(self, *a, **k):
    raise FileNotFoundError(self)


pathlib.Path.read_text = gone
assert "does not work with ESPHome" in slots_message(), slots_message()
pathlib.Path.read_text = read
assert slots_message() == "accepted 2", slots_message()
print("old ESPHome: ok")
