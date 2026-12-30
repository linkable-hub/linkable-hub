// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#pragma once
#include <functional>
#include <string>
namespace esphome { namespace text_sensor {
class TextSensor {
 public:
  std::string state;
  std::function<void(const std::string &)> on_state;  // an automation on it: runs within publish_state(), as in ESPHome
  void publish_state(const std::string &s) { state = s; if (on_state) on_state(s); }
};
}}
