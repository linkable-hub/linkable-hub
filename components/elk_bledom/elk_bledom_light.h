// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#if defined(USE_ESP32) && defined(USE_LIGHT)

#include <string>
#include "esphome/components/light/light_output.h"
#include "esphome/components/light/light_effect.h"
#include "esphome/components/light/light_state.h"
#include "elk_bledom.h"

namespace esphome {
namespace elk_bledom {

// One MELK lamp as an RGB light. There is no state readback: the state shown in Home Assistant is what was last
// commanded (assumed state). Only the newest desired state is sent (see ElkBledomController::write_frames).
class ElkBledomLight : public light::LightOutput {
 public:
  void set_controller(ElkBledomController *c) { this->controller_ = c; }
  void set_mac(const std::string &mac);
  void set_send_on_boot(bool v) { this->send_on_boot_ = v; }

  // True until the first write_state (ESPHome's boot restore) when send_on_boot is off: nothing may command the lamp.
  bool boot_quiet() const { return !this->send_on_boot_ && !this->first_write_done_; }

  light::LightTraits get_traits() override;
  void write_state(light::LightState *state) override;

  // For the self-test (components/bridge_self_test): the light entity of a lamp (nullptr if none), the state it
  // last wrote or got at boot (false before the first write_state), and how many writes it has had.
  static ElkBledomLight *find(const uint8_t mac[6]);
  bool assumed_state(bool &on, ElkBledomSnap &snap) const;
  uint32_t write_count() const { return this->write_count_; }

 protected:
  uint32_t write_count_{0};
  ElkBledomController *controller_{nullptr};
  uint8_t mac_[6]{};
  bool mac_ok_{false};
  bool send_on_boot_{false};
  bool first_write_done_{false};
  uint32_t seen_effect_{0};  // effect index at the previous write_state
  ElkBledomSnap snap_{};          // color/brightness at the previous write_state
  bool on_{false};           // on/off at the previous write_state
  bool fading_{false};       // a transition changed the state (elk_bledom_write_kind)
};

// A lamp-side animation (scene or symphony effect). start() sends the frame once; the lamp animates by itself,
// so apply() has nothing to do. ElkBledomLight::write_state() sends nothing while an effect is active.
class ElkBledomEffect : public light::LightEffect {
 public:
  explicit ElkBledomEffect(const char *name) : light::LightEffect(name) {}
  void set_controller(ElkBledomController *c) { this->controller_ = c; }
  void set_mac(const std::string &mac);
  void set_scene(uint8_t n) { this->scene_ = true; this->number_ = n; }
  void set_symphony(uint8_t n) { this->scene_ = false; this->number_ = n; }
  void start() override;
  void apply() override {}

 protected:
  ElkBledomController *controller_{nullptr};
  uint8_t mac_[6]{};
  bool mac_ok_{false};
  bool scene_{true};
  uint8_t number_{1};
};

}  // namespace elk_bledom
}  // namespace esphome

#endif
