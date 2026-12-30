// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
namespace esphome {
namespace esp32_ble {
struct ESP32BLE {
  bool active{true};
  bool is_active() const { return active; }
};
extern ESP32BLE *global_ble;
}  // namespace esp32_ble
}  // namespace esphome
