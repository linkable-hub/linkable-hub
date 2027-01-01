// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the lamp reports (fastcon_lamp_report.h, fastcon_report.cpp) and this bridge's own readback. First the
// table alone: verdicts, copies of one answer, answers from before a command, rate limits, a full table, the clock's
// wraparound. Then the controller with light entities: what counts as expected after each kind of command, who asks and
// when, that commands go first, backing off, holding, and that nothing but status queries is sent by itself.
#include <algorithm>
#include <array>
#include <cstdio>
#include <functional>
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
static void expect(const std::string &got, const std::string &want, int line) {
  checks++;
  if (got == want) return;
  printf("FAIL (line %d)\n  got  '%s'\n  want '%s'\n", line, got.c_str(), want.c_str());
  failures++;
}
#define SAYS(got, want) expect(got, want, __LINE__)

// ---- the table alone ------------------------------------------------------------------------------------------------

static const Bytes RED100 = {0xe4, 0, 0xff, 0, 0, 0};       // sent: on, 100/127, red
static const Bytes RED100_SAID = {0x64, 0, 0xff, 0, 0, 0};  // reported
static const Bytes OFF_SAID = {0x00, 0, 0xff, 0, 0, 0};     // off, with the last color
static FastconReportedState said(const Bytes &d) { return fastcon_decode_state(d.data(), d.size()); }

struct Table {
  LampReports r;
  uint32_t now;
  bool pending{false};
  std::vector<LampReport> out;
  explicit Table(uint32_t start = 1000000) : now(start) {}
  void run(uint32_t ms) {
    for (uint32_t i = 0; i < ms; i += 10) {
      now += 10;
      const uint8_t id = r.next(now, [this](uint8_t) { return pending; });
      if (id != 0) out.push_back(r.take(id, pending, now));
    }
  }
  std::string verdicts() {  // of the events since the last call
    std::string s;
    for (auto &e : out) s += e.light_id + ":" + e.verdict + " ";
    out.clear();
    return s;
  }
  void ask(uint8_t id) { r.question(id, false, false, now); }
  bool hear(uint8_t id, const Bytes &d, uint8_t seq, int rssi = -60, bool counts = true) {
    return r.heard(id, said(d), rssi, seq, counts, now);
  }
};

static void test_what_a_command_asks_for() {
  auto want = [](const Bytes &d) {
    DeliveryWant w;
    if (!want_of_light_data(d.data(), d.size(), w)) return std::string("?");
    if (!w.on) return std::string("off");
    std::string s = std::to_string(delivery_bri7_of(w.brightness));
    if (w.white) s += " white";
    if (w.check_color) s += " " + std::to_string(w.red) + "," + std::to_string(w.green) + "," + std::to_string(w.blue);
    return s;
  };
  SAYS(want({0x00}), "off");
  SAYS(want({0x80}), "?");  // power alone
  SAYS(want({0xe4, 1, 2, 3, 0, 0}), "100 2,3,1");
  SAYS(want({0xe4, 0, 0, 0, 127, 127}), "100 white");  // the values of the white channels are not reported, that there is no color is
  SAYS(want({0xe4, 1, 2}), "?");
  SAYS(want({}), "?");
  for (int b = 1; b < 128; b++) SAYS(want({static_cast<uint8_t>(0x80 | b)}), std::to_string(b));  // brightness only
}

static void test_copies_are_one_answer() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now);
  t.run(5000);
  CHECK(t.out.empty());  // nobody asked or heard it
  t.ask(7);
  t.run(100);
  int fresh = 0;
  for (int i = 0; i < 17; i++) {  // 17 copies over 2 s, one of them stronger
    fresh += t.hear(7, RED100_SAID, 40, i == 9 ? -50 : -70);
    t.run(120);
  }
  t.run(20000);
  CHECK(fresh == 1 && t.out.size() == 2 && t.out[0].verdict == "asking");
  const LampReport e = t.out[1];
  SAYS(e.light_id + e.verdict + e.on + e.brightness + "," + e.red + "," + e.green + "," + e.blue, "7confirmedtrue201,255,0,0");
  SAYS(e.expected_on + e.expected_brightness + "," + e.expected_red + "," + e.expected_green + "," + e.expected_blue +
           e.expected_from, "true201,255,0,0command");
  SAYS(e.heard_by + e.questions + e.answers, "this11");
  t.out.clear();
  t.r.request({7}, t.now);
  t.run(100);
  CHECK(t.out.size() == 1);
  SAYS(t.out[0].signal + t.out[0].signal_best, "-50-50");
  // The same number again later is another answer (lamps count to 255 and start again).
  CHECK(t.hear(7, RED100_SAID, 40));
}

// Copies count from the last one, not the first: a long burst (relays) is still one answer.
static void test_a_long_burst_is_one_answer() {
  Table t;
  int fresh = 0;
  for (int i = 0; i < 60; i++) {
    fresh += t.hear(7, RED100_SAID, 40);
    t.run(120);
  }
  CHECK(fresh == 1);
}

static void test_confirmed_and_different() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now);
  auto after = [&](const Bytes &d, uint8_t seq) {
    t.run(4000);
    t.hear(7, d, seq);
    t.run(3000);
    return t.verdicts();
  };
  SAYS(after({0x62, 4, 0xfb, 4, 0, 0}, 1), "7:confirmed ");  // within the delivery manager's tolerance
  SAYS(after({0x61, 0, 0xff, 0, 0, 0}, 2), "7:different ");
  SAYS(after({0x64, 5, 0xff, 0, 0, 0}, 3), "7:different ");
  SAYS(after(OFF_SAID, 4), "7:different ");
  SAYS(after(RED100_SAID, 5), "7:confirmed ");
  // Off: the color is what it was, and is not compared.
  const Bytes off = {0};
  t.r.commanded(7, &off, false, t.now);
  t.run(4000);
  t.out.clear();
  SAYS(after(OFF_SAID, 6), "7:confirmed ");
  t.r.request({}, t.now);
  t.run(100);
  SAYS(t.out[0].expected_on + "," + t.out[0].expected_brightness + "," + t.out[0].expected_red, "false,,");
  t.out.clear();
  // Brightness only: whatever the color.
  const Bytes dim = {0x90};
  t.r.commanded(7, &dim, false, t.now);
  t.run(4000);
  t.out.clear();
  SAYS(after({0x10, 9, 9, 9, 0, 0}, 7), "7:confirmed ");
  // White: a color in the answer means that the lamp missed the command. No color confirms it if the answer says white in
  // its last two bytes, as RGBW lamps do; without them it may be a type that doesn't report white like this.
  const Bytes white = {0xe4, 0, 0, 0, 127, 127};
  t.r.commanded(7, &white, false, t.now);
  t.run(4000);
  t.out.clear();
  SAYS(after(RED100_SAID, 20), "7:different ");
  SAYS(after({0x64, 0, 0, 0, 0xff, 0xff}, 21), "7:confirmed ");
  SAYS(after({0x64, 0, 0, 1, 0xff, 0xff}, 22), "7:different ");
  SAYS(after({0x64, 0, 0, 0, 0, 0}, 23), "7:unknown ");
  SAYS(after({0x64, 0, 0, 0, 0, 0xff}, 24), "7:confirmed ");
  SAYS(after({0x50, 0, 0, 0, 0xff, 0xff}, 25), "7:different ");
  t.r.commanded(7, &dim, false, t.now);
  t.run(4000);
  t.out.clear();
  // Unreadable layout, or nothing expected.
  SAYS(after({0x10, 9}, 8), "7:unknown ");
  t.hear(8, RED100_SAID, 1);
  t.run(3000);
  SAYS(t.verdicts(), "8:unknown ");
}

// Lamps with both whites report the mix; a type whose answer to white is not known is judged on the rest.
static void test_warm_and_cold_white() {
  Table t;
  const Bytes white = {0xff, 0, 0, 0, 0xff, 0};
  t.r.commanded(7, &white, false, t.now);
  auto after = [&](const Bytes &d, uint8_t seq) {
    t.run(4000);
    t.hear(7, d, seq);
    t.run(3000);
    std::string s;
    for (auto &e : t.out) s += e.verdict + " " + e.brightness + " " + e.red + e.green + e.blue + " " + e.warm + "/" + e.cold + ";";
    t.out.clear();
    return s;
  };
  SAYS(after({0x7f, 0, 0, 0, 0xff, 0}, 1), "confirmed 255 000 255/0;");
  SAYS(after({0x7f, 0, 0, 0, 0xfb, 4}, 2), "");  // the same within the tolerance
  SAYS(after({0x7f, 0, 0, 0, 0x40, 0xbf}, 3), "confirmed 255 000 64/191;");  // only the mix is new
  SAYS(after({0x7f, 0, 0, 0, 0, 0xff}, 4), "confirmed 255 000 0/255;");
  SAYS(after({0x28, 0, 0, 0, 0xff, 0}, 5), "different 80 000 255/0;");
  SAYS(after({0, 0, 0, 0, 0xff, 0}, 6), "different 0 000 255/0;");
  SAYS(after({0, 0, 0, 0, 0, 0xff}, 7), "");  // off: the last white says nothing new
  t.r.set_white_readable([](uint8_t id) { return id != 7; });
  SAYS(after({0x7f, 0, 0xff, 0, 0, 0}, 8), "unknown 255 25500 0/0;");
  SAYS(after({0x7f, 0, 0, 0, 0xff, 0}, 9), "unknown 255 000 255/0;");
  SAYS(after({0x28, 0, 0, 0, 0xff, 0}, 10), "different 80 000 255/0;");
  t.r.commanded(7, &RED100, false, t.now);  // a color is compared for every type
  t.run(4000);
  t.out.clear();
  SAYS(after(RED100_SAID, 11), "confirmed 201 25500 0/0;");
  t.r.commanded(8, &white, false, t.now);
  t.run(4000);
  t.hear(8, {0x7f, 0, 0, 0, 0xff, 0}, 1);
  t.run(3000);
  SAYS(t.verdicts(), "8:confirmed ");
}

static void test_answers_from_before_a_command() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now);
  t.run(4000);
  t.ask(7);
  t.hear(7, RED100_SAID, 1);
  t.run(3000);
  SAYS(t.verdicts(), "7:confirmed ");
  const Bytes blue = {0xe4, 0xff, 0, 0, 0, 0}, blue_said = {0x64, 0xff, 0, 0, 0, 0};
  t.r.commanded(7, &blue, false, t.now);
  CHECK(!t.hear(7, RED100_SAID, 2, -60, false));  // too soon: neither confirms nor contradicts
  t.run(3000);
  SAYS(t.verdicts(), "7:unknown ");
  CHECK(!t.r.find(7)->current);
  // A late copy of that answer, once answers count again, is still that answer.
  t.r.commanded(7, &blue, false, t.now);
  t.run(1500);
  CHECK(!t.hear(7, RED100_SAID, 3, -60, false));
  t.run(1600);
  CHECK(!t.hear(7, RED100_SAID, 3, -60, true));
  t.run(1400);
  CHECK(t.hear(7, blue_said, 4));
  t.run(3000);
  SAYS(t.verdicts(), "7:confirmed ");
  // A resend keeps what is expected, and still needs a new answer.
  t.r.commanded(7, nullptr, true, t.now);
  CHECK(t.r.find(7)->want_known && !t.r.find(7)->current);
  t.r.commanded(7, nullptr, false, t.now);  // by the other bridge: not known here
  CHECK(!t.r.find(7)->want_known);
}

static void test_no_answer() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now);
  t.pending = true;
  t.run(3000);
  SAYS(t.verdicts(), "7:asking ");
  t.ask(7);
  t.r.question(7, true, false, t.now + 100);  // the query's own repeat: one question
  t.pending = false;
  t.run(5000);
  CHECK(t.out.empty());
  t.run(3000);
  SAYS(t.verdicts(), "7:no_answer ");
  CHECK(t.r.find(7)->questions == 1 && t.r.find(7)->answers == 0);
  t.ask(7);
  t.run(20000);
  CHECK(t.out.empty());  // nothing new
  t.hear(7, RED100_SAID, 1);
  t.run(3000);
  SAYS(t.verdicts(), "7:confirmed ");
  // An answer holds until the third question in a row is missed.
  for (int i = 0; i < 2; i++) { t.ask(7); t.run(7000); }
  CHECK(t.out.empty());
  t.ask(7);
  t.run(9000);
  SAYS(t.verdicts(), "7:no_answer ");
  // A question a new command cut short is no missed answer.
  const uint32_t asked = t.r.find(7)->questions;
  t.ask(7);
  t.r.commanded(7, &RED100, false, t.now);
  CHECK(t.r.find(7)->questions == asked && !t.r.find(7)->missed);
}

static void test_not_too_many_events() {
  Table t;
  // Someone turns a knob on the lamp: a new state every 200 ms for 60 s.
  for (int i = 0; i < 300; i++) {
    t.hear(7, {static_cast<uint8_t>(10 + (i * 7) % 100), 0, 0xff, 0, 0, 0}, i);
    t.run(200);
  }
  CHECK(!t.out.empty() && t.out.size() <= 3);  // the latest after 30 s, not one per change
  t.run(5000);
  t.out.clear();
  // The same answer every 30 s: said again every 5 minutes.
  for (int i = 0; i < 40; i++) { t.hear(7, RED100_SAID, i); t.run(30000); }
  CHECK(t.out.size() >= 3 && t.out.size() <= 5);
  // All at once: one event per 50 ms.
  t.out.clear();
  for (int id = 1; id <= 40; id++) t.hear(id, RED100_SAID, 200);
  t.r.request({}, t.now);
  t.run(1000);
  CHECK(t.out.size() >= 15 && t.out.size() <= 21);
  t.run(4000);
  CHECK(t.out.size() >= 40);
  for (int id = 1; id <= 40; id++)
    CHECK(std::any_of(t.out.begin(), t.out.end(), [&](const LampReport &e) { return e.light_id == std::to_string(id); }));
}

static void test_table_full() {
  Table t;
  for (int id = 1; id <= 60; id++) CHECK(t.r.add(id, t.now));
  for (int id = 101; id <= 104; id++) { t.now += 10; t.hear(id, RED100_SAID, 1); }
  CHECK(t.r.size() == LampReports::LAMPS_MAX);
  t.now += 10;
  t.hear(101, RED100_SAID, 2);
  t.now += 10;
  t.hear(105, RED100_SAID, 1);  // takes the place of 102, used longest ago
  CHECK(t.r.size() == LampReports::LAMPS_MAX && t.r.find(102) == nullptr && t.r.find(101) != nullptr);
  CHECK(t.r.find(105)->answers == 0 && t.r.find(105)->heard && t.r.find(60) != nullptr);
  for (int id = 61; id <= 64; id++) CHECK(t.r.add(id, t.now));
  CHECK(!t.r.add(65, t.now) && !t.hear(105, RED100_SAID, 9) && t.r.find(105) == nullptr);
  t.r.commanded(200, &RED100, false, t.now);
  t.r.question(200, false, false, t.now);
  t.r.request({200, 0, -1, 256, 1}, t.now);
  t.run(1000);
  SAYS(t.verdicts(), "1:unknown ");
  // `0` (possibly any lamp) reaches every record.
  t.r.shown(1, RED100, t.now);
  CHECK(t.r.find(1)->want_known && t.r.find(1)->from_entity);
  t.r.commanded(0, nullptr, false, t.now);
  CHECK(!t.r.find(1)->want_known);
}

static void test_clock_wrap() {
  Table t(0xffffffffu - 3000);
  t.r.commanded(7, &RED100, false, t.now);
  t.run(2000);
  CHECK(t.r.commanded_within(7, 3000, t.now));
  t.run(1500);
  CHECK(!t.r.commanded_within(7, 3000, t.now));
  t.ask(7);
  t.run(1000);
  t.hear(7, RED100_SAID, 1);
  t.run(3000);
  CHECK(!t.out.empty() && t.out.back().verdict == "confirmed" && t.out.back().age_s == "1");
  // 60 days later the age is still old, not young again.
  t.out.clear();
  for (int h = 0; h < 60 * 24; h++) {
    t.now += 3600000;
    t.r.next(t.now, [](uint8_t) { return false; });
  }
  t.r.request({}, t.now);
  t.run(100);
  CHECK(t.out.size() == 1 && t.out[0].age_s == "2592000" && t.out[0].verdict == "confirmed");
}

// One pass of the main loop reads the clock more than once: a command can be stamped just after the time next() gets.
static void test_a_command_a_moment_ahead() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now + 2);
  t.r.next(t.now, [](uint8_t) { return false; });
  CHECK(t.r.find(7)->command_at == t.now + 2 && t.r.commanded_within(7, 3000, t.now));
}

static void test_the_other_bridge() {
  Table t;
  t.r.commanded(7, &RED100, false, t.now);
  t.run(5000);
  t.r.question(7, false, true, t.now);
  t.run(12000);  // the other bridge goes on asking for 15 s
  CHECK(t.r.find(7)->open);
  CHECK(t.r.heard_other(7, said(RED100_SAID), -48, true, t.now));
  t.run(3000);
  CHECK(t.out.size() == 2);
  SAYS(t.out[1].verdict + t.out[1].signal + t.out[1].signal_best + t.out[1].heard_by + t.out[1].answers, "confirmed-48-48other1");
  t.out.clear();
  // The best signal is kept apart per bridge, and an answer without one says so.
  t.hear(7, RED100_SAID, 3, -80);
  t.r.request({}, t.now);
  t.run(100);
  SAYS(t.out[0].signal + t.out[0].signal_best + t.out[0].heard_by, "-80-80this");
  t.out.clear();
  t.r.heard_other(7, said(RED100_SAID), 0, true, t.now);
  t.r.request({}, t.now);
  t.run(100);
  SAYS(t.out[0].signal + "," + t.out[0].signal_best + "," + t.out[0].heard_by, ",,other");
}

// ---- the controller -------------------------------------------------------------------------------------------------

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
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    if (reports_on) c.add_on_lamp_report_callback([this](const LampReport &r) { reports.push_back(r); });
    if (entities_on) c.add_on_light_entity_callback([this](const LightEntityReport &r) { entities.push_back(r); });
  }
  FastconLight *add(FastconLight *l, const char *name) {
    lights.emplace_back(l);
    states.push_back(std::make_unique<light::LightState>());
    states.back()->name = name;
    states.back()->object_id = std::string("id_") + name;
    l->set_controller(&c);
    l->set_color_interlock(true);
    l->setup_state(states.back().get());
    return l;
  }
  FastconLight *lamp(uint8_t id, const char *name = "Lamp") { return add(new FastconLight(id), name); }
  FastconGroupLight *group(const Bytes &ids, const char *name = "Group") {
    auto *g = new FastconGroupLight();
    add(g, name);
    g->set_light_ids(ids);
    g->set_type_code(43169);
    return g;
  }
  void boot() {
    for (auto &l : lights) l->setup();
    for (size_t i = 0; i < lights.size(); i++) lights[i]->write_state(states[i].get());
    c.setup();
  }
  void run(uint32_t ms) {
    for (uint32_t i = 0; i < ms; i++) {
      g_now++;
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
  std::string verdicts() {
    std::string s;
    for (auto &e : reports) s += e.light_id + ":" + e.verdict + " ";
    reports.clear();
    return s;
  }
  LampReport now(uint8_t id) {  // the report as it stands
    return c.reports_->take(id, c.report_pending_(id), g_now);
  }
};
// How often each lamp was asked, and how many other frames went out, since index `from`.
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

static void test_every_kind_of_command_is_expected() {
  Rig r;
  FastconLight *l = r.lamp(7);
  r.group({11, 12, 13});
  r.boot();
  r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  LampReport e = r.now(7);
  SAYS(e.expected_from + e.expected_on + e.expected_red, "commandtrue255");
  CHECK(std::abs(std::stoi(e.expected_brightness) - 200) <= 2);
  r.c.lamp_raw({7}, "90", false);
  CHECK(r.now(7).expected_on == "true" && r.now(7).expected_red.empty());
  r.c.lamp_raw({7}, "00", false);
  SAYS(r.now(7).expected_on, "false");
  // The entity.
  auto &v = r.states[0]->current_values;
  v.mode = ColorMode::RGB; v.on = true; v.brightness = 1.0f; v.red = 0; v.green = 1; v.blue = 0;
  l->write_state(r.states[0].get());
  e = r.now(7);
  SAYS(e.expected_from + e.expected_brightness + "," + e.expected_red + "," + e.expected_green, "command255,0,255");
  // A group command: every lamp of it. Also several lamps in one lamp_set.
  auto &g = r.states[1]->current_values;
  g.mode = ColorMode::RGB; g.on = true; g.brightness = 1.0f; g.red = 0; g.green = 0; g.blue = 1;
  r.lights[1]->write_state(r.states[1].get());
  r.run(500);
  for (int id : {11, 12, 13}) SAYS(r.now(id).expected_from + r.now(id).expected_blue, "command255");
  r.c.lamp_set({11, 12}, false, -1, -1, -1, -1, -1, -1);
  r.run(500);
  SAYS(r.now(11).expected_on + r.now(12).expected_on + r.now(13).expected_on, "falsefalsetrue");
  // Commands whose result can't be told.
  r.c.effect({7}, "", "", 50, false);
  r.c.cancel_lights({13});
  SAYS(r.now(13).expected_on + r.now(13).verdict, "unknown");
}

static void test_a_restored_state_is_expected() {
  Rig r;
  r.lamp(7);
  r.group({7, 11});
  auto &v = r.states[0]->current_values;
  v.mode = ColorMode::WHITE; v.on = true; v.brightness = 1.0f;
  r.states[1]->current_values.on = false;
  r.boot();
  SAYS(r.now(7).expected_from + r.now(7).expected_on + r.now(7).expected_brightness, "entitytrue255");
  SAYS(r.now(11).expected_from + r.now(11).expected_on, "entityfalse");
  r.hear(7, {0x7f, 0, 0, 0, 0xff, 0xff});
  r.run(3000);
  SAYS(r.verdicts(), "7:confirmed ");
  CHECK(air.empty());  // nothing was sent for it
}

static void test_too_soon_after_a_command() {
  Rig r;
  r.lamp(7);
  r.boot();
  r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  r.run(2900);
  r.hear(7, OFF_SAID);
  r.run(2000);
  CHECK(r.reports.empty());  // it is there, but this says nothing about the command
  SAYS(r.now(7).verdict + r.now(7).on + r.now(7).signal, "unknown-61");
  CHECK(!r.c.lamp_answer_current(7));
  r.hear(7, OFF_SAID);
  CHECK(r.c.lamp_answer_current(7));
  r.run(3000);
  SAYS(r.verdicts(), "7:different ");
}

static void test_reports_on_request() {
  Rig r;
  r.lamp(7, "Desk");
  r.group({7, 11, 12}, "Kitchen");
  r.lamp(9, "Hidden");
  r.states[2]->internal = true;
  r.boot();
  r.run(1000);
  CHECK(r.reports.empty() && r.entities.empty());
  r.c.lamp_report({});
  r.run(2000);
  CHECK(r.entities.size() == 2 && r.reports.size() == 4);
  SAYS(r.entities[0].name + "|" + r.entities[0].object_id + "|" + r.entities[0].light_ids + (r.entities[0].group ? "g" : ""),
       "Desk|id_Desk|7");
  SAYS(r.entities[1].name + "|" + r.entities[1].light_ids + (r.entities[1].group ? "g" : ""), "Kitchen|7,11,12g");
  r.reports.clear();
  r.c.lamp_report({11, 11, 300, -4});
  r.run(1000);
  SAYS(r.verdicts(), "11:unknown ");
  CHECK(air.empty());
}

// Without lamp reports the lights and their lamps can still be told.
static void test_light_entities_alone() {
  Rig r(false);
  r.lamp(7, "Desk");
  r.group({7, 11}, "Kitchen");
  r.boot();
  r.run(1000);
  CHECK(r.entities.empty());
  for (int i = 0; i < 2; i++) {
    r.c.lamp_report({});
    r.run(49);
    CHECK(r.entities.size() == 1);
    r.run(951);
    CHECK(r.entities.size() == 2 && r.entities[0].light_ids == "7" && r.entities[1].light_ids == "7,11");
    r.entities.clear();
  }
  CHECK(!r.c.reports_ && air.empty() && r.reports.empty());
  for (auto &line : g_log()) CHECK(line.find("Lamp reports are off") == std::string::npos);
}

// After a client connected: the lights, then all lamps, with whatever of it is on.
static void test_announce() {
  for (int on = 1; on < 4; on++) {
    Rig r(on & 1, 1000000, on & 2);
    r.lamp(7);
    r.group({7, 11});
    r.boot();
    r.c.announce();
    r.run(1000);
    CHECK(r.reports.size() == (on & 1 ? 2 : 0) && r.entities.size() == (on & 2 ? 2 : 0));
    CHECK(air.empty());
  }
}

static void test_off_costs_nothing() {
  Rig r(false, 1000000, false);
  r.lamp(7);
  r.boot();
  r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  r.hear(7, RED100_SAID);
  r.c.lamp_report({});
  auto says_off = [] {
    return std::any_of(g_log().begin(), g_log().end(),
                       [](const std::string &l) { return l.find("Lamp reports are off") != std::string::npos; });
  };
  CHECK(says_off());
  g_log().clear();
  r.c.announce();  // on every connect: nobody asked, so not a word
  CHECK(!says_off());
  r.run(200000);
  CHECK(!r.c.reports_ && !r.c.readback_ && r.entities.empty() && sent().queries == 0);
}

static void test_readback_asks_after_a_command() {
  Rig r;
  r.lamp(7);
  r.lamp(8);
  r.c.set_readback(5000, 0);
  r.boot();
  r.lamps = [](uint8_t id) { return id == 7 ? RED100_SAID : Bytes{}; };
  r.run(60000);
  CHECK(air.empty());  // poll_interval 0: only after commands
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(4900);
  CHECK(sent().queries == 0 && sent().commands > 0);
  SAYS(r.verdicts(), "7:asking ");
  r.run(4000);
  CHECK(sent().queries == 1 && sent().ids == Bytes{7});
  SAYS(r.verdicts(), "7:confirmed ");
  r.run(300000);
  CHECK(sent().queries == 1);
}

static void test_readback_retries_then_backs_off() {
  Rig r;
  r.lamp(7);
  r.c.set_readback(5000, 60000);
  r.boot();
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(70000);
  const std::string v = r.verdicts();
  CHECK(v.find("7:asking ") == 0 && v.size() >= 12 && v.substr(v.size() - 12) == "7:no_answer ");
  const size_t mark = air.size();
  r.run(6 * 3600 * 1000);
  // At most 3 frames (a query and its 2 repeats) per question; the turns get rarer up to one in 15 minutes.
  const Sent s = sent(mark);
  CHECK(s.commands == 0 && s.queries >= 24 * 3 && s.queries <= 32 * 3);
  CHECK(r.verdicts().empty());  // and Home Assistant hears nothing new about it
}

static void test_readback_in_turn() {
  Rig r;
  for (int id = 1; id <= 10; id++) r.lamp(id);
  r.c.set_readback(5000, 60000);
  r.boot();
  r.lamps = [](uint8_t) { return OFF_SAID; };
  r.run(10000);
  CHECK((sent().ids == Bytes{1, 2, 3, 4}));
  size_t mark = air.size();
  r.run(60000);
  CHECK((sent(mark).ids == Bytes{5, 6, 7, 8}));
  r.run(120000);
  CHECK(sent().ids.size() == 10 && sent().commands == 0);
  // The scan runs only for the answers: 6 s per question.
  int listening = 0;
  for (int i = 0; i < 600; i++) { r.run(1000); listening += r.c.pairing_; }
  CHECK(listening >= 54 && listening <= 72);
  // It never shows up as pairing.
  for (auto &line : g_log()) CHECK(line.find("Pairing stopped") == std::string::npos);
}

static void test_commands_go_first() {
  Rig r;
  for (int id = 1; id <= 4; id++) r.lamp(id);
  r.c.set_readback(5000, 20000);
  r.c.set_listen_priority_ms(2000);
  r.boot();
  // A slider for 60 s: not one question in between.
  for (int i = 0; i < 600; i++) {
    r.c.lamp_set({1}, true, 20 + i % 200, 255, 0, 0, -1, -1);
    r.run(100);
  }
  CHECK(sent().queries == 0);
  // A command while the lamps are being asked goes out as fast as without: listen priority is not for these questions.
  for (int wait = 0; wait < 3000; wait += 97) {
    Rig q;
    q.lamp(1);
    q.lamp(2);
    q.c.set_readback(5000, 20000);
    q.c.set_listen_priority_ms(2000);
    q.boot();
    while (air.empty()) q.run(1);
    q.run(wait);
    const size_t before = air.size();
    q.c.lamp_set({2}, true, 200, 255, 0, 0, -1, -1);
    const uint32_t t = g_now;
    while (sent(before).commands == 0 && g_now - t < 5000) q.run(1);
    CHECK(g_now - t <= 60);  // at most the frame on air (40 ms and its gap)
  }
}

static void test_a_command_ends_the_question() {
  Rig r;
  r.lamp(7);
  r.c.set_readback(5000, 0);
  r.boot();
  r.c.lamp_set({7}, true, 100, 255, 0, 0, -1, -1);
  while (sent().queries == 0) r.run(1);
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.hear(7, {0x32, 0, 0xff, 0, 0, 0});  // the answer to the question from before
  r.run(2000);
  const std::string v = r.verdicts();
  CHECK(v.find("confirmed") == std::string::npos && v.find("different") == std::string::npos);
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(9000);
  SAYS(r.verdicts(), "7:confirmed ");
}

static void test_holding() {
  Rig r;
  for (int id = 1; id <= 4; id++) r.lamp(id);
  r.c.set_readback(5000, 20000);
  r.boot();
  r.c.hold_asking(60000);
  r.c.hold_asking(10);  // never shortens
  r.c.lamp_set({1}, true, 100, 255, 0, 0, -1, -1);
  r.run(59900);
  CHECK(r.c.asking_held() && sent().queries == 0 && !r.c.pairing_);
  r.run(10000);
  CHECK(!r.c.asking_held() && sent().queries > 0);
  // In the middle of a question: its repeats and its listen end too.
  while (!r.c.ask_listen_) r.run(1);
  r.run(200);
  size_t mark = air.size();
  CHECK(r.c.pairing_);
  r.c.hold_asking(30000);
  r.run(10);
  CHECK(!r.c.pairing_);  // the scanner is free at once
  r.run(28990);
  CHECK(sent(mark).queries == 0 && !r.c.pairing_);
  // Someone's own question is not held.
  r.c.query_state({1}, 0);
  r.run(500);
  CHECK(sent(mark).queries == 1);
  // Not longer than an hour, and 0 is nothing.
  Rig q;
  q.boot();
  q.c.hold_asking(0);
  CHECK(!q.c.asking_held());
  q.c.hold_asking(0xffffffffu);
  q.run(3599000);
  CHECK(q.c.asking_held());
  q.run(2000);
  CHECK(!q.c.asking_held());
}

static void test_holding_the_delivery_manager() {
  Rig r(false);  // also with neither reports nor readback
  r.lamp(7);
  r.c.set_delivery(true);
  r.boot();
  r.c.hold_asking(20000);
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(19000);
  CHECK(sent().queries == 0 && sent().commands > 1);  // it goes on sending
  r.run(3000);
  CHECK(sent().queries > 0);
}

static void test_who_asks_with_a_link() {
  Rig r;
  r.lamp(7);
  r.c.set_readback(5000, 20000);
  bool linked = true;
  r.c.set_readback_elsewhere([&]() { return linked; }, [](uint8_t id) { return id == 7; });
  r.boot();
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(60000);
  CHECK(sent().queries == 0);
  SAYS(r.verdicts(), "7:asking ");
  // The other bridge asked in time but the answer may be from before: only a fresh one counts this early.
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(5000);
  r.c.remote_answer(7, OFF_SAID, -70, false);
  CHECK(!r.c.lamp_answer_current(7));
  r.c.remote_answer(7, RED100_SAID, -70, true);
  CHECK(r.c.lamp_answer_current(7));
  r.run(3000);
  CHECK(!r.reports.empty() && r.reports.back().verdict == "confirmed" && r.reports.back().heard_by == "other" &&
        r.reports.back().signal == "-70");
  linked = false;
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.run(25000);
  CHECK(sent().queries > 0);
}

// ---- which key an answer came under ---------------------------------------------------------------------------------

static const std::array<uint8_t, 4> KEY2 = {0x51, 0x62, 0x73, 0x84}, KEY3 = {0x15, 0x26, 0x37, 0x48};
struct KeyRig : Rig {
  ~KeyRig() { g_flash().clear(); g_flash_pending().clear(); }  // the ring is not for the next test
  KeyRig() {
    lamp(7);
    boot();
    c.set_key(2, "51627384", false);
    c.set_light_kvno({7}, 2);
  }
  void tell() {
    c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
    run(5000);
  }
  void hear_on(const std::array<uint8_t, 4> &key, const Bytes &d, bool sum = true) {
    Bytes f = answer(7, d, ++seq, key);
    if (!sum) f[3] ^= 0x5a;
    for (int i = 0; i < 17; i++) c.pairing_handle_frame_(f.data(), f.size(), true);
    run(3500);
  }
  std::string keys() { return now(7).verdict + " key " + now(7).key + " stats " + c.link_stats_report(7).key; }
};

static void test_only_the_listed_key_confirms() {
  KeyRig r;
  std::vector<bool> other;
  r.c.add_on_reply_check_callback([&](uint16_t, uint8_t, const Bytes &, bool) { other.push_back(r.c.current_reply_other_key()); });
  r.tell();
  SAYS(r.keys(), "unknown key  stats ");
  r.reports.clear();
  r.hear_on(KEY, RED100_SAID);  // listed on key 2, answers on key 1
  CHECK(r.reports.size() == 1 && r.reports[0].key == "1" && r.reports[0].verdict == "unknown" && r.reports[0].on == "true");
  SAYS(r.keys(), "unknown key 1 stats 1");
  CHECK(other.size() == 17 && other[0] && !r.c.current_reply_other_key());
  r.hear_on(KEY, OFF_SAID);
  SAYS(r.keys(), "different key 1 stats 1");
  r.hear_on(KEY2, RED100_SAID);
  SAYS(r.keys(), "confirmed key 2 stats 2");
  CHECK(!other.back());
  // Listed on another key now: what it said on key 2 confirms nothing.
  r.reports.clear();
  r.c.set_light_kvno({7}, 1);
  r.run(3000);
  SAYS(r.verdicts(), "7:unknown ");
  r.c.set_light_kvno({7}, 2);
  r.run(3000);
  SAYS(r.verdicts(), "7:confirmed ");
}

static void test_a_key_that_is_gone() {
  KeyRig r;
  r.tell();
  r.hear_on(KEY2, RED100_SAID);
  r.c.forget_key(2);  // refused, the lamp is on it
  SAYS(r.keys(), "confirmed key 2 stats 2");
  r.c.set_light_kvno({7}, 1);
  r.run(3000);
  r.reports.clear();
  r.c.forget_key(1);  // refused, the active key
  r.c.forget_key(2);
  r.run(3000);
  CHECK(r.reports.size() == 1 && r.reports[0].key.empty() && r.reports[0].verdict == "unknown");  // so nobody shows "2" on
  SAYS(r.keys(), "unknown key  stats ");
  // The same number again, with another key: the old answer isn't from it.
  r.c.set_key(2, "15263748", false);
  r.c.set_light_kvno({7}, 2);
  r.run(3000);
  SAYS(r.keys(), "unknown key  stats ");
  r.hear_on(KEY2, RED100_SAID);  // a key nobody has any more
  SAYS(r.keys(), "unknown key  stats ");
  r.hear_on(KEY3, RED100_SAID);
  SAYS(r.keys(), "confirmed key 2 stats 2");
  // Replaced in place.
  r.c.set_key_slot_(2, KEY3);  // the same key
  SAYS(r.keys(), "confirmed key 2 stats 2");
  r.c.set_key_slot_(2, KEY2);
  SAYS(r.keys(), "unknown key  stats ");
  // The key of another lamp stays.
  r.hear_on(KEY2, RED100_SAID);
  r.c.set_key(3, "15263748", false);
  r.c.forget_key(3);
  SAYS(r.keys(), "confirmed key 2 stats 2");
}

static void test_no_checksum_no_key() {
  KeyRig r;
  r.tell();
  r.c.query_state({7}, 0);
  r.run(500);
  r.hear_on(KEY2, RED100_SAID, false);
  CHECK(r.c.link_stats_report(7).replies == 17);  // accepted, as it was asked
  SAYS(r.keys().substr(r.keys().find("key")), "key  stats ");
  r.hear_on(KEY2, RED100_SAID);
  r.c.set_light_kvno({7}, 1);
  r.c.query_state({7}, 0);
  r.run(500);
  r.hear_on(KEY, RED100_SAID, false);
  CHECK(r.c.link_stats_report(7).replies == 51);
  // The statistics tell about the last reply, whose key is not known; the report about the last answer that counts.
  SAYS(r.keys(), "unknown key 2 stats ");
}

// The other bridge doesn't say which key it was: no event for that alone.
static void test_key_of_the_other_bridge() {
  KeyRig r;
  r.tell();
  r.hear_on(KEY2, RED100_SAID);
  SAYS(r.verdicts(), "7:confirmed ");
  for (int i = 0; i < 5; i++) {
    r.c.remote_answer(7, RED100_SAID, -70, true);
    SAYS(r.c.reports_->find(7)->key ? "known" : "", "");
    r.run(4000);
    r.hear_on(KEY2, RED100_SAID);
  }
  CHECK(r.reports.empty());
  r.c.remote_answer(7, RED100_SAID, -70, true);
  SAYS(r.keys(), "confirmed key  stats 2");
}

static void test_nothing_private_in_a_report() {
  Rig r;
  r.lamp(7);
  r.c.set_readback(5000, 20000);
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  g_log().clear();
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(60000);
  for (auto &line : g_log())
    CHECK(line.find("11223344") == std::string::npos && line.find("11 22 33 44") == std::string::npos);
}

static void test_wrap_with_readback() {
  Rig r(true, 0xffffffffu - 7000);
  r.lamp(7);
  r.c.set_readback(5000, 20000);
  r.boot();
  r.lamps = [](uint8_t) { return RED100_SAID; };
  r.c.hold_asking(9000);
  r.c.lamp_set({7}, true, 201, 255, 0, 0, -1, -1);
  r.run(8900);
  CHECK(sent().queries == 0);
  r.run(5000);
  CHECK(sent().queries == 1 && r.reports.back().verdict == "confirmed");
}

// Red at full brightness, then a white command the lamp misses: every way to send it.
static void test_a_missed_white_is_different() {
  const Bytes red = {0x7f, 0, 0xff, 0, 0, 0}, white = {0x7f, 0, 0, 0, 0xff, 0xff};
  for (int way = 0; way < 5; way++) {
    Rig r;
    r.lamp(7);
    r.group({11, 12});
    r.boot();
    const Bytes ids = way < 2 ? Bytes{7} : Bytes{11, 12};
    auto entity = [&](int i) {
      auto &v = r.states[i]->current_values;
      v.mode = ColorMode::WHITE; v.on = true; v.brightness = 1.0f; v.white = 1.0f;
      r.lights[i]->write_state(r.states[i].get());
    };
    if (way == 0) entity(0);
    if (way == 1) r.c.lamp_set({7}, true, 255, 0, 0, 0, 127, 127);
    if (way == 2) entity(1);
    if (way == 3) r.c.lamp_set({11, 12}, true, 255, 0, 0, 0, 127, 127);
    if (way == 4) r.c.lamp_raw({11, 12}, "ff0000007f7f", false);
    r.run(5000);
    for (uint8_t id : ids) {
      r.hear(id, red);
      SAYS(r.now(id).verdict, "different");
      r.hear(id, white);
      SAYS(r.now(id).verdict, "confirmed");
      r.hear(id, {0x7f, 0, 0, 0, 0, 0});
      SAYS(r.now(id).verdict, "unknown");
      // The brightness alone says nothing about the color.
      r.c.lamp_raw({id}, "ff", false);
      r.run(5000);
      r.hear(id, red);
      SAYS(r.now(id).verdict, "confirmed");
    }
  }
}

// Where the type comes from that says if white can be read: the lamp list, a heartbeat, the group light.
static void test_types_whose_white_is_not_known() {
  const Bytes red = {0x7f, 0, 0xff, 0, 0, 0};
  for (uint16_t type : {0, 43169, 43050, 43168, 43051}) {
    const bool readable = type != 43168 && type != 43051;
    for (int from = 0; from < 3; from++) {
      Rig r;
      r.lamp(7);
      FastconGroupLight *g = r.group({7, 11});
      r.c.light_board_.lamps_[0].type_code = r.c.light_board_.lamps_[1].type_code = 0;  // what group() gave
      g->set_type_code(from == 2 ? type : 0);
      r.boot();
      if (from == 0) r.c.set_lamps("7\t0\t" + std::to_string(type) + "\tA");
      if (from == 1) {
        r.c.lamp_heartbeats_.emplace_back();
        r.c.lamp_heartbeats_.back().light = 7;
        r.c.lamp_heartbeats_.back().type = type;
      }
      CHECK(r.c.white_readable(7) == readable && r.c.white_readable(99));
      CHECK(r.c.white_readable(11) == (from != 2 || readable));
      r.c.lamp_set({7}, true, 255, 0, 0, 0, 127, 127);
      r.run(5000);
      r.hear(7, red);
      SAYS(r.now(7).verdict, readable ? "different" : "unknown");
    }
  }
  // The lamp list goes first, then the heartbeat.
  Rig r;
  r.group({7, 11});  // 43169
  r.boot();
  r.c.lamp_heartbeats_.emplace_back();
  r.c.lamp_heartbeats_.back().light = 7;
  r.c.lamp_heartbeats_.back().type = 43168;
  CHECK(!r.c.white_readable(7));
  r.c.set_lamps("7\t0\t43169\tA");
  CHECK(r.c.white_readable(7));
}

// A lamp in two group lights, of which only one has a type_code: that one counts, in either order in the YAML.
static void test_type_code_of_one_of_two_groups() {
  for (bool typed_first : {true, false}) {
    Rig r;
    for (bool typed : {typed_first, !typed_first}) {
      auto *g = new FastconGroupLight();
      r.add(g, typed ? "Typed" : "Plain");
      g->set_light_ids(typed ? Bytes{7, 11} : Bytes{11, 12});
      g->set_type_code(typed ? 43168 : 0);
    }
    r.boot();
    CHECK(!r.c.white_readable(7) && !r.c.white_readable(11) && r.c.white_readable(12));
  }
}

// The bytes for lamps with cold and warm white, and that a restored white of theirs is what their answers are checked against.
static void test_lamps_with_both_whites() {
  for (int way = 0; way < 3; way++) {  // RGBCW, cold and warm white only, and (for comparison) neither
    Rig r;
    FastconLight *l = r.lamp(7);
    l->set_supports_cwww(way == 0);
    l->set_kind(way == 1 ? 1 : 0);
    light::LightState &s = *r.states[0];
    s.traits.min_mireds = way < 2 ? 153.0f : 0.0f;
    auto &v = s.current_values;
    v.mode = ColorMode::COLD_WARM_WHITE; v.on = true; v.brightness = 1.0f;
    v.cold = 0.25f; v.warm = 0.75f;
    const Bytes want = way < 2 ? Bytes{0xff, 0, 0, 0, 191, 64} : Bytes{0xff, 85, 85, 85, 0, 0};
    CHECK(l->light_bytes_(v) == want);
    CHECK(r.c.get_light_data(&s) == want);
    r.boot();
    const LampReport e = r.now(7);
    SAYS(e.expected_from + e.expected_on + e.expected_brightness + "," + e.expected_red,
         way < 2 ? "entitytrue255," : "entitytrue255,85");
  }
}

// When this bridge asks: the state of every start of a question.
struct Asks {
  int count{0};
  std::vector<uint8_t> ids;
  uint32_t at{0};
};
static Asks watch(Rig &r, uint32_t ms, const std::function<void()> &each = nullptr, const std::function<void()> &on_ask = nullptr) {
  Asks a;
  bool was = r.c.ask_listen_;
  for (uint32_t i = 0; i < ms; i++) {
    if (each) each();
    r.run(1);
    if (r.c.ask_listen_ && !was) {
      a.count++;
      a.at = g_now;
      a.ids.insert(a.ids.end(), r.c.ask_ids_, r.c.ask_ids_ + r.c.ask_count_);
      if (on_ask) on_ask();
    }
    was = r.c.ask_listen_;
  }
  return a;
}

// A question waits for the commands still in the queue: else its listen runs out before it goes on air.
static void test_no_question_behind_queued_commands() {
  Rig r;
  for (int id = 1; id <= 17; id++) r.lamp(id);
  r.c.set_repeats(12);
  r.c.set_readback(5000, 0);
  r.boot();
  r.lamps = [](uint8_t id) { return id == 1 ? RED100_SAID : Bytes{}; };
  const uint32_t t0 = g_now;
  r.c.lamp_set({1}, true, 201, 255, 0, 0, -1, -1);
  r.run(3000);
  for (int id = 2; id <= 17; id++) r.c.lamp_set({id}, true, 20 + id, 255, 0, 0, -1, -1);
  uint32_t answered = 0;
  watch(r, 40000, [&] { if (!answered && r.c.lamp_answer_current(1)) answered = g_now - t0; },
        [&] { CHECK(!r.c.queue_.others_waiting()); });
  CHECK(answered > 0 && answered < 24000);  // 28 s and a deaf listen if the question went behind the burst
}

// A slider on one lamp, right after a command to another: the other's turn waits for the end.
static void test_no_question_during_a_slider_on_another_lamp() {
  Rig r;
  r.lamp(1);
  r.lamp(2);
  r.c.set_readback(5000, 20000);
  r.boot();
  r.c.lamp_set({1}, true, 100, 255, 0, 0, -1, -1);
  for (int i = 0; i < 200; i++) {
    r.c.lamp_set({2}, true, 20 + i, 255, 0, 0, -1, -1);
    r.run(100);
  }
  CHECK(sent().queries == 0 && !r.c.ask_listen_);
  CHECK(watch(r, 3000).ids == Bytes{1});
}

static void test_no_question_while_the_scanner_is_taken() {
  for (int who = 0; who < 2; who++) {
    Rig r;
    r.lamp(1);
    r.c.set_readback(5000, 20000);
    bool melk = false;
    r.c.set_external_scan_busy([&] { return melk; });
    r.boot();
    r.c.lamp_set({1}, true, 100, 255, 0, 0, -1, -1);
    r.run(3000);
    if (who == 0) melk = true; else r.c.listen(30);
    CHECK(watch(r, 29000).count == 0 && sent().queries == 0);
    melk = false;
    CHECK(watch(r, 4000).count == 1);
  }
}

// More lamps than one question holds. The first question never gets on air; the next one waits until the radio is not
// known to refuse, or it would start its listen behind the pause between two tries.
static void test_no_question_while_the_radio_refuses() {
  Rig r;
  std::vector<int32_t> all;
  for (int id = 1; id <= 12; id++) {
    r.lamp(id);
    all.push_back(id);
  }
  r.c.set_readback(5000, 0);
  r.boot();
  r.c.lamp_set(all, true, 100, 255, 0, 0, -1, -1);
  r.run(4000);
  radio_refuses = true;
  const Asks a = watch(r, 20000, nullptr, [&] { CHECK(r.c.adv_failures_ <= 1); });  // its own first try
  CHECK(a.count >= 2 && a.ids.size() >= 12 && a.ids[8] == 9);
}

// A command that waited for the radio goes on air long after it was given: an answer needs the time from there.
static void test_no_question_right_after_a_late_command() {
  Rig r;
  r.lamp(1);
  r.c.set_readback(4000, 0);
  r.boot();
  radio_refuses = true;
  r.c.lamp_set({1}, true, 100, 255, 0, 0, -1, -1);
  r.run(20000);
  CHECK(!r.c.ask_listen_ && air.empty());
  radio_refuses = false;
  while (!r.c.queue_.empty()) r.run(1);
  const uint32_t last = air.back().t;
  const Asks a = watch(r, 5000);
  CHECK(a.count == 1 && a.at - last >= 3000);
}

// A question that never went on air is not one of the three.
static void test_a_question_that_never_went_out() {
  Rig r;
  r.lamp(1);
  r.c.set_readback(5000, 0);
  r.boot();
  r.c.lamp_set({1}, true, 100, 255, 0, 0, -1, -1);
  r.run(4000);
  radio_refuses = true;
  CHECK(watch(r, 200000).count >= 5);
  CHECK(sent().queries == 0 && r.c.reports_->find(1)->questions == 0);
  radio_refuses = false;
  const size_t mark = air.size();
  CHECK(watch(r, 120000).count == 3);
  CHECK(sent(mark).queries > 0 && r.c.reports_->find(1)->questions == 3);
}

// The delivery manager and the readback: a lamp is asked by one of them, and silent lamps keep nobody waiting.
static void test_readback_beside_the_delivery_manager() {
  Rig r;
  std::vector<int32_t> all;
  for (int id = 1; id <= 14; id++) {
    r.lamp(id);
    all.push_back(id);
  }
  r.c.set_delivery(true);
  r.c.set_readback(5000, 60000);
  r.boot();
  r.lamps = [](uint8_t id) { return id > 8 ? RED100_SAID : Bytes{}; };
  std::set<uint8_t> asked;
  uint32_t first = 0;
  auto look = [&] {
    for (int i = 0; i < r.c.ask_count_; i++) {
      const uint8_t id = r.c.ask_ids_[i];
      CHECK(std::none_of(r.c.deliveries_.begin(), r.c.deliveries_.end(), [&](const auto &d) { return d.light == id; }));
      asked.insert(id);
    }
    if (first == 0) first = g_now;
  };
  // Every lamp gets a command; the first eight never answer. The delivery manager is done with the others at once, too
  // early for the report, so they are the readback's.
  const uint32_t t0 = g_now;
  r.c.lamp_set(all, true, 201, 255, 0, 0, -1, -1);
  uint32_t done = 0;
  watch(r, 240000, [&] {
    if (done) return;
    for (int id = 9; id <= 14; id++)
      if (!r.c.lamp_answer_current(id)) return;
    done = g_now - t0;
  }, look);
  CHECK(done > 0 && done < 30000);
  CHECK(asked.size() == 14);  // the silent ones too, once their delivery has failed
}

// Holding ends what an action's question left behind: its repeats, the pause after it, and listen priority.
static void test_holding_frees_the_air() {
  auto start = [](Rig &r, uint32_t priority) {
    r.lamp(1);
    r.lamp(2);
    r.c.set_listen_priority_ms(priority);
    r.boot();
    r.c.listen(30);
    r.c.query_state({1}, 0);
    while (sent().queries == 0) r.run(1);
  };
  auto delay = [](Rig &r) {
    const size_t mark = air.size();
    const uint32_t t = g_now;
    r.c.lamp_set({2}, true, 100, 255, 0, 0, -1, -1);
    while (sent(mark).commands == 0 && g_now - t < 5000) r.run(1);
    return g_now - t;
  };
  for (bool hold : {false, true}) {
    Rig q;  // the repeats
    start(q, 0);
    if (hold) q.c.hold_asking(20000);
    q.run(15000);
    CHECK(q.c.pairing_ && (sent().queries == 1) == hold);
    Rig p;  // the pause
    start(p, 0);
    p.run(100);
    if (hold) p.c.hold_asking(20000);
    CHECK((delay(p) <= 60) == hold);
    Rig l;  // listen priority, once the pause is over
    start(l, 5000);
    l.run(700);
    if (hold) l.c.hold_asking(20000);
    CHECK((delay(l) <= 60) == hold);
  }
}

// "No answer" only if this bridge could have heard one.
static void test_no_answer_needs_a_listen() {
  auto fresh = [](Rig &r) {
    r.lamp(7);
    r.boot();
    r.run(3000);
    r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
    r.run(10000);
    r.reports.clear();
  };
  auto queries = [](Rig &r) {
    const auto *e = r.c.get_link_stats().find(7);
    return e == nullptr ? 0 : (int) (e->mode[0].queries + e->mode[1].queries);
  };
  // As a bridge without query_listen: it asks, the lamp answers, and nobody listens.
  for (int asks : {1, 5}) {
    Rig r;
    fresh(r);
    for (int i = 0; i < asks; i++) { r.c.query_state({7}, 0); r.run(12000); }
    CHECK(!r.c.pairing_ && sent().queries == asks && queries(r) == 0);
    const LampReport e = r.now(7);
    SAYS(e.verdict + e.questions + e.answers, "unknown00");
    SAYS(r.verdicts(), "");
  }
  // The listen ends, or is stopped, `heard` ms after the question. Up to 2 s it is no missed answer.
  for (uint32_t heard : {50u, 1000u, 1900u, 2100u, 3500u})
    for (bool clear : {false, true}) {
      Rig r;
      fresh(r);
      r.c.set_query_retries(0);
      r.c.query_and_listen({7}, 30);
      while (sent().queries == 0) r.run(1);
      r.run(heard);
      if (clear) r.c.clear_pairing(); else r.c.stop_pairing();
      r.run(12000);
      const LampReport e = r.now(7);
      SAYS(e.verdict + e.questions, heard < 2000 ? "unknown0" : "no_answer1");
      CHECK(queries(r) == (heard < 2000 ? 0 : 1) && r.c.get_link_stats().find(7)->window_n == (heard < 2000 ? 0 : 1));
    }
  // With query_listen a silent lamp is one, and an answer is heard. The question counts from its first frame, not a repeat.
  for (bool there : {false, true}) {
    Rig r;
    fresh(r);
    r.c.set_query_listen(4);
    if (there) r.lamps = [](uint8_t) { return Bytes{0x64, 0, 0xff, 0, 0, 0}; };
    r.c.query_state({7}, 0);
    r.run(12000);
    CHECK(!r.c.pairing_ && sent().queries == (there ? 1 : 3));
    const LampReport e = r.now(7);
    SAYS(e.verdict + e.questions, there ? "confirmed1" : "no_answer1");
    // Repeats in the last 2 s of the listen are not counted as unanswered.
    CHECK(queries(r) == (there ? 1 : 2));
  }
  // The bridge's own readback, stopped by the user at once: asked again, not a miss.
  Rig r;
  r.lamp(7);
  r.c.set_readback(5000, 0);
  r.boot();
  r.run(3000);
  r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  for (int i = 0; i < 6; i++) {
    const int before = sent().queries;
    while (sent().queries == before) r.run(1);
    r.run(300);
    r.c.stop_pairing();
    CHECK(r.c.readback_->due(7) && !r.c.readback_->silent(7, g_now) && r.now(7).verdict == "asking");
  }
}

// A light command waits no longer because the bridge listens after each question. A second question still does.
static void test_commands_beside_query_listen() {
  for (int listen : {0, 4}) {
    uint32_t worst = 0;
    for (uint32_t at = 0; at < 4500; at += 50) {
      Rig r;
      r.c.set_repeats(3);
      r.lamp(7);
      r.boot();
      r.run(3000);
      r.c.set_query_listen(listen);
      r.c.query_state({7}, 0);
      r.run(at + 1);
      const size_t from = air.size();
      const uint32_t t = g_now;
      r.c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
      while (sent(from).commands == 0) r.run(1);
      worst = std::max(worst, g_now - t);
    }
    printf("   a command after a question waits %u ms at most (query_listen %d s)\n", worst, listen);
    CHECK(worst <= 50);
  }
  Rig r;
  r.lamp(7);
  r.boot();
  r.run(3000);
  r.c.set_query_listen(4);
  r.c.query_state({7}, 0);
  r.c.query_state({9}, 0);
  while (sent().queries < 2) r.run(1);
  CHECK(air.back().t - air[air.size() - 2].t >= 500);
}

// Which of two bridges sends (docs/BRIDGE_LINK.md; the switching itself: tests/bridge_link). A light tells it, or why it
// can't be chosen, and a refused choice changes nothing.
static void test_light_entities_tell_who_sends() {
  auto routes = [](Rig &r) {
    std::string out;
    for (auto &e : r.entities) out += e.light_ids + "=" + e.send_from + "/" + e.send_from_why + " ";
    r.entities.clear();
    return out;
  };
  {
    Rig r;
    r.lamp(7);
    r.group({7, 11});
    r.boot();
    r.c.lamp_report({});
    r.run(500);
    SAYS(routes(r), "7=/no_link 7,11=/no_link ");
    r.c.send_from(7, "other");
    SAYS(routes(r), "7=/no_link ");
    CHECK(r.c.send_from_ == nullptr);  // no memory for it without a second bridge
  }
  LampRouter router;
  Rig r;
  r.c.set_lamp_router(&router);
  r.lamp(7);
  r.lamp(8)->set_send_from(SendFrom::OTHER);
  r.lamp(9)->set_kind(2);  // dimmable
  r.group({7, 11});
  r.boot();
  r.c.lamp_report({});
  r.run(500);
  SAYS(routes(r), "7=this/ 8=other/ 9=/lamp_type 7,11=/group ");
  r.c.send_from(7, "other");
  r.c.send_from(8, "this");
  SAYS(routes(r), "7=other/ 8=this/ ");
  r.c.send_from(7, "both");
  r.c.send_from(9, "other");
  SAYS(routes(r), "7=other/ 9=/lamp_type ");
  for (int id : {0, -1, 11, 256, 263}) r.c.send_from(id, "other");
  CHECK(r.entities.empty() && !router.elsewhere(11));
  r.c.send_from(7, "default");
  r.c.send_from(8, "default");
  SAYS(routes(r), "7=this/ 8=other/ ");
}

int main() {
  test_what_a_command_asks_for();
  test_copies_are_one_answer();
  test_a_long_burst_is_one_answer();
  test_confirmed_and_different();
  test_warm_and_cold_white();
  test_answers_from_before_a_command();
  test_no_answer();
  test_not_too_many_events();
  test_table_full();
  test_clock_wrap();
  test_a_command_a_moment_ahead();
  test_the_other_bridge();
  test_every_kind_of_command_is_expected();
  test_a_missed_white_is_different();
  test_types_whose_white_is_not_known();
  test_type_code_of_one_of_two_groups();
  test_lamps_with_both_whites();
  test_a_restored_state_is_expected();
  test_too_soon_after_a_command();
  test_reports_on_request();
  test_announce();
  test_off_costs_nothing();
  test_light_entities_alone();
  test_light_entities_tell_who_sends();
  test_readback_asks_after_a_command();
  test_readback_retries_then_backs_off();
  test_readback_in_turn();
  test_commands_go_first();
  test_a_command_ends_the_question();
  test_holding();
  test_holding_the_delivery_manager();
  test_who_asks_with_a_link();
  test_only_the_listed_key_confirms();
  test_a_key_that_is_gone();
  test_no_checksum_no_key();
  test_key_of_the_other_bridge();
  test_nothing_private_in_a_report();
  test_wrap_with_readback();
  test_no_question_behind_queued_commands();
  test_no_question_during_a_slider_on_another_lamp();
  test_no_question_while_the_scanner_is_taken();
  test_no_question_while_the_radio_refuses();
  test_no_question_right_after_a_late_command();
  test_a_question_that_never_went_out();
  test_readback_beside_the_delivery_manager();
  test_holding_frees_the_air();
  test_no_answer_needs_a_listen();
  test_commands_beside_query_listen();
  if (failures) { printf("%d of %d checks failed\n", failures, checks); return 1; }
  printf("lamp reports: %d checks ok\n", checks);
  return 0;
}
