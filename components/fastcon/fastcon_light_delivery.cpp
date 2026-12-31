// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Delivery manager for the light entity of a single lamp (`confirm: true` on the light, with `delivery:`).
//
// The entity's own frames go out exactly as without it. What is added:
// - A change starts a delivery that first settles: no question, no resend and no report until the light has had no newer
//   change for LIGHT_SETTLE_MS. A color wheel or a transition writes many times a second; only its last state is asked
//   for and reported. A delivery replaced while it settles was never reported and disappears without a word.
// - Then it is a delivery like any other (fastcon_delivery.cpp). Its resends are relayed, as the entity's own command is.
// - A new command of a light entity ends the pause in which the bridge listens for an answer.
// A light that runs an effect, the lamp's own or one of ESPHome, is not tracked: its state can't be compared.
#include "esphome/core/hal.h"
#include "fastcon_controller.h"

namespace esphome {
namespace fastcon {

static const uint8_t KIND_DIMMABLE = 2;

// queueCommand is about to end what is pending for these lights. The new command may be the entity's own, and then
// light_queued() needs to know what the lamp can still show and whether it is still owed the power command.
void FastconController::delivery_remember_(const std::vector<uint8_t> &lights, uint32_t now) {
  if (lights.size() != 1 || !this->confirm_lights_[lights[0]])
    return;
  Replaced r;
  r.light = lights[0];
  r.at = now;
  for (const auto &d : this->deliveries_)
    if (d.light == r.light) {
      r.pending = true;
      r.delivery = d;
    }
  if (const DeliveryLast *l = this->delivery_last_of_(r.light)) {
    r.reported = true;
    r.last = *l;
  }
  if (r.pending || r.reported)  // else maybe the second frame of the same change
    this->replaced_ = r;
}

void FastconController::light_queued(uint8_t id, uint8_t kind, const std::vector<uint8_t> &data, bool power,
                                     bool effect) {
  if (!this->delivery_on_ || this->confirm_lights_.none())
    return;
  this->light_command_waits_ = true;
  if (!this->confirm_lights_[id] || effect || data.empty())
    return;
  // The state lamp_data_() makes the same bytes of: [0x80 | brightness] [blue] [red] [green] [warm] [cold].
  LampState st;
  st.known = true;
  st.on = (data[0] & 0x80) != 0;
  if (st.on)
    st.brightness = static_cast<uint8_t>(((data[0] & 0x7F) * 255 + 63) / 127);
  if (st.on && kind != KIND_DIMMABLE && data.size() >= 6) {
    st.blue = data[1];
    st.red = data[2];
    st.green = data[3];
    st.warm = data[4];
    st.cold = data[5];
  }
  this->delivery_start_(id, kind, st, !this->forward_off_, power, millis(), LIGHT_SETTLE_MS);
  this->replaced_.light = 0;
  this->delivery_flush_();
}

// While lights don't answer, each question keeps the bridge listening. After DELIVERY_OPEN_MAX_MS without a gap no more
// questions go out until the listening has ended and DELIVERY_REST_MS have passed. Resends go on meanwhile.
bool FastconController::delivery_rest_(uint32_t now) {
  const bool open = this->pairing_ && this->listen_only_;
  if (open && !this->delivery_open_)
    this->delivery_open_since_ = now;
  if (!open && this->delivery_open_)
    this->delivery_rest_from_ = now;
  this->delivery_open_ = open;
  if (open && now - this->delivery_open_since_ >= DELIVERY_OPEN_MAX_MS)
    this->delivery_rests_ = true;
  if (!open && this->delivery_rests_ && now - this->delivery_rest_from_ >= DELIVERY_REST_MS)
    this->delivery_rests_ = false;
  return this->delivery_rests_;
}

// The last change of the light is LIGHT_SETTLE_MS old: from here on it is a delivery like any other.
void FastconController::delivery_settled_(Delivery &d, uint32_t now) {
  d.settling = false;
  this->delivery_schedule_(d, now);
  this->delivery_log_(this->delivery_report_(d, "queued", "pending", "", now));
}

bool FastconController::light_changed_elsewhere(uint8_t id, const FastconReportedState &got) const {
  for (const auto &d : this->deliveries_)
    if (d.light == id)
      return got.valid && !d.settling && this->queue_.light_aired(id) &&
             static_cast<int32_t>(this->queue_.light_air_at(id) - d.created) >= 0 &&
             !delivery_state_matches(d.check, got) && !delivery_ours_(d, got);
  return false;
}

// Could the light still show this from before the command, or from an earlier one of this bridge that `d` replaced?
bool FastconController::delivery_ours_(const Delivery &d, const FastconReportedState &got) {
  if (!got.valid || !d.pre_known || delivery_same_state(d.pre, got))
    return true;
  for (uint8_t k = 0; k < d.own_n; k++)
    if (delivery_state_matches(d.own[k], got))
      return true;
  return false;
}

bool FastconController::light_command_waits_now_() {
  if (this->light_command_waits_ && !this->queue_.unsent_waiting_except(this->query_frame_test_()))
    this->light_command_waits_ = false;
  return this->light_command_waits_;
}

}  // namespace fastcon
}  // namespace esphome
