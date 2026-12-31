// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <cstdint>
#include <vector>
#include "esphome/components/light/light_state.h"
#include "esphome/core/device.h"
namespace esphome {
// ESPHome's Application, as far as light slots use it. The lists are fixed when the firmware is built, so nothing can be
// registered here: the test fills them as the generated code does. reset() is a restart.
class Application {
 public:
  const std::vector<Device *> &get_devices() { return devices; }
  const std::vector<light::LightState *> &get_lights() const { return lights; }
  void safe_reboot() { reboots++; }
  void reset() { devices.clear(); lights.clear(); reboots = 0; }
  std::vector<Device *> devices;
  std::vector<light::LightState *> lights;
  int reboots{0};
};
inline Application App;
}  // namespace esphome
