// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Self-test driver for one FastCon lamp (docs/SELF_TEST.md). Every step is an ordinary lamp_set for that one light
// ID; the only other frames are status queries (verify_key) for it. With the delivery manager on, a step's result is
// its delivery's result; without it, the driver asks the lamp for its state after the command has aired.
#pragma once
#include "esphome/core/defines.h"
#ifdef USE_BRIDGE_SELF_TEST_FASTCON

#include <cstdint>
#include <string>
#include <vector>
#include "self_test_core.h"
#include "esphome/components/fastcon/fastcon_controller.h"
#include "esphome/components/fastcon/fastcon_delivery.h"
#include "esphome/components/fastcon/fastcon_state.h"

namespace esphome {
namespace bridge_self_test {

class FastconSelfTest : public Driver {
 public:
  // Registers its callbacks once; they do nothing while no test runs.
  explicit FastconSelfTest(fastcon::FastconController *c);
  // The light for the next test (1..255). false: out of range.
  bool configure(int32_t light_id);

  const char *refuse_reason() const override;
  void prepare_start(uint32_t now) override;
  bool prepare_done(uint32_t now) override;
  bool step_applies(const StepDef &s) const override;
  void step_start(const StepDef &s, uint32_t now) override;
  bool restore_start(uint32_t now) override;
  bool poll(uint32_t now, StepRecord &rec) override;
  void timeout(uint32_t now, StepRecord &rec) override;
  bool interrupted() const override { return this->interrupted_; }
  const char *interrupt_note() const override { return this->interrupted_ ? this->interrupt_note_ : nullptr; }
  // FastCon knows: send_ sets result_.sent once lamp_set took the command (a queue_full report clears it).
  Sent step_sent() const override { return this->result_.sent ? Sent::YES : Sent::NO; }
  void describe(std::vector<std::string> &lines) const override;
  const char *protocol() const override { return "fastcon"; }
  std::string label() const override;
  void finish() override;

  // Timing of the status queries without the delivery manager (exposed for tests).
  static const uint32_t AIR_HOLD_MS = 600;       // the command left the queue this long ago before the first query
  static const uint32_t REQUERY_MS = 2500;       // another query when the last one brought no matching reply
  static const uint8_t QUERIES_MAX = 3;          // per step
  static const uint8_t QUERY_LISTEN_S = 3;
  static const uint32_t PREPARE_MS = 4000;       // the state-before query: two queries, then go on without it
  static const uint32_t RECENT_COMMAND_MS = 3000;  // refuse when the lamp was commanded this recently

 protected:
  enum class Wait : uint8_t { NONE, PREPARE, DELIVERY, AIR, LISTEN, DONE };

  void on_report_(const fastcon::DeliveryReport &r);
  void on_reply_(uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data);
  void on_commanded_(uint8_t id);
  void send_(bool on, uint8_t brightness, int32_t r, int32_t g, int32_t b, int32_t warm, int32_t cold, uint32_t now);
  void query_(uint32_t now);
  void finish_step_(Result r, const char *note);

  fastcon::FastconController *c_;
  uint8_t id_{0};
  uint8_t kind_{0};               // 0 color, 1 cold/warm white, 2 dimmable (fastcon_light.cpp's kinds)
  const char *kind_source_{"default"};
  bool active_{false};
  bool delivery_{false};
  bool interrupted_{false};
  const char *interrupt_note_{nullptr};  // what interrupted it: changed_elsewhere, replaced, commanded_elsewhere

  // state before the test
  bool prior_reply_{false};
  fastcon::FastconReportedState prior_{};
  fastcon::LampState prior_cmd_{};
  uint32_t prepare_at_{0};
  uint8_t prepare_queries_{0};

  // the step in progress
  Wait wait_{Wait::NONE};
  fastcon::DeliveryWant want_{};
  uint32_t sent_at_{0};
  uint32_t query_at_{0};
  uint8_t queries_{0};
  int32_t replies_{0};
  bool own_send_{false};
  bool own_cancel_{false};
  StepRecord result_{};
  bool have_result_{false};
};

}  // namespace bridge_self_test
}  // namespace esphome

#endif
