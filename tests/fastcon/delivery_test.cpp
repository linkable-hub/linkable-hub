// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the delivery manager (fastcon_delivery.h / .cpp, opt-in `delivery:`), on a fake clock:
// the reply check and its tolerances, the backoff schedule, confirmation by any fresh state reply (never by sequence
// number), a mismatching reply bringing the resend forward (at most twice), "overridden" when someone else changed
// the lamp, the power command only where the call sent it, escalation from direct to relayed and the per-light
// memory of it (decided per light), latest wins (a new lamp_set or any other command), cancel, give-up, the fast-phase
// slots and slow mode, lights that never read back, the queue cap, stale and repeated reply copies (also when the
// burst table overflows), on_delivery callbacks that call back in, the query following the control frames with one
// query in flight, the listen, and that nothing but the user's own control frames and status queries goes on air.
#include <algorithm>
#include <array>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "fastcon_delivery.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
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
static const Key KEY2 = {0x55, 0x66, 0x77, 0x88};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};
static const uint32_t T0 = 1000000;

// --- frame decoding (independent of the controller) -----------------------------------------------------------
struct Frame {
  bool ok{false};
  bool lng{false};   // new-protocol (a5 5a) frame
  bool fwd{false};
  uint8_t type{0}, seq{0};
  Bytes data;        // plain payload (old: the 12-byte inner, long: the 18-byte payload)
  const Key *key{nullptr};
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
  for (const Key *k : {&KEY, &KEY2}) {
    if (h[2] != (*k)[3]) continue;
    Bytes p(n);
    uint8_t sum = h[0] + h[1] + h[2];
    for (size_t i = 0; i < n; i++) { p[i] = dw[at + 4 + i] ^ (*k)[i & 3]; sum += p[i]; }
    if (sum != h[3]) continue;
    f.ok = true;
    f.key = k;
    f.fwd = (h[0] & 0x80) != 0;
    f.type = (h[0] >> 4) & 7;
    f.seq = h[1];
    f.data = p;
    return f;
  }
  return f;
}
static bool is_query(const Frame &f) { return f.ok && f.lng && f.data.size() >= 5 && f.data[0] == 0 && f.data[1] == 0x40; }
// Single-lamp control (lamp_frame): inner 2 | (len+1)<<4, light, light data.
static bool is_control(const Frame &f, uint8_t light) {
  return f.ok && !f.lng && (f.data[0] & 0x0f) == 2 && f.data[1] == light;
}
static bool query_asks(const Frame &f, uint8_t light) {
  if (!is_query(f)) return false;
  const uint8_t base = f.data[4];
  if (light < base || light - base >= 104) return false;
  return (f.data[5 + ((light - base) >> 3)] >> ((light - base) & 7)) & 1;
}

// --- rig ------------------------------------------------------------------------------------------------------
static std::vector<DeliveryReport> reports;
static void fresh(FastconController &c, uint8_t repeats = 1) {
  air.clear();
  reports.clear();
  g_log().clear();
  g_now = T0;
  c.set_mesh_key(KEY);
  c.set_repeats(repeats);
  c.set_delivery(true);
  c.set_delivery_timing(1000, 60000, 60000, 300000, 4000);  // many tries, not the defaults
  c.add_on_delivery_callback([](const DeliveryReport &r) { reports.push_back(r); });
}
static void run(FastconController &c, uint32_t ms) {
  for (uint32_t i = 0; i < ms; i++) { g_now++; c.loop(); }
}
static void run_until(FastconController &c, uint32_t t) {
  while (static_cast<int32_t>(g_now - t) < 0) { g_now++; c.loop(); }
}
// A checksummed state reply (kind 0) under KEY with the reply's own sequence number.
static Bytes reply(uint8_t addr, const Bytes &data, uint8_t seq, bool sum = true, uint8_t kind = 0) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>((data.size() << 4) | kind)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, KEY[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = sum ? t : static_cast<uint8_t>(t + 1);
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}
static void hear(FastconController &c, const Bytes &f) { c.pairing_handle_frame_(f.data(), f.size(), true); }

// lamp_set(on, 200, red): the lamp reports 0x64 / blue 00 / red ff / green 00.
static const Bytes RED200 = {0x64, 0x00, 0xff, 0x00, 0x00, 0x00};
static const Bytes RED_OFF = {0x00, 0x00, 0xff, 0x00, 0x00, 0x00};
static const Bytes BLUE200 = {0x64, 0xff, 0x00, 0x00, 0x00, 0x00};
static void set_red(FastconController &c, uint8_t light = 7) { c.lamp_set({light}, true, 200, 255, 0, 0, -1, -1); }

static size_t count(const std::string &event, int light = -1) {
  size_t n = 0;
  for (auto &r : reports) n += r.event == event && (light < 0 || r.light_id == light);
  return n;
}
static const DeliveryReport *last(const std::string &event) {
  for (size_t i = reports.size(); i-- > 0;)
    if (reports[i].event == event) return &reports[i];
  return nullptr;
}
static std::vector<std::pair<uint32_t, Frame>> aired(uint32_t from = 0) {
  std::vector<std::pair<uint32_t, Frame>> out;
  for (auto &a : air)
    if (a.t >= from) out.push_back({a.t, decode(a.rf)});
  return out;
}
static size_t log_count(const std::string &needle) {
  size_t n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}

// Its listens every few seconds are no news for the pairing status.
static void test_pairing_status_stays() {
  FastconController c;
  fresh(c);
  text_sensor::TextSensor sensor;
  int said = 0;
  sensor.on_state = [&](const std::string &) { said++; };
  c.set_pairing_sensor(&sensor);
  set_red(c);
  bool listened = false;
  for (int i = 0; i < 300; i++) { run(c, 100); listened |= c.is_pairing(); }
  CHECK(listened && said == 0, "delivery listens, and the pairing status stays as it is");
}

// --- 1. pure rules ---------------------------------------------------------------------------------------------
static void test_match_rule() {
  DeliveryWant w;
  w.on = true;
  w.brightness = 200;  // bri7 0x64 = 100
  w.check_color = true;
  w.red = 255;
  auto got = [](const Bytes &b) { return fastcon_decode_state(b.data(), b.size()); };
  CHECK(delivery_state_matches(w, got(RED200)), "exact state matches");
  CHECK(delivery_state_matches(w, got({0x66, 0, 0xff, 0, 0, 0})), "brightness +2 matches");
  CHECK(delivery_state_matches(w, got({0x62, 0, 0xff, 0, 0, 0})), "brightness -2 matches");
  CHECK(!delivery_state_matches(w, got({0x67, 0, 0xff, 0, 0, 0})), "brightness +3 does not");
  CHECK(!delivery_state_matches(w, got({0x61, 0, 0xff, 0, 0, 0})), "brightness -3 does not");
  CHECK(delivery_state_matches(w, got({0x64, 4, 0xfb, 4, 0, 0})), "each colour byte within 4 matches");
  CHECK(!delivery_state_matches(w, got({0x64, 5, 0xff, 0, 0, 0})), "blue off by 5 does not");
  CHECK(!delivery_state_matches(w, got({0x64, 0, 0xfa, 0, 0, 0})), "red off by 5 does not");
  CHECK(!delivery_state_matches(w, got({0x64, 0, 0xff, 5, 0, 0})), "green off by 5 does not");
  CHECK(!delivery_state_matches(w, got(RED_OFF)), "off when on was asked does not");
  DeliveryWant dim;
  dim.on = true;
  dim.brightness = 2;  // bri7 1: an off report (0) is within the brightness tolerance
  CHECK(!delivery_state_matches(dim, got(RED_OFF)), "dim on asked: off does not");
  CHECK(!delivery_state_matches(w, got({0x64, 0, 0xff, 0, 0})), "a 5-byte reply never matches");
  CHECK(!delivery_state_matches(w, got({0x80, 0, 0xff, 0, 0, 0})), "byte 0 above 127 never matches");
  DeliveryWant white = w;
  white.check_color = false;
  CHECK(delivery_state_matches(white, got(BLUE200)), "brightness only: colour bytes not compared");
  CHECK(!delivery_state_matches(white, got({0x20, 0xff, 0, 0, 0, 0})), "brightness only: brightness still compared");
  white.white = true;
  CHECK(!delivery_state_matches(white, got(BLUE200)), "white asked: a colour does not match");
  CHECK(!delivery_state_matches(white, got({0x64, 0, 0, 1, 0xff, 0xff})), "white asked: nor a dark one");
  CHECK(delivery_state_matches(white, got({0x64, 0, 0, 0, 0xff, 0xff})), "white asked: no colour matches");
  CHECK(delivery_state_matches(white, got({0x64, 0, 0, 0, 0, 0})), "white asked: whatever bytes 4 and 5 say");
  DeliveryWant off;
  off.on = false;
  CHECK(delivery_state_matches(off, got(RED_OFF)), "off asked: off matches whatever colour it keeps");
  CHECK(!delivery_state_matches(off, got({0x00, 0, 0xff, 0, 0})), "off asked: a 5-byte reply never matches");
  CHECK(!delivery_state_matches(off, got(RED200)), "off asked: on does not");
  CHECK(delivery_bri7_of(255) == 127 && delivery_bri7_of(200) == 100 && delivery_bri7_of(1) == 1 &&
            delivery_bri7_of(0) == 1,
        "bri7 as lamp_data_ sends it");
}

static std::vector<uint32_t> offsets(const DeliveryTiming &t) {  // every scheduled resend before give_up
  std::vector<uint32_t> out;
  for (uint32_t e = delivery_next_offset(t, 0); e < t.give_up_ms; e = delivery_next_offset(t, e)) out.push_back(e);
  return out;
}
// The default schedule of one silent light: 0, 1, 2, 4, 8, 12, ... 60 s, then 120, 180, 240 s.
static std::vector<uint32_t> default_sends() {
  std::vector<uint32_t> v = {0, 1000, 2000};
  for (uint32_t e = 4000; e <= 60000; e += 4000) v.push_back(e);
  for (uint32_t e : {120000, 180000, 240000}) v.push_back(e);
  return v;
}
static void test_schedule_rule() {
  CHECK((offsets(DeliveryTiming{}) == std::vector<uint32_t>{1000, 2000, 4000, 8000, 16000, 32000, 92000, 152000}),
        "the defaults, as in 0.1.0");
  const DeliveryTiming t{1000, 60000, 60000, 300000, 4000};
  std::vector<uint32_t> want = default_sends();
  want.erase(want.begin());
  CHECK(offsets(t) == want, "resends at 1, 2, 4, 8, 12, ... 60 s, then every 60 s");
  CHECK(delivery_fast_last(t) == 60000, "the last one of the fast phase");
  CHECK(delivery_next_offset(t, 999) == 1000 && delivery_next_offset(t, 1000) == 2000, "strictly after elapsed");
  CHECK(delivery_next_offset(t, 5000) == 8000 && delivery_next_offset(t, 9000) == 12000, "out of turn: the next one due");
  CHECK(delivery_next_offset(t, 61500) == 120000, "a resend out of turn keeps the minute grid");
  using V = std::vector<uint32_t>;
  // fast_max_gap longer than the phase: doubles to the end, the schedule of earlier builds.
  CHECK((offsets({1000, 32000, 60000, 180000, 600000}) == V{1000, 2000, 4000, 8000, 16000, 32000, 92000, 152000}),
        "a long fast_max_gap: only doubling");
  CHECK((offsets({700, 2000, 5000, 20000, 4000}) == V{700, 1400, 6400, 11400, 16400}), "fast_phase before the longest gap");
  CHECK((offsets({1000, 20000, 60000, 60000, 5000}) == V{1000, 2000, 4000, 8000, 13000, 18000}),
        "a gap that is no power of two; nothing past fast_phase");
  CHECK((offsets({1000, 1000, 3000, 9000, 4000}) == V{1000, 4000, 7000}), "a fast phase of one resend");
  CHECK((offsets({5000, 15000, 60000, 60000, 1000}) == V{5000, 10000, 15000}), "fast_max_gap below fast_interval: every fast_interval");
  CHECK((offsets({3000, 2000, 5000, 10000, 4000}) == V{3000, 8000}), "fast_interval past fast_phase: still the first resend");
  // Every allowed setting gives rising times, also with a phase of 10 minutes and the longest gaps.
  bool rising = true;
  for (uint32_t f : {500u, 1000u, 7000u, 10000u}) for (uint32_t ph : {1000u, 45000u, 600000u}) for (uint32_t g : {500u, 4000u, 600000u}) {
    uint32_t e = 0;
    for (int k = 0; k < 2000; k++) { const uint32_t n = delivery_next_offset({f, ph, 1000, 3600000, g}, e); rising &= n > e; e = n; }
  }
  CHECK(rising, "times always rise");
}

// --- 2. confirm on the first direct reply --------------------------------------------------------------------
static void test_confirm_direct() {
  FastconController c;
  fresh(c);
  set_red(c);
  CHECK(c.delivery_pending() == 1 && log_count("DELIVERY queued light=7 state=pending attempts=1 direct=1") == 1,
        "lamp_set queued one delivery");
  run(c, 400);
  auto a = aired();
  bool control_direct = false, query_direct = false, control_relayed = false;
  uint32_t first_query = 0, last_control = 0;
  for (auto &x : a) {
    if (is_control(x.second, 7)) { control_direct |= !x.second.fwd; control_relayed |= x.second.fwd; last_control = x.first; }
    if (query_asks(x.second, 7) && !first_query) { first_query = x.first; query_direct = !x.second.fwd; }
  }
  CHECK(control_direct && !control_relayed, "the first send is direct (forward=0)");
  CHECK(first_query != 0 && query_direct, "a direct status query for the light follows");
  CHECK(first_query > last_control, "the query goes on air after the control frames");
  CHECK(c.pairing_ && c.listen_only_, "and the bridge listens for the reply");
  hear(c, reply(7, RED200, 90));
  CHECK(c.delivery_pending() == 0, "a matching reply confirms the delivery");
  const DeliveryReport *r = last("confirmed");
  CHECK(r && r->light_id == 7 && r->attempts == 1 && r->direct_attempts == 1 && r->relay_attempts == 0 &&
            r->replies == 1 && r->mismatches == 0 && !r->forward && r->state == "confirmed",
        "confirmed after one direct attempt, one reply");
  const size_t before = air.size();
  run(c, 5000);
  bool control_after = false;
  for (size_t i = before; i < air.size(); i++) control_after |= is_control(decode(air[i].rf), 7);
  CHECK(!control_after, "nothing is resent after the confirmation");
  CHECK(log_count("DELIVERY confirmed light=7") == 1, "a DELIVERY confirmed log line");
  for (auto &l : g_log())
    CHECK(l.find("seq=90") == std::string::npos || l.find("REPLY") != std::string::npos,
          "the delivery lines never carry the reply's sequence number");
}

// Any reply counts, whatever its sequence number: two different numbers both judged.
static void test_any_reply_seq() {
  FastconController c;
  fresh(c);
  set_red(c);
  run(c, 300);
  hear(c, reply(7, RED_OFF, 3));
  CHECK(c.delivery_pending() == 1 && c.deliveries_[0].mismatches == 1, "a reply with another state: not applied yet");
  hear(c, reply(7, RED200, 250));  // any number, also one "older" than the last
  CHECK(c.delivery_pending() == 0 && count("confirmed", 7) == 1, "any fresh reply showing the state confirms");
  // A weak (checksum-failing) reply never confirms.
  FastconController w;
  fresh(w);
  set_red(w);
  run(w, 300);
  hear(w, reply(7, RED200, 5, false));
  CHECK(w.delivery_pending() == 1, "a reply that fails the checksum does not confirm");
  // A reply for another light does not.
  hear(w, reply(8, RED200, 6));
  hear(w, reply(7, RED200, 7, true, 1));  // the same bytes in another reply kind are not a state report
  CHECK(w.delivery_pending() == 1 && w.deliveries_[0].replies == 0, "only kind 0 state replies count");
  CHECK(w.delivery_pending() == 1, "another light's reply does not confirm");
}

// A lamp that shows a colour at the same brightness missed a white command.
static void test_missed_white() {
  const Bytes white = {0x64, 0, 0, 0, 0xff, 0xff};
  struct Case { const char *lamps; bool color_confirms; };
  for (const Case &k : {Case{"", false}, Case{"7\t0\t0\tA", false}, Case{"7\t0\t43169\tA", false}, Case{"7\t0\t43050\tA", false},
                        Case{"7\t0\t43168\tA", true}}) {  // the last one: what this type reports for white is not known
    FastconController c;
    fresh(c);
    if (*k.lamps) c.set_lamps(k.lamps);
    c.lamp_set({7}, true, 200, 0, 0, 0, 127, 127);
    run(c, 400);
    hear(c, reply(7, RED200, 1));
    CHECK((c.delivery_pending() == 0) == k.color_confirms, "a colour does not confirm white");
    if (k.color_confirms) continue;
    CHECK(c.deliveries_[0].mismatches == 1, "it counts as not applied yet");
    air.clear();
    run(c, 1500);
    bool again = false;
    for (auto &x : aired()) again |= is_control(x.second, 7) && x.second.data[2] == 0xe4 && x.second.data[4] == 0;
    CHECK(again, "white is sent again");
    hear(c, reply(7, white, 2));
    CHECK(c.delivery_pending() == 0 && count("confirmed", 7) == 1, "white confirms it");
  }
  // A lamp of a type without colour, or a brightness for a lamp whose colour is not known here: as before.
  FastconController d;
  fresh(d);
  d.set_lamps("7\t2\t0\tA");
  d.lamp_set({7}, true, 200, -1, -1, -1, -1, -1);
  run(d, 400);
  hear(d, reply(7, RED200, 1));
  CHECK(d.delivery_pending() == 0, "dimmable: on and brightness only");
}

// --- 3. mismatch -> resend -----------------------------------------------------------------------------------
static void test_mismatch_resend() {
  FastconController c;
  fresh(c);
  c.set_delivery_timing(1000, 32000, 60000, 180000, 600000);  // only doubling, for room between the resends
  set_red(c);
  run_until(c, T0 + 20000);  // attempts at 0, 1, 2, 4, 8, 16 s; the next is due at 32 s
  CHECK(c.deliveries_.size() == 1 && c.deliveries_[0].last_attempt == T0 + 16000 &&
            c.deliveries_[0].next_at == T0 + 32000,
        "last attempt at 16 s, next at 32 s");
  const uint16_t n = c.deliveries_[0].attempts;
  hear(c, reply(7, BLUE200, 11));  // the state before the command is unknown: not applied yet
  CHECK(c.delivery_pending() == 1 && c.deliveries_[0].mismatches == 1, "mismatch counted, not overridden");
  run(c, 2);
  CHECK(c.deliveries_[0].attempts == n + 1 && c.deliveries_[0].last_attempt == T0 + 20001,
        "a mismatching reply brings the resend forward (now, not at 32 s)");
  hear(c, reply(7, BLUE200, 11));  // a repeat copy of the same reply
  CHECK(c.deliveries_[0].mismatches == 1, "a repeat copy is not a new report");
  hear(c, reply(7, BLUE200, 12));  // a new reply, still not applied
  run(c, 2);
  CHECK(c.deliveries_[0].attempts == n + 1, "but never sooner than fast_interval after the last resend");
  run_until(c, T0 + 21001);
  CHECK(c.deliveries_[0].attempts == n + 2, "fast_interval after the last resend");
  CHECK(c.deliveries_[0].next_at == T0 + 32000, "then back on the schedule");
  // Cap: two early resends per delivery; later mismatches keep the normal schedule.
  hear(c, reply(7, BLUE200, 13));
  run_until(c, T0 + 25000);
  CHECK(c.deliveries_[0].attempts == n + 2 && c.deliveries_[0].early == 2 && c.deliveries_[0].next_at == T0 + 32000,
        "a third mismatch does not bring a resend forward");
  CHECK(log_count("not applied yet: resend on schedule") == 1, "and says so");
  hear(c, reply(7, BLUE200, 14));
  run_until(c, T0 + 31000);
  CHECK(c.deliveries_[0].attempts == n + 2, "nor a fourth");
  run_until(c, T0 + 32001);
  CHECK(c.deliveries_[0].attempts == n + 3, "the scheduled resend still comes");
  // Turn-on: the power command is resent until a reply showed the lamp on.
  FastconController p;
  fresh(p);
  set_red(p);
  run(p, 300);
  air.clear();
  run(p, 900);
  bool power = false;
  for (auto &x : aired()) power |= is_control(x.second, 7) && x.second.data[2] == 0x80 && x.second.data[0] == 0x22;
  CHECK(power, "a resend before any reply carries the power command");
  hear(p, reply(7, BLUE200, 1));  // on, wrong colour
  air.clear();
  run(p, 1000);
  power = false;
  bool state = false;
  for (auto &x : aired()) {
    power |= is_control(x.second, 7) && x.second.data[0] == 0x22;
    state |= is_control(x.second, 7) && x.second.data[0] == 0x72 && x.second.data[2] == (0x80 | 100) &&
             x.second.data[4] == 0xff;
  }
  CHECK(!power && state, "once a reply showed it on: only the state frame is resent");
  // A lamp confirmed on: lamp_set on sends no power command, and no resend adds one (it can make the lamp flicker).
  FastconController q;
  fresh(q);
  set_red(q);
  run(q, 300);
  hear(q, reply(7, RED200, 1));
  CHECK(q.delivery_pending() == 0, "confirmed on");
  q.lamp_set({7}, true, 100, 255, 0, 0, -1, -1);
  CHECK(q.delivery_pending() == 1 && !q.deliveries_[0].power, "the call sent no power command for it");
  air.clear();
  run(q, 3000);
  size_t powers = 0, states = 0;
  for (auto &x : aired()) {
    powers += is_control(x.second, 7) && x.second.data[0] == 0x22 && x.second.data[2] == 0x80;
    states += is_control(x.second, 7) && x.second.data[0] == 0x72;
  }
  CHECK(powers == 0 && states >= 2 && q.deliveries_[0].attempts >= 3, "3 s of resends, 0 power frames");
}

// --- 4. escalation and the per-light memory --------------------------------------------------------------------
static std::vector<std::pair<uint32_t, bool>> control_flags(uint8_t light, uint32_t from = 0) {
  std::vector<std::pair<uint32_t, bool>> out;
  for (auto &x : aired(from))
    if (is_control(x.second, light) && x.second.data[0] == 0x72) out.push_back({x.first, x.second.fwd});
  return out;
}
static void test_escalation() {
  FastconController c;
  fresh(c);
  set_red(c);
  run_until(c, T0 + 2900);
  for (auto &f : control_flags(7)) CHECK(!f.second, "direct during direct_window (0, 1, 2 s)");
  CHECK(c.deliveries_[0].direct_attempts == 3 && c.deliveries_[0].relay_attempts == 0, "three direct attempts");
  run_until(c, T0 + 4400);
  auto f = control_flags(7);
  CHECK(!f.empty() && f.back().second && f.back().first >= T0 + 4000, "after 3 s (the 4 s resend): relayed (forward=1)");
  bool relayed_query = false;
  for (auto &x : aired(T0 + 4000)) relayed_query |= query_asks(x.second, 7) && x.second.fwd;
  CHECK(relayed_query, "its query is relayed too");
  hear(c, reply(7, RED200, 40));
  const DeliveryReport *r = last("confirmed");
  CHECK(r && r->forward && r->direct_attempts == 3 && r->relay_attempts == 1, "confirmed after escalating");
  CHECK(c.delivery_starts_relayed_(7, g_now), "remembered: this light needed relay");

  // Next time it starts relayed.
  run(c, 1000);
  const uint32_t t1 = g_now;
  set_red(c);
  CHECK(c.deliveries_[0].started_relayed, "the next delivery starts relayed");
  run(c, 300);
  auto g = control_flags(7, t1);
  CHECK(!g.empty() && g.front().second, "its first send is relayed");
  hear(c, reply(7, RED200, 41));
  CHECK(c.delivery_starts_relayed_(7, g_now), "a delivery that started relayed does not clear the memory");

  // After relay_memory has passed, direct is tried again; a direct confirmation clears the memory.
  c.set_delivery_relay_memory(10000);
  run(c, 10001);
  CHECK(!c.delivery_starts_relayed_(7, g_now), "the memory expires");
  const uint32_t t2 = g_now;
  set_red(c);
  run(c, 300);
  auto h = control_flags(7, t2);
  CHECK(!h.empty() && !h.front().second, "direct again after the memory expired");
  hear(c, reply(7, RED200, 42));
  c.set_delivery_relay_memory(3600000);
  CHECK(!c.delivery_starts_relayed_(7, g_now), "confirmed direct: no relay needed");

  // Several lamps: decided per light. One with relay remembered goes relayed; the other stays direct (no group then).
  FastconController m;
  fresh(m);
  m.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB\n9\t0\t43169\tC");
  m.delivery_memory_of_(8, g_now).needs_relay = true;
  m.delivery_memory_of_(8, g_now).relay_at = g_now;
  m.add_delivery_no_readback(9);
  m.lamp_set({7, 8, 9}, true, 200, 255, 0, 0, -1, -1);
  CHECK(m.deliveries_.size() == 3, "three deliveries");
  CHECK(!m.deliveries_[0].forward && !m.deliveries_[0].started_relayed, "light 7: direct, as its own memory says");
  CHECK(m.deliveries_[1].forward && m.deliveries_[1].started_relayed, "light 8: relayed (remembered)");
  CHECK(m.deliveries_[2].forward && !m.deliveries_[2].started_relayed, "light 9: never reads back, relayed");
  run(m, 600);
  bool d7 = false, r7 = false, d8 = false, r8 = false, grp = false;
  for (auto &x : aired()) {
    if (is_control(x.second, 7)) { d7 |= !x.second.fwd; r7 |= x.second.fwd; }
    if (is_control(x.second, 8)) { d8 |= !x.second.fwd; r8 |= x.second.fwd; }
    grp |= x.second.ok && !x.second.lng && (x.second.data[0] & 0x0f) == 3;
  }
  CHECK(d7 && !r7 && r8 && !d8 && !grp, "on air: 7 direct, 8 relayed, no shared group frame");
  // The same lights with the same flags still share one temporary group.
  FastconController gg;
  fresh(gg);
  gg.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
  gg.lamp_set({7, 8}, true, 200, 255, 0, 0, -1, -1);
  run(gg, 400);
  bool grp_direct = false;
  for (auto &x : aired()) grp_direct |= x.second.ok && !x.second.fwd && !x.second.lng && (x.second.data[0] & 0x0f) == 3;
  CHECK(grp_direct, "same flags: one direct temporary group");
}

// --- 5. schedule, give-up ------------------------------------------------------------------------------------
static void test_schedule_and_give_up() {
  FastconController c;
  fresh(c);
  set_red(c);
  std::vector<uint32_t> times = {0};
  uint32_t last_seen = T0;
  bool listened_between = false;
  while (c.delivery_pending() && g_now - T0 < 400000) {
    g_now++;
    c.loop();
    if (c.delivery_pending() && c.deliveries_[0].last_attempt != last_seen) {
      last_seen = c.deliveries_[0].last_attempt;
      times.push_back(last_seen - T0);
    }
    if (g_now == T0 + 90000 || g_now == T0 + 170000) listened_between |= c.pairing_;
  }
  CHECK(times == default_sends(), "a silent lamp: often for a minute, then once a minute");
  const DeliveryReport *r = last("failed");
  CHECK(r && r->attempts == 21 && r->elapsed_ms == 300000 && r->reason == "no_reply", "failed at 5 min, 21 sends");
  CHECK(r && r->direct_attempts == 3 && r->relay_attempts == 18, "3 direct, the rest relayed");
  CHECK(!listened_between, "between slow attempts the bridge does not keep listening");
  CHECK(!c.pairing_ || g_now - T0 < 300000 + 5000, "no listen left running");
  CHECK(log_count("DELIVERY failed light=7") == 1, "a DELIVERY failed log line");
  // Configured timing.
  FastconController s;
  fresh(s);
  s.set_delivery_timing(500, 2000, 3000, 8000);
  s.set_delivery_direct_window(1000);
  set_red(s);
  run(s, 9000);
  r = last("failed");
  // 0, 0.5, 1, 2 (backoff), 5 (slow), give up at 8.
  CHECK(r && r->attempts == 5 && r->elapsed_ms == 8000 && r->direct_attempts == 2, "configured schedule");
  // A failed delivery that heard a mismatching reply says so.
  FastconController mm;
  fresh(mm);
  mm.set_delivery_timing(1000, 2000, 2000, 4000);
  set_red(mm);
  run(mm, 500);
  hear(mm, reply(7, BLUE200, 3));
  run(mm, 4000);
  r = last("failed");
  CHECK(r && r->reason == "mismatch" && r->mismatches == 1, "failed with reason mismatch");
}

// --- 6. latest wins, cancel --------------------------------------------------------------------------------------
static void test_latest_wins_and_cancel() {
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB\n9\t0\t43169\tC");
  set_red(c);
  run(c, 1500);
  c.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  CHECK(c.delivery_pending() == 1 && !c.deliveries_[0].want.on, "a newer lamp_set replaces the pending one");
  const DeliveryReport *r = last("cancelled");
  CHECK(r && r->light_id == 7 && r->reason == "replaced" && r->attempts == 2, "the old one: cancelled, replaced");
  run(c, 300);
  hear(c, reply(7, RED200, 20));
  CHECK(c.delivery_pending() == 1, "the old state no longer confirms");
  hear(c, reply(7, RED_OFF, 21));
  CHECK(c.delivery_pending() == 0 && count("confirmed", 7) == 1, "the latest state does");

  // Any other command for the light (a light entity, lamp_raw, identify) supersedes it.
  set_red(c, 8);
  c.queueCommand(8, c.lamp_frame(8, {0x00}));
  CHECK(c.delivery_pending() == 0 && last("cancelled")->reason == "superseded", "another command supersedes it");
  set_red(c, 9);
  c.lamp_raw({9}, "00", false);
  CHECK(c.delivery_pending() == 0, "lamp_raw supersedes it");
  set_red(c, 7);
  c.lamp_set_direct({7}, false, -1, -1, -1, -1, -1, -1);
  CHECK(c.delivery_pending() == 0, "lamp_set_direct supersedes it and is not tracked itself");
  set_red(c, 7);
  set_red(c, 8);
  c.batch_command({1, 2}, "00");  // other lights only
  CHECK(c.delivery_pending() == 2, "a command for other lights leaves them alone");
  c.music(0, 50, 1, 2, 3);  // a whole-mesh command: every light
  CHECK(c.delivery_pending() == 0, "a whole-mesh command supersedes every delivery");
  // A status query is not a command.
  set_red(c, 7);
  c.query_state({7}, 0);
  CHECK(c.delivery_pending() == 1, "a status query supersedes nothing");
  // Nor is a clock command: it goes to every lamp but changes no light.
  run(c, 10);
  int commanded = 0;
  c.add_on_light_commanded_callback([&](uint8_t) { commanded++; });
  const bool held = c.light_recently_commanded(9, 60000);
  c.set_key(2, "55667788", false);
  CHECK(c.time_sync({2026, 12, 22, 2, 19, 44, 5}, 0) && c.time_sync({2026, 12, 22, 2, 19, 44, 5}, 2), "clock sent");
  CHECK(c.delivery_pending() == 1 && commanded == 0, "a clock command supersedes nothing and commands no light");
  CHECK(c.light_recently_commanded(9, 60000) == held, "a clock command holds no light's state replies");

  // Cancel.
  set_red(c, 8);
  set_red(c, 9);
  c.delivery_cancel({8});
  CHECK(c.delivery_pending() == 2 && last("cancelled")->light_id == 8 && last("cancelled")->reason == "action",
        "cancel one light");
  const size_t before = reports.size();
  c.delivery_cancel({});
  CHECK(c.delivery_pending() == 0 && reports.size() == before + 2, "empty list cancels all");
  g_log().clear();
  run(c, 5000);
  CHECK(log_count("DELIVERY attempt") == 0, "a cancelled delivery is not resent (frames already queued still drain)");
}

// --- 7. groups, queue cap ----------------------------------------------------------------------------------------
static void test_group_and_cap() {
  FastconController c;
  fresh(c);
  c.set_group_selects(1);  // one selector per round
  c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB\n9\t0\t43169\tC");
  c.lamp_set({7, 8, 9}, true, 200, 255, 0, 0, -1, -1);
  CHECK(c.delivery_pending() == 3, "a group lamp_set: one delivery per light");
  run(c, 400);
  bool group_direct = false;
  for (auto &x : aired()) group_direct |= x.second.ok && !x.second.fwd && !x.second.lng && (x.second.data[0] & 0x0f) == 3;
  CHECK(group_direct, "the first send is the temporary group, direct");
  bool one_query = false;
  for (auto &x : aired()) one_query |= query_asks(x.second, 7) && query_asks(x.second, 8) && query_asks(x.second, 9);
  CHECK(one_query, "one query asks all three");
  hear(c, reply(8, RED200, 1));
  CHECK(c.delivery_pending() == 2, "each light confirms on its own");
  run(c, 800);
  bool single_8 = false, single_7 = false;
  for (auto &x : aired(T0 + 500)) { single_8 |= is_control(x.second, 8); single_7 |= is_control(x.second, 7); }
  CHECK(single_7 && !single_8, "resends go per light, only to the unconfirmed ones");

  FastconController q;
  fresh(q);
  for (int id = 1; id <= 33; id++) q.lamp_set({id}, true, 200, 255, 0, 0, -1, -1);
  CHECK(q.delivery_pending() == FastconController::DELIVERY_MAX, "at most 32 pending deliveries");
  const DeliveryReport *r = last("cancelled");
  CHECK(r && r->light_id == 1 && r->reason == "queue_full", "the oldest is cancelled to make room");
  CHECK(q.deliveries_.back().light == 33, "the newest is tracked");
}

// --- 8. never reads back ---------------------------------------------------------------------------------------
static void test_no_readback() {
  FastconController c;
  fresh(c);
  c.add_delivery_no_readback(7);
  set_red(c);
  run(c, 5000);
  auto f = control_flags(7);
  bool all_relayed = !f.empty();
  for (auto &x : f) all_relayed &= x.second;
  CHECK(all_relayed && f.size() == 3, "three sends, all relayed");
  bool queried = false;
  for (auto &x : aired()) queried |= is_query(x.second);
  CHECK(!queried && !c.pairing_, "no query, no listen");
  const DeliveryReport *r = last("unconfirmed");
  CHECK(r && r->state == "unconfirmed" && r->no_readback && r->attempts == 3 && r->reason == "no_readback",
        "sent, unconfirmed");
  CHECK(c.delivery_pending() == 0, "and done");
  c.set_delivery_no_readback_repeats(5);
  set_red(c);
  run(c, 8000);
  CHECK(last("unconfirmed")->attempts == 5, "repeats configurable");
  CHECK(!c.delivery_no_readback_of_(8), "other lights read back");

  // The hint after repeated silent failures.
  FastconController s;
  fresh(s);
  s.set_delivery_timing(500, 1000, 1000, 2000);
  for (int k = 0; k < 3; k++) {
    set_red(s);
    run(s, 2500);
  }
  CHECK(count("failed", 7) == 3 && log_count("DELIVERY hint light=7") == 1, "a hint after 3 silent failures");
  set_red(s);
  run(s, 2500);
  CHECK(log_count("DELIVERY hint light=7") == 1, "once per streak");
  FastconController t;
  fresh(t);
  t.set_delivery_timing(500, 1000, 1000, 2000);
  for (int k = 0; k < 4; k++) {  // silent, mismatch only (resets the count), silent, silent
    set_red(t);
    run(t, 300);
    if (k == 1) hear(t, reply(7, BLUE200, static_cast<uint8_t>(k)));
    run(t, 2200);
  }
  CHECK(log_count("DELIVERY hint") == 0, "a reply in between breaks the streak");
}

// --- 9. stale and repeated replies -------------------------------------------------------------------------------
static void test_stale_reply() {
  FastconController c;
  fresh(c);
  hear(c, reply(7, RED200, 60));  // a burst from before the command (e.g. an earlier verify_key)
  run(c, 500);
  set_red(c);
  run(c, 300);
  hear(c, reply(7, RED200, 60));  // a late copy of it
  CHECK(c.delivery_pending() == 1 && c.deliveries_[0].replies == 0, "a copy of a burst from before is ignored");
  run(c, 4000);  // well past the burst window: the same number is a new reply
  hear(c, reply(7, RED200, 60));
  CHECK(c.delivery_pending() == 0, "the same number later is a new reply and counts");
}

// --- 10. queries: after the control frames, one in flight per key and flag ------------------------------------------
static void test_query_flow() {
  FastconController c;
  fresh(c, 3);
  c.set_lamps("7\t0\t43169\tA\n40\t0\t43169\tB");
  c.set_key(2, "55667788", false);
  c.set_light_kvno({40}, 2);
  set_red(c);
  c.lamp_set({40}, true, 200, 255, 0, 0, -1, -1);
  run(c, 2500);
  // Every query copy for a light airs after the first copy of its state frame for that attempt.
  auto a = aired();
  uint32_t first_state7 = 0;
  for (auto &x : a)
    if (is_control(x.second, 7) && x.second.data[0] == 0x72 && !first_state7) first_state7 = x.first;
  for (auto &x : a)
    if (query_asks(x.second, 7)) CHECK(x.first > first_state7, "a query never precedes the state frame");
  bool k1 = false, k2 = false;
  for (auto &x : a) {
    k1 |= query_asks(x.second, 7) && x.second.key == &KEY;
    k2 |= query_asks(x.second, 40) && x.second.key == &KEY2;
  }
  CHECK(k1 && k2, "one query per key, under that key");
  // In flight: a new delivery query of a key and flag is queued only once the last one has no copies left, so every
  // query frame goes on air with all its repeats (3) instead of being replaced by the next attempt's.
  FastconController d;
  fresh(d, 3);
  d.set_query_retries(0);  // retries are their own frames (fastcon_retry.cpp); only the delivery queries here
  set_red(d);
  run(d, 9000);
  std::vector<std::pair<Bytes, int>> copies;  // the queries first aired in the first 5 s (all copies out by 9 s)
  for (auto &x : air) {
    if (!is_query(decode(x.rf))) continue;
    auto it = std::find_if(copies.begin(), copies.end(), [&](const std::pair<Bytes, int> &p) { return p.first == x.rf; });
    if (it != copies.end()) it->second++;
    else if (x.t < T0 + 5000) copies.push_back({x.rf, 1});
  }
  bool full = copies.size() >= 3;
  for (auto &cp : copies) full &= cp.second == 3;
  CHECK(full, "one delivery query in flight per key and flag: each goes out with all its copies");
  // A user's query is never replaced by a delivery query (own scheduler targets), nor the other way round.
  FastconController u;
  fresh(u);
  set_red(u);
  run(u, 140);  // the state frame is on air, the delivery query about to be queued
  u.query_state({9}, 0);
  run(u, 3000);
  bool user_q = false, del_q = false;
  for (auto &x : aired()) { user_q |= query_asks(x.second, 9); del_q |= query_asks(x.second, 7); }
  CHECK(user_q && del_q, "a user's query and a delivery query both go on air");
  // Pairing running: no listen of our own is started.
  FastconController p;
  fresh(p);
  p.start_pairing({30}, 20, "");
  set_red(p);
  run(p, 500);
  CHECK(p.pairing_ && !p.listen_only_ && log_count("no separate listen") == 0, "pairing keeps its own scan");
}

// --- 11. only lamp_set frames and status queries -----------------------------------------------------------------
static void test_only_allowed_frames() {
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB\n12\t2\t0\tD");
  c.lamp_set({7, 8}, true, 200, 0, 255, 0, -1, -1);
  run(c, 2000);
  c.lamp_set({12}, true, 50, -1, -1, -1, -1, -1);
  run(c, 70000);
  size_t n = 0, bad = 0;
  for (auto &x : aired()) {
    n++;
    const Frame &f = x.second;
    const bool control = f.ok && !f.lng && ((f.data[0] & 0x0f) == 2 || (f.data[0] & 0x0f) == 3);  // single, temp group
    const bool selector = f.ok && f.lng && f.data[0] == 0x45 && f.data[1] == 0xfd;  // temp group 253 selector
    const bool query = is_query(f) && f.data[2] == 0;  // kind 0 status query
    bad += !(control || selector || query);
  }
  CHECK(n > 30 && bad == 0, "only control frames of lamp_set, its group selector and status queries");
}

// --- 12. status --------------------------------------------------------------------------------------------------
static void test_status() {
  FastconController c;
  fresh(c);
  set_red(c, 7);
  set_red(c, 8);
  run(c, 300);
  hear(c, reply(7, RED200, 1));
  reports.clear();
  c.delivery_status({});
  CHECK(reports.size() == 2 && reports[0].event == "status" && reports[0].state == "pending" && reports[0].light_id == 8 &&
            reports[1].state == "confirmed" && reports[1].light_id == 7,
        "status: pending and recently finished");
  reports.clear();
  c.delivery_status({7});
  CHECK(reports.size() == 1 && reports[0].light_id == 7, "status for one light");
  CHECK(log_count("DELIVERY status: 1 pending, 1 recently finished") == 2, "status summary line");
  for (int id = 20; id < 40; id++) {
    set_red(c, static_cast<uint8_t>(id));
    c.delivery_cancel({id});
  }
  CHECK(c.delivery_recent_.size() == FastconController::DELIVERY_RECENT_MAX, "recent list bounded");
  // Log lines never carry frame bytes or header byte 2 (no hex payloads).
  for (auto &l : g_log())
    if (l.find("DELIVERY") != std::string::npos)
      CHECK(l.find("data=") == std::string::npos && l.find("hdr") == std::string::npos, "no frame bytes in DELIVERY lines");
  // Off: the actions refuse.
  FastconController off;
  off.set_mesh_key(KEY);
  g_log().clear();
  off.delivery_status({});
  off.delivery_cancel({});
  CHECK(log_count("delivery manager is off") == 2 && log_count("DELIVERY status") == 0, "off: the actions say so");
  off.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);
  CHECK(off.delivery_pending() == 0, "off: lamp_set is not tracked");
}

// --- 13. memory bound --------------------------------------------------------------------------------------------
static void test_memory_bound() {
  FastconController c;
  fresh(c);
  for (int id = 1; id <= 40; id++) {
    c.delivery_memory_of_(static_cast<uint8_t>(id), g_now).needs_relay = true;
    g_now++;
  }
  CHECK(c.delivery_memory_.size() == FastconController::DELIVERY_MEMORY_MAX, "memory bounded");
  CHECK(!c.delivery_starts_relayed_(1, g_now) && c.delivery_starts_relayed_(40, g_now), "least recently used dropped");
  for (int s = 0; s < 40; s++) hear(c, reply(7, RED200, static_cast<uint8_t>(s)));
  CHECK(c.delivery_seen_.size() == FastconController::DELIVERY_SEEN_MAX, "reply bursts bounded");
}

// --- 14. someone else changed the lamp: "overridden" ---------------------------------------------------------------
static void test_overridden() {
  // The lamp reported off before the command; a later reply shows blue: neither off nor the asked red.
  FastconController c;
  fresh(c);
  hear(c, reply(7, RED_OFF, 1));
  run(c, 4000);
  set_red(c);
  CHECK(c.deliveries_[0].pre_known && !c.deliveries_[0].pre.on, "the state before the command is recorded");
  run(c, 300);
  hear(c, reply(7, BLUE200, 2));
  CHECK(c.delivery_pending() == 0, "the delivery ends");
  const DeliveryReport *r = last("overridden");
  CHECK(r && r->state == "overridden" && r->reason == "changed_elsewhere" && r->light_id == 7 && r->mismatches == 1,
        "outcome overridden, reason changed_elsewhere");
  CHECK(log_count("DELIVERY overridden light=7 state=overridden") == 1, "logged");
  air.clear();
  run(c, 10000);
  size_t ctl7 = 0;
  for (auto &x : aired()) ctl7 += is_control(x.second, 7);
  CHECK(ctl7 == 0, "not resent: the other change stands");
  reports.clear();
  c.delivery_status({7});
  CHECK(reports.size() == 1 && reports[0].event == "status" && reports[0].state == "overridden", "status shows it");

  // A reply still showing the state from before: not applied yet (resend), not overridden.
  FastconController p;
  fresh(p);
  hear(p, reply(7, RED_OFF, 1));
  run(p, 4000);
  set_red(p);
  run(p, 300);
  hear(p, reply(7, RED_OFF, 2));
  CHECK(p.delivery_pending() == 1 && p.deliveries_[0].mismatches == 1, "the old state: still pending");
  CHECK(log_count("not applied yet: resending") == 1, "and resent early");

  // Unknown state before the command: a mismatch is "not applied yet".
  FastconController u;
  fresh(u);
  set_red(u);
  run(u, 300);
  hear(u, reply(7, BLUE200, 2));
  CHECK(u.delivery_pending() == 1 && count("overridden") == 0, "unknown before: never overridden");

  // An earlier lamp_set of ours that this one replaced is not someone else's change.
  FastconController o;
  fresh(o);
  hear(o, reply(7, RED_OFF, 1));
  run(o, 4000);
  set_red(o);
  run(o, 500);
  o.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);  // blue replaces red before any reply
  run(o, 300);
  hear(o, reply(7, RED200, 2));  // red (ours, replaced) applied first
  CHECK(o.delivery_pending() == 1 && count("overridden") == 0, "our replaced red is not an override");
  hear(o, reply(7, BLUE200, 3));
  CHECK(o.delivery_pending() == 0 && count("confirmed", 7) == 1, "blue confirms");

  // Another command of this bridge for the light (a light entity) makes the state before unknown again.
  FastconController e;
  fresh(e);
  hear(e, reply(7, RED_OFF, 1));
  run(e, 4000);
  e.queueCommand(7, e.lamp_frame(7, {0x80 | 50, 0, 0, 0xff, 0, 0}));  // green, from the light entity
  run(e, 500);
  set_red(e);
  CHECK(!e.deliveries_[0].pre_known, "after another command: the state before is unknown");
  run(e, 300);
  hear(e, reply(7, {0x32, 0, 0, 0xff, 0, 0}, 2));  // that green still showing
  CHECK(e.delivery_pending() == 1 && count("overridden") == 0, "so it is not called an override");

  // A reply heard before the command's frame went on air is the state before, not an answer.
  FastconController b;
  fresh(b);
  set_red(b);
  hear(b, reply(7, RED_OFF, 4));  // nothing of the command has aired yet
  CHECK(b.delivery_pending() == 1 && b.deliveries_[0].mismatches == 0 && b.deliveries_[0].pre_known &&
            !b.deliveries_[0].pre.on,
        "not judged; recorded as the state before");
  run(b, 300);
  hear(b, reply(7, BLUE200, 5));
  CHECK(b.delivery_pending() == 0 && count("overridden") == 1, "a later other state is an override");
  // The same when a frame of the light aired before (an earlier command): only one aired after this lamp_set counts.
  FastconController a2;
  fresh(a2);
  set_red(a2);
  run(a2, 300);
  hear(a2, reply(7, RED200, 1));  // confirmed; light 7's frames have aired
  run(a2, 4000);
  a2.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  hear(a2, reply(7, RED200, 2));  // before the off frame aired: still red
  CHECK(a2.delivery_pending() == 1 && a2.deliveries_[0].mismatches == 0 && a2.deliveries_[0].pre_known &&
            a2.deliveries_[0].pre.on,
        "a reply before this command's frame aired is not judged");
}

// --- 15. fast-phase slots, slow mode -----------------------------------------------------------------------------
static void test_fast_slots() {
  FastconController c;
  fresh(c);
  for (int id = 7; id <= 12; id++) c.lamp_set({id}, true, 200, 255, 0, 0, -1, -1);
  size_t fast = 0, waiting = 0;
  for (auto &d : c.deliveries_) { fast += d.fast; waiting += d.waiting; }
  CHECK(fast == FastconController::DELIVERY_FAST_MAX && waiting == 2, "4 lights in the fast phase, 2 wait");
  run(c, 10000);
  CHECK(c.deliveries_[4].attempts == 1 && c.deliveries_[5].attempts == 1, "waiting lights: no fast resends");
  CHECK(c.deliveries_[0].attempts == 5, "a fast light: 0, 1, 2, 4, 8 s");
  hear(c, reply(7, RED200, 1));  // light 7 confirmed: its slot frees up
  const uint32_t t = g_now;
  run(c, 1);
  const auto *d11 = &c.deliveries_[3];
  CHECK(d11->light == 11 && d11->fast && !d11->waiting && d11->phase_at == t + 1, "the oldest waiting light gets it");
  CHECK(!c.deliveries_[4].fast && c.deliveries_[4].waiting, "the other keeps waiting");
  run(c, 1100);
  CHECK(c.deliveries_[3].attempts == 2, "its backoff starts: a resend 1 s later");
  // At 16 s lights 8, 9 and 10 have had six sends each and light 12 waits: they give up their slots. 12 goes first, then
  // 8 and 9 again, which send at once; 10 has to wait.
  run_until(c, T0 + 15900);
  CHECK(c.deliveries_[4].light == 12 && c.deliveries_[4].waiting && c.deliveries_[4].attempts == 1, "12 still waits");
  CHECK(c.deliveries_[0].attempts == 6 && c.deliveries_[2].attempts == 6, "8 and 10: 0, 1, 2, 4, 8, 12 s");
  run_until(c, T0 + 17100);
  CHECK(c.deliveries_[4].fast && c.deliveries_[4].attempts == 2, "12 got a slot: a resend 1 s later");
  CHECK(c.deliveries_[0].fast && c.deliveries_[1].fast && c.deliveries_[0].attempts == 7, "8 and 9 go on, with the send due at 16 s");
  CHECK(!c.deliveries_[2].fast && c.deliveries_[2].waiting && c.deliveries_[2].attempts == 6, "10 waits");
  CHECK(log_count("DELIVERY wait light=10 after 6 sends") == 1, "logged");
  run_until(c, T0 + 20100);
  CHECK(c.deliveries_[0].attempts == 8, "8's fast phase goes on where it was: the next send 4 s later");
  // A light that waits is still resent in slow mode (here every 5 s).
  FastconController w;
  fresh(w);
  w.set_delivery_timing(1000, 32000, 5000, 180000);  // slow_interval 5 s
  for (int id = 7; id <= 11; id++) w.lamp_set({id}, true, 200, 255, 0, 0, -1, -1);
  run(w, 10500);
  CHECK(w.deliveries_[4].light == 11 && w.deliveries_[4].waiting && w.deliveries_[4].attempts == 3,
        "waiting: resent every slow_interval (0, 5, 10 s)");
}

// Many silent lamps: each gets its turn soon and its whole minute, the fast phase never holds more than its 4 lights,
// and the queue stays usable.
static void test_many_silent() {
  for (int n : {6, 13}) {
    FastconController c;
    fresh(c, 3);
    std::string lamps = "50\t0\t43169\tZ";
    std::vector<int32_t> ids;
    for (int i = 1; i <= n; i++) { ids.push_back(i); lamps += "\n" + std::to_string(i) + "\t0\t43169\tA"; }
    c.set_lamps(lamps);
    c.lamp_set(ids, true, 200, 255, 0, 0, -1, -1);
    std::vector<uint32_t> second(n + 1, 0);
    size_t fast_max = 0, minute = 0;
    uint32_t fast_until = 0, wait_max = 0;
    int probe = 0;
    while (c.delivery_pending() && g_now - T0 < 400000) {
      run(c, 1);
      size_t fast = 0;
      for (auto &d : c.deliveries_) {
        fast += d.fast;
        if (d.attempts >= 2 && !second[d.light]) second[d.light] = g_now - T0;
      }
      fast_max = std::max(fast_max, fast);
      if (fast) fast_until = g_now - T0;
      if (g_now - T0 == 60000) minute = air.size();
      if (g_now % 1709 == 0) {  // a new command for another lamp: when is it first on air?
        const uint32_t t = g_now;
        const size_t from = air.size();
        c.queueCommand(50, c.lamp_frame(50, {0xb2, 0, 0, static_cast<uint8_t>(probe++), 0, 0}));
        bool out = false;
        while (!out && g_now - t < 20000) {
          run(c, 1);
          for (size_t i = from; i < air.size(); i++) out |= is_control(decode(air[i].rf), 50);
        }
        wait_max = std::max(wait_max, g_now - t);
      }
    }
    CHECK(fast_max == FastconController::DELIVERY_FAST_MAX, "never more than 4 lights in the fast phase");
    uint32_t second_max = 0;
    for (int i = 1; i <= n; i++) second_max = std::max(second_max, second[i]);
    CHECK(second_max <= (n == 6 ? 18000u : 50000u), "a lamp that missed the first send does not wait for the silent ones' whole minute");
    int least = 99, most = 0;
    for (auto &r : reports)
      if (r.event == "failed") { least = std::min(least, (int) r.attempts); most = std::max(most, (int) r.attempts); }
    CHECK(count("failed") == static_cast<size_t>(n) && least >= 19 && most <= 22, "every lamp gets its sends");
    CHECK(fast_until < (n == 6 ? 105000u : 210000u), "all fast phases are over in time for give_up");
    // 4 lights, about 18 sends each, a power and a state frame 3 times each, and the queries; commands for lamp 50 too.
    CHECK(minute <= 600, "at most 600 frames in the first minute (40% of the time on air)");
    CHECK(wait_max <= 1000, "a new command for another lamp is on air within a second");
    if (failures) printf("  %d silent: second send by %u ms, %d..%d sends, fast until %u ms, %zu frames in 60 s, wait %u ms\n",
                         n, (unsigned) second_max, least, most, (unsigned) fast_until, minute, (unsigned) wait_max);
  }
  // Lamps that answer but never show what was asked take turns too.
  FastconController a;
  fresh(a);
  for (int id = 7; id <= 11; id++) a.lamp_set({id}, true, 200, 255, 0, 0, -1, -1);
  for (int s = 1; s <= 20; s++) {
    run(a, 1000);
    for (int id = 7; id <= 10; id++) hear(a, reply(static_cast<uint8_t>(id), BLUE200, static_cast<uint8_t>(s)));
  }
  CHECK(a.deliveries_.size() == 5 && a.deliveries_[4].light == 11 && a.deliveries_[4].fast && a.deliveries_[4].attempts >= 2,
        "a waiting light gets its turn");
}

// --- 15a. the power command to a lamp that is never heard ---------------------------------------------------------
static bool is_power(const Frame &f, uint8_t light) { return is_control(f, light) && f.data[0] == 0x22 && f.data[2] == 0x80; }
static void test_power_cap() {
  FastconController c;
  fresh(c);
  set_red(c);  // one lamp_set, never answered: it may be on, only unheard
  run(c, 310000);
  size_t power = 0, state = 0;
  uint32_t last_power = 0;
  for (auto &x : aired()) {
    if (is_power(x.second, 7)) { power++; last_power = x.first - T0; }
    else state += is_control(x.second, 7);
  }
  CHECK(last("failed") && last("failed")->attempts == 21, "all 21 sends");
  CHECK(power == 4, "the power command: twice direct and twice relayed, no more");
  CHECK(last_power >= 8000 && last_power < 12000, "the last one with the send at 8 s");
  CHECK(state >= 20, "the state with every send");
  // Off: every resend carries it, for the whole time, and never a power command.
  FastconController o;
  fresh(o);
  o.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  run(o, 310000);
  power = state = 0;
  for (auto &x : aired()) { power += is_power(x.second, 7); state += is_control(x.second, 7); }
  CHECK(power == 0 && state >= 20, "off is sent 21 times");
  // A lamp that never reads back: all its sends are relayed.
  FastconController n;
  fresh(n);
  n.add_delivery_no_readback(7);
  n.set_delivery_no_readback_repeats(5);
  set_red(n);
  run(n, 10000);
  power = state = 0;
  for (auto &x : aired()) { const bool p = is_power(x.second, 7); power += p; state += !p && is_control(x.second, 7); }
  CHECK(power == 2 && state == 5, "no_readback: twice, the state 5 times");
}

// --- 15b. a reply that asks for the next send, with others waiting for the slot --------------------------------------
static uint16_t attempts_of(FastconController &c, uint8_t light) {
  for (auto &d : c.deliveries_)
    if (d.light == light) return d.attempts;
  return 0;
}
static void test_reply_before_lending() {
  for (int others : {4, 8, 12}) {
    FastconController c;
    fresh(c);
    set_red(c, 7);
    for (int i = 0; i < others; i++) set_red(c, static_cast<uint8_t>(60 + i));
    run_until(c, T0 + 13000);
    CHECK(attempts_of(c, 7) == 6, "six sends: the next one would lend the slot");
    hear(c, reply(7, BLUE200, 11));  // not applied yet
    run(c, 5);
    CHECK(attempts_of(c, 7) == 7, "sent at once");
    CHECK(c.deliveries_[0].light == 7 && c.deliveries_[0].early == 1, "with one early resend used");
    CHECK(log_count("DELIVERY wait light=7") == 0, "the slot is not lent instead");
    run(c, 4000);
    CHECK(log_count("DELIVERY wait light=7") == 1, "but when the next one is due");
  }
  // The send is due by then anyway (no gap longer than fast_interval): sent too, but the lamp can't keep the slot so.
  FastconController c;
  fresh(c);
  c.set_delivery_timing(1000, 60000, 60000, 300000, 1000);
  for (int id = 7; id <= 14; id++) set_red(c, static_cast<uint8_t>(id));
  run_until(c, T0 + 5500);
  CHECK(attempts_of(c, 7) == 6, "0, 1, 2, 3, 4, 5 s");
  for (int s = 1; s <= 5; s++) {
    hear(c, reply(7, BLUE200, static_cast<uint8_t>(s)));
    run(c, 1000);
    if (s == 1)
      CHECK(attempts_of(c, 7) == 7 && log_count("DELIVERY wait light=7") == 0, "asked for: sent, the slot not lent first");
  }
  CHECK(log_count("DELIVERY wait light=7") == 1, "after at most two such sends the others get their turn");
}

// --- 15c. a pairing session: resends wait ----------------------------------------------------------------------------
static size_t pairing_frames(uint32_t from) {  // the default key: neither of the two this test decodes
  size_t n = 0;
  for (auto &x : aired(from)) n += !x.second.ok;
  return n;
}
static void test_pairing_pause() {
  size_t alone = 0;
  for (int silent : {0, 4, 13}) {
    FastconController c;
    fresh(c, 3);
    for (int i = 1; i <= silent; i++) set_red(c, static_cast<uint8_t>(i));
    run(c, 3000);
    std::vector<uint16_t> before;
    std::vector<uint32_t> due;
    for (auto &d : c.deliveries_) { before.push_back(d.attempts); due.push_back(d.next_at - g_now); }
    const uint32_t start = g_now;
    c.start_pairing({200}, 60, "", "", false);
    run(c, 59900);
    CHECK(c.pairing_, "still pairing");
    const size_t frames = pairing_frames(start);
    if (silent == 0) alone = frames;
    CHECK(alone >= 170 && frames * 100 >= alone * 93, "pairing keeps its pace");
    CHECK(c.deliveries_.size() == static_cast<size_t>(silent), "nothing ended");
    bool same = true;
    for (size_t i = 0; i < c.deliveries_.size(); i++) same &= c.deliveries_[i].attempts == before[i];
    CHECK(same, "no resend, and none counted");
    if (silent == 0) continue;
    CHECK(log_count("DELIVERY paused") == 1, "logged");
    c.stop_pairing();
    run(c, 1);
    CHECK(log_count("DELIVERY goes on") == 1, "logged again");
    bool on_time = true;
    for (size_t i = 0; i < c.deliveries_.size(); i++) {
      const int32_t left = static_cast<int32_t>(c.deliveries_[i].next_at - g_now), want = static_cast<int32_t>(due[i]);
      on_time &= left >= want - 5 && left <= want + 5;
    }
    CHECK(on_time, "every light goes on where it stopped: no burst");
    run(c, 1500);  // 4.5 s of their time: the lights with a slot have had their fourth send
    size_t sent = 0;
    for (size_t i = 0; i < c.deliveries_.size(); i++) sent += c.deliveries_[i].attempts - before[i];
    CHECK(sent == 4 && c.deliveries_[0].attempts == before[0] + 1, "one send each for the 4 lights in the fast phase");
    run(c, 16500);  // 21 s of their time: at 4, 8, 12, 16 and 20 s
    if (silent == 4) CHECK(attempts_of(c, 1) == before[0] + 5, "the fast phase goes on too, and isn't cut short");
    // give_up counts from the lamp_set, pairing or not.
    run_until(c, T0 + 301000);
    CHECK(c.delivery_pending() == 0 && count("failed") == static_cast<size_t>(silent), "failed after 5 minutes");
    CHECK(last("failed")->elapsed_ms >= 300000 && last("failed")->elapsed_ms < 300100, "no later");
    CHECK(c.delivery_memory_of_(1, g_now).silent == 0, "such a failure is no sign of a lamp that never answers");
  }
  // Only the time it could send counts for direct_window: still direct after the pause.
  FastconController c;
  fresh(c);
  set_red(c);
  run(c, 500);
  c.start_pairing({200}, 60, "", "", false);
  run(c, 20000);
  hear(c, reply(7, BLUE200, 9));  // not applied yet: its resend waits as well, and is the first one after
  run(c, 1000);
  CHECK(attempts_of(c, 7) == 1, "waits");
  c.stop_pairing();
  run(c, 5);
  CHECK(attempts_of(c, 7) == 2 && !c.deliveries_[0].forward && c.deliveries_[0].early == 1, "sent, direct");
  // Commanded during the session: sent at once, its resends come after. Lamps that never read back get their series.
  FastconController p;
  fresh(p);
  p.add_delivery_no_readback(9);
  p.start_pairing({200}, 60, "", "", false);
  run(p, 5000);
  set_red(p);
  set_red(p, 9);
  run(p, 10000);
  size_t state = 0;
  for (auto &x : aired()) state += is_control(x.second, 7) && !is_power(x.second, 7);
  CHECK(state == 1 && attempts_of(p, 7) == 1, "its first send only");
  CHECK(last("unconfirmed") && last("unconfirmed")->attempts == 3, "no_readback: its 3 sends");
  p.stop_pairing();
  run(p, 1100);
  CHECK(attempts_of(p, 7) == 2, "a second later the next");
  // A listen is no pairing session.
  FastconController l;
  fresh(l);
  set_red(l);
  l.listen(60);
  run(l, 10000);
  CHECK(attempts_of(l, 7) == 5, "a listen pauses nothing");
}

// --- 15d. handlers can tell a resend from a new command ---------------------------------------------------------------
static void test_resend_notices() {
  FastconController c;
  fresh(c);
  std::vector<std::pair<int, bool>> commanded, replaced;
  bool nested = false;
  c.add_on_light_state_replaced_callback([&](uint8_t id) { replaced.push_back({id, c.command_is_resend()}); });
  c.add_on_light_commanded_callback([&](uint8_t id) {
    if (id == 7 && c.command_is_resend() && !nested) {
      nested = true;
      c.queueCommand(8, c.lamp_frame(8, {0x64, 0, 0, 0, 0, 0}));  // a handler's own command is a new one
    }
  });
  c.add_on_light_commanded_callback([&](uint8_t id) { commanded.push_back({id, c.command_is_resend()}); });
  set_red(c);
  CHECK(commanded.size() == 1 && !commanded[0].second && !replaced[0].second, "the command itself");
  commanded.clear();
  replaced.clear();
  run(c, 1100);
  CHECK((commanded == std::vector<std::pair<int, bool>>{{8, false}, {7, true}}), "the resend, and the handler's command");
  bool right = !replaced.empty();
  for (auto &r : replaced) right &= r.second == (r.first == 7);
  CHECK(right, "the same for light_state_replaced");
  CHECK(!c.command_is_resend() && !c.delivery_resending_, "over");
  // When the last new command settled: a resend does not start that again, a new command does.
  CHECK(c.light_command_settling(7, 3000), "just sent");
  run_until(c, T0 + 4100);
  CHECK(c.light_recently_commanded(7, 3000) && !c.light_command_settling(7, 3000), "resent at 4 s");
  set_red(c);
  CHECK(c.light_command_settling(7, 3000), "a new command");
  // A resend while the first send is still queued: not settled.
  FastconController q;
  fresh(q);
  q.adv_failures_ = 1;  // the radio takes nothing
  q.adv_failed_at_ = g_now;
  set_red(q);
  for (int i = 0; i < 5000; i++) { q.adv_failed_at_ = ++g_now; q.loop(); }
  CHECK(attempts_of(q, 7) > 1 && q.light_command_settling(7, 3000), "the command was never on air");
}

// --- 16. on_delivery calling back in ------------------------------------------------------------------------------
static void test_reentrant_callback() {
  FastconController c;
  fresh(c);
  bool fired = false;
  c.add_on_delivery_callback([&](const DeliveryReport &r) {
    if (r.event == "cancelled" && !fired) {
      fired = true;
      c.lamp_set({7}, true, 50, 0, 255, 0, -1, -1);  // a new command from the callback
    }
  });
  set_red(c);
  run(c, 300);
  c.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);  // replaces: "cancelled" fires
  CHECK(fired, "the callback ran");
  CHECK(c.delivery_pending() == 1, "one pending delivery per light, also when a callback calls lamp_set");
  CHECK(c.deliveries_.size() == 1 && c.deliveries_[0].want.on && c.deliveries_[0].want.brightness == 50,
        "the callback's command is the latest");
  CHECK(count("cancelled", 7) == 2, "both replaced deliveries reported");
  // From the main loop (give-up) too.
  FastconController g;
  fresh(g);
  g.set_delivery_timing(500, 1000, 1000, 2000);
  int calls = 0;
  g.add_on_delivery_callback([&](const DeliveryReport &r) {
    if (r.event == "failed" && calls++ == 0) g.lamp_set({8}, true, 50, 0, 255, 0, -1, -1);
  });
  set_red(g, 7);
  set_red(g, 9);
  run(g, 2100);
  CHECK(count("failed", 7) == 1 && count("failed", 9) == 1, "both failed and reported");
  CHECK(g.delivery_pending() == 1 && g.deliveries_[0].light == 8, "the callback's delivery is tracked once");
}

// --- 17. stale replies when the burst table overflows ------------------------------------------------------------
static void test_stale_overflow() {
  FastconController c;
  fresh(c);
  hear(c, reply(7, RED_OFF, 60));  // an off burst (e.g. an earlier verify_key)
  for (int id = 20; id < 20 + (int) FastconController::DELIVERY_SEEN_MAX; id++) {
    run(c, 5);
    hear(c, reply(static_cast<uint8_t>(id), RED200, 1));  // 16 other lights: light 7's burst is evicted
  }
  c.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  run(c, 300);
  hear(c, reply(7, RED_OFF, 60));  // a late copy of the old off burst
  CHECK(c.delivery_pending() == 1 && c.deliveries_[0].replies == 0, "a late copy of an evicted burst does not confirm");
  run(c, 4000);
  hear(c, reply(7, RED_OFF, 61));  // a new burst once the old one is surely over
  CHECK(c.delivery_pending() == 0 && count("confirmed", 7) == 1, "a new burst later confirms");
  CHECK(!c.delivery_seen_lost_any_, "the lost-burst guard clears itself");

  // Eviction takes the oldest entry: a finished burst goes first, a running one stays (mutant: newest first).
  FastconController e;
  fresh(e);
  hear(e, reply(30, RED200, 1));  // will be over (older than the burst window)
  run(e, 3500);
  set_red(e);
  run(e, 300);
  for (int id = 40; id < 54; id++) hear(e, reply(static_cast<uint8_t>(id), RED200, 1));  // 14 running bursts
  hear(e, reply(7, BLUE200, 5));  // light 7's burst, the newest: table full (16)
  hear(e, reply(60, RED200, 1));  // one more: the finished burst of light 30 is evicted
  CHECK(!e.delivery_seen_lost_any_, "no running burst was evicted");
  hear(e, reply(7, RED200, 6));
  CHECK(e.delivery_pending() == 0, "light 7's next burst is judged and confirms");
}

// --- 18. boundaries -----------------------------------------------------------------------------------------------
static void test_boundaries() {
  // A cct lamp sent RGB values: replies do not carry its colour, so on and brightness decide.
  FastconController k;
  fresh(k);
  k.set_lamps("7\t1\t20000\tA");
  set_red(k);
  CHECK(!k.deliveries_[0].check.check_color, "a cct lamp: colour not checked");
  run(k, 300);
  hear(k, reply(7, {0x64, 0, 0, 0, 0, 0}, 1));
  CHECK(k.delivery_pending() == 0 && count("confirmed", 7) == 1, "a cct lamp confirms on on and brightness");
  FastconController dm;
  fresh(dm);
  dm.set_lamps("7\t2\t20001\tA");
  set_red(dm);
  CHECK(!dm.deliveries_[0].check.check_color, "a dimmable lamp: colour not checked");

  // The burst window: a copy exactly DELIVERY_BURST_MS after the last copy is a new reply, one ms less a repeat.
  for (uint32_t gap : {FastconController::DELIVERY_BURST_MS - 1, FastconController::DELIVERY_BURST_MS}) {
    FastconController w;
    fresh(w);
    set_red(w);
    run(w, 300);
    hear(w, reply(7, BLUE200, 9));
    run(w, gap);
    hear(w, reply(7, RED200, 9));
    const bool fresh_reply = gap == FastconController::DELIVERY_BURST_MS;
    CHECK((w.delivery_pending() == 0) == fresh_reply,
          fresh_reply ? "a copy 3000 ms later is a new reply" : "a copy 2999 ms later is a repeat");
  }

  // relay_memory: relayed up to one ms before it has passed, direct from then on.
  FastconController r;
  fresh(r);
  r.set_delivery_relay_memory(10000);
  r.delivery_memory_of_(7, g_now).needs_relay = true;
  r.delivery_memory_of_(7, g_now).relay_at = g_now;
  CHECK(r.delivery_starts_relayed_(7, g_now + 9999), "relayed 9999 ms after");
  CHECK(!r.delivery_starts_relayed_(7, g_now + 10000), "direct at 10000 ms");

  // The query waits for a frame of the light that aired after the last send, even with nothing left in the queue.
  FastconController q;
  fresh(q);
  set_red(q);
  run_until(q, T0 + 3500);  // attempts at 0, 1, 2 s on air, their queries out; the next is due at 4 s
  auto &d = q.deliveries_[0];
  d.sent_at = g_now;  // as if an attempt was made whose frames never got queued
  d.query_due = true;
  d.next_at = g_now + 100000;
  run(q, 2000);
  CHECK(q.deliveries_[0].query_due, "no query before a frame of the light aired after the send");
}

// --- 19. re-review: stale "before", own commands that aired, power carry-over, HA state, flush order ----------------
static void test_rereview() {
  // A "state before" heard an hour ago is unknown: the lamp's blue (set by the app meanwhile) is "not applied yet".
  FastconController st;
  fresh(st);
  hear(st, reply(7, RED_OFF, 1));
  g_now += 3600000;
  run(st, 10);
  set_red(st);
  CHECK(!st.deliveries_[0].pre_known, "an hour-old report is not the state before");
  run(st, 300);  // the first frames go out (and are lost)
  hear(st, reply(7, BLUE200, 2));
  CHECK(st.delivery_pending() == 1 && count("overridden") == 0, "stale before: not overridden, resent");
  // The window: 10 s old still counts, 10.001 s does not.
  for (uint32_t age : {FastconController::DELIVERY_PRE_MAX_AGE_MS, FastconController::DELIVERY_PRE_MAX_AGE_MS + 1}) {
    FastconController w;
    fresh(w);
    hear(w, reply(7, RED_OFF, 1));
    g_now += age;
    set_red(w);
    CHECK(w.deliveries_[0].pre_known == (age == FastconController::DELIVERY_PRE_MAX_AGE_MS),
          age == FastconController::DELIVERY_PRE_MAX_AGE_MS ? "10 s old: known" : "10.001 s old: unknown");
  }

  // A slider: five calls 5 ms apart. Only the first aired before the last; the lamp showing it is not an override.
  FastconController sl;
  fresh(sl);
  hear(sl, reply(7, RED_OFF, 1));
  run(sl, 1000);
  const int bri[5] = {40, 80, 120, 160, 200};
  for (int k = 0; k < 5; k++) {
    sl.lamp_set({7}, true, bri[k], 255, 0, 0, -1, -1);
    if (k < 4) run(sl, 5);
  }
  CHECK(sl.deliveries_[0].own_n == 1 && sl.deliveries_[0].own[0].brightness == 40,
        "own commands: only the one that aired (40), not the three replaced before airing");
  run(sl, 300);
  hear(sl, reply(7, {0x14, 0, 0xff, 0, 0, 0}, 2));  // bri7 20 = brightness 40
  CHECK(sl.delivery_pending() == 1 && count("overridden") == 0, "the lamp at 40: not applied yet");
  hear(sl, reply(7, RED200, 3));
  CHECK(sl.delivery_pending() == 0 && count("confirmed", 7) == 1, "200 is resent and confirms");

  // A chain A -> B -> C, each aired: the lamp still showing A is ours.
  FastconController ch;
  fresh(ch);
  hear(ch, reply(7, RED_OFF, 1));
  run(ch, 1000);
  ch.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);  // A red
  run(ch, 900);  // aired (a query's reply window can hold the queue ~0.5 s)
  ch.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);  // B blue
  run(ch, 900);
  ch.lamp_set({7}, true, 200, 0, 255, 0, -1, -1);  // C green
  run(ch, 300);
  CHECK(ch.deliveries_[0].own_n == 2, "C remembers B and A");
  hear(ch, reply(7, RED200, 2));
  CHECK(ch.delivery_pending() == 1 && count("overridden") == 0, "A showing: not overridden");

  // Someone else changes only the brightness: overridden.
  FastconController br;
  fresh(br);
  hear(br, reply(7, RED200, 1));  // red at 200
  run(br, 1000);
  br.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);  // blue
  run(br, 300);
  hear(br, reply(7, {0x20, 0, 0xff, 0, 0, 0}, 2));  // still red, but dimmed: not the state before
  CHECK(br.delivery_pending() == 0 && count("overridden") == 1, "a brightness-only change elsewhere is an override");

  // Power carries over: off -> on red (power) -> at once blue; the blue delivery still owes the power command.
  FastconController pw;
  fresh(pw);
  hear(pw, reply(7, RED_OFF, 1));
  run(pw, 1000);
  set_red(pw);
  pw.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);
  CHECK(pw.deliveries_[0].power, "the replacing delivery inherits the power command");
  air.clear();
  run(pw, 2500);
  size_t powers = 0;
  for (auto &x : aired()) powers += is_control(x.second, 7) && x.second.data[0] == 0x22 && x.second.data[2] == 0x80;
  CHECK(powers >= 1, "and resends it");
  // Not once a reply showed the lamp on.
  FastconController pn;
  fresh(pn);
  set_red(pn);
  run(pn, 300);
  hear(pn, reply(7, BLUE200, 1));  // on (wrong colour)
  pn.lamp_set({7}, true, 200, 0, 255, 0, -1, -1);
  CHECK(!pn.deliveries_[0].power, "the lamp was seen on: no power command carried over");

  // An off command never inherits the power frame: off -> on red (power) -> at once off.
  FastconController po;
  fresh(po);
  hear(po, reply(7, RED_OFF, 1));
  run(po, 1000);
  set_red(po);
  po.lamp_set({7}, false, 0, 0, 0, 0, -1, -1);
  CHECK(po.delivery_pending() == 1 && !po.deliveries_[0].power, "the off delivery owes no power frame");
  run(po, 1500);  // the two first sends (red's own, off's own) are on air
  air.clear();
  run(po, 10000);
  size_t off_powers = 0, off_frames = 0;
  for (auto &x : aired())
    if (is_control(x.second, 7)) {
      off_frames++;
      off_powers += x.second.data[0] == 0x22 && x.second.data[2] == 0x80;
    }
  CHECK(off_frames >= 2 && off_powers == 0, "off resends carry no power frame");

  // The replaced delivery's state before carries over even when the last-report table has evicted the light.
  FastconController ev;
  fresh(ev);
  hear(ev, reply(7, RED_OFF, 1));  // off: the state before
  run(ev, 200);
  set_red(ev);  // A
  run(ev, 300);
  for (uint8_t l = 40; l < 40 + 33; l++) hear(ev, reply(l, BLUE200, 3));  // 33 other lights evict light 7
  ev.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);  // B (blue) replaces A
  CHECK(ev.deliveries_[0].pre_known, "B keeps A's state before");
  run(ev, 3100);  // past the evicted-burst guard
  hear(ev, reply(7, {0x64, 0x00, 0x00, 0xff, 0x00, 0x00}, 4));  // green: not off, not red, not blue
  CHECK(ev.delivery_pending() == 0 && count("overridden") >= 1, "a foreign state is an override");

  // The newer of the two states before wins: off -> P red (aired) -> A blue (aired); the lamp still shows P;
  // then B green: its state before is P (newer), so the lamp showing the old off is someone else's change.
  FastconController nw;
  fresh(nw);
  hear(nw, reply(7, RED_OFF, 1));
  run(nw, 200);
  set_red(nw);  // P
  run(nw, 300);
  nw.lamp_set({7}, true, 200, 0, 0, 255, -1, -1);  // A blue
  run(nw, 1500);  // A's own frame is on air: P's reply now is judged (kept pending), not A's state before
  hear(nw, reply(7, RED200, 2));  // shows P: not applied yet
  CHECK(nw.delivery_pending() == 1 && !nw.deliveries_[0].pre.on, "P showing keeps A pending; A's state before stays off");
  run(nw, 200);
  nw.lamp_set({7}, true, 200, 0, 255, 0, -1, -1);  // B green
  CHECK(nw.deliveries_[0].pre_known && nw.deliveries_[0].pre.on, "B's state before is the newer P (on)");
  size_t before_over = count("overridden");
  run(nw, 3100);
  hear(nw, reply(7, RED_OFF, 3));  // off: neither P nor A nor B
  CHECK(nw.delivery_pending() == 0 && count("overridden") == before_over + 1, "the old off now is an override");

  // A callback's lamp_set leaves its own state in lamp_states_ (and Home Assistant).
  FastconController hs;
  fresh(hs);
  bool fired = false;
  int last_bri = -1;
  hs.add_on_lamp_state_callback([&](uint8_t id, const LampState &s2, int32_t) { if (id == 7) last_bri = s2.brightness; });
  hs.add_on_delivery_callback([&](const DeliveryReport &r) {
    if (r.event == "cancelled" && !fired) {
      fired = true;
      hs.lamp_set({7}, true, 50, 0, 255, 0, -1, -1);
    }
  });
  set_red(hs);
  run(hs, 300);
  hs.lamp_set({7}, true, 120, 0, 0, 255, -1, -1);
  CHECK(fired && hs.get_lamp_state(7).brightness == 50 && hs.get_lamp_state(7).green == 255 && last_bri == 50,
        "lamp_states_ and the state callback end at the callback's command (50, green)");

  // Report order: a report queued by a callback fires after the batch it was called from (nested flush defers).
  FastconController fo;
  fresh(fo);
  std::vector<int> order;
  bool nested = false;
  fo.add_on_delivery_callback([&](const DeliveryReport &r) {
    if (r.event != "cancelled") return;
    order.push_back(r.light_id);
    if (r.light_id == 7 && !nested) {
      nested = true;
      fo.lamp_set({9}, true, 200, 255, 0, 0, -1, -1);
      fo.delivery_cancel({9});
      CHECK(order.size() == 1, "inside the callback: the nested report has not fired yet");
    }
  });
  set_red(fo, 7);
  set_red(fo, 8);
  fo.delivery_cancel({});
  CHECK((order == std::vector<int>{7, 8, 9}), "reports in order: 7, 8, then the nested 9");
}

// --- 20. off while on is wanted --------------------------------------------------------------------------------
static size_t powers_to(uint8_t light, uint32_t from) {
  size_t n = 0;
  for (auto &x : aired(from)) n += is_control(x.second, light) && x.second.data[0] == 0x22 && x.second.data[2] == 0x80;
  return n;
}
// Light 7 is on and confirmed; that was so long ago that its report says nothing about now.
static void lit_long_ago(FastconController &c) {
  fresh(c);
  set_red(c);
  run(c, 300);
  hear(c, reply(7, RED200, 1));
  CHECK(c.delivery_pending() == 0, "on");
  run(c, 20000);
}
static void test_off_while_on_wanted() {
  auto blue = [](FastconController &c) { c.lamp_set({7}, true, 200, 0, 0, 255, -1, -1); };
  { // switched off elsewhere, unnoticed: no power command at first, but once the lamp says it is off
    FastconController c;
    lit_long_ago(c);
    uint32_t t = g_now;
    blue(c);
    run(c, 300);
    CHECK(powers_to(7, t) == 0, "it was on: no power command");
    hear(c, reply(7, RED_OFF, 2));
    t = g_now;
    run(c, 1500);
    CHECK(powers_to(7, t) == 1, "it says it is off: the next resend brings the power command");
    hear(c, reply(7, RED_OFF, 3));
    t = g_now;
    run(c, 4000);
    CHECK(powers_to(7, t) >= 1, "and again while it says so");
    hear(c, reply(7, BLUE200, 4));
    CHECK(count("confirmed", 7) == 2, "delivered");
  }
  { // it then goes silent: the power command goes out twice each way at most
    FastconController c;
    lit_long_ago(c);
    blue(c);
    run(c, 300);
    hear(c, reply(7, RED_OFF, 2));
    const uint32_t t = g_now;
    run(c, 200000);
    CHECK(powers_to(7, t) >= 2 && powers_to(7, t) <= 4, "a few times only");
  }
  { // a dimmable lamp switches on with its brightness
    FastconController c;
    fresh(c);
    c.set_lamps("7\t2\t43049\tW");
    c.lamp_set({7}, true, 200, -1, -1, -1, -1, -1);
    run(c, 300);
    hear(c, reply(7, RED_OFF, 2));
    run(c, 20000);
    CHECK(c.deliveries_.size() == 1 && c.deliveries_[0].replies == 1 && powers_to(7, 0) == 0, "never for a dimmable lamp");
  }
  { // an old answer: the lamp was switched on just now, and a reply from before that is only heard after the next command
    FastconController c;
    lit_long_ago(c);
    c.lamp_raw({7}, "e400ff000000", true);
    run(c, 1000);
    blue(c);
    run(c, 300);
    hear(c, reply(7, RED_OFF, 2));
    uint32_t t = g_now;
    run(c, 2000);
    CHECK(c.delivery_pending() == 1 && powers_to(7, t) == 0, "no power command because of it");
    run(c, 1500);
    hear(c, reply(7, RED_OFF, 3));  // still off
    t = g_now;
    run(c, 9000);
    CHECK(powers_to(7, t) >= 1, "a later one counts");
  }
  { // the same after a reply that showed it on
    FastconController c;
    fresh(c);
    blue(c);
    run(c, 300);
    hear(c, reply(7, RED200, 1));
    hear(c, reply(7, RED_OFF, 2));
    const uint32_t t = g_now;
    run(c, 2000);
    CHECK(c.delivery_pending() == 1 && powers_to(7, t) == 0, "seen on: an old reply brings no power command");
  }
  { // switched off elsewhere meanwhile: left alone, but the next command must bring the power command
    FastconController c;
    lit_long_ago(c);
    hear(c, reply(7, RED200, 2));
    blue(c);
    run(c, 300);
    hear(c, reply(7, RED_OFF, 3));
    CHECK(count("overridden", 7) == 1, "someone else switched it off");
    const uint32_t t = g_now;
    run(c, 5000);
    CHECK(powers_to(7, t) == 0, "not undone");
    blue(c);
    run(c, 300);
    CHECK(powers_to(7, t) == 1, "the next command switches it on");
  }
  { // the same, but the "off" can be from before the power command just sent: no proof that the lamp is off
    FastconController c;
    fresh(c);
    set_red(c);
    run(c, 300);
    CHECK(powers_to(7, 0) == 1, "switched on");
    hear(c, reply(7, RED200, 1));
    blue(c);
    run(c, 1000);
    hear(c, reply(7, RED_OFF, 2));
    CHECK(count("overridden", 7) == 1, "neither blue nor what it showed before");
    const uint32_t t = g_now;
    blue(c);
    run(c, 1000);
    CHECK(powers_to(7, t) == 0, "the next command brings no power command: it could make a lit lamp flicker");
  }
}

// --- 21. a MELK scan holds the scanner ----------------------------------------------------------------------------
static void test_melk_scan_busy() {
  FastconController c;
  fresh(c);
  bool busy = true;
  c.set_external_scan_busy([&busy]() { return busy; });
  set_red(c);
  run(c, 30000);
  bool queried = false;
  for (auto &x : aired()) queried |= query_asks(x.second, 7);
  CHECK(!queried, "no delivery query while the MELK scan runs");
  CHECK(log_count("Not listening for replies") == 0, "so no 'not listening' warnings");
  CHECK(c.delivery_pending() == 1 && c.deliveries_[0].fast && c.deliveries_[0].query_due, "the query waits, resends go on");
  busy = false;
  run(c, 3000);
  queried = false;
  for (auto &x : aired(T0 + 30000)) queried |= query_asks(x.second, 7);
  CHECK(queried && c.pairing_, "the scan ends: the query goes out and the bridge listens");
}

// A command given from a callback of the same loop pass is stamped a little later than the pass's own time.
static void test_command_later_than_the_pass() {
  FastconController c;
  fresh(c);
  g_now = T0 + 3;
  set_red(c);
  c.delivery_loop_(T0);
  CHECK(reports.empty(), "a command 3 ms newer than the loop pass has not failed");
  CHECK(c.deliveries_.size() == 1, "and it is still waiting for its answer");
  if (c.deliveries_.size() == 1) {
    auto &d = c.deliveries_[0];
    CHECK(c.delivery_report_(d, "", "", "", T0).elapsed_ms == 0, "reported as 0 ms old");
    c.delivery_paused_ = true;  // pairing ended in that pass
    c.delivery_paused_at_ = T0 - 1000;
    const uint32_t due = d.next_at;
    c.delivery_pause_(T0);
    CHECK(d.next_at == due && d.paused_ms == 0, "pairing didn't hold back a command that is newer");
    FastconController::Delivery lends = d, waits;
    waits.waiting = true;
    c.deliveries_.push_back(waits);
    lends.slice_sends = 255;
    c.delivery_attempt_(lends, T0);
    CHECK(lends.waiting && lends.fast_used == 0, "one that lends its slot has used nothing of its fast phase");
    c.deliveries_.pop_back();
    c.delivery_attempt_(c.deliveries_[0], T0);
    CHECK(c.deliveries_[0].fast, "a resend in that pass doesn't end the fast phase");
    CHECK(!c.deliveries_[0].forward, "nor does it go relayed yet");
  }
  air.clear();
  run(c, 10000);
  size_t sent = 0;
  for (const auto &a : air) sent += is_control(decode(a.rf), 7);
  CHECK(sent >= 2, "it is sent again while the lamp is silent");
}

int main() {
  test_pairing_status_stays();
  test_command_later_than_the_pass();
  test_match_rule();
  test_schedule_rule();
  test_confirm_direct();
  test_any_reply_seq();
  test_missed_white();
  test_mismatch_resend();
  test_escalation();
  test_schedule_and_give_up();
  test_latest_wins_and_cancel();
  test_group_and_cap();
  test_no_readback();
  test_stale_reply();
  test_query_flow();
  test_only_allowed_frames();
  test_status();
  test_memory_bound();
  test_overridden();
  test_fast_slots();
  test_many_silent();
  test_power_cap();
  test_reply_before_lending();
  test_pairing_pause();
  test_resend_notices();
  test_reentrant_callback();
  test_stale_overflow();
  test_boundaries();
  test_rereview();
  test_off_while_on_wanted();
  test_melk_scan_busy();
  if (failures) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("delivery: all passed\n");
  return 0;
}
