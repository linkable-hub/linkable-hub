// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Self-test driver for one MELK lamp (docs/SELF_TEST.md). Steps are light states queued with
// ElkBledomController::write_state (power, color and brightness frames only). MELK lamps report nothing back, so a step
// is "sent" once its frames were written; the person watching the lamp says what it did.
#pragma once
#include "esphome/core/defines.h"
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM

#include <cstdint>
#include <functional>
#include <string>
#include <vector>
#include "self_test_core.h"
#include "esphome/components/elk_bledom/elk_bledom.h"

namespace esphome {
namespace bridge_self_test {

class ElkBledomSelfTest : public Driver {
 public:
  explicit ElkBledomSelfTest(elk_bledom::ElkBledomController *c);
  // The lamp for the next test ("BE:28:4A:00:00:00"). false: not an address.
  bool configure(const std::string &mac);
  void set_salt(const uint8_t *salt) { this->salt_ = salt; }
  // Why another component's scan makes a test impossible now (FastCon pairing), or nullptr.
  void set_other_busy(std::function<const char *()> &&f) { this->other_busy_ = std::move(f); }

  const char *refuse_reason() const override;
  void prepare_start(uint32_t now) override;
  bool prepare_done(uint32_t now) override;
  bool step_applies(const StepDef &s) const override { return true; }
  void step_start(const StepDef &s, uint32_t now) override;
  bool restore_start(uint32_t now) override;
  bool poll(uint32_t now, StepRecord &rec) override;
  void timeout(uint32_t now, StepRecord &rec) override;
  bool interrupted() const override;
  // MELK: write_state only queues a job, and a later light write for the lamp replaces a job that has not started.
  // So: yes once the step's job reported "written", no on a failure status or when nothing was queued, unknown
  // while it is queued or connecting (its frames may never air).
  Sent step_sent() const override {
    if (this->have_result_)
      return this->result_.sent ? Sent::YES : Sent::NO;
    return this->wrote_ ? Sent::UNKNOWN : Sent::NO;
  }
  void describe(std::vector<std::string> &lines) const override;
  const char *protocol() const override { return "elk_bledom"; }
  std::string label() const override;
  void finish() override;

  static const int32_t NAME_SCAN_S = 3;  // passive scan for the lamp's advertised name before the first step

 protected:
  void on_status_(const std::string &mac, const std::string &status);
  void write_(bool on, const elk_bledom::ElkBledomSnap &snap, uint32_t now);
  bool entity_writes_changed_() const;
  void capture_prior_();

  elk_bledom::ElkBledomController *c_;
  const uint8_t *salt_{nullptr};
  std::function<const char *()> other_busy_;
  uint8_t mac_[6]{};
  bool mac_ok_{false};
  bool active_{false};

  bool scanning_{false};
  bool seen_{false};
  std::string name_{"not_seen"};

  bool entity_{false};        // a light entity exists for this lamp
  // What the bridge last sent to this lamp: the only thing it can know, since the lamp reports nothing. A state the
  // light entity merely restored at boot was never sent, so it does not count.
  elk_bledom::ElkBledomSentKind prior_kind_{elk_bledom::ElkBledomSentKind::NONE};
  bool prior_on_{false};
  elk_bledom::ElkBledomSnap prior_{};
  uint32_t entity_writes_{0};

  bool waiting_{false};
  bool wrote_{false};  // write_state called for the current step or restore
  uint32_t sent_at_{0};
  int32_t connect_tries_{0};
  StepRecord result_{};
  bool have_result_{false};
};

}  // namespace bridge_self_test
}  // namespace esphome

#endif
