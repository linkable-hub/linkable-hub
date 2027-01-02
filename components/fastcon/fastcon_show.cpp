// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// The radio side of light shows (components/light_shows, docs/SHOWS.md). Empty without that component.
#include "fastcon_controller.h"
#ifdef USE_LIGHT_SHOWS
#include "esphome/core/log.h"
#include "fastcon_color_helpers.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.show";
static const uint8_t TEMP_GROUP_ID = 0xFD;

bool FastconController::show_begin(const std::vector<uint8_t> &ids, const char **why) {
  if (!this->has_key()) {
    *why = NO_KEY;
    return false;
  }
  if (this->pairing_ && !this->listen_only_) {
    *why = "pairing is running";
    return false;
  }
  this->stop_asking_();
  if (this->pairing_)
    this->stop_pairing();  // only listening for answers
  if (this->readback_)
    this->readback_->not_asked(millis());  // the answers still to come are not heard
  if (this->startup_)
    this->startup_->not_asked(millis());
  if (this->reports_)
    this->reports_->stop_listening(LampReports::OPEN_MS, millis());
  // Older commands still go out first. Nothing sends or asks for them again in the middle of the show: the delivery
  // manager waits (delivery_loop_), the rest ends.
  this->query_retry_commanded_(ids);
  this->identify_commanded_(ids);
  this->show_lights_.reset();
  for (uint8_t id : ids)
    this->show_lights_.set(id);
  if (!this->show_running_) {
    this->show_began_at_ = millis();
    // Pairing has just ended, maybe: what it held back counts until here, and show_end() counts from here.
    this->delivery_pause_(this->show_began_at_);
  }
  this->show_running_ = true;
  // Until the lamps get back what they showed, nothing is expected of them: what they show is the show.
  if (LampReports *reports = this->reports_table_())
    for (uint8_t id : ids)
      reports->commanded(id, nullptr, false, millis());
  return true;
}

void FastconController::show_end() {
  if (!this->show_running_)
    return;
  this->show_running_ = false;
  this->show_ended_ = true;
  this->show_ended_at_ = millis();
  // The deliveries that waited go on where they were: for them no time has passed.
  for (auto &d : this->deliveries_) {
    const uint32_t since = static_cast<int32_t>(d.created - this->show_began_at_) > 0 ? d.created : this->show_began_at_;
    const uint32_t waited = this->show_ended_at_ - since;
    d.paused += waited;
    d.phase_at += waited;
    d.next_at += waited;
    d.last_attempt += waited;
  }
}

void FastconController::show_gave_back(const std::vector<std::pair<uint8_t, std::vector<uint8_t>>> &lamps) {
  if (this->reports_on_)
    for (const auto &l : lamps)
      this->report_commanded_({l.first}, &l.second, false);
  for (const auto &l : lamps)  // only now: they may send newer commands
    this->light_commanded_callbacks_.call(l.first);
}

bool FastconController::show_shows_(uint8_t id, uint32_t hold_ms) const {
  return this->show_lights_[id] &&
         (this->show_running_ || (this->show_ended_ && millis() - this->show_ended_at_ < hold_ms));
}

bool FastconController::show_refuses_(const char *what) const {
  if (this->show_running_)
    ESP_LOGI(TAG, "%s is refused: a light show is running", what);
  return this->show_running_;
}

void FastconController::show_note_(uint8_t id, const std::vector<uint8_t> &data) {
  if (this->show_ != nullptr)
    this->show_->light_data(id, data);
}

void FastconController::show_lamp_elsewhere(uint8_t id, bool on, int32_t brightness, int32_t red, int32_t green,
                                            int32_t blue, int32_t warm, int32_t cold) {
  if (this->show_ == nullptr)
    return;
  LampState &st = this->show_elsewhere_[id];
  st = lamp_next_state_(st, on, brightness, red, green, blue, warm, cold);
  const LampInfo *info = this->find_lamp(id);
  this->show_note_(id, this->lamp_data_(info != nullptr ? info->kind : 0, st));
}

void FastconController::show_values(uint8_t id, uint8_t kind, const light::LightColorValues &values,
                                    bool supports_cwww) {
  auto data = fastcon_light_data(values, supports_cwww || kind == 1);  // 1: cold and warm white
  if (kind == 2)
    data.resize(1);  // brightness only
  this->show_note_(id, data);
}

std::vector<uint8_t> FastconController::show_select_frame(const std::vector<uint8_t> &ids) {
  const KeySlot *slot = this->key_slot_(this->light_kvno(ids[0]));
  SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
  const uint16_t nonce = this->next_nonce_();
  std::vector<uint8_t> d(18, 0);
  d[0] = 0x45;
  d[1] = TEMP_GROUP_ID;
  d[2] = ids[0];
  d[3] = nonce & 0xFF;
  d[4] = nonce >> 8;
  for (uint8_t id : ids)
    if (id - ids[0] < 13 * 8)
      d[5 + ((id - ids[0]) >> 3)] |= static_cast<uint8_t>(1u << ((id - ids[0]) & 7));
  return this->diag_long_frame_(this->diag_body_(5, d));
}

std::vector<uint8_t> FastconController::show_group_frame(const std::vector<uint8_t> &ids,
                                                         const std::vector<uint8_t> &data, uint16_t device_type) {
  const KeySlot *slot = this->key_slot_(this->light_kvno(ids[0]));
  SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
  return this->group_control_(TEMP_GROUP_ID, data, device_type);
}

void FastconController::show_selected(const std::vector<uint8_t> &ids) {
  this->queue_.note_selector(*this->selector_info_(this->light_kvno(ids[0]), ids, false));
}

}  // namespace fastcon
}  // namespace esphome
#endif
