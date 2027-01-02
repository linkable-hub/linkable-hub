// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// The light show component on the real FastCon controller: the frames on air are decoded and heard by made-up lamps.
// The user's commands during a show, no questions to lamps, Stop, the maximum time, a radio that refuses and a restart in
// the middle of a show.
#include <algorithm>
#include <array>
#include <cstdio>
#include <functional>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>
#define private public
#define protected public
#include "light_shows.h"
#include "fastcon_group_light.h"
#include "fastcon_light.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"
#include "esphome/core/log.h"

namespace esphome {
uint32_t g_now = 0;
namespace fastcon { extern volatile MessageNumbers::Rtc numbers_rtc; }
}
using namespace esphome;
using namespace esphome::fastcon;
using namespace esphome::light_shows;
using light::ColorMode;
using Values = light::LightColorValues;
using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 4>;

static int failures = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); failures++; } } while (0)

static Bytes cur;
static bool radio_ok = true;
static std::function<void(const Bytes &)> on_air;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return radio_ok ? 0 : 1; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { if (radio_ok) on_air(cur); return radio_ok ? 0 : 1; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static const Key KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};

// A frame, decoded without the controller's help.
struct Heard {
  enum { LAMP, GROUP, SELECT, QUERY, OTHER } kind{OTHER};
  uint8_t id{0};
  std::set<int> ids;
  Bytes data;
  uint32_t at{0};
};
static Heard decode(const Bytes &rf) {
  Heard h;
  h.at = g_now;
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return h;
  const bool lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = lng ? 2 : 6, n = lng ? 18 : 12;
  if ((dw[at + 2] ^ HDR_KEY[2]) != KEY[3]) return h;
  Bytes p(n);
  for (size_t i = 0; i < n; i++) p[i] = dw[at + 4 + i] ^ KEY[i & 3];
  if (lng && p[0] == 0x45) {
    h.kind = Heard::SELECT;
    for (int i = 0; i < 104; i++) if ((p[5 + (i >> 3)] >> (i & 7)) & 1) h.ids.insert(p[2] + i);
  } else if (lng) {
    h.kind = Heard::QUERY;
    h.data = p;
    if (p[0] == 0 && p[1] == 0x40)
      for (int i = 0; i < 104; i++) if ((p[5 + (i >> 3)] >> (i & 7)) & 1) h.ids.insert(p[4] + i);
  } else if ((p[0] & 0x0f) == 2) {
    h.kind = Heard::LAMP; h.id = p[1];
    h.data.assign(p.begin() + 2, p.begin() + 2 + (p[0] >> 4) - 1);
  } else if ((p[0] & 0x0f) == 3 && p[3] == 0xFD) {
    h.kind = Heard::GROUP;
    h.data.assign(p.begin() + 4, p.begin() + 4 + (p[0] >> 4) - 3);
  }
  return h;
}

struct Lamp {
  bool on{false}, selected{false};
  Bytes last;
  Bytes full = {0x7f, 0, 0, 0, 0x7f, 0x7f};  // what it would show when on
  Bytes answer() const {
    Bytes a = full;
    a[0] = on ? a[0] & 0x7f : 0;
    if (a[4] | a[5]) a[4] = a[5] = 0xff;  // as RGBW lamps report white
    return a;
  }
};
static const Bytes DARK = {0}, WARM = {0xFF, 0, 0, 0, 0x7f, 0x7f}, RED6 = {0xFF, 0, 0xFF, 0, 0, 0}, BLUE6 = {0xFF, 0xFF, 0, 0, 0, 0};

// Breathing for 20 s, and a fast one.
static Bytes pack(uint16_t period, uint32_t time) {
  Bytes d = {'L', 'S', 1, 0, 1, 0, 1, 0, 2, 0, 100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0};
  for (int i = 0; i < 2; i++) d.push_back(period >> (8 * i));
  for (int i = 0; i < 4; i++) d.push_back(time >> (8 * i));
  d.push_back(0); d.push_back(0);
  return d;
}
static const Bytes CALM = pack(4000, 20000), FAST = pack(300, 6000), LONG = pack(4000, 600000);
static Bytes BROKEN = CALM;

static Values rgb(float r, float g, float b) {
  Values v;
  v.mode = ColorMode::RGB; v.on = true; v.brightness = 1; v.red = r; v.green = g; v.blue = b;
  return v;
}
static Values white() { Values v; v.mode = ColorMode::WHITE; v.on = true; v.brightness = 1; return v; }
static Values off() { Values v; v.mode = ColorMode::RGB; v.on = false; return v; }

struct Entity {
  std::unique_ptr<FastconLight> out;
  light::LightState state;
  bool dirty{false};
  explicit Entity(FastconLight *l) : out(l) {
    state.values_changed = [this]() { dirty = true; out->update_state(&state); };
    out->setup_state(&state);
  }
  void set(const Values &v) { state.remote_values.target.reset(); state.current_values = v; state.values_changed(); }
};

// A bridge with the lamps 11..16 in its show, and entities for 11..14 and a group light for 15 and 16.
struct Bridge {
  FastconController c;
  LightShows shows;
  text_sensor::TextSensor status;
  std::map<int, std::unique_ptr<Entity>> e;
  std::map<int, Lamp> *lamps;
  std::vector<Heard> air;
  std::vector<ShowReport> told;
  explicit Bridge(std::map<int, Lamp> &l, bool delivery = false, uint32_t max_ms = 600000,
                  const std::function<void(FastconController &)> &before_shows = nullptr) : lamps(&l) {
    on_air = [this](const Bytes &f) { this->hear(decode(f)); };
    radio_ok = true;
    c.set_mesh_key(KEY);
    c.set_delivery(delivery);
    shows.set_controller(&c);
    shows.set_status_sensor(&status);
    shows.set_max_run_time(max_ms);
    shows.add_on_show_callback([this](const ShowReport &r) { told.push_back(r); });
    std::vector<uint8_t> a, b;
    for (int i = 0; i < 6; i++) { shows.add_lamp(11 + i, 0, 43169); (i % 2 ? b : a).push_back(i); }
    shows.set_part(1, a); shows.set_part(2, b); shows.set_part(3, {0});
    shows.add_show("calm", "Calm", CALM.data(), CALM.size());
    shows.add_show("fast", "Fast", FAST.data(), FAST.size());
    shows.add_show("long", "Long", LONG.data(), LONG.size());
    shows.add_show("broken", "Broken", BROKEN.data(), BROKEN.size());
    for (int id = 11; id <= 14; id++) {
      auto *x = new FastconLight(id);
      x->set_controller(&c);
      x->set_color_interlock(true);
      e[id] = std::make_unique<Entity>(x);
    }
    auto *g = new FastconGroupLight();
    g->set_controller(&c);
    g->set_color_interlock(true);
    g->set_light_ids({15, 16});
    g->set_type_code(43169);
    e[0] = std::make_unique<Entity>(g);
    c.setup();
    if (before_shows) before_shows(c);
    shows.setup();
    for (auto &x : e) x.second->out->setup();
  }
  void boot(const std::map<int, Values> &v = {}) {
    for (auto &x : e) x.second->set(v.count(x.first) ? v.at(x.first) : off());
    run(200);
  }
  void hear(const Heard &h) {
    air.push_back(h);
    if (h.kind == Heard::SELECT) for (auto &l : *lamps) l.second.selected = h.ids.count(l.first) != 0;
    if (h.kind != Heard::LAMP && h.kind != Heard::GROUP) return;
    for (auto &l : *lamps) {
      if (h.kind == Heard::LAMP ? l.first != h.id : !l.second.selected) continue;
      if (h.data == DARK) l.second.on = false;
      if (h.data == Bytes{0x80}) l.second.on = true;
      l.second.last = h.data;
      if (h.data.size() == 6) l.second.full = h.data;
      else if (h.data != DARK && h.data != Bytes{0x80}) l.second.full[0] = h.data[0];
    }
  }
  bool own_clock{true};  // false: as ESPHome runs the loop, every 16 ms unless a component asks for more
  void loop_once() {
    g_now += own_clock ? 1 : HighFrequencyLoopRequester::is_high_frequency() ? 2 : 16;
    for (auto &x : e) if (x.second->dirty) { x.second->dirty = false; x.second->out->write_state(&x.second->state); }
    for (auto &x : e) x.second->out->loop();
    shows.loop();
    c.loop();
  }
  void run(uint32_t ms) { for (const uint32_t end = g_now + ms; static_cast<int32_t>(g_now - end) < 0;) loop_once(); }
  bool run_out(uint32_t ms) { for (uint32_t i = 0; i < ms && shows.running(); i++) loop_once(); loop_once(); return !shows.running(); }
  size_t count(int kind) const { return std::count_if(air.begin(), air.end(), [&](const Heard &h) { return h.kind == kind; }); }
  // 11 white, 12 red, 13 off, 14 blue, 15 and 16 white (through their group light).
  void light_up() {
    e[11]->set(white()); e[12]->set(rgb(1, 0, 0)); e[14]->set(rgb(0, 0, 1)); e[0]->set(white());
    run(2000);
    air.clear();
  }
  bool as_before(std::set<int> not_these = {}) const {
    const std::map<int, Bytes> want = {{11, WARM}, {12, RED6}, {13, DARK}, {14, BLUE6}, {15, WARM}, {16, WARM}};
    for (const auto &w : want) {
      if (not_these.count(w.first)) continue;
      const Lamp &l = lamps->at(w.first);
      if (l.last != w.second || l.on != (w.second != DARK)) { printf("  lamp %d is wrong\n", w.first); return false; }
    }
    return true;
  }
};
static std::map<int, Lamp> new_lamps() {
  std::map<int, Lamp> l;
  for (int id = 11; id <= 20; id++) l[id].last = DARK;  // 17..20 are not in the show
  g_flash().clear(); g_flash_pending().clear(); g_log().clear();
  g_now = 1000000;
  return l;
}

// The calls of a YAML button. 0.1.0 had `acknowledge_flashes` in second place: an old call must not build and mean seconds.
template<typename... A> using Started = decltype(std::declval<esphome::light_shows::LightShows &>().start(std::declval<A>()...));
template<typename Void, typename... A> struct Builds : std::false_type {};
template<typename... A> struct Builds<std::void_t<Started<A...>>, A...> : std::true_type {};
using Ids = std::vector<int32_t>;
static_assert(Builds<void, const char *>::value && Builds<void, const char *, int>::value && Builds<void, const char *, unsigned>::value && Builds<void, const char *, int, Ids>::value, "calls of now");
static_assert(!Builds<void, const char *, bool>::value && !Builds<void, const char *, bool, int>::value && !Builds<void, const char *, bool, int, Ids>::value, "calls of 0.1.0");

static void test_whole_show() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot();
  CHECK(b.air.empty(), "nothing is sent at boot");
  b.light_up();
  CHECK(b.status.state == "off", "status before: %s", b.status.state.c_str());
  CHECK(b.shows.start("calm"), "starts");
  CHECK(b.status.state == "playing: calm", "status: %s", b.status.state.c_str());
  b.run(8000);
  CHECK(lamps[13].on, "a lamp that was off plays along");
  CHECK(b.count(Heard::GROUP) > 40, "shared commands (%zu)", b.count(Heard::GROUP));
  CHECK(b.run_out(30000), "ends by itself");
  CHECK(b.as_before(), "every lamp as before");
  CHECK(b.status.state == "off", "status after: %s", b.status.state.c_str());
  CHECK(b.count(Heard::QUERY) == 0 && b.count(Heard::OTHER) == 0, "no question went out");
  for (int id = 17; id <= 20; id++) CHECK(lamps[id].last == DARK && !lamps[id].on, "lamp %d is not in the show", id);
  size_t most = 0;
  for (size_t i = 0, k = 0; i < b.air.size(); i++) {
    while (k < b.air.size() && b.air[k].at - b.air[i].at < 1000) k++;
    most = std::max(most, k - i);
  }
  CHECK(most <= 20, "%zu commands in the busiest second", most);
  CHECK(b.c.power_needed_[13] && !b.c.power_needed_[12], "the lamp that is off again needs its power command");
  // The entities still say what they said, and the next command to the lamp that was off switches it on.
  CHECK(b.e[11]->state.current_values.on && !b.e[13]->state.current_values.on, "the entities are untouched");
  b.air.clear();
  b.e[13]->set(rgb(1, 0, 0));
  b.run(1500);
  CHECK(lamps[13].on && lamps[13].last == RED6, "on again after the show");
  // The group light right after a show: its own selector goes out, though a show chose lamps last.
  b.shows.start("calm"); b.run(4000); b.shows.stop(); b.run_out(5000);
  b.air.clear();
  b.e[0]->set(rgb(1, 0, 0));
  b.run(1500);
  // Lamps that the show chose must hear that they are not meant now: as many selectors first as after any other group.
  int first = 0;
  for (const Heard &h : b.air) { if (h.kind == Heard::GROUP) break; first += h.kind == Heard::SELECT; }
  CHECK(first == b.c.group_selects(), "%d selectors before the group's first command", first);
  CHECK(lamps[15].last == RED6 && lamps[16].last == RED6 && lamps[12].last == RED6 && lamps[11].last == WARM && lamps[14].last == BLUE6,
        "the group light reaches its lamps only");
}

static void test_user_commands() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  b.shows.start("calm");
  b.run(5000);
  b.air.clear();
  const uint32_t at = g_now;
  b.e[12]->set(rgb(0, 0, 1));
  b.run(300);
  CHECK(b.air.size() > 2 && b.air[0].id == 12 && b.air[1].id == 12, "before anything of the show");
  const auto mine = std::find_if(b.air.begin(), b.air.end(), [](const Heard &h) { return h.kind == Heard::LAMP && h.id == 12 && h.data == BLUE6; });
  CHECK(mine != b.air.end() && mine->at - at < 250, "the user's command goes out at once");
  b.run(4000);
  CHECK(lamps[12].last == BLUE6 && b.shows.running(), "the lamp stays with the user, the show goes on");
  // The same state as the entity shows already: still a command.
  b.e[14]->set(rgb(0, 0, 1));
  b.run(4000);
  CHECK(lamps[14].last == BLUE6, "the same state again still takes the lamp");
  b.e[0]->set(off());
  b.run(4000);
  CHECK(!lamps[15].on && !lamps[16].on, "a group light takes its lamps");
  b.shows.stop();
  CHECK(b.run_out(4000), "stops");
  CHECK(lamps[12].last == BLUE6 && !lamps[15].on && b.as_before({12, 15, 16}), "the user's states stay, the rest is given back");

  // Lamps by ID, without an entity.
  auto l2 = new_lamps();
  Bridge d(l2);
  d.boot(); d.light_up();
  d.shows.start("calm"); d.run(5000);
  d.c.lamp_set({11}, false, -1, -1, -1, -1, -1, -1, -1);
  d.c.lamp_raw({12}, "ff00ff000000", false);
  d.run(4000);
  CHECK(!l2[11].on && l2[12].last == RED6 && d.shows.running(), "lamp_set and lamp_raw");
  // Everything off: the show has no lamp left and ends.
  for (auto &x : d.e) x.second->set(off());
  d.run(3000);
  CHECK(!d.shows.running() && d.status.state == "off", "no lamp left: over");
  for (int id = 11; id <= 16; id++) CHECK(!l2[id].on, "lamp %d is off", id);
}

static void test_other_traffic() {
  auto lamps = new_lamps();
  Bridge b(lamps, true);  // with the delivery manager, which asks lamps
  b.boot(); b.light_up();
  b.c.delivery_cancel({});  // of the group light
  b.c.lamp_set({11}, true, 255, -1, -1, -1, -1, -1, -1);
  b.run(30);
  CHECK(b.shows.start("calm"), "starts while a command is on its way");
  b.run(1500);
  b.air.clear();
  b.c.query_state({11, 12}, 5);
  b.c.lamp_info({12});
  b.c.listen(10);
  b.c.start_pairing({30}, 60, "", "", false);
  CHECK(!b.c.pairing_, "no pairing and no listening in the middle of a show");
  CHECK(!b.c.query_and_listen({11}, 5), "refused");
  b.run(6000);
  CHECK(b.count(Heard::QUERY) == 0, "no question went out (%zu)", b.count(Heard::QUERY));
  CHECK(b.shows.running() && lamps[11].last.size() == 6, "the show runs");
  CHECK(b.c.light_recently_commanded(12, 5000) && !b.c.light_recently_commanded(18, 5000), "answers now would be the show");
  b.shows.stop();
  CHECK(b.run_out(4000), "stops");
  CHECK(b.count(Heard::QUERY) == 0 && b.c.delivery_pending() == 1, "the command from before the show waited");
  b.run(1000);
  CHECK(b.count(Heard::QUERY) > 0, "and is checked now");
  b.air.clear();
  b.c.delivery_cancel({});
  b.run(3000);
  b.air.clear();
  b.c.query_state({12}, 5);
  b.run(2000);
  CHECK(b.count(Heard::QUERY) > 0, "questions are possible again");
  // Pairing first: the show is refused.
  b.c.stop_pairing();
  b.c.start_pairing({30}, 60, "", "", false);
  if (b.c.pairing_ && !b.c.listen_only_)
    CHECK(!b.shows.start("calm") && b.status.state.find("refused: pairing") == 0, "no show while pairing");
  else
    CHECK(false, "pairing did not start");
}

// Lamp timers: refused during a show, and a command that is still running when a show starts ends.
static void test_timers() {
  const Bytes list(15, 0);
  for (int stage = 0; stage < 4; stage++) {  // nothing on air yet, asked, answered, written
    auto lamps = new_lamps();
    Bridge b(lamps);
    std::vector<std::string> results;
    b.c.add_on_timers_callback([&](int32_t light, const std::string &r, const ColorTimerList &) {
      CHECK(light == 12, "light %d", (int) light);
      results.push_back(r);
      if (results.size() == 1) b.c.timers_read(12);  // an automation that tries again at once
    });
    b.c.set_allow_persistent_commands(true);
    b.boot(); b.light_up();
    auto op = [&](uint8_t o) { return std::count_if(b.air.begin(), b.air.end(), [&](const Heard &h) { return h.kind == Heard::QUERY && h.data[1] == o; }); };
    b.c.timer_clear(12, 1);
    b.c.timer_job_.timer.hour = 5;  // a change, though the list is empty
    if (stage > 0) b.run(300);
    if (stage > 1) b.c.timers_reply_(12, b.c.light_kvno(12), list);
    if (stage > 2) b.run(300);
    CHECK((op(0x55) > 0) == (stage > 0) && (op(0x53) > 0) == (stage > 2), "stage %d: %d questions, %d writes", stage, (int) op(0x55), (int) op(0x53));
    const auto asked = op(0x55);
    CHECK(b.shows.start("calm"), "stage %d: the show starts", stage);
    b.c.timers_reply_(12, b.c.light_kvno(12), list);  // an answer in the same moment
    b.run(8000);
    CHECK(op(0x55) == asked, "stage %d: no question during the show", stage);
    CHECK((op(0x53) > 0) == (stage > 2), "stage %d: and no new write", stage);
    CHECK(results == std::vector<std::string>({stage > 2 ? "not_confirmed" : "no_answer", "refused"}), "stage %d: %zu results", stage, results.size());
    b.c.timer_clear(12, 1);
    b.c.color_timer_query(12, 5);
    b.run(3000);
    CHECK(results.size() == 3 && results[2] == "refused" && op(0x55) == asked && !b.c.pairing_, "stage %d: refused during the show", stage);
    CHECK(b.shows.running(), "stage %d: the show goes on", stage);
    b.shows.stop();
    CHECK(b.run_out(4000) && b.as_before(), "stage %d: every lamp as before", stage);
    b.c.timers_read(12);
    b.run(4000);
    CHECK(op(0x55) > asked, "stage %d: possible again after it", stage);
  }
}

// Resends and "failed" wait for the end of the show, and go on then as if no time had passed.
static void test_delivery_waits() {
  auto lamps = new_lamps();
  Bridge b(lamps, true);
  std::vector<DeliveryReport> reports;
  b.c.add_on_delivery_callback([&](const DeliveryReport &r) { reports.push_back(r); });
  b.c.add_delivery_no_readback(18);
  b.boot(); b.light_up();
  b.c.delivery_cancel({});
  reports.clear();
  auto sent = [&](int id) { return std::count_if(b.air.begin(), b.air.end(), [&](const Heard &h) { return h.kind == Heard::LAMP && h.id == id; }); };
  b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);  // not in the show, 20 s before it
  b.run(20000);
  CHECK(b.shows.start("long"), "starts");
  b.run(3000);
  b.c.lamp_set({12}, true, 255, 0, 0, 255, -1, -1);  // in the show, during it
  b.c.lamp_set({18}, true, 255, 0, 0, 255, -1, -1);  // one that never answers: a fixed number of resends
  b.run(3000);
  CHECK(lamps[12].last == BLUE6 && lamps[18].last == BLUE6, "the commands themselves go out");
  b.air.clear();
  // A linked bridge hears a lamp that is in the show: that says nothing about the command.
  b.run(200000);
  CHECK(sent(12) == 0 && sent(17) == 0 && sent(18) == 0, "nothing is sent again (%d %d %d)", (int) sent(12), (int) sent(17), (int) sent(18));
  CHECK(b.count(Heard::QUERY) == 0, "nothing is asked");
  CHECK(reports.empty() && b.c.delivery_pending() == 3, "nothing gave up (%zu reports, %zu pending)", reports.size(), b.c.delivery_pending());
  b.c.delivery_reply_(12, 0, {0xC0, 9, 9, 9, 0, 0}, 1);
  CHECK(b.c.delivery_pending() == 3 && reports.empty(), "an answer during the show counts for nothing");
  b.shows.stop();
  CHECK(b.run_out(4000), "stops");
  const uint32_t end = g_now;
  b.air.clear();
  b.run(1500);
  CHECK(sent(12) > 0 && b.count(Heard::QUERY) > 0, "after the show it goes on");
  // At the times it would have had without the show: lamp 12 after 1, 2, 4 and 8 s, lamp 17 (20 s old) after 32 s.
  b.run(7500);
  CHECK(sent(12) >= 12 && sent(17) == 0, "with the same waits as before: 4 resends, of 3 frames or more (%d; %d)", (int) sent(12), (int) sent(17));
  b.run(6000);
  CHECK(sent(17) > 0, "lamp 17 when its time comes");
  CHECK(std::count_if(reports.begin(), reports.end(), [](const DeliveryReport &r) { return r.light_id == 18 && r.state == "unconfirmed"; }) == 1,
        "the fixed resends are done");
  b.run(141500);
  CHECK(std::none_of(reports.begin(), reports.end(), [](const DeliveryReport &r) { return r.state == "failed"; }), "not failed after %u s", (g_now - end) / 1000);
  b.run(30000);
  for (int id : {12, 17})
    CHECK(std::count_if(reports.begin(), reports.end(), [&](const DeliveryReport &r) {
            return r.light_id == id && r.state == "failed" && r.reason == "no_reply" && r.elapsed_ms >= 180000 && r.elapsed_ms < 181000; }) == 1,
          "lamp %d: failed after 180 s without the show", id);
}

// Two shows, one right after the other: a delivery waits for both.
static void test_delivery_waits_for_two_shows() {
  auto lamps = new_lamps();
  Bridge b(lamps, true);
  std::vector<DeliveryReport> reports;
  b.boot(); b.light_up();
  b.c.delivery_cancel({});
  b.c.add_on_delivery_callback([&](const DeliveryReport &r) { reports.push_back(r); });
  b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);
  b.run(1000);
  b.shows.start("long"); b.run(150000);
  CHECK(b.shows.start("long"), "the second takes over");
  b.run(100000);
  b.shows.stop(); b.run_out(5000);
  b.run(170000);
  CHECK(reports.empty() && b.c.delivery_pending() == 1, "not failed 171 s after the command, without the shows");
  b.run(12000);
  CHECK(reports.size() == 1 && reports[0].state == "failed" && reports[0].elapsed_ms < 181000, "but after 180 s");
}

// A show that starts right after pairing: the time between two loop passes is held back once, not by both.
static void test_delivery_waits_for_pairing_and_a_show() {
  auto lamps = new_lamps();
  Bridge b(lamps, true);
  b.boot(); b.light_up();
  b.c.delivery_cancel({});
  b.c.start_pairing({200}, 60, "", "", false);
  b.run(100);
  b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);
  b.run(1600);
  g_now += 16;
  b.c.stop_pairing();
  CHECK(b.shows.start("long"), "starts");
  b.run(3000);
  b.shows.stop();
  CHECK(b.run_out(4000) && b.c.delivery_pending() == 1, "stops");
  auto &d = b.c.deliveries_[0];
  CHECK(d.attempts == 1 && d.paused + d.paused_ms == b.c.show_ended_at_ - d.created, "%u + %u of %u ms", d.paused, d.paused_ms,
        b.c.show_ended_at_ - d.created);
  b.run(1100);
  CHECK(d.attempts == 2 && !d.forward, "its first resend is direct (%d)", (int) d.attempts);
  b.c.delivery_cancel({});
  // The show ends a little after the time that the loop pass counts with.
  CHECK(b.shows.start("long"), "starts again");
  b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);
  b.run(1000);
  const uint32_t pass = g_now;
  g_now += 3;
  b.c.show_end();
  b.c.delivery_loop_(pass);
  CHECK(b.c.delivery_pending() == 1, "it has not failed");
  auto &e = b.c.deliveries_[0];
  e.paused_ms = 5000;  // more than its age: never as if it were 49 days old
  b.c.delivery_attempt_(e, pass);
  CHECK(!e.forward, "nor is it sent relayed");
}

// A lamp_set over a linked bridge: it sends the command, this one stops its own (components/bridge_link).
static void test_linked_bridge() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  auto over_link = [&](uint8_t id, bool on, int bri, int r, int g, int bl) {
    b.c.cancel_lights({id});
    b.c.show_lamp_elsewhere(id, on, bri, r, g, bl, -1, -1);
    lamps[id].on = on;
    lamps[id].last = !on ? DARK : r < 0 ? WARM : Bytes{static_cast<uint8_t>(0x80 | (bri * 127 + 127) / 255), (uint8_t) bl, (uint8_t) r, (uint8_t) g, 0, 0};
  };
  b.shows.start("calm"); b.run(5000);
  over_link(12, true, 255, 0, 0, 255);
  b.air.clear();
  b.run(3000);
  CHECK(b.shows.running() && lamps[12].last == BLUE6, "the lamp leaves the show");
  for (const auto &h : b.air) CHECK(h.id != 12 && !h.ids.count(12), "and is not named again");
  b.shows.stop(); b.run_out(5000);
  CHECK(lamps[12].last == BLUE6 && b.as_before({12}), "and keeps what it got");
  // The next show gives that back, not what this bridge had sent before.
  b.shows.start("calm"); b.run(5000); b.shows.stop(); b.run_out(5000);
  CHECK(lamps[12].last == BLUE6 && b.as_before({12}), "also after the next show");
  // Given in part, on top of the last one; and off.
  over_link(12, true, 128, -1, -1, -1);
  over_link(11, false, -1, -1, -1, -1);
  b.shows.start("calm"); b.run(5000); b.shows.stop(); b.run_out(5000);
  CHECK((lamps[12].last == Bytes{0x80 | 64, 0xFF, 0, 0, 0, 0}) && !lamps[11].on, "brightness only, and off");
}

// Lamps that wait in the queue go before the show, also while the queue gives nothing out.
static void test_queue_first() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  b.shows.start("long"); b.run(5000);
  // The queue holds light commands back while the bridge listens for an answer. No listening starts during a show, so
  // this is set by hand.
  b.c.set_listen_priority_ms(3000);
  b.c.pairing_ = b.c.listen_only_ = true;
  b.c.query_aired_ = true;
  b.c.query_aired_at_ = g_now;
  b.c.pairing_until_ = g_now + 60000;
  b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);
  b.run(60);
  b.air.clear();
  b.run(1000);
  CHECK(!b.c.queue_.empty(), "the command is held back");
  CHECK(b.air.empty(), "so the show sends nothing either (%zu)", b.air.size());
  b.c.pairing_ = b.c.listen_only_ = false;
  b.run(500);
  CHECK(!b.air.empty() && b.air[0].id == 17, "then the command goes first");
}

static void test_fast_loop() {
  // As ESPHome runs the loop: only while a show runs it is asked to run faster.
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  b.own_clock = false;
  CHECK(!HighFrequencyLoopRequester::is_high_frequency(), "the usual loop before");
  b.shows.start("long");
  CHECK(HighFrequencyLoopRequester::is_high_frequency(), "fast during the show");
  b.run(4000);
  b.air.clear();
  b.run(10000);
  CHECK(b.air.size() > 180 && b.air.size() <= 200, "%zu commands in 10 s", b.air.size());
  b.shows.stop();
  const uint32_t t = g_now;
  while (b.shows.running()) b.loop_once();
  printf("   stop with the fast loop: six lamps given back in %u ms\n", g_now - t);
  b.run(20);
  CHECK(!HighFrequencyLoopRequester::is_high_frequency() && b.as_before(), "the usual loop after");
  b.shows.start("long"); b.run(3000);
  { FastconController::CommandScope scope(&b.c, {0}); b.c.queueCommand(0, b.c.lamp_frame(30, {0x80})); }
  b.run(100);
  CHECK(!b.shows.running() && !HighFrequencyLoopRequester::is_high_frequency(), "also after a scene");
}

static void test_scene_and_settings() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  b.shows.start("calm"); b.run(5000);
  // A setting (such as the lamps' clock) goes to the whole mesh and changes no light: the show goes on.
  b.c.settings_command_ = true;
  b.c.queueCommand(0, b.c.lamp_frame(30, {0x80}));
  b.c.settings_command_ = false;
  b.run(500);
  CHECK(b.shows.running(), "settings do not end a show");
  // A scene: nobody knows which lamps it changed, so the show ends and touches nothing.
  { FastconController::CommandScope scope(&b.c, {0}); b.c.queueCommand(0, b.c.lamp_frame(30, {0x80})); }
  b.run(200);
  CHECK(!b.shows.running(), "a scene ends the show");
  b.air.clear();
  b.run(3000);
  CHECK(b.air.empty(), "and nothing is sent over it");
}

static void test_stop_and_limits() {
  for (uint32_t at : {1u, 400u, 950u, 1300u, 2400u, 5000u, 9000u}) {
    auto lamps = new_lamps();
    Bridge b(lamps);
    b.boot(); b.light_up();
    b.shows.start("long");
    b.run(at);
    b.shows.stop();
    const uint32_t t = g_now;
    CHECK(b.run_out(5000) && g_now - t < 2500, "stop after %u ms takes %u ms", at, g_now - t);
    CHECK(b.as_before(), "stop after %u ms: as before", at);
    b.air.clear();
    b.run(2000);
    CHECK(b.air.empty(), "stop after %u ms: silent", at);
  }
  auto lamps = new_lamps();
  Bridge b(lamps, false, 12000);
  b.boot(); b.light_up();
  uint32_t t = g_now;
  b.shows.start("long");
  CHECK(b.run_out(20000) && g_now - t < 14000 && b.as_before(), "max_run_time ends it after %u ms", g_now - t);
  t = g_now;
  b.shows.start("long", 5);
  CHECK(b.run_out(20000) && g_now - t < 7000, "seconds ends it earlier, after %u ms", g_now - t);
  t = g_now;
  b.shows.start("long", 3600);
  CHECK(b.run_out(20000) && g_now - t < 14000, "seconds can't make it longer, %u ms", g_now - t);
  // The radio refuses everything for a while: still over in time, and given back once it works.
  t = g_now;
  b.shows.start("long");
  b.run(4000);
  radio_ok = false;
  b.run(12000);
  CHECK(b.shows.running() && b.status.state == "restoring", "waits to give the lamps back (%s)", b.status.state.c_str());
  CHECK(HighFrequencyLoopRequester::is_high_frequency(), "at first with the fast loop");
  b.run(30000);
  CHECK(b.shows.running() && b.status.state == "restoring" && !HighFrequencyLoopRequester::is_high_frequency(),
        "still waits, but no longer with the fast loop");
  radio_ok = true;
  CHECK(b.run_out(20000) && b.as_before(), "given back once the radio works");
}

static void test_pause() {
  auto lamps = new_lamps();
  Bridge b(lamps, false, 60000);
  b.boot(); b.light_up();
  b.told.clear();
  b.shows.pause(); b.shows.resume();
  CHECK(b.told.empty() && b.status.state == "off", "nothing to pause");
  b.shows.start("calm");
  CHECK(b.told.size() == 1 && b.told[0].state == "playing" && b.told[0].show == "calm" && b.told[0].name == "Calm", "told: playing");
  CHECK(b.told[0].length_s >= 22 && b.told[0].length_s <= 25 && !b.told[0].until_stopped && b.told[0].elapsed_s == 0, "%u s", b.told[0].length_s);
  b.run(6000);
  b.shows.pause();
  CHECK(b.shows.paused() && b.shows.running() && b.status.state == "paused: calm", "status: %s", b.status.state.c_str());
  CHECK(b.told.back().state == "paused" && b.told.back().elapsed_s == 6, "told: %s %u", b.told.back().state.c_str(), b.told.back().elapsed_s);
  CHECK(!HighFrequencyLoopRequester::is_high_frequency(), "the usual loop is enough");
  b.run(3000);
  b.air.clear();
  b.run(20000);
  CHECK(b.air.empty(), "silent in the pause");
  // A command in the pause takes the lamp out, as during the show.
  b.e[12]->set(rgb(0, 0, 1));
  b.run(3000);
  CHECK(lamps[12].last == BLUE6 && b.shows.paused(), "the user's command in the pause");
  b.told.clear();
  b.shows.resume();
  CHECK(b.status.state == "playing: calm" && b.told.size() == 1 && b.told[0].state == "playing" && b.told[0].elapsed_s == 6, "goes on");
  CHECK(HighFrequencyLoopRequester::is_high_frequency(), "with the fast loop");
  b.run(10000);
  CHECK(b.shows.running(), "the pause did not count");
  CHECK(b.run_out(12000) && b.as_before({12}) && lamps[12].last == BLUE6, "ends, and the user's lamp stays");
  CHECK(b.told.size() == 3 && b.told[1].state == "restoring" && b.told[2].state == "off" && b.told[2].show == "calm", "told: the end");
  // Stop in the pause, also by a scene.
  b.e[12]->set(rgb(1, 0, 0)); b.run(1000);
  b.shows.start("long"); b.run(5000); b.shows.pause(); b.run(5000);
  uint32_t t = g_now;
  b.told.clear();
  b.shows.stop();
  b.run(50);
  CHECK(b.told.size() == 1 && b.told[0].state == "restoring" && b.told[0].elapsed_s == 5, "told without the pause");
  CHECK(HighFrequencyLoopRequester::is_high_frequency(), "the fast loop again, to give back");
  CHECK(b.run_out(5000) && g_now - t < 2500 && b.as_before() && b.status.state == "off", "stop in the pause takes %u ms", g_now - t);
  // A pause that nobody ends.
  b.shows.start("long"); b.run(5000); b.shows.pause();
  t = g_now;
  b.run(55000);
  CHECK(b.shows.paused(), "may last a while");
  CHECK(b.run_out(10000) && g_now - t < 63000 && b.as_before(), "but not for ever: over after %u ms", g_now - t);
  // Another show in the pause plays.
  b.shows.start("long"); b.run(5000); b.shows.pause();
  b.shows.start("fast");
  CHECK(!b.shows.paused() && b.status.state == "playing: fast" && b.told.back().show == "fast", "the next one plays");
  CHECK(b.run_out(15000) && b.as_before(), "and ends");
}

static void test_list() {
  auto lamps = new_lamps();
  Bridge b(lamps, false, 60000);
  b.boot();
  b.told.clear(); b.air.clear();
  b.shows.announce();
  b.run(500);
  CHECK(b.told.size() == 4, "three good shows and what runs (%zu)", b.told.size());
  CHECK(b.told[0].state == "listed" && b.told[0].show == "calm" && b.told[0].length_s >= 22 && b.told[0].length_s <= 25, "calm: %u s", b.told[0].length_s);
  CHECK(b.told[2].show == "long" && b.told[2].length_s == 60 && !b.told[2].until_stopped, "no longer than max_run_time");
  CHECK(b.told[3].state == "off" && b.told[3].show.empty() && b.air.empty(), "nothing runs, nothing is sent");
  b.shows.start("calm", 10, {11, 12}); b.run(3000); b.shows.pause();
  b.told.clear();
  b.shows.announce();
  b.run(500);
  CHECK(b.told.size() == 4 && b.told[3].state == "paused" && b.told[3].elapsed_s == 3 && b.told[3].length_s == 10, "what runs, `seconds` counts");
}

// Little free memory, as right after a start: the list waits and comes slowly, and nothing of it is lost.
static fastcon::EventRoom::Memory g_memory{100000, 50000};
static void test_list_with_little_memory() {
  auto lamps = new_lamps();
  Bridge b(lamps, false, 60000);
  b.boot();
  b.c.memory_ = [] { return g_memory; };
  b.told.clear();
  g_memory = {5000, 3000};
  b.shows.announce();
  b.run(20000);
  CHECK(b.told.empty(), "no room, nothing is built (%zu)", b.told.size());
  g_memory = {12000, 6000};
  b.run(4000);
  CHECK(b.told.size() == 1, "one at a time (%zu)", b.told.size());
  b.run(20000);
  CHECK(b.told.size() == 4 && b.told[0].show == "calm" && b.told[1].show == "fast" && b.told[2].show == "long" && b.told[3].state == "off",
        "the whole list, in order (%zu)", b.told.size());
  b.run(20000);
  CHECK(b.told.size() == 4, "once");
  g_memory = {100000, 50000};
  b.shows.announce();
  b.run(500);
  CHECK(b.told.size() == 8, "fast again with enough memory (%zu)", b.told.size());
  // Asked again and again before the list is complete: all of it still comes.
  b.told.clear();
  g_memory = {12000, 6000};
  for (int i = 0; i < 10; i++) {
    b.shows.announce();
    b.run(9000);
  }
  for (const char *show : {"calm", "fast", "long"})
    CHECK(std::any_of(b.told.begin(), b.told.end(), [&](const auto &r) { return r.show == show; }), "%s is told", show);
  CHECK(std::any_of(b.told.begin(), b.told.end(), [](const auto &r) { return r.state == "off"; }), "what runs now is told");
  b.run(60000);
  g_memory = {100000, 50000};
  b.told.clear();
  b.shows.announce();
  b.run(1000);
  CHECK(b.told.size() == 4 && b.told[0].show == "calm" && b.told[3].state == "off", "in order again the next time");
}

static void test_refused() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  CHECK(!b.shows.start("nothing") && b.status.state == "refused: no such show", "no such show");
  CHECK(!b.shows.start("broken"), "bad bytes");
  CHECK(!b.shows.start("calm", -1), "negative seconds");
  b.run(1000);
  CHECK(b.air.empty() && !b.shows.running() && !b.c.show_running(), "nothing was sent");
  CHECK(b.shows.start("fast"), "a fast show starts like any other");
  b.run(3000);
  CHECK(!b.shows.start("nothing") && b.status.state == "playing: fast", "a refused start leaves the running show alone");
  CHECK(b.shows.start("calm"), "another show takes over");
  b.run(4000);
  b.shows.stop();
  CHECK(b.run_out(4000) && b.as_before(), "and gives back what was there before the first");
}

static void test_no_key() {
  auto lamps = new_lamps();
  Bridge b(lamps, false, 600000, [](FastconController &c) { c.key_ring_.clear(); });  // no mesh key yet
  b.boot();
  CHECK(!b.shows.start("calm") && b.status.state == std::string("refused: ") + FastconController::NO_KEY, "'%s'", b.status.state.c_str());
  CHECK(b.told.empty(), "no show is reported");
  b.run(5000);
  CHECK(b.air.empty() && !b.shows.running() && !b.c.show_running(), "nothing was sent");
  b.c.set_key(1, "11223344", true);
  CHECK(b.shows.start("calm"), "with a key it plays");
  b.run(3000);
  CHECK(!b.air.empty(), "and is sent");
  b.shows.stop();
  b.run_out(4000);
}

static void test_restart() {
  auto lamps = new_lamps();
  {
    Bridge b(lamps);
    b.boot(); b.light_up();
    b.shows.start("long");
    b.run(3000);
    b.e[12]->set(rgb(0, 0, 1));  // the user's lamp from here on
    b.run(100);
  }  // power cut, right after the user's command
  // ESPHome restores its entities as off: what the show noted counts.
  {
    Bridge b(lamps);
    b.boot();
    CHECK(b.status.state == "restoring" || b.status.state == "off", "status: %s", b.status.state.c_str());
    b.run_out(5000);
    CHECK(lamps[12].last == BLUE6 && b.as_before({12}), "given back after the restart");
    CHECK(!b.shows.running() && b.status.state == "off", "no show starts by itself");
  }
  Bridge again(lamps);
  again.boot();
  again.run(2000);
  CHECK(again.air.empty(), "only once");

  // The same without any command from the user during the show.
  { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long"); b.run(5000); }
  { Bridge b(lamps); b.boot(); b.run_out(5000); CHECK(b.as_before(), "given back, noted at the start of the show"); }

  // Cut again right after the restart, before anything was given back: the note is gone, so no endless loop.
  { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long"); b.run(5000); }
  { Bridge b(lamps); }
  Bridge third(lamps);
  third.boot();
  third.run(1000);
  CHECK(third.air.empty() && !third.shows.running(), "one try after one show");
  // A finished show leaves no note either.
  { Bridge b(lamps); b.boot(); b.shows.start("calm"); CHECK(b.run_out(40000), "ends"); }
  Bridge fourth(lamps);
  fourth.boot();
  fourth.run(1000);
  CHECK(fourth.air.empty(), "nothing to do after a show that ended");
}

static void test_unknown_state() {
  // The bridge has just started and knows only what ESPHome restored. 15 and 16 are in a group light only.
  auto lamps = new_lamps();
  for (auto &l : lamps) { l.second.on = true; l.second.last = WARM; }
  Bridge b(lamps);
  b.boot({{11, white()}, {12, rgb(1, 0, 0)}});
  CHECK(b.air.empty(), "nothing sent at boot");
  b.shows.start("calm");
  CHECK(b.run_out(40000), "ends");
  CHECK(lamps[11].last == WARM && lamps[12].last == RED6 && !lamps[13].on && !lamps[15].on, "as the entities say");
  // The group light's restored state counts for its lamps.
  Bridge g(lamps);
  g.boot({{0, rgb(1, 0, 0)}});
  g.shows.start("calm");
  CHECK(g.run_out(40000), "ends");
  CHECK(lamps[15].last == RED6 && lamps[16].last == RED6 && !lamps[11].on, "as the group light says");
}

// Lamp reports and the bridge's own readback beside shows. The lamps answer what they show, unless `silent`.
static Bytes answer_frame(uint8_t addr, const Bytes &data, uint8_t seq) {
  Bytes p = {addr, 0x00, static_cast<uint8_t>(data.size() << 4)};
  p.insert(p.end(), data.begin(), data.end());
  p.resize(18, 0);
  uint8_t hdr[4] = {0x40, seq, KEY[3], 0x00};
  hdr[3] = hdr[0] + hdr[1] + hdr[2];
  for (auto b : p) hdr[3] += b;
  Bytes f(22);
  for (int i = 0; i < 4; i++) f[i] = hdr[i] ^ HDR_KEY[i];
  for (int i = 0; i < 18; i++) f[4 + i] = p[i] ^ KEY[i & 3];
  return f;
}
struct Reporting {
  Bridge &b;
  std::vector<LampReport> all;
  std::map<int, LampReport> last;
  std::set<int> silent;
  size_t seen{0};
  uint8_t seq{0};
  explicit Reporting(Bridge &bridge) : b(bridge) {
    b.c.add_on_lamp_report_callback([this](const LampReport &r) { all.push_back(r); last[std::stoi(r.light_id)] = r; });
    b.c.set_readback(5000, 20000);
    b.c.report_setup_();  // after setup() here
  }
  void run(uint32_t ms) {
    for (uint32_t i = 0; i < ms; i++) {
      b.loop_once();
      for (; seen < b.air.size(); seen++)
        if (b.air[seen].kind == Heard::QUERY)
          for (int id : std::set<int>(b.air[seen].ids))
            if (!silent.count(id)) {
              const Bytes f = answer_frame(id, b.lamps->at(id).answer(), ++seq);
              b.c.pairing_handle_frame_(f.data(), f.size(), true);
            }
    }
  }
  void clear() { all.clear(); b.air.clear(); seen = 0; }
  size_t count(const char *verdict) const { return std::count_if(all.begin(), all.end(), [&](const LampReport &r) { return r.verdict == verdict; }); }
  std::string wanted(int id) const {
    const LampReport &r = last.at(id);
    return r.expected_on + " " + r.expected_brightness + " " + r.expected_red + " " + r.expected_green + " " + r.expected_blue;
  }
};

static void test_reports() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up(); r.clear();
  r.run(40000);
  for (int id = 11; id <= 16; id++) CHECK(r.last.count(id) && r.last[id].verdict == "confirmed", "lamp %d before: %s", id, r.last[id].verdict.c_str());
  std::map<int, std::string> before;
  for (int id = 11; id <= 16; id++) before[id] = r.wanted(id);
  CHECK(before[12] == "true 255 255 0 0" && before[13] == "false    ", "expected before: %s; %s", before[12].c_str(), before[13].c_str());

  r.clear(); g_log().clear();
  CHECK(b.shows.start("long"), "starts");
  CHECK(b.c.asking_held(), "nothing is asked during a show");
  r.run(4000);
  for (int id = 11; id <= 16; id++)
    CHECK(r.last[id].verdict == "unknown" && r.wanted(id) == "    ", "lamp %d in the show: %s, expected %s", id, r.last[id].verdict.c_str(), r.wanted(id).c_str());
  b.c.hold_asking(1000);  // a shorter hold that ends during the show
  r.run(60000);
  // A linked bridge still hears lamps: that is the show.
  b.c.remote_answer(12, {0x20, 0, 0, 0, 0xff, 0xff}, -60, true);
  r.run(60000);
  CHECK(b.c.asking_held() && b.count(Heard::QUERY) == 0, "no question went out");
  for (const auto &line : g_log()) CHECK(line.find("is refused") == std::string::npos, "and none was tried: %s", line.c_str());
  CHECK(r.last[12].red == "255" && r.last[12].verdict == "unknown", "the show is no answer of the lamp (%s)", r.last[12].red.c_str());
  CHECK(r.all.size() < 14, "no stream of events (%zu)", r.all.size());
  // The user takes a lamp: that is expected from here on, and checked after the show.
  b.e[12]->set(rgb(0, 0, 1));
  r.run(3000);
  CHECK(r.wanted(12) == "true 255 0 0 255", "the user's command: %s", r.wanted(12).c_str());
  before[12] = r.wanted(12);
  b.shows.stop();
  r.run(4000);
  CHECK(!b.shows.running() && !b.c.asking_held(), "over");
  for (int id = 11; id <= 16; id++)
    CHECK(r.wanted(id) == before[id] && r.last[id].expected_from == "command", "lamp %d got back %s, expected %s", id, before[id].c_str(), r.wanted(id).c_str());
  CHECK(r.count("confirmed") == 0, "nothing is confirmed before a lamp was asked");
  r.run(30000);
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "confirmed", "lamp %d after: %s", id, r.last[id].verdict.c_str());
  CHECK(r.count("different") == 0 && r.count("no_answer") == 0, "never different (%zu) or without an answer (%zu)", r.count("different"), r.count("no_answer"));

  // A lamp that missed its last command still shows the show: then the report says so.
  b.shows.start("long"); r.run(5000); b.shows.stop();
  while (b.shows.running()) r.run(1);
  lamps[14].full = WARM; lamps[14].on = true;
  r.run(30000);
  CHECK(r.last[14].verdict == "different" && r.last[14].blue == "0" && r.last[14].expected_blue == "255", "the lamp that missed it: %s", r.last[14].verdict.c_str());
  CHECK(r.last[11].verdict == "confirmed", "the others: %s", r.last[11].verdict.c_str());
}

// What was asked just before a show: the bridge no longer hears the answers, so nobody is said not to have answered.
static void test_reports_of_a_question_before_a_show() {
  for (uint32_t wait : {0u, 100u, 1000u, 3000u}) {
    auto lamps = new_lamps();
    Bridge b(lamps);
    Reporting r(b);
    r.silent = {11, 12, 13, 14, 15, 16, 17};
    b.boot();
    r.run(3000);
    b.c.lamp_set({17}, true, 255, 255, 0, 0, -1, -1);  // not in the show
    r.run(4000);
    r.clear();
    b.c.query_and_listen({12, 17}, 6);
    r.run(wait);
    if (wait == 1000) CHECK(b.count(Heard::QUERY) > 0 && b.c.reports_->find(17)->open, "asked");
    b.shows.start("long");
    r.clear();
    r.run(500);  // what was in the queue goes out first
    const int late = (int) b.count(Heard::QUERY);
    r.run(30000);
    b.c.lamp_report({17});
    r.run(1000);
    CHECK(late <= 3 && (int) b.count(Heard::QUERY) == late, "%u ms after a question: the rest of it is dropped (%d, %d)", wait, late, (int) b.count(Heard::QUERY));
    CHECK(r.count("no_answer") == 0 && r.last[17].verdict == "unknown", "%u ms after a question: %zu without an answer, lamp 17 %s", wait, r.count("no_answer"), r.last[17].verdict.c_str());
    CHECK(r.wanted(17) == "true 255 255 0 0", "a lamp outside the show is still expected to show its command");
    CHECK(b.c.reports_->find(17)->questions == 0, "the question counts for nothing");
  }
  // The readback's own: put off, not lost.
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up(); r.clear();
  r.silent = {11, 12, 13, 14, 15, 16};
  while (!b.c.ask_listen_) r.run(1);
  r.run(200);
  CHECK(b.shows.start("long"), "starts in the middle of a question");
  CHECK(!b.c.pairing_, "the bridge stops listening");
  for (int id = 11; id <= 16; id++) CHECK(b.c.readback_->due(id) && !b.c.readback_->silent(id, g_now), "lamp %d is asked later", id);
  r.run(5000);
  r.silent.clear();
  b.shows.stop();
  r.run(40000);
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "confirmed", "lamp %d: %s", id, r.last[id].verdict.c_str());
}

// Nothing was given back over a scene, so nothing is expected.
static void test_reports_after_a_scene() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up(); r.clear();
  r.run(20000);
  b.shows.start("long"); r.run(5000);
  { FastconController::CommandScope scope(&b.c, {0}); b.c.queueCommand(0, b.c.lamp_frame(30, {0x80})); }
  r.run(40000);
  CHECK(!b.shows.running(), "over");
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "unknown" && r.wanted(id) == "    ", "lamp %d: %s, expected %s", id, r.last[id].verdict.c_str(), r.wanted(id).c_str());
  CHECK(r.count("different") == 0, "nothing is different");
  // The next show that ends as usual does say what it gave back.
  b.shows.start("long"); r.run(5000); b.shows.stop(); r.run(40000);
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "confirmed", "lamp %d after the next show: %s", id, r.last[id].verdict.c_str());
}

static void test_reports_after_a_restart() {
  auto lamps = new_lamps();
  { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long"); b.run(3000); b.e[12]->set(rgb(0, 0, 1)); b.run(3000); }
  Bridge b(lamps);
  Reporting r(b);
  CHECK(b.c.asking_held(), "the lamps are given back first");
  CHECK(b.c.show_lights_[14] && !b.c.show_lights_[12], "but not the one that had left");
  b.boot({{12, rgb(0, 0, 1)}, {14, rgb(1, 0, 0)}});  // 14: ESPHome restored something older
  r.run(5000);
  CHECK(!b.shows.running() && r.wanted(14) == "true 255 0 0 255" && r.last[14].expected_from == "command", "given back: %s", r.wanted(14).c_str());
  b.c.lamp_report({12});
  r.run(1000);
  CHECK(r.last[12].expected_from == "entity" && r.wanted(12) == "true 255 0 0 255", "it had left the show: %s", r.wanted(12).c_str());
  r.run(40000);
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "confirmed", "lamp %d: %s", id, r.last[id].verdict.c_str());
  CHECK(r.count("different") == 0, "nothing is different");
}

// A question refused during a show takes its note about the next command with it.
static void test_refused_question_leaves_nothing() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up();
  b.shows.start("long"); r.run(3000);
  b.c.expect_next(RED6);
  b.c.query_state({11}, 0);
  b.c.queueCommand(17, b.c.lamp_frame(17, BLUE6));
  const auto *l = b.c.reports_->find(17);
  CHECK(l != nullptr && !l->want_known, "not known what lamp 17 was asked for");
}

// A command given when the show is over, by whoever hears of it, stays the newest; a new show can start there too.
static void test_command_at_the_end() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up();
  bool once = true;
  b.shows.start("long"); r.run(3000);
  b.c.add_on_light_commanded_callback([&](uint8_t id) {
    if (id == 11 && !b.shows.running() && once) {
      once = false;
      b.c.lamp_set({14}, true, 255, 0, 255, 0, -1, -1);
      CHECK(b.shows.start("calm"), "the next show");
    }
  });
  b.shows.stop();
  r.run(5000);
  CHECK(!once && b.shows.running() && b.c.show_running() && b.status.state == "playing: calm", "the next show runs (%s)", b.status.state.c_str());
  CHECK(r.last[12].verdict == "unknown", "and its lamps are in it: %s", r.last[12].verdict.c_str());
  CHECK(b.run_out(40000), "ends");
  r.run(30000);
  CHECK(r.wanted(14) == "true 255 0 255 0" && r.last[14].verdict == "confirmed", "lamp 14: %s, %s", r.wanted(14).c_str(), r.last[14].verdict.c_str());
}

// Message numbers (fastcon_sequence.h): an hour of a show writes nothing to flash, and a power cut in the middle of it
// doesn't make the bridge use a recent number again.
static void test_message_numbers() {
  auto lamps = new_lamps();
  Bytes hour = LONG;  // 10 minutes, 7 times
  hour[4] = 7;
  std::vector<int> used;
  std::vector<Bytes> frames;
  auto listen = [&]() {
    on_air = [&used, &frames, inner = on_air](const Bytes &rf) {
      Bytes dw(rf.size());
      const bool lng = bridge_frame_layout(rf.data(), rf.size(), dw.data()) == BRIDGE_FRAME_LONG;
      const int n = dw[lng ? 3 : 7] ^ HDR_KEY[1];
      // Repeats of a selector and its command take turns.
      if (std::find(frames.end() - std::min<size_t>(frames.size(), 20), frames.end(), rf) == frames.end()) {
        used.push_back(n);
        frames.push_back(rf);
      }
      inner(rf);
    };
  };
  auto fresh = [&](size_t from, size_t to) {
    for (size_t i = from; i < to; i++)
      for (size_t k = 1; k <= 40 && k <= i; k++)
        if (used[i] == used[i - k]) return false;
    return true;
  };
  Bridge a(lamps, false, 3600000);
  a.own_clock = false;
  a.shows.add_show("hour", "Hour", hour.data(), hour.size());
  listen();
  a.boot(); a.light_up();
  CHECK(a.shows.start("hour"), "starts");
  a.run(1000);
  const int saves = g_flash_saves();
  const size_t before = used.size();
  a.run(3590000);
  CHECK(a.shows.running() && g_flash_saves() == saves, "an hour of a show: %d writes", g_flash_saves() - saves);
  CHECK(used.size() - before > 10000 && fresh(0, used.size()), "%zu messages, no number twice in a row of 40", used.size() - before);
  fastcon::numbers_rtc.state = 12345;  // the power is cut
  g_flash_pending().clear();
  const size_t cut = used.size();
  Bridge b(lamps);
  listen();
  b.run(5000);
  CHECK(used.size() > cut && fresh(cut, used.size()), "after a power cut in the show the bridge uses no recent number");
  // Now a new gap is due. Even if a show had quiet moments of more than 5 s, flash waits until it ends.
  Bridge c(lamps);
  fastcon::numbers_rtc.state = 12345;
  c.own_clock = false;
  c.boot(); c.light_up();
  CHECK(c.shows.start("calm"), "the show starts");
  c.run(10000);
  for (int i = 0; i < 45; i++)
    c.c.next_sequence_();
  c.c.numbers_idle_(g_now + 6000);
  CHECK(c.shows.running() && c.c.numbers_.renewable(), "due, but not written during the show");
  CHECK(c.run_out(40000), "ends");
  c.run(30000);
  CHECK(!c.c.numbers_.renewable() && c.c.numbers_.gap() == fastcon::MessageNumbers::GAP, "written after it");
}

// A show on some of the lamps.
static bool named(const std::vector<Heard> &air, std::set<int> ids, size_t from = 0) {
  for (size_t i = from; i < air.size(); i++) {
    if (air[i].kind == Heard::LAMP && ids.count(air[i].id)) return true;
    if (air[i].kind == Heard::SELECT) for (int id : air[i].ids) if (ids.count(id)) return true;
  }
  return false;
}
static size_t whole_mesh(const std::vector<Heard> &air) {
  return std::count_if(air.begin(), air.end(), [](const Heard &h) { return h.kind == Heard::OTHER || h.kind == Heard::QUERY || (h.kind == Heard::LAMP && h.id == 0); });
}

static void test_chosen_lamps() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  b.boot(); b.light_up();
  CHECK(b.shows.start("calm", 0, {15, 12, 13, 12}), "starts");
  CHECK(b.status.state == "playing: calm", "status: %s", b.status.state.c_str());
  b.run(8000);
  CHECK(lamps[12].last != RED6 && lamps[13].on && lamps[15].last != WARM, "the chosen lamps play");
  CHECK(b.c.light_recently_commanded(12, 5000) && !b.c.light_recently_commanded(11, 5000), "only they are in the show");
  CHECK(b.count(Heard::GROUP) > 40, "with shared commands");
  // A command to another lamp changes nothing here, and is not set back at the end.
  b.e[14]->set(rgb(0, 1, 0));
  b.run(1000);
  const Bytes green = {0xFF, 0, 0, 0xFF, 0, 0};
  CHECK(lamps[14].last == green && b.shows.running(), "another lamp is free");
  std::vector<Heard> show;
  std::copy_if(b.air.begin(), b.air.end(), std::back_inserter(show), [](const Heard &h) { return h.id != 14; });
  CHECK(b.run_out(30000), "ends by itself");
  CHECK(b.as_before({14}) && lamps[14].last == green, "every lamp as before");
  CHECK(!named(show, {11, 14, 16, 17, 18, 19, 20}) && whole_mesh(b.air) == 0, "nothing for the others, no command to all");
  CHECK(!named(b.air, {11, 16, 17, 18, 19, 20}), "and none later");

  // None of these starts anything, also not beside a show that runs.
  const std::pair<std::vector<int32_t>, const char *> bad[] = {{{12, 17}, "17"}, {{0}, "0"}, {{268}, "268"}, {{-244}, "-244"}, {{12, 13, 256}, "256"}};
  for (const auto &x : bad) {
    b.air.clear();
    CHECK(!b.shows.start("calm", 0, x.first), "light %s is refused", x.second);
    CHECK(b.status.state == std::string("refused: light ") + x.second + " is not one of the lamps in light_shows", "status: %s", b.status.state.c_str());
    b.run(500);
    CHECK(b.air.empty() && !b.shows.running() && !b.c.show_running(), "nothing was sent");
  }
  b.shows.start("long", 0, {12});
  b.run(4000);
  CHECK(!b.shows.start("calm", 0, {13, 17}) && b.status.state == "playing: long", "the show that runs goes on");
  b.air.clear();
  b.run(3000);
  CHECK(b.shows.running() && !named(b.air, {11, 13, 14, 15, 16}) && b.air.size() > 20, "on its lamp");
  b.e[12]->set(rgb(0, 0, 1));
  b.run(200);
  CHECK(!b.shows.running() && b.status.state == "off" && lamps[12].last == BLUE6, "its only lamp is taken: over");
}

static void test_other_lamps_take_over() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up(); r.clear();
  b.shows.start("long", 0, {11, 12, 13, 14});
  r.run(5000);
  CHECK(r.last[12].verdict == "unknown" && r.wanted(12) == "    ", "in the show");
  b.c.set_power_needed(13, false);
  CHECK(b.shows.start("long", 0, {14, 15}), "other lamps");
  CHECK(b.c.light_recently_commanded(11, 5000), "lamp 11 still shows the first show");
  r.run(4000);
  CHECK(b.shows.running() && b.status.state == "playing: long", "it plays (%s)", b.status.state.c_str());
  CHECK(lamps[11].last == WARM && lamps[12].last == RED6 && !lamps[13].on, "the first show's lamps have their look back");
  CHECK(lamps[14].last != BLUE6 && lamps[15].last != WARM, "the others play");
  CHECK(r.wanted(12) == "true 255 255 0 0" && r.wanted(13) == "false    " && r.wanted(14) == "    ", "reports expect it: %s; %s; %s", r.wanted(12).c_str(), r.wanted(13).c_str(), r.wanted(14).c_str());
  CHECK(b.c.power_needed_[13], "the lamp that is off needs its power command");
  b.air.clear(); r.seen = 0;
  r.run(10000);
  CHECK(!named(b.air, {11, 12, 13, 16}), "and are left alone from then on");
  b.shows.stop();
  r.run(40000);
  CHECK(!b.shows.running() && b.as_before(), "all as before");
  for (int id = 11; id <= 16; id++) CHECK(r.last[id].verdict == "confirmed", "lamp %d: %s", id, r.last[id].verdict.c_str());
  CHECK(r.count("different") == 0, "nothing is different");

  // The user's commands while the first show's lamps are still given back.
  auto l2 = new_lamps();
  Bridge d(l2);
  d.boot(); d.light_up();
  d.shows.start("long", 0, {11, 12, 13}); d.run(5000);
  d.shows.start("long", 0, {14});
  d.run(20);
  d.e[12]->set(rgb(0, 0, 1));
  d.run(60);
  CHECK(!d.shows.player_.leaving(1) && d.shows.player_.leaving(0), "one is with the user, one still to be given back");
  d.e[14]->set(rgb(0, 1, 0));  // the only lamp of the show
  d.run(3000);
  CHECK(!d.shows.running() && d.status.state == "off", "no lamp left: over (%s)", d.status.state.c_str());
  CHECK(l2[12].last == BLUE6 && (l2[14].last == Bytes{0xFF, 0, 0, 0xFF, 0, 0}) && d.as_before({12, 14}), "the user's stay, the first show's are given back");

  // A command to a lamp in the same moment in which it is given back: that is what it was told last.
  d.shows.start("long", 0, {11}); d.run(4000);
  d.shows.start("long", 0, {13});
  while (!d.shows.player_.released(0)) { d.c.loop(); g_now++; d.shows.player_.tick(g_now); }
  d.shows.lights_commanded({11});
  CHECK(d.shows.player_.take_given_back().empty(), "not reported as given back");
  // The same with a scene.
  d.run(3000);
  d.shows.start("long", 0, {14}); d.run(4000);
  d.shows.start("long", 0, {13});
  while (!d.shows.player_.released(3)) { d.c.loop(); g_now++; d.shows.player_.tick(g_now); }
  d.shows.lights_commanded({0});
  CHECK(d.shows.player_.take_given_back().empty(), "nor after a scene");
}

static void test_restart_with_chosen_lamps() {
  auto lamps = new_lamps();
  { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long", 0, {12, 13}); b.run(5000); }
  { Bridge b(lamps); b.boot(); b.run_out(5000);
    CHECK(b.as_before() && !named(b.air, {11, 14, 15, 16}) && named(b.air, {12}) && named(b.air, {13}), "only the chosen lamps are given back"); }
  // Restarted while two shows overlap: the lamps of both. Later: only those of the second.
  for (uint32_t later : {5u, 5000u}) {
    lamps = new_lamps();
    { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long", 0, {11, 12}); b.run(5000); b.shows.start("long", 0, {14}); b.run(later); }
    Bridge b(lamps);
    b.boot(); b.run_out(5000);
    CHECK(b.as_before() && !named(b.air, {13, 15, 16}), "%u ms after the change: as before", later);
    CHECK(named(b.air, {11}) == (later < 100) && named(b.air, {14}), "%u ms after the change: who is given back", later);
  }
  // Lamps on another key share no command, also when they are given back after a restart.
  lamps = new_lamps();
  { Bridge b(lamps); b.boot(); b.light_up(); b.shows.start("long"); b.run(5000); }
  Bridge b(lamps, false, 600000, [](FastconController &c) { c.light_kvno_[15] = 9; });
  CHECK(b.shows.player_.group_[4] != b.shows.player_.group_[5], "lamp 15 is on its own");
}

// An automation that starts the next show as soon as the sensor says "off".
static void test_next_show_on_off() {
  auto lamps = new_lamps();
  Bridge b(lamps);
  Reporting r(b);
  b.boot(); b.light_up();
  b.shows.start("long"); r.run(4000);
  bool once = true;
  b.status.on_state = [&](const std::string &s) { if (s == "off" && once) { once = false; b.shows.start("calm", 0, {12}); } };
  b.shows.stop();
  r.run(5000);
  CHECK(!once && b.shows.running() && r.wanted(12) == "    ", "nothing is expected of a lamp in the next show: %s", r.wanted(12).c_str());
  CHECK(r.wanted(11) == "true 255   ", "what the others got back is: %s", r.wanted(11).c_str());
  CHECK(b.run_out(40000) && b.as_before(), "as before");
}

int main() {
  BROKEN[8] = 99;
  test_message_numbers();
  test_whole_show();
  test_user_commands();
  test_other_traffic();
  test_timers();
  test_delivery_waits();
  test_delivery_waits_for_two_shows();
  test_delivery_waits_for_pairing_and_a_show();
  test_linked_bridge();
  test_queue_first();
  test_fast_loop();
  test_scene_and_settings();
  test_stop_and_limits();
  test_pause();
  test_list();
  test_list_with_little_memory();
  test_refused();
  test_no_key();
  test_restart();
  test_unknown_state();
  test_reports();
  test_reports_of_a_question_before_a_show();
  test_reports_after_a_scene();
  test_reports_after_a_restart();
  test_refused_question_leaves_nothing();
  test_command_at_the_end();
  test_chosen_lamps();
  test_other_lamps_take_over();
  test_restart_with_chosen_lamps();
  test_next_show_on_off();
  if (failures) { printf("%d failures\n", failures); return 1; }
  printf("light show component tests passed\n");
  return 0;
}
