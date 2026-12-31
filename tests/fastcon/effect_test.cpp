// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of lamp effects chosen in the light's effect list (FastconLight::start_lamp_effect and what follows).
#include <array>
#include <cstdio>
#include <functional>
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
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;
using light::ColorMode;

static std::vector<Bytes> sent;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
static void check_eq(const std::string &got, const std::string &want, const char *msg) {
  if (got != want) { printf("FAIL: %s\n  got  '%s'\n  want '%s'\n", msg, got.c_str(), want.c_str()); failures++; }
}
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)
static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};

// Payload of an old-protocol frame as hex, without the padding.
static std::string payload(const Bytes &rf) {
  Bytes tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  Bytes body(tmp.begin() + 15 + 6, tmp.end() - 2), p;
  for (size_t i = 4; i < body.size(); i++) p.push_back(body[i] ^ KEY[(i - 4) & 3]);
  std::string s; char b[3];
  for (size_t i = 0; i < (size_t) (p[0] >> 4) + 1 && i < p.size(); i++) { snprintf(b, sizeof b, "%02x", p[i]); s += b; }
  return s;
}
struct Rig {
  FastconController c;
  FastconLight light{7};
  light::LightState state;
  std::vector<LampReport> reports;
  explicit Rig(bool on, bool effect_restored = false) {
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    light.set_controller(&c);
    light.set_state_from_replies(true);
    light.setup_state(&state);
    light.setup();
    state.values_changed = [this]() {
      if (state.effect == 0) light.stop_lamp_effect();  // ESPHome: the ended effect's stop()
      light.update_state(&state);
    };
    state.current_values.on = on;
    state.current_values.mode = ColorMode::RGB;
    state.current_values.red = 1.0f; state.current_values.green = 0; state.current_values.blue = 0;
    if (effect_restored) {  // ESPHome starts the saved effect before the first write
      c.add_on_lamp_report_callback([this](const LampReport &r) { reports.push_back(r); });
      state.effect = 1;
      light.start_lamp_effect("full_color", 60);
    }
    light.write_state(&state);  // boot: sends nothing
    g_now += 10000;
  }
  void run() { for (int i = 0; i < 3000; i++) { g_now++; c.loop(); } }
  std::string aired() { std::string s; for (auto &f : sent) s += (s.empty() ? "" : " ") + payload(f); sent.clear(); return s; }
  // As ESPHome does when an effect is chosen: start(), the light on, then write_state on the next loop.
  void choose(const char *preset, uint8_t speed = 60) {
    state.effect = 1;
    light.start_lamp_effect(preset, speed);
    state.current_values.on = true;
    light.update_state(&state);
    light.write_state(&state);
  }
  void color(float r, float g, float b) {
    state.make_call().set_state(true).set_rgb(r, g, b).perform();
    light.write_state(&state);
    if (state.effect == 0) light.write_state(&state);  // the write that publish_light scheduled
  }
};
static const char *RAINBOW = "88073c420301050406";

static void test_start() {
  Rig r(false);
  r.choose("full_color");
  r.run();
  check_eq(r.aired(), RAINBOW, "from off: only the effect, no color and no power command");
  r.light.write_state(&r.state);
  r.run();
  check_eq(r.aired(), "", "a write without a change sends nothing");
  CHECK(r.state.effect == 1, "the effect stays chosen");
  r.choose("rgb_jump", 101);
  r.run();
  check_eq(r.aired(), "580765" "c20401", "another effect replaces it");
}
static void test_color_ends_it() {
  Rig r(true);
  r.choose("full_color");
  r.run();
  r.aired();
  r.color(0, 1, 0);
  r.run();
  CHECK(r.state.effect == 0, "a new color ends the effect in Home Assistant");
  check_eq(r.aired(), "7207ff0000ff0000", "and the color goes to the lamp, once");
}
static void test_none_and_off() {
  Rig r(true);
  r.choose("full_color");
  r.run();
  r.aired();
  r.state.make_call().set_effect(0).perform();
  r.light.write_state(&r.state);
  r.run();
  check_eq(r.aired(), "7207ff00ff000000", "None: back to the light's color");
  r.choose("full_color");
  r.run();
  r.aired();
  r.state.make_call().set_state(false).perform();
  r.light.write_state(&r.state);
  r.run();
  check_eq(r.aired().substr(0, 6), "220700", "off: off command, no effect");
  r.state.make_call().set_state(true).perform();
  r.light.write_state(&r.state);
  r.run();
  check_eq(r.aired(), "220780 7207ff00ff000000", "on again: power and the color, which ends the lamp's effect");
}
static void test_quick_changes() {
  Rig r(true);
  r.color(0, 0, 1);
  r.choose("full_color");
  r.run();
  check_eq(r.aired(), RAINBOW, "a color still waiting does not follow the effect");
  r.choose("rgb_jump");
  r.color(0, 1, 0);
  r.run();
  check_eq(r.aired(), "7207ff0000ff0000", "an effect still waiting does not follow the color");
}
static void test_replies() {
  Rig r(true);
  r.choose("full_color");
  r.run();
  g_now += 10000;
  const int before = r.state.performs;
  r.light.on_reply(7, 0, {0x7f, 0xff, 0, 0, 0, 0}, true);
  CHECK(r.state.performs == before && r.state.effect == 1, "a color reported during the effect changes nothing");
  r.light.on_reply(7, 0, {0x00, 0xff, 0, 0, 0, 0}, true);
  CHECK(!r.state.current_values.is_on() && r.state.effect == 0, "a lamp that reports off is off");
  r.run();
  r.aired();
}
static void test_restored() {
  Rig r(true, true);
  r.run();
  check_eq(r.aired(), "", "an effect restored at boot is not sent again");
  CHECK(r.state.effect == 1, "and stays chosen");
  r.reports.clear();
  r.c.lamp_report({7});
  r.run();
  CHECK(!r.reports.empty() && r.reports.back().expected_on.empty(), "no color is expected of a lamp that runs an effect");
  r.color(0, 1, 0);
  r.run();
  CHECK(r.state.effect == 0, "a color after the restart ends the restored effect");
  check_eq(r.aired(), "7207ff0000ff0000", "and is sent, not the effect");
}
static void test_group_order() {
  Rig r(true);
  r.c.light_board().watch(7);
  const uint32_t group_change = r.c.light_board().next_order();
  CHECK(!r.c.light_board().newer_than(7, group_change), "nothing newer than the group's change yet");
  r.choose("full_color");
  CHECK(r.c.light_board().newer_than(7, group_change), "an effect chosen after a group light's change is the newer one");
}
static void test_unknown() {
  Rig r(true);
  CHECK(!r.c.light_effect(7, "nope", 60) && !r.c.light_effect(7, "full_color", 0) && !r.c.light_effect(7, "full_color", 102),
        "unknown presets and speeds are refused");
  r.run();
  check_eq(r.aired(), "", "and send nothing");
}

int main() {
  test_start();
  test_color_ends_it();
  test_none_and_off();
  test_quick_changes();
  test_replies();
  test_restored();
  test_group_order();
  test_unknown();
  printf(failures ? "%d effect checks failed\n" : "effect checks passed\n", failures);
  return failures != 0;
}
