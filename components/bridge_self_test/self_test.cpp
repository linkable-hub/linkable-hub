// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "self_test.h"

#include <cstring>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#ifdef USE_ESP32
#include <esp_chip_info.h>
#include <esp_random.h>
#else
#include <random>
#endif

namespace esphome {
namespace bridge_self_test {

static const char *const TAG = "bridge_self_test";
// Flash key of the per-bridge salt (a fixed value: nothing else in this firmware uses it).
static const uint32_t SALT_PREF_KEY = 0x5E1F7E57u;

struct SaltRecord {
  uint8_t salt[SALT_LEN];
};

void BridgeSelfTest::setup() {
  // The salt keeps a lamp's ID stable on this bridge across reboots, and different on every other bridge.
  this->salt_pref_ = global_preferences->make_preference<SaltRecord>(SALT_PREF_KEY);
  SaltRecord rec{};
  bool zero = true;
  if (this->salt_pref_.load(&rec)) {
    for (uint8_t b : rec.salt)
      zero = zero && b == 0;
  }
  if (zero) {
#ifdef USE_ESP32
    esp_fill_random(rec.salt, SALT_LEN);
#else
    std::random_device rd;
    for (auto &b : rec.salt)
      b = static_cast<uint8_t>(rd());
#endif
    if (!this->salt_pref_.save(&rec) || !global_preferences->sync())
      ESP_LOGW(TAG, "Could not store the salt: lamp IDs in reports change after a reboot");
  }
  memcpy(this->salt_, rec.salt, SALT_LEN);
  this->runner_.set_config(this->cfg_);
#ifdef USE_BRIDGE_SELF_TEST_FASTCON
  if (this->fastcon_ != nullptr)
    this->fastcon_test_ = new FastconSelfTest(this->fastcon_);  // NOLINT: lives as long as the firmware
#endif
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM
  if (this->elk_bledom_ != nullptr) {
    this->elk_bledom_test_ = new ElkBledomSelfTest(this->elk_bledom_);  // NOLINT
    this->elk_bledom_test_->set_salt(this->salt_);
#ifdef USE_BRIDGE_SELF_TEST_FASTCON
    if (this->fastcon_ != nullptr) {
      fastcon::FastconController *f = this->fastcon_;
      this->elk_bledom_test_->set_other_busy([f]() -> const char * {
        return f->is_pairing() && !f->listen_only_ ? "FastCon pairing is running" : nullptr;
      });
    }
#endif
  }
#endif
}

void BridgeSelfTest::dump_config() {
  ESP_LOGCONFIG(TAG, "Bridge self-test:");
  ESP_LOGCONFIG(TAG, "  Step interval: %u ms, step timeout: %u ms", (unsigned) this->cfg_.step_interval_ms,
                (unsigned) this->cfg_.step_timeout_ms);
}

bool BridgeSelfTest::begin_(Driver *d, uint32_t now) {
  const char *why = nullptr;
  if (!this->runner_.start(d, now, &why)) {
    ESP_LOGW(TAG, "Self-test refused: %s", why);
    this->publish_(std::string("refused: ") + why);
    return false;
  }
  this->driver_ = d;
  ESP_LOGI(TAG, "Self-test started (%s %s): power on, red, green, blue, 25%%, 100%%, off, then the state before",
           d->protocol(), d->label().c_str());
  this->publish_(std::string("running: ") + d->protocol() + " " + d->label());
  return true;
}

void BridgeSelfTest::start_fastcon(int32_t light_id) {
#ifdef USE_BRIDGE_SELF_TEST_FASTCON
  if (this->fastcon_test_ == nullptr) {
    ESP_LOGW(TAG, "Self-test refused: not set up yet");
    return;
  }
  if (this->runner_.running()) {
    ESP_LOGW(TAG, "Self-test refused: a self-test is already running");
    return;
  }
  if (!this->fastcon_test_->configure(light_id)) {
    ESP_LOGW(TAG, "Self-test refused: light ID must be 1..255");
    this->publish_("refused: light ID must be 1..255");
    return;
  }
  this->begin_(this->fastcon_test_, millis());
#else
  ESP_LOGW(TAG, "Self-test refused: this firmware has no fastcon component");
#endif
}

void BridgeSelfTest::start_elk_bledom(const std::string &mac) {
#ifdef USE_BRIDGE_SELF_TEST_ELK_BLEDOM
  if (this->elk_bledom_test_ == nullptr) {
    ESP_LOGW(TAG, "Self-test refused: not set up yet");
    return;
  }
  if (this->runner_.running()) {
    ESP_LOGW(TAG, "Self-test refused: a self-test is already running");
    return;
  }
  if (!this->elk_bledom_test_->configure(mac)) {
    // The text is not logged back: it may be anything the caller typed.
    ESP_LOGW(TAG, "Self-test refused: not a Bluetooth address (BE:28:4A:00:00:00 style)");
    this->publish_("refused: not a Bluetooth address");
    return;
  }
  this->begin_(this->elk_bledom_test_, millis());
#else
  ESP_LOGW(TAG, "Self-test refused: this firmware has no elk_bledom component");
#endif
}

void BridgeSelfTest::cancel() {
  if (!this->runner_.running())
    return;
  ESP_LOGI(TAG, "Self-test cancelled: putting the lamp back");
  this->runner_.cancel();
}

void BridgeSelfTest::loop() {
  if (this->driver_ == nullptr)
    return;
  const size_t before = this->runner_.steps().size();
  if (this->runner_.loop(millis())) {
    this->report_();
    this->driver_ = nullptr;
    return;
  }
  if (this->runner_.steps().size() != before && this->runner_.running()) {
    const StepRecord &s = this->runner_.steps().back();
    ESP_LOGI(TAG, "step %u %s: %s", (unsigned) this->runner_.steps().size(), s.name.c_str(), result_name(s.result));
    char b[64];
    snprintf(b, sizeof(b), "running: step %u of %u", (unsigned) this->runner_.steps().size() + 1,
             (unsigned) STEP_COUNT);
    this->publish_(b);
  }
}

std::string BridgeSelfTest::chip_() const {
#ifdef USE_ESP32
  esp_chip_info_t info;
  esp_chip_info(&info);
  char b[48];
#ifdef CONFIG_IDF_TARGET
  snprintf(b, sizeof(b), "%s rev %u.%u cores %u", CONFIG_IDF_TARGET, (unsigned) (info.revision / 100),
           (unsigned) (info.revision % 100), (unsigned) info.cores);
#else
  snprintf(b, sizeof(b), "esp32 model %d rev %u cores %u", (int) info.model, (unsigned) info.revision,
           (unsigned) info.cores);
#endif
  return b;
#else
  return "host";
#endif
}

void BridgeSelfTest::report_() {
  ReportInput in;
  in.firmware = this->firmware_;
  in.esphome = this->esphome_;
  in.chip = this->chip_();
  in.protocol = this->driver_->protocol();
  this->driver_->describe(in.lamp_lines);
  in.steps = this->runner_.steps();
  in.restore = this->runner_.restore();
  in.outcome = this->runner_.outcome();
  in.elapsed_ms = this->runner_.elapsed_ms();
  uint32_t crc = 0;
  this->last_report_ = build_report(in, &crc);
  const std::string summary = build_summary(in, this->driver_->label(), crc);
  // One block, one INFO line per report line, so a log copy keeps it intact.
  size_t at = 0;
  while (at < this->last_report_.size()) {
    size_t nl = this->last_report_.find('\n', at);
    if (nl == std::string::npos)
      nl = this->last_report_.size();
    ESP_LOGI(TAG, "%s", this->last_report_.substr(at, nl - at).c_str());
    at = nl + 1;
  }
  this->publish_(summary);
  this->report_cb_.call(this->last_report_, summary);
}

void BridgeSelfTest::publish_(const std::string &s) {
  if (this->summary_ != nullptr)
    this->summary_->publish_state(s);
}

}  // namespace bridge_self_test
}  // namespace esphome
