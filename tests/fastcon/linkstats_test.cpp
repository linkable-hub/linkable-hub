// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the link measurement tools (fastcon_linkstats.h / .cpp): the exact bytes of frames sent with the
// forward (relay) flag cleared, unchanged bytes for the normal paths, the per-light bookkeeping (answers, latency,
// expiry, answer-rate window, RSSI, sources), the memory bound (LRU), the reset, and the controller path from a
// query on air to a reply advert carrying an address and RSSI. Addresses here are made up (BE:28:4A:00:00:xx).
#include <array>
#include <climits>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;

static std::vector<Bytes> air;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { air.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s (line %d)\n", msg, __LINE__); failures++; } } while (0)

static const Key KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};  // the protocol's fixed header key (protocol.h)

// --- independent reference encoders ---------------------------------------------------------------------------
// Body: header [type<<4 | high | fwd<<7, seq, key[3], checksum] (header XOR the fixed header key), data XOR key.
static Bytes ref_body(uint8_t type, uint8_t high, bool fwd, uint8_t seq, const Bytes &data) {
  uint8_t h[4] = {static_cast<uint8_t>((fwd ? 0x80 : 0) | (type << 4) | (high & 0x0f)), seq, KEY[3], 0};
  uint8_t sum = h[0] + h[1] + h[2];
  for (uint8_t b : data) sum += b;
  h[3] = sum;
  Bytes body;
  for (int i = 0; i < 4; i++) body.push_back(h[i] ^ HDR_KEY[i]);
  for (size_t i = 0; i < data.size(); i++) body.push_back(data[i] ^ KEY[i & 3]);
  return body;
}
// Old-protocol (short) frame, as the light entities send it.
static Bytes ref_short(uint8_t type, uint8_t high, bool fwd, uint8_t seq, const Bytes &data) {
  return prepare_payload({0xC1, 0xC2, 0xC3}, ref_body(type, high, fwd, seq, data));
}
// New-protocol (long, a5 5a) frame.
static Bytes ref_long(uint8_t type, bool fwd, uint8_t seq, const Bytes &data) {
  Bytes buf(15, 0);
  buf.push_back(0xa5);
  buf.push_back(0x5a);
  const Bytes body = ref_body(type, 0, fwd, seq, data);
  buf.insert(buf.end(), body.begin(), body.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  return Bytes(buf.begin() + 15, buf.end());
}
// lamp_frame's inner payload for one lamp.
static Bytes inner(uint8_t id, const Bytes &light_data) {
  Bytes r(12, 0);
  r[0] = static_cast<uint8_t>(2 | ((light_data.size() + 1) << 4));
  r[1] = id;
  std::copy(light_data.begin(), light_data.end(), r.begin() + 2);
  return r;
}
// Plain header byte 0 of a long frame on air (whitening undone), or -1.
static int long_header0(const Bytes &rf) {
  Bytes tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  if (tmp.size() < 15 + 2 + 4 || tmp[15] != 0xa5 || tmp[16] != 0x5a) return -1;
  return tmp[17] ^ HDR_KEY[0];
}

static std::vector<Bytes> queued(FastconController &c) {
  std::vector<Bytes> out;
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      for (auto &p : sub.packets) out.push_back(p.data);
  return out;
}

static void fresh(FastconController &c) {
  c.set_mesh_key(KEY);
  c.set_repeats(1);
  c.numbers_started_ = true;  // message numbers from 0: the frames here are compared byte by byte
}

// --- 1. bytes ----------------------------------------------------------------------------------------------------
static void test_bytes_single() {
  const Bytes data = {0x80 | 127, 0, 0xff, 0, 0, 0};  // on, full brightness, red
  for (int direct = 0; direct < 2; direct++) {
    FastconController c;
    fresh(c);
    if (direct) c.lamp_set_direct({7}, true, 255, 255, 0, 0, 0, 0);
    else c.lamp_set({7}, true, 255, 255, 0, 0, 0, 0);
    const auto q = queued(c);
    CHECK(q.size() == 2, "power + state frames");
    if (q.size() != 2) continue;
    const bool fwd = !direct;
    CHECK(q[0] == ref_short(5, 0, fwd, 0, inner(7, {0x80})), direct ? "direct power frame bytes" : "power frame unchanged");
    CHECK(q[1] == ref_short(5, 0, fwd, 1, inner(7, data)), direct ? "direct state frame bytes" : "state frame unchanged");
  }
  // The header byte itself, as a literal: type 5, high 0 -> 0xd0 relayed, 0x50 direct.
  CHECK(ref_body(5, 0, true, 0, {})[0] == (0xd0 ^ 0x5e) && ref_body(5, 0, false, 0, {})[0] == (0x50 ^ 0x5e),
        "header byte 0 literal");
  // A literal of the whole direct power frame (checksum 0x50+0x00+0x44+0x22+0x07+0x80 = 0x3d, then RF framing).
  {
    FastconController c;
    fresh(c);
    c.lamp_set_direct({7}, true, 255, 255, 0, 0, 0, 0);
    const Bytes want_body = {0x50 ^ 0x5e, 0x00 ^ 0x36, 0x44 ^ 0x7b, 0x3d ^ 0xc4, 0x22 ^ 0x11, 0x07 ^ 0x22,
                             0x80 ^ 0x33, 0x00 ^ 0x44, 0x00 ^ 0x11, 0x00 ^ 0x22, 0x00 ^ 0x33, 0x00 ^ 0x44,
                             0x00 ^ 0x11, 0x00 ^ 0x22, 0x00 ^ 0x33, 0x00 ^ 0x44};
    const auto q = queued(c);
    CHECK(!q.empty() && q[0] == prepare_payload({0xC1, 0xC2, 0xC3}, want_body), "direct power frame literal");
    // The scope ends with the call: the next command relays again.
    c.lamp_set({8}, false, -1, -1, -1, -1, -1, -1);
    const auto q2 = queued(c);
    CHECK(q2.size() == 3 && q2.back() == ref_short(5, 0, true, 2, inner(8, {0x00})), "forward restored after the call");
  }
}

static void test_bytes_group_and_query() {
  // Two lamps of one type: temporary group 253 (a long selector frame + a short control frame), all direct.
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA\n9\t0\t43169\tB");
  c.lamp_set_direct({7, 9}, false, -1, -1, -1, -1, -1, -1);
  auto q = queued(c);
  CHECK(q.size() == 2, "group: selector + control");
  if (q.size() == 2) {
    CHECK(long_header0(q[0]) == 0x50, "group selector direct");
    Bytes control(12, 0);
    control[0] = static_cast<uint8_t>(0x03 | ((1 + 3) << 4));
    control[1] = 43169 & 0xff;
    control[2] = 43169 >> 8;
    control[3] = 0xFD;
    control[4] = 0x00;
    CHECK(q[1] == ref_short(5, 0, false, 1, control), "group control frame bytes (direct)");
  }
  // Status query: exact long-frame bytes, relayed (unchanged) and direct.
  for (int direct = 0; direct < 2; direct++) {
    FastconController d;
    fresh(d);
    if (direct) d.query_state_direct({7}, 0);
    else d.query_state({7}, 0);
    Bytes payload(18, 0);
    payload[1] = 0x40;
    payload[4] = 7;
    payload[5] = 0x01;
    const auto qq = queued(d);
    CHECK(qq.size() == 1 && qq[0] == ref_long(5, !direct, 0, payload),
          direct ? "direct status query bytes" : "status query bytes unchanged");
    CHECK(!d.forward_off_, "scope ends with the call");
  }
}

static void test_retry_keeps_flag() {
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA");
  c.set_query_retries(1);
  c.listen(10);
  c.query_state_direct({7}, 0);
  c.query_state({7}, 0);
  CHECK(c.query_retry_list_.size() == 2, "a direct and a relayed query of the same lights are two retry entries");
  air.clear();
  for (int i = 0; i < 4000; i++) { g_now++; c.loop(); }
  int direct = 0, relayed = 0;
  for (const auto &f : air) {
    const int h = long_header0(f);
    if (h == 0x50) direct++;
    if (h == 0xd0) relayed++;
  }
  // Each query: the original and its one retry (repeats 1, query_retries 1).
  CHECK(direct == 2 && relayed == 2, "retries keep the flag their query was sent with");
  c.stop_pairing();
}

// --- 2. table bookkeeping ----------------------------------------------------------------------------------------
static const uint8_t A1[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x01};
static const uint8_t A2[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x02};
static const uint16_t STATE = 1u << 0 | 1u << 11;

static void test_table() {
  LinkStatsTable t;
  int8_t r1 = -60, r2 = -80, r3 = -71;
  t.query_aired(5, true, STATE, 1000);
  t.reply_heard(5, 1, 1100, &r1, A1);  // kind 1 does not answer a status query
  const auto *e = t.find(5);
  CHECK(e && e->open && e->answered() == 0 && e->replies == 1, "other kind: reply counted, query still open");
  t.reply_heard(5, 0, 1150, &r2, A2);
  CHECK(e->answered() == 1 && !e->open && e->lat_min == 150 && e->lat_max == 150, "answered, latency 150");
  t.reply_heard(5, 0, 1300, &r3, A1);  // a repeat of the reply: no second answer
  CHECK(e->answered() == 1 && e->lat_count == 1 && e->replies == 3, "repeats are replies, not answers");
  CHECK(e->rssi_min == -80 && e->rssi_max == -60 && e->rssi_count == 3 && e->rssi_sum == -211, "rssi min/max/sum");
  CHECK(e->source_count == 2 && !e->sources_more, "two distinct sources");
  CHECK(e->rate_pct() == 100 && e->window_n == 1, "rate 100% of 1");

  // Expiry boundary: open exactly ANSWER_MS later is still answerable; one ms more is not.
  t.query_aired(5, false, STATE, 2000);
  t.expire(2000 + LinkStatsTable::ANSWER_MS);
  CHECK(e->open, "still open at ANSWER_MS");
  t.reply_heard(5, 0, 2000 + LinkStatsTable::ANSWER_MS, nullptr, nullptr);
  CHECK(e->mode[0].answered == 1 && e->lat_max == LinkStatsTable::ANSWER_MS, "answered at the boundary (direct)");
  CHECK(e->rssi_count == 3 && e->source_count == 2 && e->replies == 4, "unknown advert: reply only");
  t.query_aired(5, false, STATE, 10000);
  t.expire(10000 + LinkStatsTable::ANSWER_MS + 1);
  CHECK(!e->open && e->mode[0].queries == 2 && e->mode[0].answered == 1, "expired: unanswered");
  t.reply_heard(5, 0, 10000 + LinkStatsTable::ANSWER_MS + 2, nullptr, nullptr);
  CHECK(e->answered() == 2, "a late reply answers nothing");
  CHECK(e->rate_pct() == 67 && e->window_n == 3, "rate 2/3 = 67%");

  // A reply more than ANSWER_MS late answers nothing, even with no expire() in between.
  {
    LinkStatsTable late;
    late.query_aired(4, true, STATE, 100);
    late.reply_heard(4, 0, 100 + LinkStatsTable::ANSWER_MS + 1, nullptr, nullptr);
    CHECK(late.find(4)->answered() == 0 && late.find(4)->window_n == 1 && late.find(4)->rate_pct() == 0,
          "a late reply without expire(): a miss");
    // Sequence numbers: a repeat of the reply heard last never answers; a new one does.
    late.reply_heard(4, 0, 200000, nullptr, nullptr, 9);
    late.query_aired(4, true, STATE, 200100);
    late.reply_heard(4, 0, 200130, nullptr, nullptr, 9);
    CHECK(late.find(4)->open && late.find(4)->answered() == 0 && late.find(4)->replies == 3, "same seq: a repeat");
    late.reply_heard(4, 0, 200150, nullptr, nullptr, 10);
    CHECK(!late.find(4)->open && late.find(4)->answered() == 1 && late.find(4)->lat_min == 50, "new seq answers");
    late.query_aired(4, true, STATE, 200200);
    late.reply_heard(4, 0, 200210, nullptr, nullptr, -1);
    CHECK(late.find(4)->answered() == 2, "unknown seq answers");
  }

  // A new query while one is open closes the old one as unanswered.
  t.query_aired(5, true, STATE, 20000);
  t.query_aired(5, true, STATE, 20500);
  t.reply_heard(5, 11, 20600, nullptr, nullptr);
  CHECK(e->mode[1].queries == 3 && e->mode[1].answered == 2 && e->lat_min == 100, "re-aired: old unanswered, new by kind 11");
  CHECK(e->window_n == 5 && e->rate_pct() == 60, "the re-aired query finished as a miss: 3 of 5");
  // Averages through the report.
  CHECK(e->lat_sum == 150 + LinkStatsTable::ANSWER_MS + 100 && e->lat_count == 3, "latency sum");

  // Sources: a fifth distinct address sets sources_more; known ones never do.
  LinkStatsTable s;
  for (uint8_t i = 1; i <= 5; i++) {
    uint8_t a[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, i};
    s.reply_heard(9, 0, i, nullptr, a);
    s.reply_heard(9, 0, i, nullptr, a);
    CHECK(s.find(9)->sources_more == (i == 5), "sources_more only after SOURCES_MAX");
  }
  CHECK(s.find(9)->source_count == LinkStatsTable::SOURCES_MAX, "sources bounded");

  // Window: the last 16 finished queries only.
  LinkStatsTable w;
  uint32_t now = 0;
  for (int i = 0; i < 16; i++) { w.query_aired(3, true, STATE, now += 10); }  // 15 closed unanswered + 1 open
  w.reply_heard(3, 0, now + 1, nullptr, nullptr);                            // 16th answered
  CHECK(w.find(3)->window_n == 16 && w.find(3)->rate_pct() == 6, "1 of 16 = 6%");
  for (int i = 0; i < 16; i++) { w.query_aired(3, true, STATE, now += 10); w.reply_heard(3, 0, now + 1, nullptr, nullptr); }
  CHECK(w.find(3)->rate_pct() == 100 && w.find(3)->queries() == 32 && w.find(3)->answered() == 17,
        "old misses roll out of the window; totals keep them");
}

// Delivery effort: attempts to first answer and copies heard per reply.
static void test_effort_table() {
  LinkStatsTable t;
  // Relayed query: first send missed, first retry (attempt 2) answered.
  t.query_aired(7, true, STATE, 1000, 1);
  t.query_aired(7, true, STATE, 2500, 2);
  t.reply_heard(7, 0, 2600, nullptr, nullptr, 1);
  const auto *e = t.find(7);
  CHECK(e->mode[1].att_count == 1 && e->mode[1].att_min == 2 && e->mode[1].att_max == 2 && e->mode[1].att_hist[1] == 1,
        "answered at attempt 2");
  // An "all lamps" retry re-asks 7 after it answered: a query, answered, but no second attempts sample.
  t.query_aired(7, true, STATE, 4000, 3);
  t.reply_heard(7, 0, 4100, nullptr, nullptr, 2);
  CHECK(e->mode[1].answered == 2 && e->mode[1].att_count == 1, "a re-ask of an answered query adds no attempt");
  // A new query (attempt 1) answered at once.
  t.query_aired(7, true, STATE, 9000, 1);
  t.reply_heard(7, 0, 9050, nullptr, nullptr, 3);
  CHECK(e->mode[1].att_count == 2 && e->mode[1].att_sum == 3 && e->mode[1].att_min == 1 &&
            e->mode[1].att_hist[0] == 1 && e->mode[1].att_hist[1] == 1,
        "attempts 2 then 1: min 1, sum 3");
  // Direct: answered at attempt 6, counted in the 4+ bin and under direct only.
  t.query_aired(7, false, STATE, 20000, 6);
  t.reply_heard(7, 0, 20010, nullptr, nullptr, 4);
  CHECK(e->mode[0].att_count == 1 && e->mode[0].att_max == 6 && e->mode[0].att_hist[3] == 1 &&
            e->mode[1].att_count == 2,
        "attempt 6: 4+ bin, direct only");
  // A miss never adds an attempt; nor does an unanswered chain.
  t.query_aired(7, false, STATE, 30000, 1);
  t.expire(30000 + LinkStatsTable::ANSWER_MS + 1);
  CHECK(e->mode[0].att_count == 1, "unanswered: no attempt");
  // A relayed retry seen without its first send (sent while nothing listened): attempt 2 after the last relayed
  // query's attempt 3 is a new query, so its answer is an attempts sample.
  t.query_aired(7, true, STATE, 50000, 3);
  t.reply_heard(7, 0, 50010, nullptr, nullptr, 6);
  const uint32_t before = e->mode[1].att_count;
  t.query_aired(7, true, STATE, 60000, 2);
  t.reply_heard(7, 0, 60010, nullptr, nullptr, 7);
  CHECK(e->mode[1].att_count == before + 1 && e->mode[1].att_hist[1] == 2, "a lower attempt starts a new query");
  t.query_aired(7, true, STATE, 70000, 2);  // the same attempt number again: also a new query
  t.reply_heard(7, 0, 70010, nullptr, nullptr, 8);
  CHECK(e->mode[1].att_count == before + 2 && e->mode[1].att_hist[1] == 3, "an equal attempt starts a new query");
  // attempt 0 is read as 1.
  t.query_aired(7, false, STATE, 40000, 0);
  t.reply_heard(7, 0, 40010, nullptr, nullptr, 5);
  CHECK(e->mode[0].att_min == 1 && e->mode[0].att_hist[0] == 1, "attempt 0 counts as the first send");

  // Copies per reply: seq 1 x3, seq 2 x5 (both remembered), one unknown seq (a reply of its own).
  LinkStatsTable b;
  for (int i = 0; i < 3; i++) b.reply_heard(9, 0, 100 + i, nullptr, nullptr, 1);
  for (int i = 0; i < 5; i++) b.reply_heard(9, 0, 200 + i, nullptr, nullptr, 2);
  b.reply_heard(9, 0, 300, nullptr, nullptr, -1);
  const auto *f = b.find(9);
  CHECK(f->bursts == 1 && f->copies_sum == 1 && f->copy_bursts() == 3 && f->copy_total() == 9 && f->copy_max() == 5,
        "3 replies, 9 copies, max 5 (two still remembered)");
  // N4: a late relayed copy of reply 1 after reply 2's burst is still a repeat of reply 1 (within REPEAT_MS).
  b.query_aired(9, true, STATE, 400);
  b.reply_heard(9, 0, 450, nullptr, nullptr, 1);
  CHECK(f->open && f->answered() == 0 && f->copy_bursts() == 3 && f->copy_total() == 10,
        "an earlier reply's late copy: a repeat (answers nothing, adds a copy to reply 1)");
  // The same seq more than REPEAT_MS after that reply's last copy is a new reply (sequence numbers wrap).
  b.reply_heard(9, 0, 450 + LinkStatsTable::REPEAT_MS + 1, nullptr, nullptr, 2);
  CHECK(f->answered() == 1 && f->bursts == 2 && f->copies_max == 5 && f->copy_bursts() == 4,
        "seq 2 too late: a new reply (answers; the old seq 2 burst of 5 finished)");
  b.query_aired(9, true, STATE, 10000);
  b.reply_heard(9, 0, 10000 + 1, nullptr, nullptr, 1);  // seq 1 last heard at 450: long ago, a new reply
  CHECK(f->answered() == 2 && f->bursts == 3 && f->copies_sum == 10 && f->copy_bursts() == 5,
        "seq 1 after REPEAT_MS answers; its old burst (4) finished");
  b.reply_heard(9, 0, 10001 + LinkStatsTable::REPEAT_MS, nullptr, nullptr, 1);  // exactly REPEAT_MS: still a repeat
  CHECK(f->copy_total() == 13 && f->copy_bursts() == 5, "a copy at exactly REPEAT_MS is a repeat");
  // The window runs from each copy: copies 2 s apart stay one reply even past REPEAT_MS in total.
  {
    LinkStatsTable g;
    for (uint32_t at = 0; at <= 6000; at += 2000) g.reply_heard(3, 0, at, nullptr, nullptr, 7);
    CHECK(g.find(3)->copy_bursts() == 1 && g.find(3)->copy_total() == 4, "copies 2 s apart: one reply");
  }
  // Remembered replies are bounded: a fifth distinct seq finishes the one heard longest ago.
  LinkStatsTable m;
  for (uint8_t q = 1; q <= LinkStatsTable::RECENT_MAX; q++)
    for (int i = 0; i < q; i++) m.reply_heard(4, 0, q * 10 + i, nullptr, nullptr, q);
  CHECK(m.find(4)->bursts == 0 && m.find(4)->copy_bursts() == LinkStatsTable::RECENT_MAX, "four remembered");
  m.reply_heard(4, 0, 100, nullptr, nullptr, 50);
  CHECK(m.find(4)->bursts == 1 && m.find(4)->copies_sum == 1 && m.find(4)->copy_bursts() == 5 &&
            m.find(4)->copy_total() == 11,
        "the oldest (seq 1, 1 copy) finished");
  m.reply_heard(4, 0, 101, nullptr, nullptr, 2);  // seq 2 is still remembered: a repeat
  CHECK(m.find(4)->copy_total() == 12 && m.find(4)->copy_bursts() == 5, "seq 2 still remembered after the eviction");
  m.reply_heard(4, 0, 102, nullptr, nullptr, 1);  // seq 1 was evicted: a new reply
  CHECK(m.find(4)->copy_bursts() == 6, "an evicted seq is a new reply");
}

static void test_bounds_and_reset() {
  LinkStatsTable t;
  for (uint16_t id = 1; id <= LinkStatsTable::LIGHTS_MAX; id++) t.reply_heard(id, 0, id, nullptr, nullptr);
  CHECK(t.size() == LinkStatsTable::LIGHTS_MAX, "64 lights");
  t.reply_heard(1, 0, 100, nullptr, nullptr);  // light 1 used again: light 2 is now the least recent
  t.reply_heard(1000, 0, 101, nullptr, nullptr);
  CHECK(t.size() == LinkStatsTable::LIGHTS_MAX, "still 64");
  CHECK(t.find(1) && !t.find(2) && t.find(3) && t.find(1000), "the least recently touched light was dropped");
  CHECK(t.find(1000)->replies == 1 && t.find(1000)->rssi_count == 0, "a recycled slot starts empty");
  const auto sorted = t.sorted();
  CHECK(sorted.front()->light == 1 && sorted.back()->light == 1000, "sorted by light ID");
  t.reset();
  CHECK(t.size() == 0 && t.find(1) == nullptr, "reset clears everything");
}

// --- 3. controller path ------------------------------------------------------------------------------------------
static Bytes reply_frame(uint8_t addr, uint8_t kind, uint8_t seq = 0x01) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>((6 << 4) | kind), 0x64, 0x00, 0xff, 0x00, 0x00, 0x00};
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, KEY[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = t;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ HDR_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}
static void hear(FastconController &c, uint8_t light, int8_t rssi, const uint8_t *addr, uint8_t seq = 0x01,
                 uint8_t kind = 0) {
  esp32_ble::BLEScanResult r{};
  std::copy(addr, addr + 6, r.bda);
  r.rssi = rssi;
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  const Bytes f = reply_frame(light, kind, seq);
  size_t n = 0;
  r.ble_adv[n++] = static_cast<uint8_t>(3 + 2 + f.size());
  r.ble_adv[n++] = 0xff;
  r.ble_adv[n++] = 0xf0;
  r.ble_adv[n++] = 0xff;
  r.ble_adv[n++] = 0xa5;
  r.ble_adv[n++] = 0x5a;
  for (uint8_t b : f) r.ble_adv[n++] = b;
  r.adv_data_len = static_cast<uint8_t>(n);
  c.gap_scan_event_handler(r);
}
static bool log_has(const std::string &needle) {
  for (const auto &l : g_log()) if (l.find(needle) != std::string::npos) return true;
  return false;
}

// link_stats() queues; the loop reports one light per pass.
static void report(FastconController &c, const std::vector<int32_t> &ids) {
  c.link_stats(ids);
  for (int i = 0; i < 2 * (int) LinkStatsTable::LIGHTS_MAX + 2; i++) c.loop();
}

static void test_controller() {
  g_log().clear();
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
  std::vector<LinkStatsReport> reports;
  c.add_on_link_stats_callback([&](const LinkStatsReport &r) { reports.push_back(r); });

  // Not listening: the query is not counted (it could never be answered).
  c.query_state({7}, 0);
  for (int i = 0; i < 300; i++) { g_now++; c.loop(); }
  CHECK(c.get_link_stats().find(7) == nullptr, "query without a listen not counted");

  {
    // An "all lamps" query counts for every listed lamp on that key.
    FastconController all;
    fresh(all);
    all.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
    all.listen(10);
    all.query_state({}, 0);
    for (int i = 0; i < 100; i++) { g_now++; all.loop(); }
    CHECK(all.get_link_stats().find(7) && all.get_link_stats().find(7)->mode[1].queries == 1 &&
              all.get_link_stats().find(8) && all.get_link_stats().find(8)->mode[1].queries == 1 &&
              all.get_link_stats().size() == 2,
          "all-lamps query counted for each listed lamp");
    all.stop_pairing();
  }
  c.listen(10);
  c.query_state_direct({7, 8}, 0);
  const uint32_t t0 = g_now;
  uint32_t aired_at = 0;
  for (int i = 0; i < 200 && !aired_at; i++) {
    g_now++;
    const size_t before = air.size();
    c.loop();
    if (air.size() > before) aired_at = g_now;
  }
  CHECK(aired_at > t0, "query went on air");
  {
    bool line = false;
    for (const auto &l : g_log())
      line |= l.rfind("I: QUERY seq=", 0) == 0 && l.find(" lights=7,8 forward=0 attempt=1 on air") != std::string::npos;
    CHECK(line, "QUERY seq log (direct, listed IDs)");
    CHECK(log_has("QUERY seq=0 lights=7 forward=1 attempt=1 on air"), "logged on air even when not listening (stats skip it)");
  }
  CHECK(c.get_link_stats().find(7) && c.get_link_stats().find(7)->mode[0].queries == 1 &&
            c.get_link_stats().find(8) && c.get_link_stats().find(8)->mode[0].queries == 1,
        "query counted for each light, as direct");
  while (g_now < aired_at + 150) { g_now++; c.loop(); }
  const uint8_t SRC_A[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x11};
  const uint8_t SRC_B[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x22};
  hear(c, 7, -62, SRC_A);
  g_now += 20;
  hear(c, 7, -70, SRC_B);
  const auto *e7 = c.get_link_stats().find(7);
  CHECK(e7 && e7->answered() == 1 && e7->lat_min == 150 && e7->replies == 2, "answered 150 ms after on air");
  CHECK(e7 && e7->source_count == 2 && e7->rssi_min == -70 && e7->rssi_max == -62, "address and RSSI plumbed");
  CHECK(c.cur_advert_ == nullptr, "advert pointer cleared after the scan event");

  // Light 8 never answers: its retry (which keeps forward=0) counts a second direct query, for 8 only.
  for (int i = 0; i < 2500; i++) { g_now++; c.loop(); }
  const auto *e8 = c.get_link_stats().find(8);
  CHECK(e8 && e8->mode[0].queries == 2 && e8->answered() == 0, "the retry for 8 is a second direct query");
  CHECK(e7->queries() == 1, "7 answered: not asked again");

  g_log().clear();
  c.link_stats({7, 8});
  CHECK(reports.empty() && c.link_report_queue_.size() == 2, "N2: queued, nothing reported yet");
  c.link_stats({8});
  CHECK(c.link_report_queue_.size() == 2, "N2: a light already waiting is not queued twice");
  c.loop();
  CHECK(reports.size() == 1 && reports[0].light_id == 7, "N2: one light per loop pass");
  c.loop();
  CHECK(reports.size() == 2, "one callback per light");
  if (reports.size() == 2) {
    const auto &r = reports[0];
    CHECK(r.light_id == 7 && r.queries == 1 && r.answered == 1 && r.rate == 100 && r.lat_min == 150 &&
              r.lat_avg == 150 && r.rssi_min == -70 && r.rssi_avg == -66 && r.rssi_max == -62 && r.sources == 2 &&
              r.direct_queries == 1 && r.relay_queries == 0 && r.replies == 2 && r.rssi_samples == 2,
          "report fields for 7");
    const auto *t7 = c.get_link_stats().find(7);
    CHECK(t7 && t7->sources[0][5] == 0x11 && t7->sources[1][5] == 0x22, "full addresses kept in RAM");
    char h[16];
    snprintf(h, sizeof(h), "%04x,%04x", addr_hash16(SRC_A), addr_hash16(SRC_B));
    CHECK(r.source_hashes == h, "hashes");
    CHECK(r.last_heard_ms >= 2500, "last heard");
    CHECK(reports[1].light_id == 8 && reports[1].replies == 0 && reports[1].rate == 0 && reports[1].lat_min == -1 &&
              reports[1].rssi_samples == 0 && reports[1].last_heard_ms == -1,
          "report fields for a silent light");
  }
  CHECK(log_has("LINK light=7 queries=1 answered=1 rate=100% lat_ms=150/150/150 rssi=-70/-66/-62 sources=2"),
        "LINK log line");
  CHECK(log_has("LINK light=8 queries=2 answered=0 rate=0% lat_ms=- rssi=- sources=0"), "LINK line, silent light");
  bool leaked = false;
  for (const auto &l : g_log()) leaked |= l.find("BE:28") != std::string::npos || l.find("be:28") != std::string::npos;
  CHECK(!leaked, "no full address in the log");

  reports.clear();
  report(c, {});
  CHECK(reports.size() == 2 && reports[0].light_id == 7 && reports[1].light_id == 8, "empty list = every tracked light");
  report(c, {4096, 0, -1, 7, 7});
  CHECK(reports.size() == 3 && reports[2].light_id == 7, "invalid IDs dropped, duplicates once");

  {  // L2: explicit IDs go up to 4095, so the waiting queue is capped (LINK_REPORT_QUEUE_MAX).
    std::vector<int32_t> many;
    for (int32_t id = 1; id <= (int32_t) FastconController::LINK_REPORT_QUEUE_MAX + 12; id++) many.push_back(id);
    g_log().clear();
    c.link_stats(many);
    CHECK(c.link_report_queue_.size() == FastconController::LINK_REPORT_QUEUE_MAX, "L2: queue capped");
    CHECK(log_has("LINK 128 of 140 lights queued"), "L2: cap logged");
    c.link_report_queue_.clear();
  }

  c.link_stats({7, 8});
  c.link_stats_reset();
  CHECK(c.get_link_stats().size() == 0 && c.link_report_queue_.empty(), "reset (waiting reports dropped)");
  reports.clear();
  g_log().clear();
  report(c, {});
  CHECK(reports.empty() && log_has("LINK no lights tracked yet"), "nothing after reset");
  c.stop_pairing();
}

// Reviewer repro: an "all lamps" retry re-asks lamp 7 after it answered; a late repeat of its first answer (same
// header sequence number) must not answer the retry.
static void test_repeat_not_answer() {
  FastconController c;
  fresh(c);
  {
    // N5: an all-lamps query with no listed lamp logs its seq when queued and takes no pending (FIFO) entry.
    FastconController none;
    fresh(none);
    none.set_query_retries(0);
    none.listen(10);
    none.query_state({}, 0);
    const unsigned nseq = none.last_seq_;
    CHECK(none.link_pending_.empty(), "N5: no pending entry when no lamp is asked");
    CHECK(log_has("QUERY seq=" + std::to_string(nseq) + " lights=all() forward=1 attempt=1 queued (no listed lamp: not tracked)"),
          "QUERY seq log (all, none listed)");
    none.set_lamps("7\t0\t43169\tA");
    none.query_state({}, 0);
    CHECK(none.link_pending_.size() == 1, "with a listed lamp: one pending entry");
  }
  c.set_query_retries(1);
  c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
  c.listen(10);
  c.sequence_ = 40;  // a sequence number that is not the default, so the log check means something
  c.query_state({}, 0);
  const unsigned qseq = c.last_seq_;
  CHECK(qseq == 40, "query built with seq 40");
  uint32_t aired = 0;
  for (int i = 0; i < 200 && !aired; i++) { g_now++; size_t b = air.size(); c.loop(); if (air.size() > b) aired = g_now; }
  while (g_now < aired + 150) { g_now++; c.loop(); }
  const uint8_t SRC[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x33};
  hear(c, 7, -60, SRC, 0x21);
  const auto *e7 = c.get_link_stats().find(7);
  CHECK(e7 && e7->answered() == 1, "first answer");
  // Log for per-command tracking on hardware: the query's seq when it goes on air, the reply's header bytes 0-1.
  CHECK(log_has("QUERY seq=" + std::to_string(qseq) + " lights=all(7,8) forward=1 attempt=1 on air"), "QUERY seq log (all)");
  CHECK(log_has("REPLY light=7 kvno=1 check=sum kind=0 (state) data=64 00 ff 00 00 00 hdr0=40 seq=33"),
        "REPLY line ends with hdr0 and seq (never header byte 2)");
  uint32_t retry_at = 0;
  for (int i = 0; i < 3000 && !retry_at; i++) {
    g_now++;
    c.loop();
    if (e7->queries() == 2) retry_at = g_now;
  }
  CHECK(retry_at != 0, "the all-lamps retry asked 7 again");
  g_now += 30;
  hear(c, 7, -60, SRC, 0x21);  // the same advert, heard again
  CHECK(e7->queries() == 2 && e7->answered() == 1 && e7->lat_min == 150 && e7->open, "a repeat closes nothing");
  g_now += 20;
  hear(c, 7, -60, SRC, 0x22);  // the lamp's answer to the retry
  CHECK(e7->answered() == 2 && e7->lat_min == 50, "a new reply answers the retry");
  CHECK(e7->mode[1].att_count == 1 && e7->mode[1].att_hist[0] == 1, "the all-lamps re-ask adds no attempt");
  bool retry_line = false;
  for (const auto &l : g_log()) retry_line |= l.find(" lights=all(7,8) forward=1 attempt=2 on air") != std::string::npos;
  CHECK(retry_line, "the all-lamps retry is logged as attempt 2");
  // Report and LINK line: 2 bursts (0x21 twice, 0x22 once in progress), RSSI -60, both answers relayed.
  std::vector<LinkStatsReport> reps;
  c.add_on_link_stats_callback([&](const LinkStatsReport &r) { reps.push_back(r); });
  report(c, {7});
  CHECK(reps.size() == 1 && reps[0].reply_bursts == 2 && reps[0].copies_avg == 1.5f && reps[0].copies_max == 2 &&
            reps[0].attempts_avg == 1.0f && reps[0].relay_attempts_min == 1 && reps[0].relay_attempts_max == 1 &&
            reps[0].relay_attempts_hist == "1/0/0/0" && reps[0].direct_attempts_min == -1 &&
            reps[0].direct_attempts_avg == -1.0f && reps[0].direct_attempts_hist == "0/0/0/0" &&
            reps[0].direct_share == 0,
        "report: effort fields");
  CHECK(log_has("attempts_direct=- hist=0/0/0/0 attempts_relay=1/1.0/1 hist=1/0/0/0 copies=1.5/2 bursts=2 "
                "quality=rate:100%,attempts:1.0,copies:1.5,rssi:-60,direct:0%"),
        "LINK line: effort and quality");
  c.stop_pairing();
}

static void test_effort_controller() {
  g_log().clear();
  FastconController c;
  fresh(c);
  c.set_lamps("7\t0\t43169\tA");
  c.set_query_retries(2);
  c.listen(10);
  c.query_state({7}, 0);
  const auto &t = c.get_link_stats();
  for (int i = 0; i < 4000 && !(t.find(7) && t.find(7)->queries() == 2); i++) { g_now++; c.loop(); }
  CHECK(t.find(7) && t.find(7)->queries() == 2, "the first retry went on air");
  CHECK(t.find(7)->open_attempt == 2, "on air as attempt 2");
  bool line = false;
  for (const auto &l : g_log()) line |= l.find("QUERY seq=") != std::string::npos && l.find(" lights=7 forward=1 attempt=2 on air") != std::string::npos;
  CHECK(line, "QUERY log names the retry's attempt");
  const uint8_t SRC[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x44};
  g_now += 40;
  hear(c, 7, -70, SRC, 0x51);
  CHECK(t.find(7)->mode[1].att_count == 1 && t.find(7)->mode[1].att_min == 2, "first answer after attempt 2");
  CHECK(c.link_attempt_ == 1, "the attempt marker is back to 1 after a retry");
  // Copies 1, 2, 2: average 5/3 shown rounded to 1.7.
  hear(c, 7, -70, SRC, 0x52);
  hear(c, 7, -70, SRC, 0x52);
  hear(c, 7, -70, SRC, 0x53);
  hear(c, 7, -70, SRC, 0x53);
  report(c, {7});
  CHECK(log_has(" copies=1.7/2 bursts=3 "), "LINK line: copies average rounded to one decimal");
  // A new query after the chain: its first send is attempt 1 again.
  c.query_state({7}, 0);
  for (int i = 0; i < 300 && t.find(7)->queries() < 3; i++) { g_now++; c.loop(); }
  CHECK(t.find(7)->queries() == 3 && t.find(7)->open_attempt == 1, "a new query starts at attempt 1");
  c.stop_pairing();
}

static void test_direct_share_rounding() {
  FastconController c;
  fresh(c);
  auto &t = c.link_stats_;
  uint32_t now = 1000;
  // 1 direct of 3 answers -> 33%; 2 of 3 -> 67%.
  for (int i = 0; i < 3; i++) { t.query_aired(5, i == 0 ? false : true, STATE, now += 10); t.reply_heard(5, 0, now + 1, nullptr, nullptr, i); }
  for (int i = 0; i < 3; i++) { t.query_aired(6, i == 0 ? true : false, STATE, now += 10); t.reply_heard(6, 0, now + 1, nullptr, nullptr, i); }
  CHECK(c.link_stats_report(5).direct_share == 33, "1/3 direct = 33%");
  CHECK(c.link_stats_report(6).direct_share == 67, "2/3 direct = 67%");
  CHECK(c.link_stats_report(6).quality.find(",direct:67%") != std::string::npos, "quality text carries 67%");
  CHECK(c.link_stats_report(7).direct_share == -1 && c.link_stats_report(7).quality ==
            "rate:-,attempts:-,copies:-,rssi:-,direct:-",
        "an unknown light: no share, empty quality");
}

static void test_more_controller() {
  // repeats 3: a query counts once, at its first copy on air.
  {
    FastconController c;
    c.set_mesh_key(KEY);
    c.set_repeats(3);
    c.set_query_retries(0);
    c.listen(10);
    c.query_state({7}, 0);
    const size_t before = air.size();
    for (int i = 0; i < 3000; i++) { g_now++; c.loop(); }
    CHECK(air.size() - before == 3, "three copies on air");
    CHECK(c.get_link_stats().find(7) && c.get_link_stats().find(7)->queries() == 1, "counted once");
    c.stop_pairing();
  }
  // A non-zero asked kind: that kind answers (here 12), another kind does not.
  {
    FastconController c;
    fresh(c);
    c.listen(10);
    c.query_state({7}, 12);
    for (int i = 0; i < 100; i++) { g_now++; c.loop(); }
    const uint8_t SRC[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x44};
    hear(c, 7, -60, SRC, 0x31, 1);
    CHECK(c.get_link_stats().find(7)->answered() == 0, "kind 1 does not answer a kind-12 query");
    hear(c, 7, -60, SRC, 0x32, 12);
    CHECK(c.get_link_stats().find(7)->answered() == 1, "kind 12 answers it");
    c.stop_pairing();
  }
  // Two keys: an "all lamps" query goes out once per key and counts only the lamps on that key.
  {
    FastconController c;
    fresh(c);
    c.set_key(2, "55667788", false);
    c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB");
    c.set_light_kvno({8}, 2);
    c.listen(10);
    c.query_state({}, 0);
    for (int i = 0; i < 1500; i++) { g_now++; c.loop(); }
    const auto *e7 = c.get_link_stats().find(7), *e8 = c.get_link_stats().find(8);
    CHECK(e7 && e8 && e7->queries() == 1 && e8->queries() == 1, "each lamp counted once, by its own key's query");
    c.stop_pairing();
  }
  // RSSI average rounds half away from zero (-61, -70 -> -65.5 -> -66); last_heard_ms clamps.
  {
    FastconController c;
    fresh(c);
    const uint8_t SRC[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x55};
    c.listen(10);
    hear(c, 9, -61, SRC, 1);
    hear(c, 9, -70, SRC, 1);
    const auto r = c.link_stats_report(9);
    CHECK(r.rssi_avg == -66 && r.rssi_min == -70 && r.rssi_max == -61, "rssi rounding");
    g_now += 0x90000000u;
    CHECK(c.link_stats_report(9).last_heard_ms == INT32_MAX, "last_heard_ms clamped");
    c.stop_pairing();
  }
}

// lamp_set_direct: the state callbacks run after the direct scope, so a command they send is relayed.
static void test_direct_scope_ends_before_callbacks() {
  FastconController c;
  fresh(c);
  bool sent = false, inside_direct = true;
  c.add_on_lamp_state_callback([&](uint8_t id, const LampState &, int32_t) {
    if (id != 7 || sent) return;
    sent = true;
    inside_direct = c.forward_off_;
    c.lamp_set({8}, false, -1, -1, -1, -1, -1, -1);
  });
  c.lamp_set_direct({7}, false, -1, -1, -1, -1, -1, -1);
  const auto q = queued(c);
  CHECK(sent && !inside_direct, "callback runs outside the direct scope");
  CHECK(q.size() == 2 && q[0] == ref_short(5, 0, false, 0, inner(7, {0x00})) &&
            q[1] == ref_short(5, 0, true, 1, inner(8, {0x00})),
        "7 direct, 8 (sent from the callback) relayed");
}

// Link statistics and the echo watch together (one scan handler feeds both): relayed copies of our own status query
// (as aired, re-whitened for channel 38/39, un-whitened, even with the header type rewritten to a reply's) never
// answer it, while the echo ring still sees the whitened copies; a real reply then answers it.
static void advert_bytes(const Bytes &air_bytes, const uint8_t *addr, esp32_ble::BLEScanResult &r) {
  r = esp32_ble::BLEScanResult{};
  std::copy(addr, addr + 6, r.bda);
  r.rssi = -55;
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  size_t n = 0;
  r.ble_adv[n++] = static_cast<uint8_t>(3 + air_bytes.size());
  r.ble_adv[n++] = 0xff;
  r.ble_adv[n++] = 0xf0;
  r.ble_adv[n++] = 0xff;
  for (uint8_t b : air_bytes) r.ble_adv[n++] = b;
  r.adv_data_len = static_cast<uint8_t>(n);
}
static Bytes whiten_seed(const Bytes &plain, uint32_t seed) {  // XOR stream: also re-whitens / de-whitens
  Bytes buf(15, 0);
  buf.insert(buf.end(), plain.begin(), plain.end());
  WhiteningContext ctx;
  whitening_init(seed, ctx);
  whitening_encode(buf, ctx);
  return Bytes(buf.begin() + 15, buf.end());
}
static void test_with_echo_watch() {
  g_log().clear();
  FastconController c;
  fresh(c);
  const uint8_t OWN[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x10};
  const uint8_t RELAY[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x11};
  c.set_echo_watch(true);
  c.set_echo_own_address(OWN);
  c.set_query_retries(0);
  c.set_lamps("7\t0\t43169\tA");
  c.listen(10);
  const size_t first = air.size();
  c.query_state({7}, 0);
  for (int i = 0; i < 200 && air.size() == first; i++) { g_now++; c.loop(); }
  CHECK(air.size() > first, "echo+link: query on air");
  if (air.size() == first) return;
  const Bytes q = air[first];
  const auto *e7 = c.get_link_stats().find(7);
  CHECK(e7 && e7->queries() == 1 && e7->answered() == 0, "echo+link: query counted");
  g_now += 40;
  const Bytes plain = whiten_seed(q, 0x25);  // a5 5a + header + payload
  CHECK(plain.size() > 6 && plain[0] == 0xa5 && plain[1] == 0x5a, "echo+link: our query de-whitens to a5 5a");
  Bytes as_reply = plain;  // a relay rewriting the header to type 4 (a reply's): payload byte 1 is still 40
  as_reply[2] = static_cast<uint8_t>((((as_reply[2] ^ HDR_KEY[0]) & 0x8f) | 0x40) ^ HDR_KEY[0]);
  {
    uint8_t h[3];
    for (int i = 0; i < 3; i++) h[i] = as_reply[2 + i] ^ HDR_KEY[i];
    uint8_t sum = h[0] + h[1] + h[2];
    for (size_t i = 6; i < as_reply.size(); i++) sum += static_cast<uint8_t>(as_reply[i] ^ KEY[(i - 6) & 3]);
    as_reply[5] = sum ^ HDR_KEY[3];  // a checksum that passes, so only the payload check stands in the way
  }
  esp32_ble::BLEScanResult r;
  for (const Bytes &copy : {q, whiten_seed(plain, 0x26), whiten_seed(plain, 0x27), plain, as_reply}) {
    advert_bytes(copy, RELAY, r);
    c.gap_scan_event_handler(r);
  }
  CHECK(e7->answered() == 0 && e7->replies == 0 && !log_has("REPLY light="), "echo+link: our relayed query is no reply");
  CHECK(c.pairing_heard_.whitened == 3, "echo+link: the 3 whitened copies are skipped by the decoder");
  size_t echo_lines = 0;
  for (const auto &l : g_log()) echo_lines += l.find("ECHO src=") != std::string::npos;
  CHECK(echo_lines >= 1 && c.echo_->size() == 1, "echo+link: the echo ring saw the copies");
  hear(c, 7, -60, RELAY, 0x31);
  CHECK(e7->answered() == 1 && e7->replies == 1, "echo+link: a real reply answers");
  c.stop_pairing();
}

int main() {
  setvbuf(stdout, nullptr, _IONBF, 0);
  test_bytes_single();
  test_bytes_group_and_query();
  test_retry_keeps_flag();
  test_table();
  test_effort_table();
  test_bounds_and_reset();
  test_controller();
  test_repeat_not_answer();
  test_effort_controller();
  test_direct_share_rounding();
  test_more_controller();
  test_direct_scope_ends_before_callbacks();
  test_with_echo_watch();
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
