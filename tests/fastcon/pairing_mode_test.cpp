// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the pairing modes (fastcon_pairing_mode.cpp) with simulated lamps: they answer a discovery request while
// they are "on and reset", take the number they are sent, and confirm it with a heartbeat.
#include <array>
#include <atomic>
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
#include <esp_system.h>
#include "fastcon_controller.h"
#include "fastcon_pairing_mode.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Did = std::array<uint8_t, 6>;

static std::vector<uint8_t> cur;
static std::vector<std::vector<uint8_t>> aired;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { aired.push_back(cur); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, msg); failures++; } } while (0)

static const std::array<uint8_t, 4> MESH = {1, 2, 3, 4};

// The plain body (header + data) of an old-protocol frame as it went on air.
static std::vector<uint8_t> body_of(const std::vector<uint8_t> &rf) {
  std::vector<uint8_t> buf(15, 0);
  buf.insert(buf.end(), rf.begin(), rf.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  if (buf.size() < 15 + 6 + 2 + 16) return {};
  return std::vector<uint8_t>(buf.begin() + 15 + 6, buf.end() - 2);
}
static int type_of(const std::vector<uint8_t> &body) { return body.empty() ? -1 : ((body[0] ^ DEFAULT_ENCRYPT_KEY[0]) >> 4) & 7; }

static esp32_ble::BLEScanResult advert(const std::vector<uint8_t> &frame, int rssi) {
  esp32_ble::BLEScanResult r{};
  std::vector<uint8_t> adv = {0x02, 0x01, 0x06, static_cast<uint8_t>(frame.size() + 3), 0xff, 0xf0, 0xff};
  adv.insert(adv.end(), frame.begin(), frame.end());
  std::copy(adv.begin(), adv.end(), r.ble_adv);
  r.adv_data_len = adv.size();
  r.rssi = rssi;
  r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
  return r;
}

struct Lamp {
  Did did;
  int rssi{-50};
  uint16_t type{43050};
  bool offering{true};   // reset and switched on
  bool confirms{true};
  int number{0};
  uint32_t mesh{0};

  std::vector<uint8_t> answer() const {
    std::vector<uint8_t> f = {0x10, 0x05, 0x00, 0x00};
    f.insert(f.end(), did.begin(), did.end());
    f.insert(f.end(), {static_cast<uint8_t>(type), static_cast<uint8_t>(type >> 8), 0xa1, 0xb2, 0xc3, 0xd4});
    for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
    return f;
  }
  std::vector<uint8_t> heartbeat() const {
    std::vector<uint8_t> payload = {0x04, static_cast<uint8_t>(number), 0, 1, 2, 3, 4, 5, 0, 0, 0, 0};
    std::vector<uint8_t> f = {0x30, 0x0a, 0x44, 0};
    f[3] = f[0] + f[1] + f[2];
    for (uint8_t b : payload) f[3] += b;
    for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
    for (size_t i = 0; i < payload.size(); i++) f.push_back(payload[i] ^ MESH[i & 3]);
    return f;
  }
};

// Like fastcon_lamp_slots.cpp: a lamp that joined is listed by itself, if there is room.
struct Slots : LampSlots, LampSlotHooks {
  std::vector<LampSlot> lamps;
  std::string error;
  int added{0};
  int add(uint8_t, uint8_t, LampKind, const std::string &) override { added++; return -1; }
  bool remove(uint8_t id) override {
    for (size_t i = 0; i < lamps.size(); i++)
      if (lamps[i].light_id == id) { lamps.erase(lamps.begin() + i); return true; }
    return false;
  }
  bool rename(uint8_t id, const std::string &name) override {
    for (auto &l : lamps) if (l.light_id == id) { l.name = name; return true; }
    return false;
  }
  const std::vector<LampSlot> &list() const override { return lamps; }
  size_t capacity() const override { return 2; }
  const std::string &last_error() const override { return error; }
  bool light_id_taken(uint8_t id, const std::vector<Did> &only) const override {
    for (const auto &l : lamps) if (l.light_id == id && (only.empty() || l.did != only[0])) return true;
    return false;
  }
  void lamp_paired(uint8_t id, const Did &did, uint16_t) override {
    for (const auto &l : lamps) if (l.did == did) return;
    if (lamps.size() >= 2) { error = "no slot is free"; return; }
    LampSlot s; s.light_id = id; s.did = did; s.name = "Lamp";
    lamps.push_back(s);
  }
  bool lamp_listed(uint8_t id) const override {
    for (const auto &l : lamps) if (l.light_id == id) return true;
    return false;
  }
};

struct Bench {
  FastconController c;
  FastconPairingMode m;
  text_sensor::TextSensor sensor;
  std::vector<Lamp> lamps;
  std::vector<PairingOfferReport> events;
  size_t requests{0}, replies{0};

  explicit Bench(uint8_t yaml = 0) {
    c.set_mesh_key(MESH);
    m.set_controller(&c);
    m.set_default_mode(yaml);
    m.set_offers_sensor(&sensor);
    m.add_on_offer_callback([this](const PairingOfferReport &r) { events.push_back(r); });
  }
  // The air: what the bridge sent since the last call reaches the lamps, and their answers reach the bridge.
  void air() {
    const auto out = std::move(aired);
    aired.clear();
    for (const auto &rf : out) {
      const auto body = body_of(rf);
      const int type = type_of(body);
      if (type == 0) {
        requests++;
        for (auto &l : lamps)
          if (l.offering) c.gap_scan_event_handler(advert(l.answer(), l.rssi));
      } else if (type == 2) {
        replies++;
        const uint8_t key[4] = {0xa1, 0xb2, 0xc3, 0xd4};
        std::vector<uint8_t> p;
        for (size_t i = 4; i < body.size(); i++) p.push_back(body[i] ^ key[(i - 4) & 3]);
        for (auto &l : lamps)
          if (l.offering && std::equal(l.did.begin(), l.did.end(), p.begin())) {
            l.number = p[6];
            if (l.confirms) {
              l.offering = false;
              c.gap_scan_event_handler(advert(l.heartbeat(), l.rssi));
            }
          }
      }
    }
  }
  void run(int ms) {
    for (int i = 0; i < ms; i += 5) { g_now += 5; c.loop(); air(); }
  }
  int count(const char *event) const {
    int n = 0;
    for (const auto &e : events) n += e.event == event;
    return n;
  }
  const PairingOfferReport *last(const char *event) const {
    const PairingOfferReport *r = nullptr;
    for (const auto &e : events) if (e.event == event) r = &e;
    return r;
  }
};

static void fresh() { g_flash().clear(); g_flash_pending().clear(); aired.clear(); g_now += 1000000; }
static const Did A = {0xaa, 0, 0, 0, 0, 1}, B = {0xbb, 0, 0, 0, 0, 2};
static const char *const A_ID = "aa0000000001", *const B_ID = "bb0000000002";

static void never_does_nothing() {
  fresh();
  Bench b;
  b.lamps = {{A}};
  b.c.setup();
  b.run(60000);
  CHECK(b.requests == 0 && b.events.empty() && !b.c.scanning_, "never: nothing is sent, heard or reported");
  CHECK(b.sensor.state == "never|", b.sensor.state.c_str());
  b.c.gap_scan_event_handler(advert(b.lamps[0].answer(), -40));
  b.run(100);
  CHECK(b.events.empty(), "never: an answer to somebody else's request is no offer");
}

static void ask_reports_once() {
  fresh();
  Bench b(1);
  b.lamps = {{A}, {B, -60, 43051}};
  b.c.setup();
  b.run(120000);
  CHECK(b.count("offered") == 2 && b.events.size() == 2, "ask: two lamps at once, one event each, however often they answer");
  CHECK(b.replies == 0 && !b.c.is_pairing(), "ask: nothing is paired");
  CHECK(b.last("offered")->lamp == B_ID && b.last("offered")->light_type == "cct" && b.last("offered")->signal == -60,
        "ask: what is needed to answer");
  CHECK(b.sensor.state == "ask|1,aa0000000001,43050,-50,ask,;1,bb0000000002,43051,-60,ask,;", b.sensor.state.c_str());
  CHECK(b.requests >= 7 * 3 && b.requests <= 9 * 3, "ask: about one request every 15 s, sent 3 times");

  CHECK(!b.m.accept("cc0000000003", 5, ""), "accept: only a lamp that offers itself");
  CHECK(!b.m.accept(A_ID, 256, "") && !b.m.accept(A_ID, -1, "") && !b.m.accept("aa", 5, ""), "accept: bad values refused");
  b.c.note_known_(5);
  CHECK(!b.m.accept(A_ID, 5, ""), "accept: a number in use is refused");
  CHECK(b.m.accept(A_ID, 6, "Porch"), "accept");
  b.run(5000);
  CHECK(b.lamps[0].number == 6 && b.lamps[1].number == 0, "accept: this lamp, this number, and no other lamp");
  CHECK(b.count("paired") == 1 && b.last("paired")->light_id == 6 && b.last("paired")->reason == "needs_light", "accept: paired");
  CHECK(!b.c.is_pairing(), "the session ends when the lamp has joined");
  CHECK(b.m.accept(B_ID, 0, ""), "accept with the next free number");
  b.run(5000);
  CHECK(b.lamps[1].number == 1, "the next free number is 1");
  CHECK(!b.m.accept(B_ID, 0, "") && !b.m.ignore(B_ID), "a paired lamp can't be accepted or ignored");
}

static void ignore_lasts() {
  fresh();
  {
    Bench b(1);
    b.lamps = {{A}};
    b.c.setup();
    b.run(10000);
    CHECK(b.count("offered") == 1 && b.m.ignore(A_ID), "ignore");
    b.run(60000);
    CHECK(b.count("offered") == 1 && b.count("ignored") == 1 && b.sensor.state == "ask|", "ignored: not reported again");
  }
  Bench b(1);
  b.lamps = {{A}};
  b.c.setup();
  b.run(30000);
  CHECK(b.events.empty(), "ignored: also after a restart");
  b.m.forget_ignored();
  b.run(10000);
  CHECK(b.count("offered") == 1, "forgotten: reported again");
}

static void auto_pairs_two() {
  fresh();
  Bench b(1);
  b.lamps = {{A}, {B}};
  b.c.setup();
  b.m.set_mode("auto");
  b.c.note_known_(1);          // a known lamp
  b.c.add_light_entity(2);     // a light in the configuration
  b.c.light_kvno_[3] = 1;      // a number with a key of its own
  b.run(60000);
  CHECK(b.lamps[0].number == 4 && b.lamps[1].number == 5, "auto: both lamps, each its own free number");
  CHECK(b.count("paired") == 2 && b.count("offered") == 0, "auto: paired without asking");
  b.lamps[0].offering = true;  // answers again, e.g. switched off and on
  b.events.clear();
  b.replies = 0;
  b.run(60000);
  CHECK(b.replies == 0 && b.events.size() == 1 && b.events[0].reason == "known" && b.events[0].light_id == 4,
        "auto: a lamp of this bridge is asked about, with its own number");
  CHECK(b.m.accept(A_ID, 0, ""), "a known lamp can be paired again");
  b.run(5000);
  CHECK(b.lamps[0].number == 4 && b.count("paired") == 1, "and keeps its number");
}

static void auto_limits() {
  fresh();
  {
    Bench b(1);
    b.m.set_limit(1);
    b.lamps = {{A}, {B}};
    b.c.setup();
    b.m.set_mode("auto");
    b.run(60000);
    CHECK(b.count("paired") == 1 && b.last("offered") != nullptr && b.last("offered")->reason == "limit", "auto: the limit");
  }
  fresh();
  {
    Bench b(1);
    b.m.set_numbers(10, 11);
    b.c.note_known_(10);
    b.c.note_known_(11);
    b.lamps = {{A}};
    b.c.setup();
    b.m.set_mode("auto");
    b.run(60000);
    CHECK(b.replies == 0 && b.last("offered") != nullptr && b.last("offered")->reason == "full" &&
              b.last("offered")->light_id == 0, "auto: no number is free");
    CHECK(!b.m.accept(A_ID, 0, "") && !b.m.accept(A_ID, 11, ""), "full: accept needs a free number");
    CHECK(b.m.accept(A_ID, 12, ""), "full: a free number outside the range can be given by hand");
  }
  fresh();
  {
    Bench b(1);
    b.lamps = {{A, -90}, {B, -50, 1234}};
    b.c.setup();
    b.m.set_mode("auto");
    b.run(60000);
    CHECK(b.replies == 0 && b.count("offered") == 2, "auto: a weak lamp and an unknown type are asked about");
    for (const auto &e : b.events)
      CHECK(e.reason == (e.lamp == A_ID ? "weak" : "unknown_type"), e.reason.c_str());
  }
  fresh();
  {
    Bench b(1);
    for (uint8_t i = 1; i <= 6; i++) b.lamps.push_back({{0xaa, 0, 0, 0, 0, i}});
    b.c.setup();
    b.m.set_mode("auto");
    b.run(60000);
    CHECK(b.replies == 0 && b.count("offered") == 6 && b.events[0].reason == "many", "auto: many lamps at once are asked about");
  }
}

static void audible_is_no_offer() {
  fresh();
  Bench b(1);
  b.c.setup();
  b.m.set_mode("auto");
  Lamp l{A};
  l.number = 7;
  for (int i = 0; i < 40; i++) {
    b.run(1000);
    b.c.gap_scan_event_handler(advert(l.heartbeat(), -30));
    b.c.gap_scan_event_handler(advert(std::vector<uint8_t>(16, 0x33), -30));
  }
  CHECK(b.events.empty() && b.m.offers_.empty() && b.replies == 0, "heartbeats and other frames are no offer");
}

static void unsure_keeps_number() {
  fresh();
  Bench b(1);
  b.lamps = {{A}};
  b.lamps[0].confirms = false;
  b.c.setup();
  b.m.set_mode("auto");
  b.run(50000);
  CHECK(b.replies > 0 && b.lamps[0].number == 1, "auto: offered number 1");
  b.run(60000);
  CHECK(b.count("paired") == 0 && b.count("unsure") == 1 && b.last("unsure")->light_id == 1, "no sign of life: said once");
  CHECK(b.m.next_free() == 2, "its number is not given to another lamp");
  const size_t before = b.replies;
  b.run(120000);
  CHECK(b.replies == before, "auto: two tries, no more");
  b.lamps[0].confirms = true;
  CHECK(b.m.accept(A_ID, 0, ""), "it can be accepted again");
  b.run(10000);
  CHECK(b.count("paired") == 1 && b.lamps[0].number == 1, "with the same number");
}

static void window_ends() {
  fresh();
  {
    Bench b(0);
    b.c.setup();
    CHECK(b.m.set_mode("ask"), "ask");
    CHECK(!b.m.set_mode("ask", 5) && !b.m.set_mode("never", 5) && !b.m.set_mode("auto", -1) && !b.m.set_mode("maybe"), "bad modes refused");
    CHECK(b.m.mode_text() == "ask", "and change nothing");
    for (int32_t wish : {0, 300, 301, 600, 86400, INT32_MAX})
      CHECK(b.m.set_mode("auto", wish) && b.m.mode_text() == "timed:ask" && b.m.seconds_left() == 300, "never longer than 300 s");
    CHECK(b.m.set_mode("auto", 30) && b.m.seconds_left() == 30, "but shorter");
    b.m.set_mode("auto");
    b.run(200000);
    CHECK(b.m.mode() == PairingModeKind::AUTO && b.m.seconds_left() == 100, "still on");
    CHECK(b.m.set_mode("auto") && b.m.seconds_left() == 300, "chosen again: from the start");
    b.run(299990);
    CHECK(b.m.mode() == PairingModeKind::AUTO, "on until the end");
    b.run(20);
    CHECK(b.m.mode_text() == "ask" && b.sensor.state == "ask|" && b.m.seconds_left() == 0, "ends by itself, back to the mode before");
    b.lamps = {{A}};
    b.run(30000);
    CHECK(b.count("offered") == 1 && b.count("paired") == 0, "after it lamps are asked about again");
    b.m.set_mode("auto");
  }
  {
    Bench b(0);
    b.c.setup();
    CHECK(b.m.mode_text() == "ask", "any other restart ends it; the mode set before it is kept");
    g_now = 0xffffffff - 100000;  // the clock starts again at 0 after 49 days
    b.m.set_mode("auto");
    b.run(299990);
    CHECK(g_now < 250000 && b.m.mode() == PairingModeKind::AUTO && b.m.seconds_left() == 1, "the clock's wrap changes nothing");
    b.run(20);
    CHECK(b.m.mode_text() == "ask", "nor does it make it longer");
  }
  Bench b(1);
  b.c.setup();
  CHECK(b.m.mode_text() == "ask", "a changed configuration wins over the stored mode");
}

// A beta before 0.2.0 stored "automatic" without an end, or the minutes of a run.
static void stored_by_a_beta() {
  for (const uint8_t yaml : {0, 1}) {
    fresh();
    struct Old { uint8_t version, mode, yaml_mode, count; uint16_t minutes, spare; uint8_t lamps[48][8]; } old{1, 2, yaml, 0, 1440, 0, {}};
    static_assert(sizeof(Old) == sizeof(FastconPairingMode::Stored), "the layout in flash");
    global_preferences->make_preference<Old>(0x504d4f44).save(&old);
    global_preferences->sync();
    Bench b(yaml);
    b.lamps = {{A}};
    b.c.setup();
    CHECK(b.m.mode_text() == "ask", "a stored automatic is ask now");
    b.run(60000);
    CHECK(b.count("offered") == 1 && b.replies == 0, "and nothing is paired by itself");
    b.m.set_mode("auto");
    b.run(310000);
    CHECK(b.m.mode_text() == "ask", "nor does it come back");
  }
}

static void end_of_the_window() {
  int began = 0;
  for (int late = 0; late <= 24000; late += 250) {  // a lamp is switched on shortly before the end
    fresh();
    Bench b(1);
    b.c.setup();
    b.m.set_mode("auto");
    b.run(300000 - late);
    b.lamps = {{A}};
    b.lamps[0].confirms = false;  // so its session goes on until something else ends it
    bool was_on = false;
    for (int i = 0; i < (late + 3000) / 20; i++) {
      b.run(20);
      CHECK(was_on || !b.m.session_on_ || b.m.mode() == PairingModeKind::AUTO, "no pairing starts after the end");
      was_on = b.m.session_on_;
    }
    if (!was_on) {
      b.run(20000);
      CHECK(b.count("offered") == 1 && b.replies == 0, "too late: asked about");
      continue;
    }
    began++;
    CHECK(b.m.mode_text() == "ask" && b.c.is_pairing(), "one that began in time goes on");
    b.lamps[0].confirms = true;
    b.run(5000);
    CHECK(b.count("paired") == 1 && !b.c.is_pairing(), "and may finish");
  }
  CHECK(began > 10 && began < 87, "both cases were there");
  for (const uint8_t yaml : {0, 1}) {  // the first try fails after the end: no second one, and it is said
    fresh();
    Bench b(yaml);
    b.c.setup();
    b.m.set_mode("auto", 20);
    b.lamps = {{A}};
    b.lamps[0].confirms = false;
    b.run(60000);
    CHECK(b.replies > 0 && b.m.offers_.size() == 1 && b.m.offers_[0].tries == 1, "one try");
    CHECK(b.count("unsure") == 1 && b.count("paired") == 0, "then it is reported");
  }
}

static void slots_and_restart() {
  fresh();
  Slots slots;
  LampSlot taken; taken.light_id = 1; slots.lamps = {taken};
  {
    Bench b(0);
    b.c.set_slots(&slots, &slots);
    b.c.setup();
    b.m.set_mode("auto");
    b.lamps = {{A, -50, 43169}};
    b.run(60000);
    CHECK(slots.lamps.size() == 2 && slots.lamps[1].light_id == 2 && slots.added == 0, "a number no slot has; the slots list it themselves");
    CHECK(b.count("paired") == 1 && b.last("paired")->reason.empty(), "nothing left to do");
    CHECK(!b.m.busy() && !b.c.pairing_waits(), "the bridge may restart now");
    CHECK(b.m.memory_list_.empty(), "with slots, only they know the paired lamps");
    b.c.restarting();  // the lamp slots do that
  }
  {
    Bench b(0);
    b.c.set_slots(&slots, &slots);
    b.c.setup();
    CHECK(b.m.mode_text() == "timed:never" && b.m.seconds_left() == 300 - 60 - 5, "the bridge's own restart for the light keeps the run");
    b.lamps = {{B}};
    b.run(10000);
    CHECK(b.c.pairing_waits() || b.count("paired") == 1, "no restart while a lamp waits for its turn");
    b.run(50000);
    CHECK(b.count("paired") == 1 && b.last("paired")->reason == "no_slot", "no slot left: paired, and said");
    // Removed from the slots: offered again like any lamp, not taken for a paired one.
    b.m.set_mode("ask");
    slots.remove(2);
    b.lamps = {{A}};
    b.run(40000);
    CHECK(b.last("offered") != nullptr && b.last("offered")->lamp == A_ID && b.last("offered")->reason.empty() &&
              b.last("offered")->light_id != 2, "a lamp removed from the slots is new again");
    CHECK(b.m.accept(A_ID, 9, "Porch"), "accept with a name");
    b.run(6000);
    CHECK(slots.lamps.size() == 2 && slots.lamps[1].light_id == 9 && slots.lamps[1].name == "Porch", "the slot gets the name");
  }
  Bench b(0);
  b.c.setup();
  CHECK(b.m.mode_text() == "ask", "a run is not resumed twice");
}

static std::string after_restart(int32_t *left = nullptr, int *paired = nullptr) {
  Bench b(1);
  b.c.setup();
  if (left != nullptr) *left = b.m.seconds_left();
  if (paired != nullptr) *paired = b.m.paired_in_run_;
  return b.m.mode_text();
}

static void rest_after_a_restart() {
  const auto run = [](int ms) {  // so long automatic, then the bridge's own restart
    fresh();
    Bench b(1);
    b.c.setup();
    b.m.set_mode("auto");
    b.m.paired_in_run_ = 3;
    b.run(ms);
    b.c.restarting();
  };
  int32_t left;
  int paired;
  run(1000);
  CHECK(after_restart(&left) == "timed:ask" && left == 294, "nearly all of it");
  run(100000);
  CHECK(after_restart(&left, &paired) == "timed:ask" && left == 195 && paired == 3, "the rest in seconds, less the restart; its lamps count");
  CHECK(after_restart() == "ask", "only once");
  run(100000);
  g_reset_reason() = ESP_RST_POWERON;
  CHECK(after_restart() == "ask", "a power cut while it restarts ends the run");
  g_reset_reason() = ESP_RST_SW;
  CHECK(after_restart() == "ask", "for good");
  run(100000);
  g_sync_fail() = true;
  CHECK(after_restart() == "ask", "what can't be taken out of the flash isn't used: it would count again and again");
  g_sync_fail() = false;
  run(295500);
  CHECK(after_restart() == "ask", "nothing is left");
  run(310000);
  CHECK(after_restart() == "ask", "over before the restart");
}

static int mode_saves() { return g_flash_saves_of()[0x504d4f44]; }
static int stored_rest() {
  FastconPairingMode::Stored s{};
  return global_preferences->make_preference<FastconPairingMode::Stored>(0x504d4f44).load(&s) ? s.resume_seconds : -1;
}
static void store_rest(uint16_t seconds) {
  fresh();
  FastconPairingMode::Stored s{};
  s.version = 1;
  s.mode = s.yaml_mode = 1;
  s.resume_seconds = seconds;
  global_preferences->make_preference<FastconPairingMode::Stored>(0x504d4f44).save(&s);
  global_preferences->sync();
}

static void rest_out_of_range() {
  store_rest(300);
  int32_t left;
  CHECK(after_restart(&left) == "timed:ask" && left == 300, "5 minutes are the most");
  for (const int seconds : {301, 511}) {
    store_rest(seconds);
    CHECK(after_restart() == "ask" && stored_rest() == 0, "more than that was never stored: not used, and cleared");
  }
}

// The flash refuses to forget the rest at the start: a later restart must not use it.
static void old_rest_is_cleared_later() {
  for (const bool sync : {false, true}) {
    bool &fail = sync ? g_sync_fail() : g_flash_fail();
    store_rest(195);
    fail = true;
    Bench b(1);
    b.c.setup();
    int before = mode_saves();
    b.run(59000);
    CHECK(mode_saves() == before, "not at once again");
    b.run(4 * 3600000 - 59000);
    const int tries = mode_saves() - before;
    CHECK(tries >= 6 && tries <= 10 && stored_rest() == 195, "some tries in 4 hours, fewer and fewer");
    fail = false;
    b.run(3600000);
    CHECK(stored_rest() == 0, "gone within an hour once the flash works");
    before = mode_saves();
    b.run(2 * 3600000);
    CHECK(mode_saves() == before, "then nothing more is written");
    CHECK(after_restart() == "ask", "a later restart has nothing to go on with");
  }
  // Another write took it out already: no extra one. And the bridge's own restart takes it out too, with no run going on.
  for (const bool restart : {false, true}) {
    store_rest(195);
    g_sync_fail() = true;
    Bench b(1);
    b.c.setup();
    g_sync_fail() = false;
    if (restart) b.c.restarting(); else b.m.set_mode("ask");
    CHECK(stored_rest() == 0, "cleared on the way");
    const int before = mode_saves();
    b.run(3700000);
    CHECK(mode_saves() == before, "once is enough");
  }
  // A new run and its own rest: the late try must not clear that one, also if the flash only says that it failed.
  for (const bool says_failed : {false, true}) {
    store_rest(195);
    g_sync_fail() = true;
    Bench b(1);
    b.c.setup();
    g_sync_fail() = false;
    b.m.set_mode("auto");
    b.run(50000);
    g_sync_other_fails() = says_failed;
    b.c.restarting();
    g_sync_other_fails() = false;
    CHECK(stored_rest() == 245, "the new rest");
    b.run(20000);
    CHECK(stored_rest() == 245, "stays");
    int32_t left;
    CHECK(after_restart(&left) == "timed:ask" && left == 245, "and is used");
  }
}

// Lamps are switched on one after the other, each a while after the last one has joined, or several at once. Each new light costs a
// restart as in fastcon_lamp_slots.cpp: 5 s after the last change, not while a lamp waits for its turn, and 5 s until the bridge runs again.
struct RoomySlots : Slots {
  uint32_t changed{0};
  void lamp_paired(uint8_t id, const Did &did, uint16_t) override {
    LampSlot s;
    s.light_id = id;
    s.did = did;
    lamps.push_back(s);
    changed = g_now;
  }
};
static int pairs_in_a_window(int at_once, int pause_ms) {
  RoomySlots slots;
  fresh();
  const uint32_t start = g_now;
  std::vector<Lamp> lamps;
  uint32_t joined_at = start;
  bool on = true;
  for (bool first = true; on; first = false) {
    Bench b(1);
    b.c.set_slots(&slots, &slots);
    b.c.setup();
    if (first) b.m.set_mode("auto");
    b.lamps = lamps;
    const size_t had = slots.lamps.size();
    do {
      b.run(50);
      const bool waiting = std::any_of(b.lamps.begin(), b.lamps.end(), [](const Lamp &l) { return l.offering; });
      if (waiting) joined_at = g_now;
      if (!waiting && g_now - joined_at >= static_cast<uint32_t>(pause_ms))
        for (int i = 0; i < at_once; i++) b.lamps.push_back({{0xaa, 0, 0, 0, 1, static_cast<uint8_t>(b.lamps.size() + 1)}});
      on = b.m.mode() == PairingModeKind::AUTO;
    } while (on && (slots.lamps.size() == had || g_now - slots.changed < 5000 || b.c.pairing_waits()));
    lamps = b.lamps;
    b.c.restarting();
    if (on) g_now += 5000;
  }
  CHECK(g_now - start <= 300100, "never longer, however often it restarts");
  return static_cast<int>(slots.lamps.size());
}

static void many_lamps() {
  for (int at_once : {1, 2, 4})
    for (int pause : {0, 10000, 20000}) {
      const int n = pairs_in_a_window(at_once, pause);
      printf("%d at once, %d s in between: %d lamps in one window\n", at_once, pause / 1000, n);
      CHECK(n >= 5 && n <= 10, "5 lamps at least, and never more than the limit");
    }
}

// Deliveries to lamps that don't answer keep the bridge listening: a lamp that offers itself still gets its turn.
static void not_starved() {
  fresh();
  Bench b(1);
  b.c.set_delivery(true);
  b.c.set_delivery_timing(4000, 60000, 30000, 600000);
  b.c.set_delivery_listen(6);
  b.c.setup();
  b.m.set_mode("auto");
  b.c.lamp_set({201, 202, 203, 204}, true, 100, 1, 2, 3, -1, -1);
  b.run(8000);
  CHECK(b.c.delivery_pending() == 4, "four lamps don't answer");
  bool listened = false;
  b.lamps = {{A}};
  for (int i = 0; i < 400 && b.count("paired") == 0; i++) { b.run(100); listened |= b.c.pairing_ && b.c.listen_only_; }
  CHECK(listened, "the bridge listened for them all the while");
  CHECK(b.count("paired") == 1, "the new lamp is paired within 40 s");
  CHECK(b.c.delivery_pending() == 4, "and nothing is given up for it");
  b.c.listen(60);  // started by somebody
  const uint32_t until = b.c.pairing_until_;
  b.lamps = {{B}};
  b.run(55000);
  CHECK(b.c.pairing_ && b.c.listen_only_ && b.c.pairing_until_ >= until, "a listen somebody started is not ended");
}

static void others_come_first() {
  fresh();
  Bench b(1);
  b.c.setup();
  b.m.set_mode("auto");
  b.run(6400);  // in the window after the first request
  CHECK(b.m.listening(), "listening");
  // A second bridge asks: its frame as it is on air (whitened).
  FastconController other;
  other.set_mesh_key({9, 9, 9, 9});
  const std::array<uint8_t, 4> key = {DEFAULT_ENCRYPT_KEY[0], DEFAULT_ENCRYPT_KEY[1], DEFAULT_ENCRYPT_KEY[2], DEFAULT_ENCRYPT_KEY[3]};
  b.c.gap_scan_event_handler(advert(other.short_frame_with_key_(0, 0, std::vector<uint8_t>(12, 7), false, key, 0xff), -40));
  b.lamps = {{A}};
  b.run(55000);
  CHECK(b.events.empty() && b.replies == 0 && b.m.offers_.empty(), "another controller pairs: this one waits");
  b.run(90000);
  CHECK(b.count("paired") == 1, "and goes on afterwards");

  fresh();
  Bench u(1);
  u.c.setup();
  u.m.set_mode("auto");
  u.c.start_pairing({40}, 60, "");
  u.run(3000);
  CHECK(!u.m.listening() && u.c.is_pairing(), "a session of the user is not disturbed");
  u.lamps = {{A}};
  u.run(5000);
  CHECK(u.lamps[0].number == 40 && u.m.memory_(A) != nullptr, "a lamp paired by hand is known from then on");
  u.c.stop_pairing();
  bool busy = true;
  u.c.set_external_scan_busy([&busy] { return busy; });
  const size_t before = u.requests;
  u.run(30000);
  CHECK(u.requests == before && u.c.scan_busy_reason() == nullptr, "no request while another component scans");
  busy = false;
  u.run(16000);
  CHECK(u.requests > before, "and again after it");
}

// Paired with fastcon_pair_device or fastcon_slot_pair while the lamp is listed as an offer.
static void by_hand_ends_the_offer(bool with_slots) {
  fresh();
  Slots slots;
  Bench b(1);
  if (with_slots) b.c.set_slots(&slots, &slots);
  b.lamps = {{A}, {B, -60, 43051}};
  b.c.setup();
  b.run(20000);
  CHECK(b.count("offered") == 2, "by hand: both lamps are offered");
  b.c.pair_device(7, 60, A_ID, false);
  for (int i = 0; i < 1000 && b.lamps[0].offering; i++) b.run(5);
  CHECK(b.lamps[0].number == 7, "by hand: paired");
  b.run(20);
  CHECK(b.c.is_pairing() && b.sensor.state == "ask|1,bb0000000002,43051,-60,ask,;", b.sensor.state.c_str());
  b.run(70000);
  CHECK(!b.c.is_pairing() && b.count("offered") == 2 && b.sensor.state == "ask|1,bb0000000002,43051,-60,ask,;", b.sensor.state.c_str());
  b.lamps[0].offering = true;  // reset, minutes later
  b.run(20000);
  CHECK(b.count("offered") == 3 && b.last("offered")->lamp == A_ID && b.last("offered")->reason == "known" &&
            b.last("offered")->light_id == 7, "by hand: a lamp that was reset is offered again, with its number");
  CHECK(b.sensor.state.find("7,aa0000000001,43050,-50,ask,known;") != std::string::npos, b.sensor.state.c_str());
  CHECK(b.m.accept(A_ID, 0, ""), "by hand: and can be accepted");
  b.run(6000);
  CHECK(b.count("paired") == 1 && b.lamps[0].number == 7, "by hand: paired again");
}

// The lamp took its number, but never confirmed it: it may not be paired, so it stays listed.
static void by_hand_without_an_answer() {
  fresh();
  Bench b(1);
  b.lamps = {{A}};
  b.lamps[0].confirms = false;
  b.c.setup();
  b.run(20000);
  const std::string listed = b.sensor.state;
  CHECK(listed == "ask|1,aa0000000001,43050,-50,ask,;", listed.c_str());
  b.c.pair_device(7, 30, A_ID, false);
  bool same = true;
  for (int i = 0; i < 800; i++) {  // 40 s: also after the session ended
    b.run(50);
    same &= b.sensor.state == listed && b.m.offers_.size() == 1;
  }
  CHECK(!b.c.is_pairing() && b.lamps[0].number == 7, "no answer by hand: the lamp was sent its number, and the time is over");
  CHECK(same, "no answer by hand: the lamp stays listed all the time");
  CHECK(b.count("offered") == 1, "no answer by hand: and is not reported as a new one");
}

// Paired with accept(), and then by hand while the bridge still waits for its lamp slot: that report must still come.
static void by_hand_after_accept() {
  fresh();
  Slots slots;
  slots.lamps.resize(2);  // full
  slots.lamps[0].light_id = 101;
  slots.lamps[1].light_id = 102;
  Bench b(1);
  b.c.set_slots(&slots, &slots);
  b.lamps = {{A}};
  b.c.setup();
  b.run(20000);
  CHECK(b.m.accept(A_ID, 7, ""), "accept, then by hand: accepted");
  for (int i = 0; i < 2000 && b.m.slot_wait_ == 0; i++) b.run(5);
  CHECK(b.m.slot_wait_ == 7 && b.count("paired") == 0, "accept, then by hand: paired, waiting for its slot");
  b.lamps[0].offering = true;
  b.c.pair_device(7, 60, A_ID, true);
  for (int i = 0; i < 400 && b.lamps[0].offering; i++) b.run(5);
  b.run(20);
  CHECK(b.c.is_pairing() && !b.lamps[0].offering && b.m.slot_wait_ == 7, "accept, then by hand: paired again before the report");
  CHECK(b.m.offers_.size() == 1 && b.m.offers_[0].state == FastconPairingMode::State::PAIRED, "accept, then by hand: the offer is left alone");
  b.run(20000);
  CHECK(b.count("paired") == 1 && b.last("paired")->lamp == A_ID && b.last("paired")->reason == "no_slot", "accept, then by hand: reported");
}

static void with_watch() {
  fresh();
  Bench b(1);
  b.c.set_pairing_watch(true);
  uint32_t calls = 0;
  b.c.add_on_pairing_seen_callback([&](uint32_t, uint32_t, uint32_t) { calls++; });
  b.lamps = {{A}};
  b.c.setup();
  bool light = false, full = false;
  for (int i = 0; i < 600; i++) { b.run(100); (b.c.scan_light_ ? light : full) = true; }
  CHECK(b.count("offered") == 1 && calls == 0, "with the pairing watch: answers to our requests are not foreign traffic");
  CHECK(light && full, "the watch has its scan between the requests");
}

int main() {
  never_does_nothing();
  ask_reports_once();
  ignore_lasts();
  auto_pairs_two();
  auto_limits();
  audible_is_no_offer();
  unsure_keeps_number();
  window_ends();
  stored_by_a_beta();
  end_of_the_window();
  slots_and_restart();
  rest_after_a_restart();
  rest_out_of_range();
  old_rest_is_cleared_later();
  many_lamps();
  not_starved();
  others_come_first();
  by_hand_ends_the_offer(false);
  by_hand_ends_the_offer(true);
  by_hand_without_an_answer();
  by_hand_after_accept();
  with_watch();
  if (failures) { printf("%d FAILED\n", failures); return 1; }
  printf("ALL OK\n");
  return 0;
}
