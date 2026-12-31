// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in: millis() is the test's fake clock.
#include <cstdint>
namespace esphome {
extern uint32_t fake_millis;
inline uint32_t millis() { return fake_millis; }
}  // namespace esphome
