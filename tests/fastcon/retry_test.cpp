// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the query retries (fastcon_retry.cpp): while a listen runs, a status query is queued again one
// interval after its previous frame first went on air (held while that frame is still queued), under the key it
// was first sent with, only for the lights that have not answered (matching reply kind), never ahead of or at the
// cost of a light command, and not at all once the listen ends or is replaced. Retries are mostly observed through
// the queue and the air.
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

struct Air { uint32_t t; std::vector<uint8_t> rf; };
static std::vector<Air> air;
static std::vector<uint8_t> cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
static bool refuse_adv = false;
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  if (refuse_adv)
    return -1;
  air.push_back({g_now, cur});
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const Key K1 = {0x11, 0x22, 0x33, 0x44};
static const Key K3 = {0x01, 0x02, 0x03, 0x04};
static const char *LAMPS = "16\t0\t43169\tA\n17\t0\t43169\tB\n18\t0\t43169\tC";

// set_query_retries only where it exists (the unfixed source has none; its behaviour is "0 retries").
template <class T> static auto set_retries_(T &c, int n, int) -> decltype(c.set_query_retries(0), void()) {
  c.set_query_retries(static_cast<uint8_t>(n));
}
template <class T> static void set_retries_(T &, int, long) {}
static void set_retries(FastconController &c, int n) { set_retries_(c, n, 0); }
template <class T> static auto set_interval_(T &c, uint32_t ms, int) -> decltype(c.set_query_retry_interval(0), void()) {
  c.set_query_retry_interval(ms);
}
template <class T> static void set_interval_(T &, uint32_t, long) {}
static void set_interval(FastconController &c, uint32_t ms) { set_interval_(c, ms, 0); }

// Frame on air -> body (header + encrypted payload) of a long (a5 5a) frame; empty if it is not one.
static std::vector<uint8_t> long_body(const std::vector<uint8_t> &rf) {
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  if (plain.size() < 2 + 4 + 18 || plain[0] != 0xa5 || plain[1] != 0x5a)
    return {};
  return std::vector<uint8_t>(plain.begin() + 2, plain.end());
}

struct Query { bool ok{false}; uint8_t seq{0}; std::vector<uint8_t> payload; };
// A new-protocol command (type 5, 00 <op> ...) built under `key` (checksum and key check byte match), else ok=false.
// op 0x40: status query; 0x42: alexa_query.
static Query as_query(const std::vector<uint8_t> &rf, const Key &key, uint8_t op = 0x40) {
  Query q;
  const auto body = long_body(rf);
  if (body.size() < 4 + 18)
    return q;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  uint8_t sum = h[0] + h[1] + h[2];
  std::vector<uint8_t> p;
  for (size_t i = 4; i < body.size(); i++) { p.push_back(body[i] ^ key[(i - 4) & 3]); sum += p.back(); }
  if (sum != h[3] || h[2] != key[3] || ((h[0] >> 4) & 7) != 5 || p[0] != 0x00 || p[1] != op)
    return q;
  q.ok = true;
  q.seq = h[1];
  q.payload = p;
  return q;
}
static bool is_any_query(const std::vector<uint8_t> &rf) { return as_query(rf, K1).ok || as_query(rf, K3).ok; }
static bool asks(const Query &q, uint8_t id) {
  const unsigned off = static_cast<unsigned>(id - q.payload[4]);
  return id >= q.payload[4] && off < 104 && (q.payload[5 + (off >> 3)] >> (off & 7)) & 1;
}

// Every frame that shows up in the queue, once, with the time it first appeared.
struct Queued { uint32_t t; std::vector<uint8_t> rf; };
static std::vector<Queued> queued_log;
static std::set<std::vector<uint8_t>> queued_seen;
static void snapshot(FastconController &c) {
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      for (auto &p : sub.packets)
        if (queued_seen.insert(p.data).second)
          queued_log.push_back({g_now, p.data});
}
static bool query_pending(FastconController &c) {
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      for (size_t i = sub.cursor; i < sub.packets.size(); i++)
        if (is_any_query(sub.packets[i].data))
          return true;
  return false;
}
static void run(FastconController &c, int ms) {
  for (int i = 0; i < ms; i++) { g_now++; c.loop(); snapshot(c); }
}
// Queries under `key` that entered the queue in [from, to].
static std::vector<std::pair<uint32_t, Query>> queued_queries(const Key &key, uint32_t from, uint32_t to) {
  std::vector<std::pair<uint32_t, Query>> out;
  for (auto &q : queued_log)
    if (q.t - from <= to - from) {  // wrap-safe
      auto d = as_query(q.rf, key);
      if (d.ok) out.push_back({q.t, d});
    }
  return out;
}

// New-protocol type-4 reply under `key` from light `addr`, reply kind `kind`, header checksum filled.
static std::vector<uint8_t> reply(const Key &key, uint8_t addr, uint8_t kind = 0) {
  std::vector<uint8_t> p = {addr, 0x00, static_cast<uint8_t>(0x60 | kind), 0x7f, 0, 0, 0xff, 0, 0};
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, 0x01, key[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = t;
  std::vector<uint8_t> f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ DEFAULT_ENCRYPT_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ key[i & 3];
  return f;
}

static int log_count(const std::string &needle) {
  int n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}
// Air times of the copies of the query with sequence number `seq` under `key`.
static std::vector<uint32_t> air_times(const Key &key, uint8_t seq, uint8_t op = 0x40) {
  std::vector<uint32_t> t;
  for (auto &a : air) { auto d = as_query(a.rf, key, op); if (d.ok && d.seq == seq) t.push_back(a.t); }
  return t;
}

static void setup(FastconController &c) {
  air.clear(); queued_log.clear(); queued_seen.clear(); g_log().clear();
  c.set_mesh_key(K1);
  c.set_lamps(LAMPS);                 // 16, 17, 18 on key 1
  c.set_key(3, "01020304", false);    // verify_key asks them under key 3
  g_now = 100000;
}

// Retry k is queued one interval (1.5 s) after retry k-1 (the original for k = 1) first went on air, or as soon as
// that frame has no copies left in the queue if that is later; under the key of the original query, with a fresh
// sequence number. `start` near the top of the 32-bit clock checks the millis() wrap.
static void test_timing(uint32_t start, uint32_t interval) {
  FastconController c;
  setup(c);
  g_now = start;
  set_interval(c, interval);
  const uint32_t t0 = g_now;
  c.verify_key({17}, 3, 10);
  snapshot(c);
  run(c, 10000);
  const auto q = queued_queries(K3, t0, t0 + 10000);
  CHECK(q.size() == 3, "timing: original + 2 retries queued under key 3");
  if (q.size() == 3) {
    CHECK(q[0].first == t0, "timing: original at once");
    for (int k = 1; k < 3; k++) {
      const auto prev = air_times(K3, q[k - 1].second.seq);
      CHECK(prev.size() == 3, "timing: the previous frame went on air 3 times");
      if (prev.size() != 3) continue;
      const uint32_t due = prev.front() + interval, freed = prev.back() + 1;
      const uint32_t want = static_cast<int32_t>(due - freed) >= 0 ? due : freed;
      CHECK(q[k].first == want, k == 1 ? "timing: retry 1 one interval after the original first aired (or held)"
                                       : "timing: retry 2 one interval after retry 1 first aired (or held)");
      CHECK(static_cast<int32_t>(q[k].first - prev.back()) > 0, "timing: no retry while the previous frame is queued");
    }
    CHECK(asks(q[1].second, 17) && asks(q[2].second, 17), "timing: retries ask light 17");
    CHECK(q[1].second.payload[2] == 0 && q[2].second.payload[2] == 0, "timing: retries keep the query kind");
    CHECK(q[0].second.seq != q[1].second.seq && q[1].second.seq != q[2].second.seq, "timing: fresh sequence numbers");
  }
  CHECK(queued_queries(K1, t0, t0 + 10000).empty(), "timing: nothing under the light's listed key 1");
  int on_air = 0;
  for (auto &a : air) on_air += as_query(a.rf, K3).ok;
  CHECK(on_air == 3 * 3, "timing: each of the 3 queries advertised `repeats` (3) times");
}

// A light that answers (kind 0, under the key asked) is dropped from later retries; a reply of another kind or
// under another key does not count; when every light has answered, the queued retry is dropped too.
static void test_stop_per_id() {
  FastconController c;
  setup(c);
  set_retries(c, 3);
  const uint32_t t0 = g_now;
  c.verify_key({17, 18}, 3, 10);
  snapshot(c);
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  run(c, 100);
  feed(reply(K3, 17));
  run(c, 1500);  // t0 + 1600
  auto q = queued_queries(K3, t0 + 1, t0 + 1600);
  CHECK(q.size() == 1 && asks(q[0].second, 18) && !asks(q[0].second, 17),
        "stop: retry 1 asks light 18 only (17 answered)");
  run(c, 100);
  feed(reply(K1, 18));     // under key 1 (it is listed there), not the key asked
  feed(reply(K3, 18, 1));  // an Alexa reply, not a state reply
  run(c, 1700);  // t0 + 3400
  q = queued_queries(K3, t0 + 1601, t0 + 3400);
  CHECK(q.size() == 1 && asks(q[0].second, 18), "stop: replies under another key or of another kind do not count");
  run(c, 100);
  feed(reply(K3, 18));
  CHECK(!query_pending(c), "stop: every light answered: the queued retry is dropped");
  const size_t aired = air.size();
  run(c, 6000);
  CHECK(queued_queries(K3, t0 + 3401, t0 + 9400).empty(), "stop: no retry after every light answered");
  bool query_aired = false;
  for (size_t i = aired; i < air.size(); i++) query_aired |= is_any_query(air[i].rf);
  CHECK(!query_aired, "stop: no query on air after every light answered");
}

// Retries end with the listen: time up, stop_pairing, or a new listen.
static void test_cancel() {
  for (int how = 0; how < 3; how++) {
    FastconController c;
    setup(c);
    const uint32_t t0 = g_now;
    c.verify_key({17}, 3, how == 0 ? 2 : 10);
    snapshot(c);
    run(c, 1600);
    CHECK(queued_queries(K3, t0 + 1, t0 + 1600).size() == 1, "cancel: retry 1 queued while listening");
    if (how == 1) c.stop_pairing();
    if (how == 2) c.listen(10);
    run(c, 400);  // t0 + 2000: the 2 s listen has ended
    run(c, 1);
    const char *what = how == 0 ? "cancel (listen time up)" : how == 1 ? "cancel (stop_pairing)" : "cancel (new listen)";
    CHECK(!query_pending(c), what);
    const size_t aired = air.size();
    run(c, 8000);
    CHECK(queued_queries(K3, t0 + 1601, t0 + 10001).empty(), what);
    bool query_aired = false;
    for (size_t i = aired; i < air.size(); i++) query_aired |= is_any_query(air[i].rf);
    CHECK(!query_aired, what);
  }
}

// A light command queued while a retry is on air goes out next (the retry's listen pause gives way), and every
// copy of it goes before the next retry copy.
static void test_user_first() {
  FastconController c;
  setup(c);
  const uint32_t t0 = g_now;
  c.verify_key({17}, 3, 10);
  snapshot(c);
  // Run until a retry copy (a query with a sequence number other than the original's) is on air.
  run(c, 1);
  uint8_t first_seq = 0;
  for (auto &a : air) { auto d = as_query(a.rf, K3); if (d.ok) { first_seq = d.seq; break; } }
  size_t retry_at = 0;
  for (int ms = 0; ms < 5000 && retry_at == 0; ms++) {
    run(c, 1);
    for (size_t i = 0; i < air.size(); i++) {
      auto d = as_query(air[i].rf, K3);
      if (d.ok && d.seq != first_seq) { retry_at = i + 1; break; }
    }
  }
  CHECK(retry_at != 0, "user first: a retry went on air");
  if (retry_at == 0) return;
  const uint32_t queued_at = g_now;
  c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
  run(c, 4000);
  CHECK(air.size() > retry_at && !is_any_query(air[retry_at].rf), "user first: the next frame is the light command");
  if (air.size() > retry_at)
    CHECK(air[retry_at].t - queued_at <= 40 + 5 + 2, "user first: it waits for the copy on air, not the listen pause");
  size_t last_user = 0, first_query_after = 0;
  for (size_t i = retry_at; i < air.size(); i++) {
    if (!is_any_query(air[i].rf)) last_user = i;
    else if (first_query_after == 0) first_query_after = i;
  }
  CHECK(last_user != 0 && (first_query_after == 0 || last_user < first_query_after),
        "user first: every copy of the command before the next retry copy");
  (void) t0;
}

// query_retries 0: the query goes out once (its `repeats` copies), as before retries existed.
static void test_retries_off() {
  FastconController c;
  setup(c);
  set_retries(c, 0);
  const uint32_t t0 = g_now;
  c.verify_key({17}, 3, 10);
  snapshot(c);
  run(c, 10000);
  CHECK(queued_queries(K3, t0, t0 + 10000).size() == 1, "retries 0: only the original query queued");
  std::set<uint8_t> seqs;
  int copies = 0;
  for (auto &a : air) { auto d = as_query(a.rf, K3); if (d.ok) { seqs.insert(d.seq); copies++; } }
  CHECK(seqs.size() == 1 && copies == 3, "retries 0: one query, 3 copies on air");
}

// F1: query retries never cost a light command a submission. 64-light alexa_query (30 s listen), then two light
// commands on separate loop passes: nothing is dropped for being over max_queue_size.
static void test_user_kept_big() {
  FastconController c;
  setup(c);
  std::vector<int32_t> ids;
  for (int i = 1; i <= 64; i++) ids.push_back(i);
  c.alexa_query(ids, 30);
  run(c, 1600);
  g_log().clear();
  c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
  c.loop();
  c.lamp_set({16}, true, 100, 255, 0, 0, -1, -1);
  run(c, 1);
  CHECK(log_count("Too many pending commands, dropped an old one") == 0,
        "user kept: no light command submission dropped for the queue bound (64-light alexa_query)");
}

// Same with a tight bound: retries are pending, the light commands fit the bound on their own, and nothing of
// theirs is dropped; a bound the commands alone exceed drops the queued retries first.
static void test_user_kept_tight() {
  FastconController c;
  setup(c);
  c.set_repeats(1);
  std::vector<int32_t> ids;
  for (int i = 1; i <= 10; i++) ids.push_back(i);
  c.alexa_query(ids, 30);
  auto counts = [&](size_t &user, size_t &retry) {
    user = retry = 0;
    for (auto &slot : c.queue_.slots_)
      for (auto &sub : slot.submissions)
        (FastconController::is_query_retry_target(slot.target) ? retry : user) += sub.packets.size();
  };
  size_t user = 0, retry = 0;
  for (int ms = 0; ms < 8000 && retry < 4; ms++) { run(c, 1); counts(user, retry); }
  CHECK(retry >= 4, "user kept: retries pending behind the originals");
  c.set_max_queue_size(user + 3);  // room for the two light commands (at most 3 packets), not for the retries
  g_log().clear();
  c.lamp_set({18}, true, 200, 255, 0, 0, -1, -1);
  c.loop();
  c.lamp_set({18}, true, 100, 255, 0, 0, -1, -1);
  CHECK(log_count("Too many pending commands") == 0, "user kept: retries do not count toward max_queue_size");
  counts(user, retry);
  c.set_max_queue_size(user);  // now the next command overflows on its own
  c.loop();
  c.lamp_set({17}, true, 50, 0, 255, 0, -1, -1);
  counts(user, retry);
  CHECK(retry == 0, "user kept: over the bound, the queued retries are dropped first");
}

// No listen: a query is sent once (no retries), however long the controller runs.
static void test_no_listen() {
  FastconController c;
  setup(c);
  const uint32_t t0 = g_now;
  c.query_state({17}, 0);  // no listen running
  c.verify_key({18}, 3, 0);  // listen 0 s: none
  snapshot(c);
  run(c, 10000);
  CHECK(queued_queries(K1, t0, t0 + 10000).size() == 1, "no listen: query_state sent once");
  CHECK(queued_queries(K3, t0, t0 + 10000).size() == 1, "no listen: verify_key with 0 s sent once");
}

// The original query's listen pause is not cut short: its copies stay a full pause apart, and a light command
// queued in that pause waits for it.
static void test_original_quiet() {
  FastconController c;
  setup(c);
  c.verify_key({17}, 3, 10);
  run(c, 1);
  const uint8_t seq = as_query(air.back().rf, K3).seq;
  run(c, 100);
  const uint32_t queued_at = g_now;
  c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
  run(c, 3000);
  const auto t = air_times(K3, seq);
  const uint32_t pause = 40 + 5 + 500;
  CHECK(t.size() == 3 && t[1] - t[0] >= pause && t[2] - t[1] >= pause, "original pause: copies a full pause apart");
  uint32_t first_user = 0;
  for (auto &a : air) if (!is_any_query(a.rf) && a.t >= queued_at) { first_user = a.t; break; }
  CHECK(first_user != 0 && first_user >= t[0] + pause, "original pause: a light command waits for it");
}

// query_listen: the question makes way for a light command, and once the lamp has answered nothing more is sent and the
// listen ends. A listen the user asked for (verify_key) stays as it was (test_original_quiet).
static void test_query_listen_ends() {
  for (bool command : {false, true}) {
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.query_state({17}, 0);
    run(c, 100);
    CHECK(c.pairing_ && c.listen_only_ && !c.query_retry_list_.empty(), "query_listen: listening for the answer");
    if (command) {
      const uint32_t queued_at = g_now;
      c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
      run(c, 200);
      uint32_t first = 0;
      for (auto &a : air) if (!is_any_query(a.rf) && a.t >= queued_at) { first = a.t; break; }
      CHECK(first != 0 && first - queued_at <= 50, "query_listen: a light command does not wait for the reply window");
    }
    c.query_retry_answered_(17, 0, c.query_retry_list_.front().kvno);
    const uint32_t t = g_now;
    run(c, 3000);
    size_t after = 0;
    for (auto &a : air) after += is_any_query(a.rf) && a.t > t;
    CHECK(after == 0, "query_listen: answered, so no more copies of the question");
    CHECK(!c.pairing_, "query_listen: answered, so the listen ends");
  }
  {  // No answer: it ends once the last retry has had its time.
    FastconController c;
    setup(c);
    c.set_query_listen(30);
    c.query_state({17}, 0);
    run(c, 12000);
    CHECK(!c.pairing_, "query_listen: out of retries, so the listen ends");
  }
  {  // Another listen meanwhile keeps its full time.
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.query_state({17}, 0);
    run(c, 100);
    c.verify_key({17}, 1, 5);
    while (!c.query_retry_list_.empty())
      c.query_retry_answered_(17, 0, c.query_retry_list_.front().kvno);
    run(c, 3000);
    CHECK(c.pairing_, "query_listen: a listen the user asked for is not cut short");
  }
}

// A light's entity ignores replies for state_reply_hold after a command: those don't end the question or the listen.
static void test_query_listen_hold() {
  auto feed = [](FastconController &c, uint8_t addr, const Key &key = K1) {
    const auto f = reply(key, addr);
    c.pairing_handle_frame_(f.data(), f.size(), true);
  };
  for (uint32_t hold : {0u, 3000u, 5000u}) {
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.set_reply_hold(17, hold);
    c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
    run(c, 2000);
    const uint32_t commanded = c.queue_.light_air_at(17);
    c.query_state({17}, 0);
    run(c, 100);
    feed(c, 17);
    run(c, 5);
    CHECK(c.pairing_ == (hold != 0), "hold: an answer the light ignores does not end the listen");
    CHECK(c.query_retry_list_.empty() == (hold == 0), "hold: and the lamp still counts as not heard");
    if (hold == 0)
      continue;
    run(c, static_cast<int>(commanded + hold - g_now) + 1);
    CHECK(c.pairing_, "hold: still listening when the hold is over");
    feed(c, 17);
    run(c, 5);
    CHECK(!c.pairing_ && c.query_retry_list_.empty(), "hold: the first answer after it ends the listen");
  }
  {  // A hold of 0 s still covers the time the command is queued: the light ignores a reply until then.
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.set_reply_hold(17, 0);
    c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
    c.query_state({17}, 0);
    run(c, 100);
    CHECK(c.light_recently_commanded(17, 0), "hold 0: the command is still queued");
    feed(c, 17);
    run(c, 5);
    CHECK(c.pairing_ && !c.query_retry_list_.empty(), "hold 0: an answer while the command is queued does not count");
    for (int i = 0; i < 3000 && c.light_recently_commanded(17, 0); i++) run(c, 1);
    feed(c, 17);
    run(c, 5);
    CHECK(!c.pairing_ && c.query_retry_list_.empty(), "hold 0: the first answer after its last copy does");
  }
  {  // Longer than the default: an answer 4 s after the command is still ignored with a hold of 5 s.
    for (uint32_t hold : {3000u, 5000u}) {
      FastconController c;
      setup(c);
      c.set_query_listen(8);
      c.set_reply_hold(17, hold);
      c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
      run(c, 1000);
      const uint32_t commanded = c.queue_.light_air_at(17);
      c.query_state({17}, 0);
      run(c, static_cast<int>(commanded + 4000 - g_now));
      feed(c, 17);
      run(c, 5);
      CHECK(c.pairing_ == (hold == 5000), "hold of 5 s: an answer after 4 s does not count, with 3 s it does");
    }
  }
  {  // A lamp nobody commanded is not held.
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.set_reply_hold(17, 3000);
    c.set_reply_hold(18, 3000);
    c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
    run(c, 1000);
    c.query_state({18}, 0);
    run(c, 100);
    feed(c, 18);
    run(c, 5);
    CHECK(!c.pairing_, "hold: another lamp's command does not matter");
  }
  {  // Without query_listen nothing changes: the first answer ends the retries.
    FastconController c;
    setup(c);
    c.set_reply_hold(17, 3000);
    c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
    run(c, 1000);
    c.verify_key({17}, 1, 5);
    run(c, 100);
    feed(c, 17);
    CHECK(c.query_retry_list_.empty(), "hold: only with query_listen");
  }
}

// As with packages/fastcon.yaml: query_listen 4s and the usual hold of 3 s, a question half a second after a
// command. (In the same moment the question's pauses push the command's repeats, and with them the hold, past the 4 s.)
static void test_query_listen_package() {
  FastconController c;
  setup(c);
  c.set_query_listen(4);
  c.set_reply_hold(17, 3000);
  c.lamp_set({17}, true, 200, 255, 0, 0, -1, -1);
  run(c, 500);
  c.query_state({17}, 0);
  const uint32_t asked = g_now;
  bool heard = false;
  while (c.pairing_ && g_now - asked < 10000) {  // the lamp answers every copy it hears, here every 100 ms
    run(c, 100);
    heard = heard || !c.light_recently_commanded(17, 3000);
    const auto f = reply(K1, 17);
    if (c.pairing_) c.pairing_handle_frame_(f.data(), f.size(), true);
  }
  CHECK(heard, "package: still listening when the entity takes answers again");
  CHECK(g_now - asked <= 4100, "package: 4 s at most");
}

// The bridge link holds questions back for a moment: retries end, but nobody has answered, so the listen goes on.
static void test_query_listen_held() {
  FastconController c;
  setup(c);
  c.set_query_listen(8);
  c.query_state({17}, 0);
  run(c, 500);
  c.hold_asking(1000);
  CHECK(c.query_retry_list_.empty(), "held: no retries");
  run(c, 7000);
  CHECK(c.pairing_, "held: the answer can still come");
  run(c, 1000);
  CHECK(!c.pairing_, "held: and the listen ends in time");
}

// query_listen with listen_priority, without retries, for all lamps, and with lamps on two keys.
static void test_query_listen_options() {
  {
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    c.set_listen_priority_ms(1500);
    c.query_state({17}, 0);
    run(c, 100);
    c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
    run(c, 4000);
    uint32_t question = 0, first = 0;
    for (auto &a : air) {
      if (is_any_query(a.rf)) { if (question == 0) question = a.t; }
      else if (first == 0) first = a.t;
    }
    CHECK(question != 0 && first != 0 && first - question >= 1400, "listen_priority: still holds the command");
  }
  {
    FastconController c;
    setup(c);
    c.set_query_listen(8);
    set_retries(c, 0);
    c.query_state({17}, 0);
    run(c, 7900);
    CHECK(c.pairing_, "query_retries 0: listens for the full time");
    run(c, 200);
    CHECK(!c.pairing_, "query_retries 0: and not longer");
  }
  for (bool listed : {false, true}) {
    FastconController c;
    setup(c);
    if (!listed)
      c.set_lamps("");
    c.set_query_listen(15);
    c.query_state({}, 0);
    run(c, 100);
    for (uint8_t id : {16, 17, 18}) {
      const auto f = reply(K1, id);
      c.pairing_handle_frame_(f.data(), f.size(), true);
    }
    run(c, 14000);
    CHECK(c.pairing_ == !listed, "all lamps: the full time only without a lamp list");
  }
  {  // Two keys: one submission with a frame for each.
    FastconController c;
    setup(c);
    c.set_light_kvno({18}, 3);
    c.set_query_listen(8);
    c.query_state({17, 18}, 0);
    run(c, 60);
    CHECK(c.query_retry_list_.size() == 2, "two keys: two questions");
    auto feed = [&](uint8_t addr, const Key &key) {
      const auto f = reply(key, addr);
      c.pairing_handle_frame_(f.data(), f.size(), true);
    };
    auto copies = [&](const Key &key, uint32_t since) {
      size_t n = 0;
      for (auto &a : air) n += a.t > since && as_query(a.rf, key).ok;
      return n;
    };
    feed(17, K1);
    const uint32_t t1 = g_now;
    run(c, 1000);
    CHECK(copies(K1, t1) == 0, "two keys: no more copies for the key that has answered");
    CHECK(copies(K3, t1) > 0 && c.pairing_, "two keys: the other one is still asked");
    feed(18, K3);
    const uint32_t t2 = g_now;
    run(c, 3000);
    CHECK(copies(K1, t2) + copies(K3, t2) == 0 && !c.pairing_, "two keys: all answered, nothing more goes out");
  }
}

// Two keys, and the lamp on the second one answers first.
static void test_second_key_first() {
  FastconController c;
  setup(c);
  c.set_light_kvno({18}, 3);
  c.set_query_listen(8);
  c.query_state({17, 18}, 0);
  run(c, 60);
  auto copies = [&](const Key &key, uint32_t since) {
    size_t n = 0;
    for (auto &a : air) n += a.t > since && as_query(a.rf, key).ok;
    return n;
  };
  const auto second = reply(K3, 18);
  c.pairing_handle_frame_(second.data(), second.size(), true);
  const uint32_t t1 = g_now;
  run(c, 1000);
  CHECK(copies(K3, t1) == 0, "second key first: no more copies for it");
  CHECK(copies(K1, t1) > 0 && c.pairing_, "second key first: the lamp on the first key is still asked");
  const auto first = reply(K1, 17);
  c.pairing_handle_frame_(first.data(), first.size(), true);
  const uint32_t t2 = g_now;
  run(c, 3000);
  CHECK(copies(K1, t2) + copies(K3, t2) == 0 && !c.pairing_, "second key first: all answered, nothing more goes out");
}

// A listen or key check keeps its full time when a query_listen question comes before or after it.
static void test_query_listen_with_other_listens() {
  for (bool verify : {false, true})
    for (bool question_first : {false, true}) {
      FastconController c;
      setup(c);
      c.set_query_listen(3);
      auto question = [&]() { c.query_state({17}, 0); };
      auto other = [&]() { verify ? c.verify_key({17}, 1, 12) : c.listen(12); };
      if (question_first) question(); else other();
      run(c, 500);
      if (question_first) other(); else question();
      const uint32_t second = g_now;
      run(c, 200);
      const auto f = reply(K1, 17);
      c.pairing_handle_frame_(f.data(), f.size(), true);
      const uint32_t end = (question_first ? second : second - 500) + 12000;
      run(c, static_cast<int>(end - g_now) - 50);
      CHECK(c.pairing_, "listen or verify_key with a question: the answer does not end it, it keeps its full time");
      run(c, 100);
      CHECK(!c.pairing_, "listen or verify_key with a question: and not longer");
    }
}

// ESPHome's loop runs without its pause only until everything has gone out once.
static void test_fast_loop() {
  FastconController c;
  setup(c);
  run(c, 5);
  CHECK(!c.fast_loop_.started, "fast loop: off when idle");
  c.lamp_set({16, 18}, true, 200, 255, 0, 0, -1, -1);  // power and state for each: 4 frames, 3 times
  run(c, 5);
  CHECK(c.fast_loop_.started, "fast loop: on while a frame has not gone out yet");
  run(c, 5 * 45);
  CHECK(!c.fast_loop_.started && !c.queue_.empty(), "fast loop: off for the repeats");
  run(c, 2000);
  CHECK(!c.fast_loop_.started && c.queue_.empty(), "fast loop: off when all is sent");
  // The radio refuses: it is tried again after a pause, so no fast loop.
  refuse_adv = true;
  c.lamp_set({16}, true, 100, 255, 0, 0, -1, -1);
  run(c, 60);
  CHECK(c.adv_failures_ > 0 && !c.fast_loop_.started, "fast loop: off while the radio refuses");
  refuse_adv = false;
  run(c, 3000);
  CHECK(c.queue_.empty() && !c.fast_loop_.started, "fast loop: off again after the radio is back");
  // A question's reply window during a listen the user asked for.
  c.verify_key({17}, 1, 5);
  run(c, 100);
  c.lamp_set({16}, true, 200, 255, 0, 0, -1, -1);
  run(c, 5);
  CHECK(c.quiet_ && !c.fast_loop_.started, "fast loop: off during the reply window");
}

// SDK query: an alexa_query entry ends on an Alexa reply (kind 1), not on a state reply (kind 0).
static void test_sdk_kind() {
  FastconController c;
  setup(c);
  const uint32_t t0 = g_now;
  c.alexa_query({17}, 10);
  snapshot(c);
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  run(c, 100);
  feed(reply(K1, 17, 0));
  run(c, 1500);
  CHECK(queued_queries(K1, t0 + 1, t0 + 1600).empty(), "sdk: (no status query involved)");
  size_t n = 0;
  for (auto &q : queued_log) n += as_query(q.rf, K1, 0x42).ok;
  CHECK(n == 2, "sdk: a state reply does not end an alexa_query's retries");
  feed(reply(K1, 17, 1));
  run(c, 8000);
  n = 0;
  for (auto &q : queued_log) n += as_query(q.rf, K1, 0x42).ok;
  CHECK(n == 2, "sdk: an Alexa reply ends them");
}

// timer_query is never retried (its frame carries the local time).
static void test_timer_query() {
  FastconController c;
  setup(c);
  c.timer_query(17, 600, 10);
  snapshot(c);
  run(c, 10000);
  CHECK(queued_log.size() == 1, "timer_query: sent once, no retries");
}

// At most 64 retry entries; the oldest goes first.
static void test_entry_cap() {
  FastconController c;
  setup(c);
  c.listen(10);
  for (int id = 1; id <= 70; id++) c.alexa_query({id}, 10);
  CHECK(c.query_retry_list_.size() == 64, "cap: 64 retry entries");
  CHECK(!c.query_retry_list_.empty() && c.query_retry_list_.front().inner.high_addr == 7, "cap: the oldest dropped");
}

// "All lamps": the key with listed lamps stops once they have all answered; a key with none listed always runs the
// full count, even when some light answers under it.
static void test_all_lamps() {
  FastconController c;
  setup(c);
  c.listen(10);
  const uint32_t t0 = g_now;
  c.query_state({}, 0);
  snapshot(c);
  auto feed = [&](const std::vector<uint8_t> &f) { c.pairing_handle_frame_(f.data(), f.size(), true); };
  run(c, 100);
  for (uint8_t id : {16, 17, 18}) feed(reply(K1, id));
  feed(reply(K3, 99));  // a light answering under key 3, where no lamp is listed
  run(c, 9800);
  CHECK(queued_queries(K1, t0, t0 + 9900).size() == 1, "all lamps: key 1 stops once 16, 17, 18 answered");
  CHECK(queued_queries(K3, t0, t0 + 9900).size() == 3, "all lamps: key 3 (none listed) runs the full count");
}

// The same query asked again replaces its entry: one set of retries, not two.
static void test_dedupe() {
  FastconController c;
  setup(c);
  const uint32_t t0 = g_now;
  c.verify_key({17}, 3, 10);
  snapshot(c);
  run(c, 200);
  c.verify_key({17}, 3, 10);
  snapshot(c);
  CHECK(c.query_retry_list_.size() == 1, "dedupe: one entry");
  run(c, 9500);
  CHECK(queued_queries(K3, t0, t0 + 9700).size() == 4, "dedupe: 2 originals + 2 retries");
}

int main() {
  test_timing(100000, 1500);
  test_timing(0xFFFFFFFFu - 1300, 1500);  // due falls after the millis() wrap, the hold ends before it
  test_timing(100000, 500);              // due while the original is still queued: held
  test_user_kept_big();
  test_user_kept_tight();
  test_no_listen();
  test_original_quiet();
  test_query_listen_ends();
  test_query_listen_hold();
  test_query_listen_package();
  test_query_listen_held();
  test_query_listen_options();
  test_second_key_first();
  test_query_listen_with_other_listens();
  test_fast_loop();
  test_sdk_kind();
  test_timer_query();
  test_entry_cap();
  test_all_lamps();
  test_dedupe();
  test_stop_per_id();
  test_cancel();
  test_user_first();
  test_retries_off();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
