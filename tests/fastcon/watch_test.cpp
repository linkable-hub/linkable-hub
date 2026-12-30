// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the pairing watch (fastcon_watch.cpp): counts only foreign pairing traffic, only when not
// pairing, sends nothing, reports at most every 30 s.
#include <array>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;

static int adverts_sent = 0;
static std::vector<uint8_t> cur_adv;
static std::vector<std::vector<uint8_t>> aired;  // advert data after the company ID, as put on air
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur_adv.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { adverts_sent++; aired.push_back(cur_adv); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
static esp_ble_scan_params_t last_params{};
static int scan_param_sets = 0;
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *p) { last_params = *p; scan_param_sets++; return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

// Manufacturer-data advert (company 0xfff0) carrying a 16-byte old-protocol frame of header type `type`.
// `seq` changes the frame (a sender's next frame); the same seq is the same frame repeated.
static esp32_ble::BLEScanResult advert(uint8_t type, bool new_protocol = false, uint8_t seq = 0) {
  esp32_ble::BLEScanResult r{};
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  std::vector<uint8_t> frame(new_protocol ? 24 : 16, 0x33);
  size_t at = 0;
  if (new_protocol) { frame[0] = 0xa5; frame[1] = 0x5a; at = 2; }
  frame[at] = static_cast<uint8_t>((type << 4) ^ DEFAULT_ENCRYPT_KEY[0]);
  frame[at + 1] = seq;
  r.ble_adv[0] = static_cast<uint8_t>(3 + frame.size());
  r.ble_adv[1] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
  r.ble_adv[2] = 0xf0;
  r.ble_adv[3] = 0xff;
  memcpy(r.ble_adv + 4, frame.data(), frame.size());
  r.adv_data_len = static_cast<uint8_t>(4 + frame.size());
  return r;
}

int main() {
  FastconController c;
  c.set_mesh_key({1, 2, 3, 4});
  uint32_t calls = 0, req = 0, ans = 0, rep = 0;
  c.add_on_pairing_seen_callback([&](uint32_t r, uint32_t a, uint32_t p) { calls++; req = r; ans = a; rep = p; });

  // Off by default: nothing counted.
  auto a0 = advert(0);
  c.gap_scan_event_handler(a0);
  CHECK(c.watch_requests_ == 0, "watch off: nothing counted");

  c.set_pairing_watch(true);
  g_now = 1000;
  c.loop();
  CHECK(c.scanning_, "watch starts a scan when not pairing");
  CHECK(last_params.scan_interval == 320 && last_params.scan_window == 16,
        "watch scan is light: 10 ms window every 200 ms");
  // A sender repeats each frame many times: identical frames are counted once per window.
  for (int k = 0; k < 5; k++) c.gap_scan_event_handler(a0);
  auto a0b = advert(0, false, 1);
  c.gap_scan_event_handler(a0b);
  c.gap_scan_event_handler(a0b);
  auto a1 = advert(1), a2 = advert(2), a5 = advert(5), n0 = advert(0, true);
  c.gap_scan_event_handler(a1);
  c.gap_scan_event_handler(a2);
  c.gap_scan_event_handler(a5);
  c.gap_scan_event_handler(n0);
  c.gap_scan_event_handler(n0);
  g_now = 2000;
  c.loop();
  CHECK(calls == 1 && req == 3 && ans == 1 && rep == 1,
        "first report: 3 distinct requests (incl. new protocol), 1 answer, 1 reply; repeats and control frames ignored");

  auto a0c = advert(0, false, 2);
  c.gap_scan_event_handler(a0c);
  g_now = 10000;
  c.loop();
  CHECK(calls == 1, "no second report within 30 s");
  g_now = 33000;
  c.gap_scan_event_handler(a0);  // the same frame again, in a new window: counted
  c.loop();
  CHECK(calls == 2 && req == 2 && ans == 0, "next report after 30 s carries only the new traffic");
  g_now = 70000;
  c.loop();
  CHECK(calls == 2, "no report without new traffic");

  // Bounded memory: many distinct frames are all counted, the ring of hashes stays at its size.
  const uint32_t before = c.watch_requests_.load();
  g_now = 71000;
  for (int k = 0; k < 100; k++) {
    auto f = advert(0, false, static_cast<uint8_t>(10 + k));
    c.gap_scan_event_handler(f);
  }
  CHECK(c.watch_requests_.load() - before == 100 && c.watch_seen_count_ == FastconController::WATCH_SEEN,
        "100 distinct frames counted, at most 32 hashes kept");

  // A scan that went quiet is started again.
  const int sets = scan_param_sets;
  const uint32_t restarts = c.watch_scan_restarts_;
  g_now = 71000 + FastconController::WATCH_SCAN_CHECK_MS + 1;
  c.loop();  // adverts were heard since the last check: nothing to do
  CHECK(scan_param_sets == sets, "scan alive: not restarted");
  g_now += FastconController::WATCH_SCAN_CHECK_MS + 1;
  c.loop();  // nothing heard for 15 s
  CHECK(scan_param_sets == sets + 1 && c.watch_scan_restarts_ == restarts + 1 && c.scanning_ && c.scan_light_,
        "silent scan restarted with the light settings");

  // While this bridge pairs, its own traffic is not counted by the watch, and pairing scans at its own duty.
  g_now = 200000;
  c.loop();
  const uint32_t req_before = c.watch_requests_.load();
  c.start_pairing({}, 5, "");
  CHECK(last_params.scan_interval == 0x50 && last_params.scan_window == 0x28, "pairing scans at 50%");
  auto a0d = advert(0, false, 200);
  c.gap_scan_event_handler(a0d);
  CHECK(c.watch_requests_ == req_before, "nothing counted while pairing");
  c.stop_pairing();
  CHECK(!c.scanning_, "pairing stop ends the scan");
  g_now = 201000;
  c.loop();
  CHECK(c.scanning_ && last_params.scan_interval == 320, "watch scan restarted after pairing, light again");

  // The watch itself never advertises.
  FastconController quiet;
  quiet.set_mesh_key({1, 2, 3, 4});
  quiet.set_pairing_watch(true);
  adverts_sent = 0;
  for (int t = 0; t < 50; t++) {
    g_now = 100000 + t * 100;
    quiet.gap_scan_event_handler(a0);
    quiet.loop();
  }
  CHECK(adverts_sent == 0, "watch sends nothing");

  // A lamp relaying one of our own long frames (a status query as diag_long_frame_ builds it) is not pairing
  // traffic, though its whitened header reads as a discovery answer.
  {
    FastconController w;
    w.set_mesh_key({1, 2, 3, 4});
    w.set_pairing_watch(true);
    std::vector<uint8_t> payload(18, 0);
    payload[1] = 0x40; payload[4] = 17; payload[5] = 0x01;
    const auto own = w.diag_long_frame_(w.diag_body_(5, payload));
    esp32_ble::BLEScanResult r{};
    r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
    r.ble_adv[0] = static_cast<uint8_t>(3 + own.size());
    r.ble_adv[1] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
    r.ble_adv[2] = 0xf0;
    r.ble_adv[3] = 0xff;
    memcpy(r.ble_adv + 4, own.data(), own.size());
    r.adv_data_len = static_cast<uint8_t>(4 + own.size());
    g_now = 300000;
    w.loop();
    w.gap_scan_event_handler(r);
    CHECK(w.watch_requests_ == 0 && w.watch_answers_ == 0 && w.watch_replies_ == 0,
          "watch: a relayed copy of our own long frame is not counted");
  }

  // Lamps relay our pairing frames (discovery requests, type 0, old protocol) in plain form, also after the pairing
  // stopped and the watch runs again: the body of a relayed copy reads as a discovery request, but it is ours.
  {
    FastconController w;
    w.set_mesh_key({1, 2, 3, 4});
    w.set_pairing_watch(true);
    g_now = 400000;
    w.loop();
    aired.clear();
    w.start_pairing({}, 2, "");
    for (int i = 0; i < 1500 && aired.empty(); i++) { g_now++; w.loop(); }
    CHECK(!aired.empty(), "watch: our discovery request aired");
    w.stop_pairing();
    g_now += 1000;
    w.loop();
    if (!aired.empty()) {
      std::vector<uint8_t> buf(15, 0);
      buf.insert(buf.end(), aired[0].begin(), aired[0].end());
      WhiteningContext ctx;
      whitening_init(0x25, ctx);
      whitening_encode(buf, ctx);
      const std::vector<uint8_t> body(buf.begin() + 15 + 6, buf.end() - 2);  // header + data, plain
      CHECK(body.size() == 16 && (((body[0] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 7) == 0, "watch: a type-0 body");
      esp32_ble::BLEScanResult r{};
      r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
      r.ble_adv[0] = static_cast<uint8_t>(3 + body.size());
      r.ble_adv[1] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
      r.ble_adv[2] = 0xf0;
      r.ble_adv[3] = 0xff;
      memcpy(r.ble_adv + 4, body.data(), body.size());
      r.adv_data_len = static_cast<uint8_t>(4 + body.size());
      const uint32_t req_before = w.watch_requests_.load();
      w.gap_scan_event_handler(r);
      CHECK(w.watch_requests_.load() == req_before, "watch: a relayed copy of our own discovery request is not counted");
      g_now += OwnFrames::LIFETIME_MS + 1;
      w.gap_scan_event_handler(r);
      CHECK(w.watch_requests_.load() == req_before + 1, "watch: once forgotten, the same body counts (guard is ours only)");
    }
  }

  // watch_scan_ hands is_copy the whole manufacturer data after the company ID (a5 5a included), the bytes
  // OwnFrames keeps: a relayed copy of our own new-protocol type-2 frame (plain, 24 bytes) is not counted as a
  // pairing reply while it is remembered, and is once forgotten.
  {
    FastconController w;
    w.set_mesh_key({1, 2, 3, 4});
    w.set_pairing_watch(true);
    g_now = 500000;
    w.loop();
    aired.clear();
    std::vector<uint8_t> payload(18, 0x21);
    w.queueCommand(5, w.diag_long_frame_(w.diag_body_(2, payload)));
    for (int i = 0; i < 1500 && aired.empty(); i++) { g_now++; w.loop(); }
    CHECK(!aired.empty(), "watch: our type-2 long frame aired");
    if (!aired.empty()) {
      std::vector<uint8_t> buf(15, 0);
      buf.insert(buf.end(), aired[0].begin(), aired[0].end());
      WhiteningContext ctx;
      whitening_init(0x25, ctx);
      whitening_encode(buf, ctx);
      const std::vector<uint8_t> plain(buf.begin() + 15, buf.end());
      CHECK(plain.size() == 24 && plain[0] == 0xa5 && plain[1] == 0x5a &&
                (((plain[2] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 7) == 2,
            "watch: plain relay form, type 2");
      esp32_ble::BLEScanResult r{};
      r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
      r.ble_adv[0] = static_cast<uint8_t>(3 + plain.size());
      r.ble_adv[1] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
      r.ble_adv[2] = 0xf0;
      r.ble_adv[3] = 0xff;
      memcpy(r.ble_adv + 4, plain.data(), plain.size());
      r.adv_data_len = static_cast<uint8_t>(4 + plain.size());
      const uint32_t rep_before = w.watch_replies_.load();
      w.gap_scan_event_handler(r);
      CHECK(w.watch_replies_.load() == rep_before, "watch: a relayed copy of our own long frame (a5 5a + body) is ours");
      g_now += OwnFrames::LIFETIME_MS + 1;
      w.gap_scan_event_handler(r);
      CHECK(w.watch_replies_.load() == rep_before + 1, "watch: once forgotten, the same frame counts as a reply");
    }
  }

  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
