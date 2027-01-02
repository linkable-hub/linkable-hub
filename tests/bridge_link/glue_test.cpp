// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The primary and secondary classes (bridge_link_primary.cpp, bridge_link_secondary.cpp) with the real FastCon
// controller, joined by a fake Bluetooth stack: one advertiser per bridge, a GATT client on the primary and a GATT
// server on the secondary. Checks above all that FastCon's adverts and their times are the same with and without the
// link.
#include <algorithm>
#include <cmath>
#include <functional>
#include <deque>
#include <string>
#include <vector>
#define protected public
#define private public
#include <fastcon_controller.h>
#include <fastcon_light.h>
#include "esphome/components/light/light_state.h"
#include "bridge_link_primary.h"
#include "bridge_link_secondary.h"
#undef private
#undef protected
#include "check.h"
#include "esphome/components/api/api_server.h"
#include "esphome/components/esp32_ble/ble.h"
#include "esphome/components/wifi/wifi_component.h"
#include "esphome/core/application.h"
#include "esphome/core/log.h"
#include "host_crypto.h"

using namespace esphome;
using namespace esphome::bridge_link;
using Bytes = std::vector<uint8_t>;

int g_failed = 0, g_checks = 0;
FakeTimer g_timer{};
static int g_restarts = 0;
void esp_restart() { g_restarts++; }
static HostCrypto g_host;
namespace esphome {
uint32_t g_now = 1000;
Application App;
bool random_bytes(uint8_t *d, size_t n) { return g_host.random(d, n); }
namespace esp32_ble {
static ESP32BLE ble;
ESP32BLE *global_ble = &ble;
}  // namespace esp32_ble
namespace wifi {
static WiFiComponent wf;
WiFiComponent *global_wifi_component = &wf;
}  // namespace wifi
namespace api {
static APIServer as;
APIServer *global_api_server = &as;
}  // namespace api
// The device's crypto class, on OpenSSL (bridge_link_crypto.cpp itself needs mbedTLS).
namespace bridge_link {
bool MbedCrypto::random(uint8_t *o, size_t n) { return g_host.random(o, n); }
bool MbedCrypto::hmac_sha256(const uint8_t *k, size_t kn, const uint8_t *d, size_t n, uint8_t o[32]) {
  return g_host.hmac_sha256(k, kn, d, n, o);
}
bool MbedCrypto::seal(const uint8_t k[32], const uint8_t n[12], const uint8_t *a, size_t an, const uint8_t *i, size_t l,
                      uint8_t *o, uint8_t t[16]) {
  return g_host.seal(k, n, a, an, i, l, o, t);
}
bool MbedCrypto::open(const uint8_t k[32], const uint8_t n[12], const uint8_t *a, size_t an, const uint8_t *i, size_t l,
                      const uint8_t t[16], uint8_t *o) {
  return g_host.open(k, n, a, an, i, l, t, o);
}
}  // namespace bridge_link
}  // namespace esphome

// ---- the fake stack -------------------------------------------------------------------------------------------------
static const uint8_t SECONDARY_ADDR[6] = {2, 0, 0, 0, 0, 1}, PRIMARY_ADDR[6] = {2, 0, 0, 0, 0, 2}, STRANGER[6] = {2, 0, 0, 0, 0, 9},
                     STRANGER2[6] = {2, 0, 0, 0, 0, 10}, STRANGER3[6] = {2, 0, 0, 0, 0, 11};
static const uint16_t H_RX = 42, H_TX = 44, H_CCCD = 45, SVC = 40;

struct Advert {
  uint32_t at;
  int type, interval_min, interval_max;
  Bytes data;
  uint32_t end;
  bool operator==(const Advert &o) const {
    return at == o.at && type == o.type && interval_min == o.interval_min && interval_max == o.interval_max &&
           data == o.data && end == o.end;
  }
};
struct Stack {
  int cur{0};  // the bridge whose code runs: 0 primary, 1 secondary
  BridgeLinkPrimary *primary{nullptr};
  BridgeLinkSecondary *secondary{nullptr};
  std::deque<std::function<void()>> events;
  // advertisers
  Bytes adv_data[2];
  bool adv_on[2]{};
  std::vector<Advert> adverts[2];
  int mixed{0};     // advert data changed while a connectable advert was on air
  int refused{0};   // started while another one was on air
  // client
  bool registered{false}, opening{false}, connected{false}, reachable{true}, service{true}, open_ok{true};
  int opens{0}, unregisters{0}, cache_refreshes{0};
  uint32_t opened_at{0};
  // server
  bool confirm{true};
  std::vector<std::string> disconnected;
  bool lose_disconnects{false};  // the secondary never hears that a connection ended
  int mtu{0};
  bool rx_by_app{false}, cccd_by_app{false};  // who answers writes to them: this code or the stack
  uint16_t primary_conn{0};  // the secondary's number for the primary's connection

  bool hold_search{false}, search_held{false};
  bool hold_notify{false}, hold_cccd{false};  // these answers never come
  uint16_t prefer_min{0}, prefer_max{0};  // connection interval asked for before the connection (in 1.25 ms)
  // A connection that comes about late_ms after the primary gave the attempt up: the cancel does not reach it, it
  // belongs to nobody, and every new attempt fails at once while it lasts. The stack can close it only after it has
  // asked the peer for its features, late_features_ms later.
  int late_ms{-1};
  uint32_t late_features_ms{0}, orphan_at{0};
  bool late{false}, orphan{false};
  int instant_failures{0}, orphans{0}, cleanups{0};
  uint32_t slow_open_ms{0};  // a slow main loop: this late it hears of an attempt that failed at once
  bool open_fails_at_once{false};
  void end_orphan() {
    orphan = false;
    secondary_disconnect(primary_conn, PRIMARY_ADDR);
  }
  bool primary_refuses{false};  // the primary's radio takes no advert
  // Fault injection: the fail_at-th call into the Bluetooth stack does nothing and returns an error.
  int calls{0}, fail_at{0};
  const char *failed{nullptr};
  bool fail(const char *what) {
    if (++calls != fail_at)
      return false;
    failed = what;
    return true;
  }
  void post(std::function<void()> f) { events.push_back(std::move(f)); }
  void end_advert(int d) {
    if (adv_on[d])
      adverts[d].back().end = g_now;
    adv_on[d] = false;
  }
  void gattc(esp_gattc_cb_event_t e, std::function<void(esp_ble_gattc_cb_param_t &)> fill, Bytes value = {}) {
    post([=, this]() mutable {
      esp_ble_gattc_cb_param_t p{};
      fill(p);
      if (e == ESP_GATTC_NOTIFY_EVT)
        p.notify.value = value.data();
      cur = 0;
      if (primary != nullptr)
        primary->gattc_event_handler(e, 5, &p);
    });
  }
  void gatts(esp_gatts_cb_event_t e, std::function<void(esp_ble_gatts_cb_param_t &)> fill, Bytes value = {}) {
    post([=, this]() mutable {
      esp_ble_gatts_cb_param_t p{};
      fill(p);
      if (e == ESP_GATTS_WRITE_EVT)
        p.write.value = value.data();
      cur = 1;
      if (secondary != nullptr)
        secondary->gatts_event_handler(e, 7, &p);
    });
  }
  void secondary_connect(uint16_t conn, const uint8_t *addr) {
    end_advert(1);
    const Bytes a(addr, addr + 6);
    gatts(ESP_GATTS_CONNECT_EVT, [=](auto &p) {
      p.connect.conn_id = conn;
      p.connect.link_role = 1;
      memcpy(p.connect.remote_bda, a.data(), 6);
    });
  }
  void secondary_disconnect(uint16_t conn, const uint8_t *addr) {
    if (lose_disconnects)
      return;
    const Bytes a(addr, addr + 6);
    gatts(ESP_GATTS_DISCONNECT_EVT, [=](auto &p) {
      p.disconnect.conn_id = conn;
      memcpy(p.disconnect.remote_bda, a.data(), 6);
    });
  }
  void drop_link() {
    if (!connected)
      return;
    connected = false;
    gattc(ESP_GATTC_DISCONNECT_EVT, [](auto &p) {
      p.disconnect.conn_id = 0;
      memcpy(p.disconnect.remote_bda, SECONDARY_ADDR, 6);
    });
    secondary_disconnect(primary_conn, PRIMARY_ADDR);
  }
  void step() {
    if (late && (int32_t) (g_now - orphan_at) >= 0) {
      if (adv_on[1] && adverts[1].back().type == ADV_TYPE_IND) {
        late = false;
        orphan = true;
        orphan_at = g_now;
        orphans++;
        secondary_connect(primary_conn, PRIMARY_ADDR);
      }
    }
    // The primary's request meets the secondary's connectable advert.
    if (opening && reachable && adv_on[1] && adverts[1].back().type == ADV_TYPE_IND) {
      opening = false;
      if (open_ok) {
        connected = true;
        secondary_connect(primary_conn, PRIMARY_ADDR);
      }
      gattc(ESP_GATTC_OPEN_EVT, [ok = open_ok](auto &p) {
        p.open.status = ok ? ESP_GATT_OK : ESP_GATT_ERROR;
        memcpy(p.open.remote_bda, SECONDARY_ADDR, 6);
      });
    }
    while (!events.empty()) {
      auto f = events.front();
      events.pop_front();
      f();
    }
  }
};
static Stack *S;

esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) {
  if (S->fail(__func__))
    return ESP_FAIL;
  if (S->adv_on[S->cur] && S->adverts[S->cur].back().type == ADV_TYPE_IND)
    S->mixed++;
  S->adv_data[S->cur].assign(d, d + n);
  return 0;
}
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *p) {
  if (S->fail(__func__))
    return ESP_FAIL;
  const int d = S->cur;
  if (d == 0 && S->primary_refuses)
    return ESP_FAIL;
  if (S->adv_on[d] && S->adverts[d].back().type != p->adv_type)
    S->refused++;
  S->end_advert(d);
  S->adv_on[d] = true;
  S->adverts[d].push_back({g_now, p->adv_type, p->adv_int_min, p->adv_int_max, S->adv_data[d], 0});
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->end_advert(S->cur);
  return 0;
}
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return S->fail(__func__) ? ESP_FAIL : 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return S->fail(__func__) ? ESP_FAIL : 0; }
esp_err_t esp_ble_gap_stop_scanning() { return S->fail(__func__) ? ESP_FAIL : 0; }
esp_err_t esp_ble_gap_set_prefer_conn_params(esp_bd_addr_t, uint16_t min, uint16_t max, uint16_t, uint16_t) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->prefer_min = min;
  S->prefer_max = max;
  return 0;
}
esp_err_t esp_ble_gap_read_rssi(esp_bd_addr_t a) {
  if (S->fail(__func__))
    return ESP_FAIL;
  esp_ble_gap_cb_param_t p{};
  p.read_rssi_cmpl.rssi = -66;
  memcpy(p.read_rssi_cmpl.remote_addr, a, 6);
  const int d = S->cur;
  S->post([=]() mutable {
    if (d == 0)
      S->primary->gap_event_handler(ESP_GAP_BLE_READ_RSSI_COMPLETE_EVT, &p);
    else
      S->secondary->gap_event_handler(ESP_GAP_BLE_READ_RSSI_COMPLETE_EVT, &p);
  });
  return 0;
}
esp_err_t esp_ble_gap_disconnect(esp_bd_addr_t a) {
  if (S->fail(__func__))
    return ESP_FAIL;
  if (S->cur == 0) {
    // The primary only ever names the secondary, and never while it connects or is connected.
    CHECK(memcmp(a, SECONDARY_ADDR, 6) == 0 && !S->opening && !S->connected);
    S->cleanups++;
    if (S->orphan && g_now - S->orphan_at >= S->late_features_ms)
      S->end_orphan();
  } else if (memcmp(a, PRIMARY_ADDR, 6) == 0) {
    S->disconnected.push_back("primary");
    if (S->orphan)
      S->end_orphan();
    S->drop_link();
  } else {
    S->disconnected.push_back("stranger");
    S->secondary_disconnect(3, a);
  }
  return 0;
}
esp_err_t esp_ble_gattc_app_register(uint16_t id) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->registered = true;
  S->gattc(ESP_GATTC_REG_EVT, [=](auto &p) { p.reg.app_id = id; });
  return 0;
}
esp_err_t esp_ble_gattc_app_unregister(esp_gatt_if_t) {
  if (S->fail(__func__))
    return ESP_FAIL;
  if (S->opening && S->late_ms >= 0) {
    S->late = true;
    S->orphan_at = g_now + S->late_ms;
    S->late_ms = -1;  // once
  }
  S->registered = S->opening = false;
  S->unregisters++;
  S->drop_link();
  S->gattc(ESP_GATTC_UNREG_EVT, [](auto &) {});
  return 0;
}
esp_err_t esp_ble_gattc_open(esp_gatt_if_t, esp_bd_addr_t a, int, bool) {
  if (S->fail(__func__))
    return ESP_FAIL;
  CHECK(memcmp(a, SECONDARY_ADDR, 6) == 0 && S->registered && !S->opening);
  S->late = false;
  S->opens++;
  S->opened_at = g_now;
  if (S->orphan || S->open_fails_at_once) {
    S->instant_failures++;
    S->gattc(ESP_GATTC_OPEN_EVT, [slow = S->slow_open_ms](auto &p) {
      g_now += slow;
      p.open.status = (esp_gatt_status_t) 0x85;
      memcpy(p.open.remote_bda, SECONDARY_ADDR, 6);
    });
    return 0;
  }
  S->opening = true;
  return 0;
}
esp_err_t esp_ble_gattc_close(esp_gatt_if_t, uint16_t) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->drop_link();
  return 0;
}
esp_err_t esp_ble_gattc_search_service(esp_gatt_if_t, uint16_t, esp_bt_uuid_t *f) {
  if (S->fail(__func__))
    return ESP_FAIL;
  CHECK(f->len == 16 && memcmp(f->uuid.uuid128, UUID_SERVICE, 16) == 0);
  if (S->service)
    S->gattc(ESP_GATTC_SEARCH_RES_EVT, [](auto &p) {
      p.search_res.start_handle = SVC;
      p.search_res.end_handle = H_CCCD;
    });
  if (S->hold_search)
    S->search_held = true;  // slow: the test sends the event
  else
    S->gattc(ESP_GATTC_SEARCH_CMPL_EVT, [](auto &) {});
  return 0;
}
esp_gatt_status_t esp_ble_gattc_get_char_by_uuid(esp_gatt_if_t, uint16_t, uint16_t, uint16_t, esp_bt_uuid_t u,
                                                 esp_gattc_char_elem_t *r, uint16_t *n) {
  if (S->fail(__func__))
    return ESP_GATT_ERROR;
  r->char_handle = memcmp(u.uuid.uuid128, UUID_RX, 16) == 0 ? H_RX : H_TX;
  *n = 1;
  return ESP_GATT_OK;
}
esp_gatt_status_t esp_ble_gattc_get_descr_by_char_handle(esp_gatt_if_t, uint16_t, uint16_t h, esp_bt_uuid_t,
                                                         esp_gattc_descr_elem_t *r, uint16_t *n) {
  if (S->fail(__func__))
    return ESP_GATT_ERROR;
  CHECK(h == H_TX);
  r->handle = H_CCCD;
  *n = 1;
  return ESP_GATT_OK;
}
esp_err_t esp_ble_gattc_register_for_notify(esp_gatt_if_t, esp_bd_addr_t, uint16_t h) {
  if (S->fail(__func__))
    return ESP_FAIL;
  if (S->hold_notify)
    return 0;
  S->gattc(ESP_GATTC_REG_FOR_NOTIFY_EVT, [=](auto &p) { p.reg_for_notify.handle = h; });
  return 0;
}
esp_err_t esp_ble_gattc_write_char_descr(esp_gatt_if_t, uint16_t, uint16_t h, uint16_t, uint8_t *, int, int) {
  if (S->fail(__func__))
    return ESP_FAIL;
  if (S->hold_cccd)
    return 0;
  S->gattc(ESP_GATTC_WRITE_DESCR_EVT, [=](auto &p) { p.write.handle = h; });
  return 0;
}
esp_err_t esp_ble_gattc_write_char(esp_gatt_if_t, uint16_t, uint16_t h, uint16_t n, uint8_t *v, int, int) {
  if (S->fail(__func__))
    return ESP_FAIL;
  CHECK(h == H_RX && n <= 20);
  if (S->connected)
    S->gatts(ESP_GATTS_WRITE_EVT, [=, c = S->primary_conn](auto &p) { p.write.conn_id = c, p.write.handle = h, p.write.len = n; },
             Bytes(v, v + n));
  S->gattc(ESP_GATTC_WRITE_CHAR_EVT, [=](auto &p) { p.write.handle = h; });
  return 0;
}
esp_err_t esp_ble_gattc_cache_refresh(esp_bd_addr_t) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->cache_refreshes++;
  return 0;
}
esp_err_t esp_ble_gatt_set_local_mtu(uint16_t mtu) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->mtu = mtu;
  return 0;
}
esp_err_t esp_ble_gatts_app_register(uint16_t id) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->gatts(ESP_GATTS_REG_EVT, [=](auto &p) { p.reg.app_id = id; });
  return 0;
}
esp_err_t esp_ble_gatts_app_unregister(esp_gatt_if_t) { return S->fail(__func__) ? ESP_FAIL : 0; }
esp_err_t esp_ble_gatts_create_service(esp_gatt_if_t, esp_gatt_srvc_id_t *id, uint16_t n) {
  if (S->fail(__func__))
    return ESP_FAIL;
  CHECK(memcmp(id->id.uuid.uuid.uuid128, UUID_SERVICE, 16) == 0 && n == 6);
  S->gatts(ESP_GATTS_CREATE_EVT, [](auto &p) { p.create.service_handle = SVC; });
  return 0;
}
esp_err_t esp_ble_gatts_start_service(uint16_t) { return S->fail(__func__) ? ESP_FAIL : 0; }
esp_err_t esp_ble_gatts_add_char(uint16_t s, esp_bt_uuid_t *u, int, int, esp_attr_value_t *, esp_attr_control_t *c) {
  if (S->fail(__func__))
    return ESP_FAIL;
  const bool rx = memcmp(u->uuid.uuid128, UUID_RX, 16) == 0;
  CHECK(s == SVC);
  if (rx)
    S->rx_by_app = c != nullptr && c->auto_rsp == ESP_GATT_RSP_BY_APP;
  S->gatts(ESP_GATTS_ADD_CHAR_EVT, [=](auto &p) { p.add_char.attr_handle = rx ? H_RX : H_TX; });
  return 0;
}
esp_err_t esp_ble_gatts_add_char_descr(uint16_t, esp_bt_uuid_t *, int, esp_attr_value_t *, esp_attr_control_t *c) {
  if (S->fail(__func__))
    return ESP_FAIL;
  S->cccd_by_app = c != nullptr && c->auto_rsp == ESP_GATT_RSP_BY_APP;
  S->gatts(ESP_GATTS_ADD_CHAR_DESCR_EVT, [](auto &p) { p.add_char_descr.attr_handle = H_CCCD; });
  return 0;
}
esp_err_t esp_ble_gatts_send_indicate(esp_gatt_if_t, uint16_t conn, uint16_t h, uint16_t n, uint8_t *v, bool confirm) {
  if (S->fail(__func__))
    return ESP_FAIL;
  CHECK(h == H_TX && n <= 20 && !confirm);
  if (conn == S->primary_conn && S->connected)
    S->gattc(ESP_GATTC_NOTIFY_EVT, [=](auto &p) { p.notify.handle = h, p.notify.value_len = n; }, Bytes(v, v + n));
  S->gatts(ESP_GATTS_CONF_EVT, [=](auto &p) { p.conf.conn_id = conn, p.conf.handle = h; });
  return 0;
}

static fastcon::SendFrom g_send21 = fastcon::SendFrom::THIS;  // send_from of light 21 in the next Bridges

static int g_no_key = 0;  // which of the next Bridges have no mesh key: 1 primary, 2 secondary

// ---- two bridges ----------------------------------------------------------------------------------------------------
struct Bridges {
  Stack stack;
  fastcon::FastconController primary_fc, secondary_fc;
  BridgeLinkPrimary primary;
  BridgeLinkSecondary secondary;
  bool with_primary, with_secondary, melk_busy{false};
  std::vector<std::string> results;
  std::vector<LinkReply> replies;
  binary_sensor::BinarySensor primary_linked, secondary_linked, peer_wifi;
  sensor::Sensor rssi, heard;
  // readback: light entities 21 and 23 on the primary, with state_from_replies.
  fastcon::FastconLight light21{21}, light23{23};
  light::LightState state21, state23;
  text_sensor::TextSensor not_answering;
  explicit Bridges(bool with_primary = true, bool with_secondary = true, uint8_t secondary_key_change = 0, bool readback = false,
                   uint32_t poll = 0)
      : with_primary(with_primary), with_secondary(with_secondary) {
    S = &stack;
    *wifi::global_wifi_component = {};
    g_timer.running = false;
    g_restarts = 0;
    esp32_ble::global_ble->active = true;
    std::array<uint8_t, 32> key;
    for (int i = 0; i < 32; i++)
      key[i] = 100 + i;
    for (auto *f : {&primary_fc, &secondary_fc}) {
      if (!(g_no_key & (f == &primary_fc ? 1 : 2)))
        f->set_mesh_key({0x11, 0x22, 0x33, 0x44});
      f->setup();
    }
    if (with_primary) {
      stack.primary = &primary;
      primary.set_link_key(key);
      primary.set_secondary_address(0x020000000001ULL);
      primary.set_fastcon(&primary_fc);
      primary.set_client_busy([this]() { return this->melk_busy; });
      primary.set_linked_sensor(&primary_linked);
      primary.set_peer_wifi_sensor(&peer_wifi);
      primary.set_rssi_sensor(&rssi);
      primary.set_last_heard_sensor(&heard);
      if (readback) {
        for (auto [l, s] : {std::pair{&light21, &state21}, std::pair{&light23, &state23}}) {
          l->set_controller(&primary_fc);
          if (l == &light21)
            l->set_send_from(g_send21);
          l->set_state_from_replies(true);
          l->setup_state(s);
          l->setup();
          l->write_state(s);  // the state restored at boot: not sent
        }
        primary.set_readback(5000, poll);
        primary.set_not_answering_sensor(&not_answering);
      }
      primary.add_on_result_callback([this](const LinkResult &r) {
        results.push_back(r.command + ":" + std::to_string(r.light) + ":" + r.result);
      });
      primary.add_on_reply_callback([this](const LinkReply &r) { replies.push_back(r); });
      primary.setup();
    }
    if (with_secondary) {
      stack.secondary = &secondary;
      key[0] ^= secondary_key_change;
      secondary.set_link_key(key);
      secondary.set_fastcon(&secondary_fc);
      secondary.set_linked_sensor(&secondary_linked);
      secondary.setup();
    }
  }
  // For tests that compare the frames of two bridges: both count from 0 instead of a random number.
  void same_numbers() {
    for (auto *f : {&primary_fc, &secondary_fc})
      f->numbers_started_ = true, f->sequence_ = 0;
  }
  void tick() {
    g_now++;
    if (g_timer.running && (g_timer.us -= 1000) == 0) {
      g_timer.running = false;
      g_timer.callback(nullptr);
    }
    stack.cur = 0;
    primary_fc.loop();
    if (with_primary)
      primary.loop();
    stack.step();
    stack.cur = 1;
    secondary_fc.loop();
    if (with_secondary)
      secondary.loop();
    stack.step();
  }
  void run(uint32_t ms) {
    for (uint32_t i = 0; i < ms; i++)
      tick();
  }
  bool up() const { return primary.core().linked() && secondary.core().linked(); }
  std::vector<Advert> frames() const {  // FastCon's own adverts on the secondary
    std::vector<Advert> out;
    for (const auto &a : stack.adverts[1])
      if (a.type == ADV_TYPE_NONCONN_IND)
        out.push_back(a);
    return out;
  }
  int link_adverts() const { return (int) stack.adverts[1].size() - (int) frames().size(); }
};

static void test_link_comes_up() {
  Bridges b;
  b.run(3000);
  CHECK(b.up());
  CHECK(b.primary_linked.state == 1 && b.secondary_linked.state == 1 && b.peer_wifi.state == 1);
  CHECK(b.rssi.state == -66);
  CHECK(b.stack.mtu == 23);
  CHECK(b.stack.adv_on[1] == false);  // nothing advertised once linked
  const size_t n = b.stack.adverts[1].size();
  b.run(120000);
  CHECK(b.up() && b.stack.adverts[1].size() == n && b.stack.opens == 1);
  CHECK(b.primary.core().refused() == 0 && b.secondary.core().refused() == 0);
  b.primary.update();
  CHECK(b.heard.state <= 10);
  // Nothing that comes from the key is in the log: not the key, its base64 or a session's bytes (no hex dumps at all).
  for (const auto &l : g_log())
    CHECK(l.find("6465666768") == std::string::npos && l.find("ZGVmZ2hp") == std::string::npos);
}

static void test_link_advert_content() {
  Bridges b(false, true);
  b.run(200);
  CHECK(b.stack.adv_on[1] && b.stack.adverts[1].size() == 1);
  const Advert &a = b.stack.adverts[1][0];
  CHECK(a.type == ADV_TYPE_IND && a.data == Bytes({2, 1, 4}));  // flags only: no name, no service
  b.run(61000);
  CHECK(b.stack.adverts[1].size() == 2);  // refreshed after 60 s
}

// A script of lamp commands, queries and listens on the secondary's FastCon, with whatever the link does around it.
static void fastcon_script(Bridges &b) {
  b.same_numbers();
  b.run(700);
  b.secondary_fc.lamp_set({7}, true, 200, 255, 0, 0, 0, 0);
  b.run(5);
  b.secondary_fc.lamp_set({8, 9}, false, -1, -1, -1, -1, -1, -1);
  b.run(900);
  for (int i = 0; i < 12; i++) {
    b.secondary_fc.lamp_set({7}, true, 10 * i, 255, 0, 0, 0, 0);
    b.run(37 * (i % 4) + 11);
  }
  b.run(1500);
  b.secondary_fc.query_state({7}, 0);
  b.run(6000);
  b.secondary_fc.lamp_set({1}, true, 255, -1, -1, -1, -1, -1);
  b.run(200);
  b.secondary_fc.query_state({8}, 0);
  b.run(45000);
  b.secondary_fc.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  b.run(3000);
}

static void test_fastcon_frames_are_the_same() {
  const uint32_t start = 100000;
  std::vector<std::vector<Advert>> runs;
  int link_adverts[4];
  // No link at all; a secondary alone (advertises all the time); a secondary with a primary (connects); a primary with
  // another key (connects, fails and comes back).
  for (int mode = 0; mode < 4; mode++) {
    g_now = start;
    Bridges b(mode >= 2, mode >= 1, mode == 3 ? 1 : 0);
    fastcon_script(b);
    runs.push_back(b.frames());
    link_adverts[mode] = b.link_adverts();
    CHECK(b.stack.mixed == 0);    // no lamp frame ever went into the link's connectable advert
    CHECK(b.stack.refused == 0);  // and FastCon never had to push it off the air
    // The link's adverts never overlap a frame, and wait 50 ms after the last one.
    const auto &all = b.stack.adverts[1];
    for (size_t i = 1; i < all.size(); i++) {
      CHECK(all[i - 1].end != 0 && all[i - 1].end <= all[i].at);
      if (all[i].type == ADV_TYPE_IND && all[i - 1].type != ADV_TYPE_IND)
        CHECK(all[i].at - all[i - 1].end >= 50);
    }
    if (mode == 2)
      CHECK(b.up());
    if (mode == 3)
      CHECK(!b.up() && b.secondary.core().refused() > 0);
  }
  CHECK(runs[0].size() > 20);
  CHECK(runs[1] == runs[0]);  // bytes, parameters, start and end times
  CHECK(runs[2] == runs[0]);
  CHECK(runs[3] == runs[0]);
  CHECK(link_adverts[0] == 0 && link_adverts[1] > 5);
  printf("     %zu FastCon frames identical in 4 runs; link adverts around them: %d, %d, %d\n", runs[0].size(),
         link_adverts[1], link_adverts[2], link_adverts[3]);
}

static void test_lamp_set_over_the_link() {
  Bridges b;
  b.same_numbers();
  b.run(3000);
  b.primary.lamp_set(7, true, 300, 255, -5, 0, 0, 0);
  b.run(1000);
  CHECK((b.results == std::vector<std::string>{"lamp_set:7:accepted", "lamp_set:7:sent"}));
  const auto over_link = b.frames();
  CHECK(!over_link.empty());
  CHECK(b.stack.adverts[0].empty());  // the primary itself sent nothing to a lamp
  // The same bytes as the secondary's own action with the same arguments.
  Bridges c(false, false);
  c.same_numbers();
  c.secondary_fc.lamp_set({7}, true, 300, 255, -5, 0, 0, 0);
  c.run(1000);
  const auto local = c.frames();
  CHECK(local.size() == over_link.size());
  for (size_t i = 0; i < local.size() && i < over_link.size(); i++)
    CHECK(local[i].data == over_link[i].data);
  b.results.clear();
  S = &b.stack;
  b.primary.lamp_set(0, true, 1, 1, 1, 1, 1, 1);
  b.primary.lamp_set(256, true, 1, 1, 1, 1, 1, 1);
  CHECK((b.results == std::vector<std::string>{"lamp_set:0:refused", "lamp_set:256:refused"}));
}

#ifdef USE_LIGHT_SHOWS
// A light show on the primary: a lamp_set over the link takes the lamp out of it, and tells it what the lamp gets back.
static void test_lamp_set_tells_a_show() {
  struct Show : fastcon::ShowSource {
    std::vector<std::string> said;
    bool next_frame(uint32_t, std::vector<uint8_t> &) override { return false; }
    void frame_sent(uint32_t) override {}
    void lights_commanded(const std::vector<uint8_t> &ids) override {
      for (uint8_t id : ids) this->said.push_back("commanded " + std::to_string(id));
    }
    void light_data(uint8_t id, const std::vector<uint8_t> &data) override {
      std::string s = "data " + std::to_string(id) + ":";
      for (uint8_t x : data) s += " " + std::to_string(x);
      this->said.push_back(s);
    }
  } show;
  Bridges b;
  b.run(3000);
  b.primary_fc.set_show_source(&show);
  auto said = [&](int light, bool on, int bri, int r, int g, int bl) {
    show.said.clear();
    b.primary.lamp_set(light, on, bri, r, g, bl, -1, -1);
    return show.said;
  };
  using Said = std::vector<std::string>;
  CHECK((said(7, true, 300, 255, 20, 30) == Said{"commanded 7", "data 7: 255 30 255 20 0 0"}));
  CHECK((said(7, true, 0, -1, -1, -1) == Said{"commanded 7", "data 7: 129 30 255 20 0 0"}));  // the color stays
  CHECK((said(7, false, -1, -1, -1, -1) == Said{"commanded 7", "data 7: 0"}));
  CHECK(said(0, true, 1, 1, 1, 1).empty() && said(256, true, 1, 1, 1, 1).empty());  // refused
  b.run(2000);
  b.primary_fc.set_show_source(nullptr);
  b.primary.lamp_set(7, true, 100, -1, -1, -1, -1, -1);  // without a show: nobody to tell
  b.run(2000);
}
#endif

static void test_query_over_the_link() {
  Bridges b;
  b.run(3000);
  b.primary.query({7});
  b.run(500);
  CHECK(b.results == std::vector<std::string>{"query:0:accepted"});
  CHECK(!b.frames().empty() && b.secondary_fc.scan_busy_reason() != nullptr);  // sent and listening
  esp32_ble::BLEScanResult advert{};
  advert.rssi = -81;
  b.secondary_fc.cur_advert_ = &advert;
  b.secondary_fc.reply_check_callbacks_.call(7, 0, Bytes{1, 2, 3}, true);
  b.secondary_fc.reply_check_callbacks_.call(9, 0, Bytes{1, 2, 3}, true);  // nobody asked for 9
  b.secondary_fc.cur_advert_ = nullptr;
  b.run(300);
  CHECK(b.replies.size() == 1 && b.replies[0].light == 7 && b.replies[0].rssi == -81 && b.replies[0].strong &&
        b.replies[0].data_hex == "010203");
  b.run(20000);
  CHECK(b.secondary_fc.scan_busy_reason() == nullptr);  // the listen ended by itself
  // Refused while the secondary pairs.
  b.results.clear();
  b.secondary_fc.pairing_ = true;
  b.secondary_fc.listen_only_ = false;
  const size_t n = b.frames().size();
  b.primary.query({7});
  for (int i = 0; i < 300; i++) {  // the pairing itself does not run here
    g_now++;
    b.stack.cur = 0;
    b.primary.loop();
    b.stack.cur = 1;
    b.secondary.loop();
    b.stack.step();
  }
  CHECK(b.results == std::vector<std::string>{"query:0:refused"} && b.frames().size() == n);
  b.secondary_fc.pairing_ = false;
  b.results.clear();
  b.primary.query({});
  b.primary.query({0});
  b.primary.query({1, 2, 3, 4, 5, 6, 7, 8, 9});
  CHECK(b.results == std::vector<std::string>(3, "query:0:refused"));
}

static void test_melk_comes_first() {
  Bridges b;
  b.stack.reachable = false;
  b.melk_busy = true;
  b.run(5000);
  CHECK(b.stack.opens == 0);
  b.melk_busy = false;
  b.run(100);
  CHECK(b.stack.opens == 1 && b.stack.opening);
  b.melk_busy = true;  // a lamp command arrives in the middle of an attempt
  b.run(2);
  CHECK(!b.stack.opening && b.stack.unregisters == 1);  // the initiator is free at once
  b.run(20000);
  CHECK(b.stack.opens == 1);
  b.melk_busy = false;
  b.stack.reachable = true;
  b.run(6000);
  CHECK(b.up());
  b.melk_busy = true;  // a held link does not mind
  b.run(60000);
  CHECK(b.up());
}

static void test_attempts_and_backoff() {
  Bridges b(true, false);
  std::vector<uint32_t> starts;
  int seen = 0;
  const uint32_t t0 = g_now;
  while (g_now - t0 < 260000) {
    b.tick();
    if (b.stack.opens != seen) {
      seen = b.stack.opens;
      starts.push_back(g_now);
    }
    if (b.stack.opening)
      CHECK(g_now - b.stack.opened_at <= 6001);
  }
  CHECK(starts.size() >= 6);
  const uint32_t want[] = {11000, 16000, 26000, 26000, 26000};  // attempt of 6 s + 5, 10, then 20 s
  for (size_t i = 0; i + 1 < starts.size() && i < 5; i++)
    CHECK(starts[i + 1] - starts[i] >= want[i] && starts[i + 1] - starts[i] < want[i] + 50);
}

// A connection that came about and then failed (here: another key) is no matter of distance: up to 60 s.
static void test_backoff_after_a_refusal() {
  Bridges b(true, true, 1);
  std::vector<uint32_t> starts;
  for (int i = 0; i < 260000; i++) {
    b.tick();
    if (b.stack.opens != (int) starts.size())
      starts.push_back(g_now);
  }
  CHECK(starts.size() >= 6);
  if (starts.size() >= 6)
    CHECK(starts[5] - starts[4] >= 60000);
}

static void test_primary_waits_for_its_own_fastcon() {
  Bridges b(true, false);
  b.primary_fc.lamp_set({7}, true, 200, 255, 0, 0, 0, 0);
  while (b.stack.opens == 0 && g_now < 0x7fffffff) {
    b.tick();
    if (b.stack.opens)
      CHECK(b.primary_fc.advertiser_free());
  }
  // A listen starts during an attempt: the attempt goes away, and the next one waits for the end of the listen.
  CHECK(b.stack.opening);
  b.stack.cur = 0;
  b.primary_fc.listen(20);
  b.run(5);
  CHECK(!b.stack.opening);
  const int opens = b.stack.opens;
  b.run(15000);
  CHECK(b.stack.opens == opens);
  b.run(10000);
  CHECK(b.stack.opens == opens + 1);
}

static void test_reconnect() {
  Bridges b;
  b.run(40000);
  CHECK(b.up());
  b.stack.drop_link();
  b.run(5);
  CHECK(!b.primary.core().linked() && !b.secondary.core().linked() && b.primary_linked.state == 0 && b.peer_wifi.state == -1);
  b.run(4900);
  CHECK(!b.up());
  b.run(1000);
  CHECK(b.up());
  // Bluetooth is switched off and on again.
  b.primary.ble_before_disabled_event_handler();
  b.secondary.ble_before_disabled_event_handler();
  esp32_ble::global_ble->active = false;
  b.stack.connected = b.stack.opening = b.stack.registered = false;
  b.stack.events.clear();
  b.run(1000);
  CHECK(!b.up());
  esp32_ble::global_ble->active = true;
  b.run(12000);
  CHECK(b.up());
}

static void test_not_a_secondary() {
  Bridges b;
  b.stack.service = false;
  b.run(3000);
  CHECK(!b.up() && b.stack.cache_refreshes == 1 && b.stack.unregisters == 1 && !b.stack.connected);
  b.stack.service = true;
  b.run(6000);
  CHECK(b.up());
}

// Finding the link service took longer than 5 s between real bridges: the secondary must not hang up meanwhile.
static void test_slow_service_search() {
  Bridges b;
  b.stack.hold_search = true;
  for (int i = 0; i < 40000 && !b.stack.search_held; i++)
    b.run(1);
  CHECK(b.stack.search_held);
  b.run(28000);  // longer than 15 s on a weak connection
  CHECK(b.stack.connected && b.stack.disconnected.empty());
  b.stack.cur = 0;
  b.stack.gattc(ESP_GATTC_SEARCH_CMPL_EVT, [](auto &) {});
  b.run(3000);
  CHECK(b.up() && b.stack.opens == 1);
}

static std::vector<std::string> setup_lines() {
  std::vector<std::string> out;
  for (const auto &l : g_log())
    if (l.find("Link setup") != std::string::npos)
      out.push_back(l);
  return out;
}
static bool has(const std::string &s, const char *part) { return s.find(part) != std::string::npos; }

// Every attempt leaves one line that says how long each step took or where it stopped.
static void test_setup_is_logged_once_per_attempt() {
  {
    g_log().clear();
    Bridges b;
    b.stack.hold_search = true;
    for (int i = 0; i < 40000 && !b.stack.search_held; i++)
      b.run(1);
    b.run(7000);
    b.stack.cur = 0;
    b.stack.gattc(ESP_GATTC_SEARCH_CMPL_EVT, [](auto &) {});
    b.run(60000);
    CHECK(b.up());
    const auto l = setup_lines();
    CHECK(l.size() == 1 && l[0].rfind("I: Link setup done: open ", 0) == 0);
    CHECK(l.size() == 1 && has(l[0], ", search 700") && has(l[0], ", notify registration ") && has(l[0], ", CCCD write "));
    CHECK(l.size() == 1 && !has(l[0], "meanwhile"));
    b.stack.drop_link();  // the end of a link is no failed setup
    b.run(100);
    CHECK(setup_lines().size() == 1);
  }
  struct { int step; const char *want; } const cases[] = {
      {0, "I: Link setup stopped at open after 6000 ms: the secondary did not answer"},
      {1, "I: Link setup stopped at search after 30000 ms: its link service was not ready in time"},
      {2, "I: Link setup stopped at notify registration after "},
      {3, "I: Link setup stopped at CCCD write after "}};
  for (const auto &c : cases) {
    g_log().clear();
    Bridges b(true, c.step != 0);
    b.stack.hold_search = c.step == 1;
    b.stack.hold_notify = c.step == 2;
    b.stack.hold_cccd = c.step == 3;
    b.run(c.step == 0 ? 7000 : 31000);
    const auto l = setup_lines();
    CHECK(l.size() == 1 && l[0].rfind(c.want, 0) == 0);
    CHECK(l.size() == 1 && has(l[0], "; before that open ") == (c.step > 0));
    CHECK(l.size() == 1 && has(l[0], "CCCD write ") == (c.step == 3) && !has(l[0], "02:00"));
  }
  // A listen that runs into the setup is named: it shares the radio with it.
  g_log().clear();
  Bridges b;
  b.stack.hold_search = true;
  for (int i = 0; i < 40000 && !b.stack.search_held; i++)
    b.run(1);
  b.stack.cur = 0;
  b.primary_fc.listen(5);
  b.run(31000);
  CHECK(setup_lines().size() == 1 && has(setup_lines()[0], "scan"));
}

// A secondary with an older version hangs up after 16 s. The primary says so and tries again.
static void test_older_secondary_hangs_up() {
  g_log().clear();
  Bridges b;
  b.stack.hold_search = true;
  for (int i = 0; i < 40000 && !b.stack.search_held; i++)
    b.run(1);
  b.run(16000);
  b.stack.connected = false;
  b.stack.gattc(ESP_GATTC_DISCONNECT_EVT, [](auto &p) {
    p.disconnect.reason = 0x13;
    memcpy(p.disconnect.remote_bda, SECONDARY_ADDR, 6);
  });
  b.stack.secondary_disconnect(0, PRIMARY_ADDR);
  b.stack.hold_search = false;
  b.run(5);
  const auto l = setup_lines();
  CHECK(l.size() == 1 && has(l[0], "stopped at search after 1600") && has(l[0], ": disconnected, code 0x13"));
  CHECK(b.stack.cache_refreshes == 0);
  b.run(6000);
  CHECK(b.up() && b.stack.opens == 2);
}

// The connection comes about just as the primary gives the attempt up. It has no owner then, and until it is closed no
// other attempt can work (seen on real bridges: half a minute lost).
static void test_late_connection_is_closed() {
  struct { int late_ms; uint32_t features_ms; } const cases[] = {{0, 0}, {0, 900}, {1500, 0}, {2000, 2000}};
  for (const auto &c : cases) {
    g_log().clear();
    Bridges b;
    b.stack.reachable = false;
    b.stack.late_ms = c.late_ms;
    b.stack.late_features_ms = c.features_ms;
    for (int i = 0; i < 20000 && b.stack.orphans == 0; i++)
      b.run(1);
    CHECK(b.stack.orphans == 1);
    b.stack.reachable = true;
    b.run(c.features_ms + 600);
    CHECK(!b.stack.orphan && b.secondary.core().free_slots() == 2);
    CHECK(b.stack.disconnected.empty());  // the secondary had nothing to do with it
    b.run(6000);
    CHECK(b.up() && b.stack.opens == 2 && b.stack.instant_failures == 0);
  }
  // An attempt given up for a MELK lamp leaves the same behind.
  Bridges m;
  m.stack.reachable = false;
  m.stack.late_ms = 0;
  for (int i = 0; i < 20000 && !m.stack.opening; i++)
    m.run(1);
  m.melk_busy = true;
  m.run(700);
  CHECK(m.stack.orphans == 1 && !m.stack.orphan && m.stack.opens == 1);
  // Still there at the next attempt: that one fails at once, which is no silent secondary, and closes it.
  g_log().clear();
  Bridges b;
  b.stack.reachable = false;
  b.stack.late_ms = 100;
  b.stack.late_features_ms = 8000;
  for (int i = 0; i < 20000 && b.stack.instant_failures == 0; i++)
    b.run(1);
  b.stack.reachable = true;
  b.run(4500);
  CHECK(b.stack.instant_failures == 1 && b.stack.opens == 2 && !b.stack.orphan);
  const auto l = setup_lines();
  CHECK(l.size() == 2 && has(l[1], "stopped at open") && !has(l[1], "did not answer") && has(l[1], "code 0x85"));
  b.run(3000);
  CHECK(b.up() && b.stack.opens == 3);  // 5 s after the failure, not later
  // The same in a slow main loop, where the failure looks like a silent secondary.
  Bridges w;
  w.stack.reachable = false;
  w.stack.late_ms = 100;
  w.stack.late_features_ms = 8000;
  w.stack.slow_open_ms = 300;
  for (int i = 0; i < 20000 && w.stack.instant_failures == 0; i++)
    w.run(1);
  w.stack.reachable = true;
  w.run(4500);
  CHECK(w.stack.instant_failures == 1 && !w.stack.orphan);
}

// Closing what is left over ends by itself and does not touch a link.
static void test_cleanup_ends() {
  Bridges b(true, false);
  for (int i = 0; i < 20000 && b.stack.unregisters == 0; i++)
    b.run(1);
  b.melk_busy = true;  // no next attempt
  b.run(12000);
  const int n = b.stack.cleanups;
  CHECK(n >= 10 && n <= 25);
  b.run(60000);
  CHECK(b.stack.cleanups == n);
  Bridges c;  // no attempt was given up: nothing to close
  c.run(30000);
  CHECK(c.up() && c.stack.cleanups == 0);
}

// Attempts that fail at once: the first is tried again after 5 s, further ones wait longer.
static void test_backoff_after_instant_failures() {
  Bridges b;
  b.stack.open_fails_at_once = true;
  std::vector<uint32_t> at;
  for (int i = 0; i < 120000; i++) {
    const int n = b.stack.opens;
    b.run(1);
    if (b.stack.opens != n)
      at.push_back(g_now);
  }
  CHECK(at.size() >= 6);
  const uint32_t want[] = {5, 5, 10, 20, 20};
  for (size_t i = 0; i < 5 && i + 1 < at.size(); i++)
    CHECK(at[i + 1] - at[i] >= want[i] * 1000 && at[i + 1] - at[i] < want[i] * 1000 + 1000);
}

// One connection interval for the setup and the link: 30 ms.
static void test_connection_interval() {
  Bridges b;
  b.run(3000);
  CHECK(b.up() && b.stack.prefer_min == 24 && b.stack.prefer_max == 24);
}

// The other end goes after the setup, before anybody has proved the key: said once, with the reason.
static void test_end_before_authentication_is_logged() {
  g_log().clear();
  Bridges b;
  b.stack.hold_search = true;
  for (int i = 0; i < 40000 && !b.stack.search_held; i++)
    b.run(1);
  b.stack.secondary = nullptr;  // it does not answer
  b.with_secondary = false;
  b.stack.cur = 0;
  b.stack.gattc(ESP_GATTC_SEARCH_CMPL_EVT, [](auto &) {});
  b.run(1000);
  CHECK(b.primary.state_ == BridgeLinkPrimary::State::READY && !b.primary.core().linked());
  b.stack.connected = false;
  b.stack.gattc(ESP_GATTC_DISCONNECT_EVT, [](auto &p) {
    p.disconnect.reason = 0x13;
    memcpy(p.disconnect.remote_bda, SECONDARY_ADDR, 6);
  });
  b.run(5);
  b.stack.cur = 0;
  b.primary.ble_before_disabled_event_handler();  // not said again for something that ends later
  b.run(30000);
  auto count = [] {
    return std::count_if(g_log().begin(), g_log().end(),
                         [](const std::string &l) { return has(l, "before authentication"); });
  };
  CHECK(count() == 1);
  for (const auto &l : g_log())
    CHECK(!has(l, "before authentication") || (l.rfind("I: ", 0) == 0 && has(l, "disconnected, code 0x13")));
  g_log().clear();
  Bridges c;  // an authenticated link that ends is not one of these
  c.run(3000);
  c.stack.drop_link();
  c.run(100);
  CHECK(count() == 0);
  Bridges d;  // nor one that ends in the moment it was authenticated
  for (int i = 0; i < 5000 && !d.primary.core().linked(); i++)
    d.run(1);
  CHECK(d.primary.core().linked() && !d.primary.was_linked_);
  d.stack.drop_link();
  d.stack.step();
  CHECK(count() == 0 && !d.primary.core().linked());
  Bridges e;  // nor one the primary ends itself
  e.run(3000);
  e.stack.cur = 0;
  e.primary.core_.close_link("test", g_now);
  e.run(100);
  CHECK(count() == 0 && e.stack.opens == 1 && !e.up());
}

// Running out of time does not say that the cached handles are wrong; three times in a row might.
static void test_cache_survives_a_timeout() {
  Bridges b;
  b.stack.hold_search = true;
  for (int i = 0; i < 200 && b.stack.unregisters < 2; i++)
    b.run(1000);
  CHECK(b.stack.cache_refreshes == 0);
  for (int i = 0; i < 200 && b.stack.unregisters < 3; i++)
    b.run(1000);
  CHECK(b.stack.cache_refreshes == 1);
  b.stack.hold_search = false;
  b.run(60000);
  CHECK(b.up() && b.primary.timeouts_ == 0);
  // "In a row": a link in between, or a setup that ended in another way, starts the count again.
  for (const bool link : {true, false}) {
    Bridges c;
    auto held = [&] {
      c.stack.search_held = false;
      for (int i = 0; i < 90000 && !c.stack.search_held; i++)
        c.run(1);
      CHECK(c.stack.search_held);
    };
    c.stack.hold_search = true;
    for (int i = 0; i < 200 && c.stack.unregisters < 2; i++)
      c.run(1000);
    CHECK(c.primary.timeouts_ == 2);
    if (link) {
      c.stack.hold_search = false;
      c.run(70000);
      CHECK(c.up());
      c.stack.hold_search = true;
    } else {
      held();
    }
    c.stack.drop_link();
    c.run(5);
    CHECK(c.primary.timeouts_ == 0);
    const int before = c.stack.unregisters;
    for (int i = 0; i < 300 && c.stack.unregisters < before + 2; i++)
      c.run(1000);
    CHECK(c.stack.unregisters == before + 2 && c.stack.cache_refreshes == 0);
  }
}

static void test_stranger_at_the_secondary() {
  Bridges b(true, true);
  b.stack.reachable = false;
  b.run(200);
  b.stack.secondary_connect(3, STRANGER);
  b.run(200);
  CHECK(b.stack.adv_on[1]);  // still open for the primary
  b.stack.reachable = true;
  b.run(3000);
  CHECK(b.up());
  CHECK(b.stack.disconnected == std::vector<std::string>{"stranger"});  // sent away as soon as the primary was in
  b.stack.secondary_connect(3, STRANGER);  // connected in the moment the primary got in
  b.run(5);
  CHECK(b.stack.disconnected.size() == 2 && b.up());
  // Alone and silent, it is dropped after 35 s, and an old advert the stack may have started again is ended.
  Bridges c(false, true);
  c.run(200);
  c.stack.secondary_connect(3, STRANGER);
  c.run(34990);
  CHECK(c.stack.disconnected.empty());
  c.run(20);
  CHECK(c.stack.disconnected.size() == 1);
  c.stack.cur = 1;
  c.stack.adv_data[1] = {0xAA};
  esp_ble_adv_params_t p{};
  p.adv_type = ADV_TYPE_NONCONN_IND;
  esp_ble_gap_start_advertising(&p);  // what Bluedroid does after a connection that failed at once
  c.run(100);
  CHECK(c.stack.adverts[1].back().type == ADV_TYPE_IND);
  CHECK(c.frames().size() == 1 && c.frames()[0].end - c.frames()[0].at <= 60);
  CHECK(c.frames().size() == 1 && c.secondary_fc.sent_count_ == 0);
}

static void test_secondary_advert_needs_a_free_slot() {
  Bridges b(false, true);
  b.run(200);
  b.stack.secondary_connect(3, STRANGER);
  b.run(200);
  CHECK(b.stack.adv_on[1]);
  b.stack.secondary_connect(4, STRANGER2);
  b.run(200);
  CHECK(!b.stack.adv_on[1] && b.secondary.core().free_slots() == 0);
  CHECK(b.stack.disconnected.empty());
  b.stack.secondary_connect(5, STRANGER3);  // no slot for it
  b.run(5);
  CHECK(b.stack.disconnected.size() == 1);
}

static void test_other_connections_are_not_ours() {
  Bridges b;
  b.run(3000);
  CHECK(b.up());
  // A MELK lamp of the primary disconnects: every GATT client hears about it.
  b.stack.gattc(ESP_GATTC_DISCONNECT_EVT, [](auto &p) {
    p.disconnect.conn_id = 0;
    memcpy(p.disconnect.remote_bda, STRANGER, 6);
  });
  b.run(1000);
  CHECK(b.up() && b.primary.state_ == BridgeLinkPrimary::State::READY && b.stack.opens == 1);
  // A connection the secondary made itself takes no slot and is left alone.
  Bridges c(false, true);
  c.run(200);
  c.stack.gatts(ESP_GATTS_CONNECT_EVT, [](auto &p) {
    p.connect.conn_id = 8;
    p.connect.link_role = 0;
    memcpy(p.connect.remote_bda, STRANGER, 6);
  });
  c.run(10000);
  CHECK(c.secondary.core().free_slots() == 2 && c.stack.disconnected.empty() && c.secondary.core().refused() == 0);
}

static void test_primary_does_not_wait_forever_for_a_scan() {
  Bridges b(true, false);
  b.primary_fc.scanning_ = b.primary_fc.watch_ = true;  // the pairing watch: scans all the time
  auto loops = [&](uint32_t ms) {               // without the controller, which would manage the scan
    for (uint32_t i = 0; i < ms; i++) {
      g_now++;
      b.stack.cur = 0;
      b.primary.loop();
      b.stack.step();
    }
  };
  loops(44900);
  CHECK(b.stack.opens == 0);
  loops(200);
  CHECK(b.stack.opens == 1);
  loops(3000);
  CHECK(b.stack.opening);  // and this attempt is not given up for the scan
}

// The lamps are asked every few seconds: 4 s of listening and a pause too short for an attempt (up to 6 s).
static void test_listens_with_short_pauses_are_one_wait() {
  for (uint32_t start : {0, 4000})  // in a listen, or in a pause: then every attempt can start in one
  for (uint32_t pause : {2000, 5000, 11000}) {
    Bridges b(true, false);
    b.stack.reachable = false;
    uint32_t t = start, longest = 0, since = 0, first = 0;
    auto loops = [&](uint32_t ms) {
      for (uint32_t i = 0; i < ms; i++, t++) {
        g_now++;
        b.primary_fc.scanning_ = b.primary_fc.watch_ = t % (4000 + pause) < 4000;
        b.stack.cur = 0;
        b.primary.loop();
        b.stack.step();
        since = b.stack.opening ? since + 1 : 0;
        if (since > longest) longest = since;
        if (since == 5900 && !first) first = t;
      }
    };
    loops(44000);
    CHECK(pause > 10000 ? first - start < 11000 : longest <= pause + 2);  // gives way to the scan, unless there is time enough
    loops(30000);
    CHECK(longest >= 5900);  // then it gets its full time
    if (pause > 10000) continue;
    // Ten seconds without a listen, and the next one is waited for again.
    b.primary_fc.scanning_ = b.primary_fc.watch_ = false;
    for (int i = 0; i < 10001; i++) { g_now++; b.stack.cur = 0; b.primary.loop(); b.stack.step(); }
    CHECK(!b.primary.waiting_);
  }
}

// Lamps were asked every few seconds, then someone starts pairing: it gets its own 45 s, whatever was waited before.
static void test_pairing_gets_its_own_wait() {
  for (bool in_attempt : {false, true}) {
    Bridges b(true, false);
    b.stack.reachable = false;
    auto step = [&]() {
      g_now++;
      b.stack.cur = 0;
      b.primary.loop();
      b.stack.step();
    };
    auto fc = [&](bool scan, bool pairing) {
      b.primary_fc.scanning_ = b.primary_fc.watch_ = scan;
      b.primary_fc.pairing_ = pairing;
      b.primary_fc.listen_only_ = false;
    };
    uint32_t t = 0;
    for (; t < 60000; t++) { fc(t % 6000 < 4000, false); step(); }
    CHECK(b.primary.waiting_);
    for (; b.stack.opening != in_attempt && t < 120000; t++) { fc(t % 6000 < 4000, false); step(); }
    CHECK(b.stack.opening == in_attempt);
    fc(true, true);
    step();
    CHECK(!b.stack.opening);  // an attempt gives way at once
    const int opens = b.stack.opens;
    uint32_t busy = 0;
    for (uint32_t i = 0; i < 44900; i++) { step(); busy += b.stack.opening; }
    CHECK(b.stack.opens == opens && busy == 0);
    uint32_t longest = 0, since = 0;
    for (uint32_t i = 0; i < 30000; i++) { step(); since = b.stack.opening ? since + 1 : 0; longest = std::max(longest, since); }
    CHECK(b.stack.opens > opens && longest >= 5900);  // a pairing that doesn't end holds the link back no longer than that
    // The next pairing waits from its own start again, and a listen right after it is ignored as before.
    fc(true, false);
    for (int i = 0; i < 3000; i++) step();
    fc(true, true);
    step();
    const int before = b.stack.opens;
    for (uint32_t i = 0; i < 44900; i++) step();
    CHECK(b.stack.opens == before && !b.stack.opening);
    fc(true, false);
    for (int i = 0; i < 21000; i++) step();  // the longest pause between two attempts is 20 s
    CHECK(b.stack.opens > before);
  }
}

static void test_keys_are_wiped() {
  Bridges b;
  b.run(3000);
  auto &s = b.secondary.core_.peers_[b.secondary.core().link_slot()].session;
  auto &h = b.primary.core_.peers_[0].session;
  auto zero = [](const uint8_t *k) { return std::all_of(k, k + 32, [](uint8_t x) { return x == 0; }); };
  CHECK(!zero(s.key_tx_) && !zero(s.key_rx_) && !zero(s.key_auth_));
  b.stack.drop_link();
  b.run(5);
  for (auto *x : {&s, &h})
    CHECK(zero(x->key_tx_) && zero(x->key_rx_) && zero(x->key_auth_));
}

// A long write in parts ("prepare write") or a write that wants a response: the primary sends neither. With RX answered
// by this code the stack stores no parts (ESP-IDF 5.5.1 blocks for good when that store is full), and the peer goes.
static void test_prepared_writes_end_the_connection() {
  struct { bool prep, need_rsp; } const cases[] = {{true, true}, {true, false}, {false, true}};
  for (const auto &c : cases) {
    Bridges b(false, true);
    b.run(200);
    CHECK(b.stack.rx_by_app);
    CHECK(!b.stack.cccd_by_app);  // the stack refuses prepared writes to a CCCD, and answers the primary's write to it
    b.stack.secondary_connect(3, STRANGER);
    b.run(5);
    CHECK(b.secondary.core().free_slots() == 1);
    Bytes hello(19, 7);
    hello[0] = 0xC0;
    hello[1] = PROTOCOL_VERSION;
    hello[2] = FRAME_HELLO;
    b.stack.gatts(ESP_GATTS_WRITE_EVT, [=](auto &p) {
      p.write.conn_id = 3;
      p.write.handle = H_RX;
      p.write.is_prep = c.prep;
      p.write.need_rsp = c.need_rsp;
      p.write.len = 19;
      memcpy(p.write.bda, STRANGER, 6);
    }, hello);
    b.run(5);
    CHECK(b.secondary.core_.peers_[0].session.state_ != Session::State::WAIT_AUTH);  // the frame was not read
    CHECK(b.stack.disconnected == std::vector<std::string>{"stranger"});
    CHECK(b.secondary.core().free_slots() == 2);
  }
  // The primary's own write to the CCCD: the stack has answered it (need_rsp = false), and the peer stays.
  Bridges b(false, true);
  b.run(200);
  b.stack.secondary_connect(3, STRANGER);
  b.run(5);
  b.stack.gatts(ESP_GATTS_WRITE_EVT, [=](auto &p) {
    p.write.conn_id = 3;
    p.write.handle = H_CCCD;
    p.write.is_prep = false;
    p.write.need_rsp = false;
    p.write.len = 2;
    memcpy(p.write.bda, STRANGER, 6);
  }, Bytes{1, 0});
  b.run(5);
  CHECK(b.stack.disconnected.empty() && b.secondary.core().free_slots() == 1);
}

static void test_lost_disconnect_events() {
  Bridges b;
  b.run(3000);
  CHECK(b.up());
  b.stack.lose_disconnects = true;
  b.stack.reachable = false;
  b.stack.secondary_connect(3, STRANGER);  // sent away, but the event is lost
  b.run(5);
  b.stack.drop_link();  // lost too: both slots are taken by nobody
  b.run(1000);
  CHECK(b.secondary.core().free_slots() == 0);
  b.run(60000);  // 35 s of silence, then the retries
  CHECK(b.secondary.core().free_slots() == 2 && b.stack.adv_on[1]);
  b.stack.lose_disconnects = false;
  b.stack.reachable = true;
  b.run(70000);
  CHECK(b.up());
  // The events arrive after all. The stranger's number is not in use, the primary's belongs to the new link: only an
  // event about the primary itself may end that.
  b.stack.secondary_disconnect(3, STRANGER);
  b.stack.secondary_disconnect(0, STRANGER);
  b.run(1000);
  CHECK(b.up() && b.secondary.core().free_slots() == 1);

  // The number comes back before the retries are over: the old connection is gone, the new one gets its slot.
  Bridges c;
  c.run(3000);
  c.stack.lose_disconnects = true;
  c.stack.drop_link();
  c.run(2000);
  c.stack.lose_disconnects = false;
  CHECK(c.secondary.core().linked());  // it knows nothing yet
  c.stack.secondary_connect(0, PRIMARY_ADDR);
  c.run(5);
  CHECK(!c.secondary.core().linked() && c.secondary.core().free_slots() == 1);

  // The same with another peer: the number decides, whoever has it now.
  Bridges g(false, true);
  g.run(200);
  g.stack.lose_disconnects = true;
  g.stack.secondary_connect(3, STRANGER);
  g.run(5);
  g.stack.secondary_connect(3, STRANGER2);
  g.run(5);
  CHECK(g.secondary.core().free_slots() == 1);
  // One old slot has the number, the other the address: both are free again.
  g.stack.secondary_connect(4, STRANGER);
  g.run(5);
  CHECK(g.secondary.core().free_slots() == 0);
  g.stack.secondary_connect(3, STRANGER);
  g.run(5);
  CHECK(g.secondary.core().free_slots() == 1);

  // The primary comes back under another number while its old slot is being closed: the retries must not end the new
  // link.
  Bridges f;
  f.run(3000);
  f.stack.lose_disconnects = true;
  f.stack.reachable = false;
  f.stack.drop_link();
  f.run(37000);
  CHECK(!f.secondary.core().linked() && f.secondary.core().free_slots() == 1);  // closing, not given up yet
  f.stack.primary_conn = 1;
  f.stack.reachable = true;
  const int opens = f.stack.opens;
  for (int i = 0; i < 60000 && !f.up(); i++)
    f.run(1);
  CHECK(f.up() && f.secondary.core().free_slots() == 1);
  f.stack.disconnected.clear();
  f.run(60000);
  CHECK(f.up() && f.stack.disconnected.empty() && f.stack.opens <= opens + 1);

  // Two that nobody reported as gone leave room for two others with new numbers.
  Bridges e(false, true);
  e.run(200);
  e.stack.lose_disconnects = true;
  e.stack.secondary_connect(3, STRANGER);
  e.stack.secondary_connect(4, STRANGER2);
  e.run(56000);
  CHECK(e.secondary.core().free_slots() == 2);
  e.stack.disconnected.clear();
  e.stack.secondary_connect(5, STRANGER);
  e.stack.secondary_connect(6, STRANGER2);
  e.run(5);
  CHECK(e.secondary.core().free_slots() == 0 && e.stack.disconnected.empty());

  // A connection that was given up but is alive after all is sent away when it writes.
  Bridges d(false, true);
  d.run(200);
  d.stack.gatts(ESP_GATTS_WRITE_EVT, [](auto &p) {
    p.write.conn_id = 3;
    p.write.handle = H_RX;
    p.write.len = 19;
    memcpy(p.write.bda, STRANGER, 6);
  }, Bytes(19, 1));
  d.run(5);
  CHECK(d.stack.disconnected == std::vector<std::string>{"stranger"});
}

static void test_wifi_pause() {
  auto &wf = *wifi::global_wifi_component;
  {
    Bridges b;
    b.run(3000);
    for (int s : {-1, 0, 29, 301, 100000}) {
      b.secondary.wifi_pause(s);
      CHECK(wf.on);
    }
    b.secondary.wifi_pause(30);
    CHECK(!wf.on && g_timer.running && g_timer.us == 330000000ULL);
    b.secondary.wifi_pause(300);  // not extended
    CHECK(g_timer.us == 330000000ULL);
    b.run(29990);
    CHECK(!wf.on && b.up());
    esp32_ble::global_ble->active = false;  // Wi-Fi comes back whatever Bluetooth does
    b.run(20);
    CHECK(wf.on && !g_timer.running);  // connected at once
    b.run(400000);
    CHECK(g_restarts == 0);
  }
  // Slow, and just before the deadline: no restart. Just after it, or never: one restart, 5 minutes after the pause.
  for (uint32_t connect_ms : {60000u, 299900u, 300100u, UINT32_MAX}) {
    Bridges b;
    b.run(3000);
    wf.connect_ms = connect_ms;
    b.secondary.wifi_pause(30);
    b.run(30010);
    CHECK(wf.on && g_timer.running);
    b.secondary.wifi_pause(30);  // not another one before Wi-Fi is back
    CHECK(wf.on);
    b.run(299000 - 10);
    CHECK(g_restarts == 0 && g_timer.running == (connect_ms != 60000));
    b.run(990);
    CHECK(g_restarts == 0 && g_timer.running == (connect_ms > 300000));
    b.run(20);
    CHECK(g_restarts == (connect_ms > 300000 ? 1 : 0));
    b.run(20000);
    CHECK(g_restarts <= 1);
  }
  // After that restart the access point is still down: the link's code starts nothing more by itself.
  Bridges c;
  wf.on = true;
  wf.connect_ms = UINT32_MAX;
  c.run(700000);
  CHECK(g_restarts == 0 && !g_timer.running);
  // The main loop hangs during the pause: the timer does not need it.
  Bridges d;
  d.run(3000);
  d.secondary.wifi_pause(30);
  g_timer.callback(nullptr);
  CHECK(g_restarts == 1);
}

// ---- readback -------------------------------------------------------------------------------------------------------

static int light_adverts(const Bridges &b, int d) {  // FastCon frames sent by bridge d
  int n = 0;
  for (const auto &a : b.stack.adverts[d])
    n += a.type == ADV_TYPE_NONCONN_IND;
  return n;
}
static void turn_on(Bridges &b, float brightness) {
  b.stack.cur = 0;
  b.state21.current_values.on = true;
  b.state21.current_values.brightness = brightness;
  b.light21.write_state(&b.state21);
}
static void secondary_hears(Bridges &b, uint8_t light, Bytes data) {
  b.stack.cur = 1;
  b.secondary_fc.reply_check_callbacks_.call(light, 0, data, true);
}

// A command that waits for the radio goes on air long after it was given: nobody is asked before, nor for 3 s after it.
static void test_no_readback_while_the_command_waits() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  b.stack.primary_refuses = true;
  turn_on(b, 1.0f);
  b.run(15000);
  CHECK(b.up() && light_adverts(b, 0) == 0 && light_adverts(b, 1) == 0);
  b.stack.primary_refuses = false;
  for (int i = 0; i < 20000 && light_adverts(b, 1) == 0; i++)
    b.run(1);
  CHECK(light_adverts(b, 0) > 0 && light_adverts(b, 1) > 0);
  uint32_t last = 0;
  for (const auto &a : b.stack.adverts[0])
    last = std::max(last, a.at);
  uint32_t asked = 0;
  for (const auto &a : b.stack.adverts[1])
    if (a.type == ADV_TYPE_NONCONN_IND && asked == 0)
      asked = a.at;
  CHECK(asked - last >= 3000);
}

static void test_readback_after_a_command() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  CHECK(b.up() && light_adverts(b, 1) == 0);
  turn_on(b, 38 / 255.0f);
  b.run(4500);
  CHECK(light_adverts(b, 0) > 0 && light_adverts(b, 1) == 0);
  b.run(2500);
  CHECK(light_adverts(b, 1) > 0);  // the secondary asks
  CHECK(b.results.empty());        // and Home Assistant gets no event about it
  // The lamp shows the command: nothing changes. White at 15%, as three floodlights answered on 2026-12-23.
  const int primary_sent = light_adverts(b, 0);
  secondary_hears(b, 21, {0x13, 0, 0, 0, 0xff, 0xff});
  b.run(1000);
  CHECK(b.state21.performs == 0 && b.replies.size() == 1);
  // Someone dims it: the entity follows, and nothing is sent to the lamp.
  secondary_hears(b, 21, {0x40, 0, 0, 0, 0xff, 0xff});
  b.run(1000);
  CHECK(b.state21.performs == 1 && fastcon::fastcon_bri7(b.state21.current_values.get_brightness()) == 0x40);
  b.light21.write_state(&b.state21);  // ESPHome applies what was just published
  b.run(3000);
  CHECK(light_adverts(b, 0) == primary_sent);
  // Off.
  secondary_hears(b, 21, {0, 0, 0, 0, 0xff, 0xff});
  b.run(1000);
  CHECK(!b.state21.current_values.is_on());
  CHECK(b.state23.performs == 0);
}

// The secondary asks every minute for the primary. Its pairing status is the user's: it says nothing about that.
static void test_readback_and_the_pairing_status() {
  Bridges b(true, true, 0, true, 60000);
  text_sensor::TextSensor pairing;
  b.secondary_fc.set_pairing_sensor(&pairing);
  int listened = 0;
  bool before = false;
  for (int i = 0; i < 4 * 60000; i++) {
    b.tick();
    const bool now = b.secondary_fc.is_pairing();
    listened += now && !before;
    before = now;
  }
  CHECK(listened >= 3 && pairing.published == 0);
}

static void test_readback_ignores_answers_from_before_a_command() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(7000);  // asked
  turn_on(b, 0.5f);
  b.run(3600);  // the lights' own hold is over, but the lamp was not asked again
  CHECK(!b.primary_fc.light_recently_commanded(21, 3000));
  secondary_hears(b, 21, {0x7f, 0, 0, 0, 0xff, 0xff});
  b.run(200);
  CHECK(b.replies.empty() && b.state21.performs == 0);  // the secondary was told to forget the question
  Reply late;  // an answer that was already on its way
  late.light = 21;
  late.strong = true;
  late.len = 6;
  late.data[0] = 0x7f;
  late.data[4] = late.data[5] = 0xff;
  b.stack.cur = 0;
  b.primary.on_reply(late);
  b.run(200);
  CHECK(b.replies.size() == 1 && b.state21.performs == 0);
  b.run(4000);
  secondary_hears(b, 21, {0x7f, 0, 0, 0, 0xff, 0xff});  // now it counts: the lamp did not take the command
  b.run(200);
  CHECK(b.state21.performs == 1 && fastcon::fastcon_bri7(b.state21.current_values.get_brightness()) == 0x7f);
}

static void test_a_command_ends_the_secondary_question() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  turn_on(b, 1.0f);
  for (int i = 0; i < 80 && b.secondary_fc.query_retry_list_.empty(); i++)
    b.run(100);
  CHECK(b.secondary_fc.query_retry_list_.size() == 1);  // the secondary is asking
  turn_on(b, 0.5f);
  b.run(300);
  CHECK(b.secondary_fc.query_retry_list_.empty());
  const int asked = light_adverts(b, 1);
  b.run(3000);
  CHECK(light_adverts(b, 1) == asked);  // and asks nothing more until the new command has settled
  b.run(5000);
  CHECK(light_adverts(b, 1) > asked);
}

static void test_a_command_ends_the_secondary_older_command() {
  Bridges b;
  b.run(3000);
  b.stack.cur = 0;
  b.primary.lamp_set(21, true, 200, -1, -1, -1, -1, -1);
  b.primary.lamp_set(23, true, 200, -1, -1, -1, -1, -1);
  for (int i = 0; i < 100 && b.secondary_fc.queue_.slots_.size() < 2; i++)
    b.run(10);
  CHECK(b.secondary_fc.queue_.slots_.size() == 2);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, false, -1, -1, -1, -1, -1, -1);
  for (int i = 0; i < 20; i++) {
    b.run(10);
    if (b.secondary_fc.queue_.slots_.size() == 1)
      break;
  }
  CHECK(b.secondary_fc.queue_.slots_.size() == 1 && b.secondary_fc.queue_.slots_[0].target == 23);
}

static void test_a_relayed_command_ends_the_primary_group() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  b.stack.cur = 0;
  for (int id = 100; id < 120; id++)
    b.primary_fc.lamp_set({id}, true, 200, -1, -1, -1, -1, -1);
  b.primary_fc.set_lamps("21\t0\t43169\tA\n23\t0\t43169\tB");
  b.primary_fc.lamp_set({21, 23}, true, 200, -1, -1, -1, -1, -1);
  b.primary.lamp_set(21, false, -1, -1, -1, -1, -1, -1);
  for (auto &s : b.primary_fc.queue_.slots_)
    for (auto &sub : s.submissions)
      CHECK(!sub.lights[21]);
  bool other = false;
  for (auto &s : b.primary_fc.queue_.slots_)
    other |= s.target == 23 && !s.submissions.empty();
  CHECK(other);
  // The readback counts it as a command: an answer from before does not count, and the lamp is asked later.
  CHECK(!b.primary.readback_.fresh(21));
  b.run(30000);  // after the other 20 lamps' commands
  CHECK(b.primary.readback_.fresh(21));
}

static void test_a_relayed_command_ends_the_primary_own() {
  Bridges b;
  b.run(3000);
  std::vector<int> told;  // a group light must not send an older command again after it
  b.primary_fc.add_on_light_given_elsewhere_callback([&told](uint8_t id) { told.push_back(id); });
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21, 23}, true, 200, -1, -1, -1, -1, -1);
  CHECK(b.primary_fc.queue_.slots_.size() == 2);
  b.primary.lamp_set(21, false, -1, -1, -1, -1, -1, -1);
  size_t left = 0;
  for (auto &s : b.primary_fc.queue_.slots_)
    left += s.submissions.size();
  CHECK(left == 1);
  CHECK(told == std::vector<int>({21}));
}

// The primary's own delivery manager sends a command again every few seconds. The lamp is asked about all the same.
static void test_readback_while_the_primary_resends() {
  for (int lamps : {1, 4}) {
    Bridges b(true, true, 0, true, 60000);
    std::vector<int32_t> ids = {21};
    for (int i = 1; i < lamps; i++) {
      ids.push_back(30 + i);
      b.primary.readback_.add_light(30 + i);
    }
    b.run(5000);
    b.primary_fc.set_delivery(true);
    b.stack.cur = 0;
    b.primary_fc.lamp_set(ids, true, 200, 255, 0, 0, -1, -1);
    const uint32_t from = g_now;
    uint32_t first = 0, routine = 0;
    while (g_now - from < 150000) {
      b.tick();
      for (const auto &l : b.primary.readback_.lights_) {
        if (l.id == 21 && l.asked && first == 0)
          first = g_now - from;
        if (l.id == 23 && l.asked && l.asked_at - from < 200000 && routine == 0)
          routine = g_now - from;
      }
    }
    CHECK(b.primary_fc.delivery_pending() == (size_t) lamps);  // still being resent
    CHECK(first >= 5000 && first <= 13000);
    CHECK(routine > 0);  // the routine questions go on
  }
}

// ... and its question at the secondary goes on. A new command still ends it, and an answer from before does not count.
static void test_a_resend_leaves_the_secondary_question() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  b.primary_fc.set_delivery(true);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, true, 200, 255, 0, 0, -1, -1);
  b.run(7500);
  CHECK(b.primary.readback_.fresh(21) && b.secondary_fc.query_retry_list_.size() == 1);  // asked
  const uint16_t sends = b.primary_fc.deliveries_[0].attempts;
  b.run(1000);
  CHECK(b.primary_fc.deliveries_[0].attempts == sends + 1);
  CHECK(b.primary.readback_.fresh(21) && b.secondary_fc.query_retry_list_.size() == 1);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, true, 100, 255, 0, 0, -1, -1);
  CHECK(!b.primary.readback_.fresh(21));
  b.run(300);
  CHECK(b.secondary_fc.query_retry_list_.empty());
  secondary_hears(b, 21, {0x64, 0, 0xff, 0, 0, 0});
  b.run(4500);
  CHECK(b.replies.empty() && !b.primary.readback_.fresh(21) && b.state21.performs == 0);
  b.run(4000);
  CHECK(b.primary.readback_.fresh(21));
  // A command in the same loop pass as a resend of that light is noticed too.
  bool sent = false, noticed = true;
  b.primary_fc.add_on_light_state_replaced_callback([&](uint8_t id) {
    if (id != 21 || sent || !b.primary_fc.command_is_resend())
      return;
    sent = true;
    b.primary_fc.queueCommand(21, b.primary_fc.lamp_frame(21, {0x20, 0, 0, 0, 0, 0}));
    noticed = !b.primary.readback_.fresh(21);
  });
  b.run(8000);
  CHECK(sent && noticed);
}

// A lamp_set through the link is the secondary's delivery: a lamp it never hears gets few power commands.
static void test_a_relayed_command_has_few_power_commands() {
  Bridges b;
  b.run(3000);
  b.secondary_fc.set_delivery(true);
  int power = 0, all = 0;
  uint32_t last = 0;
  b.secondary_fc.add_on_light_state_replaced_callback([&](uint8_t id) {
    // The newest frame in the queue: a power command is one byte of light data.
    for (const auto &s : b.secondary_fc.queue_.slots_)
      if (s.target == 21 && id == 21) {
        all++;
        if (s.submissions.back().packets.back().required) {
          power++;
          last = g_now;
        }
      }
  });
  const uint32_t from = g_now;
  b.stack.cur = 0;
  b.primary.lamp_set(21, true, 200, 255, 0, 0, -1, -1);
  b.run(305000);
  CHECK(b.secondary_fc.delivery_pending() == 0 && all - power == 9);
  CHECK(power == 4 && last - from < 12000);
}

static void test_readback_now() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  b.run(20000);
  CHECK(light_adverts(b, 1) == 0);
  b.stack.cur = 0;
  b.primary.readback_now();
  b.run(1500);
  CHECK(light_adverts(b, 1) > 0);
  secondary_hears(b, 21, {0x40, 0, 0, 0, 0xff, 0xff});
  b.run(500);
  CHECK(b.state21.performs == 1 && light_adverts(b, 0) == 0);
}

// Pressed while the link is down: kept, and asked as soon as it is up.
static void test_readback_now_before_the_link() {
  Bridges b(true, true, 0, true);
  b.stack.reachable = false;
  b.run(1000);
  CHECK(!b.up());
  b.stack.cur = 0;
  b.primary.readback_now();
  b.run(24000);
  CHECK(!b.up() && light_adverts(b, 1) == 0);
  b.stack.reachable = true;
  for (int i = 0; i < 700 && !b.up(); i++)
    b.run(100);
  CHECK(b.up());
  b.run(2000);
  CHECK(light_adverts(b, 1) > 0);
  secondary_hears(b, 21, {0x40, 0, 0, 0, 0xff, 0xff});
  b.run(500);
  CHECK(b.state21.performs == 1 && light_adverts(b, 0) == 0);
}

// A lamp whose entity is in white mode is set to red through the link: no entity command, only the lamp's reply says so.
static void test_a_relayed_color_reaches_a_white_entity() {
  using light::ColorMode;
  Bridges b(true, true, 0, true);
  b.light21.set_color_interlock(true);
  auto &v = b.state21.current_values;
  v.on = true;
  v.mode = ColorMode::WHITE;
  b.light21.was_on_ = true;
  b.run(3000);
  b.stack.cur = 0;
  b.primary.lamp_set(21, true, 90, 255, 0, 0, -1, -1);
  b.run(9000);  // sent, settled, and asked about
  CHECK(b.primary.readback_.fresh(21) && b.state21.performs == 0);
  secondary_hears(b, 21, {0x2d, 0, 0xff, 0, 0, 0});
  b.run(500);
  CHECK(b.state21.performs == 1 && v.mode == ColorMode::RGB && fastcon::fastcon_bri7(v.brightness) == 0x2d);
  CHECK(v.red == 1.0f && v.green == 0.0f && v.blue == 0.0f && v.color_brightness == 1.0f);
  b.light21.write_state(&b.state21);  // ESPHome applies what was just published
  b.run(1000);
  CHECK(light_adverts(b, 0) == 0);
  // The primary's own entity sets it white: that is sent, and a red answer from before does not undo it.
  v.mode = ColorMode::WHITE;
  v.white = 1.0f;
  b.stack.cur = 0;
  b.light21.write_state(&b.state21);
  b.run(1000);
  const int sent = light_adverts(b, 0);
  CHECK(sent > 0);
  secondary_hears(b, 21, {0x2d, 0, 0xff, 0, 0, 0});
  b.run(8000);
  CHECK(v.mode == ColorMode::WHITE && b.state21.performs == 1);
  secondary_hears(b, 21, {0x2d, 0, 0, 0, 0xff, 0xff});  // the lamp shows white: nothing changes
  b.run(500);
  CHECK(v.mode == ColorMode::WHITE && b.state21.performs == 1 && light_adverts(b, 0) == sent);
}

static void test_readback_weak_and_foreign_replies() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(7000);
  b.stack.cur = 1;
  b.secondary_fc.reply_check_callbacks_.call(21, 0, Bytes{0x10, 0, 0, 0, 0xff, 0xff}, false);
  b.run(300);
  b.secondary_fc.reply_check_callbacks_.call(21, 1, Bytes{0x10, 0, 0, 0, 0xff, 0xff}, true);
  b.run(300);
  CHECK(b.replies.size() == 2 && b.state21.performs == 0);
}

static void test_readback_polls_and_names_silent_lamps() {
  Bridges b(true, true, 0, true, 60000);
  b.primary.update();
  CHECK(b.not_answering.state == "bridge link down");
  b.run(4000);
  b.primary.update();
  CHECK(b.not_answering.state == "none");
  for (int i = 0; i < 3; i++) {
    b.run(500);
    secondary_hears(b, 21, {0x7f, 0, 0, 0, 0xff, 0xff});
    b.run(59500);
  }
  b.primary.update();
  CHECK(b.not_answering.state == "Lamp" && b.not_answering.published == 3);
  CHECK(b.results.empty() && light_adverts(b, 0) == 0);  // the primary itself sends nothing
  b.state23.name = "Gate";  // without a name in the lamp list: that of the light entity
  b.primary.update();
  CHECK(b.not_answering.state == "Gate");
  (&b.state23)->internal = true;
  b.primary.update();
  CHECK(b.not_answering.state == "light 23");
}

// Lamp reports on the primary, for its light entities 21 and 23; `own`: also with its own readback.
struct Reports {
  std::vector<fastcon::LampReport> all;
  Reports(Bridges &b, bool own) {
    b.primary_fc.add_on_lamp_report_callback([this](const fastcon::LampReport &r) { this->all.push_back(r); });
    if (own)
      b.primary_fc.set_readback(5000, 20000);
    b.primary_fc.report_setup_();  // the lights of this rig come after setup()
  }
  std::string last() const {
    if (this->all.empty())
      return "";
    const auto &r = this->all.back();
    return r.light_id + " " + r.verdict + " " + r.signal + " " + r.heard_by;
  }
};
static void hears(Bridges &b, int d, uint8_t light, Bytes data, int rssi) {
  b.stack.cur = d;
  esp32_ble::BLEScanResult adv{};
  adv.rssi = rssi;
  auto &f = d == 0 ? b.primary_fc : b.secondary_fc;
  f.cur_advert_ = &adv;
  if (d == 0)
    f.report_answer_(light, data, (uint8_t) (g_now >> 4));
  f.reply_check_callbacks_.call(light, 0, data, true);
  f.cur_advert_ = nullptr;
}
static const Bytes AS_SET = {0x7f, 0xff, 0xff, 0xff, 0, 0};  // what turn_on(b, 1.0f) asks for

static void test_reports_of_what_the_secondary_heard() {
  Bridges b(true, true, 0, true);
  Reports r(b, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(4500);
  const int primary_sent = light_adverts(b, 0);
  CHECK(r.last() == "21 asking  ");
  b.run(2500);
  CHECK(light_adverts(b, 1) > 0);  // the secondary asks
  hears(b, 1, 21, AS_SET, -57);
  b.run(3000);
  CHECK(r.last() == "21 confirmed -57 other");
  CHECK(r.all.back().questions == "1" && r.all.back().answers == "1");
  b.run(120000);
  CHECK(light_adverts(b, 0) == primary_sent);  // the primary's own readback asks nothing with the link up
  // An answer under another key than the secondary lists the lamp on proves nothing: it crosses as not strong.
  turn_on(b, 0.5f);
  b.run(7000);
  b.replies.clear();
  r.all.clear();
  b.secondary_fc.reply_other_key_ = true;
  hears(b, 1, 21, {0x40, 0xff, 0xff, 0xff, 0, 0}, -57);
  b.secondary_fc.reply_other_key_ = false;
  b.run(3000);
  CHECK(b.replies.size() == 1 && !b.replies[0].strong);
  for (const auto &x : r.all) CHECK(x.verdict != "confirmed" && x.verdict != "different");
}

#ifdef USE_LIGHT_SHOWS
// A light show on the primary: nobody asks its lamps over the link, what the secondary hears meanwhile is the show, and
// afterwards the lamps are asked and expected to show what they got back.
static void test_reports_beside_a_show() {
  Bridges b(true, true, 0, true);
  Reports r(b, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(5500);  // asked: the answer comes during the show
  CHECK(light_adverts(b, 1) > 0 && b.primary.readback_.fresh(21));
  const char *why = nullptr;
  b.stack.cur = 0;
  CHECK(b.primary_fc.show_begin({21}, &why));
  hears(b, 1, 21, {0x10, 0, 0xff, 0, 0, 0}, -57);
  b.run(20000);  // the end of that question's repeats
  const int asked = light_adverts(b, 1);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({23}, true, 255, 255, 0, 0, -1, -1);  // not in the show: it would be asked 5 s later
  b.run(60000);
  CHECK(light_adverts(b, 1) == asked);
  for (const auto &x : r.all) CHECK(x.verdict != "different" && x.verdict != "no_answer");
  r.all.clear();
  b.stack.cur = 0;
  b.primary_fc.show_end();
  b.primary_fc.show_gave_back({{21, {0xFF, 0, 0, 0xff, 0, 0}}});
  CHECK(b.primary.readback_.due(21) && !b.primary.readback_.fresh(21));
  b.run(4500);
  r.all.erase(std::remove_if(r.all.begin(), r.all.end(), [](const auto &x) { return x.light_id != "21"; }), r.all.end());
  CHECK(r.last().rfind("21 asking", 0) == 0 && r.all.back().expected_green == "255" && r.all.back().expected_red == "0");
  for (int i = 0; i < 40000 && !b.primary.readback_.fresh(21); i++)
    b.run(1);
  CHECK(b.primary.readback_.fresh(21) && light_adverts(b, 1) > asked);
  hears(b, 1, 21, {0x7f, 0, 0, 0xff, 0, 0}, -57);
  b.run(3000);
  r.all.erase(std::remove_if(r.all.begin(), r.all.end(), [](const auto &x) { return x.light_id != "21"; }), r.all.end());
  CHECK(r.last() == "21 confirmed -57 other");
}
#endif

// The secondary's own question from before the command, or an action's: not asked by the readback, so its time decides.
static void test_reports_ignore_answers_from_before_a_command() {
  Bridges b(true, true, 0, true);
  Reports r(b, false);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(3600);
  Reply early;
  early.light = 21;
  early.strong = true;
  early.len = 6;
  early.rssi = -60;
  b.stack.cur = 0;
  b.primary.on_reply(early);  // off
  CHECK(!b.primary_fc.lamp_answer_current(21));
  b.run(4000);
  hears(b, 1, 21, AS_SET, -57);
  b.run(3000);
  CHECK(r.last() == "21 confirmed -57 other");
}

// A command given between the question to the secondary and its "accepted": that question is not about this command.
static void test_a_command_while_the_question_is_on_its_way() {
  Bridges b(true, true, 0, true);
  Reports r(b, false);
  b.run(3000);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21, 23}, true, 255, 255, 0, 0, -1, -1);
  // Stop in the middle of a pass of the main loop: the question is out, its "accepted" not yet in.
  b.run(4900);
  b.stack.cur = 0;
  for (int i = 0; i < 200 && !b.primary.readback_open_; i++) {
    g_now++;
    b.primary_fc.loop();
    b.primary.loop();
  }
  CHECK(b.primary.readback_open_ && b.primary.readback_count_ == 2);
  b.primary_fc.lamp_set({21}, true, 100, 255, 0, 0, -1, -1);
  b.run(300);
  CHECK(!b.primary.readback_open_);
  const auto *l21 = b.primary_fc.reports_->find(21), *l23 = b.primary_fc.reports_->find(23);
  CHECK(l21->questions == 0 && !l21->open && l23->questions == 1 && l23->open);
}

// The primary heard the lamp itself before the secondary was to ask: nobody asks again.
static void test_no_question_when_the_answer_is_known() {
  Bridges b(true, true, 0, true);
  Reports r(b, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.run(4000);
  hears(b, 0, 21, AS_SET, -44);
  b.run(30000);
  CHECK(r.last() == "21 confirmed -44 this" && light_adverts(b, 1) == 0);
}

static void test_the_primary_asks_while_the_link_is_down() {
  Bridges b(true, true, 0, true, 60000);
  Reports r(b, true);
  b.stack.reachable = false;
  b.run(8000);  // both lamps are asked once at the start
  turn_on(b, 1.0f);
  b.run(4000);
  const int commands = light_adverts(b, 0);
  b.run(3000);
  CHECK(!b.up() && light_adverts(b, 0) > commands && light_adverts(b, 1) == 0);
  hears(b, 0, 21, AS_SET, -71);
  b.run(3000);
  CHECK(r.last() == "21 confirmed -71 this");
  b.stack.reachable = true;
  for (int i = 0; i < 700 && !b.up(); i++)
    b.run(100);
  CHECK(b.up());
  b.run(8000);  // a question that was out when the link came up
  const int before = light_adverts(b, 0);
  b.run(130000);
  CHECK(light_adverts(b, 0) == before && light_adverts(b, 1) > 0);
  // And down again.
  b.stack.reachable = false;
  b.stack.drop_link();
  b.run(60000);
  CHECK(!b.up() && light_adverts(b, 0) > before);
}

static void test_the_secondary_leaves_the_asking_to_the_primary() {
  Bridges b(true, true, 0, true);
  fastcon::FastconLight own{21};
  own.set_controller(&b.secondary_fc);
  b.secondary_fc.set_readback(5000, 20000);
  b.secondary_fc.report_setup_();
  for (int i = 0; i < 300 && !b.up(); i++)
    b.run(100);
  CHECK(b.up());
  b.run(20000);  // a question from before the link
  const int before = light_adverts(b, 1);
  b.run(120000);
  CHECK(light_adverts(b, 1) == before);
  b.stack.reachable = false;
  b.stack.drop_link();
  b.run(60000);
  CHECK(light_adverts(b, 1) > before);
}

static void test_asking_held_on_either_bridge() {
  Bridges b(true, true, 0, true);
  b.run(3000);
  turn_on(b, 1.0f);
  b.primary_fc.hold_asking(30000);
  b.run(29000);
  CHECK(light_adverts(b, 1) == 0);
  b.run(3000);
  CHECK(light_adverts(b, 1) > 0);
  hears(b, 1, 21, AS_SET, -57);
  b.run(3000);
  const int before = light_adverts(b, 1);
  turn_on(b, 0.5f);
  b.secondary_fc.hold_asking(30000);  // the secondary refuses the question: asked again later
  b.run(29000);
  CHECK(light_adverts(b, 1) == before);
  b.run(30000);
  CHECK(light_adverts(b, 1) > before);
}

// A bridge without a mesh key sends nothing, over the link neither, and works once it has one.
static void test_a_bridge_without_a_key() {
  const std::string no_key = "no_key: the secondary has no mesh key yet";
  for (int which = 1; which <= 3; which++) {
    const bool primary_has = !(which & 1), secondary_has = !(which & 2);
    g_flash().clear();  // both bridges of a test share it
    g_no_key = which;
    Bridges b(true, true, 0, true, 60000);
    g_no_key = 0;
    std::vector<std::string> reasons;
    b.primary.add_on_result_callback([&](const LinkResult &r) { if (r.result == "refused") reasons.push_back(r.reason); });
    b.run(3000);
    CHECK(b.up());
    const float was = b.state21.current_values.get_brightness();
    turn_on(b, 0.25f);
    b.run(30000);
    CHECK((light_adverts(b, 0) > 0) == primary_has);
    CHECK(b.state21.current_values.get_brightness() == (primary_has ? 0.25f : was));  // shows no command that was not sent
    b.results.clear();
    reasons.clear();
    const int before = light_adverts(b, 1);
    b.stack.cur = 0;
    b.primary.lamp_set(7, true, 200, 255, 0, 0, -1, -1);
    b.run(1000);
    b.primary.query({7});
    b.run(1000);
    if (secondary_has) {
      CHECK((b.results == std::vector<std::string>{"lamp_set:7:accepted", "lamp_set:7:sent", "query:0:accepted"}));
      CHECK(light_adverts(b, 1) > before);
    } else {
      CHECK((b.results == std::vector<std::string>{"lamp_set:7:refused", "query:0:refused"}));
      CHECK((reasons == std::vector<std::string>{no_key, no_key}));
    }
    b.run(200000);  // polls, in vain
    if (!primary_has)
      CHECK(light_adverts(b, 0) == 0);
    if (!secondary_has)
      CHECK(light_adverts(b, 1) == 0 && !b.secondary_fc.lamp_states_[7].known);
    for (auto *f : {&b.primary_fc, &b.secondary_fc})
      if (!f->has_key())
        f->set_key(1, "11223344", false);
    b.run(1000);
    CHECK(b.up());
    b.results.clear();
    const int sent = light_adverts(b, 0);
    turn_on(b, 0.5f);
    b.stack.cur = 0;
    b.primary.lamp_set(7, false, 0, 0, 0, 0, -1, -1);
    b.run(2000);
    CHECK(b.state21.current_values.get_brightness() == 0.5f && light_adverts(b, 0) > sent);
    CHECK((b.results == std::vector<std::string>{"lamp_set:7:accepted", "lamp_set:7:sent"}));
    const int asked = light_adverts(b, 1);
    b.run(30000);
    CHECK(light_adverts(b, 1) > asked);  // the readback
  }
  g_flash().clear();
}

static void test_readback_off_does_nothing() {
  Bridges b;
  b.run(3000);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, true, 200, -1, -1, -1, -1, -1);
  b.run(120000);
  CHECK(light_adverts(b, 1) == 0);
}

// Each call into the stack fails once, one after the other, from the start until a lamp command was done: the link comes
// up all the same, and the command reaches the lamp.
static void test_every_bluetooth_call_may_fail() {
  int tested = 0;
  for (int n = 1;; n++) {
    Bridges b;
    b.stack.fail_at = n;
    const uint32_t from = g_now;
    bool done = false;
    while (!done && g_now - from < 400000) {
      b.run(1000);
      if (!b.up())
        continue;
      b.stack.cur = 0;
      b.results.clear();
      b.primary.lamp_set(7, true, 200, 255, 0, 0, -1, -1);
      b.run(20000);
      done = std::count(b.results.begin(), b.results.end(), "lamp_set:7:sent") == 1;
    }
    CHECK(done);
    if (!done)
      printf("     call %d (%s) failed: no link or no command afterwards\n", n, b.stack.failed);
    if (b.stack.failed == nullptr)
      break;  // fewer calls than n
    tested++;
  }
  CHECK(tested > 40);
  printf("     %d calls failed, one per run\n", tested);
}

// An automation on the result may give the next command at once, from inside the callback.
static void test_commands_from_inside_a_callback() {
  Bridges b;
  b.run(3000);
  int again = 0;
  b.primary.add_on_result_callback([&](const LinkResult &r) {
    if (r.command == "lamp_set" && r.result == "accepted" && again++ < 20)
      b.primary.lamp_set(again % 3 + 7, true, 100 + again, -1, -1, -1, -1, -1);  // also the same light again
    else if (r.result == "refused" && again++ < 40)
      b.primary.query({21});
  });
  b.stack.cur = 0;
  b.primary.lamp_set(7, true, 100, -1, -1, -1, -1, -1);
  b.run(30000);
  CHECK(again == 21);
  CHECK(std::count_if(b.results.begin(), b.results.end(), [](auto &r) { return r.ends_with(":accepted"); }) == 21);
  b.primary.lamp_set(300, true, 100, -1, -1, -1, -1, -1);  // refused at once: the callback asks for a lamp instead
  b.run(5000);
  CHECK(b.up() && again == 22 && b.results.back().starts_with("query:"));
}

// A callback gives commands while a lost connection clears the ones that were waiting.
static void test_commands_from_a_callback_while_the_link_ends() {
  Bridges b;
  b.run(3000);
  int calls = 0;
  b.primary.add_on_result_callback([&](const LinkResult &) {
    if (calls++ < 50)
      b.primary.lamp_set(8, true, 50, -1, -1, -1, -1, -1);
  });
  b.stack.cur = 0;
  for (int i = 1; i <= 4; i++)
    b.primary.lamp_set(i, true, 100, -1, -1, -1, -1, -1);
  b.stack.reachable = false;
  b.stack.drop_link();
  b.run(60000);
  b.stack.reachable = true;
  b.run(90000);
  CHECK(calls >= 4 && b.up());
}

#include "route_tests.h"

int main() {
  route_tests();
  setvbuf(stdout, nullptr, _IONBF, 0);
  RUN(test_readback_after_a_command);
  RUN(test_readback_and_the_pairing_status);
  RUN(test_no_readback_while_the_command_waits);
  RUN(test_readback_ignores_answers_from_before_a_command);
  RUN(test_a_command_ends_the_secondary_question);
  RUN(test_a_command_ends_the_secondary_older_command);
  RUN(test_a_relayed_command_ends_the_primary_own);
  RUN(test_a_relayed_command_ends_the_primary_group);
  RUN(test_readback_while_the_primary_resends);
  RUN(test_a_resend_leaves_the_secondary_question);
  RUN(test_a_relayed_command_has_few_power_commands);
  RUN(test_readback_now);
  RUN(test_readback_now_before_the_link);
  RUN(test_a_relayed_color_reaches_a_white_entity);
  RUN(test_readback_weak_and_foreign_replies);
  RUN(test_readback_polls_and_names_silent_lamps);
  RUN(test_a_bridge_without_a_key);
  RUN(test_readback_off_does_nothing);
  RUN(test_reports_of_what_the_secondary_heard);
  RUN(test_reports_ignore_answers_from_before_a_command);
  RUN(test_a_command_while_the_question_is_on_its_way);
  RUN(test_no_question_when_the_answer_is_known);
  RUN(test_the_primary_asks_while_the_link_is_down);
  RUN(test_the_secondary_leaves_the_asking_to_the_primary);
  RUN(test_asking_held_on_either_bridge);
  RUN(test_link_comes_up);
  RUN(test_link_advert_content);
  RUN(test_fastcon_frames_are_the_same);
  RUN(test_lamp_set_over_the_link);
#ifdef USE_LIGHT_SHOWS
  RUN(test_lamp_set_tells_a_show);
  RUN(test_reports_beside_a_show);
#endif
  RUN(test_query_over_the_link);
  RUN(test_melk_comes_first);
  RUN(test_attempts_and_backoff);
  RUN(test_backoff_after_a_refusal);
  RUN(test_primary_waits_for_its_own_fastcon);
  RUN(test_reconnect);
  RUN(test_not_a_secondary);
  RUN(test_slow_service_search);
  RUN(test_setup_is_logged_once_per_attempt);
  RUN(test_older_secondary_hangs_up);
  RUN(test_late_connection_is_closed);
  RUN(test_cleanup_ends);
  RUN(test_backoff_after_instant_failures);
  RUN(test_connection_interval);
  RUN(test_end_before_authentication_is_logged);
  RUN(test_cache_survives_a_timeout);
  RUN(test_stranger_at_the_secondary);
  RUN(test_secondary_advert_needs_a_free_slot);
  RUN(test_other_connections_are_not_ours);
  RUN(test_primary_does_not_wait_forever_for_a_scan);
  RUN(test_listens_with_short_pauses_are_one_wait);
  RUN(test_pairing_gets_its_own_wait);
  RUN(test_keys_are_wiped);
  RUN(test_prepared_writes_end_the_connection);
  RUN(test_lost_disconnect_events);
  RUN(test_wifi_pause);
  RUN(test_every_bluetooth_call_may_fail);
  RUN(test_commands_from_inside_a_callback);
  RUN(test_commands_from_a_callback_while_the_link_ends);
  printf("bridge_link glue: %d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
