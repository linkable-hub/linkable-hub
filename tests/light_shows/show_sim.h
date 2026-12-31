// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Made-up lamps for the light show tests and for scripts/show_preview.py: they take the player's frames the way FastCon
// lamps do (selectors, group commands, power command, brightness-only byte) and can miss some.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <functional>
#include <random>
#include <vector>
#include "show_player.h"

namespace sim {
using namespace esphome::light_shows;

struct SimLamp {
  uint8_t id;
  LampType type;
  uint16_t type_code;
  bool on{false}, selected{false};
  int level{127};          // 1..127
  int r{0}, g{0}, b{0}, white{255};
  bool effect{false};      // runs one of its own: ends with the next command
  Data last{};             // the last light data heard
  int commands{0};
  double light(int c) const {  // red, green or blue: 0..1, linear
    if (!on) return 0;
    if (white) return level / 127.0;
    return level / 127.0 * (c == 0 ? r : c == 1 ? g : b) / 255.0;
  }
  double eye(int c) const { return std::floor(100.0 * std::sqrt(light(c)) + 0.5); }
  void hear(const Data &d) {
    last = d;
    commands++;
    const bool ran = effect;
    if (d.n != 1 || d.d[0] != 0x80) effect = false;
    if (d.n == 1 && d.d[0] == 0) { on = false; return; }
    if (d.n == 1 && d.d[0] == 0x80) { on = true; return; }
    if (d.n == 1) { if (type == LampType::DIMMABLE) on = true; if (on && !ran) level = d.d[0] & 0x7F; return; }
    if (!on) return;  // a color alone does not switch it on
    level = d.d[0] & 0x7F;
    const bool rgb_white = d.d[1] == 85 && d.d[2] == 85 && d.d[3] == 85;
    white = d.d[4] || d.d[5] || rgb_white ? 255 : 0;  // rgb_white: white from the color LEDs, 85 each
    b = d.d[1]; r = d.d[2]; g = d.d[3];
  }
};

class World {
 public:
  std::vector<SimLamp> lamps;
  ShowPlayer player;
  uint32_t now{100000};
  double loss{0};
  std::mt19937 rng{1};
  struct Sent { uint32_t at; Frame frame; };
  std::vector<Sent> air;
  bool radio{true};
  uint32_t loop_ms{10};
  std::function<void()> on_step;

  void setup(const std::vector<ShowPlayer::Lamp> &list) {
    player.set_lamps(list);
    std::vector<uint8_t> a, b;
    for (size_t i = 0; i < list.size(); i++) (i % 2 ? b : a).push_back(i);
    player.set_part(Part::A, a);
    player.set_part(Part::B, b);
    player.set_part(Part::ACCENT, {0});
    for (const auto &l : list) lamps.push_back(SimLamp{l.id, l.type, l.type_code});
  }
  // The lamp shows this, and the bridge knows it.
  void show(size_t i, const Data &d) {
    if (d.d[0] != 0) lamps[i].on = true;
    lamps[i].hear(d);
    player.set_before(i, d);
  }
  void deliver(const Frame &f) {
    std::uniform_real_distribution<double> u(0, 1);
    for (auto &l : lamps) {
      if (loss > 0 && u(rng) < loss) continue;
      const bool named = std::find(f.ids.begin(), f.ids.end(), l.id) != f.ids.end();
      if (f.kind == Frame::SELECT) l.selected = named;
      else if (f.kind == Frame::GROUP ? l.selected && l.type_code == f.type : named) l.hear(f.data);
    }
  }
  // One pass of the bridge's main loop.
  void pass(uint32_t ms = 0) {
    now += ms ? ms : loop_ms;
    player.tick(now);
    Frame f;
    if (radio && player.next(now, f)) {
      player.sent(now);
      air.push_back({now, f});
      deliver(f);
    }
    if (on_step) on_step();
  }
  void run(uint32_t ms) { for (const uint32_t end = now + ms; static_cast<int32_t>(now - end) < 0;) pass(); }
  bool run_out(uint32_t ms) {
    for (const uint32_t end = now + ms; player.running() && static_cast<int32_t>(now - end) < 0;) pass();
    return !player.running();
  }
  size_t busiest() const {
    size_t most = 0;
    for (size_t i = 0, k = 0; i < air.size(); i++) {
      while (k < air.size() && air[k].at - air[i].at < 1000) k++;
      most = std::max(most, k - i);
    }
    return most;
  }
};

inline Data data(std::initializer_list<uint8_t> v) {
  Data d;
  for (uint8_t x : v) d.d[d.n++] = x;
  return d;
}

}  // namespace sim
