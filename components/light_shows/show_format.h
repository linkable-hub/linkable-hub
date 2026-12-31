// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// A light show as the firmware holds it (docs/SHOWS.md). show_file.py turns a show file into these bytes; parse_show()
// checks every value again and trusts none of them. No radio, no ESPHome.
//
// "LS" format 0 repeat_lo repeat_hi steps colors, then the colors (3 bytes each), then the steps (STEP_BYTES each):
// op part level low | color: kind r g b | back color: kind r g b | width 0 | ms:2 | time:4 | first_color colors
#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>

namespace esphome {
namespace light_shows {

static constexpr uint8_t SHOW_FORMAT = 1;
static constexpr size_t SHOW_HEADER_BYTES = 8, STEP_BYTES = 22;
static constexpr uint8_t STEPS_MAX = 64, COLORS_MAX = 24;
static constexpr uint16_t REPEAT_MAX = 1000;
// ms. The least is what the radio can do, one command in 50 ms: one for a step or a move of a chase, two for a period or
// a turn (there and back).
static constexpr uint32_t STEP_TIME_MIN = 50, STEP_TIME_MAX = 600000;
static constexpr uint16_t MOVE_MS_MIN = 50, PERIOD_MS_MIN = 100, STEP_MS_MAX = 60000;

enum class Op : uint8_t { HOLD = 0, FADE, BREATHE, CHASE, SPIN, LAND };
enum class Part : uint8_t { ALL = 0, A, B, ACCENT };
static constexpr uint8_t PARTS = 4;

struct Color {
  enum Kind : uint8_t { KEEP = 0, WHITE, RGB };
  uint8_t kind{KEEP}, r{0}, g{0}, b{0};
  bool operator==(const Color &o) const {
    return kind == o.kind && (kind != RGB || (r == o.r && g == o.g && b == o.b));
  }
};

struct Step {
  Op op{Op::HOLD};
  Part part{Part::ALL};
  uint8_t level{0}, low{0};  // percent as the eye sees it; 0 = as it is
  Color color, back;
  uint8_t width{1};
  uint16_t ms{0};
  uint32_t time{0};
  uint8_t first_color{0}, colors{0};
};

struct Show {
  uint16_t repeat{1};  // 0 = until stopped
  std::vector<Color> colors;
  std::vector<Step> steps;
};

// nullptr if the show is good, else what is wrong with it.
inline const char *parse_show(const uint8_t *d, size_t len, Show &out) {
  out = Show{};
  if (d == nullptr || len < SHOW_HEADER_BYTES || d[0] != 'L' || d[1] != 'S')
    return "not a light show";
  if (d[2] != SHOW_FORMAT)
    return "made for another format version";
  if (d[3] != 0)
    return "unknown flags";
  out.repeat = static_cast<uint16_t>(d[4] | d[5] << 8);
  const uint8_t steps = d[6], colors = d[7];
  if (out.repeat > REPEAT_MAX || steps == 0 || steps > STEPS_MAX || colors > COLORS_MAX)
    return "too many steps, colors or repeats, or no steps";
  if (len != SHOW_HEADER_BYTES + colors * 3u + steps * STEP_BYTES)
    return "wrong length";
  const uint8_t *p = d + SHOW_HEADER_BYTES;
  for (uint8_t i = 0; i < colors; i++, p += 3)
    out.colors.push_back(Color{Color::RGB, p[0], p[1], p[2]});
  for (uint8_t i = 0; i < steps; i++, p += STEP_BYTES) {
    Step s;
    if (p[0] > static_cast<uint8_t>(Op::LAND) || p[1] >= PARTS)
      return "unknown step or part";
    s.op = static_cast<Op>(p[0]);
    s.part = static_cast<Part>(p[1]);
    s.level = p[2];
    s.low = p[3];
    if (s.level > 100 || s.low > 100 || p[4] > Color::RGB || p[8] > Color::RGB)
      return "a level or color is out of range";
    s.color = Color{p[4], p[5], p[6], p[7]};
    s.back = Color{p[8], p[9], p[10], p[11]};
    s.width = p[12];
    s.ms = static_cast<uint16_t>(p[14] | p[15] << 8);
    s.time = p[16] | p[17] << 8 | p[18] << 16 | static_cast<uint32_t>(p[19]) << 24;
    s.first_color = p[20];
    s.colors = p[21];
    if (p[13] != 0 || s.time < STEP_TIME_MIN || s.time > STEP_TIME_MAX)
      return "a time is out of range";
    const bool timed = s.op != Op::HOLD && s.op != Op::FADE;
    if (timed ? s.ms < (s.op == Op::CHASE ? MOVE_MS_MIN : PERIOD_MS_MIN) || s.ms > STEP_MS_MAX : s.ms != 0)
      return "a period is out of range";
    if (s.width == 0 || s.first_color + s.colors > colors)
      return "a width or color list is out of range";
    if ((s.op == Op::FADE || s.op == Op::BREATHE || s.op == Op::CHASE) && s.level == 0)
      return "a level is missing";
    if ((s.op == Op::BREATHE || s.op == Op::CHASE) && s.low == 0)
      return "a level is missing";
    out.steps.push_back(s);
  }
  return nullptr;
}

}  // namespace light_shows
}  // namespace esphome
