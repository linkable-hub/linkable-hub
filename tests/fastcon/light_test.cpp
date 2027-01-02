// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of FastconLight: what a single light puts on the air for on/off/color changes.
// Lamps only switch OFF->ON on the 1-byte power command (0x80); a 6-byte color command alone
// leaves an off lamp off (scross01/esphome-fastcon docs/BROADCAST_PROTOCOL.md).
#include <cassert>
#include <cstdio>
#include <string>
#include <vector>
#include "fastcon_controller.h"
#include "fastcon_light.h"
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;

static std::vector<std::vector<uint8_t>> sent;
static std::vector<uint8_t> cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

struct Ctl : FastconController { Ctl() { set_mesh_key({0x11, 0x22, 0x33, 0x44}); } };  // without a key nothing is sent
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

// Undo prepare_payload() and the body encryption; return the light data each packet carries,
// as hex, one entry per transmission ("80", "00", "ff0000ff0000"...).
static std::vector<uint8_t> rf_to_body(const std::vector<uint8_t> &rf) {
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  return std::vector<uint8_t>(plain.begin() + 6, plain.end() - 2);
}
static std::string light_data(const std::vector<uint8_t> &rf, const std::array<uint8_t, 4> &key, uint8_t id) {
  auto body = rf_to_body(rf);
  std::vector<uint8_t> p;
  for (size_t i = 4; i < body.size(); i++) p.push_back(body[i] ^ key[(i - 4) & 3]);
  const size_t len = (p[0] >> 4) - 1;
  if ((p[0] & 0x0f) != 2 || p[1] != id) return "bad";
  std::string s; char b[3];
  for (size_t i = 0; i < len; i++) { snprintf(b, sizeof b, "%02x", p[2 + i]); s += b; }
  return s;
}

struct Rig {
  Ctl c;
  FastconLight light{7};
  light::LightState state;
  explicit Rig(uint8_t kind = 0) {
    c.set_repeats(1);
    light.set_controller(&c);
    light.set_kind(kind);
    sent.clear();
  }
  // Apply a state, let the controller send everything, return the light data sent.
  std::string set(bool on, light::ColorMode mode = light::ColorMode::RGB) {
    state.current_values.on = on;
    state.current_values.mode = mode;
    sent.clear();
    light.write_state(&state);
    for (int i = 0; i < 2000; i++) { g_now++; c.loop(); }
    std::string out;
    for (auto &rf : sent) out += light_data(rf, c.get_mesh_key(), 7) + " ";
    return out;
  }
};

int main() {
  setvbuf(stdout, nullptr, _IONBF, 0);
  {  // restored OFF at boot: nothing sent; turning on sends power, then color
    Rig r;
    CHECK(r.set(false) == "", "boot write must send nothing");
    std::string on = r.set(true);
    printf("off->on:   %s\n", on.c_str());
    CHECK(on == "80 ffffffff0000 ", "OFF->ON is the 1-byte power command, then the color, once each");
    std::string change = r.set(true);
    printf("on change: %s\n", change.c_str());
    CHECK(change.find("80 ") != 0 && change != "", "a change while on must not resend power");
    std::string off = r.set(false);
    printf("off:       %s\n", off.c_str());
    CHECK(off == "00 ", "off is the single 0x00 byte");
    std::string again = r.set(true);
    printf("on again:  %s\n", again.c_str());
    CHECK(again.rfind("80 ", 0) == 0, "every OFF->ON sends power");
  }
  {  // restored ON at boot: a color change is not a transition
    Rig r;
    CHECK(r.set(true) == "", "boot write must send nothing");
    std::string change = r.set(true);
    printf("boot on:   %s\n", change.c_str());
    CHECK(change.rfind("80 ", 0) != 0, "restored-on lamp: no power command on a color change");
  }
  {  // HA's default 1 s transition calls write_state every loop while the radio is busy: a newer
     // write must not drop the pending power command (it is queued as required)
    Rig r;
    r.set(false);
    r.c.queueCommand(8, r.c.lamp_frame(8, {0x00})); g_now++; r.c.loop();  // radio busy with light 8
    sent.clear();
    r.state.current_values.on = true;
    r.light.write_state(&r.state); g_now++; r.c.loop();  // 80 + color queued, not yet sent
    r.light.write_state(&r.state);                       // next transition step replaces the color
    for (int i = 0; i < 2000; i++) { g_now++; r.c.loop(); }
    std::string out;
    for (auto &rf : sent) { std::string d = light_data(rf, r.c.get_mesh_key(), 7); if (d != "bad") out += d + " "; }
    printf("fade on:   %s\n", out.c_str());
    CHECK(out.rfind("80 ", 0) == 0, "power command survives a newer write before it was sent");
  }
  {  // white mode lamps get the power command too
    Rig r;
    r.set(false);
    std::string on = r.set(true, light::ColorMode::WHITE);
    printf("white on:  %s\n", on.c_str());
    CHECK(on.rfind("80 ", 0) == 0, "white OFF->ON sends power");
  }
  {  // dimmable lamps already take a single 0x80|brightness byte: no extra packet
    Rig r(2);
    r.set(false);
    std::string on = r.set(true, light::ColorMode::BRIGHTNESS);
    printf("dimmable:  %s\n", on.c_str());
    CHECK(on == "ff ", "dimmable OFF->ON is one 0x80|brightness byte");
  }
  {  // Review L6: a YAML light entity's ID counts as known from setup, so its lamp (on the base key) is protected.
    esphome::g_flash().clear();
    Ctl c;
    c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
    FastconLight entity{40};
    entity.set_controller(&c);
    FastconLight late;  // ID set after the controller
    late.set_controller(&c);
    late.set_light_id(41);
    c.setup();
    c.set_key(2, "a1b2c3d4", true);
    c.pair_device(40, 60, "deadbeef0002", false);
    CHECK(!c.is_pairing(), "pair_device on a YAML light entity's ID (base key 1, active 2): refused");
    c.pair_device(41, 60, "deadbeef0002", false);
    CHECK(!c.is_pairing(), "also when the entity's ID was set after the controller");
    c.pair_device(42, 60, "deadbeef0002", false);
    CHECK(c.is_pairing(), "an ID with no entity: allowed");
    c.clear_pairing();
    c.forget_key(1);
    CHECK(c.light_kvno(40) == 1, "base key kept while entity lights 40, 41 have no other key number");
    c.set_light_kvno({40, 41}, 2);
    c.forget_key(1);
    CHECK(c.light_kvno(40) == 2 && c.light_kvno(7) == 2, "forgotten once they have a number");
  }
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
