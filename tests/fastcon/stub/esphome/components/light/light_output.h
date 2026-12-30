// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <initializer_list>
#include <memory>
#include "light_state.h"
namespace esphome { namespace light {
// Host stub of ESPHome's LightTraits / LightOutput: just enough for FastconLight.
class LightTraits {
 public:
  void set_supported_color_modes(std::initializer_list<ColorMode>) {}
  void set_min_mireds(float) {}
  void set_max_mireds(float) {}
};
class LightTransformer {};
class LightOutput {
 public:
  virtual ~LightOutput() = default;
  virtual LightTraits get_traits() = 0;
  virtual void setup_state(LightState *state) {}
  virtual void update_state(LightState *state) {}
  virtual std::unique_ptr<LightTransformer> create_default_transition() { return std::make_unique<LightTransformer>(); }
  virtual void write_state(LightState *state) = 0;
};
}}
