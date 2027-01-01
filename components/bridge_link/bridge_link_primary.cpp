// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include "bridge_link_primary.h"
#if defined(USE_ESP32) && defined(USE_BRIDGE_LINK_PRIMARY)
#include <algorithm>
#include <cinttypes>
#include <cstring>
#include <string>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#ifdef USE_BRIDGE_LINK_FASTCON
#include "esphome/components/fastcon/fastcon_controller.h"
#endif

namespace esphome {
namespace bridge_link {

static const char *const TAG = "bridge_link";
static const uint16_t APP_ID = 0x4C48;
static const uint32_t OPEN_MAX_MS = 6000;      // one attempt; Bluedroid alone would try for 20 s
// Connected -> characteristics ready. Bluedroid reads the secondary's whole service list first, in some 20 to 25
// questions one after the other, and on a weak connection each may need several tries. A secondary with an older version
// hangs up after 16 s by itself.
static const uint32_t SETUP_MAX_MS = SETUP_TIMEOUT_MS;
static const uint8_t TIMEOUTS_REFRESH = 3;     // setups in a row without an answer: forget what was cached, too
// Connection interval, in 1.25 ms: 30 ms. Every question of the setup waits for the next connection event. The link
// keeps it afterwards: changing it takes an exchange that both ends must finish in time, or the connection is lost, and
// a weak one has more tries per second this way. An idle event is well under 1 ms on air.
static const uint16_t INTERVAL = 24;
static const uint16_t SUPERVISION = 600;       // in 10 ms: a lost connection is noticed after 6 s
static const uint32_t GUARD_MS = 10000;        // an answer from the stack that never came
// An open that fails this fast was never tried on air.
static const uint32_t AT_ONCE_MS = 200;
// After an attempt was given up: close what may have connected all the same, this often and this many times.
static const uint32_t CLEANUP_MS = 500;
static const uint8_t CLEANUPS = 20;
static const uint32_t SCAN_WAIT_MAX_MS = 45000;  // FastCon's listens end by themselves; its watch may not
// Listens that follow each other closer than this are one: a pause must be long enough for an attempt.
static const uint32_t SCAN_QUIET_MS = 10000;

void BridgeLinkPrimary::set_secondary_address(uint64_t address) {
  for (int i = 0; i < 6; i++)
    this->secondary_[i] = address >> (40 - 8 * i);
}

void BridgeLinkPrimary::setup() {
  this->setup_core_(Role::PRIMARY);
  this->backoff_.start(millis());
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr) {
    this->fastcon_->add_on_light_state_replaced_callback([this](uint8_t id) {
      // A resend or a copy is no news for the secondary: the command itself has already ended what it was doing.
      if (this->router_.same_command(id) || this->fastcon_->command_is_resend())
        return;
      this->core_.cancel(id, millis());
      this->router_.commanded(id);
    });
    // A restart for a new lamp slot waits for commands on their way to the other bridge.
    this->fastcon_->add_restart_hold([this] { return this->core_.commands_open() || this->router_.busy(); });
    // After a start, lamps are not asked in between either: an answer could be from before the command.
    this->fastcon_->add_startup_wait([this] { return this->router_.busy(); });
  }
  this->route_setup_();
#endif
  this->readback_setup_();
}

void BridgeLinkPrimary::go_(State s) {
  this->state_ = s;
  this->state_at_ = millis();
}

bool BridgeLinkPrimary::fastcon_scans_() const {
#ifdef USE_BRIDGE_LINK_FASTCON
  return this->fastcon_ != nullptr && this->fastcon_->scan_busy_reason() != nullptr;
#else
  return false;
#endif
}

bool BridgeLinkPrimary::fastcon_pairs_() const {
#ifdef USE_BRIDGE_LINK_FASTCON
  return this->fastcon_ != nullptr && this->fastcon_->is_pairing_lamps();
#else
  return false;
#endif
}

void BridgeLinkPrimary::step_done_(uint32_t now) {
  if (this->step_ < STEPS)
    this->step_ms_[this->step_++] = elapsed(now, this->step_at_);
  this->step_at_ = now;
}

void BridgeLinkPrimary::report_setup_(const char *failed) {
  static const char *const NAMES[STEPS] = {"open", "search", "notify registration", "CCCD write"};
  if (!this->attempt_)
    return;
  this->attempt_ = false;
  std::string steps;
  for (uint8_t i = 0; i < this->step_; i++)
    steps += (i == 0 ? "" : ", ") + std::string(NAMES[i]) + " " + std::to_string(this->step_ms_[i]) + " ms";
  // Other use of the radio during the attempt.
  const char *const radio = this->scanned_ ? (this->lamps_ ? "; scan and lamp traffic meanwhile" : "; scan meanwhile")
                                           : (this->lamps_ ? "; lamp traffic meanwhile" : "");
  if (failed == nullptr) {
    ESP_LOGI(TAG, "Link setup done: %s%s", steps.c_str(), radio);
    return;
  }
  ESP_LOGI(TAG, "Link setup stopped at %s after %" PRIu32 " ms: %s, code 0x%02x%s%s%s",
           this->step_ < STEPS ? NAMES[this->step_] : "the end", millis() - this->step_at_, failed,
           (unsigned) this->code_, steps.empty() ? "" : "; before that ", steps.c_str(), radio);
}

void BridgeLinkPrimary::ended_(const char *why, bool at_once) {
  const bool unopened = this->attempt_ && this->step_ == 0;
  if (this->step_ == STEPS && !this->was_linked_ && !this->core_.linked())
    ESP_LOGI(TAG, "Link ended before authentication: %s, code 0x%02x", why, (unsigned) this->code_);
  this->report_setup_(why);
  const uint32_t now = millis();
  const bool linked = this->was_linked_;
  this->was_linked_ = false;
  this->core_.on_disconnected(0);
  if (linked)
    this->backoff_.link_ended(elapsed(now, this->linked_at_), now);
  else if (at_once && !this->at_once_)
    this->backoff_.yielded(now);  // says nothing about the secondary: soon again, once
  else if (unopened)
    this->backoff_.unopened(now);
  else
    this->backoff_.failed(now);
  this->at_once_ = at_once;
  this->step_ = 0;
  ESP_LOGD(TAG, "No connection: %s", why);
}

void BridgeLinkPrimary::unregister_() {
  // The one call that also cancels an attempt still waiting for the secondary, so the initiator is free for MELK.
  const esp_gatt_if_t gattc_if = this->gattc_if_;
  this->gattc_if_ = ESP_GATT_IF_NONE;
  this->go_(State::UNREGISTERING);
  if (gattc_if == ESP_GATT_IF_NONE || esp_ble_gattc_app_unregister(gattc_if) != ESP_OK)
    this->go_(State::OFF);
  this->cleanup_start_(millis());
}

// The cancel above does nothing once the controller has connected, while Bluedroid still asks the other end for its
// features (long, on a weak connection) and reports no connection yet. Such a connection stays up without an owner,
// takes a slot at the secondary, and every new attempt fails at once until it ends. It can be closed only by address,
// and only when those questions are done, hence the repeats. That does nothing if there is no such connection. The
// address is the secondary's, so no other one is touched (MELK lamps, bluetooth_proxy); it stops before the next
// attempt.
void BridgeLinkPrimary::cleanup_start_(uint32_t now) {
  this->cleanups_ = CLEANUPS;
  this->cleanup_at_ = now - CLEANUP_MS;
  this->cleanup_loop_(now);
}

void BridgeLinkPrimary::cleanup_loop_(uint32_t now) {
  if (this->cleanups_ == 0 || elapsed(now, this->cleanup_at_) < CLEANUP_MS)
    return;
  this->cleanups_--;
  this->cleanup_at_ = now;
  esp_ble_gap_disconnect(this->secondary_);
}

void BridgeLinkPrimary::setup_failed_(const char *why, bool timeout) {
  ESP_LOGW(TAG, "Connected, but %s", why);
  // Its firmware may have changed since the handles were cached. Running out of time says nothing about them.
  if (!timeout || ++this->timeouts_ >= TIMEOUTS_REFRESH) {
    this->timeouts_ = 0;
    esp_ble_gattc_cache_refresh(this->secondary_);
  }
  this->ended_(why);
  this->unregister_();
}

void BridgeLinkPrimary::open_() {
  this->cleanups_ = 0;
  esp_ble_gap_set_prefer_conn_params(this->secondary_, INTERVAL, INTERVAL, 0, SUPERVISION);
  this->attempt_ = true;
  this->scanned_ = this->lamps_ = false;
  this->step_ = 0;
  this->step_at_ = millis();
  this->code_ = 0;
  this->go_(State::OPENING);
  this->rx_ = this->tx_ = this->cccd_ = this->start_ = this->end_ = 0;
  if (esp_ble_gattc_open(this->gattc_if_, this->secondary_, BLE_ADDR_TYPE_PUBLIC, true) != ESP_OK) {
    this->go_(State::IDLE);
    this->ended_("open refused");
  }
}

void BridgeLinkPrimary::wait_for_scan_(uint32_t now) {
  if (this->waiting_)
    return;
  this->waiting_ = true;
  this->wait_since_ = now;
}

void BridgeLinkPrimary::loop() {
  const uint32_t now = millis();
  if (!ble_active_())
    return;
  this->status_loop_(now);
  this->core_.loop(now);
#ifdef USE_BRIDGE_LINK_FASTCON
  this->router_.loop(now);
#endif
  if (this->core_.linked())
    this->was_linked_ = true;
  if (this->attempt_) {
    this->scanned_ |= this->fastcon_scans_();
    this->lamps_ |= this->busy_() || !this->advertiser_free_();
  }
  this->readback_loop_(now);
  this->cleanup_loop_(now);
  const bool scan = this->fastcon_scans_();
  if (scan)
    this->scan_at_ = now;
  else if (elapsed(now, this->scan_at_) >= SCAN_QUIET_MS)
    this->waiting_ = false;
  // Listens before it don't count for a pairing: every one gets the full wait.
  if (!this->fastcon_pairs_())
    this->no_pairing_at_ = now;
  const bool pairing_first = elapsed(now, this->no_pairing_at_) < SCAN_WAIT_MAX_MS && this->fastcon_pairs_();
  const uint32_t in_state = elapsed(now, this->state_at_);
  switch (this->state_) {
    case State::OFF:
    case State::IDLE: {
      if (!this->backoff_.due(now))
        return;
      // Wait (without counting it as a failure) for a quiet radio.
      if (scan)
        this->wait_for_scan_(now);
      this->ignore_scan_ = this->waiting_ && elapsed(now, this->wait_since_) >= SCAN_WAIT_MAX_MS;
      if (this->busy_() || !this->advertiser_free_() || (scan && !this->ignore_scan_) || pairing_first)
        return;
      if (this->state_ == State::OFF) {
        this->go_(State::REGISTERING);
        if (esp_ble_gattc_app_register(APP_ID) != ESP_OK) {
          this->go_(State::OFF);
          this->ended_("no GATT client");
        }
        return;
      }
      this->open_();
      return;
    }
    case State::OPENING:
      if (this->busy_() || (!this->ignore_scan_ && scan) || pairing_first) {
        if (scan)
          this->wait_for_scan_(now);
        this->attempt_ = false;
        this->unregister_();
        this->backoff_.yielded(now);
        ESP_LOGD(TAG, "Attempt given up: a lamp connection or a scan needs the radio");
      } else if (in_state >= OPEN_MAX_MS) {
        this->ended_("the secondary did not answer");
        this->unregister_();
      }
      return;
    case State::SETUP:
      if (in_state >= SETUP_MAX_MS)
        this->setup_failed_("its link service was not ready in time", true);
      return;
    case State::READY:
      if (elapsed(now, this->rssi_at_) >= RSSI_INTERVAL_MS && this->core_.linked()) {
        this->rssi_at_ = now;
        esp_ble_gap_read_rssi(this->secondary_);
      }
      return;
    case State::CLOSING:
      if (in_state >= GUARD_MS) {
        this->ended_("closed (no confirmation)");
        this->unregister_();
      }
      return;
    case State::REGISTERING:
      if (in_state >= GUARD_MS) {
        this->go_(State::OFF);
        this->ended_("no GATT client");
      }
      return;
    case State::UNREGISTERING:
      if (in_state >= GUARD_MS)
        this->go_(State::OFF);
      return;
  }
}

void BridgeLinkPrimary::gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if,
                                        esp_ble_gattc_cb_param_t *param) {
  if (event == ESP_GATTC_REG_EVT) {
    if (param->reg.app_id != APP_ID || this->state_ != State::REGISTERING)
      return;
    if (param->reg.status != ESP_GATT_OK) {
      this->go_(State::OFF);
      this->ended_("no GATT client");
      return;
    }
    this->gattc_if_ = gattc_if;
    this->go_(State::IDLE);
    return;
  }
  if (event == ESP_GATTC_UNREG_EVT) {
    // MELK never unregisters, so while this one waits the event is its own.
    if (this->state_ == State::UNREGISTERING)
      this->go_(State::OFF);
    return;
  }
  if (this->gattc_if_ == ESP_GATT_IF_NONE || gattc_if != this->gattc_if_)
    return;
  const uint32_t now = millis();
  switch (event) {
    case ESP_GATTC_OPEN_EVT:
      if (this->state_ != State::OPENING || memcmp(param->open.remote_bda, this->secondary_, 6) != 0)
        return;
      if (param->open.status != ESP_GATT_OK) {
        this->code_ = param->open.status;
        this->go_(State::IDLE);
        const bool at_once = elapsed(now, this->step_at_) < AT_ONCE_MS;
        this->cleanup_start_(now);  // always: in a slow main loop a failure at once does not look like one
        this->ended_(at_once ? "refused at once, an earlier connection may still be ending"
                             : "the secondary did not answer", at_once);
        return;
      }
      this->conn_id_ = param->open.conn_id;
      this->go_(State::SETUP);
      this->step_done_(now);
      {
        esp_bt_uuid_t uuid;
        uuid.len = ESP_UUID_LEN_128;
        memcpy(uuid.uuid.uuid128, UUID_SERVICE, 16);
        if (esp_ble_gattc_search_service(this->gattc_if_, this->conn_id_, &uuid) != ESP_OK)
          this->setup_failed_("the service search did not start");
      }
      return;
    case ESP_GATTC_SEARCH_RES_EVT:
      if (this->state_ != State::SETUP || param->search_res.conn_id != this->conn_id_)
        return;
      this->start_ = param->search_res.start_handle;
      this->end_ = param->search_res.end_handle;
      return;
    case ESP_GATTC_SEARCH_CMPL_EVT: {
      if (this->state_ != State::SETUP || param->search_cmpl.conn_id != this->conn_id_)
        return;
      this->code_ = param->search_cmpl.status;
      if (param->search_cmpl.status != ESP_GATT_OK || this->start_ == 0)
        return this->setup_failed_("it has no link service (is it a secondary?)");
      this->step_done_(now);
      auto find = [this](const uint8_t *uuid128) -> uint16_t {
        esp_bt_uuid_t uuid;
        uuid.len = ESP_UUID_LEN_128;
        memcpy(uuid.uuid.uuid128, uuid128, 16);
        esp_gattc_char_elem_t c;
        uint16_t count = 1;
        if (esp_ble_gattc_get_char_by_uuid(this->gattc_if_, this->conn_id_, this->start_, this->end_, uuid, &c,
                                           &count) != ESP_GATT_OK ||
            count == 0)
          return 0;
        return c.char_handle;
      };
      this->rx_ = find(UUID_RX);
      this->tx_ = find(UUID_TX);
      esp_bt_uuid_t uuid;
      uuid.len = ESP_UUID_LEN_16;
      uuid.uuid.uuid16 = UUID_CCCD;
      esp_gattc_descr_elem_t d;
      uint16_t count = 1;
      if (this->tx_ != 0 && esp_ble_gattc_get_descr_by_char_handle(this->gattc_if_, this->conn_id_, this->tx_, uuid, &d,
                                                                   &count) == ESP_GATT_OK &&
          count > 0)
        this->cccd_ = d.handle;
      if (this->rx_ == 0 || this->tx_ == 0 || this->cccd_ == 0 ||
          esp_ble_gattc_register_for_notify(this->gattc_if_, this->secondary_, this->tx_) != ESP_OK)
        this->setup_failed_("its link service is incomplete");
      return;
    }
    case ESP_GATTC_REG_FOR_NOTIFY_EVT: {
      if (this->state_ != State::SETUP || param->reg_for_notify.handle != this->tx_)
        return;
      this->code_ = param->reg_for_notify.status;
      if (param->reg_for_notify.status != ESP_GATT_OK)
        return this->setup_failed_("its notifications could not be turned on");
      this->step_done_(now);
      uint8_t on[2] = {1, 0};
      if (esp_ble_gattc_write_char_descr(this->gattc_if_, this->conn_id_, this->cccd_, sizeof(on), on,
                                         ESP_GATT_WRITE_TYPE_RSP, ESP_GATT_AUTH_REQ_NONE) != ESP_OK)
        this->setup_failed_("its notifications could not be turned on");
      return;
    }
    case ESP_GATTC_WRITE_DESCR_EVT:
      if (this->state_ != State::SETUP || param->write.conn_id != this->conn_id_ || param->write.handle != this->cccd_)
        return;
      this->code_ = param->write.status;
      if (param->write.status != ESP_GATT_OK)
        return this->setup_failed_("its notifications could not be turned on");
      this->step_done_(now);
      this->report_setup_(nullptr);
      this->timeouts_ = 0;
      this->go_(State::READY);
      this->core_.on_connected(0, now);
      return;
    case ESP_GATTC_WRITE_CHAR_EVT:
      if (this->state_ == State::READY && param->write.conn_id == this->conn_id_ && param->write.handle == this->rx_)
        this->core_.on_chunk_sent(0, param->write.status == ESP_GATT_OK || param->write.status == ESP_GATT_CONGESTED,
                                  now);
      return;
    case ESP_GATTC_NOTIFY_EVT:
      if (this->state_ == State::READY && param->notify.conn_id == this->conn_id_ && param->notify.handle == this->tx_)
        this->core_.on_chunk(0, param->notify.value, param->notify.value_len, now);
      return;
    case ESP_GATTC_DISCONNECT_EVT:
      // Every registered client hears about every connection: only ours.
      if (memcmp(param->disconnect.remote_bda, this->secondary_, 6) != 0)
        return;
      if (this->state_ != State::SETUP && this->state_ != State::READY && this->state_ != State::CLOSING)
        return;
      if (this->state_ == State::SETUP)
        this->timeouts_ = 0;  // it ended in another way
      this->go_(State::IDLE);
      this->code_ = param->disconnect.reason;
      this->ended_("disconnected");
      return;
    default:
      return;
  }
}

void BridgeLinkPrimary::gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) {
  if (event == ESP_GAP_BLE_READ_RSSI_COMPLETE_EVT && memcmp(param->read_rssi_cmpl.remote_addr, this->secondary_, 6) == 0)
    this->rssi_read_(param->read_rssi_cmpl.status, param->read_rssi_cmpl.rssi);
}

void BridgeLinkPrimary::ble_before_disabled_event_handler() {
  // The stack goes down with every connection and registration.
  this->gattc_if_ = ESP_GATT_IF_NONE;
  this->cleanups_ = this->timeouts_ = 0;
  this->go_(State::OFF);
  this->ended_("Bluetooth was disabled");
}

bool BridgeLinkPrimary::send_chunk(uint8_t slot, const uint8_t *data, size_t len) {
  return this->state_ == State::READY &&
         esp_ble_gattc_write_char(this->gattc_if_, this->conn_id_, this->rx_, len, const_cast<uint8_t *>(data),
                                  ESP_GATT_WRITE_TYPE_NO_RSP, ESP_GATT_AUTH_REQ_NONE) == ESP_OK;
}

void BridgeLinkPrimary::disconnect(uint8_t slot) {
  if (this->state_ == State::READY)
    this->go_(State::CLOSING);
  if (this->state_ == State::CLOSING)
    esp_ble_gattc_close(this->gattc_if_, this->conn_id_);
}

void BridgeLinkPrimary::query(const std::vector<int32_t> &light_ids) {
  uint8_t ids[QUERY_IDS_MAX];
  size_t n = 0;
  const char *why = nullptr;
  for (int32_t id : light_ids) {
    if (id < 1 || id > 255)
      why = "light IDs must be 1 to 255";
    else if (n < QUERY_IDS_MAX)
      ids[n++] = id;
    else
      why = "1 to 8 light IDs are needed";
  }
  if (why == nullptr)
    why = this->core_.query(ids, n, millis());
  if (why != nullptr)
    this->result_("query", 0, 0, "refused", why);
}

void BridgeLinkPrimary::lamp_set(int light, bool on, int brightness, int red, int green, int blue, int warm, int cold) {
  const char *why = nullptr;
  if (light < 1 || light > 255) {
    why = "the light ID must be 1 to 255";
  } else {
    // As fastcon's lamp_set: below 0 = not given, above 255 = 255.
    auto level = [](int v) -> int16_t { return v < 0 ? -1 : std::min(v, 255); };
    LampSet l;
    l.light = light;
    l.on = on;
    l.brightness = level(brightness);
    l.red = level(red);
    l.green = level(green);
    l.blue = level(blue);
    l.warm = level(warm);
    l.cold = level(cold);
    const uint32_t now = millis();
    why = this->core_.lamp_set(l, now);
#ifdef USE_BRIDGE_LINK_FASTCON
    if (why == nullptr) {
      this->router_.commanded(l.light);
      this->lamp_given_(l, now);
      if (this->fastcon_ != nullptr)
        this->fastcon_->light_given_elsewhere(l.light);
    }
#endif
  }
  if (why != nullptr)
    this->result_("lamp_set", 0, light, "refused", why);
}

// ---- light entities that send from the secondary (send_from) -------------------------------------------------------------

#ifdef USE_BRIDGE_LINK_FASTCON
void BridgeLinkPrimary::set_fastcon(fastcon::FastconController *f) {
  BridgeLink::set_fastcon(f);
  this->router_.set_link(this);
  if (f != nullptr)
    f->set_lamp_router(&this->router_);
}

void BridgeLinkPrimary::route_setup_() {
  const std::vector<uint8_t> lights = this->router_.lights();  // the light entities are set up before this component
  if (this->fastcon_ == nullptr || lights.empty())
    return;
  for (uint8_t id : lights)
    this->core_.watch(id);
}

void BridgeLinkPrimary::lamp_given_(const LampSet &l, uint32_t now) {
  if (this->fastcon_ == nullptr)
    return;
  // The secondary sends the newest command now: this bridge's own older ones must not follow it.
  this->fastcon_->cancel_lights({l.light});
#ifdef USE_LIGHT_SHOWS
  this->fastcon_->show_lamp_elsewhere(l.light, l.on, l.brightness, l.red, l.green, l.blue, l.warm, l.cold);
#endif
  if (this->readback_on_)
    this->readback_.commanded(l.light, now);
}

fastcon::LampLink::Taken BridgeLinkPrimary::send_lamp(uint8_t light, const std::vector<uint8_t> &data, bool power,
                                                      uint32_t &id) {
  if (!this->core_.linked())
    return Taken::DOWN;
  // The arguments that make the secondary's lamp_set send these very bytes (lamp_data_ in fastcon_lamps.cpp).
  LampSet l;
  l.light = light;
  l.on = data[0] != 0;
  if (l.on)
    l.brightness = ((data[0] & 0x7F) * 255 + 63) / 127;
  if (l.on && data.size() >= 6) {
    l.blue = data[1];
    l.red = data[2];
    l.green = data[3];
    l.warm = data[4];
    l.cold = data[5];
  }
  const uint32_t now = millis();
  // The secondary remembers on and off by itself, and what it knows may be older than what this bridge knows. After a
  // cancel its next "on" carries the power command. That message is as old as the link, so any version understands it.
  // The same if this bridge still has the power command in its own queue: it ends below.
  if (power || (l.on && this->fastcon_->power_unsent(light)))
    this->core_.cancel(light, now);
  if (this->core_.lamp_set(l, now, &id) != nullptr)
    return this->core_.linked() ? Taken::BUSY : Taken::DOWN;
  this->lamp_given_(l, now);
  // cancel_lights marks the lamp's power as unknown here. The light entity has just dealt with that.
  this->fastcon_->set_power_needed(light, !l.on);
  return Taken::YES;
}

#endif

void BridgeLinkPrimary::on_link(bool up, const char *reason) {
  BridgeLink::on_link(up, reason);
#ifdef USE_BRIDGE_LINK_FASTCON
  if (up)
    this->router_.link_up(millis());
  else
    this->router_.link_down(millis());
#endif
}

void BridgeLinkPrimary::on_lamp_result(const LampSet &lamp, const char *result, const char *reason) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->router_.owns(lamp.light, lamp.id)) {
    // A light entity's own command: no event for Home Assistant, which has the entity.
    ESP_LOGD(TAG, "Light %u over the link: %s%s%s", (unsigned) lamp.light, result, *reason ? ", " : "", reason);
    if (strcmp(result, "sent") == 0 && this->readback_on_)
      this->readback_.commanded(lamp.light, millis());  // asked about once this has settled
    this->router_.result(lamp.light, lamp.id, result, millis());
    return;
  }
#endif
  BridgeLink::on_lamp_result(lamp, result, reason);
}

// ---- readback -------------------------------------------------------------------------------------------------------

std::vector<uint8_t> BridgeLinkPrimary::readback_lights_() const {
  std::vector<uint8_t> out;
#ifdef USE_BRIDGE_LINK_FASTCON
  for (int id = 1; id <= 255; id++)
    if (this->fastcon_ != nullptr && this->fastcon_->in_light(id))
      out.push_back(id);
#endif
  return out;
}

void BridgeLinkPrimary::readback_setup_() {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (!this->readback_on_ || this->fastcon_ == nullptr)
    return;
  for (uint8_t id : this->readback_lights_())
    this->readback_.add_light(id);
  // The bridge's own readback leaves the asking to this one while the link is up.
  this->fastcon_->set_readback_elsewhere([this]() { return this->core_.linked(); },
                                         [this](uint8_t id) { return this->readback_.due(id); });
  // After a start: the lamps this bridge has not heard yet.
  this->fastcon_->set_ask_elsewhere([this](const uint8_t *ids, size_t count) {
    for (size_t i = 0; i < count; i++)
      this->readback_.ask(ids[i], millis());
  });
  this->fastcon_->add_on_light_commanded_callback([this](uint8_t id) {
    if (this->fastcon_->command_is_resend())
      this->readback_.resent(id, millis());
    else
      this->readback_.commanded(id, millis());
  });
  // The one above comes once per loop pass: a command right after a resend of the same light must not be missed.
  this->fastcon_->add_on_light_state_replaced_callback([this](uint8_t id) {
    if (!this->fastcon_->command_is_resend())
      this->readback_.commanded(id, millis());
  });
  // Replies the primary hears itself count too, and so do the ones on_reply() passes in.
  this->fastcon_->add_on_reply_check_callback(
      [this](uint16_t light, uint8_t kind, const std::vector<uint8_t> &, bool strong) {
        if (!strong || kind != 0 || light < 1 || light > 255)
          return;
        // With lamp reports on it is known whether an answer is from after the last command, whoever asked.
        if (this->fastcon_->lamp_answer_current(light))
          this->readback_.done(light);
        else
          this->readback_.answered(light);
      });
#endif
}

void BridgeLinkPrimary::readback_loop_(uint32_t now) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (!this->readback_on_ || this->fastcon_ == nullptr)
    return;
  this->readback_.loop(now);
  if (!this->core_.linked() || this->fastcon_->asking_held())
    return;
  uint8_t ids[QUERY_IDS_MAX];
  // Copies of a command still queued or just sent: its answer would come too early. Resends don't count: they can come
  // every few seconds for a minute.
  const uint8_t n = this->readback_.next(now, ids, QUERY_IDS_MAX, [this](uint8_t light) {
    return this->fastcon_->light_command_settling(light, 3000);
  });
  uint32_t id = 0;
  if (n == 0 || this->core_.query(ids, n, now, &id) != nullptr)
    return;  // the link is busy: tried again on the next loop
  this->readback_id_ = id;
  this->readback_open_ = true;
  this->readback_count_ = n;
  std::copy(ids, ids + n, this->readback_ids_);
  this->readback_.asked(ids, n, now);
#endif
}

void BridgeLinkPrimary::readback_now() {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->readback_on_)
    this->readback_.ask_all(millis());
#endif
}

void BridgeLinkPrimary::on_query_result(uint32_t id, const char *result, const char *reason) {
  if (!this->readback_open_ || id != this->readback_id_)
    return BridgeLink::on_query_result(id, result, reason);
  this->readback_open_ = false;  // its own queries are no news for Home Assistant
#ifdef USE_BRIDGE_LINK_FASTCON
  if (strcmp(result, "accepted") != 0) {
    ESP_LOGD(TAG, "Readback query: %s %s", result, reason);
    this->readback_.not_asked(millis());
  } else {
    // Not one that got a command meanwhile: this question is about the state before it.
    uint8_t *end = std::remove_if(this->readback_ids_, this->readback_ids_ + this->readback_count_,
                                  [this](uint8_t light) { return !this->readback_.fresh(light); });
    this->fastcon_->remote_question(this->readback_ids_, end - this->readback_ids_);
  }
#endif
}

void BridgeLinkPrimary::on_reply(const Reply &r) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr && r.strong && r.kind == 0 && r.light >= 1 && r.light <= 255) {
    const std::vector<uint8_t> data(r.data, r.data + r.len);
    const bool fresh = this->readback_on_ && this->readback_.fresh(r.light);
    this->fastcon_->remote_answer(r.light, data, r.rssi, fresh);  // for the lamp reports
    if (fresh)
      this->fastcon_->remote_reply(r.light, r.kind, data);
  }
#endif
  BridgeLink::on_reply(r);
}

void BridgeLinkPrimary::update() {
  BridgeLink::update();
#if defined(USE_TEXT_SENSOR) && defined(USE_BRIDGE_LINK_FASTCON)
  if (this->not_answering_sensor_ == nullptr || !this->readback_on_ || this->fastcon_ == nullptr)
    return;
  std::string out;
  if (!this->core_.linked()) {
    out = "bridge link down";
  } else {
    for (uint8_t id : this->readback_lights_()) {
      if (!this->readback_.silent(id, millis()))
        continue;
      const std::string name = this->fastcon_->lamp_name(id);
      if (out.size() + name.size() > 240) {  // Home Assistant keeps 255 characters
        out += ", ...";
        break;
      }
      out += (out.empty() ? "" : ", ") + name;
    }
    if (out.empty())
      out = "none";
  }
  if (!this->not_answering_sensor_->has_state() || this->not_answering_sensor_->state != out)
    this->not_answering_sensor_->publish_state(out);
#endif
}

void BridgeLinkPrimary::dump_config() {
  this->dump_common_("primary (connects to the secondary)");
  if (this->readback_on_)
    ESP_LOGCONFIG(TAG, "  Readback: %u lights", (unsigned) this->readback_lights_().size());
}

}  // namespace bridge_link
}  // namespace esphome
#endif
