// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Timers stored in the lamps: layout of the two timer lists (docs/protocols/fastcon.md, "Lamp timers").
// Pure header (no ESPHome types), host-tested in tests/fastcon/timers_test.cpp.
#pragma once

#include <array>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace esphome {
namespace fastcon {

static constexpr size_t COLOR_TIMERS = 3;       // lamps with the color_timer capability
static constexpr size_t COLOR_TIMER_LEN = 5;    // time word (little endian), brightness, two channel bytes
static constexpr size_t COLOR_TIMER_LIST_LEN = COLOR_TIMERS * COLOR_TIMER_LEN;

// Time word: bits 0..4 hour, 5 enabled, 6 switches on, 7 every day, 8..13 minute, 14 the channel bytes are whites,
// 15 set by the app for lamps with only white (no effect on an RGBCW lamp).
struct ColorTimer {
  uint8_t hour{0}, minute{0};
  bool enabled{false}, on{false}, daily{false}, white{false}, bit15{false};
  uint8_t brightness{0};  // 0..127
  uint8_t a{0}, b{0};     // white: cold, warm; else red, green (blue is what is left of 255)

  bool empty() const {
    return !enabled && !on && !daily && !white && !bit15 && hour == 0 && minute == 0 && brightness == 0 && a == 0 &&
           b == 0;
  }
};

// `now` is `timer` after it has run: a lamp clears the enabled bit of a one-time timer then.
inline bool color_timer_done(const ColorTimer &now, const ColorTimer &timer) {
  return timer.enabled && !timer.daily && !now.enabled && !now.daily && now.hour == timer.hour &&
         now.minute == timer.minute && now.on == timer.on && now.white == timer.white && now.bit15 == timer.bit15 &&
         now.brightness == timer.brightness && now.a == timer.a && now.b == timer.b;
}
inline bool color_timer_same(const ColorTimer &x, const ColorTimer &y) {
  return x.enabled == y.enabled && x.daily == y.daily && x.hour == y.hour && x.minute == y.minute && x.on == y.on &&
         x.white == y.white && x.bit15 == y.bit15 && x.brightness == y.brightness && x.a == y.a && x.b == y.b;
}

using ColorTimerList = std::array<ColorTimer, COLOR_TIMERS>;

inline bool color_timers_decode(const std::vector<uint8_t> &data, ColorTimerList &out) {
  if (data.size() != COLOR_TIMER_LIST_LEN)
    return false;
  for (size_t i = 0; i < COLOR_TIMERS; i++) {
    const uint8_t *p = &data[i * COLOR_TIMER_LEN];
    const uint16_t w = static_cast<uint16_t>(p[0] | (p[1] << 8));
    ColorTimer &t = out[i];
    t.hour = w & 0x1f;
    t.enabled = w & 0x20;
    t.on = w & 0x40;
    t.daily = w & 0x80;
    t.minute = (w >> 8) & 0x3f;
    t.white = w & 0x4000;
    t.bit15 = w & 0x8000;
    t.brightness = p[2];
    t.a = p[3];
    t.b = p[4];
  }
  return true;
}

inline std::vector<uint8_t> color_timers_encode(const ColorTimerList &list) {
  std::vector<uint8_t> out;
  for (const ColorTimer &t : list) {
    out.push_back(static_cast<uint8_t>((t.hour & 0x1f) | (t.enabled ? 0x20 : 0) | (t.on ? 0x40 : 0) | (t.daily ? 0x80 : 0)));
    out.push_back(static_cast<uint8_t>((t.minute & 0x3f) | (t.white ? 0x40 : 0) | (t.bit15 ? 0x80 : 0)));
    out.push_back(t.brightness);
    out.push_back(t.a);
    out.push_back(t.b);
  }
  return out;
}

// "HH:MM", 00:00..23:59. False (outputs untouched) for anything else.
inline bool timer_time_parse(const std::string &text, uint8_t &hour, uint8_t &minute) {
  if (text.size() != 5 || text[2] != ':')
    return false;
  for (size_t i : {0, 1, 3, 4})
    if (text[i] < '0' || text[i] > '9')
      return false;
  const int h = (text[0] - '0') * 10 + text[1] - '0', m = (text[3] - '0') * 10 + text[4] - '0';
  if (h > 23 || m > 59)
    return false;
  hour = static_cast<uint8_t>(h);
  minute = static_cast<uint8_t>(m);
  return true;
}

// Red and green as shares of 255; blue is what is left. At least one channel must be above 0.
inline void color_timer_set_rgb(ColorTimer &t, uint8_t red, uint8_t green, uint8_t blue) {
  const uint32_t sum = red + green + blue;
  t.white = false;
  t.a = static_cast<uint8_t>((red * 255u + sum / 2) / sum);
  const uint32_t g = (green * 255u + sum / 2) / sum;
  t.b = static_cast<uint8_t>(g > 255u - t.a ? 255u - t.a : g);
}

// One line for logs and the Home Assistant event, e.g. "07:30 on daily brightness=100 warm=255 cold=0".
inline std::string color_timer_text(const ColorTimer &t) {
  if (t.empty())
    return "empty";
  char buf[96];
  int n = snprintf(buf, sizeof(buf), "%02u:%02u %s %s%s", t.hour, t.minute, t.on ? "on" : "off", t.daily ? "daily" : "once",
                   t.enabled ? "" : " disabled");
  if (t.on && t.white)
    snprintf(buf + n, sizeof(buf) - n, " brightness=%u warm=%u cold=%u", t.brightness, t.b, t.a);
  else if (t.on)
    snprintf(buf + n, sizeof(buf) - n, " brightness=%u red=%u green=%u blue=%d", t.brightness, t.a, t.b, 255 - t.a - t.b);
  return buf;
}

}  // namespace fastcon
}  // namespace esphome
