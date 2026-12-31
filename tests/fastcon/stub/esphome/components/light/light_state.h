// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
#pragma once
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include "esphome/core/device.h"
#include "light_color_values.h"
#include "esphome/core/entity_base.h"
namespace esphome { namespace light {
struct Traits {
  float min_mireds{0};
  float get_min_mireds() const { return min_mireds; }
};
class LightState;
// ESPHome's remote_values: the target. It equals current_values unless a test sets one (a transition has begun).
struct RemoteValues {
  std::optional<LightColorValues> target;
  const LightColorValues *current{nullptr};
  operator LightColorValues() const { return target.has_value() ? *target : *current; }
  bool operator!=(const LightColorValues &v) const { return target.has_value() && !(*target == v); }
};
// Host stub of ESPHome's LightCall: perform() applies the values at once (as a zero-length transition does) and
// counts calls. Like ESPHome, it does not call the output: the real LightState writes on its next loop.
class LightCall {
 public:
  explicit LightCall(LightState *parent) : parent_(parent) {}
  LightCall &set_state(bool v) { state_ = v; return *this; }
  LightCall &set_brightness(float v) { brightness_ = v; return *this; }
  LightCall &set_color_brightness(float v) { color_brightness_ = v; return *this; }
  LightCall &set_rgb(float r, float g, float b) { r_ = r; g_ = g; b_ = b; return *this; }
  LightCall &set_color_mode(ColorMode m) { mode_ = m; return *this; }
  LightCall &set_white(float v) { white_ = v; return *this; }
  LightCall &set_cold_white(float v) { cold_ = v; return *this; }
  LightCall &set_warm_white(float v) { warm_ = v; return *this; }
  LightCall &set_transition_length_if_supported(uint32_t ms) { transition_ = ms; return *this; }
  LightCall &set_effect(uint32_t effect) { effect_ = effect; return *this; }
  LightCall &set_publish(bool) { return *this; }
  LightCall &set_save(bool) { return *this; }
  void perform();
 private:
  LightState *parent_;
  std::optional<bool> state_;
  std::optional<float> brightness_, color_brightness_, r_, g_, b_, white_, cold_, warm_;
  std::optional<ColorMode> mode_;
  std::optional<uint32_t> transition_, effect_;
};
class LightState : public EntityBase {
 public:
  virtual ~LightState() = default;
  // What ESPHome does at start: a state restored from flash, with an effect or as a transition from "off" if it had to.
  virtual void setup() {
    if (restored.has_value()) {
      remote_values.target = *restored;
      effect = restored_effect;
      transforming = restored_transition;
      if (!transforming) current_values = *restored;
    }
  }
  virtual void dump_config() {}
  std::optional<LightColorValues> restored;  // tests: what setup() finds
  uint32_t restored_effect{0};
  bool restored_transition{false};
  bool is_transitioning() const { return transforming; }
  LightColorValues current_values;
  RemoteValues remote_values;
  LightState() { remote_values.current = &current_values; }
  LightState(const LightState &) = delete;
  uint32_t effect{0};  // tests: the running effect
  uint32_t get_current_effect_index() const { return effect; }
  uint32_t default_transition{0};
  uint32_t get_default_transition_length() const { return default_transition; }
  void set_default_transition_length(uint32_t ms) { default_transition = ms; }
  int turn_off_triggers{0};  // how often an on_turn_off automation would have run
  Traits traits;  // tests: min_mireds > 0 = a lamp with cold and warm white
  Traits get_traits() { return traits; }
  LightCall make_call() { return LightCall(this); }
  bool transforming{false};  // tests: a transition is running
  bool is_transformer_active() const { return transforming; }
  int performs{0};
  std::function<void()> values_changed;  // tests: the output's update_state(), which ESPHome calls on every change
  bool reject_calls{false};  // test hook: perform() changes nothing (as a call ESPHome rejects)
  std::optional<uint32_t> last_transition;
  bool save_enabled{true};
  void set_save_enabled(bool v) { save_enabled = v; }
  // What ESPHome's EntityBase holds, from the generated code.
  uint32_t key{0};
  Device *device{nullptr};
  uint32_t get_entity_key() const { return key; }
  uint32_t get_object_id_hash() const { return 0; }  // since 2026.12 no longer the key
  uint32_t get_device_id() const { return device == nullptr ? 0 : device->get_device_id(); }

 protected:
  void configure_entity_(const char *n, uint32_t k, uint32_t fields) { name = n; key = k; internal = fields != 0; }
  void stop_effect_() { effect = 0; }
  void set_immediately_(const LightColorValues &v, bool) {
    current_values = v;
    remote_values.target.reset();
    transforming = false;
  }
};
inline void LightCall::perform() {
  parent_->performs++;
  // As ESPHome: an effect ("None" too) can't be combined with a transition; what counts then is the default one.
  if (effect_) transition_.reset();
  if (!transition_) transition_ = parent_->default_transition;
  parent_->last_transition = transition_;
  if (parent_->reject_calls) return;
  parent_->remote_values.target.reset();
  parent_->transforming = false;
  if (effect_) parent_->effect = *effect_;
  if (state_ && !*state_) parent_->effect = 0;  // as ESPHome: without set_effect only an explicit "off" ends an effect
  LightColorValues &v = parent_->current_values;
  if (state_) v.on = *state_;
  if (mode_) v.mode = *mode_;
  if (white_) v.white = *white_;
  if (cold_) v.cold = *cold_;
  if (warm_) v.warm = *warm_;
  if (brightness_) v.brightness = *brightness_;
  if (color_brightness_) v.color_brightness = *color_brightness_;
  if (r_) {
    v.red = *r_; v.green = *g_; v.blue = *b_;
    // As ESPHome: a mode given explicitly wins, else the color picks one.
    if (!mode_ && v.mode != ColorMode::RGB && v.mode != ColorMode::RGB_WHITE &&
        v.mode != ColorMode::RGB_COLD_WARM_WHITE)
      v.mode = ColorMode::RGB;
  }
  if (parent_->values_changed) parent_->values_changed();
  // on_turn_off runs at the end of every call without a transition that leaves the light off, published or not.
  if (transition_.value_or(0) == 0 && !v.on) parent_->turn_off_triggers++;
}
}}
