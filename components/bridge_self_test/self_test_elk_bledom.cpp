// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "self_test_elk_bledom.h"
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM

#include <cstring>
#include "esphome/components/elk_bledom/elk_bledom_frames.h"
#ifdef USE_LIGHT
#include "esphome/components/elk_bledom/elk_bledom_light.h"
#endif

namespace esphome {
namespace bridge_self_test {

// Goes into a lamp's short ID in the report. The protocol's name up to 0.1.0, so that a lamp keeps its ID.
static const char *const ID_TAG = "melk";

// Statuses after which the controller has dropped the job: the frames did not (all) go out.
static bool elk_bledom_failed_status(const std::string &s) {
  static const char *const FAILED[] = {"gave_up",         "connect_timeout", "discover_timeout", "write_failed",
                                       "queue_full",      "register_failed", "register_timeout", "no_fff0_service",
                                       "no_fff3_char",    "bad_input"};
  for (const char *f : FAILED)
    if (s == f)
      return true;
  return false;
}

ElkBledomSelfTest::ElkBledomSelfTest(elk_bledom::ElkBledomController *c) : c_(c) {
  c->add_on_status_callback([this](std::string mac, std::string status) { this->on_status_(mac, status); });
  c->add_on_scan_seen_callback([this](const elk_bledom::ElkBledomSeen &lamp) {
    if (!this->active_ || !this->scanning_ || memcmp(lamp.addr, this->mac_, 6) != 0)
      return;
    this->seen_ = true;
    // "MELK-OA21   2A": the model token only (the suffix is the address's last byte). Anything else is not kept.
    const std::string token = name_token(lamp.name_str());
    this->name_ = token.compare(0, 4, "MELK") == 0 ? token : "other";
  });
  c->add_on_scan_done_callback([this](const elk_bledom::ElkBledomScanSummary &) { this->scanning_ = false; });
}

bool ElkBledomSelfTest::configure(const std::string &mac) {
  this->mac_ok_ = elk_bledom::elk_bledom_parse_mac(mac, this->mac_);
  return this->mac_ok_;
}

const char *ElkBledomSelfTest::refuse_reason() const {
  if (!this->mac_ok_)
    return "not a Bluetooth address (BE:28:4A:00:00:00 style)";
  if (this->c_->scan_running())
    return "a MELK scan is running";
  if (this->other_busy_) {
    const char *busy = this->other_busy_();
    if (busy != nullptr)
      return busy;
  }
  return nullptr;
}

void ElkBledomSelfTest::prepare_start(uint32_t now) {
  this->active_ = true;
  this->seen_ = false;
  this->name_ = "not_seen";
  this->entity_ = false;
  this->entity_writes_ = 0;
  this->waiting_ = false;
  this->wrote_ = false;
#ifdef USE_LIGHT
  if (elk_bledom::ElkBledomLight *l = elk_bledom::ElkBledomLight::find(this->mac_)) {
    this->entity_ = true;
    this->entity_writes_ = l->write_count();
  }
#endif
  this->capture_prior_();
  // Read-only: a passive scan sends nothing. A refused scan reports done at once.
  this->scanning_ = true;
  this->c_->scan(NAME_SCAN_S);
}

bool ElkBledomSelfTest::prepare_done(uint32_t now) { return !this->scanning_; }

void ElkBledomSelfTest::capture_prior_() {
  this->prior_kind_ = this->c_->last_command(this->mac_, this->prior_on_, this->prior_);
#ifdef USE_LIGHT
  // An effect: the lamp is on, and the entity holds the brightness and the color it shows once the effect ends.
  if (this->prior_kind_ == elk_bledom::ElkBledomSentKind::EFFECT) {
    elk_bledom::ElkBledomLight *l = elk_bledom::ElkBledomLight::find(this->mac_);
    if (l == nullptr || !l->assumed_state(this->prior_on_, this->prior_))
      this->prior_kind_ = elk_bledom::ElkBledomSentKind::NONE;
  }
#endif
}

void ElkBledomSelfTest::step_start(const StepDef &s, uint32_t now) {
  if (!this->wrote_)
    this->capture_prior_();  // a command may have gone out while the test listened for the name
  elk_bledom::ElkBledomSnap snap;
  snap.r = s.on ? s.r : 255;
  snap.g = s.on ? s.g : 255;
  snap.b = s.on ? s.b : 255;
  snap.pct = s.percent;
  this->write_(s.on, snap, now);
}

bool ElkBledomSelfTest::restore_start(uint32_t now) {
  if (this->prior_kind_ == elk_bledom::ElkBledomSentKind::NONE)
    return false;
  this->write_(this->prior_on_, this->prior_, now);
  this->result_.from = "commanded";
  if (this->prior_kind_ == elk_bledom::ElkBledomSentKind::EFFECT && this->result_.note.empty())
    this->result_.note = "effect_not_restarted";
  return true;
}

void ElkBledomSelfTest::write_(bool on, const elk_bledom::ElkBledomSnap &snap, uint32_t now) {
  this->result_ = StepRecord{};
  this->have_result_ = false;
  this->connect_tries_ = 0;
  this->sent_at_ = now;
  this->waiting_ = true;
  this->c_->write_state(this->mac_, on, snap);
  this->wrote_ = true;
}

void ElkBledomSelfTest::on_status_(const std::string &mac, const std::string &status) {
  if (!this->active_ || !this->waiting_ || this->have_result_)
    return;
  uint8_t m[6];
  if (!elk_bledom::elk_bledom_parse_mac(mac, m) || memcmp(m, this->mac_, 6) != 0)
    return;
  // Statuses carry no job identity: after a light-entity write for this lamp (an interruption), the status may be
  // for the job that replaced ours, so it says nothing about the step.
  if (this->entity_writes_changed_())
    return;
  if (status == "connecting") {
    this->connect_tries_++;
  } else if (status == "written") {
    this->result_.sent = true;
    this->result_.result = Result::SENT;
    this->have_result_ = true;
  } else if (elk_bledom_failed_status(status)) {
    this->result_.sent = false;
    this->result_.result = Result::NOT_SENT;
    this->result_.note = status;
    this->have_result_ = true;
  }
}

bool ElkBledomSelfTest::poll(uint32_t now, StepRecord &rec) {
  if (!this->have_result_)
    return false;
  this->waiting_ = false;
  this->result_.ms = static_cast<int32_t>(now - this->sent_at_);
  this->result_.attempts = this->connect_tries_;
  rec = this->result_;
  return true;
}

void ElkBledomSelfTest::timeout(uint32_t now, StepRecord &rec) {
  this->waiting_ = false;
  this->result_.sent = false;
  this->result_.result = Result::NOT_SENT;
  this->result_.note = "timeout";
  this->result_.ms = static_cast<int32_t>(now - this->sent_at_);
  this->result_.attempts = this->connect_tries_;
  rec = this->result_;
}

bool ElkBledomSelfTest::entity_writes_changed_() const {
#ifdef USE_LIGHT
  if (this->entity_)
    if (elk_bledom::ElkBledomLight *l = elk_bledom::ElkBledomLight::find(this->mac_))
      return l->write_count() != this->entity_writes_;
#endif
  return false;
}

// Someone used the lamp's light entity during the test (Home Assistant, an automation). Raw `melk_write` actions are
// not seen.
bool ElkBledomSelfTest::interrupted() const { return this->active_ && this->entity_writes_changed_(); }

void ElkBledomSelfTest::describe(std::vector<std::string> &lines) const {
  std::string id = "unknown";
  if (this->salt_ != nullptr)
    id = lamp_id(this->salt_, ID_TAG, this->mac_);
  lines.push_back("lamp: oui=" + address_oui(this->mac_) + " id=" + id);
  lines.push_back("advertised_name: " + this->name_);
  lines.push_back("readback: none (MELK lamps do not report their state)");
  lines.push_back(std::string("state_before: light_entity=") + (this->entity_ ? "yes" : "no") +
                  " commanded=" +
                  (this->prior_kind_ == elk_bledom::ElkBledomSentKind::NONE    ? "no"
                   : this->prior_kind_ == elk_bledom::ElkBledomSentKind::STATE ? "yes"
                                                                    : "effect"));
}

std::string ElkBledomSelfTest::label() const {
  return "lamp " + (this->salt_ != nullptr ? lamp_id(this->salt_, ID_TAG, this->mac_) : std::string("unknown"));
}

void ElkBledomSelfTest::finish() {
  this->active_ = false;
  this->waiting_ = false;
}

}  // namespace bridge_self_test
}  // namespace esphome

#endif
