// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of what keeps a plain ESP32 from running out of memory right after a start: lamp records in small blocks
// (fastcon_blocks.h), and events for Home Assistant that wait while little memory is free (fastcon_event_room.h), alone and
// with the controller's light entities, lamp reports and link statistics.
#include <cstdio>
#include <map>
#include <set>
#include <string>
#include <vector>
// malloc() of the lamp records, so that it can be counted and fail.
#include <cstdint>
#include <cstdlib>
#include <new>
static size_t news = 0;  // what everything else takes
void *operator new(size_t n) {
  news++;
  if (void *p = std::malloc(n)) return p;
  throw std::bad_alloc();
}
void operator delete(void *p) noexcept { std::free(p); }
void operator delete(void *p, size_t) noexcept { std::free(p); }
static size_t mallocs = 0, largest_malloc = 0, malloc_fails_after = SIZE_MAX;
static void *test_malloc(size_t n) {
  if (mallocs >= malloc_fails_after) return nullptr;
  mallocs++;
  largest_malloc = n > largest_malloc ? n : largest_malloc;
  return std::malloc(n);
}
namespace std { using ::test_malloc; }
#define malloc test_malloc
#include "fastcon_blocks.h"
#undef malloc
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_light.h"
#undef private
#undef protected
#include "esphome/core/log.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;

esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *, uint32_t) { return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0, checks = 0;
#define CHECK(cond) do { checks++; if (!(cond)) { printf("FAIL: %s (line %d)\n", #cond, __LINE__); failures++; } } while (0)

static const EventRoom::Memory PLENTY{60000, 30000}, LITTLE{20000, 9000}, VERY_LITTLE{10000, 5000}, NONE{5000, 3000};
static EventRoom::Memory memory = PLENTY;
static int measured = 0;
static EventRoom::Memory measure() { measured++; return memory; }

// ---- the records ----------------------------------------------------------------------------------------------------

static void test_blocks() {
  for (size_t lamps : {23, 60}) {
    LinkStatsTable t;
    mallocs = largest_malloc = 0;
    t.reserve(lamps);
    const size_t at_setup = mallocs;
    CHECK(t.capacity() >= lamps && t.capacity() < lamps + 4 && t.size() == 0 && t.sorted().empty());
    std::vector<const LinkStatsTable::Entry *> where;
    for (uint16_t id = 1; id <= lamps; id++) {
      t.query_aired(id, true, 1, id);
      where.push_back(t.find(id));
    }
    CHECK(mallocs == at_setup && t.size() == lamps);  // nothing more once it runs
    for (uint16_t id = 100; id < 110; id++) t.reply_heard(id, 0, id, nullptr, nullptr);  // paired later
    CHECK(largest_malloc < 1024 && mallocs <= at_setup + 3 && t.size() == std::min<size_t>(lamps + 10, 64));
    if (lamps == 23)
      for (uint16_t id = 1; id <= lamps; id++) CHECK(t.find(id) == where[id - 1] && t.find(id)->queries() == 1);
    const size_t before = mallocs;
    t.reset();
    for (uint16_t id = 1; id <= lamps; id++) t.query_aired(id, true, 1, id);
    CHECK(mallocs == before && t.find(1)->queries() == 1);  // the same memory, and nothing left in it
  }
  LinkStatsTable many;
  many.reserve(255);
  CHECK(many.capacity() == LinkStatsTable::LIGHTS_MAX);
}

static void test_no_memory_for_a_record() {
  mallocs = 0;
  malloc_fails_after = 0;
  LinkStatsTable t;
  t.reserve(10);
  t.query_aired(1, true, 1, 1);
  t.reply_heard(1, 0, 2, nullptr, nullptr);
  CHECK(t.size() == 0 && t.find(1) == nullptr);
  LampReports none;
  none.question(1, false, false, 1);
  CHECK(!none.add(1, 1) && none.size() == 0);
  malloc_fails_after = 1;
  for (uint16_t id = 1; id <= 5; id++) t.reply_heard(id, 0, id, nullptr, nullptr);
  CHECK(t.size() == 4 && t.find(1) == nullptr && t.find(5)->replies == 1);  // the oldest made room
  mallocs = 0;
  LampReports r;
  for (uint8_t id = 1; id <= 8; id++) CHECK(r.add(id, id));
  CHECK(!r.add(9, 9));  // the lights' own lamps are never pushed out
  malloc_fails_after = SIZE_MAX;
  CHECK(r.add(9, 9) && r.size() == 9);
}

// ---- when an event may go -------------------------------------------------------------------------------------------

static void test_gap() {
  CHECK(EventRoom::gap(PLENTY) == 0 && EventRoom::gap({UINT32_MAX, UINT32_MAX}) == 0);
  CHECK(EventRoom::gap(LITTLE) == 500 && EventRoom::gap({60000, 6000}) == 500);
  CHECK(EventRoom::gap(VERY_LITTLE) == 5000 && EventRoom::gap({60000, 3000}) == 5000);
  CHECK(EventRoom::gap(NONE) == EventRoom::CLOSED && EventRoom::gap({60000, 1000}) == EventRoom::CLOSED);
  CHECK(EventRoom::gap({5500, 3000}) == 30000 && EventRoom::gap({60000, 1500}) == 30000);
}

static void test_room() {
  for (uint32_t start : {5000u, 0xffffffffu - 20000u}) {
    memory = NONE;
    EventRoom first;  // also if it would be the very first event
    CHECK(!first.take(EventRoom::LAMP, start, measure) && !first.take(EventRoom::LAMP, start + 60000, measure));
    EventRoom e;
    memory = PLENTY;
    for (int i = 0; i < 100; i++) CHECK(e.take(EventRoom::LINK, start, measure));  // as if it weren't there
    memory = LITTLE;
    uint32_t now = start;
    std::map<int, std::vector<uint32_t>> went;
    std::vector<int> order;
    measured = 0;
    for (uint32_t t = 0; t < 60000; t += 5)
      for (int k = 0; k < EventRoom::KINDS; k++) {
        if (k == EventRoom::LAMP && t % 50 != 0) continue;  // it comes less often, and still has its turn
        now = start + t;
        if (e.take(static_cast<EventRoom::Kind>(k), now, measure)) { went[k].push_back(t); order.push_back(k); }
      }
    CHECK(measured <= 60000 / 50 + 200);
    CHECK(order.size() >= 105 && order.size() <= 120);
    for (int k = 0; k < EventRoom::KINDS; k++) CHECK(went[k].size() >= order.size() / 4 - 1);
    for (size_t i = 1; i < order.size(); i++) CHECK(order[i] == (order[i - 1] + 1) % EventRoom::KINDS);
    // One that waited and doesn't come any more holds nobody up.
    size_t alone = 0;
    for (uint32_t t = 60000; t < 90000; t += 5) alone += e.take(EventRoom::LINK, start + t, measure);
    CHECK(alone >= 58);
    memory = NONE;
    for (uint32_t t = 90000; t < 400000; t += 5) CHECK(!e.take(EventRoom::LAMP, start + t, measure));
    memory = PLENTY;
    CHECK(e.take(EventRoom::LAMP, start + 400050, measure) && !e.tight());
  }
}

// A heap that stays in small pieces: nothing in the first half minute, then one now and then, each kind in turn.
static void test_scarce() {
  for (uint32_t start : {5000u, 0xffffffffu - 20000u}) {
    EventRoom e;
    memory = {60000, 1500};
    std::vector<std::pair<uint32_t, int>> went;
    for (uint32_t t = 0; t < 300000; t += 5)
      for (int k : {0, 1, 2})
        if (e.take(static_cast<EventRoom::Kind>(k), start + t, measure)) went.push_back({t, k});
    CHECK(went.size() >= 9 && went.size() <= 10 && went[0].first >= 30000);
    for (size_t i = 1; i < went.size(); i++)
      CHECK(went[i].first - went[i - 1].first >= 30000 && went[i].second == (went[i - 1].second + 1) % 3);
  }
}

// A heap that hovers around the limit: still one now and then, and never while there is no room.
static void test_hovering() {
  for (uint32_t flip : {1000u, 20000u}) {
    for (const EventRoom::Memory &low : {EventRoom::Memory{5000, 3000}, EventRoom::Memory{60000, 1000}}) {
      EventRoom e;
      size_t went = 0;
      for (uint32_t t = 0; t < 3600000; t += 5) {
        const bool none = (t / flip) % 2 != 0;
        memory = none ? low : EventRoom::Memory{5200 + (low.free > 5200 ? 54800u : 0u), low.block < 1024 ? 1100u : 3000u};
        if (e.take(EventRoom::LINK, 5000 + t, measure)) {
          went++;
          CHECK(t >= 30000 && (!none || t % flip < EventRoom::MEASURE_MS));
        }
      }
      CHECK(went >= 80 && went <= 120);
    }
  }
}

// ---- the bridge -----------------------------------------------------------------------------------------------------

struct Rig {
  FastconController c;
  std::vector<std::unique_ptr<FastconLight>> lights;
  std::vector<std::unique_ptr<light::LightState>> states;
  std::vector<std::pair<uint32_t, std::string>> events;  // when and which
  explicit Rig(int lamps, uint32_t start = 1000000) {
    g_now = start;
    memory = PLENTY;
    c.set_mesh_key({0x11, 0x22, 0x33, 0x44});
    c.memory_ = measure;
    c.set_ask_after_start(true);
    c.add_on_lamp_report_callback([this](const LampReport &r) { events.push_back({g_now, "lamp " + r.light_id}); });
    c.add_on_light_entity_callback([this](const LightEntityReport &r) { events.push_back({g_now, "light " + r.light_ids}); });
    c.add_on_link_stats_callback([this](const LinkStatsReport &r) { events.push_back({g_now, "link " + std::to_string(r.light_id)}); });
    for (int id = 1; id <= lamps; id++) {
      lights.emplace_back(new FastconLight(id));
      states.push_back(std::make_unique<light::LightState>());
      lights.back()->set_controller(&c);
      lights.back()->set_state_from_replies(true);
      lights.back()->set_color_interlock(true);
      lights.back()->setup_state(states.back().get());
      lights.back()->setup();
    }
    c.setup();
  }
  void run(uint32_t ms) {
    for (uint32_t i = 0; i < ms; i += 5) { g_now += 5; c.loop(); }
  }
  std::set<std::string> all() const {
    std::set<std::string> out;
    for (auto &e : events) out.insert(e.second);
    return out;
  }
  // Two programs connect, and one reads the signals.
  void connect() {
    c.announce();
    run(300);
    c.announce();
    for (size_t i = 0; i < lights.size(); i++) c.link_stats_.reply_heard(i + 1, 0, g_now, nullptr, nullptr);
    c.link_stats({});
  }
};

static void test_the_first_minutes() {
  for (int lamps : {23, 60}) {
    Rig r(lamps, lamps == 23 ? 1000000 : 0xffffffffu - 8000u);
    CHECK(r.c.link_stats_.capacity() >= static_cast<size_t>(lamps));
    r.c.hold_asking(3600000);  // only the events here
    // Enough memory: all at once, as ever.
    r.connect();
    r.run(50 * (2 * lamps + 10));
    CHECK(r.all().size() == 3 * static_cast<size_t>(lamps));
    r.run(10000);
    r.events.clear();
    // Little: one every half second, all of them in the end, and the kinds in turn.
    memory = LITTLE;
    const size_t mark = r.events.size();
    r.connect();
    r.run(5000);
    std::set<std::string> kinds;
    for (auto &e : r.events) kinds.insert(e.second.substr(0, 4));
    CHECK(r.events.size() >= 8 && r.events.size() <= 12 && kinds.size() == 3);
    // No room at all for a while: nothing goes, nothing is lost.
    const size_t so_far = r.events.size();
    memory = NONE;
    r.run(60000);
    CHECK(r.events.size() == so_far);
    memory = VERY_LITTLE;
    r.run(60000);
    CHECK(r.events.size() >= so_far + 11 && r.events.size() <= so_far + 13);
    memory = LITTLE;
    r.run(lamps * 3 * 720);
    CHECK(r.all().size() == 3 * static_cast<size_t>(lamps));
    for (size_t i = mark + 1; i < r.events.size(); i++) CHECK(r.events[i].first - r.events[i - 1].first >= 500);
    r.events.clear();
    r.run(5000);
    CHECK(r.events.empty() && r.c.link_report_queue_.empty() && r.c.entity_left_ == 0);
  }
}

// While the lamps wait for room, they keep their order.
static void test_lamps_keep_their_turn() {
  Rig r(23);
  r.c.hold_asking(3600000);
  memory = LITTLE;
  r.c.lamp_report({});
  r.run(60000);
  std::vector<int> ids;
  for (auto &e : r.events) if (e.second.substr(0, 5) == "lamp ") ids.push_back(atoi(e.second.c_str() + 5));
  CHECK(ids.size() == 23);
  for (size_t i = 1; i < ids.size(); i++) CHECK(ids[i] == ids[i - 1] % 23 + 1);
}

// A program that asks again and again before the last answer is complete: the lights and lamps at the end still come.
static void test_asked_again_and_again() {
  Rig r(23);
  r.c.hold_asking(3600000);
  memory = VERY_LITTLE;
  for (int i = 0; i < 40; i++) {
    r.c.announce();
    r.run(10000);
  }
  CHECK(r.all().size() == 46);
}

// A single event, such as the answer to a command, never waits long while the bridge only has little memory all the time.
static void test_a_single_event_is_not_late() {
  Rig r(3);
  r.c.hold_asking(3600000);
  memory = LITTLE;
  r.c.lamp_report({});
  r.run(10000);
  r.events.clear();
  const uint32_t t = g_now;
  r.c.link_stats({2});
  r.run(1000);
  CHECK(r.events.size() == 1 && r.events[0].first - t <= 10);
}

// No room: the lights aren't even described, since that takes memory. Waiting for the turn: each is described twice at most.
static void test_nothing_is_built_without_room() {
  Rig r(23);
  r.c.hold_asking(3600000);
  size_t described = 0;
  for (auto &light : r.c.lights_)
    light = [&described, old = light](LightEntityReport &e) { described++; return old(e); };
  r.c.lights_.insert(r.c.lights_.begin() + 1, 5, [&described](LightEntityReport &) { described++; return false; });  // internal ones
  r.run(1000);
  memory = NONE;
  r.c.announce();
  r.run(1000);
  const size_t before = news;
  r.run(5000);
  CHECK(news == before && described == 0 && r.events.empty());
  memory = LITTLE;
  r.run(2200);
  CHECK(r.events.size() >= 4);  // the internal ones take no turn
  r.run(60000);
  CHECK(r.all().size() == 46 && described >= 28 && described <= 2 * 23 + 5);
}

// Without anything that asks by itself no memory is taken for the statistics before it is needed.
static void test_no_reserve_without_questions() {
  FastconController c;
  c.set_mesh_key({1, 2, 3, 4});
  FastconLight l(1);
  l.set_controller(&c);
  c.setup();
  CHECK(c.link_stats_.capacity() == 0);
}

int main() {
  test_blocks();
  test_no_memory_for_a_record();
  test_gap();
  test_room();
  test_scarce();
  test_hovering();
  test_the_first_minutes();
  test_lamps_keep_their_turn();
  test_asked_again_and_again();
  test_a_single_event_is_not_late();
  test_nothing_is_built_without_room();
  test_no_reserve_without_questions();
  printf("memory: %d checks, %d failures\n", checks, failures);
  return failures != 0;
}
