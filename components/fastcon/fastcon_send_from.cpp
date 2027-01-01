// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
//
// fastcon_send_from: which of two linked bridges sends a light's commands, chosen at run time (docs/BRIDGE_LINK.md). The
// router (fastcon_route.h) does the switching; here are the action, its refusals and the record in flash. The YAML's
// send_from stays the default for every light without a choice.
#include <cstring>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.send_from";

static const uint32_t SEND_FROM_PREF_HASH = 0x73667231;  // "sfr1"
static const uint8_t SEND_FROM_STORE_VERSION = 1;
static const uint32_t SEND_FROM_SAVE_MS = 5000;    // after the last change: many lights in a row are one write
static const uint32_t SEND_FROM_RETRY_MS = 60000;  // after a write that failed

bool FastconController::send_from_load_() {
  if (this->lamp_router_ == nullptr)
    return false;
  if (this->send_from_ != nullptr)
    return true;
  this->send_from_ = make_unique<StoredSendFrom>();
  this->send_from_pref_ = global_preferences->make_preference<StoredSendFrom>(SEND_FROM_PREF_HASH);
  if (!this->send_from_pref_.load(this->send_from_.get()) || this->send_from_->version != SEND_FROM_STORE_VERSION) {
    memset(this->send_from_.get(), 0, sizeof(StoredSendFrom));
    this->send_from_->version = SEND_FROM_STORE_VERSION;
  }
  return true;
}

void FastconController::send_from_restore(uint8_t light_id) {
  if (this->send_from_load_())
    this->lamp_router_->choose(light_id, this->send_from_->choice[light_id], millis());
}

void FastconController::send_from_set_(uint8_t light_id, uint8_t choice) {
  if (!this->send_from_load_() || this->send_from_->choice[light_id] == choice)
    return;
  this->send_from_->choice[light_id] = choice;
  this->send_from_unsaved_ = true;
  this->send_from_due_at_ = millis() + SEND_FROM_SAVE_MS;
}

void FastconController::send_from(int32_t light_id, const std::string &from) {
  const char *why = nullptr;
  uint8_t choice = CHOICE_DEFAULT;
  if (from == "this")
    choice = CHOICE_THIS;
  else if (from == "other")
    choice = CHOICE_OTHER;
  else if (from != "default")
    why = "use this, other or default";
  if (why == nullptr && (light_id < 1 || light_id > 255))
    why = "the light ID must be 1 to 255";
  if (why == nullptr && this->lamp_router_ == nullptr)
    why = "this bridge has no second bridge to send from (docs/BRIDGE_LINK.md)";
  if (why == nullptr && !this->lamp_router_->has(light_id))
    why = this->in_light(light_id) ? "a light of this type can't send from the second bridge"
                                   : "this bridge has no light of its own for it";
  if (why == nullptr) {
    this->lamp_router_->choose(light_id, choice, millis());
    this->send_from_set_(light_id, choice);
    ESP_LOGI(TAG, "Light %d: commands go out from %s bridge%s", (int) light_id,
             this->lamp_router_->elsewhere(light_id) ? "the other" : "this",
             choice == CHOICE_DEFAULT ? ", as the configuration says" : "");
  } else {
    ESP_LOGW(TAG, "fastcon_send_from refused for light %d: %s", (int) light_id, why);
  }
  // The answer, also after a refusal: how it is now.
  const std::string id = std::to_string(light_id);
  for (const auto &light : this->lights_) {
    LightEntityReport r;
    if (light(r) && !r.group && r.light_ids == id)
      this->light_entity_callbacks_.call(r);
  }
}

void FastconController::send_from_move(uint8_t from, uint8_t to) {
  if (!this->send_from_load_())
    return;
  const uint8_t choice = from == to ? CHOICE_DEFAULT : this->send_from_->choice[from];
  for (uint8_t id : {from, to}) {
    this->send_from_set_(id, id == to ? choice : CHOICE_DEFAULT);
    this->lamp_router_->choose(id, this->send_from_->choice[id], millis());  // the light of this number, until the restart
  }
}

void FastconController::send_from_flush() {
  if (this->send_from_unsaved_)
    this->send_from_save_();
}

void FastconController::send_from_save_() {
  this->send_from_unsaved_ = !(this->send_from_pref_.save(this->send_from_.get()) && global_preferences->sync());
  if (this->send_from_unsaved_) {
    this->send_from_due_at_ = millis() + SEND_FROM_RETRY_MS;
    ESP_LOGW(TAG, "Could not store which bridge sends; retrying in %u s", (unsigned) (SEND_FROM_RETRY_MS / 1000));
  }
}

}  // namespace fastcon
}  // namespace esphome
