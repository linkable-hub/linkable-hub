// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the SDK command builders (fastcon_commands.cpp) against their
// layouts, the persistent-command gate and reply decoding (fastcon_sdk.cpp).
#include <cassert>
#include <cstdio>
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
#include "fastcon_commands.h"
#include "protocol.h"

namespace esphome { uint32_t g_now = 0; }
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

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static std::vector<uint8_t> padded18(std::vector<uint8_t> v) { v.resize(18, 0); return v; }

static void expect(const cmd::Inner &in, bool new_proto, const std::vector<uint8_t> &bytes, bool persistent,
                   const char *what) {
  CHECK(in.ok, what);
  CHECK(in.new_protocol == new_proto, what);
  CHECK(in.bytes == (new_proto ? padded18(bytes) : bytes), what);
  CHECK(in.persistent == persistent, what);
  if (!(in.bytes == (new_proto ? padded18(bytes) : bytes)))
    printf("  got %s\n", cmd::to_hex(in.bytes).c_str());
}

static void test_builders() {
  // Scene/effect: [0x08 | (n+2)<<4][addr][speed][steps], step 1 | 0x40 grayscale | 0x80 jump.
  expect(cmd::scene_effect(16, 51, {0x02, 0x04, 0x01}, true), false, {0x58, 0x10, 0x33, 0xc2, 0x04, 0x01}, false,
         "effect single rgb jump");
  expect(cmd::scene_effect(16, 1, {0x03, 0x02}, false), false, {0x48, 0x10, 0x01, 0x43, 0x02}, false,
         "effect single gradient");
  expect(cmd::scene_effect_group(0, 101, {0x02, 0x03, 0x01, 0x05, 0x04, 0x06}, false), false,
         {0x8c, 0x00, 0x65, 0x42, 0x03, 0x01, 0x05, 0x04, 0x06}, false, "effect group full colour");
  CHECK(!cmd::scene_effect(16, 0, {0x02}, false).ok, "speed 0 refused");
  CHECK(!cmd::scene_effect(16, 102, {0x02}, false).ok, "speed 102 refused");
  CHECK(!cmd::scene_effect(16, 5, std::vector<uint8_t>(10, 1), false).ok, "10 steps refused");
  CHECK(!cmd::scene_effect(16, 5, {0x20}, false).ok, "step with flag bits refused");
  CHECK(!cmd::scene_effect(0, 5, {0x02}, false).ok, "light 0 refused");
  CHECK(cmd::scene_effect(300, 5, {0x02}, false).high_addr == 300, "high address kept for IDs over 255");
  CHECK(cmd::scene_effect(9, 5, std::vector<uint8_t>(9, 1), false).bytes.size() == 12, "9 steps fit 12 bytes");
  CHECK(cmd::scene_step(true, false, true, false, false) == 0x03, "step R+B");
  CHECK(cmd::scene_step(false, false, false, true, true) == 0x18, "step W+C");

  std::vector<uint8_t> steps;
  bool jump = false;
  CHECK(cmd::preset_steps("rgb_jump", steps, jump) && jump && steps == std::vector<uint8_t>({2, 4, 1}), "preset");
  CHECK(cmd::preset_steps("full_color", steps, jump) && !jump && steps.size() == 6, "preset full colour");
  CHECK(!cmd::preset_steps("nope", steps, jump), "unknown preset");

  // Music: ((n+1)<<4)|6 group data; app colour data [0x80|level][B][R][G][0][0].
  expect(cmd::music(254, cmd::music_color(30, 0xff, 0x10, 0x20)), false,
         {0x76, 0xfe, 0x9e, 0x20, 0xff, 0x10, 0x00, 0x00}, false, "music");
  CHECK(cmd::music_color(200, 0, 0, 0)[0] == 0xff, "music level clamps to 127");

  expect(cmd::room_scene_run(0x0a0b0c), false, {0x3b, 0x0a, 0x0b, 0x0c}, false, "room scene run");
  CHECK(!cmd::room_scene_run(0x1000000).ok, "scene ID over 24 bits refused");
  expect(cmd::time_sync({1, 2, 3, 4, 5, 6, 7}), false, {0x89, 0x00, 1, 2, 3, 4, 5, 6, 7}, false, "time sync");
  CHECK(cmd::time_sync({1, 2, 3, 4, 5, 6, 7}).forward, "time sync is forwarded (SDK forward=1)");
  CHECK(cmd::alexa_query(300).high_addr == 300 && cmd::history_query(300, 0).high_addr == 300 &&
            cmd::color_timer_query(300).high_addr == 300 && cmd::slow_rise(300, 1).high_addr == 300,
        "new-protocol lamp commands carry the light ID for the high nibble");
  CHECK(cmd::rgbcw_mode(true, 300, false, 1, {{1, 2, 3}}).high_addr == 300, "rgbcw group form keeps high = addr/256");
  CHECK(cmd::alexa_query(16).query && cmd::timer_query(16, 0).query && cmd::history_query(16, 0).query &&
            cmd::color_timer_query(16).query && !cmd::scene_effect(16, 5, {2}, false).query,
        "queries (only) are flagged for the listen quiet window");
  CHECK(!cmd::time_sync({1, 2, 3}).ok, "time sync needs 7 bytes");
  auto tq = cmd::timer_query(16, 0x1234);
  expect(tq, false, {0x3a, 0x10, 0x34, 0x12}, false, "timer query");
  CHECK(!tq.forward, "timer query is not forwarded (SDK forward=0)");

  expect(cmd::alexa_query(16), true, {0x00, 0x42, 0x10, 0x00}, false, "alexa query");
  expect(cmd::history_query(16, 3), true, {0x00, 0x4f, 0x00, 0x10, 0x03, 0x00}, false, "history query");
  expect(cmd::color_timer_query(16), true, {0x00, 0x55, 0x10}, false, "colour timer query");
  const std::vector<uint8_t> list = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15};
  expect(cmd::color_timer_set(16, list), true, {0x00, 0x53, 0x10, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}, true,
         "colour timer set");
  CHECK(!cmd::color_timer_set(16, list).light_state, "colour timer set changes no light");
  CHECK(!cmd::color_timer_set(0, list).ok && !cmd::color_timer_set(16, {1, 2, 3}).ok, "colour timer set: bad values");

  // RGBCW v1: 00 51 addr flags speed rgb...; one colour gets black appended.
  expect(cmd::rgbcw_mode(false, 16, true, 9, {{0xff, 0, 0}}), true,
         {0x00, 0x51, 0x10, 0x82, 0x09, 0xff, 0x00, 0x00, 0x00, 0x00, 0x00}, false, "rgbcw v1");
  CHECK(cmd::rgbcw_mode(true, 16, false, 9, {{1, 2, 3}, {4, 5, 6}}).bytes[1] == 0x52, "rgbcw v1 group form 0x52");
  CHECK(!cmd::rgbcw_mode(false, 16, false, 9, std::vector<cmd::Rgb>(5)).ok, "rgbcw v1 max 4 colours");
  CHECK(cmd::rgbcw_mode(false, 16, false, 9, std::vector<cmd::Rgb>(4)).ok, "rgbcw v1 4 colours fit");
  // RGBCW v2: 00 6a addr flags p8 p9 rgb...
  expect(cmd::rgbcw_mode_v2(false, 16, false, 9, 200, {{1, 2, 3}, {4, 5, 6}}), true,
         {0x00, 0x6a, 0x10, 0x02, 0x09, 0xc8, 1, 2, 3, 4, 5, 6}, false, "rgbcw v2");
  CHECK(!cmd::rgbcw_mode_v2(false, 16, false, 9, 0, std::vector<cmd::Rgb>(4)).ok, "rgbcw v2 max 3 colours");

  // Persistent ones.
  expect(cmd::slow_rise(16, 5), true, {0x00, 0x46, 0x02, 0x10, 0x05}, true, "slow rise");
  expect(cmd::slow_rise_group(3, 0x0102, 5), true, {0x00, 0x47, 0x04, 0x02, 0x01, 0x03, 0x05}, true,
         "slow rise group");
  expect(cmd::alexa_set(16, 1), true, {0x00, 0x43, 0x10, 0x01, 0x01}, true, "alexa set");
  CHECK(!cmd::alexa_set(16, 3).ok, "alexa state 3 refused");
  expect(cmd::history_clear(16), true, {0x00, 0x50, 0x00, 0x10}, true, "history clear");
  expect(cmd::config_lock(0, 16, true), true, {0x00, 0x4a, 0x00, 0x10, 0x08}, true, "config lock");
  expect(cmd::power_cut(0, 16, 2), true, {0x00, 0x4b, 0x00, 0x10, 0x02}, true, "power cut");
  expect(cmd::atom_switch(0, 16, true), true, {0x00, 0x4c, 0x00, 0x10, 0x01}, true, "atom switch");
  expect(cmd::set_group(16, 3), false, {0x21, 0x10, 0x03}, true, "set group");
  CHECK(!cmd::set_group(16, 253).ok, "temp group 253 cannot be stored");
  expect(cmd::room_scene_save(16, 0x010203, {}), false, {0x54, 0x10, 0x00, 0x01, 0x02, 0x03}, true,
         "room scene save current state");
  expect(cmd::room_scene_save(16, 0x010203, {0xaa, 0xbb}), false,
         {0x74, 0x10, 0x00, 0x01, 0x02, 0x03, 0xaa, 0xbb}, true, "room scene save with command");
  CHECK(!cmd::room_scene_save(16, 1, std::vector<uint8_t>(7, 0)).ok, "room scene save max 6 command bytes");
  expect(cmd::room_scene_delete(16, 0x010203), false, {0x54, 0x10, 0x01, 0x01, 0x02, 0x03}, true,
         "room scene delete");
  expect(cmd::delayed_operation(16, {1, 2, 3, 4, 5, 6, 7, 8}), false, {0x9e, 0x10, 1, 2, 3, 4, 5, 6, 7, 8}, true,
         "delayed operation");

  std::vector<uint8_t> out;
  CHECK(cmd::parse_hex("0a 0B ff", out, 3) && out == std::vector<uint8_t>({0x0a, 0x0b, 0xff}), "parse hex");
  CHECK(!cmd::parse_hex("0a0", out, 3), "odd hex refused");
  CHECK(!cmd::parse_hex("0x0a", out, 3), "non-hex refused");
  CHECK(!cmd::parse_hex("0102030405", out, 4), "too long refused");
}

static void test_gate_and_reply() {
  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.clear_queue();
  c.lamp_config("set_group", 16, 0, 3, "");
  CHECK(c.is_queue_empty(), "persistent command refused by default");
  c.lamp_config("format_disk", 16, 0, 3, "");
  CHECK(c.is_queue_empty(), "unknown config command refused");
  c.set_allow_persistent_commands(true);
  c.lamp_config("set_group", 16, 0, 3, "");
  CHECK(!c.is_queue_empty(), "persistent command queued once allowed");
  c.clear_queue();
  c.lamp_config("set_group", 300, 0, 3, "");
  CHECK(c.is_queue_empty(), "old-protocol setting refuses IDs over 255");
  c.effect({16}, "rgb_jump", "", 51, false);
  CHECK(!c.is_queue_empty(), "effect queued");
  c.clear_queue();
  c.effect({16}, "", "zz", 51, false);
  CHECK(c.is_queue_empty(), "bad step hex refused");

  // new_body_: header byte 0 carries type, high nibble and forward; checksum covers header and payload.
  std::vector<uint8_t> payload(18, 0x5a);
  auto body = c.new_body_(5, payload, 0x0312, false);
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  CHECK(h[0] == 0x53, "new body header: type 5, high 3, not forwarded");
  uint8_t sum = h[0] + h[1] + h[2];
  for (auto b : payload) sum += b;
  CHECK(sum == h[3], "new body checksum");
  CHECK((body[4] ^ 0x11) == 0x5a && (body[7] ^ 0x44) == 0x5a, "payload encrypted with the mesh key");

  // Strict lamp_config: never wraps a persistent value.
  c.clear_queue();
  c.lamp_config("alexa_set", 16, 0, 258, "");
  c.lamp_config("power_cut", 16, 0, 256, "");
  c.lamp_config("config_lock", 16, -1, 1, "");
  c.lamp_config("config_lock", 0, 0, 1, "");
  c.lamp_config("config_lock", 16, 0, 2, "");
  c.lamp_config("set_group", 16, 0, 253, "");
  c.lamp_config("room_scene_save", 16, 0, 0x1000000, "");
  c.lamp_config("history_clear", 0, 0, 0, "");
  CHECK(c.is_queue_empty(), "out-of-range persistent values refused, not wrapped");
  c.lamp_config("slow_rise_group", 0x1234, 3, 5, "");
  CHECK(!c.is_queue_empty(), "slow_rise_group takes a full u16 device type");
  c.clear_queue();
  c.effect({16}, "rgb_jump", "0204", 51, false);
  CHECK(c.is_queue_empty(), "preset and steps together refused");
  c.music(254, 128, 0, 0, 0);
  c.music(254, 10, 256, 0, 0);
  CHECK(c.is_queue_empty(), "music out of range refused, not clamped");

  // Queries set the quiet-window frame; other commands do not.
  c.query_frames_.clear();
  c.effect({16}, "rgb_jump", "", 51, false);
  CHECK(c.query_frames_.empty(), "effect does not open a quiet window");
  c.alexa_query({16}, 0);
  CHECK(c.query_frames_.size() == 1, "alexa query opens the quiet window");

  // Listen: a query starts an exact-length listen, a running listen is extended, never restarted or cleared.
  g_now = 1000;
  c.stop_pairing();
  c.pairing_lamps_.push_back({});
  c.listen_for_replies_(3);
  CHECK(c.pairing_ && c.listen_only_ && c.pairing_until_ == 4000, "listen for exactly 3 s");
  CHECK(c.pairing_lamps_.size() == 1, "earlier pairing results kept");
  c.listen_for_replies_(1);
  CHECK(c.pairing_until_ == 4000, "a shorter request does not shorten a running listen");
  c.listen_for_replies_(10);
  CHECK(c.pairing_until_ == 11000, "a longer request extends it");
  c.stop_pairing();

  // Reply: header type 4, p = [addr_lo, 00, (n<<4)|kind, data...] ^ mesh key.
  const uint8_t key[4] = {0x11, 0x22, 0x33, 0x44};
  uint16_t got_addr = 0;
  uint8_t got_kind = 0xff;
  std::vector<uint8_t> got;
  c.add_on_reply_callback([&](uint16_t a, uint8_t k, const std::vector<uint8_t> &d) {
    got_addr = a; got_kind = k; got = d;
  });
  auto make = [&](uint8_t high, uint8_t addr_lo, uint8_t p1, uint8_t kind, bool sum, const uint8_t *k) {
    std::vector<uint8_t> p = {addr_lo, p1, static_cast<uint8_t>(0x60 | kind), 0x7f, 0x00, 0x00, 0xff, 0x00, 0x00};
    p.resize(18, 0);
    uint8_t hdr[4] = {static_cast<uint8_t>(0x40 | high), 0x01, k[3], 0x00};
    if (sum) {
      uint8_t t = hdr[0] + hdr[1] + hdr[2];
      for (auto b : p) t += b;
      hdr[3] = t;
    }
    std::vector<uint8_t> f(22);
    for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
    for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ k[i & 3];
    return f;
  };
  auto f1 = make(0, 0x10, 0x00, 0, true, key);
  c.pairing_handle_frame_(f1.data(), f1.size(), true);
  CHECK(got_addr == 0x10 && got_kind == 0, "checksummed reply decoded: light 16, kind 0");
  CHECK(got == std::vector<uint8_t>({0x7f, 0x00, 0x00, 0xff, 0x00, 0x00}), "reply data = brightness, B R G W C");
  auto f2 = make(1, 0x2c, 0x00, 0, true, key);
  c.pairing_handle_frame_(f2.data(), f2.size(), true);
  CHECK(got_addr == 300, "high nibble 1 + low byte 0x2c = light 300");
  got_kind = 0xff;
  // Light 16 was asked above (alexa_query, still outstanding): a reply without checksum is accepted as weak.
  auto f3 = make(0, 0x10, 0x00, 0, false, key);
  c.pairing_handle_frame_(f3.data(), f3.size(), true);
  CHECK(got_kind == 0, "unchecked but self-consistent reply accepted as weak");
  got_kind = 0xff;
  auto f4 = make(0, 0x10, 0x07, 0, false, key);
  c.pairing_handle_frame_(f4.data(), f4.size(), true);
  CHECK(got_kind == 0xff, "unchecked reply with p[1] != 0 dropped");
  auto f5 = make(0, 0x10, 0x00, 5, false, key);
  c.pairing_handle_frame_(f5.data(), f5.size(), true);
  CHECK(got_kind == 0xff, "unchecked reply with an unknown kind dropped");
  const uint8_t other[4] = {0x99, 0x88, 0x77, 0x66};
  auto f6 = make(0, 0x10, 0x00, 0, true, other);
  c.pairing_handle_frame_(f6.data(), f6.size(), true);
  CHECK(got_kind == 0xff, "frame of another mesh key dropped");
}

// Different SDK group commands get their own scheduler slots, so a later one never cuts an earlier one's repeats (they
// may be for different groups); one that can reach a light ends that light's own older command. A
// multi-light query opens the reply quiet window after every one of its frames.
static void test_slots_and_quiet() {
  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_repeats(3);
  g_now = 50000;
  sent.clear();
  c.effect_group(3, "rgb_jump", "", 51, false);
  c.loop();  // the effect's first copy goes out; the music command comes in a later loop pass
  c.music(254, 10, 255, 0, 0);
  for (int i = 0; i < 2000; i++) { g_now++; c.loop(); }
  CHECK(sent.size() == 6, "effect and music both repeated 3 times (one slot per command name)");
  if (sent.size() == 6) {
    int effect = 0;
    for (auto &f : sent) effect += f == sent[0];
    CHECK(effect == 3, "the effect is not cut to one copy by the music command");
  }
  sent.clear();
  c.effect({16}, "rgb_jump", "", 51, false);
  c.loop();
  c.music(254, 10, 255, 0, 0);
  for (int i = 0; i < 2000; i++) { g_now++; c.loop(); }
  CHECK(sent.size() == 4 && sent[1] == sent[2] && sent[2] == sent[3], "music for a group ends one light's older effect");

  // alexa_query for two lights: two frames, both are query frames, and the radio goes quiet after each copy.
  c.stop_pairing();
  c.query_frames_.clear();
  c.set_query_retries(0);  // count the original copies only (retries: retry_test.cpp)
  c.alexa_query({16, 17}, 30);  // listen 30 s
  CHECK(c.query_frames_.size() == 2, "both lights' query frames open the quiet window");
  sent.clear();
  int quiet = 0;
  for (int i = 0; i < 10000; i++) {
    g_now++;
    const size_t before = sent.size();
    c.loop();
    if (sent.size() > before && c.quiet_ && c.quiet_start_ == g_now) quiet++;  // this copy opened a quiet window
  }
  CHECK(sent.size() == 6 && quiet == 6, "quiet window after each of the 6 copies (2 lights x 3)");
  c.stop_pairing();
}

// B1/B2/B5: raw and broad commands are gated or capped.
static void test_guards() {
  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.send_inner(16, "21 10 03", 1);
  CHECK(c.is_queue_empty(), "send_inner refused without allow_persistent_commands");
  c.time_sync_raw("01020304050607");
  CHECK(c.is_queue_empty(), "time_sync_raw refused without allow_persistent_commands");
  c.set_allow_persistent_commands(true);
  c.send_inner(0, "21 10 03", 1);
  c.send_inner(4096, "21 10 03", 1);
  CHECK(c.is_queue_empty(), "send_inner refuses light 0 and IDs over 4095");
  c.send_inner(16, "21 10 03", 1);
  CHECK(!c.is_queue_empty(), "send_inner allowed with the flag and light 1..4095");
  c.clear_queue();
  c.time_sync_raw("01020304050607");
  CHECK(!c.is_queue_empty(), "time_sync_raw allowed with the flag");
  c.clear_queue();
  c.set_allow_persistent_commands(false);

  for (int g : {253, 254, 255}) c.effect_group(g, "rgb_jump", "", 51, false);
  CHECK(c.is_queue_empty(), "effect_group refuses groups 253..255");
  c.effect_group(252, "rgb_jump", "", 51, false);
  CHECK(!c.is_queue_empty(), "effect_group 252 allowed");
  c.clear_queue();

  std::vector<int32_t> ids64, ids65;
  for (int i = 1; i <= 64; i++) ids64.push_back(i);
  ids65 = ids64;
  ids65.push_back(65);
  c.effect(ids65, "rgb_jump", "", 51, false);
  c.alexa_query(ids65, 0);
  c.rgbcw_mode(ids65, "ff0000", 9, false, 1, 0);
  CHECK(c.is_queue_empty(), "more than 64 light IDs per call: refused (effect, alexa_query, rgbcw_mode)");
  c.effect(ids64, "rgb_jump", "", 51, false);
  CHECK(c.get_queue_size() == 64, "64 light IDs: one frame each");
  c.clear_queue();

  // Listening for replies is capped at 30 s.
  g_now = 70000;
  c.listen_for_replies_(100);
  CHECK(c.pairing_until_ == 100000, "listen capped at 30 s");
  c.stop_pairing();
}

// B3: every SDK command name has its own slot, and the same command for another lamp does not cut the first.
static void test_sdk_slots() {
  std::vector<uint8_t> st = {0x02};
  std::vector<cmd::Inner> all = {
      cmd::scene_effect(16, 5, st, false), cmd::scene_effect_group(1, 5, st, false),
      cmd::music(1, {0x80}), cmd::room_scene_run(1), cmd::time_sync({1, 2, 3, 4, 5, 6, 7}),
      cmd::timer_query(16, 0), cmd::alexa_query(16), cmd::history_query(16, 0), cmd::color_timer_query(16),
      cmd::rgbcw_mode(false, 16, false, 9, {{1, 2, 3}}), cmd::rgbcw_mode_v2(false, 16, false, 9, 1, {{1, 2, 3}}),
      cmd::slow_rise(16, 1), cmd::slow_rise_group(1, 1, 1), cmd::alexa_set(16, 1), cmd::history_clear(16),
      cmd::config_lock(0, 16, true), cmd::power_cut(0, 16, 1), cmd::atom_switch(0, 16, true), cmd::set_group(16, 1),
      cmd::room_scene_save(16, 1, {}), cmd::room_scene_delete(16, 1), cmd::delayed_operation(16, {1, 2, 3, 4, 5, 6, 7, 8}),
      cmd::color_timer_set(16, std::vector<uint8_t>(15, 0))};
  std::vector<uint32_t> targets;
  bool distinct = true;
  for (auto &in : all) {
    CHECK(in.ok, in.name);
    const uint32_t t = FastconController::sdk_target_(in);
    for (uint32_t o : targets) distinct = distinct && o != t;
    targets.push_back(t);
  }
  CHECK(distinct, "every SDK command name has its own scheduler slot");
  CHECK(FastconController::sdk_target_(cmd::scene_effect(16, 5, st, false)) !=
            FastconController::sdk_target_(cmd::scene_effect(17, 5, st, false)),
        "same command, other lamp: other slot");
  CHECK(FastconController::sdk_target_(cmd::music(1, {0x80})) != FastconController::sdk_target_(cmd::music(2, {0x80})),
        "same group command, other group: other slot");

  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_repeats(3);
  g_now = 80000;
  sent.clear();
  c.effect({16}, "rgb_jump", "", 51, false);
  c.loop();  // light 16's first copy goes out; light 17's effect comes in a later call
  c.effect({17}, "rgb_jump", "", 51, false);
  for (int i = 0; i < 2000; i++) { g_now++; c.loop(); }
  CHECK(sent.size() == 6, "two effect calls for two lamps: 3 copies each");
  if (sent.size() == 6) {
    int first = 0;
    for (auto &f : sent) first += f == sent[0];
    CHECK(first == 3, "light 16's effect is not cut to one copy by light 17's");
  }
}

int main() {
  test_builders();
  test_guards();
  test_sdk_slots();
  test_gate_and_reply();
  test_slots_and_quiet();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
