// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once

#include "esphome/components/light/light_effect.h"
#include "fastcon_light.h"

namespace esphome {
namespace fastcon {

// An effect the lamp runs by itself, as an entry in the light's effect list. The bridge sends one command to start it;
// the light's next color, white or off command ends it (FastconLight::write_state).
class FastconLampEffect : public light::LightEffect {
 public:
  FastconLampEffect(const char *name, const char *preset, uint8_t speed)
      : light::LightEffect(name), preset_(preset), speed_(speed) {}
  void start() override { this->output_()->start_lamp_effect(this->preset_, this->speed_); }
  void stop() override { this->output_()->stop_lamp_effect(); }
  void apply() override {}  // the lamp does it

 protected:
  // light.py puts this effect only on fastcon lights.
  FastconLight *output_() { return static_cast<FastconLight *>(this->state_->get_output()); }
  const char *preset_;
  uint8_t speed_;
};

}  // namespace fastcon
}  // namespace esphome
