// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once

#include "esphome/components/text_sensor/text_sensor.h"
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

}  // namespace linkable_firmware
}  // namespace esphome
