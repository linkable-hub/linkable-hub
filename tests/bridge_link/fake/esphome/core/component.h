// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
namespace esphome {
namespace setup_priority {
const float AFTER_BLUETOOTH = 0;
}
class Component {
 public:
  virtual void setup() {}
  virtual void loop() {}
  virtual void dump_config() {}
  virtual void on_shutdown() {}
  virtual float get_setup_priority() const { return 0; }
  virtual ~Component() = default;
};
class PollingComponent : public Component {
 public:
  virtual void update() = 0;
};
}  // namespace esphome
