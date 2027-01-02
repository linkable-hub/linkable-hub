// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of ask_after_start (fastcon_startup.h, fastcon_startup.cpp): after a start the bridge asks its lamps what they
// show. Virtual lamps that miss questions, stay silent, or answer late; a user, pairing, a hold and a linked bridge that
// come first; and that nothing but status queries is sent.
#include <algorithm>
#include <array>
#include <cstdio>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_group_light.h"
#include "fastcon_light.h"
#undef private
#undef protected
#include "fastcon_color_helpers.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"
#include "esphome/components/ota/ota_backend.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using light::ColorMode;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;

struct Aired { uint32_t t; Bytes rf; };
static std::vector<Aired> air;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
static bool radio_refuses = false;
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  if (radio_refuses) return -1;
  air.push_back({g_now, cur});
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0, checks = 0;
#define CHECK(cond) do { checks++; if (!(cond)) { printf("FAIL: %s (line %d)\n", #cond, __LINE__); failures++; } } while (0)
static const Bytes RED100_SAID = {0x64, 0, 0xff, 0, 0, 0};  // on, 100/127, red
static const Bytes OFF_SAID = {0x00, 0, 0xff, 0, 0, 0};

static const Key KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};

// "query(1,2) " for a status query, "cmd " for anything else.
static Bytes asked_by(const Bytes &rf, bool &query) {
  Bytes dw(rf.size()), ids;
  query = false;
  if (bridge_frame_layout(rf.data(), rf.size(), dw.data()) != BRIDGE_FRAME_LONG || dw.size() < 24) return ids;
  Bytes p(18);
  for (size_t i = 0; i < 18; i++) p[i] = dw[6 + i] ^ KEY[i & 3];
  if (p[0] != 0 || p[1] != 0x40) return ids;
  query = true;
  for (int i = 0; i < 104; i++)
    if ((p[5 + (i >> 3)] >> (i & 7)) & 1) ids.push_back(p[4] + i);
  return ids;
}
static Bytes answer(uint8_t addr, const Bytes &data, uint8_t seq, const std::array<uint8_t, 4> &key = KEY) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>(data.size() << 4)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, key[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = t;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ key[i & 3];
  return f;
}

struct Rig {
  FastconController c;
  std::vector<std::unique_ptr<FastconLight>> lights;
  std::vector<std::unique_ptr<light::LightState>> states;
  std::vector<LampReport> reports;
  std::vector<LightEntityReport> entities;
  uint8_t seq{0};
  std::function<Bytes(uint8_t)> lamps;  // what a lamp answers; empty = nothing
  size_t answered{0};
  explicit Rig(bool reports_on = true, uint32_t start = 1000000, bool entities_on = true) {
    g_now = start;
    radio_refuses = false;
    air.clear();
    g_log().clear();
    ota::get_global_ota_callback()->listeners.clear();
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    c.set_ask_after_start(true);
    if (reports_on) c.add_on_lamp_report_callback([this](const LampReport &r) { reports.push_back(r); });
    if (entities_on) c.add_on_light_entity_callback([this](const LightEntityReport &r) { entities.push_back(r); });
  }
  FastconLight *add(FastconLight *l, const char *name) {
    lights.emplace_back(l);
    states.push_back(std::make_unique<light::LightState>());
    states.back()->name = name;
    states.back()->current_values.on = false;  // what ESPHome restored
    states.back()->object_id = std::string("id_") + name;
    l->set_controller(&c);
    l->set_state_from_replies(true);
    l->set_color_interlock(true);
    l->setup_state(states.back().get());
    return l;
  }
  FastconLight *lamp(uint8_t id, const char *name = "Lamp") { return add(new FastconLight(id), name); }
  void boot() {
    for (auto &l : lights) l->setup();
    for (size_t i = 0; i < lights.size(); i++) lights[i]->write_state(states[i].get());
    c.setup();
  }
  void run(uint32_t ms) {
    const uint32_t step = ms > 60000 ? 10 : 1;  // the long waits in bigger steps, or this test takes minutes
    for (uint32_t i = 0; i < ms; i += step) {
      g_now += step;
      for (auto &l : lights) l->loop();
      c.loop();
      for (; answered < air.size(); answered++) {
        bool q;
        const Bytes ids = asked_by(air[answered].rf, q);
        if (!q || !lamps) continue;
        for (uint8_t id : ids)
          if (const Bytes d = lamps(id); !d.empty()) hear(id, d);
      }
    }
  }
  void hear(uint8_t id, const Bytes &d, int rssi = -61, int copies = 17) {
    esp32_ble::BLEScanResult adv{};
    adv.rssi = rssi;
    c.cur_advert_ = &adv;
    const Bytes f = answer(id, d, ++seq);
    for (int i = 0; i < copies; i++) c.pairing_handle_frame_(f.data(), f.size(), true);
    c.cur_advert_ = nullptr;
  }
  void press(size_t i, bool on) {  // the user, in Home Assistant
    states[i]->current_values.on = on;
    lights[i]->update_state(states[i].get());
    lights[i]->write_state(states[i].get());
  }
  bool on(size_t i) const { return states[i]->current_values.is_on(); }
};

// What went out since index `from`, and whom the questions named.
struct Sent { int queries{0}, commands{0}; std::vector<uint8_t> ids; };
static Sent sent(size_t from = 0) {
  Sent s;
  for (size_t i = from; i < air.size(); i++) {
    bool q;
    const Bytes ids = asked_by(air[i].rf, q);
    (q ? s.queries : s.commands)++;
    s.ids.insert(s.ids.end(), ids.begin(), ids.end());
  }
  std::sort(s.ids.begin(), s.ids.end());
  s.ids.erase(std::unique(s.ids.begin(), s.ids.end()), s.ids.end());
  return s;
}
static int asked_times(uint8_t id) {
  int n = 0;
  for (auto &a : air) {
    bool q;
    const Bytes ids = asked_by(a.rf, q);
    n += q && std::count(ids.begin(), ids.end(), id) > 0;
  }
  return n;
}

// ---- the plan alone -------------------------------------------------------------------------------------------------

static void test_plan() {
  StartupAsk s;
  for (int id : {5, 6, 200}) s.add(id, 1000);
  s.add(5, 1000);
  CHECK(s.size() == 3);
  s.begin(1000);
  uint8_t ids[8];
  auto next = [&](uint32_t now) {
    const uint8_t n = s.next(now, ids, 8, [](uint8_t) { return false; });
    return Bytes(ids, ids + n);
  };
  CHECK(next(10999).empty());
  CHECK((next(11000) == Bytes{5, 6}));  // 200 is too far away for the same question
  s.asked(ids, 2, 11000, 6500);
  CHECK(next(17000).empty());
  CHECK((next(17500) == Bytes{200}));
  s.asked(ids, 1, 17500, 6500);
  s.heard(200);
  CHECK(s.known(200) == StartupAsk::Known::HEARD && s.known(5) == StartupAsk::Known::NO);
  s.shown(6);
  CHECK((s.not_heard() == Bytes{5}));
  CHECK(next(37499).empty());
  CHECK((next(37500) == Bytes{5}));
  // Not sent: asked again soon, and it doesn't count.
  s.asked(ids, 1, 37500, 6500);
  s.not_asked(38000);
  uint32_t t = 38000;
  std::vector<uint32_t> at;
  while (!s.finished(t) && at.size() < 20) {
    t += 100;
    if (next(t).empty()) continue;
    s.asked(ids, 1, t, 6500);
    at.push_back(t);
  }
  CHECK(at.size() == 5);  // 6 with the first
  for (size_t i = 2; i < at.size(); i++) CHECK(at[i] - at[i - 1] > at[i - 1] - at[i - 2]);
  CHECK(s.known(5) == StartupAsk::Known::NO && s.known(99) == StartupAsk::Known::COMMANDED);
  s.commanded(0);  // some group: nobody knows whether this lamp is in it
  CHECK(s.not_heard() == std::vector<uint8_t>{5});
  s.commanded(5);
  CHECK(s.not_heard().empty());
}

// An action commands the lamp, not its light: the lamp counts as commanded and is still asked, until the light shows it.
static void test_plan_commanded_and_shown() {
  for (int how = 0; how < 3; how++) {
    StartupAsk s;
    s.add(5, 1000);
    s.begin(1000);
    uint8_t ids[8];
    const auto due = [&](uint32_t now) { return s.next(now, ids, 8, [](uint8_t) { return false; }); };
    s.commanded(5);
    CHECK(s.not_heard().empty() && s.known(5) == StartupAsk::Known::COMMANDED && !s.finished(1000));
    CHECK(due(11000) == 1);
    if (how == 0) s.shown(5);
    if (how == 1) s.heard(5);
    CHECK(s.finished(11000) == (how < 2) && due(11000) == (how < 2 ? 0 : 1));
    s.commanded(5);  // later: its light has shown the lamp's state once, as at any other time
    CHECK(s.finished(11000) == (how < 2));
  }
  StartupAsk s;
  s.add(5, 1000);
  s.shown(5);
  s.shown(9);  // not one of ours
  CHECK(s.known(5) == StartupAsk::Known::COMMANDED && s.not_heard().empty() && s.finished(1000));
}

static void test_clock_wrap() {
  StartupAsk s;
  s.add(5, 0xffffff00u);
  s.begin(0xffffff00u);
  uint8_t ids[8];
  CHECK(s.next(0xffffffffu, ids, 8, [](uint8_t) { return false; }) == 0);
  CHECK(s.next(0xffffff00u + 10000, ids, 8, [](uint8_t) { return false; }) == 1);
}

// Silent in every round: every 15 minutes, never more often than one question a minute, across the clock's wrap too.
static void test_plan_late() {
  for (uint32_t start : {1000u, 0xffffffffu - 1000000u, 0xffffffffu - 2500000u, 0x7fffffffu - 2000000u}) {
    for (int lamps : {1, 8, 23, 60}) {
      StartupAsk s;
      for (int id = 1; id <= lamps; id++) s.add(id, start);
      s.begin(start);
      uint8_t ids[8];
      const auto none = [](uint8_t) { return false; };
      std::map<uint8_t, std::vector<uint32_t>> late;
      int questions = 0;
      uint32_t last = 0;
      for (uint32_t t = 0; t < 5 * 3600000u; t += 100) {
        const uint32_t now = start + t;
        uint8_t n = s.next(now, ids, 8, none);
        if (n == 0 && (n = s.next_late(now, ids, 8, none)) > 0) {
          CHECK(s.finished(now) && !s.idle(now));
          CHECK(questions == 0 || t - last >= 60000);
          last = t;
          questions++;
          for (int i = 0; i < n; i++) late[ids[i]].push_back(t);
        }
        if (n > 0) s.asked(ids, n, now, 6500);
      }
      CHECK(late.size() == static_cast<size_t>(lamps));
      for (auto &l : late) {
        CHECK(l.second.size() >= 17);
        for (size_t i = 1; i < l.second.size(); i++)
          CHECK(l.second[i] - l.second[i - 1] >= 900000 && l.second[i] - l.second[i - 1] < 970000);
      }
      CHECK(questions <= 19 * ((lamps + 7) / 8));
    }
  }
  // Not sent, or nobody listened: soon again, but not before the minute is over, and it stays a late one.
  StartupAsk s;
  s.add(5, 0);
  s.begin(0);
  uint8_t ids[8];
  const auto none = [](uint8_t) { return false; };
  uint32_t t = 0;
  for (; s.next_late(t, ids, 8, none) == 0; t += 100)
    if (s.next(t, ids, 8, none) > 0) s.asked(ids, 1, t, 6500);
  for (int i = 0; i < 20; i++) {
    s.asked(ids, 1, t, 6500);
    CHECK(s.waiting(t + 1));
    s.not_asked(t + 10);
    const uint32_t from = t;
    for (; s.next_late(t, ids, 8, none) == 0; t += 100) CHECK(s.next(t, ids, 8, none) == 0);
    CHECK(t - from >= 60000 && t - from <= 60100);
  }
  s.shown(5);
  CHECK(s.next_late(t, ids, 8, none) == 0 && s.idle(t));
}

// IDs so far apart that each needs its own question: more than fit in 15 minutes, and still everyone has a turn.
static void test_plan_late_in_turn() {
  StartupAsk s;
  s.begin(0);
  for (int id = 1; id <= 40; id++) s.add(id, 0);
  uint8_t ids[1];
  const auto none = [](uint8_t) { return false; };
  std::map<uint8_t, int> late;
  for (uint32_t t = 0; t < 6 * 3600000u; t += 500) {
    uint8_t n = s.next(t, ids, 1, none);
    if (n == 0 && (n = s.next_late(t, ids, 1, none)) > 0) late[ids[0]]++;
    if (n > 0) s.asked(ids, 1, t, 6500);
  }
  CHECK(late.size() == 40);
  int least = 1000, most = 0;
  for (auto &l : late) least = std::min(least, l.second), most = std::max(most, l.second);
  CHECK(most - least <= 1);
}

// ---- the bridge -----------------------------------------------------------------------------------------------------

static void test_lights_show_what_the_lamps_say() {
  Rig r;
  text_sensor::TextSensor sensor;
  r.c.set_not_heard_sensor(&sensor);
  for (int id = 1; id <= 10; id++) r.lamp(id);
  r.boot();
  r.lamps = [](uint8_t id) { return id % 2 ? RED100_SAID : OFF_SAID; };
  r.run(9000);
  CHECK(air.empty() && !r.c.state_known(1) && sensor.state == "1, 2, 3, 4, 5, 6, 7, 8, 9, 10");
  r.run(20000);
  for (int id = 1; id <= 10; id++) {
    CHECK(r.on(id - 1) == (id % 2 == 1));
    CHECK(r.c.state_known(id));
  }
  CHECK(sensor.state == "none");
  const Sent s = sent();
  CHECK(s.commands == 0 && s.queries == 2 && s.ids.size() == 10);  // 8 and 2, nobody twice
  r.run(3600000);
  CHECK(sent().queries == 2 && !r.c.pairing_);
  // What it said is not measured against the state from before the restart.
  for (auto &e : r.reports) CHECK(e.verdict != "different");
  CHECK(!r.reports.empty() && r.reports.back().known == "true");
}

// Each lamp misses its first two questions, and 6 of 10 after that.
static void test_lamps_that_miss_questions() {
  int known = 0, rigs = 40, queries = 0;
  uint32_t dice = 12345;
  for (int n = 0; n < rigs; n++) {
    Rig r;
    std::map<uint8_t, int> heard;
    for (int id = 1; id <= 5; id++) r.lamp(id);
    r.boot();
    r.lamps = [&](uint8_t id) {
      dice = dice * 1103515245u + 12345u;
      return ++heard[id] <= 2 || (dice >> 16) % 10 < 6 ? Bytes{} : RED100_SAID;
    };
    r.run(20 * 60000);
    for (int id = 1; id <= 5; id++) known += r.c.state_known(id) && r.on(id - 1);
    CHECK(sent().commands == 0);
    queries += sent().queries;
  }
  CHECK(known >= rigs * 5 * 98 / 100);
  CHECK(queries <= rigs * 5 * 18);
}

static void test_a_silent_lamp_is_asked_now_and_then() {
  Rig r;
  r.lamp(7);
  r.lamp(8);
  r.boot();
  r.lamps = [](uint8_t id) { return id == 8 ? RED100_SAID : Bytes{}; };
  r.run(25 * 60000);
  CHECK(asked_times(7) == 6 * 3 && asked_times(8) == 1);  // each question has 2 repeats
  const size_t mark = air.size();
  r.run(5 * 3600000);
  CHECK((sent(mark).ids == Bytes{7}) && sent(mark).commands == 0);  // never the one that answered
  CHECK(sent(mark).queries >= 19 * 3 && sent(mark).queries <= 20 * 3);  // every 15 minutes, with 2 repeats each
  CHECK(!r.c.state_known(7) && !r.on(0) && r.on(1));
  r.c.lamp_report({7});
  r.run(1000);
  CHECK(r.reports.back().light_id == "7" && r.reports.back().known == "false" && r.reports.back().on.empty());
}

// A wall switch that is turned on hours after the bridge started.
static void test_power_hours_later() {
  Rig r;
  text_sensor::TextSensor sensor;
  r.c.set_not_heard_sensor(&sensor);
  for (int id = 1; id <= 4; id++) r.lamp(id);
  r.boot();
  r.lamps = [](uint8_t id) { return id == 1 ? OFF_SAID : Bytes{}; };
  r.run(6 * 3600000);
  CHECK(sensor.state == "2, 3, 4" && !r.on(1));
  r.lamps = [](uint8_t id) { return id == 4 ? Bytes{} : RED100_SAID; };
  r.run(17 * 60000);
  CHECK(sensor.state == "4" && r.on(1) && r.on(2) && !r.on(0) && !r.on(3));
  const size_t mark = air.size();
  r.run(2 * 3600000);
  CHECK((sent(mark).ids == Bytes{4}) && sent(mark).commands == 0);
  r.press(3, true);  // its light sends a command: known, and the asking ends for good
  const size_t later = air.size();
  r.run(2 * 3600000);
  CHECK(sent(later).queries == 0 && sensor.state == "none");
}

// 60 lamps without power cost at most one question for 8 of them per minute: the bridge listens 48 s in 15 minutes.
static void test_many_absent_lamps() {
  Rig r(false, 0xffffffffu - 2 * 3600000u, false);  // the clock wraps on the way
  for (int id = 1; id <= 60; id++) r.lamp(id);
  r.boot();
  r.run(60 * 60000);
  const size_t mark = air.size();
  uint32_t listening = 0, longest = 0, since = 0;
  for (uint32_t t = 0; t < 2 * 3600000u; t += 100) {
    for (int i = 0; i < 10; i++) { g_now += 10; r.c.loop(); }
    listening += r.c.pairing_ ? 100 : 0;
    since = r.c.pairing_ ? since + 100 : 0;
    longest = std::max(longest, since);
  }
  const Sent s = sent(mark);
  CHECK(s.ids.size() == 60 && s.commands == 0);
  CHECK(s.queries >= 7 * 8 * 3 && s.queries <= 8 * 8 * 3);
  CHECK(listening <= 8 * 8 * 7000u && longest <= 7000);
}

// Readback and a late question are due at the same moment: readback first, it follows a command of the user.
static void test_readback_before_a_late_question() {
  Rig r;
  r.lamp(7);
  r.lamp(40);
  r.c.set_readback(5000, 0);
  r.lamps = [](uint8_t id) { return id == 40 ? OFF_SAID : Bytes(); };
  r.boot();
  r.run(25 * 60000);
  r.c.hold_asking(1000000);
  r.run(980000);
  r.press(1, true);
  const size_t mark = air.size();
  r.run(21000);
  std::vector<Bytes> asked;
  for (size_t i = mark; i < air.size(); i++) {
    bool q;
    const Bytes ids = asked_by(air[i].rf, q);
    if (q) asked.push_back(ids);
  }
  CHECK(!asked.empty() && asked[0] == Bytes{40});
}

// A hold (a show, a stream), pairing, a waiting pairing offer, an update and readback go before a late question.
static void test_late_questions_come_last() {
  for (int what = 0; what < 5; what++) {
    Rig r;
    r.lamp(7);
    bool busy = false;
    r.c.add_startup_wait([&]() { return busy; });
    r.boot();
    r.run(25 * 60000);
    const size_t mark = air.size();
    const auto ota = [](ota::OTAState s) { ota::get_global_ota_callback()->notify_ota_state(s); };
    for (int i = 0; i < 20; i++) {
      if (what == 0) r.c.hold_asking(200000);
      if (what == 1) { r.c.pairing_ = true; r.c.listen_only_ = false; r.c.pairing_until_ = g_now + 200000; }
      if (what == 2) busy = true;
      if (what == 3) ota(i == 0 ? ota::OTA_STARTED : ota::OTA_IN_PROGRESS);
      if (what == 4) r.c.external_scan_busy_ = []() { return true; };
      r.run(180000);
      CHECK(sent(mark).queries == 0);
    }
    if (what == 1) r.c.stop_pairing();
    busy = false;
    if (what == 3) ota(ota::OTA_ABORT);
    if (what == 4) r.c.external_scan_busy_ = nullptr;
    r.run(90000);
    CHECK(sent(mark).queries > 0);
  }
  // A command that comes while the bridge listens goes out at once, and an answer from before it changes nothing.
  Rig r;
  r.lamp(7);
  r.lights[0]->set_state_reply_hold(0);
  r.boot();
  r.run(25 * 60000);
  CHECK(r.c.startup_hold() == 0);
  const size_t mark = air.size();
  while (air.size() == mark) r.run(1);
  CHECK(r.c.startup_hold() == 3000);
  r.run(1000);
  r.press(0, true);
  const uint32_t t = g_now;
  while (sent(mark).commands == 0 && g_now - t < 5000) r.run(1);
  CHECK(g_now - t <= 60);
  r.run(300);
  r.hear(7, OFF_SAID);
  r.run(10);
  CHECK(r.on(0));
  const size_t later = air.size();
  r.run(3600000);
  CHECK(sent(later).queries == 0);
}

static void test_late_questions_over_the_link() {
  Rig a;
  for (int id = 1; id <= 3; id++) a.lamp(id);
  std::vector<Bytes> told;
  bool linked = true;
  a.c.set_readback_elsewhere([&]() { return linked; }, nullptr);
  a.c.set_ask_elsewhere([&](const uint8_t *ids, size_t n) { told.push_back(Bytes(ids, ids + n)); });
  a.boot();
  a.run(25 * 60000);
  CHECK(told.size() == 6);
  a.run(3600000);
  CHECK(told.size() == 10 && (told.back() == Bytes{1, 2, 3}) && air.empty());
  ota::get_global_ota_callback()->notify_ota_state(ota::OTA_STARTED);
  a.run(3600000);
  CHECK(told.size() == 10);
}

// Whenever the user presses, that command goes out at once, wins over any answer, and the lamp is not asked any more.
static void test_the_user_comes_first() {
  for (uint32_t press = 9000; press < 18000; press += 61) {
    Rig r;
    r.lamp(7);
    r.lamp(8);
    r.lights[0]->set_state_reply_hold(press % 2 ? 3000 : 0);
    r.boot();
    r.lamps = [](uint8_t id) { return id == 7 ? OFF_SAID : Bytes{}; };
    r.run(press);
    const size_t mark = air.size();
    r.lamps = nullptr;
    r.press(0, true);
    const uint32_t t = g_now;
    while (sent(mark).commands == 0 && g_now - t < 5000) r.run(1);
    CHECK(g_now - t <= 60);
    r.run(300);
    r.hear(7, OFF_SAID);  // a late copy of an answer from before the command
    r.run(10);
    CHECK(r.on(0));
    const size_t later = air.size();
    r.run(25 * 60000);
    for (uint8_t id : sent(later).ids) CHECK(id != 7);
    CHECK(r.on(0) && r.c.state_known(7) && sent(later).commands == 0);
  }
}

static void test_a_command_from_every_light_ends_it() {
  Rig r;
  r.lamp(7);
  r.lamp(8);
  r.boot();
  r.press(0, true);
  r.press(1, true);
  r.run(25 * 60000);
  CHECK(sent().queries == 0 && r.c.state_known(7) && r.c.state_known(8));
}

// An action changes the lamp, not its light: whenever it comes, the lamp is asked afterwards, and the light follows.
static void test_an_action_is_not_the_lights_own_command() {
  for (uint32_t at = 0; at < 20000; at += 487) {
    Rig r;
    text_sensor::TextSensor sensor;
    r.c.set_not_heard_sensor(&sensor);
    r.lamp(7);
    r.boot();
    r.run(at);
    r.lamps = [](uint8_t) { return OFF_SAID; };  // what is still on the way is from before the command
    r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
    r.run(20);
    CHECK(sensor.state == "none" && r.c.state_known(7) && !r.on(0));
    r.lamps = [](uint8_t) { return RED100_SAID; };
    r.run(2 * 60000);
    CHECK(r.on(0));
    const size_t mark = air.size();
    r.run(25 * 60000);
    CHECK(sent(mark).queries == 0 && r.on(0));  // it answered: not asked again
  }
  // One that never answers is asked now and then, like any other: its light still shows something else.
  Rig s;
  s.lamp(7);
  s.boot();
  s.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  s.run(25 * 60000);
  const size_t mark = air.size();
  CHECK(sent().queries > 0);
  s.run(3600000);
  CHECK(sent(mark).queries == 4 * 3 && sent(mark).commands == 0 && s.c.state_known(7) && !s.on(0));
}

static void test_pairing_and_holds_come_first() {
  Rig r;
  r.lamp(7);
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.c.hold_asking(60000);  // a show or a stream
  r.run(59000);
  CHECK(air.empty());
  r.run(5000);
  CHECK(sent().queries == 1 && r.on(0));

  Rig p;
  p.lamp(7);
  p.boot();
  p.c.pairing_ = true;  // pairing runs: nothing else is asked
  p.c.listen_only_ = false;
  p.c.pairing_until_ = g_now + 50000;
  p.run(49000);
  CHECK(sent().queries == 0 && p.c.pairing_);
  p.c.stop_pairing();
  p.lamps = [](uint8_t) { return RED100_SAID; };
  p.run(10000);
  CHECK(sent().queries == 1 && p.on(0));

  // Held in the middle of a question: that one doesn't count.
  Rig h;
  h.lamp(7);
  h.boot();
  while (air.empty()) h.run(1);
  h.c.hold_asking(30000);
  h.run(29000);
  CHECK(asked_times(7) == 1);
  h.lamps = [](uint8_t) { return RED100_SAID; };
  h.run(5000);
  CHECK(h.on(0));
}

static void test_two_bridges() {
  // The one that leaves the asking to the other.
  Rig r;
  r.lamp(7);
  bool linked = true;
  r.c.set_readback_elsewhere([&]() { return linked; }, nullptr);
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(25 * 60000);
  CHECK(air.empty() && !r.c.state_known(7));
  linked = false;  // the link is down: it asks by itself
  r.run(10000);
  CHECK(sent().queries == 1 && r.on(0));

  // The one that has the other ask.
  Rig a;
  a.lamp(7);
  a.lamp(8);
  std::vector<Bytes> told;
  a.c.set_readback_elsewhere([]() { return true; }, nullptr);
  a.c.set_ask_elsewhere([&](const uint8_t *ids, size_t n) { told.push_back(Bytes(ids, ids + n)); });
  a.boot();
  a.run(12000);
  CHECK(told.size() == 1 && (told[0] == Bytes{7, 8}));
  a.c.remote_reply(7, 0, RED100_SAID);
  CHECK(a.on(0) && a.c.state_known(7));
  a.run(25 * 60000);
  CHECK(air.empty() && told.size() == 6 && (told[1] == Bytes{8}));
}

// An open pairing offer, or a command that waits for the other bridge.
static void test_others_come_first() {
  Rig r;
  r.lamp(7);
  bool busy = true;
  r.c.add_startup_wait([]() { return false; });
  r.c.add_startup_wait([&]() { return busy; });
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(30 * 60000);
  CHECK(air.empty() && !r.c.state_known(7));
  busy = false;
  r.run(1000);
  CHECK(sent().queries == 1 && r.on(0));
}

// The link goes down while the other bridge asks: that question doesn't count, and this bridge asks soon.
static void test_the_link_goes_down() {
  Rig r;
  r.lamp(7);
  bool linked = true;
  int told = 0;
  r.c.set_readback_elsewhere([&]() { return linked; }, nullptr);
  r.c.set_ask_elsewhere([&](const uint8_t *, size_t) { told++; });
  r.boot();
  r.run(12000);
  CHECK(told == 1 && air.empty());
  linked = false;
  r.run(4000);
  CHECK(sent().queries == 1);
  r.run(25 * 60000);
  CHECK(asked_times(7) == 6 * 3 && told == 1);
}

// Nothing but the start-up questions: no reports, no readback, and with the delivery manager beside them.
static void test_alone_and_with_delivery() {
  Rig r(false, 1000000, false);
  r.lamp(7);
  r.lamp(8);
  r.c.set_delivery(true);
  r.boot();
  r.lamps = [](uint8_t id) { return id == 8 ? RED100_SAID : Bytes{}; };
  r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  r.run(30000);
  CHECK(r.c.state_known(7) && r.on(1) && r.c.state_known(8));
}

static void test_with_readback() {
  Rig r;
  for (int id = 1; id <= 12; id++) r.lamp(id);
  r.c.set_readback(5000, 60000);
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(30000);
  for (int id = 1; id <= 12; id++) CHECK(r.c.state_known(id));
  CHECK(sent().commands == 0);
  const size_t mark = air.size();
  r.run(10 * 60000);
  CHECK(sent(mark).queries >= 8 && sent(mark).queries <= 11);  // its turns go on as usual
}

// ESPHome restores a running lamp effect: nothing is sent, and an answer of a lamp that is on changes nothing.
static void test_a_restored_effect() {
  Rig r;
  FastconLight *l = r.lamp(7);
  r.states[0]->current_values.on = true;
  l->lamp_effect_ = "full_color";
  r.boot();
  const light::LightColorValues before = r.states[0]->current_values;
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(60000);
  CHECK(l->lamp_effect_ != nullptr && r.states[0]->current_values == before);
  CHECK(sent().commands == 0 && sent().queries == 1 && r.c.state_known(7));
}

static void test_off_unless_asked_for() {
  Rig r;
  r.c.set_ask_after_start(false);
  r.lamp(7);
  r.boot();
  r.run(25 * 60000);
  CHECK(air.empty() && r.c.state_known(7));
  Rig q;  // a light without state_from_replies is never asked about
  q.lamp(7)->set_state_from_replies(false);
  q.boot();
  q.run(25 * 60000);
  CHECK(air.empty() && q.c.state_known(7));
}

int main() {
  test_plan();
  test_plan_commanded_and_shown();
  test_clock_wrap();
  test_plan_late();
  test_plan_late_in_turn();
  test_lights_show_what_the_lamps_say();
  test_lamps_that_miss_questions();
  test_a_silent_lamp_is_asked_now_and_then();
  test_power_hours_later();
  test_many_absent_lamps();
  test_late_questions_come_last();
  test_readback_before_a_late_question();
  test_late_questions_over_the_link();
  test_the_user_comes_first();
  test_a_command_from_every_light_ends_it();
  test_an_action_is_not_the_lights_own_command();
  test_pairing_and_holds_come_first();
  test_two_bridges();
  test_others_come_first();
  test_the_link_goes_down();
  test_alone_and_with_delivery();
  test_with_readback();
  test_a_restored_effect();
  test_off_unless_asked_for();
  printf("startup: %d checks, %d failures\n", checks, failures);
  return failures != 0;
}
