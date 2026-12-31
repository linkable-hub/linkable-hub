// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in for ESPHome's LightEffect.
#include "light_state.h"
namespace esphome {
namespace light {
class LightEffect {
 public:
  explicit LightEffect(const char *name) {}
  virtual ~LightEffect() = default;
  virtual void start() {}
  virtual void apply() = 0;
  LightState *get_light_state() const { return this->state_; }
  LightState *state_{nullptr};
};
}  // namespace light
}  // namespace esphome
