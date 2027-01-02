// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the options that wait for each other, all on at once, with simulated lamps: confirmed commands, the
// questions after a start, and automatic pairing. Each has its own test; here they share one radio. A user's command
// must not wait for any of them, every one must finish, and the lamps must not get more commands than they take.
#include <algorithm>
#include <array>
#include <cstdio>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#include "fastcon_light.h"
#include "fastcon_pairing_mode.h"
#undef private
#undef protected
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;
using Did = std::array<uint8_t, 6>;

struct Aired { uint32_t t; Bytes rf; };
static std::vector<Aired> air;
static Bytes cur;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d + 7, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { air.push_back({g_now, cur}); return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

static int failures = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); failures++; } } while (0)

static const std::array<uint8_t, 4> KEY = {0x11, 0x22, 0x33, 0x44};
static const uint8_t HDR_KEY[4] = {0x5e, 0x36, 0x7b, 0xc4};
static const Bytes RED = {0x7f, 0, 0xff, 0, 0, 0};

struct Frame { bool lng{false}; int type{-1}; Bytes data, raw; };
static Frame decode(const Bytes &rf) {
  Frame f;
  Bytes dw(rf.size());
  const auto layout = bridge_frame_layout(rf.data(), rf.size(), dw.data());
  if (layout == BRIDGE_FRAME_NONE) return f;
  f.lng = layout == BRIDGE_FRAME_LONG;
  const size_t at = f.lng ? 2 : 6, n = f.lng ? 18 : 12;
  if (dw.size() < at + 4 + n) return f;
  f.type = ((dw[at] ^ HDR_KEY[0]) >> 4) & 7;
  for (size_t i = 0; i < n; i++) {
    f.raw.push_back(dw[at + 4 + i]);
    f.data.push_back(dw[at + 4 + i] ^ KEY[i & 3]);
  }
  return f;
}
static Bytes with_header(uint8_t h0, uint8_t h1, uint8_t h2, const Bytes &plain, const std::array<uint8_t, 4> &key) {
  Bytes f = {h0, h1, h2, static_cast<uint8_t>(h0 + h1 + h2)};
  for (uint8_t b : plain) f[3] += b;
  for (int i = 0; i < 4; i++) f[i] ^= DEFAULT_ENCRYPT_KEY[i];
  for (size_t i = 0; i < plain.size(); i++) f.push_back(plain[i] ^ key[i & 3]);
  return f;
}

struct Rig {
  FastconController c;
  FastconPairingMode m;
  std::vector<std::unique_ptr<FastconLight>> lights;
  std::vector<std::unique_ptr<light::LightState>> states;
  std::vector<DeliveryReport> deliveries;
  std::vector<PairingOfferReport> offers;
  std::map<uint8_t, Bytes> shows;  // lamps that have power, and what they answer
  std::map<uint8_t, int> asked, discovery;
  int requests{0};
  // A lamp that was reset and is on, and offers itself.
  Did newcomer{{0xaa, 0, 0, 0, 0, 1}};
  bool offering{false};
  int number{0};
  uint8_t seq{0};
  size_t seen{0};

  explicit Rig(uint8_t mode) {
    g_flash().clear();
    g_flash_pending().clear();
    g_now += 1000000;
    air.clear();
    c.set_mesh_key(KEY);
    c.set_delivery(true);
    c.set_ask_after_start(true);
    c.add_on_delivery_callback([this](const DeliveryReport &r) { deliveries.push_back(r); });
    m.set_controller(&c);
    m.set_default_mode(mode);
    m.add_on_offer_callback([this](const PairingOfferReport &r) { offers.push_back(r); });
    for (uint8_t id = 1; id <= 6; id++) {
      lights.push_back(std::make_unique<FastconLight>(id));
      states.push_back(std::make_unique<light::LightState>());
      auto &l = *lights.back();
      auto &s = *states.back();
      s.name = "Lamp";
      s.object_id = "lamp_" + std::to_string(id);
      s.current_values.on = false;  // what ESPHome restored
      l.set_controller(&c);
      l.set_confirm(true);
      l.set_state_from_replies(true);
      l.set_color_interlock(true);
      l.setup_state(&s);
    }
    for (auto &l : lights) l->setup();
    for (size_t i = 0; i < lights.size(); i++) lights[i]->write_state(states[i].get());
    c.setup();
  }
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
  void lamps() {
    for (; seen < air.size(); seen++) {
      const Frame f = decode(air[seen].rf);
      if (f.lng && f.data[0] == 0 && f.data[1] == 0x40) {
        for (int i = 0; i < 104; i++) {
          if (!((f.data[5 + (i >> 3)] >> (i & 7)) & 1)) continue;
          const uint8_t id = f.data[4] + i;
          asked[id]++;
          if (!shows.count(id)) continue;
          Bytes p = {id, 0x00, 0x60};
          p.insert(p.end(), shows[id].begin(), shows[id].end());
          p.resize(18, 0);
          Bytes reply = with_header(0x40, ++seq, KEY[3], p, KEY);
          reply.insert(reply.begin(), {0xa5, 0x5a});
          hear(reply);
        }
      } else if (!f.lng && f.type == 0) {
        requests++;
        if (!offering) continue;
        Bytes a = {0x10, 0x05, 0x00, 0x00};
        a.insert(a.end(), newcomer.begin(), newcomer.end());
        a.insert(a.end(), {0x2a, 0xa8, 0xa1, 0xb2, 0xc3, 0xd4});
        for (int i = 0; i < 4; i++) a[i] ^= DEFAULT_ENCRYPT_KEY[i];
        hear(a);
      } else if (!f.lng && f.type == 2 && offering) {
        const uint8_t key[4] = {0xa1, 0xb2, 0xc3, 0xd4};
        Bytes p;
        for (size_t i = 0; i < f.raw.size(); i++) p.push_back(f.raw[i] ^ key[i & 3]);
        if (!std::equal(newcomer.begin(), newcomer.end(), p.begin())) continue;
        number = p[6];
        offering = false;
        hear(with_header(0x30, 0x0a, KEY[3], {0x04, static_cast<uint8_t>(number), 0, 1, 2, 3, 4, 5, 0, 0, 0, 0}, KEY));
      }
    }
  }
  void run(int ms) {
    while (ms-- > 0) {
      g_now++;
      for (auto &l : lights) l->loop();
      c.loop();
      lamps();
    }
  }
  void press(uint8_t id, bool on) {
    auto &s = *states[id - 1];
    s.current_values.on = on;
    s.current_values.mode = light::ColorMode::RGB;
    s.current_values.red = 1; s.current_values.green = s.current_values.blue = 0;
    s.current_values.brightness = 1;
    lights[id - 1]->update_state(&s);
    lights[id - 1]->write_state(&s);
  }
  // How long until a command for this lamp is on air.
  int waits(uint8_t id) {
    const size_t from = air.size();
    for (int ms = 1; ms <= 5000; ms++) {
      run(1);
      for (size_t i = from; i < air.size(); i++) {
        const Frame f = decode(air[i].rf);
        if (!f.lng && f.type == 5 && (f.data[0] & 0x0f) == 2 && f.data[1] == id) return ms;
      }
    }
    return 5000;
  }
  bool on(uint8_t id) const { return states[id - 1]->current_values.is_on(); }
  int count(uint8_t id, const char *event) const {
    return std::count_if(deliveries.begin(), deliveries.end(), [&](const DeliveryReport &r) {
      return r.event == event && r.light_id == id;
    });
  }
};

// Most different messages in any second (a message is repeated on air, and lamps count it once).
static int busiest(size_t from) {
  size_t most = 0;
  std::vector<std::pair<uint32_t, Bytes>> msgs;
  for (size_t i = from; i < air.size(); i++)
    if (msgs.empty() || msgs.back().second != air[i].rf) msgs.push_back({air[i].t, air[i].rf});
  for (size_t i = 0, j = 0; j < msgs.size(); j++) {
    while (msgs[j].first - msgs[i].first >= 1000) i++;
    most = std::max(most, j - i + 1);
  }
  return static_cast<int>(most);
}

int main() {
  {
    Rig r(1);
    r.m.set_mode("auto");
    r.shows = {{1, RED}, {2, RED}};  // on and red, though the entities were restored as off; 3 to 6 have no power
    r.run(2000);
    r.press(3, true);  // before the first question, to a lamp that can't answer
    CHECK(r.waits(3) < 100, "a command 2 s after the start waits for nothing");
    r.offering = true;
    r.run(60000);
    CHECK(r.on(1) && r.on(2), "after the start: the entities show what the lamps answered");
    CHECK(r.number == 7, "the new lamp got number %d", r.number);
    CHECK(std::any_of(r.offers.begin(), r.offers.end(), [](const PairingOfferReport &o) { return o.event == "paired"; }),
          "and joined within a minute, though a command waits for its lamp and others are silent");
    CHECK(r.count(3, "failed") == 0 && r.count(3, "confirmed") == 0 && r.on(3), "the silent lamp's command is still tried");

    // Four silent lamps with commands on their way, probes, and questions: the user presses a button now and then.
    r.m.set_mode("auto");
    for (uint8_t id = 3; id <= 6; id++) r.press(id, true);
    int worst = 0;
    const size_t from = air.size();
    for (int i = 0; i < 40; i++) {
      r.run(700 + 37 * i);
      const bool on = i & 1;
      r.shows[1] = {static_cast<uint8_t>(on ? 0x7f : 0), 0, 0xff, 0, 0, 0};
      r.press(1, on);
      worst = std::max(worst, r.waits(1));
    }
    CHECK(worst <= 250, "a command waits %d ms at most", worst);
    CHECK(busiest(from) <= 20, "%d messages in one second", busiest(from));
    r.run(5000);
    CHECK(r.on(1) && r.count(1, "confirmed") > 0, "the last one is confirmed, and an old answer changed nothing");
    // The lamps get power: everything that waited is done, without a new command.
    for (uint8_t id = 3; id <= 6; id++) r.shows[id] = RED;
    r.run(60000);
    for (uint8_t id = 3; id <= 6; id++) CHECK(r.count(id, "confirmed") == 1, "lamp %d: confirmed once it has power", id);
    CHECK(r.c.deliveries_.empty(), "nothing is left to send");
    r.m.set_mode("auto");
    const auto before = r.requests;
    r.run(60000);
    CHECK(r.requests > before, "the bridge goes on looking for new lamps");
    printf("a command waited %d ms at most; %d messages in the busiest second\n", worst, busiest(from));
  }
  if (failures) printf("%d FAILURE(S)\n", failures);
  else printf("ALL OK\n");
  return failures ? 1 : 0;
}
