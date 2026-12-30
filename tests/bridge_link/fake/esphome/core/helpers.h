// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <optional>
#include <string>
namespace esphome {
template<typename T> std::optional<T> parse_number(const std::string &s) {
  if (s.empty())
    return std::nullopt;
  char *end = nullptr;
  long v = strtol(s.c_str(), &end, 10);
  if (end == nullptr || *end != '\0')
    return std::nullopt;
  return static_cast<T>(v);
}
inline std::string to_string(int v) { return std::to_string(v); }
using std::make_unique;
bool random_bytes(uint8_t *data, size_t len);
// ESPHome runs loop() without its 16 ms pause while one of these is started.
struct HighFrequencyLoopRequester {
  void start() {}
  void stop() {}
};
inline uint32_t random_uint32() { static uint32_t x = 0; return x += 0x9E3779B9u; }
}  // namespace esphome
#define YESNO(b) ((b) ? "YES" : "NO")
