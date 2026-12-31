// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2025 brett-todd (esphome-fastcon fork, MIT)
// Copyright (c) 2025 scross01 (esphome-fastcon fork, MIT)
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.

#pragma once

#include <cstdint>
#include <memory>
#include <vector>
#include "esphome/core/component.h"
#include "esphome/components/light/light_color_values.h"
#include "esphome/components/light/light_output.h"

namespace esphome {
namespace fastcon {

class FastconController; // fwd decl
struct LightEntityReport;

// Puts `values` into a light entity at once, as Home Assistant would, ending a transition or effect.
void publish_light(light::LightState *state, const light::LightColorValues &values);

class FastconLight : public Component, public light::LightOutput {
 public:
  FastconLight() = default;
  explicit FastconLight(int light_id) { this->light_id_ = static_cast<uint8_t>(light_id); }

  // Both register the light ID with the controller as a YAML entity (it then counts as a known lamp).
  virtual void set_controller(FastconController *c);
  void set_light_id(uint8_t id);
  void set_supports_cwww(bool v) { supports_cwww_ = v; }
  // The lamp shows either color or white, never both: separate modes in Home Assistant. light.py sets it by lamp type.
  void set_color_interlock(bool v) { color_interlock_ = v; }
  // 0 = color lamp (RGB/RGBW/RGBCW), 1 = cold/warm white only, 2 = brightness only
  void set_kind(uint8_t kind) { kind_ = kind; }

  // state_from_replies: a lamp's checksummed status reply (kind 0) updates this entity's state in Home Assistant
  // (fastcon_state.h). Publishing never transmits anything. Replies are ignored for `hold_ms` after this bridge
  // sent the lamp a command, so a reply still on air from before the command cannot undo it.
  void set_state_from_replies(bool v) { state_from_replies_ = v; }
  void set_state_reply_hold(uint32_t hold_ms) { state_reply_hold_ms_ = hold_ms; }

  void setup() override;

  // LightOutput interface
  light::LightTraits get_traits() override;
  void setup_state(light::LightState *state) override { state_ = state; }
  void write_state(light::LightState *state) override;
  // ESPHome calls it whenever the values change, before the write_state that follows on the light's next loop.
  void update_state(light::LightState *state) override;
  // Called when a transition is asked for (update_state comes only with its first step).
  std::unique_ptr<light::LightTransformer> create_default_transition() override;

  // For the lamp reports: this entity and its lamps. False if Home Assistant has no such entity (internal).
  bool describe(LightEntityReport &out) const;

  // An effect the lamp runs itself was chosen for this light, or ended (fastcon_lamp_effect.h). `preset`: a name of
  // cmd::preset_steps(). The command goes out with the write_state that follows.
  void start_lamp_effect(const char *preset, uint8_t speed);
  void stop_lamp_effect() { this->lamp_effect_ = nullptr; }

  // A decoded lamp reply (the controller's reply check callback; public for tests).
  void on_reply(uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data, bool strong);

 protected:
  virtual std::vector<uint8_t> lamps_() const { return {this->light_id_}; }
  // The light data that sets a lamp to these values.
  std::vector<uint8_t> light_bytes_(const light::LightColorValues &values) const;
  FastconController *controller_{nullptr};
  uint8_t light_id_{0};
  // The running lamp effect (nullptr: none), whether its command was sent, and the light's values at that moment.
  void write_lamp_effect_(light::LightState *state);
  const char *lamp_effect_{nullptr};
  uint8_t lamp_effect_speed_{0};
  bool lamp_effect_sent_{false};
  light::LightColorValues lamp_effect_values_{};
  bool supports_cwww_{false};
  bool color_interlock_{false};
  bool first_write_{true};
  // Whether the lamp was last commanded on. Lamps only switch OFF->ON on the 1-byte power command (0x80),
  // so that command is sent on the transition (see write_state).
  bool was_on_{false};
  uint8_t kind_{0};

  // --- state_from_replies ---
  void note_command_();
  // A group light (light_ids) sent `values` to this lamp: show them, send nothing.
  void show_(const light::LightColorValues &values);
  void set_was_on_(bool on);
  light::LightState *state_{nullptr};
  bool state_from_replies_{false};
  uint32_t state_reply_hold_ms_{3000};
  bool commanded_{false};         // a command went to this lamp since boot
  uint32_t last_command_at_{0};   // millis() of the last one
  // Values published from a reply (or shown for a group light): ESPHome then calls write_state with them, which must send nothing.
  bool write_pending_{false};   // new values that did not come from a reply, not written yet
  bool applying_reply_{false};
  bool reply_echo_pending_{false};
  uint32_t reply_echo_at_{0};
  light::LightColorValues reply_echo_{};
};

}  // namespace fastcon
}  // namespace esphome
