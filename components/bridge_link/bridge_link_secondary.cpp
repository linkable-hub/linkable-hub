// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include "bridge_link_secondary.h"
#if defined(USE_ESP32) && defined(USE_BRIDGE_LINK_SECONDARY)
#include <cinttypes>
#include <esp_gatt_common_api.h>
#include <esp_system.h>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#ifdef USE_WIFI
#include "esphome/components/wifi/wifi_component.h"
#endif
#ifdef USE_BRIDGE_LINK_FASTCON
#include "esphome/components/fastcon/fastcon_controller.h"
#endif

namespace esphome {
namespace bridge_link {

static const char *const TAG = "bridge_link";
static const uint16_t APP_ID = 0x4C4E;
static const uint32_t SERVICE_MAX_MS = 10000, SERVICE_RETRY_MS = 60000;
static const uint32_t ADVERT_SETTLE_MS = 50;       // FastCon quiet for this long before the link's advert goes on air
static const uint32_t ADVERT_REFRESH_MS = 60000;   // started again now and then, in case the stack dropped it
static const int QUERY_LISTEN_S = 15;              // FastCon asks up to 4 times within this
// After a pause Wi-Fi gets this long to connect, or the bridge restarts. Only once: a restarted bridge knows of no
// pause, so with an access point that stays down, wifi's own reboot_timeout sets the pace.
static const uint32_t WIFI_RETURN_S = 300;

void BridgeLinkSecondary::setup() {
  this->setup_core_(Role::SECONDARY);
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr) {
    // With the link up the primary decides what is asked; without it this bridge's own readback goes on.
    this->fastcon_->set_readback_elsewhere([this]() { return this->core_.linked(); }, nullptr);
    this->fastcon_->set_before_advert([this]() { this->stop_advert_(); });
    this->fastcon_->add_on_reply_check_callback(
        [this](uint16_t light, uint8_t kind, const std::vector<uint8_t> &data, bool strong) {
          Reply r;
          r.light = light;
          r.kind = kind;
          // The number of the key doesn't cross the link. Under another one than this bridge lists the lamp on, the
          // answer proves nothing about commands.
          r.strong = strong && !this->fastcon_->current_reply_other_key();
          const int rssi = this->fastcon_->current_reply_rssi();
          r.rssi = rssi < -128 || rssi > 127 ? 0 : rssi;
          r.len = data.size() < REPLY_DATA_MAX ? data.size() : REPLY_DATA_MAX;
          memcpy(r.data, data.data(), r.len);
          this->core_.reply_heard(r, millis());
        });
  }
#endif
}

void BridgeLinkSecondary::loop() {
  const uint32_t now = millis();
  this->wifi_loop_(now);  // first, and whatever Bluetooth does
  if (!ble_active_())
    return;
  this->status_loop_(now);
  this->service_loop_(now);
  this->core_.loop(now);
  this->advert_loop_(now);
  if (this->core_.linked() && elapsed(now, this->rssi_at_) >= RSSI_INTERVAL_MS) {
    this->rssi_at_ = now;
    esp_ble_gap_read_rssi(this->conns_[this->core_.link_slot()].bda);
  }
}

// ---- advertising ----------------------------------------------------------------------------------------------------

void BridgeLinkSecondary::stop_advert_() {
  if (!this->advertising_)
    return;
  this->advertising_ = false;
  esp_ble_gap_stop_advertising();
}

void BridgeLinkSecondary::advert_loop_(uint32_t now) {
  if (!this->advertiser_free_()) {
    this->was_free_ = false;  // FastCon is at it; its hook has ended the link's advert
    return;
  }
  if (!this->was_free_) {
    this->was_free_ = true;
    this->free_at_ = now;
  }
  if (elapsed(now, this->free_at_) < ADVERT_SETTLE_MS)
    return;
  if (this->clear_advert_ && elapsed(now, this->clear_at_) >= ADVERT_SETTLE_MS) {
    // Bluedroid starts the last advert again when a new connection fails at once. That can be a lamp frame that was
    // sent long ago, so whatever is on air now is ended.
    this->clear_advert_ = false;
    this->advertising_ = false;
    esp_ble_gap_stop_advertising();
  }
  const bool want =
      this->service_ == Service::READY && !this->core_.linked() && this->core_.free_slots() > 0 && !this->clear_advert_;
  if (!want) {
    this->stop_advert_();
    return;
  }
  if (this->advertising_ && elapsed(now, this->advert_at_) < ADVERT_REFRESH_MS)
    return;
  uint8_t data[3] = {2, ESP_BLE_AD_TYPE_FLAG, ESP_BLE_ADV_FLAG_BREDR_NOT_SPT};  // no name or service: the primary knows us
  esp_ble_adv_params_t params{};
  params.adv_int_min = 0xA0;  // 100..150 ms
  params.adv_int_max = 0xF0;
  params.adv_type = ADV_TYPE_IND;
  params.own_addr_type = BLE_ADDR_TYPE_PUBLIC;
  params.peer_addr_type = BLE_ADDR_TYPE_PUBLIC;
  params.channel_map = ADV_CHNL_ALL;
  params.adv_filter_policy = ADV_FILTER_ALLOW_SCAN_ANY_CON_ANY;
  this->advert_at_ = now;
  this->advertising_ = true;  // also when a call fails: tried again at the next refresh or after the next FastCon frame
  if (esp_ble_gap_config_adv_data_raw(data, sizeof(data)) != ESP_OK || esp_ble_gap_start_advertising(&params) != ESP_OK)
    ESP_LOGW(TAG, "The link's advert did not start");
}

void BridgeLinkSecondary::on_link(bool up, const char *reason) {
  if (up)
    this->stop_advert_();
  BridgeLink::on_link(up, reason);
}

// ---- GATT server ----------------------------------------------------------------------------------------------------

void BridgeLinkSecondary::service_failed_(const char *step) {
  ESP_LOGE(TAG, "GATT service: %s failed; next try in %" PRIu32 " s", step, SERVICE_RETRY_MS / 1000);
  if (this->gatts_if_ != ESP_GATT_IF_NONE)
    esp_ble_gatts_app_unregister(this->gatts_if_);
  this->gatts_if_ = ESP_GATT_IF_NONE;
  this->rx_ = this->tx_ = this->handle_ = 0;
  this->service_ = Service::OFF;
  this->service_at_ = millis();
}

void BridgeLinkSecondary::service_loop_(uint32_t now) {
  if (this->service_ == Service::STARTING && elapsed(now, this->service_at_) >= SERVICE_MAX_MS)
    return this->service_failed_("start");
  if (this->service_ != Service::OFF || (this->service_tried_ && elapsed(now, this->service_at_) < SERVICE_RETRY_MS))
    return;
  this->service_tried_ = true;
  this->service_ = Service::STARTING;
  this->service_at_ = now;
  esp_ble_gatt_set_local_mtu(23);  // the link needs no more, and a stranger gets no larger buffers
  if (esp_ble_gatts_app_register(APP_ID) != ESP_OK)
    this->service_failed_("registration");
}

static esp_bt_uuid_t uuid128(const uint8_t *value) {
  esp_bt_uuid_t u;
  u.len = ESP_UUID_LEN_128;
  memcpy(u.uuid.uuid128, value, 16);
  return u;
}

int BridgeLinkSecondary::slot_of_(uint16_t conn_id) const {
  for (int i = 0; i < LinkCore::SLOTS; i++)
    if (this->conns_[i].used && this->conns_[i].conn_id == conn_id)
      return i;
  return -1;
}

void BridgeLinkSecondary::gatts_event_handler(esp_gatts_cb_event_t event, esp_gatt_if_t gatts_if,
                                         esp_ble_gatts_cb_param_t *param) {
  const uint32_t now = millis();
  if (event == ESP_GATTS_REG_EVT) {
    if (param->reg.app_id != APP_ID || this->service_ != Service::STARTING)
      return;
    if (param->reg.status != ESP_GATT_OK)
      return this->service_failed_("registration");
    this->gatts_if_ = gatts_if;
    esp_gatt_srvc_id_t id{};
    id.is_primary = true;
    id.id.uuid = uuid128(UUID_SERVICE);
    if (esp_ble_gatts_create_service(gatts_if, &id, 6) != ESP_OK)  // service, 2 x (declaration + value), CCCD
      this->service_failed_("creation");
    return;
  }
  if (this->gatts_if_ == ESP_GATT_IF_NONE || gatts_if != this->gatts_if_)
    return;
  // RX is answered by this code, not by the stack. For an attribute the stack answers, it also stores every "prepare
  // write" (a long write in parts) until the peer executes it, and some ESP-IDF versions (5.5.1) block the whole
  // Bluetooth task when that store is full: a stranger could stop the bridge that way. The CCCD can stay with the
  // stack, which refuses prepared writes to a CCCD.
  esp_attr_control_t by_stack{}, by_app{};
  by_stack.auto_rsp = ESP_GATT_AUTO_RSP;
  by_app.auto_rsp = ESP_GATT_RSP_BY_APP;
  switch (event) {
    case ESP_GATTS_CREATE_EVT: {
      this->handle_ = param->create.service_handle;
      esp_bt_uuid_t uuid = uuid128(UUID_RX);
      if (param->create.status != ESP_GATT_OK || esp_ble_gatts_start_service(this->handle_) != ESP_OK ||
          esp_ble_gatts_add_char(this->handle_, &uuid, ESP_GATT_PERM_WRITE, ESP_GATT_CHAR_PROP_BIT_WRITE_NR, nullptr,
                                 &by_app) != ESP_OK)
        this->service_failed_("creation");
      return;
    }
    case ESP_GATTS_ADD_CHAR_EVT: {
      if (this->service_ != Service::STARTING)
        return;
      if (param->add_char.status != ESP_GATT_OK)
        return this->service_failed_("characteristic");
      esp_err_t err;
      if (this->rx_ == 0) {
        this->rx_ = param->add_char.attr_handle;
        esp_bt_uuid_t uuid = uuid128(UUID_TX);
        err = esp_ble_gatts_add_char(this->handle_, &uuid, 0, ESP_GATT_CHAR_PROP_BIT_NOTIFY, nullptr, nullptr);
      } else {
        this->tx_ = param->add_char.attr_handle;
        static uint8_t cccd_value[2] = {0, 0};
        esp_attr_value_t value{};
        value.attr_max_len = value.attr_len = 2;
        value.attr_value = cccd_value;
        esp_bt_uuid_t uuid{};
        uuid.len = ESP_UUID_LEN_16;
        uuid.uuid.uuid16 = UUID_CCCD;
        err = esp_ble_gatts_add_char_descr(this->handle_, &uuid, ESP_GATT_PERM_READ | ESP_GATT_PERM_WRITE, &value,
                                           &by_stack);
      }
      if (err != ESP_OK)
        this->service_failed_("characteristic");
      return;
    }
    case ESP_GATTS_ADD_CHAR_DESCR_EVT:
      if (this->service_ != Service::STARTING)
        return;
      if (param->add_char_descr.status != ESP_GATT_OK)
        return this->service_failed_("descriptor");
      this->service_ = Service::READY;
      ESP_LOGI(TAG, "Ready for the primary");
      return;
    case ESP_GATTS_CONNECT_EVT: {
      if (param->connect.link_role == 0)
        return;  // a connection this bridge made itself (a MELK lamp)
      // The stack uses this number again, or the same peer is back (Bluedroid keeps one connection per address and
      // reports another only after the first has ended): the old connection is gone, even if nobody said so. Its slot
      // must not linger: disconnect() goes by address and would end the new one.
      for (int i = 0; i < LinkCore::SLOTS; i++) {
        if (this->conns_[i].used && (this->conns_[i].conn_id == param->connect.conn_id ||
                                     memcmp(this->conns_[i].bda, param->connect.remote_bda, 6) == 0)) {
          this->conns_[i].used = false;
          this->core_.on_disconnected(i);
        }
      }
      this->advertising_ = false;  // the controller ends a connectable advert when it connects
      for (int i = 0; i < LinkCore::SLOTS; i++) {
        if (this->conns_[i].used)
          continue;
        this->conns_[i].used = true;
        this->conns_[i].conn_id = param->connect.conn_id;
        memcpy(this->conns_[i].bda, param->connect.remote_bda, 6);
        this->core_.on_connected(i, now);
        if (this->core_.linked())
          this->disconnect(i);  // it slipped in while the primary authenticated
        return;
      }
      esp_ble_gap_disconnect(param->connect.remote_bda);
      return;
    }
    case ESP_GATTS_DISCONNECT_EVT: {
      this->clear_advert_ = true;
      this->clear_at_ = now;
      const int slot = this->slot_of_(param->disconnect.conn_id);
      // Not ours any more, or a late event for a connection whose number another peer has now.
      if (slot < 0 || memcmp(param->disconnect.remote_bda, this->conns_[slot].bda, 6) != 0)
        return;
      this->conns_[slot].used = false;
      this->core_.on_disconnected(slot);
      return;
    }
    case ESP_GATTS_WRITE_EVT: {
      const int slot = this->slot_of_(param->write.conn_id);
      if (slot < 0)
        esp_ble_gap_disconnect(param->write.bda);  // without a slot (refused or forgotten) it has no business here
      else if (param->write.is_prep || param->write.need_rsp)
        // The primary only writes without response. Unanswered, the peer can have no second request pending meanwhile.
        this->disconnect(slot);
      else if (param->write.handle == this->rx_)
        this->core_.on_chunk(slot, param->write.value, param->write.len, now);
      return;
    }
    case ESP_GATTS_CONF_EVT: {
      const int slot = this->slot_of_(param->conf.conn_id);
      if (slot >= 0 && param->conf.handle == this->tx_)
        this->core_.on_chunk_sent(slot, param->conf.status == ESP_GATT_OK || param->conf.status == ESP_GATT_CONGESTED,
                                  now);
      return;
    }
    default:
      return;
  }
}

void BridgeLinkSecondary::gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) {
  if (event != ESP_GAP_BLE_READ_RSSI_COMPLETE_EVT || !this->core_.linked())
    return;
  if (memcmp(param->read_rssi_cmpl.remote_addr, this->conns_[this->core_.link_slot()].bda, 6) == 0)
    this->rssi_read_(param->read_rssi_cmpl.status, param->read_rssi_cmpl.rssi);
}

void BridgeLinkSecondary::ble_before_disabled_event_handler() {
  this->gatts_if_ = ESP_GATT_IF_NONE;
  this->service_ = Service::OFF;
  this->service_tried_ = false;
  this->rx_ = this->tx_ = this->handle_ = 0;
  this->advertising_ = this->clear_advert_ = false;
  for (int i = 0; i < LinkCore::SLOTS; i++) {
    this->conns_[i].used = false;
    this->core_.on_disconnected(i);
  }
}

bool BridgeLinkSecondary::send_chunk(uint8_t slot, const uint8_t *data, size_t len) {
  return this->conns_[slot].used &&
         esp_ble_gatts_send_indicate(this->gatts_if_, this->conns_[slot].conn_id, this->tx_, len,
                                     const_cast<uint8_t *>(data), false) == ESP_OK;
}

void BridgeLinkSecondary::disconnect(uint8_t slot) {
  if (this->conns_[slot].used)
    esp_ble_gap_disconnect(this->conns_[slot].bda);
}

void BridgeLinkSecondary::forget(uint8_t slot) {
  ESP_LOGW(TAG, "The stack never reported the end of a connection; its slot is free again");
  this->conns_[slot].used = false;
}

// ---- requests from the primary --------------------------------------------------------------------------------------

uint8_t BridgeLinkSecondary::do_query(const Query &q) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr && !this->fastcon_->has_key())
    return REASON_NO_KEY;
  if (this->fastcon_ != nullptr && this->fastcon_->asking_held())
    return REASON_BUSY;
  if (this->fastcon_ != nullptr)
    return this->fastcon_->query_and_listen(std::vector<int32_t>(q.lights, q.lights + q.count), QUERY_LISTEN_S)
               ? REASON_NONE
               : REASON_BUSY;
#endif
  return REASON_NO_FASTCON;
}

uint8_t BridgeLinkSecondary::do_lamp_set(const LampSet &l) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr) {
    if (!this->fastcon_->has_key())
      return REASON_NO_KEY;
    this->fastcon_->lamp_set({l.light}, l.on, l.brightness, l.red, l.green, l.blue, l.warm, l.cold);
    return REASON_NONE;
  }
#endif
  return REASON_NO_FASTCON;
}

void BridgeLinkSecondary::do_cancel(const Cancel &c) {
#ifdef USE_BRIDGE_LINK_FASTCON
  if (this->fastcon_ != nullptr)
    this->fastcon_->cancel_lights(std::vector<uint8_t>(c.lights, c.lights + c.count));
#endif
}

bool BridgeLinkSecondary::lamp_aired(uint8_t light, uint32_t since) {
#ifdef USE_BRIDGE_LINK_FASTCON
  return this->fastcon_ != nullptr && this->fastcon_->light_aired_since(light, since);
#else
  return false;
#endif
}

// ---- Wi-Fi pause ----------------------------------------------------------------------------------------------------

void BridgeLinkSecondary::wifi_pause(int seconds) {
#ifdef USE_WIFI
  if (seconds < 30 || seconds > 300) {
    ESP_LOGW(TAG, "Wi-Fi pause refused: 30 to 300 seconds");
    return;
  }
  if (this->wifi_pause_ != WifiPause::NONE || wifi::global_wifi_component == nullptr || wifi::global_wifi_component->is_disabled()) {
    ESP_LOGW(TAG, "Wi-Fi pause refused: Wi-Fi is off or just coming back");
    return;
  }
  if (this->wifi_timer_ == nullptr) {
    esp_timer_create_args_t args{};
    args.callback = [](void *) { esp_restart(); };
    args.name = "link_wifi";
    if (esp_timer_create(&args, &this->wifi_timer_) != ESP_OK)
      this->wifi_timer_ = nullptr;
  }
  // One timer for the pause and for the time Wi-Fi may take to come back; only a real connection stops it.
  if (this->wifi_timer_ == nullptr ||
      esp_timer_start_once(this->wifi_timer_, (uint64_t) (seconds + WIFI_RETURN_S) * 1000000ULL) != ESP_OK) {
    ESP_LOGW(TAG, "Wi-Fi pause refused: no backup timer");
    return;
  }
  ESP_LOGW(TAG, "Wi-Fi off for %d s", seconds);
  this->wifi_pause_ = WifiPause::OFF;
  this->wifi_at_ = millis();
  this->wifi_ms_ = seconds * 1000;
  wifi::global_wifi_component->disable();
#endif
}

void BridgeLinkSecondary::wifi_loop_(uint32_t now) {
#ifdef USE_WIFI
  if (this->wifi_pause_ == WifiPause::OFF && elapsed(now, this->wifi_at_) >= this->wifi_ms_) {
    this->wifi_pause_ = WifiPause::RETURNING;
    wifi::global_wifi_component->enable();
    ESP_LOGW(TAG, "Wi-Fi on again; restarting in %" PRIu32 " s unless it connects", WIFI_RETURN_S);
  } else if (this->wifi_pause_ == WifiPause::RETURNING && wifi::global_wifi_component->is_connected()) {
    this->wifi_pause_ = WifiPause::NONE;
    esp_timer_stop(this->wifi_timer_);
    ESP_LOGI(TAG, "Wi-Fi connected after the pause");
  }
#endif
}

void BridgeLinkSecondary::dump_config() { this->dump_common_("secondary (the primary connects to it)"); }

}  // namespace bridge_link
}  // namespace esphome
#endif
