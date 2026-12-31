// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <memory>
#include <optional>
#include <string>
namespace esphome {
template<typename T> std::optional<T> parse_number(const std::string &s) {
  if (s.empty()) return std::nullopt;
  char *end = nullptr;
  long v = strtol(s.c_str(), &end, 10);
  if (end == nullptr || *end != '\0') return std::nullopt;
  return static_cast<T>(v);
}
inline std::string to_string(int v) { return std::to_string(v); }
using std::make_unique;
class HighFrequencyLoopRequester {  // as ESPHome's: the loop runs without its usual wait while anyone asks for it
 public:
  bool started{false};
  void start() { if (!started) { started = true; requests()++; } }
  void stop() { if (started) { started = false; requests()--; } }
  static bool is_high_frequency() { return requests() > 0; }
  ~HighFrequencyLoopRequester() { stop(); }
 protected:
  static int &requests() { static int n = 0; return n; }
};
// Tests can put the next "random" numbers here; without them it counts up in big steps.
inline std::deque<uint32_t> &g_random() { static std::deque<uint32_t> q; return q; }
inline uint32_t random_uint32() {
  static uint32_t x = 0;
  if (g_random().empty()) return x += 0x9E3779B9u;
  const uint32_t v = g_random().front();
  g_random().pop_front();
  return v;
}
}  // namespace esphome
