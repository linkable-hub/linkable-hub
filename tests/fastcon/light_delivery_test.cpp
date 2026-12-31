// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of confirmed commands for a single lamp's light entity (fastcon_light_delivery.cpp), on a fake clock: the
// first send is byte for byte what it is without `delivery:`, a silent lamp gets the state again, a quick series asks
// only about its last state, effects are not tracked, the newest command wins whoever sends it, a change made elsewhere
// ends the resends and shows in the entity, a new command does not wait for an answer, and a light without `confirm: true`.
#include <algorithm>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_light.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;

struct Aired { uint32_t t; Bytes rf; };
static std::vector<Aired> air;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { air.push_back({g_now, cur}); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s (line %d)\n", msg, __LINE__); failures++; } } while (0)

static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};
static const uint32_t T0 = 1000000;

struct Frame { bool lng{false}, fwd{false}; Bytes data; };
static Frame decode(const Bytes &rf) {
  Frame f;
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return f;
  f.lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = f.lng ? 2 : 6, n = f.lng ? 18 : 12;
  if (dw.size() < at + 4 + n) return f;
  f.fwd = ((dw[at] ^ HDR_KEY[0]) & 0x80) != 0;
  for (size_t i = 0; i < n; i++) f.data.push_back(dw[at + 4 + i] ^ KEY[i & 3]);
  return f;
}
static bool is_query(const Frame &f) { return f.lng && f.data.size() >= 5 && f.data[0] == 0 && f.data[1] == 0x40; }
// The light data of a command for this light ("" = another frame).
static std::string control(const Frame &f, uint8_t light) {
  if (f.lng || f.data.size() < 2 || (f.data[0] & 0x0f) != 2 || f.data[1] != light) return "";
  std::string s;
  char b[3];
  for (int i = 0; i < (f.data[0] >> 4) - 1; i++) { snprintf(b, sizeof b, "%02x", f.data[2 + i]); s += b; }
  return s;
}
static Bytes reply(uint8_t addr, const Bytes &data, uint8_t seq) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>(data.size() << 4)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, KEY[3], 0x00};
  hdr[3] = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) hdr[3] += b;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}

struct Rig {
  FastconController c;
  FastconLight light{7};
  light::LightState state;
  std::vector<DeliveryReport> reports;
  uint8_t seq{0};
  explicit Rig(bool delivery = true, bool follow = false, bool confirm = true) {
    g_now = T0;
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    c.set_delivery(delivery);
    c.add_on_delivery_callback([this](const DeliveryReport &r) { reports.push_back(r); });
    light.set_controller(&c);
    if (confirm) light.set_confirm(true);
    light.set_color_interlock(true);
    light.set_state_from_replies(follow);
    light.setup_state(&state);
    light.setup();
    write(true, 1, 1, 1);  // the state restored at boot is not sent
    air.clear();
  }
  void write(bool on, float r, float g, float b, float bri = 1.0f) {
    auto &v = state.current_values;
    v.on = on;
    v.mode = light::ColorMode::RGB;
    v.red = r; v.green = g; v.blue = b; v.brightness = bri;
    light.write_state(&state);
  }
  void run(uint32_t ms) { while (ms--) { g_now++; c.loop(); } }
  void hear(const Bytes &d) { const Bytes f = reply(7, d, ++seq); c.pairing_handle_frame_(f.data(), f.size(), true); }
  size_t count(const std::string &e) const {
    return std::count_if(reports.begin(), reports.end(), [&](const DeliveryReport &r) { return r.event == e; });
  }
};
static size_t queries() {
  return std::count_if(air.begin(), air.end(), [](const Aired &a) { return is_query(decode(a.rf)); });
}
static std::vector<std::string> controls(uint8_t light = 7) {
  std::vector<std::string> out;
  for (auto &a : air) if (auto s = control(decode(a.rf), light); !s.empty()) out.push_back(s);
  return out;
}

static const Bytes RED = {0x7f, 0, 0xff, 0, 0, 0}, BLUE = {0x7f, 0xff, 0, 0, 0, 0}, GREEN = {0x7f, 0, 0, 0xff, 0, 0},
                   OFF = {0, 0, 0xff, 0, 0, 0};

static void test_confirm() {
  std::vector<Bytes> plain;
  {
    Rig r(false);
    r.write(false, 1, 0, 0);
    r.run(300);
    r.write(true, 1, 0, 0);
    r.run(5000);
    CHECK(queries() == 0 && r.c.deliveries_.empty(), "delivery off: nothing asked");
    for (auto &a : air) plain.push_back(a.rf);
  }
  Rig r;
  r.write(false, 1, 0, 0);
  r.run(300);
  r.write(true, 1, 0, 0);
  r.run(490);
  CHECK(air.size() == plain.size(), "the first send has as many frames as without delivery");
  bool same = air.size() == plain.size();
  for (size_t i = 0; same && i < plain.size(); i++) {
    const Frame a = decode(air[i].rf), b = decode(plain[i]);
    same = a.fwd == b.fwd && a.data == b.data;
  }
  CHECK(same, "and the same content and relay flag");
  CHECK(queries() == 0 && r.reports.empty(), "nothing asked before it has settled");
  r.run(200);
  CHECK(queries() == 1, "then one question");
  r.hear(RED);
  CHECK(r.count("confirmed") == 1 && r.c.deliveries_.empty(), "the lamp's answer confirms it");
  const size_t n = air.size();
  r.run(20000);
  CHECK(air.size() == n, "and nothing more is sent");
}

static void test_silent_lamp() {
  Rig r;
  r.write(false, 1, 0, 0);
  r.run(300);
  air.clear();
  r.write(true, 1, 0, 0);
  r.run(11000);
  const auto s = controls();
  size_t power = 0, color = 0;
  for (auto &x : s) { power += x == "80"; color += x == "ff00ff000000"; }
  CHECK(s.size() == power + color, "a resend is the same light data");
  CHECK(color >= 5 && power == 2, "resent often, but few power commands");
  for (auto &a : air) if (!control(decode(a.rf), 7).empty()) CHECK(decode(a.rf).fwd, "resends are relayed like the entity's command");
  r.hear(OFF);
  CHECK(r.c.deliveries_.size() == 1, "still off: goes on");
  r.run(5000);
  r.hear(RED);
  CHECK(r.count("confirmed") == 1, "confirmed in the end");
  r.write(true, 0, 0, 1);
  r.run(181000);
  CHECK(r.count("failed") == 1 && r.c.deliveries_.empty(), "a lamp that never answers: failed after give_up");
}

static void test_series() {
  Rig r;
  for (int i = 0; i < 125; i++) {  // a transition: 2 s, a write every 16 ms
    r.write(true, 1.0f - i / 124.0f, 0, i / 124.0f);
    r.run(16);
  }
  CHECK(queries() == 0 && r.reports.empty() && r.c.deliveries_.size() == 1, "no question and no event during a transition");
  r.run(700);
  CHECK(queries() == 1 && r.count("queued") == 0, "one question at the end");
  CHECK(controls().back() == "ffff00000000", "the last state was sent last");
  r.hear({0x7f, 0x70, 0x8f, 0, 0, 0});  // it missed the last steps
  CHECK(r.c.deliveries_.size() == 1, "a step in between is not someone else's change");
  r.run(1200);
  CHECK(controls().back() == "ffff00000000", "the last state again");
  r.hear(BLUE);
  CHECK(r.count("confirmed") == 1 && r.reports.size() == 1, "confirmed, once");
  for (int i = 0; i < 125; i++) {  // back to red, and now the state before is known
    r.write(true, i / 124.0f, 0, 1.0f - i / 124.0f);
    r.run(16);
  }
  r.run(700);
  r.hear({0x7f, 0x70, 0x8f, 0, 0, 0});
  CHECK(r.c.deliveries_.size() == 1 && r.count("overridden") == 0, "nor with the state before known");
}

static void test_latest_wins() {
  Rig r;
  r.write(true, 1, 0, 0);
  r.run(1000);
  r.write(true, 0, 0, 1);
  CHECK(r.count("cancelled") == 1 && r.reports[0].reason == "superseded", "a newer change of the entity replaces it");
  air.clear();
  r.run(4000);
  for (auto &s : controls()) CHECK(s == "ffff00000000", "the older state is never sent again");
  r.c.lamp_set({7}, true, 255, 0, 255, 0, 0, 0);
  CHECK(r.c.deliveries_.size() == 1 && r.c.deliveries_[0].want.green == 255, "an action replaces it");
  r.write(true, 1, 0, 0);
  r.run(100);
  r.c.cancel_lights({7});  // the other bridge has a command for it
  CHECK(r.c.deliveries_.empty(), "a command of the other bridge ends it, also while it settles");
  r.write(true, 0, 0, 1);
  r.run(1000);
  {
    FastconController::CommandScope all(&r.c, {0});
    r.c.queueCommand(0, r.c.lamp_frame(0, {0x00}));
  }
  CHECK(r.c.deliveries_.empty(), "so does one for all lamps");
}

// What the lamp can still show, and that it still needs the power command, survive a second change.
static void test_second_change() {
  Rig r;
  r.write(false, 1, 0, 0);
  r.run(5000);
  r.hear(OFF);
  r.write(true, 1, 0, 0);
  r.run(100);
  r.write(true, 0, 0, 1);
  r.run(700);
  air.clear();
  r.run(1000);
  auto s = controls();
  CHECK(s.size() == 2 && s[0] == "80" && s[1] == "ffff00000000", "the resend still has the power command");
  r.hear(RED);
  r.hear(OFF);
  CHECK(r.c.deliveries_.size() == 1, "red and off are both this bridge's own older states");
  r.hear(GREEN);
  CHECK(r.count("overridden") == 1, "green is not");
}

static void test_effects() {
  Rig r;
  r.write(true, 1, 0, 0);
  r.run(1000);
  CHECK(r.c.deliveries_.size() == 1, "pending");
  r.light.start_lamp_effect("full_color", 60);
  r.write(true, 1, 0, 0);
  CHECK(r.c.deliveries_.empty(), "a lamp effect ends the pending confirmation");
  r.run(1000);
  air.clear();
  r.run(10000);
  CHECK(queries() == 0 && controls().empty(), "and is not confirmed itself");
  Rig e;
  e.state.effect = 1;
  e.write(true, 0, 1, 0);
  e.run(5000);
  CHECK(queries() == 0 && e.c.deliveries_.empty(), "an ESPHome effect is not confirmed");
}

static void test_changed_elsewhere() {
  Rig r(true, true);
  r.write(true, 1, 0, 0);
  r.run(700);
  r.hear(RED);
  r.run(4000);
  r.write(true, 0, 0, 1);
  r.run(700);
  r.hear(RED);  // the state before: not applied yet
  CHECK(r.c.deliveries_.size() == 1, "the state before the command: goes on");
  r.hear(GREEN);
  CHECK(r.count("overridden") == 1 && r.c.deliveries_.empty(), "a third state: someone else, no more resends");
  CHECK(r.state.current_values.green > 0.99f && r.state.current_values.blue < 0.01f, "the entity shows it at once");
  air.clear();
  r.light.write_state(&r.state);
  r.run(10000);
  CHECK(controls().empty(), "nothing is sent against it");
  Rig u;  // nothing known about the lamp before
  u.write(true, 0, 0, 1);
  u.run(700);
  u.hear(RED);
  CHECK(u.c.deliveries_.size() == 1, "the first other state may be the one before");
  u.hear(GREEN);
  CHECK(u.count("overridden") == 1, "a second one is not");
}

static void test_control_stays_quick() {
  uint32_t worst[2] = {0, 0};
  for (bool delivery : {false, true})
    for (uint32_t at = 400; at < 9000; at += 23) {
      Rig r(delivery);
      r.write(true, 1, 0, 0);
      r.run(at);
      air.clear();
      const uint32_t from = g_now;
      r.write(true, 0, 0, 1);
      while (controls().empty() || controls().back() != "ffff00000000") { r.run(1); if (g_now - from > 3000) break; }
      worst[delivery] = std::max(worst[delivery], g_now - from);
    }
  printf("a new command goes on air after at most %u ms (delivery off: %u ms)\n", (unsigned) worst[1], (unsigned) worst[0]);
  CHECK(worst[1] <= 150, "a new command does not wait for a lamp's answer");
}

// Eight silent lamps with many tries: the radio does not listen all the time.
static void test_listening_has_gaps() {
  Rig r;
  r.c.set_delivery_timing(1000, 60000, 60000, 300000, 4000);
  for (int32_t id = 7; id < 15; id++) r.c.lamp_set({id}, true, 255, 0, 255, 0, 0, 0);
  uint32_t open = 0, longest = 0, closed = 0;
  for (uint32_t t = 0; t < 120000; t++) {
    r.run(1);
    open = r.c.pairing_ ? open + 1 : 0;
    longest = std::max(longest, open);
    closed += !r.c.pairing_;
  }
  printf("listening at most %u ms at a stretch, %u ms of 120 s free\n", (unsigned) longest, (unsigned) closed);
  CHECK(longest <= 17000 && closed >= 20000, "gaps for pairing");
}

static void test_not_confirmed() {
  Rig r(true, false, false);
  r.write(true, 1, 0, 0);
  r.run(20000);
  CHECK(queries() == 0 && r.c.deliveries_.empty() && r.reports.empty() && controls().size() == 1, "without confirm: as before");
  r.c.lamp_set({7}, true, 255, 0, 255, 0, 0, 0);
  r.write(true, 1, 0, 0);
  CHECK(r.c.deliveries_.empty(), "its command still ends a pending one");
}

int main() {
  setvbuf(stdout, nullptr, _IONBF, 0);
  test_confirm();
  test_silent_lamp();
  test_series();
  test_latest_wins();
  test_second_change();
  test_effects();
  test_changed_elsewhere();
  test_control_stays_quick();
  test_listening_has_gaps();
  test_not_confirmed();
  printf(failures ? "light_delivery: %d FAILED\n" : "light_delivery: all passed\n", failures);
  return failures != 0;
}
