// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Differential test of the delivery manager's off switch: with no `delivery:` block (the default) every Bluetooth
// call, and so every byte put on air, is exactly that of the code before the delivery manager (2e2dced). The
// scenario covers what the manager hooks: lamp_set (single, turn-on with the power command, off, a temporary group,
// several lamps one by one), another command for a light, status queries, verify_key and its listen, a light entity
// style queueCommand, state replies heard while listening (fresh and repeated), and the delivery actions.
// TRACE_LEN / TRACE_HASH were recorded by building this file against the 2e2dced sources with -DDELIVERY_TRACE_PRINT.
#include <array>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;

struct Ev { uint32_t t; char k; uint32_t x, y; };
static std::vector<Ev> evs;
static Bytes cur;
static Bytes all_bytes;  // every advertised payload, back to back
static uint32_t fnv(const Bytes &v) {
  uint32_t h = 2166136261u;
  for (uint8_t b : v) h = (h ^ b) * 16777619u;
  return h;
}
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  evs.push_back({g_now, 'A', fnv(cur), static_cast<uint32_t>(cur.size())});
  all_bytes.insert(all_bytes.end(), cur.begin(), cur.end());
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { evs.push_back({g_now, 'a', 0, 0}); return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *p) {
  evs.push_back({g_now, 'P', p->scan_interval, p->scan_window});
  return 0;
}
esp_err_t esp_ble_gap_start_scanning(uint32_t) { evs.push_back({g_now, 'S', 0, 0}); return 0; }
esp_err_t esp_ble_gap_stop_scanning() { evs.push_back({g_now, 's', 0, 0}); return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const std::array<uint8_t, 4> KEY = {0x5a, 0x17, 0xc3, 0x9e};
static const char *LAMPS = "7\t0\t43169\tA\n8\t0\t43169\tB\n9\t0\t43169\tC\n12\t2\t0\tD";

// A checksummed state reply from `addr` (kind 0, 6 data bytes), header sequence number `seq`.
static Bytes reply(uint8_t addr, const Bytes &data, uint8_t seq) {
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

// The delivery actions where they exist (the code before them has none).
template <class T> static auto status_(T &c, int) -> decltype(c.delivery_status({}), void()) { c.delivery_status({}); }
template <class T> static void status_(T &, long) {}
template <class T> static auto cancel_(T &c, int) -> decltype(c.delivery_cancel({}), void()) { c.delivery_cancel({7}); }
template <class T> static void cancel_(T &, long) {}

static void run(FastconController &c, int ms) {
  for (int i = 0; i < ms; i++) { g_now++; c.loop(); }
}
static void hear(FastconController &c, const Bytes &f) { c.pairing_handle_frame_(f.data(), f.size(), true); }

static const Bytes RED = {0x64, 0x00, 0xff, 0x00, 0x00, 0x00};
static const Bytes OFF = {0x00, 0x00, 0xff, 0x00, 0x00, 0x00};

// Since then a temporary group's selector is repeated for lamps an earlier group left behind: off here, so that
// everything else stays comparable.
template <class T> static auto selects_(T &c, int) -> decltype(c.set_group_selects(1), void()) { c.set_group_selects(1); }
template <class T> static void selects_(T &, long) {}

// It started with message number 0 then; now a start goes on with the number before it.
template <class T> static auto from_0_(T &c, int) -> decltype(c.numbers_started_ = true, void()) { c.numbers_started_ = true; }
template <class T> static void from_0_(T &, long) {}

// A temporary group's selector had the time as its number then; now it has a number of its own.
template <class T> static auto selector_(T &c, int n) -> decltype(c.nonce_started_ = true, void()) {
  c.nonce_started_ = true;
  c.nonce_ = static_cast<uint16_t>(g_now - n);
}
template <class T> static void selector_(T &, long) {}

static void scenario(FastconController &c) {
  selects_(c, 0);
  from_0_(c, 0);
  run(c, 20);
  c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);  // turn-on: power command first
  run(c, 400);
  c.lamp_set({7}, false, -1, -1, -1, -1, -1, -1);
  run(c, 300);
  selector_(c, 1);
  c.lamp_set({7, 8, 9}, true, 120, 0, 0, 255, -1, -1);  // a temporary group (same type and data)
  run(c, 600);
  c.lamp_set({8, 12}, true, 255, 0, 255, 0, -1, -1);  // different kinds: one by one
  run(c, 600);
  c.verify_key({7}, 1, 6);  // a listen with a query and its retries
  run(c, 300);
  hear(c, reply(7, OFF, 40));
  run(c, 5);
  hear(c, reply(7, OFF, 40));  // a repeat of the same reply
  c.lamp_set({7}, true, 200, 255, 0, 0, -1, -1);  // during the listen
  run(c, 1200);
  hear(c, reply(7, RED, 41));
  c.queueCommand(9, c.lamp_frame(9, {0x00}));  // as a light entity sends
  run(c, 800);
  c.query_state({8, 9}, 0);
  run(c, 400);
  hear(c, reply(8, RED, 9));
  status_(c, 0);
  cancel_(c, 0);
  c.lamp_set({12}, true, 50, -1, -1, -1, -1, -1);
  run(c, 9000);  // the listen ends; everything left goes out
  c.lamp_set({9}, true, 10, 10, 20, 30, -1, -1);
  run(c, 70000);  // well past a delivery's fast phase, had it been on
}

static uint32_t trace_hash() {
  uint32_t h = 2166136261u;
  for (auto &e : evs) {
    const uint32_t v[4] = {e.t, static_cast<uint32_t>(e.k), e.x, e.y};
    for (uint32_t w : v)
      for (int b = 0; b < 4; b++) h = (h ^ ((w >> (8 * b)) & 0xff)) * 16777619u;
  }
  return h;
}

// Recorded from 2e2dced (see the header).
static const size_t TRACE_LEN = 96;
static const uint32_t TRACE_HASH = 0xb76839e2;
static const uint32_t BYTES_HASH = 0xb6ce9c9d;

int main() {
  FastconController c;
  g_now = 100000;
  c.set_mesh_key(KEY);
  c.set_lamps(LAMPS);
  scenario(c);
  size_t adverts = 0;
  for (auto &e : evs) adverts += e.k == 'A';
#ifdef DELIVERY_TRACE_PRINT
  printf("TRACE_LEN %zu TRACE_HASH 0x%08x BYTES_HASH 0x%08x adverts %zu bytes %zu\n", evs.size(),
         (unsigned) trace_hash(), (unsigned) fnv(all_bytes), adverts, all_bytes.size());
  return 0;
#else
  printf("trace %zu calls, %zu adverts, %zu bytes on air\n", evs.size(), adverts, all_bytes.size());
  CHECK(evs.size() == TRACE_LEN && trace_hash() == TRACE_HASH,
        "delivery off: every BLE call (time, kind, advert hash) identical to 2e2dced");
  CHECK(fnv(all_bytes) == BYTES_HASH, "delivery off: every advertised byte identical to 2e2dced");
  CHECK(!c.delivery_enabled() && c.deliveries_.empty(), "delivery off: nothing tracked");
  // The harness can see a difference: the same scenario with the manager on puts other frames on air.
  const size_t off_len = evs.size();
  const uint32_t off_hash = trace_hash();
  evs.clear();
  all_bytes.clear();
  FastconController on;
  g_now = 100000;
  on.set_mesh_key(KEY);
  on.set_lamps(LAMPS);
  on.set_delivery(true);
  scenario(on);
  CHECK(evs.size() != off_len || trace_hash() != off_hash, "delivery on: the harness sees the difference");
  if (failures) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("delivery_diff: all passed\n");
  return 0;
#endif
}
