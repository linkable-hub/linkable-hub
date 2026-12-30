// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// The light show player on made-up lamps: timing, how many commands a second, the flash limit whatever the show says,
// Stop at every moment, giving the lamps back, bad shows, and more lamps than one shared command can carry.
#include <cstdio>
#include <functional>
#include <string>
#include "show_sim.h"
using namespace sim;

static int failures = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); failures++; } } while (0)

static const Color WHITE{Color::WHITE, 0, 0, 0}, RED{Color::RGB, 255, 0, 0}, BLUE{Color::RGB, 0, 0, 255}, GREEN{Color::RGB, 0, 255, 0};
static Step step(Op op, uint32_t time, uint16_t ms = 0, uint8_t level = 100, uint8_t low = 25, Color color = {}, Color back = {},
                 Part part = Part::ALL) {
  Step s;
  s.op = op; s.time = time; s.ms = ms; s.level = level; s.low = low; s.color = color; s.back = back; s.part = part;
  return s;
}
static Show show(std::vector<Step> steps, uint16_t repeat = 1, bool flashes = false) {
  Show s;
  s.steps = std::move(steps); s.repeat = repeat; s.flashes = flashes;
  return s;
}
static std::vector<ShowPlayer::Lamp> rgbw(int n, int first = 1, int apart = 1) {
  std::vector<ShowPlayer::Lamp> l;
  for (int i = 0; i < n; i++) l.push_back({static_cast<uint8_t>(first + i * apart), LampType::RGBW, 43169, 0});
  return l;
}
static const Data OFF = data({0}), WARM = data({0xC0, 0, 0, 0, 127, 127}), TEAL = data({0xA0, 200, 0, 180, 0, 0});
static Data before_of(int i) { return i % 3 == 0 ? OFF : i % 3 == 1 ? WARM : TEAL; }
static void light_up(World &w) { for (size_t i = 0; i < w.lamps.size(); i++) w.show(i, before_of(i)); }
static bool given_back(const World &w, const std::function<Data(int)> &want = before_of) {
  for (size_t i = 0; i < w.lamps.size(); i++) {
    const Data d = want(i);
    if (w.lamps[i].last != d || w.lamps[i].on != (d.d[0] != 0)) return false;
  }
  return true;
}
static const uint32_t FOREVER = 600000;

static void test_start_and_end() {
  World w;
  w.setup(rgbw(8));
  for (int i = 0; i < 8; i++) w.show(i, data({0xFF, 0, 255, 0, 0, 0}));
  w.look();
  w.player.start(show({step(Op::BREATHE, 6000, 3000, 100, 20, WHITE)}), w.now, FOREVER, 1);
  const uint32_t t0 = w.now;
  // Down: never brighter than before, then white, then up. No lamp ever goes off.
  double last = 100;
  bool monotone = true, lit = true;
  while (w.player.phase() == ShowPlayer::Phase::DIM) {
    w.pass();
    monotone = monotone && w.lamps[3].eye(0) <= last;
    last = w.lamps[3].eye(0);
  }
  CHECK(monotone && last < 12, "the start fades down (%.1f)", last);
  CHECK(w.lamps[3].white == 0, "the lamps keep their color while they fade down");
  int steps = 0;
  while (w.player.phase() != ShowPlayer::Phase::PLAY) {
    const double v = w.lamps[3].eye(1);
    w.pass();
    lit = lit && w.lamps[3].on;
    if (w.player.phase() == ShowPlayer::Phase::RISE && w.lamps[3].eye(1) != v) {
      steps++;
      CHECK(w.lamps[3].eye(1) > v && w.lamps[3].eye(1) - v < 12, "even steps up (%.1f to %.1f)", v, w.lamps[3].eye(1));
      CHECK(w.lamps[3].white == 255, "up in white");
    }
  }
  CHECK(lit && steps > 10, "a smooth way up in %d steps", steps);
  CHECK(w.now - t0 < 4500, "the start takes %u ms", w.now - t0);
  const uint32_t play = w.now;
  // The bridge's clock: a period of 3 s, whatever the radio did.
  double lowest = 200;
  uint32_t lowest_at = 0;
  while (w.now - play < 3000) { w.pass(); if (w.lamps[0].eye(0) < lowest) { lowest = w.lamps[0].eye(0); lowest_at = w.now - play; } }
  CHECK(lowest > 18 && lowest < 25 && lowest_at > 1300 && lowest_at < 1650, "darkest %.1f at %u ms", lowest, lowest_at);
  CHECK(w.run_out(12000) && w.now - play < 9000, "ends by itself after %u ms", w.now - play);
  CHECK(given_back(w, [](int) { return data({0xFF, 0, 255, 0, 0, 0}); }), "every lamp as before");
}

static void test_timing_under_load() {
  // The radio is taken for 4 of 5 passes, then for two whole seconds: the show skips, it never runs late.
  World w;
  w.setup(rgbw(5));
  light_up(w);
  w.player.start(show({step(Op::FADE, 10000, 0, 20), step(Op::HOLD, 5000), step(Op::FADE, 10000, 0, 100)}), w.now, FOREVER, 1);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  const uint32_t play = w.now;
  int k = 0;
  while (w.now - play < 5000) { w.radio = k++ % 25 == 0; w.pass(); }
  w.radio = false; w.run(2000); w.radio = true; w.run(400);
  CHECK(std::fabs(w.lamps[2].eye(0) - (100 - 80 * 0.74)) < 4, "right on the clock again: %.1f", w.lamps[2].eye(0));
  while (w.player.phase() == ShowPlayer::Phase::PLAY) w.pass();
  CHECK(w.now - play >= 25000 && w.now - play < 25050, "25 s of steps took %u ms", w.now - play);
}

static void test_budget() {
  for (int n : {1, 2, 3, 13, 40, 64}) {
    World w;
    w.setup(rgbw(n));
    light_up(w);
    w.player.start(show({step(Op::SPIN, 8000, 1500), step(Op::LAND, 2000, 500), step(Op::CHASE, 9000, 500, 100, 20, RED, BLUE),
                         step(Op::BREATHE, 5000, 2000, 90, 30, WHITE, {}, Part::A), step(Op::FADE, 5000, 0, 40, 0, GREEN, {}, Part::B)}),
                   w.now, FOREVER, 7);
    CHECK(w.run_out(120000), "%d lamps: ends", n);
    CHECK(w.busiest() <= 20, "%d lamps: %zu commands in the busiest second", n, w.busiest());
    CHECK(given_back(w), "%d lamps: given back", n);
  }
}

static void test_shared_commands() {
  // Breathing costs the same for 3 lamps and for 60, because all share one command.
  size_t groups[2];
  int at = 0;
  for (int n : {3, 60}) {
    World w;
    w.setup(rgbw(n));
    for (int i = 0; i < n; i++) w.show(i, WARM);
    w.player.start(show({step(Op::BREATHE, 10000, 5000, 100, 20, WHITE)}), w.now, FOREVER, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const size_t from = w.air.size();
    w.run(9000);
    size_t singles = 0;
    groups[at] = 0;
    for (size_t i = from; i < w.air.size(); i++) if (w.air[i].frame.kind == Frame::GROUP) groups[at]++;
      else singles += w.air[i].frame.kind == Frame::LAMP;
    CHECK(singles == 0, "%d lamps: %zu frames that were no shared command", n, singles);
    at++;
  }
  CHECK(groups[0] > 100 && groups[0] == groups[1], "%zu and %zu shared commands", groups[0], groups[1]);
}

static void test_more_lamps_than_one_command() {
  // IDs too far apart, two device types, two keys, one lamp of an unknown type, brightness-only lamps.
  World w;
  std::vector<ShowPlayer::Lamp> list = rgbw(5, 1), far = rgbw(5, 150);
  list.insert(list.end(), far.begin(), far.end());
  for (int i = 0; i < 4; i++) list.push_back({static_cast<uint8_t>(20 + i), LampType::RGB, 100, 0});
  for (int i = 0; i < 4; i++) list.push_back({static_cast<uint8_t>(30 + i), LampType::RGBW, 43169, 2});
  list.push_back({40, LampType::RGBW, 0, 0});
  for (int i = 0; i < 3; i++) list.push_back({static_cast<uint8_t>(50 + i), LampType::DIMMABLE, 101, 0});
  list.push_back({60, LampType::CCT, 0, 0});
  w.setup(list);
  for (size_t i = 0; i < list.size(); i++) w.show(i, list[i].type == LampType::DIMMABLE ? data({0xB0}) : WARM);
  w.player.start(show({step(Op::FADE, 6000, 0, 30, 0, RED), step(Op::HOLD, 4000)}), w.now, FOREVER, 1);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  const size_t from = w.air.size();
  w.run(9900);
  for (size_t i = from; i < w.air.size(); i++) {
    const Frame &f = w.air[i].frame;
    if (f.kind == Frame::LAMP) continue;
    CHECK(f.ids.back() - f.ids.front() < 104, "one selector spans %d to %d", f.ids.front(), f.ids.back());
    int kinds = 0;
    for (int lo : {1, 20, 30, 50, 150}) for (uint8_t id : f.ids) if (id >= lo && id < lo + 5) { kinds++; break; }
    CHECK(kinds == 1, "a command for lamps that can't share one");
  }
  for (const auto &l : w.lamps) {
    CHECK(std::fabs(100 * std::sqrt(l.level / 127.0) - 30) < 3, "lamp %d is at %d", l.id, l.level);
    const bool color = l.type == LampType::RGBW || l.type == LampType::RGB;
    CHECK(!color || (l.r == 255 && l.white == 0), "lamp %d is red", l.id);
    CHECK(l.type != LampType::CCT || l.white == 255, "a white lamp stays white");
  }
  CHECK(w.run_out(20000), "ends");
}

static void test_chase_and_land() {
  World w;
  w.setup(rgbw(6));
  light_up(w);
  Show s = show({step(Op::CHASE, 12000, 1000, 100, 25, RED, BLUE), step(Op::LAND, 3000, 1000, 0)});
  s.colors = {GREEN, BLUE};
  s.steps[1].colors = 2;
  w.player.start(s, w.now, FOREVER, 5);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  w.run(980);  // the first second also colors all the others
  for (int k = 1; k < 12; k++) {
    w.run(950);
    int red = 0;
    for (const auto &l : w.lamps) red += l.r == 255;
    CHECK(red == 1 && w.lamps[k % 6].r == 255, "second %d: the light is at lamp %d (%d red)", k, k % 6, red);
    w.run(50);
  }
  w.run(5000);  // five of six have stopped
  std::vector<int> stopped;
  for (int i = 0; i < 4; i++) { const auto &l = w.lamps[i]; stopped.push_back(l.g * 256 + l.b); CHECK(l.r == 0 && l.g + l.b == 255, "lamp %d stopped", i); }
  w.run(1500);
  for (int i = 0; i < 4; i++) CHECK(w.lamps[i].g * 256 + w.lamps[i].b == stopped[i], "lamp %d stays", i);
}

static void test_no_lamp_starves() {
  // Many lamps spin on a shared command, always with something new: a lamp that stops still gets its color at once,
  // whether it is the first of them or the last.
  for (bool backwards : {false, true}) {
    World w;
    w.setup(rgbw(16));
    light_up(w);
    std::vector<uint8_t> order;
    for (int i = 0; i < 16; i++) order.push_back(backwards ? 15 - i : i);
    w.player.set_part(Part::A, order);
    Show s = show({step(Op::LAND, 5000, 2000, 0, 25, {}, {}, Part::A)});
    s.colors = {GREEN};
    s.steps[0].colors = 1;
    w.player.start(s, w.now, FOREVER, 5);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    for (int k = 0; k < 16; k++) {
      w.run(k == 0 ? 2500 : 2000);
      for (int i = 0; i <= k; i++) {
        const auto &l = w.lamps[order[i]];
        CHECK(l.g == 255 && l.r + l.b == 0, "lamp %d of 16 stopped, seen after %d", order[i], k);
      }
    }
  }
}

static void test_stop_everywhere() {
  // Stop after every number of passes: what went out afterwards only gives lamps back, soon, and all of them.
  const Show s = show({step(Op::SPIN, 1500, 1500), step(Op::LAND, 500, 300), step(Op::CHASE, 1500, 500, 100, 20, RED, BLUE)});
  uint32_t slowest = 0;
  for (int stop = 0; stop < 1100; stop += 3) {
    World w;
    w.setup(rgbw(6));
    light_up(w);
    w.player.start(s, w.now, FOREVER, 3);
    for (int i = 0; i < stop; i++) w.pass();
    const size_t from = w.air.size();
    const uint32_t at = w.now;
    w.player.stop(w.now);
    CHECK(w.run_out(15000), "stop after %d passes: ends", stop);
    CHECK(given_back(w), "stop after %d passes: given back", stop);
    for (size_t i = from; i < w.air.size(); i++) {
      const Data &d = w.air[i].frame.data;
      CHECK(w.air[i].frame.kind == Frame::SELECT || d == OFF || d == WARM || d == TEAL, "stop after %d: frame %zu is still the show", stop, i);
    }
    for (int l = 0; l < 6; l++) CHECK(w.lamps[l].commands > 0, "lamp %d got nothing", l);
    slowest = std::max(slowest, w.now - at);
    w.run(1000);
    CHECK(w.air.size() == from || w.air.back().at - at <= slowest, "silent after the end");
  }
  CHECK(slowest < 3000, "giving back took up to %u ms", slowest);
  printf("   stop: lamps given back within %u ms\n", slowest);
}

static void test_max_time() {
  for (uint32_t max : {1000u, 3000u, 20000u}) {
    World w;
    w.setup(rgbw(4));
    light_up(w);
    w.player.start(show({step(Op::BREATHE, 60000, 3000, 100, 20, WHITE)}, 0), w.now, max, 1);
    const uint32_t t0 = w.now;
    CHECK(w.run_out(max + 5000), "a show without an end stops after %u ms", max);
    CHECK(w.now - t0 >= max && w.now - t0 < max + 2500, "%u ms: over after %u", max, w.now - t0);
    CHECK(given_back(w), "%u ms: given back", max);
  }
  // Also when the radio takes nothing: the show itself is over, only giving back waits.
  World w;
  w.setup(rgbw(4));
  light_up(w);
  w.player.start(show({step(Op::BREATHE, 60000, 3000, 100, 20, WHITE)}, 0), w.now, 5000, 1);
  w.run(2000);
  w.radio = false;
  w.run(4500);
  CHECK(w.player.phase() == ShowPlayer::Phase::RESTORE, "no radio: over all the same");
  w.radio = true;
  CHECK(w.run_out(5000) && given_back(w), "no radio: given back once it works");
  // The clock of the bridge runs over after 49 days.
  World o;
  o.now = 0xFFFFFFFF - 4000;
  o.setup(rgbw(4));
  light_up(o);
  o.player.start(show({step(Op::BREATHE, 4000, 2000, 100, 20, WHITE)}, 2), o.now, FOREVER, 1);
  o.run(16000);
  CHECK(!o.player.running() && given_back(o), "over the end of the clock");
}

static void test_released() {
  // The user takes lamp 3 in the middle of the show: the show never touches it again, also not as part of a group.
  for (int when = 10; when < 1200; when += 37) {
    World w;
    w.setup(rgbw(7));
    light_up(w);
    w.player.start(show({step(Op::SPIN, 3000, 1500), step(Op::BREATHE, 4000, 2000, 100, 20, WHITE)}), w.now, FOREVER, 9);
    for (int i = 0; i < when; i++) w.pass();
    if (!w.player.running()) break;
    w.player.release(2);
    const Data mine = data({0x90, 0, 255, 0, 0, 0});
    w.lamps[2].on = true;
    w.lamps[2].hear(mine);
    w.player.set_before(2, mine);
    CHECK(w.run_out(20000), "ends");
    CHECK(given_back(w, [&](int i) { return i == 2 ? mine : before_of(i); }), "taken after %d passes: stays as the user set it", when);
    for (const auto &a : w.air)
      if (a.at > 100000u + when * 10u)
        CHECK(std::find(a.frame.ids.begin(), a.frame.ids.end(), 3) == a.frame.ids.end(), "taken after %d: named again", when);
  }
}

static void test_unknown_and_restart() {
  World w;
  w.setup(rgbw(5));  // nothing known; the lamps are off
  w.player.start(show({step(Op::HOLD, 3000)}), w.now, FOREVER, 1);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  w.run(500);
  for (const auto &l : w.lamps) CHECK(l.on && l.white, "lamp %d is on for the show", l.id);
  CHECK(w.run_out(9000), "ends");
  for (const auto &l : w.lamps) CHECK(!l.on, "not known before: off");

  // Another show in the middle of one, and again while the lamps are being given back.
  for (int i = 0; i < 5; i++) w.show(i, before_of(i));
  w.player.start(show({step(Op::SPIN, 9000, 1500)}), w.now, FOREVER, 1);
  w.run(4500);
  w.player.start(show({step(Op::FADE, 1000, 0, 50, 0, RED), step(Op::HOLD, 4000)}), w.now, FOREVER, 1);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  w.run(3000);
  for (const auto &l : w.lamps) CHECK(l.on && l.r == 255 && !l.white, "lamp %d plays the second show", l.id);
  w.player.stop(w.now);
  w.run(400);
  w.player.start(show({step(Op::FADE, 1000, 0, 50, 0, BLUE), step(Op::HOLD, 4000)}), w.now, FOREVER, 1);
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  w.run(3000);
  for (const auto &l : w.lamps) CHECK(l.on && l.b == 255 && !l.white, "lamp %d plays the third show", l.id);
  CHECK(w.run_out(9000) && given_back(w), "and gets back what it had before the first");

  // After a restart of the bridge: only the lamps it knows about, and no show.
  World r;
  r.setup(rgbw(4));
  for (auto &l : r.lamps) l.on = true;
  r.player.set_before(0, WARM); r.player.set_before(2, OFF);
  r.player.restore(r.now, {0, 2});
  CHECK(r.run_out(5000), "ends");
  CHECK(r.lamps[0].last == WARM && r.lamps[2].last == OFF && !r.lamps[2].on, "given back");
  CHECK(r.lamps[1].commands == 0 && r.lamps[3].commands == 0, "the others get nothing");
}

// The packed bytes of components/light_shows/shows, written by run.sh.
static const std::vector<std::pair<std::string, std::vector<uint8_t>>> SAMPLES = {
#include "samples.h"
};
struct InsideGuard : FlashGuard { static size_t count(const FlashGuard &g) { return g.*&InsideGuard::count_; } };
struct Inside : ShowPlayer {
  static size_t watched(const ShowPlayer &p) { return InsideGuard::count(p.*&Inside::guard_); }
  static const std::vector<uint8_t> &part(const ShowPlayer &p, Part part) { return (p.*&Inside::playing_)[static_cast<size_t>(part)]; }
};
static std::vector<uint8_t> ids_of(const World &w, const std::vector<uint8_t> &indexes) {
  std::vector<uint8_t> ids;
  for (uint8_t i : indexes) ids.push_back(w.lamps[i].id);
  return ids;
}
static bool names(const Frame &f, const std::vector<uint8_t> &ids) {  // any of these
  return std::any_of(f.ids.begin(), f.ids.end(), [&](uint8_t id) { return std::find(ids.begin(), ids.end(), id) != ids.end(); });
}

static void test_chosen_lamps() {
  // Every show that comes with it, on 1, 2 and 3 of 8 lamps.
  CHECK(SAMPLES.size() == 3, "%zu shows", SAMPLES.size());
  for (const auto &sample : SAMPLES)
    for (const std::vector<uint8_t> &chosen : {std::vector<uint8_t>{4}, {6, 1}, {5, 2, 5, 3, 2}, {0, 1, 2}}) {
      const char *name = sample.first.c_str();
      World w;
      w.setup(rgbw(8));
      light_up(w);
      Show s;
      CHECK(parse_show(sample.second.data(), sample.second.size(), s) == nullptr, "%s is good", name);
      std::vector<uint8_t> in = chosen, out;
      std::sort(in.begin(), in.end());
      in.erase(std::unique(in.begin(), in.end()), in.end());
      w.watched.assign(8, false);
      for (uint8_t i : in) w.watched[i] = true;
      for (uint8_t i = 0; i < 8; i++) if (!w.watched[i]) out.push_back(i);
      std::vector<int> commands;
      for (const auto &l : w.lamps) commands.push_back(l.commands);
      w.look();
      w.player.start(s, w.now, 90000, 3, chosen);
      while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
      const uint32_t from = w.now;
      // What each lamp does while the steps play: colors, brightest and darkest, and the longest time without a change.
      std::vector<std::vector<int>> colors(8);
      std::vector<double> low(8, 100), high(8, 0);
      std::vector<uint32_t> still(8, 0), changed(8, w.now);
      std::vector<std::array<double, 3>> was(8);
      bool lit = true;
      w.run(1000);
      while (w.player.phase() == ShowPlayer::Phase::PLAY) {
        w.pass();
        for (uint8_t i : in) {
          const auto &l = w.lamps[i];
          lit = lit && l.on;
          const int c = l.white ? 0x1000000 : l.r << 16 | l.g << 8 | l.b;
          if (std::find(colors[i].begin(), colors[i].end(), c) == colors[i].end()) colors[i].push_back(c);
          const double v = std::max({l.eye(0), l.eye(1), l.eye(2)});
          low[i] = std::min(low[i], v); high[i] = std::max(high[i], v);
          const std::array<double, 3> now{l.eye(0), l.eye(1), l.eye(2)};
          if (now != was[i]) { was[i] = now; changed[i] = w.now; }
          still[i] = std::max(still[i], w.now - changed[i]);
        }
      }
      const uint32_t to = w.now;
      CHECK(w.run_out(6000), "%s on %zu: ends", name, in.size());
      CHECK(lit, "%s on %zu: no lamp goes off", name, in.size());
      for (uint8_t i : in) {
        CHECK(colors[i].size() >= 3, "%s on %zu: lamp %d shows %zu colors", name, in.size(), i, colors[i].size());
        CHECK(low[i] >= 20 && high[i] >= 95, "%s on %zu: lamp %d between %.0f and %.0f", name, in.size(), i, low[i], high[i]);
        CHECK(sample.first == "roll_the_dice" || (low[i] < 35 && still[i] <= 4200), "%s on %zu: lamp %d stands still for %u ms", name, in.size(), i, still[i]);
        CHECK(still[i] <= 8000 + 2100 * in.size(), "%s on %zu: lamp %d stands still for %u ms", name, in.size(), i, still[i]);
      }
      CHECK(w.worst_lamp() <= 2.5 && w.light_lamp() <= 2.5 && w.light_lamp(from, to) <= 1.5, "%s on %zu: %.1f, %.1f flashes a second in a lamp, %.1f in the steps", name, in.size(), w.worst_lamp(), w.light_lamp(), w.light_lamp(from, to));
      CHECK(w.worst_together() <= 3.0 && w.light_together() <= 3.0, "%s on %zu: %.1f, %.1f together", name, in.size(), w.worst_together(), w.light_together());
      CHECK(given_back(w), "%s on %zu: given back", name, in.size());
      for (uint8_t i : out) CHECK(w.lamps[i].commands == commands[i] && !w.lamps[i].selected, "%s on %zu: lamp %d got something", name, in.size(), i);
      for (const auto &a : w.air) CHECK(!names(a.frame, ids_of(w, out)), "%s on %zu: another lamp is named", name, in.size());
    }
  // A chase keeps the order of the lamps, not of the choice.
  World w;
  w.setup(rgbw(8));
  light_up(w);
  w.player.start(show({step(Op::CHASE, 12000, 1000, 100, 25, RED, BLUE)}), w.now, FOREVER, 1, {6, 1, 4});
  while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
  w.run(980);
  const int order[] = {1, 4, 6};
  for (int k = 1; k < 9; k++) {
    w.run(950);
    int red = 0;
    for (const auto &l : w.lamps) red += l.on && l.r == 255 && l.g == 0;
    CHECK(red == 1 && w.lamps[order[k % 3]].r == 255, "second %d: the light is at lamp %d", k, order[k % 3]);
    w.run(50);
  }
}

static void test_parts_of_chosen_lamps() {
  using V = std::vector<uint8_t>;
  auto parts = [](std::vector<std::pair<Part, V>> set, V chosen) {
    ShowPlayer p;
    p.set_lamps(rgbw(8));
    for (const auto &x : set) p.set_part(x.first, x.second);
    p.start(show({step(Op::HOLD, 1000)}), 1000, FOREVER, 1, chosen);
    return std::vector<V>{Inside::part(p, Part::ALL), Inside::part(p, Part::A), Inside::part(p, Part::B), Inside::part(p, Part::ACCENT)};
  };
  using P = std::vector<V>;
  const std::vector<std::pair<Part, V>> halves = {{Part::A, {0, 1, 2, 3}}, {Part::B, {7, 6, 5, 4}}, {Part::ACCENT, {5}}};
  CHECK((parts({}, {}) == P{{0, 1, 2, 3, 4, 5, 6, 7}, {0, 2, 4, 6}, {1, 3, 5, 7}, {0}}), "nothing set, all lamps");
  CHECK((parts({}, {7, 1, 3}) == P{{1, 3, 7}, {1, 7}, {3}, {1}}), "nothing set, some lamps");
  CHECK((parts(halves, {}) == P{{0, 1, 2, 3, 4, 5, 6, 7}, {0, 1, 2, 3}, {7, 6, 5, 4}, {5}}), "set, all lamps");
  CHECK((parts(halves, {2, 3, 5, 6}) == P{{2, 3, 5, 6}, {2, 3}, {6, 5}, {5}}), "cut down, in the order they were set");
  CHECK((parts(halves, {0, 1, 2}) == P{{0, 1, 2}, {0, 1, 2}, {1}, {0}}), "b and accent are empty: from the chosen lamps");
  CHECK((parts(halves, {5, 6}) == P{{5, 6}, {5}, {6, 5}, {5}}), "a is empty");
  CHECK((parts({}, {4}) == P{{4}, {4}, {}, {4}}), "one lamp");
}

static void test_other_lamps_take_over() {
  // A show on 0..4, then one on 4..6: 0..3 get back what they had beside it, 7 is never touched.
  uint32_t slowest = 0;
  for (int when = 0; when < 1300; when += 13) {
    World w;
    w.setup(rgbw(8));
    light_up(w);
    w.look();
    const int untouched = w.lamps[7].commands;
    w.player.start(show({step(Op::SPIN, 6000, 1500), step(Op::BREATHE, 4000, 2000, 100, 20, WHITE)}), w.now, FOREVER, 9, {0, 1, 2, 3, 4});
    for (int i = 0; i < when && w.player.running(); i++) w.pass();
    if (!w.player.running()) break;
    const uint32_t at = w.now;
    const size_t from = w.air.size();
    w.player.start(show({step(Op::BREATHE, 9000, 3000, 100, 20, RED)}), w.now, FOREVER, 9, {6, 5, 4});
    std::vector<uint8_t> back;
    uint32_t done = 0;
    while (w.player.running()) {
      w.pass();
      for (uint8_t i : w.player.take_given_back()) {
        back.push_back(i);
        CHECK(w.lamps[i].last == before_of(i) && w.player.released(i), "after %d: lamp %d has it back", when, i);
        done = w.now;
      }
      if (w.player.phase() == ShowPlayer::Phase::PLAY && w.now - at > 6000)
        for (int i : {4, 5, 6}) CHECK(w.lamps[i].on && w.lamps[i].r == 255 && !w.lamps[i].white, "after %d: lamp %d plays the second show", when, i);
      if (w.now - at > 60000) { CHECK(false, "after %d: doesn't end", when); break; }
    }
    std::sort(back.begin(), back.end());
    CHECK((back == std::vector<uint8_t>{0, 1, 2, 3}), "after %d: %zu lamps left", when, back.size());
    slowest = std::max(slowest, done - at);
    CHECK(given_back(w), "after %d: all as before", when);
    CHECK(w.lamps[7].commands == untouched, "after %d: lamp 7 got something", when);
    for (size_t i = from; i < w.air.size(); i++) {
      const Frame &f = w.air[i].frame;
      const bool old = names(f, {1, 2, 3, 4});
      CHECK(!names(f, {8}), "after %d: lamp 7 is named", when);
      CHECK(!old || f.kind == Frame::SELECT || f.data == OFF || f.data == WARM || f.data == TEAL, "after %d: the second show reaches the first one's lamps", when);
      CHECK(!old || w.air[i].at <= done, "after %d: named again later", when);
    }
    CHECK(w.worst_lamp() <= 2.5 && w.light_lamp() <= 2.5 && w.light_together() <= 3.0, "after %d: %.1f, %.1f, %.1f flashes a second", when, w.worst_lamp(), w.light_lamp(), w.light_together());
  }
  CHECK(slowest < 4000, "the first show's lamps get their look back within %u ms", slowest);
  printf("   other lamps: the first show's have their look back within %u ms\n", slowest);

  // Chosen again before it was given back, taken by the user, and stopped: nothing is lost.
  for (int pause = 0; pause < 60; pause += 4) {
    World w;
    w.setup(rgbw(6));
    light_up(w);
    const Show s = show({step(Op::SPIN, 20000, 1500)});
    w.player.start(s, w.now, FOREVER, 1, {0, 1, 2});
    w.run(4000);
    w.player.start(s, w.now, FOREVER, 1, {3, 4});
    for (int i = 0; i < pause; i++) w.pass();
    const bool gone = w.player.released(1);
    w.player.release(0);
    const auto given = w.player.take_given_back();
    CHECK(std::find(given.begin(), given.end(), 0) == given.end(), "a lamp the user took is no longer given back");
    w.player.start(s, w.now, FOREVER, 1, {1, 5});
    CHECK(!w.player.released(1) && !w.player.leaving(1), "chosen again (%d)", gone);
    CHECK(w.player.leaving(3) && w.player.leaving(4) && !w.player.leaving(0), "two more leave");
    for (uint8_t i : w.player.take_given_back()) CHECK(i == 2, "lamp %d is not given back but plays", i);
    const size_t from = w.air.size();
    w.run(pause * 10);
    w.player.stop(w.now);
    CHECK(w.run_out(5000), "ends");
    for (size_t i = 1; i < 6; i++) CHECK(w.lamps[i].last == before_of(i) && w.lamps[i].on == (before_of(i) != OFF), "pause %d: lamp %zu as before", pause, i);
    for (size_t i = from; i < w.air.size(); i++) CHECK(!names(w.air[i].frame, {1}), "the user's lamp is not touched");
  }
}

static void test_leaving_details() {
  const Show hold = show({step(Op::FADE, 1000, 0, 100, 0, WHITE), step(Op::HOLD, 60000)});
  {  // A lamp that shows the right thing already may have missed that: it still gets it three times.
    World w;
    w.setup(rgbw(2));
    for (int i = 0; i < 2; i++) w.show(i, data({0xFF, 0, 0, 0, 127, 127}));
    w.player.start(hold, w.now, FOREVER, 1, {0});
    w.run(8000);
    CHECK(w.lamps[0].last == data({0xFF, 0, 0, 0, 127, 127}), "the show looks like before it");
    const int had = w.lamps[0].commands;
    w.player.start(hold, w.now, FOREVER, 1, {1});
    w.run(5000);
    CHECK(w.lamps[0].commands == had + 3, "%d more commands", w.lamps[0].commands - had);
    // Given back, not told yet, and chosen again: it plays, so nothing is told.
    CHECK(w.player.released(0), "given back");
    w.player.start(hold, w.now, FOREVER, 1, {0, 1});
    CHECK(w.player.take_given_back().empty(), "it is in the show again");
  }
  {  // The average that the flash limit looks at.
    World w;
    w.setup(rgbw(8));
    w.player.start(hold, w.now, FOREVER, 1, {2, 5});
    CHECK(Inside::watched(w.player) == 2, "of the chosen lamps (%zu)", Inside::watched(w.player));
  }
  {  // Lamps that share a command: whom they share it with depends on the chosen ones only.
    World w;
    std::vector<ShowPlayer::Lamp> list = rgbw(1, 1);
    for (const auto &l : rgbw(4, 102)) list.push_back(l);
    w.setup(list);
    for (int i = 0; i < 5; i++) w.show(i, WARM);
    w.player.start(show({step(Op::BREATHE, 60000, 4000, 100, 20, RED)}), w.now, FOREVER, 1, {1, 2, 3, 4});
    w.run(8000);
    CHECK(w.air.back().frame.kind == Frame::GROUP && w.air.back().frame.ids.size() == 4, "all four in one command (%zu)", w.air.back().frame.ids.size());
  }
  {  // How dark a lamp is that leaves doesn't matter to the next show.
    World w;
    w.setup(rgbw(2));
    for (int i = 0; i < 2; i++) w.show(i, data({0xFF, 0, 0, 0, 127, 127}));
    w.player.start(show({step(Op::FADE, 1000, 0, 5, 0, RED), step(Op::HOLD, 60000)}), w.now, FOREVER, 1, {0});
    w.run(8000);
    w.player.start(hold, w.now, FOREVER, 1, {1});
    int first = 0;
    while (w.lamps[1].last.d[0] == 0xFF && first++ < 100) w.pass();
    CHECK(w.lamps[1].level > 80, "the first command of lamp 1 is %d", w.lamps[1].level);
  }
  // Many lamps leave that all looked different.
  for (int n : {15, 40}) {
    World w;
    w.setup(rgbw(n));
    for (int i = 0; i < n; i++) w.show(i, data({static_cast<uint8_t>(0x90 + i), 0, 0, 0, 127, 127}));
    w.player.start(hold, w.now, FOREVER, 1);
    w.run(8000);
    w.player.start(hold, w.now, FOREVER, 1, {0, 1, 2});
    CHECK(Inside::watched(w.player) == static_cast<size_t>(n), "and of those that leave it (%zu)", Inside::watched(w.player));
    const uint32_t at = w.now;
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const uint32_t took = w.now - at;
    while (w.player.leaving(n - 1)) w.pass();
    CHECK(took < (n == 15 ? 4500 : 9000) && w.now - at < 9000, "it plays after %u ms, the last lamp is given back after %u", took, w.now - at);
    printf("   %d lamps leave: the next show plays after %u ms, all are given back after %u\n", n - 3, took, w.now - at);
    CHECK(Inside::watched(w.player) == 3, "the average is of the lamps in the show (%zu)", Inside::watched(w.player));
    w.run(8000);
    for (int i = 3; i < n; i++) CHECK(w.lamps[i].last == data({static_cast<uint8_t>(0x90 + i), 0, 0, 0, 127, 127}), "lamp %d", i);
  }
}

static void test_random_choices() {
  // Three random shows one after another, each on other lamps.
  std::mt19937 rng(7);
  auto pick = [&](int lo, int hi) { return std::uniform_int_distribution<int>(lo, hi)(rng); };
  double lamp = 0, together = 0;
  for (int run = 0; run < 300; run++) {
    World w;
    const int n = pick(2, 14);
    std::vector<ShowPlayer::Lamp> list = rgbw(n, pick(1, 30), pick(1, 12));
    for (auto &l : list) if (pick(0, 5) == 0) { l.type = LampType::DIMMABLE; l.type_code = 101; }
    w.setup(list);
    std::vector<Data> had;
    for (int i = 0; i < n; i++) {
      had.push_back(pick(0, 2) == 0 ? OFF : list[i].type == LampType::DIMMABLE ? data({0xB0}) : before_of(pick(1, 2)));
      w.show(i, had.back());
    }
    w.look();
    std::vector<int> commands;
    for (const auto &l : w.lamps) commands.push_back(l.commands);
    std::vector<bool> ever(n, false);
    for (int part = 0; part < 3; part++) {
      std::vector<uint8_t> chosen;
      for (int k = pick(1, n); k > 0; k--) chosen.push_back(pick(0, n - 1));
      for (uint8_t i : chosen) ever[i] = true;
      Show s;
      s.flashes = pick(0, 1);
      s.repeat = 0;
      for (int k = pick(1, 4); k > 0; k--) {
        Step st = step(static_cast<Op>(pick(0, 5)), pick(0, 1) ? pick(100, 900) : pick(1000, 4000), pick(200, 2500), pick(2, 100), 1, pick(0, 1) ? RED : WHITE, BLUE, static_cast<Part>(pick(0, 3)));
        st.low = pick(1, st.level);
        st.width = pick(1, 4);
        s.steps.push_back(st);
      }
      w.player.start(s, w.now, 15000, run + 1, chosen);
      for (int i = pick(1, 900); i > 0; i--) { w.radio = pick(0, 9) != 0; w.pass(pick(1, 25)); }
    }
    w.radio = true;
    w.player.stop(w.now);
    CHECK(w.run_out(20000), "random choice %d ends", run);
    CHECK(given_back(w, [&](int i) { return had[i]; }), "random choice %d: given back", run);
    for (int i = 0; i < n; i++) CHECK(ever[i] || w.lamps[i].commands == commands[i], "random choice %d: lamp %d was never chosen", run, i);
    lamp = std::max({lamp, w.worst_lamp(), w.light_lamp()});
    together = std::max({together, w.worst_together(), w.light_together()});
    CHECK(w.busiest() <= 20, "%zu commands in the busiest second", w.busiest());
  }
  CHECK(lamp <= 2.5 && together <= 3.0, "random choices: %.1f flashes a second in a lamp, %.1f together", lamp, together);
  printf("   300 random choices: at most %.1f flashes a second in a lamp, %.1f together\n", lamp, together);
}

static void test_missed_frames() {
  // Lamps that miss a tenth, or a third, of all frames still end as they were, most of them. Of three tries, a lamp misses
  // all with 0.1 % and 3.6 %. The rest: a lamp that missed a selector hears the shared "off" of others, and only a power
  // command would switch it on again. Over 12,000 lamps 0.25 % and 6.8 % ended wrong; with
  // 60 shows chance alone gave 20 of 480 once and 41 another time.
  for (double loss : {0.1, 0.33}) {
  int wrong = 0, all = 0;
  for (int seed = 1; seed <= 500; seed++) {
    World w;
    w.rng.seed(seed);
    w.setup(rgbw(8));
    light_up(w);
    w.loss = loss;
    w.player.start(show({step(Op::SPIN, 4000, 1500), step(Op::LAND, 1000, 400)}), w.now, FOREVER, seed);
    CHECK(w.run_out(30000), "ends");
    CHECK(w.light_lamp() <= 3.0, "missed frames: %.1f flashes a second in a lamp", w.light_lamp());
    if (loss < 0.2) CHECK(w.light_together() <= 4.0, "missed frames: %.1f flashes a second together", w.light_together());
    for (int i = 0; i < 8; i++) { all++; wrong += w.lamps[i].on != (before_of(i).d[0] != 0) || (w.lamps[i].on && w.lamps[i].last != before_of(i)); }
  }
  CHECK(wrong < all * (loss < 0.2 ? 0.006 : 0.085), "%.2f lost: %d of %d lamps ended wrong", loss, wrong, all);
  printf("   %.0f %% missed: %d of %d lamps ended wrong\n", loss * 100, wrong, all);
  }
  // What docs/SHOWS.md says about flashes when lamps miss commands: the fastest show there is, 8 lamps.
  for (double loss : {0.0, 0.1, 0.2, 0.33}) {
    double lamp = 0, together = 0;
    for (int seed = 1; seed <= 30; seed++) {
      World w;
      w.loop_ms = 5;
      w.rng.seed(seed);
      w.setup(rgbw(8));
      for (int i = 0; i < 8; i++) w.show(i, WARM);
      w.look();
      w.loss = loss;
      w.player.start(show({step(Op::BREATHE, 20000, 250, 100, 20, WHITE)}, 0, true), w.now, 25000, seed);
      w.run_out(40000);
      lamp = std::max(lamp, w.light_lamp());
      together = std::max(together, w.light_together());
    }
    printf("   %.0f %% missed: up to %.1f flashes a second in a lamp, %.1f in all as one\n", loss * 100, lamp, together);
    CHECK(lamp <= 3.0 && together <= (loss == 0 ? 2.5 : 6.5), "%.2f lost: %.1f and %.1f", loss, lamp, together);
  }
}

// A lamp that missed every selector follows shared commands meant for others. The selector is repeated during a show.
static void test_stray_lamps() {
  // Straight away: one lamp too many is selected, and one too few.
  for (Op op : {Op::BREATHE, Op::SPIN, Op::FADE, Op::HOLD}) {
    World w;
    w.setup(rgbw(6));
    for (int i = 0; i < 6; i++) w.show(i, WARM);
    w.player.start(show({step(Op::FADE, 1000, 0, 50, 0, RED), step(op, 60000, 5000, 100, 20)}), w.now, FOREVER, 1, {0, 1, 2});
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    w.lamps[4].selected = true;
    w.lamps[0].selected = false;
    w.run(5300);
    CHECK(!w.lamps[4].selected && w.lamps[0].selected, "op %d: put right after 5 s", static_cast<int>(op));
    const int had = w.lamps[4].commands;
    w.run(20000);
    CHECK(w.lamps[4].commands == had, "op %d: lamp 5 still follows", static_cast<int>(op));
    if (op != Op::HOLD)  // nothing new to hear there
      CHECK(w.lamps[0].last == w.lamps[1].last, "op %d: lamp 1 plays with the others", static_cast<int>(op));
  }
  // How often and how long, on a radio that loses commands: a show on 6 lamps, then one on 3 of them.
  for (double loss : {0.1, 0.2, 0.33}) {
    int runs = 0, longer = 0;
    double sum = 0, longest = 0;
    const int all = 1000;
    for (int seed = 1; seed <= all; seed++) {
      World w;
      w.rng.seed(seed);
      w.setup(rgbw(6));
      for (int i = 0; i < 6; i++) w.show(i, WARM);
      w.loss = loss;
      w.player.start(show({step(Op::BREATHE, 3000, 3000, 100, 20, WHITE)}), w.now, FOREVER, seed);
      CHECK(w.run_out(30000), "the first show ends");
      w.player.start(show({step(Op::BREATHE, 30000, 5000, 100, 20, RED)}), w.now, FOREVER, seed, {0, 1, 2});
      const uint32_t from = w.now;
      uint32_t last = from;
      const auto heard = [&w]() { return w.lamps[3].commands + w.lamps[4].commands + w.lamps[5].commands; };
      int had = heard();
      w.on_step = [&]() { if (heard() != had) { had = heard(); last = w.now; } };
      CHECK(w.run_out(60000), "the second show ends");
      if (last == from) continue;
      const double s = (last - from) / 1000.0;
      runs++; sum += s; longest = std::max(longest, s); longer += s > 11;
    }
    printf("   %.0f %% missed: another lamp follows in %.1f %% of the shows, for %.1f s on average, at most %.1f s, more than 11 s in %.1f %%\n",
           loss * 100, 100.0 * runs / all, runs ? sum / runs : 0, longest, 100.0 * longer / all);
    CHECK(longer <= all * (loss < 0.15 ? 0.001 : loss < 0.25 ? 0.006 : 0.03), "%.2f missed: %d shows with a lamp that follows for long", loss, longer);
    CHECK(runs == 0 || sum / runs < 9, "%.2f missed: for %.1f s", loss, sum / runs);
  }
}

static void test_selector_repeats() {
  // Every 5 s for half an hour, one frame each, at the usual number of commands.
  {
    World w;
    w.setup(rgbw(8));
    for (int i = 0; i < 8; i++) w.show(i, WARM);
    w.player.start(show({step(Op::BREATHE, 600000, 6000, 100, 20, WHITE)}, 0), w.now, 1800000, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const size_t from = w.air.size();
    w.run(1700000);
    uint32_t last = 0;
    int n = 0;
    for (size_t i = from; i < w.air.size(); i++) {
      if (w.air[i].frame.kind != Frame::SELECT) continue;
      if (last) CHECK(w.air[i].at - last >= 5000 && w.air[i].at - last <= 5200, "%u ms between selectors", w.air[i].at - last);
      last = w.air[i].at;
      n++;
    }
    CHECK(n >= 330 && n <= 340 && w.busiest() <= 20, "%d selectors in 1700 s, %zu commands in the busiest second", n, w.busiest());
  }
  // Sudden changes come as soon after their moment as without repeats: at most one main loop and the gap between two
  // commands. Steps of many lengths, so that the repeat falls due at every point of one.
  uint32_t late = 0;
  for (uint32_t ms = 600; ms <= 1700; ms += 30) {
    World w;
    w.setup(rgbw(4));
    for (int i = 0; i < 4; i++) w.show(i, WARM);
    w.player.start(show({step(Op::FADE, ms, 0, 100, 0, RED), step(Op::FADE, ms, 0, 100, 0, BLUE)}, 0), w.now, 70000, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const uint32_t play = w.now;
    const size_t from = w.air.size();
    w.run(300);
    for (uint32_t k = 1; k * ms < 60000; k++) {
      while (w.now - play < k * ms) w.pass();
      while ((w.lamps[3].b == 255) != (k % 2 == 1) && w.now - play < k * ms + ms) w.pass();
      late = std::max(late, w.now - play - k * ms);
    }
    int n = 0;
    for (size_t i = from; i < w.air.size(); i++) n += w.air[i].frame.kind == Frame::SELECT;
    CHECK(n >= 10, "steps of %u ms: %d selectors in a minute", ms, n);
  }
  CHECK(late <= 10, "a change comes %u ms after its moment", late);
  // The same for a light that runs along the lamps. Without repeats of the selector 84 of the 2,071 moves come 50 or 100 ms
  // late as well, because the frame before them has just gone out.
  int moved = 0, waited = 0;
  late = 0;
  for (uint16_t ms = 600; ms <= 1700; ms += 30) {
    World w;
    w.setup(rgbw(5));
    for (int i = 0; i < 5; i++) w.show(i, WARM);
    w.player.start(show({step(Op::CHASE, 60000, ms, 100, 25, RED, BLUE)}), w.now, 70000, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const uint32_t play = w.now;
    const size_t from = w.air.size();
    w.run(500);
    for (uint32_t k = 1; k * ms < 59000; k++) {
      while (w.now - play < k * ms) w.pass();
      while (w.lamps[k % 5].r != 255 && w.now - play < k * ms + ms) w.pass();
      late = std::max(late, w.now - play - k * ms);
      moved++;
      waited += w.now - play - k * ms > 10;
    }
    int n = 0;
    for (size_t i = from; i < w.air.size(); i++) n += w.air[i].frame.kind == Frame::SELECT;
    CHECK(n >= 10, "a light that runs, %d ms: %d selectors in a minute", ms, n);
  }
  CHECK(late <= 100 && waited <= 84, "the light comes up to %u ms after its moment, %d of %d times late", late, waited, moved);
  // The longest stretch without a good moment: steps so short that every command is a change.
  {
    World w;
    w.setup(rgbw(4));
    for (int i = 0; i < 4; i++) w.show(i, WARM);
    std::vector<Step> steps;
    for (int k = 1; k < 17; k++) steps.push_back(step(Op::FADE, 100, 0, k < 9 ? 20 + 8 * k : 148 - 8 * (k - 8) - 64, 0, WHITE));
    w.player.start(show(steps, 0), w.now, 70000, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    uint32_t last = w.now, most = 0;
    const size_t from = w.air.size();
    w.run(60000);
    for (size_t i = from; i < w.air.size(); i++)
      if (w.air[i].frame.kind == Frame::SELECT) { most = std::max(most, w.air[i].at - last); last = w.air[i].at; }
    most = std::max(most, w.now - last);
    CHECK(most > 9000 && most <= 10200, "short steps: %u ms without a selector", most);
  }
  // Lamps that were given back, and lamps someone took, are not selected again.
  {
    World w;
    w.setup(rgbw(6));
    for (int i = 0; i < 6; i++) w.show(i, WARM);
    w.player.start(show({step(Op::BREATHE, 60000, 5000, 100, 20, RED)}), w.now, FOREVER, 1);
    w.run(8000);
    w.player.start(show({step(Op::BREATHE, 60000, 5000, 100, 20, BLUE)}), w.now, FOREVER, 1, {0, 1});
    w.run(4000);
    for (int i = 2; i < 6; i++) CHECK(w.player.released(i), "lamp %d is given back", i + 1);
    const size_t from = w.air.size();
    w.run(20000);
    for (size_t i = from; i < w.air.size(); i++) CHECK(!names(w.air[i].frame, {3, 4, 5, 6}), "a lamp that was given back is named");
  }
  // Stop doesn't wait for one.
  {
    World w;
    w.setup(rgbw(6));
    for (int i = 0; i < 6; i++) w.show(i, WARM);
    w.player.start(show({step(Op::HOLD, 60000)}), w.now, FOREVER, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    for (int i = 0; i < 2000 && (w.air.back().frame.kind != Frame::SELECT || w.now - w.air.back().at < 4950); i++) w.pass();
    w.player.stop(w.now);
    const size_t from = w.air.size();
    CHECK(w.run_out(5000), "ends");
    CHECK(w.air.size() > from && w.air[from].frame.kind == Frame::GROUP, "Stop: the lamps' look goes first");
  }
}

static void test_real_flashes() {
  // Small changes near full brightness are real flashes, though they look small on the eye's scale. Counted by the light
  // itself, not by the player's rule. ESPHome's usual loop and the fast one.
  const struct { uint8_t low, high; uint16_t period; } cases[] = {{88, 97, 200}, {85, 94, 200}, {80, 90, 250}, {20, 100, 250}};
  for (const auto &x : cases)
    for (uint32_t loop : {16u, 2u}) {
      World w;
      w.loop_ms = loop;
      w.setup(rgbw(5));
      for (int i = 0; i < 5; i++) w.show(i, WARM);
      w.look();
      w.player.start(show({step(Op::BREATHE, 20000, x.period, x.high, x.low, WHITE)}, 0, true), w.now, 25000, 1);
      CHECK(w.run_out(40000), "ends");
      CHECK(w.light_lamp() <= 2.5 && w.light_together() <= 2.5, "%d..%d in %d ms, loop %u: %.1f flashes a second in a lamp, %.1f together",
            x.low, x.high, x.period, loop, w.light_lamp(), w.light_together());
    }
  // The counter itself: 5 changes to 0.80 and back up to 0.91 in a second are 5 flashes, smaller ones none.
  LightLog big, small, slope;
  for (int i = 0; i < 40; i++) { big.add(i * 100, i % 2 ? 0.80 : 0.91); small.add(i * 100, i % 2 ? 0.80 : 0.89); }
  for (int i = 0; i < 100; i++) slope.add(i * 10, i < 50 ? i / 50.0 : (100 - i) / 50.0);
  CHECK(flashes(big.moves()) == 5.0 && flashes(small.moves()) == 0 && flashes(slope.moves()) == 1.0, "the counter: %.1f %.1f %.1f",
        flashes(big.moves()), flashes(small.moves()), flashes(slope.moves()));
}

static void test_brightness_flashes() {
  // Flashes in different colors one after another: each color stays within the limit, the brightness has to as well.
  const Color rgb_white{Color::RGB, 255, 255, 255}, app_white{Color::RGB, 85, 85, 85};
  const Color two[] = {RED, GREEN}, all[] = {RED, GREEN, BLUE}, whites[] = {WHITE, GREEN};
  auto in_turn = [&](const Color *c, int n, uint32_t ms) {
    std::vector<Step> s;
    for (int i = 0; i < n; i++) { s.push_back(step(Op::FADE, ms, 0, 100, 0, c[i])); s.push_back(step(Op::FADE, ms, 0, 0, 0, c[i])); }
    return s;
  };
  for (uint32_t ms : {100u, 125u, 150u, 200u})
    for (int n : {1, 5})
      for (uint32_t loop : {16u, 2u})
        for (int kind = 0; kind < 3; kind++)
          for (bool flag : {true, false}) {
            World w;
            w.loop_ms = loop;
            w.setup(rgbw(n));
            for (int i = 0; i < n; i++) w.show(i, WARM);
            w.look();
            w.player.start(show(in_turn(kind == 0 ? two : kind == 1 ? all : whites, kind == 1 ? 3 : 2, ms), 0, flag), w.now, 25000, 1);
            CHECK(w.run_out(40000), "ends");
            if (kind == 0 && flag) printf("   red and green in turn, %u ms, %d lamps, loop %u: %.1f\n", ms, n, loop, w.light_lamp());
            CHECK(w.light_lamp() <= 2.5 && w.light_together() <= 2.5, "%u ms, %d lamps, loop %u, kind %d, flag %d: %.1f in a lamp, %.1f together",
                  ms, n, loop, kind, flag, w.light_lamp(), w.light_together());
          }
  // One half in red, then the other in green: each lamp and each color is within the limit, the room's brightness has to be.
  for (uint32_t ms : {100u, 125u, 150u}) {
    World w;
    w.setup(rgbw(4));
    for (int i = 0; i < 4; i++) w.show(i, WARM);
    w.look();
    std::vector<Step> s;
    for (int half = 0; half < 2; half++)
      for (int level : {100, 0}) s.push_back(step(Op::FADE, ms, 0, level, 0, half ? GREEN : RED, {}, half ? Part::B : Part::A));
    w.player.start(show(s, 0, true), w.now, 25000, 1);
    CHECK(w.run_out(40000), "ends");
    CHECK(flashes(w.light_mean[3].moves()) <= 2.5, "halves in turn, %u ms: the average flashes %.1f times", ms, flashes(w.light_mean[3].moves()));
  }
  // White LEDs are not exactly as bright as all colors at full, nor is the app's white from colors: from one kind of
  // white to another is a flash on such a lamp, though they count as equally bright.
  for (const Color &other : {WHITE, app_white})
    for (double real : {0.4, 1.0}) {
      World w;
      w.setup(rgbw(3));
      for (int i = 0; i < 3; i++) { w.show(i, WARM); w.lamps[i].white_led = w.lamps[i].white_rgb = real; }
      w.look();
      w.player.start(show({step(Op::FADE, 100, 0, 100, 0, rgb_white), step(Op::FADE, 100, 0, 100, 0, other)}, 0, true), w.now, 25000, 1);
      CHECK(w.run_out(40000), "ends");
      CHECK(w.light_lamp() <= 2.5 && w.light_together() <= 2.5, "two kinds of white, %.1f: %.1f, %.1f", real, w.light_lamp(), w.light_together());
    }
  // White counts with all of its light.
  const Light warm = ShowPlayer::seen(data({0xFF, 0, 0, 0, 127, 0}), {}), cold = ShowPlayer::seen(data({0xFF, 0, 0, 0, 0, 127}), {});
  CHECK(warm[CH_BRIGHTNESS] == LIGHT_MAX && cold == warm && warm[CH_COLOR_LEDS] == 0, "warm or cold white alone is as bright as all colors");
  CHECK(ShowPlayer::seen(data({0xFF, 0, 0, 255, 0, 0}), {})[CH_BRIGHTNESS] == 715, "green alone is less");
  CHECK(ShowPlayer::seen(data({0xFF, 0, 0, 255, 0, 127}), {})[CH_BRIGHTNESS] == LIGHT_MAX, "white with a color");
}

static void test_lamp_effect() {
  // A lamp that runs an effect of its own needs a full look first: brightness alone ends the effect, brings back what was
  // before it and is not taken. The bridge can't know who runs one, so every lamp gets the full look first.
  for (int n : {1, 3, 8, 64})
    for (uint32_t max : {1000u, 20000u})  // 1 s: the end begins at once
      for (int kind = 0; kind < 4; kind++) {
        World w;
        w.setup(rgbw(n));
        auto had = [&](int i) { return kind == 0 ? WARM : kind == 1 ? TEAL : before_of(i); };
        for (int i = 0; i < n; i++) {
          if (kind == 3) { w.lamps[i].on = true; } else { w.show(i, had(i)); }  // 3: the bridge knows nothing
          w.lamps[i].effect = true;
        }
        w.player.start(show({step(Op::HOLD, 3000)}), w.now, max, 1);
        CHECK(w.run_out(40000), "ends");
        for (const auto &l : w.lamps) {
          const Frame *first = nullptr;
          for (const auto &a : w.air) {
            const auto &f = a.frame;
            if (f.kind == Frame::SELECT || std::find(f.ids.begin(), f.ids.end(), l.id) == f.ids.end()) continue;
            if (f.data.n == 1 && f.data.d[0] == 0x80) continue;  // the power command
            first = &f;
            break;
          }
          CHECK(first != nullptr && (first->data.n == 6 || first->data.d[0] == 0), "%d lamps, kind %d, %u ms: lamp %d got brightness only", n, kind, max, l.id);
        }
        CHECK(kind == 3 || given_back(w, had), "%d lamps, kind %d: given back", n, kind);
      }
  // The fade down starts in the lamp's own color.
  World w;
  w.setup(rgbw(2));
  for (int i = 0; i < 2; i++) { w.show(i, TEAL); w.lamps[i].effect = true; }
  w.player.start(show({step(Op::HOLD, 3000)}), w.now, 20000, 1);
  w.run(400);
  for (const auto &l : w.lamps) CHECK(!l.white && l.b == 200 && l.g == 180 && l.level < 32 && !l.effect, "teal, darker (%d)", l.level);
}

static void test_usual_loop() {
  // With ESPHome's 16 ms between two passes there are fewer commands, but the show keeps its time and its limits.
  for (uint32_t loop : {2u, 16u}) {
    World w;
    w.loop_ms = loop;
    w.setup(rgbw(6));
    light_up(w);
    w.look();
    w.player.start(show({step(Op::BREATHE, 12000, 3000, 100, 20, WHITE)}), w.now, FOREVER, 1);
    while (w.player.phase() != ShowPlayer::Phase::PLAY) w.pass();
    const uint32_t play = w.now;
    const size_t from = w.air.size();
    w.run(10000);
    const double rate = (w.air.size() - from) / 10.0;
    CHECK(loop == 2 ? rate > 18 && rate <= 20 : rate > 14 && rate < 16.5, "loop %u: %.1f commands a second", loop, rate);
    while (w.player.phase() == ShowPlayer::Phase::PLAY) w.pass();
    CHECK(w.now - play >= 12000 && w.now - play < 12050, "loop %u: %u ms", loop, w.now - play);
    CHECK(w.run_out(9000) && given_back(w), "loop %u: given back", loop);
  }
}

static void test_right_already() {
  // A lamp that shows what it is to get back anyway still gets it, as often as the others: it may have missed it before.
  const Data full = data({0xFF, 0, 0, 0, 127, 127});
  for (int n : {1, 6}) {
    World w;
    w.setup(rgbw(n));
    for (int i = 0; i < n; i++) w.show(i, full);
    w.player.start(show({step(Op::HOLD, 60000)}), w.now, FOREVER, 1);
    w.run(8000);
    const size_t from = w.air.size();
    w.run(1000);
    CHECK(w.air.size() == from, "all have what they should, nothing more to send");
    for (auto &l : w.lamps) l.commands = 0;
    w.player.stop(w.now);
    CHECK(w.run_out(3000), "ends");
    for (const auto &l : w.lamps) CHECK(l.commands >= ShowPlayer::COPIES && l.last == full, "%d lamps: lamp %d got it %d times", n, l.id, l.commands);
  }
}

static void test_flash_guard() {
  const Light dark{}, half = light_of(500, 500, 500, 0), full = light_of(1000, 1000, 1000, 0), red = light_of(1000, 0, 0, 1000),
              green = light_of(0, 1000, 0, 1000);
  // One command makes a dark lamp brighter and a bright one darker: for whoever sees both, that is there and back.
  FlashGuard g;
  g.set_lamps(2);
  uint32_t t = 1000;
  int ok = 0;
  g.apply({{0, half}}, t);  // half a flash already: one more is allowed, a second would make two and a half
  for (int i = 0; i < 10; i++) {
    g.shows(0, dark);
    g.shows(1, full);
    if (g.allowed({{0, half}, {1, half}}, t, 2)) { g.apply({{0, half}, {1, half}}, t); ok++; }
    t += 50;
  }
  CHECK(ok == 1, "up and down in one command counts as a flash (%d in half a second)", ok);
  // What a lamp showed is new at every start, its last flashes are not.
  FlashGuard h;
  h.set_lamps(1);
  t = 1000;
  ok = 0;
  for (int i = 0; i < 10; i++) {
    h.shows(0, dark);
    if (h.allowed({{0, full}}, t, 2)) { h.apply({{0, full}}, t); ok++; }
    t += 50;
  }
  CHECK(ok == 4, "a new start forgets no flash (%d changes in half a second)", ok);
  // Red to green and back, equally bright: a flash too.
  FlashGuard k;
  k.set_lamps(1);
  k.shows(0, red);
  t = 1000;
  ok = 0;
  for (int i = 0; i < 20; i++) {
    const Light &to = ok % 2 ? red : green;
    if (k.allowed({{0, to}}, t, 1)) { k.apply({{0, to}}, t); ok++; }
    t += 50;
  }
  CHECK(ok == 2, "a change of color counts (%d in a second)", ok);
  // Blue stays on; green joins it in one lamp, red in the other, in turn. Each lamp and each color is within the limit, the
  // brightness of the two together would not be.
  // The same with 38 lamps beside them that aren't in the show, or have left it.
  const Light blue = light_of(0, 0, 1000, 1000), cyan = light_of(0, 1000, 1000, 1000), violet = light_of(1000, 0, 1000, 1000);
  for (int others = 0; others < 3; others++) {
  FlashGuard m;
  m.set_lamps(others ? 40 : 2);
  std::vector<bool> in(40, others == 2);
  in[0] = in[1] = true;
  if (others) m.only(in);
  if (others == 2) for (int i = 2; i < 40; i++) m.leaves(i);
  m.shows(0, blue);
  m.shows(1, blue);
  t = 1000;
  ok = 0;
  for (int i = 0; i < 20; i++) {
    const uint8_t lamp = ok / 2 % 2;
    const Light &to = ok % 2 ? blue : lamp ? violet : cyan;
    if (m.allowed({{lamp, to}}, t, 2)) { m.apply({{lamp, to}}, t); ok++; }
    t += 50;
  }
  CHECK(ok == 4, "the average brightness counts (%d changes in a second, %d)", ok, others);
  }
  // What counts as a change, on both scales and in both directions.
  const struct { uint16_t from, to; bool counts; } steps[] = {{900, 949, false}, {900, 950, true}, {500, 550, true},
      {0, 7, false}, {0, 8, true}, {10, 35, false}, {10, 36, true}, {1000, 1000, false}, {950, 900, false}};
  for (const auto &s : steps)
    CHECK(FlashGuard::brighter(s.from, s.to) == s.counts, "%d to %d", s.from, s.to);
  // The power command may light a lamp up as bright as it can.
  CHECK((ShowPlayer::seen(data({0x80}), full) == full && ShowPlayer::seen(OFF, full) == dark), "the power command counts as light");
}

static void test_flash_limit() {
  // Shows that ask for far too much, handed straight to the player as if no check had seen them.
  std::vector<std::pair<const char *, std::vector<Step>>> wild = {
      {"strobe", {step(Op::BREATHE, 20000, 200, 100, 1, WHITE)}},
      {"blue strobe", {step(Op::BREATHE, 20000, 250, 100, 1, BLUE)}},
      {"dim strobe", {step(Op::BREATHE, 20000, 250, 30, 5, WHITE)}},
      {"red and green", {step(Op::FADE, 100, 0, 100, 0, RED), step(Op::FADE, 100, 0, 100, 0, GREEN)}},
      {"two halves in turn", {step(Op::FADE, 100, 0, 100, 0, WHITE, {}, Part::A), step(Op::FADE, 100, 0, 1, 0, WHITE, {}, Part::B),
                              step(Op::FADE, 100, 0, 1, 0, WHITE, {}, Part::A), step(Op::FADE, 100, 0, 100, 0, WHITE, {}, Part::B)}},
      {"fast chase", {step(Op::CHASE, 20000, 200, 100, 1, WHITE, WHITE)}},
      {"fast spin", {step(Op::SPIN, 20000, 200)}},
  };
  for (const auto &x : wild)
    for (bool flag : {false, true})
      for (int n : {1, 2, 5, 12}) {
        World w;
        w.setup(rgbw(n));
        light_up(w);
        w.look();
        w.player.start(show(x.second, 0, flag), w.now, 25000, 4);
        CHECK(w.run_out(40000), "ends");
        CHECK(w.worst_lamp() <= 2.5 && w.light_lamp() <= 2.5, "%s, %d lamps, flag %d: %.1f and %.1f flashes a second in a lamp", x.first, n, flag, w.worst_lamp(), w.light_lamp());
        CHECK(w.worst_together() <= 3.0 && w.light_together() <= 3.0, "%s, %d lamps, flag %d: %.1f and %.1f together", x.first, n, flag, w.worst_together(), w.light_together());
        CHECK(w.player.held() > 0 || &x > &wild[2], "%s, %d lamps: something was held back", x.first, n);
        CHECK(given_back(w), "%s, %d lamps: given back", x.first, n);
        if (!flag) {
          // Without the flag at most one: only the steps of the show, not the start and the end.
          double worst = 0;
          for (const auto &l : w.flash) for (const auto &c : l) {
            FlashCount part = c;
            part.turns.clear();
            for (const auto &t : c.turns) if (t.first > 107000 && t.first < 123500) part.turns.push_back(t);
            worst = std::max(worst, part.worst());
          }
          worst = std::max(worst, w.light_lamp(107000, 123500));
          CHECK(worst <= 1.5, "%s, %d lamps, no flag: %.1f flashes a second", x.first, n, worst);
        }
      }
  // Starting and stopping again and again is no way around it either.
  World w;
  w.setup(rgbw(4));
  for (int i = 0; i < 4; i++) w.show(i, data({0xFF, 0, 0, 0, 127, 127}));
  w.look();
  for (int i = 0; i < 40; i++) {
    w.player.start(show({step(Op::HOLD, 1000)}), w.now, FOREVER, 1);
    w.run(150 + i * 40);
    w.player.stop(w.now);
    w.run(150);
  }
  CHECK(w.light_lamp() <= 2.5 && w.light_together() <= 2.5, "start and stop: %.1f, together %.1f", w.light_lamp(), w.light_together());
}

static void test_random_shows() {
  std::mt19937 rng(42);
  auto pick = [&](int lo, int hi) { return std::uniform_int_distribution<int>(lo, hi)(rng); };
  double lamp = 0, together = 0;
  size_t busiest = 0;
  for (int run = 0; run < 400; run++) {
    World w;
    w.rng.seed(run);
    std::vector<ShowPlayer::Lamp> list;
    for (int i = 0, id = pick(1, 40), n = pick(1, 16); i < n; i++, id += pick(1, 13))
      list.push_back({static_cast<uint8_t>(id), static_cast<LampType>(pick(0, 3)), static_cast<uint16_t>(pick(0, 3) ? 43169 : 0), static_cast<uint8_t>(pick(0, 5) == 0)});
    for (auto &l : list) if (l.type != LampType::RGBW && l.type_code) l.type_code = 100 + static_cast<int>(l.type);
    std::shuffle(list.begin(), list.end(), rng);
    w.setup(list);
    std::vector<Data> had;
    for (size_t i = 0; i < list.size(); i++) {
      had.push_back(pick(0, 2) == 0 ? OFF : list[i].type == LampType::DIMMABLE ? data({static_cast<uint8_t>(pick(129, 255))}) : before_of(pick(1, 2)));
      w.show(i, had.back());
    }
    w.look();
    Show s;
    s.flashes = pick(0, 1);
    s.repeat = pick(0, 3);
    auto color = [&]() { const Color all[] = {{}, WHITE, RED, GREEN, BLUE, {Color::RGB, 255, 90, 0}}; return all[pick(0, 5)]; };
    for (int k = pick(1, 6); k > 0; k--) {
      Step st = step(static_cast<Op>(pick(0, 5)), pick(0, 1) ? pick(100, 900) : pick(1000, 6000), pick(200, 2500), pick(2, 100), 1, color(), color(), static_cast<Part>(pick(0, 3)));
      st.low = pick(1, st.level);
      st.width = pick(1, 4);
      s.steps.push_back(st);
    }
    w.player.start(s, w.now, 15000, run + 1);
    const int stop = pick(0, 3) == 0 ? pick(1, 1400) : 100000;
    for (int i = 0; w.player.running() && i < 5000; i++) {
      if (i == stop) w.player.stop(w.now);
      w.radio = pick(0, 9) != 0;
      w.pass(pick(1, 25));
    }
    CHECK(!w.player.running(), "random show %d ends", run);
    CHECK(given_back(w, [&](int i) { return had[i]; }), "random show %d: given back", run);
    lamp = std::max({lamp, w.worst_lamp(), w.light_lamp()});
    together = std::max({together, w.worst_together(), w.light_together()});
    busiest = std::max(busiest, w.busiest());
  }
  CHECK(lamp <= 2.5 && together <= 3.0, "random shows: %.1f flashes a second in a lamp, %.1f together", lamp, together);
  CHECK(busiest <= 20, "random shows: %zu commands in the busiest second", busiest);
  printf("   400 random shows: at most %.1f flashes a second in a lamp, %.1f together, %zu commands a second\n", lamp, together, busiest);
}

static void test_bad_shows() {
  // A good one, then every length and every byte changed: refused or within the limits, never a crash.
  std::vector<uint8_t> good = {'L', 'S', 1, 0, 1, 0, 2, 1, 255, 0, 0};
  auto add = [&](std::vector<uint8_t> s) { good.insert(good.end(), s.begin(), s.end()); };
  add({2, 0, 100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0xB8, 0x0B, 0xE8, 3, 0, 0, 0, 0});
  add({5, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0xE8, 3, 0xE8, 3, 0, 0, 0, 1});
  Show s;
  CHECK(parse_show(good.data(), good.size(), s) == nullptr && s.steps.size() == 2 && s.colors.size() == 1, "a good show");
  CHECK(s.steps[0].ms == 3000 && s.steps[0].time == 1000 && s.steps[1].part == Part::A, "its values");
  CHECK(parse_show(nullptr, 0, s) != nullptr, "nothing");
  for (size_t n = 0; n < good.size(); n++) {
    std::vector<uint8_t> cut(good.begin(), good.begin() + n);  // its own buffer, so a read past the end is found
    CHECK(parse_show(cut.data(), n, s) != nullptr, "cut to %zu bytes", n);
  }
  auto longer = good;
  longer.push_back(0);
  CHECK(parse_show(longer.data(), longer.size(), s) != nullptr, "a byte too many");
  int refused = 0;
  for (size_t i = 0; i < good.size(); i++)
    for (int v = 0; v < 256; v++) {
      auto bad = good;
      bad[i] = v;
      if (parse_show(bad.data(), bad.size(), s) != nullptr) { refused++; continue; }
      for (const auto &st : s.steps) {
        CHECK(st.level <= 100 && st.low <= 100 && st.width >= 1, "byte %zu = %d", i, v);
        CHECK(st.time >= STEP_TIME_MIN && st.time <= STEP_TIME_MAX, "byte %zu = %d: time", i, v);
        CHECK(st.op == Op::HOLD || st.op == Op::FADE || st.ms >= STEP_MS_MIN, "byte %zu = %d: period", i, v);
        CHECK(st.first_color + st.colors <= static_cast<int>(s.colors.size()), "byte %zu = %d: colors", i, v);
      }
      World w;
      w.setup(rgbw(3));
      w.player.start(s, w.now, 6000, 1);
      w.run(300);
      for (int k = 0; k < 12; k++) w.pass(1000);
    }
  CHECK(refused > 3000, "%d changed shows were refused", refused);
}

int main() {
  const std::pair<const char *, void (*)()> tests[] = {
      {"start and end", test_start_and_end}, {"timing under load", test_timing_under_load}, {"commands a second", test_budget},
      {"shared commands", test_shared_commands}, {"more lamps than one command", test_more_lamps_than_one_command},
      {"chase and land", test_chase_and_land}, {"no lamp starves", test_no_lamp_starves}, {"stop at every moment", test_stop_everywhere}, {"longest time", test_max_time},
      {"lamps the user takes", test_released}, {"unknown lamps, restarts", test_unknown_and_restart},
      {"chosen lamps", test_chosen_lamps}, {"parts of chosen lamps", test_parts_of_chosen_lamps},
      {"other lamps take over", test_other_lamps_take_over}, {"lamps that leave", test_leaving_details}, {"random choices", test_random_choices},
      {"missed frames", test_missed_frames}, {"lamps that follow by mistake", test_stray_lamps}, {"selectors again", test_selector_repeats}, {"flash guard", test_flash_guard}, {"flash limit", test_flash_limit}, {"flashes near full brightness", test_real_flashes},
      {"flashes in brightness", test_brightness_flashes}, {"lamps with an effect of their own", test_lamp_effect}, {"the usual loop", test_usual_loop}, {"lamps that are right already", test_right_already}, {"random shows", test_random_shows},
      {"bad shows", test_bad_shows}};
  for (const auto &t : tests) {
    const int before = failures;
    t.second();
    printf("%s %s\n", failures == before ? "ok  " : "FAIL", t.first);
  }
  if (failures) { printf("%d failures\n", failures); return 1; }
  printf("light show player tests passed\n");
  return 0;
}
