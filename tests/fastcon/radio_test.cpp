// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of radio priority (fastcon_radio.cpp) and listen priority (fastcon_controller.cpp):
// - both off (the default): the scan and advertising calls are exactly those of the code before the options
//   existed (a trace of every call, compared with one recorded from that code);
// - radio_priority: the listen scan is stopped before each of our frames goes on air and never runs while one
//   is on air, runs at 100% duty while nothing is sent, at the normal duty in long gaps inside a burst, and the
//   pairing watch's light scan is left alone;
// - listen_priority: a light command waits after a query went on air, never longer than the cap in total,
//   however many queries follow; queries are not held for it.
#include <array>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;

// Every BLE call, in order: 'A' advertising on (data hash), 'a' off, 'P' scan parameters, 'S' scan start,
// 's' scan stop. Like the stack, new parameters are confirmed later (gap_event_handler), confirm_delay ms after
// each set, in order. The real controller refuses new scan parameters while scanning and a start while scanning:
// the stub counts both as bt_errors.
struct Ev { uint32_t t; char k; uint32_t x, y; };
static std::vector<Ev> evs;
static std::vector<uint8_t> cur;
static bool adv_on = false, scan_on = false, scan_dead = false;
static std::vector<uint32_t> confirm_at;
static uint32_t confirm_delay = 1;
static int drop_next = 0;  // the next N confirmations never arrive (ESPHome's event pool was full)
static int bt_errors = 0;
static uint16_t scan_interval = 0, scan_window = 0;
static int overlaps = 0;  // listen-scan running while one of our frames is on air (counted per ms)
static uint32_t fnv(const std::vector<uint8_t> &v) {
  uint32_t h = 2166136261u;
  for (uint8_t b : v) h = (h ^ b) * 16777619u;
  return h;
}
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
static bool adv_fail_now();
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  if (adv_fail_now()) return 1;
  evs.push_back({g_now, 'A', fnv(cur), static_cast<uint32_t>(cur.size())});
  adv_on = true;
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { evs.push_back({g_now, 'a', 0, 0}); adv_on = false; return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *p) {
  evs.push_back({g_now, 'P', p->scan_interval, p->scan_window});
  if (scan_on) bt_errors++;  // the controller refuses this while scanning
  scan_interval = p->scan_interval;
  scan_window = p->scan_window;
  if (drop_next > 0)
    drop_next--;
  else
    confirm_at.push_back(g_now + confirm_delay);
  return 0;
}
esp_err_t esp_ble_gap_start_scanning(uint32_t) {
  evs.push_back({g_now, 'S', 0, 0});
  if (scan_on) bt_errors++;  // already scanning: "Scan did not start"
  scan_on = true;
  return 0;
}
esp_err_t esp_ble_gap_stop_scanning() { evs.push_back({g_now, 's', 0, 0}); scan_on = false; return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const std::array<uint8_t, 4> K1 = {0x11, 0x22, 0x33, 0x44};
static const char *LAMPS = "16\t0\t43169\tA\n17\t0\t43169\tB\n18\t0\t43169\tC";

// The options only where they exist (the code before them is "off"), so the default trace can be recorded there.
template <class T> static auto set_rp_(T &c, bool on, int) -> decltype(c.set_radio_priority(true), void()) {
  c.set_radio_priority(on);
}
template <class T> static void set_rp_(T &, bool, long) {}
template <class T> static auto set_lp_(T &c, uint32_t ms, int) -> decltype(c.set_listen_priority_ms(0), void()) {
  c.set_listen_priority_ms(ms);
}
template <class T> static void set_lp_(T &, uint32_t, long) {}

static bool adv_fail = false;
static bool adv_fail_now() { return adv_fail; }
// An advertisement from some other device, heard by a running listen scan every 20 ms (unless scan_dead).
static esp32_ble::BLEScanResult other_advert() {
  esp32_ble::BLEScanResult r{};
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  r.ble_adv[0] = 2; r.ble_adv[1] = 0x01; r.ble_adv[2] = 0x06;
  r.adv_data_len = 3;
  return r;
}
static bool feed_adverts = false;
static void tick(FastconController &c) {
  g_now++;
  while (!confirm_at.empty() && static_cast<int32_t>(g_now - confirm_at.front()) >= 0) {
    confirm_at.erase(confirm_at.begin());
    esp_ble_gap_cb_param_t p{};
    c.gap_event_handler(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, &p);
  }
  c.loop();
  if (adv_on && scan_on && scan_interval != FastconController::WATCH_SCAN_INTERVAL)
    overlaps++;
  if (feed_adverts && scan_on && !scan_dead && g_now % 20 == 0)
    c.gap_scan_event_handler(other_advert());
}
static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) tick(c); }

static void setup(FastconController &c, bool radio, uint32_t listen_ms, bool watch = false) {
  evs.clear(); cur.clear(); confirm_at.clear();
  adv_on = scan_on = scan_dead = feed_adverts = false;
  confirm_delay = 1;
  drop_next = 0;
  bt_errors = 0;
  overlaps = 0;
  g_log().clear();
  g_now = 200000;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  c.set_pairing_watch(watch);
  set_rp_(c, radio, 0);
  set_lp_(c, listen_ms, 0);
}

static const std::vector<uint8_t> CMD_A = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x29, 0x2a, 0x2b, 0x2c};
static const std::vector<uint8_t> CMD_B = {0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x3b, 0x3c};

// Air times of a frame.
[[maybe_unused]] static std::vector<uint32_t> aired(const std::vector<uint8_t> &frame) {
  std::vector<uint32_t> t;
  for (auto &e : evs)
    if (e.k == 'A' && e.x == fnv(frame) && e.y == frame.size()) t.push_back(e.t);
  return t;
}
[[maybe_unused]] static std::vector<uint32_t> query_air(FastconController &c) {
  // Every advert that is not CMD_A / CMD_B in these tests is a query copy (no pairing, listen only).
  std::vector<uint32_t> t;
  for (auto &e : evs)
    if (e.k == 'A' && !(e.x == fnv(CMD_A) && e.y == CMD_A.size()) && !(e.x == fnv(CMD_B) && e.y == CMD_B.size()))
      t.push_back(e.t);
  return t;
}

// The default scenario: pairing watch, light commands before, during and after a listen with a status query,
// its retries and another query. Recorded from the code before the options (c6a9f0e) as TRACE_LEN / TRACE_HASH.
static const size_t TRACE_LEN = 40;
static const uint32_t TRACE_HASH = 0x6c1e4f69;
static void default_scenario(FastconController &c) {
  run(c, 50);
  c.queueCommand(5, CMD_A);
  run(c, 300);
  c.verify_key({17}, 1, 4);
  run(c, 120);
  c.queueCommand(6, CMD_B);
  run(c, 900);
  c.query_state({16, 18}, 0);
  run(c, 30);
  c.queueCommand(5, CMD_A);
  run(c, 7000);
}
static uint32_t trace_hash() {
  uint32_t h = 2166136261u;
  for (auto &e : evs) {
    const uint32_t v[4] = {e.t, static_cast<uint32_t>(e.k), e.x, e.y};
    for (uint32_t w : v)
      for (int b = 0; b < 4; b++) h = (h ^ ((w >> (8 * b)) & 0xff)) * 16777619u;
  }
  return h;
}

static void test_default_unchanged() {
  FastconController c;
  setup(c, false, 0, true);
  c.numbers_started_ = true;  // from message number 0, as then
  default_scenario(c);
#ifdef RADIO_TRACE_PRINT
  printf("TRACE_LEN %zu TRACE_HASH 0x%08x\n", evs.size(), (unsigned) trace_hash());
#endif
  CHECK(evs.size() == TRACE_LEN && trace_hash() == TRACE_HASH, "default: BLE calls identical to the code before");
  bool full = false;
  for (auto &e : evs) full |= e.k == 'P' && e.x == e.y;
  CHECK(!full, "default: the scan never runs at 100% duty");
  CHECK(overlaps > 0, "default: the listen scan keeps running while our frames are on air (as before)");
}

#ifndef RADIO_TRACE_PRINT  // the code before the options has none of what follows
// Every scan start with the scan window in force then.
static std::vector<std::pair<uint32_t, uint16_t>> starts(size_t from = 0) {
  std::vector<std::pair<uint32_t, uint16_t>> out;
  uint16_t w = 0;
  for (size_t i = 0; i < evs.size(); i++) {
    if (evs[i].k == 'P') w = static_cast<uint16_t>(evs[i].y);
    if (evs[i].k == 'S' && i >= from) out.push_back({evs[i].t, w});
  }
  return out;
}
// Longest time the listen scan stayed stopped between a stop and the next start, from index `from`.
static uint32_t longest_pause(size_t from) {
  uint32_t worst = 0, at = 0;
  bool stopped = false;
  for (size_t i = from; i < evs.size(); i++) {
    if (evs[i].k == 's') { stopped = true; at = evs[i].t; }
    if (evs[i].k == 'S' && stopped) { worst = std::max(worst, evs[i].t - at); stopped = false; }
  }
  return worst;
}
static void test_switching() {
  FastconController c;
  setup(c, true, 0);
  c.set_query_retries(0);
  run(c, 20);
  c.verify_key({17}, 1, 3);
  const uint32_t t0 = g_now;
  run(c, 3500);
  CHECK(overlaps == 0, "radio: the listen scan never runs while one of our frames is on air");
  // Each advert is preceded by a scan stop (or the scan was not running).
  bool running = false;
  int adverts = 0, bad = 0;
  for (auto &e : evs) {
    if (e.k == 'S') running = true;
    if (e.k == 's') running = false;
    if (e.k == 'A') { adverts++; bad += running; }
  }
  CHECK(adverts == 3, "radio: the query went on air `repeats` (3) times");
  CHECK(bad == 0, "radio: the scan is stopped before every advert");
  // After each copy, the scan starts again at 100% duty (window == interval = 50 ms) as soon as it is off air.
  const auto q = query_air(c);
  const auto st = starts();
  for (uint32_t ta : q) {
    bool resumed = false;
    for (auto &x : st)
      if (x.first > ta && x.first <= ta + c.adv_duration_ + 2 && x.second == 0x50) resumed = true;
    CHECK(resumed, "radio: after a query copy the scan restarts at 100% duty as soon as it is off air");
  }
  // Around the first copy: s (pause), A, a, P(full), S; later copies only restart the scan (parameters kept).
  for (size_t k = 0; k < q.size(); k++) {
    std::string seq;
    for (auto &e : evs)
      if (e.t >= q[k] && e.t <= q[k] + c.adv_duration_ + 2) seq += e.k;
    const std::string want = k == 0 ? "sAaPS" : "sAaS";
    CHECK(seq.size() >= want.size() && seq.compare(seq.size() - want.size(), want.size(), want) == 0,
          k == 0 ? "radio: pause, advertise, stop, set 100% duty, start" : "radio: pause, advertise, stop, start");
  }
  CHECK(bt_errors == 0, "radio: no parameters while scanning, no start while scanning");
  // The first listen scan starts at the normal duty (as before), then goes to 100% once idle.
  bool normal_first = false;
  for (auto &e : evs)
    if (e.k == 'P') { normal_first = e.x == 0x50 && e.y == 0x28; break; }
  CHECK(normal_first, "radio: the listen starts with the normal scan parameters");
  // When the listen ends the scan stops and stays stopped (no watch).
  CHECK(!scan_on, "radio: the scan is off after the listen");
  CHECK(!evs.empty() && evs.back().k == 's' && evs.back().t >= t0 + 3000, "radio: the last call stops the scan");
}

// Burst of light commands during a listen: with the default 5 ms gap the scan stays stopped between frames of the
// burst; with a 25 ms gap it runs at the normal duty in the gaps; at 100% once the burst is over.
static void test_burst(uint16_t gap) {
  FastconController c;
  setup(c, true, 0);
  c.set_adv_gap(gap);
  c.listen(5);
  run(c, 200);
  const size_t from = evs.size();
  for (uint32_t id = 1; id <= 4; id++) {
    std::vector<uint8_t> d = CMD_A;
    d[0] = static_cast<uint8_t>(id);
    c.queueCommand(id, d);
  }
  run(c, 1500);
  CHECK(overlaps == 0, "burst: no scan while our frames are on air");
  int adverts = 0, starts_inside = 0, normal = 0;
  uint32_t first = 0, last = 0;
  for (size_t i = from; i < evs.size(); i++)
    if (evs[i].k == 'A') { if (!adverts) first = evs[i].t; last = evs[i].t; adverts++; }
  for (auto &x : starts(from))
    if (x.first > first && x.first < last) { starts_inside++; normal += x.second == 0x28; }
  CHECK(bt_errors == 0, "burst: no parameters or start while scanning");
  CHECK(adverts == 12, "burst: 4 commands x 3 repeats on air");
  if (gap < FastconController::RADIO_GAP_SCAN_MIN_MS) {
    CHECK(starts_inside == 0, "burst (5 ms gaps): the scan stays stopped for the whole burst");
  } else {
    CHECK(starts_inside == adverts - 1 && normal == adverts - 1,
          "burst (25 ms gaps): the scan runs at the normal duty in every gap");
  }
  CHECK(scan_on && scan_window == 0x50 && scan_interval == 0x50, "burst: 100% duty once the burst is over");
}

// A long burst with short gaps keeps the listen scan paused: it gets a listening slot (normal duty, sending waits
// RADIO_SLOT_MS) once paused for RADIO_PAUSE_MAX_MS, so a live scan is not restarted as dead, and a dead scan is.
static void long_burst(bool dead, int *restarts, uint32_t *pause, int *slots, size_t *aired_n) {
  FastconController c;
  setup(c, true, 0);
  feed_adverts = true;
  scan_dead = dead;
  c.listen(10);
  run(c, 50);
  const size_t from = evs.size();
  for (uint32_t id = 1; id <= 50; id++) {
    std::vector<uint8_t> d = CMD_A;
    d[0] = static_cast<uint8_t>(id);
    c.queueCommand(id, d);
  }
  run(c, 9000);
  *restarts = static_cast<int>(c.pairing_heard_.scan_restarts);
  *pause = longest_pause(from);
  *slots = 0;
  uint32_t last_advert = 0;
  for (auto &e : evs) if (e.k == 'A') last_advert = e.t;
  for (auto &x : starts(from)) *slots += x.second == 0x28 && x.first < last_advert;
  // Each slot (a normal-duty start inside the burst) runs until the next stop for most of RADIO_SLOT_MS.
  uint32_t shortest = 99999;
  for (size_t i = from; i < evs.size(); i++) {
    if (evs[i].k != 'S' || evs[i].t >= last_advert) continue;
    for (size_t k = i + 1; k < evs.size(); k++)
      if (evs[k].k == 's') { shortest = std::min(shortest, evs[k].t - evs[i].t); break; }
  }
  if (!dead)  // (a dead scan is restarted inside a slot)
    CHECK(shortest != 99999 && shortest + 5 >= FastconController::RADIO_SLOT_MS,
          "long burst: each slot lasts ~RADIO_SLOT_MS");
  *aired_n = 0;
  for (auto &e : evs) *aired_n += e.k == 'A';
  CHECK(overlaps == 0, "long burst: never scanning during our frames");
  CHECK(bt_errors == 0, "long burst: no parameters or start while scanning");
}
static void test_long_burst() {
  int restarts = 0, slots = 0;
  uint32_t pause = 0;
  size_t n = 0;
  long_burst(false, &restarts, &pause, &slots, &n);
  CHECK(n == 150, "long burst: every command and repeat goes out");
  CHECK(slots >= 4, "long burst: the paused scan gets a listening slot about every second");
  CHECK(pause <= FastconController::RADIO_PAUSE_MAX_MS + 60, "long burst: never paused much longer than the cap");
  CHECK(restarts == 0, "long burst: a live scan (heard in its slots) is not restarted");
  long_burst(true, &restarts, &pause, &slots, &n);
  CHECK(restarts >= 1, "long burst: a dead scan is still noticed and restarted");
}

// Advertising that keeps failing leaves the scan paused: the cap still gives it slots.
static void test_adv_failing() {
  FastconController c;
  setup(c, true, 0);
  c.listen(10);
  run(c, 50);
  const size_t from = evs.size();
  adv_fail = true;
  for (int ms = 0; ms < 3000; ms++) {
    if (ms % 2 == 0) {
      std::vector<uint8_t> d = CMD_A;
      d[0] = static_cast<uint8_t>(1 + ms % 200);
      c.queueCommand(1 + ms % 200, d);
    }
    tick(c);
  }
  adv_fail = false;
  bool still = c.scan_paused_ && g_now - c.scan_paused_at_ > FastconController::RADIO_PAUSE_MAX_MS + 60;
  CHECK(!still && longest_pause(from) <= FastconController::RADIO_PAUSE_MAX_MS + 60,
        "adv failing: the scan is never paused much longer than the cap");
}

// A confirmation lost just before the listen ends: the watch scan starts at once after the listen, not only
// after the confirmation timeout.
static void test_lost_at_listen_end() {
  FastconController c;
  setup(c, true, 0, true);
  feed_adverts = true;
  run(c, 100);
  c.listen(10);
  while (static_cast<int32_t>(c.pairing_until_ - g_now) > 150) tick(c);
  c.set_adv_gap(25);
  drop_next = 1;
  c.queueCommand(5, CMD_A);
  c.queueCommand(6, CMD_B);
  while (c.pairing_) tick(c);
  const uint32_t end = g_now;
  CHECK(drop_next == 0, "lost at end: a confirmation was dropped");
  while (!(scan_on && scan_interval == FastconController::WATCH_SCAN_INTERVAL) && g_now - end < 2000) tick(c);
  CHECK(g_now - end <= 20, "lost at end: the watch scan starts at once after the listen");
  CHECK(bt_errors == 0, "lost at end: no parameters or start while scanning");
}

// One lost "parameters set" confirmation, mid-listen: the listen scan comes back within the timeout, and the
// pairing watch's scan comes back after the listen.
static void test_lost_confirmation() {
  FastconController c;
  setup(c, true, 0, true);
  feed_adverts = true;
  run(c, 100);
  c.listen(10);
  run(c, 300);
  c.set_adv_gap(25);  // normal duty in the gaps, 100% after: parameter sets that can be lost
  drop_next = 1;
  c.queueCommand(5, CMD_A);
  c.queueCommand(6, CMD_B);
  uint32_t off_from = 0, longest_off = 0;
  for (int ms = 0; ms < 3000; ms++) {
    tick(c);
    if (!scan_on) {
      if (!off_from) off_from = g_now;
      if (g_now - off_from > longest_off) longest_off = g_now - off_from;
    } else {
      off_from = 0;
    }
  }
  CHECK(drop_next == 0, "lost: a confirmation was dropped");
  CHECK(scan_on && scan_interval == 0x50 && longest_off <= FastconController::SCAN_CONFIRM_TIMEOUT_MS + 100,
        "lost: the listen scan comes back after a lost confirmation");
  CHECK(c.scan_pending_ == 0, "lost: no confirmation is still counted as owed");
  run(c, 9000);  // the listen ends
  CHECK(!c.pairing_ && scan_on && scan_interval == FastconController::WATCH_SCAN_INTERVAL,
        "lost: the pairing watch scan comes back after the listen");
  CHECK(bt_errors == 0, "lost: no parameters or start while scanning");
}

// A listen that starts while one of our frames is on air waits for it with a fresh pause time, so a burst that
// follows gets the full RADIO_PAUSE_MAX_MS before its first listening slot (not one at once from an old pause).
static void test_listen_during_advert_pause_time() {
  FastconController c;
  setup(c, true, 0);
  c.set_adv_gap(5);
  c.scan_paused_at_ = 0;  // an old pause, long ago
  for (uint32_t id = 1; id <= 6; id++) {
    std::vector<uint8_t> d = CMD_A;
    d[0] = static_cast<uint8_t>(id);
    c.queueCommand(id, d);
  }
  for (int ms = 0; ms < 100 && c.adv_state_ != FastconController::AdvertiseState::ADVERTISING; ms++) tick(c);
  CHECK(c.adv_state_ == FastconController::AdvertiseState::ADVERTISING, "advert listen: a frame is on air");
  c.listen(10);
  const uint32_t t0 = g_now;
  uint32_t first_slot = 0;
  for (int ms = 0; ms < 1500 && !first_slot; ms++) {
    tick(c);
    if (c.radio_slot_) first_slot = g_now;
  }
  CHECK(!first_slot || first_slot - t0 >= FastconController::RADIO_PAUSE_MAX_MS - 5,
        "advert listen: no listening slot before the pause cap");
}

// The pairing watch's light scan is never paused or widened, and comes back after the listen.
static void test_watch_untouched() {
  FastconController c;
  setup(c, true, 0, true);
  run(c, 100);
  const size_t from = 0;  // from the start: idle time must not touch the watch scan either
  for (int k = 0; k < 3; k++) {
    c.queueCommand(5 + k, CMD_A);
    run(c, 400);
  }
  int stops = 0, sets = 0;
  for (size_t i = from; i < evs.size(); i++) { stops += evs[i].k == 's'; sets += evs[i].k == 'P'; }
  CHECK(stops == 0 && sets == 1, "watch: started once, then left alone by light commands and idle time");
  CHECK(scan_on && scan_window == FastconController::WATCH_SCAN_WINDOW, "watch: the light scan keeps running");
  c.listen(10);  // listen() runs at least 10 s
  run(c, 10600);
  CHECK(scan_on && scan_window == FastconController::WATCH_SCAN_WINDOW &&
            scan_interval == FastconController::WATCH_SCAN_INTERVAL,
        "watch: back to the light scan after the listen");
}

// A listen that starts while one of our frames is on air starts its scan only once the frame is off air.
static void test_start_during_advert() {
  FastconController c;
  setup(c, true, 0);
  c.queueCommand(5, CMD_A);
  run(c, 10);
  CHECK(adv_on, "start: a frame is on air");
  c.listen(2);
  CHECK(c.scan_paused_ && !scan_on, "start: the listen scan waits for our frame");
  run(c, 1);
  CHECK(!scan_on, "start: a late confirmation does not start the scan during our frame");
  run(c, 500);
  CHECK(overlaps == 0, "start: never scanning during our frames");
  CHECK(scan_on && scan_window == 0x50, "start: the scan runs at 100% once idle");
}

// The stack confirms new scan parameters late, after one of our frames went on air: the scan must not start then.
static void test_late_confirmation() {
  FastconController c;
  setup(c, true, 0);
  confirm_delay = 5;
  c.listen(10);
  CHECK(confirm_at.size() == 1, "late: listen scan parameters sent, not confirmed yet");
  c.queueCommand(5, CMD_A);
  tick(c);  // the frame goes on air before the stack answered
  CHECK(adv_on && c.scan_paused_, "late: our frame is on air, the scan paused");
  run(c, 10);
  CHECK(confirm_at.empty() && !scan_on, "late: the late confirmation does not start the scan during our frame");
  run(c, 300);
  CHECK(overlaps == 0 && scan_on && scan_window == 0x50, "late: the scan starts at 100% once our frames are off air");
  CHECK(bt_errors == 0, "late: no parameters or start while scanning");
}

// The scan is set up twice before the stack confirmed the first parameters (a listen restarted at once): only the
// last confirmation starts it, once.
static void test_restart_before_confirmation() {
  FastconController c;
  setup(c, true, 0);
  confirm_delay = 5;
  c.listen(10);
  c.listen(10);
  run(c, 300);
  int s_count = 0;
  for (auto &e : evs) s_count += e.k == 'S';
  CHECK(bt_errors == 0 && s_count == 1, "restart: started once, after the last confirmation");
  CHECK(scan_on && scan_window == 0x50, "restart: then 100% while idle");
}

// Confirmations several ms late while the wanted duty changes: one start per stop, never parameters while scanning,
// and the scan ends at the duty last wanted.
static void test_delayed_confirmations(uint32_t delay) {
  FastconController c;
  setup(c, true, 0);
  confirm_delay = delay;
  c.listen(10);
  run(c, 500);
  int s_count = 0;
  for (auto &e : evs) s_count += e.k == 'S';
  CHECK(s_count == 1 && bt_errors == 0, "delayed: plain listen starts the scan once");
  CHECK(scan_on && scan_window == 0x50, "delayed: idle listen runs at 100%");
  for (int k = 0; k < 6; k++) {
    c.queueCommand(5 + k, CMD_A);
    run(c, 37 * (k + 1));
    c.query_state({17}, 0);
    run(c, 13);
  }
  run(c, 3000);
  CHECK(bt_errors == 0, "delayed: no parameters or start while scanning");
  CHECK(overlaps == 0, "delayed: never scanning during our frames");
  CHECK(scan_on && scan_window == 0x50 && confirm_at.empty(), "delayed: back at 100% when idle");
  bool resent = false;
  for (auto &l : g_log()) resent |= l.find("not confirmed") != std::string::npos;
  CHECK(!resent, "delayed: confirmations within the timeout are never taken as lost");
}

// Confirmations that are slow (400 ms) but arrive within SCAN_CONFIRM_TIMEOUT_MS are never taken as lost.
static void test_slow_confirmations() {
  FastconController c;
  setup(c, true, 0);
  confirm_delay = 400;
  c.set_adv_gap(25);  // normal duty in the gaps, 100% after: several parameter sets
  c.listen(10);
  run(c, 600);
  for (int k = 0; k < 4; k++) {
    c.queueCommand(5 + k, CMD_A);
    run(c, 700);
  }
  run(c, 2000);
  bool resent = false;
  for (auto &l : g_log()) resent |= l.find("not confirmed") != std::string::npos;
  CHECK(!resent, "slow: confirmations 400 ms late are never taken as lost");
  CHECK(bt_errors == 0, "slow: no parameters or start while scanning");
  CHECK(scan_on && scan_window == 0x50 && confirm_at.empty(), "slow: back at 100% when idle");
}

// Listen priority: a light command queued just after a query aired waits until `cap` after the query (it went out
// at once without the option, once the pre-existing reply window closed).
static uint32_t command_delay(uint32_t cap, uint32_t *query_at) {
  FastconController c;
  setup(c, false, cap);
  c.set_query_retries(0);
  c.set_repeats(1);
  c.verify_key({17}, 1, 5);
  run(c, 10);
  *query_at = query_air(c).empty() ? 0 : query_air(c)[0];
  const uint32_t tq = g_now;
  c.queueCommand(5, CMD_A);
  run(c, 3000);
  const auto t = aired(CMD_A);
  return t.empty() ? 99999 : t[0] - tq;
}
static void test_holdoff() {
  uint32_t qa = 0;
  const uint32_t base = command_delay(0, &qa);
  CHECK(base < 600, "holdoff: without it the command goes out when the reply window (~545 ms) closes");
  const uint32_t d = command_delay(1500, &qa);
  CHECK(qa != 0, "holdoff: the query aired");
  CHECK(d + 10 >= 1500 && d <= 1500 + 60, "holdoff: the command waits until 1.5 s after the query aired");
  const uint32_t d2 = command_delay(5000, &qa);  // clamped to 2 s
  CHECK(d2 + 10 >= 2000 && d2 <= 2000 + 60, "holdoff: listen_priority is capped at 2 s");
  // Queries alone are never held: with no light command queued, a query's copies and its retries go out exactly
  // when they do without the option.
  std::vector<uint32_t> qt[2];
  for (int k = 0; k < 2; k++) {
    FastconController c;
    setup(c, false, k ? 1500 : 0);
    c.verify_key({17}, 1, 6);
    run(c, 6000);
    qt[k] = query_air(c);
  }
  CHECK(qt[0].size() == 9 && qt[0] == qt[1], "holdoff: queries and retries are not held for listen priority");
  // The listen ends while a command is held: it goes out at once.
  {
    FastconController c;
    setup(c, false, 2000);
    c.set_query_retries(0);
    c.set_repeats(1);
    const uint32_t t0 = g_now;
    c.verify_key({17}, 1, 1);
    run(c, 100);
    c.queueCommand(5, CMD_A);
    run(c, 3000);
    const auto t = aired(CMD_A);
    CHECK(!t.empty() && t[0] - t0 >= 1000 && t[0] - t0 <= 1010, "holdoff: the hold ends with the listen");
  }
  // Outside a listen nothing is held.
  FastconController c;
  setup(c, false, 1500);
  c.query_state({17}, 0);
  run(c, 5);
  c.queueCommand(5, CMD_A);
  const uint32_t tq = g_now;
  run(c, 1000);
  const auto t = aired(CMD_A);
  CHECK(!t.empty() && t[0] - tq < 200, "holdoff: no hold without a listen");
}

// No starvation: a status query goes on air every 700 ms for 12 s during a listen. Each light command's first copy
// still goes out within the cap plus one query's existing reply window, every copy goes out, and the option delays
// a command by at most the cap over the same run without it. Queries are not starved either.
struct StarveRun { std::vector<uint32_t> a, b, q; uint32_t qa{0}, qb{0}; std::vector<uint32_t> hold_starts; };
static StarveRun starve_run(uint32_t cap) {
  FastconController c;
  setup(c, false, cap);
  c.set_query_retries(0);
  c.listen(20);
  run(c, 10);
  StarveRun r;
  for (int ms = 0; ms < 12000; ms++) {
    if (ms % 700 == 0) c.query_state({static_cast<int32_t>(16 + (ms / 700) % 3)}, 0);
    if (ms == 100) { c.queueCommand(5, CMD_A); r.qa = g_now; }
    if (ms == 5000) { c.queueCommand(6, CMD_B); r.qb = g_now; }
    tick(c);
    if (c.prio_holding_ && (r.hold_starts.empty() || r.hold_starts.back() != c.prio_hold_start_))
      r.hold_starts.push_back(c.prio_hold_start_);
  }
  r.a = aired(CMD_A);
  r.b = aired(CMD_B);
  r.q = query_air(c);
  return r;
}
static void test_no_starvation() {
  const uint32_t cap = 2000;
  const uint32_t window = 40 + 5 + FastconController::QUERY_LISTEN_MS;
  const StarveRun off = starve_run(0), on = starve_run(cap);
  CHECK(on.a.size() == 3 && on.b.size() == 3, "starvation: every repeat of both commands goes out");
  CHECK(!on.a.empty() && on.a[0] - on.qa <= cap + window + 100, "starvation: the first command goes out within the cap");
  CHECK(!on.b.empty() && on.b[0] - on.qb <= cap + window + 100,
        "starvation: a later command gets the same bound (budget reset)");
  // Light commands stayed queued from A's queueing to B's last copy: the allowance started once and never again,
  // so the option held them at most `cap` in total over those 11 s. (Later repeats still wait behind new queries'
  // first copies and reply windows: the scheduler sends every first copy before any repeat, as without the option.)
  CHECK(on.hold_starts.size() == 1, "starvation: one hold allowance while light commands stay queued");
  if (!on.a.empty() && !off.a.empty())
    CHECK(on.a[0] > off.a[0], "starvation: the option does hold the command (it would go out earlier without)");
  uint32_t worst = 0;
  for (size_t i = 1; i < on.q.size(); i++) worst = std::max(worst, on.q[i] - on.q[i - 1]);
  CHECK(on.q.size() >= 10, "starvation: queries kept going out");
  CHECK(worst <= cap + window + 100, "starvation: queries are never held longer than the cap either");
#ifdef RADIO_DEBUG
  printf("sizes off %zu/%zu on %zu/%zu; on a: ", off.a.size(), off.b.size(), on.a.size(), on.b.size()); for (auto t : on.a) printf("%u ", t - on.qa); printf(" b: "); for (auto t : on.b) printf("%u ", t - on.qa); printf(" q: "); for (auto t : on.q) printf("%u ", t - on.qa); printf("\n");
  printf("off a0=%u on a0=%u b0=%u q=%zu worst=%u\n", off.a[0] - off.qa, on.a[0] - on.qa, on.b[0] - on.qb,
         on.q.size(), worst);
#endif
}

// While a light command is held, queries and retries still go out (review repro: query 2 queued 100 ms after the
// command went 1942 ms late with a 2 s cap, 487 ms without).
static uint32_t second_query_delay(uint32_t cap) {
  FastconController c;
  setup(c, false, cap);
  c.set_query_retries(0);
  c.listen(10);
  c.query_state({17}, 0);
  run(c, 5);
  c.queueCommand(5, CMD_A);
  run(c, 100);
  const size_t before = query_air(c).size();
  const uint32_t tq = g_now;
  c.query_state({18}, 0);
  run(c, 3000);
  const auto q = query_air(c);
  return q.size() > before ? q[before] - tq : 99999;
}
static void test_queries_pass_hold() {
  const uint32_t off = second_query_delay(0), on = second_query_delay(2000);
  CHECK(on <= off + 10 && on < 600, "hold: a new query goes out while the command is held");
}

// No listen priority hold during real pairing (only in a listen).
static size_t pairing_adverts(uint32_t cap) {
  FastconController c;
  setup(c, false, cap);
  c.start_pairing({}, 60, "");
  c.query_state({17}, 0);
  run(c, 3000);
  size_t n = 0;
  for (auto &e : evs) n += e.k == 'A';
  return n;
}
static void test_no_hold_in_pairing() {
  const size_t off = pairing_adverts(0), on = pairing_adverts(2000);
  CHECK(off > 0 && on == off, "hold: pairing traffic is not held by listen priority");
}

// The allowance comes back once no light command is queued: a later command is held about the cap again.
static void test_budget_returns() {
  const uint32_t cap = 1500;
  FastconController c;
  setup(c, false, cap);
  c.set_query_retries(0);
  c.set_repeats(1);
  c.listen(20);
  uint32_t d[2] = {0, 0};
  for (int k = 0; k < 2; k++) {
    c.query_state({static_cast<int32_t>(16 + k)}, 0);
    run(c, 10);
    std::vector<uint8_t> cmd = CMD_A;
    cmd[0] = static_cast<uint8_t>(0x40 + k);
    c.queueCommand(5, cmd);
    const uint32_t tq = g_now;
    run(c, 3000);
    const auto t = aired(cmd);
    d[k] = t.empty() ? 0 : t[0] - tq;
  }
  CHECK(d[0] + 20 >= cap && d[0] <= cap + 60, "budget: the first command is held about the cap");
  CHECK(d[1] + 20 >= cap && d[1] <= cap + 60, "budget: after the queue drained, a later command is held again");
}

// query_listen during pairing: nothing changes and no warning per query.
static void test_query_listen_pairing_quiet() {
  FastconController c;
  setup(c, false, 0);
  c.set_query_listen(3);
  c.start_pairing({}, 60, "");
  for (int k = 0; k < 3; k++) c.query_state({17}, 0);
  int warn = 0;
  for (auto &l : g_log()) warn += l.find("Pairing is running") != std::string::npos;
  CHECK(warn == 0, "query_listen: no listen warning while pairing");
}

// query_listen: off, query_state starts no scan (as before); on, it listens for its replies by itself, extends a
// running listen without shortening it, leaves pairing alone, and verify_key keeps its own listen length.
static void test_query_listen() {
  {
    FastconController c;
    setup(c, false, 0);
    c.query_state({17}, 0);
    run(c, 200);
    bool scan = false;
    for (auto &e : evs) scan |= e.k == 'P' || e.k == 'S';
    CHECK(!c.pairing_ && !scan, "query_listen off: query_state starts no scan");
  }
  {
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(4);
    const uint32_t t0 = g_now;
    c.query_state({17}, 0);
    CHECK(c.pairing_ && c.listen_only_ && c.pairing_until_ == t0 + 4000, "query_listen: a 4 s listen starts");
    run(c, 100);
    CHECK(scan_on && scan_interval == 0x50 && scan_window == 0x28, "query_listen: the listen scan runs");
    CHECK(!query_air(c).empty(), "query_listen: the query went on air");
    CHECK(c.query_retry_list_.size() == 1, "query_listen: the query is retried while its listen runs");
    run(c, 4000);
    CHECK(!c.pairing_ && !scan_on, "query_listen: the listen ends after 4 s");
  }
  {
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(3);
    c.listen(10);
    const uint32_t until = c.pairing_until_;
    c.query_state({17}, 0);
    CHECK(c.pairing_until_ == until, "query_listen: a longer running listen is not shortened");
  }
  {
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(3);
    c.verify_key({17}, 1, 1);  // a 1 s listen
    const uint32_t t1 = g_now;
    c.query_state({17}, 0);
    CHECK(c.pairing_until_ == t1 + 3000, "query_listen: a shorter running listen is extended");
  }
  {
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(3);
    c.start_pairing({}, 60, "");
    const uint32_t until = c.pairing_until_;
    c.query_state({17}, 0);
    CHECK(c.pairing_ && !c.listen_only_ && c.pairing_until_ == until, "query_listen: pairing is left alone");
  }
  {
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(20);
    const uint32_t t0 = g_now;
    c.verify_key({17}, 1, 2);
    CHECK(c.pairing_until_ == t0 + 2000, "query_listen: verify_key keeps its own listen length");
  }
  {
    // query_state_delay goes through query_state, so it listens too (merge review Q3).
    FastconController c;
    setup(c, false, 0);
    c.set_query_listen(3);
    const uint32_t t0 = g_now;
    c.query_state_delay({17}, 200);
    CHECK(c.pairing_ && c.listen_only_ && c.pairing_until_ == t0 + 3000, "query_listen: query_state_delay listens too");
  }
  {
    FastconController c;
    c.set_query_listen(99);
    CHECK(c.query_listen_s_ == 30, "query_listen: capped at 30 s");
  }
}
#endif

int main() {
  test_default_unchanged();
#ifndef RADIO_TRACE_PRINT
  test_switching();
  test_burst(5);
  test_burst(25);
  test_watch_untouched();
  test_long_burst();
  test_adv_failing();
  test_lost_confirmation();
  test_lost_at_listen_end();
  test_listen_during_advert_pause_time();
  test_start_during_advert();
  test_late_confirmation();
  test_restart_before_confirmation();
  test_delayed_confirmations(3);
  test_delayed_confirmations(10);
  test_slow_confirmations();
  test_holdoff();
  test_no_starvation();
  test_query_listen();
  test_queries_pass_hold();
  test_no_hold_in_pairing();
  test_budget_returns();
  test_query_listen_pairing_quiet();
#endif
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
