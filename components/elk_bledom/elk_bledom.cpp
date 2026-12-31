// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#ifdef USE_ESP32

#include "elk_bledom.h"
#include <cinttypes>
#include <cstring>
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

namespace esphome {
namespace elk_bledom {

static const char *const TAG = "elk_bledom";
static const uint16_t ELK_BLEDOM_APP_ID = 0x4D4C;  // "ML"
static const uint16_t SVC_FFF0 = 0xFFF0;
static const uint16_t CHR_FFF3 = 0xFFF3;
static const uint16_t NO_CONN = 0xFFFF;
// The stack reports a failed connect after CONFIG_BT_BLE_ESTAB_LINK_CONN_TOUT (20 s in this build); this guard
// only covers a stack that never reports at all.
static const uint32_t CONNECT_GUARD_MS = 25000;
static const uint32_t DISCOVER_GUARD_MS = 10000;
static const uint32_t REGISTER_GUARD_MS = 5000;
static const uint32_t REGISTER_BACKOFF_MS = 30000;
static const uint32_t DISCONNECT_GUARD_MS = 5000;
static const uint32_t READ_GUARD_MS = 3000;
static const uint8_t MAX_ATTEMPTS = 2;
static const size_t MAX_JOBS = 16;
static const size_t MAX_SENT = 16;
static const size_t MAX_STATUSES = 2 * MAX_JOBS;  // one pass causes fewer, even when every job fails at once
// MELK scan: passive, 25 ms every 50 ms (the duty FastCon's pairing scan uses), every advert reported (no
// duplicate filter, so each one adds an RSSI sample).
static const uint16_t SCAN_INTERVAL = 0x50;  // 50 ms in 0.625 ms units
static const uint16_t SCAN_WINDOW = 0x28;    // 25 ms
static const uint32_t SCAN_START_GUARD_MS = 2000;

static bool hexval(char c, uint8_t &v) {
  if (c >= '0' && c <= '9') v = c - '0';
  else if (c >= 'a' && c <= 'f') v = c - 'a' + 10;
  else if (c >= 'A' && c <= 'F') v = c - 'A' + 10;
  else return false;
  return true;
}

const char *elk_bledom_parse_frames(const std::string &in, std::vector<std::vector<uint8_t>> &out) {
  out.clear();
  std::vector<uint8_t> cur;
  bool half = false;
  uint8_t hi = 0;
  const char *err = nullptr;
  auto end_frame = [&]() -> const char * {
    if (half) return "odd number of hex digits";
    if (cur.empty()) return nullptr;  // empty segment, e.g. trailing ';'
    // 7E 33 frames (DIY color data, LotusLamp X scene DIY) end with a sequence byte, not EF.
    bool plain = cur.size() == 9 && cur[0] == 0x7E && (cur[8] == 0xEF || cur[1] == 0x33);
    bool enc = cur.size() == 21 && cur[0] == 0xAA && cur[20] == 0x55;
    if (!plain && !enc) return "frame must be 9 bytes 7E..EF (or 21 bytes AA..55)";
    if (out.size() >= ELK_BLEDOM_MAX_FRAMES) return "too many frames";
    out.push_back(cur);
    cur.clear();
    return nullptr;
  };
  for (char c : in) {
    if (c == ';' || c == ',' || c == '\n') {
      if ((err = end_frame()) != nullptr) break;
      continue;
    }
    if (c == ' ' || c == '\t' || c == ':' || c == '-' || c == '\r') continue;
    uint8_t v;
    if (!hexval(c, v)) { err = "bad character"; break; }
    if (!half) { hi = v; half = true; } else { cur.push_back((hi << 4) | v); half = false; }
    if (cur.size() > 21) { err = "frame too long"; break; }
  }
  if (err == nullptr) err = end_frame();
  if (err == nullptr && out.empty()) err = "no frames";
  if (err != nullptr) out.clear();
  return err;
}

void ElkBledomController::setup() {}

// ---- MELK scan -------------------------------------------------------------------------------------------------

void ElkBledomController::scan_refuse_(int32_t seconds, const char *reason) {
  ESP_LOGW(TAG, "MELK scan refused: %s", reason);
  ElkBledomScanSummary s;
  s.status = "refused";
  s.reason = reason;
  s.seconds = seconds;
  this->done_cb_.call(s);
}

void ElkBledomController::scan(int32_t seconds) {
  // Every check comes first: a refused scan changes nothing.
  if (seconds < ELK_BLEDOM_SCAN_MIN_S || seconds > ELK_BLEDOM_SCAN_MAX_S) {
    this->scan_refuse_(seconds, "seconds must be 1 to 30");
    return;
  }
  if (this->scan_state_ != ScanState::OFF) {
    this->scan_refuse_(seconds, "a MELK scan is already running");
    return;
  }
  if (this->other_scan_busy_) {
    const char *busy = this->other_scan_busy_();
    if (busy != nullptr) {
      this->scan_refuse_(seconds, busy);
      return;
    }
  }
  // A connect being set up (or torn down) owns the radio's initiator; the scan waits for it. A held link (READY)
  // does not: the scan runs beside it.
  if (this->state_ == State::CONNECTING || this->state_ == State::DISCOVERING || this->state_ == State::DISCONNECTING) {
    this->scan_refuse_(seconds, "a MELK connection is being set up");
    return;
  }
  esp_ble_scan_params_t params = {
      .scan_type = BLE_SCAN_TYPE_PASSIVE,  // passive: no scan requests go out
      .own_addr_type = BLE_ADDR_TYPE_PUBLIC,
      .scan_filter_policy = BLE_SCAN_FILTER_ALLOW_ALL,
      .scan_interval = SCAN_INTERVAL,
      .scan_window = SCAN_WINDOW,
      .scan_duplicate = BLE_SCAN_DUPLICATE_DISABLE,
  };
  esp_err_t err = esp_ble_gap_set_scan_params(&params);
  if (err != ESP_OK) {
    ESP_LOGW(TAG, "MELK scan: setting scan parameters failed: %d", err);
    ElkBledomScanSummary s;
    s.status = "failed";
    s.reason = "scan parameters refused";
    s.seconds = seconds;
    this->done_cb_.call(s);
    return;
  }
  this->scan_table_.clear();
  this->scan_seconds_ = seconds;
  this->scan_since_ = millis();
  this->scan_state_ = ScanState::SETTING;  // scanning starts once the stack confirms the parameters
  if (this->state_ == State::READY)
    ESP_LOGI(TAG, "MELK scan for %d s (connected to %s: a connected lamp does not advertise, so it is not counted)",
             (int) seconds, this->mac_str_(this->bda_).c_str());
  else
    ESP_LOGI(TAG, "MELK scan for %d s (passive, nothing sent)", (int) seconds);
}

void ElkBledomController::gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) {
  if (event == ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT && this->scan_state_ == ScanState::SETTING) {
    if (param->scan_param_cmpl.status != ESP_BT_STATUS_SUCCESS) {
      this->scan_finish_("failed", "scan parameters refused by the stack");
      return;
    }
    esp_err_t err = esp_ble_gap_start_scanning(0);  // runs until we stop it
    if (err != ESP_OK) {
      this->scan_finish_("failed", "scan did not start");
      return;
    }
    this->scan_state_ = ScanState::SCANNING;
    this->scan_since_ = millis();  // the full time is scanned, from the moment the scan is on
  } else if (event == ESP_GAP_BLE_SCAN_START_COMPLETE_EVT && this->scan_state_ == ScanState::SCANNING &&
             param->scan_start_cmpl.status != ESP_BT_STATUS_SUCCESS) {
    this->scan_finish_("failed", "scan did not start");
  }
}

void ElkBledomController::gap_scan_event_handler(const esp32_ble::BLEScanResult &r) {
  if (this->scan_state_ != ScanState::SCANNING || r.search_evt != ESP_GAP_SEARCH_INQ_RES_EVT) return;
  this->scan_table_.add(r.bda, r.rssi, r.ble_adv, (size_t) r.adv_data_len + r.scan_rsp_len);
}

void ElkBledomController::scan_finish_(const char *status, const char *reason) {
  // The scanner is ours in SETTING and SCANNING: stop it (stopping sends nothing).
  if (this->scan_state_ == ScanState::SETTING || this->scan_state_ == ScanState::SCANNING) esp_ble_gap_stop_scanning();
  ElkBledomScanSummary &s = this->scan_summary_;
  s = ElkBledomScanSummary{};
  s.status = status;
  s.reason = reason;
  s.seconds = this->scan_seconds_;
  s.lamps = this->scan_table_.size();
  s.adverts = this->scan_table_.adverts();
  s.others = this->scan_table_.others();
  s.dropped = this->scan_table_.dropped();
  if (s.status != "done") {
    ESP_LOGW(TAG, "MELK scan %s: %s", status, reason);
    this->scan_state_ = ScanState::OFF;
    this->done_cb_.call(s);
    return;
  }
  this->scan_report_next_ = 0;
  this->scan_state_ = ScanState::REPORTING;
}

void ElkBledomController::scan_loop_(uint32_t now) {
  switch (this->scan_state_) {
    case ScanState::SETTING:
      if (now - this->scan_since_ > SCAN_START_GUARD_MS) this->scan_finish_("failed", "the stack did not confirm the scan");
      return;
    case ScanState::SCANNING:
      if (now - this->scan_since_ >= (uint32_t) this->scan_seconds_ * 1000) this->scan_finish_("done", "");
      return;
    case ScanState::REPORTING: {
      // One lamp per loop pass, so the API queue gets one event at a time.
      if (this->scan_report_next_ < this->scan_table_.size()) {
        const ElkBledomSeen &l = this->scan_table_.at(this->scan_report_next_++);
        ESP_LOGI(TAG, "MELK seen %s '%s' rssi min/avg/max %d/%.1f/%d dBm, %" PRIu32 " adverts (%s)",
                 l.address().c_str(), l.name, l.rssi_min, (double) l.rssi_avg(), l.rssi_max, l.count,
                 elk_bledom_match_str(l.match));
        this->seen_cb_.call(l);
        return;
      }
      const ElkBledomScanSummary &s = this->scan_summary_;
      ESP_LOGI(TAG,
               "MELK scan done: %d s, %" PRIu32 " lamp(s), %" PRIu32 " MELK adverts, %" PRIu32
               " other adverts%s",
               (int) s.seconds, s.lamps, s.adverts, s.others, s.dropped ? ", table full: further lamps ignored" : "");
      this->scan_state_ = ScanState::OFF;
      this->done_cb_.call(s);
      return;
    }
    case ScanState::OFF:
      return;
  }
}

void ElkBledomController::dump_config() {
  if (this->idle_timeout_ == 0) {
    ESP_LOGCONFIG(TAG, "MELK lamps (GATT 0xFFF0/0xFFF3), stay connected, write spacing %" PRIu32 " ms",
                  this->write_spacing_);
  } else {
    ESP_LOGCONFIG(TAG, "MELK lamps (GATT 0xFFF0/0xFFF3), idle timeout %" PRIu32 " ms, write spacing %" PRIu32 " ms",
                  this->idle_timeout_, this->write_spacing_);
  }
  if (this->allow_persistent_)
    ESP_LOGCONFIG(TAG, "  Persistent commands allowed (raw writes may change stored lamp settings)");
}

bool ElkBledomController::parse_mac_(const std::string &s, uint8_t out[6]) { return elk_bledom_parse_mac(s, out); }

std::string ElkBledomController::mac_str_(const uint8_t m[6]) const {
  char b[18];
  snprintf(b, sizeof(b), "%02X:%02X:%02X:%02X:%02X:%02X", m[0], m[1], m[2], m[3], m[4], m[5]);
  return b;
}

void ElkBledomController::status_for_(const uint8_t mac[6], const char *status) {
  std::string m = this->mac_str_(mac);
  ESP_LOGI(TAG, "[%s] %s", m.c_str(), status);
  this->queue_status_(std::move(m), status);
}

void ElkBledomController::queue_status_(std::string mac, const char *status) {
  if (this->statuses_.size() >= MAX_STATUSES) {
    ESP_LOGW(TAG, "Status %s not reported: too many waiting", status);
    return;
  }
  this->statuses_.emplace_back(std::move(mac), status);
}

// Callbacks run only here, never in the middle of a method: an on_status automation may disconnect or queue commands,
// which changes the job list and the connection state. Only the statuses waiting now are delivered; those a callback
// causes wait for the next call, so an automation that re-sends on every failure can't keep the main loop here.
void ElkBledomController::deliver_statuses_() {
  if (this->delivering_) return;
  this->delivering_ = true;
  for (size_t n = this->statuses_.size(); n > 0; n--) {
    auto s = std::move(this->statuses_.front());
    this->statuses_.pop_front();
    this->status_cb_.call(s.first, s.second);
  }
  this->delivering_ = false;
}

void ElkBledomController::status_(const char *status) { this->status_for_(this->bda_, status); }

void ElkBledomController::fail_front_(const char *status, bool count) {
  if (this->jobs_.empty()) return;
  // A job that failed before it had a working link (connect, discovery, give-up) backs off stay-connected
  // reconnects to that lamp, so a switched-off lamp is not retried in a tight loop.
  if (count && this->state_ != State::READY) this->keep_failed_(this->jobs_.front().mac);
  this->status_for_(this->jobs_.front().mac, status);
  this->jobs_.pop_front();
}

void ElkBledomController::fail_all_(const char *status) {
  // One backoff step for the kept lamp, however many of its jobs fail together.
  bool kept = false;
  for (auto &j : this->jobs_)
    kept = kept || (this->keep_valid_ && memcmp(j.mac, this->keep_mac_, 6) == 0);
  if (kept && this->state_ != State::READY) this->keep_failed_(this->keep_mac_);
  while (!this->jobs_.empty())
    this->fail_front_(status, false);
}

void ElkBledomController::write(const std::string &mac, const std::string &data_hex) {
  StatusFlush flush{this};
  ElkBledomJob job;
  if (!this->parse_mac_(mac, job.mac)) {
    ESP_LOGW(TAG, "Bad MAC '%s'", mac.c_str());
    this->queue_status_(mac, "bad_mac");
    return;
  }
  const char *err = elk_bledom_parse_frames(data_hex, job.frames);
  if (err != nullptr) {
    ESP_LOGW(TAG, "Write rejected: %s", err);
    this->status_for_(job.mac, "bad_input");
    return;
  }
  // Every frame is checked before anything is queued (allowlist, elk_bledom_gate_reason): one frame that is not a known live
  // command refuses the whole request, so nothing of it goes on air.
  if (!this->allow_persistent_) {
    for (size_t i = 0; i < job.frames.size(); i++) {
      uint8_t op;
      char buf[64];
      const char *why = elk_bledom_gate_reason(job.frames[i], op, buf, sizeof(buf));
      if (why == nullptr) continue;
      ESP_LOGW(TAG, "Write refused: frame %u is %s, which is not on the list of live commands; set "
               "allow_persistent_commands: true to allow", (unsigned) (i + 1), why);
      this->status_for_(job.mac, "refused_persistent");
      return;
    }
  }
  if (this->jobs_.size() >= MAX_JOBS) {
    this->status_for_(job.mac, "queue_full");
    return;
  }
  this->jobs_.push_back(std::move(job));
}

void ElkBledomController::write_frames(const uint8_t mac[6], std::vector<std::vector<uint8_t>> frames, uint8_t tag) {
  StatusFlush flush{this};
  ElkBledomJob job;
  memcpy(job.mac, mac, 6);
  job.frames = std::move(frames);
  job.tag = tag;
  if (elk_bledom_enqueue(this->jobs_, std::move(job), MAX_JOBS) == ElkBledomEnqueue::FULL) this->status_for_(mac, "queue_full");
}

void ElkBledomController::write_state(const uint8_t mac[6], bool on, const ElkBledomSnap &snap, bool fade_end) {
  StatusFlush flush{this};
  ElkBledomJob job;
  memcpy(job.mac, mac, 6);
  job.light = true;
  job.on = on;
  job.snap = snap;
  job.fade_end = fade_end;
  job.tag = ELK_BLEDOM_TAG_LIGHT;
  if (elk_bledom_enqueue(this->jobs_, std::move(job), MAX_JOBS) == ElkBledomEnqueue::FULL) this->status_for_(mac, "queue_full");
}

void ElkBledomController::read(const std::string &mac) {
  StatusFlush flush{this};
  ElkBledomJob job;
  if (!this->parse_mac_(mac, job.mac)) {
    ESP_LOGW(TAG, "Bad MAC '%s'", mac.c_str());
    this->queue_status_(mac, "bad_mac");
    return;
  }
  job.read = true;
  if (this->jobs_.size() >= MAX_JOBS) {
    this->status_for_(job.mac, "queue_full");
    return;
  }
  this->jobs_.push_back(std::move(job));
}

ElkBledomSent *ElkBledomController::find_sent_(const uint8_t mac[6]) {
  for (auto &s : this->sent_)
    if (memcmp(s.mac, mac, 6) == 0) return &s;
  return nullptr;
}

// done = false: the job's first frame went out. Until its last one has too, the lamp may be between two states.
void ElkBledomController::remember_sent_(const ElkBledomJob &job, bool done) {
  ElkBledomSent *s = this->find_sent_(job.mac);
  const ElkBledomSentKind kind = elk_bledom_sent_kind(job, s != nullptr ? s->kind : ElkBledomSentKind::NONE);
  const bool keeps = job.tag == ELK_BLEDOM_TAG_BRIGHTNESS && kind == ElkBledomSentKind::EFFECT;
  if (keeps) return;
  if (!done || kind == ElkBledomSentKind::NONE) {
    if (s != nullptr) this->sent_.erase(this->sent_.begin() + (s - this->sent_.data()));
    return;
  }
  if (s == nullptr) {
    if (this->sent_.size() >= MAX_SENT) this->sent_.erase(this->sent_.begin());
    this->sent_.emplace_back();
    s = &this->sent_.back();
    memcpy(s->mac, job.mac, 6);
  }
  s->kind = kind;
  s->on = job.on;
  s->snap = job.snap;
}

ElkBledomSentKind ElkBledomController::last_command(const uint8_t mac[6], bool &on, ElkBledomSnap &snap) const {
  ElkBledomSent last;
  for (const auto &s : this->sent_)
    if (memcmp(s.mac, mac, 6) == 0) last = s;
  for (const auto &j : this->jobs_) {
    if (memcmp(j.mac, mac, 6) != 0 || (!j.light && j.frames.empty())) continue;  // reads and reconnects send nothing
    last.kind = elk_bledom_sent_kind(j, last.kind);
    last.on = j.on;
    last.snap = j.snap;
  }
  if (last.kind == ElkBledomSentKind::STATE) {
    on = last.on;
    snap = last.snap;
  }
  return last.kind;
}

void ElkBledomController::disconnect() {
  this->jobs_.clear();
  this->keep_valid_ = false;  // an explicit disconnect also ends stay-connected until the next command
  this->close_();
}

void ElkBledomController::keep_failed_(const uint8_t mac[6]) {
  if (this->idle_timeout_ != 0 || !this->keep_valid_ || memcmp(mac, this->keep_mac_, 6) != 0) return;
  if (this->keep_failures_ < 255) this->keep_failures_++;
  this->reconnect_at_ = millis() + elk_bledom_reconnect_delay_ms(this->keep_failures_);
}

void ElkBledomController::start_connect_() {
  ElkBledomJob &job = this->jobs_.front();
  // A stay-connected reconnect (ELK_BLEDOM_TAG_KEEPALIVE) is never retried here: every failure path drops it at once
  // (open failure, connect timeout, drop before discovery ends), and the backoff repeats it. So real commands
  // never wait for a second 20 s attempt at a lamp that is switched off.
  if (job.attempts >= MAX_ATTEMPTS) {
    this->fail_front_("gave_up");
    return;
  }
  job.attempts++;
  job.next = 0;  // a retry resends the whole sequence, never just its tail
  job.planned = false;
  this->write_errors_ = 0;
  this->landed_ = ElkBledomLanded{};  // a new connection: the lamp's state is unknown until a full state is sent
  memcpy(this->bda_, job.mac, 6);
  this->fff3_handle_ = 0;
  this->svc_start_ = this->svc_end_ = 0;
  this->conn_id_ = NO_CONN;
  this->cancel_pending_ = false;
  // MELK-OA21 lamps advertise with a public address (verified in the 2025-12-16 captures).
  esp_err_t err = esp_ble_gattc_open(this->gattc_if_, this->bda_, BLE_ADDR_TYPE_PUBLIC, true);
  if (err != ESP_OK) {
    ESP_LOGW(TAG, "esp_ble_gattc_open failed: %d", err);
    this->fail_front_("connect_failed");
    return;
  }
  this->state_ = State::CONNECTING;
  this->state_since_ = millis();
  this->status_("connecting");
}

void ElkBledomController::close_() {
  switch (this->state_) {
    case State::CONNECTING:
      // A pending connect can't be cancelled through Bluedroid; close it as soon as its OPEN_EVT arrives.
      this->cancel_pending_ = true;
      return;
    case State::DISCOVERING:
    case State::READY:
      esp_ble_gattc_close(this->gattc_if_, this->conn_id_);
      this->state_ = State::DISCONNECTING;
      this->state_since_ = millis();
      return;
    default:
      return;
  }
}

// A write or read call failed: close a link that is dead (it may have dropped without a disconnect event) or keeps
// failing, so the next command (or the stay-connected reconnect) opens a fresh one.
void ElkBledomController::write_error_(esp_err_t err) {
  if (this->write_errors_ < 255) this->write_errors_++;
  if (elk_bledom_close_after_write_error(err == ESP_ERR_INVALID_STATE, this->write_errors_)) this->close_();
}

void ElkBledomController::set_idle_() {
  this->state_ = State::IDLE;
  this->conn_id_ = NO_CONN;
  this->fff3_handle_ = 0;
  this->read_pending_ = false;
  this->cancel_pending_ = false;
  this->state_since_ = millis();
}

void ElkBledomController::ble_before_disabled_event_handler() {
  // The stack is going down: interface ids and connections become invalid, and a scan ends.
  if (this->scan_running()) this->scan_finish_("failed", "Bluetooth was disabled");
  this->gattc_if_ = ESP_GATT_IF_NONE;
  this->state_ = State::UNREGISTERED;
  this->conn_id_ = NO_CONN;
  this->read_pending_ = false;
  this->cancel_pending_ = false;
  this->register_retry_at_ = 0;
}

void ElkBledomController::loop() {
  StatusFlush flush{this};
  const uint32_t now = millis();
  this->scan_loop_(now);
  switch (this->state_) {
    case State::UNREGISTERED:
      if (this->jobs_.empty()) return;  // register only once MELK is actually used
      if (this->register_retry_at_ != 0 && (int32_t) (now - this->register_retry_at_) < 0) return;
      if (esp_ble_gattc_app_register(ELK_BLEDOM_APP_ID) == ESP_OK) {
        this->state_ = State::REGISTERING;
        this->state_since_ = now;
      } else {
        this->register_retry_at_ = now + REGISTER_BACKOFF_MS;
        this->fail_all_("register_failed");
      }
      return;
    case State::REGISTERING:
      if (now - this->state_since_ > REGISTER_GUARD_MS) {
        this->state_ = State::UNREGISTERED;
        this->register_retry_at_ = now + REGISTER_BACKOFF_MS;
        this->fail_all_("register_timeout");
      }
      return;
    case State::IDLE:
      // No new connection while a MELK scan has the scanner: queued jobs (and stay-connected reconnects) wait.
      if (this->scan_running()) return;
      if (elk_bledom_keepalive_due(this->idle_timeout_, this->keep_valid_, this->jobs_.empty(), now, this->reconnect_at_)) {
        ElkBledomJob job;
        memcpy(job.mac, this->keep_mac_, 6);
        job.tag = ELK_BLEDOM_TAG_KEEPALIVE;
        this->jobs_.push_back(std::move(job));
      }
      if (!this->jobs_.empty()) this->start_connect_();
      return;
    case State::CONNECTING:
      if (now - this->state_since_ > CONNECT_GUARD_MS) {
        // The stack never answered. Any late OPEN_EVT is closed by the handler (state no longer CONNECTING).
        if (!this->cancel_pending_) this->fail_front_("connect_timeout");
        this->set_idle_();
      }
      return;
    case State::DISCOVERING:
      if (now - this->state_since_ > DISCOVER_GUARD_MS) {
        this->fail_front_("discover_timeout");
        this->close_();
      }
      return;
    case State::DISCONNECTING:
      if (now - this->state_since_ > DISCONNECT_GUARD_MS) this->set_idle_();  // no DISCONNECT_EVT came
      return;
    case State::READY:
      break;
  }

  // READY: serve the front job if it is for this lamp, else close and reconnect to the next lamp.
  if (this->read_pending_) {
    if (now - this->last_activity_ > READ_GUARD_MS) {
      this->read_pending_ = false;
      this->status_("read_timeout");
    }
    return;
  }
  if (this->jobs_.empty()) {
    if (elk_bledom_idle_expired(this->idle_timeout_, now, this->last_activity_)) {
      this->status_("idle_disconnect");
      this->close_();
    }
    return;
  }
  ElkBledomJob &job = this->jobs_.front();
  if (memcmp(job.mac, this->bda_, 6) != 0) {
    this->close_();
    return;
  }
  // A transition end whose state is already on the lamp plans no frames; it is popped below without a write.
  if (!job.planned) elk_bledom_plan_job(job, this->landed_);
  if (!elk_bledom_write_due(now, this->last_write_, this->write_spacing_)) return;
  if (job.next < job.frames.size()) {
    std::vector<uint8_t> &f = job.frames[job.next];
    esp_err_t err = esp_ble_gattc_write_char(this->gattc_if_, this->conn_id_, this->fff3_handle_, f.size(), f.data(),
                                             ESP_GATT_WRITE_TYPE_NO_RSP, ESP_GATT_AUTH_REQ_NONE);
    this->last_write_ = this->last_activity_ = now;
    if (err != ESP_OK) {
      ESP_LOGW(TAG, "write failed: %d", err);
      this->landed_ = ElkBledomLanded{};       // part of a state may have landed: resend it all next time
      this->fail_front_("write_failed");  // the rest of this job is dropped (frames already sent stay sent)
      this->write_error_(err);
      return;
    }
    this->write_errors_ = 0;
    ESP_LOGD(TAG, "[%s] wrote %s", this->mac_str_(this->bda_).c_str(), to_hex(f.data(), f.size()).c_str());
    if (job.next == 0) this->remember_sent_(job, false);
    job.next++;
    if (job.next < job.frames.size()) return;
    this->remember_sent_(job, true);
    this->landed_ = elk_bledom_landed_after(job, this->landed_);
    if (job.read) return;
    this->status_("written");
  } else if (job.read) {
    esp_err_t err =
        esp_ble_gattc_read_char(this->gattc_if_, this->conn_id_, this->fff3_handle_, ESP_GATT_AUTH_REQ_NONE);
    this->last_activity_ = now;
    if (err != ESP_OK) {
      ESP_LOGW(TAG, "read failed: %d", err);
      this->fail_front_("read_failed");
      this->write_error_(err);
      return;
    }
    this->write_errors_ = 0;
    this->read_pending_ = true;
  }
  this->jobs_.pop_front();
}

void ElkBledomController::gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if,
                                         esp_ble_gattc_cb_param_t *param) {
  StatusFlush flush{this};
  if (event == ESP_GATTC_REG_EVT) {
    if (param->reg.app_id != ELK_BLEDOM_APP_ID) return;
    if (this->state_ != State::REGISTERING) {
      // Late answer after our 5 s guard: adopt a success (Bluedroid's client would otherwise keep a second slot).
      if (this->state_ == State::UNREGISTERED && param->reg.status == ESP_GATT_OK) {
        this->gattc_if_ = gattc_if;
        this->register_retry_at_ = 0;
        this->set_idle_();
        ESP_LOGI(TAG, "GATT client registered late (if %d)", gattc_if);
      }
      return;
    }
    if (param->reg.status == ESP_GATT_OK) {
      this->gattc_if_ = gattc_if;
      this->register_retry_at_ = 0;
      this->set_idle_();
      ESP_LOGI(TAG, "GATT client registered (if %d)", gattc_if);
    } else {
      ESP_LOGE(TAG, "GATT client register failed: %d", param->reg.status);
      this->state_ = State::UNREGISTERED;
      this->register_retry_at_ = millis() + REGISTER_BACKOFF_MS;
      this->fail_all_("register_failed");
    }
    return;
  }
  if (this->gattc_if_ == ESP_GATT_IF_NONE || gattc_if != this->gattc_if_) return;

  switch (event) {
    case ESP_GATTC_OPEN_EVT: {
      bool ours = this->state_ == State::CONNECTING && memcmp(param->open.remote_bda, this->bda_, 6) == 0;
      if (param->open.status == ESP_GATT_OK && (!ours || this->cancel_pending_)) {
        // A connect we no longer want (cancelled, timed out or for another lamp): drop it at once.
        ESP_LOGD(TAG, "[%s] closing unwanted connection", this->mac_str_(param->open.remote_bda).c_str());
        esp_ble_gattc_close(gattc_if, param->open.conn_id);
        if (ours) {
          this->conn_id_ = param->open.conn_id;
          this->state_ = State::DISCONNECTING;
          this->state_since_ = millis();
        }
        return;
      }
      if (!ours) return;
      if (param->open.status != ESP_GATT_OK) {
        ESP_LOGW(TAG, "connect failed, status %d", param->open.status);
        bool cancelled = this->cancel_pending_;
        this->set_idle_();
        if (cancelled) return;
        // A stay-connected reconnect is dropped now (one status per try); the backoff repeats it.
        if (!this->jobs_.empty() && this->jobs_.front().tag == ELK_BLEDOM_TAG_KEEPALIVE) {
          this->fail_front_("reconnect_failed");
          return;
        }
        // Keep the job for a second attempt (start_connect_ gives up after MAX_ATTEMPTS).
        // Other lamps go first, so this one can't hold them up.
        this->status_("connect_failed");
        elk_bledom_yield_lamp(this->jobs_, this->bda_);
        return;
      }
      this->conn_id_ = param->open.conn_id;
      this->state_ = State::DISCOVERING;
      this->state_since_ = millis();
      esp_bt_uuid_t uuid;
      uuid.len = ESP_UUID_LEN_16;
      uuid.uuid.uuid16 = SVC_FFF0;
      esp_ble_gattc_search_service(gattc_if, this->conn_id_, &uuid);
      return;
    }
    case ESP_GATTC_SEARCH_RES_EVT:
      if (this->state_ != State::DISCOVERING || param->search_res.conn_id != this->conn_id_) return;
      if (param->search_res.srvc_id.uuid.len == ESP_UUID_LEN_16 &&
          param->search_res.srvc_id.uuid.uuid.uuid16 == SVC_FFF0) {
        this->svc_start_ = param->search_res.start_handle;
        this->svc_end_ = param->search_res.end_handle;
      }
      return;
    case ESP_GATTC_SEARCH_CMPL_EVT: {
      if (this->state_ != State::DISCOVERING || param->search_cmpl.conn_id != this->conn_id_) return;
      if (this->svc_start_ == 0) {
        this->fail_front_("no_fff0_service");
        this->close_();
        return;
      }
      esp_bt_uuid_t uuid;
      uuid.len = ESP_UUID_LEN_16;
      uuid.uuid.uuid16 = CHR_FFF3;
      esp_gattc_char_elem_t elem;
      uint16_t count = 1;
      esp_gatt_status_t st = esp_ble_gattc_get_char_by_uuid(gattc_if, this->conn_id_, this->svc_start_,
                                                            this->svc_end_, uuid, &elem, &count);
      if (st != ESP_GATT_OK || count == 0) {
        this->fail_front_("no_fff3_char");
        this->close_();
        return;
      }
      this->fff3_handle_ = elem.char_handle;
      this->state_ = State::READY;
      // Stay-connected mode holds the lamp it last reached. Its failure count is not cleared here: a drop clears
      // it only if the link held for ELK_BLEDOM_LINK_GOOD_MS (elk_bledom_failures_after_drop), so a lamp that drops every
      // new link keeps backing off.
      if (!this->keep_valid_ || memcmp(this->keep_mac_, this->bda_, 6) != 0) this->keep_failures_ = 0;
      memcpy(this->keep_mac_, this->bda_, 6);
      this->keep_valid_ = true;
      this->ready_since_ = millis();
      this->last_activity_ = millis();
      this->last_write_ = 0;
      ESP_LOGI(TAG, "[%s] ready, FFF3 handle 0x%04X", this->mac_str_(this->bda_).c_str(), this->fff3_handle_);
      this->status_("connected");
      return;
    }
    case ESP_GATTC_READ_CHAR_EVT: {
      if (!this->read_pending_ || param->read.conn_id != this->conn_id_) return;
      this->read_pending_ = false;
      this->last_activity_ = millis();
      if (param->read.status != ESP_GATT_OK) {
        ESP_LOGW(TAG, "read status %d", param->read.status);
        this->status_("read_failed");
        return;
      }
      std::string hex = to_hex(param->read.value, param->read.value_len);
      ESP_LOGI(TAG, "[%s] FFF3 read %s", this->mac_str_(this->bda_).c_str(),
               hex.c_str());
      this->read_cb_.call(this->mac_str_(this->bda_), hex);
      return;
    }
    case ESP_GATTC_DISCONNECT_EVT: {
      // Only the link we hold (conn_id match). Its CLOSE_EVT comes first and is ignored: the link is only gone here.
      if (this->conn_id_ == NO_CONN || param->disconnect.conn_id != this->conn_id_) return;
      if (this->state_ != State::DISCOVERING && this->state_ != State::READY && this->state_ != State::DISCONNECTING)
        return;
      bool unexpected = this->state_ != State::DISCONNECTING;
      bool was_ready = this->state_ == State::READY;
      const uint32_t now = millis();
      ESP_LOGI(TAG, "[%s] disconnected, reason 0x%02X", this->mac_str_(this->bda_).c_str(), param->disconnect.reason);
      this->set_idle_();
      if (unexpected) this->status_("disconnected");
      // A stay-connected reconnect that dropped is not retried (the backoff repeats it).
      if (unexpected && !this->jobs_.empty() && this->jobs_.front().tag == ELK_BLEDOM_TAG_KEEPALIVE)
        this->jobs_.pop_front();
      // Any other unexpected drop keeps the front job; start_connect_ retries it once, then gives up. A lamp that
      // drops the link before it is usable lets other lamps go first, as after a failed connect.
      if (unexpected && !was_ready) elk_bledom_yield_lamp(this->jobs_, this->bda_);
      if (this->idle_timeout_ == 0 && this->keep_valid_ && memcmp(this->bda_, this->keep_mac_, 6) == 0)
        this->keep_failures_ =
            elk_bledom_failures_after_drop(this->keep_failures_, unexpected, was_ready, now - this->ready_since_);
      // Stay-connected mode: reconnect soon (1 s after a good link, backing off after short ones) even with
      // nothing queued, so the next command finds a link.
      this->reconnect_at_ = now + elk_bledom_reconnect_delay_ms(this->keep_failures_);
      return;
    }
    default:
      return;
  }
}

}  // namespace elk_bledom
}  // namespace esphome

#endif
