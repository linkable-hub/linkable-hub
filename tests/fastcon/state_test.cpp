// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 MajorMaxdom
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of state_from_replies: the kind-0 status reply decoder (fastcon_state.h) and FastconLight publishing
// a lamp's reported state without sending anything, with the hold after its own commands.
#include <array>
#include <cmath>
#include <functional>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_light.h"
#undef private
#undef protected
#include "fastcon_color_helpers.h"
#include "fastcon_state.h"
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;

static std::vector<Bytes> sent;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)
static bool near(float a, float b) { return std::fabs(a - b) < 1e-4f; }

// ---------------------------------------------------------------------------------------------- decoder
static void test_decode() {
  struct Case { const char *what; Bytes data; bool on; uint8_t bri7, red, green, blue; };
  // Bench captures (one RGBW lamp, type 43169): byte 0 = brightness 0..127, bytes 1..3 = blue, red, green.
  const Case cases[] = {
      {"HA brightness 200", {0x64, 0x00, 0xff, 0x00, 0x00, 0x00}, true, 0x64, 0xff, 0x00, 0x00},
      {"HA brightness 50", {0x19, 0x00, 0xff, 0x00, 0x00, 0x00}, true, 0x19, 0xff, 0x00, 0x00},
      {"HA brightness 255", {0x7f, 0x00, 0xff, 0x00, 0x00, 0x00}, true, 0x7f, 0xff, 0x00, 0x00},
      {"HA brightness 1", {0x01, 0x00, 0xff, 0x00, 0x00, 0x00}, true, 0x01, 0xff, 0x00, 0x00},
      {"red", {0x7f, 0x00, 0xff, 0x00, 0x00, 0x00}, true, 0x7f, 0xff, 0x00, 0x00},
      {"green", {0x7f, 0x00, 0x00, 0xff, 0x00, 0x00}, true, 0x7f, 0x00, 0xff, 0x00},
      {"blue", {0x7f, 0xff, 0x00, 0x00, 0x00, 0x00}, true, 0x7f, 0x00, 0x00, 0xff},
      {"red 255 + green 128", {0x7f, 0x00, 0xff, 0x80, 0x00, 0x00}, true, 0x7f, 0xff, 0x80, 0x00},
      {"off keeps the color bytes", {0x00, 0x00, 0xff, 0x80, 0x00, 0x00}, false, 0x00, 0xff, 0x80, 0x00},
  };
  for (const auto &c : cases) {
    const auto s = fastcon_decode_state(c.data.data(), c.data.size());
    const bool ok = s.valid && s.on == c.on && s.bri7 == c.bri7 && s.red == c.red && s.green == c.green &&
                    s.blue == c.blue;
    printf("decode %-26s %s\n", c.what, ok ? "ok" : "WRONG");
    CHECK(ok, c.what);
  }
  // Lamps with both whites (type 43050), measured by Zoft123: byte 4 = warm white, byte 5 = cold white, the real mix.
  struct White { const char *what; Bytes data; uint8_t bri7, warm, cold; };
  for (const auto &w : {White{"warm", {0x7f, 0, 0, 0, 0xff, 0}, 127, 0xff, 0}, White{"cold", {0x7f, 0, 0, 0, 0, 0xff}, 127, 0, 0xff},
                        White{"mix", {0x7f, 0, 0, 0, 0x40, 0xbf}, 127, 0x40, 0xbf},
                        White{"warm at 40", {0x28, 0, 0, 0, 0xff, 0}, 40, 0xff, 0}}) {
    const auto s = fastcon_decode_state(w.data.data(), w.data.size());
    CHECK(s.valid && s.on && s.bri7 == w.bri7 && !s.has_color && s.says_white && s.warm == w.warm && s.cold == w.cold, w.what);
  }
  // HA brightness -> the byte the bridge sends -> the byte the lamp reports.
  CHECK(fastcon_bri7(200 / 255.0f) == 0x64 && fastcon_bri7(50 / 255.0f) == 0x19 && fastcon_bri7(1.0f) == 0x7f &&
            fastcon_bri7(1 / 255.0f) == 0x01,
        "brightness scale matches the bench (200->64, 50->19, 255->7f, 1->01)");
  CHECK(near(fastcon_brightness_of(0x64), 100 / 127.0f) && near(fastcon_brightness_of(0x7f), 1.0f),
        "reported byte -> brightness/127");
  // Not decoded: wrong length, top bit set, nothing.
  const Bytes five = {0x7f, 0, 0xff, 0, 0}, seven = {0x7f, 0, 0xff, 0, 0, 0, 0}, top = {0x80, 0, 0xff, 0, 0, 0};
  CHECK(!fastcon_decode_state(five.data(), five.size()).valid, "5 bytes: not decoded");
  CHECK(!fastcon_decode_state(seven.data(), seven.size()).valid, "7 bytes: not decoded");
  CHECK(!fastcon_decode_state(top.data(), top.size()).valid, "byte 0 above 127: not decoded");
  CHECK(!fastcon_decode_state(nullptr, 6).valid, "no data: not decoded");
  // Color: largest channel -> 1.0, color_brightness = largest / 255; encoding it again gives the same bytes.
  const Bytes rg = {0x7f, 0x00, 0xff, 0x80, 0x00, 0x00}, dim = {0x7f, 0x10, 0x80, 0x00, 0x00, 0x00};
  for (const Bytes *d : {&rg, &dim}) {
    const auto s = fastcon_decode_state(d->data(), d->size());
    const auto rgb = fastcon_rgb_of(s);
    const float mx = std::max(rgb.red, std::max(rgb.green, rgb.blue));
    CHECK(near(mx, 1.0f), "largest channel is 1.0");
    light::LightColorValues v;
    v.mode = light::ColorMode::RGB;
    v.brightness = fastcon_brightness_of(s.bri7);
    v.red = rgb.red; v.green = rgb.green; v.blue = rgb.blue; v.color_brightness = rgb.color_brightness;
    const Bytes back = fastcon_light_data(v, false);
    CHECK(back.size() == 6 && (back[0] & 0x7f) == (*d)[0] && back[1] == (*d)[1] && back[2] == (*d)[2] &&
              back[3] == (*d)[3],
          "decoded state encodes back to the reported bytes");
  }
  CHECK(near(fastcon_rgb_of(fastcon_decode_state(rg.data(), rg.size())).green, 128 / 255.0f),
        "red 255 + green 128 -> green ratio 128/255");
  const Bytes black = {0x7f, 0, 0, 0, 0, 0};
  CHECK(!fastcon_decode_state(black.data(), black.size()).has_color, "all-zero color bytes: no color");
}

// ---------------------------------------------------------------------------------------------- entity
static std::string light_data(const Bytes &rf, const std::array<uint8_t, 4> &key, uint8_t id) {
  Bytes tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  Bytes body(tmp.begin() + 15 + 6, tmp.end() - 2), p;
  for (size_t i = 4; i < body.size(); i++) p.push_back(body[i] ^ key[(i - 4) & 3]);
  if ((p[0] & 0x0f) != 2 || p[1] != id) return "bad";
  std::string s; char b[3];
  for (size_t i = 0; i < (size_t) (p[0] >> 4) - 1; i++) { snprintf(b, sizeof b, "%02x", p[2 + i]); s += b; }
  return s;
}

static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};

struct Rig {
  FastconController c;
  FastconLight light{7};
  light::LightState state;
  explicit Rig(bool option = true, bool boot_on = true, uint32_t hold = 3000) {
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    light.set_controller(&c);
    light.set_kind(0);
    light.set_state_from_replies(option);
    light.set_state_reply_hold(hold);
    light.setup_state(&state);
    light.setup();
    state.current_values.on = boot_on;
    state.current_values.mode = light::ColorMode::RGB_WHITE;
    light.write_state(&state);  // boot restore: sends nothing
    sent.clear();
    g_now += 10000;  // well past any hold
  }
  // What ESPHome does on its next loop after a publish (or a user change): write_state, then the radio runs.
  std::string write_and_run() {
    sent.clear();
    light.write_state(&state);
    return run();
  }
  std::string run() {
    for (int i = 0; i < 2000; i++) { g_now++; c.loop(); }
    std::string out;
    for (auto &rf : sent) out += light_data(rf, c.get_mesh_key(), 7) + " ";
    return out;
  }
  void reply(const Bytes &data, bool strong = true, uint16_t addr = 7, uint8_t kind = 0) {
    light.on_reply(addr, kind, data, strong);
  }
};

static const Bytes RED_200 = {0x64, 0x00, 0xff, 0x00, 0x00, 0x00};

static void test_publish() {
  Rig r(true, false);
  r.reply(RED_200);
  const auto &v = r.state.current_values;
  printf("published: on=%d bri=%.4f rgb=%.3f/%.3f/%.3f cb=%.3f performs=%d\n", v.on, v.brightness, v.red, v.green,
         v.blue, v.color_brightness, r.state.performs);
  CHECK(r.state.performs == 1, "a reply publishes once");
  CHECK(v.on && near(v.brightness, 100 / 127.0f), "on, brightness 0x64/127");
  CHECK(near(v.red, 1) && near(v.green, 0) && near(v.blue, 0) && near(v.color_brightness, 1), "red");
  CHECK(r.state.last_transition && *r.state.last_transition == 0, "published without a transition");
  CHECK(r.c.is_queue_empty(), "publishing queues nothing");
  std::string out = r.write_and_run();
  printf("echo write: '%s'\n", out.c_str());
  CHECK(out.empty() && r.c.is_queue_empty(), "ESPHome's write of the published values sends nothing");

  // The echo is one-shot: an identical write right after it (Home Assistant resending the state) goes out.
  {
    Rig e(true, false);
    e.reply(RED_200);
    sent.clear();
    e.light.write_state(&e.state);  // ESPHome's echo: skipped
    CHECK(e.c.is_queue_empty(), "echo skipped");
    e.light.write_state(&e.state);  // same values, same millisecond: a real command
    CHECK(!e.c.is_queue_empty(), "an identical write right after the echo is sent");
  }

  // A dim color (largest byte 0x80): color_brightness carries it, so the entity encodes back to 0x80.
  {
    Rig d(true, false);
    d.reply({0x7f, 0x10, 0x80, 0x00, 0x00, 0x00});
    CHECK(near(d.state.current_values.color_brightness, 128 / 255.0f) && near(d.state.current_values.red, 1.0f) &&
              near(d.state.current_values.blue, 16 / 128.0f),
          "dim color: ratios plus color_brightness = 128/255");
  }

  // Off reply with a new color while the entity is already off: nothing to publish.
  {
    Rig f(true, false);
    f.reply({0x00, 0x00, 0x00, 0xff, 0x00, 0x00});
    CHECK(f.state.performs == 0, "off reply, entity off, new color bytes: no publish");
  }
  // The same dim reply twice publishes once.
  {
    Rig d(true, false);
    d.reply({0x40, 0x10, 0x80, 0x00, 0x00, 0x00});
    d.write_and_run();
    g_now += 10000;
    d.reply({0x40, 0x10, 0x80, 0x00, 0x00, 0x00});
    CHECK(d.state.performs == 1, "same dim reply twice: one publish");
  }
  // A write with the published values more than 1 s after the publish is a real command.
  {
    Rig l(true, false);
    l.reply(RED_200);
    g_now += 1001;
    sent.clear();
    l.light.write_state(&l.state);
    CHECK(!l.c.is_queue_empty(), "write > 1 s after the publish is sent");
  }
  // A publish ESPHome rejects (values unchanged) arms no echo: the next identical write is sent.
  {
    Rig x(true, false);
    x.state.reject_calls = true;
    x.reply(RED_200);
    CHECK(x.state.performs == 1 && !x.light.reply_echo_pending_, "rejected publish: no echo armed");
  }
  // White mode without the interlock (not a mode such an entity has): the color is left alone, brightness follows.
  {
    Rig wm(true, true);
    wm.state.current_values.mode = light::ColorMode::WHITE;
    wm.state.current_values.red = wm.state.current_values.green = wm.state.current_values.blue = 1.0f;
    wm.reply(RED_200);
    CHECK(wm.state.current_values.mode == light::ColorMode::WHITE && near(wm.state.current_values.green, 1.0f) &&
              near(wm.state.current_values.brightness, 100 / 127.0f),
          "white mode without interlock: no color update, brightness published");
  }

  // The same report again: nothing to publish.
  g_now += 10000;
  r.reply(RED_200);
  CHECK(r.state.performs == 1, "a reply matching the entity publishes nothing");

  // A later identical write from Home Assistant is a real command again (the echo is one-shot).
  out = r.write_and_run();
  printf("resend:     '%s'\n", out.c_str());
  CHECK(!out.empty(), "an explicit write after the echo is sent");

  // Green 128 added on the lamp (e.g. by the phone app): color updates, brightness stays.
  g_now += 10000;
  r.reply({0x64, 0x00, 0xff, 0x80, 0x00, 0x00});
  CHECK(r.state.performs == 2 && near(r.state.current_values.green, 128 / 255.0f) &&
            near(r.state.current_values.brightness, 100 / 127.0f),
        "color change published");
  CHECK(r.write_and_run().empty(), "and not sent back");

  // Black color bytes while on: brightness only, the color is left alone.
  g_now += 10000;
  r.reply({0x7f, 0x00, 0x00, 0x00, 0x00, 0x00});
  CHECK(r.state.performs == 3 && near(r.state.current_values.brightness, 1.0f) &&
            near(r.state.current_values.red, 1.0f) && near(r.state.current_values.green, 128 / 255.0f),
        "all-zero color: brightness published, color kept");
  r.write_and_run();
}

// The lamp was switched off elsewhere: the reply makes the entity off, so the next turn-on sends power (0x80).
static void test_off_then_on() {
  Rig r(true, true);
  r.reply({0x00, 0x00, 0xff, 0x00, 0x00, 0x00});
  CHECK(!r.state.current_values.on, "off published");
  CHECK(r.write_and_run().empty(), "off echo sends nothing");
  r.state.current_values.on = true;
  std::string out = r.write_and_run();
  printf("on after reported off: %s\n", out.c_str());
  CHECK(out.rfind("80 ", 0) == 0, "turn-on after a reported off sends the power command");
}

// The entity is on, but its power command may be lost (cancelled for another bridge, or dropped from a full queue):
// the next change brings it, once.
static void test_power_needed() {
  for (int k = 0; k < 2; k++) {
    Rig r(true, true);
    if (k == 0) {
      r.c.cancel_lights({7});
    } else {
      r.state.current_values.on = false;
      r.write_and_run();
      r.c.queue_.set_max_size(1);
      r.state.current_values.on = true;
      r.light.write_state(&r.state);  // power and color
      g_now++; r.c.queue_.next_tick();
      r.c.queueCommand(7, r.c.lamp_frame(7, {0x40}), false, 99);  // another sender's, so nothing protects them
      CHECK(r.c.queue_.size() == 1, "the bound took both");
      r.c.queue_.set_max_size(100);
      r.run();
    }
    r.state.current_values.brightness = 0.5f;
    std::string out = r.write_and_run();
    CHECK(out.rfind("80 ", 0) == 0, k == 0 ? "after a cancel: power first" : "after a drop: power first");
    r.state.current_values.brightness = 0.6f;
    out = r.write_and_run();
    CHECK(!out.empty() && out.rfind("80 ", 0) != 0, "only once");
  }
}

// A user change between the publish and ESPHome's write is sent.
static void test_user_change_wins() {
  Rig r(true, false);
  r.reply(RED_200);
  r.state.current_values.brightness = 0.5f;  // Home Assistant changed it before the write
  std::string out = r.write_and_run();
  printf("user change after publish: %s\n", out.c_str());
  CHECK(!out.empty(), "values that differ from the published ones are sent");
  CHECK(out.rfind("80 ", 0) != 0, "the lamp reported on: no power command before the change");
}

static void test_hold() {
  Rig r(true, true);
  r.state.current_values.brightness = 0.5f;
  sent.clear();
  r.light.write_state(&r.state);  // command queued
  r.run();
  const uint32_t air = r.c.queue_.light_air_at_[7];
  CHECK(r.c.queue_.light_aired_[7], "the command's on-air time is recorded");
  g_now = air + 2999;
  r.reply(RED_200);
  CHECK(r.state.performs == 0, "a reply inside the hold after our command went on air is ignored");
  g_now = air + 3000;
  r.reply(RED_200);
  CHECK(r.state.performs == 1, "a reply after the hold is published");
  r.write_and_run();

  // Configurable hold.
  Rig q(true, true);
  q.light.set_state_reply_hold(500);
  q.state.current_values.brightness = 0.5f;
  q.light.write_state(&q.state);
  q.run();
  const uint32_t qa = q.c.queue_.light_air_at_[7];
  g_now = qa + 499;
  q.reply(RED_200);
  CHECK(q.state.performs == 0, "custom hold: inside");
  g_now = qa + 500;
  q.reply(RED_200);
  CHECK(q.state.performs == 1, "custom hold: after");

  // Still queued (radio busy elsewhere): held however long it waits; the hold runs from when it goes on air.
  Rig w(true, true);
  w.c.queueCommand(8, w.c.lamp_frame(8, {0x00}));  // light 8 first
  g_now++; w.c.loop();
  w.state.current_values.brightness = 0.5f;
  w.light.write_state(&w.state);
  g_now += 10000;  // no loop: the command for 7 has not gone on air
  w.reply(RED_200);
  CHECK(w.state.performs == 0, "a reply while our command is still queued is ignored");
  w.run();
  g_now = w.c.queue_.light_air_at_[7] + 2999;
  w.reply(RED_200);
  CHECK(w.state.performs == 0, "hold counts from the last copy on air");

  // The controller's own lamp action (lamp_set) on this light starts the hold too.
  Rig s(true, true);
  s.c.lamp_set({7}, true, 128, 0, 0, 255, -1, -1);
  g_now += 1000;
  s.reply(RED_200);
  CHECK(s.state.performs == 0, "lamp_set on this light starts the hold");
  Rig o(true, true);
  o.c.lamp_set({8}, true, 128, 0, 0, 255, -1, -1);
  o.run();
  g_now += 1000;
  o.reply(RED_200);
  CHECK(o.state.performs == 1, "lamp_set on another light does not");
}

// Review repro: a status reply still on air (lamps repeat ~2 s) after lamp_raw switched the lamp off must not
// publish "on" nor mark the lamp on, or the next turn-on would skip the power command.
static void test_stale_after_lamp_raw() {
  Rig r(true, false);
  r.c.lamp_raw({7}, "00", false);
  r.run();
  g_now = r.c.queue_.light_air_at_[7] + 1000;
  r.reply(RED_200);
  CHECK(r.state.performs == 0 && !r.light.was_on_, "stale on-reply after lamp_raw off: ignored");
  r.state.current_values.on = true;
  std::string out = r.write_and_run();
  printf("on after lamp_raw off + stale reply: %s\n", out.c_str());
  CHECK(out.rfind("80 ", 0) == 0, "turn-on still sends the power command");
}

// A lamp that is on and reports no color shows white.
// A light that was never on since the start has no color mode yet (ESPHome keeps UNKNOWN while it is off).
static void test_first_reply() {
  using light::ColorMode;
  for (bool white : {false, true}) {
    Rig r(true, false);
    r.light.set_color_interlock(true);
    auto &v = r.state.current_values;
    v.mode = ColorMode::UNKNOWN;
    r.reply({0x00, 0x00, 0xff, 0x00, 0x00, 0x00});
    CHECK(r.state.performs == 0 && !v.on, "off, as the entity says: nothing published");
    g_now += 10000;
    r.reply(white ? Bytes{0x64, 0x00, 0x00, 0x00, 0xff, 0xff} : RED_200);
    CHECK(v.on && near(v.brightness, 100 / 127.0f), "the first reply that says on: on, with its brightness");
    if (white)
      CHECK(v.mode == ColorMode::WHITE, "and white");
    else
      CHECK(v.mode == ColorMode::RGB && near(v.red, 1) && near(v.green, 0) && near(v.blue, 0), "and its color");
    CHECK(r.write_and_run().empty(), "nothing sent");
    g_now += 10000;
    r.reply(white ? Bytes{0x64, 0x00, 0x00, 0x00, 0xff, 0xff} : RED_200);
    CHECK(r.state.performs == 1, "the same reply again: nothing published");
  }
}

static void test_white_reply() {
  using light::ColorMode;
  const Bytes white = {0x7f, 0x00, 0x00, 0x00, 0xff, 0xff};
  Rig r(true, true);
  r.light.set_color_interlock(true);
  auto &v = r.state.current_values;
  v.mode = ColorMode::RGB;
  v.green = v.blue = 0;
  r.reply(white);  // brightness is the same: only the mode differs
  CHECK(v.mode == ColorMode::WHITE && near(v.brightness, 1) && r.state.performs == 1, "white reply: white mode");
  CHECK(r.write_and_run().empty(), "and nothing is sent");
  g_now += 10000;
  r.reply(white);
  CHECK(r.state.performs == 1, "already white: nothing published");
  // Red, white, red: the entity follows both ways, and nothing is ever sent.
  Rig b(true, true);
  b.light.set_color_interlock(true);
  auto &w = b.state.current_values;
  w.mode = ColorMode::RGB;
  auto red = [&]() {
    return w.on && w.mode == ColorMode::RGB && near(w.red, 1) && near(w.green, 0) && near(w.blue, 0) &&
           near(w.color_brightness, 1) && near(w.brightness, 100 / 127.0f);
  };
  b.reply(RED_200);
  CHECK(red() && b.state.performs == 1, "a color reply in RGB mode stays in RGB mode");
  CHECK(b.write_and_run().empty(), "nothing sent");
  g_now += 10000;
  b.reply({0x64, 0x00, 0x00, 0x00, 0xff, 0xff});
  CHECK(w.mode == ColorMode::WHITE && b.state.performs == 2, "then white");
  CHECK(b.write_and_run().empty(), "nothing sent");
  g_now += 10000;
  b.reply(RED_200);  // the entity still holds red and the same brightness: only the mode differs
  CHECK(red() && b.state.performs == 3, "then red again: back in RGB mode");
  CHECK(b.write_and_run().empty(), "nothing sent");
  g_now += 10000;
  b.reply({0x64, 0x00, 0x00, 0x00, 0xff, 0xff});
  b.write_and_run();
  g_now += 10000;
  b.reply({0x64, 0x00, 0x00, 0x80, 0x00, 0x00});
  CHECK(w.mode == ColorMode::RGB && near(w.red, 0) && near(w.green, 1) && near(w.color_brightness, 128 / 255.0f),
        "another color after white: that color");
  CHECK(b.write_and_run().empty() && b.c.is_queue_empty(), "nothing sent");
  // Off with color bytes: a white entity stays in white mode.
  g_now += 10000;
  w.mode = ColorMode::WHITE;
  b.reply({0x00, 0x00, 0xff, 0x00, 0x00, 0x00});
  CHECK(!w.on && w.mode == ColorMode::WHITE, "off: white mode kept");

  // Off, or inside the hold after a command: the mode stays.
  for (int k = 0; k < 2; k++) {
    Rig h(true, true);
    h.light.set_color_interlock(true);
    h.state.current_values.mode = ColorMode::RGB;
    if (k == 0) {
      h.reply({0x00, 0x00, 0x00, 0x00, 0xff, 0xff});
      CHECK(!h.state.current_values.on, "off reply");
    } else {
      h.write_and_run();
      g_now = h.c.queue_.light_air_at_[7] + 2999;
      h.reply(white);
    }
    CHECK(h.state.current_values.mode == ColorMode::RGB, k == 0 ? "off: mode kept" : "in the hold: mode kept");
  }
  // An entity without a white mode keeps its color, a dimmable one is left alone.
  Rig n(true, true);
  n.reply(white);
  CHECK(n.state.performs == 0 && n.state.current_values.mode == ColorMode::RGB_WHITE, "no white mode: unchanged");
  n.state.current_values.mode = ColorMode::RGB;  // (no interlock: WHITE is not one of its modes)
  n.reply(white);
  CHECK(n.state.performs == 0 && n.state.current_values.mode == ColorMode::RGB, "never put into a mode it lacks");
  Rig d(true, true);
  d.light.set_kind(2);
  d.state.current_values.mode = ColorMode::BRIGHTNESS;
  d.reply(white);
  CHECK(d.state.performs == 0, "dimmable: unchanged");
}

// RGBCW lamps (type 43050) report warm and cold white as they were sent.
static void test_rgbcw() {
  using light::ColorMode;
  // Reported by a real lamp after these whites were sent to it: warm, cold, warm 64 + cold 191, warm at 40 of 127.
  struct Case { const char *what; Bytes data; };
  const Case cases[] = {
      {"warm", {0x7f, 0x00, 0x00, 0x00, 0xff, 0x00}}, {"cold", {0x7f, 0x00, 0x00, 0x00, 0x00, 0xff}},
      {"both", {0x7f, 0x00, 0x00, 0x00, 0x40, 0xbf}}, {"dim warm", {0x28, 0x00, 0x00, 0x00, 0xff, 0x00}},
      // Made up: colors, alone and with white.
      {"red", {0x64, 0x00, 0xff, 0x00, 0x00, 0x00}},  {"dim color", {0x7f, 0x10, 0x80, 0x00, 0x00, 0x00}},
      {"color + white", {0x7f, 0x00, 0xff, 0x80, 0x40, 0xbf}},
  };
  struct CwRig : Rig {
    explicit CwRig(bool on, ColorMode mode = ColorMode::RGB_COLD_WARM_WHITE) : Rig(true, on) {
      light.set_supports_cwww(true);
      state.current_values.mode = mode;
    }
  };
  for (const auto &c : cases) {
    for (ColorMode mode : {ColorMode::RGB_COLD_WARM_WHITE, ColorMode::UNKNOWN}) {  // UNKNOWN: never on since the start
      CwRig r(false, mode);
      auto &v = r.state.current_values;
      r.reply(c.data);
      CHECK(v.on && v.mode == ColorMode::RGB_COLD_WARM_WHITE && r.state.performs == 1, c.what);
      Bytes back = fastcon_light_data(v, true);
      back[0] &= 0x7f;
      CHECK(back == c.data, "the entity would send exactly what the lamp reported");
      CHECK(r.write_and_run().empty(), "nothing sent");
      g_now += 10000;
      r.reply(c.data);
      CHECK(r.state.performs == 1, "the same reply again: nothing published");
    }
  }
  // From each to each other: the entity follows, also from color to white and back.
  CwRig f(true);
  int n = 0;
  for (const auto &a : cases)
    for (const auto &b : cases)
      for (const Bytes *d : {&a.data, &b.data}) {
        g_now += 10000;
        const int before = f.state.performs;
        f.reply(*d);
        Bytes back = fastcon_light_data(f.state.current_values, true);
        back[0] &= 0x7f;
        n += back != *d;
        if (f.state.performs != before)  // only then ESPHome writes
          n += !f.write_and_run().empty();
      }
  CHECK(n == 0, "any change to any other is followed, and nothing sent");

  // Home Assistant can hold other values for the same light: cold 1 and warm 1 are sent as 128 and 127.
  CwRig s(true);
  auto &v = s.state.current_values;
  v.color_brightness = 0;
  v.warm = v.cold = 1;
  s.reply({0x7f, 0x00, 0x00, 0x00, 0x80, 0x7f});
  CHECK(s.state.performs == 0 && near(v.warm, 1) && near(v.cold, 1), "what this entity sent: its values stay");
  // The app's white, 127 + 127, is not a pair this entity sends: taken over once, then known.
  s.reply({0x7f, 0x00, 0x00, 0x00, 0x7f, 0x7f});
  CHECK(s.state.performs == 1 && near(v.warm, 127 / 255.0f) && near(v.cold, 127 / 255.0f), "the app's white");
  s.write_and_run();
  g_now += 10000;
  s.reply({0x7f, 0x00, 0x00, 0x00, 0x7f, 0x7f});
  CHECK(s.state.performs == 1, "the app's white again: nothing published");
  // No channel at all: only the brightness is taken over.
  s.reply({0x40, 0x00, 0x00, 0x00, 0x00, 0x00});
  CHECK(s.state.performs == 2 && near(v.brightness, 64 / 127.0f) && near(v.warm, 127 / 255.0f), "all zero: whites kept");
  s.write_and_run();
  // Off keeps the channels, and the next turn-on brings the power command.
  g_now += 10000;
  s.reply({0x00, 0x00, 0xff, 0x00, 0x00, 0x00});
  CHECK(!v.on && near(v.color_brightness, 0) && near(v.warm, 127 / 255.0f), "off: channels kept");
  CHECK(s.write_and_run().empty(), "nothing sent");
  v.on = true;
  CHECK(s.write_and_run().rfind("80 ", 0) == 0, "turn-on after a reported off sends the power command");
}

// Every send path that commands light 7 (or a group / the whole mesh) notifies once and starts the hold; queries
// do not.
static void test_paths_notify() {
  struct Path { const char *what; std::function<void(FastconController &)> send; bool commands; };
  const std::vector<Path> paths = {
      {"lamp_set", [](FastconController &c) { c.lamp_set({7}, true, 128, 255, 0, 0, -1, -1); }, true},
      {"lamp_set group", [](FastconController &c) { c.lamp_set({7, 8}, true, 128, 255, 0, 0, -1, -1); }, true},
      {"lamp_raw", [](FastconController &c) { c.lamp_raw({7}, "00", true); }, true},
      {"lamp_identify", [](FastconController &c) { c.lamp_identify({7}, 1); }, true},
      {"batch_command", [](FastconController &c) { c.batch_command({7, 9}, "00"); }, true},
      {"temp_group_command", [](FastconController &c) { c.temp_group_command({7, 9}, "00", 43169); }, true},
      {"unicast_hold", [](FastconController &c) { c.unicast_hold(7, "00", 2); }, true},
      {"effect", [](FastconController &c) { c.effect({7}, "", "02", 50, false); }, true},
      {"effect_group", [](FastconController &c) { c.effect_group(1, "", "02", 50, false); }, true},
      {"music", [](FastconController &c) { c.music(1, 50, 255, 0, 0); }, true},
      {"send_inner", [](FastconController &c) { c.set_allow_persistent_commands(true); c.send_inner(7, "27 07 00", 1); }, true},
      {"query_state", [](FastconController &c) { c.query_state({7}, 0); }, false},
      {"alexa_query", [](FastconController &c) { c.alexa_query({7}, 0); }, false},
      {"lamp_raw other light", [](FastconController &c) { c.lamp_raw({8}, "00", false); }, false},
  };
  for (const auto &p : paths) {
    FastconController c;
    c.set_mesh_key(KEY);
    c.set_repeats(1);
    c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
    int notes = 0;
    c.add_on_light_commanded_callback([&](uint8_t id) { if (id == 7 || id == 0) notes++; });
    g_now += 100000;
    p.send(c);
    for (int i = 0; i < 2; i++) { g_now++; c.loop(); }  // identify queues its first step from the loop
    const bool held = c.light_recently_commanded(7, 3000);
    printf("path %-22s notes=%d held=%d\n", p.what, notes, held);
    CHECK(p.commands ? (notes == 1 && held) : (notes == 0 && !held), p.what);
  }
}

static void test_ignored() {
  Rig r(true, false);
  r.reply(RED_200, false);
  CHECK(r.state.performs == 0, "weak (no checksum) reply ignored");
  r.reply({0x64, 0x00, 0xff, 0x00, 0x00}, true);
  r.reply({0x64, 0x00, 0xff, 0x00, 0x00, 0x00, 0x00}, true);
  CHECK(r.state.performs == 0, "reply not 6 bytes ignored");
  r.reply({0x80, 0x00, 0xff, 0x00, 0x00, 0x00}, true);
  CHECK(r.state.performs == 0, "byte 0 above 127 ignored");
  r.reply(RED_200, true, 8);
  r.reply(RED_200, true, 7 + 256);
  CHECK(r.state.performs == 0, "another light's reply ignored");
  r.reply(RED_200, true, 7, 1);
  r.reply(RED_200, true, 7, 11);
  CHECK(r.state.performs == 0, "another reply kind ignored");
  CHECK(r.c.is_queue_empty(), "nothing queued");

  Rig off(false, false);
  off.reply(RED_200);
  CHECK(off.state.performs == 0 && !off.state.current_values.on, "option off: no change");
  CHECK(off.c.reply_check_callbacks_.cbs_.empty() && off.c.light_commanded_callbacks_.cbs_.empty(),
        "option off: no callbacks registered");

  Rig cct(true, false);
  cct.light.set_kind(1);
  cct.reply(RED_200);
  CHECK(cct.state.performs == 0, "non-color lamp: no change (YAML refuses the option there)");
}

// Through the controller: a real reply frame, strong vs weak.
static Bytes reply_frame(uint8_t addr, const Bytes &data, bool sum) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>((data.size() << 4) | 0)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, 0x01, KEY[3], 0x00};
  if (sum) {
    uint8_t t = hdr[0] + hdr[1] + hdr[2];
    for (auto b : p) t += b;
    hdr[3] = t;
  }
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}

static void test_controller_path() {
  Rig r(true, false);
  int seen = 0;
  r.c.add_on_reply_callback([&](uint16_t, uint8_t, const Bytes &) { seen++; });
  r.c.query_state({7}, 0);  // makes the weak reply acceptable to the controller
  r.run();
  sent.clear();
  auto weak = reply_frame(7, RED_200, false);
  r.c.pairing_handle_frame_(weak.data(), weak.size(), true);
  CHECK(seen == 1 && r.state.performs == 0, "weak reply decoded by the controller, not published");
  auto strong = reply_frame(7, RED_200, true);
  r.c.pairing_handle_frame_(strong.data(), strong.size(), true);
  CHECK(seen == 2 && r.state.performs == 1 && r.state.current_values.on, "strong reply published");
  CHECK(r.write_and_run().empty(), "nothing sent");

  // One reply feeds both the query retries (fastcon_retry.cpp) and this option.
  Rig v(true, false);
  v.c.verify_key({7}, v.c.active_kvno(), 5);
  auto waiting7 = [&]() {
    for (const auto &e : v.c.query_retry_list_)
      for (uint16_t w : e.waiting)
        if (w == 7) return true;
    return false;
  };
  CHECK(waiting7(), "verify_key registered a retry waiting for light 7");
  for (int i = 0; i < 50; i++) { g_now++; v.c.loop(); }
  auto f = reply_frame(7, RED_200, true);
  v.c.pairing_handle_frame_(f.data(), f.size(), true);
  CHECK(!waiting7(), "the reply answered the retry");
  CHECK(v.state.performs == 1 && v.state.current_values.on, "and the same reply was published");

  // Retries are queries too: one sent after query_retry_interval starts no hold, and a reply still publishes.
  Rig t(true, false);
  t.c.verify_key({7}, t.c.active_kvno(), 10);
  const uint8_t left0 = t.c.query_retry_list_.empty() ? 0 : t.c.query_retry_list_.front().left;
  for (int i = 0; i < 2500; i++) { g_now++; t.c.loop(); }  // past the 1.5 s interval: one retry queued and sent
  const bool retried = !t.c.query_retry_list_.empty() && t.c.query_retry_list_.front().left < left0;
  CHECK(left0 > 0 && retried, "a retry went out");
  CHECK(!t.c.light_recently_commanded(7, 3000), "a query retry starts no hold");
  auto tf = reply_frame(7, RED_200, true);
  t.c.pairing_handle_frame_(tf.data(), tf.size(), true);
  CHECK(t.state.performs == 1, "a strong reply right after a retry is published");
}

// The light tells the controller its hold, so with query_listen a reply it ignores does not end the question.
static void test_registers_hold() {
  for (uint32_t hold : {0u, 500u, 3000u}) {
    Rig r(true, true, hold);
    r.c.set_query_listen(8);
    r.state.current_values.brightness = 0.5f;
    r.light.write_state(&r.state);
    r.c.query_state({7}, 0);
    auto f = reply_frame(7, RED_200, true);
    auto feed = [&]() {
      r.c.pairing_handle_frame_(f.data(), f.size(), true);
      for (int i = 0; i < 5; i++) { g_now++; r.c.loop(); }
    };
    feed();  // the command is still queued
    CHECK(r.state.performs == 0 && r.c.pairing_, "registered hold: an ignored reply does not end the question");
    for (int i = 0; i < 7000 && r.c.light_recently_commanded(7, hold); i++) { g_now++; r.c.loop(); }
    CHECK(r.c.pairing_, "registered hold: still listening when it is over");
    feed();
    CHECK(r.state.performs == 1 && !r.c.pairing_, "registered hold: the first reply after it is shown and ends it");
  }
  Rig n(false, true);  // without state_from_replies there is no hold
  n.c.set_query_listen(8);
  n.c.lamp_set({7}, true, 128, 0, 0, 255, -1, -1);
  n.c.query_state({7}, 0);
  auto f = reply_frame(7, RED_200, true);
  n.c.pairing_handle_frame_(f.data(), f.size(), true);
  for (int i = 0; i < 5; i++) { g_now++; n.c.loop(); }
  CHECK(!n.c.pairing_, "no state_from_replies: the first reply ends the question");
}

int main() {
  setvbuf(stdout, nullptr, _IONBF, 0);
  test_decode();
  test_publish();
  test_off_then_on();
  test_power_needed();
  test_user_change_wins();
  test_hold();
  test_stale_after_lamp_raw();
  test_first_reply();
  test_white_reply();
  test_rgbcw();
  test_paths_notify();
  test_ignored();
  test_controller_path();
  test_registers_hold();
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
