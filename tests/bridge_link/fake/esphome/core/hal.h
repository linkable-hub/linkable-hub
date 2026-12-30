// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <cstdint>
namespace esphome {
extern uint32_t g_now;
inline uint32_t millis() { return g_now; }
inline uint64_t millis_64() { return g_now; }
}  // namespace esphome
