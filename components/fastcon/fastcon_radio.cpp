// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Radio priority (radio_priority, off by default). Without it the listen/pairing scan (25 ms every 50 ms) keeps
// running while our command frames are advertised: Bluedroid allows passive scanning and non-connectable
// advertising at the same time, and the controller shares its one radio between them, so each takes air time
// from the other. With it:
// - the listen scan is stopped just before one of our frames goes on air and started again once it is off
//   (at once when nothing else is about to go out; in a burst, only in gaps of at least RADIO_GAP_SCAN_MIN_MS,
//   at the normal duty);
// - while nothing is being sent (queue empty, or a reply window holds the queue) the listen scan runs at 100%
//   duty (window == interval), so more of a lamp's repeated replies are heard.
// Changing scan parameters needs the scan stopped (HCI), and the stack confirms new parameters later
// (gap_event_handler). So the wanted state (scan_paused_, scan_full_) is kept apart from what the stack has
// (scan_on_air_, scan_pending_, scan_applied_full_): a change while parameters are still on their way is applied
// when they are confirmed, a stopped scan whose parameters already match is just started again, and the scan is
// never started twice or given parameters while it runs. The pairing watch's light scan is never paused or widened.
// A listen scan paused for RADIO_PAUSE_MAX_MS without a break (steady traffic with gaps under
// RADIO_GAP_SCAN_MIN_MS, or advertising that keeps failing) gets a listening slot: sending waits RADIO_SLOT_MS
// while it runs at the normal duty, so the "scan heard nothing" check in the pairing loop still sees a dead scan.
// ESPHome queues the stack's "parameters set" confirmation in a shared event pool and drops it when the pool is
// full, so a set left unconfirmed for SCAN_CONFIRM_TIMEOUT_MS is taken as lost and sent again.
#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.radio";

void FastconController::radio_scan_pause_() {
  if (!this->radio_priority_ || !this->scanning_ || this->scan_light_ || this->scan_paused_)
    return;
  if (this->scan_on_air_)
    this->scan_stop_();
  this->scan_paused_ = true;  // a confirmation still on its way will not start it
  this->scan_paused_at_ = millis();
}

void FastconController::radio_scan_listen_(bool full) {
  if (!this->radio_priority_ || !this->scanning_ || this->scan_light_)
    return;
  if (!this->scan_paused_ && this->scan_full_ == full)
    return;  // already wanted like that
  this->scan_paused_ = false;
  this->scan_full_ = full;
  if (this->scan_pending_ > 0)
    return;  // parameters on their way: their confirmation applies this and starts the scan
  if (this->scan_applied_full_ == full) {
    if (!this->scan_on_air_)
      this->scan_start_();  // the stack has these parameters already
    return;
  }
  if (this->scan_on_air_)
    this->scan_stop_();  // parameters can only change while the scan is stopped
  this->scan_set_params_();
}

bool FastconController::radio_slot_hold_(uint32_t now) {
  if (!this->radio_priority_)
    return false;
  if (this->radio_slot_) {
    if (now - this->radio_slot_start_ < RADIO_SLOT_MS)
      return true;
    this->radio_slot_ = false;
    return false;
  }
  if (this->scanning_ && !this->scan_light_ && this->scan_paused_ &&
      now - this->scan_paused_at_ >= RADIO_PAUSE_MAX_MS) {
    this->radio_scan_listen_(false);
    this->radio_slot_ = true;
    this->radio_slot_start_ = now;
    return true;
  }
  return false;
}

void FastconController::radio_scan_check_pending_(uint32_t now) {
  if (!this->radio_priority_ || this->scan_pending_ == 0 || now - this->scan_set_at_ < SCAN_CONFIRM_TIMEOUT_MS)
    return;
  ESP_LOGW(TAG, "Scan parameters not confirmed, setting them again");
  this->scan_pending_ = 0;
  if (!this->scanning_ || this->scan_paused_)
    return;  // nothing to start now; resuming applies the wanted state
  if (this->scan_on_air_)
    this->scan_stop_();
  this->scan_set_params_();  // its confirmation starts the scan
}

void FastconController::radio_after_advert_() {
  if (!this->radio_priority_ || !this->scan_paused_)
    return;
  if (this->quiet_ || this->is_queue_empty()) {
    this->radio_scan_listen_(true);  // nothing goes out next: listen fully
  } else if (this->adv_gap_ >= RADIO_GAP_SCAN_MIN_MS) {
    this->radio_scan_listen_(false);  // a burst with gaps worth listening in: normal duty
  }
  // Otherwise the next frame follows within adv_gap_: stay paused.
}

}  // namespace fastcon
}  // namespace esphome
