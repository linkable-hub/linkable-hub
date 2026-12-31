// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#ifdef USE_ESP32
#include "bridge_link.h"
#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <esp_system.h>
#include "esphome/components/esp32_ble/ble.h"
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#ifdef USE_WIFI
#include "esphome/components/wifi/wifi_component.h"
#endif
#ifdef USE_API
#include "esphome/components/api/api_server.h"
#endif
#ifdef USE_BRIDGE_LINK_FASTCON
#include "esphome/components/fastcon/fastcon_controller.h"
#endif

namespace esphome {
namespace bridge_link {

static const char *const TAG = "bridge_link";

void BridgeLink::setup_core_(Role role) {
  uint32_t first_id = 1;
  random_bytes(reinterpret_cast<uint8_t *>(&first_id), sizeof(first_id));
  this->core_.setup(role, this->key_.data(), &this->crypto_, this, this, first_id);
  this->key_.fill(0);  // the core has its own copy
#ifdef USE_BINARY_SENSOR
  if (this->linked_sensor_ != nullptr)
    this->linked_sensor_->publish_initial_state(false);
#endif
}

bool BridgeLink::ble_active_() { return esp32_ble::global_ble != nullptr && esp32_ble::global_ble->is_active(); }

bool BridgeLink::advertiser_free_() const {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr)
    return this->fastcon_->advertiser_free();
#endif
  return true;
}

void BridgeLink::status_loop_(uint32_t now) {
  if (this->status_set_ && elapsed(now, this->status_at_) < 1000)
    return;
  this->status_at_ = now;
  this->status_set_ = true;
  Status s;
#ifdef USE_WIFI
  s.wifi = wifi::global_wifi_component != nullptr && wifi::global_wifi_component->is_connected();
#endif
#ifdef USE_API
  s.api = api::global_api_server != nullptr && api::global_api_server->is_connected();
#endif
  s.uptime_s = millis_64() / 1000;
  s.free_heap = esp_get_free_heap_size();
  char built[Application::BUILD_TIME_STR_SIZE];
  App.get_build_time_string(built);
  strncpy(s.build, built, BUILD_MAX);
  this->core_.set_status(s);
}

void BridgeLink::update() {
#ifdef USE_SENSOR
  const uint32_t now = millis();
  if (this->last_heard_sensor_ != nullptr)
    this->last_heard_sensor_->publish_state(this->core_.heard() ? elapsed(now, this->core_.last_heard()) / 1000.0f : NAN);
  if (this->sent_sensor_ != nullptr)
    this->sent_sensor_->publish_state(this->core_.sent());
  if (this->received_sensor_ != nullptr)
    this->received_sensor_->publish_state(this->core_.received());
  if (this->refused_sensor_ != nullptr)
    this->refused_sensor_->publish_state(this->core_.refused());
  if (!this->core_.linked() && this->rssi_sensor_ != nullptr)
    this->rssi_sensor_->publish_state(NAN);
#endif
}

void BridgeLink::rssi_read_(int status, int rssi) {
#ifdef USE_SENSOR
  if (status == 0 && rssi != 127 && this->core_.linked() && this->rssi_sensor_ != nullptr)
    this->rssi_sensor_->publish_state(rssi);
#endif
}

void BridgeLink::on_link(bool up, const char *reason) {
  const uint32_t now = millis();
  if (up) {
    this->linked_at_ = now;
    this->rssi_at_ = now - RSSI_INTERVAL_MS;  // read it now
    ESP_LOGI(TAG, "Linked and authenticated");
  } else {
    ESP_LOGW(TAG, "Link down after %" PRIu32 " s: %s", elapsed(now, this->linked_at_) / 1000, reason);
  }
#ifdef USE_BINARY_SENSOR
  if (this->linked_sensor_ != nullptr)
    this->linked_sensor_->publish_state(up);
  // Without the link nothing is known about the other bridge.
  if (!up && this->peer_wifi_sensor_ != nullptr)
    this->peer_wifi_sensor_->invalidate_state();
  if (!up && this->peer_api_sensor_ != nullptr)
    this->peer_api_sensor_->invalidate_state();
#endif
  this->update();
}

void BridgeLink::on_status(const Status &s) {
  ESP_LOGD(TAG, "Other bridge: Wi-Fi %s, API client %s, up %" PRIu32 " s, free heap %" PRIu32 ", built %s",
           s.wifi ? "up" : "down", s.api ? "yes" : "no", s.uptime_s, s.free_heap, s.build);
#ifdef USE_BINARY_SENSOR
  if (this->peer_wifi_sensor_ != nullptr)
    this->peer_wifi_sensor_->publish_state(s.wifi);
  if (this->peer_api_sensor_ != nullptr)
    this->peer_api_sensor_->publish_state(s.api);
#endif
#ifdef USE_SENSOR
  if (this->peer_heap_sensor_ != nullptr)
    this->peer_heap_sensor_->publish_state(s.free_heap);
#endif
}

void BridgeLink::on_refused(const char *reason) {
  // Anyone in range can cause these: one line per 10 s, the counter has them all. Never any bytes.
  const uint32_t now = millis();
  if (this->refused_logged_ && elapsed(now, this->refused_logged_at_) < 10000)
    return;
  this->refused_logged_ = true;
  this->refused_logged_at_ = now;
  ESP_LOGW(TAG, "Refused: %s (%" PRIu32 " so far)", reason, this->core_.refused());
}

void BridgeLink::result_(const char *command, uint32_t id, int light, const char *result, const char *reason) {
  ESP_LOGI(TAG, "%s %08" PRIx32 " (light %d): %s%s%s", command, id, light, result, *reason ? ", " : "", reason);
  LinkResult r{command, id, light, result, reason};
  this->result_cb_.call(r);
}

void BridgeLink::on_lamp_result(const LampSet &lamp, const char *result, const char *reason) {
  this->result_("lamp_set", lamp.id, lamp.light, result, reason);
}

void BridgeLink::on_query_result(uint32_t id, const char *result, const char *reason) {
  this->result_("query", id, 0, result, reason);
}

void BridgeLink::on_reply(const Reply &r) {
  LinkReply out{r.light, r.kind, r.rssi, r.strong, ""};
  for (size_t i = 0; i < r.len; i++) {  // by hand: ESPHome 2026.12 dropped its format_hex()
    char byte[3];
    snprintf(byte, sizeof(byte), "%02x", r.data[i]);
    out.data_hex += byte;
  }
  ESP_LOGI(TAG, "Reply from light %d, kind %d, %d dBm, %s", out.light, out.kind, out.rssi, r.strong ? "strong" : "weak");
  this->reply_cb_.call(out);
}

void BridgeLink::dump_common_(const char *role) {
  ESP_LOGCONFIG(TAG,
                "Bridge link:\n"
                "  Role: %s\n"
                "  Linked: %s",
                role, YESNO(this->core_.linked()));
}

}  // namespace bridge_link
}  // namespace esphome
#endif
