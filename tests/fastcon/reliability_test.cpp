// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Commands must not get lost or go out in the wrong state: a radio that refuses frames, on/off set through a light
// entity and lamp_set in turn, several groups or queries at once, a full queue, a status reply between a command and
// its write, a key number that must survive a restart.
#include <array>
#include <bitset>
#include <cstdio>
#include <functional>
#include <map>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_light.h"
#include "protocol.h"
#undef private
#undef protected
namespace esphome { uint32_t g_now = 0; }
using esphome::g_now;
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;
static std::vector<Bytes> sent;
static Bytes cur;
static bool radio_ok = true;
static int refuse_next = 0, attempts = 0;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) {
  attempts++;
  if (!radio_ok) return -1;
  if (refuse_next > 0) { refuse_next--; return -1; }
  sent.push_back(cur);
  return 0;
}
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(c, what) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, what); failures++; } } while (0)

static void run(FastconController &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }
static std::string air() { std::string s; for (auto &f : sent) s += std::string(f.begin(), f.begin() + 2) + " "; sent.clear(); return s; }
static void put(FastconController &c, uint32_t target, const char *frame, bool required = false) {
  c.queueCommand(target, Bytes(frame, frame + 2), required);
}

static void test_radio_refuses() {
  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44}); c.set_repeats(2);
  radio_ok = false; attempts = 0; sent.clear();
  put(c, 9, "ap", true); put(c, 9, "a1");
  run(c, 10000);
  CHECK(sent.empty() && c.queue_.size() == 2 && !c.queue_.light_aired(9), "refused: nothing counts as sent");
  CHECK(attempts >= 5 && attempts <= 20, "refused: retried now and then, not on every loop pass");
  put(c, 9, "a2");
  radio_ok = true;
  run(c, 3000);
  CHECK(air() == "ap a2 a2 ", "radio back: the power-on and the latest state go out");
  put(c, 9, "bp", true); put(c, 9, "b1");
  refuse_next = 1;
  run(c, 3000);
  CHECK(air() == "bp b1 bp b1 ", "one refusal costs no copy");
}

static void test_long_refusal() {
  ClockTime t{};
  t.year = 2026; t.month = 12; t.day = 24; t.weekday = 4; t.hour = 4;
  FastconController c;
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44}); c.set_repeats(1);
  sent.clear(); radio_ok = false;
  c.clock_keep(true, 0); c.clock_keeper_.synced(1000);
  CHECK(c.clock_tick(1000, 0, t), "clock queued");
  c.lamp_set({9}, true, 200, 255, 0, 0, -1, -1);
  run(c, 9000);
  CHECK(!c.clock_tick(1009, 0, t) && c.queue_.size() == 3, "refused for 9 s: everything waits, no second clock command");
  run(c, 5000);
  CHECK(c.queue_.size() == 2, "after 10 s the clock command is dropped, the light's state is not");
  g_now += 3600000; radio_ok = true; run(c, 3000);
  CHECK(sent.size() == 2, "radio back: only the light");
  CHECK(c.clock_tick(4600, 0, t), "and the clock is due again");
  run(c, 1000);
  CHECK(sent.size() == 3, "with the right time");
  { FastconController q;  // the clock command is all there is to send
    q.set_mesh_key({0x11, 0x22, 0x33, 0x44}); q.set_repeats(1);
    q.clock_keep(true, 0); q.clock_keeper_.synced(1000);
    sent.clear(); radio_ok = false;
    CHECK(q.clock_tick(1000, 0, t), "clock queued");
    run(q, 5000);
    q.clock_keeper_.reset(); q.clock_keeper_.synced(1005);
    CHECK(!q.clock_tick(1005, 0, t), "due again while the radio refuses: it waits");
    run(q, 9000);
    CHECK(q.is_queue_empty(), "dropped after 10 s");
    radio_ok = true;
    CHECK(q.clock_tick(1020, 0, t), "nothing else to send: the clock is queued again");
    run(q, 1000);
    CHECK(sent.size() == 1, "and goes out"); }
  { FastconController q;  // many questions, each with a listening window; one refusal after more than 10 s
    q.set_mesh_key({0x11, 0x22, 0x33, 0x44}); q.set_repeats(1); q.set_query_retries(0);
    q.listen(300); sent.clear();
    for (int i = 1; i <= 60; i++) q.query_state({i}, 60);
    run(q, 11000);
    CHECK(q.queue_.size() > 10, "questions still wait after 11 s");
    refuse_next = 1;
    for (int i = 0; i < 100 && !q.is_queue_empty(); i++) run(q, 1000);
    CHECK(sent.size() == 60, "one refusal drops no question"); }
  FastconController busy;
  busy.set_mesh_key({0x11, 0x22, 0x33, 0x44}); busy.set_repeats(1); sent.clear();
  for (int i = 1; i <= 250; i++) put(busy, i, "s1");
  put(busy, 0x5000, "k1");
  while (!busy.is_queue_empty()) run(busy, 1);
  CHECK(sent.size() == 251, "a busy radio that refuses nothing drops nothing");
}

// Light 7 as an entity and through lamp_set. Each call returns the number of frames sent: 2 = power command and state.
struct Lamp {
  FastconController c;
  FastconLight light{7};
  light::LightState state;
  Lamp() {
    c.set_mesh_key({0x11, 0x22, 0x33, 0x44}); c.set_repeats(1);
    light.set_controller(&c); light.set_state_from_replies(true);
    light.setup_state(&state); light.setup();
    state.values_changed = [this] { light.update_state(&state); };
    state.current_values.on = false; state.current_values.mode = light::ColorMode::RGB_WHITE;
    light.write_state(&state);  // the boot write is skipped
    g_now += 10000;
  }
  size_t count() { sent.clear(); run(c, 1000); const size_t n = sent.size(); g_now += 10000; return n; }
  size_t entity(bool on) { state.current_values.on = on; light.write_state(&state); return count(); }
  void g_reset() { g_now += 10000; }
  size_t api(bool on) { c.lamp_set({7}, on, 200, 255, 0, 0, -1, -1); return count(); }
  size_t raw(const char *hex) { c.lamp_raw({7}, hex, false); return count(); }
  void reply(bool on) { light.on_reply(7, 0, on ? Bytes{0x00, 0xff, 0xff, 0, 0, 0} : Bytes{0x00, 0x00, 0xff, 0, 0, 0}, true); }
};

static void test_two_ways_to_switch() {
  { Lamp l;
    CHECK(l.entity(true) == 2 && l.entity(true) == 1, "entity: power-on once");
    l.api(false);
    CHECK(l.entity(true) == 2, "off by lamp_set, on by the entity: with the power command");
    CHECK(l.api(true) == 2 && l.api(true) == 1, "lamp_set remembers its own off, once");
    l.entity(false);
    CHECK(l.api(true) == 2 && l.api(true) == 1, "off by the entity, on by lamp_set: with the power command, once"); }
  { Lamp l;
    l.entity(true); l.raw("00");
    CHECK(l.entity(true) == 2, "off by lamp_raw");
    l.raw("80");
    CHECK(l.entity(true) == 1, "lamp_raw that leaves it on changes nothing"); }
}

static void lamps(FastconController &c) {
  c.set_group_selects(1);  // extra selectors: group_light_test
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44}); c.set_repeats(3); g_now += 100000; sent.clear();
  c.set_lamps("1\t0\t43169\tA\n2\t0\t43169\tB\n3\t0\t43169\tC\n4\t0\t43169\tD\n30\t0\t43169\tE\n60\t0\t43169\tF");
}

static void many_lamps(FastconController &c) {
  std::string list;
  for (int id = 1; id <= 64; id++) list += std::to_string(id) + "\t0\t43169\tL\n";
  lamps(c); c.set_lamps(list);
}

static void test_power_commands() {
  for (const bool last : {false, true}) {
    Lamp l;
    radio_ok = false;
    for (int i = 0; i < 20; i++) { l.entity(true); l.api(false); l.api(true); l.entity(false); }
    if (last) l.entity(true);
    radio_ok = true; l.g_reset();
    CHECK(l.count() == (last ? 2u : 1u), last ? "last on: one power command and the state" : "last off: only that");
  }
  // The same for the other ways to switch, while the radio refuses: what is left is the last command.
  using Send = std::function<void(FastconController &)>;
  auto waiting = [](const Send &send, bool delivery = false) {
    FastconController c;
    many_lamps(c); c.set_delivery(delivery); radio_ok = false;
    send(c);
    run(c, 9000);
    radio_ok = true;
    return c.queue_.size();
  };
  auto set = [](FastconController &c, std::vector<int32_t> ids, bool on) { c.lamp_set(ids, on, 200, 255, 0, 0, -1, -1); run(c, 1); };
  CHECK(waiting([&](FastconController &c) { for (int i = 0; i < 40; i++) set(c, {7}, i % 2 == 0); }) == 1, "lamp_set");
  CHECK(waiting([&](FastconController &c) {
    for (int i = 0; i < 40; i++) { c.lamp_raw({7}, i % 2 ? "00" : "ff0102030000", i % 2 == 0); run(c, 1); } }) == 1, "lamp_raw");
  CHECK(waiting([&](FastconController &c) { set(c, {7}, true); set(c, {8}, true); set(c, {7, 8}, false); }) == 2,
        "a group switched off needs none of its lamps' power commands");
  CHECK(waiting([&](FastconController &c) { set(c, {7}, true); }, true) == 2, "the delivery manager's resends");
  CHECK(waiting([&](FastconController &c) { set(c, {7, 8}, true); set(c, {7, 8}, true); set(c, {7}, false); }) == 5,
        "a group's power command stays for its other lamp");
  { Lamp l;
    l.api(true); l.reply(false);
    CHECK(l.api(true) == 2, "a reply says off: the next turn-on has the power command"); }
  { Lamp l;  // the other bridge switched it off; an older reply still says on
    l.api(true); l.c.cancel_lights({7}); l.reply(true);
    CHECK(l.api(true) == 2, "a late reply does not take back the power command"); }
  { Lamp l;
    l.entity(true); l.c.lamp_identify({7}, 1); run(l.c, 10000);
    CHECK(l.entity(true) == 2, "identify ended with the lamp off"); }
}

static void test_reply_before_write() {
  Lamp l;
  sent.clear();
  l.state.make_call().set_state(true).perform();  // Home Assistant: on. write_state follows on the next loop
  l.reply(false);                                   // an older answer arrives first
  CHECK(l.state.current_values.on, "the user's command stays");
  l.light.write_state(&l.state);
  CHECK(l.count() == 2, "and goes out, with the power command");
  l.reply(false);
  CHECK(!l.state.current_values.on, "later replies count again");
  l.light.write_state(&l.state);
  CHECK(l.count() == 0, "applying a reply sends nothing");
  l.state.make_call().set_state(true).perform();
  l.light.write_state(&l.state);
  CHECK(l.count() == 2, "on again after a reply said off");
  // A transition to off: at first only the target differs, a loop later ESPHome says that one runs.
  l.state.remote_values.target = l.state.current_values;
  l.state.remote_values.target->on = false;
  const int performs = l.state.performs;
  l.state.current_values.brightness = 0.5f;
  l.reply(true);
  CHECK(l.state.performs == performs, "a reply does not end a transition that has just begun");
  l.state.remote_values.target.reset();
  l.state.transforming = true;
  l.reply(true);
  CHECK(l.state.performs == performs, "nor one that runs");
  l.state.transforming = false;
  l.reply(true);
  CHECK(l.state.performs == performs + 1, "after it, replies count again");
}

static void test_groups() {
  { FastconController c; lamps(c);
    c.lamp_set({1, 2}, true, 200, 255, 0, 0, -1, -1);
    c.lamp_set({3, 4}, true, 200, 0, 0, 255, -1, -1);
    run(c, 5000);
    std::map<Bytes, int> n;
    for (auto &f : sent) n[f]++;
    bool all = sent.size() == 18 && n.size() == 6;
    for (auto &f : n) all &= f.second == 3;
    CHECK(all, "two groups with no light in common: every frame three times");
    for (size_t i = 0; all && i < 6; i++)
      CHECK(sent[i] == sent[i + 6], "a group's frames stay together, and every group goes out once before any repeat"); }
  { FastconController c; lamps(c);
    c.set_key(2, "a1b2c3d4", false); c.set_light_kvno({4}, 2);
    c.lamp_set({3, 4}, true, 200, 0, 0, 255, -1, -1);
    c.queue_.next_tick();
    c.lamp_set({1, 4}, false, -1, -1, -1, -1, -1, -1);  // shares only light 4, whose key comes second
    CHECK(c.queue_.slots_.size() == 1, "one target");
    const auto &subs = c.queue_.slots_[0].submissions;
    CHECK(subs.size() == 2 && subs[0].rounds_left == 1 && subs[1].rounds_left == 3,
          "groups split by key: a light in both ends the older one's repeats"); }
  { FastconController c; lamps(c);
    c.set_key(2, "a1b2c3d4", false); c.set_light_kvno({2, 30}, 2);
    c.lamp_set({2, 3, 30, 60}, true, 200, 0, 0, 255, -1, -1);
    CHECK((c.queue_.slots_[0].submissions[0].group->ids == Bytes{2, 3, 30, 60}), "a group's lights in order, whatever their key");
    c.set_light_kvno({3, 60}, 2);
    c.cancel_lights({60});  // builds the smaller group {2, 3, 30} from it
    run(c, 3000);
    CHECK(c.is_queue_empty(), "the smaller group went out"); }
}

// A new command while older groups repeat and another light gets a new state all the time.
static void test_new_command_under_traffic() {
  auto wait_for = [](FastconController &c, uint8_t id) {
    int ms = 0;
    while (c.queue_.unsent_for_light(id) && ms < 5000) {
      if (ms++ % 40 == 0) c.lamp_set({100}, true, 1 + ms % 200, 255, 0, 0, -1, -1);
      run(c, 1);
    }
    return ms;
  };
  for (const int more : {0, 1}) {  // 1: an older group's repeat is half sent
    FastconController c; lamps(c);
    c.lamp_set({1, 2}, true, 200, 255, 0, 0, -1, -1); run(c, 1);
    c.lamp_set({3, 4}, true, 200, 0, 0, 255, -1, -1);
    while (sent.size() < 6u + more) run(c, 1);
    c.lamp_set({30, 60}, true, 200, 0, 255, 0, -1, -1);
    CHECK(wait_for(c, 60) < (more ? 500 : 320), "a new group does not wait for the repeats of others");
  }
  FastconController c; lamps(c);
  c.lamp_set({30, 60}, true, 200, 0, 255, 0, -1, -1);
  while (sent.size() < 4) run(c, 1);
  c.lamp_set({30}, false, -1, -1, -1, -1, -1, -1);  // must wait for the group's repeat that has begun
  CHECK(wait_for(c, 30) < 500, "a started repeat is finished first, soon");
}

static void test_queries() {
  FastconController c; lamps(c);
  c.set_query_retries(0);
  for (int id : {1, 2, 3}) { c.query_state({id}, 0); run(c, 1); }
  run(c, 5000);
  std::map<Bytes, int> n;
  for (auto &f : sent) n[f]++;
  CHECK(n.size() == 3, "three questions about different lights: all go out");
  sent.clear(); n.clear();
  for (int id : {1, 2, 3}) c.query_state({id}, 0);
  run(c, 5000);
  CHECK(sent.size() == 9, "asked at once: each with its repeats");
  sent.clear(); n.clear();
  put(c, 200, "x1");
  run(c, 1);  // the radio is busy with it
  c.query_state({1}, 0); c.queue_.next_tick(); c.query_state({1}, 0);
  run(c, 5000);
  for (auto &f : sent) n[f]++;
  CHECK(n.size() == 2, "the same question again replaces the older one");
}

static void test_full_queue() {
  FastconController c; lamps(c);
  c.set_lamps("");
  // On, off, on, then one dimming step, whose states wait behind the power-ons.
  for (int step = 0; step < 4; step++) {
    for (int id = 1; id <= 150; id++) c.lamp_set({id}, step != 1, 250 - step, 255, 0, 0, -1, -1);
    c.queue_.next_tick();
  }
  size_t waiting = 0;
  for (auto &s : c.queue_.slots_) {
    bool has = false;
    for (auto &sub : s.submissions)
      for (auto &p : sub.packets) has |= p.required && !p.sent;
    waiting += has;
  }
  CHECK(waiting == 150, "150 lights: every light's power-on is still waiting");
  CHECK(c.queue_.size() <= 150 * 3, "and the queue does not grow with every step");
}

// The lamps as they end up, from the frames sent: a lamp that is off comes on only with a power command.
struct World {
  std::array<bool, 256> on{};
  std::bitset<256> group;
  void apply(int id, const uint8_t *d, size_t n) {
    if (!(d[0] & 0x80)) on[id] = false;
    else if (n == 1 && d[0] == 0x80) on[id] = true;
  }
  void hear(const Bytes &frame) {
    Bytes b(15, 0);
    b.insert(b.end(), frame.begin(), frame.end());
    WhiteningContext w;
    whitening_init(0x25, w);
    whitening_encode(b, w);
    const bool is_long = b[15] == 0xa5 && b[16] == 0x5a;
    const size_t body = is_long ? 17 : 21, end = b.size() - (is_long ? 0 : 2);
    if ((((b[body] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 7) != 5) return;  // not a control command
    const std::array<uint8_t, 4> key{0x11, 0x22, 0x33, 0x44};
    Bytes p;
    for (size_t i = body + 4; i < end; i++) p.push_back(b[i] ^ key[(i - body) & 3]);
    if (is_long) {
      if (p[0] != 0x45) return;
      group.reset();
      for (int i = 0; i < 104 && p[2] + i < 256; i++)
        if (p[5 + (i >> 3)] >> (i & 7) & 1) group.set(p[2] + i);
    } else if ((p[0] & 15) == 2) {
      apply(p[1], &p[2], (p[0] >> 4) - 1);
    } else if ((p[0] & 15) == 3) {
      for (int id = 1; id < 256; id++)
        if (group[id]) apply(id, &p[4], (p[0] >> 4) - 3);
    }
  }
  int off(int count) {
    for (auto &f : sent) hear(f);
    sent.clear();
    int n = 0;
    for (int id = 1; id <= count; id++) n += !on[id];
    return n;
  }
};

static void test_no_lamp_left_off() {
  for (const int n : {40, 60, 100}) {  // a scene lamp by lamp, then groups dimmed: more than the queue holds
    FastconController c; many_lamps(c);
    for (int id = 1; id <= n; id++) c.lamp_set({id}, true, 200, 255, 0, 0, -1, -1);
    run(c, 50);
    for (int step = 0; step < 3; step++) {
      for (int id = 1; id < 60; id += 2) c.lamp_set({id, id + 1}, true, 100 - step, 0, id, 0, -1, -1);
      run(c, 50);
    }
    run(c, 300000);
    World w;
    CHECK(c.is_queue_empty() && w.off(n) == 0, "scene, then dimming in groups: every lamp is on");
  }
  // on_delivery commands lamp 7 again while the entity's turn-on is being queued.
  Lamp l;
  l.c.set_lamps("7\t0\t43169\tA\n8\t0\t43169\tB"); l.c.set_delivery(true);
  int events = 0;
  l.c.add_on_delivery_callback([&](const DeliveryReport &r) {
    if (r.light_id == 7 && std::string(r.reason) == "superseded" && events++ < 4)
      l.c.lamp_set({7, 8}, true, 50, 0, 0, 255, -1, -1);
  });
  l.c.lamp_set({7, 8}, true, 200, 255, 0, 0, -1, -1);
  run(l.c, 2000);
  sent.clear();  // lamp 7 heard none of it
  l.state.current_values.on = true; l.light.write_state(&l.state);
  run(l.c, 60000);
  World w;
  w.on.fill(true); w.on[7] = false;
  CHECK(events > 0 && w.off(8) == 0, "a handler's command does not cost the lamp its power-on");
}

static void test_key_number_survives() {
  const std::array<uint8_t, 4> k1 = {0x11, 0x22, 0x33, 0x44};
  auto stored = [&](uint8_t id) { FastconController b; b.set_mesh_key(k1); b.setup(); return b.light_kvno(id); };
  g_flash().clear(); g_now += 100000;
  FastconController a;
  a.set_mesh_key(k1); a.setup();
  a.set_key(2, "a1b2c3d4", true); a.loop();
  g_now += 1000; a.set_light_kvno({9}, 2); a.loop();
  CHECK(stored(9) == 2, "a key number set 1 s after the last write is stored at once");
  g_flash_saves() = 0;
  for (int id = 10; id < 40; id++) { g_now += 10; a.set_light_kvno({id}, 2); a.loop(); }
  CHECK(g_flash_saves() <= 4, "many changes in a row: only a few writes");
  CHECK(stored(39) == 1, "the last ones wait");
  g_flash_saves() = 0;
  for (int i = 0; i < 6000; i++) { g_now += 100; a.set_light_kvno({9}, 1 + i % 2); a.loop(); }  // 10 min
  CHECK(g_flash_saves() <= 124, "changes all the time: one write per 5 s");
  a.set_light_kvno({39}, 1); g_now += 60000; a.loop();
  for (int i = 0; i < 5; i++) { g_now += 10; a.set_light_kvno({9}, 1 + i % 2); a.loop(); }
  g_now += 10; a.set_light_kvno({39}, 2); a.loop();
  CHECK(stored(39) == 1, "the last one waits again");
  g_now += 60000; a.loop(); g_now += 10; a.set_light_kvno({38}, 1); a.loop();
  CHECK(stored(38) == 1, "after a quiet minute a few in a row are stored at once again");
  for (int i = 0; i < 5; i++) { g_now += 10; a.set_light_kvno({9}, 1 + i % 2); a.loop(); }
  g_now += 10; a.set_light_kvno({39}, 1); a.loop();
  CHECK(stored(39) == 2, "waiting again");
  a.on_shutdown();
  CHECK(stored(39) == 1, "a planned restart stores them");
  const int saves = g_flash_saves();
  a.on_shutdown();
  CHECK(g_flash_saves() == saves, "nothing new: nothing written");
}

int main() {
  test_radio_refuses();
  test_long_refusal();
  test_two_ways_to_switch();
  test_power_commands();
  test_reply_before_write();
  test_new_command_under_traffic();
  test_groups();
  test_queries();
  test_full_queue();
  test_no_lamp_left_off();
  test_key_number_survives();
  if (failures) printf("%d FAILURE(S)\n", failures);
  else printf("ALL OK\n");
  return failures ? 1 : 0;
}
