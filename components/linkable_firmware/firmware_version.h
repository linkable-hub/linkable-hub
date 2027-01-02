// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once

#include <string>

#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/core/application.h"
#include "esphome/core/component.h"

namespace esphome {
namespace linkable_firmware {

// Says once, at the start, which version of LinkaBLE Hub this firmware is. The text comes from __init__.py.
class FirmwareVersion : public text_sensor::TextSensor, public Component {
 public:
  explicit FirmwareVersion(const char *version) : version_(version) {}
  void setup() override { this->publish_state(this->version_); }

 protected:
  const char *version_;
};

// Says once which `name:` this device has in its configuration. Home Assistant puts that name before the device's actions, but shows its
// friendly name, so the add-on can't tell otherwise which actions are this bridge's. Asked here, since name_add_mac_suffix changes it at the start.
class NodeName : public text_sensor::TextSensor, public Component {
 public:
  void setup() override {
    const auto &name = App.get_name();
    this->publish_state(std::string(name.c_str(), name.size()));
  }
};

}  // namespace linkable_firmware
}  // namespace esphome
