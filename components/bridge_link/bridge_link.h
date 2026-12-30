// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#ifdef USE_ESP32
// ESPHome side of the bridge link, shared by both roles: configuration, entities, triggers and status. The Bluetooth
// parts are bridge_link_primary.h (GATT client) and bridge_link_secondary.h (GATT server); the protocol is
// bridge_link_core.h.
#include <array>
#include <string>
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/defines.h"
#ifdef USE_BINARY_SENSOR
#include "esphome/components/binary_sensor/binary_sensor.h"
#endif
#ifdef USE_SENSOR
#include "esphome/components/sensor/sensor.h"
#endif
#ifdef USE_TEXT_SENSOR
#include "esphome/components/text_sensor/text_sensor.h"
#endif
#include "bridge_link_core.h"
#include "bridge_link_crypto.h"

namespace esphome {
#ifdef USE_BRIDGE_LINK_FASTCON
namespace fastcon {
class FastconController;
}
#endif
namespace bridge_link {

// 128-bit UUIDs of the link's GATT service, little-endian as Bluedroid takes them. Random numbers.
static const uint8_t UUID_SERVICE[16] = {0x5a, 0x0e, 0x37, 0xc1, 0x94, 0x6b, 0x28, 0x9d,
                                         0x1f, 0x4c, 0x72, 0xb0, 0x01, 0x00, 0xe6, 0x83};
static const uint8_t UUID_RX[16] = {0x5a, 0x0e, 0x37, 0xc1, 0x94, 0x6b, 0x28, 0x9d,
                                    0x1f, 0x4c, 0x72, 0xb0, 0x02, 0x00, 0xe6, 0x83};  // primary writes
static const uint8_t UUID_TX[16] = {0x5a, 0x0e, 0x37, 0xc1, 0x94, 0x6b, 0x28, 0x9d,
                                    0x1f, 0x4c, 0x72, 0xb0, 0x03, 0x00, 0xe6, 0x83};  // secondary notifies
static const uint16_t UUID_CCCD = 0x2902;
static const uint32_t RSSI_INTERVAL_MS = 30000;

struct LinkResult {  // on_result: what became of a lamp command or query
  std::string command;  // lamp_set | query
  uint32_t id;
  int light;            // 0 for a query
  std::string result;   // accepted | sent | refused | no_answer | replaced | not_confirmed
  std::string reason;
};
struct LinkReply {  // on_reply: a lamp's answer heard by the secondary
  int light, kind, rssi;
  bool strong;
  std::string data_hex;
};

class BridgeLink : public PollingComponent, public LinkApp, public Transport {
 public:
  float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH; }
  void update() override;
  void set_link_key(const std::array<uint8_t, KEY_LEN> &key) { this->key_ = key; }
#ifdef USE_BRIDGE_LINK_FASTCON
  void set_fastcon(fastcon::FastconController *f) { this->fastcon_ = f; }
#endif
#ifdef USE_BINARY_SENSOR
  void set_linked_sensor(binary_sensor::BinarySensor *s) { this->linked_sensor_ = s; }
  void set_peer_wifi_sensor(binary_sensor::BinarySensor *s) { this->peer_wifi_sensor_ = s; }
  void set_peer_api_sensor(binary_sensor::BinarySensor *s) { this->peer_api_sensor_ = s; }
#endif
#ifdef USE_SENSOR
  void set_rssi_sensor(sensor::Sensor *s) { this->rssi_sensor_ = s; }
  void set_last_heard_sensor(sensor::Sensor *s) { this->last_heard_sensor_ = s; }
  void set_sent_sensor(sensor::Sensor *s) { this->sent_sensor_ = s; }
  void set_received_sensor(sensor::Sensor *s) { this->received_sensor_ = s; }
  void set_refused_sensor(sensor::Sensor *s) { this->refused_sensor_ = s; }
  void set_peer_free_heap_sensor(sensor::Sensor *s) { this->peer_heap_sensor_ = s; }
#endif
  void add_on_result_callback(std::function<void(const LinkResult &)> &&cb) { this->result_cb_.add(std::move(cb)); }
  void add_on_reply_callback(std::function<void(const LinkReply &)> &&cb) { this->reply_cb_.add(std::move(cb)); }
  const LinkCore &core() const { return this->core_; }

  // LinkApp: what both roles share. Requests of the other role are refused here.
  void on_link(bool up, const char *reason) override;
  void on_status(const Status &status) override;
  void on_refused(const char *reason) override;
  uint8_t do_query(const Query &) override { return REASON_NO_FASTCON; }
  uint8_t do_lamp_set(const LampSet &) override { return REASON_NO_FASTCON; }
  bool lamp_aired(uint8_t, uint32_t) override { return false; }
  void on_lamp_result(const LampSet &lamp, const char *result, const char *reason) override;
  void on_query_result(uint32_t id, const char *result, const char *reason) override;
  void on_reply(const Reply &reply) override;

 protected:
  void setup_core_(Role role);
  void status_loop_(uint32_t now);
  void dump_common_(const char *role);
  static bool ble_active_();
  bool advertiser_free_() const;  // FastCon neither sends nor waits for anything (true without fastcon)
  void rssi_read_(int status, int rssi);
  void result_(const char *command, uint32_t id, int light, const char *result, const char *reason);

  LinkCore core_;
  MbedCrypto crypto_;
  std::array<uint8_t, KEY_LEN> key_{};
  uint32_t status_at_{0}, rssi_at_{0}, linked_at_{0}, refused_logged_at_{0};
  bool status_set_{false}, refused_logged_{false};
#ifdef USE_BRIDGE_LINK_FASTCON
  fastcon::FastconController *fastcon_{nullptr};
#endif
#ifdef USE_BINARY_SENSOR
  binary_sensor::BinarySensor *linked_sensor_{nullptr}, *peer_wifi_sensor_{nullptr}, *peer_api_sensor_{nullptr};
#endif
#ifdef USE_SENSOR
  sensor::Sensor *rssi_sensor_{nullptr}, *last_heard_sensor_{nullptr}, *sent_sensor_{nullptr},
      *received_sensor_{nullptr}, *refused_sensor_{nullptr}, *peer_heap_sensor_{nullptr};
#endif
  CallbackManager<void(const LinkResult &)> result_cb_;
  CallbackManager<void(const LinkReply &)> reply_cb_;
};

class ResultTrigger : public Trigger<const LinkResult &> {
 public:
  explicit ResultTrigger(BridgeLink *p) {
    p->add_on_result_callback([this](const LinkResult &r) { this->trigger(r); });
  }
};
class ReplyTrigger : public Trigger<const LinkReply &> {
 public:
  explicit ReplyTrigger(BridgeLink *p) {
    p->add_on_reply_callback([this](const LinkReply &r) { this->trigger(r); });
  }
};

}  // namespace bridge_link
}  // namespace esphome
#endif
