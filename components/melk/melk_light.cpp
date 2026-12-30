// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#if defined(USE_ESP32) && defined(USE_LIGHT)

#include "melk_light.h"
#include <algorithm>
#include <cstring>
#include <vector>
#include "esphome/core/log.h"

namespace esphome {
namespace melk {

static const char *const TAG = "melk.light";

static std::vector<MelkLight *> &melk_lights() {
  static std::vector<MelkLight *> lights;
  return lights;
}

void MelkLight::set_mac(const std::string &mac) {
  this->mac_ok_ = melk_parse_mac(mac, this->mac_);
  if (!this->mac_ok_) ESP_LOGE(TAG, "Bad MAC '%s'", mac.c_str());
  auto &all = melk_lights();
  if (std::find(all.begin(), all.end(), this) == all.end()) all.push_back(this);
}

MelkLight *MelkLight::find(const uint8_t mac[6]) {
  for (MelkLight *l : melk_lights())
    if (l->mac_ok_ && memcmp(l->mac_, mac, 6) == 0) return l;
  return nullptr;
}

bool MelkLight::assumed_state(bool &on, MelkSnap &snap) const {
  if (!this->first_write_done_) return false;
  on = this->on_;
  snap = this->snap_;
  return true;
}

light::LightTraits MelkLight::get_traits() {
  auto traits = light::LightTraits();
  traits.set_supported_color_modes({light::ColorMode::RGB});
  return traits;
}

// Behavior with a lamp effect (scene/symphony) selected, in ESPHome 2026.10.1 (light_call.cpp):
// - Selecting an effect: start() sends power on + the effect frame, then ESPHome writes the state once more; that
//   write sends nothing (effect_changed).
// - Brightness-only change: ESPHome keeps the effect running; only the brightness frame is sent.
// - Color change: ESPHome keeps the effect "active" too, so we end it ourselves with a call that sets the effect to
//   None; the write that call causes sends power on + color + brightness (the effect made the lamp's state
//   unknown to the controller, so the full sequence goes out). The call only sets next_write_, so it is
//   not re-entrant.
// - Flash and transitions: each step is a color/brightness change, so a transition during an effect ends the effect
//   at its first changed color step (a brightness-only fade just sends brightness frames, coalesced).
// - Turn-off: ESPHome stops the effect itself, then write_state sends power off.
void MelkLight::write_state(light::LightState *state) {
  this->write_count_++;
  const auto &v = state->current_values;
  MelkSnap now = melk_snap(v.get_red(), v.get_green(), v.get_blue(), v.get_brightness(), v.get_color_brightness());
  uint32_t idx = state->get_current_effect_index();
  bool changed = idx != this->seen_effect_;
  MelkSnap prev = this->snap_;
  bool same = melk_same_write(v.is_on(), now, this->on_, prev);
  this->seen_effect_ = idx;
  this->snap_ = now;
  this->on_ = v.is_on();
  if (!this->first_write_done_) {
    this->first_write_done_ = true;
    if (!this->send_on_boot_) return;  // the boot restore: never command the lamp for it
  }
  if (!this->mac_ok_ || this->controller_ == nullptr) return;
  switch (melk_light_action(idx != 0, changed, v.is_on(), prev, now)) {
    case MelkAction::LIGHT_FRAMES:
    {
      // Transition passes that repeat the previous state send nothing; a transition's final write is sent
      // marked, so the controller drops it only if that state was already sent on this link (melk_write_kind).
      // Otherwise the controller sends only what changed when the lamp is known to be on (melk_state_frames).
      MelkWrite kind = melk_write_kind(same, state->is_transformer_active(), this->fading_);
      if (kind == MelkWrite::SKIP) break;
      this->controller_->write_state(this->mac_, v.is_on(), now, kind == MelkWrite::FADE_END);
      break;
    }
    case MelkAction::BRIGHTNESS_ONLY:
      this->controller_->write_frames(this->mac_, {melk_frame_brightness(now.pct)}, MELK_TAG_BRIGHTNESS);
      break;
    case MelkAction::OFF_END_EFFECT:
      this->controller_->write_state(this->mac_, false, now);
      state->make_call().set_effect(optional<uint32_t>(0u)).perform();
      break;
    case MelkAction::END_EFFECT:
      state->make_call().set_effect(optional<uint32_t>(0u)).perform();
      break;
    case MelkAction::NOTHING:
      break;
  }
}

void MelkEffect::set_mac(const std::string &mac) {
  this->mac_ok_ = melk_parse_mac(mac, this->mac_);
  if (!this->mac_ok_) ESP_LOGE(TAG, "Bad MAC '%s'", mac.c_str());
}

void MelkEffect::start() {
  if (!this->mac_ok_ || this->controller_ == nullptr) return;
  auto *light = static_cast<MelkLight *>(this->get_light_state()->get_output());
  if (light->boot_quiet()) return;  // an effect restored at boot must not command the lamp
  this->controller_->write_frames(this->mac_, melk_effect_frames(this->scene_, this->number_), MELK_TAG_LIGHT);
}

}  // namespace melk
}  // namespace esphome

#endif
