// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the FastCon self-test (bridge_self_test: self_test.cpp + self_test_fastcon.cpp) against the real
// FastconController on a fake clock and radio, with a simulated lamp that applies the control frames it hears for its
// light ID and answers status queries for it. Covers: the full sequence with and without the delivery manager, the
// state put back from the lamp's reply or from what the bridge last commanded (and nothing sent when neither is
// known), a lamp that never answers, a lamp that ignores color (mismatch), an older delivery replaced by step 1 (not
// an interruption), a dimmable lamp (color steps skipped), refusals (pairing, a MELK scan, a running
// test, bad IDs, a lamp commanded just now), interruption by another command (no restore over it, the driver's note
// kept), cancel (and cancel before the first step: no restore), a reply heard before the step's command aired (not the
// step's result), the salt in flash, the report (format, no full addresses, mesh key or IP addresses), and that
// nothing but single-lamp control frames for that light and status queries for it goes on air.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <regex>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "self_test.h"
#undef private
#undef protected
#include "fastcon_delivery.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using namespace esphome::bridge_self_test;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;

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

static const Key KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};
static const uint32_t T0 = 1000000;
static const uint8_t L = 7;

// --- frame decoding (independent of the controller; as tests/fastcon/delivery_test.cpp) --------------------------
struct Frame {
  bool ok{false};
  bool lng{false};
  bool fwd{false};
  Bytes data;
};
static Frame decode(const Bytes &rf) {
  Frame f;
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return f;
  f.lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = f.lng ? 2 : 6;
  const size_t n = f.lng ? 18 : 12;
  if (dw.size() < at + 4 + n) return f;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = dw[at + i] ^ HDR_KEY[i];
  if (h[2] != KEY[3]) return f;
  Bytes p(n);
  uint8_t sum = h[0] + h[1] + h[2];
  for (size_t i = 0; i < n; i++) { p[i] = dw[at + 4 + i] ^ KEY[i & 3]; sum += p[i]; }
  if (sum != h[3]) return f;
  f.ok = true;
  f.fwd = (h[0] & 0x80) != 0;
  f.data = p;
  return f;
}
static bool is_query(const Frame &f) { return f.ok && f.lng && f.data.size() >= 5 && f.data[0] == 0 && f.data[1] == 0x40; }
static bool is_control(const Frame &f, uint8_t light) { return f.ok && !f.lng && (f.data[0] & 0x0f) == 2 && f.data[1] == light; }
// The lights a status query asks (its bitmap from base byte 4).
static std::vector<int> query_lights(const Frame &f) {
  std::vector<int> out;
  const uint8_t base = f.data[4];
  for (int i = 0; i < 104 && 5 + (i >> 3) < (int) f.data.size(); i++)
    if ((f.data[5 + (i >> 3)] >> (i & 7)) & 1) out.push_back(base + i);
  return out;
}
static Bytes reply_frame(uint8_t addr, const Bytes &data, uint8_t seq) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>((data.size() << 4) | 0)};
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

// --- simulated lamp ----------------------------------------------------------------------------------------------
struct Lamp {
  bool answers{true};
  bool deaf{false};           // hears nothing on air (out of range)
  bool ignores_color{false};  // a lamp that takes power and brightness but stays on its own color
  bool on{false};
  uint8_t bri7{0x64}, r{0}, g{0}, b{0};
  size_t seen{0};
  uint8_t seq{100};
  std::vector<std::pair<uint32_t, Bytes>> pending;  // replies to send at a time
  int controls{0}, queries{0};
  Bytes state() const { return {static_cast<uint8_t>(on ? bri7 : 0), b, r, g, 0, 0}; }
};
static Lamp lamp;
static std::vector<std::string> bad_frames;

static void lamp_tick(FastconController &c) {
  for (; lamp.seen < air.size(); lamp.seen++) {
    const Frame f = decode(air[lamp.seen].rf);
    if (!f.ok) { bad_frames.push_back("undecodable frame"); continue; }
    if (lamp.deaf) continue;
    if (is_control(f, L)) {
      lamp.controls++;
      const size_t n = (f.data[0] >> 4) - 1;
      const uint8_t *d = f.data.data() + 2;
      if (n == 1 && d[0] == 0x80) { lamp.on = true; continue; }
      if (n >= 1 && d[0] == 0x00) { lamp.on = false; continue; }
      if (n >= 1 && (d[0] & 0x80)) {
        lamp.on = true;
        lamp.bri7 = d[0] & 0x7f;
        if (n >= 4 && !lamp.ignores_color) { lamp.b = d[1]; lamp.r = d[2]; lamp.g = d[3]; }
      }
      continue;
    }
    if (is_query(f)) {
      const auto ids = query_lights(f);
      if (ids.size() != 1 || ids[0] != L) bad_frames.push_back("query for another light");
      lamp.queries++;
      if (lamp.answers) lamp.pending.push_back({g_now + 150, Bytes{}});
      continue;
    }
    char b[64];
    snprintf(b, sizeof(b), "other frame (long=%d first=%02x light=%02x)", f.lng, f.data[0], f.data[1]);
    bad_frames.push_back(b);
  }
  for (size_t i = 0; i < lamp.pending.size();) {
    if (static_cast<int32_t>(g_now - lamp.pending[i].first) >= 0) {
      const Bytes fr = reply_frame(L, lamp.state(), lamp.seq++);
      c.pairing_handle_frame_(fr.data(), fr.size(), true);
      lamp.pending.erase(lamp.pending.begin() + i);
    } else {
      i++;
    }
  }
}

static std::vector<std::string> reports;
static void fresh(FastconController &c, BridgeSelfTest &t, bool delivery, const char *lamps = "7\t0\t43169\tA") {
  air.clear();
  bad_frames.clear();
  reports.clear();
  g_log().clear();
  lamp = Lamp{};
  g_now = T0;
  c.set_mesh_key(KEY);
  c.set_repeats(1);
  c.set_delivery(delivery);
  if (lamps != nullptr) c.set_lamps(lamps);
  t.set_fastcon(&c);
  t.set_firmware("v0.0.0-test");
  t.set_esphome_version("2026.10.1");
  t.setup();
  t.add_on_report_callback([](std::string r, std::string) {
    reports.push_back(r);
    if (getenv("SELFTEST_VERBOSE")) printf("%s", r.c_str());  // run.sh feeds these to scripts/self_test_report.py
  });
}
static void run(FastconController &c, BridgeSelfTest &t, uint32_t ms) {
  for (uint32_t i = 0; i < ms; i++) { g_now++; c.loop(); t.loop(); lamp_tick(c); }
}
static void run_to_report(FastconController &c, BridgeSelfTest &t, uint32_t max_ms = 400000) {
  const size_t n = reports.size();
  for (uint32_t i = 0; i < max_ms && reports.size() == n; i++) { g_now++; c.loop(); t.loop(); lamp_tick(c); }
}
static bool has(const std::string &s, const std::string &needle) { return s.find(needle) != std::string::npos; }
static size_t log_count(const std::string &needle) {
  size_t n = 0;
  for (auto &l : g_log()) n += has(l, needle);
  return n;
}

// No full Bluetooth address, no mesh key, no IPv4 address anywhere in a report.
static void check_redacted(const std::string &rep) {
  static const std::regex mac("([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}");
  static const std::regex ipv4("(^|[^0-9.])([0-9]{1,3}\\.){3}[0-9]{1,3}([^0-9.]|$)");
  CHECK(!std::regex_search(rep, mac), "no full Bluetooth address");
  CHECK(!std::regex_search(rep, ipv4), "no IPv4 address");
  for (const char *k : {"11223344", "11:22:33:44", "11 22 33 44", "44332211"})
    CHECK(!has(rep, k), "no mesh key");
}

// --- tests ---------------------------------------------------------------------------------------------------------
static void test_full_status_query() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  lamp.r = 255;
  lamp.bri7 = 0x64;  // red at 200: what the person had before
  t.start_fastcon(L);
  CHECK(t.running(), "started");
  run_to_report(c, t);
  CHECK(reports.size() == 1, "one report");
  const std::string rep = reports.empty() ? "" : reports[0];
  const char *names[] = {"on", "red", "green", "blue", "dim25", "bright100", "off"};
  for (int i = 0; i < 7; i++) {
    char b[64];
    snprintf(b, sizeof(b), "\nstep %d %s: sent=yes result=confirmed attempts=1 replies=", i + 1, names[i]);
    CHECK(has(rep, b), "every step confirmed by the lamp's reply");
  }
  CHECK(has(rep, "\nlamp: light_id=7 kind=color kind_from=lamp_list\n"), "lamp line");
  CHECK(has(rep, "\nlamp_type: 43169 class=rgbw\n"), "type line");
  CHECK(has(rep, "\nheartbeat: none heard since boot\n"), "no heartbeat");
  CHECK(has(rep, "\nreadback: status_query\n"), "readback line");
  CHECK(has(rep, "\nstate_before: reply=yes commanded=no\n"), "state before from the reply");
  CHECK(has(rep, "\nrestore: sent=yes result=confirmed") && has(rep, "from=reply\n"), "restored from the reply");
  CHECK(has(rep, "\noutcome: complete "), "complete");
  CHECK(has(rep, "\nfirmware: v0.0.0-test\nesphome: 2026.10.1\nchip: host\nprotocol: fastcon\n"), "header");
  CHECK(lamp.on && lamp.r == 255 && lamp.g == 0 && lamp.b == 0 && lamp.bri7 == 0x64, "the lamp is red at 200 again");
  CHECK(bad_frames.empty(), "only control frames for light 7 and status queries for it went on air");
  for (auto &s : bad_frames) printf("  %s\n", s.c_str());
  CHECK(!t.running(), "finished");
  check_redacted(rep);
  // The steps the lamp saw, in order: white, red, green, blue, 25 %, 100 %, off, then red again.
  CHECK(lamp.controls >= 8, "eight commands at least");
}

// A lamp that ignores color: the color steps must say mismatch, not confirmed.
static void test_color_ignored() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.ignores_color = true;
  lamp.on = true;
  lamp.r = lamp.g = lamp.b = 255;
  t.start_fastcon(L);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\nstep 2 red: sent=yes result=mismatch"), "red not shown: mismatch");
  CHECK(has(rep, "\nstep 3 green: sent=yes result=mismatch"), "green not shown: mismatch");
  CHECK(has(rep, "\nstep 4 blue: sent=yes result=mismatch"), "blue not shown: mismatch");
  CHECK(has(rep, "\nstep 5 dim25: sent=yes result=confirmed"), "brightness still confirmed");
  CHECK(has(rep, "mismatch=3 "), "three mismatches counted");
}

static void test_full_delivery() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, true);
  lamp.on = false;
  lamp.g = 255;  // off, last color green
  text_sensor::TextSensor sum;
  t.set_summary_sensor(&sum);
  t.start_fastcon(L);
  CHECK(has(sum.state, "running"), "summary shows it runs");
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\nreadback: delivery_manager\n"), "delivery readback");
  CHECK(has(rep, "\nsummary: steps=7 confirmed=7 "), "seven confirmed through the delivery manager");
  CHECK(has(rep, "\nrestore: sent=yes result=confirmed"), "restore confirmed");
  CHECK(!lamp.on, "the lamp is off again");
  CHECK(bad_frames.empty(), "only control frames and queries for light 7");
  CHECK(has(sum.state, "fastcon light 7: complete, 7 of 7 confirmed, crc32 "), "summary sensor");
  check_redacted(rep);
}

static void test_silent_lamp_commanded_before() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.answers = false;
  c.lamp_set({L}, true, 128, 0, 0, 255, -1, -1);  // the bridge set it blue at 128 earlier
  run(c, t, 5000);
  t.start_fastcon(L);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\nstep 1 on: sent=yes result=no_reply attempts=1 replies=0 ms="), "no reply");
  CHECK(has(rep, "note=timeout"), "timeout note");
  CHECK(has(rep, "\nstate_before: reply=no commanded=yes\n"), "state before from the command");
  CHECK(has(rep, "from=commanded note=timeout\n"), "restored from what the bridge commanded");
  CHECK(lamp.on && lamp.b == 255 && lamp.r == 0 && lamp.bri7 == delivery_bri7_of(128), "blue at 128 again");
  const auto st = c.get_lamp_state(L);
  CHECK(st.known && st.on && st.blue == 255 && st.brightness == 128, "the bridge's own record is back too");
  CHECK(bad_frames.empty(), "only frames for light 7");
}

// The lamp goes back to white, the state the bridge commanded, but stays on its color: not confirmed.
static void white_missed_at_the_end(const char *lamps, bool readable) {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false, lamps);
  c.lamp_set({L}, true, 128, 0, 0, 0, 127, 127);
  run(c, t, 5000);
  lamp.r = 255;
  lamp.ignores_color = true;
  lamp.answers = false;
  t.start_fastcon(L);
  for (int i = 0; i < 20000 && t.runner_.phase() == Runner::Phase::PREPARE; i++) run(c, t, 1);
  lamp.answers = true;
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(lamp.on && lamp.r == 255 && lamp.bri7 == delivery_bri7_of(128), "white at 128 was sent, the lamp is still red");
  CHECK(has(rep, "\nrestore: sent=yes result=") && has(rep, "\nrestore: sent=yes result=confirmed") == !readable,
        "red is not white, where the answer can tell");
}
static void test_white_missed_at_the_end() {
  white_missed_at_the_end("7\t0\t43169\tA", true);
  white_missed_at_the_end("7\t0\t0\tA", true);       // type not known: as an RGBW lamp
  white_missed_at_the_end("7\t0\t43050\tA", true);
  white_missed_at_the_end("7\t0\t43168\tA", false);  // what this type reports for white is not known: on and brightness
}

static void test_unknown_state() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.answers = false;
  t.start_fastcon(L);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=state_before_unknown\n"), "nothing to put back");
  CHECK(!lamp.on, "the lamp stays off (the last step)");
}

static void test_dimmable() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false, "7\t2\t0\tA");
  lamp.on = true;
  t.start_fastcon(L);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "kind=dimmable kind_from=lamp_list"), "dimmable from the lamp list");
  CHECK(has(rep, "\nstep 2 red: sent=no result=skipped note=not_applicable\n"), "color steps skipped");
  CHECK(has(rep, "skipped=3"), "three skipped");
  CHECK(has(rep, "\nstep 5 dim25: sent=yes result=confirmed"), "brightness step confirmed");
  CHECK(bad_frames.empty(), "only frames for light 7");
}

static void test_refusals() {
  {
    FastconController none;
    BridgeSelfTest t;
    text_sensor::TextSensor sum;
    fresh(none, t, false);
    none.key_ring_.clear();  // no mesh key yet
    t.set_summary_sensor(&sum);
    const size_t before = air.size();
    t.start_fastcon(L);
    run(none, t, 5000);
    CHECK(!t.running() && has(sum.state, "refused: no_key: this bridge has no mesh key yet"), "refused without a mesh key");
    CHECK(air.size() == before, "nothing sent without a mesh key");
  }
  FastconController c;
  BridgeSelfTest t;
  text_sensor::TextSensor sum;
  fresh(c, t, false);
  t.set_summary_sensor(&sum);
  t.start_fastcon(0);
  CHECK(!t.running() && has(sum.state, "refused: light ID must be 1..255"), "ID 0 refused");
  t.start_fastcon(300);
  CHECK(!t.running(), "ID 300 refused");
  c.pairing_ = true;
  c.listen_only_ = false;
  t.start_fastcon(L);
  CHECK(!t.running() && has(sum.state, "FastCon pairing is running"), "refused while pairing");
  c.pairing_ = false;
  bool melk_scan = true;
  c.set_external_scan_busy([&melk_scan]() { return melk_scan; });
  t.start_fastcon(L);
  CHECK(!t.running() && has(sum.state, "MELK scan"), "refused while a MELK scan runs");
  melk_scan = false;
  c.lamp_set({L}, true, 100, 255, 0, 0, -1, -1);
  run(c, t, 500);
  t.start_fastcon(L);
  CHECK(!t.running() && has(sum.state, "commanded in the last 3 s"), "refused right after a command");
  run(c, t, 4000);
  const size_t before = air.size();
  t.start_fastcon(L);
  CHECK(t.running(), "starts once the lamp is quiet");
  const size_t logs = log_count("already running");
  t.start_fastcon(8);
  CHECK(log_count("already running") == logs + 1, "a second test is refused while one runs");
  run_to_report(c, t);
  for (size_t i = before; i < air.size(); i++) {
    const Frame f = decode(air[i].rf);
    CHECK(!is_control(f, 8), "nothing sent to light 8");
  }
  CHECK(bad_frames.empty(), "only frames for light 7");
}

static void test_interrupted() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  lamp.r = 255;
  t.start_fastcon(L);
  run(c, t, 9000);  // around step 3
  c.lamp_set({L}, true, 255, 0, 0, 255, -1, -1);  // someone turns it blue meanwhile
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\noutcome: interrupted "), "interrupted");
  CHECK(has(rep, "\nsummary: steps=4 confirmed=4 "), "the steps before it keep their results");
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=interrupted\n"), "no restore over the other change");
  CHECK(lamp.on && lamp.b == 255 && lamp.r == 0, "the other command stays");
  run(c, t, 30000);
  CHECK(lamp.b == 255, "nothing sent after the end");
}

static void test_interrupted_delivery() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, true);
  lamp.on = true;
  t.start_fastcon(L);
  run(c, t, 6000);
  c.lamp_set({L}, false, 255, -1, -1, -1, -1, -1);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\noutcome: interrupted "), "delivery mode: interrupted");
  CHECK(has(rep, "note=interrupted\n"), "no restore");
}

// An older delivery for the lamp still retrying when the test starts: the test's first command replaces it, and that
// is not an interruption.
static void test_replaces_pending_delivery() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, true);
  int replaced = 0;
  c.add_on_delivery_callback([&replaced](const DeliveryReport &r) { replaced += r.event == "cancelled" && r.reason == "replaced"; });
  lamp.deaf = true;  // out of range: the manager keeps retrying this one
  c.lamp_set({L}, true, 255, 0, 0, 255, -1, -1);
  for (int i = 0; i < 300 && !t.running(); i++) {
    run(c, t, 100);
    t.start_fastcon(L);  // refused while the lamp was commanded in the last 3 s
  }
  CHECK(t.running(), "started while the older delivery is still pending");
  for (int i = 0; i < 20000 && t.runner_.phase() == Runner::Phase::PREPARE; i++) run(c, t, 1);
  lamp.deaf = false;  // back in range from step 1 on
  CHECK(t.runner_.phase() == Runner::Phase::STEP && t.runner_.step_index() == 0, "step 1 is running");
  CHECK(lamp.controls == 0, "the lamp has heard nothing yet");
  CHECK(replaced == 1, "step 1 replaced the older delivery");
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\nstep 1 on: sent=yes result=confirmed"), "step 1 confirmed, not interrupted");
  CHECK(has(rep, "\noutcome: complete "), "complete");
}

static void test_cancel() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  lamp.g = 255;
  t.start_fastcon(L);
  run(c, t, 6000);
  t.cancel();
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\noutcome: cancelled "), "cancelled");
  CHECK(has(rep, "\nrestore: sent=yes result=confirmed"), "cancel puts the lamp back");
  CHECK(lamp.on && lamp.g == 255 && lamp.r == 0, "green again");
  CHECK(!has(rep, "\nstep 7 "), "the remaining steps were not run");
}

// A cancel while the state before is being read: nothing was changed, so nothing is sent back.
static void test_cancel_during_prepare() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  lamp.g = 255;
  lamp.answers = false;  // keeps the test in PREPARE (no reply to the state query)
  t.start_fastcon(L);
  run(c, t, 500);
  CHECK(t.runner_.phase() == Runner::Phase::PREPARE, "preparing");
  t.cancel();
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\noutcome: cancelled "), "cancelled");
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=not_needed\n"), "restore not needed");
  CHECK(!has(rep, "\nstep 1 "), "no step ran");
  run(c, t, 5000);
  CHECK(lamp.controls == 0, "no command went on air");
  CHECK(lamp.on && lamp.g == 255, "lamp untouched");
}

// A reply heard before the step's command has aired shows the state from before it: it must not count as the step's
// result. The lamp is already white at full brightness (what step 1 asks for) and hears nothing after that.
static void test_reply_before_air() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  lamp.bri7 = 0x7f;
  lamp.r = lamp.g = lamp.b = 255;
  lamp.deaf = true;
  t.start_fastcon(L);
  for (int i = 0; i < 20000 && t.runner_.phase() == Runner::Phase::PREPARE; i++) run(c, t, 1);
  CHECK(t.runner_.phase() == Runner::Phase::STEP && t.runner_.step_index() == 0, "step 1 is running");
  CHECK(t.fastcon_test_->wait_ == FastconSelfTest::Wait::AIR, "step 1's command has not aired yet");
  const Bytes fr = reply_frame(L, lamp.state(), lamp.seq++);
  c.pairing_handle_frame_(fr.data(), fr.size(), true);
  run(c, t, 20);
  t.cancel();
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(!has(rep, "\nstep 1 on: sent=yes result=confirmed"), "the early reply did not confirm step 1");
  CHECK(has(rep, "\nstep 1 on: sent=yes result=interrupted note=cancelled\nrestore: "),
        "step 1 had no result when cancelled, and its command had gone out");
}

// With the delivery manager, another command replaces the step's delivery: the step keeps the driver's note.
static void test_interrupted_delivery_note() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, true);
  lamp.on = true;
  lamp.deaf = true;  // the step's delivery keeps retrying
  t.start_fastcon(L);
  for (int i = 0; i < 20000 && t.runner_.phase() == Runner::Phase::PREPARE; i++) run(c, t, 1);
  run(c, t, 200);
  CHECK(t.fastcon_test_->wait_ == FastconSelfTest::Wait::DELIVERY, "step 1's delivery is pending");
  c.lamp_set({L}, false, 255, -1, -1, -1, -1, -1);
  run_to_report(c, t);
  const std::string rep = reports.empty() ? "" : reports[0];
  CHECK(has(rep, "\noutcome: interrupted "), "interrupted");
  CHECK(has(rep, "\nstep 1 on: sent=yes result=interrupted note=replaced\nrestore: "),
        "the driver's note (replaced), not commanded_elsewhere");
}

static void test_salt() {
  g_flash().clear();
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  const std::vector<uint8_t> s1(t.salt(), t.salt() + SALT_LEN);
  bool zero = true;
  for (uint8_t b : s1) zero = zero && b == 0;
  CHECK(!zero, "a salt was made");
  BridgeSelfTest t2;
  t2.set_fastcon(&c);
  t2.setup();
  CHECK(std::vector<uint8_t>(t2.salt(), t2.salt() + SALT_LEN) == s1, "the salt survives a reboot (flash)");
  g_flash().clear();
  BridgeSelfTest t3;
  t3.set_fastcon(&c);
  t3.setup();
  CHECK(std::vector<uint8_t>(t3.salt(), t3.salt() + SALT_LEN) != s1, "a fresh flash gets a new salt");
}

static void test_report_logged() {
  FastconController c;
  BridgeSelfTest t;
  fresh(c, t, false);
  lamp.on = true;
  t.start_fastcon(L);
  run_to_report(c, t);
  CHECK(log_count("I: ---- LinkaBLE Hub self-test v1 ----") == 1 && log_count("I: ---- end ----") == 1,
        "the block is logged at INFO");
  CHECK(log_count("I: check: crc32=") == 1, "check line logged");
  CHECK(t.last_report() == reports[0], "last report kept");
}

int main() {
  test_full_status_query();
  test_color_ignored();
  test_full_delivery();
  test_silent_lamp_commanded_before();
  test_white_missed_at_the_end();
  test_unknown_state();
  test_dimmable();
  test_refusals();
  test_interrupted();
  test_interrupted_delivery();
  test_replaces_pending_delivery();
  test_cancel();
  test_cancel_during_prepare();
  test_reply_before_air();
  test_interrupted_delivery_note();
  test_salt();
  test_report_logged();
  if (failures) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("self-test fastcon: all passed\n");
  return 0;
}
