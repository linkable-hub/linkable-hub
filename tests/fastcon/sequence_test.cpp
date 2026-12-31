// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Message numbers across restarts (fastcon_sequence.h), on the real controller with the stub's flash: a restart without
// a power cut, a power cut after any number (also several in a row), the first start, rubbish in flash and RTC memory,
// the wrap, how often flash is written, and that every kind of frame takes its number from the same counter.
#include <algorithm>
#include <array>
#include <cstdio>
#include <memory>
#include <set>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"

namespace esphome {
uint32_t g_now = 0;
namespace fastcon { extern volatile MessageNumbers::Rtc numbers_rtc; }
}  // namespace esphome
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;

static std::vector<int> aired;  // the message number of every frame that went on air
static bool on_air = false;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  Bytes dw(cur.size());
  const auto layout = bridge_frame_layout(cur.data(), cur.size(), dw.data());
  aired.push_back(layout == BRIDGE_FRAME_NONE ? -1 : dw[(layout == BRIDGE_FRAME_LONG ? 2 : 6) + 1] ^ 0x36);
  on_air = true;
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { on_air = false; return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(c, ...) do { if (!(c)) { if (failures++ < 20) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } } while (0)

static const uint32_t PREF = 0x73657131;
static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};
using Bridge = std::unique_ptr<FastconController>;
static Bridge boot() { return Bridge(new FastconController()); }  // RTC memory and flash as they are
static void power_cut() {
  static uint32_t x = 1;
  numbers_rtc.state = x = x * 1664525u + 1013904223u;
  numbers_rtc.inverse = x = x * 1664525u + 1013904223u;
  g_flash_pending().clear();
}
static void new_board() { power_cut(); g_flash().clear(); }
static void idle(FastconController &c, uint32_t ms = 70000) { g_now += ms; c.loop(); }
static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

// What the lamps heard: no number may come again within RECENT others.
struct Ear {
  std::vector<uint8_t> heard;
  bool fresh(uint8_t n) {
    const size_t from = heard.size() > MessageNumbers::RECENT ? heard.size() - MessageNumbers::RECENT : 0;
    const bool ok = n >= 1 && n <= 254 && std::find(heard.begin() + from, heard.end(), n) == heard.end();
    heard.push_back(n);
    return ok;
  }
};
static_assert(MessageNumbers::RECENT == 40, "what these tests are about");

static void use(Bridge &b, Ear &ear, int n, const char *what, int at) {
  for (int i = 0; i < n; i++) {
    const uint8_t s = b->next_sequence_();
    CHECK(ear.fresh(s), "%s: number %u again (message %d after the start, case %d)", what, s, i, at);
  }
}

// `idle_every`: how many messages until a quiet moment (0: never one).
static void test_power_cut_anywhere(int idle_every, bool restarted) {
  new_board();
  g_now += 100000;
  Bridge a = boot();
  Ear ear;
  if (restarted) {
    use(a, ear, 200, "before", 0);
    power_cut();
    a = boot();
    use(a, ear, 1, "before", 0);
  }
  for (int n = 0; n < 700; n++) {
    const auto flash = g_flash();
    // Up to three cuts in a row, the bridge sending only a little in between (two if it has not had a quiet moment
    // since the last one).
    const int cuts = a->numbers_.gap() == 0 ? 3 : a->numbers_.gap() / MessageNumbers::RECENT;
    CHECK(cuts == 3 || (cuts == 2 && restarted), "room for %d cuts", cuts);
    for (int k : {0, 1, 7, 39, 40, 41}) {
      Ear e = ear;
      for (int cut = 0; cut < cuts; cut++) {
        power_cut();
        Bridge b = boot();
        use(b, e, cut == cuts - 1 ? 100 : k, "power cut", n * 1000 + k * 10 + cut);
      }
      g_flash() = flash;
    }
    // One cut, and quiet moments after it: the next cuts can come any time again.
    if (n % 7 == 0) {
      Ear e = ear;
      for (int cut = 0; cut < 6; cut++) {
        power_cut();
        Bridge b = boot();
        use(b, e, 45, "power cut, then quiet", n * 1000 + cut);
        idle(*b);
      }
      g_flash() = flash;
    }
    power_cut();  // `a` goes on: its RTC memory is written with the next number
    use(a, ear, 1, "running", n);
    if (idle_every != 0 && n % idle_every == 0)
      idle(*a);
  }
}

static void test_soft_restart() {
  new_board();
  Bridge a = boot();
  uint8_t last = a->next_sequence_();
  std::set<int> seen{last};
  for (int i = 0; i < 600; i++) {
    if (i == 300) idle(*a);
    const int saves = g_flash_saves();
    const auto flash = g_flash();
    a = boot();
    const uint8_t s = a->next_sequence_();
    const uint8_t gap_end = MessageNumbers::ahead(a->numbers_.start(), a->numbers_.gap());
    CHECK(s == MessageNumbers::ahead(last, 1) || s == gap_end, "restart: %u after %u", s, last);
    CHECK(g_flash_saves() == saves && g_flash() == flash, "a restart without a power cut writes nothing");
    last = s;
  }
  // The restart keeps the power cut's promise too, and a flash erased meanwhile gets it again.
  g_flash().clear();
  Ear ear;
  a = boot();
  use(a, ear, 60, "after a flash erase", 0);
  power_cut();
  a = boot();
  use(a, ear, 60, "and a power cut", 0);
  // A crash while RTC memory is written: a power cut's start.
  for (int bit = 0; bit < 64; bit++) {
    const uint32_t s = numbers_rtc.state, i = numbers_rtc.inverse;
    if (bit < 32) numbers_rtc.state = s ^ (1u << bit); else numbers_rtc.inverse = i ^ (1u << (bit - 32));
    MessageNumbers m; uint8_t n = 0;
    CHECK(!m.resume(numbers_rtc, n) && !m.valid(), "bit %d wrong: refused", bit);
    numbers_rtc.state = s; numbers_rtc.inverse = i;
  }
}

// The full gap after a power cut (renewed()), and restarts around it.
static void test_renewal_and_restarts() {
  auto after_cut = [](Ear &ear, int n) {
    new_board();
    g_now += 100000;
    Bridge a = boot();
    use(a, ear, 60, "before", 0);
    power_cut();
    a = boot();
    use(a, ear, n, "after the cut", 0);
    return a;
  };
  {  // It waits for 40 numbers, and a restart in between doesn't change the count.
    Ear ear;
    Bridge a = after_cut(ear, 20);
    a = boot();
    use(a, ear, 1, "restart", 0);
    const int saves = g_flash_saves();
    for (int sent = 21; sent < 40; sent++) {
      idle(*a);
      CHECK(g_flash_saves() == saves && a->numbers_.gap() == 80, "%d numbers since the power cut: no write yet", sent);
      use(a, ear, 1, "restart", sent);
    }
    idle(*a);
    CHECK(g_flash_saves() == saves + 1 && a->numbers_.gap() == 120, "after 40 the full gap is written");
    // RTC memory has the new gap too: a restart right after it writes nothing.
    a = boot();
    use(a, ear, 1, "restart after the full gap", 0);
    CHECK(g_flash_saves() == saves + 1 && a->numbers_.gap() == 120, "a restart keeps the full gap");
  }
  // The bridge restarts after the full gap got into flash, but before it is in RTC memory. The numbers go on with the
  // old gap, so flash must have that one again.
  for (int n = 1; n <= 260; n++) {
    Ear ear;
    Bridge a = after_cut(ear, 45);
    const uint32_t state = numbers_rtc.state, inverse = numbers_rtc.inverse;
    idle(*a);
    CHECK(a->numbers_.gap() == 120, "the full gap is written");
    numbers_rtc.state = state;
    numbers_rtc.inverse = inverse;
    a = boot();
    use(a, ear, n, "flash newer than RTC memory", n);
    MessageNumbers::Stored s{};
    CHECK(a->numbers_pref_.load(&s) && s.start == a->numbers_.start() && s.gap == a->numbers_.gap(), "flash has the gap in use");
    power_cut();
    a = boot();
    use(a, ear, 60, "flash newer than RTC memory, then a power cut", n);
  }
}

static void test_first_start() {
  std::set<int> starts;
  int low = 0;
  for (int i = 0; i < 2000; i++) {
    new_board();
    Bridge a = boot();
    const uint8_t s = a->next_sequence_();
    CHECK(s >= 1 && s <= 254, "first number %u", s);
    starts.insert(s);
    low += s <= 127;
  }
  CHECK(starts.size() == 254, "a new bridge starts anywhere, also at 1 and 254: %d", (int) starts.size());
  CHECK(low > 800 && low < 1200, "evenly: %d", low);
}

static void test_rubbish_in_flash() {
  auto start_with = [&](const Bytes &v) {
    new_board();
    g_flash()[PREF] = v;
    Bridge a = boot();
    Ear ear;
    use(a, ear, 300, "rubbish", 0);
    CHECK(a->numbers_.valid() && g_flash()[PREF].size() == 4, "stored anew");
    return ear.heard[0];
  };
  for (const Bytes &v : {Bytes{}, Bytes{1}, Bytes(4, 0), Bytes(4, 0xff), Bytes(8, 0x5a)}) {
    std::set<int> starts;
    for (int i = 0; i < 20; i++) starts.insert(start_with(v));
    CHECK(starts.size() > 10, "rubbish: a random start");
  }
  for (int start = 0; start < 256; start++)
    for (int gap = 0; gap < 256; gap++) {
      MessageNumbers::Stored s{(uint8_t) start, (uint8_t) gap, MessageNumbers::check_(start, gap), 0};
      CHECK(MessageNumbers::usable(s) == (start >= 1 && start <= 254 && gap >= 40 && gap <= 120), "%d %d", start, gap);
      s.check ^= 1;
      CHECK(!MessageNumbers::usable(s), "wrong check byte");
    }
  // Other preferences stay as they are.
  new_board();
  for (uint32_t k : {0x6b657931u, 0x6b6e6f31u, 0x6c616d71u, 0x53484f57u, 0x5E1F7E57u}) g_flash()[k] = {1, 2, 3};
  Bridge a = boot();
  Ear ear;
  use(a, ear, 60, "others", 0);
  idle(*a);
  CHECK(g_flash().size() == 6, "one preference of its own");
  for (auto &e : g_flash()) CHECK(e.first == PREF || e.second == Bytes({1, 2, 3}), "another preference changed");
}

static void test_wrap() {
  int wraps = 0;
  for (int start = 1; start <= 254; start++) {  // from every number: the gap can also lie across the wrap
    new_board();
    const auto stored = MessageNumbers::Stored{(uint8_t) start, 120, MessageNumbers::check_(start, 120), 0};
    g_flash()[PREF] = {stored.start, stored.gap, stored.check, stored.reserved};
    Bridge a = boot();
    Ear ear;
    use(a, ear, 60, "running", start);
    idle(*a);  // the full gap
    use(a, ear, 2000, "running", start);
    CHECK(ear.heard[0] == start, "starts at %d", start);
    std::set<int> seen(ear.heard.begin() + 1000, ear.heard.end());
    CHECK(seen.size() == 134 && *seen.begin() >= 1 && *seen.rbegin() <= 254, "a round: %d numbers", (int) seen.size());
    int jumps = 0;
    for (size_t i = 1; i < ear.heard.size(); i++) {
      const int step = (ear.heard[i] - ear.heard[i - 1] + 254) % 254;
      jumps += step != 1;
      wraps += ear.heard[i - 1] == 254 && ear.heard[i] == 1;
      CHECK(step >= 1 && step <= 121, "only forward, never by more than 121: %d", step);
    }
    CHECK(jumps > 0 && jumps <= 2060 / 134 + 2, "one jump per round: %d", jumps);
  }
  CHECK(wraps > 1000, "254 is followed by 1: %d", wraps);
}

static void test_flash_writes() {
  for (bool first : {true, false}) {  // a new bridge, and one after a power cut
  if (first) new_board(); else power_cut();
  g_now += 100000;
  Bridge a = boot();
  a->set_mesh_key(KEY);
  a->set_repeats(1);
  g_flash_saves() = 0;
  run(*a, 60000);
  CHECK(g_flash_saves() == 0, "nothing sent: nothing written");
  // An hour of 20 commands a second.
  int while_on_air = 0;
  for (int i = 0; i < 3600 * 20; i++) {
    a->queueCommand(9, a->lamp_frame(9, {0x40}));
    const int before = g_flash_saves();
    for (int ms = 0; ms < 50; ms++) {
      const bool was = on_air;
      const int s = g_flash_saves();
      g_now++; a->loop();
      while_on_air += was && g_flash_saves() != s;
    }
    CHECK(g_flash_saves() == before || (i > 59 * 20 && i < 70 * 20), "written at command %d", i);
  }
  // After a power cut one more: it waits a minute for a quiet moment, no longer.
  const int total = first ? 1 : 2;
  CHECK(g_flash_saves() == total, "an hour of commands: %d writes", g_flash_saves());
  run(*a, 6000);
  CHECK(g_flash_saves() == total, "none after them: %d", g_flash_saves());
  for (int i = 0; i < 2000; i++) {
    a->queueCommand(9, a->lamp_frame(9, {0x40}));
    g_now += 6000; run(*a, 100); g_now += 6000; a->loop();
  }
  CHECK(g_flash_saves() == total && while_on_air == 0, "then none until the next power cut: %d", g_flash_saves());
  }
  // A worn-out flash is tried once a minute at most, and numbers go on.
  power_cut();
  Bridge b = boot();
  g_flash_saves() = 0;
  g_sync_fail() = true;
  Ear ear;
  use(b, ear, 100, "flash fails", 0);
  run(*b, 600000);
  CHECK(g_flash_saves() >= 9 && g_flash_saves() <= 12, "a failing flash: %d tries in 10 min", g_flash_saves());
  g_sync_fail() = false;
  run(*b, 61000);
  power_cut();
  b = boot();
  use(b, ear, 100, "flash works again", 0);
  // Another component's preference can't be written: this one is in flash, so that is no failure.
  power_cut();
  b = boot();
  g_flash_saves() = 0;
  g_sync_other_fails() = true;
  use(b, ear, 60, "another preference fails", 0);
  run(*b, 600000);
  g_sync_other_fails() = false;
  CHECK(g_flash_saves() == 2, "written twice, as always: %d", g_flash_saves());
}

// A bridge that is never quiet for 5 s (questions, resends) is safe for three more power cuts after a minute or so.
static void test_never_quiet() {
  new_board();
  g_now += 100000;
  Ear ear;
  Bridge a = boot();
  use(a, ear, 200, "before", 0);
  for (int cut = 0; cut < 3; cut++) {
    power_cut();
    a = boot();
    use(a, ear, 1, "cut", cut);
  }
  a->set_mesh_key(KEY);
  a->set_repeats(1);
  aired.clear();
  CHECK(a->numbers_.gap() < MessageNumbers::GAP, "less room after the cuts: %d", a->numbers_.gap());
  int longest = 0, since = 0;
  size_t n = 0;
  for (int i = 0; i < 150000; i++) {
    if (i % 2000 == 0) a->queueCommand(9, a->lamp_frame(9, {0x40}));
    run(*a, 1);
    since = aired.size() == n ? since + 1 : 0;
    n = aired.size();
    longest = std::max(longest, since);
  }
  CHECK(longest < 5000, "it was quiet for %d ms", longest);
  CHECK(a->numbers_.gap() == MessageNumbers::GAP, "renewed without a quiet moment: %d", a->numbers_.gap());
}

static void test_every_frame() {
  new_board();
  g_now += 100000;
  std::vector<int> all;
  for (int start = 0; start < 2; start++) {  // the second time after a restart
    Bridge a = boot();
    FastconController &c = *a;
    c.set_mesh_key(KEY);
    c.set_repeats(1); c.set_group_selects(1); c.set_query_retries(0);
    c.setup();
    c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB\n9\t0\t43169\tC");
    aired.clear();
    size_t n = 0;
    auto sends = [&](const char *what) {
      run(c, 1500);
      CHECK(aired.size() > n, "%s: nothing on air", what);
      n = aired.size();
    };
    c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1); sends("one lamp");
    c.lamp_set({7, 8, 9}, true, 120, 0, 0, 255, -1, -1); sends("temporary group");
    c.batch_command({7, 8}, "400000ff0000"); sends("batch");
    c.query_state({8}, 0); sends("question");
    c.effect({7}, "full_color", "", 50, 100); sends("effect");
    c.timers_read(7); sends("timer question");
    c.set_allow_persistent_commands(true);
    c.timer_job_.slot = 1;
    c.timer_job_.timer.hour = 5;
    c.timers_reply_(7, c.light_kvno(7), Bytes(15, 0));
    CHECK(c.timer_job_.phase == FastconController::TimerJob::Phase::WRITE, "the timer list is written next");
    sends("timer list");
    c.timer_job_end_with_("ok", {});
    c.start_pairing({}, 5); sends("pairing");
    c.stop_pairing();
    run(c, 500);
    all.insert(all.end(), aired.begin(), aired.end());
  }
  Ear ear;
  for (int s : all) CHECK(s > 0 && ear.fresh(s), "on air: %d", s);
  for (size_t i = 1; i < all.size(); i++)
    CHECK((all[i] - all[i - 1] + 254) % 254 <= 121, "in turn: %d after %d", all[i], all[i - 1]);
}

int main() {
  for (int idle_every : {0, 1, 3, 50, 133})
    for (bool restarted : {false, true}) test_power_cut_anywhere(idle_every, restarted);
  test_soft_restart();
  test_renewal_and_restarts();
  test_first_start();
  test_rubbish_in_flash();
  test_wrap();
  test_flash_writes();
  test_never_quiet();
  test_every_frame();
  if (failures) printf("%d FAILURE(S)\n", failures);
  else printf("ALL OK\n");
  return failures ? 1 : 0;
}
