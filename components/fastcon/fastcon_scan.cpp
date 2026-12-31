// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
// The scanner: starting and stopping it for pairing, listening and the pairing watch, and sorting what it hears.
// Radio priority (pausing it for our own frames) is in fastcon_radio.cpp.
#include <algorithm>
#include <cstdio>
#include <iterator>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"
#include "protocol.h"
#include "utils.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.pairing";  // kept from when this was part of fastcon_pairing.cpp

// The vendor app's "device control upload" frames (sent by devices, decoded by
// the app like an old-protocol payload): 71 0f 55 (bit-reversed) + address C1 C2 C3, whitened for channel 37, i.e.
// BRIDGE_FRAME_OLD (utils.h), which bridge_frame_layout already filters.
static const uint8_t DEV_CTRL_UPLOAD_PREFIX[] = {0x6d, 0xb6, 0x43, 0x68, 0x93, 0x1d};

const char *FastconController::scan_busy_reason() const {
  if (this->pairing_)
    return this->listen_only_ ? "a FastCon listen is running" : "FastCon pairing is running";
  if (this->scanning_ && this->pairing_mode_ != nullptr && this->pairing_mode_->listening())
    return "the bridge is looking for a new FastCon lamp";
  if (this->scanning_)
    return "the FastCon pairing watch scan is running";
  return nullptr;
}

void FastconController::pairing_set_scanning_(bool on, bool light) {
  if (on == this->scanning_ && (!on || light == this->scan_light_))
    return;
  // With radio priority the scan may be stopped already, or not started yet (parameters not confirmed).
  const bool stop = !this->scan_paused_ && (!this->radio_priority_ || this->scan_on_air_);
  if (on && this->scanning_ && stop) {
    this->scan_stop_();  // switching between the watch scan and the pairing scan
  }
  this->scanning_ = on;
  if (!on) {
    if (stop)
      this->scan_stop_();
    this->scan_paused_ = false;
    this->scan_full_ = false;
    // Forget confirmations still owed: one lost confirmation must not keep the next scan from starting.
    this->scan_pending_ = 0;
    this->scan_on_air_ = false;
    return;
  }
  this->scan_light_ = light;
  this->scan_paused_ = false;
  this->scan_full_ = false;
  if (this->radio_priority_ && !light && this->adv_state_ == AdvertiseState::ADVERTISING) {
    this->scan_paused_ = true;  // radio priority: one of our frames is on air, the scan starts once it is off
    this->scan_paused_at_ = millis();
    return;
  }
  this->scan_set_params_();
}

void FastconController::scan_set_params_() {
  // Passive scan. Pairing/listen: half the time, leaving the rest for the advertisements that carry commands
  // (with radio_priority: all the time while nothing is sent, see fastcon_radio.cpp).
  // Watch: 10 ms every 200 ms; it only has to notice pairing traffic, which lasts seconds.
  const bool light = this->scan_light_;
  esp_ble_scan_params_t params = {
      .scan_type = BLE_SCAN_TYPE_PASSIVE,
      .own_addr_type = BLE_ADDR_TYPE_PUBLIC,
      .scan_filter_policy = BLE_SCAN_FILTER_ALLOW_ALL,
      .scan_interval = static_cast<uint16_t>(light ? WATCH_SCAN_INTERVAL : PAIRING_SCAN_INTERVAL),  // 200 / 50 ms
      .scan_window = static_cast<uint16_t>(
          light ? WATCH_SCAN_WINDOW : (this->scan_full_ ? PAIRING_SCAN_INTERVAL : PAIRING_SCAN_WINDOW)),  // 10 / 25 (50) ms
      .scan_duplicate = BLE_SCAN_DUPLICATE_DISABLE,
  };
  esp_err_t err = esp_ble_gap_set_scan_params(&params);
  if (err == ESP_OK) {
    this->scan_applied_full_ = !light && this->scan_full_;
    if (this->scan_pending_ < 255)
      this->scan_pending_++;
    this->scan_set_at_ = millis();
  }
  if (err != ESP_OK) {
    ESP_LOGW(TAG, "Setting scan parameters failed: %s", esp_err_to_name(err));
    this->scanning_ = false;
  }
  // Scanning starts once the stack confirms the parameters (gap_event_handler).
}

void FastconController::scan_stop_() {
  esp_ble_gap_stop_scanning();
  this->scan_on_air_ = false;
}

void FastconController::scan_start_() {
  esp_err_t err = esp_ble_gap_start_scanning(0);
  if (err != ESP_OK)
    ESP_LOGW(TAG, "Starting the scan failed: %s", esp_err_to_name(err));
  else
    this->scan_on_air_ = true;
}

void FastconController::gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) {
  if (event == ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT && this->radio_priority_) {
    // Radio priority: the wanted scan may have changed while the stack was confirming (fastcon_radio.cpp).
    if (this->scan_pending_ > 0)
      this->scan_pending_--;
    if (this->scan_pending_ > 0 || !this->scanning_ || this->scan_paused_)
      return;  // a later set is still on its way, the scan is off, or paused for our frame
    if (!this->scan_light_ && this->scan_applied_full_ != this->scan_full_) {
      if (this->scan_on_air_)
        this->scan_stop_();
      this->scan_set_params_();  // the duty changed meanwhile: apply it, start on its confirmation
      return;
    }
    if (!this->scan_on_air_)
      this->scan_start_();
  } else if (event == ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT && this->scanning_) {
    if (this->scan_pending_ > 0)
      this->scan_pending_--;
    this->scan_start_();
  } else if (event == ESP_GAP_BLE_SCAN_START_COMPLETE_EVT && this->scanning_ &&
             param->scan_start_cmpl.status != ESP_BT_STATUS_SUCCESS) {
    ESP_LOGW(TAG, "Scan did not start, status %d", param->scan_start_cmpl.status);
  }
}

void FastconController::gap_scan_event_handler(const esp32_ble::BLEScanResult &scan_result) {
  if (scan_result.search_evt != ESP_GAP_SEARCH_INQ_RES_EVT)
    return;
  if (this->echo_watch_ && this->pairing_)
    this->echo_scan_(scan_result);  // fastcon_echo.cpp: copies of our own frames from relays (hashes only)
  if (!this->pairing_) {
    if (this->pairing_mode_ != nullptr)
      this->pairing_mode_->heard(scan_result);  // fastcon_pairing_mode.cpp: lamps that answer its own request
    if (this->watch_)
      this->watch_scan_(scan_result);  // fastcon_watch.cpp: count pairing traffic we did not send
    return;
  }
  if (this->listen_only_ && this->pairing_mode_ != nullptr)
    this->pairing_mode_->heard(scan_result);  // its request went out during a listen: both hear the answers
  this->pairing_heard_.adverts++;
  // Replies decoded below take this advert's address and RSSI for the link statistics.
  struct AdvertScope {
    FastconController *c;
    AdvertScope(FastconController *ctl, const esp32_ble::BLEScanResult *r) : c(ctl) { c->cur_advert_ = r; }
    ~AdvertScope() { c->cur_advert_ = nullptr; }
  } advert_scope(this, &scan_result);
  const uint8_t *adv = scan_result.ble_adv;
  const size_t total = scan_result.adv_data_len + scan_result.scan_rsp_len;
#ifdef FASTCON_LISTEN_LOG
  // An advert carrying the encrypted payload of a frame we sent, at any offset, in any relay form (also those the
  // decoders do not match, e.g. an old-protocol body with its CRC): no raw line (only that, not decoding).
  const bool holds_own = this->own_frames_.holds_payload(adv, total, millis());
#endif
  for (size_t i = 0; i + 1 < total;) {
    const uint8_t len = adv[i];
    if (len == 0 || i + 1 + len > total)
      break;
    // Manufacturer data of company 0xfff0, as the lamps send it.
    if (adv[i + 1] == ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE && len >= 3 + 16 && adv[i + 2] == 0xf0 &&
        adv[i + 3] == 0xff) {
      const uint8_t *data = adv + i + 4;
      const size_t data_len = len - 3;
      this->pairing_heard_.fastcon++;
      bool no_raw = false;  // this frame was logged decoded, or may be (our own frame): no raw line
      if (this->own_frames_.is_copy(data, data_len, millis())) {
        // A lamp's relayed copy of a frame we sent, in the plain form relays arrive in (fastcon_echo.h): never a
        // discovery answer, reply or heartbeat, and no raw line.
        this->pairing_heard_.own_copies++;
        no_raw = true;
      } else if (data[0] == 0xa5 && data[1] == 0x5a) {
        no_raw = this->pairing_handle_frame_(data + 2, data_len - 2, true);
      } else if (bridge_frame_layout(data, data_len) != BRIDGE_FRAME_NONE) {
        // Only filters: a frame in a bridge layout (utils.h) is never decoded. Heard directly from a sender that
        // pre-whitens like us (the phone app, another bridge) or from a raw-radio device (the app's device control
        // uploads); lamps' relays arrive plain (fastcon_echo.h), so it is not a relay: only counted. Decoded in the old framing, a long frame's first
        // byte reads as "type 1" and the discovery-answer decoder would log its bytes as a device ID; an
        // old-protocol one reads as a heartbeat of
        // another mesh. No raw LISTEN line for it either.
        this->pairing_heard_.whitened++;
        no_raw = true;
      } else if (!std::equal(std::begin(DEV_CTRL_UPLOAD_PREFIX), std::end(DEV_CTRL_UPLOAD_PREFIX), data)) {
        // (DEV_CTRL_UPLOAD_PREFIX frames are bridge-layout frames, already filtered above; kept as a guard.)
        no_raw = this->pairing_handle_frame_(data, data_len, false);
      }
#ifdef FASTCON_LISTEN_LOG
      // Diagnostic: every FastCon frame, raw only (tools parse "LISTEN <mac> rssi=.. len=.. raw=.."). Never a
      // decrypted view, and no raw line for a frame just logged as a REPLY (the log must not reveal key material).
      if (!no_raw && !holds_own) {
        char raw[3 * 32 + 1] = {0};
        const size_t n = std::min<size_t>(data_len, 31);
        for (size_t k = 0; k < n; k++)
          snprintf(raw + 3 * k, 4, "%02x ", data[k]);
        ESP_LOGI(TAG, "LISTEN %02x:%02x:%02x:%02x:%02x:%02x rssi=%d len=%u raw=%s", scan_result.bda[0],
                 scan_result.bda[1], scan_result.bda[2], scan_result.bda[3], scan_result.bda[4], scan_result.bda[5],
                 scan_result.rssi, (unsigned) data_len, raw);
      }
#else
      (void) no_raw;
#endif
    }
    i += len + 1;
  }
}

}  // namespace fastcon
}  // namespace esphome
