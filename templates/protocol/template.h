// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Chris Valentino
#pragma once
// TEMPLATE: controller. Owns the BLE connection to one lamp at a time: connect on demand, write the frame
// bytes, disconnect after an idle timeout. See components/elk_bledom/elk_bledom.h and elk_bledom.cpp for the working
// version (open, discover service, write, idle disconnect).
#ifdef USE_ESP32

#include <string>
#include <vector>
#include <esp_gattc_api.h>
#include <esp_gap_ble_api.h>
#include "esphome/core/component.h"

namespace esphome {
namespace template_proto {  // TEMPLATE: rename the namespace

// Not derived from any BLE base class: esp32_ble calls these two methods because __init__.py registers the
// object with register_gattc_event_handler / register_ble_status_event_handler.
class TemplateController : public Component {  // TEMPLATE: rename
 public:
  void set_idle_timeout(uint32_t ms) { this->idle_timeout_ms_ = ms; }
  void setup() override;
  void write(const std::string &mac, const std::vector<uint8_t> &frame);  // TEMPLATE

  void gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if, esp_ble_gattc_cb_param_t *param);
  void ble_before_disabled_event_handler();

 protected:
  uint32_t idle_timeout_ms_{10000};
};

}  // namespace template_proto
}  // namespace esphome

#endif
