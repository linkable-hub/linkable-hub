// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the light state encoding and of pairing, against the packet formats of the brMesh
// app.
#include <cassert>
#include <cstdio>
#include <string>
#include <vector>
#include "fastcon_color_helpers.h"
#include "fastcon_controller.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"
#include <cctype>

namespace esphome { uint32_t g_now = 0; }
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;

static std::vector<std::vector<uint8_t>> sent;
static std::vector<uint8_t> cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
static int scanning = 0;
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { scanning = 1; return 0; }
esp_err_t esp_ble_gap_stop_scanning() { scanning = 0; return 0; }

struct Ctl : FastconController { using FastconController::pairing_lamps_; using FastconController::pairing_heard_; };
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static std::string hex(const std::vector<uint8_t> &v) {
  std::string s; char b[3];
  for (auto x : v) { snprintf(b, sizeof b, "%02x", x); s += b; }
  return s;
}

// Undo prepare_payload(): whitening is a keystream XOR, the 3 header bytes and the address are
// bit-reversed. Returns the fastcon body (header + payload), still encrypted.
static std::vector<uint8_t> rf_to_body(const std::vector<uint8_t> &rf) {
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  return std::vector<uint8_t>(plain.begin() + 6, plain.end() - 2);  // skip 71 0f 55 + address, drop CRC
}

struct Decoded { uint8_t type, high, seq, safe, checksum_ok; std::vector<uint8_t> payload; };
static Decoded decode(const std::vector<uint8_t> &body, const std::array<uint8_t, 4> &key) {
  Decoded d{};
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  d.type = (h[0] >> 4) & 7; d.high = h[0] & 0x0f; d.seq = h[1]; d.safe = h[2];
  uint8_t sum = h[0] + h[1] + h[2];
  for (size_t i = 4; i < body.size(); i++) { d.payload.push_back(body[i] ^ key[(i - 4) & 3]); sum += d.payload.back(); }
  d.checksum_ok = sum == h[3];
  return d;
}

// An advertisement as a lamp sends it: flags + manufacturer data (company 0xfff0) + frame.
static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &frame) {
  esp32_ble::BLEScanResult r{};
  std::vector<uint8_t> adv = {0x02, 0x01, 0x06, static_cast<uint8_t>(frame.size() + 3), 0xff, 0xf0, 0xff};
  adv.insert(adv.end(), frame.begin(), frame.end());
  std::copy(adv.begin(), adv.end(), r.ble_adv);
  r.adv_data_len = adv.size();
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  return r;
}

// The status without its trailing "heard=..." packet counts.
static std::string lamps_of(const std::string &state) {
  const size_t at = state.find("heard=");
  return at == std::string::npos ? state : state.substr(0, at);
}

static void run(Ctl &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

static void test_encoding() {
  light::LightColorValues v;
  v.mode = light::ColorMode::RGB; v.brightness = 0.5f; v.red = 1; v.green = 0.5f; v.blue = 0;
  // Brightness only in byte 0 (63/127), the color unscaled: [bri][B][R][G][warm][cold].
  CHECK(hex(fastcon_light_data(v, true)) == "c000ff800000", "RGB at 50% keeps the color unscaled");

  v = {}; v.mode = light::ColorMode::COLD_WARM_WHITE; v.cold = 1; v.warm = 1;
  CHECK(hex(fastcon_light_data(v, true)) == "ff0000008080" || hex(fastcon_light_data(v, true)) == "ff000000807f",
        "mid color temperature splits 255 between warm and cold");
  auto mid = fastcon_light_data(v, true);
  CHECK(mid[4] + mid[5] == 255, "warm + cold == 255");
  v.cold = 0; v.warm = 1;
  CHECK(hex(fastcon_light_data(v, true)) == "ff000000ff00", "warm white");
  v.cold = 1; v.warm = 0;
  CHECK(hex(fastcon_light_data(v, true)) == "ff00000000ff", "cool white");

  v = {}; v.mode = light::ColorMode::WHITE; v.brightness = 1;
  CHECK(hex(fastcon_light_data(v, false)) == "ff0000007f7f", "RGBW white is what the app sends");

  v = {}; v.on = false;
  CHECK(hex(fastcon_light_data(v, true)) == "00", "off is a single 00");

  v = {}; v.mode = light::ColorMode::UNKNOWN; v.brightness = 0.001f;
  CHECK(hex(fastcon_light_data(v, true)) == "81000000ff00", "first on: warm white, brightness at least 1");
  CHECK(hex(fastcon_light_data(v, false)) == "81555555" "0000", "first on without white LEDs: the app's RGB white");
}

static void test_pairing() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_repeats(1);
  esphome::text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);

  c.start_pairing({0, 7, 9, 300}, 60);  // 0 and 300 are not valid light IDs
  esp_ble_gap_cb_param_t p{};
  c.gap_event_handler(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, &p);
  CHECK(scanning == 1, "scanning while pairing");
  CHECK(lamps_of(sensor.state) == "on|", "status published");

  // 1. The discovery request: type 0, 12 zero bytes, header byte 2 = 0xff, no forwarding.
  sent.clear();
  run(c, 100);
  CHECK(!sent.empty(), "discovery request sent");
  auto d = decode(rf_to_body(sent[0]), {DEFAULT_ENCRYPT_KEY[0], DEFAULT_ENCRYPT_KEY[1], DEFAULT_ENCRYPT_KEY[2], DEFAULT_ENCRYPT_KEY[3]});
  CHECK(d.type == 0 && d.safe == 0xff && d.checksum_ok && d.payload == std::vector<uint8_t>(12, 0), "discovery request format");
  CHECK((rf_to_body(sent[0])[0] ^ DEFAULT_ENCRYPT_KEY[0]) < 0x80, "discovery request is not forwarded");

  // 2. A lamp answers: header type 1, device ID, type 43050, its key.
  const std::array<uint8_t, 4> lamp_key = {0xa1, 0xb2, 0xc3, 0xd4};
  std::vector<uint8_t> frame = {0x10, 0x05, 0x00, 0x00, 0xde, 0xad, 0xbe, 0xef, 0x00, 0x01, 0x2a, 0xa8};
  frame.insert(frame.end(), lamp_key.begin(), lamp_key.end());
  for (int i = 0; i < 4; i++) frame[i] ^= DEFAULT_ENCRYPT_KEY[i];
  c.gap_scan_event_handler(advert(frame));
  c.gap_scan_event_handler(advert(frame));  // repeated answers change nothing
  run(c, 1);
  CHECK(sensor.state.rfind("on|7,deadbeef0001,43050,wait;", 0) == 0, ("lamp offered light 7: " + sensor.state).c_str());

  // 3. The reply: type 2 to light 7, [device ID][7][1][mesh key], encrypted with the lamp's key.
  sent.clear();
  run(c, 1100);
  bool found = false;
  for (auto &rf : sent) {
    auto r = decode(rf_to_body(rf), lamp_key);
    if (r.type != 2)
      continue;
    found = true;
    CHECK(r.checksum_ok, "reply checksum");
    CHECK(r.safe == lamp_key[3], "reply: key check byte");
    CHECK(hex(r.payload) == "deadbeef0001070111223344", ("reply payload " + hex(r.payload)).c_str());
  }
  CHECK(found, "pairing reply sent");

  // 4. Heartbeat from light 7 (type 3, payload type 4, encrypted with the mesh key) confirms it.
  std::vector<uint8_t> hb_payload = {0x04, 7, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0};
  std::vector<uint8_t> hb = {0x30, 0x09, 0x44, 0};
  uint8_t sum = hb[0] + hb[1] + hb[2];
  for (auto x : hb_payload) sum += x;
  hb[3] = sum;
  for (int i = 0; i < 4; i++) hb[i] ^= DEFAULT_ENCRYPT_KEY[i];
  const std::array<uint8_t, 4> mesh = {0x11, 0x22, 0x33, 0x44};
  for (size_t i = 0; i < hb_payload.size(); i++) hb.push_back(hb_payload[i] ^ mesh[i & 3]);
  c.gap_scan_event_handler(advert(hb));
  run(c, 10);
  CHECK(sensor.state.rfind("on|7,deadbeef0001,43050,ok;", 0) == 0, ("lamp confirmed: " + sensor.state).c_str());

  // A second lamp gets the next free ID; a third finds none left.
  frame[4] ^= 0xff;  // other device ID
  c.gap_scan_event_handler(advert(frame));
  frame[5] ^= 0xff;
  c.gap_scan_event_handler(advert(frame));
  run(c, 1);
  CHECK(sensor.state.find(",9,") == std::string::npos, "status lists IDs first");
  CHECK(sensor.state.find("9,21adbeef0001,43050,wait") != std::string::npos, ("second lamp gets 9: " + sensor.state).c_str());
  CHECK(sensor.state.find("0,2152beef0001,43050,nofree") != std::string::npos, ("third lamp: no ID: " + sensor.state).c_str());

  // A heartbeat from light 9 with a wrong checksum must not confirm the second lamp.
  std::vector<uint8_t> bad = {0x30, 0x0a, 0x44, 0x00};
  for (int i = 0; i < 4; i++) bad[i] ^= DEFAULT_ENCRYPT_KEY[i];
  std::vector<uint8_t> bad_payload = {0x04, 9, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0};
  for (size_t i = 0; i < bad_payload.size(); i++) bad.push_back(bad_payload[i] ^ mesh[i & 3]);
  c.gap_scan_event_handler(advert(bad));
  run(c, 1);
  CHECK(sensor.state.find("9,21adbeef0001,43050,wait") != std::string::npos, "bad heartbeat checksum ignored");

  // Pairing stops by itself after the given time.
  run(c, 61000);
  CHECK(!c.is_pairing() && scanning == 0, "pairing times out and stops scanning");
  CHECK(sensor.state.rfind("off|", 0) == 0, "status says off");
}

// Discovery answer of a lamp with device ID `did` (type 43050, any key).
static std::vector<uint8_t> discovery_answer(const std::array<uint8_t, 6> &did) {
  std::vector<uint8_t> frame = {0x10, 0x05, 0x00, 0x00};
  frame.insert(frame.end(), did.begin(), did.end());
  frame.insert(frame.end(), {0x2a, 0xa8, 0xa1, 0xb2, 0xc3, 0xd4});
  for (int i = 0; i < 4; i++) frame[i] ^= DEFAULT_ENCRYPT_KEY[i];
  return frame;
}

static void test_known_lamps_and_clear() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  esphome::text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);

  // An answer from a lamp the add-on already has: it keeps its ID.
  c.start_pairing({5, 6}, 60, "DEADBEEF0001, 0011223344ff,bad,0011223344ffee");
  c.gap_scan_event_handler(advert(discovery_answer({0xde, 0xad, 0xbe, 0xef, 0x00, 0x01})));
  c.gap_scan_event_handler(advert(discovery_answer({0x00, 0x11, 0x22, 0x33, 0x44, 0xff})));
  run(c, 1);
  CHECK(lamps_of(sensor.state) == "on|", ("known lamps are not offered an ID: " + sensor.state).c_str());
  c.gap_scan_event_handler(advert(discovery_answer({0x00, 0x11, 0x22, 0x33, 0x44, 0xfe})));
  run(c, 1);
  CHECK(lamps_of(sensor.state) == "on|5,0011223344fe,43050,wait;", ("an unknown lamp gets the first free ID: " + sensor.state).c_str());

  // The status ends with what the scan heard: 3 adverts, all FastCon, all discovery answers.
  run(c, 5100);
  CHECK(sensor.state.find(";heard=3/3/3/0/0/") != std::string::npos, ("packet counts: " + sensor.state).c_str());
  // A lamp that answers with the 24 byte frame is found too.
  auto longer = discovery_answer({0x00, 0x11, 0x22, 0x33, 0x44, 0xfd});
  longer.resize(24, 0);
  c.gap_scan_event_handler(advert(longer));
  run(c, 1);
  CHECK(sensor.state.find("6,0011223344fd,43050,wait;") != std::string::npos, ("24 byte answer: " + sensor.state).c_str());

  // Clearing stops pairing and empties the list.
  c.clear_pairing();
  CHECK(!c.is_pairing() && scanning == 0, "clear stops pairing");
  CHECK(sensor.state == "off|", ("cleared status: " + sensor.state).c_str());
  sent.clear();
  run(c, 3000);
  CHECK(sent.empty(), "nothing is sent after clearing");

  // A new session without a known list finds the previously skipped lamp.
  c.start_pairing({5, 6}, 60);
  c.gap_scan_event_handler(advert(discovery_answer({0xde, 0xad, 0xbe, 0xef, 0x00, 0x01})));
  run(c, 1);
  CHECK(lamps_of(sensor.state) == "on|5,deadbeef0001,43050,wait;", ("new session: " + sensor.state).c_str());
  c.clear_pairing();
}

// True when a log line holds 4 or more bytes of `frame` in a row (any hex spelling).
static bool log_has_bytes(const std::vector<uint8_t> &frame) {
  for (auto &l : g_log()) {
    std::string low = l;
    for (auto &ch : low) ch = static_cast<char>(tolower(ch));
    for (size_t i = 0; i + 4 <= frame.size(); i++)
      for (const char *sep : {"", " ", ":"}) {
        char h[32];
        snprintf(h, sizeof h, "%02x%s%02x%s%02x%s%02x", frame[i], sep, frame[i + 1], sep, frame[i + 2], sep, frame[i + 3]);
        if (low.find(h) != std::string::npos) return true;
      }
  }
  return false;
}
static size_t log_count(const char *needle) {
  size_t n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}

// A lamp relaying our own status query (a whitened a5 5a long frame) is not a discovery answer: no "Found lamp"
// line and none of its bytes in the log, while listening or pairing. Real answers still work (tests above), and
// a lamp that cannot be paired is logged with a hash of its ID only.
static void test_relayed_query_not_a_lamp() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  esphome::text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);
  sent.clear();
  g_log().clear();
  c.verify_key({17}, 1, 5);
  run(c, 200);
  CHECK(!sent.empty() && sent[0].size() == 24, "verify_key's query went on air");
  if (sent.empty()) return;
  const auto query = sent[0];
  CHECK(bridge_frame_layout(query.data(), query.size()) == BRIDGE_FRAME_LONG, "our query de-whitens to a5 5a");
  auto near_miss = query;
  near_miss[1] ^= 0x01;
  CHECK(bridge_frame_layout(near_miss.data(), near_miss.size()) == BRIDGE_FRAME_NONE, "both marker bytes must match");
  for (int k = 0; k < 3; k++) c.gap_scan_event_handler(advert(query));
  CHECK(log_count("Found lamp") == 0, "listen: a relayed query is not a found lamp");
  CHECK(!log_has_bytes(query), "listen: no bytes of the relayed query in the log");

  // A real discovery answer during a listen (no discovery request sent): counted, never recorded or logged.
  c.gap_scan_event_handler(advert(discovery_answer({0x00, 0x11, 0x22, 0x33, 0x44, 0xfd})));
  CHECK(log_count("Found lamp") == 0 && c.pairing_lamps_.empty(), "listen: discovery answers are not recorded");
  run(c, 6000);

  // Pairing: the same relayed query changes nothing and logs nothing.
  c.start_pairing({5}, 60, "");
  g_log().clear();
  for (int k = 0; k < 3; k++) c.gap_scan_event_handler(advert(query));
  run(c, 1);
  CHECK(log_count("Found lamp") == 0 && c.pairing_lamps_.empty(), "pairing: a relayed query is not a found lamp");
  CHECK(!log_has_bytes(query), "pairing: no bytes of the relayed query in the log");
  // A lamp that cannot be paired (extended protocol: high address bits > 2): its ID only as a hash.
  auto ext = discovery_answer({0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f});
  ext[0] = static_cast<uint8_t>((0x10 | 0x05) ^ DEFAULT_ENCRYPT_KEY[0]);
  c.gap_scan_event_handler(advert(ext));
  CHECK(log_count("Found lamp #") == 1 && log_count("not supported") == 1, "unsupported lamp logged by ID hash");
  CHECK(log_count("0a0b0c0d0e0f") == 0, "unsupported lamp: no raw device ID in normal builds");
  // A real lamp still pairs, with its ID logged (the user needs it for pair_device).
  c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x02})));
  CHECK(log_count("Found lamp 21adbeef0002, type 43050 -> pairing") == 1, "real lamp: found-lamp line kept");
}

// The same over-the-air frame whitened for another advertising channel (seed 0x25 -> `seed`, from offset 15), as a
// relay sending its copy on channel 38 or 39 would.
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
static bool text_has_bytes(const std::string &text, const std::vector<uint8_t> &frame) {
  g_log().push_back(text);
  const bool hit = log_has_bytes(frame);
  g_log().pop_back();
  return hit;
}

// Copies whitened for channels 38/39 are caught like channel-37 ones, while pairing and in pair_device; unsupported
// answers show up only as a hash, in the log and in the published status; the relayed count is published.
static void test_relayed_other_channels() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  esphome::text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);
  sent.clear();
  g_log().clear();
  c.verify_key({17}, 1, 2);
  run(c, 200);
  CHECK(!sent.empty(), "query aired");
  if (sent.empty()) return;
  const auto query = sent[0];
  run(c, 6000);
  std::vector<std::vector<uint8_t>> copies;
  for (uint32_t seed : {0x26u, 0x27u}) {
    auto w = rewhiten(query, seed);
    CHECK(w != query && bridge_frame_layout(w.data(), w.size()) == BRIDGE_FRAME_LONG, "a copy for channel 38/39 is recognised");
    copies.push_back(w);
    auto fwd = w;
    fwd[2] ^= 0x80;  // a relay that flipped the forward bit (header byte 0): still a5 5a once de-whitened
    copies.push_back(fwd);
  }
  CHECK(rewhiten(query, 0x25) == query, "helper: seed 0x25 is the frame as sent");

  c.start_pairing({5}, 60, "");
  g_log().clear();
  for (auto &w : copies) c.gap_scan_event_handler(advert(w));
  run(c, 5001);
  CHECK(log_count("Found lamp") == 0 && c.pairing_lamps_.empty(), "pairing: 38/39 copies are not found lamps");
  for (auto &w : copies) {
    CHECK(!log_has_bytes(w), "pairing: no bytes of a 38/39 copy in the log");
    CHECK(!text_has_bytes(sensor.state, w), "pairing: no bytes of a 38/39 copy in the published status");
  }
  CHECK(c.pairing_heard_.whitened == copies.size(), "pairing: copies counted as whitened frames");
  CHECK(sensor.state.find("/" + std::to_string(copies.size()) + "/0/0/0;") != std::string::npos,
        ("published heard= carries the relayed count: " + sensor.state).c_str());
  CHECK(log_count("whitened frames") >= 1 &&
            log_count((std::to_string(copies.size()) + " whitened frames").c_str()) == 1,
        "stats line carries the relayed count");
  // An unsupported answer: hash only, in the log and in the published status.
  auto ext = discovery_answer({0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f});
  ext[0] = static_cast<uint8_t>((0x10 | 0x05) ^ DEFAULT_ENCRYPT_KEY[0]);
  c.gap_scan_event_handler(advert(ext));
  run(c, 1);
  CHECK(sensor.state.find("0a0b0c0d0e0f") == std::string::npos && sensor.state.find(",#") != std::string::npos &&
            sensor.state.find(",unsup;") != std::string::npos,
        ("published status: unsupported lamp by hash only: " + sensor.state).c_str());
  c.clear_pairing();

  // pair_device: the same copies, and an unsupported lamp that is not the one asked for.
  g_log().clear();
  c.pair_device(7, 60, "deadbeef0001", false);
  for (auto &w : copies) c.gap_scan_event_handler(advert(w));
  c.gap_scan_event_handler(advert(ext));
  run(c, 1);
  CHECK(log_count("Found lamp #") == 1 && log_count("ignored") == 1, "pair_device: unsupported other lamp by hash");
  CHECK(log_count("0a0b0c0d0e0f") == 0 && sensor.state.find("0a0b0c0d0e0f") == std::string::npos,
        "pair_device: no raw ID of an unsupported lamp");
  for (auto &w : copies) {
    CHECK(!log_has_bytes(w), "pair_device: no bytes of a 38/39 copy in the log");
    CHECK(!text_has_bytes(sensor.state, w), "pair_device: no bytes of a 38/39 copy in the published status");
  }
  // A supported lamp that is not the one asked for keeps its ID (the user may pick it next).
  c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x02})));
  CHECK(log_count("Found lamp 21adbeef0002, type 43050 -> ignored") == 1, "pair_device: supported other lamp by ID");
  c.clear_pairing();
}

// pair_device with the ID 000000000000: a search. It lists the lamps that answer, and offers none of them anything.
static void test_search_lists_and_pairs_nobody() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  esphome::text_sensor::TextSensor sensor;
  c.set_pairing_sensor(&sensor);
  c.pair_device(7, 60, "000000000000", false);
  sent.clear();
  auto ext = discovery_answer({0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f});
  ext[0] = static_cast<uint8_t>((0x10 | 0x05) ^ DEFAULT_ENCRYPT_KEY[0]);
  for (int i = 0; i < 2; i++) {
    c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x01})));
    run(c, 10);
    c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x02})));
    c.gap_scan_event_handler(advert(discovery_answer({0, 0, 0, 0, 0, 0})));
    c.gap_scan_event_handler(advert(ext));
    run(c, 10);
  }
  CHECK(lamps_of(sensor.state) == "on|0,21adbeef0002,43050,seen;0,21adbeef0001,43050,seen;", sensor.state.c_str());
  CHECK(c.pairing_lamps_.empty(), "search: no lamp is offered an ID, not even one with the ID 0");
  run(c, 3000);
  for (auto &rf : sent) {
    auto d = decode(rf_to_body(rf), {DEFAULT_ENCRYPT_KEY[0], DEFAULT_ENCRYPT_KEY[1], DEFAULT_ENCRYPT_KEY[2], DEFAULT_ENCRYPT_KEY[3]});
    CHECK(d.type == 0, "search: only discovery requests go out");
  }
  CHECK(!sent.empty(), "search: discovery requests go out");
  // Many lamps: the list stays within the limit, and one that answers again comes first.
  for (uint8_t i = 10; i < 40; i++) {
    c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, i})));
    run(c, 2);
  }
  CHECK(sensor.state.size() <= 250 && sensor.state.find("heard=") != std::string::npos, "search: within the limit");
  c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x01})));
  run(c, 5001);
  CHECK(sensor.state.rfind("on|0,21adbeef0001,", 0) == 0, ("search: latest answer first: " + sensor.state).c_str());
  c.stop_pairing();
  CHECK(sensor.state.rfind("off|0,21adbeef0001,", 0) == 0, "search: the list stays after the end");
  // Then one of them, by its ID: it comes before the others.
  c.pair_device(7, 60, "21adbeef0001", false);
  CHECK(lamps_of(sensor.state) == "on|", "a new session starts with an empty list");
  c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x02})));
  c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x01})));
  run(c, 2);
  CHECK(lamps_of(sensor.state) == "on|7,21adbeef0001,43050,wait;0,21adbeef0002,43050,seen;", sensor.state.c_str());
  c.clear_pairing();
  CHECK(sensor.state == "off|", "clear: nothing listed");
}

// The sensor says "on" for pairing and a search only. A listen somebody asked for tells its counts under "off"; one that nobody
// asked for (readback, a linked bridge, the delivery manager) leaves it alone.
static void test_listen_is_not_pairing() {
  Ctl c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_repeats(1);
  c.set_query_retries(0);
  esphome::text_sensor::TextSensor sensor;
  std::vector<std::string> said;
  sensor.on_state = [&](const std::string &s) { said.push_back(s); };
  c.set_pairing_sensor(&sensor);
  auto hear = [&](int n) {
    for (int i = 0; i < n; i++) c.gap_scan_event_handler(advert(discovery_answer({0x21, 0xad, 0xbe, 0xef, 0x00, 0x01})));
  };
  auto only_off = [&]() {
    for (auto &s : said) if (s.rfind("off|", 0) != 0) return false;
    return true;
  };
  // The listen action: counts from 0, every 5 s and at the end.
  c.listen(12);
  CHECK(said.size() == 1 && said[0].rfind("off|heard=0/", 0) == 0, "listen: starts with its counts at 0");
  hear(3);
  run(c, 12100);
  CHECK(!c.is_pairing() && said.size() == 4 && only_off() && said[1].rfind("off|heard=3/3/3/", 0) == 0, ("listen: " + sensor.state).c_str());
  // A question with query_listen, and verify_key: the counts before and after it.
  said.clear();
  c.set_query_listen(4);
  c.query_state({7}, 0);
  run(c, 10);
  hear(2);
  run(c, 4500);
  CHECK(!c.is_pairing() && said.size() == 2 && only_off() && said[0].rfind("off|heard=3/", 0) == 0 && said[1].rfind("off|heard=5/", 0) == 0, ("query_listen: " + sensor.state).c_str());
  c.verify_key({7}, 1, 3);
  run(c, 3500);
  CHECK(!c.is_pairing() && said.size() == 4 && only_off(), "verify_key: the same");
  // Nobody asked: nothing, also with a list of lamps from the last pairing.
  c.pair_device(7, 60, "21adbeef0001", false);
  CHECK(sensor.state == "on|heard=0/0/0/0/0/0/0/0/0/0;", ("pairing starts at 0: " + sensor.state).c_str());
  hear(1);
  run(c, 10);
  c.stop_pairing();
  const std::string before = sensor.state;
  CHECK(before.rfind("off|7,21adbeef0001,43050,wait;", 0) == 0, before.c_str());
  said.clear();
  CHECK(c.query_and_listen({7}, 15), "asked");
  hear(4);
  run(c, 15100);
  CHECK(!c.is_pairing() && said.empty(), ("a linked bridge asks: " + sensor.state).c_str());
  c.query_and_listen({7}, 15);
  run(c, 6000);
  c.stop_pairing();
  CHECK(said.empty(), "and it is stopped");
  // Somebody asks meanwhile: that one counts, whichever came first.
  c.query_and_listen({7}, 15);
  c.query_state({7}, 0);
  run(c, 10);
  CHECK(said.size() == 1 && only_off(), "asked during it: the counts so far");
  run(c, 15100);
  CHECK(!c.is_pairing() && said.size() >= 3 && only_off(), "asked during it");
  said.clear();
  c.listen(10);
  c.query_and_listen({7}, 15);
  run(c, 15100);
  CHECK(!c.is_pairing() && said.size() == 4 && only_off(), "it asks during a listen");
  said.clear();
  c.query_and_listen({7}, 15);
  c.listen(12);
  CHECK(said.size() == 1 && said[0].rfind("off|heard=0/", 0) == 0, "a listen during it");
  hear(2);
  run(c, 12100);
  CHECK(!c.is_pairing() && said.size() == 4 && only_off() && said[3].rfind("off|heard=2/", 0) == 0, "a listen during it: counts to its end");
  // Pairing takes over a listen, and is not taken over.
  said.clear();
  c.query_and_listen({7}, 15);
  hear(5);
  c.pair_device(7, 60, "21adbeef0001", false);
  CHECK(c.is_pairing_lamps() && said.size() == 1 && sensor.state == "on|heard=0/0/0/0/0/0/0/0/0/0;", "pairing during a listen");
  CHECK(!c.query_and_listen({7}, 15), "refused while pairing");
  run(c, 5100);
  CHECK(said.size() == 2 && sensor.state.rfind("on|", 0) == 0, "pairing goes on");
}

int main() {
  test_listen_is_not_pairing();
  test_encoding();
  test_pairing();
  test_known_lamps_and_clear();
  test_relayed_query_not_a_lamp();
  test_relayed_other_channels();
  test_search_lists_and_pairs_nobody();
  printf(failures ? "%d FAILURE(S)\n" : "ALL OK\n", failures);
  return failures ? 1 : 0;
}
