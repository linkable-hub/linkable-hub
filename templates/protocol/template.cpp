// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Chris Valentino
// TEMPLATE: controller implementation. Copy the connect/write/idle-disconnect state machine from
// components/elk_bledom/elk_bledom.cpp and change the service/characteristic UUIDs to the lamp's.
#ifdef USE_ESP32
#include "template.h"

namespace esphome {
namespace template_proto {

void TemplateController::setup() {}  // TEMPLATE

void TemplateController::write(const std::string &mac, const std::vector<uint8_t> &frame) {  // TEMPLATE
  (void) mac;
  (void) frame;
}

// TEMPLATE: handle ESP_GATTC_OPEN_EVT, SEARCH_CMPL_EVT, DISCONNECT_EVT, ... (see elk_bledom.cpp).
void TemplateController::gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if,
                                             esp_ble_gattc_cb_param_t *param) {
  (void) event;
  (void) gattc_if;
  (void) param;
}

// TEMPLATE: close any open connection before Bluetooth is disabled.
void TemplateController::ble_before_disabled_event_handler() {}

}  // namespace template_proto
}  // namespace esphome

#endif
