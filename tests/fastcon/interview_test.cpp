// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test of the lamp "interview" data: the pure heartbeat decoder (fastcon_heartbeat.h), the controller keeping
// the last heartbeat per light (fastcon_heartbeat.cpp, heard while pairing/listening and by the pairing watch),
// lamp_info() and the on_lamp_info trigger; and byte 2 of the status query (query_state_delay, verify_key_delay).
#include <array>
#include <cstdio>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "fastcon_heartbeat.h"
#include "protocol.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Key = std::array<uint8_t, 4>;

static int adverts_sent = 0;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *, uint32_t) { return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { adverts_sent++; return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

static const Key K1 = {0x11, 0x22, 0x33, 0x44};
static const Key K2 = {0x55, 0x66, 0x77, 0x88};
static const Key K3 = {0x01, 0x02, 0x03, 0x04};

static std::string hex(const std::vector<uint8_t> &v) {
  std::string s; char b[3];
  for (auto x : v) { snprintf(b, sizeof b, "%02x", x); s += b; }
  return s;
}
static int log_count(const std::string &needle) {
  int n = 0;
  for (auto &l : g_log()) n += l.find(needle) != std::string::npos;
  return n;
}
static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }

// ---------------------------------------------------------------------------------------------------------------
// Pure decoder

// A heartbeat payload: p0 (low nibble 4), light low byte, group, family, factory, build, ability1 LE, ability2 LE.
static std::vector<uint8_t> hb_payload(uint8_t light, uint8_t group, uint8_t family, uint8_t factory, uint8_t build,
                                       uint32_t ability1, uint16_t ability2, uint8_t p0 = 0x74) {
  return {p0, light, group, family, factory, build,
          static_cast<uint8_t>(ability1), static_cast<uint8_t>(ability1 >> 8), static_cast<uint8_t>(ability1 >> 16),
          static_cast<uint8_t>(ability1 >> 24), static_cast<uint8_t>(ability2), static_cast<uint8_t>(ability2 >> 8)};
}
static FastconHeartbeat dec(const std::vector<uint8_t> &p, uint8_t high = 0) {
  return fastcon_decode_heartbeat(p.data(), p.size(), high);
}
static FastconHeartbeat with_abilities(uint32_t a1, uint16_t a2) { return dec(hb_payload(1, 0, 4, 4, 56, a1, a2)); }

static void test_decode() {
  // Golden vector: the version string the vendor app shows for a family-4 RGBW lamp (research notes).
  const std::vector<uint8_t> golden = {0x74, 0x10, 0x00, 0x04, 0x04, 0x38, 0x0a, 0x0f, 0x00, 0x00, 0x00, 0x00};
  auto h = dec(golden);
  CHECK(h.valid, "golden heartbeat decodes");
  CHECK(h.light == 16 && h.group == 0, "light ID and group");
  CHECK(h.family == 4 && h.factory == 4 && h.build == 56, "family, factory, build");
  CHECK(h.ability1 == 3850 && h.ability2 == 0, "ability1 3850 (0x0f0a little-endian), ability2 0");
  CHECK(fastcon_heartbeat_version(h) == "4.4.0.3850.56", ("version string: " + fastcon_heartbeat_version(h)).c_str());
  CHECK(fastcon_heartbeat_caps(h) == "timer,room_scene,color_jump,room_scene_except,temp_group,status_upload",
        ("golden caps: " + fastcon_heartbeat_caps(h)).c_str());
  CHECK(fastcon_min_brightness(h) == 2 && fastcon_scene_limit(h) == 10, "golden: minimum brightness 2, scene limit 10");
  CHECK(!fastcon_has_cap(h, 3, 6) && !fastcon_has_cap(h, 3, 1), "golden: no power_cut, no white_mode bit");

  // Wire byte order (little-endian, unverified on hardware) and field placement.
  h = dec({0x04, 0x05, 0x09, 0x06, 0x07, 0x41, 0x01, 0x02, 0x03, 0x04, 0x34, 0x12}, 0x2);
  CHECK(h.valid && h.light == 0x205, "light ID high bits from the header nibble");
  CHECK(h.group == 9 && h.family == 6 && h.factory == 7 && h.build == 0x41, "group/family/factory/build bytes");
  CHECK(h.ability1 == 0x04030201u, "ability1 little-endian");
  CHECK(h.ability2 == 0x1234, "ability2 little-endian");
  CHECK(fastcon_heartbeat_version(h) == "6.7.4660.67305985.65", ("version order: " + fastcon_heartbeat_version(h)).c_str());
  CHECK(fastcon_heartbeat_version(dec(hb_payload(1, 0, 255, 255, 255, 0xffffffffu, 0xffff))) ==
            "255.255.65535.4294967295.255", "largest values print unsigned");

  // Not a heartbeat.
  CHECK(!dec(hb_payload(1, 0, 4, 4, 56, 0, 0, 0x73)).valid, "payload command other than 4 is not decoded");
  CHECK(!fastcon_decode_heartbeat(golden.data(), 11, 0).valid, "short payload is not decoded");
  CHECK(!fastcon_decode_heartbeat(nullptr, 12, 0).valid, "no payload");

  // Capability bytes: 0..3 from ability1, 4..5 from ability2, each byte = bits 8i..8i+7.
  h = with_abilities(0x44332211u, 0xab12);
  CHECK(fastcon_cap_byte(h, 0) == 0x11 && fastcon_cap_byte(h, 1) == 0x22 && fastcon_cap_byte(h, 2) == 0x33 &&
            fastcon_cap_byte(h, 3) == 0x44, "capability bytes 0..3 from ability1");
  CHECK(fastcon_cap_byte(h, 4) == 0x12 && fastcon_cap_byte(h, 5) == 0xab, "capability bytes 4..5 from ability2");
  CHECK(fastcon_cap_byte(h, 6) == 0 && fastcon_cap_byte(h, -1) == 0, "out-of-range capability byte is 0");

  CHECK(fastcon_heartbeat_caps(with_abilities(0, 0)) == "none", "no bits: none");
  // One named bit per byte at a time.
  CHECK(fastcon_heartbeat_caps(with_abilities(0x40000000u, 0)) == "power_cut", "byte 3 bit 6 = power_cut");
  CHECK(fastcon_heartbeat_caps(with_abilities(0x02000000u, 0)) == "white_mode", "byte 3 bit 1 = white_mode");
  CHECK(fastcon_heartbeat_caps(with_abilities(0x10000000u, 0)) == "slow_rise", "byte 3 bit 4 = slow_rise");
  CHECK(fastcon_heartbeat_caps(with_abilities(0x00010000u, 0)) == "backlight", "byte 2 bit 0 = backlight");
  CHECK(fastcon_heartbeat_caps(with_abilities(0, 0x0041)) == "config_lock,color_timer",
        ("byte 4 from ability2: " + fastcon_heartbeat_caps(with_abilities(0, 0x0041))).c_str());
  CHECK(fastcon_heartbeat_caps(with_abilities(0x00000001u, 0)) == "controller", "byte 0 bit 0 = controller");
  // Unknown bits as hex.
  CHECK(fastcon_heartbeat_caps(with_abilities(0x00000004u, 0)) == "b0=0x04", "unnamed byte 0 bit 2 as hex");
  CHECK(fastcon_heartbeat_caps(with_abilities(0, 0x8008)) == "b4=0x08,b5=0x80", "unnamed byte 4/5 bits as hex");
  // Every bit set: every name, the two fields at their maximum, the unnamed bits as hex.
  const std::string all = fastcon_heartbeat_caps(with_abilities(0xffffffffu, 0xffff));
  CHECK(all == "controller,timer,room_scene,color_switch,scene_control,color_jump,room_scene_except,temp_group,"
               "status_upload,gateway,cw_switch,backlight,sync_bind,super_panel,alexa,white_mode,dazzle,group_scene,"
               "slow_rise,radar_uart,power_cut,atom_switch,config_lock,fan_light,mic_open,group_main,color_timer,"
               "min_brightness=20,scene_limit=64,b0=0x04,b2=0xf8,b4=0xa8,b5=0xff",
        ("all bits: " + all).c_str());

  // Two-bit fields, minimum brightness and scene limit.
  CHECK(fastcon_min_brightness(with_abilities(0x40, 0)) == 7, "min brightness: bit 6 only = 7");
  CHECK(fastcon_min_brightness(with_abilities(0x80, 0)) == 13, "min brightness: bit 7 only = 13");
  CHECK(fastcon_min_brightness(with_abilities(0xc0, 0)) == 20, "min brightness: bits 6+7 = 20");
  CHECK(fastcon_heartbeat_caps(with_abilities(0x40, 0)) == "min_brightness=7", "min_brightness token");
  CHECK(fastcon_scene_limit(with_abilities(0x4000, 0)) == 16, "scene limit: bit 6 = 16");
  CHECK(fastcon_scene_limit(with_abilities(0x8000, 0)) == 32, "scene limit: bit 7 = 32");
  CHECK(fastcon_scene_limit(with_abilities(0xc000, 0)) == 64, "scene limit: both = 64");
  CHECK(fastcon_heartbeat_caps(with_abilities(0x8000, 0)) == "scene_limit=32", "scene_limit token");
}

// ---------------------------------------------------------------------------------------------------------------
// Controller: heartbeats heard while scanning

// Old-protocol type-3 frame under `key`: type 3, high nibble, sequence, key check byte, checksum,
// payload. 16 bytes. The key check byte of real lamp heartbeats is not the one of commands; `b2` sets it.
static std::vector<uint8_t> hb_frame(const Key &key, const std::vector<uint8_t> &payload, uint8_t high = 0,
                                     uint8_t seq = 9, int b2 = -1) {
  std::vector<uint8_t> f = {static_cast<uint8_t>(0x30 | (high & 0x0f)), seq,
                            static_cast<uint8_t>(b2 < 0 ? key[3] ^ 0x5a : b2), 0};
  uint8_t sum = f[0] + f[1] + f[2];
  for (auto x : payload) sum += x;
  f[3] = sum;
  for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
  for (size_t i = 0; i < payload.size(); i++) f.push_back(payload[i] ^ key[i & 3]);
  return f;
}
static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &frame) {
  esp32_ble::BLEScanResult r{};
  std::vector<uint8_t> adv = {0x02, 0x01, 0x06, static_cast<uint8_t>(frame.size() + 3), 0xff, 0xf0, 0xff};
  adv.insert(adv.end(), frame.begin(), frame.end());
  std::copy(adv.begin(), adv.end(), r.ble_adv);
  r.adv_data_len = adv.size();
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  return r;
}
static const std::vector<uint8_t> GOLDEN = {0x74, 16, 0, 4, 4, 56, 0x0a, 0x0f, 0, 0, 0, 0};

struct Info { int light, type, group; std::string version, caps; };
static std::vector<Info> infos;
static void watch_infos(FastconController &c) {
  c.add_on_lamp_info_callback([](uint16_t l, uint16_t t, const std::string &v, const std::string &cp, uint8_t g) {
    infos.push_back({l, t, g, v, cp});
  });
}

static void test_capture_while_listening() {
  FastconController c;
  g_log().clear(); infos.clear(); g_now = 1000;
  c.set_mesh_key(K1);
  c.set_lamps("16\t0\t43169\tDesk\n17\t0\t0\tHall");
  watch_infos(c);
  c.listen(60);
  CHECK(c.is_pairing(), "listen scans");

  c.gap_scan_event_handler(advert(hb_frame(K1, GOLDEN)));
  CHECK(log_count("HEARTBEAT light=16 type=43169 version=4.4.0.3850.56 group=0 "
                  "caps=timer,room_scene,color_jump,room_scene_except,temp_group,status_upload") == 1,
        "one HEARTBEAT line with type from the lamp list");
  CHECK(infos.size() == 1 && infos[0].light == 16 && infos[0].type == 43169 && infos[0].version == "4.4.0.3850.56" &&
            infos[0].caps.rfind("timer,room_scene", 0) == 0 && infos[0].group == 0,
        "lamp info callback with the decoded fields");
  const auto *rec = c.get_lamp_heartbeat(16);
  CHECK(rec != nullptr && rec->type == 43169 && rec->hb.ability1 == 3850 && rec->seen_at == 1000,
        "stored heartbeat for light 16");
  CHECK(c.pairing_heard_.heartbeats == 1, "heartbeat counted as before");

  // Lamps repeat heartbeats: no new line or event, but the time it was last heard moves on.
  g_now = 2000;
  c.gap_scan_event_handler(advert(hb_frame(K1, GOLDEN, 0, 10)));
  CHECK(log_count("HEARTBEAT light=16") == 1 && infos.size() == 1, "repeated heartbeat: no second line or event");
  CHECK(c.get_lamp_heartbeat(16) && c.get_lamp_heartbeat(16)->seen_at == 2000, "repeat updates the last-heard time");

  // A changed heartbeat (new build, new group) is logged and sent again.
  auto changed = GOLDEN; changed[5] = 57; changed[2] = 3;
  c.gap_scan_event_handler(advert(hb_frame(K1, changed)));
  CHECK(log_count("HEARTBEAT light=16 type=43169 version=4.4.0.3850.57 group=3") == 1 && infos.size() == 2,
        "changed heartbeat: new line and event");

  // Only the group changes: reported again.
  auto regroup = changed; regroup[2] = 4;
  c.gap_scan_event_handler(advert(hb_frame(K1, regroup)));
  CHECK(log_count("HEARTBEAT light=16 type=43169 version=4.4.0.3850.57 group=4") == 1 && infos.size() == 3,
        "group-only change: new line and event");

  // Light ID 0 (no high bits, low byte 0) is not a lamp: not stored, not reported.
  const size_t stored0 = c.lamp_heartbeats_.size(), infos0 = infos.size();
  auto zero = GOLDEN; zero[1] = 0;
  c.gap_scan_event_handler(advert(hb_frame(K1, zero)));
  CHECK(c.lamp_heartbeats_.size() == stored0 && infos.size() == infos0 && log_count("HEARTBEAT light=0 ") == 0,
        "light ID 0 rejected");

  // A light not in the lamp list (or listed with type 0): type 0.
  auto other = GOLDEN; other[1] = 17;
  c.gap_scan_event_handler(advert(hb_frame(K1, other)));
  CHECK(c.get_lamp_heartbeat(17) != nullptr && c.get_lamp_heartbeat(17)->type == 0, "lamp list type 0: unknown");
  CHECK(log_count("HEARTBEAT light=17 type=0 ") == 1, "unknown type logged as 0");
  // Its type becomes known (lamp list updated): the same heartbeat is reported again, with the type.
  c.set_lamps("16\t0\t43169\tDesk\n17\t0\t43050\tHall");
  const size_t before = infos.size();
  c.gap_scan_event_handler(advert(hb_frame(K1, other, 0, 11)));
  CHECK(log_count("HEARTBEAT light=17 type=43050 ") == 1 && infos.size() == before + 1, "type learned: reported again");
  // The lamp list drops the type again: the stored type stays and nothing new is reported.
  c.set_lamps("16\t0\t43169\tDesk");
  c.gap_scan_event_handler(advert(hb_frame(K1, other, 0, 12)));
  CHECK(c.get_lamp_heartbeat(17) && c.get_lamp_heartbeat(17)->type == 43050 && infos.size() == before + 1, "type kept, no new report");

  // A heartbeat of another mesh is not stored.
  auto foreign = GOLDEN; foreign[1] = 18;
  c.gap_scan_event_handler(advert(hb_frame(K2, foreign)));
  CHECK(c.get_lamp_heartbeat(18) == nullptr && c.pairing_heard_.other_mesh == 1, "other mesh key: not stored");

  // High nibble: light ID above 255.
  auto high = GOLDEN; high[1] = 0x05;
  c.gap_scan_event_handler(advert(hb_frame(K1, high, 0x2)));
  CHECK(c.get_lamp_heartbeat(0x205) != nullptr && c.get_lamp_heartbeat(5) == nullptr, "light 517 from the header");

  // lamp_info re-fires the stored heartbeat and says when there is none.
  infos.clear();
  c.lamp_info({16, 99});
  CHECK(infos.size() == 1 && infos[0].light == 16 && infos[0].version == "4.4.0.3850.57" && infos[0].group == 4,
        "lamp_info fires the stored heartbeat");
  CHECK(log_count("LAMP_INFO light=16 type=43169 version=4.4.0.3850.57 group=4") == 1, "lamp_info logs it");
  CHECK(log_count("LAMP_INFO light=99: no heartbeat heard since boot") == 1, "lamp_info: none for 99");
  c.lamp_info({});
  CHECK(infos.size() == 1, "lamp_info without IDs fires nothing");
  c.lamp_info({0x205});
  CHECK(infos.size() == 2 && infos[1].light == 0x205 && log_count("LAMP_INFO light=517 ") == 1,
        "lamp_info for a light ID above 255");
  infos.resize(1);

  // The trigger the YAML on_lamp_info uses.
  LampInfoTrigger trig(&c);
  int tl = -1, tt = -1, tg = -1; std::string tv, tc;
  trig.on_trigger = [&](int32_t l, int32_t t, std::string v, std::string cp, int32_t g) { tl = l; tt = t; tv = v; tc = cp; tg = g; };
  c.lamp_info({16});
  CHECK(tl == 16 && tt == 43169 && tv == "4.4.0.3850.57" && tc.rfind("timer,", 0) == 0 && tg == 4,
        "on_lamp_info trigger gets light, type, version, caps, group");
  CHECK(adverts_sent == 0, "heartbeat capture sends nothing");
}

// A lamp on an older key of the ring still reports; a lamp being paired gets the type it announced.
static void test_older_key_and_pairing_type() {
  FastconController c;
  g_log().clear(); infos.clear(); g_now = 5000;
  c.set_mesh_key(K1);
  c.set_key(3, "01020304", true);  // active key 3; light 16 (unnumbered) stays on base key 1
  c.pair_device(7, 60, "deadbeef0001", false);
  // Discovery answer, device type 43050 (0xa82a).
  std::vector<uint8_t> ans = {0x10, 0x05, 0x00, 0x00, 0xde, 0xad, 0xbe, 0xef, 0x00, 0x01, 0x2a, 0xa8,
                              0xa1, 0xb2, 0xc3, 0xd4};
  for (int i = 0; i < 4; i++) ans[i] ^= DEFAULT_ENCRYPT_KEY[i];
  c.gap_scan_event_handler(advert(ans));
  auto seven = GOLDEN; seven[1] = 7;
  c.gap_scan_event_handler(advert(hb_frame(K3, seven)));
  CHECK(c.get_lamp_heartbeat(7) != nullptr && c.get_lamp_heartbeat(7)->type == 43050,
        "a lamp paired in this session gets its announced type");
  CHECK(log_count("paired as light 7") == 1, "pairing confirmation unchanged");
  c.gap_scan_event_handler(advert(hb_frame(K1, GOLDEN)));
  CHECK(c.get_lamp_heartbeat(16) != nullptr, "heartbeat under an older ring key is stored");
  c.stop_pairing();
  // The type stays known after the session.
  c.clear_pairing();
  c.listen(10);
  auto seven2 = seven; seven2[5] = 60;
  c.gap_scan_event_handler(advert(hb_frame(K3, seven2)));
  CHECK(c.get_lamp_heartbeat(7) && c.get_lamp_heartbeat(7)->type == 43050 && c.get_lamp_heartbeat(7)->hb.build == 60,
        "a type learned earlier is kept");
}

// The pairing watch decodes heartbeats too (not pairing, light scan), without counting them as pairing traffic.
static void test_watch() {
  FastconController c;
  g_log().clear(); infos.clear(); g_now = 9000;
  c.set_mesh_key(K1);
  c.set_pairing_watch(true);
  watch_infos(c);
  run(c, 5);
  CHECK(!c.is_pairing(), "watch: not pairing");
  c.gap_scan_event_handler(advert(hb_frame(K1, GOLDEN)));
  CHECK(c.get_lamp_heartbeat(16) != nullptr && infos.size() == 1, "watch: heartbeat stored and reported");
  CHECK(c.watch_requests_ == 0 && c.watch_answers_ == 0 && c.watch_replies_ == 0, "watch: not pairing traffic");
  auto foreign = GOLDEN; foreign[1] = 30;
  c.gap_scan_event_handler(advert(hb_frame(K2, foreign)));
  CHECK(c.get_lamp_heartbeat(30) == nullptr, "watch: other mesh not stored");
  // A 24-byte heartbeat frame (the app accepts both sizes).
  auto f24 = hb_frame(K1, std::vector<uint8_t>{0x74, 31, 0, 4, 4, 56, 0x0a, 0x0f, 0, 0, 0, 0});
  f24.resize(24, 0);
  c.gap_scan_event_handler(advert(f24));
  CHECK(c.get_lamp_heartbeat(31) != nullptr, "watch: 24-byte frame");
  auto high = GOLDEN; high[1] = 0x05;
  c.gap_scan_event_handler(advert(hb_frame(K1, high, 0x3)));
  CHECK(c.get_lamp_heartbeat(0x305) != nullptr && c.get_lamp_heartbeat(5) == nullptr, "watch: light 773 from the header");
  CHECK(adverts_sent == 0, "watch sends nothing");
}

// At most HEARTBEATS_MAX lights; the one heard from longest ago makes room.
static void test_capacity() {
  FastconController c;
  g_log().clear(); g_now = 20000;
  c.set_mesh_key(K1);
  c.listen(600);
  for (int id = 1; id <= 64; id++) {
    g_now++;
    auto p = GOLDEN; p[1] = static_cast<uint8_t>(id);
    c.gap_scan_event_handler(advert(hb_frame(K1, p)));
  }
  g_now++;
  auto p1 = GOLDEN; p1[1] = 1;
  c.gap_scan_event_handler(advert(hb_frame(K1, p1)));  // light 1 heard again: light 2 is now the oldest
  g_now++;
  auto p = GOLDEN; p[1] = 100;
  c.gap_scan_event_handler(advert(hb_frame(K1, p)));
  CHECK(c.lamp_heartbeats_.size() == FastconController::HEARTBEATS_MAX, "capacity bounded");
  CHECK(c.get_lamp_heartbeat(100) != nullptr && c.get_lamp_heartbeat(2) == nullptr && c.get_lamp_heartbeat(1) != nullptr,
        "the light heard from longest ago is replaced");
}


// A pairing lamp lends its type only to a heartbeat under the active key while its session runs (review repro).
static void test_pairing_type_scope() {
  std::vector<uint8_t> ans = {0x10, 0x05, 0x00, 0x00, 0xde, 0xad, 0xbe, 0xef, 0x00, 0x01, 0x2a, 0xa8,
                              0xa1, 0xb2, 0xc3, 0xd4};
  for (int i = 0; i < 4; i++) ans[i] ^= DEFAULT_ENCRYPT_KEY[i];
  auto fam9 = GOLDEN; fam9[1] = 7; fam9[3] = 9;
  {
    // Active key 3, light 7 offered as type 43050; a heartbeat for light 7 under old key 1 from a family-9 lamp.
    FastconController c;
    g_log().clear(); g_now = 30000;
    c.set_mesh_key(K1);
    c.set_key(3, "01020304", true);
    c.pair_device(7, 60, "deadbeef0001", false);
    c.gap_scan_event_handler(advert(ans));
    CHECK(c.pairing_lamps_.size() == 1 && c.pairing_lamps_[0].light_id == 7 && c.pairing_lamps_[0].type == 43050,
          "repro: light 7 offered as 43050");
    c.gap_scan_event_handler(advert(hb_frame(K1, fam9)));
    CHECK(c.get_lamp_heartbeat(7) != nullptr && c.get_lamp_heartbeat(7)->type == 0 && c.get_lamp_heartbeat(7)->hb.family == 9,
          "old-key heartbeat does not take the pairing lamp's type");
    // After the session (pairing_lamps_ not cleared), the watch hears light 7 under the active key: no type either.
    c.stop_pairing();
    c.set_pairing_watch(true);
    run(c, 5);
    auto fam9b = fam9; fam9b[5] = 77;
    c.gap_scan_event_handler(advert(hb_frame(K3, fam9b)));
    CHECK(c.get_lamp_heartbeat(7) && c.get_lamp_heartbeat(7)->hb.build == 77 && c.get_lamp_heartbeat(7)->type == 0,
          "after the session: no pairing type");
  }
  {
    // After the session, verify_key's listen (pairing_ set, listen_only_) hears light 7 under the active key from
    // another lamp: the offered lamp's type is not lent (merge review Q5).
    FastconController c;
    g_log().clear(); g_now = 30500;
    c.set_mesh_key(K1);
    c.set_key(3, "01020304", true);
    c.pair_device(7, 60, "deadbeef0001", false);
    c.gap_scan_event_handler(advert(ans));
    CHECK(c.pairing_lamps_.size() == 1 && c.pairing_lamps_[0].type == 43050, "Q5: light 7 offered as 43050");
    c.stop_pairing();
    c.verify_key({7}, 1, 5);
    CHECK(c.is_pairing() && c.listen_only_, "Q5: verify_key listens");
    c.gap_scan_event_handler(advert(hb_frame(K3, fam9)));
    CHECK(c.get_lamp_heartbeat(7) != nullptr && c.get_lamp_heartbeat(7)->type == 0 && c.get_lamp_heartbeat(7)->hb.family == 9,
          "Q5: verify_key's listen lends no pairing type");
  }
  {
    // Only an OFFERED or OK pairing lamp lends its type (a lamp in another state, white-box).
    FastconController c;
    g_log().clear(); g_now = 31000;
    c.set_mesh_key(K1);
    c.listen(60);
    c.listen_only_ = false;  // a running pairing session, as seen by the heartbeat path
    FastconController::PairingLamp odd;
    odd.light_id = 8; odd.type = 1234; odd.state = FastconController::PairingLamp::State::UNSUPPORTED;
    c.pairing_lamps_.push_back(odd);
    auto eight = GOLDEN; eight[1] = 8;
    c.gap_scan_event_handler(advert(hb_frame(K1, eight)));
    CHECK(c.get_lamp_heartbeat(8) && c.get_lamp_heartbeat(8)->type == 0, "unsupported pairing lamp lends no type");
    c.pairing_lamps_[0].state = FastconController::PairingLamp::State::OK;
    auto eight2 = eight; eight2[5] = 99;
    c.gap_scan_event_handler(advert(hb_frame(K1, eight2)));
    CHECK(c.get_lamp_heartbeat(8) && c.get_lamp_heartbeat(8)->type == 1234, "confirmed pairing lamp lends its type");
  }
}

// When full, an unlisted light makes room; a listed lamp's record is never evicted.
static void test_capacity_listed() {
  {
    FastconController c;
    g_log().clear(); g_now = 40000;
    c.set_mesh_key(K1);
    std::string list;
    for (int id = 1; id <= 10; id++) list += std::to_string(id) + "\t0\t43169\tL" + std::to_string(id) + "\n";
    c.set_lamps(list);
    c.listen(600);
    for (int id = 1; id <= 64; id++) {  // listed 1..10 heard first (oldest), unlisted 11..64 after
      g_now++;
      auto p = GOLDEN; p[1] = static_cast<uint8_t>(id);
      c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    }
    g_now++;
    auto p = GOLDEN; p[1] = 200;
    c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    bool listed_kept = true;
    for (int id = 1; id <= 10; id++) listed_kept = listed_kept && c.get_lamp_heartbeat(id) != nullptr;
    CHECK(listed_kept && c.get_lamp_heartbeat(200) != nullptr && c.get_lamp_heartbeat(11) == nullptr &&
              c.get_lamp_heartbeat(12) != nullptr && c.lamp_heartbeats_.size() == FastconController::HEARTBEATS_MAX,
          "the oldest unlisted light makes room, listed lamps stay");
  }
  {
    // Light 257 is not lamp 1 of the list (the lamp list holds IDs 1..255 only): it can be evicted.
    FastconController c;
    g_log().clear(); g_now = 43000;
    c.set_mesh_key(K1);
    c.set_lamps("1\t0\t43169\tL1\n");
    c.listen(600);
    auto p257 = GOLDEN; p257[1] = 1;
    c.gap_scan_event_handler(advert(hb_frame(K1, p257, 0x1)));  // heard first: the oldest
    for (int id = 2; id <= 64; id++) {
      g_now++;
      auto p = GOLDEN; p[1] = static_cast<uint8_t>(id);
      c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    }
    g_now++;
    auto p = GOLDEN; p[1] = 200;
    c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    CHECK(c.get_lamp_heartbeat(257) == nullptr && c.get_lamp_heartbeat(2) != nullptr && c.get_lamp_heartbeat(200),
          "light 257 is unlisted (not lamp 1): evicted first");
  }
  {
    // Every record a listed lamp: a heartbeat for an unknown ID is dropped, nothing evicted, nothing reported.
    FastconController c;
    g_log().clear(); infos.clear(); g_now = 45000;
    c.set_mesh_key(K1);
    std::string list;
    for (int id = 1; id <= 64; id++) list += std::to_string(id) + "\t0\t43169\tL" + std::to_string(id) + "\n";
    c.set_lamps(list);
    c.listen(600);
    for (int id = 1; id <= 64; id++) {
      g_now++;
      auto p = GOLDEN; p[1] = static_cast<uint8_t>(id);
      c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    }
    watch_infos(c);
    auto p = GOLDEN; p[1] = 200;
    c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    bool all = true;
    for (int id = 1; id <= 64; id++) all = all && c.get_lamp_heartbeat(id) != nullptr;
    CHECK(all && c.get_lamp_heartbeat(200) == nullptr && infos.empty(), "full of listed lamps: unknown ID dropped");
    CHECK(log_count("HEARTBEAT light=200 dropped") == 1, "the drop is logged");
  }
  {
    // Lamps 1..65 listed (the YAML lamps: list has no 64 cap, unlike set_lamps), heartbeats 1..64 stored:
    // listed lamp 65 still gets a place (the oldest listed record, light 1, goes).
    FastconController c;
    g_log().clear(); infos.clear(); g_now = 47000;
    c.set_mesh_key(K1);
    for (int id = 1; id <= 65; id++) c.add_default_lamp(id, 0, 43169, "L" + std::to_string(id));
    c.lamps_setup_();
    CHECK(c.find_lamp(65) != nullptr, "65 lamps listed");
    c.listen(600);
    for (int id = 1; id <= 64; id++) {
      g_now++;
      auto p = GOLDEN; p[1] = static_cast<uint8_t>(id);
      c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    }
    watch_infos(c);
    g_now++;
    auto p = GOLDEN; p[1] = 65;
    c.gap_scan_event_handler(advert(hb_frame(K1, p)));
    CHECK(c.get_lamp_heartbeat(65) != nullptr && infos.size() == 1 && infos[0].light == 65 &&
              c.get_lamp_heartbeat(1) == nullptr && c.get_lamp_heartbeat(2) != nullptr &&
              c.lamp_heartbeats_.size() == FastconController::HEARTBEATS_MAX,
          "listed lamp 65 replaces the oldest listed record and fires its event");
    CHECK(log_count("listed light 1 makes room for light 65") == 1, "the listed eviction is logged");
  }
}

// ---------------------------------------------------------------------------------------------------------------
// Status query byte 2

struct Q { bool ok{false}; uint8_t h0{0}; uint8_t safe{0}; std::vector<uint8_t> payload; };
// Decoded payload of a queued long (a5 5a) query frame under `key`.
static Q decode_query(const std::vector<uint8_t> &rf, const Key &key) {
  Q q;
  std::vector<uint8_t> tmp(15, 0);
  tmp.insert(tmp.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(tmp, ctx);
  std::vector<uint8_t> plain(tmp.begin() + 15, tmp.end());
  if (plain.size() < 2 + 4 + 18 || plain[0] != 0xa5 || plain[1] != 0x5a) return q;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = plain[2 + i] ^ DEFAULT_ENCRYPT_KEY[i];
  uint8_t sum = h[0] + h[1] + h[2];
  for (int i = 0; i < 18; i++) { q.payload.push_back(plain[6 + i] ^ key[i & 3]); sum += q.payload.back(); }
  q.ok = sum == h[3] && q.payload[1] == 0x40;
  q.h0 = h[0];
  q.safe = h[2];
  return q;
}
static std::vector<Q> queued(FastconController &c, const Key &key) {
  std::vector<Q> out;
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      for (auto &p : sub.packets) { auto q = decode_query(p.data, key); if (q.ok) out.push_back(q); }
  return out;
}

static void setup_query(FastconController &c) {
  g_log().clear(); g_now = 50000;
  c.set_mesh_key(K1);
  c.set_lamps("16\t0\t43169\tA\n17\t0\t43169\tB");
  c.set_key(3, "01020304", false);
}

static void test_query_delay() {
  {
    // Today's frames, unchanged: query_state sends `kind` as byte 2; verify_key sends 0.
    FastconController c; setup_query(c);
    c.query_state({16, 17}, 15);
    auto q = queued(c, K1);
    CHECK(q.size() == 1 && hex(q[0].payload) == "00400f001003000000000000000000000000",
          q.empty() ? "query_state frame missing" : ("query_state frame: " + hex(q[0].payload)).c_str());
  }
  {
    FastconController c; setup_query(c);
    c.query_state_delay({16, 17}, 255);
    auto q = queued(c, K1);
    CHECK(q.size() == 1 && hex(q[0].payload) == "0040ff001003000000000000000000000000",
          q.empty() ? "query_state_delay frame missing" : ("query_state_delay 255: " + hex(q[0].payload)).c_str());
    CHECK(!q.empty() && (q[0].h0 & 0x80) && ((q[0].h0 >> 4) & 7) == 5 && q[0].safe == K1[3],
          "query_state_delay: type 5, forwarded, under the light's key");
    // Only state replies count as the answer (a reply of kind == delay does not).
    CHECK(c.query_retry_list_.size() == 1 && c.query_retry_list_[0].reply_kinds == ((1u << 0) | (1u << 11)),
          "query_state_delay: state replies only");
  }
  {
    FastconController c; setup_query(c);
    c.query_state_delay({16}, 12);
    CHECK(c.query_retry_list_.size() == 1 && c.query_retry_list_[0].reply_kinds == ((1u << 0) | (1u << 11)),
          "delay 12 does not wait for a kind-12 reply");
    auto q = queued(c, K1);
    CHECK(q.size() == 1 && q[0].payload[2] == 12, "delay 12 in byte 2");
    FastconController d; setup_query(d);
    d.query_state({16}, 12);
    CHECK(d.query_retry_list_.size() == 1 && (d.query_retry_list_[0].reply_kinds & (1u << 12)),
          "query_state kind 12 still waits for kind 12 (unchanged)");
    auto qd = queued(d, K1);
    CHECK(!q.empty() && !qd.empty() && q[0].payload == qd[0].payload, "same payload as query_state with that byte");
  }
  {
    // "All lamps" with a delay: base 0, bit 0, under every stored key.
    FastconController c; setup_query(c);
    c.query_state_delay({}, 0);
    auto q1 = queued(c, K1), q3 = queued(c, K3);
    CHECK(q1.size() == 1 && q3.size() == 1 && hex(q1[0].payload) == "004000000001000000000000000000000000",
          q1.empty() ? "all-lamps delay query missing" : ("all lamps, delay 0: " + hex(q1[0].payload)).c_str());
  }
  {
    // Out of range: refused, nothing queued.
    FastconController c; setup_query(c);
    c.query_state_delay({16}, 256);
    c.query_state_delay({16}, -1);
    CHECK(queued(c, K1).empty() && log_count("query_state_delay refused") == 2, "query_state_delay range 0..255");
  }
  {
    // verify_key: byte 2 = 0 today; verify_key_delay with 0 sends exactly that payload, header and key.
    FastconController a; setup_query(a);
    a.verify_key({17}, 3, 5);
    auto qa = queued(a, K3);
    CHECK(qa.size() == 1 && hex(qa[0].payload) == "004000001101000000000000000000000000",
          qa.empty() ? "verify_key frame missing" : ("verify_key frame: " + hex(qa[0].payload)).c_str());
    FastconController b; setup_query(b);
    b.verify_key_delay({17}, 3, 5, 0);
    auto qb = queued(b, K3);
    CHECK(qb.size() == 1 && !qa.empty() && qb[0].payload == qa[0].payload && qb[0].h0 == qa[0].h0 &&
              qb[0].safe == qa[0].safe, "verify_key_delay 0 == verify_key");
    CHECK(a.query_retry_list_.size() == 1 && b.query_retry_list_.size() == 1 &&
              a.query_retry_list_[0].reply_kinds == b.query_retry_list_[0].reply_kinds,
          "verify_key_delay 0: same reply kinds");
    CHECK(b.is_pairing() && b.listen_only_, "verify_key_delay listens");
    FastconController c; setup_query(c);
    c.verify_key_delay({17}, 3, 5, 200);
    auto qc = queued(c, K3);
    CHECK(qc.size() == 1 && qc[0].payload[2] == 200 && queued(c, K1).empty(), "verify_key_delay 200 under key 3 only");
    FastconController d; setup_query(d);
    d.verify_key_delay({17}, 3, 5, 300);
    CHECK(queued(d, K3).empty() && log_count("verify_key_delay refused") == 1 && !d.is_pairing(),
          "verify_key_delay range 0..255, no listen");
    FastconController e; setup_query(e);
    e.verify_key_delay({17}, 9, 5, 10);
    CHECK(queued(e, K3).empty() && log_count("verify_key refused") == 1, "verify_key_delay: unknown key refused");
  }
  {
    // Retries resend the same byte 2.
    FastconController c; setup_query(c);
    c.verify_key_delay({17}, 3, 10, 77);
    std::vector<uint8_t> seen;
    for (int ms = 0; ms < 8000; ms++) {
      g_now++; c.loop();
      for (auto &q : queued(c, K3)) seen.push_back(q.payload[2]);
    }
    bool all77 = !seen.empty();
    for (auto b : seen) all77 = all77 && b == 77;
    CHECK(all77 && log_count("QUERY retry") == 2, "retries keep the delay byte");
  }
}

int main() {
  test_decode();
  test_capture_while_listening();
  test_older_key_and_pairing_type();
  test_watch();
  test_capacity();
  test_pairing_type_scope();
  test_capacity_listed();
  test_query_delay();
  printf(failures ? "%d FAILURE(S)\n" : "ALL OK\n", failures);
  return failures ? 1 : 0;
}
