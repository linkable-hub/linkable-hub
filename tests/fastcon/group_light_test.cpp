// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 MajorMaxdom
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of group lights (light_ids; fastcon_group_light.cpp): one change is one command for all lamps, the group and
// its lamps' own entities agree without sending anything extra, nothing is sent at boot, and who wins when both change at
// once. A group with some lamps on: how many frames, and what lamps that miss some of them make of it. Also the fallback to one command per lamp, lamps on two mesh keys, the repeated selectors (group_selects) and the
// delivery manager. The entities run in a small model of ESPHome's LightState loop.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <functional>
#include <map>
#include <memory>
#include <random>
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
using Values = light::LightColorValues;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;

static std::vector<Bytes> air;
static std::vector<uint32_t> air_at;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { air.push_back(cur); air_at.push_back(g_now); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

#ifndef RANDOM_RUNS
#define RANDOM_RUNS 3000u  // more: EXTRA_FLAGS=-DRANDOM_RUNS=...
#endif
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s (line %d)\n", msg, __LINE__); failures++; } } while (0)
static void expect(const std::string &got, const std::string &want, const char *msg, int line) {
  if (got == want) return;
  printf("FAIL: %s (line %d)\n  got  '%s'\n  want '%s'\n", msg, line, got.c_str(), want.c_str());
  failures++;
}
#define SENDS(got, want, msg) expect(got, want, msg, __LINE__)

static const Key KEY = {0x11, 0x22, 0x33, 0x44}, KEY2 = {0xa1, 0xb2, 0xc3, 0xd4};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};

// One frame as text, independent of the controller: "sel(1,3) ", "all:80 " (group command) or "1:80 " (one lamp).
// With g_nonces a selector is "sel#<nonce>(...) ".
// "r" in front: relayed (forward flag); "k2" in front: on the second key; "query " for a status question.
static bool g_nonces = false;
static std::string text(const Bytes &rf) {
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return "? ";
  const bool lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = lng ? 2 : 6, n = lng ? 18 : 12;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = dw[at + i] ^ HDR_KEY[i];
  for (const Key *k : {&KEY, &KEY2}) {
    if (h[2] != (*k)[3]) continue;
    Bytes p(n);
    for (size_t i = 0; i < n; i++) p[i] = dw[at + 4 + i] ^ (*k)[i & 3];
    std::string s = k == &KEY2 ? "k2" : "";
    if (h[0] & 0x80) s += "r";
    if (lng && p[0] == 0x45) {
      s += "sel";
      if (g_nonces) s += "#" + std::to_string(p[3] | p[4] << 8);
      s += "(";
      bool first = true;
      for (int i = 0; i < 104; i++)
        if ((p[5 + (i >> 3)] >> (i & 7)) & 1) { s += (first ? "" : ",") + std::to_string(p[2] + i); first = false; }
      return s + ") ";
    }
    if (lng) return "query ";
    size_t from, len;
    if ((p[0] & 0x0f) == 2) { s += std::to_string(p[1]) + ":"; from = 2; len = (p[0] >> 4) - 1; }
    else if ((p[0] & 0x0f) == 3) { s += p[3] == 0xFD ? "all:" : "stored" + std::to_string(p[3]) + ":"; from = 4; len = (p[0] >> 4) - 3; }
    else return "other ";
    char b[3];
    for (size_t i = 0; i < len; i++) { snprintf(b, sizeof b, "%02x", p[from + i]); s += b; }
    return s + " ";
  }
  return "? ";
}

static Values rgb(float bri, float r, float g, float b) {
  Values v;
  v.mode = ColorMode::RGB; v.on = true; v.brightness = bri; v.red = r; v.green = g; v.blue = b;
  return v;
}
static Values white(float bri) {
  Values v;
  v.mode = ColorMode::WHITE; v.on = true; v.brightness = bri;
  return v;
}
static Values off() { Values v; v.mode = ColorMode::RGB; v.on = false; return v; }
static const Values RED = rgb(1, 1, 0, 0), GREEN = rgb(1, 0, 1, 0), BLUE = rgb(1, 0, 0, 1);

// A light entity: ESPHome's LightState loop around a FastconLight.
struct Entity {
  std::unique_ptr<FastconLight> out;
  light::LightState state;
  bool dirty{false};
  int steps{0};          // of a running transition
  int flash_left{0}, flash_fade{0};  // of a running flash, and how many of its loops fade back
  bool flash_new{false};
  Values from{}, target{};
  explicit Entity(FastconLight *l) : out(l) {
    state.values_changed = [this]() { dirty = true; steps = flash_left = 0; out->update_state(&state); };
    out->setup_state(&state);
  }
  void set(const Values &v) {  // Home Assistant, no transition
    state.transforming = false;
    state.remote_values.target.reset();
    state.current_values = v;
    state.values_changed();
  }
  void fade(const Values &v, int n) {
    auto t = out->create_default_transition();
    from = state.current_values; target = v; steps = n; flash_left = 0;
    state.remote_values.target = v;
    total_ = n;
  }
  // light.turn_on with flash: `v` for n loops, then back (the last `back` loops fade). ESPHome asks the light for a
  // transition each way.
  void flash(const Values &v, int n, int back = 0) {
    if (steps == 0 && flash_left == 0) from = state.remote_values;  // else back to where the running one started
    steps = 0;
    out->create_default_transition();
    target = v; flash_left = n; flash_fade = back; flash_new = true;
    state.remote_values.target = v;
  }
  void loop() {
    if (steps > 0) {
      state.transforming = true;
      steps--;
      const float f = 1.0f - static_cast<float>(steps) / total_;
      Values v = target;
      v.on = true;
      v.brightness = (from.on ? from.brightness : 0) * (1 - f) + (target.on ? target.brightness : 0) * f;
      state.current_values = v;
      out->update_state(&state);
      dirty = true;
      if (steps == 0) { state.current_values = target; state.transforming = false; state.remote_values.target.reset(); }
    } else if (flash_left > 0) {
      state.transforming = true;
      flash_left--;
      if (flash_left == flash_fade) out->create_default_transition();
      if (flash_new || flash_left <= flash_fade) {
        state.current_values = flash_new ? target : from;
        flash_new = false;
        out->update_state(&state);
        dirty = true;
      }
      if (flash_left == 0) { state.current_values = from; state.transforming = false; state.remote_values.target.reset(); }
    }
    if (dirty) { dirty = false; out->write_state(&state); }
  }
  bool shows(const Values &v) const { return same_light(state.remote_values, v); }
  int total_{1};
};

struct Rig {
  FastconController c;
  std::vector<std::unique_ptr<Entity>> all;
  bool reverse;
  bool mixed{false};  // each component's loop() right before its entity's, not all entities first
  explicit Rig(bool rev = false, uint8_t selects = 1, uint8_t repeats = 1) : reverse(rev) {
    g_now = 1000000;
    air.clear();
    g_log().clear();
    c.set_mesh_key(KEY);
    c.set_repeats(repeats);
    c.set_group_selects(selects);
  }
  Entity &lamp(uint8_t id, bool replies = false) {
    auto *l = new FastconLight(id);
    l->set_controller(&c);
    l->set_color_interlock(true);
    l->set_state_from_replies(replies);
    all.push_back(std::make_unique<Entity>(l));
    return *all.back();
  }
  Entity &group(const std::vector<uint8_t> &ids, uint16_t type = 43169) {
    auto *g = new FastconGroupLight();
    g->set_controller(&c);
    g->set_color_interlock(true);
    g->set_light_ids(ids);
    g->set_type_code(type);
    all.push_back(std::make_unique<Entity>(g));
    return *all.back();
  }
  void loop_once() {
    g_now++;
    // Whatever the order of the components.
    for (size_t i = 0; i < all.size(); i++) {
      Entity &e = *all[reverse ? all.size() - 1 - i : i];
      if (mixed) e.out->loop();
      e.loop();
    }
    for (size_t i = 0; i < all.size() && !mixed; i++) all[reverse ? all.size() - 1 - i : i]->out->loop();
    c.loop();
  }
  // Runs, and says what went on air (without the relay mark, unless asked for).
  std::string run(uint32_t ms = 1500, bool relay = false) {
    air.clear();
    air_at.clear();
    for (uint32_t i = 0; i < ms; i++) loop_once();
    std::string s;
    for (auto &f : air) {
      std::string t = text(f);
      if (!relay) {
        const size_t at = t.rfind("k2", 0) == 0 ? 2 : 0;
        if (t[at] == 'r') t.erase(at, 1);
      }
      s += t;
    }
    return s;
  }
  // Every entity restores this state, as after a restart.
  std::string boot(const Values &v = off()) {
    for (auto &e : all) e->out->setup();
    for (auto &e : all) e->set(v);
    return run();
  }
};
static std::string hex(const Bytes &d) {
  std::string s; char b[3];
  for (uint8_t x : d) { snprintf(b, sizeof b, "%02x", x); s += b; }
  return s;
}
static Bytes reply(uint8_t addr, const Bytes &data, uint8_t seq) {  // a lamp's checksummed state reply
  Bytes p = {addr, 0x00, static_cast<uint8_t>(data.size() << 4)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, KEY[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = t;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}
static void hear(Rig &r, const Bytes &f) { r.c.pairing_handle_frame_(f.data(), f.size(), true); }
static size_t count(const std::string &s, const std::string &what) {
  size_t n = 0;
  for (size_t at = s.find(what); at != std::string::npos; at = s.find(what, at + what.size())) n++;
  return n;
}

// --- one command per change ------------------------------------------------------------------------------------
static void test_one_command() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1), &b = r.lamp(3);
    auto &g = r.group({1, 3, 4});  // 4 has no entity
    SENDS(r.boot(), "", "nothing is sent at boot");
    g.set(RED);
    SENDS(r.run(), "sel(1,3,4) all:80 all:ff00ff000000 ", "on: selector, power, state, once for all");
    CHECK(a.shows(RED) && b.shows(RED), "the lamps' entities show it");
    g.set(rgb(0.5, 0, 0, 1));
    SENDS(r.run(), "sel(1,3,4) all:c0ff00000000 ", "lit lamps get no power command");
    CHECK(a.shows(rgb(0.5, 0, 0, 1)), "the lamps follow");
    g.set(white(1));
    SENDS(r.run(), "sel(1,3,4) all:ff0000007f7f ", "white, no color with it");
    CHECK(a.shows(white(1)) && b.shows(white(1)), "white on the lamps too");
    g.set(off());
    SENDS(r.run(), "sel(1,3,4) all:00 ", "off");
    CHECK(!a.state.current_values.on && !b.state.current_values.on && !g.state.current_values.on, "all off");
    a.set(GREEN);
    SENDS(r.run(), "1:80 1:ff0000ff0000 ", "a lamp's own entity still works, and brings its power command");
    CHECK(g.shows(GREEN), "one lamp on: the group is on, with its color");
    CHECK(!b.state.current_values.on, "the other lamp stays off");
  }
}

// The group sends the same light data as a lamp's own entity, at every brightness.
static void test_same_bytes() {
  int wrong = 0;
  for (int i = 1; i <= 127; i++) {
    for (int color = 0; color < 3; color++) {
      Values v = color == 2 ? white(i / 127.0f) : rgb(i / 127.0f, 1, color ? 0.5f : 0, 0.25f);
      v.color_brightness = color == 1 ? 0.7f : 1;
      Rig r;
      auto &g = r.group({1, 3});
      r.boot(rgb(1, 0, 0, 0.9f));
      g.set(v);
      const std::string got = r.run(300);
      light::LightState one;
      one.current_values = v;
      const std::string want = "sel(1,3) all:" + hex(color == 2 ? r.c.get_white_light_data(&one) : r.c.get_light_data(&one)) + " ";
      if (got != want && wrong++ == 0) printf("  step %d color %d: got '%s' want '%s'\n", i, color, got.c_str(), want.c_str());
    }
  }
  CHECK(wrong == 0, "same bytes as a single entity");
}

static void test_transition() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1);
    auto &b = r.lamp(3);
    auto &g = r.group({1, 3});
    r.boot();
    g.fade(RED, 200);
    SENDS(r.run(), "sel(1,3) all:80 all:ff00ff000000 ", "a transition is one command, for its end");
    CHECK(a.shows(RED) && b.shows(RED) && g.shows(RED), "all show the end");
    g.fade(off(), 200);
    SENDS(r.run(), "sel(1,3) all:00 ", "and off too");
    CHECK(a.shows(off()) && b.shows(off()) && g.shows(off()), "all off");
    a.fade(BLUE, 3);  // a lamp's own transition is sent step by step, as before
    const std::string s = r.run();
    CHECK(s.find("sel(") == std::string::npos && s.find("1:ffff00000000 ") != std::string::npos, "only the lamp's frames");
    CHECK(g.shows(BLUE), "the group follows it");
    // The group is changed while the lamp fades: the lamp's fade ends and is not sent any more.
    a.fade(GREEN, 400);
    r.run(100);
    g.set(RED);
    SENDS(r.run(1), "", "(nothing on air yet)");
    r.run();
    CHECK(a.shows(RED) && a.steps == 0, "the newer group command ends the lamp's transition");
  }
}

// --- state agreement -------------------------------------------------------------------------------------------
static void test_agree() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1, true), &b = r.lamp(3, true);
    auto &g = r.group({1, 3});
    auto &h = r.group({3, 4});
    r.boot();
    g.set(RED);
    r.run();
    CHECK(h.shows(RED), "a group that shares a lamp shows that lamp");
    b.set(BLUE);
    SENDS(r.run(), "3:ffff00000000 ", "the lamp only; the group sends nothing");
    CHECK(g.shows(BLUE) && a.shows(RED), "mixed: the group shows the lamp changed last");
    b.set(off());
    SENDS(r.run(), "3:00 ", "one lamp off");
    CHECK(g.shows(RED), "still on, with the color of the lamp that is on");
    CHECK(!h.state.current_values.on, "the other group has no lamp on");
    a.set(off());
    r.run();
    CHECK(!g.state.current_values.on, "off when the last lamp is");
    CHECK(g.state.current_values.red == 1 && g.state.current_values.blue == 0, "it keeps its color for the next turn-on");
    // A status reply.
    r.run(4000);
    hear(r, reply(1, {0x40, 0xff, 0, 0, 0, 0}, 1));
    SENDS(r.run(), "", "a reply sends nothing");
    CHECK(a.state.current_values.on && g.shows(a.state.current_values), "the group takes it over from the lamp's entity");
    hear(r, reply(1, {0, 0xff, 0, 0, 0, 0}, 2));
    SENDS(r.run(), "", "nor does the next one");
    CHECK(!g.state.current_values.on, "off again");
    const int before = g.state.performs + a.state.performs + b.state.performs + h.state.performs;
    SENDS(r.run(5000), "", "quiet");
    CHECK(before == g.state.performs + a.state.performs + b.state.performs + h.state.performs, "no entity keeps publishing");
  }
  // A lamp without its own entity counts with what the group light last sent.
  Rig r;
  auto &a = r.lamp(1);
  auto &g = r.group({1, 4});
  r.boot();
  g.set(RED);
  r.run();
  a.set(off());
  r.run();
  CHECK(g.shows(RED), "lamp 4 is still on");
}

static void test_boot() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1), &b = r.lamp(3);
    auto &g = r.group({1, 3});
    for (auto &e : r.all) e->out->setup();
    a.set(BLUE); b.set(off()); g.set(off());  // the group's restored state is out of date
    SENDS(r.run(), "", "nothing is sent");
    CHECK(g.shows(BLUE) && a.shows(BLUE) && !b.state.current_values.on, "the group shows what the lamps restored");
    g.set(RED);
    SENDS(r.run(), "3:80 sel(1,3) all:ff00ff000000 ", "power only for the lamp that was off");
  }
  Rig r;  // no entities for the lamps
  auto &g = r.group({1, 3});
  SENDS(r.boot(RED), "", "restored on: nothing is sent");
  CHECK(g.shows(RED), "and it stays on");
  g.set(BLUE);
  SENDS(r.run(), "sel(1,3) all:ffff00000000 ", "no power command for lamps that were on");
}

// Both changed before ESPHome writes either: the change made last wins, whatever the order in the YAML.
static void test_order() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1), &b = r.lamp(3);
    auto &g = r.group({1, 3});
    auto &h = r.group({3, 4});
    r.boot(RED);
    g.set(GREEN); a.set(BLUE);
    std::string s = r.run();
    CHECK(a.shows(BLUE) && b.shows(GREEN) && g.shows(BLUE), "the lamp was last");
    CHECK(s.rfind("1:ffff00000000") != std::string::npos && s.find("1:ff0000ff0000") == std::string::npos, "1 gets blue");
    if (s.find("sel(1,3) all:ff0000ff0000") != std::string::npos)
      CHECK(s.rfind("1:ffff00000000") > s.rfind("all:"), "and gets it after the group's");
    a.set(RED); g.set(GREEN);
    s = r.run();
    CHECK(a.shows(GREEN) && b.shows(GREEN) && g.shows(GREEN), "the group was last");
    CHECK(s.find("all:ff0000ff0000") != std::string::npos, "the group's command goes out");
    CHECK(s.find("1:ff00ff000000") == std::string::npos || s.rfind("1:ff00ff000000") < s.rfind("all:"), "after the lamp's");
    g.set(RED); h.set(BLUE);
    r.run();
    CHECK(a.shows(RED) && b.shows(BLUE), "two groups: the lamp they share gets the last");
    h.set(GREEN); g.set(BLUE);
    r.run();
    CHECK(a.shows(BLUE) && b.shows(BLUE), "the other way round too");
  }
}

// --- when there is no group command ----------------------------------------------------------------------------
static void test_fallback() {
  auto warned = [](const char *what) {
    size_t n = 0;
    for (auto &l : g_log()) n += l[0] == 'W' && l.find(what) != std::string::npos;
    return n;
  };
  {
    Rig r;
    auto &a = r.lamp(1);
    auto &g = r.group({1, 3}, 0);
    r.boot();
    g.set(RED);
    SENDS(r.run(), "1:80 3:80 1:ff00ff000000 3:ff00ff000000 ", "type unknown: one command per lamp");
    CHECK(a.shows(RED), "the entities still agree");
    g.set(BLUE);
    r.run();
    CHECK(warned("type_code") == 1, "the log says why, once");
    r.c.set_lamps("1\t0\t43169\tA\n3\t0\t43169\tB");
    g.set(RED);
    SENDS(r.run(), "sel(1,3) all:ff00ff000000 ", "the lamp list knows the type");
    r.c.set_lamps("1\t0\t43169\tA\n3\t0\t43168\tB");
    g.set(BLUE);
    SENDS(r.run(), "1:ffff00000000 3:ffff00000000 ", "two types: one command per lamp");
    CHECK(warned("different device types") == 1, "with the reason");
  }
  { // two mesh keys: one group command per key
    Rig r;
    r.c.set_key(2, "a1b2c3d4", true);
    r.c.set_light_kvno({3, 4}, 2);
    auto &g = r.group({1, 2, 3, 4});
    r.boot();
    g.set(RED);
    std::string s = r.run();
    CHECK(s.find("sel(1,2) all:80 all:ff00ff000000 ") != std::string::npos &&
              s.find("k2sel(3,4) k2all:80 k2all:ff00ff000000 ") != std::string::npos,
          "one group per key");
    CHECK(count(s, "sel(") == 2 && count(s, "all:") == 4, "and nothing else");
  }
}

// --- selectors ---------------------------------------------------------------------------------------------------
static void test_selects() {
  Rig r(false, 3);
  auto &g = r.group({1, 3}), &h = r.group({4, 5});
  r.boot(BLUE);
  g.set(RED);
  SENDS(r.run(), "sel(1,3) sel(1,3) sel(1,3) all:ff00ff000000 ", "after a start: any lamp could still be selected");
  g.set(GREEN);
  SENDS(r.run(), "sel(1,3) all:ff0000ff0000 ", "same lamps: once");
  h.set(RED);
  SENDS(r.run(), "sel(4,5) sel(4,5) sel(4,5) all:ff00ff000000 ", "other lamps: 1 and 3 must hear that they are out");
  g.set(RED);
  SENDS(r.run(), "sel(1,3) sel(1,3) sel(1,3) all:ff00ff000000 ", "and back: now 4 and 5 must");
  h.set(BLUE);
  // Replaced before its state went out: a selector with nothing after it is not sent.
  r.run();
  h.set(GREEN);
  r.run(3);
  h.set(BLUE);
  const std::string s = r.run();
  CHECK(count(s, "all:") == 1 && s.find("all:ffff00000000") != std::string::npos, "only the newest state");
  Rig one(false, 1);
  auto &k = one.group({1, 3});
  one.boot(BLUE);
  k.set(RED);
  SENDS(one.run(), "sel(1,3) all:ff00ff000000 ", "group_selects: 1");
  // What the repeated selectors cost with 3 repeats (the numbers in docs/protocols/fastcon.md).
  for (uint8_t selects : {1, 3}) {
    Rig c(false, selects, 3);
    auto &x = c.group({1, 3}), &y = c.group({4, 5}), &z = c.group({6, 7}), &w = c.group({1, 3, 4, 5, 6, 7});
    c.boot(BLUE);
    x.set(RED);
    c.run(3000);
    x.set(GREEN);
    c.run(3000);
    CHECK(air.size() == 6, "the same lamps again");
    y.set(RED);
    c.run(3000);
    CHECK(air.size() == (selects == 1 ? 6u : 8u), "other lamps");
    x.set(RED); y.set(BLUE); z.set(RED);
    c.run(6000);
    CHECK(air.size() == (selects == 1 ? 18u : 36u), "three groups at once: each selector is repeated in every round");
    w.set(BLUE);
    c.run(6000);
    CHECK(air.size() == (selects == 1 ? 6u : 8u), "more lamps than the last time: the new ones must hear it too");
  }
}

// Another bridge takes over one lamp while a group's command waits: the rest is rebuilt for the other lamps.
static void test_cancel() {
  Rig r(false, 1);
  auto &a = r.lamp(1);
  r.lamp(3);
  auto &g = r.group({1, 3, 4});
  r.boot();
  a.set(RED);
  r.run();
  g.set(GREEN);
  for (auto &e : r.all) e->loop();  // queued, not sent
  r.c.cancel_lights({4});
  const std::string s = r.run();
  CHECK(s.find("4") == std::string::npos, "nothing for the cancelled lamp");
  CHECK(s.find("3:80") != std::string::npos && s.find("1:80") == std::string::npos, "power still only for the lamp that was off");
  CHECK(s.find("sel(1,3) ") != std::string::npos && s.find("all:ff0000ff0000") != std::string::npos, "the others get the group's command");
}

// --- a group stored in the lamps (stored_group) -------------------------------------------------------------------
static Entity &stored(Rig &r, const std::vector<uint8_t> &ids, uint8_t number) {
  Entity &g = r.group(ids);
  static_cast<FastconGroupLight *>(g.out.get())->set_stored_group(number);
  return g;
}

static void test_stored_group() {
  for (bool rev : {false, true}) {
    Rig r(rev, 3);
    auto &a = r.lamp(1), &b = r.lamp(3);
    auto &g = stored(r, {1, 3, 4}, 2);
    SENDS(r.boot(), "", "nothing is sent at boot");
    g.set(RED);
    SENDS(r.run(), "stored2:80 stored2:ff00ff000000 ", "on: power and state, no selector");
    CHECK(a.shows(RED) && b.shows(RED), "the lamps' entities show it");
    g.set(GREEN);
    SENDS(r.run(), "stored2:ff0000ff0000 ", "a change of lit lamps is one frame");
    g.set(off());
    SENDS(r.run(), "stored2:00 ", "off");
    a.set(GREEN);
    r.run();
    g.set(BLUE);
    SENDS(r.run(), "3:80 4:80 stored2:ffff00000000 ", "only the lamps that are off get the power command");
  }
  {  // More lamps to power than go one by one: they are selected, the state still goes to the stored group.
    Rig r;
    auto &a = r.lamp(1);
    auto &g = stored(r, {1, 2, 3, 4, 5}, 7);
    r.boot();
    a.set(GREEN);
    r.run();
    g.set(BLUE);
    SENDS(r.run(), "sel(2,3,4,5) all:80 stored7:ffff00000000 ", "power to the selected lamps, state to all");
  }
  {  // A lamp changed after the group keeps its state: the others can't be reached by the stored number.
    Rig r;
    auto &a = r.lamp(1);
    r.lamp(3);
    auto &g = stored(r, {1, 3, 4}, 2);
    r.boot(RED);
    g.state.values_changed();
    g.set(GREEN);
    a.set(BLUE);
    const std::string s = r.run();
    CHECK(s.find("stored2") == std::string::npos && s.find("sel(3,4) all:ff0000ff0000 ") != std::string::npos,
          "the rest is a temporary group");
    CHECK(a.shows(BLUE), "the lamp keeps the newer state");
  }
  {  // Another bridge took over a lamp before the command went out.
    Rig r;
    auto &g = stored(r, {1, 3, 4}, 2);
    r.boot(RED);
    g.set(GREEN);
    for (auto &e : r.all) e->loop();  // queued, not sent
    r.c.cancel_lights({4});
    SENDS(r.run(), "sel(1,3) all:ff0000ff0000 ", "without that lamp it is a temporary group");
  }
  {  // The newest command wins against repeats, in both directions.
    Rig r(false, 1, 3);
    auto &a = r.lamp(1);
    auto &g = stored(r, {1, 3}, 2);
    r.boot(RED);
    a.set(BLUE);
    r.run(20);
    g.set(GREEN);
    std::string s = r.run();
    CHECK(count(s, "stored2:ff0000ff0000") == 3 && s.find("1:", s.find("stored2:")) == std::string::npos,
          "no repeat of the lamp's older command after the group's");
    g.set(RED);
    r.run(20);
    a.set(BLUE);
    s = r.run();
    CHECK(s.size() > 15 && s.rfind("1:ffff00000000") > s.rfind("stored2:") + 1, "the lamp's newer command goes last");
  }
  {  // Lamps on two keys: one command per key, to the same number.
    Rig r;
    auto &g = stored(r, {1, 3}, 2);
    r.c.set_key(2, "a1b2c3d4", false);
    r.c.set_light_kvno({3}, 2);
    r.boot(RED);
    g.set(GREEN);
    SENDS(r.run(), "stored2:ff0000ff0000 k2stored2:ff0000ff0000 ", "one command per key");
  }
}

// --- a group with some lamps on ----------------------------------------------------------------------------------
// What the lamps make of the frames on air. `miss(frame number, lamp)`: the lamp does not hear that one.
struct Lamps {
  struct Lamp { bool on{false}, selected{false}; int power_when_on{0}; std::string shows; };
  std::map<int, Lamp> l;
  void hear(const std::string &air, const std::function<bool(size_t, int)> &miss = nullptr) {
    size_t n = 0;
    for (size_t at = 0, end; (end = air.find(' ', at)) != std::string::npos; at = end + 1, n++) {
      std::string f = air.substr(at, end - at);
      const size_t colon = f.find(':');
      for (auto &p : l) {
        if (miss && miss(n, p.first)) continue;
        if (f.rfind("sel(", 0) == 0) {
          p.second.selected = ("," + f.substr(4, f.size() - 5) + ",").find("," + std::to_string(p.first) + ",") != std::string::npos;
          continue;
        }
        const std::string to = f.substr(0, colon), data = f.substr(colon + 1);
        if (to != std::to_string(p.first) && !(to == "all" && p.second.selected)) continue;
        if (data == "80") { p.second.power_when_on += p.second.on; p.second.on = true; }
        else if (data == "00") p.second.on = false;
        else p.second.shows = data;  // an off lamp stays off
      }
    }
  }
  bool all(const std::string &data) const {
    for (auto &p : l) if (!p.second.on || p.second.shows != data) return false;
    return true;
  }
};
static const char *const BLUE_DATA = "ffff00000000", *const GREEN_DATA = "ff0000ff0000";

struct PartlyLit {  // a group of lamps 1..n of which 1..lit are on
  Rig r;
  Entity *g;
  Lamps lamps;
  PartlyLit(int n, int lit, uint8_t selects = 3, uint8_t repeats = 3) : r(false, selects, repeats) {
    std::vector<uint8_t> ids;
    std::vector<Entity *> on;
    for (int i = 1; i <= n; i++) ids.push_back(i);
    for (int i = 1; i <= lit; i++) on.push_back(&r.lamp(i));
    g = &r.group(ids);
    r.boot();
    for (auto *e : on) e->set(RED);
    r.run(3000);
    for (int i = 1; i <= n; i++) lamps.l[i].on = i <= lit;
  }
};

static void test_partly_lit() {
  for (auto &want : std::vector<std::pair<int, size_t>>{{2, 11}, {3, 14}, {4, 17}, {5, 20}, {6, 24}, {13, 24}, {20, 24}, {40, 24}}) {
    PartlyLit p(want.first, 1);
    p.g->set(BLUE);
    const std::string s = p.r.run(12000);
    CHECK(air.size() == want.second, ("frames for " + std::to_string(want.first) + " lamps, one on: " + std::to_string(air.size())).c_str());
    p.lamps.hear(s);
    CHECK(p.lamps.all(BLUE_DATA), "all lamps on and blue");
    CHECK(p.lamps.l[1].power_when_on == 0, "the lit lamp gets no power command");
  }
  {
    PartlyLit p(7, 2, 1, 1);
    p.g->set(BLUE);
    SENDS(p.r.run(), "sel(3,4,5,6,7) all:80 sel(1,2,3,4,5,6,7) all:ffff00000000 ", "power for the lamps that are off, then the state for all");
    PartlyLit q(4, 2, 1, 1);
    q.g->set(BLUE);
    SENDS(q.r.run(), "3:80 4:80 sel(1,2,3,4) all:ffff00000000 ", "two of them: one by one is not more");
    PartlyLit t(4, 1, 1, 1);
    t.g->set(BLUE);
    SENDS(t.r.run(), "sel(2,3,4) all:80 sel(1,2,3,4) all:ffff00000000 ", "three: as a group");
  }
  { // a lamp may ignore a selector with a nonce it has seen
    PartlyLit p(13, 3, 1, 1);
    p.g->set(BLUE);
    g_nonces = true;
    const std::string s = p.r.run();
    g_nonces = false;
    const size_t one = s.find("sel#"), two = s.find("sel#", one + 1);
    CHECK(one != std::string::npos && two != std::string::npos && s.substr(one, s.find('(', one) - one) != s.substr(two, s.find('(', two) - two),
          "each of the two selectors has its own nonce");
  }
  // Any one frame missed by all lamps does no harm; nor does a lamp that was off miss the second selector every time.
  std::string s;
  {
    PartlyLit p(13, 3);
    p.g->set(BLUE);
    s = p.r.run(12000);
  }
  for (size_t gone = 0; gone < count(s, " "); gone++) {
    PartlyLit p(13, 3);
    p.lamps.hear(s, [&](size_t n, int) { return n == gone; });
    CHECK(p.lamps.all(BLUE_DATA), "one frame missed: all on and blue");
    for (int i = 1; i <= 3; i++) CHECK(p.lamps.l[i].power_when_on == 0, "and no lit lamp gets power");
  }
  {
    std::set<size_t> second;
    size_t n = 0;
    for (size_t at = 0, end; (end = s.find(' ', at)) != std::string::npos; at = end + 1, n++)
      if (s.compare(at, 6, "sel(1,") == 0) second.insert(n);
    CHECK(second.size() == 9, "the second selector: three times a round");
    Lamps l;
    for (int i = 4; i <= 13; i++) l.l[i];
    l.hear(s, [&](size_t k, int) { return second.count(k) != 0; });
    CHECK(l.all(BLUE_DATA), "they are still selected");
  }
  { // One round only, and every lamp misses two of the three copies of both selectors.
    PartlyLit p(13, 3, 3, 1);
    p.g->set(BLUE);
    const std::string t = p.r.run();
    CHECK(air.size() == 8, "three selectors, power, three selectors, state");
    p.lamps.hear(t, [](size_t n, int) { return n % 4 < 2; });
    CHECK(p.lamps.all(BLUE_DATA), "one copy of each selector is enough");
    for (int i = 1; i <= 3; i++) CHECK(p.lamps.l[i].power_when_on == 0, "also for the lit lamps");
  }
  // Replaced by a newer state at any moment.
  for (int ms = 0; ms < 1500; ms += 7) {
    PartlyLit p(13, 3);
    p.g->set(BLUE);
    std::string t = p.r.run(ms);
    p.g->set(GREEN);
    t += p.r.run(12000);
    p.lamps.hear(t);
    CHECK(p.lamps.all(GREEN_DATA), "all on, with the newer state");
    for (int i = 1; i <= 3; i++) CHECK(p.lamps.l[i].power_when_on == 0, "no lit lamp gets power");
  }
  // Another bridge takes one lamp over: the others still get it all.
  for (int id : {1, 13})
    for (int ms = 0; ms < 700; ms += 23) {
      PartlyLit p(13, 3);
      p.g->set(BLUE);
      std::string t = p.r.run(ms);
      p.r.c.cancel_lights({static_cast<uint8_t>(id)});
      t += p.r.run(12000);
      p.lamps.hear(t);
      p.lamps.l.erase(id);
      CHECK(p.lamps.all(BLUE_DATA), "the others are on and blue");
      for (int i = 2; i <= 3; i++) CHECK(p.lamps.l[i].power_when_on == 0, "without power for the lit ones");
    }
  // Many such groups at once don't fill the queue.
  {
    Rig r(false, 3, 3);
    std::vector<Entity *> g, on;
    Lamps lamps;
    for (int k = 0; k < 20; k++) {
      std::vector<uint8_t> ids;
      for (int i = 1; i <= 10; i++) { ids.push_back(k * 10 + i); lamps.l[k * 10 + i].on = i == 1; }
      on.push_back(&r.lamp(ids[0]));
      g.push_back(&r.group(ids));
    }
    r.boot();
    for (auto *e : on) e->set(RED);
    r.run(20000);
    for (auto *e : g) e->set(BLUE);
    lamps.hear(r.run(60000));
    CHECK(lamps.all(BLUE_DATA), "20 groups of 10 at once: every lamp is on");
  }
}

// --- state agreement, harder cases -------------------------------------------------------------------------------
static void test_skipped_change() {
  // The second group is switched off, then the first set to what all its lamps show already: that change is newer.
  for (bool rev : {false, true})
    for (bool mixed : {false, true}) {
      Rig r(rev);
      r.mixed = mixed;
      auto &g = r.group({1, 3, 4}), &h = r.group({3, 4});
      r.boot(RED);
      h.set(off());
      g.set(RED);
      r.run();
      CHECK(g.shows(RED) && h.shows(RED), "the group whose change came too late shows its lamps again");
      g.set(off());
      h.set(RED);
      r.run();
      CHECK(g.shows(RED) && h.shows(RED), "the other way round");
    }
}

static void test_changed_by_automation() {
  // An automation on the group's command sets its lamps back to what they showed: the group must see that.
  Rig r;
  auto &a = r.lamp(1), &b = r.lamp(3);
  auto &g = r.group({1, 3});
  r.boot(RED);
  bool armed = true;
  r.c.add_on_lamp_state_callback([&](uint8_t, const LampState &, int32_t) {
    if (!armed) return;
    armed = false;
    a.set(RED);
    b.set(RED);
  });
  g.set(BLUE);
  const std::string s = r.run();
  CHECK(!armed && s.find("1:ff00ff000000") != std::string::npos && s.find("3:ff00ff000000") != std::string::npos, "both lamps are set back");
  CHECK(a.shows(RED) && b.shows(RED) && g.shows(RED), "and the group shows it");
}

static void test_own_change_first() {
  // In one loop pass the lamp's change is written, then the group component runs, then the group's own newer change.
  Rig r;
  r.mixed = true;
  auto &a = r.lamp(1);
  auto &g = r.group({1, 3});
  r.boot(RED);
  a.set(GREEN);
  g.set(BLUE);
  const std::string s = r.run();
  CHECK(g.shows(BLUE) && a.shows(BLUE), "the group's waiting change is not overwritten by the lamp's");
  CHECK(s.find("all:ffff00000000") != std::string::npos, "and goes out");
}

static void test_effect() {
  Rig r;
  auto &a = r.lamp(1);
  auto &g = r.group({1, 3});
  r.boot(RED);
  a.state.default_transition = 1000;
  a.state.effect = 1;
  g.set(BLUE);
  r.run();
  CHECK(a.state.effect == 0, "a command of the group ends the lamp's effect");
  CHECK(a.shows(BLUE) && a.state.last_transition == 0u, "it shows the group's color at once");
  CHECK(a.state.turn_off_triggers == 0, "without an on_turn_off: the lamp was never off");
  CHECK(a.state.default_transition == 1000, "its default transition stays");
  a.state.effect = 1;
  g.set(off());
  r.run();
  CHECK(a.state.effect == 0 && a.state.turn_off_triggers == 1, "switched off: one on_turn_off");
}

// Random changes, transitions and flashes of two groups and their lamps: in the end all lights agree.
static void test_random_agreement() {
  int wrong = 0;
  for (unsigned seed = 1; seed <= RANDOM_RUNS + 0u; seed++) {
    std::mt19937 rnd(seed);
    auto pick = [&](int n) { return static_cast<int>(rnd() % n); };
    Rig r(pick(2) != 0, 1 + pick(3), 1 + pick(3));
    r.mixed = pick(2) != 0;
    std::vector<Entity *> lamps = {&r.lamp(1), &r.lamp(3), &r.lamp(4)};
    std::vector<Entity *> groups = {&r.group({1, 3, 4}), &r.group({3, 4})};
    std::vector<Entity *> e = lamps;
    e.insert(e.end(), groups.begin(), groups.end());
    const Values v[] = {RED, GREEN, BLUE, white(0.5f), off()};
    r.boot(v[pick(5)]);
    std::string did;
    for (int n = 2 + pick(5); n > 0; n--) {
      const int who = pick(5), what = pick(3), val = pick(5);
      const int len = 1 + pick(30);
      did += " " + std::to_string(who) + (what == 0 ? "=" : what == 1 ? "~" : "!") + std::to_string(val) + "/" + std::to_string(len);
      if (what == 0) e[who]->set(v[val]);
      if (what == 1) e[who]->fade(v[val], len);
      if (what == 2) e[who]->flash(v[val % 4], len, pick(2) ? pick(len) : 0);
      const int wait = pick(2) ? 0 : pick(40);
      did += "+" + std::to_string(wait);
      for (int i = 0; i < wait; i++) r.loop_once();
    }
    for (int i = 0; i < 100; i++) r.loop_once();
    bool ok = true;
    for (size_t i = 0; i < 3; i++) {
      const auto *b = r.c.light_board().find(lamps[i]->out->light_id_);
      ok &= same_light(b->values, lamps[i]->state.remote_values);
    }
    for (auto *g : groups) {
      Values want = g->state.remote_values;
      static_cast<FastconGroupLight *>(g->out.get())->from_lamps_(want);
      ok &= g->shows(want);
    }
    if (!ok && wrong++ < 5) printf("  seed %u (rev %d mixed %d):%s\n", seed, r.reverse, r.mixed, did.c_str());
  }
  if (wrong) printf("  %d runs of %d\n", wrong, (int) RANDOM_RUNS);
  CHECK(wrong == 0, "every group shows what its lamps' lights show");
}

// --- questions -------------------------------------------------------------------------------------------------
// The bridge listens for about half a second after a question. That must not happen between a group's selector and its
// command.
static uint32_t first_at(const std::string &frame) {  // when it first went on air in the last run
  for (size_t i = 0; i < air.size(); i++)
    if (text(air[i]) == frame || text(air[i]) == "r" + frame) return air_at[i];
  return 0;
}
// True if a question went out while the group {..}'s first pass was on: after its first selector, before `last`.
static bool interrupted(const std::string &s, const std::string &last) {
  const size_t from = s.find("sel("), to = s.find(last, from);
  return from == std::string::npos || to == std::string::npos || s.substr(from, to - from).find("query ") != std::string::npos;
}
static void test_questions() {
  const std::string blue = "ffff00000000 ";
  for (int lit = 0; lit <= 2; lit++) {  // six questions to other lamps, then a change: one lamp, or a group with 0, 1 or 3 on
    uint32_t took[2];
    for (bool group : {false, true}) {
      Rig r(false, 3, 3);
      auto &a = r.lamp(1), &b = r.lamp(3), &c = r.lamp(4);
      auto &g = r.group({1, 3, 4});
      r.boot(lit ? RED : off());
      if (lit == 1) { b.set(off()); c.set(off()); r.run(); }
      r.c.listen(20);
      for (int id = 21; id <= 26; id++) r.c.query_state({id}, 0);
      r.run(20);
      const uint32_t t0 = g_now;
      (group ? g : a).set(BLUE);
      const std::string s = r.run(12000);
      took[group] = first_at((group ? "all:" : "1:") + blue) - t0;
      CHECK(!group || !interrupted(s, "all:" + blue), "no question in the first pass");
      CHECK(count(s, "query ") >= 6, "the questions are asked too");
    }
    printf("  six questions, %s: first color after %u ms, one lamp %u ms\n",
           lit == 0 ? "group off" : lit == 1 ? "group partly on" : "group on", (unsigned) took[1], (unsigned) took[0]);
    CHECK(took[1] <= took[0] + 6 * 50, "the group is only its own frames later than one lamp");
  }
  // A question to one of its lamps while the group's command is on its way, as fastcon_query_state, as the bridge link asks,
  // to all lamps, as an SDK question and as a probe; and several groups at once.
  for (int how = 0; how < 5; how++)
    for (uint32_t after = 0; after <= 600; after += 20) {
      Rig r(false, 3, 3);
      auto &g = r.group({1, 3, 4}), &h = r.group({5, 6});
      r.boot(RED);
      if (how == 4) r.c.set_echo_watch(true);
      r.c.listen(20);
      r.c.query_state({21}, 0);  // the radio is busy listening for its answer when the change comes
      r.run(20);
      g.set(BLUE);
      if (how & 1) h.set(BLUE);
      std::string s = after ? r.run(after) : "";
      if (how == 0) r.c.query_state({3}, 0);
      if (how == 1) CHECK(r.c.query_and_listen({3}, 5), "asked");
      if (how == 2) r.c.query_state({}, 0);
      if (how == 3) r.c.alexa_query({3}, 5);
      if (how == 4) r.c.echo_probe({3}, 1, true, 5);
      s += r.run(9000);
      CHECK(count(s, "query ") + count(s, "other ") >= 1, "asked");
      const size_t last = s.find("all:" + blue, (how & 1) ? s.find("all:" + blue) + 1 : 0);
      const std::string pass = s.substr(0, last);
      CHECK(last != std::string::npos && count(pass, "query ") + count(pass, "other ") <= 2u, "only the question from before");
      CHECK(!interrupted(s, "all:" + blue), "after the lamp's command");
    }
  // Asked right before the change: the group's command still goes first, but not if the question is for other lamps.
  for (int how = 0; how < 5; how++)
    for (int id : {3, 21}) {
      if (how == 2 && id != 3) continue;  // to all lamps
      if (how == 0 && id == 3) continue;  // dropped: its answer would be the state from before the change
      Rig r(false, 3, 3);
      auto &g = r.group({1, 3, 4});
      r.boot(RED);
      if (how == 4) r.c.set_echo_watch(true);
      if (how == 0) r.c.query_state({id}, 15);
      if (how == 1) r.c.query_state({}, 15);
      if (how == 2) r.c.query_state({}, 0);
      if (how == 3) r.c.history_query(id, 0, 5);
      if (how == 4) r.c.echo_probe({id}, 1, true, 5);
      g.set(BLUE);
      const std::string s = r.run(5000);
      const size_t asked = std::min(s.find("query "), s.find("other "));
      CHECK(asked != std::string::npos, "asked");
      CHECK((asked > s.find("all:" + blue)) == (id == 3 || how == 1), "a question to a lamp of the group waits for its command");
    }
  // The delivery manager's question about a lamp that has its command, while a group's command is on its way.
  for (uint32_t gap = 0; gap <= 1500; gap += 20) {
    Rig r(false, 3, 3);
    r.c.set_delivery(true);
    auto &g = r.group({1, 3, 4}), &h = r.group({5, 6});
    r.boot(RED);
    r.c.lamp_set({7}, true, 255, 0, 0, 255, 0, 0);
    g.set(BLUE);
    std::string s = gap ? r.run(gap) : "";
    h.set(GREEN);
    s += r.run(4000);
    const size_t from = s.find("sel(5,6) "), to = s.find("all:ff0000ff0000 ");
    CHECK(!interrupted(s, "all:" + blue), "the first group's command first");
    CHECK(from < to && to != std::string::npos && s.substr(from, to - from).find("query ") == std::string::npos,
          "the second group is not interrupted either");
    CHECK(count(s, "query ") >= 2, "asked");
  }
}

// --- delivery ----------------------------------------------------------------------------------------------------
static void test_delivery() {
  const Bytes red = {0x7f, 0, 0xff, 0, 0, 0};
  {
    Rig r;
    r.c.set_delivery(true);
    auto &g = r.group({1, 3, 4});
    r.boot();
    g.set(RED);
    std::string s = r.run(400, true);
    CHECK(s.find("sel(1,3,4) all:80 all:ff00ff000000 ") == 0, "the first send is the group, direct");
    CHECK(r.c.delivery_pending() == 3, "one delivery per lamp");
    hear(r, reply(1, red, 1));
    hear(r, reply(4, red, 1));
    CHECK(r.c.delivery_pending() == 1, "two confirmed");
    s = r.run(20000);
    CHECK(count(s, "3:ff00ff000000") >= 2 && count(s, " 1:") + count(s, " 4:") + count(s, "all:") == 0,
          "only the missing lamp is sent to again");
    CHECK(count(s, "3:80") >= 1 && count(s, "3:80") <= 3, "a silent lamp gets the power command a few times only");
    const size_t first = count(s, "3:80");
    g.set(BLUE);
    s = r.run(400);
    CHECK(s.find("all:80") == std::string::npos, "the next command brings none");
    s += r.run(20000);
    CHECK(count(s, "3:80") + first <= 4, "nor do its resends start over");
  }
  { // it says it is off: then it does need the power command
    Rig r;
    r.c.set_delivery(true);
    auto &g = r.group({1, 3});
    r.boot();
    g.set(RED);
    r.run(20000);
    hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
    const std::string s = r.run(3000);
    CHECK(count(s, "3:80") >= 1, "power again after a reply that says off");
  }
  { // one lamp is remembered as needing relays: one relayed command for all, not one per lamp
    Rig r;
    r.c.set_delivery(true);
    r.c.add_delivery_no_readback(4);
    auto &g = r.group({1, 3, 4});
    r.boot();
    g.set(RED);
    const std::string s = r.run(400, true);
    CHECK(s.find("rsel(1,3,4) rall:80 rall:ff00ff000000 ") == 0, "the whole group relayed");
  }
  { // switched off elsewhere, unnoticed: the lamp's answer says so, and it gets the power command
    Rig r;
    r.c.set_delivery(true);
    auto &g = r.group({1, 3});
    r.boot(RED);
    g.set(BLUE);
    std::string s = r.run(400);
    CHECK(s.find(":80") == std::string::npos, "both were on: no power command");
    hear(r, reply(1, {0x7f, 0xff, 0, 0, 0, 0}, 1));
    hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
    s = r.run(3000);
    CHECK(count(s, "3:80 ") >= 1 && count(s, "1:") == 0, "power for the lamp that is off");
  }
  { // it says it is off, and is then commanded by its own light before the resend
    Rig r;
    r.c.set_delivery(true);
    auto &b = r.lamp(3);
    auto &g = r.group({1, 3});
    r.boot(RED);
    g.set(BLUE);
    r.run(400);
    hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
    b.set(GREEN);
    std::string s = r.run(300);
    CHECK(count(s, "3:80 ") == 1, "its own light brings the power command");
    b.set(RED);
    CHECK(count(r.run(300), "3:80 ") == 0, "once");
  }
  { // it says it is off, the delivery is cancelled, and the group is commanded again
    for (bool resent : {false, true}) {
      Rig r;
      r.c.set_delivery(true);
      auto &g = r.group({1, 3});
      r.boot(RED);
      g.set(BLUE);
      r.run(400);
      hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
      if (resent) CHECK(count(r.run(1500), "3:80 ") == 1, "the resend brings it");
      r.c.delivery_cancel({1, 3});
      g.set(GREEN);
      CHECK(count(r.run(400), "3:80 ") == (resent ? 0u : 1u), "the next command brings the power command if no resend did");
    }
  }
  // Switched on by the group, and it answers "off" right after: maybe from before the power command, so the delivery still
  // owes it one, also when that ends before its resend. A lamp that never answered gets none (it can flicker).
  for (bool answers : {true, false})
    for (bool own : {true, false}) {
      Rig r;
      r.c.set_delivery(true);
      auto &b = r.lamp(3);
      auto &g = r.group({1, 3});
      r.boot();
      g.set(RED);
      CHECK(count(r.run(400), "all:80 ") >= 1, "switched on");
      if (answers) hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
      if (!own) r.c.delivery_cancel({1, 3});
      (own ? b : static_cast<Entity &>(g)).set(GREEN);
      const std::string s = r.run(300);
      CHECK(count(s, "3:80 ") == (answers ? 1u : 0u) && count(s, "all:80") + count(s, "1:80") == 0,
            "power for a lamp that said off, none for a silent one");
      b.set(BLUE);
      CHECK(count(r.run(300), "3:80 ") == 0, "once");
    }
  { // it says off, a resend brings the power command, something else asks for one, and it says on: that one still goes out
    Rig r;
    r.c.set_delivery(true);
    auto &b = r.lamp(3);
    auto &g = r.group({1, 3});
    r.boot(BLUE);
    g.set(RED);
    r.run(400);
    hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
    CHECK(count(r.run(1500), "3:80 ") == 1, "the resend brings power");
    r.c.set_power_needed(3, true);
    hear(r, reply(3, {0x7f, 0, 0xff, 0, 0, 0}, 2));
    b.set(GREEN);
    CHECK(count(r.run(900), "3:80 ") == 1, "the on answer only takes back what the off answer asked for");
  }
  // It says off and then on: the next change brings no power command, unless something else asked for one.
  for (bool lit : {true, false})
    for (bool other : {true, false}) {
      Rig r;
      r.c.set_delivery(true);
      auto &b = r.lamp(3);
      auto &g = r.group({1, 3});
      r.boot(lit ? BLUE : off());
      g.set(RED);
      r.run(400);
      if (other) r.c.set_power_needed(3, true);
      hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
      hear(r, reply(3, {0x7f, 0, 0xff, 0, 0, 0}, 2));
      CHECK(r.c.delivery_pending() == 1, "confirmed on");
      b.set(GREEN);
      CHECK(count(r.run(300), "3:80 ") == (other ? 1u : 0u), "no power for a lamp that said on last");
    }
  { // on, but not yet in the new color, and then an "off" that can be from before the power command: on it is
    Rig r;
    r.c.set_delivery(true);
    auto &b = r.lamp(3);
    auto &g = r.group({1, 3});
    r.boot();
    g.set(RED);
    r.run(400);
    hear(r, reply(3, {0x7f, 0xff, 0, 0, 0, 0}, 2));
    hear(r, reply(3, {0, 0, 0xff, 0, 0, 0}, 1));
    CHECK(r.c.delivery_pending() == 2, "neither ends the delivery");
    b.set(GREEN);
    CHECK(count(r.run(300), "3:80 ") == 0, "an old off after an on brings no power command");
  }
  { // the same, while the other lamps get the power command as a group: that one was not for this lamp
    PartlyLit p(7, 2, 1, 1);
    p.r.c.set_delivery(true);
    p.g->set(BLUE);
    std::string s = p.r.run(400);
    CHECK(s.find("sel(3,4,5,6,7) all:80 ") == 0, "power for the other five");
    hear(p.r, reply(1, {0, 0, 0xff, 0, 0, 0}, 1));
    s = p.r.run(1500);
    CHECK(count(s, "1:80 ") >= 1, "a lamp that was left out of the power command and says it is off gets one");
  }
}

// One lamp's own light sends from the other bridge (send_from): it gets its command there, the rest theirs here.
struct FakeLink : LampLink {
  Taken answer{Taken::YES};
  std::vector<std::pair<Bytes, bool>> got;
  Taken send_lamp(uint8_t, const Bytes &data, bool power, uint32_t &id) override {
    if (answer == Taken::YES) { got.emplace_back(data, power); id = got.size(); }
    return answer;
  }
};
static void test_other_bridge() {
  FakeLink link;
  LampRouter router;
  Rig r;
  router.set_link(&link);
  r.c.set_lamp_router(&router);
  r.c.set_delivery(true);
  r.lamp(1);
  auto &b = r.lamp(3);
  b.out->set_send_from(SendFrom::OTHER);
  auto &g = r.group({1, 3, 4});
  SENDS(r.boot(), "", "nothing is sent at boot");
  CHECK(link.got.empty(), "nor over the link");
  g.set(RED);
  SENDS(r.run(100), "sel(1,4) all:80 all:ff00ff000000 ", "the other lamps as a group");
  CHECK(link.got.size() == 1 && link.got[0].first == Bytes({0xff, 0, 255, 0, 0, 0}) && link.got[0].second,
        "its own command with power over the link");
  CHECK(r.c.delivery_pending() == 2, "confirmed from here: only the lamps commanded from here");
  CHECK(b.shows(RED) && g.shows(RED), "the entities agree");
  router.result(3, 1, "accepted", g_now);
  router.result(3, 1, "sent", g_now);
  link.answer = LampLink::Taken::DOWN;
  g.set(off());
  SENDS(r.run(100), "sel(1,4) all:00 ", "link down: the group");
  g_now += LampRouter::GAP_MS;
  router.loop(g_now);
  CHECK(count(r.run(1500), "3:00 ") == 1, "and the lamp of the other bridge from here");
}

// An ESPHome effect on the group: one command per step, no flood of states on the lamps' entities, and it keeps running.
static void test_group_effect() {
  for (bool rev : {false, true}) {
    Rig r(rev);
    auto &a = r.lamp(1), &b = r.lamp(3);
    auto &g = r.group({1, 3});
    r.boot();
    g.set(RED);
    r.run();
    g.state.effect = 1;
    g.set(GREEN);
    SENDS(r.run(500), "sel(1,3) all:ff0000ff0000 ", "effect: the first step is one command");
    CHECK(a.shows(GREEN) && b.shows(GREEN), "effect: the lamps' entities show the first step");
    const int performs = a.state.performs + b.state.performs;
    g.set(BLUE);
    SENDS(r.run(500), "sel(1,3) all:ffff00000000 ", "effect: and so is the next");
    g.set(RED);
    SENDS(r.run(500), "sel(1,3) all:ff00ff000000 ", "effect: and the one after");
    CHECK(a.state.performs + b.state.performs == performs, "effect: later steps don't touch the lamps' entities");
    a.set(off());
    SENDS(r.run(500), "1:00 ", "effect: a lamp can be switched off alone");
    CHECK(g.state.effect == 1 && g.state.performs == 0, "effect: a lamp's change does not end it");
    g.set(GREEN);
    CHECK(r.run(500).find("all:ff0000ff0000 ") != std::string::npos, "effect: the next step sets all lamps");
    CHECK(a.state.current_values.on, "effect: the lamp's entity shows that it is on again");
    g.state.effect = 0;
    g.set(BLUE);
    SENDS(r.run(1500), "sel(1,3) all:ffff00000000 sel(1,3) all:ffff00000000 ", "the command that ends an effect goes out twice");
    CHECK(a.shows(BLUE) && b.shows(BLUE), "after the effect the lamps' entities follow again");
    a.set(off());
    r.run(500);
    b.set(off());
    r.run(500);
    CHECK(!g.state.current_values.on, "and the group follows the lamps");
  }
}

// The same with a lamp that the other bridge commands: its steps go over the link, and the end goes out twice there too.
static void test_group_effect_other_bridge() {
  FakeLink link;
  LampRouter router;
  Rig r;
  router.set_link(&link);
  r.c.set_lamp_router(&router);
  r.lamp(1);
  auto &b = r.lamp(3);
  b.out->set_send_from(SendFrom::OTHER);
  auto &g = r.group({1, 3, 4});
  r.boot();
  auto step = [&](const Values &v, int ms) {
    g.set(v);
    const std::string air = r.run(ms);
    router.loop(g_now);
    for (uint32_t id = 1; id <= link.got.size(); id++) router.result(3, id, "sent", g_now);
    return air;
  };
  const Bytes blue{0xff, 255, 0, 0, 0, 0};
  g.state.effect = 1;
  step(RED, 500);
  step(GREEN, 500);
  SENDS(step(BLUE, 500), "sel(1,4) all:ffff00000000 ", "effect: a step for the lamps of this bridge");
  CHECK(link.got.size() == 3 && link.got.back().first == blue, "effect: each step over the link as well");
  CHECK(b.shows(RED), "effect: the lamp's entity shows the first step");
  step(GREEN, 500);
  g.state.effect = 0;
  SENDS(step(BLUE, 1500), "sel(1,4) all:ffff00000000 sel(1,4) all:ffff00000000 ", "the end goes out twice here");
  CHECK(link.got.size() == 6 && link.got[4].first == blue && link.got[5].first == blue, "and twice over the link");
  CHECK(b.shows(BLUE), "then the lamp's entity follows again");
}

// The second time is only for the command that ended the effect: not over a newer one, and not with what a lamp reports.
static void test_group_effect_repeat() {
  struct Ended : Rig {
    Entity *g;
    explicit Ended(bool replies = false) {
      c.set_lamps("1\t0\t43169\tA\n3\t0\t43169\tB\n9\t0\t43169\tC");
      lamp(1, replies).out->set_state_reply_hold(0);
      lamp(3, replies).out->set_state_reply_hold(0);
      g = &group({1, 3});
      boot();
      if (replies) {  // the questions after a start are answered: from now on state_reply_hold counts
        run(4000);
        hear(*this, reply(1, {0, 0, 0, 0, 0, 0}, 8));
        hear(*this, reply(3, {0, 0, 0, 0, 0, 0}, 9));
        run(100);
      }
      g->state.effect = 1;
      g->set(RED);
      run(500);
      g->state.effect = 0;
      g->set(BLUE);
      run(300);
    }
  };
  const std::string blue = "all:ffff00000000 ";
  {
    Ended r;
    CHECK(count(r.run(1500), blue) == 1, "repeat: goes out");
  }
  {
    Ended r;
    r.c.lamp_set({3}, true, 255, 0, 255, 0, -1, -1);
    const std::string s = r.run(1500);
    CHECK(count(s, blue) == 0 && count(s, "3:") >= 1, "repeat: not over a newer lamp_set");
  }
  {
    Ended r;
    r.c.lamp_set({9}, true, 255, 0, 255, 0, -1, -1);
    CHECK(count(r.run(1500), blue) == 1, "repeat: another lamp's command does not matter");
  }
  {
    Ended r;
    r.c.light_given_elsewhere(3);
    CHECK(count(r.run(1500), blue) == 0, "repeat: not over a newer command by the other bridge");
  }
  {
    Ended r(true);
    r.run(200);
    hear(r, reply(3, {0x7f, 0, 255, 0, 0, 0}, 1));  // it missed the end and still shows red
    hear(r, reply(1, {0x7f, 0, 255, 0, 0, 0}, 2));
    r.run(50);
    CHECK(r.g->shows(RED), "repeat: the group follows what the lamps report");
    const std::string s = r.run(1500);
    CHECK(count(s, blue) == 1 && count(s, "all:ff00ff000000 ") == 0, "repeat: the end of the effect, not that");
    CHECK(r.g->shows(BLUE), "repeat: and the group shows it");
  }
  {
    Ended r;
    {
      FastconController::CommandScope all(&r.c, {0});  // the whole mesh
      r.c.queueCommand(0, r.c.lamp_frame(0, {0}));
    }
    CHECK(count(r.run(1500), blue) == 0, "repeat: not over a newer command for all lamps");
  }
  {  // a newer lamp_set in the same loop pass as the command that ends the effect
    Ended r;
    r.g->state.effect = 1;
    r.g->set(RED);
    r.run(500);
    r.g->state.effect = 0;
    r.g->set(BLUE);
    r.g->dirty = false;
    r.g->out->write_state(&r.g->state);
    r.c.lamp_set({3}, true, 255, 0, 255, 0, -1, -1);
    CHECK(count(r.run(1500), blue) <= 1, "repeat: not over a lamp_set right behind the command");
  }
#ifdef USE_LIGHT_SHOWS
  {
    Ended r;
    const char *why = nullptr;
    CHECK(r.c.show_begin({3}, &why), "a show begins");
    CHECK(count(r.run(1500), blue) == 0, "repeat: not into a show");
  }
#endif
}

// The same with lamp 3 sent by the other bridge.
static void test_group_effect_repeat_other_bridge() {
  struct Ended : Rig {
    FakeLink link;
    LampRouter router;
    Entity *lamp3, *g;
    Ended() {
      router.set_link(&link);
      c.set_lamp_router(&router);
      lamp(1);
      lamp3 = &lamp(3);
      lamp3->out->set_send_from(SendFrom::OTHER);
      g = &group({1, 3, 4});
      boot();
      g->state.effect = 1;
      g->set(RED);
      step(500);
      router.result(3, link.got.size(), "sent", g_now);
      g->state.effect = 0;
      g->set(BLUE);
      step(100);
    }
    std::string step(int ms) {
      const std::string s = run(ms);
      router.loop(g_now);
      return s;
    }
  };
  const std::string blue = "sel(1,4) all:ffff00000000 ";
  const Bytes blue_data{0xff, 255, 0, 0, 0, 0}, green_data{0xff, 0, 0, 255, 0, 0};
  {
    Ended r;
    r.router.result(3, r.link.got.size(), "sent", g_now);
    r.step(200);
    r.lamp3->state.effect = 1;  // an effect of its own: no change that counts on the light board
    r.lamp3->set(GREEN);
    r.step(1500);
    CHECK(r.link.got.back().first == green_data, "repeat: not over a newer effect of a lamp of the other bridge");
  }
  for (const char *what : {"down", "refused"}) {
    Ended r;
    if (std::string(what) == "down") {
      r.link.answer = LampLink::Taken::DOWN;
      r.router.link_down(g_now);
    } else {
      r.router.result(3, r.link.got.size(), "refused", g_now);
    }
    const std::string s = r.step(1500);
    CHECK(count(s, blue) == 1, "repeat: goes out although one lamp's command came back from the link");
  }
}

// Link down while an effect runs: every step goes out from here, and the log says so once.
static void test_group_effect_link_down() {
  FakeLink link;
  LampRouter router;
  Rig r;
  router.set_link(&link);
  r.c.set_lamp_router(&router);
  r.lamp(3).out->set_send_from(SendFrom::OTHER);
  auto &g = r.group({3, 4});
  r.boot();
  auto logged = [] {
    int n = 0;
    for (const auto &l : g_log()) n += l.find("so this bridge sends") != std::string::npos;
    return n;
  };
  link.answer = LampLink::Taken::DOWN;
  g.state.effect = 1;
  for (int i = 0; i < 20; i++) {
    g.set(i % 2 ? RED : BLUE);
    r.run(250);
    router.loop(g_now);
  }
  CHECK(logged() == 1, "one line, not one per step");
  link.answer = LampLink::Taken::YES;
  g.set(GREEN);
  r.run(250);
  router.result(3, link.got.size(), "sent", g_now);
  link.answer = LampLink::Taken::DOWN;
  g.set(RED);
  r.run(250);
  router.loop(g_now);
  CHECK(logged() == 2, "and again the next time the link goes down");
}

int main() {
  test_other_bridge();
  test_one_command();
  test_same_bytes();
  test_transition();
  test_agree();
  test_boot();
  test_order();
  test_fallback();
  test_selects();
  test_cancel();
  test_stored_group();
  test_partly_lit();
  test_skipped_change();
  test_changed_by_automation();
  test_own_change_first();
  test_effect();
  test_group_effect();
  test_group_effect_other_bridge();
  test_group_effect_repeat();
  test_group_effect_repeat_other_bridge();
  test_group_effect_link_down();
  test_random_agreement();
  test_questions();
  test_delivery();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
