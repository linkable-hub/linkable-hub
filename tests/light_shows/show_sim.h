// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Made-up lamps for the light show tests and for scripts/show_preview.py: they take the player's frames the way FastCon
// lamps do (selectors, group commands, power command, brightness-only byte) and can miss some. The flash counts here are
// written on their own, not with FlashGuard.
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
  bool rgb_white{false};   // white from the color LEDs, 85 each
  // Lamps differ: the light of the white LEDs, and of the white from colors, against all three colors at full.
  double white_led{1}, white_rgb{1};
  bool effect{false};      // runs one of its own: ends with the next command
  Data last{};             // the last light data heard
  int commands{0};
  double light(int c) const {  // 0..1, linear; 3: brightness (WCAG 2's relative luminance)
    if (!on) return 0;
    if (c == 3) return 0.2126 * light(0) + 0.7152 * light(1) + 0.0722 * light(2);
    if (white) return level / 127.0 * (rgb_white ? white_rgb : white_led);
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
    rgb_white = d.d[1] == 85 && d.d[2] == 85 && d.d[3] == 85;
    white = d.d[4] || d.d[5] || rgb_white ? 255 : 0;
    b = d.d[1]; r = d.d[2]; g = d.d[3];
  }
};

// Changes there and back in the busiest second: the values of one thing over time.
struct FlashCount {
  std::vector<std::pair<uint32_t, int>> turns;
  double lo{0}, hi{0};
  int dir{0};
  bool first{true};
  double step{10};  // of 100, as docs/SHOWS.md defines a change
  int add(uint32_t t, double v) {
    if (first) { lo = hi = v; first = false; return 0; }
    int d = 0;
    if (dir <= 0 && v - lo >= step) d = 1;
    else if (dir >= 0 && hi - v >= step) d = -1;
    if (d) { turns.push_back({t, d}); dir = d; lo = hi = v; return d; }
    lo = std::min(lo, v); hi = std::max(hi, v);
    return 0;
  }
  void event(uint32_t t, int d) { if (d != dir) { dir = d; turns.push_back({t, d}); } }
  double worst(uint32_t from = 0) const {
    size_t most = 0;
    for (size_t i = 0; i < turns.size(); i++) {
      if (turns[i].first < from) continue;
      size_t k = i;
      while (k < turns.size() && turns[k].first - turns[i].first < 1000) k++;
      most = std::max(most, k - i);
    }
    return most / 2.0;
  }
};

// The usual definition (WCAG 2), on what the lamps really showed and after the fact: a change of a tenth of the most light
// there is, linear, and one back. Stricter in one point: at any brightness, not only if the darker side is below 80 %.
// Takes the whole record of one thing, finds its highs and lows, and counts the changes between them.
struct LightLog {
  std::vector<std::pair<uint32_t, double>> at;
  void add(uint32_t t, double v) { if (at.empty() || at.back().second != v) at.push_back({t, v}); }
  struct Move { uint32_t t; int dir; };
  std::vector<Move> moves(double least = 0.1) const {
    std::vector<Move> out;
    for (size_t i = 0; i < at.size();) {
      // From here to the first value far enough away; the turning point after that is the next start.
      size_t low = i, high = i, k = i;
      while (k < at.size() && at[k].second - at[low].second < least - 1e-9 && at[high].second - at[k].second < least - 1e-9) {
        if (at[k].second < at[low].second) low = k;
        if (at[k].second > at[high].second) high = k;
        k++;
      }
      if (k == at.size()) break;
      const int dir = at[k].second - at[low].second >= least - 1e-9 ? 1 : -1;
      if (out.empty() || out.back().dir != dir) out.push_back({at[k].first, dir});
      size_t top = k;
      while (k < at.size() && dir * (at[top].second - at[k].second) < least - 1e-9) {
        if (dir * (at[k].second - at[top].second) > 0) top = k;
        k++;
      }
      if (k == at.size()) break;
      i = top;
    }
    return out;
  }
};
// The most flashes in any second: two changes are one flash. Changes in the same direction one after another are one.
inline double flashes(std::vector<LightLog::Move> m, uint32_t from = 0, uint32_t to = 0xFFFFFFFF) {
  std::stable_sort(m.begin(), m.end(), [](const LightLog::Move &a, const LightLog::Move &b) { return a.t < b.t; });
  std::vector<uint32_t> t;
  int dir = 0;
  for (size_t i = 0; i < m.size();) {
    bool up = false, down = false;
    const uint32_t now = m[i].t;
    for (; i < m.size() && m[i].t == now; i++) (m[i].dir > 0 ? up : down) = true;
    int n = up && down ? 2 : (up ? 1 : -1) != dir;
    if (!(up && down)) dir = up ? 1 : -1;
    for (; n > 0; n--) if (now >= from && now < to) t.push_back(now);
  }
  size_t most = 0;
  for (size_t i = 0, k = 0; i < t.size(); i++) {
    while (k < t.size() && t[k] - t[i] < 1000) k++;
    most = std::max(most, k - i);
  }
  return most / 2.0;
}

class World {
 public:
  std::vector<SimLamp> lamps;
  ShowPlayer player;
  uint32_t now{100000};
  double loss{0};
  std::mt19937 rng{1};
  struct Sent { uint32_t at; Frame frame; };
  std::vector<Sent> air;
  // Red, green, blue and brightness. All lamps as one: see brightness_as_one().
  std::vector<std::array<FlashCount, 4>> flash;
  std::array<FlashCount, 4> together, mean;
  std::vector<std::array<LightLog, 4>> light;
  std::array<LightLog, 4> light_mean;
  std::vector<bool> watched;  // whose average counts; empty: all
  bool radio{true};
  uint32_t loop_ms{10};
  // Someone who notices only bigger (or smaller) changes counts differently: for checks with another step.
  void set_step(double s) {
    for (auto &l : flash) for (auto &c : l) c.step = s;
    for (auto &c : mean) c.step = s;
  }
  std::function<void()> on_step;

  void setup(const std::vector<ShowPlayer::Lamp> &list) {
    player.set_lamps(list);
    std::vector<uint8_t> a, b;
    for (size_t i = 0; i < list.size(); i++) (i % 2 ? b : a).push_back(i);
    player.set_part(Part::A, a);
    player.set_part(Part::B, b);
    player.set_part(Part::ACCENT, {0});
    for (const auto &l : list) lamps.push_back(SimLamp{l.id, l.type, l.type_code});
    flash.resize(lamps.size());
    light.resize(lamps.size());
  }
  // The lamp shows this, and the bridge knows it.
  void show(size_t i, const Data &d) {
    if (d.d[0] != 0) lamps[i].on = true;
    lamps[i].hear(d);
    player.set_before(i, d);
  }
  void look() {
    for (int c = 0; c < 4; c++) {
      double sum = 0, all = 0;
      int up = 0, down = 0, n = 0;
      for (size_t i = 0; i < lamps.size(); i++) {
        if (!watched.empty() && !watched[i]) continue;
        n++;
        const double v = lamps[i].eye(c);
        sum += v;
        all += lamps[i].light(c);
        light[i][c].add(now, lamps[i].light(c));
        const int d = flash[i][c].add(now, v);
        up += d > 0; down += d < 0;
      }
      const int first = together[c].dir > 0 ? -1 : 1;
      if (up && down) { together[c].event(now, first); together[c].event(now, -first); }
      else if (up || down) together[c].event(now, up ? 1 : -1);
      mean[c].add(now, std::floor(sum / n));
      light_mean[c].add(now, all / n);
    }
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
      look();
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
  // By the light itself: the worst lamp, and the worst of the average and all lamps counted as one (that by color only).
  double light_lamp(uint32_t from = 0, uint32_t to = 0xFFFFFFFF) const {
    double w = 0;
    for (const auto &l : light) for (const auto &c : l) w = std::max(w, flashes(c.moves(), from, to));
    return w;
  }
  double light_together(uint32_t from = 0, uint32_t to = 0xFFFFFFFF) const {
    double w = 0;
    for (int c = 0; c < 3; c++) w = std::max(w, as_one(c, from, to));
    for (int c = 0; c < 4; c++) w = std::max(w, flashes(light_mean[c].moves(), from, to));
    return w;
  }
  double as_one(int c, uint32_t from = 0, uint32_t to = 0xFFFFFFFF) const {
    std::vector<LightLog::Move> all;
    for (const auto &l : light) { const auto m = l[c].moves(); all.insert(all.end(), m.begin(), m.end()); }
    return flashes(all, from, to);
  }
  // Not limited by the bridge.
  double brightness_as_one() const { return as_one(3); }
  double worst_lamp(uint32_t from = 0) const {
    double w = 0;
    for (const auto &l : flash) for (const auto &c : l) w = std::max(w, c.worst(from));
    return w;
  }
  double worst_together(uint32_t from = 0) const {
    double w = 0;
    for (int c = 0; c < 4; c++) w = std::max({w, c < 3 ? together[c].worst(from) : 0, mean[c].worst(from)});
    return w;
  }
};

inline Data data(std::initializer_list<uint8_t> v) {
  Data d;
  for (uint8_t x : v) d.d[d.n++] = x;
  return d;
}

}  // namespace sim
