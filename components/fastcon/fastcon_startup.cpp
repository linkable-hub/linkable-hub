// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// After a start, asks the lamps of the lights with state_from_replies for their state (fastcon_startup.h plans it). Only
// status queries are sent. They go out the way readback's do (fastcon_report.cpp): only when no command waits, and a
// command, pairing or a light show ends the listening. While a bridge link is up, the bridge that asks for both asks.
#include <algorithm>
#include <string>
#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.startup";

static const uint32_t ELSEWHERE_WAIT_MS = 20000;  // the other bridge asks for 15 s

void FastconController::set_ask_after_start(bool on) {
  this->startup_.reset(on ? new StartupAsk() : nullptr);
}

void FastconController::startup_add_light(uint8_t id) {
  if (this->startup_)
    this->startup_->add(id, millis());
}

bool FastconController::startup_waits_() const {
  return std::any_of(this->startup_wait_.begin(), this->startup_wait_.end(), [](const auto &busy) { return busy(); });
}

void FastconController::startup_setup_() {
  if (!this->startup_)
    return;
  this->startup_->begin(millis());
#ifdef USE_OTA_STATE_LISTENER
  ota::get_global_ota_callback()->add_global_state_listener(&this->update_watch_);
#endif
}

bool FastconController::updating_() const {
#ifdef USE_OTA_STATE_LISTENER
  return this->update_watch_.busy;
#else
  return false;
#endif
}

uint32_t FastconController::startup_hold() const {
  return this->startup_ && (!this->startup_done_ || this->startup_->waiting(millis())) ? 3000 : 0;
}

void FastconController::startup_loop_(uint32_t now) {
  if (!this->startup_)
    return;
  if (this->startup_->take_changed()) {
    std::string ids;
    for (uint8_t id : this->startup_->not_heard())
      ids += (ids.empty() ? "" : ", ") + std::to_string(id);
    if (ids.size() > 250)  // Home Assistant takes 255 characters
      ids = ids.substr(0, ids.rfind(',', 247)) + ", ...";
    if (this->not_heard_sensor_ != nullptr)
      this->not_heard_sensor_->publish_state(ids.empty() ? "none" : ids);
  }
  if (!this->startup_done_ && this->startup_->finished(now)) {
    this->startup_done_ = true;
    const size_t silent = this->startup_->not_heard().size();
    if (silent > 0)
      ESP_LOGI(TAG, "%u of %u lamps did not answer since the start; their lights show the state from before it, and they are "
                    "asked again every 15 minutes or so",
               (unsigned) silent, (unsigned) this->startup_->size());
    else if (this->startup_->size() > 0)
      ESP_LOGD(TAG, "The state of all %u lamps is known", (unsigned) this->startup_->size());
  }
  const bool elsewhere = this->ask_elsewhere_ && this->readback_elsewhere_();
  if (this->startup_told_ && !elsewhere)
    this->startup_->not_asked(now);  // the link went down before the answers could come: this bridge asks by itself soon
  this->startup_told_ = this->startup_told_ && elsewhere;
  // The linked bridge asks: tell it whom.
  if (elsewhere && !this->asking_held() && !this->startup_waits_()) {
    uint8_t ids[ASK_MAX];
    const auto skip = [](uint8_t) { return false; };
    uint8_t n = this->startup_->next(now, ids, ASK_MAX, skip);
    if (n == 0 && !this->updating_())
      n = this->startup_->next_late(now, ids, ASK_MAX, skip);
    if (n > 0) {
      this->ask_elsewhere_(ids, n);
      this->startup_->asked(ids, n, now, ELSEWHERE_WAIT_MS);
      this->startup_told_ = true;
    }
  }
}

}  // namespace fastcon
}  // namespace esphome
