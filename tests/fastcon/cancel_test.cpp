// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Host test: a new command for a light, alone or in a group, ends the older commands and questions for it, whichever
// target they were queued on, and leaves other lights' alone.
#include <cstdio>
#include <map>
#include <random>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
namespace esphome { uint32_t g_now = 0; }
using esphome::g_now;
using C = esphome::fastcon::FastconController;
using Ids = std::vector<uint8_t>;
static std::vector<std::vector<uint8_t>> sent;
static std::vector<uint8_t> cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { sent.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }
static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, #cond); failures++; } } while (0)

static void run(C &c, int ms) { for (int i = 0; i < ms; i++) { g_now++; c.loop(); } }
static std::vector<uint8_t> P(const char *name) { return std::vector<uint8_t>(name, name + 2); }
static std::string air() { std::string s; for (auto &f : sent) s += std::string(f.begin(), f.begin() + 2) + " "; return s; }
static void one(C &c, uint8_t id, const char *state, const char *power = nullptr) {
  if (power != nullptr)
    c.queueCommand(id, P(power), true);
  c.queueCommand(id, P(state));
}
static void group(C &c, const Ids &ids, const char *select, const char *state, const char *power = nullptr) {
  C::CommandScope scope(&c, ids);
  uint32_t owner = 0x1000;
  for (uint8_t id : ids)
    owner = owner * 31 + id;
  c.queueCommand(C::TARGET_TEMP_GROUP, P(select), true, owner);
  if (power != nullptr)
    c.queueCommand(C::TARGET_TEMP_GROUP, P(power), true, owner);
  c.queueCommand(C::TARGET_TEMP_GROUP, P(state), false, owner);
}
static void start(C &c, int repeats) { sent.clear(); c.set_mesh_key({0x11, 0x22, 0x33, 0x44}); c.set_repeats(repeats); }

static void test_queue() {
  { // a group ends its member's repeats, not another light's
    C c; start(c, 3);
    one(c, 1, "a1"); one(c, 20, "z1"); run(c, 60);
    group(c, {1, 3}, "gs", "g1");
    run(c, 3000);
    CHECK(air().rfind("a1") < air().find("gs"));
    CHECK(sent.size() == 1 + 3 + 6);
  }
  { // a single light ends the repeats of a group it is in
    C c; start(c, 3);
    group(c, {1, 3}, "gs", "g1"); run(c, 200);
    CHECK(air().find("g1") != std::string::npos);
    one(c, 1, "a1");
    const size_t at = sent.size();
    run(c, 3000);
    std::string later;
    for (size_t i = at; i < sent.size(); i++) later += std::string(sent[i].begin(), sent[i].begin() + 2) + " ";
    CHECK(later.size() >= 9 && later.substr(later.size() - 9) == "a1 a1 a1 ");
    CHECK(later.find("g1", later.find("a1")) == std::string::npos);
  }
  { // a group not sent yet still goes out once, for its other lights, and before the newer command
    C c; start(c, 2);
    one(c, 50, "x1"); c.loop();
    group(c, {1, 3}, "gs", "g1"); c.loop();
    one(c, 1, "a1");
    run(c, 3000);
    CHECK(air() == "x1 gs g1 a1 x1 a1 ");
  }
  { // an unsent state for a light is dropped when a group takes over, its power-on is not
    C c; start(c, 1);
    one(c, 50, "x1"); c.loop();
    one(c, 1, "a1", "ap"); c.loop();
    group(c, {1, 3}, "gs", "g1");
    run(c, 3000);
    CHECK(air() == "x1 ap gs g1 ");
  }
  { // the same in one loop pass, back and forth between the targets
    C c; start(c, 2);
    one(c, 1, "a1"); group(c, {1, 3}, "gs", "g1"); one(c, 1, "a2");
    run(c, 3000);
    CHECK(air() == "gs g1 a2 a2 ");
  }
  { // two states for one light in one loop pass: only the second
    C c; start(c, 2);
    one(c, 1, "a1", "ap"); one(c, 1, "a2");
    run(c, 3000);
    CHECK(air() == "ap a2 ap a2 ");
  }
  { // and with something newer on another target in between, the newer one still ends last
    C c; start(c, 2);
    group(c, {1, 3}, "gs", "g1"); one(c, 1, "a1"); group(c, {1, 3, 4}, "hs", "h1"); one(c, 3, "b1");
    group(c, {1, 3}, "gs", "g2");
    run(c, 3000);
    CHECK(air().size() >= 12 && air().substr(air().size() - 12) == "gs g2 gs g2 " && air().find("b1") == std::string::npos);
  }
  { // a command for a stored group or the whole mesh: which lights is unknown, so the order decides
    C c; start(c, 3);
    one(c, 1, "a1");
    { C::CommandScope scope(&c, {0}); c.queueCommand(C::TARGET_SDK, P("m1"), true); }
    run(c, 3000);
    CHECK(air() == "a1 m1 m1 m1 ");
    sent.clear();
    { C::CommandScope scope(&c, {0}); c.queueCommand(C::TARGET_SDK, P("m2"), true); }
    run(c, 5);
    one(c, 1, "a2");
    run(c, 3000);
    CHECK(air() == "m2 a2 a2 a2 ");
  }
}

// lamp_set on frames as sent: decode is not needed, the bookkeeping of the queue is checked.
static std::string queued(C &c, uint8_t id) {  // "p" = power, "s" = state, per packet for this light on its own target
  std::string out;
  for (auto &slot : c.queue_.slots_)
    if (slot.target == id)
      for (auto &sub : slot.submissions)
        for (auto &p : sub.packets)
          out += p.required ? "p" : "s";
  return out;
}
static bool group_queued(C &c) {
  for (auto &slot : c.queue_.slots_)
    if (slot.target == C::TARGET_TEMP_GROUP && !slot.submissions.empty())
      return true;
  return false;
}
static Ids group_ids(C &c) {  // the lights of the oldest group waiting
  for (auto &slot : c.queue_.slots_)
    if (slot.target == C::TARGET_TEMP_GROUP && !slot.submissions.empty() && slot.submissions.front().group)
      return slot.submissions.front().group->ids;
  return {};
}
static void lamps(C &c) {
  start(c, 3);
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_lamps("1\t0\t43169\tA\n3\t0\t43169\tB\n4\t0\t43169\tC");
}

static void test_cancel_part_of_a_group() {
  { // not sent yet: the other lights get it as a smaller group, the cancelled one nothing
    C c; lamps(c);
    c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0);
    CHECK(group_queued(c));
    c.cancel_lights({1});
    CHECK(group_ids(c) == Ids({3, 4}) && queued(c, 1).empty() && queued(c, 3).empty() && queued(c, 4).empty());
    for (auto &p : c.queue_.slots_[0].submissions[0].packets)
      CHECK(p.lights == Ids({3, 4}));
    CHECK(c.queue_.slots_[0].submissions[0].packets.size() == 3 && !c.queue_.slots_[0].submissions[0].packets[2].required);
    c.cancel_lights({4});  // and again, down to one
    CHECK(!group_queued(c) && queued(c, 3) == "ps" && queued(c, 4).empty());
    run(c, 5000);
    CHECK(sent.size() == 6);
  }
  { // a newer command for one of the others stays the last one, and its lamp still gets the power command first
    C c; lamps(c);
    c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0); c.loop();
    sent.clear();
    C d; lamps(d);
    d.queueCommand(50, P("x1")); d.loop();
    d.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0); d.loop();
    d.queueCommand(3, P("n1"));
    d.cancel_lights({1});
    CHECK(queued(d, 3) == "ps");
    sent.clear();
    run(d, 5000);
    CHECK(!sent.empty() && air().find("n1") != std::string::npos);
    size_t n = 0;
    for (auto &f : sent) n += f == P("n1");
    CHECK(n == 3);
  }
  { // already sent once: only repeats are lost
    C c; lamps(c);
    c.lamp_set({1, 3}, true, 200, 255, 0, 0, 0, 0);
    run(c, 400);
    c.cancel_lights({1});
    CHECK(!group_queued(c) && queued(c, 3).empty());
  }
}

// The rest of a cancelled group keeps the group's place in the order, whatever else is queued.
static void test_cancel_keeps_the_order() {
  { // two groups waiting: the newer one still ends last, on every light
    C c; lamps(c);
    c.queueCommand(50, P("x1")); c.loop();
    c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0); c.loop();
    const uint32_t first = c.queue_.slots_.back().submissions.back().order;
    c.lamp_set({1, 3, 4, 5}, true, 100, 0, 255, 0, 0, 0); c.loop();
    c.cancel_lights({1});
    std::vector<uint32_t> orders;
    int states = 0;
    for (auto &slot : c.queue_.slots_)
      for (auto &sub : slot.submissions)
        if (sub.lights[3]) {
          orders.push_back(sub.order);
          for (auto &p : sub.packets)
            states += !p.required;
          CHECK(!sub.lights[1]);
        }
    CHECK(orders.size() == 2 && states == 1);
    CHECK(std::min(orders[0], orders[1]) == first && std::max(orders[0], orders[1]) > first);
    // The older one is only the power command now; cancelling another light takes it out of that as well.
    c.cancel_lights({4});
    for (auto &slot : c.queue_.slots_)
      for (auto &sub : slot.submissions)
        CHECK(!sub.lights[4] && !sub.lights[1]);
  }
  { // the rest is older than a single command queued after the group
    C c; lamps(c);
    c.queueCommand(50, P("x1")); c.loop();
    c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0); c.loop();
    c.queueCommand(3, P("n1")); c.loop();
    c.cancel_lights({1});
    run(c, 5000);
    size_t last = 0, n1 = 0;
    for (size_t i = 0; i < sent.size(); i++)
      if (sent[i] == P("n1")) { last = i; n1++; }
    CHECK(n1 == 3 && last > 0);
    CHECK(c.queue_.slots_.empty() || c.queue_.slots_[0].submissions.empty());
  }
}

// The same group twice in one loop pass, then one light cancelled: the others still get the power command.
static void test_same_group_twice() {
  C c; lamps(c);
  c.lamp_set({1, 3}, true, 200, 255, 0, 0, 0, 0);
  c.lamp_set({1, 3}, true, 100, 255, 0, 0, 0, 0);
  c.cancel_lights({1});
  CHECK(queued(c, 3) == "ps");
  C d; lamps(d);
  d.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0);
  d.lamp_set({1, 3, 4}, true, 100, 255, 0, 0, 0, 0);
  d.cancel_lights({1});
  CHECK(group_ids(d) == Ids({3, 4}) && d.queue_.slots_[0].submissions[0].packets.size() == 3);
}

// One light of a large group: the rest must not flood the queue, which would drop power commands.
static void test_cancel_in_a_large_group() {
  C c; start(c, 3);
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  std::string spec;
  std::vector<int32_t> ids;
  for (int id = 1; id <= 60; id++) {
    spec += std::to_string(id) + "\t0\t43169\tL\n";
    ids.push_back(id);
  }
  c.set_lamps(spec);
  c.lamp_set(ids, true, 200, 255, 0, 0, 0, 0);
  const size_t before = c.get_queue_size();
  c.cancel_lights({1});
  CHECK(c.get_queue_size() == before && group_ids(c).size() == 59);
  c.lamp_set({3}, true, 100, 255, 0, 0, 0, 0);
  int power = 0;
  for (auto &slot : c.queue_.slots_)
    for (auto &sub : slot.submissions)
      if (sub.lights[3])
        for (auto &p : sub.packets)
          power += p.required;
  CHECK(power >= 1);
}

static void test_power_after_a_cancel() {
  C c; lamps(c);
  c.lamp_set({1}, true, 200, 255, 0, 0, 0, 0);
  run(c, 5000);
  c.lamp_set({1}, true, 100, 255, 0, 0, 0, 0);
  CHECK(queued(c, 1) == "s");  // it is on
  c.cancel_lights({1});        // the other bridge may have switched it off
  c.lamp_set({1}, true, 50, 255, 0, 0, 0, 0);
  CHECK(queued(c, 1) == "ps");
  run(c, 5000);
  c.lamp_set({1}, true, 60, 255, 0, 0, 0, 0);
  CHECK(queued(c, 1) == "s");  // once
}

static void test_settings() {
  C c; start(c, 2);
  c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
  c.set_allow_persistent_commands(true);
  int replaced = 0;
  c.add_on_light_state_replaced_callback([&](uint8_t) { replaced++; });
  one(c, 1, "a1");
  CHECK(replaced == 1);
  c.lamp_config("history_clear", 1, 0, 0, "");  // changes no light
  CHECK(replaced == 1);
  run(c, 3000);
  int state = 0;
  for (auto &f : sent) state += f == P("a1");
  CHECK(state == 2 && sent.size() == 4);
}

static void test_identify() {
  C c; lamps(c);
  c.lamp_identify({1, 3}, 5);
  run(c, 10);
  CHECK(c.identify_jobs_.size() == 1 && c.identify_jobs_[0].ids.size() == 2);
  one(c, 1, "a1");
  CHECK(c.identify_jobs_.size() == 1 && c.identify_jobs_[0].ids == Ids{3});
  c.cancel_lights({3});
  CHECK(c.identify_jobs_.empty());
  run(c, 20000);
  CHECK(!sent.empty() && sent.back() == P("a1"));
}

// A blink may have left the light off: the command that ends the job brings the power command.
static void test_command_during_a_blink() {
  C c; lamps(c);
  c.lamp_set({1, 3}, true, 200, 255, 0, 0, 0, 0);
  run(c, 5000);
  c.lamp_identify({1, 3}, 3);
  c.lamp_set({1}, true, 90, 255, 0, 0, 0, 0);  // before the first blink: nothing to repair
  CHECK(queued(c, 1) == "s");
  run(c, 400);  // blink-off is out
  c.lamp_set({3}, true, 90, 255, 0, 0, 0, 0);
  CHECK(queued(c, 3) == "ps" && c.identify_jobs_.empty());
  run(c, 5000);
  c.lamp_set({3}, true, 80, 255, 0, 0, 0, 0);
  CHECK(queued(c, 3) == "s");
}

// An on_delivery handler that commands or cancels the lights a blink is being sent to.
static void test_handler_during_a_blink() {
  for (int kind = 0; kind < 3; kind++) {
    C c; lamps(c);
    c.set_delivery(true);
    bool armed = false;
    c.add_on_delivery_callback([&](const esphome::fastcon::DeliveryReport &r) {
      if (!armed)
        return;
      armed = false;
      if (kind == 0)
        c.cancel_lights({1});
      else if (kind == 1)
        c.cancel_lights({1, 3, 4});
      else
        c.lamp_set({1}, false, -1, -1, -1, -1, -1, -1);
    });
    c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0);
    armed = true;
    c.lamp_identify({1, 3, 4}, 1);
    c.lamps_loop_(g_now);
    CHECK(!armed && !c.identify_sending_ && !c.settings_command_ && c.identify_now_.empty());
    CHECK(queued(c, 3).empty() == (kind == 1));
    if (kind == 0) CHECK(queued(c, 1).empty());
    CHECK(c.identify_jobs_.size() == (kind == 1 ? 0u : 1u));
    if (kind != 1) CHECK(c.identify_jobs_[0].ids == Ids({3, 4}));
    run(c, 3000);
    CHECK(c.identify_jobs_.empty());
    if (kind == 2) CHECK(!c.lamp_states_[1].on);
  }
}

static void test_cancel_lights() {
  C c; start(c, 3);
  int commanded = 0;
  c.add_on_light_commanded_callback([&](uint8_t) { commanded++; });
  one(c, 50, "x1"); c.loop();
  one(c, 1, "a1", "ap"); one(c, 3, "b1");
  CHECK(commanded == 3);
  c.cancel_lights({1});
  run(c, 3000);
  CHECK(commanded == 3 && air().find('a') == std::string::npos && air().find("b1") != std::string::npos);
}

static void test_questions() {
  auto fresh = [](C &c) {
    start(c, 1);
    c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
    g_now += 100000;
  };
  { // all its lights commanded: nothing more is asked, also when the question has not gone out yet
    C c; fresh(c);
    one(c, 50, "x1"); c.loop();
    CHECK(c.query_and_listen({1, 3}, 10));
    CHECK(c.query_retry_list_.size() == 1);
    group(c, {1, 3}, "gs", "g1");
    CHECK(c.query_retry_list_.empty());
    run(c, 9000);
    CHECK(air() == "x1 gs g1 ");
  }
  { // one of them: the others are still asked
    C c; fresh(c);
    CHECK(c.query_and_listen({1, 3}, 10));
    run(c, 300);
    one(c, 1, "a1");
    CHECK(c.query_retry_list_.size() == 1 && c.query_retry_list_[0].waiting == std::vector<uint16_t>{3});
    const size_t before = sent.size();
    run(c, 9000);
    CHECK(sent.size() == before + 1 + 2);
  }
  { // another light's command changes nothing; a whole-mesh one ends every question about the state
    C c; fresh(c);
    CHECK(c.query_and_listen({1, 3}, 10));
    one(c, 20, "z1");
    CHECK(c.query_retry_list_.size() == 1 && c.query_retry_list_[0].waiting.size() == 2);
    C::CommandScope scope(&c, {0});
    c.queueCommand(C::TARGET_SDK, P("m1"), true);
    CHECK(c.query_retry_list_.empty());
  }
  { // history is not about the state
    C c; fresh(c);
    c.history_query({1}, 0, 10);
    CHECK(c.query_retry_list_.size() == 1);
    one(c, 1, "a1");
    CHECK(c.query_retry_list_.size() == 1);
  }
  { // another bridge's command ends the questions and the delivery here
    C c; fresh(c);
    c.set_delivery(true);
    c.lamp_set({1, 3}, true, 200, 0, 0, 0, 0, 0);
    CHECK(c.deliveries_.size() == 2);
    CHECK(c.query_and_listen({1}, 10));
    c.cancel_lights({1});
    CHECK(c.deliveries_.size() == 1 && c.deliveries_[0].light == 3 && c.query_retry_list_.empty());
  }
  { // lamp_set with the delivery manager on, which sends its own frames
    C c; fresh(c);
    c.set_delivery(true);
    CHECK(c.query_and_listen({1}, 10));
    c.lamp_set({1}, true, 200, -1, -1, -1, -1, -1);
    CHECK(c.query_retry_list_.empty());
  }
}

// Random commands to overlapping lights and groups at random times: the last frame on air that touches a light is always
// its newest command, and every light's newest command goes out.
static void test_random() {
  std::mt19937 rng(20261223);
  for (int round = 0; round < 400; round++) {
    C c; start(c, 1 + rng() % 3);
    c.set_max_queue_size(1000);
    std::vector<Ids> lights;             // per command
    std::map<uint8_t, int> newest;       // light -> command
    std::vector<std::string> names;
    const int commands = 2 + rng() % 12;
    for (int k = 0; k < commands; k++) {
      Ids ids;
      for (uint8_t id = 1; id <= 5; id++)
        if (rng() % 3 == 0)
          ids.push_back(id);
      if (ids.empty())
        ids.push_back(1 + rng() % 5);
      const std::string state{'s', static_cast<char>('a' + k)}, sel{'g', static_cast<char>('a' + k)},
          pow{'p', static_cast<char>('a' + k)};
      if (ids.size() == 1)
        one(c, ids[0], state.c_str(), rng() % 2 ? pow.c_str() : nullptr);
      else
        group(c, ids, sel.c_str(), state.c_str(), rng() % 2 ? pow.c_str() : nullptr);
      for (uint8_t id : ids)
        newest[id] = k;
      lights.push_back(ids);
      if (rng() % 3)
        run(c, rng() % 250);
    }
    run(c, 20000);
    std::map<uint8_t, int> last;
    char selected = 0;
    bool ok = true;
    for (size_t i = 0; i < sent.size(); i++) {
      const int k = sent[i][1] - 'a';
      if (sent[i][0] == 'g') {
        selected = sent[i][1];
        continue;
      }
      if (lights[k].size() > 1)
        ok &= selected == sent[i][1];  // a group's frames follow its own selector
      for (uint8_t id : lights[k])
        last[id] = k;
    }
    for (auto &n : newest)
      ok &= last.count(n.first) && last[n.first] == n.second;
    if (!ok) {
      printf("round %d: %s\n", round, air().c_str());
      CHECK(ok);
      return;
    }
  }
}

// The same with a queue far too small for it, and lights cancelled now and then. Groups may be dropped then, but an older
// state never follows a newer one for the same light, a group's state never goes out under another group's selector, a
// cancelled light gets nothing older than the cancel, and a light's own newest command always goes out.
static void test_random_overflow() {
  std::mt19937 rng(20261224);
  int groups_lost = 0;
  for (int round = 0; round < 400; round++) {
    C c; start(c, 1 + rng() % 3);
    c.set_max_queue_size(2 + rng() % 6);
    std::vector<Ids> lights;
    std::map<uint8_t, int> newest, floor;  // light -> its newest command; -> the oldest one it may still get
    std::map<uint8_t, int> last, state_of;  // on air: any frame, a state
    std::vector<bool> aired(26);
    char selected = 0;
    bool ok = true;
    size_t seen = 0;
    auto check = [&]() {
      for (; seen < sent.size(); seen++) {
        const int k = sent[seen][1] - 'a';
        if (sent[seen][0] == 'g') {
          selected = sent[seen][1];
          continue;
        }
        if (lights[k].size() > 1)
          ok &= selected == sent[seen][1];
        if (sent[seen][0] == 's')
          aired[k] = true;
        for (uint8_t id : lights[k]) {
          // (Two commands in one loop pass share a submission, power commands included, so only states are ordered.)
          ok &= sent[seen][0] != 's' || !state_of.count(id) || state_of[id] <= k;
          if (sent[seen][0] == 's')
            state_of[id] = k;
          ok &= lights[k].size() > 1 || !floor.count(id) || k >= floor[id];
          last[id] = k;
        }
      }
    };
    const int commands = 6 + rng() % 20;
    for (int k = 0; k < commands; k++) {
      Ids ids;
      for (uint8_t id = 1; id <= 8; id++)
        if (rng() % 4 == 0)
          ids.push_back(id);
      if (ids.empty())
        ids.push_back(1 + rng() % 8);
      const std::string state{'s', static_cast<char>('a' + k)}, sel{'g', static_cast<char>('a' + k)},
          pow{'p', static_cast<char>('a' + k)};
      lights.push_back(ids);
      if (ids.size() == 1)
        one(c, ids[0], state.c_str(), rng() % 2 ? pow.c_str() : nullptr);
      else
        group(c, ids, sel.c_str(), state.c_str(), rng() % 2 ? pow.c_str() : nullptr);
      for (uint8_t id : ids)
        newest[id] = k;
      if (rng() % 2)
        run(c, rng() % 60);
      check();
      if (rng() % 6 == 0) {
        const uint8_t id = 1 + rng() % 8;
        c.cancel_lights({id});
        floor[id] = k + 1;
        newest.erase(id);
      }
    }
    run(c, 20000);
    check();
    ok &= c.is_queue_empty();
    for (auto &n : newest) {
      if (lights[n.second].size() == 1)
        ok &= last.count(n.first) && last[n.first] == n.second && aired[n.second];
      else
        groups_lost += !aired[n.second];
    }
    if (!ok) {
      printf("overflow round %d: %s\n", round, air().c_str());
      CHECK(ok);
      return;
    }
  }
  CHECK(groups_lost > 0);  // the bound was at work
  printf("overflow: %d lights whose newest command, a group's, was dropped\n", groups_lost);
}

static void mesh(C &c, const char *name) {  // a room scene or a command for a stored group: nobody knows for which lamps
  C::CommandScope scope(&c, {0});
  c.queueCommand(C::TARGET_SDK, P(name), true);
}
static void six_lamps(C &c, int repeats) {
  lamps(c);
  std::string spec;
  for (int id = 1; id <= 6; id++) spec += std::to_string(id) + "\t0\t43169\tL\n";
  c.set_lamps(spec);
  c.set_repeats(repeats);
}
static bool drains(C &c, int ms) {
  for (int i = 0; i < ms && !c.queue_.empty(); i += 5) { g_now += 5; c.loop(); }
  return c.queue_.empty();
}

// A group, a command for the whole mesh, one of the group's lamps taken over by the other bridge, another group: whatever
// the timing, all of it goes out, and a lamp that has nothing to do with it doesn't wait.
static void test_cancel_never_locks() {
  int stuck = 0, runs = 0;
  for (int repeats : {2, 3})
    for (int scene = 0; scene <= 200; scene += 40)
      for (int cancel = 0; cancel <= 200; cancel += 25)
        for (int next = 0; next <= 700; next += 50) {
          C c; six_lamps(c, repeats);
          c.lamp_set({1, 3, 4}, true, 200, 255, 0, 0, 0, 0); run(c, scene);
          mesh(c, "m1"); run(c, cancel);
          c.cancel_lights({1}); run(c, next);
          c.lamp_set({5, 6}, true, 200, 0, 255, 0, 0, 0); run(c, 5);
          const size_t at = sent.size();
          c.queueCommand(50, P("x1")); run(c, 600);
          bool aired = false;
          for (size_t i = at; i < sent.size(); i++) aired |= sent[i] == P("x1");
          runs++;
          stuck += !aired || !drains(c, 20000);
        }
  if (stuck) printf("  %d of %d timings lock up\n", stuck, runs);
  CHECK(stuck == 0);
}

// Anything in any order, also from handlers: the queue always runs empty, and an older command never repeats after a newer
// one for one of its lamps.
static void test_random_drain() {
  int stuck = 0, late = 0, blocked = 0;
  for (unsigned seed = 1; seed <= 6000; seed++) {
    std::mt19937 rnd(seed);
    auto pick = [&](int n) { return static_cast<int>(rnd() % n); };
    C c; six_lamps(c, 1 + pick(3));
    if (pick(2)) {  // two mesh keys: a group is one submission with a selector and a command for each
      c.set_key(2, "a1b2c3d4", false);
      c.set_light_kvno({4, 5}, 2);
    }
    c.set_group_selects(1 + pick(3));
    if (pick(4) == 0) c.set_max_queue_size(12);
    bool handler = false;
    if (pick(2))
      c.add_on_light_commanded_callback([&](uint8_t id) {
        if (handler || pick(6)) return;
        handler = true;
        const uint8_t to = pick(2) && id ? id : 1 + pick(6);
        if (pick(4) == 0) mesh(c, "m9"); else c.queueCommand(to, P("h1"));
        handler = false;
      });
    const bool pairs = pick(2);  // small groups that often have no lamp in common, in quick succession
    for (int n = 4 + pick(12); n > 0; n--) {
      std::vector<int32_t> ids;
      if (pairs) { const int first = 1 + 3 * pick(2); ids = {first, first + 1, first + 2}; }
      for (int id = 1; id <= 6 && !pairs; id++) if (pick(3) == 0) ids.push_back(id);
      if (ids.empty()) ids.push_back(1 + pick(6));
      const uint8_t one_id = 1 + pick(6);
      switch (pick(8)) {
        case 0: case 1: case 2: c.lamp_set(ids, pick(4) != 0, 50 + pick(200), 255, 0, 0, 0, 0); break;
        case 3: c.queueCommand(one_id, P("s1")); break;
        case 4: mesh(c, "m1"); break;
        case 5: { C::CommandScope scope(&c, {0}); c.queueCommand(C::TARGET_BROADCAST, P("b1"), pick(2) != 0); break; }
        case 6: if (pick(3)) c.cancel_lights({one_id}); else c.cancel_lights({0}); break;
        default: c.query_state(ids, 0);
      }
      if (pick(3)) run(c, pick(pairs || pick(2) ? 200 : 600));
      // Whatever waits, something can go now.
      std::vector<uint8_t> next;
      uint32_t target;
      c.queue_.next_tick();
      blocked += !c.queue_.peek(next, target) && !c.queue_.empty();
      // No older command for a lamp has repeats left once a newer one is queued.
      for (auto &a : c.queue_.slots_) for (auto &x : a.submissions)
        for (auto &b : c.queue_.slots_) for (auto &y : b.submissions)
          late += static_cast<int32_t>(y.order - x.order) > 0 && esphome::fastcon::CommandQueue::overlap_(x.lights, y.lights) &&
                  (x.rounds_left > 1 || (x.first_pass_done && !x.started()));
    }
    if (!drains(c, 60000)) { if (stuck++ < 3) printf("  seed %u: %u packets stay\n", seed, (unsigned) c.queue_.size()); }
  }
  if (stuck || late || blocked) printf("  %d of 6000 runs lock up, %d times nothing can go, %d old repeats\n", stuck, blocked, late);
  CHECK(blocked == 0);
  CHECK(stuck == 0);
  CHECK(late == 0);
}

int main() {
  test_cancel_never_locks();
  test_random_drain();
  test_queue();
  test_cancel_lights();
  test_cancel_part_of_a_group();
  test_power_after_a_cancel();
  test_cancel_keeps_the_order();
  test_same_group_twice();
  test_cancel_in_a_large_group();
  test_settings();
  test_identify();
  test_command_during_a_blink();
  test_handler_during_a_blink();
  test_questions();
  test_random();
  test_random_overflow();
  printf(failures ? "%d FAILED\n" : "ALL OK\n", failures);
  return failures != 0;
}
