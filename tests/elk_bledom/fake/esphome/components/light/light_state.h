// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in for the parts of ESPHome's light component that components/elk_bledom/elk_bledom_light.cpp uses.
// The test sets current_values, the effect index and the transformer flag, then calls the output's
// write_state, the way LightState::loop() does.
#include <cstdint>
#include <initializer_list>

namespace esphome {
template<typename T> class optional {
 public:
  optional() = default;
  optional(T v) : has_(true), v_(v) {}  // NOLINT
  bool has_value() const { return this->has_; }
  T value() const { return this->v_; }

 protected:
  bool has_{false};
  T v_{};
};

namespace light {
enum class ColorMode { RGB };
class LightTraits {
 public:
  void set_supported_color_modes(std::initializer_list<ColorMode>) {}
};
struct LightColorValues {
  bool on{true};
  float red{1}, green{1}, blue{1}, brightness{1}, color_brightness{1};
  bool is_on() const { return this->on; }
  float get_red() const { return this->red; }
  float get_green() const { return this->green; }
  float get_blue() const { return this->blue; }
  float get_brightness() const { return this->brightness; }
  float get_color_brightness() const { return this->color_brightness; }
};
class LightState;
class LightCall {
 public:
  explicit LightCall(LightState *s) : state_(s) {}
  LightCall &set_effect(optional<uint32_t> e) {
    this->effect_ = e;
    return *this;
  }
  void perform();

 protected:
  LightState *state_;
  optional<uint32_t> effect_;
};
class LightOutput {
 public:
  virtual ~LightOutput() = default;
  virtual LightTraits get_traits() = 0;
  virtual void write_state(LightState *state) = 0;
};
class LightState {
 public:
  LightColorValues current_values;
  uint32_t effect_index{0};
  bool transformer_active{false};
  LightOutput *output{nullptr};
  int effect_calls{0};
  uint32_t get_current_effect_index() const { return this->effect_index; }
  bool is_transformer_active() const { return this->is_transformer_active_(); }
  LightCall make_call() { return LightCall(this); }
  LightOutput *get_output() const { return this->output; }

 protected:
  bool is_transformer_active_() const { return this->transformer_active; }
};
// Only records the call (real ESPHome schedules a later write; tests drive writes themselves).
inline void LightCall::perform() {
  this->state_->effect_calls++;
  if (this->effect_.has_value()) this->state_->effect_index = this->effect_.value();
}
}  // namespace light
}  // namespace esphome
