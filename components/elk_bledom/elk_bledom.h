// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#ifdef USE_ESP32

#include <deque>
#include <functional>
#include <string>
#include <utility>
#include <vector>
#include <esp_gattc_api.h>
#include <esp_gap_ble_api.h>
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/components/esp32_ble/ble_scan_result.h"
#include "elk_bledom_frames.h"
#include "elk_bledom_scan.h"

namespace esphome {
namespace elk_bledom {

// Frame parser, kept free of ESPHome types so it can be tested on the host.
// Frames are separated by ';', ',' or newline. Inside a frame, spaces, tabs, ':', '-' and '\r' are filler.
// A frame must be 9 bytes 7E..EF (plain) or 21 bytes AA..55 (the old encrypted variant). Returns an
// error text, or nullptr when every frame is valid; on error `out` is cleared (nothing partial is sent).
static const size_t ELK_BLEDOM_MAX_FRAMES = 32;
const char *elk_bledom_parse_frames(const std::string &in, std::vector<std::vector<uint8_t>> &out);

class ElkBledomController : public Component {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH; }

  void set_idle_timeout(uint32_t ms) { this->idle_timeout_ = ms; }
  void set_write_spacing(uint32_t ms) { this->write_spacing_ = ms; }
  // Raw writes (write()) are limited to the live commands in ELK_BLEDOM_LIVE_COMMANDS (plus scene DIY frames) unless
  // allow_persistent_commands is true in YAML; stored settings, clock sync, unknown commands and the undecodable
  // 21-byte AA..55 frames are refused.
  void set_allow_persistent_commands(bool allow) { this->allow_persistent_ = allow; }

  // API actions. mac "BE:28:4A:00:00:00"; data_hex: see elk_bledom_parse_frames. A write request with any frame that is
  // not a known live command (elk_bledom_gate_reason) is refused as a whole (status "refused_persistent") unless
  // allow_persistent_commands is true.
  void write(const std::string &mac, const std::string &data_hex);
  void read(const std::string &mac);
  // Light platform: queue frames for one lamp. A job with the same non-zero tag that has not started yet is
  // replaced (only the latest desired state is sent); a job that already wrote is never interrupted.
  void write_frames(const uint8_t mac[6], std::vector<std::vector<uint8_t>> frames, uint8_t tag);
  // Light platform: queue a desired light state (coalesced like ELK_BLEDOM_TAG_LIGHT frames). Its frames are chosen when
  // it starts: only what changed while the lamp is known to be on, else the full sequence (elk_bledom_state_frames).
  // fade_end: the final write of a transition, dropped if exactly this state was already sent on this link.
  void write_state(const uint8_t mac[6], bool on, const ElkBledomSnap &snap, bool fade_end = false);
  void disconnect();
  // Self-test: the last command for a lamp, a queued one first (it is what was asked for), else the last one that went
  // out whole since boot. on and snap are filled for STATE only.
  ElkBledomSentKind last_command(const uint8_t mac[6], bool &on, ElkBledomSnap &snap) const;

  void gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if, esp_ble_gattc_cb_param_t *param);
  void ble_before_disabled_event_handler();

  // MELK scan (read-only): a passive scan for `seconds` (1..30) that records every MELK advertiser (elk_bledom_scan.h) and
  // reports one line + one on_scan_seen per lamp, then one on_scan_done. It sends nothing on air (no scan requests,
  // no connections, no writes). Refused (on_scan_done status "refused") while another scan runs (another MELK scan,
  // or the one other_scan_busy names, e.g. a FastCon pairing/listen) or while a MELK connection is being set up.
  // While it runs, no new MELK connection is opened: queued jobs for another lamp wait until it ends (at most 30 s);
  // a lamp already connected keeps being written.
  void scan(int32_t seconds);
  // The scanner is in use (parameters sent or scanning). Reporting afterwards no longer uses the radio.
  bool scan_running() const { return this->scan_state_ == ScanState::SETTING || this->scan_state_ == ScanState::SCANNING; }
  // A lamp connection is being set up or torn down, or a job waits for one: the radio's one connection initiator is
  // needed. components/bridge_link keeps out of the way while this is true.
  bool connect_busy() const {
    return this->state_ == State::REGISTERING || this->state_ == State::CONNECTING ||
           this->state_ == State::DISCOVERING || this->state_ == State::DISCONNECTING ||
           (this->state_ != State::READY && !this->jobs_.empty());
  }
  // Another component's scan: returns why it is busy, or nullptr when it is not (wired in __init__.py).
  void set_other_scan_busy(std::function<const char *()> &&f) { this->other_scan_busy_ = std::move(f); }
  void gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param);
  void gap_scan_event_handler(const esp32_ble::BLEScanResult &scan_result);
  void add_on_scan_seen_callback(std::function<void(const ElkBledomSeen &)> &&cb) { this->seen_cb_.add(std::move(cb)); }
  void add_on_scan_done_callback(std::function<void(const ElkBledomScanSummary &)> &&cb) {
    this->done_cb_.add(std::move(cb));
  }

  void add_on_read_callback(std::function<void(std::string, std::string)> &&cb) { this->read_cb_.add(std::move(cb)); }
  // Called at the end of the controller call that caused the status, so a callback may call any method here.
  void add_on_status_callback(std::function<void(std::string, std::string)> &&cb) {
    this->status_cb_.add(std::move(cb));
  }

 protected:
  enum class State { UNREGISTERED, REGISTERING, IDLE, CONNECTING, DISCOVERING, READY, DISCONNECTING };
  // OFF -> SETTING (parameters sent, waiting for the stack) -> SCANNING -> REPORTING (one lamp per loop pass) -> OFF
  enum class ScanState { OFF, SETTING, SCANNING, REPORTING };

  bool parse_mac_(const std::string &s, uint8_t out[6]);
  std::string mac_str_(const uint8_t mac[6]) const;
  void status_(const char *status);
  void queue_status_(std::string mac, const char *status);
  void deliver_statuses_();
  // Delivers the waiting statuses when a public method returns, whichever return it takes.
  struct StatusFlush {
    ElkBledomController *c;
    ~StatusFlush() { c->deliver_statuses_(); }
  };
  void write_error_(esp_err_t err);
  ElkBledomSent *find_sent_(const uint8_t mac[6]);
  void remember_sent_(const ElkBledomJob &job, bool done);
  void status_for_(const uint8_t mac[6], const char *status);
  void fail_front_(const char *status, bool count = true);
  void fail_all_(const char *status);
  void start_connect_();
  void close_();
  void set_idle_();
  void keep_failed_(const uint8_t mac[6]);
  void scan_loop_(uint32_t now);
  void scan_finish_(const char *status, const char *reason);
  void scan_refuse_(int32_t seconds, const char *reason);

  State state_{State::UNREGISTERED};
  esp_gatt_if_t gattc_if_{ESP_GATT_IF_NONE};
  uint16_t conn_id_{0xFFFF};
  uint8_t bda_[6]{};
  uint16_t svc_start_{0}, svc_end_{0};
  uint16_t fff3_handle_{0};
  bool read_pending_{false};
  bool cancel_pending_{false};  // a connect we no longer want: close it when its OPEN_EVT arrives
  uint32_t register_retry_at_{0};
  uint32_t state_since_{0};
  uint32_t last_activity_{0};
  uint32_t last_write_{0};
  uint32_t idle_timeout_{15000};  // 0 = stay connected to the last lamp and reconnect after a drop
  uint32_t write_spacing_{100};
  bool allow_persistent_{false};
  ElkBledomLanded landed_{};           // what was last sent on the current connection; reset on connect/disconnect
  uint8_t keep_mac_[6]{};         // stay-connected mode: the lamp to hold a connection to
  bool keep_valid_{false};
  uint8_t keep_failures_{0};      // failed reconnects in a row to the kept lamp
  uint32_t reconnect_at_{0};
  uint32_t ready_since_{0};       // when the current link became usable (READY)
  uint8_t write_errors_{0};       // failed write or read calls in a row on the current link
  std::deque<ElkBledomJob> jobs_;
  std::vector<ElkBledomSent> sent_;    // last command per lamp (at most MAX_SENT lamps)
  std::deque<std::pair<std::string, const char *>> statuses_;  // address, status: waiting for deliver_statuses_
  bool delivering_{false};
  ScanState scan_state_{ScanState::OFF};
  int32_t scan_seconds_{0};
  uint32_t scan_since_{0};
  size_t scan_report_next_{0};
  ElkBledomScanTable scan_table_;
  ElkBledomScanSummary scan_summary_;
  std::function<const char *()> other_scan_busy_;
  CallbackManager<void(const ElkBledomSeen &)> seen_cb_;
  CallbackManager<void(const ElkBledomScanSummary &)> done_cb_;
  CallbackManager<void(std::string, std::string)> read_cb_;
  CallbackManager<void(std::string, std::string)> status_cb_;
};

class ReadTrigger : public Trigger<std::string, std::string> {
 public:
  explicit ReadTrigger(ElkBledomController *parent) {
    parent->add_on_read_callback([this](std::string mac, std::string hex) { this->trigger(mac, hex); });
  }
};

class ScanSeenTrigger : public Trigger<const ElkBledomSeen &> {
 public:
  explicit ScanSeenTrigger(ElkBledomController *parent) {
    parent->add_on_scan_seen_callback([this](const ElkBledomSeen &lamp) { this->trigger(lamp); });
  }
};

class ScanDoneTrigger : public Trigger<const ElkBledomScanSummary &> {
 public:
  explicit ScanDoneTrigger(ElkBledomController *parent) {
    parent->add_on_scan_done_callback([this](const ElkBledomScanSummary &scan) { this->trigger(scan); });
  }
};

class StatusTrigger : public Trigger<std::string, std::string> {
 public:
  explicit StatusTrigger(ElkBledomController *parent) {
    parent->add_on_status_callback([this](std::string mac, std::string s) { this->trigger(mac, s); });
  }
};

}  // namespace elk_bledom
}  // namespace esphome

#endif
