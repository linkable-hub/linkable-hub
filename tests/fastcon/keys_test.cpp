// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the key ring (fastcon_keys.cpp): per-light keys, KVNO rules, split sends, pairing under the active
// key, replies under the key that was queried, and the flash copy of the ring.
#include <array>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <functional>
#include <iterator>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"
#include "esphome/core/log.h"

namespace esphome {
uint32_t g_now = 0;
namespace fastcon { extern volatile MessageNumbers::Rtc numbers_rtc; }
}
using namespace esphome;
using namespace esphome::fastcon;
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

static const Key K1 = {0x11, 0x22, 0x33, 0x44};
static const Key K2 = {0xa1, 0xb2, 0xc3, 0xd4};
static const Key K3 = {0x01, 0x02, 0x03, 0x04};

static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

// Frame on air -> fastcon body (header + payload, still encrypted). `long_frame` tells which framing it was.
static std::vector<uint8_t> to_body(const std::vector<uint8_t> &rf, bool &long_frame) {
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  long_frame = plain.size() > 2 && plain[0] == 0xa5 && plain[1] == 0x5a;
  if (long_frame)
    return std::vector<uint8_t>(plain.begin() + 2, plain.end());
  return std::vector<uint8_t>(plain.begin() + 6, plain.end() - 2);  // skip 71 0f 55 + address, drop CRC
}

struct Decoded { uint8_t type{0}, high{0}, safe{0}; bool checksum_ok{false}; std::vector<uint8_t> payload; };
static Decoded decode(const std::vector<uint8_t> &body, const Key &key) {
  Decoded d;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  d.type = (h[0] >> 4) & 7; d.high = h[0] & 0x0f; d.safe = h[2];
  uint8_t sum = h[0] + h[1] + h[2];
  for (size_t i = 4; i < body.size(); i++) { d.payload.push_back(body[i] ^ key[(i - 4) & 3]); sum += d.payload.back(); }
  d.checksum_ok = sum == h[3];
  return d;
}

// Frames queued for `target` (every submission, in order).
static std::vector<std::vector<uint8_t>> queued(FastconController &c, uint32_t target) {
  std::vector<std::vector<uint8_t>> out;
  for (auto &slot : c.queue_.slots_)
    if (slot.target == target)
      for (auto &sub : slot.submissions)
        for (auto &p : sub.packets) out.push_back(p.data);
  return out;
}

// Which key (1 = K1, 2 = K2, 3 = K3) a frame was built with (checksum and key byte), 0 if none.
static int key_of(const std::vector<uint8_t> &rf, Decoded *out = nullptr, bool *long_frame = nullptr) {
  bool lf = false;
  const auto body = to_body(rf, lf);
  if (long_frame) *long_frame = lf;
  const Key *keys[] = {&K1, &K2, &K3};
  for (int k = 0; k < 3; k++) {
    auto d = decode(body, *keys[k]);
    if (d.checksum_ok && d.safe == (*keys[k])[3]) {
      if (out) *out = d;
      return k + 1;
    }
  }
  return 0;
}

// Old-protocol heartbeat body (header + 12 bytes) for light `addr`, encrypted with `key`.
static std::vector<uint8_t> heartbeat(const Key &key, uint8_t addr) {
  uint8_t hdr[4] = {0x30, 0x07, key[3], 0};
  uint8_t pl[12] = {0x04, addr, 0x00};
  uint8_t sum = hdr[0] + hdr[1] + hdr[2];
  for (uint8_t b : pl) sum += b;
  hdr[3] = sum;
  std::vector<uint8_t> f(16);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 12; i++) f[4 + i] = pl[i] ^ key[i & 3];
  return f;
}

// New-protocol type-4 reply: payload `p` (18 bytes) under `key`; header checksum filled when `sum`.
static std::vector<uint8_t> reply_frame(const Key &key, const std::vector<uint8_t> &p, bool sum) {
  uint8_t hdr[4] = {0x40, 0x01, key[3], 0x00};
  if (sum) {
    uint8_t t = hdr[0] + hdr[1] + hdr[2];
    for (auto b : p) t += b;
    hdr[3] = t;
  }
  std::vector<uint8_t> f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ key[i & 3];
  return f;
}
static std::vector<uint8_t> reply(const Key &key, uint8_t addr, bool sum = true, uint8_t p1 = 0, uint8_t kind = 0) {
  std::vector<uint8_t> p = {addr, p1, static_cast<uint8_t>(0x60 | kind), 0x7f, 0, 0, 0xff, 0, 0};
  p.resize(18, 0);
  return reply_frame(key, p, sum);
}

// Lamp list: lights 16, 17, 18, same device type and kind (temporary groups possible).
static const char *LAMPS = "16\t0\t43169\tA\n17\t0\t43169\tB\n18\t0\t43169\tC";

static void test_rotation() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  CHECK(c.active_kvno() == 1 && c.light_kvno(16) == 1, "YAML key is key 1 and active");
  CHECK(c.frame_key_(16) == K1, "light uses key 1");

  c.set_key(2, "a1b2c3d4", true);
  CHECK(c.active_kvno() == 2 && c.mesh_key_ == K2, "key 2 active: new pairings write it");
  CHECK(c.light_kvno(16) == 1 && c.light_kvno(17) == 1 && c.light_kvno(18) == 1 && c.frame_key_(16) == K1,
        "listed lamps stay on key 1 after rotation starts");
  CHECK(c.light_kvno(50) == 1 && c.light_kvno(1) == 1 && c.light_kvno(255) == 1,
        "IDs with no key number are on the base key 1, not the active key");
  CHECK(c.frame_key_(0) == K2, "group/broadcast frames (light 0) use the active key");

  c.set_light_kvno({16}, 2);
  CHECK(c.light_kvno(16) == 2 && c.frame_key_(16) == K2, "light 16 moved to key 2");
  CHECK(c.light_kvno(17) == 1, "light 17 still on key 1");

  // Refusals.
  c.set_key(3, "a1b2c3d4", false);
  CHECK(c.key_slot_(3) == nullptr, "a key is never stored twice under two numbers");
  c.set_key(1, "01020304", false);
  CHECK(c.key_slot_(1)->key == K1, "a number never changes meaning");
  c.set_key(0, "01020304", false);
  CHECK(c.key_slot_(0) == nullptr, "key number 0 refused");
  c.set_key(3, "0102030", false);
  CHECK(c.key_slot_(3) == nullptr, "short key refused");
  c.set_light_kvno({18}, 9);
  CHECK(c.light_kvno(18) == 1, "cannot assign an unknown key");
  c.forget_key(2);
  CHECK(c.key_slot_(2) != nullptr, "the active key cannot be forgotten");
  c.forget_key(1);
  CHECK(c.key_slot_(1) != nullptr, "a key still used by a light is kept");

  auto groups = c.ids_by_kvno_({16, 17, 18});
  CHECK(groups.size() == 2 && groups[0].first == 2 && groups[0].second == std::vector<uint8_t>({16}) &&
            groups[1].first == 1 && groups[1].second == std::vector<uint8_t>({17, 18}),
        "multi-light send splits: active key group first");

  // Status query: exactly one frame per key, each under the key of the lights it names.
  c.clear_queue();
  c.query_state({16, 17}, 0);
  auto q = queued(c, FastconController::TARGET_QUERY);
  CHECK(q.size() == 2, "query per key queued: exactly 2 frames for 2 keys");
  if (q.size() == 2) {
    Decoded d0, d1;
    CHECK(key_of(q[0], &d0) == 2 && d0.payload[4] == 16 && d0.payload[5] == 0x01, "first query: light 16, key 2");
    CHECK(key_of(q[1], &d1) == 1 && d1.payload[4] == 17 && d1.payload[5] == 0x01, "second query: light 17, key 1");
  }
  CHECK(c.query_frames_.size() == 2, "both query frames open the quiet window");
  // "All lamps": one query under every stored key.
  c.clear_queue();
  c.query_state({}, 0);
  q = queued(c, FastconController::TARGET_QUERY);
  CHECK(q.size() == 2 && key_of(q[0]) == 2 && key_of(q[1]) == 1, "query of all lamps: one per key, active first");

  // Batch and temporary-group diagnostics split by key too.
  c.clear_queue();
  c.batch_command({16, 17, 18}, "80");
  q = queued(c, FastconController::TARGET_BATCH);
  CHECK(q.size() == 2, "batch: one frame per key");
  if (q.size() == 2) {
    Decoded d0, d1;
    CHECK(key_of(q[0], &d0) == 2 && d0.payload[2] == 16 && d0.payload[3] == 0, "batch under key 2: light 16 only");
    CHECK(key_of(q[1], &d1) == 1 && d1.payload[2] == 17 && d1.payload[3] == 18, "batch under key 1: 17 and 18");
  }
  c.clear_queue();
  c.temp_group_command({16, 17}, "80", 43169);
  q = queued(c, FastconController::TARGET_TEMP_GROUP);
  CHECK(q.size() == 4 && key_of(q[0]) == 2 && key_of(q[1]) == 2 && key_of(q[2]) == 1 && key_of(q[3]) == 1,
        "temp group: selector + control per key");
  c.clear_queue();

  // Scopes nest: the inner one restores the outer key, the outer one restores none.
  {
    FastconController::SendKeyScope outer(&c, &K3);
    {
      FastconController::SendKeyScope inner(&c, &K1);
      CHECK(c.frame_key_(16) == K1, "inner scope key");
    }
    CHECK(c.send_key_ == &K3 && c.frame_key_(16) == K3, "inner scope restores the outer key");
  }
  CHECK(c.send_key_ == nullptr && c.frame_key_(16) == K2, "scope restores per-light keys");

  auto body = c.diag_body_(5, std::vector<uint8_t>(12, 0));
  CHECK(((body[2] ^ DEFAULT_ENCRYPT_KEY[2]) == K2[3]), "unscoped long frames use the active key");

  // Heartbeats from lamps on either key are recognised.
  c.pairing_heard_ = {};
  auto hb1 = heartbeat(K1, 17), hb2 = heartbeat(K2, 16), hb3 = heartbeat(K3, 5);
  c.pairing_handle_frame_(hb1.data(), hb1.size(), false);
  c.pairing_handle_frame_(hb2.data(), hb2.size(), false);
  c.pairing_handle_frame_(hb3.data(), hb3.size(), false);
  CHECK(c.pairing_heard_.heartbeats == 2 && c.pairing_heard_.other_mesh == 1,
        "heartbeats on keys 1 and 2 counted, foreign key not");

  // Replies with a valid checksum decode under the light's key.
  uint16_t got = 0;
  c.add_on_reply_callback([&](uint16_t a, uint8_t, const std::vector<uint8_t> &) { got = a; });
  auto r1 = reply(K1, 17);
  c.pairing_handle_frame_(r1.data(), r1.size(), true);
  CHECK(got == 17, "reply from a light on the old key decoded");
  auto r2 = reply(K2, 16);
  c.pairing_handle_frame_(r2.data(), r2.size(), true);
  CHECK(got == 16, "reply from a light on the new key decoded");

  // Finish: once the listed lamps moved, the old key can go (no loop over all 255 IDs needed).
  c.set_light_kvno({17, 18}, 2);
  c.forget_key(1);
  CHECK(c.key_slot_(1) == nullptr, "old key forgotten once the listed lamps moved");

  const std::string sig = c.key_ring_signature();
  CHECK(sig.find("active=2 keys=2") == 0, "signature lists numbers only");
  CHECK(sig.find("a1") == std::string::npos && sig.find("d4") == std::string::npos, "no key bytes in the signature");

  for (int k = 3; k <= 5; k++) c.set_key(k, std::string("0") + std::to_string(k) + "0a0b0c", false);
  c.set_key(6, "0f0e0d0c", false);
  CHECK(c.key_ring_.size() == FastconController::KEY_SLOTS, "at most 4 keys stored");
}

static void test_pairing_active_key() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps("20\t0\t43169\tRe-paired");
  c.set_key(2, "a1b2c3d4", true);
  CHECK(c.light_kvno(20) == 1, "light 20 on key 1 before re-pairing");
  g_now = 5000;
  c.start_pairing({20}, 60, "");
  CHECK(!c.pairing_, "two keys, no lamp named, light 20 in the lamp list: refused");
  c.pair_device(20, 60, "deadbeef0002", true);  // light 20 is a lamp already: force
  const Key lamp_key = {0x5a, 0x6b, 0x7c, 0x8d};
  std::vector<uint8_t> ans = {0x10, 0x05, 0x00, 0x00, 0xde, 0xad, 0xbe, 0xef, 0x00, 0x02, 0x2a, 0xa8};
  ans.insert(ans.end(), lamp_key.begin(), lamp_key.end());
  for (int i = 0; i < 4; i++) ans[i] ^= DEFAULT_ENCRYPT_KEY[i];
  c.pairing_handle_frame_(ans.data(), ans.size(), false);
  CHECK(c.pairing_lamps_.size() == 1 && c.pairing_lamps_[0].light_id == 20, "lamp offered light 20");
  c.pairing_loop_(g_now);
  auto replies = queued(c, FastconController::TARGET_PAIRING + 0x100 + 20);
  CHECK(replies.size() == 1, "pairing reply queued");
  if (!replies.empty()) {
    bool lf = false;
    auto d = decode(to_body(replies[0], lf), lamp_key);
    CHECK(d.checksum_ok && d.type == 2, "reply under the lamp's key");
    CHECK(d.payload.size() >= 12 && Key({d.payload[8], d.payload[9], d.payload[10], d.payload[11]}) == K2,
          "pairing writes the ACTIVE key, not the key light 20 was listed on");
  }

  // A heartbeat from light 20 under the old key does not confirm the pairing: it never got that key.
  c.keys_dirty_ = false;
  auto old_hb = heartbeat(K1, 20);
  c.pairing_handle_frame_(old_hb.data(), old_hb.size(), false);
  CHECK(c.pairing_lamps_[0].state == FastconController::PairingLamp::State::OFFERED,
        "heartbeat under an older key leaves the lamp waiting");
  CHECK(c.light_kvno(20) == 1 && !c.keys_dirty_, "still listed on key 1");
  auto new_hb = heartbeat(K2, 20);
  c.pairing_handle_frame_(new_hb.data(), new_hb.size(), false);
  CHECK(c.pairing_lamps_[0].state == FastconController::PairingLamp::State::OK, "heartbeat under the active key: ok");
  CHECK(c.light_kvno_[20] == 2 && c.light_kvno(20) == 2, "a paired lamp is on the active key, by number");
  CHECK(c.keys_dirty_, "pairing result is stored");
  c.stop_pairing();
}

static void test_mixed_key_group() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_repeats(3);
  c.set_group_selects(1);  // no extra selectors after a start (group_light_test covers them)
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);
  c.set_light_kvno({16}, 2);  // 16 on key 2, 17 on key 1
  sent.clear();
  g_now = 100000;
  c.lamp_set({16, 17}, true, 100, 255, 0, 0, -1, -1);
  run(c, 3000);
  // One temp group per key: selector + power + colour each, and every key group repeated `repeats` times.
  int sel[3] = {0, 0, 0}, total = 0;
  for (auto &rf : sent) {
    Decoded d;
    bool lf = false;
    const int k = key_of(rf, &d, &lf);
    total++;
    if (k && lf && d.payload[0] == 0x45) {
      sel[k - 1]++;
      if (k == 2) CHECK(d.payload[2] == 16 && d.payload[5] == 0x01, "key 2 group selects light 16");
      if (k == 1) CHECK(d.payload[2] == 17 && d.payload[5] == 0x01, "key 1 group selects light 17");
    }
  }
  CHECK(sel[0] == 3 && sel[1] == 3, "every key group gets the full repeats (3 rounds each)");
  CHECK(total == 18, "2 key groups x 3 packets x 3 rounds");

  // Slider drag: a newer state before the old one went out. The old submission keeps its selectors and power
  // commands, never its stale colour.
  c.lamp_set({16, 17}, false, -1, -1, -1, -1, -1, -1);
  run(c, 1000);
  sent.clear();
  c.lamp_set({16, 17}, true, 100, 255, 0, 0, -1, -1);  // power + colour at brightness 100 (head 0xb2)
  c.loop();                                               // first packet (key 2 selector) goes out
  c.lamp_set({16, 17}, true, 200, 255, 0, 0, -1, -1);  // brightness 200 (head 0xe4) before the rest went out
  run(c, 3000);
  int stale = 0, fresh = 0, power = 0;
  for (auto &rf : sent) {
    Decoded d;
    bool lf = false;
    if (!key_of(rf, &d, &lf) || lf || (d.payload[0] & 0x0f) != 3) continue;
    if (d.payload[4] == 0xb2) stale++;
    if (d.payload[4] == 0xe4) fresh++;
    if (d.payload[4] == 0x80) power++;
  }
  CHECK(stale == 0, "a superseded colour is never sent");
  CHECK(fresh == 6, "the new colour goes to both key groups, 3 rounds each");
  CHECK(power == 2, "both key groups' power commands still go out once");
}

static void test_replies() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);  // 16, 17, 18 on key 1
  c.set_key(3, "01020304", false);
  c.set_light_kvno({16}, 2);
  uint16_t got = 0;
  int calls = 0;
  c.add_on_reply_callback([&](uint16_t a, uint8_t, const std::vector<uint8_t> &) { got = a; calls++; });
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  g_now = 200000;

  // Weak (no checksum) replies need an outstanding query from that light under that key.
  feed(reply(K1, 17, false));
  CHECK(calls == 0, "weak reply nobody asked for: dropped");
  c.verify_key({17}, 3, 0);  // light 17 is listed on key 1; ask it under key 3
  feed(reply(K3, 17, false));
  CHECK(calls == 1 && got == 17, "verify_key: light listed on key 1 answering under key 3 accepted");
  feed(reply(K2, 17, false));
  CHECK(calls == 1, "weak reply under a key the light was not asked under: dropped");
  feed(reply(K1, 17, false));
  CHECK(calls == 1, "weak reply under its listed key, not asked under it: dropped");
  feed(reply(K3, 18, false));
  CHECK(calls == 1, "weak reply from a light that was not asked: dropped");

  // "All lamps" query: vouches for listed lamps only, under each key.
  c.query_state({}, 0);
  feed(reply(K1, 18, false));
  CHECK(calls == 2 && got == 18, "all-lamps query: listed lamp's weak reply accepted");
  feed(reply(K1, 99, false));
  CHECK(calls == 2, "all-lamps query: an unlisted light's weak reply dropped");
  c.verify_key({99}, 1, 0);
  feed(reply(K1, 99, false));
  CHECK(calls == 3 && got == 99, "an unlisted light asked by ID: accepted");
  feed(reply(K1, 18, false, 0x07));
  feed(reply(K1, 18, false, 0x00, 5));
  CHECK(calls == 3, "weak replies with p[1] != 0 or an unknown kind: dropped");

  // Checksummed replies must be well formed too.
  feed(reply(K1, 18, true, 0x47));
  feed(reply(K1, 18, true, 0x00, 5));
  CHECK(calls == 3, "checksummed replies with p[1] above 63 or an unknown kind: dropped");

  // Queries expire.
  g_now += FastconController::OUTSTANDING_MS + 1;
  feed(reply(K3, 17, false));
  feed(reply(K1, 18, false));
  CHECK(calls == 3, "weak replies after the query expired: dropped");

  // When a checksum passes under two keys, the key the light is listed on wins. Keys 1 and 4 share bytes 1 and 2,
  // so p[1] and the kind match under both; the padding is searched until both checksums agree.
  c.forget_key(3);
  const Key K4 = {0x55, 0x22, 0x33, 0x66};
  c.set_key(4, "55223366", false);
  const uint8_t a1 = 0x10;              // under key 1: light 16 (listed on key 2)
  const uint8_t a4 = a1 ^ 0x11 ^ 0x55;  // under key 4: light 0x54 = 84
  c.set_light_kvno({84}, 4);
  std::vector<uint8_t> f;
  uint32_t lcg = 12345;
  bool found = false;
  for (int tries = 0; tries < 200000 && !found; tries++) {
    std::vector<uint8_t> p = {a1, 0x00, 0x60, 0x7f, 0, 0, 0xff, 0, 0};
    p.resize(18, 0);
    for (int i = 9; i < 18; i++) { lcg = lcg * 1103515245u + 12345u; p[i] = static_cast<uint8_t>(lcg >> 16); }
    f = reply_frame(K1, p, true);
    uint8_t s4 = 0;
    for (int i = 0; i < 3; i++) s4 += f[i] ^ DEFAULT_ENCRYPT_KEY[i];
    for (int i = 0; i < 18; i++) s4 += f[4 + i] ^ K4[i & 3];
    found = s4 == (f[3] ^ DEFAULT_ENCRYPT_KEY[3]);
  }
  CHECK(found, "test frame valid under keys 1 and 4");
  feed(f);
  CHECK(calls == 4 && got == a4, "checksum under two keys: the light's listed key wins");
}

static void test_flash() {
  g_flash().clear();
  g_now = 300000;
  FastconController a;
  a.set_mesh_key(K1);
  a.setup();
  a.set_lamps(LAMPS);
  a.set_key(2, "a1b2c3d4", true);
  a.set_light_kvno({16}, 2);
  a.loop();
  CHECK(!g_flash().empty(), "ring stored after a change");
  const std::string sig_a = a.key_ring_signature();

  FastconController b;  // reboot, no Home Assistant
  b.set_mesh_key(K1);
  b.setup();
  CHECK(b.active_kvno() == 2 && b.mesh_key_ == K2, "active key restored");
  CHECK(b.light_kvno(16) == 2 && b.light_kvno(17) == 1 && b.light_kvno(50) == 1, "per-light keys restored");
  CHECK(b.key_ring_signature() == sig_a, "same ring after reboot");
  CHECK(b.frame_key_(17) == K1, "a lamp still on key 1 is reached after reboot");

  // Rate limit: once the quick writes are used up, a change within 5 s is written later.
  g_now += 1000;
  a.keys_burst_ = 0;
  a.set_light_kvno({17}, 2);
  a.loop();
  FastconController early;
  early.set_mesh_key(K1);
  early.setup();
  CHECK(early.light_kvno(17) == 1, "no second write within 5 s");
  g_now += 5000;
  a.loop();
  FastconController late;
  late.set_mesh_key(K1);
  late.setup();
  CHECK(late.light_kvno(17) == 2, "the change is written once 5 s passed");

  // A new YAML key wins over the stored ring.
  FastconController y;
  y.set_mesh_key(K3);
  y.setup();
  CHECK(y.active_kvno() == 1 && y.mesh_key_ == K3 && y.key_ring_.size() == 1, "YAML key changed: stored ring ignored");

  // Unless the ring had it already: then it keeps its number and its lights, and only it stays.
  const auto before = g_flash();
  for (int boot = 0; boot < 2; boot++) {
    FastconController n;
    n.set_mesh_key(K2);
    n.setup();
    CHECK(n.active_kvno() == 2 && n.base_kvno() == 2 && n.mesh_key_ == K2 && n.key_ring_.size() == 1, "new YAML key keeps its number");
    CHECK(n.light_kvno_[16] == 2 && n.light_kvno_[18] == 0 && n.frame_key_(16) == K2 && n.frame_key_(18) == K2,
          "its lights stay on it, a light without a number follows the YAML");
    CHECK(n.dropped_kvno(0) == (boot == 0 ? 1 : 0) && n.dropped_kvno(16) == 0, "the dropped base key is named once");
    g_now += 10000;
    n.loop();
    n.set_key(1, "01020304", false);
    CHECK(!n.has_key(1), "the number of the dropped key stays unused");
    n.set_key(3, "01020304", false);
    CHECK(n.has_key(3), "and a further key can come");
  }
  g_flash() = before;

  // A damaged copy is ignored.
  for (auto &e : g_flash()) e.second[10] ^= 0x01;
  FastconController d;
  d.set_mesh_key(K1);
  d.setup();
  CHECK(d.active_kvno() == 1 && d.key_ring_.size() == 1, "damaged copy (CRC) ignored");
}

// Answer of a lamp in pairing mode (old protocol, 16 bytes): device ID, type 43169, its own key.
static std::vector<uint8_t> answer(const std::array<uint8_t, 6> &did, const Key &lamp_key) {
  std::vector<uint8_t> a = {0x10, 0x05, 0x00, 0x00};
  a.insert(a.end(), did.begin(), did.end());
  a.push_back(0xa1);
  a.push_back(0xa8);
  a.insert(a.end(), lamp_key.begin(), lamp_key.end());
  for (int i = 0; i < 4; i++) a[i] ^= DEFAULT_ENCRYPT_KEY[i];
  return a;
}

static int log_count(const std::string &needle) {
  int n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}

// A2/A8: with two keys, pairing names the lamp; light IDs in use are refused unless forced.
static void test_pairing_guards() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  g_now = 400000;
  c.start_pairing({16}, 60, "");
  CHECK(!c.pairing_, "light 16 is in the lamp list: refused");
  c.start_pairing({30}, 60, "");
  CHECK(c.pairing_, "one key, a free ID: pairing as before (the add-on's call)");
  c.clear_pairing();

  c.set_key(2, "a1b2c3d4", true);
  c.start_pairing({30}, 60, "");
  CHECK(!c.pairing_, "two keys and no list: refused (a lamp on key 1 answering would be moved)");
  c.start_pairing({30}, 60, "aabbccddeeff");
  CHECK(c.pairing_ && c.pairing_only_.empty(), "two keys with the known lamps listed: allowed");
  c.clear_pairing();
  c.start_pairing({}, 60, "");
  CHECK(c.pairing_, "no light IDs (nothing can be offered): allowed");
  c.clear_pairing();

  // A8: an ID pinned to another key is refused; one pinned to the active key is not.
  c.set_light_kvno({40}, 1);
  c.set_light_kvno({41}, 2);
  c.start_pairing({40}, 60, "aabbccddeeff");
  CHECK(!c.pairing_, "light 40 is on key 1 (not active): refused");
  c.start_pairing({41}, 60, "aabbccddeeff");
  CHECK(c.pairing_, "light 41 is on the active key: allowed");
  // A refused call leaves a running session alone.
  c.start_pairing({16}, 60, "aabbccddeeff");
  CHECK(c.pairing_ && c.pairing_free_ids_.size() == 1 && c.pairing_free_ids_[0] == 41, "refusal changes nothing");
  c.clear_pairing();

  c.pair_device(16, 60, "be284a00a016", false);
  CHECK(!c.pairing_, "pair_device on a listed lamp without force: refused");
  c.pair_device(16, 60, "be284a00a01", true);
  c.pair_device(16, 60, "be284a00a016,112233445566", true);
  c.pair_device(16, 60, "be284a00a01g", true);
  c.pair_device(0, 60, "be284a00a016", true);
  CHECK(!c.pairing_, "pair_device needs exactly one 12-digit device ID and a light ID 1..255");
  c.start_pairing({30}, 60, "", "be284a00a016,bad");
  CHECK(!c.pairing_, "an allow-list with a bad entry is refused, not shortened");

  g_log().clear();
  c.pair_device(16, 60, "BE284A00A016", true);
  CHECK(c.pairing_ && c.pairing_only_.size() == 1, "pair_device: forced, one lamp allowed");
  const Key lamp_key = {0x5a, 0x6b, 0x7c, 0x8d};
  auto other = answer({0x11, 0x22, 0x33, 0x44, 0x55, 0x66}, lamp_key);
  c.pairing_handle_frame_(other.data(), other.size(), false);
  c.pairing_handle_frame_(other.data(), other.size(), false);
  CHECK(c.pairing_lamps_.empty(), "another lamp answering is never offered an ID or the key");
  CHECK(log_count("Found lamp 112233445566, type 43169 -> ignored") == 1, "an ignored lamp is logged once");
  auto mine = answer({0xbe, 0x28, 0x4a, 0x00, 0xa0, 0x16}, lamp_key);
  c.pairing_handle_frame_(mine.data(), mine.size(), false);
  CHECK(c.pairing_lamps_.size() == 1 && c.pairing_lamps_[0].light_id == 16, "the named lamp is offered light 16");
  CHECK(log_count("Found lamp be284a00a016, type 43169 -> pairing") == 1, "the found-lamp line is kept");
  CHECK(log_count("light class: RGBW (color + white)") == 1, "the lamp's light class is logged from its type");
  c.pairing_loop_(g_now);
  auto replies = queued(c, FastconController::TARGET_PAIRING + 0x100 + 16);
  CHECK(replies.size() == 1, "one reply, to the named lamp");
  if (!replies.empty()) {
    bool lf = false;
    auto d = decode(to_body(replies[0], lf), lamp_key);
    CHECK(d.payload.size() >= 12 && Key({d.payload[8], d.payload[9], d.payload[10], d.payload[11]}) == K2,
          "it gets the active key (2)");
  }
  auto hb = heartbeat(K2, 16);
  c.pairing_handle_frame_(hb.data(), hb.size(), false);
  CHECK(c.pairing_lamps_.size() == 1 && c.pairing_lamps_[0].state == FastconController::PairingLamp::State::OK,
        "paired");
  CHECK(c.light_kvno(16) == 2 && c.light_kvno(17) == 1 && c.light_kvno(18) == 1, "only light 16 moved to key 2");
  c.use_key(1);
  CHECK(c.light_kvno(16) == 2, "the paired lamp stays on key 2 after switching back (explicit number)");
  c.clear_pairing();
}

// A3/A7 + review: which key a light ID uses. Explicit number (pairing here, set_light_kvno) or else the base key
// (lowest stored number); switching the active key never moves or pins a lamp.
static void test_switch_rule() {
  g_flash().clear();
  g_now = 500000;
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_lamps(LAMPS);
  c.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);  // commanded but not in the list
  c.set_key(2, "a1b2c3d4", true);
  CHECK(c.light_kvno(16) == 1 && c.light_kvno(60) == 1, "listed and commanded lights stay on key 1");
  CHECK(c.light_kvno(61) == 1, "a light the bridge never knew is on the base key 1, not the new active key");
  CHECK(c.light_kvno_[16] == 0 && c.light_kvno_[60] == 0, "a switch pins nothing");
  c.set_lamps(std::string(LAMPS) + "\n70\t0\t43169\tD");
  CHECK(c.light_kvno(70) == 1 && c.light_kvno_[70] == 0, "a lamp added to the list after the switch is on key 1");

  // A7: an assignment to the active key is an explicit number.
  c.set_light_kvno({71}, 2);
  CHECK(c.light_kvno_[71] == 2, "set_light_kvno stores the number, also for the active key");
  c.use_key(9);
  CHECK(c.active_kvno() == 2, "use_key of a key that is not stored: refused");
  c.use_key(1);
  CHECK(c.active_kvno() == 1 && c.mesh_key_ == K1, "use_key switches back without key material");
  CHECK(c.light_kvno(71) == 2 && c.light_kvno(16) == 1, "an assigned light stays on key 2, the others on key 1");
}

// Review Medium x2: whatever the order of switches, a lamp listed later with no key number is on the base key.
static void test_switch_back_new_lamp() {
  // 1 -> 2 (lamp 16 paired on 2) -> 1, then list a lamp.
  g_flash().clear();
  g_now = 600000;
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);
  c.set_light_kvno({16}, 2);  // as a pairing on key 2 would
  c.use_key(1);
  c.set_lamps(std::string(LAMPS) + "\n80\t0\t43169\tG");
  CHECK(c.light_kvno(80) == 1 && c.light_kvno_[80] == 0, "1->2->1: the new lamp is on key 1, not pinned to 2");
  CHECK(key_of(c.lamp_frame(80, {0x80})) == 1, "its commands go out under key 1");

  // -> 2 (pair lamp 17), list lamp 90 while key 2 is active, -> 1: lamp 90 must end on key 1.
  c.use_key(2);
  c.set_light_kvno({17}, 2);
  c.set_lamps(std::string(LAMPS) + "\n80\t0\t43169\tG\n90\t0\t43169\tI");
  CHECK(c.light_kvno(90) == 1, "lamp listed while key 2 is active is on key 1");
  c.use_key(1);
  CHECK(c.light_kvno(90) == 1 && c.light_kvno_[90] == 0, "1->2->1->2->1: lamp 90 ends on key 1");
  CHECK(c.light_kvno(16) == 2 && c.light_kvno(17) == 2 && c.light_kvno(18) == 1, "paired lamps on 2, the rest on 1");

  // Reboot: explicit numbers and the base rule survive; the old 'previous key' byte is ignored.
  g_now += 10000;
  c.loop();
  FastconController b;
  b.set_mesh_key(K1);
  b.setup();
  b.set_lamps(std::string(LAMPS) + "\n80\t0\t43169\tG\n90\t0\t43169\tI\n91\t0\t43169\tJ");
  CHECK(b.active_kvno() == 1 && b.light_kvno(16) == 2 && b.light_kvno(90) == 1 && b.light_kvno(91) == 1,
        "after a reboot too");
}

// 1 -> 2 -> 3: a lamp listed later is on the base key 1 (not the key left, 2); a pairing on 3 pins to 3.
static void test_three_keys() {
  g_flash().clear();
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);
  c.set_key(3, "0badf00d", true);
  c.set_lamps(std::string(LAMPS) + "\n70\t0\t43169\tD");
  CHECK(c.light_kvno(70) == 1, "1->2->3: newly listed lamp on base key 1");
  c.set_light_kvno({18}, 3);
  CHECK(c.light_kvno(18) == 3 && c.light_kvno(16) == 1, "a lamp moved to key 3 uses 3, the others 1");
  // A new key numbered below the base would silently move every unpinned lamp: refused.
  FastconController d;
  d.set_mesh_key(K1);
  d.set_mesh_key_kvno(5);
  d.setup();
  d.set_key(4, "a1b2c3d4", false);
  CHECK(d.key_slot_(4) == nullptr && d.light_kvno(16) == 5, "a new key below the base key is refused");
}

// Forgetting the base key: refused while a listed lamp has no other key number; afterwards IDs with no key number
// follow the next-lowest key (logged).
static void test_forget_base() {
  g_flash().clear();
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);
  c.set_light_kvno({16}, 2);
  c.forget_key(1);
  CHECK(c.key_slot_(1) != nullptr, "refused while listed lamps 17, 18 are on the base key");
  c.set_light_kvno({17, 18}, 2);
  c.forget_key(1);
  CHECK(c.key_slot_(1) == nullptr, "forgotten once every listed lamp has another key number");
  CHECK(log_count("Key 1 was the base key: light IDs with no key number now use the next-lowest key") == 1,
        "the move of unpinned IDs is logged");
  CHECK(c.light_kvno(60) == 2, "an unlisted ID now follows key 2");
}

// Review M1: a commanded (unlisted) lamp with no key number is on the base key; pairing its ID on another active
// key would silently move it and give a second lamp that ID. Refused unless forced.
static void test_pairing_known_lamp() {
  g_flash().clear();
  g_now = 700000;
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_lamps(LAMPS);
  c.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);  // commanded, not listed
  c.set_key(2, "a1b2c3d4", true);
  c.pair_device(60, 60, "deadbeef0002", false);
  CHECK(!c.pairing_, "pair_device on a commanded lamp on the base key 1 (active 2): refused");
  CHECK(log_count("Pairing refused: light 60 is in the lamp list or on key 1") >= 1, "refusal names key 1");
  CHECK(c.light_kvno_[60] == 0 && c.light_kvno(60) == 1, "lamp 60 not moved");
  c.pair_device(61, 60, "deadbeef0002", false);
  CHECK(c.pairing_, "an ID the bridge never knew: allowed");
  c.clear_pairing();
  c.pair_device(60, 60, "deadbeef0002", true);
  CHECK(c.pairing_, "force still re-pairs it");
  c.clear_pairing();
  c.use_key(1);
  c.pair_device(60, 60, "deadbeef0002", false);
  CHECK(c.pairing_, "same lamp while its key (1) is active: allowed");
  c.clear_pairing();

  // forget_key of the base key: a commanded lamp with no number blocks it too.
  c.use_key(2);
  c.set_light_kvno({16, 17, 18}, 2);
  c.forget_key(1);
  CHECK(c.key_slot_(1) != nullptr, "base key kept while commanded lamp 60 has no other number");
  CHECK(log_count("known light 60 has no other key number") >= 1, "refusal names light 60");
  c.set_light_kvno({60}, 2);
  c.forget_key(1);
  CHECK(c.key_slot_(1) == nullptr, "forgotten once lamp 60 has a number");
}

// Review L3: forgetting the base key with no lamp known is allowed and logged.
static void test_forget_base_empty() {
  g_flash().clear();
  g_log().clear();
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_key(2, "a1b2c3d4", true);
  c.forget_key(1);
  CHECK(c.key_slot_(1) == nullptr && c.light_kvno(5) == 2, "no lamps: base key forgotten, IDs follow key 2");
  CHECK(log_count("Key 1 was the base key") == 1, "logged");
}

static uint32_t blob_crc(const std::vector<uint8_t> &b, size_t len) {
  uint32_t crc = 0xffffffff;
  for (size_t i = 0; i < len; i++) {
    crc ^= b[i];
    for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
  }
  return ~crc;
}

// Finds the stored key ring (288 bytes) and lets `edit` change it; the CRC is recomputed. False if not found or
// the CRC layout is not what this test assumes.
static bool edit_stored_ring(const std::function<void(std::vector<uint8_t> &)> &edit) {
  for (auto &e : g_flash()) {
    auto &b = e.second;
    if (b.size() != 288)
      continue;
    uint32_t stored;
    memcpy(&stored, &b[284], 4);
    if (blob_crc(b, 284) != stored)
      return false;
    edit(b);
    const uint32_t crc = blob_crc(b, 284);
    memcpy(&b[284], &crc, 4);
    return true;
  }
  return false;
}

// Review L2/L4: rings written by older builds load.
static void test_older_ring() {
  g_flash().clear();
  g_now = 800000;
  {
    FastconController a;
    a.set_mesh_key(K1);
    a.setup();
    a.set_lamps(LAMPS);
    a.set_key(2, "a1b2c3d4", true);
    a.set_light_kvno({16}, 2);
    g_now += 10000;
    a.loop();
  }
  CHECK(edit_stored_ring([](std::vector<uint8_t> &b) { b[28] = 2; }), "stored ring found, byte 0 set to 2");
  FastconController b;
  b.set_mesh_key(K1);
  b.setup();
  CHECK(b.active_kvno() == 2 && b.light_kvno(16) == 2 && b.light_kvno(17) == 1,
        "older ring with the previous-key byte loads; the byte is ignored");

  // L4: a stored key numbered below mesh_key_kvno (allowed by older builds) loads, with a warning.
  g_flash().clear();
  g_log().clear();
  g_now += 100000;
  {
    FastconController a;
    a.set_mesh_key(K1);
    a.set_mesh_key_kvno(3);
    a.setup();
    a.set_key(4, "a1b2c3d4", false);
    g_now += 10000;
    a.loop();
  }
  CHECK(edit_stored_ring([](std::vector<uint8_t> &b) {
          for (int i = 0; i < 4; i++)
            if (b[8 + 5 * i] == 4) b[8 + 5 * i] = 1;
        }),
        "stored ring found, key 4 renumbered 1");
  FastconController d;
  d.set_mesh_key(K1);
  d.set_mesh_key_kvno(3);
  d.setup();
  CHECK(d.key_slot_(1) != nullptr && d.active_kvno() == 3 && d.light_kvno(16) == 1, "older ring loads");
  CHECK(log_count("Stored key 1 is numbered below mesh_key_kvno 3") == 1, "warned");
}

// Test gap: a lamp left on key 1 still gets key-1 frames after key 2 is made active (single-lamp and SDK).
static void test_per_light_frames() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", true);
  CHECK(key_of(c.lamp_frame(51, {0x80})) == 1, "an unknown light with no key number: the base key 1");
  c.set_light_kvno({50}, 2);  // as a pairing on key 2 would
  CHECK(key_of(c.lamp_frame(16, {0x80})) == 1, "single-lamp command to light 16 (key 1) under key 1");
  CHECK(key_of(c.lamp_frame(50, {0x80})) == 2, "single-lamp command to light 50 (paired on key 2) under key 2");
  c.clear_queue();
  c.effect({16}, "rgb_jump", "", 51, false);
  c.effect({50}, "rgb_jump", "", 51, false);
  c.alexa_query({17}, 0);
  std::vector<int> keys;
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      for (auto &p : sub.packets) keys.push_back(key_of(p.data));
  CHECK(keys == std::vector<int>({1, 2, 1}), "SDK effect/query frames use each light's key");
}

// A4: group and whole-mesh SDK commands go out under every key a light is on.
static void test_group_sdk_keys() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  auto frames = [&]() {
    std::vector<int> keys;
    for (auto &slot : c.queue_.slots_)
      for (auto &sub : slot.submissions)
        for (auto &p : sub.packets) keys.push_back(key_of(p.data));
    c.clear_queue();
    return keys;
  };
  c.music(1, 10, 255, 0, 0);
  CHECK(frames() == std::vector<int>({1}), "one key: one frame");
  c.set_key(2, "a1b2c3d4", true);  // 16, 17, 18 stay on key 1
  c.set_key(3, "01020304", false);  // stored, no light on it
  c.music(1, 10, 255, 0, 0);
  CHECK(frames() == std::vector<int>({2, 1}), "music: active key, then key 1 (lights on it); not key 3");
  c.effect_group(3, "rgb_jump", "", 51, false);
  CHECK(frames() == std::vector<int>({2, 1}), "effect_group under both keys");
  c.room_scene_run(5);
  CHECK(frames() == std::vector<int>({2, 1}), "room_scene_run under both keys");
  c.set_allow_persistent_commands(true);
  c.time_sync_raw("01020304050607");
  CHECK(frames() == std::vector<int>({2, 1}), "time_sync_raw under both keys");
  c.effect({16, 17}, "rgb_jump", "", 51, false);
  CHECK(frames() == std::vector<int>({1, 1}), "per-light commands still one frame each, under the light's key");
}

// A6: a failed flash write is retried, spaced like normal writes.
static void test_flash_retry() {
  g_flash().clear();
  g_now = 600000;
  FastconController c;
  c.set_mesh_key(K1);
  c.setup();
  c.set_key(2, "a1b2c3d4", false);
  g_flash_fail() = true;
  g_flash_saves() = 0;
  c.loop();
  CHECK(g_flash_saves() == 1 && c.keys_dirty_, "failed write: still dirty");
  for (int i = 0; i < 1000; i++) { g_now++; c.loop(); }
  CHECK(g_flash_saves() == 1, "no retry within 5 s (no spinning)");
  g_flash_fail() = false;
  g_now += 5000;
  c.loop();
  CHECK(g_flash_saves() == 2 && !c.keys_dirty_, "retried once 5 s passed, then clean");
  FastconController b;
  b.set_mesh_key(K1);
  b.setup();
  CHECK(b.key_slot_(2) != nullptr, "the retried write holds the ring");
}

// Review L5: a lamp commanded but not listed stays "known" across a reboot (the known-ID bitmap is stored with the
// ring), so pairing its ID on another active key and forgetting its base key stay refused.
static void reboot_into(FastconController &b) {
  b.set_mesh_key(K1);
  b.setup();
  b.set_lamps(LAMPS);
}
static void test_known_reboot() {
  g_flash().clear();
  g_log().clear();
  g_now = 900000;
  {
    FastconController a;
    reboot_into(a);
    a.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);  // commanded, not listed
    a.set_key(2, "a1b2c3d4", true);
    g_now += 10000;
    a.loop();  // save
  }
  FastconController b;  // reboot
  reboot_into(b);
  CHECK(b.light_known_(60), "commanded lamp 60 still known after a reboot");
  CHECK(!b.light_known_(61), "an ID never commanded is not known");
  b.pair_device(60, 60, "deadbeef0002", false);
  CHECK(!b.pairing_, "after a reboot: pair_device on commanded lamp 60 (base key 1, active 2) refused");
  b.clear_pairing();
  b.set_light_kvno({16, 17, 18}, 2);
  b.forget_key(1);
  CHECK(b.key_slot_(1) != nullptr, "after a reboot: base key kept while commanded lamp 60 has no other number");
}

// A ring stored by an older build (no known-ID record) still loads, with no ID known from flash; commanding a lamp
// then stores the record, and it survives the next reboot.
static void test_known_older_ring() {
  g_flash().clear();
  g_now = 1000000;
  {
    FastconController a;
    reboot_into(a);
    a.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);
    a.set_key(2, "a1b2c3d4", true);
    a.set_light_kvno({16}, 2);
    g_now += 10000;
    a.loop();
  }
  // What an older build leaves in flash: the 288-byte ring only.
  for (auto it = g_flash().begin(); it != g_flash().end();)
    it = it->second.size() == 288 ? std::next(it) : g_flash().erase(it);
  CHECK(g_flash().size() == 1, "only the ring is left");
  g_flash_saves() = 0;
  {
    FastconController b;
    reboot_into(b);
    CHECK(b.active_kvno() == 2 && b.light_kvno(16) == 2 && b.light_kvno(17) == 1, "older ring loads");
    CHECK(!b.light_known_(60), "older ring: no unlisted ID is known from flash");
    g_now += 10000;
    b.loop();
    CHECK(g_flash_saves() == 0, "loading an older ring writes nothing");
    b.next_sequence_();  // the first message number is stored too (sequence_test.cpp)
    g_flash_saves() = 0;
    b.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);
    g_now += 10000;
    b.loop();
    CHECK(g_flash_saves() == 1, "the first command of an unknown ID stores the known IDs once");
  }
  FastconController c;
  reboot_into(c);
  CHECK(c.light_known_(60) && c.light_kvno(16) == 2, "known ID and ring both survive the next reboot");
}

// Flash wear: the known-ID record is written only when an ID becomes known, batched under the ring's rate limit.
static void test_known_no_write() {
  g_flash().clear();
  g_now = 1100000;
  {
    FastconController a;
    reboot_into(a);
    a.lamp_set({60, 16}, true, 100, -1, -1, -1, -1, -1);  // listed lamps are stored too once commanded
    g_now += 10000;
    a.loop();
  }
  g_flash_saves() = 0;
  FastconController b;
  reboot_into(b);
  g_now += 10000;
  b.loop();
  CHECK(g_flash_saves() == 0, "boot: nothing written");
  for (int i = 0; i < 20; i++) {
    b.lamp_set({60, 16}, i % 2 == 0, 100, -1, -1, -1, -1, -1);  // already stored
    g_now += 1000;
    b.loop();
  }
  CHECK(g_flash_saves() == 0, "commanding known IDs writes nothing");
  b.lamp_set({61}, true, 100, -1, -1, -1, -1, -1);
  b.loop();
  g_now += 100;
  b.lamp_set({62}, true, 100, -1, -1, -1, -1, -1);
  b.lamp_set({63, 61}, true, 100, -1, -1, -1, -1, -1);
  for (int i = 0; i < 20; i++) { g_now += 1000; b.loop(); }
  CHECK(g_flash_saves() == 2, "new IDs: the first at once, the next two batched 5 s later");
  const int after = g_flash_saves();
  for (int i = 0; i < 20; i++) {
    b.lamp_set({61, 62, 63}, true, 50, -1, -1, -1, -1, -1);
    g_now += 1000;
    b.loop();
  }
  CHECK(g_flash_saves() == after, "then nothing more");
  FastconController c;
  reboot_into(c);
  CHECK(c.light_known_(61) && c.light_known_(62) && c.light_known_(63) && !c.light_known_(64), "all three stored");
  // A damaged known-ID record is ignored; the ring still loads.
  for (auto &e : g_flash())
    if (e.second.size() != 288 && e.second.size() > 5) e.second[5] ^= 0x01;  // not the message number (4 bytes)
  FastconController d;
  reboot_into(d);
  CHECK(!d.light_known_(61) && !d.light_known_(60) && d.key_slot_(1) != nullptr, "damaged known record ignored");
}

// Review L1: a write that sync() fails to commit is not on flash: both records stay dirty and are written later.
static void test_known_sync_fail() {
  g_flash().clear();
  g_log().clear();
  g_now = 1200000;
  FastconController a;
  reboot_into(a);
  a.set_key(2, "a1b2c3d4", false);
  a.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);
  g_sync_fail() = true;
  a.loop();
  g_sync_fail() = false;
  CHECK(a.keys_dirty_ && a.known_dirty_, "sync failed: ring and known IDs still dirty");
  CHECK(log_count("Could not store the key ring and the known light IDs in flash") == 1, "warning names both");
  {
    FastconController b;
    reboot_into(b);
    CHECK(b.key_slot_(2) == nullptr && !b.light_known_(60), "nothing reached flash");
  }
  g_now += 5000;
  a.loop();
  CHECK(!a.keys_dirty_ && !a.known_dirty_, "written once 5 s passed");
  FastconController c;
  reboot_into(c);
  CHECK(c.key_slot_(2) != nullptr && c.light_known_(60), "both records committed on the retry");
}

// Review L2: a failed known-ID write stays dirty, is not retried within 5 s, and is written after 5 s.
static void test_known_write_retry() {
  g_flash().clear();
  numbers_rtc.state = 0;  // as after a power cut: no message number to store later
  g_log().clear();
  g_now = 1300000;
  FastconController a;
  reboot_into(a);
  a.set_key(2, "a1b2c3d4", false);
  a.loop();  // ring stored
  g_now += 10000;
  a.lamp_set({61}, true, 100, -1, -1, -1, -1, -1);  // only the known IDs are dirty
  g_flash_fail() = true;
  g_flash_saves() = 0;
  a.loop();
  CHECK(g_flash_saves() == 1 && a.known_dirty_ && !a.keys_dirty_, "failed known write: still dirty");
  CHECK(log_count("Could not store the known light IDs in flash") == 1, "warning names the known IDs only");
  for (int i = 0; i < 1000; i++) { g_now++; a.loop(); }
  CHECK(g_flash_saves() == 1, "no retry within 5 s");
  g_flash_fail() = false;
  g_now += 5000;
  a.loop();
  CHECK(g_flash_saves() == 2 && !a.known_dirty_, "retried once 5 s passed, then clean");
  FastconController b;
  reboot_into(b);
  CHECK(b.light_known_(61), "the retried write holds the ID");
}

// Review L3: an ID commanded before setup() is stored too, also when a known-ID record already exists.
static void test_known_before_setup() {
  g_flash().clear();
  g_now = 1400000;
  {
    FastconController a;
    reboot_into(a);
    a.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);
    g_now += 10000;
    a.loop();
  }
  {
    FastconController a;
    a.set_mesh_key(K1);
    a.lamp_set({70}, true, 100, -1, -1, -1, -1, -1);  // before setup
    a.setup();
    g_now += 10000;
    a.loop();
  }
  FastconController b;
  reboot_into(b);
  CHECK(b.light_known_(60) && b.light_known_(70), "ID commanded before setup kept after a reboot");
}

// Review L4: a known-ID record with another version (valid CRC) is ignored; the ring still loads.
static void test_known_wrong_version() {
  g_flash().clear();
  g_now = 1500000;
  {
    FastconController a;
    reboot_into(a);
    a.set_key(2, "a1b2c3d4", true);
    a.lamp_set({60}, true, 100, -1, -1, -1, -1, -1);
    g_now += 10000;
    a.loop();
  }
  bool edited = false;
  for (auto &e : g_flash()) {
    auto &b = e.second;
    if (b.size() != 40) continue;
    uint32_t stored;
    memcpy(&stored, &b[36], 4);
    if (blob_crc(b, 36) != stored) break;
    b[0] = 2;
    const uint32_t crc = blob_crc(b, 36);
    memcpy(&b[36], &crc, 4);
    edited = true;
  }
  CHECK(edited, "known-ID record found (40 bytes, CRC over 36), version set to 2");
  FastconController c;
  reboot_into(c);
  CHECK(!c.light_known_(60) && c.active_kvno() == 2, "other version ignored; ring loads");
}

// Review L5 (follow-up): with the ring clean, a failed sync alone keeps the known IDs dirty.
static void test_known_sync_fail_only() {
  g_flash().clear();
  g_log().clear();
  g_now = 1600000;
  FastconController a;
  reboot_into(a);
  a.set_key(2, "a1b2c3d4", false);
  a.loop();  // ring stored
  g_now += 10000;
  a.lamp_set({62}, true, 100, -1, -1, -1, -1, -1);  // only the known IDs are dirty
  CHECK(a.known_dirty_ && !a.keys_dirty_, "only the known IDs are dirty");
  g_sync_fail() = true;
  a.loop();
  g_sync_fail() = false;
  CHECK(a.known_dirty_ && !a.keys_dirty_, "sync failed: known IDs still dirty, ring clean");
  CHECK(log_count("Could not store the known light IDs in flash") == 1, "warning names the known IDs");
  g_now += 5000;
  a.loop();
  CHECK(!a.known_dirty_, "written once 5 s passed");
  FastconController b;
  reboot_into(b);
  CHECK(b.light_known_(62) && b.key_slot_(2) != nullptr, "the ID survives a reboot");
}

// A hex rendering of any 3 consecutive bytes of `f` (as %02x runs, with or without spaces) in `text`.
static bool has_frame_bytes(const std::string &text, const std::vector<uint8_t> &f) {
  char a[8], b[12];
  for (size_t i = 0; i + 2 < f.size(); i++) {
    snprintf(a, sizeof(a), "%02x%02x%02x", f[i], f[i + 1], f[i + 2]);
    snprintf(b, sizeof(b), "%02x %02x %02x", f[i], f[i + 1], f[i + 2]);
    if (text.find(a) != std::string::npos || text.find(b) != std::string::npos)
      return true;
  }
  return false;
}

// Payload byte 1 of a reply is the lamp's BRMesh group (0 = none). Heard on hardware 2026-12-22, for example
// 06 02 60 00 00 00 00 ff ff: light 6, group 2, off). Read when the checksum matches; never on the weak (no checksum) path.
static void test_reply_byte1() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", false);
  int calls = 0;
  uint16_t light = 0;
  std::vector<uint8_t> data;
  c.add_on_reply_callback([&](uint16_t a, uint8_t, const std::vector<uint8_t> &d) { calls++; light = a; data = d; });
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  g_now = 500000;
  c.pairing_heard_ = {};
  std::vector<uint8_t> seen = {0x06, 0x02, 0x60, 0, 0, 0, 0, 0xff, 0xff};
  seen.resize(18, 0);
  feed(reply_frame(K1, seen, true));
  CHECK(calls == 1 && light == 6 && data == (std::vector<uint8_t>{0, 0, 0, 0, 0xff, 0xff}), "byte1: the reply heard");
  for (uint8_t b1 : {0, 1, 3, 5, 6, 15}) {
    const int before = calls;
    feed(reply(K1, 17, true, b1));
    CHECK(calls == before + 1 && light == 17, "group: 0..15 read with a matching checksum");
    CHECK(c.reply_group(17) == b1, "group: kept per light");
  }
  CHECK(log_count("group=6") == 1, "group: value logged");
  CHECK(c.reply_group(6) == 2 && c.reply_group(5) == -1 && c.reply_group(0) == -1 && c.reply_group(256) == -1,
        "group: 2 for light 6, -1 for a light not heard or out of range");
  const int read = calls;
  feed(reply(K1, 17, true, 16));
  feed(reply(K1, 17, true, 0xff));
  CHECK(calls == read && c.pairing_heard_.undecoded_replies == 2, "group: above 15 unasked is no reply");
  c.query_state({17}, 0);
  feed(reply(K1, 17, true, 64));
  feed(reply(K1, 18, true, 16));
  CHECK(calls == read && c.pairing_heard_.undecoded_replies == 4, "group: 64 never, 16 not for a light nobody asked");
  feed(reply(K1, 17, true, 63));
  CHECK(calls == read + 1 && c.reply_group(17) == 63, "group: up to 63 for a light that was asked");
  feed(reply(K1, 17, false, 1));
  CHECK(calls == read + 1 && c.pairing_heard_.undecoded_replies == 5 && c.pairing_heard_.unvouched_replies == 0,
        "byte1: nonzero without a checksum is refused although a query is outstanding");
  feed(reply(K1, 17, false, 0));
  CHECK(calls == read + 2, "byte1: zero without a checksum is still vouched for by the query");
  CHECK(c.reply_group(17) == 63, "group: a reply without a checksum does not change it");
  feed(reply(K2, 18, true, 2));
  CHECK(calls == read + 3 && light == 18, "byte1: works for the second key too");
  feed(reply(K2, 17, true, 20));
  CHECK(calls == read + 3, "group: 16..63 only under the key the light was asked on");
}

// Two keys whose checksums can both match one frame: the reading with byte 1 = 0 must win, or a normal reply on
// key 2 is credited to an unlisted light on key 1 (made-up keys, chosen because their readings collide).
static void two_keys_match_(uint8_t listed_kvno) {
  const Key KA = {0x11, 0x22, 0x33, 0x44}, KB = {0x1b, 0x20, 0x63, 0x41};
  FastconController c;
  c.set_mesh_key(KA);
  c.set_lamps(LAMPS);
  c.set_key(2, "1b206341", false);
  c.set_light_kvno({17}, listed_kvno);  // 1: a key split, byte 1 = 0 must still win over the listed key
  int right = 0, wrong = 0;
  c.add_on_reply_callback([&](uint16_t a, uint8_t, const std::vector<uint8_t> &) { a == 17 ? right++ : wrong++; });
  g_now = 600000;
  for (int v = 0; v < 128; v += 4)
    for (int blue = 0; blue < 256; blue += 4) {
      std::vector<uint8_t> p = {17, 0, 0x60, (uint8_t) v, (uint8_t) blue, 0, 0, 0, 0};
      p.resize(18, 0);
      const auto f = reply_frame(KB, p, true);
      c.pairing_handle_frame_(f.data(), f.size(), true);
    }
  CHECK(wrong == 0 && right == 32 * 64, "two keys: a normal reply is never credited to another light");
}
// A grouped lamp (byte 1 not 0) on key B that is not listed: both keys can read it, and the one it was asked on wins.
// zero: KB's second byte differs from KA's by exactly the group, so the wrong reading looks like "no group".
static void two_keys_grouped_(const Key &KB, const char *kb_hex, bool zero) {
  const Key KA = {0x11, 0x22, 0x33, 0x44};
  CHECK(((KA[1] ^ KB[1]) == 5) == zero, "two keys, grouped lamp: the case it means to test");
  int both = 0;
  for (int pass = 0; pass < 2; pass++) {
    FastconController c;
    c.set_mesh_key(KA);
    c.set_lamps(LAMPS);
    c.set_key(2, kb_hex, false);
    c.set_light_kvno({17}, 2);
    int right = 0, wrong = 0;
    c.add_on_reply_callback([&](uint16_t a, uint8_t, const std::vector<uint8_t> &) { a == 17 ? right++ : wrong++; });
    g_now = 700000;
    if (pass == 1) c.query_state({17}, 0);
    for (int v = 0; v < 128; v += 4)
      for (int blue = 0; blue < 256; blue += 4) {
        std::vector<uint8_t> p = {17, 5, 0x60, (uint8_t) v, (uint8_t) blue, 0, 0, 0, 0};
        p.resize(18, 0);
        const auto f = reply_frame(KB, p, true);
        c.pairing_handle_frame_(f.data(), f.size(), true);
      }
    if (pass == 0) both = wrong;
    else CHECK(wrong == 0 && right == 32 * 64, "two keys, grouped lamp: the key it was asked on wins");
  }
  CHECK(both > 0, "two keys, grouped lamp: without a query the readings do collide (the case is real)");
}
static void test_reply_two_keys_match() {
  two_keys_grouped_({0x1b, 0x20, 0x63, 0x41}, "1b206341", false);
  two_keys_grouped_({0x16, 0x27, 0x63, 0x40}, "16276340", true);
  two_keys_match_(2);
  two_keys_match_(1);
}

// Replies not accepted are counted, and only counted, in two counts: undecoded_replies (no key in the ring reads
// it: "a lamp answered on a key we do not hold") and unvouched_replies (well formed under a held key, no checksum,
// no outstanding query covers it). Accepted replies (checksummed, or weak but vouched for by a query) count in
// neither, nor do frames too short to be a reply.
static void test_undecoded_replies() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);
  c.set_key(2, "a1b2c3d4", false);
  c.set_light_kvno({18}, 2);
  text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);
  int calls = 0;
  c.add_on_reply_callback([&](uint16_t, uint8_t, const std::vector<uint8_t> &) { calls++; });
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  auto counts = [&](uint32_t undecoded, uint32_t unvouched) {
    return c.pairing_heard_.undecoded_replies == undecoded && c.pairing_heard_.unvouched_replies == unvouched;
  };
  g_now = 300000;
  c.pairing_heard_ = {};
  g_log().clear();  // only this test's lines are checked for frame bytes

  feed(reply(K1, 17));
  CHECK(calls == 1 && counts(0, 0), "undecoded: a key-1 reply is read, not counted");
  feed(reply(K2, 18));
  CHECK(calls == 2 && counts(0, 0), "undecoded: a key-2 reply with key 2 held is not counted");
  c.query_state({17}, 0);
  feed(reply(K1, 17, false));
  CHECK(calls == 3 && counts(0, 0), "undecoded: a weak reply vouched for by a query is read, not counted");

  // Key 3 is not in the ring: counted, nothing of the frame logged.
  const auto foreign = reply(K3, 17);
  const size_t before = g_log().size();
  feed(foreign);
  CHECK(calls == 3 && counts(1, 0), "undecoded: a reply under a key not held is counted");
  CHECK(g_log().size() == before, "undecoded: no log line for a reply no key could read");
  // 16..21 bytes reach the reply decoder (shorter frames are dropped earlier) but are no reply: not counted.
  for (size_t n = 16; n < 22; n++) {
    std::vector<uint8_t> short_frame(foreign.begin(), foreign.begin() + n);
    feed(short_frame);
  }
  CHECK(calls == 3 && counts(1, 0), "undecoded: frames of 16..21 bytes are not counted");

  // Unvouched: (1) after the query expired.
  g_now += FastconController::OUTSTANDING_MS + 1;
  feed(reply(K1, 17, false));
  CHECK(calls == 3 && counts(1, 1), "unvouched: a weak reply after the query expired");
  // (2) key split: light 17 listed on key 2, asked under key 2, answers on key 1 without checksum.
  c.set_light_kvno({17}, 2);
  c.query_state({17}, 0);
  feed(reply(K1, 17, false));
  CHECK(calls == 3 && counts(1, 2), "unvouched: a light listed on key 2 answering on key 1 without checksum");
  // (3) an unlisted light answering an "all lamps" query.
  g_now += FastconController::OUTSTANDING_MS + 1;
  c.query_state({}, 0);
  feed(reply(K1, 99, false));
  CHECK(calls == 3 && counts(1, 3), "unvouched: an unlisted light answering an all-lamps query");
  const size_t before2 = g_log().size();
  feed(reply(K1, 99, false));
  CHECK(g_log().size() == before2 && counts(1, 4), "unvouched: counted with no log line");
  // (4) well formed only under a later ring slot (key 2), nobody asked: every slot is tried, not just the first.
  g_now += FastconController::OUTSTANDING_MS + 1;
  feed(reply(K2, 50, false));
  CHECK(calls == 3 && counts(1, 5), "unvouched: a weak reply readable only under key 2 (second slot)");

  // The 5 s summary and the status sensor carry both counts, and no byte of the frame.
  c.pairing_ = true;
  c.pairing_until_ = g_now + 600000;
  c.pairing_stats_time_ = g_now - 600000;
  c.pairing_loop_(g_now);
  bool line = false;
  for (const auto &l : g_log()) {
    if (l.find("Heard ") != std::string::npos &&
        l.find(", 1 replies no key could read, 5 replies read but not vouched for") != std::string::npos)
      line = true;
    CHECK(!has_frame_bytes(l, foreign), ("undecoded: no bytes of the frame in the log: " + l).c_str());
  }
  CHECK(line, "undecoded: the Heard line carries both counts");
  CHECK(sensor.state.size() > 7 && sensor.state.compare(sensor.state.size() - 7, 7, "/0/1/5;") == 0,
        ("undecoded: heard= ends with both counts: " + sensor.state).c_str());
  CHECK(!has_frame_bytes(sensor.state, foreign), "undecoded: no bytes of the frame in the status sensor");

  // Every counter at its largest value still fits: 10 fields of 4294967295 and the trailing ';'.
  auto &h = c.pairing_heard_;
  h.adverts = h.fastcon = h.answers = h.whitened = h.heartbeats = h.other_mesh = h.scan_restarts = h.own_copies =
      h.undecoded_replies = h.unvouched_replies = UINT32_MAX;
  c.pairing_lamps_.clear();
  c.pairing_dirty_ = true;
  c.pairing_publish_();
  std::string full = "heard=4294967295";
  for (int i = 1; i < 10; i++) full += "/4294967295";
  full += ";";
  CHECK(sensor.state.size() >= full.size() &&
            sensor.state.compare(sensor.state.size() - full.size(), full.size(), full) == 0,
        ("undecoded: heard= with every counter at UINT32_MAX is complete: " + sensor.state).c_str());
}

// What fastcon_get_keys answers: each key with the lamps on it, and nothing of it in the log or the sensor.
static void test_keys_told() {
  g_flash().clear();
  FastconController c;
  text_sensor::TextSensor ring;
  c.set_key_ring_sensor(&ring);
  c.set_mesh_key(K1);
  c.setup();
  auto told = c.keys_told();
  CHECK(told.size() == 1 && told[0].number == 1 && told[0].active && !told[0].placeholder && told[0].key == "11223344" && told[0].lamps.empty(),
        "told: one key, no lamps");
  c.add_light_entity(255);
  c.note_known_(3);
  c.set_light_kvno({5}, 1);
  g_log().clear();
  c.set_key(2, "01020304", true);
  c.set_light_kvno({7, 3}, 2);
  told = c.keys_told();
  CHECK(told.size() == 2, "told: two keys");
  CHECK(told[0].number == 1 && !told[0].active && told[0].lamps == std::vector<uint8_t>({5, 255}), "told: a lamp without a number is on the base key");
  CHECK(told[1].number == 2 && told[1].active && told[1].key == "01020304" && told[1].lamps == std::vector<uint8_t>({3, 7}), "told: lamps of the second key, leading zeros");
  run(c, 50);
  for (const auto &l : g_log())
    CHECK(l.find("11223344") == std::string::npos && l.find("01020304") == std::string::npos, "told: no key in the log");
  CHECK(ring.state.find("11223344") == std::string::npos && ring.state.find("01020304") == std::string::npos, "told: no key in the sensor");

  g_flash().clear();
  FastconController p;
  p.set_mesh_key(Key{});
  p.setup();
  told = p.keys_told();
  CHECK(told.size() == 1 && told[0].placeholder, "told: 00000000 is the placeholder");
}

int main() {
  test_keys_told();
  test_rotation();
  test_pairing_guards();
  test_switch_rule();
  test_switch_back_new_lamp();
  test_three_keys();
  test_forget_base();
  test_pairing_known_lamp();
  test_forget_base_empty();
  test_older_ring();
  test_per_light_frames();
  test_group_sdk_keys();
  test_flash_retry();
  test_pairing_active_key();
  test_mixed_key_group();
  test_replies();
  test_undecoded_replies();
  test_reply_byte1();
  test_reply_two_keys_match();
  test_flash();
  test_known_reboot();
  test_known_older_ring();
  test_known_no_write();
  test_known_sync_fail();
  test_known_write_retry();
  test_known_before_setup();
  test_known_wrong_version();
  test_known_sync_fail_only();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
