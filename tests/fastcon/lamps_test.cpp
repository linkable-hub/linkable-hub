// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of lamp-agnostic control (fastcon_lamps.cpp): what goes on air for lamp_set, the lamp list,
// its flash copy and signature, identify, and that listen() keeps queued lamp commands.
#include <cstdio>
#include <string>
#include <vector>
#include "fastcon_controller.h"
#include "protocol.h"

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

struct Ctl : FastconController {
  size_t jobs() const { return identify_jobs_.size(); }
};
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static std::string hex(const std::vector<uint8_t> &v) {
  std::string s; char b[3];
  for (auto x : v) { snprintf(b, sizeof b, "%02x", x); s += b; }
  return s;
}

static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};

// One packet as the lamps decode it: the frame type (5 = control), and the decrypted payload.
struct Pkt { bool long_frame; uint8_t type; uint8_t seq; std::vector<uint8_t> payload; bool checksum_ok; };

static Pkt decode(const std::vector<uint8_t> &rf) {
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  Pkt p{};
  std::vector<uint8_t> body;
  if (plain.size() >= 2 && plain[0] == 0xa5 && plain[1] == 0x5a) {  // new-protocol long frame
    p.long_frame = true;
    body.assign(plain.begin() + 2, plain.end());
  } else {  // old protocol: 71 0f 55 + address, body, CRC
    body.assign(plain.begin() + 6, plain.end() - 2);
  }
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  p.type = (h[0] >> 4) & 7;
  p.seq = h[1];
  uint8_t sum = h[0] + h[1] + h[2];
  for (size_t i = 4; i < body.size(); i++) { p.payload.push_back(body[i] ^ KEY[(i - 4) & 3]); sum += p.payload.back(); }
  p.checksum_ok = sum == h[3];
  return p;
}

static void run(Ctl &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

// Distinct packets in the order first sent (repeats removed).
static std::vector<Pkt> drain(Ctl &c) {
  sent.clear();
  run(c, 5000);
  std::vector<Pkt> out;
  std::vector<std::vector<uint8_t>> seen;
  for (auto &s : sent) {
    bool dup = false;
    for (auto &x : seen) dup = dup || x == s;
    if (dup) continue;
    seen.push_back(s);
    out.push_back(decode(s));
  }
  return out;
}

static Ctl *make(bool store = false) {
  auto *c = new Ctl();
  c->set_mesh_key(KEY);
  c->set_repeats(2);
  c->set_store_lamps(store);
  c->setup();
  return c;
}

// Single-lamp command payload: [2 | (len+1)<<4] [id] data... (padded to 12).
static std::vector<uint8_t> unicast(uint8_t id, std::vector<uint8_t> data) {
  std::vector<uint8_t> p(12, 0);
  p[0] = static_cast<uint8_t>(2 | ((data.size() + 1) << 4));
  p[1] = id;
  std::copy(data.begin(), data.end(), p.begin() + 2);
  return p;
}

static void test_single_lamp() {
  Ctl &c = *make();
  // Unknown state: power command first, then the color. RGB red at 50%: head 0x80|64, then b r g warm cold.
  c.lamp_set({5}, true, 128, 255, 0, 0, -1, -1);
  auto p = drain(c);
  CHECK(p.size() == 2, "first turn on: power + color");
  if (p.size() == 2) {
    CHECK(p[0].type == 5 && p[0].checksum_ok, "power frame valid");
    CHECK(hex(p[0].payload) == hex(unicast(5, {0x80})), "power command 0x80 to lamp 5");
    CHECK(hex(p[1].payload) == hex(unicast(5, {0xc0, 0, 255, 0, 0, 0})), "red at 50%");
  }
  // Known on: no power command; brightness change keeps the color.
  c.lamp_set({5}, true, 255, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 1 && hex(p[0].payload) == hex(unicast(5, {0xff, 0, 255, 0, 0, 0})), "brightness only keeps red");
  // Off.
  c.lamp_set({5}, false, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 1 && hex(p[0].payload) == hex(unicast(5, {0x00})), "off is 0x00");
  // On again after off: power command again; no color given -> last color (red).
  c.lamp_set({5}, true, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && hex(p[0].payload) == hex(unicast(5, {0x80})), "power again after off");
  // A lamp never colored turns on white (warm = cold = 127), never "on with no light".
  c.lamp_set({6}, true, 255, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && hex(p[1].payload) == hex(unicast(6, {0xff, 0, 0, 0, 127, 127})), "default white");
  auto st = c.get_lamp_state(6);
  CHECK(st.known && st.on && st.warm == 127, "state tracked");
  CHECK(!c.get_lamp_state(7).known, "untouched lamp unknown");
}

static void test_dimmable() {
  Ctl &c = *make();
  c.set_lamps("9\t2\t0\tPath light");
  c.lamp_set({9}, true, 255, -1, -1, -1, -1, -1);
  auto p = drain(c);
  CHECK(p.size() == 1 && hex(p[0].payload) == hex(unicast(9, {0xff})), "dimmable: one byte, no power command");
}

static void test_group() {
  Ctl &c = *make();
  c.set_lamps("3\t0\t43169\tA\n4\t0\t43169\tB\n12\t0\t43169\tC");
  c.lamp_set({12, 3, 4}, true, 255, 0, 0, 255, -1, -1);
  auto p = drain(c);
  CHECK(p.size() == 3, "group: select + power + color");
  if (p.size() == 3) {
    CHECK(p[0].long_frame && p[0].payload[0] == 0x45 && p[0].payload[1] == 0xfd && p[0].payload[2] == 3,
          "selector: temp group 253 from lamp 3");
    // Bits for 3, 4, 12 relative to 3: 0, 1, 9.
    CHECK(p[0].payload[5] == 0x03 && p[0].payload[6] == 0x02, "selector bitmap");
    std::vector<uint8_t> power = {0x43, 0xa1, 0xa8, 0xfd, 0x80, 0, 0, 0, 0, 0, 0, 0};
    std::vector<uint8_t> color = {0x93, 0xa1, 0xa8, 0xfd, 0xff, 255, 0, 0, 0, 0, 0, 0};
    CHECK(hex(p[1].payload) == hex(power), "group power command, device type 43169");
    CHECK(hex(p[2].payload) == hex(color), "group color command (blue)");
  }
  // All on now: a second group command has no power command.
  c.lamp_set({3, 4, 12}, false, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && p[1].payload[4] == 0x00, "group off: select + off");
  // Only some of them on: lamp_set still sends the power command to all of them, as one group.
  c.lamp_set({3}, true, 255, 0, 0, 255, -1, -1);
  drain(c);
  c.lamp_set({3, 4, 12}, true, 255, 0, 255, 0, -1, -1);
  p = drain(c);
  CHECK(p.size() == 3 && p[0].long_frame && p[0].payload[5] == 0x03 && p[0].payload[6] == 0x02 && p[1].payload[4] == 0x80 &&
            p[1].payload[3] == 0xfd && p[2].payload[4] == 0xff,
        "one of three on: select all, power for all, color");
}

static void test_group_falls_back() {
  Ctl &c = *make();
  c.set_lamps("3\t0\t43169\tA\n4\t0\t43168\tB");
  c.lamp_set({3, 4}, false, -1, -1, -1, -1, -1, -1);
  auto p = drain(c);
  CHECK(p.size() == 2 && !p[0].long_frame && p[0].payload[1] == 3 && p[1].payload[1] == 4, "mixed types: one by one");
  // Unknown lamps (no type) also go one by one.
  c.lamp_set({20, 21}, false, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && !p[0].long_frame, "unknown type: one by one");
  // IDs more than 103 apart do not fit one bitmap.
  c.set_lamps("1\t0\t43169\tA\n200\t0\t43169\tB");
  c.lamp_set({1, 200}, false, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && !p[0].long_frame, "wide span: one by one");
  // Different resulting data (one lamp known on with a color, one not) cannot share one command.
  c.set_lamps("3\t0\t43169\tA\n4\t0\t43169\tB");
  c.lamp_set({3}, true, 255, 255, 0, 0, -1, -1);
  drain(c);
  c.lamp_set({3, 4}, true, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(!p.empty() && !p[0].long_frame, "different data per lamp: one by one");
}

static void test_lamp_list_and_flash() {
  Ctl &c = *make(true);
  int changed = 0;
  c.add_on_lamps_changed_callback([&changed]() { changed++; });
  c.set_lamps("3\t0\t43169\tGarden spot\nbad line\n0\t0\t0\tzero\n18\t2\t0\tpath 1\n18\t0\t0\tduplicate");
  CHECK(c.get_lamps().size() == 2, "two valid lamps");
  CHECK(c.lamp_list_signature() == "2:ffa3e564", "signature = CRC-32 known answer (zlib)");
  CHECK(changed == 1, "changed callback once");
  c.set_lamps("3\t0\t43169\tGarden spot\n18\t2\t0\tpath 1");
  CHECK(changed == 1, "same list: no callback");
  Ctl &rebooted = *make(true);
  CHECK(rebooted.get_lamps().size() == 2 && rebooted.find_lamp(18) && rebooted.find_lamp(18)->name == "path 1",
        "list survives a reboot when stored");
  Ctl &fresh = *make(false);
  CHECK(fresh.get_lamps().empty() && fresh.lamp_list_signature() == "0:00000000", "not stored: empty");
  // Built-in list until one is sent.
  Ctl *d = new Ctl();
  d->set_mesh_key(KEY);
  d->add_default_lamp(7, 0, 43169, "Baked");
  d->setup();
  CHECK(d->get_lamps().size() == 1 && d->find_lamp(7), "baked-in list");
  // A long name is cut to 40 bytes when set, still readable.
  c.set_lamps("1\t0\t0\tA very long lamp name that goes past the limit");
  Ctl &r2 = *make(true);
  CHECK(r2.find_lamp(1) && r2.find_lamp(1)->name == std::string("A very long lamp name that goes past the limit").substr(0, 40),
        "long name truncated in flash");
}

static void test_state_callback() {
  Ctl &c = *make();
  int calls = 0, last_source = -1;
  c.add_on_lamp_state_callback([&](uint8_t id, const LampState &st, int32_t src) { calls++; last_source = src; });
  c.lamp_set({1, 2}, true, 255, -1, -1, -1, -1, -1, SOURCE_SCREEN);
  CHECK(calls == 2 && last_source == SOURCE_SCREEN, "callback per lamp with source");
}

static void test_identify() {
  Ctl &c = *make();
  c.lamp_set({8}, true, 100, 0, 255, 0, -1, -1);
  drain(c);
  c.lamp_identify({8}, 2);
  auto p = drain(c);
  // off, on (power + full), off, restore (power + green at 100).
  std::vector<std::string> want = {hex(unicast(8, {0x00})), hex(unicast(8, {0x80})), hex(unicast(8, {0xff, 0, 0, 255, 0, 0})),
                                   hex(unicast(8, {0x00})), hex(unicast(8, {0x80})), hex(unicast(8, {0xb2, 0, 0, 255, 0, 0}))};
  std::vector<std::string> got;
  for (auto &x : p) got.push_back(hex(x.payload));
  // drain() dedups identical frames; seq numbers differ, so frames are all distinct.
  CHECK(got == want, "identify sequence ends in the last commanded state");
  CHECK(c.get_lamp_state(8).brightness == 100, "identify leaves the state alone");
}

static void test_listen_keeps_lamp_commands() {
  Ctl &c = *make();
  c.set_lamps("3\t0\t43169\tA\n4\t0\t43169\tB");
  c.lamp_set({3, 4}, false, -1, -1, -1, -1, -1, -1);
  c.listen(10);
  auto p = drain(c);
  CHECK(p.size() == 2 && p[0].long_frame, "listen() does not drop queued group commands");
}

static void test_raw() {
  Ctl &c = *make();
  c.lamp_raw({2}, "ff 00 00 00 7f 7f", true);
  auto p = drain(c);
  CHECK(p.size() == 2 && hex(p[1].payload) == hex(unicast(2, {0xff, 0, 0, 0, 0x7f, 0x7f})), "raw data with power");
  CHECK(!c.get_lamp_state(2).known, "raw does not track state");
}

// A byte 01..7f sets the brightness only and leaves the lamp on: an "on" that still waits goes out first. "Off" drops it.
static void test_raw_level() {
  for (const char *hex : {"14", "7f", "00", "14ff"}) {
    Ctl &c = *make();
    c.lamp_set({3}, true, 200, 255, 0, 0, -1, -1);
    run(c, 1);  // the radio is busy with lamp 3
    c.lamp_set({2}, true, 200, 255, 0, 0, -1, -1);
    run(c, 1);
    c.lamp_raw({2}, hex, false);
    int on = 0;
    for (const auto &x : drain(c)) on += x.payload == unicast(2, {0x80});
    CHECK((on > 0) == (std::string(hex) == "14" || std::string(hex) == "7f"), hex);
  }
}

// B4: lamp_raw parses hex strictly.
static void test_raw_strict() {
  Ctl &c = *make();
  c.lamp_raw({2}, "0x80", false);
  c.lamp_raw({2}, "ff0", false);
  c.lamp_raw({2}, "ff 0g", false);
  c.lamp_raw({2}, "010203040506070809", false);
  CHECK(c.is_queue_empty(), "lamp_raw refuses non-hex, odd digits and more than 8 bytes");
  c.lamp_raw({2}, "FF 00", false);
  auto p = drain(c);
  CHECK(p.size() == 1 && hex(p[0].payload) == hex(unicast(2, {0xff, 0x00})), "lamp_raw strict hex accepted");
}

// B6: at most 4 identify jobs wait.
static void test_identify_cap() {
  Ctl &c = *make();
  for (int i = 0; i < 6; i++) c.lamp_identify({8}, 10);
  c.lamp_identify({}, 1);
  CHECK(c.jobs() == 4, "only 4 identify jobs wait; the rest are refused");
  run(c, 4 * 20 * 700 + 2000);
  CHECK(c.jobs() == 0, "the queue drains");
  c.lamp_identify({8}, 1);
  CHECK(c.jobs() == 1, "accepted again once the queue drained");
}

// B7: an empty list from Home Assistant survives a reboot (no fall-back to the built-in list).
static void test_empty_list_stored() {
  auto boot = []() {
    Ctl *d = new Ctl();
    d->set_mesh_key(KEY);
    d->set_store_lamps(true);
    d->add_default_lamp(7, 0, 43169, "Baked");
    d->setup();
    return d;
  };
  esphome::g_flash().clear();
  Ctl &a = *boot();
  CHECK(a.get_lamps().size() == 1, "built-in list before Home Assistant sends one");
  a.set_lamps("");
  CHECK(a.get_lamps().empty(), "Home Assistant's empty list replaces it");
  Ctl &b = *boot();
  CHECK(b.get_lamps().empty(), "the empty list survives a reboot");
  b.set_lamps("3\t0\t43169\tA");
  Ctl &c = *boot();
  CHECK(c.get_lamps().size() == 1 && c.find_lamp(3), "a list sent later replaces it");
}

// B9: the temporary group covers IDs up to 103 above the lowest (13-byte bitmap).
static void test_group_span_boundary() {
  Ctl &c = *make();
  c.set_lamps("1\t0\t43169\tA\n104\t0\t43169\tB\n105\t0\t43169\tC");
  c.lamp_set({1, 104}, false, -1, -1, -1, -1, -1, -1);
  auto p = drain(c);
  CHECK(!p.empty() && p[0].long_frame && p.size() == 2, "span 103 (IDs 1 and 104): one temporary group");
  if (!p.empty() && p[0].long_frame) CHECK(p[0].payload[5 + 12] == 0x80, "light 104 is the bitmap's last bit");
  c.lamp_set({1, 105}, false, -1, -1, -1, -1, -1, -1);
  p = drain(c);
  CHECK(p.size() == 2 && !p[0].long_frame && !p[1].long_frame, "span 104 (IDs 1 and 105): one by one");
}

int main() {
  test_raw_strict();
  test_raw_level();
  test_identify_cap();
  test_empty_list_stored();
  test_group_span_boundary();
  test_single_lamp();
  test_dimmable();
  test_group();
  test_group_falls_back();
  test_lamp_list_and_flash();
  test_state_callback();
  test_identify();
  test_listen_keeps_lamp_commands();
  test_raw();
  printf(failures ? "%d FAILURE(S)\n" : "ALL OK\n", failures);
  return failures ? 1 : 0;
}
