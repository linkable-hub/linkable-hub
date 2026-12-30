// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include "esphome/core/defines.h"
#if defined(USE_ESP32) && defined(USE_BRIDGE_LINK_SECONDARY)
// The secondary: a GATT server the primary connects to. It advertises (connectable, flags only) while it is not linked
// and FastCon has nothing to send. FastCon owns the radio's one legacy advertiser: its set_before_advert() hook ends
// the link's advert before every FastCon frame.
#include <esp_gap_ble_api.h>
#include <esp_gatts_api.h>
#include <esp_timer.h>
#include "bridge_link.h"

namespace esphome {
namespace bridge_link {

class BridgeLinkSecondary : public BridgeLink {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;

  // Test action: Wi-Fi off for 30..300 s, then on again by itself. A restart also brings it back, and a hardware timer
  // restarts the bridge if Wi-Fi is not connected 5 minutes after the pause.
  void wifi_pause(int seconds);

  void gatts_event_handler(esp_gatts_cb_event_t event, esp_gatt_if_t gatts_if, esp_ble_gatts_cb_param_t *param);
  void gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param);
  void ble_before_disabled_event_handler();

  bool send_chunk(uint8_t slot, const uint8_t *data, size_t len) override;
  void disconnect(uint8_t slot) override;
  void forget(uint8_t slot) override;
  void on_link(bool up, const char *reason) override;
  uint8_t do_query(const Query &query) override;
  uint8_t do_lamp_set(const LampSet &lamp) override;
  void do_cancel(const Cancel &cancel) override;
  bool lamp_aired(uint8_t light, uint32_t since) override;

 protected:
  enum class Service : uint8_t { OFF, STARTING, READY };
  enum class WifiPause : uint8_t { NONE, OFF, RETURNING };
  struct Conn {
    bool used{false};
    uint16_t conn_id{0};
    esp_bd_addr_t bda{};
  };
  void service_loop_(uint32_t now);
  void service_failed_(const char *step);
  void advert_loop_(uint32_t now);
  void stop_advert_();
  void wifi_loop_(uint32_t now);
  int slot_of_(uint16_t conn_id) const;

  Service service_{Service::OFF};
  uint32_t service_at_{0};
  bool service_tried_{false};
  esp_gatt_if_t gatts_if_{ESP_GATT_IF_NONE};
  uint16_t handle_{0}, rx_{0}, tx_{0};
  Conn conns_[LinkCore::SLOTS];
  bool advertising_{false}, clear_advert_{false}, was_free_{false};
  uint32_t advert_at_{0}, free_at_{0}, clear_at_{0};
  WifiPause wifi_pause_{WifiPause::NONE};
  uint32_t wifi_at_{0}, wifi_ms_{0};
  esp_timer_handle_t wifi_timer_{nullptr};
};

}  // namespace bridge_link
}  // namespace esphome
#endif
