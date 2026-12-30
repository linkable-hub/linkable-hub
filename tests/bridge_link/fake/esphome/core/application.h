// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <cstddef>
#include <cstring>
namespace esphome {
struct Application {
  static constexpr size_t BUILD_TIME_STR_SIZE = 26;
  void get_build_time_string(char *b) { strcpy(b, "2026-01-01 00:00:00 +0000"); }
};
extern Application App;
}  // namespace esphome
