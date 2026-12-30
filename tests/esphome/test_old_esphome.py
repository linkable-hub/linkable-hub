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
print("old ESPHome: ok")
