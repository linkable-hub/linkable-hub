// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// The part of scripts/show_preview.py that plays a show: the bridge's own player (components/light_shows) on the made-up
// lamps of its tests. Usage: show_preview <lamps> <seconds>, the packed show as hex on stdin.
// Prints "c <ms> <lamp> <r> <g> <b>" for every change of a lamp (0..100, as the eye sees it), "p <ms> <phase>" for every
// phase, "f <ms>" for every command, and "s <name> <value>" at the end.
#include <cstdio>
#include <cstdlib>
#include <string>
#include "show_sim.h"
using namespace sim;

struct Wanted : ShowPlayer {
  using ShowPlayer::want_;
};

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  const int n = atoi(argv[1]), seconds = atoi(argv[2]);
  if (n < 1 || n > ShowPlayer::LAMPS_MAX || seconds < 1 || seconds > 3600) return 2;
  std::vector<uint8_t> bytes;
  for (unsigned x; scanf("%2x", &x) == 1;) bytes.push_back(x);
  Show show;
  if (const char *why = parse_show(bytes.data(), bytes.size(), show)) { printf("s error %s\n", why); return 1; }
  World w;
  std::vector<ShowPlayer::Lamp> lamps;
  for (int i = 0; i < n; i++) lamps.push_back({static_cast<uint8_t>(i + 1), LampType::RGBW, 43169, 0});
  w.setup(lamps);
  for (int i = 0; i < n; i++) w.show(i, data({0xC0, 0, 0, 0, 127, 127}));  // before the show: white, half bright
  w.look();
  const uint32_t t0 = w.now;
  std::vector<std::array<int, 3>> was(n, {-1, -1, -1});
  int phase = -1;
  std::vector<uint32_t> off_since(n, 0);
  uint32_t behind = 0;
  size_t aired = 0, play_frames = 0;
  uint32_t play_from = 0, play_to = 0;
  auto print = [&]() {
    for (int i = 0; i < n; i++) {
      std::array<int, 3> v{};
      for (int c = 0; c < 3; c++) v[c] = static_cast<int>(w.lamps[i].eye(c));
      if (v != was[i]) printf("c %u %d %d %d %d\n", w.now - t0, i, v[0], v[1], v[2]);
      was[i] = v;
    }
    for (; aired < w.air.size(); aired++) {
      printf("f %u\n", w.air[aired].at - t0);
      play_frames += w.player.phase() == ShowPlayer::Phase::PLAY;
    }
    if (static_cast<int>(w.player.phase()) != phase) {
      phase = static_cast<int>(w.player.phase());
      printf("p %u %d\n", w.now - t0, phase);
    }
    if (w.player.phase() != ShowPlayer::Phase::PLAY) return;
    if (play_from == 0) play_from = w.now;
    play_to = w.now;
    for (int i = 0; i < n; i++) {
      // How long a lamp shows something clearly else than the file asks for.
      const Light want = ShowPlayer::seen((w.player.*&Wanted::want_)(i, w.now), light_of(LIGHT_MAX, LIGHT_MAX, LIGHT_MAX, 0));
      int most = 0;
      for (int c = 0; c < 3; c++) most = std::max(most, abs(static_cast<int>(100 * std::sqrt(want[c] / double(LIGHT_MAX)) + 0.5) - was[i][c]));
      if (most < 20) off_since[i] = 0;
      else if (off_since[i] == 0) off_since[i] = w.now;
      else behind = std::max(behind, w.now - off_since[i]);
    }
  };
  w.on_step = print;
  print();
  w.player.start(show, w.now, static_cast<uint32_t>(seconds) * 1000, 1);
  w.run_out(3700000);
  print();
  printf("s length_ms %u\ns commands %zu\ns busiest_second %zu\n", w.now - t0, w.air.size(), w.busiest());
  printf("s play_rate %.1f\n", play_to > play_from ? 1000.0 * play_frames / (play_to - play_from) : 0.0);
  printf("s behind_ms %u\ns held_back %u\n", behind, w.player.held());
  printf("s flashes_lamp %.1f\ns flashes_together %.1f\n", w.light_lamp(), w.light_together());
  return 0;
}
