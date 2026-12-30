// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
namespace esphome {
namespace sensor {
struct Sensor {
  float state{0};
  void publish_state(float s) { state = s; }
};
}  // namespace sensor
}  // namespace esphome
