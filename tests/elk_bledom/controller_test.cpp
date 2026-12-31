// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Host test for ElkBledomController (elk_bledom.cpp) and ElkBledomLight (elk_bledom_light.cpp) against a fake ESP-IDF GATT client,
// a fake ESPHome LightState (tests/elk_bledom/fake/) and a fake clock: connect, frame choice per connection, write
// errors, stay-connected reconnects and backoff, transitions, the MELK scan (passive, refusals, no connects), and
// on_status callbacks that call back into the controller.
#include <cstdio>
#include <string>
#include <vector>
#include "elk_bledom.h"
#include "elk_bledom_light.h"
#include "esphome/core/hal.h"

using namespace esphome;
using namespace esphome::elk_bledom;
typedef std::vector<uint8_t> F;

uint32_t esphome::fake_millis = 1000;
int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

// ---- fake GATT client ----
struct Call {
  std::string kind;  // register, open, close, write, read, search
  uint8_t mac[6]{};
  uint16_t conn{0};
  F data;
  uint32_t at{0};
};
static std::vector<Call> calls;
static esp_err_t register_result = ESP_OK;
static int fail_writes = 0;  // the next N writes return an error ...
static esp_err_t fail_code = ESP_FAIL;  // ... this one (ESP_FAIL = congested, ESP_ERR_INVALID_STATE = no link)

esp_err_t esp_ble_gattc_app_register(uint16_t) {
  calls.push_back({"register"});
  calls.back().at = fake_millis;
  return register_result;
}
esp_err_t esp_ble_gattc_open(esp_gatt_if_t, esp_bd_addr_t bda, esp_ble_addr_type_t, bool) {
  Call c{"open"};
  memcpy(c.mac, bda, 6);
  c.at = fake_millis;
  calls.push_back(c);
  return ESP_OK;
}
esp_err_t esp_ble_gattc_close(esp_gatt_if_t, uint16_t conn) {
  Call c{"close"};
  c.conn = conn;
  c.at = fake_millis;
  calls.push_back(c);
  return ESP_OK;
}
esp_err_t esp_ble_gattc_search_service(esp_gatt_if_t, uint16_t conn, esp_bt_uuid_t *) {
  Call c{"search"};
  c.conn = conn;
  calls.push_back(c);
  return ESP_OK;
}
esp_gatt_status_t esp_ble_gattc_get_char_by_uuid(esp_gatt_if_t, uint16_t, uint16_t, uint16_t, esp_bt_uuid_t,
                                                 esp_gattc_char_elem_t *r, uint16_t *count) {
  r->char_handle = 0x000C;
  *count = 1;
  return ESP_GATT_OK;
}
esp_err_t esp_ble_gattc_write_char(esp_gatt_if_t, uint16_t conn, uint16_t, uint16_t len, uint8_t *v,
                                   esp_gatt_write_type_t, esp_gatt_auth_req_t) {
  if (fail_writes > 0) {
    fail_writes--;
    return fail_code;
  }
  Call c{"write"};
  c.conn = conn;
  c.data.assign(v, v + len);
  c.at = fake_millis;
  calls.push_back(c);
  return ESP_OK;
}
static esp_err_t read_result = ESP_OK;
esp_err_t esp_ble_gattc_read_char(esp_gatt_if_t, uint16_t conn, uint16_t, esp_gatt_auth_req_t) {
  if (read_result != ESP_OK) return read_result;
  Call c{"read"};
  c.conn = conn;
  calls.push_back(c);
  return ESP_OK;
}

// ---- fake GAP scanner (the MELK scan) ----
static esp_ble_scan_params_t scan_params{};
static int scan_param_sets = 0, scan_starts = 0, scan_stops = 0;
static esp_err_t scan_param_result = ESP_OK;
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *p) {
  scan_params = *p;
  scan_param_sets++;
  calls.push_back({"scan_params"});
  return scan_param_result;
}
static esp_err_t scan_start_result = ESP_OK;  // ESP_FAIL: the start call itself fails (test 22)
esp_err_t esp_ble_gap_start_scanning(uint32_t) {
  scan_starts++;
  calls.push_back({"scan_start"});
  return scan_start_result;
}
esp_err_t esp_ble_gap_stop_scanning() {
  scan_stops++;
  calls.push_back({"scan_stop"});
  return ESP_OK;
}

// ---- helpers ----
static const uint8_t A[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x01};
static const uint8_t B[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x02};
static const esp_gatt_if_t IF = 3;
static uint16_t next_conn = 1;
static uint16_t cur_conn = 0;

struct Rig {
  ElkBledomController c;
  std::vector<std::string> statuses;
  explicit Rig(uint32_t idle) {
    calls.clear();
    register_result = ESP_OK;
    fail_writes = 0;
    fail_code = ESP_FAIL;
    c.set_idle_timeout(idle);
    c.set_write_spacing(100);
    c.add_on_status_callback([this](std::string, std::string s) { this->statuses.push_back(s); });
  }
  void run(uint32_t ms) {  // the main loop, every 10 ms
    for (uint32_t t = 0; t < ms; t += 10) {
      fake_millis += 10;
      c.loop();
    }
  }
  void ev(esp_gattc_cb_event_t e, esp_ble_gattc_cb_param_t &p) { c.gattc_event_handler(e, IF, &p); }
  void reg_ok() {
    esp_ble_gattc_cb_param_t p{};
    p.reg.status = ESP_GATT_OK;
    p.reg.app_id = 0x4D4C;
    ev(ESP_GATTC_REG_EVT, p);
  }
  void open_result(const uint8_t mac[6], bool ok) {
    esp_ble_gattc_cb_param_t p{};
    p.open.status = ok ? ESP_GATT_OK : ESP_GATT_ERROR;
    p.open.conn_id = ok ? next_conn : 0;
    memcpy(p.open.remote_bda, mac, 6);
    if (ok) cur_conn = next_conn++;
    ev(ESP_GATTC_OPEN_EVT, p);
  }
  void discover() {
    esp_ble_gattc_cb_param_t p{};
    p.search_res.conn_id = cur_conn;
    p.search_res.start_handle = 1;
    p.search_res.end_handle = 20;
    p.search_res.srvc_id.uuid.len = ESP_UUID_LEN_16;
    p.search_res.srvc_id.uuid.uuid.uuid16 = 0xFFF0;
    ev(ESP_GATTC_SEARCH_RES_EVT, p);
    esp_ble_gattc_cb_param_t q{};
    q.search_cmpl.conn_id = cur_conn;
    ev(ESP_GATTC_SEARCH_CMPL_EVT, q);
  }
  void connect(const uint8_t mac[6]) {
    open_result(mac, true);
    discover();
  }
  void drop() {
    esp_ble_gattc_cb_param_t p{};
    p.disconnect.conn_id = cur_conn;
    p.disconnect.reason = 0x08;
    ev(ESP_GATTC_DISCONNECT_EVT, p);
  }
  // First use: queue a state, register, open, connect and send it.
  void first_connect(const uint8_t mac[6], const ElkBledomSnap &s) {
    c.write_state(mac, true, s);
    run(20);
    reg_ok();
    run(20);
    connect(mac);
    run(400);
  }
  // MELK scan helpers: the stack's confirmations and one advert.
  std::vector<ElkBledomScanSummary> done;
  std::vector<ElkBledomSeen> seen;
  void watch_scan() {
    c.add_on_scan_done_callback([this](const ElkBledomScanSummary &x) { this->done.push_back(x); });
    c.add_on_scan_seen_callback([this](const ElkBledomSeen &x) { this->seen.push_back(x); });
  }
  void gap(esp_gap_ble_cb_event_t e, int status = ESP_BT_STATUS_SUCCESS) {
    esp_ble_gap_cb_param_t p{};
    p.scan_param_cmpl.status = status;
    c.gap_event_handler(e, &p);
  }
  void advert(const uint8_t mac[6], int8_t rssi, const char *name) {
    esphome::esp32_ble::BLEScanResult r{};
    memcpy(r.bda, mac, 6);
    r.rssi = rssi;
    r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
    size_t n = strlen(name);
    r.ble_adv[0] = 2; r.ble_adv[1] = 0x01; r.ble_adv[2] = 0x06;
    r.adv_data_len = 3;
    if (n) {
      r.ble_adv[3] = (uint8_t) (n + 1);
      r.ble_adv[4] = 0x09;
      memcpy(r.ble_adv + 5, name, n);
      r.adv_data_len = (uint8_t) (5 + n);
    }
    c.gap_scan_event_handler(r);
  }
  bool has_status(const char *s) const {
    for (auto &x : this->statuses)
      if (x == s) return true;
    return false;
  }
};

static size_t mark() { return calls.size(); }
static std::vector<F> writes_since(size_t m) {
  std::vector<F> w;
  for (size_t i = m; i < calls.size(); i++)
    if (calls[i].kind == "write") w.push_back(calls[i].data);
  return w;
}
static std::vector<Call> kind_since(size_t m, const char *k) {
  std::vector<Call> v;
  for (size_t i = m; i < calls.size(); i++)
    if (calls[i].kind == k) v.push_back(calls[i]);
  return v;
}
static std::vector<F> full(const ElkBledomSnap &s) {
  return {elk_bledom_frame_power(true), elk_bledom_frame_rgb(s.r, s.g, s.b), elk_bledom_frame_brightness(s.pct)};
}

int main() {
  const ElkBledomSnap red50 = elk_bledom_snap(1, 0, 0, 0.5f, 1), red80 = elk_bledom_snap(1, 0, 0, 0.8f, 1),
                 blue80 = elk_bledom_snap(0, 0, 1, 0.8f, 1), blue50 = elk_bledom_snap(0, 0, 1, 0.5f, 1);

  // 1. Default mode: full state on a new link, then only what changed; a failed write forgets the state (C2).
  {
    Rig r(10000);
    size_t m = mark();
    r.first_connect(A, red50);
    CHECK(kind_since(m, "open").size() == 1);
    CHECK(writes_since(m) == full(red50));
    m = mark();
    r.c.write_state(A, true, red80);
    r.run(300);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_brightness(80)}));
    m = mark();
    r.c.write_state(A, true, blue80);
    r.run(300);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_rgb(0, 0, 255)}));
    // off, then on with another color: power on goes first
    r.c.write_state(A, false, blue80);
    r.run(200);
    m = mark();
    r.c.write_state(A, true, red50);
    r.run(400);
    CHECK(writes_since(m) == full(red50));
    r.c.write_state(A, true, blue80);
    r.run(400);
    // the same state again: full sequence (repairs a lamp changed by its remote or app)
    m = mark();
    r.c.write_state(A, true, blue80);
    r.run(400);
    CHECK(writes_since(m) == full(blue80));
    // a write fails part-way: the next state is sent in full
    m = mark();
    fail_writes = 1;
    r.c.write_state(A, true, red80);   // color only -> fails
    r.run(300);
    CHECK(r.has_status("write_failed"));
    CHECK(kind_since(m, "close").empty());  // default mode keeps the link (the idle timeout closes it)
    m = mark();
    r.c.write_state(A, true, red50);   // vs stale knowledge (blue80) this would be color + brightness
    r.run(400);
    CHECK(writes_since(m) == full(red50));
  }

  // 2. A job interrupted by a drop is planned again on the new link (C7).
  {
    Rig r(10000);
    r.first_connect(A, red50);
    size_t m = mark();
    r.c.write_state(A, true, blue80);  // delta on this link: color, brightness
    r.run(20);                         // color written, brightness waits for the spacing
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_rgb(0, 0, 255)}));
    r.drop();
    CHECK(r.has_status("disconnected"));
    r.run(20);
    CHECK(kind_since(m, "open").size() == 1);  // the kept job retries at once
    m = mark();
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == full(blue80));
  }

  // 3. Stay-connected: reconnect 1 s after a drop of a good link, never at once (C6); failed tries back off
  //    (C3) with one status per try.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    CHECK(kind_since(0, "close").empty());  // never closed for idleness
    size_t m = mark();
    uint32_t t0 = fake_millis;
    r.drop();
    r.run(990);
    CHECK(kind_since(m, "open").empty());
    r.run(30);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, A, 6) == 0 && o[0].at - t0 >= 1000);
    r.statuses.clear();
    m = mark();
    uint32_t t1 = fake_millis;
    r.open_result(A, false);
    CHECK(r.statuses == (std::vector<std::string>{"reconnect_failed"}));
    r.run(1990);
    CHECK(kind_since(m, "open").empty());  // 2 s after the first failure
    r.run(30);
    o = kind_since(m, "open");
    CHECK(o.size() == 1 && o[0].at - t1 >= 2000);
    m = mark();
    t1 = fake_millis;
    r.open_result(A, false);
    r.run(3990);
    CHECK(kind_since(m, "open").empty());  // then 4 s
    r.run(30);
    CHECK(kind_since(m, "open").size() == 1);
    // the lamp answers again: link held, a later drop starts from 1 s
    r.connect(A);
    r.run(31000);
    m = mark();
    r.drop();
    r.run(1020);
    CHECK(kind_since(m, "open").size() == 1);
  }

  // 4. Stay-connected: a lamp that accepts each link and drops it within seconds keeps backing off.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    uint32_t expect[] = {1000, 2000, 4000, 8000};
    for (uint32_t d : expect) {
      size_t m = mark();
      uint32_t t0 = fake_millis;
      r.drop();
      while (kind_since(m, "open").empty() && fake_millis - t0 < 70000) r.run(10);
      auto o = kind_since(m, "open");
      CHECK(o.size() == 1 && o[0].at - t0 >= d && o[0].at - t0 < d + 50);
      r.connect(A);
      r.run(2000);  // held 2 s, then dropped again
    }
  }

  // 5. melk_disconnect ends stay-connected until the next command (C4).
  {
    Rig r(0);
    r.first_connect(A, red50);
    size_t m = mark();
    r.c.disconnect();
    CHECK(kind_since(m, "close").size() == 1);
    r.drop();  // the disconnect it asked for
    r.run(120000);
    CHECK(kind_since(m, "open").empty());
    r.c.write_state(A, true, red80);
    r.run(20);
    CHECK(kind_since(m, "open").size() == 1);
  }

  // 6. A stay-connected reconnect is never retried right away: dropped during discovery (C5) or open failure.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    r.drop();
    r.run(1020);
    size_t m = mark();
    r.open_result(A, true);  // link opens ...
    r.drop();                // ... and drops before discovery ends
    r.run(1500);
    CHECK(kind_since(m, "open").empty());  // backoff (2 s), not a second attempt now
    r.run(600);
    CHECK(kind_since(m, "open").size() == 1);
  }

  // 7. Reconnecting while a command for another lamp is queued.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    size_t m = mark();
    r.drop();
    r.c.write_state(B, true, blue50);  // before the 1 s reconnect to A
    r.run(20);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, B, 6) == 0);  // the real job goes first, no reconnect to A
    m = mark();
    r.connect(B);
    r.run(400);
    CHECK(writes_since(m) == full(blue50));
    // B is now the kept lamp (its link held only 0.4 s, so this drop backs off to 2 s)
    m = mark();
    r.drop();
    r.run(2020);
    o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, B, 6) == 0);
    // a command for A arrives while the keepalive to B is still connecting
    r.c.write_state(A, true, red80);
    m = mark();
    r.connect(B);
    r.run(100);
    CHECK(kind_since(m, "close").size() == 1);  // B is closed for A's job
    r.drop();
    r.run(20);
    o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, A, 6) == 0);
  }

  // 8. melk_disconnect while a reconnect is connecting: the late link is closed and nothing reconnects.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    r.drop();
    r.run(1020);  // keepalive connect to A pending
    size_t m = mark();
    r.c.disconnect();
    CHECK(kind_since(m, "close").empty());  // a pending connect can't be cancelled ...
    r.open_result(A, true);
    CHECK(kind_since(m, "close").size() == 1);  // ... it is closed as soon as it opens
    r.drop();
    r.run(120000);
    CHECK(kind_since(m, "open").empty());
  }

  // 9. BLE disabled and enabled again: stay-connected resumes on the next command, not by itself.
  {
    Rig r(0);
    r.first_connect(A, red50);
    size_t m = mark();
    r.c.ble_before_disabled_event_handler();
    r.run(120000);
    CHECK(kind_since(m, "register").empty() && kind_since(m, "open").empty());
    r.c.write_state(A, true, red80);
    r.run(20);
    CHECK(kind_since(m, "register").size() == 1);
    r.reg_ok();
    r.run(20);
    CHECK(kind_since(m, "open").size() == 1);
    m = mark();
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == full(red80));  // new link: full state
  }

  // 10. Stay-connected: a write error that means "no link" closes the link at once (it may be dead without a
  //     disconnect event); congestion closes it only after 3 errors in a row. Default mode does the same (test 27).
  {
    Rig r(0);
    r.first_connect(A, red50);
    size_t m = mark();
    fail_writes = 1;
    fail_code = ESP_ERR_INVALID_STATE;
    r.c.write_state(A, true, red80);
    r.run(50);
    CHECK(r.has_status("write_failed"));
    CHECK(kind_since(m, "close").size() == 1);
    r.drop();
    r.run(1020);
    CHECK(kind_since(m, "open").size() == 1);  // reconnects
  }
  {
    Rig r(0);
    r.first_connect(A, red50);
    size_t m = mark();
    const ElkBledomSnap steps[] = {red80, blue80, blue50, red80};
    fail_code = ESP_FAIL;
    // congested twice, then a write gets through: the count starts over
    for (int i = 0; i < 2; i++) {
      fail_writes = 1;
      r.c.write_state(A, true, steps[i]);
      r.run(300);
    }
    r.c.write_state(A, true, steps[2]);
    r.run(400);
    CHECK(kind_since(m, "close").empty() && !writes_since(m).empty());
    // congested three times in a row: closed
    for (int i = 0; i < 3; i++) {
      fail_writes = 1;
      r.c.write_state(A, true, steps[(i + 3) % 4]);
      r.run(300);
      CHECK(kind_since(m, "close").size() == (i < 2 ? 0u : 1u));
    }
  }

  // 11. A failure of several queued jobs for the kept lamp counts one backoff step.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    r.c.ble_before_disabled_event_handler();
    register_result = ESP_FAIL;
    for (int i = 0; i < 3; i++) r.c.write("BE:28:4A:00:00:01", "7E 04 01 32 01 FF FF 00 EF");
    r.run(20);
    CHECK(r.has_status("register_failed"));
    register_result = ESP_OK;
    r.run(31000);
    r.c.write_state(A, true, red80);
    r.run(20);
    r.reg_ok();
    r.run(20);
    r.connect(A);
    r.run(2000);
    size_t m = mark();
    uint32_t t0 = fake_millis;
    r.drop();  // short link: failures 1 -> 2, so 4 s (3 counts would give 16 s)
    while (kind_since(m, "open").empty() && fake_millis - t0 < 70000) r.run(10);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && o[0].at - t0 >= 4000 && o[0].at - t0 < 4100);
  }

  // 12. N4: the kept lamp changes after a long backoff; the new lamp starts with a clean count.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    r.drop();
    for (int i = 0; i < 5; i++) {  // A fails 5 times (backoff grows to 32 s)
      size_t m = mark();
      while (kind_since(m, "open").empty()) r.run(10);
      r.open_result(A, false);
    }
    size_t m = mark();
    r.c.write_state(B, true, blue50);
    r.run(20);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, B, 6) == 0);
    r.connect(B);
    r.run(2000);
    m = mark();
    uint32_t t0 = fake_millis;
    r.drop();  // B held 2 s: its first short drop backs off 2 s, not A's 60 s
    while (kind_since(m, "open").empty() && fake_millis - t0 < 70000) r.run(10);
    o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, B, 6) == 0 && o[0].at - t0 >= 2000 && o[0].at - t0 < 2050);
  }

  // 13. N9: another lamp's link dropping during discovery adds no backoff step to the kept lamp.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(60000);
    size_t m = mark();
    r.c.write_state(B, true, blue50);
    r.run(20);
    CHECK(kind_since(m, "close").size() == 1);  // A closed for B
    r.drop();                                   // the close A asked for
    r.run(20);
    for (int i = 0; i < 2; i++) {               // B opens and drops before discovery, twice: gave up
      r.open_result(B, true);
      r.drop();
      r.run(20);
    }
    CHECK(r.has_status("gave_up"));
    m = mark();
    uint32_t t0 = fake_millis;
    while (kind_since(m, "open").empty() && fake_millis - t0 < 70000) r.run(10);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, A, 6) == 0 && o[0].at - t0 < 1000);  // A: still the 1 s step
  }

  // 14. Transitions through ElkBledomLight::write_state (elk_bledom_light.cpp) into the controller.
  {
    Rig r(10000);
    light::LightState ls;
    ElkBledomLight light;
    ls.output = &light;
    light.set_controller(&r.c);
    light.set_mac("BE:28:4A:00:00:01");
    auto set = [&](bool on, float red, float blue, float bri, bool transformer) {
      ls.current_values.on = on;
      ls.current_values.red = red;
      ls.current_values.green = 0;
      ls.current_values.blue = blue;
      ls.current_values.brightness = bri;
      ls.transformer_active = transformer;
      light.write_state(&ls);
    };
    size_t m = mark();
    set(true, 1, 0, 0.5f, false);  // boot restore: never commands the lamp
    r.run(100);
    CHECK(kind_since(m, "register").empty());
    set(true, 1, 0, 0.5f, false);  // a command: full state on a new link
    r.run(20);
    r.reg_ok();
    r.run(20);
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == full(red50));
    // a 1% fade over 2 s at 16 ms steps: one brightness frame, no power frame, nothing at its end
    m = mark();
    for (int i = 1; i <= 125; i++) {
      set(true, 1, 0, 0.50f + 0.01f * i / 125.0f, true);
      r.run(16);
    }
    set(true, 1, 0, 0.51f, false);
    r.run(400);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_brightness(51)}));
    // L-1: the step that reaches the target fails: the transition's final write repairs the lamp
    m = mark();
    ElkBledomSnap last = elk_bledom_snap(1, 0, 0, 0.51f, 1);
    for (int i = 1; i <= 125; i++) {  // 0.51 -> 0.52
      float b = 0.51f + 0.01f * i / 125.0f;
      ElkBledomSnap s = elk_bledom_snap(1, 0, 0, b, 1);
      if (!(s == last)) fail_writes = 1;  // the one changed step fails
      last = s;
      set(true, 1, 0, b, true);
      r.run(16);
    }
    CHECK(r.has_status("write_failed"));
    CHECK(writes_since(m).empty());
    set(true, 1, 0, 0.52f, false);
    r.run(400);
    CHECK(writes_since(m) == full(elk_bledom_snap(1, 0, 0, 0.52f, 1)));  // state unknown after the failure: full
    // a repeat command with a transition: nothing while it runs, the full state once at its end
    m = mark();
    for (int i = 0; i < 60; i++) {
      set(true, 1, 0, 0.52f, true);
      r.run(16);
    }
    CHECK(writes_since(m).empty());
    set(true, 1, 0, 0.52f, false);
    r.run(400);
    CHECK(writes_since(m) == full(elk_bledom_snap(1, 0, 0, 0.52f, 1)));
    // a repeat command without a transition: full state at once
    m = mark();
    set(true, 1, 0, 0.52f, false);
    r.run(400);
    CHECK(writes_since(m) == full(elk_bledom_snap(1, 0, 0, 0.52f, 1)));
    // L1: during a transition, a write that only switches off (same color and brightness) is not a repeat
    m = mark();
    set(false, 1, 0, 0.52f, true);
    r.run(200);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_power(false)}));
  }

  // 15. W4: the in-a-row write error count starts over on a new link.
  {
    Rig r(0);
    r.first_connect(A, red50);
    r.run(31000);  // a good link, so its drop reconnects after 1 s
    const ElkBledomSnap steps[] = {red80, blue80, blue50, red80, blue80};
    fail_code = ESP_FAIL;
    for (int i = 0; i < 2; i++) {  // two congestion errors on the first link
      fail_writes = 1;
      r.c.write_state(A, true, steps[i]);
      r.run(300);
    }
    size_t m = mark();
    r.drop();
    r.run(1020);
    CHECK(kind_since(m, "open").size() == 1);
    r.connect(A);
    r.run(400);
    m = mark();
    for (int i = 0; i < 3; i++) {  // the new link closes only on its own third error
      fail_writes = 1;
      r.c.write_state(A, true, steps[i + 2]);
      r.run(300);
      CHECK(kind_since(m, "close").size() == (i < 2 ? 0u : 1u));
    }
  }

  // 16. MELK scan: passive parameters, starts on the stack's confirmation, counts adverts only while scanning,
  // reports one lamp per loop pass, then the summary; sends nothing (no GATT calls, no scan requests).
  {
    Rig r(10000);
    r.watch_scan();
    scan_param_sets = scan_starts = scan_stops = 0;
    size_t m = mark();
    r.advert(A, -50, "MELK-OA21 01");  // before the scan: ignored
    r.c.scan(3);
    CHECK(scan_param_sets == 1 && scan_starts == 0);
    CHECK(scan_params.scan_type == BLE_SCAN_TYPE_PASSIVE);  // passive: no scan requests on air
    CHECK(scan_params.scan_duplicate == BLE_SCAN_DUPLICATE_DISABLE);  // every advert is a sample
    CHECK(scan_params.scan_interval == 0x50 && scan_params.scan_window == 0x28);
    CHECK(r.c.scan_running());
    r.advert(A, -50, "MELK-OA21 01");  // parameters not confirmed yet: ignored
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    CHECK(scan_starts == 1);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);  // a second confirmation does not start it again
    CHECK(scan_starts == 1);
    r.gap(ESP_GAP_BLE_SCAN_START_COMPLETE_EVT);
    r.advert(A, -60, "MELK-OA21 01");
    r.advert(A, -70, "");
    r.advert(B, -80, "");                  // MELK block, no name heard
    const uint8_t X[6] = {0x12, 0x34, 0x56, 0x00, 0x00, 0x01};
    r.advert(X, -40, "Phone");
    r.advert(X, -41, "MELKO");             // a name starting with MELK counts, whatever the address
    r.run(2900);
    CHECK(r.c.scan_running() && scan_stops == 0);
    int steps = 0;
    while (r.c.scan_running() && steps++ < 30) r.run(10);
    CHECK(steps >= 9 && steps <= 11);                // stopped at 3 s after the confirmation
    CHECK(!r.c.scan_running() && scan_stops == 1);
    r.advert(A, -30, "MELK-OA21 01");                // after the scan: ignored
    CHECK(r.done.empty() && r.seen.empty());
    r.run(10);
    CHECK(r.seen.size() == 1 && r.done.empty());  // one lamp per loop pass
    r.run(20);
    CHECK(r.seen.size() == 3 && r.done.empty());  // the summary comes on the pass after the last lamp
    r.run(10);
    CHECK(r.seen.size() == 3 && r.done.size() == 1);
    CHECK(r.seen[0].address() == "BE:28:4A:00:00:01" && r.seen[0].name_str() == "MELK-OA21 01");
    CHECK(r.seen[0].count == 2 && r.seen[0].rssi_min == -70 && r.seen[0].rssi_max == -60 && r.seen[0].rssi_avg_str() == "-65.0");
    CHECK(r.seen[1].match_str() == "oui" && r.seen[1].count == 1);
    CHECK(r.seen[2].name_str() == "MELKO");
    const ElkBledomScanSummary &d = r.done[0];
    CHECK(d.status == "done" && d.reason.empty() && d.seconds == 3 && d.lamps == 3 && d.adverts == 4 && d.others == 1 &&
          d.dropped == 0);
    // nothing but the scanner was touched: no register, open, write, read
    for (size_t i = m; i < calls.size(); i++)
      CHECK(calls[i].kind == "scan_params" || calls[i].kind == "scan_start" || calls[i].kind == "scan_stop");
    // a second scan starts clean
    r.c.scan(1);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    r.run(1100);
    r.run(50);
    CHECK(r.done.size() == 2 && r.done[1].lamps == 0 && r.seen.size() == 3);
  }

  // 17. MELK scan refusals: bad seconds, already running, another component's scan, a connect being set up.
  // A refused scan touches nothing and reports status "refused" with the reason.
  {
    Rig r(10000);
    r.watch_scan();
    scan_param_sets = 0;
    r.c.scan(0);
    r.c.scan(31);
    r.c.scan(-5);
    CHECK(scan_param_sets == 0 && r.done.size() == 3);
    CHECK(r.done[0].status == "refused" && r.done[0].reason == "seconds must be 1 to 30");
    r.c.scan(30);  // the bounds themselves are fine
    CHECK(scan_param_sets == 1);
    r.c.scan(1);
    CHECK(scan_param_sets == 1 && r.done.back().reason == "a MELK scan is already running");
    // REPORTING (scanner already stopped) still counts as running for a new scan
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    r.advert(A, -60, "MELK-OA21 01");
    r.run(30000);
    r.c.scan(1);
    CHECK(scan_param_sets == 1 && r.done.back().status == "refused");
    r.run(100);
    CHECK(r.done.back().status == "done");

    // another component's scan (FastCon pairing/listen)
    const char *busy = "a FastCon listen is running";
    r.c.set_other_scan_busy([&busy]() -> const char * { return busy; });
    size_t n = r.done.size();
    r.c.scan(5);
    CHECK(scan_param_sets == 1 && r.done.size() == n + 1 && r.done.back().status == "refused" &&
          r.done.back().reason == "a FastCon listen is running");
    busy = nullptr;
    r.c.scan(5);
    CHECK(scan_param_sets == 2 && r.c.scan_running());
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    r.run(5200);
  }
  {
    // a connect in progress refuses the scan; a held link does not
    Rig r(10000);
    r.watch_scan();
    scan_param_sets = 0;
    r.c.write_state(A, true, red50);
    r.run(20);
    r.reg_ok();
    r.run(20);  // CONNECTING
    r.c.scan(5);
    CHECK(scan_param_sets == 0 && r.done.back().reason == "a MELK connection is being set up");
    r.open_result(A, true);  // DISCOVERING
    r.c.scan(5);
    CHECK(scan_param_sets == 0);
    r.discover();
    r.run(400);  // READY, state written
    r.c.scan(5);
    CHECK(scan_param_sets == 1 && r.c.scan_running());
    // while scanning, the connected lamp is still written
    size_t m = mark();
    r.c.write_state(A, true, red80);
    r.run(300);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_brightness(80)}));
    // ... but a job for another lamp waits: the link is closed, and no new connect opens until the scan ends
    r.c.write_state(B, true, red50);
    r.run(200);
    r.drop();
    r.run(1000);
    CHECK(kind_since(m, "open").empty());
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);  // the scan's own clock starts here
    r.run(4900);
    CHECK(kind_since(m, "open").empty() && r.c.scan_running());
    r.run(200);
    CHECK(!r.c.scan_running());
    r.run(50);
    CHECK(kind_since(m, "open").size() == 1);  // B's job connects once the scanner is free
  }
  {
    // stay-connected: a reconnect after a drop waits for the scan too
    Rig r(0);
    r.watch_scan();
    r.first_connect(A, red50);
    r.run(31000);
    r.c.scan(2);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    size_t m = mark();
    r.drop();
    r.run(1500);  // the reconnect is due after 1 s, but the scanner is ours
    CHECK(kind_since(m, "open").empty());
    r.run(600);
    r.run(50);
    CHECK(kind_since(m, "open").size() == 1);
  }

  // 18. MELK scan failures: parameters refused (at once or by the stack), no confirmation, scan start error.
  {
    Rig r(10000);
    r.watch_scan();
    scan_starts = scan_stops = 0;
    scan_param_result = ESP_FAIL;
    r.c.scan(5);
    scan_param_result = ESP_OK;
    CHECK(!r.c.scan_running() && r.done.back().status == "failed");
    r.c.scan(5);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, 1);
    CHECK(!r.c.scan_running() && r.done.back().status == "failed" && scan_starts == 0 && scan_stops == 1);
    r.c.scan(5);
    r.run(2100);  // the stack never confirmed
    CHECK(!r.c.scan_running() && r.done.back().reason == "the stack did not confirm the scan" && scan_stops == 2);
    r.c.scan(5);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    r.gap(ESP_GAP_BLE_SCAN_START_COMPLETE_EVT, 1);
    CHECK(!r.c.scan_running() && r.done.back().reason == "scan did not start" && scan_stops == 3);
    // Bluetooth going down ends a scan
    r.c.scan(5);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    r.c.ble_before_disabled_event_handler();
    CHECK(!r.c.scan_running() && r.done.back().reason == "Bluetooth was disabled");
    // a confirmation that arrives when no MELK scan waits for one (e.g. FastCon's) starts nothing
    int before = scan_starts;
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    CHECK(scan_starts == before);
  }

  // 19. MELK scan table bound through the controller: 16 lamps reported, the rest counted as dropped.
  {
    Rig r(10000);
    r.watch_scan();
    r.c.scan(1);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    for (int i = 0; i < 20; i++) {
      uint8_t mac[6] = {0xBE, 0x28, 0x4A, 0x00, 0x02, (uint8_t) i};
      r.advert(mac, -70, "MELK-OA21");
    }
    r.run(1100);
    r.run(300);
    CHECK(r.seen.size() == 16 && r.done.size() == 1 && r.done[0].lamps == 16 && r.done[0].dropped == 4);
  }


  // 20. A disconnect in progress refuses the scan too (DISCONNECTING owns the link, like a connect being set up).
  {
    Rig r(10000);
    r.watch_scan();
    r.first_connect(A, red50);
    scan_param_sets = 0;
    r.c.disconnect();
    r.run(10);  // DISCONNECTING, no DISCONNECT_EVT yet
    r.c.scan(5);
    CHECK(scan_param_sets == 0 && !r.done.empty() && r.done.back().status == "refused");
  }

  // 21. Only advert results count: another scan event (e.g. inquiry complete) is ignored, even for a MELK-block
  // address.
  {
    Rig r(10000);
    r.watch_scan();
    r.c.scan(1);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    esphome::esp32_ble::BLEScanResult e{};
    memcpy(e.bda, A, 6);
    e.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT + 1;
    r.c.gap_scan_event_handler(e);
    r.run(1100);
    r.run(100);
    CHECK(r.done.size() == 1 && r.done[0].lamps == 0 && r.done[0].adverts == 0 && r.done[0].others == 0);
    CHECK(r.seen.empty());
  }

  // 22. The start call failing at once (not via SCAN_START_COMPLETE): failed, nothing left running.
  {
    Rig r(10000);
    r.watch_scan();
    scan_start_result = ESP_FAIL;
    r.c.scan(5);
    r.gap(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT);
    scan_start_result = ESP_OK;
    CHECK(!r.c.scan_running() && r.done.size() == 1 && r.done.back().status == "failed" &&
          r.done.back().reason == "scan did not start");
  }

  // 23. allow_persistent_commands: by default raw writes carry only live commands (allowlist); stored settings (0x21,
  // 0x81), clock sync (0x83), unknown commands and 21-byte AA..55 frames refuse the whole request: nothing is sent.
  {
    const char *pixel = "7E 07 21 35 00 00 FF 00 EF", *wire = "7E 06 81 01 02 03 FF 00 EF",
               *clock = "7E 07 83 0C 00 00 00 FF EF", *unknown = "7E 04 99 00 00 00 FF 00 EF",
               *color = "7E 07 05 03 FF 00 00 10 EF", *power = "7E 04 04 F0 00 01 FF 00 EF",
               *enc = "AA 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 55";
    const std::string mixed = std::string(power) + ";" + color + ";" + wire;
    auto sent = [](Rig &r, const std::string &hex) {
      size_t m = mark();
      r.c.write("BE:28:4A:00:00:01", hex);
      r.run(1000);
      return writes_since(m);
    };
    Rig r(10000);
    r.first_connect(A, red50);
    for (const std::string &hex : {std::string(pixel), std::string(wire), std::string(clock), std::string(unknown),
                                   std::string(color) + ";" + unknown, mixed, std::string(enc),
                                   std::string("7e0421350000ff00ef")}) {
      r.statuses.clear();
      CHECK(sent(r, hex).empty());
      CHECK(r.statuses == (std::vector<std::string>{"refused_persistent"}));
    }
    // ordinary frames and scene DIY data (whose byte 2 can be 0x21 / 0x81) are not affected
    r.statuses.clear();
    CHECK(sent(r, std::string(power) + ";" + color) == (std::vector<F>{
        {0x7E,0x04,0x04,0xF0,0x00,0x01,0xFF,0x00,0xEF}, {0x7E,0x07,0x05,0x03,0xFF,0x00,0x00,0x10,0xEF}}));
    CHECK(sent(r, "7E 33 21 81 00 21 81 00 01").size() == 1);
    CHECK(!r.has_status("refused_persistent"));
    // the light platform's own frames never pass through the gate
    size_t m = mark();
    r.c.write_state(A, true, blue80);
    r.run(400);
    CHECK(!writes_since(m).empty() && !r.has_status("refused_persistent"));

    // allow_persistent_commands: true sends them as asked
    Rig a(10000);
    a.c.set_allow_persistent_commands(true);
    a.first_connect(A, red50);
    CHECK(sent(a, pixel) == (std::vector<F>{{0x7E,0x07,0x21,0x35,0x00,0x00,0xFF,0x00,0xEF}}));
    CHECK(sent(a, wire) == (std::vector<F>{{0x7E,0x06,0x81,0x01,0x02,0x03,0xFF,0x00,0xEF}}));
    CHECK(sent(a, mixed).size() == 3);
    CHECK(sent(a, clock).size() == 1 && sent(a, unknown).size() == 1);
    CHECK(sent(a, enc).size() == 1 && !a.has_status("refused_persistent"));
  }

  // 24. An on_status callback may disconnect: on every status of a normal command, a failed connect and a drop. The
  // controller must keep working afterwards.
  for (const char *at : {"connecting", "connected", "written", "connect_failed", "disconnected"}) {
    for (uint32_t idle : {0u, 10000u}) {
      Rig r(idle);
      bool armed = true;
      int hits = 0;
      r.c.add_on_status_callback([&](std::string, std::string s) {
        if (!armed || s != at) return;
        hits++;
        r.c.disconnect();
      });
      r.c.write_state(A, true, red50);
      r.c.write_state(B, true, blue50);  // a second job behind it: disconnect drops both
      r.run(20);
      r.reg_ok();
      r.run(20);
      if (strcmp(at, "connect_failed") == 0) r.open_result(A, false);
      else r.open_result(A, true);
      r.discover();
      if (strcmp(at, "disconnected") != 0) r.run(400);
      r.drop();
      r.run(6000);  // past the disconnect guard
      CHECK(hits == 1);
      armed = false;
      size_t m = mark();
      r.run(70000);
      CHECK(kind_since(m, "open").empty());  // disconnected: nothing left to do
      r.c.write_state(A, true, red80);
      r.run(20);
      CHECK(kind_since(m, "open").size() == 1);
      r.connect(A);
      r.run(400);
      CHECK(writes_since(m) == full(red80));
    }
  }

  // 25. An on_status automation that re-sends on every failure: the main loop is never held up, and the re-sent
  // command is not lost. The callback stops by itself after 1000 so that a failing run ends.
  {
    Rig r(10000);
    int n = 0;
    r.c.add_on_status_callback([&](std::string, std::string s) {
      if (s == "register_failed" && ++n < 1000) r.c.write("BE:28:4A:00:00:01", "7E 04 01 32 01 FF FF 00 EF");
    });
    register_result = ESP_FAIL;
    r.c.write("BE:28:4A:00:00:01", "7E 04 01 32 01 FF FF 00 EF");
    r.run(1000);
    CHECK(n == 1);  // the next try waits for the register backoff (30 s)
    r.run(30000);
    CHECK(n == 2);
    register_result = ESP_OK;
    r.run(30000);
    r.reg_ok();
    r.run(20);
    size_t m = mark();
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == (std::vector<F>{elk_bledom_frame_brightness(50)}));
  }
  {
    Rig r(10000);  // refused at once: one answer per call, not a call inside a call
    int n = 0, depth = 0, deepest = 0;
    r.c.add_on_status_callback([&](std::string mac, std::string s) {
      if ((s != "bad_input" && s != "bad_mac") || ++n >= 1000) return;
      if (++depth > deepest) deepest = depth;
      r.c.write(mac, "nonsense");
      depth--;
    });
    r.c.write("BE:28:4A:00:00:01", "nonsense");
    CHECK(n == 1 && deepest == 1);
    r.run(100);
    CHECK(n == 11 && deepest == 1);
    r.c.write("not a mac", "nonsense");
    CHECK(deepest == 1);
  }
  {
    Rig r(10000);  // a light state queued from "gave_up" gets its own connect
    int n = 0;
    r.c.add_on_status_callback([&](std::string, std::string s) {
      if (s == "gave_up" && n++ == 0) r.c.write_state(A, true, blue80);
    });
    r.c.write_state(A, true, red50);
    r.run(20);
    r.reg_ok();
    r.run(20);
    r.open_result(A, false);
    r.run(20);
    r.open_result(A, false);
    r.run(50);
    CHECK(n == 1 && kind_since(0, "open").size() == 3);
    r.connect(A);
    size_t m = mark();
    r.run(400);
    CHECK(writes_since(m) == full(blue80));
  }
  {
    Rig r(10000);  // statuses keep their order and their lamp
    std::vector<std::string> got;
    r.c.add_on_status_callback([&](std::string mac, std::string s) { got.push_back(mac.substr(16) + s); });
    r.c.write_state(A, true, red50);
    r.c.write_state(B, true, blue50);
    register_result = ESP_FAIL;
    r.run(10);
    CHECK(got == (std::vector<std::string>{"1register_failed", "2register_failed"}));
  }

  // 26. An unreachable lamp that keeps getting commands does not block another lamp: it waits for one attempt at most.
  // Dropping each link before discovery ends counts as unreachable too.
  for (bool opens_then_drops : {false, true}) {
    Rig r(10000);
    r.c.write_state(A, true, red50);
    r.run(20);
    r.reg_ok();
    r.run(20);
    CHECK(kind_since(0, "open").size() == 1);
    r.c.write_state(B, true, blue50);
    r.c.write("BE:28:4A:00:00:02", "7E 04 01 32 01 FF FF 00 EF");
    int a_opens = 1;
    bool b_open = false;
    for (int i = 0; i < 10 && !b_open; i++) {
      r.run(1000);
      r.c.write_state(A, true, (i & 1) ? red50 : blue80);  // a fresh command, a fresh connect budget
      size_t m = mark();
      r.open_result(A, opens_then_drops);
      if (opens_then_drops) r.drop();
      r.run(20);
      auto o = kind_since(m, "open");
      CHECK(o.size() == 1);
      if (!o.empty() && memcmp(o[0].mac, B, 6) == 0) b_open = true;
      else a_opens++;
    }
    CHECK(b_open && a_opens == 1);
    if (!b_open) continue;
    size_t m = mark();
    r.connect(B);
    r.run(600);
    auto want = full(blue50);
    want.push_back(elk_bledom_frame_brightness(50));
    CHECK(writes_since(m) == want);  // both of B's jobs, in order
    r.drop();
    r.run(20);
    auto o = kind_since(m, "open");
    CHECK(o.size() == 1 && memcmp(o[0].mac, A, 6) == 0);  // then A's newest state gets its next try
    m = mark();
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == full(blue80));
  }

  // 27. Default mode: a dead link (no disconnect event) is closed on the first failed call although commands keep
  // coming; the next command opens a new one. Same for a read, and for congestion that lasts 3 calls.
  {
    Rig r(10000);
    r.first_connect(A, red50);
    size_t m = mark();
    fail_writes = 1000000;
    fail_code = ESP_ERR_INVALID_STATE;
    r.c.write_state(A, true, red80);
    r.run(50);
    CHECK(kind_since(m, "close").size() == 1);
    for (int i = 0; i < 3 && kind_since(m, "open").empty(); i++) {
      r.c.write_state(A, true, blue80);
      r.run(5000);
    }
    CHECK(kind_since(m, "open").size() == 1);  // after the 5 s disconnect guard
    fail_writes = 0;
    m = mark();
    r.connect(A);
    r.run(400);
    CHECK(writes_since(m) == full(blue80));
    m = mark();
    read_result = ESP_ERR_INVALID_STATE;
    r.c.read("BE:28:4A:00:00:01");
    r.run(200);
    read_result = ESP_OK;
    CHECK(r.has_status("read_failed") && kind_since(m, "close").size() == 1);
  }
  {
    Rig r(10000);
    r.first_connect(A, red50);
    size_t m = mark();
    fail_code = ESP_FAIL;
    for (int i = 0; i < 3; i++) {
      fail_writes = 1;
      r.c.write_state(A, true, i & 1 ? red50 : blue80);
      r.run(300);
      CHECK(kind_since(m, "close").size() == (i < 2 ? 0u : 1u));
    }
  }
  printf(fails ? "FAILED %d\n" : "controller: all ok\n", fails);
  return fails;
}
