// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the echo watch (fastcon_echo.cpp): the ring of frames we sent and its matching (exact, forward bit
// flipped, one header byte differing, payload differing, expiry, eviction), the controller hooks (own address
// ignored, only while listening, hashes and no frame bytes in the logs), echo_probe (a kind-0 status query with
// the requested forward bit and key, read-only, refusals) and echo_watch off changing nothing on air.
#include <array>
#include <cstdio>
#include <cstring>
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

// Every frame put on air (the bytes after the company ID), with its air time.
static std::vector<uint8_t> cur;
static std::vector<std::vector<uint8_t>> aired;
static std::vector<uint32_t> aired_at;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { aired.push_back(cur); aired_at.push_back(g_now); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const std::array<uint8_t, 4> K1 = {0x11, 0x22, 0x33, 0x44};
static const std::array<uint8_t, 4> K2 = {0x55, 0x66, 0x77, 0x88};
// Made-up addresses (locally administered), never real devices.
static const uint8_t OWN[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0x01};
static const uint8_t LAMP_A[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0xa1};
static const uint8_t LAMP_B[6] = {0x02, 0x00, 0x00, 0x00, 0x00, 0xb2};

static void reset(FastconController &c, bool echo) {
  cur.clear(); aired.clear(); aired_at.clear();
  g_log().clear();
  g_now = 100000;
  c.set_mesh_key(K1);
  c.set_key(2, "55667788", false);
  c.set_query_retries(0);
  c.set_echo_watch(echo);
  c.set_echo_own_address(OWN);
}
static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &air, const uint8_t addr[6], int8_t rssi = -60) {
  esp32_ble::BLEScanResult r{};
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  memcpy(r.bda, addr, 6);
  r.rssi = rssi;
  r.ble_adv[0] = 2; r.ble_adv[1] = 0x01; r.ble_adv[2] = 0x06;  // flags, as our adverts carry them
  r.ble_adv[3] = static_cast<uint8_t>(3 + air.size());
  r.ble_adv[4] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
  r.ble_adv[5] = 0xf0;
  r.ble_adv[6] = 0xff;
  memcpy(r.ble_adv + 7, air.data(), air.size());
  r.adv_data_len = static_cast<uint8_t>(7 + air.size());
  return r;
}

static size_t count_log(const std::string &needle) {
  size_t n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}
static std::string last_log(const std::string &needle) {
  std::string out;
  for (auto &l : g_log()) if (l.find(needle) != std::string::npos) out = l;
  return out;
}
// Whitening is an XOR stream, so decoding the payload of a long frame: dewhiten, XOR the key.
static std::vector<uint8_t> dewhiten(const std::vector<uint8_t> &air) {
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), air.begin(), air.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  return std::vector<uint8_t>(buf.begin() + 15, buf.end());
}

// What a lamp's relay of a frame we aired looks like to a scanner (seen on hardware, 2026-12-21): the PLAIN frame.
// Our advert bytes are pre-whitened with the channel-37 stream, which the BLE radio's own whitening cancels on
// air; the lamp re-sends the plain frame in an ordinary advert, so the scan callback gets a5 5a + header + payload.
static std::vector<uint8_t> relay(const std::vector<uint8_t> &aired_bytes) { return dewhiten(aired_bytes); }
// The body alone (header + data) of an old-protocol frame: the other form an old-protocol relay may take.
static std::vector<uint8_t> relay_body(const std::vector<uint8_t> &aired_bytes) {
  const auto p = dewhiten(aired_bytes);
  return std::vector<uint8_t>(p.begin() + 6, p.end() - 2);
}
// The bytes we put in our advert, re-whitened for another channel's seed: the form a pre-whitening sender (the
// app, another bridge) or a raw-radio device could produce, never a lamp's relay.
static std::vector<uint8_t> rewhiten(const std::vector<uint8_t> &air, uint32_t seed) {
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), air.begin(), air.end());
  WhiteningContext a, b;
  whitening_init(0x25, a);
  whitening_encode(buf, a);
  whitening_init(seed, b);
  whitening_encode(buf, b);
  return std::vector<uint8_t>(buf.begin() + 15, buf.end());
}

// No log line may carry frame bytes (4 or more of any aired frame in a row, in any hex spelling) nor an address.
static bool logs_clean(const std::vector<std::vector<uint8_t>> &frames) {
  for (auto &l : g_log()) {
    std::string low = l;
    for (auto &ch : low) ch = static_cast<char>(tolower(ch));
    for (auto &f : frames)
      for (size_t i = 0; i + 4 <= f.size(); i++)
        for (const char *sep : {"", " ", ":"}) {
          char hex[32];
          snprintf(hex, sizeof(hex), "%02x%s%02x%s%02x%s%02x", f[i], sep, f[i + 1], sep, f[i + 2], sep, f[i + 3]);
          if (low.find(hex) != std::string::npos) { printf("  leaked frame bytes: %s\n", l.c_str()); return false; }
        }
    for (const uint8_t *a : {OWN, LAMP_A, LAMP_B})
      for (const char *fmt : {"%02x:%02x:%02x:%02x:%02x:%02x", "%02x%02x%02x%02x%02x%02x"}) {
        char hex[32];
        snprintf(hex, sizeof(hex), fmt, a[0], a[1], a[2], a[3], a[4], a[5]);
        if (low.find(hex) != std::string::npos) { printf("  leaked address: %s\n", l.c_str()); return false; }
      }
  }
  return true;
}

// The frame a status query (kind 0, one light) gets from the existing query path, with a given sequence number.
static std::vector<uint8_t> query_frame(FastconController &c, uint8_t id, const std::array<uint8_t, 4> &key,
                                        uint8_t seq) {
  std::vector<uint8_t> payload(18, 0);
  payload[1] = 0x40;
  payload[4] = id;
  payload[5] = 0x01;
  FastconController::SendKeyScope scope(&c, &key);
  c.sequence_ = seq;
  return c.diag_long_frame_(c.diag_body_(5, payload));
}

// bridge_frame_layout (utils.cpp): markers per seed, de-whitened output equal to the plain whitening stream, and the
// vendor app's device control upload prefix (6d b6 43 68 93 1d) being an old-layout frame on channel 37.
static std::vector<uint8_t> whiten_with(const std::vector<uint8_t> &plain, uint32_t seed) {
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), plain.begin(), plain.end());
  WhiteningContext ctx;
  whitening_init(seed, ctx);
  whitening_encode(buf, ctx);
  return std::vector<uint8_t>(buf.begin() + 15, buf.end());
}
static void test_layout() {
  std::vector<uint8_t> lng = {0xa5, 0x5a};
  for (int i = 0; i < 22; i++) lng.push_back(static_cast<uint8_t>(0x30 + 7 * i));
  std::vector<uint8_t> old = {reverse_bits(0x71), reverse_bits(0x0f), reverse_bits(0x55), reverse_bits(0xc3), reverse_bits(0xc2), reverse_bits(0xc1)};
  for (int i = 0; i < 10; i++) old.push_back(static_cast<uint8_t>(0x90 + 3 * i));
  for (uint32_t seed : {0x25u, 0x26u, 0x27u}) {
    for (const auto *plain : {&lng, &old}) {
      const auto air = whiten_with(*plain, seed);
      uint8_t dw[64] = {0};
      const auto want = plain == &lng ? BRIDGE_FRAME_LONG : BRIDGE_FRAME_OLD;
      CHECK(bridge_frame_layout(air.data(), air.size()) == want, "layout: detected for every channel's seed");
      CHECK(bridge_frame_layout(air.data(), air.size(), dw) == want &&
                std::equal(plain->begin(), plain->end(), dw),
            "layout: de-whitened bytes are the plain frame");
    }
    auto third = whiten_with(old, seed);
    third[2] ^= 0x01;
    CHECK(bridge_frame_layout(third.data(), third.size()) == BRIDGE_FRAME_NONE, "layout: old marker needs all 3 bytes");
    const auto short_old = whiten_with(std::vector<uint8_t>(old.begin(), old.begin() + 11), seed);
    CHECK(bridge_frame_layout(short_old.data(), short_old.size()) == BRIDGE_FRAME_NONE, "layout: old frame too short");
  }
  const std::vector<uint8_t> dev_ctrl = {0x6d, 0xb6, 0x43, 0x68, 0x93, 0x1d, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
  uint8_t dw[16] = {0};
  CHECK(bridge_frame_layout(dev_ctrl.data(), dev_ctrl.size(), dw) == BRIDGE_FRAME_OLD && dw[3] == reverse_bits(0xc3) &&
            dw[4] == reverse_bits(0xc2) && dw[5] == reverse_bits(0xc1),
        "layout: a device control upload is an old-layout frame at C1 C2 C3 (bit-reversed, as prepare_payload sends it)");
  const std::vector<uint8_t> plain_lamp(16, 0x00);
  CHECK(bridge_frame_layout(plain_lamp.data(), 5) == BRIDGE_FRAME_NONE, "layout: too short");
}

// --- EchoRing on its own ---------------------------------------------------------------------------------------
static void test_ring() {
  FastconController c;
  reset(c, true);
  const auto f = query_frame(c, 17, K1, 40);
  const auto g = query_frame(c, 18, K1, 41);  // another frame: same header layout, other payload
  const auto fr = relay(f), gr = relay(g);     // as relays deliver them: plain
  EchoRing r;
  EchoMeta m; m.light = 17; m.kvno = 1; m.kind = 0;
  r.note_sent(f.data(), f.size(), 1000, m);
  CHECK(r.size() == 1, "ring: a sent frame is kept");
  r.note_sent(f.data(), f.size(), 1100, m);
  CHECK(r.size() == 1, "ring: a repeat copy is the same entry");

  EchoHit h;
  CHECK(r.match(fr.data(), fr.size(), LAMP_A, -50, 1300, &h), "ring: exact copy matches");
  CHECK(h.diff_mask == 0 && h.first && h.dt_ms == 200 && h.meta.light == 17 && h.meta.kvno == 1 && h.meta.kind == 0,
        "ring: exact match, first from that source, dt from the last send, meta kept");
  CHECK(h.seq == 40 && h.fwd, "ring: sent seq and forward bit decoded from the frame");
  CHECK(r.match(fr.data(), fr.size(), LAMP_A, -50, 1310, &h) && !h.first, "ring: the same source again is not first");

  auto flipped = fr;
  flipped[2] ^= 0x80;  // header byte 0 bit 7: the forward bit
  CHECK(r.match(flipped.data(), flipped.size(), LAMP_A, -50, 1320, &h), "ring: forward bit flipped matches");
  CHECK(h.diff_mask == 0x01 && h.first && !h.heard_fwd && h.fwd, "ring: forward flip = header byte 0, heard fwd=0");

  for (int n = 0; n < 4; n++) {
    auto x = fr;
    x[2 + n] ^= 0x5a;
    EchoHit hn;
    CHECK(r.match(x.data(), x.size(), LAMP_B, -70, 1400, &hn) && hn.diff_mask == (1u << n),
          "ring: one header byte differing matches and names that byte");
  }
  auto seq_cs = fr;
  seq_cs[3] ^= 0x01; seq_cs[5] ^= 0x01;  // a relay renumbering: sequence and checksum differ
  CHECK(r.match(seq_cs.data(), seq_cs.size(), LAMP_B, -70, 1400, &h) && h.diff_mask == 0x0a,
        "ring: sequence + checksum differing matches (bytes 1,3)");
  CHECK(h.heard_seq == (40 ^ 0x01) && h.seq == 40, "ring: heard sequence decoded from the heard frame");

  for (size_t i = 6; i < fr.size(); i++) {
    auto p = fr;
    p[i] ^= 0x01;
    if (r.match(p.data(), p.size(), LAMP_A, -50, 1500, nullptr)) {
      CHECK(false, "ring: a payload byte differing never matches");
      break;
    }
  }
  CHECK(!r.match(gr.data(), gr.size(), LAMP_A, -50, 1500, nullptr), "ring: a frame we never sent does not match");
  auto shorter = std::vector<uint8_t>(fr.begin(), fr.end() - 1);
  CHECK(!r.match(shorter.data(), shorter.size(), LAMP_A, -50, 1500, nullptr), "ring: another length does not match");
  auto prefix = fr;
  prefix[0] ^= 0x01;  // the a5 5a marker
  CHECK(!r.match(prefix.data(), prefix.size(), LAMP_A, -50, 1500, nullptr), "ring: marker differing does not match");

  // Expiry: 10 s after the last send the frame leaves the ring with its summary.
  std::vector<EchoSummary> out;
  r.expire(1100 + EchoRing::LIFETIME_MS - 1, out);
  CHECK(out.empty() && r.size() == 1, "ring: kept until its lifetime is over");
  CHECK(r.match(fr.data(), fr.size(), LAMP_A, -50, 1100 + EchoRing::LIFETIME_MS - 1, nullptr), "ring: matches until then");
  CHECK(!r.match(fr.data(), fr.size(), LAMP_A, -50, 1100 + EchoRing::LIFETIME_MS, nullptr), "ring: no match once expired");
  r.expire(1100 + EchoRing::LIFETIME_MS, out);
  CHECK(out.size() == 1 && r.size() == 0, "ring: expired entry summarised and removed");
  if (out.size() == 1)
    CHECK(out[0].copies == 9 && out[0].sources == 2 && out[0].meta.light == 17 && out[0].seq == 40 && out[0].fwd,
          "ring: summary counts every copy and distinct sources");

  // Exact wins over a header variant: two sends with the same payload, different sequence numbers.
  EchoRing r2;
  const auto s1 = query_frame(c, 20, K1, 60), s2 = query_frame(c, 20, K1, 61);
  r2.note_sent(s1.data(), s1.size(), 2000, m);
  r2.note_sent(s2.data(), s2.size(), 2100, m);
  CHECK(r2.match(relay(s1).data(), s1.size(), LAMP_A, -50, 2200, &h) && h.diff_mask == 0 && h.seq == 60,
        "ring: an exact match is preferred over a header-only match");
  // Equal header distance to both (a third sequence number: bytes 1 and 3 differ from each): the newest send wins.
  const auto s3 = query_frame(c, 20, K1, 62);
  CHECK(r2.match(relay(s3).data(), s3.size(), LAMP_A, -50, 2200, &h) && h.diff_mask == 0x0a && h.seq == 61,
        "ring: a tie goes to the frame sent last");

  // RSSI range of the copies, in the summary.
  EchoRing r5;
  r5.note_sent(s1.data(), s1.size(), 5000, m, 7);
  for (int8_t v : {-61, -48, -77, -50}) r5.match(relay(s1).data(), s1.size(), LAMP_A, v, 5100, nullptr);
  std::vector<EchoSummary> rs;
  r5.expire(5000 + EchoRing::LIFETIME_MS, rs);
  CHECK(rs.size() == 1 && rs[0].copies == 4 && rs[0].sources == 1 && rs[0].rssi_min == -77 && rs[0].rssi_max == -48 &&
            rs[0].listen_gen == 7,
        "ring: summary keeps the RSSI range (one shared address: sources=1) and the listen counter");

  // The bytes we put in our advert (channel-37 pre-whitened), or re-whitened for 38/39, are never what a relay
  // sends: not a copy (a pre-whitening sender's own frame would look like that, not a relay).
  EchoRing r6;
  r6.note_sent(s1.data(), s1.size(), 6000, m);
  for (uint32_t seed : {0x25u, 0x26u, 0x27u}) {
    const auto w = rewhiten(s1, seed);
    CHECK(!r6.match(w.data(), w.size(), LAMP_A, -50, 6100, nullptr), "ring: whitened bytes are not a relay's copy");
  }
  CHECK(r6.match(relay(s1).data(), s1.size(), LAMP_A, -50, 6100, &h) && h.diff_mask == 0, "ring: the plain copy is");

  // Full ring: the oldest frame is pushed out with its summary.
  EchoRing r3;
  for (int k = 0; k < static_cast<int>(EchoRing::SIZE) + 1; k++) {
    const auto fk = query_frame(c, static_cast<uint8_t>(1 + k), K1, static_cast<uint8_t>(10 + k));
    r3.note_sent(fk.data(), fk.size(), 3000 + k, m);
  }
  std::vector<EchoSummary> ev;
  r3.expire(3100, ev);
  CHECK(r3.size() == EchoRing::SIZE && ev.size() == 1 && ev[0].seq == 10, "ring: full ring pushes out the oldest");

  // Frames that are not FastCon are not kept.
  EchoRing r4;
  const std::vector<uint8_t> junk(20, 0x42);
  r4.note_sent(junk.data(), junk.size(), 10, m);
  CHECK(r4.size() == 0, "ring: unparseable frames ignored");
  const uint16_t ha = EchoRing::addr_hash(LAMP_A), hb = EchoRing::addr_hash(LAMP_B);
  CHECK(ha != hb, "ring: different addresses hash differently");
}

// Old-protocol frames (single-light commands) carry a CRC over the header: header variants still match.
static void test_old_protocol() {
  FastconController c;
  reset(c, true);
  const auto f = c.lamp_frame(5, {0x80});
  EchoRing r;
  EchoMeta m;
  r.note_sent(f.data(), f.size(), 1000, m);
  CHECK(r.size() == 1, "old: single-light frame kept");
  EchoHit h;
  // How lamps relay old-protocol frames is not seen on hardware yet: the whole plain frame and the body alone match.
  const auto full = relay(f), body = relay_body(f);
  CHECK(full.size() == f.size() && body.size() == f.size() - 8, "old: plain forms");
  CHECK(r.match(full.data(), full.size(), LAMP_A, -40, 1010, &h) && h.diff_mask == 0, "old: plain copy matches");
  CHECK(r.match(body.data(), body.size(), LAMP_A, -40, 1010, &h) && h.diff_mask == 0, "old: body-only copy matches");
  auto x = full;
  x[6] ^= 0x80;                  // header byte 0 (after 71 0f 55 and the 3 address bytes)
  x[x.size() - 1] ^= 0x33;       // and its CRC
  CHECK(r.match(x.data(), x.size(), LAMP_A, -40, 1010, &h) && h.diff_mask == 0x01 && h.heard_fwd != h.fwd,
        "old: forward + CRC differ: hdr0");
  auto bx = body;
  bx[0] ^= 0x80;
  bx[1] ^= 0x01;
  CHECK(r.match(bx.data(), bx.size(), LAMP_A, -40, 1010, &h) && h.diff_mask == 0x03, "old: body with fwd+seq: hdr0,1");
  auto crc_only = full;
  crc_only[crc_only.size() - 2] ^= 0x01;
  CHECK(!r.match(crc_only.data(), crc_only.size(), LAMP_A, -40, 1010, nullptr), "old: only the CRC differing: no match");
  auto data_diff = full;
  data_diff[11] ^= 0x01;
  CHECK(!r.match(data_diff.data(), data_diff.size(), LAMP_A, -40, 1010, nullptr), "old: data differing: no match");
  auto bdata = body;
  bdata[5] ^= 0x01;
  CHECK(!r.match(bdata.data(), bdata.size(), LAMP_A, -40, 1010, nullptr), "old: body data differing: no match");
  auto addr = full;
  addr[3] ^= 0x01;
  CHECK(!r.match(addr.data(), addr.size(), LAMP_A, -40, 1010, nullptr), "old: address differing: no match");
  // Whitened bytes (as aired, or re-whitened for 38/39) are a pre-whitening sender's form, not a relay's.
  for (uint32_t seed : {0x25u, 0x26u, 0x27u}) {
    const auto w = rewhiten(f, seed);
    CHECK(bridge_frame_layout(w.data(), w.size()) == BRIDGE_FRAME_OLD, "old: whitened copy is an old-layout frame");
    CHECK(!r.match(w.data(), w.size(), LAMP_A, -40, 1010, nullptr), "old: whitened bytes are not a relay's copy");
  }
}

// OwnFrames capacity (16 frames): 17 distinct frames within 10 s push out the one sent longest ago, and only it.
static void test_own_frames_capacity() {
  FastconController c;
  reset(c, false);
  OwnFrames o;
  std::vector<std::vector<uint8_t>> sent;
  const size_t n = 17;  // distinct frames, 100 ms apart: all within one lifetime (a literal: the capacity is pinned)
  for (size_t k = 0; k < n; k++) {
    sent.push_back(c.lamp_frame(5, {static_cast<uint8_t>(k)}));
    o.note_sent(sent.back().data(), sent.back().size(), 1000 + 100 * k);
  }
  const uint32_t now = 1000 + 100 * n;
  CHECK(now - 1000 < OwnFrames::LIFETIME_MS, "own frames: all sent within 10 s");
  const auto second = relay(sent[1]), evicted = relay(sent[0]), newest = relay(sent[n - 1]);
  CHECK(o.is_copy(second.data(), second.size(), now), "own frames: the 2nd-oldest is still kept");
  CHECK(o.is_copy(newest.data(), newest.size(), now), "own frames: the newest is kept");
  CHECK(!o.is_copy(evicted.data(), evicted.size(), now), "own frames: the oldest was pushed out");
  for (size_t k = 1; k < n; k++) {
    const auto r = relay_body(sent[k]);
    CHECK(o.is_copy(r.data(), r.size(), now), "own frames: every kept frame matches");
  }
}

// OwnFrames: a re-send of the same frame restarts its 10 s.
static void test_own_frames_resend() {
  FastconController c;
  reset(c, false);
  OwnFrames o;
  const auto f = c.lamp_frame(5, {0x80});
  o.note_sent(f.data(), f.size(), 1000);
  o.note_sent(f.data(), f.size(), 9000);  // the same frame again, 8 s later
  const auto r = relay(f);
  CHECK(o.is_copy(r.data(), r.size(), 16000), "own frames: re-sent at 8 s, still recognised at 15 s");
  CHECK(!o.is_copy(r.data(), r.size(), 19000), "own frames: forgotten 10 s after the re-send");
}

// --- Controller ------------------------------------------------------------------------------------------------
static void test_probe_and_echo() {
  FastconController c;
  reset(c, true);
  c.sequence_ = 90;
  c.echo_probe({200}, 1, false, 3);
  CHECK(c.pairing_ && c.listen_only_, "probe: starts a listen");
  run(c, 300);
  CHECK(!aired.empty(), "probe: the query goes on air");
  if (aired.empty()) return;
  const auto f = aired[0];
  for (auto &a : aired) CHECK(a == f, "probe: only that frame (no retries)");
  // The same frame the query path builds, with the forward bit cleared.
  auto expect = query_frame(c, 200, K1, 90);
  const auto dw = dewhiten(f), de = dewhiten(expect);
  CHECK(f.size() == expect.size(), "probe: query frame size");
  CHECK(std::equal(f.begin() + 6, f.end(), expect.begin() + 6), "probe: payload identical to the status query (kind 0)");
  const uint8_t h0 = dw[2] ^ DEFAULT_ENCRYPT_KEY[0], h0e = de[2] ^ DEFAULT_ENCRYPT_KEY[0];
  CHECK(h0 == (h0e & 0x7f) && !(h0 & 0x80), "probe: header byte 0 is the query's with forward cleared");
  CHECK((dw[3] ^ DEFAULT_ENCRYPT_KEY[1]) == 90, "probe: sequence");
  CHECK(c.echo_->size() == 1, "probe: the aired frame is in the ring");
  CHECK(count_log("ECHO-PROBE light=200 kvno=1 fwd=0 seq=90") == 1, "probe: logged");

  // Heard back: from our own address (ignored), from two lamps (exact, and one with the forward bit set).
  const size_t before = count_log("ECHO src=");
  g_now += 120;
  c.gap_scan_event_handler(advert(relay(f), OWN));
  CHECK(count_log("ECHO src=") == before, "own address ignored");
  c.gap_scan_event_handler(advert(relay(f), LAMP_A, -55));
  c.gap_scan_event_handler(advert(relay(f), LAMP_A, -56));  // repeats of the same relay: counted, one line
  char want[160];
  snprintf(want, sizeof(want), "ECHO src=%04x rssi=-55 dt_ms=", (unsigned) EchoRing::addr_hash(LAMP_A));
  CHECK(count_log(want) == 1, "echo: one line per source, with the address hash");
  const std::string line = last_log(want);
  CHECK(line.find("light=200 kvno=1 kind=0 fwd=0 seq=90 match=exact") != std::string::npos, "echo: fields of the frame");
  auto fwd = relay(f);
  fwd[2] ^= 0x80;
  c.gap_scan_event_handler(advert(fwd, LAMP_B, -70));
  CHECK(count_log("match=hdr0 hfwd=1 hseq=90") == 1, "echo: forward bit set by the relay: hdr0, heard fwd 1");
  // Another FastCon frame from a lamp (its own reply, say): no echo line.
  auto other = relay(f);
  other[12] ^= 0x10;
  c.gap_scan_event_handler(advert(other, LAMP_A));
  CHECK(count_log("ECHO src=") == before + 2, "echo: frames we did not send are not echoes");

  // Summary once the frame leaves the ring.
  run(c, 2000);  // the probe's last repeat goes on air (queries get a quiet window after each copy)
  CHECK(c.echo_->size() == 1 && count_log("ECHO-SUM") == 0, "summary: not before its lifetime is over");
  run(c, static_cast<int>(EchoRing::LIFETIME_MS));
  CHECK(count_log("ECHO-SUM light=200 kvno=1 kind=0 fwd=0 seq=90 copies=3 sources=2 rssi=-70..-55 listen_ended=1") == 1,
        "summary: copies from others only, distinct addresses, RSSI range, the 3 s listen ended before it");
  CHECK(c.echo_->size() == 0, "summary: ring empty again");
  CHECK(logs_clean(aired), "logs: no frame bytes and no addresses, only hashes");
}

// Copies heard after the listen ended are not matched (the scan hook only runs while listening), even while the
// frame is still in the ring; a frame that expires while the listen still runs has no listen_ended mark.
static void test_listen_gate() {
  FastconController c;
  reset(c, true);
  c.echo_probe({30}, 1, true, 2);
  run(c, 400);
  CHECK(!aired.empty(), "gate: probe aired");
  if (aired.empty()) return;
  const auto f = aired[0];
  run(c, 2500);  // the 2 s listen is over; the frame is still in the ring
  CHECK(!c.pairing_ && c.echo_->size() == 1, "gate: listen over, frame still kept");
  const size_t before = count_log("ECHO src=");
  c.gap_scan_event_handler(advert(relay(f), LAMP_A));
  CHECK(count_log("ECHO src=") == before, "gate: no echo matched once the listen ended");
  run(c, static_cast<int>(EchoRing::LIFETIME_MS));
  CHECK(count_log("ECHO-SUM light=30 kvno=1 kind=0 fwd=1") == 1 && count_log("copies=0 sources=0 listen_ended=1") == 1,
        "gate: summary says the listen ended (copies=0 is not 'no relay')");

  FastconController l;
  reset(l, true);
  l.echo_probe({31}, 1, true, 30);
  run(l, static_cast<int>(EchoRing::LIFETIME_MS) + 3000);
  CHECK(l.pairing_ && count_log("ECHO-SUM light=31") == 1 && count_log("listen_ended") == 0,
        "gate: expired during the listen: no listen_ended mark");
}

// A relayed copy of a probe (forward 0 or 1, a used or an unused light ID), in the plain form relays arrive in,
// never becomes a "Found lamp" line or a reply, while listening or pairing, with or without echo_watch; it is
// counted as a relayed copy of ours. Our old-protocol frames relayed (whole plain frame or body alone) are not
// "heartbeats of another mesh". The whitened forms (a pre-whitening sender's) stay filtered as before.
static void test_relayed_probe_not_a_lamp() {
  for (bool fwd : {false, true})
    for (int id : {17, 200}) {
      FastconController c;
      reset(c, true);
      c.echo_probe({id}, 1, fwd, 5);
      run(c, 400);
      CHECK(!aired.empty(), "relay: probe aired");
      if (aired.empty()) return;
      const auto f = relay(aired[0]);
      for (int k = 0; k < 4; k++) c.gap_scan_event_handler(advert(f, LAMP_A, -60 - k));
      auto rewritten = f;
      rewritten[2] ^= 0x80;  // a relay flipping the forward bit
      rewritten[3] ^= 0x05;  // and renumbering (sequence + checksum)
      rewritten[5] ^= 0x05;
      c.gap_scan_event_handler(advert(rewritten, LAMP_B));
      CHECK(count_log("Found lamp") == 0 && c.pairing_lamps_.empty() && count_log("REPLY") == 0,
            "relay: no found lamp or reply while listening");
      CHECK(c.pairing_heard_.own_copies == 5 && c.pairing_heard_.answers == 0 && c.pairing_heard_.whitened == 0,
            "relay: counted as copies of our own frames");
      CHECK(count_log("ECHO src=") == 2, "relay: the echo watch sees them (exact, and the rewritten header)");
      run(c, 6000);
      c.start_pairing({40}, 30, "");
      g_log().clear();
      c.gap_scan_event_handler(advert(f, LAMP_A));
      c.gap_scan_event_handler(advert(rewritten, LAMP_B));
      run(c, 5);
      CHECK(count_log("Found lamp") == 0 && c.pairing_lamps_.empty(), "relay: no found lamp while pairing");
      CHECK(logs_clean(aired), "relay: no frame bytes in the log");
      c.stop_pairing();
    }
  FastconController o;
  reset(o, false);  // the guard is always on, echo_watch or not
  o.listen(5);
  const auto old = o.lamp_frame(5, {0x80});
  o.queueCommand(5, old);
  run(o, 300);
  CHECK(!aired.empty(), "relay: old frame aired");
  if (aired.empty()) return;
  const uint32_t other_before = o.pairing_heard_.other_mesh, hb_before = o.pairing_heard_.heartbeats;
  o.gap_scan_event_handler(advert(relay(aired[0]), LAMP_A));
  o.gap_scan_event_handler(advert(relay_body(aired[0]), LAMP_A));
  CHECK(o.pairing_heard_.other_mesh == other_before && o.pairing_heard_.heartbeats == hb_before &&
            o.pairing_heard_.own_copies == 2,
        "relay: our old-protocol frame relayed (both forms) is not a heartbeat of another mesh");
  // The whitened forms (a pre-whitening sender's, any channel's seed) are filtered by the layout check.
  for (uint32_t seed : {0x25u, 0x26u, 0x27u}) o.gap_scan_event_handler(advert(rewhiten(old, seed), LAMP_B));
  CHECK(o.pairing_heard_.other_mesh == other_before && o.pairing_heard_.heartbeats == hb_before &&
            o.pairing_heard_.whitened == 3 && count_log("Found lamp") == 0,
        "relay: whitened old-layout frames are not heartbeats either");
}

// The hardware case of 2026-12-21: verify_key to light 200 under key 2, a lamp relaying. The relays arrive as the
// capture showed them: plain a5 5a + header + payload, forward 1 and the query's own sequence number, all from the
// lamps' one shared made-up address. They are echoes (with light, key and kind known for a one-light query) and
// copies of our own frames to the decoder, never whitened frames.
static void test_hardware_relay_form() {
  static const uint8_t SHARED[6] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66};  // the lamps' shared made-up address
  FastconController c;
  reset(c, true);
  c.set_query_retries(0);
  c.sequence_ = 0;
  c.numbers_started_ = true;
  c.verify_key({200}, 2, 12);
  run(c, 300);
  CHECK(!aired.empty(), "hw: query aired");
  if (aired.empty()) return;
  const auto q = relay(aired[0]);
  CHECK(q.size() == 24 && q[0] == 0xa5 && q[1] == 0x5a, "hw: the relay form is a5 5a, 24 bytes");
  const uint8_t h0 = q[2] ^ DEFAULT_ENCRYPT_KEY[0];
  CHECK(((h0 >> 4) & 7) == 5 && (h0 & 0x80) && (q[3] ^ DEFAULT_ENCRYPT_KEY[1]) == 0, "hw: type 5, forward 1, seq 0");
  for (int k = 0; k < 14; k++) c.gap_scan_event_handler(advert(q, SHARED, static_cast<int8_t>(k % 3 ? -58 : -55)));
  CHECK(c.pairing_heard_.own_copies == 14 && c.pairing_heard_.whitened == 0 && count_log("Found lamp") == 0 &&
            count_log("REPLY") == 0,
        "hw: 14 relayed copies of ours, none decoded");
  CHECK(count_log("ECHO src=") == 1 && count_log("light=200 kvno=2 kind=0 fwd=1 seq=0 match=exact") == 1,
        "hw: one ECHO line with light, key and kind of the query");
  run(c, static_cast<int>(EchoRing::LIFETIME_MS) + 1500);  // 10 s after the last of the query's repeats
  CHECK(count_log("ECHO-SUM light=200 kvno=2 kind=0 fwd=1 seq=0 copies=14 sources=1 rssi=-58..-55") == 1,
        "hw: summary counts the copies from the shared address");
  CHECK(logs_clean(aired), "hw: no frame bytes or addresses in the log");
}

static void test_probe_forward_and_key() {
  FastconController c;
  reset(c, true);
  c.sequence_ = 30;
  c.echo_probe({16, 16, 200}, 2, true, 2);
  run(c, 600);
  std::vector<std::vector<uint8_t>> uniq;
  for (auto &a : aired) if (std::find(uniq.begin(), uniq.end(), a) == uniq.end()) uniq.push_back(a);
  CHECK(uniq.size() == 2, "probe: one frame per distinct light ID");
  if (uniq.size() != 2) return;
  // forward = true: byte for byte the frame verify_key / query_state build for one light under that key.
  CHECK(uniq[0] == query_frame(c, 16, K2, 30) && uniq[1] == query_frame(c, 200, K2, 31),
        "probe forward=1 under kvno 2: exactly the existing status query frames");
  for (auto &u : uniq) {
    const auto d = dewhiten(u);
    CHECK((d[4] ^ DEFAULT_ENCRYPT_KEY[2]) == K2[3], "probe: key check byte of kvno 2");
    std::vector<uint8_t> p(18);
    for (size_t i = 0; i < 18; i++) p[i] = d[6 + i] ^ K2[i & 3];
    CHECK(p[0] == 0 && p[1] == 0x40 && p[2] == 0 && p[3] == 0, "probe: status query, kind 0 (read-only)");
  }
  CHECK(c.query_outstanding_(200, 2) && c.query_outstanding_(16, 2), "probe: replies under kvno 2 are expected");
  CHECK(count_log("ECHO-PROBE light=16 kvno=2 fwd=1") == 1 && count_log("ECHO-PROBE light=200 kvno=2 fwd=1") == 1,
        "probe: one line per frame");
}

static void test_probe_refused() {
  FastconController c;
  reset(c, false);
  c.echo_probe({5}, 1, true, 3);
  CHECK(c.get_queue_size() == 0 && !c.pairing_ && count_log("echo_watch is off") == 1, "probe refused with echo_watch off");
  c.set_echo_watch(true);
  c.echo_probe({0}, 1, true, 3);
  c.echo_probe({256}, 1, true, 3);
  c.echo_probe({5}, 9, true, 3);
  c.echo_probe({}, 1, true, 3);
  c.echo_probe({1, 2, 3, 4, 5, 6, 7, 8, 9}, 1, true, 3);
  c.echo_probe({5}, 1, true, 0);
  c.echo_probe({5}, 1, true, 31);
  CHECK(c.get_queue_size() == 0 && !c.pairing_, "probe refused: bad IDs, unknown key, too many IDs, bad listen");
  CHECK(count_log("echo_probe refused") == 8, "probe refusals logged");
}

// With the option off nothing changes on air and nothing is kept or logged; on, it only listens.
static std::vector<std::vector<uint8_t>> scenario(FastconController &c, bool echo, bool feed) {
  reset(c, echo);
  c.sequence_ = 1;
  run(c, 50);
  c.queueCommand(5, c.lamp_frame(5, {0x80}));
  run(c, 300);
  c.verify_key({17}, 1, 4);
  run(c, 400);
  c.queueCommand(6, c.lamp_frame(6, {0x00}));
  run(c, 400);
  if (feed)
    for (auto &a : std::vector<std::vector<uint8_t>>(aired)) c.gap_scan_event_handler(advert(relay(a), LAMP_A));
  run(c, 12000);
  return aired;
}
static void test_off_unchanged() {
  FastconController off, on;
  const auto a_off = scenario(off, false, true);
  const auto t_off = aired_at;
  CHECK(!off.echo_ && count_log("ECHO") == 0, "off: nothing kept, nothing logged");
  const auto a_on = scenario(on, true, true);
  CHECK(a_on == a_off && aired_at == t_off, "on: the same frames at the same times (the watch only listens)");
  CHECK(count_log("ECHO src=") > 0 && count_log("ECHO-SUM") > 0, "on: echoes reported");
  CHECK(count_log("light=17 kvno=1") > 0 || count_log("kvno=1") > 0, "on: key number from the key check byte");
  CHECK(logs_clean(a_on), "on: logs carry no frame bytes or addresses");

  // On, but not listening: frames are not kept and nothing is matched.
  FastconController idle;
  reset(idle, true);
  idle.queueCommand(5, idle.lamp_frame(5, {0x80}));
  run(idle, 300);
  CHECK(!aired.empty() && idle.echo_->size() == 0, "on, not listening: frames not kept");
  idle.gap_scan_event_handler(advert(relay(aired[0]), LAMP_A));
  CHECK(count_log("ECHO") == 0, "on, not listening: no echo lines");
}

// The Bluetooth LE whitening stream of advertising channel 37 (register 1 + channel number, x^7 + x^4 + 1).
static void test_whitening_stream() {
  std::vector<uint8_t> z(16, 0);
  WhiteningContext ctx;
  whitening_init(37, ctx);
  whitening_encode(z, ctx);
  const std::vector<uint8_t> want{0x8d, 0xd2, 0x57, 0xa1, 0x3d, 0xa7, 0x66, 0xb0,
                                  0x75, 0x31, 0x11, 0x48, 0x96, 0x77, 0xf8, 0xe3};
  CHECK(z == want, "whitening: the stream of channel 37");
}

// The checksum's published check value, and one whole short frame (the bytes every earlier version sent).
static void test_short_frame() {
  const uint8_t digits[] = {'1', '2', '3', '4', '5', '6', '7', '8', '9'};
  CHECK(crc16_x25(digits, sizeof(digits)) == 0x906e, "CRC-16/X-25 check value");
  CHECK(reverse_bits(0x71) == 0x8e && reverse_bits(0x01) == 0x80, "bit order");
  const std::vector<uint8_t> want{0x6d, 0xb6, 0x43, 0x68, 0x93, 0x1d, 0x53, 0x32, 0xda, 0xb9, 0x9c, 0x0d,
                                  0x22, 0xcc, 0x33, 0xf5, 0x7b, 0xa8, 0xf8, 0x58, 0x66, 0xc0, 0x71, 0xd5};
  CHECK(prepare_payload({0xC1, 0xC2, 0xC3}, {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}) == want,
        "short frame: marker, address, body, CRC, whitened");
}

int main() {
  test_whitening_stream();
  test_short_frame();
  test_layout();
  test_ring();
  test_old_protocol();
  test_own_frames_capacity();
  test_own_frames_resend();
  test_probe_and_echo();
  test_probe_forward_and_key();
  test_probe_refused();
  test_off_unchanged();
  test_listen_gate();
  test_relayed_probe_not_a_lamp();
  test_hardware_relay_form();
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
