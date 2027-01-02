// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Lamp slots: the saved lamp list, which lamps get a light and under which identity, the actions and what they refuse,
// pairing, and that nothing of it sends a command.
#include <cstdio>
#include <memory>
#include <string>
#include <vector>
#include "esphome/components/ota/ota_backend.h"
#include "esphome/core/application.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"
#include "fastcon_lamp_slots.h"
#include "protocol.h"

namespace esphome { uint32_t g_now = 1000; }
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;

static size_t adverts = 0;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *, uint32_t) { return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { adverts++; return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, #cond); failures++; } } while (0)

using Did = std::array<uint8_t, 6>;
static const Did A = {0xaa, 0, 0, 0, 0, 1}, B = {0xbb, 0, 0, 0, 0, 2}, C = {0xcc, 0, 0, 0, 0, 3};
static const char *const A_HEX = "aa0000000001", *const B_HEX = "BB0000000002";
static const uint16_t RGBW = 43169, RGBCW = 43050, UNKNOWN = 1;
static const uint32_t COPY1 = 0x736c7431, COPY2 = 0x736c7432;  // where the two copies are in flash

// One run of the firmware, as the generated code sets it up: every slot has a hidden light and a device in ESPHome's lists,
// all lights with the same key. A new one is a restart.
struct Bridge {
  struct Out : FastconLight {
    using FastconLight::color_interlock_; using FastconLight::kind_; using FastconLight::light_id_;
    using FastconLight::state_from_replies_; using FastconLight::supports_cwww_;
  };
  FastconController c;
  FastconLampSlots slots;
  text_sensor::TextSensor status, pairing;
  std::vector<std::unique_ptr<Out>> outs;
  std::vector<std::unique_ptr<SlotLightState>> lights;
  std::vector<std::unique_ptr<Device>> devices;
  Device yaml_device;

  struct Config {
    size_t count{4};
    std::array<uint8_t, 4> key{0x11, 0x22, 0x33, 0x44};  // mesh_key and mesh_key_kvno
    uint8_t kvno{1};
    std::vector<int> yaml{};                             // light IDs with a light in the YAML
    std::vector<std::pair<uint8_t, LampKind>> group{};   // lamps of a group light and its type
    bool yaml_device{false};
    bool replies{false};
    size_t missing{0};                                   // this many slot lights are not in ESPHome's list
    std::vector<std::pair<uint32_t, uint32_t>> other{};  // other lights of the firmware: device ID, key
    LampRouter *router{nullptr};                         // a second bridge
    std::function<void(SlotLightState &)> saved{};       // what ESPHome finds in flash for a lamp's light
  };
  std::vector<std::unique_ptr<light::LightState>> other_lights;
  std::vector<std::unique_ptr<Device>> other_devices;
  explicit Bridge(const Config &cfg) {
    App.reset();
    c.set_mesh_key(cfg.key);
    c.set_mesh_key_kvno(cfg.kvno);
    c.set_repeats(1);
    c.set_pairing_sensor(&pairing);
    c.set_lamp_router(cfg.router);
    if (cfg.yaml_device) {
      yaml_device.set_device_id(77);
      yaml_device.set_name("Shed");
      App.devices.push_back(&yaml_device);
    }
    for (auto &o : cfg.other) {
      other_devices.emplace_back(new Device);
      other_devices.back()->set_device_id(o.first);
      other_lights.emplace_back(new light::LightState);
      other_lights.back()->device = other_devices.back().get();
      other_lights.back()->key = o.second;
      other_lights.back()->internal = true;
      App.lights.push_back(other_lights.back().get());
    }
    slots.set_controller(&c);
    slots.set_status_sensor(&status);
    if (cfg.replies) slots.set_state_from_replies(1234);
    for (size_t i = 0; i < cfg.count; i++) {
      outs.emplace_back(new Out);
      lights.emplace_back(new SlotLightState);
      devices.emplace_back(new Device);
      devices[i]->set_device_id(9000 + i);
      devices[i]->set_name("Lamp slot");
      lights[i]->device = devices[i].get();
      lights[i]->name = "Light";
      lights[i]->key = 5555;
      lights[i]->internal = true;
      App.devices.push_back(devices[i].get());
      if (i >= cfg.missing) App.lights.push_back(lights[i].get());
      slots.add_slot(outs[i].get(), lights[i].get(), devices[i].get());
    }
    for (int id : cfg.yaml) c.add_light_entity(id);
    for (auto &g : cfg.group) slots.add_group_lamp(g.first, static_cast<uint8_t>(g.second));
    slots.begin();
    for (size_t i = 0; i < cfg.count; i++) {
      outs[i]->setup_state(lights[i].get());
      if (cfg.saved && !lights[i]->is_internal()) cfg.saved(*lights[i]);
      lights[i]->setup();
      outs[i]->setup();
    }
    c.setup();
    slots.setup();
  }
  Bridge() : Bridge(Config{}) {}
  void run(int ms) {
    for (int i = 0; i < ms; i += 10) { g_now += 10; c.loop(); slots.loop(); }
  }
  bool save() { run(20); return g_flash_pending().empty(); }
  // The lights Home Assistant is told about.
  std::vector<light::LightState *> shown() const {
    std::vector<light::LightState *> v;
    for (auto *l : App.lights)
      if (!l->is_internal()) v.push_back(l);
    return v;
  }
  // What Home Assistant builds the unique ID from, by the name it shows: "<device id>/<key>/<light name>".
  std::string identity(const std::string &device) const {
    for (auto *l : shown())
      if (l->device->get_name() == device)
        return std::to_string(l->get_device_id()) + "/" + std::to_string(l->key) + "/" + l->name;
    return "";
  }
  Out *out(const std::string &device) const {
    for (size_t i = 0; i < lights.size(); i++)
      if (devices[i]->get_name() == device && !lights[i]->is_internal()) return outs[i].get();
    return nullptr;
  }
  bool said(const std::string &text) const { return status.state.find(text) != std::string::npos; }
};

static void wipe() { g_flash().clear(); g_flash_pending().clear(); }

static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &frame) {
  esp32_ble::BLEScanResult r{};
  std::vector<uint8_t> adv = {0x02, 0x01, 0x06, static_cast<uint8_t>(frame.size() + 3), 0xff, 0xf0, 0xff};
  adv.insert(adv.end(), frame.begin(), frame.end());
  std::copy(adv.begin(), adv.end(), r.ble_adv);
  r.adv_data_len = adv.size();
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  return r;
}
// The lamp answers the discovery request, and after the bridge's offer its first heartbeat as `id`.
static void lamp_answers(Bridge &b, const Did &did, uint16_t type) {
  std::vector<uint8_t> f = {0x10, 0x05, 0x00, 0x00};
  f.insert(f.end(), did.begin(), did.end());
  f.insert(f.end(), {static_cast<uint8_t>(type), static_cast<uint8_t>(type >> 8), 0xa1, 0xb2, 0xc3, 0xd4});
  for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
  b.c.gap_scan_event_handler(advert(f));
  b.run(20);
}
static void lamp_joins(Bridge &b, uint8_t id, std::array<uint8_t, 4> key = {0x11, 0x22, 0x33, 0x44}) {
  const std::vector<uint8_t> p = {0x04, id, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0};
  std::vector<uint8_t> f = {0x30, 0x09, 0x44, 0};
  uint8_t sum = f[0] + f[1] + f[2];
  for (auto x : p) sum += x;
  f[3] = sum;
  for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
  for (size_t i = 0; i < p.size(); i++) f.push_back(p[i] ^ key[i & 3]);
  b.c.gap_scan_event_handler(advert(f));
  b.run(20);
}
static void scan_ready(Bridge &b) {
  esp_ble_gap_cb_param_t p{};
  b.c.gap_event_handler(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, &p);
}
// The whole pairing with the plain action, as before lamp slots.
static void pair(Bridge &b, uint8_t id, const char *hex, const Did &did, uint16_t type, bool force = false) {
  b.c.stop_pairing();
  b.c.pair_device(id, 60, hex, force);
  scan_ready(b);
  lamp_answers(b, did, type);
  lamp_joins(b, id);
}

static void test_empty() {
  wipe();
  Bridge b;
  CHECK(b.shown().empty());        // no lamp, no light in Home Assistant
  CHECK(App.devices.size() == 4);   // every place is filled, else Home Assistant gets a nameless device 0
  for (auto *d : App.devices) CHECK(d->get_device_id() != 0 && std::string(d->get_name()) == "No added lamps");
  CHECK(b.status.state == "0/4");
  // An empty slot never sends: light ID 0 would be every lamp.
  adverts = 0;
  light::LightState s;
  b.outs[0]->set_controller(&b.c);
  s.current_values.on = true;
  b.outs[0]->write_state(&s);
  b.outs[0]->write_state(&s);
  b.run(500);
  CHECK(adverts == 0);
  CHECK(!b.lights[0]->save_enabled && b.lights[0]->is_internal());
  CHECK(g_flash().count(COPY1) == 0 && g_flash().count(COPY2) == 0 && App.reboots == 0);

  // With a device of the user's own, that one fills the places.
  Bridge own({.count = 2, .yaml = {}, .group = {}, .yaml_device = true, .replies = false});
  CHECK(App.devices.size() == 3 && App.devices[1]->get_device_id() == 77 && App.devices[2]->get_device_id() == 77);
}

static void test_add_and_restart() {
  wipe();
  adverts = 0;
  {
    Bridge b;
    CHECK(b.slots.add_lamp(5, "  Porch light ", "rgbw", 0));
    CHECK(b.shown().empty());  // only after the restart
    b.run(4900);
    CHECK(App.reboots == 0);
    CHECK(b.slots.add_lamp(6, "Tür Süd", "rgbcw", 0));  // several changes, one restart
    b.run(4900);
    CHECK(App.reboots == 0);
    b.run(200);
    CHECK(App.reboots == 1);
    b.run(60000);
    CHECK(App.reboots == 1);
  }
  Bridge b({.count = 4, .yaml = {}, .group = {}, .yaml_device = false, .replies = true});
  CHECK(b.shown().size() == 2 && App.devices.size() == 4);
  CHECK(b.slots.lamps()[0].name == "Porch light");
  CHECK(App.devices[0]->get_name() == std::string("Porch"));  // Home Assistant shows "Porch Light"
  CHECK(App.devices[1]->get_name() == std::string("Tür Süd"));
  CHECK(b.shown()[0]->name == "Light" && b.shown()[0]->get_device_id() != 0);
  CHECK(b.shown()[0]->key != b.shown()[1]->key);  // Home Assistant's states go by the key
  CHECK((b.shown()[0]->key ^ b.shown()[0]->get_device_id()) !=
        (b.shown()[1]->key ^ b.shown()[1]->get_device_id()));  // ESPHome's saved states go by this
  CHECK(App.devices[2]->get_device_id() == b.shown()[0]->get_device_id() && App.devices[3]->get_name() == std::string("Porch"));
  auto *o = b.out("Porch");
  CHECK(o && o->light_id_ == 5 && o->color_interlock_ && !o->supports_cwww_ && o->kind_ == 0 && o->state_from_replies_);
  o = b.out("Tür Süd");
  CHECK(o && o->light_id_ == 6 && !o->color_interlock_ && o->supports_cwww_ && !o->state_from_replies_);
  CHECK(b.c.has_light_entity(5) && b.c.has_light_entity(6) && !b.c.has_light_entity(7));
  CHECK(b.status.state == "2/4");
  b.run(60000);
  CHECK(App.reboots == 0);  // no restart loop
  CHECK(adverts == 0);      // nothing was sent to any lamp

  // Its light commands that one lamp.
  b.shown()[0]->current_values.on = true;
  b.out("Porch")->write_state(b.shown()[0]);  // the first one is the restored state: not sent
  b.run(500);
  CHECK(adverts == 0);
  b.out("Porch")->write_state(b.shown()[0]);
  b.run(500);
  CHECK(adverts > 0);
}

static void test_types() {
  wipe();
  {
    Bridge b;
    CHECK(b.slots.add_lamp(1, "a", "rgb", 0) && b.slots.add_lamp(2, "b", "cct", 0) && b.slots.add_lamp(3, "c", "dimmable", 0));
    b.save();
  }
  Bridge b;
  CHECK(b.out("a")->kind_ == 0 && !b.out("a")->color_interlock_ && !b.out("a")->supports_cwww_);
  CHECK(b.out("b")->kind_ == 1 && b.out("c")->kind_ == 2);
  CHECK(!b.slots.set_lamp_type(1, "RGB") && !b.slots.set_lamp_type(9, "rgb"));
  CHECK(b.slots.set_lamp_type(1, "rgbw"));
  const std::string before = b.identity("a");
  b.save();
  Bridge b2;
  CHECK(b2.out("a")->color_interlock_ && b2.identity("a") == before);
}

static void test_identity() {
  wipe();
  std::string one, two, three;
  {
    Bridge b;
    b.slots.add_lamp(1, "One", "rgbw", 0); b.slots.add_lamp(2, "Two", "rgbw", 0); b.slots.add_lamp(3, "Three", "rgbw", 0);
    b.save();
  }
  {
    Bridge b;
    one = b.identity("One"); two = b.identity("Two"); three = b.identity("Three");
    CHECK(one != two && two != three && one != three && !one.empty() && !two.empty() && !three.empty());
    // Rename, and remove a lamp before it in the list.
    CHECK(b.slots.rename_lamp(3, "Gate") && b.slots.remove_lamp(1));
    CHECK(b.save());
  }
  {
    // Another firmware: more slots, and a light in the YAML.
    Bridge b({.count = 6, .yaml = {40}, .group = {}, .yaml_device = false, .replies = false});
    CHECK(b.shown().size() == 2 && b.identity("Two") == two && b.identity("Gate") == three);
    // The freed place, light ID and name: a new lamp all the same.
    CHECK(b.slots.add_lamp(1, "One", "rgbw", 0));
    b.save();
  }
  Bridge b;
  CHECK(!b.identity("One").empty() && b.identity("One") != one);
  CHECK(b.identity("Two") == two && b.identity("Gate") == three);
  // A random number that is in use is not taken.
  const uint32_t used = b.slots.lamps()[0].uid;
  g_random() = {0, used, 4242};
  CHECK(b.slots.add_lamp(9, "Nine", "rgbw", 0) && b.slots.lamps().back().uid == 4242);
  g_random().clear();
}

static void test_refusals() {
  wipe();
  Bridge b({.count = 2, .yaml = {10}, .group = {{20, LampKind::RGBW}, {21, LampKind::RGBW}}, .yaml_device = false, .replies = false});
  auto &s = b.slots;
  for (int id : {-1, 0, 256, 1000}) CHECK(!s.add_lamp(id, "x", "rgbw", 0) && b.said("1 to 255"));
  CHECK(!s.add_lamp(10, "x", "rgbw", 0) && b.said("YAML"));
  CHECK(!s.add_lamp(20, "x", "rgb", 0) && b.said("group light"));
  CHECK(!s.add_lamp(1, "x", "", 0) && !s.add_lamp(1, "x", "white", 0));
  CHECK(!s.add_lamp(1, "x", "rgbw", 9) && b.said("key 9 is not stored"));
  CHECK(!s.add_lamp(1, "x", "rgbw", -1) && !s.add_lamp(1, "x", "rgbw", 257));
  const std::string bad[] = {"", "   ", "a\nb", std::string("a\0b", 3), "a\x7f", "\xc2\x85", "\xc3", "\xff", "\xc0\xaf",
                             "\xed\xa0\x80", "\xf5\x80\x80\x80", std::string(41, 'x')};
  for (const auto &name : bad) CHECK(!s.add_lamp(1, name, "rgbw", 0) && b.said("the name"));
  CHECK(s.lamps().empty() && !b.said("added"));
  CHECK(s.add_lamp(20, std::string(40, 'x'), "rgbw", 0));
  CHECK(!s.add_lamp(20, "y", "rgbw", 0) && !s.add_lamp(1, std::string(40, 'X'), "rgbw", 0));
  CHECK(!s.set_lamp_type(20, "rgb"));
  CHECK(s.add_lamp(1, "Porch", "rgbw", 0));
  CHECK(!s.rename_lamp(20, "porch light") && b.said("another lamp has this name"));  // both would be "Porch Light"
  CHECK(s.rename_lamp(1, "Porch light"));
  CHECK(!s.add_lamp(2, "y", "rgbw", 0) && b.said("all 2 lamp slots are in use"));
  CHECK(!s.pair_lamp(2, "y", A_HEX, 60, false) && b.said("in use"));
  CHECK(!s.rename_lamp(7, "y") && !s.remove_lamp(7) && !s.remove_lamp(0));
  CHECK(s.lamps().size() == 2);
  CHECK(s.remove_lamp(1));
  CHECK(!s.pair_lamp(10, "y", A_HEX, 60, true) && b.said("YAML"));
  CHECK(!s.pair_lamp(20, "y", A_HEX, 60, true) && b.said("remove it first"));
  CHECK(!s.pair_lamp(0, "y", A_HEX, 60, true) && !s.pair_lamp(256, "y", A_HEX, 60, true));
  for (const char *d : {"", "aa", "aa000000000g", "000000000000", "aa0000000001,bb0000000002"})
    CHECK(!s.pair_lamp(2, "y", d, 60, true) && b.said("12 hex digits"));
  CHECK(!s.pair_lamp(2, "", A_HEX, 60, true));
  CHECK(!b.c.is_pairing());
}

// The bridge that was chosen for a lamp is kept with its number. A removed lamp takes it along: the number may get another lamp.
static void test_send_from() {
  wipe();
  auto start = [](LampRouter &router) {
    Bridge::Config cfg;
    cfg.router = &router;
    return cfg;
  };
  {
    LampRouter router;
    Bridge b(start(router));
    CHECK(b.slots.add_lamp(5, "Porch", "rgbw", 0) && b.slots.add_lamp(6, "Gate", "rgbw", 0));
    CHECK(b.save());
  }
  {
    LampRouter router;
    Bridge b(start(router));
    b.c.send_from(5, "other");
    b.c.send_from(6, "other");
    CHECK(router.elsewhere(5) && router.elsewhere(6));
    b.c.on_shutdown();
  }
  {
    LampRouter router;
    Bridge b(start(router));
    CHECK(router.elsewhere(5) && router.elsewhere(6));
    CHECK(b.slots.remove_lamp(5) && !router.elsewhere(5) && router.elsewhere(6));  // at once, not only when it is added again
    CHECK(b.slots.add_lamp(5, "New", "rgbw", 0));
    CHECK(b.save());
  }  // and no shutdown: the power fails right after the list was written
  LampRouter router;
  Bridge b(start(router));
  CHECK(b.shown().size() == 2 && !router.elsewhere(5) && router.elsewhere(6));
}

// The same when pairing gives a lamp a number: the choice goes with the lamp, and nobody finds one of another lamp.
static void test_send_from_and_pairing() {
  std::unique_ptr<LampRouter> router;
  Bridge::Config cfg;
  auto start = [&] {
    router.reset(new LampRouter);
    cfg.router = router.get();
    return std::unique_ptr<Bridge>(new Bridge(cfg));
  };
  auto stored = [](int id) { for (auto &f : g_flash()) if (f.second.size() == 260) return (int) f.second[4 + id]; return -1; };
  // A bridge with lamp A on 5 and B on 6, and the choice "other" for one of them.
  auto with = [&](int chosen) {
    wipe();
    auto b = start();
    pair(*b, 5, A_HEX, A, RGBW);
    pair(*b, 6, B_HEX, B, RGBW);
    CHECK(b->save());
    b = start();
    b->c.send_from(chosen, "other");
    CHECK(router->elsewhere(chosen));
    return b;
  };
  auto restart = [&](std::unique_ptr<Bridge> &b) {
    CHECK(b->save());
    b->c.on_shutdown();
    b = start();
  };
  {  // another lamp takes the number: the default at once, and after a restart
    auto b = with(6);
    pair(*b, 6, "cc0000000003", C, RGBW, true);
    CHECK(b->slots.lamps().size() == 2 && b->slots.lamps()[1].did == C && !router->elsewhere(6));
    restart(b);
    CHECK(router->has(6) && !router->elsewhere(6));
  }
  {  // a lamp moves to a free number and takes its choice along; the next one on its old number starts without
    auto b = with(6);
    pair(*b, 9, B_HEX, B, RGBW);
    CHECK(!router->elsewhere(6));  // no light with that number yet
    CHECK(b->save() && stored(9) == 2 && stored(6) == 0);  // written together with the list
    restart(b);
    CHECK(router->elsewhere(9) && stored(9) == 2 && stored(6) == 0);
    pair(*b, 6, "cc0000000003", C, RGBW);
    restart(b);
    CHECK(router->has(6) && !router->elsewhere(6) && router->elsewhere(9));
  }
  for (int chosen : {5, 6}) {  // a lamp of the list takes the number of another one: its own choice counts
    auto b = with(chosen);
    pair(*b, 6, A_HEX, A, RGBW, true);
    CHECK(b->slots.lamps().size() == 1 && router->elsewhere(6) == (chosen == 5) && !router->elsewhere(5));
    restart(b);
    CHECK(router->elsewhere(6) == (chosen == 5) && stored(5) == 0);
  }
  {  // the number is taken, but the new lamp gets no light
    auto b = with(6);
    b->slots.add_group_lamp(6, static_cast<uint8_t>(LampKind::RGBW));
    pair(*b, 6, "cc0000000003", C, RGBCW, true);
    CHECK(b->slots.lamps().size() == 1 && b->said("light 6"));
    b->c.on_shutdown();
    CHECK(stored(6) == 0);
  }
  {  // left from a light that was in the YAML
    auto b = with(5);
    b->c.on_shutdown();
    for (auto &f : g_flash())
      if (f.second.size() == 260) f.second[4 + 8] = f.second[4 + 9] = CHOICE_OTHER;
    b = start();
    CHECK(b->slots.add_lamp(8, "New", "rgbw", 0));
    pair(*b, 9, "cc0000000003", C, RGBW);
    restart(b);
    CHECK(router->has(8) && !router->elsewhere(8) && router->has(9) && !router->elsewhere(9) && router->elsewhere(5));
  }
}

static void test_full_list_length() {
  wipe();
  Bridge::Config cfg;
  cfg.count = 32;
  {
    Bridge b(cfg);
    for (int i = 1; i <= 32; i++) CHECK(b.slots.add_lamp(i, "Name " + std::to_string(i) + std::string(30, 'n'), "rgbw", 0));
    CHECK(!b.slots.add_lamp(33, "x", "rgbw", 0));
    CHECK(b.save());
  }
  {
    Bridge b(cfg);
    CHECK(b.shown().size() == 32 && App.devices.size() == 32);
  }
  // Fewer slots than lamps: the first ones keep their lights, the others stay in the list.
  cfg.count = 3;
  {
    Bridge b(cfg);
    CHECK(b.shown().size() == 3 && App.devices.size() == 3 && b.slots.lamps().size() == 32 && b.said("more lamps than"));
    CHECK(b.slots.remove_lamp(1));
    CHECK(b.save());
  }
  Bridge b(cfg);
  CHECK(b.shown().size() == 3 && b.slots.lamps().size() == 31);
}

static void test_flash() {
  wipe();
  Bridge::Config cfg;
  const int saves = g_flash_saves();
  std::map<uint32_t, std::vector<uint8_t>> first, second;
  {
    Bridge b;
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.save();
    first = g_flash();
    b.slots.add_lamp(2, "Two", "rgbw", 0);
    b.save();
    second = g_flash();
    CHECK(second.count(COPY1) == 1 && second.count(COPY2) == 1);
    const int n = g_flash_saves();
    b.run(120000);
    CHECK(g_flash_saves() == n);  // nothing changed, nothing written
    CHECK(b.slots.rename_lamp(2, "Two") && b.slots.set_lamp_type(2, "rgbw"));  // already so
    b.run(1000);
    CHECK(g_flash_saves() == n);
  }
  CHECK(g_flash_saves() - saves == 2);
  { Bridge b; CHECK(b.slots.lamps().size() == 2); }  // the newer copy
  const uint32_t newer = COPY2, older = COPY1;
  CHECK(first[older] == second[older]);  // the second write left the first copy alone
  // Any single damaged byte of the newer copy: the older list, never a wrong one.
  for (size_t i = 0; i < second[newer].size(); i += 7) {
    g_flash() = second;
    g_flash()[newer][i] ^= 0x10;
    Bridge b;
    CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].name == "One" && !b.said("damaged"));
  }
  // Then the damaged copy is the one written next.
  {
    Bridge b;
    b.slots.add_lamp(3, "Three", "rgbw", 0);
    b.save();
    CHECK(g_flash()[older] == second[older]);
  }
  { Bridge b; CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[1].name == "Three"); }
  // Both damaged, or cut short: empty, and it says so.
  g_flash()[newer][20] ^= 1;
  g_flash()[older][20] ^= 1;
  { Bridge b; CHECK(b.slots.lamps().empty() && b.said("damaged") && App.devices.size() == 4); }
  g_flash()[newer].resize(100);
  g_flash()[older].clear();
  { Bridge b; CHECK(b.slots.lamps().empty()); }

  // The flash takes no write: it tries again, and restarts only when the list is saved.
  wipe();
  {
    Bridge b;
    g_flash_fail() = true;
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.run(60000);
    CHECK(App.reboots == 0 && b.said("could not be saved"));
    g_flash_fail() = false;
    g_sync_fail() = true;
    b.run(60000);
    CHECK(App.reboots == 0);
    g_sync_fail() = false;
    b.run(10100);
    CHECK(App.reboots == 1 && g_flash().size() >= 1);
  }
  Bridge b;
  CHECK(b.slots.lamps().size() == 1);
}

// A list with a right checksum and wrong contents (a bug, another firmware): the entries that make no sense are left out.
static uint32_t crc32(const std::vector<uint8_t> &d, size_t len) {
  uint32_t crc = 0xffffffff;
  for (size_t i = 0; i < len; i++) {
    crc ^= d[i];
    for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
  }
  return ~crc;
}
static void test_load_checks() {
  wipe();
  {
    Bridge b;
    b.slots.add_lamp(1, "One", "rgbw", 0); b.slots.add_lamp(2, "Two", "rgbw", 0);
    b.save();
  }
  const auto good = g_flash();
  const uint32_t copy = good.count(COPY1) ? COPY1 : COPY2;
  auto edit = [&](size_t lamp, size_t at, uint8_t v) {
    g_flash() = good;
    auto &d = g_flash()[copy];
    d[8 + 56 * lamp + at] = v;
    const uint32_t crc = crc32(d, d.size() - 4);
    memcpy(&d[d.size() - 4], &crc, 4);
  };
  edit(1, 14, 'S'); { Bridge b; CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[1].name == "Swo"); }  // offsets right
  edit(1, 4, 0); { Bridge b; CHECK(b.slots.lamps().size() == 1); }   // light ID 0: every lamp
  edit(1, 4, 1); { Bridge b; CHECK(b.slots.lamps().size() == 1); }   // twice the same light ID
  edit(1, 6, 5); { Bridge b; CHECK(b.slots.lamps().size() == 1); }   // no such type
  edit(1, 14, 7); { Bridge b; CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[1].name == "Lamp 2"); }  // bad name
  for (size_t i = 0; i < 4; i++) {  // the same uid
    edit(1, i, 0);
    if (i == 0) { auto &d = g_flash()[copy]; std::copy(d.begin() + 8, d.begin() + 12, d.begin() + 8 + 56);
      const uint32_t crc = crc32(d, d.size() - 4); memcpy(&d[d.size() - 4], &crc, 4);
      Bridge b; CHECK(b.slots.lamps().size() == 1); }
  }
  g_flash() = good;
  g_flash()[copy][1] = 33;  // more lamps than the list has room for
  { auto &d = g_flash()[copy]; const uint32_t crc = crc32(d, d.size() - 4); memcpy(&d[d.size() - 4], &crc, 4); }
  Bridge b;
  CHECK(b.slots.lamps().empty() && b.said("damaged"));
}

static void test_config_wins() {
  wipe();
  std::string id;
  {
    Bridge b;
    b.slots.add_lamp(5, "Five", "rgbw", 0); b.slots.add_lamp(6, "Six", "rgbw", 0);
    b.save();
  }
  { Bridge b; id = b.identity("Five"); }
  {
    Bridge b({.count = 4, .yaml = {5}, .group = {{6, LampKind::RGB}}, .yaml_device = false, .replies = false});
    CHECK(b.shown().empty() && b.slots.lamps().size() == 2 && b.said("has no slot light"));
    CHECK(!b.slots.light_id_taken(7, {}));
  }
  Bridge b;
  CHECK(b.identity("Five") == id && b.shown().size() == 2);  // out of the YAML again: the same entity
}

static void test_pairing() {
  wipe();
  std::string id;
  {
    // The plain action: the lamp fills a slot under a name to change later.
    Bridge b;
    pair(b, 7, A_HEX, A, RGBW);
    CHECK(b.pairing.state.find("7,aa0000000001,43169,ok") != std::string::npos);
    CHECK(b.slots.lamps().size() == 1);
    const auto l = b.slots.lamps().at(0);
    CHECK(l.light_id == 7 && l.name == "Lamp 7" && l.kind == LampKind::RGBW && l.did == A && l.kvno == 1);
    CHECK(b.c.lamp_slot_of(A) != nullptr && b.c.lamp_slot_of(A)->light_id == 7);
    CHECK(b.c.is_pairing());
    b.run(5200);
    CHECK(App.reboots == 1);  // does not wait for the end of a session that has nothing left to do
  }
  {
    // With its name. The restart waits while the lamp is awaited.
    Bridge b;
    id = b.identity("Lamp 7");
    CHECK(!id.empty());
    CHECK(b.slots.rename_lamp(7, "Seven"));
    CHECK(b.slots.pair_lamp(8, "Hedge light", B_HEX, 60, false));
    CHECK(!b.slots.pair_lamp(9, "Other", "cc0000000003", 60, false) && b.said("already pairing"));
    scan_ready(b);
    b.run(20000);
    CHECK(App.reboots == 0);
    lamp_answers(b, C, RGBW);  // not the lamp asked for
    lamp_answers(b, B, UNKNOWN);
    b.run(10000);
    CHECK(App.reboots == 0 && b.slots.lamps().size() == 1);
    lamp_joins(b, 8);
    CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[1].name == "Hedge light");
    CHECK(b.slots.lamps()[1].kind == LampKind::DIMMABLE && b.said("type 1 is not known"));
    CHECK(!b.said(B_HEX));
    b.run(5200);
    CHECK(App.reboots == 1);
  }
  {
    Bridge b;
    CHECK(b.identity("Seven") == id && !b.identity("Hedge").empty());
    // The same lamp under another light ID: the same entity, and its name.
    pair(b, 17, A_HEX, A, RGBW);
    CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[0].light_id == 17 && b.slots.lamps()[0].name == "Seven");
    b.save();
  }
  {
    Bridge b;
    CHECK(b.identity("Seven") == id);
    // Another lamp on a light ID in use: refused, and with force a new entity and no old name.
    pair(b, 17, "cc0000000003", C, RGBW);
    CHECK(!b.c.is_pairing() && b.slots.lamps().size() == 2 && b.slots.lamps()[0].did == A);
    pair(b, 17, "cc0000000003", C, RGBW, true);
    CHECK(b.slots.lamps().size() == 2 && b.slots.lamps()[1].did == C && b.slots.lamps()[1].name == "Lamp 17");
    b.save();
  }
  {
    Bridge b;
    CHECK(b.identity("Seven").empty() && b.identity("Lamp 17") != id);
    // The same lamp again on its own light ID: nothing changes, no restart.
    const int reboots = App.reboots;
    pair(b, 17, "cc0000000003", C, RGBW);
    CHECK(b.slots.lamps().size() == 2);
    b.run(70000);
    CHECK(App.reboots == reboots);
    // Not paired in time.
    CHECK(b.slots.pair_lamp(30, "Late", A_HEX, 10, false));
    b.run(11000);
    CHECK(b.said("\"Late\" was not paired") && b.slots.lamps().size() == 2 && App.reboots == reboots);
  }
}

static void test_pairing_corners() {
  wipe();
  {
    // Full list, a light in the YAML, a group light of another type: paired as before, no slot, no restart.
    Bridge b({.count = 1, .yaml = {10}, .group = {{20, LampKind::RGBW}, {21, LampKind::RGBW}}, .yaml_device = false, .replies = false});
    pair(b, 10, A_HEX, A, RGBW);
    CHECK(b.slots.lamps().empty() && b.pairing.state.find(",ok;") != std::string::npos);
    CHECK(!b.said("refused"));  // nothing went wrong: its light is the one in the YAML
    pair(b, 20, B_HEX, B, RGBCW);
    CHECK(b.slots.lamps().empty() && b.said("group light"));
    pair(b, 21, B_HEX, B, UNKNOWN);  // takes the type of its group light
    CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].kind == LampKind::RGBW);
    pair(b, 30, "cc0000000003", C, RGBW);
    CHECK(b.slots.lamps().size() == 1 && b.said("in use"));
  }
  wipe();
  {
    // A lamp with a slot is paired as a light in the YAML: the user removes its slot, the bridge says so.
    Bridge b({.count = 2, .yaml = {10}, .group = {}, .yaml_device = false, .replies = false});
    pair(b, 7, A_HEX, A, RGBW);
    pair(b, 10, A_HEX, A, RGBW);
    CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].light_id == 7 && b.said("remove light 7"));
  }
  wipe();
  std::string id;
  {
    Bridge b;
    b.slots.add_lamp(4, "Four", "rgb", 0);
    b.save();
  }
  {
    // Added by number, then paired there: taken for the same lamp (it took `force`).
    Bridge b;
    id = b.identity("Four");
    pair(b, 4, A_HEX, A, UNKNOWN);
    CHECK(b.slots.lamps()[0].did == Did{});
    pair(b, 4, A_HEX, A, UNKNOWN, true);
    CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].did == A && b.slots.lamps()[0].kind == LampKind::RGB);
    b.save();
  }
  {
    Bridge b;
    CHECK(b.identity("Four") == id);
    // Its place is taken by a lamp of a type the group light does not have: the old entity must not stay for it.
    b.slots.add_lamp(5, "Five", "rgbw", 0);
    b.save();
  }
  Bridge b({.count = 4, .yaml = {}, .group = {{5, LampKind::RGBW}, {4, LampKind::RGB}}, .yaml_device = false, .replies = false});
  pair(b, 4, B_HEX, B, RGBCW, true);
  CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].name == "Five" && b.said("group light"));
}

static void test_keys() {
  wipe();
  {
    Bridge b;
    b.c.set_key(2, "55667788", true);
    CHECK(b.slots.add_lamp(1, "Base", "rgbw", 0) && b.slots.lamps()[0].kvno == 0 && b.c.light_kvno(1) == 1);
    CHECK(b.slots.add_lamp(2, "New", "rgbw", 2) && b.slots.lamps()[1].kvno == 2 && b.c.light_kvno(2) == 2);
    b.c.pair_device(3, 60, A_HEX, false);
    scan_ready(b);
    lamp_answers(b, A, RGBW);
    lamp_joins(b, 3, {0x55, 0x66, 0x77, 0x88});
    CHECK(b.slots.lamps().size() == 3 && b.slots.lamps()[2].kvno == 2);
    // A lamp moved to another key by number: the list follows, without a restart.
    b.run(60000);
    const int reboots = App.reboots;
    b.c.set_light_kvno({1}, 2);
    b.run(20000);
    CHECK(b.slots.lamps()[0].kvno == 2 && App.reboots == reboots);
  }
  // The key ring lost the numbers (its record is damaged): they come back from the list if the key is there.
  for (auto &e : g_flash())
    if (e.first != COPY1 && e.first != COPY2) e.second.clear();
  {
    Bridge b;
    CHECK(b.said("its key 2 is not stored") && b.slots.lamps()[1].kvno == 2);
    b.run(6000);
    CHECK(b.slots.lamps()[1].kvno == 2 && b.c.light_kvno(2) == 1);
    b.c.set_key(2, "55667788", false);  // Home Assistant sends it again
    b.run(6000);
    CHECK(b.c.light_kvno(2) == 2 && b.c.light_kvno(3) == 2 && b.slots.lamps()[1].kvno == 2);
  }
  // No key bytes anywhere.
  for (const auto &line : g_log()) CHECK(line.find("55667788") == std::string::npos && line.find("11223344") == std::string::npos);
}

// The random number that becomes a lamp's identity is one nothing else has.
static void test_new_identity() {
  wipe();
  Bridge b({.count = 4, .yaml = {}, .group = {}, .yaml_device = true, .replies = false});
  const uint32_t one = 0x0badcafe;
  g_random() = {0, 77, one};  // none, the user's own device, a free one
  b.slots.add_lamp(1, "One", "rgbw", 0);
  CHECK(b.slots.lamps()[0].uid == one);
  g_random() = {one, 0x1234};
  b.slots.add_lamp(2, "Two", "rgbw", 0);
  CHECK(b.slots.lamps()[1].uid == 0x1234 && g_random().empty());
  // ESPHome saves a light's state under key ^ device ID, and Home Assistant tells states apart by the key: both unused, and
  // the first not 0. With 0x10000000 key and device ID are the same.
  g_random() = {0x10000000, 1, 0x4321};
  b.slots.add_lamp(3, "Three", "rgbw", 0);
  CHECK(b.slots.lamps()[2].uid == 0x4321 && g_random().empty());
  // Another light of the firmware has the key the number would give.
  wipe();
  Bridge::Config cfg;
  cfg.other = {{31, 0x777u * 0x9e3779b1u}, {0x888, 5}};
  Bridge c(cfg);
  g_random() = {0x777, 0x999};
  c.slots.add_lamp(1, "One", "rgbw", 0);
  CHECK(c.slots.lamps()[0].uid == 0x999 && g_random().empty());
}

// The restart lets commands go out first, but not for ever.
static void test_restart_waits_for_commands() {
  wipe();
  Bridge b;
  b.slots.add_lamp(1, "One", "rgbw", 0);
  b.c.set_repeats(255);
  for (int id = 10; id < 40; id++) b.c.lamp_set({id}, true, 50, 1, 2, 3, 0, 0);
  b.run(8000);
  CHECK(!b.c.is_queue_empty() && App.reboots == 0);
  b.run(60000);
  CHECK(!b.c.is_queue_empty() && App.reboots == 1);
}

static int logged(const std::string &text) {
  int n = 0;
  for (const auto &line : g_log()) n += line.find(text) != std::string::npos;
  return n;
}
// A command from Home Assistant to that light. Returns how many frames went out.
static size_t command(Bridge &b, FastconLight *out, light::LightState *light, bool on) {
  b.c.stop_pairing();  // its own frames don't count
  b.run(500);
  const size_t before = adverts;
  light->current_values.on = on;
  out->write_state(light);
  b.run(1000);
  return adverts - before;
}

// After the restart Home Assistant shows what the lamp was sent last, and nothing is sent for it.
static void test_state_after_restart() {
  wipe();
  {
    Bridge b;
    b.slots.add_lamp(5, "Five", "rgbw", 0);
    b.save();
  }
  for (int how = 0; how < 3; how++) {
    Bridge::Config cfg;
    cfg.saved = [how](SlotLightState &l) {
      light::LightColorValues v;
      v.on = true;
      v.brightness = 0.4f;
      l.restored = v;
      l.restored_effect = how == 1 ? 3 : 0;
      l.restored_transition = how == 2;  // ESPHome 2026.10 can start a default transition here
    };
    adverts = 0;
    Bridge b(cfg);
    CHECK(b.shown().size() == 1);
    auto *l = b.shown()[0];
    CHECK(l->save_enabled && l->current_values.on && l->current_values.brightness == 0.4f);
    CHECK(l->effect == 0 && !l->transforming);  // each of them would write again and again, and that is sent
    b.out("Five")->write_state(l);              // the one write ESPHome does at start
    b.run(2000);
    CHECK(adverts == 0);
    CHECK(command(b, b.out("Five"), l, false) > 0);
  }
}

// A removed lamp's entity is there until the restart. It sends nothing, whatever has its light ID by then.
static void test_removed_sends_nothing() {
  wipe();
  {
    Bridge b;
    b.slots.add_lamp(5, "Five", "rgbw", 0); b.slots.add_lamp(6, "Six", "rgbw", 0);
    b.save();
  }
  {
    Bridge b;
    auto *five = b.out("Five"), *six = b.out("Six");
    auto *lf = b.shown()[0], *ls = b.shown()[1];
    five->write_state(lf); six->write_state(ls);  // at start
    CHECK(command(b, five, lf, true) > 0);
    // Also what is queued and not sent yet.
    adverts = 0;
    lf->current_values.on = false;
    five->write_state(lf);
    CHECK(!b.c.is_queue_empty());
    CHECK(b.slots.remove_lamp(5));
    b.run(1000);
    CHECK(adverts == 0);
    CHECK(command(b, five, lf, true) == 0 && logged("Light 5: nothing sent") == 1);
    CHECK(command(b, five, lf, false) == 0 && logged("Light 5: nothing sent") == 1);  // not a line per command
    CHECK(command(b, six, ls, true) > 0);
    CHECK(b.slots.add_lamp(5, "New", "rgbw", 0));
    CHECK(command(b, five, lf, true) == 0);
    b.save();
  }
  {
    Bridge b;
    // Taken over by another lamp, and a lamp that is paired again under another number.
    auto *lamp = b.out("Six"), *other = b.out("New");
    auto *l = b.shown()[0], *lo = b.shown()[1];
    lamp->write_state(l); other->write_state(lo);
    pair(b, 6, A_HEX, A, RGBW, true);  // added by number: taken for the same lamp
    CHECK(command(b, lamp, l, true) > 0);
    pair(b, 7, A_HEX, A, RGBW);
    CHECK(command(b, lamp, l, false) == 0);
    pair(b, 6, A_HEX, A, RGBW, true);  // and back
    CHECK(command(b, lamp, l, true) > 0 && !b.said("stored again"));
    pair(b, 6, B_HEX, B, RGBW, true);
    CHECK(command(b, lamp, l, false) == 0 && command(b, other, lo, true) > 0);
  }
}

// The lamp's own key is gone: under the base key the command would go to another lamp, or to none.
static void test_missing_key_sends_nothing() {
  wipe();
  {
    Bridge b;
    b.c.set_key(2, "55667788", false);
    b.slots.add_lamp(5, "Five", "rgbw", 2); b.slots.add_lamp(6, "Six", "rgbw", 0);
    b.save();
    b.run(3000);
  }
  for (auto &e : g_flash())
    if (e.first != COPY1 && e.first != COPY2) e.second.clear();
  Bridge b;
  CHECK(b.said("light 5: its key 2 is not stored"));
  auto *five = b.out("Five"), *six = b.out("Six");
  auto *lf = b.shown()[0], *ls = b.shown()[1];
  five->write_state(lf); six->write_state(ls);
  CHECK(command(b, five, lf, true) == 0 && command(b, six, ls, true) > 0);
  CHECK(b.said("light 5: its key 2 is not stored"));
  b.c.set_key(2, "55667788", false);
  b.run(6000);
  CHECK(b.said("light 5: its key is stored again") && b.c.light_kvno(5) == 2);
  CHECK(command(b, five, lf, false) > 0);
}

// A key change as the app does it: lamp 5 moves to key 2, the old key is forgotten, then the bridge is flashed with the new
// key in the YAML, and `mesh_key_kvno` stays 1.
static Bridge::Config new_key(uint8_t kvno = 1) {
  Bridge::Config cfg;
  cfg.key = {0x55, 0x66, 0x77, 0x88};
  cfg.kvno = kvno;
  return cfg;
}

static void key_change(bool forget_old) {
  wipe();
  Bridge b;
  b.slots.add_lamp(5, "Five", "rgbw", 0);
  b.c.set_key(2, "55667788", true);
  b.c.set_light_kvno({5}, 2);
  if (forget_old) b.c.forget_key(1);
  b.run(20000);
  CHECK(b.c.has_key(1) != forget_old && b.slots.lamps()[0].kvno == 2);
}

// Whether the slot light of this lamp sends something.
static bool works(Bridge &b, const std::string &name) {
  auto *out = b.out(name);
  if (out == nullptr) return false;
  size_t i = 0;
  while (b.outs[i].get() != out) i++;
  auto *light = b.lights[i].get();
  light->current_values.on = false;
  out->write_state(light);  // the first one is what the light had before the start
  return command(b, out, light, true) > 0;
}

static void test_flashed_with_the_new_key() {
  for (bool forget_old : {true, false}) {
    key_change(forget_old);
    for (int boot = 0; boot < 3; boot++) {
      Bridge b(new_key());
      CHECK(!b.said("not stored"));
      CHECK(works(b, "Five"));
      CHECK(b.c.base_kvno() == 2);  // also if 1 is free: whatever is still noted with 1 was on the old key
    }
  }
}

static uint8_t slot_key(const Bridge &b, uint8_t id) {
  for (const auto &l : b.slots.lamps())
    if (l.light_id == id) return l.kvno;
  return 255;
}

static const uint32_t RING = 0x6b657931;

// Flashed before all lamps had moved, and with a key of another network in the bridge: those lamps are on keys that are gone.
// Their lights send nothing, also where the number could be taken for the new key, and they never do by themselves.
static void test_flashed_with_lamps_on_other_keys() {
  enum What { PLAIN, CUT, CUT_LATER, NO_SAVE, LIST_BEHIND };
  for (int what : {PLAIN, CUT, CUT_LATER, NO_SAVE, LIST_BEHIND}) {
    wipe();
    {
      Bridge b;
      b.slots.add_lamp(5, "Five", "rgbw", 0);
      b.slots.add_lamp(6, "Base", "rgbw", 0);
      b.slots.add_lamp(7, "Old", "rgbw", 1);
      b.c.set_key(2, "55667788", true);
      b.c.set_key(3, "99aabbcc", false);
      b.slots.add_lamp(8, "Other", "rgbw", 3);
      b.run(20000);
      const auto list1 = g_flash()[COPY1], list2 = g_flash()[COPY2];
      b.c.set_light_kvno({5}, 2);
      b.run(20000);
      if (what == LIST_BEHIND) { g_flash()[COPY1] = list1; g_flash()[COPY2] = list2; }
    }
    const auto ring = g_flash()[RING];
    if (what == NO_SAVE) g_flash_fail() = true;
    {
      Bridge b(new_key());  // without a loop the ring is not written: a power cut right after the start
      g_flash_fail() = false;
      CHECK(slot_key(b, 5) == 2 && slot_key(b, 6) == 1 && slot_key(b, 7) == 1 && slot_key(b, 8) == 3);
      CHECK(g_flash()[RING] == ring);
      if (what == CUT_LATER) {  // the controller has written its ring, and the slots had no turn yet
        g_now += 10;
        b.c.loop();
        CHECK(g_flash()[RING] != ring);
      } else if (what != CUT) {
        b.run(15000);
      }
    }
    for (int boot = 0; boot < 3; boot++) {
      Bridge b(new_key());
      CHECK(works(b, "Five") && !works(b, "Base") && !works(b, "Old") && !works(b, "Other"));
      CHECK(b.said("not stored"));
      CHECK(b.c.active_kvno() == 2 && b.c.base_kvno() == 2 && !b.c.has_key(1) && !b.c.has_key(3));
      b.run(15000);
      CHECK(slot_key(b, 5) == 2 && slot_key(b, 6) == 1 && slot_key(b, 7) == 1 && slot_key(b, 8) == 3);
    }
    // The old configuration again: the key it has is not in the ring any more, so it starts anew, as before.
    Bridge b;
    CHECK(works(b, "Base") && works(b, "Old") && !works(b, "Five") && !works(b, "Other"));
  }
}

// The list can't be saved in the start that drops the key, and the power fails later: the old ring is still there, so the next
// start finds out the same. Writing works again at some time, or never.
static void test_flashed_and_not_saved() {
  const auto works_right = [](Bridge &b) { return works(b, "Five") && !works(b, "Base"); };
  enum Change { NOTHING, NEW_KEY, BASE_KEY, NEW_KEY_RESTART };
  for (int change : {NOTHING, NEW_KEY, BASE_KEY, NEW_KEY_RESTART}) {
    const bool changed = change != NOTHING;
    key_change(false);
    {
      Bridge b;
      b.slots.add_lamp(6, "Base", "rgbw", 0);
      b.run(20000);
    }
    const auto before = g_flash();
    for (int start = 0; start < 2; start++) {
      g_flash_fail() = true;
      Bridge b(new_key());
      g_flash_fail() = false;
      for (int i = 0; i < 1000; i++) { g_now += 10; b.c.loop(); }  // the slots get no turn: the ring could be written, and is not
      b.c.lamp_set({9}, true, 50, 0, 0, 0, 0, 0);                  // what is saved besides the ring doesn't wait
      b.c.loop();
      g_now += 6000;
      b.c.loop();
      b.c.on_shutdown();
      CHECK(g_flash()[RING] == before.at(RING) && g_flash() != before);
      CHECK(slot_key(b, 6) == 1);
    }
    {
      g_flash_fail() = true;
      Bridge b(new_key());
      CHECK(works_right(b));
      g_flash_fail() = false;
      if (change == NEW_KEY || change == NEW_KEY_RESTART) b.c.set_key(3, "99aabbcc", false);
      if (change == BASE_KEY) b.c.set_light_kvno({7}, 2);          // the key it has anyway: the ring's signature stays the same
      b.c.lamp_set({10}, true, 50, 0, 0, 0, 0, 0);                 // that is saved, and the ring still has to be
      const uint32_t start = change == NEW_KEY_RESTART ? g_now - 620000 : g_now;
      while (g_now - start < 590000) { g_now += 1000; b.c.loop(); }
      CHECK(g_flash()[RING] == before.at(RING));
      if (change == NEW_KEY_RESTART) b.c.on_shutdown();            // no power cut: it is saved right then
      while (g_now - start < 620000) { g_now += 1000; b.c.loop(); }
      CHECK((g_flash()[RING] != before.at(RING)) == changed);      // a new key is not lost for ever
      if (!changed) {
        b.run(20000);                                              // the list is saved, and then the ring
        CHECK(g_flash()[RING] != before.at(RING));
      }
    }
    Bridge b(new_key());
    if (change == NOTHING) CHECK(works_right(b));
    if (change == NEW_KEY || change == NEW_KEY_RESTART) CHECK(b.c.has_key(3));
    if (change == BASE_KEY) CHECK(b.c.assigned_kvno(7) == 2);
  }
}

// `mesh_key_kvno` changed by hand in the same flash. A free number is taken and the lamps follow; one of another key is not.
static void test_flashed_with_another_number() {
  for (uint8_t kvno : {2, 5}) {
    key_change(true);
    for (int boot = 0; boot < 2; boot++) {
      Bridge b(new_key(kvno));
      CHECK(works(b, "Five") && b.c.base_kvno() == kvno);
      b.run(15000);
      CHECK(slot_key(b, 5) == kvno);
    }
  }
  wipe();
  {
    Bridge b;
    b.c.set_key(2, "99aabbcc", false);
    b.c.set_key(3, "55667788", true);
    b.slots.add_lamp(5, "Five", "rgbw", 3);
    b.slots.add_lamp(8, "Other", "rgbw", 2);
    b.run(20000);
  }
  for (int boot = 0; boot < 2; boot++) {
    Bridge b(new_key(2));
    CHECK(b.c.base_kvno() == 3 && works(b, "Five") && !works(b, "Other"));
    b.run(15000);
  }
}

// Only the number changes: the lamps on that key follow, and one on another key doesn't, also if only the ring knows about it.
static void test_only_the_number_changes() {
  wipe();
  {
    Bridge b;
    b.c.set_key(2, "55667788", false);
    b.slots.add_lamp(5, "Five", "rgbw", 0);
    b.slots.add_lamp(6, "Six", "rgbw", 1);
    b.slots.add_lamp(8, "Other", "rgbw", 0);
    b.run(20000);
    const auto list1 = g_flash()[COPY1], list2 = g_flash()[COPY2];
    b.c.set_light_kvno({8}, 2);
    b.run(20000);
    g_flash()[COPY1] = list1; g_flash()[COPY2] = list2;
  }
  for (int boot = 0; boot < 2; boot++) {
    Bridge::Config cfg;
    cfg.kvno = 5;
    Bridge b(cfg);
    CHECK(b.c.base_kvno() == 5 && works(b, "Five") && works(b, "Six") && !works(b, "Other") && slot_key(b, 8) == 2);
    b.run(15000);
  }
}

// A bridge that an older firmware has left with the new key as 1 and the lamp on 2. Nothing in it says which key 2 was, so the
// lamp stays off until somebody says so: with the action, or with the number in the YAML.
static void test_flashed_with_older_firmware() {
  for (bool action : {true, false}) {
    key_change(true);
    g_flash().erase(RING);
    {
      Bridge b(new_key());  // as the older firmware did
      b.slots.add_lamp(9, "Later", "rgbw", 1);
      b.run(20000);
    }
    {
      Bridge b(new_key());
      CHECK(!works(b, "Five") && works(b, "Later") && b.said("light 5: its key 2 is not stored"));
      b.run(15000);
      CHECK(!works(b, "Five"));
      if (action) {
        b.c.set_light_kvno({5}, 1);
        b.run(20000);
        CHECK(works(b, "Five") && b.said("light 5: its key is stored again") && slot_key(b, 5) == 1);
      }
    }
    for (int boot = 0; boot < 2; boot++) {
      Bridge b(new_key(action ? 1 : 2));
      CHECK(works(b, "Five") && works(b, "Later"));
      b.run(15000);
    }
  }
}

// The ring is damaged or gone when the new key comes: nobody knows its number, so the lamp stays off.
static void test_flashed_without_a_ring() {
  for (bool gone : {true, false}) {
    key_change(true);
    if (gone) g_flash().erase(RING); else g_flash()[RING][10] ^= 1;
    Bridge b(new_key());
    CHECK(b.c.base_kvno() == 1 && !works(b, "Five") && slot_key(b, 5) == 2);
  }
}

// A lamp with a light in the YAML too: the YAML's light is used, on the new key. Its entry in the list is left alone or waits.
static void test_flashed_with_a_light_in_yaml() {
  key_change(false);
  {
    Bridge b;
    b.slots.add_lamp(6, "Six", "rgbw", 0);
    b.run(20000);
  }
  auto cfg = new_key();
  cfg.yaml = {5, 6};
  {
    Bridge b(cfg);
    b.run(15000);
    CHECK(b.c.light_kvno(5) == 2 && b.c.light_kvno(6) == 2 && b.shown().empty());
  }
  Bridge b(new_key());  // the light is out of the YAML again
  CHECK(works(b, "Five") && !works(b, "Six"));

  // The ring's number for the ID is the one of the lamp in the YAML, so the list keeps its own.
  key_change(false);
  cfg.yaml = {5};
  auto old = cfg;
  old.key = Bridge::Config{}.key;
  {
    Bridge o(old);
    o.c.set_key(3, "99aabbcc", false);
    o.c.set_light_kvno({5}, 3);
    o.run(20000);
    CHECK(slot_key(o, 5) == 2);
  }
  Bridge n(cfg);
  n.run(15000);
  CHECK(slot_key(n, 5) == 2);
}

// The number of a lamp that was removed and not reset: the bridge says that both would react.
static void test_removed_number_again() {
  wipe();
  {
    Bridge b;
    b.c.set_key(2, "55667788", false);
    b.slots.add_lamp(5, "Five", "rgbw", 0); b.slots.add_lamp(6, "Six", "rgbw", 2);
    b.slots.remove_lamp(5); b.slots.remove_lamp(6);
    b.save();
  }
  {
    Bridge b;  // also after a restart
    CHECK(b.slots.add_lamp(7, "Seven", "rgbw", 0) && !b.said("removed lamp"));
    CHECK(b.slots.add_lamp(5, "Other", "rgbw", 2) && !b.said("removed lamp"));  // another key: only one listens
    b.slots.remove_lamp(5);
    CHECK(b.slots.add_lamp(6, "Again", "rgbw", 0) && b.said("a removed lamp had light ID 6"));
    CHECK(b.said("on key 2, remembered for this light ID"));
    b.slots.remove_lamp(7);
    pair(b, 7, A_HEX, A, RGBW);  // the removed one was added by number: it may be another lamp
    CHECK(b.slots.lamps().size() == 2 && b.said("a removed lamp had light ID 7"));
    b.slots.remove_lamp(7);
    pair(b, 7, A_HEX, A, RGBW, true);  // the same lamp, reset: nothing listens to its old number
    CHECK(b.slots.lamps().size() == 2 && !b.said("a removed lamp had"));
    b.slots.remove_lamp(7);
    b.c.stop_pairing();
    CHECK(b.slots.pair_lamp(7, "B", B_HEX, 60, true) && b.said("a removed lamp had light ID 7"));  // before it is reset
    scan_ready(b);
    lamp_answers(b, B, RGBW);
    lamp_joins(b, 7);
    CHECK(b.slots.lamps().size() == 2 && b.said("a removed lamp had light ID 7"));
    CHECK(b.status.state.size() <= 255);
    b.slots.remove_lamp(6);
    b.save();
  }
  // The longest message still fits Home Assistant's 255 characters.
  Bridge b;
  b.c.set_key(200, "99887766", false);
  CHECK(b.slots.add_lamp(200, std::string(40, 'x'), "rgbw", 200) && b.slots.remove_lamp(200));
  CHECK(b.slots.add_lamp(200, std::string(40, 'x'), "rgbw", 0) && b.said("remembered") && b.said("both react"));
  CHECK(b.status.state.size() <= 255);
  // Not more than 32 are remembered, the newest ones.
  for (int id = 100; id < 140; id++) CHECK(b.slots.add_lamp(id, "n", "rgbw", 0) && b.slots.remove_lamp(id));
  CHECK(b.save());
  CHECK(b.slots.add_lamp(100, "n", "rgbw", 0) && !b.said("a removed lamp"));
  CHECK(b.slots.add_lamp(139, "m", "rgbw", 0) && b.said("a removed lamp"));
}

static void test_restart_waits_for_update() {
  auto *ota = ota::get_global_ota_callback();
  for (int how = 0; how < 3; how++) {
    wipe();
    ota->listeners.clear();
    Bridge b;
    CHECK(ota->listeners.size() == 1);
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.run(3000);
    ota->notify_ota_state(ota::OTA_STARTED);
    b.run(90000);
    ota->notify_ota_state(ota::OTA_IN_PROGRESS);
    b.run(90000);
    CHECK(App.reboots == 0);
    if (how == 0) ota->notify_ota_state(ota::OTA_ERROR);
    if (how == 1) ota->notify_ota_state(ota::OTA_ABORT);
    if (how == 2) b.run(31000);  // it ended without a word
    b.run(100);
    CHECK(App.reboots == 1);
  }
  ota->listeners.clear();
}

// A silent lamp holds the restart for 60 s at most, whatever the deliveries' own give-up time is.
static void test_restart_waits_for_deliveries() {
  for (uint32_t give_up : {30000u, 300000u}) {
    wipe();
    Bridge b;
    b.c.set_delivery(true);
    b.c.set_delivery_timing(1000, 3000, 5000, give_up);
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.c.lamp_set({9}, true, 50, 1, 2, 3, 0, 0);
    b.run(20000);
    CHECK(b.c.delivery_pending() == 1 && App.reboots == 0);
    b.run(25000);
    CHECK(App.reboots == (give_up == 30000 ? 1 : 0));
    b.run(25000);
    CHECK(App.reboots == 1);
  }
}
// New deliveries all the time do not keep it from restarting.
static void test_deliveries_without_end() {
  wipe();
  Bridge b;
  b.c.set_delivery(true);
  b.c.set_delivery_timing(1000, 3000, 5000, 60000);
  b.slots.add_lamp(1, "One", "rgbw", 0);
  for (int s = 0; s < 60; s += 5) { b.c.lamp_set({9}, true, 1 + s, 1, 2, 3, 0, 0); b.run(5000); }
  CHECK(App.reboots == 0 && b.c.delivery_pending() == 1);
  for (int s = 0; s < 10; s += 5) { b.c.lamp_set({9}, true, 1 + s, 1, 2, 3, 0, 0); b.run(5000); }
  CHECK(App.reboots == 1);
}
// What other parts of the bridge are busy with: a command on the bridge link, a lamp that was offered and accepted.
static void test_restart_holds() {
  for (bool lamp : {false, true}) {
    wipe();
    Bridge b;
    bool busy = true;
    b.c.add_restart_hold([] { return false; }, !lamp);
    b.c.add_restart_hold([&] { return busy; }, lamp);
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.run(40000);
    CHECK(App.reboots == 0);
    busy = false;
    b.run(100);
    CHECK(App.reboots == 1);
    b.slots.add_lamp(2, "Two", "rgbw", 0);
    busy = true;
    b.run(lamp ? 590000 : 60000);
    CHECK(App.reboots == 1);
    b.run(20000);
    CHECK(App.reboots == 2);
  }
}
#ifdef USE_LIGHT_SHOWS
// It never cuts a show short, and what the show leaves to send still goes out.
static void test_restart_waits_for_show() {
  wipe();
  Bridge b;
  struct Source : ShowSource {
    bool next_frame(uint32_t, std::vector<uint8_t> &) override { return false; }
    void frame_sent(uint32_t) override {}
    void lights_commanded(const std::vector<uint8_t> &) override {}
    void light_data(uint8_t, const std::vector<uint8_t> &) override {}
  } source;
  b.c.set_show_source(&source);
  b.slots.add_lamp(1, "One", "rgbw", 0);
  const char *why = nullptr;
  CHECK(b.c.show_begin({9}, &why));
  b.run(700000);
  CHECK(App.reboots == 0);
  b.c.show_end();
  bool link = true;
  b.c.add_restart_hold([&] { return link; });
  b.run(30000);
  CHECK(App.reboots == 0);
  link = false;
  b.run(5000);
  CHECK(App.reboots == 1);
}
#endif

// Lamps of the list that have no light (too many, a light in the YAML) are still lamps on a key.
static void test_listed_lamps_are_known() {
  wipe();
  Bridge::Config cfg;
  {
    Bridge b(cfg);
    b.slots.add_lamp(1, "One", "rgbw", 0); b.slots.add_lamp(2, "Two", "rgbw", 0);
    b.save();
  }
  cfg.count = 1;
  Bridge b(cfg);
  CHECK(b.shown().size() == 1);
  b.c.set_key(2, "55667788", true);
  b.c.set_light_kvno({1}, 2);
  b.c.forget_key(1);  // the base key: lamp 2 is on it
  CHECK(b.c.has_key(1) && logged("known light 2 has no other key number") >= 1);
  b.c.set_light_kvno({2}, 2);
  b.c.forget_key(1);
  CHECK(!b.c.has_key(1));
}

static void test_unseen_characters() {
  wipe();
  Bridge b;
  const char *bad[] = {"a\xc2\xa0""b", "a\xc2\xad""b", "a\xd8\x9c", "a\xe2\x80\x8b", "a\xe2\x80\x8d""b", "\xe2\x80\x8f""a",
                       "a\xe2\x80\xae""b", "a\xe2\x80\xa8", "a\xe2\x81\xa0", "\xe2\x81\xa6""a", "\xe3\x80\x80", "\xe3\x85\xa4",
                       "a\xef\xb8\x8f", "\xef\xbb\xbf""a", "a\xef\xbf\xbf", "a\xf3\xa0\x81\x81"};
  for (const char *name : bad)
    CHECK(!b.slots.add_lamp(1, name, "rgbw", 0) && b.said("characters that can't be seen"));
  const char *good[] = {"T\xc3\xbcr", "\xe5\xba\xad", "\xd7\x92\xd7\x9f", "\xf0\x9f\x92\xa1", "a\xe2\x80\x90""b", "a\xe2\x80\xa6"};
  int id = 1;
  for (const char *name : good) {
    CHECK(b.slots.add_lamp(id, name, "rgbw", 0));
    CHECK(b.slots.remove_lamp(id++));
  }
}

static void test_not_registered() {
  wipe();
  Bridge::Config cfg;
  { Bridge b(cfg); CHECK(!b.said("error")); b.slots.add_lamp(1, "One", "rgbw", 0); b.save(); }
  { Bridge b(cfg); CHECK(!b.said("error")); }
  cfg.missing = 2;
  Bridge b(cfg);
  CHECK(b.said("error: 2 lamp slots are not set up in ESPHome"));
  // A key or a device that did not arrive counts as well.
  cfg.missing = 0;
  Bridge c(cfg);
  c.lights[0]->key = 1;
  c.devices[2]->set_name("x");
  c.slots.setup();
  CHECK(c.said("error: 1 lamp slots"));
}

static void test_save_retries() {
  wipe();
  Bridge b;
  g_flash_fail() = true;
  const int tries = g_flash_saves();
  b.slots.add_lamp(1, "One", "rgbw", 0);
  b.run(100);
  CHECK(g_flash_saves() - tries == 1);
  b.run(9800);
  CHECK(g_flash_saves() - tries == 1);  // not on every loop: each try wears the flash
  b.run(200);
  CHECK(g_flash_saves() - tries == 2);
  b.run(30000);
  CHECK(g_flash_saves() - tries == 5);
  g_flash_fail() = false;
}

// The takeover removed a lamp, then the new one was refused: the removal is saved and shown.
static void test_refused_takeover_is_saved() {
  wipe();
  {
    Bridge b;
    pair(b, 4, A_HEX, A, RGBCW);
    CHECK(b.slots.lamps().size() == 1);
    b.save();
  }
  {
    Bridge b({.count = 4, .yaml = {}, .group = {{4, LampKind::RGBCW}}});
    pair(b, 4, B_HEX, B, RGBW, true);
    CHECK(b.slots.lamps().empty() && b.said("group light"));
    b.run(5200);
    CHECK(App.reboots == 1);
  }
  Bridge b;
  CHECK(b.slots.lamps().empty());
}

static void put_crc(std::vector<uint8_t> &d) {
  const uint32_t crc = crc32(d, d.size() - 4);
  memcpy(&d[d.size() - 4], &crc, 4);
}

static void test_sequence_and_version() {
  wipe();
  {
    Bridge b;
    b.slots.add_lamp(1, "One", "rgbw", 0);
    b.save();
  }
  // The number of the newest copy is the last one there is: the next write counts on from 0 and is still the newer one.
  auto &d = g_flash()[COPY1];
  CHECK(g_flash().count(COPY2) == 0 && d[4] == 1);
  std::fill(d.begin() + 4, d.begin() + 8, 0xff);
  put_crc(d);
  { Bridge b; b.slots.add_lamp(2, "Two", "rgbw", 0); b.save(); }
  CHECK(g_flash()[COPY2][4] == 0 && g_flash()[COPY2][7] == 0);
  { Bridge b; CHECK(b.slots.lamps().size() == 2); b.slots.add_lamp(3, "Three", "rgbw", 0); b.save(); }
  { Bridge b; CHECK(b.slots.lamps().size() == 3); }
  // A list of another layout is not read as this one.
  for (uint32_t copy : {COPY1, COPY2}) { g_flash()[copy][0] = 2; put_crc(g_flash()[copy]); }
  Bridge b;
  CHECK(b.slots.lamps().empty() && b.said("damaged"));
}

static void test_replies_only_rgbw() {
  wipe();
  const char *types[] = {"rgbcw", "rgbw", "rgb", "cct", "dimmable"};
  Bridge::Config cfg;
  cfg.count = 5;
  { Bridge b(cfg); for (int i = 0; i < 5; i++) b.slots.add_lamp(i + 1, types[i], types[i], 0); b.save(); }
  cfg.replies = true;
  { Bridge b(cfg); for (auto *t : types) CHECK(b.out(t)->state_from_replies_ == (std::string(t) == "rgbw")); }
  cfg.replies = false;
  { Bridge b(cfg); for (auto *t : types) CHECK(!b.out(t)->state_from_replies_); }
}

// The name goes to the lamp it was asked for, not to another one that joins with the same number.
static void test_wanted_lamp() {
  wipe();
  Bridge b;
  CHECK(b.slots.pair_lamp(8, "Hedge", B_HEX, 60, false));
  b.slots.lamp_paired(8, A, RGBW);
  b.run(100);
  CHECK(b.slots.lamps().size() == 1 && b.slots.lamps()[0].name == "Lamp 8" && b.slots.lamps()[0].did == A);
}

static void test_allow_list() {
  wipe();
  Bridge b;
  pair(b, 7, A_HEX, A, RGBW);
  // One of several lamps is the one that has the number: another one of them could get it.
  CHECK(!b.slots.light_id_taken(7, {A}) && b.slots.light_id_taken(7, {A, B}) && b.slots.light_id_taken(7, {B, A}));
  CHECK(b.slots.light_id_taken(7, {}) && b.slots.light_id_taken(7, {B}) && !b.slots.light_id_taken(8, {A, B}));
  b.c.stop_pairing();
  b.c.pair_device(7, 60, "aa0000000001,bb0000000002", false);
  CHECK(!b.c.is_pairing());
}

// Listening for replies is no reason to put off the restart; awaiting a lamp is.
static void test_listen_is_no_pairing() {
  wipe();
  Bridge b;
  b.c.listen(60);
  CHECK(b.c.is_pairing() && !b.c.pairing_waits());
  b.slots.add_lamp(1, "One", "rgbw", 0);
  b.run(5200);
  CHECK(App.reboots == 1);
  // Nor to refuse a lamp: pairing ends the listen. But a pairing that is refused meanwhile is none.
  CHECK(b.slots.pair_lamp(8, "Hedge light", B_HEX, 60, false) && b.c.is_pairing_lamps());
  b.c.listen(60);
  b.run(100);
  CHECK(b.said("was not paired"));
  // The controller refuses it: the listen that goes on is not that pairing.
  b.c.set_external_scan_busy([]() { return true; });
  CHECK(!b.slots.pair_lamp(9, "Other", "cc0000000003", 60, false) && b.c.is_pairing() && b.said("see the bridge's log"));
}

// What other code uses (fastcon_slots.h), and the list as events.
static void test_interface() {
  wipe();
  std::vector<LampSlotReport> seen;
  {
    Bridge b({.count = 2, .yaml = {10}});
    b.slots.add_on_slot_callback([&](LampSlotReport r) { seen.push_back(r); });
    LampSlots *slots = b.c.slots();
    CHECK(slots == &b.slots && slots->capacity() == 2 && slots->list().empty());
    b.slots.report();
    CHECK(seen.size() == 1 && seen[0].light_id == 0 && seen[0].used == 0 && seen[0].slots == 2);
    CHECK(slots->add(7, 0, LampKind::CCT, "") == 0 && slots->list()[0].name == "Lamp 7");
    CHECK(slots->add(7, 0, LampKind::CCT, "Again") == -1 && !slots->last_error().empty());
    CHECK(slots->add(10, 0, LampKind::RGB, "Yard") == -1 && slots->last_error().find("YAML") != std::string::npos);
    CHECK(slots->add(0, 0, LampKind::RGB, "All") == -1 && slots->add(8, 9, LampKind::RGB, "Key") == -1);
    CHECK(slots->add(8, 0, static_cast<LampKind>(9), "Kind") == -1 && slots->add(8, 0, LampKind::INVALID, "Kind") == -1);
    CHECK(slots->add(8, 1, LampKind::RGBW, "Porch") == 1 && slots->last_error().empty() && slots->list()[1].kvno == 1);
    CHECK(slots->add(9, 0, LampKind::RGB, "Full") == -1 && slots->last_error().find("in use") != std::string::npos);
    CHECK(slots->rename(8, "Gate") && !slots->rename(9, "Gate") && !slots->rename(7, "gate"));
    seen.clear();
    b.slots.report();
    CHECK(seen.size() == 2 && seen[1].light_id == 8 && seen[1].name == "Gate" && seen[1].light_type == "rgbw" &&
          seen[1].kvno == 1 && seen[1].device_id.empty() && seen[1].has_light == "after the restart");
    b.save();
  }
  Bridge b({.count = 2, .yaml = {10}});
  seen.clear();
  b.slots.add_on_slot_callback([&](LampSlotReport r) { seen.push_back(r); });
  b.slots.report();
  CHECK(seen.size() == 2 && seen[0].has_light == "yes" && seen[1].has_light == "yes");
  // The lamp reports tell these lights apart by their sub-device: they all have the same name.
  LightEntityReport told;
  CHECK(b.out("Gate")->describe(told) && told.light_ids == "8" && told.sub_device == std::to_string(b.slots.list()[1].uid));
  CHECK(b.c.lamp_slot_of({}) == nullptr && b.c.lamp_slot_of({1, 2, 3, 4, 5, 6}) == nullptr);  // added by hand: no device ID
  CHECK(b.c.slots()->remove(7) && !b.c.slots()->remove(7) && b.c.slots()->list().size() == 1);
  // Without a slot list there is none.
  FastconController plain;
  CHECK(plain.slots() == nullptr);
}

// All slots list the same effects; a white lamp's light sends none.
static void test_effect_on_white_lamp() {
  wipe();
  { Bridge b; b.slots.add_lamp(44, "White", "cct", 0); b.slots.add_lamp(45, "Color", "rgbw", 0); b.save(); }
  Bridge b;
  auto *white = b.out("White"), *color = b.out("Color");
  auto *lw = b.shown()[0], *lc = b.shown()[1];
  white->write_state(lw); color->write_state(lc);
  white->start_lamp_effect("full_color", 60);
  CHECK(logged("Light 44: not a color lamp") == 1);
  CHECK(command(b, white, lw, true) > 0);  // its own values, no effect
  // A removed lamp's effect isn't sent either.
  color->start_lamp_effect("full_color", 60);
  CHECK(b.slots.remove_lamp(45));
  CHECK(command(b, color, lc, true) == 0);
}

int main() {
  test_interface();
  test_effect_on_white_lamp();
  test_empty();
  test_add_and_restart();
  test_types();
  test_identity();
  test_refusals();
  test_send_from();
  test_send_from_and_pairing();
  test_full_list_length();
  test_flash();
  test_load_checks();
  test_config_wins();
  test_pairing();
  test_pairing_corners();
  test_keys();
  test_new_identity();
  test_restart_waits_for_commands();
  test_state_after_restart();
  test_removed_sends_nothing();
  test_missing_key_sends_nothing();
  test_flashed_with_the_new_key();
  test_flashed_with_lamps_on_other_keys();
  test_flashed_and_not_saved();
  test_flashed_with_another_number();
  test_only_the_number_changes();
  test_flashed_with_older_firmware();
  test_flashed_without_a_ring();
  test_flashed_with_a_light_in_yaml();
  test_removed_number_again();
  test_restart_waits_for_update();
  test_restart_waits_for_deliveries();
  test_deliveries_without_end();
  test_restart_holds();
#ifdef USE_LIGHT_SHOWS
  test_restart_waits_for_show();
#endif
  test_listed_lamps_are_known();
  test_unseen_characters();
  test_not_registered();
  test_save_retries();
  test_refused_takeover_is_saved();
  test_sequence_and_version();
  test_replies_only_rgbw();
  test_wanted_lamp();
  test_allow_list();
  test_listen_is_no_pairing();
  if (failures) { printf("%d failures\n", failures); return 1; }
  printf("lamp slots tests passed\n");
}
