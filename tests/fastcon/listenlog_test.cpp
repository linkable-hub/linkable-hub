// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the diagnostic logs (built with FASTCON_LISTEN_LOG, as listen builds are): the decoded and the
// raw form of one frame never both reach the log (the log must not reveal key material).
#include <array>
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
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Key = std::array<uint8_t, 4>;

static std::vector<uint8_t> cur_adv;
static std::vector<std::vector<uint8_t>> aired;  // advert data after the company ID, as put on air
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur_adv.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { aired.push_back(cur_adv); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const Key K1 = {0x11, 0x22, 0x33, 0x44};

static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &data) {
  esp32_ble::BLEScanResult r{};
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  r.ble_adv[0] = static_cast<uint8_t>(3 + data.size());
  r.ble_adv[1] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
  r.ble_adv[2] = 0xf0;
  r.ble_adv[3] = 0xff;
  memcpy(r.ble_adv + 4, data.data(), data.size());
  r.adv_data_len = static_cast<uint8_t>(4 + data.size());
  return r;
}

static int log_count(const std::string &needle) {
  int n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}

// Old-protocol heartbeat (16 bytes) from light `addr` under `key`.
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

// New-protocol status reply from light `addr` under `key`, checksum filled, behind a5 5a.
static std::vector<uint8_t> reply(const Key &key, uint8_t addr) {
  std::vector<uint8_t> p = {addr, 0x00, 0x60, 0x7f, 0x01, 0x02, 0xff, 0x03, 0x04};
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, 0x01, key[3], 0x00};
  uint8_t t = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) t += b;
  hdr[3] = t;
  std::vector<uint8_t> f = {0xa5, 0x5a};
  for (int i = 0; i < 4; i++) f.push_back(hdr[i] ^ DEFAULT_ENCRYPT_KEY[i]);
  for (int i = 0; i < 18; i++) f.push_back(p[i] ^ key[i & 3]);
  return f;
}

static void test_listen_lines() {
  FastconController c;
  c.set_mesh_key(K1);
  g_now = 1000;
  c.listen(30);
  g_log().clear();

  // A heartbeat: logged raw (tools parse the line), never decrypted.
  auto hb = heartbeat(K1, 16);
  c.gap_scan_event_handler(advert(hb));
  CHECK(log_count("LISTEN 00:00:00:00:00:00 rssi=0 len=16 raw=") == 1, "heartbeat: raw LISTEN line");
  CHECK(log_count("hdr+mesh") == 0 && log_count("|") == 0, "no decrypted column");

  // A reply decoded and logged as REPLY: no raw line for that frame.
  g_log().clear();
  auto r = reply(K1, 16);
  c.gap_scan_event_handler(advert(r));
  CHECK(log_count("REPLY light=16") == 1, "reply decoded");
  CHECK(log_count("LISTEN") == 0, "no raw line for a frame that was decoded and logged");

  // A reply under a foreign key is not decoded: its raw line is logged.
  g_log().clear();
  auto foreign = reply({0x99, 0x88, 0x77, 0x66}, 16);
  c.gap_scan_event_handler(advert(foreign));
  CHECK(log_count("REPLY") == 0 && log_count("LISTEN") == 1, "undecoded frame: raw line only");

  // A whitened long frame (a pre-whitening sender's, e.g. the app or another bridge, any channel's seed): it
  // may be decoded and logged elsewhere, so there is never a raw line for it.
  for (uint32_t seed : {0x25u, 0x26u, 0x27u}) {
    std::vector<uint8_t> buf(15, 0);
    auto f = reply(K1, 16);
    buf.insert(buf.end(), f.begin(), f.end());
    WhiteningContext ctx;
    whitening_init(seed, ctx);
    whitening_encode(buf, ctx);
    g_log().clear();
    c.gap_scan_event_handler(advert(std::vector<uint8_t>(buf.begin() + 15, buf.end())));
    CHECK(log_count("LISTEN") == 0 && log_count("Found lamp") == 0, "whitened long frame: no raw line");
  }
  c.stop_pairing();
}

static void test_diag_lines() {
  FastconController c;
  c.set_mesh_key(K1);
  g_log().clear();
  c.query_state({16}, 0);
  c.batch_command({16, 17}, "80");
  c.temp_group_command({16, 17}, "80", 43169);
  CHECK(log_count("QUERY seq=") == 1 && log_count("BATCH seq=") == 1 && log_count("TEMPGROUP select seq=") == 1,
        "diagnostic payload lines kept");
  CHECK(log_count("frame=") == 0, "the encrypted frame is never logged next to its payload");
}

// A lamp's relay of our own status query, in the form relays really arrive in (plain a5 5a + header + payload, seen
// on hardware 2026-12-21), with the forward bit or the sequence rewritten too: the QUERY line logged it
// decoded, so there is no raw LISTEN line for it.
static void test_relayed_query_no_raw_line() {
  FastconController c;
  c.set_mesh_key(K1);
  c.set_query_retries(0);
  g_now = 50000;
  c.listen(30);
  aired.clear();
  c.query_state({16}, 0);
  for (int i = 0; i < 300 && aired.empty(); i++) { g_now++; c.loop(); }
  CHECK(!aired.empty(), "relayed query: aired");
  if (aired.empty()) return;
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), aired[0].begin(), aired[0].end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  const std::vector<uint8_t> plain(buf.begin() + 15, buf.end());
  CHECK(plain[0] == 0xa5 && plain[1] == 0x5a, "relayed query: plain form");
  auto rewritten = plain;
  rewritten[2] ^= 0x80;
  rewritten[3] ^= 0x01;
  rewritten[5] ^= 0x01;
  for (const auto &copy : {plain, rewritten}) {
    g_log().clear();
    c.gap_scan_event_handler(advert(copy));
    CHECK(log_count("LISTEN") == 0 && log_count("Found lamp") == 0 && log_count("REPLY") == 0,
          "relayed query (plain): no raw line, not decoded");
  }
  c.stop_pairing();
}

// Relay forms of our own frames that the decoders do not match (review L1): an old-protocol frame's plain body
// together with its CRC (18 bytes, plain[6..end]), or our payload at any other offset. The decoders skip none of
// them on purpose (only exact forms are ours there), but there is no raw LISTEN line for them.
static void test_other_relay_forms_no_raw_line() {
  FastconController c;
  c.set_mesh_key(K1);
  g_now = 70000;
  c.listen(30);
  aired.clear();
  c.queueCommand(5, c.lamp_frame(5, {0x80}));
  for (int i = 0; i < 300 && aired.empty(); i++) { g_now++; c.loop(); }
  CHECK(!aired.empty(), "other relay forms: lamp_frame aired");
  if (aired.empty()) return;
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), aired[0].begin(), aired[0].end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  const std::vector<uint8_t> plain(buf.begin() + 15, buf.end());
  CHECK(plain.size() == 24 && c.own_frames_.is_copy(plain.data(), plain.size(), g_now),
        "other relay forms: old-protocol plain frame, remembered as ours");
  const std::vector<uint8_t> body_crc(plain.begin() + 6, plain.end());  // the review's repro
  CHECK(body_crc.size() == 18, "other relay forms: body + CRC is 18 bytes");
  std::vector<uint8_t> prefixed = {0x01, 0x02, 0x03, 0x04, 0x05};  // payload at an odd offset behind unknown bytes
  prefixed.insert(prefixed.end(), plain.begin() + 10, plain.end() - 2);
  auto rewritten = body_crc;
  rewritten[0] ^= 0x80;  // forward bit and CRC rewritten too
  rewritten[17] ^= 0x5a;
  CHECK(prefixed.size() == 17, "other relay forms: long enough to be a FastCon advert");
  for (const auto &form : {body_crc, prefixed, rewritten}) {
    g_log().clear();
    c.gap_scan_event_handler(advert(form));
    CHECK(log_count("LISTEN") == 0, "other relay form of our frame: no raw line");
  }
  // Another sender's frame in the same advert shape still gets its raw line (the guard is ours only).
  g_log().clear();
  c.gap_scan_event_handler(advert(heartbeat(K1, 16)));
  CHECK(log_count("LISTEN 00:00:00:00:00:00 rssi=0 len=16 raw=") == 1, "other relay forms: foreign frame raw line");
  // Once the frame is forgotten (10 s after it last went on air) the same bytes are logged like any frame.
  g_now += OwnFrames::LIFETIME_MS + 1000;
  g_log().clear();
  c.gap_scan_event_handler(advert(body_crc));
  CHECK(log_count("LISTEN 00:00:00:00:00:00 rssi=0 len=18 raw=") == 1, "other relay forms: forgotten after 10 s");
  c.stop_pairing();
}

int main() {
  test_listen_lines();
  test_diag_lines();
  test_relayed_query_no_raw_line();
  test_other_relay_forms_no_raw_line();
  if (failures) {
    printf("%d FAILED\n", failures);
    return 1;
  }
  printf("ALL OK\n");
  return 0;
}
