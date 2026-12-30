// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <string>
namespace esphome {
namespace text_sensor {
class TextSensor {
 public:
  std::string state;
  int published{0};
  bool has_state() const { return published > 0; }
  void publish_state(const std::string &s) {
    state = s;
    published++;
  }
};
}  // namespace text_sensor
}  // namespace esphome
