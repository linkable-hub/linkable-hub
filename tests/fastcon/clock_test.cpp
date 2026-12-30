// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the lamp clocks: time bytes, when they are sent (fastcon_clock.h) and time_sync / clock_tick on air.
#include <cstdio>
#include <ctime>
#include <string>
#include <vector>
#include <array>
#include <deque>
#include <functional>
#include <mutex>
#include <map>
#include <memory>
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
using Due = ClockKeeper::Due;
using Key = std::array<uint8_t, 4>;

static std::vector<std::vector<uint8_t>> sent;
static std::vector<uint8_t> cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

// 2026-12-22 is a Tuesday (weekday 2, the value the app sent that day).
static const ClockTime T{2026, 12, 22, 2, 19, 44, 5};

static void test_info() {
  std::vector<uint8_t> b;
  CHECK(clock_info(T, b) && b == (std::vector<uint8_t>{26, 12, 22, 2, 19, 44, 5}), "YY MM DD WW hh mm ss");
  auto bad = [&](ClockTime t, const char *what) {
    b = {9};
    CHECK(!clock_info(t, b) && b == std::vector<uint8_t>{9}, what);
  };
  ClockTime t = T;
  t.weekday = 3; bad(t, "weekday that does not belong to the date");
  t = T; t.hour = 24; bad(t, "hour 24");
  t = T; t.minute = 60; bad(t, "minute 60");
  t = T; t.second = 60; bad(t, "second 60");
  t = T; t.second = -1; bad(t, "second -1");
  bad({1970, 1, 1, 4, 0, 0, 0}, "clock not set (1970)");
  bad({2024, 12, 31, 2, 0, 0, 0}, "before 2025");
  bad({2100, 1, 1, 5, 0, 0, 0}, "after 2099");
  bad({2027, 2, 29, 1, 0, 0, 0}, "February 29 in a common year");
  bad({2026, 13, 1, 2, 0, 0, 0}, "month 13");
  bad({2026, 0, 1, 2, 0, 0, 0}, "month 0");
  CHECK(clock_info({2028, 2, 29, 2, 0, 0, 0}, b), "February 29 in a leap year");
  CHECK(clock_info({2026, 12, 27, 0, 23, 59, 59}, b) && b[3] == 0, "Sunday is 0");
  // The weekday rule against the C library, every day from 2025 to 2099.
  int wrong = 0, days = 0;
  for (time_t s = 1735689600; ; s += 86400) {
    struct tm g;
    gmtime_r(&s, &g);
    if (g.tm_year + 1900 > 2099) break;
    days++;
    wrong += !clock_info({g.tm_year + 1900, g.tm_mon + 1, g.tm_mday, g.tm_wday, 12, 0, 0}, b);
  }
  CHECK(wrong == 0 && days == 27393, "every date 2025..2099 accepted with its weekday");
}

static void test_keeper() {
  const int32_t EST = -5 * 3600, EDT = -4 * 3600;
  const int64_t noon = 1798131600;  // 2026-12-24 12:00 EST
  ClockKeeper k;
  CHECK(k.due(noon, EST) == Due::NO, "no time source heard: never");
  k.synced(noon);
  CHECK(k.due(noon - 1, EST) == Due::NO, "clock behind the last sync: not sure");
  CHECK(k.due(noon, EST) == Due::START, "first sure time: start");
  CHECK(k.due(noon, EST) == Due::START, "still due until sent");
  k.sent(noon, EST);
  CHECK(k.due(noon + 10, EST) == Due::NO, "then quiet");
  const int64_t three = noon + 15 * 3600;  // 03:00 next day
  CHECK(k.due(three - 1, EST) == Due::NO, "02:59:59: not yet");
  CHECK(k.due(three, EST) == Due::DAILY, "03:00: daily");
  k.sent(three, EST);
  CHECK(k.due(three + 86399, EST) == Due::NO && k.due(three + 86400, EST) == Due::DAILY, "once a day");
  k.reset();
  CHECK(k.due(three, EST) == Due::START, "reset starts over");
  // Daylight saving starts 2027-03-14 02:00 EST = 07:00 UTC.
  const int64_t dst = 1805007600;
  ClockKeeper d;
  d.synced(dst - 60);
  d.sent(dst - 60, EST);
  CHECK(d.due(dst - 1, EST) == Due::NO && d.due(dst, EDT) == Due::OFFSET, "daylight saving: sent at the change");
  d.sent(dst, EDT);
  CHECK(d.due(dst + 10, EDT) == Due::NO, "once per change");
  // It ends 2027-11-07 06:00 UTC: the offset gets smaller, and that is sent too.
  const int64_t back = 1825567200;
  ClockKeeper w;
  w.synced(back - 60);
  w.sent(back - 60, EDT);
  CHECK(w.due(back - 1, EDT) == Due::NO && w.due(back, EST) == Due::OFFSET, "back to standard time: sent at the change");
  // 03:00 is local time in summer too (2027-07-01 03:00 EDT = 07:00 UTC).
  const int64_t july = 1814425200;
  ClockKeeper s;
  s.synced(july - 3600);
  s.sent(july - 3600, EDT);
  CHECK(s.due(july - 1, EDT) == Due::NO && s.due(july, EDT) == Due::DAILY, "daily at 03:00 daylight time");
  // Every sync counts, not only the first.
  ClockKeeper r;
  r.synced(noon);
  r.synced(noon + 6 * 86400);
  CHECK(r.sure(noon + 13 * 86400) && !r.sure(noon + 13 * 86400 + 1), "a later sync extends the 7 days");
  // A clock no source has confirmed for more than 7 days is not sure enough.
  ClockKeeper a;
  a.synced(noon);
  CHECK(a.sure(noon + 7 * 86400) && !a.sure(noon + 7 * 86400 + 1), "sure for 7 days after a sync");
  CHECK(a.due(noon + 8 * 86400, EST) == Due::NO, "older: nothing is sent");
}

// How many sent frames are exactly this inner payload under `key`: a relayed (forward = 1) type 5 frame to the whole
// mesh, built here byte by byte, with any sequence number.
static int count_payload(const Key &key, std::vector<uint8_t> inner) {
  inner.resize(12, 0);
  int n = 0;
  for (const auto &f : sent)
    for (int seq = 0; seq < 256; seq++) {
      std::vector<uint8_t> body = {0xd0, (uint8_t) seq, key[3], 0};
      uint8_t sum = body[0] + body[1] + body[2];
      for (uint8_t v : inner) sum += v;
      body[3] = sum;
      for (int i = 0; i < 4; i++) body[i] ^= DEFAULT_ENCRYPT_KEY[i];
      for (int i = 0; i < 12; i++) body.push_back(inner[i] ^ key[i & 3]);
      n += f == prepare_payload({0xC1, 0xC2, 0xC3}, body);
    }
  return n;
}
static void run(FastconController &c) { for (int i = 0; i < 2000; i++) { g_now++; c.loop(); } }

static void test_on_air() {
  const Key K1 = {0x11, 0x22, 0x33, 0x44}, K2 = {0xa1, 0xb2, 0xc3, 0xd4};
  const std::vector<uint8_t> want = {0x89, 0, 26, 12, 22, 2, 19, 44, 5};
  FastconController c;
  c.set_mesh_key(K1);
  c.set_repeats(1);
  c.set_key(2, "a1b2c3d4", false);
  c.set_light_kvno({16}, 2);
  g_now = 10000;
  sent.clear();
  CHECK(c.time_sync(T, 2), "key 2 only: accepted without allow_persistent_commands");
  run(c);
  CHECK(count_payload(K2, want) == 1 && count_payload(K1, want) == 0 && sent.size() == 1, "key 2 only: one relayed frame, key 2");
  sent.clear();
  CHECK(c.time_sync(T, 0), "key 0: every key in use");
  run(c);
  CHECK(count_payload(K1, want) == 1 && count_payload(K2, want) == 1 && sent.size() == 2, "key 0: one frame per key");
  sent.clear();
  ClockTime bad = T;
  bad.weekday = 5;
  CHECK(!c.time_sync(T, 3) && !c.time_sync(T, -1) && !c.time_sync(T, 258) && !c.time_sync(bad, 1),
        "unknown key or bad time refused");
  run(c);
  CHECK(sent.empty(), "refused: nothing on air");

  const int64_t now = 1798000000;
  c.clock_synced(now);
  CHECK(!c.clock_tick(now, -18000, T), "off by default");
  c.clock_keep(true, 300);
  CHECK(!c.clock_tick(now, -18000, T), "a key out of range does not turn it on");
  c.clock_keep(true, 2);
  CHECK(!c.clock_tick(now, -18000, bad) && c.clock_tick(now, -18000, T), "a refused time is tried again");
  CHECK(!c.clock_tick(now + 10, -18000, T), "then quiet");
  run(c);
  CHECK(sent.size() == 1 && count_payload(K2, want) == 1, "tick: one frame on the chosen key");
  c.clock_keep(false, 2);
  CHECK(!c.clock_tick(now + 20, -18000, T), "switched off");
  c.clock_keep(true, 2);
  CHECK(c.clock_tick(now + 20, -18000, T), "switched on again: sent at once");
  c.clock_keep(true, 9);
  g_log().clear();
  for (int i = 0; i < 5; i++) CHECK(!c.clock_tick(now + 30 + i, -18000, T), "key 9 is not in the ring");
  CHECK(g_log().size() == 1, "an unknown key is logged once, not on every tick");
  run(c);

  // The button: works with the switch off, but only with a time the bridge is sure of.
  c.clock_keep(false, 2);
  sent.clear();
  CHECK(c.clock_set_now(now + 60, T, 2), "set now: switch off, time is sure");
  run(c);
  CHECK(sent.size() == 1 && count_payload(K2, want) == 1, "set now: one frame on the chosen key");
  sent.clear();
  g_log().clear();
  CHECK(!c.clock_set_now(now + 8 * 86400, T, 2) && g_log().size() == 1, "set now: last sync too old, refused and logged");
  FastconController n;
  n.set_mesh_key(K1);
  CHECK(!n.clock_set_now(now, T, 0), "set now: no time source heard since start, refused");
  run(c);
  run(n);
  CHECK(sent.empty(), "set now refused: nothing on air");
  c.clock_keep(false, 2);
  CHECK(!c.clock_tick(now + 200000, -18000, T), "off again");
}

int main() {
  test_info();
  test_keeper();
  test_on_air();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
