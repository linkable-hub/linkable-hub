// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of scan sharing with the MELK scan (components/elk_bledom): scan_busy_reason() names FastCon's scan (pairing,
// listen, pairing watch) and nothing else; while the other component scans (set_external_scan_busy), pairing, listen,
// the listen after a query and the pairing watch scan do not start, and nothing else changes.
#include <array>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <deque>
#include <functional>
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

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;

static int adverts_sent = 0;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *, uint32_t) { return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { adverts_sent++; return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
static int scan_param_sets = 0;
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { scan_param_sets++; return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static bool same(const char *a, const char *b) { return a != nullptr && b != nullptr && strcmp(a, b) == 0; }

int main() {
  // 1. scan_busy_reason: one reason per FastCon scan, nullptr when there is none.
  {
    FastconController c;
    c.set_mesh_key({1, 2, 3, 4});
    g_now = 1000;
    CHECK(c.scan_busy_reason() == nullptr, "no scan: not busy");
    c.listen(10);
    CHECK(same(c.scan_busy_reason(), "a FastCon listen is running"), "listen named");
    c.stop_pairing();
    CHECK(c.scan_busy_reason() == nullptr, "listen ended: not busy");
    c.start_pairing({5}, 10, "");
    CHECK(same(c.scan_busy_reason(), "FastCon pairing is running"), "pairing named");
    c.clear_pairing();
    CHECK(c.scan_busy_reason() == nullptr, "pairing cleared: not busy");
    c.listen_for_replies_(4);
    CHECK(same(c.scan_busy_reason(), "a FastCon listen is running"), "the listen after a query is named");
    c.stop_pairing();
    c.set_pairing_watch(true);
    c.loop();
    CHECK(c.scanning_ && same(c.scan_busy_reason(), "the FastCon pairing watch scan is running"), "watch scan named");
  }

  // 2. While the MELK scan runs: everything that would start a FastCon scan is refused, and changes nothing.
  {
    FastconController c;
    c.set_mesh_key({1, 2, 3, 4});
    bool melk = true;
    int asked = 0;
    c.set_external_scan_busy([&]() { asked++; return melk; });
    g_now = 1000;
    const int sets = scan_param_sets;
    c.start_pairing({5}, 10, "");
    CHECK(!c.pairing_ && !c.scanning_ && scan_param_sets == sets, "pairing refused");
    c.pair_device(5, 10, "123456789012", false);
    CHECK(!c.pairing_ && !c.scanning_, "pair_device refused");
    c.listen(10);
    CHECK(!c.pairing_ && !c.listen_only_ && !c.scanning_ && scan_param_sets == sets, "listen refused");
    c.listen_for_replies_(4);
    CHECK(!c.pairing_ && !c.scanning_ && scan_param_sets == sets, "the listen after a query refused");
    c.set_pairing_watch(true);
    for (int k = 0; k < 5; k++) {
      g_now += 1000;
      c.loop();
    }
    CHECK(!c.scanning_ && scan_param_sets == sets, "the watch scan waits");
    CHECK(c.scan_busy_reason() == nullptr, "FastCon reports no scan of its own meanwhile");
    CHECK(adverts_sent == 0, "nothing sent");
    CHECK(asked > 0, "the busy check was asked");
    // The MELK scan ends: the watch scan starts on the next loop pass, and pairing works again.
    melk = false;
    g_now += 1000;
    c.loop();
    CHECK(c.scanning_ && c.scan_light_ && scan_param_sets == sets + 1, "watch scan starts after the MELK scan");
    c.start_pairing({5}, 10, "");
    CHECK(c.pairing_ && c.scanning_ && !c.scan_light_, "pairing allowed again");
    c.stop_pairing();
  }

  // 3. Without the hook (no elk_bledom in the firmware) nothing changes: listen starts as before.
  {
    FastconController c;
    c.set_mesh_key({1, 2, 3, 4});
    g_now = 1000;
    CHECK(!c.external_scan_busy_now_(), "no hook: never busy");
    c.listen(10);
    CHECK(c.pairing_ && c.listen_only_ && c.scanning_, "listen runs without the hook");
    c.stop_pairing();
  }

  printf(failures ? "FAILED %d\n" : "scanshare: all ok\n", failures);
  return failures;
}
