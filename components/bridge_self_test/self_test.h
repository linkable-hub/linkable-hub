// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Bridge self-test (docs/SELF_TEST.md): runs a fixed, harmless sequence on one lamp the user names and writes a
// report block to the log (and to Home Assistant) that the user pastes into a compatibility report. Compiled only
// when the `bridge_self_test:` block is in the YAML.
#pragma once
#include "esphome/core/defines.h"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>
#include "self_test_core.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/preferences.h"
#include "esphome/components/text_sensor/text_sensor.h"
#ifdef USE_BRIDGE_SELF_TEST_FASTCON
#include "self_test_fastcon.h"
#endif
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM
#include "self_test_elk_bledom.h"
#endif

namespace esphome {
namespace bridge_self_test {

class BridgeSelfTest : public Component {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  // After the protocol controllers, so their callbacks exist.
  float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH - 1.0f; }

#ifdef USE_BRIDGE_SELF_TEST_FASTCON
  void set_fastcon(fastcon::FastconController *c) { this->fastcon_ = c; }
#endif
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM
  void set_elk_bledom(elk_bledom::ElkBledomController *c) { this->elk_bledom_ = c; }
#endif
  void set_summary_sensor(text_sensor::TextSensor *s) { this->summary_ = s; }
  void set_firmware(const std::string &v) { this->firmware_ = v; }
  void set_esphome_version(const std::string &v) { this->esphome_ = v; }
  void set_step_interval(uint32_t ms) { this->cfg_.step_interval_ms = ms; }
  void set_step_timeout(uint32_t ms) { this->cfg_.step_timeout_ms = ms; }

  // API / button actions. Each refuses (one log line, nothing sent) while a test runs or the protocol is busy.
  void start_fastcon(int32_t light_id);
  void start_elk_bledom(const std::string &mac);
  void start_melk(const std::string &mac) { this->start_elk_bledom(mac); }  // the name up to 0.1.0
  void cancel();
  bool running() const { return this->runner_.running(); }

  // report (the whole block, lines ending in "\n") and summary (one line).
  void add_on_report_callback(std::function<void(std::string, std::string)> &&cb) { this->report_cb_.add(std::move(cb)); }
  const std::string &last_report() const { return this->last_report_; }
  const uint8_t *salt() const { return this->salt_; }

 protected:
  bool begin_(Driver *d, uint32_t now);
  void publish_(const std::string &s);
  void report_();
  std::string chip_() const;

  RunnerConfig cfg_{2500, 20000, 8000};
  Runner runner_;
  Driver *driver_{nullptr};
#ifdef USE_BRIDGE_SELF_TEST_FASTCON
  fastcon::FastconController *fastcon_{nullptr};
  FastconSelfTest *fastcon_test_{nullptr};
#endif
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM
  elk_bledom::ElkBledomController *elk_bledom_{nullptr};
  ElkBledomSelfTest *elk_bledom_test_{nullptr};
#endif
  text_sensor::TextSensor *summary_{nullptr};
  std::string firmware_{"unknown"};
  std::string esphome_{"unknown"};
  uint8_t salt_[SALT_LEN]{};
  ESPPreferenceObject salt_pref_;
  std::string last_report_;
  CallbackManager<void(std::string, std::string)> report_cb_;
};

class ReportTrigger : public Trigger<std::string, std::string> {
 public:
  explicit ReportTrigger(BridgeSelfTest *parent) {
    parent->add_on_report_callback([this](std::string report, std::string summary) { this->trigger(report, summary); });
  }
};

}  // namespace bridge_self_test
}  // namespace esphome
