// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include "esphome/core/defines.h"
#if defined(USE_ESP32) && defined(USE_BRIDGE_LINK_PRIMARY)
// The primary: a GATT client that keeps one connection to the secondary's configured address. It never scans. Lamps
// come first: a connection attempt is given up as soon as MELK needs the radio's one connection initiator or its
// scanner, and none starts while FastCon sends.
#include <functional>
#include <vector>
#include <esp_gap_ble_api.h>
#include <esp_gattc_api.h>
#include "bridge_link.h"
#ifdef USE_BRIDGE_LINK_FASTCON
#include "esphome/components/fastcon/fastcon_readback.h"
#include "esphome/components/fastcon/fastcon_route.h"
#endif
#ifdef USE_TEXT_SENSOR
#include "esphome/components/text_sensor/text_sensor.h"
#endif

namespace esphome {
namespace bridge_link {

class BridgeLinkPrimary : public BridgeLink
#ifdef USE_BRIDGE_LINK_FASTCON
    , public fastcon::LampLink
#endif
{
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  void set_secondary_address(uint64_t address);
  // MELK in the same firmware: true while it needs the initiator or the scanner.
  void set_client_busy(std::function<bool()> &&f) { this->client_busy_ = std::move(f); }

#ifdef USE_BRIDGE_LINK_FASTCON
  // Light entities with send_from find the router at the controller (fastcon_route.h).
  void set_fastcon(fastcon::FastconController *f);
  Taken send_lamp(uint8_t light, const std::vector<uint8_t> &data, bool power, uint32_t &id) override;
  void lamp_routed(uint8_t light) override { this->core_.watch(light); }
#endif
  void on_link(bool up, const char *reason) override;
  void on_lamp_result(const LampSet &lamp, const char *result, const char *reason) override;

  void readback_now();  // ask about every light now
#ifdef USE_BRIDGE_LINK_FASTCON
  // Readback (fastcon_readback.h), off unless set: the secondary asks. Needs FastCon light entities.
  void set_readback(uint32_t settle_ms, uint32_t poll_ms) {
    this->readback_on_ = true;
    this->readback_.setup(settle_ms, poll_ms);
  }
#endif
#ifdef USE_TEXT_SENSOR
  void set_not_answering_sensor(text_sensor::TextSensor *s) { this->not_answering_sensor_ = s; }
#endif
  void update() override;
  void on_reply(const Reply &reply) override;
  void on_query_result(uint32_t id, const char *result, const char *reason) override;

  // Actions. The outcome arrives through on_result, a lamp's reply through on_reply.
  void query(const std::vector<int32_t> &light_ids);
  void lamp_set(int light, bool on, int brightness, int red, int green, int blue, int warm, int cold);

  void gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if, esp_ble_gattc_cb_param_t *param);
  void gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param);
  void ble_before_disabled_event_handler();

  bool send_chunk(uint8_t slot, const uint8_t *data, size_t len) override;
  void disconnect(uint8_t slot) override;

 protected:
  enum class State : uint8_t { OFF, REGISTERING, IDLE, OPENING, SETUP, READY, CLOSING, UNREGISTERING };
  void go_(State s);
  bool busy_() const { return this->client_busy_ && this->client_busy_(); }
  bool fastcon_scans_() const;  // pairing, a listen or the pairing watch
  bool fastcon_pairs_() const;  // searches for new lamps; not a listen
  void wait_for_scan_(uint32_t now);
  void open_();
  void step_done_(uint32_t now);
  void report_setup_(const char *failed);  // one log line per attempt; nullptr = the link is ready
  void unregister_();  // drops the connection or the attempt, whatever its state
  void cleanup_start_(uint32_t now);
  void cleanup_loop_(uint32_t now);  // closes a connection that came about too late
  void setup_failed_(const char *why, bool timeout = false);
  // No connection any more: log line and backoff. at_once: the stack refused the attempt without trying.
  void ended_(const char *why, bool at_once = false);

  void readback_setup_();
  void readback_loop_(uint32_t now);
  std::vector<uint8_t> readback_lights_() const;
#ifdef USE_BRIDGE_LINK_FASTCON
  fastcon::Readback readback_;
  fastcon::LampRouter router_;
  void route_setup_();
  // The link has taken this command: what this bridge still does for the lamp is out of date.
  void lamp_given_(const LampSet &l, uint32_t now);
#endif
  bool readback_on_{false}, readback_open_{false};  // open: its last query has no result yet
  uint32_t readback_id_{0};
  uint8_t readback_ids_[QUERY_IDS_MAX]{}, readback_count_{0};  // whom it asks
#ifdef USE_TEXT_SENSOR
  text_sensor::TextSensor *not_answering_sensor_{nullptr};
#endif

  State state_{State::OFF};
  uint32_t state_at_{0};
  esp_gatt_if_t gattc_if_{ESP_GATT_IF_NONE};
  uint16_t conn_id_{0}, start_{0}, end_{0}, rx_{0}, tx_{0}, cccd_{0};
  esp_bd_addr_t secondary_{};
  bool was_linked_{false};
  bool at_once_{false};      // the last attempt ended that way
  uint8_t cleanups_{0};      // tries left
  uint32_t cleanup_at_{0};
  uint8_t timeouts_{0};      // setups in a row that ran out of time
  // The current attempt, for its log line.
  static const uint8_t STEPS = 4;  // open, search, notify registration, CCCD write
  bool attempt_{false}, scanned_{false}, lamps_{false};  // the last two: other use of the radio meanwhile
  uint8_t step_{0};  // steps done; stays at STEPS until the connection ends
  uint32_t step_at_{0}, step_ms_[STEPS]{};
  int code_{0};  // the stack's status or reason for the end, 0 = none
  uint32_t wait_since_{0}, scan_at_{0};  // an attempt has waited for FastCon's scans since; the last scan
  uint32_t no_pairing_at_{0};            // the last time no pairing ran
  bool waiting_{false}, ignore_scan_{false};
  Backoff backoff_;
  std::function<bool()> client_busy_;
};

}  // namespace bridge_link
}  // namespace esphome
#endif
