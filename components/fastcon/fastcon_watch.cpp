// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Pairing watch. This bridge cannot hear its own adverts, so any discovery request, discovery answer or pairing
// reply heard while it is not pairing came from another controller, such as the BRMesh app. Counted in the BLE task, reported from the main loop at most
// every 30 s. Senders repeat each frame many times, so identical frames are counted once per 30 s window (a
// small ring of frame hashes, so memory stays bounded). The scan is light (10 ms every 200 ms) and restarted if
// it goes quiet. The watch only listens: it never sends anything. Lamp heartbeats it hears (a lamp just paired or
// regrouped by the phone app) are decoded too, for their version and capability bits (fastcon_heartbeat.cpp).
#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.watch";

void FastconController::watch_scan_(const esp32_ble::BLEScanResult &scan_result) {
  this->watch_adverts_++;
  const uint8_t *adv = scan_result.ble_adv;
  const size_t total = scan_result.adv_data_len + scan_result.scan_rsp_len;
  for (size_t i = 0; i + 1 < total;) {
    const uint8_t len = adv[i];
    if (len == 0 || i + 1 + len > total)
      break;
    if (adv[i + 1] == ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE && len >= 3 + 16 && adv[i + 2] == 0xf0 &&
        adv[i + 3] == 0xff) {
      const uint8_t *data = adv + i + 4;
      size_t data_len = len - 3;
      bool new_protocol = false;
      if (data_len >= 2 && data[0] == 0xa5 && data[1] == 0x5a) {
        data += 2;
        data_len -= 2;
        new_protocol = true;
      }
      if (this->own_frames_.is_copy(adv + i + 4, len - 3, millis())) {
        // A relayed copy of a frame we sent (e.g. our pairing frames, relayed after the pairing stopped): not
        // someone else's pairing traffic.
      } else if (data_len >= 4 && !new_protocol && bridge_frame_layout(data, data_len) != BRIDGE_FRAME_NONE) {
        // A frame in a bridge layout (utils.h: the app's or another bridge's, a device's control upload): its
        // header would read as a discovery answer (long frames) or a heartbeat (old ones). Only filtered: not
        // pairing traffic.
      } else if (data_len >= 4) {
        const uint8_t type = ((data[0] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 0x07;
        const bool sized = new_protocol ? data_len == 22 : (data_len == 16 || data_len == 24);
        if (sized && type == 3 && !new_protocol) {
          uint8_t payload[HEARTBEAT_LEN];
          if (this->heartbeat_decrypt_(data, data_len, payload, nullptr))
            this->heartbeat_note_(payload, (data[0] ^ DEFAULT_ENCRYPT_KEY[0]) & 0x0f, false);
        }
        if (sized && type <= 2) {
          // Count each distinct frame once per window.
          const uint32_t now = millis();
          if (this->watch_seen_count_ == 0 || now - this->watch_window_start_ >= WATCH_REPORT_MS) {
            this->watch_window_start_ = now;
            this->watch_seen_count_ = 0;
            this->watch_seen_next_ = 0;
          }
          uint32_t hash = 2166136261u ^ (new_protocol ? 1u : 0u);
          for (size_t k = 0; k < data_len; k++)
            hash = (hash ^ data[k]) * 16777619u;
          bool seen = false;
          for (size_t k = 0; k < this->watch_seen_count_; k++)
            if (this->watch_seen_[k] == hash)
              seen = true;
          if (seen) {
            i += len + 1;
            continue;
          }
          this->watch_seen_[this->watch_seen_next_] = hash;
          this->watch_seen_next_ = (this->watch_seen_next_ + 1) % WATCH_SEEN;
          if (this->watch_seen_count_ < WATCH_SEEN)
            this->watch_seen_count_++;
          if (type == 0)
            this->watch_requests_++;
          else if (type == 1 && (this->pairing_mode_ == nullptr || !this->pairing_mode_->listening()))
            this->watch_answers_++;  // while the pairing mode listens it is most likely the answer to our own request
          else if (type == 2)
            this->watch_replies_++;
        }
      }
    }
    i += len + 1;
  }
}

void FastconController::watch_keep_scanning_(uint32_t now) {
  if (!this->scanning_ || !this->scan_light_) {
    this->pairing_set_scanning_(true, true);  // restarted after every pairing or listen session
    if (!this->watch_scan_on_)
      ESP_LOGI(TAG, "Pairing watch on");
    this->watch_scan_on_ = true;
    this->watch_scan_check_time_ = now;
    this->watch_scan_check_count_ = this->watch_adverts_.load();
  }
  // Any home has some BLE traffic: nothing heard for a while means the scan stopped. Start it again.
  if (now - this->watch_scan_check_time_ >= WATCH_SCAN_CHECK_MS) {
    const uint32_t heard = this->watch_adverts_.load();
    if (heard == this->watch_scan_check_count_) {
      this->watch_scan_restarts_++;
      ESP_LOGW(TAG, "Pairing watch heard nothing for %u s, starting the scan again", (unsigned) (WATCH_SCAN_CHECK_MS / 1000));
      this->pairing_set_scanning_(false);
      this->pairing_set_scanning_(true, true);
    }
    this->watch_scan_check_time_ = now;
    this->watch_scan_check_count_ = heard;
  }
}

void FastconController::watch_loop_(uint32_t now) {
  if (!this->watch_)
    return;
  // While pairing/listening that scan runs (and its own traffic is not counted here).
  // A MELK scan has the scanner: the watch scan starts again once it ends.
  // The pairing mode's scan after its own request goes on until its window is over.
  const bool asked = this->pairing_mode_ != nullptr && this->pairing_mode_->listening();
  if (!this->pairing_ && !asked && !this->external_scan_busy_now_())
    this->watch_keep_scanning_(now);
  const uint32_t r = this->watch_requests_.load(), a = this->watch_answers_.load(), p = this->watch_replies_.load();
  if (r == this->watch_reported_[0] && a == this->watch_reported_[1] && p == this->watch_reported_[2])
    return;
  if (this->watch_last_report_ != 0 && now - this->watch_last_report_ < WATCH_REPORT_MS)
    return;
  const uint32_t dr = r - this->watch_reported_[0], da = a - this->watch_reported_[1], dp = p - this->watch_reported_[2];
  this->watch_reported_[0] = r;
  this->watch_reported_[1] = a;
  this->watch_reported_[2] = p;
  this->watch_last_report_ = now ? now : 1;
  ESP_LOGW(TAG, "Pairing traffic not from this bridge: %u discovery requests, %u lamp answers, %u pairing replies",
           (unsigned) dr, (unsigned) da, (unsigned) dp);
  this->pairing_seen_callbacks_.call(dr, da, dp);
}

}  // namespace fastcon
}  // namespace esphome
