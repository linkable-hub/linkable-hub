// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// A bridge without a mesh key: nothing goes on air and nothing is remembered as sent, whatever is asked of it. The first
// key makes it a normal bridge, in flash too, and a mesh_key that comes or goes in the YAML keeps the lamps.
#include <array>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <memory>
#include <string>
#include <vector>
#define private public
#define protected public
#include "esphome/components/ota/ota_backend.h"
#include "esphome/core/application.h"
#include "fastcon_controller.h"
#include "fastcon_group_light.h"
#include "fastcon_lamp_slots.h"
#include "fastcon_light.h"
#include "fastcon_pairing_mode.h"
#undef private
#undef protected
#include "fastcon_color_helpers.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 1000; }
using namespace esphome;
using namespace esphome::fastcon;
using light::ColorMode;
using Values = light::LightColorValues;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;
using Did = std::array<uint8_t, 6>;

static std::vector<Bytes> air;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { air.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); failures++; } } while (0)

static const Key K1 = {0x11, 0x22, 0x33, 0x44}, K2 = {0xa1, 0xb2, 0xc3, 0xd4}, ZERO{};
static const char *const K1_HEX = "11223344", *const K2_HEX = "a1b2c3d4";
static const Did LAMP = {0xaa, 0, 0, 0, 0, 1};
static const char *const LAMP_HEX = "aa0000000001";
static const std::string NO_KEY = "no_key: this bridge has no mesh key yet, give it one with fastcon_set_key";

static bool in_log(const std::string &text) {
  for (const auto &l : g_log()) if (l.find(text) != std::string::npos) return true;
  return false;
}
static int log_count(const std::string &text) {
  int n = 0;
  for (const auto &l : g_log()) n += l.find(text) != std::string::npos;
  return n;
}

// A frame on air: its body, and whether its checksum is right under `key`.
struct Frame { bool lng{false}; Bytes body; };
static Frame body_of(const Bytes &rf) {
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return {};
  const bool lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = lng ? 2 : 6, n = 4 + (lng ? 18 : 12);
  return dw.size() < at + n ? Frame{} : Frame{lng, Bytes(dw.begin() + at, dw.begin() + at + n)};
}
static bool is_under(const Bytes &rf, const Key &key) {
  const Bytes b = body_of(rf).body;
  if (b.empty()) return false;
  uint8_t h[4];
  for (int i = 0; i < 4; i++) h[i] = b[i] ^ DEFAULT_ENCRYPT_KEY[i];
  uint8_t sum = h[0] + h[1] + h[2];
  for (size_t i = 4; i < b.size(); i++) sum += b[i] ^ key[i & 3];
  return h[2] == key[3] && sum == h[3];
}
static int frames_under(const Key &key) {
  int n = 0;
  for (const auto &f : air) n += is_under(f, key);
  return n;
}

static Values rgb(float bri, float r, float g, float b) {
  Values v;
  v.mode = ColorMode::RGB; v.on = true; v.brightness = bri; v.red = r; v.green = g; v.blue = b;
  return v;
}
static Values off() { Values v; v.mode = ColorMode::RGB; v.on = false; return v; }
static const Values RED = rgb(1, 1, 0, 0), GREEN = rgb(0.5f, 0, 1, 0);

// ESPHome's LightState loop around a FastconLight.
struct Entity {
  std::unique_ptr<FastconLight> out;
  light::LightState state;
  bool dirty{false};
  explicit Entity(FastconLight *l) : out(l) {
    state.values_changed = [this]() { dirty = true; out->update_state(&state); };
    out->setup_state(&state);
  }
  void set(const Values &v) {  // what Home Assistant asks for, or what ESPHome restores at boot
    state.transforming = false;
    state.remote_values.target.reset();
    state.current_values = v;
    state.values_changed();
  }
  void fade(const Values &v) {
    out->create_default_transition();
    state.transforming = true;
    state.remote_values.target = v;
    state.current_values.on = true;
    out->update_state(&state);
    dirty = true;
  }
  void loop() {
    if (dirty) { dirty = false; out->write_state(&state); }
    out->loop();
  }
  bool shows(const Values &v) const { return same_light(state.remote_values, v) && !state.transforming; }
};

// One run of the firmware.
struct Bridge {
  struct Config {
    const Key *yaml{nullptr};  // mesh_key
    uint8_t kvno{1};           // mesh_key_kvno
    uint8_t mode{0};           // pairing mode
    Values restored{off()};
    std::function<void(FastconController &)> options{};
  };
  FastconController c;
  FastconPairingMode m;
  FastconLampSlots slots;
  text_sensor::TextSensor ring, pairing, slot_status, offers;
  std::vector<std::unique_ptr<FastconLight>> outs;
  std::vector<std::unique_ptr<SlotLightState>> lights;
  std::vector<std::unique_ptr<Device>> devices;
  std::vector<std::unique_ptr<Entity>> e;  // light 21, then the group light of 22 and 23
  std::vector<std::string> timers;  // results
  std::string paired;               // the offer event "paired": its reason
  bool offering{true};  // the lamp is new and has power
  int number{0};
  Key joins_with{};

  explicit Bridge(const Config &cfg) {
    App.reset();
    if (cfg.yaml != nullptr) {
      c.set_mesh_key(*cfg.yaml);
      c.set_mesh_key_kvno(cfg.kvno);
    }
    c.set_repeats(1);
    c.set_key_ring_sensor(&ring);
    c.set_pairing_sensor(&pairing);
    c.add_on_timers_callback([this](int32_t, const std::string &r, const ColorTimerList &) { timers.push_back(r); });
    if (cfg.options) cfg.options(c);
    m.set_controller(&c);
    m.set_default_mode(cfg.mode);
    m.set_offers_sensor(&offers);
    m.add_on_offer_callback([this](const PairingOfferReport &r) { if (r.event == "paired") paired = "paired:" + r.reason; });
    slots.set_controller(&c);
    slots.set_status_sensor(&slot_status);
    for (int i = 0; i < 4; i++) {
      outs.emplace_back(new FastconLight);
      lights.emplace_back(new SlotLightState);
      devices.emplace_back(new Device);
      devices[i]->set_device_id(9000 + i);
      devices[i]->set_name("Lamp slot");
      lights[i]->device = devices[i].get();
      lights[i]->name = "Light";
      lights[i]->key = 5555;
      lights[i]->internal = true;
      App.devices.push_back(devices[i].get());
      App.lights.push_back(lights[i].get());
      slots.add_slot(outs[i].get(), lights[i].get(), devices[i].get());
    }
    auto *single = new FastconLight(21);
    single->set_controller(&c);
    single->set_color_interlock(true);
    single->set_state_from_replies(true);
    e.emplace_back(new Entity(single));
    auto *group = new FastconGroupLight();
    group->set_controller(&c);
    group->set_color_interlock(true);
    group->set_light_ids({22, 23});
    group->set_type_code(43169);
    e.emplace_back(new Entity(group));
    slots.begin();
    for (int i = 0; i < 4; i++) { outs[i]->setup_state(lights[i].get()); lights[i]->setup(); outs[i]->setup(); }
    for (auto &x : e) { x->out->setup(); x->set(cfg.restored); }
    c.setup();
    slots.setup();
  }
  Bridge() : Bridge(Config{}) {}
  void hear(const Bytes &frame) {
    esp32_ble::BLEScanResult r{};
    Bytes adv = {0x02, 0x01, 0x06, static_cast<uint8_t>(frame.size() + 3), 0xff, 0xf0, 0xff};
    adv.insert(adv.end(), frame.begin(), frame.end());
    std::copy(adv.begin(), adv.end(), r.ble_adv);
    r.adv_data_len = adv.size();
    r.rssi = -50;
    r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
    c.gap_scan_event_handler(r);
  }
  static Bytes heartbeat(uint8_t id, const Key &key) {
    const Bytes p = {0x04, id, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0};
    Bytes f = {0x30, 0x0a, key[3], 0};
    f[3] = f[0] + f[1] + f[2];
    for (uint8_t b : p) f[3] += b;
    for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
    for (size_t i = 0; i < p.size(); i++) f.push_back(p[i] ^ key[i & 3]);
    return f;
  }
  void run(int ms) {
    for (int i = 0; i < ms; i += 5) {
      g_now += 5;
      for (auto &x : e) x->loop();
      c.loop();
      slots.loop();
      for (; seen < air.size(); seen++) {  // the new lamp
        const Frame f = body_of(air[seen]);
        if (f.lng || f.body.empty() || !offering) continue;
        const int type = ((f.body[0] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 7;
        if (type == 0) {
          Bytes a = {0x10, 0x05, 0x00, 0x00};
          a.insert(a.end(), LAMP.begin(), LAMP.end());
          a.insert(a.end(), {0xa1, 0xa8, 0xa1, 0xb2, 0xc3, 0xd4});
          for (int k = 0; k < 4; k++) a[k] ^= DEFAULT_ENCRYPT_KEY[k];
          hear(a);
        } else if (type == 2) {
          const uint8_t key[4] = {0xa1, 0xb2, 0xc3, 0xd4};
          Bytes p;
          for (size_t k = 4; k < f.body.size(); k++) p.push_back(f.body[k] ^ key[k & 3]);
          if (!std::equal(LAMP.begin(), LAMP.end(), p.begin())) continue;
          number = p[6];
          std::copy(p.begin() + 8, p.begin() + 12, joins_with.begin());
          offering = false;
          hear(heartbeat(number, joins_with));
        }
      }
    }
  }
  size_t seen{air.size()};
  std::string numbers() const { return ring.state.substr(0, ring.state.find(" lights=")); }
};

static void wipe() {
  g_flash().clear(); g_flash_pending().clear(); g_log().clear(); air.clear();
  g_now += 1000000;
}
static const Bridge::Config KEYLESS{};
static Bridge::Config with_yaml(const Key &k, uint8_t kvno = 1) { Bridge::Config c; c.yaml = &k; c.kvno = kvno; return c; }

// Every action, and what its refusal says.
static void test_actions_are_refused() {
  wipe();
  Bridge b;
  b.run(1000);
  CHECK(b.ring.state.rfind("active=0 keys=0 lights=", 0) == 0, "sensor '%s'", b.ring.state.c_str());
  CHECK(b.c.keys_told().empty(), "no key to tell");
  CHECK(in_log("No mesh key yet"), "said at the start");
  const auto flash = g_flash();
  ClockTime t{};
  t.year = 2026; t.month = 12; t.day = 24; t.weekday = 4; t.hour = 4;
  FastconController &c = b.c;
  c.set_allow_persistent_commands(true);
  const struct { const char *says; std::function<void()> act; } actions[] = {
      {"lamp_set", [&] { c.lamp_set({5}, true, 200, 255, 0, 0, -1, -1); }},
      {"lamp_set", [&] { c.lamp_set({5, 6, 7}, true, 200, 255, 0, 0, -1, -1); }},
      {"lamp_set", [&] { c.lamp_set_direct({5}, true, 200, 255, 0, 0, -1, -1); }},
      {"lamp_raw", [&] { c.lamp_raw({5}, "ff00ff0000", true); }},
      {"lamp_identify", [&] { c.lamp_identify({5}, 2); }},
      {"effect", [&] { c.effect({5, 6}, "full_color", "", 50, false); }},
      {"query_state", [&] { c.query_state({5}, 0); }},
      {"query_state", [&] { c.query_state({0}, 0); }},
      {"query_state", [&] { c.query_state_direct({5}, 0); }},
      {"query_state", [&] { c.query_state_delay({5}, 20); }},
      {"Pairing", [&] { c.pair_device(5, 60, LAMP_HEX, false); }},
      {"Pairing", [&] { c.start_pairing({5, 6}, 60); }},
      {"use_key", [&] { c.use_key(1); }},
      {"forget_key", [&] { c.forget_key(1); }},
      {"set_light_kvno", [&] { c.set_light_kvno({5}, 1); }},
      {"verify_key", [&] { c.verify_key({5}, 1, 10); }},
      {"verify_key", [&] { c.verify_key_delay({5}, 1, 10, 20); }},
      {"echo_probe", [&] { c.echo_probe({5}, 0, false, 10); }},
      {"Timers of light 5:", [&] { c.timers_read(5); }},
      {"Timers of light 5:", [&] { c.timer_clear(5, 1); }},
      {"Timers of light 5:", [&] { c.timer_set(5, 1, "07:30", true, true, 50, 255, 0, 0, 0, 0); }},
      {"slow_rise", [&] { c.lamp_config("slow_rise", 5, 1, 1, ""); }},
      {"rgbcw_mode", [&] { c.rgbcw_mode({5, 6}, "ff0000", 50, false, 1, 0); }},
      {"scene_effect_group", [&] { c.effect_group(1, "full_color", "", 50, false); }},
      {"room_scene_run", [&] { c.room_scene_run(3); }},
      {"timer_query", [&] { c.timer_query(5, 0, 5); }},
      {"history_query", [&] { c.history_query(5, 0, 5); }},
      {"color_timer_query", [&] { c.color_timer_query(5, 5); }},
      {"music", [&] { c.music(5, 10, 255, 0, 0); }},
      {"time_sync", [&] { c.time_sync(t, 0); }},
      {"alexa_query", [&] { c.alexa_query({5}, 0); }},
      {"BATCH", [&] { c.batch_command({5, 6}, "ff00ff0000"); }},
      {"TEMPGROUP", [&] { c.temp_group_command({5, 6}, "ff00ff0000", 43169); }},
      {"UNICAST", [&] { c.unicast_hold(5, "80", 1); }},
      {"SEND_INNER", [&] { c.send_inner(5, "2205", 0); }},
      {"Accept", [&] { CHECK(!b.m.accept(LAMP_HEX, 5, "Porch"), "accept says no"); }},
  };
  int i = 0;
  for (const auto &a : actions) {
    g_log().clear();
    a.act();
    b.run(3000);
    const std::string says = a.says;
    CHECK(in_log("W: " + says + (says.back() == ':' ? " refused, " : " refused: ") + NO_KEY), "%d: '%s' gives the reason; last line: %s", i, a.says,
          g_log().empty() ? "-" : g_log().back().c_str());
    CHECK(log_count(NO_KEY) == 1, "%d: '%s' says it %d times", i, a.says, log_count(NO_KEY));
    CHECK(!c.pairing_, "%d: '%s' does not listen for an answer", i, a.says);
    i++;
  }
  CHECK(air.empty(), "%zu frames went on air", air.size());
  CHECK(c.is_queue_empty() && !c.is_pairing() && c.deliveries_.empty(), "nothing waits for later");
  CHECK(!c.lamp_states_[5].known && !c.light_known_(5) && c.light_kvno_[5] == 0, "light 5 counts as never commanded");
  CHECK(!c.clock_tick(1000, 0, t), "the clock waits");
  CHECK(!c.query_and_listen({5}, 5), "no question for the other bridge either");
  const char *why = nullptr;
  CHECK(!c.show_begin({5, 6}, &why) && why != nullptr && NO_KEY == why, "no show, with the reason");
  CHECK(b.timers == std::vector<std::string>(3, "refused"), "timers: the event");
  g_log().clear();
  CHECK(!b.slots.pair_lamp(5, "Porch", LAMP_HEX, 60, false) && b.slot_status.state.find("Pairing refused: " + NO_KEY) != std::string::npos,
        "a lamp for a slot: '%s'", b.slot_status.state.c_str());
  // Anything that forgets to check ends here, and says so once a minute at most.
  g_log().clear();
  for (int k = 0; k < 100; k++) c.queueCommand(5, {1, 2, 3}, true);
  CHECK(log_count("A command refused: " + NO_KEY) == 1 && c.is_queue_empty(), "the last check of all");
  b.run(20000);
  CHECK(air.empty() && g_flash() == flash, "still nothing on air, nothing written");
  CHECK(!in_log("11223344"), "no key in the log");
}

static void test_lights_keep_their_state() {
  wipe();
  Bridge::Config cfg;
  cfg.restored = GREEN;
  Bridge b(cfg);
  b.run(500);
  for (auto &x : b.e) {
    const size_t i = &x - &b.e[0];
    CHECK(x->shows(GREEN), "%zu: as restored", i);
    g_log().clear();
    x->set(RED);
    b.run(500);
    CHECK(x->shows(GREEN), "%zu: a command changes nothing", i);
    CHECK(log_count("W: Light command refused: " + NO_KEY) == 1, "%zu: and says why", i);
    x->set(off());
    b.run(500);
    CHECK(x->shows(GREEN), "%zu: nor does off", i);
    x->fade(RED);
    b.run(500);
    CHECK(x->shows(GREEN), "%zu: nor a transition", i);
    x->state.effect = 2;
    for (int step = 0; step < 5; step++) { x->set(step & 1 ? RED : off()); b.run(50); }
    b.run(500);
    CHECK(x->shows(GREEN) && x->state.effect == 0, "%zu: an effect ends", i);
    b.run(6000);
  }
  CHECK(air.empty(), "nothing on air");
  CHECK(!b.c.lamp_states_[21].known && !b.c.queue_.light_aired(21), "the lamp counts as not commanded");
  // With a key they work at once.
  b.c.set_key(1, K1_HEX, false);
  CHECK(air.empty(), "the key alone sends nothing");
  b.e[0]->set(RED);
  b.run(1000);
  CHECK(b.e[0]->shows(RED) && frames_under(K1) > 0 && frames_under(K1) == static_cast<int>(air.size()), "light: sent and kept");
  air.clear(); b.seen = 0;
  b.e[1]->set(RED);
  b.run(1000);
  CHECK(b.e[1]->shows(RED) && frames_under(K1) > 0 && frames_under(K1) == static_cast<int>(air.size()), "group: sent and kept");
}

static void test_first_key() {
  wipe();
  std::string signature;
  {
    Bridge b;
    b.run(1000);
    for (const char *bad : {"00000000", "1122334", "112233445566", "xx223344", ""}) b.c.set_key(1, bad, true);
    b.c.set_key(0, K1_HEX, true);
    b.c.set_key(256, K1_HEX, true);
    CHECK(!b.c.has_key() && b.numbers() == "active=0 keys=0", "bad keys change nothing: %s", b.ring.state.c_str());
    CHECK(in_log("set_key refused: 00000000 is a placeholder, not a key"), "why zeros are refused");
    g_flash_fail() = true;
    b.c.set_key(7, K1_HEX, false);
    CHECK(b.c.has_key() && b.c.active_kvno_ == 7, "the first key is active at once");
    b.run(7000);
    CHECK(b.numbers() == "active=0 keys=0" && b.c.keys_told().empty(), "flash fails: not reported: %s", b.ring.state.c_str());
    g_flash_fail() = false;
    g_sync_fail() = true;
    b.run(7000);
    CHECK(b.numbers() == "active=0 keys=0" && b.c.keys_told().empty(), "nor while it is only staged: %s", b.ring.state.c_str());
    g_sync_fail() = false;
    b.run(7000);
    CHECK(b.c.has_key() && b.numbers() == "active=7 keys=7", "the first key is active: %s", b.ring.state.c_str());
    const auto told = b.c.keys_told();
    CHECK(told.size() == 1 && told[0].number == 7 && told[0].active && told[0].key == K1_HEX && !told[0].placeholder, "fastcon_get_keys");
    CHECK(!g_flash().empty() && g_flash_pending().empty(), "in flash");
    const std::string before = b.ring.state;
    b.c.set_key(7, K1_HEX, true);
    b.c.set_key(7, K2_HEX, true);
    b.run(20);
    CHECK(b.ring.state == before && b.c.mesh_key_ == K1, "the same again changes nothing, and another key does not replace it");
    CHECK(in_log("set_key refused: key number 7 already holds a different key"), "and says why");
    b.c.set_key(8, K2_HEX, false);
    CHECK(b.numbers() == "active=7 keys=7,8", "a second key is not active by itself: %s", b.ring.state.c_str());
    b.c.set_light_kvno({30}, 8);
    b.run(6000);
    signature = b.ring.state;
    CHECK(air.empty(), "nothing was sent");
    CHECK(!in_log(K1_HEX) && !in_log(K2_HEX), "no key in the log");
  }
  Bridge b;
  CHECK(b.ring.state == signature, "after a restart: %s", b.ring.state.c_str());
  b.c.lamp_set({5}, true, 200, 255, 0, 0, -1, -1);
  b.run(1000);
  CHECK(frames_under(K1) > 0 && frames_under(K1) == static_cast<int>(air.size()), "light 5 is on key 7");
  air.clear(); b.seen = 0;
  b.c.lamp_set({30}, true, 200, 255, 0, 0, -1, -1);
  b.run(1000);
  CHECK(frames_under(K2) > 0 && frames_under(K2) == static_cast<int>(air.size()), "light 30 is on key 8");
}

// As the add-on does it: number 1, active, and then it waits for the sensor.
static void test_first_key_of_the_app() {
  wipe();
  Bridge b;
  b.run(1000);
  std::string first;
  b.ring.on_state = [&](const std::string &s) {
    if (first.empty()) { first = s; CHECK(!g_flash().empty() && g_flash_pending().empty(), "the sensor speaks after the flash"); }
  };
  b.c.set_key(1, K1_HEX, true);
  for (int i = 0; i < 2; i++) b.run(5);
  CHECK(first.rfind("active=1 keys=1 lights=", 0) == 0, "within two loops: '%s'", first.c_str());
}

// The ring of a bridge without mesh_key: key 1, and key 2 (active) with light 30 on it.
static std::string stored_ring(uint8_t first = 1, bool two = true) {
  wipe();
  Bridge b;
  b.c.set_key(first, K1_HEX, false);
  b.c.note_known_(5);
  if (two) {
    b.c.set_key(first + 1, K2_HEX, true);
    b.c.set_light_kvno({30}, first + 1);
  } else {
    b.c.set_light_kvno({30}, first);
  }
  b.run(20000);
  return b.ring.state;
}

struct StoredRingHead { uint8_t version, active, count, yaml_kvno; };  // as in fastcon_keys.cpp

static void test_yaml_key_comes_and_goes() {
  std::string was = stored_ring();
  for (int i = 0; i < 2; i++) {  // the second start compares with what the first one stored
    Bridge b(with_yaml(K1));
    CHECK(b.ring.state == was && b.c.mesh_key_ == K2, "the app's key copied to YAML, start %d: %s", i, b.ring.state.c_str());
    b.run(20000);
    StoredRingHead st{};
    for (const auto &rec : g_flash()) if (rec.second.size() > 200) std::copy(rec.second.begin(), rec.second.begin() + sizeof(st), reinterpret_cast<uint8_t *>(&st));
    CHECK(st.yaml_kvno == 1, "and stored as the key of the YAML");
  }
  { Bridge b; CHECK(b.ring.state == was, "and out of it again: %s", b.ring.state.c_str()); b.run(20000); }
  { Bridge b(with_yaml(K2, 2)); CHECK(b.ring.state == was, "the other key, with its number: %s", b.ring.state.c_str()); b.run(20000); }
  was = stored_ring(7);
  { Bridge b(with_yaml(K1)); CHECK(b.ring.state == was, "a key with another number, without mesh_key_kvno: %s", b.ring.state.c_str()); }
  was = stored_ring(7, false);
  {  // as with any other YAML key: the number was changed by hand, and the lamps follow
    Bridge b(with_yaml(K1, 3));
    CHECK(b.numbers() == "active=3 keys=3" && b.c.light_kvno_[30] == 3, "with a number of its own: %s", b.ring.state.c_str());
  }
  stored_ring();
  {
    const Key other = {9, 8, 7, 6};
    Bridge b(with_yaml(other));
    CHECK(b.numbers() == "active=1 keys=1" && b.c.mesh_key_ == other && b.c.light_kvno_[30] == 0, "another key replaces the ring");
  }
  // A bridge with mesh_key whose line is taken out.
  wipe();
  {
    Bridge b(with_yaml(K1, 4));
    b.c.set_key(5, K2_HEX, true);
    b.c.set_light_kvno({30}, 5);
    b.run(20000);
    was = b.ring.state;
  }
  { Bridge b; CHECK(b.ring.state == was, "the line taken out: %s", b.ring.state.c_str()); b.run(20000); }
  { Bridge b(with_yaml(K2, 5)); CHECK(b.ring.state == was, "and the key in use put in: %s", b.ring.state.c_str()); }
  // No ring in flash: the YAML's key only ever worked from the YAML.
  wipe();
  { Bridge b(with_yaml(K1)); b.run(1000); CHECK(g_flash().empty(), "a YAML key alone is not stored"); }
  { Bridge b; CHECK(!b.c.has_key() && b.numbers() == "active=0 keys=0", "so it is gone without the line"); }
}

static void test_damaged_ring() {
  stored_ring();
  for (auto &rec : g_flash()) if (rec.second.size() > 200) rec.second[9] ^= 1;
  g_log().clear();
  {
    Bridge b;
    b.run(5000);
    CHECK(!b.c.has_key() && b.numbers() == "active=0 keys=0" && b.c.mesh_key_ == ZERO, "damaged: no key");
    CHECK(in_log("this bridge has no mesh key, give it the lamps' key again (fastcon_set_key)"), "and what to do");
    b.c.lamp_set({5}, true, 200, 255, 0, 0, -1, -1);
    b.run(1000);
    CHECK(air.empty(), "nothing is sent");
    b.c.set_key(1, K1_HEX, false);
    b.run(6000);
  }
  Bridge b;
  CHECK(b.numbers() == "active=1 keys=1", "the key given again: %s", b.ring.state.c_str());
}

// The ring as older firmware stored it, which took 00000000 for a key like any other.
static void store_ring(std::vector<FastconController::KeySlot> ring, uint8_t active, const Key *yaml,
                       const std::vector<std::pair<uint8_t, uint8_t>> &pins = {}) {
  wipe();
  FastconController c;
  c.keys_setup_();
  c.key_ring_ = ring;
  c.active_kvno_ = active;
  for (const auto &p : pins) c.light_kvno_[p.first] = p.second;
  if (yaml != nullptr) { c.yaml_kvno_ = 1; c.yaml_key_ = *yaml; }
  CHECK(c.keys_save_() && global_preferences->sync(), "stored");
  g_log().clear();
}

static void test_zero_key_in_flash() {
  // An example built with the placeholder (only the config check's own switch allows that): it has no key.
  wipe();
  {
    Bridge z(with_yaml(ZERO));
    z.c.lamp_set({5}, true, 200, 255, 0, 0, -1, -1);
    z.run(3000);
    CHECK(!z.c.has_key() && z.numbers() == "active=0 keys=0" && air.empty(), "an example's placeholder: %s", z.ring.state.c_str());
    CHECK(z.c.yaml_kvno_ == 0 && z.c.active_kvno_ == 0, "its mesh_key_kvno numbers nothing");
  }
  store_ring({{1, ZERO}}, 1, &ZERO, {{30, 1}});
  { Bridge n; n.run(7000); CHECK(!n.c.has_key() && in_log("is 00000000, which is no key"), "only zeros in flash are no key"); }
  { Bridge y(with_yaml(K1)); CHECK(y.numbers() == "active=1 keys=1" && y.c.mesh_key_ == K1, "and the YAML's key wins: %s", y.ring.state.c_str()); }

  // Built with zeros, key 2 added and active, then mesh_key taken out.
  for (const bool pinned : {false, true}) {
    store_ring({{1, ZERO}, {2, K2}}, 2, &ZERO, pinned ? std::vector<std::pair<uint8_t, uint8_t>>{{5, 1}} : std::vector<std::pair<uint8_t, uint8_t>>{});
    for (int start = 0; start < 2; start++) {
      Bridge b;
      CHECK(b.numbers() == "active=2 keys=2", "the other key stays, start %d: %s", start, b.ring.state.c_str());
      air.clear();
      b.c.lamp_set({5}, true, 200, 255, 0, 0, -1, -1);
      b.c.lamp_set({5, 6, 7}, true, 200, 0, 255, 0, -1, -1);
      b.c.query_state({0}, 0);
      b.c.room_scene_run(3);
      b.run(7000);
      CHECK(!air.empty() && frames_under(ZERO) == 0 && frames_under(K2) == static_cast<int>(air.size()), "all %zu frames are under key 2", air.size());
      CHECK(in_log("is 00000000, which is no key") == (start == 0), "said once, then it is gone from flash too");
      g_log().clear();
    }
    Bridge y(with_yaml(K2));
    CHECK(y.numbers() == "active=2 keys=2", "its key in the YAML later changes nothing: %s", y.ring.state.c_str());
  }

  store_ring({{1, ZERO}, {2, K2}, {3, K1}}, 2, &ZERO);
  { Bridge y(with_yaml(K2)); CHECK(y.numbers() == "active=2 keys=2,3", "straight from zeros to a key of the ring: %s", y.ring.state.c_str()); }

  // The zeros are the newest key, with and without a key in the YAML.
  for (const Key *yaml : {static_cast<const Key *>(nullptr), &K1}) {
    store_ring({{1, K1}, {2, K2}, {3, ZERO}}, 3, yaml, {{5, 3}, {6, 2}});
    Bridge b(yaml != nullptr ? with_yaml(*yaml) : KEYLESS);
    CHECK(b.numbers() == "active=1 keys=1,2" && b.c.mesh_key_ == K1, "the base key is active: %s", b.ring.state.c_str());
    CHECK(b.c.light_kvno(5) == 1 && b.c.light_kvno_[5] == 0 && b.c.light_kvno(6) == 2, "and has the lights that were on zeros; others stay");
  }
  // The YAML's own key was forgotten for it.
  store_ring({{2, ZERO}}, 2, &K1);
  { Bridge b(with_yaml(K1)); b.run(7000); CHECK(b.numbers() == "active=1 keys=1" && b.c.mesh_key_ == K1, "the YAML's key: %s", b.ring.state.c_str()); }
  { g_log().clear(); Bridge b(with_yaml(K1)); CHECK(b.numbers() == "active=1 keys=1" && !in_log("00000000"), "and stored so"); }

  // A lamp in a lamp slot stays off the air, whether it had the number or was on the base key.
  for (const int way : {0, 1, 2}) {  // 2: only the ring had its number
    const uint8_t number = way == 1 ? 1 : 0;
    wipe();
    {
      Bridge b(with_yaml(K1));
      CHECK(b.slots.add_lamp(5, "Porch", "rgb", number), "a lamp for a slot");
      b.run(8000);
    }
    const auto slots = g_flash();
    if (way == 2) store_ring({{1, K1}, {2, ZERO}}, 1, &K1, {{5, 2}});
    else store_ring({{1, ZERO}, {2, K2}}, 2, &ZERO);
    for (const auto &rec : slots) g_flash().insert(rec);  // the ring above stays
    for (int start = 0; start < 2; start++) {
      Bridge b(way == 2 ? with_yaml(K1) : KEYLESS);
      b.run(7000);
      CHECK(b.slot_status.state.find(way == 2 ? "its key 2 is not stored" : "its key 1 is not stored") != std::string::npos, "slot, way %d: '%s'", way, b.slot_status.state.c_str());
      CHECK(b.outs[0]->blocked_ != nullptr && b.c.light_kvno_[5] == 0, "slot, way %d: blocked", way);
    }
  }

  // Whatever would still come with zeros: not a frame, and not on air.
  wipe();
  Bridge b(with_yaml(K1));
  b.run(1000);
  g_log().clear();
  {
    FastconController::SendKeyScope scope(&b.c, &ZERO);
    b.c.queueCommand(5, b.c.lamp_frame(5, {0xff}), true);
    b.c.queueCommand(5, b.c.diag_long_frame_(b.c.diag_body_(5, Bytes(18, 0))), true);
  }
  CHECK(b.c.is_queue_empty() && log_count("A command refused: its key is 00000000") == 1, "the last check looks at the frame's own key");
  CHECK(b.c.start_advertising_({}), "dropped, not tried again");
  b.run(1000);
  CHECK(air.empty(), "nothing on air");
}

// Add a lamp with no flash: no request without a key, and the lamp gets the key that came later.
static void test_pairing_mode() {
  wipe();
  Bridge::Config cfg;
  cfg.mode = 1;
  {
    Bridge b(cfg);
    b.run(120000);
    CHECK(air.empty() && b.offering && b.offers.state == "ask|", "no search without a key: %s", b.offers.state.c_str());
    CHECK(!in_log(NO_KEY), "and nothing about it in the log");
    b.c.listen(60);
    b.hear({0x4e, 0x33, 0x7b, 0xc4, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12});
    b.hear(Bridge::heartbeat(5, ZERO));
    b.run(1000);
    const Bytes zeros = Bridge::heartbeat(5, ZERO);
    uint8_t payload[18];
    CHECK(!b.c.heartbeat_decrypt_(zeros.data(), zeros.size(), payload, nullptr), "no heartbeat is read with a key of zeros");
    b.c.stop_pairing();
    CHECK(air.empty() && !b.c.light_known_(5), "frames under a key of zeros mean nothing");
    b.c.set_key(1, K1_HEX, false);
    b.run(60000);
    CHECK(b.offers.state.find(LAMP_HEX) != std::string::npos, "found after the key: %s", b.offers.state.c_str());
    CHECK(b.m.accept(LAMP_HEX, 6, "Porch"), "accept");
    b.run(10000);
    CHECK(b.number == 6 && b.joins_with == K1, "joined with the new key as %d", b.number);
    b.run(20000);
  }
  Bridge b(cfg);
  CHECK(b.slots.lamps_.size() == 1 && b.slots.lamps_[0].light_id == 6 && b.c.light_kvno(6) == 1 && b.numbers() == "active=1 keys=1",
        "after the restart its light is there");
  int shown = 0;
  for (auto &l : b.lights) shown += !l->is_internal();
  CHECK(shown == 1, "%d lights", shown);
}

// The lamp slots restart the bridge for the new light: the rest of the automatic run goes on after that.
static void test_automatic_over_the_restart() {
  wipe();
  Bridge::Config cfg;
  cfg.yaml = &K1;
  cfg.mode = 1;
  int32_t left;
  {
    Bridge b(cfg);
    b.m.set_mode("auto");
    for (int i = 0; i < 600 && App.reboots == 0; i++) b.run(100);
    left = b.m.seconds_left();
    CHECK(App.reboots == 1 && b.number != 0 && left > 240, "restarted with %d s left", (int) left);
  }
  Bridge b(cfg);
  CHECK(b.m.mode_text() == "timed:ask" && b.m.seconds_left() <= left - 5 && b.m.seconds_left() >= left - 7, "goes on with %d s", (int) b.m.seconds_left());
}

// A lamp known to have a slot before there is a key: nothing is sent, and its light goes back.
static void test_slot_without_key() {
  wipe();
  { Bridge b; CHECK(b.slots.add_lamp(9, "Shed", "rgbw", 0), "listed: '%s'", b.slot_status.state.c_str()); b.run(20000); }
  Bridge b;
  b.run(2000);
  light::LightState *s = nullptr;
  FastconLight *out = nullptr;
  for (size_t i = 0; i < b.lights.size(); i++) if (!b.lights[i]->is_internal()) { s = b.lights[i].get(); out = b.outs[i].get(); }
  CHECK(s != nullptr, "its light");
  if (s == nullptr) return;
  s->current_values = GREEN;
  out->write_state(s);
  s->current_values = RED;
  out->write_state(s);
  CHECK(same_light(s->current_values, GREEN), "goes back");
  b.run(20000);
  CHECK(air.empty(), "nothing on air");
}

// Questions after the start, readback and lamp clocks begin when there is a key.
static void test_background_work() {
  wipe();
  Bridge::Config cfg;
  cfg.options = [](FastconController &c) {
    c.set_ask_after_start(true);
    c.set_readback(5000, 60000);
    c.set_delivery(true);
    c.clock_keep(true, 0);
  };
  Bridge b(cfg);
  b.offering = false;
  ClockTime t{};
  t.year = 2026; t.month = 12; t.day = 24; t.weekday = 4; t.hour = 4;
  b.c.clock_keeper_.synced(1000);
  for (int i = 0; i < 40; i++) { b.run(30000); CHECK(!b.c.clock_tick(1000 + 30 * i, 0, t), "clock"); }
  CHECK(air.empty(), "20 minutes: %zu frames", air.size());
  CHECK(!in_log(NO_KEY), "and nothing about it in the log");
  b.c.set_key(1, K1_HEX, false);
  CHECK(b.c.clock_tick(2300, 0, t), "the clock is due at once");
  b.run(5000);
  const int first = frames_under(K1);
  CHECK(first > 0 && first == static_cast<int>(air.size()), "sent under the key");
  b.run(20 * 60000);
  int questions = 0;
  for (const auto &f : air) questions += body_of(f).lng;
  CHECK(questions > 0 && frames_under(ZERO) == 0, "and the lamps are asked: %d", questions);
}

// Every slot is taken. And the name that comes with the pairing is the name of the light.
static void test_full_slots_and_names() {
  for (const bool full : {true, false}) {
    for (const bool by_offer : {true, false}) {
      wipe();
      Bridge::Config cfg;
      cfg.mode = by_offer ? 1 : 0;
      {
        Bridge b(cfg);
        b.c.set_key(1, K1_HEX, true);
        b.offering = false;
        for (int i = 0; i < (full ? 4 : 3); i++) CHECK(b.slots.add_lamp(50 + i, "Lamp " + std::to_string(i), "rgbw", 0), "slot %d", i);
        b.run(20000);
      }
      air.clear();
      Bridge b(cfg);
      if (by_offer) {
        b.run(60000);
        CHECK(b.m.accept(LAMP_HEX, 6, "Porch"), "accept");
        b.run(3000 + FastconPairingMode::SLOT_WAIT_MS);
        CHECK(b.paired == (full ? "paired:no_slot" : "paired:"), "event '%s'", b.paired.c_str());
      } else {
        CHECK(b.slots.pair_lamp(6, "Porch", LAMP_HEX, 60, false) == !full, "fastcon_slot_pair");
        esp_ble_gap_cb_param_t p{};
        b.c.gap_event_handler(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, &p);
      }
      b.run(2000);
      CHECK(b.number == (full && !by_offer ? 0 : 6), "paired as %d", b.number);
      if (full) {
        CHECK(b.slot_status.state.find("all 4 lamp slots are in use") != std::string::npos, "'%s'", b.slot_status.state.c_str());
        CHECK(b.slots.lamps_.size() == 4, "nothing added");
        if (!by_offer) CHECK(air.empty(), "nothing sent");
      } else {
        CHECK(b.slots.lamps_.size() == 4 && b.slots.lamps_[3].light_id == 6 && b.slots.lamps_[3].name == "Porch", "with its name");
        b.run(20000);
        Bridge again(cfg);
        bool named = false;
        for (size_t i = 0; i < again.lights.size(); i++) named = named || (!again.lights[i]->is_internal() && std::string(again.devices[i]->get_name()) == "Porch");
        CHECK(named, "its light is Porch after the restart");
      }
    }
  }
}

int main() {
  test_zero_key_in_flash();
  test_actions_are_refused();
  test_lights_keep_their_state();
  test_first_key();
  test_first_key_of_the_app();
  test_full_slots_and_names();
  test_yaml_key_comes_and_goes();
  test_damaged_ring();
  test_pairing_mode();
  test_automatic_over_the_restart();
  test_slot_without_key();
  test_background_work();
  if (failures) printf("%d FAILURE(S)\n", failures);
  else printf("no_key: ALL OK\n");
  return failures ? 1 : 0;
}
