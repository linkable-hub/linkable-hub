// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include "esphome/core/hal.h"
namespace esphome {
namespace wifi {
struct WiFiComponent {
  bool on{true};
  uint32_t enabled_at{0}, connect_ms{0};  // connected this long after enable(); UINT32_MAX = never
  uint32_t disabled_at{0};
  // The real one notices a disable() only some loop passes later.
  bool is_connected() const {
    if (!on)
      return millis() - disabled_at < 20;
    return connect_ms != UINT32_MAX && millis() - enabled_at >= connect_ms;
  }
  bool is_disabled() const { return !on; }
  void enable() {
    on = true;
    enabled_at = millis();
  }
  void disable() {
    on = false;
    disabled_at = millis();
  }
};
extern WiFiComponent *global_wifi_component;
}  // namespace wifi
}  // namespace esphome
