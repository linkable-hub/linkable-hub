// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
namespace esphome {
namespace binary_sensor {
struct BinarySensor {
  int state{-1};  // -1 = unknown
  void publish_state(bool s) { state = s; }
  void publish_initial_state(bool s) { state = s; }
  void invalidate_state() { state = -1; }
};
}  // namespace binary_sensor
}  // namespace esphome
