// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the lamp timers: list layout (fastcon_timers.h) and read, change, write, read back
// (fastcon_timers.cpp) against a simulated lamp that decodes the frames on air.
#include <array>
#include <cstdio>
#include <set>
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
using Key = std::array<uint8_t, 4>;
using Bytes = std::vector<uint8_t>;

static const Key K1 = {0x11, 0x22, 0x33, 0x44};
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

// --- simulated lamp 16 ---
static Bytes cur, stored;
static FastconController *bridge = nullptr;
static int writes = 0, reads = 0, deaf_reads = 0, deaf_writes = 0;
static std::set<uint8_t> seen;  // copies of one frame have the same sequence number and count once
static Bytes pending_reply;
static int fires_at_write = -1;  // slot index whose one-time timer runs right after the next write, heard or not

static Bytes payload_of(const Bytes &rf, uint8_t &seq) {
  Bytes tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  Bytes f(tmp.begin() + 15, tmp.end());
  if (f.size() < 24 || f[0] != 0xa5 || f[1] != 0x5a)
    return {};
  seq = f[3] ^ DEFAULT_ENCRYPT_KEY[1];
  Bytes p;
  for (int i = 0; i < 18; i++) p.push_back(f[6 + i] ^ K1[i & 3]);
  return p;
}
static void lamp_hears(const Bytes &rf) {
  uint8_t seq = 0;
  const Bytes p = payload_of(rf, seq);
  if (p.empty() || p[0] != 0 || p[2] != 16)
    return;
  if (!seen.insert(seq).second)
    return;
  if (p[1] == 0x55) {
    reads++;
    if (deaf_reads > 0) { deaf_reads--; return; }
    pending_reply = stored;
  } else if (p[1] == 0x53) {
    writes++;
    if (deaf_writes > 0) deaf_writes--;
    else stored.assign(p.begin() + 3, p.end());
    if (fires_at_write >= 0) stored[fires_at_write * 5] &= ~0x20;
    fires_at_write = -1;
  }
}
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { lamp_hears(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

// The lamp's answer as a real frame, through the bridge's reply decoder.
static void answer(FastconController &c, const Bytes &list, bool good_sum = true, const Key &key = K1) {
  // Group 0 with a bad checksum: with any other group the reply decoder already drops such a frame.
  Bytes p = {16, static_cast<uint8_t>(good_sum ? 0x01 : 0x00), 0xfc};
  p.insert(p.end(), list.begin(), list.end());
  uint8_t h[4] = {0x40, 0x07, key[3], 0};
  uint8_t sum = h[0] + h[1] + h[2];
  for (auto b : p) sum += b;
  h[3] = good_sum ? sum : sum + 1;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = h[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ key[i & 3];
  c.handle_reply_(f.data(), f.size(), 0);
}
struct Result { int light; std::string result; ColorTimerList list; };
static std::vector<Result> results;
static void run(FastconController &c, int ms) {
  for (int i = 0; i < ms; i++) {
    g_now++;
    c.loop();
    if (!pending_reply.empty()) { Bytes r = pending_reply; pending_reply.clear(); answer(c, r); }
  }
}
static void reset(FastconController &c, const Bytes &list, bool allow = true) {
  g_now += 100000;
  g_flash().clear();  // else the keys of the test before
  bridge = &c;
  stored = list;
  writes = reads = deaf_reads = deaf_writes = 0;
  seen.clear();
  fires_at_write = -1;
  pending_reply.clear();
  results.clear();
  c.set_mesh_key(K1);
  c.set_allow_persistent_commands(allow);
  c.setup();
  c.add_on_timers_callback([](int32_t l, const std::string &r, const ColorTimerList &t) { results.push_back({l, r, t}); });
}
static const Bytes APP = {0x77, 0x23, 0x64, 0xff, 0x00, 0xe7, 0x5e, 0x5a, 0x00, 0xff, 0, 0, 0, 0, 0};

static void test_layout() {
  ColorTimerList l;
  CHECK(color_timers_decode(APP, l) && color_timers_encode(l) == APP, "a list survives decode and encode");
  CHECK(l[0].hour == 23 && l[0].minute == 35 && l[0].enabled && l[0].on && !l[0].daily && !l[0].white &&
            l[0].brightness == 100 && l[0].a == 255 && l[0].b == 0, "slot 1: 23:35 once, red");
  CHECK(color_timer_text(l[0]) == "23:35 on once brightness=100 red=255 green=0 blue=0", "text of a color timer");
  CHECK(color_timer_text(l[1]) == "07:30 on daily brightness=90 warm=255 cold=0", "text of a white timer");
  CHECK(l[2].empty() && color_timer_text(l[2]) == "empty", "slot 3 is empty");
  Bytes all;
  for (int i = 0; i < 15; i++) all.push_back(static_cast<uint8_t>(0xff - i * 13));
  CHECK(color_timers_decode(all, l) && color_timers_encode(l) == all, "every bit survives, also bit 15");
  CHECK(!color_timers_decode(Bytes(14, 0), l) && !color_timers_decode(Bytes(16, 0), l), "only 15 bytes are a list");
  uint8_t h = 9, m = 9;
  for (const char *bad : {"24:00", "12:60", "7:30", "07-30", "07:3a", "", "07:300"})
    CHECK(!timer_time_parse(bad, h, m) && h == 9 && m == 9, bad);
  CHECK(timer_time_parse("23:59", h, m) && h == 23 && m == 59, "23:59");
  ColorTimer t;
  color_timer_set_rgb(t, 1, 1, 0);
  CHECK(t.a + t.b == 255, "red and green never add up to more than 255");
  color_timer_set_rgb(t, 0, 0, 200);
  CHECK(t.a == 0 && t.b == 0, "blue is what is left");
  color_timer_set_rgb(t, 255, 255, 255);
  CHECK(t.a == 85 && t.b == 85, "equal shares");
  ColorTimer once, ran;
  once.enabled = once.on = true;
  once.hour = 7; once.minute = 30; once.brightness = 90; once.a = 10; once.b = 20;
  ran = once;
  ran.enabled = false;
  CHECK(color_timer_done(ran, once) && !color_timer_done(once, once), "done: the same timer with the enabled bit cleared");
  ColorTimer x = ran;
  x.minute = 31;
  CHECK(!color_timer_done(x, once), "done: another minute is another timer");
  x = ran;
  x.daily = true;
  CHECK(!color_timer_done(x, once), "done: a daily timer that is off is not a one-time timer that ran");
  x = once;
  x.daily = true;
  CHECK(!color_timer_done(ran, x), "done: a daily timer never counts as done");
}
static void test_read() {
  FastconController c;
  reset(c, APP, false);
  c.timers_read(16);
  run(c, 3000);
  CHECK(results.size() == 1 && results[0].light == 16 && results[0].result == "ok" &&
            color_timers_encode(results[0].list) == APP, "read: the lamp's list");
  CHECK(writes == 0, "read: nothing written");
}
static void test_set_keeps_others() {
  FastconController c;
  reset(c, APP);
  c.timer_set(16, 3, "06:05", true, true, 64, 0, 0, 0, 200, 55);
  run(c, 15000);
  Bytes want = APP;
  want[10] = 0xe6; want[11] = 0x45; want[12] = 64; want[13] = 55; want[14] = 200;
  CHECK(stored == want, "set: slot 3 changed, slots 1 and 2 as they were");
  CHECK(results.size() == 1 && results[0].result == "ok" && color_timers_encode(results[0].list) == want, "set: confirmed");
  CHECK(writes == 1, "set: written once");
  results.clear();
  c.timer_clear(16, 1);
  run(c, 15000);
  for (int i = 0; i < 5; i++) want[i] = 0;
  CHECK(stored == want && results.size() == 1 && results[0].result == "ok", "clear: only slot 1");
}
static void test_same_is_not_written() {
  FastconController c;
  reset(c, APP);
  c.timer_clear(16, 3);
  run(c, 15000);
  CHECK(writes == 0 && results.size() == 1 && results[0].result == "ok", "no change: nothing written");
}
static void test_no_answer_no_write() {
  FastconController c;
  reset(c, APP);
  deaf_reads = 1000;
  c.timer_clear(16, 1);
  run(c, 40000);
  CHECK(writes == 0 && stored == APP, "no answer to the first read: never written");
  CHECK(results.size() == 1 && results[0].result == "no_answer", "no_answer reported");
}
static void test_lost_write() {
  FastconController c;
  reset(c, APP);
  deaf_writes = 1;
  c.timer_clear(16, 1);
  run(c, 30000);
  CHECK(writes == 2 && stored[0] == 0 && results.size() == 1 && results[0].result == "ok", "a lost write is sent again");
  FastconController d;
  reset(d, APP);
  deaf_writes = 1000;
  d.timer_clear(16, 1);
  run(d, 60000);
  if (writes != 4 || results.size() != 1) printf("writes %d reads %d results %u\n", writes, reads, (unsigned) results.size());
  CHECK(writes == 4 && results.size() == 1 && results[0].result == "not_confirmed", "gives up after 4 writes");
}
static void test_stale_and_bad_replies() {
  FastconController c;
  reset(c, APP);
  c.timer_clear(16, 1);
  run(c, 15000);
  results.clear();
  writes = 0;
  c.timer_clear(16, 2);
  answer(c, APP);  // a late copy of the reply from before the first change
  run(c, 15000);
  CHECK(stored == Bytes(15, 0), "a late copy of an older reply does not bring back a cleared timer");
  FastconController e;
  reset(e, APP);
  e.timer_clear(16, 1);
  while (results.empty() && g_now < 100000000) run(e, 1);
  deaf_reads = 1;  // so that only the late copy could answer the next question
  e.timer_clear(16, 2);
  run(e, 1500);
  answer(e, APP);  // lamps repeat a reply for about 2 s
  run(e, 20000);
  CHECK(stored == Bytes(15, 0), "the next question waits until the lamp has stopped repeating older replies");
  FastconController d;
  reset(d, APP);
  deaf_reads = 1000;
  d.timer_clear(16, 1);
  run(d, 2000);
  answer(d, APP, false);
  run(d, 3000);
  CHECK(writes == 0, "a reply without a matching checksum is not the basis of a write");
}
// APP's slot 1 is a one-time timer. The lamp clears its enabled bit when it runs, here while the bridge changes a slot.
static void test_one_time_timer_runs_meanwhile() {
  Bytes want = APP;
  want[0] = 0x57;  // slot 1 has run
  want[10] = 0xe6; want[11] = 0x45; want[12] = 64; want[13] = 55; want[14] = 200;
  {
    FastconController c;
    reset(c, APP);
    fires_at_write = 0;
    c.timer_set(16, 3, "06:05", true, true, 64, 0, 0, 0, 200, 55);
    run(c, 60000);
    CHECK(stored == want && writes == 1, "another slot's timer ran after the write: not written again");
    CHECK(results.size() == 1 && results[0].result == "ok" && !results[0].list[0].enabled, "and the change is confirmed");
  }
  {
    FastconController c;
    reset(c, APP);
    fires_at_write = 0;
    deaf_writes = 1;
    c.timer_set(16, 3, "06:05", true, true, 64, 0, 0, 0, 200, 55);
    run(c, 60000);
    CHECK(stored == want && writes == 2, "it ran and the write was lost: the second write leaves it off");
    CHECK(results.size() == 1 && results[0].result == "ok", "and is confirmed");
  }
  {
    FastconController c;
    reset(c, APP);
    fires_at_write = 2;
    c.timer_set(16, 3, "06:05", true, false, 64, 0, 0, 0, 200, 55);
    run(c, 60000);
    CHECK(writes == 1 && stored[10] == 0x46 && results.size() == 1 && results[0].result == "ok",
          "the timer just set has already run: confirmed, not set again");
  }
  {
    FastconController c;
    Bytes done = APP;
    done[0] = 0x57;
    reset(c, done);
    deaf_writes = 1;
    c.timer_set(16, 1, "23:35", true, false, 100, 255, 0, 0, 0, 0);
    run(c, 60000);
    CHECK(writes == 2 && stored == APP && results.size() == 1 && results[0].result == "ok",
          "setting a timer that has run once more: a lost write is not taken for a timer that ran");
  }
  {
    FastconController c;
    reset(c, APP);
    deaf_writes = 1;
    c.timer_clear(16, 2);
    while (c.timer_job_.phase != FastconController::TimerJob::Phase::ASK) run(c, 1);
    deaf_reads = 1000;
    while (c.timer_job_.phase != FastconController::TimerJob::Phase::VERIFY) run(c, 1);
    run(c, 3900);
    answer(c, APP);     // the check's answer comes late,
    stored[0] = 0x57;   // then the timer runs,
    for (int i = 0; i < 20; i++) { run(c, 100); answer(c, APP); }  // while the lamp still repeats that answer
    deaf_reads = 0;
    run(c, 60000);
    CHECK(stored[0] == 0x57 && stored[5] == 0 && results.size() == 1 && results[0].result == "ok",
          "repeats of the check's answer are not the basis of the next write");
  }
  {
    FastconController c;
    reset(c, APP);
    deaf_writes = 1;
    c.timer_clear(16, 1);
    while (writes == 0) run(c, 1);
    deaf_reads = 1000;
    run(c, 60000);
    CHECK(writes == 1 && results.size() == 1 && results[0].result == "not_confirmed",
          "silent after a write: not written blindly, and not reported as unchanged");
  }
}
static void test_other_key() {
  const Key k2 = {0xa1, 0xb2, 0xc3, 0xd4};
  FastconController c;
  reset(c, APP);
  c.set_key(2, "a1b2c3d4", false);
  c.set_light_kvno({16}, 1);
  deaf_reads = 1000;
  c.timers_read(16);
  run(c, 1000);
  answer(c, Bytes(15, 0), true, k2);
  run(c, 1000);
  CHECK(results.empty(), "lamp 16 of the other key is not this lamp 16");
  answer(c, APP);
  run(c, 10);
  CHECK(results.size() == 1 && results[0].result == "ok", "its own answer counts");
  results.clear();
  run(c, 10000);
  c.timer_clear(16, 1);
  run(c, 1000);
  answer(c, Bytes(15, 0), true, k2);
  run(c, 5000);
  CHECK(writes == 0, "and the other lamp's list is never written to it");
}
static void test_refused() {
  FastconController c;
  reset(c, APP, false);
  c.timer_clear(16, 1);
  run(c, 10000);
  CHECK(writes == 0 && reads == 0, "a change needs allow_persistent_commands");
  CHECK(results.size() == 1 && results[0].light == 16 && results[0].result == "refused", "and that is reported");
  results.clear();
  c.set_allow_persistent_commands(true);
  c.timer_set(16, 0, "07:30", true, true, 100, 255, 0, 0, 0, 0);
  c.timer_set(16, 4, "07:30", true, true, 100, 255, 0, 0, 0, 0);
  c.timer_set(0, 1, "07:30", true, true, 100, 255, 0, 0, 0, 0);
  c.timer_set(16, 1, "7:30", true, true, 100, 255, 0, 0, 0, 0);
  c.timer_set(16, 1, "07:30", true, true, 0, 255, 0, 0, 0, 0);
  c.timer_set(16, 1, "07:30", true, true, 128, 255, 0, 0, 0, 0);
  c.timer_set(16, 1, "07:30", true, true, 100, 0, 0, 0, 0, 0);
  c.timer_set(16, 1, "07:30", true, true, 100, 255, 0, 0, 255, 0);
  c.timer_set(16, 1, "07:30", true, true, 100, 256, 0, 0, 0, 0);
  run(c, 10000);
  CHECK(writes == 0 && reads == 0, "bad values are refused before anything is sent");
  CHECK(results.size() == 9, "each refused call is reported");
  for (const auto &r : results) CHECK(r.result == "refused", "as refused");
  results.clear();
  c.timers_read(70000);
  CHECK(results.size() == 1 && results[0].light == 70000 && results[0].result == "refused", "with the light ID as given");
  results.clear();
  c.timers_read(16);
  c.timers_read(17);
  CHECK(results.size() == 1 && results[0].light == 17 && results[0].result == "refused", "one timer command at a time");
}

// Pairing may give the light ID to another lamp: a timer command that is still running ends.
static void test_pairing_ends_it() {
  for (bool written : {false, true}) {
    FastconController c;
    reset(c, APP);
    deaf_reads = written ? 0 : 1000;
    c.timer_clear(16, 1);
    run(c, 1500);
    CHECK(writes == (written ? 1 : 0), "pairing: before it");
    deaf_reads = 1000;
    const int asked = reads;
    c.start_pairing({30}, 60, "", "", false);
    CHECK(c.pairing_ && !c.listen_only_, "pairing starts");
    answer(c, APP);  // in the same moment
    run(c, 30000);
    CHECK(reads == asked && writes == (written ? 1 : 0), "pairing: nothing more is asked or written");
    CHECK(results.size() == 1 && results[0].result == (written ? "not_confirmed" : "no_answer"), "pairing: one result");
    CHECK(c.pairing_ && !c.listen_only_, "pairing goes on");
    results.clear();
    c.timers_read(16);
    CHECK(results.size() == 1 && results[0].result == "refused", "refused while pairing");
    c.stop_pairing();
    deaf_reads = 0;
    c.timers_read(16);
    run(c, 10000);
    CHECK(results.size() == 2 && results[1].result == "ok", "possible again after it");
  }
}
// Lamps ignore a number they have heard. `seen` keeps them here across restarts of the bridge.
static void test_after_a_restart() {
  static const Key key = K1;
  const Bytes empty(15, 0);
  {
    FastconController c;
    reset(c, APP);
  }
  for (int start = 0; start < 6; start++) {
    results.clear();
    writes = 0;
    stored = APP;
    FastconController c;
    c.set_mesh_key(key);
    c.set_allow_persistent_commands(true);
    c.setup();
    c.add_on_timers_callback([](int32_t l, const std::string &r, const ColorTimerList &t) { results.push_back({l, r, t}); });
    c.timer_clear(16, 1);
    run(c, 4000);
    CHECK(reads == 2 * (start + 1) && writes == 1, "after a restart the lamp hears the first question and write");
    CHECK(results.size() == 1 && results[0].result == "ok" && stored[0] == 0, "and the change is confirmed");
  }
}
// With query_listen, a question to lamps and a timer command at once: the listen lasts as long as the longer one needs.
static void test_beside_query_listen() {
  FastconController c;
  reset(c, APP);
  c.set_query_listen(4);
  deaf_reads = 1;  // answers a retry
  c.query_state({17}, 0);
  c.timers_read(16);
  run(c, 100);
  c.query_retry_answered_(17, 0, c.light_kvno(17));
  run(c, 5000);
  CHECK(results.size() == 1 && results[0].result == "ok" && reads == 2, "the answered question doesn't end the timer's listen");
  FastconController d;
  reset(d, APP);
  d.set_query_listen(4);
  d.timers_read(16);
  run(d, 100);
  const uint32_t until = d.pairing_until_;
  d.query_state({17}, 0);
  run(d, 100);
  d.query_retry_answered_(17, 0, d.light_kvno(17));
  run(d, 100);
  CHECK(d.pairing_ && d.pairing_until_ == until, "nor one asked later");
}

int main() {
  test_layout();
  test_read();
  test_set_keeps_others();
  test_same_is_not_written();
  test_no_answer_no_write();
  test_lost_write();
  test_stale_and_bad_replies();
  test_one_time_timer_runs_meanwhile();
  test_other_key();
  test_refused();
  test_pairing_ends_it();
  test_after_a_restart();
  test_beside_query_listen();
  printf(failures ? "%d timer checks failed\n" : "timer checks passed\n", failures);
  return failures != 0;
}
