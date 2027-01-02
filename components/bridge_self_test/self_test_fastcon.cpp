// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "self_test_fastcon.h"
#ifdef USE_BRIDGE_SELF_TEST_FASTCON

#include <cstdio>
#include "esphome/components/fastcon/fastcon_heartbeat.h"
#include "esphome/components/fastcon/fastcon_types.h"
#include "esphome/components/fastcon/version.h"
#include "esphome/core/hal.h"

namespace esphome {
namespace bridge_self_test {

using fastcon::DeliveryReport;
using fastcon::FastconReportedState;

// A reported 7-bit brightness -> the 0..255 value lamp_set takes; delivery_bri7_of() gives the same 7-bit value back.
static uint8_t brightness_of_bri7(uint8_t bri7) {
  if (bri7 > 127)
    bri7 = 127;
  return static_cast<uint8_t>((bri7 * 255u + 63u) / 127u);
}

FastconSelfTest::FastconSelfTest(fastcon::FastconController *c) : c_(c) {
  c->add_on_delivery_callback([this](const DeliveryReport &r) { this->on_report_(r); });
  c->add_on_reply_check_callback([this](uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data, bool) {
    this->on_reply_(addr, kind, data);
  });
  c->add_on_light_commanded_callback([this](uint8_t id) { this->on_commanded_(id); });
}

bool FastconSelfTest::configure(int32_t light_id) {
  if (light_id < 1 || light_id > 255)
    return false;
  this->id_ = static_cast<uint8_t>(light_id);
  return true;
}

const char *FastconSelfTest::refuse_reason() const {
  if (this->id_ == 0)
    return "light ID must be 1..255";
  if (!this->c_->has_key())
    return fastcon::FastconController::NO_KEY;
  if (this->c_->is_pairing() && !this->c_->listen_only_)
    return "FastCon pairing is running";
  if (this->c_->external_scan_busy_now_())
    return "a MELK scan is running";
  if (this->c_->light_recently_commanded(this->id_, RECENT_COMMAND_MS))
    return "the lamp was commanded in the last 3 s; try again";
  return nullptr;
}

void FastconSelfTest::prepare_start(uint32_t now) {
  this->active_ = true;
  this->interrupted_ = false;
  this->interrupt_note_ = nullptr;
  this->delivery_ = this->c_->delivery_enabled();
  this->prior_reply_ = false;
  this->prior_ = FastconReportedState{};
  this->prior_cmd_ = this->c_->get_lamp_state(this->id_);
  this->kind_ = 0;
  this->kind_source_ = "default";
  if (const auto *lamp = this->c_->find_lamp(this->id_)) {
    this->kind_ = lamp->kind <= 2 ? lamp->kind : 0;
    this->kind_source_ = "lamp_list";
  } else if (const auto *hb = this->c_->get_lamp_heartbeat(this->id_)) {
    switch (fastcon::fastcon_type_class(hb->type)) {
      case fastcon::FastconTypeClass::W: this->kind_ = 2; this->kind_source_ = "lamp_type"; break;
      case fastcon::FastconTypeClass::CW: this->kind_ = 1; this->kind_source_ = "lamp_type"; break;
      case fastcon::FastconTypeClass::UNKNOWN: break;
      default: this->kind_source_ = "lamp_type"; break;
    }
  }
  this->wait_ = Wait::PREPARE;
  this->prepare_at_ = now;
  this->prepare_queries_ = 0;
  this->query_(now);
  this->prepare_queries_ = 1;
}

bool FastconSelfTest::prepare_done(uint32_t now) {
  if (this->prior_reply_)
    return true;
  if (this->prepare_queries_ < 2 && now - this->prepare_at_ >= PREPARE_MS / 2) {
    this->query_(now);
    this->prepare_queries_++;
  }
  return now - this->prepare_at_ >= PREPARE_MS;
}

bool FastconSelfTest::step_applies(const StepDef &s) const { return !s.color_only || this->kind_ == 0; }

void FastconSelfTest::step_start(const StepDef &s, uint32_t now) {
  const uint8_t bri = percent_to_255(s.percent);
  if (!s.on) {
    this->send_(false, bri, -1, -1, -1, -1, -1, now);
  } else if (this->kind_ == 0) {
    this->send_(true, bri, s.r, s.g, s.b, 0, 0, now);
  } else if (this->kind_ == 1) {
    this->send_(true, bri, 0, 0, 0, 127, 127, now);
  } else {
    this->send_(true, bri, -1, -1, -1, -1, -1, now);
  }
}

bool FastconSelfTest::restore_start(uint32_t now) {
  const fastcon::LampState &st = this->prior_cmd_;
  if (this->prior_reply_) {
    // What the bridge last commanded, when the lamp's reply agrees with it (it also knows the white channels).
    if (st.known) {
      FastconReportedState cmd;
      cmd.valid = true;
      cmd.on = st.on;
      cmd.bri7 = st.on ? fastcon::delivery_bri7_of(st.brightness) : 0;
      cmd.red = st.red;
      cmd.green = st.green;
      cmd.blue = st.blue;
      if (fastcon::delivery_same_state(cmd, this->prior_)) {
        this->send_(st.on, st.brightness, st.red, st.green, st.blue, st.warm, st.cold, now);
        this->result_.from = "reply_and_commanded";
        return true;
      }
    }
    // Otherwise the lamp's own report; an RGBW lamp doesn't report the white it was sent, so a white lamp gets the
    // app's white.
    const FastconReportedState &p = this->prior_;
    if (!p.on) {
      this->send_(false, 255, -1, -1, -1, -1, -1, now);
    } else if (this->kind_ == 2) {
      this->send_(true, brightness_of_bri7(p.bri7), -1, -1, -1, -1, -1, now);
    } else if (p.has_color) {
      this->send_(true, brightness_of_bri7(p.bri7), p.red, p.green, p.blue, 0, 0, now);
    } else {
      this->send_(true, brightness_of_bri7(p.bri7), 0, 0, 0, 127, 127, now);
    }
    this->result_.from = "reply";
    return true;
  }
  if (st.known) {
    this->send_(st.on, st.brightness, st.red, st.green, st.blue, st.warm, st.cold, now);
    this->result_.from = "commanded";
    return true;
  }
  return false;
}

void FastconSelfTest::send_(bool on, uint8_t brightness, int32_t r, int32_t g, int32_t b, int32_t warm, int32_t cold,
                            uint32_t now) {
  this->want_ = fastcon::DeliveryWant{};
  this->want_.on = on;
  this->want_.brightness = brightness;
  // White: no color in the reply, as the delivery manager does. A dimmable lamp: power and brightness only.
  this->want_.white = on && this->kind_ == 0 && r == 0 && g == 0 && b == 0 && this->c_->white_readable(this->id_);
  this->want_.check_color = on && this->kind_ == 0 && r >= 0 && !(r == 255 && g == 255 && b == 255) && !(r == 0 && g == 0 && b == 0);
  this->want_.red = static_cast<uint8_t>(r < 0 ? 0 : r);
  this->want_.green = static_cast<uint8_t>(g < 0 ? 0 : g);
  this->want_.blue = static_cast<uint8_t>(b < 0 ? 0 : b);
  this->result_ = StepRecord{};
  this->have_result_ = false;
  this->replies_ = 0;
  this->queries_ = 0;
  this->sent_at_ = now;
  this->wait_ = this->delivery_ ? Wait::DELIVERY : Wait::AIR;
  this->own_send_ = true;
  this->c_->lamp_set({this->id_}, on, brightness, r, g, b, warm, cold);
  this->own_send_ = false;
  this->result_.sent = true;
}

void FastconSelfTest::query_(uint32_t now) {
  this->c_->verify_key({this->id_}, this->c_->light_kvno(this->id_), QUERY_LISTEN_S);
  this->query_at_ = now;
}

void FastconSelfTest::finish_step_(Result r, const char *note) {
  if (this->have_result_)
    return;
  this->result_.result = r;
  if (note != nullptr)
    this->result_.note = note;
  this->have_result_ = true;
  this->wait_ = Wait::DONE;
}

bool FastconSelfTest::poll(uint32_t now, StepRecord &rec) {
  if (this->wait_ == Wait::AIR && !this->c_->light_recently_commanded(this->id_, AIR_HOLD_MS)) {
    this->wait_ = Wait::LISTEN;
    this->query_(now);
    this->queries_ = 1;
  } else if (this->wait_ == Wait::LISTEN && this->queries_ < QUERIES_MAX && now - this->query_at_ >= REQUERY_MS) {
    this->query_(now);
    this->queries_++;
  }
  if (!this->have_result_)
    return false;
  if (this->result_.ms < 0)
    this->result_.ms = static_cast<int32_t>(now - this->sent_at_);
  if (!this->delivery_) {
    this->result_.attempts = 1;
    this->result_.replies = this->replies_;
  }
  rec = this->result_;
  return true;
}

void FastconSelfTest::timeout(uint32_t now, StepRecord &rec) {
  if (this->wait_ == Wait::DELIVERY) {
    this->own_cancel_ = true;
    this->c_->delivery_cancel({this->id_});
    this->own_cancel_ = false;
  }
  if (!this->have_result_) {
    this->result_.attempts = this->delivery_ ? -1 : 1;
    this->result_.replies = this->replies_;
    this->finish_step_(this->replies_ > 0 ? Result::MISMATCH : Result::NO_REPLY, "timeout");
  }
  this->result_.ms = static_cast<int32_t>(now - this->sent_at_);
  rec = this->result_;
}

void FastconSelfTest::on_report_(const DeliveryReport &r) {
  if (!this->active_ || r.light_id != this->id_ || this->own_cancel_)
    return;
  if (r.event == "queued" || r.event == "status")
    return;
  // Our own lamp_set replacing an older delivery for this light (not ours) is not news.
  if (this->own_send_ && r.event == "cancelled" && r.reason != "queue_full")
    return;
  if (this->wait_ != Wait::DELIVERY)
    return;
  this->result_.attempts = r.attempts;
  this->result_.replies = r.replies;
  this->result_.ms = r.elapsed_ms;
  const char *relay = r.relay_attempts > 0 ? "relay" : nullptr;
  if (r.event == "confirmed") {
    this->finish_step_(Result::CONFIRMED, relay);
  } else if (r.event == "unconfirmed") {
    this->finish_step_(Result::UNCONFIRMED, "no_readback_light");
  } else if (r.event == "failed") {
    this->finish_step_(r.reason == "mismatch" ? Result::MISMATCH : Result::NO_REPLY, relay);
  } else if (r.event == "cancelled" && r.reason == "queue_full") {
    this->result_.sent = false;
    this->finish_step_(Result::NOT_SENT, "queue_full");
  } else if (r.event == "overridden" || r.event == "cancelled") {
    // Changed elsewhere (remote, app), replaced by another command, or cancelled by someone else.
    this->interrupt_note_ = r.event == "overridden" ? "changed_elsewhere" : "replaced";
    this->finish_step_(Result::INTERRUPTED, this->interrupt_note_);
    this->interrupted_ = true;
  }
}

void FastconSelfTest::on_reply_(uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data) {
  if (!this->active_ || addr != this->id_ || kind != 0)
    return;
  const FastconReportedState s = fastcon::fastcon_decode_state(data.data(), data.size());
  if (!s.valid)
    return;
  if (this->wait_ == Wait::PREPARE) {
    this->prior_ = s;
    this->prior_reply_ = true;
    return;
  }
  if (this->wait_ == Wait::DELIVERY) {
    this->replies_++;
    return;
  }
  if (this->wait_ != Wait::LISTEN)
    return;  // a reply heard before the command aired may show the state from before it
  this->replies_++;
  if (fastcon::delivery_state_matches(this->want_, s))
    this->finish_step_(Result::CONFIRMED, nullptr);
}

void FastconSelfTest::on_commanded_(uint8_t id) {
  if (!this->active_ || this->own_send_ || (id != this->id_ && id != 0))
    return;
  // With the delivery manager its own resends are commands too; another command shows up as a cancelled delivery.
  // While preparing, a delivery from before the test may still resend (the first step replaces it).
  if (this->delivery_ && (this->wait_ == Wait::DELIVERY || this->wait_ == Wait::PREPARE))
    return;
  this->interrupted_ = true;
  this->interrupt_note_ = "commanded_elsewhere";
  if (this->wait_ == Wait::AIR || this->wait_ == Wait::LISTEN)
    this->finish_step_(Result::INTERRUPTED, "commanded_elsewhere");
}

void FastconSelfTest::describe(std::vector<std::string> &lines) const {
  static const char *const KINDS[] = {"color", "cold_warm_white", "dimmable"};
  char b[96];
  snprintf(b, sizeof(b), "lamp: light_id=%u kind=%s kind_from=%s", (unsigned) this->id_, KINDS[this->kind_ > 2 ? 0 : this->kind_],
           this->kind_source_);
  lines.push_back(b);
  uint16_t type = 0;
  if (const auto *lamp = this->c_->find_lamp(this->id_))
    type = lamp->type_code;
  const auto *hb = this->c_->get_lamp_heartbeat(this->id_);
  if (type == 0 && hb != nullptr)
    type = hb->type;
  if (type != 0) {
    const auto cls = fastcon::fastcon_type_class(type);
    const char *lt = fastcon::fastcon_type_light_type(cls);
    snprintf(b, sizeof(b), "lamp_type: %u class=%s", (unsigned) type, lt[0] != '\0' ? lt : "unknown");
    lines.push_back(b);
  } else {
    lines.push_back("lamp_type: unknown");
  }
  if (hb != nullptr && hb->hb.valid) {
    lines.push_back("heartbeat_version: " + fastcon::fastcon_heartbeat_version(hb->hb));
    lines.push_back("heartbeat_caps: " + fastcon::fastcon_heartbeat_caps(hb->hb));
  } else {
    lines.push_back("heartbeat: none heard since boot");
  }
  lines.push_back(std::string("fastcon_component: ") + FASTCON_VERSION);
  lines.push_back(std::string("readback: ") + (this->delivery_ ? "delivery_manager" : "status_query"));
  lines.push_back(std::string("state_before: reply=") + (this->prior_reply_ ? "yes" : "no") +
                  " commanded=" + (this->prior_cmd_.known ? "yes" : "no"));
}

std::string FastconSelfTest::label() const {
  char b[24];
  snprintf(b, sizeof(b), "light %u", (unsigned) this->id_);
  return b;
}

void FastconSelfTest::finish() {
  this->active_ = false;
  this->wait_ = Wait::NONE;
}

}  // namespace bridge_self_test
}  // namespace esphome

#endif
