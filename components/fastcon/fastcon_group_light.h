// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// A light entity for several lamps (light_ids). See fastcon_group_light.cpp.
#pragma once

#include <memory>
#include <string>
#include <vector>
#include "fastcon_light.h"

namespace esphome {
namespace fastcon {

class FastconGroupLight : public FastconLight {
 public:
  void set_controller(FastconController *c) override;
  void set_light_ids(const std::vector<uint8_t> &ids);
  // The lamps' device type (the app's number) for lamps whose type is not in the lamp list; 0 = unknown.
  void set_type_code(uint16_t type) {
    this->type_code_ = type;
    this->watch_();
  }

  // The group the BRMesh app stored in these lamps (0 = none): one command reaches them without selecting them first.
  void set_stored_group(uint8_t group) { this->stored_group_ = group; }

  void setup() override {}
  void loop() override;
  void dump_config() override;

  void write_state(light::LightState *state) override;
  void update_state(light::LightState *state) override;
  std::unique_ptr<light::LightTransformer> create_default_transition() override;

 protected:
  std::vector<uint8_t> lamps_() const override { return this->light_ids_; }
  void watch_();
  void lamp_commanded_(uint8_t id);
  void send_(const light::LightColorValues &values);
  // What the state of the lamps makes of the group; false while none is known.
  bool from_lamps_(light::LightColorValues &out) const;

  std::vector<uint8_t> light_ids_;
  uint16_t type_code_{0};
  uint8_t stored_group_{0};
  uint32_t order_{0};         // of the last change of this entity (LightBoard::next_order)
  uint32_t sent_order_{0};    // the last one dealt with
  light::LightColorValues sent_{};
  uint32_t seen_version_{0};
  bool reread_{false};        // look at the lamps again even if nothing changed there
  uint32_t shown_effect_{0};  // the running effect the lamps' entities already know of (0 = none)
  bool repeat_{false};         // the command that ended an effect goes out a second time, at repeat_at_
  uint32_t repeat_at_{0};
  light::LightColorValues repeat_values_{};
  bool sending_{false};       // the commands being queued are this entity's own
  bool applying_{false};      // publishing what the lamps show: no change to send
  std::string problem_;       // why the last command went out one lamp at a time, as logged
};

}  // namespace fastcon
}  // namespace esphome
